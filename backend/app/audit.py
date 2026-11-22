from typing import Any, Literal

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import CurrentUser

_INSERT = text(
    "insert into audit_events (tenant_id, actor_id, action, target_type, target_id, outcome, data) "
    "values (:tenant_id, :actor_id, :action, :target_type, :target_id, :outcome, :data)"
).bindparams(bindparam("data", type_=JSONB(none_as_null=True)))


async def record_event(
    session: AsyncSession,
    user: CurrentUser,
    action: str,
    target_type: str,
    target_id: str,
    outcome: Literal["ok", "failed", "refused"] = "ok",
    data: dict[str, Any] | None = None,
) -> None:
    """Append one audit row in the caller's tenant transaction (rolls back with it).

    ``session`` must come from ``tenant_session(user.tenant_id)``; row-level security rejects
    rows for any other tenant. The table is insert/select-only for the runtime role.
    """
    await session.execute(
        _INSERT,
        {
            "tenant_id": user.tenant_id,
            "actor_id": user.user_id,
            "action": action,
            "target_type": target_type,
            "target_id": target_id,
            "outcome": outcome,
            "data": data,
        },
    )
