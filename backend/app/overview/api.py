"""The Overview API: the portfolio table and one project's dashboard (spec section 7.2).

Read-only, and computed from the tables and functions the other screens already use, so every
figure is the one the screen behind it shows:

- the finish trend from the schedule updates (``list_updates``, as the Schedule screen's trend);
- earned value as ``earned_value`` returns it (the Cost screen's tile);
- the cost totals row, currency, left-out counts and snapshot dates (``project_totals``,
  ``left_out_counts``, ``snapshot_dates``);
- our deadlines and the other side's running periods from the Deadlines list
  (``deadline_clocks``, ``facts``), kept to the project's contracts; the other side's notices
  received, every one of them (not only the list's last 28 days, ruling T7-R1), with
  ``late_by_days``;
- incoming mail awaiting our reply by the Mail screen's ``HAS_REPLY``;
- change records counted by their status as the export wrote it, and approved ones by a
  normalised status (ruling T7-R2);
- the last finished import per source, and the links proposed and confirmed.

Every reader role may read it (spec 6.3, which supersedes ruling F37 for these two reads): the
route needs ``admin`` or one of ``CAN_READ``. A user who is only a ``viewer`` does not see cost:
the cost block and the table row's CPI are ``{"unavailable": "not_permitted"}``, and the earned
value comes back without its money figures (budget, planned and earned value, actual cost, CPI).

The licence gate is "pmo or notices or escrow" (ruling F22, escrow by ruling R26), which
``module_guard`` cannot express: the handler loads the entitlements, answers 403
``module_not_licensed`` when none of them is readable, and otherwise marks each block of a module
that is not as ``{"unavailable": "not_licensed"}`` (escrow alone shows the portfolio's escrow
column; every PMO and notices block is not licensed). Readable means what a GET through
``module_guard`` allows.
"""

import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Final, Literal, cast

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import record_event
from app.auth import CurrentUser
from app.db import tenant_session
from app.escrow.draws import draw_summaries
from app.escrow.models import EscrowAccount
from app.escrow.warnings import step1_warnings
from app.licensing import state
from app.licensing.catalogue import READABLE_WHEN_DROPPED, ModuleKey
from app.licensing.enforce import LicenceDenied
from app.notices import clocks
from app.notices.models import Clock, NoticeDuty
from app.pmo import cost
from app.pmo.change_status import CurrencyAmount, is_approved
from app.pmo.cost_api import CostTotals
from app.pmo.earned_value import EvResult, earned_value, earned_values, without_cost
from app.pmo.mail_api import AWAITING_REPLY
from app.pmo.models import MailItem, PmoLink, PmoProject, SnapshotKind, UnifierRecord
from app.pmo.schedule import UpdateView, list_updates, list_updates_many
from app.pmo.settings import ensure_project
from app.projects.models import Contract, Project
from app.roles import CAN_READ, require_roles, sees_cost
from app.tenants.settings import get_work_settings

router = APIRouter(tags=["overview"])

READERS: Final = require_roles(*CAN_READ)  # admin passes every role check
OVERVIEW_MODULES: Final[tuple[ModuleKey, ...]] = ("pmo", "notices_claims", "offplan_escrow")
DEADLINE_DAYS: Final = {"d7": 7, "d14": 14, "d30": 30}


class Unavailable(BaseModel):
    """A block that is left out: its module is not licensed, or the user may not see it."""

    unavailable: Literal["not_licensed", "not_permitted"] = "not_licensed"


NOT_LICENSED: Final = Unavailable()
NOT_PERMITTED: Final = Unavailable(unavailable="not_permitted")


class Waiting(BaseModel):
    deadlines: int  # our running deadlines: overdue plus due within 30 days
    deadlines_week: int  # our running deadlines due within 7 days (today included, overdue not)
    mail: int  # incoming mail awaiting our reply
    change_records: int  # change records whose status is not approved
    next_due: date | None  # the earliest due date among our running deadlines and reply-by dates


OpenDrawStatus = Literal["draft", "submitted", "approved"]


class EscrowWorstWarning(BaseModel):
    code: str
    severity: Literal["info", "warn", "alert"]


class EscrowRow(BaseModel):
    """The escrow column of an employer project that has an account: the status of its open draw
    (draft, submitted or approved; none when no draw is open) and its worst warning."""

    next_draw_status: OpenDrawStatus | None
    worst_warning: EscrowWorstWarning | None


class PortfolioRow(BaseModel):
    project_id: uuid.UUID
    name: str
    code: str | None
    contract_role: str
    spi: Decimal | None | Unavailable
    cpi: Decimal | None | Unavailable
    days_late: int | None | Unavailable  # latest finish minus baseline finish, whole days
    has_schedule: bool | Unavailable  # at least one schedule update was imported
    theirs_received: int | Unavailable  # the other side's notices received
    waiting: Waiting  # a part whose module is not licensed counts 0
    escrow: EscrowRow | None = None  # an employer project with an escrow account, escrow licensed


class LateProjects(BaseModel):
    project_ids: list[uuid.UUID]  # the projects whose portfolio row has ``days_late`` above 0


class TrendPoint(BaseModel):
    data_date: datetime
    finish: datetime | None


class CostBlock(BaseModel):
    """The Cost screen's totals row; the role's labels are the screen's to choose."""

    currency: str | None
    totals: CostTotals
    left_out: dict[str, int]
    as_of: dict[SnapshotKind, date | None]  # the date of the current snapshot of each kind


class DeadlineCounts(BaseModel):
    """Our running deadlines: overdue, and due within 7, 14 and 30 days (each includes the
    shorter ones; a deadline due today is due within 7 days)."""

    overdue: int = 0
    d7: int = 0
    d14: int = 0
    d30: int = 0


class WatchingCounts(BaseModel):
    """The other side's periods running, their notices received (all of them, however long
    ago), and of those how many came after their period ended."""

    running: int = 0
    received: int = 0
    late: int = 0


class CorrespondenceCounts(BaseModel):
    """Incoming mail with a reply-by date that nothing in its thread answers yet, and of those
    how many are past that date."""

    awaiting_reply: int
    overdue: int


class StatusCount(BaseModel):
    status: str | None  # as the export wrote it (the Change records screen's status filter)
    count: int


class ChangeRecordCounts(BaseModel):
    """The records per status as exported, most first; how many are approved (by
    ``is_approved``), and their approved amount per currency where records carry one."""

    by_status: list[StatusCount]
    approved: int
    value: list[CurrencyAmount]


class SourceHealth(BaseModel):
    """The last finished import of one source and the rows it skipped."""

    source: str
    last_import_at: datetime | None
    skipped: int | None


class LinkCounts(BaseModel):
    proposed: int
    confirmed: int


class ProjectOverview(BaseModel):
    project_id: uuid.UUID
    name: str
    contract_role: str
    as_of: date  # the company's day the deadlines and the reply-by dates are counted on
    finish_trend: list[TrendPoint] | Unavailable
    baseline_finish: datetime | None | Unavailable
    earned_value: EvResult | Unavailable
    cost: CostBlock | Unavailable
    deadlines: DeadlineCounts | Unavailable
    watching: WatchingCounts | Unavailable
    correspondence: CorrespondenceCounts | Unavailable
    change_records: ChangeRecordCounts | Unavailable
    data_health: list[SourceHealth] | Unavailable
    links: LinkCounts | Unavailable


# --- the licence gate ----------------------------------------------------------------------


async def readable_modules_of(session: AsyncSession, tenant_id: uuid.UUID) -> frozenset[ModuleKey]:
    """The Overview's modules the company may read (none when it may read none)."""
    ent = await state.load_entitlements(session, tenant_id)
    return frozenset(
        m
        for m in OVERVIEW_MODULES
        if m in ent.licensed or (m in READABLE_WHEN_DROPPED and m in ent.ever_licensed)
    )


async def _readable_modules(user: CurrentUser, request: Request) -> frozenset[ModuleKey]:
    """The Overview's modules the company may read; 403 ``module_not_licensed`` (audited, as
    ``module_guard`` audits) when it may read neither."""
    async with tenant_session(user.tenant_id) as session:
        readable = await readable_modules_of(session, user.tenant_id)
    if readable:
        return readable
    code = "module_not_licensed"
    async with tenant_session(user.tenant_id) as session:  # stays although the request fails
        await record_event(
            session,
            user,
            action="licence.denied",
            target_type="route",
            target_id=request.url.path,
            outcome="refused",
            data={"code": code, "scope": list(OVERVIEW_MODULES)},
        )
    raise LicenceDenied(code)


# --- the blocks ----------------------------------------------------------------------------


@dataclass
class _ClockCounts:
    deadlines: DeadlineCounts = field(default_factory=DeadlineCounts)
    watching: WatchingCounts = field(default_factory=WatchingCounts)
    earliest_due: date | None = None  # the earliest due date among our running deadlines


async def _project_of_contract(session: AsyncSession) -> dict[uuid.UUID, uuid.UUID]:
    return {
        contract_id: project_id
        for contract_id, project_id in await session.execute(
            select(Contract.id, Contract.project_id)
        )
    }


def _is_ours(duty: NoticeDuty) -> bool:
    return (duty.owed_by or "us") == "us"


def _our_running_days_left(clock: Clock, duty: NoticeDuty, on: date) -> int | None:
    """Days left of one of our clocks that is running and has a due date; None for any other
    (an immediate duty counts no days). The one definition of "our running deadline", for the
    counts and for ``_next_due``."""
    if clock.status != "running":
        return None
    return clocks.facts(clock, on, immediate=duty.immediate).days_left


async def _clock_counts(session: AsyncSession, on: date) -> dict[uuid.UUID, _ClockCounts]:
    """Per project, the counts of the clocks the Deadlines list shows on day ``on``."""
    project_of = await _project_of_contract(session)
    found: dict[uuid.UUID, _ClockCounts] = {}
    for clock, duty in await clocks.deadline_clocks(session, on):
        counts = found.setdefault(project_of[clock.contract_id], _ClockCounts())
        if _is_ours(duty):
            days_left = _our_running_days_left(clock, duty, on)
            if days_left is None or clock.due_date is None:  # no due date: no days left either
                continue
            counts.earliest_due = min(clock.due_date, counts.earliest_due or clock.due_date)
            if days_left < 0:
                counts.deadlines.overdue += 1
            for name, days in DEADLINE_DAYS.items():
                if 0 <= days_left <= days:
                    setattr(counts.deadlines, name, getattr(counts.deadlines, name) + 1)
        elif clock.status == "running":
            counts.watching.running += 1
    # Every notice of theirs received, not the Deadlines list's last 28 days (ruling T7-R1).
    received = await session.execute(
        select(Clock)
        .join(NoticeDuty, NoticeDuty.id == Clock.duty_id)
        .where(Clock.status == "received", NoticeDuty.owed_by == "other_side")
    )
    for clock in received.scalars():
        counts = found.setdefault(project_of[clock.contract_id], _ClockCounts())
        counts.watching.received += 1
        late_by = clocks.late_by_days(clock)
        if late_by is not None and late_by > 0:
            counts.watching.late += 1
    return found


async def _next_reply_by(session: AsyncSession) -> dict[uuid.UUID, date]:
    """Per project, the earliest reply-by date of the incoming mail awaiting our reply (the
    rows ``_correspondence`` counts); a project with none is absent."""
    rows = await session.execute(
        select(MailItem.project_id, func.min(MailItem.response_required_by))
        .where(*AWAITING_REPLY)
        .group_by(MailItem.project_id)
    )
    return {project_id: reply_by for project_id, reply_by in rows if reply_by is not None}


async def _link_counts(session: AsyncSession, project_id: uuid.UUID) -> LinkCounts:
    by_status = dict(
        (
            await session.execute(
                select(PmoLink.status, func.count())
                .where(PmoLink.project_id == project_id)
                .group_by(PmoLink.status)
            )
        ).all()
    )
    return LinkCounts(
        proposed=int(by_status.get("proposed", 0)), confirmed=int(by_status.get("confirmed", 0))
    )


async def _cost(session: AsyncSession, project_id: uuid.UUID) -> CostBlock:
    settings = (
        await session.execute(
            select(PmoProject.currency, PmoProject.erp_system).where(
                PmoProject.project_id == project_id
            )
        )
    ).one_or_none()
    currency, erp_system = settings if settings is not None else (None, None)
    return CostBlock(
        currency=currency,
        totals=CostTotals(**await cost.project_totals(session, project_id)),
        left_out=await cost.left_out_counts(session, project_id),
        as_of=await cost.snapshot_dates(session, project_id, erp_system),
    )


async def _correspondence(
    session: AsyncSession, project_id: uuid.UUID, on: date
) -> CorrespondenceCounts:
    waiting, overdue = (
        await session.execute(
            select(func.count(), func.count().filter(MailItem.response_required_by < on)).where(
                MailItem.project_id == project_id, *AWAITING_REPLY
            )
        )
    ).one()
    return CorrespondenceCounts(awaiting_reply=int(waiting), overdue=int(overdue))


async def _correspondence_all(
    session: AsyncSession, on: date
) -> dict[uuid.UUID, CorrespondenceCounts]:
    """``_correspondence`` of every project that has mail awaiting a reply, in one query."""
    rows = await session.execute(
        select(
            MailItem.project_id,
            func.count(),
            func.count().filter(MailItem.response_required_by < on),
        )
        .where(*AWAITING_REPLY)
        .group_by(MailItem.project_id)
    )
    return {
        project_id: CorrespondenceCounts(awaiting_reply=int(waiting), overdue=int(overdue))
        for project_id, waiting, overdue in rows
    }


def _fold_change_records(
    rows: Iterable[tuple[str | None, Decimal | None, str | None]],
) -> ChangeRecordCounts:
    by_status: dict[str | None, int] = {}
    approved = 0
    value: dict[str | None, Decimal] = {}
    for status_raw, approved_amount, currency in rows:
        by_status[status_raw] = by_status.get(status_raw, 0) + 1
        if is_approved(status_raw):
            approved += 1
            if approved_amount is not None:
                value[currency] = value.get(currency, Decimal(0)) + approved_amount
    return ChangeRecordCounts(
        by_status=[
            StatusCount(status=status, count=count)
            for status, count in sorted(by_status.items(), key=lambda i: (-i[1], i[0] or ""))
        ],
        approved=approved,
        value=[
            CurrencyAmount(currency=c, amount=a)
            for c, a in sorted(value.items(), key=lambda item: item[0] or "")
        ],
    )


async def _change_records(session: AsyncSession, project_id: uuid.UUID) -> ChangeRecordCounts:
    rows = await session.execute(
        select(
            UnifierRecord.status_raw, UnifierRecord.approved_amount, UnifierRecord.currency
        ).where(UnifierRecord.project_id == project_id)
    )
    return _fold_change_records((r[0], r[1], r[2]) for r in rows)


async def _change_records_all(session: AsyncSession) -> dict[uuid.UUID, ChangeRecordCounts]:
    """``_change_records`` of every project that has records, in one query."""
    rows = await session.execute(
        select(
            UnifierRecord.project_id,
            UnifierRecord.status_raw,
            UnifierRecord.approved_amount,
            UnifierRecord.currency,
        )
    )
    grouped: dict[uuid.UUID, list[tuple[str | None, Decimal | None, str | None]]] = {}
    for project_id, status_raw, approved_amount, currency in rows:
        grouped.setdefault(project_id, []).append((status_raw, approved_amount, currency))
    return {project_id: _fold_change_records(rs) for project_id, rs in grouped.items()}


async def _data_health(session: AsyncSession, project_id: uuid.UUID) -> list[SourceHealth]:
    found = await session.execute(
        text(
            "select distinct on (source_kind) source_kind, finished_at, "
            "(report -> 'counts' ->> 'skipped')::int as skipped from pmo_imports "
            "where project_id = :p and status = 'done' "
            "order by source_kind, created_at desc, id"
        ),
        {"p": project_id},
    )
    return [
        SourceHealth(source=r.source_kind, last_import_at=r.finished_at, skipped=r.skipped)
        for r in found
    ]


_SEVERITY_RANK: Final = {"info": 0, "warn": 1, "alert": 2}
_OPEN_DRAW: Final = ("draft", "submitted", "approved")


async def _escrow_rows(session: AsyncSession) -> dict[uuid.UUID, EscrowRow]:
    """Per employer project that has an escrow account, its open draw and worst warning; only
    those projects are read, with the escrow screen's own warnings and draw list."""
    accounts = (
        (
            await session.execute(
                select(EscrowAccount)
                .join(Project, Project.id == EscrowAccount.project_id)
                .where(Project.contract_role == "employer")
            )
        )
        .scalars()
        .all()
    )
    found: dict[uuid.UUID, EscrowRow] = {}
    for account in accounts:
        open_draws = sorted(
            (d for d in await draw_summaries(session, account.id) if d.status in _OPEN_DRAW),
            key=lambda d: d.created_at,
        )
        warnings = await step1_warnings(session, account)
        worst = max(warnings, key=lambda w: _SEVERITY_RANK[w.severity], default=None)
        found[account.project_id] = EscrowRow(
            next_draw_status=cast(OpenDrawStatus, open_draws[-1].status) if open_draws else None,
            worst_warning=None
            if worst is None
            else EscrowWorstWarning(code=worst.kind, severity=worst.severity),
        )
    return found


def _baseline_finish(updates: list[UpdateView]) -> datetime | None:
    return next((u.finish_date for u in updates if u.is_baseline), None)


async def _today(session: AsyncSession, tenant_id: uuid.UUID) -> date:
    tz, _ = await get_work_settings(session, tenant_id)
    return clocks.today(tz)


# --- the routes ----------------------------------------------------------------------------


def _row_order(row: PortfolioRow) -> tuple[bool, date, bool, Decimal, str]:
    """Next due first (none last), then the lowest SPI (none or unavailable last), then name."""
    spi = row.spi if isinstance(row.spi, Decimal) else None
    return (
        row.waiting.next_due is None,
        row.waiting.next_due or date.min,
        spi is None,
        spi or Decimal(0),
        row.name,
    )


async def portfolio_rows(
    session: AsyncSession, user: CurrentUser, readable: frozenset[ModuleKey]
) -> list[PortfolioRow]:
    """One row per project of the company, the one needing attention first. Each figure is the
    project overview's own."""
    pmo, notices = "pmo" in readable, "notices_claims" in readable
    escrow = "offplan_escrow" in readable
    cost_visible = sees_cost(user)
    projects = (await session.execute(select(Project))).scalars().all()
    on = await _today(session, user.tenant_id)
    clock_counts = await _clock_counts(session, on) if notices else {}
    escrow_of = await _escrow_rows(session) if escrow else {}
    reply_by = await _next_reply_by(session) if pmo else {}
    if pmo:  # what each project needs is read once for all of them, not once per project
        ids = [p.id for p in projects]
        updates_of = await list_updates_many(session, ids)
        evs = await earned_values(session, ids)
        mail_of = await _correspondence_all(session, on)
        records_of = await _change_records_all(session)
    rows = []
    for project in projects:
        counts = clock_counts.get(project.id, _ClockCounts())
        dues = [d for d in (counts.earliest_due, reply_by.get(project.id)) if d is not None]
        row = PortfolioRow(
            project_id=project.id,
            name=project.name,
            code=project.code,
            contract_role=project.contract_role,
            spi=NOT_LICENSED,
            cpi=NOT_LICENSED,
            days_late=NOT_LICENSED,
            has_schedule=NOT_LICENSED,
            theirs_received=counts.watching.received if notices else NOT_LICENSED,
            waiting=Waiting(
                deadlines=counts.deadlines.overdue + counts.deadlines.d30,
                deadlines_week=counts.deadlines.d7,
                mail=0,
                change_records=0,
                next_due=min(dues) if dues else None,
            ),
            escrow=escrow_of.get(project.id),
        )
        if pmo:
            updates, ev = updates_of[project.id], evs[project.id]
            row.spi = ev.spi
            row.cpi = ev.cpi if cost_visible else NOT_PERMITTED
            row.has_schedule = bool(updates)
            row.days_late = updates_days_late(updates)
            mail = mail_of.get(project.id)
            row.waiting.mail = mail.awaiting_reply if mail else 0
            records = records_of.get(project.id)
            row.waiting.change_records = (
                sum(s.count for s in records.by_status) - records.approved if records else 0
            )
        rows.append(row)
    return sorted(rows, key=_row_order)


@router.get("/overview/portfolio/table")
async def get_portfolio_table(
    request: Request, user: Annotated[CurrentUser, Depends(READERS)]
) -> list[PortfolioRow]:
    """One row per project of the company, the one needing attention first. Each figure is the
    project overview's own."""
    readable = await _readable_modules(user, request)
    async with tenant_session(user.tenant_id) as session:
        return await portfolio_rows(session, user, readable)


def days_late(finish: datetime | None, baseline: datetime | None) -> int | None:
    """``finish`` minus ``baseline`` in whole days (negative when early); none without both."""
    if finish is None or baseline is None:
        return None
    return (finish - baseline).days


def updates_days_late(updates: list[UpdateView]) -> int | None:
    """Latest finish minus baseline finish in whole days; none without a baseline, a finish or
    a second update."""
    latest = updates[-1] if updates else None
    if latest and len(updates) > 1:
        return days_late(latest.finish_date, _baseline_finish(updates))
    return None


@router.get("/overview/projects/late")
async def get_late_projects(
    request: Request, user: Annotated[CurrentUser, Depends(READERS)]
) -> LateProjects | Unavailable:
    """The projects that are late, by the portfolio table's own rule (``days_late`` above 0)."""
    if "pmo" not in await _readable_modules(user, request):
        return NOT_LICENSED
    async with tenant_session(user.tenant_id) as session:
        ids = list((await session.execute(select(Project.id).order_by(Project.name))).scalars())
        updates_of = await list_updates_many(session, ids)
    return LateProjects(
        project_ids=[i for i in ids if (updates_days_late(updates_of[i]) or 0) > 0],
    )


async def project_overview(
    session: AsyncSession,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    readable: frozenset[ModuleKey],
    cost_visible: bool,
) -> ProjectOverview:
    """The project's dashboard for the modules in ``readable``. The caller has run
    ``ensure_project``; money is left out unless ``cost_visible``."""
    pmo, notices = "pmo" in readable, "notices_claims" in readable
    project = (await session.execute(select(Project).where(Project.id == project_id))).scalar_one()
    on = await _today(session, tenant_id)
    overview = ProjectOverview(
        project_id=project.id,
        name=project.name,
        contract_role=project.contract_role,
        as_of=on,
        finish_trend=NOT_LICENSED,
        baseline_finish=NOT_LICENSED,
        earned_value=NOT_LICENSED,
        cost=NOT_LICENSED,
        deadlines=NOT_LICENSED,
        watching=NOT_LICENSED,
        correspondence=NOT_LICENSED,
        change_records=NOT_LICENSED,
        data_health=NOT_LICENSED,
        links=NOT_LICENSED,
    )
    if notices:
        counts = (await _clock_counts(session, on)).get(project_id, _ClockCounts())
        overview.deadlines, overview.watching = counts.deadlines, counts.watching
    if pmo:
        updates = await list_updates(session, project_id)
        overview.finish_trend = [
            TrendPoint(data_date=u.data_date, finish=u.finish_date) for u in updates
        ]
        overview.baseline_finish = _baseline_finish(updates)
        ev = await earned_value(session, project_id)
        overview.earned_value = ev if cost_visible else without_cost(ev)
        overview.cost = await _cost(session, project_id) if cost_visible else NOT_PERMITTED
        overview.correspondence = await _correspondence(session, project_id, on)
        overview.change_records = await _change_records(session, project_id)
        overview.data_health = await _data_health(session, project_id)
        overview.links = await _link_counts(session, project_id)
    return overview


@router.get("/projects/{project_id}/overview")
async def get_project_overview(
    project_id: uuid.UUID, request: Request, user: Annotated[CurrentUser, Depends(READERS)]
) -> ProjectOverview:
    """The project's dashboard: each block as the screen behind it shows it."""
    readable = await _readable_modules(user, request)
    async with tenant_session(user.tenant_id) as session:
        await ensure_project(session, project_id)  # another company's project is a plain 404
        return await project_overview(
            session, user.tenant_id, project_id, readable, sees_cost(user)
        )


__all__ = ["router"]
