"""Fixtures for PMO tests: real Postgres and S3, the API app, and a worker that runs jobs."""

import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio
from httpx import ASGITransport
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.ai.fake_backend import FakeBackend
from app.ai.gateway import FixedBackends
from app.config import get_settings
from app.db import tenant_session
from app.directory import FakeDirectory
from app.documents.router import get_object_store
from app.documents.storage import ObjectStore
from app.mail import MemoryMailer
from app.main import create_app
from app.projects.models import Project
from app.worker import main as worker_main
from app.worker.handlers import WorkerContext
from app.worker.main import run_worker
from tests.documents.conftest import make_user, oidc_patched, store, tenants
from tests.jwt_helpers import make_token

__all__ = ["make_user", "oidc_patched", "store", "tenants"]


# The tenants of the running test: ``drain_jobs`` waits for their jobs only.
_OWN_TENANTS: list[uuid.UUID] = []


async def _clear_jobs(owner_engine: AsyncEngine, tenant_ids: list[uuid.UUID]) -> None:
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("delete from jobs where tenant_id = any(:ids)"), {"ids": tenant_ids}
        )


def own_tenants() -> list[uuid.UUID]:
    """The running test's tenants (``pmo_tenants``), to scope owner-engine statements."""
    return list(_OWN_TENANTS)


async def _nothing(ctx: WorkerContext) -> int:
    return 0


async def _nothing_swept(store: ObjectStore) -> int:
    return 0


@pytest_asyncio.fixture
async def pmo_tenants(
    tenants: list[uuid.UUID], owner_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[list[uuid.UUID]]:
    """Two fresh tenant ids; their PMO rows, jobs and projects go afterwards.

    The database is shared with local development, so a test touches only its own tenants'
    rows (FW-R4): it never empties the job queue, and the worker it runs sends no reminders or
    licence warnings (those go over every tenant in the database). Projects cascade to the PMO
    tables.
    """
    monkeypatch.setattr(worker_main, "send_due_reminders", _nothing)
    monkeypatch.setattr(worker_main, "send_licence_warnings", _nothing)
    monkeypatch.setattr(worker_main, "sweep_escrow_imports", _nothing_swept)
    _OWN_TENANTS[:] = tenants
    yield tenants
    _OWN_TENANTS.clear()
    await _clear_jobs(owner_engine, tenants)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("delete from projects where tenant_id = any(:ids)"), {"ids": tenants}
        )


@pytest_asyncio.fixture
async def client(
    pmo_tenants: list[uuid.UUID], store: ObjectStore, oidc_patched: None
) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app()
    app.dependency_overrides[get_object_store] = lambda: store
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


@pytest.fixture
def worker_ctx(store: ObjectStore) -> WorkerContext:
    return WorkerContext(
        store=store,
        backends=FixedBackends(FakeBackend()),
        directory=FakeDirectory({}),
        mailer=MemoryMailer(),
    )


def token(tenant: uuid.UUID, *roles: str, sub: str = "user-1") -> str:
    return make_token(tenant, list(roles), sub=sub)


def bearer(tenant: uuid.UUID, *roles: str, sub: str = "user-1") -> dict[str, str]:
    return {"Authorization": f"Bearer {token(tenant, *roles, sub=sub)}"}


async def seed_project(tenant_id: uuid.UUID) -> uuid.UUID:
    """A project in ``tenant_id`` (inserted as the runtime role, under row-level security)."""
    project_id = uuid.uuid4()
    async with tenant_session(tenant_id) as session:
        session.add(
            Project(id=project_id, tenant_id=tenant_id, name="Tower", code="TWR", created_by="u")
        )
    return project_id


async def seed_pmo_settings(
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    *,
    currency: str | None = "SAR",
    erp_system: str | None = "sap_s4hana",
    erp_project_ref: str | None = None,
) -> None:
    """Set (or replace) the project's PMO settings that ERP imports need."""
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "insert into pmo_projects (tenant_id, project_id, currency, erp_system, "
                "erp_project_ref, updated_by) values (:t, :p, :c, :e, :r, 'u') "
                "on conflict (project_id) do update set currency = excluded.currency, "
                "erp_system = excluded.erp_system, erp_project_ref = excluded.erp_project_ref"
            ),
            {"t": tenant_id, "p": project_id, "c": currency, "e": erp_system, "r": erp_project_ref},
        )


def xer_bytes(tag: str | None = None, padding: int = 0) -> bytes:
    """A minimal XER (header line only). ``tag`` makes the bytes, and so the sha256, distinct."""
    unique = tag or uuid.uuid4().hex
    head = f"ERMHDR\t20.12\t2026-01-01\tProject\tadmin\tdb\tProject Management\tSAR\n%T\t{unique}\n"
    return head.encode() + b"%E\n" + b"x" * padding


async def upload(
    client: httpx.AsyncClient,
    token: str,
    project_id: uuid.UUID,
    source_kind: str,
    path: Path | None,
    *,
    attachments: Path | None = None,
    **options: Any,
) -> httpx.Response:
    """POST an import. ``path`` is the primary file (None for none); ``options`` are form fields."""
    files: dict[str, tuple[str, bytes, str]] = {}
    if path is not None:
        files["file"] = (path.name, path.read_bytes(), "application/octet-stream")
    if attachments is not None:
        files["attachments"] = (attachments.name, attachments.read_bytes(), "application/zip")
    data = {"source_kind": source_kind, **{k: str(v) for k, v in options.items()}}
    return await client.post(
        f"/projects/{project_id}/pmo/imports",
        headers={"Authorization": f"Bearer {token}"},
        data=data,
        files=files or None,
    )


async def _claimable(engine: AsyncEngine) -> int:
    async with engine.connect() as conn:
        return int(
            (
                await conn.execute(
                    text(
                        "select count(*) from jobs where tenant_id = any(:ids) "
                        "and ((status = 'queued' and run_after <= now()) "
                        "or (status = 'running' and lease_until < now()))"
                    ),
                    {"ids": list(_OWN_TENANTS)},
                )
            ).scalar_one()
        )


async def drain_jobs(ctx: WorkerContext) -> int:
    """Run the worker until no job of the test's tenants is claimable; return how many loops
    ran. A job another tenant left due is run too if the worker claims it first."""
    engine = create_async_engine(get_settings().database_owner_url)
    loops = 0
    try:
        while await _claimable(engine) > 0:
            await run_worker(ctx, once=True)
            loops += 1
            assert loops < 50, "the queue never drained"
    finally:
        await engine.dispose()
    return loops
