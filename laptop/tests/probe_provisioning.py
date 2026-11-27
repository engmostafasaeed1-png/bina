"""Probe: the manara-provisioning client (manage-users, view-users, query-users, view-realm) must
not be able to grant realm-admin or manage-* roles. Runs inside the cli container (see SMOKE.md).
Makes a throwaway user and deletes it again. Prints status codes only, never tokens or secrets."""

import asyncio
import json
import os
import uuid

import httpx

BASE = os.environ["BINA_OIDC_INTERNAL_URL"]
REALM = "manara"


async def main() -> None:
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

        async def call(method: str, path: str, **kw):
            return await http.request(method, f"{admin}{path}", headers=headers, **kw)

        email = f"smoke-probe-{uuid.uuid4().hex[:8]}@manara.test"
        made = await call("POST", "/users", json={"username": email, "email": email, "enabled": True})
        print("create throwaway user:", made.status_code)
        uid = made.headers["location"].rsplit("/", 1)[1]
        try:
            # The provisioning client cannot list clients (no view-clients), so it finds the
            # realm-management client's id in its own service account's role mappings.
            sa = (await call("GET", "/users", params={"username": "service-account-manara-provisioning"})).json()
            maps = (await call("GET", f"/users/{sa[0]['id']}/role-mappings")).json()
            rm = maps["clientMappings"]["realm-management"]["id"]
            print("its own realm-management roles:", sorted(x["name"] for x in maps["clientMappings"]["realm-management"]["mappings"]))
            listing = await call("GET", f"/clients/{rm}/roles")
            print("list realm-management roles:", listing.status_code)
            # Role ids are read as the realm's master admin (kcadm) and mounted at ROLES_FILE: the
            # provisioning client itself cannot list them, and a made-up id would only give 404.
            with open(os.environ["ROLES_FILE"]) as fh:
                by_name = {x["name"]: x for x in json.load(fh)}
            for name in ("realm-admin", "manage-realm", "manage-clients", "manage-users", "manage-authorization"):
                role = by_name[name]
                resp = await call("POST", f"/users/{uid}/role-mappings/clients/{rm}", json=[role])
                print(f"grant client role {name}:", resp.status_code)
            # realm-level changes: roles and realm settings
            print("create realm role:", (await call("POST", "/roles", json={"name": "smoke-x"})).status_code)
            print("update realm:", (await call("PUT", "", json={"displayName": "x"})).status_code)
            granted = (await call("GET", f"/users/{uid}/role-mappings/clients/{rm}")).json()
            print("realm-management roles the throwaway user ended with:", [x["name"] for x in granted])
        finally:
            print("delete throwaway user:", (await call("DELETE", f"/users/{uid}")).status_code)


asyncio.run(main())
