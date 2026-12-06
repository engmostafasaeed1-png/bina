"""The spec §5.4 worked example, built through the API (shared by the view and export tests)."""

import uuid
from typing import Any

import httpx

from tests.pmo.conftest import bearer

MANAGER = "contracts_manager"

# month -> (steel, cement, diesel) for the base month and the two periods
INDEX_VALUES = {
    "2025-01-01": ("120.0", "95.0", "80.0"),
    "2025-11-01": ("120.0", "95.0", "80.0"),
    "2025-12-01": ("138.0", "99.75", "84.0"),
}
NAMES = ("Steel", "Cement", "Diesel")
WEIGHTS = ("0.40", "0.25", "0.15")


async def worked_example(
    client: httpx.AsyncClient,
    tenant: uuid.UUID,
    project: uuid.UUID,
    *,
    setup: dict[str, Any] | None = None,
    status: str = "final",
    periods: bool = True,
) -> list[str]:
    """Library, setup, index values and the two periods; returns the series ids."""
    existing = await client.get("/escalation/series", headers=bearer(tenant, MANAGER))
    by_name = {s["name_en"]: s["id"] for s in existing.json()}
    ids: list[str] = []
    for i, name in enumerate(NAMES):
        if name in by_name:
            ids.append(by_name[name])
        else:
            r = await client.post(
                "/escalation/series",
                headers=bearer(tenant, MANAGER),
                json={"name_en": name, "name_ar": f"{name}-ar", "country": "SA"},
            )
            assert r.status_code == 201, r.text
            ids.append(r.json()["id"])
        rows = [
            {"month": month, "value": vals[i], "status": status}
            for month, vals in INDEX_VALUES.items()
        ]
        v = await client.put(
            f"/escalation/series/{ids[-1]}/values", headers=bearer(tenant, MANAGER), json=rows
        )
        assert v.status_code == 200, v.text
    body: dict[str, Any] = {
        "currency": "SAR",
        "contract_value": "20000000",
        "completion_date": "2026-06-30",
        "base_month": "2025-01-01",
        "fixed_portion": "0.20",
        "items": [{"series_id": s, "weight": w} for s, w in zip(ids, WEIGHTS, strict=True)],
        "threshold_pct": "5",
        "threshold_mode": "excess",
        **(setup or {}),
    }
    r = await client.put(
        f"/projects/{project}/escalation", headers=bearer(tenant, MANAGER), json=body
    )
    assert r.status_code == 200, r.text
    if periods:
        r = await client.put(
            f"/projects/{project}/escalation/periods",
            headers=bearer(tenant, MANAGER),
            json=[
                {"month": "2025-11-01", "amount": "10000000"},
                {"month": "2025-12-01", "amount": "2500000"},
            ],
        )
        assert r.status_code == 200, r.text
    return ids
