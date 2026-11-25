"""The change-record API: the project's Unifier records (filterable) and one record.

No licence guard here: ``app.pmo.api.router`` includes this router and holds the one
``module_guard("pmo")``.
"""

import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, or_, select

from app.auth import CurrentUser
from app.db import tenant_session
from app.pmo.links_api import LinkItem, link_items
from app.pmo.models import PmoLink, UnifierRecord
from app.pmo.reasons import PmoError
from app.pmo.settings import ensure_project
from app.roles import CAN_READ, require_roles

LIST_LIMIT = 200

unifier_router = APIRouter(tags=["pmo"])

Category = Literal["change_order", "variation", "rfi", "other"]


class ChangeRecordView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    project_id: uuid.UUID
    bp_type: str
    category: str
    record_number: str
    title: str | None
    status_raw: str | None
    created_on: date | None
    due_on: date | None
    amount: Decimal | None
    approved_amount: Decimal | None
    currency: str | None
    cost_code: str | None
    references: list[str]
    aconex_mail_ref: str | None


class ChangeRecordPage(BaseModel):
    items: list[ChangeRecordView]
    total: int


class ChangeRecordDetail(ChangeRecordView):
    # The record's confirmed links: to Aconex mails and to cost elements.
    links: list[LinkItem]


def _like(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


_ORDER = (
    UnifierRecord.created_on.desc().nulls_last(),
    UnifierRecord.bp_type,
    UnifierRecord.record_number.desc(),
)


@unifier_router.get("/projects/{project_id}/pmo/change-records")
async def list_change_records(
    project_id: uuid.UUID,
    user: Annotated[CurrentUser, Depends(require_roles(*CAN_READ))],
    bp_type: Annotated[str | None, Query(max_length=100)] = None,
    category: Category | None = None,
    status: Annotated[str | None, Query(max_length=200)] = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=LIST_LIMIT)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ChangeRecordPage:
    """The project's records, newest first. ``bp_type`` is the whole business-process type,
    ``status`` the whole status as the export wrote it (any case) and ``q`` part of a record
    number or title (any case)."""
    where = [UnifierRecord.project_id == project_id]
    if bp_type:
        where.append(UnifierRecord.bp_type == bp_type)
    if category:
        where.append(UnifierRecord.category == category)
    if status:
        where.append(func.lower(UnifierRecord.status_raw) == status.strip().lower())
    if q:
        pattern = _like(q)
        where.append(
            or_(
                UnifierRecord.record_number.ilike(pattern, escape="\\"),
                UnifierRecord.title.ilike(pattern, escape="\\"),
            )
        )
    async with tenant_session(user.tenant_id) as session:
        await ensure_project(session, project_id)
        total = (
            await session.execute(select(func.count()).select_from(UnifierRecord).where(*where))
        ).scalar_one()
        found = await session.execute(
            select(UnifierRecord).where(*where).order_by(*_ORDER).limit(limit).offset(offset)
        )
        return ChangeRecordPage(
            items=[ChangeRecordView.model_validate(r) for r in found.scalars()], total=int(total)
        )


@unifier_router.get("/pmo/change-records/{record_id}")
async def get_change_record(
    record_id: uuid.UUID, user: Annotated[CurrentUser, Depends(require_roles(*CAN_READ))]
) -> ChangeRecordDetail:
    """One record with its confirmed links."""
    async with tenant_session(user.tenant_id) as session:
        record = (
            await session.execute(select(UnifierRecord).where(UnifierRecord.id == record_id))
        ).scalar_one_or_none()
        if record is None:
            raise PmoError(404, "record_not_found")
        confirmed = await session.execute(
            select(PmoLink)
            .where(PmoLink.unifier_record_id == record.id, PmoLink.status == "confirmed")
            .order_by(PmoLink.kind, PmoLink.decided_at, PmoLink.id)
        )
        links = await link_items(session, record.project_id, confirmed.scalars())
        return ChangeRecordDetail(
            **ChangeRecordView.model_validate(record).model_dump(), links=links
        )
