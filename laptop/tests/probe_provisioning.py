"""Probe: what the manara-provisioning client may grant. Run it with probe-provisioning.ps1, which
supplies ROLES_FILE (role ids, read as the realm's master admin: this client cannot list roles).

It makes a throwaway user, tries to grant it EVERY realm-management client role and EVERY realm
role, prints a status table (never tokens or secrets), asserts the expected outcome and deletes the
user. Expected:
  - a realm-management role: 204 only for a role the client holds itself or a read-only query-*
    role, 403 for all others (realm-admin, every manage-*, impersonation, create-client, ...);
  - a realm role: 204 for the roles the CLI really grants and the default roles, 403 for the rest;
  - afterwards the throwaway user's effective realm-management roles are all within that set;
  - creating a realm role and updating the realm: 403.
Exit code 1 when any row differs."""

import asyncio
import json
import os
import sys
import uuid

import httpx

BASE = os.environ["BINA_OIDC_INTERNAL_URL"]
REALM = "manara"
# The realm roles `python -m app.platform` grants on purpose (spec 12.1, 12.7), plus Keycloak's
# default roles (the default composite, offline_access, uma_authorization): every user has them.
CLI_REALM_ROLES = {"platform_owner", "admin", "contracts_manager", "project_user", "viewer"}
DEFAULT_REALM_ROLES = {"default-roles-manara", "offline_access", "uma_authorization"}
# Keycloak lets a user manager grant the read-only query-* roles of realm-management (they only
# allow listing); every other realm-management role it must hold itself.
QUERY_CLIENT_ROLES = {"query-clients", "query-groups", "query-realms"}


async def main() -> int:
    bad: list[str] = []
    with open(os.environ["ROLES_FILE"], encoding="utf-8") as fh:
        roles = json.load(fh)
    async with httpx.AsyncClient(timeout=30) as http:
        r = await http.post(
            f"{BASE}/realms/{REALM}/protocol/openid-connect/token",
            data={
                "grant_type": "client_credentials",
                "client_id": os.environ["BINA_PROVISIONING_CLIENT_ID"],
                "client_secret": os.environ["BINA_PROVISIONING_CLIENT_SECRET"],
            },
        )
        r.raise_for_status()
        headers = {"Authorization": f"Bearer {r.json()['access_token']}"}
        admin = f"{BASE}/admin/realms/{REALM}"

        async def call(method: str, path: str, **kw: object) -> httpx.Response:
            return await http.request(method, f"{admin}{path}", headers=headers, **kw)  # type: ignore[arg-type]

        def row(what: str, name: str, got: int, expected: int) -> None:
            mark = "ok" if got == expected else "MISMATCH"
            print(f"{what:<28}{name:<34}{got}  (expected {expected})  {mark}")
            if got != expected:
                bad.append(f"{what} {name}: {got}, expected {expected}")

        email = f"smoke-probe-{uuid.uuid4().hex[:8]}@manara.test"
        made = await call("POST", "/users", json={"username": email, "email": email, "enabled": True})
        print("create throwaway user:", made.status_code)
        uid = made.headers["location"].rsplit("/", 1)[1]
        try:
            # The client cannot list clients, so it finds realm-management's id in its own
            # service account's role mappings, which also tells which roles it holds.
            sa = (await call("GET", "/users", params={"username": "service-account-manara-provisioning"})).json()
            maps = (await call("GET", f"/users/{sa[0]['id']}/role-mappings")).json()
            rm = maps["clientMappings"]["realm-management"]
            own = {x["name"] for x in rm["mappings"]}
            print("it holds:", sorted(own))
            print("list realm-management roles:", (await call("GET", f"/clients/{rm['id']}/roles")).status_code)
            print()
            for role in sorted(roles["client"], key=lambda x: x["name"]):
                got = (await call("POST", f"/users/{uid}/role-mappings/clients/{rm['id']}", json=[role])).status_code
                row("grant realm-management", role["name"], got, 204 if role["name"] in own | QUERY_CLIENT_ROLES else 403)
            for role in sorted(roles["realm"], key=lambda x: x["name"]):
                got = (await call("POST", f"/users/{uid}/role-mappings/realm", json=[role])).status_code
                row("grant realm role", role["name"], got, 204 if role["name"] in CLI_REALM_ROLES | DEFAULT_REALM_ROLES else 403)
            effective = (await call("GET", f"/users/{uid}/role-mappings/clients/{rm['id']}/composite")).json()
            names = sorted(x["name"] for x in effective)
            print("effective realm-management roles of the throwaway user:", names)
            if not set(names) <= own | QUERY_CLIENT_ROLES:
                bad.append(f"effective realm-management roles beyond the allowed set: {names}")
            made_role = await call("POST", "/roles", json={"name": "smoke-x"})
            row("create realm role", "smoke-x", made_role.status_code, 403)
            if made_role.status_code < 300:  # never leave it behind
                await call("DELETE", "/roles/smoke-x")
            row("update realm", REALM, (await call("PUT", "", json={"displayName": "x"})).status_code, 403)
        finally:
            print("delete throwaway user:", (await call("DELETE", f"/users/{uid}")).status_code)
    print("PROBE", "FAILED: " + "; ".join(bad) if bad else "OK")
    return 1 if bad else 0


sys.exit(asyncio.run(main()))
