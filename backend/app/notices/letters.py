"""Letters: file a project letter, read it for possible events, and decide those events.

A letter is read against the contract's confirmed notice duties (those of the latest register
version that has confirmed duties; versions are never mixed). The model proposes triggering
events and received notices; every proposed event cites the letter, and an uncited one is
dropped and counted. The handler follows the worker rule: load in one short transaction, call
the model with no connection held, store in a new transaction. Re-running it replaces only the
letter's AI-proposed, undecided events. Model output and letter text never go into exceptions
or logs; only counts and short error codes do.
"""

import asyncio
import logging
import re
import unicodedata
import uuid
from dataclasses import asdict, dataclass
from datetime import date
from typing import TYPE_CHECKING, Any

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.types import Citation, ExtractedRecord, ExtractRequest, ExtractResult, SourceDocument
from app.audit import record_event
from app.auth import CurrentUser
from app.db import tenant_session
from app.documents.intake import ingest_pdf
from app.documents.models import Document
from app.documents.storage import ObjectStore
from app.notices.calendar import from_hijri
from app.notices.models import NoticeDuty, PossibleEvent, Register
from app.notices.prompts import LETTER_KEYS, letter_instructions
from app.projects.models import Contract, Letter, Project
from app.worker.queue import MAX_ATTEMPTS, ClaimedJob, enqueue

if TYPE_CHECKING:  # app.worker.handlers imports this module to register the handler
    from app.worker.handlers import WorkerContext

logger = logging.getLogger(__name__)

TASK = "letter_events"
LETTER_DOCUMENT_KIND = "correspondence"
# The job lease is 15 minutes: a slower model call fails into a retry instead of being
# reclaimed by another worker while it is still running.
MODEL_TIMEOUT_SECONDS: float = 14 * 60
WORKER_ACTOR = "system:read_letter"

EVENT_KINDS = ("trigger", "received_notice")
CONFIDENCES = ("low", "medium", "high")
# The duty kinds an event of each kind can relate to, in order of preference.
_DUTY_KINDS_FOR_EVENT = {
    "trigger": ("notice_to_send", "claim"),
    "received_notice": ("reply_to_received",),
}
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


class AlreadyDecidedError(Exception):
    """The event has already been confirmed or dismissed."""


class ReadingError(Exception):
    """A step of the reading failed; the message is a short code, never letter text."""


# --- Hijri date text --------------------------------------------------------------------

_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "0123456789" * 2)
_ARABIC_LETTERS = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ة": "ه", "ى": "ي"})
_ARABIC_MARKS_RE = re.compile("[ـً-ٰٟ]")  # tatweel and harakat
_NAME_DROP_RE = re.compile(r"[^a-zء-ي]")


def _name_key(value: str) -> str:
    """A month name or filler word folded to letters only (case, marks, spelling variants)."""
    folded = _ARABIC_MARKS_RE.sub("", value.lower()).translate(_ARABIC_LETTERS)
    return _NAME_DROP_RE.sub("", folded)


def _combos(firsts: tuple[str, ...], links: tuple[str, ...], seconds: tuple[str, ...]) -> set[str]:
    return {f + link + s for f in firsts for link in links for s in seconds}


_LINKS = ("", "al", "ul", "el", "l", "ath", "as", "us", "uth")
_FIRST = ("awwal", "awal", "ula", "oula", "ulaa", "oola", "i")
_SECOND = ("akhir", "akhirah", "akhira", "akhar", "thani", "thaniyah", "thaniya", "sani", "ii")
_RABI = ("rabi", "rabia", "rabee", "rabiu")
_JUMADA = ("jumada", "jumadi", "jamada", "jamadi", "jumaada")
_DHU = ("dhu", "dhul", "dhi", "zu", "zul", "zi", "thu", "thul", "du", "dul", "dhou")
_AR_RABI_FIRST = ("الاول", "اول", "الاولي", "اولي")
_AR_SECOND = ("الاخر", "اخر", "الاخره", "اخره", "الثاني", "ثاني", "الثانيه", "ثانيه")
_AR_DHU = ("ذو", "ذي", "ذا")

# Umm al-Qura month names: English transliterations and Arabic, as _name_key folds them.
_MONTH_VARIANTS: dict[int, set[str]] = {
    1: {"muharram", "moharram", "muharam", "almuharram", "محرم", "المحرم"},
    2: {"safar", "saphar", "safer", "صفر"},
    3: _combos(_RABI, _LINKS, _FIRST) | _combos(("ربيع",), ("",), _AR_RABI_FIRST),
    4: _combos(_RABI, _LINKS, _SECOND) | _combos(("ربيع",), ("",), _AR_SECOND),
    5: _combos(_JUMADA, _LINKS, _FIRST)
    | _combos(("جمادي", "جماد"), ("",), ("الاولي", "اولي", "الاول", "اول")),
    6: _combos(_JUMADA, _LINKS, _SECOND) | _combos(("جمادي", "جماد"), ("",), _AR_SECOND),
    7: {"rajab", "rajjab", "رجب"},
    8: {"shaban", "shaaban", "shabaan", "shaabaan", "شعبان"},
    9: {"ramadan", "ramadhan", "ramazan", "ramzan", "ramadaan", "رمضان"},
    10: {"shawwal", "shawal", "shawaal", "شوال"},
    11: _combos(_DHU, ("", "al", "l", "el"), ("qadah", "qada", "qaada", "qaadah", "qidah", "qida"))
    | _combos(_AR_DHU, ("",), ("القعده", "قعده")),
    12: _combos(_DHU, ("", "al", "l", "el"), ("hijjah", "hijja", "hijah", "hija", "hajj"))
    | _combos(_AR_DHU, ("",), ("الحجه", "حجه")),
}


def _month_table() -> dict[str, int]:
    table: dict[str, int] = {}
    for month, variants in _MONTH_VARIANTS.items():
        for variant in variants:
            if table.setdefault(variant, month) != month:
                raise RuntimeError(f"Hijri month spelling {variant!r} names two months")
    return table


_MONTHS = _month_table()
_HIJRI_MARKERS = frozenset({"ah", "h", "ه", "هجري", "هجريه"})
_FILLERS = _HIJRI_MARKERS | {"of", "the", "year", "عام", "لعام", "سنه", "لسنه", "من", "في"}
_ORDINAL_RE = re.compile(r"(\d+)\s*(?:st|nd|rd|th)\b", re.I)
_NUMERIC_RE = re.compile(r"^\s*(\d{1,4})\s*[/.\-]\s*(\d{1,2})\s*[/.\-]\s*(\d{1,4})\s*(.*)$")


def _hijri_or_none(year: int, month: int, day: int) -> date | None:
    try:
        return from_hijri(year, month, day)
    except ValueError:  # no such day, or outside the Umm al-Qura table
        return None


def _words(value: str) -> list[str]:
    return [key for word in re.split(r"[\s,،]+", value) if (key := _name_key(word))]


def parse_hijri_text(text: str) -> date | None:
    """The Gregorian date of a Hijri (Umm al-Qura) date written in a letter, else ``None``.

    Accepts a day, a month name and a year in any order ("12 Jumada I 1448",
    "١٢ جمادى الأولى ١٤٤٨هـ", "Jumada al-Ula 12, 1448 AH"), Arabic-Indic digits, and common
    transliterations of the month names. A numeric date ("1448/05/12") counts only with a Hijri
    marker (هـ or AH). Anything else, or a date outside the table, gives ``None``.
    """
    value = unicodedata.normalize("NFKC", text).translate(_DIGITS)
    numeric = _NUMERIC_RE.match(value)
    if numeric is not None:
        first, month, last, rest = numeric.groups()
        rest_words = _words(rest)
        if not rest_words or not set(rest_words) <= _HIJRI_MARKERS:
            return None
        if len(first) == 4 and len(last) <= 2:
            return _hijri_or_none(int(first), int(month), int(last))
        if len(last) == 4 and len(first) <= 2:
            return _hijri_or_none(int(last), int(month), int(first))
        return None

    value = _ORDINAL_RE.sub(r"\1", value)
    numbers = re.findall(r"\d+", value)
    years = [n for n in numbers if len(n) == 4]
    days = [n for n in numbers if len(n) <= 2]
    if len(numbers) != 2 or len(years) != 1 or len(days) != 1:
        return None
    name = "".join(w for w in _words(re.sub(r"\d+", " ", value)) if w not in _FILLERS)
    month_number = _MONTHS.get(name)
    if month_number is None:
        return None
    return _hijri_or_none(int(years[0]), month_number, int(days[0]))


# --- Confirmed duties -------------------------------------------------------------------

_UNIT_WORDS = {
    ("calendar_days", None): ("calendar day", "calendar days"),
    ("working_days", None): ("working day", "working days"),
    ("months", "gregorian"): ("Gregorian month", "Gregorian months"),
    ("months", "hijri"): ("Hijri month", "Hijri months"),
}


def period_text(duty: NoticeDuty) -> str | None:
    """The duty's period in words, e.g. "28 calendar days"; ``None`` without a period."""
    words = _UNIT_WORDS.get((duty.period_unit or "", duty.month_calendar))
    if duty.period_value is None or words is None:
        return None
    return f"{duty.period_value} {words[0] if duty.period_value == 1 else words[1]}"


async def confirmed_duties(session: AsyncSession, contract_id: uuid.UUID) -> list[NoticeDuty]:
    """The confirmed duties of the contract's latest register version that has any."""
    register_id = (
        await session.execute(
            select(Register.id)
            .join(NoticeDuty, NoticeDuty.register_id == Register.id)
            .where(Register.contract_id == contract_id, NoticeDuty.status == "confirmed")
            .order_by(Register.version.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if register_id is None:
        return []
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
    letter = Letter(
        id=uuid.uuid4(),
        tenant_id=user.tenant_id,
        project_id=project_id,
        contract_id=contract.id,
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
        data={"contract_id": str(contract.id), "document_id": str(document.id)},
    )
    await session.refresh(letter)
    return letter, document


async def _reading_job_failed(session: AsyncSession, letter_id: uuid.UUID) -> bool:
    """True when the letter's job ended without the handler finishing it (worker died)."""
    status = (
        await session.execute(
            text(
                "select status from jobs where kind = 'read_letter' and ref_id = :r "
                "order by created_at desc limit 1"
            ),
            {"r": letter_id},
        )
    ).scalar_one_or_none()
    return status is None or status == "failed"


async def effective_status(session: AsyncSession, letter: Letter) -> tuple[str, str | None]:
    """The letter's reading status and error code as the user should see them."""
    if letter.reading_status in ("queued", "reading") and await _reading_job_failed(
        session, letter.id
    ):
        return "failed", "interrupted"
    return letter.reading_status, letter.error_code


# --- Reading a letter (worker handler) --------------------------------------------------


@dataclass(frozen=True)
class _Duty:
    id: uuid.UUID
    clause_ref: str
    title: str
    kind: str
    trigger: str | None
    period: str | None


@dataclass
class _Loaded:
    contract_id: uuid.UUID
    document_id: uuid.UUID
    title: str
    storage_key: str
    duties: list[_Duty]


class _Invalid(Exception):
    pass


def _blank(value: str | None) -> str | None:
    if value is None or value.strip().lower() in _EMPTY:
        return None
    return value.strip()


def normalise_ref(clause_ref: str) -> str:
    """A clause reference without its "Sub-Clause"/"البند" prefix, spacing or case."""
    cleaned = _REF_PREFIX_RE.sub("", clause_ref.strip().translate(_DIGITS))
    return re.sub(r"\s+", "", cleaned).rstrip(".:").lower()


def _match_duty(duties: list[_Duty], clause_ref: str | None, kind: str) -> uuid.UUID | None:
    """The confirmed duty an event relates to; ``None`` when unknown or ambiguous."""
    if clause_ref is None:
        return None
    wanted = normalise_ref(clause_ref)
    candidates = [d for d in duties if normalise_ref(d.clause_ref) == wanted]
    for duty_kind in _DUTY_KINDS_FOR_EVENT[kind]:
        matches = [d for d in candidates if d.kind == duty_kind]
        if len(matches) == 1:
            return matches[0].id
        if matches:
            return None  # several duties of one kind under one clause: the reviewer chooses
    return None


def _event_date(raw: str | None, raw_text: str | None) -> date | None:
    """The stated ISO date if valid; else the Hijri date text converted; else ``None``."""
    if raw is not None and _ISO_DATE_RE.match(raw):
        try:
            return date.fromisoformat(raw)
        except ValueError:
            pass
    return parse_hijri_text(raw_text) if raw_text else None


def _citation_json(c: Citation) -> dict[str, Any]:
    return {**asdict(c), "document_id": str(c.document_id)}


def _event(
    tenant_id: uuid.UUID,
    letter_id: uuid.UUID,
    loaded: _Loaded,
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
        duty_id=_match_duty(loaded.duties, _blank(f.get("duty_clause_ref")), kind),
        kind=kind,
        what=what,
        event_date=_event_date(_blank(f.get("event_date")), date_text),
        event_date_text=date_text,
        confidence=confidence,
        citations=[_citation_json(c) for c in citations],
        source="ai",
        status="proposed",
    )


async def _load(job: ClaimedJob) -> _Loaded | None:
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
        return _Loaded(
            contract_id=letter.contract_id,
            document_id=document.id,
            title=document.title,
            storage_key=document.storage_key,
            duties=[
                _Duty(d.id, d.clause_ref, d.title, d.kind, d.trigger_text, period_text(d))
                for d in duties
            ],
        )


async def _call_model(ctx: "WorkerContext", loaded: _Loaded) -> ExtractResult:
    try:
        pdf_bytes = await ctx.store.get(loaded.storage_key)
    except Exception as exc:
        raise ReadingError("storage_unavailable") from exc
    request = ExtractRequest(
        task=TASK,
        documents=[SourceDocument(loaded.document_id, loaded.title, pdf_bytes)],
        instructions=letter_instructions(
            [(d.clause_ref, d.title, d.kind, d.trigger, d.period) for d in loaded.duties]
        ),
        keys=LETTER_KEYS,
    )
    try:
        return await asyncio.wait_for(ctx.backend.extract(request), timeout=MODEL_TIMEOUT_SECONDS)
    except TimeoutError as exc:
        raise ReadingError("timeout") from exc
    except Exception as exc:  # a backend bug or network fault; its message may quote text
        raise ReadingError("ai_unavailable") from exc


async def _store(job: ClaimedJob, loaded: _Loaded, result: ExtractResult) -> None:
    async with tenant_session(job.tenant_id) as session:
        letter = (
            await session.execute(select(Letter).where(Letter.id == job.ref_id).with_for_update())
        ).scalar_one_or_none()
        if letter is None:
            return  # removed meanwhile
        letter.model = result.model
        if result.status != "done":
            letter.reading_status = "failed"
            letter.error_code = (
                "refused" if result.status == "refused" else result.error_code or "ai_unavailable"
            )
            logger.info("Letter %s reading failed: %s", letter.id, letter.error_code)
            return

        events: list[PossibleEvent] = []
        uncited = invalid = 0
        for record in result.records:
            citations = [c for c in record.citations if c.document_id == loaded.document_id]
            if not citations:
                uncited += 1  # never shown without a citation to the letter
                continue
            try:
                events.append(_event(job.tenant_id, letter.id, loaded, record, citations))
            except _Invalid:
                invalid += 1
        # A rerun replaces only what an earlier run proposed and nobody has decided.
        await session.execute(
            delete(PossibleEvent).where(
                PossibleEvent.letter_id == letter.id,
                PossibleEvent.source == "ai",
                PossibleEvent.status == "proposed",
            )
        )
        session.add_all(events)
        letter.reading_status = "done"
        letter.error_code = None
        letter.uncited_count = result.uncited_count + uncited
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


async def _mark_failed(job: ClaimedJob, code: str) -> None:
    async with tenant_session(job.tenant_id) as session:
        await session.execute(
            update(Letter)
            .where(Letter.id == job.ref_id, Letter.reading_status.in_(("queued", "reading")))
            .values(reading_status="failed", error_code=code)
        )


async def read_letter(job: ClaimedJob, ctx: "WorkerContext") -> None:
    """Worker handler for ``read_letter`` jobs (``job.ref_id`` is the letter id).

    A failing step raises so the worker retries with backoff; on the job's final attempt the
    letter is marked ``failed`` with a short code first. A refused or failed model answer marks
    it ``failed`` at once.
    """
    try:
        loaded = await _load(job)
        if loaded is None:
            return
        result = await _call_model(ctx, loaded)
        await _store(job, loaded, result)
    except Exception as exc:
        if job.attempts >= MAX_ATTEMPTS:
            code = str(exc) if isinstance(exc, ReadingError) else "internal_error"
            try:
                await _mark_failed(job, code)
            except Exception as mark_exc:
                logger.warning(
                    "Could not mark letter %s failed: %s", job.ref_id, type(mark_exc).__name__
                )
        raise


# --- Deciding events --------------------------------------------------------------------


async def add_manual_event(
    session: AsyncSession,
    user: CurrentUser,
    contract_id: uuid.UUID,
    duty_id: uuid.UUID,
    what: str,
    event_date: date,
) -> PossibleEvent:
    """A person's own event against a confirmed duty of the contract's current register."""
    contract = (
        await session.execute(select(Contract.id).where(Contract.id == contract_id))
    ).scalar_one_or_none()
    if contract is None:
        raise ContractNotFoundError
    duty = next((d for d in await confirmed_duties(session, contract_id) if d.id == duty_id), None)
    if duty is None:
        raise InvalidDutyError
    event = PossibleEvent(
        id=uuid.uuid4(),
        tenant_id=user.tenant_id,
        letter_id=None,
        contract_id=contract_id,
        duty_id=duty.id,
        kind="received_notice" if duty.kind == "reply_to_received" else "trigger",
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
