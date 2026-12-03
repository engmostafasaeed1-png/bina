# ruff: noqa: F811  (fixtures imported from test_router are taken as arguments by name)
"""``converse`` on the OpenAI-compatible connector, through the router, and the tools check.

The connector talks to ``httpx.MockTransport`` (streamed SSE bodies written here). The router
tests reuse ``test_router``'s rows and fixtures (providers named ``t5-...``, removed with their
results and the routing put back) with stub backends; usage rows are deleted by this file's
random tenant ids. The tools check runs on scripted backends. No test calls a real provider.
"""

import json
import uuid
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.ai import usage as usage_module
from app.ai.cut_turn import cut_turn_tokens
from app.ai.jobs import QV_PROMPT_VERSION, TOOLS_EVAL_VERSION, eval_version
from app.ai.openai_backend import TOOLS_NOT_SUPPORTED, OpenAICompatibleBackend
from app.ai.pricing import claude_default_prices, estimate_usd
from app.ai.router import ProviderClients, RoutingBackend, has_tools_pass
from app.ai.types import (
    AskRequest,
    AskResult,
    ConverseError,
    ConverseEvent,
    ConverseMessage,
    ConverseRequest,
    ExtractRequest,
    ExtractResult,
    MatchRequest,
    MatchResult,
    ModelBackend,
    ResearchRequest,
    ResearchResult,
    SourceDocument,
    TextDelta,
    ToolCall,
    ToolCallEvent,
    ToolResult,
    ToolSpec,
    TurnEnd,
)
from app.ai.usage import UsageRecordingBackend
from app.db import get_engine
from app.platform.models import AiProvider
from evals import providers as eval_providers
from evals.tools import run as tools_run
from tests.ai.stub_provider import StubProvider, status
from tests.ai.test_router import (  # noqa: F401  (fixtures used by name)
    P,
    _pin,
    _provider,
    _result,
    _route,
    _settings,
    _spend,
    _usage,
    _usd,
    platform_row,
    routing,
    secrets_key,
    tenant,
)

URL = "http://localhost:11434/v1"
TOOL = ToolSpec("get_rate", "A rate.", {"type": "object", "properties": {"item": {}}})
# The router and tools-check tests use real platform rows (see ``test_router``).
db = pytest.mark.usefixtures("secrets_key", "app_engine_reset", "platform_row", "routing")


# --- the OpenAI-compatible connector -------------------------------------------------------


def sse(*chunks: dict[str, Any] | str, done: bool = True) -> httpx.Response:
    """A 200 SSE body: each chunk as a ``data:`` line (a str is sent as it is)."""
    lines = [f"data: {c if isinstance(c, str) else json.dumps(c)}\n\n" for c in chunks]
    if done:
        lines.append("data: [DONE]\n\n")
    return httpx.Response(
        200, content="".join(lines).encode(), headers={"content-type": "text/event-stream"}
    )


def delta(
    content: str | None = None,
    *,
    tool_calls: list[dict[str, Any]] | None = None,
    finish: str | None = None,
) -> dict[str, Any]:
    d: dict[str, Any] = {}
    if content is not None:
        d["content"] = content
    if tool_calls is not None:
        d["tool_calls"] = tool_calls
    return {"model": "m-1", "choices": [{"index": 0, "delta": d, "finish_reason": finish}]}


def usage(prompt: int = 50, completion: int = 9) -> dict[str, Any]:
    return {"choices": [], "usage": {"prompt_tokens": prompt, "completion_tokens": completion}}


def backend(provider: StubProvider, **kw: Any) -> OpenAICompatibleBackend:
    return OpenAICompatibleBackend(
        base_url=URL,
        api_key="sk-test",
        model="m-1",
        context_tokens=kw.pop("context_tokens", 100000),
        transport=provider.transport(),
        **kw,
    )


def request(**kw: Any) -> ConverseRequest:
    return ConverseRequest(
        task=kw.pop("task", "agent_turn"),
        system=kw.pop("system", "sys"),
        messages=kw.pop("messages", [ConverseMessage(role="user", text="hi")]),
        tools=kw.pop("tools", [TOOL]),
        **kw,
    )


async def events(b: ModelBackend, req: ConverseRequest | None = None) -> list[ConverseEvent]:
    return [e async for e in b.converse(req or request())]


async def test_openai_streams_text_and_assembles_tool_calls() -> None:
    stub = StubProvider(
        sse(
            delta("Let me "),
            delta("check."),
            delta(
                tool_calls=[
                    {"index": 0, "id": "call_a", "function": {"name": "get_rate", "arguments": ""}}
                ]
            ),
            delta(tool_calls=[{"index": 0, "function": {"arguments": '{"ite'}}]),
            delta(
                tool_calls=[
                    {"index": 1, "id": "call_b", "function": {"name": "get_rate", "arguments": "{"}}
                ]
            ),
            delta(tool_calls=[{"index": 0, "function": {"arguments": 'm": "C-1"}'}}]),
            delta(tool_calls=[{"index": 1, "function": {"arguments": '"item": "صب"}'}}]),
            delta(finish="tool_calls"),
            usage(50, 9),
        )
    )
    got = await events(backend(stub))

    assert got == [
        TextDelta("Let me "),
        TextDelta("check."),
        ToolCallEvent(ToolCall("call_a", "get_rate", {"item": "C-1"})),
        ToolCallEvent(ToolCall("call_b", "get_rate", {"item": "صب"})),
        TurnEnd("tool_use", 50, 9, "m-1"),
    ]


async def test_openai_request_maps_history_tools_and_streaming() -> None:
    stub = StubProvider(sse(delta("ok"), delta(finish="stop"), usage()))
    history = [
        ConverseMessage(role="user", text="rate?"),
        ConverseMessage(
            role="assistant", text="", tool_calls=[ToolCall("c1", "get_rate", {"item": "A"})]
        ),
        ConverseMessage(
            role="tool",
            tool_results=[ToolResult("c1", "12"), ToolResult("c2", "bad", is_error=True)],
        ),
        ConverseMessage(role="assistant", text=""),  # empty: left out
    ]
    doc = SourceDocument(document_id=uuid.uuid4(), title="t", pdf_bytes=b"%PDF")

    got = await events(backend(stub), request(messages=history, documents=[doc]))

    assert got[-1] == TurnEnd("end_turn", 50, 9, "m-1")
    body = stub.bodies()[0]
    assert body["stream"] is True
    assert body["stream_options"] == {"include_usage": True}
    assert body["tools"] == [
        {
            "type": "function",
            "function": {
                "name": "get_rate",
                "description": "A rate.",
                "parameters": TOOL.input_schema,
            },
        }
    ]
    assert body["messages"] == [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "rate?"},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "c1",
                    "type": "function",
                    "function": {"name": "get_rate", "arguments": '{"item": "A"}'},
                }
            ],
        },
        {"role": "tool", "tool_call_id": "c1", "content": "12"},
        {"role": "tool", "tool_call_id": "c2", "content": "Error: bad"},
    ]
    assert "%PDF" not in stub.requests[0].content.decode()  # no PDF is sent


async def test_openai_no_tools_sends_no_tools_key() -> None:
    stub = StubProvider(sse(delta("ok"), delta(finish="stop")))
    await events(backend(stub), request(tools=[]))
    assert "tools" not in stub.bodies()[0]


async def test_openai_bad_or_empty_arguments_still_make_calls() -> None:
    stub = StubProvider(
        sse(
            delta(
                tool_calls=[
                    {"index": 0, "id": "x", "function": {"name": "a", "arguments": "{oops"}}
                ]
            ),
            delta(tool_calls=[{"index": 1, "function": {"name": "b", "arguments": ""}}]),
            delta(
                tool_calls=[{"index": 2, "id": "z", "function": {"name": "c", "arguments": "[1]"}}]
            ),
            delta(finish="tool_calls"),
        )
    )
    got = await events(backend(stub))
    calls = [e.call for e in got if isinstance(e, ToolCallEvent)]
    assert [(c.name, c.input) for c in calls] == [
        ("a", {"_raw": "{oops"}),
        ("b", {}),
        ("c", {"_raw": "[1]"}),
    ]
    assert calls[1].id.startswith("call_")  # the provider gave none
    assert isinstance(got[-1], TurnEnd) and got[-1].stop_reason == "tool_use"


async def test_openai_whole_calls_without_index_are_kept_apart() -> None:
    stub = StubProvider(
        sse(
            delta(tool_calls=[{"id": "p", "function": {"name": "a", "arguments": "{}"}}]),
            delta(tool_calls=[{"id": "q", "function": {"name": "b", "arguments": '{"k": 1}'}}]),
            delta(finish="stop"),  # some providers say stop with tool calls
        )
    )
    got = await events(backend(stub))
    assert [e.call.id for e in got if isinstance(e, ToolCallEvent)] == ["p", "q"]
    assert isinstance(got[-1], TurnEnd) and got[-1].stop_reason == "tool_use"


@pytest.mark.parametrize(
    ("reply", "code", "retryable"),
    [
        (
            status(400, '{"error": {"message": "This model does not support tools"}}'),
            TOOLS_NOT_SUPPORTED,
            True,
        ),
        (status(422, "unknown field: functions"), TOOLS_NOT_SUPPORTED, True),
        (status(400, '{"error": "bad request"}'), "ai_unavailable", False),
        (status(429), "ai_unavailable", True),
        (status(503), "ai_unavailable", True),
        (status(401), "ai_unavailable", False),
        (status(413), "document_too_large", False),
        (httpx.ConnectError("refused"), "ai_unavailable", True),
    ],
)
async def test_openai_failures_before_any_event(reply: Any, code: str, retryable: bool) -> None:
    got = await events(backend(StubProvider(reply)))
    assert len(got) == 1 and isinstance(got[0], ConverseError)
    assert (got[0].code, got[0].retryable) == (code, retryable)


async def test_openai_finish_reasons() -> None:
    length = await events(
        backend(
            StubProvider(
                sse(
                    delta("cut"),
                    delta(
                        tool_calls=[
                            {"index": 0, "id": "a", "function": {"name": "a", "arguments": "{"}}
                        ]
                    ),
                    delta(finish="length"),
                    usage(5, 7),
                )
            )
        )
    )
    assert length == [TextDelta("cut"), TurnEnd("max_tokens", 5, 7, "m-1")]  # no tool call

    filtered = await events(backend(StubProvider(sse(delta(finish="content_filter"), usage(5, 1)))))
    assert filtered == [ConverseError("refused", input_tokens=5, output_tokens=1, model="m-1")]

    no_finish = await events(backend(StubProvider(sse(delta("half"), done=False))))
    assert no_finish[0] == TextDelta("half")
    last = no_finish[-1]
    assert isinstance(last, ConverseError)
    assert (last.code, last.retryable) == ("answer_cut_off", False)


async def test_openai_failure_after_text_is_never_retryable() -> None:
    async def body() -> AsyncIterator[bytes]:
        yield b'data: {"choices": [{"delta": {"content": "par"}}]}\n\n'
        raise httpx.ReadError("dropped")

    stub = StubProvider(httpx.Response(200, content=body()))
    got = await events(backend(stub))
    assert got[0] == TextDelta("par")
    last = got[-1]
    assert isinstance(last, ConverseError)
    assert (last.code, last.retryable) == ("ai_unavailable", False)

    streamed_error = await events(backend(StubProvider(sse({"error": {"message": "x"}}))))
    assert isinstance(streamed_error[0], ConverseError) and streamed_error[0].retryable


def raw_sse(*pieces: bytes) -> httpx.Response:
    """A 200 SSE body sent as the given byte pieces, exactly as split."""

    async def body() -> AsyncIterator[bytes]:
        for piece in pieces:
            yield piece

    return httpx.Response(200, content=body(), headers={"content-type": "text/event-stream"})


async def test_openai_sse_parser_handles_comments_crlf_split_lines_and_done() -> None:
    chunk = json.dumps(delta("Hello")).encode()
    stub = StubProvider(
        raw_sse(
            b": keep-alive\r\n\r\n",  # an SSE comment
            b"event: message\r\n",  # a field that is not data
            b"data: " + chunk[:7],  # one data line split across three reads
            chunk[7:20],
            chunk[20:] + b"\r\n\r\n",
            b"\r\n",  # a blank keep-alive line
            b"data:" + json.dumps(delta(" world", finish="stop")).encode() + b"\r\n\r\n",
            b"data: " + json.dumps(usage(3, 2)).encode() + b"\n\ndata: [DONE]\n\n",
            b"data: " + json.dumps(delta("after done")).encode() + b"\n\n",  # ignored
        )
    )
    got = await events(backend(stub))
    assert got == [TextDelta("Hello"), TextDelta(" world"), TurnEnd("end_turn", 3, 2, "m-1")]


async def test_openai_sse_last_line_without_newline_is_read() -> None:
    stub = StubProvider(
        raw_sse(
            b"data: " + json.dumps(delta("x")).encode() + b"\n\n",
            b"data: " + json.dumps(delta(finish="stop")).encode(),  # no newline, no [DONE]
        )
    )
    got = await events(backend(stub))
    assert got == [TextDelta("x"), TurnEnd("end_turn", 0, 0, "m-1")]


async def test_openai_too_large_is_refused_before_sending() -> None:
    stub = StubProvider()
    got = await events(backend(stub, context_tokens=10), request(system="x" * 100))
    assert got == [ConverseError("document_too_large", model="m-1")]
    assert stub.requests == []


async def test_openai_stream_over_the_size_limit_fails() -> None:
    stub = StubProvider(sse(delta("a" * 500), delta(finish="stop")))
    got = await events(backend(stub, max_response_bytes=100))
    assert isinstance(got[-1], ConverseError) and got[-1].code == "ai_unavailable"


# --- the router ----------------------------------------------------------------------------


Step = ConverseEvent | Exception | Callable[[], Awaitable[None]]


class ConverseStub:
    """A provider's backend whose turn plays ``steps``: events, an exception, or an async
    action run at that point."""

    def __init__(self, *steps: Step, model: str = "m1") -> None:
        self.steps = list(steps) or [TextDelta("hi"), TurnEnd("end_turn", 100, 20, model)]
        self.calls = 0
        self.closed_early = False

    async def converse(self, req: ConverseRequest) -> AsyncGenerator[ConverseEvent, None]:
        self.calls += 1
        try:
            for step in self.steps:
                if isinstance(step, Exception):
                    raise step
                if callable(step):
                    await step()
                    continue
                yield step
        except GeneratorExit:
            self.closed_early = True
            raise

    async def ask(self, req: AskRequest) -> AskResult:
        raise NotImplementedError

    async def extract(self, req: ExtractRequest) -> ExtractResult:
        raise NotImplementedError

    async def match(self, req: MatchRequest) -> MatchResult:
        raise NotImplementedError

    async def research(self, req: ResearchRequest) -> ResearchResult:
        raise NotImplementedError


def _router(tenant: uuid.UUID, stubs: dict[str, ConverseStub]) -> RoutingBackend:
    def build(provider: AiProvider, api_key: str | None) -> ModelBackend:
        return stubs[provider.name]

    return RoutingBackend(tenant, ProviderClients(build=build))


async def _fit(owner_engine: AsyncEngine, provider: P) -> None:
    """Passes on reading (the agent's gate job) and on the tools check."""
    await _result(owner_engine, provider, "reading")
    await _result(owner_engine, provider, "tools")


async def _turn(router: RoutingBackend, task: str = "agent_turn") -> list[ConverseEvent]:
    return [e async for e in router.converse(request(task=task))]


@db
async def test_router_turn_goes_to_primary_and_is_recorded(
    owner_engine: AsyncEngine, tenant: uuid.UUID
) -> None:
    primary = await _provider(owner_engine, price_in=3, price_out=15)
    await _fit(owner_engine, primary)
    await _route(owner_engine, "agent", primary)
    state = object()  # a provider's own content: passed on untouched
    stub = ConverseStub(
        TextDelta("a"),
        ToolCallEvent(ToolCall("c", "get_rate", {})),
        TurnEnd("tool_use", 100, 20, "m1", provider_state=state),
    )

    got = await _turn(_router(tenant, {primary.name: stub}))
    assert isinstance(got[-1], TurnEnd) and got[-1].provider_state is state

    assert got == [
        TextDelta("a"),
        ToolCallEvent(ToolCall("c", "get_rate", {})),
        TurnEnd("tool_use", 100, 20, "m1", provider=primary.name),
    ]
    rows = await _usage(owner_engine, tenant)
    assert [(r.provider, r.job, r.task, r.model, r.input_tokens, r.outcome) for r in rows] == [
        (primary.name, "agent", "agent_turn", "m1", 100, "answered")
    ]
    assert rows[0].usd_estimate == _usd(3, 15, 100, 20)


@db
@pytest.mark.parametrize("code", ["ai_unavailable", TOOLS_NOT_SUPPORTED])
async def test_router_falls_back_before_the_first_event(
    owner_engine: AsyncEngine, tenant: uuid.UUID, code: str
) -> None:
    primary = await _provider(owner_engine)
    fallback = await _provider(owner_engine, kind="claude", model="claude-x")
    await _fit(owner_engine, primary)
    await _route(owner_engine, "agent", primary, fallback)
    first = ConverseStub(ConverseError(code, retryable=True, model="m1"))
    second = ConverseStub(TextDelta("from fallback"), TurnEnd("end_turn", 7, 3, "claude-x"))

    got = await _turn(_router(tenant, {primary.name: first, fallback.name: second}))

    assert got == [
        TextDelta("from fallback"),
        TurnEnd("end_turn", 7, 3, "claude-x", provider=fallback.name),
    ]
    rows = await _usage(owner_engine, tenant)
    assert [(r.provider, r.outcome, r.input_tokens) for r in rows] == [
        (primary.name, "error", 0),  # it reached the provider: a zero-token row
        (fallback.name, "answered", 7),
    ]


@db
async def test_router_falls_back_when_the_connector_raises_before_any_event(
    owner_engine: AsyncEngine, tenant: uuid.UUID
) -> None:
    primary = await _provider(owner_engine)
    fallback = await _provider(owner_engine, kind="claude", model="claude-x")
    await _fit(owner_engine, primary)
    await _route(owner_engine, "agent", primary, fallback)
    second = ConverseStub(TurnEnd("end_turn", 1, 1, "claude-x"))

    got = await _turn(
        _router(tenant, {primary.name: ConverseStub(RuntimeError("bug")), fallback.name: second})
    )

    assert got == [TurnEnd("end_turn", 1, 1, "claude-x", provider=fallback.name)]
    rows = await _usage(owner_engine, tenant)
    assert [r.provider for r in rows] == [fallback.name]  # a raise before any event: no row


@db
async def test_router_never_switches_after_the_first_event(
    owner_engine: AsyncEngine, tenant: uuid.UUID
) -> None:
    primary = await _provider(owner_engine)
    fallback = await _provider(owner_engine, kind="claude", model="claude-x")
    await _fit(owner_engine, primary)
    await _route(owner_engine, "agent", primary, fallback)
    first = ConverseStub(
        TextDelta("partial"),
        ConverseError("ai_unavailable", retryable=True, input_tokens=40, model="m1"),
    )
    second = ConverseStub()

    got = await _turn(_router(tenant, {primary.name: first, fallback.name: second}))

    assert got == [
        TextDelta("partial"),
        ConverseError(
            "ai_unavailable", retryable=False, input_tokens=40, model="m1", provider=primary.name
        ),
    ]
    assert second.calls == 0
    rows = await _usage(owner_engine, tenant)
    assert [(r.provider, r.outcome, r.input_tokens) for r in rows] == [(primary.name, "error", 40)]


@db
async def test_router_raise_after_the_first_event_ends_the_turn_and_is_recorded(
    owner_engine: AsyncEngine, tenant: uuid.UUID
) -> None:
    primary = await _provider(owner_engine)
    fallback = await _provider(owner_engine, kind="claude", model="claude-x")
    await _fit(owner_engine, primary)
    await _route(owner_engine, "agent", primary, fallback)
    second = ConverseStub()

    got = await _turn(
        _router(
            tenant,
            {
                primary.name: ConverseStub(TextDelta("x"), RuntimeError("boom")),
                fallback.name: second,
            },
        )
    )

    # the turn reached the provider: its estimated use is counted, at the provider's prices
    tokens_in, tokens_out = cut_turn_tokens(request(), len("x"))
    assert got == [
        TextDelta("x"),
        ConverseError(
            "ai_unavailable",
            input_tokens=tokens_in,
            output_tokens=tokens_out,
            model="m1",
            provider=primary.name,
        ),
    ]
    last = got[-1]
    assert isinstance(last, ConverseError)
    assert (last.price_in_usd, last.price_out_usd) == (Decimal(1), Decimal(2))
    assert second.calls == 0
    rows = await _usage(owner_engine, tenant)
    assert [(r.provider, r.outcome, r.input_tokens, r.output_tokens) for r in rows] == [
        (primary.name, "error", tokens_in, tokens_out)
    ]


@db
async def test_router_records_a_turn_the_caller_stopped_reading(
    owner_engine: AsyncEngine, tenant: uuid.UUID
) -> None:
    primary = await _provider(owner_engine)
    await _fit(owner_engine, primary)
    await _route(owner_engine, "agent", primary)
    stub = ConverseStub(TextDelta("a"), TextDelta("b"), TurnEnd("end_turn", 9, 9, "m1"))
    stream = _router(tenant, {primary.name: stub}).converse(request())

    assert await anext(stream) == TextDelta("a")
    await stream.aclose()

    assert stub.closed_early
    # a timeout looks the same to the router: the estimate of what was sent and received
    tokens_in, tokens_out = cut_turn_tokens(request(), len("a"))
    assert tokens_in > 0
    rows = await _usage(owner_engine, tenant)
    assert [(r.provider, r.outcome, r.input_tokens, r.output_tokens) for r in rows] == [
        (primary.name, "error", tokens_in, tokens_out)
    ]
    assert rows[0].usd_estimate == estimate_usd(Decimal(1), Decimal(2), tokens_in, tokens_out)


@db
async def test_router_stamps_a_finished_turn_with_the_prices_it_records(
    owner_engine: AsyncEngine, tenant: uuid.UUID
) -> None:
    primary = await _provider(owner_engine, price_in="3.5", price_out=7)
    await _fit(owner_engine, primary)
    await _route(owner_engine, "agent", primary)

    got = await _turn(_router(tenant, {primary.name: ConverseStub()}))

    last = got[-1]
    assert isinstance(last, TurnEnd)
    assert (last.price_in_usd, last.price_out_usd) == (Decimal("3.5"), Decimal(7))
    row = (await _usage(owner_engine, tenant))[0]
    assert row.usd_estimate == estimate_usd(Decimal("3.5"), Decimal(7), 100, 20)


async def test_claude_mode_stamps_claude_prices_and_estimates_a_cut_turn() -> None:
    """The ``claude`` backend mode: the turn's end carries the prices it is recorded at, and a
    turn cut short is recorded with its estimated use."""
    tenant = uuid.uuid4()
    recorded: list[tuple[int, int, Decimal]] = []

    async def fake_record_turn(
        tenant_id: uuid.UUID, task: str, end: Any, *, model: str, provider: str, **kw: Any
    ) -> None:
        recorded.append((end.input_tokens, end.output_tokens, kw["price_in"]))

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(usage_module, "record_turn", fake_record_turn)
        whole = [
            e
            async for e in UsageRecordingBackend(
                ConverseStub(model="claude-opus-5-5"), tenant
            ).converse(request())
        ]
        last = whole[-1]
        assert isinstance(last, TurnEnd)
        assert (last.price_in_usd, last.price_out_usd) == claude_default_prices("claude-opus-5-5")

        stream = UsageRecordingBackend(ConverseStub(TextDelta("abc")), tenant).converse(request())
        assert await anext(stream) == TextDelta("abc")
        await stream.aclose()

    tokens_in, tokens_out = cut_turn_tokens(request(), len("abc"))
    assert recorded == [
        (100, 20, claude_default_prices("claude-opus-5-5")[0]),
        (tokens_in, tokens_out, claude_default_prices("unknown")[0]),
    ]


@db
async def test_router_skips_a_provider_without_a_tools_pass_for_agent_jobs(
    owner_engine: AsyncEngine, tenant: uuid.UUID
) -> None:
    reader = await _provider(owner_engine)  # passed reading, never the tools check
    claude = await _provider(owner_engine, kind="claude", model="claude-x")  # exempt
    await _result(owner_engine, reader, "reading")
    await _route(owner_engine, "agent", reader, claude)
    stubs = {reader.name: ConverseStub(), claude.name: ConverseStub(model="claude-x")}

    got = await _turn(_router(tenant, stubs))

    assert stubs[reader.name].calls == 0
    assert isinstance(got[-1], TurnEnd) and got[-1].provider == claude.name

    # alone, it is refused before any call
    await _route(owner_engine, "agent", reader)
    alone = await _turn(_router(tenant, stubs))
    assert len(alone) == 1 and isinstance(alone[0], ConverseError)
    assert alone[0].code == "provider_not_passed"

    # a tools fail after the pass does not count; a later pass does
    await _result(owner_engine, reader, "tools", passed=False)
    assert isinstance((await _turn(_router(tenant, stubs)))[0], ConverseError)
    await _result(owner_engine, reader, "tools")
    got = await _turn(_router(tenant, stubs))
    assert isinstance(got[-1], TurnEnd) and got[-1].provider == reader.name

    # a tools pass on another model is not current
    await _result(owner_engine, reader, "tools", model="older-model")
    refused = await _turn(_router(tenant, stubs))
    assert isinstance(refused[0], ConverseError) and refused[0].code == "provider_not_passed"


@db
async def test_tools_gate_applies_to_the_agent_only_not_to_its_review_summaries_or_other_jobs(
    owner_engine: AsyncEngine, tenant: uuid.UUID
) -> None:
    provider = await _provider(owner_engine)
    await _result(owner_engine, provider, "reading")  # no tools pass
    await _route(owner_engine, "agent", provider)
    await _route(owner_engine, "agent_review", provider)
    await _route(owner_engine, "agent_fast", provider)
    await _route(owner_engine, "links", provider)
    stubs = {provider.name: ConverseStub()}

    turn = await _turn(_router(tenant, stubs), task="agent_turn")
    assert isinstance(turn[0], ConverseError) and turn[0].code == "provider_not_passed"
    review = await _turn(_router(tenant, stubs), task="agent_review")
    assert isinstance(review[-1], TurnEnd)  # the second opinion calls no tools
    summary = await _turn(_router(tenant, stubs), task="agent_summary")
    assert isinstance(summary[-1], TurnEnd)  # summaries call no tools
    links = await _turn(_router(tenant, stubs), task="pmo_link_match")
    assert isinstance(links[-1], TurnEnd)  # not an agent job: no tools pass needed


@db
async def test_tools_pass_is_judged_by_the_tools_eval_version(
    owner_engine: AsyncEngine, tenant: uuid.UUID
) -> None:
    provider = await _provider(owner_engine)
    await _result(owner_engine, provider, "reading")
    await _route(owner_engine, "agent", provider)
    stubs = {provider.name: ConverseStub()}

    await _result(owner_engine, provider, "tools", version=f"{TOOLS_EVAL_VERSION}-old")
    stale = await _turn(_router(tenant, stubs))
    assert isinstance(stale[0], ConverseError) and stale[0].code == "provider_not_passed"

    await _result(owner_engine, provider, "tools", version=TOOLS_EVAL_VERSION)
    assert isinstance((await _turn(_router(tenant, stubs)))[-1], TurnEnd)


def test_eval_version_is_per_eval_job() -> None:
    assert eval_version("tools") == TOOLS_EVAL_VERSION
    assert eval_version("reading") == QV_PROMPT_VERSION


@db
async def test_router_spend_cap_stops_a_turn_before_any_call(
    owner_engine: AsyncEngine, tenant: uuid.UUID
) -> None:
    primary = await _provider(owner_engine)
    await _fit(owner_engine, primary)
    await _route(owner_engine, "agent", primary)
    stub = ConverseStub()
    await _settings(owner_engine, monthly_cap_usd=await _spend())

    got = await _turn(_router(tenant, {primary.name: stub}))

    assert [type(e) for e in got] == [ConverseError]
    assert isinstance(got[0], ConverseError) and got[0].code == "spend_cap_reached"
    assert stub.calls == 0
    assert await _usage(owner_engine, tenant) == []


@db
async def test_router_checks_the_cap_again_before_the_fallback(
    owner_engine: AsyncEngine, tenant: uuid.UUID
) -> None:
    primary = await _provider(owner_engine)
    fallback = await _provider(owner_engine, kind="claude", model="claude-x")
    await _fit(owner_engine, primary)
    await _route(owner_engine, "agent", primary, fallback)

    async def cap_reached() -> None:
        await _settings(owner_engine, monthly_cap_usd=await _spend())

    first = ConverseStub(cap_reached, ConverseError("ai_unavailable", retryable=True))
    second = ConverseStub()

    got = await _turn(_router(tenant, {primary.name: first, fallback.name: second}))

    assert len(got) == 1 and isinstance(got[0], ConverseError)
    assert got[0].code == "spend_cap_reached"
    assert second.calls == 0


@db
async def test_router_pinned_turn_has_no_fallback(
    owner_engine: AsyncEngine, tenant: uuid.UUID
) -> None:
    pinned = await _provider(owner_engine)
    other = await _provider(owner_engine, kind="claude", model="claude-x")
    await _fit(owner_engine, pinned)
    await _route(owner_engine, "agent", other)
    await _pin(owner_engine, tenant, pinned)
    stubs = {
        pinned.name: ConverseStub(ConverseError("ai_unavailable", retryable=True)),
        other.name: ConverseStub(),
    }

    got = await _turn(_router(tenant, stubs))

    assert isinstance(got[0], ConverseError) and got[0].provider == pinned.name
    assert stubs[other.name].calls == 0


@db
async def test_router_with_the_real_connector_end_to_end(
    owner_engine: AsyncEngine, tenant: uuid.UUID
) -> None:
    """The router over the real OpenAI-compatible connector (mock transport): a tools 400
    goes to the fallback, and both attempts are recorded as reached."""
    primary = await _provider(owner_engine)
    fallback = await _provider(owner_engine, kind="claude", model="claude-x")
    await _fit(owner_engine, primary)
    await _route(owner_engine, "agent", primary, fallback)
    http = StubProvider(status(400, "tools are not supported for this model"))
    connector = OpenAICompatibleBackend(
        base_url=URL, api_key=None, model="m1", context_tokens=100000, transport=http.transport()
    )
    stubs: dict[str, Any] = {primary.name: connector, fallback.name: ConverseStub(model="claude-x")}

    got = await _turn(_router(tenant, stubs))

    assert isinstance(got[-1], TurnEnd) and got[-1].provider == fallback.name
    rows = await _usage(owner_engine, tenant)
    assert [(r.provider, r.outcome) for r in rows] == [
        (primary.name, "error"),
        (fallback.name, "answered"),
    ]
    await connector.aclose()


# --- the tools check -----------------------------------------------------------------------


async def test_tools_check_fake_backend_passes() -> None:
    assert await tools_run.main(["--backend", "fake"]) == 0


class WrongItem(tools_run.ScriptedToolsBackend):
    """Calls the tool with the wrong item."""

    async def converse(self, req: ConverseRequest) -> AsyncGenerator[ConverseEvent, None]:
        if req.messages[-1].role == "user":
            yield ToolCallEvent(ToolCall("c", "get_rate", {"item": "Z-9"}))
            yield TurnEnd("tool_use", 10, 2, "m")
            return
        yield TextDelta("The rate is 387.25 and 1450.5.")
        yield TurnEnd("end_turn", 10, 2, "m")


class NoTool(tools_run.ScriptedToolsBackend):
    """Answers without calling the tool (a guess)."""

    async def converse(self, req: ConverseRequest) -> AsyncGenerator[ConverseEvent, None]:
        yield TextDelta("About 387.25.")
        yield TurnEnd("end_turn", 10, 2, "m")


async def test_tools_check_fails_on_a_wrong_argument_or_no_call() -> None:
    wrong = await tools_run.run_all(WrongItem())
    assert (wrong.called_right, wrong.answered_right, wrong.passed) == (0, 2, 0)
    guessed = await tools_run.run_all(NoTool())
    assert (guessed.called_right, guessed.passed) == (0, 0)
    assert await tools_run.main([], backend=NoTool()) == 1


def test_states_rate_reads_arabic_digits_and_separators() -> None:
    assert tools_run.states_rate("السعر ١٬٤٥٠٫٥٠ ريال", "1450.5")
    assert tools_run.states_rate("It is 1,450.50 SAR.", "1450.5")
    assert not tools_run.states_rate("It is 14505 SAR.", "1450.5")


async def _tools_gate(name: str) -> bool:
    async with AsyncSession(get_engine()) as session, session.begin():
        provider = (
            await session.execute(select(AiProvider).where(AiProvider.name == name))
        ).scalar_one()
        return await has_tools_pass(session, provider)


@db
@pytest.mark.parametrize(
    ("script", "passes"), [(tools_run.ScriptedToolsBackend, True), (WrongItem, False)]
)
async def test_tools_check_provider_run_stores_the_result_the_router_reads(
    owner_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
    script: type[tools_run.ScriptedToolsBackend],
    passes: bool,
) -> None:
    provider = await _provider(owner_engine, enabled=False)
    monkeypatch.setattr(eval_providers, "build_backend", lambda p, k: script())

    code = await tools_run.main(["--provider", provider.name, "--yes"])

    assert code == (0 if passes else 1)
    async with owner_engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "select job, passed, score, detail, prompt_version from ai_eval_results "
                    "where provider_id = :p"
                ),
                {"p": provider.id},
            )
        ).one()
    assert (row.job, row.passed, row.prompt_version) == ("tools", passes, TOOLS_EVAL_VERSION)
    assert row.score == (Decimal(1) if passes else Decimal(0))
    assert row.detail["cases"] == 2
    assert await _tools_gate(provider.name) is passes
