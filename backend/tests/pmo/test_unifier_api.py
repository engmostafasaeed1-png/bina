"""The change-record routes: the list with its filters, one record, tenant isolation."""

import uuid
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import tenant_session
from app.notices import clocks
from app.pmo.change_status import is_approved
from app.worker.handlers import WorkerContext
from evals.pmo.synth import unifier_export, unifier_records
from tests.pmo.conftest import bearer, seed_project
from tests.pmo.test_unifier_import import run_unifier_import

CHANGE_ORDERS = unifier_records(12)
VARIATIONS = unifier_records(5, prefix="VO", seed=9)
RFIS = unifier_records(3, prefix="RFI", seed=2)


async def seeded(
    client: httpx.AsyncClient, worker_ctx: WorkerContext, tenant: uuid.UUID, tmp_path: Path
) -> uuid.UUID:
    project = await seed_project(tenant)
    for name, records, bp_type, category in (
        ("co", CHANGE_ORDERS, "Change Order", "change_order"),
        ("vo", VARIATIONS, "Variation Order", "variation"),
        ("rfi", RFIS, "Request for Information", "rfi"),
    ):
        done = await run_unifier_import(
            client,
            worker_ctx,
            tenant,
            project,
            unifier_export(tmp_path / f"{name}.csv", records),
            bp_type=bp_type,
            bp_category=category,
        )
        assert done["status"] == "done", done
    return project


async def listing(
    client: httpx.AsyncClient, tenant: uuid.UUID, project: uuid.UUID, **params: Any
) -> dict[str, Any]:
    response = await client.get(
        f"/projects/{project}/pmo/change-records", headers=bearer(tenant, "viewer"), params=params
    )
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def numbers(page: dict[str, Any]) -> list[str]:
    return [item["record_number"] for item in page["items"]]


async def test_filters(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seeded(client, worker_ctx, tenant, tmp_path)

    everything = await listing(client, tenant, project)
    assert everything["total"] == 20
    first = everything["items"][0]
    assert set(first) >= {
        "id",
        "project_id",
        "bp_type",
        "category",
        "record_number",
        "title",
        "status_raw",
        "created_on",
        "due_on",
        "amount",
        "approved_amount",
        "currency",
        "cost_code",
        "references",
        "aconex_mail_ref",
    }
    by_number = {(i["bp_type"], i["record_number"]): i for i in everything["items"]}
    one = by_number[("Change Order", "CO-005")]
    assert Decimal(one["amount"]) == CHANGE_ORDERS[4].amount  # a decimal string, cents intact

    by_type = await listing(client, tenant, project, bp_type="Variation Order")
    assert by_type["total"] == 5
    assert {i["bp_type"] for i in by_type["items"]} == {"Variation Order"}

    by_category = await listing(client, tenant, project, category="rfi")
    assert by_category["total"] == 3
    assert {i["category"] for i in by_category["items"]} == {"rfi"}

    wanted = [r.record_number for r in CHANGE_ORDERS if r.status == "Approved"]
    by_status = await listing(client, tenant, project, bp_type="Change Order", status="approved")
    assert sorted(numbers(by_status)) == sorted(wanted) and wanted  # any case
    assert (await listing(client, tenant, project, status="Appro"))["total"] == 0  # whole value

    by_number_q = await listing(client, tenant, project, q="vo-003")
    assert numbers(by_number_q) == ["VO-003"]
    by_title = await listing(client, tenant, project, q="LEVEL 7")
    assert numbers(by_title) == ["CO-007"]
    assert (await listing(client, tenant, project, q="%"))["total"] == 0

    both = await listing(client, tenant, project, bp_type="Change Order", category="variation")
    assert both["total"] == 0

    page = await listing(client, tenant, project, limit=5, offset=5)
    assert page["total"] == 20
    assert numbers(page) == numbers(everything)[5:10]

    bad_limit = await client.get(
        f"/projects/{project}/pmo/change-records",
        headers=bearer(tenant, "viewer"),
        params={"limit": 0},
    )
    bad_category = await client.get(
        f"/projects/{project}/pmo/change-records",
        headers=bearer(tenant, "viewer"),
        params={"category": "invoice"},
    )
    assert (bad_limit.status_code, bad_category.status_code) == (422, 422)


async def test_one_record_with_its_links(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seeded(client, worker_ctx, tenant, tmp_path)
    listed = await listing(client, tenant, project, q="CO-004")
    record_id = listed["items"][0]["id"]

    response = await client.get(
        f"/pmo/change-records/{record_id}", headers=bearer(tenant, "viewer")
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["record_number"] == "CO-004"
    assert body["references"] == ["CO-REF-4", "DWG-4"]
    assert body["links"] == []  # confirmed links arrive with Task 9


async def test_empty_project_and_unknown_project(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)

    assert await listing(client, tenant, project) == {"items": [], "total": 0}
    unknown = await client.get(
        f"/projects/{uuid.uuid4()}/pmo/change-records", headers=bearer(tenant, "viewer")
    )
    assert (unknown.status_code, unknown.json()["code"]) == (404, "project_not_found")


async def test_tenant_isolation(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant, other = pmo_tenants
    project = await seeded(client, worker_ctx, tenant, tmp_path)
    record_id = (await listing(client, tenant, project))["items"][0]["id"]

    foreign_list = await client.get(
        f"/projects/{project}/pmo/change-records", headers=bearer(other, "viewer")
    )
    foreign_one = await client.get(
        f"/pmo/change-records/{record_id}", headers=bearer(other, "viewer")
    )
    anonymous = await client.get(f"/pmo/change-records/{record_id}")
    unknown = await client.get(
        f"/pmo/change-records/{uuid.uuid4()}", headers=bearer(tenant, "viewer")
    )

    assert (foreign_list.status_code, foreign_list.json()["code"]) == (404, "project_not_found")
    assert (foreign_one.status_code, foreign_one.json()["code"]) == (404, "record_not_found")
    assert anonymous.status_code == 401
    assert (unknown.status_code, unknown.json()["code"]) == (404, "record_not_found")
    async with tenant_session(other) as session:  # row-level security, below the API
        count = (await session.execute(text("select count(*) from unifier_records"))).scalar_one()
        assert count == 0
    async with owner_engine.connect() as conn:
        total = (await conn.execute(text("select count(*) from unifier_records"))).scalar_one()
    assert total >= 20


async def summary(
    client: httpx.AsyncClient, tenant: uuid.UUID, project: uuid.UUID, **params: Any
) -> dict[str, Any]:
    response = await client.get(
        f"/projects/{project}/pmo/change-records/summary",
        headers=bearer(tenant, "viewer"),
        params=params,
    )
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def pin_today(monkeypatch: pytest.MonkeyPatch, day: date) -> None:
    monkeypatch.setattr(clocks, "today", lambda tz: day)


async def test_change_record_summary_matches_list(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant = pmo_tenants[0]
    project = await seeded(client, worker_ctx, tenant, tmp_path)
    everything = await listing(client, tenant, project, limit=200)
    dues = sorted(date.fromisoformat(i["due_on"]) for i in everything["items"] if i["due_on"])
    pin_today(monkeypatch, dues[len(dues) // 2])  # some records are past due, some not

    for filters in ({}, {"bp_type": "Change Order"}, {"category": "rfi"}, {"q": "level 1"}):
        cards = await summary(client, tenant, project, **filters)
        assert (
            cards["open"]
            == (await listing(client, tenant, project, open="true", **filters))["total"]
        )
        assert (
            cards["overdue"]
            == (await listing(client, tenant, project, overdue="true", **filters))["total"]
        )

    cards = await summary(client, tenant, project)
    items = everything["items"]
    today = dues[len(dues) // 2]
    open_items = [i for i in items if not is_approved(i["status_raw"])]
    assert cards["open"] == len(open_items) and 0 < cards["open"] < everything["total"]
    late = [i for i in open_items if i["due_on"] and date.fromisoformat(i["due_on"]) < today]
    assert cards["overdue"] == len(late) > 0
    assert {
        i["record_number"]
        for i in (await listing(client, tenant, project, overdue="true"))["items"]
    } == {i["record_number"] for i in late}
    approved = [i for i in items if is_approved(i["status_raw"])]
    claimed = sum((Decimal(i["amount"]) for i in approved if i["amount"]), Decimal(0))
    value = sum(
        (Decimal(i["approved_amount"]) for i in approved if i["approved_amount"]), Decimal(0)
    )
    assert [(c["currency"], Decimal(c["amount"])) for c in cards["claimed"]] == [("SAR", claimed)]
    assert [(c["currency"], Decimal(c["amount"])) for c in cards["approved"]] == [("SAR", value)]

    # the money follows the other filters too, and the date range filters the list
    created = sorted(i["created_on"] for i in items)
    ranged = await listing(client, tenant, project, created_from=created[3], created_to=created[8])
    assert ranged["total"] == 6
    narrowed = await summary(
        client, tenant, project, created_from=created[3], created_to=created[8]
    )
    assert (
        narrowed["open"]
        == (
            await listing(
                client,
                tenant,
                project,
                open="true",
                created_from=created[3],
                created_to=created[8],
            )
        )["total"]
    )


async def test_change_record_status_keeps_exact_match(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seeded(client, worker_ctx, tenant, tmp_path)

    rejected = await listing(client, tenant, project, status="rejected")

    assert rejected["total"] > 0
    assert {i["status_raw"] for i in rejected["items"]} == {"Rejected"}


async def test_change_record_summary_empty_project(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)

    assert await summary(client, tenant, project) == {
        "open": 0,
        "overdue": 0,
        "claimed": [],
        "approved": [],
    }


async def test_change_record_summary_other_tenant(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]
) -> None:
    tenant, other = pmo_tenants
    project = await seed_project(tenant)

    foreign = await client.get(
        f"/projects/{project}/pmo/change-records/summary", headers=bearer(other, "viewer")
    )

    assert (foreign.status_code, foreign.json()["code"]) == (404, "project_not_found")


async def test_change_record_status_open_is_a_plain_status(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seeded(client, worker_ctx, tenant, tmp_path)

    exact = await listing(client, tenant, project, status="open", limit=200)
    not_approved = await listing(client, tenant, project, open="true", limit=200)

    assert {i["status_raw"].lower() for i in exact["items"]} <= {"open"}
    assert not_approved["total"] > exact["total"]
    assert all(not is_approved(i["status_raw"]) for i in not_approved["items"])
