"""Claims: the other side's notice on a developer project, kept as a record to review.

A claim is opened when a person confirms an ``other_side_notice`` event on an employer or
employer_agent project (Plan 10, spec 5.1). It is a thin record over the notices clocks: it
points at the clock that received the notice, and takes its title, claimed days and activity
codes from the event. One claim per event; opening it again returns the same claim.

Reading a claim (Plan 10 Task 2) states its timing (when their notice came, when we became
aware, the limit of their period and how many days after it their notice came), our follow-on
clocks, the duty's citations and, for each activity it names, the schedule float before we
became aware and in the newest update. These are evidence only: the product never says a claim
is valid, rejected or time-barred; a person decides.
"""

import uuid
from collections.abc import Collection
from datetime import date, datetime
from typing import Annotated, Any, Literal, cast, get_args

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import Select, func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import record_event
from app.auth import CurrentUser
from app.notices import clocks
from app.notices.models import Claim, Clock, NoticeDuty, PossibleEvent, ReminderStep
from app.notices.router import CitationView, DeadlineView, _deadline_data
from app.pmo.schedule import (
    ACTIVITY_CALENDAR_JOIN,
    DEFAULT_HOURS_PER_DAY,
    TOTAL_FLOAT_DAYS_SQL,
    UpdateView,
    list_updates,
)
from app.projects.models import Contract, ContractRole, Project

ClaimStatus = Literal["open", "under_review", "responded", "closed"]
CLAIM_STATUSES: tuple[ClaimStatus, ...] = get_args(ClaimStatus)
FINISHED_STATUS = "complete"  # a schedule activity's status once it has finished
DEVELOPER_ROLES: frozenset[ContractRole] = frozenset({"employer", "employer_agent"})


async def _project_and_role(
    session: AsyncSession, contract_id: uuid.UUID
) -> tuple[uuid.UUID, ContractRole]:
    row = (
        await session.execute(
            select(Project.id, Project.contract_role)
            .join(Contract, Contract.project_id == Project.id)
            .where(Contract.id == contract_id)
        )
    ).one_or_none()
    if row is None:
        raise LookupError(f"contract {contract_id} not found")
    return row[0], cast(ContractRole, row[1])


async def _claim_of(session: AsyncSession, event_id: uuid.UUID) -> Claim | None:
    return (
        await session.execute(select(Claim).where(Claim.notice_event_id == event_id))
    ).scalar_one_or_none()


async def ensure_claim(
    session: AsyncSession, user: CurrentUser, event: PossibleEvent, clock: Clock
) -> Claim | None:
    """The claim of ``event``, opened now when there is none; ``clock`` received the notice.

    None unless ``event`` is the other side's notice on an employer or employer_agent project.
    Opening is audited (``claim.opened``) once; a second call returns the same claim.
    """
    if event.kind != "other_side_notice":
        return None
    project_id, role = await _project_and_role(session, event.contract_id)
    if role not in DEVELOPER_ROLES:
        return None
    existing = await _claim_of(session, event.id)
    if existing is not None:
        return existing
    claim_id = uuid.uuid4()
    activity_codes = list(event.activity_codes or [])
    inserted = (
        await session.execute(
            insert(Claim)
            .values(
                id=claim_id,
                tenant_id=user.tenant_id,
                project_id=project_id,
                contract_id=event.contract_id,
                notice_event_id=event.id,
                received_clock_id=clock.id,
                title=event.what,
                claimed_days=event.claimed_days,
                activity_codes=activity_codes,
                created_by=user.user_id,
            )
            .on_conflict_do_nothing(index_elements=[Claim.notice_event_id])
            .returning(Claim.id)
        )
    ).scalar_one_or_none()
    claim = await _claim_of(session, event.id)
    if claim is None:  # pragma: no cover - the row was just inserted or already there
        raise LookupError(f"claim of event {event.id} not found")
    if inserted is not None:
        await record_event(
            session,
            user,
            "claim.opened",
            "claim",
            str(claim.id),
            data={
                "project_id": str(project_id),
                "contract_id": str(event.contract_id),
                "event_id": str(event.id),
                "clock_id": str(clock.id),
                "claimed_days": event.claimed_days,
                "activity_codes": activity_codes,
            },
        )
    return claim


# --- Reading ------------------------------------------------------------------------------


class ClaimSummary(BaseModel):
    """A claim's row in the project's list: its timing and our next deadline on it.

    ``received_on`` is when their notice came; ``aware_on`` the start of their period (else the
    notice event's date); ``limit_date`` the end of their period; ``late_by_days`` how many
    calendar days after it their notice came (negative: before; None: not known). ``next_due``
    is the earliest due date of our running or proposed follow-on clocks, ``next_due_days`` the
    days left.
    """

    id: uuid.UUID
    title: str
    status: ClaimStatus
    claimed_days: int | None
    received_on: date | None
    aware_on: date | None
    limit_date: date | None
    late_by_days: int | None
    next_due: date | None
    next_due_days: int | None


class UpdateFigure(BaseModel):
    """One activity as one schedule update has it; ``found`` False: the update lacks it."""

    update_number: int
    data_date: datetime
    found: bool
    total_float_days: float | None
    is_critical: bool | None
    driving_path: bool | None
    finished: bool | None


class ActivityEvidence(BaseModel):
    """An activity the claim names: the latest update on or before ``aware_on`` (``before``)
    and the newest update (``latest``); each None when there is no such update."""

    code: str
    name: str | None
    before: UpdateFigure | None
    latest: UpdateFigure | None


class ClaimReview(ClaimSummary):
    """A claim to review: its summary, our follow-on clocks, the duty's citations and the
    schedule evidence of the activities it names."""

    contract_id: uuid.UUID
    received_clock_id: uuid.UUID
    activity_codes: list[str]
    clocks: list[DeadlineView]
    citations: list[CitationView]
    # Our running follow-on clock to draft the reply on (the soonest due), or None.
    draft_clock_id: uuid.UUID | None
    evidence: list[ActivityEvidence]


async def _follow_ons(
    session: AsyncSession, parent_ids: Collection[uuid.UUID]
) -> list[tuple[Clock, NoticeDuty]]:
    """Our follow-on clocks of ``parent_ids`` (any status), soonest due first."""
    if not parent_ids:
        return []
    rows = await session.execute(
        select(Clock, NoticeDuty)
        .join(NoticeDuty, NoticeDuty.id == Clock.duty_id)
        .where(
            Clock.parent_clock_id.in_(list(parent_ids)),
            func.coalesce(NoticeDuty.owed_by, "us") == "us",
        )
        .order_by(Clock.due_date.asc().nulls_last(), Clock.created_at, Clock.id)
    )
    return [(clock, duty) for clock, duty in rows]


def _soonest(follow_ons: list[tuple[Clock, NoticeDuty]], statuses: tuple[str, ...]) -> Clock | None:
    """Our follow-on clock in ``statuses`` due soonest (the list is soonest due first)."""
    return next((c for c, _ in follow_ons if c.status in statuses and c.due_date is not None), None)


def _next_running(follow_ons: list[tuple[Clock, NoticeDuty]]) -> Clock | None:
    """Our running follow-on clock due soonest: the one a reply draft is written on (a draft
    can only be requested for a running or sent clock)."""
    return _soonest(follow_ons, ("running",))


def _next_due_clock(follow_ons: list[tuple[Clock, NoticeDuty]]) -> Clock | None:
    """Our running or proposed follow-on clock due soonest. A proposed one already carries the
    contract's deadline, so the claim's next due date counts it (Ruling R4)."""
    return _soonest(follow_ons, ("running", "proposed"))


def _summary_data(
    claim: Claim,
    received: Clock,
    event_date: date | None,
    follow_ons: list[tuple[Clock, NoticeDuty]],
    on: date,
) -> dict[str, Any]:
    soonest = _next_due_clock(follow_ons)
    next_due = None if soonest is None else soonest.due_date
    return {
        "id": claim.id,
        "title": claim.title,
        "status": claim.status,
        "claimed_days": claim.claimed_days,
        "received_on": received.received_on,
        "aware_on": received.start_date if received.start_date is not None else event_date,
        "limit_date": received.due_date,
        "late_by_days": clocks.late_by_days(received),
        "next_due": next_due,
        "next_due_days": None if next_due is None else (next_due - on).days,
    }


def _claim_rows() -> Select[Claim, Clock, date | None]:
    """Claims with the clock that received their notice and the notice event's date."""
    return (
        select(Claim, Clock, PossibleEvent.event_date)
        .join(Clock, Clock.id == Claim.received_clock_id)
        .join(PossibleEvent, PossibleEvent.id == Claim.notice_event_id)
    )


async def list_claims(session: AsyncSession, project_id: uuid.UUID) -> list[ClaimSummary]:
    """The project's claims, newest first. LookupError when the project is not visible.

    Claims stay listed whatever the project's role is now: a project switched to contractor
    keeps the claims it had (it opens no new ones)."""
    tenant_id = (
        await session.execute(select(Project.tenant_id).where(Project.id == project_id))
    ).scalar_one_or_none()
    if tenant_id is None:
        raise LookupError(f"project {project_id} not found")
    rows = list(
        await session.execute(
            _claim_rows()
            .where(Claim.project_id == project_id)
            .order_by(Claim.created_at.desc(), Claim.id.desc())
        )
    )
    follow_ons = await _follow_ons(session, {clock.id for _, clock, _ in rows})
    on = await clocks.company_today(session, tenant_id)
    return [
        ClaimSummary.model_validate(
            _summary_data(
                claim,
                clock,
                event_date,
                [(c, d) for c, d in follow_ons if c.parent_clock_id == clock.id],
                on,
            )
        )
        for claim, clock, event_date in rows
    ]


def _figure(update: UpdateView, row: Any) -> UpdateFigure:
    if row is None:
        return UpdateFigure(
            update_number=update.number,
            data_date=update.data_date,
            found=False,
            total_float_days=None,
            is_critical=None,
            driving_path=None,
            finished=None,
        )
    float_days = row.total_float_days
    return UpdateFigure(
        update_number=update.number,
        data_date=update.data_date,
        found=True,
        total_float_days=None if float_days is None else float(float_days),
        is_critical=row.is_critical,
        driving_path=row.driving_path,
        finished=row.status == FINISHED_STATUS,
    )


async def activity_evidence(
    session: AsyncSession, project_id: uuid.UUID, codes: list[str], aware_on: date | None
) -> list[ActivityEvidence]:
    """Each of ``codes`` in two of the project's schedule updates: ``before``, the latest one
    whose data date is on or before ``aware_on`` (None when ``aware_on`` is None or there is
    none), and ``latest``, the newest one (None when the project has no update). An update
    without the activity gives ``found`` False. Float is in days of the activity's calendar."""
    updates = await list_updates(session, project_id)
    latest = updates[-1] if updates else None
    before = None
    if aware_on is not None:
        before = next((u for u in reversed(updates) if u.data_date.date() <= aware_on), None)
    picked = [u.id for u in (before, latest) if u is not None]
    rows: dict[tuple[uuid.UUID, str], Any] = {}
    if picked and codes:
        found = await session.execute(
            text(
                "select a.update_id, a.code, a.name, a.status, a.is_critical, a.driving_path, "
                f"{TOTAL_FLOAT_DAYS_SQL} as total_float_days "
                f"from schedule_activities a {ACTIVITY_CALENDAR_JOIN} "
                "where a.update_id = any(:us) and a.code = any(:codes)"
            ),
            {"us": picked, "codes": list(codes), "hpd": DEFAULT_HOURS_PER_DAY},
        )
        rows = {(r.update_id, r.code): r for r in found}
    evidence = []
    for code in codes:
        then = None if before is None else rows.get((before.id, code))
        now = None if latest is None else rows.get((latest.id, code))
        evidence.append(
            ActivityEvidence(
                code=code,
                name=next((r.name for r in (now, then) if r is not None), None),
                before=None if before is None else _figure(before, then),
                latest=None if latest is None else _figure(latest, now),
            )
        )
    return evidence


async def _failed_reminders(
    session: AsyncSession, clock_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, int]:
    if not clock_ids:
        return {}
    rows = await session.execute(
        select(ReminderStep.clock_id, func.count())
        .where(ReminderStep.clock_id.in_(list(clock_ids)), ReminderStep.status == "failed")
        .group_by(ReminderStep.clock_id)
    )
    return {clock_id: count for clock_id, count in rows}


async def claim_review(session: AsyncSession, claim_id: uuid.UUID) -> ClaimReview:
    """The claim to review. LookupError when it is not visible (another tenant's, or none)."""
    row = (await session.execute(_claim_rows().where(Claim.id == claim_id))).one_or_none()
    if row is None:
        raise LookupError(f"claim {claim_id} not found")
    claim, received, event_date = row
    follow_ons = await _follow_ons(session, [received.id])
    on = await clocks.company_today(session, claim.tenant_id)
    summary = _summary_data(claim, received, event_date, follow_ons, on)
    duty = await session.get(NoticeDuty, received.duty_id)
    failed = await _failed_reminders(session, [c.id for c, _ in follow_ons])
    soonest = _next_running(follow_ons)
    activity_codes = list(claim.activity_codes or [])
    return ClaimReview.model_validate(
        {
            **summary,
            "contract_id": claim.contract_id,
            "received_clock_id": claim.received_clock_id,
            "activity_codes": activity_codes,
            "clocks": [
                DeadlineView.model_validate(_deadline_data(c, d, on, failed.get(c.id, 0)))
                for c, d in follow_ons
            ],
            "citations": [] if duty is None else list(duty.citations or []),
            "draft_clock_id": None if soonest is None else soonest.id,
            "evidence": await activity_evidence(
                session, claim.project_id, activity_codes, summary["aware_on"]
            ),
        }
    )


# --- Changing -----------------------------------------------------------------------------


class ClaimChanges(BaseModel):
    """The fields of a claim a person may change; only the ones set are applied."""

    model_config = ConfigDict(extra="forbid")

    claimed_days: int | None = Field(default=None, ge=0)
    activity_codes: list[Annotated[str, Field(min_length=1, max_length=100)]] | None = Field(
        default=None, max_length=200
    )
    status: ClaimStatus | None = None

    @field_validator("activity_codes")
    @classmethod
    def _codes(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        codes = [code.strip() for code in value]
        if any(not code for code in codes):
            raise ValueError("An activity code cannot be blank.")
        return list(dict.fromkeys(codes))  # in order, each once

    @model_validator(mode="after")
    def _not_null(self) -> "ClaimChanges":
        for field in ("activity_codes", "status"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null.")
        return self


async def update_claim(
    session: AsyncSession, user: CurrentUser, claim_id: uuid.UUID, changes: ClaimChanges
) -> ClaimReview:
    """Apply the fields set in ``changes`` (``claimed_days`` may be set to None to clear it;
    ``activity_codes`` and ``status`` may not). When anything changed, ``updated_at`` is set
    and the change audited (``claim.updated``) with each field's old and new value. Raises
    LookupError when the claim is not visible."""
    claim = (
        await session.execute(select(Claim).where(Claim.id == claim_id).with_for_update())
    ).scalar_one_or_none()
    if claim is None:
        raise LookupError(f"claim {claim_id} not found")
    changed: dict[str, dict[str, Any]] = {}
    for field in sorted(changes.model_fields_set):
        value = getattr(changes, field)
        old = getattr(claim, field)
        if field == "activity_codes":
            old = list(old or [])
        if old != value:
            setattr(claim, field, value)
            changed[field] = {"from": old, "to": value}
    if changed:
        claim.updated_at = func.now()
        await session.flush()
        await record_event(
            session,
            user,
            "claim.updated",
            "claim",
            str(claim.id),
            data={"project_id": str(claim.project_id), **changed},
        )
        # The row's updated_at is a SQL expression until it is read back.
        await session.refresh(claim)
    return await claim_review(session, claim_id)
