import base64
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import anthropic
import httpx2
import pytest

from app.ai.claude_backend import ClaudeBackend
from app.ai.types import AskRequest, ExtractRequest, MatchRequest, SourceDocument

UNAVAILABLE = "The AI service is unavailable. Try again in a few minutes."


def _message(content: list[Any], stop_reason: str = "end_turn") -> SimpleNamespace:
    return SimpleNamespace(
        content=content,
        stop_reason=stop_reason,
        model="claude-opus-5-5",
        usage=SimpleNamespace(input_tokens=11, output_tokens=7),
    )


def _text(text: str, citations: list[Any] | None = None) -> SimpleNamespace:
    return SimpleNamespace(type="text", text=text, citations=citations)


def _page_citation(start: int, end: int, doc_index: int = 0) -> SimpleNamespace:
    return SimpleNamespace(
        type="page_location",
        cited_text="365 days",
        document_index=doc_index,
        document_title="Contract",
        start_page_number=start,
        end_page_number=end,
    )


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
    last_kwargs: dict[str, Any] = {}
    message: SimpleNamespace | Exception = _message([])

    def __init__(self, **_: Any) -> None:
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self._stream))

    def _stream(self, **kwargs: Any) -> _Stream:
        type(self).last_kwargs = kwargs
        return _Stream(type(self).message)


@pytest.fixture
def stub(monkeypatch: pytest.MonkeyPatch) -> type[_StubClient]:
    monkeypatch.setattr(anthropic, "AsyncAnthropic", _StubClient)
    return _StubClient


def _request() -> AskRequest:
    doc = SourceDocument(document_id=uuid4(), title="Contract", pdf_bytes=b"%PDF-1.7 hello" * 100)
    return AskRequest(question="What is the period?", documents=[doc], instructions="Be precise.")


async def test_request_shape(stub: type[_StubClient]) -> None:
    stub.message = _message([_text("ok")])
    req = _request()
    await ClaudeBackend(api_key="k").ask(req)
    kw = stub.last_kwargs
    assert kw["model"] == "claude-opus-5-5"
    assert kw["max_tokens"] == 64000
    assert kw["output_config"] == {"effort": "high"}
    assert kw["betas"] == ["server-side-fallback-2026-07-01"]
    assert kw["fallbacks"] == "default"
    assert kw["system"] == "Be precise."
    for banned in ("thinking", "temperature", "top_p", "top_k"):
        assert banned not in kw
    (message,) = kw["messages"]
    assert message["role"] == "user"
    doc_block, question_block = message["content"]
    assert doc_block["type"] == "document"
    assert doc_block["title"] == "Contract"
    assert doc_block["citations"] == {"enabled": True}
    assert doc_block["source"]["type"] == "base64"
    assert doc_block["source"]["media_type"] == "application/pdf"
    assert "\n" not in doc_block["source"]["data"]
    assert base64.b64decode(doc_block["source"]["data"]) == req.documents[0].pdf_bytes
    assert question_block == {"type": "text", "text": "What is the period?"}


async def test_maps_page_citations(stub: type[_StubClient]) -> None:
    # The API's end_page_number is exclusive: a citation on page 2 alone is 2 -> 3.
    stub.message = _message(
        [
            SimpleNamespace(type="thinking", thinking="hmm"),
            _text("The period is ", None),
            _text("365 days.", [_page_citation(2, 3)]),
            _text("See also.", [_page_citation(1, 3)]),
        ]
    )
    req = _request()
    result = await ClaudeBackend(api_key="k").ask(req)
    assert result.status == "answered"
    assert result.verification == "native"
    assert (result.model, result.input_tokens, result.output_tokens) == ("claude-opus-5-5", 11, 7)
    assert [p.text for p in result.parts] == ["The period is ", "365 days.", "See also."]
    assert result.parts[0].citations == []
    cit = result.parts[1].citations[0]
    assert (cit.start_page, cit.end_page, cit.document_title) == (2, 2, "Contract")
    assert cit.document_id == req.documents[0].document_id
    assert cit.cited_text == "365 days"
    assert (result.parts[2].citations[0].start_page, result.parts[2].citations[0].end_page) == (
        1,
        2,
    )


async def test_refusal_maps_to_refused_status(stub: type[_StubClient]) -> None:
    stub.message = _message([], stop_reason="refusal")
    result = await ClaudeBackend(api_key="k").ask(_request())
    assert result.status == "refused"
    assert result.parts == []


async def test_api_error_maps_to_friendly_error(
    stub: type[_StubClient], caplog: pytest.LogCaptureFixture
) -> None:
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    response = httpx2.Response(500, request=request)
    stub.message = anthropic.InternalServerError(
        "secret internal detail", response=response, body=None
    )
    result = await ClaudeBackend(api_key="k").ask(_request())
    assert result.status == "error"
    assert result.error_message == UNAVAILABLE
    assert result.error_code == "ai_unavailable"
    assert "secret internal detail" not in (result.error_message or "")
    # the log names the error type and status only: no provider message, no traceback
    assert "secret internal detail" not in caplog.text
    assert "InternalServerError" in caplog.text and "500" in caplog.text
    assert all(r.exc_info is None for r in caplog.records)


async def test_connection_error_maps_to_friendly_error(stub: type[_StubClient]) -> None:
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    stub.message = anthropic.APIConnectionError(request=request)
    result = await ClaudeBackend(api_key="k").ask(_request())
    assert result.status == "error"
    assert result.error_message == UNAVAILABLE


TOO_LARGE = "This document is too large or complex for the AI to read. Split it into smaller PDFs."
CUT_OFF = "The answer was cut off. Ask a narrower question."


def _status_error(status: int) -> anthropic.APIStatusError:
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    response = httpx2.Response(status, request=request)
    return anthropic.APIStatusError(f"status {status}", response=response, body=None)


@pytest.mark.parametrize("status", [400, 413])
async def test_request_too_large_or_invalid_is_a_distinct_error(
    stub: type[_StubClient], status: int
) -> None:
    stub.message = _status_error(status)
    result = await ClaudeBackend(api_key="k").ask(_request())
    assert result.status == "error"
    assert result.error_code == "document_too_large"
    assert result.error_message == TOO_LARGE


@pytest.mark.parametrize("status", [429, 500, 503, 529])
async def test_transient_status_errors_keep_the_unavailable_message(
    stub: type[_StubClient], status: int
) -> None:
    stub.message = _status_error(status)
    result = await ClaudeBackend(api_key="k").ask(_request())
    assert result.status == "error"
    assert result.error_code == "ai_unavailable"
    assert result.error_message == UNAVAILABLE


@pytest.mark.parametrize("stop_reason", ["max_tokens", "model_context_window_exceeded"])
async def test_answer_stopped_early_is_an_error_not_a_partial_answer(
    stub: type[_StubClient], stop_reason: str
) -> None:
    stub.message = _message(
        [_text("The period is 365", [_page_citation(2, 3)])], stop_reason=stop_reason
    )
    result = await ClaudeBackend(api_key="k").ask(_request())
    assert result.status == "error"
    assert result.parts == []
    assert result.error_code == "answer_cut_off"
    assert result.error_message == CUT_OFF
    assert (result.input_tokens, result.output_tokens) == (11, 7)  # still billed, still recorded


@pytest.mark.live
@pytest.mark.skipif(
    not os.environ.get("BINA_ANTHROPIC_API_KEY"), reason="BINA_ANTHROPIC_API_KEY not set"
)
async def test_live_answer_cites_page() -> None:
    pdf = Path(__file__).parent.parent / "fixtures" / "contract_en.pdf"
    doc = SourceDocument(document_id=uuid4(), title="Contract", pdf_bytes=pdf.read_bytes())
    req = AskRequest(
        question="What is the defects notification period?",
        documents=[doc],
        instructions="Answer only from the documents.",
    )
    result = await ClaudeBackend(api_key=os.environ["BINA_ANTHROPIC_API_KEY"]).ask(req)
    assert result.status == "answered"
    assert sum(len(p.citations) for p in result.parts) >= 1
    # The 365-day clause is on page 2 only; this pins the exclusive end_page_number mapping.
    citations = [c for p in result.parts for c in p.citations]
    assert any(c.start_page == 2 and c.end_page == 2 for c in citations)


def _typed_error(status: int, body: object) -> anthropic.APIStatusError:
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    response = httpx2.Response(status, request=request, json=body)
    cls = {401: anthropic.AuthenticationError, 404: anthropic.NotFoundError}.get(
        status, anthropic.APIStatusError
    )
    return cls("message that echoes sk-ant-secret", response=response, body=body)


async def test_ping_maps_provider_errors_to_their_type(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    backend = ClaudeBackend(api_key="sk-ant-test-not-real")
    calls: list[dict[str, Any]] = []
    outcome: list[Exception | None] = [None]

    async def create(**kwargs: Any) -> object:
        calls.append(kwargs)
        if outcome[0] is not None:
            raise outcome[0]
        return object()

    options: list[dict[str, Any]] = []

    def with_options(**kwargs: Any) -> object:
        options.append(kwargs)
        return SimpleNamespace(messages=SimpleNamespace(create=create))

    monkeypatch.setattr(backend._client, "with_options", with_options)
    try:
        assert await backend.ping() is None
        # A short wait and no retries: the console button answers within about 15 seconds.
        assert options[0] == {"timeout": 15.0, "max_retries": 0}
        assert calls[0]["max_tokens"] == 1
        assert "thinking" not in calls[0]

        auth_body = {"type": "error", "error": {"type": "authentication_error", "message": "x"}}
        outcome[0] = _typed_error(401, auth_body)
        assert await backend.ping() == "authentication_error"
        outcome[0] = _typed_error(404, {"unexpected": True})
        assert await backend.ping() == "not_found_error"
        outcome[0] = _typed_error(418, "not json object")
        assert await backend.ping() == "api_error"
        outcome[0] = anthropic.APIConnectionError(
            request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
        )
        assert await backend.ping() == "connection_error"
        assert "sk-ant-secret" not in caplog.text  # the provider's message is never logged
    finally:
        await backend.aclose()


# --- retryable: only transient failures may go to another provider --------------------------


def _match_request() -> MatchRequest:
    return MatchRequest(task="pmo_link_match", left=[], right=[], instructions="i")


def _extract_request() -> ExtractRequest:
    return ExtractRequest(task="notice_register", documents=[], instructions="i")


async def _all_three(backend: ClaudeBackend) -> list[Any]:
    return [
        await backend.ask(_request()),
        await backend.extract(_extract_request()),
        await backend.match(_match_request()),
    ]


@pytest.mark.parametrize("status", [429, 500, 502, 503, 529])
async def test_rate_limit_and_server_errors_are_retryable(
    stub: type[_StubClient], status: int
) -> None:
    stub.message = _status_error(status)
    results = await _all_three(ClaudeBackend(api_key="k"))
    assert [(r.error_code, r.retryable) for r in results] == [("ai_unavailable", True)] * 3


@pytest.mark.parametrize("timeout", [False, True], ids=["connection", "timeout"])
async def test_connection_errors_and_timeouts_are_retryable(
    stub: type[_StubClient], caplog: pytest.LogCaptureFixture, timeout: bool
) -> None:
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    stub.message = (
        anthropic.APITimeoutError(request=request)
        if timeout
        else anthropic.APIConnectionError(message="secret connect detail", request=request)
    )
    results = await _all_three(ClaudeBackend(api_key="k"))
    assert [(r.error_code, r.retryable) for r in results] == [("ai_unavailable", True)] * 3
    assert "secret connect detail" not in caplog.text
    assert all(r.exc_info is None for r in caplog.records)


@pytest.mark.parametrize("status", [400, 401, 403, 404, 413, 422])
async def test_other_status_errors_are_not_retryable(
    stub: type[_StubClient], caplog: pytest.LogCaptureFixture, status: int
) -> None:
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    response = httpx2.Response(status, request=request)
    stub.message = anthropic.APIStatusError("secret status detail", response=response, body=None)
    results = await _all_three(ClaudeBackend(api_key="k"))
    assert all(r.status == "error" and not r.retryable for r in results)
    assert "secret status detail" not in caplog.text


async def test_answer_cut_off_is_not_retryable(stub: type[_StubClient]) -> None:
    stub.message = _message([], stop_reason="max_tokens")
    results = await _all_three(ClaudeBackend(api_key="k"))
    assert [(r.error_code, r.retryable) for r in results] == [("answer_cut_off", False)] * 3
