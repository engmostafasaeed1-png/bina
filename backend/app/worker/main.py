"""The worker loop and the ``python -m app.worker`` entry point."""

import asyncio
import logging
import signal
from pathlib import Path

from app.ai.gateway import make_backends
from app.config import get_settings
from app.db import check_runtime_role, get_engine
from app.directory import KeycloakDirectory
from app.documents.storage import ObjectStore
from app.escrow.sweep import sweep_escrow_imports
from app.licensing import jobs as licence_jobs
from app.licensing.keys import require_release_keys
from app.licensing.warnings import send_licence_warnings
from app.logs import request_id_var, tenant_id_var
from app.mail import SmtpMailer
from app.notices.reminders import send_due_reminders
from app.pmo.runner import discard_escrow_files
from app.worker.ai_jobs import JobEndedError
from app.worker.handlers import AFTER, HANDLERS, ON_SKIP, WorkerContext
from app.worker.heartbeat import write_heartbeat
from app.worker.queue import ClaimedJob, claim, complete, fail, skip

logger = logging.getLogger(__name__)


async def run_job(job: ClaimedJob, ctx: WorkerContext) -> None:
    """Run one claimed job: skipped when its module is not licensed, else its handler, then
    complete it or record the failure (retried with backoff, or final). The kind's ``AFTER``
    hook runs last, whatever happened. Its log lines carry ``job-<id>`` and the job's tenant."""
    request_token = request_id_var.set(f"job-{job.id}")
    tenant_token = tenant_id_var.set(str(job.tenant_id))
    try:
        await _run_job(job, ctx)
    finally:
        try:
            after = AFTER.get(job.kind)
            if after is not None:
                await after(job)
        finally:
            tenant_id_var.reset(tenant_token)
            request_id_var.reset(request_token)


async def _run_job(job: ClaimedJob, ctx: WorkerContext) -> None:
    reason = await licence_jobs.job_skip_reason(job.tenant_id, job.kind)
    if reason is not None:
        # The module is not licensed (or the licence is read-only): the model is never called.
        # The subject row shows the reason; the job ends ``skipped`` and is never retried.
        await ON_SKIP[job.kind](job, reason)
        if job.kind == "pmo_import":  # an escrow import skipped for good keeps no buyer-data file
            try:
                await discard_escrow_files(job, ctx.store)
            except Exception as exc:
                logger.warning("Job %s: could not discard files (%s)", job.id, type(exc).__name__)
        await skip(job, reason)
        logger.info("Job %s (%s) skipped: %s", job.id, job.kind, reason)
        return
    try:
        await HANDLERS[job.kind](job, ctx)  # opens its own short tenant_session transactions
    except Exception as exc:
        # The message may quote document text: it goes to last_error only, never to the log.
        logger.warning(
            "Job %s (%s) attempt %d failed with %s",
            job.id,
            job.kind,
            job.attempts,
            type(exc).__name__,
        )
        await fail(job, f"{type(exc).__name__}: {exc}", final=isinstance(exc, JobEndedError))
    else:
        await complete(job)


async def run_worker(
    ctx: WorkerContext,
    *,
    poll_seconds: float = 5.0,
    once: bool = False,
    stop: asyncio.Event | None = None,
    heartbeat: Path | None = None,
) -> None:
    """Claim and run one job per loop, then send due reminders and licence warnings; sleep when
    the queue is empty.

    Claiming and ``complete``/``fail`` are each their own short transaction; none is held open
    while the handler runs.

    Returns after one loop with ``once``, or when ``stop`` is set (the current job finishes).
    A failing step (database blip, reminder send) is logged by class and retried after
    ``poll_seconds``; it never ends the loop. A job whose result could not be recorded stays
    ``running`` and comes back when its lease expires. Cancellation still propagates.

    With ``heartbeat``, that file is touched at the start of every round (a failure to write it
    is logged and never stops the loop).
    """
    if stop is None:
        stop = asyncio.Event()
    while not stop.is_set():
        if heartbeat is not None:
            try:
                write_heartbeat(heartbeat)
            except OSError as exc:
                logger.warning("Could not write the heartbeat file (%s)", type(exc).__name__)
        idle = True
        job: ClaimedJob | None = None
        try:
            job = await claim(list(HANDLERS))
            if job is not None:
                idle = False
                await run_job(job, ctx)
        except Exception as exc:
            idle = True
            logger.warning(
                "Job step failed with %s (job %s); retrying in %s s",
                type(exc).__name__,
                job.id if job is not None else "none",
                poll_seconds,
            )
        try:
            await send_due_reminders(ctx)
        except Exception as exc:
            idle = True
            logger.warning(
                "Sending due reminders failed with %s; retrying in %s s",
                type(exc).__name__,
                poll_seconds,
            )
        try:
            await sweep_escrow_imports(ctx.store)
        except Exception as exc:
            idle = True
            logger.warning(
                "Sweeping escrow imports failed with %s; retrying in %s s",
                type(exc).__name__,
                poll_seconds,
            )
        try:
            await send_licence_warnings(ctx)
        except Exception as exc:
            idle = True
            logger.warning(
                "Sending licence warnings failed with %s; retrying in %s s",
                type(exc).__name__,
                poll_seconds,
            )
        if once:
            return
        if idle:
            try:
                await asyncio.wait_for(stop.wait(), timeout=poll_seconds)
            except TimeoutError:
                pass


def _install_stop_signals(stop: asyncio.Event) -> None:
    loop = asyncio.get_running_loop()
    signals = [signal.SIGINT]
    if hasattr(signal, "SIGTERM"):
        signals.append(signal.SIGTERM)
    for sig in signals:
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:  # Windows event loops: fall back to a plain handler
            signal.signal(sig, lambda *_: loop.call_soon_threadsafe(stop.set))


async def main() -> None:
    require_release_keys()  # a release build without a production key could take no licence
    settings = get_settings()
    await check_runtime_role(get_engine())  # tenant isolation depends on RLS applying
    store = ObjectStore.from_settings()
    await store.ensure_bucket()
    backends = make_backends(settings)
    directory = KeycloakDirectory.from_settings(settings)
    heartbeat = Path(settings.worker_heartbeat_file) if settings.worker_heartbeat_file else None
    stop = asyncio.Event()
    _install_stop_signals(stop)
    logger.info("Worker started; handling %s", ", ".join(HANDLERS) or "no job kinds yet")
    try:
        await run_worker(
            WorkerContext(
                store=store, backends=backends, directory=directory, mailer=SmtpMailer(settings)
            ),
            stop=stop,
            heartbeat=heartbeat,
        )
    finally:
        await directory.aclose()
        await backends.aclose()
        await store.aclose()
        await get_engine().dispose()
        logger.info("Worker stopped")
