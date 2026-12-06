"""The optional "suggest from contract": an ``escalation_suggest`` job (``job.ref_id`` is the
escalation contract). The model reads the clause text the user pasted and proposes a formula.

The proposal is stored as ``suggestion`` (JSON) with ``suggested_at`` and nothing else: the
fixed portion, the items and every other formula column stay as the user saved them. When the
company has no usable AI (no key, switched off, spend cap, provider off or not cleared) the job
ends ``skipped``. An answer with no readable line ends the job ``unreadable_answer`` and leaves
the setup unchanged.
"""

import asyncio
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Any, Final

from sqlalchemy import select

from app.ai.types import AskRequest, AskResult
from app.ai.unavailable import AI_NOT_AVAILABLE_CODES, ROUTING_CODES
from app.db import tenant_session
from app.escalation.calc import Mode
from app.escalation.models import EscalationContract
from app.escalation.prompts import ESCALATION_SUGGEST_SYSTEM, ESCALATION_SUGGEST_TASK
from app.worker import queue
from app.worker.ai_jobs import JobEndedError, JobStepError, run_ai_job
from app.worker.queue import ClaimedJob

if TYPE_CHECKING:
    from app.worker.handlers import WorkerContext

logger = logging.getLogger(__name__)

MODEL_TIMEOUT_SECONDS: Final = 120
NO_AI: Final = AI_NOT_AVAILABLE_CODES | ROUTING_CODES
MAX_CLAUSE_CHARS: Final = 20_000
_MODES: Final = ("excess", "full")


@dataclass(frozen=True)
class SuggestedItem:
    description: str
    weight: Decimal


@dataclass(frozen=True)
class Suggestion:
    fixed_portion: Decimal | None
    items: list[SuggestedItem]
    base_date_rule: str | None
    lag_months: int | None
    threshold_pct: Decimal | None
    threshold_mode: Mode | None
    cap_pct: Decimal | None
    weights_sum: Decimal | None  # fixed portion + the weights; None without a fixed portion


def _decimal(value: str) -> Decimal | None:
    try:
        number = Decimal(value.strip())
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def _int(value: str) -> int | None:
    try:
        return int(value.strip())
    except ValueError:
        return None


def _text(value: str) -> str | None:
    value = value.strip()
    return None if not value or value.lower() == "none" else value


def parse_suggestion(text: str) -> Suggestion | None:
    """The model's lines as a ``Suggestion``, or ``None`` when no line is recognised. Unknown
    lines are ignored; a number that cannot be read leaves that field ``None``."""
    fixed: Decimal | None = None
    items: list[SuggestedItem] = []
    rule: str | None = None
    lag: int | None = None
    threshold: Decimal | None = None
    mode: Mode | None = None
    cap: Decimal | None = None
    seen = False
    for line in text.splitlines():
        key, sep, value = line.partition(":")
        if not sep:
            continue
        key = key.strip().lower()
        if key == "fixed_portion":
            fixed = _decimal(value)
        elif key == "item":
            description, bar, weight_text = value.rpartition("|")
            weight = _decimal(weight_text) if bar else None
            if weight is None or not description.strip():
                seen = True  # a recognised line whose weight is unreadable adds no item
                continue
            items.append(SuggestedItem(description.strip(), weight))
        elif key == "base_date_rule":
            rule = _text(value)
        elif key == "lag_months":
            lag = _int(value)
        elif key == "threshold_pct":
            threshold = _decimal(value)
        elif key == "threshold_mode":
            word = value.strip().lower()
            mode = word if word in _MODES else None  # type: ignore[assignment]
        elif key == "cap_pct":
            cap = _decimal(value)
        else:
            continue
        seen = True
    if not seen:
        return None
    total = None if fixed is None else fixed + sum((i.weight for i in items), Decimal(0))
    return Suggestion(fixed, items, rule, lag, threshold, mode, cap, total)


def _num(value: Decimal | None) -> str | None:
    return None if value is None else str(value)


def suggestion_json(s: Suggestion) -> dict[str, Any]:
    """The stored form: numbers as strings, so no precision is lost."""
    return {
        "fixed_portion": _num(s.fixed_portion),
        "items": [{"description": i.description, "weight": str(i.weight)} for i in s.items],
        "base_date_rule": s.base_date_rule,
        "lag_months": s.lag_months,
        "threshold_pct": _num(s.threshold_pct),
        "threshold_mode": s.threshold_mode,
        "cap_pct": _num(s.cap_pct),
        "weights_sum": _num(s.weights_sum),
    }


async def _load_clause(job: ClaimedJob) -> str | None:
    async with tenant_session(job.tenant_id) as session:
        contract = (
            await session.execute(
                select(EscalationContract).where(EscalationContract.id == job.ref_id)
            )
        ).scalar_one_or_none()
        return None if contract is None else contract.clause_text


async def _ask(ctx: "WorkerContext", job: ClaimedJob, clause: str) -> str | None:
    """The model's answer, or ``None`` after the job was skipped (the company has no usable AI)."""
    model = await ctx.backends.for_tenant(job.tenant_id)
    request = AskRequest(
        question=clause,
        documents=[],
        instructions=ESCALATION_SUGGEST_SYSTEM,
        task=ESCALATION_SUGGEST_TASK,
    )
    try:
        answer: AskResult = await asyncio.wait_for(
            model.ask(request), timeout=MODEL_TIMEOUT_SECONDS
        )
    except TimeoutError as exc:
        raise JobStepError("timeout") from exc
    except Exception as exc:  # a backend bug or network fault; its message may quote text
        raise JobStepError("ai_unavailable") from exc
    if answer.status == "error":
        if answer.error_code in NO_AI:
            await queue.skip(job, answer.error_code or "")
            logger.info("Escalation suggestion for %s skipped: %s", job.ref_id, answer.error_code)
            return None
        if answer.retryable:
            raise JobStepError("ai_unavailable")
        raise JobEndedError(answer.error_code or "ai_unavailable")
    if answer.status != "answered":
        raise JobEndedError("refused")
    text = "\n".join(p.text.strip() for p in answer.parts if p.text.strip())
    if not text:
        raise JobEndedError("empty_answer")
    return text


async def _store(job: ClaimedJob, suggestion: Suggestion) -> None:
    async with tenant_session(job.tenant_id) as session:
        contract = (
            await session.execute(
                select(EscalationContract)
                .where(EscalationContract.id == job.ref_id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if contract is None:
            return  # the setup was removed while the model read the clause
        contract.suggestion = suggestion_json(suggestion)
        contract.suggested_at = datetime.now(UTC)


async def _suggest(job: ClaimedJob, ctx: "WorkerContext") -> None:
    clause = await _load_clause(job)
    if not clause or not clause.strip():
        raise JobEndedError("no_clause")
    answer = await _ask(ctx, job, clause)
    if answer is None:
        return
    suggestion = parse_suggestion(answer)
    if suggestion is None:
        raise JobEndedError("unreadable_answer")
    await _store(job, suggestion)


async def mark_failed(job: ClaimedJob, code: str) -> None:
    """The suggestion has no status column: the job's own status is what the view shows."""


async def skip_suggest(job: ClaimedJob, reason: str) -> None:
    """``ON_SKIP`` of the suggestion job: nothing to mark (the job itself ends ``skipped``)."""


async def escalation_suggest(job: ClaimedJob, ctx: "WorkerContext") -> None:
    """Worker handler for ``escalation_suggest`` jobs (``job.ref_id`` is the contract id)."""
    await run_ai_job(job, lambda: _suggest(job, ctx), mark_failed)
