"""Routing each AI call by job: primary and fallback, company pins, the accuracy gate, usage.

The provider backends are stubs (``ProviderClients(build=...)``); the providers, pins,
accuracy results and routing are real rows. The routing table has one shared row per job:
``routing`` snapshots it and puts it back, then removes only this file's providers (named
``t5-...``) with their pins and results. Usage rows are deleted by this file's random tenant
ids. Spend is compared with the month's spend at the start of a test, never with zero. No test
calls a real provider.
"""

import logging
import uuid
from collections.abc import AsyncGenerator, AsyncIterator, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import anthropic
import httpx2
import pytest
import pytest_asyncio
from cryptography.fernet import Fernet
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.ai import router as router_module
from app.ai.fake_backend import FakeBackend
from app.ai.gateway import FixedBackends, SettingsBackends, make_backends
from app.ai.jobs import JOBS, eval_version
from app.ai.pricing import claude_default_prices, estimate_usd
from app.ai.router import ProviderClients, RoutingBackend, build_backend
from app.ai.types import (
    AnswerPart,
    AskRequest,
    AskResult,
    ConverseEvent,
    ConverseRequest,
    ExtractRequest,
    ExtractResult,
    MatchRequest,
    MatchResult,
    ModelBackend,
    ResearchRequest,
    ResearchResult,
    SourceDocument,
)
from app.ai.usage import UsageRecordingBackend, month_spend_usd
from app.config import Settings, get_settings
from app.db import get_engine
from app.platform.models import AiProvider
from app.platform.secrets import encrypt
from tests.ai.stub_provider import StubProvider, status

PREFIX = "t5-"
KEY = "sk-t5-secret-provider-key-NEVER-LOGGED-0042"
LOCAL_URL = "http://localhost:11434/v1"
# ``_result``'s default address: the provider's present one.
PRESENT = "<present>"

pytestmark = pytest.mark.usefixtures("secrets_key", "app_engine_reset", "platform_row", "routing")


# --- fixtures ------------------------------------------------------------------------------


@pytest.fixture
def secrets_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("BINA_SECRETS_KEY", Fernet.generate_key().decode())
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest_asyncio.fixture
async def platform_row(owner_engine: AsyncEngine) -> AsyncIterator[None]:
    """AI on with room under the cap; the shared settings row is put back afterwards."""
    async with owner_engine.connect() as conn:
        before = dict(
            (
                await conn.execute(
                    text("select enabled, monthly_cap_usd from platform_settings where id = 1")
                )
            )
            .mappings()
            .one()
        )
    await _settings(owner_engine, enabled=True, monthly_cap_usd=(await _spend()) + 1000)
    yield
    await _settings(owner_engine, **before)


@pytest_asyncio.fixture
async def routing(owner_engine: AsyncEngine) -> AsyncIterator[None]:
    """Put the shared routing rows back, then remove this file's providers, pins and results."""
    async with owner_engine.connect() as conn:
        before = {
            r.job: r
            for r in (
                await conn.execute(text("select job, primary_id, fallback_id from ai_routing"))
            ).all()
        }
    yield
    p = {"p": f"{PREFIX}%"}
    ids = "(select id from ai_providers where name like :p)"
    async with owner_engine.begin() as conn:
        for job in JOBS:
            if job in before:
                row = before[job]
                await conn.execute(
                    text("update ai_routing set primary_id = :a, fallback_id = :b where job = :j"),
                    {"a": row.primary_id, "b": row.fallback_id, "j": job},
                )
            else:
                await conn.execute(text("delete from ai_routing where job = :j"), {"j": job})
        await conn.execute(text(f"delete from ai_company_pins where provider_id in {ids}"), p)
        await conn.execute(text(f"delete from ai_eval_results where provider_id in {ids}"), p)
        await conn.execute(text("delete from ai_providers where name like :p"), p)


@pytest_asyncio.fixture
async def tenant(owner_engine: AsyncEngine) -> AsyncIterator[uuid.UUID]:
    """A random company id (ai_usage has no foreign key); its usage rows go afterwards."""
    tid = uuid.uuid4()
    yield tid
    async with owner_engine.begin() as conn:
        await conn.execute(text("delete from ai_usage where tenant_id = :t"), {"t": tid})
        await conn.execute(text("delete from ai_company_pins where tenant_id = :t"), {"t": tid})


# --- rows ----------------------------------------------------------------------------------


async def _settings(owner_engine: AsyncEngine, **values: Any) -> None:
    sets = ", ".join(f"{c} = :{c}" for c in values)
    async with owner_engine.begin() as conn:
        await conn.execute(text(f"update platform_settings set {sets} where id = 1"), values)


async def _spend() -> Decimal:
    async with AsyncSession(get_engine()) as session, session.begin():
        return await month_spend_usd(session)


@dataclass
class P:
    id: uuid.UUID
    name: str


async def _provider(
    owner_engine: AsyncEngine,
    *,
    kind: str = "openai_compatible",
    model: str = "m1",
    enabled: bool = True,
    price_in: Decimal | int | str = 1,
    price_out: Decimal | int | str = 2,
    base_url: str | None = LOCAL_URL,
    key: str | None = KEY,
) -> P:
    name = f"{PREFIX}{uuid.uuid4().hex[:10]}"
    async with owner_engine.begin() as conn:
        pid = (
            await conn.execute(
                text(
                    "insert into ai_providers (name, kind, base_url, model, api_key_encrypted, "
                    "price_in_usd, price_out_usd, context_tokens, enabled) "
                    "values (:n, :k, :u, :m, :key, :pi, :po, 100000, :e) returning id"
                ),
                {
                    "n": name,
                    "k": kind,
                    "u": None if kind == "claude" else base_url,
                    "m": model,
                    "key": encrypt(key) if key is not None else None,
                    "pi": Decimal(price_in),
                    "po": Decimal(price_out),
                    "e": enabled,
                },
            )
        ).scalar_one()
    return P(pid, name)


async def _route(
    owner_engine: AsyncEngine, job: str, primary: P, fallback: P | None = None
) -> None:
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "insert into ai_routing (job, primary_id, fallback_id) values (:j, :a, :b) "
                "on conflict (job) do update set primary_id = :a, fallback_id = :b"
            ),
            {"j": job, "a": primary.id, "b": fallback.id if fallback else None},
        )


async def _result(
    owner_engine: AsyncEngine,
    provider: P,
    job: str,
    *,
    model: str = "m1",
    passed: bool = True,
    version: str | None = None,
    ran_at: datetime | None = None,
    base_url: str | None = PRESENT,
) -> None:
    """A result; by default at the job's current prompt version (``eval_version``: the tools
    check has its own) and run against the provider's present address."""
    present = base_url == PRESENT
    address = "(select base_url from ai_providers where id = :p)" if present else ":u"
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "insert into ai_eval_results (provider_id, model, job, prompt_version, score, "
                f"passed, ran_at, base_url) values (:p, :m, :j, :v, :s, :ok, :at, {address})"
            ),
            {
                "p": provider.id,
                "m": model,
                "j": job,
                "v": eval_version(job) if version is None else version,
                "s": Decimal("0.99") if passed else Decimal("0.5"),
                "ok": passed,
                "at": ran_at or datetime.now(UTC),
            }
            | ({} if present else {"u": base_url}),
        )


async def _pin(owner_engine: AsyncEngine, tenant: uuid.UUID, provider: P) -> None:
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("insert into ai_company_pins (tenant_id, provider_id) values (:t, :p)"),
            {"t": tenant, "p": provider.id},
        )


async def _set_provider(owner_engine: AsyncEngine, provider: P, **values: Any) -> None:
    sets = ", ".join(f"{c} = :{c}" for c in values)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(f"update ai_providers set {sets} where id = :id"), {**values, "id": provider.id}
        )


async def _usage(owner_engine: AsyncEngine, tenant: uuid.UUID) -> list[Any]:
    async with owner_engine.connect() as conn:
        return list(
            (
                await conn.execute(
                    text(
                        "select provider, job, task, model, input_tokens, output_tokens, "
                        "usd_estimate, outcome from ai_usage where tenant_id = :t order by id"
                    ),
                    {"t": tenant},
                )
            ).all()
        )


# --- stub backends -------------------------------------------------------------------------


@dataclass
class Stub:
    """A provider's backend: answers with the given result (default: a plain answer)."""

    model: str = "m1"
    ask_result: AskResult | None = None
    extract_result: ExtractResult | None = None
    match_result: MatchResult | None = None
    research_result: ResearchResult | None = None
    calls: list[str] = field(default_factory=list)
    closed: int = 0

    async def aclose(self) -> None:
        self.closed += 1

    async def ask(self, req: AskRequest) -> AskResult:
        self.calls.append(req.task)
        return self.ask_result or AskResult(
            "answered", [AnswerPart("yes", [])], self.model, 100, 20
        )

    async def extract(self, req: ExtractRequest) -> ExtractResult:
        self.calls.append(req.task)
        return self.extract_result or ExtractResult("done", [], 0, self.model, 100, 20)

    async def match(self, req: MatchRequest) -> MatchResult:
        self.calls.append(req.task)
        return self.match_result or MatchResult("done", [], self.model, 100, 20)

    async def research(self, req: ResearchRequest) -> ResearchResult:
        self.calls.append(req.task)
        return self.research_result or ResearchResult("done", [], self.model, 100, 20)

    async def converse(self, req: ConverseRequest) -> AsyncGenerator[ConverseEvent, None]:
        raise NotImplementedError
        yield  # makes this an async generator


class Stubs:
    """``ProviderClients``' build function: each provider name gets its stub."""

    def __init__(self) -> None:
        self.by_name: dict[str, Stub] = {}
        self.built: list[str] = []

    def add(self, provider: P, stub: Stub | None = None) -> Stub:
        self.by_name[provider.name] = stub or Stub()
        return self.by_name[provider.name]

    def build(self, provider: AiProvider, api_key: str | None) -> ModelBackend:
        self.built.append(provider.name)
        return self.by_name[provider.name]

    def called(self) -> dict[str, list[str]]:
        return {name: stub.calls for name, stub in self.by_name.items() if stub.calls}


def _router(tenant: uuid.UUID, stubs: Stubs) -> RoutingBackend:
    return RoutingBackend(tenant, ProviderClients(build=stubs.build))


def _ask(task: str = "ask_document") -> AskRequest:
    return AskRequest(question="q", documents=[], instructions="i", task=task)


def _extract(task: str = "notice_register") -> ExtractRequest:
    return ExtractRequest(task=task, documents=[], instructions="i")


def _match() -> MatchRequest:
    return MatchRequest(task="pmo_link_match", left=[], right=[], instructions="i")


def _ask_error(code: str, *, retryable: bool = False, tokens: int = 0) -> AskResult:
    return AskResult("error", [], "m1", tokens, 0, "x", code, retryable=retryable)


def _usd(price_in: Any, price_out: Any, i: int, o: int) -> Decimal:
    return estimate_usd(Decimal(price_in), Decimal(price_out), i, o)


# --- each job to its primary ---------------------------------------------------------------


async def test_each_job_goes_to_its_primary(owner_engine: AsyncEngine, tenant: uuid.UUID) -> None:
    claude = await _provider(owner_engine, kind="claude", model="claude-sonnet-5-5")
    reader = await _provider(owner_engine, price_in="0.5", price_out="1.5")
    asker = await _provider(owner_engine)
    linker = await _provider(owner_engine, price_in=0, price_out=0)
    await _result(owner_engine, reader, "reading")
    await _result(owner_engine, asker, "questions")
    await _route(owner_engine, "questions", asker)
    await _route(owner_engine, "reading", reader)
    await _route(owner_engine, "drafting", claude)
    await _route(owner_engine, "links", linker)
    stubs = Stubs()
    for p in (claude, reader, asker, linker):
        stubs.add(p)
    backend = _router(tenant, stubs)

    ask = await backend.ask(_ask())
    read = await backend.extract(_extract("letter_events"))
    draft = await backend.extract(_extract("notice_letter"))
    links = await backend.match(_match())

    assert stubs.called() == {
        asker.name: ["ask_document"],
        reader.name: ["letter_events"],
        claude.name: ["notice_letter"],
        linker.name: ["pmo_link_match"],
    }
    assert [r.provider for r in (ask, read, draft, links)] == [
        asker.name,
        reader.name,
        claude.name,
        linker.name,
    ]
    rows = await _usage(owner_engine, tenant)
    assert [(r.provider, r.job, r.task, r.outcome) for r in rows] == [
        (asker.name, "questions", "ask_document", "answered"),
        (reader.name, "reading", "letter_events", "answered"),
        (claude.name, "drafting", "notice_letter", "answered"),
        (linker.name, "links", "pmo_link_match", "answered"),
    ]
    # each priced with its own provider's prices, the free one at 0
    assert [r.usd_estimate for r in rows] == [
        _usd(1, 2, 100, 20),
        _usd("0.5", "1.5", 100, 20),
        _usd(1, 2, 100, 20),
        Decimal(0),
    ]


async def test_agent_web_search_is_routed_as_analysis(
    owner_engine: AsyncEngine, tenant: uuid.UUID
) -> None:
    """The agent's search_web (task ``agent_web_search``) reaches the analysis provider in
    settings-style routing; it was once refused as an unknown task (``ai_unavailable``)."""
    claude = await _provider(owner_engine, kind="claude", model="claude-sonnet-5-5")
    await _route(owner_engine, "analysis", claude)
    stubs = Stubs()
    stubs.add(claude, Stub(research_result=ResearchResult("done", [], "m1", 100, 20, searches=2)))

    result = await _router(tenant, stubs).research(
        ResearchRequest(task="agent_web_search", question="q", instructions="i")
    )

    assert (result.status, result.error_code, result.provider) == ("done", None, claude.name)
    assert stubs.called() == {claude.name: ["agent_web_search"]}
    rows = await _usage(owner_engine, tenant)
    assert [(r.provider, r.job, r.task, r.outcome) for r in rows] == [
        (claude.name, "analysis", "agent_web_search", "answered")
    ]


# --- fallback ------------------------------------------------------------------------------


async def test_retryable_failure_goes_to_fallback_and_both_are_recorded(
    owner_engine: AsyncEngine, tenant: uuid.UUID
) -> None:
    primary = await _provider(owner_engine, price_in=4, price_out=20)
    fallback = await _provider(owner_engine, model="m2", price_in="0.25", price_out="1")
    await _route(owner_engine, "links", primary, fallback)
    stubs = Stubs()
    stubs.add(
        primary,
        Stub(match_result=MatchResult("error", [], "m1", 300, 0, "ai_unavailable", retryable=True)),
    )
    stubs.add(fallback, Stub(model="m2"))

    result = await _router(tenant, stubs).match(_match())

    assert (result.status, result.provider, result.model) == ("done", fallback.name, "m2")
    assert stubs.called() == {primary.name: ["pmo_link_match"], fallback.name: ["pmo_link_match"]}
    assert await _usage(owner_engine, tenant) == [
        (primary.name, "links", "pmo_link_match", "m1", 300, 0, _usd(4, 20, 300, 0), "error"),
        (
            fallback.name,
            "links",
            "pmo_link_match",
            "m2",
            100,
            20,
            _usd("0.25", 1, 100, 20),
            "answered",
        ),
    ]


async def test_retryable_failure_of_the_fallback_is_not_retried(
    owner_engine: AsyncEngine, tenant: uuid.UUID
) -> None:
    primary = await _provider(owner_engine)
    fallback = await _provider(owner_engine)
    await _route(owner_engine, "links", primary, fallback)
    down = MatchResult("error", [], "m1", 0, 0, "ai_unavailable", retryable=True)
    stubs = Stubs()
    stubs.add(primary, Stub(match_result=down))
    stubs.add(fallback, Stub(match_result=down))

    result = await _router(tenant, stubs).match(_match())

    assert (result.error_code, result.provider) == ("ai_unavailable", fallback.name)
    assert [len(s.calls) for s in stubs.by_name.values()] == [1, 1]  # once each, no loop
    assert len(await _usage(owner_engine, tenant)) == 2


class _AnthropicStub:
    """Stands in for ``anthropic.AsyncAnthropic``: every request raises ``error``."""

    error: Exception = RuntimeError("unset")

    def __init__(self, **_: Any) -> None:
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self._stream))

    def _stream(self, **kwargs: Any) -> Any:
        error = type(self).error

        class _Stream:
            async def __aenter__(self) -> Any:
                raise error

            async def __aexit__(self, *exc: object) -> None:
                return None

        return _Stream()

    async def close(self) -> None:
        return None


def _claude_error(case: str) -> Exception:
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    if case == "connection":
        return anthropic.APIConnectionError(message="secret provider detail", request=request)
    response = httpx2.Response(int(case), request=request)
    return anthropic.APIStatusError("secret provider detail", response=response, body=None)


@pytest.mark.parametrize(
    ("case", "falls_back"), [("401", False), ("529", True), ("connection", True)]
)
async def test_claude_primary_falls_back_only_on_transient_errors(
    owner_engine: AsyncEngine,
    tenant: uuid.UUID,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    case: str,
    falls_back: bool,
) -> None:
    """The real Claude connector: a 401 stays with Claude, an overload or a lost connection goes
    to the fallback. The provider's message is never logged."""
    caplog.set_level(logging.DEBUG)
    _AnthropicStub.error = _claude_error(case)
    monkeypatch.setattr(anthropic, "AsyncAnthropic", _AnthropicStub)
    claude = await _provider(owner_engine, kind="claude", model="claude-opus-5-5")
    other = await _provider(owner_engine)
    await _route(owner_engine, "links", claude, other)
    stubs = Stubs()
    fallback = stubs.add(other)

    def build(p: AiProvider, api_key: str | None) -> ModelBackend:
        return build_backend(p, api_key) if p.kind == "claude" else stubs.build(p, api_key)

    clients = ProviderClients(build=build)
    try:
        result = await RoutingBackend(tenant, clients).match(_match())
    finally:
        await clients.aclose()

    if falls_back:
        assert (result.status, result.provider) == ("done", other.name)
        assert fallback.calls == ["pmo_link_match"]
    else:
        assert (result.error_code, result.provider, result.retryable) == (
            "ai_unavailable",
            claude.name,
            False,
        )
        assert fallback.calls == []
    assert "secret provider detail" not in caplog.text
    assert all(r.exc_info is None for r in caplog.records)


async def test_unflagged_unavailable_does_not_fall_back(
    owner_engine: AsyncEngine, tenant: uuid.UUID
) -> None:
    """One rule for every kind: only ``retryable`` sends a call to the fallback."""
    claude = await _provider(owner_engine, kind="claude", model="claude-opus-5-5")
    other = await _provider(owner_engine)
    await _route(owner_engine, "links", claude, other)
    stubs = Stubs()
    stubs.add(claude, Stub(match_result=MatchResult("error", [], "x", 0, 0, "ai_unavailable")))
    fallback = stubs.add(other)

    result = await _router(tenant, stubs).match(_match())

    assert (result.error_code, result.provider) == ("ai_unavailable", claude.name)
    assert fallback.calls == []


@dataclass
class Raising(Stub):
    """A backend with a bug: every call raises, with the key in its message."""

    async def ask(self, req: AskRequest) -> AskResult:
        raise RuntimeError(f"bug {KEY}")

    async def extract(self, req: ExtractRequest) -> ExtractResult:
        raise RuntimeError(f"bug {KEY}")

    async def match(self, req: MatchRequest) -> MatchResult:
        raise RuntimeError(f"bug {KEY}")

    async def research(self, req: ResearchRequest) -> ResearchResult:
        raise RuntimeError(f"bug {KEY}")

    async def converse(self, req: ConverseRequest) -> AsyncGenerator[ConverseEvent, None]:
        raise NotImplementedError
        yield  # makes this an async generator


async def test_an_exception_from_a_backend_is_a_closed_failure(
    owner_engine: AsyncEngine, tenant: uuid.UUID, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    broken = await _provider(owner_engine)
    other = await _provider(owner_engine)
    for job in ("reading", "questions"):
        await _result(owner_engine, broken, job)
        await _result(owner_engine, other, job)
    for job in ("links", "reading", "questions"):
        await _route(owner_engine, job, broken, other)
    stubs = Stubs()
    stubs.add(broken, Raising())
    fallback = stubs.add(other)
    backend = _router(tenant, stubs)

    results: list[Any] = [
        await backend.ask(_ask()),
        await backend.extract(_extract()),
        await backend.match(_match()),
    ]

    assert [(r.status, r.error_code, r.retryable) for r in results] == [
        ("error", "ai_unavailable", False)
    ] * 3
    assert [r.provider for r in results] == [broken.name] * 3
    assert fallback.calls == []  # not retryable: no fallback
    assert await _usage(owner_engine, tenant) == []
    assert KEY not in caplog.text and "RuntimeError" in caplog.text
    assert all(r.exc_info is None for r in caplog.records)


@pytest.mark.parametrize(
    ("failure", "outcome"),
    [
        (AskResult("refused", [], "m1", 500, 10), "refused"),
        (_ask_error("answer_not_verified", tokens=500), "not_verified"),
        (_ask_error("answer_cut_off", tokens=500), "error"),
        (_ask_error("document_too_large"), None),  # checked before sending: not recorded
    ],
    ids=["refused", "not_verified", "cut_off", "too_large"],
)
async def test_refusal_or_failed_check_does_not_fall_back(
    owner_engine: AsyncEngine, tenant: uuid.UUID, failure: AskResult, outcome: str | None
) -> None:
    primary = await _provider(owner_engine, price_in=2, price_out=10)
    fallback = await _provider(owner_engine, kind="claude", model="claude-opus-5-5")
    await _result(owner_engine, primary, "questions")
    await _route(owner_engine, "questions", primary, fallback)
    stubs = Stubs()
    stubs.add(primary, Stub(ask_result=failure))
    claude = stubs.add(fallback)
    spend = await _spend()

    result = await _router(tenant, stubs).ask(_ask())

    assert (result.status, result.error_code) == (failure.status, failure.error_code)
    assert result.provider == primary.name
    assert claude.calls == []
    rows = await _usage(owner_engine, tenant)
    if outcome is None:
        assert rows == []
    else:
        assert [(r.provider, r.outcome, r.input_tokens) for r in rows] == [
            (primary.name, outcome, 500)
        ]
        # recorded and counted towards the cap, "not verified" included
        assert await _spend() - spend >= rows[0].usd_estimate > 0


async def test_unusable_address_is_not_called_and_does_not_fall_back(
    owner_engine: AsyncEngine, tenant: uuid.UUID
) -> None:
    bad = await _provider(owner_engine, base_url="http://models.example.com/v1")  # http, public
    fallback = await _provider(owner_engine)
    await _route(owner_engine, "links", bad, fallback)
    stubs = Stubs()
    stubs.add(bad)
    stubs.add(fallback)

    result = await _router(tenant, stubs).match(_match())

    assert (result.status, result.error_code, result.retryable) == (
        "error",
        "ai_unavailable",
        False,
    )
    assert stubs.built == []  # no backend built, the key never decrypted, nothing sent
    assert stubs.called() == {}
    assert await _usage(owner_engine, tenant) == []


async def test_claude_provider_without_key_is_no_ai_key(
    owner_engine: AsyncEngine, tenant: uuid.UUID
) -> None:
    claude = await _provider(owner_engine, kind="claude", key=None)
    await _route(owner_engine, "links", claude)
    stubs = Stubs()
    stubs.add(claude)

    result = await _router(tenant, stubs).match(_match())

    assert result.error_code == "no_ai_key"
    assert stubs.built == []


# --- off, and the gate ---------------------------------------------------------------------


async def test_provider_off(owner_engine: AsyncEngine, tenant: uuid.UUID) -> None:
    off = await _provider(owner_engine, enabled=False)
    on = await _provider(owner_engine)
    stubs = Stubs()
    stubs.add(off)
    stubs.add(on)
    backend = _router(tenant, stubs)

    await _route(owner_engine, "links", off)  # no fallback: the call fails
    assert (await backend.match(_match())).error_code == "provider_off"
    await _route(owner_engine, "links", off, on)  # with one: it is used
    assert (await backend.match(_match())).provider == on.name
    assert stubs.called() == {on.name: ["pmo_link_match"]}


async def _gate_case(owner_engine: AsyncEngine, provider: P, case: str) -> None:
    long_ago = datetime.now(UTC) - timedelta(days=3)
    if case == "old_prompt_version":
        await _result(owner_engine, provider, "questions", version="0")
    elif case == "pass_for_another_model":
        await _result(owner_engine, provider, "questions", model="m0")
    elif case == "fail_after_an_older_pass":
        await _result(owner_engine, provider, "questions", ran_at=long_ago)
        await _result(owner_engine, provider, "questions", passed=False)
    elif case == "pass_for_another_job":
        await _result(owner_engine, provider, "links")
    elif case == "pass_for_another_address":
        await _result(owner_engine, provider, "questions", base_url="http://localhost:9999/v1")
    elif case == "pass_with_no_address":  # recorded before migration 0033
        await _result(owner_engine, provider, "questions", base_url=None)
    elif case == "pass_and_fail_at_the_same_time":
        at = datetime.now(UTC)
        await _result(owner_engine, provider, "questions", ran_at=at)
        await _result(owner_engine, provider, "questions", passed=False, ran_at=at)


GATE_CASES = [
    "no_result",
    "old_prompt_version",
    "pass_for_another_model",
    "fail_after_an_older_pass",
    "pass_for_another_job",
    "pass_for_another_address",
    "pass_with_no_address",
    "pass_and_fail_at_the_same_time",
]


@pytest.mark.parametrize("case", GATE_CASES)
async def test_cited_job_without_a_current_pass_is_skipped(
    owner_engine: AsyncEngine, tenant: uuid.UUID, case: str
) -> None:
    unpassed = await _provider(owner_engine)
    claude = await _provider(owner_engine, kind="claude", model="claude-opus-5-5")
    await _gate_case(owner_engine, unpassed, case)
    stubs = Stubs()
    stubs.add(unpassed)
    stubs.add(claude)
    backend = _router(tenant, stubs)

    await _route(owner_engine, "questions", unpassed, claude)
    assert (await backend.ask(_ask())).provider == claude.name
    await _route(owner_engine, "questions", unpassed)  # none left
    assert (await backend.ask(_ask())).error_code == "provider_not_passed"
    assert stubs.called() == {claude.name: ["ask_document"]}


async def test_a_current_pass_lets_the_provider_answer(
    owner_engine: AsyncEngine, tenant: uuid.UUID
) -> None:
    provider = await _provider(owner_engine)
    await _result(owner_engine, provider, "questions", passed=False, ran_at=datetime(2026, 1, 1))
    await _result(owner_engine, provider, "questions")  # the latest passes
    await _route(owner_engine, "questions", provider)
    stubs = Stubs()
    stubs.add(provider)

    assert (await _router(tenant, stubs).ask(_ask())).provider == provider.name


async def test_drafting_accepts_a_reading_pass(
    owner_engine: AsyncEngine, tenant: uuid.UUID
) -> None:
    provider = await _provider(owner_engine)
    await _result(owner_engine, provider, "reading")
    await _route(owner_engine, "drafting", provider)
    await _route(owner_engine, "questions", provider)
    stubs = Stubs()
    stubs.add(provider)
    backend = _router(tenant, stubs)

    assert (await backend.extract(_extract("notice_letter"))).provider == provider.name
    # a reading pass is not a questions pass
    assert (await backend.ask(_ask())).error_code == "provider_not_passed"


async def test_links_and_claude_are_never_gated(
    owner_engine: AsyncEngine, tenant: uuid.UUID
) -> None:
    provider = await _provider(owner_engine)  # no results at all
    claude = await _provider(owner_engine, kind="claude", model="claude-opus-5-5")
    await _route(owner_engine, "links", provider)
    await _route(owner_engine, "reading", claude)
    stubs = Stubs()
    stubs.add(provider)
    stubs.add(claude)
    backend = _router(tenant, stubs)

    assert (await backend.match(_match())).provider == provider.name
    assert (await backend.extract(_extract())).provider == claude.name


# --- pinned companies ----------------------------------------------------------------------


PIN_CASES = ["down", "off", "not_passed", "scanned"]


@pytest.mark.parametrize("case", PIN_CASES)
async def test_pinned_company_never_reaches_another_provider(
    owner_engine: AsyncEngine, tenant: uuid.UUID, case: str
) -> None:
    pinned = await _provider(owner_engine, enabled=case != "off")
    claude = await _provider(owner_engine, kind="claude", model="claude-opus-5-5")
    other = await _provider(owner_engine)
    if case != "not_passed":
        await _result(owner_engine, pinned, "questions")
    await _result(owner_engine, other, "questions")
    # the routing would offer Claude and another passed provider: a pin ignores it
    await _route(owner_engine, "questions", claude, other)
    await _pin(owner_engine, tenant, pinned)
    answers = {
        "down": _ask_error("ai_unavailable", retryable=True),
        "scanned": _ask_error("scanned_needs_claude"),
    }
    stubs = Stubs()
    stubs.add(pinned, Stub(ask_result=answers.get(case)))
    stubs.add(claude)
    stubs.add(other)

    result = await _router(tenant, stubs).ask(_ask())

    expected = {
        "down": "ai_unavailable",
        "off": "provider_off",
        "not_passed": "provider_not_passed",
        "scanned": "scanned_needs_claude",
    }[case]
    assert (result.status, result.error_code) == ("error", expected)
    assert set(stubs.called()) <= {pinned.name}
    assert stubs.by_name[claude.name].calls == stubs.by_name[other.name].calls == []
    assert set(stubs.built) <= {pinned.name}


async def test_pinned_company_uses_its_provider_for_every_job(
    owner_engine: AsyncEngine, tenant: uuid.UUID
) -> None:
    pinned = await _provider(owner_engine, kind="claude", model="claude-opus-5-5")
    routed = await _provider(owner_engine)
    await _route(owner_engine, "links", routed)
    await _pin(owner_engine, tenant, pinned)
    stubs = Stubs()
    stubs.add(pinned)
    stubs.add(routed)

    result = await _router(tenant, stubs).match(_match())

    assert result.provider == pinned.name
    assert stubs.called() == {pinned.name: ["pmo_link_match"]}


# --- scanned documents ---------------------------------------------------------------------


async def test_scanned_document_goes_to_claude(
    owner_engine: AsyncEngine, tenant: uuid.UUID
) -> None:
    primary = await _provider(owner_engine)
    claude = await _provider(owner_engine, kind="claude", model="claude-opus-5-5")
    await _result(owner_engine, primary, "reading")
    await _route(owner_engine, "reading", primary, claude)
    stubs = Stubs()
    stubs.add(
        primary,
        Stub(extract_result=ExtractResult("error", [], 0, "m1", 0, 0, "scanned_needs_claude")),
    )
    stubs.add(claude)

    result = await _router(tenant, stubs).extract(_extract())

    assert (result.status, result.provider) == ("done", claude.name)
    assert stubs.called() == {primary.name: ["notice_register"], claude.name: ["notice_register"]}
    # the scanned check sent nothing: only Claude's call is recorded
    assert [r.provider for r in await _usage(owner_engine, tenant)] == [claude.name]


async def test_scanned_document_without_claude_stops(
    owner_engine: AsyncEngine, tenant: uuid.UUID
) -> None:
    primary = await _provider(owner_engine)
    other = await _provider(owner_engine)
    for p in (primary, other):
        await _result(owner_engine, p, "reading")
    await _route(owner_engine, "reading", primary, other)
    scanned = ExtractResult("error", [], 0, "m1", 0, 0, "scanned_needs_claude")
    stubs = Stubs()
    stubs.add(primary, Stub(extract_result=scanned))
    stubs.add(other)

    result = await _router(tenant, stubs).extract(_extract())

    assert result.error_code == "scanned_needs_claude"
    assert stubs.by_name[other.name].calls == []  # only Claude can read a scan


# --- the switch, the cap and unknown tasks -------------------------------------------------


async def _no_route(*args: object) -> None:
    raise AssertionError("no provider may be read")


@pytest.mark.parametrize("case", ["off", "cap"])
async def test_switch_off_or_cap_refuses_before_any_provider_is_read(
    owner_engine: AsyncEngine,
    tenant: uuid.UUID,
    monkeypatch: pytest.MonkeyPatch,
    case: str,
) -> None:
    provider = await _provider(owner_engine)
    await _route(owner_engine, "links", provider)
    stubs = Stubs()
    stubs.add(provider)
    backend = _router(tenant, stubs)
    assert (await backend.match(_match())).status == "done"  # one call of a running job

    if case == "off":
        await _settings(owner_engine, enabled=False)
    else:
        await _settings(owner_engine, monthly_cap_usd=0)
    monkeypatch.setattr(router_module, "read_route", _no_route)
    ask, extract, match = (
        await backend.ask(_ask()),
        await backend.extract(_extract()),
        await backend.match(_match()),
    )

    code = {"off": "ai_off", "cap": "spend_cap_reached"}[case]
    assert [r.error_code for r in (ask, extract, match)] == [code] * 3
    assert [r.provider for r in (ask, extract, match)] == [None] * 3
    assert stubs.called() == {provider.name: ["pmo_link_match"]}
    assert len(await _usage(owner_engine, tenant)) == 1


async def test_unknown_task_fails_closed_without_reading_a_provider(
    tenant: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(router_module, "read_route", _no_route)
    stubs = Stubs()

    result = await _router(tenant, stubs).extract(_extract("contract_register"))

    assert (result.status, result.error_code) == ("error", "ai_unavailable")
    assert stubs.built == []


async def test_cap_counts_every_providers_estimates(
    owner_engine: AsyncEngine, tenant: uuid.UUID
) -> None:
    primary = await _provider(owner_engine, price_in=4, price_out=0)
    fallback = await _provider(owner_engine, price_in=2, price_out=0)
    await _route(owner_engine, "links", primary, fallback)
    stubs = Stubs()
    stubs.add(
        primary,
        Stub(
            match_result=MatchResult(
                "error", [], "m1", 250_000, 0, "ai_unavailable", retryable=True
            )
        ),
    )  # $1.00
    stubs.add(fallback, Stub(match_result=MatchResult("done", [], "m1", 250_000, 0)))  # $0.50
    # $1.50 left: one call spends it all, over both providers
    await _settings(owner_engine, monthly_cap_usd=(await _spend()) + Decimal("1.50"))
    backend = _router(tenant, stubs)

    first = await backend.match(_match())
    second = await backend.match(_match())

    assert first.status == "done"
    assert second.error_code == "spend_cap_reached"
    assert [r.usd_estimate for r in await _usage(owner_engine, tenant)] == [
        Decimal(1),
        Decimal("0.5"),
    ]


async def test_owner_switches_provider_off_or_clears_the_key_mid_job(
    owner_engine: AsyncEngine, tenant: uuid.UUID
) -> None:
    claude = await _provider(owner_engine, kind="claude", model="claude-opus-5-5")
    await _route(owner_engine, "links", claude)
    stubs = Stubs()
    stub = stubs.add(claude)
    backend = _router(tenant, stubs)

    assert (await backend.match(_match())).status == "done"
    await _set_provider(owner_engine, claude, api_key_encrypted=None)
    assert (await backend.match(_match())).error_code == "no_ai_key"
    await _set_provider(owner_engine, claude, enabled=False)
    assert (await backend.match(_match())).error_code == "provider_off"
    assert stub.calls == ["pmo_link_match"]


# --- the provider's key and backend --------------------------------------------------------


async def test_key_never_appears_in_logs_or_results(
    owner_engine: AsyncEngine, tenant: uuid.UUID, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    provider = await _provider(owner_engine)
    await _result(owner_engine, provider, "questions")
    await _route(owner_engine, "questions", provider)
    await _route(owner_engine, "links", provider)
    stub = StubProvider(status(500, body=f"echo {KEY}"), ConnectionError(f"boom {KEY}"))
    seen: list[str | None] = []

    def build(p: AiProvider, api_key: str | None) -> ModelBackend:
        seen.append(api_key)
        return build_backend(p, api_key, transport=stub.transport())

    clients = ProviderClients(build=build)
    backend = RoutingBackend(tenant, clients)
    try:
        doc = SourceDocument(uuid.uuid4(), "Contract", b"not a pdf")
        results: list[Any] = [
            await backend.match(_match()),
            await backend.match(_match()),
            await backend.ask(AskRequest("q", [doc], "i", task="ask_document")),
        ]
    finally:
        await clients.aclose()
    assert seen == [KEY]  # decrypted once, for the one backend built
    assert stub.requests[0].headers["authorization"] == f"Bearer {KEY}"  # it was really used
    assert all(r.status == "error" for r in results)
    assert KEY not in caplog.text
    assert all(KEY not in repr(r) for r in results)

    # a build that fails with the key in its message
    caplog.clear()

    def broken(p: AiProvider, api_key: str | None) -> ModelBackend:
        raise RuntimeError(f"cannot use {api_key}")

    failed = await RoutingBackend(tenant, ProviderClients(build=broken)).match(_match())
    assert (failed.error_code, failed.retryable) == ("ai_unavailable", False)
    assert KEY not in caplog.text and KEY not in repr(failed)
    assert "RuntimeError" in caplog.text


_KEY_BYTES: dict[str, bytes] = {}


def _encrypted(key: str) -> bytes:
    """The same stored bytes for the same key, as a row read twice from the database has."""
    if key not in _KEY_BYTES:
        _KEY_BYTES[key] = encrypt(key)
    return _KEY_BYTES[key]


def _row(**over: Any) -> AiProvider:
    values: dict[str, Any] = {
        "id": uuid.UUID(int=5),
        "name": "t5-cache",
        "kind": "openai_compatible",
        "base_url": LOCAL_URL,
        "model": "m1",
        "api_key_encrypted": _encrypted(KEY),
        "price_in_usd": Decimal(0),
        "price_out_usd": Decimal(0),
        "context_tokens": 1000,
        "enabled": True,
        "updated_at": datetime(2026, 11, 1, tzinfo=UTC),
    }
    values.update(over)
    return AiProvider(**values)


def _builder(built: list[Stub]) -> Any:
    def build(p: AiProvider, api_key: str | None) -> ModelBackend:
        built.append(Stub(model=p.model))
        return built[-1]

    return build


async def test_provider_change_builds_a_new_backend_and_keeps_the_old_open() -> None:
    """A changed row gets a new backend. The old one may still be serving a call, so it is
    retired, not closed; ``aclose`` closes the current and the retired ones."""
    _KEY_BYTES.clear()  # each test has its own secrets key
    built: list[Stub] = []
    clients = ProviderClients(build=_builder(built))
    day = datetime(2026, 11, 1, tzinfo=UTC)
    first = await clients.backend_for(_row())
    assert await clients.backend_for(_row()) is first  # cached
    changes: list[dict[str, Any]] = [
        {"model": "m2"},
        {"model": "m2", "api_key_encrypted": _encrypted("another-key-value-0000")},
        {
            "model": "m2",
            "api_key_encrypted": _encrypted("x-key-0000"),
            "base_url": "http://127.0.0.1:8/v1",
        },
    ]
    backends = [first]
    for n, change in enumerate(changes, 1):
        row = _row(updated_at=day + timedelta(hours=n), **change)
        backends.append(await clients.backend_for(row))
    assert len(built) == 4 and len({id(b) for b in backends}) == 4
    assert [b.closed for b in built] == [0, 0, 0, 0]  # nothing closed while it may be in use

    await clients.aclose()
    assert [b.closed for b in built] == [1, 1, 1, 1]


async def test_an_older_row_never_replaces_a_newer_backend() -> None:
    """Two calls read the row before and after the owner changed it. The newer backend serves
    both: the old row builds nothing, closes nothing, and does not flip the cache back."""
    _KEY_BYTES.clear()  # each test has its own secrets key
    built: list[Stub] = []
    clients = ProviderClients(build=_builder(built))
    old = _row(model="m1", updated_at=datetime(2026, 11, 1, tzinfo=UTC))
    new = _row(model="m2", updated_at=datetime(2026, 11, 2, tzinfo=UTC))

    in_use = await clients.backend_for(old)  # a call starts on the old settings
    newer = await clients.backend_for(new)  # the owner changes the model meanwhile
    assert newer is not in_use and built[0].closed == 0  # the running call keeps its backend
    assert await clients.backend_for(old) is newer  # a late reader of the old row
    assert await clients.backend_for(new) is newer  # no flip-flop
    assert len(built) == 2 and [b.closed for b in built] == [0, 0]

    await clients.aclose()
    assert [b.closed for b in built] == [1, 1]


# --- the backend modes ---------------------------------------------------------------------


async def test_settings_mode_routes_customers_and_scripts_the_demo(
    owner_engine: AsyncEngine, tenant: uuid.UUID
) -> None:
    demo = uuid.uuid4()
    async with owner_engine.connect() as conn:
        before = (
            await conn.execute(text("select demo_tenant_id from platform_settings where id = 1"))
        ).scalar_one()
    await _settings(owner_engine, demo_tenant_id=demo)
    scripted = Stub(model="scripted-demo")
    backends = SettingsBackends(demo_backend_factory=lambda day, seed: scripted)
    try:
        assert await backends.for_tenant(demo) is scripted
        customer = await backends.for_tenant(tenant)
        assert isinstance(customer, RoutingBackend)
        again = await backends.for_tenant(tenant)
        assert isinstance(again, RoutingBackend)
        assert again._clients is customer._clients is backends.clients  # one client cache
    finally:
        await backends.aclose()
        await _settings(owner_engine, demo_tenant_id=before)


async def test_claude_fixed_mode_records_each_call(
    owner_engine: AsyncEngine, tenant: uuid.UUID
) -> None:
    inner = Stub(model="claude-sonnet-5-5")
    backends = FixedBackends(inner, record=True)
    backend = await backends.for_tenant(tenant)
    assert isinstance(backend, UsageRecordingBackend)

    result = await backend.ask(_ask())
    refused = Stub(model="claude-sonnet-5-5", match_result=MatchResult("refused", [], "x", 5, 1))
    await UsageRecordingBackend(refused, tenant).match(_match())

    assert result.provider == "Claude"
    price_in, price_out = claude_default_prices("claude-sonnet-5-5")
    assert await _usage(owner_engine, tenant) == [
        (
            "Claude",
            "questions",
            "ask_document",
            "claude-sonnet-5-5",
            100,
            20,
            estimate_usd(price_in, price_out, 100, 20),
            "answered",
        ),
        (
            "Claude",
            "links",
            "pmo_link_match",
            "x",
            5,
            1,
            estimate_usd(Decimal(4), Decimal(20), 5, 1),
            "refused",
        ),
    ]


async def test_fake_mode_records_nothing(owner_engine: AsyncEngine, tenant: uuid.UUID) -> None:
    env = Settings(
        database_url="postgresql://x",
        s3_access_key="a",
        s3_secret_key=SecretStr("s"),
        anthropic_api_key=SecretStr("key"),
        ai_backend="fake",
        edition="saas",
    )
    backends = make_backends(env)
    backend = await backends.for_tenant(tenant)
    assert type(backend) is FakeBackend
    await backend.ask(_ask())
    assert await _usage(owner_engine, tenant) == []
