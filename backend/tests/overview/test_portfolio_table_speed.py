"""The portfolio table stays quick with 20 projects: its time and its SQL statements. (The
statement-count guard the normal suite runs is ``test_portfolio_table_statements.py``.)"""

import statistics
import uuid

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.documents.conftest import oidc_patched, store, tenants
from tests.overview.table_queries import (
    STATEMENTS_FIXED,
    get_table,
    seed_projects,
    statements,
    statements_per_request,
)
from tests.overview.test_overview_api import (
    _bearer,
    client,
    demo_company,
    own_tenants,
)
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

pytestmark = [pytest.mark.slow, pytest.mark.usefixtures("app_engine_reset")]

PROJECTS = 20
FEW = 4
MEDIAN_BUDGET_SECONDS = 0.3
# The most any one more project may add to a request's statements.
STATEMENTS_PER_PROJECT = 1


async def test_portfolio_table_is_quick_and_reads_once_per_request(
    client: httpx.AsyncClient, table_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = table_tenants[0]
    admin = _bearer(tenant, "admin")
    today = await seed_projects(client, owner_engine, tenant, admin, range(FEW))
    few = await statements_per_request(client, admin)
    await seed_projects(client, owner_engine, tenant, admin, range(FEW, PROJECTS), today)

    await get_table(client, admin)  # warm
    with statements() as many:
        timings = []
        for _ in range(3):
            elapsed, rows = await get_table(client, admin)
            timings.append(elapsed)
    per_request = len(many) // 3
    median = statistics.median(timings)
    print(
        f"portfolio table, {PROJECTS} projects: median {median * 1000:.0f} ms "
        f"({[round(t * 1000) for t in timings]}); statements {few} for {FEW} projects, "
        f"{per_request} for {PROJECTS}"
    )
    assert len(rows) == PROJECTS
    assert all(r["spi"] is not None and r["waiting"]["mail"] == 3 for r in rows), rows[0]
    assert median < MEDIAN_BUDGET_SECONDS, f"median {median:.3f} s over {timings}"
    assert per_request <= STATEMENTS_FIXED + STATEMENTS_PER_PROJECT * PROJECTS, per_request
    assert per_request - few <= STATEMENTS_PER_PROJECT * (PROJECTS - FEW), (
        few,
        per_request,
    )
    for row in rows[:: PROJECTS // 4]:  # the figures are the per-project overview's own
        body = (await client.get(f"/projects/{row['project_id']}/overview", headers=admin)).json()
        assert row["spi"] == body["earned_value"]["spi"] is not None
        assert row["cpi"] == body["earned_value"]["cpi"] is not None
        assert row["waiting"]["mail"] == body["correspondence"]["awaiting_reply"] == 3
        assert row["waiting"]["deadlines"] == (
            body["deadlines"]["overdue"] + body["deadlines"]["d30"]
        )
        records = body["change_records"]
        assert row["waiting"]["change_records"] == (
            sum(s["count"] for s in records["by_status"]) - records["approved"]
        )
        assert row["theirs_received"] == body["watching"]["received"]
