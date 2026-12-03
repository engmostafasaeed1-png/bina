"""The worker skips AI jobs of an unlicensed or read-only module, but never the reminders."""

import uuid
from collections.abc import AsyncIterator
from datetime import date, datetime
from typing import Any, get_args
from zoneinfo import ZoneInfo

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.ai.fake_backend import FakeBackend
from app.ai.gateway import FixedBackends
from app.ai.types import AskRequest, AskResult, ExtractRequest, ExtractResult
from app.db import tenant_session
from app.directory import DirectoryUser, FakeDirectory
from app.documents.storage import ObjectStore
from app.licensing import state
from app.licensing.catalogue import JOB_MODULES
from app.licensing.jobs import job_skip_reason
from app.mail import MemoryMailer
from app.notices import clocks
from app.worker.ai_jobs import latest_job_failed
from app.worker.handlers import HANDLERS, ON_SKIP, WorkerContext
from app.worker.main import run_worker
from app.worker.queue import JobKind, claim, enqueue
from tests.licensing.conftest import accept
from tests.notices.conftest import (
    SeededContract,
    add_event,
    add_register,
    make_user,
    owners,
    seed_contract,
    seed_letter,
)

pytestmark = pytest.mark.real_licence

RIYADH = ZoneInfo("Asia/Riyadh")
NOW = datetime(2027, 3, 4, 9, tzinfo=RIYADH)
AFTER_GRACE = datetime(2028, 3, 1, 9, tzinfo=RIYADH)  # past 2027-12-31 plus 30 days
ONE_YEAR = {"starts_on": "2027-01-01", "ends_on": "2027-12-31"}
OWNER = "kc-owner-1"


class NoModelBackend(FakeBackend):
    """A backend that fails the test the moment the model is called."""

    async def ask(self, req: AskRequest) -> AskResult:
        raise AssertionError("the model must not be called for a skipped job")

    async def extract(self, req: ExtractRequest) -> ExtractResult:
        raise AssertionError("the model must not be called for a skipped job")


@pytest.fixture(autouse=True)
def fixed_now(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(state, "now", lambda: NOW)
    monkeypatch.setattr(clocks, "now", lambda: NOW)


@pytest_asyncio.fixture
async def tenants(
    job_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> AsyncIterator[list[uuid.UUID]]:
    """The job tenants, with their seeded rows, licences and audit rows removed afterwards."""
    yield job_tenants
    async with owner_engine.begin() as conn:
        ids = {"ids": job_tenants}
        await conn.execute(text("delete from claims where tenant_id = any(:ids)"), ids)
        await conn.execute(text("delete from clocks where tenant_id = any(:ids)"), ids)
        await conn.execute(text("delete from projects where tenant_id = any(:ids)"), ids)
        for table in ("documents", "audit_events", "licence_seats", "licences", "licence_clock"):
            await conn.execute(text(f"delete from {table} where tenant_id = any(:ids)"), ids)


def worker(backend: FakeBackend, mailer: MemoryMailer | None = None) -> WorkerContext:
    return WorkerContext(
        store=ObjectStore.from_settings(),
        backends=FixedBackends(backend),
        directory=FakeDirectory({}),
        mailer=mailer or MemoryMailer(),
    )


async def licence_for(tenant: uuid.UUID, how: str) -> None:
    """Put the tenant in one of the states in which notices jobs must (or must not) run."""
    if how == "never_licensed":
        return
    if how == "other_module":
        await accept(tenant, modules=["pmo"], **ONE_YEAR)
        return
    await accept(tenant, modules=["notices_claims"], **ONE_YEAR)
    if how == "dropped":
        await accept(
            tenant,
            modules=["pmo"],
            licence_id="LIC-2027-002",
            issued_at="2027-02-01T00:00:00+00:00",
            **ONE_YEAR,
        )


async def queue_job(tenant: uuid.UUID, kind: JobKind, ref_id: uuid.UUID) -> uuid.UUID:
    async with tenant_session(tenant) as session:
        return await enqueue(session, tenant, kind, ref_id)


async def job_row(owner_engine: AsyncEngine, job_id: uuid.UUID) -> Any:
    async with owner_engine.connect() as conn:
        return (
            await conn.execute(
                text(
                    "select status, skip_reason, lease_until, attempts, last_error "
                    "from jobs where id = :id"
                ),
                {"id": job_id},
            )
        ).one()


async def one_row(owner_engine: AsyncEngine, sql: str, ref_id: uuid.UUID) -> Any:
    async with owner_engine.connect() as conn:
        return (await conn.execute(text(sql), {"id": ref_id})).one()


async def reading_register(
    owner_engine: AsyncEngine, store: ObjectStore, tenant: uuid.UUID
) -> uuid.UUID:
    seeded = await seed_contract(owner_engine, store, tenant)
    register_id = uuid.uuid4()
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "insert into registers (id, tenant_id, contract_id, version, status) "
                "values (:id, :t, :c, 1, 'reading')"
            ),
            {"id": register_id, "t": tenant, "c": seeded.contract_id},
        )
    return register_id


async def running_clock(
    owner_engine: AsyncEngine, store: ObjectStore, tenant: uuid.UUID
) -> tuple[SeededContract, uuid.UUID]:
    seeded = await seed_contract(owner_engine, store, tenant)
    (duty,) = await add_register(owner_engine, seeded, [("20.2.1", "notice_to_send", "confirmed")])
    event_id = await add_event(owner_engine, seeded, duty, date(2027, 3, 3))
    async with tenant_session(tenant) as session:
        clock = await clocks.confirm_event(
            session,
            make_user(tenant),
            event_id,
            start_date=None,
            owner_user_id=OWNER,
            directory=owners(tenant),
        )
    return seeded, clock.id


async def test_register_job_skipped_when_module_not_licensed(
    tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = tenants[0]
    await licence_for(tenant, "other_module")
    register_id = await reading_register(owner_engine, store, tenant)
    job_id = await queue_job(tenant, "extract_register", register_id)

    await run_worker(worker(NoModelBackend()), once=True)

    job = await job_row(owner_engine, job_id)
    assert (job.status, job.skip_reason, job.lease_until) == (
        "skipped",
        "module_not_licensed",
        None,
    )
    reg = await one_row(
        owner_engine, "select status, error_code from registers where id = :id", register_id
    )
    assert (reg.status, reg.error_code) == ("failed", "module_not_licensed")


async def test_letter_job_skipped_when_read_only(
    tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant = tenants[0]
    await licence_for(tenant, "active")
    monkeypatch.setattr(state, "now", lambda: AFTER_GRACE)
    seeded = await seed_contract(owner_engine, store, tenant)
    letter_id, _ = await seed_letter(owner_engine, store, seeded)
    job_id = await queue_job(tenant, "read_letter", letter_id)

    await run_worker(worker(NoModelBackend()), once=True)

    job = await job_row(owner_engine, job_id)
    assert (job.status, job.skip_reason) == ("skipped", "licence_expired_read_only")
    letter = await one_row(
        owner_engine, "select reading_status, error_code from letters where id = :id", letter_id
    )
    assert (letter.reading_status, letter.error_code) == ("failed", "licence_expired_read_only")


async def test_draft_job_skipped_when_notices_dropped(
    tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = tenants[0]
    _, clock_id = await running_clock(owner_engine, store, tenant)
    draft_id = uuid.uuid4()
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "insert into letter_drafts (id, tenant_id, clock_id, language, version, "
                "clause_ref, clause_title, created_by) "
                "values (:id, :t, :c, 'en', 1, '20.2.1', 'Duty', 'u')"
            ),
            {"id": draft_id, "t": tenant, "c": clock_id},
        )
    await licence_for(tenant, "dropped")
    job_id = await queue_job(tenant, "draft_letter", draft_id)

    await run_worker(worker(NoModelBackend()), once=True)

    job = await job_row(owner_engine, job_id)
    assert (job.status, job.skip_reason) == ("skipped", "module_not_licensed")
    draft = await one_row(
        owner_engine, "select status, error_code from letter_drafts where id = :id", draft_id
    )
    assert (draft.status, draft.error_code) == ("failed", "module_not_licensed")


async def test_skipped_job_not_reclaimed(
    tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = tenants[0]
    await licence_for(tenant, "never_licensed")
    register_id = await reading_register(owner_engine, store, tenant)
    job_id = await queue_job(tenant, "extract_register", register_id)

    await run_worker(worker(NoModelBackend()), once=True)
    assert (await job_row(owner_engine, job_id)).status == "skipped"

    assert await claim(["extract_register", "read_letter", "draft_letter"]) is None
    async with owner_engine.begin() as conn:  # not even an expired lease brings it back
        await conn.execute(
            text("update jobs set lease_until = now() - interval '1 hour' where id = :id"),
            {"id": job_id},
        )
    assert await claim(["extract_register"]) is None
    job = await job_row(owner_engine, job_id)
    assert (job.status, job.attempts) == ("skipped", 1)


async def test_licensed_job_runs_normally(
    tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = tenants[0]
    await licence_for(tenant, "active")
    seeded = await seed_contract(owner_engine, store, tenant)
    letter_id, _ = await seed_letter(owner_engine, store, seeded)
    job_id = await queue_job(tenant, "read_letter", letter_id)

    await run_worker(worker(FakeBackend()), once=True)

    job = await job_row(owner_engine, job_id)
    assert job.skip_reason is None
    assert job.status in ("done", "queued")  # the handler ran (it may have asked for a retry)
    assert job.attempts == 1


async def test_job_skip_reason_by_state(tenants: list[uuid.UUID]) -> None:
    tenant, other = tenants
    await licence_for(tenant, "active")
    assert await job_skip_reason(tenant, "read_letter") is None
    assert await job_skip_reason(other, "read_letter") == "module_not_licensed"


def test_every_job_kind_has_a_skip_handler_and_a_module() -> None:
    # A kind missing from either map raises KeyError in run_job and is retried forever.
    assert set(ON_SKIP) == set(HANDLERS) == set(JOB_MODULES) == set(get_args(JobKind))


@pytest.mark.parametrize("how", ["read_only", "dropped"])
async def test_reminders_still_sent_when_read_only_and_when_notices_dropped(
    tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
    monkeypatch: pytest.MonkeyPatch,
    how: str,
) -> None:
    tenant = tenants[0]
    _, clock_id = await running_clock(owner_engine, store, tenant)
    await licence_for(tenant, "dropped" if how == "dropped" else "active")
    if how == "read_only":
        monkeypatch.setattr(state, "now", lambda: AFTER_GRACE)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "update reminder_steps set send_at = now() - interval '1 minute' "
                "where clock_id = :c and step = 'd14' and status = 'pending'"
            ),
            {"c": clock_id},
        )
    mailer = MemoryMailer()
    owner = DirectoryUser(OWNER, "Omar Owner", "owner@tenant.test", frozenset({"project_user"}))
    ctx = WorkerContext(
        store=store,
        backends=FixedBackends(NoModelBackend()),
        directory=FakeDirectory({tenant: [owner]}),
        mailer=mailer,
    )

    await run_worker(ctx, once=True)

    assert any("20.2.1 Duty 20.2.1" in mail.subject for mail in mailer.sent)
    async with owner_engine.connect() as conn:
        step = (
            await conn.execute(
                text("select status from reminder_steps where clock_id = :c and step = 'd14'"),
                {"c": clock_id},
            )
        ).scalar_one()
    assert step == "sent"


async def test_latest_job_failed_treats_a_skipped_job_as_finished(
    tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    """A row left running whose job was skipped is shown failed, so a new draft is not blocked."""
    tenant = tenants[0]
    ref_id = uuid.uuid4()
    job_id = await queue_job(tenant, "draft_letter", ref_id)
    async with tenant_session(tenant) as session:
        assert not await latest_job_failed(session, "draft_letter", ref_id)  # queued
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update jobs set status = 'skipped', skip_reason = 'x' where id = :id"),
            {"id": job_id},
        )
    async with tenant_session(tenant) as session:
        assert await latest_job_failed(session, "draft_letter", ref_id)
