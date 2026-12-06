"""The ``offplan_escrow`` licence is sold alone: P6 import works with it, nothing else of PMO."""

import uuid
from pathlib import Path

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.licensing.jobs import job_skip_reason
from tests.licensing.conftest import accept
from tests.pmo.conftest import bearer, seed_pmo_settings, seed_project, token, upload, xer_bytes

pytestmark = [
    pytest.mark.real_licence,
    pytest.mark.usefixtures("oidc_patched", "lic_tenants", "pmo_tenants"),
]

SUB = "cm"
ROLE = "contracts_manager"


async def _licence(tenant: uuid.UUID, owner_engine: AsyncEngine, *modules: str) -> None:
    await accept(tenant, modules=list(modules), starts_on="2026-01-01", ends_on="2099-12-31")
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "insert into licence_seats (tenant_id, user_id, seat_key, assigned_by) "
                "values (:t, :u, 'pooled', 'u1')"
            ),
            {"t": tenant, "u": SUB},
        )


async def test_p6_upload_allowed_with_escrow_only(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    await _licence(tenant, owner_engine, "offplan_escrow")
    project = await seed_project(tenant)
    path = tmp_path / "update.xer"
    path.write_bytes(xer_bytes())

    r = await upload(client, token(tenant, ROLE, sub=SUB), project, "p6_xer", path)

    assert r.status_code == 202, r.text


async def test_erp_upload_refused_with_escrow_only(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    await _licence(tenant, owner_engine, "offplan_escrow")
    project = await seed_project(tenant)
    await seed_pmo_settings(tenant, project)
    path = tmp_path / "cost.csv"
    path.write_text("a,b\n1,2\n")

    r = await upload(client, token(tenant, ROLE, sub=SUB), project, "erp", path)

    assert r.status_code == 403, r.text
    assert r.json()["code"] == "module_not_licensed"


async def test_pmo_cost_screen_locked_with_escrow_only(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = pmo_tenants[0]
    await _licence(tenant, owner_engine, "offplan_escrow")
    project = await seed_project(tenant)

    r = await client.get(
        f"/projects/{project}/pmo/cost/elements", headers=bearer(tenant, ROLE, sub=SUB)
    )

    assert r.status_code == 403, r.text
    assert r.json()["code"] == "module_not_licensed"


async def test_import_job_runs_with_escrow_only(
    pmo_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = pmo_tenants[0]
    await accept(tenant, modules=["offplan_escrow"], starts_on="2026-01-01", ends_on="2099-12-31")
    assert await job_skip_reason(tenant, "pmo_import") is None

    other = pmo_tenants[1]
    await accept(other, modules=["notices_claims"], starts_on="2026-01-01", ends_on="2099-12-31")
    assert await job_skip_reason(other, "pmo_import") == "module_not_licensed"


async def test_escrow_needs_its_licence(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = pmo_tenants[0]
    await _licence(tenant, owner_engine, "pmo")
    project = await seed_project(tenant)

    r = await client.get(f"/projects/{project}/escrow", headers=bearer(tenant, ROLE, sub=SUB))

    assert r.status_code == 403, r.text
    assert r.json()["code"] == "module_not_licensed"


async def test_escrow_only_tenant_can_poll_p6_import(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    await _licence(tenant, owner_engine, "offplan_escrow")
    project = await seed_project(tenant)
    path = tmp_path / "update.xer"
    path.write_bytes(xer_bytes())
    headers = bearer(tenant, ROLE, sub=SUB)
    up = await upload(client, token(tenant, ROLE, sub=SUB), project, "p6_xer", path)
    assert up.status_code == 202, up.text
    import_id = up.json()["import_id"]

    listed = await client.get(f"/projects/{project}/pmo/imports", headers=headers)
    one = await client.get(f"/pmo/imports/{import_id}", headers=headers)

    assert listed.status_code == 200, listed.text
    assert [i["id"] for i in listed.json()] == [import_id]
    assert one.status_code == 200, one.text
    # The rest of PMO stays locked for it.
    summary = await client.get(f"/projects/{project}/pmo/imports/summary", headers=headers)
    assert summary.status_code == 403
    assert summary.json()["code"] == "module_not_licensed"


async def test_escrow_only_tenant_lists_escrow_profiles_only(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    """The import screen and mapping editor of an escrow-only company read the escrow profiles;
    the ERP and other PMO profiles, and every other PMO read, stay behind ``pmo``."""
    tenant = pmo_tenants[0]
    await _licence(tenant, owner_engine, "offplan_escrow")
    project = await seed_project(tenant)
    headers = bearer(tenant, ROLE, sub=SUB)

    r = await client.get("/pmo/profiles", headers=headers)

    assert r.status_code == 200, r.text
    keys = {p["key"] for p in r.json()}
    assert keys == {"escrow_units", "escrow_payments", "escrow_statement"}
    summary = await client.get(f"/projects/{project}/pmo/imports/summary", headers=headers)
    assert summary.status_code == 403
    settings = await client.get(f"/projects/{project}/pmo/settings", headers=headers)
    assert settings.status_code == 403


async def test_pmo_tenant_lists_every_profile(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = pmo_tenants[0]
    await _licence(tenant, owner_engine, "pmo")
    headers = bearer(tenant, ROLE, sub=SUB)

    r = await client.get("/pmo/profiles", headers=headers)

    assert r.status_code == 200, r.text
    keys = {p["key"] for p in r.json()}
    assert {"escrow_units", "generic_lines", "aconex_mail_register"} <= keys


async def test_profiles_refused_with_neither_licence(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = pmo_tenants[0]
    await _licence(tenant, owner_engine, "notices_claims")

    r = await client.get("/pmo/profiles", headers=bearer(tenant, ROLE, sub=SUB))

    assert r.status_code == 403, r.text
    assert r.json()["code"] == "module_not_licensed"
