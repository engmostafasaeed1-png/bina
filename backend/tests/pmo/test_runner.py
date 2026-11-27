"""The import job: states, report, retry policy, interrupted imports, heartbeat, licence skip."""

import dataclasses
import io
import os
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.documents.storage import ObjectStore
from app.pmo.runner import (
    IMPORTERS,
    ImportAbandoned,
    ImportContext,
    ImportOutcome,
    ImportRefused,
    run_import,
)
from app.worker import queue
from app.worker.handlers import HANDLERS, ON_SKIP, WorkerContext
from app.worker.queue import ClaimedJob, claim, heartbeat
from tests.pmo.conftest import (
    bearer,
    drain_jobs,
    own_tenants,
    seed_project,
    token,
    upload,
    xer_bytes,
)

CM = "contracts_manager"
RESULT_REF = uuid.UUID(int=77)


async def rows(owner_engine: AsyncEngine, sql: str, **params: Any) -> list[Any]:
    async with owner_engine.connect() as conn:
        return list((await conn.execute(text(sql), params)).all())


async def queue_import(
    client: httpx.AsyncClient, tenant: uuid.UUID, tmp_path: Path, kind: str = "p6_xer"
) -> tuple[uuid.UUID, uuid.UUID]:
    """Upload one XER through the API; return (project id, import id)."""
    project = await seed_project(tenant)
    path = tmp_path / f"{uuid.uuid4().hex}.xer"
    path.write_bytes(xer_bytes())
    response = await upload(client, token(tenant, CM), project, kind, path)
    assert response.status_code == 202, response.text
    return project, uuid.UUID(response.json()["import_id"])


async def show(
    client: httpx.AsyncClient, tenant: uuid.UUID, import_id: uuid.UUID, role: str = "project_user"
) -> Any:
    response = await client.get(f"/pmo/imports/{import_id}", headers=bearer(tenant, role))
    assert response.status_code == 200, response.text
    return response.json()


class Reporting:
    """A test importer: reads the downloaded file, fills the report, says it is done."""

    def __init__(self) -> None:
        self.seen: dict[str, bytes] = {}
        self.paths: list[Path] = []
        self.context: ImportContext | None = None

    async def run(self, ictx: ImportContext) -> ImportOutcome:
        self.context = ictx
        for role, path in ictx.files.items():
            self.seen[role] = path.read_bytes()
            self.paths.append(path)
        ictx.report.imported(3)
        ictx.report.unchanged(1)
        ictx.report.skip(7, "bad_date", "start")
        ictx.report.warn("decoded_cp1256")
        return ImportOutcome("done", result_ref=RESULT_REF)


class Mapping:
    async def run(self, ictx: ImportContext) -> ImportOutcome:
        return ImportOutcome("needs_mapping", mapping_proposal={"columns": ["a", "b"]})


class Refusing:
    def __init__(self, detail: dict[str, Any] | None = None) -> None:
        self.detail = detail
        self.calls = 0

    async def run(self, ictx: ImportContext) -> ImportOutcome:
        self.calls += 1
        raise ImportRefused("choose_p6_project", self.detail)


class Exploding:
    def __init__(self) -> None:
        self.calls = 0

    async def run(self, ictx: ImportContext) -> ImportOutcome:
        self.calls += 1
        raise RuntimeError("secret text from the file")


def test_pmo_import_job_is_registered() -> None:
    assert "pmo_import" in HANDLERS
    assert "pmo_import" in ON_SKIP


async def test_runner_done_stores_report(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    importer = Reporting()
    monkeypatch.setitem(IMPORTERS, "p6_xer", importer)
    tenant = pmo_tenants[0]
    _, import_id = await queue_import(client, tenant, tmp_path)

    loops = await drain_jobs(worker_ctx)

    assert loops == 1
    body = await show(client, tenant, import_id)
    assert (body["status"], body["error_code"]) == ("done", None)
    assert body["result_ref"] == str(RESULT_REF)
    assert body["finished_at"] is not None
    assert body["report"]["counts"] == {
        "imported": 3,
        "updated": 0,
        "unchanged": 1,
        "skipped": 1,
        "unmapped": 0,
    }
    assert body["report"]["skipped_by_reason"] == {"bad_date": 1}
    assert body["report"]["skipped_rows"] == [{"row": 7, "code": "bad_date", "detail": "start"}]
    assert body["report"]["warnings"] == ["decoded_cp1256"]
    assert body["files"][0]["active"] is True
    assert importer.seen["primary"].startswith(b"ERMHDR")  # the file was downloaded for it
    assert importer.paths and not any(p.exists() for p in importer.paths)  # temp dir removed
    [job] = await rows(
        owner_engine,
        "select status, attempts from jobs where tenant_id = any(:own)",
        own=own_tenants(),
    )
    assert (job.status, job.attempts) == ("done", 1)
    listing = await client.get(
        f"/projects/{body['project_id']}/pmo/imports", headers=bearer(tenant, "viewer")
    )
    assert listing.json()[0]["counts"]["imported"] == 3


async def test_runner_context_carries_the_import(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    importer = Reporting()
    monkeypatch.setitem(IMPORTERS, "p6_xer", importer)
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    path = tmp_path / "a.xer"
    path.write_bytes(xer_bytes())
    created = await upload(
        client, token(tenant, CM), project, "p6_xer", path, profile_key="p6", is_baseline="true"
    )

    await drain_jobs(worker_ctx)

    ictx = importer.context
    assert ictx is not None
    assert ictx.import_id == uuid.UUID(created.json()["import_id"])
    assert (ictx.tenant_id, ictx.project_id, ictx.source_kind) == (tenant, project, "p6_xer")
    assert ictx.profile_key == "p6"
    assert ictx.options["is_baseline"] is True
    assert set(ictx.files) == {"primary"}


async def test_runner_needs_mapping_keeps_files_active(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(IMPORTERS, "p6_xer", Mapping())
    tenant = pmo_tenants[0]
    _, import_id = await queue_import(client, tenant, tmp_path)

    await drain_jobs(worker_ctx)

    body = await show(client, tenant, import_id)
    assert body["status"] == "needs_mapping"
    assert body["mapping_proposal"] == {"columns": ["a", "b"]}
    assert body["finished_at"] is not None
    # only a reader who may upload (and so confirm the mapping) gets the proposal
    as_viewer = await show(client, tenant, import_id, "viewer")
    assert as_viewer["mapping_proposal"] is None
    assert {k: v for k, v in as_viewer.items() if k != "mapping_proposal"} == {
        k: v for k, v in body.items() if k != "mapping_proposal"
    }
    assert body["files"][0]["active"] is True


async def test_import_refused_fails_at_once_without_retry(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    importer = Refusing({"codes": ["P1", "P2"]})
    monkeypatch.setitem(IMPORTERS, "p6_xer", importer)
    tenant = pmo_tenants[0]
    _, import_id = await queue_import(client, tenant, tmp_path)

    loops = await drain_jobs(worker_ctx)

    assert (loops, importer.calls) == (1, 1)
    body = await show(client, tenant, import_id)
    assert (body["status"], body["error_code"]) == ("failed", "choose_p6_project")
    assert body["finished_at"] is not None
    assert body["report"]["error_detail"] == {"codes": ["P1", "P2"]}
    assert [f["active"] for f in body["files"]] == [False]
    [job] = await rows(
        owner_engine,
        "select status, attempts from jobs where tenant_id = any(:own)",
        own=own_tenants(),
    )
    assert (job.status, job.attempts) == ("done", 1)  # completed, never retried


async def test_unexpected_error_retried_then_internal_error_and_files_inactive(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    importer = Exploding()
    monkeypatch.setitem(IMPORTERS, "p6_xer", importer)
    tenant = pmo_tenants[0]
    _, import_id = await queue_import(client, tenant, tmp_path)

    for attempt in range(1, 5):
        await drain_jobs(worker_ctx)
        [job] = await rows(
            owner_engine,
            "select status, attempts, last_error from jobs where tenant_id = any(:own)",
            own=own_tenants(),
        )
        assert (job.status, job.attempts) == ("queued", attempt)  # backing off, to be retried
        assert "RuntimeError" in job.last_error
        body = await show(client, tenant, import_id)
        assert (body["status"], body["error_code"]) == ("parsing", None)
        assert [f["active"] for f in body["files"]] == [True]
        async with owner_engine.begin() as conn:
            await conn.execute(
                text("update jobs set run_after = now() where tenant_id = any(:own)"),
                {"own": own_tenants()},
            )

    await drain_jobs(worker_ctx)  # the fifth and last attempt

    assert importer.calls == 5
    [job] = await rows(
        owner_engine,
        "select status, attempts from jobs where tenant_id = any(:own)",
        own=own_tenants(),
    )
    assert (job.status, job.attempts) == ("failed", 5)
    body = await show(client, tenant, import_id)
    assert (body["status"], body["error_code"]) == ("failed", "internal_error")
    assert "secret text" not in str(body)  # exception text never reaches the user
    assert [f["active"] for f in body["files"]] == [False]


async def test_missing_importer_fails_at_once(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delitem(IMPORTERS, "p6_xer", raising=False)
    tenant = pmo_tenants[0]
    _, import_id = await queue_import(client, tenant, tmp_path)

    await drain_jobs(worker_ctx)

    body = await show(client, tenant, import_id)
    assert (body["status"], body["error_code"]) == ("failed", "internal_error")


async def test_dead_job_shows_interrupted(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    _, import_id = await queue_import(client, tenant, tmp_path)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update pmo_imports set status = 'parsing' where tenant_id = any(:own)"),
            {"own": own_tenants()},
        )
    alive = await show(client, tenant, import_id)

    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update jobs set status = 'running' where tenant_id = any(:own)"),
            {"own": own_tenants()},
        )
    running = await show(client, tenant, import_id)
    async with owner_engine.begin() as conn:  # the worker died on its last attempt
        await conn.execute(
            text("update jobs set status = 'failed' where tenant_id = any(:own)"),
            {"own": own_tenants()},
        )
    dead = await show(client, tenant, import_id)
    listing = await client.get(
        f"/projects/{dead['project_id']}/pmo/imports", headers=bearer(tenant, "viewer")
    )

    assert alive["status"] == "parsing"  # the job is still queued: not dead
    assert running["status"] == "parsing"
    assert (dead["status"], dead["error_code"]) == ("failed", "interrupted")
    assert (listing.json()[0]["status"], listing.json()[0]["error_code"]) == (
        "failed",
        "interrupted",
    )


async def test_heartbeat_extends_lease_and_detects_stale_run(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    await queue_import(client, pmo_tenants[0], tmp_path)
    job = await claim(["pmo_import"])
    assert job is not None
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "update jobs set lease_until = now() + interval '1 minute' "
                "where tenant_id = any(:own)"
            ),
            {"own": own_tenants()},
        )

    current = await heartbeat(job)

    [row] = await rows(
        owner_engine,
        "select lease_until > now() + interval '14 minutes' as extended from jobs "
        "where tenant_id = any(:own)",
        own=own_tenants(),
    )
    assert current is True
    assert row.extended is True
    async with owner_engine.begin() as conn:  # the lease ran out and another worker reclaimed it
        await conn.execute(
            text("update jobs set attempts = attempts + 1 where tenant_id = any(:own)"),
            {"own": own_tenants()},
        )
    assert await heartbeat(job) is False


async def test_heartbeat_is_committed_outside_the_callers_transaction(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    """A load transaction can stay open for minutes: the lease update must not wait for it."""
    from app.db import tenant_session

    tenant = pmo_tenants[0]
    await queue_import(client, tenant, tmp_path)
    job = await claim(["pmo_import"])
    assert job is not None
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "update jobs set lease_until = now() + interval '1 minute' "
                "where tenant_id = any(:own)"
            ),
            {"own": own_tenants()},
        )

    async with tenant_session(tenant) as load:  # the open load transaction
        await load.execute(text("select 1"))
        assert await heartbeat(job) is True
        [seen] = await rows(
            owner_engine,
            "select lease_until > now() + interval '14 minutes' as ok from jobs "
            "where tenant_id = any(:own)",
            own=own_tenants(),
        )
        assert seen.ok is True  # visible to others while the load transaction is still open


def make_context(job: ClaimedJob, store: ObjectStore, interval: float) -> ImportContext:
    from app.pmo.report import ReportBuilder

    return ImportContext(
        import_id=job.ref_id,
        tenant_id=job.tenant_id,
        project_id=uuid.uuid4(),
        source_kind="p6_xer",
        profile_key=None,
        options={},
        files={},
        report=ReportBuilder(),
        job=job,
        store=store,
        heartbeat_interval=interval,
    )


async def test_import_context_heartbeat_is_throttled_and_raises_when_stale(
    pmo_tenants: list[uuid.UUID], store: ObjectStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[int] = []
    current = {"value": True}

    async def fake_heartbeat(job: ClaimedJob) -> bool:
        calls.append(1)
        return current["value"]

    monkeypatch.setattr(queue, "heartbeat", fake_heartbeat)
    job = ClaimedJob(uuid.uuid4(), pmo_tenants[0], "pmo_import", uuid.uuid4(), 1)

    patient = make_context(job, store, interval=3600)
    for _ in range(5):
        await patient.heartbeat()  # within the interval: no database call
    assert calls == []
    await patient.heartbeat(force=True)
    assert calls == [1]

    eager = make_context(job, store, interval=0)
    await eager.heartbeat()
    await eager.heartbeat()
    assert len(calls) == 3

    current["value"] = False
    with pytest.raises(ImportAbandoned):
        await eager.heartbeat()
    with pytest.raises(ImportAbandoned):
        await patient.heartbeat(force=True)


async def test_stale_run_stops_without_touching_the_import(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Slow:
        async def run(self, ictx: ImportContext) -> ImportOutcome:
            async with owner_engine.begin() as conn:  # another worker reclaims the job
                await conn.execute(
                    text("update jobs set attempts = attempts + 1 where tenant_id = any(:own)"),
                    {"own": own_tenants()},
                )
            await ictx.heartbeat(force=True)
            raise AssertionError("a stale run must stop at its heartbeat")

    monkeypatch.setitem(IMPORTERS, "p6_xer", Slow())
    tenant = pmo_tenants[0]
    _, import_id = await queue_import(client, tenant, tmp_path)

    await drain_jobs(worker_ctx)

    body = await show(client, tenant, import_id)
    assert body["status"] == "parsing"  # the newer run owns the result
    assert [f["active"] for f in body["files"]] == [True]


async def test_licence_skip_fails_import_and_deactivates_files(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    _, import_id = await queue_import(client, tenant, tmp_path)
    job = await claim(["pmo_import"])
    assert job is not None

    await ON_SKIP["pmo_import"](job, "module_not_licensed")

    body = await show(client, tenant, import_id)
    assert (body["status"], body["error_code"]) == ("failed", "module_not_licensed")
    assert [f["active"] for f in body["files"]] == [False]


async def test_licence_skip_leaves_a_finished_import_alone(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    _, import_id = await queue_import(client, tenant, tmp_path)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update pmo_imports set status = 'done' where tenant_id = any(:own)"),
            {"own": own_tenants()},
        )
    job = await claim(["pmo_import"])
    assert job is not None

    await ON_SKIP["pmo_import"](job, "licence_expired_read_only")

    body = await show(client, tenant, import_id)
    assert (body["status"], body["error_code"]) == ("done", None)
    assert [f["active"] for f in body["files"]] == [True]


async def test_final_failure_marks_only_a_running_import(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FinishedElsewhere:
        async def run(self, ictx: ImportContext) -> ImportOutcome:
            async with owner_engine.begin() as conn:  # another run finished the import meanwhile
                await conn.execute(
                    text("update pmo_imports set status = 'done' where tenant_id = any(:own)"),
                    {"own": own_tenants()},
                )
            raise RuntimeError("late failure")

    monkeypatch.setitem(IMPORTERS, "p6_xer", FinishedElsewhere())
    tenant = pmo_tenants[0]
    _, import_id = await queue_import(client, tenant, tmp_path)
    job = await claim(["pmo_import"])
    assert job is not None

    with pytest.raises(RuntimeError):
        await run_import(dataclasses.replace(job, attempts=5), worker_ctx)

    body = await show(client, tenant, import_id)
    assert (body["status"], body["error_code"]) == ("done", None)  # not rewritten as failed
    assert [f["active"] for f in body["files"]] == [True]


# --- storage: streaming in and out ----------------------------------------------------------


async def test_put_stream_and_download_to_round_trip(store: ObjectStore, tmp_path: Path) -> None:
    key = f"pmo-test/{uuid.uuid4()}"
    data = os.urandom(3_000_000)

    await store.put_stream(key, io.BytesIO(data), "application/octet-stream")
    target = tmp_path / "out.bin"
    await store.download_to(key, target)

    try:
        assert target.read_bytes() == data
        assert await store.get(key) == data
    finally:
        await store.delete(key)


async def test_stale_run_refusal_does_not_fail_the_newer_runs_import(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class RefusesWhenStale:
        async def run(self, ictx: ImportContext) -> ImportOutcome:
            async with owner_engine.begin() as conn:  # another worker reclaims the job
                await conn.execute(
                    text("update jobs set attempts = attempts + 1 where tenant_id = any(:own)"),
                    {"own": own_tenants()},
                )
            raise ImportRefused("no_data_date")

    monkeypatch.setitem(IMPORTERS, "p6_xer", RefusesWhenStale())
    tenant = pmo_tenants[0]
    _, import_id = await queue_import(client, tenant, tmp_path)

    await drain_jobs(worker_ctx)

    body = await show(client, tenant, import_id)
    assert body["status"] == "parsing"
    assert [f["active"] for f in body["files"]] == [True]


async def test_every_failure_leaves_a_report(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    _, import_id = await queue_import(client, tenant, tmp_path)
    job = await claim(["pmo_import"])
    assert job is not None

    await ON_SKIP["pmo_import"](job, "module_not_licensed")

    body = await show(client, tenant, import_id)
    assert body["report"]["counts"]["skipped"] == 0
