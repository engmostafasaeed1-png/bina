"""Notice letter drafts: request one for a clock, draft it in the worker, edit it, download it.

A draft can be requested for a clock that is ``running`` or ``sent``, in the contract's
governing language or, on request, the other one. The ``draft_letter`` handler follows the
worker rule (load in one short transaction, call the model with no connection held, store in
a new transaction) and the shared AI-job failure policy of ``app.worker.ai_jobs``.

The model gets only excerpts: the contract pages the duty cites and the letter pages the
clock's event cites. Its draft must cite both a clause page and an event page, or the draft
fails with ``no_source``; an AI-read event without a cited letter page fails the same way
without a model call. An event entered by hand has no letter page: its draft needs the clause
citation only, and the model gets the entered facts, labelled "entered by <user> on <date>",
as the event's only source. Every edit is checked against the same rule for the clock's
status (running or sent). The clause reference line is the duty's stored ``clause_ref``.

Every edit is a new version row; old versions stay. Requests, generated drafts, edits and
downloads are audited without letter text. Model output and draft text never go into
exceptions or logs; only counts and short error codes do. Bina never sends a letter.
"""

import asyncio
import io
import logging
import re
import uuid
from dataclasses import dataclass, field
from datetime import date
from typing import TYPE_CHECKING, Any

from pypdf import PdfReader, PdfWriter
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.types import Citation, ExtractRequest, ExtractResult, SourceDocument
from app.audit import record_event
from app.auth import CurrentUser
from app.db import tenant_session
from app.documents.models import Document
from app.documents.storage import ObjectStore
from app.notices.calendar import format_dual
from app.notices.clocks import is_theirs, today
from app.notices.docx_render import render_docx, xml_safe
from app.notices.letters import period_text, reading_role
from app.notices.models import Clock, LetterDraft, NoticeDuty, PossibleEvent
from app.notices.prompts import DRAFT_KEYS, draft_instructions
from app.projects.models import Contract, ContractRole
from app.tenants.settings import current as current_settings
from app.tenants.settings import get_work_settings
from app.worker.ai_jobs import (
    INTERRUPTED,
    JobStepError,
    latest_job_failed,
    mark_row_failed,
    run_ai_job,
    shown_status,
)
from app.worker.queue import ClaimedJob, enqueue

if TYPE_CHECKING:  # app.worker.handlers imports this module to register the handler
    from app.worker.handlers import WorkerContext

logger = logging.getLogger(__name__)

TASK = "notice_letter"
RUNNING = ("generating",)  # draft statuses while its job has not finished
# The job lease is 15 minutes: a slower model call fails into a retry instead of being
# reclaimed by another worker while it is still running.
MODEL_TIMEOUT_SECONDS: float = 14 * 60
WORKER_ACTOR = "system:draft_letter"
DRAFTABLE = ("running", "sent")  # clock statuses a draft can be requested for
LANGUAGES = ("ar", "en")
NO_SOURCE = "no_source"
INVALID_OUTPUT = "invalid_output"

REFERENCE_MAX = 200
ADDRESSEE_MAX = 1000
SUBJECT_MAX = 300
BODY_MAX = 20000
# The most pages of one document sent as an excerpt, to bound the model input.
MAX_EXCERPT_PAGES = 20

_ASCII_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
_UNSAFE_NAME_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f\x7f]+')
_MAX_PARENT_HOPS = 50


class DraftError(Exception):
    """A refused draft action: an HTTP status, a short code and a message for the user."""

    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(code)
        self.status_code = status_code
        self.code = code
        self.message = message


class DraftingError(JobStepError):
    """A step of the drafting failed; the message is a short code, never letter text."""


def clean_text(value: str | None) -> str:
    """Text without XML-invalid characters, with ``\\n`` line ends, trimmed."""
    return xml_safe(value or "").replace("\r\n", "\n").replace("\r", "\n").strip()


async def effective_status(session: AsyncSession, draft: LetterDraft) -> tuple[str, str | None]:
    """The draft's status and error code as the user should see them."""
    return await shown_status(
        session, "draft_letter", draft.id, draft.status, draft.error_code, RUNNING
    )


async def _locked_clock(session: AsyncSession, clock_id: uuid.UUID) -> Clock:
    clock = (
        await session.execute(select(Clock).where(Clock.id == clock_id).with_for_update())
    ).scalar_one_or_none()
    if clock is None:
        raise DraftError(404, "not_found", "Clock not found.")
    return clock


async def _refuse_if_theirs(session: AsyncSession, clock: Clock) -> NoticeDuty:
    """The clock's duty. A clock for a duty the other side owes is only watched: no letter is
    drafted for it."""
    duty = (
        await session.execute(select(NoticeDuty).where(NoticeDuty.id == clock.duty_id))
    ).scalar_one()
    if is_theirs(duty):
        raise DraftError(
            409,
            "not_our_notice",
            "The other side owes this notice. Your side does not send it, so there is no "
            "letter to draft.",
        )
    return duty


async def _next_version(session: AsyncSession, clock_id: uuid.UUID, language: str) -> int:
    latest = (
        await session.execute(
            select(func.max(LetterDraft.version)).where(
                LetterDraft.clock_id == clock_id, LetterDraft.language == language
            )
        )
    ).scalar_one()
    return (latest or 0) + 1


# --- Requesting, listing and editing --------------------------------------------------------


async def request_draft(
    session: AsyncSession, user: CurrentUser, clock_id: uuid.UUID, language: str | None
) -> LetterDraft:
    """Create the next draft version as ``generating`` and queue its ``draft_letter`` job.

    The language defaults to the contract's governing language. Runs in the caller's tenant
    transaction; the job becomes visible on commit.
    """
    clock = await _locked_clock(session, clock_id)  # serialises versions of this clock
    duty = await _refuse_if_theirs(session, clock)
    if clock.status not in DRAFTABLE:
        raise DraftError(
            409, "invalid_state", f"A letter can't be drafted for a {clock.status} clock."
        )
    if language is None:
        governing = (
            await session.execute(
                select(Contract.governing_language).where(Contract.id == clock.contract_id)
            )
        ).scalar_one()
        language = "ar" if governing == "ar" else "en"
    if language not in LANGUAGES:
        raise DraftError(422, "invalid_language", "Choose Arabic or English.")
    generating = (
        await session.execute(
            select(LetterDraft).where(
                LetterDraft.clock_id == clock.id,
                LetterDraft.language == language,
                LetterDraft.status == "generating",
            )
        )
    ).scalar_one_or_none()
    if generating is not None:
        if not await latest_job_failed(session, "draft_letter", generating.id):
            raise DraftError(409, "draft_in_progress", "This letter is being drafted.")
        generating.status, generating.error_code = "failed", INTERRUPTED
        await session.flush()
    draft = LetterDraft(
        id=uuid.uuid4(),
        tenant_id=user.tenant_id,
        clock_id=clock.id,
        language=language,
        version=await _next_version(session, clock.id, language),
        status="generating",
        clause_ref=duty.clause_ref,
        clause_title=duty.title,
        citations=[],
        created_by=user.user_id,
    )
    session.add(draft)
    await session.flush()
    await enqueue(session, user.tenant_id, "draft_letter", draft.id)
    await record_event(
        session,
        user,
        "draft.requested",
        "letter_draft",
        str(draft.id),
        data={"clock_id": str(clock.id), "language": language, "version": draft.version},
    )
    await session.refresh(draft)
    return draft


async def drafts_of(session: AsyncSession, clock_id: uuid.UUID) -> tuple[Clock, list[LetterDraft]]:
    """The clock and all its draft versions, newest first."""
    clock = (await session.execute(select(Clock).where(Clock.id == clock_id))).scalar_one_or_none()
    if clock is None:
        raise DraftError(404, "not_found", "Clock not found.")
    rows = await session.execute(
        select(LetterDraft)
        .where(LetterDraft.clock_id == clock_id)
        .order_by(LetterDraft.created_at.desc(), LetterDraft.version.desc(), LetterDraft.language)
    )
    return clock, list(rows.scalars())


async def draft_with_clock(session: AsyncSession, draft_id: uuid.UUID) -> tuple[LetterDraft, Clock]:
    row = (
        await session.execute(
            select(LetterDraft, Clock)
            .join(Clock, Clock.id == LetterDraft.clock_id)
            .where(LetterDraft.id == draft_id)
        )
    ).one_or_none()
    if row is None:
        raise DraftError(404, "not_found", "Draft not found.")
    return row[0], row[1]


def _checked(value: str, limit: int, code: str, message: str) -> str:
    cleaned = clean_text(value)
    if not cleaned or len(cleaned) > limit:
        raise DraftError(422, code, message)
    return cleaned


async def edit_draft(
    session: AsyncSession,
    user: CurrentUser,
    draft_id: uuid.UUID,
    *,
    addressee: str,
    subject: str,
    body: str,
) -> LetterDraft:
    """Save a person's edit of a ready draft as the next version; the old one is kept."""
    clock_id = (
        await session.execute(select(LetterDraft.clock_id).where(LetterDraft.id == draft_id))
    ).scalar_one_or_none()
    if clock_id is None:
        raise DraftError(404, "not_found", "Draft not found.")
    clock = await _locked_clock(session, clock_id)  # serialises versions of this clock
    await _refuse_if_theirs(session, clock)
    if clock.status not in DRAFTABLE:
        raise DraftError(
            409, "invalid_state", f"A letter can't be edited for a {clock.status} clock."
        )
    # The status check reads the locked row, not an earlier snapshot.
    source = (
        await session.execute(
            select(LetterDraft)
            .where(LetterDraft.id == draft_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    status, _ = await effective_status(session, source)
    if status != "ready":
        raise DraftError(409, "invalid_state", "Only a ready draft can be edited.")
    values = {
        "addressee": _checked(
            addressee, ADDRESSEE_MAX, "invalid_addressee", "Enter who the letter goes to."
        ),
        "subject": _checked(subject, SUBJECT_MAX, "invalid_subject", "Enter a subject."),
        "body": _checked(body, BODY_MAX, "invalid_body", "Enter the letter text."),
    }
    draft = LetterDraft(
        id=uuid.uuid4(),
        tenant_id=user.tenant_id,
        clock_id=source.clock_id,
        language=source.language,
        version=await _next_version(session, source.clock_id, source.language),
        status="ready",
        reference=source.reference,
        clause_ref=source.clause_ref,
        clause_title=source.clause_title,
        citations=source.citations,
        model=None,  # written by a person, not a model
        created_by=user.user_id,
        **values,
    )
    session.add(draft)
    await session.flush()
    await record_event(
        session,
        user,
        "draft.edited",
        "letter_draft",
        str(draft.id),
        data={
            "clock_id": str(draft.clock_id),
            "from_draft_id": str(source.id),
            "from_version": source.version,
            "version": draft.version,
            "language": draft.language,
            "changed": [k for k, v in values.items() if getattr(source, k) != v],
        },
    )
    await session.refresh(draft)
    return draft


# --- Drafting (worker handler) --------------------------------------------------------------


@dataclass
class _Source:
    document_id: uuid.UUID
    title: str
    storage_key: str
    role: str  # "clause" or "event"
    pages: list[int] = field(default_factory=list)


@dataclass
class _Loaded:
    language: str
    role: ContractRole  # the register's read_for_role (``reading_role``): our side
    manual: bool  # the event was entered by hand: no letter pages, its facts are the source
    duty: dict[str, str | None]
    event: dict[str, str | None]
    clock: dict[str, str]
    sources: list[_Source]


@dataclass
class _Excerpt:
    source: _Source
    pdf: bytes
    pages: list[int]  # the original page of each excerpt page, in order


def _cited_pages(citations: list[dict[str, Any]]) -> dict[uuid.UUID, set[int]]:
    pages: dict[uuid.UUID, set[int]] = {}
    for c in citations:
        try:
            doc = uuid.UUID(str(c["document_id"]))
            start, end = int(c["start_page"]), int(c["end_page"])
        except (KeyError, TypeError, ValueError):
            continue
        if start < 1:
            continue
        pages.setdefault(doc, set()).update(range(start, max(start, end) + 1))
    return pages


def _dual(d: date | None, language: str) -> str | None:
    if d is None:
        return None
    try:
        return format_dual(d, language)  # type: ignore[arg-type]
    except ValueError:  # outside the Umm al-Qura table
        return d.isoformat()


async def _event_of(session: AsyncSession, clock: Clock) -> PossibleEvent | None:
    """The clock's event, or for a follow-on clock the event of the clock it follows."""
    current: Clock | None = clock
    for _ in range(_MAX_PARENT_HOPS):
        if current is None:
            return None
        if current.event_id is not None:
            return (
                await session.execute(
                    select(PossibleEvent).where(PossibleEvent.id == current.event_id)
                )
            ).scalar_one_or_none()
        if current.parent_clock_id is None:
            return None
        current = (
            await session.execute(select(Clock).where(Clock.id == current.parent_clock_id))
        ).scalar_one_or_none()
    return None


async def _sources(
    session: AsyncSession, clause: dict[uuid.UUID, set[int]], event: dict[uuid.UUID, set[int]]
) -> list[_Source]:
    ids = set(clause) | set(event)
    docs = {
        d.id: d
        for d in (await session.execute(select(Document).where(Document.id.in_(ids)))).scalars()
    }
    sources = []
    for role, cited in (("clause", clause), ("event", event)):
        for doc_id in sorted(cited, key=str):
            doc = docs.get(doc_id)
            if doc is not None:
                sources.append(
                    _Source(doc.id, doc.title, doc.storage_key, role, sorted(cited[doc_id]))
                )
    return sources


def required_roles(manual: bool) -> frozenset[str]:
    """The excerpt roles a draft must cite: the clause, and the letter unless the event was
    entered by hand (it has no letter page; its entered facts are the source)."""
    return frozenset({"clause"}) if manual else frozenset({"clause", "event"})


async def _entered_by(
    session: AsyncSession, tenant_id: uuid.UUID, event: PossibleEvent, language: str
) -> str:
    """ "entered by <user> on <date>" for a hand-entered event, from its audit row."""
    row = (
        await session.execute(
            text(
                "select actor_id, at from audit_events where target_type = 'event' "
                "and target_id = :id and action = 'event.created' order by id limit 1"
            ),
            {"id": str(event.id)},
        )
    ).one_or_none()
    who = row.actor_id if row is not None else event.decided_by or "a contracts manager"
    at = row.at if row is not None else event.created_at
    tz, _ = await get_work_settings(session, tenant_id)
    return f"entered by {who} on {_dual(at.astimezone(tz).date(), language)}"


async def _load(job: ClaimedJob) -> _Loaded | None:
    async with tenant_session(job.tenant_id) as session:
        draft = (
            await session.execute(
                select(LetterDraft).where(LetterDraft.id == job.ref_id).with_for_update()
            )
        ).scalar_one_or_none()
        if draft is None:
            logger.warning("Draft %s of job %s does not exist; nothing to do", job.ref_id, job.id)
            return None
        if draft.status != "generating":
            return None  # finished by an earlier run
        clock = (
            await session.execute(select(Clock).where(Clock.id == draft.clock_id))
        ).scalar_one()
        duty = (
            await session.execute(select(NoticeDuty).where(NoticeDuty.id == clock.duty_id))
        ).scalar_one()
        event = await _event_of(session, clock)
        manual = event is not None and event.source == "manual"
        sources = await _sources(
            session,
            _cited_pages(duty.citations),
            _cited_pages(event.citations) if event is not None and not manual else {},
        )
        if event is None or not required_roles(manual) <= {s.role for s in sources}:
            draft.status, draft.error_code = "failed", NO_SOURCE
            logger.info("Draft %s failed: %s", draft.id, NO_SOURCE)
            return None
        lang = draft.language
        event_facts: dict[str, str | None] = {
            "kind": event.kind,
            "what": event.what,
            "event_date": _dual(event.event_date, lang),
            "event_date_as_written": event.event_date_text,
        }
        if manual:
            event_facts["source"] = await _entered_by(session, job.tenant_id, event, lang)
        return _Loaded(
            language=lang,
            role=await reading_role(session, clock.contract_id),
            manual=manual,
            duty={
                "clause_ref": duty.clause_ref,
                "title": duty.title,
                "kind": duty.kind,
                "trigger": duty.trigger_text,
                "period": period_text(duty),
                "awareness_rule": duty.awareness_rule,
                "from_party": duty.from_party,
                "to_party": duty.to_party,
                "consequence": duty.consequence,
            },
            event=event_facts,
            clock={
                "start_date": _dual(clock.start_date, lang) or "",
                "start_reason": clock.start_reason,
                "due_date": _dual(clock.due_date, lang) or "",
            },
            sources=sources,
        )


def _excerpt(data: bytes, wanted: list[int]) -> tuple[bytes, list[int]]:
    """A PDF of the ``wanted`` pages that exist (at most ``MAX_EXCERPT_PAGES``)."""
    try:
        reader = PdfReader(io.BytesIO(data))
        count = len(reader.pages)
        pages = [p for p in wanted if 1 <= p <= count][:MAX_EXCERPT_PAGES]
        writer = PdfWriter()
        for page in pages:
            writer.add_page(reader.pages[page - 1])
        buffer = io.BytesIO()
        if pages:
            writer.write(buffer)
    except Exception as exc:  # pypdf raises many types on a damaged file
        raise DraftingError("document_unreadable") from exc
    return buffer.getvalue(), pages


async def _excerpts(ctx: "WorkerContext", loaded: _Loaded) -> list[_Excerpt]:
    excerpts = []
    for source in loaded.sources:
        try:
            data = await ctx.store.get(source.storage_key)
        except Exception as exc:
            raise DraftingError("storage_unavailable") from exc
        pdf, pages = await asyncio.to_thread(_excerpt, data, source.pages)
        if pages:
            excerpts.append(_Excerpt(source, pdf, pages))
    return excerpts


def _excerpt_title(excerpt: _Excerpt) -> str:
    return f"{excerpt.source.title}, pages {', '.join(str(p) for p in excerpt.pages)}"


async def _call_model(
    ctx: "WorkerContext", tenant_id: uuid.UUID, loaded: _Loaded, excerpts: list[_Excerpt]
) -> ExtractResult:
    roles = {"clause": "contract clause pages", "event": "project letter pages"}
    request = ExtractRequest(
        task=TASK,
        documents=[
            SourceDocument(e.source.document_id, _excerpt_title(e), e.pdf) for e in excerpts
        ],
        instructions=draft_instructions(
            loaded.language,
            loaded.duty,
            loaded.event,
            loaded.clock,
            [(_excerpt_title(e), roles[e.source.role]) for e in excerpts],
            manual=loaded.manual,
            role=loaded.role,
        ),
        max_records=1,
        keys=DRAFT_KEYS,
        terminal_key="body",  # a key-like line inside the letter never cuts it short
    )
    backend = await ctx.backends.for_tenant(tenant_id)
    try:
        return await asyncio.wait_for(backend.extract(request), timeout=MODEL_TIMEOUT_SECONDS)
    except TimeoutError as exc:
        raise DraftingError("timeout") from exc
    except Exception as exc:  # a backend bug or network fault; its message may quote text
        raise DraftingError("ai_unavailable") from exc


def _mapped(citation: Citation, excerpts: list[_Excerpt]) -> tuple[str, dict[str, Any]] | None:
    """The citation moved onto the original document's pages, with its excerpt's role."""
    for e in excerpts:
        if e.source.document_id != citation.document_id:
            continue
        last = len(e.pages)
        start = e.pages[min(max(citation.start_page, 1), last) - 1]
        end = e.pages[min(max(citation.end_page, citation.start_page, 1), last) - 1]
        return e.source.role, {
            "document_id": str(e.source.document_id),
            "document_title": e.source.title,
            "start_page": start,
            "end_page": max(start, end),
            "cited_text": citation.cited_text,
        }
    return None


_FIELD_LIMITS = {
    "reference": REFERENCE_MAX,
    "addressee": ADDRESSEE_MAX,
    "subject": SUBJECT_MAX,
    "body": BODY_MAX,
}


def _fields(fields: dict[str, str]) -> dict[str, str | None] | None:
    """The draft's text fields, cleaned; ``None`` when subject or body is missing or a field
    is too long. An over-long reference is optional, so it is dropped instead."""
    values = {key: clean_text(fields.get(key)) for key in _FIELD_LIMITS}
    if len(values["reference"]) > REFERENCE_MAX:
        logger.info("Draft reference over %d characters dropped", REFERENCE_MAX)
        values["reference"] = ""
    if not values["subject"] or not values["body"]:
        return None
    if any(len(values[key]) > limit for key, limit in _FIELD_LIMITS.items()):
        return None
    return {key: value or None for key, value in values.items()}


async def _fail(job: ClaimedJob, code: str) -> None:
    """Mark a still-generating draft failed at once (a final answer, not a retryable fault)."""
    async with tenant_session(job.tenant_id) as session:
        draft = (
            await session.execute(
                select(LetterDraft).where(LetterDraft.id == job.ref_id).with_for_update()
            )
        ).scalar_one_or_none()
        if draft is not None and draft.status == "generating":
            draft.status, draft.error_code = "failed", code
            logger.info("Draft %s failed: %s", draft.id, code)


async def _store(
    job: ClaimedJob, loaded: _Loaded, excerpts: list[_Excerpt], result: ExtractResult
) -> None:
    async with tenant_session(job.tenant_id) as session:
        draft = (
            await session.execute(
                select(LetterDraft).where(LetterDraft.id == job.ref_id).with_for_update()
            )
        ).scalar_one_or_none()
        if draft is None or draft.status != "generating":
            return  # removed, or finished by another run meanwhile
        draft.model = result.model
        # Where it came from: stored only on a draft that ends ready (set below), never on a
        # failure, even one where the provider finished but our own checks refused the result.
        draft.ai_provider = None
        draft.ai_verification = None
        code: str | None = None
        mapped: list[tuple[str, dict[str, Any]]] = []
        fields: dict[str, str | None] | None = None
        if result.status != "done":
            code = (
                "refused" if result.status == "refused" else result.error_code or "ai_unavailable"
            )
        elif not result.records:
            code = NO_SOURCE if result.uncited_count else INVALID_OUTPUT
        else:
            record = result.records[0]
            mapped = [m for m in (_mapped(c, excerpts) for c in record.citations) if m]
            fields = _fields(record.fields)
            if not required_roles(loaded.manual) <= {role for role, _ in mapped}:
                code = NO_SOURCE  # the clause, and the letter unless the event was hand-entered
            elif fields is None:
                code = INVALID_OUTPUT
        if code is not None or fields is None:
            draft.status, draft.error_code = "failed", code or INVALID_OUTPUT
            logger.info("Draft %s failed: %s", draft.id, draft.error_code)
            return
        draft.ai_provider = result.provider
        draft.ai_verification = result.verification
        draft.reference = fields["reference"]
        draft.addressee = fields["addressee"]
        draft.subject = fields["subject"]
        draft.body = fields["body"]
        draft.citations = [c for _, c in mapped]
        draft.status, draft.error_code = "ready", None
        await session.flush()
        worker = CurrentUser(
            user_id=WORKER_ACTOR, tenant_id=job.tenant_id, email="", roles=frozenset()
        )
        await record_event(
            session,
            worker,
            "draft.generated",
            "letter_draft",
            str(draft.id),
            data={
                "clock_id": str(draft.clock_id),
                "language": draft.language,
                "version": draft.version,
                "citation_count": len(draft.citations),
            },
        )
        logger.info("Draft %s ready with %d citations", draft.id, len(draft.citations))


async def mark_failed(job: ClaimedJob, code: str) -> None:
    await mark_row_failed(job, LetterDraft.status, RUNNING, code)


async def draft_letter(job: ClaimedJob, ctx: "WorkerContext") -> None:
    """Worker handler for ``draft_letter`` jobs (``job.ref_id`` is the draft id).

    A failing step raises so the worker retries with backoff; on the job's final attempt the
    draft is marked ``failed`` with a short code first. A refused, uncited or unusable model
    answer marks it ``failed`` at once.
    """
    await run_ai_job(job, lambda: _draft(job, ctx), mark_failed)


async def _draft(job: ClaimedJob, ctx: "WorkerContext") -> None:
    loaded = await _load(job)
    if loaded is None:
        return
    excerpts = await _excerpts(ctx, loaded)
    if not required_roles(loaded.manual) <= {e.source.role for e in excerpts}:
        await _fail(job, NO_SOURCE)  # the cited pages are not in the stored files
        return
    result = await _call_model(ctx, job.tenant_id, loaded, excerpts)
    await _store(job, loaded, excerpts, result)


# --- Download -------------------------------------------------------------------------------


@dataclass(frozen=True)
class Download:
    content: bytes
    filename: str  # safe ASCII
    filename_unicode: str  # for the RFC 5987 ``filename*``


def download_names(draft: LetterDraft) -> tuple[str, str]:
    """(ASCII, Unicode) file names from the draft's reference, else from its clock id."""
    reference = clean_text(draft.reference)
    suffix = f"-v{draft.version}.docx"
    ascii_name = _ASCII_NAME_RE.sub("-", reference).strip("-._")[:80]
    base = ascii_name or f"draft-{draft.clock_id}"
    unicode_name = _UNSAFE_NAME_RE.sub("-", reference).strip(" -.")[:80] or base
    return base + suffix, unicode_name + suffix


async def _letterhead(store: ObjectStore, key: str | None, draft_id: uuid.UUID) -> bytes | None:
    if key is None:
        return None
    try:
        return await store.get(key)
    except Exception as exc:
        logger.warning(
            "Letterhead could not be read for draft %s (%s); using the plain layout",
            draft_id,
            type(exc).__name__,
        )
        return None


async def download(
    session: AsyncSession, store: ObjectStore, user: CurrentUser, draft_id: uuid.UUID
) -> Download:
    """Render a ready draft as ``.docx``, with the letterhead read from storage now.

    The download is audited. A letterhead that cannot be read or opened is logged and the
    plain layout is used instead.
    """
    draft, clock = await draft_with_clock(session, draft_id)
    await _refuse_if_theirs(session, clock)
    status, _ = await effective_status(session, draft)
    if status != "ready":
        raise DraftError(409, "invalid_state", "This draft is not ready to download.")
    tz, _ = await get_work_settings(session, user.tenant_id)
    _, _, key = await current_settings(session, user.tenant_id)
    sent = clock.status == "sent"  # the only meaning of "sent"
    date_dual = _dual(today(tz), draft.language) or ""
    letterhead = await _letterhead(store, key, draft.id)
    content: bytes | None = None
    if letterhead is not None:
        try:
            content = await asyncio.to_thread(
                render_docx, draft, letterhead=letterhead, sent=sent, date_dual=date_dual
            )
        except Exception as exc:
            logger.warning(
                "Letterhead could not be opened for draft %s (%s); using the plain layout",
                draft.id,
                type(exc).__name__,
            )
    used_letterhead = content is not None
    if content is None:
        content = await asyncio.to_thread(
            render_docx, draft, letterhead=None, sent=sent, date_dual=date_dual
        )
    await record_event(
        session,
        user,
        "draft.downloaded",
        "letter_draft",
        str(draft.id),
        data={
            "clock_id": str(draft.clock_id),
            "language": draft.language,
            "version": draft.version,
            "letterhead": used_letterhead,
            "sent": sent,
        },
    )
    filename, filename_unicode = download_names(draft)
    return Download(content, filename, filename_unicode)
