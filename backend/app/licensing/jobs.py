"""Whether the licence lets a queued AI job run.

The API refuses new work for a module that is not licensed or is read-only, but a job queued
before that happened can still be waiting. The worker asks ``job_skip_reason`` before it runs a
job and skips the job (the model is never called) when the answer is not ``None``.

No seat check here: the seat was checked when the user queued the work. Reminder emails are not
AI jobs and never go through this check, so deadlines keep being reported whatever the licence.
"""

import uuid
from typing import TYPE_CHECKING, Literal

from app.db import tenant_session
from app.licensing import state
from app.licensing.catalogue import JOB_ANY_MODULES, JOB_MODULES

if TYPE_CHECKING:
    from app.worker.queue import JobKind

SkipReason = Literal["module_not_licensed", "licence_expired_read_only"]


async def job_skip_reason(tenant_id: uuid.UUID, kind: "JobKind") -> SkipReason | None:
    """Why a ``kind`` job of ``tenant_id`` must not run now, or ``None`` when it may.

    The same order as the API guard: a module the licence does not name first, then read-only.
    """
    async with tenant_session(tenant_id) as session:
        ent = await state.load_entitlements(session, tenant_id)
    if not any(m in ent.licensed for m in JOB_ANY_MODULES.get(kind, (JOB_MODULES[kind],))):
        return "module_not_licensed"
    if ent.read_only:
        return "licence_expired_read_only"
    return None
