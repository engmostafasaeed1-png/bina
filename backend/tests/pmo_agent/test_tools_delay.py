"""The PMO agent's delay root-cause chain."""

import json
import uuid
from datetime import datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.auth import CurrentUser
from app.pmo_agent.tools import run_tool
from app.pmo_agent.tools.base import PmoToolContext, ToolOutput
from tests.documents.conftest import oidc_patched, store, tenants
from tests.overview.seeding import add_import, add_mail, seed_project
from tests.overview.test_overview_api import client, own_tenants
from tests.overview.test_portfolio_table import table_tenants

__all__ = ["client", "oidc_patched", "own_tenants", "store", "table_tenants", "tenants"]

pytestmark = pytest.mark.usefixtures("app_engine_reset")

CLOSE = "SOURCE TEXT>>>"
LATEST = "(select id from schedule_updates where project_id = :p order by data_date desc limit 1)"


def _ctx(
    tenant: uuid.UUID,
    project: uuid.UUID,
    *,
    cost: bool = True,
    readable: frozenset[Any] = frozenset({"pmo", "notices_claims"}),
) -> PmoToolContext:
    user = CurrentUser(user_id="user-1", tenant_id=tenant, email="", roles=frozenset({"admin"}))
    return PmoToolContext(tenant, user, project, readable, cost)


def _head(out: ToolOutput) -> dict[str, Any]:
    head: dict[str, Any] = json.loads(out.content.split("\n")[0])
    return head


async def _seeded(owner: AsyncEngine, tenant: uuid.UUID) -> tuple[uuid.UUID, datetime]:
    today = datetime.now().date()
    project = await seed_project(owner, tenant, "Delay", today)
    return project, datetime.combine(today - timedelta(days=90), datetime.min.time())


async def _slip(
    owner: AsyncEngine, project: uuid.UUID, start: datetime, code: str, days: int
) -> None:
    """Make ``code`` critical on the latest update, finishing ``days`` after its baseline."""
    async with owner.begin() as conn:
        await conn.execute(
            text(
                "update schedule_activities set is_critical = true, early_finish = :f "
                f"where code = :c and update_id = {LATEST}"
            ),
            {"f": start + timedelta(days=150 + days), "c": code, "p": project},
        )


async def _unlinked(owner: AsyncEngine, project: uuid.UUID) -> None:
    """Drop the links the seed made, so a test starts from none."""
    async with owner.begin() as conn:
        await conn.execute(text("delete from pmo_links where project_id = :p"), {"p": project})


async def _chain(
    owner: AsyncEngine, tenant: uuid.UUID, project: uuid.UUID, start: datetime
) -> None:
    """A1 -> element C-10 -> record CR-7 -> mail M-3, all confirmed."""
    await _unlinked(owner, project)
    await _slip(owner, project, start, "A1", 12)
    import_id = await add_import(owner, tenant, project, "unifier")
    await add_mail(owner, tenant, project, "M-3", start.date())
    async with owner.begin() as conn:
        ids: dict[str, Any] = {}
        for name, sql in (
            (
                "e",
                "insert into cost_elements (tenant_id, project_id, erp_system, code, name) "
                "values (:t, :p, 'sap_s4hana', 'C-10', 'Piling') returning id",
            ),
            (
                "r",
                "insert into unifier_records (tenant_id, project_id, bp_type, category, "
                "record_number, title, status_raw, amount, currency, first_import_id, "
                "last_import_id) values (:t, :p, 'Change Order', 'change_order', 'CR-7', "
                "'Extra piles', 'Pending', 900, 'SAR', :i, :i) returning id",
            ),
            (
                "m",
                "select id from mail_items where project_id = :p and mail_number = 'M-3'",
            ),
        ):
            row = await conn.execute(text(sql), {"t": tenant, "p": project, "i": import_id})
            ids[name] = row.scalar_one()
        for kind, cols in (
            ("activity_cost_element", {"activity_code": "A1", "cost_element_id": ids["e"]}),
            (
                "unifier_cost_element",
                {"unifier_record_id": ids["r"], "cost_element_id": ids["e"]},
            ),
            ("mail_unifier", {"mail_id": ids["m"], "unifier_record_id": ids["r"]}),
        ):
            names = ", ".join(cols)
            binds = ", ".join(f":{k}" for k in cols)
            await conn.execute(
                text(
                    f"insert into pmo_links (tenant_id, project_id, kind, {names}, status, "
                    f"basis, confidence, decided_by, decided_at) values (:t, :p, :kind, {binds}, "
                    "'confirmed', 'code_match', 'high', 'u', now())"
                ),
                {"t": tenant, "p": project, "kind": kind, **cols},
            )


async def test_chain_walks_links(table_tenants: list[uuid.UUID], owner_engine: AsyncEngine) -> None:
    tenant = table_tenants[0]
    project, start = await _seeded(owner_engine, tenant)
    await _chain(owner_engine, tenant, project, start)
    ctx = _ctx(tenant, project)
    out = await run_tool(ctx, "explain_delay", {})
    assert not out.is_error and out.untrusted
    head = _head(out)
    first = head["drivers"][0]
    assert (first["id"], first["slip_days"]) == ("A:A1", 12)
    assert first["cost_elements"] == ["CE:C-10"]
    assert [r["id"] for r in head["records"]] == ["CR:CR-7"]
    assert head["records"][0]["open"] is True and head["records"][0]["amount"] == "900.0000"
    assert [m["id"] for m in head["mail"]] == ["M:M-3"]
    assert head["mail"][0]["awaiting_reply"] is True
    assert {"A:A1", "CE:C-10", "CR:CR-7", "M:M-3"} <= set(ctx.refs)
    assert ctx.refs["M:M-3"].href.startswith(f"/projects/{project}/correspondence/")
    assert ctx.refs["CR:CR-7"].href.endswith("change-records?record=CR-7")
    assert head["finish"]["days_late"] == 30 and head["gaps"] == []
    assert "Extra piles" not in out.content.split("\n")[0]
    assert "CR:CR-7: [Pending] Extra piles" in out.content
    assert out.content.endswith(CLOSE)
    visual = ctx.visuals[0]
    assert visual.kind == "chain"
    assert visual.data["drivers"][0] == {
        "id": "A:A1",
        "slip_days": 12,
        "elements": ["CE:C-10"],
        "records": ["CR:CR-7"],
        "mail": ["M:M-3"],
    }


async def test_cost_hidden_omits_money(
    table_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = table_tenants[0]
    project, start = await _seeded(owner_engine, tenant)
    await _chain(owner_engine, tenant, project, start)
    out = await run_tool(_ctx(tenant, project, cost=False), "explain_delay", {})
    head = _head(out)
    record = head["records"][0]
    assert "amount" not in record and "currency" not in record
    assert "approved_amount" not in record
    assert head["gaps"] == ["cost_not_permitted"]


async def test_no_links_gap(table_tenants: list[uuid.UUID], owner_engine: AsyncEngine) -> None:
    tenant = table_tenants[0]
    project, start = await _seeded(owner_engine, tenant)
    await _unlinked(owner_engine, project)
    await _slip(owner_engine, project, start, "A2", 5)
    head = _head(await run_tool(_ctx(tenant, project), "explain_delay", {}))
    assert [(d["id"], d["slip_days"]) for d in head["drivers"]] == [("A:A2", 5)]
    assert head["drivers"][0]["cost_elements"] == []
    assert "no_links" in head["gaps"]
    assert head["records"] == [] and head["mail"] == []


async def test_unmatched_codes_counted(
    table_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = table_tenants[0]
    project, start = await _seeded(owner_engine, tenant)
    await _slip(owner_engine, project, start, "A2", 5)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "insert into schedule_activities (tenant_id, update_id, source_id, code, name, "
                "status, is_critical, early_finish) select :t, id, 'NEW', 'NEW', 'New', "
                "'not_started', true, :f from schedule_updates where project_id = :p "
                "order by data_date desc limit 1"
            ),
            {"t": tenant, "p": project, "f": start + timedelta(days=170)},
        )
    head = _head(await run_tool(_ctx(tenant, project), "explain_delay", {}))
    assert "codes_unmatched:1" in head["gaps"]
    by_id = {d["id"]: d["slip_days"] for d in head["drivers"]}
    assert by_id == {"A:A2": 5, "A:NEW": None}
    assert [d["id"] for d in head["drivers"]][0] == "A:A2"


async def test_notices_marked_not_linked(
    table_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = table_tenants[0]
    project, start = await _seeded(owner_engine, tenant)
    await _slip(owner_engine, project, start, "A2", 5)
    ctx = _ctx(tenant, project)
    head = _head(await run_tool(ctx, "explain_delay", {}))
    rows = head["notices_on_project"]
    assert [(r["id"], r["relation"]) for r in rows] == [("N1", "on_project_not_linked")]
    assert rows[0]["days_left"] == 9
    assert "/deadlines?clock=" in ctx.refs["N1"].href
    hidden = _ctx(tenant, project, readable=frozenset({"pmo"}))
    head = _head(await run_tool(hidden, "explain_delay", {}))
    assert "notices_on_project" not in head


async def test_no_schedule(table_tenants: list[uuid.UUID], owner_engine: AsyncEngine) -> None:
    tenant = table_tenants[0]
    async with owner_engine.begin() as conn:
        project = uuid.uuid4()
        await conn.execute(
            text(
                "insert into projects (id, tenant_id, name, code, created_by) "
                "values (:p, :t, 'Empty', 'EMP', 'u')"
            ),
            {"p": project, "t": tenant},
        )
    head = _head(await run_tool(_ctx(tenant, project), "explain_delay", {}))
    assert head["drivers"] == [] and "no_schedule" in head["gaps"]
    assert head["finish"] == {"latest": None, "baseline": None, "days_late": None}


async def test_no_baseline_gap(table_tenants: list[uuid.UUID], owner_engine: AsyncEngine) -> None:
    tenant = table_tenants[0]
    project, start = await _seeded(owner_engine, tenant)
    await _slip(owner_engine, project, start, "A2", 5)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update schedule_updates set is_baseline = false where project_id = :p"),
            {"p": project},
        )
    head = _head(await run_tool(_ctx(tenant, project), "explain_delay", {}))
    assert "no_baseline" in head["gaps"]
    assert head["drivers"][0]["slip_days"] is None
    assert head["finish"]["baseline"] is None


async def test_many_linked_records_keep_gaps(
    table_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = table_tenants[0]
    project, start = await _seeded(owner_engine, tenant)
    await _chain(owner_engine, tenant, project, start)
    import_id = await add_import(owner_engine, tenant, project, "unifier")
    async with owner_engine.begin() as conn:
        element = (
            await conn.execute(
                text("select id from cost_elements where project_id = :p and code = 'C-10'"),
                {"p": project},
            )
        ).scalar_one()
        for n in range(60):
            record = (
                await conn.execute(
                    text(
                        "insert into unifier_records (tenant_id, project_id, bp_type, category, "
                        "record_number, title, status_raw, first_import_id, last_import_id) "
                        "values (:t, :p, 'Change Order', 'change_order', :n, :title, 'Pending', "
                        ":i, :i) returning id"
                    ),
                    {
                        "t": tenant,
                        "p": project,
                        "n": f"BULK-{n:03d}",
                        "i": import_id,
                        "title": "long title " * 30,
                    },
                )  # fmt: skip
            ).scalar_one()
            await conn.execute(
                text(
                    "insert into pmo_links (tenant_id, project_id, kind, unifier_record_id, "
                    "cost_element_id, status, basis, confidence, decided_by, decided_at) values "
                    "(:t, :p, 'unifier_cost_element', :r, :e, 'confirmed', 'code_match', 'high', "
                    "'u', now())"
                ),
                {"t": tenant, "p": project, "r": record, "e": element},
            )
    ctx = _ctx(tenant, project)
    out = await run_tool(ctx, "explain_delay", {})
    assert len(out.content) <= 4000
    head = _head(out)
    assert head["gaps"] == [] and head["finish"]["days_late"] == 30
    assert len(head["records"]) <= 8 and "notices_on_project" in head
    chain = ctx.visuals[0].data["drivers"][0]
    assert all(i in ctx.refs for i in chain["records"] + chain["mail"] + chain["elements"])
