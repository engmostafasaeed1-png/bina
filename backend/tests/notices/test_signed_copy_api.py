"""Signed copy upload: a PDF placed in the clock's project, never read as a letter."""

import io
import uuid
from collections.abc import AsyncIterator
from datetime import date, datetime
from zoneinfo import ZoneInfo

import httpx
import pytest
import pytest_asyncio
from httpx import ASGITransport
from pypdf import PdfWriter
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.directory import get_directory
from app.documents.router import get_object_store
from app.documents.storage import ObjectStore
from app.main import create_app
from app.notices import clocks
from tests.jwt_helpers import make_token
from tests.notices.conftest import SeededContract, add_event, add_register, owners, seed_contract

pytestmark = pytest.mark.usefixtures("oidc_patched", "register_tenants")

NOW = datetime(2027, 3, 4, 9, tzinfo=ZoneInfo("Asia/Riyadh"))


@pytest.fixture(autouse=True)
def fixed_now(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clocks, "now", lambda: NOW)


@pytest_asyncio.fixture
async def client(
    register_tenants: list[uuid.UUID], store: ObjectStore
) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app()
    app.dependency_overrides[get_directory] = lambda: owners(*register_tenants)
    app.dependency_overrides[get_object_store] = lambda: store
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


def auth(tenant: uuid.UUID, *roles: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {make_token(tenant, list(roles))}"}


def signed_pdf() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    writer.add_metadata({"/Title": uuid.uuid4().hex})  # a distinct file each time
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


async def running_clock(
    client: httpx.AsyncClient, owner_engine: AsyncEngine, store: ObjectStore, tenant: uuid.UUID
) -> tuple[SeededContract, str]:
    seeded = await seed_contract(owner_engine, store, tenant)
    [notice] = await add_register(owner_engine, seeded, [("20.2.1", "notice_to_send", "confirmed")])
    event_id = await add_event(owner_engine, seeded, notice, date(2027, 3, 3))
    r = await client.post(
        f"/events/{event_id}/confirm",
        headers=auth(tenant, "contracts_manager"),
        json={"owner_user_id": "kc-owner-1"},
    )
    assert r.status_code == 201, r.text
    return seeded, r.json()["id"]


async def upload(
    client: httpx.AsyncClient,
    tenant: uuid.UUID,
    clock_id: str,
    data: bytes,
    role: str = "contracts_manager",
) -> httpx.Response:
    return await client.post(
        f"/clocks/{clock_id}/signed-copy",
        headers=auth(tenant, role),
        data={"title": "Signed notice, clause 20.2.1"},
        files={"file": ("signed.pdf", data, "application/pdf")},
    )


async def count(owner_engine: AsyncEngine, table: str, tenant: uuid.UUID) -> int:
    sql = text(f"select count(*) from {table} where tenant_id = :t")  # noqa: S608 (test tables)
    async with owner_engine.connect() as conn:
        return int((await conn.execute(sql, {"t": tenant})).scalar_one())


async def test_signed_copy_is_a_project_document_with_no_reading(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = register_tenants[0]
    _, clock_id = await running_clock(client, owner_engine, store, tenant)
    jobs_before = await count(owner_engine, "jobs", tenant)

    r = await upload(client, tenant, clock_id, signed_pdf())

    assert r.status_code == 201, r.text
    document_id = r.json()["document_id"]
    async with owner_engine.connect() as conn:
        kind, title = (
            await conn.execute(
                text("select kind, title from documents where id = :d"), {"d": document_id}
            )
        ).one()
        audit = list(
            await conn.execute(
                text(
                    "select target_id, data from audit_events "
                    "where tenant_id = :t and action = 'clock.signed_copy_uploaded'"
                ),
                {"t": tenant},
            )
        )
    assert (kind, title) == ("correspondence", "Signed notice, clause 20.2.1")
    assert [(a.target_id, a.data) for a in audit] == [
        (clock_id, {"document_id": document_id, "reused": False})
    ]
    # Not a letter, and no job of any kind was queued.
    assert await count(owner_engine, "letters", tenant) == 0
    jobs_after = await count(owner_engine, "jobs", tenant)
    assert jobs_after == jobs_before

    r = await client.post(
        f"/clocks/{clock_id}/sent",
        headers=auth(tenant, "contracts_manager"),
        json={"sent_on": "2027-03-04", "signed_copy_document_id": document_id},
    )
    assert r.status_code == 200, r.text
    assert r.json()["clock"]["signed_copy_document_id"] == document_id
    assert r.json()["clock"]["timezone"] == "Asia/Riyadh"  # reminder times are in this zone


async def test_signed_copy_refused_unless_running_and_decider(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = register_tenants[0]
    _, clock_id = await running_clock(client, owner_engine, store, tenant)
    for role in ("project_user", "viewer"):
        r = await upload(client, tenant, clock_id, signed_pdf(), role=role)
        assert (r.status_code, r.json()["code"]) == (403, "forbidden"), role
    r = await upload(client, tenant, clock_id, b"not a pdf")
    assert (r.status_code, r.json()["code"]) == (422, "not_pdf")
    r = await upload(client, tenant, str(uuid.uuid4()), signed_pdf())
    assert (r.status_code, r.json()["code"]) == (404, "not_found")

    r = await client.post(
        f"/clocks/{clock_id}/withdraw",
        headers=auth(tenant, "contracts_manager"),
        json={"reason": "Settled."},
    )
    assert r.status_code == 200, r.text
    r = await upload(client, tenant, clock_id, signed_pdf())
    assert (r.status_code, r.json()["code"]) == (409, "clock_not_running")
    assert await count(owner_engine, "signed_copies", tenant) == 0


async def test_duplicate_reused_only_within_the_project(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = register_tenants[0]
    _, clock_id = await running_clock(client, owner_engine, store, tenant)
    data = signed_pdf()
    first = await upload(client, tenant, clock_id, data)
    assert first.status_code == 201, first.text
    again = await upload(client, tenant, clock_id, data)
    assert again.status_code == 201, again.text
    assert again.json() == first.json()

    # The same file under another project's clock is refused; its id is not revealed.
    _, other_clock = await running_clock(client, owner_engine, store, tenant)
    r = await upload(client, tenant, other_clock, data)
    assert (r.status_code, r.json()["code"]) == (409, "duplicate_elsewhere")
    assert "id" not in r.json()

    # So is a plain document upload that belongs to no project.
    loose = signed_pdf()
    r = await client.post(
        "/documents",
        headers=auth(tenant, "contracts_manager"),
        data={"title": "Loose", "kind": "correspondence"},
        files={"file": ("loose.pdf", loose, "application/pdf")},
    )
    assert r.status_code == 201, r.text
    r = await upload(client, tenant, clock_id, loose)
    assert (r.status_code, r.json()["code"]) == (409, "duplicate_elsewhere")
