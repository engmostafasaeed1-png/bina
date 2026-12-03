"""The tender agent's turn: the worker job ``agent_turn`` (spec 5.4, 5.5, 5.8).

Queueing (``queue_turn``, called by the API under the tender and conversation locks) adds the
person's message and the turn's assistant message (``streaming``), and queues an ``agent_turn``
job whose ``ref_id`` is the assistant message. One turn runs per conversation, at most
``MAX_RUNNING_TURNS`` per tender (``TurnInProgress`` otherwise); a turn whose job died counts
as finished, as ``shown_status`` says.

Storage is provider-neutral (5.8.3). A user message is ``{"text", "user", "can_act"}``:
``can_act`` is the sender's edit right, so a reader's turn gets the read tools only. A turn's
assistant message holds the whole turn in order: ``content["steps"]`` alternates the model's
steps ``{"text", "tool_calls": [{"id", "name", "input"}]}`` and their results
``{"tool_results": [{"call_id", "name", "content", "is_error", "untrusted", "action_id"?}]}``
(``untrusted``: the result carried bidder or web text; once one has, every later turn of the
conversation proposes actions with the injection warning);
``content["text"]`` is the shown answer (the steps' text, without the ``RECOMMENDS:`` line),
``content["recommends"]`` that line's value, ``content["stop"]`` why the turn ended and
``content["prompt_version"]`` the ``AGENT_PROMPT_VERSION`` the turn was answered with. A
``tool`` message is the outcome of a confirmed action (``continue_after_action``): in the
history it replaces the result of the tool call that proposed the action. Thinking and
``provider_state`` are never stored: the state lives on the in-memory messages of the current
turn only.

The turn (``agent_turn``):

- rebuilds the history from the stored messages (``neutral_history``); past
  ``SUMMARY_OVER_TOKENS`` estimated tokens the older turns are summarised by ``agent_fast``
  (task ``agent_summary``) and the summary is kept on the assistant message for later turns;
- loops: one ``converse`` call, its text streamed to ``agent_events`` (``text``, batched every
  ``FLUSH_CHARS`` characters or ``FLUSH_SECONDS``), then each tool call (a ``step`` event, then
  ``run_tool``) and its result appended; until the model answers, ``MAX_STEPS`` tool calls ran,
  the turn's estimated cost reached ``TURN_USD_CAP``, or an action was proposed (an
  ``AgentPendingAction``, ``action_proposed``; ``untrusted_context`` when the turn had read
  bidder or web text);
- stores the answer with its figure check (5.8.4: a sentence with a figure that no tool or
  calculator result of the turn backs is flagged, never dropped), ``figures_checked`` and
  ``done``; a model failure ends it ``error`` (``incomplete`` when some of it had been written)
  with the event ``error``, and no fallback after the first event (the router's rule);
- queues a second opinion (``agent_review``, ``app.tenders.agent_review``) when the stored
  answer recommends awarding or rejecting;
- holds the job's lease across the model calls (``_while_held``); every database step is its
  own short transaction, and the final one first checks the attempt still holds the job;
- then prunes the company's events older than ``EVENTS_KEEP`` of turns no longer being
  written (spec 5.8.5): a finished turn is read from its stored content, not its events.
"""

import asyncio
import json
import logging
import re
import time
import uuid
from collections.abc import AsyncGenerator, Sequence
from contextlib import aclosing
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Final

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.cut_turn import cut_turn_tokens
from app.ai.pricing import claude_default_prices, estimate_usd
from app.ai.types import (
    ConverseError,
    ConverseEvent,
    ConverseMessage,
    ConverseRequest,
    ModelBackend,
    TextDelta,
    ToolCall,
    ToolCallEvent,
    ToolResult,
    TurnEnd,
)
from app.db import tenant_session
from app.documents.storage import ObjectStore
from app.tenders import ai_jobs
from app.tenders.agent_models import (
    AgentConversation,
    AgentEvent,
    AgentMessage,
    AgentPendingAction,
)
from app.tenders.agent_review import wants_review
from app.tenders.agent_tools import TOOLS, AgentToolContext, ToolOutput, run_tool, tool_specs
from app.tenders.ai_jobs import _HELD, LeaseLost, _unless_reclaimed, _while_held
from app.tenders.figures import DIGITS, Backing, figure_list, numbers
from app.tenders.models import Tender, TenderAiRun
from app.tenders.prompts import (
    AGENT_PROMPT_VERSION,
    AGENT_SUMMARY_TASK,
    AGENT_TURN_TASK,
    RECOMMENDS_LINE,
    Language,
    agent_instructions,
    agent_summary_block,
    agent_summary_instructions,
    agent_summary_message,
)
from app.worker.ai_jobs import JobEndedError, run_ai_job, shown_status
from app.worker.queue import ClaimedJob, enqueue

if TYPE_CHECKING:  # app.worker.handlers imports this module to register the handler
    from app.worker.handlers import WorkerContext

logger = logging.getLogger(__name__)

MAX_STEPS: Final = 12  # tool calls per turn
TURN_USD_CAP: Final = Decimal("2")
SUMMARY_OVER_TOKENS: Final = 150_000
KEEP_RECENT_TOKENS: Final = 40_000  # the newest turns kept word for word when summarising
CHARS_PER_TOKEN: Final = 4
MAX_RUNNING_TURNS: Final = 3  # per tender
TURN_RUNNING: Final = ("streaming",)
FLUSH_CHARS: Final = 200
FLUSH_SECONDS: Final = 0.2
MAX_TRANSCRIPT_RESULT: Final = 1_500  # a tool result's characters in a summary's transcript
EVENTS_KEEP: Final = timedelta(days=1)  # finished turns' events are pruned past this age
STEP_SEPARATOR: Final = "\n\n"
FINAL_RUN_STATUSES: Final = ("done", "failed")

# Error codes of a turn (worded by the UI, EN and AR).
STEP_LIMIT: Final = "step_limit"
BUDGET_REACHED: Final = "budget_reached"
NOT_ALLOWED: Final = "not_allowed"
INTERRUPTED: Final = "interrupted"
INTERNAL_ERROR: Final = "internal_error"


class TurnInProgress(Exception):
    """A turn of the conversation is still running, or the tender has ``MAX_RUNNING_TURNS``
    running (the API answers 409 ``run_in_progress``)."""

    code = "run_in_progress"


# --- queueing (the API) ---------------------------------------------------------------------


@dataclass(frozen=True)
class QueuedTurn:
    message_id: uuid.UUID  # the turn's assistant message: its events are the stream
    user_message_id: uuid.UUID | None  # None for a follow-up after an action
    job_id: uuid.UUID


async def _turn_running(session: AsyncSession, message: AgentMessage) -> bool:
    status, _ = await shown_status(
        session, "agent_turn", message.id, message.status, message.error_code, TURN_RUNNING
    )
    return status in TURN_RUNNING


async def _streaming(session: AsyncSession, *conditions: Any) -> list[AgentMessage]:
    return list(
        (
            await session.execute(
                select(AgentMessage)
                .join(
                    AgentConversation,
                    (AgentConversation.tenant_id == AgentMessage.tenant_id)
                    & (AgentConversation.id == AgentMessage.conversation_id),
                )
                .where(
                    AgentMessage.role == "assistant",
                    AgentMessage.status.in_(TURN_RUNNING),
                    *conditions,
                )
            )
        ).scalars()
    )


async def conversation_running(session: AsyncSession, conversation_id: uuid.UUID) -> bool:
    """True while a turn of the conversation has not finished (a dead job's turn has)."""
    for message in await _streaming(session, AgentMessage.conversation_id == conversation_id):
        if await _turn_running(session, message):
            return True
    return False


async def tender_running(session: AsyncSession, tender_id: uuid.UUID) -> int:
    """The tender's turns that have not finished."""
    count = 0
    for message in await _streaming(session, AgentConversation.tender_id == tender_id):
        if await _turn_running(session, message):
            count += 1
    return count


async def _lock(session: AsyncSession, conversation_id: uuid.UUID) -> AgentConversation:
    """Lock the conversation's tender, then the conversation (always in that order)."""
    conversation = (
        await session.execute(
            select(AgentConversation).where(AgentConversation.id == conversation_id)
        )
    ).scalar_one()
    await session.execute(
        select(Tender.id).where(Tender.id == conversation.tender_id).with_for_update()
    )
    return (
        await session.execute(
            select(AgentConversation)
            .where(AgentConversation.id == conversation_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one()


async def _next_seq(session: AsyncSession, conversation_id: uuid.UUID) -> int:
    last = (
        await session.execute(
            select(func.max(AgentMessage.seq)).where(
                AgentMessage.conversation_id == conversation_id
            )
        )
    ).scalar_one()
    return 1 if last is None else int(last) + 1


async def _queue_head(
    session: AsyncSession, conversation: AgentConversation, seq: int, content: dict[str, Any]
) -> tuple[AgentMessage, uuid.UUID]:
    head = AgentMessage(
        id=uuid.uuid4(),
        tenant_id=conversation.tenant_id,
        conversation_id=conversation.id,
        seq=seq,
        role="assistant",
        status="streaming",
        content=content,
    )
    session.add(head)
    await session.flush()
    job_id = await enqueue(session, conversation.tenant_id, "agent_turn", head.id)
    head.job_id = job_id
    conversation.updated_at = datetime.now(UTC)
    await session.flush()
    return head, job_id


async def queue_turn(
    session: AsyncSession,
    conversation_id: uuid.UUID,
    *,
    text: str,
    user_id: str,
    can_act: bool,
) -> QueuedTurn:
    """Add the person's message and queue the turn that answers it. ``can_act`` is the
    sender's edit right (readers chat with the read tools only). Raises ``TurnInProgress``
    while a turn of the conversation runs, or when the tender has ``MAX_RUNNING_TURNS``."""
    conversation = await _lock(session, conversation_id)
    # an action outcome the run hook missed goes in first; this turn comments on it
    await reconcile_actions(session, conversation.id, follow_up=False)
    if await conversation_running(session, conversation.id):
        raise TurnInProgress
    if await tender_running(session, conversation.tender_id) >= MAX_RUNNING_TURNS:
        raise TurnInProgress
    seq = await _next_seq(session, conversation.id)
    user_message = AgentMessage(
        id=uuid.uuid4(),
        tenant_id=conversation.tenant_id,
        conversation_id=conversation.id,
        seq=seq,
        role="user",
        status="done",
        content={"text": text, "user": user_id, "can_act": can_act},
    )
    session.add(user_message)
    head, job_id = await _queue_head(
        session, conversation, seq + 1, {"user": user_id, "can_act": can_act}
    )
    return QueuedTurn(head.id, user_message.id, job_id)


# --- the neutral history --------------------------------------------------------------------


@dataclass(frozen=True)
class StoredMessage:
    seq: int
    role: str
    status: str
    content: dict[str, Any]


def _texts(content: dict[str, Any]) -> list[str]:
    return [str(s.get("text") or "") for s in content.get("steps") or [] if "text" in s]


def _outcomes(rows: Sequence[StoredMessage]) -> dict[str, dict[str, Any]]:
    """The action outcomes (``tool`` messages) by the call id they answer."""
    found: dict[str, dict[str, Any]] = {}
    for row in rows:
        if row.role == "tool":
            for result in row.content.get("tool_results") or []:
                found[str(result.get("call_id"))] = result
    return found


async def prune_events(tenant_id: uuid.UUID) -> int:
    """Delete the company's events older than ``EVENTS_KEEP`` whose turn is no longer being
    written; how many. Best effort: a failure is logged and never fails the turn."""
    cutoff = datetime.now(UTC) - EVENTS_KEEP
    try:
        async with tenant_session(tenant_id) as session:
            finished = select(AgentMessage.id).where(AgentMessage.status.not_in(TURN_RUNNING))
            result = await session.execute(
                delete(AgentEvent).where(
                    AgentEvent.created_at < cutoff, AgentEvent.message_id.in_(finished)
                )
            )
            return int(getattr(result, "rowcount", 0) or 0)
    except Exception as exc:
        logger.warning("Agent events not pruned: %s", type(exc).__name__)
        return 0


def _balanced(messages: list[ConverseMessage]) -> list[ConverseMessage]:
    """Every tool call answered by the next message, and no result without its call: a call
    whose result is missing is dropped, as is a result whose call is."""
    out: list[ConverseMessage] = []
    for index, message in enumerate(messages):
        if message.role == "assistant" and message.tool_calls:
            following = messages[index + 1] if index + 1 < len(messages) else None
            answered = (
                {r.call_id for r in following.tool_results}
                if following is not None and following.role == "tool"
                else set()
            )
            calls = [c for c in message.tool_calls if c.id in answered]
            message = ConverseMessage("assistant", message.text, calls, [], message.provider_state)
            if not calls and not message.text.strip():
                continue
        elif message.role == "tool":
            previous = out[-1] if out else None
            asked = (
                {c.id for c in previous.tool_calls}
                if previous is not None and previous.role == "assistant"
                else set()
            )
            results = [r for r in message.tool_results if r.call_id in asked]
            if not results:
                continue
            message = ConverseMessage("tool", tool_results=results)
        out.append(message)
    return out


def neutral_history(rows: Sequence[StoredMessage]) -> list[ConverseMessage]:
    """The stored messages as the model's history (no provider state). An unfinished turn
    (``streaming``) is left out. An action's outcome replaces the result of the call that
    proposed it; an outcome whose call is not found is told as a note."""
    outcomes = _outcomes(rows)
    merged: set[str] = set()
    messages: list[ConverseMessage] = []
    for row in rows:
        if row.role == "user":
            text = str(row.content.get("text") or "").strip()
            if text:
                messages.append(ConverseMessage("user", text))
        elif row.role == "assistant":
            if row.status in TURN_RUNNING:
                continue
            for step in row.content.get("steps") or []:
                if "tool_results" in step:
                    results = []
                    for r in step["tool_results"]:
                        call_id = str(r.get("call_id"))
                        outcome = outcomes.get(call_id)
                        if outcome is not None:
                            merged.add(call_id)
                            r = outcome
                        results.append(
                            ToolResult(
                                call_id, str(r.get("content") or ""), bool(r.get("is_error"))
                            )
                        )
                    messages.append(ConverseMessage("tool", tool_results=results))
                else:
                    # A call stored without a name (an OpenAI-compatible stream can assemble
                    # one) is not replayed: a provider may refuse a nameless tool use. Its
                    # result goes with it (``_balanced``).
                    calls = [
                        ToolCall(str(c["id"]), str(c["name"]), dict(c.get("input") or {}))
                        for c in step.get("tool_calls") or []
                        if str(c.get("name") or "").strip()
                    ]
                    text = str(step.get("text") or "")
                    if text.strip() or calls:
                        messages.append(ConverseMessage("assistant", text, calls))
        elif row.role == "tool":
            for r in row.content.get("tool_results") or []:
                if str(r.get("call_id")) not in merged:
                    messages.append(
                        ConverseMessage(
                            "user",
                            f"Result of the action {r.get('name')} you proposed earlier: "
                            f"{r.get('content')}",
                        )
                    )
    return _balanced(messages)


def estimate_tokens(system: str, messages: Sequence[ConverseMessage]) -> int:
    chars = len(system)
    for m in messages:
        chars += len(m.text)
        chars += sum(len(c.name) + len(json.dumps(c.input)) for c in m.tool_calls)
        chars += sum(len(r.content) for r in m.tool_results)
    return chars // CHARS_PER_TOKEN


def transcript(rows: Sequence[StoredMessage], summary: str | None) -> str:
    """The rows as plain text for a summary (tool results shortened)."""
    lines: list[str] = []
    if summary:
        lines.append(f"Summary of what came before: {summary}")
    for row in rows:
        if row.role == "user":
            lines.append(f"Person: {row.content.get('text') or ''}")
        elif row.role == "assistant" and row.status not in TURN_RUNNING:
            for step in row.content.get("steps") or []:
                for r in step.get("tool_results") or []:
                    content = str(r.get("content") or "")[:MAX_TRANSCRIPT_RESULT]
                    lines.append(f"Tool {r.get('name')}: {content}")
                if step.get("text"):
                    lines.append(f"Assistant: {step['text']}")
                for c in step.get("tool_calls") or []:
                    lines.append(f"Assistant called {c.get('name')} {json.dumps(c.get('input'))}")
        elif row.role == "tool":
            for r in row.content.get("tool_results") or []:
                content = str(r.get("content") or "")[:MAX_TRANSCRIPT_RESULT]
                lines.append(f"Action result {r.get('name')}: {content}")
    return "\n".join(lines)


def recent_start(rows: Sequence[StoredMessage]) -> int:
    """The index of the first row kept word for word when summarising: the newest turns
    (each starting at a person's message) that fit ``KEEP_RECENT_TOKENS``, at least the last
    one."""
    starts = [i for i, r in enumerate(rows) if r.role == "user"]
    if not starts:
        return len(rows)
    keep = starts[-1]
    for start in reversed(starts[:-1]):
        tail = neutral_history(rows[start:])
        if estimate_tokens("", tail) > KEEP_RECENT_TOKENS:
            break
        keep = start
    return keep


# --- the answer: the RECOMMENDS line and the figure check -----------------------------------

_RECOMMENDS: Final = re.compile(
    rf"^[ \t*_`]*{RECOMMENDS_LINE}[ \t*_`]*([A-Za-z]*)[^\n]*$", re.IGNORECASE | re.MULTILINE
)


def split_recommends(text: str) -> tuple[str, str | None]:
    """The text without its ``RECOMMENDS:`` lines, and the last line's value (``award``,
    ``reject`` or ``none``; None when there is no valid one)."""
    values = [v.lower() for v in _RECOMMENDS.findall(text)]
    value = next((v for v in reversed(values) if v in ("award", "reject", "none")), None)
    cleaned = _RECOMMENDS.sub("", text)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    return cleaned, value


def _held_from(pending: str) -> int:
    """Where text still being streamed must wait: a last line that may become the
    ``RECOMMENDS:`` line is held back until it is known."""
    start = pending.rfind("\n") + 1
    fragment = pending[start:].lstrip(" \t*_`").upper()
    if not fragment or RECOMMENDS_LINE.startswith(fragment) or fragment.startswith(RECOMMENDS_LINE):
        return start
    return len(pending)


# Ids of the tool results (B1, I12, I1.1, F3, R1, D2, W1, S1, T1, L1, T2-I5) are not figures.
_AGENT_ID: Final = re.compile(
    r"(?<![A-Za-z0-9])(?:T\d+-I\d+(?:\.\d+)*|[BFIRDWSTL]\d+(?:\.\d+)*)(?!\d|\.\d)"
)
_LIST_MARKER: Final = re.compile(r"^(\s*(?:[-*•]\s*)?\d+[.)])\s+")
_SENTENCE_END: Final = re.compile(r"(?<=[.!?؟])\s+")


def _figures(sentence: str) -> list[str]:
    return figure_list(_AGENT_ID.sub(" ", sentence.translate(DIGITS)))


def check_figures(text: str, backing: Backing) -> list[dict[str, Any]]:
    """The sentences of ``text`` with a figure that ``backing`` does not back: each with its
    span in ``text`` (``start``, ``end``), the sentence and the unbacked figures. List markers
    and ids are not figures."""
    flags: list[dict[str, Any]] = []
    offset = 0
    for line in text.split("\n"):
        marker = _LIST_MARKER.match(line)
        marked = 0 if marker is None else len(marker.group(1))  # a marker ends no sentence
        ends = [m.end() for m in _SENTENCE_END.finditer(line) if m.start() > marked]
        cuts = [0, *ends, len(line)]
        for n, (a, b) in enumerate(zip(cuts, cuts[1:], strict=False)):
            sentence = line[a:b]
            body = sentence if n > 0 else " " * marked + sentence[marked:]
            unbacked = [f for f in _figures(body) if not backing.backs(f)]
            if unbacked:
                stripped = sentence.strip()
                start = offset + a + (len(sentence) - len(sentence.lstrip()))
                flags.append(
                    {
                        "start": start,
                        "end": start + len(stripped),
                        "sentence": stripped,
                        "figures": list(dict.fromkeys(unbacked)),
                    }
                )
        offset += len(line) + 1
    return flags


# --- the turn -------------------------------------------------------------------------------


class _EventWriteFailed(Exception):
    """Writing a text event failed (the database, not the model)."""


@dataclass
class _Loaded:
    message_id: uuid.UUID
    conversation_id: uuid.UUID
    tender_id: uuid.UUID
    language: Language
    user: str
    can_act: bool
    follow_up: str | None  # the action whose outcome this turn comments on
    rows: list[StoredMessage]
    summary: dict[str, Any] | None  # the latest stored summary {"upto_seq", "text"}
    # An earlier turn read bidder or web text: it is still in the model's context (replayed,
    # or folded into the summary), so an action proposed now carries the injection warning.
    untrusted: bool = False


# Tools that can return bidder or web text, for stored results that predate the per-result
# ``untrusted`` flag (read conservatively: any such result counts).
_UNTRUSTED_TOOLS: Final = frozenset(
    {
        "get_levelling",
        "get_item",
        "list_findings",
        "get_finding",
        "read_document",
        "search_documents",
        "get_bid",
        "get_scores",
        "search_past_tenders",
        "get_bidder_history",
        "search_web",
        "get_market_signals",
    }
)


def _read_untrusted(rows: Sequence[StoredMessage]) -> bool:
    """Whether any earlier turn's tool result carried bidder or web text."""
    for row in rows:
        if row.role != "assistant":
            continue
        for step in row.content.get("steps") or []:
            for result in step.get("tool_results") or []:
                flag = result.get("untrusted")
                if flag is None:
                    flag = result.get("name") in _UNTRUSTED_TOOLS and not result.get("is_error")
                if flag:
                    return True
    return False


@dataclass
class _Called:
    text: str
    calls: list[ToolCall]
    end: TurnEnd | ConverseError


@dataclass
class _Action:
    id: uuid.UUID
    tool: str
    input: dict[str, Any]
    estimate: dict[str, Any]


def _event(
    tenant_id: uuid.UUID, message_id: uuid.UUID, seq: int, kind: str, data: Any
) -> AgentEvent:
    return AgentEvent(
        id=uuid.uuid4(), tenant_id=tenant_id, message_id=message_id, seq=seq, type=kind, data=data
    )


async def _next_event_seq(session: AsyncSession, message_id: uuid.UUID) -> int:
    last = (
        await session.execute(
            select(func.max(AgentEvent.seq)).where(AgentEvent.message_id == message_id)
        )
    ).scalar_one()
    return 1 if last is None else int(last) + 1


def _rows(messages: Sequence[AgentMessage]) -> list[StoredMessage]:
    return [StoredMessage(m.seq, m.role, m.status, dict(m.content or {})) for m in messages]


def _has_text(content: dict[str, Any]) -> bool:
    return any(t.strip() for t in _texts(content))


async def _load(job: ClaimedJob) -> _Loaded | None:
    """The turn's inputs; None when its message is gone or finished. A message that already
    has events was started by an attempt that died: it ends ``interrupted`` (no model is
    called twice for one turn)."""
    async with tenant_session(job.tenant_id) as session:
        head = (
            await session.execute(
                select(AgentMessage).where(AgentMessage.id == job.ref_id).with_for_update()
            )
        ).scalar_one_or_none()
        if head is None or head.status not in TURN_RUNNING:
            logger.warning("Agent message %s of job %s is gone or finished", job.ref_id, job.id)
            return None
        seq = await _next_event_seq(session, head.id)
        if seq > 1:
            content = dict(head.content or {})
            incomplete = _has_text(content)
            head.status = "incomplete" if incomplete else "error"
            head.error_code = INTERRUPTED
            session.add(
                _event(
                    job.tenant_id,
                    head.id,
                    seq,
                    "error",
                    {"code": INTERRUPTED, "incomplete": incomplete},
                )
            )
            logger.info("Agent turn %s was interrupted by a dead attempt", head.id)
            return None
        conversation = (
            await session.execute(
                select(AgentConversation).where(AgentConversation.id == head.conversation_id)
            )
        ).scalar_one()
        earlier = (
            await session.execute(
                select(AgentMessage)
                .where(
                    AgentMessage.conversation_id == conversation.id,
                    AgentMessage.seq < head.seq,
                )
                .order_by(AgentMessage.seq)
            )
        ).scalars()
        rows = _rows(list(earlier))
        content = dict(head.content or {})
        last_user = next((r for r in reversed(rows) if r.role == "user"), None)
        can_act = content.get("can_act")
        if can_act is None:
            can_act = bool(last_user and last_user.content.get("can_act"))
        user = content.get("user") or (last_user.content.get("user") if last_user else None)
        summary = next(
            (
                r.content["summary"]
                for r in reversed(rows)
                if r.role == "assistant" and isinstance(r.content.get("summary"), dict)
            ),
            None,
        )
        return _Loaded(
            message_id=head.id,
            conversation_id=conversation.id,
            tender_id=conversation.tender_id,
            language="ar" if conversation.language == "ar" else "en",
            user=str(user or "system:agent"),
            can_act=bool(can_act),
            follow_up=content.get("follow_up"),
            rows=rows,
            summary=summary,
            untrusted=_read_untrusted(rows),
        )


@dataclass
class _Turn:
    job: ClaimedJob
    loaded: _Loaded
    backend: ModelBackend
    store: ObjectStore | None
    seq: int = 1
    steps: list[dict[str, Any]] = field(default_factory=list)
    sources: set[str] = field(default_factory=set)
    usd: Decimal = Decimal(0)
    input_tokens: int = 0
    output_tokens: int = 0
    model: str | None = None
    provider: str | None = None
    calls_run: int = 0
    untrusted: bool = False
    streamed: bool = False  # some answer text was sent as events
    summary: dict[str, Any] | None = None  # a summary made by this turn
    # The prices of this turn's last recorded call, for a call of the turn that timed out.
    _last_prices: tuple[Decimal, Decimal] | None = None
    _pending: str = ""
    _flushed_at: float = 0.0
    _partial: list[str] = field(default_factory=list)

    @property
    def tenant_id(self) -> uuid.UUID:
        return self.job.tenant_id

    # events ---------------------------------------------------------------------------------

    async def event(self, kind: str, data: dict[str, Any]) -> None:
        async with tenant_session(self.tenant_id) as session:
            session.add(_event(self.tenant_id, self.loaded.message_id, self.seq, kind, data))
        self.seq += 1

    async def _flush(self, final: bool = False) -> None:
        cut = len(self._pending) if final else _held_from(self._pending)
        out = self._pending[:cut]
        self._pending = self._pending[cut:]
        out = _RECOMMENDS.sub("", out)  # the tag line is stored, never shown
        if final:
            out = out.rstrip()
        self._flushed_at = time.monotonic()
        if out:
            await self.event("text", {"text": out})

    async def _text(self, text: str, first: bool) -> None:
        if first and self.streamed:
            self._pending += STEP_SEPARATOR
        self.streamed = True
        self._pending += text
        if (
            len(self._pending) >= FLUSH_CHARS
            or time.monotonic() - self._flushed_at >= FLUSH_SECONDS
        ):
            await self._flush()

    # cost -----------------------------------------------------------------------------------

    def _price(self, end: TurnEnd | ConverseError) -> tuple[Decimal, Decimal]:
        """The prices ``end`` was recorded at in ``ai_usage`` (one source for the turn cap and
        the usage rows). A call the agent itself ended (a timeout) carries none: it takes the
        prices of the turn's last recorded call, else Claude's prices for its model (the
        highest when unknown, so the cap errs on the side of stopping)."""
        if end.price_in_usd is not None and end.price_out_usd is not None:
            self._last_prices = (end.price_in_usd, end.price_out_usd)
            return self._last_prices
        if end.model is None and self._last_prices is not None:
            return self._last_prices
        return claude_default_prices(end.model or "")

    async def _count(self, end: TurnEnd | ConverseError, *, answering: bool = True) -> None:
        """Add the call's tokens and cost to the turn. Only the answer's own calls
        (``answering``), not the summary's, name the model and provider shown on the turn."""
        price_in, price_out = self._price(end)
        self.usd += estimate_usd(price_in, price_out, end.input_tokens, end.output_tokens)
        self.input_tokens += end.input_tokens
        self.output_tokens += end.output_tokens
        if not answering:
            return
        if end.model:
            self.model = end.model
        if end.provider:
            self.provider = end.provider

    # model calls ----------------------------------------------------------------------------

    async def _stream(self, request: ConverseRequest, show: bool) -> _Called:
        calls: list[ToolCall] = []
        end: TurnEnd | ConverseError | None = None
        first = True
        stream: AsyncGenerator[ConverseEvent, None] = self.backend.converse(request)
        async with aclosing(stream):
            async for event in stream:
                if isinstance(event, TextDelta):
                    self._partial.append(event.text)
                    if show and event.text:
                        try:
                            await self._text(event.text, first)
                        except Exception as exc:
                            raise _EventWriteFailed from exc
                        first = False
                elif isinstance(event, ToolCallEvent):
                    calls.append(event.call)
                else:
                    end = event
                    break
        if end is None:
            end = ConverseError("ai_unavailable")
        return _Called("".join(self._partial), calls, end)

    async def converse(self, request: ConverseRequest, *, show: bool = True) -> _Called:
        """One model call, its text streamed as events (``show``); a timeout or a backend
        that raised is a ``ConverseError``. The lease is renewed while it runs."""
        self._partial = []

        async def call() -> _Called:
            try:
                return await asyncio.wait_for(
                    self._stream(request, show), timeout=ai_jobs.MODEL_TIMEOUT_SECONDS
                )
            except TimeoutError:
                # The provider may have billed the call: count its estimated use (the router or
                # the usage recorder records the same estimate in ai_usage).
                answered = "".join(self._partial)
                tokens_in, tokens_out = cut_turn_tokens(request, len(answered))
                return _Called(
                    answered,
                    [],
                    ConverseError("timeout", input_tokens=tokens_in, output_tokens=tokens_out),
                )
            except LeaseLost:
                raise
            except _EventWriteFailed as exc:  # our database, not the model: the turn fails
                raise (exc.__cause__ or exc) from None
            except Exception as exc:  # a backend bug; its message may quote the history
                logger.warning("Agent model call failed: %s", type(exc).__name__)
                return _Called("".join(self._partial), [], ConverseError("ai_unavailable"))

        called = await _while_held(self.job, call())
        if show:
            await self._flush(final=True)
        await self._count(called.end, answering=request.task != AGENT_SUMMARY_TASK)
        return called

    # history --------------------------------------------------------------------------------

    async def history(self, system: str) -> list[ConverseMessage]:
        loaded = self.loaded
        rows = loaded.rows
        summary = loaded.summary
        if summary is not None:
            upto = int(summary.get("upto_seq") or 0)
            rows = [r for r in rows if r.seq > upto]
        messages = self._with_summary(summary, neutral_history(rows))
        if estimate_tokens(system, messages) > SUMMARY_OVER_TOKENS:
            keep = recent_start(rows)
            older, recent = rows[:keep], rows[keep:]
            if older:
                text = transcript(older, None if summary is None else str(summary.get("text")))
                made = await self.summarise(text)
                summary = None if made is None else {"upto_seq": older[-1].seq, "text": made}
                self.summary = summary
                messages = self._with_summary(summary, neutral_history(recent))
        if loaded.follow_up is not None and (not messages or messages[-1].role == "assistant"):
            messages.append(
                ConverseMessage(
                    "user",
                    "The action you proposed has finished; its result is in the conversation. "
                    "Tell me what it found.",
                )
            )
        return messages

    @staticmethod
    def _with_summary(
        summary: dict[str, Any] | None, messages: list[ConverseMessage]
    ) -> list[ConverseMessage]:
        if summary is None or not summary.get("text"):
            return messages
        return [ConverseMessage("user", agent_summary_block(str(summary["text"]))), *messages]

    async def summarise(self, text: str) -> str | None:
        """The ``agent_fast`` summary of the older turns; None when it failed (the older turns
        are then left out)."""
        called = await self.converse(
            ConverseRequest(
                task=AGENT_SUMMARY_TASK,
                system=agent_summary_instructions(),
                messages=[ConverseMessage("user", agent_summary_message(text))],
                tools=[],
                max_tokens=2000,
            ),
            show=False,
        )
        if isinstance(called.end, ConverseError) or not called.text.strip():
            logger.info(
                "Agent summary failed; older turns left out of turn %s", self.loaded.message_id
            )
            return None
        return called.text.strip()

    # tools ----------------------------------------------------------------------------------

    async def run_call(self, ctx: AgentToolContext, call: ToolCall) -> ToolOutput:
        tool = TOOLS.get(call.name)
        await self.event(
            "step",
            {
                "call_id": call.id,
                "tool": call.name,
                "kind": "unknown" if tool is None else tool.kind,
                "label": step_label(call),
            },
        )
        if tool is not None and tool.kind == "action" and not self.loaded.can_act:
            return ToolOutput(
                json.dumps(
                    {
                        "error": NOT_ALLOWED,
                        "message": "This person cannot run actions; answer with the read tools.",
                    }
                ),
                is_error=True,
            )
        return await _while_held(self.job, run_tool(ctx, call.name, call.input))

    # storing --------------------------------------------------------------------------------

    def _content(self, stop: str | None) -> dict[str, Any]:
        loaded = self.loaded
        steps: list[dict[str, Any]] = []
        recommends: str | None = None
        for step in self.steps:
            if "text" in step:
                text, value = split_recommends(str(step["text"]))
                recommends = value or recommends
                step = {**step, "text": text}
            steps.append(step)
        shown = STEP_SEPARATOR.join(t for t in (s.get("text", "") for s in steps) if t)
        content: dict[str, Any] = {
            "user": loaded.user,
            "can_act": loaded.can_act,
            "steps": steps,
            "text": shown,
            "recommends": recommends,
            "stop": stop,
            "prompt_version": AGENT_PROMPT_VERSION,
        }
        if loaded.follow_up is not None:
            content["follow_up"] = loaded.follow_up
        if self.summary is not None:
            content["summary"] = self.summary
        return content

    async def save_progress(self) -> None:
        """The steps so far, so a reload shows them while the turn runs."""
        async with tenant_session(self.tenant_id) as session:
            await session.execute(
                update(AgentMessage)
                .where(
                    AgentMessage.id == self.loaded.message_id, AgentMessage.status == "streaming"
                )
                .values(content=self._content(None))
            )

    async def finish(
        self,
        stop: str | None,
        *,
        status: str = "done",
        error_code: str | None = None,
        actions: Sequence[_Action] = (),
    ) -> None:
        """Store the turn (only while this attempt holds its job) with its figure check, its
        proposed actions and its last events, in one transaction."""
        content = self._content(stop)
        flags = check_figures(content["text"], Backing(self.sources))
        async with tenant_session(self.tenant_id) as session:
            held = (
                await session.execute(_HELD, {"id": self.job.id, "attempts": self.job.attempts})
            ).first()
            if held is None:
                raise LeaseLost
            head = (
                await session.execute(
                    select(AgentMessage)
                    .where(AgentMessage.id == self.loaded.message_id)
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if head is None or head.status not in TURN_RUNNING:
                return
            head.content = content
            head.status, head.error_code = status, error_code
            head.figure_flags = flags
            head.model, head.provider = self.model, self.provider
            head.input_tokens, head.output_tokens = self.input_tokens, self.output_tokens
            head.usd_estimate = self.usd
            await session.execute(
                update(AgentConversation)
                .where(AgentConversation.id == self.loaded.conversation_id)
                .values(updated_at=datetime.now(UTC))
            )
            seq = self.seq
            for action in actions:
                session.add(
                    AgentPendingAction(
                        id=action.id,
                        tenant_id=self.tenant_id,
                        message_id=head.id,
                        tool=action.tool,
                        input=action.input,
                        estimate=action.estimate,
                        untrusted_context=self.untrusted,
                        status="proposed",
                    )
                )
            await session.flush()
            if status == "done" and wants_review(content):
                # an answer that recommends awarding or rejecting gets a second opinion
                await enqueue(session, self.tenant_id, "agent_review", head.id)
            for action in actions:
                session.add(
                    _event(
                        self.tenant_id,
                        head.id,
                        seq,
                        "action_proposed",
                        {
                            "action_id": str(action.id),
                            "tool": action.tool,
                            "input": action.input,
                            "estimate": action.estimate,
                            "untrusted_context": self.untrusted,
                        },
                    )
                )
                seq += 1
            session.add(
                _event(
                    self.tenant_id,
                    head.id,
                    seq,
                    "figures_checked",
                    {"flags": flags, "checked": len(self.sources) > 0},
                )
            )
            seq += 1
            if status == "done":
                last = {"stop": stop, "recommends": content["recommends"]}
                session.add(_event(self.tenant_id, head.id, seq, "done", last))
            else:
                last = {"code": error_code, "incomplete": status == "incomplete"}
                session.add(_event(self.tenant_id, head.id, seq, "error", last))
            seq += 1
        self.seq = seq
        await prune_events(self.tenant_id)
        logger.info(
            "Agent turn %s %s (%s): %d tool calls, %d flagged sentences",
            self.loaded.message_id,
            status,
            stop or error_code,
            self.calls_run,
            len(flags),
        )

    async def fail(self, code: str) -> None:
        """End the turn on a model failure: what it wrote is kept (``incomplete``)."""
        status = (
            "incomplete"
            if any(s.get("text") or s.get("tool_calls") for s in self.steps)
            else "error"
        )
        await self.finish(None, status=status, error_code=code)

    # the loop -------------------------------------------------------------------------------

    async def run(self) -> None:
        loaded = self.loaded
        system = agent_instructions(loaded.language)
        messages = await self.history(system)
        for row in loaded.rows:  # the outcome this follow-up comments on backs figures too
            if row.role == "tool" and row.content.get("action_id") == loaded.follow_up:
                for outcome in row.content.get("tool_results") or []:
                    self.sources |= numbers(str(outcome.get("content") or ""))
        tools = tool_specs(actions=loaded.can_act)
        ctx = AgentToolContext(
            tenant_id=self.tenant_id,
            user=loaded.user,
            tender_id=loaded.tender_id,
            backend=self.backend,
            store=self.store,
        )
        pinned: str | None = None
        while True:
            if self.usd >= TURN_USD_CAP:
                await self.finish(BUDGET_REACHED)
                return
            called = await self.converse(
                ConverseRequest(
                    task=AGENT_TURN_TASK,
                    system=system,
                    messages=list(messages),
                    tools=tools,
                    pin_provider=pinned,
                )
            )
            if isinstance(called.end, ConverseError):
                if called.text.strip():
                    self.steps.append({"text": called.text, "tool_calls": []})
                await self.fail(called.end.code)
                return
            step: dict[str, Any] = {
                "text": called.text,
                "tool_calls": [
                    {"id": c.id, "name": c.name, "input": c.input} for c in called.calls
                ],
            }
            if pinned is None:  # every later step goes to the provider of the first one
                pinned = called.end.provider
            if not called.calls:
                self.steps.append(step)
                if called.end.stop_reason == "max_tokens":
                    await self.finish(None, status="incomplete", error_code="max_tokens")
                else:
                    await self.finish("end_turn")
                return
            messages.append(
                ConverseMessage(
                    "assistant",
                    called.text,
                    called.calls,
                    provider_state=called.end.provider_state,
                )
            )
            over_budget = self.usd >= TURN_USD_CAP
            results: list[dict[str, Any]] = []
            actions: list[_Action] = []
            limited = False
            for call in called.calls:
                if over_budget or self.calls_run >= MAX_STEPS:
                    limited = limited or not over_budget
                    code = BUDGET_REACHED if over_budget else STEP_LIMIT
                    out = ToolOutput(
                        json.dumps(
                            {"error": code, "message": "The turn's limit is reached; not run."}
                        ),
                        is_error=True,
                    )
                else:
                    self.calls_run += 1
                    out = await self.run_call(ctx, call)
                    if out.usd:  # a paid tool (web search) counts toward the cap at once
                        self.usd += out.usd
                        over_budget = self.usd >= TURN_USD_CAP
                result: dict[str, Any] = {
                    "call_id": call.id,
                    "name": call.name,
                    "content": out.content,
                    "is_error": out.is_error,
                    "untrusted": out.untrusted,
                }
                if out.untrusted:
                    self.untrusted = True
                if out.figures_source and not out.is_error:
                    self.sources |= numbers(out.content)
                if out.action is not None and not out.is_error:
                    action = _Action(
                        uuid.uuid4(), out.action.tool, out.action.input, out.action.estimate
                    )
                    result["action_id"] = str(action.id)
                    actions.append(action)
                results.append(result)
            self.steps.append(step)
            self.steps.append({"tool_results": results})
            messages.append(
                ConverseMessage(
                    "tool",
                    tool_results=[
                        ToolResult(r["call_id"], r["content"], r["is_error"]) for r in results
                    ],
                )
            )
            if actions:
                await self.finish("action_proposed", actions=actions)
                return
            if over_budget:
                await self.finish(BUDGET_REACHED)
                return
            if limited:
                await self.finish("max_steps")
                return
            await self.save_progress()


def step_label(call: ToolCall) -> str:
    """A short label of a tool call for its step chip: the tool and its simple inputs."""
    parts = [
        f"{key}={value}"
        for key, value in call.input.items()
        if isinstance(value, str | int | float) and not isinstance(value, bool)
    ]
    label = call.name if not parts else f"{call.name} ({', '.join(parts)})"
    return label[:120]


async def _turn(job: ClaimedJob, ctx: "WorkerContext") -> None:
    loaded = await _load(job)
    if loaded is None:
        return
    backend: ModelBackend = await ctx.backends.for_tenant(job.tenant_id)
    turn = _Turn(job, loaded, backend, ctx.store, untrusted=loaded.untrusted)
    try:
        await turn.run()
    except LeaseLost:
        raise
    except Exception as exc:
        logger.warning("Agent turn %s failed: %s", loaded.message_id, type(exc).__name__)
        try:
            await turn.fail(INTERNAL_ERROR)
        except Exception as store_exc:
            logger.warning(
                "Could not end agent turn %s: %s", loaded.message_id, type(store_exc).__name__
            )
        raise JobEndedError(INTERNAL_ERROR) from exc


async def agent_turn(job: ClaimedJob, ctx: "WorkerContext") -> None:
    """Worker handler for ``agent_turn`` jobs (``job.ref_id`` is the turn's assistant message).
    A failure is never retried with a new model call: the turn ends with ``error``."""
    await run_ai_job(job, lambda: _unless_reclaimed(job, _turn(job, ctx)), mark_turn_failed)


async def mark_turn_failed(job: ClaimedJob, code: str) -> None:
    """Mark the job's turn ``error`` with ``code`` and write the ``error`` event, when it is
    still ``streaming`` (a skipped job: the licence reason; a final failure)."""
    async with tenant_session(job.tenant_id) as session:
        changed = (
            await session.execute(
                update(AgentMessage)
                .where(AgentMessage.id == job.ref_id, AgentMessage.status.in_(TURN_RUNNING))
                .values(status="error", error_code=code)
                .returning(AgentMessage.id)
            )
        ).first()
        if changed is not None:
            seq = await _next_event_seq(session, job.ref_id)
            session.add(
                _event(job.tenant_id, job.ref_id, seq, "error", {"code": code, "incomplete": False})
            )


# --- actions: the outcome and the follow-up turn --------------------------------------------


def run_outcome(tool: str, run: TenderAiRun) -> dict[str, Any]:
    """A confirmed action's run as a compact result for the model."""
    return {
        "action": tool,
        "status": run.status,
        "error_code": run.error_code,
        "uncited_count": run.uncited_count,
        "invalid_count": run.invalid_count,
        "unverified_count": run.unverified_count,
        "note": "Use the read tools to see what the run produced.",
    }


def _call_of(head: AgentMessage, action_id: uuid.UUID) -> str | None:
    for step in (head.content or {}).get("steps") or []:
        for result in step.get("tool_results") or []:
            if result.get("action_id") == str(action_id):
                return str(result.get("call_id"))
    return None


async def append_action_result(
    session: AsyncSession, action: AgentPendingAction, outcome: dict[str, Any]
) -> AgentMessage | None:
    """Add the action's outcome to its conversation as a ``tool`` message: the result of the
    tool call that proposed it (also used for a cancelled action, ``{"status":
    "cancelled"}``). The caller holds the conversation locked (``_lock``). None when the
    proposing message is gone."""
    head = (
        await session.execute(select(AgentMessage).where(AgentMessage.id == action.message_id))
    ).scalar_one_or_none()
    if head is None:
        return None
    call_id = _call_of(head, action.id) or f"action-{action.id}"
    message = AgentMessage(
        id=uuid.uuid4(),
        tenant_id=action.tenant_id,
        conversation_id=head.conversation_id,
        seq=await _next_seq(session, head.conversation_id),
        role="tool",
        status="done",
        content={
            "action_id": str(action.id),
            "tool_results": [
                {
                    "call_id": call_id,
                    "name": action.tool,
                    "content": json.dumps(outcome, ensure_ascii=False, default=str),
                    "is_error": False,
                }
            ],
        },
    )
    session.add(message)
    await session.flush()
    return message


async def _has_outcome(session: AsyncSession, action: AgentPendingAction) -> bool:
    found = (
        await session.execute(
            select(AgentMessage.id)
            .where(
                AgentMessage.role == "tool",
                AgentMessage.content["action_id"].astext == str(action.id),
            )
            .limit(1)
        )
    ).first()
    return found is not None


async def _run_outcome(session: AsyncSession, action: AgentPendingAction) -> dict[str, Any] | None:
    """The outcome of the action's run as users see it (a run whose job died is ``failed``,
    ``interrupted``); None while it has not finished, or when the action has no run."""
    if action.run_id is None:
        return None
    run = await session.get(TenderAiRun, action.run_id, populate_existing=True)
    if run is None:
        return None
    status, code = await ai_jobs.shown(session, run)
    if status not in FINAL_RUN_STATUSES:
        return None
    return {**run_outcome(action.tool, run), "status": status, "error_code": code}


async def _apply_outcome(
    session: AsyncSession,
    action_id: uuid.UUID,
    outcome: dict[str, Any] | None,
    *,
    follow_up: bool,
) -> uuid.UUID | None:
    """``continue_after_action`` inside the caller's transaction. Locks the tender, then the
    conversation, then the action (the order every agent path uses)."""
    message_id = (
        await session.execute(
            select(AgentPendingAction.message_id).where(AgentPendingAction.id == action_id)
        )
    ).scalar_one_or_none()
    if message_id is None:
        return None
    head = (
        await session.execute(select(AgentMessage).where(AgentMessage.id == message_id))
    ).scalar_one()
    conversation = await _lock(session, head.conversation_id)
    action = (
        await session.execute(
            select(AgentPendingAction)
            .where(AgentPendingAction.id == action_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    if action.status != "confirmed" or await _has_outcome(session, action):
        return None
    if outcome is None:
        outcome = await _run_outcome(session, action)
        if outcome is None:
            return None
    action.status = "done" if outcome.get("status") == "done" else "failed"
    await append_action_result(session, action, outcome)
    if not follow_up:
        return None
    if await conversation_running(session, conversation.id) or (
        await tender_running(session, conversation.tender_id) >= MAX_RUNNING_TURNS
    ):
        logger.info("Follow-up of action %s not queued: turns are running", action.id)
        return None
    content = dict(head.content or {})
    follow, _ = await _queue_head(
        session,
        conversation,
        await _next_seq(session, conversation.id),
        {
            "user": content.get("user"),
            "can_act": bool(content.get("can_act")),
            "follow_up": str(action.id),
        },
    )
    return follow.id


async def continue_after_action(
    tenant_id: uuid.UUID, action_id: uuid.UUID, outcome: dict[str, Any] | None = None
) -> uuid.UUID | None:
    """When a confirmed action's run has finished (``done`` or ``failed``, a dead job counting
    as ``failed``): the action ends ``done`` or ``failed``, its outcome is added as the result
    of the call that proposed it, and a follow-up turn is queued so the agent comments on it
    (none while another turn of the conversation runs or the tender has ``MAX_RUNNING_TURNS``;
    the next turn then sees the outcome). ``outcome`` is given for an action with no run
    (rules only). Returns the follow-up turn's message id; None when nothing was due. An
    action gets its outcome once: a second call is a no-op."""
    async with tenant_session(tenant_id) as session:
        return await _apply_outcome(session, action_id, outcome, follow_up=True)


async def reconcile_actions(
    session: AsyncSession, conversation_id: uuid.UUID, *, follow_up: bool = True
) -> list[uuid.UUID]:
    """Apply the outcome of every confirmed action of the conversation whose run has finished
    but has none yet. The run hook is the fast path; this catches a hook that never ran (a
    worker that died, a reaped job, a failed hook). Called when a conversation is read, and
    before a turn is queued (``follow_up=False``: that turn comments on it). Returns the
    follow-up turns queued.

    Locks only what is due: an action is first checked without locks (its run has finished and
    it has no outcome yet), so reading a conversation whose action is still running takes no
    lock on the tender or the conversation. ``_apply_outcome`` checks again under its locks."""
    pending = (
        await session.execute(
            select(AgentPendingAction)
            .join(
                AgentMessage,
                (AgentMessage.tenant_id == AgentPendingAction.tenant_id)
                & (AgentMessage.id == AgentPendingAction.message_id),
            )
            .where(
                AgentMessage.conversation_id == conversation_id,
                AgentPendingAction.status == "confirmed",
                AgentPendingAction.run_id.is_not(None),
            )
            .order_by(AgentPendingAction.created_at)
        )
    ).scalars()
    queued: list[uuid.UUID] = []
    for action in list(pending):
        if await _has_outcome(session, action) or await _run_outcome(session, action) is None:
            continue
        follow = await _apply_outcome(session, action.id, None, follow_up=follow_up)
        if follow is not None:
            queued.append(follow)
    return queued


async def after_tender_run(job: ClaimedJob) -> None:
    """The hook run after every tender run job (``job.ref_id`` is the run): a confirmed agent
    action waiting for that run gets its outcome and follow-up turn. Best effort: a failure is
    logged and never fails the run's job."""
    try:
        async with tenant_session(job.tenant_id) as session:
            ids = list(
                (
                    await session.execute(
                        select(AgentPendingAction.id).where(
                            AgentPendingAction.run_id == job.ref_id,
                            AgentPendingAction.status == "confirmed",
                        )
                    )
                ).scalars()
            )
        for action_id in ids:
            await continue_after_action(job.tenant_id, action_id)
    except Exception as exc:
        logger.warning("Agent follow-up after run %s failed: %s", job.ref_id, type(exc).__name__)
