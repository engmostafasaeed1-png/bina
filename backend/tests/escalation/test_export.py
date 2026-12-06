"""The CSV export: header lines, one row per period, localized headings, audit."""

import csv
import io
import uuid

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.documents.storage import ObjectStore
from tests.escalation.conftest import make_project
from tests.escalation.worked import MANAGER, worked_example
from tests.pmo.conftest import bearer

pytestmark = pytest.mark.usefixtures("oidc_patched", "pmo_tenants")

BOM = "\ufeff"


async def _export(
    client: httpx.AsyncClient, tenant: uuid.UUID, project: uuid.UUID, lang: str = "en"
) -> httpx.Response:
    return await client.get(
        f"/projects/{project}/escalation/export.csv",
        params={"lang": lang},
        headers=bearer(tenant, MANAGER),
    )


def _rows(r: httpx.Response) -> list[list[str]]:
    return list(csv.reader(io.StringIO(r.content.decode("utf-8"))))


async def test_export_rows_and_bom(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant)
    ids = await worked_example(client, tenant, project)
    # a month with no steel value: December 2025 stays, January 2026 has nothing
    r = await client.put(
        f"/projects/{project}/escalation/periods",
        headers=bearer(tenant, MANAGER),
        json=[
            {"month": "2025-11-01", "amount": "10000000"},
            {"month": "2025-12-01", "amount": "2500000"},
            {"month": "2026-01-01", "amount": "1000000"},
        ],
    )
    assert r.status_code == 200, r.text

    r = await _export(client, tenant, project)

    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/csv")
    assert r.headers["cache-control"] == "no-store"
    code = await _project_code(owner_engine, project)
    assert f"escalation-{code}.csv" in r.headers["content-disposition"]
    assert r.content.decode("utf-8").startswith(BOM)
    rows = _rows(r)
    rows[0][0] = rows[0][0].removeprefix(BOM)
    header_lines = [row for row in rows if row and row[0].startswith("#")]
    assert header_lines[:7] == [
        ["# currency: SAR"],
        ["# contract_value: 20000000.0000"],
        ["# base_month: 2025-01-01"],
        ["# lag_months: 0"],
        ["# fixed_portion: 0.2000"],
        ["# threshold: 5.00% (excess only)"],
        ["# cap: none"],
    ]
    assert header_lines[7] == ["# Steel: 0.4000, 120.000000"]
    assert len(header_lines) == 10
    table = [row for row in rows if row and not row[0].startswith("#")]
    heading, data = table[0], table[1:]
    assert heading == [
        "month",
        "amount",
        "Steel",
        "Cement",
        "Diesel",
        "pn",
        "factor",
        "adjustment",
        "cumulative",
        "provisional",
        "capped",
        "revision",
    ]
    assert [row[0] for row in data] == ["2025-11", "2025-12", "2026-01"]
    december = dict(zip(heading, data[1], strict=True))
    assert december["pn"] == "1.080000"
    assert december["adjustment"] == "75000.00"
    assert december["Steel"] == "138.000000"
    assert december["Cement"] == "99.750000"
    assert december["amount"] == "2500000.00"
    january = dict(zip(heading, data[2], strict=True))
    assert january["pn"] == ""
    assert january["adjustment"] == ""
    assert january["factor"] == ""
    assert january["Steel"] == ""  # no value stored for the index month: empty, not 0
    assert january["cumulative"] == "75000.00"
    assert ids  # the series exist


async def _project_code(owner_engine: AsyncEngine, project: uuid.UUID) -> str:
    async with owner_engine.connect() as conn:
        code = (
            await conn.execute(text("select code from projects where id = :p"), {"p": project})
        ).scalar_one()
    return str(code)


async def test_export_arabic_headings(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant)
    await worked_example(client, tenant, project)

    r = await _export(client, tenant, project, lang="ar")

    assert r.status_code == 200
    rows = _rows(r)
    table = [row for row in rows if row and not row[0].lstrip(BOM).startswith("#")]
    assert table[0][0] == "الشهر"
    assert table[0][2] == "Steel-ar"
    assert "month" not in table[0]
    assert table[0][-1] == "التعديل اللاحق"


async def test_export_bad_lang_is_422(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant)

    assert (await _export(client, tenant, project, lang="fr")).status_code == 422


async def test_export_before_setup_is_409(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant)

    r = await _export(client, tenant, project)

    assert r.status_code == 409
    assert r.json()["code"] == "setup_required"


async def test_export_audited(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant)
    await worked_example(client, tenant, project)

    assert (await _export(client, tenant, project)).status_code == 200

    async with owner_engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "select target_type, data from audit_events "
                    "where action = 'escalation.exported' and tenant_id = :t"
                ),
                {"t": tenant},
            )
        ).all()
    assert len(rows) == 1
    assert rows[0][0] == "escalation_contract"
    assert rows[0][1]["lang"] == "en"
    assert rows[0][1]["periods"] == 2


async def test_export_header_with_lag_full_threshold_and_cap_in_arabic(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant)
    await worked_example(
        client,
        tenant,
        project,
        setup={"lag_months": 1, "threshold_mode": "full", "cap_pct": "10"},
    )

    en = [
        r[0] for r in _rows(await _export(client, tenant, project)) if r[0].lstrip(BOM)[:1] == "#"
    ]
    ar = [
        r[0]
        for r in _rows(await _export(client, tenant, project, lang="ar"))
        if r[0].lstrip(BOM)[:1] == "#"
    ]

    assert "# lag_months: 1" in [x.lstrip(BOM) for x in en]
    assert "# threshold: 5.00% (full amount)" in en
    assert "# cap: 10.00%" in en
    assert "# العتبة: 5.00% (المبلغ كاملاً)" in ar
    assert "# الحد الأقصى: 10.00%" in ar
    assert "# أشهر التأخير: 1" in ar


async def test_export_header_without_threshold_or_cap_says_none(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant)
    await worked_example(
        client, tenant, project, setup={"threshold_pct": None, "threshold_mode": None}
    )

    lines = [
        r[0] for r in _rows(await _export(client, tenant, project)) if r[0].lstrip(BOM)[:1] == "#"
    ]

    assert "# threshold: none" in lines
    assert "# cap: none" in lines
