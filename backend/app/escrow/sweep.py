"""The worker's sweep for escrow imports whose job died.

A job killed on its last attempt (worker stopped, out of memory) leaves its import ``queued`` or
``parsing`` and the uploaded file, which holds buyer data, in object storage. The sweep fails
such an escrow import as ``interrupted`` and deletes its file (``uploads.reconcile_interrupted``),
so no user has to open the import first. It looks at the tenants that have a licence (as the
licence warnings do: ``licence_tenants()``), one tenant at a time under row-level security, and
only at escrow imports still running whose latest ``pmo_import`` job ended failed or skipped.

An escrow import left waiting for its column mapping (``needs_mapping``) keeps its file too:
after ``MAPPING_WAIT`` (7 days since the import last changed) the sweep fails it as
``mapping_expired`` and deletes the file (ruling R24). Runs at most every 15 minutes in a
process. Logs carry ids and error classes only.
"""

import logging
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update

from app.db import tenant_session
from app.documents.storage import ObjectStore
from app.licensing.warnings import _licence_tenants
from app.pmo.models import RUNNING, PmoImport, PmoImportFile
from app.pmo.runner import delete_escrow_import_files
from app.pmo.uploads import reconcile_interrupted
from app.worker.ai_jobs import latest_job_failed

logger = logging.getLogger(__name__)

RUN_EVERY = timedelta(minutes=15)
MAPPING_WAIT = timedelta(days=7)
_last_run: datetime | None = None


async def sweep_tenant(tenant_id: uuid.UUID, store: ObjectStore) -> int:
    """Fail and clean up the dead escrow imports of one tenant; returns how many."""
    swept = 0
    async with tenant_session(tenant_id) as session:
        running = (
            (
                await session.execute(
                    select(PmoImport.id).where(
                        PmoImport.source_kind == "escrow", PmoImport.status.in_(RUNNING)
                    )
                )
            )
            .scalars()
            .all()
        )
        for import_id in running:
            if await latest_job_failed(session, "pmo_import", import_id) and (
                await reconcile_interrupted(session, store, import_id)
            ):
                swept += 1
        # waiting for a mapping since the import last changed (it stopped there: finished_at)
        waiting = (
            (
                await session.execute(
                    update(PmoImport)
                    .where(
                        PmoImport.source_kind == "escrow",
                        PmoImport.status == "needs_mapping",
                        func.coalesce(PmoImport.finished_at, PmoImport.created_at)
                        < func.now() - MAPPING_WAIT,
                    )
                    .values(status="failed", error_code="mapping_expired", finished_at=func.now())
                    .returning(PmoImport.id)
                )
            )
            .scalars()
            .all()
        )
        for import_id in waiting:
            await session.execute(
                update(PmoImportFile)
                .where(PmoImportFile.import_id == import_id)
                .values(active=False)
            )
            await delete_escrow_import_files(session, store, import_id)
            swept += 1
    return swept


async def run_escrow_sweep(store: ObjectStore) -> int:
    """Sweep every licensed tenant; one tenant's failure is logged and does not stop the rest."""
    swept = 0
    for tenant_id in await _licence_tenants():
        try:
            swept += await sweep_tenant(tenant_id, store)
        except Exception as exc:
            logger.warning(
                "Escrow import sweep for tenant %s failed with %s", tenant_id, type(exc).__name__
            )
    return swept


async def sweep_escrow_imports(store: ObjectStore, *, now: datetime | None = None) -> int:
    """``run_escrow_sweep``, at most once every 15 minutes in this process (the worker loop calls
    this every few seconds; most calls return 0 at once)."""
    global _last_run
    when = now or datetime.now(UTC)
    if _last_run is not None and when - _last_run < RUN_EVERY:
        return 0
    _last_run = when
    return await run_escrow_sweep(store)
