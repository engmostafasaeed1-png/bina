"""Web research (``ModelBackend.research``): Claude's web search, the providers that cannot
search, routing and usage, and the canned signals of the fake and demo backends.

Claude's client is a stub (no network); routing uses this package's router stubs and real rows.
"""

import uuid
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import anthropic
import httpx
import httpx2
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from app.ai.claude_backend import MAX_PAUSE_CONTINUATIONS, WEB_SEARCH_TOOL, ClaudeBackend
from app.ai.fake_backend import FakeBackend
from app.ai.openai_backend import OpenAICompatibleBackend
from app.ai.pricing import WEB_SEARCH_USD, claude_default_prices, estimate_usd
from app.ai.types import AskRequest, ResearchRequest, ResearchResult, WebCitation
from app.ai.unavailable import AI_OFF, UnavailableBackend
from app.ai.usage import UsageRecordingBackend
from app.demo.scripted import DEMO_SIGNALS, demo_backend
from app.tenders.prompts import MARKET_SIGNALS_TASK
from tests.ai.test_router import (
    Stub,
    Stubs,
    _provider,
    _result,
    _route,
    _router,
    _usage,
    platform_row,
    routing,
    secrets_key,
    tenant,
)

__all__ = ["platform_row", "routing", "secrets_key", "tenant"]

MODEL = "claude-opus-5-5"


def _request(max_searches: int = 8) -> ResearchRequest:
    return ResearchRequest(
        task=MARKET_SIGNALS_TASK,
        question="Current Saudi prices: ready-mix concrete, rebar.",
        instructions="Write each price in the @@record … @@end format.",
        max_searches=max_searches,
    )


# --- Claude ----------------------------------------------------------------------------------


def _message(
    content: list[Any], stop_reason: str = "end_turn", tokens: tuple[int, int] = (11, 7)
) -> SimpleNamespace:
    return SimpleNamespace(
        content=content,
        stop_reason=stop_reason,
        model=MODEL,
        usage=SimpleNamespace(input_tokens=tokens[0], output_tokens=tokens[1]),
    )


def _text(text: str, citations: list[Any] | None = None) -> SimpleNamespace:
    return SimpleNamespace(type="text", text=text, citations=citations)


def _web(url: str, title: str | None = "Prices", cited: str = "SAR 260 per m3") -> SimpleNamespace:
    """A citation shaped as the SDK's ``BetaCitationsWebSearchResultLocation``."""
    return SimpleNamespace(
        type="web_search_result_location",
        url=url,
        title=title,
        cited_text=cited,
        encrypted_index="enc",
    )


def _search_blocks() -> list[SimpleNamespace]:
    return [
        SimpleNamespace(type="server_tool_use", id="srv1", name="web_search", input={"query": "q"}),
        SimpleNamespace(type="web_search_tool_result", tool_use_id="srv1", content=[]),
    ]


class _Stream:
    def __init__(self, message: SimpleNamespace | Exception) -> None:
        self._message = message

    async def __aenter__(self) -> "_Stream":
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def get_final_message(self) -> SimpleNamespace:
        if isinstance(self._message, Exception):
            raise self._message
        return self._message


class _StubClient:
    """Answers each call with the next of ``replies``; records every call's arguments."""

    replies: list[SimpleNamespace | Exception] = []
    calls: list[dict[str, Any]] = []

    def __init__(self, **_: Any) -> None:
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self._stream))

    def _stream(self, **kwargs: Any) -> _Stream:
        # a copy of the messages: the backend builds a new list for each call
        type(self).calls.append({**kwargs, "messages": list(kwargs["messages"])})
        return _Stream(type(self).replies.pop(0))


@pytest.fixture
def stub(monkeypatch: pytest.MonkeyPatch) -> type[_StubClient]:
    monkeypatch.setattr(anthropic, "AsyncAnthropic", _StubClient)
    _StubClient.replies = []
    _StubClient.calls = []
    return _StubClient


async def test_claude_research_sends_the_web_search_tool(stub: type[_StubClient]) -> None:
    stub.replies = [_message([_text("Nothing found.")])]

    await ClaudeBackend(api_key="k").research(_request(max_searches=5))

    (call,) = stub.calls
    assert call["tools"] == [{"type": WEB_SEARCH_TOOL, "name": "web_search", "max_uses": 5}]
    assert call["system"] == "Write each price in the @@record … @@end format."
    # the question only: no document goes with a research call
    assert call["messages"] == [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "Current Saudi prices: ready-mix concrete, rebar."}
            ],
        }
    ]


async def test_ask_sends_no_tools(stub: type[_StubClient]) -> None:
    stub.replies = [_message([_text("Yes.")])]
    await ClaudeBackend(api_key="k").ask(AskRequest(question="q", documents=[], instructions="i"))
    assert "tools" not in stub.calls[0]


async def test_claude_web_citations_become_records_and_uncited_records_are_dropped(
    stub: type[_StubClient],
) -> None:
    concrete = _web("https://example.com/concrete", "Concrete prices", "C35 at SAR 260 per m3")
    stub.replies = [
        _message(
            [
                _text("I will search for current prices."),
                *_search_blocks(),
                _text("@@record\nmaterial: Ready-mix concrete C35\nprice_text: "),
                _text("SAR 260 per m3", [concrete]),
                _text("\n@@end\n"),
                # backed only by a page citation and a citation without an http(s) address
                _text(
                    "@@record\nmaterial: Rebar\nprice_text: SAR 2,700 per tonne\n@@end\n",
                    [
                        SimpleNamespace(type="page_location", cited_text="x"),
                        _web("javascript:alert(1)"),
                    ],
                ),
                _text("@@record\nmaterial: Cement\nprice_text: SAR 15 per bag\n"),
                _text("@@end", [_web("https://example.com/cement", None, "SAR 15 a bag")]),
            ]
        )
    ]

    result = await ClaudeBackend(api_key="k").research(_request())

    assert result.status == "done"
    assert (result.model, result.input_tokens, result.output_tokens) == (MODEL, 11, 7)
    assert [r.fields for r in result.records] == [
        {"material": "Ready-mix concrete C35", "price_text": "SAR 260 per m3"},
        {"material": "Cement", "price_text": "SAR 15 per bag"},
    ]
    assert [r.citations for r in result.records] == [
        [WebCitation("https://example.com/concrete", "Concrete prices", "C35 at SAR 260 per m3")],
        [WebCitation("https://example.com/cement", "", "SAR 15 a bag")],
    ]


async def test_paused_turn_is_continued_with_the_content_so_far(stub: type[_StubClient]) -> None:
    first = [_text("Searching."), *_search_blocks()]
    cite = _web("https://example.com/rebar", "Steel", "rebar SAR 2,700")
    stub.replies = [
        _message(first, "pause_turn", (100, 10)),
        _message(
            [_text("@@record\nmaterial: Rebar\nprice_text: SAR 2,700 per tonne\n@@end", [cite])],
            tokens=(150, 20),
        ),
    ]

    result = await ClaudeBackend(api_key="k").research(_request())

    assert len(stub.calls) == 2
    second = stub.calls[1]["messages"]
    assert second[0] == stub.calls[0]["messages"][0]
    assert second[1] == {"role": "assistant", "content": first}
    assert result.status == "done"
    assert (result.input_tokens, result.output_tokens) == (250, 30)
    assert [r.fields["material"] for r in result.records] == ["Rebar"]


async def test_turn_paused_too_often_is_cut_off_with_the_tokens_spent(
    stub: type[_StubClient],
) -> None:
    stub.replies = [
        _message([_text(f"part {n}")], "pause_turn", (10, 1))
        for n in range(MAX_PAUSE_CONTINUATIONS + 1)
    ]

    result = await ClaudeBackend(api_key="k").research(_request())

    assert len(stub.calls) == MAX_PAUSE_CONTINUATIONS + 1
    # each continuation carries every part so far
    assert [len(c["messages"][-1]["content"]) for c in stub.calls[1:]] == [1, 2, 3]
    assert result.status == "error"
    assert result.error_code == "answer_cut_off"
    assert result.records == []
    n = MAX_PAUSE_CONTINUATIONS + 1
    assert (result.input_tokens, result.output_tokens) == (10 * n, n)


async def test_failure_during_a_continuation_keeps_the_tokens_spent(
    stub: type[_StubClient],
) -> None:
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    stub.replies = [
        _message([_text("Searching.")], "pause_turn", (40, 4)),
        anthropic.APIConnectionError(request=request),
    ]

    result = await ClaudeBackend(api_key="k").research(_request())

    assert (result.status, result.error_code, result.retryable) == ("error", "ai_unavailable", True)
    assert (result.model, result.input_tokens, result.output_tokens) == (MODEL, 40, 4)


async def test_claude_research_refusal(stub: type[_StubClient]) -> None:
    stub.replies = [_message([], "refusal")]
    result = await ClaudeBackend(api_key="k").research(_request())
    assert (result.status, result.records) == ("refused", [])


# --- providers that cannot search ------------------------------------------------------------


async def test_openai_compatible_research_is_not_supported_and_sends_nothing() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise AssertionError("research must not call the provider")

    backend = OpenAICompatibleBackend(
        base_url="http://localhost:11434/v1",
        api_key="k",
        model="m",
        context_tokens=100_000,
        transport=httpx.MockTransport(refuse),
    )
    try:
        result = await backend.research(_request())
    finally:
        await backend.aclose()
    assert result == ResearchResult("error", [], "m", 0, 0, error_code="not_supported")


async def test_unavailable_backend_fails_research_with_its_code() -> None:
    result = await UnavailableBackend(AI_OFF).research(_request())
    assert (result.status, result.error_code, result.records) == ("error", AI_OFF, [])


# --- fake and demo ---------------------------------------------------------------------------


async def test_fake_backend_returns_canned_cited_signals() -> None:
    fake = FakeBackend()
    result = await fake.research(_request())
    assert fake.research_requests == [_request()]
    assert result.status == "done"
    assert (result.input_tokens, result.output_tokens) == (0, 0)
    assert len(result.records) >= 1
    for record in result.records:
        assert set(record.fields) == {"material", "price_text"}
        assert record.citations and record.citations[0].url.startswith("https://example.com/")

    scripted = ResearchResult("error", [], "fake", 0, 0, error_code="not_supported")
    assert (
        await FakeBackend(research_script={MARKET_SIGNALS_TASK: scripted}).research(_request())
        is scripted
    )


async def test_scripted_demo_returns_the_demo_signals() -> None:
    backend = demo_backend(date(2026, 11, 1), None)
    result = await backend.research(_request())
    assert result.status == "done"
    assert (result.model, result.input_tokens, result.output_tokens) == ("scripted-demo", 0, 0)
    assert [r.fields["material"] for r in result.records] == [s[0] for s in DEMO_SIGNALS]
    assert all(r.citations[0].url.startswith("https://example.com/demo/") for r in result.records)

    other = await backend.research(ResearchRequest(task="other", question="q", instructions="i"))
    assert (other.status, other.records) == ("done", [])


# --- routing and usage -----------------------------------------------------------------------


@pytest.mark.usefixtures("app_engine_reset", "secrets_key", "platform_row", "routing")
async def test_routed_research_is_recorded_under_the_analysis_job(
    owner_engine: AsyncEngine, tenant: uuid.UUID
) -> None:
    claude = await _provider(owner_engine, kind="claude", model="claude-opus-5-5")
    await _route(owner_engine, "analysis", claude)
    stubs = Stubs()
    stubs.add(claude, Stub(model="claude-opus-5-5"))

    result = await _router(tenant, stubs).research(_request())

    assert stubs.called() == {claude.name: [MARKET_SIGNALS_TASK]}
    assert (result.status, result.provider) == ("done", claude.name)
    rows = await _usage(owner_engine, tenant)
    assert [
        (r.provider, r.job, r.task, r.input_tokens, r.output_tokens, r.outcome) for r in rows
    ] == [(claude.name, "analysis", MARKET_SIGNALS_TASK, 100, 20, "answered")]


@pytest.mark.usefixtures("app_engine_reset", "secrets_key", "platform_row", "routing")
async def test_not_supported_goes_to_claude_and_only_claude_is_recorded(
    owner_engine: AsyncEngine, tenant: uuid.UUID
) -> None:
    openai = await _provider(owner_engine)
    claude = await _provider(owner_engine, kind="claude", model="claude-opus-5-5")
    await _result(owner_engine, openai, "reading")  # the analysis gate
    await _route(owner_engine, "analysis", openai, claude)
    stubs = Stubs()
    not_supported = ResearchResult("error", [], "m1", 0, 0, error_code="not_supported")
    stubs.add(openai, Stub(research_result=not_supported))
    stubs.add(claude, Stub(model="claude-opus-5-5"))

    result = await _router(tenant, stubs).research(_request())

    assert (result.status, result.provider) == ("done", claude.name)
    assert stubs.called() == {
        openai.name: [MARKET_SIGNALS_TASK],
        claude.name: [MARKET_SIGNALS_TASK],
    }
    # the OpenAI-compatible check sent nothing: only Claude's call is recorded
    assert [r.provider for r in await _usage(owner_engine, tenant)] == [claude.name]


@pytest.mark.usefixtures("app_engine_reset", "secrets_key", "platform_row", "routing")
async def test_not_supported_without_claude_is_final_and_not_recorded(
    owner_engine: AsyncEngine, tenant: uuid.UUID
) -> None:
    openai = await _provider(owner_engine)
    other = await _provider(owner_engine)
    for p in (openai, other):
        await _result(owner_engine, p, "reading")  # the analysis gate
    await _route(owner_engine, "analysis", openai, other)
    stubs = Stubs()
    not_supported = ResearchResult("error", [], "m1", 0, 0, error_code="not_supported")
    stubs.add(openai, Stub(research_result=not_supported))
    stubs.add(other)

    result = await _router(tenant, stubs).research(_request())

    assert (result.status, result.error_code, result.provider) == (
        "error",
        "not_supported",
        openai.name,
    )
    assert stubs.called() == {openai.name: [MARKET_SIGNALS_TASK]}  # no fallback
    assert await _usage(owner_engine, tenant) == []  # nothing was sent


@pytest.mark.usefixtures("app_engine_reset", "secrets_key", "platform_row", "routing")
async def test_claude_mode_records_research(owner_engine: AsyncEngine, tenant: uuid.UUID) -> None:
    inner = Stub(model="claude-sonnet-5-5")

    result = await UsageRecordingBackend(inner, tenant).research(_request())

    assert result.provider == "Claude"
    price_in, price_out = claude_default_prices("claude-sonnet-5-5")
    assert await _usage(owner_engine, tenant) == [
        (
            "Claude",
            "analysis",
            MARKET_SIGNALS_TASK,
            "claude-sonnet-5-5",
            100,
            20,
            estimate_usd(price_in, price_out, 100, 20),
            "answered",
        )
    ]


# --- web search fees -------------------------------------------------------------------------


async def test_claude_reports_its_web_searches_and_uncited_records(
    stub: type[_StubClient],
) -> None:
    cite = _web("https://example.com/rebar", "Steel", "rebar SAR 2,700")
    reported = _message(
        [
            *_search_blocks(),
            _text("@@record\nmaterial: Rebar\nprice_text: SAR 2,700\n@@end", [cite]),
            _text("@@record\nmaterial: Cement\nprice_text: SAR 15\n@@end"),
        ]
    )
    # the API's own count wins over the blocks when it is reported
    reported.usage.server_tool_use = SimpleNamespace(web_search_requests=3, web_fetch_requests=0)
    stub.replies = [reported]
    result = await ClaudeBackend(api_key="k").research(_request())
    assert (result.searches, result.uncited_count, len(result.records)) == (3, 1, 1)

    # without it, the web_search blocks are counted, over every part of a continued turn
    stub.replies = [
        _message([*_search_blocks(), *_search_blocks()], "pause_turn"),
        _message([*_search_blocks(), _text("Nothing found.")]),
    ]
    result = await ClaudeBackend(api_key="k").research(_request())
    assert (result.status, result.searches, result.uncited_count) == ("done", 3, 0)

    # a failure after searches keeps them (they are billed)
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    stub.replies = [
        _message([*_search_blocks()], "pause_turn"),
        anthropic.APIConnectionError(request=request),
    ]
    result = await ClaudeBackend(api_key="k").research(_request())
    assert (result.status, result.searches) == ("error", 1)


def test_web_searches_are_priced_on_top_of_tokens() -> None:
    assert WEB_SEARCH_USD == Decimal("0.01")
    tokens = estimate_usd(Decimal(4), Decimal(20), 1_000_000, 0)
    assert estimate_usd(Decimal(4), Decimal(20), 1_000_000, 0, 5) == tokens + Decimal("0.05")
    assert estimate_usd(Decimal(0), Decimal(0), 0, 0, 3) == Decimal("0.03")  # even a free model


@pytest.mark.usefixtures("app_engine_reset", "secrets_key", "platform_row", "routing")
async def test_web_searches_count_toward_the_spend(
    owner_engine: AsyncEngine, tenant: uuid.UUID
) -> None:
    searched = ResearchResult("done", [], "claude-sonnet-5-5", 100, 20, searches=4)

    await UsageRecordingBackend(Stub(research_result=searched), tenant).research(_request())

    price_in, price_out = claude_default_prices("claude-sonnet-5-5")
    ((*_, usd, _outcome),) = await _usage(owner_engine, tenant)
    assert usd == estimate_usd(price_in, price_out, 100, 20) + 4 * WEB_SEARCH_USD

    claude = await _provider(owner_engine, kind="claude", model="claude-opus-5-5")
    await _route(owner_engine, "analysis", claude)
    stubs = Stubs()
    stubs.add(claude, Stub(research_result=searched))
    await _router(tenant, stubs).research(_request())
    routed = (await _usage(owner_engine, tenant))[-1]
    assert routed.usd_estimate == (
        estimate_usd(Decimal(1), Decimal(2), 100, 20) + 4 * WEB_SEARCH_USD  # its row's prices
    )
