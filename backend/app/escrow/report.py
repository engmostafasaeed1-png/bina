"""The optional AI progress report of a draw: a ``escrow_report`` job (``job.ref_id`` is the draw).

The model gets the draw's facts only (``facts_text``: project, stage, dates, progress and
certificate figures), never a file's content, an amount or buyer data, and writes the report
paragraph once in English and once in Arabic. The result is stored as the draw's report text
with ``report_source = "ai"``. The pack never needs it: without a text of its own it prints the
template (``app.escrow.pack.template_text``).

When the company has no usable AI (no key, switched off, spend cap, provider off or not
cleared), the job ends ``skipped`` and the draw keeps what it had. A draw that has left
``draft`` meanwhile is never changed. Tokens are counted by the AI router like any other job.
"""

import asyncio
import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final

from sqlalchemy import select

from app.ai.types import AskRequest, AskResult
from app.ai.unavailable import AI_NOT_AVAILABLE_CODES, ROUTING_CODES
from app.audit import record_event
from app.auth import CurrentUser
from app.db import tenant_session
from app.escrow import pack
from app.escrow.errors import EscrowError
from app.escrow.models import EscrowDraw
from app.escrow.pack import PackData
from app.escrow.prompts import ESCROW_REPORT_TASK, Lang, escrow_report_instructions
from app.worker import queue
from app.worker.ai_jobs import JobEndedError, JobStepError, run_ai_job
from app.worker.queue import ClaimedJob

if TYPE_CHECKING:
    from app.worker.handlers import WorkerContext

logger = logging.getLogger(__name__)

LANGUAGES: Final[tuple[Lang, ...]] = ("en", "ar")
MODEL_TIMEOUT_SECONDS: Final = 120
WORKER_ACTOR: Final = "system:escrow_report"
NO_AI: Final = AI_NOT_AVAILABLE_CODES | ROUTING_CODES
_NOT_AVAILABLE: Final = "not available"


def _pct(value: object) -> str:
    return _NOT_AVAILABLE if value is None else f"{value}%"


def facts_text(data: PackData) -> str:
    """The facts the model writes from, one per line. No file content, no amounts, no buyer
    data: only names the developer typed into the setup (project, stage, certificate issuer)."""
    lines = [
        f"Project: {data.project_name}",
        f"Escrow licence number: {data.licence_number}",
        f"Stage requested: {data.stage_name}",
        f"Draw status: {data.status}",
        f"Prepared on: {data.created_on.isoformat()}",
    ]
    if data.submitted_on is not None:
        lines.append(f"Submitted on: {data.submitted_on.isoformat()}")
    if data.data_date is not None:
        lines.append(f"Schedule update date: {data.data_date.isoformat()}")
    lines.append(f"Expected progress for the stage (from the schedule): {_pct(data.expected_pct)}")
    for node in data.progress:
        scope = node.wbs_code or "whole project"
        lines.append(f"Expected progress, {scope} ({node.name}): {_pct(node.expected_pct)}")
    if not data.certificates:
        lines.append("Certificates linked to this draw: none")
    for cert in data.certificates:
        scope = cert.wbs_code or "whole project"
        lines.append(
            f"Certificate: {cert.certified_pct}% certified for {scope}, issued by "
            f"{cert.issued_by} on {cert.issued_on.isoformat()}"
        )
    return "\n".join(lines)


def report_request(data: PackData, language: Lang) -> AskRequest:
    return AskRequest(
        question=facts_text(data),
        documents=[],
        instructions=escrow_report_instructions(language),
        task=ESCROW_REPORT_TASK,
    )


async def _load_facts(job: ClaimedJob) -> PackData | None:
    """The facts, or ``None`` when the draw is gone or no longer a draft (nothing to do)."""
    async with tenant_session(job.tenant_id) as session:
        draw = (
            await session.execute(select(EscrowDraw).where(EscrowDraw.id == job.ref_id))
        ).scalar_one_or_none()
        if draw is None or draw.status != "draft":
            return None
        try:
            return await pack.draw_facts(session, job.ref_id)
        except EscrowError:  # the project is no longer the company's own as employer
            return None


async def _ask(ctx: "WorkerContext", job: ClaimedJob, data: PackData, lang: Lang) -> str | None:
    """One report paragraph, or ``None`` after the job was skipped (the company has no usable AI).

    Raises ``JobStepError`` for a transient failure (retried) and ``JobEndedError`` for one no
    retry can fix.
    """
    model = await ctx.backends.for_tenant(job.tenant_id)
    try:
        answer: AskResult = await asyncio.wait_for(
            model.ask(report_request(data, lang)), timeout=MODEL_TIMEOUT_SECONDS
        )
    except TimeoutError as exc:
        raise JobStepError("timeout") from exc
    except Exception as exc:  # a backend bug or network fault; its message may quote text
        raise JobStepError("ai_unavailable") from exc
    if answer.status == "error":
        if answer.error_code in NO_AI:
            await queue.skip(job, answer.error_code or "")
            logger.info("Escrow report for draw %s skipped: %s", job.ref_id, answer.error_code)
            return None
        if answer.retryable:
            raise JobStepError("ai_unavailable")
        raise JobEndedError(answer.error_code or "ai_unavailable")
    if answer.status != "answered":
        raise JobEndedError("refused")
    text = "\n\n".join(p.text.strip() for p in answer.parts if p.text.strip())
    if not text:
        raise JobEndedError("empty_answer")
    return text


async def _store(job: ClaimedJob, texts: dict[Lang, str]) -> None:
    async with tenant_session(job.tenant_id) as session:
        draw = (
            await session.execute(
                select(EscrowDraw).where(EscrowDraw.id == job.ref_id).with_for_update()
            )
        ).scalar_one_or_none()
        if draw is None or draw.status != "draft":
            return  # submitted, or removed, while the model wrote: the draw is left as it is
        draw.report_text_en, draw.report_text_ar = texts["en"], texts["ar"]
        draw.report_source = "ai"
        draw.updated_at = datetime.now(UTC)
        await session.flush()
        worker = CurrentUser(
            user_id=WORKER_ACTOR, tenant_id=job.tenant_id, email="", roles=frozenset()
        )
        await record_event(
            session, worker, "escrow.report_drafted", "escrow_draw", str(draw.id), data={}
        )


async def _report(job: ClaimedJob, ctx: "WorkerContext") -> None:
    data = await _load_facts(job)
    if data is None:
        return
    texts: dict[Lang, str] = {}
    for lang in LANGUAGES:
        text = await _ask(ctx, job, data, lang)
        if text is None:
            return  # skipped: the template stays
        texts[lang] = text
    await _store(job, texts)


async def mark_failed(job: ClaimedJob, code: str) -> None:
    """The draw has no status for the report: a failed job leaves the draw as it was."""


async def skip_report(job: ClaimedJob, reason: str) -> None:
    """``ON_SKIP`` of the report job: nothing to mark (the job itself ends ``skipped``)."""


async def escrow_report(job: ClaimedJob, ctx: "WorkerContext") -> None:
    """Worker handler for ``escrow_report`` jobs (``job.ref_id`` is the draw id)."""
    await run_ai_job(job, lambda: _report(job, ctx), mark_failed)
