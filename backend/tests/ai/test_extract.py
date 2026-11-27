import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import anthropic
import httpx2
import pytest

from app.ai.claude_backend import ClaudeBackend, parse_records
from app.ai.fake_backend import FakeBackend
from app.ai.types import ExtractedRecord, ExtractRequest, ExtractResult, SourceDocument

FIXTURE = Path(__file__).parent / "fixtures" / "extract_message.json"
USER_TEXT = (
    "Extract the records described in the instructions from the documents above. "
    "Write each record in the @@record … @@end format."
)


def _obj(value: Any) -> Any:
    if isinstance(value, dict):
        return SimpleNamespace(**{k: _obj(v) for k, v in value.items()})
    if isinstance(value, list):
        return [_obj(v) for v in value]
    return value


def _fixture_message(stop_reason: str = "end_turn") -> SimpleNamespace:
    message = _obj(json.loads(FIXTURE.read_text(encoding="utf-8")))
    message.stop_reason = stop_reason
    return message  # type: ignore[no-any-return]


def _text(text: str, citations: list[Any] | None = None) -> SimpleNamespace:
    return SimpleNamespace(type="text", text=text, citations=citations)


def _cit(start: int, end: int, cited: str = "x") -> SimpleNamespace:
    return SimpleNamespace(
        type="page_location",
        cited_text=cited,
        document_index=0,
        document_title="Letter",
        start_page_number=start,
        end_page_number=end,
    )


def _message(content: list[Any], stop_reason: str = "end_turn") -> SimpleNamespace:
    return SimpleNamespace(
        content=content,
        stop_reason=stop_reason,
        model="claude-opus-5-5",
        usage=SimpleNamespace(input_tokens=11, output_tokens=7),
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


def _request(max_records: int = 400) -> ExtractRequest:
    doc = SourceDocument(document_id=uuid4(), title="Letter", pdf_bytes=b"%PDF-1.7 hi")
    return ExtractRequest(
        task="notices", documents=[doc], instructions="Find records.", max_records=max_records
    )


async def test_records_parsed_with_their_citations(stub: type[_StubClient]) -> None:
    stub.message = _fixture_message()
    req = _request()
    result = await ClaudeBackend(api_key="k").extract(req)
    assert result.status == "done"
    assert (result.verification, result.retryable) == ("native", False)
    assert (result.model, result.input_tokens, result.output_tokens) == ("claude-opus-5-5", 120, 80)
    assert result.uncited_count == 1
    first, second = result.records
    assert first.fields == {
        "kind": "delay",
        "date": "2026-03-02",
        "summary": "Possession of site delayed by 12 days",
    }
    (cit,) = first.citations
    assert (cit.start_page, cit.end_page) == (2, 2)  # exclusive API end -> inclusive
    assert cit.document_id == req.documents[0].document_id
    # repeated key keeps the first; identical citations are de-duplicated
    assert second.fields["kind"] == "payment"
    assert len(second.citations) == 1
    assert (second.citations[0].start_page, second.citations[0].end_page) == (4, 4)


async def test_request_shape(stub: type[_StubClient]) -> None:
    stub.message = _fixture_message()
    req = _request()
    await ClaudeBackend(api_key="k").extract(req)
    kw = stub.last_kwargs
    assert kw["model"] == "claude-opus-5-5"
    assert kw["max_tokens"] == 64000
    assert kw["output_config"] == {"effort": "high"}
    assert kw["betas"] == ["server-side-fallback-2026-07-01"]
    assert kw["fallbacks"] == "default"
    assert kw["system"] == "Find records."
    for banned in ("thinking", "temperature", "top_p", "top_k"):
        assert banned not in kw
    doc_block, text_block = kw["messages"][0]["content"]
    assert doc_block["type"] == "document"
    assert doc_block["citations"] == {"enabled": True}
    assert text_block == {"type": "text", "text": USER_TEXT}


async def test_record_without_citation_is_counted_not_returned(stub: type[_StubClient]) -> None:
    stub.message = _message(
        [_text("@@record\na: one\n@@end\n@@record\na: two\n", None), _text("b: 2\n@@end", None)]
    )
    result = await ClaudeBackend(api_key="k").extract(_request())
    assert result.status == "done"
    assert result.records == []
    assert result.uncited_count == 2


async def test_record_split_across_text_blocks(stub: type[_StubClient]) -> None:
    stub.message = _message(
        [
            _text("@@rec", None),
            _text("ord\nsubject: Delay", [_cit(1, 2, "one")]),
            _text(" claim\nbody: line one\n", None),
            _text("line two\n\n", [_cit(3, 4, "two")]),
            _text("line three\n@@e", None),
            _text("nd\n", None),
        ]
    )
    result = await ClaudeBackend(api_key="k").extract(_request())
    (record,) = result.records
    assert record.fields == {
        "subject": "Delay claim",
        "body": "line one\nline two\n\nline three",
    }
    assert [c.cited_text for c in record.citations] == ["one", "two"]


async def test_text_outside_records_ignored(stub: type[_StubClient]) -> None:
    stub.message = _message(
        [
            _text("Intro: not a record\n", [_cit(1, 2, "intro")]),
            _text("@@record\nk: v\n@@end\n", [_cit(2, 3, "inside")]),
            _text("Trailing remark.", [_cit(5, 6, "outro")]),
        ]
    )
    result = await ClaudeBackend(api_key="k").extract(_request())
    (record,) = result.records
    assert record.fields == {"k": "v"}
    assert [c.cited_text for c in record.citations] == ["inside"]
    assert result.uncited_count == 0


async def test_zero_records_is_done(stub: type[_StubClient]) -> None:
    stub.message = _message([_text("Nothing relevant.", None)])
    result = await ClaudeBackend(api_key="k").extract(_request())
    assert (result.status, result.records, result.uncited_count) == ("done", [], 0)


async def test_refusal_maps_to_refused(stub: type[_StubClient]) -> None:
    stub.message = _message([], stop_reason="refusal")
    result = await ClaudeBackend(api_key="k").extract(_request())
    assert result.status == "refused"
    assert result.records == []


@pytest.mark.parametrize("stop_reason", ["max_tokens", "model_context_window_exceeded"])
async def test_stop_reason_max_tokens_is_answer_cut_off(
    stub: type[_StubClient], stop_reason: str
) -> None:
    stub.message = _fixture_message(stop_reason=stop_reason)
    result = await ClaudeBackend(api_key="k").extract(_request())
    assert result.status == "error"
    assert result.error_code == "answer_cut_off"
    assert result.records == []
    assert (result.input_tokens, result.output_tokens) == (120, 80)


def _status_error(status: int) -> anthropic.APIStatusError:
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    response = httpx2.Response(status, request=request)
    return anthropic.APIStatusError(f"status {status}", response=response, body=None)


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (_status_error(400), "document_too_large"),
        (_status_error(413), "document_too_large"),
        (_status_error(503), "ai_unavailable"),
        (
            anthropic.APIConnectionError(
                request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
            ),
            "ai_unavailable",
        ),
    ],
)
async def test_api_errors_map_like_ask(
    stub: type[_StubClient], error: Exception, code: str
) -> None:
    stub.message = error
    result = await ClaudeBackend(api_key="k").extract(_request())
    assert result.status == "error"
    assert result.error_code == code


async def test_max_records_keeps_first_and_logs_count_only(
    stub: type[_StubClient], caplog: pytest.LogCaptureFixture
) -> None:
    body = "".join(f"@@record\nn: secret{i}\n@@end\n" for i in range(5))
    stub.message = _message([_text(body, [_cit(1, 2)])])
    with caplog.at_level("WARNING"):
        result = await ClaudeBackend(api_key="k").extract(_request(max_records=3))
    assert [r.fields["n"] for r in result.records] == ["secret0", "secret1", "secret2"]
    assert result.uncited_count == 0
    assert "5" in caplog.text
    assert "secret" not in caplog.text


def test_parse_records_multiline_and_blank_lines() -> None:
    text = "@@record\nbody: first\n\nsecond\n\n\nthird\nsubject:  S  \n\n@@end"
    ((fields, _),) = parse_records(text, 10)
    assert fields == {"body": "first\n\nsecond\n\n\nthird", "subject": "S"}


def _fields(body: str, keys: frozenset[str] | None) -> dict[str, str]:
    ((fields, _),) = parse_records(f"@@record\n{body}\n@@end", 10, keys)
    return fields


def test_colon_inside_value_is_kept() -> None:
    assert _fields("body: Dear Sir: hello", None) == {"body": "Dear Sir: hello"}


@pytest.mark.parametrize("keys", [None, frozenset({"body", "subject"})])
def test_wrapped_lines_with_colons_stay_in_the_value(keys: frozenset[str] | None) -> None:
    value = "Dear Sir,\nTime of meeting: 08:00\n08:00 on site\nhttps://x\nPlease note"
    assert _fields(f"body: {value}", keys) == {"body": value}


def test_declared_key_after_body_starts_a_new_field() -> None:
    keys = frozenset({"body", "subject"})
    assert _fields("body: Hi\nmore\nSubject: Delay", keys) == {
        "body": "Hi\nmore",
        "subject": "Delay",
    }


def test_undeclared_key_line_stays_in_body() -> None:
    assert _fields("body: Hi\nSubject: Delay", frozenset({"body"})) == {
        "body": "Hi\nSubject: Delay"
    }


def test_terminal_key_keeps_key_like_lines_in_the_body() -> None:
    keys = frozenset({"reference", "addressee", "subject", "body"})
    body = (
        "We refer to your letter.\n\nSubject: Delay to Level 3\nAddressee: The Engineer\n"
        "reference: ENG/0456\n\nWe give notice."
    )
    text = f"@@record\nsubject: Notice of Claim\nbody: {body}\n@@end"
    ((fields, _),) = parse_records(text, 1, keys, terminal_key="body")
    assert fields == {"subject": "Notice of Claim", "body": body}
    # Without it the usual rule applies: a declared key starts a new field.
    ((plain, _),) = parse_records(text, 1, keys)
    assert plain["body"] == "We refer to your letter."


def test_first_line_that_is_not_a_key_is_ignored() -> None:
    assert _fields("stray text\nk: v", None) == {"k": "v"}


async def test_extract_passes_keys_to_the_parser(stub: type[_StubClient]) -> None:
    stub.message = _message([_text("@@record\nbody: Hi\nSubject: x\n@@end", [_cit(1, 2)])])
    req = _request()
    req.keys = frozenset({"body"})
    result = await ClaudeBackend(api_key="k").extract(req)
    assert result.records[0].fields == {"body": "Hi\nSubject: x"}


async def test_extract_passes_terminal_key_to_the_parser(stub: type[_StubClient]) -> None:
    stub.message = _message([_text("@@record\nbody: Hi\nsubject: x\n@@end", [_cit(1, 2)])])
    req = _request()
    req.keys = frozenset({"body", "subject"})
    req.terminal_key = "body"
    result = await ClaudeBackend(api_key="k").extract(req)
    assert result.records[0].fields == {"body": "Hi\nsubject: x"}


async def test_fake_backend_extract_script() -> None:
    doc = SourceDocument(document_id=uuid4(), title="A", pdf_bytes=b"")
    scripted = ExtractResult("done", [ExtractedRecord({"k": "v"}, [])], 2, "fake", 1, 2)
    backend = FakeBackend(extract_script={"t": scripted})
    assert await backend.extract(ExtractRequest("t", [doc], "i")) is scripted
    default = await backend.extract(ExtractRequest("other", [doc], "i"))
    assert default.status == "done"
    (record,) = default.records
    assert record.fields == {"note": "fake"}
    assert (record.citations[0].document_id, record.citations[0].start_page) == (doc.document_id, 1)
    assert len(backend.extract_requests) == 2
