"""The ``pmo_import`` job: download the files, run the source's importer, store the report.

An importer (one per source kind, registered in ``IMPORTERS`` by Tasks 5-8) gets an
``ImportContext`` and returns an ``ImportOutcome``. The runner owns everything around it:

- The import row is ``parsing`` while the job runs. A running row whose job ended ``failed`` or
  ``skipped`` shows as ``failed`` / ``interrupted`` (``shown_status``).
- ``ImportRefused`` is an expected, final answer about the file (a code from ``reasons``): the
  import fails at once, its files become inactive so the same file can be uploaded again, and
  the job completes with no retry.
- Any other exception follows the AI-job policy (``run_ai_job``): the worker retries with
  backoff, and on the final attempt the import fails with ``internal_error`` and inactive files.
- A stale run (the lease ran out and another worker took the job) raises ``ImportAbandoned`` at
  its next heartbeat. The runner then stops and writes nothing: the newer run owns the result.

An importer that loads records in one long transaction must call
``await ictx.heartbeat(force=True)`` just before it commits, and make that transaction update
``pmo_imports`` ``where status = 'parsing'``: a run that went stale between its last heartbeat
and its commit then rolls back. ``queue.heartbeat`` commits in its own short transaction, so
the lease extension never waits for the load transaction.

A loader must also end the import in that same transaction: set ``status = 'done'``, the report
and ``result_ref`` (``update pmo_imports ... where status = 'parsing'``) next to its records.
Otherwise a crash after the commit but before ``_store_outcome`` leaves records whose import
still reads ``parsing``; the retried job would load again (refused as a duplicate, or doubling
rows) and end the import ``failed`` over data that is in history. With the import ``done`` the
retry finds it ended (``_load`` returns ``None``) and does nothing, and ``_store_outcome`` is a
no-op (it only updates a ``parsing`` row). Ending the import also asks for one link proposal job
(``commit_point(done=True)`` does both), in that same transaction.
"""

import json
import logging
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Protocol

from sqlalchemy import cast, func, select, text, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import tenant_session
from app.documents.storage import ObjectStore
from app.pmo.links import request_proposals
from app.pmo.models import RUNNING, FileRole, PmoImport, PmoImportFile, SourceKind
from app.pmo.reasons import ImportErrorCode
from app.pmo.report import ReportBuilder
from app.worker import queue
from app.worker.ai_jobs import run_ai_job
from app.worker.queue import ClaimedJob

if TYPE_CHECKING:  # app.worker.handlers imports this module to register the handler
    from app.worker.handlers import WorkerContext

logger = logging.getLogger(__name__)

HEARTBEAT_INTERVAL = 30.0  # seconds between lease extensions at most


class ImportAbandoned(Exception):
    """This run's lease was reclaimed by another worker; stop and write nothing."""


class ImportRefused(Exception):
    """The file cannot be imported, for a reason the user can act on (not a bug).

    ``code`` is an ``ImportErrorCode``; ``detail`` is shown with it (for example the P6 project
    codes to choose from) and is stored in the report as ``error_detail``.
    """

    def __init__(self, code: ImportErrorCode, detail: dict[str, Any] | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


@dataclass
class ImportOutcome:
    status: Literal["done", "needs_mapping"]
    result_ref: uuid.UUID | None = None
    mapping_proposal: dict[str, Any] | None = None


@dataclass
class ImportContext:
    import_id: uuid.UUID
    tenant_id: uuid.UUID
    project_id: uuid.UUID
    source_kind: SourceKind
    profile_key: str | None
    options: dict[str, Any]
    files: dict[FileRole, Path]
    report: ReportBuilder
    job: ClaimedJob
    store: ObjectStore
    heartbeat_interval: float = HEARTBEAT_INTERVAL
    _last_beat: float = field(default_factory=time.monotonic, repr=False)

    async def heartbeat(self, force: bool = False) -> None:
        """Extend the job lease, at most every ``heartbeat_interval`` seconds unless ``force``.

        Raises ``ImportAbandoned`` when the run is stale. Call it at least every 2,000 rows.
        """
        if not force and time.monotonic() - self._last_beat < self.heartbeat_interval:
            return
        self._last_beat = time.monotonic()
        if not await queue.heartbeat(self.job):
            raise ImportAbandoned(str(self.job.id))


async def commit_point(
    session: AsyncSession, ictx: ImportContext, *, done: bool, propose: bool = True
) -> None:
    """Run in every transaction of an importer that commits records, just before it commits.

    It proves this run is still the job's current run (a forced heartbeat, then an update of
    ``pmo_imports`` ``where status = 'parsing'``; a stale run raises ``ImportAbandoned`` and its
    transaction rolls back) and stores the running report with the records, so a failure later
    still reports what is in history. With ``done`` the import also ends (``done``) here and
    asks for link proposals (``links.request_proposals``), so only a committed import queues them.
    ``propose=False`` ends the import without that request (the escrow import has no links).
    """
    await ictx.heartbeat(force=True)
    ending = ", status = 'done', finished_at = now()" if done else ""
    current = await session.execute(
        text(
            "update pmo_imports set report = cast(:r as jsonb)"
            + ending
            + " where id = :i and status = 'parsing'"
        ),
        {"i": ictx.import_id, "r": json.dumps(ictx.report.to_json())},
    )
    if not current.rowcount:  # type: ignore[attr-defined]
        raise ImportAbandoned(str(ictx.import_id))
    if done and propose:
        await request_proposals(session, ictx.tenant_id, ictx.project_id)


class Importer(Protocol):
    async def run(self, ictx: ImportContext) -> ImportOutcome: ...


IMPORTERS: dict[SourceKind, Importer] = {}  # Tasks 5-8 register their importers here


async def fail_import(
    session: AsyncSession,
    import_id: uuid.UUID,
    code: str,
    report: dict[str, Any] | None = None,
) -> None:
    """Fail an import still queued or parsing, and make its files inactive (one transaction).

    A failed import always has a report: the one given, else the one it stored while it ran
    (importers that commit in steps keep their running report), else an empty one.
    """
    values: dict[str, Any] = {
        "status": "failed",
        "error_code": code,
        "finished_at": func.now(),
        "report": (
            report
            if report is not None
            else func.coalesce(PmoImport.report, cast(ReportBuilder().to_json(), JSONB))
        ),
    }
    failed = await session.execute(
        update(PmoImport)
        .where(PmoImport.id == import_id, PmoImport.status.in_(RUNNING))
        .values(**values)
    )
    if failed.rowcount:  # type: ignore[attr-defined]
        await session.execute(
            update(PmoImportFile).where(PmoImportFile.import_id == import_id).values(active=False)
        )


async def mark_import_failed(job: ClaimedJob, code: str) -> None:
    """Fail the job's import with ``code``. Used on the final attempt and when a licence skips it.

    Only an import still ``queued`` or ``parsing`` changes, so a finished one is never rewritten.
    """
    async with tenant_session(job.tenant_id) as session:
        await fail_import(session, job.ref_id, code)


async def _load(job: ClaimedJob) -> tuple[PmoImport, list[PmoImportFile]] | None:
    """Set the import ``parsing`` and read it with its files; ``None`` when it already ended."""
    async with tenant_session(job.tenant_id) as session:
        row = (
            await session.execute(select(PmoImport).where(PmoImport.id == job.ref_id))
        ).scalar_one_or_none()
        if row is None or row.status not in RUNNING:
            return None
        await session.execute(
            update(PmoImport).where(PmoImport.id == row.id).values(status="parsing")
        )
        files = list(
            (
                await session.execute(
                    select(PmoImportFile)
                    .where(PmoImportFile.import_id == row.id)
                    .order_by(PmoImportFile.role.desc())
                )
            ).scalars()
        )
    return row, files


def _local_name(role: FileRole, filename: str) -> str:
    suffix = Path(filename).suffix.lower()
    return f"{role}{suffix if suffix.isascii() and suffix[1:].isalnum() else ''}"


async def _store_outcome(
    job: ClaimedJob, import_id: uuid.UUID, outcome: ImportOutcome, report: dict[str, Any]
) -> None:
    async with tenant_session(job.tenant_id) as session:
        await session.execute(
            update(PmoImport)
            .where(PmoImport.id == import_id, PmoImport.status == "parsing")
            .values(
                status=outcome.status,
                report=report,
                result_ref=outcome.result_ref,
                mapping_proposal=outcome.mapping_proposal,
                finished_at=func.now(),
            )
        )


async def _steps(job: ClaimedJob, ctx: "WorkerContext") -> None:
    loaded = await _load(job)
    if loaded is None:
        return
    row, files = loaded
    importer = IMPORTERS.get(row.source_kind)
    report = ReportBuilder()
    try:
        if importer is None:  # a source whose importer is not built: nothing to retry
            raise ImportRefused("internal_error")
        with tempfile.TemporaryDirectory(prefix="bina-import-") as tmp:
            paths: dict[FileRole, Path] = {}
            for file in files:
                path = Path(tmp) / _local_name(file.role, file.filename)
                await ctx.store.download_to(file.storage_key, path)
                paths[file.role] = path
            ictx = ImportContext(
                import_id=row.id,
                tenant_id=row.tenant_id,
                project_id=row.project_id,
                source_kind=row.source_kind,
                profile_key=row.profile_key,
                options=dict(row.options),
                files=paths,
                report=report,
                job=job,
                store=ctx.store,
            )
            outcome = await importer.run(ictx)
        await ictx.heartbeat(force=True)  # still this run's job just before the result is stored
    except ImportAbandoned:
        logger.info("Import %s: run %s abandoned, the job was reclaimed", row.id, job.attempts)
        return
    except ImportRefused as refused:
        if not await queue.heartbeat(job):  # a newer run owns the import: it must not fail it
            logger.info("Import %s: refusal of run %s ignored, job reclaimed", row.id, job.attempts)
            return
        content = report.to_json()
        if refused.detail is not None:
            content["error_detail"] = refused.detail
        async with tenant_session(job.tenant_id) as session:
            await fail_import(session, row.id, refused.code, content)
        return
    await _store_outcome(job, row.id, outcome, report.to_json())


async def delete_escrow_import_files(
    session: AsyncSession, store: ObjectStore, import_id: uuid.UUID
) -> None:
    """Delete the stored file(s) of an escrow import that ended without being loaded: they hold
    buyer data and an escrow import is never retried from them. Other kinds of import keep their
    files. One failed delete never stops the rest; only the error class is logged."""
    keys = list(
        (
            await session.execute(
                select(PmoImportFile.storage_key)
                .join(PmoImport, PmoImport.id == PmoImportFile.import_id)
                .where(PmoImport.id == import_id, PmoImport.source_kind == "escrow")
            )
        ).scalars()
    )
    for key in keys:
        try:
            await store.delete(key)
        except Exception as exc:
            logger.warning(
                "Escrow import %s: could not delete a file (%s)", import_id, type(exc).__name__
            )


async def discard_escrow_files(job: ClaimedJob, store: ObjectStore) -> None:
    """``delete_escrow_import_files`` for the import of a job that ended failed or skipped."""
    async with tenant_session(job.tenant_id) as session:
        await delete_escrow_import_files(session, store, job.ref_id)


async def run_import(job: ClaimedJob, ctx: "WorkerContext") -> None:
    """Worker handler for ``pmo_import`` jobs (``job.ref_id`` is the import id)."""

    async def mark_failed(failed: ClaimedJob, code: str) -> None:
        await mark_import_failed(failed, code)
        await discard_escrow_files(failed, ctx.store)

    await run_ai_job(job, lambda: _steps(job, ctx), mark_failed)
