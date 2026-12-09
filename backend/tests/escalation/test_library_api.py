"""The tenant index library over HTTP: series, monthly values, CSV upload, catalogue."""

import uuid
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.documents.storage import ObjectStore
from tests.escalation.conftest import make_project
from tests.licensing.conftest import accept
from tests.pmo.conftest import bearer

pytestmark = pytest.mark.usefixtures("oidc_patched", "pmo_tenants")

MANAGER = "contracts_manager"
USER = "project_user"
VIEWER = "viewer"
SERIES: dict[str, Any] = {
    "name_en": "Steel rebar",
    "name_ar": "حديد التسليح",
    "country": "SA",
    "source": "GASTAT",
    "unit": "index",
    "catalogue_key": "sa_gastat_steel_rebar",
}


async def _series(client: httpx.AsyncClient, tenant: uuid.UUID, **changes: Any) -> dict[str, Any]:
    r = await client.post(
        "/escalation/series", headers=bearer(tenant, MANAGER), json={**SERIES, **changes}
    )
    assert r.status_code == 201, r.text
    body: dict[str, Any] = r.json()
    return body


async def _put_values(
    client: httpx.AsyncClient,
    tenant: uuid.UUID,
    series: str,
    values: list[dict[str, Any]],
    role: str = MANAGER,
) -> httpx.Response:
    return await client.put(
        f"/escalation/series/{series}/values", headers=bearer(tenant, role), json=values
    )


async def _csv(
    client: httpx.AsyncClient,
    tenant: uuid.UUID,
    series: str,
    data: bytes,
    role: str = USER,
) -> httpx.Response:
    return await client.post(
        f"/escalation/series/{series}/values/csv",
        headers=bearer(tenant, role),
        files={"file": ("values.csv", data, "text/csv")},
    )


async def _values(client: httpx.AsyncClient, tenant: uuid.UUID, series: str) -> list[Any]:
    r = await client.get(f"/escalation/series/{series}/values", headers=bearer(tenant, VIEWER))
    assert r.status_code == 200, r.text
    rows: list[Any] = r.json()
    return rows


async def test_viewer_reads_cannot_write(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]
) -> None:
    tenant = pmo_tenants[0]
    series = await _series(client, tenant)
    headers = bearer(tenant, VIEWER)

    assert (await client.get("/escalation/series", headers=headers)).status_code == 200
    assert (await client.get("/escalation/catalogue", headers=headers)).status_code == 200
    assert (
        await client.post("/escalation/series", headers=headers, json=SERIES)
    ).status_code == 403
    assert (
        await client.patch(f"/escalation/series/{series['id']}", headers=headers, json=SERIES)
    ).status_code == 403
    assert (
        await client.delete(f"/escalation/series/{series['id']}", headers=headers)
    ).status_code == 403
    assert (await _put_values(client, tenant, series["id"], [], VIEWER)).status_code == 403
    # A project user uploads files but does not change the library by hand.
    assert (
        await client.post("/escalation/series", headers=bearer(tenant, USER), json=SERIES)
    ).status_code == 403


async def test_series_roundtrip_and_latest_value(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]
) -> None:
    tenant = pmo_tenants[0]
    series = await _series(client, tenant)
    saved = await _put_values(
        client,
        tenant,
        series["id"],
        [
            {"month": "2025-01-01", "value": "120.5", "status": "final"},
            {"month": "2025-03-01", "value": "123", "status": "provisional", "note": "flash"},
        ],
    )
    assert saved.status_code == 200, saved.text
    assert saved.json() == {"created": 2, "updated": 0}

    renamed = await client.patch(
        f"/escalation/series/{series['id']}",
        headers=bearer(tenant, MANAGER),
        json={**SERIES, "name_en": "Steel rebar 2"},
    )
    listed = await client.get("/escalation/series", headers=bearer(tenant, VIEWER))

    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name_en"] == "Steel rebar 2"
    [row] = listed.json()
    assert row["name_en"] == "Steel rebar 2"
    assert row["latest_month"] == "2025-03-01"
    assert Decimal(row["latest_value"]) == Decimal("123")
    assert row["latest_status"] == "provisional"
    values = await _values(client, tenant, series["id"])
    assert [v["month"] for v in values] == ["2025-01-01", "2025-03-01"]
    assert Decimal(values[0]["value"]) == Decimal("120.5")
    assert values[1]["note"] == "flash"
    assert values[1]["provisional_value"] is None


async def test_series_without_values_has_no_latest(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]
) -> None:
    tenant = pmo_tenants[0]
    await _series(client, tenant)

    [row] = (await client.get("/escalation/series", headers=bearer(tenant, VIEWER))).json()

    assert row["latest_month"] is None
    assert row["latest_value"] is None
    assert row["latest_status"] is None


async def test_series_validation(client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]) -> None:
    tenant = pmo_tenants[0]
    headers = bearer(tenant, MANAGER)
    await _series(client, tenant)

    unknown = await client.post(
        "/escalation/series", headers=headers, json={**SERIES, "catalogue_key": "nope"}
    )
    country = await client.post(
        "/escalation/series", headers=headers, json={**SERIES, "name_en": "x", "country": "FR"}
    )
    taken = await client.post("/escalation/series", headers=headers, json=SERIES)

    assert unknown.status_code == 422
    assert unknown.json()["code"] == "unknown_catalogue_key"
    assert country.status_code == 422
    assert taken.status_code == 409
    assert taken.json()["code"] == "series_name_taken"


async def test_series_of_another_tenant_is_404(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]
) -> None:
    series = await _series(client, pmo_tenants[0])
    other = bearer(pmo_tenants[1], MANAGER)

    assert (await client.get("/escalation/series", headers=other)).json() == []
    r = await client.delete(f"/escalation/series/{series['id']}", headers=other)

    assert r.status_code == 404
    assert r.json()["code"] == "series_not_found"


async def test_catalogue_names_only(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]
) -> None:
    r = await client.get("/escalation/catalogue", headers=bearer(pmo_tenants[0], VIEWER))

    assert r.status_code == 200
    entries = r.json()
    assert {e["key"] for e in entries} == {
        "sa_gastat_steel_rebar",
        "sa_gastat_cement",
        "sa_gastat_ready_mix",
        "sa_gastat_diesel",
        "eg_capmas_steel",
        "eg_capmas_cement",
        "sa_sama_usd",
        "eg_cbe_usd",
        "ae_construction_materials",
        "qa_construction_materials",
    }
    for e in entries:
        assert e["verify_source"] is True
        assert set(e) == {
            "key",
            "name_en",
            "name_ar",
            "country",
            "source",
            "unit",
            "verify_source",
        }
        assert "require" not in (e["name_en"] + e["source"]).lower()


async def test_csv_upload_upserts(client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]) -> None:
    tenant = pmo_tenants[0]
    series = await _series(client, tenant)
    first = b"month,value,status\n2025-01,100,final\n2025-02,101,final\n2025-03,102,provisional\n"
    second = (
        b"month,value,status\n2025-01,100,final\n2025-02,101.5,final\n2025-03,102,provisional\n"
    )

    one = await _csv(client, tenant, series["id"], first)
    two = await _csv(client, tenant, series["id"], second)

    assert one.status_code == 200, one.text
    assert one.json() == {"created": 3, "updated": 0}
    assert two.status_code == 200, two.text
    assert two.json() == {"created": 0, "updated": 1}
    values = await _values(client, tenant, series["id"])
    assert [Decimal(v["value"]) for v in values] == [
        Decimal("100"),
        Decimal("101.5"),
        Decimal("102"),
    ]


async def test_csv_invalid_saves_nothing(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]
) -> None:
    tenant = pmo_tenants[0]
    series = await _series(client, tenant)

    r = await _csv(client, tenant, series["id"], b"2025-01,100\n2025-02,abc\n2025-03,102\n")

    assert r.status_code == 422, r.text
    assert r.json()["code"] == "csv_invalid"
    assert r.json()["rows"] == [{"row": 2, "error": "bad_value"}]
    assert await _values(client, tenant, series["id"]) == []


async def test_csv_upload_needs_upload_role(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]
) -> None:
    tenant = pmo_tenants[0]
    series = await _series(client, tenant)

    r = await _csv(client, tenant, series["id"], b"2025-01,100\n", VIEWER)

    assert r.status_code == 403
    assert await _values(client, tenant, series["id"]) == []


async def test_csv_too_large(client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]) -> None:
    tenant = pmo_tenants[0]
    series = await _series(client, tenant)

    small = await _csv(client, tenant, series["id"], b"2025-01,1\n" + b"#" * (1024 * 1024))
    huge = await _csv(client, tenant, series["id"], b"2025-01,1\n" + b"#" * (3 * 1024 * 1024))

    for r in (small, huge):
        assert r.status_code == 413, r.text
        assert r.json()["code"] == "file_too_large"


async def test_csv_for_unknown_series_is_404(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]
) -> None:
    r = await _csv(client, pmo_tenants[0], str(uuid.uuid4()), b"2025-01,100\n")

    assert r.status_code == 404
    assert r.json()["code"] == "series_not_found"


async def test_provisional_replaced_by_final_keeps_old(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]
) -> None:
    tenant = pmo_tenants[0]
    series = await _series(client, tenant)
    month = "2025-12-01"
    await _put_values(
        client, tenant, series["id"], [{"month": month, "value": "138.0", "status": "provisional"}]
    )

    r = await _put_values(
        client, tenant, series["id"], [{"month": month, "value": "139.2", "status": "final"}]
    )

    assert r.json() == {"created": 0, "updated": 1}
    [row] = await _values(client, tenant, series["id"])
    assert Decimal(row["value"]) == Decimal("139.2")
    assert row["status"] == "final"
    assert Decimal(row["provisional_value"]) == Decimal("138.000000")


async def test_provisional_made_final_unchanged_keeps_no_old_figure(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]
) -> None:
    tenant = pmo_tenants[0]
    series = await _series(client, tenant)
    month = "2025-12-01"
    await _put_values(
        client, tenant, series["id"], [{"month": month, "value": "138", "status": "provisional"}]
    )

    await _put_values(
        client, tenant, series["id"], [{"month": month, "value": "138", "status": "final"}]
    )

    [row] = await _values(client, tenant, series["id"])
    assert row["status"] == "final"
    assert row["provisional_value"] is None


async def test_final_cannot_become_provisional(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]
) -> None:
    tenant = pmo_tenants[0]
    series = await _series(client, tenant)
    await _put_values(
        client,
        tenant,
        series["id"],
        [{"month": "2025-01-01", "value": "100", "status": "final"}],
    )

    r = await _put_values(
        client,
        tenant,
        series["id"],
        [
            {"month": "2025-02-01", "value": "101", "status": "final"},
            {"month": "2025-01-01", "value": "99", "status": "provisional"},
        ],
    )
    via_csv = await _csv(client, tenant, series["id"], b"2025-01,99,provisional\n")

    assert r.status_code == 409, r.text
    assert r.json()["code"] == "already_final"
    assert via_csv.status_code == 409
    values = await _values(client, tenant, series["id"])
    assert [(v["month"], v["status"]) for v in values] == [("2025-01-01", "final")]
    assert Decimal(values[0]["value"]) == Decimal("100")


@pytest.mark.parametrize(
    "value",
    ["0", "-1", "1.1234567", "1000000000000"],
)
async def test_bad_values_refused(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID], value: str
) -> None:
    tenant = pmo_tenants[0]
    series = await _series(client, tenant)

    r = await _put_values(
        client, tenant, series["id"], [{"month": "2025-01-01", "value": value, "status": "final"}]
    )

    assert r.status_code == 422, r.text
    assert await _values(client, tenant, series["id"]) == []


async def test_month_must_be_day_one_and_unique(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]
) -> None:
    tenant = pmo_tenants[0]
    series = await _series(client, tenant)

    mid = await _put_values(
        client, tenant, series["id"], [{"month": "2025-01-15", "value": "1", "status": "final"}]
    )
    twice = await _put_values(
        client,
        tenant,
        series["id"],
        [
            {"month": "2025-01-01", "value": "1", "status": "final"},
            {"month": "2025-01-01", "value": "2", "status": "final"},
        ],
    )

    assert mid.status_code == 422
    assert twice.status_code == 422
    assert twice.json()["code"] == "duplicate_month"


async def test_delete_series(client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]) -> None:
    tenant = pmo_tenants[0]
    series = await _series(client, tenant)
    await _put_values(
        client, tenant, series["id"], [{"month": "2025-01-01", "value": "1", "status": "final"}]
    )

    r = await client.delete(f"/escalation/series/{series['id']}", headers=bearer(tenant, MANAGER))

    assert r.status_code == 204
    assert (await client.get("/escalation/series", headers=bearer(tenant, VIEWER))).json() == []


async def test_delete_series_in_use_409(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    series = await _series(client, tenant)
    project = await make_project(owner_engine, store, tenant)
    async with owner_engine.begin() as conn:
        contract = (
            await conn.execute(
                text(
                    "insert into escalation_contracts (tenant_id, project_id, currency, "
                    "contract_value, completion_date, base_month, fixed_portion, created_by) "
                    "values (:t, :p, 'SAR', 1000, '2027-01-01', '2025-01-01', 0.2, 'u') "
                    "returning id"
                ),
                {"t": tenant, "p": project},
            )
        ).scalar_one()
        await conn.execute(
            text(
                "insert into escalation_formula_items (tenant_id, contract_id, position, "
                "series_id, weight) values (:t, :c, 1, :s, 0.8)"
            ),
            {"t": tenant, "c": contract, "s": series["id"]},
        )

    r = await client.delete(f"/escalation/series/{series['id']}", headers=bearer(tenant, MANAGER))

    assert r.status_code == 409, r.text
    assert r.json()["code"] == "series_in_use"
    assert len((await client.get("/escalation/series", headers=bearer(tenant, VIEWER))).json()) == 1


@pytest.mark.real_licence
async def test_needs_licence(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    lic_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
) -> None:
    tenant = pmo_tenants[0]
    await accept(tenant, modules=["pmo"], starts_on="2026-01-01", ends_on="2099-12-31")
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "insert into licence_seats (tenant_id, user_id, seat_key, assigned_by) "
                "values (:t, 'user-1', 'pooled', 'u1')"
            ),
            {"t": tenant},
        )

    r = await client.get("/escalation/series", headers=bearer(tenant, MANAGER))
    c = await client.get("/escalation/catalogue", headers=bearer(tenant, MANAGER))

    assert r.status_code == 403, r.text
    assert r.json()["code"] == "module_not_licensed"
    assert c.status_code == 403


async def test_audit_has_no_personal_data(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = pmo_tenants[0]
    series = await _series(client, tenant)
    await _put_values(
        client, tenant, series["id"], [{"month": "2025-01-01", "value": "1", "status": "final"}]
    )
    await _csv(client, tenant, series["id"], b"2025-02,2\n")
    await client.delete(f"/escalation/series/{series['id']}", headers=bearer(tenant, MANAGER))

    async with owner_engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "select action, data from audit_events where tenant_id = :t "
                    "and action like 'escalation.%' order by at, id"
                ),
                {"t": tenant},
            )
        ).all()

    assert [r[0] for r in rows] == [
        "escalation.series_saved",
        "escalation.values_saved",
        "escalation.values_uploaded",
        "escalation.series_deleted",
    ]
    for _, data in rows:
        assert set(data or {}) <= {"series_id", "created", "updated"}
    assert rows[1][1] == {"series_id": series["id"], "created": 1, "updated": 0}
    assert rows[2][1] == {"series_id": series["id"], "created": 1, "updated": 0}


async def test_editing_a_value_without_a_note_keeps_its_note(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]
) -> None:
    tenant = pmo_tenants[0]
    series = await _series(client, tenant)
    await _put_values(
        client,
        tenant,
        series["id"],
        [{"month": "2025-01-01", "value": "100", "status": "final", "note": "demo"}],
    )

    r = await _put_values(
        client, tenant, series["id"], [{"month": "2025-01-01", "value": "101", "status": "final"}]
    )

    assert r.status_code == 200, r.text
    [row] = await _values(client, tenant, series["id"])
    assert Decimal(row["value"]) == Decimal("101")
    assert row["note"] == "demo"


async def test_an_empty_note_clears_the_note(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]
) -> None:
    tenant = pmo_tenants[0]
    series = await _series(client, tenant)
    await _put_values(
        client,
        tenant,
        series["id"],
        [{"month": "2025-01-01", "value": "100", "status": "final", "note": "demo"}],
    )

    r = await _put_values(
        client,
        tenant,
        series["id"],
        [{"month": "2025-01-01", "value": "100", "status": "final", "note": "  "}],
    )

    assert r.status_code == 200, r.text
    assert r.json()["updated"] == 1
    [row] = await _values(client, tenant, series["id"])
    assert row["note"] is None
