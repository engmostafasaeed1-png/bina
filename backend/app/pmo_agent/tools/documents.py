"""The PMO agent's document tools: ``search_documents`` and ``read_document``.

They reach only the chat's project's documents: those of its contracts (``ContractDocument``),
its letters (only when the company has the Notices module, as letters belong to it) and the
attachments of its mail. A document is a ``D<n>`` id, numbered in title order
within a search; ``read_document`` maps the id back through this turn's numbering (a search comes
first) and looks it up again in the project. Page text is read from the stored PDF
(``parse_pages``) within the tender agent's limits and kept in ``ctx.page_cache`` for the turn.
Titles, snippets and page text go only in the result's text block.
"""

import asyncio
import logging
import re
import uuid
from dataclasses import dataclass
from typing import Any, Final

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent_core.pages import parse_pages
from app.agent_core.results import ToolError
from app.documents.models import Document
from app.pmo.models import MailAttachment, MailItem
from app.pmo_agent.tools.base import (
    BLOCK_CLOSE,
    BLOCK_OPEN,
    LIMIT_SCHEMA,
    MAX_RESULT_CHARS,
    PmoTool,
    PmoToolContext,
    Ref,
    ToolOutput,
    error,
    limit_of,
    next_ref,
    object_schema,
    require_project,
    result,
    text_of,
    tool,
)
from app.projects.models import Contract, ContractDocument, Letter
from app.tenders.agent_tools import (
    MAX_DOCUMENT_BYTES,
    MAX_HITS,
    MAX_SEARCH_DOCUMENTS,
    MAX_SEARCH_PAGES,
    SEARCH_BUDGET_SECONDS,
    SNIPPET_CHARS,
)

logger = logging.getLogger(__name__)

PREFIX: Final = "D"
MAX_READ_PAGES: Final = 5
NO_TEXT_LAYER: Final = "no text layer"
MAX_TERMS: Final = 8
DEFAULT_SEARCH_LIMIT: Final = 10
NOT_BLANK: Final = r"[\s\S]*\S[\s\S]*"
_ID = re.compile(r"[Dd](\d{1,6})")
_PAGES = re.compile(r"\s*(\d{1,6})\s*(?:-\s*(\d{1,6}))?\s*")


@dataclass(frozen=True)
class _Doc:
    id: uuid.UUID
    title: str
    storage_key: str
    size_bytes: int
    page_count: int


@dataclass(frozen=True)
class _Pages:
    """The text of a document's first pages (``""`` for a page without text) and its page count."""

    texts: list[str]
    total: int


def _columns(select_from: Select[Any]) -> Select[Any]:
    return select_from.add_columns(
        Document.id,
        Document.title,
        Document.storage_key,
        Document.size_bytes,
        Document.page_count,
    )


def _project_queries(pid: uuid.UUID, letters: bool) -> list[Select[Any]]:
    """The ways a document belongs to the project, each through the project itself; letters
    only with ``letters`` (the Notices module is readable)."""
    queries = [
        _columns(select())
        .select_from(ContractDocument)
        .join(
            Contract,
            (Contract.tenant_id == ContractDocument.tenant_id)
            & (Contract.id == ContractDocument.contract_id),
        )
        .join(
            Document,
            (Document.tenant_id == ContractDocument.tenant_id)
            & (Document.id == ContractDocument.document_id),
        )
        .where(Contract.project_id == pid),
        _columns(select())
        .select_from(MailAttachment)
        .join(
            MailItem,
            (MailItem.tenant_id == MailAttachment.tenant_id)
            & (MailItem.id == MailAttachment.mail_id),
        )
        .join(
            Document,
            (Document.tenant_id == MailAttachment.tenant_id)
            & (Document.id == MailAttachment.document_id),
        )
        .where(MailItem.project_id == pid),
    ]
    if letters:
        queries.insert(
            1,
            _columns(select())
            .select_from(Letter)
            .join(
                Document,
                (Document.tenant_id == Letter.tenant_id) & (Document.id == Letter.document_id),
            )
            .where(Letter.project_id == pid),
        )
    return queries


async def _project_documents(
    ctx: PmoToolContext, session: AsyncSession, pid: uuid.UUID, only: uuid.UUID | None = None
) -> list[_Doc]:
    """The project's documents, once each, in title order."""
    found: dict[uuid.UUID, _Doc] = {}
    for query in _project_queries(pid, "notices_claims" in ctx.readable):
        if only is not None:
            query = query.where(Document.id == only)
        for row in await session.execute(query):
            found.setdefault(row.id, _Doc(*row))
    return sorted(found.values(), key=lambda d: (d.title.casefold(), str(d.id)))


async def _pages(ctx: PmoToolContext, doc: _Doc, upto: int) -> _Pages:
    """The document's first ``upto`` pages, from this turn's cache when parsed already. A PDF
    that cannot be read gives a blank page for each page counted at upload."""
    cached = ctx.page_cache.get(doc.id)
    if isinstance(cached, _Pages) and len(cached.texts) >= min(upto, cached.total):
        return cached
    if doc.size_bytes > MAX_DOCUMENT_BYTES:
        raise ToolError("document_too_large", "The document is too large to read here.")
    if ctx.store is None:
        raise ToolError("storage_unavailable", "The documents cannot be read just now.")
    try:
        data = await ctx.store.get(doc.storage_key)
    except Exception as exc:
        logger.warning("pmo agent document read failed: %s", type(exc).__name__)
        raise ToolError("storage_unavailable", "The document cannot be read just now.") from exc
    texts, total = await asyncio.to_thread(parse_pages, data, upto)
    if total == 0:
        total = doc.page_count
        texts = [""] * min(total, upto)
    pages = _Pages(texts, total)
    ctx.page_cache[doc.id] = pages
    return pages


def _ref(doc: _Doc, label: str, page: int = 1) -> Ref:
    return Ref("document", label, f"/documents/{doc.id}?page={page}")


async def search_documents(ctx: PmoToolContext, args: dict[str, Any]) -> ToolOutput:
    pid = require_project(ctx)
    terms = list(dict.fromkeys(t.casefold() for t in args["query"].split()))[:MAX_TERMS]
    if not terms:
        return error("invalid_input", "The query has no words.")
    wanted = min(limit_of({"limit": args.get("limit", DEFAULT_SEARCH_LIMIT)}), MAX_HITS)
    async with ctx.session_factory(ctx.tenant_id) as session:
        found = await _project_documents(ctx, session, pid)
    unlicensed = ["notices_not_licensed"] if "notices_claims" not in ctx.readable else []
    if not found:
        empty = {"documents": [], "hits": [], "count": 0, "gaps": ["no_documents", *unlicensed]}
        return result(ctx, empty)
    docs = found[:MAX_SEARCH_DOCUMENTS]
    ids = {d.id: next_ref(ctx, PREFIX, str(d.id)) for d in docs}
    loop = asyncio.get_running_loop()
    deadline = loop.time() + SEARCH_BUDGET_SECONDS
    hits: list[tuple[_Doc, int, str]] = []
    unreadable = too_large = skipped = 0
    stopped: str | None = None
    for doc in docs:
        if len(hits) >= wanted:
            stopped = "hit_limit"
        elif (left := deadline - loop.time()) <= 0:
            stopped = "time_budget"
        if stopped is not None:
            skipped += doc.page_count
            continue
        try:
            pages = await asyncio.wait_for(_pages(ctx, doc, MAX_SEARCH_PAGES), left)
        except TimeoutError:
            stopped = "time_budget"
            skipped += doc.page_count
            continue
        except ToolError as exc:
            if exc.code == "document_too_large":
                too_large += 1
            else:
                unreadable += 1
            continue
        searched = pages.texts[:MAX_SEARCH_PAGES]
        skipped += max(pages.total - len(searched), 0)
        for page, text in enumerate(searched, 1):
            if len(hits) >= wanted:
                stopped = "hit_limit"
                skipped += len(searched) - page + 1
                break
            flat = " ".join(text.split())
            folded = flat.casefold()
            places = [folded.find(t) for t in terms]
            if min(places) >= 0:
                at = min(places)
                lo = max(at - SNIPPET_CHARS // 2, 0)
                hits.append((doc, page, flat[lo : lo + SNIPPET_CHARS]))
    gaps: list[str] = [*unlicensed]
    if skipped:
        gaps.append(f"pages_skipped:{skipped}")
    if len(found) > len(docs):
        gaps.append(f"documents_skipped:{len(found) - len(docs)}")
    if unreadable:
        gaps.append(f"unreadable:{unreadable}")
    if too_large:
        gaps.append(f"too_large:{too_large}")
    if stopped is not None:
        gaps.append(f"stopped:{stopped}")
    data = {
        "documents": [{"id": ids[d.id], "pages": d.page_count} for d in docs],
        "hits": [{"id": f"{ids[d.id]} p.{p}", "doc": ids[d.id], "page": p} for d, p, _ in hits],
        "count": len(hits),
        "gaps": gaps,
    }
    texts: list[tuple[str, str | None]] = [(ids[d.id], d.title) for d in docs]
    refs = {ids[d.id]: _ref(d, ids[d.id]) for d in docs}
    for d, p, snippet in hits:
        label = f"{ids[d.id]} p.{p}"
        texts.append((label, snippet))
        refs[label] = _ref(d, label, p)
    return result(ctx, data, texts, refs)


def _page_range(raw: str) -> tuple[int, int]:
    match = _PAGES.fullmatch(raw)
    if match is None:
        raise ToolError("invalid_input", "pages must be like 3 or 3-5.")
    start = int(match.group(1))
    end = int(match.group(2) or start)
    if start < 1 or end < start:
        raise ToolError("invalid_input", "pages must be like 3 or 3-5, the first page at least 1.")
    return start, end


def _doc_id(ctx: PmoToolContext, ref: str) -> uuid.UUID | None:
    """The document id behind ``D<n>`` as numbered in this turn, if it was."""
    match = _ID.fullmatch(ref.strip())
    if match is None:
        return None
    wanted = f"{PREFIX}{int(match.group(1))}"
    for (prefix, key), ref_id in ctx.numbered.items():
        if prefix == PREFIX and ref_id == wanted:
            return uuid.UUID(key)
    return None


def _last_that_fits(ref_id: str, title: str, lines: dict[int, str], start: int) -> int:
    """The last page whose text, with the earlier ones, fits the block's room; at least
    ``start`` (the first page is returned, cut, even when it alone is too long)."""
    trimmed = len(f"[trimmed to {MAX_RESULT_CHARS} characters]")
    head = 160  # the head's size, with room for the page range and the gaps
    fixed = len(BLOCK_OPEN) + len(BLOCK_CLOSE) + 1
    room = max(MAX_RESULT_CHARS // 2, MAX_RESULT_CHARS - head - trimmed - 2) - fixed - trimmed - 1
    used = len(f"{ref_id}: {text_of(title)}") + 1
    last = start
    for page, line in lines.items():
        used += len(line) + 1
        if used > room:
            break
        last = page
    return last


async def read_document(ctx: PmoToolContext, args: dict[str, Any]) -> ToolOutput:
    pid = require_project(ctx)
    start, end = _page_range(args["pages"])
    document_id = _doc_id(ctx, args["doc"])
    if document_id is None:
        return error(
            "not_found", "That document id is not known in this turn; run search_documents first."
        )
    async with ctx.session_factory(ctx.tenant_id) as session:
        found = await _project_documents(ctx, session, pid, document_id)
    if not found:
        return error("not_found", "That document is not in this project; run search_documents.")
    doc = found[0]
    ref_id = next_ref(ctx, PREFIX, str(doc.id))
    note: str | None = None
    if end - start + 1 > MAX_READ_PAGES:
        end = start + MAX_READ_PAGES - 1
        note = f"at most {MAX_READ_PAGES} pages per call; ask for the next pages separately"
    if start > doc.page_count:  # the count recorded at upload: no need to parse
        return error(
            "page_out_of_range",
            f"The document has {doc.page_count} pages; page {start} is past it.",
        )
    try:
        pages = await asyncio.wait_for(_pages(ctx, doc, end), SEARCH_BUDGET_SECONDS)
    except TimeoutError as exc:
        raise ToolError("timeout", "Reading the document took too long; try fewer pages.") from exc
    if start > pages.total:
        return error(
            "page_out_of_range", f"The document has {pages.total} pages; page {start} is past it."
        )
    end = min(end, pages.total)
    lines = {
        page: f"{ref_id} p.{page}: {text_of(pages.texts[page - 1] or NO_TEXT_LAYER)}"
        for page in range(start, end + 1)
    }
    last = _last_that_fits(ref_id, doc.title, lines, start)
    data: dict[str, Any] = {
        "doc": ref_id,
        "page_count": pages.total,
        "pages_returned": f"{start}-{last}",
        "gaps": [],
    }
    if last < end:
        data["gaps"].append("text_trimmed")
        data["next_page"] = last + 1
    if note is not None:
        data["note"] = note
    texts: list[tuple[str, str | None]] = [(ref_id, doc.title)]
    refs = {ref_id: _ref(doc, ref_id, start)}
    for page in range(start, last + 1):
        label = f"{ref_id} p.{page}"
        texts.append((label, pages.texts[page - 1] or NO_TEXT_LAYER))
        refs[label] = _ref(doc, label, page)
    return result(ctx, data, texts, refs)


DOCUMENT_TOOLS: Final[dict[str, PmoTool]] = {
    t.spec.name: t
    for t in (
        tool(
            "search_documents",
            "Searches the text of the project's contract documents, letters (with the Notices "
            "module) and mail attachments for pages that contain all the query words (any "
            "case) and returns the D<n> ids and pages. Read the pages with read_document to cite "
            "a clause.",
            search_documents,
            object_schema(
                {
                    "query": {
                        "type": "string",
                        "minLength": 2,
                        "maxLength": 200,
                        "pattern": NOT_BLANK,
                        "description": "words to find",
                    },
                    "limit": {**LIMIT_SCHEMA, "maximum": MAX_HITS},
                },
                ["query"],
            ),
        ),
        tool(
            "read_document",
            f"Reads pages of a document found by search_documents, at most {MAX_READ_PAGES} "
            "pages per call. A page without text says 'no text layer'.",
            read_document,
            object_schema(
                {
                    "doc": {"type": "string", "pattern": r"^[Dd]\d{1,6}$", "description": "D<n>"},
                    "pages": {
                        "type": "string",
                        "maxLength": 20,
                        "description": "a page or a range like 3-5",
                    },
                },
                ["doc", "pages"],
            ),
        ),
    )
}
