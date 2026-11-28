"""Keycloak user management for the platform CLI, through the ``manara-provisioning`` client.

``KeycloakProvisioner`` signs in with the confidential client ``manara-provisioning`` (client
credentials; its service account holds ``manage-users``, ``view-users`` and ``query-users``,
ruling F17). Only the one-off CLI containers get its secret, never the api or worker (F14, F20).
It reaches Keycloak at ``BINA_OIDC_INTERNAL_URL`` when that is set, else at the base the issuer
names; the realm always comes from the issuer.

Every user it makes carries exactly one ``tenant_id`` attribute. Deleting a tenant's users
re-checks that attribute on each one (the search is not trusted, as in ``app.directory``), so a
user of any other tenant, or one with a missing or multi-valued attribute, is never deleted.
Passwords, tokens and the client secret are never logged or put in an error message.
"""

import logging
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

import httpx
from pydantic import SecretStr

from app.config import Settings

logger = logging.getLogger(__name__)

PAGE_SIZE = 100


class ProvisioningError(Exception):
    """A Keycloak call failed or was refused; the message is safe to show (no secret)."""


class UserExistsError(ProvisioningError):
    def __init__(self, email: str) -> None:
        super().__init__(f"A Keycloak user with email {email} already exists.")
        self.email = email


@dataclass(frozen=True)
class KeycloakUser:
    user_id: str
    email: str
    tenant_ids: tuple[str, ...]  # the ``tenant_id`` attribute's values


def _user(raw: dict[str, Any]) -> KeycloakUser:
    attributes = raw.get("attributes")
    values = attributes.get("tenant_id") if isinstance(attributes, dict) else None
    tenant_ids = tuple(str(v) for v in values) if isinstance(values, list) else ()
    return KeycloakUser(str(raw["id"]), str(raw.get("email") or ""), tenant_ids)


def keycloak_location(settings: Settings) -> tuple[str, str]:
    """``(base URL, realm)``: the base from ``oidc_internal_url`` when set, else the issuer's."""
    base, sep, realm = settings.oidc_issuer.rstrip("/").rpartition("/realms/")
    if not sep or not base or not realm:
        raise ProvisioningError("BINA_OIDC_ISSUER must look like https://host/realms/<realm>.")
    internal = settings.oidc_internal_url.strip().rstrip("/")
    return (internal or base), realm


class KeycloakProvisioner:
    """Creates, lists and deletes realm users. Create one per command; ``aclose`` after."""

    def __init__(
        self,
        *,
        base_url: str,
        realm: str,
        client_id: str,
        client_secret: SecretStr,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = 15.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.realm = realm
        self.client_id = client_id
        self._secret = client_secret
        self._http = httpx.AsyncClient(transport=transport, timeout=timeout)
        self._token: str | None = None

    @classmethod
    def from_settings(
        cls, settings: Settings, transport: httpx.AsyncBaseTransport | None = None
    ) -> "KeycloakProvisioner":
        base, realm = keycloak_location(settings)
        return cls(
            base_url=base,
            realm=realm,
            client_id=settings.provisioning_client_id,
            client_secret=settings.provisioning_client_secret,
            transport=transport,
        )

    def __repr__(self) -> str:
        return f"KeycloakProvisioner(base_url={self.base_url!r}, realm={self.realm!r})"

    async def aclose(self) -> None:
        await self._http.aclose()

    @property
    def _users_url(self) -> str:
        return f"{self.base_url}/admin/realms/{self.realm}/users"

    # --- users ----------------------------------------------------------------------------

    async def find_by_email(self, email: str) -> KeycloakUser | None:
        found = await self._json(
            "GET",
            self._users_url,
            params={"email": email, "exact": "true", "briefRepresentation": "false"},
        )
        matches = [u for u in found if str(u.get("email", "")).lower() == email.lower()]
        if len(matches) > 1:
            raise ProvisioningError(f"More than one Keycloak user has email {email}.")
        return _user(matches[0]) if matches else None

    async def create_user(
        self,
        *,
        email: str,
        password: str,
        temporary: bool,
        tenant_id: uuid.UUID,
        roles: Iterable[str],
        first_name: str = "",
        last_name: str = "",
    ) -> str:
        """Make an enabled user with one ``tenant_id`` attribute, a password and ``roles``;
        return its id. Raises ``UserExistsError`` when the email is taken. When granting the
        roles fails, the new user is deleted again."""
        if await self.find_by_email(email) is not None:
            raise UserExistsError(email)
        body: dict[str, Any] = {
            "username": email,
            "email": email,
            "enabled": True,
            "emailVerified": True,
            "attributes": {"tenant_id": [str(tenant_id)]},
            "credentials": [{"type": "password", "value": password, "temporary": temporary}],
        }
        if first_name:
            body["firstName"] = first_name
        if last_name:
            body["lastName"] = last_name
        response = await self._call("POST", self._users_url, json=body, allow=(201, 409))
        if response.status_code == 409:
            raise UserExistsError(email)
        user_id = str(response.headers.get("Location", "")).rstrip("/").rpartition("/")[2]
        if not user_id:
            raise ProvisioningError("Keycloak did not say which user it created.")
        try:
            await self.grant_roles(user_id, roles)
        except ProvisioningError:
            await self.delete_user(user_id)
            raise
        return user_id

    async def grant_roles(self, user_id: str, roles: Iterable[str]) -> None:
        reps = await self._role_reps(roles)
        if reps:
            await self._call(
                "POST", f"{self._users_url}/{user_id}/role-mappings/realm", json=reps, allow=(204,)
            )

    async def _role_reps(self, roles: Iterable[str]) -> list[dict[str, Any]]:
        realm_url = f"{self.base_url}/admin/realms/{self.realm}"
        reps = []
        for name in sorted(set(roles)):
            role = await self._json("GET", f"{realm_url}/roles/{name}")
            reps.append({"id": role["id"], "name": role["name"]})
        return reps

    async def remove_roles(self, user_id: str, roles: Iterable[str]) -> None:
        reps = await self._role_reps(roles)
        if reps:
            await self._call(
                "DELETE",
                f"{self._users_url}/{user_id}/role-mappings/realm",
                json=reps,
                allow=(204,),
            )

    async def realm_roles(self, user_id: str) -> frozenset[str]:
        found = await self._json("GET", f"{self._users_url}/{user_id}/role-mappings/realm")
        return frozenset(str(r["name"]) for r in found)

    async def delete_user(self, user_id: str) -> None:
        await self._call("DELETE", f"{self._users_url}/{user_id}", allow=(204, 404))

    async def tenant_users(self, tenant_id: uuid.UUID) -> list[KeycloakUser]:
        """Users whose ``tenant_id`` attribute is exactly one value, ``tenant_id``."""
        listed: list[dict[str, Any]] = []
        first = 0
        while True:
            page = await self._json(
                "GET",
                self._users_url,
                params={
                    "q": f"tenant_id:{tenant_id}",
                    "briefRepresentation": "false",
                    "first": str(first),
                    "max": str(PAGE_SIZE),
                },
            )
            listed.extend(page)
            if len(page) < PAGE_SIZE:
                break
            first += PAGE_SIZE
        users = [_user(u) for u in listed]
        return [u for u in users if u.tenant_ids == (str(tenant_id),)]

    async def delete_tenant_users(self, tenant_id: uuid.UUID) -> int:
        """Delete every user of ``tenant_id`` (and no other); return how many."""
        users = await self.tenant_users(tenant_id)
        for user in users:
            await self.delete_user(user.user_id)
        return len(users)

    # --- HTTP -----------------------------------------------------------------------------

    async def _json(self, method: str, url: str, **kwargs: Any) -> Any:
        response = await self._call(method, url, allow=(200,), **kwargs)
        try:
            return response.json()
        except ValueError:
            raise ProvisioningError("Keycloak sent an answer that is not JSON.") from None

    async def _call(
        self, method: str, url: str, *, allow: tuple[int, ...], **kwargs: Any
    ) -> httpx.Response:
        """One admin API call with the service-account token; on 401 it is renewed once."""
        for attempt in (1, 2):
            token = await self._access_token(renew=attempt == 2)
            try:
                response = await self._http.request(
                    method, url, headers={"Authorization": f"Bearer {token}"}, **kwargs
                )
            except httpx.HTTPError as exc:  # only the class name: a message may echo a URL
                raise ProvisioningError(
                    f"Keycloak cannot be reached ({type(exc).__name__})."
                ) from None
            if response.status_code == 401 and attempt == 1:
                continue
            if response.status_code not in allow:
                logger.warning("Keycloak %s returned HTTP %s", method, response.status_code)
                raise ProvisioningError(
                    f"Keycloak refused the request (HTTP {response.status_code})."
                )
            return response
        raise AssertionError("unreachable")

    async def _access_token(self, *, renew: bool = False) -> str:
        if self._token is not None and not renew:
            return self._token
        secret = self._secret.get_secret_value()
        if not secret:
            raise ProvisioningError(
                "BINA_PROVISIONING_CLIENT_SECRET is not set: the CLI needs the "
                f"{self.client_id} client to manage users."
            )
        try:
            response = await self._http.post(
                f"{self.base_url}/realms/{self.realm}/protocol/openid-connect/token",
                data={
                    "grant_type": "client_credentials",
                    "client_id": self.client_id,
                    "client_secret": secret,
                },
            )
        except httpx.HTTPError as exc:
            raise ProvisioningError(f"Keycloak cannot be reached ({type(exc).__name__}).") from None
        if response.status_code != 200:
            raise ProvisioningError(
                f"Keycloak sign-in as {self.client_id} returned HTTP {response.status_code}."
            )
        try:
            self._token = str(response.json()["access_token"])
        except (ValueError, KeyError):
            raise ProvisioningError("Keycloak sign-in sent no access token.") from None
        return self._token
