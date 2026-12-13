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

A clock of a duty the other side owes (``owed_by = 'other_side'``) is a *watching* clock: it
counts their period the same way, with the same calendar, but plans no reminder steps, and our
own actions (signed copy, mark sent) are refused on it. When their notice arrives the clock
records ``received_on`` and becomes ``received``; how many days after their period ended it
came is ``late_by_days``. Only the dates and the count are stated: people decide what it means.
"""

import uuid
from collections.abc import Collection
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
from app.notices.calendar import (
    DueDate,
    Period,
    WorkCalendar,
    compute_due,
    format_dual,
    immediate_due,
)
from app.notices.letters import confirmed_duties, normalise_ref
from app.notices.models import Clock, NoticeDuty, PossibleEvent, ReminderStep, SignedCopy
from app.notices.sides import OwedBy
from app.projects.models import Contract, ContractDocument, Letter
from app.tenants.settings import get_work_settings

StepStatus = Literal["pending", "skipped"]
# "immediate": a duty due at once, with no countdown (never "overdue" by days).
Urgency = Literal["overdue", "le7", "le14", "later", "immediate"]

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
RECEIVED_FOLLOW_ON_REASON = "Their notice under {clause_ref} received"
NO_START_REASON = "No start date known"  # their notice came before any start was entered
# How long a received clock of the other side's stays on the Deadlines list (ruling F13).
RECEIVED_LISTED_DAYS = 28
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


def is_theirs(duty: NoticeDuty) -> bool:
    """Whether the other side owes ``duty`` (a duty not yet flushed reads None: ours)."""
    return duty.owed_by == "other_side"


def _not_our_notice() -> ClockError:
    return ClockError(
        409,
        "not_our_notice",
        "The other side owes this notice. Your side does not send it, so there is nothing to "
        "sign or mark sent.",
    )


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


async def company_today(session: AsyncSession, tenant_id: uuid.UUID) -> date:
    """Today's date in the tenant's time zone."""
    tz, _ = await get_work_settings(session, tenant_id)
    return today(tz)


def _period(duty: NoticeDuty) -> Period:
    # A confirmed duty that is not immediate always has a complete period (checked by the
    # database, migrations 0008 and 0046).
    return Period(duty.period_value, duty.period_unit, duty.month_calendar)  # type: ignore[arg-type]


def _stored_due(due: DueDate) -> dict[str, Any]:
    """The due date with the calculation that produced it, as stored on the clock."""
    return {
        "due_date": due.due,
        "explanation_en": due.explanation_en,
        "explanation_ar": due.explanation_ar,
        "falls_on_non_working_day": due.falls_on_non_working_day,
    }


_NO_DUE: dict[str, Any] = {
    "due_date": None,
    "explanation_en": None,
    "explanation_ar": None,
    "falls_on_non_working_day": None,
}


def due_for(start: date, duty: NoticeDuty, work: WorkCalendar) -> DueDate:
    """The due date of ``duty`` counted from ``start``; an immediate duty is due on ``start``."""
    try:
        if duty.immediate:
            return immediate_due(start, work)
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
    an earlier generation are not planned again. Returns a summary for the audit log.

    A watching clock (the other side's duty) gets no steps (ruling F7): this one guard covers
    every caller (confirm_event, confirm_proposed, edit_start and reopen).
    """
    duty = await _duty(session, clock.duty_id)
    if is_theirs(duty) or clock.due_date is None:
        return {"generation": None, "watching": True}
    generation = await _next_generation(session, clock.id)
    # An immediate duty has no countdown to remind along: the owner is told at once.
    planned = (
        [PlannedStep("new_deadline", now(), "pending", None)]
        if duty.immediate
        else plan_steps(clock.due_date, now(), tz)
    )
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
        if not duty.immediate and not any(p.status == "skipped" for p in planned):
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
    clock_id: uuid.UUID | None = None,
    received_on: date | None = None,
) -> Clock:
    """Confirm a proposed event and start its clock.

    The duty is the event's, or ``duty_id`` (needed when the event has none). The start date is
    ``start_date``, else the event's date (needed when the event has none). The owner must be
    a user of the tenant's directory (checked before any row is locked). On a duty the other
    side owes, the clock is a watching one (no reminder steps).

    The other side's own notice (``other_side_notice``) starts nothing: it is recorded as
    received, on ``received_on`` or else the event's date, by the running or proposed watching
    clock of its duty (``clock_id`` picks one when there are several; rulings F10, FW-R2). A
    ``start_date`` entered wins over that clock's start: its due date and lateness follow, and
    the change is audited. With no such clock, a new ``received`` clock is made from
    ``start_date`` when given, else with no start (ruling F11).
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
    if event.kind == "other_side_notice":
        if not is_theirs(duty):
            raise ClockError(422, "not_their_duty", NOT_THEIR_DUTY_MESSAGE)
        received = await _confirm_their_notice(
            session,
            user,
            event,
            duty,
            owner=owner,
            start_date=start_date,
            clock_id=clock_id,
            received_on=received_on or event.event_date,
        )
        # On a developer project their notice opens a claim to review (Plan 10, spec 5.1).
        # Imported here: the claims module reads clocks (and the router's views) at import.
        from app.notices.claims import ensure_claim

        await ensure_claim(session, user, event, received)
        return received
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


NOT_THEIR_DUTY_MESSAGE = "Only a notice or claim the other side owes can take their notice."


def _check_received_on(received_on: date | None, tz: ZoneInfo) -> date:
    if received_on is None:
        raise ClockError(
            422, "received_on_required", "Enter the date the other side's notice was received."
        )
    if received_on > today(tz):
        raise ClockError(422, "received_in_future", "The received date cannot be in the future.")
    return received_on


async def _receiving_clock(
    session: AsyncSession, duty: NoticeDuty, clock_id: uuid.UUID | None
) -> Clock | None:
    """The watching clock of ``duty`` that receives their notice (locked): a running or
    proposed one (ruling FW-R2), the one ``clock_id`` names, else the only one; None when
    there is none."""
    query = select(Clock).where(Clock.duty_id == duty.id, Clock.status.in_(("running", "proposed")))
    if clock_id is not None:
        query = query.where(Clock.id == clock_id)
    found = list(
        (await session.execute(query.order_by(Clock.created_at, Clock.id).with_for_update()))
        .scalars()
        .all()
    )
    if clock_id is not None and not found:
        raise ClockError(
            422,
            "invalid_clock",
            "Choose a running or proposed clock of this duty to receive their notice.",
        )
    if len(found) > 1:
        raise ClockError(
            422,
            "clock_required",
            "Several clocks of this duty are waiting for a notice. Choose the one their notice "
            "is for.",
        )
    return found[0] if found else None


async def _confirm_their_notice(
    session: AsyncSession,
    user: CurrentUser,
    event: PossibleEvent,
    duty: NoticeDuty,
    *,
    owner: str,
    start_date: date | None,
    clock_id: uuid.UUID | None,
    received_on: date | None,
) -> Clock:
    tz, work = await get_work_settings(session, user.tenant_id)
    on = _check_received_on(received_on, tz)
    clock = await _receiving_clock(session, duty, clock_id)
    event.status = "confirmed"
    event.duty_id = duty.id
    event.decided_by = user.user_id
    event.decided_at = func.now()
    started = clock is None
    if clock is not None and start_date is not None and start_date != clock.start_date:
        await _enter_start(session, user, clock, duty, start_date, work)
    if clock is None:
        due = None if start_date is None else due_for(start_date, duty, work)
        clock = Clock(
            id=uuid.uuid4(),
            tenant_id=user.tenant_id,
            contract_id=event.contract_id,
            duty_id=duty.id,
            event_id=event.id,
            parent_clock_id=None,
            start_date=start_date,
            start_reason=NO_START_REASON if start_date is None else ENTERED_REASON,
            **(_NO_DUE if due is None else _stored_due(due)),
            owner_user_id=owner,
            status="received",
            received_on=on,
            received_letter_id=event.letter_id,
            received_event_id=event.id,
            created_by=user.user_id,
        )
        session.add(clock)
    await session.flush()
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
    if started:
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
                "start_date": None if start_date is None else start_date.isoformat(),
                "due_date": None if clock.due_date is None else clock.due_date.isoformat(),
                "owner_user_id": owner,
                "generation": None,
                "watching": True,
            },
        )
    await _record_receipt(session, user, clock, duty, on, event.letter_id, event.id, work)
    await session.refresh(clock)
    return clock


async def _enter_start(
    session: AsyncSession,
    user: CurrentUser,
    clock: Clock,
    duty: NoticeDuty,
    start_date: date,
    work: WorkCalendar,
) -> None:
    """Give the watching ``clock`` the start the person entered (ruling FW-R2), auditing the
    old and new start and due date. A watching clock has no reminder steps to replan."""
    due = due_for(start_date, duty, work)
    old_start, old_due = clock.start_date, clock.due_date
    clock.start_date, clock.start_reason = start_date, ENTERED_REASON
    for column, value in _stored_due(due).items():
        setattr(clock, column, value)
    await session.flush()
    await record_event(
        session,
        user,
        "clock.start_edited",
        "clock",
        str(clock.id),
        data={
            "old_start_date": None if old_start is None else old_start.isoformat(),
            "start_date": start_date.isoformat(),
            "old_due_date": None if old_due is None else old_due.isoformat(),
            "due_date": due.due.isoformat(),
            "reason": ENTERED_REASON,
        },
    )


def late_by_days(clock: Clock) -> int | None:
    """How many calendar days after the end of their period the other side's notice came
    (negative: that many days before it ended); None when the start or receipt is not known.

    The period itself counts in its own unit (working days, Hijri months), as for our clocks;
    the lateness is always calendar days (ruling F28). It is a count, never a verdict.
    """
    if clock.start_date is None or clock.due_date is None or clock.received_on is None:
        return None
    return (clock.received_on - clock.due_date).days


async def _record_receipt(
    session: AsyncSession,
    user: CurrentUser,
    clock: Clock,
    duty: NoticeDuty,
    on: date,
    letter_id: uuid.UUID | None,
    event_id: uuid.UUID | None,
    work: WorkCalendar,
) -> list[Clock]:
    """Mark ``clock`` received on ``on``, audit it and propose its duty's follow-ons from ``on``."""
    previous = clock.status
    clock.status = "received"
    clock.received_on = on
    clock.received_letter_id = letter_id
    if event_id is not None:
        clock.received_event_id = event_id
    await session.flush()
    await record_event(
        session,
        user,
        "notice.clock.received",
        "clock",
        str(clock.id),
        data={
            "received_on": on.isoformat(),
            "letter_id": None if letter_id is None else str(letter_id),
            "event_id": None if event_id is None else str(event_id),
            "previous_status": None if previous == "received" else previous,
            "late_by_days": late_by_days(clock),
        },
    )
    return await propose_follow_ons(
        session,
        user,
        clock,
        duty,
        on,
        work,
        reason=RECEIVED_FOLLOW_ON_REASON.format(clause_ref=duty.clause_ref),
        letter_id=letter_id,
    )


async def _letter_of_contract(
    session: AsyncSession, letter_id: uuid.UUID, contract_id: uuid.UUID
) -> bool:
    found = (
        await session.execute(
            select(Letter.id).where(Letter.id == letter_id, Letter.contract_id == contract_id)
        )
    ).scalar_one_or_none()
    return found is not None


async def record_received(
    session: AsyncSession,
    user: CurrentUser,
    clock_id: uuid.UUID,
    received_on: date,
    letter_id: uuid.UUID | None = None,
) -> tuple[Clock, list[Clock]]:
    """Record that the other side's notice of a watching clock arrived on ``received_on``
    (through ``letter_id``, a letter of the clock's contract, when given).

    Returns the clock and the follow-on clocks proposed from ``received_on`` (ruling F9). A
    clock already received is refused (ruling F12).
    """
    clock = await _locked_clock(session, clock_id)
    duty = await _duty(session, clock.duty_id)
    if not is_theirs(duty):
        raise ClockError(
            409,
            "not_their_notice",
            "Your side owes this notice. There is no notice of the other side's to record on it.",
        )
    if clock.status not in ("running", "proposed"):
        raise _invalid_state(clock)
    tz, work = await get_work_settings(session, user.tenant_id)
    on = _check_received_on(received_on, tz)
    if letter_id is not None and not await _letter_of_contract(
        session, letter_id, clock.contract_id
    ):
        raise ClockError(422, "invalid_letter", "Choose a letter filed against this contract.")
    follow_ons = await _record_receipt(session, user, clock, duty, on, letter_id, None, work)
    await session.refresh(clock)
    return clock, follow_ons


async def edit_start(
    session: AsyncSession, user: CurrentUser, clock_id: uuid.UUID, start_date: date, reason: str
) -> Clock:
    """Change a clock's start date (with a reason) and recompute its due date.

    For a running clock, the unsent steps of the old schedule are cancelled and a new
    generation is planned without the steps already sent. A received clock of the other side's
    may get its start here, also when it had none (ruling F4): its due date and lateness follow,
    and no steps are planned.
    """
    reason = _required(reason, "reason_required", "A reason is required.")
    clock = await _locked_clock(session, clock_id)
    if clock.status not in ("running", "proposed", "received"):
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
        "old_start_date": None if old_start is None else old_start.isoformat(),
        "start_date": start_date.isoformat(),
        "old_due_date": None if old_due is None else old_due.isoformat(),
        "due_date": due.due.isoformat(),
        "reason": reason,
    }
    if clock.status == "received":
        data["late_by_days"] = late_by_days(clock)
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
    if is_theirs(await _duty(session, clock.duty_id)):
        raise _not_our_notice()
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
    duty = await _duty(session, clock.duty_id)
    if is_theirs(duty):
        raise _not_our_notice()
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

    follow_ons = await propose_follow_ons(
        session,
        user,
        clock,
        duty,
        sent_on,
        work,
        reason=FOLLOW_ON_REASON.format(clause_ref=duty.clause_ref),
    )
    await session.refresh(clock)
    return follow_ons


async def _started_from_letter(
    session: AsyncSession, duty_id: uuid.UUID, letter_id: uuid.UUID | None
) -> bool:
    """Whether ``duty_id`` already has a running or proposed clock started from an event of
    ``letter_id``: the same letter already gave that period (rulings F9, T5-R3). Two notices
    on the same day are two claims, each with its own follow-on, so the start date is no test.
    """
    if letter_id is None:
        return False
    found = (
        await session.execute(
            select(Clock.id)
            .where(
                Clock.duty_id == duty_id,
                Clock.status.in_(("running", "proposed")),
                Clock.event_id.in_(
                    select(PossibleEvent.id).where(PossibleEvent.letter_id == letter_id)
                ),
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    return found is not None


async def propose_follow_ons(
    session: AsyncSession,
    user: CurrentUser,
    parent: Clock,
    duty: NoticeDuty,
    from_date: date,
    work: WorkCalendar,
    *,
    reason: str,
    letter_id: uuid.UUID | None = None,
) -> list[Clock]:
    """Propose a clock from ``from_date`` for each follow-on duty ``duty`` names: a confirmed
    duty of the current register, with no clock proposed from ``parent`` yet and none already
    started from an event of ``letter_id`` (rulings F9, T5-R3). A person confirms each before
    it runs. Returns the clocks proposed.

    Each side's duty is its own row, so a follow-on is proposed whatever its side (ruling
    FW-R3): the Engineer's 3.7.2 after our 20.2.4 is a watching clock, with no reminders, and
    the Engineer's 3.7.2 received proposes our 3.7.5. Only when ``duty`` itself is of "either"
    party is the chain one claiming party's own, so the opposite-side twin of an "either"
    follow-on is skipped: our 20.2.1 sent never proposes their 20.2.4. After a one-party duty
    (our Engineer's 3.7.2 on an employer project) both halves of an "either" follow-on are
    proposed, ours and theirs (a watching clock).

    The follow-on counts from the day our notice was sent, or their notice received: the
    same simplification for both.
    """
    wanted = {normalise_ref(ref) for ref in duty.follow_on_refs}
    side = duty.owed_by or "us"
    own_chain = duty.owing_party == "either"
    proposed = set(
        (
            await session.execute(select(Clock.duty_id).where(Clock.parent_clock_id == parent.id))
        ).scalars()
    )
    follow_ons: list[Clock] = []
    for follow in await confirmed_duties(session, parent.contract_id):
        if (
            follow.id == duty.id
            or follow.id in proposed
            or normalise_ref(follow.clause_ref) not in wanted
            or (own_chain and follow.owing_party == "either" and (follow.owed_by or "us") != side)
            or await _started_from_letter(session, follow.id, letter_id)
        ):
            continue
        due = due_for(from_date, follow, work)
        follow_on = Clock(
            id=uuid.uuid4(),
            tenant_id=parent.tenant_id,
            contract_id=parent.contract_id,
            duty_id=follow.id,
            event_id=None,
            parent_clock_id=parent.id,
            start_date=from_date,
            start_reason=reason,
            **_stored_due(due),
            owner_user_id=parent.owner_user_id,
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
                "parent_clock_id": str(parent.id),
                "duty_id": str(follow.id),
                "clause_ref": follow.clause_ref,
                "start_date": from_date.isoformat(),
                "due_date": due.due.isoformat(),
            },
        )
        await session.refresh(follow_on)
        follow_ons.append(follow_on)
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
            "start_date": None if clock.start_date is None else clock.start_date.isoformat(),
            "due_date": None if clock.due_date is None else clock.due_date.isoformat(),
            "owner_user_id": clock.owner_user_id,
            **schedule,
        },
    )
    await session.refresh(clock)
    return clock


async def withdraw(
    session: AsyncSession, user: CurrentUser, clock_id: uuid.UUID, reason: str
) -> Clock:
    """Stop a running clock, or decline a proposed one, with a reason; unsent steps cancel.

    A received clock of the other side's can be withdrawn too (entered by mistake)."""
    reason = _required(reason, "reason_required", "A reason is required.")
    clock = await _locked_clock(session, clock_id)
    if clock.status not in ("running", "proposed", "received"):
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
    generation); a declined follow-on goes back to proposed; one that had received the other
    side's notice is received again.

    A clock had run when an event started it, it had reminder steps, or it was confirmed; a
    watching clock has no steps, so the last two are both needed (ruling F8).
    """
    clock = await _locked_clock(session, clock_id)
    if clock.status != "withdrawn":
        raise _invalid_state(clock)
    await _current_duty(session, clock.contract_id, clock.duty_id)
    ran = (
        clock.event_id is not None
        or await _next_generation(session, clock.id) > 1
        or await _was_confirmed(session, clock.id)
    )
    if clock.received_on is not None:
        clock.status = "received"
    else:
        clock.status = "running" if ran else "proposed"
    clock.withdraw_reason = None
    await session.flush()
    data: dict[str, Any] = {"status": clock.status}
    if clock.status == "running":
        tz, _ = await get_work_settings(session, user.tenant_id)
        data.update(await _schedule(session, clock, tz))
    await record_event(session, user, "clock.reopened", "clock", str(clock.id), data=data)
    await session.refresh(clock)
    return clock


async def _was_confirmed(session: AsyncSession, clock_id: uuid.UUID) -> bool:
    """Whether a person confirmed the proposed clock (its audit trail says so)."""
    found = (
        await session.execute(
            text(
                "select exists (select 1 from audit_events where target_type = 'clock' "
                "and target_id = :id and action = 'clock.confirmed')"
            ),
            {"id": str(clock_id)},
        )
    ).scalar_one()
    return bool(found)


# --- Reading ------------------------------------------------------------------------------


@dataclass(frozen=True)
class ClockFacts:
    """What a clock shows: its countdown and its due date in both calendars, with the sum.

    With no start there is no due date: every field is None. A received clock counts down no
    more (days_left and urgency None); it shows ``late_by_days`` instead.
    """

    days_left: int | None
    urgency: Urgency | None
    due_dual_en: str | None
    due_dual_ar: str | None
    explanation_en: str | None
    explanation_ar: str | None
    falls_on_non_working_day: bool | None


def facts(clock: Clock, on: date, *, immediate: bool = False) -> ClockFacts:
    """The facts of ``clock`` as of tenant day ``on``; ``immediate`` is its duty's flag.

    The calculation and the non-working-day flag are the ones stored when the due date was
    computed; a later calendar change does not rewrite them. A watching clock past its due
    date shows ``overdue`` like ours; the screen says it in the other side's words (F14).
    A clock of an immediate duty is due at once from its event: it counts no days (so it is
    never ``overdue`` by days left) and its urgency is ``immediate`` until it ends.
    """
    if clock.due_date is None:
        return ClockFacts(None, None, None, None, None, None, None)
    counting = clock.status != "received" and not immediate
    days_left = (clock.due_date - on).days if counting else None
    shown: Urgency | None = None if days_left is None else urgency(days_left)
    if immediate and clock.status in ("running", "proposed"):
        shown = "immediate"
    return ClockFacts(
        days_left=days_left,
        urgency=shown,
        due_dual_en=format_dual(clock.due_date, "en"),
        due_dual_ar=format_dual(clock.due_date, "ar"),
        explanation_en=clock.explanation_en,
        explanation_ar=clock.explanation_ar,
        falls_on_non_working_day=clock.falls_on_non_working_day,
    )


async def deadline_clocks(
    session: AsyncSession,
    on: date,
    side: OwedBy | None = None,
    contract_ids: Collection[uuid.UUID] | None = None,
) -> list[tuple[Clock, NoticeDuty]]:
    """The tenant's clocks for the Deadlines list, with their duties: running and proposed ones
    soonest due first, then the other side's notices received in the last
    ``RECEIVED_LISTED_DAYS`` days up to ``on``, newest first (ruling F13). ``side`` keeps one
    side's (whose comes from the duty, ruling F29). ``contract_ids`` keeps one project's
    contracts, and then every notice of theirs received is listed, however long ago, as the
    Overview counts them (ruling T8-R1)."""
    sides = [] if side is None else [NoticeDuty.owed_by == side]
    if contract_ids is not None:
        sides.append(Clock.contract_id.in_(list(contract_ids)))
    window = (
        []
        if contract_ids is not None
        else [Clock.received_on >= on - timedelta(days=RECEIVED_LISTED_DAYS)]
    )
    open_rows = await session.execute(
        select(Clock, NoticeDuty)
        .join(NoticeDuty, NoticeDuty.id == Clock.duty_id)
        .where(Clock.status.in_(("running", "proposed")), *sides)
        .order_by(Clock.due_date, Clock.created_at, Clock.id)
    )
    received_rows = await session.execute(
        select(Clock, NoticeDuty)
        .join(NoticeDuty, NoticeDuty.id == Clock.duty_id)
        .where(
            Clock.status == "received",
            NoticeDuty.owed_by == "other_side",
            *window,
            *sides,
        )
        .order_by(Clock.received_on.desc(), Clock.created_at.desc(), Clock.id)
    )
    return [(clock, duty) for clock, duty in [*open_rows, *received_rows]]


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
