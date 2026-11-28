"""``OpenAICompatibleBackend``: wire format, error mapping, and quote-and-verify.

Every test runs against ``StubProvider`` (an ``httpx.MockTransport``): no network, no cost.
"""

import asyncio
import base64
import json
import logging
from collections.abc import Sequence
from typing import Any
from uuid import uuid4

import httpx
import pytest
from fpdf import FPDF

from app.ai import jobs, openai_backend
from app.ai.claude_backend import EXTRACT_USER_TEXT, _match_text, _matched_pairs
from app.ai.openai_backend import QV_INSTRUCTIONS, QV_PROMPT_VERSION, OpenAICompatibleBackend
from app.ai.types import (
    AskRequest,
    ExtractRequest,
    MatchItem,
    MatchRequest,
    SourceDocument,
)
from tests.ai.stub_provider import StubProvider, chat, status

KEY = "sk-test-provider-key-0123456789-SECRET"
BASE = "https://provider.test/v1"

P1 = "Clause 1. The Contractor shall complete the Works within 365 days of the Commencement Date."
P2 = "Clause 2. The Employer shall pay each interim certificate within 56 days of receipt."
P3 = "Clause 3. Any dispute shall be referred to the Dispute Adjudication Board first."
P4 = "Clause 4. The Engineer shall respond to each notice within 14 days of receiving it."
PAGES = [P1, P2, P3, P4]

Q1 = "The Contractor shall complete the Works within 365 days"
Q2 = "The Employer shall pay each interim certificate within 56 days"
Q3 = "Any dispute shall be referred to the Dispute Adjudication Board"


def _pdf(pages: Sequence[str | None]) -> bytes:
    """One page per entry: text, or ``None`` for a page with only a drawn rectangle (scanned)."""
    pdf = FPDF(format="A4")
    pdf.set_font("Helvetica", size=10)
    for text in pages:
        pdf.add_page()
        if text is None:
            pdf.rect(20, 20, 50, 50, style="F")
        else:
            pdf.multi_cell(0, 6, text)
    return bytes(pdf.output())


def _doc(pages: Sequence[str | None] | None = None, title: str = "Contract") -> SourceDocument:
    return SourceDocument(document_id=uuid4(), title=title, pdf_bytes=_pdf(pages or PAGES))


def _backend(stub: StubProvider, **over: Any) -> OpenAICompatibleBackend:
    kwargs: dict[str, Any] = {
        "base_url": BASE,
        "api_key": KEY,
        "model": "m-configured",
        "context_tokens": 100_000,
        "transport": stub.transport(),
    }
    kwargs.update(over)
    return OpenAICompatibleBackend(**kwargs)


def _ask(*docs: SourceDocument, question: str = "When must the Employer pay?") -> AskRequest:
    return AskRequest(
        question=question,
        documents=list(docs) or [_doc()],
        instructions="Answer from the contract.",
        task="ask_document",
    )


def _extract(*docs: SourceDocument, max_records: int = 400) -> ExtractRequest:
    return ExtractRequest(
        task="notice_register",
        documents=list(docs) or [_doc()],
        instructions="Find every duty.",
        max_records=max_records,
    )


# --- ping --------------------------------------------------------------------------------


async def test_ping_ok_sends_one_tiny_call() -> None:
    stub = StubProvider(chat("p"))
    backend = _backend(stub)
    assert await backend.ping() is None
    await backend.aclose()
    (request,) = stub.requests
    assert str(request.url) == f"{BASE}/chat/completions"
    assert request.method == "POST"
    assert request.headers["authorization"] == f"Bearer {KEY}"
    assert request.headers["content-type"] == "application/json"
    body = json.loads(request.content)
    assert body["max_tokens"] == 1
    assert body["model"] == "m-configured"
    assert body["messages"] == [{"role": "user", "content": "ping"}]


@pytest.mark.parametrize(
    ("reply", "code"),
    [
        (status(401, '{"error": {"message": "bad key sk-echo"}}'), "authentication_error"),
        (status(403), "permission_error"),
        (status(404), "not_found_error"),
        (status(429), "rate_limit_error"),
        (status(400), "invalid_request_error"),
        (status(422), "invalid_request_error"),
        (status(500), "api_error"),
        (status(503), "api_error"),
        (status(302, headers={"location": "https://elsewhere.test/"}), "unexpected_response"),
        (status(200, "<html>hi</html>"), "unexpected_response"),
        (status(200, "{}"), "unexpected_response"),
        (status(200, "[1, 2]"), "unexpected_response"),
        (status(204), "unexpected_response"),
    ],
)
async def test_ping_maps_failures_to_an_error_type(reply: httpx.Response, code: str) -> None:
    stub = StubProvider(reply)
    assert await _backend(stub).ping() == code
    assert len(stub.requests) == 1


@pytest.mark.parametrize(
    "exc",
    [
        httpx.ConnectError("refused"),
        httpx.ReadTimeout("slow"),
        httpx.ConnectTimeout("slow"),
        httpx.RemoteProtocolError("broken"),
    ],
)
async def test_ping_connection_failures(exc: Exception) -> None:
    assert await _backend(StubProvider(exc)).ping() == "connection_error"


async def test_no_key_sends_no_authorization_header() -> None:
    stub = StubProvider(chat("p"))
    assert await _backend(stub, api_key=None).ping() is None
    assert "authorization" not in stub.requests[0].headers


# --- match -------------------------------------------------------------------------------


async def test_match_uses_the_claude_item_lists_and_parser() -> None:
    reply = (
        "@@record\nleft: L1\nright: R2\nconfidence: high\nreason: Same activity.\n@@end\n"
        "@@record\nleft: L9\nright: R1\nconfidence: high\nreason: Unknown alias.\n@@end\n"
        "@@record\nleft: L2\nright: R1\nconfidence: low\nreason: Maybe.\n@@end\n"
    )
    stub = StubProvider(chat(reply))
    req = MatchRequest(
        task="pmo_link_match",
        left=[MatchItem("a", "Pour slab"), MatchItem("b", "Steel frame")],
        right=[MatchItem("x", "Frame cost"), MatchItem("y", "Concrete cost")],
        instructions="Match activities to costs.",
    )
    result = await _backend(stub).match(req)
    assert result.status == "done"
    assert result.pairs == _matched_pairs(reply, req)
    assert [(p.left_key, p.right_key) for p in result.pairs] == [("a", "y"), ("b", "x")]
    assert (result.model, result.input_tokens, result.output_tokens) == ("m-configured", 120, 30)
    assert stub.system_text() == "Match activities to costs."
    assert stub.user_text() == _match_text(req)


async def test_match_failure_is_an_error_result() -> None:
    req = MatchRequest(task="t", left=[], right=[], instructions="i")
    result = await _backend(StubProvider(status(503))).match(req)
    assert (result.status, result.error_code, result.retryable) == ("error", "ai_unavailable", True)


# --- the request -------------------------------------------------------------------------


async def test_request_carries_page_text_and_markers_never_pdf_bytes() -> None:
    doc_a = _doc([P1, P2], title="General Conditions")
    doc_b = _doc([P3], title="Particular Conditions")
    stub = StubProvider(chat(f"Paid in 56 days.\n@@quote 1 2 {Q2}"))
    req = _ask(doc_a, doc_b)
    await _backend(stub).ask(req)
    (request,) = stub.requests
    raw = request.content
    body = json.loads(raw)
    assert set(body) == {"model", "messages", "stream", "temperature"}
    assert (body["model"], body["stream"], body["temperature"]) == ("m-configured", False, 0)
    assert [m["role"] for m in body["messages"]] == ["system", "user"]
    for doc in (doc_a, doc_b):
        assert doc.pdf_bytes not in raw
        assert base64.b64encode(doc.pdf_bytes) not in raw
        assert doc.pdf_bytes[:64] not in raw
        assert str(doc.document_id).encode() not in raw
    assert b"%PDF" not in raw
    user = stub.user_text()
    for marker in (
        "[[document 1: General Conditions]]",
        "[[doc 1 page 1]]\n",
        "[[doc 1 page 2]]\n",
        "[[document 2: Particular Conditions]]",
        "[[doc 2 page 1]]\n",
        "[[end]]",
    ):
        assert marker in user, marker
    assert "interim certificate" in user
    assert user.rstrip().endswith("When must the Employer pay?")
    system = stub.system_text()
    assert system.startswith("Answer from the contract.")
    assert QV_INSTRUCTIONS in system


def test_prompt_version_is_the_one_in_jobs() -> None:
    assert QV_PROMPT_VERSION is jobs.QV_PROMPT_VERSION
    for words in ("@@quote", "@@refuse", "discarded", "five words"):
        assert words in QV_INSTRUCTIONS


async def test_scanned_or_unreadable_document_makes_no_request() -> None:
    for doc in (
        _doc([P1, None]),
        SourceDocument(document_id=uuid4(), title="Bad", pdf_bytes=b"not a pdf"),
    ):
        stub = StubProvider(chat("x"))
        backend = _backend(stub)
        asked = await backend.ask(_ask(_doc(), doc))
        extracted = await backend.extract(_extract(_doc(), doc))
        for result in (asked, extracted):
            assert result.status == "error"
            assert result.error_code == "scanned_needs_claude"
            assert (result.input_tokens, result.output_tokens) == (0, 0)
        assert stub.requests == []


async def test_document_over_the_context_size_makes_no_request() -> None:
    long_pages = [P1 * 20, P2 * 20, P3 * 20]
    stub = StubProvider(chat("x"))
    backend = _backend(stub, context_tokens=1000)
    asked = await backend.ask(_ask(_doc(long_pages)))
    extracted = await backend.extract(_extract(_doc([P1]), _doc(long_pages)))
    for result in (asked, extracted):
        assert (result.status, result.error_code) == ("error", "document_too_large")
    assert stub.requests == []


# --- ask: quote-and-verify -----------------------------------------------------------------


async def test_ask_with_correct_quotes_returns_cited_parts() -> None:
    reply = (
        f"The Employer pays within 56 days.\n@@quote 1 2 {Q2}\n\n"
        f"The Works take 365 days.\n@@quote 1 1 “{Q1}”\n@@quote 1 2 {Q1}"
    )
    stub = StubProvider(chat(reply, model="m-configured-0711"))
    req = _ask()
    result = await _backend(stub).ask(req)
    assert result.status == "answered"
    assert result.verification == "quotes"
    assert (result.model, result.input_tokens, result.output_tokens) == (
        "m-configured-0711",
        120,
        30,
    )
    assert [p.text for p in result.parts] == [
        "The Employer pays within 56 days.",
        "The Works take 365 days.",
    ]
    (c,) = result.parts[0].citations
    assert (c.document_id, c.document_title) == (req.documents[0].document_id, "Contract")
    assert (c.start_page, c.end_page, c.cited_text) == (2, 2, Q2)
    # cited one page off, found on the real page; written with curly quotes, kept as written
    pages = [(c.start_page, c.end_page) for c in result.parts[1].citations]
    assert pages == [(1, 1), (1, 1)]
    assert result.parts[1].citations[0].cited_text == f"“{Q1}”"


async def test_quotes_after_a_blank_line_attach_to_the_paragraph_before() -> None:
    reply = f"The Employer pays within 56 days.\n\n@@quote 1 2 {Q2}\n\n\n@@quote 1 3 {Q3}"
    result = await _backend(StubProvider(chat(reply))).ask(_ask())
    assert result.status == "answered"
    (part,) = result.parts
    assert part.text == "The Employer pays within 56 days."
    assert [c.start_page for c in part.citations] == [2, 3]


async def test_quote_lines_in_code_fences_and_lists_are_accepted() -> None:
    reply = (
        f"Payment is due in 56 days.\n```\n@@quote 1 2 {Q2}\n```\n\n"
        f"Disputes go to the board.\n- @@quote 1 3 {Q3}\n\n"
        f"The Works take a year.\n* `@@QUOTE 1 1 {Q1}`"
    )
    result = await _backend(StubProvider(chat(reply))).ask(_ask())
    assert result.status == "answered", result
    assert [p.text for p in result.parts] == [
        "Payment is due in 56 days.",
        "Disputes go to the board.",
        "The Works take a year.",
    ]
    assert [p.citations[0].start_page for p in result.parts] == [2, 3, 1]


@pytest.mark.parametrize(
    "bad_line",
    [
        f"@@quote page 2 {Q2}",
        f"@@quote 1 {Q2}",
        "@@quote 1 2",
        f"@@quote1 2 {Q2}",
        f"@@quote 1 9999999999 {Q2}",
    ],
)
async def test_unparseable_quote_line_is_dropped(bad_line: str) -> None:
    good = f"The Works take 365 days.\n@@quote 1 1 {Q1}\n\n"
    stub = StubProvider(chat(f"{good}Payment is due in 56 days.\n{bad_line}"))
    result = await _backend(stub).ask(_ask())
    assert (result.status, result.error_code, result.parts) == ("error", "answer_not_verified", [])
    assert (result.input_tokens, result.output_tokens) == (120, 30)
    # the line is never shown as text either: with a valid quote beside it, the part passes
    stub = StubProvider(chat(f"Payment is due.\n{bad_line}\n@@quote 1 2 {Q2}"))
    result = await _backend(stub).ask(_ask())
    assert result.status == "answered"
    assert result.parts[0].text == "Payment is due."


async def test_quote_citing_an_unknown_document_is_dropped() -> None:
    reply = f"Payment is due in 56 days.\n@@quote 9 2 {Q2}"
    result = await _backend(StubProvider(chat(reply))).ask(_ask())
    assert (result.status, result.error_code) == ("error", "answer_not_verified")
    reply = f"Payment is due in 56 days.\n@@quote 9 2 {Q2}\n@@quote 1 2 {Q2}"
    result = await _backend(StubProvider(chat(reply))).ask(_ask())
    assert result.status == "answered"
    assert len(result.parts[0].citations) == 1


@pytest.mark.parametrize("reply", ["@@refuse", "  @@REFUSE \n", "\n@@Refuse"])
async def test_refuse_is_refused(reply: str) -> None:
    result = await _backend(StubProvider(chat(reply))).ask(_ask())
    assert (result.status, result.parts, result.input_tokens) == ("refused", [], 120)


async def test_refuse_mixed_with_text_is_not_a_refusal() -> None:
    for reply in (
        "@@refuse\nThe documents do not say.",
        f"Payment is due in 56 days.\n@@quote 1 2 {Q2}\n\n@@refuse",
    ):
        result = await _backend(StubProvider(chat(reply))).ask(_ask())
        assert (result.status, result.error_code) == ("error", "answer_not_verified")


async def test_one_part_with_an_invented_quote_fails_the_whole_answer() -> None:
    reply = (
        f"Payment is due in 56 days.\n@@quote 1 2 {Q2}\n\n"
        "Late payment earns interest.\n"
        "@@quote 1 2 The Employer shall pay interest on late payments at five percent"
    )
    result = await _backend(StubProvider(chat(reply))).ask(_ask())
    assert result.status == "error"
    assert result.error_code == "answer_not_verified"
    assert result.parts == []
    assert result.verification is None
    assert (result.input_tokens, result.output_tokens) == (120, 30)
    assert result.error_message and "Late payment" not in result.error_message


@pytest.mark.parametrize(
    "quote_line",
    [
        "@@quote 1 2 The Employer must pay every interim certificate within 56 days",  # paraphrase
        f"@@quote 1 4 {Q2}",  # real passage, cited two pages away
        f"@@quote 1 2 {Q2[:15]}",  # too short
        "@@quote 1 2 The Employer shall pay ... within 56 days of receipt",  # ellipsis
    ],
)
async def test_quote_that_is_not_on_the_cited_page_is_not_verified(quote_line: str) -> None:
    reply = f"Payment is due in 56 days.\n{quote_line}"
    result = await _backend(StubProvider(chat(reply))).ask(_ask())
    assert (result.status, result.error_code, result.parts) == ("error", "answer_not_verified", [])


async def test_reply_with_only_quotes_or_nothing_is_not_verified() -> None:
    for reply in (f"@@quote 1 2 {Q2}", "```\n```", "   "):
        result = await _backend(StubProvider(chat(reply))).ask(_ask())
        assert result.status == "error"
        assert result.error_code in ("answer_not_verified", "ai_unavailable")
        assert result.parts == []


async def test_arabic_quote_differing_only_in_marks_and_letter_forms_verifies(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page = "المادة الخامسة: يلتزمُ المقاولُ بإنجازِ الأعمالِ خلال مئة يوم من تاريخ تسلّم الموقع."
    monkeypatch.setattr(openai_backend, "page_texts", lambda _: [page])
    doc = SourceDocument(document_id=uuid4(), title="العقد", pdf_bytes=b"%PDF-1.7 arabic")
    same = "@@quote 1 1 يلتزم المقاول بانجاز الاعمال خلال مئة يوم"
    result = await _backend(StubProvider(chat(f"مدة الإنجاز مئة يوم.\n{same}"))).ask(_ask(doc))
    assert result.status == "answered"
    assert result.parts[0].citations[0].document_title == "العقد"
    other = "@@quote 1 1 يلتزم المقاول بانجاز الاعمال خلال مائتي يوم"
    result = await _backend(StubProvider(chat(f"مدة الإنجاز مئتا يوم.\n{other}"))).ask(_ask(doc))
    assert (result.status, result.error_code) == ("error", "answer_not_verified")


# --- provider failures ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "reply",
    [
        status(200, ""),
        status(200, "<html>"),
        status(200, "{}"),
        status(200, '{"id": "x", "model": "m"}'),
        status(200, '{"choices": []}'),
        status(200, '{"choices": [{"message": {"content": null}, "finish_reason": "stop"}]}'),
        status(200, '{"choices": [{"message": {"content": ""}, "finish_reason": "stop"}]}'),
        status(200, '{"choices": [{"message": {"content": ["a"]}}]}'),
        status(200, '{"choices": [{"text": "legacy"}]}'),
        status(200, '{"choices": ["x"]}'),
        status(200, '"just a string"'),
        status(200, "[" * 100_000),
        status(200, b"\xff\xfe\x00bad".decode("latin-1")),
    ],
)
async def test_malformed_provider_output_is_ai_unavailable(reply: httpx.Response) -> None:
    backend = _backend(StubProvider(reply))
    for result in (
        await backend.ask(_ask()),
        await backend.extract(_extract()),
        await backend.match(MatchRequest(task="t", left=[], right=[], instructions="i")),
    ):
        assert (result.status, result.error_code) == ("error", "ai_unavailable")
        assert result.retryable is False


@pytest.mark.parametrize(
    ("reply", "retryable"),
    [
        (status(429), True),
        (status(500), True),
        (status(502), True),
        (status(503), True),
        (httpx.ReadTimeout("slow"), True),
        (httpx.ConnectTimeout("slow"), True),
        (httpx.ConnectError("refused"), True),
        (status(400), False),
        (status(401), False),
        (status(403), False),
        (status(404), False),
        (status(302, headers={"location": "https://elsewhere.test/v1/chat/completions"}), False),
        (status(200, "not json"), False),
    ],
)
async def test_retryable_marks_transient_failures(
    reply: httpx.Response | Exception, retryable: bool
) -> None:
    backend = _backend(StubProvider(reply))
    for result in (await backend.ask(_ask()), await backend.extract(_extract())):
        assert (result.status, result.error_code) == ("error", "ai_unavailable")
        assert result.retryable is retryable
        message = getattr(result, "error_message", None)
        assert message is None or "unavailable" in message


async def test_redirect_is_not_followed() -> None:
    stub = StubProvider(
        status(302, headers={"location": "https://elsewhere.test/v1/chat/completions"}),
        chat(f"Paid.\n@@quote 1 2 {Q2}"),
    )
    backend = _backend(stub)
    result = await backend.ask(_ask())
    assert (result.status, result.error_code) == ("error", "ai_unavailable")
    assert len(stub.requests) == 1


@pytest.mark.parametrize("finish_reason", ["length", "content_filter", "tool_calls"])
async def test_answer_stopped_early_is_cut_off(finish_reason: str) -> None:
    reply = chat(f"Paid in 56 days.\n@@quote 1 2 {Q2}", finish_reason=finish_reason)
    backend = _backend(StubProvider(reply))
    for result in (await backend.ask(_ask()), await backend.extract(_extract())):
        assert (result.status, result.error_code) == ("error", "answer_cut_off")
        assert (result.input_tokens, result.output_tokens) == (120, 30)
        assert result.retryable is False


async def test_missing_finish_reason_is_accepted() -> None:
    reply = chat(f"Paid in 56 days.\n@@quote 1 2 {Q2}", finish_reason=None)
    assert (await _backend(StubProvider(reply)).ask(_ask())).status == "answered"


async def test_missing_usage_is_zero_with_a_warning_naming_no_content(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    reply = chat(f"Paid in 56 days.\n@@quote 1 2 {Q2}", usage=None, model=None)
    result = await _backend(StubProvider(reply)).ask(_ask())
    assert result.status == "answered"
    assert (result.input_tokens, result.output_tokens) == (0, 0)
    assert result.model == "m-configured"
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert "56 days" not in caplog.text and "Employer" not in caplog.text


async def test_odd_model_and_usage_fields_fall_back() -> None:
    reply = chat(
        f"Paid in 56 days.\n@@quote 1 2 {Q2}",
        model=["not", "a", "string"],
        usage={"prompt_tokens": "12", "completion_tokens": True},
    )
    result = await _backend(StubProvider(reply)).ask(_ask())
    assert (result.model, result.input_tokens, result.output_tokens) == ("m-configured", 0, 0)


async def test_provider_error_body_never_reaches_logs_or_result(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    sentence = "The Employer shall pay each interim certificate"

    def echo(request: httpx.Request) -> httpx.Response:
        body = {"error": {"message": f"{request.headers['authorization']} {sentence}"}}
        return httpx.Response(500, json=body)

    backend = _backend(StubProvider(echo))
    results = [
        await backend.ask(_ask()),
        await backend.extract(_extract()),
        await backend.ping(),
    ]
    assert results[2] == "api_error"
    for needle in (KEY, sentence, "interim certificate", "Bearer"):
        assert needle not in caplog.text, needle
        assert needle not in repr(results), needle
    assert "500" in caplog.text


async def test_exception_carrying_the_key_never_reaches_logs(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    leaky = f"https://user:{KEY}@provider.test/v1?key={KEY} {P2}"
    for exc in (httpx.ConnectError(leaky), httpx.ReadTimeout(leaky), ValueError(leaky)):
        backend = _backend(StubProvider(exc))
        results = [
            await backend.ask(_ask()),
            await backend.extract(_extract()),
            await backend.ping(),
        ]
        assert KEY not in caplog.text and "interim certificate" not in caplog.text
        assert KEY not in repr(results)
    assert "ConnectError" in caplog.text


async def test_no_exception_escapes_a_broken_transport() -> None:
    def explode(request: httpx.Request) -> httpx.Response:
        raise RuntimeError("transport bug")

    backend = _backend(StubProvider(explode))
    assert (await backend.ask(_ask())).error_code == "ai_unavailable"
    assert (await backend.extract(_extract())).error_code == "ai_unavailable"
    req = MatchRequest(task="t", left=[], right=[], instructions="i")
    assert (await backend.match(req)).error_code == "ai_unavailable"
    assert isinstance(await backend.ping(), str)


async def test_concurrent_calls_share_one_client() -> None:
    stub = StubProvider(chat(f"Paid in 56 days.\n@@quote 1 2 {Q2}"))
    backend = _backend(stub)
    results = await asyncio.gather(*(backend.ask(_ask()) for _ in range(5)))
    assert [r.status for r in results] == ["answered"] * 5
    assert len(stub.requests) == 5
    await backend.aclose()


async def test_aclose_closes_the_client() -> None:
    backend = _backend(StubProvider(chat("p")))
    await backend.aclose()
    assert await backend.ping() == "connection_error"


# --- extract -----------------------------------------------------------------------------


async def test_extract_keeps_quoted_records_and_counts_the_rest() -> None:
    reply = (
        "Here are the duties.\n"
        "@@record\nparty: Employer\nduty: Pay each certificate.\n"
        f"@@quote 1 2 {Q2}\n@@end\n"
        "@@record\nparty: Contractor\nduty: Finish on time.\n@@end\n"
        f"@@quote 1 1 {Q1}\n"  # outside any record: belongs to none
        "@@record\nparty: Engineer\nduty: Invented duty.\n"
        "@@quote 1 4 The Engineer shall approve all drawings within two days\n@@end\n"
        "@@record\nparty: Board\nduty: Decide disputes.\n"
        f"- @@quote 1 3 {Q3}\n"
        "@@quote 1 3 Clause 3: Any dispute shall be referred to the Board\n"  # not on the page
        "@@quote 1 3 referred to the Dispute Adjudication Board first\n@@end"
    )
    stub = StubProvider(chat(reply, model="m-configured-0711"))
    req = _extract()
    result = await _backend(stub).extract(req)
    assert result.status == "done"
    assert result.verification == "quotes"
    assert result.uncited_count == 2
    assert [r.fields for r in result.records] == [
        {"party": "Employer", "duty": "Pay each certificate."},
        {"party": "Board", "duty": "Decide disputes."},
    ]
    (c,) = result.records[0].citations
    assert (c.document_id, c.start_page, c.end_page, c.cited_text) == (
        req.documents[0].document_id,
        2,
        2,
        Q2,
    )
    assert [c.start_page for c in result.records[1].citations] == [3, 3]
    assert (result.model, result.input_tokens) == ("m-configured-0711", 120)
    assert stub.user_text().rstrip().endswith(EXTRACT_USER_TEXT)


async def test_extract_quote_lines_never_leak_into_a_terminal_field() -> None:
    reply = (
        "@@record\nsubject: Notice of delay\nbody: Dear Engineer,\n\nWe give notice.\n"
        "@@quote 1 4 The Engineer shall respond to each notice within 14 days\n@@end"
    )
    req = _extract(_doc())
    req.keys, req.terminal_key = frozenset({"subject", "body"}), "body"
    result = await _backend(StubProvider(chat(reply))).extract(req)
    assert result.status == "done"
    (record,) = result.records
    assert record.fields == {
        "subject": "Notice of delay",
        "body": "Dear Engineer,\n\nWe give notice.",
    }


async def test_extract_refuse_is_done_with_no_records() -> None:
    result = await _backend(StubProvider(chat("@@refuse"))).extract(_extract())
    assert (result.status, result.records, result.uncited_count) == ("done", [], 0)


async def test_extract_two_documents_two_requests_merged_in_order() -> None:
    doc_a = _doc([P1, P2], title="Conditions")
    doc_b = _doc([P3, P4], title="Letter")
    first = chat(
        f"@@record\nduty: Pay.\n@@quote 1 2 {Q2}\n@@end\n@@record\nduty: Unquoted.\n@@end",
        model="m-configured-a",
        usage={"prompt_tokens": 100, "completion_tokens": 10},
    )
    second = chat(
        f"@@record\nduty: Refer disputes.\n@@quote 1 1 {Q3}\n@@end",
        model="m-configured-b",
        usage={"prompt_tokens": 200, "completion_tokens": 20},
    )
    stub = StubProvider(first, second)
    result = await _backend(stub).extract(_extract(doc_a, doc_b))
    assert len(stub.requests) == 2
    assert "[[document 1: Conditions]]" in stub.user_text(0)
    assert "Letter" not in stub.user_text(0) and "Adjudication" not in stub.user_text(0)
    assert "[[document 1: Letter]]" in stub.user_text(1)
    assert "[[document 2" not in stub.user_text(1) and "interim" not in stub.user_text(1)
    assert result.status == "done"
    assert [r.fields["duty"] for r in result.records] == ["Pay.", "Refer disputes."]
    assert [r.citations[0].document_id for r in result.records] == [
        doc_a.document_id,
        doc_b.document_id,
    ]
    assert result.records[1].citations[0].document_title == "Letter"
    assert result.uncited_count == 1
    assert (result.model, result.input_tokens, result.output_tokens) == ("m-configured-b", 300, 30)


async def test_extract_second_request_failing_fails_the_whole_result() -> None:
    first = chat(
        f"@@record\nduty: Pay.\n@@quote 1 2 {Q2}\n@@end",
        usage={"prompt_tokens": 100, "completion_tokens": 10},
    )
    stub = StubProvider(first, status(503))
    result = await _backend(stub).extract(_extract(_doc([P1, P2]), _doc([P3])))
    assert (result.status, result.error_code, result.records) == ("error", "ai_unavailable", [])
    assert (result.input_tokens, result.output_tokens) == (100, 10)
    assert result.retryable is True
    cut = chat("@@record\nduty: x", finish_reason="length")
    stub = StubProvider(first, cut)
    result = await _backend(stub).extract(_extract(_doc([P1, P2]), _doc([P3])))
    assert (result.status, result.error_code) == ("error", "answer_cut_off")
    assert (result.input_tokens, result.output_tokens) == (220, 40)


async def test_extract_stops_at_max_records() -> None:
    record = f"@@record\nduty: Pay.\n@@quote 1 2 {Q2}\n@@end\n"
    stub = StubProvider(chat(record * 3))
    result = await _backend(stub).extract(_extract(_doc(), _doc(), max_records=2))
    assert len(result.records) == 2
    assert len(stub.requests) == 1  # full after the first document: no second call


# --- fix round 1 -------------------------------------------------------------------------


async def test_text_after_a_quote_line_is_a_new_part_needing_its_own_quote() -> None:
    reply = f"Claim A.\n@@quote 1 1 {Q1}\nThe contractor is not liable for any delay."
    result = await _backend(StubProvider(chat(reply))).ask(_ask())
    assert (result.status, result.error_code, result.parts) == ("error", "answer_not_verified", [])


@pytest.mark.parametrize(
    "reply",
    [
        f"@@quote 1 1 {Q1}\nThe contractor is not liable for any delay.",
        f"The Works take 365 days.\n@@quote 1 1 {Q1}\n\n@@quote 1 2 {Q2}\nNo delay damages.",
    ],
)
async def test_a_quote_line_first_in_a_chunk_does_not_cite_the_text_after_it(reply: str) -> None:
    result = await _backend(StubProvider(chat(reply))).ask(_ask())
    assert (result.status, result.error_code, result.parts) == ("error", "answer_not_verified", [])


async def test_text_quote_text_quote_in_one_paragraph_gives_two_parts() -> None:
    reply = f"The Works take 365 days.\n@@quote 1 1 {Q1}\nPayment is due.\n@@quote 1 2 {Q2}"
    result = await _backend(StubProvider(chat(reply))).ask(_ask())
    assert result.status == "answered"
    assert [p.text for p in result.parts] == ["The Works take 365 days.", "Payment is due."]
    assert [[c.start_page for c in p.citations] for p in result.parts] == [[1], [2]]


async def test_a_long_quote_line_parses_fast() -> None:
    import time

    from app.ai.openai_backend import _quote_line

    for line in ("@@quote 1 1 a" + " " * 40000 + "x", "@@quote 1 1 " + "a " * 20000 + "!"):
        started = time.perf_counter()
        assert _quote_line(line) == (True, None)  # over the length cap: ignored
        assert time.perf_counter() - started < 0.1
    started = time.perf_counter()
    is_quote, quote = _quote_line("@@quote 1 1 a" + " " * 3000 + "x   ")
    assert time.perf_counter() - started < 0.1
    assert is_quote and quote is not None and quote.text.endswith("x")


async def test_unencodable_request_makes_no_request_and_is_not_retryable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(openai_backend, "page_texts", lambda _: [P1 + " \ud800 lone surrogate"])
    stub = StubProvider(chat("x"))
    result = await _backend(stub).ask(_ask())
    assert (result.error_code, result.retryable) == ("ai_unavailable", False)
    assert stub.requests == []


@pytest.mark.parametrize(
    ("exc", "retryable"),
    [
        (httpx.ConnectError("x"), True),
        (httpx.ReadError("x"), True),
        (httpx.WriteTimeout("x"), True),
        (httpx.PoolTimeout("x"), True),
        (httpx.UnsupportedProtocol("x"), False),
        (httpx.InvalidURL("x"), False),
        (RuntimeError("x"), False),
        (UnicodeEncodeError("ascii", "é", 0, 1, "x"), False),
    ],
)
async def test_only_transport_errors_are_retryable(exc: Exception, retryable: bool) -> None:
    result = await _backend(StubProvider(exc)).ask(_ask())
    assert (result.error_code, result.retryable) == ("ai_unavailable", retryable)


async def test_invalid_url_and_closed_client_are_not_retryable() -> None:
    stub = StubProvider(chat("x"))
    bad = _backend(stub, base_url="https://provider.test/\x00v1")  # httpx.InvalidURL
    result = await bad.ask(_ask())
    assert (result.error_code, result.retryable) == ("ai_unavailable", False)
    closed = _backend(stub)
    await closed.aclose()
    result = await closed.ask(_ask())
    assert (result.error_code, result.retryable) == ("ai_unavailable", False)
    assert stub.requests == []


@pytest.mark.parametrize(
    ("reported", "shown"),
    [
        ("m-configured", "m-configured"),
        ("m-configured-2024-08-06", "m-configured-2024-08-06"),
        ("other-model", "m-configured"),
        (f"Bearer {KEY}", "m-configured"),
        ("m-configured" + "x" * 300, "m-configured"),
    ],
)
async def test_reported_model_is_used_only_when_it_extends_the_configured_one(
    reported: str, shown: str
) -> None:
    def echo(request: httpx.Request) -> httpx.Response:
        content = f"Paid in 56 days.\n@@quote 1 2 {Q2}"
        model = reported.replace(f"Bearer {KEY}", request.headers["authorization"])
        return chat(content, model=model)

    result = await _backend(StubProvider(echo)).ask(_ask())
    assert result.status == "answered"
    assert result.model == shown
    assert KEY not in repr(result)


async def test_total_deadline_is_retryable() -> None:
    async def slow(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(5)
        return chat("late")

    backend = OpenAICompatibleBackend(
        base_url=BASE,
        api_key=KEY,
        model="m",
        context_tokens=100_000,
        transport=httpx.MockTransport(slow),
        deadline_seconds=0.05,
    )
    started = asyncio.get_running_loop().time()
    result = await backend.ask(_ask())
    assert asyncio.get_running_loop().time() - started < 2
    assert (result.error_code, result.retryable) == ("ai_unavailable", True)
    assert await backend.ping() == "connection_error"


async def test_oversized_response_body_is_refused() -> None:
    big = chat("x" * 5000)

    async def chunks() -> Any:
        for _ in range(10):
            yield b"x" * 500

    unsized = httpx.Response(200, content=chunks())
    for reply in (big, unsized):
        stub = StubProvider(reply)
        result = await _backend(stub, max_response_bytes=1000).ask(_ask())
        assert (result.error_code, result.retryable) == ("ai_unavailable", False)
    small = chat(f"Paid in 56 days.\n@@quote 1 2 {Q2}")
    result = await _backend(StubProvider(small), max_response_bytes=10_000).ask(_ask())
    assert result.status == "answered"


async def test_4xx_logs_status_and_error_type(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    await _backend(StubProvider(status(401, "nope SECRET-BODY"))).ask(_ask())
    assert "401" in caplog.text and "authentication_error" in caplog.text
    assert "SECRET-BODY" not in caplog.text
