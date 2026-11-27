"""AI settings console API: encrypted write-only key, owner-only routes, audit, test call."""

import uuid
from collections.abc import AsyncIterator, Iterator
from typing import Any

import httpx
import pytest
import pytest_asyncio
from cryptography.fernet import Fernet
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app import auth
from app.config import get_settings
from app.main import create_app
from app.platform import ai_settings_api, secrets
from app.platform.secrets import decrypt, encrypt
from tests.jwt_helpers import AUDIENCE, ISSUER, JWKS, make_token

pytestmark = pytest.mark.usefixtures("app_engine_reset", "oidc_and_secrets", "restore_settings")

KEY = "sk-ant-api03-test-key-not-real-padding-WXYZ"
OTHER_KEY = "sk-ant-other-test-key-not-real-padx-1234"
ACTOR = "owner@platform.test"
_COLUMNS = (
    "model",
    "api_key_encrypted",
    "api_key_last4",
    "enabled",
    "monthly_cap_usd",
    "updated_by",
    "updated_at",
)


@pytest.fixture
def oidc_and_secrets(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Test issuer and JWKS, the real database settings, and a fresh secrets key."""
    monkeypatch.setenv("BINA_OIDC_ISSUER", ISSUER)
    monkeypatch.setenv("BINA_OIDC_AUDIENCE", AUDIENCE)
    monkeypatch.setenv("BINA_SECRETS_KEY", Fernet.generate_key().decode())
    get_settings.cache_clear()

    async def fake_fetch(issuer: str) -> dict[str, Any]:
        return JWKS

    monkeypatch.setattr(auth, "fetch_jwks", fake_fetch)
    auth.clear_jwks_cache()
    yield
    auth.clear_jwks_cache()
    get_settings.cache_clear()


@pytest_asyncio.fixture
async def restore_settings(owner_engine: AsyncEngine) -> AsyncIterator[None]:
    """The settings row is shared: put it back as it was, and drop this file's events."""
    cols = ", ".join(_COLUMNS)
    async with owner_engine.connect() as conn:
        before = (
            (await conn.execute(text(f"select {cols} from platform_settings where id = 1")))
            .mappings()
            .one()
        )
    yield
    sets = ", ".join(f"{c} = :{c}" for c in _COLUMNS)
    async with owner_engine.begin() as conn:
        await conn.execute(text(f"update platform_settings set {sets} where id = 1"), dict(before))
        await conn.execute(text("delete from platform_events where actor = :a"), {"a": ACTOR})


@pytest_asyncio.fixture
async def client() -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://t") as c:
        yield c


def owner(*extra: str) -> dict[str, str]:
    token = make_token(uuid.uuid4(), ["platform_owner", *extra], email=ACTOR)
    return {"Authorization": f"Bearer {token}"}


async def _put(client: AsyncClient, **body: Any) -> httpx.Response:
    return await client.put("/platform/ai", json=body, headers=owner())


async def _stored(owner_engine: AsyncEngine) -> Any:
    async with owner_engine.connect() as conn:
        return (
            await conn.execute(
                text(
                    "select api_key_encrypted, api_key_last4, model, updated_by, updated_at "
                    "from platform_settings where id = 1"
                )
            )
        ).one()


async def test_key_stored_encrypted_and_masked(
    client: AsyncClient, owner_engine: AsyncEngine
) -> None:
    before = (await _stored(owner_engine)).updated_at
    r = await _put(client, api_key=KEY)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["key_set"] is True
    assert body["key_masked"] == "sk-ant-…WXYZ"

    row = await _stored(owner_engine)
    assert row.api_key_encrypted is not None
    assert KEY.encode() not in bytes(row.api_key_encrypted)
    assert row.api_key_last4 == "WXYZ"
    assert row.updated_by == ACTOR
    assert row.updated_at > before  # PUT sets updated_at
    assert decrypt(bytes(row.api_key_encrypted)) == KEY


async def test_get_never_returns_key(client: AsyncClient) -> None:
    await _put(client, api_key=KEY, enabled=True, monthly_cap_usd="1000")
    r = await client.get("/platform/ai", headers=owner())
    assert r.status_code == 200
    assert KEY not in r.text
    body = r.json()
    assert set(body) == {
        "provider",
        "model",
        "models",
        "key_set",
        "key_masked",
        "enabled",
        "monthly_cap_usd",
        "month_spend_usd",
        "status",
    }
    assert body["provider"] == "anthropic"
    assert body["models"] == ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"]
    assert body["enabled"] is True
    assert body["monthly_cap_usd"] == 1000.0
    assert isinstance(body["month_spend_usd"], float)
    assert body["status"] == "ok"


async def test_status_values(client: AsyncClient) -> None:
    r = await _put(client, api_key="-", enabled=True)
    assert r.json()["status"] == "no_key"
    assert r.json()["key_masked"] is None
    r = await _put(client, api_key=KEY, enabled=False)
    assert r.json()["status"] == "off"
    r = await _put(client, enabled=True, monthly_cap_usd="0")  # spend 0 >= cap 0
    assert r.json()["status"] == "cap_reached"


async def test_put_empty_keeps_key_dash_clears(
    client: AsyncClient, owner_engine: AsyncEngine
) -> None:
    await _put(client, api_key=KEY)
    first = (await _stored(owner_engine)).api_key_encrypted

    for body in ({"api_key": ""}, {"api_key": None}, {}, {"model": "claude-haiku-5-5"}):
        r = await _put(client, **body)
        assert r.status_code == 200, body
        assert r.json()["key_set"] is True, body
        assert (await _stored(owner_engine)).api_key_encrypted == first, body

    r = await _put(client, api_key="-")
    assert r.status_code == 200
    assert (r.json()["key_set"], r.json()["key_masked"]) == (False, None)
    row = await _stored(owner_engine)
    assert (row.api_key_encrypted, row.api_key_last4) == (None, None)


async def test_audit_lists_fields_not_key(client: AsyncClient, owner_engine: AsyncEngine) -> None:
    await _put(client, api_key="-", model="claude-opus-5-5", enabled=False)  # a known start
    async with owner_engine.begin() as conn:
        await conn.execute(text("delete from platform_events where actor = :a"), {"a": ACTOR})

    await _put(client, api_key=KEY, model="claude-sonnet-5-5", enabled=True)
    await _put(client, model="claude-sonnet-5-5")  # nothing changed: no event
    async with owner_engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "select action, subject, data, data::text as raw from platform_events "
                    "where actor = :a order by id"
                ),
                {"a": ACTOR},
            )
        ).all()
    assert len(rows) == 1
    event = rows[0]
    assert (event.action, event.subject) == ("ai_settings.changed", "platform_settings")
    assert event.data == {"fields": ["api_key", "enabled", "model"]}
    assert KEY not in event.raw and "WXYZ" not in event.raw


async def test_routes_need_platform_owner(client: AsyncClient) -> None:
    tenant = uuid.uuid4()
    for roles in (["admin"], ["admin", "contracts_manager"], ["viewer"]):
        headers = {"Authorization": f"Bearer {make_token(tenant, roles, email=ACTOR)}"}
        for method, path in (("GET", ""), ("PUT", ""), ("POST", "/test")):
            r = await client.request(method, f"/platform/ai{path}", headers=headers, json={})
            assert r.status_code == 403, (roles, method, path)
            assert r.json()["code"] == "forbidden"
    assert (await client.get("/platform/ai")).status_code == 401


async def test_model_must_be_in_list_422(client: AsyncClient, owner_engine: AsyncEngine) -> None:
    before = (await _stored(owner_engine)).model
    r = await _put(client, model="gpt-4", api_key=KEY)
    assert r.status_code == 422
    assert r.json()["code"] == "invalid_request"
    assert KEY not in r.text and "gpt-4" not in r.text  # validation never echoes input
    assert (await _stored(owner_engine)).model == before

    r = await _put(client, api_key="short")
    assert (r.status_code, r.json()["code"]) == (422, "invalid_api_key")
    assert "short" not in r.text
    r = await _put(client, monthly_cap_usd="-1")
    assert r.status_code == 422


class _FakeClaude:
    """Stands in for ClaudeBackend: records the key it got, answers with a set error type."""

    made: list["_FakeClaude"] = []
    answer: str | None = None

    def __init__(self, api_key: str, model: str) -> None:
        self.api_key, self.model, self.closed = api_key, model, False
        _FakeClaude.made.append(self)

    async def ping(self) -> str | None:
        return _FakeClaude.answer

    async def aclose(self) -> None:
        self.closed = True


async def test_test_endpoint_reports_provider_error_without_key(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ai_settings_api, "ClaudeBackend", _FakeClaude)
    _FakeClaude.made = []

    await _put(client, api_key="-")
    r = await client.post("/platform/ai/test", headers=owner())
    assert r.json() == {"ok": False, "code": "no_ai_key"}
    assert _FakeClaude.made == []

    await _put(client, api_key=KEY, model="claude-haiku-5-5")
    _FakeClaude.answer = "authentication_error"
    r = await client.post("/platform/ai/test", headers=owner())
    assert r.status_code == 200
    assert r.json() == {"ok": False, "code": "authentication_error"}
    assert KEY not in r.text
    made = _FakeClaude.made[-1]
    assert (made.api_key, made.model, made.closed) == (KEY, "claude-haiku-5-5", True)

    _FakeClaude.answer = None
    r = await client.post("/platform/ai/test", headers=owner())
    assert r.json() == {"ok": True, "code": None}


async def test_missing_secrets_key_is_clear_500_code(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch, owner_engine: AsyncEngine
) -> None:
    await _put(client, api_key=KEY)  # stored with the fixture's key
    real = get_settings()
    for bad in (None, "", "   ", "not-a-fernet-key", "a" * 44, "a" * 42 + "=="):
        key = None if bad is None else SecretStr(bad)
        unset = real.model_copy(update={"secrets_key": key})
        monkeypatch.setattr(secrets, "get_settings", lambda s=unset: s)
        for method, path in (("PUT", ""), ("POST", "/test")):
            r = await client.request(
                method, f"/platform/ai{path}", headers=owner(), json={"api_key": OTHER_KEY}
            )
            assert r.status_code == 500, (bad, method)
            assert r.json()["code"] == "secrets_key_missing", (bad, method)
            assert OTHER_KEY not in r.text and KEY not in r.text
        assert (await client.get("/platform/ai", headers=owner())).status_code == 200
    assert (await _stored(owner_engine)).api_key_last4 == "WXYZ"  # the failed PUT changed nothing


async def test_stored_key_from_another_secrets_key_is_unreadable(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _put(client, api_key=KEY)
    monkeypatch.setenv("BINA_SECRETS_KEY", Fernet.generate_key().decode())
    get_settings.cache_clear()
    r = await client.post("/platform/ai/test", headers=owner())
    assert (r.status_code, r.json()["code"]) == (500, "secret_unreadable")


@pytest.mark.parametrize(
    "bad",
    [
        "x" * 48,  # not an Anthropic key
        "sk-ant-" + "a" * 32,  # 39 characters: too short for the last 4 to stay a small part
        "sk-ant-" + "é" * 40,  # not ASCII: it could never be sent in a header
        "sk-ant-" + "a" * 20 + " " + "a" * 20,
    ],
)
async def test_key_must_look_like_an_anthropic_key(
    client: AsyncClient, owner_engine: AsyncEngine, bad: str
) -> None:
    await _put(client, api_key=KEY)
    r = await _put(client, api_key=bad)
    assert (r.status_code, r.json()["code"]) == (422, "invalid_api_key")
    assert bad not in r.text
    assert (await _stored(owner_engine)).api_key_last4 == "WXYZ"  # unchanged

    ok = "sk-ant-" + "b" * 29 + "LAST"  # exactly 40
    r = await _put(client, api_key=ok)
    assert (r.status_code, r.json()["key_masked"]) == (200, "sk-ant-…LAST")


async def test_non_ascii_stored_key_fails_cleanly(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch, owner_engine: AsyncEngine
) -> None:
    """A key stored before the format check (or edited in the database) never reaches the
    HTTP client, where a non-ASCII header would raise: the test call answers a code, not 500."""
    monkeypatch.setattr(ai_settings_api, "ClaudeBackend", _FakeClaude)
    _FakeClaude.made = []
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "update platform_settings set api_key_encrypted = :k, api_key_last4 = 'ééé1' "
                "where id = 1"
            ),
            {"k": encrypt("sk-ant-" + "é" * 40 + "ééé1")},
        )
    r = await client.post("/platform/ai/test", headers=owner())
    assert r.status_code == 200
    assert r.json() == {"ok": False, "code": "invalid_api_key"}
    assert _FakeClaude.made == []
