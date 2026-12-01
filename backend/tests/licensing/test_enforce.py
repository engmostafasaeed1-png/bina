"""API enforcement: licensed modules, seats and read-only, applied by ``module_guard``."""

import io
import uuid
from collections.abc import AsyncIterator
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest
import pytest_asyncio
from fastapi import APIRouter, Depends
from httpx import ASGITransport
from pypdf import PdfWriter
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.directory import DirectoryUser, FakeDirectory, get_directory
from app.documents.router import get_object_store
from app.documents.storage import ObjectStore
from app.licensing import state
from app.licensing.enforce import module_guard
from app.main import create_app
from app.notices import clocks
from tests.jwt_helpers import make_token
from tests.licensing.conftest import accept, audit_rows, issue_text, person
from tests.notices.conftest import (
    OWNER_IDS,
    SeededContract,
    add_event,
    add_register,
    chain_duties,
    register_tenants,
    seed_contract,
)

__all__ = ["register_tenants"]

pytestmark = pytest.mark.usefixtures("oidc_patched", "lic_tenants", "register_tenants")

RIYADH = ZoneInfo("Asia/Riyadh")
NOW = datetime(2027, 3, 4, 9, tzinfo=RIYADH)
AFTER_GRACE = datetime(2028, 3, 1, 9, tzinfo=RIYADH)  # past 2027-12-31 plus 30 days
ONE_YEAR = {"starts_on": "2027-01-01", "ends_on": "2027-12-31"}

NOT_LICENSED = "Your company's licence doesn't include this module."
NO_SEAT = "You don't have a seat in this module. Ask your admin for a seat."
READ_ONLY = (
    "Your licence has expired. Project 3D AI is read-only: you can view and export, but not "
    "create or change anything. New deadlines are no longer tracked."
)


class Today:
    """The licence clock the tests move (``state.now``)."""

    def __init__(self) -> None:
        self.value = NOW

    def set(self, value: datetime) -> None:
        self.value = value


@pytest.fixture
def today(monkeypatch: pytest.MonkeyPatch) -> Today:
    moving = Today()
    monkeypatch.setattr(state, "now", lambda: moving.value)
    monkeypatch.setattr(clocks, "now", lambda: NOW)  # clock dates stay put
    return moving


def directory(tenant: uuid.UUID) -> FakeDirectory:
    people = [
        person("u1", "admin"),
        person("cm", "contracts_manager"),
        person("cm2", "contracts_manager"),
        person("v1", "viewer"),
    ]
    owners = [DirectoryUser(i, i, f"{i}@example.com", frozenset({"viewer"})) for i in OWNER_IDS]
    return FakeDirectory({tenant: people + owners})


@pytest_asyncio.fixture
async def client(
    lic_tenants: list[uuid.UUID], store: ObjectStore, today: Today
) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app()
    app.dependency_overrides[get_directory] = lambda: directory(lic_tenants[0])
    app.dependency_overrides[get_object_store] = lambda: store
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


def auth(tenant: uuid.UUID, sub: str, *roles: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {make_token(tenant, list(roles), sub=sub)}"}


async def seat(owner_engine: AsyncEngine, tenant: uuid.UUID, user_id: str, key: str) -> None:
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "insert into licence_seats (tenant_id, user_id, seat_key, assigned_by) "
                "values (:t, :u, :k, 'u1')"
            ),
            {"t": tenant, "u": user_id, "k": key},
        )


def pdf() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    writer.add_metadata({"/Title": uuid.uuid4().hex})  # a distinct file each time
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def denied(response: httpx.Response, code: str, detail: str) -> None:
    assert response.status_code == 403, response.text
    assert response.json() == {"detail": detail, "code": code}


async def count(owner_engine: AsyncEngine, table: str, tenant: uuid.UUID) -> int:
    sql = text(f"select count(*) from {table} where tenant_id = :t")  # noqa: S608 (test tables)
    async with owner_engine.connect() as conn:
        return int((await conn.execute(sql, {"t": tenant})).scalar_one())


async def running_clock(
    client: httpx.AsyncClient,
    owner_engine: AsyncEngine,
    store: ObjectStore,
    tenant: uuid.UUID,
    *,
    follow_on: bool = False,
) -> tuple[SeededContract, str]:
    """A running clock (``cm`` needs a notices seat), optionally naming a follow-on claim."""
    seeded = await seed_contract(owner_engine, store, tenant)
    duties = [("20.2.1", "notice_to_send", "confirmed")]
    if follow_on:
        duties.append(("20.2.4", "claim", "confirmed"))
    ids = await add_register(owner_engine, seeded, duties)
    if follow_on:
        await chain_duties(owner_engine, ids[0], ids[1])
    event_id = await add_event(owner_engine, seeded, ids[0], date(2027, 3, 3))
    r = await client.post(
        f"/events/{event_id}/confirm",
        headers=auth(tenant, "cm", "contracts_manager"),
        json={"owner_user_id": "kc-owner-1"},
    )
    assert r.status_code == 201, r.text
    return seeded, r.json()["id"]


async def upload_signed(
    client: httpx.AsyncClient, tenant: uuid.UUID, clock_id: str, sub: str = "cm"
) -> httpx.Response:
    return await client.post(
        f"/clocks/{clock_id}/signed-copy",
        headers=auth(tenant, sub, "contracts_manager"),
        files={"file": ("signed.pdf", pdf(), "application/pdf")},
    )


async def mark_sent(
    client: httpx.AsyncClient, tenant: uuid.UUID, clock_id: str, document_id: str, sub: str = "cm"
) -> httpx.Response:
    return await client.post(
        f"/clocks/{clock_id}/sent",
        headers=auth(tenant, sub, "contracts_manager"),
        json={"sent_on": "2027-03-04", "signed_copy_document_id": document_id},
    )


async def renew(tenant: uuid.UUID, client: httpx.AsyncClient, **overrides: Any) -> None:
    """Upload a newer licence as the admin (the licence routes are never blocked)."""
    fields: dict[str, Any] = {
        "licence_id": "LIC-2027-002",
        "issued_at": "2027-02-01T00:00:00+00:00",
        **ONE_YEAR,
    }
    fields.update(overrides)
    r = await client.post(
        "/licence",
        headers=auth(tenant, "u1", "admin"),
        files={"file": ("a.bina-licence", issue_text(tenant_id=tenant, **fields).encode())},
    )
    assert r.status_code == 201, r.text


async def test_no_licence_core_works_notices_403_module_not_licensed(
    client: httpx.AsyncClient, lic_tenants: list[uuid.UUID]
) -> None:
    tenant = lic_tenants[0]
    cm = auth(tenant, "cm", "contracts_manager")

    assert (await client.get("/projects", headers=cm)).status_code == 200
    created = await client.post("/projects", headers=cm, json={"name": "Tower", "code": "TWR"})
    assert created.status_code == 201, created.text
    denied(await client.get("/deadlines", headers=cm), "module_not_licensed", NOT_LICENSED)
    denied(
        await client.post(f"/duties/{uuid.uuid4()}/confirm", headers=cm, json={}),
        "module_not_licensed",
        NOT_LICENSED,
    )


async def test_no_seat_403_for_contracts_manager(
    client: httpx.AsyncClient, lic_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = lic_tenants[0]
    await accept(tenant, **ONE_YEAR, modules=["notices_claims"], seats=2)
    cm = auth(tenant, "cm", "contracts_manager")
    url = f"/duties/{uuid.uuid4()}/confirm"

    denied(await client.post(url, headers=cm, json={}), "no_seat", NO_SEAT)

    await seat(owner_engine, tenant, "cm", "pooled")
    assert (await client.post(url, headers=cm, json={})).status_code == 404  # passes the guard


async def test_admin_without_seat_is_viewer_in_module_but_manages_settings(
    client: httpx.AsyncClient, lic_tenants: list[uuid.UUID]
) -> None:
    tenant = lic_tenants[0]
    await accept(tenant, **ONE_YEAR, modules=["notices_claims"], seats=2)
    admin = auth(tenant, "u1", "admin")

    assert (await client.get("/deadlines", headers=admin)).status_code == 200
    denied(
        await client.post(f"/duties/{uuid.uuid4()}/confirm", headers=admin, json={}),
        "no_seat",
        NO_SEAT,
    )
    r = await client.put(
        "/settings", headers=admin, json={"timezone": "Asia/Riyadh", "weekend": [5, 6]}
    )
    assert r.status_code == 200, r.text


async def test_viewer_without_seat_reads_and_gets_forbidden_on_write(
    client: httpx.AsyncClient, lic_tenants: list[uuid.UUID]
) -> None:
    tenant = lic_tenants[0]
    await accept(tenant, **ONE_YEAR, modules=["notices_claims"], seats=2)
    viewer = auth(tenant, "v1", "viewer")

    assert (await client.get("/deadlines", headers=viewer)).status_code == 200
    r = await client.post(f"/duties/{uuid.uuid4()}/confirm", headers=viewer, json={})
    assert r.status_code == 403
    assert r.json()["code"] == "forbidden"  # not no_seat: a viewer needs no seat


async def test_read_only_blocks_core_and_module_writes(
    client: httpx.AsyncClient, lic_tenants: list[uuid.UUID], owner_engine: AsyncEngine, today: Today
) -> None:
    tenant = lic_tenants[0]
    await accept(tenant, **ONE_YEAR, modules=["notices_claims"], seats=2)
    await seat(owner_engine, tenant, "cm", "pooled")
    today.set(AFTER_GRACE)
    cm = auth(tenant, "cm", "contracts_manager")

    for response in (
        await client.post("/projects", headers=cm, json={"name": "Tower", "code": "TWR"}),
        await client.put(
            "/settings", headers=auth(tenant, "u1", "admin"), json={"timezone": "Asia/Riyadh"}
        ),
        await client.post(
            f"/documents/{uuid.uuid4()}/questions", headers=cm, json={"question": "Who pays?"}
        ),
        await client.post(f"/duties/{uuid.uuid4()}/confirm", headers=cm, json={}),
    ):
        denied(response, "licence_expired_read_only", READ_ONLY)


async def test_read_only_allows_reads_exports_licence_upload_and_seats(
    client: httpx.AsyncClient,
    lic_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
    today: Today,
) -> None:
    tenant = lic_tenants[0]
    await accept(tenant, **ONE_YEAR, modules=["notices_claims"], seats=2)
    await seat(owner_engine, tenant, "cm", "pooled")
    seeded = await seed_contract(owner_engine, store, tenant)
    today.set(AFTER_GRACE)
    cm = auth(tenant, "cm", "contracts_manager")
    admin = auth(tenant, "u1", "admin")

    assert (await client.get("/deadlines", headers=cm)).status_code == 200
    assert (await client.get("/projects", headers=cm)).status_code == 200
    csv = await client.get(f"/contracts/{seeded.contract_id}/events/dismissed.csv", headers=cm)
    assert csv.status_code == 200, csv.text
    docx = await client.get(f"/drafts/{uuid.uuid4()}.docx", headers=cm)
    assert docx.status_code == 404  # past the guard: there is just no such draft

    await renew(tenant, client, starts_on="2028-01-01", ends_on="2028-12-31")
    r = await client.put("/licence/seats/cm2/pooled", headers=admin)
    assert r.status_code == 204, r.text


@pytest.mark.parametrize("how", ["read_only", "notices_dropped"])
async def test_mark_sent_with_signed_copy_upload_works_read_only_and_when_notices_dropped(
    client: httpx.AsyncClient,
    lic_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
    today: Today,
    how: str,
) -> None:
    tenant = lic_tenants[0]
    await accept(
        tenant, **ONE_YEAR, seat_mode="per_module", modules={"notices_claims": 1, "pmo": 1}
    )
    await seat(owner_engine, tenant, "cm", "notices_claims")
    _, clock_id = await running_clock(client, owner_engine, store, tenant)

    if how == "read_only":
        today.set(AFTER_GRACE)
    else:
        await renew(tenant, client, seat_mode="per_module", modules={"pmo": 1})

    uploaded = await upload_signed(client, tenant, clock_id)
    assert uploaded.status_code == 201, uploaded.text
    sent = await mark_sent(client, tenant, clock_id, uploaded.json()["document_id"])
    assert sent.status_code == 200, sent.text
    assert sent.json()["clock"]["status"] == "sent"


async def test_recording_their_notice_works_read_only(
    client: httpx.AsyncClient,
    lic_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
    today: Today,
) -> None:
    """Ruling T5-R4: on a read-only licence a developer can still record that the other
    side's notice arrived, while other writes stay refused."""
    tenant = lic_tenants[0]
    await accept(tenant, **ONE_YEAR, modules=["notices_claims"], seats=2)
    await seat(owner_engine, tenant, "cm", "pooled")
    seeded = await seed_contract(owner_engine, store, tenant)
    (theirs,) = await add_register(
        owner_engine, seeded, [("20.2.1", "notice_to_send", "confirmed")]
    )
    async with owner_engine.begin() as conn:  # one row, by id
        await conn.execute(
            text("update notice_duties set owed_by = 'other_side' where id = :id"),
            {"id": theirs},
        )
    event_id = await add_event(owner_engine, seeded, theirs, date(2027, 2, 1))
    cm = auth(tenant, "cm", "contracts_manager")
    started = await client.post(
        f"/events/{event_id}/confirm", headers=cm, json={"owner_user_id": "kc-owner-1"}
    )
    assert started.status_code == 201, started.text
    clock_id = started.json()["id"]

    today.set(AFTER_GRACE)

    r = await client.post(
        f"/clocks/{clock_id}/received", headers=cm, json={"received_on": "2027-03-04"}
    )
    assert r.status_code == 200, r.text
    assert (r.json()["clock"]["status"], r.json()["clock"]["late_by_days"]) == ("received", 3)
    denied(
        await client.post(f"/clocks/{clock_id}/withdraw", headers=cm, json={"reason": "No."}),
        "licence_expired_read_only",
        READ_ONLY,
    )


@pytest.mark.parametrize(
    ("how", "code"),
    [
        ("read_only", "licence_expired_read_only"),
        ("notices_dropped", "module_not_licensed"),
    ],
)
async def test_mark_sent_may_propose_follow_on_clocks_but_nobody_can_confirm_them(
    client: httpx.AsyncClient,
    lic_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
    today: Today,
    how: str,
    code: str,
) -> None:
    """Follow-on clocks proposed by an exempt Mark sent stay ``proposed``: confirming is a
    normal write, refused while read-only or after notices is dropped."""
    tenant = lic_tenants[0]
    await accept(tenant, **ONE_YEAR, modules=["notices_claims", "pmo"], seats=2)
    await seat(owner_engine, tenant, "cm", "pooled")
    _, clock_id = await running_clock(client, owner_engine, store, tenant, follow_on=True)
    if how == "read_only":
        today.set(AFTER_GRACE)
    else:
        await renew(tenant, client, modules=["pmo"], seats=2)

    uploaded = await upload_signed(client, tenant, clock_id)
    sent = await mark_sent(client, tenant, clock_id, uploaded.json()["document_id"])

    assert sent.status_code == 200, sent.text
    [follow] = sent.json()["follow_ons"]
    assert follow["status"] == "proposed"
    r = await client.post(
        f"/clocks/{follow['id']}/confirm",
        headers=auth(tenant, "cm", "contracts_manager"),
        json={"owner_user_id": "kc-owner-1"},
    )
    assert r.status_code == 403
    assert r.json()["code"] == code


async def test_mark_sent_after_renewal_switches_to_per_module_and_drops_notices(
    client: httpx.AsyncClient,
    lic_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = lic_tenants[0]
    await accept(tenant, **ONE_YEAR, modules=["notices_claims"], seats=2)
    await seat(owner_engine, tenant, "cm", "pooled")
    _, clock_id = await running_clock(client, owner_engine, store, tenant)

    await renew(tenant, client, seat_mode="per_module", modules={"pmo": 1}, seats=None)

    uploaded = await upload_signed(client, tenant, clock_id)
    assert uploaded.status_code == 201, uploaded.text
    sent = await mark_sent(client, tenant, clock_id, uploaded.json()["document_id"])
    assert sent.status_code == 200, sent.text


async def test_without_any_licence_exempt_routes_need_the_role_only(
    client: httpx.AsyncClient,
    lic_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    """A Plan 02 tenant upgraded before its first licence: no deadline is blocked."""
    tenant = lic_tenants[0]
    await accept(tenant, **ONE_YEAR, modules=["notices_claims"], seats=2)
    await seat(owner_engine, tenant, "cm", "pooled")
    _, clock_id = await running_clock(client, owner_engine, store, tenant)
    async with owner_engine.begin() as conn:  # back to the pre-licensing state
        for table in ("licence_notices", "licence_seats", "licences", "licence_clock"):
            await conn.execute(
                text(f"delete from {table} where tenant_id = :t"),  # noqa: S608 (test tables)
                {"t": tenant},
            )

    uploaded = await upload_signed(client, tenant, clock_id, sub="cm2")
    assert uploaded.status_code == 201, uploaded.text
    sent = await mark_sent(client, tenant, clock_id, uploaded.json()["document_id"], sub="cm2")
    assert sent.status_code == 200, sent.text
    viewer = await client.post(
        f"/clocks/{clock_id}/sent",
        headers=auth(tenant, "v1", "viewer"),
        json={"sent_on": "2027-03-04", "signed_copy_document_id": str(uuid.uuid4())},
    )
    assert viewer.status_code == 403
    assert viewer.json()["code"] == "forbidden"
    denied(
        await client.post(
            f"/duties/{uuid.uuid4()}/confirm",
            headers=auth(tenant, "cm2", "contracts_manager"),
            json={},
        ),
        "module_not_licensed",
        NOT_LICENSED,
    )


async def test_exempt_routes_still_need_a_seat(
    client: httpx.AsyncClient,
    lic_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
    today: Today,
) -> None:
    tenant = lic_tenants[0]
    await accept(tenant, **ONE_YEAR, modules=["notices_claims"], seats=2)
    await seat(owner_engine, tenant, "cm", "pooled")
    _, clock_id = await running_clock(client, owner_engine, store, tenant)
    today.set(AFTER_GRACE)

    denied((await upload_signed(client, tenant, clock_id, sub="cm2")), "no_seat", NO_SEAT)
    r = await mark_sent(client, tenant, clock_id, str(uuid.uuid4()), sub="cm2")
    denied(r, "no_seat", NO_SEAT)


async def test_general_document_upload_refused_when_read_only(
    client: httpx.AsyncClient,
    lic_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
    today: Today,
) -> None:
    tenant = lic_tenants[0]
    await accept(tenant, **ONE_YEAR, modules=["notices_claims"], seats=2)
    await seat(owner_engine, tenant, "cm", "pooled")
    seeded = await seed_contract(owner_engine, store, tenant)
    today.set(AFTER_GRACE)
    cm = auth(tenant, "cm", "contracts_manager")

    denied(
        await client.post(
            "/documents",
            headers=cm,
            data={"title": "Spec", "kind": "other"},
            files={"file": ("a.pdf", pdf(), "application/pdf")},
        ),
        "licence_expired_read_only",
        READ_ONLY,
    )
    denied(
        await client.post(
            f"/projects/{seeded.project_id}/letters",
            headers=cm,
            files={"file": ("a.pdf", pdf(), "application/pdf")},
        ),
        "licence_expired_read_only",
        READ_ONLY,
    )


async def test_notices_dropped_documents_stay_open_but_letters_are_refused(
    client: httpx.AsyncClient,
    lic_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = lic_tenants[0]
    await accept(tenant, **ONE_YEAR, modules=["notices_claims", "pmo"], seats=2)
    await renew(tenant, client, modules=["pmo"], seats=2)
    seeded = await seed_contract(owner_engine, store, tenant)
    cm = auth(tenant, "cm", "contracts_manager")

    r = await client.post(
        "/documents",
        headers=cm,
        data={"title": "Spec", "kind": "other"},
        files={"file": ("a.pdf", pdf(), "application/pdf")},
    )
    assert r.status_code == 201, r.text
    denied(
        await client.post(
            f"/projects/{seeded.project_id}/letters",
            headers=cm,
            files={"file": ("a.pdf", pdf(), "application/pdf")},
        ),
        "module_not_licensed",
        NOT_LICENSED,
    )


async def test_signed_copy_refused_for_clock_not_running(
    client: httpx.AsyncClient,
    lic_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = lic_tenants[0]
    await accept(tenant, **ONE_YEAR, modules=["notices_claims"], seats=2)
    await seat(owner_engine, tenant, "cm", "pooled")
    _, sent_clock = await running_clock(client, owner_engine, store, tenant)
    _, withdrawn_clock = await running_clock(client, owner_engine, store, tenant)
    cm = auth(tenant, "cm", "contracts_manager")

    first = await upload_signed(client, tenant, sent_clock)
    assert (
        await mark_sent(client, tenant, sent_clock, first.json()["document_id"])
    ).status_code == 200
    w = await client.post(
        f"/clocks/{withdrawn_clock}/withdraw", headers=cm, json={"reason": "Not needed."}
    )
    assert w.status_code == 200, w.text

    for clock_id in (sent_clock, withdrawn_clock):
        r = await upload_signed(client, tenant, clock_id)
        assert r.status_code == 409, r.text
        assert r.json()["code"] == "clock_not_running"


async def test_signed_copy_creates_no_job_and_no_letter(
    client: httpx.AsyncClient,
    lic_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
    today: Today,
) -> None:
    tenant = lic_tenants[0]
    await accept(tenant, **ONE_YEAR, modules=["notices_claims"], seats=2)
    await seat(owner_engine, tenant, "cm", "pooled")
    _, clock_id = await running_clock(client, owner_engine, store, tenant)
    today.set(AFTER_GRACE)
    jobs, letters, audit = (
        await count(owner_engine, "jobs", tenant),
        await count(owner_engine, "letters", tenant),
        await audit_rows(tenant, "clock.signed_copy_uploaded"),
    )

    r = await upload_signed(client, tenant, clock_id)

    assert r.status_code == 201, r.text
    assert await count(owner_engine, "jobs", tenant) == jobs
    assert await count(owner_engine, "letters", tenant) == letters == 0
    assert len(await audit_rows(tenant, "clock.signed_copy_uploaded")) == len(audit) + 1


async def test_notices_dropped_reads_ok_writes_403(
    client: httpx.AsyncClient, lic_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = lic_tenants[0]
    await accept(tenant, **ONE_YEAR, modules=["notices_claims", "pmo"], seats=2)
    await seat(owner_engine, tenant, "cm", "pooled")
    await renew(tenant, client, modules=["pmo"], seats=2)
    cm = auth(tenant, "cm", "contracts_manager")

    assert (await client.get("/deadlines", headers=cm)).status_code == 200  # existing data
    denied(
        await client.post(f"/duties/{uuid.uuid4()}/confirm", headers=cm, json={}),
        "module_not_licensed",
        NOT_LICENSED,
    )


async def test_other_module_dropped_is_hidden(
    lic_tenants: list[uuid.UUID], client: httpx.AsyncClient
) -> None:
    tenant = lic_tenants[0]
    await accept(tenant, **ONE_YEAR, modules=["notices_claims", "pmo"], seats=2)
    await renew(tenant, client, modules=["notices_claims"], seats=2)  # pmo dropped
    extra = APIRouter(dependencies=[Depends(module_guard("pmo"))])

    @extra.get("/pmo-probe")
    async def probe() -> dict[str, bool]:
        return {"ok": True}

    app = create_app()
    app.include_router(extra)
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        r = await c.get("/pmo-probe", headers=auth(tenant, "cm", "contracts_manager"))

    denied(r, "module_not_licensed", NOT_LICENSED)  # unlike notices, other data is not readable


async def test_denial_audited_with_code(
    client: httpx.AsyncClient, lic_tenants: list[uuid.UUID]
) -> None:
    tenant = lic_tenants[0]

    r = await client.get("/deadlines", headers=auth(tenant, "cm", "contracts_manager"))

    assert r.status_code == 403
    [row] = await audit_rows(tenant, "licence.denied")
    assert (row.actor_id, row.target_id) == ("cm", "/deadlines")
    assert row.data == {"code": "module_not_licensed", "scope": "notices_claims"}


def _guards(route: Any) -> int:
    def walk(dependant: Any) -> int:
        own = 1 if getattr(dependant.call, "module_guard_scope", None) is not None else 0
        return own + sum(walk(d) for d in dependant.dependencies)

    return walk(route.dependant)


def _has_platform_owner_check(dependant: Any) -> bool:
    name = getattr(dependant.call, "__qualname__", "")
    return name.startswith("require_platform_owner.") or any(
        _has_platform_owner_check(d) for d in dependant.dependencies
    )


def _effective_routes(routes: list[Any]) -> list[Any]:
    """Every route with its effective dependencies; FastAPI keeps included routers lazy."""
    found: list[Any] = []
    for route in routes:
        if hasattr(route, "effective_candidates"):  # an included router
            found.extend(_effective_routes(route.effective_candidates()))
        elif getattr(route, "dependant", None) is not None:
            found.append(route)
    return found


def test_every_mutating_route_is_guarded() -> None:
    routes = _effective_routes(create_app().routes)
    checked = 0
    for route in routes:
        if route.path.startswith("/licence"):
            assert _guards(route) == 0, route.path
        elif route.path.startswith("/platform"):
            # The Platform tenant has no licence: owner routes carry require_platform_owner.
            assert _guards(route) == 0, route.path
            assert _has_platform_owner_check(route.dependant), route.path
        elif route.path == "/submit" or route.path.startswith("/submit/"):
            # A bidder's sealed submission link: no user, so no guard; the route checks the
            # company's licence itself (app.tenders.submission).
            assert _guards(route) == 0, route.path
        elif not route.methods <= {"GET", "HEAD"}:
            assert _guards(route) == 1, (sorted(route.methods), route.path)  # exactly one
            checked += 1
    assert checked > 25  # the walk saw the real routers, uploads and settings included
    paths = {(m, r.path) for r in routes for m in r.methods}
    assert ("POST", "/clocks/{clock_id}/signed-copy") in paths
    assert ("PUT", "/settings/letterhead") in paths
