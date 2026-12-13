"""Notices API: the register (extract, read, confirm or reject duties), letters (upload,
read, manual events, dismiss, export dismissals), deadline clocks (confirm an event,
edit, mark sent, follow on, withdraw, reopen; the Deadlines list) and letter drafts (request,
list versions, edit, download as Word)."""

import csv
import io
import uuid
from dataclasses import asdict
from datetime import date, datetime
from typing import Annotated, Any, Literal, cast
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field, computed_field, field_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.audit import record_event
from app.auth import CurrentUser
from app.db import tenant_session
from app.directory import Directory, get_directory
from app.documents.intake import MAX_BYTES, IntakeCode, IntakeError, discard_object
from app.documents.models import Document
from app.documents.router import SizeLimitedRoute, get_object_store
from app.documents.storage import ObjectStore
from app.licensing.enforce import module_guard
from app.notices import clocks, drafting, letters, reasons
from app.notices.calendar import MonthCalendar, PeriodUnit, format_dual
from app.notices.checklists import Checklist, checklist_for_form, checklist_owed_by
from app.notices.models import (
    Clock,
    LetterDraft,
    NoticeDuty,
    PossibleEvent,
    Register,
    ReminderStep,
)
from app.notices.reasons import ReasonCode
from app.notices.register import (
    PERIOD_FIELDS,
    UAE_TIME_BAR_NOTE,
    ContractNotFoundError,
    DutyDecisionError,
    DutyNotFoundError,
    NoDocumentsError,
    RegisterInProgressError,
    decidable_duty,
    effective_status,
    natural_key,
    refresh_unmatched,
    start_extraction,
)
from app.notices.register import confirm_duty as confirm_duty_of_register
from app.notices.sides import OwedBy, PartyLabel, role_for_contract
from app.projects.models import Contract, ContractRole, Letter, Project
from app.roles import CAN_DECIDE, CAN_READ, CAN_UPLOAD, require_roles
from app.tenants.settings import LETTERHEAD_CONTENT_TYPE, get_work_settings

# One guard on the parent router: ``upload_router`` is included into it below, so its routes
# (letters, signed copies, the draft routes) get the same single check.
router = APIRouter(tags=["notices"], dependencies=[Depends(module_guard("notices_claims"))])

NOT_FOUND_IN_DOCUMENTS = "Not found in the uploaded documents."
NO_CHECKLIST_MESSAGE = "No built-in checklist for this contract form."
STANDARD_LABEL = "Standard clause — General Conditions not uploaded."
PREVIOUS_LABEL = "Previous version"
# How a reading's or a draft's citations were checked: by the provider's own citations
# ("native") or by finding each quoted passage in the page text ("quotes").
Verification = Literal["native", "quotes"]


def _conflict(code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=409, content={"detail": message, "code": code})


class StartedView(BaseModel):
    register_id: uuid.UUID
    version: int
    status: Literal["reading"]


class RegisterSummary(BaseModel):
    id: uuid.UUID
    version: int
    status: Literal["reading", "ready", "failed"]
    error_code: str | None
    gc_missing: bool
    uncited_count: int
    invalid_count: int
    model: str | None
    ai_provider: str | None = (
        None  # where the reading came from (null unless it ended successfully)
    )
    ai_verification: Verification | None = None
    created_at: datetime


class CitationView(BaseModel):
    document_id: uuid.UUID
    document_title: str
    start_page: int
    end_page: int
    cited_text: str


class DutyView(BaseModel):
    id: uuid.UUID
    register_id: uuid.UUID
    version: int
    clause_ref: str
    title: str
    kind: Literal["notice_to_send", "claim", "reply_to_received"]
    trigger_text: str | None
    period_value: int | None
    period_unit: PeriodUnit | None
    month_calendar: MonthCalendar | None
    immediate: bool = False  # due at once when its event happens: no counted period
    awareness_rule: str | None
    from_party: str | None
    to_party: str | None
    consequence: str | None
    source_role: str
    standard_only: bool
    standard_label: str | None  # set for duties known only through the form's checklist
    checklist_key: str | None
    checklist_note: str | None
    citations: list[CitationView]
    legal_note: str | None
    # Stable code for a fixed legal note, so the UI can say it in the user's language.
    legal_note_code: Literal["uae_time_bar"] | None = None
    follow_on_refs: list[str]
    status: Literal["proposed", "confirmed", "rejected"]
    decided_by: str | None
    decided_at: datetime | None
    reject_reason: str | None
    label: str | None = None  # "Previous version" for confirmed duties of older versions
    # Whose duty it is for the role the register was read for; the party owing it if stated.
    owed_by: OwedBy = "us"
    owing_party: PartyLabel | None = None


class ChecklistGap(BaseModel):
    key: str
    clause_ref: str
    title: str
    kind: str
    typical_period: str | None
    note: str | None
    message: str
    # Whose the item's duty would be, for the role the register was read for.
    owed_by: OwedBy = "us"


class RegisterView(BaseModel):
    contract_id: uuid.UUID
    # "register" would shadow BaseModel.register; it is still sent as "register".
    latest: RegisterSummary | None = Field(serialization_alias="register")
    duties: list[DutyView]
    previous_confirmed: list[DutyView]
    # The version whose confirmed duties are in use (letters, events, clocks): the latest one
    # with confirmed duties and none left to review, else the latest with confirmed duties.
    current_version: int | None
    unmatched_checklist: list[ChecklistGap]
    checklist_available: bool
    checklist_message: str | None
    checklists_verified: bool
    # The role the latest version was read for (None: no register yet), and the project's
    # role now; when they differ the duties were extracted for another side.
    read_for_role: ContractRole | None = None
    project_role: ContractRole = "contractor"


class ConfirmIn(BaseModel):
    period_value: int | None = None
    period_unit: PeriodUnit | None = None
    month_calendar: MonthCalendar | None = None
    # True: due at once, with no period (the contract says immediately); False ends it.
    immediate: bool | None = None
    # A person's correction of whose the duty is (audited); None keeps the extracted value.
    owed_by: OwedBy | None = None


class RejectIn(BaseModel):
    reason: str = Field(max_length=2000)

    @field_validator("reason")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("A reason is required.")
        return value.strip()


def _duty_view(
    duty: NoticeDuty, version: int, checklist: Checklist | None, label: str | None = None
) -> DutyView:
    item = checklist.item(duty.checklist_key) if checklist and duty.checklist_key else None
    data: dict[str, Any] = {
        column: getattr(duty, column)
        for column in (
            "id",
            "register_id",
            "clause_ref",
            "title",
            "kind",
            "trigger_text",
            "period_value",
            "period_unit",
            "month_calendar",
            "immediate",
            "awareness_rule",
            "from_party",
            "to_party",
            "consequence",
            "source_role",
            "standard_only",
            "checklist_key",
            "citations",
            "legal_note",
            "follow_on_refs",
            "status",
            "decided_by",
            "decided_at",
            "reject_reason",
        )
    }
    data.update(
        version=version,
        standard_label=STANDARD_LABEL if duty.standard_only else None,
        checklist_note=item.note if item else None,
        legal_note_code="uae_time_bar" if duty.legal_note == UAE_TIME_BAR_NOTE else None,
        label=label,
        owed_by=duty.owed_by or "us",
        owing_party=duty.owing_party,
    )
    return DutyView.model_validate(data)


async def _contract_or_404(session: AsyncSession, contract_id: uuid.UUID) -> Contract:
    contract = (
        await session.execute(select(Contract).where(Contract.id == contract_id))
    ).scalar_one_or_none()
    if contract is None:
        raise HTTPException(status_code=404, detail="Contract not found.")
    return contract


@router.post("/contracts/{contract_id}/register", status_code=202, response_model=StartedView)
async def start_register(
    contract_id: uuid.UUID, user: Annotated[CurrentUser, Depends(require_roles(*CAN_DECIDE))]
) -> StartedView | JSONResponse:
    async with tenant_session(user.tenant_id) as session:
        try:
            register = await start_extraction(session, user, contract_id)
        except ContractNotFoundError:
            raise HTTPException(status_code=404, detail="Contract not found.") from None
        except NoDocumentsError:
            return _conflict("no_documents", "Attach the contract documents first.")
        except RegisterInProgressError:
            return _conflict("register_in_progress", "The register of this contract is being read.")
        return StartedView(register_id=register.id, version=register.version, status="reading")


@router.get("/contracts/{contract_id}/register")
async def get_register(
    contract_id: uuid.UUID, user: Annotated[CurrentUser, Depends(require_roles(*CAN_READ))]
) -> RegisterView:
    async with tenant_session(user.tenant_id) as session:
        contract = await _contract_or_404(session, contract_id)
        checklist = checklist_for_form(contract.form)
        latest = (
            await session.execute(
                select(Register)
                .where(Register.contract_id == contract_id)
                .order_by(Register.version.desc())
                .limit(1)
            )
        ).scalar_one_or_none()

        summary: RegisterSummary | None = None
        duties: list[DutyView] = []
        previous: list[DutyView] = []
        gaps: list[ChecklistGap] = []
        if latest is not None:
            status, error_code = await effective_status(session, latest)
            summary = RegisterSummary.model_validate(
                {
                    "id": latest.id,
                    "version": latest.version,
                    "status": status,
                    "error_code": error_code,
                    "gc_missing": latest.gc_missing,
                    "uncited_count": latest.uncited_count,
                    "invalid_count": latest.invalid_count,
                    "model": latest.model,
                    "ai_provider": latest.ai_provider,
                    "ai_verification": latest.ai_verification,
                    "created_at": latest.created_at,
                }
            )
            rows = (
                await session.execute(select(NoticeDuty).where(NoticeDuty.register_id == latest.id))
            ).scalars()
            duties = [_duty_view(d, latest.version, checklist) for d in rows]
            older = await session.execute(
                select(NoticeDuty, Register.version)
                .join(Register, Register.id == NoticeDuty.register_id)
                .where(
                    NoticeDuty.contract_id == contract_id,
                    NoticeDuty.status == "confirmed",
                    Register.version < latest.version,
                )
            )
            previous = [
                _duty_view(d, version, checklist, label=PREVIOUS_LABEL) for d, version in older
            ]
            if status == "ready" and checklist is not None:
                owed = checklist_owed_by(contract.form, cast(ContractRole, latest.read_for_role))
                gaps = [
                    ChecklistGap(
                        key=item.key,
                        clause_ref=item.clause_ref,
                        title=item.title,
                        kind=item.kind,
                        typical_period=item.typical_period,
                        note=item.note,
                        message=NOT_FOUND_IN_DOCUMENTS,
                        owed_by=owed[item.key],
                    )
                    for key in latest.unmatched_checklist
                    if (item := checklist.item(key)) is not None
                ]

        current = await letters.current_register(session, contract_id)
        duties.sort(key=lambda d: (natural_key(d.clause_ref), d.kind, str(d.id)))
        previous.sort(key=lambda d: (natural_key(d.clause_ref), -d.version, str(d.id)))
        return RegisterView(
            contract_id=contract_id,
            latest=summary,
            duties=duties,
            previous_confirmed=previous,
            current_version=None if current is None else current[1],
            unmatched_checklist=gaps,
            checklist_available=checklist is not None,
            checklist_message=None if checklist is not None else NO_CHECKLIST_MESSAGE,
            checklists_verified=checklist.verified if checklist is not None else False,
            read_for_role=None if latest is None else cast(ContractRole, latest.read_for_role),
            project_role=await role_for_contract(session, contract_id),
        )


async def _decidable_duty(
    session: AsyncSession, duty_id: uuid.UUID
) -> tuple[NoticeDuty, Register] | JSONResponse:
    """The duty and its register, both locked (``register.decidable_duty``), or a 409 when it
    cannot be decided any more."""
    try:
        return await decidable_duty(session, duty_id)
    except DutyNotFoundError:
        raise HTTPException(status_code=404, detail="Duty not found.") from None
    except DutyDecisionError as exc:
        return _decision_error(exc)


def _decision_error(exc: DutyDecisionError) -> JSONResponse:
    return JSONResponse(status_code=exc.status, content={"detail": exc.message, "code": exc.code})


@router.post("/duties/{duty_id}/confirm", response_model=DutyView)
async def confirm_duty(
    duty_id: uuid.UUID,
    body: ConfirmIn,
    user: Annotated[CurrentUser, Depends(require_roles(*CAN_DECIDE))],
) -> DutyView | JSONResponse:
    period = {name: getattr(body, name) for name in PERIOD_FIELDS if name in body.model_fields_set}
    async with tenant_session(user.tenant_id) as session:
        try:
            duty, register = await confirm_duty_of_register(
                session, user, duty_id, period=period, owed_by=body.owed_by
            )
        except DutyNotFoundError:
            raise HTTPException(status_code=404, detail="Duty not found.") from None
        except DutyDecisionError as exc:
            return _decision_error(exc)
        checklist = checklist_for_form(
            (
                await session.execute(select(Contract.form).where(Contract.id == duty.contract_id))
            ).scalar_one()
        )
        return _duty_view(duty, register.version, checklist)


@router.post("/duties/{duty_id}/reject", response_model=DutyView)
async def reject_duty(
    duty_id: uuid.UUID,
    body: RejectIn,
    user: Annotated[CurrentUser, Depends(require_roles(*CAN_DECIDE))],
) -> DutyView | JSONResponse:
    async with tenant_session(user.tenant_id) as session:
        found = await _decidable_duty(session, duty_id)
        if isinstance(found, JSONResponse):
            return found
        duty, register = found
        duty.status = "rejected"
        duty.reject_reason = body.reason
        duty.decided_by = user.user_id
        duty.decided_at = func.now()
        await session.flush()
        await session.refresh(duty)
        form = (
            await session.execute(select(Contract.form).where(Contract.id == duty.contract_id))
        ).scalar_one()
        # A rejected duty no longer covers its checklist item.
        await refresh_unmatched(session, register, form)
        await record_event(
            session,
            user,
            "duty.rejected",
            "duty",
            str(duty.id),
            data={
                "register_id": str(register.id),
                "clause_ref": duty.clause_ref,
                "reason": body.reason,
            },
        )
        return _duty_view(duty, register.version, checklist_for_form(form))


# --- Letters and possible events -------------------------------------------------------

REGISTER_NOT_CONFIRMED_MESSAGE = (
    "Confirm the contract's notice register first; letters are read against confirmed duties."
)
BLANK_TITLE_MESSAGE = "Give the letter a title, or leave the title out."
INVALID_DUTY_MESSAGE = "Choose a confirmed duty of this contract's current notice register."
NOT_THEIR_DUTY_MESSAGE = "Only a notice or claim the other side owes can take their notice."
_INTAKE_STATUS: dict[IntakeCode, int] = {
    "not_pdf": 422,
    "too_large": 413,
    "too_many_pages": 422,
    "duplicate": 409,
}
# Dismissals export: ids, clause, kind, dates, confidence and the decision. Never the letter's
# words, the event's "what" or citation text.
DISMISSED_CSV_COLUMNS = (
    "event_id",
    "letter_id",
    "contract_id",
    "duty_id",
    "clause_ref",
    "kind",
    "source",
    "confidence",
    "event_date",
    "created_at",
    "dismiss_reason",
    "decided_by",
    "decided_at",
)
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


class LetterFiledView(BaseModel):
    letter_id: uuid.UUID
    document_id: uuid.UUID
    contract_id: uuid.UUID
    reading_status: Literal["queued"]


class DualDate(BaseModel):
    en: str
    ar: str


class EventView(BaseModel):
    id: uuid.UUID
    letter_id: uuid.UUID | None
    contract_id: uuid.UUID
    duty_id: uuid.UUID | None
    duty_clause_ref: str | None
    kind: Literal["trigger", "received_notice", "other_side_notice"]
    what: str
    event_date: date | None
    event_date_display: DualDate | None  # the event date in both calendars
    event_date_text: str | None
    confidence: Literal["low", "medium", "high"] | None
    citations: list[CitationView]
    source: Literal["ai", "manual"]
    status: Literal["proposed", "confirmed", "dismissed"]
    decided_by: str | None
    decided_at: datetime | None
    dismiss_reason: str | None
    created_at: datetime


class LetterView(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    contract_id: uuid.UUID
    document_id: uuid.UUID
    title: str
    reading_status: Literal["queued", "reading", "done", "failed"]
    error_code: str | None
    uncited_count: int
    invalid_count: int
    model: str | None
    ai_provider: str | None = (
        None  # where the reading came from (null unless it ended successfully)
    )
    ai_verification: Verification | None = None
    created_at: datetime
    events: list[EventView]


class ManualEventIn(BaseModel):
    duty_id: uuid.UUID
    what: str = Field(max_length=2000)
    event_date: date
    # The event is the other side's own notice or claim under their duty (other_side_notice).
    as_their_notice: bool = False

    @field_validator("what")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Say what happened.")
        return value.strip()


class DismissIn(BaseModel):
    reason: str = Field(max_length=2000)

    @field_validator("reason")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("A reason is required.")
        return value.strip()


def _dual(d: date | None) -> DualDate | None:
    if d is None:
        return None
    try:
        return DualDate(en=format_dual(d, "en"), ar=format_dual(d, "ar"))
    except ValueError:  # outside the Umm al-Qura table
        return None


async def _event_views(session: AsyncSession, events: list[PossibleEvent]) -> list[EventView]:
    duty_ids = {e.duty_id for e in events if e.duty_id}
    refs: dict[uuid.UUID, str] = {}
    if duty_ids:
        rows = await session.execute(
            select(NoticeDuty.id, NoticeDuty.clause_ref).where(NoticeDuty.id.in_(duty_ids))
        )
        refs = {row.id: row.clause_ref for row in rows}
    views = []
    for e in events:
        data: dict[str, Any] = {
            column: getattr(e, column)
            for column in (
                "id",
                "letter_id",
                "contract_id",
                "duty_id",
                "kind",
                "what",
                "event_date",
                "event_date_text",
                "confidence",
                "citations",
                "source",
                "status",
                "decided_by",
                "decided_at",
                "dismiss_reason",
                "created_at",
            )
        }
        data.update(
            duty_clause_ref=refs.get(e.duty_id) if e.duty_id else None,
            event_date_display=_dual(e.event_date),
        )
        views.append(EventView.model_validate(data))
    return views


# The upload route keeps the documents router's cheap size and sign-in checks.
upload_router = APIRouter(tags=["notices"], route_class=SizeLimitedRoute)


@upload_router.post(
    "/projects/{project_id}/letters", status_code=202, response_model=LetterFiledView
)
async def upload_letter(
    project_id: uuid.UUID,
    user: Annotated[CurrentUser, Depends(require_roles(*CAN_UPLOAD))],
    store: Annotated[ObjectStore, Depends(get_object_store)],
    file: Annotated[UploadFile, File()],
    title: Annotated[str | None, Form(min_length=1, max_length=200)] = None,
    contract_id: Annotated[uuid.UUID | None, Form()] = None,
) -> LetterFiledView | JSONResponse:
    if title is not None and not title.strip():
        return JSONResponse(
            status_code=422, content={"detail": BLANK_TITLE_MESSAGE, "code": "blank_title"}
        )
    data = await file.read(MAX_BYTES + 1)  # one byte past the limit is enough to reject
    name = (title or "").strip() or (file.filename or "").strip()[:200] or "Letter"
    stored_key: str | None = None
    try:
        async with tenant_session(user.tenant_id) as session:
            letter, document = await letters.file_letter(
                session, store, user, project_id, contract_id, name, data
            )
            stored_key = document.storage_key
            view = LetterFiledView(
                letter_id=letter.id,
                document_id=document.id,
                contract_id=letter.contract_id,
                reading_status="queued",
            )
    except letters.ProjectNotFoundError:
        raise HTTPException(status_code=404, detail="Project not found.") from None
    except letters.ContractNotFoundError:
        raise HTTPException(status_code=404, detail="Contract not found.") from None
    except letters.RegisterNotConfirmedError:
        return _conflict("register_not_confirmed", REGISTER_NOT_CONFIRMED_MESSAGE)
    except IntakeError as exc:
        extra = {"id": str(exc.existing_id)} if exc.existing_id is not None else {}
        return JSONResponse(
            status_code=_INTAKE_STATUS[exc.code],
            content={"detail": exc.message, "code": exc.code, **extra},
        )
    except BaseException:
        if stored_key is not None:  # the commit failed after the letter was filed
            await discard_object(store, stored_key)
        raise
    return view


class SignedCopyView(BaseModel):
    document_id: uuid.UUID


SIGNED_COPY_TITLE = "Signed notice"


@upload_router.post(
    "/clocks/{clock_id}/signed-copy", status_code=201, response_model=SignedCopyView
)
async def upload_signed_copy(
    clock_id: uuid.UUID,
    user: Annotated[CurrentUser, Depends(require_roles(*CAN_DECIDE))],
    store: Annotated[ObjectStore, Depends(get_object_store)],
    file: Annotated[UploadFile, File()],
    title: Annotated[str | None, Form(max_length=200)] = None,
) -> SignedCopyView | JSONResponse:
    """Upload the signed copy of a running clock's notice, before marking it sent.

    A separate path from letter upload: the PDF becomes a document of the clock's project, is
    never filed as a letter and starts no reading job.
    """
    data = await file.read(MAX_BYTES + 1)  # one byte past the limit is enough to reject
    name = (title or "").strip() or (file.filename or "").strip()[:200] or SIGNED_COPY_TITLE
    stored_key: str | None = None
    try:
        async with tenant_session(user.tenant_id) as session:
            document_id, stored_key = await clocks.file_signed_copy(
                session, store, user, clock_id, name, data
            )
    except clocks.ClockError as exc:
        return _clock_error(exc)
    except IntakeError as exc:
        return JSONResponse(
            status_code=_INTAKE_STATUS[exc.code], content={"detail": exc.message, "code": exc.code}
        )
    except BaseException:
        if stored_key is not None:  # the commit failed after the copy was stored
            await discard_object(store, stored_key)
        raise
    return SignedCopyView(document_id=document_id)


@router.get("/letters/{letter_id}")
async def get_letter(
    letter_id: uuid.UUID, user: Annotated[CurrentUser, Depends(require_roles(*CAN_READ))]
) -> LetterView:
    async with tenant_session(user.tenant_id) as session:
        row = (
            await session.execute(
                select(Letter, Document.title)
                .join(
                    Document,
                    (Document.tenant_id == Letter.tenant_id) & (Document.id == Letter.document_id),
                )
                .where(Letter.id == letter_id)
            )
        ).one_or_none()
        if row is None:
            raise HTTPException(status_code=404, detail="Letter not found.")
        letter, title = row
        status, error_code = await letters.effective_status(session, letter)
        events = list(
            (
                await session.execute(
                    select(PossibleEvent)
                    .where(PossibleEvent.letter_id == letter_id)
                    .order_by(PossibleEvent.event_date.nulls_last(), PossibleEvent.created_at)
                )
            ).scalars()
        )
        return LetterView.model_validate(
            {
                "id": letter.id,
                "project_id": letter.project_id,
                "contract_id": letter.contract_id,
                "document_id": letter.document_id,
                "title": title,
                "reading_status": status,
                "error_code": error_code,
                "uncited_count": letter.uncited_count,
                "invalid_count": letter.invalid_count,
                "model": letter.model,
                "ai_provider": letter.ai_provider,
                "ai_verification": letter.ai_verification,
                "created_at": letter.created_at,
                "events": await _event_views(session, events),
            }
        )


class LetterSummaryView(BaseModel):
    id: uuid.UUID
    contract_id: uuid.UUID
    document_id: uuid.UUID
    title: str
    reading_status: Literal["queued", "reading", "done", "failed"]
    error_code: str | None
    event_count: int
    proposed_count: int  # events still waiting for a decision
    created_at: datetime


@router.get("/projects/{project_id}/letters", response_model=list[LetterSummaryView])
async def list_letters(
    project_id: uuid.UUID, user: Annotated[CurrentUser, Depends(require_roles(*CAN_READ))]
) -> list[LetterSummaryView]:
    """The project's letters, newest first, with their reading status and event counts."""
    async with tenant_session(user.tenant_id) as session:
        project = (
            await session.execute(select(Project.id).where(Project.id == project_id))
        ).scalar_one_or_none()
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found.")
        counts = (
            select(
                PossibleEvent.letter_id,
                func.count().label("events"),
                func.count().filter(PossibleEvent.status == "proposed").label("proposed"),
            )
            .join(Letter, Letter.id == PossibleEvent.letter_id)
            .where(Letter.project_id == project_id)
            .group_by(PossibleEvent.letter_id)
            .subquery()
        )
        rows = await session.execute(
            select(Letter, Document.title, counts.c.events, counts.c.proposed)
            .join(
                Document,
                (Document.tenant_id == Letter.tenant_id) & (Document.id == Letter.document_id),
            )
            .outerjoin(counts, counts.c.letter_id == Letter.id)
            .where(Letter.project_id == project_id)
            .order_by(Letter.created_at.desc(), Letter.id)
        )
        views = []
        for letter, title, events, proposed in rows:
            status, error_code = await letters.effective_status(session, letter)
            views.append(
                LetterSummaryView.model_validate(
                    {
                        "id": letter.id,
                        "contract_id": letter.contract_id,
                        "document_id": letter.document_id,
                        "title": title,
                        "reading_status": status,
                        "error_code": error_code,
                        "event_count": events or 0,
                        "proposed_count": proposed or 0,
                        "created_at": letter.created_at,
                    }
                )
            )
        return views


@router.get("/contracts/{contract_id}/events", response_model=list[EventView])
async def list_events(
    contract_id: uuid.UUID,
    user: Annotated[CurrentUser, Depends(require_roles(*CAN_READ))],
    status: Literal["proposed", "confirmed", "dismissed"] | None = None,
) -> list[EventView]:
    """The contract's events from letters and logged by hand, newest first; ``status``
    narrows them (``proposed``: those still waiting for a decision)."""
    async with tenant_session(user.tenant_id) as session:
        await _contract_or_404(session, contract_id)
        query = select(PossibleEvent).where(PossibleEvent.contract_id == contract_id)
        if status is not None:
            query = query.where(PossibleEvent.status == status)
        events = list(
            (
                await session.execute(
                    query.order_by(PossibleEvent.created_at.desc(), PossibleEvent.id)
                )
            ).scalars()
        )
        return await _event_views(session, events)


@router.post("/contracts/{contract_id}/events", status_code=201, response_model=EventView)
async def add_event(
    contract_id: uuid.UUID,
    body: ManualEventIn,
    user: Annotated[CurrentUser, Depends(require_roles(*CAN_UPLOAD))],
) -> EventView | JSONResponse:
    async with tenant_session(user.tenant_id) as session:
        try:
            event = await letters.add_manual_event(
                session,
                user,
                contract_id,
                body.duty_id,
                body.what,
                body.event_date,
                as_their_notice=body.as_their_notice,
            )
        except letters.ContractNotFoundError:
            raise HTTPException(status_code=404, detail="Contract not found.") from None
        except letters.InvalidDutyError:
            return JSONResponse(
                status_code=422, content={"detail": INVALID_DUTY_MESSAGE, "code": "invalid_duty"}
            )
        except letters.NotTheirDutyError:
            return JSONResponse(
                status_code=422,
                content={"detail": NOT_THEIR_DUTY_MESSAGE, "code": "not_their_duty"},
            )
        [view] = await _event_views(session, [event])
        return view


@router.post("/events/{event_id}/dismiss", response_model=EventView)
async def dismiss_event(
    event_id: uuid.UUID,
    body: DismissIn,
    user: Annotated[CurrentUser, Depends(require_roles(*CAN_DECIDE))],
) -> EventView | JSONResponse:
    async with tenant_session(user.tenant_id) as session:
        try:
            event = await letters.dismiss_event(session, user, event_id, body.reason)
        except letters.AlreadyDecidedError:
            return _conflict("already_decided", "This event has already been decided.")
        if event is None:
            raise HTTPException(status_code=404, detail="Event not found.")
        [view] = await _event_views(session, [event])
        return view


def _csv_cell(value: object) -> str:
    """A CSV cell that a spreadsheet will not run as a formula."""
    if value is None:
        cell = ""
    elif isinstance(value, date):  # also datetime
        cell = value.isoformat()
    else:
        cell = str(value)
    return "'" + cell if cell.startswith(_FORMULA_PREFIXES) else cell


@router.get("/contracts/{contract_id}/events/dismissed.csv")
async def dismissed_events_csv(
    contract_id: uuid.UUID, user: Annotated[CurrentUser, Depends(require_roles(*CAN_DECIDE))]
) -> Response:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(DISMISSED_CSV_COLUMNS)
    async with tenant_session(user.tenant_id) as session:
        await _contract_or_404(session, contract_id)
        rows = await session.execute(
            select(PossibleEvent, NoticeDuty.clause_ref)
            .outerjoin(NoticeDuty, NoticeDuty.id == PossibleEvent.duty_id)
            .where(PossibleEvent.contract_id == contract_id, PossibleEvent.status == "dismissed")
            .order_by(PossibleEvent.decided_at, PossibleEvent.id)
        )
        for event, clause_ref in rows:
            writer.writerow(
                [
                    _csv_cell(value)
                    for value in (
                        event.id,
                        event.letter_id,
                        event.contract_id,
                        event.duty_id,
                        clause_ref,
                        event.kind,
                        event.source,
                        event.confidence,
                        event.event_date,
                        event.created_at,
                        event.dismiss_reason,
                        event.decided_by,
                        event.decided_at,
                    )
                ]
            )
    return Response(
        content=buffer.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="dismissed-events-{contract_id}.csv"'
        },
    )


# --- Clocks and deadlines ----------------------------------------------------------------


def _clock_error(exc: clocks.ClockError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code, content={"detail": exc.message, "code": exc.code}
    )


def _owner(value: str) -> str:
    if not value.strip():
        raise ValueError("Choose who owns this deadline.")
    return value.strip()


class ConfirmEventIn(BaseModel):
    owner_user_id: str = Field(max_length=200)  # a Keycloak user id
    start_date: date | None = None  # needed when the event has no date
    duty_id: uuid.UUID | None = None  # needed when the event has no duty
    # The other side's own notice (other_side_notice): the running watching clock it is for,
    # needed when several run on its duty (ruling F10); the day it arrived, needed when the
    # event has no date.
    clock_id: uuid.UUID | None = None
    received_on: date | None = None

    @field_validator("owner_user_id")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        return _owner(value)


class StartIn(DismissIn):
    start_date: date


class SentIn(BaseModel):
    sent_on: date
    signed_copy_document_id: uuid.UUID


class ReceivedIn(BaseModel):
    received_on: date
    letter_id: uuid.UUID | None = None  # the letter it came in, filed against the contract


class ConfirmClockIn(BaseModel):
    owner_user_id: str | None = Field(default=None, max_length=200)

    @field_validator("owner_user_id")
    @classmethod
    def _not_blank(cls, value: str | None) -> str | None:
        return None if value is None else _owner(value)


class StepView(BaseModel):
    id: uuid.UUID
    generation: int
    step: Literal["d14", "d7", "d3", "d1", "overdue", "new_deadline"]
    send_at: datetime
    status: Literal["pending", "sending", "sent", "skipped", "cancelled", "failed"]
    reason: str | None
    attempts: int
    sent_at: datetime | None

    @computed_field  # type: ignore[prop-decorator]
    @property
    def reason_codes(self) -> list[ReasonCode] | None:
        """The reason as stable codes the UI says in the user's language; None: show the text."""
        return reasons.step_reason_codes(self.reason)


class HistoryView(BaseModel):
    at: datetime
    actor_id: str
    action: str
    outcome: str
    data: dict[str, Any] | None


class DeadlineView(BaseModel):
    id: uuid.UUID
    contract_id: uuid.UUID
    duty_id: uuid.UUID
    clause_ref: str
    title: str
    kind: Literal["notice_to_send", "claim", "reply_to_received"]
    event_id: uuid.UUID | None
    parent_clock_id: uuid.UUID | None
    status: Literal["proposed", "running", "sent", "withdrawn", "received"]
    # None only for a clock that received the other side's notice before any start was known;
    # a received clock has no countdown (days_left and urgency None).
    start_date: date | None
    start_reason: str
    due_date: date | None
    owner_user_id: str
    days_left: int | None
    urgency: Literal["overdue", "le7", "le14", "later", "immediate"] | None
    due_dual_en: str | None
    due_dual_ar: str | None
    explanation_en: str | None
    explanation_ar: str | None
    falls_on_non_working_day: bool | None
    # Reminder steps that gave up (status "failed"), so a row can warn: check History.
    failed_reminders: int
    # Whose the clock is (from its duty); when the other side's notice arrived, and how many
    # days after the period ended it came (None: not worked out).
    owed_by: OwedBy = "us"
    received_on: date | None = None
    late_by_days: int | None = None
    # The title of the letter the clock came from: its event's letter, else the letter that
    # brought the notice its parent received. Set on the Deadlines list (None elsewhere).
    letter_title: str | None = None
    # The project of the clock's contract. Set on the Deadlines list (None elsewhere).
    project_id: uuid.UUID | None = None
    project_name: str | None = None

    @computed_field  # type: ignore[prop-decorator]
    @property
    def start_reason_code(self) -> ReasonCode | None:
        """The start reason as a stable code when the system wrote it; None: a person's words."""
        return reasons.start_reason_code(self.start_reason)


class ClockView(DeadlineView):
    sent_on: date | None
    signed_copy_document_id: uuid.UUID | None
    withdraw_reason: str | None
    created_by: str
    created_at: datetime
    steps: list[StepView]
    history: list[HistoryView]
    timezone: str  # the tenant's IANA zone: reminder steps go out at 08:00 in it


class SentView(BaseModel):
    clock: ClockView
    follow_ons: list[ClockView]


class ReceivedView(SentView):
    """A watching clock that received their notice, and the follow-ons proposed from it."""


def _deadline_data(
    clock: Clock, duty: NoticeDuty, on: date, failed_reminders: int
) -> dict[str, Any]:
    data: dict[str, Any] = {
        column: getattr(clock, column)
        for column in (
            "id",
            "contract_id",
            "duty_id",
            "event_id",
            "parent_clock_id",
            "status",
            "start_date",
            "start_reason",
            "due_date",
            "owner_user_id",
            "sent_on",
            "signed_copy_document_id",
            "withdraw_reason",
            "created_by",
            "created_at",
            "received_on",
        )
    }
    data.update(
        clause_ref=duty.clause_ref, title=duty.title, kind=duty.kind, owed_by=duty.owed_by or "us"
    )
    data.update(asdict(clocks.facts(clock, on, immediate=duty.immediate)))
    data["failed_reminders"] = failed_reminders
    data["late_by_days"] = clocks.late_by_days(clock)
    return data


async def _clock_view(
    session: AsyncSession, clock_id: uuid.UUID, *, history: bool = False
) -> ClockView:
    found = await clocks.clock_with_duty(session, clock_id)
    if found is None:
        raise HTTPException(status_code=404, detail="Clock not found.")
    clock, duty = found
    tz, _ = await get_work_settings(session, clock.tenant_id)
    steps = await clocks.steps_of(session, clock.id)
    rows = await clocks.history_of(session, clock.id) if history else []
    return ClockView.model_validate(
        {
            **_deadline_data(
                clock, duty, clocks.today(tz), sum(s.status == "failed" for s in steps)
            ),
            "steps": [StepView.model_validate(s, from_attributes=True) for s in steps],
            "history": [HistoryView.model_validate(r, from_attributes=True) for r in rows],
            "timezone": tz.key,
        }
    )


@router.post("/events/{event_id}/confirm", status_code=201, response_model=ClockView)
async def confirm_event(
    event_id: uuid.UUID,
    body: ConfirmEventIn,
    user: Annotated[CurrentUser, Depends(require_roles(*CAN_DECIDE))],
    directory: Annotated[Directory, Depends(get_directory)],
) -> ClockView | JSONResponse:
    try:
        async with tenant_session(user.tenant_id) as session:
            clock = await clocks.confirm_event(
                session,
                user,
                event_id,
                start_date=body.start_date,
                owner_user_id=body.owner_user_id,
                directory=directory,
                duty_id=body.duty_id,
                clock_id=body.clock_id,
                received_on=body.received_on,
            )
            return await _clock_view(session, clock.id)
    except clocks.ClockError as exc:
        return _clock_error(exc)


@router.patch("/clocks/{clock_id}/start", response_model=ClockView)
async def edit_clock_start(
    clock_id: uuid.UUID,
    body: StartIn,
    user: Annotated[CurrentUser, Depends(require_roles(*CAN_DECIDE))],
) -> ClockView | JSONResponse:
    try:
        async with tenant_session(user.tenant_id) as session:
            await clocks.edit_start(session, user, clock_id, body.start_date, body.reason)
            return await _clock_view(session, clock_id)
    except clocks.ClockError as exc:
        return _clock_error(exc)


@router.post("/clocks/{clock_id}/sent", response_model=SentView)
async def mark_clock_sent(
    clock_id: uuid.UUID,
    body: SentIn,
    user: Annotated[CurrentUser, Depends(require_roles(*CAN_DECIDE))],
) -> SentView | JSONResponse:
    try:
        async with tenant_session(user.tenant_id) as session:
            follow_ons = await clocks.mark_sent(
                session, user, clock_id, body.sent_on, body.signed_copy_document_id
            )
            return SentView(
                clock=await _clock_view(session, clock_id),
                follow_ons=[await _clock_view(session, f.id) for f in follow_ons],
            )
    except clocks.ClockError as exc:
        return _clock_error(exc)


@router.post("/clocks/{clock_id}/received", response_model=ReceivedView)
async def record_received(
    clock_id: uuid.UUID,
    body: ReceivedIn,
    user: Annotated[CurrentUser, Depends(require_roles(*CAN_DECIDE))],
) -> ReceivedView | JSONResponse:
    """Record the day the other side's notice of a watching clock arrived (audited)."""
    try:
        async with tenant_session(user.tenant_id) as session:
            _, follow_ons = await clocks.record_received(
                session, user, clock_id, body.received_on, body.letter_id
            )
            return ReceivedView(
                clock=await _clock_view(session, clock_id),
                follow_ons=[await _clock_view(session, f.id) for f in follow_ons],
            )
    except clocks.ClockError as exc:
        return _clock_error(exc)


@router.post("/clocks/{clock_id}/confirm", response_model=ClockView)
async def confirm_clock(
    clock_id: uuid.UUID,
    user: Annotated[CurrentUser, Depends(require_roles(*CAN_DECIDE))],
    directory: Annotated[Directory, Depends(get_directory)],
    body: ConfirmClockIn | None = None,
) -> ClockView | JSONResponse:
    try:
        async with tenant_session(user.tenant_id) as session:
            owner = body.owner_user_id if body is not None else None
            await clocks.confirm_proposed(session, user, clock_id, owner, directory=directory)
            return await _clock_view(session, clock_id)
    except clocks.ClockError as exc:
        return _clock_error(exc)


@router.post("/clocks/{clock_id}/withdraw", response_model=ClockView)
async def withdraw_clock(
    clock_id: uuid.UUID,
    body: DismissIn,
    user: Annotated[CurrentUser, Depends(require_roles(*CAN_DECIDE))],
) -> ClockView | JSONResponse:
    try:
        async with tenant_session(user.tenant_id) as session:
            await clocks.withdraw(session, user, clock_id, body.reason)
            return await _clock_view(session, clock_id)
    except clocks.ClockError as exc:
        return _clock_error(exc)


@router.post("/clocks/{clock_id}/reopen", response_model=ClockView)
async def reopen_clock(
    clock_id: uuid.UUID, user: Annotated[CurrentUser, Depends(require_roles(*CAN_DECIDE))]
) -> ClockView | JSONResponse:
    try:
        async with tenant_session(user.tenant_id) as session:
            await clocks.reopen(session, user, clock_id)
            return await _clock_view(session, clock_id)
    except clocks.ClockError as exc:
        return _clock_error(exc)


@router.get("/clocks/{clock_id}")
async def get_clock(
    clock_id: uuid.UUID, user: Annotated[CurrentUser, Depends(require_roles(*CAN_READ))]
) -> ClockView:
    async with tenant_session(user.tenant_id) as session:
        return await _clock_view(session, clock_id, history=True)


async def _letter_titles(session: AsyncSession, rows: list[Clock]) -> dict[uuid.UUID, str]:
    """The title of the letter each clock came from (see ``DeadlineView.letter_title``)."""
    by_event = {c.event_id for c in rows if c.event_id is not None}
    by_parent = {c.parent_clock_id for c in rows if c.parent_clock_id is not None}
    titles: dict[uuid.UUID, str] = {}
    if by_parent:
        parent = aliased(Clock)
        for parent_id, title in await session.execute(
            select(parent.id, Document.title)
            .join(Letter, Letter.id == parent.received_letter_id)
            .join(
                Document,
                (Document.tenant_id == Letter.tenant_id) & (Document.id == Letter.document_id),
            )
            .where(parent.id.in_(by_parent))
        ):
            for clock in rows:
                if clock.parent_clock_id == parent_id:
                    titles[clock.id] = title
    if by_event:
        for event_id, title in await session.execute(
            select(PossibleEvent.id, Document.title)
            .join(Letter, Letter.id == PossibleEvent.letter_id)
            .join(
                Document,
                (Document.tenant_id == Letter.tenant_id) & (Document.id == Letter.document_id),
            )
            .where(PossibleEvent.id.in_(by_event))
        ):
            for clock in rows:
                if clock.event_id == event_id:
                    titles[clock.id] = title
    return titles


@router.get("/deadlines")
async def list_deadlines(
    user: Annotated[CurrentUser, Depends(require_roles(*CAN_READ))],
    side: OwedBy | None = None,
    project_id: uuid.UUID | None = None,
) -> list[DeadlineView]:
    """Running and proposed clocks of the tenant, soonest due first, then the other side's
    notices received in the last 28 days; ``side`` keeps ours (``us``) or theirs only.
    ``project_id`` keeps one project's clocks (404 when the company has no such project), and
    then lists every notice of theirs received, however long ago, so the counts match the
    Overview (ruling T8-R1). Each row names its project."""
    async with tenant_session(user.tenant_id) as session:
        projects: dict[uuid.UUID, tuple[uuid.UUID, str]] = {
            contract_id: (project, name)
            for contract_id, project, name in await session.execute(
                select(Contract.id, Project.id, Project.name).join(
                    Project, Project.id == Contract.project_id
                )
            )
        }
        contract_ids: list[uuid.UUID] | None = None
        if project_id is not None:
            found = (
                await session.execute(select(Project.id).where(Project.id == project_id))
            ).scalar_one_or_none()
            if found is None:
                raise HTTPException(status_code=404, detail="Project not found.")
            contract_ids = [c for c, (p, _) in projects.items() if p == project_id]
        tz, _ = await get_work_settings(session, user.tenant_id)
        on = clocks.today(tz)
        failed: dict[uuid.UUID, int] = {
            clock_id: count
            for clock_id, count in await session.execute(
                select(ReminderStep.clock_id, func.count())
                .where(ReminderStep.status == "failed")
                .group_by(ReminderStep.clock_id)
            )
        }
        listed = await clocks.deadline_clocks(session, on, side, contract_ids)
        titles = await _letter_titles(session, [clock for clock, _ in listed])
        views = []
        for clock, duty in listed:
            project, name = projects.get(clock.contract_id, (None, None))
            views.append(
                DeadlineView.model_validate(
                    {
                        **_deadline_data(clock, duty, on, failed.get(clock.id, 0)),
                        "letter_title": titles.get(clock.id),
                        "project_id": project,
                        "project_name": name,
                    }
                )
            )
        return views


# --- Letter drafts -------------------------------------------------------------------------


def _draft_error(exc: drafting.DraftError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code, content={"detail": exc.message, "code": exc.code}
    )


class DraftRequestIn(BaseModel):
    language: Literal["ar", "en"] | None = None  # default: the contract's governing language


class DraftEditIn(BaseModel):
    """A person's edit: plain text; the body splits into paragraphs on blank lines."""

    addressee: str = Field(max_length=drafting.ADDRESSEE_MAX)
    subject: str = Field(max_length=drafting.SUBJECT_MAX)
    body: str = Field(max_length=drafting.BODY_MAX)

    @field_validator("addressee", "subject", "body")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not drafting.clean_text(value):
            raise ValueError("This can't be empty.")
        return value


class DraftView(BaseModel):
    id: uuid.UUID
    clock_id: uuid.UUID
    language: Literal["ar", "en"]
    version: int
    status: Literal["generating", "ready", "failed"]
    error_code: str | None
    reference: str | None
    addressee: str | None
    subject: str | None
    body: str | None
    clause_ref: str  # from the duty, never from the model
    clause_title: str
    citations: list[CitationView]
    model: str | None
    ai_provider: str | None = None  # where the draft came from (null unless it ended successfully)
    ai_verification: Verification | None = None
    created_by: str
    created_at: datetime
    sent: bool  # the clock is marked sent; until then the Word file says "Draft — not sent"


async def _draft_view(session: AsyncSession, draft: LetterDraft, clock: Clock) -> DraftView:
    status, error_code = await drafting.effective_status(session, draft)
    data: dict[str, Any] = {
        column: getattr(draft, column)
        for column in (
            "id",
            "clock_id",
            "language",
            "version",
            "reference",
            "addressee",
            "subject",
            "body",
            "clause_ref",
            "clause_title",
            "citations",
            "model",
            "ai_provider",
            "ai_verification",
            "created_by",
            "created_at",
        )
    }
    data.update(status=status, error_code=error_code, sent=clock.status == "sent")
    return DraftView.model_validate(data)


@router.post("/clocks/{clock_id}/drafts", status_code=202, response_model=DraftView)
async def request_draft(
    clock_id: uuid.UUID,
    user: Annotated[CurrentUser, Depends(require_roles(*CAN_DECIDE))],
    body: DraftRequestIn | None = None,
) -> DraftView | JSONResponse:
    try:
        async with tenant_session(user.tenant_id) as session:
            language = body.language if body is not None else None
            draft = await drafting.request_draft(session, user, clock_id, language)
            _, clock = await drafting.draft_with_clock(session, draft.id)
            return await _draft_view(session, draft, clock)
    except drafting.DraftError as exc:
        return _draft_error(exc)


@router.get("/clocks/{clock_id}/drafts", response_model=list[DraftView])
async def list_drafts(
    clock_id: uuid.UUID, user: Annotated[CurrentUser, Depends(require_roles(*CAN_DECIDE))]
) -> list[DraftView] | JSONResponse:
    """Every draft version of the clock, newest first (old versions are the edit trail)."""
    try:
        async with tenant_session(user.tenant_id) as session:
            clock, found = await drafting.drafts_of(session, clock_id)
            return [await _draft_view(session, d, clock) for d in found]
    except drafting.DraftError as exc:
        return _draft_error(exc)


@router.put("/drafts/{draft_id}", response_model=DraftView)
async def edit_draft(
    draft_id: uuid.UUID,
    body: DraftEditIn,
    user: Annotated[CurrentUser, Depends(require_roles(*CAN_DECIDE))],
) -> DraftView | JSONResponse:
    """Save an edit of a ready draft as a new version; the edited version is kept."""
    try:
        async with tenant_session(user.tenant_id) as session:
            draft = await drafting.edit_draft(
                session,
                user,
                draft_id,
                addressee=body.addressee,
                subject=body.subject,
                body=body.body,
            )
            _, clock = await drafting.draft_with_clock(session, draft.id)
            return await _draft_view(session, draft, clock)
    except drafting.DraftError as exc:
        return _draft_error(exc)


@router.get("/drafts/{draft_id}.docx", response_model=None)
async def download_draft(
    draft_id: uuid.UUID,
    user: Annotated[CurrentUser, Depends(require_roles(*CAN_DECIDE))],
    store: Annotated[ObjectStore, Depends(get_object_store)],
) -> Response:
    """The draft as a Word file. Bina never sends it."""
    try:
        async with tenant_session(user.tenant_id) as session:
            found = await drafting.download(session, store, user, draft_id)
    except drafting.DraftError as exc:
        return _draft_error(exc)
    disposition = (
        f'attachment; filename="{found.filename}"; '
        f"filename*=UTF-8''{quote(found.filename_unicode, safe='')}"
    )
    return Response(
        content=found.content,
        media_type=LETTERHEAD_CONTENT_TYPE,
        headers={"Content-Disposition": disposition},
    )


router.include_router(upload_router)
