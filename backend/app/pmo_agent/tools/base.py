"""The PMO agent's tool framework: the context a call runs in, compact results and errors.

A result is a JSON head of figures and short ids, then one ``<<<SOURCE TEXT`` ...
``SOURCE TEXT>>>`` block with the text that came from imports (names, subjects, titles), one
line per id, cleaned so it cannot close the block early. Every result is trimmed to
``MAX_RESULT_CHARS``, the block kept closed. The records a result names are added to
``ctx.refs`` (short id -> record, for the answer's links) and a chart to ``ctx.visuals``.
"""

import json
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from typing import Any, Final, Literal

from sqlalchemy.ext.asyncio import AsyncSession

from app.agent_core.results import ToolError, clean, fit
from app.ai.types import ToolSpec
from app.auth import CurrentUser
from app.db import tenant_session
from app.documents.storage import ObjectStore
from app.licensing.catalogue import ModuleKey
from app.tenders.levelling import json_safe

MAX_RESULT_CHARS: Final = 4_000
BLOCK_OPEN: Final = "<<<SOURCE TEXT"
BLOCK_CLOSE: Final = "SOURCE TEXT>>>"
MAX_LIMIT: Final = 50
DEFAULT_LIMIT: Final = 20

RefType = Literal[
    "project", "activity", "cost_element", "change_record", "mail", "notice", "document", "update"
]
VisualKind = Literal["kpis", "trend", "chain", "table", "forecast"]
SessionFactory = Callable[[uuid.UUID], AbstractAsyncContextManager[AsyncSession]]


@dataclass(frozen=True)
class Ref:
    """What a short id stands for. ``href`` is relative to the locale."""

    type: RefType
    label: str
    href: str


@dataclass(frozen=True)
class Visual:
    kind: VisualKind
    data: dict[str, Any]


@dataclass
class PmoToolContext:
    """What a tool call may use. ``project_id`` None means the whole portfolio; ``readable`` is
    the modules the company may read and ``cost_visible`` whether the user may see money."""

    tenant_id: uuid.UUID
    user: CurrentUser
    project_id: uuid.UUID | None
    readable: frozenset[ModuleKey]
    cost_visible: bool
    store: ObjectStore | None = None
    session_factory: SessionFactory = field(default=tenant_session)
    refs: dict[str, Ref] = field(default_factory=dict)
    visuals: list[Visual] = field(default_factory=list)
    page_cache: dict[Any, Any] = field(default_factory=dict, repr=False)
    # Numbered ids handed out in this turn (see ``next_ref``): a prefix's last number, and the id
    # each (prefix, key) got, so an id never points at another record later in the turn.
    seq: dict[str, int] = field(default_factory=dict, repr=False)
    numbered: dict[tuple[str, str], str] = field(default_factory=dict, repr=False)
    # The raw import code behind each numbered code id (``A:X1`` -> "CO 0012"): it goes in the
    # text block, never the head.
    codes: dict[str, str] = field(default_factory=dict, repr=False)


@dataclass(frozen=True)
class ToolOutput:
    content: str
    is_error: bool = False
    untrusted: bool = False  # the result carries imported text (the block)


ToolRun = Callable[[PmoToolContext, dict[str, Any]], Awaitable[ToolOutput]]


@dataclass(frozen=True)
class PmoTool:
    spec: ToolSpec
    run: ToolRun


def tool(name: str, description: str, run: ToolRun, schema: dict[str, Any]) -> PmoTool:
    return PmoTool(ToolSpec(name, description, schema), run)


def object_schema(
    properties: dict[str, Any] | None = None, required: Sequence[str] = ()
) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties or {},
        "required": list(required),
        "additionalProperties": False,
    }


LIMIT_SCHEMA: Final[dict[str, Any]] = {
    "type": "integer",
    "minimum": 1,
    "maximum": MAX_LIMIT,
    "description": f"rows to return, at most {MAX_LIMIT} (default {DEFAULT_LIMIT})",
}


def limit_of(args: Mapping[str, Any]) -> int:
    return int(args.get("limit", DEFAULT_LIMIT))


def text_of(value: str | None) -> str:
    """``value`` as one line without the block delimiters."""
    return clean(value, block_open=BLOCK_OPEN, block_close=BLOCK_CLOSE)


def dumps(data: Any) -> str:
    return json.dumps(json_safe(data), ensure_ascii=False, separators=(",", ":"))


KEPT_WHOLE: Final = frozenset({"gaps", "finish"})
HEAD_MARGIN: Final = 40


def _shrink(
    data: dict[str, Any], lines: list[tuple[str, str | None]]
) -> tuple[dict[str, Any], list[tuple[str, str | None]]] | None:
    """``data`` cut to a head that fits: the last row of the longest list goes until the JSON
    fits (one short of half the room when there is text, which is the most ``fit`` leaves the head
    beside a full block, else all of it). ``truncated`` says what went and
    ``gaps``, if there, gets ``truncated``. Never cuts the JSON text itself; None when no list is
    left to cut and the head is still too long."""
    budget = MAX_RESULT_CHARS // 2 - 1 if lines else MAX_RESULT_CHARS - HEAD_MARGIN
    if len(dumps(data)) <= budget:
        return data, lines
    data = {k: list(v) if isinstance(v, list) else v for k, v in data.items()}
    dropped: dict[str, int] = {}
    gone: set[str] = set()
    while len(dumps(data)) > budget:
        lists = {k: v for k, v in data.items() if isinstance(v, list) and k not in KEPT_WHOLE}
        lists = {k: v for k, v in lists.items() if v}
        if not lists:
            return None
        key = max(lists, key=lambda k: len(lists[k]))
        row = data[key].pop()
        dropped[key] = dropped.get(key, 0) + 1
        if isinstance(row, dict) and isinstance(row.get("id"), str):
            gone.add(row["id"])
        data["truncated"] = dict(dropped)
    if dropped and isinstance(data.get("gaps"), list) and "truncated" not in data["gaps"]:
        data["gaps"] = [*data["gaps"], "truncated"]
    kept = [(i, t) for i, t in lines if i not in gone]
    return data, kept


def _with_codes(
    ctx: PmoToolContext, head: str, texts: list[tuple[str, str | None]]
) -> list[tuple[str, str | None]]:
    """``texts`` with the raw code of each numbered code id in front of its line; an id the head
    names without a line of its own gets one."""
    if not ctx.codes:
        return texts
    out: list[tuple[str, str | None]] = []
    seen: set[str] = set()
    for ident, text in texts:
        code = ctx.codes.get(ident)
        seen.add(ident)
        out.append((ident, text if code is None else f"{code} — {text}" if text else code))
    out.extend(
        (ident, code)
        for ident, code in ctx.codes.items()
        if ident not in seen and f'"{ident}"' in head
    )
    return out


def result(
    ctx: PmoToolContext,
    data: dict[str, Any],
    texts: Sequence[tuple[str, str | None]] = (),
    refs: Mapping[str, Ref] | None = None,
    visual: Visual | None = None,
) -> ToolOutput:
    """The tool's answer: ``data`` as the JSON head and ``texts`` (id, text) as the block."""
    shrunk = _shrink(data, list(texts))
    if shrunk is None:
        gaps = data.get("gaps")
        too_large: dict[str, Any] = {
            "error": "result_too_large",
            "message": "Ask for fewer rows or a narrower question.",
        }
        if isinstance(gaps, list):
            too_large["gaps"] = gaps
        return ToolOutput(content=dumps(too_large)[:MAX_RESULT_CHARS], is_error=True)
    data, texts = shrunk
    texts = _with_codes(ctx, dumps(data), texts)
    lines = []
    for ref_id, text in texts:
        cleaned = text_of(text)
        if cleaned:
            lines.append(f"{ref_id}: {cleaned}")
    if refs:
        ctx.refs.update(refs)
    if visual is not None:
        ctx.visuals.append(visual)
    content = fit(
        dumps(data), lines, MAX_RESULT_CHARS, block_open=BLOCK_OPEN, block_close=BLOCK_CLOSE
    )
    return ToolOutput(content=content, untrusted=bool(lines))


def next_ref(ctx: PmoToolContext, prefix: str, key: str) -> str:
    """The id ``<prefix><n>`` of the record ``key``: numbered 1, 2, ... across the turn's calls,
    and the same id whenever the same record comes up again."""
    known = ctx.numbered.get((prefix, key))
    if known is not None:
        return known
    n = ctx.seq.get(prefix, 0) + 1
    ctx.seq[prefix] = n
    ctx.numbered[(prefix, key)] = ref_id = f"{prefix}{n}"
    return ref_id


def error(code: str, message: str) -> ToolOutput:
    return ToolOutput(content=dumps({"error": code, "message": message}), is_error=True)


def require_project(ctx: PmoToolContext) -> uuid.UUID:
    if ctx.project_id is None:
        raise ToolError(
            "project_only", "This tool needs a project; this chat is about the portfolio."
        )
    return ctx.project_id


def require_notices(ctx: PmoToolContext) -> None:
    if "notices_claims" not in ctx.readable:
        raise ToolError("not_licensed", "The company does not have the Notices module.")


def require_cost(ctx: PmoToolContext) -> None:
    if not ctx.cost_visible:
        raise ToolError("not_permitted", "Cost figures are not available to this user.")
