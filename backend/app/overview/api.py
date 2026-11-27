"""The Overview API: the admin's portfolio strip and one project's dashboard (spec section 7.2).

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
the cost block and the card's CPI are ``{"unavailable": "not_permitted"}``, and the earned value
comes back without its money figures (budget, planned and earned value, actual cost, CPI).

The licence gate is "pmo or notices" (ruling F22), which ``module_guard`` cannot express: the
handler loads the entitlements, answers 403 ``module_not_licensed`` when neither module is
readable, and otherwise marks each block of a module that is not as
``{"unavailable": "not_licensed"}``. Readable means what a GET through ``module_guard`` allows.
"""

import re
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Final, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import record_event
from app.auth import CurrentUser
from app.db import tenant_session
from app.licensing import state
from app.licensing.catalogue import READABLE_WHEN_DROPPED, ModuleKey
from app.licensing.enforce import LicenceDenied
from app.notices import clocks
from app.notices.models import Clock, NoticeDuty
from app.pmo import cost
from app.pmo.cost_api import CostTotals
from app.pmo.earned_value import EvResult, earned_value, earned_values
from app.pmo.mail_api import HAS_REPLY
from app.pmo.models import MailItem, PmoLink, PmoProject, SnapshotKind, UnifierRecord
from app.pmo.schedule import UpdateView, list_updates, list_updates_many
from app.pmo.settings import ensure_project
from app.projects.models import Contract, Project
from app.roles import CAN_READ, require_roles
from app.tenants.settings import get_work_settings

router = APIRouter(tags=["overview"])

READERS: Final = require_roles(*CAN_READ)  # admin passes every role check
OVERVIEW_MODULES: Final[tuple[ModuleKey, ...]] = ("pmo", "notices_claims")
# A change record is approved when its normalised status (``normalised_status``) starts with
# "approved" ("Approved with Comments") or is "closed approved" ("Closed - Approved").
APPROVED_PREFIX: Final = "approved"
APPROVED_EXACT: Final = frozenset({"closed approved"})
_NOT_WORD: Final = re.compile(r"[\W_]+")
DEADLINE_DAYS: Final = {"d7": 7, "d14": 14, "d30": 30}


class Unavailable(BaseModel):
    """A block that is left out: its module is not licensed, or the user may not see it."""

    unavailable: Literal["not_licensed", "not_permitted"] = "not_licensed"


NOT_LICENSED: Final = Unavailable()
NOT_PERMITTED: Final = Unavailable(unavailable="not_permitted")


def sees_cost(user: CurrentUser) -> bool:
    """False only for a user whose only company role is ``viewer``."""
    roles = set(user.roles)
    return not (
        "viewer" in roles and roles.isdisjoint({"admin", "contracts_manager", "project_user"})
    )


def _without_cost(ev: EvResult) -> EvResult:
    return replace(
        ev,
        ac=None,
        cpi=None,
        cpi_reason=None,
        bac=None,
        bac_source=None,
        ev=None,
        pv=None,
        lines_left_out={},
    )


class PortfolioCard(BaseModel):
    project_id: uuid.UUID
    name: str
    contract_role: str
    forecast_finish: datetime | None | Unavailable  # the latest update's finish
    finish_moved_days: int | None | Unavailable  # against the update before it
    spi: Decimal | None | Unavailable
    cpi: Decimal | None | Unavailable
    ours_due_14d: int | Unavailable  # our running deadlines due in 0 to 14 days
    theirs_late: int | Unavailable  # their notices received after the period ended
    links_to_review: int | Unavailable  # links proposed and not yet decided


class Waiting(BaseModel):
    deadlines: int  # our running deadlines: overdue plus due within 30 days
    mail: int  # incoming mail awaiting our reply
    change_records: int  # change records whose status is not approved
    next_due: date | None  # the earliest due date among our running deadlines and reply-by dates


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


class CurrencyAmount(BaseModel):
    currency: str | None
    amount: Decimal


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


async def _readable_modules(user: CurrentUser, request: Request) -> frozenset[ModuleKey]:
    """The Overview's modules the company may read; 403 ``module_not_licensed`` (audited, as
    ``module_guard`` audits) when it may read neither."""
    async with tenant_session(user.tenant_id) as session:
        ent = await state.load_entitlements(session, user.tenant_id)
    readable = frozenset(
        m
        for m in OVERVIEW_MODULES
        if m in ent.licensed or (m in READABLE_WHEN_DROPPED and m in ent.ever_licensed)
    )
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


def _our_running_days_left(clock: Clock, on: date) -> int | None:
    """Days left of one of our clocks that is running and has a due date; None for any other.
    The one definition of "our running deadline", for the counts and for ``_next_due``."""
    if clock.status != "running":
        return None
    return clocks.facts(clock, on).days_left


async def _clock_counts(session: AsyncSession, on: date) -> dict[uuid.UUID, _ClockCounts]:
    """Per project, the counts of the clocks the Deadlines list shows on day ``on``."""
    project_of = await _project_of_contract(session)
    found: dict[uuid.UUID, _ClockCounts] = {}
    for clock, duty in await clocks.deadline_clocks(session, on):
        counts = found.setdefault(project_of[clock.contract_id], _ClockCounts())
        if _is_ours(duty):
            days_left = _our_running_days_left(clock, on)
            if days_left is None:
                continue
            assert clock.due_date is not None  # days_left is None without a due date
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


AWAITING_REPLY: Final = (  # incoming mail with a reply-by date that nothing in its thread answers
    MailItem.direction == "incoming",
    MailItem.response_required_by.is_not(None),
    ~HAS_REPLY,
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


def normalised_status(status_raw: str | None) -> str:
    """Lower case, with each run of punctuation and white space made one space, trimmed."""
    return _NOT_WORD.sub(" ", (status_raw or "").lower()).strip()


def is_approved(status_raw: str | None) -> bool:
    status = normalised_status(status_raw)
    return status.startswith(APPROVED_PREFIX) or status in APPROVED_EXACT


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


def _baseline_finish(updates: list[UpdateView]) -> datetime | None:
    return next((u.finish_date for u in updates if u.is_baseline), None)


async def _today(session: AsyncSession, tenant_id: uuid.UUID) -> date:
    tz, _ = await get_work_settings(session, tenant_id)
    return clocks.today(tz)


# --- the routes ----------------------------------------------------------------------------


@router.get("/overview/portfolio")
async def get_portfolio(
    request: Request, user: Annotated[CurrentUser, Depends(READERS)]
) -> list[PortfolioCard]:
    """One card per project of the company, newest project first."""
    readable = await _readable_modules(user, request)
    pmo, notices = "pmo" in readable, "notices_claims" in readable
    cost_visible = sees_cost(user)
    async with tenant_session(user.tenant_id) as session:
        projects = (
            (await session.execute(select(Project).order_by(Project.created_at.desc())))
            .scalars()
            .all()
        )
        clock_counts = await _clock_counts(session, await _today(session, user.tenant_id))
        cards = []
        for project in projects:
            counts = clock_counts.get(project.id, _ClockCounts())
            card = PortfolioCard(
                project_id=project.id,
                name=project.name,
                contract_role=project.contract_role,
                forecast_finish=NOT_LICENSED,
                finish_moved_days=NOT_LICENSED,
                spi=NOT_LICENSED,
                cpi=NOT_LICENSED,
                ours_due_14d=counts.deadlines.d14 if notices else NOT_LICENSED,
                theirs_late=counts.watching.late if notices else NOT_LICENSED,
                links_to_review=NOT_LICENSED,
            )
            if pmo:
                updates = await list_updates(session, project.id)
                ev = await earned_value(session, project.id)
                card.forecast_finish = updates[-1].finish_date if updates else None
                card.finish_moved_days = updates[-1].finish_change_days if updates else None
                card.spi = ev.spi
                card.cpi = ev.cpi if cost_visible else NOT_PERMITTED
                card.links_to_review = (await _link_counts(session, project.id)).proposed
            cards.append(card)
        return cards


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


@router.get("/overview/portfolio/table")
async def get_portfolio_table(
    request: Request, user: Annotated[CurrentUser, Depends(READERS)]
) -> list[PortfolioRow]:
    """One row per project of the company, the one needing attention first. Each figure is the
    project overview's own."""
    readable = await _readable_modules(user, request)
    pmo, notices = "pmo" in readable, "notices_claims" in readable
    cost_visible = sees_cost(user)
    async with tenant_session(user.tenant_id) as session:
        projects = (await session.execute(select(Project))).scalars().all()
        on = await _today(session, user.tenant_id)
        clock_counts = await _clock_counts(session, on) if notices else {}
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
                    mail=0,
                    change_records=0,
                    next_due=min(dues) if dues else None,
                ),
            )
            if pmo:
                updates, ev = updates_of[project.id], evs[project.id]
                baseline, latest = _baseline_finish(updates), updates[-1] if updates else None
                row.spi = ev.spi
                row.cpi = ev.cpi if cost_visible else NOT_PERMITTED
                row.has_schedule = bool(updates)
                row.days_late = (
                    (latest.finish_date - baseline).days
                    if baseline and latest and latest.finish_date and len(updates) > 1
                    else None
                )
                mail = mail_of.get(project.id)
                row.waiting.mail = mail.awaiting_reply if mail else 0
                records = records_of.get(project.id)
                row.waiting.change_records = (
                    sum(s.count for s in records.by_status) - records.approved if records else 0
                )
            rows.append(row)
        return sorted(rows, key=_row_order)


@router.get("/projects/{project_id}/overview")
async def get_project_overview(
    project_id: uuid.UUID, request: Request, user: Annotated[CurrentUser, Depends(READERS)]
) -> ProjectOverview:
    """The project's dashboard: each block as the screen behind it shows it."""
    readable = await _readable_modules(user, request)
    pmo, notices = "pmo" in readable, "notices_claims" in readable
    cost_visible = sees_cost(user)
    async with tenant_session(user.tenant_id) as session:
        await ensure_project(session, project_id)  # another company's project is a plain 404
        project = (
            await session.execute(select(Project).where(Project.id == project_id))
        ).scalar_one()
        on = await _today(session, user.tenant_id)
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
            overview.earned_value = ev if cost_visible else _without_cost(ev)
            overview.cost = await _cost(session, project_id) if cost_visible else NOT_PERMITTED
            overview.correspondence = await _correspondence(session, project_id, on)
            overview.change_records = await _change_records(session, project_id)
            overview.data_health = await _data_health(session, project_id)
            overview.links = await _link_counts(session, project_id)
        return overview


__all__ = ["router"]
