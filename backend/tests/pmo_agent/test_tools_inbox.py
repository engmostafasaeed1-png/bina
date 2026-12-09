"""The PMO agent's decision inbox and portfolio tools."""

import json
import uuid
from datetime import date, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.auth import CurrentUser
from app.pmo_agent.tools import run_tool
from app.pmo_agent.tools.base import PmoToolContext, ToolOutput
from tests.documents.conftest import oidc_patched, store, tenants
from tests.overview.seeding import add_clock, add_import, add_mail, add_project
from tests.overview.test_overview_api import client, own_tenants
from tests.overview.test_portfolio_table import _update, table_tenants

__all__ = ["client", "oidc_patched", "own_tenants", "store", "table_tenants", "tenants"]

pytestmark = pytest.mark.usefixtures("app_engine_reset")

BOTH: frozenset[Any] = frozenset({"pmo", "notices_claims"})


def _ctx(
    tenant: uuid.UUID,
    project: uuid.UUID | None,
    *,
    cost: bool = True,
    readable: frozenset[Any] = BOTH,
) -> PmoToolContext:
    role = "admin" if cost else "viewer"
    user = CurrentUser(user_id="user-1", tenant_id=tenant, email="", roles=frozenset({role}))
    return PmoToolContext(tenant, user, project, readable, cost)


def _head(out: ToolOutput) -> dict[str, Any]:
    head: dict[str, Any] = json.loads(out.content.split("\n")[0])
    return head


async def _record(
    owner: AsyncEngine, tenant: uuid.UUID, project: uuid.UUID, number: str, due: date, amount: int
) -> None:
    import_id = await add_import(owner, tenant, project, "unifier")
    async with owner.begin() as conn:
        await conn.execute(
            text(
                "insert into unifier_records (tenant_id, project_id, bp_type, category, "
                "record_number, title, status_raw, amount, currency, due_on, first_import_id, "
                "last_import_id) values (:t, :p, 'Change Order', 'change_order', :n, "
                "'Extra piles', 'Pending', :a, 'SAR', :d, :i, :i)"
            ),
            {"t": tenant, "p": project, "n": number, "a": amount, "d": due, "i": import_id},
        )


async def _proposed_duty(owner: AsyncEngine, tenant: uuid.UUID, project: uuid.UUID) -> None:
    contract, register, duty = (uuid.uuid4() for _ in range(3))
    async with owner.begin() as conn:
        await conn.execute(
            text(
                "insert into contracts (id, tenant_id, project_id, title, form, "
                "governing_language, governing_law, is_main) "
                "values (:c, :t, :p, 'Works', 'fidic_2017_red', 'en', 'SA', false)"
            ),
            {"c": contract, "t": tenant, "p": project},
        )
        await conn.execute(
            text(
                "insert into registers (id, tenant_id, contract_id, version, status) "
                "values (:r, :t, :c, 1, 'ready')"
            ),
            {"r": register, "t": tenant, "c": contract},
        )
        await conn.execute(
            text(
                "insert into notice_duties (id, tenant_id, register_id, contract_id, clause_ref, "
                "title, kind, period_value, period_unit, source_role, citations, status) values "
                "(:d, :t, :r, :c, '20.1', 'Give notice of claim', 'notice_to_send', 28, "
                "'calendar_days', 'general_conditions', cast(:cit as jsonb), 'proposed')"
            ),
            {
                "d": duty,
                "t": tenant,
                "r": register,
                "c": contract,
                "cit": json.dumps(
                    [
                        {
                            "document_id": str(uuid.uuid4()),
                            "document_title": "GC",
                            "start_page": 1,
                            "end_page": 1,
                            "cited_text": "Synthetic.",
                        }
                    ]
                ),
            },
        )


async def _inbox_project(owner: AsyncEngine, tenant: uuid.UUID) -> uuid.UUID:
    today = datetime.now().date()
    project = await add_project(owner, tenant, "Inbox")
    await add_clock(owner, tenant, project, today - timedelta(days=2))
    await _record(owner, tenant, project, "CR-9", today + timedelta(days=3), 500)
    await add_mail(owner, tenant, project, "M-5", today + timedelta(days=1))
    await _proposed_duty(owner, tenant, project)
    return project


async def test_inbox_order(table_tenants: list[uuid.UUID], owner_engine: AsyncEngine) -> None:
    tenant = table_tenants[0]
    project = await _inbox_project(owner_engine, tenant)
    ctx = _ctx(tenant, project)
    out = await run_tool(ctx, "get_decision_inbox", {})
    assert not out.is_error and out.untrusted
    head = _head(out)
    assert [i["kind"] for i in head["items"]] == [
        "our_clock",
        "reply_mail",
        "change_record",
        "confirm_duty",
    ]
    clock, mail, record, duty = head["items"]
    assert (clock["days_left"], mail["days_left"], record["days_left"]) == (-2, 1, 3)
    assert duty["days_left"] is None
    assert (record["id"], record["amount"], record["currency"]) == ("CR:CR-9", "500.0000", "SAR")
    assert "project" not in clock and head["gaps"] == []
    assert ctx.refs[clock["id"]].href.startswith(f"/projects/{project}/deadlines?clock=")
    assert ctx.refs[duty["id"]].href == f"/projects/{project}/contract"
    assert "Extra piles" not in out.content.split("\n")[0]
    assert "CR:CR-9: [Pending] Extra piles" in out.content
    assert "Give notice of claim" in out.content
    assert ctx.visuals[-1].kind == "table"


async def test_inbox_without_notices_licence(
    table_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = table_tenants[0]
    project = await _inbox_project(owner_engine, tenant)
    ctx = _ctx(tenant, project, readable=frozenset({"pmo"}))
    head = _head(await run_tool(ctx, "get_decision_inbox", {}))
    assert [i["kind"] for i in head["items"]] == ["reply_mail", "change_record"]
    assert "notices_not_licensed" in head["gaps"]


async def test_inbox_hides_money_for_viewer(
    table_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = table_tenants[0]
    project = await _inbox_project(owner_engine, tenant)
    head = _head(await run_tool(_ctx(tenant, project, cost=False), "get_decision_inbox", {}))
    assert all("amount" not in i and "currency" not in i for i in head["items"])
    assert "cost_not_permitted" in head["gaps"]


async def test_inbox_portfolio_covers_all_projects(
    table_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = table_tenants[0]
    today = datetime.now().date()
    first = await add_project(owner_engine, tenant, "Alpha")
    second = await add_project(owner_engine, tenant, "Beta")
    await add_mail(owner_engine, tenant, first, "M-1", today + timedelta(days=5))
    await add_mail(owner_engine, tenant, second, "M-1", today + timedelta(days=2))
    async with owner_engine.begin() as conn:
        element = (
            await conn.execute(
                text(
                    "insert into cost_elements (tenant_id, project_id, erp_system, code) "
                    "values (:t, :p, 'sap_s4hana', 'C-1') returning id"
                ),
                {"t": tenant, "p": first},
            )
        ).scalar_one()
        for code in ("X1", "X2"):
            await conn.execute(
                text(
                    "insert into pmo_links (tenant_id, project_id, kind, activity_code, "
                    "cost_element_id, status, basis, confidence) values (:t, :p, "
                    "'activity_cost_element', :a, :e, 'proposed', 'code_match', 'high')"
                ),
                {"t": tenant, "p": first, "a": code, "e": element},
            )
    ctx = _ctx(tenant, None)
    out = await run_tool(ctx, "get_decision_inbox", {})
    head = _head(out)
    assert [(i["id"], i["project"], i.get("days_left")) for i in head["items"]] == [
        ("M:M-1", "P1", 2),
        ("M:M-1@P2", "P2", 5),
        ("LP2", "P2", None),
    ]
    assert head["items"][2]["count"] == 2 and "days_left" not in head["items"][2]
    assert ctx.refs["LP2"].href == f"/projects/{first}/imports?tab=links"
    assert "P1: Beta" in out.content and "P2: Alpha" in out.content
    assert ctx.refs["P1"].href == f"/projects/{second}/overview"
    assert ctx.refs["M:M-1"].href != ctx.refs["M:M-1@P2"].href


async def test_portfolio_sort_days_late(
    table_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = table_tenants[0]
    three = await add_project(owner_engine, tenant, "Three")
    ten = await add_project(owner_engine, tenant, "Ten")
    base = datetime(2026, 3, 1)
    for project, late in ((three, 3), (ten, 10)):
        await _update(owner_engine, tenant, project, datetime(2026, 1, 1), base, baseline=True)
        await _update(
            owner_engine, tenant, project, datetime(2026, 2, 1), base + timedelta(days=late)
        )
    ctx = _ctx(tenant, None)
    out = await run_tool(ctx, "get_portfolio", {"sort": "days_late"})
    head = _head(out)
    assert [(p["id"], p["days_late"]) for p in head["projects"]] == [("P1", 10), ("P2", 3)]
    assert "P1: Ten" in out.content and head["total"] == 2
    assert ctx.refs["P1"].href == f"/projects/{ten}/overview"
    assert ctx.visuals[-1].kind == "table"


async def test_portfolio_cpi_filter_not_permitted_for_viewer(
    table_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = table_tenants[0]
    await add_project(owner_engine, tenant, "Only")
    ctx = _ctx(tenant, None, cost=False)
    refused = await run_tool(ctx, "get_portfolio", {"filter_cpi_below": 1})
    assert refused.is_error and "not_permitted" in refused.content
    by_cpi = await run_tool(ctx, "get_portfolio", {"sort": "cpi"})
    assert by_cpi.is_error and "not_permitted" in by_cpi.content
    plain = _head(await run_tool(ctx, "get_portfolio", {}))
    assert plain["projects"][0]["cpi"] == "not_permitted"
    assert "cost_not_permitted" in plain["gaps"]
