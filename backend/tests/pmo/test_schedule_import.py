"""P6 schedule updates through upload and the worker: records, history, refusals, privileges."""

import dataclasses
import uuid
from datetime import date, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import tenant_session
from app.pmo import runner, schedule
from app.pmo.report import ReportBuilder
from app.pmo.runner import ImportContext
from app.pmo.sources.types import P6Activity
from app.pmo.sources.xer import read_xer
from app.worker.handlers import WorkerContext
from evals.pmo.synth import (
    PlantedDelay,
    SynthUpdate,
    chain_codes,
    p6_update_series,
    write_p6_xml,
    write_xer,
)
from tests.pmo.conftest import bearer, drain_jobs, own_tenants, seed_project, token, upload

CM = "contracts_manager"
CHILD_TABLES = (
    "schedule_calendars",
    "schedule_wbs",
    "schedule_activities",
    "schedule_relationships",
    "schedule_assignments",
)


async def rows(owner_engine: AsyncEngine, sql: str, **params: Any) -> list[Any]:
    async with owner_engine.connect() as conn:
        return list((await conn.execute(text(sql), params)).all())


async def import_update(
    client: httpx.AsyncClient,
    ctx: WorkerContext,
    tenant: uuid.UUID,
    project: uuid.UUID,
    update: SynthUpdate,
    tmp_path: Path,
    *,
    kind: str = "p6_xer",
    extra_projects: int = 0,
    **options: Any,
) -> dict[str, Any]:
    """Upload one synthetic update, run the worker, and return the import as the API shows it."""
    path = tmp_path / f"{uuid.uuid4().hex}.{'xer' if kind == 'p6_xer' else 'xml'}"
    if kind == "p6_xer":
        write_xer(path, update, extra_projects=extra_projects)
    else:
        write_p6_xml(path, update)
    response = await upload(client, token(tenant, CM), project, kind, path, **options)
    assert response.status_code == 202, response.text
    await drain_jobs(ctx)
    shown = await client.get(
        f"/pmo/imports/{response.json()['import_id']}", headers=bearer(tenant, "viewer")
    )
    assert shown.status_code == 200, shown.text
    body: dict[str, Any] = shown.json()
    return body


async def updates_of(
    client: httpx.AsyncClient, tenant: uuid.UUID, project: uuid.UUID
) -> list[dict[str, Any]]:
    response = await client.get(
        f"/projects/{project}/pmo/schedule/updates", headers=bearer(tenant, "viewer")
    )
    assert response.status_code == 200, response.text
    body: list[dict[str, Any]] = response.json()
    return body


def critical_in(update: SynthUpdate, tmp_path: Path) -> list[P6Activity]:
    """The activities P6 stored as critical or on the driving path, read back from the file."""
    path = write_xer(tmp_path / f"{uuid.uuid4().hex}.xer", update)
    items = read_xer(path, encoding="auto", project_code=None, report=ReportBuilder())
    return [i for i in items if isinstance(i, P6Activity) and (i.is_critical or i.driving_path)]


async def test_xer_import_creates_update_with_counts_and_report(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    update = p6_update_series(n_updates=3, n_activities=40)[1]

    done = await import_update(client, worker_ctx, tenant, project, update, tmp_path)

    assert done["status"] == "done", done
    counts = done["report"]["counts"]
    assert counts["imported"] == 40
    assert done["report"]["extra"] == {
        "relationships": sum(len(a.preds) for a in update.activities),
        "wbs": len(update.wbs),
        "assignments": len(update.assignments),
    }
    (view,) = await updates_of(client, tenant, project)
    assert done["result_ref"] == view["id"]
    assert datetime.fromisoformat(view["data_date"]) == update.data_date
    assert datetime.fromisoformat(view["finish_date"]) == update.finish
    assert (view["number"], view["activity_count"], view["is_baseline"]) == (1, 40, False)
    assert view["critical_count"] == len(
        [a for a in critical_in(update, tmp_path) if a.is_critical]
    )
    assert view["finish_change_days"] is None
    assert view["import_id"] == done["id"]
    (head,) = await rows(
        owner_engine,
        "select p6_project_code, p6_project_name, finish_source, critical_rule "
        "from schedule_updates where id = :i",
        i=uuid.UUID(view["id"]),
    )
    assert tuple(head) == (
        update.project_code,
        update.project_name,
        "p6_project",
        update.critical_rule,
    )
    (settings_code,) = (
        await rows(
            owner_engine,
            "select p6_project_code from pmo_projects where project_id = :p",
            p=project,
        )
    )[0]
    assert settings_code == update.project_code
    paths = await rows(
        owner_engine,
        "select path_code, parent_source_id from schedule_wbs "
        "where update_id = :i order by path_code",
        i=uuid.UUID(view["id"]),
    )
    root, group = update.wbs[0][0], update.wbs[1][0]
    assert paths[0][0] == root
    assert f"{root}.{group}" in [p[0] for p in paths]
    assert all(p[0] is not None for p in paths)


async def test_xml_import_creates_same_records_as_xer(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    update = p6_update_series(n_updates=3, n_activities=40)[2]
    snapshots: list[dict[str, set[Any]]] = []
    for kind in ("p6_xer", "p6_xml"):
        project = await seed_project(tenant)
        done = await import_update(client, worker_ctx, tenant, project, update, tmp_path, kind=kind)
        assert done["status"] == "done", done
        (view,) = await updates_of(client, tenant, project)
        uid = uuid.UUID(view["id"])
        snapshot: dict[str, set[Any]] = {}
        snapshot["head"] = {
            (view["data_date"], view["finish_date"], view["activity_count"], view["critical_count"])
        }
        for table, columns in (
            (
                "schedule_activities",
                "code, name, status, total_float_hours, free_float_hours, "
                "is_critical, driving_path, percent_complete, early_start, late_finish, "
                "target_start",
            ),
            ("schedule_wbs", "code, name, path_code"),
            ("schedule_relationships", "rel_type, lag_hours, driving"),
            ("schedule_assignments", "resource_code, target_cost, actual_cost, remaining_cost"),
        ):
            found = await rows(
                owner_engine, f"select {columns} from {table} where update_id = :u", u=uid
            )
            snapshot[table] = {tuple(r) for r in found}
            assert found, table
        names = await rows(
            owner_engine, "select p6_project_name from schedule_updates where id = :u", u=uid
        )
        snapshot["name"] = {names[0][0]}
        snapshots.append(snapshot)
    assert snapshots[0] == snapshots[1]


async def test_finish_without_a_project_finish_is_the_latest_activity_finish(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    update = dataclasses.replace(
        p6_update_series(n_updates=2, n_activities=40)[1],
        finish=None,  # type: ignore[arg-type]
    )
    path = write_xer(tmp_path / "nofinish.xer", update)
    stored = [
        i
        for i in read_xer(path, encoding="auto", project_code=None, report=ReportBuilder())
        if isinstance(i, P6Activity)
    ]
    finishes = [a.actual_finish or a.early_finish for a in stored]
    latest = max(f for f in finishes if f is not None)

    done = await import_update(client, worker_ctx, tenant, project, update, tmp_path)

    assert done["status"] == "done", done
    (view,) = await updates_of(client, tenant, project)
    assert datetime.fromisoformat(view["finish_date"]) == latest
    (source,) = (
        await rows(
            owner_engine,
            "select finish_source from schedule_updates where id = :i",
            i=uuid.UUID(view["id"]),
        )
    )[0]
    assert source == "max_activity"


async def test_series_history_kept_and_trend_sorted_by_data_date(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    series = p6_update_series(n_updates=4, n_activities=40)
    for update in series:
        done = await import_update(client, worker_ctx, tenant, project, update, tmp_path)
        assert done["status"] == "done", done

    listed = await updates_of(client, tenant, project)
    assert [u["number"] for u in listed] == [1, 2, 3, 4]
    assert [datetime.fromisoformat(u["data_date"]) for u in listed] == [u.data_date for u in series]
    trend = await client.get(
        f"/projects/{project}/pmo/schedule/trend", headers=bearer(tenant, "viewer")
    )
    assert trend.status_code == 200
    assert [t["number"] for t in trend.json()] == [1, 2, 3, 4]
    assert [datetime.fromisoformat(t["finish_date"]) for t in trend.json()] == [
        u.finish for u in series
    ]
    assert {t["baseline_finish_date"] for t in trend.json()} == {None}


async def test_out_of_order_upload_numbers_follow_data_date(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    series = p6_update_series(n_updates=3, n_activities=40)
    for index in (2, 0, 1):
        done = await import_update(client, worker_ctx, tenant, project, series[index], tmp_path)
        assert done["status"] == "done", done

    listed = await updates_of(client, tenant, project)

    assert [u["number"] for u in listed] == [1, 2, 3]
    assert [datetime.fromisoformat(u["data_date"]) for u in listed] == [u.data_date for u in series]
    # the finish change is against the update before it by data date, not by upload order
    expected = [
        None,
        (series[1].finish.date() - series[0].finish.date()).days,
        (series[2].finish.date() - series[1].finish.date()).days,
    ]
    assert [u["finish_change_days"] for u in listed] == expected
    latest = await client.get(
        f"/projects/{project}/pmo/schedule/critical-path", headers=bearer(tenant, "viewer")
    )
    assert latest.json()["update"]["id"] == listed[-1]["id"]


async def test_same_data_date_refused_data_date_exists(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    first = p6_update_series(n_updates=1, n_activities=40, seed=1)[0]
    other = p6_update_series(n_updates=1, n_activities=40, seed=2)[0]
    assert first.data_date == other.data_date
    assert (await import_update(client, worker_ctx, tenant, project, first, tmp_path))[
        "status"
    ] == "done"

    refused = await import_update(client, worker_ctx, tenant, project, other, tmp_path)

    assert (refused["status"], refused["error_code"]) == ("failed", "data_date_exists")
    assert len(await updates_of(client, tenant, project)) == 1
    assert [f["active"] for f in refused["files"]] == [False]
    (activities,) = (
        await rows(
            owner_engine, "select count(*) from schedule_activities where tenant_id = :t", t=tenant
        )
    )[0]
    assert activities == 40


async def test_no_data_date_refused_unless_option_given(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    base = p6_update_series(n_updates=2, n_activities=40)[1]
    undated = dataclasses.replace(base, data_date=None, next_data_date=None)  # type: ignore[arg-type]

    refused = await import_update(client, worker_ctx, tenant, project, undated, tmp_path)
    assert (refused["status"], refused["error_code"]) == ("failed", "no_data_date")
    assert await updates_of(client, tenant, project) == []

    given = date(2026, 3, 5)
    done = await import_update(
        client, worker_ctx, tenant, project, undated, tmp_path, data_date=given.isoformat()
    )
    assert done["status"] == "done", done
    (view,) = await updates_of(client, tenant, project)
    assert datetime.fromisoformat(view["data_date"]) == datetime(2026, 3, 5)


async def test_data_date_option_ignored_when_the_file_has_one(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    update = p6_update_series(n_updates=2, n_activities=40)[1]
    assert update.data_date is not None

    done = await import_update(
        client, worker_ctx, tenant, project, update, tmp_path, data_date="2030-01-01"
    )

    assert done["status"] == "done", done
    assert "data_date_option_ignored" in done["report"]["warnings"]
    (view,) = await updates_of(client, tenant, project)
    assert datetime.fromisoformat(view["data_date"]) == update.data_date
    same = await import_update(
        client,
        worker_ctx,
        tenant,
        project,
        p6_update_series(n_updates=3, n_activities=40)[2],
        tmp_path,
        data_date=p6_update_series(n_updates=3)[2].data_date.date().isoformat(),  # type: ignore[union-attr]
    )
    assert "data_date_option_ignored" not in same["report"]["warnings"]  # the same day: no news


async def test_p6_project_mismatch_refused(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    series = p6_update_series(n_updates=2, n_activities=40)
    assert (await import_update(client, worker_ctx, tenant, project, series[0], tmp_path))[
        "status"
    ] == "done"
    foreign = dataclasses.replace(series[1], project_code="OTHER-PRJ")

    refused = await import_update(client, worker_ctx, tenant, project, foreign, tmp_path)

    assert (refused["status"], refused["error_code"]) == ("failed", "p6_project_mismatch")
    assert refused["report"]["error_detail"] == {
        "expected": series[0].project_code,
        "found": "OTHER-PRJ",
    }
    assert len(await updates_of(client, tenant, project)) == 1


async def test_planted_delay_moves_finish_and_shows_finish_change_days(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    critical = chain_codes(40)[0][0]
    delays = [PlantedDelay(update_index=2, activity_code=critical, days=10)]
    series = p6_update_series(n_updates=4, n_activities=40, delays=delays, switch_update=None)
    for update in series:
        assert (await import_update(client, worker_ctx, tenant, project, update, tmp_path))[
            "status"
        ] == "done"

    listed = await updates_of(client, tenant, project)

    changes = [u["finish_change_days"] for u in listed]
    assert changes[0] is None
    assert changes[1] is not None and abs(changes[1]) <= 2  # progress variance only
    assert changes[2] is not None and changes[2] >= 12  # ten working days, calendar days
    assert changes[2] == (series[2].finish.date() - series[1].finish.date()).days
    assert changes[3] is not None and abs(changes[3]) <= 3


async def test_critical_path_of_latest_update_uses_stored_values(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    series = p6_update_series(n_updates=4, n_activities=40)
    for update in series:
        await import_update(client, worker_ctx, tenant, project, update, tmp_path)

    response = await client.get(
        f"/projects/{project}/pmo/schedule/critical-path", headers=bearer(tenant, "viewer")
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["statement_key"] == "critical_path_as_scheduled"
    assert body["update"]["number"] == 4
    expected = critical_in(series[-1], tmp_path)
    assert {a["code"] for a in body["activities"]} == {a.code for a in expected}
    starts = [a["early_start"] for a in body["activities"]]
    assert starts == sorted(starts)
    stored = {a.code: a for a in expected}
    for shown in body["activities"]:
        assert shown["is_critical"] == stored[shown["code"]].is_critical
        assert shown["driving_path"] == stored[shown["code"]].driving_path
        assert float(shown["total_float_hours"]) == float(
            stored[shown["code"]].total_float_hours or 0
        )


async def test_relationship_to_missing_activity_skipped_unknown_activity(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    update = p6_update_series(n_updates=2, n_activities=40)[1]
    path = write_xer(tmp_path / "dangling.xer", update)
    lines = path.read_bytes().split(b"\n")
    at = next(i for i, line in enumerate(lines) if line.startswith(b"%T\tTASKPRED"))
    # the row of a predecessor that is not in the file, and one whose successor is not
    lines.insert(at + 2, b"%R\t9990\t5000\t99999\t1001\t1001\tPR_FS\t0\r")
    lines.insert(at + 3, b"%R\t9991\t99998\t5000\t1001\t1001\tPR_FS\t0\r")
    at = next(i for i, line in enumerate(lines) if line.startswith(b"%T\tTASKRSRC"))
    lines.insert(at + 2, b"%R\t9980\t99997\t1001\t3000\t8\t100\t0\t0\t100\r")  # no such task
    path.write_bytes(b"\n".join(lines))
    response = await upload(client, token(tenant, CM), project, "p6_xer", path)
    await drain_jobs(worker_ctx)
    shown = (
        await client.get(
            f"/pmo/imports/{response.json()['import_id']}", headers=bearer(tenant, "viewer")
        )
    ).json()

    assert shown["status"] == "done", shown
    assert shown["report"]["skipped_by_reason"] == {"unknown_activity": 3}
    assert shown["report"]["extra"]["relationships"] == sum(len(a.preds) for a in update.activities)
    assert shown["report"]["extra"]["assignments"] == len(update.assignments)
    (dangling,) = (
        await rows(
            owner_engine,
            "select count(*) from schedule_relationships "
            "where pred_source_id = '99999' or succ_source_id = '99998'",
        )
    )[0]
    assert dangling == 0


async def test_baseline_flag_moves_and_is_audited(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    series = p6_update_series(n_updates=3, n_activities=40)
    await import_update(
        client, worker_ctx, tenant, project, series[0], tmp_path, is_baseline="true"
    )
    await import_update(client, worker_ctx, tenant, project, series[1], tmp_path)
    assert [u["is_baseline"] for u in await updates_of(client, tenant, project)] == [True, False]

    await import_update(
        client, worker_ctx, tenant, project, series[2], tmp_path, is_baseline="true"
    )

    listed = await updates_of(client, tenant, project)
    assert [u["is_baseline"] for u in listed] == [False, False, True]
    events = await rows(
        owner_engine,
        "select target_id, data from audit_events where tenant_id = :t "
        "and action = 'pmo.baseline.changed' order by id",
        t=tenant,
    )
    assert [e[0] for e in events] == [listed[0]["id"], listed[2]["id"]]
    assert events[0][1]["previous_update_id"] is None
    assert events[1][1]["previous_update_id"] == listed[0]["id"]
    trend = await client.get(
        f"/projects/{project}/pmo/schedule/trend", headers=bearer(tenant, "viewer")
    )
    assert {t["baseline_finish_date"] for t in trend.json()} == {listed[2]["finish_date"]}


async def test_runtime_role_cannot_update_or_delete_activities(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    await import_update(
        client,
        worker_ctx,
        tenant,
        project,
        p6_update_series(n_updates=1, n_activities=40)[0],
        tmp_path,
    )

    for statement in (
        "update schedule_activities set name = 'x'",
        "update schedule_activities set total_float_hours = 0",
        "delete from schedule_activities",
        "update schedule_relationships set lag_hours = 1",
        "delete from schedule_relationships",
        "update schedule_wbs set name = 'x'",
        "delete from schedule_wbs",
        "update schedule_calendars set name = 'x'",
        "update schedule_assignments set actual_cost = 0",
        "delete from schedule_assignments",
        "update schedule_updates set data_date = now()",
        "update schedule_updates set import_id = import_id",
        "delete from schedule_updates",
    ):
        with pytest.raises(DBAPIError, match="permission denied"):
            async with tenant_session(tenant) as session:
                await session.execute(text(statement))

    async with tenant_session(tenant) as session:  # the columns that are granted still work
        await session.execute(text("update schedule_updates set is_baseline = true"))
        await session.execute(text("update schedule_wbs set path_code = path_code"))


async def test_failed_load_leaves_no_rows(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    beats = 0

    async def failing_heartbeat(self: ImportContext, force: bool = False) -> None:
        nonlocal beats
        beats += 1
        if beats == 3:
            raise RuntimeError("injected after 3 batches")

    monkeypatch.setattr(schedule, "BATCH", 10)
    monkeypatch.setattr(ImportContext, "heartbeat", failing_heartbeat)
    update = p6_update_series(n_updates=1, n_activities=40)[0]
    path = write_xer(tmp_path / "u.xer", update)
    response = await upload(client, token(tenant, CM), project, "p6_xer", path)
    assert response.status_code == 202

    await drain_jobs(worker_ctx)

    assert beats >= 3
    for table in ("schedule_updates", *CHILD_TABLES):
        (n,) = (
            await rows(owner_engine, f"select count(*) from {table} where tenant_id = :t", t=tenant)
        )[0]
        assert n == 0, table
    assert (
        await rows(  # the settings row made by the load went with the rest
            owner_engine, "select 1 from pmo_projects where project_id = :p", p=project
        )
        == []
    )


async def test_tenant_isolation(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> None:
    a, b = pmo_tenants
    project = await seed_project(a)
    await import_update(
        client,
        worker_ctx,
        a,
        project,
        p6_update_series(n_updates=1, n_activities=40)[0],
        tmp_path,
    )
    (view,) = await updates_of(client, a, project)

    activities = await client.get(
        f"/pmo/schedule-updates/{view['id']}/activities", headers=bearer(b, "viewer")
    )
    listing = await client.get(
        f"/projects/{project}/pmo/schedule/updates", headers=bearer(b, "viewer")
    )
    patched = await client.patch(
        f"/pmo/schedule-updates/{view['id']}", headers=bearer(b, CM), json={"is_baseline": True}
    )

    assert (activities.status_code, activities.json()["code"]) == (404, "update_not_found")
    assert (listing.status_code, listing.json()["code"]) == (404, "project_not_found")
    assert (patched.status_code, patched.json()["code"]) == (404, "update_not_found")
    for table in ("schedule_updates", *CHILD_TABLES):
        async with tenant_session(b) as session:
            n = (await session.execute(text(f"select count(*) from {table}"))).scalar_one()
        assert n == 0, table
    own = await client.get(
        f"/pmo/schedule-updates/{view['id']}/activities", headers=bearer(a, "viewer")
    )
    assert own.status_code == 200 and own.json()["total"] == 40


def test_the_importers_are_registered() -> None:
    from app.pmo.runner import IMPORTERS

    assert set(IMPORTERS) >= {"p6_xer", "p6_xml"}


async def test_a_crash_after_the_load_commits_leaves_the_import_done(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    original = runner._store_outcome

    async def crash(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("worker died after the commit")

    monkeypatch.setattr(runner, "_store_outcome", crash)
    update = p6_update_series(n_updates=1, n_activities=40)[0]
    first = await import_update(client, worker_ctx, tenant, project, update, tmp_path)
    assert first["status"] == "done", first  # the load transaction ended it
    assert first["report"]["counts"]["imported"] == 40

    monkeypatch.setattr(runner, "_store_outcome", original)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update jobs set run_after = now() where tenant_id = any(:own)"),
            {"own": own_tenants()},
        )
    await drain_jobs(worker_ctx)  # the retried job finds the import ended

    shown = (
        await client.get(f"/pmo/imports/{first['id']}", headers=bearer(tenant, "viewer"))
    ).json()
    assert (shown["status"], shown["error_code"]) == ("done", None)
    assert shown["report"] == first["report"]
    assert shown["result_ref"] == first["result_ref"]
    assert len(await updates_of(client, tenant, project)) == 1


async def test_multi_project_file_defaults_to_the_projects_p6_code(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    series = p6_update_series(n_updates=3, n_activities=40)

    asked = await import_update(
        client, worker_ctx, tenant, project, series[0], tmp_path, extra_projects=1
    )
    assert (asked["status"], asked["error_code"]) == ("failed", "choose_p6_project")
    chosen = await import_update(
        client,
        worker_ctx,
        tenant,
        project,
        series[0],
        tmp_path,
        extra_projects=1,
        p6_project_code=series[0].project_code,
    )
    assert chosen["status"] == "done", chosen

    again = await import_update(
        client, worker_ctx, tenant, project, series[1], tmp_path, extra_projects=1
    )
    assert again["status"] == "done", again  # no option: the settled code picks the project
    (_, second) = await updates_of(client, tenant, project)
    assert second["activity_count"] == 40
    named = await import_update(
        client, worker_ctx, tenant, project, series[2], tmp_path, extra_projects=1,
        p6_project_code="PRJ-X1",
    )  # fmt: skip
    assert (named["status"], named["error_code"]) == ("failed", "p6_project_mismatch")
