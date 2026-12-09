"""The helpers the PMO agent's tools reuse from the routes: same answers as the routes give."""

import uuid
from datetime import datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.auth import CurrentUser
from app.db import tenant_session
from app.overview.api import portfolio_rows, project_overview, readable_modules_of
from app.pmo.schedule import activities, baseline_dates
from app.roles import sees_cost
from tests.documents.conftest import oidc_patched, store, tenants
from tests.overview.seeding import seed_project
from tests.overview.test_overview_api import _bearer, client, own_tenants
from tests.overview.test_portfolio_table import table_tenants

__all__ = ["client", "oidc_patched", "own_tenants", "store", "table_tenants", "tenants"]

pytestmark = pytest.mark.usefixtures("app_engine_reset")


async def _seeded(owner: AsyncEngine, tenant: uuid.UUID) -> tuple[uuid.UUID, datetime]:
    today = datetime.now().date()
    project = await seed_project(owner, tenant, "Helpers", today)
    start = datetime.combine(today - timedelta(days=90), datetime.min.time())
    return project, start


async def _latest_update(owner: AsyncEngine, project: uuid.UUID) -> uuid.UUID:
    async with owner.connect() as conn:
        found = await conn.execute(
            text("select id from schedule_updates where project_id = :p order by data_date desc"),
            {"p": project},
        )
        latest = found.scalars().first()
        assert isinstance(latest, uuid.UUID)
        return latest


async def test_project_overview_equals_the_route(
    client: httpx.AsyncClient, table_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = table_tenants[0]
    project, _ = await _seeded(owner_engine, tenant)
    headers = _bearer(tenant, "admin")
    routed = (await client.get(f"/projects/{project}/overview", headers=headers)).json()
    user = CurrentUser(user_id="user-1", tenant_id=tenant, email="", roles=frozenset({"admin"}))
    async with tenant_session(tenant) as session:
        readable = await readable_modules_of(session, tenant)
        assert {"pmo", "notices_claims"} <= readable
        built = await project_overview(session, tenant, project, readable, sees_cost(user))
        rows = await portfolio_rows(session, user, readable)
    assert built.model_dump(mode="json") == routed
    table = (await client.get("/overview/portfolio/table", headers=headers)).json()
    assert [r.model_dump(mode="json") for r in rows] == table


async def test_activities_critical_only_matches_the_critical_path(
    client: httpx.AsyncClient, table_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = table_tenants[0]
    project, _ = await _seeded(owner_engine, tenant)
    update = await _latest_update(owner_engine, project)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "update schedule_activities set is_critical = true where update_id = :u "
                "and code = 'A2'"
            ),
            {"u": update},
        )
        await conn.execute(
            text(
                "update schedule_activities set driving_path = true where update_id = :u "
                "and code = 'A3'"
            ),
            {"u": update},
        )
    routed: dict[str, Any] = (
        await client.get(
            f"/projects/{project}/pmo/schedule/critical-path", headers=_bearer(tenant, "admin")
        )
    ).json()
    async with tenant_session(tenant) as session:
        found, total = await activities(session, update, critical_only=True)
        only_a1, one = await activities(session, update, codes=["A1"])
        paged, everything = await activities(session, update, limit=2, offset=1)
    codes = [a.code for a in found]
    assert codes == [a["code"] for a in routed["activities"]]
    assert set(codes) == {"A2", "A3"} and total == 2
    assert [a.code for a in only_a1] == ["A1"] and one == 1
    assert len(paged) == 2 and everything == 3


async def test_baseline_dates_of_a_seeded_code(
    table_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = table_tenants[0]
    project, start = await _seeded(owner_engine, tenant)
    async with owner_engine.connect() as conn:
        baseline = (
            await conn.execute(
                text("select id from schedule_updates where project_id = :p and is_baseline"),
                {"p": project},
            )
        ).scalar_one()
    async with tenant_session(tenant) as session:
        dates = await baseline_dates(session, baseline, ["A1", "nope"])
    assert dates == {"A1": (start, start + timedelta(days=150))}


async def test_q_treats_percent_and_underscore_literally(
    client: httpx.AsyncClient, table_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = table_tenants[0]
    project, _ = await _seeded(owner_engine, tenant)
    update = await _latest_update(owner_engine, project)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "update schedule_activities set code = 'A_1' where update_id = :u and code = 'A1'"
            ),
            {"u": update},
        )
        await conn.execute(
            text(
                "update schedule_activities set code = 'AB1' where update_id = :u and code = 'A2'"
            ),
            {"u": update},
        )
    async with tenant_session(tenant) as session:
        found, total = await activities(session, update, q="A_1")
        percent, none = await activities(session, update, q="%")
    assert [a.code for a in found] == ["A_1"] and total == 1
    assert percent == [] and none == 0
    routed = await client.get(
        f"/pmo/schedule-updates/{update}/activities",
        headers=_bearer(tenant, "admin"),
        params={"q": "A_1"},
    )
    assert [a["code"] for a in routed.json()["items"]] == ["A_1"]
