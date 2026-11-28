"""``python -m app.platform``: companies, users, the owner and the demo users (Task 6).

Keycloak is faked with an in-memory admin API behind ``httpx.MockTransport``; no test calls a
real Keycloak. The database and the S3 test bucket are the Compose ones.
"""

import io
import json
import uuid
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest
import pytest_asyncio
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.config import Settings, get_settings
from app.demo.seed import DEMO_COMPANY, DemoUsers
from app.demo.wipe import wipe_tenant
from app.documents.storage import ObjectStore
from app.platform import cli
from app.platform.events import record_platform_event_now
from app.platform.provisioning import KeycloakProvisioner
from tests.demo.conftest import store

__all__ = ["store"]

pytestmark = pytest.mark.usefixtures("app_engine_reset")

KEY_FILE = Path(__file__).resolve().parents[1] / "fixtures" / "licence-dev-keys" / "dev-private.pem"
REALM = "bina"
CLIENT_SECRET = "provisioning-secret-do-not-log"
PASSWORD = "Temp-pass-1234"
REALM_ROLES = ("admin", "contracts_manager", "project_user", "viewer", "platform_owner")


class FakeKeycloak:
    """The parts of the Keycloak admin API the provisioner uses, over an in-memory realm.

    Like Keycloak, the ``q=tenant_id:X`` search is loose: it returns every user whose attribute
    *contains* X among its values, so the provisioner's exact check is what keeps other users safe.
    """

    def __init__(self) -> None:
        self.users: dict[str, dict[str, Any]] = {}
        self.roles: dict[str, set[str]] = {}
        self.deleted: list[str] = []
        self.token_clients: list[str] = []
        self.down = False  # Keycloak unreachable: every call fails to connect
        self.go_down_on: tuple[str, str] | None = None  # (method, path suffix) that takes it down

    def add(self, email: str, tenant_ids: list[str], roles: set[str] | None = None) -> str:
        user_id = str(uuid.uuid4())
        self.users[user_id] = {
            "id": user_id,
            "username": email,
            "email": email,
            "enabled": True,
            "attributes": {"tenant_id": tenant_ids},
        }
        self.roles[user_id] = set(roles or ())
        return user_id

    def of_tenant(self, tenant_id: uuid.UUID) -> list[dict[str, Any]]:
        return [
            u for u in self.users.values() if u["attributes"].get("tenant_id") == [str(tenant_id)]
        ]

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if self.go_down_on is not None:
            method, suffix = self.go_down_on
            if request.method == method and path.endswith(suffix):
                self.down = True
        if self.down:
            raise httpx.ConnectError("keycloak is down", request=request)
        if path == f"/realms/{REALM}/protocol/openid-connect/token":
            form = parse_qs(request.content.decode())
            assert form["client_secret"] == [CLIENT_SECRET]
            self.token_clients.append(form["client_id"][0])
            return httpx.Response(200, json={"access_token": "kc-token", "expires_in": 300})
        assert request.headers["Authorization"] == "Bearer kc-token"
        prefix = f"/admin/realms/{REALM}"
        assert path.startswith(prefix), path
        rest = path[len(prefix) :].strip("/").split("/")
        if rest[0] == "roles" and request.method == "GET":
            name = rest[1]
            if name not in REALM_ROLES:
                return httpx.Response(404)
            return httpx.Response(200, json={"id": f"role-{name}", "name": name})
        if rest == ["users"] and request.method == "GET":
            params = request.url.params
            if "email" in params:
                found = [u for u in self.users.values() if u["email"] == params["email"]]
            else:
                key, _, value = params["q"].partition(":")
                found = [
                    u
                    for u in self.users.values()
                    if any(value in v for v in u["attributes"].get(key, []))
                ]
            first, size = int(params.get("first", "0")), int(params.get("max", "100"))
            return httpx.Response(200, json=found[first : first + size])
        if rest == ["users"] and request.method == "POST":
            body = json.loads(request.content)
            if any(u["email"] == body["email"] for u in self.users.values()):
                return httpx.Response(409)
            user_id = self.add(body["email"], body["attributes"]["tenant_id"])
            self.users[user_id].update(
                {k: body[k] for k in ("firstName", "lastName", "credentials") if k in body}
            )
            return httpx.Response(201, headers={"Location": f"{request.url}/{user_id}"})
        user_id = rest[1]
        if user_id not in self.users:
            return httpx.Response(404)
        if len(rest) == 2 and request.method == "DELETE":
            del self.users[user_id]
            self.deleted.append(user_id)
            return httpx.Response(204)
        if rest[2:] == ["role-mappings", "realm"]:
            if request.method == "POST":
                self.roles[user_id] |= {r["name"] for r in json.loads(request.content)}
                return httpx.Response(204)
            if request.method == "DELETE":
                self.roles[user_id] -= {r["name"] for r in json.loads(request.content)}
                return httpx.Response(204)
            return httpx.Response(200, json=[{"name": r} for r in sorted(self.roles[user_id])])
        raise AssertionError(f"unexpected Keycloak call {request.method} {path}")


@pytest.fixture
def keycloak() -> FakeKeycloak:
    return FakeKeycloak()


def _settings() -> Settings:
    return get_settings().model_copy(
        update={
            "dev_licence_key_file": str(KEY_FILE),
            "oidc_issuer": f"http://keycloak.test/realms/{REALM}",
            "oidc_internal_url": "",
            "provisioning_client_secret": SecretStr(CLIENT_SECRET),
        }
    )


@pytest_asyncio.fixture
async def companies(owner_engine: AsyncEngine, store: ObjectStore) -> AsyncIterator[list[str]]:
    """Names of companies the test makes; afterwards any left are wiped and deleted, with their
    platform log rows."""
    names: list[str] = []
    yield names
    for name in names:
        async with owner_engine.connect() as conn:
            ids = [
                i
                for (i,) in await conn.execute(
                    text("select id from tenants where name = :n"), {"n": name}
                )
            ]
        for tenant_id in ids:
            await wipe_tenant(owner_engine, store, tenant_id, force=True)
            async with owner_engine.begin() as conn:
                await conn.execute(text("delete from tenants where id = :t"), {"t": tenant_id})
                await conn.execute(
                    text("delete from platform_events where subject = :s"), {"s": str(tenant_id)}
                )
        async with owner_engine.begin() as conn:  # companies already removed (rolled back)
            await conn.execute(
                text(
                    "delete from platform_events where subject in (select subject from "
                    "platform_events where data->>'name' = :n)"
                ),
                {"n": name},
            )


@pytest_asyncio.fixture
async def platform_slots(owner_engine: AsyncEngine, store: ObjectStore) -> AsyncIterator[None]:
    """Empty Platform and demo slots in ``platform_settings``; afterwards the tenants the test
    made there are removed and the row is put back as it was."""
    cols = ("demo_tenant_id", "platform_tenant_id", "updated_by")
    async with owner_engine.begin() as conn:
        before = dict(
            (
                await conn.execute(
                    text(f"select {', '.join(cols)} from platform_settings where id = 1")
                )
            )
            .mappings()
            .one()
        )
        await conn.execute(
            text(
                "update platform_settings set demo_tenant_id = null, platform_tenant_id = null "
                "where id = 1"
            )
        )
    try:
        yield
    finally:
        async with owner_engine.connect() as conn:
            made = (
                await conn.execute(
                    text(
                        "select demo_tenant_id, platform_tenant_id from platform_settings "
                        "where id = 1"
                    )
                )
            ).one()
        for tenant_id in made:
            if tenant_id is not None and tenant_id not in before.values():
                await wipe_tenant(owner_engine, store, tenant_id, force=True)
                async with owner_engine.begin() as conn:
                    await conn.execute(text("delete from tenants where id = :t"), {"t": tenant_id})
                    await conn.execute(
                        text("delete from platform_events where subject = :s"),
                        {"s": str(tenant_id)},
                    )
        sets = ", ".join(f"{c} = :{c}" for c in before)
        async with owner_engine.begin() as conn:
            await conn.execute(text(f"update platform_settings set {sets} where id = 1"), before)


async def _run(
    argv: list[str], keycloak: FakeKeycloak, store: ObjectStore, stdin: str = PASSWORD + "\n"
) -> int:
    return await cli.run(
        argv,
        settings=_settings(),
        transport=keycloak.transport(),
        store=store,
        stdin=io.StringIO(stdin),
    )


async def _scalar(
    owner: AsyncEngine, sql: str, tenant_id: uuid.UUID | None = None, **params: Any
) -> Any:
    async with owner.begin() as conn:
        if tenant_id is not None:  # tenant tables force row-level security
            await conn.execute(
                text("select set_config('app.tenant_id', :t, true)"), {"t": str(tenant_id)}
            )
            params["t"] = tenant_id
        return await conn.scalar(text(sql), params)


async def _tenant(owner: AsyncEngine, name: str) -> uuid.UUID:
    found = await _scalar(owner, "select id from tenants where name = :n", n=name)
    assert found is not None, name
    return uuid.UUID(str(found))


async def _events(owner: AsyncEngine, subject: str) -> list[tuple[str, dict[str, Any]]]:
    async with owner.connect() as conn:
        rows = await conn.execute(
            text("select action, data from platform_events where subject = :s order by id"),
            {"s": subject},
        )
        return [(r.action, r.data) for r in rows]


def _name() -> str:
    return f"CLI Test Co {uuid.uuid4().hex[:8]}"


async def _create(
    keycloak: FakeKeycloak, store: ObjectStore, companies: list[str], *extra: str
) -> str:
    name = _name()
    companies.append(name)
    email = f"admin-{uuid.uuid4().hex[:6]}@cli.test"
    code = await _run(
        ["company", "create", "--name", name, "--admin-email", email, "--password-stdin", *extra],
        keycloak,
        store,
    )
    assert code == 0
    return name


async def test_company_create_sets_tenant_roles_seat_licence(
    owner_engine: AsyncEngine,
    store: ObjectStore,
    keycloak: FakeKeycloak,
    companies: list[str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    name = await _create(keycloak, store, companies, "--seats", "7", "--country", "AE")
    tenant_id = await _tenant(owner_engine, name)

    assert (
        await _scalar(owner_engine, "select country from tenants where id = :i", i=tenant_id)
        == "AE"
    )
    [admin] = keycloak.of_tenant(tenant_id)
    assert keycloak.roles[admin["id"]] == {"admin", "contracts_manager"}
    assert admin["credentials"] == [{"type": "password", "value": PASSWORD, "temporary": True}]
    assert set(keycloak.token_clients) == {"manara-provisioning"}
    # A pooled dev licence for both modules, and the admin holds a seat.
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("select set_config('app.tenant_id', :t, true)"), {"t": str(tenant_id)}
        )
        licence = (
            await conn.execute(
                text("select seat_mode, file_text from licences where tenant_id = :t"),
                {"t": tenant_id},
            )
        ).one()
        seats = (
            await conn.execute(
                text("select user_id, seat_key from licence_seats where tenant_id = :t"),
                {"t": tenant_id},
            )
        ).all()
    assert licence.seat_mode == "pooled"
    assert [(s.user_id, s.seat_key) for s in seats] == [(admin["id"], "pooled")]
    out = capsys.readouterr()
    assert str(tenant_id) in out.out
    assert PASSWORD not in out.out + out.err  # read from stdin, never echoed

    # The same name again is refused, and nothing new appears in Keycloak.
    users_before = len(keycloak.users)
    code = await _run(
        [
            "company",
            "create",
            "--name",
            name.upper(),
            "--admin-email",
            "x@cli.test",
            "--password-stdin",
        ],
        keycloak,
        store,
    )
    assert code == 1 and len(keycloak.users) == users_before


async def test_company_create_undoes_the_tenant_when_the_admin_email_is_taken(
    owner_engine: AsyncEngine, store: ObjectStore, keycloak: FakeKeycloak, companies: list[str]
) -> None:
    keycloak.add("taken@cli.test", [str(uuid.uuid4())])
    name = _name()
    companies.append(name)
    code = await _run(
        [
            "company",
            "create",
            "--name",
            name,
            "--admin-email",
            "taken@cli.test",
            "--password-stdin",
        ],
        keycloak,
        store,
    )
    assert code == 1
    assert await _scalar(owner_engine, "select count(*) from tenants where name = :n", n=name) == 0


def test_passwords_are_never_arguments() -> None:
    parser = cli.parser()
    for argv in (
        ["company", "create", "--name", "N", "--admin-email", "e@x.test", "--admin-password", "p"],
        [
            "company",
            "user",
            "add",
            "--company",
            "N",
            "--email",
            "e@x.test",
            "--role",
            "viewer",
            "--password",
            "p",
        ],
        ["owner", "create", "--email", "e@x.test", "--password", "p"],
    ):
        with pytest.raises(SystemExit):
            parser.parse_args(argv)


def test_password_prompt_needs_the_same_answer_twice(monkeypatch: pytest.MonkeyPatch) -> None:
    answers = iter(["Long-enough-1", "Long-enough-2"])
    monkeypatch.setattr("app.platform.cli.getpass.getpass", lambda prompt: next(answers))
    with pytest.raises(cli.PlatformCliError, match="do not match"):
        cli.read_password("admin", from_stdin=False, stdin=io.StringIO())
    with pytest.raises(cli.PlatformCliError, match="at least"):
        cli.read_password("admin", from_stdin=True, stdin=io.StringIO("short\n"))
    assert cli.read_password("admin", from_stdin=True, stdin=io.StringIO("Long-enough-1\n")) == (
        "Long-enough-1"
    )


async def test_user_add_with_and_without_seat(
    owner_engine: AsyncEngine, store: ObjectStore, keycloak: FakeKeycloak, companies: list[str]
) -> None:
    name = await _create(keycloak, store, companies)
    tenant_id = await _tenant(owner_engine, name)
    base = ["company", "user", "add", "--company", name, "--password-stdin"]
    assert (
        await _run(
            [*base, "--email", "pm@cli.test", "--role", "project_user", "--seat"], keycloak, store
        )
        == 0
    )
    assert await _run([*base, "--email", "look@cli.test", "--role", "viewer"], keycloak, store) == 0
    # A viewer needs no seat: refused, and the half-made user is removed again.
    assert (
        await _run([*base, "--email", "v2@cli.test", "--role", "viewer", "--seat"], keycloak, store)
        == 1
    )
    assert await _run([*base, "--email", "x@cli.test", "--role", "superuser"], keycloak, store) == 2

    by_email = {u["email"]: u for u in keycloak.of_tenant(tenant_id)}
    assert set(by_email) >= {"pm@cli.test", "look@cli.test"} and "v2@cli.test" not in by_email
    assert keycloak.roles[by_email["pm@cli.test"]["id"]] == {"project_user"}
    assert by_email["pm@cli.test"]["credentials"][0]["temporary"] is True
    seated = await _scalar(
        owner_engine,
        "select count(*) from licence_seats where tenant_id = :t and user_id = :u",
        tenant_id,
        u=by_email["pm@cli.test"]["id"],
    )
    assert seated == 1


async def test_wipe_requires_matching_confirm(
    owner_engine: AsyncEngine, store: ObjectStore, keycloak: FakeKeycloak, companies: list[str]
) -> None:
    name = await _create(keycloak, store, companies)
    tenant_id = await _tenant(owner_engine, name)
    for confirm in (name.lower(), name + " ", "yes"):
        assert (
            await _run(["company", "wipe", "--name", name, "--confirm", confirm], keycloak, store)
            == 1
        )
    assert (
        await _run(["company", "wipe", "--name", name], keycloak, store) == 2
    )  # --confirm required
    assert (
        await _scalar(owner_engine, "select count(*) from tenants where id = :i", i=tenant_id) == 1
    )
    assert keycloak.of_tenant(tenant_id) and not keycloak.deleted

    assert await _run(["company", "wipe", "--name", name, "--confirm", name], keycloak, store) == 0
    assert (
        await _scalar(owner_engine, "select count(*) from tenants where id = :i", i=tenant_id) == 0
    )
    assert (
        await _scalar(owner_engine, "select count(*) from licences where tenant_id = :t", tenant_id)
        == 0
    )


async def test_wipe_removes_keycloak_users_of_that_tenant_only(
    owner_engine: AsyncEngine, store: ObjectStore, keycloak: FakeKeycloak, companies: list[str]
) -> None:
    doomed = await _create(keycloak, store, companies)
    kept = await _create(keycloak, store, companies)
    doomed_id, kept_id = await _tenant(owner_engine, doomed), await _tenant(owner_engine, kept)
    await _run(
        [
            "company",
            "user",
            "add",
            "--company",
            doomed,
            "--email",
            "two@cli.test",
            "--role",
            "viewer",
            "--password-stdin",
        ],
        keycloak,
        store,
    )
    # Users the loose search also finds: two tenant ids, or none that is exact.
    shared = keycloak.add("shared@cli.test", [str(doomed_id), str(kept_id)])
    unrelated = keycloak.add("other@cli.test", [str(uuid.uuid4())])
    doomed_users = {u["id"] for u in keycloak.of_tenant(doomed_id)}
    kept_users = {u["id"] for u in keycloak.of_tenant(kept_id)}
    assert len(doomed_users) == 2 and len(kept_users) == 1

    assert (
        await _run(["company", "wipe", "--name", doomed, "--confirm", doomed], keycloak, store) == 0
    )

    assert set(keycloak.deleted) == doomed_users
    assert {shared, unrelated} | kept_users <= set(keycloak.users)
    assert await _scalar(owner_engine, "select count(*) from tenants where id = :i", i=kept_id) == 1
    assert (
        await _scalar(owner_engine, "select count(*) from licences where tenant_id = :t", kept_id)
        == 1
    )


@pytest.mark.usefixtures("platform_slots")
async def test_wipe_refuses_the_platform_and_demo_tenants(
    owner_engine: AsyncEngine, store: ObjectStore, keycloak: FakeKeycloak, tmp_path: Path
) -> None:
    await _run(
        ["owner", "create", "--email", "owner@cli.test", "--password-stdin"], keycloak, store
    )
    await _run(
        ["demo-users", "--out", str(tmp_path / "u.json"), "--password-stdin"], keycloak, store
    )
    for name in ("Platform", DEMO_COMPANY):
        assert (
            await _run(["company", "wipe", "--name", name, "--confirm", name], keycloak, store) == 1
        )
        assert (
            await _scalar(owner_engine, "select count(*) from tenants where name = :n", n=name) == 1
        )
    assert not keycloak.deleted


@pytest.mark.usefixtures("platform_slots")
async def test_owner_has_only_platform_owner(
    owner_engine: AsyncEngine, store: ObjectStore, keycloak: FakeKeycloak
) -> None:
    assert (
        await _run(
            ["owner", "create", "--email", "owner@cli.test", "--password-stdin"], keycloak, store
        )
        == 0
    )

    platform_id = await _scalar(
        owner_engine, "select platform_tenant_id from platform_settings where id = 1"
    )
    assert platform_id is not None
    assert (
        await _scalar(owner_engine, "select name from tenants where id = :i", i=platform_id)
        == "Platform"
    )
    assert (
        await _scalar(owner_engine, "select country from tenants where id = :i", i=platform_id)
        == "SA"
    )
    [owner] = keycloak.of_tenant(platform_id)
    assert keycloak.roles[owner["id"]] == {"platform_owner"}
    assert owner["credentials"][0]["temporary"] is False
    # No seat and no licence in the Platform tenant.
    for table in ("licence_seats", "licences"):
        assert (
            await _scalar(
                owner_engine, f"select count(*) from {table} where tenant_id = :t", platform_id
            )
            == 0
        )
    # Again: the same Platform tenant, the existing owner left as it is.
    assert (
        await _run(
            ["owner", "create", "--email", "owner@cli.test", "--password-stdin"], keycloak, store
        )
        == 0
    )
    assert len(keycloak.of_tenant(platform_id)) == 1
    assert (
        await _scalar(owner_engine, "select platform_tenant_id from platform_settings where id = 1")
        == platform_id
    )
    # The Platform tenant takes no company users.
    code = await _run(
        [
            "company",
            "user",
            "add",
            "--company",
            "Platform",
            "--email",
            "u@cli.test",
            "--role",
            "admin",
            "--password-stdin",
        ],
        keycloak,
        store,
    )
    assert code == 1


@pytest.mark.usefixtures("platform_slots")
async def test_demo_users_writes_the_seed_users_file(
    owner_engine: AsyncEngine, store: ObjectStore, keycloak: FakeKeycloak, tmp_path: Path
) -> None:
    out = tmp_path / ".state" / "demo-users.json"
    argv = ["demo-users", "--out", str(out), "--password-stdin"]
    assert await _run(argv, keycloak, store) == 0

    demo_id = await _scalar(
        owner_engine, "select demo_tenant_id from platform_settings where id = 1"
    )
    assert (
        await _scalar(owner_engine, "select name from tenants where id = :i", i=demo_id)
        == DEMO_COMPANY
    )
    users = DemoUsers.from_json(out.read_text(encoding="utf-8"))
    assert users.tenant_id == demo_id
    roles = {u["email"]: keycloak.roles[u["id"]] for u in keycloak.of_tenant(demo_id)}
    assert roles == {
        "demo-admin@manara.local": {"admin", "contracts_manager"},
        "demo-planner@manara.local": {"project_user"},
        "demo-viewer@manara.local": {"viewer"},
    }
    by_email = {u["email"]: u["id"] for u in keycloak.of_tenant(demo_id)}
    assert (users.admin, users.planner, users.viewer) == (
        by_email["demo-admin@manara.local"],
        by_email["demo-planner@manara.local"],
        by_email["demo-viewer@manara.local"],
    )
    # Again (one password per user this time): the same users and tenant, no new ones.
    assert (
        await _run(argv, keycloak, store, stdin="Pw-admin-123\nPw-planner-1\nPw-viewer-12\n") == 0
    )
    assert DemoUsers.from_json(out.read_text(encoding="utf-8")) == users
    assert len(keycloak.of_tenant(demo_id)) == 3


@pytest.mark.usefixtures("platform_slots")
async def test_company_list_labels_platform_and_demo(
    owner_engine: AsyncEngine,
    store: ObjectStore,
    keycloak: FakeKeycloak,
    companies: list[str],
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    await _run(
        ["owner", "create", "--email", "owner@cli.test", "--password-stdin"], keycloak, store
    )
    await _run(
        ["demo-users", "--out", str(tmp_path / "u.json"), "--password-stdin"], keycloak, store
    )
    name = await _create(keycloak, store, companies)
    tenant_id = await _tenant(owner_engine, name)
    capsys.readouterr()
    assert await _run(["company", "list"], keycloak, store) == 0
    lines = capsys.readouterr().out.splitlines()
    [line] = [x for x in lines if str(tenant_id) in x]
    assert name in line and " 1 users" in line and " 0 projects" in line and "licence to " in line
    async with owner_engine.connect() as conn:
        special = (
            await conn.execute(
                text(
                    "select platform_tenant_id, demo_tenant_id from platform_settings where id = 1"
                )
            )
        ).one()
    for tenant, label in zip(special, ("[platform]", "[demo]"), strict=True):
        [found] = [x for x in lines if str(tenant) in x]
        assert label in found
    assert "[platform]" not in line and "[demo]" not in line


async def test_events_recorded(
    owner_engine: AsyncEngine, store: ObjectStore, keycloak: FakeKeycloak, companies: list[str]
) -> None:
    name = await _create(keycloak, store, companies)
    tenant_id = await _tenant(owner_engine, name)
    await _run(
        [
            "company",
            "user",
            "add",
            "--company",
            name,
            "--email",
            "pm@cli.test",
            "--role",
            "project_user",
            "--seat",
            "--password-stdin",
        ],
        keycloak,
        store,
    )
    assert await _run(["company", "wipe", "--name", name, "--confirm", name], keycloak, store) == 0

    events = await _events(owner_engine, str(tenant_id))
    assert [action for action, _ in events] == [
        "company.created",
        "company.user_added",
        "company.wiped",
        "company.wipe_step",
        "company.wipe_step",
    ]
    created, added, wiped, keycloak_step, row_step = (data for _, data in events)
    assert (
        created["name"] == name
        and created["seats"] == 5
        and created["licence_id"].startswith("DEV-")
    )
    assert added["role"] == "project_user" and added["seat"] is True
    assert wiped["name"] == name and wiped["reason"] == "company_wipe"
    assert keycloak_step == {"step": "keycloak_users", "ok": True, "deleted": 2}
    assert row_step == {"step": "tenant_row", "ok": True}
    assert wiped["rows"] > 0 and wiped["tables"]["licences"] == 1 and wiped["objects"] == 0
    raw = json.dumps(events)
    assert PASSWORD not in raw and CLIENT_SECRET not in raw


def test_main_without_owner_url_is_a_clear_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = get_settings().model_copy(update={"database_owner_url": ""})
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    assert cli.main(["company", "list"]) == 1
    assert "BINA_DATABASE_OWNER_URL" in capsys.readouterr().err


@pytest.fixture(autouse=True)
def _no_real_keycloak(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Belt and braces: any HTTP call that is not to the fake fails the test."""
    real = httpx.AsyncClient.__init__

    def guarded(self: httpx.AsyncClient, *args: Any, **kwargs: Any) -> None:
        assert kwargs.get("transport") is not None, "a test reached for a real Keycloak"
        real(self, *args, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "__init__", guarded)
    yield


# --- fix round 1: rollback, part-done wipes, argv echo, owner roles, paging ----------------


def _create_argv(name: str, email: str) -> list[str]:
    return ["company", "create", "--name", name, "--admin-email", email, "--password-stdin"]


async def _count_named(owner: AsyncEngine, name: str) -> int:
    return int(await _scalar(owner, "select count(*) from tenants where name = :n", n=name))


async def test_create_with_keycloak_down_leaves_no_tenant_and_can_be_retried(
    owner_engine: AsyncEngine,
    store: ObjectStore,
    keycloak: FakeKeycloak,
    companies: list[str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    name = _name()
    companies.append(name)
    # Keycloak goes away when the admin is posted, after the tenant row is written.
    keycloak.go_down_on = ("POST", "/users")
    assert await _run(_create_argv(name, "late@cli.test"), keycloak, store) == 1
    assert await _count_named(owner_engine, name) == 0
    err = capsys.readouterr().err
    assert "cleanup of keycloak_users failed (ProvisioningError)" in err
    async with owner_engine.connect() as conn:
        [(subject, data)] = (
            await conn.execute(
                text(
                    "select subject, data from platform_events "
                    "where action = 'company.create_rolled_back' and data->>'name' = :n"
                ),
                {"n": name},
            )
        ).all()
    assert data["failed_step"] == "keycloak_user" and data["error"] == "ProvisioningError"
    assert data["cleaned"] == ["rows_and_files", "tenant_row"]
    assert data["not_cleaned"] == ["keycloak_users"]
    assert f"python -m app.platform company keycloak-cleanup --tenant {subject}" in err

    # Keycloak back: the cleanup command runs, and the same name can be created again.
    keycloak.down, keycloak.go_down_on = False, None
    assert await _run(["company", "keycloak-cleanup", "--tenant", subject], keycloak, store) == 0
    assert await _run(_create_argv(name, "late@cli.test"), keycloak, store) == 0
    await _tenant(owner_engine, name)


async def test_create_with_keycloak_down_from_the_start_writes_nothing(
    owner_engine: AsyncEngine, store: ObjectStore, keycloak: FakeKeycloak, companies: list[str]
) -> None:
    name = _name()
    companies.append(name)
    keycloak.down = True
    assert await _run(_create_argv(name, "early@cli.test"), keycloak, store) == 1
    assert await _count_named(owner_engine, name) == 0


@pytest.mark.parametrize("broken", ["rows_and_files", "keycloak_users", "tenant_row", "event"])
async def test_each_rollback_step_runs_when_another_fails(
    owner_engine: AsyncEngine,
    store: ObjectStore,
    keycloak: FakeKeycloak,
    companies: list[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    broken: str,
) -> None:
    """The create fails late (its own event), with the admin, licence and seat made. One cleanup
    step is broken; every other one still runs, and the original error is the one reported."""
    name = _name()
    companies.append(name)

    async def event(owner: AsyncEngine, actor: str, action: str, subject: str, data: Any) -> None:
        if action == "company.created":
            raise cli.PlatformCliError("created event refused")
        if action == "company.create_rolled_back" and broken == "event":
            raise OSError("log down")
        await record_platform_event_now(owner, actor, action, subject, data)

    async def fail(*args: Any, **kwargs: Any) -> Any:
        raise OSError(f"{broken} broken")

    monkeypatch.setattr(cli, "record_platform_event_now", event)
    if broken == "rows_and_files":
        monkeypatch.setattr(cli, "wipe_tenant", fail)
    elif broken == "keycloak_users":
        monkeypatch.setattr(KeycloakProvisioner, "delete_tenant_users", fail)
    elif broken == "tenant_row":
        monkeypatch.setattr(cli, "_delete_tenant_row", fail)

    assert await _run(_create_argv(name, "late2@cli.test"), keycloak, store) == 1
    err = capsys.readouterr().err
    assert "error: created event refused" in err  # the original error, not a cleanup one
    if broken == "event":
        assert "the rollback could not be recorded (OSError)" in err
    else:
        assert f"cleanup of {broken} failed (OSError)" in err
    if broken == "rows_and_files":
        assert f"company wipe --name '{name}' --confirm '{name}' --force" in err

    kept = await _count_named(owner_engine, name) == 1
    assert kept is (broken in ("rows_and_files", "tenant_row"))
    assert (keycloak.users == {}) is (broken != "keycloak_users")
    if broken != "rows_and_files":  # the wipe ran: no licence or seat is left
        tenant_id = await _scalar(
            owner_engine,
            "select subject from platform_events where action = 'company.wiped' "
            "and data->>'name' = :n",
            n=name,
        )
        for table in ("licences", "licence_seats"):
            left = await _scalar(
                owner_engine,
                f"select count(*) from {table} where tenant_id = :t",
                uuid.UUID(tenant_id),
            )
            assert left == 0, table


async def test_wipe_with_keycloak_down_still_records_the_wipe(
    owner_engine: AsyncEngine,
    store: ObjectStore,
    keycloak: FakeKeycloak,
    companies: list[str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    name = await _create(keycloak, store, companies)
    tenant_id = await _tenant(owner_engine, name)
    keycloak.down = True
    wipe = ["company", "wipe", "--name", name, "--confirm", name]
    assert await _run(wipe, keycloak, store) == 1
    assert "run the same wipe again" in capsys.readouterr().err
    events = await _events(owner_engine, str(tenant_id))
    assert [action for action, _ in events][-2:] == ["company.wiped", "company.wipe_step"]
    assert events[-2][1]["rows"] > 0 and events[-2][1]["tables"]["licences"] == 1
    assert events[-1][1] == {"step": "keycloak_users", "ok": False, "error": "ProvisioningError"}
    assert await _scalar(owner_engine, "select count(*) from tenants where id = :i", i=tenant_id)

    keycloak.down = False  # the same command finishes it
    assert await _run(wipe, keycloak, store) == 0
    assert not await _scalar(
        owner_engine, "select count(*) from tenants where id = :i", i=tenant_id
    )
    assert keycloak.of_tenant(tenant_id) == []


@pytest.mark.parametrize(
    "argv",
    [
        ["owner", "create", "--email", "e@x.test", "--password", "S3cret-typed-value"],
        ["owner", "create", "--email", "e@x.test", "--password=S3cret-typed-value"],
        ["owner", "create", "--email", "e@x.test", "--password-stdin=S3cret-typed-value"],
        ["demo-users", "--password-stdin=S3cret-typed-value"],
        ["company", "wipe", "--name", "N", "--confirm", "N", "--force=S3cret-typed-value"],
        [
            "company",
            "user",
            "add",
            "--company",
            "N",
            "--email",
            "e@x.test",
            "--role=S3cret-typed-value",
            "--password-stdin",
        ],
        [
            "company",
            "create",
            "--name",
            "N",
            "--admin-email",
            "e@x.test",
            "--seats=S3cret-typed-value",
            "--password-stdin",
        ],
        ["company", "list", "S3cret-typed-value"],
        ["S3cret-typed-value"],
        [
            "company",
            "create",
            "--name",
            "N",
            "--admin-email",
            "e@x.test",
            "--admin-password",
            "S3cret-typed-value",
        ],
    ],
)
async def test_a_password_argument_is_refused_without_echo(
    argv: list[str], keycloak: FakeKeycloak, store: ObjectStore, capsys: pytest.CaptureFixture[str]
) -> None:
    assert await _run(argv, keycloak, store) == 2
    out = capsys.readouterr()
    assert "S3cret-typed-value" not in out.out + out.err
    assert "passwords are never arguments" in out.err


@pytest.mark.usefixtures("platform_slots")
async def test_existing_owner_keeps_only_platform_owner(
    owner_engine: AsyncEngine, store: ObjectStore, keycloak: FakeKeycloak
) -> None:
    argv = ["owner", "create", "--email", "owner@cli.test", "--password-stdin"]
    assert await _run(argv, keycloak, store) == 0
    platform_id = await _scalar(
        owner_engine, "select platform_tenant_id from platform_settings where id = 1"
    )
    [owner] = keycloak.of_tenant(platform_id)
    keycloak.roles[owner["id"]] |= {"admin", "viewer", "default-roles-bina"}  # console edits

    assert await _run(argv, keycloak, store) == 0
    assert keycloak.roles[owner["id"]] == {"platform_owner", "default-roles-bina"}
    events = await _events(owner_engine, str(platform_id))
    assert events[-1] == (
        "owner.roles_corrected",
        {"user_id": owner["id"], "removed": ["admin", "viewer"], "added": []},
    )


async def test_tenant_users_pages_past_one_hundred(keycloak: FakeKeycloak) -> None:
    tenant = uuid.uuid4()
    mine = {keycloak.add(f"u{i}@cli.test", [str(tenant)]) for i in range(250)}
    keycloak.add("other@cli.test", [str(uuid.uuid4())])
    provisioner = KeycloakProvisioner.from_settings(_settings(), transport=keycloak.transport())
    try:
        assert {u.user_id for u in await provisioner.tenant_users(tenant)} == mine
        assert await provisioner.delete_tenant_users(tenant) == 250
    finally:
        await provisioner.aclose()
    assert set(keycloak.deleted) == mine and len(keycloak.users) == 1


@pytest.mark.usefixtures("platform_slots")
async def test_keycloak_cleanup_refuses_a_tenant_that_still_has_a_row(
    owner_engine: AsyncEngine,
    store: ObjectStore,
    keycloak: FakeKeycloak,
    companies: list[str],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    await _run(
        ["owner", "create", "--email", "owner@cli.test", "--password-stdin"], keycloak, store
    )
    await _run(
        ["demo-users", "--out", str(tmp_path / "u.json"), "--password-stdin"], keycloak, store
    )
    live = await _tenant(owner_engine, await _create(keycloak, store, companies))
    async with owner_engine.connect() as conn:
        platform, demo = (
            await conn.execute(
                text(
                    "select platform_tenant_id, demo_tenant_id from platform_settings where id = 1"
                )
            )
        ).one()
    users_before = dict(keycloak.users)
    capsys.readouterr()
    for tenant_id in (live, platform, demo):
        argv = ["company", "keycloak-cleanup", "--tenant", str(tenant_id)]
        assert await _run(argv, keycloak, store) == 1
        assert "still exists; use company wipe" in capsys.readouterr().err
        assert keycloak.of_tenant(tenant_id)
    assert keycloak.users == users_before and not keycloak.deleted
