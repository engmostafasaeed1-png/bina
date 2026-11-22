"""Row-level security tests against the Compose Postgres (needs `alembic upgrade head` applied).

They skip when the database refuses connections or times out. Set BINA_REQUIRE_DB=1 (CI does)
to fail instead of skip. Other errors, such as a wrong password, always fail.
"""

import importlib.util
import os
import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.config import get_settings
from app.db import get_engine, tenant_session

_helpers_path = Path(__file__).resolve().parents[1] / "alembic" / "helpers.py"
_spec = importlib.util.spec_from_file_location("alembic_helpers", _helpers_path)
assert _spec and _spec.loader
_helpers = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_helpers)

TENANT_A = uuid.uuid4()
TENANT_B = uuid.uuid4()


@pytest_asyncio.fixture
async def owner_engine() -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(get_settings().database_owner_url)
    try:
        async with engine.connect() as conn:
            await conn.execute(text("select 1"))
    except OSError as exc:  # connection refused / timeout; auth or SQL errors propagate
        await engine.dispose()
        if os.environ.get("BINA_REQUIRE_DB") == "1":
            pytest.fail(f"Postgres required (BINA_REQUIRE_DB=1) but not reachable: {exc}")
        pytest.skip(f"Postgres not reachable (start it with docker compose up -d db): {exc}")
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture
async def probe(owner_engine: AsyncEngine) -> AsyncIterator[None]:
    async with owner_engine.begin() as conn:
        await conn.execute(text("drop table if exists probe"))
        await conn.execute(text("create table probe (tenant_id uuid not null, value text)"))
        for stmt in _helpers.tenant_rls_statements("probe"):
            await conn.execute(text(stmt))
        for tid, value in ((TENANT_A, "a-row"), (TENANT_B, "b-row")):
            await conn.execute(text("insert into probe values (:t, :v)"), {"t": tid, "v": value})
    yield
    async with owner_engine.begin() as conn:
        await conn.execute(text("drop table probe"))
    # asyncpg pools are bound to this test's event loop
    await get_engine().dispose()
    get_engine.cache_clear()


async def test_session_sees_only_own_tenant_rows(probe: None) -> None:
    async with tenant_session(TENANT_A) as session:
        rows = (await session.execute(text("select value from probe"))).scalars().all()
    assert rows == ["a-row"]


async def test_insert_for_other_tenant_is_rejected(probe: None) -> None:
    with pytest.raises(DBAPIError):
        async with tenant_session(TENANT_A) as session:
            await session.execute(text("insert into probe values (:t, 'x')"), {"t": TENANT_B})


async def test_no_tenant_set_returns_nothing(probe: None) -> None:
    # A tenant transaction first, so the pooled connection has a stale (empty) setting.
    async with tenant_session(TENANT_A) as session:
        await session.execute(text("select 1"))
    async with get_engine().connect() as conn:
        count = (await conn.execute(text("select count(*) from probe"))).scalar_one()
    assert count == 0
