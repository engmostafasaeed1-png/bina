"""Enqueue, claim and finish jobs in the ``jobs`` table (migration 0007).

Claiming is cross-tenant through the ``claim_next_job`` SECURITY DEFINER function, which only
hands back ids. Everything else runs as ``bina_app`` inside the job's tenant scope.
"""

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta
from typing import Literal, cast
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_engine, tenant_session

logger = logging.getLogger(__name__)

JobKind = Literal[
    "extract_register",
    "read_letter",
    "draft_letter",
    "pmo_import",
    "pmo_propose_links",
    "tender_check",
    "bid_analysis",
    "tender_recommendation",
    "bid_pdf_extract",
    "tender_question",
    "bid_clarifications",
    "bid_risk_check",
    "outlier_explain",
    "market_signals",
    "agent_turn",
    "agent_review",
    "escrow_report",
    "escalation_suggest",
    "status_summary",
    "pmo_agent_turn",
]

MAX_ATTEMPTS = 5  # also hard-coded in claim_next_job for expired leases
LEASE = timedelta(minutes=15)  # also hard-coded in claim_next_job
BACKOFF_BASE = timedelta(seconds=30)  # attempt n waits 30 s * 2^(n-1) before the next try
MAX_ERROR_LENGTH = 500


@dataclass(frozen=True)
class ClaimedJob:
    id: UUID
    tenant_id: UUID
    kind: JobKind
    ref_id: UUID
    attempts: int  # including this run


async def enqueue(session: AsyncSession, tenant_id: UUID, kind: JobKind, ref_id: UUID) -> UUID:
    """Queue a job inside the caller's tenant transaction; it becomes visible on commit."""
    result = await session.execute(
        text(
            "insert into jobs (tenant_id, kind, ref_id) values (:tenant_id, :kind, :ref_id) "
            "returning id"
        ),
        {"tenant_id": tenant_id, "kind": kind, "ref_id": ref_id},
    )
    return cast(UUID, result.scalar_one())


async def claim(kinds: Sequence[JobKind]) -> ClaimedJob | None:
    """Take the next due job of one of ``kinds`` (any tenant) and lease it for 15 minutes.

    Runs in its own short transaction, committed at once, so the lease holds while the job runs.
    """
    if not kinds:
        return None
    async with get_engine().begin() as conn:
        row = (
            await conn.execute(
                text("select id, tenant_id, kind, ref_id, attempts from claim_next_job(:kinds)"),
                {"kinds": list(kinds)},
            )
        ).one_or_none()
    if row is None:
        return None
    return ClaimedJob(
        id=row.id,
        tenant_id=row.tenant_id,
        kind=cast(JobKind, row.kind),
        ref_id=row.ref_id,
        attempts=row.attempts,
    )


# Both updates match only the run this worker holds: after a lease expired and another worker
# reclaimed the job, attempts has moved on and a late result from the first run is ignored.
_CURRENT_RUN = "id = :id and status = 'running' and attempts = :attempts"


def _log_if_stale(job: ClaimedJob, rowcount: int, what: str) -> None:
    """A result that matched no row came from a run whose lease was reclaimed: ignored."""
    if rowcount == 0:
        logger.info(
            "Job %s attempt %d: %s ignored, the job is no longer this run's (lease reclaimed)",
            job.id,
            job.attempts,
            what,
        )


async def heartbeat(job: ClaimedJob) -> bool:
    """Extend the lease of the run this worker holds by 15 minutes from now.

    A long job (an import) calls this while it works, so the lease never runs out under it. It
    runs in its own short transaction, committed at once, so the new lease is visible to every
    other worker at once even while the caller holds a long transaction open. Returns ``False``
    when the run is stale (the lease expired and another worker reclaimed the job): the caller
    must stop and write nothing.
    """
    async with tenant_session(job.tenant_id) as session:
        result = await session.execute(
            text(
                "update jobs set lease_until = now() + make_interval(secs => :lease), "
                f"updated_at = now() where {_CURRENT_RUN}"
            ),
            {"id": job.id, "attempts": job.attempts, "lease": LEASE.total_seconds()},
        )
    current: bool = result.rowcount > 0  # type: ignore[attr-defined]
    _log_if_stale(job, result.rowcount, "heartbeat")  # type: ignore[attr-defined]
    return current


async def complete(job: ClaimedJob) -> None:
    async with tenant_session(job.tenant_id) as session:
        result = await session.execute(
            text(
                "update jobs set status = 'done', lease_until = null, last_error = null, "
                f"updated_at = now() where {_CURRENT_RUN}"
            ),
            {"id": job.id, "attempts": job.attempts},
        )
    _log_if_stale(job, result.rowcount, "completion")  # type: ignore[attr-defined]


async def skip(job: ClaimedJob, reason: str) -> None:
    """End the job as ``skipped`` (never retried): its module is not licensed or is read-only.

    Same guard as ``complete``: only the run this worker holds is changed.
    """
    async with tenant_session(job.tenant_id) as session:
        result = await session.execute(
            text(
                "update jobs set status = 'skipped', skip_reason = :reason, lease_until = null, "
                f"updated_at = now() where {_CURRENT_RUN}"
            ),
            {"id": job.id, "attempts": job.attempts, "reason": reason},
        )
    _log_if_stale(job, result.rowcount, "skip")  # type: ignore[attr-defined]


async def fail(job: ClaimedJob, error: str, *, final: bool = False) -> None:
    """Requeue with exponential backoff, or mark ``failed`` after the 5th attempt (at once with
    ``final``: a failure no retry can fix).

    ``error`` is stored truncated; pass the exception class and a short message only.
    """
    final = final or job.attempts >= MAX_ATTEMPTS
    delay = BACKOFF_BASE * 2 ** (job.attempts - 1)
    async with tenant_session(job.tenant_id) as session:
        result = await session.execute(
            text(
                "update jobs set status = :status, lease_until = null, last_error = :error, "
                "run_after = case when :final then run_after "
                "else now() + make_interval(secs => :delay) end, "
                f"updated_at = now() where {_CURRENT_RUN}"
            ),
            {
                "id": job.id,
                "attempts": job.attempts,
                "status": "failed" if final else "queued",
                "final": final,
                "error": error[:MAX_ERROR_LENGTH],
                "delay": delay.total_seconds(),
            },
        )
    _log_if_stale(job, result.rowcount, "failure")  # type: ignore[attr-defined]
