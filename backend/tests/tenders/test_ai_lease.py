"""The AI jobs keep their lease (ruling R19): the lease is renewed between and during model
calls; an attempt that lost its job writes nothing; a failed PDF part cancels the others."""

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.ai.fake_backend import FakeBackend
from app.ai.types import AnswerPart, AskRequest, AskResult, ExtractRequest, ExtractResult
from app.documents.storage import ObjectStore
from app.tenders import ai_jobs
from app.worker.main import run_job
from tests.documents.conftest import oidc_patched, store, tenants
from tests.tenders.test_ai_jobs import ai_tenants, ctx, queued_job, run_row
from tests.tenders.test_api import CM, bearer, new_tender, rows
from tests.tenders.test_levelling_api import seed
from tests.tenders.test_pdf_extract import PagedBackend, queue_paged
from tests.tenders.test_submission import client

__all__ = ["ai_tenants", "client", "oidc_patched", "store", "tenants"]

pytestmark = pytest.mark.usefixtures("oidc_patched")


def answered(text_: str) -> AskResult:
    return AskResult("answered", [AnswerPart(text_, [])], "fake-deep", 5, 5, provider="Claude")


async def reclaim(owner_engine: AsyncEngine, run_id: str, *, done: bool = False) -> None:
    """Another worker takes the job (its lease ran out): attempts moves on. With ``done``, that
    other attempt has also finished the run."""
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update jobs set attempts = attempts + 1 where ref_id = :r"), {"r": run_id}
        )
        if done:
            await conn.execute(
                text(
                    "update tender_ai_runs set status = 'done', error_code = null, "
                    'finished_at = now(), result = \'{"en": "theirs"}\'::jsonb where id = :r'
                ),
                {"r": run_id},
            )


class Asking(FakeBackend):
    """Runs ``during`` inside each ask, then answers ``answer``."""

    def __init__(self, during: Callable[[], Awaitable[None]], answer: AskResult) -> None:
        super().__init__()
        self.during, self.answer = during, answer

    async def ask(self, req: AskRequest) -> AskResult:
        self.requests.append(req)
        await self.during()
        return self.answer


async def queue_recommendation(client: httpx.AsyncClient, tenant: uuid.UUID) -> tuple[str, str]:
    tid = await new_tender(client, tenant)
    await seed(tenant, tid)
    cm = bearer(tenant, CM)
    assert (await client.post(f"/tenders/{tid}/levelling/run", headers=cm)).status_code == 200
    queued = await client.post(f"/tenders/{tid}/recommendation", headers=cm)
    assert queued.status_code == 202, queued.text
    return tid, str(queued.json()["id"])


async def test_a_lost_lease_aborts_without_writing(
    client: httpx.AsyncClient,
    ai_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = ai_tenants[0]
    _, run_id = await queue_recommendation(client, tenant)
    job = await queued_job(owner_engine, run_id)
    backend = Asking(lambda: reclaim(owner_engine, run_id), answered("Recommend A."))
    await run_job(job, ctx(store, backend))
    # The English draft came back, but the lease was gone before the Arabic call: no second
    # call, nothing stored, and the run is left to the attempt that holds the job.
    assert len(backend.requests) == 1
    run = await run_row(owner_engine, run_id)
    assert (run.status, run.error_code, run.result, run.finished_at) == (
        "running",
        None,
        None,
        None,
    )
    [job_row] = await rows(
        owner_engine, "select status, attempts from jobs where id = :j", j=job.id
    )
    assert (job_row.status, job_row.attempts) == ("running", 2)  # the stale completion ignored
    events = await rows(
        owner_engine,
        "select 1 from audit_events where tenant_id = :t "
        "and action = 'tender.recommendation_drafted'",
        t=tenant,
    )
    assert events == []


async def test_a_reclaimed_run_does_not_flip_a_done_run_to_failed(
    client: httpx.AsyncClient,
    ai_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = ai_tenants[0]
    _, run_id = await queue_recommendation(client, tenant)
    job = await queued_job(owner_engine, run_id)
    # While this attempt's (refused) call runs, another attempt takes the job and finishes it.
    refused = AskResult("refused", [], "fake-deep", 5, 0)
    backend = Asking(lambda: reclaim(owner_engine, run_id, done=True), refused)
    await run_job(job, ctx(store, backend))
    run = await run_row(owner_engine, run_id)
    assert (run.status, run.error_code, run.result) == ("done", None, {"en": "theirs"})


async def test_a_stale_attempt_cannot_fail_the_run_a_newer_attempt_holds(
    client: httpx.AsyncClient, ai_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    """A ``JobEndedError`` (e.g. ``verify_failed``) from an attempt that lost its job: the
    failure is not written, the run stays with the attempt that holds the job."""
    _, run_id = await queue_recommendation(client, ai_tenants[0])
    job = await queued_job(owner_engine, run_id)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update tender_ai_runs set status = 'running' where id = :r"), {"r": run_id}
        )
    await reclaim(owner_engine, run_id)
    await ai_jobs.mark_failed(job, "verify_failed")
    run = await run_row(owner_engine, run_id)
    assert (run.status, run.error_code, run.finished_at) == ("running", None, None)


async def test_the_attempt_that_holds_the_job_fails_its_run(
    client: httpx.AsyncClient, ai_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    _, run_id = await queue_recommendation(client, ai_tenants[0])
    job = await queued_job(owner_engine, run_id)
    await ai_jobs.mark_failed(job, "verify_failed")
    run = await run_row(owner_engine, run_id)
    assert (run.status, run.error_code) == ("failed", "verify_failed")
    assert run.finished_at is not None


async def test_a_lease_lost_during_a_call_cancels_it(
    client: httpx.AsyncClient,
    ai_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The background renewal notices the reclaim while the parts are still being read."""
    monkeypatch.setattr(ai_jobs, "HEARTBEAT_SECONDS", 0.05)
    tenant = ai_tenants[0]
    _, run_id = await queue_paged(client, owner_engine, store, tenant)
    job = await queued_job(owner_engine, run_id)
    cancelled: list[str] = []

    class Slow(FakeBackend):
        async def extract(self, req: ExtractRequest) -> ExtractResult:
            if not cancelled and len(self.extract_requests) == 0:
                await reclaim(owner_engine, run_id)
            self.extract_requests.append(req)
            try:
                await asyncio.sleep(60)
            except asyncio.CancelledError:
                cancelled.append(req.documents[0].title)
                raise
            raise AssertionError("never answered")

    await asyncio.wait_for(run_job(job, ctx(store, Slow())), timeout=20)
    assert len(cancelled) == ai_jobs._PARALLEL_CALLS
    run = await run_row(owner_engine, run_id)
    assert (run.status, run.error_code) == ("running", None)
    drafts = await rows(
        owner_engine, "select id from bid_extraction_drafts where run_id = :r", r=run_id
    )
    assert drafts == []


async def test_a_failed_part_cancels_its_siblings(
    client: httpx.AsyncClient,
    ai_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = ai_tenants[0]
    _, run_id = await queue_paged(client, owner_engine, store, tenant)
    cancelled: list[str] = []

    class FirstFails(PagedBackend):
        """Part 1 fails at once; the other parts would take a minute."""

        async def extract(self, req: ExtractRequest) -> ExtractResult:
            title = req.documents[0].title
            if "pages 1-" in title:
                return await super().extract(req)
            self.extract_requests.append(req)
            try:
                await asyncio.sleep(60)
            except asyncio.CancelledError:
                cancelled.append(title)
                raise
            raise AssertionError("never answered")

    backend: Any = FirstFails(fail_part=1)
    job = await queued_job(owner_engine, run_id)
    await asyncio.wait_for(run_job(job, ctx(store, backend)), timeout=20)
    assert len(cancelled) == 2  # parts 2 and 3 (32 pages, 15 per part) were in flight
    run = await run_row(owner_engine, run_id)
    assert (run.status, run.error_code) == ("failed", "ai_unavailable")
