"""Payment periods over HTTP: typed, uploaded as CSV, and the proposal read from PMO costs."""

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.documents.storage import ObjectStore
from app.projects.models import ContractRole
from tests.escalation.conftest import make_project
from tests.pmo.conftest import bearer

pytestmark = pytest.mark.usefixtures("oidc_patched", "pmo_tenants")

MANAGER = "contracts_manager"
USER = "project_user"
VIEWER = "viewer"


async def _setup(
    client: httpx.AsyncClient, tenant: uuid.UUID, project: uuid.UUID, **changes: Any
) -> None:
    ids = []
    for name in ("Steel", "Cement"):
        r = await client.post(
            "/escalation/series",
            headers=bearer(tenant, MANAGER),
            json={"name_en": name, "name_ar": name, "country": "SA"},
        )
        assert r.status_code == 201, r.text
        ids.append(r.json()["id"])
    body = {
        "currency": "SAR",
        "contract_value": "20000000",
        "completion_date": "2026-06-30",
        "base_month": "2025-01-01",
        "fixed_portion": "0.30",
        "items": [{"series_id": ids[0], "weight": "0.40"}, {"series_id": ids[1], "weight": "0.30"}],
        **changes,
    }
    r = await client.put(
        f"/projects/{project}/escalation", headers=bearer(tenant, MANAGER), json=body
    )
    assert r.status_code == 200, r.text


async def _put_periods(
    client: httpx.AsyncClient,
    tenant: uuid.UUID,
    project: uuid.UUID,
    rows: list[dict[str, Any]],
    role: str = MANAGER,
) -> httpx.Response:
    return await client.put(
        f"/projects/{project}/escalation/periods", headers=bearer(tenant, role), json=rows
    )


async def _csv(
    client: httpx.AsyncClient,
    tenant: uuid.UUID,
    project: uuid.UUID,
    data: bytes,
    role: str = USER,
) -> httpx.Response:
    return await client.post(
        f"/projects/{project}/escalation/periods/csv",
        headers=bearer(tenant, role),
        files={"file": ("periods.csv", data, "text/csv")},
    )


async def _stored(owner_engine: AsyncEngine, project: uuid.UUID) -> list[tuple[date, Decimal, str]]:
    async with owner_engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "select p.month, p.amount, p.source from escalation_periods p "
                    "join escalation_contracts c on c.id = p.contract_id "
                    "where c.project_id = :p order by p.month"
                ),
                {"p": project},
            )
        ).all()
    return [(r[0], r[1], r[2]) for r in rows]


async def _audit(owner_engine: AsyncEngine, tenant: uuid.UUID, action: str) -> int:
    async with owner_engine.connect() as conn:
        return int(
            (
                await conn.execute(
                    text("select count(*) from audit_events where tenant_id = :t and action = :a"),
                    {"t": tenant, "a": action},
                )
            ).scalar_one()
        )


async def test_periods_before_setup_409(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant)

    put = await _put_periods(client, tenant, project, [{"month": "2025-02-01", "amount": "1"}])
    up = await _csv(client, tenant, project, b"2025-02,1\n")
    pmo = await client.get(
        f"/projects/{project}/escalation/pmo-periods", headers=bearer(tenant, MANAGER)
    )

    assert (put.status_code, put.json()["code"]) == (409, "setup_required")
    assert (up.status_code, up.json()["code"]) == (409, "setup_required")
    assert (pmo.status_code, pmo.json()["code"]) == (409, "setup_required")


async def test_periods_replace_list(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant)
    await _setup(client, tenant, project)

    first = await _put_periods(
        client,
        tenant,
        project,
        [
            {"month": "2025-03-01", "amount": "300.5", "note": "third"},
            {"month": "2025-02-01", "amount": "200"},
            {"month": "2025-04-01", "amount": "400", "source": "pmo"},
        ],
    )
    second = await _put_periods(
        client,
        tenant,
        project,
        [{"month": "2025-02-01", "amount": "250"}, {"month": "2025-05-01", "amount": "500"}],
    )

    assert first.status_code == 200, first.text
    assert [p["month"] for p in first.json()["contract"]["periods"]] == [
        "2025-02-01",
        "2025-03-01",
        "2025-04-01",
    ]
    assert second.status_code == 200, second.text
    assert await _stored(owner_engine, project) == [
        (date(2025, 2, 1), Decimal("250.0000"), "manual"),
        (date(2025, 5, 1), Decimal("500.0000"), "manual"),
    ]
    assert await _audit(owner_engine, tenant, "escalation.periods_saved") == 2
    cleared = await _put_periods(client, tenant, project, [])
    assert cleared.status_code == 200, cleared.text
    assert await _stored(owner_engine, project) == []


@pytest.mark.parametrize(
    "row",
    [
        {"month": "2025-02-01", "amount": "-1"},
        {"month": "2025-02-01", "amount": "1.00001"},
        {"month": "2025-02-15", "amount": "1"},
    ],
)
async def test_bad_period_422_nothing_changes(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
    row: dict[str, Any],
) -> None:
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant)
    await _setup(client, tenant, project)
    await _put_periods(client, tenant, project, [{"month": "2025-06-01", "amount": "7"}])

    r = await _put_periods(client, tenant, project, [row])

    assert r.status_code == 422, r.text
    assert await _stored(owner_engine, project) == [(date(2025, 6, 1), Decimal("7"), "manual")]


async def test_negative_amount_422(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant)
    await _setup(client, tenant, project)

    r = await _put_periods(client, tenant, project, [{"month": "2025-02-01", "amount": "-5"}])

    assert r.status_code == 422, r.text
    assert await _stored(owner_engine, project) == []


async def test_duplicate_month_422(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant)
    await _setup(client, tenant, project)

    r = await _put_periods(
        client,
        tenant,
        project,
        [{"month": "2025-02-01", "amount": "1"}, {"month": "2025-02-01", "amount": "2"}],
    )

    assert r.status_code == 422, r.text
    assert r.json()["code"] == "duplicate_month"


async def test_viewer_cannot_change_periods(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant)
    await _setup(client, tenant, project)

    r = await _put_periods(
        client, tenant, project, [{"month": "2025-02-01", "amount": "1"}], role=VIEWER
    )

    assert r.status_code == 403, r.text


async def test_periods_csv_upsert_needs_upload_role(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant)
    await _setup(client, tenant, project)
    await _put_periods(
        client,
        tenant,
        project,
        [{"month": "2025-02-01", "amount": "100"}, {"month": "2025-03-01", "amount": "200"}],
    )

    denied = await _csv(client, tenant, project, b"2025-02,999\n", role=VIEWER)
    r = await _csv(client, tenant, project, b"month,amount,note\n2025-03,250,fix\n2025-04,300\n")

    assert denied.status_code == 403, denied.text
    assert r.status_code == 200, r.text
    assert r.json() == {"created": 1, "updated": 1}
    assert await _stored(owner_engine, project) == [
        (date(2025, 2, 1), Decimal("100"), "manual"),
        (date(2025, 3, 1), Decimal("250"), "csv"),
        (date(2025, 4, 1), Decimal("300"), "csv"),
    ]
    assert await _audit(owner_engine, tenant, "escalation.periods_uploaded") == 1


@pytest.mark.parametrize("data", [b"", b"month,amount\n", b"\n\n"])
async def test_csv_without_rows_is_empty_file_nothing_saved(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
    data: bytes,
) -> None:
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant)
    await _setup(client, tenant, project)

    r = await _csv(client, tenant, project, data)

    assert r.status_code == 422, r.text
    assert r.json()["code"] == "csv_invalid"
    assert r.json()["rows"] == [{"row": 0, "error": "empty_file"}]
    assert await _stored(owner_engine, project) == []
    assert await _audit(owner_engine, tenant, "escalation.periods_uploaded") == 0


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (b"2025-01,1,ok\n2025-02,1," + b"n" * 501 + b"\n", {"row": 2, "error": "bad_note"}),
        (b"2025-01,1,a\x00b\n", {"row": 1, "error": "bad_note"}),
        (b"2025-01,1,x" + b"y" * 140_000 + b"\n", {"row": 1, "error": "bad_row"}),
    ],
)
async def test_csv_bad_note_or_oversized_cell_is_422_nothing_saved(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
    data: bytes,
    expected: dict[str, Any],
) -> None:
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant)
    await _setup(client, tenant, project)

    r = await _csv(client, tenant, project, data)

    assert r.status_code == 422, r.text
    assert r.json()["code"] == "csv_invalid"
    assert r.json()["rows"] == [expected]
    assert await _stored(owner_engine, project) == []


async def test_index_csv_without_rows_is_empty_file(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]
) -> None:
    tenant = pmo_tenants[0]
    series = await client.post(
        "/escalation/series",
        headers=bearer(tenant, MANAGER),
        json={"name_en": "Steel", "name_ar": "Steel", "country": "SA"},
    )

    r = await client.post(
        f"/escalation/series/{series.json()['id']}/values/csv",
        headers=bearer(tenant, USER),
        files={"file": ("v.csv", b"month,value,status\n", "text/csv")},
    )

    assert r.status_code == 422, r.text
    assert r.json()["code"] == "csv_invalid"
    assert r.json()["rows"] == [{"row": 0, "error": "empty_file"}]


async def test_csv_bad_rows_save_nothing(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant)
    await _setup(client, tenant, project)

    r = await _csv(client, tenant, project, b"2025-02,100\n2025-03,1.00001\n2025-13,5\n")

    assert r.status_code == 422, r.text
    assert r.json()["rows"] == [{"row": 2, "error": "bad_value"}, {"row": 3, "error": "bad_month"}]
    assert await _stored(owner_engine, project) == []


async def _cost_lines(
    owner_engine: AsyncEngine,
    tenant: uuid.UUID,
    project: uuid.UUID,
    lines: list[tuple[str, str | None, str, str, str, str | None]],
) -> None:
    """Current cost lines: (kind, party, posting date, amount, currency, flag)."""
    async with owner_engine.begin() as conn:

        async def one(sql: str, **values: Any) -> Any:
            return (
                await conn.execute(text(sql), {"t": tenant, "p": project, **values})
            ).scalar_one()

        import_id = await one(
            "insert into pmo_imports (tenant_id, project_id, source_kind, status, created_by) "
            "values (:t, :p, 'erp', 'done', 'u') returning id"
        )
        set_id = await one(
            "insert into cost_line_sets (tenant_id, project_id, import_id, erp_system, mode, "
            "kinds) values (:t, :p, :i, 'sap_s4hana', 'key', "
            "array['supplier_invoice','customer_invoice']) returning id",
            i=import_id,
        )
        element = await one(
            "insert into cost_elements (tenant_id, project_id, erp_system, code) "
            "values (:t, :p, 'sap_s4hana', 'E1') returning id"
        )
        for n, (kind, party, posted, amount, currency, flag) in enumerate(lines):
            await conn.execute(
                text(
                    "insert into cost_lines (tenant_id, project_id, set_id, erp_system, kind, "
                    "erp_line_id, row_hash, cost_element_id, posting_date, party, "
                    "amount_project, project_currency, flag) values (:t, :p, :s, 'sap_s4hana', "
                    ":k, :l, 'h', :e, :d, :party, :a, :c, :f)"
                ),
                {
                    "t": tenant,
                    "p": project,
                    "s": set_id,
                    "k": kind,
                    "l": f"L{n}",
                    "e": element,
                    "d": date.fromisoformat(posted),
                    "party": party,
                    "a": Decimal(amount),
                    "c": currency,
                    "f": flag,
                },
            )


async def _proposal(
    client: httpx.AsyncClient, tenant: uuid.UUID, project: uuid.UUID, role: str = VIEWER
) -> httpx.Response:
    return await client.get(
        f"/projects/{project}/escalation/pmo-periods", headers=bearer(tenant, role)
    )


async def test_pmo_proposal_contractor_uses_customer_invoices(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant, "contractor")
    await _setup(client, tenant, project)
    await _cost_lines(
        owner_engine,
        tenant,
        project,
        [
            ("customer_invoice", "Owner", "2025-11-03", "1000000", "SAR", None),
            ("customer_invoice", "Owner", "2025-11-28", "500000", "SAR", None),
            ("supplier_invoice", "Acme", "2025-11-10", "70000", "SAR", None),
        ],
    )

    r = await _proposal(client, tenant, project)

    assert r.status_code == 200, r.text
    assert r.json() == {
        "rows": [{"month": "2025-11-01", "amount": "1500000.0000", "source": "pmo", "note": None}],
        "skipped_other_currency": 0,
        "skipped_negative_months": [],
    }


async def test_pmo_proposal_employer_filters_party_and_currency(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant, "employer")
    await _setup(client, tenant, project, pmo_party="acme contracting")
    await _cost_lines(
        owner_engine,
        tenant,
        project,
        [
            ("supplier_invoice", "Acme Contracting", "2025-10-05", "100", "SAR", None),
            ("supplier_invoice", "ACME CONTRACTING", "2025-10-20", "50", "SAR", None),
            ("supplier_invoice", "Acme Contracting", "2025-12-01", "70", "SAR", None),
            ("supplier_invoice", "Other Co", "2025-10-06", "9999", "SAR", None),
            ("supplier_invoice", "Acme Contracting", "2025-10-07", "5000", "USD", None),
            ("customer_invoice", "Acme Contracting", "2025-10-08", "8888", "SAR", None),
            (
                "supplier_invoice",
                "Acme Contracting",
                "2025-10-09",
                "4444",
                "SAR",
                "no_project_amount",
            ),
        ],
    )

    r = await _proposal(client, tenant, project)

    assert r.status_code == 200, r.text
    body = r.json()
    assert [(x["month"], x["amount"], x["source"]) for x in body["rows"]] == [
        ("2025-10-01", "150.0000", "pmo"),
        ("2025-12-01", "70.0000", "pmo"),
    ]
    assert body["skipped_other_currency"] == 1


async def test_pmo_proposal_without_party_takes_every_supplier(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    role: ContractRole = "employer_agent"
    project = await make_project(owner_engine, store, tenant, role)
    await _setup(client, tenant, project)
    await _cost_lines(
        owner_engine,
        tenant,
        project,
        [
            ("supplier_invoice", "A", "2025-10-05", "100", "SAR", None),
            ("supplier_invoice", "B", "2025-10-06", "200", "SAR", None),
        ],
    )

    r = await _proposal(client, tenant, project)

    assert [x["amount"] for x in r.json()["rows"]] == ["300.0000"]


async def test_pmo_proposal_writes_nothing(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant, "contractor")
    await _setup(client, tenant, project)
    await _cost_lines(
        owner_engine,
        tenant,
        project,
        [("customer_invoice", "Owner", "2025-11-03", "1000", "SAR", None)],
    )

    r = await _proposal(client, tenant, project)

    assert r.status_code == 200, r.text
    assert len(r.json()["rows"]) == 1
    assert await _stored(owner_engine, project) == []
    assert await _audit(owner_engine, tenant, "escalation.periods_saved") == 0


async def test_pmo_proposal_skips_months_that_net_negative(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await make_project(owner_engine, store, tenant, "contractor")
    await _setup(client, tenant, project)
    await _cost_lines(
        owner_engine,
        tenant,
        project,
        [
            ("customer_invoice", "Owner", "2025-10-03", "100", "SAR", None),
            ("customer_invoice", "Owner", "2025-10-20", "-300", "SAR", None),
            ("customer_invoice", "Owner", "2025-11-03", "100", "SAR", None),
            ("customer_invoice", "Owner", "2025-11-20", "-100", "SAR", None),
        ],
    )

    r = await _proposal(client, tenant, project)

    assert r.status_code == 200, r.text
    body = r.json()
    assert [(x["month"], x["amount"]) for x in body["rows"]] == [("2025-11-01", "0.0000")]
    assert body["skipped_negative_months"] == ["2025-10-01"]
