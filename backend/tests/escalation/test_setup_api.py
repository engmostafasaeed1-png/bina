"""The contract setup of a project over HTTP: the formula, the base month, the licence."""

import uuid
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.documents.storage import ObjectStore
from app.projects.models import ContractRole
from tests.escalation.conftest import make_project
from tests.licensing.conftest import accept
from tests.pmo.conftest import bearer

pytestmark = pytest.mark.usefixtures("oidc_patched", "pmo_tenants")

MANAGER = "contracts_manager"
VIEWER = "viewer"


async def _series(client: httpx.AsyncClient, tenant: uuid.UUID, name: str) -> str:
    r = await client.post(
        "/escalation/series",
        headers=bearer(tenant, MANAGER),
        json={"name_en": name, "name_ar": name, "country": "SA"},
    )
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


async def _setup_body(
    client: httpx.AsyncClient, tenant: uuid.UUID, **changes: Any
) -> dict[str, Any]:
    """The spec's worked example: a 0.20, steel 0.40, cement 0.25, diesel 0.15."""
    steel = await _series(client, tenant, "Steel")
    cement = await _series(client, tenant, "Cement")
    diesel = await _series(client, tenant, "Diesel")
    body: dict[str, Any] = {
        "currency": "SAR",
        "contract_value": "20000000",
        "completion_date": "2026-06-30",
        "tender_date": "2025-02-10",
        "fixed_portion": "0.20",
        "items": [
            {"series_id": steel, "weight": "0.40", "label": "Steel"},
            {"series_id": cement, "weight": "0.25"},
            {"series_id": diesel, "weight": "0.15"},
        ],
        "threshold_pct": "5",
        "threshold_mode": "excess",
    }
    body.update(changes)
    return body


async def _put(
    client: httpx.AsyncClient,
    tenant: uuid.UUID,
    project: uuid.UUID,
    body: dict[str, Any],
    role: str = MANAGER,
) -> httpx.Response:
    return await client.put(
        f"/projects/{project}/escalation", headers=bearer(tenant, role), json=body
    )


async def _stored(owner_engine: AsyncEngine, project: uuid.UUID) -> list[Any]:
    async with owner_engine.connect() as conn:
        return list(
            (
                await conn.execute(
                    text(
                        "select c.fixed_portion, i.weight from escalation_contracts c "
                        "left join escalation_formula_items i on i.contract_id = c.id "
                        "where c.project_id = :p order by i.position"
                    ),
                    {"p": project},
                )
            ).all()
        )


async def test_setup_roundtrip_worked_example(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant)
    body = await _setup_body(client, tenant)

    r = await _put(client, tenant, project, body)

    assert r.status_code == 200, r.text
    view = r.json()
    assert view["contract"]["base_month"] == "2025-01-01"
    assert view["contract"]["fixed_portion"] == "0.2000"
    assert [i["weight"] for i in view["items"]] == ["0.4000", "0.2500", "0.1500"]
    assert [i["name_en"] for i in view["items"]] == ["Steel", "Cement", "Diesel"]
    assert view["results"]["periods"] == []  # no periods yet; the results view is real now
    assert [w["code"] for w in view["warnings"]] == ["index_missing"]  # no base values stored
    assert view["wording"] == "exposure"
    again = await client.put(
        f"/projects/{project}/escalation",
        headers=bearer(tenant, MANAGER),
        json={**body, "lag_months": 2, "cap_pct": "10", "base_month": "2025-03-01"},
    )
    assert again.status_code == 200, again.text
    assert again.json()["contract"]["base_month"] == "2025-03-01"
    assert again.json()["contract"]["lag_months"] == 2
    assert again.json()["contract"]["id"] == view["contract"]["id"]
    assert len(await _stored(owner_engine, project)) == 3


async def test_setup_is_audited_with_figures_only(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant)
    body = await _setup_body(client, tenant, pmo_party="Acme Steel")
    await _put(client, tenant, project, body)

    async with owner_engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "select data from audit_events where tenant_id = :t "
                    "and action = 'escalation.contract_saved'"
                ),
                {"t": tenant},
            )
        ).all()

    assert len(rows) == 1
    data = rows[0][0]
    assert data["fixed_portion"] == "0.2000"
    assert data["threshold_mode"] == "excess"
    assert set(data["weights"].values()) == {"0.4000", "0.2500", "0.1500"}
    assert "Acme Steel" not in str(data)


async def test_weights_not_one_422_nothing_stored(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant)
    body = await _setup_body(client, tenant)
    bad = {**body, "items": [*body["items"][:2], {**body["items"][2], "weight": "0.10"}]}

    first = await _put(client, tenant, project, bad)

    assert first.status_code == 422, first.text
    assert first.json()["code"] == "weights_not_one"
    assert await _stored(owner_engine, project) == []

    assert (await _put(client, tenant, project, body)).status_code == 200
    before = await _stored(owner_engine, project)
    second = await _put(client, tenant, project, {**bad, "fixed_portion": "0.30"})

    assert second.status_code == 422, second.text
    assert second.json()["code"] == "weights_not_one"
    assert await _stored(owner_engine, project) == before


async def test_weights_over_one_422(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant)
    body = await _setup_body(client, tenant, fixed_portion="0.2001")

    r = await _put(client, tenant, project, body)

    assert r.status_code == 422, r.text
    assert r.json()["code"] == "weights_not_one"
    assert await _stored(owner_engine, project) == []


@pytest.mark.parametrize("fixed", ["0.20001", "0.1999999"])
async def test_more_than_four_decimals_refused(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
    fixed: str,
) -> None:
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant)
    body = await _setup_body(client, tenant, fixed_portion=fixed)

    r = await _put(client, tenant, project, body)

    assert r.status_code == 422, r.text
    assert await _stored(owner_engine, project) == []


async def test_weight_with_five_decimals_refused(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant)
    body = await _setup_body(client, tenant)
    body["items"][0]["weight"] = "0.40001"

    r = await _put(client, tenant, project, body)

    assert r.status_code == 422, r.text
    assert await _stored(owner_engine, project) == []


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"items": []}, "no_items"),
        ({"threshold_mode": None}, "threshold_mode_mismatch"),
        ({"threshold_pct": None}, "threshold_mode_mismatch"),
        ({"base_month": None, "tender_date": None}, "base_month_required"),
    ],
)
async def test_refusals_carry_their_code(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
    change: dict[str, Any],
    code: str,
) -> None:
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant)
    body = await _setup_body(client, tenant, **change)

    r = await _put(client, tenant, project, body)

    assert r.status_code == 422, r.text
    assert r.json()["code"] == code
    assert await _stored(owner_engine, project) == []


async def test_threshold_mode_mismatch_422(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant)
    body = await _setup_body(client, tenant, threshold_pct="5", threshold_mode=None)

    r = await _put(client, tenant, project, body)

    assert r.status_code == 422, r.text
    assert r.json()["code"] == "threshold_mode_mismatch"


async def test_duplicate_series_in_formula_422(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant)
    body = await _setup_body(client, tenant)
    body["items"][1]["series_id"] = body["items"][0]["series_id"]

    r = await _put(client, tenant, project, body)

    assert r.status_code == 422, r.text
    assert r.json()["code"] == "duplicate_series"


async def test_unknown_series_in_formula_422(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant)
    body = await _setup_body(client, tenant)
    body["items"][0]["series_id"] = str(uuid.uuid4())

    r = await _put(client, tenant, project, body)

    assert r.status_code == 422, r.text
    assert r.json()["code"] == "series_not_found"
    assert await _stored(owner_engine, project) == []


async def test_unknown_currency_422(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant)
    body = await _setup_body(client, tenant, currency="EUR")

    r = await _put(client, tenant, project, body)

    assert r.status_code == 422, r.text


async def test_unknown_project_404(client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]) -> None:
    tenant = pmo_tenants[0]
    body = await _setup_body(client, tenant)

    r = await _put(client, tenant, uuid.uuid4(), body)

    assert r.status_code == 404, r.text
    assert r.json()["code"] == "project_not_found"


@pytest.mark.parametrize(
    ("role", "wording"),
    [("employer", "exposure"), ("contractor", "claimable"), ("employer_agent", "exposure")],
)
async def test_works_on_every_role(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
    role: ContractRole,
    wording: str,
) -> None:
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant, role)
    body = await _setup_body(client, tenant)

    r = await _put(client, tenant, project, body)

    assert r.status_code == 200, r.text
    assert r.json()["wording"] == wording


async def test_viewer_cannot_change_setup(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant)
    body = await _setup_body(client, tenant)

    r = await _put(client, tenant, project, body, role=VIEWER)

    assert r.status_code == 403, r.text
    assert await _stored(owner_engine, project) == []


@pytest.mark.real_licence
async def test_licence_alone_and_pmo_alone(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    lic_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    alone, pmo_only = pmo_tenants[0], pmo_tenants[1]
    for tenant, modules in ((alone, ["price_escalation"]), (pmo_only, ["pmo"])):
        await accept(tenant, modules=modules, starts_on="2026-01-01", ends_on="2099-12-31")
        async with owner_engine.begin() as conn:
            await conn.execute(
                text(
                    "insert into licence_seats (tenant_id, user_id, seat_key, assigned_by) "
                    "values (:t, 'user-1', 'pooled', 'u1')"
                ),
                {"t": tenant},
            )
    project = await make_project(owner_engine, store, alone)
    body = await _setup_body(client, alone)

    setup = await _put(client, alone, project, body)
    periods = await client.put(
        f"/projects/{project}/escalation/periods",
        headers=bearer(alone, MANAGER),
        json=[{"month": "2025-02-01", "amount": "1000"}],
    )
    pmo = await client.get(
        f"/projects/{project}/escalation/pmo-periods", headers=bearer(alone, MANAGER)
    )

    assert setup.status_code == 200, setup.text
    assert periods.status_code == 200, periods.text
    assert pmo.status_code == 403, pmo.text
    assert pmo.json()["code"] == "module_not_licensed"

    other = await make_project(owner_engine, store, pmo_only)
    denied = await client.put(
        f"/projects/{other}/escalation",
        headers=bearer(pmo_only, MANAGER),
        json=body,
    )

    assert denied.status_code == 403, denied.text
    assert denied.json()["code"] == "module_not_licensed"
