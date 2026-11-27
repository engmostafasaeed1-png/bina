"""The portfolio table stays quick with 20 projects: its time and its SQL statements."""

import statistics
import time
import uuid
from datetime import date
from typing import Any

import httpx
import pytest
from sqlalchemy import event
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import get_engine
from tests.documents.conftest import oidc_patched, store, tenants
from tests.overview.seeding import seed_project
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

TABLE = "/overview/portfolio/table"
PROJECTS = 20
FEW = 4
MEDIAN_BUDGET_SECONDS = 0.3
# What one request costs whatever the number of projects (licence, settings, today, the
# per-company reads), and the most any one more project may add.
STATEMENTS_FIXED = 30
STATEMENTS_PER_PROJECT = 1


def _listen(engine: AsyncEngine) -> tuple[list[str], Any]:
    seen: list[str] = []

    def before(conn: Connection, cursor: Any, statement: str, *args: Any) -> None:
        seen.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", before)
    return seen, before


async def _timed(client: httpx.AsyncClient, headers: dict[str, str]) -> tuple[float, list[Any]]:
    started = time.perf_counter()
    response = await client.get(TABLE, headers=headers)
    elapsed = time.perf_counter() - started
    assert response.status_code == 200, response.text
    rows: list[Any] = response.json()
    return elapsed, rows


async def test_portfolio_table_is_quick_and_reads_once_per_request(
    client: httpx.AsyncClient, table_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = table_tenants[0]
    admin = _bearer(tenant, "admin")
    first = await seed_project(owner_engine, tenant, "P-00", date.today())
    today = date.fromisoformat(
        (await client.get(f"/projects/{first}/overview", headers=admin)).json()["as_of"]
    )
    for n in range(1, FEW):
        await seed_project(owner_engine, tenant, f"P-{n:02d}", today)
    engine = get_engine()
    await _timed(client, admin)  # warm
    few, listener = _listen(engine)
    try:
        await _timed(client, admin)
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", listener)
    for n in range(FEW, PROJECTS):
        await seed_project(owner_engine, tenant, f"P-{n:02d}", today)

    many, listener = _listen(engine)
    try:
        await _timed(client, admin)  # warm
        many.clear()
        timings = []
        for _ in range(3):
            elapsed, rows = await _timed(client, admin)
            timings.append(elapsed)
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", listener)
    per_request = len(many) // 3
    median = statistics.median(timings)
    print(
        f"portfolio table, {PROJECTS} projects: median {median * 1000:.0f} ms "
        f"({[round(t * 1000) for t in timings]}); statements {len(few)} for {FEW} projects, "
        f"{per_request} for {PROJECTS}"
    )
    assert len(rows) == PROJECTS
    assert all(r["spi"] is not None and r["waiting"]["mail"] == 3 for r in rows), rows[0]
    assert median < MEDIAN_BUDGET_SECONDS, f"median {median:.3f} s over {timings}"
    assert per_request <= STATEMENTS_FIXED + STATEMENTS_PER_PROJECT * PROJECTS, per_request
    assert per_request - len(few) <= STATEMENTS_PER_PROJECT * (PROJECTS - FEW), (
        len(few),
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
