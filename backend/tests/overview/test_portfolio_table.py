"""The portfolio table: one row per project, its figures the per-project overview's own."""

import json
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


async def _import(owner: AsyncEngine, tenant: uuid.UUID, project: uuid.UUID, kind: str) -> Any:
    async with owner.begin() as conn:
        return (
            await conn.execute(
                text(
                    "insert into pmo_imports (tenant_id, project_id, source_kind, status, "
                    "created_by) values (:t, :p, :k, 'done', 'u') returning id"
                ),
                {"t": tenant, "p": project, "k": kind},
            )
        ).scalar_one()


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


async def _mail(
    owner: AsyncEngine, tenant: uuid.UUID, project: uuid.UUID, number: str, reply_by: date
) -> None:
    import_id = await _import(owner, tenant, project, "aconex")
    async with owner.begin() as conn:
        await conn.execute(
            text(
                "insert into mail_items (tenant_id, project_id, mail_number, category, direction, "
                "sent_on, response_required_by, thread_root, first_import_id, last_import_id) "
                "values (:t, :p, :m, 'letter', 'incoming', :d, :r, :m, :i, :i)"
            ),
            {"t": tenant, "p": project, "m": number, "d": date(2026, 1, 5), "r": reply_by,
             "i": import_id},
        )  # fmt: skip


async def _clock(
    owner: AsyncEngine, tenant: uuid.UUID, project: uuid.UUID, due: date, owed_by: str = "us"
) -> None:
    """A running clock on a new contract of ``project`` (with a register and a confirmed duty)."""
    contract, register, duty, event = (uuid.uuid4() for _ in range(4))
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
                "title, kind, period_value, period_unit, source_role, citations, status, "
                "decided_by, decided_at, owed_by) values (:d, :t, :r, :c, '20.1', 'Duty', "
                "'notice_to_send', 28, 'calendar_days', 'general_conditions', cast(:cit as jsonb), "
                "'confirmed', 'u', now(), :o)"
            ),
            {
                "d": duty,
                "t": tenant,
                "r": register,
                "c": contract,
                "o": owed_by,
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
            },  # fmt: skip
        )
        await conn.execute(
            text(
                "insert into possible_events (id, tenant_id, contract_id, duty_id, kind, what, "
                "event_date, source) values (:e, :t, :c, :d, 'trigger', 'An event.', :ed, 'manual')"
            ),
            {"e": event, "t": tenant, "c": contract, "d": duty, "ed": due - timedelta(days=28)},
        )
        await conn.execute(
            text(
                "insert into clocks (tenant_id, contract_id, duty_id, event_id, start_date, "
                "start_reason, due_date, explanation_en, explanation_ar, "
                "falls_on_non_working_day, owner_user_id, status, created_by) values "
                "(:t, :c, :d, :e, :s, 'Event.', :due, '28 days.', 'Ar.', false, 'u', 'running', "
                "'u')"
            ),
            {
                "t": tenant,
                "c": contract,
                "d": duty,
                "e": event,
                "s": due - timedelta(days=28),
                "due": due,
            },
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
