import base64
import logging
import re
from collections.abc import AsyncGenerator, Callable
from dataclasses import dataclass
from typing import Any, Literal

import anthropic
from anthropic.types.beta import BetaCacheControlEphemeralParam

from app.ai.types import (
    AnswerPart,
    AskRequest,
    AskResult,
    Citation,
    ConverseError,
    ConverseEvent,
    ConverseMessage,
    ConverseRequest,
    ExtractedRecord,
    ExtractRequest,
    ExtractResult,
    MatchedPair,
    MatchItem,
    MatchRequest,
    MatchResult,
    ResearchRecord,
    ResearchRequest,
    ResearchResult,
    SourceDocument,
    StopReason,
    TextDelta,
    ToolCall,
    ToolCallEvent,
    TurnEnd,
    WebCitation,
)

logger = logging.getLogger(__name__)

DEFAULT_MODEL = "claude-opus-5-5"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
WEB_SEARCH_TOOL = "web_search_20260209"
# A turn that runs server tools (web search) may stop with ``pause_turn``; it is continued by
# sending the content so far back as the assistant turn, at most this many times.
MAX_PAUSE_CONTINUATIONS = 3
# Records a research call may return; later ones are ignored.
RESEARCH_MAX_RECORDS = 100
PING_TIMEOUT_SECONDS = 15.0
UNAVAILABLE_MESSAGE = "The AI service is unavailable. Try again in a few minutes."
TOO_LARGE_MESSAGE = (
    "This document is too large or complex for the AI to read. Split it into smaller PDFs."
)
CUT_OFF_MESSAGE = "The answer was cut off. Ask a narrower question."
EXTRACT_USER_TEXT = (
    "Extract the records described in the instructions from the documents above. "
    "Write each record in the @@record … @@end format."
)
MATCH_KEYS = frozenset({"left", "right", "confidence", "reason"})
_CONFIDENCES: dict[str, Literal["low", "medium", "high"]] = {
    "low": "low",
    "medium": "medium",
    "high": "high",
}
# 400 (invalid request, for example an unreadable or over-limit document) and 413 (request too
# large) will fail again on retry; everything else (429, 5xx, connection) is transient.
_PERMANENT_STATUSES = frozenset({400, 413})
_KEY_RE = re.compile(r"[a-z][a-z0-9_]*")
_ERROR_TYPE_RE = re.compile(r"[a-z][a-z_]{0,63}")
# Used when an error body carries no readable type.
_ERROR_TYPE_BY_STATUS = {
    400: "invalid_request_error",
    401: "authentication_error",
    403: "permission_error",
    404: "not_found_error",
    413: "request_too_large",
    429: "rate_limit_error",
    529: "overloaded_error",
}
_RECORD_RE = re.compile(r"@@record[^\n]*\n(.*?)@@end", re.DOTALL)
# A prompt-cache breakpoint (5 minutes). A converse request uses four, the most allowed: the
# last tool, the system prompt, the last document and the automatic one on the history's tail.
CACHE_CONTROL: BetaCacheControlEphemeralParam = {"type": "ephemeral"}
# A converse 400 whose message is about the request's size (the documents or the prompt).
_TOO_LARGE_RE = re.compile(
    r"too (large|long|big|many pages)|exceed|maximum (size|length|pages)", re.IGNORECASE
)
# A converse 400 whose message is about the thinking blocks sent back.
_THINKING_REJECTED_RE = re.compile(r"thinking|block.binding|bound to", re.IGNORECASE)


@dataclass
class _Usage:
    input_tokens: int
    output_tokens: int
    web_searches: int = 0  # the web searches of all the calls (a continued turn's total)


@dataclass
class _Continued:
    """A turn that was paused and continued: the content of every part, in order, and the
    tokens of all the calls. Read like a final message."""

    content: list[Any]
    stop_reason: str | None
    model: str
    usage: _Usage


@dataclass
class _Failure:
    """A call that produced no usable message: an API error or an answer stopped early."""

    code: str
    message: str
    model: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    # A transient fault (connection, timeout, 429, 5xx) another provider may be tried for.
    retryable: bool = False
    web_searches: int = 0  # searches already run (and billed) before the call failed


def _web_searches(message: Any) -> int:
    """The web searches one message ran: the SDK's ``usage.server_tool_use.web_search_requests``
    when the API reported it, else its ``server_tool_use`` blocks named ``web_search``. A
    continued turn carries its total in its own ``_Usage``."""
    if isinstance(message.usage, _Usage):
        return message.usage.web_searches
    server = getattr(message.usage, "server_tool_use", None)
    reported = getattr(server, "web_search_requests", None)
    if isinstance(reported, int):
        return reported
    return sum(
        1
        for block in message.content
        if block.type == "server_tool_use" and getattr(block, "name", None) == "web_search"
    )


def parse_records(
    text: str,
    max_records: int,
    keys: frozenset[str] | None = None,
    terminal_key: str | None = None,
) -> list[tuple[dict[str, str], tuple[int, int]]]:
    """Split text on @@record ... @@end; return (fields, character span) of the first
    max_records records. Text outside records is ignored. With keys, only those names start a
    field; without, a name must look like an identifier. Other lines continue the previous value.
    Once ``terminal_key`` starts, every later line of the record belongs to its value, even one
    that looks like a key."""
    found = list(_RECORD_RE.finditer(text))
    if len(found) > max_records:
        logger.warning("Extraction wrote %d records; keeping the first %d", len(found), max_records)
    return [(_parse_fields(m.group(1), keys, terminal_key), m.span()) for m in found[:max_records]]


def _parse_fields(
    body: str, keys: frozenset[str] | None, terminal_key: str | None = None
) -> dict[str, str]:
    fields: dict[str, str] = {}
    key: str | None = None  # key whose value the next continuation line extends
    skipping = False  # the current key repeats an earlier one: its value is dropped
    pending_blanks = 0
    for line in body.split("\n"):
        if not line.strip():
            pending_blanks += 1
            continue
        if terminal_key is not None and key == terminal_key and not skipping:
            fields[key] += "\n" * (pending_blanks + 1) + line.strip()
            pending_blanks = 0
            continue
        name, sep, rest = line.partition(":")
        candidate = name.strip().lower()
        if keys is not None:
            is_key = candidate in keys
        else:
            # "https://x" matches the identifier pattern; a URL scheme is never a field name.
            is_key = bool(_KEY_RE.fullmatch(candidate)) and not rest.startswith("//")
        if sep and is_key:
            key = candidate
            skipping = key in fields
            if not skipping:
                fields[key] = rest.strip()
        elif key is not None and not skipping:
            fields[key] += "\n" * (pending_blanks + 1) + line.strip()
        pending_blanks = 0
    return {k: v.strip() for k, v in fields.items()}


def _citations(block: Any, documents: list[SourceDocument]) -> list[Citation]:
    citations: list[Citation] = []
    for cit in block.citations or []:
        if cit.type != "page_location":
            continue
        if not 0 <= cit.document_index < len(documents):
            logger.warning("Citation references unknown document %s", cit.document_index)
            continue
        doc = documents[cit.document_index]
        citations.append(
            Citation(
                document_id=doc.document_id,
                document_title=cit.document_title or doc.title,
                start_page=cit.start_page_number,
                # The API's end_page_number is exclusive; ours is the last page.
                end_page=max(cit.start_page_number, cit.end_page_number - 1),
                cited_text=cit.cited_text,
            )
        )
    return citations


def _web_citations(block: Any) -> list[WebCitation]:
    """The web search citations of a text block. Only http(s) addresses are kept: the URL is
    shown as a link."""
    citations: list[WebCitation] = []
    for cit in block.citations or []:
        if cit.type != "web_search_result_location":
            continue
        url = cit.url or ""
        if not url.startswith(("https://", "http://")):
            logger.warning("Web citation without an http(s) address dropped")
            continue
        citations.append(WebCitation(url=url, title=cit.title or "", cited_text=cit.cited_text))
    return citations


def _cited_records[C](
    message: Any,
    cite: Callable[[Any], list[C]],
    max_records: int,
    keys: frozenset[str] | None = None,
    terminal_key: str | None = None,
) -> list[tuple[dict[str, str], list[C]]]:
    """The @@record blocks of the message's text, each with the citations (read by ``cite``)
    of the text blocks it overlaps; a record may have none."""
    text = ""
    spans: list[tuple[int, int, list[C]]] = []
    for block in message.content:
        if block.type != "text":
            continue
        spans.append((len(text), len(text) + len(block.text), cite(block)))
        text += block.text
    found: list[tuple[dict[str, str], list[C]]] = []
    for fields, (start, end) in parse_records(text, max_records, keys, terminal_key):
        citations: list[C] = []
        for block_start, block_end, block_citations in spans:
            if block_start < end and block_end > start:
                citations.extend(c for c in block_citations if c not in citations)
        found.append((fields, citations))
    return found


def _match_text(req: MatchRequest) -> str:
    """The user turn of a match call: both item lists under aliases, then the output format."""

    def listing(prefix: str, items: list[MatchItem]) -> str:
        # one line per item: a line break inside an item's text would start a new one
        return "\n".join(
            f"{prefix}{n}: {' '.join(item.text.split())}" for n, item in enumerate(items, 1)
        )

    return (
        f"Left items:\n{listing('L', req.left)}\n\n"
        f"Right items:\n{listing('R', req.right)}\n\n"
        "Write each matching pair in the @@record … @@end format, with the fields "
        "left (an alias such as L1), right (an alias such as R1), confidence (low, medium or "
        "high) and reason (one short sentence). Write nothing for an item with no match."
    )


def _matched_pairs(text: str, req: MatchRequest) -> list[MatchedPair]:
    """The pairs of the @@record blocks in ``text``, with aliases mapped back to keys. A record
    with an unknown alias or confidence, or a pair already written, is dropped."""
    left = {f"L{n}": item.key for n, item in enumerate(req.left, 1)}
    right = {f"R{n}": item.key for n, item in enumerate(req.right, 1)}
    pairs: list[MatchedPair] = []
    seen: set[tuple[str, str]] = set()
    dropped = 0
    for fields, _ in parse_records(text, req.max_pairs, MATCH_KEYS):
        left_key = left.get(fields.get("left", "").upper())
        right_key = right.get(fields.get("right", "").upper())
        confidence = _CONFIDENCES.get(fields.get("confidence", "").lower())
        if left_key is None or right_key is None or confidence is None:
            dropped += 1
            continue
        if (left_key, right_key) in seen:
            dropped += 1
            continue
        seen.add((left_key, right_key))
        pairs.append(
            MatchedPair(
                left_key=left_key,
                right_key=right_key,
                confidence=confidence,
                reason=fields.get("reason", ""),
            )
        )
    if dropped:
        logger.warning("Match %s: dropped %d invalid or repeated records", req.task, dropped)
    return pairs


def _error_type(exc: anthropic.APIStatusError) -> str:
    """The ``error.type`` of an API error body, or one derived from the status."""
    body = exc.body
    error = body.get("error") if isinstance(body, dict) else None
    found = error.get("type") if isinstance(error, dict) else None
    if isinstance(found, str) and _ERROR_TYPE_RE.fullmatch(found):
        return found
    return _ERROR_TYPE_BY_STATUS.get(exc.status_code, "api_error")


def _error_detail(exc: anthropic.APIStatusError) -> str:
    """The ``error.message`` of an API error body, for matching only: never logged or shown, as
    it may quote the request."""
    body = exc.body
    error = body.get("error") if isinstance(body, dict) else None
    found = error.get("message") if isinstance(error, dict) else None
    return found if isinstance(found, str) else ""


def _document_blocks(documents: list[SourceDocument]) -> list[dict[str, Any]]:
    """The PDFs as base64 document blocks with page citations, sent before the text."""
    return [
        {
            "type": "document",
            "source": {
                "type": "base64",
                "media_type": "application/pdf",
                "data": base64.b64encode(doc.pdf_bytes).decode("ascii"),
            },
            "title": doc.title,
            "citations": {"enabled": True},
        }
        for doc in documents
    ]


@dataclass(frozen=True)
class ClaudeTurnState:
    """Claude's own content of one finished turn (thinking, text and ``tool_use`` blocks, as
    returned), kept in memory as ``TurnEnd.provider_state``. ``model`` is the model the request
    named: only a request to that model sends the content back."""

    model: str
    content: tuple[Any, ...]


def _echo_content(content: list[Any]) -> list[Any]:
    """Content as it may be sent back. After a server-side fallback, the ``thinking``,
    ``redacted_thinking`` and ``tool_use`` blocks before the last ``fallback`` block belong to
    the declined attempt and are left out; the ``fallback`` block stays where it was."""
    last = max((n for n, block in enumerate(content) if block.type == "fallback"), default=-1)
    return [
        block
        for n, block in enumerate(content)
        if n >= last or block.type not in ("thinking", "redacted_thinking", "tool_use")
    ]


def _state_for(msg: ConverseMessage, model: str | None) -> ClaudeTurnState | None:
    state = msg.provider_state
    if model is not None and isinstance(state, ClaudeTurnState) and state.model == model:
        return state
    return None


def converse_messages(
    messages: list[ConverseMessage],
    documents: list[SourceDocument],
    model: str | None = None,
) -> list[dict[str, Any]]:
    """The neutral history as Anthropic messages. A user message is its text; an assistant
    message its text and ``tool_use`` blocks; a tool message is a user message of
    ``tool_result`` blocks. An assistant message whose ``provider_state`` came from a request to
    ``model`` is sent as that content, unchanged (thinking included); without ``model``, none
    is. The documents go first in the first user message, the last one marked for the prompt
    cache. Messages of the same role in a row are merged (tool results first), and empty
    messages are left out."""
    out: list[dict[str, Any]] = []
    docs_sent = not documents
    for msg in messages:
        role = "assistant" if msg.role == "assistant" else "user"
        content: list[Any] = []
        state = _state_for(msg, model) if msg.role == "assistant" else None
        if state is not None:
            content.extend(state.content)
        elif msg.role == "tool":
            content.extend(
                {
                    "type": "tool_result",
                    "tool_use_id": result.call_id,
                    "content": result.content,
                    "is_error": result.is_error,
                }
                for result in msg.tool_results
            )
        if state is None and msg.text:
            content.append({"type": "text", "text": msg.text})
        if state is None and msg.role == "assistant":
            content.extend(
                {"type": "tool_use", "id": call.id, "name": call.name, "input": call.input}
                for call in msg.tool_calls
            )
        if role == "user" and not docs_sent:
            docs = _document_blocks(documents)
            docs[-1]["cache_control"] = CACHE_CONTROL
            content = docs + content
            docs_sent = True
        if not content:
            continue
        if out and out[-1]["role"] == role:
            out[-1]["content"].extend(content)
        else:
            out.append({"role": role, "content": content})
    return out


def converse_tool_calls(content: list[Any]) -> list[ToolCall]:
    """The tool calls of a final message's content, inputs whole. After a server-side fallback,
    the blocks before the last ``fallback`` block belong to the declined attempt: not run."""
    start = 0
    for n, block in enumerate(content):
        if block.type == "fallback":
            start = n + 1
    return [
        ToolCall(id=block.id, name=block.name, input=dict(block.input))
        for block in content[start:]
        if block.type == "tool_use"
    ]


_TURN_STOPS: dict[str, StopReason] = {
    "end_turn": "end_turn",
    "stop_sequence": "end_turn",
    "tool_use": "tool_use",
    "max_tokens": "max_tokens",
    "model_context_window_exceeded": "max_tokens",
}


class ClaudeBackend:
    """The only place that talks to the Anthropic API."""

    def __init__(self, api_key: str, model: str = DEFAULT_MODEL) -> None:
        self._client = anthropic.AsyncAnthropic(api_key=api_key)
        self._model = model

    async def aclose(self) -> None:
        await self._client.close()

    async def ping(self) -> str | None:
        """One ``max_tokens=1`` call to check the key and model. Returns None when the API
        answered, otherwise the Anthropic error type (``authentication_error``,
        ``permission_error``, ``not_found_error``, ``rate_limit_error``, ``connection_error``,
        ...). Never the error message, which may quote the request."""
        try:
            # No ``thinking``: it cannot be switched off on Opus 5.5, and max_tokens 1 is enough
            # (a 200 that stopped at max_tokens is a working key).
            # A short wait and no retries: the owner is waiting on the console button.
            client = self._client.with_options(timeout=PING_TIMEOUT_SECONDS, max_retries=0)
            await client.messages.create(
                model=self._model,
                max_tokens=1,
                messages=[{"role": "user", "content": "ping"}],
            )
        except anthropic.APIStatusError as exc:
            code = _error_type(exc)
            logger.warning("Claude ping failed with status %s (%s)", exc.status_code, code)
            return code
        except anthropic.APIConnectionError:
            logger.warning("Claude ping could not connect")
            return "connection_error"
        return None

    async def _call(
        self,
        system: str,
        documents: list[SourceDocument],
        user_text: str,
        tools: list[dict[str, Any]] | None = None,
    ) -> Any | _Failure:
        """The one place that builds the request and maps API errors. Returns the final message
        when it stopped with end_turn or refusal, otherwise a _Failure.

        With ``tools`` (server tools only, such as web search), a turn stopped with
        ``pause_turn`` is continued, at most ``MAX_PAUSE_CONTINUATIONS`` times, by sending the
        content so far back as the assistant turn. The result then holds every part's content
        and the tokens of all the calls; a failure keeps the tokens already spent."""
        content = _document_blocks(documents)
        content.append({"type": "text", "text": user_text})
        user: dict[str, Any] = {"role": "user", "content": content}
        extra: dict[str, Any] = {"tools": tools} if tools else {}
        paused: list[Any] = []  # the content of the parts answered so far
        model: str | None = None
        input_tokens = output_tokens = continuations = searches = 0
        message: Any  # the provider's final message, or a _Continued one
        while True:
            messages: list[Any] = [user]
            if paused:
                messages.append({"role": "assistant", "content": list(paused)})
            try:
                async with self._client.beta.messages.stream(
                    model=self._model,
                    max_tokens=64000,
                    output_config={"effort": "high"},
                    betas=[FALLBACK_BETA],
                    fallbacks="default",
                    system=system,
                    messages=messages,
                    **extra,
                ) as stream:
                    message = await stream.get_final_message()
            except anthropic.APIStatusError as exc:
                # The type and status only: the provider's message may quote the request.
                logger.error(
                    "Claude request failed with status %s (%s)",
                    exc.status_code,
                    type(exc).__name__,
                )
                spent = (model, input_tokens, output_tokens)
                if exc.status_code in _PERMANENT_STATUSES:
                    return _Failure(
                        "document_too_large", TOO_LARGE_MESSAGE, *spent, web_searches=searches
                    )
                retryable = exc.status_code == 429 or exc.status_code >= 500
                return _Failure(
                    "ai_unavailable",
                    UNAVAILABLE_MESSAGE,
                    *spent,
                    retryable=retryable,
                    web_searches=searches,
                )
            except anthropic.APIConnectionError as exc:  # APITimeoutError included
                logger.error("Claude request failed: %s", type(exc).__name__)
                spent = (model, input_tokens, output_tokens)
                return _Failure(
                    "ai_unavailable",
                    UNAVAILABLE_MESSAGE,
                    *spent,
                    retryable=True,
                    web_searches=searches,
                )
            if not tools:
                break
            model = message.model
            input_tokens += message.usage.input_tokens
            output_tokens += message.usage.output_tokens
            searches += _web_searches(message)
            paused.extend(message.content)
            if message.stop_reason == "pause_turn" and continuations < MAX_PAUSE_CONTINUATIONS:
                continuations += 1
                continue
            if continuations:
                message = _Continued(
                    paused,
                    message.stop_reason,
                    message.model,
                    _Usage(input_tokens, output_tokens, searches),
                )
            break

        if message.stop_reason not in ("end_turn", "refusal"):
            # max_tokens, model_context_window_exceeded, ...: never present a partial answer.
            logger.warning("Claude answer stopped early: %s", message.stop_reason)
            return _Failure(
                "answer_cut_off",
                CUT_OFF_MESSAGE,
                model=message.model,
                input_tokens=message.usage.input_tokens,
                output_tokens=message.usage.output_tokens,
                web_searches=_web_searches(message),
            )
        return message

    async def ask(self, req: AskRequest) -> AskResult:
        message = await self._call(req.instructions, req.documents, req.question)
        if isinstance(message, _Failure):
            return AskResult(
                status="error",
                parts=[],
                model=message.model or self._model,
                input_tokens=message.input_tokens,
                output_tokens=message.output_tokens,
                error_message=message.message,
                error_code=message.code,
                retryable=message.retryable,
            )
        input_tokens = message.usage.input_tokens
        output_tokens = message.usage.output_tokens
        if message.stop_reason == "refusal":
            return AskResult(
                status="refused",
                parts=[],
                model=message.model,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
            )
        parts = [
            AnswerPart(text=block.text, citations=_citations(block, req.documents))
            for block in message.content
            if block.type == "text"
        ]
        return AskResult(
            status="answered",
            parts=parts,
            model=message.model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            verification="native",
        )

    async def extract(self, req: ExtractRequest) -> ExtractResult:
        message = await self._call(req.instructions, req.documents, EXTRACT_USER_TEXT)
        if isinstance(message, _Failure):
            return ExtractResult(
                status="error",
                records=[],
                uncited_count=0,
                model=message.model or self._model,
                input_tokens=message.input_tokens,
                output_tokens=message.output_tokens,
                error_code=message.code,
                retryable=message.retryable,
            )
        input_tokens = message.usage.input_tokens
        output_tokens = message.usage.output_tokens
        if message.stop_reason == "refusal":
            return ExtractResult("refused", [], 0, message.model, input_tokens, output_tokens)

        def cite(block: Any) -> list[Citation]:
            return _citations(block, req.documents)

        records: list[ExtractedRecord] = []
        uncited = 0
        for fields, citations in _cited_records(
            message, cite, req.max_records, req.keys, req.terminal_key
        ):
            if citations:
                records.append(ExtractedRecord(fields=fields, citations=citations))
            else:
                uncited += 1
        return ExtractResult(
            "done",
            records,
            uncited,
            message.model,
            input_tokens,
            output_tokens,
            verification="native",
        )

    async def match(self, req: MatchRequest) -> MatchResult:
        """Pair items of two lists; text only, so no documents and no citations."""
        message = await self._call(req.instructions, [], _match_text(req))
        if isinstance(message, _Failure):
            return MatchResult(
                status="error",
                pairs=[],
                model=message.model or self._model,
                input_tokens=message.input_tokens,
                output_tokens=message.output_tokens,
                error_code=message.code,
                retryable=message.retryable,
            )
        input_tokens = message.usage.input_tokens
        output_tokens = message.usage.output_tokens
        if message.stop_reason == "refusal":
            return MatchResult("refused", [], message.model, input_tokens, output_tokens)
        text = "".join(block.text for block in message.content if block.type == "text")
        return MatchResult(
            "done", _matched_pairs(text, req), message.model, input_tokens, output_tokens
        )

    async def research(self, req: ResearchRequest) -> ResearchResult:
        """Answer from the web with the web search server tool (at most ``req.max_searches``
        searches). Records are written in the @@record format; a record no web citation backs
        is dropped."""
        tools = [{"type": WEB_SEARCH_TOOL, "name": "web_search", "max_uses": req.max_searches}]
        message = await self._call(req.instructions, [], req.question, tools=tools)
        if isinstance(message, _Failure):
            return ResearchResult(
                status="error",
                records=[],
                model=message.model or self._model,
                input_tokens=message.input_tokens,
                output_tokens=message.output_tokens,
                error_code=message.code,
                retryable=message.retryable,
                searches=message.web_searches,
            )
        input_tokens = message.usage.input_tokens
        output_tokens = message.usage.output_tokens
        searches = _web_searches(message)
        if message.stop_reason == "refusal":
            return ResearchResult(
                "refused", [], message.model, input_tokens, output_tokens, searches=searches
            )
        records: list[ResearchRecord] = []
        uncited = 0
        for fields, citations in _cited_records(message, _web_citations, RESEARCH_MAX_RECORDS):
            if citations:
                records.append(ResearchRecord(fields=fields, citations=citations))
            else:
                uncited += 1
        if uncited:
            logger.warning(
                "Research %s: dropped %d records without a web citation", req.task, uncited
            )
        return ResearchResult(
            "done",
            records,
            message.model,
            input_tokens,
            output_tokens,
            uncited_count=uncited,
            searches=searches,
        )

    async def converse(self, req: ConverseRequest) -> AsyncGenerator[ConverseEvent, None]:
        """One model turn, streamed: the text as ``TextDelta``s, then each tool call whole, then
        ``TurnEnd``; or a ``ConverseError``. Thinking (adaptive) is not returned as text; the
        turn's own content, thinking included, is ``TurnEnd.provider_state``, and an assistant
        message carrying it is sent back unchanged to the same model. If the API rejects that
        (a 400 about the thinking blocks) before anything streamed, the turn is retried once
        from the neutral history alone. A ``pause_turn`` is continued here, at most
        ``MAX_PAUSE_CONTINUATIONS`` times, by sending the content so far back as the assistant
        turn. The tools, the system prompt, the documents and the history are prompt-cached."""
        tools = [
            {"name": t.name, "description": t.description, "input_schema": t.input_schema}
            for t in req.tools
        ]
        if tools:
            tools[-1]["cache_control"] = CACHE_CONTROL
        extra: dict[str, Any] = {"tools": tools} if tools else {}
        if req.system:
            extra["system"] = [{"type": "text", "text": req.system, "cache_control": CACHE_CONTROL}]
        use_state = any(_state_for(m, self._model) for m in req.messages)
        streamed = False  # a TextDelta was yielded: the turn can no longer be retried
        paused: list[Any] = []  # the content of the parts answered so far (thinking included)
        model: str | None = None
        input_tokens = output_tokens = continuations = 0
        while True:
            messages = converse_messages(
                req.messages, req.documents, self._model if use_state else None
            )
            sent: list[Any] = list(messages)
            if paused:
                sent.append({"role": "assistant", "content": list(paused)})
            try:
                async with self._client.beta.messages.stream(
                    model=self._model,
                    max_tokens=req.max_tokens,
                    thinking={"type": "adaptive"},
                    output_config={"effort": "high"},
                    betas=[FALLBACK_BETA],
                    fallbacks="default",
                    cache_control=CACHE_CONTROL,  # the automatic breakpoint: the history's tail
                    messages=sent,
                    **extra,
                ) as stream:
                    async for event in stream:
                        if event.type == "text" and event.text:
                            streamed = True
                            yield TextDelta(event.text)
                    message = await stream.get_final_message()
            except anthropic.APIStatusError as exc:
                # The type and status only: the provider's message may quote the request.
                error_type = _error_type(exc)
                detail = _error_detail(exc)
                if (
                    exc.status_code == 400
                    and use_state
                    and not streamed
                    and _THINKING_REJECTED_RE.search(detail)
                ):
                    logger.warning(
                        "Claude rejected the replayed thinking (%s); retrying without it",
                        error_type,
                    )
                    use_state = False
                    paused = []
                    continuations = 0
                    continue
                logger.error(
                    "Claude converse failed with status %s (%s)", exc.status_code, error_type
                )
                if exc.status_code == 413 or (
                    exc.status_code == 400 and _TOO_LARGE_RE.search(detail)
                ):
                    code = "document_too_large"
                elif exc.status_code == 400:
                    code = "bad_request"
                else:
                    code = "ai_unavailable"
                retryable = exc.status_code == 429 or exc.status_code >= 500
                yield ConverseError(code, retryable, input_tokens, output_tokens, model)
                return
            except anthropic.APIConnectionError as exc:  # APITimeoutError included
                logger.error("Claude converse failed: %s", type(exc).__name__)
                yield ConverseError("ai_unavailable", True, input_tokens, output_tokens, model)
                return
            model = message.model
            input_tokens += message.usage.input_tokens
            output_tokens += message.usage.output_tokens
            if message.stop_reason != "pause_turn":
                break
            if continuations >= MAX_PAUSE_CONTINUATIONS:
                logger.warning("Claude converse still paused after %d continuations", continuations)
                yield ConverseError("answer_cut_off", False, input_tokens, output_tokens, model)
                return
            continuations += 1
            paused = _echo_content([*paused, *message.content])

        if message.stop_reason == "refusal":
            yield ConverseError("refused", False, input_tokens, output_tokens, model)
            return
        stop = _TURN_STOPS.get(message.stop_reason or "")
        if stop is None:
            logger.warning("Claude converse stopped with %s", message.stop_reason)
            yield ConverseError("answer_cut_off", False, input_tokens, output_tokens, model)
            return
        content = [*paused, *message.content]
        if stop == "max_tokens":
            # A call cut off at the limit may have a partial input: no calls, and no content to
            # send back (a tool_use without its result would be rejected).
            yield TurnEnd(stop, input_tokens, output_tokens, message.model)
            return
        for call in converse_tool_calls(content):
            yield ToolCallEvent(call)
        state = ClaudeTurnState(self._model, tuple(_echo_content(content)))
        yield TurnEnd(stop, input_tokens, output_tokens, message.model, provider_state=state)
