"""Notices API: the register (extract, read, confirm or reject duties) and letters (upload,
read, manual events, dismiss, export dismissals)."""

import csv
import io
import uuid
from datetime import date, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import record_event
from app.auth import CurrentUser
from app.db import tenant_session
from app.documents.intake import MAX_BYTES, IntakeCode, IntakeError, discard_object
from app.documents.models import Document
from app.documents.router import SizeLimitedRoute, get_object_store
from app.documents.storage import ObjectStore
from app.notices import letters
from app.notices.calendar import MonthCalendar, Period, PeriodUnit, format_dual
from app.notices.checklists import Checklist, checklist_for_form
from app.notices.models import NoticeDuty, PossibleEvent, Register
from app.notices.register import (
    ContractNotFoundError,
    NoDocumentsError,
    RegisterInProgressError,
    effective_status,
    natural_key,
    refresh_unmatched,
    start_extraction,
)
from app.projects.models import Contract, Letter
from app.roles import CAN_DECIDE, CAN_READ, CAN_UPLOAD, require_roles

router = APIRouter(tags=["notices"])

NOT_FOUND_IN_DOCUMENTS = "Not found in the uploaded documents."
NO_CHECKLIST_MESSAGE = "No built-in checklist for this contract form."
STANDARD_LABEL = "Standard clause — General Conditions not uploaded."
PREVIOUS_LABEL = "Previous version"
INVALID_PERIOD_MESSAGE = (
    "A confirmed duty needs a period: a whole number of calendar days, working days or months, "
    "and a period in months needs its calendar (Gregorian or Hijri)."
)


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
    follow_on_refs: list[str]
    status: Literal["proposed", "confirmed", "rejected"]
    decided_by: str | None
    decided_at: datetime | None
    reject_reason: str | None
    label: str | None = None  # "Previous version" for confirmed duties of older versions


class ChecklistGap(BaseModel):
    key: str
    clause_ref: str
    title: str
    kind: str
    typical_period: str | None
    note: str | None
    message: str


class RegisterView(BaseModel):
    contract_id: uuid.UUID
    # "register" would shadow BaseModel.register; it is still sent as "register".
    latest: RegisterSummary | None = Field(serialization_alias="register")
    duties: list[DutyView]
    previous_confirmed: list[DutyView]
    unmatched_checklist: list[ChecklistGap]
    checklist_available: bool
    checklist_message: str | None
    checklists_verified: bool


class ConfirmIn(BaseModel):
    period_value: int | None = None
    period_unit: PeriodUnit | None = None
    month_calendar: MonthCalendar | None = None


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
        label=label,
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
                gaps = [
                    ChecklistGap(
                        key=item.key,
                        clause_ref=item.clause_ref,
                        title=item.title,
                        kind=item.kind,
                        typical_period=item.typical_period,
                        note=item.note,
                        message=NOT_FOUND_IN_DOCUMENTS,
                    )
                    for key in latest.unmatched_checklist
                    if (item := checklist.item(key)) is not None
                ]

        duties.sort(key=lambda d: (natural_key(d.clause_ref), d.kind, str(d.id)))
        previous.sort(key=lambda d: (natural_key(d.clause_ref), -d.version, str(d.id)))
        return RegisterView(
            contract_id=contract_id,
            latest=summary,
            duties=duties,
            previous_confirmed=previous,
            unmatched_checklist=gaps,
            checklist_available=checklist is not None,
            checklist_message=None if checklist is not None else NO_CHECKLIST_MESSAGE,
            checklists_verified=checklist.verified if checklist is not None else False,
        )


async def _decidable_duty(
    session: AsyncSession, duty_id: uuid.UUID
) -> tuple[NoticeDuty, Register] | JSONResponse:
    """The duty and its register, both locked, or a 409 when it cannot be decided any more.

    Locking the register (always after the duty) makes decisions on one register run one after
    another, so the unmatched-checklist recompute on reject sees every committed decision.
    """
    duty = (
        await session.execute(select(NoticeDuty).where(NoticeDuty.id == duty_id).with_for_update())
    ).scalar_one_or_none()
    if duty is None:
        raise HTTPException(status_code=404, detail="Duty not found.")
    if duty.status != "proposed":
        return _conflict("already_decided", "This duty has already been decided.")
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
        return _conflict("stale_version", "A newer register version exists; decide the duty there.")
    return duty, register


@router.post("/duties/{duty_id}/confirm", response_model=DutyView)
async def confirm_duty(
    duty_id: uuid.UUID,
    body: ConfirmIn,
    user: Annotated[CurrentUser, Depends(require_roles(*CAN_DECIDE))],
) -> DutyView | JSONResponse:
    async with tenant_session(user.tenant_id) as session:
        found = await _decidable_duty(session, duty_id)
        if isinstance(found, JSONResponse):
            return found
        duty, register = found
        given = body.model_fields_set
        value = body.period_value if "period_value" in given else duty.period_value
        unit = body.period_unit if "period_unit" in given else duty.period_unit
        calendar: str | None
        if "month_calendar" in given:
            calendar = body.month_calendar
        else:
            calendar = duty.month_calendar if unit == "months" else None
        try:
            Period(value, unit, calendar)  # type: ignore[arg-type]
        except ValueError:
            return JSONResponse(
                status_code=422,
                content={"detail": INVALID_PERIOD_MESSAGE, "code": "invalid_period"},
            )
        corrected = (value, unit, calendar) != (
            duty.period_value,
            duty.period_unit,
            duty.month_calendar,
        )
        duty.period_value, duty.period_unit, duty.month_calendar = value, unit, calendar
        duty.status = "confirmed"
        duty.decided_by = user.user_id
        duty.decided_at = func.now()
        await record_event(
            session,
            user,
            "duty.confirmed",
            "duty",
            str(duty.id),
            data={
                "register_id": str(register.id),
                "clause_ref": duty.clause_ref,
                "period_value": value,
                "period_unit": unit,
                "month_calendar": calendar,
                "corrected": corrected,
            },
        )
        await session.flush()
        await session.refresh(duty)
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
    kind: Literal["trigger", "received_notice"]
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
    created_at: datetime
    events: list[EventView]


class ManualEventIn(BaseModel):
    duty_id: uuid.UUID
    what: str = Field(max_length=2000)
    event_date: date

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
                "created_at": letter.created_at,
                "events": await _event_views(session, events),
            }
        )


@router.post("/contracts/{contract_id}/events", status_code=201, response_model=EventView)
async def add_event(
    contract_id: uuid.UUID,
    body: ManualEventIn,
    user: Annotated[CurrentUser, Depends(require_roles(*CAN_UPLOAD))],
) -> EventView | JSONResponse:
    async with tenant_session(user.tenant_id) as session:
        try:
            event = await letters.add_manual_event(
                session, user, contract_id, body.duty_id, body.what, body.event_date
            )
        except letters.ContractNotFoundError:
            raise HTTPException(status_code=404, detail="Contract not found.") from None
        except letters.InvalidDutyError:
            return JSONResponse(
                status_code=422, content={"detail": INVALID_DUTY_MESSAGE, "code": "invalid_duty"}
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


router.include_router(upload_router)
