"""The console's tools check: owner only, confirmed, never a paid call in a test (a scripted
backend stands in for the provider), and it stores the result the router's gate reads."""

import asyncio
import json
import uuid
from collections.abc import AsyncGenerator, AsyncIterator, Iterator
from typing import Any

import pytest
import pytest_asyncio
from cryptography.fernet import Fernet
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app import auth
from app.ai import tools_check
from app.ai.jobs import JOBS, TOOLS_EVAL_VERSION
from app.ai.types import ConverseEvent, ConverseRequest, ToolCall, ToolCallEvent, TurnEnd
from app.config import get_settings
from app.main import create_app
from app.platform import ai_tools_check_api
from app.platform.secrets import encrypt
from evals.tools.run import ScriptedToolsBackend
from tests.jwt_helpers import AUDIENCE, ISSUER, JWKS, make_token

pytestmark = pytest.mark.usefixtures("app_engine_reset", "oidc_and_secrets", "cleanup")

ACTOR = "tools-check-owner@platform.test"
PREFIX = "t10-"
P = {"p": f"{PREFIX}%"}
KEY = "sk-t10-provider-key-NEVER-SHOWN-4321"
URL = "http://localhost:11434/v1"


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
    async with owner_engine.connect() as conn:
        before = {
            r.job: r
            for r in (
                await conn.execute(text("select job, primary_id, fallback_id from ai_routing"))
            ).all()
        }
    yield
    ids = "(select id from ai_providers where name like :p)"
    async with owner_engine.begin() as conn:
        for job in JOBS:
            if job in before:
                row = before[job]
                await conn.execute(
                    text("update ai_routing set primary_id = :a, fallback_id = :b where job = :j"),
                    {"a": row.primary_id, "b": row.fallback_id, "j": job},
                )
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


async def _provider(owner_engine: AsyncEngine, *, kind: str = "openai_compatible") -> uuid.UUID:
    async with owner_engine.begin() as conn:
        pid = (
            await conn.execute(
                text(
                    "insert into ai_providers (name, kind, base_url, model, api_key_encrypted, "
                    "api_key_last4, price_in_usd, price_out_usd, context_tokens, enabled) "
                    "values (:n, :k, :u, 'm1', :key, '4321', 1.25, 7.75, 100000, true) "
                    "returning id"
                ),
                {
                    "n": f"{PREFIX}{uuid.uuid4().hex[:10]}",
                    "k": kind,
                    "u": None if kind == "claude" else URL,
                    "key": encrypt(KEY),
                },
            )
        ).scalar_one()
    return pid  # type: ignore[no-any-return]


async def _results(owner_engine: AsyncEngine, pid: uuid.UUID) -> list[Any]:
    async with owner_engine.connect() as conn:
        rows = await conn.execute(
            text(
                "select job, passed, score, prompt_version, model, base_url, detail "
                "from ai_eval_results where provider_id = :p order by ran_at"
            ),
            {"p": pid},
        )
        return list(rows)


async def _events(owner_engine: AsyncEngine) -> list[Any]:
    async with owner_engine.connect() as conn:
        rows = await conn.execute(
            text("select action, subject, data from platform_events where actor = :a order by id"),
            {"a": ACTOR},
        )
        return list(rows)


class Built:
    """Stands in for ``build_backend``: records what it was built with, returns ``backend``."""

    def __init__(self, backend: Any) -> None:
        self.backend = backend
        self.calls: list[tuple[str, str | None]] = []
        self.closed = 0

    def __call__(self, provider: Any, api_key: str | None) -> Any:
        self.calls.append((provider.name, api_key))
        built = self

        class Wrapped:
            def __getattr__(self, name: str) -> Any:
                return getattr(built.backend, name)

            async def aclose(self) -> None:
                built.closed += 1

        return Wrapped()


def use(monkeypatch: pytest.MonkeyPatch, backend: Any) -> Built:
    built = Built(backend)
    monkeypatch.setattr(ai_tools_check_api, "build_backend", built)
    return built


def path(pid: uuid.UUID) -> str:
    return f"/platform/ai/providers/{pid}/tools-check"


class Tokens(ScriptedToolsBackend):
    """The perfect scripted provider, with tokens, so the run has a cost."""

    async def converse(self, req: ConverseRequest) -> AsyncGenerator[ConverseEvent, None]:
        async for event in super().converse(req):
            if isinstance(event, TurnEnd):
                event = TurnEnd(event.stop_reason, 1000, 100, "fake-tools")
            yield event


class WrongItem(Tokens):
    async def converse(self, req: ConverseRequest) -> AsyncGenerator[ConverseEvent, None]:
        async for event in super().converse(req):
            if isinstance(event, ToolCallEvent):
                event = ToolCallEvent(ToolCall(event.call.id, event.call.name, {"item": "Z-9"}))
            yield event


# --- access --------------------------------------------------------------------------------


async def test_tools_check_needs_platform_owner(
    client: AsyncClient, owner_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    pid = await _provider(owner_engine)
    built = use(monkeypatch, Tokens())
    for roles in (["admin"], ["admin", "contracts_manager"], ["viewer"]):
        headers = {"Authorization": f"Bearer {make_token(uuid.uuid4(), roles, email=ACTOR)}"}
        for method in ("GET", "POST"):
            r = await client.request(method, path(pid), headers=headers, json={"confirmed": True})
            assert r.status_code == 403, (roles, method)
            assert r.json()["code"] == "forbidden"
    for method in ("GET", "POST"):
        r = await client.request(method, path(pid), json={"confirmed": True})
        assert r.status_code == 401, method
    assert built.calls == []
    assert await _results(owner_engine, pid) == []
    assert await _events(owner_engine) == []


# --- the estimate --------------------------------------------------------------------------


async def test_estimate_shows_the_cases_and_the_cost(
    client: AsyncClient, owner_engine: AsyncEngine
) -> None:
    pid = await _provider(owner_engine)
    r = await client.get(path(pid), headers=owner())
    assert r.status_code == 200, r.text
    body = r.json()
    n = len(tools_check.CASES)
    assert body == {
        "needed": True,
        "cases": n,
        "input_tokens": n * tools_check.ESTIMATED_INPUT_TOKENS_PER_CASE,
        "output_tokens": n * tools_check.ESTIMATED_OUTPUT_TOKENS_PER_CASE,
        # (2400 * 1.25 + 600 * 7.75) / 1e6 = 0.00765, shown to the cent
        "usd_estimate": "0.01",
    }
    claude = await _provider(owner_engine, kind="claude")
    r = await client.get(path(claude), headers=owner())
    assert r.json()["needed"] is False
    r = await client.get(path(uuid.uuid4()), headers=owner())
    assert (r.status_code, r.json()["code"]) == (404, "provider_not_found")


# --- running it ----------------------------------------------------------------------------


async def test_refused_without_confirmation_and_for_claude_and_unknown_provider(
    client: AsyncClient, owner_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    pid = await _provider(owner_engine)
    claude = await _provider(owner_engine, kind="claude")
    built = use(monkeypatch, Tokens())
    for body in ({}, {"confirmed": False}):
        r = await client.post(path(pid), json=body, headers=owner())
        assert (r.status_code, r.json()["code"]) == (422, "tools_check_unconfirmed")
    r = await client.post(path(claude), json={"confirmed": True}, headers=owner())
    assert (r.status_code, r.json()["code"]) == (422, "tools_check_not_needed")
    r = await client.post(path(uuid.uuid4()), json={"confirmed": True}, headers=owner())
    assert (r.status_code, r.json()["code"]) == (404, "provider_not_found")
    r = await client.post(path(pid), json={"confirmed": True, "extra": 1}, headers=owner())
    assert r.status_code == 422
    # Nothing was sent to a provider and nothing was stored.
    assert built.calls == []
    assert await _results(owner_engine, pid) == []
    assert await _events(owner_engine) == []


async def test_a_passing_run_stores_the_result_the_gate_reads(
    client: AsyncClient, owner_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    pid = await _provider(owner_engine)
    built = use(monkeypatch, Tokens())
    r = await client.post(path(pid), json={"confirmed": True}, headers=owner())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["cases"] == body["passed_cases"] == len(tools_check.CASES)
    assert body["result"]["job"] == "tools"
    assert body["result"]["passed"] is True
    assert body["result"]["score"] == "1.0000"
    assert body["result"]["prompt_version"] == TOOLS_EVAL_VERSION
    assert body["result"]["current"] is True
    # 4 turns of 1000 in, 100 out at 1.25 / 7.75 per million
    assert body["usd_estimate"] == "0.008100"
    assert built.calls == [(built.calls[0][0], KEY)]  # the stored key, decrypted for this run
    assert built.closed == 1
    assert KEY not in r.text and URL not in r.text

    [row] = await _results(owner_engine, pid)
    assert (row.job, row.passed, row.prompt_version) == ("tools", True, TOOLS_EVAL_VERSION)
    assert (row.model, row.base_url) == ("m1", URL)
    assert float(row.score) == 1.0
    assert row.detail["calls"] == 4 and row.detail["input_tokens"] == 4000
    assert row.detail["usd_estimate"] == "0.008100"
    # Figures only: no text of the key or the address is stored.
    assert KEY not in json.dumps(row.detail) and URL not in json.dumps(row.detail)

    [event] = await _events(owner_engine)
    assert (event.action, event.subject) == ("ai_tools_check.run", "ai_provider")
    assert event.data["passed"] is True
    assert KEY not in json.dumps(event.data) and URL not in json.dumps(event.data)

    # No usage rows: a check is not counted in token use.
    async with owner_engine.connect() as conn:
        used = await conn.scalar(
            text("select count(*) from ai_usage where provider like :p"), {"p": f"{PREFIX}%"}
        )
    assert used == 0

    # The providers list shows it, current.
    r = await client.get("/platform/ai/providers", headers=owner())
    [view] = [p for p in r.json() if p["id"] == str(pid)]
    [shown] = view["results"]
    assert (shown["job"], shown["passed"], shown["current"]) == ("tools", True, True)


async def test_a_failing_run_is_stored_as_a_fail(
    client: AsyncClient, owner_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    pid = await _provider(owner_engine)
    use(monkeypatch, WrongItem())
    r = await client.post(path(pid), json={"confirmed": True}, headers=owner())
    assert r.status_code == 200, r.text
    assert r.json()["result"]["passed"] is False
    assert r.json()["passed_cases"] == 0
    [row] = await _results(owner_engine, pid)
    assert (row.job, row.passed) == ("tools", False)
    [event] = await _events(owner_engine)
    assert event.data["passed"] is False


async def test_a_provider_that_raises_fails_without_leaking_its_message(
    client: AsyncClient, owner_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Boom(Tokens):
        async def converse(self, req: ConverseRequest) -> AsyncGenerator[ConverseEvent, None]:
            raise RuntimeError(f"boom {KEY} {URL}")
            yield  # pragma: no cover

    pid = await _provider(owner_engine)
    use(monkeypatch, Boom())
    r = await client.post(path(pid), json={"confirmed": True}, headers=owner())
    assert r.status_code == 200, r.text
    assert r.json()["result"]["passed"] is False
    assert KEY not in r.text and URL not in r.text
    [row] = await _results(owner_engine, pid)
    assert row.passed is False and row.detail["errors"] == len(tools_check.CASES)
    assert KEY not in json.dumps(row.detail)


async def test_a_run_that_takes_too_long_stores_nothing(
    client: AsyncClient, owner_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Slow(Tokens):
        async def converse(self, req: ConverseRequest) -> AsyncGenerator[ConverseEvent, None]:
            await asyncio.sleep(5)
            yield TurnEnd("end_turn", 0, 0, "x")

    pid = await _provider(owner_engine)
    built = use(monkeypatch, Slow())
    monkeypatch.setattr(ai_tools_check_api, "RUN_TIMEOUT_SECONDS", 0.05)
    r = await client.post(path(pid), json={"confirmed": True}, headers=owner())
    assert (r.status_code, r.json()["code"]) == (504, "tools_check_timeout")
    assert built.closed == 1
    assert await _results(owner_engine, pid) == []
    assert await _events(owner_engine) == []
    # It is not left "running": a second run goes ahead.
    use(monkeypatch, Tokens())
    r = await client.post(path(pid), json={"confirmed": True}, headers=owner())
    assert r.status_code == 200, r.text


async def test_a_second_run_of_the_same_provider_is_refused_while_one_runs(
    client: AsyncClient, owner_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    started = asyncio.Event()
    release = asyncio.Event()

    class Gate(Tokens):
        async def converse(self, req: ConverseRequest) -> AsyncGenerator[ConverseEvent, None]:
            started.set()
            await release.wait()
            async for event in super().converse(req):
                yield event

    pid = await _provider(owner_engine)
    built = use(monkeypatch, Gate())
    first = asyncio.create_task(client.post(path(pid), json={"confirmed": True}, headers=owner()))
    await asyncio.wait_for(started.wait(), 5)
    second = await client.post(path(pid), json={"confirmed": True}, headers=owner())
    assert (second.status_code, second.json()["code"]) == (409, "tools_check_running")
    release.set()
    done = await first
    assert done.status_code == 200, done.text
    assert len(built.calls) == 1  # the refused one never reached a provider
    assert len(await _results(owner_engine, pid)) == 1


async def test_a_provider_changed_during_the_run_stores_nothing(
    client: AsyncClient, owner_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    pid = await _provider(owner_engine)

    class Changes(Tokens):
        async def converse(self, req: ConverseRequest) -> AsyncGenerator[ConverseEvent, None]:
            async with owner_engine.begin() as conn:
                await conn.execute(
                    text("update ai_providers set model = 'm2' where id = :i"), {"i": pid}
                )
            async for event in super().converse(req):
                yield event

    use(monkeypatch, Changes())
    r = await client.post(path(pid), json={"confirmed": True}, headers=owner())
    assert (r.status_code, r.json()["code"]) == (409, "provider_changed")
    assert await _results(owner_engine, pid) == []
    assert await _events(owner_engine) == []


async def test_a_refused_address_is_never_called(
    client: AsyncClient, owner_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    pid = await _provider(owner_engine)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update ai_providers set base_url = 'http://169.254.169.254/v1' where id = :i"),
            {"i": pid},
        )
    built = use(monkeypatch, Tokens())
    r = await client.post(path(pid), json={"confirmed": True}, headers=owner())
    assert r.status_code == 422
    assert r.json()["code"] == "invalid_provider_address"
    assert built.calls == []
