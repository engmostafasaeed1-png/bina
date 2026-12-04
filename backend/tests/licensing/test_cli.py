"""The on-premise install command and the operator upload command."""

import json
import os
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.config import Settings, get_settings
from app.licensing import cli
from app.licensing.cli import InstallError
from tests.licensing.conftest import audit_rows, issue_text

ADMIN_PASSWORD = "kc-admin-pass-do-not-print"
ADMIN_TOKEN = "kc-admin-token-do-not-print"
USER_ID = "kc-user-1"
EMAIL = "owner@example.com"


@pytest.fixture
def on_prem() -> Settings:
    return get_settings().model_copy(
        update={
            "edition": "on_premise",
            "oidc_issuer": "http://kc.test:8080/realms/bina",
            "oidc_internal_url": "",
        }
    )


@pytest.fixture(autouse=True)
def keycloak_admin_env(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    if request.node.get_closest_marker("keycloak") is not None:
        return  # the live test uses the real credentials from the environment
    monkeypatch.setenv("KEYCLOAK_ADMIN", "root")
    monkeypatch.setenv("KEYCLOAK_ADMIN_PASSWORD", ADMIN_PASSWORD)


@pytest_asyncio.fixture
async def created_tenants(owner_engine: AsyncEngine) -> AsyncIterator[list[uuid.UUID]]:
    """Tenant rows made by a test are removed afterwards (with their audit rows)."""
    ids: list[uuid.UUID] = []
    yield ids
    async with owner_engine.begin() as conn:
        await conn.execute(text("delete from audit_events where tenant_id = any(:i)"), {"i": ids})
        await conn.execute(text("delete from tenants where id = any(:i)"), {"i": ids})


class FakeKeycloak:
    """An httpx MockTransport handler for the master token and the bina admin API."""

    def __init__(
        self,
        user_attributes: dict[str, list[str]] | None = None,
        roles: list[str] | None = None,
        fail: set[str] | None = None,
    ) -> None:
        self.roles = roles or []
        self.fail = fail or set()  # "PUT" / "POST": answer 500
        self.requests: list[httpx.Request] = []
        self.user: dict[str, Any] = {
            "id": USER_ID,
            "email": EMAIL,
            "username": EMAIL,
            "attributes": user_attributes or {},
        }
        self.token_form: dict[str, str] = {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path == "/realms/master/protocol/openid-connect/token":
            self.token_form = dict(httpx.QueryParams(request.content.decode()))
            return httpx.Response(200, json={"access_token": ADMIN_TOKEN, "expires_in": 60})
        assert request.headers["authorization"] == f"Bearer {ADMIN_TOKEN}"
        if path == "/admin/realms/bina/users" and request.method == "GET":
            assert request.url.params["email"] == EMAIL
            assert request.url.params["exact"] == "true"
            return httpx.Response(200, json=[self.user])
        if request.method in self.fail and request.url.path.startswith("/admin"):
            return httpx.Response(500)
        if path == f"/admin/realms/bina/users/{USER_ID}" and request.method == "PUT":
            return httpx.Response(204)
        if path == "/admin/realms/bina/roles/admin":
            return httpx.Response(200, json={"id": "role-1", "name": "admin"})
        if path == f"/admin/realms/bina/users/{USER_ID}/role-mappings/realm":
            if request.method == "GET":
                return httpx.Response(200, json=[{"name": n} for n in self.roles])
            return httpx.Response(204)
        return httpx.Response(404)

    def sent(self, method: str, suffix: str) -> list[httpx.Request]:
        return [r for r in self.requests if r.method == method and r.url.path.endswith(suffix)]


def client(fake: FakeKeycloak) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(fake))


async def tenant_count(owner_engine: AsyncEngine) -> int:
    async with owner_engine.connect() as conn:
        return int(await conn.scalar(text("select count(*) from tenants")) or 0)


async def test_install_creates_tenant_and_maps_keycloak_user(
    on_prem: Settings, owner_engine: AsyncEngine, created_tenants: list[uuid.UUID]
) -> None:
    fake = FakeKeycloak()
    async with client(fake) as http:
        tenant = await cli.install(on_prem, http, "Acme Contracting", "SA", EMAIL, new=True)
    created_tenants.append(tenant)

    async with owner_engine.connect() as conn:
        row = (
            await conn.execute(
                text("select name, country from tenants where id = :i"), {"i": tenant}
            )
        ).one()
    assert (row.name, row.country) == ("Acme Contracting", "SA")
    assert fake.token_form["grant_type"] == "password"
    assert fake.token_form["client_id"] == "admin-cli"
    (put,) = fake.sent("PUT", f"/users/{USER_ID}")
    assert json.loads(put.content)["attributes"]["tenant_id"] == [str(tenant)]
    (post,) = fake.sent("POST", "/role-mappings/realm")
    assert json.loads(post.content) == [{"id": "role-1", "name": "admin"}]


async def test_install_uses_internal_keycloak_url(
    on_prem: Settings, created_tenants: list[uuid.UUID]
) -> None:
    """In production the public origin only passes the realm's own paths: with
    BINA_OIDC_INTERNAL_URL set, the master token and the admin API go to the internal base."""
    seen: list[httpx.Request] = []
    fake = FakeKeycloak()

    def internal(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        assert request.url.host == "keycloak"
        assert request.url.path.startswith("/auth/")
        stripped = request.url.copy_with(path=request.url.path.removeprefix("/auth"))
        return fake(
            httpx.Request(
                request.method, stripped, headers=request.headers, content=request.content
            )
        )

    internal_settings = on_prem.model_copy(
        update={
            "oidc_issuer": "https://app.example.sa/auth/realms/bina",
            "oidc_internal_url": "http://keycloak:8080/auth/",
        }
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(internal)) as http:
        tenant = await cli.install(internal_settings, http, "Acme", "SA", EMAIL, new=True)
    created_tenants.append(tenant)

    paths = [r.url.path for r in seen]
    assert paths[0] == "/auth/realms/master/protocol/openid-connect/token"
    assert "/auth/admin/realms/bina/users" in paths
    assert all(r.url.host == "keycloak" for r in seen)
    assert fake.sent("PUT", f"/users/{USER_ID}")


async def test_install_is_idempotent_prints_existing_tenant(
    on_prem: Settings,
    owner_engine: AsyncEngine,
    created_tenants: list[uuid.UUID],
    capsys: pytest.CaptureFixture[str],
) -> None:
    async with client(FakeKeycloak()) as http:
        first = await cli.install(on_prem, http, "Acme", "AE", EMAIL, new=True)
    created_tenants.append(first)
    before = await tenant_count(owner_engine)

    fake = FakeKeycloak()
    code = await cli.run(
        ["install", "--name", "Acme", "--country", "AE", "--admin-email", EMAIL],
        on_prem,
        http_client=lambda: client(fake),
    )

    assert code == 0
    assert await tenant_count(owner_engine) == before
    printed = capsys.readouterr().out
    assert "Tenant id: " in printed
    existing = printed.split("Tenant id: ")[1].split()[0]
    async with owner_engine.connect() as conn:
        ids = {str(r[0]) for r in await conn.execute(text("select id from tenants"))}
    assert existing in ids
    assert fake.sent("PUT", f"/users/{USER_ID}") == []  # an existing tenant: nothing changed
    assert fake.sent("POST", "/role-mappings/realm") == []


async def test_install_refused_on_saas_edition(
    on_prem: Settings, owner_engine: AsyncEngine
) -> None:
    saas = on_prem.model_copy(update={"edition": "saas"})
    before = await tenant_count(owner_engine)
    fake = FakeKeycloak()
    async with client(fake) as http:
        with pytest.raises(InstallError, match="on_premise"):
            await cli.install(saas, http, "Acme", "SA", EMAIL, new=True)
    assert fake.requests == []
    assert await tenant_count(owner_engine) == before


async def test_install_needs_owner_url(on_prem: Settings) -> None:
    fake = FakeKeycloak()
    async with client(fake) as http:
        with pytest.raises(InstallError, match="BINA_DATABASE_OWNER_URL"):
            await cli.install(
                on_prem.model_copy(update={"database_owner_url": ""}),
                http,
                "Acme",
                "SA",
                EMAIL,
                new=True,
            )
    assert fake.requests == []


async def test_install_refuses_user_of_other_tenant(
    on_prem: Settings, owner_engine: AsyncEngine
) -> None:
    fake = FakeKeycloak({"tenant_id": [str(uuid.uuid4())]})
    before = await tenant_count(owner_engine)
    async with client(fake) as http:
        with pytest.raises(InstallError, match="another tenant"):
            await cli.install(on_prem, http, "Acme", "EG", EMAIL, new=True)
    assert fake.sent("PUT", f"/users/{USER_ID}") == []
    assert await tenant_count(owner_engine) == before  # no orphan tenant row


async def test_install_output_has_no_secrets(
    on_prem: Settings,
    created_tenants: list[uuid.UUID],
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = await cli.run(
        ["install", "--name", "Acme", "--country", "SA", "--admin-email", EMAIL, "--new"],
        on_prem,
        http_client=lambda: client(FakeKeycloak()),
    )
    out = capsys.readouterr()
    shown = out.out + out.err
    assert code == 0
    created_tenants.append(uuid.UUID(shown.split("Tenant id: ")[1].split()[0]))
    assert "Send this tenant id to your Project 3D AI vendor to receive your licence file." in shown
    assert ADMIN_PASSWORD not in shown
    assert ADMIN_TOKEN not in shown

    # A failure must not leak them either.
    code = await cli.run(
        ["install", "--name", "Acme", "--country", "SA", "--admin-email", EMAIL, "--new"],
        on_prem,
        http_client=lambda: client(FakeKeycloak({"tenant_id": ["other"]})),
    )
    out = capsys.readouterr()
    assert code == 1
    assert ADMIN_PASSWORD not in out.out + out.err
    assert ADMIN_TOKEN not in out.out + out.err


async def test_upload_cli_accepts_and_audits_operator(
    on_prem: Settings,
    lic_tenants: list[uuid.UUID],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    tenant = lic_tenants[0]
    file = tmp_path / "acme.bina-licence"
    file.write_text(issue_text(tenant_id=tenant, edition="on_premise"), encoding="utf-8")

    code = await cli.run(["upload", "--tenant", str(tenant), str(file)], on_prem)

    assert code == 0
    assert "LIC-2026-001" in capsys.readouterr().out
    (row,) = await audit_rows(tenant, "licence.accepted")
    assert row.actor_id == "operator:cli"


async def test_upload_cli_refusal_exit_2(
    on_prem: Settings,
    lic_tenants: list[uuid.UUID],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    tenant = lic_tenants[0]
    file = tmp_path / "saas.bina-licence"
    file.write_text(issue_text(tenant_id=tenant, edition="saas"), encoding="utf-8")

    code = await cli.run(["upload", "--tenant", str(tenant), str(file)], on_prem)

    assert code == 2
    assert "wrong_edition" in capsys.readouterr().out
    (row,) = await audit_rows(tenant, "licence.refused")
    assert row.actor_id == "operator:cli"


@pytest.mark.keycloak
async def test_install_against_compose_keycloak(
    owner_engine: AsyncEngine,
    created_tenants: list[uuid.UUID],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Install against the Compose Keycloak, with a throw-away user that is deleted afterwards."""
    if not os.environ.get("KEYCLOAK_ADMIN_PASSWORD"):
        pytest.skip("KEYCLOAK_ADMIN_PASSWORD is not set")
    if not os.environ.get("KEYCLOAK_ADMIN"):
        monkeypatch.setenv("KEYCLOAK_ADMIN", "admin")
    settings = get_settings().model_copy(update={"edition": "on_premise"})
    base, _, realm = settings.oidc_issuer.rstrip("/").rpartition("/realms/")
    email = f"install-{uuid.uuid4().hex[:8]}@install.test"
    async with httpx.AsyncClient(timeout=10.0) as http:
        try:
            probe = await http.get(f"{base}/realms/master/.well-known/openid-configuration")
            probe.raise_for_status()
        except httpx.HTTPError as exc:
            pytest.skip(f"Keycloak not reachable: {type(exc).__name__}")
        token = await cli.admin_token(http, base, *cli.admin_credentials())
        auth = {"Authorization": f"Bearer {token}"}
        users = f"{base}/admin/realms/{realm}/users"
        created = await http.post(
            users, headers=auth, json={"username": email, "email": email, "enabled": True}
        )
        created.raise_for_status()
        user_id = created.headers["location"].rsplit("/", 1)[1]
        try:
            tenant = await cli.install(settings, http, "Install Test", "SA", email, new=True)
            created_tenants.append(tenant)
            user = (await http.get(f"{users}/{user_id}", headers=auth)).json()
            assert user["attributes"]["tenant_id"] == [str(tenant)]
            roles = (await http.get(f"{users}/{user_id}/role-mappings/realm", headers=auth)).json()
            assert "admin" in {r["name"] for r in roles}
        finally:
            await http.delete(f"{users}/{user_id}", headers=auth)


async def test_install_put_failure_leaves_no_orphan_and_fails(
    on_prem: Settings,
    owner_engine: AsyncEngine,
    capsys: pytest.CaptureFixture[str],
) -> None:
    before = await tenant_count(owner_engine)
    code = await cli.run(
        ["install", "--name", "Acme", "--country", "SA", "--admin-email", EMAIL, "--new"],
        on_prem,
        http_client=lambda: client(FakeKeycloak(fail={"PUT"})),
    )
    assert code == 1
    assert await tenant_count(owner_engine) == before
    assert "Tenant id:" not in capsys.readouterr().err


async def test_install_post_failure_then_rerun_completes(
    on_prem: Settings,
    created_tenants: list[uuid.UUID],
    capsys: pytest.CaptureFixture[str],
) -> None:
    args = ["install", "--name", "Acme", "--country", "SA", "--admin-email", EMAIL]
    failing = FakeKeycloak(fail={"POST"})
    code = await cli.run([*args, "--new"], on_prem, http_client=lambda: client(failing))
    err = capsys.readouterr().err
    assert code == 1
    assert "Run the same command again" in err
    tenant = uuid.UUID(err.split("Tenant id: ")[1].split()[0])
    created_tenants.append(tenant)

    # The attribute is now set; the retry (same command, no --new) adds the missing role.
    retry = FakeKeycloak({"tenant_id": [str(tenant)]})
    code = await cli.run(args, on_prem, http_client=lambda: client(retry))
    assert code == 0
    assert f"Tenant id: {tenant}" in capsys.readouterr().out
    assert retry.sent("PUT", f"/users/{USER_ID}") == []
    (post,) = retry.sent("POST", "/role-mappings/realm")
    assert json.loads(post.content) == [{"id": "role-1", "name": "admin"}]


async def test_install_rerun_of_finished_install_changes_nothing(
    on_prem: Settings,
    owner_engine: AsyncEngine,
    created_tenants: list[uuid.UUID],
    capsys: pytest.CaptureFixture[str],
) -> None:
    async with client(FakeKeycloak()) as http:
        tenant = await cli.install(on_prem, http, "Acme", "SA", EMAIL, new=True)
    created_tenants.append(tenant)
    before = await tenant_count(owner_engine)

    done = FakeKeycloak({"tenant_id": [str(tenant)]}, roles=["admin"])
    code = await cli.run(
        ["install", "--name", "Acme", "--country", "SA", "--admin-email", EMAIL, "--new"],
        on_prem,
        http_client=lambda: client(done),
    )
    assert code == 0
    assert f"Tenant id: {tenant}" in capsys.readouterr().out
    assert await tenant_count(owner_engine) == before
    assert done.sent("PUT", f"/users/{USER_ID}") == []
    assert done.sent("POST", "/role-mappings/realm") == []
