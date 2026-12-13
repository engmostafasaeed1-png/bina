"""Letters: file a project letter, read it for possible events, and decide those events.

A letter is read against the confirmed notice duties of the contract's current register
version (``current_register``; versions are never mixed), from the project's side: the model
proposes triggering events (of our periods or the other side's), notices given to us, and the
other side's own notices and claims. Every proposed event cites the letter, and an uncited one is
dropped and counted. The handler follows the worker rule: load in one short transaction, call
the model with no connection held, store in a new transaction. Re-running it replaces only the
letter's AI-proposed, undecided events. Model output and letter text never go into exceptions
or logs; only counts and short error codes do. Retries and failure marking follow
``app.worker.ai_jobs``.
"""

import asyncio
import logging
import re
import uuid
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from datetime import date
from typing import TYPE_CHECKING, Any, cast

from sqlalchemy import and_, delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.ai.types import Citation, ExtractedRecord, ExtractRequest, ExtractResult, SourceDocument
from app.audit import record_event
from app.auth import CurrentUser
from app.db import tenant_session
from app.documents.intake import discard_object, ingest_pdf
from app.documents.models import Document
from app.documents.storage import ObjectStore
from app.notices.calendar import ascii_digits, parse_hijri_text
from app.notices.models import NoticeDuty, PossibleEvent, Register
from app.notices.prompts import LETTER_KEYS, letter_instructions
from app.notices.register import natural_key
from app.notices.sides import OwedBy, role_for_contract
from app.projects.models import Contract, ContractRole, Letter, Project
from app.worker.ai_jobs import JobStepError, mark_row_failed, run_ai_job, shown_status
from app.worker.queue import ClaimedJob, enqueue

if TYPE_CHECKING:  # app.worker.handlers imports this module to register the handler
    from app.worker.handlers import WorkerContext

logger = logging.getLogger(__name__)

TASK = "letter_events"
LETTER_DOCUMENT_KIND = "correspondence"
# The job lease is 15 minutes: a slower model call fails into a retry instead of being
# reclaimed by another worker while it is still running.
MODEL_TIMEOUT_SECONDS: float = 14 * 60
WORKER_ACTOR = "system:read_letter"
RUNNING = ("queued", "reading")  # letter statuses while its reading job has not finished

EVENT_KINDS = ("trigger", "received_notice", "other_side_notice")
CONFIDENCES = ("low", "medium", "high")
# The duty kinds an event of each kind can relate to on each side, in order of preference:
# - trigger: an event that may start a notice or claim period, ours or the other side's (on
#   theirs it starts a watching clock);
# - received_notice: a notice given to us that we may need to reply to;
# - other_side_notice: the letter is the other side giving a notice or claim of their own.
_DUTY_KINDS_FOR_EVENT: dict[tuple[str, OwedBy], tuple[str, ...]] = {
    ("trigger", "us"): ("notice_to_send", "claim"),
    ("trigger", "other_side"): ("notice_to_send", "claim"),
    ("received_notice", "us"): ("reply_to_received",),
    ("other_side_notice", "other_side"): ("notice_to_send", "claim"),
}
# The duty kinds the other side's own notice can be given under.
_THEIR_NOTICE_KINDS = _DUTY_KINDS_FOR_EVENT[("other_side_notice", "other_side")]
# The ``side`` a letter record gives for a trigger (ruling F3), as ``owed_by``.
_SIDES: dict[str, OwedBy] = {"ours": "us", "theirs": "other_side"}
_EMPTY = frozenset({"", "none", "n/a", "na", "-", "null", "nil"})
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_REF_PREFIX_RE = re.compile(r"^(?:sub-?clause|clause|article|cl\.|البند|المادة|بند|مادة)\s*", re.I)


class ProjectNotFoundError(Exception):
    """The project does not exist for this tenant."""


class ContractNotFoundError(Exception):
    """The contract does not exist, or is not a contract of the given project."""


class RegisterNotConfirmedError(Exception):
    """The contract has no confirmed notice duties to read letters against."""


class InvalidDutyError(Exception):
    """The duty is not a confirmed duty of the contract's current register."""


class NotTheirDutyError(Exception):
    """An event marked as the other side's notice names a duty that is not a notice or claim
    the other side owes."""


class AlreadyDecidedError(Exception):
    """The event has already been confirmed or dismissed."""


class ReadingError(JobStepError):
    """A step of the reading failed; the message is a short code, never letter text."""


# --- Confirmed duties -------------------------------------------------------------------

_UNIT_WORDS = {
    ("calendar_days", None): ("calendar day", "calendar days"),
    ("working_days", None): ("working day", "working days"),
    ("hours", None): ("hour", "hours"),
    ("months", "gregorian"): ("Gregorian month", "Gregorian months"),
    ("months", "hijri"): ("Hijri month", "Hijri months"),
}
IMMEDIATE_TEXT = "immediately"


def period_text(duty: NoticeDuty) -> str | None:
    """The duty's period in words, e.g. "28 calendar days" or "immediately"; ``None`` without
    a period."""
    if duty.immediate:
        return IMMEDIATE_TEXT
    words = _UNIT_WORDS.get((duty.period_unit or "", duty.month_calendar))
    if duty.period_value is None or words is None:
        return None
    return f"{duty.period_value} {words[0] if duty.period_value == 1 else words[1]}"


async def current_register(
    session: AsyncSession, contract_id: uuid.UUID
) -> tuple[uuid.UUID, int] | None:
    """The id and version of the contract's current register version (rulings R25, R27, R27b),
    or ``None`` before any duty is confirmed. Only versions with confirmed duties qualify.

    Only the contract's newest version can be under review: an older version's ``proposed``
    duties can never be decided (``stale_version``). Once the newest version has no proposed
    duty left, it is current. While it still has proposed duties, the current version is the
    latest older version that is fully reviewed (no proposed duty); failing that, the latest
    older version; failing that, the newest version itself (a partly reviewed first version is
    usable). So confirmed duties are not retired before a review is finished, and a complete
    version is preferred over one whose review was abandoned.
    """
    newer = aliased(Register)
    newest = (
        select(func.max(newer.version)).where(newer.contract_id == contract_id).scalar_subquery()
    )
    confirmed = (
        select(NoticeDuty.id)
        .where(NoticeDuty.register_id == Register.id, NoticeDuty.status == "confirmed")
        .exists()
    )
    has_proposed = (
        select(NoticeDuty.id)
        .where(NoticeDuty.register_id == Register.id, NoticeDuty.status == "proposed")
        .exists()
    )
    under_review = and_(Register.version == newest, has_proposed)
    row = (
        await session.execute(
            select(Register.id, Register.version)
            .where(Register.contract_id == contract_id, confirmed)
            .order_by(under_review.asc(), has_proposed.asc(), Register.version.desc())
            .limit(1)
        )
    ).one_or_none()
    return None if row is None else (row.id, row.version)


async def reading_role(session: AsyncSession, contract_id: uuid.UUID) -> ContractRole:
    """Our side when reading the contract's letters (ruling T4-R2): the role its current register
    version was read for, since that is the side its duties' ``owed_by`` is relative to. A role
    change after the register was read does not change it (Review Focus 1). Without a register
    version, the project's role."""
    current = await current_register(session, contract_id)
    if current is None:
        return await role_for_contract(session, contract_id)
    role = (
        await session.execute(select(Register.read_for_role).where(Register.id == current[0]))
    ).scalar_one()
    return cast(ContractRole, role)


async def confirmed_duties(session: AsyncSession, contract_id: uuid.UUID) -> list[NoticeDuty]:
    """The confirmed duties of the contract's current register version (``current_register``):
    the duties letters are read against, events confirmed on and follow-ons proposed from."""
    current = await current_register(session, contract_id)
    if current is None:
        return []
    register_id = current[0]
    rows = await session.execute(
        select(NoticeDuty)
        .where(NoticeDuty.register_id == register_id, NoticeDuty.status == "confirmed")
        .order_by(NoticeDuty.clause_ref, NoticeDuty.id)
    )
    return list(rows.scalars())


# --- Filing a letter --------------------------------------------------------------------


async def letter_contract(
    session: AsyncSession, project_id: uuid.UUID, contract_id: uuid.UUID | None
) -> Contract:
    """The named contract of the project, or the project's main contract."""
    project = (
        await session.execute(select(Project.id).where(Project.id == project_id))
    ).scalar_one_or_none()
    if project is None:
        raise ProjectNotFoundError
    query = select(Contract).where(Contract.project_id == project_id)
    if contract_id is not None:
        query = query.where(Contract.id == contract_id)
    else:
        query = query.where(Contract.is_main)
    contract = (await session.execute(query)).scalar_one_or_none()
    if contract is None:
        raise ContractNotFoundError
    return contract


async def file_letter(
    session: AsyncSession,
    store: ObjectStore,
    user: CurrentUser,
    project_id: uuid.UUID,
    contract_id: uuid.UUID | None,
    title: str,
    data: bytes,
) -> tuple[Letter, Document]:
    """Store the letter PDF, file it against its contract and queue its reading.

    Runs in the caller's tenant transaction; the job becomes visible on commit. The contract
    must have confirmed duties, checked before anything is stored.
    """
    contract = await letter_contract(session, project_id, contract_id)
    if not await confirmed_duties(session, contract.id):
        raise RegisterNotConfirmedError
    document = await ingest_pdf(session, store, user, title, LETTER_DOCUMENT_KIND, data)
    try:
        letter = await _file(session, user, project_id, contract.id, document)
    except BaseException:
        # The transaction rolls back, so the stored PDF would be orphaned: remove it.
        logger.warning(
            "Filing letter failed after its PDF was stored; deleting %s", document.storage_key
        )
        await discard_object(store, document.storage_key)
        raise
    return letter, document


async def _file(
    session: AsyncSession,
    user: CurrentUser,
    project_id: uuid.UUID,
    contract_id: uuid.UUID,
    document: Document,
) -> Letter:
    letter = Letter(
        id=uuid.uuid4(),
        tenant_id=user.tenant_id,
        project_id=project_id,
        contract_id=contract_id,
        document_id=document.id,
        reading_status="queued",
    )
    session.add(letter)
    await session.flush()
    await enqueue(session, user.tenant_id, "read_letter", letter.id)
    await record_event(
        session,
        user,
        "letter.uploaded",
        "letter",
        str(letter.id),
        data={"contract_id": str(contract_id), "document_id": str(document.id)},
    )
    await session.refresh(letter)
    return letter


async def effective_status(session: AsyncSession, letter: Letter) -> tuple[str, str | None]:
    """The letter's reading status and error code as the user should see them."""
    return await shown_status(
        session, "read_letter", letter.id, letter.reading_status, letter.error_code, RUNNING
    )


# --- Reading a letter (worker handler) --------------------------------------------------


@dataclass(frozen=True)
class LetterDuty:
    """A confirmed duty as the letter reading sees it."""

    id: uuid.UUID
    clause_ref: str
    title: str
    kind: str
    trigger: str | None
    period: str | None
    owed_by: OwedBy = "us"  # last, with a default: built positionally (ruling F21)


def owed_by_of(duty: NoticeDuty) -> OwedBy:
    """Whose the duty is; a row not yet flushed reads ``None``, which is ours."""
    return "other_side" if duty.owed_by == "other_side" else "us"


def letter_duty(duty: NoticeDuty) -> LetterDuty:
    return LetterDuty(
        duty.id,
        duty.clause_ref,
        duty.title,
        duty.kind,
        duty.trigger_text,
        period_text(duty),
        owed_by_of(duty),
    )


@dataclass
class LetterInput:
    """What one letter reading reads: the letter and the contract's confirmed duties."""

    contract_id: uuid.UUID
    document_id: uuid.UUID
    title: str
    storage_key: str
    duties: list[LetterDuty]
    role: ContractRole = "contractor"  # the register's read_for_role (``reading_role``)


def duty_order(duties: Iterable[LetterDuty]) -> list[LetterDuty]:
    """The order the prompt lists the duties in: by clause number as people read it (20.2.2
    before 20.2.10, as the register page sorts them), then by id, so the same duties always
    give the same prompt."""
    return sorted(duties, key=lambda d: (natural_key(d.clause_ref), str(d.id)))


def build_request(loaded: LetterInput, pdf_bytes: bytes) -> ExtractRequest:
    """The letter reading request for the letter's PDF."""
    duties = duty_order(loaded.duties)
    return ExtractRequest(
        task=TASK,
        documents=[SourceDocument(loaded.document_id, loaded.title, pdf_bytes)],
        instructions=letter_instructions(
            [(d.clause_ref, d.title, d.kind, d.trigger, d.period, d.owed_by) for d in duties],
            loaded.role,
        ),
        keys=LETTER_KEYS,
    )


@dataclass
class MappedEvents:
    events: list[PossibleEvent]
    uncited: int  # records without a citation to the letter, plus the model's own count
    invalid: int  # cited records with unusable values


def map_result(
    tenant_id: uuid.UUID, letter_id: uuid.UUID, loaded: LetterInput, result: ExtractResult
) -> MappedEvents:
    """A finished reading's records as proposed events; uncited and invalid ones dropped."""
    events: list[PossibleEvent] = []
    uncited = invalid = 0
    for record in result.records:
        citations = [c for c in record.citations if c.document_id == loaded.document_id]
        if not citations:
            uncited += 1  # never shown without a citation to the letter
            continue
        try:
            events.append(_event(tenant_id, letter_id, loaded, record, citations))
        except _Invalid:
            invalid += 1
    return MappedEvents(events, result.uncited_count + uncited, invalid)


class _Invalid(Exception):
    pass


def _blank(value: str | None) -> str | None:
    if value is None or value.strip().lower() in _EMPTY:
        return None
    return value.strip()


def normalise_ref(clause_ref: str) -> str:
    """A clause reference without its "Sub-Clause"/"البند" prefix, spacing or case."""
    cleaned = _REF_PREFIX_RE.sub("", ascii_digits(clause_ref.strip()))
    return re.sub(r"\s+", "", cleaned).rstrip(".:").lower()


def _match_duty(
    duties: list[LetterDuty], clause_ref: str | None, kind: str, side: OwedBy | None = None
) -> uuid.UUID | None:
    """The confirmed duty an event relates to; ``None`` when unknown or ambiguous.

    The event's kind says which sides' duties it can relate to. A trigger's ``side`` (when the
    letter record gives one) only breaks a tie (ruling T4-R1): when one duty of the kind fits
    the clause, it is matched whatever side the record names; when there is one on each side
    (an F2 pair), the side picks one, and without a side the reviewer chooses.
    """
    if clause_ref is None:
        return None
    wanted = normalise_ref(clause_ref)
    candidates = [d for d in duties if normalise_ref(d.clause_ref) == wanted]
    for duty_kind, sides in _duty_steps(kind):
        matches = [d for d in candidates if d.kind == duty_kind and d.owed_by in sides]
        if len(matches) == 1:
            return matches[0].id
        if not matches:
            continue
        # Several duties of one kind under one clause: a trigger's side picks one (an F2
        # pair); otherwise the reviewer chooses.
        if kind == "trigger" and side is not None:
            on_side = [d for d in matches if d.owed_by == side]
            if len(on_side) == 1:
                return on_side[0].id
        return None
    return None


def _duty_steps(kind: str) -> list[tuple[str, frozenset[OwedBy]]]:
    """The duty kinds an event can relate to, in order of preference, each with the sides its
    duty may be on. One step holds both sides, so a duty of that kind on each is a tie."""
    steps: dict[str, set[OwedBy]] = {}
    for (event_kind, owed), duty_kinds in _DUTY_KINDS_FOR_EVENT.items():
        if event_kind != kind:
            continue
        for duty_kind in duty_kinds:
            steps.setdefault(duty_kind, set()).add(owed)
    return [(duty_kind, frozenset(sides)) for duty_kind, sides in steps.items()]


def _event_date(raw: str | None, raw_text: str | None) -> date | None:
    """The stated ISO date if valid; else the Hijri date text converted; else ``None``."""
    if raw is not None and _ISO_DATE_RE.match(raw):
        try:
            return date.fromisoformat(raw)
        except ValueError:
            pass
    return parse_hijri_text(raw_text) if raw_text else None


MAX_CLAIMED_DAYS = 100_000  # a larger number is a misreading, and must fit the column
MAX_ACTIVITY_CODES = 20


def _claimed_days(raw: str | None) -> int | None:
    """A whole, non-negative number of days as text; anything else is not stated."""
    text = ascii_digits(raw).strip() if raw else ""
    if not re.fullmatch(r"[0-9]+", text):
        return None
    days = int(text)
    return days if days <= MAX_CLAIMED_DAYS else None


def _activity_codes(raw: str | None) -> list[str]:
    """Comma-separated activity IDs, stripped, empty ones dropped, at most 20."""
    if raw is None:
        return []
    return [c for c in (part.strip() for part in raw.split(",")) if c][:MAX_ACTIVITY_CODES]


def _citation_json(c: Citation) -> dict[str, Any]:
    return {**asdict(c), "document_id": str(c.document_id)}


def _event(
    tenant_id: uuid.UUID,
    letter_id: uuid.UUID,
    loaded: LetterInput,
    record: ExtractedRecord,
    citations: list[Citation],
) -> PossibleEvent:
    """Map one model record to a proposed event; raises ``_Invalid`` for unusable values."""
    f = record.fields
    kind = (_blank(f.get("kind")) or "").lower()
    what = _blank(f.get("what"))
    confidence = (_blank(f.get("confidence")) or "low").lower()
    if kind not in EVENT_KINDS or what is None or confidence not in CONFIDENCES:
        raise _Invalid
    date_text = _blank(f.get("event_date_text"))
    return PossibleEvent(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        letter_id=letter_id,
        contract_id=loaded.contract_id,
        duty_id=_match_duty(
            loaded.duties,
            _blank(f.get("duty_clause_ref")),
            kind,
            # Any other value counts as not stated; only a trigger's side is used.
            _SIDES.get((_blank(f.get("side")) or "").lower()),
        ),
        kind=kind,
        what=what,
        event_date=_event_date(_blank(f.get("event_date")), date_text),
        event_date_text=date_text,
        confidence=confidence,
        claimed_days=_claimed_days(_blank(f.get("claimed_days"))),
        activity_codes=_activity_codes(_blank(f.get("activity_codes"))),
        citations=[_citation_json(c) for c in citations],
        source="ai",
        status="proposed",
    )


async def _load(job: ClaimedJob) -> LetterInput | None:
    async with tenant_session(job.tenant_id) as session:
        letter = (
            await session.execute(select(Letter).where(Letter.id == job.ref_id).with_for_update())
        ).scalar_one_or_none()
        if letter is None:
            logger.warning("Letter %s of job %s does not exist; nothing to do", job.ref_id, job.id)
            return None
        document = (
            await session.execute(select(Document).where(Document.id == letter.document_id))
        ).scalar_one()
        duties = await confirmed_duties(session, letter.contract_id)
        if not duties:
            letter.reading_status, letter.error_code = "failed", "register_not_confirmed"
            return None
        letter.reading_status, letter.error_code = "reading", None
        return LetterInput(
            contract_id=letter.contract_id,
            document_id=document.id,
            title=document.title,
            storage_key=document.storage_key,
            duties=[letter_duty(d) for d in duties],
            role=await reading_role(session, letter.contract_id),
        )


async def _call_model(
    ctx: "WorkerContext", tenant_id: uuid.UUID, loaded: LetterInput
) -> ExtractResult:
    try:
        pdf_bytes = await ctx.store.get(loaded.storage_key)
    except Exception as exc:
        raise ReadingError("storage_unavailable") from exc
    request = build_request(loaded, pdf_bytes)
    backend = await ctx.backends.for_tenant(tenant_id)
    try:
        return await asyncio.wait_for(backend.extract(request), timeout=MODEL_TIMEOUT_SECONDS)
    except TimeoutError as exc:
        raise ReadingError("timeout") from exc
    except Exception as exc:  # a backend bug or network fault; its message may quote text
        raise ReadingError("ai_unavailable") from exc


async def _store(job: ClaimedJob, loaded: LetterInput, result: ExtractResult) -> None:
    async with tenant_session(job.tenant_id) as session:
        letter = (
            await session.execute(select(Letter).where(Letter.id == job.ref_id).with_for_update())
        ).scalar_one_or_none()
        if letter is None:
            return  # removed meanwhile
        letter.model = result.model
        # Where it came from: stored only on a reading that ends done (set below), never on a
        # failure. Uncited parts dropped from a done reading do not make it a failure.
        letter.ai_provider = None
        letter.ai_verification = None
        if result.status != "done":
            letter.reading_status = "failed"
            letter.error_code = (
                "refused" if result.status == "refused" else result.error_code or "ai_unavailable"
            )
            logger.info("Letter %s reading failed: %s", letter.id, letter.error_code)
            return

        mapped = map_result(job.tenant_id, letter.id, loaded, result)
        events, invalid = mapped.events, mapped.invalid
        # A rerun replaces only what an earlier run proposed and nobody has decided.
        await session.execute(
            delete(PossibleEvent).where(
                PossibleEvent.letter_id == letter.id,
                PossibleEvent.source == "ai",
                PossibleEvent.status == "proposed",
            )
        )
        session.add_all(events)
        letter.ai_provider = result.provider
        letter.ai_verification = result.verification
        letter.reading_status = "done"
        letter.error_code = None
        letter.uncited_count = mapped.uncited
        letter.invalid_count = invalid
        await session.flush()
        worker = CurrentUser(
            user_id=WORKER_ACTOR, tenant_id=job.tenant_id, email="", roles=frozenset()
        )
        await record_event(
            session,
            worker,
            "letter.events_proposed",
            "letter",
            str(letter.id),
            data={
                "event_ids": [str(e.id) for e in events],
                "uncited_count": letter.uncited_count,
                "invalid_count": invalid,
            },
        )
        logger.info(
            "Letter %s read: %d events, %d uncited, %d invalid",
            letter.id,
            len(events),
            letter.uncited_count,
            invalid,
        )


async def mark_failed(job: ClaimedJob, code: str) -> None:
    await mark_row_failed(job, Letter.reading_status, RUNNING, code)


async def read_letter(job: ClaimedJob, ctx: "WorkerContext") -> None:
    """Worker handler for ``read_letter`` jobs (``job.ref_id`` is the letter id).

    A failing step raises so the worker retries with backoff; on the job's final attempt the
    letter is marked ``failed`` with a short code first. A refused or failed model answer marks
    it ``failed`` at once.
    """
    await run_ai_job(job, lambda: _read(job, ctx), mark_failed)


async def _read(job: ClaimedJob, ctx: "WorkerContext") -> None:
    loaded = await _load(job)
    if loaded is None:
        return
    result = await _call_model(ctx, job.tenant_id, loaded)
    await _store(job, loaded, result)


# --- Deciding events --------------------------------------------------------------------


async def add_manual_event(
    session: AsyncSession,
    user: CurrentUser,
    contract_id: uuid.UUID,
    duty_id: uuid.UUID,
    what: str,
    event_date: date,
    *,
    as_their_notice: bool = False,
) -> PossibleEvent:
    """A person's own event against a confirmed duty of the contract's current register.

    On our duty it is a trigger, or a received notice for a duty to reply. On the other side's
    duty it is their own notice (``other_side_notice``) when the person marks it so, else a
    trigger (which starts a watching clock). Only a notice or claim duty of the other side can
    take their notice.
    """
    contract = (
        await session.execute(select(Contract.id).where(Contract.id == contract_id))
    ).scalar_one_or_none()
    if contract is None:
        raise ContractNotFoundError
    duty = next((d for d in await confirmed_duties(session, contract_id) if d.id == duty_id), None)
    if duty is None:
        raise InvalidDutyError
    theirs = owed_by_of(duty) == "other_side"
    # Their own notice relates to a notice or claim they owe, as in letter matching.
    if as_their_notice and not (theirs and duty.kind in _THEIR_NOTICE_KINDS):
        raise NotTheirDutyError
    if theirs:
        kind = "other_side_notice" if as_their_notice else "trigger"
    else:
        kind = "received_notice" if duty.kind == "reply_to_received" else "trigger"
    event = PossibleEvent(
        id=uuid.uuid4(),
        tenant_id=user.tenant_id,
        letter_id=None,
        contract_id=contract_id,
        duty_id=duty.id,
        kind=kind,
        what=what,
        event_date=event_date,
        citations=[],
        source="manual",
        status="proposed",
    )
    session.add(event)
    await session.flush()
    await record_event(
        session,
        user,
        "event.created",
        "event",
        str(event.id),
        data={
            "contract_id": str(contract_id),
            "duty_id": str(duty.id),
            "clause_ref": duty.clause_ref,
            "source": "manual",
            "kind": kind,
            "event_date": event_date.isoformat(),
        },
    )
    await session.refresh(event)
    return event


async def dismiss_event(
    session: AsyncSession, user: CurrentUser, event_id: uuid.UUID, reason: str
) -> PossibleEvent | None:
    """Dismiss a proposed event with a reason; ``None`` when there is no such event."""
    event = (
        await session.execute(
            select(PossibleEvent).where(PossibleEvent.id == event_id).with_for_update()
        )
    ).scalar_one_or_none()
    if event is None:
        return None
    if event.status != "proposed":
        raise AlreadyDecidedError
    event.status = "dismissed"
    event.dismiss_reason = reason
    event.decided_by = user.user_id
    event.decided_at = func.now()
    await session.flush()
    await record_event(
        session,
        user,
        "event.dismissed",
        "event",
        str(event.id),
        data={
            "contract_id": str(event.contract_id),
            "letter_id": str(event.letter_id) if event.letter_id else None,
            "source": event.source,
            "reason": reason,
        },
    )
    await session.refresh(event)
    return event
