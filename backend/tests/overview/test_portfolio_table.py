"""The portfolio table: one row per project, its figures the per-project overview's own."""

import uuid
from collections.abc import AsyncIterator
from datetime import date, datetime, timedelta
from typing import Any

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.licensing import state
from tests.documents.conftest import oidc_patched, store, tenants
from tests.overview.seeding import add_clock as _clock
from tests.overview.seeding import add_import as _import
from tests.overview.seeding import add_mail as _mail
from tests.overview.test_overview_api import (
    NOT_LICENSED,
    NOT_PERMITTED,
    USERS,
    _bearer,
    _only,
    _project,
    _project_ids,
    client,
    demo_company,
    own_tenants,
)

__all__ = ["client", "demo_company", "oidc_patched", "own_tenants", "store", "tenants"]

pytestmark = pytest.mark.usefixtures("app_engine_reset")

TABLE = "/overview/portfolio/table"


async def _rows(client: httpx.AsyncClient, headers: dict[str, str]) -> list[dict[str, Any]]:
    response = await client.get(TABLE, headers=headers)
    assert response.status_code == 200, response.text
    rows: list[dict[str, Any]] = response.json()
    return rows


async def _today(client: httpx.AsyncClient, headers: dict[str, str], project: uuid.UUID) -> date:
    """The company's day, as the project overview counts the deadlines on."""
    body = (await client.get(f"/projects/{project}/overview", headers=headers)).json()
    return date.fromisoformat(body["as_of"])


@pytest_asyncio.fixture
async def table_tenants(
    own_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> AsyncIterator[list[uuid.UUID]]:
    """``own_tenants``, and the notices rows ``_clock`` makes go before their projects do."""
    yield own_tenants
    async with owner_engine.begin() as conn:
        for table in ("clocks", "possible_events", "notice_duties", "registers", "contracts"):
            await conn.execute(
                text(f"delete from {table} where tenant_id = any(:ids)"), {"ids": own_tenants}
            )


# --- hand-made rows ------------------------------------------------------------------------


async def _update(
    owner: AsyncEngine,
    tenant: uuid.UUID,
    project: uuid.UUID,
    data_date: datetime,
    finish: datetime,
    *,
    baseline: bool = False,
) -> None:
    import_id = await _import(owner, tenant, project, "p6_xer")
    async with owner.begin() as conn:
        await conn.execute(
            text(
                "insert into schedule_updates (tenant_id, project_id, import_id, "
                "p6_project_code, p6_project_name, data_date, finish_date, is_baseline, "
                "critical_rule, critical_float_hours) values (:t, :p, :i, 'TWR', 'Tower', :d, "
                ":f, :b, 'total_float', 0)"
            ),
            {"t": tenant, "p": project, "i": import_id, "d": data_date, "f": finish, "b": baseline},
        )


def _by_name(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {r["name"]: r for r in rows}


# --- the tests -----------------------------------------------------------------------------


async def test_table_matches_project_overview(
    demo_company: uuid.UUID, client: httpx.AsyncClient, owner_engine: AsyncEngine
) -> None:
    tenant = demo_company
    admin = _bearer(tenant, "admin", sub=USERS.admin)
    projects = await _project_ids(owner_engine, tenant)
    rows = {r["project_id"]: r for r in await _rows(client, admin)}
    assert set(rows) == {str(p) for p in projects.values()}
    for project in projects.values():
        body = (await client.get(f"/projects/{project}/overview", headers=admin)).json()
        row = rows[str(project)]
        assert row["contract_role"] == body["contract_role"]
        assert row["name"] == body["name"]
        assert row["code"]
        assert row["spi"] == body["earned_value"]["spi"]
        assert row["cpi"] == body["earned_value"]["cpi"]
        assert row["theirs_received"] == body["watching"]["received"]
        waiting = row["waiting"]
        assert waiting["mail"] == body["correspondence"]["awaiting_reply"]
        records = body["change_records"]
        assert waiting["change_records"] == (
            sum(s["count"] for s in records["by_status"]) - records["approved"]
        )
        assert waiting["deadlines"] == body["deadlines"]["overdue"] + body["deadlines"]["d30"]
    contractor = rows[str(projects["contractor"])]
    assert contractor["spi"] is not None and contractor["waiting"]["deadlines"] > 0
    assert contractor["waiting"]["mail"] > 0 and contractor["waiting"]["next_due"] is not None


async def test_days_late(
    client: httpx.AsyncClient, table_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = table_tenants[0]
    late = await _project(tenant, "Late")
    single = await _project(tenant, "Single")
    await _update(
        owner_engine, tenant, late, datetime(2026, 1, 1), datetime(2026, 3, 1), baseline=True
    )
    await _update(owner_engine, tenant, late, datetime(2026, 2, 1), datetime(2026, 4, 15))
    await _update(
        owner_engine, tenant, single, datetime(2026, 1, 1), datetime(2026, 3, 1), baseline=True
    )
    rows = _by_name(await _rows(client, _bearer(tenant, "admin")))
    assert rows["Late"]["days_late"] == 45
    assert rows["Single"]["days_late"] is None


async def test_has_schedule(
    client: httpx.AsyncClient,
    table_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant = table_tenants[0]
    admin = _bearer(tenant, "admin")
    updated = await _project(tenant, "Updated")
    await _project(tenant, "Bare")
    await _update(
        owner_engine, tenant, updated, datetime(2026, 1, 1), datetime(2026, 3, 1), baseline=True
    )
    rows = _by_name(await _rows(client, admin))
    assert rows["Updated"]["has_schedule"] is True
    assert rows["Bare"]["has_schedule"] is False

    monkeypatch.setattr(state, "load_entitlements", _only("notices_claims"))
    rows = _by_name(await _rows(client, admin))
    assert rows["Updated"]["has_schedule"] == rows["Bare"]["has_schedule"] == NOT_LICENSED


async def test_sort_worst_first(
    client: httpx.AsyncClient, table_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = table_tenants[0]
    admin = _bearer(tenant, "admin")
    soon = await _project(tenant, "Soon")
    later = await _project(tenant, "Later")
    mail = await _project(tenant, "Mail")
    nothing = await _project(tenant, "Nothing")
    today = await _today(client, admin, soon)
    await _clock(owner_engine, tenant, soon, today + timedelta(days=3))
    await _clock(owner_engine, tenant, later, today + timedelta(days=9))
    await _clock(owner_engine, tenant, nothing, today + timedelta(days=2), owed_by="other_side")
    await _mail(owner_engine, tenant, mail, "M-1", today + timedelta(days=5))
    await _mail(owner_engine, tenant, mail, "M-2", today + timedelta(days=7))

    rows = await _rows(client, admin)
    assert [r["name"] for r in rows] == ["Soon", "Mail", "Later", "Nothing"]
    assert [r["waiting"]["next_due"] for r in rows] == [
        (today + timedelta(days=d)).isoformat() for d in (3, 5, 9)
    ] + [None]
    assert rows[1]["waiting"]["mail"] == 2 and rows[1]["waiting"]["deadlines"] == 0
    assert rows[0]["waiting"]["deadlines"] == 1


async def test_notices_only_company(
    client: httpx.AsyncClient,
    table_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant = table_tenants[0]
    admin = _bearer(tenant, "admin")
    project = await _project(tenant)
    today = await _today(client, admin, project)
    await _clock(owner_engine, tenant, project, today + timedelta(days=4))
    await _mail(owner_engine, tenant, project, "M-1", today + timedelta(days=1))
    monkeypatch.setattr(state, "load_entitlements", _only("notices_claims"))

    (row,) = await _rows(client, admin)
    assert row["spi"] == row["cpi"] == row["days_late"] == NOT_LICENSED
    assert row["theirs_received"] == 0
    assert row["waiting"] == {
        "deadlines": 1,
        "deadlines_week": 1,
        "mail": 0,
        "change_records": 0,
        "next_due": (today + timedelta(days=4)).isoformat(),
    }


async def test_pmo_only_company(
    client: httpx.AsyncClient,
    table_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant = table_tenants[0]
    admin = _bearer(tenant, "admin")
    project = await _project(tenant)
    today = await _today(client, admin, project)
    await _clock(owner_engine, tenant, project, today + timedelta(days=4))
    await _mail(owner_engine, tenant, project, "M-1", today + timedelta(days=6))
    monkeypatch.setattr(state, "load_entitlements", _only("pmo"))

    (row,) = await _rows(client, admin)
    assert row["theirs_received"] == NOT_LICENSED
    assert row["spi"] is None and row["days_late"] is None
    assert row["waiting"] == {
        "deadlines": 0,
        "deadlines_week": 0,
        "mail": 1,
        "change_records": 0,
        "next_due": (today + timedelta(days=6)).isoformat(),
    }


async def test_viewer_table_has_no_cpi(
    client: httpx.AsyncClient, table_tenants: list[uuid.UUID]
) -> None:
    tenant = table_tenants[0]
    await _project(tenant)
    (row,) = await _rows(client, _bearer(tenant, "viewer"))
    assert row["cpi"] == NOT_PERMITTED
    assert row["spi"] is None


async def test_no_projects(client: httpx.AsyncClient, table_tenants: list[uuid.UUID]) -> None:
    assert await _rows(client, _bearer(table_tenants[0], "admin")) == []


async def test_other_company_projects_absent(
    client: httpx.AsyncClient, table_tenants: list[uuid.UUID]
) -> None:
    first, second = table_tenants
    await _project(first, "Theirs")
    mine = await _project(second, "Mine")
    rows = await _rows(client, _bearer(second, "admin"))
    assert [r["project_id"] for r in rows] == [str(mine)]


async def test_portfolio_row_counts_deadlines_this_week(
    client: httpx.AsyncClient, table_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = table_tenants[0]
    admin = _bearer(tenant, "admin")
    project = await _project(tenant)
    today = await _today(client, admin, project)
    for days in (-1, 0, 7, 8):
        await _clock(owner_engine, tenant, project, today + timedelta(days=days))
    (row,) = await _rows(client, admin)
    assert row["waiting"]["deadlines_week"] == 2
    assert row["waiting"]["deadlines"] == 4


async def test_deadlines_week_is_zero_without_notices(
    client: httpx.AsyncClient,
    table_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant = table_tenants[0]
    admin = _bearer(tenant, "admin")
    project = await _project(tenant)
    today = await _today(client, admin, project)
    await _clock(owner_engine, tenant, project, today + timedelta(days=2))
    monkeypatch.setattr(state, "load_entitlements", _only("pmo"))
    (row,) = await _rows(client, admin)
    assert row["waiting"]["deadlines_week"] == 0
