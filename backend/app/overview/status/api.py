"""The routes of the AI status summary of a project.

- ``POST /projects/{id}/status-summaries`` (``CAN_DECIDE``) queues a summary: 202 with the new
  row, 409 ``summary_in_progress`` while the project's latest summary is still queued or running.
- ``GET /projects/{id}/status-summaries`` (``CAN_READ``) lists the project's summaries, newest
  first, at most 50.
- ``GET /projects/{id}/status-summaries/{summary_id}`` (``CAN_READ``) opens one.

The licence gate is the Overview's (``_readable_modules``). A reader who does not see cost gets
the label, dates and freshness of a summary but none of its text (``withheld``): the text may
quote cost figures. A dead worker's queued or running row reads as failed ``interrupted``
(``shown_status``).
"""

import uuid
from datetime import datetime
from typing import Annotated, Any, Final, cast

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import record_event
from app.auth import CurrentUser
from app.db import tenant_session
from app.licensing import state
from app.licensing.enforce import LicenceDenied
from app.overview.api import _readable_modules
from app.overview.status.models import ProjectStatusSummary
from app.pmo.settings import ensure_project
from app.roles import CAN_DECIDE, CAN_READ, require_roles, sees_cost
from app.worker.ai_jobs import shown_status
from app.worker.queue import enqueue

router = APIRouter(tags=["overview"])

READERS: Final = require_roles(*CAN_READ)
DECIDERS: Final = require_roles(*CAN_DECIDE)
RUNNING: Final = ("queued", "running")
LIST_LIMIT: Final = 50
WRITE_MODULES: Final = frozenset({"pmo", "notices_claims"})  # the job's licence (JOB_ANY_MODULES)
IN_PROGRESS_MESSAGE: Final = "A status summary of this project is still being written."


class SummaryItem(BaseModel):
    id: uuid.UUID
    status: str  # queued | running | done | failed | skipped
    error_code: str | None
    created_at: datetime
    finished_at: datetime | None
    headline: str | None
    needs_review: bool


class SectionText(BaseModel):
    en: str
    ar: str
    available: bool


class DecisionText(BaseModel):
    figure: str
    en: str
    ar: str


class SummaryDetail(SummaryItem):
    sections: dict[str, SectionText] | None  # None when withheld or not written
    decisions: list[DecisionText]
    freshness: list[dict[str, Any]]
    unmatched: list[str]
    withheld: bool


async def _item(session: AsyncSession, row: ProjectStatusSummary) -> SummaryItem:
    status, error_code = await shown_status(
        session, "status_summary", row.id, row.status, row.error_code, RUNNING
    )
    return SummaryItem(
        id=row.id,
        status=status,
        error_code=error_code,
        created_at=row.created_at,
        finished_at=row.finished_at,
        headline=row.headline,
        needs_review=row.needs_review,
    )


async def _licensed_to_write(user: CurrentUser, request: Request) -> None:
    """Writing needs ``pmo`` or ``notices_claims`` *licensed*; a dropped module that is still
    readable does not count. 403 ``module_not_licensed``, audited as the overview's gate is."""
    async with tenant_session(user.tenant_id) as session:
        ent = await state.load_entitlements(session, user.tenant_id)
    if ent.licensed & WRITE_MODULES:
        return
    async with tenant_session(user.tenant_id) as session:  # stays although the request fails
        await record_event(
            session,
            user,
            action="licence.denied",
            target_type="route",
            target_id=request.url.path,
            outcome="refused",
            data={"code": "module_not_licensed", "scope": sorted(WRITE_MODULES)},
        )
    raise LicenceDenied("module_not_licensed")


@router.post("/projects/{project_id}/status-summaries", status_code=202, response_model=SummaryItem)
async def request_summary(
    project_id: uuid.UUID, request: Request, user: Annotated[CurrentUser, Depends(DECIDERS)]
) -> SummaryItem | JSONResponse:
    await _readable_modules(user, request)
    await _licensed_to_write(user, request)
    async with tenant_session(user.tenant_id) as session:
        await ensure_project(session, project_id)  # another company's project is a plain 404
        await session.execute(  # two requests at once must not both pass the check below
            text("select pg_advisory_xact_lock(hashtextextended(:k, 0))"),
            {"k": f"status_summary:{project_id}"},
        )
        latest = (
            await session.execute(
                select(ProjectStatusSummary)
                .where(ProjectStatusSummary.project_id == project_id)
                .order_by(ProjectStatusSummary.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if latest is not None and (await _item(session, latest)).status in RUNNING:
            return JSONResponse(
                status_code=409,
                content={"detail": IN_PROGRESS_MESSAGE, "code": "summary_in_progress"},
            )
        row = ProjectStatusSummary(
            tenant_id=user.tenant_id,
            project_id=project_id,
            status="queued",
            requested_by=user.user_id,
        )
        session.add(row)
        await session.flush()
        await session.refresh(row)
        await enqueue(session, user.tenant_id, "status_summary", row.id)
        await record_event(
            session,
            user,
            "overview.status_summary_requested",
            "project",
            str(project_id),
            data={"summary_id": str(row.id)},
        )
        return await _item(session, row)


@router.get("/projects/{project_id}/status-summaries")
async def list_summaries(
    project_id: uuid.UUID, request: Request, user: Annotated[CurrentUser, Depends(READERS)]
) -> list[SummaryItem]:
    await _readable_modules(user, request)
    async with tenant_session(user.tenant_id) as session:
        await ensure_project(session, project_id)
        rows = (
            (
                await session.execute(
                    select(ProjectStatusSummary)
                    .where(ProjectStatusSummary.project_id == project_id)
                    .order_by(ProjectStatusSummary.created_at.desc())
                    .limit(LIST_LIMIT)
                )
            )
            .scalars()
            .all()
        )
        return [await _item(session, row) for row in rows]


@router.get("/projects/{project_id}/status-summaries/{summary_id}")
async def get_summary(
    project_id: uuid.UUID,
    summary_id: uuid.UUID,
    request: Request,
    user: Annotated[CurrentUser, Depends(READERS)],
) -> SummaryDetail:
    await _readable_modules(user, request)
    async with tenant_session(user.tenant_id) as session:
        await ensure_project(session, project_id)
        row = (
            await session.execute(
                select(ProjectStatusSummary).where(
                    ProjectStatusSummary.id == summary_id,
                    ProjectStatusSummary.project_id == project_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise HTTPException(404, "Status summary not found.")
        item = await _item(session, row)
    freshness = cast(list[dict[str, Any]], (row.figures or {}).get("freshness") or [])
    stored = dict(row.sections or {})
    decisions = stored.pop("decisions", [])
    if not sees_cost(user):
        freshness = [f for f in freshness if not str(f.get("source", "")).startswith("cost_")]
        return SummaryDetail(
            **item.model_dump(),
            sections=None,
            decisions=[],
            freshness=freshness,
            unmatched=[],
            withheld=True,
        )
    return SummaryDetail(
        **item.model_dump(),
        sections={k: SectionText(**v) for k, v in stored.items()} if stored else None,
        decisions=[DecisionText(**d) for d in decisions],
        freshness=freshness,
        unmatched=list(row.unmatched or []),
        withheld=False,
    )


__all__ = ["router"]
