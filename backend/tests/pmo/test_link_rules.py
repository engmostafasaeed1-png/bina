"""Rule proposals of cross-system links, and the proposal job an import asks for."""

import asyncio
import uuid
from collections.abc import Sequence
from datetime import date, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import tenant_session
from app.pmo.links import norm, propose_by_rules, request_proposals
from app.worker.handlers import HANDLERS, ON_SKIP, WorkerContext
from app.worker.main import run_worker
from evals.pmo.synth import unifier_export, unifier_records
from tests.pmo.conftest import bearer, drain_jobs, seed_project, token, upload

CM = "contracts_manager"


# --- seeding (as the runtime role, under row-level security) ---------------------------


async def seed_import(tenant: uuid.UUID, project: uuid.UUID, kind: str = "unifier") -> uuid.UUID:
    import_id = uuid.uuid4()
    async with tenant_session(tenant) as session:
        await session.execute(
            text(
                "insert into pmo_imports (id, tenant_id, project_id, source_kind, status, "
                "created_by) values (:i, :t, :p, :k, 'done', 'u')"
            ),
            {"i": import_id, "t": tenant, "p": project, "k": kind},
        )
    return import_id


async def seed_update(
    tenant: uuid.UUID,
    project: uuid.UUID,
    data_date: datetime,
    activities: list[tuple[str, str, str | None]],
    wbs: Sequence[tuple[str, str, str, str | None]] = (),
) -> uuid.UUID:
    """One schedule update: ``activities`` are (code, name, wbs source id), ``wbs`` are
    (source id, code, name, path code)."""
    import_id = await seed_import(tenant, project, "p6_xer")
    update_id = uuid.uuid4()
    async with tenant_session(tenant) as session:
        await session.execute(
            text(
                "insert into schedule_updates (id, tenant_id, project_id, import_id, "
                "p6_project_code, p6_project_name, data_date, critical_rule, "
                "critical_float_hours) values (:u, :t, :p, :i, 'TWR', 'Tower', :d, "
                "'total_float', 0)"
            ),
            {"u": update_id, "t": tenant, "p": project, "i": import_id, "d": data_date},
        )
        for source_id, code, name, path in wbs:
            await session.execute(
                text(
                    "insert into schedule_wbs (tenant_id, update_id, source_id, code, name, "
                    "path_code) values (:t, :u, :s, :c, :n, :pc)"
                ),
                {"t": tenant, "u": update_id, "s": source_id, "c": code, "n": name, "pc": path},
            )
        for n, (code, name, wbs_source) in enumerate(activities):
            await session.execute(
                text(
                    "insert into schedule_activities (tenant_id, update_id, source_id, code, "
                    "name, wbs_source_id, status, is_critical) "
                    "values (:t, :u, :s, :c, :n, :w, 'not_started', false)"
                ),
                {"t": tenant, "u": update_id, "s": f"S{n}", "c": code, "n": name, "w": wbs_source},
            )
    return update_id


async def seed_element(
    tenant: uuid.UUID, project: uuid.UUID, code: str, name: str | None = None
) -> uuid.UUID:
    async with tenant_session(tenant) as session:
        found: uuid.UUID = (
            await session.execute(
                text(
                    "insert into cost_elements (tenant_id, project_id, erp_system, code, name) "
                    "values (:t, :p, 'sap_s4hana', :c, :n) returning id"
                ),
                {"t": tenant, "p": project, "c": code, "n": name},
            )
        ).scalar_one()
    return found


async def seed_mail(
    tenant: uuid.UUID, project: uuid.UUID, number: str, subject: str | None = None
) -> uuid.UUID:
    import_id = await seed_import(tenant, project, "aconex")
    async with tenant_session(tenant) as session:
        found: uuid.UUID = (
            await session.execute(
                text(
                    "insert into mail_items (tenant_id, project_id, mail_number, category, "
                    "direction, subject, sent_on, thread_root, first_import_id, last_import_id) "
                    "values (:t, :p, :m, 'letter', 'incoming', :s, :d, :m, :i, :i) returning id"
                ),
                {
                    "t": tenant,
                    "p": project,
                    "m": number,
                    "s": subject,
                    "d": date(2026, 1, 5),
                    "i": import_id,
                },
            )
        ).scalar_one()
    return found


async def seed_record(
    tenant: uuid.UUID,
    project: uuid.UUID,
    number: str,
    *,
    category: str = "change_order",
    title: str | None = None,
    cost_code: str | None = None,
    references: list[str] | None = None,
    aconex_mail_ref: str | None = None,
) -> uuid.UUID:
    import_id = await seed_import(tenant, project)
    async with tenant_session(tenant) as session:
        found: uuid.UUID = (
            await session.execute(
                text(
                    "insert into unifier_records (tenant_id, project_id, bp_type, category, "
                    'record_number, title, cost_code, "references", aconex_mail_ref, '
                    "first_import_id, last_import_id) values (:t, :p, 'Change Order', :c, :n, "
                    ":title, :cc, :refs, :mail, :i, :i) returning id"
                ),
                {
                    "t": tenant,
                    "p": project,
                    "c": category,
                    "n": number,
                    "title": title,
                    "cc": cost_code,
                    "refs": references or [],
                    "mail": aconex_mail_ref,
                    "i": import_id,
                },
            )
        ).scalar_one()
    return found


async def propose(tenant: uuid.UUID, project: uuid.UUID) -> dict[str, int]:
    async with tenant_session(tenant) as session:
        return await propose_by_rules(session, tenant, project)


async def links(tenant: uuid.UUID, project: uuid.UUID) -> list[Any]:
    async with tenant_session(tenant) as session:
        return list(
            (
                await session.execute(
                    text(
                        "select id, kind, activity_code, cost_element_id, mail_id, "
                        "unifier_record_id, status, basis, confidence, reason from pmo_links "
                        "where project_id = :p order by kind, activity_code, reason"
                    ),
                    {"p": project},
                )
            ).all()
        )


# --- norm ------------------------------------------------------------------------------


def test_norm_cases() -> None:
    assert norm("P-1.2.3") == norm("p1.2.3") == "P123"
    assert norm("٣-١٢") == "312"  # Arabic-Indic digits
    assert norm("۴۵ / ab") == "45AB"  # Extended Arabic-Indic (Persian) digits
    assert norm("ＣＣ－１００") == "CC100"  # full-width forms, by NFKC
    assert norm(" wbs_01 ") == "WBS01"
    assert norm("أعمال 12") == "أعمال12"  # letters of any script are kept
    assert norm("--") == ""


# --- activity <-> cost element ---------------------------------------------------------


async def test_activity_code_match_high(pmo_tenants: list[uuid.UUID]) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    # an older update holds an activity the latest one dropped: it is not proposed
    await seed_update(tenant, project, datetime(2026, 1, 1), [("A-OLD", "Gone", None)])
    await seed_update(tenant, project, datetime(2026, 2, 1), [("A1010", "Excavation", None)])
    element = await seed_element(tenant, project, "a-1010", "Earthworks")
    await seed_element(tenant, project, "AOLD", "Old")

    counts = await propose(tenant, project)

    assert counts == {"activity_cost_element": 1, "mail_unifier": 0, "unifier_cost_element": 0}
    [link] = await links(tenant, project)
    assert (link.kind, link.activity_code, link.cost_element_id) == (
        "activity_cost_element",
        "A1010",
        element,
    )
    assert (link.status, link.basis, link.confidence) == ("proposed", "code_match", "high")


async def test_wbs_match_medium_and_best_tier_only(pmo_tenants: list[uuid.UUID]) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    await seed_update(
        tenant,
        project,
        datetime(2026, 2, 1),
        [
            ("A2000", "Columns level 2", "W1"),  # code and WBS both match: only the code tier
            ("A3000", "Slabs level 2", "W1"),  # WBS path matches
            ("A4000", "Facade", "W2"),  # WBS code matches
        ],
        wbs=[
            ("W1", "C1", "Structure", "TWR.C1"),
            ("W2", "F9", "Envelope", "TWR.F9"),
        ],
    )
    by_code = await seed_element(tenant, project, "A2000", "Columns")
    by_path = await seed_element(tenant, project, "TWR-C1", "Structure package")
    by_wbs_code = await seed_element(tenant, project, "f9", "Envelope package")

    counts = await propose(tenant, project)

    assert counts["activity_cost_element"] == 3
    found = {(r.activity_code, r.cost_element_id): r for r in await links(tenant, project)}
    assert set(found) == {("A2000", by_code), ("A3000", by_path), ("A4000", by_wbs_code)}
    assert (found["A2000", by_code].basis, found["A2000", by_code].confidence) == (
        "code_match",
        "high",
    )
    path_link = found["A3000", by_path]
    assert (path_link.basis, path_link.confidence, path_link.reason) == (
        "code_match",
        "medium",
        "WBS TWR.C1",
    )
    assert found["A4000", by_wbs_code].reason == "WBS F9"


async def test_name_match_low(pmo_tenants: list[uuid.UUID]) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    await seed_update(
        tenant,
        project,
        datetime(2026, 2, 1),
        [
            ("A5000", "Pour concrete - Level 3 slab", None),
            ("A6000", "Install curtain wall north", None),
        ],
    )
    same_words = await seed_element(tenant, project, "E-77", "Level 3 slab: concrete pour")
    await seed_element(tenant, project, "E-78", "Install curtain wall south")  # 3/5 = 0.6
    await seed_element(tenant, project, "E-79", None)  # no name: never matched by name

    await propose(tenant, project)

    [link] = await links(tenant, project)
    assert (link.activity_code, link.cost_element_id) == ("A5000", same_words)
    assert (link.basis, link.confidence) == ("name_match", "low")


# --- mail <-> Unifier, change record <-> element -----------------------------------------


async def test_mail_reference_in_unifier_refs(pmo_tenants: list[uuid.UUID]) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    cited = await seed_mail(tenant, project, "ACX-LTR-0007", "Revised drawings")
    named = await seed_mail(tenant, project, "ACX-LTR-0008", "Instruction")
    mentions = await seed_mail(tenant, project, "ACX-LTR-0009", "Re: Change order co 12 costs")
    await seed_mail(tenant, project, "ACX-LTR-0010", "Unrelated")
    record = await seed_record(
        tenant,
        project,
        "CO-12",
        references=["acx ltr 0007", "DWG-1"],
        aconex_mail_ref="ACX-LTR-0008",
    )

    counts = await propose(tenant, project)

    assert counts["mail_unifier"] == 3
    found = {r.mail_id: r for r in await links(tenant, project)}
    assert set(found) == {cited, named, mentions}
    assert all(r.unifier_record_id == record for r in found.values())
    assert {(found[m].basis, found[m].confidence) for m in (cited, named)} == {
        ("reference_match", "high")
    }
    assert (found[mentions].basis, found[mentions].confidence) == ("reference_match", "medium")


async def test_change_order_cost_code_match(pmo_tenants: list[uuid.UUID]) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    element = await seed_element(tenant, project, "CC-100", "Package 100")
    change = await seed_record(tenant, project, "CO-1", cost_code="cc 100")
    variation = await seed_record(tenant, project, "VO-1", category="variation", cost_code="CC100")
    await seed_record(tenant, project, "RFI-1", category="rfi", cost_code="CC-100")  # not a cost
    await seed_record(tenant, project, "CO-2", cost_code="CC-999")

    counts = await propose(tenant, project)

    assert counts["unifier_cost_element"] == 2
    found = await links(tenant, project)
    assert {(r.unifier_record_id, r.cost_element_id) for r in found} == {
        (change, element),
        (variation, element),
    }
    assert {(r.basis, r.confidence) for r in found} == {("code_match", "high")}


async def test_rejected_pair_never_reproposed(pmo_tenants: list[uuid.UUID]) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    await seed_update(tenant, project, datetime(2026, 2, 1), [("A1010", "Excavation", None)])
    await seed_element(tenant, project, "A1010")
    await seed_element(tenant, project, "CC-100")
    await seed_record(tenant, project, "CO-1", cost_code="CC-100")
    await propose(tenant, project)
    first = await links(tenant, project)
    assert len(first) == 2
    async with tenant_session(tenant) as session:
        await session.execute(
            text(
                "update pmo_links set status = 'rejected', reject_reason = 'wrong', "
                "decided_by = 'u', decided_at = now() where kind = 'activity_cost_element'"
            )
        )
        await session.execute(
            text(
                "update pmo_links set status = 'confirmed', decided_by = 'u', decided_at = now() "
                "where kind = 'unifier_cost_element'"
            )
        )

    counts = await propose(tenant, project)

    assert counts == {"activity_cost_element": 0, "mail_unifier": 0, "unifier_cost_element": 0}
    assert sorted(r.status for r in await links(tenant, project)) == ["confirmed", "rejected"]


# --- the proposal job --------------------------------------------------------------------


async def proposal_jobs(owner_engine: AsyncEngine, project: uuid.UUID) -> list[Any]:
    async with owner_engine.connect() as conn:
        return list(
            (
                await conn.execute(
                    text(
                        "select status from jobs where kind = 'pmo_propose_links' and ref_id = :p"
                    ),
                    {"p": project},
                )
            ).all()
        )


def test_proposal_job_is_registered() -> None:
    assert "pmo_propose_links" in HANDLERS
    assert "pmo_propose_links" in ON_SKIP


async def test_import_done_requests_one_proposal_job(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    records = unifier_records(1)
    element = await seed_element(tenant, project, records[0].cost_code)
    path = unifier_export(tmp_path / "co.csv", records)
    response = await upload(
        client,
        token(tenant, CM),
        project,
        "unifier",
        path,
        bp_type="Change Order",
        bp_category="change_order",
    )
    assert response.status_code == 202, response.text
    assert await proposal_jobs(owner_engine, project) == []

    await run_worker(worker_ctx, once=True)  # the import job: it maps, so it asks for mapping
    import_id = response.json()["import_id"]
    shown = (await client.get(f"/pmo/imports/{import_id}", headers=bearer(tenant, CM))).json()
    if shown["status"] == "needs_mapping":
        assert await proposal_jobs(owner_engine, project) == []  # not done: nothing requested
        put = await client.put(
            f"/pmo/imports/{import_id}/mapping",
            headers=bearer(tenant, CM),
            json={"mapping": shown["mapping_proposal"]["mapping"], "value_maps": {}},
        )
        assert put.status_code == 200, put.text
        await run_worker(worker_ctx, once=True)

    assert [j.status for j in await proposal_jobs(owner_engine, project)] == ["queued"]
    async with tenant_session(tenant) as session:  # asked again while one is queued: still one
        await request_proposals(session, tenant, project)
    assert len(await proposal_jobs(owner_engine, project)) == 1

    await drain_jobs(worker_ctx)

    assert [j.status for j in await proposal_jobs(owner_engine, project)] == ["done"]
    [link] = await links(tenant, project)
    assert (link.kind, link.cost_element_id, link.status) == (
        "unifier_cost_element",
        element,
        "proposed",
    )


async def test_runtime_role_changes_only_decisions_and_never_deletes(
    pmo_tenants: list[uuid.UUID],
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    await seed_element(tenant, project, "CC-100")
    await seed_record(tenant, project, "CO-1", cost_code="CC-100")
    await propose(tenant, project)
    for statement in (
        "delete from pmo_links",
        "update pmo_links set kind = 'mail_unifier'",
        "update pmo_links set activity_code = 'A9'",  # the ends never change
    ):
        with pytest.raises(DBAPIError, match="permission denied"):
            async with tenant_session(tenant) as session:
                await session.execute(text(statement))
    with pytest.raises(IntegrityError):  # a kind fills exactly its two ends
        async with tenant_session(tenant) as session:
            await session.execute(
                text(
                    "insert into pmo_links (tenant_id, project_id, kind, activity_code, status, "
                    "basis, confidence) values (:t, :p, 'activity_cost_element', 'A1', "
                    "'proposed', 'manual', 'high')"
                ),
                {"t": tenant, "p": project},
            )
    [link] = await links(tenant, project)
    assert link.status == "proposed"


async def test_job_waits_for_an_import_that_counted_on_it(
    pmo_tenants: list[uuid.UUID], worker_ctx: WorkerContext, owner_engine: AsyncEngine
) -> None:
    """An import that found the job queued (so queued none) still holds the request lock when
    the worker claims the job: the job must wait for its commit and see its records."""
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    async with tenant_session(tenant) as session:
        await request_proposals(session, tenant, project)  # the queued job
    element = await seed_element(tenant, project, "CC-100")
    import_id = await seed_import(tenant, project)

    async with tenant_session(tenant) as session:  # the finishing import's transaction
        await session.execute(
            text(
                "insert into unifier_records (tenant_id, project_id, bp_type, category, "
                "record_number, cost_code, first_import_id, last_import_id) values "
                "(:t, :p, 'Change Order', 'change_order', 'CO-1', 'CC-100', :i, :i)"
            ),
            {"t": tenant, "p": project, "i": import_id},
        )
        await request_proposals(session, tenant, project)  # sees the job queued: holds the lock
        worker = asyncio.create_task(run_worker(worker_ctx, once=True))
        await asyncio.sleep(1.0)  # the job is claimed and waits on the lock
        assert not worker.done()
    await asyncio.wait_for(worker, timeout=30)

    assert [j.status for j in await proposal_jobs(owner_engine, project)] == ["done"]
    [link] = await links(tenant, project)
    assert (link.kind, link.cost_element_id) == ("unifier_cost_element", element)


async def test_rolled_back_import_queues_no_proposal_job(
    pmo_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)

    with pytest.raises(RuntimeError):
        async with tenant_session(tenant) as session:
            await request_proposals(session, tenant, project)
            raise RuntimeError("the load failed after the import ended")

    assert await proposal_jobs(owner_engine, project) == []


async def test_proposals_are_the_same_when_activities_are_read_in_small_batches(
    pmo_tenants: list[uuid.UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.pmo import links as link_rules

    monkeypatch.setattr(link_rules, "ACTIVITY_BATCH", 2)
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    await seed_update(
        tenant,
        project,
        datetime(2026, 2, 1),
        [
            ("A1", "Pour concrete - Level 3 slab", "W1"),
            ("A2", "Columns", "W1"),
            ("A3", "Install curtain wall north", None),
            ("A4", "Facade", None),
            ("A5", "Level 3 slab: concrete pour", None),
            ("A6", "Paint", None),
            ("A7", "Handover", None),
        ],
        wbs=[("W1", "C1", "Structure", "TWR.C1")],
    )
    by_code = await seed_element(tenant, project, "a2", "Other")
    by_path = await seed_element(tenant, project, "TWR-C1", "Structure package")
    by_name = await seed_element(tenant, project, "E-1", "Level 3 slab: concrete pour")

    counts = await propose(tenant, project)

    assert counts["activity_cost_element"] == 3
    found = {(r.activity_code, r.cost_element_id, r.basis) for r in await links(tenant, project)}
    assert found == {  # A1 has a WBS tier, so its equal name is not proposed
        ("A2", by_code, "code_match"),
        ("A1", by_path, "code_match"),
        ("A5", by_name, "name_match"),
    }
