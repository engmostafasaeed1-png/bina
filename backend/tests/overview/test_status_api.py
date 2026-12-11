"""The status summary routes: request (202, job, audit, 409), list and open, the viewer's
withheld view, another company's project and an unlicensed company. No model is called."""

import json
import uuid
from dataclasses import replace
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.documents.storage import ObjectStore
from app.licensing import state
from tests.conftest import _licensed_entitlements
from tests.escalation.conftest import (
    client,
    make_project,
    oidc_patched,
    pmo_tenants,
    store,
    tenants,
)
from tests.pmo.conftest import bearer

__all__ = ["client", "oidc_patched", "pmo_tenants", "store", "tenants"]

pytestmark = pytest.mark.usefixtures("oidc_patched", "pmo_tenants")

MANAGER = "contracts_manager"
SECTIONS = {
    "headline": {"en": "On track.", "ar": "على المسار.", "available": True},
    "schedule_cost": {"en": "Not available.", "ar": "غير متاح.", "available": False},
    "contract": {"en": "Two clocks run.", "ar": "ساعتان تعملان.", "available": True},
    "changes": {"en": "Not available.", "ar": "غير متاح.", "available": False},
    "decisions": [{"figure": "schedule.spi", "en": "Decide.", "ar": "قرر."}],
}
FRESHNESS = [{"source": "earned_value", "as_of": "2026-12-01"}]
COST_FRESHNESS = [{"source": "cost_budget", "as_of": "2026-11-30"}]


async def _done_row(
    owner_engine: AsyncEngine,
    tenant: uuid.UUID,
    project: uuid.UUID,
    status: str = "done",
    freshness: list[dict[str, Any]] = FRESHNESS,
) -> uuid.UUID:
    async with owner_engine.begin() as conn:
        made: uuid.UUID = (
            await conn.execute(
                text(
                    "insert into project_status_summaries (tenant_id, project_id, status, "
                    "requested_by, headline, sections, figures, unmatched, needs_review, "
                    "finished_at) values (:t, :p, :s, 'u', 'on_track', cast(:sec as jsonb), "
                    "cast(:fig as jsonb), cast(:un as jsonb), true, now()) returning id"
                ),
                {
                    "t": tenant,
                    "p": project,
                    "s": status,
                    "sec": json.dumps(SECTIONS),
                    "fig": json.dumps({"freshness": freshness}),
                    "un": json.dumps(["7.77"]),
                },
            )
        ).scalar_one()
    return made


def _url(project: uuid.UUID, summary: uuid.UUID | None = None) -> str:
    base = f"/projects/{project}/status-summaries"
    return base if summary is None else f"{base}/{summary}"


async def test_manager_requests_and_job_queued(
    client: httpx.AsyncClient,
    owner_engine: AsyncEngine,
    store: ObjectStore,
    pmo_tenants: list[uuid.UUID],
) -> None:
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant)
    response = await client.post(_url(project), headers=bearer(tenant, MANAGER))
    assert response.status_code == 202
    body = response.json()
    assert body["status"] == "queued" and body["arabic_style"] == "msa"
    assert body["headline"] is None and body["needs_review"] is False
    async with owner_engine.connect() as conn:
        jobs = (
            await conn.execute(
                text("select ref_id from jobs where kind = 'status_summary' and tenant_id = :t"),
                {"t": tenant},
            )
        ).all()
        audit = (
            await conn.execute(
                text(
                    "select target_type, target_id, data from audit_events "
                    "where action = 'overview.status_summary_requested' and tenant_id = :t"
                ),
                {"t": tenant},
            )
        ).all()
    assert [str(j.ref_id) for j in jobs] == [body["id"]]
    assert [(a.target_type, a.target_id, a.data) for a in audit] == [
        ("project", str(project), {"summary_id": body["id"], "arabic_style": "msa"})
    ]


async def test_second_request_conflicts(
    client: httpx.AsyncClient,
    owner_engine: AsyncEngine,
    store: ObjectStore,
    pmo_tenants: list[uuid.UUID],
) -> None:
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant)
    headers = bearer(tenant, MANAGER)
    assert (await client.post(_url(project), headers=headers)).status_code == 202
    second = await client.post(_url(project), headers=headers)
    assert second.status_code == 409
    assert second.json()["code"] == "summary_in_progress"
    async with owner_engine.connect() as conn:
        count = (
            await conn.execute(
                text("select count(*) from jobs where kind = 'status_summary' and tenant_id = :t"),
                {"t": tenant},
            )
        ).scalar_one()
    assert count == 1


async def test_dead_worker_row_does_not_block(
    client: httpx.AsyncClient,
    owner_engine: AsyncEngine,
    store: ObjectStore,
    pmo_tenants: list[uuid.UUID],
) -> None:
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant)
    headers = bearer(tenant, MANAGER)
    first = (await client.post(_url(project), headers=headers)).json()
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update jobs set status = 'failed' where kind = 'status_summary' and ref_id = :r"),
            {"r": uuid.UUID(first["id"])},
        )
    listed = (await client.get(_url(project), headers=headers)).json()
    assert (listed[0]["status"], listed[0]["error_code"]) == ("failed", "interrupted")
    assert (await client.post(_url(project), headers=headers)).status_code == 202


async def test_project_user_cannot_request(
    client: httpx.AsyncClient,
    owner_engine: AsyncEngine,
    store: ObjectStore,
    pmo_tenants: list[uuid.UUID],
) -> None:
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant)
    response = await client.post(_url(project), headers=bearer(tenant, "project_user"))
    assert response.status_code == 403
    assert response.json()["code"] == "forbidden"


async def test_viewer_lists_and_gets_withheld(
    client: httpx.AsyncClient,
    owner_engine: AsyncEngine,
    store: ObjectStore,
    pmo_tenants: list[uuid.UUID],
) -> None:
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant)
    summary = await _done_row(owner_engine, tenant, project)
    headers = bearer(tenant, "viewer")
    listed = (await client.get(_url(project), headers=headers)).json()
    assert [i["id"] for i in listed] == [str(summary)]
    assert listed[0]["headline"] == "on_track" and listed[0]["status"] == "done"
    detail = (await client.get(_url(project, summary), headers=headers)).json()
    assert detail["headline"] == "on_track"
    assert detail["freshness"] == FRESHNESS
    assert detail["withheld"] is True
    assert detail["sections"] is None
    assert detail["decisions"] == [] and detail["unmatched"] == []


async def test_manager_gets_full_detail(
    client: httpx.AsyncClient,
    owner_engine: AsyncEngine,
    store: ObjectStore,
    pmo_tenants: list[uuid.UUID],
) -> None:
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant)
    summary = await _done_row(owner_engine, tenant, project)
    detail = (await client.get(_url(project, summary), headers=bearer(tenant, MANAGER))).json()
    assert detail["withheld"] is False
    assert set(detail["sections"]) == {"headline", "schedule_cost", "contract", "changes"}
    assert detail["sections"]["headline"] == SECTIONS["headline"]
    assert detail["sections"]["changes"]["available"] is False
    assert detail["decisions"] == SECTIONS["decisions"]
    assert detail["freshness"] == FRESHNESS
    assert detail["unmatched"] == ["7.77"] and detail["needs_review"] is True
    other = await client.get(_url(project, uuid.uuid4()), headers=bearer(tenant, MANAGER))
    assert other.status_code == 404


async def test_list_is_newest_first(
    client: httpx.AsyncClient,
    owner_engine: AsyncEngine,
    store: ObjectStore,
    pmo_tenants: list[uuid.UUID],
) -> None:
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant)
    older = await _done_row(owner_engine, tenant, project)
    newer = await _done_row(owner_engine, tenant, project, "failed")
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "update project_status_summaries set created_at = now() - interval '1 day' "
                "where id = :i"
            ),
            {"i": older},
        )
    listed = (await client.get(_url(project), headers=bearer(tenant, "viewer"))).json()
    assert [i["id"] for i in listed] == [str(newer), str(older)]


async def test_other_company_project_404(
    client: httpx.AsyncClient,
    owner_engine: AsyncEngine,
    store: ObjectStore,
    pmo_tenants: list[uuid.UUID],
) -> None:
    mine, theirs = pmo_tenants
    project = await make_project(owner_engine, store, theirs)
    summary = await _done_row(owner_engine, theirs, project)
    headers = bearer(mine, MANAGER)
    assert (await client.post(_url(project), headers=headers)).status_code == 404
    assert (await client.get(_url(project), headers=headers)).status_code == 404
    assert (await client.get(_url(project, summary), headers=headers)).status_code == 404


async def test_unlicensed_company_403(
    client: httpx.AsyncClient,
    owner_engine: AsyncEngine,
    store: ObjectStore,
    pmo_tenants: list[uuid.UUID],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant)

    async def load(session: Any, tenant_id: uuid.UUID) -> state.Entitlements:
        every = await _licensed_entitlements(session, tenant_id)
        return replace(every, licensed=frozenset(), ever_licensed=frozenset())

    monkeypatch.setattr(state, "load_entitlements", load)
    headers = bearer(tenant, MANAGER)
    for response in (
        await client.post(_url(project), headers=headers),
        await client.get(_url(project), headers=headers),
        await client.get(_url(project, uuid.uuid4()), headers=headers),
    ):
        assert response.status_code == 403
        assert response.json()["code"] == "module_not_licensed"


async def test_viewer_gets_no_cost_freshness(
    client: httpx.AsyncClient,
    owner_engine: AsyncEngine,
    store: ObjectStore,
    pmo_tenants: list[uuid.UUID],
) -> None:
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant)
    summary = await _done_row(owner_engine, tenant, project, freshness=FRESHNESS + COST_FRESHNESS)
    viewer = (await client.get(_url(project, summary), headers=bearer(tenant, "viewer"))).json()
    assert viewer["freshness"] == FRESHNESS
    manager = (await client.get(_url(project, summary), headers=bearer(tenant, MANAGER))).json()
    assert manager["freshness"] == FRESHNESS + COST_FRESHNESS


async def test_request_needs_a_licensed_module(
    client: httpx.AsyncClient,
    owner_engine: AsyncEngine,
    store: ObjectStore,
    pmo_tenants: list[uuid.UUID],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only escrow licensed (pmo and notices_claims dropped but readable): reads work, the
    request is refused and queues nothing."""
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant)

    async def load(session: Any, tenant_id: uuid.UUID) -> state.Entitlements:
        every = await _licensed_entitlements(session, tenant_id)
        return replace(
            every,
            licensed=frozenset({"offplan_escrow"}),
            ever_licensed=frozenset({"pmo", "notices_claims", "offplan_escrow"}),
        )

    monkeypatch.setattr(state, "load_entitlements", load)
    headers = bearer(tenant, MANAGER)
    assert (await client.get(_url(project), headers=headers)).status_code == 200
    refused = await client.post(_url(project), headers=headers)
    assert refused.status_code == 403
    assert refused.json()["code"] == "module_not_licensed"
    async with owner_engine.connect() as conn:
        queued = (
            await conn.execute(
                text("select count(*) from jobs where kind = 'status_summary' and tenant_id = :t"),
                {"t": tenant},
            )
        ).scalar_one()
        denied = (
            await conn.execute(
                text(
                    "select count(*) from audit_events where action = 'licence.denied' "
                    "and tenant_id = :t and target_id = :p"
                ),
                {"t": tenant, "p": _url(project)},
            )
        ).scalar_one()
    assert queued == 0 and denied == 1


async def test_request_with_arabic_style(
    client: httpx.AsyncClient,
    owner_engine: AsyncEngine,
    store: ObjectStore,
    pmo_tenants: list[uuid.UUID],
) -> None:
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant)
    headers = bearer(tenant, MANAGER)
    bad = await client.post(_url(project), headers=headers, json={"arabic_style": "levantine"})
    assert bad.status_code == 422
    response = await client.post(_url(project), headers=headers, json={"arabic_style": "egyptian"})
    assert response.status_code == 202
    assert response.json()["arabic_style"] == "egyptian"
    listed = (await client.get(_url(project), headers=headers)).json()
    assert [item["arabic_style"] for item in listed] == ["egyptian"]
    async with owner_engine.connect() as conn:
        data = (
            await conn.execute(
                text(
                    "select data from audit_events "
                    "where action = 'overview.status_summary_requested' and tenant_id = :t"
                ),
                {"t": tenant},
            )
        ).scalar_one()
    assert data["arabic_style"] == "egyptian"
