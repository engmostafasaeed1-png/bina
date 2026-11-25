"""The model step of the proposal job: activity <-> cost element pairs through gateway match()."""

import logging
import uuid
from datetime import datetime
from typing import Any, Literal

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.ai.fake_backend import FakeBackend
from app.ai.types import MatchedPair, MatchItem, MatchRequest, MatchResult
from app.db import tenant_session
from app.pmo.links import propose_links_job, request_proposals
from app.worker import queue
from app.worker.handlers import WorkerContext
from app.worker.queue import MAX_ATTEMPTS
from tests.pmo.conftest import bearer, drain_jobs, seed_project
from tests.pmo.test_link_rules import links, proposal_jobs, seed_element, seed_update

TASK = "pmo_link_match"


def scripted(
    *pairs: MatchedPair, status: Literal["done", "refused", "error"] = "done"
) -> FakeBackend:
    code = "ai_unavailable" if status == "error" else None
    return FakeBackend(match_script={TASK: MatchResult(status, list(pairs), "fake", 0, 0, code)})


def ctx_with(worker_ctx: WorkerContext, backend: FakeBackend) -> WorkerContext:
    return WorkerContext(
        store=worker_ctx.store,
        backend=backend,
        directory=worker_ctx.directory,
        mailer=worker_ctx.mailer,
    )


async def run_job(tenant: uuid.UUID, project: uuid.UUID, ctx: WorkerContext) -> None:
    async with tenant_session(tenant) as session:
        await request_proposals(session, tenant, project)
    await drain_jobs(ctx)


async def test_ai_pairs_stored_proposed_basis_ai(
    pmo_tenants: list[uuid.UUID], worker_ctx: WorkerContext
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    await seed_update(tenant, project, datetime(2026, 2, 1), [("ACT-1", "Pour slab", None)])
    element = await seed_element(tenant, project, "CE-9", "Concrete works")
    backend = scripted(MatchedPair("ACT-1", str(element), "medium", "  " + "x" * 400))

    await run_job(tenant, project, ctx_with(worker_ctx, backend))

    (link,) = await links(tenant, project)
    assert (link.kind, link.activity_code, link.cost_element_id) == (
        "activity_cost_element",
        "ACT-1",
        element,
    )
    assert (link.status, link.basis, link.confidence) == ("proposed", "ai", "medium")
    assert link.reason == "x" * 300
    async with tenant_session(tenant) as session:
        decided = (
            await session.execute(
                text("select decided_at, decided_by from pmo_links where id = :i"), {"i": link.id}
            )
        ).one()
    assert tuple(decided) == (None, None)  # never confirmed automatically


async def test_ai_sees_only_unlinked_items_and_only_codes_names(
    pmo_tenants: list[uuid.UUID], worker_ctx: WorkerContext
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    await seed_update(tenant, project, datetime(2026, 1, 1), [("OLD-1", "Old activity", None)])
    await seed_update(
        tenant,
        project,
        datetime(2026, 2, 1),
        [
            ("A1010", "Excavation", None),  # a rule proposes it (code match)
            ("ACT-2", "Formwork", None),  # a person rejected its pair
            ("ACT-3", "Pour slab", "W1"),
            ("ACT-4", "Roof", None),
        ],
        wbs=[("W1", "L3", "Level 3 slab", None)],
    )
    await seed_element(tenant, project, "A1010", "Earthworks")
    rejected_element = await seed_element(tenant, project, "CE-2", "Shuttering")
    free = await seed_element(tenant, project, "CE-3", "Concrete")
    unnamed = await seed_element(tenant, project, "CE-4")
    async with tenant_session(tenant) as session:
        await session.execute(
            text(
                "insert into pmo_links (tenant_id, project_id, kind, activity_code, "
                "cost_element_id, status, basis, confidence, decided_by, decided_at, "
                "reject_reason) values (:t, :p, 'activity_cost_element', 'ACT-2', :e, "
                "'rejected', 'ai', 'low', 'u', now(), 'wrong')"
            ),
            {"t": tenant, "p": project, "e": rejected_element},
        )
    backend = scripted(
        MatchedPair("ACT-2", str(rejected_element), "high", "again"),  # never sent: dropped
        MatchedPair("ACT-3", str(free), "high", "Slab is concrete."),
    )

    await run_job(tenant, project, ctx_with(worker_ctx, backend))

    (request,) = backend.match_requests
    assert request.task == TASK
    assert request.left == [
        MatchItem("ACT-3", "ACT-3 — Pour slab — Level 3 slab"),
        MatchItem("ACT-4", "ACT-4 — Roof"),
    ]
    assert request.right == [
        MatchItem(str(free), "CE-3 — Concrete"),
        MatchItem(str(unnamed), "CE-4"),
    ]
    assert "contractor" not in request.instructions.lower()  # neutral to the contract role
    found = {(r.activity_code, r.basis, r.status) for r in await links(tenant, project)}
    assert found == {
        ("A1010", "code_match", "proposed"),
        ("ACT-2", "ai", "rejected"),
        ("ACT-3", "ai", "proposed"),
    }


async def _final_attempt(owner_engine: AsyncEngine, project: uuid.UUID) -> None:
    """Make the next run of the project's queued proposal job its last attempt, due now."""
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "update jobs set attempts = :a, run_after = now() "
                "where kind = 'pmo_propose_links' and ref_id = :p and status = 'queued'"
            ),
            {"a": MAX_ATTEMPTS - 1, "p": project},
        )


async def test_ai_failure_keeps_rule_proposals_and_flags_ai_unavailable(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    await seed_update(
        tenant,
        project,
        datetime(2026, 2, 1),
        [("A1010", "Excavation", None), ("ACT-2", "Formwork", None)],
    )
    await seed_element(tenant, project, "A1010", "Earthworks")
    await seed_element(tenant, project, "CE-2", "Shuttering")
    ctx = ctx_with(worker_ctx, scripted(status="error"))

    await run_job(tenant, project, ctx)  # attempt 1 fails: the job is queued again, with backoff

    rules = [(r.activity_code, r.basis) for r in await links(tenant, project)]
    assert rules == [("A1010", "code_match")]  # committed before the model step
    assert [j.status for j in await proposal_jobs(owner_engine, project)] == ["queued"]
    async with owner_engine.connect() as conn:
        error = (
            await conn.execute(
                text("select last_error from jobs where ref_id = :p"), {"p": project}
            )
        ).scalar_one()
    assert "ai_unavailable" in error

    await _final_attempt(owner_engine, project)
    await drain_jobs(ctx)

    assert [j.status for j in await proposal_jobs(owner_engine, project)] == ["failed"]
    assert [(r.activity_code, r.basis) for r in await links(tenant, project)] == rules
    response = await client.get(f"/projects/{project}/pmo/links", headers=bearer(tenant, "viewer"))
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    assert (body["total"], body["proposing"], body["ai_unavailable"]) == (1, False, True)


class SequenceBackend(FakeBackend):
    """Answers the match calls in order with the given results."""

    def __init__(self, *results: MatchResult) -> None:
        super().__init__()
        self._results = list(results)

    async def match(self, req: MatchRequest) -> MatchResult:
        self.match_requests.append(req)
        return self._results.pop(0)


def _result(
    status: Literal["done", "refused", "error"],
    code: str | None = None,
    *pairs: MatchedPair,
) -> MatchResult:
    return MatchResult(status, list(pairs), "fake", 0, 0, code)


@pytest.mark.parametrize(
    ("status", "code"),
    [("refused", None), ("error", "document_too_large"), ("error", "answer_cut_off")],
)
async def test_refused_or_permanent_chunk_skipped_later_chunks_still_proposed(
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    caplog: pytest.LogCaptureFixture,
    status: Literal["refused", "error"],
    code: str | None,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    await _bulk(tenant, project, 151, 1)  # two chunks: activities 0-149, then 150
    async with tenant_session(tenant) as session:
        element = (
            await session.execute(
                text("select id from cost_elements where project_id = :p"), {"p": project}
            )
        ).scalar_one()
    backend = SequenceBackend(
        _result(status, code),
        _result("done", None, MatchedPair("ACT-150", str(element), "low", "Same item.")),
    )

    with caplog.at_level(logging.WARNING, logger="app.pmo.links"):
        await run_job(tenant, project, ctx_with(worker_ctx, backend))

    assert len(backend.match_requests) == 2  # the skipped chunk is not retried
    assert [j.status for j in await proposal_jobs(owner_engine, project)] == ["done"]
    found = [(r.activity_code, r.basis, r.status) for r in await links(tenant, project)]
    assert found == [("ACT-150", "ai", "proposed")]
    assert f"chunk 1 skipped, {code or status}" in caplog.text


@pytest.mark.parametrize(
    "failure",
    [_result("error", "ai_unavailable"), _result("error", None), TimeoutError()],
)
async def test_transient_error_still_raises_ai_unavailable(
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    failure: MatchResult | Exception,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    await seed_update(tenant, project, datetime(2026, 2, 1), [("ACT-1", "Pour slab", None)])
    await seed_element(tenant, project, "CE-9", "Concrete works")

    class Failing(FakeBackend):
        async def match(self, req: MatchRequest) -> MatchResult:
            if isinstance(failure, Exception):
                raise failure
            return failure

    await run_job(tenant, project, ctx_with(worker_ctx, Failing()))

    assert [j.status for j in await proposal_jobs(owner_engine, project)] == ["queued"]
    async with owner_engine.connect() as conn:
        error = (
            await conn.execute(
                text("select last_error from jobs where ref_id = :p"), {"p": project}
            )
        ).scalar_one()
    assert "ai_unavailable" in error
    assert await links(tenant, project) == []


async def test_stale_run_stops_and_leaves_the_job_to_its_new_owner(
    pmo_tenants: list[uuid.UUID], worker_ctx: WorkerContext, owner_engine: AsyncEngine
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    await seed_update(tenant, project, datetime(2026, 2, 1), [("ACT-1", "Pour slab", None)])
    await seed_element(tenant, project, "CE-9", "Concrete works")
    async with tenant_session(tenant) as session:
        await request_proposals(session, tenant, project)
    stale = await queue.claim(["pmo_propose_links"])
    assert stale is not None
    async with owner_engine.begin() as conn:  # the lease runs out; another worker takes it
        await conn.execute(
            text("update jobs set lease_until = now() - interval '1 second' where id = :i"),
            {"i": stale.id},
        )
    owner = await queue.claim(["pmo_propose_links"])
    assert owner is not None and owner.id == stale.id and owner.attempts == 2
    backend = FakeBackend()

    # what the worker does with the stale run: the handler, then complete()
    await propose_links_job(stale, ctx_with(worker_ctx, backend))
    await queue.complete(stale)

    assert backend.match_requests == []  # the heartbeat found the run stale: no model call
    async with owner_engine.connect() as conn:
        row = (
            await conn.execute(
                text("select status, attempts from jobs where id = :i"), {"i": stale.id}
            )
        ).one()
    assert tuple(row) == ("running", 2)  # still the new owner's run, not done or failed
    await queue.complete(owner)


async def _bulk(tenant: uuid.UUID, project: uuid.UUID, activities: int, elements: int) -> None:
    await seed_update(
        tenant,
        project,
        datetime(2026, 2, 1),
        [(f"ACT-{n:03}", f"Task {n}", None) for n in range(activities)],
    )
    async with tenant_session(tenant) as session:
        await session.execute(
            text(
                "insert into cost_elements (tenant_id, project_id, erp_system, code, name) "
                "values (:t, :p, 'sap_s4hana', :c, :n)"
            ),
            [
                {"t": tenant, "p": project, "c": f"CE-{n:03}", "n": f"Item {n}"}
                for n in range(elements)
            ],
        )


async def test_chunking_150_by_300(pmo_tenants: list[uuid.UUID], worker_ctx: WorkerContext) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    await _bulk(tenant, project, 151, 301)
    backend = FakeBackend()  # no pairs

    await run_job(tenant, project, ctx_with(worker_ctx, backend))

    sizes = [(len(r.left), len(r.right)) for r in backend.match_requests]
    assert sizes == [(150, 300), (150, 1), (1, 300), (1, 1)]
    assert {r.task for r in backend.match_requests} == {TASK}
    for left in (0, 2):  # each block of activities meets every element exactly once
        keys = [i.key for r in backend.match_requests[left : left + 2] for i in r.right]
        assert len(keys) == len(set(keys)) == 301
    assert await links(tenant, project) == []
