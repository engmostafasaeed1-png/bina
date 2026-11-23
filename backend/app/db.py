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


class UnsafeDatabaseRoleError(RuntimeError):
    """The runtime database role would bypass row-level security."""


async def check_runtime_role(engine: AsyncEngine) -> None:
    """Refuse to run as a role that bypasses row-level security (superuser or BYPASSRLS).

    Tenant isolation lives in Postgres policies, which such a role silently ignores.
    """
    async with engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "select current_user as name, rolsuper, rolbypassrls "
                    "from pg_roles where rolname = current_user"
                )
            )
        ).one()
    if row.rolsuper or row.rolbypassrls:
        raise UnsafeDatabaseRoleError(
            f"The runtime database role {row.name!r} bypasses row-level security "
            "(superuser or BYPASSRLS). Point BINA_DATABASE_URL at the bina_app role."
        )
