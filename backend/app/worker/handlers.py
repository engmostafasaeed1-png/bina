"""Job handlers by kind, the context they get, and the per-job tenant session."""

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.gateway import ModelBackend
from app.db import tenant_session
from app.documents.storage import ObjectStore
from app.worker.queue import ClaimedJob, JobKind


@dataclass
class WorkerContext:
    """Process-wide services shared by every handler."""

    store: ObjectStore
    backend: ModelBackend


Handler = Callable[[ClaimedJob, WorkerContext], Awaitable[None]]

# Later tasks register their handlers here; the worker only claims kinds that have one.
HANDLERS: dict[JobKind, Handler] = {}

_job_session: ContextVar[AsyncSession | None] = ContextVar("job_session", default=None)


def job_session() -> AsyncSession:
    """The transaction the worker opened for the running job, scoped to the job's tenant.

    It commits when the handler returns and rolls back when it raises.
    """
    session = _job_session.get()
    if session is None:
        raise RuntimeError("job_session() is only available inside a job handler")
    return session


@asynccontextmanager
async def job_scope(job: ClaimedJob) -> AsyncIterator[AsyncSession]:
    """Open ``tenant_session(job.tenant_id)`` and expose it to the handler via ``job_session``."""
    async with tenant_session(job.tenant_id) as session:
        token = _job_session.set(session)
        try:
            yield session
        finally:
            _job_session.reset(token)
