"""Database safety rails: the runtime role, RLS on every tenant table, read-only tenants."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.config import get_settings
from app.db import UnsafeDatabaseRoleError, check_runtime_role, get_engine, tenant_session
from app.documents.storage import ObjectStore
from app.main import create_app


async def test_runtime_role_bina_app_passes_the_check(
    owner_engine: AsyncEngine, app_engine_reset: None
) -> None:
    await check_runtime_role(get_engine())


async def test_owner_role_is_refused(owner_engine: AsyncEngine) -> None:
    with pytest.raises(UnsafeDatabaseRoleError, match="bypasses row-level security"):
        await check_runtime_role(owner_engine)


async def test_app_refuses_to_start_when_runtime_url_is_the_owner(
    owner_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    def must_not_run(*args: object, **kwargs: object) -> None:
        raise AssertionError("startup continued past the role check")

    monkeypatch.setenv("BINA_DATABASE_URL", get_settings().database_owner_url)
    monkeypatch.setattr(ObjectStore, "from_settings", must_not_run)
    get_settings.cache_clear()
    get_engine.cache_clear()
    app = create_app()
    try:
        with pytest.raises(UnsafeDatabaseRoleError):
            async with app.router.lifespan_context(app):
                pass
    finally:
        await get_engine().dispose()
        get_engine.cache_clear()
        get_settings.cache_clear()


async def test_every_tenant_table_forces_row_level_security(owner_engine: AsyncEngine) -> None:
    async with owner_engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "select c.relname, c.relrowsecurity, c.relforcerowsecurity "
                    "from pg_class c "
                    "join pg_namespace n on n.oid = c.relnamespace "
                    "join pg_attribute a on a.attrelid = c.oid "
                    "where n.nspname = 'public' and c.relkind in ('r', 'p') "
                    "and a.attname = 'tenant_id' and not a.attisdropped"
                )
            )
        ).all()
    tables = {row.relname: (row.relrowsecurity, row.relforcerowsecurity) for row in rows}

    assert {"audit_events", "documents", "questions"} <= tables.keys()
    # ai_usage (0030) and ai_company_pins (0031) are platform tables: they record which company
    # a call or a pin is for, but the platform owner reads them across companies, so neither has
    # a tenant policy.
    platform_tables = {"ai_usage", "ai_company_pins"}
    unprotected = sorted(
        name
        for name, flags in tables.items()
        if flags != (True, True) and name not in platform_tables
    )
    assert unprotected == []


async def test_runtime_role_can_read_but_not_write_tenants(
    owner_engine: AsyncEngine, app_engine_reset: None
) -> None:
    tenant = uuid.uuid4()
    async with tenant_session(tenant) as session:
        await session.execute(text("select count(*) from tenants"))
    for statement in (
        "insert into tenants (name, country) values ('x', 'SA')",
        "update tenants set name = 'x'",
        "delete from tenants",
    ):
        with pytest.raises(DBAPIError, match="permission denied for table tenants"):
            async with tenant_session(tenant) as session:
                await session.execute(text(statement))
