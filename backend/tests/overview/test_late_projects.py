"""The projects whose latest schedule finish is after the baseline finish."""

import uuid
from datetime import datetime
from typing import Any

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from app.licensing import state
from tests.documents.conftest import oidc_patched, store, tenants
from tests.overview.test_overview_api import (
    NOT_LICENSED,
    _bearer,
    _only,
    _project,
    client,
    demo_company,
    own_tenants,
)
from tests.overview.test_portfolio_table import _update, table_tenants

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

LATE = "/overview/projects/late"


async def _late(client: httpx.AsyncClient, headers: dict[str, str]) -> Any:
    response = await client.get(LATE, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


async def _seed_late(owner: AsyncEngine, tenant: uuid.UUID, project: uuid.UUID) -> None:
    await _update(owner, tenant, project, datetime(2026, 1, 1), datetime(2026, 3, 1), baseline=True)
    await _update(owner, tenant, project, datetime(2026, 2, 1), datetime(2026, 4, 15))


async def test_late_projects_lists_only_late(
    client: httpx.AsyncClient, table_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = table_tenants[0]
    late = await _project(tenant, "Late")
    on_time = await _project(tenant, "OnTime")
    single = await _project(tenant, "Single")
    await _seed_late(owner_engine, tenant, late)
    await _update(
        owner_engine, tenant, on_time, datetime(2026, 1, 1), datetime(2026, 3, 1), baseline=True
    )
    await _update(owner_engine, tenant, on_time, datetime(2026, 2, 1), datetime(2026, 3, 1))
    await _update(
        owner_engine, tenant, single, datetime(2026, 1, 1), datetime(2026, 3, 1), baseline=True
    )
    assert await _late(client, _bearer(tenant, "admin")) == {"project_ids": [str(late)]}


async def test_late_projects_empty_company(
    client: httpx.AsyncClient, table_tenants: list[uuid.UUID]
) -> None:
    assert await _late(client, _bearer(table_tenants[0], "admin")) == {"project_ids": []}


async def test_late_projects_not_licensed(
    client: httpx.AsyncClient,
    table_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant = table_tenants[0]
    await _seed_late(owner_engine, tenant, await _project(tenant, "Late"))
    monkeypatch.setattr(state, "load_entitlements", _only("notices_claims"))
    assert await _late(client, _bearer(tenant, "admin")) == NOT_LICENSED


async def test_late_projects_other_tenant_hidden(
    client: httpx.AsyncClient, table_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    first, second = table_tenants
    await _seed_late(owner_engine, second, await _project(second, "Theirs"))
    mine = await _project(first, "Mine")
    await _seed_late(owner_engine, first, mine)
    assert await _late(client, _bearer(first, "admin")) == {"project_ids": [str(mine)]}
