"""The escrow import: units, buyers' payments and the bank statement through the PMO pipeline,
keeping no buyer personal data."""

import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import tenant_session
from app.documents.storage import ObjectStore
from app.escrow.models import EscrowAccount
from app.escrow.money import bank_balance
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
