"""The worker loop: one job per poll; handlers open their own tenant-scoped transactions."""

import asyncio
import logging
import uuid
from collections.abc import AsyncIterator, Sequence

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.pool import QueuePool

from app.ai.fake_backend import FakeBackend
from app.ai.gateway import FixedBackends
from app.db import get_engine, tenant_session
from app.directory import FakeDirectory
from app.documents.storage import ObjectStore
from app.mail import MemoryMailer
from app.worker import main as worker_main
from app.worker.handlers import HANDLERS, WorkerContext
from app.worker.main import run_worker
from app.worker.queue import ClaimedJob, JobKind, claim, enqueue


@pytest.fixture
def ctx() -> WorkerContext:
    return WorkerContext(
        store=ObjectStore.from_settings(),
        backends=FixedBackends(FakeBackend()),
        directory=FakeDirectory({}),
        mailer=MemoryMailer(),
    )


@pytest_asyncio.fixture
async def projects(
    job_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> AsyncIterator[dict[uuid.UUID, uuid.UUID]]:
    """One project per tenant, keyed by tenant id; all their projects are removed afterwards."""
    ids = {tenant: uuid.uuid4() for tenant in job_tenants}
    async with owner_engine.begin() as conn:
        for tenant, project_id in ids.items():
            await conn.execute(
                text(
                    "insert into projects (id, tenant_id, name, code, created_by) "
                    "values (:id, :t, 'P', 'C', 'u')"
                ),
                {"id": project_id, "t": tenant},
            )
    yield ids
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("delete from projects where tenant_id = any(:ids)"), {"ids": list(ids)}
        )


async def _enqueue(tenant: uuid.UUID, ref_id: uuid.UUID | None = None) -> uuid.UUID:
    async with tenant_session(tenant) as session:
        return await enqueue(session, tenant, "read_letter", ref_id or uuid.uuid4())


async def _status(owner_engine: AsyncEngine, job_id: uuid.UUID) -> tuple[str, str | None]:
    async with owner_engine.connect() as conn:
        row = (
            await conn.execute(
                text("select status, last_error from jobs where id = :id"), {"id": job_id}
            )
        ).one()
    return row.status, row.last_error


async def test_handler_runs_in_job_tenant_scope(
    job_tenants: list[uuid.UUID],
    projects: dict[uuid.UUID, uuid.UUID],
    owner_engine: AsyncEngine,
    ctx: WorkerContext,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_a, _ = job_tenants
    seen: list[tuple[int, list[uuid.UUID]]] = []

    async def handler(job: ClaimedJob, context: WorkerContext) -> None:
        pool = get_engine().pool
        assert isinstance(pool, QueuePool)
        held = pool.checkedout()  # the worker holds no connection meanwhile
        async with tenant_session(job.tenant_id) as session:
            visible = list((await session.execute(text("select id from projects"))).scalars())
        seen.append((held, visible))

    monkeypatch.setitem(HANDLERS, "read_letter", handler)
    job_id = await _enqueue(tenant_a, projects[tenant_a])

    await run_worker(ctx, once=True)

    assert seen == [(0, [projects[tenant_a]])]  # tenant A's project, not tenant B's
    assert await _status(owner_engine, job_id) == ("done", None)


async def test_worker_once_processes_one_job(
    job_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    ctx: WorkerContext,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    handled: list[uuid.UUID] = []
    reminders: list[WorkerContext] = []

    async def handler(job: ClaimedJob, context: WorkerContext) -> None:
        assert context is ctx
        handled.append(job.id)

    async def fake_reminders(context: WorkerContext) -> int:
        reminders.append(context)
        return 0

    monkeypatch.setitem(HANDLERS, "read_letter", handler)
    monkeypatch.setattr(worker_main, "send_due_reminders", fake_reminders)
    first = await _enqueue(job_tenants[0])
    second = await _enqueue(job_tenants[1])

    await run_worker(ctx, once=True)

    assert len(handled) == 1
    statuses = {job_id: (await _status(owner_engine, job_id))[0] for job_id in (first, second)}
    assert sorted(statuses.values()) == ["done", "queued"]
    assert statuses[handled[0]] == "done"
    assert reminders == [ctx]


async def test_handler_error_requeues_and_logs_no_message(
    job_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    ctx: WorkerContext,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    tenant = job_tenants[0]

    async def handler(job: ClaimedJob, context: WorkerContext) -> None:
        raise ValueError("clause 20.1 says the Contractor shall give notice")

    monkeypatch.setitem(HANDLERS, "read_letter", handler)
    job_id = await _enqueue(tenant)

    with caplog.at_level(logging.INFO, logger="app.worker"):
        await run_worker(ctx, once=True)

    status, last_error = await _status(owner_engine, job_id)
    assert status == "queued"
    assert last_error == "ValueError: clause 20.1 says the Contractor shall give notice"
    assert "ValueError" in caplog.text
    assert "clause 20.1" not in caplog.text


async def _run_until_stopped(ctx: WorkerContext, stop: asyncio.Event) -> None:
    await asyncio.wait_for(run_worker(ctx, poll_seconds=0.01, stop=stop), timeout=10)


async def test_claim_error_is_logged_and_the_loop_carries_on(
    job_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    ctx: WorkerContext,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    stop = asyncio.Event()
    calls = 0

    async def flaky_claim(kinds: Sequence[JobKind]) -> ClaimedJob | None:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise ConnectionError("server closed the connection unexpectedly")
        return await claim(kinds)

    async def handler(job: ClaimedJob, context: WorkerContext) -> None:
        stop.set()

    monkeypatch.setattr(worker_main, "claim", flaky_claim)
    monkeypatch.setitem(HANDLERS, "read_letter", handler)
    job_id = await _enqueue(job_tenants[0])

    with caplog.at_level(logging.WARNING, logger="app.worker"):
        await _run_until_stopped(ctx, stop)

    assert calls == 2
    assert await _status(owner_engine, job_id) == ("done", None)
    assert "ConnectionError" in caplog.text
    assert "closed the connection" not in caplog.text


async def test_reminder_error_does_not_stop_job_processing(
    job_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    ctx: WorkerContext,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    stop = asyncio.Event()
    handled: list[uuid.UUID] = []
    reminder_calls = 0

    async def handler(job: ClaimedJob, context: WorkerContext) -> None:
        handled.append(job.id)

    async def flaky_reminders(context: WorkerContext) -> int:
        nonlocal reminder_calls
        reminder_calls += 1
        if reminder_calls == 1:
            raise OSError("smtp down")
        if len(handled) == 2:
            stop.set()
        return 0

    monkeypatch.setitem(HANDLERS, "read_letter", handler)
    monkeypatch.setattr(worker_main, "send_due_reminders", flaky_reminders)
    jobs = [await _enqueue(job_tenants[0]), await _enqueue(job_tenants[1])]

    with caplog.at_level(logging.WARNING, logger="app.worker"):
        await _run_until_stopped(ctx, stop)

    assert sorted(handled) == sorted(jobs)
    assert [(await _status(owner_engine, j))[0] for j in jobs] == ["done", "done"]
    assert reminder_calls >= 2
    assert "OSError" in caplog.text and "smtp down" not in caplog.text


async def test_complete_error_is_logged_and_the_job_waits_for_its_lease(
    job_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    ctx: WorkerContext,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    stop = asyncio.Event()
    loops = 0

    async def handler(job: ClaimedJob, context: WorkerContext) -> None:
        pass

    async def broken_complete(job: ClaimedJob) -> None:
        raise ConnectionError("connection reset")

    async def counting_reminders(context: WorkerContext) -> int:
        nonlocal loops
        loops += 1
        if loops == 2:
            stop.set()
        return 0

    monkeypatch.setitem(HANDLERS, "read_letter", handler)
    monkeypatch.setattr(worker_main, "complete", broken_complete)
    monkeypatch.setattr(worker_main, "send_due_reminders", counting_reminders)
    job_id = await _enqueue(job_tenants[0])

    with caplog.at_level(logging.WARNING, logger="app.worker"):
        await _run_until_stopped(ctx, stop)

    assert loops == 2  # the loop went on after the failed complete
    assert await _status(owner_engine, job_id) == ("running", None)
    assert "ConnectionError" in caplog.text and str(job_id) in caplog.text


async def test_cancellation_is_not_swallowed(
    ctx: WorkerContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def cancelled_claim(kinds: Sequence[JobKind]) -> ClaimedJob | None:
        raise asyncio.CancelledError

    monkeypatch.setitem(HANDLERS, "read_letter", lambda job, context: asyncio.sleep(0))
    monkeypatch.setattr(worker_main, "claim", cancelled_claim)

    with pytest.raises(asyncio.CancelledError):
        await run_worker(ctx, once=True)


def test_worker_sends_the_real_reminders() -> None:
    """The loop's reminder hook is the notices sender (no licence check on this path)."""
    from app.notices import reminders

    assert vars(worker_main)["send_due_reminders"] is reminders.send_due_reminders
