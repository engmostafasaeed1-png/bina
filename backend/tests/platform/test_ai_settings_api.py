"""AI settings console API: on/off and the monthly cap, owner-only routes, audit."""

import uuid
from collections.abc import AsyncIterator, Iterator
from typing import Any

import httpx
import pytest
import pytest_asyncio
from cryptography.fernet import Fernet
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app import auth
from app.config import get_settings
from app.main import create_app
from tests.jwt_helpers import AUDIENCE, ISSUER, JWKS, make_token

pytestmark = pytest.mark.usefixtures("app_engine_reset", "oidc_and_secrets", "restore_settings")

KEY = "sk-ant-api03-test-key-not-real-padding-WXYZ"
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


async def test_get_returns_reduced_shape(client: AsyncClient) -> None:
    await _put(client, enabled=True, monthly_cap_usd="1000")
    r = await client.get("/platform/ai", headers=owner())
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"enabled", "monthly_cap_usd", "month_spend_usd", "status", "mode"}
    assert body["enabled"] is True
    assert body["monthly_cap_usd"] == 1000.0
    assert isinstance(body["month_spend_usd"], float)
    assert body["status"] == "ok"


async def test_status_values(client: AsyncClient) -> None:
    r = await _put(client, enabled=False)
    assert r.json()["status"] == "off"
    r = await _put(client, enabled=True, monthly_cap_usd="0")  # spend 0 >= cap 0
    assert r.json()["status"] == "cap_reached"
    r = await _put(client, enabled=True, monthly_cap_usd="1000")
    assert r.json()["status"] == "ok"  # keys belong to providers now: no "no_key"


async def test_put_cannot_set_key_or_model(client: AsyncClient, owner_engine: AsyncEngine) -> None:
    """Keys and models moved to the providers API: the old fields are refused, not ignored."""
    before = await _stored(owner_engine)
    for body in ({"api_key": KEY}, {"model": "claude-haiku-5-5"}):
        r = await _put(client, **body)
        assert (r.status_code, r.json()["code"]) == (422, "invalid_request"), body
        assert KEY not in r.text
    after = await _stored(owner_engine)
    assert (after.api_key_encrypted, after.model) == (before.api_key_encrypted, before.model)


async def test_audit_lists_fields_not_values(
    client: AsyncClient, owner_engine: AsyncEngine
) -> None:
    await _put(client, enabled=False, monthly_cap_usd="10")  # a known start
    async with owner_engine.begin() as conn:
        await conn.execute(text("delete from platform_events where actor = :a"), {"a": ACTOR})

    await _put(client, enabled=True, monthly_cap_usd="12345")
    await _put(client, enabled=True)  # nothing changed: no event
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
    assert event.data == {"fields": ["enabled", "monthly_cap_usd"]}
    assert "12345" not in event.raw


async def test_routes_need_platform_owner(client: AsyncClient) -> None:
    tenant = uuid.uuid4()
    for roles in (["admin"], ["admin", "contracts_manager"], ["viewer"]):
        headers = {"Authorization": f"Bearer {make_token(tenant, roles, email=ACTOR)}"}
        for method, path in (("GET", ""), ("PUT", "")):
            r = await client.request(method, f"/platform/ai{path}", headers=headers, json={})
            assert r.status_code == 403, (roles, method, path)
            assert r.json()["code"] == "forbidden"
    assert (await client.get("/platform/ai")).status_code == 401


async def test_cap_must_not_be_negative_422(client: AsyncClient) -> None:
    r = await _put(client, monthly_cap_usd="-1")
    assert (r.status_code, r.json()["code"]) == (422, "invalid_request")


@pytest.mark.parametrize("mode", ["claude", "fake", "settings"])
async def test_view_says_the_servers_ai_mode(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    """The console needs it: in ``claude`` and ``fake`` modes routing and pins are not used."""
    monkeypatch.setenv("BINA_AI_BACKEND", mode)
    monkeypatch.setenv("BINA_ANTHROPIC_API_KEY", "sk-ant-api03-mode-test-not-a-real-key-0000")
    get_settings.cache_clear()
    r = await client.get("/platform/ai", headers=owner())
    assert (r.status_code, r.json()["mode"]) == (200, mode)
    r = await _put(client, enabled=True)
    assert (r.status_code, r.json()["mode"]) == (200, mode)
