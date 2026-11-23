"""The database job queue: claiming across tenants, retries, leases and row-level security."""

import asyncio
import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import get_engine, tenant_session
from app.worker.queue import ClaimedJob, JobKind, claim, complete, enqueue, fail


async def _enqueue(tenant: uuid.UUID, kind: JobKind = "read_letter") -> uuid.UUID:
    async with tenant_session(tenant) as session:
        return await enqueue(session, tenant, kind, uuid.uuid4())


async def _job_row(owner_engine: AsyncEngine, job_id: uuid.UUID) -> Any:
    async with owner_engine.connect() as conn:
        return (
            await conn.execute(
                text(
                    "select status, attempts, last_error, lease_until, "
                    "extract(epoch from run_after - updated_at) as delay "
                    "from jobs where id = :id"
                ),
                {"id": job_id},
            )
        ).one()


async def _make_due(owner_engine: AsyncEngine, job_id: uuid.UUID) -> None:
    async with owner_engine.begin() as conn:
        await conn.execute(text("update jobs set run_after = now() where id = :id"), {"id": job_id})


async def test_enqueue_and_claim_once(job_tenants: list[uuid.UUID]) -> None:
    tenant = job_tenants[0]
    ref_id = uuid.uuid4()
    async with tenant_session(tenant) as session:
        job_id = await enqueue(session, tenant, "read_letter", ref_id)

    job = await claim(["read_letter"])
    assert job == ClaimedJob(
        id=job_id, tenant_id=tenant, kind="read_letter", ref_id=ref_id, attempts=1
    )
    assert await claim(["read_letter"]) is None


async def test_claim_only_takes_requested_kinds(job_tenants: list[uuid.UUID]) -> None:
    await _enqueue(job_tenants[0], "draft_letter")
    assert await claim(["read_letter", "extract_register"]) is None
    assert await claim([]) is None


async def test_two_concurrent_claims_get_different_jobs(job_tenants: list[uuid.UUID]) -> None:
    first = await _enqueue(job_tenants[0])
    second = await _enqueue(job_tenants[1])

    jobs = await asyncio.gather(claim(["read_letter"]), claim(["read_letter"]))

    claimed = [job for job in jobs if job is not None]
    assert len(claimed) == 2
    assert {job.id for job in claimed} == {first, second}
    assert all(job.attempts == 1 for job in claimed)


async def test_failed_job_retries_with_backoff_then_fails_at_5(
    job_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    job_id = await _enqueue(job_tenants[0])

    for attempt in range(1, 6):
        job = await claim(["read_letter"])
        assert job is not None and job.id == job_id and job.attempts == attempt
        await fail(job, f"RuntimeError: attempt {attempt}")
        row = await _job_row(owner_engine, job_id)
        assert row.last_error == f"RuntimeError: attempt {attempt}"
        if attempt < 5:
            assert row.status == "queued"
            assert row.delay == 30 * 2 ** (attempt - 1)  # 30 s, 60 s, 120 s, 240 s
            assert await claim(["read_letter"]) is None  # not due yet
            await _make_due(owner_engine, job_id)

    row = await _job_row(owner_engine, job_id)
    assert row.status == "failed"
    assert row.attempts == 5
    await _make_due(owner_engine, job_id)
    assert await claim(["read_letter"]) is None


async def test_last_error_is_truncated(
    job_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    job_id = await _enqueue(job_tenants[0])
    job = await claim(["read_letter"])
    assert job is not None
    await fail(job, "ValueError: " + "x" * 1000)
    row = await _job_row(owner_engine, job_id)
    assert len(row.last_error) == 500


async def test_complete_marks_done(job_tenants: list[uuid.UUID], owner_engine: AsyncEngine) -> None:
    job_id = await _enqueue(job_tenants[0])
    job = await claim(["read_letter"])
    assert job is not None
    await complete(job)
    row = await _job_row(owner_engine, job_id)
    assert row.status == "done"
    assert row.lease_until is None
    assert await claim(["read_letter"]) is None


async def test_expired_lease_is_reclaimed(
    job_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    job_id = await _enqueue(job_tenants[0])
    stale = await claim(["read_letter"])
    assert stale is not None
    assert await claim(["read_letter"]) is None  # lease still held

    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update jobs set lease_until = now() - interval '1 second' where id = :id"),
            {"id": job_id},
        )
    job = await claim(["read_letter"])
    assert job is not None and job.id == job_id and job.attempts == 2

    await complete(stale)  # the interrupted worker's late result must not count
    assert (await _job_row(owner_engine, job_id)).status == "running"
    await complete(job)
    assert (await _job_row(owner_engine, job_id)).status == "done"


async def test_expired_lease_at_max_attempts_fails(
    job_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    job_id = await _enqueue(job_tenants[0])
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "update jobs set status = 'running', attempts = 5, "
                "lease_until = now() - interval '1 second' where id = :id"
            ),
            {"id": job_id},
        )
    assert await claim(["read_letter"]) is None
    row = await _job_row(owner_engine, job_id)
    assert row.status == "failed"
    assert row.attempts == 5
    assert row.last_error.startswith("LeaseExpired")


async def test_runtime_role_cannot_select_other_tenants_jobs(
    job_tenants: list[uuid.UUID],
) -> None:
    tenant_a, tenant_b = job_tenants
    job_a = await _enqueue(tenant_a)
    await _enqueue(tenant_b)

    async with get_engine().connect() as conn:  # bina_app, no tenant set
        assert (await conn.execute(text("select count(*) from jobs"))).scalar_one() == 0
    async with tenant_session(tenant_a) as session:
        rows = (await session.execute(text("select id, tenant_id from jobs"))).all()
    assert [(r.id, r.tenant_id) for r in rows] == [(job_a, tenant_a)]

    claimed = [await claim(["read_letter"]), await claim(["read_letter"])]
    assert {job.tenant_id for job in claimed if job is not None} == {tenant_a, tenant_b}


async def test_claim_function_is_definer_owned_by_queue_role(owner_engine: AsyncEngine) -> None:
    async with owner_engine.connect() as conn:
        fn = (
            await conn.execute(
                text(
                    "select p.prosecdef, r.rolname as owner, "
                    "has_function_privilege('bina_app', p.oid, 'execute') as app_can, "
                    "coalesce(p.proacl::text, '') as acl "
                    "from pg_proc p join pg_roles r on r.oid = p.proowner "
                    "where p.proname = 'claim_next_job'"
                )
            )
        ).one()
        role = (
            await conn.execute(
                text(
                    "select rolcanlogin, rolsuper, rolbypassrls, "
                    "pg_has_role('bina_app', 'bina_queue', 'member') as app_member "
                    "from pg_roles where rolname = 'bina_queue'"
                )
            )
        ).one()
        rls = (
            await conn.execute(
                text(
                    "select relrowsecurity, relforcerowsecurity from pg_class "
                    "where relname = 'jobs'"
                )
            )
        ).one()
    assert fn.prosecdef is True
    assert fn.owner == "bina_queue"
    assert fn.app_can is True
    assert "{=X" not in fn.acl and ",=X" not in fn.acl  # no EXECUTE for PUBLIC
    assert not (role.rolcanlogin or role.rolsuper or role.rolbypassrls)
    assert role.app_member is False
    assert rls.relrowsecurity is True and rls.relforcerowsecurity is True
