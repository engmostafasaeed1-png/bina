"""The AI status summary of a project: a ``status_summary`` job (``job.ref_id`` is the summary row).

The model gets the project's figures as JSON (``status_figures``) and nothing else: no document,
no free text of the company's. Its answer is one JSON object (``parse_answer``). A section whose
figures block holds no data is replaced by the fixed "Not available." copy before anything is
checked, so what the model wrote there is neither stored nor checked. Every number in the kept
texts is compared with the figures (``unmatched``), and so is the figure each decision names;
anything that matches nothing marks the summary ``needs_review``.

When the company has no usable AI the row ends ``skipped``; an answer that is not the agreed
JSON ends it ``failed`` with ``bad_answer``. A row that left ``running`` meanwhile is never
written.
"""

import asyncio
import json
import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Final

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.types import AskRequest, AskResult
from app.ai.unavailable import AI_NOT_AVAILABLE_CODES, ROUTING_CODES
from app.audit import record_event
from app.auth import CurrentUser
from app.db import tenant_session
from app.overview.api import project_overview, readable_modules_of
from app.overview.status.answer import NOT_AVAILABLE, SECTION_KEYS, Answer, parse_answer
from app.overview.status.figures import figure_keys, status_figures
from app.overview.status.models import ProjectStatusSummary
from app.overview.status.numbers import unmatched
from app.overview.status.prompts import STATUS_SUMMARY_TASK, status_summary_instructions
from app.worker import queue
from app.worker.ai_jobs import JobEndedError, JobStepError, run_ai_job
from app.worker.queue import ClaimedJob

if TYPE_CHECKING:
    from app.worker.handlers import WorkerContext

logger = logging.getLogger(__name__)

MODEL_TIMEOUT_SECONDS: Final = 120
WORKER_ACTOR: Final = "system:status_summary"
NO_AI: Final = AI_NOT_AVAILABLE_CODES | ROUTING_CODES
# The figures block each section is written from; none of it means the section has no data.
SECTION_BLOCK: Final = {
    "headline": "schedule",
    "schedule_cost": "schedule",
    "contract": "contract",
    "changes": "changes",
}


# This attempt still holds its job; the lock keeps it so until the row is written.
_HELD: Final = text(
    "select 1 from jobs where id = :id and status = 'running' and attempts = :attempts for update"
)


async def _holds(session: AsyncSession, job: ClaimedJob) -> bool:
    """True while this attempt holds its job. An attempt whose lease was lost to another one
    must write nothing: its result, failure or skip is stale."""
    if (await session.execute(_HELD, {"id": job.id, "attempts": job.attempts})).first():
        return True
    logger.warning(
        "Job %s attempt %d no longer holds its job; summary %s left as it is",
        job.id,
        job.attempts,
        job.ref_id,
    )
    return False


def summary_request(figures: dict[str, Any], arabic_style: str = "msa") -> AskRequest:
    return AskRequest(
        question=json.dumps(figures, ensure_ascii=False, separators=(",", ":"), sort_keys=True),
        documents=[],
        instructions=status_summary_instructions(arabic_style),
        task=STATUS_SUMMARY_TASK,
    )


async def _begin(job: ClaimedJob) -> tuple[dict[str, Any], str] | None:
    """Mark the row running and build its figures (with the row's Arabic style), or ``None``
    when there is nothing to do."""
    async with tenant_session(job.tenant_id) as session:
        row = (
            await session.execute(
                select(ProjectStatusSummary)
                .where(ProjectStatusSummary.id == job.ref_id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if row is None or row.status not in ("queued", "running"):
            return None
        row.status = "running"
        await session.flush()
        readable = await readable_modules_of(session, job.tenant_id)
        overview = await project_overview(
            session, job.tenant_id, row.project_id, readable, cost_visible=True
        )
        return status_figures(overview), row.arabic_style


async def _ask(
    ctx: "WorkerContext", job: ClaimedJob, figures: dict[str, Any], arabic_style: str
) -> AskResult | None:
    """The model's answer, or ``None`` after the job was skipped (no usable AI).

    Raises ``JobStepError`` for a transient failure (retried) and ``JobEndedError`` for one no
    retry can fix.
    """
    model = await ctx.backends.for_tenant(job.tenant_id)
    try:
        answer: AskResult = await asyncio.wait_for(
            model.ask(summary_request(figures, arabic_style)), timeout=MODEL_TIMEOUT_SECONDS
        )
    except TimeoutError as exc:
        raise JobStepError("timeout") from exc
    except Exception as exc:  # a backend bug or network fault; its message may quote text
        raise JobStepError("ai_unavailable") from exc
    if answer.status == "error":
        if answer.error_code in NO_AI:
            code = answer.error_code or ""
            await _finish(job, "skipped", code)  # before the skip: the job must still be ours
            await queue.skip(job, code)
            logger.info("Status summary %s skipped: %s", job.ref_id, code)
            return None
        if answer.retryable:
            raise JobStepError("ai_unavailable")
        raise JobEndedError(answer.error_code or "ai_unavailable")
    if answer.status != "answered":
        raise JobEndedError("refused")
    return answer


def checked(answer: Answer, figures: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """The sections to store (``{key: {"en", "ar", "available"}}`` plus ``decisions``) and the
    numbers and figure keys that match nothing in ``figures``."""
    sections: dict[str, Any] = {}
    kept: list[str] = []
    for key in SECTION_KEYS:
        written = answer.sections[key]
        if figures.get(SECTION_BLOCK[key]) is None or written is None:
            sections[key] = {**NOT_AVAILABLE, "available": False}
        else:
            sections[key] = {**written, "available": True}
            kept += [written["en"], written["ar"]]
    known = figure_keys(figures)
    bad_figures = [f"figure:{d.figure}" for d in answer.decisions if d.figure not in known]
    for decision in answer.decisions:
        kept += [decision.en, decision.ar]
    sections["decisions"] = [{"figure": d.figure, "en": d.en, "ar": d.ar} for d in answer.decisions]
    return sections, unmatched(kept, figures) + bad_figures


async def _store(
    job: ClaimedJob, figures: dict[str, Any], answer: Answer, result: AskResult
) -> None:
    sections, bad = checked(answer, figures)
    async with tenant_session(job.tenant_id) as session:
        if not await _holds(session, job):
            return
        row = (
            await session.execute(
                select(ProjectStatusSummary)
                .where(ProjectStatusSummary.id == job.ref_id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if row is None or row.status != "running":
            return  # taken over or removed while the model wrote: left as it is
        row.status = "done"
        row.error_code = None
        row.headline = figures["status"]["headline"]
        row.sections = sections
        row.figures = figures
        row.unmatched = bad
        row.needs_review = bool(bad)
        row.model, row.provider = result.model, result.provider
        row.finished_at = datetime.now(UTC)
        await session.flush()
        worker = CurrentUser(
            user_id=WORKER_ACTOR, tenant_id=job.tenant_id, email="", roles=frozenset()
        )
        await record_event(
            session,
            worker,
            "overview.status_summary_written",
            "project",
            str(row.project_id),
            data={
                "summary_id": str(row.id),
                "headline": row.headline,
                "needs_review": row.needs_review,
            },
        )


async def _finish(job: ClaimedJob, status: str, code: str) -> None:
    """End a ``running`` row as ``failed`` or ``skipped`` with ``code``; any other row stays."""
    async with tenant_session(job.tenant_id) as session:
        if not await _holds(session, job):
            return
        row = (
            await session.execute(
                select(ProjectStatusSummary)
                .where(ProjectStatusSummary.id == job.ref_id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if row is None or row.status not in ("queued", "running"):
            return
        row.status, row.error_code = status, code
        row.finished_at = datetime.now(UTC)


async def mark_failed(job: ClaimedJob, code: str) -> None:
    """The row ends ``failed`` with ``code`` (also ``ON_SKIP``: the licence reason)."""
    await _finish(job, "failed", code)


async def _summarise(job: ClaimedJob, ctx: "WorkerContext") -> None:
    begun = await _begin(job)  # the figures and Arabic style, or None: nothing to do
    if begun is None:
        return
    figures, arabic_style = begun
    result = await _ask(ctx, job, figures, arabic_style)
    if result is None:
        return  # skipped
    text = "\n\n".join(p.text.strip() for p in result.parts if p.text.strip())
    answer = parse_answer(text)
    if answer is None:
        raise JobEndedError("bad_answer")
    await _store(job, figures, answer, result)


async def status_summary(job: ClaimedJob, ctx: "WorkerContext") -> None:
    """Worker handler for ``status_summary`` jobs (``job.ref_id`` is the summary id)."""
    await run_ai_job(job, lambda: _summarise(job, ctx), mark_failed)
