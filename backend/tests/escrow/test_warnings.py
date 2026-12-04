"""Step-1 warnings: draw ready, certificate needed / missing, draw waiting."""

import uuid
from datetime import UTC, date, datetime
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import tenant_session
from app.documents.storage import ObjectStore
from app.escrow.models import EscrowAccount
from app.escrow.warnings import step1_warnings
from tests.escrow.helpers import MANAGER, add_certificate, add_expected, escrow_project, share_stage
from tests.pmo.conftest import bearer

pytestmark = pytest.mark.usefixtures("oidc_patched", "pmo_tenants")

TODAY = date(2026, 7, 1)
Found = list[tuple[str, str, str | None, str | None]]


async def _warnings(tenant: uuid.UUID, project: uuid.UUID, today: date = TODAY) -> Found:
    async with tenant_session(tenant) as session:
        account = (
            await session.execute(
                text("select id from escrow_accounts where project_id = :p"), {"p": project}
            )
        ).scalar_one()
        row = await session.get(EscrowAccount, account)
        assert row is not None
        found = await step1_warnings(session, row, today)
    return [
        (
            w.kind,
            w.severity,
            None if w.stage_id is None else str(w.stage_id),
            None if w.draw_id is None else str(w.draw_id),
        )
        for w in found
    ]


async def _draw(
    owner_engine: AsyncEngine,
    tenant: uuid.UUID,
    project: uuid.UUID,
    stage: str,
    status: str,
    submitted_at: datetime | None = None,
    certificate: str | None = None,
) -> str:
    async with owner_engine.begin() as conn:
        account = (
            await conn.execute(
                text("select id from escrow_accounts where project_id = :p"), {"p": project}
            )
        ).scalar_one()
        draw = (
            await conn.execute(
                text(
                    "insert into escrow_draws (tenant_id, account_id, stage_id, status, "
                    "requested_amount, submitted_at, created_by) values (:t, :a, :s, :st, 1000, "
                    ":sub, 'u') returning id"
                ),
                {"t": tenant, "a": account, "s": stage, "st": status, "sub": submitted_at},
            )
        ).scalar_one()
        if certificate is not None:
            await conn.execute(
                text(
                    "insert into escrow_draw_certificates (tenant_id, draw_id, certificate_id) "
                    "values (:t, :d, :c)"
                ),
                {"t": tenant, "d": draw, "c": certificate},
            )
    return str(draw)


async def test_draw_ready_and_certificate_needed(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project, stages = await escrow_project(
        client,
        owner_engine,
        store,
        tenant,
        [share_stage("A", "20", "30"), share_stage("B", "50", "60")],
    )
    first, second = stages[0]["id"], stages[1]["id"]
    assert await _warnings(tenant, project) == []  # no figures at all

    await add_expected(client, tenant, project, "25")
    assert await _warnings(tenant, project) == [("certificate_needed", "info", first, None)]

    await add_certificate(client, tenant, project, "10")  # certified below the threshold
    assert await _warnings(tenant, project) == [("certificate_needed", "info", first, None)]

    await add_certificate(client, tenant, project, "30")  # the latest certificate decides
    assert await _warnings(tenant, project) == [("draw_ready", "warn", first, None)]

    # with a live draw on the first stage, the second is the lowest stage without one
    await _draw(owner_engine, tenant, project, first, "draft")
    assert await _warnings(tenant, project) == []
    await add_expected(client, tenant, project, "55")
    assert await _warnings(tenant, project) == [("certificate_needed", "info", second, None)]
    await add_certificate(client, tenant, project, "60")
    assert await _warnings(tenant, project) == [("draw_ready", "warn", second, None)]

    # a rejected draw frees its stage again
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update escrow_draws set status = 'rejected' where stage_id = :s"), {"s": first}
        )
    assert await _warnings(tenant, project) == [("draw_ready", "warn", first, None)]

    view = await client.get(f"/projects/{project}/escrow", headers=bearer(tenant, "viewer"))
    warn: dict[str, Any] = view.json()["warnings"][0]
    assert warn["code"] == "draw_ready" and warn["severity"] == "warn"
    assert warn["stage_id"] == first
    assert warn["figures"]["threshold_pct"] == "20.00"


async def test_stage_wbs_certificates_are_matched_exactly(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project, stages = await escrow_project(
        client,
        owner_engine,
        store,
        tenant,
        [share_stage("A", "20", "30", "TWR.STR")],
        scope=["TWR.STR"],
    )
    await add_certificate(client, tenant, project, "90")  # whole project: not this stage's node
    assert await _warnings(tenant, project) == []
    await add_certificate(client, tenant, project, "40", "TWR.STR")
    assert await _warnings(tenant, project) == [("draw_ready", "warn", stages[0]["id"], None)]


async def test_certificate_missing_on_submitted(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project, stages = await escrow_project(
        client, owner_engine, store, tenant, [share_stage("A", "20", "30")]
    )
    cert = await add_certificate(client, tenant, project, "5")
    submitted = datetime(2026, 6, 30, 9, 0, tzinfo=UTC)
    draw = await _draw(owner_engine, tenant, project, stages[0]["id"], "submitted", submitted)
    assert await _warnings(tenant, project) == [
        ("certificate_missing", "alert", stages[0]["id"], draw)
    ]

    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "insert into escrow_draw_certificates (tenant_id, draw_id, certificate_id) "
                "values (:t, :d, :c)"
            ),
            {"t": tenant, "d": draw, "c": cert},
        )
    assert await _warnings(tenant, project) == []


async def test_draw_waiting_after_n_days(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project, stages = await escrow_project(
        client, owner_engine, store, tenant, [share_stage("A", "20", "30")]
    )
    cert = await add_certificate(client, tenant, project, "5")
    submitted = datetime(2026, 6, 1, 9, 0, tzinfo=UTC)  # noon on 1 June in Riyadh
    draw = await _draw(owner_engine, tenant, project, stages[0]["id"], "submitted", submitted, cert)

    assert await _warnings(tenant, project, date(2026, 7, 1)) == []  # 30 days: not yet
    assert await _warnings(tenant, project, date(2026, 7, 2)) == [
        ("draw_waiting", "warn", stages[0]["id"], draw)  # 31 days
    ]

    # the account's own waiting_days is the limit
    r = await client.put(
        f"/projects/{project}/escrow",
        headers=bearer(tenant, MANAGER),
        json={"licence_number": "L", "bank_name": "B", "waiting_days": 10},
    )
    assert r.status_code == 200, r.text
    assert await _warnings(tenant, project, date(2026, 6, 11)) == []
    assert len(await _warnings(tenant, project, date(2026, 6, 12))) == 1


async def test_draw_ready_looks_only_at_lowest_open_stage(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project, stages = await escrow_project(
        client,
        owner_engine,
        store,
        tenant,
        [share_stage("A", "20", "30", "TWR.A"), share_stage("B", "20", "60", "TWR.B")],
        scope=["TWR.A", "TWR.B"],
    )
    await add_certificate(client, tenant, project, "50", "TWR.B")  # the later stage is certified
    assert await _warnings(tenant, project) == []  # but the lowest open stage, A, is not

    await add_expected(client, tenant, project, "30", "TWR.A")
    assert await _warnings(tenant, project) == [
        ("certificate_needed", "info", stages[0]["id"], None)
    ]
