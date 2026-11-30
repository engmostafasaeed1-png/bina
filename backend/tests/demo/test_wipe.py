"""``wipe_tenant``: one company's rows and files go, every other company's stay (Review Focus 3)."""

import uuid
from collections.abc import AsyncIterator
from io import BytesIO
from pathlib import Path

import pytest
import pytest_asyncio
from fastapi import UploadFile
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from starlette.datastructures import Headers

from app.ai.fake_backend import FakeBackend
from app.ai.gateway import FixedBackends
from app.audit import record_event
from app.auth import CurrentUser
from app.db import tenant_session
from app.demo.seed import in_process_drain
from app.demo.synth import pdf_bytes, unifier_export, unifier_records
from app.demo.wipe import (
    KEPT_TABLES,
    WipeRefused,
    delete_order,
    object_prefixes,
    tenant_tables,
    wipe_tenant,
)
from app.directory import FakeDirectory
from app.documents.intake import ingest_pdf
from app.documents.storage import ObjectStore
from app.mail import MemoryMailer
from app.notices.register import start_extraction
from app.pmo import api as pmo_api
from app.pmo.settings import PmoSettingsIn, put_pmo_settings
from app.projects.router import (
    ContractIn,
    DocumentRoleIn,
    ProjectIn,
    attach_document,
    create_contract,
    create_project,
)
from app.tenants.settings import letterhead_key
from app.worker.handlers import WorkerContext

pytestmark = pytest.mark.usefixtures("app_engine_reset")


def _admin(tenant_id: uuid.UUID) -> CurrentUser:
    return CurrentUser(
        user_id="wipe-admin", tenant_id=tenant_id, email="", roles=frozenset({"admin"})
    )


async def _counts(owner: AsyncEngine, tenant_id: uuid.UUID) -> dict[str, int]:
    """Rows of the tenant in every table with a tenant column, platform tables included."""
    async with owner.connect() as conn:
        tables = await tenant_tables(conn)
        out = {}
        for table in [*tables, *sorted(KEPT_TABLES)]:
            out[table] = int(
                await conn.scalar(
                    text(f'select count(*) from "{table}" where tenant_id = :t'), {"t": tenant_id}
                )
                or 0
            )
    return out


async def _objects(store: ObjectStore, tenant_id: uuid.UUID) -> list[str]:
    return [key for prefix in object_prefixes(tenant_id) for key in await store.keys(prefix)]


async def _populate(
    owner: AsyncEngine, store: ObjectStore, tenant_id: uuid.UUID, tmp: Path, *, run_jobs: bool
) -> None:
    """A company with rows in notices, PMO, documents and audit, objects under both of its
    prefixes (documents and PMO files, the letterhead) and a usage row."""
    user = _admin(tenant_id)
    project = await create_project(ProjectIn(name="Wipe test", code="WT-1"), user)
    await put_pmo_settings(project.id, PmoSettingsIn(currency="SAR"), user)
    contract = await create_contract(
        project.id,
        ContractIn(
            title="Contract", form="fidic_2017_red", governing_language="en", governing_law="SA"
        ),
        user,
    )
    async with tenant_session(tenant_id) as session:
        document = await ingest_pdf(
            session, store, user, "Conditions", "contract", pdf_bytes(f"Contract {tenant_id}")
        )
        await record_event(session, user, "test.wipe", "tenant", str(tenant_id))
    await attach_document(contract.id, document.id, DocumentRoleIn(role="general_conditions"), user)
    async with tenant_session(tenant_id) as session:
        await start_extraction(session, user, contract.id)
    csv = unifier_export(tmp / f"unifier-{tenant_id}.csv", unifier_records(3, seed=1))
    data = csv.read_bytes()
    await pmo_api.create_import(
        project_id=project.id,
        user=user,
        store=store,
        source_kind="unifier",
        file=UploadFile(
            BytesIO(data),
            size=len(data),
            filename=csv.name,
            headers=Headers({"content-type": "text/csv"}),
        ),
        bp_type="Change Order",
        bp_category="change_order",
    )
    await store.put(letterhead_key(tenant_id), b"PK letterhead", "application/octet-stream")
    async with owner.begin() as conn:
        await conn.execute(
            text(
                "insert into ai_usage (tenant_id, task, model, input_tokens, output_tokens, "
                "usd_estimate) values (:t, 'ask_document', 'claude-opus-5-5', 10, 5, 0.01)"
            ),
            {"t": tenant_id},
        )
    if run_jobs:
        ctx = WorkerContext(
            store=store,
            backends=FixedBackends(FakeBackend()),
            directory=FakeDirectory({}),
            mailer=MemoryMailer(),
        )
        await in_process_drain(owner, ctx, tenant_id)()


@pytest_asyncio.fixture
async def companies(
    owner_engine: AsyncEngine, store: ObjectStore
) -> AsyncIterator[list[uuid.UUID]]:
    """Two company ids; whatever is left of them is removed afterwards."""
    ids = [uuid.uuid4(), uuid.uuid4()]
    yield ids
    for tenant_id in ids:
        await wipe_tenant(owner_engine, store, tenant_id, force=True)
    async with owner_engine.begin() as conn:
        await conn.execute(text("delete from ai_usage where tenant_id = any(:ids)"), {"ids": ids})


async def test_wipe_touches_only_that_tenant(
    owner_engine: AsyncEngine, store: ObjectStore, companies: list[uuid.UUID], tmp_path: Path
) -> None:
    wiped, kept = companies
    for tenant_id in companies:
        await _populate(owner_engine, store, tenant_id, tmp_path, run_jobs=True)
    before = await _counts(owner_engine, wiped)
    kept_before = await _counts(owner_engine, kept)
    kept_objects = await _objects(store, kept)
    for table in (
        "projects",
        "contracts",
        "registers",
        "documents",
        "pmo_imports",
        "pmo_import_files",
        "audit_events",
        "jobs",
    ):
        assert before[table] > 0, table
    wiped_objects = await _objects(store, wiped)
    assert letterhead_key(wiped) in wiped_objects
    assert len(wiped_objects) >= 3  # the contract PDF, the PMO file and the letterhead

    report = await wipe_tenant(owner_engine, store, wiped)

    after = await _counts(owner_engine, wiped)
    assert {t: n for t, n in after.items() if n} == {"ai_usage": 1}  # spend history survives
    assert report.tables == {t: n for t, n in before.items() if t not in KEPT_TABLES}
    assert report.objects == len(wiped_objects)
    assert await _objects(store, wiped) == []
    assert await _counts(owner_engine, kept) == kept_before
    assert sorted(await _objects(store, kept)) == sorted(kept_objects)


async def test_wipe_order_respects_foreign_keys(owner_engine: AsyncEngine) -> None:
    async with owner_engine.connect() as conn:
        order = await tenant_tables(conn)
        edges = (
            await conn.execute(
                text(
                    "select conrelid::regclass::text, confrelid::regclass::text "
                    "from pg_constraint where contype = 'f' "
                    "and connamespace = 'public'::regnamespace and not condeferrable"
                )
            )
        ).all()
    assert "ai_usage" not in order and "tenants" not in order
    assert {"tenders", "bidders"} <= set(order)  # they refer to each other (deferrable key)
    assert {"projects", "clocks", "cost_lines", "audit_events", "jobs"} <= set(order)
    position = {table: n for n, table in enumerate(order)}
    checked = 0
    for child, parent in edges:
        if child != parent and child in position and parent in position:
            assert position[child] < position[parent], (child, parent)
            checked += 1
    assert checked > 20
    # Self-references are left to the one statement that deletes the table's rows.
    assert delete_order({"a", "b"}, [("a", "a"), ("a", "b")]) == ["a", "b"]
    with pytest.raises(ValueError, match="cycle"):
        delete_order({"a", "b"}, [("a", "b"), ("b", "a")])


async def test_wipe_refuses_jobs_in_flight_unless_forced(
    owner_engine: AsyncEngine, store: ObjectStore, companies: list[uuid.UUID], tmp_path: Path
) -> None:
    tenant_id = companies[0]
    await _populate(owner_engine, store, tenant_id, tmp_path, run_jobs=False)  # jobs queued
    with pytest.raises(WipeRefused) as refused:
        await wipe_tenant(owner_engine, store, tenant_id)
    assert refused.value.in_flight == 2  # the register reading and the import
    assert (await _counts(owner_engine, tenant_id))["projects"] == 1  # nothing deleted

    report = await wipe_tenant(owner_engine, store, tenant_id, force=True)
    assert report.tables["jobs"] == 2
    assert {t: n for t, n in (await _counts(owner_engine, tenant_id)).items() if n} == {
        "ai_usage": 1
    }
