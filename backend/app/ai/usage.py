"""Token-use records and the monthly spend of every provider.

Every model call that reached a provider is one ``ai_usage`` row: company, task, job, provider
name, the model that answered, tokens, an estimated cost (priced with that provider's prices)
and the outcome (``answered``, ``refused``, ``error``, ``not_verified``). The router
(``app.ai.router``) records the calls it routes; ``UsageRecordingBackend`` records those of the
``claude`` backend mode, which has no provider rows. Each record is a short transaction of its
own on the runtime engine (the platform tables have no row-level security), so no connection
is held while a model works.

The monthly cap is platform-wide: ``month_spend_usd`` sums the estimates of every company and
every provider in the current calendar month (UTC).
"""

import logging
import uuid
from collections.abc import AsyncGenerator
from dataclasses import replace
from decimal import Decimal
from typing import Final, Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.cut_turn import cut_turn_tokens
from app.ai.jobs import UnknownTask, job_of
from app.ai.pricing import claude_default_prices, estimate_usd
from app.ai.types import (
    AskRequest,
    AskResult,
    ConverseError,
    ConverseEvent,
    ConverseRequest,
    ExtractRequest,
    ExtractResult,
    MatchRequest,
    MatchResult,
    ModelBackend,
    ResearchRequest,
    ResearchResult,
    TextDelta,
    TurnEnd,
)
from app.db import get_engine

logger = logging.getLogger(__name__)

Outcome = Literal["answered", "refused", "error", "not_verified"]

# The provider name of calls made in the ``claude`` backend mode (no provider row).
CLAUDE_PROVIDER: Final = "Claude"
# A task no job covers is labelled as the migration labelled old rows of unknown tasks. Only the
# ``claude`` backend mode can record one: the router refuses an unknown task before any call.
UNKNOWN_TASK_JOB: Final = "questions"
NOT_VERIFIED_CODE: Final = "answer_not_verified"

# The current calendar month in UTC, whatever the database session's time zone.
_MONTH_SPEND = text(
    "select coalesce(sum(usd_estimate), 0) from ai_usage "
    "where created_at >= date_trunc('month', now() at time zone 'utc') at time zone 'utc'"
)

_INSERT = text(
    "insert into ai_usage (tenant_id, task, job, provider, model, input_tokens, output_tokens, "
    "usd_estimate, outcome) values (:t, :task, :job, :provider, :m, :i, :o, :usd, :outcome)"
)


async def month_spend_usd(session: AsyncSession) -> Decimal:
    """The estimated spend of all companies and providers in the current calendar month (UTC)."""
    return Decimal(await session.scalar(_MONTH_SPEND) or 0)


Result = AskResult | ExtractResult | MatchResult | ResearchResult


def outcome_of(result: Result) -> Outcome:
    """How a call ended, for the usage record."""
    if result.status == "refused":
        return "refused"
    if result.status == "error":
        return "not_verified" if result.error_code == NOT_VERIFIED_CODE else "error"
    return "answered"


async def record_usage(
    session: AsyncSession,
    tenant_id: uuid.UUID,
    task: str,
    *,
    provider: str,
    model: str,
    in_tokens: int,
    out_tokens: int,
    outcome: str,
    price_in: Decimal,
    price_out: Decimal,
    searches: int = 0,
) -> None:
    """Append one call to ``ai_usage``, every column set (the column defaults are never used).
    A research call's web searches are added to its estimate (``app.ai.pricing``)."""
    try:
        job: str = job_of(task)
    except UnknownTask:
        job = UNKNOWN_TASK_JOB
    await session.execute(
        _INSERT,
        {
            "t": tenant_id,
            "task": task,
            "job": job,
            "provider": provider,
            "m": model,
            "i": in_tokens,
            "o": out_tokens,
            "usd": estimate_usd(price_in, price_out, in_tokens, out_tokens, searches),
            "outcome": outcome,
        },
    )


async def _record_row(
    tenant_id: uuid.UUID,
    task: str,
    *,
    provider: str,
    model: str,
    in_tokens: int,
    out_tokens: int,
    outcome: str,
    price_in: Decimal,
    price_out: Decimal,
    searches: int = 0,
) -> None:
    """Record one call in its own short transaction. A failure to record is logged, not raised:
    the answer is already paid for, and losing it to a retry would cost twice. The next call's
    cap check reads the same database, so a lasting fault stops calls there."""
    try:
        async with AsyncSession(get_engine()) as session, session.begin():
            await record_usage(
                session,
                tenant_id,
                task,
                provider=provider,
                model=model,
                in_tokens=in_tokens,
                out_tokens=out_tokens,
                outcome=outcome,
                price_in=price_in,
                price_out=price_out,
                searches=searches,
            )
    except Exception as exc:
        logger.warning("Could not record AI usage for %s: %s", task, type(exc).__name__)


async def record_call(
    tenant_id: uuid.UUID,
    task: str,
    result: Result,
    *,
    provider: str,
    price_in: Decimal,
    price_out: Decimal,
) -> None:
    """Record one call (see ``_record_row``)."""
    await _record_row(
        tenant_id,
        task,
        provider=provider,
        model=result.model,
        in_tokens=result.input_tokens,
        out_tokens=result.output_tokens,
        outcome=outcome_of(result),
        price_in=price_in,
        price_out=price_out,
        searches=result.searches if isinstance(result, ResearchResult) else 0,
    )


async def record_turn(
    tenant_id: uuid.UUID,
    task: str,
    end: TurnEnd | ConverseError,
    *,
    model: str,
    provider: str,
    price_in: Decimal,
    price_out: Decimal,
) -> None:
    """Record one converse turn from its last event: ``answered`` for a ``TurnEnd``,
    ``refused`` or ``error`` for a ``ConverseError`` (see ``_record_row``)."""
    if isinstance(end, TurnEnd):
        outcome = "answered"
    else:
        outcome = "refused" if end.code == "refused" else "error"
    await _record_row(
        tenant_id,
        task,
        provider=provider,
        model=model,
        in_tokens=end.input_tokens,
        out_tokens=end.output_tokens,
        outcome=outcome,
        price_in=price_in,
        price_out=price_out,
    )


class UsageRecordingBackend:
    """The ``claude`` backend mode's backend for one company: every call recorded as provider
    ``Claude``, priced with Claude's default prices for the model that answered. No switch and
    no cap apply in this mode. It does not own ``inner``: ``FixedBackends`` closes it."""

    def __init__(self, inner: ModelBackend, tenant_id: uuid.UUID) -> None:
        self.inner = inner
        self.tenant_id = tenant_id

    async def aclose(self) -> None:
        """Nothing of its own to release."""

    async def _record(self, task: str, result: Result) -> None:
        price_in, price_out = claude_default_prices(result.model)
        await record_call(
            self.tenant_id,
            task,
            result,
            provider=CLAUDE_PROVIDER,
            price_in=price_in,
            price_out=price_out,
        )

    async def ask(self, req: AskRequest) -> AskResult:
        result = replace(await self.inner.ask(req), provider=CLAUDE_PROVIDER)
        await self._record(req.task, result)
        return result

    async def extract(self, req: ExtractRequest) -> ExtractResult:
        result = replace(await self.inner.extract(req), provider=CLAUDE_PROVIDER)
        await self._record(req.task, result)
        return result

    async def match(self, req: MatchRequest) -> MatchResult:
        result = replace(await self.inner.match(req), provider=CLAUDE_PROVIDER)
        await self._record(req.task, result)
        return result

    async def research(self, req: ResearchRequest) -> ResearchResult:
        result = replace(await self.inner.research(req), provider=CLAUDE_PROVIDER)
        await self._record(req.task, result)
        return result

    async def converse(self, req: ConverseRequest) -> AsyncGenerator[ConverseEvent, None]:
        """The inner turn's events, passed on; its last event (``TurnEnd`` or ``ConverseError``)
        is marked provider ``Claude`` with the prices it is recorded at, and recorded before it
        is passed on. A turn that ends without one (the backend raised, or the caller stopped
        reading: a timeout) is recorded as an error with the estimated tokens of
        ``app.ai.cut_turn``, as the provider may have billed it."""
        recorded = False
        answered = 0  # characters of answer text received

        async def record(end: TurnEnd | ConverseError) -> None:
            nonlocal recorded
            recorded = True
            price_in, price_out = claude_default_prices(end.model or "unknown")
            await record_turn(
                self.tenant_id,
                req.task,
                end,
                model=end.model or "unknown",  # a failure before any answer
                provider=CLAUDE_PROVIDER,
                price_in=price_in,
                price_out=price_out,
            )

        try:
            async for event in self.inner.converse(req):
                if isinstance(event, TurnEnd | ConverseError):
                    price_in, price_out = claude_default_prices(event.model or "unknown")
                    event = replace(
                        event,
                        provider=CLAUDE_PROVIDER,
                        price_in_usd=price_in,
                        price_out_usd=price_out,
                    )
                    await record(event)
                elif isinstance(event, TextDelta):
                    answered += len(event.text)
                yield event
        finally:
            if not recorded:
                tokens_in, tokens_out = cut_turn_tokens(req, answered)
                await record(
                    ConverseError(
                        "ai_unavailable",
                        input_tokens=tokens_in,
                        output_tokens=tokens_out,
                        provider=CLAUDE_PROVIDER,
                    )
                )
