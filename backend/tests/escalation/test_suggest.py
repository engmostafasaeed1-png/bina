"""The optional "suggest from contract": the parser, the job with a fake backend, its skip, the
limits of the endpoint, the audit entry and the pinned prompt. No real provider."""

import hashlib
import json
import uuid
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.ai.fake_backend import FakeBackend
from app.ai.gateway import FixedBackends
from app.ai.types import AnswerPart, AskResult
from app.demo.scripted import ESCALATION_SUGGEST_ANSWER
from app.directory import FakeDirectory
from app.documents.storage import ObjectStore
from app.escalation import prompts
from app.escalation.suggest import parse_suggestion
from app.mail import MemoryMailer
from app.worker.handlers import WorkerContext
from app.worker.main import run_job
from app.worker.queue import ClaimedJob
from tests.escalation.conftest import make_project
from tests.escalation.worked import MANAGER, worked_example
from tests.pmo.conftest import bearer

pytestmark = pytest.mark.usefixtures("oidc_patched", "pmo_tenants")

CLAUSE = "Adjustment shall be made on the basis of the formula in clause 70."


def test_parse_suggestion_full() -> None:
    s = parse_suggestion(ESCALATION_SUGGEST_ANSWER)
    assert s is not None
    assert s.fixed_portion == Decimal("0.20")
    assert [(i.description, i.weight) for i in s.items][0] == ("Reinforcing steel", Decimal("0.35"))
    assert len(s.items) == 4
    assert s.weights_sum == Decimal("1.00")
    assert s.base_date_rule == "28 days before the latest date for submission of the Tender"
    assert s.lag_months == 0
    assert s.threshold_pct == Decimal("5")
    assert s.threshold_mode == "excess"
    assert s.cap_pct == Decimal("10")


def test_parse_suggestion_none_fields() -> None:
    s = parse_suggestion(
        "fixed_portion: none\nitem: Cement | 0.5\nthreshold_pct: none\n"
        "threshold_mode: none\ncap_pct: abc\nlag_months: none\nbase_date_rule: none\n"
        "item: Broken | many\nnote: ignored"
    )
    assert s is not None
    assert (s.fixed_portion, s.threshold_pct, s.threshold_mode, s.cap_pct) == (None,) * 4
    assert (s.lag_months, s.base_date_rule, s.weights_sum) == (None, None, None)
    assert [i.description for i in s.items] == ["Cement"]


def test_parse_garbage_is_none() -> None:
    assert parse_suggestion("I could not find a formula in this text.") is None
    assert parse_suggestion("") is None


def test_escalation_prompt_hash_pinned() -> None:
    """Changing the prompt changes what the model is asked: bump the version and record the new
    hash here (it is not part of ``FEATURE_PROMPTS_SHA256``)."""
    assert prompts.ESCALATION_SUGGEST_PROMPT_VERSION == "1"
    texts = json.dumps({"system": prompts.ESCALATION_SUGGEST_SYSTEM}, ensure_ascii=False)
    found = hashlib.sha256(texts.encode()).hexdigest()
    assert found == "9b12ff914344e68965a97daf1f21b40995736da7b16dd67b51658de2a823a94c", found


async def _suggest(
    client: httpx.AsyncClient, tenant: uuid.UUID, project: uuid.UUID, clause: str = CLAUSE
) -> httpx.Response:
    return await client.post(
        f"/projects/{project}/escalation/suggest",
        headers=bearer(tenant, MANAGER),
        json={"clause_text": clause},
    )


async def _run(
    owner_engine: AsyncEngine,
    store: ObjectStore,
    tenant: uuid.UUID,
    job_id: str,
    backend: Any,
) -> dict[str, Any]:
    """Run the queued job in this process, the way the worker does."""
    async with owner_engine.begin() as conn:
        ref = (
            await conn.execute(
                text(
                    "update jobs set status = 'running', attempts = 1 where id = :i "
                    "returning ref_id"
                ),
                {"i": uuid.UUID(job_id)},
            )
        ).scalar_one()
    job = ClaimedJob(uuid.UUID(job_id), tenant, "escalation_suggest", ref, 1)
    ctx = WorkerContext(
        store=store,
        backends=FixedBackends(backend),
        directory=FakeDirectory({}),
        mailer=MemoryMailer(),
    )
    try:
        await run_job(job, ctx)
    except Exception:  # noqa: BLE001  a failing job is recorded by run_job; the test reads it
        pass
    async with owner_engine.connect() as conn:
        row = (
            await conn.execute(
                text("select status, skip_reason, last_error from jobs where id = :i"),
                {"i": uuid.UUID(job_id)},
            )
        ).one()
    return {"status": row.status, "skip_reason": row.skip_reason, "last_error": row.last_error}


async def _view(client: httpx.AsyncClient, tenant: uuid.UUID, project: uuid.UUID) -> dict[str, Any]:
    r = await client.get(f"/projects/{project}/escalation", headers=bearer(tenant, MANAGER))
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


async def _worked(
    client: httpx.AsyncClient,
    owner_engine: AsyncEngine,
    store: ObjectStore,
    tenant: uuid.UUID,
) -> uuid.UUID:
    project = await make_project(owner_engine, store, tenant)
    series = await _series_ids(client, tenant)
    weights = ("0.30", "0.25", "0.15")
    ids = await worked_example(
        client,
        tenant,
        project,
        setup={
            "fixed_portion": "0.30",
            "items": [{"series_id": i, "weight": w} for i, w in zip(series, weights, strict=True)],
        },
    )
    assert ids
    return project


async def _series_ids(client: httpx.AsyncClient, tenant: uuid.UUID) -> list[str]:
    """Series ids in the worked example's order (created by an earlier call, else created)."""
    r = await client.get("/escalation/series", headers=bearer(tenant, MANAGER))
    by_name = {s["name_en"]: s["id"] for s in r.json()}
    for name in ("Steel", "Cement", "Diesel"):
        if name not in by_name:
            c = await client.post(
                "/escalation/series",
                headers=bearer(tenant, MANAGER),
                json={"name_en": name, "name_ar": f"{name}-ar", "country": "SA"},
            )
            by_name[name] = c.json()["id"]
    return [by_name[n] for n in ("Steel", "Cement", "Diesel")]


async def test_job_stores_suggestion_with_fake_backend_and_leaves_formula(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await _worked(client, owner_engine, store, tenant)
    before = await _view(client, tenant, project)
    assert before["contract"]["fixed_portion"] == "0.3000"
    assert before["suggestion"] is None

    r = await _suggest(client, tenant, project)
    assert r.status_code == 202, r.text
    pending = await _view(client, tenant, project)
    assert pending["suggestion"] == {"status": "pending", "suggestion": None, "suggested_at": None}

    backend = FakeBackend(
        script={
            "escalation_suggest": AskResult(
                "answered", [AnswerPart(ESCALATION_SUGGEST_ANSWER, [])], "fake", 5, 7
            )
        }
    )
    job = await _run(owner_engine, store, tenant, r.json()["job_id"], backend)

    assert job["status"] == "done"
    assert [q.task for q in backend.requests] == ["escalation_suggest"]
    assert backend.requests[0].question == CLAUSE
    assert backend.requests[0].documents == []
    after = await _view(client, tenant, project)
    assert after["suggestion"]["status"] == "ready"
    assert after["suggestion"]["suggestion"]["fixed_portion"] == "0.20"
    assert len(after["suggestion"]["suggestion"]["items"]) == 4
    assert after["suggestion"]["suggested_at"] is not None
    # only a suggestion: the saved formula is as it was
    assert after["contract"]["fixed_portion"] == "0.3000"
    assert [i["weight"] for i in after["items"]] == [i["weight"] for i in before["items"]]
    assert after["results"] == before["results"]


async def test_job_skipped_without_provider(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await _worked(client, owner_engine, store, tenant)
    r = await _suggest(client, tenant, project)
    no_key = AskResult("error", [], "none", 0, 0, error_code="no_ai_key")
    job = await _run(
        owner_engine,
        store,
        tenant,
        r.json()["job_id"],
        FakeBackend(script={"escalation_suggest": no_key}),
    )
    assert (job["status"], job["skip_reason"]) == ("skipped", "no_ai_key")
    view = await _view(client, tenant, project)
    assert view["suggestion"]["status"] == "skipped"
    assert view["suggestion"]["suggestion"] is None
    assert view["contract"]["fixed_portion"] == "0.3000"


async def test_unreadable_answer_fails_job_and_changes_nothing(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await _worked(client, owner_engine, store, tenant)
    r = await _suggest(client, tenant, project)
    backend = FakeBackend(
        script={
            "escalation_suggest": AskResult("answered", [AnswerPart("No idea.", [])], "f", 1, 1)
        }
    )
    job = await _run(owner_engine, store, tenant, r.json()["job_id"], backend)
    assert job["status"] == "failed"
    assert "unreadable_answer" in job["last_error"]
    view = await _view(client, tenant, project)
    assert view["suggestion"]["status"] == "failed"
    assert view["contract"]["fixed_portion"] == "0.3000"


async def test_clause_too_long_422(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await _worked(client, owner_engine, store, tenant)
    r = await _suggest(client, tenant, project, "x" * 20_001)
    assert (r.status_code, r.json()["code"]) == (422, "clause_too_long")
    assert (await _suggest(client, tenant, project, "x" * 20_000)).status_code == 202


async def test_suggest_needs_setup_409(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant)
    r = await _suggest(client, tenant, project)
    assert (r.status_code, r.json()["code"]) == (409, "setup_required")


async def test_audit_has_no_clause_text(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await _worked(client, owner_engine, store, tenant)
    secret = "Secret clause wording 12345"
    assert (await _suggest(client, tenant, project, secret)).status_code == 202
    async with owner_engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "select to_jsonb(t)::text as j, data from audit_events t "
                    "where tenant_id = :t and action = 'escalation.suggestion_requested'"
                ),
                {"t": tenant},
            )
        ).all()
        stored = (
            await conn.execute(
                text("select clause_text from escalation_contracts where tenant_id = :t"),
                {"t": tenant},
            )
        ).scalar_one()
    assert len(rows) == 1
    assert secret not in rows[0].j
    assert rows[0].data["chars"] == len(secret)
    assert stored == secret


async def test_suggest_reuses_a_queued_or_running_job(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await _worked(client, owner_engine, store, tenant)
    first = await _suggest(client, tenant, project)
    second = await _suggest(client, tenant, project)
    assert first.json()["job_id"] == second.json()["job_id"]
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update jobs set status = 'running' where id = :i"),
            {"i": uuid.UUID(first.json()["job_id"])},
        )
    assert (await _suggest(client, tenant, project)).json()["job_id"] == first.json()["job_id"]
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update jobs set status = 'done' where id = :i"),
            {"i": uuid.UUID(first.json()["job_id"])},
        )
    fourth = await _suggest(client, tenant, project)
    assert fourth.status_code == 202
    assert fourth.json()["job_id"] != first.json()["job_id"]


async def test_validation_error_does_not_echo_the_clause(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await _worked(client, owner_engine, store, tenant)

    r = await client.post(
        f"/projects/{project}/escalation/suggest",
        headers=bearer(tenant, MANAGER),
        json={"clause": "SECRET CLAUSE TEXT"},
    )

    assert r.status_code == 422
    assert r.json()["code"] == "invalid_request"
    assert "SECRET CLAUSE TEXT" not in r.text
