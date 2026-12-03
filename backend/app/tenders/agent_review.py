"""The second opinion on an agent answer: the worker job ``agent_review`` (spec 2, 6).

A review is queued for an assistant message (``ref_id`` of the job is that message) by a person
(``queue_review``, ``POST /agent/messages/{mid}/review``) or automatically at the end of a turn
whose answer recommends awarding or rejecting (``recommends`` of ``award`` or ``reject``).

The reviewer gets the question, the answer and the tool results of the turn as data (the data
guard, every block delimiter removed from what it quotes) and answers with two lines:
``VERDICT: agrees|disagrees|unsure`` and ``REASONS: ...``. The call is one ``converse`` turn with
no tools, on task ``agent_review``.

Which provider reviews: the route of job ``agent_review`` is read (``read_route``). A usable
provider (enabled, past its gate) that is not the one that wrote the answer is preferred, and the
call is pinned to it (``ConverseRequest.pin_provider``, so it never falls back to the writer).
When the route has no other usable provider, the same provider reviews with a fresh context
(this message and nothing else) and the review is stored ``same_model``: a weaker opinion that
the UI labels. ``same_model`` is decided from the provider that actually answered.

One review runs at a time per message (``ReviewInProgress``; the API answers 409
``run_in_progress``). A failure is worded: the job ends with an error code (never model text),
kept in ``content["review_error"]`` of the reviewed message until the next review is queued; a
review job that died shows ``interrupted``. A reply that cannot be read as a verdict is stored
as ``unsure`` with the reviewer's own words (cut to ``REASONS_MAX_CHARS``) as the reasons; an
empty reply fails with ``empty_answer``. A disagreement is never hidden: every review of a
message is returned with it.
"""

import asyncio
import logging
import re
import uuid
from contextlib import aclosing
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.ai.router import read_route
from app.ai.types import (
    ConverseError,
    ConverseMessage,
    ConverseRequest,
    ModelBackend,
    TextDelta,
    TurnEnd,
)
from app.db import tenant_session
from app.tenders import ai_jobs
from app.tenders.agent_models import AgentConversation, AgentMessage, AgentReview
from app.tenders.ai_jobs import _HELD, LeaseLost, _unless_reclaimed, _while_held
from app.tenders.prompts import (
    AGENT_REVIEW_TASK,
    REVIEW_VERDICTS,
    Language,
    agent_review_instructions,
    agent_review_message,
)
from app.worker.ai_jobs import (
    INTERNAL_ERROR,
    INTERRUPTED,
    JobEndedError,
    run_ai_job,
)
from app.worker.queue import ClaimedJob, enqueue

if TYPE_CHECKING:  # app.worker.handlers imports this module to register the handler
    from app.worker.handlers import WorkerContext

logger = logging.getLogger(__name__)

REVIEW_RUNNING: Final = ("queued", "running")  # ``jobs.status`` while a review has not ended
REVIEWED_STATUS: Final = "done"  # only a finished answer can be reviewed
REVIEW_RECOMMENDS: Final = ("award", "reject")  # answers that are reviewed automatically
REASONS_MAX_CHARS: Final = 2_000
REVIEW_MAX_TOKENS: Final = 1_500
EMPTY_ANSWER: Final = "empty_answer"
ERROR_KEY: Final = "review_error"

# The word must stand alone: an echoed template line ("VERDICT: agrees|disagrees|unsure") is
# not a verdict, so a reply that repeats the instructions is never read as a yes.
_VERDICT = re.compile(
    r"^[ \t>*#_-]*VERDICT[ \t*_]*:[ \t*_]*([A-Za-z]+)(?![A-Za-z]|[ \t]*[|/])",
    re.IGNORECASE | re.MULTILINE,
)
_REASONS = re.compile(r"^[ \t>*#_-]*REASONS?[ \t*_]*:[ \t*_]*", re.IGNORECASE | re.MULTILINE)


class ReviewInProgress(Exception):
    """A review of this message is queued or running."""

    code = "run_in_progress"


class NotReviewable(Exception):
    """The message is not a finished assistant answer."""

    code = "not_reviewable"


@dataclass
class ReviewState:
    running: bool
    error_code: str | None  # why the latest review failed; None when it did not


@dataclass
class Verdict:
    verdict: str
    reasons: str


def parse_review(reply: str) -> Verdict:
    """``VERDICT:`` and ``REASONS:`` of the reviewer's reply. Anything else is ``unsure`` with
    the reply itself as the reasons (cut to size), so a muddled reply is never read as a yes."""
    found = _VERDICT.search(reply)
    word = found.group(1).lower() if found else ""
    reasons_at = _REASONS.search(reply, found.end() if found else 0)
    if word in REVIEW_VERDICTS and reasons_at is not None:
        return Verdict(word, reply[reasons_at.end() :].strip()[:REASONS_MAX_CHARS])
    if word in REVIEW_VERDICTS:  # a verdict with no REASONS line: the rest is the reasons
        return Verdict(word, reply[found.end() :].strip()[:REASONS_MAX_CHARS] if found else "")
    return Verdict("unsure", reply.strip()[:REASONS_MAX_CHARS])


# --- queueing -------------------------------------------------------------------------------


async def review_running(session: AsyncSession, message_id: uuid.UUID) -> bool:
    """True while the latest review job of the message is queued or running."""
    status = (
        await session.execute(
            text(
                "select status from jobs where kind = 'agent_review' and ref_id = :r "
                "order by created_at desc limit 1"
            ),
            {"r": message_id},
        )
    ).scalar_one_or_none()
    return status in REVIEW_RUNNING


async def review_state(session: AsyncSession, message: AgentMessage) -> ReviewState:
    """What the UI shows of the latest review run: running, or why it failed."""
    latest = await latest_review_jobs(session, [message.id])
    return review_state_of(message, latest.get(message.id))


async def latest_review_jobs(
    session: AsyncSession, message_ids: list[uuid.UUID]
) -> dict[uuid.UUID, str]:
    """The status of the latest review job of each message that has one, in one query."""
    if not message_ids:
        return {}
    rows = await session.execute(
        text(
            "select distinct on (ref_id) ref_id, status from jobs "
            "where kind = 'agent_review' and ref_id = any(:ids) "
            "order by ref_id, created_at desc"
        ),
        {"ids": message_ids},
    )
    return {r.ref_id: r.status for r in rows}


def review_state_of(message: AgentMessage, latest_job: str | None) -> ReviewState:
    """``review_state`` from the status of the message's latest review job (None: no job)."""
    if latest_job in REVIEW_RUNNING:
        return ReviewState(True, None)
    stored = (message.content or {}).get(ERROR_KEY)
    if isinstance(stored, dict) and stored.get("code"):
        return ReviewState(False, str(stored["code"]))
    if latest_job in ("failed", "skipped"):  # a job that ended without its outcome
        return ReviewState(False, INTERRUPTED)
    return ReviewState(False, None)


def _clear_error(message: AgentMessage) -> None:
    if ERROR_KEY in (message.content or {}):
        message.content = {k: v for k, v in message.content.items() if k != ERROR_KEY}
        flag_modified(message, "content")


async def queue_review(session: AsyncSession, message_id: uuid.UUID) -> uuid.UUID:
    """Queue a review of a finished assistant answer; returns the job id. The message row is
    locked, so two requests cannot both queue. ``ReviewInProgress`` while one runs;
    ``NotReviewable`` unless the message is a ``done`` assistant answer with text."""
    message = (
        await session.execute(
            select(AgentMessage)
            .where(AgentMessage.id == message_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    if (
        message.role != "assistant"
        or message.status != REVIEWED_STATUS
        or not (message.content or {}).get("text")
    ):
        raise NotReviewable
    if await review_running(session, message.id):
        raise ReviewInProgress
    _clear_error(message)
    return await enqueue(session, message.tenant_id, "agent_review", message.id)


def wants_review(content: dict[str, Any]) -> bool:
    """True when a finished turn's answer recommends awarding or rejecting."""
    return content.get("recommends") in REVIEW_RECOMMENDS


# --- the job --------------------------------------------------------------------------------


@dataclass
class _Subject:
    message_id: uuid.UUID
    language: Language
    question: str
    answer: str
    results: list[tuple[str, str]]
    provider: str | None  # who wrote the answer
    model: str | None


async def _load(job: ClaimedJob) -> _Subject | None:
    async with tenant_session(job.tenant_id) as session:
        message = (
            await session.execute(select(AgentMessage).where(AgentMessage.id == job.ref_id))
        ).scalar_one_or_none()
        if message is None or message.role != "assistant" or message.status != REVIEWED_STATUS:
            logger.warning(
                "Agent message %s of review job %s is gone or not done", job.ref_id, job.id
            )
            return None
        conversation = (
            await session.execute(
                select(AgentConversation).where(AgentConversation.id == message.conversation_id)
            )
        ).scalar_one()
        asked = (
            await session.execute(
                select(AgentMessage)
                .where(
                    AgentMessage.conversation_id == message.conversation_id,
                    AgentMessage.role == "user",
                    AgentMessage.seq < message.seq,
                )
                .order_by(AgentMessage.seq.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        content = dict(message.content or {})
        answer = str(content.get("text") or "")
        recommends = content.get("recommends")
        if recommends in REVIEW_RECOMMENDS:
            answer = f"{answer}\n\n(The assistant's recommendation tag: {recommends}.)"
        results: list[tuple[str, str]] = []
        for step in content.get("steps") or []:
            for result in step.get("tool_results") or []:
                if not result.get("is_error"):
                    results.append((str(result.get("name") or "tool"), str(result.get("content"))))
        return _Subject(
            message_id=message.id,
            language="ar" if conversation.language == "ar" else "en",
            question=str((asked.content or {}).get("text") or "") if asked else "",
            answer=answer,
            results=results,
            provider=message.provider,
            model=message.model,
        )


async def choose_reviewer(tenant_id: uuid.UUID, writer: str | None) -> str | None:
    """The provider to pin the review to: the first usable provider of the route of job
    ``agent_review`` that is not ``writer``, else the writer's own when it is usable, else None
    (the router then answers with its own failure code)."""
    async with tenant_session(tenant_id) as session:
        route = await read_route(session, tenant_id, "agent_review")
    if isinstance(route, str):
        return None
    usable = [p for p in route.providers if p.enabled and route.gate_ok(p)]
    other = [p for p in usable if p.name != writer]
    chosen = other or usable
    return chosen[0].name if chosen else None


@dataclass
class _Reply:
    text: str
    end: TurnEnd | ConverseError


async def _converse(backend: ModelBackend, request: ConverseRequest) -> _Reply:
    pieces: list[str] = []

    async def call() -> _Reply:
        async with aclosing(backend.converse(request)) as stream:
            async for event in stream:
                if isinstance(event, TextDelta):
                    pieces.append(event.text)
                elif isinstance(event, TurnEnd | ConverseError):
                    return _Reply("".join(pieces), event)
        return _Reply("".join(pieces), ConverseError("ai_unavailable"))

    try:
        return await asyncio.wait_for(call(), timeout=ai_jobs.MODEL_TIMEOUT_SECONDS)
    except TimeoutError:
        return _Reply("".join(pieces), ConverseError("timeout"))
    except Exception as exc:  # a backend bug; its message may quote the answer
        logger.warning("Agent review model call failed: %s", type(exc).__name__)
        return _Reply("".join(pieces), ConverseError("ai_unavailable"))


async def _review(job: ClaimedJob, ctx: "WorkerContext") -> None:
    subject = await _load(job)
    if subject is None:
        return
    backend: ModelBackend = await ctx.backends.for_tenant(job.tenant_id)
    request = ConverseRequest(
        task=AGENT_REVIEW_TASK,
        system=agent_review_instructions(subject.language),
        messages=[
            ConverseMessage(
                "user", agent_review_message(subject.question, subject.answer, subject.results)
            )
        ],
        tools=[],
        max_tokens=REVIEW_MAX_TOKENS,
        pin_provider=await choose_reviewer(job.tenant_id, subject.provider),
    )
    reply = await _while_held(job, _converse(backend, request))
    if isinstance(reply.end, ConverseError):
        raise JobEndedError(reply.end.code)
    if not reply.text.strip():
        raise JobEndedError(EMPTY_ANSWER)
    verdict = parse_review(reply.text)
    provider = reply.end.provider
    same = provider == subject.provider
    async with tenant_session(job.tenant_id) as session:
        held = (await session.execute(_HELD, {"id": job.id, "attempts": job.attempts})).first()
        if held is None:
            raise LeaseLost
        message = (
            await session.execute(
                select(AgentMessage).where(AgentMessage.id == subject.message_id).with_for_update()
            )
        ).scalar_one_or_none()
        if message is None:
            return
        session.add(
            AgentReview(
                tenant_id=job.tenant_id,
                message_id=message.id,
                provider=provider or reply.end.model,
                model=reply.end.model,
                verdict=verdict.verdict,
                reasons=verdict.reasons,
                same_model=same,
            )
        )
        _clear_error(message)
    logger.info(
        "Agent message %s reviewed: %s (%s)",
        subject.message_id,
        verdict.verdict,
        "same provider" if same else "other provider",
    )


async def agent_review(job: ClaimedJob, ctx: "WorkerContext") -> None:
    """Worker handler for ``agent_review`` jobs (``job.ref_id`` is the message under review).
    A model failure ends the job at once (no retry: a retry would pay twice)."""
    await run_ai_job(job, lambda: _unless_reclaimed(job, _review(job, ctx)), mark_review_failed)


async def mark_review_failed(job: ClaimedJob, code: str) -> None:
    """Keep ``code`` on the reviewed message (``content.review_error``) for the UI. The answer
    itself is never touched."""
    async with tenant_session(job.tenant_id) as session:
        message = (
            await session.execute(
                select(AgentMessage).where(AgentMessage.id == job.ref_id).with_for_update()
            )
        ).scalar_one_or_none()
        if message is None:
            return
        message.content = {**(message.content or {}), ERROR_KEY: {"code": code or INTERNAL_ERROR}}
        flag_modified(message, "content")
