"""The schedule API: updates, trend, critical path, activities and the baseline flag.

No licence guard here: ``app.pmo.api.router`` includes this router and holds the one
``module_guard("pmo")``.
"""

import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import CurrentUser
from app.db import tenant_session
from app.pmo.reasons import PmoError
from app.pmo.schedule import (
    ActivityView,
    UpdateView,
    activities,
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
        found, _ = await activities(session, latest, critical_only=True, limit=None)
        return CriticalPath(update=update, activities=found)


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
    async with tenant_session(user.tenant_id) as session:
        await _update_project(session, update_id)
        items, total = await activities(
            session, update_id, is_critical=critical, q=q, wbs=wbs, limit=limit, offset=offset
        )
        return ActivityPage(items=items, total=total)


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
