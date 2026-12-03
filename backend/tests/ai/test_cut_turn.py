"""The estimated token use of a converse turn cut short (``app.ai.cut_turn``)."""

import io
import json
import math

from pypdf import PdfWriter

from app.ai.cut_turn import CHARS_PER_TOKEN, TOKENS_PER_PAGE, cut_turn_tokens, request_chars
from app.ai.types import (
    ConverseMessage,
    ConverseRequest,
    SourceDocument,
    ToolCall,
    ToolResult,
    ToolSpec,
)

TOOL = ToolSpec("calc", "Adds numbers.", {"type": "object", "properties": {}})


def _pdf(pages: int) -> bytes:
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=200, height=200)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def test_every_part_of_the_request_is_counted() -> None:
    call = ToolCall("c1", "calc", {"x": "1 + 1"})
    req = ConverseRequest(
        "agent_turn",
        "system",
        [
            ConverseMessage("user", text="question"),
            ConverseMessage("assistant", text="ok", tool_calls=[call]),
            ConverseMessage("tool", tool_results=[ToolResult("c1", "2")]),
        ],
        [TOOL],
    )
    expected = (
        len("system")
        + len("question")
        + len("ok")
        + len("calc")
        + len(json.dumps({"x": "1 + 1"}))
        + len("2")
        + len("calc")
        + len("Adds numbers.")
        + len(json.dumps(TOOL.input_schema))
    )
    assert request_chars(req) == expected
    assert cut_turn_tokens(req, 10) == (
        math.ceil(expected / CHARS_PER_TOKEN),
        math.ceil(10 / CHARS_PER_TOKEN),
    )


def test_documents_count_by_their_pages() -> None:
    doc = SourceDocument(document_id=__import__("uuid").uuid4(), title="t", pdf_bytes=_pdf(3))
    bad = SourceDocument(document_id=__import__("uuid").uuid4(), title="t", pdf_bytes=b"not a pdf")
    req = ConverseRequest("agent_turn", "", [], [], documents=[doc, bad])
    # three pages, and an unreadable file still counts as one page
    assert cut_turn_tokens(req, 0) == (4 * TOKENS_PER_PAGE, 0)


def test_nothing_answered_and_an_empty_request_is_zero() -> None:
    assert cut_turn_tokens(ConverseRequest("agent_turn", "", [], []), 0) == (0, 0)
