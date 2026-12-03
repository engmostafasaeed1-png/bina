"""The tender agent's API (spec 5.4, 5.6, 5.8.5, 5.8.6, 5.8.8): conversations, messages, the
live stream of a turn, and the confirm or cancel of a proposed action.

Every route is under ``module_guard("tender_analysis")``. Reading and chatting need
``CAN_READ``: a reader's turn gets the read tools only (``can_act``). Confirming or cancelling
an action needs ``CAN_DECIDE``.

- ``POST /tenders/{id}/agent/conversations`` ``{title?, language?}`` starts a conversation
  (201); ``GET`` lists the tender's conversations, the most recently used first.
- ``GET /agent/conversations/{cid}`` gives the conversation with its messages (oldest first)
  and its actions. A turn whose job died shows ``interrupted``. A confirmed action whose run
  finished without its hook gets its outcome first (``agent.reconcile_actions``).
- ``POST /agent/conversations/{cid}/messages`` ``{text}`` adds the person's message and queues
  the turn (``app.tenders.agent.queue_turn``): 202 with the turn's assistant message, whose
  events are the stream. 409 ``run_in_progress`` while a turn of the conversation runs or the
  tender has three running.
- ``GET /agent/messages/{mid}/events?after=`` streams the turn's stored events as server-sent
  events (``id: <seq>``, ``event: <type>``, ``data: <json>``), polling ``agent_events`` about
  every 300 ms in a short tenant session each time. It closes after ``done`` or ``error``, when
  the turn is no longer running (a dead job: a closing ``error`` ``interrupted`` is sent), when
  the browser goes, or after six minutes; the browser reconnects with ``Last-Event-ID``.
- ``POST /agent/actions/{aid}/confirm`` queues the action's normal run (the same checks and
  refusals as its own route; ``run_levelling`` runs the rules at once and its follow-up turn is
  queued straight away). 409 ``tender_decided`` on an awarded or cancelled tender, 409
  ``action_not_pending`` unless the action is ``proposed``. When the run finishes, the worker
  adds its outcome and queues the follow-up turn (``agent.after_tender_run``).
- ``POST /agent/actions/{aid}/cancel`` cancels it: the outcome ``cancelled`` is added to the
  conversation and no turn starts.
- ``POST /agent/messages/{mid}/review`` asks for a second opinion on an answer (editors only: it
  costs a model call; 202). Each message of a conversation lists its ``reviews`` and the latest
  review run (``review``: running, or the error code of its failure). 409 ``run_in_progress``
  while one review of the message runs, 409 ``not_reviewable`` unless it is a finished answer.
  An answer that recommends award or rejection is reviewed automatically (``agent.py``).

Locks are always taken tender, then conversation, then action, as the agent's worker does.
"""

import asyncio
import json
import logging
import time
import uuid
from collections.abc import AsyncIterator, Callable, Coroutine
from datetime import UTC, datetime
from typing import Annotated, Any, Final, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import record_event
from app.auth import CurrentUser
from app.db import tenant_session
from app.licensing.enforce import module_guard
from app.roles import CAN_DECIDE, holds_any
from app.tenders import agent
from app.tenders import agent_review as review
from app.tenders.agent_models import (
    AgentConversation,
    AgentEvent,
    AgentMessage,
    AgentPendingAction,
    AgentReview,
)
from app.tenders.api import (
    MODULE,
    Editors,
    Readers,
    RunView,
    TenderError,
    _refuse_if_decided,
    _run_view,
    _tender_or_404,
    queue_clarifications,
    queue_explain_outliers,
    queue_recommendation,
    queue_risk_check,
    queue_tender_check,
)
from app.tenders.levelling import run_rules
from app.tenders.models import QUESTION_MAX_LENGTH, Bid, Tender, TenderAiRun
from app.worker.ai_jobs import shown_status

logger = logging.getLogger(__name__)

router = APIRouter(tags=["tenders"], dependencies=[Depends(module_guard(MODULE))])

TITLE_MAX_LENGTH: Final = 200
TITLE_FROM_TEXT: Final = 80  # an untitled conversation takes its first message's start
POLL_SECONDS: Final = 0.3
HEARTBEAT_SECONDS: Final = 15.0
STREAM_SECONDS: Final = 360.0  # six minutes: a turn's own cap is five
CLOSING_EVENTS: Final = ("done", "error")
EVENTS_PER_POLL: Final = 500

# Module-level so the tests can shorten them.
poll_seconds = POLL_SECONDS
heartbeat_seconds = HEARTBEAT_SECONDS
stream_seconds = STREAM_SECONDS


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

    # blank is refused by the route with a worded code (``message_empty``), not a raw 422
    text: Annotated[str, Field(max_length=QUESTION_MAX_LENGTH)]

    @field_validator("text")
    @classmethod
    def _stripped(cls, value: str) -> str:
        return value.strip()


class ConversationView(BaseModel):
    id: uuid.UUID
    tender_id: uuid.UUID
    title: str
    language: str
    created_by: str
    created_at: datetime
    updated_at: datetime
    running: bool  # a turn of the conversation has not finished


class ActionView(BaseModel):
    id: uuid.UUID
    message_id: uuid.UUID
    tool: str
    input: dict[str, Any]  # the full input, shown in plain words on the card (5.8.8)
    estimate: dict[str, Any]
    untrusted_context: bool  # proposed after reading bidder or web text
    status: str
    run: RunView | None
    decided_by: str | None
    decided_at: datetime | None
    created_at: datetime


class ReviewView(BaseModel):
    id: uuid.UUID
    provider: str
    model: str
    verdict: str  # agrees, disagrees or unsure
    reasons: str
    same_model: bool  # the reviewer is the provider that wrote the answer: a weaker opinion
    created_at: datetime


class ReviewRunView(BaseModel):
    running: bool
    error_code: str | None  # why the latest review failed


class MessageView(BaseModel):
    id: uuid.UUID
    seq: int
    role: str
    status: str  # streaming, done, incomplete, error (a dead turn: error code interrupted)
    error_code: str | None
    content: dict[str, Any]
    figure_flags: list[Any]
    model: str | None
    provider: str | None
    created_at: datetime
    reviews: list[ReviewView]  # every second opinion, oldest first; a disagreement is never hidden
    review: ReviewRunView  # the latest review run: running, or why it failed


class ConversationDetail(BaseModel):
    conversation: ConversationView
    messages: list[MessageView]
    actions: list[ActionView]


class QueuedView(BaseModel):
    message_id: uuid.UUID  # the turn's assistant message: GET its events
    user_message_id: uuid.UUID | None


# --- helpers --------------------------------------------------------------------------------


async def _conversation_or_404(
    session: AsyncSession, conversation_id: uuid.UUID
) -> AgentConversation:
    # Row-level security hides other tenants' rows, so they look exactly like missing ones.
    found = (
        await session.execute(
            select(AgentConversation).where(AgentConversation.id == conversation_id)
        )
    ).scalar_one_or_none()
    if found is None:
        raise TenderError("conversation_not_found")
    return found


async def _message_status(session: AsyncSession, message: AgentMessage) -> tuple[str, str | None]:
    """The status a person sees: a streaming turn whose job died is over (``interrupted``)."""
    status, code = await shown_status(
        session, "agent_turn", message.id, message.status, message.error_code, agent.TURN_RUNNING
    )
    if status in agent.TURN_RUNNING or status == message.status:
        return status, code
    content = message.content or {}
    return ("incomplete" if content.get("text") or content.get("steps") else "error"), code


async def _reviews(
    session: AsyncSession, message_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[ReviewView]]:
    rows = (
        await session.execute(
            select(AgentReview)
            .where(AgentReview.message_id.in_(message_ids))
            .order_by(AgentReview.created_at, AgentReview.id)
        )
    ).scalars()
    found: dict[uuid.UUID, list[ReviewView]] = {}
    for row in rows:
        found.setdefault(row.message_id, []).append(
            ReviewView(
                id=row.id,
                provider=row.provider,
                model=row.model,
                verdict=row.verdict,
                reasons=row.reasons,
                same_model=row.same_model,
                created_at=row.created_at,
            )
        )
    return found


def _review_run(message: AgentMessage, latest_job: str | None) -> ReviewRunView:
    if message.role != "assistant":
        return ReviewRunView(running=False, error_code=None)
    state = review.review_state_of(message, latest_job)
    return ReviewRunView(running=state.running, error_code=state.error_code)


async def _conversation_view(
    session: AsyncSession, conversation: AgentConversation
) -> ConversationView:
    return ConversationView(
        id=conversation.id,
        tender_id=conversation.tender_id,
        title=conversation.title,
        language=conversation.language,
        created_by=conversation.created_by,
        created_at=conversation.created_at,
        updated_at=conversation.updated_at,
        running=await agent.conversation_running(session, conversation.id),
    )


async def _action_view(
    session: AsyncSession,
    action: AgentPendingAction,
    runs: dict[uuid.UUID, TenderAiRun] | None = None,
) -> ActionView:
    """The action with its run; ``runs`` (by id) when the caller loaded them all at once."""
    if action.run_id is None:
        run = None
    elif runs is not None:
        run = runs.get(action.run_id)
    else:
        run = await session.get(TenderAiRun, action.run_id)
    return ActionView(
        id=action.id,
        message_id=action.message_id,
        tool=action.tool,
        input=action.input,
        estimate=action.estimate,
        untrusted_context=action.untrusted_context,
        status=action.status,
        run=None if run is None else await _run_view(session, run),
        decided_by=action.decided_by,
        decided_at=action.decided_at,
        created_at=action.created_at,
    )


async def _locked_action(
    session: AsyncSession, action_id: uuid.UUID
) -> tuple[Tender, AgentPendingAction]:
    """The action and its tender, locked tender, then conversation, then action."""
    found = (
        await session.execute(
            select(AgentPendingAction.id, AgentMessage.conversation_id)
            .join(
                AgentMessage,
                (AgentMessage.tenant_id == AgentPendingAction.tenant_id)
                & (AgentMessage.id == AgentPendingAction.message_id),
            )
            .where(AgentPendingAction.id == action_id)
        )
    ).one_or_none()
    if found is None:
        raise TenderError("action_not_found")
    conversation = await agent._lock(session, found.conversation_id)
    tender = await _tender_or_404(session, conversation.tender_id, lock=True)
    action = (
        await session.execute(
            select(AgentPendingAction)
            .where(AgentPendingAction.id == action_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    return tender, action


async def _action_bid(session: AsyncSession, tender: Tender, action: AgentPendingAction) -> Bid:
    raw = (action.input or {}).get("bid_id")
    try:
        bid_id = None if raw is None else uuid.UUID(str(raw))
    except ValueError:
        bid_id = None
    bid = None
    if bid_id is not None:
        bid = (
            await session.execute(select(Bid).where(Bid.id == bid_id, Bid.tender_id == tender.id))
        ).scalar_one_or_none()
    if bid is None:
        raise HTTPException(status_code=404, detail="Bid not found.")
    return bid


async def _check(
    session: AsyncSession, user: CurrentUser, tender: Tender, action: AgentPendingAction
) -> RunView:
    return await queue_tender_check(session, user, tender)


async def _risk_check(
    session: AsyncSession, user: CurrentUser, tender: Tender, action: AgentPendingAction
) -> RunView:
    return await queue_risk_check(session, user, tender, await _action_bid(session, tender, action))


async def _outliers(
    session: AsyncSession, user: CurrentUser, tender: Tender, action: AgentPendingAction
) -> RunView:
    return await queue_explain_outliers(session, user, tender)


async def _clarifications(
    session: AsyncSession, user: CurrentUser, tender: Tender, action: AgentPendingAction
) -> RunView:
    return await queue_clarifications(
        session, user, tender, await _action_bid(session, tender, action)
    )


async def _recommendation(
    session: AsyncSession, user: CurrentUser, tender: Tender, action: AgentPendingAction
) -> RunView:
    return await queue_recommendation(session, user, tender)


Queuer = Callable[
    [AsyncSession, CurrentUser, Tender, AgentPendingAction], Coroutine[Any, Any, RunView]
]
# Each AI action tool's run, queued through its own route's checks (``agent_tools.ACTIONS``
# lists the same tools, plus ``run_levelling``, which runs the rules at once).
QUEUERS: Final[dict[str, Queuer]] = {
    "run_check": _check,
    "run_risk_check": _risk_check,
    "explain_outliers": _outliers,
    "draft_clarifications": _clarifications,
    "draft_recommendation": _recommendation,
}
LEVELLING: Final = "run_levelling"


# --- conversations and messages -------------------------------------------------------------


@router.post("/tenders/{tender_id}/agent/conversations", status_code=201)
async def create_conversation(
    tender_id: uuid.UUID, body: ConversationIn, user: Readers
) -> ConversationView:
    """Start a conversation with the agent about the tender (every reader)."""
    async with tenant_session(user.tenant_id) as session:
        await _tender_or_404(session, tender_id)
        conversation = AgentConversation(
            id=uuid.uuid4(),
            tenant_id=user.tenant_id,
            tender_id=tender_id,
            title=body.title,
            language=body.language,
            created_by=user.user_id,
        )
        session.add(conversation)
        await session.flush()
        await session.refresh(conversation)
        return await _conversation_view(session, conversation)


@router.get("/tenders/{tender_id}/agent/conversations")
async def list_conversations(tender_id: uuid.UUID, user: Readers) -> list[ConversationView]:
    """The tender's conversations, the most recently used first."""
    async with tenant_session(user.tenant_id) as session:
        await _tender_or_404(session, tender_id)
        rows = (
            await session.execute(
                select(AgentConversation)
                .where(AgentConversation.tender_id == tender_id)
                .order_by(AgentConversation.updated_at.desc(), AgentConversation.id.desc())
            )
        ).scalars()
        return [await _conversation_view(session, row) for row in rows]


@router.get("/agent/conversations/{conversation_id}")
async def get_conversation(conversation_id: uuid.UUID, user: Readers) -> ConversationDetail:
    """The conversation with its messages, oldest first, and its proposed actions."""
    async with tenant_session(user.tenant_id) as session:
        conversation = await _conversation_or_404(session, conversation_id)
        # A confirmed action whose run ended without its hook gets its outcome now.
        await agent.reconcile_actions(session, conversation_id)
        messages = list(
            (
                await session.execute(
                    select(AgentMessage)
                    .where(AgentMessage.conversation_id == conversation_id)
                    .order_by(AgentMessage.seq)
                )
            ).scalars()
        )
        actions = list(
            (
                await session.execute(
                    select(AgentPendingAction)
                    .where(AgentPendingAction.message_id.in_([m.id for m in messages]))
                    .order_by(AgentPendingAction.created_at, AgentPendingAction.id)
                )
            ).scalars()
        )
        # one query each for the actions' runs, the reviews and the review jobs (not per row)
        run_ids = [a.run_id for a in actions if a.run_id is not None]
        runs = {
            r.id: r
            for r in (
                await session.execute(select(TenderAiRun).where(TenderAiRun.id.in_(run_ids)))
            ).scalars()
        }
        reviews = await _reviews(session, [m.id for m in messages])
        review_jobs = await review.latest_review_jobs(
            session, [m.id for m in messages if m.role == "assistant"]
        )
        views: list[MessageView] = []
        for message in messages:
            status, code = await _message_status(session, message)
            views.append(
                MessageView(
                    id=message.id,
                    seq=message.seq,
                    role=message.role,
                    status=status,
                    error_code=code,
                    content={k: v for k, v in message.content.items() if k != review.ERROR_KEY},
                    figure_flags=message.figure_flags,
                    model=message.model,
                    provider=message.provider,
                    created_at=message.created_at,
                    reviews=reviews.get(message.id, []),
                    review=_review_run(message, review_jobs.get(message.id)),
                )
            )
        return ConversationDetail(
            conversation=await _conversation_view(session, conversation),
            messages=views,
            actions=[await _action_view(session, a, runs) for a in actions],
        )


@router.post("/agent/conversations/{conversation_id}/messages", status_code=202)
async def send_message(conversation_id: uuid.UUID, body: MessageIn, user: Readers) -> QueuedView:
    """Add the person's message and queue the agent's turn (every reader: a reader's turn has
    the read tools only). 409 ``run_in_progress`` while a turn of the conversation runs, or
    while the tender has three running; 422 ``message_empty`` for a blank message."""
    async with tenant_session(user.tenant_id) as session:
        await _conversation_or_404(session, conversation_id)
        if not body.text:
            raise TenderError("message_empty")
        try:
            queued = await agent.queue_turn(
                session,
                conversation_id,
                text=body.text,
                user_id=user.user_id,
                can_act=holds_any(user.roles, CAN_DECIDE),
            )
        except agent.TurnInProgress:
            raise TenderError("run_in_progress") from None
        conversation = await _conversation_or_404(session, conversation_id)
        if not conversation.title:
            conversation.title = body.text[:TITLE_FROM_TEXT]
        return QueuedView(message_id=queued.message_id, user_message_id=queued.user_message_id)


# --- the stream -----------------------------------------------------------------------------


def _frame(seq: int | None, kind: str, data: dict[str, Any]) -> str:
    head = "" if seq is None else f"id: {seq}\n"
    return f"{head}event: {kind}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"


async def _poll(
    tenant_id: uuid.UUID, message_id: uuid.UUID, after: int
) -> tuple[list[AgentEvent], bool, bool]:
    """The events after ``after``, whether the turn is over, and whether it died (its job
    ended with the message still streaming). The status is read first: a turn's closing events
    are written with its final status, so a finished turn's events are all in the same read."""
    async with tenant_session(tenant_id) as session:
        message = (
            await session.execute(select(AgentMessage).where(AgentMessage.id == message_id))
        ).scalar_one()
        status, _ = await shown_status(
            session,
            "agent_turn",
            message.id,
            message.status,
            message.error_code,
            agent.TURN_RUNNING,
        )
        events = list(
            (
                await session.execute(
                    select(AgentEvent)
                    .where(AgentEvent.message_id == message_id, AgentEvent.seq > after)
                    .order_by(AgentEvent.seq)
                    .limit(EVENTS_PER_POLL)
                )
            ).scalars()
        )
        over = status not in agent.TURN_RUNNING
        return events, over, over and message.status in agent.TURN_RUNNING


async def _events(
    request: Request, tenant_id: uuid.UUID, message_id: uuid.UUID, after: int
) -> AsyncIterator[str]:
    started = beat = time.monotonic()
    while True:
        if await request.is_disconnected():
            return
        events, over, died = await _poll(tenant_id, message_id, after)
        for event in events:
            yield _frame(event.seq, event.type, event.data)
            after = event.seq
            if event.type in CLOSING_EVENTS:
                return
        if over and len(events) < EVENTS_PER_POLL:
            if died:  # the reaper ended the job: nothing else will close the stream
                yield _frame(None, "error", {"code": agent.INTERRUPTED, "incomplete": after > 0})
            return
        now = time.monotonic()
        if now - started >= stream_seconds:
            return
        if now - beat >= heartbeat_seconds:
            beat = now
            yield ": keep-alive\n\n"
        await asyncio.sleep(poll_seconds)


@router.get("/agent/messages/{message_id}/events")
async def stream_events(
    message_id: uuid.UUID,
    request: Request,
    user: Readers,
    after: Annotated[int, Query(ge=0)] = 0,
    last_event_id: Annotated[str | None, Header()] = None,
) -> StreamingResponse:
    """The turn's events as server-sent events, from after ``after`` (or ``Last-Event-ID``)."""
    async with tenant_session(user.tenant_id) as session:
        found = (
            await session.execute(
                select(AgentMessage.id).where(
                    AgentMessage.id == message_id, AgentMessage.role == "assistant"
                )
            )
        ).scalar_one_or_none()
    if found is None:
        raise TenderError("message_not_found")
    if last_event_id is not None and last_event_id.strip().isdigit():
        after = int(last_event_id.strip())
    return StreamingResponse(
        _events(request, user.tenant_id, message_id, after),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# --- actions --------------------------------------------------------------------------------


@router.post("/agent/actions/{action_id}/confirm")
async def confirm_action(action_id: uuid.UUID, user: Editors) -> ActionView:
    """Run the action the agent proposed (an editor's click, never the agent's). One
    transaction: a refusal or a failure leaves the action ``proposed``, to confirm again."""
    async with tenant_session(user.tenant_id) as session:
        tender, action = await _locked_action(session, action_id)
        _refuse_if_decided(tender)
        if action.status != "proposed":
            raise TenderError("action_not_pending")
        levelling: dict[str, Any] | None = None
        if action.tool == LEVELLING:
            view = await run_rules(session, tender.id)
            await record_event(
                session,
                user,
                "tender.levelling_run",
                "tender",
                str(tender.id),
                data={"bids": len(view.bids), "open_findings": view.open_findings},
            )
            levelling = {
                "action": action.tool,
                "status": "done",
                "bids": len(view.bids),
                "open_findings": view.open_findings,
                "note": "Use get_levelling and list_findings to see the result.",
            }
        else:
            queuer = QUEUERS.get(action.tool)
            if queuer is None:
                raise TenderError("action_not_runnable")
            action.run_id = (await queuer(session, user, tender, action)).id
        action.status = "confirmed"
        action.decided_by = user.user_id
        action.decided_at = datetime.now(UTC)
        await record_event(
            session,
            user,
            "tender.agent_action_confirmed",
            "tender",
            str(tender.id),
            data={
                "action_id": str(action.id),
                "tool": action.tool,
                "run_id": None if action.run_id is None else str(action.run_id),
                "untrusted_context": action.untrusted_context,
            },
        )
        if levelling is not None:
            # The rules ran at once: their outcome and the follow-up turn commit with them.
            await session.flush()
            await agent._apply_outcome(session, action.id, levelling, follow_up=True)
        return await _action_view(session, action)


@router.post("/agent/actions/{action_id}/cancel")
async def cancel_action(action_id: uuid.UUID, user: Editors) -> ActionView:
    """Cancel the proposed action: the agent is told, and no turn starts."""
    async with tenant_session(user.tenant_id) as session:
        tender, action = await _locked_action(session, action_id)
        if action.status != "proposed":
            raise TenderError("action_not_pending")
        action.status = "cancelled"
        action.decided_by = user.user_id
        action.decided_at = datetime.now(UTC)
        await agent.append_action_result(session, action, {"status": "cancelled"})
        await record_event(
            session,
            user,
            "tender.agent_action_cancelled",
            "tender",
            str(tender.id),
            data={"action_id": str(action.id), "tool": action.tool},
        )
        return await _action_view(session, action)


# --- the second opinion ---------------------------------------------------------------------


class ReviewQueued(BaseModel):
    message_id: uuid.UUID  # the reviewed answer: its ``review`` says running, then reviews


@router.post("/agent/messages/{message_id}/review", status_code=202)
async def request_review(message_id: uuid.UUID, user: Editors) -> ReviewQueued:
    """Ask for a second opinion on an assistant answer (editors only: it costs a model call).
    The review is a worker job; poll the conversation, whose message shows ``review.running``
    and then its ``reviews``. 404 ``message_not_found``, 409 ``not_reviewable`` unless the
    message is a finished assistant answer, 409 ``run_in_progress`` while one review of it runs.
    """
    async with tenant_session(user.tenant_id) as session:
        found = (
            await session.execute(select(AgentMessage.id).where(AgentMessage.id == message_id))
        ).first()
        if found is None:
            raise TenderError("message_not_found")
        try:
            await review.queue_review(session, message_id)
        except review.ReviewInProgress:
            raise TenderError("run_in_progress") from None
        except review.NotReviewable:
            raise TenderError("not_reviewable") from None
        await record_event(
            session,
            user,
            "tender.agent_review_requested",
            "agent_message",
            str(message_id),
        )
    return ReviewQueued(message_id=message_id)
