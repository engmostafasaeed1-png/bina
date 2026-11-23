"""Projects, contracts and contract documents through the real API and auth."""

import uuid

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.jwt_helpers import make_token
from tests.projects.conftest import insert_document

pytestmark = pytest.mark.usefixtures("oidc_patched")

CONTRACT = {
    "title": "Main works",
    "form": "fidic_2017_red",
    "governing_language": "en",
    "governing_law": "SA",
}


def auth(tenant: uuid.UUID, *roles: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {make_token(tenant, list(roles))}"}


async def audit_actions(owner_engine: AsyncEngine, tenant: uuid.UUID) -> list[str]:
    async with owner_engine.connect() as conn:
        rows = await conn.execute(
            text("select action from audit_events where tenant_id = :t order by id"),
            {"t": tenant},
        )
        return list(rows.scalars())


async def create_project(client: httpx.AsyncClient, tenant: uuid.UUID) -> str:
    r = await client.post(
        "/projects",
        headers=auth(tenant, "contracts_manager"),
        json={"name": "Tower", "code": "TWR-1"},
    )
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


async def create_contract(
    client: httpx.AsyncClient, tenant: uuid.UUID, project_id: str, **overrides: str
) -> dict[str, object]:
    r = await client.post(
        f"/projects/{project_id}/contracts",
        headers=auth(tenant, "contracts_manager"),
        json={**CONTRACT, **overrides},
    )
    assert r.status_code == 201, r.text
    body: dict[str, object] = r.json()
    return body


async def test_create_project_and_main_contract(
    client: httpx.AsyncClient, project_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = project_tenants[0]
    project_id = await create_project(client, tenant)
    contract = await create_contract(client, tenant, project_id)
    assert contract["is_main"] is True
    assert contract["has_general_conditions"] is False
    assert contract["documents"] == []

    listed = await client.get("/projects", headers=auth(tenant, "viewer"))
    assert [p["id"] for p in listed.json()] == [project_id]
    fetched = await client.get(f"/contracts/{contract['id']}", headers=auth(tenant, "viewer"))
    assert fetched.status_code == 200
    assert fetched.json()["form"] == "fidic_2017_red"

    assert await audit_actions(owner_engine, tenant) == ["project.created", "contract.created"]


async def test_second_contract_is_not_main(
    client: httpx.AsyncClient, project_tenants: list[uuid.UUID]
) -> None:
    tenant = project_tenants[0]
    project_id = await create_project(client, tenant)
    first = await create_contract(client, tenant, project_id)
    second = await create_contract(client, tenant, project_id, title="Variation 1", form="other")
    assert (first["is_main"], second["is_main"]) == (True, False)


async def test_list_project_contracts_main_first(
    client: httpx.AsyncClient, project_tenants: list[uuid.UUID]
) -> None:
    tenant, other = project_tenants[0], project_tenants[1]
    project_id = await create_project(client, tenant)
    main = await create_contract(client, tenant, project_id)
    sub = await create_contract(client, tenant, project_id, title="Subcontract", form="other")

    listed = await client.get(f"/projects/{project_id}/contracts", headers=auth(tenant, "viewer"))
    assert listed.status_code == 200
    assert [c["id"] for c in listed.json()] == [main["id"], sub["id"]]
    assert listed.json()[0]["is_main"] is True
    assert "has_general_conditions" in listed.json()[0]

    hidden = await client.get(f"/projects/{project_id}/contracts", headers=auth(other, "viewer"))
    assert hidden.status_code == 404
    missing = await client.get(
        f"/projects/{uuid.uuid4()}/contracts", headers=auth(tenant, "viewer")
    )
    assert missing.status_code == 404


async def test_invalid_contract_form_is_rejected(
    client: httpx.AsyncClient, project_tenants: list[uuid.UUID]
) -> None:
    tenant = project_tenants[0]
    project_id = await create_project(client, tenant)
    r = await client.post(
        f"/projects/{project_id}/contracts",
        headers=auth(tenant, "contracts_manager"),
        json={**CONTRACT, "form": "nec4"},
    )
    assert r.status_code == 422


async def test_attach_document_with_role(
    client: httpx.AsyncClient, project_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = project_tenants[0]
    project_id = await create_project(client, tenant)
    contract = await create_contract(client, tenant, project_id)
    doc_id = await insert_document(owner_engine, tenant, title="General Conditions", pages=40)
    path = f"/contracts/{contract['id']}/documents/{doc_id}"

    r = await client.put(
        path, headers=auth(tenant, "contracts_manager"), json={"role": "general_conditions"}
    )
    assert r.status_code == 200, r.text
    assert r.json()["has_general_conditions"] is True
    assert r.json()["documents"] == [
        {
            "document_id": str(doc_id),
            "title": "General Conditions",
            "role": "general_conditions",
            "page_count": 40,
        }
    ]

    # PUT again changes the role instead of failing.
    r = await client.put(path, headers=auth(tenant, "contracts_manager"), json={"role": "appendix"})
    assert r.status_code == 200
    assert r.json()["documents"][0]["role"] == "appendix"
    assert r.json()["has_general_conditions"] is False

    r = await client.delete(path, headers=auth(tenant, "contracts_manager"))
    assert r.status_code == 204
    fetched = await client.get(f"/contracts/{contract['id']}", headers=auth(tenant, "viewer"))
    assert fetched.json()["documents"] == []

    actions = await audit_actions(owner_engine, tenant)
    assert actions.count("contract.document_attached") == 2


async def test_has_general_conditions_false_without_gc(
    client: httpx.AsyncClient, project_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = project_tenants[0]
    project_id = await create_project(client, tenant)
    contract = await create_contract(client, tenant, project_id)
    doc_id = await insert_document(owner_engine, tenant)
    r = await client.put(
        f"/contracts/{contract['id']}/documents/{doc_id}",
        headers=auth(tenant, "contracts_manager"),
        json={"role": "particular_conditions"},
    )
    assert r.status_code == 200
    assert r.json()["has_general_conditions"] is False


async def test_cannot_attach_other_tenants_document(
    client: httpx.AsyncClient, project_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant_a, tenant_b = project_tenants
    project_id = await create_project(client, tenant_a)
    contract = await create_contract(client, tenant_a, project_id)
    foreign_doc = await insert_document(owner_engine, tenant_b)

    r = await client.put(
        f"/contracts/{contract['id']}/documents/{foreign_doc}",
        headers=auth(tenant_a, "contracts_manager"),
        json={"role": "appendix"},
    )
    assert r.status_code == 404

    # Even bypassing RLS and the API, the composite foreign key refuses the link.
    with pytest.raises(IntegrityError):
        async with owner_engine.begin() as conn:
            await conn.execute(
                text(
                    "insert into contract_documents (tenant_id, contract_id, document_id, role) "
                    "values (:t, :c, :d, 'appendix')"
                ),
                {"t": tenant_a, "c": contract["id"], "d": foreign_doc},
            )


async def test_tenant_b_cannot_see_tenant_a_project(
    client: httpx.AsyncClient, project_tenants: list[uuid.UUID]
) -> None:
    tenant_a, tenant_b = project_tenants
    project_id = await create_project(client, tenant_a)
    contract = await create_contract(client, tenant_a, project_id)

    assert (await client.get("/projects", headers=auth(tenant_b, "viewer"))).json() == []
    r = await client.get(f"/contracts/{contract['id']}", headers=auth(tenant_b, "viewer"))
    assert r.status_code == 404
    r = await client.post(
        f"/projects/{project_id}/contracts",
        headers=auth(tenant_b, "contracts_manager"),
        json=CONTRACT,
    )
    assert r.status_code == 404


async def test_viewer_cannot_create_project(
    client: httpx.AsyncClient, project_tenants: list[uuid.UUID]
) -> None:
    tenant = project_tenants[0]
    for role in ("viewer", "project_user"):
        r = await client.post(
            "/projects", headers=auth(tenant, role), json={"name": "Tower", "code": "T"}
        )
        assert r.status_code == 403
        assert r.json()["code"] == "forbidden"
    assert (await client.get("/projects", headers=auth(tenant, "viewer"))).json() == []
