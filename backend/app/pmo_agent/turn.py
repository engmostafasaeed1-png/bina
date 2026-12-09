"""The PMO agent's turn: the worker job ``pmo_agent_turn``.

``queue_turn`` (called by the API) adds the person's message and the turn's assistant message
(``streaming``) and queues the job whose ``ref_id`` is the assistant message. One turn runs per
conversation, and at most ``MAX_RUNNING`` per project (or for the portfolio) in a company;
``TurnInProgress`` otherwise. The check is advisory: it holds the conversation row locked only.

A user message is ``{"text", "language", "roles", "user"}``: the roles are the asker's, so the
worker can rebuild who is asking and show money only to those who may see it. An assistant
message's ``content`` is ``{"steps", "text", "stop", "prompt_version", "language"}``; ``steps``
alternates the model's steps ``{"text", "tool_calls": [{"id", "name", "input"}]}`` and their
results ``{"tool_results": [{"call_id", "name", "content", "is_error"}]}``.

The turn (``pmo_agent_turn``) loops: one ``converse`` call, its text streamed to
``pmo_agent_events`` (``text``, batched), then each tool call (a ``step`` event whose label is a
key the frontend words, then ``run_tool``) and its result; until the model answers, ``MAX_STEPS``
tool calls ran (one last call without tools asks for an answer from what the turn has), or the
turn's estimated cost reached ``TURN_USD_CAP``. A question starts on the quick task and moves to
the deep one after ``ESCALATE_AFTER`` tool calls. The answer is stored with its figure check, the
records its ids stand for and its charts; the events ``refs``, ``visuals``, ``figures_checked``
and ``done`` (or ``error``) end the stream. Only the previous ``HISTORY_TURNS`` turns are sent to
the model, as text: their tool steps are not replayed.
"""

import asyncio
import logging
import time
import uuid
from collections.abc import AsyncGenerator, Sequence
from contextlib import aclosing
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Final, Literal

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent_core.figures import check_figures
from app.ai.cut_turn import cut_turn_tokens
from app.ai.pricing import claude_default_prices, estimate_usd
from app.ai.router import PROVIDER_CHANGED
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
    ToolSpec,
    TurnEnd,
)
from app.auth import CurrentUser
from app.db import tenant_session
from app.documents.storage import ObjectStore
from app.overview.api import readable_modules_of
from app.pmo_agent.models import PmoAgentConversation, PmoAgentEvent, PmoAgentMessage
from app.pmo_agent.prompts import (
    AGENT_ID_PATTERN,
    Language,
    Tier,
    choose_tier,
    detect_language,
    system_prompt,
)
from app.pmo_agent.tools import run_tool, tool_specs
from app.pmo_agent.tools.base import MAX_RESULT_CHARS as MAX_RESULT_CHARS
from app.pmo_agent.tools.base import PmoToolContext, ToolOutput, error
from app.projects.models import Project
from app.roles import sees_cost
from app.tenders import ai_jobs
from app.tenders.ai_jobs import _HELD, LeaseLost, _unless_reclaimed, _while_held
from app.tenders.figures import Backing, numbers
from app.tenders.levelling import json_safe
from app.worker.ai_jobs import JobEndedError, run_ai_job, shown_status
from app.worker.queue import ClaimedJob, enqueue

if TYPE_CHECKING:  # app.worker.handlers imports this module to register the handler
    from app.worker.handlers import WorkerContext

logger = logging.getLogger(__name__)

MAX_STEPS: Final = 8  # tool calls per turn
TURN_USD_CAP: Final = Decimal("0.40")
HISTORY_TURNS: Final = 6  # the person's questions (the new one included) the model is shown
MAX_TOKENS: Final = 2_000
ESCALATE_AFTER: Final = 5  # tool calls on the quick task before the deep one takes over
MAX_RUNNING: Final = 3  # running turns per project (or the portfolio) in a company
TURN_RUNNING: Final = ("streaming",)
QUICK_TASK: Final = "pmo_agent_quick"
DEEP_TASK: Final = "pmo_agent_deep"
PROMPT_VERSION: Final = "pmo-agent-1"
FLUSH_CHARS: Final = 200
FLUSH_SECONDS: Final = 0.2
EVENTS_KEEP: Final = timedelta(days=1)  # finished turns' events are pruned past this age
STEP_SEPARATOR: Final = "\n\n"
MAX_VISUALS: Final = 3

# Why a turn ended (worded by the UI) and error codes.
STEP_LIMIT: Final = "step_limit"
BUDGET_REACHED: Final = "budget_reached"
INTERRUPTED: Final = "interrupted"
INTERNAL_ERROR: Final = "internal_error"
NO_ANSWER: Final = "no_answer"

FINAL_ANSWER_NOTE: Final = (
    "\n\nYou have used all your tool calls for this turn. Answer now, from the results you "
    "already have, and say what you could not check."
)


class TurnInProgress(Exception):
    """A turn of the conversation is still running, or ``MAX_RUNNING`` turns of its project (or
    of the portfolio) are (the API answers 409 ``run_in_progress``)."""

    code = "run_in_progress"


# --- queueing (the API) ---------------------------------------------------------------------


@dataclass(frozen=True)
class QueuedTurn:
    message_id: uuid.UUID  # the turn's assistant message: its events are the stream
    user_message_id: uuid.UUID


async def _running_messages(session: AsyncSession, *conditions: Any) -> list[PmoAgentMessage]:
    """The assistant messages still ``streaming`` whose job has not died."""
    found = (
        await session.execute(
            select(PmoAgentMessage)
            .join(
                PmoAgentConversation,
                (PmoAgentConversation.tenant_id == PmoAgentMessage.tenant_id)
                & (PmoAgentConversation.id == PmoAgentMessage.conversation_id),
            )
            .where(
                PmoAgentMessage.role == "assistant",
                PmoAgentMessage.status.in_(TURN_RUNNING),
                *conditions,
            )
        )
    ).scalars()
    alive: list[PmoAgentMessage] = []
    for message in found:
        status, _ = await shown_status(
            session, "pmo_agent_turn", message.id, message.status, message.error_code, TURN_RUNNING
        )
        if status in TURN_RUNNING:
            alive.append(message)
    return alive


async def conversation_running(session: AsyncSession, conversation_id: uuid.UUID) -> bool:
    """True while a turn of the conversation has not finished (a dead job's turn has)."""
    return bool(
        await _running_messages(session, PmoAgentMessage.conversation_id == conversation_id)
    )


async def _project_running(session: AsyncSession, conversation: PmoAgentConversation) -> int:
    """The running turns of other conversations of the same project (or portfolio)."""
    same_scope = (
        PmoAgentConversation.project_id.is_(None)
        if conversation.project_id is None
        else PmoAgentConversation.project_id == conversation.project_id
    )
    return len(
        await _running_messages(
            session,
            PmoAgentConversation.tenant_id == conversation.tenant_id,
            PmoAgentConversation.id != conversation.id,
            same_scope,
        )
    )


async def _next_seq(session: AsyncSession, conversation_id: uuid.UUID) -> int:
    last = (
        await session.execute(
            select(func.max(PmoAgentMessage.seq)).where(
                PmoAgentMessage.conversation_id == conversation_id
            )
        )
    ).scalar_one()
    return 1 if last is None else int(last) + 1


async def queue_turn(
    session: AsyncSession,
    conversation_id: uuid.UUID,
    *,
    text: str,
    user_id: str,
    roles: list[str],
) -> QueuedTurn:
    """Add the person's message and queue the turn that answers it. Raises ``TurnInProgress``
    while a turn of the conversation runs, or when ``MAX_RUNNING`` run for its project. The
    ``MAX_RUNNING`` limit is advisory: it is counted under the conversation's row lock only, so
    two conversations queued at once may both pass it."""
    conversation = (
        await session.execute(
            select(PmoAgentConversation)
            .where(PmoAgentConversation.id == conversation_id)
            .with_for_update()
        )
    ).scalar_one()
    if await conversation_running(session, conversation.id):
        raise TurnInProgress
    if await _project_running(session, conversation) >= MAX_RUNNING:
        raise TurnInProgress
    seq = await _next_seq(session, conversation.id)
    previous = (
        await session.execute(
            select(PmoAgentMessage.content["language"].astext)
            .where(
                PmoAgentMessage.conversation_id == conversation.id, PmoAgentMessage.role == "user"
            )
            .order_by(PmoAgentMessage.seq.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    language = detect_language(text, "ar" if previous == "ar" else "en")
    user_message = PmoAgentMessage(
        id=uuid.uuid4(),
        tenant_id=conversation.tenant_id,
        conversation_id=conversation.id,
        seq=seq,
        role="user",
        status="done",
        content={"text": text, "language": language, "roles": list(roles), "user": user_id},
    )
    head = PmoAgentMessage(
        id=uuid.uuid4(),
        tenant_id=conversation.tenant_id,
        conversation_id=conversation.id,
        seq=seq + 1,
        role="assistant",
        status="streaming",
        tier=choose_tier(text, conversation.project_id is None),
        content={"user": user_id, "language": language},
    )
    session.add_all([user_message, head])
    await session.flush()
    await enqueue(session, conversation.tenant_id, "pmo_agent_turn", head.id)
    conversation.updated_at = datetime.now(UTC)
    await session.flush()
    return QueuedTurn(head.id, user_message.id)


# --- the history ----------------------------------------------------------------------------


@dataclass(frozen=True)
class StoredMessage:
    seq: int
    role: str
    status: str
    content: dict[str, Any]


def neutral_history(rows: Sequence[StoredMessage]) -> list[ConverseMessage]:
    """The model's history: the last ``HISTORY_TURNS`` questions (each from the person's
    message on), as the person's text and the assistant's shown text; tool steps are not
    replayed. An unfinished turn and an answer with no text are left out."""
    starts = [i for i, r in enumerate(rows) if r.role == "user"]
    first = starts[-HISTORY_TURNS] if len(starts) > HISTORY_TURNS else 0
    asked = starts[-1] if starts else -1  # the new question stays whatever came before it
    messages: list[ConverseMessage] = []
    pending: ConverseMessage | None = None  # a question held until its answer is known
    for index, row in enumerate(rows[first:], start=first):
        text = str(row.content.get("text") or "").strip()
        if row.role == "user":
            if pending is not None:  # its turn has no answer text: the question is dropped
                pending = None
            if text:
                message = ConverseMessage("user", text)
                if index == asked:
                    messages.append(message)
                else:
                    pending = message
        elif row.status not in TURN_RUNNING and text and pending is not None:
            messages.extend([pending, ConverseMessage("assistant", text)])
            pending = None
    return messages


async def prune_events(tenant_id: uuid.UUID) -> int:
    """Delete the company's events older than ``EVENTS_KEEP`` whose turn is no longer being
    written; how many. Best effort: a failure is logged and never fails the turn."""
    cutoff = datetime.now(UTC) - EVENTS_KEEP
    try:
        async with tenant_session(tenant_id) as session:
            finished = select(PmoAgentMessage.id).where(PmoAgentMessage.status.not_in(TURN_RUNNING))
            result = await session.execute(
                delete(PmoAgentEvent).where(
                    PmoAgentEvent.created_at < cutoff, PmoAgentEvent.message_id.in_(finished)
                )
            )
            return int(getattr(result, "rowcount", 0) or 0)
    except Exception as exc:
        logger.warning("PMO agent events not pruned: %s", type(exc).__name__)
        return 0


# --- the turn -------------------------------------------------------------------------------


class _EventWriteFailed(Exception):
    """Writing a text event failed (the database, not the model)."""


@dataclass
class _Loaded:
    message_id: uuid.UUID
    conversation_id: uuid.UUID
    project_id: uuid.UUID | None
    project_name: str | None
    language: Language
    tier: Tier
    user: CurrentUser
    rows: list[StoredMessage]


def _provider_changed(end: TurnEnd | ConverseError) -> bool:
    return isinstance(end, ConverseError) and end.code == PROVIDER_CHANGED


@dataclass
class _Called:
    text: str
    calls: list[ToolCall]
    end: TurnEnd | ConverseError


def _event(
    tenant_id: uuid.UUID, message_id: uuid.UUID, seq: int, kind: str, data: Any
) -> PmoAgentEvent:
    return PmoAgentEvent(
        id=uuid.uuid4(), tenant_id=tenant_id, message_id=message_id, seq=seq, type=kind, data=data
    )


async def _next_event_seq(session: AsyncSession, message_id: uuid.UUID) -> int:
    last = (
        await session.execute(
            select(func.max(PmoAgentEvent.seq)).where(PmoAgentEvent.message_id == message_id)
        )
    ).scalar_one()
    return 1 if last is None else int(last) + 1


def _has_text(content: dict[str, Any]) -> bool:
    return any(str(s.get("text") or "").strip() for s in content.get("steps") or [] if "text" in s)


async def _load(job: ClaimedJob) -> _Loaded | None:
    """The turn's inputs; None when its message is gone or finished. A message that already
    has events was started by an attempt that died: it ends ``interrupted`` (no model is
    called twice for one turn)."""
    async with tenant_session(job.tenant_id) as session:
        head = (
            await session.execute(
                select(PmoAgentMessage).where(PmoAgentMessage.id == job.ref_id).with_for_update()
            )
        ).scalar_one_or_none()
        if head is None or head.status not in TURN_RUNNING:
            logger.warning("PMO agent message %s of job %s is gone or finished", job.ref_id, job.id)
            return None
        seq = await _next_event_seq(session, head.id)
        if seq > 1:
            incomplete = _has_text(dict(head.content or {}))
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
            return None
        conversation = (
            await session.execute(
                select(PmoAgentConversation).where(PmoAgentConversation.id == head.conversation_id)
            )
        ).scalar_one()
        earlier = (
            await session.execute(
                select(PmoAgentMessage)
                .where(
                    PmoAgentMessage.conversation_id == conversation.id,
                    PmoAgentMessage.seq < head.seq,
                )
                .order_by(PmoAgentMessage.seq)
            )
        ).scalars()
        rows = [StoredMessage(m.seq, m.role, m.status, dict(m.content or {})) for m in earlier]
        asked = next((r for r in reversed(rows) if r.role == "user"), None)
        asked_content = asked.content if asked is not None else {}
        content = dict(head.content or {})
        user_id = str(content.get("user") or asked_content.get("user") or "system:agent")
        roles = frozenset(str(r) for r in asked_content.get("roles") or [])
        name = None
        if conversation.project_id is not None:
            name = (
                await session.execute(
                    select(Project.name).where(Project.id == conversation.project_id)
                )
            ).scalar_one_or_none()
        language: Language = "ar" if asked_content.get("language") == "ar" else "en"
        return _Loaded(
            message_id=head.id,
            conversation_id=conversation.id,
            project_id=conversation.project_id,
            project_name=name,
            language=language,
            tier="deep" if head.tier == "deep" else "quick",
            user=CurrentUser(user_id=user_id, tenant_id=job.tenant_id, email="", roles=roles),
            rows=rows,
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
    tier: Tier = "quick"
    stay_quick: bool = False  # the deep route is another provider than the turn's: no escalation
    streamed: bool = False  # some answer text was sent as events
    refs: dict[str, dict[str, str]] = field(default_factory=dict)
    visuals: list[dict[str, Any]] = field(default_factory=list)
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

    async def _flush(self) -> None:
        out, self._pending = self._pending, ""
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
        """The prices ``end`` was recorded at in ``ai_usage``; a call the turn itself ended (a
        timeout) takes the last recorded call's, else Claude's for its model (the highest when
        unknown, so the cap errs on the side of stopping)."""
        if end.price_in_usd is not None and end.price_out_usd is not None:
            self._last_prices = (end.price_in_usd, end.price_out_usd)
            return self._last_prices
        if end.model is None and self._last_prices is not None:
            return self._last_prices
        return claude_default_prices(end.model or "")

    def _count(self, end: TurnEnd | ConverseError) -> None:
        """Add the call's tokens and cost to the turn."""
        price_in, price_out = self._price(end)
        self.usd += estimate_usd(price_in, price_out, end.input_tokens, end.output_tokens)
        self.input_tokens += end.input_tokens
        self.output_tokens += end.output_tokens
        if end.model:
            self.model = end.model
        if end.provider:
            self.provider = end.provider

    # model calls ----------------------------------------------------------------------------

    async def _stream(self, request: ConverseRequest) -> _Called:
        calls: list[ToolCall] = []
        end: TurnEnd | ConverseError | None = None
        first = True
        stream: AsyncGenerator[ConverseEvent, None] = self.backend.converse(request)
        async with aclosing(stream):
            async for event in stream:
                if isinstance(event, TextDelta):
                    self._partial.append(event.text)
                    if event.text:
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

    async def converse(self, request: ConverseRequest, *, escalating: bool = False) -> _Called:
        """One model call, its text streamed as events; a timeout or a backend that raised is a
        ``ConverseError``. The lease is renewed while it runs. An escalating call that the router
        refuses as ``provider_changed`` is not counted: it never reached a provider."""
        self._partial = []

        async def call() -> _Called:
            try:
                return await asyncio.wait_for(
                    self._stream(request), timeout=ai_jobs.MODEL_TIMEOUT_SECONDS
                )
            except TimeoutError:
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
                logger.warning("PMO agent model call failed: %s", type(exc).__name__)
                return _Called("".join(self._partial), [], ConverseError("ai_unavailable"))

        called = await _while_held(self.job, call())
        await self._flush()
        if not (escalating and _provider_changed(called.end)):
            self._count(called.end)
        return called

    async def converse_routed(
        self,
        system: str,
        messages: list[ConverseMessage],
        tools: list[ToolSpec],
        pinned: str | None,
    ) -> _Called:
        """One model call on the turn's task. The call that first escalates to the deep task,
        when the router refuses it as ``provider_changed`` (the deep route is another provider
        than the turn's), is retried once on the quick task, which the turn then keeps."""
        escalating = (
            self.tier == "quick" and not self.stay_quick and self.calls_run >= ESCALATE_AFTER
        )
        request = ConverseRequest(
            task=self.task(),
            system=system,
            messages=list(messages),
            tools=tools,
            max_tokens=MAX_TOKENS,
            pin_provider=pinned,
        )
        called = await self.converse(request, escalating=escalating)
        if escalating and _provider_changed(called.end):
            self.tier, self.stay_quick = "quick", True
            called = await self.converse(replace(request, task=QUICK_TASK))
        return called

    def task(self) -> str:
        """The quick task, until ``ESCALATE_AFTER`` tool calls ran (or the question was deep)."""
        if self.tier == "quick" and not self.stay_quick and self.calls_run >= ESCALATE_AFTER:
            self.tier = "deep"
        return DEEP_TASK if self.tier == "deep" else QUICK_TASK

    # tools ----------------------------------------------------------------------------------

    async def run_call(self, ctx: PmoToolContext, call: ToolCall) -> ToolOutput:
        await self.event(
            "step", {"call_id": call.id, "tool": call.name, "label": {"tool": call.name}}
        )
        return await _while_held(self.job, run_tool(ctx, call.name, call.input))

    # storing --------------------------------------------------------------------------------

    def _text_shown(self) -> str:
        return STEP_SEPARATOR.join(
            t for t in (str(s.get("text") or "").strip() for s in self.steps if "text" in s) if t
        )

    def _content(self, stop: str | None) -> dict[str, Any]:
        return {
            "steps": self.steps,
            "text": self._text_shown(),
            "stop": stop,
            "prompt_version": PROMPT_VERSION,
            "language": self.loaded.language,
        }

    def _collect(self, ctx: PmoToolContext, text: str) -> None:
        """The records the answer's ids stand for, and the turn's charts (the last of each
        kind, at most ``MAX_VISUALS``)."""
        for found in AGENT_ID_PATTERN.finditer(text):
            ref_id = found.group(0).strip("[]")
            ref = ctx.refs.get(ref_id)
            if ref is not None and ref_id not in self.refs:
                self.refs[ref_id] = {"type": ref.type, "label": ref.label, "href": ref.href}
        last: dict[str, Any] = {}
        for visual in ctx.visuals:
            last.pop(visual.kind, None)  # a repeated kind moves to its last position
            last[visual.kind] = visual
        self.visuals = [
            {"kind": v.kind, "data": json_safe(v.data)} for v in list(last.values())[-MAX_VISUALS:]
        ]

    async def save_progress(self) -> None:
        """The steps so far, so a reload shows them while the turn runs."""
        async with tenant_session(self.tenant_id) as session:
            await session.execute(
                update(PmoAgentMessage)
                .where(
                    PmoAgentMessage.id == self.loaded.message_id,
                    PmoAgentMessage.status == "streaming",
                )
                .values(content=self._content(None))
            )

    async def finish(
        self,
        ctx: PmoToolContext,
        stop: str | None,
        *,
        status: str = "done",
        error_code: str | None = None,
        event: Literal["done", "error"] = "done",
    ) -> None:
        """Store the turn (only while this attempt holds its job) with its figure check, refs
        and charts, and write its last events, in one transaction."""
        content = self._content(stop)
        self._collect(ctx, content["text"])
        flags = check_figures(content["text"], Backing(self.sources), AGENT_ID_PATTERN)
        async with tenant_session(self.tenant_id) as session:
            held = (
                await session.execute(_HELD, {"id": self.job.id, "attempts": self.job.attempts})
            ).first()
            if held is None:
                raise LeaseLost
            head = (
                await session.execute(
                    select(PmoAgentMessage)
                    .where(PmoAgentMessage.id == self.loaded.message_id)
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if head is None or head.status not in TURN_RUNNING:
                return
            head.content = content
            head.status, head.error_code = status, error_code
            head.figure_flags = flags
            head.refs = self.refs
            head.visuals = self.visuals
            head.tier = self.tier
            head.model, head.provider = self.model, self.provider
            head.input_tokens, head.output_tokens = self.input_tokens, self.output_tokens
            head.usd_estimate = self.usd
            await session.execute(
                update(PmoAgentConversation)
                .where(PmoAgentConversation.id == self.loaded.conversation_id)
                .values(updated_at=datetime.now(UTC))
            )
            last: dict[str, Any] = (
                {"stop": stop, "incomplete": status == "incomplete"}
                if event == "done"
                else {"code": error_code, "incomplete": status == "incomplete"}
            )
            events: list[tuple[str, dict[str, Any]]] = [
                ("refs", {"refs": self.refs}),
                ("visuals", {"visuals": self.visuals}),
                ("figures_checked", {"flags": flags, "checked": len(self.sources) > 0}),
                (event, last),
            ]
            seq = self.seq
            for kind, data in events:
                session.add(_event(self.tenant_id, head.id, seq, kind, data))
                seq += 1
        self.seq = seq
        await prune_events(self.tenant_id)
        logger.info(
            "PMO agent turn %s %s (%s): %d tool calls, %d flagged sentences",
            self.loaded.message_id,
            status,
            stop or error_code,
            self.calls_run,
            len(flags),
        )

    async def fail(self, ctx: PmoToolContext, code: str) -> None:
        """End the turn on a model failure: what it wrote is kept (``incomplete``)."""
        status = "incomplete" if self._text_shown() else "error"
        await self.finish(ctx, None, status=status, error_code=code, event="error")

    # the loop -------------------------------------------------------------------------------

    async def _answer_from_results(
        self, ctx: PmoToolContext, system: str, messages: list[ConverseMessage], pinned: str | None
    ) -> None:
        """The last call of a turn that used all its tool calls: no tools, an answer from what
        the turn has. A tool call it still makes is ignored."""
        called = await self.converse_routed(system + FINAL_ANSWER_NOTE, messages, [], pinned)
        if isinstance(called.end, ConverseError):
            if called.text.strip():
                self.steps.append({"text": called.text, "tool_calls": []})
            await self.fail(ctx, called.end.code)
            return
        self.steps.append({"text": called.text, "tool_calls": []})
        if not called.text.strip():  # the model gave no answer from what it had
            await self.finish(
                ctx, STEP_LIMIT, status="incomplete", error_code=NO_ANSWER, event="error"
            )
            return
        await self.finish(ctx, STEP_LIMIT)

    async def run(self, ctx: PmoToolContext) -> None:
        loaded = self.loaded
        self.tier = loaded.tier
        system = system_prompt(
            loaded.language,
            loaded.project_id is None,
            loaded.project_name,
            datetime.now(UTC).date(),
        )
        messages = neutral_history(loaded.rows)
        tools = tool_specs()
        pinned: str | None = None
        while True:
            if self.usd >= TURN_USD_CAP:
                await self.finish(
                    ctx, BUDGET_REACHED, status="incomplete", error_code=BUDGET_REACHED
                )
                return
            called = await self.converse_routed(system, messages, tools, pinned)
            if isinstance(called.end, ConverseError):
                if called.text.strip():
                    self.steps.append({"text": called.text, "tool_calls": []})
                await self.fail(ctx, called.end.code)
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
                    status = "incomplete" if called.text.strip() else "error"
                    await self.finish(
                        ctx, None, status=status, error_code="max_tokens", event="error"
                    )
                else:
                    await self.finish(ctx, "end_turn")
                return
            messages.append(
                ConverseMessage(
                    "assistant",
                    called.text,
                    called.calls,
                    provider_state=called.end.provider_state,
                )
            )
            results: list[dict[str, Any]] = []
            for call in called.calls:
                if self.calls_run >= MAX_STEPS:
                    out = error(STEP_LIMIT, "The turn's tool limit is reached; not run.")
                else:
                    self.calls_run += 1
                    out = await self.run_call(ctx, call)
                    if not out.is_error:
                        self.sources |= numbers(out.content)
                results.append(
                    {
                        "call_id": call.id,
                        "name": call.name,
                        "content": out.content,
                        "is_error": out.is_error,
                    }
                )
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
            if self.usd < TURN_USD_CAP and self.calls_run >= MAX_STEPS:
                await self._answer_from_results(ctx, system, messages, pinned)
                return
            await self.save_progress()


async def _context(job: ClaimedJob, loaded: _Loaded, store: ObjectStore | None) -> PmoToolContext:
    async with tenant_session(job.tenant_id) as session:
        readable = await readable_modules_of(session, job.tenant_id)
    return PmoToolContext(
        tenant_id=job.tenant_id,
        user=loaded.user,
        project_id=loaded.project_id,
        readable=readable,
        cost_visible=sees_cost(loaded.user),
        store=store,
    )


async def _turn(job: ClaimedJob, ctx: "WorkerContext") -> None:
    loaded = await _load(job)
    if loaded is None:
        return
    backend: ModelBackend = await ctx.backends.for_tenant(job.tenant_id)
    tools = await _context(job, loaded, ctx.store)
    turn = _Turn(job, loaded, backend, ctx.store)
    try:
        await turn.run(tools)
    except LeaseLost:
        raise
    except Exception as exc:
        logger.warning("PMO agent turn %s failed: %s", loaded.message_id, type(exc).__name__)
        try:
            await turn.fail(tools, INTERNAL_ERROR)
        except Exception as store_exc:
            logger.warning(
                "Could not end PMO agent turn %s: %s", loaded.message_id, type(store_exc).__name__
            )
        raise JobEndedError(INTERNAL_ERROR) from exc


async def pmo_agent_turn(job: ClaimedJob, ctx: "WorkerContext") -> None:
    """Worker handler for ``pmo_agent_turn`` jobs (``job.ref_id`` is the turn's assistant
    message). A failure is never retried with a new model call: the turn ends with ``error``."""
    await run_ai_job(job, lambda: _unless_reclaimed(job, _turn(job, ctx)), mark_turn_failed)


async def mark_turn_failed(job: ClaimedJob, code: str) -> None:
    """Mark the job's turn ``error`` with ``code`` and write the ``error`` event, when it is
    still ``streaming`` (a skipped job: the licence reason; a final failure)."""
    async with tenant_session(job.tenant_id) as session:
        changed = (
            await session.execute(
                update(PmoAgentMessage)
                .where(PmoAgentMessage.id == job.ref_id, PmoAgentMessage.status.in_(TURN_RUNNING))
                .values(status="error", error_code=code)
                .returning(PmoAgentMessage.id)
            )
        ).first()
        if changed is not None:
            seq = await _next_event_seq(session, job.ref_id)
            session.add(
                _event(job.tenant_id, job.ref_id, seq, "error", {"code": code, "incomplete": False})
            )
