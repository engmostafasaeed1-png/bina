"""``ClaudeBackend.converse`` against a stubbed streaming client (no network)."""

import base64
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import anthropic
import httpx2
import pytest

from app.ai.claude_backend import (
    ClaudeBackend,
    ClaudeTurnState,
    converse_messages,
    converse_tool_calls,
)
from app.ai.fake_backend import FakeBackend
from app.ai.types import (
    ConverseError,
    ConverseEvent,
    ConverseMessage,
    ConverseRequest,
    SourceDocument,
    TextDelta,
    ToolCall,
    ToolCallEvent,
    ToolResult,
    ToolSpec,
    TurnEnd,
)
from app.ai.unavailable import UnavailableBackend


def _message(
    content: list[Any], stop_reason: str = "end_turn", tokens: tuple[int, int] = (11, 7)
) -> SimpleNamespace:
    return SimpleNamespace(
        content=content,
        stop_reason=stop_reason,
        model="claude-opus-5-5",
        usage=SimpleNamespace(input_tokens=tokens[0], output_tokens=tokens[1]),
    )


def _text(text: str) -> SimpleNamespace:
    return SimpleNamespace(type="text", text=text, citations=None)


def _tool_use(id_: str, name: str, input_: dict[str, Any]) -> SimpleNamespace:
    return SimpleNamespace(type="tool_use", id=id_, name=name, input=input_)


class _FailAfter:
    """A call that streams some text, then fails."""

    def __init__(self, texts: list[str], exc: Exception) -> None:
        self.texts = texts
        self.exc = exc


Reply = SimpleNamespace | Exception | _FailAfter


class _Stream:
    """One streamed call: its events (text deltas from the text blocks), then the message."""

    def __init__(self, message: Reply) -> None:
        self._message = message

    async def __aenter__(self) -> "_Stream":
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    def __aiter__(self) -> Any:
        return self._events()

    async def _events(self) -> Any:
        if isinstance(self._message, Exception):
            raise self._message
        if isinstance(self._message, _FailAfter):
            for text in self._message.texts:
                yield SimpleNamespace(type="text", text=text, snapshot=text)
            raise self._message.exc
        for block in self._message.content:
            if block.type == "thinking":
                yield SimpleNamespace(type="thinking", thinking="hmm")
            elif block.type == "text":
                yield SimpleNamespace(type="text", text=block.text, snapshot=block.text)
            elif block.type == "tool_use":
                yield SimpleNamespace(type="input_json", partial_json="{")

    async def get_final_message(self) -> SimpleNamespace:
        assert isinstance(self._message, SimpleNamespace)
        return self._message


class _StubClient:
    calls: list[dict[str, Any]] = []
    messages: list[Reply] = []

    def __init__(self, **_: Any) -> None:
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self._stream))

    def _stream(self, **kwargs: Any) -> _Stream:
        cls = type(self)
        # a copy: the backend may append to its own list afterwards
        cls.calls.append({**kwargs, "messages": list(kwargs["messages"])})
        return _Stream(cls.messages[len(cls.calls) - 1])


@pytest.fixture
def stub(monkeypatch: pytest.MonkeyPatch) -> type[_StubClient]:
    monkeypatch.setattr(anthropic, "AsyncAnthropic", _StubClient)
    _StubClient.calls = []
    _StubClient.messages = []
    return _StubClient


TOOL = ToolSpec(
    name="search_bids",
    description="Search the bids of the tender.",
    input_schema={"type": "object", "properties": {"q": {"type": "string"}}, "required": ["q"]},
)


def _request(**kwargs: Any) -> ConverseRequest:
    defaults: dict[str, Any] = {
        "task": "agent",
        "system": "You are the tender agent.",
        "messages": [ConverseMessage(role="user", text="Which bid is cheapest?")],
        "tools": [TOOL],
    }
    return ConverseRequest(**{**defaults, **kwargs})


async def _run(req: ConverseRequest) -> list[ConverseEvent]:
    return [event async for event in ClaudeBackend(api_key="k").converse(req)]


async def test_request_shape(stub: type[_StubClient]) -> None:
    stub.messages = [_message([_text("ok")])]
    await _run(_request(max_tokens=9000))
    (kw,) = stub.calls
    assert kw["model"] == "claude-opus-5-5"
    assert kw["max_tokens"] == 9000
    assert kw["thinking"] == {"type": "adaptive"}
    assert kw["betas"] == ["server-side-fallback-2026-07-01"]
    assert kw["fallbacks"] == "default"
    # prompt cache: tools and system marked, plus the automatic breakpoint on the history
    assert kw["system"] == [
        {
            "type": "text",
            "text": "You are the tender agent.",
            "cache_control": {"type": "ephemeral"},
        }
    ]
    assert kw["cache_control"] == {"type": "ephemeral"}
    assert kw["tools"] == [
        {
            "name": "search_bids",
            "description": "Search the bids of the tender.",
            "input_schema": TOOL.input_schema,
            "cache_control": {"type": "ephemeral"},
        }
    ]
    for banned in ("temperature", "top_p", "top_k", "tool_choice"):
        assert banned not in kw
    for tool in kw["tools"]:
        assert "eager_input_streaming" not in tool
    assert kw["messages"] == [
        {"role": "user", "content": [{"type": "text", "text": "Which bid is cheapest?"}]}
    ]


async def test_no_tools_sends_no_tools_field(stub: type[_StubClient]) -> None:
    stub.messages = [_message([_text("ok")])]
    await _run(_request(tools=[]))
    assert "tools" not in stub.calls[0]


async def test_text_and_tool_calls_come_out_as_events(stub: type[_StubClient]) -> None:
    stub.messages = [
        _message(
            [
                SimpleNamespace(type="thinking", thinking="", signature="sig"),
                _text("Let me look. "),
                _text("Searching now."),
                _tool_use("tu_1", "search_bids", {"q": "concrete", "nested": {"n": [1, 2]}}),
                _tool_use("tu_2", "search_bids", {"q": "rebar"}),
            ],
            stop_reason="tool_use",
            tokens=(120, 45),
        )
    ]
    events = await _run(_request())
    assert events == [
        TextDelta("Let me look. "),
        TextDelta("Searching now."),
        # the input is the whole parsed object, never a partial JSON string
        ToolCallEvent(ToolCall("tu_1", "search_bids", {"q": "concrete", "nested": {"n": [1, 2]}})),
        ToolCallEvent(ToolCall("tu_2", "search_bids", {"q": "rebar"})),
        TurnEnd("tool_use", 120, 45, "claude-opus-5-5"),
    ]


async def test_usage_arrives_on_turn_end(stub: type[_StubClient]) -> None:
    stub.messages = [_message([_text("Bid B is cheapest.")], tokens=(300, 25))]
    events = await _run(_request())
    end = events[-1]
    assert isinstance(end, TurnEnd)
    assert (end.stop_reason, end.input_tokens, end.output_tokens) == ("end_turn", 300, 25)
    assert end.model == "claude-opus-5-5"
    assert end.provider is None  # set by the router or the usage recorder


async def test_a_refusal_gives_an_error(stub: type[_StubClient]) -> None:
    stub.messages = [
        _message(
            [_text("Partial "), _tool_use("tu_1", "search_bids", {"q": "x"})],
            stop_reason="refusal",
            tokens=(50, 3),
        )
    ]
    events = await _run(_request())
    assert events[0] == TextDelta("Partial ")
    assert events[-1] == ConverseError("refused", False, 50, 3, "claude-opus-5-5")
    assert not any(isinstance(e, ToolCallEvent | TurnEnd) for e in events)


async def test_max_tokens_reports_no_tool_calls(stub: type[_StubClient]) -> None:
    stub.messages = [
        _message([_text("a"), _tool_use("tu_1", "search_bids", {})], stop_reason="max_tokens")
    ]
    events = await _run(_request())
    assert events == [TextDelta("a"), TurnEnd("max_tokens", 11, 7, "claude-opus-5-5")]


async def test_pause_turn_is_continued_in_one_call(stub: type[_StubClient]) -> None:
    first = [SimpleNamespace(type="thinking", thinking="", signature="s"), _text("Part one. ")]
    stub.messages = [
        _message(first, stop_reason="pause_turn", tokens=(10, 2)),
        _message(
            [_text("Part two."), _tool_use("tu_9", "search_bids", {"q": "y"})],
            stop_reason="tool_use",
            tokens=(20, 4),
        ),
    ]
    events = await _run(_request())
    assert events == [
        TextDelta("Part one. "),
        TextDelta("Part two."),
        ToolCallEvent(ToolCall("tu_9", "search_bids", {"q": "y"})),
        TurnEnd("tool_use", 30, 6, "claude-opus-5-5"),
    ]
    second = stub.calls[1]["messages"]
    assert second[0] == stub.calls[0]["messages"][0]
    assert second[-1] == {"role": "assistant", "content": first}


async def test_pause_turn_gives_up_after_three_continuations(stub: type[_StubClient]) -> None:
    stub.messages = [_message([_text(".")], stop_reason="pause_turn") for _ in range(4)]
    events = await _run(_request())
    assert len(stub.calls) == 4
    assert events[-1] == ConverseError("answer_cut_off", False, 44, 28, "claude-opus-5-5")


def _status_error(status: int, message: str = "") -> anthropic.APIStatusError:
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    response = httpx2.Response(status, request=request)
    body = {"type": "error", "error": {"type": "invalid_request_error", "message": message}}
    return anthropic.APIStatusError("secret", response=response, body=body)


@pytest.mark.parametrize(
    ("status", "message", "code", "retryable"),
    [
        (400, "The PDF has too many pages.", "document_too_large", False),
        (400, "prompt is too long: 1200000 tokens > 1000000 maximum", "document_too_large", False),
        (400, "tool_use ids were found without tool_result blocks", "bad_request", False),
        (400, "", "bad_request", False),
        (413, "", "document_too_large", False),
        (429, "", "ai_unavailable", True),
        (529, "", "ai_unavailable", True),
        (401, "", "ai_unavailable", False),
    ],
)
async def test_api_errors_are_mapped(
    stub: type[_StubClient], status: int, message: str, code: str, retryable: bool
) -> None:
    stub.messages = [_status_error(status, message)]
    events = await _run(_request())
    assert events == [ConverseError(code, retryable, 0, 0, None)]


async def test_an_error_after_text_streamed_ends_with_an_error(
    stub: type[_StubClient],
) -> None:
    """The text already streamed stays; the turn ends with an error, not a TurnEnd."""
    stub.messages = [_FailAfter(["Bid A is "], _status_error(529))]
    events = await _run(_request())
    assert events == [TextDelta("Bid A is "), ConverseError("ai_unavailable", True, 0, 0, None)]
    assert len(stub.calls) == 1


async def test_a_connection_error_is_retryable(stub: type[_StubClient]) -> None:
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    stub.messages = [anthropic.APIConnectionError(request=request)]
    events = await _run(_request())
    assert events == [ConverseError("ai_unavailable", True, 0, 0, None)]


def test_neutral_history_to_anthropic_messages() -> None:
    doc = SourceDocument(document_id=uuid4(), title="Bid A", pdf_bytes=b"%PDF-1.7 a")
    history = [
        ConverseMessage(role="user", text="Compare the bids."),
        ConverseMessage(
            role="assistant",
            text="Looking.",
            tool_calls=[
                ToolCall("tu_1", "search_bids", {"q": "a"}),
                ToolCall("tu_2", "search_bids", {"q": "b"}),
            ],
        ),
        ConverseMessage(
            role="tool",
            tool_results=[
                ToolResult("tu_1", "Bid A: SAR 10", False),
                ToolResult("tu_2", "unknown tool", True),
            ],
        ),
        ConverseMessage(role="assistant", tool_calls=[ToolCall("tu_3", "search_bids", {})]),
        ConverseMessage(role="tool", tool_results=[ToolResult("tu_3", "none")]),
        ConverseMessage(role="user", text="And bid C?"),
        ConverseMessage(role="assistant", text=""),  # nothing to send
    ]
    out = converse_messages(history, [doc])
    assert [m["role"] for m in out] == ["user", "assistant", "user", "assistant", "user"]
    doc_block, text_block = out[0]["content"]
    assert doc_block["type"] == "document"
    assert doc_block["cache_control"] == {"type": "ephemeral"}  # the last document
    assert base64.b64decode(doc_block["source"]["data"]) == doc.pdf_bytes
    assert text_block == {"type": "text", "text": "Compare the bids."}
    assert out[1]["content"] == [
        {"type": "text", "text": "Looking."},
        {"type": "tool_use", "id": "tu_1", "name": "search_bids", "input": {"q": "a"}},
        {"type": "tool_use", "id": "tu_2", "name": "search_bids", "input": {"q": "b"}},
    ]
    assert out[2]["content"] == [
        {
            "type": "tool_result",
            "tool_use_id": "tu_1",
            "content": "Bid A: SAR 10",
            "is_error": False,
        },
        {"type": "tool_result", "tool_use_id": "tu_2", "content": "unknown tool", "is_error": True},
    ]
    # no empty text block for an assistant turn of tool calls only
    assert out[3]["content"] == [
        {"type": "tool_use", "id": "tu_3", "name": "search_bids", "input": {}}
    ]
    # a user message right after tool results joins them, results first
    assert out[4]["content"] == [
        {"type": "tool_result", "tool_use_id": "tu_3", "content": "none", "is_error": False},
        {"type": "text", "text": "And bid C?"},
    ]
    assert not any(
        block["type"] in ("thinking", "redacted_thinking") for m in out for block in m["content"]
    )


def test_anthropic_content_to_neutral_tool_calls() -> None:
    content = [
        SimpleNamespace(type="thinking", thinking=""),
        _text("x"),
        _tool_use("tu_1", "search_bids", {"q": "a"}),
    ]
    assert converse_tool_calls(content) == [ToolCall("tu_1", "search_bids", {"q": "a"})]


def test_tool_calls_before_a_fallback_boundary_are_not_run() -> None:
    content = [
        _tool_use("tu_declined", "search_bids", {"q": "a"}),
        SimpleNamespace(type="fallback"),
        _tool_use("tu_ok", "search_bids", {"q": "b"}),
    ]
    assert converse_tool_calls(content) == [ToolCall("tu_ok", "search_bids", {"q": "b"})]


async def test_round_trip_through_the_backend(stub: type[_StubClient]) -> None:
    """Events of one turn, stored as a neutral assistant message, replay as the same blocks."""
    stub.messages = [
        _message(
            [
                SimpleNamespace(type="thinking", thinking="", signature="s"),
                _text("Checking."),
                _tool_use("tu_1", "search_bids", {"q": "a"}),
            ],
            stop_reason="tool_use",
        ),
        _message([_text("Done.")]),
    ]
    events = await _run(_request())
    text = "".join(e.text for e in events if isinstance(e, TextDelta))
    calls = [e.call for e in events if isinstance(e, ToolCallEvent)]
    history = [
        ConverseMessage(role="user", text="Which bid is cheapest?"),
        ConverseMessage(role="assistant", text=text, tool_calls=calls),
        ConverseMessage(role="tool", tool_results=[ToolResult("tu_1", "Bid A")]),
    ]
    await _run(_request(messages=history))
    sent = stub.calls[1]["messages"]
    assert sent[1] == {
        "role": "assistant",
        "content": [
            {"type": "text", "text": "Checking."},
            {"type": "tool_use", "id": "tu_1", "name": "search_bids", "input": {"q": "a"}},
        ],
    }
    assert sent[2]["content"][0]["tool_use_id"] == "tu_1"


async def test_fake_backend_scripts_by_call_index() -> None:
    script: list[list[ConverseEvent]] = [
        [ToolCallEvent(ToolCall("c1", "search_bids", {})), TurnEnd("tool_use", 1, 1, "fake")],
    ]
    fake = FakeBackend(converse_script=script)
    first = [e async for e in fake.converse(_request())]
    second = [e async for e in fake.converse(_request())]
    assert first == script[0]
    assert second == [TextDelta("Fake answer."), TurnEnd("end_turn", 0, 0, "fake")]
    assert len(fake.converse_requests) == 2


async def test_unavailable_backend_fails_closed() -> None:
    events = [e async for e in UnavailableBackend("ai_off").converse(_request())]
    assert events == [ConverseError("ai_off")]


def _thinking(signature: str = "sig") -> SimpleNamespace:
    return SimpleNamespace(type="thinking", thinking="", signature=signature)


async def test_same_model_round_trip_sends_the_content_back_unchanged(
    stub: type[_StubClient],
) -> None:
    """Within an agent turn, the next step gets the step's own blocks, thinking included."""
    step_one = [_thinking(), _text("Checking."), _tool_use("tu_1", "search_bids", {"q": "a"})]
    stub.messages = [_message(step_one, stop_reason="tool_use"), _message([_text("Done.")])]
    events = await _run(_request())
    end = events[-1]
    assert isinstance(end, TurnEnd)
    assert end.provider_state == ClaudeTurnState("claude-opus-5-5", tuple(step_one))
    calls = [e.call for e in events if isinstance(e, ToolCallEvent)]
    history = [
        ConverseMessage(role="user", text="Which bid is cheapest?"),
        ConverseMessage(
            role="assistant", text="Checking.", tool_calls=calls, provider_state=end.provider_state
        ),
        ConverseMessage(role="tool", tool_results=[ToolResult("tu_1", "Bid A")]),
    ]
    await _run(_request(messages=history))
    sent = stub.calls[1]["messages"][1]
    assert sent["role"] == "assistant"
    assert all(a is b for a, b in zip(sent["content"], step_one, strict=True))


async def test_another_model_gets_the_neutral_history(stub: type[_StubClient]) -> None:
    state = ClaudeTurnState(
        "claude-sonnet-5-5", (_thinking(), _tool_use("tu_1", "search_bids", {"q": "a"}))
    )
    history = [
        ConverseMessage(role="user", text="Q"),
        ConverseMessage(
            role="assistant",
            tool_calls=[ToolCall("tu_1", "search_bids", {"q": "a"})],
            provider_state=state,
        ),
        ConverseMessage(role="tool", tool_results=[ToolResult("tu_1", "Bid A")]),
    ]
    stub.messages = [_message([_text("ok")])]
    await _run(_request(messages=history))
    assert stub.calls[0]["messages"][1] == {
        "role": "assistant",
        "content": [{"type": "tool_use", "id": "tu_1", "name": "search_bids", "input": {"q": "a"}}],
    }
    # another provider's state is ignored too
    other = ConverseMessage(role="assistant", text="x", provider_state={"provider": "openai"})
    assert converse_messages([other], [], "claude-opus-5-5") == [
        {"role": "assistant", "content": [{"type": "text", "text": "x"}]}
    ]


async def test_rejected_thinking_is_stripped_and_retried_once(stub: type[_StubClient]) -> None:
    state = ClaudeTurnState(
        "claude-opus-5-5", (_thinking(), _tool_use("tu_1", "search_bids", {"q": "a"}))
    )
    history = [
        ConverseMessage(role="user", text="Q"),
        ConverseMessage(
            role="assistant",
            tool_calls=[ToolCall("tu_1", "search_bids", {"q": "a"})],
            provider_state=state,
        ),
        ConverseMessage(role="tool", tool_results=[ToolResult("tu_1", "Bid A")]),
    ]
    stub.messages = [
        _status_error(400, "thinking block is bound to a different conversation"),
        _message([_text("ok")]),
    ]
    events = await _run(_request(messages=history))
    assert events[-1] == TurnEnd("end_turn", 11, 7, "claude-opus-5-5")
    first, second = (call["messages"][1]["content"] for call in stub.calls)
    assert first[0].type == "thinking"
    assert second == [
        {"type": "tool_use", "id": "tu_1", "name": "search_bids", "input": {"q": "a"}}
    ]


async def test_a_thinking_rejection_is_not_retried_twice(stub: type[_StubClient]) -> None:
    state = ClaudeTurnState("claude-opus-5-5", (_thinking(), _text("x")))
    history = [
        ConverseMessage(role="user", text="Q"),
        ConverseMessage(role="assistant", text="x", provider_state=state),
        ConverseMessage(role="user", text="More?"),
    ]
    rejected = "thinking block is bound to a different conversation"
    stub.messages = [_status_error(400, rejected), _status_error(400, rejected)]
    events = await _run(_request(messages=history))
    assert len(stub.calls) == 2
    assert events == [ConverseError("bad_request", False, 0, 0, None)]


async def test_no_state_after_max_tokens_and_fallback_echo_rule(
    stub: type[_StubClient],
) -> None:
    stub.messages = [_message([_text("a")], stop_reason="max_tokens")]
    (end,) = [e for e in await _run(_request()) if isinstance(e, TurnEnd)]
    assert end.provider_state is None

    stub.calls.clear()
    fallback = SimpleNamespace(type="fallback")
    declined = [_thinking("old"), _text("Par"), _tool_use("tu_x", "search_bids", {})]
    kept = [_thinking("new"), _text("Bid A."), _tool_use("tu_1", "search_bids", {"q": "a"})]
    stub.messages = [_message([*declined, fallback, *kept], stop_reason="tool_use")]
    (end,) = [e for e in await _run(_request()) if isinstance(e, TurnEnd)]
    assert isinstance(end.provider_state, ClaudeTurnState)
    assert list(end.provider_state.content) == [declined[1], fallback, *kept]
