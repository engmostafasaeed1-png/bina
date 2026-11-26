"""Usage records and the monthly spend cap for Claude calls made with the platform's key.

``UsageRecordingBackend`` wraps the Claude backend of a customer company. Before every call it
checks this month's spend against ``platform_settings.monthly_cap_usd``: once the spend is at or
above the cap, the call is refused with ``spend_cap_reached`` and never starts. After every call
it records the tokens and an estimate, priced by the model that answered. Each check and each
record is a short transaction of its own on the runtime engine (the platform tables have no
row-level security), so no connection is held while the model works. The cap is platform-wide:
it compares the month's spend of every company together.
"""

import logging
import uuid
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.pricing import estimate_usd
from app.ai.types import (
    AskRequest,
    AskResult,
    ExtractRequest,
    ExtractResult,
    MatchRequest,
    MatchResult,
    ModelBackend,
)
from app.ai.unavailable import SPEND_CAP_REACHED, UnavailableBackend
from app.db import get_engine

logger = logging.getLogger(__name__)

# The current calendar month in UTC, whatever the database session's time zone.
_MONTH_SPEND = text(
    "select coalesce(sum(usd_estimate), 0) from ai_usage "
    "where created_at >= date_trunc('month', now() at time zone 'utc') at time zone 'utc'"
)
_CAP = text("select monthly_cap_usd from platform_settings where id = 1")


async def month_spend_usd(session: AsyncSession) -> Decimal:
    """The estimated spend of all companies in the current calendar month (UTC)."""
    return Decimal(await session.scalar(_MONTH_SPEND) or 0)


async def record_usage(
    session: AsyncSession,
    tenant_id: uuid.UUID,
    task: str,
    model: str,
    in_tokens: int,
    out_tokens: int,
) -> None:
    """Append one call's tokens and its estimated cost to ``ai_usage``."""
    await session.execute(
        text(
            "insert into ai_usage (tenant_id, task, model, input_tokens, output_tokens, "
            "usd_estimate) values (:t, :task, :m, :i, :o, :usd)"
        ),
        {
            "t": tenant_id,
            "task": task,
            "m": model,
            "i": in_tokens,
            "o": out_tokens,
            "usd": estimate_usd(model, in_tokens, out_tokens),
        },
    )


async def cap_reached() -> bool:
    """True once this month's spend is at or above the cap (no cap row: reached)."""
    async with AsyncSession(get_engine()) as session, session.begin():
        cap = await session.scalar(_CAP)
        if cap is None:
            return True
        return await month_spend_usd(session) >= Decimal(cap)


class UsageRecordingBackend:
    """A customer company's Claude backend, with the cap checked before every call and usage
    recorded after it. It does not own ``inner``: the client cache closes it."""

    def __init__(self, inner: ModelBackend, tenant_id: uuid.UUID) -> None:
        self.inner = inner
        self.tenant_id = tenant_id
        self._refused = UnavailableBackend(SPEND_CAP_REACHED)

    async def aclose(self) -> None:
        """Nothing of its own to release."""

    async def _record(self, task: str, model: str, in_tokens: int, out_tokens: int) -> None:
        try:
            async with AsyncSession(get_engine()) as session, session.begin():
                await record_usage(session, self.tenant_id, task, model, in_tokens, out_tokens)
        except Exception as exc:
            # The answer is already paid for: losing it to a retry would cost twice. The next
            # call's cap check reads the same database, so a lasting fault stops calls there.
            logger.warning("Could not record AI usage for %s: %s", task, type(exc).__name__)

    async def ask(self, req: AskRequest) -> AskResult:
        if await cap_reached():
            return await self._refused.ask(req)
        result = await self.inner.ask(req)
        await self._record(req.task, result.model, result.input_tokens, result.output_tokens)
        return result

    async def extract(self, req: ExtractRequest) -> ExtractResult:
        if await cap_reached():
            return await self._refused.extract(req)
        result = await self.inner.extract(req)
        await self._record(req.task, result.model, result.input_tokens, result.output_tokens)
        return result

    async def match(self, req: MatchRequest) -> MatchResult:
        if await cap_reached():
            return await self._refused.match(req)
        result = await self.inner.match(req)
        await self._record(req.task, result.model, result.input_tokens, result.output_tokens)
        return result
