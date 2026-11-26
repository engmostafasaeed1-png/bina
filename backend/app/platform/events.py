"""The platform event log: who did what to the platform, append only."""

from typing import Any

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

_INSERT = text(
    "insert into platform_events (actor, action, subject, data) "
    "values (:actor, :action, :subject, :data)"
).bindparams(bindparam("data", type_=JSONB))


async def record_platform_event(
    session: AsyncSession, actor: str, action: str, subject: str, data: dict[str, Any]
) -> None:
    """Append one row in the caller's transaction (it rolls back with it).

    Never put secrets in ``data``. The table is insert/select-only for the runtime role.
    """
    await session.execute(
        _INSERT, {"actor": actor, "action": action, "subject": subject, "data": data}
    )


async def record_platform_event_now(
    owner_engine: AsyncEngine, actor: str, action: str, subject: str, data: dict[str, Any]
) -> None:
    """Append one row in a transaction of its own, for the CLIs (they run as the table owner)."""
    async with AsyncSession(owner_engine) as session, session.begin():
        await record_platform_event(session, actor, action, subject, data)
