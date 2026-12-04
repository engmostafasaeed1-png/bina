"""The contract role of a project (developer fit): stored, defaulted, audited when changed."""

import uuid

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import tenant_session
from tests.jwt_helpers import make_token
from tests.projects.conftest import client, oidc_patched, project_tenants, store, tenants

__all__ = ["client", "oidc_patched", "project_tenants", "store", "tenants"]

pytestmark = pytest.mark.usefixtures("oidc_patched")


def auth(tenant: uuid.UUID, *roles: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {make_token(tenant, list(roles))}"}


async def make_project(
    client: httpx.AsyncClient, tenant: uuid.UUID, **extra: str
) -> dict[str, object]:
    r = await client.post(
        "/projects",
        headers=auth(tenant, "contracts_manager"),
        json={"name": "Tower", "code": "TWR-1", **extra},
    )
    assert r.status_code == 201, r.text
    body: dict[str, object] = r.json()
    return body


async def role_events(owner_engine: AsyncEngine, tenant: uuid.UUID) -> list[dict[str, str]]:
    async with owner_engine.connect() as conn:
        rows = await conn.execute(
            text(
                "select data from audit_events where tenant_id = :t "
                "and action = 'project.contract_role_changed' order by id"
            ),
            {"t": tenant},
        )
        return [row.data for row in rows]


async def test_existing_projects_default_to_contractor(
    project_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    """A project inserted without a role (as every row before 0025 was) reads back contractor.

    The suite has no migration-downgrade harness, so this checks the column default that
    migration 0025 gives existing rows.
    """
    project_id = uuid.uuid4()
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "insert into projects (id, tenant_id, name, code, created_by) "
                "values (:id, :t, 'Old', 'OLD-1', 'u')"
            ),
            {"id": project_id, "t": project_tenants[0]},
        )
        role = (
            await conn.execute(
                text("select contract_role from projects where id = :id"), {"id": project_id}
            )
        ).scalar_one()
    assert role == "contractor"


async def test_a_new_project_is_a_developer_project_unless_told(
    client: httpx.AsyncClient, project_tenants: list[uuid.UUID]
) -> None:
    tenant = project_tenants[0]
    default = await make_project(client, tenant)
    assert default["contract_role"] == "employer"
    builder = await make_project(client, tenant, contract_role="contractor")
    assert builder["contract_role"] == "contractor"

    listed = await client.get("/projects", headers=auth(tenant, "viewer"))
    assert {p["id"]: p["contract_role"] for p in listed.json()} == {
        default["id"]: "employer",
        builder["id"]: "contractor",
    }
    # A project without claims says so (the Claims tab then follows the role alone).
    assert default["has_claims"] is False
    assert all(p["has_claims"] is False for p in listed.json())


async def test_change_role_is_audited(
    client: httpx.AsyncClient, project_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = project_tenants[0]
    project = await make_project(client, tenant, contract_role="contractor")
    r = await client.put(
        f"/projects/{project['id']}/contract-role",
        headers=auth(tenant, "contracts_manager"),
        json={"contract_role": "employer_agent"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["contract_role"] == "employer_agent"
    assert await role_events(owner_engine, tenant) == [
        {"from": "contractor", "to": "employer_agent"}
    ]


async def test_admin_can_change_role(
    client: httpx.AsyncClient, project_tenants: list[uuid.UUID]
) -> None:
    tenant = project_tenants[0]
    project = await make_project(client, tenant)
    r = await client.put(
        f"/projects/{project['id']}/contract-role",
        headers=auth(tenant, "admin"),
        json={"contract_role": "employer"},
    )
    assert r.status_code == 200, r.text


async def test_same_role_no_audit(
    client: httpx.AsyncClient, project_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = project_tenants[0]
    project = await make_project(client, tenant, contract_role="employer")
    r = await client.put(
        f"/projects/{project['id']}/contract-role",
        headers=auth(tenant, "contracts_manager"),
        json={"contract_role": "employer"},
    )
    assert r.status_code == 200
    assert r.json()["contract_role"] == "employer"
    assert await role_events(owner_engine, tenant) == []


async def test_invalid_role_422(
    client: httpx.AsyncClient, project_tenants: list[uuid.UUID]
) -> None:
    tenant = project_tenants[0]
    project = await make_project(client, tenant)
    r = await client.put(
        f"/projects/{project['id']}/contract-role",
        headers=auth(tenant, "contracts_manager"),
        json={"contract_role": "owner"},
    )
    assert r.status_code == 422
    r = await client.post(
        "/projects",
        headers=auth(tenant, "contracts_manager"),
        json={"name": "X", "code": "X", "contract_role": "owner"},
    )
    assert r.status_code == 422


@pytest.mark.parametrize("role", ["project_user", "viewer"])
async def test_project_user_and_viewer_forbidden(
    client: httpx.AsyncClient, project_tenants: list[uuid.UUID], role: str
) -> None:
    tenant = project_tenants[0]
    project = await make_project(client, tenant)
    r = await client.put(
        f"/projects/{project['id']}/contract-role",
        headers=auth(tenant, role),
        json={"contract_role": "employer"},
    )
    assert r.status_code == 403
    assert r.json()["code"] == "forbidden"


async def test_unknown_project_404(
    client: httpx.AsyncClient, project_tenants: list[uuid.UUID]
) -> None:
    r = await client.put(
        f"/projects/{uuid.uuid4()}/contract-role",
        headers=auth(project_tenants[0], "contracts_manager"),
        json={"contract_role": "employer"},
    )
    assert r.status_code == 404
    assert r.json()["detail"] == "Project not found."


async def test_tenant_isolation(
    client: httpx.AsyncClient, project_tenants: list[uuid.UUID]
) -> None:
    project = await make_project(client, project_tenants[0])
    r = await client.put(
        f"/projects/{project['id']}/contract-role",
        headers=auth(project_tenants[1], "contracts_manager"),
        json={"contract_role": "employer"},
    )
    assert r.status_code == 404
    assert r.json()["detail"] == "Project not found."


async def test_runtime_role_cannot_bypass_check(
    client: httpx.AsyncClient, project_tenants: list[uuid.UUID], app_engine_reset: None
) -> None:
    tenant = project_tenants[0]
    project = await make_project(client, tenant)
    with pytest.raises(DBAPIError, match="projects_contract_role_check"):
        async with tenant_session(tenant) as session:
            await session.execute(
                text("update projects set contract_role = 'owner' where id = :id"),
                {"id": uuid.UUID(str(project["id"]))},
            )
