"""Tenant isolation and integrity of the PMO tables, as the runtime role and as the owner."""

import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import tenant_session
from tests.pmo.conftest import bearer, seed_project, token, upload, xer_bytes

CM = "contracts_manager"


async def seed_import(
    owner_engine: AsyncEngine, tenant: uuid.UUID, project: uuid.UUID
) -> uuid.UUID:
    import_id = uuid.uuid4()
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "insert into pmo_projects (tenant_id, project_id, currency, updated_by) "
                "values (:t, :p, 'SAR', 'u')"
            ),
            {"t": tenant, "p": project},
        )
        await conn.execute(
            text(
                "insert into pmo_imports (id, tenant_id, project_id, source_kind, created_by) "
                "values (:i, :t, :p, 'p6_xer', 'u')"
            ),
            {"i": import_id, "t": tenant, "p": project},
        )
        await conn.execute(
            text(
                "insert into pmo_import_files (tenant_id, project_id, import_id, role, filename, "
                "storage_key, size_bytes, sha256) "
                "values (:t, :p, :i, 'primary', 'a.xer', 'k', 1, :sha)"
            ),
            {"t": tenant, "p": project, "i": import_id, "sha": uuid.uuid4().hex},
        )
    return import_id


async def count(tenant: uuid.UUID, table: str) -> int:
    async with tenant_session(tenant) as session:
        return int((await session.execute(text(f"select count(*) from {table}"))).scalar_one())


async def test_tenant_b_cannot_see_tenant_a_imports(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    a, b = pmo_tenants
    project_a = await seed_project(a)
    path = tmp_path / "a.xer"
    path.write_bytes(xer_bytes())
    created = await upload(client, token(a, CM), project_a, "p6_xer", path)
    import_id = created.json()["import_id"]
    await client.put(
        f"/projects/{project_a}/pmo/settings",
        headers=bearer(a, CM),
        json={"currency": "SAR"},
    )

    shown = await client.get(f"/pmo/imports/{import_id}", headers=bearer(b, CM))
    listing = await client.get(f"/projects/{project_a}/pmo/imports", headers=bearer(b, CM))
    settings = await client.get(f"/projects/{project_a}/pmo/settings", headers=bearer(b, CM))
    upload_to = await upload(client, token(b, CM), project_a, "p6_xer", path)

    assert (shown.status_code, shown.json()["code"]) == (404, "import_not_found")
    assert (listing.status_code, listing.json()["code"]) == (404, "project_not_found")
    assert settings.status_code == 404
    assert upload_to.status_code == 404
    for table in ("pmo_projects", "pmo_imports", "pmo_import_files"):
        assert await count(a, table) == 1, table
        assert await count(b, table) == 0, table  # row-level security hides them


async def test_runtime_role_cannot_write_another_tenants_rows(
    pmo_tenants: list[uuid.UUID],
) -> None:
    a, b = pmo_tenants
    project_a = await seed_project(a)

    with pytest.raises(DBAPIError):  # the policy's with-check
        async with tenant_session(b) as session:
            await session.execute(
                text(
                    "insert into pmo_imports (tenant_id, project_id, source_kind, created_by) "
                    "values (:t, :p, 'p6_xer', 'u')"
                ),
                {"t": a, "p": project_a},
            )


@pytest.mark.parametrize(
    ("sql", "params"),
    [
        (
            "insert into pmo_projects (tenant_id, project_id, currency, updated_by) "
            "values (:t, :p, 'sar', 'u')",
            {},
        ),
        (
            "insert into pmo_projects (tenant_id, project_id, erp_system, updated_by) "
            "values (:t, :p, 'excel', 'u')",
            {},
        ),
        (
            "insert into pmo_imports (tenant_id, project_id, source_kind, created_by) "
            "values (:t, :p, 'oracle', 'u')",
            {},
        ),
        (
            "insert into pmo_imports (tenant_id, project_id, source_kind, status, created_by) "
            "values (:t, :p, 'erp', 'running', 'u')",
            {},
        ),
    ],
)
async def test_check_constraints(
    pmo_tenants: list[uuid.UUID], owner_engine: AsyncEngine, sql: str, params: dict[str, Any]
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)

    with pytest.raises(IntegrityError):
        async with owner_engine.begin() as conn:
            await conn.execute(text(sql), {"t": tenant, "p": project, **params})


async def test_children_reach_their_parents_through_composite_keys(
    pmo_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    a, b = pmo_tenants
    project_a = await seed_project(a)
    project_b = await seed_project(b)
    import_a = await seed_import(owner_engine, a, project_a)

    with pytest.raises(IntegrityError):  # tenant B's import pointing at tenant A's project
        async with owner_engine.begin() as conn:
            await conn.execute(
                text(
                    "insert into pmo_imports (tenant_id, project_id, source_kind, created_by) "
                    "values (:t, :p, 'p6_xer', 'u')"
                ),
                {"t": b, "p": project_a},
            )
    with pytest.raises(IntegrityError):  # a file of tenant B on tenant A's import
        async with owner_engine.begin() as conn:
            await conn.execute(
                text(
                    "insert into pmo_import_files (tenant_id, project_id, import_id, role, "
                    "filename, storage_key, size_bytes, sha256) "
                    "values (:t, :p, :i, 'primary', 'a', 'k', 1, 'h')"
                ),
                {"t": b, "p": project_b, "i": import_a},
            )
    with pytest.raises(IntegrityError):  # a file whose project differs from its import's
        async with owner_engine.begin() as conn:
            other = await seed_project(a)
            await conn.execute(
                text(
                    "insert into pmo_import_files (tenant_id, project_id, import_id, role, "
                    "filename, storage_key, size_bytes, sha256) "
                    "values (:t, :p, :i, 'primary', 'a', 'k', 1, 'h2')"
                ),
                {"t": a, "p": other, "i": import_a},
            )


async def test_active_sha256_is_unique_per_project_but_inactive_copies_are_allowed(
    pmo_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    import_id = await seed_import(owner_engine, tenant, project)

    async def add(sha: str, active: bool) -> None:
        async with owner_engine.begin() as conn:
            await conn.execute(
                text(
                    "insert into pmo_import_files (tenant_id, project_id, import_id, role, "
                    "filename, storage_key, size_bytes, sha256, active) "
                    "values (:t, :p, :i, 'attachments', 'a', 'k', 1, :s, :a)"
                ),
                {"t": tenant, "p": project, "i": import_id, "s": sha, "a": active},
            )

    await add("same", True)
    with pytest.raises(IntegrityError):
        await add("same", True)
    await add("same", False)
    await add("same", False)


async def test_jobs_accept_the_pmo_import_kind(
    pmo_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("insert into jobs (tenant_id, kind, ref_id) values (:t, 'pmo_import', :r)"),
            {"t": pmo_tenants[0], "r": uuid.uuid4()},
        )
    with pytest.raises(IntegrityError):
        async with owner_engine.begin() as conn:
            await conn.execute(
                text("insert into jobs (tenant_id, kind, ref_id) values (:t, 'nope', :r)"),
                {"t": pmo_tenants[0], "r": uuid.uuid4()},
            )
