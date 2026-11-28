"""The read-only user directory: who works in a tenant, from Keycloak.

Users are not stored in Bina. The directory lists a tenant's users for the owner picker and
checks that a deadline's owner exists. ``KeycloakDirectory`` signs in with the confidential
client ``bina-directory`` (client credentials; its service account holds only the
realm-management roles ``view-users`` and ``query-users``) and caches each tenant's list for
five minutes. Any Keycloak failure raises ``DirectoryUnavailableError``, which the API turns
into 503 ``directory_unavailable``; callers fail closed. Tokens and the client secret are
never logged or put in an error message.
"""

import asyncio
import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Any, Protocol

import httpx
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, SecretStr

from app.auth import CurrentUser
from app.config import Settings
from app.licensing.enforce import module_guard
from app.roles import CAN_READ, require_roles

logger = logging.getLogger(__name__)

CACHE_SECONDS = 300.0
PAGE_SIZE = 100
_PARALLEL_ROLE_LOOKUPS = 8
# Refresh a token this long before Keycloak says it expires.
_TOKEN_MARGIN_SECONDS = 30.0
# Realm roles Bina knows; Keycloak's own (default-roles-bina, offline_access) are left out.
BINA_ROLES = frozenset({"admin", "contracts_manager", "project_user", "viewer"})
UNAVAILABLE_MESSAGE = "The user directory is unavailable. Try again in a few minutes."


@dataclass(frozen=True)
class DirectoryUser:
    user_id: str  # the Keycloak user id (the token's ``sub``)
    name: str
    email: str
    roles: frozenset[str]


class DirectoryUnavailableError(Exception):
    """The directory could not be read; the message never holds a token or secret."""


class Directory(Protocol):
    async def users(self, tenant_id: uuid.UUID) -> list[DirectoryUser]: ...


class FakeDirectory:
    """A fixed directory for tests: ``users`` by tenant id."""

    def __init__(self, users: dict[uuid.UUID, list[DirectoryUser]]) -> None:
        self._users = users

    async def users(self, tenant_id: uuid.UUID) -> list[DirectoryUser]:
        return list(self._users.get(tenant_id, []))


def _display_name(user: dict[str, Any]) -> str:
    full = " ".join(
        part.strip() for part in (user.get("firstName"), user.get("lastName")) if part
    ).strip()
    return full or str(user.get("username") or user.get("email") or user["id"])


def _of_tenant(user: dict[str, Any], tenant_id: uuid.UUID) -> bool:
    """Whether the user's ``tenant_id`` attribute is exactly one value, ``tenant_id``.

    Checked here rather than trusting the search: a missing, different or multi-valued
    attribute drops the user (logged by user id only).
    """
    attributes = user.get("attributes")
    values = attributes.get("tenant_id") if isinstance(attributes, dict) else None
    if isinstance(values, list) and values == [str(tenant_id)]:
        return True
    logger.warning(
        "User directory dropped user %s: tenant_id attribute missing, different or multi-valued",
        user.get("id"),
    )
    return False


class KeycloakDirectory:
    """Tenant users from the Keycloak admin API, cached ``CACHE_SECONDS`` per tenant.

    Create one per process and share it (it owns an HTTP client); ``aclose`` at shutdown.
    """

    def __init__(
        self,
        *,
        base_url: str,
        realm: str,
        client_id: str,
        client_secret: SecretStr,
        transport: httpx.AsyncBaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
        timeout: float = 5.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.realm = realm
        self.client_id = client_id
        self._secret = client_secret
        self._clock = clock
        self._http = httpx.AsyncClient(transport=transport, timeout=timeout)
        self._token: tuple[str, float] | None = None  # (access token, refresh after)
        self._token_lock = asyncio.Lock()
        self._cache: dict[uuid.UUID, tuple[float, list[DirectoryUser]]] = {}

    @classmethod
    def from_settings(cls, settings: Settings) -> "KeycloakDirectory":
        """The issuer ``{base}/realms/{realm}`` gives the realm and the Keycloak base URL;
        ``BINA_OIDC_INTERNAL_URL``, when set, replaces that base (Keycloak as the containers
        reach it)."""
        base, _, realm = settings.oidc_issuer.rstrip("/").rpartition("/realms/")
        base = settings.oidc_internal_url.strip().rstrip("/") or base
        if not settings.directory_client_secret.get_secret_value():
            logger.warning("user directory not configured; owner checks will fail with 503")
        return cls(
            base_url=base,
            realm=realm,
            client_id=settings.directory_client_id,
            client_secret=settings.directory_client_secret,
        )

    def __repr__(self) -> str:
        return f"KeycloakDirectory(base_url={self.base_url!r}, realm={self.realm!r})"

    async def aclose(self) -> None:
        await self._http.aclose()

    async def users(self, tenant_id: uuid.UUID) -> list[DirectoryUser]:
        """Enabled users whose ``tenant_id`` attribute is ``tenant_id``, with their Bina roles."""
        cached = self._cache.get(tenant_id)
        if cached is not None and self._clock() - cached[0] < CACHE_SECONDS:
            return list(cached[1])
        try:
            found = await self._load(tenant_id)
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            # Only the class name: an httpx message may echo a URL, never a token, but stay safe.
            logger.warning("User directory read failed with %s", type(exc).__name__)
            raise DirectoryUnavailableError(
                f"Keycloak could not be read ({type(exc).__name__})"
            ) from None
        self._cache[tenant_id] = (self._clock(), found)
        return list(found)

    async def _load(self, tenant_id: uuid.UUID) -> list[DirectoryUser]:
        users_url = f"{self.base_url}/admin/realms/{self.realm}/users"
        listed: list[dict[str, Any]] = []
        first = 0
        while True:
            page = await self._get(
                users_url,
                params={
                    "q": f"tenant_id:{tenant_id}",
                    # Full representations carry attributes, for the tenant check below.
                    "briefRepresentation": "false",
                    "first": str(first),
                    "max": str(PAGE_SIZE),
                },
            )
            if not isinstance(page, list):
                raise TypeError("user search did not return a list")
            listed.extend(page)
            if len(page) < PAGE_SIZE:
                break
            first += PAGE_SIZE
        enabled = [u for u in listed if u.get("enabled", True) and _of_tenant(u, tenant_id)]
        limit = asyncio.Semaphore(_PARALLEL_ROLE_LOOKUPS)

        async def realm_roles(user_id: str) -> Any:
            async with limit:
                return await self._get(f"{users_url}/{user_id}/role-mappings/realm")

        role_lists = await asyncio.gather(*(realm_roles(str(u["id"])) for u in enabled))
        return [
            DirectoryUser(
                user_id=str(user["id"]),
                name=_display_name(user),
                email=str(user.get("email") or ""),
                roles=frozenset(str(r["name"]) for r in roles) & BINA_ROLES,
            )
            for user, roles in zip(enabled, role_lists, strict=True)
        ]

    async def _get(self, url: str, params: dict[str, str] | None = None) -> Any:
        """GET with the service-account token; on 401 the token is renewed once."""
        for attempt in (1, 2):
            token = await self._access_token(renew=attempt == 2)
            response = await self._http.get(
                url, params=params, headers={"Authorization": f"Bearer {token}"}
            )
            if response.status_code == 401 and attempt == 1:
                continue
            if response.status_code != 200:
                logger.warning("User directory request returned HTTP %s", response.status_code)
                raise DirectoryUnavailableError(f"Keycloak returned HTTP {response.status_code}")
            return response.json()
        raise AssertionError("unreachable")

    async def _access_token(self, *, renew: bool = False) -> str:
        async with self._token_lock:
            if not renew and self._token is not None and self._clock() < self._token[1]:
                return self._token[0]
            secret = self._secret.get_secret_value()
            if not secret:
                raise DirectoryUnavailableError("The directory client secret is not configured")
            response = await self._http.post(
                f"{self.base_url}/realms/{self.realm}/protocol/openid-connect/token",
                data={
                    "grant_type": "client_credentials",
                    "client_id": self.client_id,
                    "client_secret": secret,
                },
            )
            if response.status_code != 200:
                self._token = None
                logger.warning("User directory sign-in returned HTTP %s", response.status_code)
                raise DirectoryUnavailableError(
                    f"Keycloak sign-in returned HTTP {response.status_code}"
                )
            body = response.json()
            token = str(body["access_token"])
            lifetime = float(body.get("expires_in", 60))
            self._token = (token, self._clock() + max(lifetime - _TOKEN_MARGIN_SECONDS, 0.0))
            return token


# --- API ----------------------------------------------------------------------------------


def get_directory(request: Request) -> Directory:
    """The process-wide directory created at startup; tests override this dependency."""
    directory: Directory = request.app.state.directory
    return directory


def unavailable_response() -> JSONResponse:
    return JSONResponse(
        status_code=503, content={"detail": UNAVAILABLE_MESSAGE, "code": "directory_unavailable"}
    )


class DirectoryUserView(BaseModel):
    user_id: str
    name: str
    email: str
    roles: list[str]


router = APIRouter(
    prefix="/directory", tags=["directory"], dependencies=[Depends(module_guard("core"))]
)


@router.get("/users", response_model=list[DirectoryUserView])
async def list_users(
    user: Annotated[CurrentUser, Depends(require_roles(*CAN_READ))],
    directory: Annotated[Directory, Depends(get_directory)],
) -> list[DirectoryUserView] | JSONResponse:
    """The caller's tenant users, for the deadline owner picker."""
    try:
        found = await directory.users(user.tenant_id)
    except DirectoryUnavailableError:
        return unavailable_response()
    return [
        DirectoryUserView(user_id=u.user_id, name=u.name, email=u.email, roles=sorted(u.roles))
        for u in sorted(found, key=lambda u: (u.name.casefold(), u.user_id))
    ]
