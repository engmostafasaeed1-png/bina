"""Deadline clocks: a confirmed duty counted from a start date to its due date, with reminders.

A clock is created ``running`` only when a person confirms an event (``confirm_event``), or
``proposed`` as a follow-on of a clock marked sent, which a person then confirms
(``confirm_proposed``). Nothing else starts a clock, and every change is audited under a row
lock on the clock, so concurrent actions run one after another.

Reminder steps go out at 08:00 tenant time 14, 7, 3 and 1 days before the due date and on the
day after it (overdue). A step whose time has already passed when its schedule is made is
recorded ``skipped`` with a reason, and one ``new_deadline`` step goes out at once instead.
A start-date change or a reopen starts a new generation of steps; the old generation's unsent
steps are cancelled with a reason. This module only maintains the step rows; the worker sends
them.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo

from sqlalchemy import case, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import record_event
from app.auth import CurrentUser
from app.directory import Directory, DirectoryUnavailableError
from app.documents.intake import IntakeError, discard_object, ingest_pdf
from app.documents.storage import ObjectStore
from app.notices.calendar import DueDate, Period, WorkCalendar, compute_due, format_dual
from app.notices.letters import confirmed_duties, normalise_ref
from app.notices.models import Clock, NoticeDuty, PossibleEvent, ReminderStep, SignedCopy
from app.projects.models import Contract, ContractDocument, Letter
from app.tenants.settings import get_work_settings

StepStatus = Literal["pending", "skipped"]
Urgency = Literal["overdue", "le7", "le14", "later"]

# (step, days from the due date); "overdue" goes out the morning after the due day ends.
SCHEDULE: tuple[tuple[str, int], ...] = (
    ("d14", -14),
    ("d7", -7),
    ("d3", -3),
    ("d1", -1),
    ("overdue", 1),
)
SEND_TIME = time(8)
SKIPPED_REASON = "clock started after this step"
START_CHANGED_REASON = "start date changed"
NOTICE_SENT_REASON = "notice sent"
WITHDRAWN_REASON = "clock withdrawn"
# Added to a step's reason in every later state once an attempt may have reached recipients.
MAYBE_DELIVERED_NOTE = "an earlier attempt may have been delivered"
# System-written start reasons (a start-date change stores the person's own reason instead).
EVENT_DATE_REASON = "Event date"
ENTERED_REASON = "Entered when confirming"
FOLLOW_ON_REASON = "Notice under {clause_ref} marked sent"
# Steps not yet out. A step being sent right now ("sending") is left to the worker to finish;
# a "failed" step gave up for good and keeps its reason (ruling R26).
UNSENT = ("pending",)


def now() -> datetime:
    """The current time; tests replace this to make schedules deterministic."""
    return datetime.now(UTC)


class ClockError(Exception):
    """A refused clock action: an HTTP status, a short code and a message for the user."""

    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(code)
        self.status_code = status_code
        self.code = code
        self.message = message


def _invalid_state(clock: Clock) -> ClockError:
    return ClockError(409, "invalid_state", f"This is not possible for a {clock.status} clock.")


def _required(value: str | None, code: str, message: str) -> str:
    cleaned = (value or "").strip()
    if not cleaned:
        raise ClockError(422, code, message)
    return cleaned


async def _known_owner(directory: Directory, user: CurrentUser, value: str | None) -> str:
    """The trimmed owner id if it is a user of the caller's tenant directory.

    Fails closed: when the directory cannot be read, the action is refused (503), never taken
    with an unchecked owner.
    """
    owner = _required(value, "owner_required", "Choose who owns this deadline.")
    try:
        known = {u.user_id for u in await directory.users(user.tenant_id)}
    except DirectoryUnavailableError:
        raise ClockError(
            503,
            "directory_unavailable",
            "The user directory is unavailable, so the owner can't be checked. Try again soon.",
        ) from None
    if owner not in known:
        raise ClockError(422, "unknown_owner", "Choose an owner from your company's users.")
    return owner


# --- Schedule -----------------------------------------------------------------------------


@dataclass(frozen=True)
class PlannedStep:
    step: str
    send_at: datetime
    status: StepStatus
    reason: str | None


def plan_steps(due: date, now: datetime, tz: ZoneInfo) -> list[PlannedStep]:
    """The reminder steps of a clock due on ``due``, as of ``now`` (timezone-aware).

    Steps at or before ``now`` are skipped with a reason; if any are, a ``new_deadline`` step
    at ``now`` tells the owner at once.
    """
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    planned: list[PlannedStep] = []
    for step, offset in SCHEDULE:
        send_at = datetime.combine(due + timedelta(days=offset), SEND_TIME, tzinfo=tz)
        if send_at <= now:
            planned.append(PlannedStep(step, send_at, "skipped", SKIPPED_REASON))
        else:
            planned.append(PlannedStep(step, send_at, "pending", None))
    if any(p.status == "skipped" for p in planned):
        planned.append(PlannedStep("new_deadline", now, "pending", None))
    return planned


def urgency(days_left: int) -> Urgency:
    if days_left < 0:
        return "overdue"
    if days_left <= 7:
        return "le7"
    if days_left <= 14:
        return "le14"
    return "later"


def today(tz: ZoneInfo) -> date:
    return now().astimezone(tz).date()


def _period(duty: NoticeDuty) -> Period:
    # A confirmed duty always has a complete period (checked by the database, migration 0008).
    return Period(duty.period_value, duty.period_unit, duty.month_calendar)  # type: ignore[arg-type]


def _stored_due(due: DueDate) -> dict[str, Any]:
    """The due date with the calculation that produced it, as stored on the clock."""
    return {
        "due_date": due.due,
        "explanation_en": due.explanation_en,
        "explanation_ar": due.explanation_ar,
        "falls_on_non_working_day": due.falls_on_non_working_day,
    }


def due_for(start: date, duty: NoticeDuty, work: WorkCalendar) -> DueDate:
    try:
        return compute_due(start, _period(duty), work)
    except ValueError:
        raise ClockError(
            422, "date_out_of_range", "This date is outside the supported calendar range."
        ) from None


async def _next_generation(session: AsyncSession, clock_id: uuid.UUID) -> int:
    latest = (
        await session.execute(
            select(func.max(ReminderStep.generation)).where(ReminderStep.clock_id == clock_id)
        )
    ).scalar_one()
    return (latest or 0) + 1


async def _schedule(
    session: AsyncSession, clock: Clock, tz: ZoneInfo, *, keep_sent: bool = False
) -> dict[str, Any]:
    """Add a new generation of steps for ``clock``; with ``keep_sent``, steps already sent in
    an earlier generation are not planned again. Returns a summary for the audit log."""
    generation = await _next_generation(session, clock.id)
    planned = plan_steps(clock.due_date, now(), tz)
    if keep_sent:
        sent = set(
            (
                await session.execute(
                    select(ReminderStep.step).where(
                        ReminderStep.clock_id == clock.id,
                        ReminderStep.status == "sent",
                        ReminderStep.step != "new_deadline",
                    )
                )
            ).scalars()
        )
        planned = [p for p in planned if p.step not in sent]
        if not any(p.status == "skipped" for p in planned):
            planned = [p for p in planned if p.step != "new_deadline"]
    session.add_all(
        ReminderStep(
            id=uuid.uuid4(),
            tenant_id=clock.tenant_id,
            clock_id=clock.id,
            generation=generation,
            step=p.step,
            send_at=p.send_at,
            status=p.status,
            reason=p.reason,
        )
        for p in planned
    )
    await session.flush()
    return {
        "generation": generation,
        "skipped_steps": [p.step for p in planned if p.status == "skipped"],
    }


async def _cancel_unsent(session: AsyncSession, clock_id: uuid.UUID, reason: str) -> int:
    """Cancel the clock's ``pending`` steps with ``reason``. A step an earlier attempt may have
    reached the recipients with keeps that note; ``failed`` and ``sending`` steps are left."""
    result = await session.execute(
        update(ReminderStep)
        .where(ReminderStep.clock_id == clock_id, ReminderStep.status.in_(UNSENT))
        .values(
            status="cancelled",
            reason=case(
                (ReminderStep.maybe_delivered, f"{reason}; {MAYBE_DELIVERED_NOTE}"),
                else_=reason,
            ),
            lease_until=None,
        )
        .returning(ReminderStep.id)
    )
    return len(result.all())


# --- Loading under lock -------------------------------------------------------------------


async def _locked_clock(session: AsyncSession, clock_id: uuid.UUID) -> Clock:
    clock = (
        await session.execute(select(Clock).where(Clock.id == clock_id).with_for_update())
    ).scalar_one_or_none()
    if clock is None:
        raise ClockError(404, "not_found", "Clock not found.")
    return clock


async def _duty(session: AsyncSession, duty_id: uuid.UUID) -> NoticeDuty:
    return (await session.execute(select(NoticeDuty).where(NoticeDuty.id == duty_id))).scalar_one()


async def _current_duty(
    session: AsyncSession, contract_id: uuid.UUID, duty_id: uuid.UUID
) -> NoticeDuty:
    """A confirmed duty of the contract that belongs to its current register.

    The current register is the version ``letters.current_register`` names (ruling R25); a
    confirmed duty of another version is refused as stale rather than mixed in.
    """
    duty = (
        await session.execute(
            select(NoticeDuty).where(
                NoticeDuty.id == duty_id,
                NoticeDuty.contract_id == contract_id,
                NoticeDuty.status == "confirmed",
            )
        )
    ).scalar_one_or_none()
    if duty is None:
        raise ClockError(
            422, "invalid_duty", "Choose a confirmed duty of this contract's notice register."
        )
    if duty.id not in {d.id for d in await confirmed_duties(session, contract_id)}:
        raise ClockError(
            409, "stale_duty", "A newer notice register exists; choose the duty from that one."
        )
    return duty


# --- Actions ------------------------------------------------------------------------------


async def confirm_event(
    session: AsyncSession,
    user: CurrentUser,
    event_id: uuid.UUID,
    *,
    start_date: date | None,
    owner_user_id: str,
    directory: Directory,
    duty_id: uuid.UUID | None = None,
) -> Clock:
    """Confirm a proposed event and start its clock.

    The duty is the event's, or ``duty_id`` (needed when the event has none). The start date is
    ``start_date``, else the event's date (needed when the event has none). The owner must be
    a user of the tenant's directory (checked before any row is locked).
    """
    owner = await _known_owner(directory, user, owner_user_id)
    event = (
        await session.execute(
            select(PossibleEvent).where(PossibleEvent.id == event_id).with_for_update()
        )
    ).scalar_one_or_none()
    if event is None:
        raise ClockError(404, "not_found", "Event not found.")
    if event.status != "proposed":
        raise ClockError(409, "already_decided", "This event has already been decided.")
    chosen = duty_id or event.duty_id
    if chosen is None:
        raise ClockError(422, "duty_required", "Choose the notice duty this event starts.")
    duty = await _current_duty(session, event.contract_id, chosen)
    start = start_date or event.event_date
    if start is None:
        raise ClockError(422, "start_date_required", "Enter the date the clock starts from.")
    tz, work = await get_work_settings(session, user.tenant_id)
    due = due_for(start, duty, work)

    event.status = "confirmed"
    event.duty_id = duty.id
    event.decided_by = user.user_id
    event.decided_at = func.now()
    clock = Clock(
        id=uuid.uuid4(),
        tenant_id=user.tenant_id,
        contract_id=event.contract_id,
        duty_id=duty.id,
        event_id=event.id,
        parent_clock_id=None,
        start_date=start,
        start_reason=EVENT_DATE_REASON if start == event.event_date else ENTERED_REASON,
        **_stored_due(due),
        owner_user_id=owner,
        status="running",
        created_by=user.user_id,
    )
    session.add(clock)
    await session.flush()
    schedule = await _schedule(session, clock, tz)
    await record_event(
        session,
        user,
        "event.confirmed",
        "event",
        str(event.id),
        data={
            "contract_id": str(event.contract_id),
            "duty_id": str(duty.id),
            "clause_ref": duty.clause_ref,
            "clock_id": str(clock.id),
        },
    )
    await record_event(
        session,
        user,
        "clock.started",
        "clock",
        str(clock.id),
        data={
            "event_id": str(event.id),
            "duty_id": str(duty.id),
            "clause_ref": duty.clause_ref,
            "start_date": start.isoformat(),
            "due_date": due.due.isoformat(),
            "owner_user_id": owner,
            **schedule,
        },
    )
    await session.refresh(clock)
    return clock


async def edit_start(
    session: AsyncSession, user: CurrentUser, clock_id: uuid.UUID, start_date: date, reason: str
) -> Clock:
    """Change a clock's start date (with a reason) and recompute its due date.

    For a running clock, the unsent steps of the old schedule are cancelled and a new
    generation is planned without the steps already sent.
    """
    reason = _required(reason, "reason_required", "A reason is required.")
    clock = await _locked_clock(session, clock_id)
    if clock.status not in ("running", "proposed"):
        raise _invalid_state(clock)
    duty = await _duty(session, clock.duty_id)
    tz, work = await get_work_settings(session, user.tenant_id)
    due = due_for(start_date, duty, work)
    old_start, old_due = clock.start_date, clock.due_date
    clock.start_date, clock.start_reason = start_date, reason
    for column, value in _stored_due(due).items():
        setattr(clock, column, value)
    await session.flush()
    data: dict[str, Any] = {
        "old_start_date": old_start.isoformat(),
        "start_date": start_date.isoformat(),
        "old_due_date": old_due.isoformat(),
        "due_date": due.due.isoformat(),
        "reason": reason,
    }
    if clock.status == "running":
        data["cancelled_steps"] = await _cancel_unsent(session, clock.id, START_CHANGED_REASON)
        data.update(await _schedule(session, clock, tz, keep_sent=True))
    await record_event(session, user, "clock.start_edited", "clock", str(clock.id), data=data)
    await session.refresh(clock)
    return clock


async def _in_project(
    session: AsyncSession, document_id: uuid.UUID, contract_id: uuid.UUID
) -> bool:
    """Whether the document is a letter, a contract document or a signed copy (of any clock)
    of the contract's project."""
    project_id = (
        await session.execute(select(Contract.project_id).where(Contract.id == contract_id))
    ).scalar_one()
    as_letter = select(Letter.id).where(
        Letter.document_id == document_id, Letter.project_id == project_id
    )
    as_contract_document = (
        select(ContractDocument.document_id)
        .join(
            Contract,
            (Contract.tenant_id == ContractDocument.tenant_id)
            & (Contract.id == ContractDocument.contract_id),
        )
        .where(ContractDocument.document_id == document_id, Contract.project_id == project_id)
    )
    as_signed_copy = (
        select(SignedCopy.document_id)
        .join(Clock, (Clock.tenant_id == SignedCopy.tenant_id) & (Clock.id == SignedCopy.clock_id))
        .join(
            Contract,
            (Contract.tenant_id == Clock.tenant_id) & (Contract.id == Clock.contract_id),
        )
        .where(SignedCopy.document_id == document_id, Contract.project_id == project_id)
    )
    found = (
        await session.execute(
            select(as_letter.exists() | as_contract_document.exists() | as_signed_copy.exists())
        )
    ).scalar_one()
    return bool(found)


SIGNED_COPY_KIND = "correspondence"


async def file_signed_copy(
    session: AsyncSession,
    store: ObjectStore,
    user: CurrentUser,
    clock_id: uuid.UUID,
    title: str,
    data: bytes,
) -> tuple[uuid.UUID, str | None]:
    """Store the signed copy of a running clock's notice.

    Returns its document id and the storage key written (None when an existing document is
    reused), so the caller can remove the object if its transaction then fails.

    The PDF goes through Plan 01 intake (size, header, duplicate and parse checks) and is
    linked to the clock, which places it in the clock's project. It is not filed as a letter,
    so no reading job starts. A file already uploaded is reused only when it belongs to the
    same project. Runs in the caller's tenant transaction; the upload is audited on the clock.
    """
    clock = await _locked_clock(session, clock_id)
    if clock.status != "running":
        raise ClockError(409, "clock_not_running", "Only a running clock can get a signed copy.")
    reused, stored_key = False, None
    try:
        document = await ingest_pdf(session, store, user, title, SIGNED_COPY_KIND, data)
        document_id, stored_key = document.id, document.storage_key
    except IntakeError as exc:
        if exc.code != "duplicate" or exc.existing_id is None:
            raise
        if not await _in_project(session, exc.existing_id, clock.contract_id):
            raise ClockError(
                409, "duplicate_elsewhere", "This file is already uploaded outside this project."
            ) from None
        document_id, reused = exc.existing_id, True
    try:
        await _link_signed_copy(session, user, clock, document_id, reused)
    except BaseException:
        if stored_key is not None:
            await discard_object(store, stored_key)  # the transaction rolls back
        raise
    return document_id, stored_key


async def _link_signed_copy(
    session: AsyncSession, user: CurrentUser, clock: Clock, document_id: uuid.UUID, reused: bool
) -> None:
    linked = (
        await session.execute(
            select(SignedCopy.id).where(
                SignedCopy.clock_id == clock.id, SignedCopy.document_id == document_id
            )
        )
    ).scalar_one_or_none()
    if linked is None:
        session.add(
            SignedCopy(
                id=uuid.uuid4(),
                tenant_id=clock.tenant_id,
                clock_id=clock.id,
                document_id=document_id,
                created_by=user.user_id,
            )
        )
        await session.flush()
    await record_event(
        session,
        user,
        "clock.signed_copy_uploaded",
        "clock",
        str(clock.id),
        data={"document_id": str(document_id), "reused": reused},
    )


async def mark_sent(
    session: AsyncSession,
    user: CurrentUser,
    clock_id: uuid.UUID,
    sent_on: date,
    signed_copy_document_id: uuid.UUID,
) -> list[Clock]:
    """Record that the notice went out (outside Bina) and stop the clock.

    Unsent steps are cancelled. Each follow-on duty named by the clock's duty that is a
    confirmed duty of the current register gets a ``proposed`` clock from ``sent_on``; a
    person confirms it before it runs. Returns those follow-on clocks.

    Open in every licence state (``enforce.DEADLINE_EXEMPT``), so follow-on clocks may be proposed
    while the licence is read-only or notices is dropped; nobody can confirm them then.
    """
    clock = await _locked_clock(session, clock_id)
    if clock.status != "running":
        raise _invalid_state(clock)
    tz, work = await get_work_settings(session, user.tenant_id)
    if sent_on > today(tz):
        raise ClockError(422, "sent_in_future", "The sent date cannot be in the future.")
    if not await _in_project(session, signed_copy_document_id, clock.contract_id):
        raise ClockError(
            422, "invalid_document", "Attach the signed copy as a document of this project."
        )
    cancelled = await _cancel_unsent(session, clock.id, NOTICE_SENT_REASON)
    clock.status = "sent"
    clock.sent_on = sent_on
    clock.signed_copy_document_id = signed_copy_document_id
    await session.flush()
    await record_event(
        session,
        user,
        "clock.sent",
        "clock",
        str(clock.id),
        data={
            "sent_on": sent_on.isoformat(),
            "signed_copy_document_id": str(signed_copy_document_id),
            "cancelled_steps": cancelled,
        },
    )

    duty = await _duty(session, clock.duty_id)
    wanted = {normalise_ref(ref) for ref in duty.follow_on_refs}
    proposed = set(
        (
            await session.execute(select(Clock.duty_id).where(Clock.parent_clock_id == clock.id))
        ).scalars()
    )
    follow_ons: list[Clock] = []
    for follow in await confirmed_duties(session, clock.contract_id):
        if (
            follow.id == duty.id
            or follow.id in proposed
            or normalise_ref(follow.clause_ref) not in wanted
        ):
            continue
        due = due_for(sent_on, follow, work)
        follow_on = Clock(
            id=uuid.uuid4(),
            tenant_id=clock.tenant_id,
            contract_id=clock.contract_id,
            duty_id=follow.id,
            event_id=None,
            parent_clock_id=clock.id,
            start_date=sent_on,
            start_reason=FOLLOW_ON_REASON.format(clause_ref=duty.clause_ref),
            **_stored_due(due),
            owner_user_id=clock.owner_user_id,
            status="proposed",
            created_by=user.user_id,
        )
        session.add(follow_on)
        await session.flush()
        proposed.add(follow.id)
        await record_event(
            session,
            user,
            "clock.follow_on_proposed",
            "clock",
            str(follow_on.id),
            data={
                "parent_clock_id": str(clock.id),
                "duty_id": str(follow.id),
                "clause_ref": follow.clause_ref,
                "start_date": sent_on.isoformat(),
                "due_date": due.due.isoformat(),
            },
        )
        await session.refresh(follow_on)
        follow_ons.append(follow_on)
    await session.refresh(clock)
    return follow_ons


async def confirm_proposed(
    session: AsyncSession,
    user: CurrentUser,
    clock_id: uuid.UUID,
    owner_user_id: str | None = None,
    *,
    directory: Directory,
) -> Clock:
    """Start a proposed follow-on clock, keeping its owner unless ``owner_user_id`` is given
    (a new owner must be a user of the tenant's directory)."""
    owner = None if owner_user_id is None else await _known_owner(directory, user, owner_user_id)
    clock = await _locked_clock(session, clock_id)
    if clock.status != "proposed":
        raise _invalid_state(clock)
    duty = await _current_duty(session, clock.contract_id, clock.duty_id)
    tz, _ = await get_work_settings(session, user.tenant_id)
    clock.status = "running"
    if owner is not None:
        clock.owner_user_id = owner
    await session.flush()
    schedule = await _schedule(session, clock, tz)
    await record_event(
        session,
        user,
        "clock.confirmed",
        "clock",
        str(clock.id),
        data={
            "duty_id": str(duty.id),
            "clause_ref": duty.clause_ref,
            "start_date": clock.start_date.isoformat(),
            "due_date": clock.due_date.isoformat(),
            "owner_user_id": clock.owner_user_id,
            **schedule,
        },
    )
    await session.refresh(clock)
    return clock


async def withdraw(
    session: AsyncSession, user: CurrentUser, clock_id: uuid.UUID, reason: str
) -> Clock:
    """Stop a running clock, or decline a proposed one, with a reason; unsent steps cancel."""
    reason = _required(reason, "reason_required", "A reason is required.")
    clock = await _locked_clock(session, clock_id)
    if clock.status not in ("running", "proposed"):
        raise _invalid_state(clock)
    previous = clock.status
    cancelled = await _cancel_unsent(session, clock.id, WITHDRAWN_REASON)
    clock.status = "withdrawn"
    clock.withdraw_reason = reason
    await session.flush()
    await record_event(
        session,
        user,
        "clock.withdrawn",
        "clock",
        str(clock.id),
        data={"reason": reason, "previous_status": previous, "cancelled_steps": cancelled},
    )
    await session.refresh(clock)
    return clock


async def reopen(session: AsyncSession, user: CurrentUser, clock_id: uuid.UUID) -> Clock:
    """Reopen a withdrawn clock: one that had run runs again with a fresh schedule (a new
    generation); a declined follow-on goes back to proposed."""
    clock = await _locked_clock(session, clock_id)
    if clock.status != "withdrawn":
        raise _invalid_state(clock)
    await _current_duty(session, clock.contract_id, clock.duty_id)
    ran = await _next_generation(session, clock.id) > 1
    clock.status = "running" if ran else "proposed"
    clock.withdraw_reason = None
    await session.flush()
    data: dict[str, Any] = {"status": clock.status}
    if ran:
        tz, _ = await get_work_settings(session, user.tenant_id)
        data.update(await _schedule(session, clock, tz))
    await record_event(session, user, "clock.reopened", "clock", str(clock.id), data=data)
    await session.refresh(clock)
    return clock


# --- Reading ------------------------------------------------------------------------------


@dataclass(frozen=True)
class ClockFacts:
    """What a clock shows: its countdown and its due date in both calendars, with the sum."""

    days_left: int
    urgency: Urgency
    due_dual_en: str
    due_dual_ar: str
    explanation_en: str
    explanation_ar: str
    falls_on_non_working_day: bool


def facts(clock: Clock, on: date) -> ClockFacts:
    """The facts of ``clock`` as of tenant day ``on``.

    The calculation and the non-working-day flag are the ones stored when the due date was
    computed; a later calendar change does not rewrite them.
    """
    days_left = (clock.due_date - on).days
    return ClockFacts(
        days_left=days_left,
        urgency=urgency(days_left),
        due_dual_en=format_dual(clock.due_date, "en"),
        due_dual_ar=format_dual(clock.due_date, "ar"),
        explanation_en=clock.explanation_en,
        explanation_ar=clock.explanation_ar,
        falls_on_non_working_day=clock.falls_on_non_working_day,
    )


async def open_clocks(session: AsyncSession) -> list[tuple[Clock, NoticeDuty]]:
    """Running and proposed clocks of the tenant with their duties, soonest due first."""
    rows = await session.execute(
        select(Clock, NoticeDuty)
        .join(NoticeDuty, NoticeDuty.id == Clock.duty_id)
        .where(Clock.status.in_(("running", "proposed")))
        .order_by(Clock.due_date, Clock.created_at, Clock.id)
    )
    return [(clock, duty) for clock, duty in rows]


async def clock_with_duty(
    session: AsyncSession, clock_id: uuid.UUID
) -> tuple[Clock, NoticeDuty] | None:
    row = (
        await session.execute(
            select(Clock, NoticeDuty)
            .join(NoticeDuty, NoticeDuty.id == Clock.duty_id)
            .where(Clock.id == clock_id)
        )
    ).one_or_none()
    return None if row is None else (row[0], row[1])


async def steps_of(session: AsyncSession, clock_id: uuid.UUID) -> list[ReminderStep]:
    rows = await session.execute(
        select(ReminderStep)
        .where(ReminderStep.clock_id == clock_id)
        .order_by(ReminderStep.generation, ReminderStep.send_at, ReminderStep.step)
    )
    return list(rows.scalars())


async def history_of(session: AsyncSession, clock_id: uuid.UUID) -> list[Any]:
    """The clock's audit trail, oldest first."""
    rows = await session.execute(
        text(
            "select at, actor_id, action, outcome, data from audit_events "
            "where target_type = 'clock' and target_id = :id order by id"
        ),
        {"id": str(clock_id)},
    )
    return list(rows)
