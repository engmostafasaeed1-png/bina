"""The ERP cost import through upload and the worker: snapshots, keyed lines and periods."""

import uuid
from collections import defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import tenant_session
from app.pmo import cost
from app.pmo.sources.profiles import get_profile, load_profiles
from app.worker.handlers import WorkerContext
from evals.pmo.synth import ErpRow, erp_export, erp_rows
from tests.pmo.conftest import (
    bearer,
    drain_jobs,
    own_tenants,
    seed_pmo_settings,
    seed_project,
    token,
    upload,
)
from tests.pmo.test_mail_import import rows, shown

CM = "contracts_manager"
REF = "P-1001"
ERP_PROFILES = sorted(
    key for key, p in load_profiles().items() if p.system not in ("aconex", "unifier", "escrow")
)
FIELD_OF_KIND = {
    "budget": "budget",
    "commitment": "committed",
    "actual_cost": "actual",
    "supplier_invoice": "supplier_invoiced",
    "customer_invoice": "billed",
    "receipt": "received",
}
CREDIT_KIND = {"supplier_credit": "supplier_invoice", "customer_credit": "customer_invoice"}
FEB = {"period_start": "2025-02-01", "period_end": "2025-02-28"}
MAR = {"period_start": "2025-03-01", "period_end": "2025-03-31"}


def export(
    tmp_path: Path,
    name: str,
    profile_key: str,
    lines: list[ErpRow],
    *,
    title_rows: int = 0,
    omit: tuple[str, ...] = (),
) -> Path:
    xlsx = name.endswith(".xlsx")
    path = tmp_path / name
    path.write_bytes(erp_export(profile_key, lines, xlsx=xlsx, title_rows=title_rows, omit=omit))
    return path


async def run_erp_import(
    client: httpx.AsyncClient,
    ctx: WorkerContext,
    tenant: uuid.UUID,
    project: uuid.UUID,
    path: Path,
    profile_key: str,
    **options: Any,
) -> dict[str, Any]:
    """Upload, run the worker, confirm the proposed column mapping when asked, return it."""
    response = await upload(
        client, token(tenant, CM), project, "erp", path, profile_key=profile_key, **options
    )
    assert response.status_code == 202, response.text
    import_id = str(response.json()["import_id"])
    await drain_jobs(ctx)
    body = await shown(client, tenant, import_id)
    if body["status"] == "needs_mapping":
        put = await client.put(
            f"/pmo/imports/{import_id}/mapping",
            headers=bearer(tenant, CM),
            json={"mapping": body["mapping_proposal"]["mapping"], "value_maps": {}},
        )
        assert put.status_code == 200, put.text
        await drain_jobs(ctx)
        body = await shown(client, tenant, import_id)
    return body


async def totals(tenant: uuid.UUID, project: uuid.UUID) -> dict[str, dict[str, Decimal]]:
    """The non-zero totals of each element that has any (as ``expected_totals`` gives them)."""
    async with tenant_session(tenant) as session:
        found = await cost.element_totals(session, project)
    shown = {
        t.code: {f: getattr(t, f) for f in FIELD_OF_KIND.values() if getattr(t, f)} for t in found
    }
    return {code: by for code, by in shown.items() if by}


def expected_totals(profile_key: str, lines: list[ErpRow], kind: str | None = None) -> Any:
    """What the generator's rows add up to, per element and total field."""
    profile = get_profile(profile_key)
    assert profile is not None
    sums: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    for line in lines:
        amount = line.get("amount_project")
        assert isinstance(amount, Decimal)
        doc_type = str(line.get("doc_type") or "")
        if doc_type in CREDIT_KIND:
            line_kind, amount = CREDIT_KIND[doc_type], -abs(amount)
        elif profile.record == "mixed_lines":
            line_kind = doc_type
        else:
            line_kind = kind or profile.record
        code = (
            f"{line['project_code']}/{line['phase']}"
            if "project_code" in line
            else str(line["cost_element"])
        )
        sums[code][FIELD_OF_KIND[line_kind]] += amount
    return {code: {f: v for f, v in by.items() if v} for code, by in sums.items()}


def options_for(profile_key: str) -> dict[str, str]:
    profile = get_profile(profile_key)
    assert profile is not None
    if profile.record == "any_line":
        return {"record_kind": "actual_cost"}
    if profile.record == "any_snapshot":
        return {"record_kind": "commitment"}
    if profile.line_identity is not None and profile.line_identity.mode == "period":
        return FEB
    return {}


async def project_for(
    tenant: uuid.UUID, erp_system: str = "sap_s4hana", ref: str | None = REF
) -> uuid.UUID:
    project = await seed_project(tenant)
    await seed_pmo_settings(tenant, project, erp_system=erp_system, erp_project_ref=ref)
    return project


def posted(line: ErpRow) -> date:
    value = line["posting_date"]
    assert isinstance(value, date)
    return value


def counts(body: dict[str, Any]) -> dict[str, int]:
    result: dict[str, int] = body["report"]["counts"]
    return result


@pytest.mark.parametrize("profile_key", ERP_PROFILES)
async def test_each_builtin_profile_imports_its_synthetic_export(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
    profile_key: str,
) -> None:
    profile = get_profile(profile_key)
    assert profile is not None
    tenant = pmo_tenants[0]
    system = profile.system if profile.system != "any" else "oracle_fusion"
    project = await project_for(tenant, system)
    lines = erp_rows(profile_key, 12, start=date(2025, 2, 1))
    sap = profile.system == "sap_s4hana"  # ALV exports: XLSX with title rows above the header
    path = export(
        tmp_path, "cost.xlsx" if sap else "cost.csv", profile_key, lines, title_rows=2 if sap else 0
    )

    body = await run_erp_import(
        client, worker_ctx, tenant, project, path, profile_key, **options_for(profile_key)
    )

    assert body["status"] == "done", body
    assert counts(body) == {
        "imported": 12,
        "updated": 0,
        "unchanged": 0,
        "skipped": 0,
        "unmapped": 0,
    }
    kind = {"any_line": "actual_cost", "any_snapshot": "commitment"}.get(profile.record)
    assert await totals(tenant, project) == expected_totals(profile_key, lines, kind)


async def test_settings_incomplete_409_and_wrong_system_422(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    path = export(tmp_path, "a.csv", "sap_cji3_actuals", erp_rows("sap_cji3_actuals", 3))
    tok = token(tenant, CM)

    no_settings = await upload(client, tok, project, "erp", path, profile_key="sap_cji3_actuals")
    await seed_pmo_settings(tenant, project, currency=None)
    no_currency = await upload(client, tok, project, "erp", path, profile_key="sap_cji3_actuals")
    await seed_pmo_settings(tenant, project, erp_system="sap_b1")
    wrong = await upload(client, tok, project, "erp", path, profile_key="sap_cji3_actuals")
    b1 = export(tmp_path, "b1.csv", "b1_project_lines", erp_rows("b1_project_lines", 3))
    no_period = await upload(client, tok, project, "erp", b1, profile_key="b1_project_lines")
    backwards = await upload(
        client,
        tok,
        project,
        "erp",
        b1,
        profile_key="b1_project_lines",
        period_start="2025-03-01",
        period_end="2025-02-01",
    )

    assert (no_settings.status_code, no_settings.json()["code"]) == (409, "pmo_settings_incomplete")
    assert (no_currency.status_code, no_currency.json()["code"]) == (409, "pmo_settings_incomplete")
    assert (wrong.status_code, wrong.json()["code"]) == (422, "profile_wrong_system")
    assert (no_period.status_code, no_period.json()["code"]) == (422, "period_required")
    assert (backwards.status_code, backwards.json()["code"]) == (422, "period_required")
    assert set(no_settings.json()) == {"detail", "code"}
    stored = await rows(owner_engine, "select 1 from pmo_imports where tenant_id = :t", t=tenant)
    assert stored == []


async def test_same_file_refused_already_imported(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await project_for(tenant)
    lines = erp_rows("sap_cji3_actuals", 6)
    path = export(tmp_path, "a.xlsx", "sap_cji3_actuals", lines)
    first = await run_erp_import(client, worker_ctx, tenant, project, path, "sap_cji3_actuals")

    again = await upload(
        client, token(tenant, CM), project, "erp", path, profile_key="sap_cji3_actuals"
    )

    assert (again.status_code, again.json()["code"]) == (409, "already_imported")
    assert again.json()["existing_import_id"] == first["id"]
    assert await totals(tenant, project) == expected_totals("sap_cji3_actuals", lines)


async def test_overlapping_export_same_ids_unchanged_not_double_counted(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await project_for(tenant)
    every = erp_rows("sap_cji3_actuals", 18)
    first = export(tmp_path, "a.xlsx", "sap_cji3_actuals", every[:12])
    second = export(tmp_path, "b.xlsx", "sap_cji3_actuals", every[6:])

    await run_erp_import(client, worker_ctx, tenant, project, first, "sap_cji3_actuals")
    body = await run_erp_import(client, worker_ctx, tenant, project, second, "sap_cji3_actuals")

    assert counts(body) == {
        "imported": 6,
        "updated": 0,
        "unchanged": 6,
        "skipped": 0,
        "unmapped": 0,
    }
    assert await totals(tenant, project) == expected_totals("sap_cji3_actuals", every)
    stored = await rows(owner_engine, "select 1 from cost_lines where project_id = :p", p=project)
    assert len(stored) == 18


async def test_changed_amount_supersedes_and_keeps_old_line(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await project_for(tenant, "oracle_fusion")
    lines = erp_rows("fusion_actuals", 6)
    await run_erp_import(
        client,
        worker_ctx,
        tenant,
        project,
        export(tmp_path, "a.csv", "fusion_actuals", lines),
        "fusion_actuals",
    )
    changed = [dict(line) for line in lines]
    changed[2]["amount_project"] = Decimal("1234.56")

    body = await run_erp_import(
        client,
        worker_ctx,
        tenant,
        project,
        export(tmp_path, "b.csv", "fusion_actuals", changed),
        "fusion_actuals",
    )

    assert counts(body) == {
        "imported": 0,
        "updated": 1,
        "unchanged": 5,
        "skipped": 0,
        "unmapped": 0,
    }
    assert await totals(tenant, project) == expected_totals("fusion_actuals", changed)
    history = await rows(
        owner_engine,
        "select id, amount_project, superseded_at, superseded_by from cost_lines "
        "where project_id = :p and erp_line_id = :l order by superseded_at nulls last",
        p=project,
        l=str(lines[2]["line_id"]),
    )
    assert len(history) == 2
    old, new = history
    assert old.amount_project == lines[2]["amount_project"]
    assert old.superseded_at is not None and old.superseded_by == new.id
    assert (new.amount_project, new.superseded_at) == (Decimal("1234.56"), None)


async def test_duplicate_key_inside_file_skipped(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await project_for(tenant)
    lines = erp_rows("sap_cji3_actuals", 5)
    repeat = dict(lines[1]) | {"amount_project": Decimal("99.00")}

    body = await run_erp_import(
        client,
        worker_ctx,
        tenant,
        project,
        export(tmp_path, "a.xlsx", "sap_cji3_actuals", [*lines, repeat]),
        "sap_cji3_actuals",
    )

    assert counts(body)["imported"] == 5
    assert body["report"]["skipped_by_reason"] == {"duplicate_in_file": 1}
    assert body["report"]["skipped_rows"][0]["row"] == 7  # header is row 1
    assert await totals(tenant, project) == expected_totals("sap_cji3_actuals", lines)


async def test_b1_period_replaces_contained_sets_and_keeps_history(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await project_for(tenant, "sap_b1")
    feb = erp_rows("b1_project_lines", 10, start=date(2025, 2, 1))
    mar = erp_rows("b1_project_lines", 10, start=date(2025, 3, 1), seed=2)
    both = erp_rows("b1_project_lines", 40, start=date(2025, 2, 1), seed=3)
    for name, lines, period in (("feb.csv", feb, FEB), ("mar.csv", mar, MAR)):
        body = await run_erp_import(
            client,
            worker_ctx,
            tenant,
            project,
            export(tmp_path, name, "b1_project_lines", lines),
            "b1_project_lines",
            **period,
        )
        assert body["status"] == "done", body

    body = await run_erp_import(
        client,
        worker_ctx,
        tenant,
        project,
        export(tmp_path, "both.csv", "b1_project_lines", both),
        "b1_project_lines",
        period_start="2025-02-01",
        period_end="2025-03-31",
    )

    assert body["status"] == "done", body
    kept = both  # 2 February to 13 March: inside the new period
    assert counts(body)["imported"] == len(kept)
    assert await totals(tenant, project) == expected_totals("b1_project_lines", kept)
    sets = await rows(
        owner_engine,
        "select s.id, s.period_start, s.replaced_by_set_id, s.replaced_at, i.id as import_id "
        "from cost_line_sets s join pmo_imports i on i.id = s.import_id "
        "where s.project_id = :p order by s.created_at, s.period_end",
        p=project,
    )
    assert len(sets) == 3
    newest = next(s for s in sets if s.import_id == uuid.UUID(body["id"]))
    replaced = [s for s in sets if s.id != newest.id]
    assert all(s.replaced_by_set_id == newest.id and s.replaced_at for s in replaced)
    assert newest.replaced_at is None
    history = await rows(
        owner_engine,
        "select count(*) filter (where superseded_at is null) as current, count(*) as every "
        "from cost_lines where project_id = :p",
        p=project,
    )
    assert (history[0].current, history[0].every) == (len(kept), len(kept) + 20)


async def test_b1_partial_period_overlap_refused(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await project_for(tenant, "sap_b1")
    feb = erp_rows("b1_project_lines", 10, start=date(2025, 2, 1))
    await run_erp_import(
        client,
        worker_ctx,
        tenant,
        project,
        export(tmp_path, "feb.csv", "b1_project_lines", feb),
        "b1_project_lines",
        **FEB,
    )
    later = erp_rows("b1_project_lines", 20, start=date(2025, 2, 14), seed=4)

    body = await run_erp_import(
        client,
        worker_ctx,
        tenant,
        project,
        export(tmp_path, "mid.csv", "b1_project_lines", later),
        "b1_project_lines",
        period_start="2025-02-15",
        period_end="2025-03-15",
    )

    assert (body["status"], body["error_code"]) == ("failed", "period_overlaps")
    assert body["report"]["error_detail"] == {"conflicts": [["2025-02-01", "2025-02-28"]]}
    assert await totals(tenant, project) == expected_totals("b1_project_lines", feb)


async def test_rows_outside_period_skipped(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await project_for(tenant, "sap_b1")
    lines = erp_rows("b1_project_lines", 40, start=date(2025, 2, 1))  # 2 Feb to 13 Mar
    inside = [r for r in lines if posted(r) <= date(2025, 2, 28)]

    body = await run_erp_import(
        client,
        worker_ctx,
        tenant,
        project,
        export(tmp_path, "a.csv", "b1_project_lines", lines),
        "b1_project_lines",
        **FEB,
    )

    assert counts(body)["imported"] == len(inside)
    assert body["report"]["skipped_by_reason"] == {"outside_period": len(lines) - len(inside)}
    assert await totals(tenant, project) == expected_totals("b1_project_lines", inside)


async def test_missing_project_amount_flagged_left_out_and_counted(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await project_for(tenant)
    lines = erp_rows("sap_cji3_actuals", 8)
    for line in lines[:2]:
        del line["amount_project"]

    body = await run_erp_import(
        client,
        worker_ctx,
        tenant,
        project,
        export(tmp_path, "a.xlsx", "sap_cji3_actuals", lines),
        "sap_cji3_actuals",
    )

    assert counts(body)["imported"] == 8  # flagged lines are stored, shown and counted
    assert body["report"]["flags"] == {"no_project_amount": 2}
    assert await totals(tenant, project) == expected_totals("sap_cji3_actuals", lines[2:])
    async with tenant_session(tenant) as session:
        left_out = await cost.left_out_counts(session, project)
    assert left_out == {"actual_cost.no_project_amount": 2}

    more = [*lines, erp_rows("sap_cji3_actuals", 9)[8]]  # one new line with an amount
    again = await run_erp_import(
        client,
        worker_ctx,
        tenant,
        project,
        export(tmp_path, "b.xlsx", "sap_cji3_actuals", more),
        "sap_cji3_actuals",
    )
    assert (counts(again)["imported"], counts(again)["unchanged"]) == (1, 8)
    assert again["report"]["flags"] == {}  # flags count only the lines this import stored


async def test_currency_mismatch_flagged(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await project_for(tenant)
    lines = erp_rows("sap_budget", 6)
    for line in lines[:3]:
        line["project_currency"] = "usd"  # compared after normalising: still not SAR

    body = await run_erp_import(
        client,
        worker_ctx,
        tenant,
        project,
        export(tmp_path, "a.xlsx", "sap_budget", lines),
        "sap_budget",
    )

    assert body["report"]["flags"] == {"currency_mismatch": 3}
    assert await totals(tenant, project) == expected_totals("sap_budget", lines[3:])
    async with tenant_session(tenant) as session:
        assert await cost.left_out_counts(session, project) == {"budget.currency_mismatch": 3}


async def test_other_erp_project_rows_skipped(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await project_for(tenant)
    lines = erp_rows("sap_cji3_actuals", 9)
    for line in lines[:3]:
        line["erp_project"] = "P-2002"
    lines[3]["erp_project"] = ""  # a project column with a blank cell: the row cannot be placed

    body = await run_erp_import(
        client,
        worker_ctx,
        tenant,
        project,
        export(tmp_path, "a.xlsx", "sap_cji3_actuals", lines),
        "sap_cji3_actuals",
    )
    unfiltered_project = await project_for(tenant, ref=None)
    unfiltered = await run_erp_import(
        client,
        worker_ctx,
        tenant,
        unfiltered_project,
        export(tmp_path, "b.xlsx", "sap_cji3_actuals", lines),
        "sap_cji3_actuals",
    )

    assert counts(body)["imported"] == 5
    assert body["report"]["skipped_by_reason"] == {"other_project": 3, "missing_required": 1}
    skipped = body["report"]["skipped_rows"]
    assert {"row": 5, "code": "missing_required", "detail": "erp_project"} in skipped
    assert body["report"]["warnings"] == []
    assert counts(unfiltered)["imported"] == 9
    assert unfiltered["report"]["warnings"] == ["no_erp_project_filter"]


async def test_budget_snapshots_kept_newest_is_current(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await project_for(tenant)
    march = erp_rows("sap_budget", 8, seed=1)
    february = erp_rows("sap_budget", 8, seed=2)
    april = erp_rows("sap_budget", 4, seed=3)
    for name, lines, as_of in (
        ("mar.xlsx", march, "2025-03-01"),
        ("feb.xlsx", february, "2025-02-01"),  # uploaded later, but older
    ):
        await run_erp_import(
            client,
            worker_ctx,
            tenant,
            project,
            export(tmp_path, name, "sap_budget", lines),
            "sap_budget",
            as_of_date=as_of,
        )
    assert await totals(tenant, project) == expected_totals("sap_budget", march)

    await run_erp_import(
        client,
        worker_ctx,
        tenant,
        project,
        export(tmp_path, "apr.xlsx", "sap_budget", april),
        "sap_budget",
        as_of_date="2025-04-01",
    )

    assert await totals(tenant, project) == expected_totals("sap_budget", april)
    snapshots = await rows(
        owner_engine,
        "select as_of, line_count, left_out_count from cost_snapshots "
        "where project_id = :p order by as_of",
        p=project,
    )
    assert [(s.as_of.isoformat(), s.line_count, s.left_out_count) for s in snapshots] == [
        ("2025-02-01", 8, 0),
        ("2025-03-01", 8, 0),
        ("2025-04-01", 4, 0),
    ]


async def test_unknown_b1_doc_type_skipped_and_unmapped(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await project_for(tenant, "sap_b1")
    lines = erp_rows("b1_project_lines", 6, start=date(2025, 2, 1))
    lines[0]["doc_type"] = "17"  # a sales order: not actual cost

    body = await run_erp_import(
        client,
        worker_ctx,
        tenant,
        project,
        export(tmp_path, "a.csv", "b1_project_lines", lines),
        "b1_project_lines",
        **FEB,
    )

    assert counts(body)["imported"] == 5
    assert counts(body)["unmapped"] == 1
    assert body["report"]["skipped_by_reason"] == {"unmapped_doc_type": 1}
    assert body["report"]["unmapped"] == [{"field": "doc_type", "value": "17", "count": 1}]
    assert await totals(tenant, project) == expected_totals("b1_project_lines", lines[1:])


async def test_failure_mid_import_leaves_nothing_and_retry_gives_same_counts(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant = pmo_tenants[0]
    project = await project_for(tenant)
    every = erp_rows("sap_cji3_actuals", 24)
    await run_erp_import(
        client,
        worker_ctx,
        tenant,
        project,
        export(tmp_path, "a.xlsx", "sap_cji3_actuals", every[:12]),
        "sap_cji3_actuals",
    )
    changed = [dict(line) for line in every]
    changed[0]["amount_project"] = Decimal("10.00")
    monkeypatch.setattr(cost, "BATCH", 5)
    real = cost.write_batch
    calls = 0

    async def dying(*args: Any, **kwargs: Any) -> None:
        nonlocal calls
        calls += 1
        if calls == 3:  # the first attempt dies after two batches
            raise RuntimeError("worker died halfway")
        await real(*args, **kwargs)

    monkeypatch.setattr(cost, "write_batch", dying)
    response = await upload(
        client,
        token(tenant, CM),
        project,
        "erp",
        export(tmp_path, "b.xlsx", "sap_cji3_actuals", changed),
        profile_key="sap_cji3_actuals",
    )
    import_id = str(response.json()["import_id"])
    await drain_jobs(worker_ctx)

    assert (await shown(client, tenant, import_id))["status"] == "parsing"
    lines = await rows(
        owner_engine, "select superseded_at from cost_lines where project_id = :p", p=project
    )
    assert len(lines) == 12 and all(line.superseded_at is None for line in lines)
    sets = await rows(
        owner_engine, "select 1 from cost_line_sets where import_id = :i", i=import_id
    )
    assert sets == []
    assert await totals(tenant, project) == expected_totals("sap_cji3_actuals", every[:12])

    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update jobs set run_after = now() where tenant_id = any(:own)"),
            {"own": own_tenants()},
        )
    await drain_jobs(worker_ctx)

    done = await shown(client, tenant, import_id)
    assert done["status"] == "done", done
    assert counts(done) == {
        "imported": 12,
        "updated": 1,
        "unchanged": 11,
        "skipped": 0,
        "unmapped": 0,
    }
    assert await totals(tenant, project) == expected_totals("sap_cji3_actuals", changed)


async def test_runtime_role_cannot_delete_or_edit_amounts(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await project_for(tenant)
    await run_erp_import(
        client,
        worker_ctx,
        tenant,
        project,
        export(tmp_path, "a.xlsx", "sap_cji3_actuals", erp_rows("sap_cji3_actuals", 4)),
        "sap_cji3_actuals",
    )
    await run_erp_import(
        client,
        worker_ctx,
        tenant,
        project,
        export(tmp_path, "b.xlsx", "sap_budget", erp_rows("sap_budget", 4)),
        "sap_budget",
    )

    for statement in (
        "update cost_lines set amount_project = 0",
        "update cost_lines set row_hash = 'x'",
        "update cost_lines set kind = 'receipt'",
        "delete from cost_lines",
        "update cost_line_sets set period_end = null",
        "delete from cost_line_sets",
        "update cost_snapshot_lines set amount_project = 0",
        "delete from cost_snapshot_lines",
        "update cost_snapshots set as_of = '2020-01-01'",
        "delete from cost_snapshots",
        "update cost_elements set code = 'x'",
        "delete from cost_elements",
    ):
        with pytest.raises(DBAPIError, match="permission denied"):
            async with tenant_session(tenant) as session:
                await session.execute(text(statement))

    async with tenant_session(tenant) as session:  # the columns that are granted still work
        await session.execute(text("update cost_elements set name = name"))
        await session.execute(text("update cost_snapshots set line_count = line_count"))
        await session.execute(text("update cost_line_sets set replaced_at = replaced_at"))
        await session.execute(text("update cost_lines set superseded_at = superseded_at"))


async def test_tenant_isolation(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> None:
    a, b = pmo_tenants
    project = await project_for(a)
    await run_erp_import(
        client,
        worker_ctx,
        a,
        project,
        export(tmp_path, "a.xlsx", "sap_cji3_actuals", erp_rows("sap_cji3_actuals", 4)),
        "sap_cji3_actuals",
    )
    await run_erp_import(
        client,
        worker_ctx,
        a,
        project,
        export(tmp_path, "b.xlsx", "sap_budget", erp_rows("sap_budget", 4)),
        "sap_budget",
    )
    async with tenant_session(a) as session:
        element = (await cost.element_totals(session, project))[0].cost_element_id

    for table in (
        "cost_elements",
        "cost_snapshots",
        "cost_snapshot_lines",
        "cost_line_sets",
        "cost_lines",
    ):
        async with tenant_session(a) as session:
            assert (await session.execute(text(f"select count(*) from {table}"))).scalar_one() > 0
        async with tenant_session(b) as session:
            assert (await session.execute(text(f"select count(*) from {table}"))).scalar_one() == 0
    async with tenant_session(b) as session:
        assert await cost.element_totals(session, project) == []
    listing = await client.get(f"/projects/{project}/pmo/cost/elements", headers=bearer(b, CM))
    lines = await client.get(
        f"/pmo/cost-elements/{element}/lines?kind=actual_cost", headers=bearer(b, CM)
    )
    assert (listing.status_code, listing.json()["code"]) == (404, "project_not_found")
    assert (lines.status_code, lines.json()["code"]) == (404, "cost_element_not_found")


async def test_a_file_without_a_project_column_warns_that_it_is_not_filtered(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await project_for(tenant)  # a reference is set, but the file names no project
    path = tmp_path / "budget.csv"
    path.write_text("Cost Element,Amount\nA,10.50\nB,20\n", encoding="utf-8")

    body = await run_erp_import(
        client, worker_ctx, tenant, project, path, "generic_snapshot", record_kind="budget"
    )

    assert counts(body)["imported"] == 2
    assert body["report"]["warnings"] == ["no_erp_project_filter"]
    assert await totals(tenant, project) == {
        "A": {"budget": Decimal("10.50")},
        "B": {"budget": Decimal("20")},
    }


async def test_period_does_not_replace_a_set_with_kinds_it_lacks(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> None:
    """A generic actual-cost period cannot replace a B1 set that also holds invoices and
    receipts (T8-R1): it is refused, and the B1 lines stay current."""
    tenant = pmo_tenants[0]
    project = await project_for(tenant, "sap_b1")
    feb = erp_rows("b1_project_lines", 10, start=date(2025, 2, 1))
    await run_erp_import(
        client,
        worker_ctx,
        tenant,
        project,
        export(tmp_path, "feb.csv", "b1_project_lines", feb),
        "b1_project_lines",
        **FEB,
    )
    actuals = erp_rows("generic_lines", 6, start=date(2025, 1, 10), seed=6)

    body = await run_erp_import(
        client,
        worker_ctx,
        tenant,
        project,
        export(tmp_path, "q1.csv", "generic_lines", actuals, omit=("line_id",)),
        "generic_lines",
        record_kind="actual_cost",
        period_start="2025-01-01",
        period_end="2025-03-31",
    )

    assert (body["status"], body["error_code"]) == ("failed", "period_overlaps")
    assert body["report"]["error_detail"] == {"conflicts": [["2025-02-01", "2025-02-28"]]}
    assert await totals(tenant, project) == expected_totals("b1_project_lines", feb)


async def test_period_replaces_a_set_whose_kinds_it_holds(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    """The reverse: a B1 period holds every kind, so it replaces a generic actual-cost set."""
    tenant = pmo_tenants[0]
    project = await project_for(tenant, "sap_b1")
    actuals = erp_rows("generic_lines", 6, start=date(2025, 2, 1), seed=6)
    first = await run_erp_import(
        client,
        worker_ctx,
        tenant,
        project,
        export(tmp_path, "feb.csv", "generic_lines", actuals, omit=("line_id",)),
        "generic_lines",
        record_kind="actual_cost",
        **FEB,
    )
    assert first["status"] == "done", first
    b1 = erp_rows("b1_project_lines", 30, start=date(2025, 2, 1))

    body = await run_erp_import(
        client,
        worker_ctx,
        tenant,
        project,
        export(tmp_path, "b1.csv", "b1_project_lines", b1),
        "b1_project_lines",
        period_start="2025-02-01",
        period_end="2025-03-31",
    )

    assert body["status"] == "done", body
    assert await totals(tenant, project) == expected_totals("b1_project_lines", b1)
    replaced = await rows(
        owner_engine,
        "select replaced_at from cost_line_sets where import_id = :i",
        i=uuid.UUID(first["id"]),
    )
    assert replaced[0].replaced_at is not None


async def test_keyed_and_period_lines_of_a_kind_cannot_both_be_current(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await project_for(tenant, "oracle_fusion")
    keyed = erp_rows("generic_lines", 6, start=date(2025, 2, 1))
    first = await run_erp_import(
        client,
        worker_ctx,
        tenant,
        project,
        export(tmp_path, "keyed.csv", "generic_lines", keyed),
        "generic_lines",
        record_kind="actual_cost",
        **FEB,  # ignored: the lines have ids
    )
    receipts = await run_erp_import(  # another kind is no conflict
        client,
        worker_ctx,
        tenant,
        project,
        export(tmp_path, "r.csv", "generic_lines", erp_rows("generic_lines", 3, seed=8)),
        "generic_lines",
        record_kind="receipt",
    )
    before = await totals(tenant, project)
    periods = erp_rows("generic_lines", 6, start=date(2025, 3, 1), seed=7)

    body = await run_erp_import(
        client,
        worker_ctx,
        tenant,
        project,
        export(tmp_path, "period.csv", "generic_lines", periods, omit=("line_id",)),
        "generic_lines",
        record_kind="actual_cost",
        **MAR,
    )

    assert first["status"] == "done", first
    assert first["report"]["warnings"] == ["period_ignored"]
    assert receipts["status"] == "done", receipts
    assert (body["status"], body["error_code"]) == ("failed", "mode_conflict")
    assert await totals(tenant, project) == before


async def test_currency_is_judged_against_the_project_currency_now(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> None:
    """A wrong project currency corrected later puts its lines back in the totals, and a
    changed one takes them out (T8-R2); the import's report keeps what it flagged."""
    tenant = pmo_tenants[0]
    wrong = await seed_project(tenant)
    await seed_pmo_settings(tenant, wrong, currency="USD", erp_project_ref=REF)
    budget = erp_rows("sap_budget", 6)
    body = await run_erp_import(
        client,
        worker_ctx,
        tenant,
        wrong,
        export(tmp_path, "a.xlsx", "sap_budget", budget),
        "sap_budget",
    )
    assert body["report"]["flags"] == {"currency_mismatch": 6}
    assert await totals(tenant, wrong) == {}

    await seed_pmo_settings(tenant, wrong, currency="SAR", erp_project_ref=REF)  # USD -> SAR

    assert await totals(tenant, wrong) == expected_totals("sap_budget", budget)
    async with tenant_session(tenant) as session:
        assert await cost.left_out_counts(session, wrong) == {}

    right = await project_for(tenant)
    actuals = erp_rows("sap_cji3_actuals", 5)
    await run_erp_import(
        client,
        worker_ctx,
        tenant,
        right,
        export(tmp_path, "b.xlsx", "sap_cji3_actuals", actuals),
        "sap_cji3_actuals",
    )
    assert await totals(tenant, right) == expected_totals("sap_cji3_actuals", actuals)

    await seed_pmo_settings(tenant, right, currency="USD", erp_project_ref=REF)  # SAR -> USD

    assert await totals(tenant, right) == {}
    async with tenant_session(tenant) as session:
        assert await cost.left_out_counts(session, right) == {"actual_cost.currency_mismatch": 5}


async def test_an_export_with_no_stored_row_never_becomes_the_current_snapshot(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await project_for(tenant)
    budget = erp_rows("sap_budget", 6)
    await run_erp_import(
        client,
        worker_ctx,
        tenant,
        project,
        export(tmp_path, "a.xlsx", "sap_budget", budget),
        "sap_budget",
        as_of_date="2025-03-01",
    )
    elsewhere = erp_rows("sap_budget", 4, erp_project="P-9999")

    body = await run_erp_import(
        client,
        worker_ctx,
        tenant,
        project,
        export(tmp_path, "b.xlsx", "sap_budget", elsewhere),
        "sap_budget",
        as_of_date="2025-04-01",
    )

    assert body["status"] == "done", body
    assert body["report"]["skipped_by_reason"] == {"other_project": 4}
    assert body["report"]["warnings"] == ["empty_snapshot"]
    assert await totals(tenant, project) == expected_totals("sap_budget", budget)
    snapshots = await rows(
        owner_engine, "select as_of from cost_snapshots where project_id = :p", p=project
    )
    assert [s.as_of.isoformat() for s in snapshots] == ["2025-03-01"]


async def posting_dates(owner_engine: AsyncEngine, project: uuid.UUID) -> dict[str, str]:
    found = await rows(
        owner_engine,
        "select erp_line_id, posting_date from cost_lines where project_id = :p",
        p=project,
    )
    return {r.erp_line_id: r.posting_date.isoformat() for r in found}


def lines_file(tmp_path: Path, dates: list[str]) -> Path:
    path = tmp_path / "lines.csv"
    body = "".join(f"L{i},A,{d},10\n" for i, d in enumerate(dates, start=1))
    path.write_text("Line ID,Cost Element,Posting Date,Amount\n" + body, encoding="utf-8")
    return path


async def test_a_day_above_12_reads_the_whole_date_column_day_first(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await project_for(tenant, erp_system="oracle_fusion", ref=None)
    path = tmp_path / "actuals.csv"
    path.write_text(
        "Expenditure Item ID,Task Number,Expenditure Item Date,Burdened Cost in Project Currency\n"
        "E1,A,03/04/2026,10\nE2,A,13/04/2026,20\n",
        encoding="utf-8",
    )

    body = await run_erp_import(client, worker_ctx, tenant, project, path, "fusion_actuals")

    assert counts(body)["imported"] == 2, body
    assert "date_order_assumed" not in body["report"]["warnings"]
    assert await posting_dates(owner_engine, project) == {
        "E1": "2026-04-03",
        "E2": "2026-04-13",
    }


async def test_an_all_ambiguous_date_column_uses_the_profile_order_and_warns(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await project_for(tenant, ref=None)

    body = await run_erp_import(
        client,
        worker_ctx,
        tenant,
        project,
        lines_file(tmp_path, ["03/04/2026", "05/06/2026"]),
        "generic_lines",
        record_kind="actual_cost",
    )

    assert counts(body)["imported"] == 2, body
    assert "date_order_assumed" in body["report"]["warnings"]
    assert body["report"]["warning_details"]["date_order_assumed"] == ["Posting Date"]
    assert await posting_dates(owner_engine, project) == {  # generic_lines: day first
        "L1": "2026-04-03",
        "L2": "2026-06-05",
    }


async def test_the_date_order_option_overrides_the_profile(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await project_for(tenant, ref=None)

    body = await run_erp_import(
        client,
        worker_ctx,
        tenant,
        project,
        lines_file(tmp_path, ["03/04/2026", "05/06/2026"]),
        "generic_lines",
        record_kind="actual_cost",
        date_order="mdy",
    )

    assert counts(body)["imported"] == 2, body
    assert "date_order_assumed" not in body["report"]["warnings"]
    assert await posting_dates(owner_engine, project) == {
        "L1": "2026-03-04",
        "L2": "2026-05-06",
    }


async def test_an_unknown_date_order_option_is_refused(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID], tmp_path: Path
) -> None:
    tenant = pmo_tenants[0]
    project = await project_for(tenant, ref=None)
    response = await upload(
        client,
        token(tenant, CM),
        project,
        "erp",
        lines_file(tmp_path, ["03/04/2026"]),
        profile_key="generic_lines",
        record_kind="actual_cost",
        date_order="dym",
    )

    assert response.status_code == 422
    assert response.json()["code"] == "invalid_option"


async def test_mapping_proposal_with_its_raw_amounts_goes_to_uploaders_only(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> None:
    """An ERP cost import waiting for its mapping holds sample rows of the file, amounts and
    all: a viewer (who cannot confirm the mapping) gets no proposal."""
    tenant = pmo_tenants[0]
    project = await project_for(tenant)
    lines = erp_rows("sap_cji3_actuals", 3)
    path = export(tmp_path, "a.csv", "sap_cji3_actuals", lines)
    response = await upload(
        client, token(tenant, CM), project, "erp", path, profile_key="sap_cji3_actuals"
    )
    assert response.status_code == 202, response.text
    import_id = str(response.json()["import_id"])
    await drain_jobs(worker_ctx)

    by_uploader = {
        role: await shown(client, tenant, import_id, role) for role in ("admin", CM, "project_user")
    }
    body = by_uploader[CM]
    assert body["status"] == "needs_mapping"
    samples = body["mapping_proposal"]["sample_rows"]
    assert samples and all(
        by_uploader[r]["mapping_proposal"] == body["mapping_proposal"] for r in by_uploader
    )
    mapping = body["mapping_proposal"]["mapping"]
    amount_headers = [mapping[f] for f in ("amount_project", "amount_txn") if mapping.get(f)]
    amounts = {row[h] for row in samples for h in amount_headers if row.get(h)}
    assert amounts  # the raw amounts of the file travel in the proposal

    viewer = await client.get(f"/pmo/imports/{import_id}", headers=bearer(tenant, "viewer"))
    assert viewer.status_code == 200, viewer.text
    seen = viewer.json()
    assert seen["status"] == "needs_mapping"
    assert seen["mapping_proposal"] is None
    assert {k: v for k, v in seen.items() if k != "mapping_proposal"} == {
        k: v for k, v in body.items() if k != "mapping_proposal"
    }
    for amount in amounts:
        assert f'"{amount}"' not in viewer.text, amount
    # a viewer who also may upload gets it
    mixed = await client.get(
        f"/pmo/imports/{import_id}", headers=bearer(tenant, "viewer", "project_user")
    )
    assert mixed.json()["mapping_proposal"] == body["mapping_proposal"]
