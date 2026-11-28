"""AI providers API: owner only, write-only keys, address and confirmation rules."""

import functools
import json
import uuid
from collections.abc import AsyncIterator, Iterator
from decimal import Decimal
from typing import Any

import httpx
import pytest
import pytest_asyncio
from cryptography.fernet import Fernet
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app import auth
from app.ai.jobs import QV_PROMPT_VERSION
from app.ai.openai_backend import OpenAICompatibleBackend
from app.config import get_settings
from app.main import create_app
from app.platform import ai_providers_api, secrets
from app.platform.models import AiProvider
from app.platform.secrets import decrypt, encrypt
from tests.ai.stub_provider import StubProvider, chat, status
from tests.jwt_helpers import AUDIENCE, ISSUER, JWKS, make_token

pytestmark = pytest.mark.usefixtures("app_engine_reset", "oidc_and_secrets", "cleanup")

ACTOR = "providers-owner@platform.test"
PREFIX = "t2-"
P = {"p": f"{PREFIX}%"}
CLAUDE_KEY = "sk-ant-api03-test-key-not-real-padding-WXYZ"
OTHER_KEY = "sk-ant-other-test-key-not-real-padx-1234"
LOCAL_KEY = "local-test-key-abcdef-LAST"
URL = "http://localhost:11434/v1"
TEST_URL = "/platform/ai/providers/test"


@pytest.fixture
def oidc_and_secrets(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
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
async def cleanup(owner_engine: AsyncEngine) -> AsyncIterator[None]:
    """Remove only what this file made: providers named ``t2-...``, their pins and results,
    and this file's platform events."""
    yield
    async with owner_engine.begin() as conn:
        ids = "(select id from ai_providers where name like :p)"
        await conn.execute(text(f"delete from ai_company_pins where provider_id in {ids}"), P)
        await conn.execute(text(f"delete from ai_eval_results where provider_id in {ids}"), P)
        await conn.execute(text("delete from ai_providers where name like :p"), P)
        await conn.execute(text("delete from platform_events where actor = :a"), {"a": ACTOR})


@pytest_asyncio.fixture
async def client() -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://t") as c:
        yield c


def owner() -> dict[str, str]:
    return {"Authorization": f"Bearer {make_token(uuid.uuid4(), ['platform_owner'], email=ACTOR)}"}


def _name() -> str:
    return f"{PREFIX}{uuid.uuid4().hex[:10]}"


def local_body(**over: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "name": _name(),
        "kind": "openai_compatible",
        "base_url": URL,
        "model": "llama-3",
        "api_key": LOCAL_KEY,
        "price_in_usd": "0.5",
        "price_out_usd": "1.5",
        "context_tokens": 32000,
        "confirmed": False,
        "enabled": False,
    }
    body.update(over)
    return body


def claude_body(**over: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "name": _name(),
        "kind": "claude",
        "model": "claude-sonnet-5-5",
        "api_key": CLAUDE_KEY,
        "price_in_usd": "3",
        "price_out_usd": "15",
        "context_tokens": 200000,
        "confirmed": True,
    }
    body.update(over)
    return body


async def _create(client: AsyncClient, body: dict[str, Any]) -> httpx.Response:
    return await client.post("/platform/ai/providers", json=body, headers=owner())


async def _make(client: AsyncClient, **over: Any) -> dict[str, Any]:
    r = await _create(client, local_body(**over))
    assert r.status_code == 201, r.text
    made: dict[str, Any] = r.json()
    return made


async def _put(client: AsyncClient, pid: str, **body: Any) -> httpx.Response:
    return await client.put(f"/platform/ai/providers/{pid}", json=body, headers=owner())


async def _list(client: AsyncClient) -> list[dict[str, Any]]:
    r = await client.get("/platform/ai/providers", headers=owner())
    assert r.status_code == 200
    listed: list[dict[str, Any]] = r.json()
    return listed


async def _add_result(
    owner_engine: AsyncEngine, pid: str, *, model: str, job: str, version: str
) -> None:
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "insert into ai_eval_results (provider_id, model, job, prompt_version, score, "
                "passed, base_url) values (:p, :m, :j, :v, 0.9, true, "
                "(select base_url from ai_providers where id = :p))"
            ),
            {"p": pid, "m": model, "j": job, "v": version},
        )


async def _pin(owner_engine: AsyncEngine, pid: str) -> uuid.UUID:
    tenant = uuid.uuid4()
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("insert into ai_company_pins (tenant_id, provider_id) values (:t, :p)"),
            {"t": tenant, "p": pid},
        )
    return tenant


# --- access ------------------------------------------------------------------------------


async def test_every_route_needs_platform_owner(client: AsyncClient) -> None:
    pid = uuid.uuid4()
    routes = (
        ("GET", "/providers"),
        ("POST", "/providers"),
        ("PUT", f"/providers/{pid}"),
        ("DELETE", f"/providers/{pid}"),
        ("POST", "/providers/test"),
    )
    tenant = uuid.uuid4()
    for roles in (["admin"], ["admin", "contracts_manager"], ["viewer"]):
        headers = {"Authorization": f"Bearer {make_token(tenant, roles, email=ACTOR)}"}
        for method, path in routes:
            r = await client.request(method, f"/platform/ai{path}", headers=headers, json={})
            assert r.status_code == 403, (roles, method, path)
            assert r.json()["code"] == "forbidden"
    for method, path in routes:
        r = await client.request(method, f"/platform/ai{path}", json={})
        assert r.status_code == 401, (method, path)


# --- create, list, edit, delete ----------------------------------------------------------


async def test_create_list_edit_delete(client: AsyncClient) -> None:
    made = await _make(client)
    assert made["key_set"] is True
    assert made["key_masked"] == "…LAST"
    assert made["base_url"] == URL
    assert made["enabled"] is False
    assert (made["confirmed_by"], made["confirmed_at"]) == (None, None)
    assert made["in_use"] is False
    assert made["results"] == []
    assert made["price_in_usd"] == "0.500000" and made["context_tokens"] == 32000
    assert made["id"] in [p["id"] for p in await _list(client)]

    r = await _put(client, made["id"], model="llama-4", price_out_usd="2.25", confirmed=True)
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["model"], body["price_out_usd"]) == ("llama-4", "2.250000")
    assert body["confirmed_by"] == ACTOR and body["confirmed_at"] is not None

    r = await client.delete(f"/platform/ai/providers/{made['id']}", headers=owner())
    assert r.status_code == 204
    assert made["id"] not in [p["id"] for p in await _list(client)]
    assert (await _put(client, made["id"], model="x")).status_code == 404
    r = await client.delete(f"/platform/ai/providers/{made['id']}", headers=owner())
    assert r.status_code == 404


async def test_key_is_write_only_and_stored_encrypted(
    client: AsyncClient, owner_engine: AsyncEngine
) -> None:
    r = await _create(client, claude_body())
    assert r.status_code == 201, r.text
    assert r.json()["key_masked"] == "sk-ant-…WXYZ"
    pid = r.json()["id"]

    async def stored() -> Any:
        async with owner_engine.connect() as conn:
            return (
                await conn.execute(
                    text("select api_key_encrypted, api_key_last4 from ai_providers where id = :i"),
                    {"i": pid},
                )
            ).one()

    row = await stored()
    assert CLAUDE_KEY.encode() not in bytes(row.api_key_encrypted)
    assert decrypt(bytes(row.api_key_encrypted)) == CLAUDE_KEY

    changed = await _put(client, pid, api_key=OTHER_KEY)
    assert changed.json()["key_masked"] == "sk-ant-…1234"
    texts = [
        r.text,
        changed.text,
        (await client.get("/platform/ai/providers", headers=owner())).text,
        (await _put(client, pid, model="claude-haiku-5-5")).text,
    ]
    for t in texts:
        assert CLAUDE_KEY not in t and OTHER_KEY not in t
        assert "api_key" not in t.replace("api_key_", "")

    kept = (await stored()).api_key_encrypted
    assert decrypt(bytes(kept)) == OTHER_KEY
    for keep in ("", None):  # "" and null keep the key
        r = await _put(client, pid, api_key=keep)
        assert r.json()["key_set"] is True
        assert (await stored()).api_key_encrypted == kept
    r = await _put(client, pid, api_key="-")  # "-" clears it
    assert (r.json()["key_set"], r.json()["key_masked"]) == (False, None)
    row = await stored()
    assert (row.api_key_encrypted, row.api_key_last4) == (None, None)


async def test_short_key_never_shows_its_characters(client: AsyncClient) -> None:
    made = await _make(client, api_key="ollama")
    assert made["key_set"] is True
    assert "ollama" not in str(made) and made["key_masked"] == "…"


async def test_key_less_provider_is_allowed(client: AsyncClient) -> None:
    made = await _make(client, api_key=None)
    assert (made["key_set"], made["key_masked"]) == (False, None)


async def test_invalid_keys_and_validation_never_echo_input(client: AsyncClient) -> None:
    bad_claude = "x" * 48
    r = await _create(client, claude_body(api_key=bad_claude))
    assert (r.status_code, r.json()["code"]) == (422, "invalid_api_key")
    assert bad_claude not in r.text

    for bad in ("has space inside", "tab\tinside", "é" * 10, "x" * 513):
        r = await _create(client, local_body(api_key=bad))
        assert (r.status_code, r.json()["code"]) == (422, "invalid_api_key"), bad
        assert bad not in r.text
    r = await _create(client, local_body(api_key="x" * 512))
    assert r.status_code == 201

    r = await _create(client, local_body(price_in_usd="-1"))
    assert r.status_code == 422 and LOCAL_KEY not in r.text
    assert r.json()["code"] == "invalid_request"


@pytest.mark.parametrize(
    "over",
    [
        {"price_in_usd": "-0.1"},
        {"price_out_usd": "0.1234567"},  # 7 decimal places
        {"context_tokens": 999},
        {"kind": "grok"},
        {"name": ""},
        {"model": ""},
        {"model": "   "},  # whitespace only
        {"model": "\t\n"},
    ],
)
async def test_field_rules_422(client: AsyncClient, over: dict[str, Any]) -> None:
    r = await _create(client, local_body(**over))
    assert (r.status_code, r.json()["code"]) == (422, "invalid_request"), r.text


async def test_prices_and_context_boundaries(client: AsyncClient) -> None:
    made = await _make(client, price_in_usd="0", price_out_usd="0.000001", context_tokens=1000)
    # prices are decimal strings, never floats
    assert (made["price_in_usd"], made["price_out_usd"], made["context_tokens"]) == (
        "0.000000",
        "0.000001",
        1000,
    )
    made = await _make(client, price_in_usd="123456.123456", price_out_usd="0.1")
    assert (made["price_in_usd"], made["price_out_usd"]) == ("123456.123456", "0.100000")


# --- address -----------------------------------------------------------------------------


async def test_address_rules_on_create_and_edit(client: AsyncClient) -> None:
    for url in ("http://api.x.ai/v1", "ftp://x", "https://", "https://u:p@x.example/v1"):
        r = await _create(client, local_body(base_url=url))
        assert (r.status_code, r.json()["code"]) == (422, "invalid_provider_address"), url
        assert "u:p" not in r.text
    r = await _create(client, local_body(base_url=None))
    assert (r.status_code, r.json()["code"]) == (422, "invalid_provider_address")
    r = await _create(client, claude_body(base_url="https://api.anthropic.com"))
    assert r.status_code == 422 and CLAUDE_KEY not in r.text

    made = await _make(client, base_url="https://api.x.ai/v1/")
    assert made["base_url"] == "https://api.x.ai/v1"  # trailing slash stripped
    r = await _put(client, made["id"], base_url="http://8.8.8.8/v1")
    assert (r.status_code, r.json()["code"]) == (422, "invalid_provider_address")
    r = await _put(
        client,
        made["id"],
        base_url="http://192.168.1.5:8000/v1/",
        api_key=LOCAL_KEY,
        confirmed=True,
    )
    assert (r.status_code, r.json()["base_url"]) == (200, "http://192.168.1.5:8000/v1")

    claude = (await _create(client, claude_body())).json()
    assert claude["base_url"] is None
    r = await _put(client, claude["id"], base_url="https://x.example/v1")
    assert r.status_code == 422


# --- names, kind -------------------------------------------------------------------------


async def test_duplicate_name_is_409(client: AsyncClient) -> None:
    first = await _make(client)
    r = await _create(client, local_body(name=first["name"]))
    assert (r.status_code, r.json()["code"]) == (409, "provider_name_taken")
    other = await _make(client)
    r = await _put(client, other["id"], name=first["name"])
    assert (r.status_code, r.json()["code"]) == (409, "provider_name_taken")
    r = await _put(client, other["id"], name=other["name"])  # its own name is fine
    assert r.status_code == 200


async def test_kind_cannot_change(client: AsyncClient) -> None:
    made = await _make(client)
    r = await _put(client, made["id"], kind="claude")
    assert r.status_code == 422
    assert (await _put(client, made["id"], kind="openai_compatible")).status_code == 200


# --- confirmation and enabling -----------------------------------------------------------


async def test_enabled_needs_confirmation(client: AsyncClient) -> None:
    r = await _create(client, local_body(enabled=True, confirmed=False))
    assert (r.status_code, r.json()["code"]) == (422, "confirmation_required")

    made = await _make(client)
    r = await _put(client, made["id"], enabled=True)
    assert (r.status_code, r.json()["code"]) == (422, "confirmation_required")

    r = await _put(client, made["id"], enabled=True, confirmed=True)  # same request
    assert r.status_code == 200
    assert (r.json()["enabled"], r.json()["confirmed_by"]) == (True, ACTOR)

    r = await _put(client, made["id"], confirmed=False)  # cannot un-tick while enabled
    assert (r.status_code, r.json()["code"]) == (422, "confirmation_required")

    created = await _make(client, enabled=True, confirmed=True)
    assert (created["enabled"], created["confirmed_by"]) == (True, ACTOR)


async def test_confirmation_keeps_first_time_and_untick_when_off(client: AsyncClient) -> None:
    made = await _make(client, confirmed=True)
    first = made["confirmed_at"]
    again = (await _put(client, made["id"], confirmed=True)).json()
    assert again["confirmed_at"] == first
    off = (await _put(client, made["id"], confirmed=False)).json()
    assert (off["confirmed_by"], off["confirmed_at"]) == (None, None)


# --- model change and results ------------------------------------------------------------


async def test_model_change_keeps_results_but_they_stop_being_current(
    client: AsyncClient, owner_engine: AsyncEngine
) -> None:
    """Evaluation results are append only: a model change leaves them, and they show as not
    current until the model is changed back."""
    made = await _make(client, model="m1")
    pid = made["id"]
    v = QV_PROMPT_VERSION
    await _add_result(owner_engine, pid, model="m1", job="questions", version=v)
    await _add_result(owner_engine, pid, model="m1", job="reading", version="0-old")
    await _add_result(owner_engine, pid, model="m0", job="links", version=v)
    await _add_result(owner_engine, pid, model="m1", job="questions", version=v)

    view = next(p for p in await _list(client) if p["id"] == pid)
    by_job = {r["job"]: r for r in view["results"]}
    assert len(view["results"]) == 3  # the latest per job
    assert by_job["questions"]["current"] is True
    assert by_job["reading"]["current"] is False  # an older prompt version
    assert by_job["links"]["current"] is False  # another model
    assert set(by_job["questions"]) == {
        "job",
        "passed",
        "score",
        "ran_at",
        "prompt_version",
        "current",
    }

    r = await _put(client, pid, model="m2")
    assert r.status_code == 200
    assert len(r.json()["results"]) == 3
    assert all(res["current"] is False for res in r.json()["results"])
    async with owner_engine.connect() as conn:
        left = await conn.scalar(
            text("select count(*) from ai_eval_results where provider_id = :p"), {"p": pid}
        )
    assert left == 4  # nothing deleted

    r = await _put(client, pid, model="m1")  # back to the model the results were run on
    questions = next(res for res in r.json()["results"] if res["job"] == "questions")
    assert questions["current"] is True


async def test_delete_provider_with_results_cascades_without_a_delete_grant(
    client: AsyncClient, owner_engine: AsyncEngine
) -> None:
    made = await _make(client)
    await _add_result(
        owner_engine, made["id"], model="llama-3", job="questions", version=QV_PROMPT_VERSION
    )
    r = await client.delete(f"/platform/ai/providers/{made['id']}", headers=owner())
    assert r.status_code == 204, r.text
    async with owner_engine.connect() as conn:
        left = await conn.scalar(
            text("select count(*) from ai_eval_results where provider_id = :p"),
            {"p": made["id"]},
        )
    assert left == 0


# --- in use ------------------------------------------------------------------------------


async def test_in_use_blocks_delete_and_switch_off(
    client: AsyncClient, owner_engine: AsyncEngine
) -> None:
    made = await _make(client, confirmed=True, enabled=True)
    pid = made["id"]
    tenant = await _pin(owner_engine, pid)

    assert next(p for p in await _list(client) if p["id"] == pid)["in_use"] is True
    url = f"/platform/ai/providers/{pid}"

    r = await client.delete(url, headers=owner())
    assert (r.status_code, r.json()["code"]) == (409, "provider_in_use")
    r = await _put(client, pid, enabled=False)
    assert (r.status_code, r.json()["code"]) == (409, "provider_in_use")
    assert (await _put(client, pid, enabled=False, force=False)).status_code == 409
    assert (await _put(client, pid, model="llama-5")).status_code == 200  # other edits are fine

    r = await _put(client, pid, enabled=False, force=True)
    assert r.status_code == 200 and r.json()["enabled"] is False
    assert (await client.delete(url, headers=owner())).status_code == 409

    async with owner_engine.begin() as conn:
        await conn.execute(text("delete from ai_company_pins where tenant_id = :t"), {"t": tenant})
    assert (await client.delete(url, headers=owner())).status_code == 204


async def test_routing_makes_a_provider_in_use(owner_engine: AsyncEngine) -> None:
    """Routing rows are shared, and the job column only allows the four real jobs, so no row of
    our own can be added. This one transaction updates a shared row, asks the helper, and is
    rolled back without a commit: no other connection can ever see the change."""
    async with AsyncSession(owner_engine) as session:
        provider = AiProvider(
            name=_name(),
            kind="openai_compatible",
            base_url=URL,
            model="m",
            price_in_usd=Decimal(1),
            price_out_usd=Decimal(1),
            context_tokens=1000,
        )
        session.add(provider)
        await session.flush()
        assert provider.id not in await ai_providers_api.ids_in_use(session)
        await session.execute(
            text("update ai_routing set fallback_id = :p where job = 'links'"), {"p": provider.id}
        )
        assert provider.id in await ai_providers_api.ids_in_use(session)
        await session.rollback()


# --- events ------------------------------------------------------------------------------


async def test_platform_event_has_field_names_only(
    client: AsyncClient, owner_engine: AsyncEngine
) -> None:
    body = local_body()
    made = (await _create(client, body)).json()
    await _put(client, made["id"], model="llama-secret-model", api_key=OTHER_KEY, confirmed=True)
    await client.delete(f"/platform/ai/providers/{made['id']}", headers=owner())

    async with owner_engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "select action, data, subject || data::text as everything "
                    "from platform_events where actor = :a order by id"
                ),
                {"a": ACTOR},
            )
        ).all()
    assert [r.action for r in rows] == [
        "ai_provider.created",
        "ai_provider.changed",
        "ai_provider.deleted",
    ]
    assert rows[1].data == {"fields": ["api_key", "confirmed", "model"]}
    values = (LOCAL_KEY, OTHER_KEY, "LAST", "1234", body["name"], "llama-secret-model", "llama-3")
    for row in rows:
        for value in (*values, URL, "localhost"):
            assert value not in row.everything, (row.action, value)


# --- test route --------------------------------------------------------------------------


class _FakeClaude:
    made: list["_FakeClaude"] = []
    answer: str | None = None

    def __init__(self, api_key: str, model: str) -> None:
        self.api_key, self.model, self.closed = api_key, model, False
        _FakeClaude.made.append(self)

    async def ping(self) -> str | None:
        return _FakeClaude.answer

    async def aclose(self) -> None:
        self.closed = True


async def test_test_route_claude_stored_and_draft(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch, owner_engine: AsyncEngine
) -> None:
    monkeypatch.setattr(ai_providers_api, "ClaudeBackend", _FakeClaude)
    _FakeClaude.made, _FakeClaude.answer = [], "authentication_error"
    made = (await _create(client, claude_body())).json()

    r = await client.post(TEST_URL, json={"id": made["id"]}, headers=owner())
    assert r.json() == {"ok": False, "code": "authentication_error"}
    assert CLAUDE_KEY not in r.text
    used = _FakeClaude.made[-1]
    assert (used.api_key, used.model, used.closed) == (CLAUDE_KEY, "claude-sonnet-5-5", True)

    # a draft: a typed key is used for the one call and nothing is stored
    _FakeClaude.answer = None
    draft = {"kind": "claude", "model": "claude-haiku-5-5", "api_key": OTHER_KEY}
    r = await client.post(TEST_URL, json=draft, headers=owner())
    assert r.json() == {"ok": True, "code": None}
    assert OTHER_KEY not in r.text
    last = _FakeClaude.made[-1]
    assert (last.api_key, last.model) == (OTHER_KEY, "claude-haiku-5-5")
    async with owner_engine.connect() as conn:
        n = await conn.scalar(text("select count(*) from ai_providers where name like :p"), P)
    assert n == 1

    # no key anywhere: no call
    _FakeClaude.made = []
    r = await client.post(TEST_URL, json={"kind": "claude", "model": "m"}, headers=owner())
    assert r.json() == {"ok": False, "code": "no_ai_key"}
    assert _FakeClaude.made == []

    # a bad typed key is refused before any call, and never echoed
    bad = {"kind": "claude", "model": "m", "api_key": "x" * 48}
    r = await client.post(TEST_URL, json=bad, headers=owner())
    assert (r.status_code, r.json()["code"]) == (422, "invalid_api_key")
    assert "x" * 48 not in r.text and _FakeClaude.made == []


async def test_test_route_unknown_id_and_mixed_body(client: AsyncClient) -> None:
    r = await client.post(TEST_URL, json={"id": str(uuid.uuid4())}, headers=owner())
    assert r.status_code == 404
    made = await _make(client)
    # a stored key is never sent to an address typed in the same request
    mixed = {"id": made["id"], "base_url": "https://evil.example/v1"}
    assert (await client.post(TEST_URL, json=mixed, headers=owner())).status_code == 422
    # neither an id nor a draft: the route is reached, not captured by /providers/{id}
    r = await client.post(TEST_URL, json={}, headers=owner())
    assert (r.status_code, r.json()["code"]) == (422, "invalid_request")


@pytest.fixture
def provider_stub(monkeypatch: pytest.MonkeyPatch) -> StubProvider:
    """The route's OpenAI-compatible backend, wired to a stub provider (no network)."""
    stub = StubProvider(chat("p"))
    monkeypatch.setattr(
        ai_providers_api,
        "OpenAICompatibleBackend",
        functools.partial(OpenAICompatibleBackend, transport=stub.transport()),
    )
    return stub


async def test_test_route_openai_compatible_stored_and_draft(
    client: AsyncClient, provider_stub: StubProvider
) -> None:
    made = await _make(client)
    r = await client.post(TEST_URL, json={"id": made["id"]}, headers=owner())
    assert (r.status_code, r.json()) == (200, {"ok": True, "code": None})
    (request,) = provider_stub.requests
    assert str(request.url) == f"{URL}/chat/completions"
    assert request.headers["authorization"] == f"Bearer {LOCAL_KEY}"
    assert json.loads(request.content)["model"] == "llama-3"

    # a draft with a typed key, and one with none (a local model)
    provider_stub.replies = [status(401, f'{{"error": "bad key {OTHER_KEY}"}}')]
    draft = {"kind": "openai_compatible", "base_url": URL + "/", "model": "m", "api_key": OTHER_KEY}
    r = await client.post(TEST_URL, json=draft, headers=owner())
    assert r.json() == {"ok": False, "code": "authentication_error"}
    assert OTHER_KEY not in r.text and LOCAL_KEY not in r.text
    last = provider_stub.requests[-1]
    assert str(last.url) == f"{URL}/chat/completions"
    assert last.headers["authorization"] == f"Bearer {OTHER_KEY}"
    provider_stub.replies = [chat("p")]
    keyless = {"kind": "openai_compatible", "base_url": URL, "model": "m"}
    r = await client.post(TEST_URL, json=keyless, headers=owner())
    assert r.json() == {"ok": True, "code": None}
    assert "authorization" not in provider_stub.requests[-1].headers


@pytest.mark.parametrize(
    ("reply", "code"),
    [
        (status(500, "internal"), "api_error"),
        (status(302, headers={"location": "https://elsewhere.test/"}), "unexpected_response"),
        (httpx.ConnectError("no route"), "connection_error"),
    ],
)
async def test_test_route_openai_compatible_failures_give_only_a_type(
    client: AsyncClient, provider_stub: StubProvider, reply: Any, code: str
) -> None:
    provider_stub.replies = [reply]
    made = await _make(client)
    r = await client.post(TEST_URL, json={"id": made["id"]}, headers=owner())
    assert r.json() == {"ok": False, "code": code}
    assert len(provider_stub.requests) == 1  # a redirect is never followed


async def test_test_route_refuses_a_bad_address_without_a_request(
    client: AsyncClient, provider_stub: StubProvider, owner_engine: AsyncEngine
) -> None:
    refused = {"kind": "openai_compatible", "base_url": "http://8.8.8.8/v1", "model": "m"}
    r = await client.post(TEST_URL, json=refused, headers=owner())
    assert (r.status_code, r.json()["code"]) == (422, "invalid_provider_address")
    # a stored address edited in the database is checked again at call time
    made = await _make(client)
    for bad in ("http://8.8.8.8/v1", "http://169.254.169.254/v1", None):
        async with owner_engine.begin() as conn:
            await conn.execute(
                text("update ai_providers set base_url = :u where id = :i"),
                {"u": bad, "i": made["id"]},
            )
        r = await client.post(TEST_URL, json={"id": made["id"]}, headers=owner())
        assert (r.status_code, r.json()) == (200, {"ok": False, "code": "invalid_provider_address"})
    assert provider_stub.requests == []
    # and an id with any other field is still refused before anything is read
    mixed = {"id": made["id"], "api_key": OTHER_KEY}
    assert (await client.post(TEST_URL, json=mixed, headers=owner())).status_code == 422


# --- secrets-key faults ------------------------------------------------------------------


async def test_missing_secrets_key_is_clear_500_code(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch, owner_engine: AsyncEngine
) -> None:
    made = await _make(client)  # stored with the fixture's key
    real = get_settings()
    for bad in (None, "", "   ", "not-a-fernet-key", "a" * 44, "a" * 42 + "=="):
        key = None if bad is None else SecretStr(bad)
        unset = real.model_copy(update={"secrets_key": key})
        monkeypatch.setattr(secrets, "get_settings", lambda s=unset: s)
        attempts = (
            await _create(client, local_body(api_key=OTHER_KEY)),
            await _put(client, made["id"], api_key=OTHER_KEY),
            await client.post(TEST_URL, json={"id": made["id"]}, headers=owner()),
        )
        for r in attempts:
            assert r.status_code == 500, bad
            assert r.json()["code"] == "secrets_key_missing", bad
            assert OTHER_KEY not in r.text and LOCAL_KEY not in r.text
        assert len(await _list(client)) >= 1  # reading never needs the secrets key
    async with owner_engine.connect() as conn:
        n = await conn.scalar(text("select count(*) from ai_providers where name like :p"), P)
    assert n == 1  # the failed create left nothing behind


async def test_stored_key_from_another_secrets_key_is_unreadable(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    made = (await _create(client, claude_body())).json()
    monkeypatch.setenv("BINA_SECRETS_KEY", Fernet.generate_key().decode())
    get_settings.cache_clear()
    r = await client.post(TEST_URL, json={"id": made["id"]}, headers=owner())
    assert (r.status_code, r.json()["code"]) == (500, "secret_unreadable")


async def test_non_ascii_stored_key_fails_cleanly(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch, owner_engine: AsyncEngine
) -> None:
    """A key stored before the format check (or edited in the database) never reaches the
    HTTP client, where a non-ASCII header would raise: the test call answers a code, not 500."""
    monkeypatch.setattr(ai_providers_api, "ClaudeBackend", _FakeClaude)
    _FakeClaude.made = []
    made = (await _create(client, claude_body())).json()
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update ai_providers set api_key_encrypted = :k where id = :i"),
            {"k": encrypt("sk-ant-" + "\u00e9" * 40 + "\u00e9\u00e9\u00e91"), "i": made["id"]},
        )
    r = await client.post(TEST_URL, json={"id": made["id"]}, headers=owner())
    assert (r.status_code, r.json()) == (200, {"ok": False, "code": "invalid_api_key"})
    assert _FakeClaude.made == []


# --- an error answer changes nothing -----------------------------------------------------


async def _snapshot(owner_engine: AsyncEngine, pid: str) -> tuple[Any, int]:
    async with owner_engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "select name, base_url, model, api_key_encrypted, api_key_last4, enabled, "
                    "confirmed_at, price_in_usd, updated_at, updated_by "
                    "from ai_providers where id = :i"
                ),
                {"i": pid},
            )
        ).one()
        events = await conn.scalar(
            text("select count(*) from platform_events where actor = :a"), {"a": ACTOR}
        )
    return tuple(row), int(events or 0)


async def test_refused_edit_applies_nothing(client: AsyncClient, owner_engine: AsyncEngine) -> None:
    # in use: a new key with enabled=false is refused as a whole
    inuse = await _make(client, confirmed=True, enabled=True)
    await _pin(owner_engine, inuse["id"])
    before = await _snapshot(owner_engine, inuse["id"])
    r = await _put(client, inuse["id"], api_key=OTHER_KEY, model="zzz", enabled=False)
    assert (r.status_code, r.json()["code"]) == (409, "provider_in_use")
    assert await _snapshot(owner_engine, inuse["id"]) == before
    r = await _put(client, inuse["id"], api_key="-", price_in_usd="9", enabled=False)
    assert r.status_code == 409
    assert await _snapshot(owner_engine, inuse["id"]) == before

    # unconfirmed: a rename and a new model with enabled=true are refused as a whole
    plain = await _make(client)
    before = await _snapshot(owner_engine, plain["id"])
    r = await _put(client, plain["id"], name=_name(), model="zzz", enabled=True)
    assert (r.status_code, r.json()["code"]) == (422, "confirmation_required")
    assert await _snapshot(owner_engine, plain["id"]) == before

    # a new address for the stored key: refused as a whole
    r = await _put(client, plain["id"], name=_name(), base_url="http://192.168.1.9/v1")
    assert (r.status_code, r.json()["code"]) == (422, "key_required_for_new_address")
    assert await _snapshot(owner_engine, plain["id"]) == before

    # a name conflict: nothing else in the request is applied
    other = await _make(client)
    before = await _snapshot(owner_engine, plain["id"])
    r = await _put(client, plain["id"], name=other["name"], model="zzz", api_key=OTHER_KEY)
    assert (r.status_code, r.json()["code"]) == (409, "provider_name_taken")
    assert await _snapshot(owner_engine, plain["id"]) == before

    # a bad address after a good name
    r = await _put(client, plain["id"], name=_name(), base_url="http://8.8.8.8/v1")
    assert r.status_code == 422
    assert await _snapshot(owner_engine, plain["id"]) == before


async def test_key_is_trimmed_on_create_as_on_change(client: AsyncClient) -> None:
    made = await _make(client, api_key=f"  {LOCAL_KEY}  ")
    assert made["key_masked"] == "…LAST"
    r = await _put(client, made["id"], api_key=f"  {LOCAL_KEY}  ")
    assert r.status_code == 200


async def test_only_the_name_constraint_counts_as_a_name_conflict(
    client: AsyncClient, owner_engine: AsyncEngine
) -> None:
    from sqlalchemy.exc import IntegrityError

    first = await _make(client)
    caught: dict[str, IntegrityError] = {}
    async with owner_engine.connect() as conn:
        for label, sql, params in (
            (
                "name",
                "insert into ai_providers (name, kind, model, price_in_usd, price_out_usd, "
                "context_tokens) values (:n, 'claude', 'm', 1, 1, 1000)",
                {"n": first["name"]},
            ),
            (
                "fk",
                "insert into ai_company_pins (tenant_id, provider_id) values (:t, :p)",
                {"t": uuid.uuid4(), "p": uuid.uuid4()},
            ),
        ):
            try:
                await conn.execute(text(sql), params)
            except IntegrityError as exc:
                caught[label] = exc
            await conn.rollback()
    assert ai_providers_api.is_name_conflict(caught["name"]) is True
    assert ai_providers_api.is_name_conflict(caught["fk"]) is False


# --- a new address needs a new key (or none) and a new confirmation ----------------------


async def _stored_key(owner_engine: AsyncEngine, pid: str) -> Any:
    async with owner_engine.connect() as conn:
        return (
            await conn.execute(
                text("select base_url, api_key_encrypted from ai_providers where id = :i"),
                {"i": pid},
            )
        ).one()


async def test_a_new_address_without_a_new_key_is_refused(
    client: AsyncClient, owner_engine: AsyncEngine
) -> None:
    made = await _make(client, confirmed=True)
    before = await _snapshot(owner_engine, made["id"])
    new = "http://192.168.1.20/v1"
    for body in (
        {"base_url": new},
        {"base_url": new, "confirmed": True},  # a confirmation alone does not do
        {"base_url": new, "api_key": OTHER_KEY},  # a key without a fresh confirmation
        {"base_url": new, "api_key": "-"},
        {"base_url": new, "api_key": "", "confirmed": True},  # "" keeps the key: refused
    ):
        r = await _put(client, made["id"], **body)
        assert (r.status_code, r.json()["code"]) == (422, "key_required_for_new_address"), body
        assert LOCAL_KEY not in r.text and OTHER_KEY not in r.text
        assert await _snapshot(owner_engine, made["id"]) == before

    # the same address again (with or without the slash) is not a change
    r = await _put(client, made["id"], base_url=URL + "/")
    assert r.status_code == 200, r.text


async def test_a_new_address_with_a_new_key_and_confirmation_is_saved(
    client: AsyncClient, owner_engine: AsyncEngine
) -> None:
    made = await _make(client)
    new = "http://192.168.1.21/v1"
    r = await _put(client, made["id"], base_url=new, api_key=OTHER_KEY, confirmed=True)
    assert r.status_code == 200, r.text
    assert (r.json()["base_url"], r.json()["key_masked"]) == (new, "…1234")
    assert r.json()["confirmed_by"] == ACTOR
    row = await _stored_key(owner_engine, made["id"])
    assert decrypt(bytes(row.api_key_encrypted)) == OTHER_KEY


async def test_a_new_address_with_the_key_removed_and_confirmation_is_saved(
    client: AsyncClient, owner_engine: AsyncEngine
) -> None:
    made = await _make(client, confirmed=True)
    new = "http://192.168.1.22/v1"
    r = await _put(client, made["id"], base_url=new, api_key="-", confirmed=True)
    assert r.status_code == 200, r.text
    assert (r.json()["base_url"], r.json()["key_set"]) == (new, False)
    row = await _stored_key(owner_engine, made["id"])
    assert (row.base_url, row.api_key_encrypted) == (new, None)


async def test_a_new_address_on_a_provider_without_a_key_needs_nothing_more(
    client: AsyncClient,
) -> None:
    made = await _make(client, api_key=None)
    r = await _put(client, made["id"], base_url="http://192.168.1.23/v1")
    assert (r.status_code, r.json()["base_url"]) == (200, "http://192.168.1.23/v1")


async def _gate(pid: str) -> bool:
    """What the router's accuracy gate says for this provider on questions."""
    from app.ai.router import has_current_pass
    from app.db import get_engine

    async with AsyncSession(get_engine()) as session, session.begin():
        row = await session.get(AiProvider, uuid.UUID(pid))
        assert row is not None
        return await has_current_pass(session, row, "questions")


async def test_a_pass_for_one_address_is_not_current_on_another(
    client: AsyncClient, owner_engine: AsyncEngine
) -> None:
    """The console's accuracy view and the router's gate say the same."""
    made = await _make(client, model="m1", confirmed=True)
    pid = made["id"]
    await _add_result(owner_engine, pid, model="m1", job="questions", version=QV_PROMPT_VERSION)

    view = next(p for p in await _list(client) if p["id"] == pid)
    assert [r["current"] for r in view["results"]] == [True]
    assert await _gate(pid) is True

    r = await _put(
        client, pid, base_url="http://192.168.1.24/v1", api_key=OTHER_KEY, confirmed=True
    )
    assert r.status_code == 200, r.text
    assert [res["current"] for res in r.json()["results"]] == [False]
    assert await _gate(pid) is False

    # a result with no address (recorded before migration 0033) never counts
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "insert into ai_eval_results (provider_id, model, job, prompt_version, score, "
                "passed) values (:p, 'm1', 'questions', :v, 0.99, true)"
            ),
            {"p": pid, "v": QV_PROMPT_VERSION},
        )
    view = next(p for p in await _list(client) if p["id"] == pid)
    assert [r["current"] for r in view["results"]] == [False]
    assert await _gate(pid) is False


async def test_a_pass_and_a_fail_at_the_same_time_count_as_not_passed(
    client: AsyncClient, owner_engine: AsyncEngine
) -> None:
    """The console uses the router's order: a tie counts as a fail."""
    made = await _make(client, model="m1")
    pid = made["id"]
    async with owner_engine.begin() as conn:
        for passed in (True, False, True):
            await conn.execute(
                text(
                    "insert into ai_eval_results (provider_id, model, job, prompt_version, "
                    "score, passed, ran_at, base_url) values (:p, 'm1', 'questions', :v, 0.9, "
                    ":ok, '2026-11-01T00:00:00Z', :u)"
                ),
                {"p": pid, "v": QV_PROMPT_VERSION, "ok": passed, "u": URL},
            )
    view = next(p for p in await _list(client) if p["id"] == pid)
    [result] = view["results"]
    assert (result["passed"], result["score"]) == (False, "0.9000")  # a decimal string
    assert await _gate(pid) is False


async def test_whitespace_model_names_are_refused_and_names_are_trimmed(
    client: AsyncClient,
) -> None:
    made = await _make(client, model="  llama-3  ")
    assert made["model"] == "llama-3"
    for bad in ("", "   ", "\t"):
        r = await _put(client, made["id"], model=bad)
        assert (r.status_code, r.json()["code"]) == (422, "invalid_request"), repr(bad)
    r = await _put(client, made["id"], model=" llama-4 ")
    assert r.json()["model"] == "llama-4"


# --- BINA_AI_BACKEND=claude: routing is not used, so no provider is switched on ------------


@pytest.fixture
def claude_mode(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("BINA_AI_BACKEND", "claude")
    monkeypatch.setenv("BINA_ANTHROPIC_API_KEY", "sk-ant-api03-mode-test-not-a-real-key-0000")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.mark.usefixtures("claude_mode")
async def test_claude_mode_refuses_switching_a_provider_on(
    client: AsyncClient, owner_engine: AsyncEngine
) -> None:
    r = await _create(client, local_body(confirmed=True, enabled=True))
    assert (r.status_code, r.json()["code"]) == (409, "routing_not_active")

    made = await _make(client, confirmed=True)  # off: still allowed
    before = await _snapshot(owner_engine, made["id"])
    r = await _put(client, made["id"], enabled=True, model="zzz")
    assert (r.status_code, r.json()["code"]) == (409, "routing_not_active")
    assert await _snapshot(owner_engine, made["id"]) == before
    r = await _put(client, made["id"], model="zzz", enabled=False)  # other edits are fine
    assert r.status_code == 200, r.text
