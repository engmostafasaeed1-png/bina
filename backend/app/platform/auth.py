"""The platform owner: the person who runs the product, not a company's administrator."""

from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import Depends

from app.auth import CurrentUser, current_user
from app.roles import ForbiddenError

PLATFORM_OWNER = "platform_owner"


def require_platform_owner() -> Callable[..., Awaitable[CurrentUser]]:
    """FastAPI dependency: the user must hold the realm role ``platform_owner``.

    Not built on ``require_roles``, which always lets ``admin`` through: a company's
    administrator must not reach the platform. A refusal is a 403 with code ``forbidden``.
    """

    async def dependency(user: Annotated[CurrentUser, Depends(current_user)]) -> CurrentUser:
        if PLATFORM_OWNER not in user.roles:
            raise ForbiddenError
        return user

    return dependency
