"""The cost API: a project's cost elements with totals, an element's lines, and earned value.

No licence guard here: ``app.pmo.api.router`` includes this router and holds the one
``module_guard("pmo")``. Amounts are decimal strings.

Cost is not shown to a viewer (``app.roles.sees_cost``): every cost read refuses them
(``COST_READERS``), and earned value, open to every reader for its SPI, comes to them without
its money (``without_cost``).
"""

import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import CurrentUser
from app.db import tenant_session
from app.pmo import cost
from app.pmo.earned_value import EvResult, earned_value, without_cost
from app.pmo.models import CostElement, CostLineKind, PmoProject, SnapshotKind
from app.pmo.reasons import PmoError
from app.pmo.settings import ensure_project
from app.roles import CAN_READ, COST_READERS, require_roles, sees_cost

LIST_LIMIT = 200
ELEMENTS_PAGE = 100  # cost elements per page by default
ELEMENTS_LIMIT = 500  # and at most
SEARCH_LIMIT = 50
SEARCH_MIN_CHARS = 2

cost_router = APIRouter(tags=["pmo"])


class CostTotals(BaseModel):
    """The totals row: each column summed over the elements (exact decimals)."""

    budget: Decimal
    committed: Decimal
    actual: Decimal
    supplier_invoiced: Decimal
    billed: Decimal
    received: Decimal


class CostElementsView(BaseModel):
    currency: str | None
    items: list[cost.ElementTotals]  # one page, by code
    total: int  # every cost element of the project
    totals: CostTotals  # over every element, not just the page
    left_out: dict[str, int]  # current lines left out of the totals, by "<kind>.<flag>"
    as_of: dict[SnapshotKind, date | None]  # the date of the current snapshot of each kind


class _AmountsView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    description: str | None
    party: str | None
    amount_project: Decimal | None
    project_currency: str | None
    amount_txn: Decimal | None
    txn_currency: str | None
    flag: str | None


class CostLineView(_AmountsView):
    kind: str
    erp_line_id: str | None
    posting_date: date
    document_ref: str | None


class CostLinePage(BaseModel):
    items: list[CostLineView]
    total: int


class SnapshotLineView(_AmountsView):
    erp_ref: str | None
    budget_version: str | None


class SnapshotLinesView(BaseModel):
    as_of: date | None
    items: list[SnapshotLineView]


class CostElementChoice(BaseModel):
    """A cost element as a picker lists it: no amounts."""

    model_config = ConfigDict(from_attributes=True)

    cost_element_id: uuid.UUID
    code: str
    name: str | None


def _escaped(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


async def _ensure_element(session: AsyncSession, cost_element_id: uuid.UUID) -> None:
    found = (
        await session.execute(select(CostElement.id).where(CostElement.id == cost_element_id))
    ).scalar_one_or_none()
    if found is None:
        raise PmoError(404, "cost_element_not_found")


@cost_router.get("/projects/{project_id}/pmo/cost/elements")
async def list_cost_elements(
    project_id: uuid.UUID,
    user: Annotated[CurrentUser, Depends(COST_READERS)],
    limit: Annotated[int, Query(ge=1, le=ELEMENTS_LIMIT)] = ELEMENTS_PAGE,
    offset: Annotated[int, Query(ge=0)] = 0,
    q: Annotated[str, Query(max_length=200)] = "",
) -> CostElementsView:
    """A page of the project's cost elements with their totals (current, unflagged project
    amounts), how many elements there are, and the totals row over all of them. With ``q``,
    only the elements whose code or name contains it (``total`` counts those); the totals row
    stays the project's."""
    async with tenant_session(user.tenant_id) as session:
        await ensure_project(session, project_id)
        settings = (
            await session.execute(
                select(PmoProject.currency, PmoProject.erp_system).where(
                    PmoProject.project_id == project_id
                )
            )
        ).one_or_none()
        currency, erp_system = settings if settings is not None else (None, None)
        return CostElementsView(
            currency=currency,
            items=await cost.element_totals(session, project_id, limit=limit, offset=offset, q=q),
            total=await cost.element_count(session, project_id, q),
            totals=CostTotals(**await cost.project_totals(session, project_id)),
            left_out=await cost.left_out_counts(session, project_id),
            as_of=await cost.snapshot_dates(session, project_id, erp_system),
        )


@cost_router.get("/projects/{project_id}/pmo/cost-elements/search")
async def search_cost_elements(
    project_id: uuid.UUID,
    user: Annotated[CurrentUser, Depends(COST_READERS)],
    q: Annotated[str, Query(max_length=200)] = "",
    limit: Annotated[int, Query(ge=1, le=SEARCH_LIMIT)] = 20,
) -> list[CostElementChoice]:
    """The project's cost elements whose code or name contains ``q`` (ignoring case), by code,
    for a picker; no totals are worked out. A ``q`` shorter than 2 characters finds nothing."""
    term = q.strip()
    async with tenant_session(user.tenant_id) as session:
        await ensure_project(session, project_id)
        if len(term) < SEARCH_MIN_CHARS:
            return []
        pattern = f"%{_escaped(term)}%"
        found = await session.execute(
            select(CostElement.id, CostElement.code, CostElement.name)
            .where(
                CostElement.project_id == project_id,
                or_(
                    CostElement.code.ilike(pattern, escape="\\"),
                    CostElement.name.ilike(pattern, escape="\\"),
                ),
            )
            .order_by(CostElement.code, CostElement.erp_system)
            .limit(limit)
        )
        return [
            CostElementChoice(cost_element_id=i, code=code, name=name) for i, code, name in found
        ]


@cost_router.get("/projects/{project_id}/pmo/earned-value")
async def get_earned_value(
    project_id: uuid.UUID, user: Annotated[CurrentUser, Depends(require_roles(*CAN_READ))]
) -> EvResult:
    """PV, EV, AC, SPI and CPI on the latest update's data date, or why they are not shown.
    A reader who sees no cost gets it without the money (SPI and the rest kept)."""
    async with tenant_session(user.tenant_id) as session:
        await ensure_project(session, project_id)
        ev = await earned_value(session, project_id)
        return ev if sees_cost(user) else without_cost(ev)


@cost_router.get("/pmo/cost-elements/{cost_element_id}/lines")
async def list_element_lines(
    cost_element_id: uuid.UUID,
    user: Annotated[CurrentUser, Depends(COST_READERS)],
    kind: CostLineKind,
    limit: Annotated[int, Query(ge=1, le=LIST_LIMIT)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> CostLinePage:
    """The element's current lines of one kind, newest posting first."""
    async with tenant_session(user.tenant_id) as session:
        await _ensure_element(session, cost_element_id)
        page = await cost.element_lines(session, cost_element_id, kind, limit, offset)
        return CostLinePage(
            items=[CostLineView.model_validate(line) for line in page.items], total=page.total
        )


@cost_router.get("/pmo/cost-elements/{cost_element_id}/snapshot-lines")
async def list_element_snapshot_lines(
    cost_element_id: uuid.UUID,
    user: Annotated[CurrentUser, Depends(COST_READERS)],
    kind: SnapshotKind,
) -> SnapshotLinesView:
    """The element's lines in the current budget or commitment snapshot."""
    async with tenant_session(user.tenant_id) as session:
        await _ensure_element(session, cost_element_id)
        as_of, lines = await cost.snapshot_lines(session, cost_element_id, kind)
        return SnapshotLinesView(
            as_of=as_of, items=[SnapshotLineView.model_validate(line) for line in lines]
        )
