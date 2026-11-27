"""The Unifier business-process import through upload and the worker."""

import dataclasses
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import tenant_session
from app.documents.storage import ObjectStore
from app.pmo import runner, unifier
from app.pmo.report import ReportBuilder
from app.pmo.runner import ImportAbandoned, ImportContext
from app.pmo.sources.mapping import MappingProposal, SavedMapping, resolve_mapping
from app.pmo.sources.profiles import get_profile
from app.pmo.sources.tabular import open_tabular
from app.worker import queue
from app.worker.handlers import WorkerContext
from app.worker.queue import ClaimedJob
from evals.pmo.synth import SynthRecord, unifier_export, unifier_records
from tests.pmo.conftest import bearer, drain_jobs, own_tenants, seed_project, token, upload
from tests.pmo.test_mail_import import rows, shown

CM = "contracts_manager"
ALICE = "alice"
BP = "Change Order"


async def run_unifier_import(
    client: httpx.AsyncClient,
    ctx: WorkerContext,
    tenant: uuid.UUID,
    project: uuid.UUID,
    path: Path,
    **options: Any,
) -> dict[str, Any]:
    """Upload, run the worker, confirm the column mapping when asked for it, return the import."""
    options = {"bp_type": BP, "bp_category": "change_order"} | options
    response = await upload(
        client, token(tenant, CM, sub=ALICE), project, "unifier", path, **options
    )
    assert response.status_code == 202, response.text
    import_id = str(response.json()["import_id"])
    await drain_jobs(ctx)
    body = await shown(client, tenant, import_id)
    if body["status"] == "needs_mapping":
        put = await client.put(
            f"/pmo/imports/{import_id}/mapping",
            headers=bearer(tenant, CM, sub=ALICE),
            json={"mapping": body["mapping_proposal"]["mapping"], "value_maps": {}},
        )
        assert put.status_code == 200, put.text
        await drain_jobs(ctx)
        body = await shown(client, tenant, import_id)
    return body


async def record_rows(
    owner_engine: AsyncEngine, project: uuid.UUID, bp_type: str | None = None
) -> dict[str, Any]:
    found = await rows(
        owner_engine,
        "select * from unifier_records where project_id = :p "
        "and (cast(:b as text) is null or bp_type = :b) order by record_number",
        p=project,
        b=bp_type,
    )
    return {r.record_number: r for r in found}


def with_records(
    records: tuple[SynthRecord, ...], **changes: dict[int, Any]
) -> tuple[SynthRecord, ...]:
    """A copy where record ``i`` (1-based) takes ``changes[field][i]``."""
    out = list(records)
    for field, by_index in changes.items():
        for index, value in by_index.items():
            out[index - 1] = dataclasses.replace(out[index - 1], **{field: value})
    return tuple(out)


async def test_bp_import_counts_amounts_decimal(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    records = unifier_records(12)
    path = unifier_export(tmp_path / "bp.csv", records)

    done = await run_unifier_import(client, worker_ctx, tenant, project, path)

    assert done["status"] == "done", done
    assert done["report"]["counts"] == {
        "imported": 12,
        "updated": 0,
        "unchanged": 0,
        "skipped": 0,
        "unmapped": 0,
    }
    assert done["finished_at"] is not None
    assert done["result_ref"] is None
    stored = await record_rows(owner_engine, project)
    assert len(stored) == 12
    for record in records:
        row = stored[record.record_number]
        assert row.amount == record.amount  # cents survive: a decimal, never a float
        assert isinstance(row.amount, Decimal)
        assert row.approved_amount == record.approved_amount
        assert (row.bp_type, row.category, row.currency) == (BP, "change_order", "SAR")
        assert (row.title, row.status_raw, row.cost_code) == (
            record.title,
            record.status,
            record.cost_code,
        )
        assert (row.created_on, row.due_on) == (record.created_on, record.due_on)
        assert row.references == list(record.references)
        assert row.aconex_mail_ref == record.aconex_mail_ref
    assert sum(r.amount for r in stored.values()) == sum(r.amount for r in records)
    assert stored["CO-003"].aconex_mail_ref == "PRJ-COR-0008"
    assert stored["CO-004"].references == ["CO-REF-4", "DWG-4"]


async def test_bp_import_xlsx_and_default_category(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    path = unifier_export(tmp_path / "bp.xlsx", unifier_records(5), fmt="xlsx")

    done = await run_unifier_import(
        client, worker_ctx, tenant, project, path, bp_type="Site Memo", bp_category=""
    )

    assert done["status"] == "done", done
    stored = await record_rows(owner_engine, project)
    assert len(stored) == 5
    assert {r.category for r in stored.values()} == {"other"}  # bp_category defaults to other
    assert {r.bp_type for r in stored.values()} == {"Site Memo"}


async def test_reimport_updates_status(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    first = await run_unifier_import(
        client,
        worker_ctx,
        tenant,
        project,
        unifier_export(tmp_path / "a.csv", unifier_records(6)),
    )
    before = await record_rows(owner_engine, project)

    # records 2 and 3 change (status, amount), record 7 is new, the other four stay as they were
    changed = with_records(
        unifier_records(7),
        status={2: "Closed", 3: "Void"},
        amount={3: Decimal("1.25")},
    )
    second = await run_unifier_import(
        client, worker_ctx, tenant, project, unifier_export(tmp_path / "b.csv", changed)
    )

    assert second["status"] == "done", second
    assert second["report"]["counts"] == {
        "imported": 1,
        "updated": 2,
        "unchanged": 4,
        "skipped": 0,
        "unmapped": 0,
    }
    after = await record_rows(owner_engine, project)
    assert len(after) == 7
    assert after["CO-002"].status_raw == "Closed"
    assert after["CO-003"].amount == Decimal("1.25")
    assert after["CO-002"].id == before["CO-002"].id
    assert after["CO-002"].first_import_id == uuid.UUID(first["id"])
    assert after["CO-002"].last_import_id == uuid.UUID(second["id"])
    assert after["CO-001"].last_import_id == uuid.UUID(first["id"])  # unchanged: not touched
    assert after["CO-007"].first_import_id == uuid.UUID(second["id"])


async def test_same_number_different_bp_type_are_two_records(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    records = unifier_records(3)
    await run_unifier_import(
        client, worker_ctx, tenant, project, unifier_export(tmp_path / "a.csv", records)
    )
    other = unifier_export(
        tmp_path / "b.csv", with_records(records, title={1: "A variation, not a change order"})
    )

    done = await run_unifier_import(
        client, worker_ctx, tenant, project, other, bp_type="Variation", bp_category="variation"
    )

    assert done["report"]["counts"]["imported"] == 3
    assert done["report"]["counts"]["updated"] == 0
    found = await rows(
        owner_engine,
        "select bp_type, category, count(*) as n from unifier_records where project_id = :p "
        "group by bp_type, category order by bp_type",
        p=project,
    )
    assert [(r.bp_type, r.category, r.n) for r in found] == [
        ("Change Order", "change_order", 3),
        ("Variation", "variation", 3),
    ]
    one = (await record_rows(owner_engine, project, BP))["CO-001"]
    assert one.title.startswith("CO 1")  # the other type's file did not touch it


async def test_bp_type_required_422(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    path = unifier_export(tmp_path / "bp.csv", unifier_records(2))
    bearer_token = token(tenant, CM, sub=ALICE)

    async def post(**options: Any) -> httpx.Response:
        return await upload(client, bearer_token, project, "unifier", path, **options)

    missing = await post()
    assert missing.status_code == 422
    assert missing.json()["code"] == "bp_type_required"
    assert "detail" in missing.json()
    blank = await post(bp_type="   ")
    assert (blank.status_code, blank.json()["code"]) == (422, "bp_type_required")
    too_long = await post(bp_type="x" * 101)
    assert (too_long.status_code, too_long.json()["code"]) == (422, "invalid_option")
    bad_category = await post(bp_type=BP, bp_category="invoice")
    assert (bad_category.status_code, bad_category.json()["code"]) == (422, "invalid_option")
    longest = await post(bp_type="y" * 100)
    assert longest.status_code == 202

    count = await rows(
        owner_engine, "select count(*) as n from pmo_imports where project_id = :p", p=project
    )
    assert count[0].n == 1  # only the accepted one was created, nothing stored for the others


async def test_rows_that_cannot_be_read_are_skipped_and_counted(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    path = unifier_export(
        tmp_path / "bp.csv",
        unifier_records(3),
        extra_rows=[
            ["", "No number", "Draft", "2025-03-01", "", "10.00", "", "SAR", "", "", ""],
            ["co-001", "Repeated", "Draft", "2025-03-01", "", "10.00", "", "SAR", "", "", ""],
            ["CO-100", "Bad amount", "Draft", "2025-03-01", "", "ten", "", "SAR", "", "", ""],
            ["CO-101", "Bad date", "Draft", "not a date", "", "10.00", "", "SAR", "", "", ""],
            [
                "CO-102",
                "Too big",
                "Draft",
                "2025-03-01",
                "",
                "99999999999999999",
                "",
                "",
                "",
                "",
                "",
            ],
            ["CO-103", "x" * 40_000, "Draft", "2025-03-01", "", "10.00", "", "SAR", "", "", ""],
            [" co-104 ", "Kept", "Draft", "2025-03-01", "", "1.23456", "", "sar", "", " ; ", ""],
        ],
    )

    done = await run_unifier_import(client, worker_ctx, tenant, project, path)

    assert done["status"] == "done", done
    report = done["report"]
    assert report["counts"]["imported"] == 4
    assert report["counts"]["skipped"] == 6
    assert report["skipped_by_reason"] == {
        "missing_required": 1,
        "duplicate_in_file": 1,
        "bad_amount": 2,
        "bad_date": 1,
        "cell_too_long": 1,
    }
    stored = await record_rows(owner_engine, project)
    assert set(stored) == {"CO-001", "CO-002", "CO-003", "CO-104"}  # numbers are normalised
    assert stored["CO-104"].amount == Decimal("1.2346")  # numeric(20,4)
    assert stored["CO-104"].currency == "SAR"
    assert stored["CO-104"].references == []  # blanks are not values

    # the same file again changes nothing: the rounded amount compares equal to the stored one
    again = unifier_export(
        tmp_path / "again.csv",
        unifier_records(3),
        extra_rows=[
            [" co-104 ", "Kept", "Draft", "2025-03-01", "", "1.23456", "", "sar", "", " ; ", ""]
        ],
    )
    second = await run_unifier_import(client, worker_ctx, tenant, project, again)
    assert second["report"]["counts"]["unchanged"] == 4
    assert second["report"]["counts"]["updated"] == 0


async def test_unmapped_columns_ask_for_a_mapping_and_the_requeue_clears_the_report(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    path = tmp_path / "odd.csv"
    path.write_text("Ref,Title,Status\nCO-1,One,Draft\nCO-2,Two,Approved\n", encoding="utf-8")
    response = await upload(
        client, token(tenant, CM, sub=ALICE), project, "unifier", path, bp_type=BP
    )
    await drain_jobs(worker_ctx)
    import_id = str(response.json()["import_id"])
    waiting = await shown(client, tenant, import_id)
    assert waiting["status"] == "needs_mapping"
    assert waiting["report"] is not None  # what the run had counted when it stopped
    assert waiting["mapping_proposal"]["sample_rows"]  # the file's own rows
    as_viewer = await shown(client, tenant, import_id, "viewer")
    assert (as_viewer["status"], as_viewer["mapping_proposal"]) == ("needs_mapping", None)
    assert "CO-2" not in str(as_viewer)

    put = await client.put(
        f"/pmo/imports/{import_id}/mapping",
        headers=bearer(tenant, CM, sub=ALICE),
        json={"mapping": {**waiting["mapping_proposal"]["mapping"], "record_number": "Ref"}},
    )
    assert put.status_code == 200, put.text
    queued = await shown(client, tenant, import_id)
    assert (queued["status"], queued["report"]) == ("queued", None)

    await drain_jobs(worker_ctx)
    done = await shown(client, tenant, import_id)
    assert done["status"] == "done", done
    assert done["report"]["counts"]["imported"] == 2
    assert set(await record_rows(owner_engine, project, BP)) == {"CO-1", "CO-2"}


async def test_profile_of_another_system_fails_the_import(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    path = unifier_export(tmp_path / "bp.csv", unifier_records(2))

    done = await run_unifier_import(
        client, worker_ctx, tenant, project, path, profile_key="sap_cji3_actuals"
    )

    assert (done["status"], done["error_code"]) == ("failed", "profile_wrong_system")


async def test_import_is_done_before_the_runner_stores_the_outcome(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A crash after the load transaction committed cannot fail a good import."""
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    await run_unifier_import(  # the first file settles the column mapping
        client, worker_ctx, tenant, project, unifier_export(tmp_path / "a.csv", unifier_records(3))
    )

    async def crash(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("worker died after the commit")

    monkeypatch.setattr(runner, "_store_outcome", crash)
    other = unifier_export(tmp_path / "b.csv", unifier_records(5, prefix="VO"))
    response = await upload(
        client, token(tenant, CM), project, "unifier", other, bp_type="Variation"
    )
    import_id = str(response.json()["import_id"])
    await drain_jobs(worker_ctx)

    body = await shown(client, tenant, import_id)
    assert body["status"] == "done"
    assert body["report"]["counts"]["imported"] == 5
    assert body["finished_at"] is not None


async def test_failure_rolls_the_load_back_and_the_retry_counts_like_a_clean_run(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    await run_unifier_import(
        client, worker_ctx, tenant, project, unifier_export(tmp_path / "a.csv", unifier_records(3))
    )
    real = runner.commit_point
    calls = 0

    async def dying(*args: Any, **kwargs: Any) -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("worker died before the commit")
        await real(*args, **kwargs)

    monkeypatch.setattr("app.pmo.unifier.commit_point", dying)
    other = unifier_export(tmp_path / "b.csv", unifier_records(12, prefix="VO"))
    response = await upload(
        client, token(tenant, CM), project, "unifier", other, bp_type="Variation"
    )
    import_id = str(response.json()["import_id"])
    await drain_jobs(worker_ctx)
    assert (await shown(client, tenant, import_id))["status"] == "parsing"
    assert len(await record_rows(owner_engine, project, "Variation")) == 0  # nothing committed

    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update jobs set run_after = now() where tenant_id = any(:own)"),
            {"own": own_tenants()},
        )
    await drain_jobs(worker_ctx)

    done = await shown(client, tenant, import_id)
    assert done["status"] == "done", done
    assert done["report"]["counts"]["imported"] == 12
    assert done["report"]["counts"]["updated"] == 0


# --- the load, called directly ---------------------------------------------------------


async def direct_context(
    client: httpx.AsyncClient,
    store: ObjectStore,
    owner_engine: AsyncEngine,
    tenant: uuid.UUID,
    path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    alive: bool = True,
) -> tuple[ImportContext, uuid.UUID]:
    """An import that is ``parsing`` and a context for it, the way the runner builds one."""
    project = await seed_project(tenant)
    response = await upload(
        client, token(tenant, CM, sub=ALICE), project, "unifier", path, bp_type=BP
    )
    import_id = uuid.UUID(response.json()["import_id"])
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update pmo_imports set status = 'parsing' where id = :i"), {"i": import_id}
        )
        await conn.execute(text("delete from jobs where tenant_id = :t"), {"t": tenant})

    async def beat(job: ClaimedJob) -> bool:
        return alive

    monkeypatch.setattr(queue, "heartbeat", beat)
    ictx = ImportContext(
        import_id=import_id,
        tenant_id=tenant,
        project_id=project,
        source_kind="unifier",
        profile_key=None,
        options={"bp_type": BP, "bp_category": "change_order"},
        files={"primary": path},
        report=ReportBuilder(),
        job=ClaimedJob(uuid.uuid4(), tenant, "pmo_import", import_id, 1),
        store=store,
    )
    return ictx, project


async def load_directly(ictx: ImportContext, path: Path, *, end_import: bool) -> None:
    profile = get_profile("unifier_bp")
    assert profile is not None
    with open_tabular(
        path, "csv", known_headers=profile.known_headers(), report=ictx.report
    ) as tab:
        async with tenant_session(ictx.tenant_id) as session:
            proposal = await resolve_mapping(session, ictx, profile, tab)
        assert isinstance(proposal, MappingProposal)
        saved = SavedMapping(profile.key, proposal.mapping, {})
        async with tenant_session(ictx.tenant_id) as session:
            await unifier.load_records(
                session,
                ictx,
                tab.rows,
                profile,
                saved,
                bp_type=BP,
                category="change_order",
                end_import=end_import,
            )


async def test_a_rerun_of_the_same_import_counts_like_a_clean_run(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    store: ObjectStore,
    owner_engine: AsyncEngine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Rows this very import wrote count as imported (or updated), not as unchanged."""
    path = unifier_export(tmp_path / "bp.csv", unifier_records(8))
    ictx, project = await direct_context(
        client, store, owner_engine, pmo_tenants[0], path, monkeypatch
    )
    await load_directly(ictx, path, end_import=False)
    stored = await rows(
        owner_engine, "select status, report from pmo_imports where id = :i", i=ictx.import_id
    )
    assert stored[0].status == "parsing"
    assert stored[0].report["counts"]["imported"] == 8  # the running report is committed with it

    ictx.report = ReportBuilder()  # the retried run starts from nothing
    await load_directly(ictx, path, end_import=True)

    assert ictx.report.to_json()["counts"] == {
        "imported": 8,
        "updated": 0,
        "unchanged": 0,
        "skipped": 0,
        "unmapped": 0,
    }
    done = await rows(
        owner_engine, "select status, report from pmo_imports where id = :i", i=ictx.import_id
    )
    assert (done[0].status, done[0].report["counts"]["imported"]) == ("done", 8)
    assert len(await record_rows(owner_engine, project)) == 8


async def test_a_stale_run_rolls_back_at_its_commit(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    store: ObjectStore,
    owner_engine: AsyncEngine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = unifier_export(tmp_path / "bp.csv", unifier_records(4))
    ictx, project = await direct_context(
        client, store, owner_engine, pmo_tenants[0], path, monkeypatch
    )

    # another run finished the import (or failed it) while this one loaded
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update pmo_imports set status = 'failed' where tenant_id = any(:own)"),
            {"own": own_tenants()},
        )
    with pytest.raises(ImportAbandoned):
        await load_directly(ictx, path, end_import=True)
    assert await record_rows(owner_engine, project) == {}

    # the lease went to another worker
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update pmo_imports set status = 'parsing' where tenant_id = any(:own)"),
            {"own": own_tenants()},
        )

    async def stale(job: ClaimedJob) -> bool:
        return False

    monkeypatch.setattr(queue, "heartbeat", stale)
    with pytest.raises(ImportAbandoned):
        await load_directly(ictx, path, end_import=True)
    assert await record_rows(owner_engine, project) == {}
