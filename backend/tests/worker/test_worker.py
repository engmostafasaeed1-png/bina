"""The worker loop: one job per poll, run inside the job's tenant scope."""

import logging
import uuid
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.ai.fake_backend import FakeBackend
from app.db import tenant_session
from app.documents.storage import ObjectStore
from app.worker import main as worker_main
from app.worker.handlers import HANDLERS, WorkerContext, job_session
from app.worker.main import run_worker
from app.worker.queue import ClaimedJob, enqueue


@pytest.fixture
def ctx() -> WorkerContext:
    return WorkerContext(store=ObjectStore.from_settings(), backend=FakeBackend())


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
    seen: list[tuple[str, list[uuid.UUID]]] = []

    async def handler(job: ClaimedJob, context: WorkerContext) -> None:
        session = job_session()
        setting = (
            await session.execute(text("select current_setting('app.tenant_id')"))
        ).scalar_one()
        visible = list((await session.execute(text("select id from projects"))).scalars())
        seen.append((setting, visible))

    monkeypatch.setitem(HANDLERS, "read_letter", handler)
    job_id = await _enqueue(tenant_a, projects[tenant_a])

    await run_worker(ctx, once=True)

    assert seen == [(str(tenant_a), [projects[tenant_a]])]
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
        await job_session().execute(
            text(
                "insert into projects (tenant_id, name, code, created_by) "
                "values (:t, 'written before failure', 'C', 'u')"
            ),
            {"t": tenant},
        )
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
    async with owner_engine.connect() as conn:  # the handler's writes were rolled back
        count = (
            await conn.execute(
                text("select count(*) from projects where tenant_id = :t"), {"t": tenant}
            )
        ).scalar_one()
    assert count == 0


def test_job_session_outside_a_job_raises() -> None:
    with pytest.raises(RuntimeError):
        job_session()
