"""The model step of the proposal job: activity <-> cost element pairs through gateway match()."""

import json
import logging
import uuid
from datetime import datetime
from typing import Any, Literal

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.ai.fake_backend import FakeBackend
from app.ai.gateway import FixedBackends
from app.ai.types import MatchedPair, MatchItem, MatchRequest, MatchResult
from app.ai.unavailable import UnavailableBackend
from app.config import get_settings
from app.db import tenant_session
from app.pmo import links as links_module
from app.pmo.links import proposal_state, propose_links_job, request_proposals
from app.pmo.reasons import MESSAGES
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
    result = MatchResult(status, list(pairs), "fake", 0, 0, code, retryable=status == "error")
    return FakeBackend(match_script={TASK: result})


def ctx_with(worker_ctx: WorkerContext, backend: FakeBackend) -> WorkerContext:
    return WorkerContext(
        store=worker_ctx.store,
        backends=FixedBackends(backend),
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
    element = await seed_element(tenant, project, "CE-9", "Slab concrete")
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
            ("ACT-3", "Pour", "W1"),  # its WBS name shares "slab" with CE-3
            ("ACT-4", "Roof", None),  # shares no key with any element: never sent
        ],
        wbs=[("W1", "L3", "Level 3 slab", None)],
    )
    await seed_element(tenant, project, "A1010", "Earthworks")
    rejected_element = await seed_element(tenant, project, "CE-2", "Formwork")
    free = await seed_element(tenant, project, "CE-3", "Slab concrete")
    await seed_element(tenant, project, "CE-4")  # no name and a code branch no activity has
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
    assert request.left == [MatchItem("ACT-3", "ACT-3 — Pour — Level 3 slab")]
    assert request.right == [MatchItem(str(free), "CE-3 — Slab concrete")]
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
    await seed_element(tenant, project, "CE-2", "Formwork shuttering")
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


@pytest.mark.parametrize(
    "code", ["no_ai_key", "ai_off", "spend_cap_reached", "provider_off", "provider_not_passed"]
)
async def test_company_without_ai_ends_the_job_at_once_with_its_code(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    code: str,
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
    await seed_element(tenant, project, "CE-2", "Formwork shuttering")
    backend = UnavailableBackend(code)
    ctx = WorkerContext(
        store=worker_ctx.store,
        backends=FixedBackends(backend),
        directory=worker_ctx.directory,
        mailer=worker_ctx.mailer,
    )

    await run_job(tenant, project, ctx)  # the first attempt is the last: no retry can help

    async with owner_engine.connect() as conn:
        job = (
            await conn.execute(
                text("select status, attempts, last_error from jobs where ref_id = :p"),
                {"p": project},
            )
        ).one()
    assert (job.status, job.attempts) == ("failed", 1)
    assert code in job.last_error
    # the rule proposals stand
    assert [(r.activity_code, r.basis) for r in await links(tenant, project)] == [
        ("A1010", "code_match")
    ]
    response = await client.get(f"/projects/{project}/pmo/links", headers=bearer(tenant, "viewer"))
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    assert (body["proposing"], body["ai_unavailable"], body["ai_error"]) == (False, True, code)


async def test_transient_failure_has_no_ai_error(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "insert into jobs (tenant_id, kind, ref_id, status, attempts, result) "
                "values (:t, 'pmo_propose_links', :p, 'failed', 5, '{}'::jsonb)"
            ),
            {"t": tenant, "p": project},
        )
    response = await client.get(f"/projects/{project}/pmo/links", headers=bearer(tenant, "viewer"))
    body: dict[str, Any] = response.json()
    assert (body["ai_unavailable"], body["ai_error"]) == (True, None)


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
    retryable: bool = False,
) -> MatchResult:
    return MatchResult(status, list(pairs), "fake", 0, 0, code, retryable=retryable)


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
    # 151 activities that all share "slab" with the one element: two calls, 150 then 1
    await _bulk(
        tenant,
        project,
        [(f"ACT-{n:03}", f"Pour slab {n}") for n in range(151)],
        [("CE-1", "Slab")],
    )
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

    # the skipped chunk is not retried
    assert [(len(r.left), len(r.right)) for r in backend.match_requests] == [(150, 1), (1, 1)]
    assert [j.status for j in await proposal_jobs(owner_engine, project)] == ["done"]
    found = [(r.activity_code, r.basis, r.status) for r in await links(tenant, project)]
    assert found == [("ACT-150", "ai", "proposed")]
    assert f"chunk 1 skipped, {code or status}" in caplog.text


@pytest.mark.parametrize(
    "failure",
    [
        _result("error", "ai_unavailable", retryable=True),
        _result("error", None, retryable=True),
        TimeoutError(),
    ],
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
    await seed_element(tenant, project, "CE-9", "Slab concrete")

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
    await seed_element(tenant, project, "CE-9", "Slab concrete")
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


async def _bulk(
    tenant: uuid.UUID,
    project: uuid.UUID,
    activities: list[tuple[str, str]],
    elements: list[tuple[str, str | None]],
) -> None:
    """One schedule update with ``activities`` (code, name), unless there are none, and the
    ``elements`` (code, name)."""
    if activities:
        await seed_update(
            tenant, project, datetime(2026, 2, 1), [(c, n, None) for c, n in activities]
        )
    async with tenant_session(tenant) as session:
        await session.execute(
            text(
                "insert into cost_elements (tenant_id, project_id, erp_system, code, name) "
                "values (:t, :p, 'sap_s4hana', :c, :n)"
            ),
            [{"t": tenant, "p": project, "c": c, "n": n} for c, n in elements],
        )


async def _element_ids(tenant: uuid.UUID, project: uuid.UUID) -> dict[str, str]:
    async with tenant_session(tenant) as session:
        rows = await session.execute(
            text("select code, id from cost_elements where project_id = :p"), {"p": project}
        )
        return {code: str(id_) for code, id_ in rows.all()}


def _bays(activities: int) -> tuple[list[tuple[str, str]], list[tuple[str, str | None]]]:
    """Activity n shares the word ``BAYnnn`` with exactly three elements, and nothing else."""
    return (
        [(f"ACT-{n:03}", f"Pour bay{n:03} concrete") for n in range(activities)],
        [(f"CE-{n:03}-{k}", f"Bay{n:03}") for n in range(activities) for k in range(3)],
    )


async def test_calls_hold_at_most_150_activities_and_300_elements(
    pmo_tenants: list[uuid.UUID], worker_ctx: WorkerContext
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    await _bulk(tenant, project, *_bays(151))
    backend = FakeBackend()  # no pairs

    await run_job(tenant, project, ctx_with(worker_ctx, backend))

    # 100 activities bring their 300 candidates; the 101st would make 303
    sizes = [(len(r.left), len(r.right)) for r in backend.match_requests]
    assert sizes == [(100, 300), (51, 153)]
    assert {r.task for r in backend.match_requests} == {TASK}
    sent = [i.key for r in backend.match_requests for i in r.right]
    assert len(sent) == len(set(sent)) == 453  # every element once
    async with tenant_session(tenant) as session:
        state = await proposal_state(session, project)
    assert (state.ai_warning, state.ai_pairs_not_sent) == (None, None)


async def test_cross_product_is_never_sent(
    pmo_tenants: list[uuid.UUID], worker_ctx: WorkerContext
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    await seed_update(
        tenant,
        project,
        datetime(2026, 2, 1),
        [
            ("ACT-1", "Pour slab level 3", None),  # a name word: "slab"
            ("ACT-2", "Paint", "W7"),  # a WBS branch: B.07 and element B-07-55
            ("ACT-3", "Landscaping", None),  # shares nothing
            ("ACT-4", "Civil works", None),  # "works" is on too many elements to count
        ],
        wbs=[("W7", "B07", "Finishes package", "B.07")],
    )
    await _bulk(
        tenant,
        project,
        [],
        [
            ("CE-1", "Slab concrete"),
            ("B-07-55", "Decoration"),
            ("CE-9", "Lift installation"),
            *[(f"W-{n:02}", f"Works item{n:02}") for n in range(25)],
        ],
    )
    ids = await _element_ids(tenant, project)
    backend = scripted(
        MatchedPair("ACT-1", ids["CE-1"], "high", "Slab."),
        MatchedPair("ACT-2", ids["B-07-55"], "medium", "Same WBS branch."),
        MatchedPair("ACT-1", ids["B-07-55"], "low", "Sent together, but not a candidate."),
    )

    await run_job(tenant, project, ctx_with(worker_ctx, backend))

    (request,) = backend.match_requests
    assert [i.key for i in request.left] == ["ACT-1", "ACT-2"]
    assert {i.key for i in request.right} == {ids["CE-1"], ids["B-07-55"]}
    found = {(r.activity_code, r.cost_element_id) for r in await links(tenant, project)}
    assert found == {
        ("ACT-1", uuid.UUID(ids["CE-1"])),
        ("ACT-2", uuid.UUID(ids["B-07-55"])),
    }


async def test_budget_stops_the_step_at_exactly_n_calls_and_the_job_is_done(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    budget = get_settings().model_copy(update={"pmo_ai_match_max_calls": 1})
    monkeypatch.setattr(links_module, "get_settings", lambda: budget)
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    await _bulk(tenant, project, *_bays(151))  # unbounded, this would be 2 calls
    backend = FakeBackend()

    with caplog.at_level(logging.WARNING, logger="app.pmo.links"):
        await run_job(tenant, project, ctx_with(worker_ctx, backend))

    assert [(len(r.left), len(r.right)) for r in backend.match_requests] == [(100, 300)]
    assert [j.status for j in await proposal_jobs(owner_engine, project)] == ["done"]
    assert "ai_budget_reached after 1 calls, 153 candidate pairs not sent" in caplog.text
    response = await client.get(f"/projects/{project}/pmo/links", headers=bearer(tenant, "viewer"))
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    assert (body["proposing"], body["ai_unavailable"]) == (False, False)
    assert (body["ai_warning"], body["ai_pairs_not_sent"]) == ("ai_budget_reached", 153)
    assert MESSAGES["ai_budget_reached"].startswith("AI suggestions stopped at the limit")


async def test_zero_budget_sends_nothing_and_rules_still_run(
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    budget = get_settings().model_copy(update={"pmo_ai_match_max_calls": 0})
    monkeypatch.setattr(links_module, "get_settings", lambda: budget)
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    await seed_update(
        tenant,
        project,
        datetime(2026, 2, 1),
        [("A1010", "Excavation", None), ("ACT-1", "Pour slab", None)],
    )
    await seed_element(tenant, project, "A1010", "Earthworks")
    await seed_element(tenant, project, "CE-9", "Slab concrete")
    backend = FakeBackend()

    await run_job(tenant, project, ctx_with(worker_ctx, backend))

    assert backend.match_requests == []
    assert [(r.activity_code, r.basis) for r in await links(tenant, project)] == [
        ("A1010", "code_match")
    ]
    assert [j.status for j in await proposal_jobs(owner_engine, project)] == ["done"]
    async with tenant_session(tenant) as session:
        state = await proposal_state(session, project)
    assert (state.ai_warning, state.ai_pairs_not_sent) == ("ai_budget_reached", 1)


def _budget(monkeypatch: pytest.MonkeyPatch, calls: int) -> None:
    budget = get_settings().model_copy(update={"pmo_ai_match_max_calls": calls})
    monkeypatch.setattr(links_module, "get_settings", lambda: budget)


async def _job_results(owner_engine: AsyncEngine, project: uuid.UUID) -> list[dict[str, Any]]:
    async with owner_engine.connect() as conn:
        rows = await conn.execute(
            text(
                "select result from jobs where kind = 'pmo_propose_links' and ref_id = :p "
                "order by created_at"
            ),
            {"p": project},
        )
        return [r if isinstance(r, dict) else json.loads(r) for (r,) in rows.all()]


async def _slabs(tenant: uuid.UUID, project: uuid.UUID, activities: int) -> None:
    """``activities`` activities ACT-1 ... that all share "slab" with the one element."""
    await _bulk(
        tenant,
        project,
        [(f"ACT-{n}", f"Pour slab {n}") for n in range(1, activities + 1)],
        [("CE-1", "Slab")],
    )


async def test_retry_after_a_transient_error_uses_only_the_remaining_calls(
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _budget(monkeypatch, 2)
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    await _slabs(tenant, project, 151)  # unbounded: (150, 1) then (1, 1)
    backend = SequenceBackend(_result("error", "ai_unavailable", retryable=True), _result("done"))
    ctx = ctx_with(worker_ctx, backend)

    await run_job(tenant, project, ctx)  # attempt 1: the first call fails, the job is requeued
    assert [j.status for j in await proposal_jobs(owner_engine, project)] == ["queued"]
    (first,) = await _job_results(owner_engine, project)
    assert first["calls_used"] == 1 and first["progress"] is None
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update jobs set run_after = now() where ref_id = :p"), {"p": project}
        )
    await drain_jobs(ctx)  # attempt 2: one call left of two, the failed chunk again

    sizes = [(len(r.left), len(r.right)) for r in backend.match_requests]
    assert sizes == [(150, 1), (150, 1)]  # 2 calls in all, never 3
    assert backend.match_requests[0].left == backend.match_requests[1].left
    assert [j.status for j in await proposal_jobs(owner_engine, project)] == ["done"]
    (done,) = await _job_results(owner_engine, project)
    assert (done["calls_used"], done["warning"], done["pairs_not_sent"]) == (
        2,
        "ai_budget_reached",
        1,
    )
    assert done["resume_after"] == backend.match_requests[1].left[-1].key  # the last code sent


async def test_next_job_continues_after_the_resume_point_and_wraps_around(
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(links_module, "MATCH_LEFT_CHUNK", 2)
    _budget(monkeypatch, 1)
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    await _slabs(tenant, project, 5)  # calls of two: [1, 2], [3, 4], [5]
    backend = FakeBackend()  # no pairs: every activity stays a candidate
    ctx = ctx_with(worker_ctx, backend)

    for _ in range(3):
        await run_job(tenant, project, ctx)

    lefts = [[i.key for i in r.left] for r in backend.match_requests]
    assert lefts == [["ACT-1", "ACT-2"], ["ACT-3", "ACT-4"], ["ACT-5", "ACT-1"]]  # wrapped
    results = await _job_results(owner_engine, project)
    assert [r["start_after"] for r in results] == [None, "ACT-2", "ACT-4"]
    assert [r["resume_after"] for r in results] == ["ACT-2", "ACT-4", "ACT-1"]
    assert {r["warning"] for r in results} == {"ai_budget_reached"}

    # with room for the rest of its pass, the next job ends it (after ACT-1, round to ACT-1)
    # and leaves no resume point: the one after starts from the first code again
    _budget(monkeypatch, 40)
    backend.match_requests.clear()
    await run_job(tenant, project, ctx)
    await run_job(tenant, project, ctx)

    lefts = [[i.key for i in r.left] for r in backend.match_requests]
    assert lefts == [
        ["ACT-2", "ACT-3"],
        ["ACT-4", "ACT-5"],
        ["ACT-1"],
        ["ACT-1", "ACT-2"],
        ["ACT-3", "ACT-4"],
        ["ACT-5"],
    ]
    fourth, fifth = (await _job_results(owner_engine, project))[3:]
    assert (fourth["start_after"], fourth["resume_after"], fourth["warning"]) == (
        "ACT-1",
        None,
        None,
    )
    assert fifth["start_after"] is None


async def test_without_the_budget_reached_there_is_no_resume_point(
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(links_module, "MATCH_LEFT_CHUNK", 2)
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    await _slabs(tenant, project, 3)
    backend = FakeBackend()
    ctx = ctx_with(worker_ctx, backend)

    await run_job(tenant, project, ctx)
    await run_job(tenant, project, ctx)

    lefts = [[i.key for i in r.left] for r in backend.match_requests]
    assert lefts == [["ACT-1", "ACT-2"], ["ACT-3"], ["ACT-1", "ACT-2"], ["ACT-3"]]
    first, second = await _job_results(owner_engine, project)
    assert (first["calls_used"], first["resume_after"], first["warning"]) == (2, None, None)
    assert second["start_after"] is None


@pytest.mark.parametrize(
    ("code", "ai_error"),
    [
        ("provider_off", "provider_off"),
        ("provider_not_passed", "provider_not_passed"),
        # not flagged retryable (a refused provider address, say): every chunk would fail alike
        ("ai_unavailable", None),
        (None, None),
    ],
)
async def test_permanent_refusal_stops_the_run_at_the_first_chunk(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    code: str | None,
    ai_error: str | None,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    # 151 activities that all share "slab" with the one element: two calls, 150 then 1
    await _slabs(tenant, project, 151)
    backend = SequenceBackend(_result("error", code), _result("done"))

    await run_job(tenant, project, ctx_with(worker_ctx, backend))

    # the second chunk is never sent, and the job is not retried
    assert [(len(r.left), len(r.right)) for r in backend.match_requests] == [(150, 1)]
    async with owner_engine.connect() as conn:
        job = (
            await conn.execute(
                text("select status, attempts, last_error from jobs where ref_id = :p"),
                {"p": project},
            )
        ).one()
    assert (job.status, job.attempts) == ("failed", 1)
    assert (code or "ai_unavailable") in job.last_error
    response = await client.get(f"/projects/{project}/pmo/links", headers=bearer(tenant, "viewer"))
    body: dict[str, Any] = response.json()
    assert (body["proposing"], body["ai_unavailable"], body["ai_error"]) == (False, True, ai_error)
