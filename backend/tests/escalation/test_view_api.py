"""The results view over HTTP: before setup, the worked example, revision, wording, claims link."""

import uuid
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.documents.storage import ObjectStore
from app.projects.models import ContractRole
from tests.escalation.conftest import make_project
from tests.escalation.worked import MANAGER, worked_example
from tests.licensing.conftest import accept
from tests.pmo.conftest import bearer

pytestmark = pytest.mark.usefixtures("oidc_patched", "pmo_tenants")


async def _view(client: httpx.AsyncClient, tenant: uuid.UUID, project: uuid.UUID) -> dict[str, Any]:
    r = await client.get(f"/projects/{project}/escalation", headers=bearer(tenant, MANAGER))
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


async def test_view_before_setup(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant)

    view = await _view(client, tenant, project)

    assert view["contract"] is None
    assert view["results"] is None
    assert view["warnings"] == []
    assert view["items"] == []


async def test_view_worked_example(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant)
    await worked_example(client, tenant, project)

    view = await _view(client, tenant, project)

    results = view["results"]
    assert [p["month"] for p in results["periods"]] == ["2025-11-01", "2025-12-01"]
    assert results["periods"][-1]["adjustment"] == "75000.00"
    assert results["periods"][-1]["pn"] == "1.080000"
    assert results["cumulative"] == "75000.00"
    assert results["forecast"]["adjustment"] == "225000.00"
    assert results["forecast"]["exposure"] == "300000.00"
    assert results["latest_pn"] == "1.080000"
    assert results["cap_amount"] is None
    assert results["cap_used_pct"] is None
    assert [i["base_value"] for i in view["items"]] == ["120.000000", "95.000000", "80.000000"]
    assert [w["code"] for w in view["warnings"]] == ["threshold_crossed"]
    assert len(results["ratios"]) == 3
    steel = results["ratios"][0]["points"]
    assert steel[0] == ["2025-01-01", "1.000000"]
    assert steel[-1] == ["2025-12-01", "1.150000"]


async def test_put_returns_the_same_view(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant)
    await worked_example(client, tenant, project)

    r = await client.put(
        f"/projects/{project}/escalation/periods",
        headers=bearer(tenant, MANAGER),
        json=[{"month": "2025-12-01", "amount": "2500000"}],
    )

    assert r.status_code == 200, r.text
    assert r.json() == await _view(client, tenant, project)
    assert r.json()["results"]["cumulative"] == "75000.00"


async def test_view_shows_revision_after_final_value(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant)
    ids = await worked_example(client, tenant, project, status="provisional")
    final = await client.put(
        f"/escalation/series/{ids[0]}/values",
        headers=bearer(tenant, MANAGER),
        json=[{"month": "2025-12-01", "value": "139.2", "status": "final"}],
    )
    assert final.status_code == 200, final.text

    view = await _view(client, tenant, project)

    december = view["results"]["periods"][-1]
    assert december["adjustment"] == "85000.00"
    assert december["revision"] == "10000.00"
    assert december["provisional"] is True  # cement and diesel are still provisional


@pytest.mark.parametrize(
    ("role", "wording"),
    [("employer", "exposure"), ("contractor", "claimable"), ("employer_agent", "exposure")],
)
async def test_wording_by_role(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
    role: ContractRole,
    wording: str,
) -> None:
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant, role)

    assert (await _view(client, tenant, project))["wording"] == wording


@pytest.mark.real_licence
async def test_claims_link_only_with_notices_licence(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    both, alone = pmo_tenants[0], pmo_tenants[1]
    for tenant, modules in (
        (both, ["price_escalation", "notices_claims"]),
        (alone, ["price_escalation"]),
    ):
        await accept(tenant, modules=modules, starts_on="2026-01-01", ends_on="2099-12-31")
        async with owner_engine.begin() as conn:
            await conn.execute(
                text(
                    "insert into licence_seats (tenant_id, user_id, seat_key, assigned_by) "
                    "values (:t, 'user-1', 'pooled', 'u1')"
                ),
                {"t": tenant},
            )
    links: dict[str, str | None] = {}
    for role in ("employer", "contractor", "employer_agent"):
        project = await make_project(owner_engine, store, both, role)
        await worked_example(client, both, project)
        links[role] = (await _view(client, both, project))["claims_link"]
    plain = await make_project(owner_engine, store, alone, "employer")
    await worked_example(client, alone, plain)
    quiet = await make_project(owner_engine, store, both, "employer")
    await worked_example(client, both, quiet, setup={"threshold_pct": "9"})

    assert links == {
        "employer": "contract?tab=claims",
        "contractor": "deadlines",
        "employer_agent": "contract?tab=claims",
    }
    assert (await _view(client, alone, plain))["claims_link"] is None
    crossed_none = await _view(client, both, quiet)
    assert crossed_none["warnings"] == []
    assert crossed_none["claims_link"] is None


@pytest.mark.real_licence
async def test_pmo_available_flag(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    with_pmo, without = pmo_tenants[0], pmo_tenants[1]
    for tenant, modules in (
        (with_pmo, ["price_escalation", "pmo"]),
        (without, ["price_escalation"]),
    ):
        await accept(tenant, modules=modules, starts_on="2026-01-01", ends_on="2099-12-31")
        async with owner_engine.begin() as conn:
            await conn.execute(
                text(
                    "insert into licence_seats (tenant_id, user_id, seat_key, assigned_by) "
                    "values (:t, 'user-1', 'pooled', 'u1')"
                ),
                {"t": tenant},
            )
    first = await make_project(owner_engine, store, with_pmo)
    second = await make_project(owner_engine, store, without)

    assert (await _view(client, with_pmo, first))["pmo_available"] is True
    assert (await _view(client, without, second))["pmo_available"] is False
