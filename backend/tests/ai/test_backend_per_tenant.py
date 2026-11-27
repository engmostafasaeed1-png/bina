"""The AI backend chosen per tenant from platform settings, the spend cap and usage records.

These tests share the one ``platform_settings`` row and the platform-wide ``ai_usage`` table
with the rest of the suite, so each puts the row back afterwards and deletes only the usage
rows of its own random tenant ids. Spend is compared with the month's spend at the start of a
test, never with zero. No test calls the Anthropic API.
"""

import uuid
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, get_args

import pytest
import pytest_asyncio
from cryptography.fernet import Fernet
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.ai import gateway
from app.ai.claude_backend import ClaudeBackend
from app.ai.fake_backend import FakeBackend
from app.ai.gateway import (
    FixedBackends,
    ModelBackend,
    SettingsBackends,
    get_backend,
    make_backends,
)
from app.ai.pricing import PRICES, estimate_usd
from app.ai.types import (
    AskRequest,
    AskResult,
    ExtractRequest,
    ExtractResult,
    MatchRequest,
    MatchResult,
)
from app.ai.unavailable import AI_NOT_AVAILABLE_CODES, UnavailableBackend
from app.ai.usage import UsageRecordingBackend, month_spend_usd
from app.auth import CurrentUser
from app.config import Settings, get_settings
from app.db import get_engine
from app.demo.pack import build_demo_truth
from app.demo.scripted import ScriptedDemoBackend
from app.notices import drafting, letters, register
from app.platform.secrets import encrypt
from app.pmo import links as links_module
from app.pmo.reasons import LinkErrorCode
from app.qa.router import get_model_backend
from app.worker.handlers import WorkerContext
from app.worker.queue import ClaimedJob, JobKind

_COLUMNS = ("model", "api_key_encrypted", "api_key_last4", "enabled", "monthly_cap_usd")
_DEMO = ("demo_tenant_id", "demo_seed_day", "demo_seed")
KEY = "sk-ant-api03-test-key-not-real-ABCD"


# --- fixtures ------------------------------------------------------------------------------


@pytest.fixture
def secrets_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("BINA_SECRETS_KEY", Fernet.generate_key().decode())
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest_asyncio.fixture
async def platform_row(owner_engine: AsyncEngine, app_engine_reset: None) -> AsyncIterator[None]:
    """Put the shared settings row back as it was after the test."""
    cols = ", ".join(_COLUMNS + _DEMO)
    async with owner_engine.connect() as conn:
        before = dict(
            (await conn.execute(text(f"select {cols} from platform_settings where id = 1")))
            .mappings()
            .one()
        )
    yield
    sets = ", ".join(f"{c} = :{c}" for c in before)
    async with owner_engine.begin() as conn:
        await conn.execute(text(f"update platform_settings set {sets} where id = 1"), before)


@pytest_asyncio.fixture
async def test_tenants(owner_engine: AsyncEngine) -> AsyncIterator[list[uuid.UUID]]:
    """Random tenant ids (ai_usage has no foreign key); their usage rows go afterwards."""
    ids = [uuid.uuid4() for _ in range(3)]
    yield ids
    async with owner_engine.begin() as conn:
        await conn.execute(text("delete from ai_usage where tenant_id = any(:ids)"), {"ids": ids})


async def _set(owner_engine: AsyncEngine, **values: Any) -> None:
    sets = ", ".join(f"{c} = :{c}" for c in values)
    async with owner_engine.begin() as conn:
        await conn.execute(text(f"update platform_settings set {sets} where id = 1"), values)


async def _spend() -> Decimal:
    async with AsyncSession(get_engine()) as session, session.begin():
        return await month_spend_usd(session)


async def _usage(owner_engine: AsyncEngine, tenant: uuid.UUID) -> list[Any]:
    async with owner_engine.connect() as conn:
        return list(
            (
                await conn.execute(
                    text(
                        "select task, model, input_tokens, output_tokens, usd_estimate "
                        "from ai_usage where tenant_id = :t order by id"
                    ),
                    {"t": tenant},
                )
            ).all()
        )


def _ask() -> AskRequest:
    return AskRequest(question="q", documents=[], instructions="i", task="ask_document")


def _extract() -> ExtractRequest:
    return ExtractRequest(task="contract_register", documents=[], instructions="i")


def _match() -> MatchRequest:
    return MatchRequest(task="pmo_link_match", left=[], right=[], instructions="i")


@dataclass
class Billed:
    """A stand-in for Claude: answers every call with the given model and tokens."""

    model: str = "claude-opus-5-5"
    input_tokens: int = 250_000  # $1.00 at Opus prices
    output_tokens: int = 0
    calls: list[str] = field(default_factory=list)

    async def ask(self, req: AskRequest) -> AskResult:
        self.calls.append(req.task)
        return AskResult("answered", [], self.model, self.input_tokens, self.output_tokens)

    async def extract(self, req: ExtractRequest) -> ExtractResult:
        self.calls.append(req.task)
        return ExtractResult("done", [], 0, self.model, self.input_tokens, self.output_tokens)

    async def match(self, req: MatchRequest) -> MatchResult:
        self.calls.append(req.task)
        return MatchResult("done", [], self.model, self.input_tokens, self.output_tokens)


# --- choosing the backend ------------------------------------------------------------------


@pytest.mark.usefixtures("platform_row", "secrets_key")
async def test_customer_tenant_without_key_fails_closed(
    owner_engine: AsyncEngine, test_tenants: list[uuid.UUID]
) -> None:
    customer, demo = test_tenants[0], test_tenants[1]
    await _set(
        owner_engine,
        api_key_encrypted=None,
        api_key_last4=None,
        enabled=True,
        demo_tenant_id=demo,
    )
    backends = SettingsBackends()
    try:
        backend = await backends.for_tenant(customer)
        assert isinstance(backend, UnavailableBackend)
        assert not isinstance(backend, FakeBackend)
        ask = await backend.ask(_ask())
        extract = await backend.extract(_extract())
        match = await backend.match(_match())
        assert (ask.status, ask.error_code, ask.parts) == ("error", "no_ai_key", [])
        assert (extract.status, extract.error_code, extract.records) == ("error", "no_ai_key", [])
        assert (match.status, match.error_code, match.pairs) == ("error", "no_ai_key", [])

        # a key that is switched off fails closed too, with its own code
        await _set(
            owner_engine, api_key_encrypted=encrypt(KEY), api_key_last4="ABCD", enabled=False
        )
        off = await (await backends.for_tenant(customer)).extract(_extract())
        assert (off.status, off.error_code) == ("error", "ai_off")
    finally:
        await backends.aclose()
    assert await _usage(owner_engine, customer) == []  # nothing was called, nothing billed


@pytest.mark.usefixtures("platform_row", "secrets_key")
async def test_demo_tenant_gets_demo_backend(
    owner_engine: AsyncEngine, test_tenants: list[uuid.UUID]
) -> None:
    demo, customer = test_tenants[0], test_tenants[1]
    await _set(owner_engine, demo_tenant_id=demo, api_key_encrypted=None, enabled=False)
    built = FakeBackend()
    seen: list[tuple[Any, Any]] = []

    def factory(seed_day: Any, seed: Any) -> ModelBackend:
        seen.append((seed_day, seed))
        return built

    backends = SettingsBackends(demo_backend_factory=factory)
    try:
        assert await backends.for_tenant(demo) is built  # no key needed for the demo company
        assert len(seen) == 1
        assert isinstance(await backends.for_tenant(customer), UnavailableBackend)
    finally:
        await backends.aclose()


@pytest.mark.usefixtures("platform_row", "secrets_key")
async def test_backend_for_demo_is_scripted(
    owner_engine: AsyncEngine, test_tenants: list[uuid.UUID]
) -> None:
    """By default the demo company gets the scripted demo backend, its truth rebuilt from the
    seed's day and number, even with a key set; it never answers "Fake"."""
    demo = test_tenants[0]
    seed_day = date(2026, 11, 26)
    await _set(
        owner_engine,
        demo_tenant_id=demo,
        demo_seed_day=seed_day,
        demo_seed=7,
        api_key_encrypted=encrypt(KEY),
        api_key_last4="ABCD",
        enabled=True,
    )
    backends = SettingsBackends()
    try:
        backend = await backends.for_tenant(demo)
        assert isinstance(backend, ScriptedDemoBackend)
        assert backend.truth == build_demo_truth(seed_day, 7)
        answer = await backend.ask(AskRequest("Any delay?", [], ""))
        assert "Fake" not in answer.parts[0].text
    finally:
        await backends.aclose()


@pytest.mark.usefixtures("platform_row", "secrets_key")
async def test_customer_with_key_under_cap_gets_claude(
    owner_engine: AsyncEngine, test_tenants: list[uuid.UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    customer = test_tenants[0]
    cap = (await _spend()) + Decimal(10)
    await _set(
        owner_engine,
        api_key_encrypted=encrypt(KEY),
        api_key_last4="ABCD",
        enabled=True,
        model="claude-sonnet-5-5",
        monthly_cap_usd=cap,
        demo_tenant_id=None,
    )
    closed: list[str] = []

    async def close(self: ClaudeBackend) -> None:
        closed.append(self._model)

    monkeypatch.setattr(ClaudeBackend, "aclose", close)
    backends = SettingsBackends()
    try:
        backend = await backends.for_tenant(customer)
        assert isinstance(backend, UsageRecordingBackend)
        assert backend.tenant_id == customer
        claude = backend.inner
        assert isinstance(claude, ClaudeBackend)
        assert claude._model == "claude-sonnet-5-5"
        again = await backends.for_tenant(customer)
        assert isinstance(again, UsageRecordingBackend)
        assert again.inner is claude  # one client per key and model, not one per job
        assert closed == []

        await _set(owner_engine, model="claude-haiku-5-5")
        changed = await backends.for_tenant(customer)
        assert isinstance(changed, UsageRecordingBackend)
        assert changed.inner is not claude
        assert closed == ["claude-sonnet-5-5"]  # the old client is closed on change

        # at the cap, the next job gets no Claude at all
        await _set(owner_engine, monthly_cap_usd=0)
        capped = await backends.for_tenant(customer)
        assert isinstance(capped, UnavailableBackend)
        assert (await capped.match(_match())).error_code == "spend_cap_reached"
    finally:
        await backends.aclose()
    assert closed == ["claude-sonnet-5-5", "claude-haiku-5-5"]  # and at shutdown


@pytest.mark.usefixtures("platform_row", "secrets_key")
async def test_cap_stops_next_call(
    owner_engine: AsyncEngine, test_tenants: list[uuid.UUID]
) -> None:
    customer = test_tenants[0]
    # each call costs $1.00: the 2nd reaches the cap and is still recorded; the 3rd never starts
    await _set(
        owner_engine,
        api_key_encrypted=encrypt(KEY),
        enabled=True,
        monthly_cap_usd=(await _spend()) + Decimal("1.50"),
    )
    claude = Billed()
    backend = UsageRecordingBackend(claude, customer)

    first = await backend.match(_match())
    second = await backend.extract(_extract())
    third = await backend.ask(_ask())
    fourth = await backend.match(_match())

    assert (first.status, second.status) == ("done", "done")
    assert (third.status, third.error_code) == ("error", "spend_cap_reached")
    assert (fourth.status, fourth.error_code) == ("error", "spend_cap_reached")
    assert claude.calls == ["pmo_link_match", "contract_register"]  # the 3rd never reached it
    assert [row.usd_estimate for row in await _usage(owner_engine, customer)] == [
        Decimal(1),
        Decimal(1),
    ]


@pytest.mark.usefixtures("platform_row", "secrets_key")
@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"enabled": False}, "ai_off"),
        ({"api_key_encrypted": None, "api_key_last4": None}, "no_ai_key"),
    ],
    ids=["switched_off", "key_cleared"],
)
async def test_owner_stops_ai_in_the_middle_of_a_job(
    owner_engine: AsyncEngine,
    test_tenants: list[uuid.UUID],
    change: dict[str, Any],
    code: str,
) -> None:
    """A multi-call job holds one backend for all its calls (the links job makes up to 40). When
    the owner switches the AI off, or clears the key, while the job runs, the next call is
    refused with that code and never reaches Claude."""
    customer = test_tenants[0]
    await _set(
        owner_engine,
        api_key_encrypted=encrypt(KEY),
        api_key_last4="ABCD",
        enabled=True,
        monthly_cap_usd=(await _spend()) + Decimal(1000),
    )
    claude = Billed()
    backend = UsageRecordingBackend(claude, customer)

    first = await backend.match(_match())
    second = await backend.match(_match())
    await _set(owner_engine, **change)  # the owner acts in the console between two calls
    third = await backend.match(_match())
    fourth = await backend.extract(_extract())
    fifth = await backend.ask(_ask())

    assert (first.status, second.status) == ("done", "done")
    assert (third.status, third.error_code) == ("error", code)
    assert (fourth.status, fourth.error_code) == ("error", code)
    assert (fifth.status, fifth.error_code) == ("error", code)
    assert claude.calls == ["pmo_link_match", "pmo_link_match"]  # nothing after the change
    assert len(await _usage(owner_engine, customer)) == 2


@pytest.mark.usefixtures("platform_row", "secrets_key")
async def test_usage_recorded_per_call_with_estimate(
    owner_engine: AsyncEngine, test_tenants: list[uuid.UUID]
) -> None:
    customer = test_tenants[0]
    await _set(
        owner_engine,
        api_key_encrypted=encrypt(KEY),
        enabled=True,
        monthly_cap_usd=(await _spend()) + Decimal(1000),
    )
    # the fallback model answered: the estimate uses the model the result names
    claude = Billed(model="claude-haiku-5-5", input_tokens=1200, output_tokens=300)
    backend = UsageRecordingBackend(claude, customer)

    await backend.ask(_ask())
    await backend.extract(_extract())
    await backend.match(_match())

    expected = estimate_usd("claude-haiku-5-5", 1200, 300)
    assert expected == Decimal("0.00027")
    assert await _usage(owner_engine, customer) == [
        ("ask_document", "claude-haiku-5-5", 1200, 300, expected),
        ("contract_register", "claude-haiku-5-5", 1200, 300, expected),
        ("pmo_link_match", "claude-haiku-5-5", 1200, 300, expected),
    ]


def test_prices_and_estimates() -> None:
    assert PRICES["claude-opus-5-5"] == (Decimal(4), Decimal(20))
    assert PRICES["claude-sonnet-5-5"] == (Decimal(2), Decimal(10))
    assert estimate_usd("claude-opus-5-5", 1_000_000, 1_000_000) == Decimal(24)
    assert estimate_usd("claude-sonnet-5-5", 500_000, 100_000) == Decimal(2)
    # Haiku 5.5 is tiered by prompt size: above 100K input tokens the whole call costs more
    assert estimate_usd("claude-haiku-5-5", 100_000, 10_000) == Decimal("0.015")
    assert estimate_usd("claude-haiku-5-5", 100_001, 10_000) == Decimal("0.0750005")
    # a dated model id prices as its family; an unknown model at the highest price
    assert estimate_usd("claude-sonnet-5-5-20261101", 1_000_000, 0) == Decimal(2)
    assert estimate_usd("some-new-model", 1_000_000, 1_000_000) == Decimal(24)
    assert estimate_usd("fake", 0, 0) == Decimal(0)


def _settings(backend: str, key: str = "key") -> Settings:
    return Settings(
        database_url="postgresql://x",
        s3_access_key="a",
        s3_secret_key=SecretStr("s"),
        anthropic_api_key=SecretStr(key),
        ai_backend=backend,  # type: ignore[arg-type]
        edition="saas",
    )


async def test_claude_and_fake_modes_unchanged() -> None:
    a, b = uuid.uuid4(), uuid.uuid4()
    fake = make_backends(_settings("fake"))
    assert isinstance(fake, FixedBackends)
    fake_backend = await fake.for_tenant(a)
    assert type(fake_backend) is FakeBackend  # not wrapped: nothing recorded, no cap
    assert await fake.for_tenant(b) is fake_backend

    claude = make_backends(_settings("claude"))
    try:
        claude_backend = await claude.for_tenant(a)
        assert type(claude_backend) is ClaudeBackend
        assert await claude.for_tenant(b) is claude_backend  # one process-wide backend
    finally:
        await claude.aclose()

    assert isinstance(get_backend(_settings("fake")), FakeBackend)
    assert isinstance(get_backend(_settings("claude")), ClaudeBackend)
    # "settings" needs no environment key: the key lives in platform_settings
    settings_mode = make_backends(_settings("settings", key=""))
    assert isinstance(settings_mode, SettingsBackends)
    with pytest.raises(ValueError, match="settings"):
        get_backend(_settings("settings", key=""))


# --- every call site asks for the job's tenant ---------------------------------------------


class SpyBackends:
    """Records the tenant each backend was asked for and hands out one FakeBackend."""

    def __init__(self) -> None:
        self.tenants: list[uuid.UUID] = []
        self.backend = FakeBackend()

    async def for_tenant(self, tenant_id: uuid.UUID) -> ModelBackend:
        self.tenants.append(tenant_id)
        return self.backend

    async def aclose(self) -> None: ...


class _Store:
    async def get(self, key: str) -> bytes:
        return b"%PDF-1.4"


def _ctx(spy: SpyBackends) -> WorkerContext:
    return WorkerContext(
        store=_Store(),  # type: ignore[arg-type]
        backends=spy,
        directory=None,  # type: ignore[arg-type]
        mailer=None,  # type: ignore[arg-type]
    )


def _job(kind: JobKind) -> ClaimedJob:
    return ClaimedJob(uuid.uuid4(), uuid.uuid4(), kind, uuid.uuid4(), 1)


async def _nothing(*args: object, **kwargs: object) -> None:
    return None


async def test_each_call_site_uses_job_tenant_register(monkeypatch: pytest.MonkeyPatch) -> None:
    spy, job = SpyBackends(), _job("extract_register")
    stored: list[ExtractResult] = []

    async def load(job: ClaimedJob) -> Any:
        return SimpleNamespace(sources=[])

    async def store(job: ClaimedJob, loaded: Any, result: ExtractResult) -> None:
        stored.append(result)

    monkeypatch.setattr(register, "_load", load)
    monkeypatch.setattr(register, "build_request", lambda loaded, docs: _extract())
    monkeypatch.setattr(register, "_store", store)

    await register.extract_register(job, _ctx(spy))

    assert spy.tenants == [job.tenant_id]
    assert len(spy.backend.extract_requests) == 1 and len(stored) == 1


async def test_each_call_site_uses_job_tenant_letters(monkeypatch: pytest.MonkeyPatch) -> None:
    spy, job = SpyBackends(), _job("read_letter")

    async def load(job: ClaimedJob) -> Any:
        return SimpleNamespace(storage_key="k")

    monkeypatch.setattr(letters, "_load", load)
    monkeypatch.setattr(letters, "build_request", lambda loaded, pdf: _extract())
    monkeypatch.setattr(letters, "_store", _nothing)

    await letters.read_letter(job, _ctx(spy))

    assert spy.tenants == [job.tenant_id]
    assert len(spy.backend.extract_requests) == 1


async def test_each_call_site_uses_job_tenant_drafting(monkeypatch: pytest.MonkeyPatch) -> None:
    spy, job = SpyBackends(), _job("draft_letter")
    loaded = SimpleNamespace(
        language="en", duty=None, event=None, clock=None, manual=False, role="contractor"
    )

    async def load(job: ClaimedJob) -> Any:
        return loaded

    async def excerpts(ctx: object, loaded: object) -> list[Any]:
        return []

    monkeypatch.setattr(drafting, "_load", load)
    monkeypatch.setattr(drafting, "_excerpts", excerpts)
    monkeypatch.setattr(drafting, "required_roles", lambda manual: set())
    monkeypatch.setattr(drafting, "draft_instructions", lambda *a, **k: "i")
    monkeypatch.setattr(drafting, "_store", _nothing)

    await drafting.draft_letter(job, _ctx(spy))

    assert spy.tenants == [job.tenant_id]
    assert len(spy.backend.extract_requests) == 1


async def test_each_call_site_uses_job_tenant_links(monkeypatch: pytest.MonkeyPatch) -> None:
    spy, job = SpyBackends(), _job("pmo_propose_links")
    used: list[ModelBackend] = []

    async def propose(job: ClaimedJob, backend: ModelBackend) -> None:
        used.append(backend)

    monkeypatch.setattr(links_module, "_propose", propose)

    await links_module.propose_links_job(job, _ctx(spy))

    assert spy.tenants == [job.tenant_id]
    assert used == [spy.backend]


async def test_each_call_site_uses_job_tenant_qa() -> None:
    spy = SpyBackends()
    user = CurrentUser(user_id="u", tenant_id=uuid.uuid4(), email="u@t.test", roles=frozenset())
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(backends=spy)))

    backend = await get_model_backend(request, user)  # type: ignore[arg-type]

    assert spy.tenants == [user.tenant_id]
    assert backend is spy.backend


def test_gateway_module_keeps_get_backend_for_evals() -> None:
    assert gateway.get_backend is get_backend


def test_unavailable_codes_are_the_links_job_ending_codes() -> None:
    assert set(get_args(LinkErrorCode)) == AI_NOT_AVAILABLE_CODES
    assert links_module.LINK_ERROR_CODES == AI_NOT_AVAILABLE_CODES
    with pytest.raises(ValueError):
        UnavailableBackend("ai_unavailable")  # the transient code is not a set-up code
