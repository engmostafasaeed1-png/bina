"""The portfolio table reads once per request, not once per project: its SQL statement count
does not grow with the number of projects (the quick guard the normal suite runs; the timing
check with 20 projects is ``test_portfolio_table_speed.py``, marked slow)."""

import uuid

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.documents.conftest import oidc_patched, store, tenants
from tests.overview.table_queries import (
    STATEMENTS_FIXED,
    get_table,
    seed_projects,
    statements_per_request,
)
from tests.overview.test_overview_api import _bearer, client, demo_company, own_tenants
from tests.overview.test_portfolio_table import table_tenants

__all__ = [
    "client",
    "demo_company",
    "oidc_patched",
    "own_tenants",
    "store",
    "table_tenants",
    "tenants",
]

pytestmark = pytest.mark.usefixtures("app_engine_reset")

FEW = 2
MORE = 6


async def test_statement_count_does_not_grow_with_projects(
    client: httpx.AsyncClient, table_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = table_tenants[0]
    admin = _bearer(tenant, "admin")
    today = await seed_projects(client, owner_engine, tenant, admin, range(FEW))
    few = await statements_per_request(client, admin)
    await seed_projects(client, owner_engine, tenant, admin, range(FEW, MORE), today)
    more = await statements_per_request(client, admin)
    _, rows = await get_table(client, admin)
    assert len(rows) == MORE
    assert all(r["spi"] is not None and r["has_schedule"] is True for r in rows), rows[0]
    assert more == few, (few, more)
    assert more <= STATEMENTS_FIXED, more
