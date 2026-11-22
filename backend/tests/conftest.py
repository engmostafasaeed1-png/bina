"""Shared fixtures. DB tests need the Compose Postgres with `alembic upgrade head` applied.

They skip when the database refuses connections or times out. Set BINA_REQUIRE_DB=1 (CI does)
to fail instead of skip. Other errors, such as a wrong password, always fail.
"""

import os
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.config import get_settings
from app.db import get_engine

pytest_plugins = ["tests.jwt_helpers"]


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
async def app_engine_reset() -> AsyncIterator[None]:
    """Drop the cached runtime-role engine after the test (asyncpg pools are loop-bound)."""
    yield
    await get_engine().dispose()
    get_engine.cache_clear()
