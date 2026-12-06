"""The optional AI progress report of a draw: the job, its skip without a provider, the draft-only
rule and the pinned prompt. No real provider: a scripted fake backend answers."""

import hashlib
import json
import uuid
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.ai.fake_backend import FakeBackend
from app.ai.gateway import FixedBackends
from app.ai.types import AnswerPart, AskRequest, AskResult
from app.directory import FakeDirectory
from app.documents.storage import ObjectStore
from app.escrow import prompts
from app.mail import MemoryMailer
from app.worker.handlers import WorkerContext
from app.worker.main import run_job
from app.worker.queue import ClaimedJob
from tests.escrow.helpers import MANAGER, add_certificate, escrow_project, share_stage
from tests.pmo.conftest import bearer

pytestmark = pytest.mark.usefixtures("oidc_patched", "pmo_tenants")

EN = "Demo English report."
AR = "تقرير عربي تجريبي."


class Bilingual(FakeBackend):
    """Answers the report prompt in the language its instructions ask for."""

    async def ask(self, req: AskRequest) -> AskResult:
        self.requests.append(req)
        text_ = AR if "Write Arabic only" in req.instructions else EN
        return AskResult("answered", [AnswerPart(text_, [])], "fake", 5, 7)


async def _draw(
    client: httpx.AsyncClient,
    owner_engine: AsyncEngine,
    store: ObjectStore,
    tenant: uuid.UUID,
) -> tuple[uuid.UUID, str]:
    project, stages = await escrow_project(
        client, owner_engine, store, tenant, [share_stage("Foundations", "20", "40")]
    )
    cert = await add_certificate(client, tenant, project, "25")
    r = await client.post(
        f"/projects/{project}/escrow/draws",
        headers=bearer(tenant, MANAGER),
        json={"stage_id": stages[0]["id"], "requested_amount": "1000", "certificate_ids": [cert]},
    )
    assert r.status_code == 201, r.text
    return project, str(r.json()["id"])


async def _run(
    owner_engine: AsyncEngine, store: ObjectStore, tenant: uuid.UUID, draw: str, backend: Any
) -> dict[str, Any]:
    """Run the draw's queued report job in this process, the way the worker does."""
    async with owner_engine.begin() as conn:
        job_id = (
            await conn.execute(
                text(
                    "update jobs set status = 'running', attempts = 1 "
                    "where kind = 'escrow_report' and ref_id = :r returning id"
                ),
                {"r": uuid.UUID(draw)},
            )
        ).scalar_one()
    job = ClaimedJob(job_id, tenant, "escrow_report", uuid.UUID(draw), 1)
    ctx = WorkerContext(
        store=store,
        backends=FixedBackends(backend),
        directory=FakeDirectory({}),
        mailer=MemoryMailer(),
    )
    await run_job(job, ctx)
    async with owner_engine.connect() as conn:
        row = (
            await conn.execute(
                text("select status, skip_reason from jobs where id = :i"), {"i": job_id}
            )
        ).one()
    return {"status": row.status, "skip_reason": row.skip_reason}


async def _get(client: httpx.AsyncClient, tenant: uuid.UUID, draw: str) -> dict[str, Any]:
    r = await client.get(f"/escrow/draws/{draw}", headers=bearer(tenant, MANAGER))
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


async def test_report_job_fills_text_with_fake_backend(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    _, draw = await _draw(client, owner_engine, store, tenant)
    before = await _get(client, tenant, draw)
    assert (before["report_text_en"], before["report_source"]) == (None, None)

    r = await client.post(f"/escrow/draws/{draw}/report", headers=bearer(tenant, MANAGER))
    assert r.status_code == 202, r.text
    assert uuid.UUID(r.json()["job_id"])

    backend = Bilingual()
    job = await _run(owner_engine, store, tenant, draw, backend)

    assert job["status"] == "done"
    after = await _get(client, tenant, draw)
    assert (after["report_text_en"], after["report_text_ar"], after["report_source"]) == (
        EN,
        AR,
        "ai",
    )
    # facts only: no documents, no file content, no amounts
    assert [q.task for q in backend.requests] == ["escrow_report", "escrow_report"]
    for request in backend.requests:
        assert request.documents == []
        assert "Foundations" in request.question
        assert "Certificate: 25" in request.question
        assert "1000" not in request.question
    assert "Write English only" in backend.requests[0].instructions
    assert "Write Arabic only" in backend.requests[1].instructions

    # an edit of the text keeps the source; submitted draws are locked
    h = bearer(tenant, MANAGER)
    r = await client.patch(f"/escrow/draws/{draw}", headers=h, json={"report_text_en": "Mine."})
    assert r.status_code == 200, r.text
    assert (r.json()["report_text_en"], r.json()["report_source"]) == ("Mine.", "ai")
    r = await client.patch(f"/escrow/draws/{draw}", headers=h, json={})
    assert (r.status_code, r.json()["code"]) == (422, "nothing_to_change")


async def test_report_skipped_without_provider_keeps_template(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    _, draw = await _draw(client, owner_engine, store, tenant)
    r = await client.post(f"/escrow/draws/{draw}/report", headers=bearer(tenant, MANAGER))
    assert r.status_code == 202, r.text

    no_key = AskResult("error", [], "none", 0, 0, error_code="no_ai_key")
    backend = FakeBackend(script={"escrow_report": no_key})
    job = await _run(owner_engine, store, tenant, draw, backend)

    assert job == {"status": "skipped", "skip_reason": "no_ai_key"}
    assert len(backend.requests) == 1  # stopped at the first language
    after = await _get(client, tenant, draw)
    assert (after["report_text_en"], after["report_text_ar"], after["report_source"]) == (
        None,
        None,
        None,
    )
    # the pack still has its template text
    r = await client.get(f"/escrow/draws/{draw}/pack", headers=bearer(tenant, MANAGER))
    assert r.status_code == 200, r.text


async def test_report_refused_on_submitted_draw(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    _, draw = await _draw(client, owner_engine, store, tenant)
    h = bearer(tenant, MANAGER)
    r = await client.patch(f"/escrow/draws/{draw}", headers=h, json={"status": "submitted"})
    assert r.status_code == 200, r.text

    r = await client.post(f"/escrow/draws/{draw}/report", headers=h)
    assert (r.status_code, r.json()["code"]) == (409, "draw_locked")
    r = await client.patch(f"/escrow/draws/{draw}", headers=h, json={"report_text_ar": "x"})
    assert (r.status_code, r.json()["code"]) == (409, "draw_locked")
    async with owner_engine.connect() as conn:
        queued = (
            await conn.execute(
                text("select count(*) from jobs where kind = 'escrow_report' and ref_id = :r"),
                {"r": uuid.UUID(draw)},
            )
        ).scalar_one()
    assert queued == 0


def test_escrow_prompt_hash_pinned() -> None:
    """Changing the report prompt changes what the model is asked: bump the version and record
    the new hash here (it is not part of ``FEATURE_PROMPTS_SHA256``)."""
    assert prompts.ESCROW_REPORT_PROMPT_VERSION == "1"
    texts = json.dumps(
        {"system": prompts.ESCROW_REPORT_SYSTEM, "languages": prompts.LANGUAGE_LINES},
        sort_keys=True,
        ensure_ascii=False,
    )
    found = hashlib.sha256(texts.encode()).hexdigest()
    assert found == "4003dc5772d17783c239634da34f95049c0e93b36dd8cbf6ae77c943f590fa59", found


async def test_report_request_reuses_a_queued_or_running_job(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    """Ruling R26: a second click while the report is being written queues no second paid call."""
    tenant = pmo_tenants[0]
    _, draw = await _draw(client, owner_engine, store, tenant)
    h = bearer(tenant, MANAGER)
    first = await client.post(f"/escrow/draws/{draw}/report", headers=h)
    second = await client.post(f"/escrow/draws/{draw}/report", headers=h)
    assert (first.status_code, second.status_code) == (202, 202)
    assert first.json()["job_id"] == second.json()["job_id"]
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update jobs set status = 'running' where id = :i"),
            {"i": uuid.UUID(first.json()["job_id"])},
        )
    third = await client.post(f"/escrow/draws/{draw}/report", headers=h)
    assert third.json()["job_id"] == first.json()["job_id"]
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update jobs set status = 'done' where id = :i"),
            {"i": uuid.UUID(first.json()["job_id"])},
        )
    fourth = await client.post(f"/escrow/draws/{draw}/report", headers=h)
    assert fourth.status_code == 202
    assert fourth.json()["job_id"] != first.json()["job_id"]
