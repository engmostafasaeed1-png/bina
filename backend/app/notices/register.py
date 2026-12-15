"""Notice register extraction: start it, run it in the worker, keep the checklist cross-check.

The handler follows the worker rule: load under row-level security in one short transaction,
call the model with no connection held, then store the result in a new transaction. It is safe
to run twice (a job can rerun after an interruption): a register that is no longer
``reading`` is left alone, and duties are written in the same transaction that marks the
register ``ready``. Model output and document text never go into exceptions or logs; only
counts and short error codes do.
"""

import asyncio
import logging
import re
import uuid
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Any, cast, get_args

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.types import Citation, ExtractedRecord, ExtractRequest, ExtractResult, SourceDocument
from app.audit import record_event
from app.auth import CurrentUser
from app.db import tenant_session
from app.documents.models import Document
from app.notices.calendar import MonthCalendar, Period, PeriodUnit, ascii_digits
from app.notices.checklists import Checklist, DutyKind, checklist_for_form
from app.notices.models import NoticeDuty, Register
from app.notices.prompts import REGISTER_KEYS, register_instructions
from app.notices.sides import OwedBy, PartyLabel, owed_by_for, role_for_contract
from app.projects.models import Contract, ContractDocument, ContractRole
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

TASK = "notice_register"
RUNNING = ("reading",)  # register statuses while its extraction job runs
# The job lease is 15 minutes: a slower model call fails into a retry instead of being
# reclaimed by another worker while it is still running.
MODEL_TIMEOUT_SECONDS: float = 14 * 60
UAE_TIME_BAR_NOTE = "UAE law may soften this time bar; check with counsel."
# Duties whose lateness can bar a claim: ours, and the other side's (a possible defence).
TIME_BAR_KINDS = frozenset({"notice_to_send", "claim"})
# On the employer's side an "either party" notice or claim is two duties: our claims, and the
# claims the other side may make against us (ruling F2). A contractor keeps one, ours.
SPLIT_EITHER_KINDS = frozenset({"notice_to_send", "claim"})
SPLIT_EITHER_ROLES: frozenset[ContractRole] = frozenset({"employer", "employer_agent"})

# Particular Conditions are read first, then the General Conditions, then the rest.
ROLE_ORDER = ("particular_conditions", "general_conditions", "appendix", "other")
_EMPTY = frozenset({"", "none", "n/a", "na", "-", "null", "nil"})
_NATURAL_RE = re.compile(r"(\d+)")


class ContractNotFoundError(Exception):
    """The contract does not exist for this tenant."""


class NoDocumentsError(Exception):
    """The contract has no attached documents to read."""


class RegisterInProgressError(Exception):
    """An extraction of this contract is still reading."""


class ExtractionError(JobStepError):
    """A step of the extraction failed; the message is a short code, never document text."""


def natural_key(clause_ref: str) -> list[Any]:
    """Sort key so that 20.2.2 comes before 20.2.10."""
    parts = (p for p in _NATURAL_RE.split(clause_ref) if p)
    return [(0, int(p), "") if p.isdecimal() else (1, 0, p.lower()) for p in parts]


async def effective_status(session: AsyncSession, register: Register) -> tuple[str, str | None]:
    """The register's status and error code as the user should see them."""
    return await shown_status(
        session, "extract_register", register.id, register.status, register.error_code, RUNNING
    )


async def start_extraction(
    session: AsyncSession, user: CurrentUser, contract_id: uuid.UUID
) -> Register:
    """Create the next register version as ``reading`` and queue its extraction job.

    Runs in the caller's tenant transaction; the job becomes visible on commit.
    """
    # Lock the contract so two requests cannot both start a version.
    contract = (
        await session.execute(select(Contract).where(Contract.id == contract_id).with_for_update())
    ).scalar_one_or_none()
    if contract is None:
        raise ContractNotFoundError
    # The side the register is read for is fixed now, not when the job runs (ruling F20).
    read_for_role = await role_for_contract(session, contract_id)
    roles = list(
        (
            await session.execute(
                select(ContractDocument.role).where(ContractDocument.contract_id == contract_id)
            )
        ).scalars()
    )
    if not roles:
        raise NoDocumentsError
    reading = (
        await session.execute(
            select(Register).where(
                Register.contract_id == contract_id, Register.status == "reading"
            )
        )
    ).scalar_one_or_none()
    if reading is not None:
        if not await latest_job_failed(session, "extract_register", reading.id):
            raise RegisterInProgressError
        reading.status, reading.error_code = "failed", INTERRUPTED
        await session.flush()
    latest = (
        await session.execute(
            select(func.max(Register.version)).where(Register.contract_id == contract_id)
        )
    ).scalar_one()
    register = Register(
        id=uuid.uuid4(),
        tenant_id=user.tenant_id,
        contract_id=contract_id,
        version=(latest or 0) + 1,
        status="reading",
        gc_missing="general_conditions" not in roles,
        read_for_role=read_for_role,
    )
    session.add(register)
    await session.flush()
    await enqueue(session, user.tenant_id, "extract_register", register.id)
    await record_event(
        session,
        user,
        "register.extraction_started",
        "contract",
        str(contract_id),
        data={"register_id": str(register.id), "version": register.version},
    )
    await session.refresh(register)
    return register


@dataclass
class RegisterSource:
    """One document of the contract as the extraction reads it."""

    document_id: uuid.UUID
    title: str
    role: str
    storage_key: str = ""


@dataclass
class RegisterInput:
    """What one extraction reads: the contract's form and law, its documents, and our side."""

    contract_id: uuid.UUID
    form: str
    governing_law: str
    sources: list[RegisterSource]  # in reading order
    gc_missing: bool
    role: ContractRole = "contractor"  # the register's read_for_role


def reading_order(sources: Iterable[RegisterSource]) -> list[RegisterSource]:
    """Particular Conditions first, then General Conditions, appendices, the rest; then title."""
    return sorted(sources, key=lambda s: (ROLE_ORDER.index(s.role), s.title, str(s.document_id)))


def build_request(loaded: RegisterInput, documents: list[SourceDocument]) -> ExtractRequest:
    """The extraction request; ``documents`` hold the PDFs of ``loaded.sources``, in order."""
    return ExtractRequest(
        task=TASK,
        documents=documents,
        instructions=register_instructions(
            [(s.title, s.role) for s in loaded.sources],
            checklist_for_form(loaded.form),
            loaded.gc_missing,
            role=loaded.role,
        ),
        keys=REGISTER_KEYS,
    )


@dataclass
class MappedDuties:
    duties: list[NoticeDuty]
    uncited: int  # records without a citation to a sent document, plus the model's own count
    invalid: int  # cited records with unusable values
    unstated_party: int = 0  # duties whose owing party was missing or unknown (taken as ours)


def map_result(
    tenant_id: uuid.UUID, register_id: uuid.UUID, loaded: RegisterInput, result: ExtractResult
) -> MappedDuties:
    """A finished extraction's records as proposed duties; uncited and invalid ones dropped."""
    checklist = checklist_for_form(loaded.form)
    known = {s.document_id for s in loaded.sources}
    duties: list[NoticeDuty] = []
    uncited = invalid = 0
    for record in result.records:
        citations = [c for c in record.citations if c.document_id in known]
        if not citations:
            uncited += 1
            continue
        try:
            duties += _duties(tenant_id, register_id, loaded, checklist, record, citations)
        except _Invalid:
            invalid += 1
    duties = drop_duplicates(duties)
    unstated = sum(d.owing_party is None for d in duties)
    return MappedDuties(duties, result.uncited_count + uncited, invalid, unstated)


def _same_text(value: str | None) -> str:
    return " ".join(ascii_digits(value or "").split()).casefold()


def duplicate_key(duty: NoticeDuty) -> tuple[Any, ...]:
    """What makes two proposed duties the same duty: the clause, kind, whose it is, the owing
    party, title, trigger, period and checklist item. Spacing, case and the digits' script are
    ignored."""
    return (
        _same_text(duty.clause_ref).replace(" ", ""),
        duty.kind,
        duty.owed_by,
        duty.owing_party,
        _same_text(duty.title),
        _same_text(duty.trigger_text),
        duty.period_value,
        duty.period_unit,
        duty.month_calendar,
        bool(duty.immediate),
        duty.checklist_key,
    )


def drop_duplicates(duties: list[NoticeDuty]) -> list[NoticeDuty]:
    """``duties`` without the ones that repeat an earlier duty (``duplicate_key``); the kept
    duty gains the citations the dropped one had and it did not. A model sometimes writes the
    same record twice; the register should list it once."""
    kept: dict[tuple[Any, ...], NoticeDuty] = {}
    for duty in duties:
        first = kept.setdefault(duplicate_key(duty), duty)
        if first is not duty:
            first.citations = first.citations + [
                c for c in duty.citations if c not in first.citations
            ]
    return list(kept.values())


def _blank(value: str | None) -> str | None:
    if value is None or value.strip().lower() in _EMPTY:
        return None
    return value.strip()


class _Invalid(Exception):
    pass


def _choice(value: str | None, allowed: tuple[str, ...]) -> str | None:
    cleaned = _blank(value)
    if cleaned is None:
        return None
    cleaned = cleaned.lower()
    if cleaned not in allowed:
        raise _Invalid
    return cleaned


# Names a model may give a dispute board instead of the label "board" (final review FW-7).
_BOARD_NAMES = re.compile(
    r"^(the\s+)?(daab|dab|dispute"
    r"(\s+(avoidance|adjudication|and)|\s*/\s*(avoidance|adjudication))*"
    r"\s+board)$"
)


def _party(value: str | None) -> PartyLabel | None:
    """The owing party; a missing or unknown one is None (the duty is then ours, not invalid).
    A dispute board named as such (DAAB, DAB, "dispute board") is the board, never ours."""
    cleaned = _blank(value)
    if cleaned is None:
        return None
    lowered = " ".join(cleaned.lower().split())
    if _BOARD_NAMES.match(lowered):
        return "board"
    if lowered not in get_args(PartyLabel):
        return None
    return cast(PartyLabel, lowered)


def _refs(value: str | None) -> list[str]:
    cleaned = _blank(value)
    if cleaned is None:
        return []
    return [r for r in (p.strip() for p in re.split(r"[,;\n]", cleaned)) if _blank(r)]


def _citation_json(c: Citation) -> dict[str, Any]:
    return {**asdict(c), "document_id": str(c.document_id)}


def _duties(
    tenant_id: uuid.UUID,
    register_id: uuid.UUID,
    loaded: RegisterInput,
    checklist: Checklist | None,
    record: ExtractedRecord,
    citations: list[Citation],
) -> list[NoticeDuty]:
    """Map one model record to its proposed duties; raises ``_Invalid`` for unusable values.

    One record is one duty, except an "either party" notice or claim on the employer's side,
    which is ours and the other side's (``SPLIT_EITHER_KINDS``, ``SPLIT_EITHER_ROLES``).
    """
    f = record.fields
    clause_ref = _blank(f.get("clause_ref"))
    kind = _choice(f.get("kind"), get_args(DutyKind))
    if clause_ref is None or kind is None:
        raise _Invalid
    raw_value = _blank(f.get("period_value"))
    if raw_value is not None and not raw_value.isdecimal():
        raise _Invalid
    period_value = int(raw_value) if raw_value is not None else None
    period_unit = _choice(f.get("period_unit"), get_args(PeriodUnit))
    if (period_value is None) != (period_unit is None) or period_value == 0:
        raise _Invalid
    month_calendar = _choice(f.get("month_calendar"), get_args(MonthCalendar))
    if period_unit != "months":
        month_calendar = None
    # "Immediately" stands for a period only when the clause sets no number.
    # An unclear answer is "no": the duty then stays without a period for a person to settle.
    said_immediate = (_blank(f.get("immediate")) or "").lower() in ("yes", "true")
    immediate = period_value is None and said_immediate
    # Only a duty known through the checklist because the GC is absent is "standard only".
    said_standard = _choice(f.get("standard_only"), ("yes", "no")) == "yes"
    standard_only = said_standard and loaded.gc_missing

    roles = {s.document_id: s.role for s in loaded.sources}
    cited_roles = [roles[c.document_id] for c in citations]
    claimed_role = _blank(f.get("source_role"))
    claimed_role = claimed_role.lower() if claimed_role else None
    # Trust the model's source only when it cited that document; else the first cited one.
    source_role = claimed_role if claimed_role in cited_roles else cited_roles[0]

    checklist_key = _blank(f.get("checklist_key"))
    if checklist is None or checklist_key is None or checklist.item(checklist_key) is None:
        checklist_key = None
    legal_note = (
        UAE_TIME_BAR_NOTE if loaded.governing_law == "AE" and kind in TIME_BAR_KINDS else None
    )
    owing_party = _party(f.get("owing_party"))
    sides: list[OwedBy] = [owed_by_for(loaded.role, owing_party)]
    if owing_party == "either" and kind in SPLIT_EITHER_KINDS and loaded.role in SPLIT_EITHER_ROLES:
        sides = ["us", "other_side"]
    return [
        NoticeDuty(
            id=uuid.uuid4(),
            tenant_id=tenant_id,
            register_id=register_id,
            contract_id=loaded.contract_id,
            clause_ref=clause_ref,
            title=_blank(f.get("title")) or "",
            kind=kind,
            trigger_text=_blank(f.get("trigger")),
            period_value=period_value,
            period_unit=period_unit,
            month_calendar=month_calendar,
            immediate=immediate,
            awareness_rule=_blank(f.get("awareness_rule")),
            from_party=_blank(f.get("from_party")),
            to_party=_blank(f.get("to_party")),
            consequence=_blank(f.get("consequence")),
            source_role=source_role,
            standard_only=standard_only,
            citations=[_citation_json(c) for c in citations],  # a fresh list per duty
            legal_note=legal_note,
            follow_on_refs=_refs(f.get("follow_on")),
            checklist_key=checklist_key,
            status="proposed",
            owed_by=owed_by,
            owing_party=owing_party,
        )
        for owed_by in sides
    ]


def unmatched_keys(checklist: Checklist | None, covered: set[str]) -> list[str]:
    """Checklist keys, in checklist order, that no proposed or confirmed duty covers."""
    if checklist is None:
        return []
    return [item.key for item in checklist.items if item.key not in covered]


async def refresh_unmatched(session: AsyncSession, register: Register, form: str) -> None:
    """Recompute the register's unmatched checklist keys (after a duty is rejected)."""
    keys = await session.execute(
        select(NoticeDuty.checklist_key).where(
            NoticeDuty.register_id == register.id,
            NoticeDuty.status.in_(("proposed", "confirmed")),
        )
    )
    covered = {key for key in keys.scalars() if key}
    register.unmatched_checklist = unmatched_keys(checklist_for_form(form), covered)


# --- deciding duties ---------------------------------------------------------------------

INVALID_PERIOD_MESSAGE = (
    "A confirmed duty needs a period: a whole number of calendar days, working days, months or "
    "hours (a period in months needs its calendar, Gregorian or Hijri), or 'immediately' with "
    "no number when the contract says to act at once."
)
PERIOD_FIELDS = ("period_value", "period_unit", "month_calendar", "immediate")


class DutyNotFoundError(Exception):
    """No such duty in the caller's tenant (other tenants' rows look the same)."""


class DutyDecisionError(Exception):
    """The duty cannot be decided as asked: ``already_decided`` or ``stale_version`` (409), or
    ``invalid_period`` (422). The message is safe to show."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(code)
        self.status, self.code, self.message = status, code, message


async def decidable_duty(session: AsyncSession, duty_id: uuid.UUID) -> tuple[NoticeDuty, Register]:
    """The duty and its register, both locked; ``DutyDecisionError`` when it cannot be decided
    any more.

    Locking the register (always after the duty) makes decisions on one register run one after
    another, so the unmatched-checklist recompute on reject sees every committed decision.
    """
    duty = (
        await session.execute(select(NoticeDuty).where(NoticeDuty.id == duty_id).with_for_update())
    ).scalar_one_or_none()
    if duty is None:
        raise DutyNotFoundError
    if duty.status != "proposed":
        raise DutyDecisionError(409, "already_decided", "This duty has already been decided.")
    register = (
        await session.execute(
            select(Register).where(Register.id == duty.register_id).with_for_update()
        )
    ).scalar_one()
    latest = (
        await session.execute(
            select(func.max(Register.version)).where(Register.contract_id == duty.contract_id)
        )
    ).scalar_one()
    if register.version != latest:
        raise DutyDecisionError(
            409, "stale_version", "A newer register version exists; decide the duty there."
        )
    return duty, register


async def confirm_duty(
    session: AsyncSession,
    user: CurrentUser,
    duty_id: uuid.UUID,
    *,
    period: dict[str, Any] | None = None,
    owed_by: OwedBy | None = None,
) -> tuple[NoticeDuty, Register]:
    """Confirm a proposed duty in the caller's tenant transaction (audited ``duty.confirmed``).

    ``period`` holds the period fields the person corrected (``period_value``, ``period_unit``,
    ``month_calendar``; a field left out keeps the extracted value, and a month calendar is kept
    only for a period in months) and ``immediate`` (due at once, with no period; entering a
    period without it ends "immediately"). ``owed_by`` corrects whose the duty is. Raises
    ``DutyNotFoundError`` or ``DutyDecisionError``.
    """
    given = dict(period or {})
    unknown = set(given) - set(PERIOD_FIELDS)
    if unknown:
        raise ValueError(f"not period fields: {', '.join(sorted(unknown))}")
    duty, register = await decidable_duty(session, duty_id)
    value = given["period_value"] if "period_value" in given else duty.period_value
    unit = given["period_unit"] if "period_unit" in given else duty.period_unit
    calendar: str | None
    if "month_calendar" in given:
        calendar = given["month_calendar"]
    else:
        calendar = duty.month_calendar if unit == "months" else None
    if "immediate" in given:
        immediate = given["immediate"] is True
    else:  # a period entered now replaces "immediately"
        immediate = bool(duty.immediate) and value is None
    if immediate:
        # Due at once: no counted period may come with it. A period that is unknown or left
        # blank in the contract is not "immediate" and still needs a person (invalid_period).
        if (value, unit, calendar) != (None, None, None):
            raise DutyDecisionError(422, "invalid_period", INVALID_PERIOD_MESSAGE)
    else:
        try:
            Period(value, unit, calendar)  # type: ignore[arg-type]
        except ValueError:
            raise DutyDecisionError(422, "invalid_period", INVALID_PERIOD_MESSAGE) from None
    corrected = (value, unit, calendar, immediate) != (
        duty.period_value,
        duty.period_unit,
        duty.month_calendar,
        bool(duty.immediate),
    )
    duty.period_value, duty.period_unit, duty.month_calendar = value, unit, calendar
    duty.immediate = immediate
    duty.status = "confirmed"
    duty.decided_by = user.user_id
    duty.decided_at = func.now()
    data: dict[str, Any] = {
        "register_id": str(register.id),
        "clause_ref": duty.clause_ref,
        "period_value": value,
        "period_unit": unit,
        "month_calendar": calendar,
        "immediate": immediate,
        "corrected": corrected,
    }
    if owed_by is not None:
        data["owed_by"] = {"from": duty.owed_by or "us", "to": owed_by}
        duty.owed_by = owed_by
    await record_event(session, user, "duty.confirmed", "duty", str(duty.id), data=data)
    await session.flush()
    await session.refresh(duty)
    return duty, register


async def _load(job: ClaimedJob) -> RegisterInput | None:
    async with tenant_session(job.tenant_id) as session:
        register = (
            await session.execute(select(Register).where(Register.id == job.ref_id))
        ).scalar_one_or_none()
        if register is None:
            logger.warning(
                "Register %s of job %s does not exist; nothing to do", job.ref_id, job.id
            )
            return None
        if register.status != "reading":
            return None  # finished by an earlier run of this job
        contract = (
            await session.execute(select(Contract).where(Contract.id == register.contract_id))
        ).scalar_one()
        rows = (
            await session.execute(
                select(
                    ContractDocument.document_id,
                    ContractDocument.role,
                    Document.title,
                    Document.storage_key,
                )
                .join(
                    Document,
                    (Document.tenant_id == ContractDocument.tenant_id)
                    & (Document.id == ContractDocument.document_id),
                )
                .where(ContractDocument.contract_id == contract.id)
            )
        ).all()
        sources = reading_order(
            RegisterSource(r.document_id, r.title, r.role, r.storage_key) for r in rows
        )
        if not sources:
            register.status, register.error_code = "failed", "no_documents"
            return None
        gc_missing = not any(s.role == "general_conditions" for s in sources)
        register.gc_missing = gc_missing
        return RegisterInput(
            contract.id,
            contract.form,
            contract.governing_law,
            sources,
            gc_missing,
            # Snapshotted by start_extraction: a role change since then does not apply here.
            cast(ContractRole, register.read_for_role),
        )


async def _call_model(
    ctx: "WorkerContext", tenant_id: uuid.UUID, loaded: RegisterInput
) -> ExtractResult:
    documents: list[SourceDocument] = []
    for source in loaded.sources:
        try:
            pdf_bytes = await ctx.store.get(source.storage_key)
        except Exception as exc:
            raise ExtractionError("storage_unavailable") from exc
        documents.append(SourceDocument(source.document_id, source.title, pdf_bytes))
    request = build_request(loaded, documents)
    backend = await ctx.backends.for_tenant(tenant_id)
    try:
        return await asyncio.wait_for(backend.extract(request), timeout=MODEL_TIMEOUT_SECONDS)
    except TimeoutError as exc:
        raise ExtractionError("timeout") from exc
    except Exception as exc:  # a backend bug or network fault; its message may quote text
        raise ExtractionError("ai_unavailable") from exc


async def _store(job: ClaimedJob, loaded: RegisterInput, result: ExtractResult) -> None:
    async with tenant_session(job.tenant_id) as session:
        register = (
            await session.execute(
                select(Register).where(Register.id == job.ref_id).with_for_update()
            )
        ).scalar_one_or_none()
        if register is None or register.status != "reading":
            return  # another run finished it, or it was removed meanwhile
        register.model = result.model
        # Where it came from: stored only on a reading that ends ready (set below), never on a
        # failure. Uncited parts dropped from a ready reading do not make it a failure.
        register.ai_provider = None
        register.ai_verification = None
        if result.status != "done":
            register.status = "failed"
            register.error_code = (
                "refused" if result.status == "refused" else result.error_code or "ai_unavailable"
            )
            logger.info("Register %s failed: %s", register.id, register.error_code)
            return

        mapped = map_result(job.tenant_id, register.id, loaded, result)
        duties = mapped.duties
        await session.execute(delete(NoticeDuty).where(NoticeDuty.register_id == register.id))
        session.add_all(duties)
        register.ai_provider = result.provider
        register.ai_verification = result.verification
        register.status = "ready"
        register.error_code = None
        register.gc_missing = loaded.gc_missing
        register.uncited_count = mapped.uncited
        register.invalid_count = mapped.invalid
        register.unmatched_checklist = unmatched_keys(
            checklist_for_form(loaded.form), {key for d in duties if (key := d.checklist_key)}
        )
        logger.info(
            "Register %s ready: %d duties, %d uncited, %d invalid, %d checklist items unmatched, "
            "%d with no owing party (taken as ours)",
            register.id,
            len(duties),
            register.uncited_count,
            mapped.invalid,
            len(register.unmatched_checklist),
            mapped.unstated_party,
        )


async def mark_failed(job: ClaimedJob, code: str) -> None:
    await mark_row_failed(job, Register.status, RUNNING, code)


async def extract_register(job: ClaimedJob, ctx: "WorkerContext") -> None:
    """Worker handler for ``extract_register`` jobs (``job.ref_id`` is the register id).

    A failing step raises so the worker retries with backoff; on the job's final attempt the
    register is marked ``failed`` with a short code first. A refused or failed model answer
    marks it ``failed`` at once (a contracts manager can start a new extraction).
    """
    await run_ai_job(job, lambda: _extract(job, ctx), mark_failed)


async def _extract(job: ClaimedJob, ctx: "WorkerContext") -> None:
    loaded = await _load(job)
    if loaded is None:
        return
    result = await _call_model(ctx, job.tenant_id, loaded)
    await _store(job, loaded, result)
