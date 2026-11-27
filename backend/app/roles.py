from collections.abc import Awaitable, Callable
from typing import Annotated, Literal

from fastapi import Depends, Request
from fastapi.responses import JSONResponse

from app.audit import record_event
from app.auth import CurrentUser, current_user
from app.db import tenant_session

Role = Literal["admin", "contracts_manager", "project_user", "viewer"]

CAN_UPLOAD: tuple[Role, ...] = ("contracts_manager", "project_user")
CAN_DECIDE: tuple[Role, ...] = ("contracts_manager",)
CAN_READ: tuple[Role, ...] = ("contracts_manager", "project_user", "viewer")
# Cost figures (budget, actual cost, earned-value money) are read by every reader but a viewer
# (design 2026-11-27 §8a item 5). ``sees_cost`` says the same for a user who may read at all.
COST_ROLES: tuple[Role, ...] = ("contracts_manager", "project_user")

FORBIDDEN_MESSAGE = "You don't have permission to do this."


class ForbiddenError(Exception):
    """The signed-in user lacks every role the route allows."""


async def forbidden_handler(request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(status_code=403, content={"detail": FORBIDDEN_MESSAGE, "code": "forbidden"})


def holds_any(roles: frozenset[str], allowed: tuple[Role, ...]) -> bool:
    """The user holds one of ``allowed`` (``admin`` always counts), as ``require_roles`` checks."""
    return not roles.isdisjoint({"admin", *allowed})


def sees_cost(user: CurrentUser) -> bool:
    """False only for a user whose only company role is ``viewer``."""
    roles = set(user.roles)
    return not (
        "viewer" in roles and roles.isdisjoint({"admin", "contracts_manager", "project_user"})
    )


def require_roles(*allowed: Role) -> Callable[..., Awaitable[CurrentUser]]:
    """FastAPI dependency: the user must hold one of ``allowed`` (``admin`` always passes).

    A refusal is audited (``permission.denied``) in its own tenant transaction, then raised as
    ``ForbiddenError``, which the app turns into a 403 with code ``forbidden``.
    """

    async def dependency(
        request: Request, user: Annotated[CurrentUser, Depends(current_user)]
    ) -> CurrentUser:
        if holds_any(user.roles, allowed):
            return user
        async with tenant_session(user.tenant_id) as session:
            await record_event(
                session,
                user,
                action="permission.denied",
                target_type="route",
                target_id=request.url.path,
                outcome="refused",
            )
        raise ForbiddenError

    return dependency


# The cost reads: a viewer is refused (audited, 403 ``forbidden``) like any other role refusal.
COST_READERS = require_roles(*COST_ROLES)
