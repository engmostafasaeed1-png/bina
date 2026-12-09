"""P6 schedule updates: the loader, the baseline flag and the queries Plan 05 builds on.

``load_p6`` writes one update (project row, calendars, WBS, activities, relationships,
assignments) in the caller's transaction, so a failure leaves nothing. History is never
overwritten: every table is insert/select only for the runtime role, apart from the columns
migration 0021 names (the counts, the finish date, ``path_code``, the project name and
``is_baseline``).

Dangling relationships are never deleted: they are staged in a temporary table and only those
whose two ends are activities of the update are inserted; the rest are counted as skipped with
the reason ``unknown_activity``.

Update numbers are not stored: ``number`` is the 1-based position by data date, computed when
read, so an update uploaded late takes its place in the history.
"""

import dataclasses
import json
import uuid
from collections.abc import Collection, Iterable, Iterator
from datetime import date, datetime, time
from decimal import Decimal
from itertools import chain
from typing import Any, Final, Literal

from pydantic import BaseModel
from sqlalchemy import Boolean, Column, Integer, MetaData, Numeric, Table, Text, insert, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import record_event
from app.auth import CurrentUser
from app.db import tenant_session
from app.pmo.links import request_proposals
from app.pmo.models import (
    PmoProject,
    ScheduleActivity,
    ScheduleCalendar,
    ScheduleUpdate,
    ScheduleWbs,
)
from app.pmo.runner import (
    IMPORTERS,
    ImportAbandoned,
    ImportContext,
    ImportOutcome,
    ImportRefused,
)
from app.pmo.sources.p6rules import refuse_file
from app.pmo.sources.p6xml import read_p6_xml
from app.pmo.sources.types import (
    P6Activity,
    P6Assignment,
    P6Calendar,
    P6Item,
    P6Project,
    P6Relationship,
    P6Wbs,
)
from app.pmo.sources.xer import XerEncoding, read_xer

BATCH: int = 2000  # rows per insert and items between heartbeats
MAX_BUFFERED: Final = 10_000  # items that may come before the project
DEFAULT_HOURS_PER_DAY: Final = 8
# An activity's total float in days of its own calendar: ``a`` is the activity, ``c`` its
# calendar (joined by ``ACTIVITY_CALENDAR_JOIN``); bind ``:hpd`` to DEFAULT_HOURS_PER_DAY.
TOTAL_FLOAT_DAYS_SQL: Final = "a.total_float_hours / coalesce(nullif(c.hours_per_day, 0), :hpd)"
ACTIVITY_CALENDAR_JOIN: Final = (
    "left join schedule_calendars c on c.update_id = a.update_id "
    "and c.source_id = a.calendar_source_id"
)
XER_ENCODINGS: Final[tuple[XerEncoding, ...]] = ("auto", "utf-8", "cp1252", "cp1256")

_STAGE = Table(
    "schedule_rel_stage",
    MetaData(),
    Column("seq", Integer),
    Column("source_id", Text),
    Column("pred_source_id", Text),
    Column("succ_source_id", Text),
    Column("rel_type", Text),
    Column("lag_hours", Numeric(20, 4)),
    Column("driving", Boolean),
)
_ASG_STAGE = Table(
    "schedule_asg_stage",
    MetaData(),
    Column("seq", Integer),
    Column("activity_source_id", Text),
    Column("resource_code", Text),
    Column("resource_name", Text),
    Column("target_qty", Numeric(20, 4)),
    Column("target_cost", Numeric(20, 4)),
    Column("actual_cost", Numeric(20, 4)),
    Column("remaining_cost", Numeric(20, 4)),
)


# --- reading ---------------------------------------------------------------------------


class UpdateView(BaseModel):
    id: uuid.UUID
    number: int
    data_date: datetime
    finish_date: datetime | None
    finish_change_days: int | None
    is_baseline: bool
    activity_count: int
    critical_count: int
    import_id: uuid.UUID


async def list_updates_many(
    session: AsyncSession, project_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, list[UpdateView]]:
    """The updates of each of the projects by data date, in one query; ``number`` and
    ``finish_change_days`` (against the update before it by data date) are computed per
    project. A project without updates maps to an empty list."""
    found = await session.execute(
        text(
            "select id, project_id, data_date, finish_date, is_baseline, activity_count, "
            "critical_count, import_id, row_number() over w as number, "
            "lag(finish_date) over w as prev_finish "
            "from schedule_updates where project_id = any(:ps) "
            "window w as (partition by project_id order by data_date) "
            "order by project_id, data_date"
        ),
        {"ps": list(project_ids)},
    )
    views: dict[uuid.UUID, list[UpdateView]] = {p: [] for p in project_ids}
    for r in found:
        change = (
            (r.finish_date.date() - r.prev_finish.date()).days
            if r.finish_date is not None and r.prev_finish is not None
            else None
        )
        views[r.project_id].append(
            UpdateView(
                id=r.id,
                number=r.number,
                data_date=r.data_date,
                finish_date=r.finish_date,
                finish_change_days=change,
                is_baseline=r.is_baseline,
                activity_count=r.activity_count,
                critical_count=r.critical_count,
                import_id=r.import_id,
            )
        )
    return views


async def list_updates(session: AsyncSession, project_id: uuid.UUID) -> list[UpdateView]:
    """The project's updates by data date; ``number`` and ``finish_change_days`` (against the
    update before it by data date) are computed here."""
    return (await list_updates_many(session, [project_id]))[project_id]


class _Latest(BaseModel):
    id: uuid.UUID
    data_date: datetime


async def latest_updates_many(
    session: AsyncSession, project_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, _Latest]:
    """The update with the latest data date of each project that has one, in one query."""
    found = await session.execute(
        text(
            "select distinct on (project_id) project_id, id, data_date from schedule_updates "
            "where project_id = any(:ps) order by project_id, data_date desc"
        ),
        {"ps": list(project_ids)},
    )
    return {r.project_id: _Latest(id=r.id, data_date=r.data_date) for r in found}


async def current_baselines_many(
    session: AsyncSession, project_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    """The update flagged as the baseline of each project that has one, in one query."""
    found = await session.execute(
        text(
            "select project_id, id from schedule_updates "
            "where project_id = any(:ps) and is_baseline"
        ),
        {"ps": list(project_ids)},
    )
    return {r.project_id: r.id for r in found}


async def latest_update(session: AsyncSession, project_id: uuid.UUID) -> uuid.UUID | None:
    """The update with the latest data date."""
    latest = (await latest_updates_many(session, [project_id])).get(project_id)
    return None if latest is None else latest.id


async def current_baseline(session: AsyncSession, project_id: uuid.UUID) -> uuid.UUID | None:
    """The update flagged as the baseline, if any."""
    return (await current_baselines_many(session, [project_id])).get(project_id)


# --- activities ------------------------------------------------------------------------


class ActivityView(BaseModel):
    id: uuid.UUID
    source_id: str
    code: str
    name: str
    wbs_source_id: str | None
    wbs_code: str | None
    wbs_path_code: str | None
    activity_type: str | None
    status: str
    total_float_hours: float | None
    total_float_days: float | None
    free_float_hours: float | None
    is_critical: bool
    driving_path: bool | None
    original_duration_hours: float | None
    remaining_duration_hours: float | None
    percent_complete: float | None
    percent_type: str | None
    early_start: datetime | None
    early_finish: datetime | None
    late_start: datetime | None
    late_finish: datetime | None
    actual_start: datetime | None
    actual_finish: datetime | None
    target_start: datetime | None
    target_finish: datetime | None


_COLUMNS = (
    "a.id, a.source_id, a.code, a.name, a.wbs_source_id, w.code as wbs_code, "
    "w.path_code as wbs_path_code, a.activity_type, "
    "a.status, a.total_float_hours, a.free_float_hours, a.is_critical, a.driving_path, "
    "a.original_duration_hours, a.remaining_duration_hours, a.percent_complete, a.percent_type, "
    "a.early_start, a.early_finish, a.late_start, a.late_finish, a.actual_start, "
    "a.actual_finish, a.target_start, a.target_finish, "
    f"{TOTAL_FLOAT_DAYS_SQL} as total_float_days"
)
_FROM = (
    "from schedule_activities a "
    "left join schedule_wbs w on w.update_id = a.update_id and w.source_id = a.wbs_source_id "
    f"{ACTIVITY_CALENDAR_JOIN}"
)
_ORDER = "order by a.early_start nulls last, a.code"
# The WBS element with this path code and every element below it. A short code is only unique
# among siblings, so the path (codes from the root, joined by ".") is the identity.
_WBS_BELOW = (
    "a.wbs_source_id in (select e.source_id from schedule_wbs e join schedule_wbs t "
    "on t.update_id = e.update_id and t.path_code = :wbs where e.update_id = a.update_id "
    "and (e.path_code = t.path_code or starts_with(e.path_code, t.path_code || '.')))"
)


def _escaped(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _view(row: Any) -> ActivityView:
    data = {k: (float(v) if isinstance(v, Decimal) else v) for k, v in row._mapping.items()}
    return ActivityView.model_validate(data)


async def activities(
    session: AsyncSession,
    update_id: uuid.UUID,
    *,
    critical_only: bool = False,
    is_critical: bool | None = None,
    q: str | None = None,
    wbs: str | None = None,
    codes: Collection[str] | None = None,
    limit: int | None = 100,
    offset: int = 0,
) -> tuple[list[ActivityView], int]:
    """One update's activities in early-start order and the total before paging. ``critical_only``
    keeps ``is_critical`` or the driving path (the critical-path rule); ``is_critical`` filters on
    ``is_critical`` alone, either way (the activity list's rule). ``wbs`` is a WBS path code and
    selects the element and everything below it. ``limit=None`` returns every row."""
    where = ["a.update_id = :u"]
    params: dict[str, Any] = {"u": update_id, "hpd": DEFAULT_HOURS_PER_DAY}
    if critical_only:
        where.append("(a.is_critical or coalesce(a.driving_path, false))")
    if is_critical is not None:
        where.append("a.is_critical" if is_critical else "not a.is_critical")
    if q:
        where.append("(a.code ilike :q escape '\\' or a.name ilike :q escape '\\')")
        params["q"] = f"%{_escaped(q)}%"
    if wbs:
        where.append(_WBS_BELOW)
        params["wbs"] = wbs
    if codes is not None:
        where.append("a.code = any(:codes)")
        params["codes"] = list(codes)
    clause = " and ".join(where)
    total = (
        await session.execute(text(f"select count(*) {_FROM} where {clause}"), params)
    ).scalar_one()
    paging = ""
    if limit is not None:
        paging = " limit :limit offset :offset"
        params = {**params, "limit": limit, "offset": offset}
    found = await session.execute(
        text(f"select {_COLUMNS} {_FROM} where {clause} {_ORDER}{paging}"), params
    )
    return [_view(r) for r in found], int(total)


async def baseline_dates(
    session: AsyncSession, baseline_id: uuid.UUID, codes: Collection[str]
) -> dict[str, tuple[datetime | None, datetime | None]]:
    """The baseline update's planned (start, finish) per activity code: the target dates, else the
    early dates."""
    found = await session.execute(
        text(
            "select code, coalesce(target_start, early_start) as bl_start, "
            "coalesce(target_finish, early_finish) as bl_finish "
            "from schedule_activities where update_id = :u and code = any(:c)"
        ),
        {"u": baseline_id, "c": list(codes)},
    )
    return {r.code: (r.bl_start, r.bl_finish) for r in found}


# --- the baseline ----------------------------------------------------------------------


def _actor(tenant_id: uuid.UUID, user_id: str) -> CurrentUser:
    return CurrentUser(user_id=user_id, tenant_id=tenant_id, email="", roles=frozenset())


async def lock_pmo_project(
    session: AsyncSession, tenant_id: uuid.UUID, project_id: uuid.UUID, user_id: str
) -> str | None:
    """Create the project's PMO settings row if it has none, lock it for this transaction (so
    imports and baseline changes of one project run one at a time) and return its P6 code."""
    await session.execute(
        pg_insert(PmoProject)
        .values(tenant_id=tenant_id, project_id=project_id, updated_by=user_id)
        .on_conflict_do_nothing()
    )
    code: str | None = (
        await session.execute(
            text("select p6_project_code from pmo_projects where project_id = :p for update"),
            {"p": project_id},
        )
    ).scalar_one()
    return code


async def set_baseline(
    session: AsyncSession,
    tenant_id: uuid.UUID,
    user_id: str,
    project_id: uuid.UUID,
    update_id: uuid.UUID,
    value: bool,
) -> None:
    """Make ``update_id`` the project's baseline (the previous one is unflagged), or clear it.

    Audited as ``pmo.baseline.changed`` unless nothing changes. The caller holds the project lock.
    """
    previous = await current_baseline(session, project_id)
    if value and previous == update_id or not value and previous != update_id:
        return
    if previous is not None:
        await session.execute(
            text("update schedule_updates set is_baseline = false where id = :i"), {"i": previous}
        )
    if value:
        await session.execute(
            text("update schedule_updates set is_baseline = true where id = :i"), {"i": update_id}
        )
    await record_event(
        session,
        _actor(tenant_id, user_id),
        action="pmo.baseline.changed",
        target_type="schedule_update",
        target_id=str(update_id),
        data={
            "project_id": str(project_id),
            "previous_update_id": str(previous) if previous else None,
            "cleared": not value,
        },
    )


# --- the loader ------------------------------------------------------------------------


def _fields(cls: type) -> tuple[str, ...]:
    return tuple(f.name for f in dataclasses.fields(cls))


_ACTIVITY_FIELDS = _fields(P6Activity)
_CALENDAR_FIELDS = _fields(P6Calendar)
_WBS_FIELDS = _fields(P6Wbs)
_ASSIGNMENT_FIELDS = _fields(P6Assignment)


class _Loader:
    """Buffers rows per table and inserts them in batches of ``BATCH``."""

    def __init__(
        self, session: AsyncSession, ictx: ImportContext, tenant_id: uuid.UUID, update_id: uuid.UUID
    ) -> None:
        self.session = session
        self.ictx = ictx
        self.base = {"tenant_id": tenant_id, "update_id": update_id}
        self.calendars: list[dict[str, Any]] = []
        self.wbs: list[dict[str, Any]] = []
        self.activities: list[dict[str, Any]] = []
        self.relationships: list[dict[str, Any]] = []
        self.assignments: list[dict[str, Any]] = []
        self.activity_ids: set[str] = set()
        self.calendar_ids: set[str] = set()
        self.wbs_ids: set[str] = set()
        self.activity_count = 0
        self.critical_count = 0
        self.wbs_count = 0
        self.assignment_count = 0
        self.staged = 0
        self.since_beat = 0

    def _row(self, item: object, names: tuple[str, ...]) -> dict[str, Any]:
        return {**{n: getattr(item, n) for n in names}, **self.base}

    async def add(self, item: P6Item) -> None:
        report = self.ictx.report
        if isinstance(item, P6Calendar):
            if item.source_id in self.calendar_ids:
                report.skip(None, "duplicate_in_file", f"calendar {item.source_id}"[:60])
            else:
                self.calendar_ids.add(item.source_id)
                self.calendars.append(self._row(item, _CALENDAR_FIELDS))
        elif isinstance(item, P6Wbs):
            if item.source_id in self.wbs_ids:
                report.skip(None, "duplicate_in_file", f"wbs {item.source_id}"[:60])
            else:
                self.wbs_ids.add(item.source_id)
                self.wbs.append(self._row(item, _WBS_FIELDS))
                self.wbs_count += 1
        elif isinstance(item, P6Activity):
            if item.source_id in self.activity_ids:
                report.skip(None, "duplicate_in_file", f"activity id {item.source_id}"[:60])
            else:
                self.activity_ids.add(item.source_id)
                self.activities.append(self._row(item, _ACTIVITY_FIELDS))
                self.activity_count += 1
                self.critical_count += item.is_critical
        elif isinstance(item, P6Relationship):
            self.staged += 1
            self.relationships.append(
                {
                    "seq": self.staged,
                    "source_id": item.source_id,
                    "pred_source_id": item.pred_source_id,
                    "succ_source_id": item.succ_source_id,
                    "rel_type": item.rel_type,
                    "lag_hours": item.lag_hours,
                    "driving": item.driving,
                }
            )
        elif isinstance(item, P6Assignment):
            self.assignment_count += 1
            self.assignments.append(
                {"seq": self.assignment_count, **{n: getattr(item, n) for n in _ASSIGNMENT_FIELDS}}
            )
        self.since_beat += 1
        if self.since_beat >= BATCH:
            await self.flush()
            await self.ictx.heartbeat()

    async def flush(self) -> None:
        self.since_beat = 0
        for model, rows in (
            (ScheduleCalendar, self.calendars),
            (ScheduleWbs, self.wbs),
            (ScheduleActivity, self.activities),
        ):
            if rows:
                await self.session.execute(insert(model), rows)
                rows.clear()
        if self.assignments:
            await self.session.execute(insert(_ASG_STAGE), self.assignments)
            self.assignments.clear()
        if self.relationships:
            await self.session.execute(insert(_STAGE), self.relationships)
            self.relationships.clear()


def _data_date(project: P6Project, options: dict[str, Any], ictx: ImportContext) -> datetime:
    """The file's data date, else the one the user gave; the file wins when both are there."""
    given = options.get("data_date")
    given_date = date.fromisoformat(given) if given else None
    if project.data_date is not None:
        if given_date is not None and given_date != project.data_date.date():
            ictx.report.warn("data_date_option_ignored")
        return project.data_date
    if given_date is None:
        raise ImportRefused("no_data_date")
    return datetime.combine(given_date, time())


async def _project_name(session: AsyncSession, update_id: uuid.UUID, project: P6Project) -> str:
    """The project's name: P6 XML states it; an XER keeps it in the name of the single root WBS
    element (the project head only has the short name)."""
    if project.name != project.code:
        return project.name
    roots = (
        await session.execute(
            text(
                "select name from schedule_wbs where update_id = :u and parent_source_id is null "
                "limit 2"
            ),
            {"u": update_id},
        )
    ).all()
    return str(roots[0].name) if len(roots) == 1 and roots[0].name else project.name


async def _insert_relationships(
    session: AsyncSession, ictx: ImportContext, update_id: uuid.UUID
) -> int:
    """Insert the staged relationships whose two ends are in the update; count the others."""
    # autovacuum never sees a temp table: without statistics the planner can pick a nested loop
    # over the whole activity table for every staged row
    await session.execute(text("analyze schedule_rel_stage"))
    both_ends = (
        "exists (select 1 from schedule_activities a where a.update_id = :u "
        "and a.source_id = s.pred_source_id) and exists (select 1 from schedule_activities a "
        "where a.update_id = :u and a.source_id = s.succ_source_id)"
    )
    inserted = await session.execute(
        text(
            "insert into schedule_relationships (tenant_id, update_id, source_id, pred_source_id, "
            "succ_source_id, rel_type, lag_hours, driving) "
            "select :t, :u, s.source_id, s.pred_source_id, s.succ_source_id, s.rel_type, "
            f"s.lag_hours, s.driving from schedule_rel_stage s where {both_ends} order by s.seq"
        ),
        {"t": ictx.tenant_id, "u": update_id},
    )
    stream = await session.stream(
        text(
            "select s.seq, s.pred_source_id, s.succ_source_id from schedule_rel_stage s "
            f"where not ({both_ends}) order by s.seq"
        ).execution_options(yield_per=BATCH),
        {"u": update_id},
    )
    async for row in stream:
        ictx.report.skip(
            row.seq, "unknown_activity", f"{row.pred_source_id} > {row.succ_source_id}"[:80]
        )
    return int(inserted.rowcount)  # type: ignore[attr-defined]


async def _insert_assignments(
    session: AsyncSession, ictx: ImportContext, update_id: uuid.UUID
) -> int:
    """Insert the staged assignments whose activity is in the update; count the others."""
    await session.execute(text("analyze schedule_asg_stage"))
    known = (
        "exists (select 1 from schedule_activities a where a.update_id = :u "
        "and a.source_id = s.activity_source_id)"
    )
    inserted = await session.execute(
        text(
            "insert into schedule_assignments (tenant_id, update_id, activity_source_id, "
            "resource_code, resource_name, target_qty, target_cost, actual_cost, remaining_cost) "
            "select :t, :u, s.activity_source_id, s.resource_code, s.resource_name, s.target_qty, "
            f"s.target_cost, s.actual_cost, s.remaining_cost from schedule_asg_stage s "
            f"where {known} order by s.seq"
        ),
        {"t": ictx.tenant_id, "u": update_id},
    )
    stream = await session.stream(
        text(
            "select s.seq, s.activity_source_id from schedule_asg_stage s "
            f"where not {known} order by s.seq"
        ).execution_options(yield_per=BATCH),
        {"u": update_id},
    )
    async for row in stream:
        ictx.report.skip(
            row.seq, "unknown_activity", f"assignment to {row.activity_source_id}"[:80]
        )
    return int(inserted.rowcount)  # type: ignore[attr-defined]


_PATH_CODES = text(
    "with recursive tree(source_id, path) as ("
    " select w.source_id, w.code from schedule_wbs w where w.update_id = :u and"
    "  (w.parent_source_id is null or not exists (select 1 from schedule_wbs p"
    "   where p.update_id = :u and p.source_id = w.parent_source_id))"
    " union all"
    " select c.source_id, t.path || '.' || c.code from schedule_wbs c"
    "  join tree t on c.parent_source_id = t.source_id where c.update_id = :u) "
    "update schedule_wbs w set path_code = tree.path from tree "
    "where w.update_id = :u and w.source_id = tree.source_id"
)


async def load_p6(session: AsyncSession, ictx: ImportContext, items: Iterable[P6Item]) -> uuid.UUID:
    """Load one P6 update in the caller's tenant transaction and return its id.

    ``items`` come project first (items before the project are buffered, at most 10,000, else
    ``unexpected_table_order``). Refusals (``no_data_date``, ``p6_project_mismatch``,
    ``data_date_exists``) are raised before any row is written. Just before the transaction ends
    the run proves it is still the job's current run (a stale run raises ``ImportAbandoned`` and
    rolls back).
    """
    iterator = iter(items)
    buffered: list[P6Item] = []
    project: P6Project | None = None
    for item in iterator:
        if isinstance(item, P6Project):
            project = item
            break
        buffered.append(item)
        if len(buffered) > MAX_BUFFERED:
            raise ImportRefused("unexpected_table_order", {"buffered": MAX_BUFFERED})
    if project is None:
        raise refuse_file("no_project")
    tenant_id, project_id = ictx.tenant_id, ictx.project_id
    data_date = _data_date(project, ictx.options, ictx)

    created_by: str = (
        await session.execute(
            text("select created_by from pmo_imports where id = :i"), {"i": ictx.import_id}
        )
    ).scalar_one()
    settled = await lock_pmo_project(session, tenant_id, project_id, created_by)
    if settled is not None and settled != project.code:
        raise ImportRefused("p6_project_mismatch", {"expected": settled, "found": project.code})
    if (
        await session.execute(
            text("select 1 from schedule_updates where project_id = :p and data_date = :d"),
            {"p": project_id, "d": data_date},
        )
    ).first():
        raise ImportRefused("data_date_exists", {"data_date": data_date.isoformat()})
    if settled is None:
        await session.execute(
            text("update pmo_projects set p6_project_code = :c where project_id = :p"),
            {"c": project.code, "p": project_id},
        )

    update_id = uuid.uuid4()
    session.add(
        ScheduleUpdate(
            id=update_id,
            tenant_id=tenant_id,
            project_id=project_id,
            import_id=ictx.import_id,
            p6_project_code=project.code,
            p6_project_name=project.name,
            data_date=data_date,
            critical_rule=project.critical_rule,
            critical_float_hours=project.critical_float_hours,
        )
    )
    await session.flush()
    await session.execute(
        text(
            "create temporary table schedule_rel_stage (seq integer, source_id text, "
            "pred_source_id text, succ_source_id text, rel_type text, lag_hours numeric(20,4), "
            "driving boolean) on commit drop"
        )
    )
    await session.execute(
        text(
            "create temporary table schedule_asg_stage (seq integer, activity_source_id text, "
            "resource_code text, resource_name text, target_qty numeric(20,4), "
            "target_cost numeric(20,4), actual_cost numeric(20,4), remaining_cost numeric(20,4)) "
            "on commit drop"
        )
    )

    loader = _Loader(session, ictx, tenant_id, update_id)
    for item in chain(buffered, iterator):
        await loader.add(item)
    await loader.flush()

    relationships = await _insert_relationships(session, ictx, update_id)
    assignments = await _insert_assignments(session, ictx, update_id)
    await session.execute(_PATH_CODES, {"u": update_id})
    source: str | None
    if project.scheduled_finish is not None:
        finish, source = project.scheduled_finish, "p6_project"
    else:
        finish = (
            await session.execute(
                text(
                    "select max(coalesce(actual_finish, early_finish)) from schedule_activities "
                    "where update_id = :u"
                ),
                {"u": update_id},
            )
        ).scalar_one()
        source = "max_activity" if finish is not None else None
    await session.execute(
        text(
            "update schedule_updates set finish_date = :f, finish_source = :s, "
            "activity_count = :a, critical_count = :c, p6_project_name = :n where id = :u"
        ),
        {
            "f": finish,
            "s": source,
            "a": loader.activity_count,
            "c": loader.critical_count,
            "n": await _project_name(session, update_id, project),
            "u": update_id,
        },
    )
    if ictx.options.get("is_baseline"):
        await set_baseline(session, tenant_id, created_by, project_id, update_id, True)

    report = ictx.report
    report.imported(loader.activity_count)
    report.extra("relationships", relationships)
    report.extra("wbs", loader.wbs_count)
    report.extra("assignments", assignments)

    # The import ends ``done`` with its report in this same transaction, so a crash after the
    # commit leaves a finished import (the retried job finds it ended and does nothing), never a
    # committed update under an import that later fails.
    await ictx.heartbeat(force=True)
    current = await session.execute(
        text(
            "update pmo_imports set status = 'done', result_ref = :u, finished_at = now(), "
            "report = cast(:r as jsonb) where id = :i and status = 'parsing'"
        ),
        {"u": update_id, "i": ictx.import_id, "r": json.dumps(report.to_json())},
    )
    if not current.rowcount:  # type: ignore[attr-defined]
        raise ImportAbandoned(str(ictx.import_id))
    await request_proposals(session, tenant_id, project_id)  # the new activities may link
    return update_id


# --- the importers ---------------------------------------------------------------------


class P6Importer:
    """Reads a P6 file with its reader and loads it as one schedule update."""

    def __init__(self, kind: Literal["p6_xer", "p6_xml"]) -> None:
        self.kind = kind

    def _items(self, ictx: ImportContext, default_code: str | None) -> Iterator[P6Item]:
        path = ictx.files["primary"]
        code = ictx.options.get("p6_project_code") or None
        if self.kind == "p6_xml":
            return read_p6_xml(
                path, project_code=code, report=ictx.report, default_code=default_code
            )
        wanted = str(ictx.options.get("encoding") or "auto").strip().lower()
        encoding = next((e for e in XER_ENCODINGS if e == wanted), None)
        if encoding is None:
            raise refuse_file("unknown_encoding", encoding=wanted[:40])
        return read_xer(
            path,
            encoding=encoding,
            project_code=code,
            report=ictx.report,
            default_code=default_code,
        )

    async def run(self, ictx: ImportContext) -> ImportOutcome:
        async with tenant_session(ictx.tenant_id) as session:
            # a file with several projects is read as the project of the earlier updates
            settled: str | None = (
                await session.execute(
                    text("select p6_project_code from pmo_projects where project_id = :p"),
                    {"p": ictx.project_id},
                )
            ).scalar_one_or_none()
        items = self._items(ictx, settled)
        async with tenant_session(ictx.tenant_id) as session:
            update_id = await load_p6(session, ictx, items)
        return ImportOutcome("done", result_ref=update_id)


IMPORTERS["p6_xer"] = P6Importer("p6_xer")
IMPORTERS["p6_xml"] = P6Importer("p6_xml")
