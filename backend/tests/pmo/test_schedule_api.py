"""The schedule API: activities listing, the critical path, the baseline flag and its roles."""

import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.worker.handlers import WorkerContext
from evals.pmo.synth import p6_update_series
from tests.pmo.conftest import bearer, seed_project
from tests.pmo.test_schedule_import import import_update, updates_of


@pytest.fixture
async def loaded(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> tuple[uuid.UUID, uuid.UUID, list[dict[str, Any]]]:
    """A project with three imported updates: (tenant, project, the updates as listed)."""
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    for update in p6_update_series(n_updates=3, n_activities=40):
        done = await import_update(client, worker_ctx, tenant, project, update, tmp_path)
        assert done["status"] == "done", done
    return tenant, project, await updates_of(client, tenant, project)


async def activities(
    client: httpx.AsyncClient, tenant: uuid.UUID, update_id: str, **query: Any
) -> dict[str, Any]:
    response = await client.get(
        f"/pmo/schedule-updates/{update_id}/activities",
        headers=bearer(tenant, "viewer"),
        params=query,
    )
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def test_activities_page_and_total(
    client: httpx.AsyncClient, loaded: tuple[uuid.UUID, uuid.UUID, list[dict[str, Any]]]
) -> None:
    tenant, _, listed = loaded
    first = await activities(client, tenant, listed[-1]["id"], limit=15)
    second = await activities(client, tenant, listed[-1]["id"], limit=15, offset=15)
    assert first["total"] == 40 and len(first["items"]) == 15 and len(second["items"]) == 15
    assert not {a["code"] for a in first["items"]} & {a["code"] for a in second["items"]}
    starts = [a["early_start"] for a in first["items"] if a["early_start"]]
    assert starts == sorted(starts)


async def test_total_float_days_follows_the_calendar_hours(
    client: httpx.AsyncClient, loaded: tuple[uuid.UUID, uuid.UUID, list[dict[str, Any]]]
) -> None:
    tenant, _, listed = loaded
    body = await activities(client, tenant, listed[-1]["id"], limit=200)
    floats = [a for a in body["items"] if a["total_float_hours"] is not None]
    assert floats
    for a in floats:
        assert a["total_float_days"] == pytest.approx(float(a["total_float_hours"]) / 8, abs=0.01)
    assert any(a["total_float_hours"] and float(a["total_float_hours"]) > 0 for a in floats)


async def test_activities_filters_critical_search_and_wbs(
    client: httpx.AsyncClient, loaded: tuple[uuid.UUID, uuid.UUID, list[dict[str, Any]]]
) -> None:
    tenant, _, listed = loaded
    update_id = listed[-1]["id"]
    everything = (await activities(client, tenant, update_id, limit=200))["items"]

    critical = await activities(client, tenant, update_id, critical="true", limit=200)
    assert critical["total"] == len([a for a in everything if a["is_critical"]]) > 0
    assert all(a["is_critical"] for a in critical["items"])
    not_critical = await activities(client, tenant, update_id, critical="false", limit=200)
    assert critical["total"] + not_critical["total"] == 40

    target = everything[3]
    by_code = await activities(client, tenant, update_id, q=target["code"].lower())
    assert target["code"] in [a["code"] for a in by_code["items"]]
    by_name = await activities(client, tenant, update_id, q=target["name"][:6])
    assert target["code"] in [a["code"] for a in by_name["items"]]
    assert (await activities(client, tenant, update_id, q="%"))[
        "total"
    ] == 0  # a literal, not a wildcard
    assert (await activities(client, tenant, update_id, q="no-such-thing"))["total"] == 0

    path = target["wbs_path_code"]
    assert path.endswith(target["wbs_code"])
    by_wbs = await activities(client, tenant, update_id, wbs=path, limit=200)
    assert by_wbs["total"] == len([a for a in everything if a["wbs_path_code"] == path]) > 0
    root = await activities(client, tenant, update_id, wbs="PRJ-SYN", limit=200)
    assert root["total"] == 40  # the root WBS element holds every package below it


async def test_critical_path_without_an_update_is_404(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    response = await client.get(
        f"/projects/{project}/pmo/schedule/critical-path", headers=bearer(tenant, "viewer")
    )
    assert (response.status_code, response.json()["code"]) == (404, "no_schedule_update")
    empty = await client.get(
        f"/projects/{project}/pmo/schedule/updates", headers=bearer(tenant, "viewer")
    )
    assert empty.json() == []


async def test_patch_baseline_moves_the_flag_and_needs_upload_rights(
    client: httpx.AsyncClient, loaded: tuple[uuid.UUID, uuid.UUID, list[dict[str, Any]]]
) -> None:
    tenant, project, listed = loaded
    denied = await client.patch(
        f"/pmo/schedule-updates/{listed[0]['id']}",
        headers=bearer(tenant, "viewer"),
        json={"is_baseline": True},
    )
    assert denied.status_code == 403

    first = await client.patch(
        f"/pmo/schedule-updates/{listed[0]['id']}",
        headers=bearer(tenant, "contracts_manager"),
        json={"is_baseline": True},
    )
    second = await client.patch(
        f"/pmo/schedule-updates/{listed[1]['id']}",
        headers=bearer(tenant, "contracts_manager"),
        json={"is_baseline": True},
    )
    assert first.status_code == 200 and first.json()["is_baseline"] is True
    assert second.json()["id"] == listed[1]["id"] and second.json()["number"] == 2
    now = await updates_of(client, tenant, project)
    assert [u["is_baseline"] for u in now] == [False, True, False]

    cleared = await client.patch(
        f"/pmo/schedule-updates/{listed[1]['id']}",
        headers=bearer(tenant, "contracts_manager"),
        json={"is_baseline": False},
    )
    assert cleared.json()["is_baseline"] is False
    assert [u["is_baseline"] for u in await updates_of(client, tenant, project)] == [False] * 3
    unknown = await client.patch(
        f"/pmo/schedule-updates/{uuid.uuid4()}",
        headers=bearer(tenant, "contracts_manager"),
        json={"is_baseline": True},
    )
    assert (unknown.status_code, unknown.json()["code"]) == (404, "update_not_found")


async def test_wbs_filter_tells_sibling_elements_with_one_short_code_apart(
    client: httpx.AsyncClient,
    loaded: tuple[uuid.UUID, uuid.UUID, list[dict[str, Any]]],
    owner_engine: AsyncEngine,
) -> None:
    """P6 keeps a WBS short code unique only among siblings: ENG under two parents."""
    tenant, _, listed = loaded
    update_id = uuid.UUID(listed[-1]["id"])
    items = (await activities(client, tenant, str(update_id), limit=2))["items"]
    async with owner_engine.begin() as conn:
        root = (
            await conn.execute(
                text(
                    "select source_id, path_code from schedule_wbs where update_id = :u "
                    "and parent_source_id is null"
                ),
                {"u": update_id},
            )
        ).one()
        for n, item in enumerate(items):
            parent, child = f"X{n}P", f"X{n}C"
            for source, up, code, path in (
                (parent, root.source_id, f"P{n}", f"{root.path_code}.P{n}"),
                (child, parent, "ENG", f"{root.path_code}.P{n}.ENG"),
            ):
                await conn.execute(
                    text(
                        "insert into schedule_wbs (tenant_id, update_id, source_id, "
                        "parent_source_id, code, name, path_code) "
                        "values (:t, :u, :s, :p, :c, 'x', :path)"
                    ),
                    {"t": tenant, "u": update_id, "s": source, "p": up, "c": code, "path": path},
                )
            await conn.execute(
                text("update schedule_activities set wbs_source_id = :w where id = :i"),
                {"w": child, "i": uuid.UUID(item["id"])},
            )

    for n, item in enumerate(items):
        path = f"{root.path_code}.P{n}.ENG"
        found = await activities(client, tenant, str(update_id), wbs=path)
        assert [a["code"] for a in found["items"]] == [item["code"]]
        assert found["items"][0]["wbs_path_code"] == path
        under = await activities(client, tenant, str(update_id), wbs=f"{root.path_code}.P{n}")
        assert [a["code"] for a in under["items"]] == [item["code"]]
    assert (await activities(client, tenant, str(update_id), wbs="ENG"))["total"] == 0
