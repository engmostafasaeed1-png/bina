"""Database-level tenant isolation for the project tables, independent of the API layer."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import tenant_session

TABLES = ["projects", "contracts", "contract_documents", "letters"]


@pytest.mark.parametrize("table", TABLES)
async def test_tables_force_row_level_security(owner_engine: AsyncEngine, table: str) -> None:
    async with owner_engine.connect() as conn:
        row = (
            await conn.execute(
                text("select relrowsecurity, relforcerowsecurity from pg_class where relname = :t"),
                {"t": table},
            )
        ).one()
    assert row.relrowsecurity is True
    assert row.relforcerowsecurity is True


async def test_other_tenant_sees_zero_rows(
    owner_engine: AsyncEngine, app_engine_reset: None
) -> None:
    tenant_a, tenant_b, project_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "insert into projects (id, tenant_id, name, code, created_by) "
                "values (:id, :t, 'P', 'C', 'u')"
            ),
            {"id": project_id, "t": tenant_a},
        )
    try:
        async with tenant_session(tenant_a) as session:
            own = (await session.execute(text("select count(*) from projects"))).scalar_one()
        async with tenant_session(tenant_b) as session:
            other = (await session.execute(text("select count(*) from projects"))).scalar_one()
        assert own == 1
        assert other == 0
    finally:
        async with owner_engine.begin() as conn:
            await conn.execute(text("delete from projects where id = :id"), {"id": project_id})
