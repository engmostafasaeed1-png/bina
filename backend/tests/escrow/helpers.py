"""Shared set-up for the draw and warning tests: an employer project with an escrow account,
stages, certificates and typed-in progress, all through the HTTP API."""

import uuid
from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncEngine

from app.documents.storage import ObjectStore
from tests.escrow.conftest import developer_project
from tests.pmo.conftest import bearer

MANAGER = "contracts_manager"
ACCOUNT: dict[str, Any] = {
    "regime": "sa_wafi",
    "licence_number": "WAFI-2026-001",
    "bank_name": "Al Rajhi",
    "account_last4": "4321",
    "sellable_value": "120000000",
}


def share_stage(
    name: str, threshold: str, share: str, wbs_code: str | None = None, **extra: Any
) -> dict[str, Any]:
    return {
        "name": name,
        "threshold_pct": threshold,
        "release_kind": "cumulative_share",
        "release_share_pct": share,
        "wbs_code": wbs_code,
        **extra,
    }


def fixed_stage(name: str, threshold: str, amount: str) -> dict[str, Any]:
    return {
        "name": name,
        "threshold_pct": threshold,
        "release_kind": "fixed_amount",
        "release_amount": amount,
    }


async def escrow_project(
    client: httpx.AsyncClient,
    owner_engine: AsyncEngine,
    store: ObjectStore,
    tenant: uuid.UUID,
    stages: list[dict[str, Any]],
    scope: list[str] | None = None,
) -> tuple[uuid.UUID, list[dict[str, Any]]]:
    """An employer project with an account and ``stages``; returns the project and the stages."""
    project = await developer_project(owner_engine, store, tenant)
    account = {**ACCOUNT, "scope_wbs": scope or []}
    r = await client.put(
        f"/projects/{project}/escrow", headers=bearer(tenant, MANAGER), json=account
    )
    assert r.status_code == 200, r.text
    r = await client.put(
        f"/projects/{project}/escrow/stages", headers=bearer(tenant, MANAGER), json=stages
    )
    assert r.status_code == 200, r.text
    return project, r.json()["stages"]


async def add_certificate(
    client: httpx.AsyncClient,
    tenant: uuid.UUID,
    project: uuid.UUID,
    pct: str,
    wbs_code: str | None = None,
) -> str:
    r = await client.post(
        f"/projects/{project}/escrow/certificates",
        headers=bearer(tenant, MANAGER),
        json={
            "issued_on": "2026-06-01",
            "issued_by": "Engineer",
            "certified_pct": pct,
            "wbs_code": wbs_code,
        },
    )
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


async def add_expected(
    client: httpx.AsyncClient,
    tenant: uuid.UUID,
    project: uuid.UUID,
    pct: str,
    wbs_code: str | None = None,
) -> None:
    r = await client.post(
        f"/projects/{project}/escrow/manual-progress",
        headers=bearer(tenant, MANAGER),
        json={"as_of": "2026-06-01", "expected_pct": pct, "wbs_code": wbs_code},
    )
    assert r.status_code == 201, r.text
