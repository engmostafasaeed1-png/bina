from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import lru_cache
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from app.config import get_settings


@lru_cache
def get_engine() -> AsyncEngine:
    """Engine for the runtime role bina_app (no BYPASSRLS)."""
    return create_async_engine(get_settings().database_url, pool_pre_ping=True)


@asynccontextmanager
async def tenant_session(tenant_id: UUID) -> AsyncIterator[AsyncSession]:
    """Open a transaction scoped to one tenant; row-level security then hides other tenants.

    The setting is transaction-local (``set_config(..., true)`` is ``SET LOCAL`` with a bind
    parameter, which SET LOCAL itself does not accept). Commits on success, rolls back on error.
    """
    async with AsyncSession(get_engine(), expire_on_commit=False) as session, session.begin():
        await session.execute(
            text("select set_config('app.tenant_id', :tid, true)"), {"tid": str(tenant_id)}
        )
        yield session
