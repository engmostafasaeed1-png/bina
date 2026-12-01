"""The shared retry and failure policy for AI jobs (register extraction, letter reading, ...).

An AI job's subject row (a register, a letter, later a draft) has a status column. While the
job runs, the row has a "running" status, such as ``reading``. Every AI job uses three rules:

- A failing step raises, and the worker retries it with backoff. Only on the job's final
  attempt is the row marked ``failed``, with a short error code: the ``JobStepError`` message,
  or ``internal_error`` for anything else. Marking the row is best effort, and the original
  error is always raised again.
- A row left "running" whose latest job ended ``failed`` or ``skipped`` (a licence reason, see
  ``app.licensing.jobs``), or that has no job at all, means the
  worker died. Users see it as ``failed`` with code ``interrupted``.
- Error codes are short machine codes. Model output, document text and ``jobs.last_error``
  never reach them.

Usage in a handler::

    async def handler(job, ctx):
        await run_ai_job(job, lambda: _steps(job, ctx), mark_failed)

where ``mark_failed(job, code)`` usually calls ``mark_row_failed``.
"""

import logging
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy import text, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from app.db import tenant_session
from app.worker.queue import MAX_ATTEMPTS, ClaimedJob, JobKind

logger = logging.getLogger(__name__)

INTERRUPTED = "interrupted"
INTERNAL_ERROR = "internal_error"


class JobStepError(Exception):
    """A step of an AI job failed. The message is a short error code, never model text."""


class JobEndedError(JobStepError):
    """A step failed in a way no retry can fix (the company may not use the AI, say): the
    worker marks the job ``failed`` at once, and ``run_ai_job`` marks its row on any attempt."""


async def latest_job_failed(session: AsyncSession, kind: JobKind, ref_id: uuid.UUID) -> bool:
    """True when the latest ``kind`` job for ``ref_id`` ended ``failed`` or ``skipped``, or none."""
    status = (
        await session.execute(
            text(
                "select status from jobs where kind = :k and ref_id = :r "
                "order by created_at desc limit 1"
            ),
            {"k": kind, "r": ref_id},
        )
    ).scalar_one_or_none()
    return status is None or status in ("failed", "skipped")


async def shown_status(
    session: AsyncSession,
    kind: JobKind,
    ref_id: uuid.UUID,
    status: str,
    error_code: str | None,
    running: tuple[str, ...],
) -> tuple[str, str | None]:
    """The (status, error_code) a user should see for a job's subject row.

    ``running`` lists the row statuses that mean "the job has not finished". A running row
    whose job died shows as ``("failed", "interrupted")``.
    """
    if status in running and await latest_job_failed(session, kind, ref_id):
        return "failed", INTERRUPTED
    return status, error_code


async def mark_row_failed(
    job: ClaimedJob,
    status_column: InstrumentedAttribute[Any],
    running: tuple[str, ...],
    code: str,
    failed: str = "failed",
) -> None:
    """Set the job's subject row (``id = job.ref_id``) to ``failed`` (a row whose failed status
    is spelled otherwise passes it, e.g. ``error``) with ``error_code=code``.

    The row's table must have ``id`` and ``error_code`` columns. Only a row still in one of the
    ``running`` statuses changes, so a finished row is never overwritten.
    """
    model = status_column.class_
    async with tenant_session(job.tenant_id) as session:
        await session.execute(
            update(model)
            .where(model.id == job.ref_id, status_column.in_(running))
            .values({status_column.key: failed, "error_code": code})
        )


async def run_ai_job(
    job: ClaimedJob,
    steps: Callable[[], Awaitable[None]],
    mark_failed: Callable[[ClaimedJob, str], Awaitable[None]],
) -> None:
    """Run ``steps`` under the AI-job failure policy.

    If ``steps`` raises on the job's final attempt (``job.attempts >= MAX_ATTEMPTS``), or
    raises ``JobEndedError`` on any attempt, ``mark_failed(job, code)`` runs first, best
    effort. ``code`` is the ``JobStepError`` message, or ``internal_error``. The exception is
    always raised again, so the worker records the failure or retries.
    """
    try:
        await steps()
    except Exception as exc:
        if job.attempts >= MAX_ATTEMPTS or isinstance(exc, JobEndedError):
            code = str(exc) if isinstance(exc, JobStepError) else INTERNAL_ERROR
            try:
                await mark_failed(job, code)
            except Exception as mark_exc:
                logger.warning(
                    "Could not mark %s %s failed: %s",
                    job.kind,
                    job.ref_id,
                    type(mark_exc).__name__,
                )
        raise
