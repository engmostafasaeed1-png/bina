"""The read-only user directory (Keycloak) and the owner check when a clock starts."""

import logging
import uuid
from collections.abc import AsyncIterator
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest
import pytest_asyncio
from httpx import ASGITransport
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.config import get_settings
from app.db import tenant_session
from app.directory import (
    DirectoryUnavailableError,
    DirectoryUser,
    FakeDirectory,
    KeycloakDirectory,
    get_directory,
)
from app.documents.storage import ObjectStore
from app.main import create_app
from app.notices import clocks
from app.notices.clocks import ClockError
from tests.jwt_helpers import make_token
from tests.notices.conftest import (
    add_event,
    add_register,
    make_user,
    oidc_patched,
    register_tenants,
    seed_contract,
    store,
    tenants,
)

__all__ = ["oidc_patched", "register_tenants", "store", "tenants"]

TENANT_A = uuid.UUID("11111111-1111-1111-1111-111111111111")
TENANT_B = uuid.UUID("22222222-2222-2222-2222-222222222222")
TOKEN = "tok-do-not-log"
SECRET = "secret-do-not-log"

KC_USERS: dict[uuid.UUID, list[dict[str, Any]]] = {
    TENANT_A: [
        {"id": "id-ali", "username": "ali@tenant-a.test", "firstName": "Ali",
         "lastName": "TenantA", "email": "ali@tenant-a.test", "enabled": True},
        {"id": "id-pat", "username": "pat@tenant-a.test", "firstName": "Pat",
         "lastName": "TenantA", "email": "pat@tenant-a.test", "enabled": True},
        {"id": "id-vic", "username": "vic@tenant-a.test", "email": "vic@tenant-a.test",
         "enabled": True},
        {"id": "id-old", "username": "old@tenant-a.test", "email": "old@tenant-a.test",
         "enabled": False},
    ],
    TENANT_B: [
        {"id": "id-sara", "username": "sara@tenant-b.test", "firstName": "Sara",
         "lastName": "TenantB", "email": "sara@tenant-b.test", "enabled": True},
    ],
}  # fmt: skip
KC_ROLES: dict[str, list[str]] = {
    "id-ali": ["contracts_manager", "admin", "default-roles-bina"],
    "id-pat": ["project_user", "default-roles-bina"],
    "id-vic": ["viewer"],
    "id-old": ["viewer"],
    "id-sara": ["contracts_manager"],
}


class FakeKeycloak:
    """An httpx MockTransport handler standing in for the Keycloak token and admin APIs."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.fail_with: int | Exception | None = None
        self.tokens_issued = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if isinstance(self.fail_with, Exception):
            raise self.fail_with
        if self.fail_with is not None:
            return httpx.Response(self.fail_with, json={"error": "boom"})
        path = request.url.path
        if path == "/realms/bina/protocol/openid-connect/token":
            form = dict(httpx.QueryParams(request.content.decode()))
            assert form["grant_type"] == "client_credentials"
            assert (form["client_id"], form["client_secret"]) == ("bina-directory", SECRET)
            self.tokens_issued += 1
            return httpx.Response(200, json={"access_token": TOKEN, "expires_in": 300})
        assert request.headers["authorization"] == f"Bearer {TOKEN}"
        if path == "/admin/realms/bina/users":
            assert request.url.params["briefRepresentation"] == "false"
            key, _, value = request.url.params["q"].partition(":")
            assert key == "tenant_id"
            first = int(request.url.params.get("first", "0"))
            found = KC_USERS.get(uuid.UUID(value), [])
            size = int(request.url.params.get("max", "100"))
            # Full representations: the user's own tenant_id unless the test sets attributes.
            page = [
                {"attributes": {"tenant_id": [value]}, **user}
                for user in found[first : first + size]
            ]
            return httpx.Response(200, json=page)
        prefix, _, user_id = path.removesuffix("/role-mappings/realm").rpartition("/")
        assert prefix == "/admin/realms/bina/users"
        return httpx.Response(200, json=[{"name": n} for n in KC_ROLES[user_id]])

    def count(self, path_part: str) -> int:
        return sum(path_part in r.url.path for r in self.requests)


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def keycloak_directory(fake: FakeKeycloak, clock: Clock | None = None) -> KeycloakDirectory:
    return KeycloakDirectory(
        base_url="http://kc.test:8080",
        realm="bina",
        client_id="bina-directory",
        client_secret=SecretStr(SECRET),
        transport=httpx.MockTransport(fake),
        clock=clock or Clock(),
    )


async def test_keycloak_directory_filters_by_tenant() -> None:
    fake = FakeKeycloak()
    directory = keycloak_directory(fake)
    try:
        users_a = await directory.users(TENANT_A)
        users_b = await directory.users(TENANT_B)
    finally:
        await directory.aclose()

    assert users_a == [
        DirectoryUser("id-ali", "Ali TenantA", "ali@tenant-a.test",
                      frozenset({"contracts_manager", "admin"})),
        DirectoryUser("id-pat", "Pat TenantA", "pat@tenant-a.test", frozenset({"project_user"})),
        DirectoryUser("id-vic", "vic@tenant-a.test", "vic@tenant-a.test", frozenset({"viewer"})),
    ]  # fmt: skip
    assert [u.user_id for u in users_b] == ["id-sara"]
    searches = [r for r in fake.requests if r.url.path == "/admin/realms/bina/users"]
    assert [r.url.params["q"] for r in searches] == [
        f"tenant_id:{TENANT_A}",
        f"tenant_id:{TENANT_B}",
    ]
    assert fake.tokens_issued == 1  # the token is reused while valid
    assert fake.count("/role-mappings/realm") == 4  # disabled users are not looked up


async def test_keycloak_directory_checks_the_tenant_attribute_itself(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Users the search returns are kept only with exactly one tenant_id value, the asked one."""
    tenant_c = uuid.UUID(int=12)
    KC_USERS[tenant_c] = [
        {"id": "id-ok", "username": "ok", "email": "ok@c.test", "enabled": True},
        {"id": "id-other", "username": "other", "email": "other@b.test", "enabled": True,
         "attributes": {"tenant_id": [str(TENANT_B)]}},
        {"id": "id-multi", "username": "multi", "email": "multi@c.test", "enabled": True,
         "attributes": {"tenant_id": [str(tenant_c), str(TENANT_B)]}},
        {"id": "id-none", "username": "none", "email": "none@c.test", "enabled": True,
         "attributes": {}},
        {"id": "id-bare", "username": "bare", "email": "bare@c.test", "enabled": True,
         "attributes": None},
    ]  # fmt: skip
    KC_ROLES.update({i: ["viewer"] for i in ("id-ok", "id-other", "id-multi", "id-none")})
    fake = FakeKeycloak()
    directory = keycloak_directory(fake)
    try:
        users = await directory.users(tenant_c)
    finally:
        await directory.aclose()
        del KC_USERS[tenant_c]
    assert [u.user_id for u in users] == ["id-ok"]
    assert fake.count("/role-mappings/realm") == 1  # dropped users are not looked up
    for dropped in ("id-other", "id-multi", "id-none", "id-bare"):
        assert dropped in caplog.text
    assert "other@b.test" not in caplog.text  # the user id only


def test_unconfigured_directory_warns_once_without_the_value(
    caplog: pytest.LogCaptureFixture,
) -> None:
    settings = get_settings().model_copy(update={"directory_client_secret": SecretStr("")})
    KeycloakDirectory.from_settings(settings)
    warnings = [r.getMessage() for r in caplog.records if r.name == "app.directory"]
    assert warnings == ["user directory not configured; owner checks will fail with 503"]

    caplog.clear()
    configured = get_settings().model_copy(update={"directory_client_secret": SecretStr(SECRET)})
    KeycloakDirectory.from_settings(configured)
    assert [r for r in caplog.records if r.name == "app.directory"] == []
    assert SECRET not in caplog.text


async def test_keycloak_directory_pages_through_users() -> None:
    fake = FakeKeycloak()
    many: list[dict[str, Any]] = [
        {"id": f"id-{i}", "username": f"u{i}", "email": f"u{i}@a.test", "enabled": True}
        for i in range(150)
    ]
    KC_USERS[uuid.UUID(int=7)] = many
    KC_ROLES.update({str(u["id"]): ["viewer"] for u in many})
    directory = keycloak_directory(fake)
    try:
        users = await directory.users(uuid.UUID(int=7))
    finally:
        await directory.aclose()
        del KC_USERS[uuid.UUID(int=7)]
    assert len(users) == 150


async def test_directory_cache_expires() -> None:
    fake, clock = FakeKeycloak(), Clock()
    directory = keycloak_directory(fake, clock)
    try:
        first = await directory.users(TENANT_A)
        clock.t += 299
        assert await directory.users(TENANT_A) == first
        assert fake.count("/admin/realms/bina/users") == 4  # 1 search + 3 role lookups
        await directory.users(TENANT_B)  # cached per tenant
        assert fake.count("/admin/realms/bina/users") == 6

        clock.t += 2  # past 5 minutes since the first load of tenant A
        await directory.users(TENANT_A)
        assert fake.count("/admin/realms/bina/users") == 10
        assert fake.tokens_issued == 2  # the 300 s token expired too
    finally:
        await directory.aclose()


@pytest.mark.parametrize(
    "failure", [500, 401, 403, httpx.ConnectError("refused"), httpx.ReadTimeout("slow")]
)
async def test_keycloak_failure_is_unavailable_and_never_logs_secrets(
    failure: int | Exception, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    fake = FakeKeycloak()
    directory = keycloak_directory(fake)
    try:
        await directory.users(TENANT_A)  # warm the token
        fake.fail_with = failure
        directory._cache.clear()
        with pytest.raises(DirectoryUnavailableError) as exc:
            await directory.users(TENANT_A)
        fake.fail_with = None
        assert len(await directory.users(TENANT_A)) == 3  # a failure is not cached
    finally:
        await directory.aclose()
    for text_ in (caplog.text, str(exc.value), repr(exc.value)):
        assert TOKEN not in text_
        assert SECRET not in text_


async def test_keycloak_token_refused_is_unavailable() -> None:
    fake = FakeKeycloak()
    fake.fail_with = 401
    directory = keycloak_directory(fake)
    try:
        with pytest.raises(DirectoryUnavailableError):
            await directory.users(TENANT_A)
    finally:
        await directory.aclose()


async def test_keycloak_without_a_secret_is_unavailable() -> None:
    fake = FakeKeycloak()
    directory = KeycloakDirectory(
        base_url="http://kc.test:8080",
        realm="bina",
        client_id="bina-directory",
        client_secret=SecretStr(""),
        transport=httpx.MockTransport(fake),
    )
    try:
        with pytest.raises(DirectoryUnavailableError):
            await directory.users(TENANT_A)
    finally:
        await directory.aclose()
    assert fake.requests == []


def test_keycloak_directory_from_settings_uses_the_issuer() -> None:
    directory = KeycloakDirectory.from_settings(get_settings())
    issuer = get_settings().oidc_issuer.rstrip("/")
    assert f"{directory.base_url}/realms/{directory.realm}" == issuer
    assert directory.client_id == get_settings().directory_client_id
    assert SECRET not in repr(directory)


# --- API ----------------------------------------------------------------------------------


def people(tenant: uuid.UUID, *ids: str) -> list[DirectoryUser]:
    return [DirectoryUser(i, f"Name {i}", f"{i}@x.test", frozenset({"viewer"})) for i in ids]


class BrokenDirectory:
    async def users(self, tenant_id: uuid.UUID) -> list[DirectoryUser]:
        raise DirectoryUnavailableError("Keycloak returned 500")


@pytest_asyncio.fixture
async def api() -> AsyncIterator[tuple[httpx.AsyncClient, Any]]:
    app = create_app()
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c, app


@pytest.mark.usefixtures("oidc_patched")
async def test_directory_users_api(
    api: tuple[httpx.AsyncClient, Any], tenants: list[uuid.UUID]
) -> None:
    client, app = api
    tenant, other = tenants
    app.dependency_overrides[get_directory] = lambda: FakeDirectory(
        {tenant: people(tenant, "kc-1", "kc-2"), other: people(other, "kc-9")}
    )
    for role in ("viewer", "project_user", "contracts_manager", "admin"):
        r = await client.get(
            "/directory/users", headers={"Authorization": f"Bearer {make_token(tenant, [role])}"}
        )
        assert r.status_code == 200, r.text
        assert r.json() == [
            {"user_id": "kc-1", "name": "Name kc-1", "email": "kc-1@x.test", "roles": ["viewer"]},
            {"user_id": "kc-2", "name": "Name kc-2", "email": "kc-2@x.test", "roles": ["viewer"]},
        ]
    assert (await client.get("/directory/users")).status_code == 401
    no_role = await client.get(
        "/directory/users", headers={"Authorization": f"Bearer {make_token(tenant, [])}"}
    )
    assert no_role.status_code == 403


@pytest.mark.usefixtures("oidc_patched")
async def test_directory_users_api_unavailable(api: tuple[httpx.AsyncClient, Any]) -> None:
    client, app = api
    app.dependency_overrides[get_directory] = lambda: BrokenDirectory()
    r = await client.get(
        "/directory/users",
        headers={"Authorization": f"Bearer {make_token(uuid.uuid4(), ['viewer'])}"},
    )
    assert (r.status_code, r.json()["code"]) == (503, "directory_unavailable")
    assert "500" not in r.json()["detail"]


# --- Owner check when a clock starts ------------------------------------------------------


@pytest.fixture
def fixed_now(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        clocks, "now", lambda: datetime(2027, 3, 4, 9, tzinfo=ZoneInfo("Asia/Riyadh"))
    )


async def _event(owner_engine: AsyncEngine, store: ObjectStore, tenant: uuid.UUID) -> uuid.UUID:
    seeded = await seed_contract(owner_engine, store, tenant)
    [duty] = await add_register(owner_engine, seeded, [("20.2.1", "notice_to_send", "confirmed")])
    return await add_event(owner_engine, seeded, duty, date(2027, 3, 3))


async def _clock_count(owner_engine: AsyncEngine, tenant: uuid.UUID) -> int:
    async with owner_engine.connect() as conn:
        count: int = (
            await conn.execute(
                text("select count(*) from clocks where tenant_id = :t"), {"t": tenant}
            )
        ).scalar_one()
    return count


@pytest.mark.usefixtures("fixed_now")
async def test_unknown_owner_rejected(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant, other = register_tenants
    event_id = await _event(owner_engine, store, tenant)
    directory = FakeDirectory({tenant: people(tenant, "kc-1"), other: people(other, "kc-other")})

    for owner in ("kc-unknown", "kc-other"):  # unknown, or a user of another tenant
        async with tenant_session(tenant) as session:
            with pytest.raises(ClockError) as exc:
                await clocks.confirm_event(
                    session,
                    make_user(tenant),
                    event_id,
                    start_date=None,
                    owner_user_id=owner,
                    directory=directory,
                )
        assert (exc.value.status_code, exc.value.code) == (422, "unknown_owner")
    assert await _clock_count(owner_engine, tenant) == 0

    async with tenant_session(tenant) as session:
        clock = await clocks.confirm_event(
            session,
            make_user(tenant),
            event_id,
            start_date=None,
            owner_user_id=" kc-1 ",
            directory=directory,
        )
    assert clock.owner_user_id == "kc-1"


@pytest.mark.usefixtures("fixed_now")
async def test_owner_check_fails_closed_when_directory_is_down(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = register_tenants[0]
    event_id = await _event(owner_engine, store, tenant)
    async with tenant_session(tenant) as session:
        with pytest.raises(ClockError) as exc:
            await clocks.confirm_event(
                session,
                make_user(tenant),
                event_id,
                start_date=None,
                owner_user_id="kc-1",
                directory=BrokenDirectory(),
            )
    assert (exc.value.status_code, exc.value.code) == (503, "directory_unavailable")
    assert await _clock_count(owner_engine, tenant) == 0


@pytest.mark.usefixtures("fixed_now", "oidc_patched")
async def test_confirm_api_unknown_owner_and_directory_down(
    api: tuple[httpx.AsyncClient, Any],
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    client, app = api
    tenant = register_tenants[0]
    event_id = await _event(owner_engine, store, tenant)
    headers = {"Authorization": f"Bearer {make_token(tenant, ['contracts_manager'])}"}

    app.dependency_overrides[get_directory] = lambda: FakeDirectory({tenant: people(tenant, "a")})
    r = await client.post(
        f"/events/{event_id}/confirm", headers=headers, json={"owner_user_id": "nobody"}
    )
    assert (r.status_code, r.json()["code"]) == (422, "unknown_owner")

    app.dependency_overrides[get_directory] = lambda: BrokenDirectory()
    r = await client.post(
        f"/events/{event_id}/confirm", headers=headers, json={"owner_user_id": "a"}
    )
    assert (r.status_code, r.json()["code"]) == (503, "directory_unavailable")
    assert await _clock_count(owner_engine, tenant) == 0

    app.dependency_overrides[get_directory] = lambda: FakeDirectory({tenant: people(tenant, "a")})
    r = await client.post(
        f"/events/{event_id}/confirm", headers=headers, json={"owner_user_id": "a"}
    )
    assert r.status_code == 201, r.text


# --- Live Keycloak ------------------------------------------------------------------------


@pytest.mark.keycloak
async def test_live_keycloak_directory_lists_tenant_a_users() -> None:
    settings = get_settings()
    if not settings.directory_client_secret.get_secret_value():
        pytest.skip("BINA_DIRECTORY_CLIENT_SECRET is not set")
    base = settings.oidc_issuer.rstrip("/")
    try:
        async with httpx.AsyncClient(timeout=3.0) as probe:
            (await probe.get(f"{base}/.well-known/openid-configuration")).raise_for_status()
    except httpx.HTTPError as exc:
        pytest.skip(f"Keycloak not reachable: {type(exc).__name__}")

    directory = KeycloakDirectory.from_settings(settings)
    try:
        users_a = await directory.users(TENANT_A)
        users_b = await directory.users(TENANT_B)
    finally:
        await directory.aclose()
    emails_a = {u.email for u in users_a}
    assert {"ali@tenant-a.test", "pat@tenant-a.test", "vic@tenant-a.test"} <= emails_a
    assert "sara@tenant-b.test" not in emails_a
    assert "sara@tenant-b.test" in {u.email for u in users_b}
    ali = next(u for u in users_a if u.email == "ali@tenant-a.test")
    assert {"admin", "contracts_manager"} <= ali.roles


def test_keycloak_directory_from_settings_prefers_the_internal_url() -> None:
    settings = get_settings().model_copy(
        update={
            "oidc_issuer": "https://manara.local/auth/realms/manara",
            "oidc_internal_url": "http://keycloak:8080/auth/",
        }
    )
    directory = KeycloakDirectory.from_settings(settings)
    assert directory.base_url == "http://keycloak:8080/auth"
    assert directory.realm == "manara"
