"""Escrow setup, stages, certificates, files and manual progress over HTTP, on real rows."""

import uuid
from datetime import datetime
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.documents.storage import ObjectStore
from tests.escrow.conftest import developer_project
from tests.pmo.conftest import bearer, seed_project

pytestmark = pytest.mark.usefixtures("oidc_patched", "pmo_tenants")

MANAGER = "contracts_manager"
ACCOUNT: dict[str, Any] = {
    "regime": "sa_wafi",
    "licence_number": "WAFI-2026-001",
    "licence_date": "2026-03-01",
    "bank_name": "Al Rajhi",
    "account_last4": "4321",
    "sellable_value": "120000000",
    "scope_wbs": ["TWR"],
}


def _stage(name: str, threshold: str, share: str, **extra: Any) -> dict[str, Any]:
    return {
        "name": name,
        "threshold_pct": threshold,
        "release_kind": "cumulative_share",
        "release_share_pct": share,
        **extra,
    }


async def _setup(
    client: httpx.AsyncClient, tenant: uuid.UUID, project: uuid.UUID, role: str = MANAGER
) -> httpx.Response:
    return await client.put(
        f"/projects/{project}/escrow", headers=bearer(tenant, role), json=ACCOUNT
    )


async def _put_stages(
    client: httpx.AsyncClient, tenant: uuid.UUID, project: uuid.UUID, stages: list[dict[str, Any]]
) -> httpx.Response:
    return await client.put(
        f"/projects/{project}/escrow/stages", headers=bearer(tenant, MANAGER), json=stages
    )


@pytest.mark.parametrize("role", ["contractor", "employer_agent"])
async def test_not_employer_project_is_404(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
    role: str,
) -> None:
    tenant = pmo_tenants[0]
    project = await developer_project(owner_engine, store, tenant, role)

    for call in (
        client.get(f"/projects/{project}/escrow", headers=bearer(tenant, MANAGER)),
        client.put(f"/projects/{project}/escrow", headers=bearer(tenant, MANAGER), json=ACCOUNT),
        client.put(f"/projects/{project}/escrow/stages", headers=bearer(tenant, MANAGER), json=[]),
    ):
        r = await call
        assert r.status_code == 404, r.text
        assert r.json()["code"] == "escrow_not_available"


async def test_contractor_project_is_404(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)  # the default contract role is contractor

    r = await client.get(f"/projects/{project}/escrow", headers=bearer(tenant, MANAGER))

    assert r.status_code == 404
    assert r.json()["code"] == "escrow_not_available"


async def test_employer_agent_project_is_404(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await developer_project(owner_engine, store, tenant, "employer_agent")

    r = await client.get(f"/projects/{project}/escrow", headers=bearer(tenant, MANAGER))

    assert r.status_code == 404
    assert r.json()["code"] == "escrow_not_available"


async def test_no_account_is_an_empty_view(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await developer_project(owner_engine, store, tenant)

    r = await client.get(f"/projects/{project}/escrow", headers=bearer(tenant, "viewer"))

    assert r.status_code == 200, r.text
    body = r.json()
    assert body["account"] is None and body["stages"] == [] and body["certificates"] == []
    assert body["expected"]["source"] == "none" and body["expected"]["nodes"] == []
    assert body["expected"]["total"]["expected_pct"] is None
    assert body["warnings"] == [] and body["money"] is None


async def test_viewer_reads_cannot_write(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await developer_project(owner_engine, store, tenant)
    assert (await _setup(client, tenant, project)).status_code == 200

    read = await client.get(f"/projects/{project}/escrow", headers=bearer(tenant, "viewer"))
    assert read.status_code == 200
    assert read.json()["account"]["licence_number"] == "WAFI-2026-001"

    viewer = bearer(tenant, "viewer")
    writes = [
        client.put(f"/projects/{project}/escrow", headers=viewer, json=ACCOUNT),
        client.put(f"/projects/{project}/escrow/stages", headers=viewer, json=[]),
        client.post(
            f"/projects/{project}/escrow/certificates",
            headers=viewer,
            json={"issued_on": "2026-05-01", "issued_by": "Eng", "certified_pct": "10"},
        ),
        client.post(
            f"/projects/{project}/escrow/manual-progress",
            headers=viewer,
            json={"as_of": "2026-05-01", "expected_pct": "10"},
        ),
        client.post(
            f"/projects/{project}/escrow/files",
            headers=viewer,
            data={"kind": "certificate"},
            files={"file": ("c.pdf", b"x", "application/pdf")},
        ),
    ]
    for call in writes:
        r = await call
        assert r.status_code == 403, r.text


async def test_save_account_and_stages_roundtrip(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await developer_project(owner_engine, store, tenant)

    saved = await _setup(client, tenant, project)
    assert saved.status_code == 200, saved.text
    account = saved.json()["account"]
    assert account["regime"] == "sa_wafi" and account["account_last4"] == "4321"
    assert account["currency"] == "SAR" and account["scope_wbs"] == ["TWR"]
    assert account["waiting_days"] == 30 and float(account["sales_ahead_points"]) == 20

    # An update changes the one account; it never makes a second.
    again = await client.put(
        f"/projects/{project}/escrow",
        headers=bearer(tenant, MANAGER),
        json={**ACCOUNT, "bank_name": "SNB", "waiting_days": 45},
    )
    assert again.status_code == 200
    assert again.json()["account"]["id"] == account["id"]
    assert again.json()["account"]["bank_name"] == "SNB"
    assert again.json()["account"]["waiting_days"] == 45

    stages = [
        _stage("Foundations", "20", "30"),
        {
            "name": "Structure",
            "wbs_code": "TWR.STR",
            "threshold_pct": "60",
            "release_kind": "fixed_amount",
            "release_amount": "5000000",
        },
    ]
    r = await _put_stages(client, tenant, project, stages)
    assert r.status_code == 200, r.text
    got = r.json()["stages"]
    assert [(s["position"], s["name"]) for s in got] == [(1, "Foundations"), (2, "Structure")]
    assert got[0]["release_share_pct"] is not None and got[0]["release_amount"] is None
    assert got[1]["release_share_pct"] is None and got[1]["wbs_code"] == "TWR.STR"

    read = await client.get(f"/projects/{project}/escrow", headers=bearer(tenant, "viewer"))
    assert [s["id"] for s in read.json()["stages"]] == [s["id"] for s in got]

    async with owner_engine.connect() as conn:
        actions = (
            (
                await conn.execute(
                    text(
                        "select action from audit_events where tenant_id = :t "
                        "and action like 'escrow.%' order by at"
                    ),
                    {"t": tenant},
                )
            )
            .scalars()
            .all()
        )
    assert actions == ["escrow.account_saved", "escrow.account_saved", "escrow.stages_saved"]


async def test_account_requires_licence_and_bank(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await developer_project(owner_engine, store, tenant)
    for missing in ("licence_number", "bank_name"):
        body = {k: v for k, v in ACCOUNT.items() if k != missing}
        r = await client.put(
            f"/projects/{project}/escrow", headers=bearer(tenant, MANAGER), json=body
        )
        assert r.status_code == 422, missing


async def test_last4_rejects_full_iban(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await developer_project(owner_engine, store, tenant)
    iban = "SA0380000000608010167519"

    r = await client.put(
        f"/projects/{project}/escrow",
        headers=bearer(tenant, MANAGER),
        json={**ACCOUNT, "account_last4": iban},
    )

    assert r.status_code == 422
    assert iban not in r.text  # the answer does not echo it either
    async with owner_engine.connect() as conn:
        assert (
            await conn.execute(
                text("select count(*) from escrow_accounts where tenant_id = :t"), {"t": tenant}
            )
        ).scalar_one() == 0
        stored = (
            await conn.execute(
                text(
                    "select count(*) from audit_events where tenant_id = :t and data::text like :v"
                ),
                {"t": tenant, "v": f"%{iban}%"},
            )
        ).scalar_one()
    assert stored == 0


async def _draw(
    owner_engine: AsyncEngine, tenant: uuid.UUID, account: str, stage: str, status: str
) -> None:
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "insert into escrow_draws (tenant_id, account_id, stage_id, status, "
                "requested_amount, created_by) values (:t, :a, :s, :st, 1000, 'u')"
            ),
            {"t": tenant, "a": account, "s": stage, "st": status},
        )


async def test_stage_with_draw_cannot_change_release(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await developer_project(owner_engine, store, tenant)
    account = (await _setup(client, tenant, project)).json()["account"]["id"]
    first = (await _put_stages(client, tenant, project, [_stage("A", "20", "30")])).json()
    stage = first["stages"][0]
    await _draw(owner_engine, tenant, account, stage["id"], "submitted")

    changed = await _put_stages(client, tenant, project, [_stage("A", "20", "35", id=stage["id"])])
    assert changed.status_code == 409, changed.text
    assert changed.json()["code"] == "stage_has_draw"

    removed = await _put_stages(client, tenant, project, [])
    assert removed.status_code == 409
    assert removed.json()["code"] == "stage_has_draw"

    # Name, threshold and position are free to change.
    ok = await _put_stages(
        client,
        tenant,
        project,
        [_stage("New first", "5", "10"), _stage("A renamed", "25", "30", id=stage["id"])],
    )
    assert ok.status_code == 200, ok.text
    assert [s["name"] for s in ok.json()["stages"]] == ["New first", "A renamed"]
    assert ok.json()["stages"][1]["id"] == stage["id"]


async def test_stage_with_rejected_draw_release_can_change(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await developer_project(owner_engine, store, tenant)
    account = (await _setup(client, tenant, project)).json()["account"]["id"]
    stage = (await _put_stages(client, tenant, project, [_stage("A", "20", "30")])).json()[
        "stages"
    ][0]
    await _draw(owner_engine, tenant, account, stage["id"], "rejected")

    r = await _put_stages(client, tenant, project, [_stage("A", "20", "35", id=stage["id"])])

    assert r.status_code == 200, r.text
    assert float(r.json()["stages"][0]["release_share_pct"]) == 35


async def test_reordering_stages_does_not_collide(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await developer_project(owner_engine, store, tenant)
    await _setup(client, tenant, project)
    first = (
        await _put_stages(
            client,
            tenant,
            project,
            [_stage("A", "10", "10"), _stage("B", "20", "20"), _stage("C", "30", "30")],
        )
    ).json()["stages"]
    a, b, c = first

    r = await _put_stages(
        client,
        tenant,
        project,
        [
            _stage("C", "30", "30", id=c["id"]),
            _stage("A", "10", "10", id=a["id"]),
            _stage("D", "40", "40"),
        ],
    )

    assert r.status_code == 200, r.text
    got = r.json()["stages"]
    assert [(s["position"], s["name"]) for s in got] == [(1, "C"), (2, "A"), (3, "D")]
    assert got[0]["id"] == c["id"] and got[1]["id"] == a["id"]
    assert b["id"] not in {s["id"] for s in got}


async def test_unknown_stage_id_is_refused(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await developer_project(owner_engine, store, tenant)
    await _setup(client, tenant, project)

    r = await _put_stages(client, tenant, project, [_stage("A", "10", "10", id=str(uuid.uuid4()))])

    assert r.status_code == 422
    assert r.json()["code"] == "unknown_stage"


async def test_stages_need_an_account(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await developer_project(owner_engine, store, tenant)

    r = await _put_stages(client, tenant, project, [_stage("A", "10", "10")])

    assert r.status_code == 409
    assert r.json()["code"] == "no_account"


async def test_certificate_file_upload_and_download(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await developer_project(owner_engine, store, tenant)
    await _setup(client, tenant, project)
    content = b"%PDF-1.4 certificate of completion"

    up = await client.post(
        f"/projects/{project}/escrow/files",
        headers=bearer(tenant, MANAGER),
        data={"kind": "certificate"},
        files={"file": ("cert 1.pdf", content, "application/pdf")},
    )
    assert up.status_code == 201, up.text
    file = up.json()
    assert file["kind"] == "certificate" and file["filename"] == "cert 1.pdf"
    assert file["size_bytes"] == len(content)
    async with owner_engine.connect() as conn:
        key = (
            await conn.execute(
                text("select storage_key from escrow_files where id = :i"), {"i": file["id"]}
            )
        ).scalar_one()
    assert key.startswith(f"{tenant}/escrow/{project}/")
    assert await store.get(key) == content

    cert = await client.post(
        f"/projects/{project}/escrow/certificates",
        headers=bearer(tenant, MANAGER),
        json={
            "issued_on": "2026-05-01",
            "issued_by": "Consulting engineer",
            "wbs_code": "TWR.STR",
            "certified_pct": "42.5",
            "file_id": file["id"],
        },
    )
    assert cert.status_code == 201, cert.text
    assert cert.json()["file_id"] == file["id"]
    listed = (
        await client.get(f"/projects/{project}/escrow", headers=bearer(tenant, "viewer"))
    ).json()["certificates"]
    assert [c["id"] for c in listed] == [cert.json()["id"]]
    assert float(listed[0]["certified_pct"]) == 42.5

    down = await client.get(f"/escrow/files/{file['id']}", headers=bearer(tenant, "viewer"))
    assert down.status_code == 200
    assert down.content == content
    assert down.headers["content-disposition"].startswith("attachment")
    assert down.headers["cache-control"] == "no-store"
    assert down.headers["x-content-type-options"] == "nosniff"

    async with owner_engine.connect() as conn:
        actions = (
            (
                await conn.execute(
                    text(
                        "select action from audit_events where tenant_id = :t "
                        "and action = 'escrow.certificate_added'"
                    ),
                    {"t": tenant},
                )
            )
            .scalars()
            .all()
        )
    assert actions == ["escrow.certificate_added"]


async def test_certificate_refuses_a_file_of_another_project(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    one = await developer_project(owner_engine, store, tenant)
    two = await developer_project(owner_engine, store, tenant)
    await _setup(client, tenant, one)
    await _setup(client, tenant, two)
    up = await client.post(
        f"/projects/{two}/escrow/files",
        headers=bearer(tenant, MANAGER),
        data={"kind": "evidence"},
        files={"file": ("e.pdf", b"x", "application/pdf")},
    )

    r = await client.post(
        f"/projects/{one}/escrow/certificates",
        headers=bearer(tenant, MANAGER),
        json={
            "issued_on": "2026-05-01",
            "issued_by": "Eng",
            "certified_pct": "10",
            "file_id": up.json()["id"],
        },
    )

    assert r.status_code == 422
    assert r.json()["code"] == "unknown_file"


async def test_file_over_the_limit_is_413(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await developer_project(owner_engine, store, tenant)
    await _setup(client, tenant, project)

    r = await client.post(
        f"/projects/{project}/escrow/files",
        headers=bearer(tenant, MANAGER),
        data={"kind": "certificate"},
        files={"file": ("big.bin", b"x" * (25 * 1024 * 1024 + 1), "application/octet-stream")},
    )

    assert r.status_code == 413, r.text


async def test_manual_progress_refused_when_schedule_exists(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project = await developer_project(owner_engine, store, tenant)
    await _setup(client, tenant, project)
    body = {"as_of": "2026-05-01", "wbs_code": "TWR", "expected_pct": "35"}

    ok = await client.post(
        f"/projects/{project}/escrow/manual-progress", headers=bearer(tenant, MANAGER), json=body
    )
    assert ok.status_code == 201, ok.text
    view = (
        await client.get(f"/projects/{project}/escrow", headers=bearer(tenant, "viewer"))
    ).json()
    assert view["expected"]["source"] == "manual"
    assert float(view["expected"]["nodes"][0]["expected_pct"]) == 35

    async with owner_engine.begin() as conn:
        imp = (
            await conn.execute(
                text(
                    "insert into pmo_imports (tenant_id, project_id, source_kind, status, "
                    "created_by) values (:t, :p, 'p6_xer', 'done', 'u') returning id"
                ),
                {"t": tenant, "p": project},
            )
        ).scalar_one()
        await conn.execute(
            text(
                "insert into schedule_updates (tenant_id, project_id, import_id, "
                "p6_project_code, p6_project_name, data_date, is_baseline, critical_rule, "
                "critical_float_hours) values (:t, :p, :i, 'TWR', 'Tower', :d, false, "
                "'total_float', 0)"
            ),
            {"t": tenant, "p": project, "i": imp, "d": datetime(2026, 5, 1)},
        )
    refused = await client.post(
        f"/projects/{project}/escrow/manual-progress", headers=bearer(tenant, MANAGER), json=body
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == "schedule_exists"
