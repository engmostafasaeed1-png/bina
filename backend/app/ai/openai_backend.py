"""The connector for providers that speak the OpenAI-compatible chat API (OpenAI, OpenRouter,
Groq, Mistral, Gemini's compatible endpoint, a local Ollama), with quote-and-verify.

Such a provider has no document citations of its own. For a cited call (``ask``, ``extract``)
the documents go as page text with page markers, and the model must back every paragraph or
record with exact quotes (``@@quote <doc> <page> <text>``). Each quote is looked up in the page
text with ``find_quote``; only quotes found there become citations. An answer with any paragraph
left unverified is refused as a whole; a record left unverified is dropped and counted.

What is sent: the caller's instructions and question, document titles and page text. Never the
PDF bytes, a document or tenant id, or who is asking.

What is logged: an HTTP status and an error type. Never a request or response body, a header,
the key, a prompt or document text, nor an exception (whose message may carry any of them).
"""

import json
import logging
import re
from dataclasses import dataclass
from typing import Any, Final

import httpx

from app.ai.claude_backend import (
    CUT_OFF_MESSAGE,
    EXTRACT_USER_TEXT,
    TOO_LARGE_MESSAGE,
    UNAVAILABLE_MESSAGE,
    _match_text,
    _matched_pairs,
    parse_records,
)
from app.ai.jobs import QV_PROMPT_VERSION
from app.ai.pagetext import all_pages_have_text, page_texts
from app.ai.types import (
    AnswerPart,
    AskRequest,
    AskResult,
    Citation,
    ExtractedRecord,
    ExtractRequest,
    ExtractResult,
    MatchRequest,
    MatchResult,
    SourceDocument,
)
from app.ai.verify import find_quote

__all__ = ["QV_INSTRUCTIONS", "QV_PROMPT_VERSION", "OpenAICompatibleBackend"]

logger = logging.getLogger(__name__)

# The quote-and-verify rules appended to the caller's instructions. Changing this text changes
# what accuracy results mean: bump QV_PROMPT_VERSION in app/ai/jobs.py with it.
QV_INSTRUCTIONS: Final = """\
Rules for citing the documents (these override any other formatting instruction):
1. Use only the documents given. Each page is between a line [[doc N page P]] and a line [[end]].
2. After every paragraph of your answer, and inside every @@record … @@end block (before @@end),
add one line for each passage that supports it, in exactly this form:
@@quote N P text
N is the document number, P is the page number, and text is an exact, contiguous copy of words
from that page: at least five words, on one line, with no ellipsis and no added or changed words.
3. A paragraph or record without a @@quote line will be discarded.
4. If the documents do not answer the question, reply with exactly @@refuse and nothing else."""

SCANNED_MESSAGE: Final = (
    "This document is scanned (it has pages without text), so this AI provider cannot check "
    "its answer against it. It needs Claude."
)
NOT_VERIFIED_MESSAGE: Final = "The answer could not be verified against the document."

# Claude's client waits up to 10 minutes for an answer; a provider gets the same, with a short
# wait to connect. The console's test button waits less and does not retry.
CALL_TIMEOUT: Final = httpx.Timeout(600.0, connect=10.0)
PING_TIMEOUT: Final = httpx.Timeout(15.0)
CHARS_PER_TOKEN: Final = 3  # a cautious estimate: most text is 3-4 characters per token
_MAX_MODEL_NAME = 200

_ERROR_TYPE_BY_STATUS: Final = {
    401: "authentication_error",
    403: "permission_error",
    404: "not_found_error",
    429: "rate_limit_error",
}

# A quote line, once list markers, block quotes and backticks around it are removed. Numbers are
# capped in length: int() refuses very long digit strings.
_QUOTE_LINE = re.compile(r"^\s*@@quote\s+(\d{1,6})\s+(\d{1,6})\s+(.+?)\s*$", re.IGNORECASE)
_QUOTE_TAG = re.compile(r"^\s*@@quote", re.IGNORECASE)
_LINE_NOISE = re.compile(r"^\s*(?:>\s*)*(?:(?:[-*+•]|\d{1,3}[.)])\s+)?`*")
_FENCE = re.compile(r"^\s*(?:```|~~~)[\w+-]*\s*$")
_BLANK_LINE = re.compile(r"\n[ \t]*\n")
_REFUSE = "@@refuse"


class _HttpxRequestLogFilter(logging.Filter):
    """httpx logs every request's URL at INFO. A chat-completions URL may be a provider address
    the owner typed (a key in its path is possible), so those lines are dropped."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args if isinstance(record.args, tuple) else ()
        return not any(str(a).endswith("/chat/completions") for a in args)


logging.getLogger("httpx").addFilter(_HttpxRequestLogFilter())


@dataclass
class _Reply:
    text: str
    model: str
    input_tokens: int
    output_tokens: int


@dataclass
class _Failure:
    code: str
    message: str
    model: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    retryable: bool = False


@dataclass
class _Quote:
    document: int  # 1-based, as numbered in the request
    page: int  # 1-based
    text: str  # as the model wrote it, stripped


def _unavailable(retryable: bool = False) -> _Failure:
    return _Failure("ai_unavailable", UNAVAILABLE_MESSAGE, retryable=retryable)


def _model_name_ok(name: str) -> bool:
    return 0 < len(name) <= _MAX_MODEL_NAME and name.isprintable()


def _count(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return None


def _quote_line(line: str) -> tuple[bool, _Quote | None]:
    """``(is a quote line, the quote)``. A line tagged ``@@quote`` that does not parse is still
    a quote line (never shown as text), with no quote."""
    cleaned = _LINE_NOISE.sub("", line, count=1).rstrip().rstrip("`")
    if not _QUOTE_TAG.match(cleaned):
        return False, None
    found = _QUOTE_LINE.match(cleaned)
    if found is None:
        return True, None
    return True, _Quote(int(found[1]), int(found[2]), found[3].strip())


def _is_refusal(text: str) -> bool:
    return text.strip().strip("`").strip().lower() == _REFUSE


def _one_line(text: str) -> str:
    return " ".join(text.split())


def _user_text(documents: list[SourceDocument], pages: list[list[str]], tail: str) -> str:
    """Each document numbered from 1 with its title, each page between markers, then ``tail``."""
    out: list[str] = []
    for n, (doc, doc_pages) in enumerate(zip(documents, pages, strict=True), 1):
        out.append(f"[[document {n}: {_one_line(doc.title)}]]")
        for p, text in enumerate(doc_pages, 1):
            out.append(f"[[doc {n} page {p}]]\n{text.strip()}\n[[end]]")
        out.append("")
    out.append(tail)
    return "\n".join(out)


def _citation(
    quote: _Quote, documents: list[SourceDocument], pages: list[list[str]]
) -> Citation | None:
    """The quote as a citation when it is found on (or next to) its page, else ``None``."""
    if not 1 <= quote.document <= len(documents):
        return None
    found = find_quote(quote.text, pages[quote.document - 1], quote.page)
    if found is None:
        return None
    doc = documents[quote.document - 1]
    return Citation(
        document_id=doc.document_id,
        document_title=doc.title,
        start_page=found[0],
        end_page=found[1],
        cited_text=quote.text,
    )


def _verified(
    quotes: list[_Quote], documents: list[SourceDocument], pages: list[list[str]]
) -> list[Citation]:
    citations: list[Citation] = []
    for quote in quotes:
        citation = _citation(quote, documents, pages)
        if citation is not None and citation not in citations:
            citations.append(citation)
    return citations


def _answer_parts(
    text: str, documents: list[SourceDocument], pages: list[list[str]]
) -> list[AnswerPart] | None:
    """The answer split at blank lines, each part with its verified quotes; ``None`` when
    there is no part or any part has no verified quote."""
    parts: list[tuple[str, list[_Quote]]] = []
    for chunk in _BLANK_LINE.split(text):
        kept: list[str] = []
        quotes: list[_Quote] = []
        for line in chunk.split("\n"):
            if _FENCE.match(line):
                continue
            is_quote, quote = _quote_line(line)
            if is_quote:
                if quote is not None:
                    quotes.append(quote)
                continue
            kept.append(line)
        body = "\n".join(kept).strip()
        if body:
            parts.append((body, quotes))
        elif parts:  # quotes set apart by a blank line belong to the paragraph before
            parts[-1][1].extend(quotes)
    if not parts:
        return None
    answer: list[AnswerPart] = []
    for body, quotes in parts:
        citations = _verified(quotes, documents, pages)
        if not citations:
            return None
        answer.append(AnswerPart(text=body, citations=citations))
    return answer


def _records(
    text: str,
    req: ExtractRequest,
    limit: int,
    documents: list[SourceDocument],
    pages: list[list[str]],
) -> tuple[list[ExtractedRecord], int, int]:
    """``(records with verified quotes, records without, records parsed)``.

    Quote lines (and code-fence lines) are deleted before ``parse_records``, so they can never
    become part of a field. Each deleted quote line remembers where it was in the remaining
    text; it belongs to the record whose ``@@record … @@end`` span contains that place.
    """
    kept: list[str] = []
    at = 0
    placed: list[tuple[int, _Quote]] = []
    for line in text.splitlines(keepends=True):
        content = line.rstrip("\r\n")
        if _FENCE.match(content):
            continue
        is_quote, quote = _quote_line(content)
        if is_quote:
            if quote is not None:
                placed.append((at, quote))
            continue
        kept.append(line)
        at += len(line)
    records: list[ExtractedRecord] = []
    uncited = 0
    parsed = parse_records("".join(kept), limit, req.keys, req.terminal_key)
    for fields, (start, end) in parsed:
        quotes = [quote for where, quote in placed if start < where < end]
        citations = _verified(quotes, documents, pages)
        if citations:
            records.append(ExtractedRecord(fields=fields, citations=citations))
        else:
            uncited += 1
    return records, uncited, len(parsed)


class OpenAICompatibleBackend:
    """``ModelBackend`` for one OpenAI-compatible provider and model. Safe for concurrent calls;
    no exception leaves ``ask``, ``extract``, ``match`` or ``ping``."""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str | None,
        model: str,
        context_tokens: int,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._url = f"{base_url}/chat/completions"
        self._model = model
        self._context_tokens = context_tokens
        self._headers = {"Content-Type": "application/json"}
        if api_key:
            self._headers["Authorization"] = f"Bearer {api_key}"
        self._client = httpx.AsyncClient(
            transport=transport, follow_redirects=False, timeout=CALL_TIMEOUT
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _post(self, body: dict[str, Any], timeout: httpx.Timeout) -> httpx.Response | str:
        """The response, or ``"connection_error"`` when none came. Only the exception's type
        is logged: its message may hold the address, a header or the body."""
        try:
            return await self._client.post(
                self._url,
                content=json.dumps(body, ensure_ascii=False).encode(),
                headers=self._headers,
                timeout=timeout,
            )
        except Exception as exc:  # any failure to get a response, transport bugs included
            logger.warning("Provider request failed: %s", type(exc).__name__)
            return "connection_error"

    async def ping(self) -> str | None:
        """One ``max_tokens=1`` call. None when the provider answered as expected, otherwise an
        error type; never the provider's message."""
        body = {
            "model": self._model,
            "messages": [{"role": "user", "content": "ping"}],
            "max_tokens": 1,
            "stream": False,
        }
        response = await self._post(body, PING_TIMEOUT)
        if isinstance(response, str):
            return response
        status = response.status_code
        if status == 200:
            try:
                data = json.loads(response.content)
            except (ValueError, RecursionError):
                data = None
            if isinstance(data, dict) and "choices" in data:
                return None
            code = "unexpected_response"
        elif 400 <= status < 500:
            code = _ERROR_TYPE_BY_STATUS.get(status, "invalid_request_error")
        elif status >= 500:
            code = "api_error"
        else:
            code = "unexpected_response"  # 1xx, other 2xx, and redirects, which are not followed
        logger.warning("Provider ping failed with status %s (%s)", status, code)
        return code

    async def _call(self, system: str, user: str) -> _Reply | _Failure:
        """One chat call; maps every failure. Answers stopped early are failures."""
        body = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "stream": False,
            "temperature": 0,
        }
        response = await self._post(body, CALL_TIMEOUT)
        if isinstance(response, str):
            return _unavailable(retryable=True)
        status = response.status_code
        if status != 200:
            retryable = status == 429 or status >= 500
            logger.warning("Provider request failed with status %s", status)
            return _unavailable(retryable=retryable)
        try:
            data = json.loads(response.content)
        except (ValueError, RecursionError):
            data = None
        choice = None
        if isinstance(data, dict):
            choices = data.get("choices")
            if isinstance(choices, list) and choices and isinstance(choices[0], dict):
                choice = choices[0]
        if not isinstance(data, dict) or choice is None:
            logger.warning("Provider reply was not a chat completion (status 200)")
            return _unavailable()

        model = data.get("model")
        if not isinstance(model, str) or not _model_name_ok(model):
            model = self._model
        usage = data.get("usage")
        usage = usage if isinstance(usage, dict) else {}
        input_tokens = _count(usage.get("prompt_tokens"))
        output_tokens = _count(usage.get("completion_tokens"))
        if input_tokens is None or output_tokens is None:
            logger.warning("Provider reply has no usable token counts; recorded as 0")
        tokens_in, tokens_out = input_tokens or 0, output_tokens or 0

        finish = choice.get("finish_reason")
        if finish is not None and not (isinstance(finish, str) and finish.lower() == "stop"):
            logger.warning("Provider answer stopped early")
            return _Failure("answer_cut_off", CUT_OFF_MESSAGE, model, tokens_in, tokens_out)
        message = choice.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str) or not content.strip():
            logger.warning("Provider reply had no answer text (status 200)")
            return _Failure("ai_unavailable", UNAVAILABLE_MESSAGE, model, tokens_in, tokens_out)
        text = content.replace("\r\n", "\n").replace("\r", "\n")
        return _Reply(text, model, tokens_in, tokens_out)

    def _too_large(self, system: str, user: str) -> bool:
        return len(system + user) / CHARS_PER_TOKEN > self._context_tokens

    @staticmethod
    def _pages(documents: list[SourceDocument]) -> list[list[str]] | None:
        """The page text of each document; ``None`` when any has a page without text."""
        out: list[list[str]] = []
        for doc in documents:
            pages = page_texts(doc.pdf_bytes)
            if not all_pages_have_text(pages):
                return None
            out.append(pages)
        return out

    @staticmethod
    def _system(instructions: str) -> str:
        return f"{instructions.rstrip()}\n\n{QV_INSTRUCTIONS}"

    async def ask(self, req: AskRequest) -> AskResult:
        try:
            return await self._ask(req)
        except Exception as exc:  # a bug must not escape; its message may quote the document
            logger.error("Provider ask failed: %s", type(exc).__name__)
            return self._ask_failure(_unavailable())

    def _ask_failure(self, failure: _Failure) -> AskResult:
        return AskResult(
            status="error",
            parts=[],
            model=failure.model or self._model,
            input_tokens=failure.input_tokens,
            output_tokens=failure.output_tokens,
            error_message=failure.message,
            error_code=failure.code,
            retryable=failure.retryable,
        )

    async def _ask(self, req: AskRequest) -> AskResult:
        pages = self._pages(req.documents)
        if pages is None:
            return self._ask_failure(_Failure("scanned_needs_claude", SCANNED_MESSAGE))
        system = self._system(req.instructions)
        user = _user_text(req.documents, pages, req.question)
        if self._too_large(system, user):
            return self._ask_failure(_Failure("document_too_large", TOO_LARGE_MESSAGE))
        reply = await self._call(system, user)
        if isinstance(reply, _Failure):
            return self._ask_failure(reply)
        tokens = (reply.input_tokens, reply.output_tokens)
        if _is_refusal(reply.text):
            return AskResult("refused", [], reply.model, *tokens)
        parts = _answer_parts(reply.text, req.documents, pages)
        if parts is None:
            logger.info("Provider answer failed verification")
            failure = _Failure("answer_not_verified", NOT_VERIFIED_MESSAGE, reply.model, *tokens)
            return self._ask_failure(failure)
        return AskResult("answered", parts, reply.model, *tokens, verification="quotes")

    async def extract(self, req: ExtractRequest) -> ExtractResult:
        try:
            return await self._extract(req)
        except Exception as exc:
            logger.error("Provider extract failed: %s", type(exc).__name__)
            return self._extract_failure(_unavailable())

    def _extract_failure(self, failure: _Failure) -> ExtractResult:
        return ExtractResult(
            status="error",
            records=[],
            uncited_count=0,
            model=failure.model or self._model,
            input_tokens=failure.input_tokens,
            output_tokens=failure.output_tokens,
            error_code=failure.code,
            retryable=failure.retryable,
        )

    async def _extract(self, req: ExtractRequest) -> ExtractResult:
        """One call per document (each numbered 1 in its call), records merged in order."""
        pages = self._pages(req.documents)
        if pages is None:
            return self._extract_failure(_Failure("scanned_needs_claude", SCANNED_MESSAGE))
        system = self._system(req.instructions)
        calls = [
            ([doc], [doc_pages], _user_text([doc], [doc_pages], EXTRACT_USER_TEXT))
            for doc, doc_pages in zip(req.documents, pages, strict=True)
        ]
        if any(self._too_large(system, user) for _, _, user in calls):
            return self._extract_failure(_Failure("document_too_large", TOO_LARGE_MESSAGE))

        records: list[ExtractedRecord] = []
        uncited = parsed = input_tokens = output_tokens = 0
        model = self._model
        for documents, doc_pages, user in calls:
            if parsed >= req.max_records:
                break
            reply = await self._call(system, user)
            if isinstance(reply, _Failure):
                reply.input_tokens += input_tokens
                reply.output_tokens += output_tokens
                reply.model = reply.model or model
                return self._extract_failure(reply)
            input_tokens += reply.input_tokens
            output_tokens += reply.output_tokens
            model = reply.model
            if _is_refusal(reply.text):
                continue  # nothing to extract from this document
            found, missing, count = _records(
                reply.text, req, req.max_records - parsed, documents, doc_pages
            )
            records.extend(found)
            uncited += missing
            parsed += count
        return ExtractResult(
            "done", records, uncited, model, input_tokens, output_tokens, verification="quotes"
        )

    async def match(self, req: MatchRequest) -> MatchResult:
        """Pair items of two lists: text only, so no documents and no quotes."""
        try:
            reply = await self._call(req.instructions, _match_text(req))
            if isinstance(reply, _Failure):
                return MatchResult(
                    status="error",
                    pairs=[],
                    model=reply.model or self._model,
                    input_tokens=reply.input_tokens,
                    output_tokens=reply.output_tokens,
                    error_code=reply.code,
                    retryable=reply.retryable,
                )
            pairs = _matched_pairs(reply.text, req)
            return MatchResult("done", pairs, reply.model, reply.input_tokens, reply.output_tokens)
        except Exception as exc:
            logger.error("Provider match failed: %s", type(exc).__name__)
            return MatchResult("error", [], self._model, 0, 0, error_code="ai_unavailable")
