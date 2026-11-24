"""PMO project settings: round trip, validation, roles, audit."""

import uuid

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.pmo.conftest import bearer, seed_project

BODY = {
    "currency": "SAR",
    "own_organisation": "Acme Contracting",
    "erp_system": "sap_s4hana",
    "erp_project_ref": "PRJ-100",
}


def url(project_id: uuid.UUID) -> str:
    return f"/projects/{project_id}/pmo/settings"


async def test_settings_round_trip_and_currency_validated(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    manager = bearer(tenant, "contracts_manager")

    empty = await client.get(url(project), headers=manager)
    assert empty.status_code == 200
    assert empty.json() == {
        "currency": None,
        "own_organisation": None,
        "erp_system": None,
        "erp_project_ref": None,
        "p6_project_code": None,
    }

    saved = await client.put(url(project), headers=manager, json=BODY)
    assert saved.status_code == 200
    assert saved.json() == {**BODY, "p6_project_code": None}
    assert (await client.get(url(project), headers=manager)).json() == {
        **BODY,
        "p6_project_code": None,
    }

    again = await client.put(url(project), headers=manager, json={**BODY, "currency": "USD"})
    assert again.json()["currency"] == "USD"  # a second save updates the one row

    lower = await client.put(url(project), headers=manager, json={**BODY, "currency": "sar"})
    assert lower.status_code == 422
    assert lower.json()["code"] == "invalid_currency"
    assert isinstance(lower.json()["detail"], str)

    odd_erp = await client.put(url(project), headers=manager, json={**BODY, "erp_system": "x"})
    assert odd_erp.status_code == 422
    assert odd_erp.json()["code"] == "invalid_erp_system"

    assert (await client.get(url(project), headers=manager)).json()["currency"] == "USD"


async def test_settings_blank_values_are_cleared_and_p6_code_is_read_only(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    manager = bearer(tenant, "contracts_manager")
    await client.put(url(project), headers=manager, json=BODY)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update pmo_projects set p6_project_code = 'P6-1' where project_id = :p"),
            {"p": project},
        )

    saved = await client.put(
        url(project),
        headers=manager,
        json={"currency": "", "own_organisation": "  ", "p6_project_code": "HACK"},
    )

    assert saved.status_code == 200
    assert saved.json() == {
        "currency": None,
        "own_organisation": None,
        "erp_system": None,
        "erp_project_ref": None,
        "p6_project_code": "P6-1",
    }


async def test_settings_need_contracts_manager(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)

    refused = await client.put(url(project), headers=bearer(tenant, "project_user"), json=BODY)
    viewer = await client.put(url(project), headers=bearer(tenant, "viewer"), json=BODY)
    allowed = await client.put(url(project), headers=bearer(tenant, "contracts_manager"), json=BODY)
    read = await client.get(url(project), headers=bearer(tenant, "viewer"))

    assert refused.status_code == 403
    assert refused.json()["code"] == "forbidden"
    assert viewer.status_code == 403
    assert allowed.status_code == 200
    assert read.status_code == 200
    assert read.json()["currency"] == "SAR"


async def test_settings_of_unknown_project_is_404(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]
) -> None:
    tenant = pmo_tenants[0]

    got = await client.get(url(uuid.uuid4()), headers=bearer(tenant, "contracts_manager"))
    put = await client.put(
        url(uuid.uuid4()), headers=bearer(tenant, "contracts_manager"), json=BODY
    )

    assert (got.status_code, got.json()["code"]) == (404, "project_not_found")
    assert (put.status_code, put.json()["code"]) == (404, "project_not_found")


async def test_settings_update_is_audited(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)

    await client.put(url(project), headers=bearer(tenant, "contracts_manager"), json=BODY)

    async with owner_engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "select actor_id, target_type, target_id from audit_events "
                    "where tenant_id = :t and action = 'pmo.settings.updated'"
                ),
                {"t": tenant},
            )
        ).all()
    assert [(r.actor_id, r.target_type, r.target_id) for r in rows] == [
        ("user-1", "project", str(project))
    ]


@pytest.mark.parametrize("method", ["get", "put"])
async def test_settings_need_sign_in(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID], method: str
) -> None:
    project = await seed_project(pmo_tenants[0])

    response = await client.request(method, url(project), json=BODY if method == "put" else None)

    assert response.status_code == 401
