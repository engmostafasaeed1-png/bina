"""API enforcement of the licence: ``module_guard`` next to ``require_roles``.

``module_guard(scope)`` is a router-level dependency. Roles and seats are separate checks and
both must pass: the guard answers 403 ``module_not_licensed``, ``licence_expired_read_only`` or
``no_seat``; ``require_roles`` then answers 403 ``forbidden``. A viewer needs no seat, so a
viewer-only user falls through to ``require_roles``.

Deadlines are never switched off for a licence reason, so ``DEADLINE_EXEMPT`` routes skip the
two licence-*state* checks (module dropped, read-only). A seat is still needed, except while the
tenant has no licence at all (status ``none``): a tenant upgraded with Plan 02 deadlines running
must be able to mark them sent before its first licence is uploaded, so the role alone decides
there. Marking a clock
sent may propose follow-on clocks (``clocks.mark_sent``); that is allowed, because nobody can
confirm them while the licence is read-only or the module is dropped (confirming is a normal
write and is refused).
"""

from collections.abc import Awaitable, Callable
from typing import Annotated, Final

from fastapi import Depends, Request
from fastapi.responses import JSONResponse

from app.audit import record_event
from app.auth import CurrentUser, current_user
from app.db import tenant_session
from app.licensing import state
from app.licensing.catalogue import READABLE_WHEN_DROPPED, ModuleKey, Scope

MESSAGES: Final[dict[str, str]] = {
    "module_not_licensed": "Your company's licence doesn't include this module.",
    "no_seat": "You don't have a seat in this module. Ask your admin for a seat.",
    "licence_expired_read_only": (
        "Your licence has expired. Project 3D AI is read-only: you can view and export, but not "
        "create or change anything. New deadlines are no longer tracked."
    ),
}

# (method, route path) pairs that stay open when the licence is read-only or notices is dropped.
DEADLINE_EXEMPT: Final = frozenset(
    {
        ("POST", "/clocks/{clock_id}/signed-copy"),
        ("POST", "/clocks/{clock_id}/sent"),
        # Recording when the other side's notice arrived (ruling T5-R4).
        ("POST", "/clocks/{clock_id}/received"),
    }
)
READ_METHODS: Final = frozenset({"GET", "HEAD"})


class LicenceDenied(Exception):
    """The licence refuses this request; ``code`` is one of ``MESSAGES``."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


async def licence_denied_handler(request: Request, exc: Exception) -> JSONResponse:
    code = exc.code if isinstance(exc, LicenceDenied) else "module_not_licensed"
    return JSONResponse(status_code=403, content={"detail": MESSAGES[code], "code": code})


async def _audit_denial(user: CurrentUser, request: Request, code: str, scope: Scope) -> None:
    # Its own transaction: the refusal must stay even though the request ends in an error.
    async with tenant_session(user.tenant_id) as session:
        await record_event(
            session,
            user,
            action="licence.denied",
            target_type="route",
            target_id=request.url.path,
            outcome="refused",
            data={"code": code, "scope": scope},
        )


async def _refusal(user: CurrentUser, request: Request, scope: Scope, exempt: bool) -> str | None:
    """The denial code for this request, or None when the licence lets it through."""
    from app.licensing import seats  # seats imports app.directory, whose router uses this guard

    write = request.method not in READ_METHODS
    async with tenant_session(user.tenant_id) as session:
        ent = await state.load_entitlements(session, user.tenant_id)
        if scope == "core":
            return "licence_expired_read_only" if write and ent.read_only else None
        module: ModuleKey = scope
        if not write:
            readable = module in ent.licensed or (
                module in READABLE_WHEN_DROPPED and module in ent.ever_licensed
            )
            return None if readable else "module_not_licensed"
        if not exempt:
            if module not in ent.licensed:
                return "module_not_licensed"
            if ent.read_only:
                return "licence_expired_read_only"
        if exempt and ent.status == "none":
            return None  # the role check (require_roles) still applies
        if seats.needs_seat(user.roles) and not await seats.has_seat(
            session, ent, user.user_id, module
        ):
            return "no_seat"
    return None


def module_guard(scope: Scope) -> Callable[..., Awaitable[None]]:
    """Router-level dependency enforcing the licence for ``scope`` (a module key or ``core``)."""

    async def dependency(
        request: Request, user: Annotated[CurrentUser, Depends(current_user)]
    ) -> None:
        route = request.scope.get("route")
        exempt = (request.method, getattr(route, "path", "")) in DEADLINE_EXEMPT
        code = await _refusal(user, request, scope, exempt)
        if code is not None:
            await _audit_denial(user, request, code, scope)
            raise LicenceDenied(code)

    dependency.module_guard_scope = scope  # type: ignore[attr-defined]  # the route-walk test
    return dependency


def any_module_guard(*scopes: ModuleKey) -> Callable[..., Awaitable[None]]:
    """Like ``module_guard`` for a route that either of several modules may use.

    The request passes when the first scope that is licensed passes ``_refusal`` (seat and
    read-only checks included). Otherwise it is refused with the code ``_refusal`` gave for the
    first scope, and that denial is audited.
    """
    assert scopes, "any_module_guard needs at least one scope"

    async def dependency(
        request: Request, user: Annotated[CurrentUser, Depends(current_user)]
    ) -> None:
        route = request.scope.get("route")
        exempt = (request.method, getattr(route, "path", "")) in DEADLINE_EXEMPT
        first: str | None = None
        for scope in scopes:
            code = await _refusal(user, request, scope, exempt)
            if code is None:
                return
            if first is None:
                first = code
        assert first is not None
        await _audit_denial(user, request, first, scopes[0])
        raise LicenceDenied(first)

    dependency.module_guard_scope = scopes[0]  # type: ignore[attr-defined]  # the route-walk test
    return dependency
