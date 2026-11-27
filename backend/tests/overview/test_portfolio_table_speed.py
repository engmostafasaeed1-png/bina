"""The portfolio table stays quick with 20 projects: its time and its SQL statements."""

import statistics
import time
import uuid
from datetime import date, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import event, text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import get_engine
from tests.documents.conftest import oidc_patched, store, tenants
from tests.overview.test_overview_api import (
    _bearer,
    _project,
    client,
    demo_company,
    own_tenants,
)
from tests.overview.test_portfolio_table import _clock, _mail, table_tenants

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


async def _seed_project(owner: AsyncEngine, tenant: uuid.UUID, name: str, today: date) -> uuid.UUID:
    """One project with a baseline and two later updates, linked cost, mail, change records and
    two running clocks (one of ours, one of theirs)."""
    project = await _project(tenant, name)
    async with owner.begin() as conn:

        async def one(sql: str, **params: Any) -> Any:
            result = await conn.execute(text(sql), {"t": tenant, "p": project, **params})
            return result.scalar_one()

        async def imported(kind: str) -> uuid.UUID:
            made: uuid.UUID = await one(
                "insert into pmo_imports (tenant_id, project_id, source_kind, status, created_by, "
                "finished_at) values (:t, :p, :k, 'done', 'u', now()) returning id",
                k=kind,
            )
            return made

        p6 = await imported("p6_xer")
        unifier = await imported("unifier")
        erp = await imported("erp")
        await conn.execute(
            text(
                "insert into pmo_projects (tenant_id, project_id, currency, erp_system, "
                "updated_by) values (:t, :p, 'SAR', 'sap_s4hana', 'u')"
            ),
            {"t": tenant, "p": project},
        )
        start = datetime.combine(today - timedelta(days=90), datetime.min.time())
        for n in range(3):
            update = await one(
                "insert into schedule_updates (id, tenant_id, project_id, import_id, "
                "p6_project_code, p6_project_name, data_date, finish_date, is_baseline, "
                "critical_rule, critical_float_hours) values (gen_random_uuid(), :t, :p, :i, "
                "'TWR', 'Tower', :d, :f, :b, 'total_float', 0) returning id",
                i=p6,
                d=start + timedelta(days=30 * n),
                f=start + timedelta(days=200 + 15 * n),
                b=n == 0,
            )
            for code, pct in (("A1", 100), ("A2", 40 + 10 * n), ("A3", 0)):
                await conn.execute(
                    text(
                        "insert into schedule_activities (tenant_id, update_id, source_id, code, "
                        "name, status, is_critical, original_duration_hours, percent_complete, "
                        "target_start, target_finish) values (:t, :u, :c, :c, :c, :s, false, 80, "
                        ":pc, :ts, :tf)"
                    ),
                    {
                        "t": tenant,
                        "u": update,
                        "c": code,
                        "s": "complete" if pct == 100 else "in_progress",
                        "pc": pct,
                        "ts": start,
                        "tf": start + timedelta(days=150),
                    },
                )
                await conn.execute(
                    text(
                        "insert into schedule_assignments (tenant_id, update_id, "
                        "activity_source_id, target_cost) values (:t, :u, :c, 500)"
                    ),
                    {"t": tenant, "u": update, "c": code},
                )
        snapshot = await one(
            "insert into cost_snapshots (tenant_id, project_id, import_id, erp_system, kind, "
            "as_of) values (:t, :p, :i, 'sap_s4hana', 'budget', :d) returning id",
            i=erp,
            d=today,
        )
        line_set = await one(
            "insert into cost_line_sets (tenant_id, project_id, import_id, erp_system, mode, "
            "kinds) values (:t, :p, :i, 'sap_s4hana', 'key', array['actual_cost']) returning id",
            i=erp,
        )
        for code in ("A1", "A2", "A3"):
            element = await one(
                "insert into cost_elements (tenant_id, project_id, erp_system, code) "
                "values (:t, :p, 'sap_s4hana', :c) returning id",
                c=f"E-{code}",
            )
            await conn.execute(
                text(
                    "insert into cost_snapshot_lines (tenant_id, project_id, snapshot_id, "
                    "cost_element_id, amount_project, project_currency) "
                    "values (:t, :p, :s, :e, 1000, 'SAR')"
                ),
                {"t": tenant, "p": project, "s": snapshot, "e": element},
            )
            await conn.execute(
                text(
                    "insert into cost_lines (tenant_id, project_id, set_id, erp_system, kind, "
                    "row_hash, cost_element_id, posting_date, amount_project, project_currency) "
                    "values (:t, :p, :s, 'sap_s4hana', 'actual_cost', :h, :e, :d, 300, 'SAR')"
                ),
                {
                    "t": tenant,
                    "p": project,
                    "s": line_set,
                    "e": element,
                    "h": f"{project}-{code}",
                    "d": today - timedelta(days=60),
                },
            )
            for status in ("confirmed", "proposed"):
                await conn.execute(
                    text(
                        "insert into pmo_links (tenant_id, project_id, kind, activity_code, "
                        "cost_element_id, status, basis, confidence, decided_by, decided_at) "
                        "values (:t, :p, 'activity_cost_element', :a, :e, :s, 'code_match', "
                        "'high', "
                        "case when :s = 'confirmed' then 'u' end, "
                        "case when :s = 'confirmed' then now() end)"
                    ),
                    {
                        "t": tenant,
                        "p": project,
                        "a": code if status == "confirmed" else f"X-{code}",
                        "e": element,
                        "s": status,
                    },
                )
        for n in range(4):
            await conn.execute(
                text(
                    "insert into unifier_records (tenant_id, project_id, bp_type, category, "
                    "record_number, status_raw, approved_amount, currency, first_import_id, "
                    "last_import_id) values (:t, :p, 'Change Order', 'change_order', :n, :s, "
                    "100, 'SAR', :i, :i)"
                ),
                {
                    "t": tenant,
                    "p": project,
                    "n": f"CO-{n}",
                    "s": "Approved" if n % 2 else "Pending",
                    "i": unifier,
                },
            )
    for n in range(3):
        await _mail(owner, tenant, project, f"M-{n}", today + timedelta(days=3 + n))
    await _clock(owner, tenant, project, today + timedelta(days=4 + len(name)))
    await _clock(owner, tenant, project, today - timedelta(days=2), owed_by="other_side")
    return project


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
    first = await _seed_project(owner_engine, tenant, "P-00", date.today())
    today = date.fromisoformat(
        (await client.get(f"/projects/{first}/overview", headers=admin)).json()["as_of"]
    )
    for n in range(1, FEW):
        await _seed_project(owner_engine, tenant, f"P-{n:02d}", today)
    engine = get_engine()
    few, listener = _listen(engine)
    try:
        await _timed(client, admin)
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", listener)
    for n in range(FEW, PROJECTS):
        await _seed_project(owner_engine, tenant, f"P-{n:02d}", today)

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
