"""Liveness (``GET /health``) and readiness (``GET /health/ready``) for the load balancer.

Readiness checks the three things a request needs: the database (as the runtime role), the
object storage bucket and the sign-in service (Keycloak's OIDC discovery document). Each check
has a short timeout; the sign-in result is kept for a few seconds so frequent probes stay cheap.
The answer names each check with a short code only: never an exception message, URL or secret.
Neither route needs a sign-in or a licence.
"""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Final

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.auth import backchannel_url
from app.config import get_settings
from app.db import get_engine
from app.documents.storage import ObjectStore

logger = logging.getLogger(__name__)

DB_TIMEOUT_SECONDS: Final = 2.0
STORAGE_TIMEOUT_SECONDS: Final = 3.0
KEYCLOAK_TIMEOUT_SECONDS: Final = 2.0
KEYCLOAK_CACHE_SECONDS: Final = 5.0

OK: Final = "ok"
TIMEOUT: Final = "timeout"
UNAVAILABLE: Final = "unavailable"
NOT_STARTED: Final = "not_started"

router = APIRouter(tags=["health"])


class CheckFailed(Exception):
    """A check failed in a known way; ``code`` is the short answer shown for it."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


async def check_database() -> None:
    async with get_engine().connect() as conn:
        await conn.execute(text("select 1"))


async def check_object_storage(store: ObjectStore | None) -> None:
    if store is None:
        raise CheckFailed(NOT_STARTED)
    await store.ping()


# (checked at, code) of the last sign-in check, for KEYCLOAK_CACHE_SECONDS.
_keycloak_cache: tuple[float, str] | None = None


def clear_keycloak_cache() -> None:
    global _keycloak_cache
    _keycloak_cache = None


async def fetch_discovery(*, transport: httpx.AsyncBaseTransport | None = None) -> None:
    """GET the issuer's discovery document (over the internal URL when set); raise unless 200."""
    settings = get_settings()
    issuer = settings.oidc_issuer.rstrip("/")
    url = backchannel_url(
        f"{issuer}/.well-known/openid-configuration", issuer, settings.oidc_internal_url
    )
    async with httpx.AsyncClient(timeout=KEYCLOAK_TIMEOUT_SECONDS, transport=transport) as client:
        response = await client.get(url)
    if response.status_code != 200:
        raise CheckFailed(UNAVAILABLE)


async def keycloak_status() -> str:
    """The sign-in check's code, fetched at most once per KEYCLOAK_CACHE_SECONDS."""
    global _keycloak_cache
    now = time.monotonic()
    if _keycloak_cache is not None and now - _keycloak_cache[0] < KEYCLOAK_CACHE_SECONDS:
        return _keycloak_cache[1]
    code = await run_check("keycloak", fetch_discovery, KEYCLOAK_TIMEOUT_SECONDS)
    _keycloak_cache = (time.monotonic(), code)
    return code


async def run_check(name: str, check: Callable[[], Awaitable[None]], timeout: float) -> str:
    """Run one check under ``timeout``: ``ok``, or a short failure code (logged by type only)."""
    try:
        async with asyncio.timeout(timeout):
            await check()
    except CheckFailed as exc:
        code = exc.code
    except TimeoutError:
        code = TIMEOUT
    except Exception as exc:  # any failure means "not ready"; its message is never shown
        logger.warning("Readiness check %s failed with %s", name, type(exc).__name__)
        return UNAVAILABLE
    else:
        return OK
    logger.warning("Readiness check %s failed: %s", name, code)
    return code


@router.get("/health")
async def health() -> dict[str, str]:
    """Liveness: the process answers. No dependency is checked."""
    return {"status": "ok"}


@router.get("/health/ready", response_model=None)
async def ready(request: Request) -> JSONResponse:
    """Readiness: 200 when the database, object storage and sign-in service all answer."""
    store: ObjectStore | None = getattr(request.app.state, "object_store", None)
    database, storage, keycloak = await asyncio.gather(
        run_check("database", check_database, DB_TIMEOUT_SECONDS),
        run_check("object_storage", lambda: check_object_storage(store), STORAGE_TIMEOUT_SECONDS),
        keycloak_status(),
    )
    checks = {"database": database, "object_storage": storage, "keycloak": keycloak}
    ready_now = all(code == OK for code in checks.values())
    return JSONResponse(
        status_code=200 if ready_now else 503,
        content={"status": "ready" if ready_now else "not_ready", "checks": checks},
        headers={"Cache-Control": "no-store"},
    )
