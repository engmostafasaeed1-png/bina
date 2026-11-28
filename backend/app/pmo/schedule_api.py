"""The schedule API: updates, trend, critical path, activities and the baseline flag.

No licence guard here: ``app.pmo.api.router`` includes this router and holds the one
``module_guard("pmo")``.
"""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import CurrentUser
from app.db import tenant_session
from app.pmo.reasons import PmoError
from app.pmo.schedule import (
    DEFAULT_HOURS_PER_DAY,
    UpdateView,
    latest_update,
    list_updates,
    lock_pmo_project,
    set_baseline,
)
from app.pmo.settings import ensure_project
from app.roles import CAN_READ, CAN_UPLOAD, require_roles

LIST_LIMIT = 500

schedule_router = APIRouter(tags=["pmo"])


class TrendPoint(BaseModel):
    number: int
    data_date: datetime
    finish_date: datetime | None
    baseline_finish_date: datetime | None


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


class ActivityPage(BaseModel):
    items: list[ActivityView]
    total: int


class CriticalPath(BaseModel):
    update: UpdateView
    statement_key: Literal["critical_path_as_scheduled"] = "critical_path_as_scheduled"
    activities: list[ActivityView]


class BaselineIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    is_baseline: bool


_COLUMNS = (
    "a.id, a.source_id, a.code, a.name, a.wbs_source_id, w.code as wbs_code, "
    "w.path_code as wbs_path_code, a.activity_type, "
    "a.status, a.total_float_hours, a.free_float_hours, a.is_critical, a.driving_path, "
    "a.original_duration_hours, a.remaining_duration_hours, a.percent_complete, a.percent_type, "
    "a.early_start, a.early_finish, a.late_start, a.late_finish, a.actual_start, "
    "a.actual_finish, a.target_start, a.target_finish, "
    "a.total_float_hours / coalesce(nullif(c.hours_per_day, 0), :hpd) as total_float_days"
)
_FROM = (
    "from schedule_activities a "
    "left join schedule_wbs w on w.update_id = a.update_id and w.source_id = a.wbs_source_id "
    "left join schedule_calendars c on c.update_id = a.update_id "
    "and c.source_id = a.calendar_source_id"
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


async def _update_project(session: AsyncSession, update_id: uuid.UUID) -> uuid.UUID:
    found: uuid.UUID | None = (
        await session.execute(
            text("select project_id from schedule_updates where id = :i"), {"i": update_id}
        )
    ).scalar_one_or_none()
    if found is None:
        raise PmoError(404, "update_not_found")
    return found


@schedule_router.get("/projects/{project_id}/pmo/schedule/updates")
async def get_updates(
    project_id: uuid.UUID, user: Annotated[CurrentUser, Depends(require_roles(*CAN_READ))]
) -> list[UpdateView]:
    """The project's schedule updates by data date."""
    async with tenant_session(user.tenant_id) as session:
        await ensure_project(session, project_id)
        return await list_updates(session, project_id)


@schedule_router.get("/projects/{project_id}/pmo/schedule/trend")
async def get_trend(
    project_id: uuid.UUID, user: Annotated[CurrentUser, Depends(require_roles(*CAN_READ))]
) -> list[TrendPoint]:
    """The finish date of each update against the baseline's finish date."""
    async with tenant_session(user.tenant_id) as session:
        await ensure_project(session, project_id)
        views = await list_updates(session, project_id)
    baseline = next((v.finish_date for v in views if v.is_baseline), None)
    return [
        TrendPoint(
            number=v.number,
            data_date=v.data_date,
            finish_date=v.finish_date,
            baseline_finish_date=baseline,
        )
        for v in views
    ]


@schedule_router.get("/projects/{project_id}/pmo/schedule/critical-path")
async def get_critical_path(
    project_id: uuid.UUID, user: Annotated[CurrentUser, Depends(require_roles(*CAN_READ))]
) -> CriticalPath:
    """The latest update's activities that P6 marked critical or on the driving path, by early
    start. Bina does not recalculate the schedule: these are the values P6 stored."""
    async with tenant_session(user.tenant_id) as session:
        await ensure_project(session, project_id)
        latest = await latest_update(session, project_id)
        if latest is None:
            raise PmoError(404, "no_schedule_update")
        update = next(v for v in await list_updates(session, project_id) if v.id == latest)
        found = await session.execute(
            text(
                f"select {_COLUMNS} {_FROM} where a.update_id = :u "
                f"and (a.is_critical or coalesce(a.driving_path, false)) {_ORDER}"
            ),
            {"u": latest, "hpd": DEFAULT_HOURS_PER_DAY},
        )
        return CriticalPath(update=update, activities=[_view(r) for r in found])


@schedule_router.get("/pmo/schedule-updates/{update_id}/activities")
async def get_activities(
    update_id: uuid.UUID,
    user: Annotated[CurrentUser, Depends(require_roles(*CAN_READ))],
    critical: bool | None = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    wbs: Annotated[str | None, Query(max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=LIST_LIMIT)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ActivityPage:
    """One update's activities, in early-start order. ``wbs`` selects a WBS element and
    every element below it: it is the element's ``wbs_path_code`` as the list shows it (a short
    code repeats under other parents). ``critical`` means ``is_critical`` only; the
    critical-path route also includes the driving path."""
    where = ["a.update_id = :u"]
    params: dict[str, Any] = {"u": update_id, "hpd": DEFAULT_HOURS_PER_DAY}
    if critical is not None:
        where.append("a.is_critical" if critical else "not a.is_critical")
    if q:
        where.append("(a.code ilike :q escape '\\' or a.name ilike :q escape '\\')")
        params["q"] = f"%{_escaped(q)}%"
    if wbs:
        where.append(_WBS_BELOW)
        params["wbs"] = wbs
    clause = " and ".join(where)
    async with tenant_session(user.tenant_id) as session:
        await _update_project(session, update_id)
        total = (
            await session.execute(text(f"select count(*) {_FROM} where {clause}"), params)
        ).scalar_one()
        found = await session.execute(
            text(f"select {_COLUMNS} {_FROM} where {clause} {_ORDER} limit :limit offset :offset"),
            {**params, "limit": limit, "offset": offset},
        )
        return ActivityPage(items=[_view(r) for r in found], total=int(total))


@schedule_router.patch("/pmo/schedule-updates/{update_id}")
async def patch_update(
    update_id: uuid.UUID,
    body: BaselineIn,
    user: Annotated[CurrentUser, Depends(require_roles(*CAN_UPLOAD))],
) -> UpdateView:
    """Make the update the project's baseline (the previous baseline is unflagged), or clear it."""
    async with tenant_session(user.tenant_id) as session:
        project_id = await _update_project(session, update_id)
        await lock_pmo_project(session, user.tenant_id, project_id, user.user_id)
        await set_baseline(
            session, user.tenant_id, user.user_id, project_id, update_id, body.is_baseline
        )
        return next(v for v in await list_updates(session, project_id) if v.id == update_id)
