"""Column mapping over the API: the profile list, needs_mapping, confirm, remember."""

import uuid
from collections.abc import Iterator
from dataclasses import asdict
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import tenant_session
from app.pmo.runner import IMPORTERS, ImportContext, ImportOutcome
from app.pmo.sources.mapping import MappingProposal, map_row, merged_value_maps, resolve_mapping
from app.pmo.sources.profiles import get_profile
from app.pmo.sources.tabular import open_tabular
from app.worker.handlers import WorkerContext
from tests.pmo.conftest import (
    bearer,
    drain_jobs,
    seed_pmo_settings,
    seed_project,
    token,
    upload,
)

CM = "contracts_manager"
PROFILE = "generic_snapshot"


class TableImporter:
    """A test importer: resolve the mapping, then count the rows that map."""

    async def run(self, ictx: ImportContext) -> ImportOutcome:
        profile = get_profile(ictx.profile_key or "")
        assert profile is not None
        with open_tabular(
            ictx.files["primary"], "csv", known_headers=profile.known_headers()
        ) as tab:
            async with tenant_session(ictx.tenant_id) as session:
                resolved = await resolve_mapping(session, ictx, profile, tab)
            if isinstance(resolved, MappingProposal):
                return ImportOutcome("needs_mapping", mapping_proposal=asdict(resolved))
            maps = merged_value_maps(profile, resolved)
            for number, row in tab.rows:
                if map_row(profile, resolved.mapping, maps, row, ictx.report, number):
                    ictx.report.imported()
        return ImportOutcome("done")


@pytest.fixture(autouse=True)
def table_importer(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setitem(IMPORTERS, "erp", TableImporter())
    monkeypatch.setitem(IMPORTERS, "aconex", TableImporter())
    yield


def csv_file(tmp_path: Path, name: str, header: str, *rows: str) -> Path:
    path = tmp_path / name
    path.write_text("\n".join([header, *rows]) + "\n", encoding="utf-8")
    return path


async def get_import(client: httpx.AsyncClient, tok: str, import_id: str) -> dict[str, Any]:
    response = await client.get(
        f"/pmo/imports/{import_id}", headers={"Authorization": f"Bearer {tok}"}
    )
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def import_needing_mapping(
    client: httpx.AsyncClient,
    tenant: uuid.UUID,
    project: uuid.UUID,
    worker_ctx: WorkerContext,
    path: Path,
    tok: str | None = None,
) -> str:
    tok = tok or token(tenant, CM)
    await seed_pmo_settings(tenant, project)  # an ERP upload needs the currency and the system
    response = await upload(
        client, tok, project, "erp", path, profile_key=PROFILE, record_kind="budget"
    )
    assert response.status_code == 202, response.text
    import_id = str(response.json()["import_id"])
    await drain_jobs(worker_ctx)
    return import_id


async def test_profiles_list(client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]) -> None:
    response = await client.get("/pmo/profiles", headers=bearer(pmo_tenants[0], "viewer"))
    assert response.status_code == 200
    profiles = {p["key"]: p for p in response.json()}
    assert len(profiles) == 14
    cji3 = profiles["sap_cji3_actuals"]
    assert (cji3["system"], cji3["record"], cji3["status"]) == (
        "sap_s4hana",
        "actual_cost",
        "draft",
    )
    assert cji3["source_report"].startswith("CJI3")
    # The upload form asks for an as-of date or a period by the line identity mode.
    assert cji3["line_identity_mode"] == "key"
    assert profiles["b1_project_lines"]["line_identity_mode"] == "period"
    assert profiles["generic_lines"]["line_identity_mode"] == "key_or_period"
    assert profiles["sap_budget"]["line_identity_mode"] == "snapshot"
    assert profiles["aconex_mail_register"]["line_identity_mode"] is None
    fields = {f["name"]: f for f in cji3["fields"]}
    assert fields["cost_element"]["required"] is True
    assert fields["amount_project"] == {
        "name": "amount_project",
        "required": False,
        "type": "amount",
    }
    assert "line_id" not in fields  # the stored fields only; helpers are shown too, see below
    assert fields["posting_row"]["required"] is True  # source-only helpers are mappable columns


async def test_profiles_need_a_token(client: httpx.AsyncClient) -> None:
    assert (await client.get("/pmo/profiles")).status_code == 401


async def test_needs_mapping_then_confirm_requeues_and_is_remembered(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    tok = token(tenant, CM, sub="alice")

    first = csv_file(tmp_path, "one.csv", "Cost Element,Total Value", "A,10", "B,20")
    import_id = await import_needing_mapping(client, tenant, project, worker_ctx, first, tok)
    body = await get_import(client, tok, import_id)
    assert body["status"] == "needs_mapping"
    proposal = body["mapping_proposal"]
    assert proposal["profile_key"] == PROFILE
    assert proposal["headers"] == ["Cost Element", "Total Value"]
    assert proposal["mapping"]["cost_element"] == "Cost Element"
    assert proposal["mapping"]["amount_project"] is None  # "Total Value" is no alias
    assert proposal["missing_required"] == []
    assert proposal["sample_rows"] == [
        {"Cost Element": "A", "Total Value": "10"},
        {"Cost Element": "B", "Total Value": "20"},
    ]

    put = await client.put(
        f"/pmo/imports/{import_id}/mapping",
        headers={"Authorization": f"Bearer {tok}"},
        json={
            "mapping": {**proposal["mapping"], "amount_project": "Total Value"},
            "value_maps": {},
        },
    )
    assert put.status_code == 200, put.text
    queued = await get_import(client, tok, import_id)
    assert queued["status"] == "queued"
    assert queued["mapping_proposal"] is None
    assert queued["report"] is None  # the stopped run's report is not the new run's

    await drain_jobs(worker_ctx)
    done = await get_import(client, tok, import_id)
    assert done["status"] == "done"
    assert done["report"]["counts"]["imported"] == 2

    async with owner_engine.connect() as conn:
        saved = (
            await conn.execute(
                text(
                    "select mapping, confirmed_by from pmo_mappings "
                    "where tenant_id = :t and profile_key = :k"
                ),
                {"t": tenant, "k": PROFILE},
            )
        ).one()
        audit = (
            await conn.execute(
                text(
                    "select actor_id, outcome, data from audit_events "
                    "where action = 'pmo.mapping.confirmed' and target_id = :i"
                ),
                {"i": import_id},
            )
        ).one()
    assert saved.mapping["amount_project"] == "Total Value"
    assert saved.confirmed_by == "alice"
    assert audit.actor_id == "alice" and audit.outcome == "ok"
    assert audit.data["profile_key"] == PROFILE

    # A second file with the same headers needs no mapping: Bina remembered it.
    second = csv_file(tmp_path, "two.csv", "Cost Element,Total Value", "C,30")
    again = await import_needing_mapping(client, tenant, project, worker_ctx, second, tok)
    assert (await get_import(client, tok, again))["status"] == "done"

    # A file whose headers moved is asked again; another tenant is never affected.
    renamed = csv_file(tmp_path, "three.csv", "Cost Element,Sum", "D,40")
    third = await import_needing_mapping(client, tenant, project, worker_ctx, renamed, tok)
    assert (await get_import(client, tok, third))["status"] == "needs_mapping"
    other = pmo_tenants[1]
    other_project = await seed_project(other)
    elsewhere = csv_file(tmp_path, "four.csv", "Cost Element,Total Value", "E,50")
    result = await import_needing_mapping(client, other, other_project, worker_ctx, elsewhere)
    assert (await get_import(client, token(other, CM), result))["status"] == "needs_mapping"


async def test_mapping_with_missing_required_422(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    tok = token(tenant, CM)
    path = csv_file(tmp_path, "m.csv", "Cost Element,Total Value", "A,10")
    import_id = await import_needing_mapping(client, tenant, project, worker_ctx, path, tok)
    url = f"/pmo/imports/{import_id}/mapping"
    headers = {"Authorization": f"Bearer {tok}"}

    unmapped = await client.put(
        url, headers=headers, json={"mapping": {"cost_element": None}, "value_maps": {}}
    )
    assert unmapped.status_code == 422
    assert unmapped.json()["code"] == "missing_required"
    assert "cost_element" in unmapped.json()["detail"]

    no_such_header = await client.put(
        url, headers=headers, json={"mapping": {"cost_element": "Nope"}, "value_maps": {}}
    )
    assert no_such_header.status_code == 422
    assert no_such_header.json()["code"] == "missing_required"
    assert "Nope" in no_such_header.json()["detail"]

    unknown_field = await client.put(
        url,
        headers=headers,
        json={"mapping": {"cost_element": "Cost Element", "colour": "Cost Element"}},
    )
    assert unknown_field.status_code == 422
    assert unknown_field.json()["code"] == "invalid_mapping"

    assert (await get_import(client, tok, import_id))["status"] == "needs_mapping"  # untouched


async def test_confirm_needs_an_import_waiting_for_mapping(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    tok = token(tenant, CM)
    path = csv_file(tmp_path, "d.csv", "Cost Element,Amount", "A,10")
    import_id = await import_needing_mapping(client, tenant, project, worker_ctx, path, tok)
    body = {"mapping": {"cost_element": "Cost Element", "amount_project": "Amount"}}
    url = f"/pmo/imports/{import_id}/mapping"
    headers = {"Authorization": f"Bearer {tok}"}
    assert (await client.put(url, headers=headers, json=body)).status_code == 200
    again = await client.put(url, headers=headers, json=body)  # now queued
    assert again.status_code == 409
    assert again.json()["code"] == "import_not_awaiting_mapping"
    missing = await client.put(f"/pmo/imports/{uuid.uuid4()}/mapping", headers=headers, json=body)
    assert (missing.status_code, missing.json()["code"]) == (404, "import_not_found")


async def test_viewer_cannot_confirm_mapping(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    path = csv_file(tmp_path, "v.csv", "Cost Element,Total", "A,10")
    import_id = await import_needing_mapping(client, tenant, project, worker_ctx, path)
    url = f"/pmo/imports/{import_id}/mapping"
    body = {"mapping": {"cost_element": "Cost Element"}}
    viewer = await client.put(url, headers=bearer(tenant, "viewer"), json=body)
    assert viewer.status_code == 403
    assert (await client.put(url, json=body)).status_code == 401
    other_tenant = await client.put(url, headers=bearer(pmo_tenants[1], CM), json=body)
    assert other_tenant.status_code == 404  # row-level security: the import is not theirs


async def test_saved_mapping_stays_per_profile(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
) -> None:
    async with owner_engine.connect() as conn:
        columns = {
            r[0]
            for r in (
                await conn.execute(
                    text(
                        "select column_name from information_schema.columns "
                        "where table_name = 'pmo_mappings'"
                    )
                )
            ).all()
        }
        key = (
            await conn.execute(
                text(
                    "select array_agg(a.attname order by a.attnum) from pg_index i "
                    "join pg_attribute a on a.attrelid = i.indrelid and a.attnum = any(i.indkey) "
                    "where i.indrelid = 'pmo_mappings'::regclass and i.indisprimary"
                )
            )
        ).scalar_one()
        rls = (
            await conn.execute(
                text(
                    "select relrowsecurity, relforcerowsecurity from pg_class "
                    "where oid = 'pmo_mappings'::regclass"
                )
            )
        ).one()
    assert columns == {
        "tenant_id",
        "profile_key",
        "mapping",
        "value_maps",
        "confirmed_by",
        "confirmed_at",
    }
    assert key == ["tenant_id", "profile_key"]
    assert tuple(rls) == (True, True)


async def test_value_map_targets_outside_the_enum_are_refused(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    tok = token(tenant, CM)
    path = csv_file(tmp_path, "a.csv", "Mail No,Mail Type", "ABC-1,Pigeon Post")
    response = await upload(
        client, tok, project, "aconex", path, profile_key="aconex_mail_register"
    )
    assert response.status_code == 202, response.text
    import_id = str(response.json()["import_id"])
    await drain_jobs(worker_ctx)
    body = await get_import(client, tok, import_id)
    assert body["status"] == "needs_mapping"
    url = f"/pmo/imports/{import_id}/mapping"
    headers = {"Authorization": f"Bearer {tok}"}
    mapping = body["mapping_proposal"]["mapping"]

    banana = await client.put(
        url,
        headers=headers,
        json={"mapping": mapping, "value_maps": {"mail_type": {"Pigeon Post": "banana"}}},
    )
    assert banana.status_code == 422
    assert banana.json()["code"] == "invalid_mapping"
    assert "banana" in banana.json()["detail"]
    assert (await get_import(client, tok, import_id))["status"] == "needs_mapping"

    ok = await client.put(
        url,
        headers=headers,
        json={"mapping": mapping, "value_maps": {"mail_type": {"Pigeon Post": "letter"}}},
    )
    assert ok.status_code == 200, ok.text
