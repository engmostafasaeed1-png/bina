"""The escrow import: units, buyers' payments and the bank statement through the PMO pipeline,
keeping no buyer personal data."""

import uuid
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import tenant_session
from app.documents.storage import ObjectStore
from app.escrow.models import EscrowAccount
from app.escrow.money import bank_balance, collected_total
from app.escrow.sweep import run_escrow_sweep
from app.worker.handlers import WorkerContext
from tests.escrow.conftest import developer_project
from tests.escrow.helpers import ACCOUNT, MANAGER, escrow_project, share_stage
from tests.licensing.conftest import accept
from tests.pmo.conftest import bearer, drain_jobs, seed_project, token, upload, xer_bytes
from tests.pmo.test_mail_import import shown

pytestmark = pytest.mark.usefixtures("oidc_patched", "pmo_tenants")

UNITS_HEADER = "Unit No,Type,Area,Price,Status,Sale Date,Buyer Ref"
UNITS = [
    "A-101,2BR,120.5,950000,Sold,2026-03-01,B-001",
    "A-102,3BR,160,1250000,Available,,",
    "A-103,2BR,118,900000.50,محجوز,,B-007",
]


def write(tmp_path: Path, name: str, header: str, lines: list[str]) -> Path:
    path = tmp_path / name
    path.write_text("\n".join([header, *lines]) + "\n", encoding="utf-8")
    return path


async def run_import(
    client: httpx.AsyncClient,
    ctx: WorkerContext,
    tenant: uuid.UUID,
    project: uuid.UUID,
    path: Path,
    profile_key: str,
) -> dict[str, Any]:
    """Upload, run the worker, confirm the proposed column mapping when asked, return it."""
    response = await upload(
        client, token(tenant, MANAGER), project, "escrow", path, profile_key=profile_key
    )
    assert response.status_code == 202, response.text
    import_id = str(response.json()["import_id"])
    await drain_jobs(ctx)
    body = await shown(client, tenant, import_id)
    if body["status"] == "needs_mapping":
        put = await client.put(
            f"/pmo/imports/{import_id}/mapping",
            headers=bearer(tenant, MANAGER),
            json={"mapping": body["mapping_proposal"]["mapping"], "value_maps": {}},
        )
        assert put.status_code == 200, put.text
        await drain_jobs(ctx)
        body = await shown(client, tenant, import_id)
    return body


async def account_rows(
    owner_engine: AsyncEngine, table: str, project: uuid.UUID, order: str
) -> list[dict[str, Any]]:
    async with owner_engine.connect() as conn:
        result = await conn.execute(
            text(
                f"select t.* from {table} t join escrow_accounts a on a.id = t.account_id "  # noqa: S608
                f"where a.project_id = :p order by {order}"
            ),
            {"p": project},
        )
        return [dict(r) for r in result.mappings()]


async def developer(
    client: httpx.AsyncClient,
    owner_engine: AsyncEngine,
    store: ObjectStore,
    tenant: uuid.UUID,
) -> uuid.UUID:
    project, _ = await escrow_project(
        client, owner_engine, store, tenant, [share_stage("Foundations", "20", "10")]
    )
    return project


async def test_units_import_and_reimport_updates(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    store: ObjectStore,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await developer(client, owner_engine, store, tenant)

    first = await run_import(
        client,
        worker_ctx,
        tenant,
        project,
        write(tmp_path, "u1.csv", UNITS_HEADER, UNITS),
        "escrow_units",
    )

    assert first["status"] == "done", first
    assert first["report"]["counts"]["imported"] == 3
    units = await account_rows(owner_engine, "escrow_units", project, "unit_ref")
    assert [u["unit_ref"] for u in units] == ["A-101", "A-102", "A-103"]
    assert [u["status"] for u in units] == ["sold", "available", "reserved"]
    assert str(units[0]["price"]) == "950000.0000" and str(units[0]["area_sqm"]) == "120.50"
    assert units[0]["buyer_ref"] == "B-001" and str(units[0]["sale_date"]) == "2026-03-01"

    # The same units again, one price changed and one new unit: the others stay as they were.
    changed = [
        UNITS[0],
        "A-102,3BR,160,1300000,Sold,2026-04-02,B-002",
        UNITS[2],
        "A-104,1BR,70,500000,Available,,",
    ]
    second = await run_import(
        client,
        worker_ctx,
        tenant,
        project,
        write(tmp_path, "u2.csv", UNITS_HEADER, changed),
        "escrow_units",
    )

    assert second["status"] == "done", second
    counts = second["report"]["counts"]
    assert (counts["imported"], counts["updated"], counts["unchanged"]) == (1, 1, 2)
    after = await account_rows(owner_engine, "escrow_units", project, "unit_ref")
    assert len(after) == 4
    by_ref = {u["unit_ref"]: u for u in after}
    assert str(by_ref["A-102"]["price"]) == "1300000.0000" and by_ref["A-102"]["status"] == "sold"
    assert by_ref["A-101"]["id"] == units[0]["id"]  # updated in place, never duplicated


async def trace_of(
    owner_engine: AsyncEngine, tenant: uuid.UUID, project: uuid.UUID, store: ObjectStore
) -> str:
    """Everything the import left: escrow rows, audit data, PMO import rows, stored keys."""
    queries = [
        "select to_jsonb(t)::text from escrow_units t where tenant_id = :t",
        "select to_jsonb(t)::text from escrow_payments t where tenant_id = :t",
        "select to_jsonb(t)::text from escrow_statement_lines t where tenant_id = :t",
        "select to_jsonb(t)::text from audit_events t where tenant_id = :t",
        "select to_jsonb(t)::text from pmo_imports t where tenant_id = :t",
        "select to_jsonb(t)::text from pmo_import_files t where tenant_id = :t",
        "select to_jsonb(t)::text from pmo_mappings t where tenant_id = :t",
        "select to_jsonb(t)::text from jobs t where tenant_id = :t",
    ]
    found: list[str] = []
    async with owner_engine.connect() as conn:
        for q in queries:
            found.extend(str(r[0]) for r in await conn.execute(text(q), {"t": tenant}))
    found.extend(await store.keys(f"{tenant}/pmo/{project}"))
    return "\n".join(found)


async def test_extra_columns_never_stored(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    store: ObjectStore,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await developer(client, owner_engine, store, tenant)
    names = ["Zaid Qahtani-Unique", "Huda Mutairi-Unique"]
    ids = ["1098765432", "2087654321"]
    path = write(
        tmp_path,
        "units-with-personal-data.csv",
        UNITS_HEADER + ",Buyer Name,National ID",
        [f"{UNITS[0]},{names[0]},{ids[0]}", f"{UNITS[1]},{names[1]},{ids[1]}"],
    )
    secrets = [*names, *ids]

    # The first run only proposes the mapping: its sample rows hold the mapped columns only.
    response = await upload(
        client, token(tenant, MANAGER), project, "escrow", path, profile_key="escrow_units"
    )
    assert response.status_code == 202, response.text
    import_id = str(response.json()["import_id"])
    await drain_jobs(worker_ctx)
    proposal = await shown(client, tenant, import_id)
    assert proposal["status"] == "needs_mapping"
    assert "Buyer Name" in proposal["mapping_proposal"]["headers"]  # a column name is not a value
    assert proposal["mapping_proposal"]["mapping"]["buyer_ref"] == "Buyer Ref"
    trace = await trace_of(owner_engine, tenant, project, store)
    assert not [s for s in secrets if s in trace]
    assert not [s for s in secrets if s in str(proposal)]

    put = await client.put(
        f"/pmo/imports/{import_id}/mapping",
        headers=bearer(tenant, MANAGER),
        json={"mapping": proposal["mapping_proposal"]["mapping"], "value_maps": {}},
    )
    assert put.status_code == 200, put.text
    await drain_jobs(worker_ctx)
    final = await shown(client, tenant, import_id)

    assert final["status"] == "done", final
    assert len(await account_rows(owner_engine, "escrow_units", project, "unit_ref")) == 2
    trace = await trace_of(owner_engine, tenant, project, store)
    assert [s for s in secrets if s in trace] == []
    assert await store.keys(f"{tenant}/pmo/{project}") == []  # the file itself is gone
    again = await upload(
        client, token(tenant, MANAGER), project, "escrow", path, profile_key="escrow_units"
    )
    assert again.status_code == 409  # its hash is still known


async def test_payments_need_known_unit(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    store: ObjectStore,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await developer(client, owner_engine, store, tenant)
    await run_import(
        client,
        worker_ctx,
        tenant,
        project,
        write(tmp_path, "u.csv", UNITS_HEADER, UNITS),
        "escrow_units",
    )
    header = "Unit No,Payment Date,Amount,Payment Type,Reference"
    lines = [
        "A-101,2026-03-05,100000,Reservation,R-1",
        "A-101,2026-04-05,50000,Instalment,R-2",
        "A-101,2026-04-05,50000,Instalment,R-2",  # the same payment twice in one file: two rows
        "A-101,2026-05-01,-20000,Refund,R-3",
        "A-101,2026-05-02,30000,,R-4",  # no kind: an instalment
        "Z-999,2026-04-05,70000,Instalment,R-5",  # not a unit of this account
    ]

    done = await run_import(
        client,
        worker_ctx,
        tenant,
        project,
        write(tmp_path, "p.csv", header, lines),
        "escrow_payments",
    )

    assert done["status"] == "done", done
    counts = done["report"]["counts"]
    assert (counts["imported"], counts["skipped"]) == (5, 1)
    assert done["report"]["skipped_by_reason"] == {"unknown_unit": 1}
    payments = await account_rows(owner_engine, "escrow_payments", project, "reference")
    assert [(p["reference"], p["kind"], str(p["amount"])) for p in payments] == [
        ("R-1", "reservation", "100000.0000"),
        ("R-2", "instalment", "50000.0000"),
        ("R-2", "instalment", "50000.0000"),
        ("R-3", "refund", "-20000.0000"),
        ("R-4", "instalment", "30000.0000"),
    ]
    assert not [p for p in payments if p["unit_ref"] == "Z-999"]

    # Loading the same payments from another file adds nothing.
    other = write(tmp_path, "p2.csv", header + ",Note", [f"{x},ignored" for x in lines])
    again = await run_import(client, worker_ctx, tenant, project, other, "escrow_payments")
    assert again["report"]["counts"]["imported"] == 0
    assert again["report"]["counts"]["unchanged"] == 5
    assert len(await account_rows(owner_engine, "escrow_payments", project, "reference")) == 5


async def test_statement_keeps_the_file_row_order(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    store: ObjectStore,
    tmp_path: Path,
) -> None:
    """Lines of one day in one import share their insert time: ``line_no`` (the source row
    number) is what says which is the last, so the bank balance is the last line's."""
    tenant = pmo_tenants[0]
    project = await developer(client, owner_engine, store, tenant)
    lines = [f"2026-05-01,Item {n},,10,{1000 - 10 * n}" for n in range(1, 13)]
    done = await run_import(
        client,
        worker_ctx,
        tenant,
        project,
        write(tmp_path, "s3.csv", "Date,Description,Credit,Debit,Balance", lines),
        "escrow_statement",
    )
    assert done["status"] == "done", done
    found = await account_rows(owner_engine, "escrow_statement_lines", project, "line_no")
    assert [x["description"] for x in found] == [f"Item {n}" for n in range(1, 13)]
    numbers = [x["line_no"] for x in found]
    assert None not in numbers and numbers == sorted(numbers) and len(set(numbers)) == 12
    async with tenant_session(tenant) as session:
        account = (
            await session.execute(select(EscrowAccount).where(EscrowAccount.project_id == project))
        ).scalar_one()
        latest = await bank_balance(session, account.id)
    assert latest is not None and str(latest[0]) == "880.0000"  # the 12th line


async def test_statement_in_out_columns(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    store: ObjectStore,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await developer(client, owner_engine, store, tenant)
    header = "Date,Description,Credit,Debit,Balance"
    lines = [
        "2026-05-01,Buyer transfers,150000,,150000",
        "2026-05-09,Draw 1 release,,40000,110000",
        "2026-05-10,Bank fee,,25.50,109974.50",
    ]

    done = await run_import(
        client,
        worker_ctx,
        tenant,
        project,
        write(tmp_path, "s1.csv", header, lines),
        "escrow_statement",
    )

    assert done["status"] == "done", done
    found = await account_rows(owner_engine, "escrow_statement_lines", project, "posted_on")
    assert [str(x["amount"]) for x in found] == ["150000.0000", "-40000.0000", "-25.5000"]
    assert str(found[2]["balance"]) == "109974.5000" and found[1]["draw_id"] is None

    # One signed amount column instead (another company: its column mapping is its own): the
    # same bank lines read the same way.
    other = pmo_tenants[1]
    project2 = await developer(client, owner_engine, store, other)
    signed = write(
        tmp_path,
        "s2.csv",
        "Date,Description,Amount,Balance",
        [
            "2026-05-01,Buyer transfers,150000,150000",
            "2026-05-09,Draw 1 release,-40000,110000",
            "2026-05-10,Bank fee,-25.50,109974.50",
        ],
    )
    second = await run_import(client, worker_ctx, other, project2, signed, "escrow_statement")
    assert second["status"] == "done", second
    again = await account_rows(owner_engine, "escrow_statement_lines", project2, "posted_on")
    assert [(x["line_key"], str(x["amount"])) for x in again] == [
        (x["line_key"], str(x["amount"])) for x in found
    ]

    # The same file again adds nothing.
    third = write(
        tmp_path,
        "s3.csv",
        "Date,Description,Amount,Balance,Note",
        [
            "2026-05-01,Buyer transfers,150000,150000,x",
            "2026-05-11,Interest,12,109986.50,y",
        ],
    )
    result = await run_import(client, worker_ctx, other, project2, third, "escrow_statement")
    assert (result["report"]["counts"]["imported"], result["report"]["counts"]["unchanged"]) == (
        1,
        1,
    )


async def test_import_without_account_fails_clearly(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    store: ObjectStore,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await developer_project(owner_engine, store, tenant)  # no escrow account yet
    path = write(tmp_path, "u.csv", UNITS_HEADER, UNITS)

    body = await run_import(client, worker_ctx, tenant, project, path, "escrow_units")

    assert body["status"] == "failed"
    assert body["error_code"] == "escrow_not_set_up"
    assert await store.keys(f"{tenant}/pmo/{project}") == []  # a refused file is not kept

    other = await seed_project(tenant)  # not an employer project
    path2 = write(tmp_path, "u2.csv", UNITS_HEADER, UNITS[:1])
    again = await run_import(client, worker_ctx, tenant, other, path2, "escrow_units")
    assert again["error_code"] == "escrow_not_set_up"


@pytest.mark.real_licence
@pytest.mark.usefixtures("lic_tenants")
async def test_escrow_import_needs_escrow_licence(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    store: ObjectStore,
    tmp_path: Path,
) -> None:
    sub = "cm"
    path = write(tmp_path, "u.csv", UNITS_HEADER, UNITS)
    for tenant, modules in ((pmo_tenants[0], ["pmo"]), (pmo_tenants[1], ["offplan_escrow"])):
        await accept(tenant, modules=modules, starts_on="2026-01-01", ends_on="2099-12-31")
        async with owner_engine.begin() as conn:
            await conn.execute(
                text(
                    "insert into licence_seats (tenant_id, user_id, seat_key, assigned_by) "
                    "values (:t, :u, 'pooled', 'u1')"
                ),
                {"t": tenant, "u": sub},
            )

    # PMO alone: refused, whatever the file is.
    pmo_only = await developer_project(owner_engine, store, pmo_tenants[0])
    refused = await upload(
        client,
        token(pmo_tenants[0], MANAGER, sub=sub),
        pmo_only,
        "escrow",
        path,
        profile_key="escrow_units",
    )
    assert refused.status_code == 403, refused.text
    assert refused.json()["code"] == "module_not_licensed"

    # Escrow alone: the upload is taken and the worker runs the import to the end.
    tenant = pmo_tenants[1]
    project = await developer_project(owner_engine, store, tenant)
    headers = bearer(tenant, MANAGER, sub=sub)
    put = await client.put(f"/projects/{project}/escrow", headers=headers, json=ACCOUNT)
    assert put.status_code == 200, put.text
    ok = await upload(
        client, token(tenant, MANAGER, sub=sub), project, "escrow", path, profile_key="escrow_units"
    )
    assert ok.status_code == 202, ok.text
    import_id = str(ok.json()["import_id"])
    await drain_jobs(worker_ctx)
    first = await client.get(f"/pmo/imports/{import_id}", headers=headers)
    assert first.json()["status"] == "needs_mapping", first.text
    confirm = await client.put(
        f"/pmo/imports/{import_id}/mapping",
        headers=headers,
        json={"mapping": first.json()["mapping_proposal"]["mapping"], "value_maps": {}},
    )
    assert confirm.status_code == 200, confirm.text
    await drain_jobs(worker_ctx)
    final = await client.get(f"/pmo/imports/{import_id}", headers=headers)
    assert final.json()["status"] == "done", final.text
    assert len(await account_rows(owner_engine, "escrow_units", project, "unit_ref")) == 3


async def test_failed_escrow_import_keeps_no_file(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    store: ObjectStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant = pmo_tenants[0]
    project = await developer(client, owner_engine, store, tenant)

    async def boom(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("database went away")

    monkeypatch.setattr("app.escrow.importer._load_units", boom)
    path = write(tmp_path, "u.csv", UNITS_HEADER + ",Buyer Name", [f"{UNITS[0]},Zaid Unique"])

    body = await run_import(client, worker_ctx, tenant, project, path, "escrow_units")

    assert body["status"] == "failed"
    assert body["error_code"] == "internal_error"
    assert await store.keys(f"{tenant}/pmo/{project}") == []
    assert "Zaid Unique" not in await trace_of(owner_engine, tenant, project, store)


async def test_refund_and_area_overflow(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    store: ObjectStore,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await developer(client, owner_engine, store, tenant)
    units = write(
        tmp_path,
        "u.csv",
        UNITS_HEADER,
        [UNITS[0], "A-999,2BR,99999999999,1,Available,,"],
    )
    done = await run_import(client, worker_ctx, tenant, project, units, "escrow_units")
    assert done["report"]["skipped_rows"] == [
        {"row": 3, "code": "bad_amount", "detail": "area_sqm"}
    ]

    payments = write(
        tmp_path,
        "p.csv",
        "Unit No,Payment Date,Amount,Payment Type,Reference",
        ["A-101,2026-05-01,20000,Refund,R-9"],  # a positive refund is still money going back
    )
    await run_import(client, worker_ctx, tenant, project, payments, "escrow_payments")
    found = await account_rows(owner_engine, "escrow_payments", project, "reference")
    assert [str(p["amount"]) for p in found] == ["-20000.0000"]


async def _upload_and_kill_job(
    client: httpx.AsyncClient,
    owner_engine: AsyncEngine,
    tenant: uuid.UUID,
    project: uuid.UUID,
    source_kind: str,
    path: Path,
    **options: Any,
) -> str:
    response = await upload(client, token(tenant, MANAGER), project, source_kind, path, **options)
    assert response.status_code == 202, response.text
    import_id = str(response.json()["import_id"])
    async with owner_engine.begin() as conn:  # the worker died on the last attempt
        await conn.execute(
            text("update jobs set status = 'failed' where ref_id = :r"), {"r": import_id}
        )
    return import_id


async def test_dead_job_removes_escrow_file_only(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await developer(client, owner_engine, store, tenant)
    path = write(tmp_path, "u.csv", UNITS_HEADER, UNITS)
    import_id = await _upload_and_kill_job(
        client, owner_engine, tenant, project, "escrow", path, profile_key="escrow_units"
    )
    assert len(await store.keys(f"{tenant}/pmo/{project}")) == 1

    body = await shown(client, tenant, import_id)

    assert (body["status"], body["error_code"]) == ("failed", "interrupted")
    assert await store.keys(f"{tenant}/pmo/{project}") == []

    other = await seed_project(tenant)  # another kind of import keeps its file
    xer = tmp_path / "u.xer"
    xer.write_bytes(xer_bytes())
    p6 = await _upload_and_kill_job(client, owner_engine, tenant, other, "p6_xer", xer)
    assert (await shown(client, tenant, p6))["status"] == "failed"
    assert len(await store.keys(f"{tenant}/pmo/{other}")) == 1


async def test_licence_skip_removes_escrow_file_only(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    store: ObjectStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant = pmo_tenants[0]
    project = await developer(client, owner_engine, store, tenant)
    path = write(tmp_path, "u.csv", UNITS_HEADER, UNITS)
    other = await seed_project(tenant)
    xer = tmp_path / "u.xer"
    xer.write_bytes(xer_bytes())
    plan: list[tuple[uuid.UUID, str, Path, dict[str, Any]]] = [
        (project, "escrow", path, {"profile_key": "escrow_units"}),
        (other, "p6_xer", xer, {}),
    ]
    for target, kind, file, extra in plan:
        r = await upload(client, token(tenant, MANAGER), target, kind, file, **extra)
        assert r.status_code == 202, r.text

    async def lapsed(tenant_id: uuid.UUID, kind: str) -> str:
        return "module_not_licensed"

    monkeypatch.setattr("app.worker.main.licence_jobs.job_skip_reason", lapsed)
    await drain_jobs(worker_ctx)

    assert await store.keys(f"{tenant}/pmo/{project}") == []
    assert len(await store.keys(f"{tenant}/pmo/{other}")) == 1


async def test_sweep_cleans_unread_dead_escrow_import(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant = pmo_tenants[0]
    project = await developer(client, owner_engine, store, tenant)
    path = write(tmp_path, "u.csv", UNITS_HEADER, UNITS)
    dead = await _upload_and_kill_job(
        client, owner_engine, tenant, project, "escrow", path, profile_key="escrow_units"
    )
    other = await seed_project(tenant)
    xer = tmp_path / "u.xer"
    xer.write_bytes(xer_bytes())
    p6 = await _upload_and_kill_job(client, owner_engine, tenant, other, "p6_xer", xer)

    async def only_mine() -> list[uuid.UUID]:
        return [tenant]

    monkeypatch.setattr("app.escrow.sweep._licence_tenants", only_mine)

    assert await run_escrow_sweep(store) == 1  # nobody opened the import

    assert await store.keys(f"{tenant}/pmo/{project}") == []
    assert len(await store.keys(f"{tenant}/pmo/{other}")) == 1
    async with owner_engine.connect() as conn:
        rows: dict[str, str] = dict(
            (
                await conn.execute(
                    text("select id::text, status from pmo_imports where tenant_id = :t"),
                    {"t": tenant},
                )
            ).all()
        )
    assert rows[dead] == "failed" and rows[p6] == "queued"  # P6 untouched
    assert await run_escrow_sweep(store) == 0  # nothing left to do


PAY_HEADER = "Unit No,Payment Date,Amount,Payment Type,Reference"
STATEMENT_HEADER = "Date,Description,Credit,Debit,Balance"


async def _import_id_of(owner_engine: AsyncEngine, tenant: uuid.UUID, profile: str) -> list[str]:
    async with owner_engine.connect() as conn:
        return [
            str(r[0])
            for r in await conn.execute(
                text(
                    "select id from pmo_imports where tenant_id = :t and profile_key = :p "
                    "order by created_at, id"
                ),
                {"t": tenant, "p": profile},
            )
        ]


async def _collected(tenant: uuid.UUID, project: uuid.UUID) -> Decimal:
    async with tenant_session(tenant) as session:
        account = (
            await session.execute(select(EscrowAccount).where(EscrowAccount.project_id == project))
        ).scalar_one()
        return await collected_total(session, account.id, date(2030, 1, 1))


async def test_undo_import_removes_its_rows(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    store: ObjectStore,
    tmp_path: Path,
) -> None:
    """Ruling R22: undo deletes the import's payments and lines, and the units it created."""
    tenant = pmo_tenants[0]
    project = await developer(client, owner_engine, store, tenant)
    units = write(tmp_path, "u.csv", UNITS_HEADER, UNITS)
    await run_import(client, worker_ctx, tenant, project, units, "escrow_units")
    changed = [UNITS[0], "A-102,3BR,160,1300000,Sold,2026-04-02,B-002", "A-104,1BR,70,1,Sold,,"]
    second = write(tmp_path, "u2.csv", UNITS_HEADER, changed)
    await run_import(client, worker_ctx, tenant, project, second, "escrow_units")
    payments = write(
        tmp_path,
        "p.csv",
        PAY_HEADER,
        ["A-101,2026-03-05,100000,Reservation,R-1", "A-102,2026-04-05,50000,Instalment,R-2"],
    )
    await run_import(client, worker_ctx, tenant, project, payments, "escrow_payments")
    assert await _collected(tenant, project) == Decimal(150000)
    unit_imports = await _import_id_of(owner_engine, tenant, "escrow_units")
    (pay_import,) = await _import_id_of(owner_engine, tenant, "escrow_payments")

    denied = await client.post(
        f"/escrow/imports/{pay_import}/undo", headers=bearer(tenant, "viewer")
    )
    assert denied.status_code == 403
    r = await client.post(f"/escrow/imports/{pay_import}/undo", headers=bearer(tenant, MANAGER))
    assert r.status_code == 200, r.text
    assert r.json() == {"units": 0, "payments": 2, "statement_lines": 0}
    assert await _collected(tenant, project) == 0
    body = await shown(client, tenant, pay_import)
    assert (body["status"], body["error_code"]) == ("failed", "undone")
    again = await client.post(f"/escrow/imports/{pay_import}/undo", headers=bearer(tenant, MANAGER))
    assert (again.status_code, again.json()["code"]) == (409, "import_not_done")
    reupload = await upload(
        client, token(tenant, MANAGER), project, "escrow", payments, profile_key="escrow_payments"
    )
    assert reupload.status_code == 202, reupload.text  # its file no longer counts as imported

    # the second units file created A-104 and only updated A-102 (A-101 it held unchanged)
    r = await client.post(
        f"/escrow/imports/{unit_imports[1]}/undo", headers=bearer(tenant, MANAGER)
    )
    assert r.json() == {"units": 1, "payments": 0, "statement_lines": 0}
    left = {
        u["unit_ref"]: u
        for u in await account_rows(owner_engine, "escrow_units", project, "unit_ref")
    }
    assert sorted(left) == ["A-101", "A-102", "A-103"]
    # the first file's undo removes what it created and no later file holds: A-103 only
    r = await client.post(
        f"/escrow/imports/{unit_imports[0]}/undo", headers=bearer(tenant, MANAGER)
    )
    assert r.json() == {"units": 1, "payments": 0, "statement_lines": 0}
    left2 = await account_rows(owner_engine, "escrow_units", project, "unit_ref")
    assert [u["unit_ref"] for u in left2] == ["A-101", "A-102"]

    async with owner_engine.connect() as conn:
        events = (
            (
                await conn.execute(
                    text(
                        "select data::text from audit_events where tenant_id = :t "
                        "and action = 'escrow.import_undone'"
                    ),
                    {"t": tenant},
                )
            )
            .scalars()
            .all()
        )
    assert len(events) == 3
    assert all("A-10" not in e and "R-1" not in e for e in events)

    missing = await client.post(
        f"/escrow/imports/{uuid.uuid4()}/undo", headers=bearer(tenant, MANAGER)
    )
    assert missing.status_code == 404


async def test_reimport_after_value_map_change_then_undo_leaves_no_duplicate(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    store: ObjectStore,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await developer(client, owner_engine, store, tenant)
    await run_import(
        client,
        worker_ctx,
        tenant,
        project,
        write(tmp_path, "u.csv", UNITS_HEADER, UNITS),
        "escrow_units",
    )
    lines = ["A-101,2026-03-05,100000,Booking,R-1", "A-101,2026-04-05,50000,Booking,R-2"]
    await run_import(
        client,
        worker_ctx,
        tenant,
        project,
        write(tmp_path, "p.csv", PAY_HEADER, lines),
        "escrow_payments",
    )
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "update pmo_mappings set value_maps = :v ::jsonb where tenant_id = :t "
                "and profile_key = 'escrow_payments'"
            ),
            {"t": tenant, "v": '{"kind": {"Booking": "reservation"}}'},
        )
    first = await _import_id_of(owner_engine, tenant, "escrow_payments")
    # a copy of the file, read with Booking mapped to reservation: it holds the same lines
    redo = write(tmp_path, "p2.csv", PAY_HEADER + ",Note", [f"{x},n" for x in lines])
    await run_import(client, worker_ctx, tenant, project, redo, "escrow_payments")
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "update pmo_mappings set value_maps = :v ::jsonb where tenant_id = :t "
                "and profile_key = 'escrow_payments'"
            ),
            {"t": tenant, "v": '{"kind": {"Booking": "instalment"}}'},
        )
    third = write(tmp_path, "p3.csv", PAY_HEADER + ",Note2", [f"{x},m" for x in lines])
    await run_import(client, worker_ctx, tenant, project, third, "escrow_payments")
    rows = await account_rows(owner_engine, "escrow_payments", project, "kind, reference")
    assert [(p["kind"], p["reference"]) for p in rows] == [
        ("instalment", "R-1"),
        ("instalment", "R-2"),
        ("reservation", "R-1"),
        ("reservation", "R-2"),
    ]  # the value map changed the keys: both readings are there

    second = [
        i for i in await _import_id_of(owner_engine, tenant, "escrow_payments") if i not in first
    ][0]
    r = await client.post(f"/escrow/imports/{second}/undo", headers=bearer(tenant, MANAGER))
    assert r.status_code == 200, r.text
    # the first import still holds the reservation lines (ruling R27): undo it as well
    assert r.json() == {"units": 0, "payments": 0, "statement_lines": 0}
    r = await client.post(f"/escrow/imports/{first[0]}/undo", headers=bearer(tenant, MANAGER))
    assert r.json() == {"units": 0, "payments": 2, "statement_lines": 0}
    rows = await account_rows(owner_engine, "escrow_payments", project, "kind, reference")
    assert [(p["kind"], p["reference"]) for p in rows] == [
        ("instalment", "R-1"),
        ("instalment", "R-2"),
    ]


async def test_corrected_statement_then_undo_of_the_old_keeps_shared_lines(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    store: ObjectStore,
    tmp_path: Path,
) -> None:
    """A line the corrected file also holds is the corrected file's now: undoing the old file
    removes only the wrong line."""
    tenant = pmo_tenants[0]
    project = await developer(client, owner_engine, store, tenant)
    old = ["2026-05-09,Draw 1,,40000,110000", "2026-05-10,Fee,,25,109975"]
    new = ["2026-05-09,Draw 1,,40000,110000", "2026-05-10,Fee,,20,109980"]
    await run_import(
        client,
        worker_ctx,
        tenant,
        project,
        write(tmp_path, "s1.csv", STATEMENT_HEADER, old),
        "escrow_statement",
    )
    await run_import(
        client,
        worker_ctx,
        tenant,
        project,
        write(tmp_path, "s2.csv", STATEMENT_HEADER, new),
        "escrow_statement",
    )
    assert (
        len(await account_rows(owner_engine, "escrow_statement_lines", project, "posted_on")) == 3
    )
    first = (await _import_id_of(owner_engine, tenant, "escrow_statement"))[0]
    r = await client.post(f"/escrow/imports/{first}/undo", headers=bearer(tenant, MANAGER))
    assert r.json() == {"units": 0, "payments": 0, "statement_lines": 1}
    found = await account_rows(owner_engine, "escrow_statement_lines", project, "posted_on")
    assert [str(x["amount"]) for x in found] == ["-40000.0000", "-20.0000"]


PAYS_A = ["A-101,2026-03-05,100000,Reservation,R-1", "A-102,2026-04-05,50000,Instalment,R-2"]
PAYS_B = [*PAYS_A, "A-103,2026-05-05,30000,Instalment,R-3"]  # a cumulative re-export


async def _undo(client: httpx.AsyncClient, tenant: uuid.UUID, import_id: str) -> dict[str, int]:
    r = await client.post(f"/escrow/imports/{import_id}/undo", headers=bearer(tenant, MANAGER))
    assert r.status_code == 200, r.text
    body: dict[str, int] = r.json()
    return body


async def _payments_a_then_b(
    client: httpx.AsyncClient,
    tenant: uuid.UUID,
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    store: ObjectStore,
    tmp_path: Path,
) -> tuple[uuid.UUID, list[str]]:
    project = await developer(client, owner_engine, store, tenant)
    units = write(tmp_path, "u.csv", UNITS_HEADER, UNITS)
    await run_import(client, worker_ctx, tenant, project, units, "escrow_units")
    for name, lines in (("a.csv", PAYS_A), ("b.csv", PAYS_B)):
        pays = write(tmp_path, name, PAY_HEADER, lines)
        await run_import(client, worker_ctx, tenant, project, pays, "escrow_payments")
    assert await _collected(tenant, project) == Decimal(180000)
    return project, await _import_id_of(owner_engine, tenant, "escrow_payments")


async def test_undo_of_a_cumulative_reimport_keeps_the_earlier_imports_rows(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    store: ObjectStore,
    tmp_path: Path,
) -> None:
    """Ruling R27: undoing the latest import keeps the payments an earlier import still holds."""
    tenant = pmo_tenants[0]
    project, (first, second) = await _payments_a_then_b(
        client, tenant, worker_ctx, owner_engine, store, tmp_path
    )
    assert await _undo(client, tenant, second) == {"units": 0, "payments": 1, "statement_lines": 0}
    assert await _collected(tenant, project) == Decimal(150000)
    left = await account_rows(owner_engine, "escrow_payments", project, "paid_on")
    assert [x["reference"] for x in left] == ["R-1", "R-2"]
    # undoing both leaves nothing
    assert await _undo(client, tenant, first) == {"units": 0, "payments": 2, "statement_lines": 0}
    assert await _collected(tenant, project) == 0
    assert await account_rows(owner_engine, "escrow_payments", project, "paid_on") == []


async def test_undo_of_the_earlier_import_keeps_the_rows_a_later_one_holds(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    store: ObjectStore,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project, (first, second) = await _payments_a_then_b(
        client, tenant, worker_ctx, owner_engine, store, tmp_path
    )
    assert await _undo(client, tenant, first) == {"units": 0, "payments": 0, "statement_lines": 0}
    assert await _collected(tenant, project) == Decimal(180000)
    assert await _undo(client, tenant, second) == {"units": 0, "payments": 3, "statement_lines": 0}
    assert await _collected(tenant, project) == 0
    assert await account_rows(owner_engine, "escrow_payments", project, "paid_on") == []


async def test_undo_of_a_cumulative_statement_keeps_the_earlier_statements_lines(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    store: ObjectStore,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await developer(client, owner_engine, store, tenant)
    old = ["2026-05-09,Draw 1,,40000,110000", "2026-05-10,Fee,,25,109975"]
    for name, lines in (("s1.csv", old), ("s2.csv", [*old, "2026-05-11,Fee,,10,109965"])):
        statement = write(tmp_path, name, STATEMENT_HEADER, lines)
        await run_import(client, worker_ctx, tenant, project, statement, "escrow_statement")
    first, second = await _import_id_of(owner_engine, tenant, "escrow_statement")
    assert await _undo(client, tenant, second) == {"units": 0, "payments": 0, "statement_lines": 1}
    found = await account_rows(owner_engine, "escrow_statement_lines", project, "posted_on")
    assert [str(x["amount"]) for x in found] == ["-40000.0000", "-25.0000"]
    assert await _undo(client, tenant, first) == {"units": 0, "payments": 0, "statement_lines": 2}


async def test_delete_one_payment_and_one_statement_line(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    store: ObjectStore,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await developer(client, owner_engine, store, tenant)
    await run_import(
        client,
        worker_ctx,
        tenant,
        project,
        write(tmp_path, "u.csv", UNITS_HEADER, UNITS),
        "escrow_units",
    )
    pays = ["A-101,2026-03-05,100000,Reservation,R-1", "A-101,2026-04-05,50000,Instalment,R-2"]
    await run_import(
        client,
        worker_ctx,
        tenant,
        project,
        write(tmp_path, "p.csv", PAY_HEADER, pays),
        "escrow_payments",
    )
    await run_import(
        client,
        worker_ctx,
        tenant,
        project,
        write(tmp_path, "s.csv", STATEMENT_HEADER, ["2026-05-09,Draw 1 SECRET,,40000,110000"]),
        "escrow_statement",
    )
    payment = (await account_rows(owner_engine, "escrow_payments", project, "reference"))[0]
    line = (await account_rows(owner_engine, "escrow_statement_lines", project, "posted_on"))[0]
    # a matched line: deleting it clears the match with it
    async with owner_engine.begin() as conn:
        draw = (
            await conn.execute(
                text(
                    "insert into escrow_draws (tenant_id, account_id, stage_id, status, "
                    "requested_amount, amount_paid, created_by) select :t, s.account_id, s.id, "
                    "'paid', 40000, 40000, 'u' from escrow_stages s where s.account_id = :a "
                    "returning id"
                ),
                {"t": tenant, "a": line["account_id"]},
            )
        ).scalar_one()
        await conn.execute(
            text("update escrow_statement_lines set draw_id = :d where id = :i"),
            {"d": draw, "i": line["id"]},
        )

    for path in (f"/escrow/payments/{payment['id']}", f"/escrow/statement-lines/{line['id']}"):
        denied = await client.delete(path, headers=bearer(tenant, "viewer"))
        assert denied.status_code == 403
        r = await client.delete(path, headers=bearer(tenant, MANAGER))
        assert r.status_code == 204, r.text
        gone = await client.delete(path, headers=bearer(tenant, MANAGER))
        assert gone.status_code == 404
    assert [
        p["reference"]
        for p in await account_rows(owner_engine, "escrow_payments", project, "reference")
    ] == ["R-2"]
    assert await account_rows(owner_engine, "escrow_statement_lines", project, "posted_on") == []
    async with owner_engine.connect() as conn:
        events = (
            await conn.execute(
                text(
                    "select action, data::text from audit_events where tenant_id = :t "
                    "and action in ('escrow.payment_deleted', 'escrow.statement_line_deleted') "
                    "order by at, id"
                ),
                {"t": tenant},
            )
        ).all()
    assert [e[0] for e in events] == ["escrow.payment_deleted", "escrow.statement_line_deleted"]
    assert all("SECRET" not in e[1] and "R-1" not in e[1] for e in events)
    assert str(draw) in events[1][1]


async def test_incoming_statement_descriptions_are_not_kept(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    store: ObjectStore,
    tmp_path: Path,
) -> None:
    """Ruling R25: a credit line's description is a payer's name: it never reaches the DB."""
    tenant = pmo_tenants[0]
    project = await developer(client, owner_engine, store, tenant)
    payer = "Transfer from Faisal Otaibi-Unique"
    lines = [f"2026-05-01,{payer},150000,,150000", "2026-05-09,Draw 1 release,,40000,110000"]
    done = await run_import(
        client,
        worker_ctx,
        tenant,
        project,
        write(tmp_path, "s.csv", STATEMENT_HEADER, lines),
        "escrow_statement",
    )
    assert done["status"] == "done", done
    found = await account_rows(owner_engine, "escrow_statement_lines", project, "posted_on")
    assert [(x["description"], str(x["amount"])) for x in found] == [
        ("", "150000.0000"),
        ("Draw 1 release", "-40000.0000"),
    ]
    assert "Otaibi" not in await trace_of(owner_engine, tenant, project, store)


async def test_sweep_fails_imports_waiting_for_mapping_over_7_days(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    store: ObjectStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ruling R24: a buyer-data file waiting for its column mapping is not kept for ever."""
    tenant = pmo_tenants[0]
    project = await developer(client, owner_engine, store, tenant)
    ids = []
    for name in ("old.csv", "new.csv"):
        r = await upload(
            client,
            token(tenant, MANAGER),
            project,
            "escrow",
            write(tmp_path, name, UNITS_HEADER, UNITS if name == "old.csv" else UNITS[:2]),
            profile_key="escrow_units",
        )
        assert r.status_code == 202, r.text
        ids.append(str(r.json()["import_id"]))
    await drain_jobs(worker_ctx)
    assert [(await shown(client, tenant, i))["status"] for i in ids] == ["needs_mapping"] * 2
    assert len(await store.keys(f"{tenant}/pmo/{project}")) == 2
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update pmo_imports set finished_at = now() - interval '8 days' where id = :i"),
            {"i": ids[0]},
        )

    async def only_mine() -> list[uuid.UUID]:
        return [tenant]

    monkeypatch.setattr("app.escrow.sweep._licence_tenants", only_mine)
    assert await run_escrow_sweep(store) == 1

    old = await shown(client, tenant, ids[0])
    assert (old["status"], old["error_code"]) == ("failed", "mapping_expired")
    assert (await shown(client, tenant, ids[1]))["status"] == "needs_mapping"
    assert len(await store.keys(f"{tenant}/pmo/{project}")) == 1
    assert await run_escrow_sweep(store) == 0
