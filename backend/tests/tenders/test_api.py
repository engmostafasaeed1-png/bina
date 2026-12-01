"""The tender API: tenders, documents, BOQ and bid import, roles and the licence module."""

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
import pytest_asyncio
from httpx import ASGITransport
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import tenant_session
from app.documents.models import Document
from app.licensing import state
from app.main import create_app
from app.projects.models import Project
from tests.documents.conftest import oidc_patched, store, tenants
from tests.jwt_helpers import make_token
from tests.licensing.conftest import accept, lic_tenants
from tests.tenders.fixtures import arabic_boq, priced_bid

__all__ = ["lic_tenants", "oidc_patched", "store", "tenants"]

pytestmark = pytest.mark.usefixtures("oidc_patched")

CM = "contracts_manager"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def bearer(tenant: uuid.UUID, *roles: str, sub: str = "user-1") -> dict[str, str]:
    return {"Authorization": f"Bearer {make_token(tenant, list(roles), sub=sub)}"}


@pytest_asyncio.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    app = create_app()
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


async def seed_project(tenant: uuid.UUID) -> uuid.UUID:
    project_id = uuid.uuid4()
    async with tenant_session(tenant) as session:
        session.add(
            Project(id=project_id, tenant_id=tenant, name="Tower", code="TWR", created_by="u")
        )
    return project_id


async def seed_document(tenant: uuid.UUID, title: str = "Covering letter") -> uuid.UUID:
    document_id = uuid.uuid4()
    async with tenant_session(tenant) as session:
        session.add(
            Document(
                id=document_id,
                tenant_id=tenant,
                title=title,
                kind="other",
                storage_key=f"{tenant}/{document_id}.pdf",
                sha256=document_id.hex * 2,
                size_bytes=1,
                page_count=2,
                has_text_layer=True,
                uploaded_by="u",
            )
        )
    return document_id


def upload(data: bytes, name: str = "boq.xlsx") -> dict[str, Any]:
    return {"file": (name, data, XLSX)}


async def new_tender(client: httpx.AsyncClient, tenant: uuid.UUID) -> str:
    project = await seed_project(tenant)
    created = await client.post(
        f"/projects/{project}/tenders", json={"title": "Main works"}, headers=bearer(tenant, CM)
    )
    assert created.status_code == 201, created.text
    return str(created.json()["id"])


async def rows(owner_engine: AsyncEngine, sql: str, **params: Any) -> list[Any]:
    async with owner_engine.connect() as conn:
        return list((await conn.execute(text(sql), params)).all())


def bid_file() -> bytes:
    return priced_bid(
        [
            ("1.1", "خرسانة مسلحة للأساسات", "م3", 120, 450, 54000),
            (None, "حديد التسليح", "طن", 15, 3200, 48000),
            ("7.7", "بند غير موجود", "م2", 1, 10, 10),
            (None, "الإجمالي", None, None, None, 102010),
        ]
    )


async def test_tender_boq_bidders_and_bid_round_trip(
    client: httpx.AsyncClient, tender_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = tender_tenants[0]
    project = await seed_project(tenant)
    created = await client.post(
        f"/projects/{project}/tenders",
        json={"title": "Main works", "commercial_weight": "60"},
        headers=bearer(tenant, CM),
    )
    assert created.status_code == 201, created.text
    tender = created.json()
    assert (tender["status"], tender["currency"], tender["commercial_weight"]) == (
        "draft",
        "SAR",
        "60.0000",
    )
    tid = tender["id"]

    patched = await client.patch(
        f"/tenders/{tid}", json={"status": "issued"}, headers=bearer(tenant, CM)
    )
    assert patched.json()["status"] == "issued"
    awarded = await client.patch(
        f"/tenders/{tid}", json={"status": "awarded"}, headers=bearer(tenant, CM)
    )
    assert awarded.status_code == 422  # the award sets it, not an edit

    document = await seed_document(tenant, "Particular conditions")
    attached = await client.post(
        f"/tenders/{tid}/documents",
        json={"document_id": str(document), "role": "contract"},
        headers=bearer(tenant, CM),
    )
    assert attached.status_code == 200, attached.text
    assert attached.json()["documents"] == [
        {"document_id": str(document), "title": "Particular conditions", "role": "contract"}
    ]
    missing = await client.post(
        f"/tenders/{tid}/documents",
        json={"document_id": str(uuid.uuid4()), "role": "boq"},
        headers=bearer(tenant, CM),
    )
    assert missing.status_code == 404

    imported = await client.post(
        f"/tenders/{tid}/boq", files=upload(arabic_boq()), headers=bearer(tenant, CM)
    )
    assert imported.status_code == 200, imported.text
    assert imported.json() == {
        "imported": 4,
        "sections": ["أعمال الخرسانة", "أعمال المباني"],
        "skipped": 2,
        "header_row": 1,
        "warnings": [],
    }
    boq = (await client.get(f"/tenders/{tid}/boq", headers=bearer(tenant, "viewer"))).json()
    assert [(i["seq"], i["ref"], i["quantity"]) for i in boq] == [
        (1, "1.1", "120.0000"),
        (2, "1.2", "15.0000"),
        (3, "2.1", "800.0000"),
        (4, "2.2", "1600.0000"),
    ]

    bidder = await client.post(
        f"/tenders/{tid}/bidders", json={"name": "Al-Bina Co"}, headers=bearer(tenant, CM)
    )
    assert bidder.status_code == 201, bidder.text
    bidder_id = bidder.json()["id"]
    again = await client.post(
        f"/tenders/{tid}/bidders", json={"name": " Al-Bina  Co "}, headers=bearer(tenant, CM)
    )
    assert (again.status_code, again.json()["code"]) == (409, "bidder_exists")

    too_high = await client.patch(
        f"/bidders/{bidder_id}", json={"technical_score": 101}, headers=bearer(tenant, CM)
    )
    assert too_high.status_code == 422
    scored = await client.patch(
        f"/bidders/{bidder_id}", json={"technical_score": "82.5"}, headers=bearer(tenant, CM)
    )
    assert scored.json()["technical_score"] == "82.5000"

    letter = await seed_document(tenant)
    report = await client.post(
        f"/bidders/{bidder_id}/bid",
        files=upload(bid_file(), "albina.xlsx"),
        data={"letter_document_id": str(letter), "submitted_on": "2026-11-20"},
        headers=bearer(tenant, CM),
    )
    assert report.status_code == 200, report.text
    body = report.json()
    assert (body["matched"], body["matched_by_ref"], body["matched_by_description"]) == (2, 1, 1)
    assert body["unpriced_items"] == 2
    assert body["stated_total"] == "102010"
    assert [(r["ref"], r["reason"], r["rate"]) for r in body["unmatched_rows"]] == [
        ("7.7", "no_match", "10")
    ]
    stored = await rows(
        owner_engine,
        "select i.seq, r.rate, r.amount from bid_rates r join boq_items i on i.id = r.boq_item_id "
        "where r.bid_id = :b order by i.seq",
        b=body["bid_id"],
    )
    assert [(s.seq, s.rate, s.amount) for s in stored] == [
        (1, 450, 54000),
        (2, 3200, 48000),
        (3, None, None),
        (4, None, None),
    ]

    # importing the bid again replaces its rates, on the same bid
    redo = await client.post(
        f"/bidders/{bidder_id}/bid", files=upload(bid_file()), headers=bearer(tenant, CM)
    )
    assert redo.json()["bid_id"] == body["bid_id"]
    assert (
        len(await rows(owner_engine, "select 1 from bid_rates where bid_id = :b", b=body["bid_id"]))
        == 4
    )

    shown = (await client.get(f"/tenders/{tid}", headers=bearer(tenant, "viewer"))).json()
    assert shown["item_count"] == 4
    [listed_bidder] = shown["bidders"]
    assert listed_bidder["bid"]["source_filename"] == "boq.xlsx"
    # the second import left the letter out, so the first import's letter stays linked
    assert listed_bidder["bid"]["letter_document_id"] == str(letter)
    listing = (
        await client.get(f"/projects/{project}/tenders", headers=bearer(tenant, "viewer"))
    ).json()
    assert [(t["id"], t["bidder_count"], t["item_count"]) for t in listing] == [(tid, 1, 4)]
    actions = await rows(
        owner_engine,
        "select action from audit_events where tenant_id = :t and action like 'tender.%' "
        "order by action",
        t=tenant,
    )
    assert {a.action for a in actions} == {
        "tender.created",
        "tender.updated",
        "tender.document_attached",
        "tender.boq_imported",
        "tender.bidder_added",
        "tender.bidder_updated",
        "tender.bid_imported",
    }


async def test_boq_cannot_be_replaced_once_bids_exist(
    client: httpx.AsyncClient, tender_tenants: list[uuid.UUID]
) -> None:
    tenant = tender_tenants[0]
    tid = await new_tender(client, tenant)
    first = await client.post(
        f"/tenders/{tid}/boq", files=upload(arabic_boq()), headers=bearer(tenant, CM)
    )
    assert first.status_code == 200
    # no bids yet: the BOQ can be replaced
    second = await client.post(
        f"/tenders/{tid}/boq", files=upload(arabic_boq()), headers=bearer(tenant, CM)
    )
    assert second.status_code == 200
    bidder = await client.post(
        f"/tenders/{tid}/bidders", json={"name": "Bidder A"}, headers=bearer(tenant, CM)
    )
    bid = await client.post(
        f"/bidders/{bidder.json()['id']}/bid", files=upload(bid_file()), headers=bearer(tenant, CM)
    )
    assert bid.status_code == 200, bid.text

    replaced = await client.post(
        f"/tenders/{tid}/boq", files=upload(arabic_boq()), headers=bearer(tenant, CM)
    )

    assert replaced.status_code == 409
    assert replaced.json()["code"] == "bids_exist"
    boq = (await client.get(f"/tenders/{tid}/boq", headers=bearer(tenant, CM))).json()
    assert len(boq) == 4


async def test_bid_before_boq_and_unreadable_files_are_refused(
    client: httpx.AsyncClient, tender_tenants: list[uuid.UUID]
) -> None:
    tenant = tender_tenants[0]
    tid = await new_tender(client, tenant)
    bidder = await client.post(
        f"/tenders/{tid}/bidders", json={"name": "Bidder A"}, headers=bearer(tenant, CM)
    )

    early = await client.post(
        f"/bidders/{bidder.json()['id']}/bid", files=upload(bid_file()), headers=bearer(tenant, CM)
    )
    assert (early.status_code, early.json()["code"]) == (409, "no_boq")
    pdf = await client.post(
        f"/tenders/{tid}/boq", files=upload(b"%PDF-1.7", "boq.pdf"), headers=bearer(tenant, CM)
    )
    assert (pdf.status_code, pdf.json()["code"]) == (415, "wrong_file_type")


async def test_viewer_cannot_import(
    client: httpx.AsyncClient, tender_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = tender_tenants[0]
    tid = await new_tender(client, tenant)
    viewer = bearer(tenant, "viewer", sub="v1")

    for call in (
        client.post(f"/tenders/{tid}/boq", files=upload(arabic_boq()), headers=viewer),
        client.post(f"/projects/{uuid.uuid4()}/tenders", json={"title": "X"}, headers=viewer),
        client.patch(f"/tenders/{tid}", json={"title": "X"}, headers=viewer),
        client.post(f"/tenders/{tid}/bidders", json={"name": "X"}, headers=viewer),
        client.post(f"/bidders/{uuid.uuid4()}/bid", files=upload(bid_file()), headers=viewer),
        client.post(
            f"/tenders/{tid}/boq",
            files=upload(arabic_boq()),
            headers=bearer(tenant, "project_user"),
        ),
    ):
        refused = await call
        assert refused.status_code == 403, refused.text
        assert refused.json()["code"] == "forbidden"

    assert await rows(owner_engine, "select 1 from boq_items where tenant_id = :t", t=tenant) == []
    read = await client.get(f"/tenders/{tid}", headers=viewer)
    assert read.status_code == 200
    admin = await client.post(
        f"/tenders/{tid}/boq", files=upload(arabic_boq()), headers=bearer(tenant, "admin")
    )
    assert admin.status_code == 200


async def test_other_tenant_sees_no_tender(
    client: httpx.AsyncClient, tender_tenants: list[uuid.UUID]
) -> None:
    mine, other = tender_tenants
    tid = await new_tender(client, mine)

    assert (await client.get(f"/tenders/{tid}", headers=bearer(other, CM))).status_code == 404
    boq = await client.post(
        f"/tenders/{tid}/boq", files=upload(arabic_boq()), headers=bearer(other, CM)
    )
    assert boq.status_code == 404


# --- the module licence ---------------------------------------------------------------------


@pytest_asyncio.fixture
async def licensed_tenants(
    lic_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> AsyncIterator[list[uuid.UUID]]:
    yield lic_tenants
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("delete from projects where tenant_id = any(:ids)"), {"ids": lic_tenants}
        )


def _effective_routes(routes: list[Any]) -> list[Any]:
    """Every route with its effective dependencies; FastAPI keeps included routers lazy."""
    found: list[Any] = []
    for route in routes:
        if hasattr(route, "effective_candidates"):
            found.extend(_effective_routes(route.effective_candidates()))
        elif getattr(route, "dependant", None) is not None:
            found.append(route)
    return found


def _guard_scopes(route: Any) -> list[str]:
    def walk(dependant: Any) -> list[str]:
        scope = getattr(dependant.call, "module_guard_scope", None)
        own = [scope] if scope is not None else []
        return own + [s for d in dependant.dependencies for s in walk(d)]

    return walk(route.dependant)


@pytest.mark.real_licence
async def test_routes_need_the_tender_module(
    client: httpx.AsyncClient, licensed_tenants: list[uuid.UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(state, "now", lambda: datetime(2027, 3, 4, 9, tzinfo=UTC))
    one_year = {"starts_on": "2027-01-01", "ends_on": "2027-12-31"}
    pmo_only, tenders_only = licensed_tenants
    await accept(pmo_only, modules=["pmo"], **one_year)
    await accept(tenders_only, modules=["tender_analysis"], **one_year)
    blocked = await seed_project(pmo_only)
    open_project = await seed_project(tenders_only)

    for call in (
        client.get(f"/projects/{blocked}/tenders", headers=bearer(pmo_only, "viewer")),
        client.get(f"/tenders/{uuid.uuid4()}", headers=bearer(pmo_only, "viewer")),
        client.get(f"/tenders/{uuid.uuid4()}/boq", headers=bearer(pmo_only, "viewer")),
        client.get(f"/tenders/{uuid.uuid4()}/match-proposals", headers=bearer(pmo_only, "viewer")),
        client.post(
            f"/projects/{blocked}/tenders", json={"title": "X"}, headers=bearer(pmo_only, "admin")
        ),
        # the upload routes refuse before the body is read, with the same answer
        client.post(
            f"/tenders/{uuid.uuid4()}/boq",
            files=upload(arabic_boq()),
            headers=bearer(pmo_only, "admin"),
        ),
        client.post(
            f"/bidders/{uuid.uuid4()}/bid",
            files=upload(bid_file()),
            headers=bearer(pmo_only, "admin"),
        ),
        client.post(
            f"/bidders/{uuid.uuid4()}/bid-pdf",
            files={"file": ("bid.pdf", b"%PDF-1.4", "application/pdf")},
            headers=bearer(pmo_only, "admin"),
        ),
        client.get(f"/extraction-drafts/{uuid.uuid4()}", headers=bearer(pmo_only, "viewer")),
    ):
        denied = await call
        assert denied.status_code == 403, denied.text
        assert denied.json()["code"] == "module_not_licensed"

    allowed = await client.get(
        f"/projects/{open_project}/tenders", headers=bearer(tenders_only, "viewer")
    )
    assert (allowed.status_code, allowed.json()) == (200, [])

    # every tender route carries exactly one guard, for this module
    tender_routes = [
        r
        for r in _effective_routes(create_app().routes)
        if r.path.startswith(
            (
                "/tenders",
                "/bidders",
                "/bids",
                "/findings",
                "/plugs",
                "/envelope-files",
                "/extraction-drafts",
                "/agent",
            )
        )
        or r.path.endswith("/tenders")
    ]
    assert (
        len(tender_routes) == 52
    )  # + the agent (conversations, messages, events, actions, review)
    for route in tender_routes:
        assert _guard_scopes(route) == ["tender_analysis"], route.path
