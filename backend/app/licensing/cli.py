"""Operator commands for licensing: ``install`` (on-premise first run) and ``upload``.

``python -m app.licensing install`` creates the tenant and makes one existing Keycloak user its
admin; ``python -m app.licensing upload`` stores a licence file for a tenant, as the operator.
The Keycloak admin password and tokens are read from the environment and never printed.
"""

import argparse
import asyncio
import os
import sys
import uuid
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.auth import CurrentUser
from app.config import Settings, get_settings
from app.db import tenant_session
from app.licensing.envelope import LicenceFileError
from app.licensing.store import AcceptedLicence, accept_licence

OPERATOR_ID = "operator:cli"
SEND_TO_VENDOR = "Send this tenant id to your Bina vendor to receive your licence file."
_TIMEOUT_SECONDS = 15.0


class InstallError(Exception):
    """The install cannot proceed; the message is safe to show (it never holds a secret)."""


def admin_credentials() -> tuple[str, str]:
    """The Keycloak master-realm admin from ``KEYCLOAK_ADMIN`` / ``KEYCLOAK_ADMIN_PASSWORD``."""
    username = os.environ.get("KEYCLOAK_ADMIN", "")
    password = os.environ.get("KEYCLOAK_ADMIN_PASSWORD", "")
    if not username or not password:
        raise InstallError("KEYCLOAK_ADMIN and KEYCLOAK_ADMIN_PASSWORD must be set.")
    return username, password


async def admin_token(http: httpx.AsyncClient, base_url: str, username: str, password: str) -> str:
    """A master-realm ``admin-cli`` access token (the password grant)."""
    try:
        response = await http.post(
            f"{base_url}/realms/master/protocol/openid-connect/token",
            data={
                "grant_type": "password",
                "client_id": "admin-cli",
                "username": username,
                "password": password,
            },
        )
        response.raise_for_status()
        return str(response.json()["access_token"])
    except (httpx.HTTPError, ValueError, KeyError):
        raise InstallError("Could not sign in to Keycloak as its admin.") from None


async def _keycloak_call(
    http: httpx.AsyncClient, method: str, url: str, token: str, **kwargs: Any
) -> httpx.Response:
    try:
        response = await http.request(
            method, url, headers={"Authorization": f"Bearer {token}"}, **kwargs
        )
        response.raise_for_status()
    except httpx.HTTPError as exc:  # only the class name: a message may echo a URL
        raise InstallError(f"Keycloak request failed ({type(exc).__name__}).") from None
    return response


async def _existing_tenant(settings: Settings) -> uuid.UUID | None:
    engine = create_async_engine(settings.database_owner_url)
    try:
        async with engine.connect() as conn:
            found = await conn.scalar(text("select id from tenants limit 1"))
    finally:
        await engine.dispose()
    return None if found is None else uuid.UUID(str(found))


async def _insert_tenant(settings: Settings, name: str, country: str) -> uuid.UUID:
    # bina_app can only read tenants, so this goes through the table owner.
    engine = create_async_engine(settings.database_owner_url)
    try:
        async with engine.begin() as conn:
            created = await conn.scalar(
                text("insert into tenants (name, country) values (:n, :c) returning id"),
                {"n": name, "c": country},
            )
    finally:
        await engine.dispose()
    return uuid.UUID(str(created))


async def install(
    settings: Settings,
    http: httpx.AsyncClient,
    name: str,
    country: str,
    admin_email: str,
    new: bool,
) -> uuid.UUID:
    """Create the tenant and make ``admin_email`` its admin; return the tenant id.

    With a tenant already present (and no ``new``) its id is returned and nothing else is done.
    The Keycloak user is found and checked before the tenant row is inserted, so a refusal
    leaves no orphan tenant.
    """
    if settings.edition != "on_premise":
        raise InstallError("install runs only when BINA_EDITION=on_premise.")
    if not new:
        existing = await _existing_tenant(settings)
        if existing is not None:
            return existing

    base, _, realm = settings.oidc_issuer.rstrip("/").rpartition("/realms/")
    token = await admin_token(http, base, *admin_credentials())
    realm_url = f"{base}/admin/realms/{realm}"
    found = (
        await _keycloak_call(
            http,
            "GET",
            f"{realm_url}/users",
            token,
            params={"email": admin_email, "exact": "true", "briefRepresentation": "false"},
        )
    ).json()
    matches = [u for u in found if str(u.get("email", "")).lower() == admin_email.lower()]
    if len(matches) != 1:
        raise InstallError(f"Expected exactly one Keycloak user with email {admin_email}.")
    user = matches[0]
    attributes: dict[str, list[str]] = dict(user.get("attributes") or {})
    if attributes.get("tenant_id"):
        raise InstallError("That user already belongs to a different tenant; nothing was changed.")
    role = (await _keycloak_call(http, "GET", f"{realm_url}/roles/admin", token)).json()

    tenant_id = await _insert_tenant(settings, name, country)
    attributes["tenant_id"] = [str(tenant_id)]
    user_url = f"{realm_url}/users/{user['id']}"
    await _keycloak_call(http, "PUT", user_url, token, json={**user, "attributes": attributes})
    await _keycloak_call(
        http,
        "POST",
        f"{user_url}/role-mappings/realm",
        token,
        json=[{"id": role["id"], "name": role["name"]}],
    )
    return tenant_id


async def upload(settings: Settings, tenant_id: uuid.UUID, content: str) -> AcceptedLicence:
    """Accept a licence file for ``tenant_id`` as the operator (audited as ``operator:cli``)."""
    operator = CurrentUser(
        user_id=OPERATOR_ID, tenant_id=tenant_id, email="", roles=frozenset({"admin"})
    )
    async with tenant_session(tenant_id) as session:
        return await accept_licence(session, operator, content, settings)


def _new_http_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=_TIMEOUT_SECONDS)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.licensing")
    commands = parser.add_subparsers(dest="command", required=True)
    inst = commands.add_parser("install", help="on-premise first run: create the tenant")
    inst.add_argument("--name", required=True)
    inst.add_argument("--country", required=True, choices=["SA", "AE", "EG"])
    inst.add_argument("--admin-email", required=True)
    inst.add_argument("--new", action="store_true", help="create another tenant even if one exists")
    up = commands.add_parser("upload", help="store a licence file for a tenant")
    up.add_argument("--tenant", required=True, type=uuid.UUID)
    up.add_argument("file", type=Path)
    return parser


async def run(
    argv: Sequence[str],
    settings: Settings | None = None,
    http_client: Callable[[], httpx.AsyncClient] = _new_http_client,
) -> int:
    """Run one command; return the exit code (0 done, 1 failed, 2 licence refused)."""
    args = _parser().parse_args(list(argv))
    settings = settings or get_settings()
    if args.command == "install":
        try:
            async with http_client() as http:
                tenant_id = await install(
                    settings, http, args.name, args.country, args.admin_email, args.new
                )
        except InstallError as exc:
            print(f"Install failed: {exc}", file=sys.stderr)
            return 1
        print(f"Tenant id: {tenant_id}")
        print(SEND_TO_VENDOR)
        return 0

    try:
        content = args.file.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        print(f"Cannot read {args.file}: {type(exc).__name__}", file=sys.stderr)
        return 1
    try:
        accepted = await upload(settings, args.tenant, content)
    except LicenceFileError as exc:
        print(f"Licence refused: {exc.code}")
        return 2
    payload = accepted.payload
    state = "pending (starts later)" if accepted.pending else "accepted"
    print(
        f"Licence {payload.licence_id} {state} for {payload.customer_name}: "
        f"{payload.starts_on} to {payload.ends_on}, seat mode {payload.seat_mode}."
    )
    for warning in accepted.warnings:
        print(f"Warning: {warning}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    return asyncio.run(run(sys.argv[1:] if argv is None else argv))
