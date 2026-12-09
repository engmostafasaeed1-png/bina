"""The PMO agent's API (spec 5.8): conversations, messages and the live stream of a turn.

Every route is under ``module_guard("pmo")`` and needs ``CAN_READ``. A conversation is private
to the person who started it: every route filters by company and person, so another person's
conversation or message looks exactly like a missing one (404, never 403).

- ``POST|GET /projects/{pid}/pmo-agent/conversations`` start or list the person's conversations
  about a project (the most recently used first); ``POST|GET /pmo-agent/portfolio/conversations``
  do the same for the whole portfolio (``project_id`` null).
- ``GET /pmo-agent/conversations/{cid}`` gives the conversation with its messages, oldest first.
  A turn whose job died shows ``interrupted``.
- ``POST /pmo-agent/conversations/{cid}/messages`` ``{text}`` adds the person's message and
  queues the turn (``turn.queue_turn``): 202 with the turn's assistant message, whose events are
  the stream. 409 ``run_in_progress`` while a turn of the conversation runs or the project (or
  the portfolio) has three running; 422 ``message_empty`` or ``message_too_long``.
- ``GET /pmo-agent/messages/{mid}/events?after=`` streams the turn's stored events as
  server-sent events; the browser resumes with ``Last-Event-ID``.
"""

import uuid
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Annotated, Any, Final, Literal

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent_core.sse import EVENTS_PER_POLL, Ev, event_stream
from app.audit import record_event
from app.auth import CurrentUser
from app.db import tenant_session
from app.licensing.enforce import module_guard
from app.pmo.settings import ensure_project
from app.pmo_agent import turn
from app.pmo_agent.models import PmoAgentConversation, PmoAgentEvent, PmoAgentMessage
from app.roles import CAN_READ, require_roles
from app.worker.ai_jobs import shown_status

router = APIRouter(tags=["pmo-agent"], dependencies=[Depends(module_guard("pmo"))])

Readers = Annotated[CurrentUser, Depends(require_roles(*CAN_READ))]

TITLE_MAX_LENGTH: Final = 200
TITLE_FROM_TEXT: Final = 80  # an untitled conversation takes its first message's start
MESSAGE_MAX_LENGTH: Final = 2_000
POLL_SECONDS: Final = 0.3
HEARTBEAT_SECONDS: Final = 15.0
STREAM_SECONDS: Final = 360.0  # six minutes: a turn's own cap is five
SHOWN_CONTENT: Final = ("text", "stop", "language")  # the rest of a message's content is internal
MAX_EVENT_SEQ: Final = 2**31 - 1  # the events' seq is an int4

# Module-level so the tests can shorten them.
poll_seconds = POLL_SECONDS
heartbeat_seconds = HEARTBEAT_SECONDS
stream_seconds = STREAM_SECONDS

ErrorCode = Literal[
    "conversation_not_found",
    "message_not_found",
    "run_in_progress",
    "message_empty",
    "message_too_long",
]
_STATUS: Final[dict[str, int]] = {
    "conversation_not_found": 404,
    "message_not_found": 404,
    "run_in_progress": 409,
    "message_empty": 422,
    "message_too_long": 422,
}
MESSAGES: Final[dict[str, str]] = {
    "conversation_not_found": "Conversation not found.",
    "message_not_found": "Message not found.",
    "run_in_progress": "The assistant is still answering. Wait for it to finish.",
    "message_empty": "Write a message first.",
    "message_too_long": f"A message is at most {MESSAGE_MAX_LENGTH} characters.",
}


class PmoAgentError(Exception):
    """A refused PMO agent request: answered ``{"detail", "code"}``."""

    def __init__(self, code: ErrorCode) -> None:
        super().__init__(code)
        self.code: ErrorCode = code

    @property
    def status(self) -> int:
        return _STATUS[self.code]


async def pmo_agent_error_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, PmoAgentError)
    return JSONResponse(
        status_code=exc.status, content={"detail": MESSAGES[exc.code], "code": exc.code}
    )


# --- views ----------------------------------------------------------------------------------


class ConversationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Annotated[str, Field(max_length=TITLE_MAX_LENGTH)] = ""
    language: Literal["en", "ar"] = "en"

    @field_validator("title")
    @classmethod
    def _strip(cls, value: str) -> str:
        return value.strip()


class MessageIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # blank and too long are refused by the route with worded codes, not a raw 422
    text: str

    @field_validator("text")
    @classmethod
    def _stripped(cls, value: str) -> str:
        return value.strip()


class ConversationView(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID | None  # null: a conversation about the portfolio
    title: str
    language: str
    created_at: datetime
    updated_at: datetime
    running: bool  # a turn of the conversation has not finished


class MessageView(BaseModel):
    id: uuid.UUID
    seq: int
    role: str
    status: str  # streaming, done, incomplete, error (a dead turn: error code interrupted)
    error_code: str | None
    content: dict[str, Any]  # text, stop, language, steps (``[{"tool"}]``)
    figure_flags: list[Any]
    refs: dict[str, Any]
    visuals: list[Any]
    tier: str | None
    model: str | None
    provider: str | None
    created_at: datetime


class ConversationDetail(BaseModel):
    conversation: ConversationView
    messages: list[MessageView]


class QueuedView(BaseModel):
    message_id: uuid.UUID  # the turn's assistant message: GET its events
    user_message_id: uuid.UUID


# --- helpers --------------------------------------------------------------------------------


async def _mine_or_404(
    session: AsyncSession, user: CurrentUser, conversation_id: uuid.UUID
) -> PmoAgentConversation:
    found = (
        await session.execute(
            select(PmoAgentConversation).where(
                PmoAgentConversation.id == conversation_id,
                PmoAgentConversation.tenant_id == user.tenant_id,
                PmoAgentConversation.created_by == user.user_id,
            )
        )
    ).scalar_one_or_none()
    if found is None:
        raise PmoAgentError("conversation_not_found")
    return found


async def _conversation_view(
    session: AsyncSession, conversation: PmoAgentConversation
) -> ConversationView:
    return ConversationView(
        id=conversation.id,
        project_id=conversation.project_id,
        title=conversation.title,
        language=conversation.language,
        created_at=conversation.created_at,
        updated_at=conversation.updated_at,
        running=await turn.conversation_running(session, conversation.id),
    )


async def _message_view(session: AsyncSession, message: PmoAgentMessage) -> MessageView:
    """The message as a person sees it: a streaming turn whose job died is over."""
    content = message.content or {}
    status, code = message.status, message.error_code
    if message.role == "assistant":  # only a turn has a job
        status, code = await shown_status(
            session, "pmo_agent_turn", message.id, status, code, turn.TURN_RUNNING
        )
        if status not in turn.TURN_RUNNING and status != message.status:
            status = "incomplete" if content.get("text") or content.get("steps") else "error"
    shown: dict[str, Any] = {k: content[k] for k in SHOWN_CONTENT if k in content}
    # one chip per tool call, in order: the tool's name only (no inputs, results or ids)
    chips = [
        {"tool": str(call.get("name") or "")}
        for step in content.get("steps") or []
        for call in step.get("tool_calls") or []
    ]
    if chips:
        shown["steps"] = chips
    return MessageView(
        id=message.id,
        seq=message.seq,
        role=message.role,
        status=status,
        error_code=code,
        content=shown,
        figure_flags=message.figure_flags,
        refs=message.refs,
        visuals=message.visuals,
        tier=message.tier,
        model=message.model,
        provider=message.provider,
        created_at=message.created_at,
    )


async def _create(
    user: CurrentUser, project_id: uuid.UUID | None, body: ConversationIn
) -> ConversationView:
    async with tenant_session(user.tenant_id) as session:
        if project_id is not None:
            await ensure_project(session, project_id)
        conversation = PmoAgentConversation(
            id=uuid.uuid4(),
            tenant_id=user.tenant_id,
            project_id=project_id,
            created_by=user.user_id,
            title=body.title,
            language=body.language,
        )
        session.add(conversation)
        await session.flush()
        await session.refresh(conversation)
        await record_event(
            session,
            user,
            "pmo_agent.conversation_created",
            "portfolio" if project_id is None else "project",
            str(conversation.id if project_id is None else project_id),
        )
        return await _conversation_view(session, conversation)


async def _list(user: CurrentUser, project_id: uuid.UUID | None) -> list[ConversationView]:
    async with tenant_session(user.tenant_id) as session:
        if project_id is not None:
            await ensure_project(session, project_id)
        scope = (
            PmoAgentConversation.project_id.is_(None)
            if project_id is None
            else PmoAgentConversation.project_id == project_id
        )
        rows = (
            await session.execute(
                select(PmoAgentConversation)
                .where(
                    PmoAgentConversation.tenant_id == user.tenant_id,
                    PmoAgentConversation.created_by == user.user_id,
                    scope,
                )
                .order_by(PmoAgentConversation.updated_at.desc(), PmoAgentConversation.id.desc())
            )
        ).scalars()
        return [await _conversation_view(session, row) for row in rows]


# --- conversations and messages -------------------------------------------------------------


@router.post("/projects/{project_id}/pmo-agent/conversations", status_code=201)
async def create_project_conversation(
    project_id: uuid.UUID, user: Readers, body: ConversationIn | None = None
) -> ConversationView:
    """Start a conversation with the agent about a project."""
    return await _create(user, project_id, body or ConversationIn())


@router.get("/projects/{project_id}/pmo-agent/conversations")
async def list_project_conversations(
    project_id: uuid.UUID, user: Readers
) -> list[ConversationView]:
    """The person's conversations about the project, the most recently used first."""
    return await _list(user, project_id)


@router.post("/pmo-agent/portfolio/conversations", status_code=201)
async def create_portfolio_conversation(
    user: Readers, body: ConversationIn | None = None
) -> ConversationView:
    """Start a conversation with the agent about the whole portfolio."""
    return await _create(user, None, body or ConversationIn())


@router.get("/pmo-agent/portfolio/conversations")
async def list_portfolio_conversations(user: Readers) -> list[ConversationView]:
    """The person's portfolio conversations, the most recently used first."""
    return await _list(user, None)


@router.get("/pmo-agent/conversations/{conversation_id}")
async def get_conversation(conversation_id: uuid.UUID, user: Readers) -> ConversationDetail:
    """The conversation with its messages, oldest first."""
    async with tenant_session(user.tenant_id) as session:
        conversation = await _mine_or_404(session, user, conversation_id)
        messages = (
            await session.execute(
                select(PmoAgentMessage)
                .where(PmoAgentMessage.conversation_id == conversation_id)
                .order_by(PmoAgentMessage.seq)
            )
        ).scalars()
        return ConversationDetail(
            conversation=await _conversation_view(session, conversation),
            messages=[await _message_view(session, m) for m in messages],
        )


@router.post("/pmo-agent/conversations/{conversation_id}/messages", status_code=202)
async def send_message(conversation_id: uuid.UUID, body: MessageIn, user: Readers) -> QueuedView:
    """Add the person's message and queue the agent's turn. 409 ``run_in_progress`` while a turn
    of the conversation runs, or while the project (or portfolio) has three running."""
    async with tenant_session(user.tenant_id) as session:
        conversation = await _mine_or_404(session, user, conversation_id)
        if not body.text:
            raise PmoAgentError("message_empty")
        if len(body.text) > MESSAGE_MAX_LENGTH:
            raise PmoAgentError("message_too_long")
        try:
            queued = await turn.queue_turn(
                session,
                conversation_id,
                text=body.text,
                user_id=user.user_id,
                roles=sorted(user.roles),
            )
        except turn.TurnInProgress:
            raise PmoAgentError("run_in_progress") from None
        await session.refresh(conversation)
        if not conversation.title:
            conversation.title = body.text[:TITLE_FROM_TEXT]
        return QueuedView(message_id=queued.message_id, user_message_id=queued.user_message_id)


# --- the stream -----------------------------------------------------------------------------


async def _poll(
    tenant_id: uuid.UUID, message_id: uuid.UUID, after: int
) -> tuple[list[Ev], bool, bool]:
    """The events after ``after``, whether the turn is over, and whether it died (its job
    ended with the message still streaming). The status is read first: a turn's closing events
    are written with its final status, so a finished turn's events are all in the same read."""
    async with tenant_session(tenant_id) as session:
        message = (
            await session.execute(select(PmoAgentMessage).where(PmoAgentMessage.id == message_id))
        ).scalar_one()
        status, _ = await shown_status(
            session,
            "pmo_agent_turn",
            message.id,
            message.status,
            message.error_code,
            turn.TURN_RUNNING,
        )
        events: list[Ev] = list(
            (
                await session.execute(
                    select(PmoAgentEvent)
                    .where(PmoAgentEvent.message_id == message_id, PmoAgentEvent.seq > after)
                    .order_by(PmoAgentEvent.seq)
                    .limit(EVENTS_PER_POLL)
                )
            ).scalars()
        )
        over = status not in turn.TURN_RUNNING
        return events, over, over and message.status in turn.TURN_RUNNING


async def _events(
    request: Request, tenant_id: uuid.UUID, message_id: uuid.UUID, after: int
) -> AsyncIterator[str]:
    async def poll(last: int) -> tuple[list[Ev], bool, bool]:
        return await _poll(tenant_id, message_id, last)

    # the module's timings are read here, at call time, so tests can shorten them
    async for chunk in event_stream(
        request,
        poll,
        after,
        interrupted_code=turn.INTERRUPTED,
        poll_seconds=poll_seconds,
        heartbeat_seconds=heartbeat_seconds,
        stream_seconds=stream_seconds,
    ):
        yield chunk


@router.get("/pmo-agent/messages/{message_id}/events")
async def stream_events(
    message_id: uuid.UUID,
    request: Request,
    user: Readers,
    after: Annotated[int, Query(ge=0, le=MAX_EVENT_SEQ)] = 0,
    last_event_id: Annotated[str | None, Header()] = None,
) -> StreamingResponse:
    """The turn's events as server-sent events, from after ``after`` (or ``Last-Event-ID``)."""
    async with tenant_session(user.tenant_id) as session:
        found = (
            await session.execute(
                select(PmoAgentMessage.id)
                .join(
                    PmoAgentConversation,
                    (PmoAgentConversation.tenant_id == PmoAgentMessage.tenant_id)
                    & (PmoAgentConversation.id == PmoAgentMessage.conversation_id),
                )
                .where(
                    PmoAgentMessage.id == message_id,
                    PmoAgentMessage.role == "assistant",
                    PmoAgentMessage.tenant_id == user.tenant_id,
                    PmoAgentConversation.created_by == user.user_id,
                )
            )
        ).scalar_one_or_none()
    if found is None:
        raise PmoAgentError("message_not_found")
    if last_event_id is not None and last_event_id.strip().isdigit():
        after = min(int(last_event_id.strip()), MAX_EVENT_SEQ)
    return StreamingResponse(
        _events(request, user.tenant_id, message_id, after),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
