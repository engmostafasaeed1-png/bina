"""The rate library: market uploads and search, history on award, deleting, the benchmark
lookup and accepting or dismissing match proposals."""

import uuid
from datetime import date, datetime
from decimal import Decimal as D
from zoneinfo import ZoneInfo

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import tenant_session
from app.tenders.library import add_history, benchmark_for
from app.tenders.models import BoqItem, RateLibraryItem, Tender, TenderMatchProposal
from tests.documents.conftest import oidc_patched, store, tenants
from tests.tenders.fixtures import workbook
from tests.tenders.test_api import CM, bearer, client, new_tender, rows, seed_project, upload
from tests.tenders.test_levelling_api import seed

__all__ = ["client", "oidc_patched", "store", "tenants"]

pytestmark = pytest.mark.usefixtures("oidc_patched")


def riyadh_today() -> date:
    # A tenant with no settings row is in Asia/Riyadh.
    return datetime.now(ZoneInfo("Asia/Riyadh")).date()


async def test_market_upload_and_search(
    client: httpx.AsyncClient, tender_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant, other = tender_tenants
    cm, viewer = bearer(tenant, CM), bearer(tenant, "viewer", sub="v1")
    arabic = workbook(
        [
            ("قائمة أسعار السوق",),
            ("رمز", "الوصف", "الوحدة", "السعر", "العملة", "التاريخ", "المنطقة"),
            ("C-01", "خرسانة مسلحة للأساسات", "م3", 480, "sar", "2026-10-01", "الرياض"),
            ("C-02", "حديد التسليح", "طن", "3,150", None, None, None),
            ("C-03", "بند بلا سعر", "م2", None, "SAR", "2026-10-01", None),
            ("C-04", "بند بعملة غير صحيحة", "م2", 12, "riyals", "2026-10-01", None),
            ("C-05", "بند بتاريخ غير صحيح", "م2", 12, "SAR", "next week", None),
            ("C-06", "بند بسعر سالب", "م2", -5, "SAR", "2026-10-01", None),
        ]
    )
    refused = await client.post(
        "/rate-library/upload", files=upload(arabic, "m.xlsx"), headers=viewer
    )
    assert refused.status_code == 403

    uploaded = await client.post(
        "/rate-library/upload", files=upload(arabic, "Market Q4.xlsx"), headers=cm
    )
    assert uploaded.status_code == 200, uploaded.text
    result = uploaded.json()
    assert result["imported"] == 2
    assert result["skipped"] == 4
    assert result["header_row"] == 2
    assert result["warnings"] == [
        {"code": "rate_not_number", "row": 5, "text": "Row 5: the rate is not a number."},
        {
            "code": "currency_not_code",
            "row": 6,
            "text": "Row 6: the currency is not a three-letter code.",
        },
        {"code": "date_unreadable", "row": 7, "text": "Row 7: the date can't be read."},
        {"code": "rate_negative", "row": 8, "text": "Row 8: the rate is negative."},
    ]

    csv = (
        b"code,description,unit,rate,currency,as_of,region\n"
        b"E-1,Excavation in any material,m3,35.5,USD,2026-09-15,Jeddah\n"
    )
    english = await client.post(
        "/rate-library/upload",
        files={"file": ("market.csv", csv, "text/csv")},
        headers=cm,
    )
    assert english.status_code == 200, english.text
    assert english.json()["imported"] == 1

    no_rate = await client.post(
        "/rate-library/upload",
        files={"file": ("x.csv", b"code,description\nA,B\n", "text/csv")},
        headers=cm,
    )
    assert no_rate.status_code == 422
    assert no_rate.json()["code"] == "library_no_rate"
    wrong = await client.post(
        "/rate-library/upload",
        files={"file": ("x.pdf", b"%PDF-1.7 hello", "application/pdf")},
        headers=cm,
    )
    assert (wrong.status_code, wrong.json()["code"]) == (415, "library_wrong_file_type")

    listed = (await client.get("/rate-library", headers=viewer)).json()
    assert [i["code"] for i in listed] == ["C-02", "C-01", "E-1"]  # newest as_of first
    rebar = listed[0]
    assert rebar["rate"] == "3150.0000"
    assert (rebar["currency"], rebar["as_of"]) == ("SAR", riyadh_today().isoformat())
    assert (rebar["source"], rebar["source_ref"]) == ("market", "Market Q4.xlsx")
    concrete = listed[1]
    assert (concrete["unit"], concrete["currency"], concrete["region"]) == ("م3", "SAR", "الرياض")
    assert listed[2]["currency"] == "USD"

    found = (await client.get("/rate-library", params={"q": "excavation"}, headers=viewer)).json()
    assert [i["code"] for i in found] == ["E-1"]
    by_code = (await client.get("/rate-library", params={"q": "c-01"}, headers=viewer)).json()
    assert [i["code"] for i in by_code] == ["C-01"]
    history = (await client.get("/rate-library", params={"source": "history"}, headers=cm)).json()
    assert history == []
    bad = await client.get("/rate-library", params={"source": "rumour"}, headers=cm)
    assert bad.status_code == 422

    assert (await client.get("/rate-library", headers=bearer(other, CM))).json() == []
    events = await rows(
        owner_engine,
        "select action from audit_events where tenant_id = :t and action like 'rate_library.%'",
        t=tenant,
    )
    assert [e.action for e in events] == ["rate_library.uploaded"] * 2


async def test_award_adds_history_once(
    client: httpx.AsyncClient, tender_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = tender_tenants[0]
    cm, viewer = bearer(tenant, CM), bearer(tenant, "viewer", sub="v1")
    tid = await new_tender(client, tenant)
    ids = await seed(tenant, tid)
    winner = str(ids["bidder B"])  # B left 2.1 unpriced

    no_bidder = await client.patch(f"/tenders/{tid}", json={"status": "awarded"}, headers=cm)
    assert no_bidder.status_code == 422
    bidder_alone = await client.patch(
        f"/tenders/{tid}", json={"awarded_bidder_id": winner}, headers=cm
    )
    assert bidder_alone.status_code == 422
    stranger = await client.patch(
        f"/tenders/{tid}",
        json={"status": "awarded", "awarded_bidder_id": str(uuid.uuid4())},
        headers=cm,
    )
    assert stranger.status_code == 404
    late = await client.post(f"/tenders/{tid}/bidders", json={"name": "D"}, headers=cm)
    no_bid = await client.patch(
        f"/tenders/{tid}",
        json={"status": "awarded", "awarded_bidder_id": late.json()["id"]},
        headers=cm,
    )
    assert (no_bid.status_code, no_bid.json()["code"]) == (409, "no_bid")
    award = {"status": "awarded", "awarded_bidder_id": winner}
    assert (await client.patch(f"/tenders/{tid}", json=award, headers=viewer)).status_code == 403

    awarded = await client.patch(f"/tenders/{tid}", json=award, headers=cm)
    assert awarded.status_code == 200, awarded.text
    assert (awarded.json()["status"], awarded.json()["awarded_bidder_id"]) == ("awarded", winner)

    sql = (
        "select code, description, unit, rate, currency, source, source_ref, as_of"
        " from rate_library_items where tenant_id = :t order by code"
    )
    history = [r for r in await rows(owner_engine, sql, t=tenant) if r.source == "history"]
    assert [(r.code, r.description, r.unit, r.rate) for r in history] == [
        ("1.1", "Item 1.1", "m3", D(100)),
        ("1.2", "Item 1.2", "m3", D(50)),
    ]
    assert {(r.currency, r.source_ref, r.as_of) for r in history} == {
        ("SAR", "Main works · Tower", riyadh_today())
    }

    again = await client.patch(f"/tenders/{tid}", json=award, headers=cm)
    assert again.status_code == 200, again.text
    after = [r for r in await rows(owner_engine, sql, t=tenant) if r.source == "history"]
    assert len(after) == 2

    other_winner = {"status": "awarded", "awarded_bidder_id": str(ids["bidder A"])}
    changed = await client.patch(f"/tenders/{tid}", json=other_winner, headers=cm)
    assert (changed.status_code, changed.json()["code"]) == (409, "already_awarded")
    for status in ("draft", "issued", "evaluating"):
        back = await client.patch(f"/tenders/{tid}", json={"status": status}, headers=cm)
        assert (back.status_code, back.json()["code"]) == (409, "award_final")
    cancelled = await client.patch(f"/tenders/{tid}", json={"status": "cancelled"}, headers=cm)
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    reopened = await client.patch(f"/tenders/{tid}", json={"status": "draft"}, headers=cm)
    assert reopened.status_code == 409
    re_award = await client.patch(f"/tenders/{tid}", json=award, headers=cm)
    assert re_award.status_code == 409
    final = [r for r in await rows(owner_engine, sql, t=tenant) if r.source == "history"]
    assert len(final) == 2

    events = await rows(
        owner_engine,
        "select action from audit_events where tenant_id = :t and action = 'tender.awarded'",
        t=tenant,
    )
    assert len(events) == 1

    # A tender cancelled before any award can't be awarded.
    dropped = await new_tender(client, tenant)
    dropped_ids = await seed(tenant, dropped)
    await client.patch(f"/tenders/{dropped}", json={"status": "cancelled"}, headers=cm)
    late_award = {"status": "awarded", "awarded_bidder_id": str(dropped_ids["bidder A"])}
    refused = await client.patch(f"/tenders/{dropped}", json=late_award, headers=cm)
    assert (refused.status_code, refused.json()["code"]) == (409, "tender_cancelled")


async def test_benchmark_prefers_confirmed_then_code_then_description(
    client: httpx.AsyncClient, tender_tenants: list[uuid.UUID]
) -> None:
    tenant = tender_tenants[0]
    cm, viewer = bearer(tenant, CM), bearer(tenant, "viewer", sub="v1")
    tid = uuid.UUID(await new_tender(client, tenant))

    def entry(rate: int, source: str, as_of: date, **kw: str) -> RateLibraryItem:
        return RateLibraryItem(
            id=uuid.uuid4(),
            tenant_id=tenant,
            rate=D(rate),
            source=source,
            as_of=as_of,
            description=kw.pop("description", "other"),
            **kw,
        )

    by_code = entry(10, "market", date(2026, 1, 1), code="A1")
    by_description = entry(
        20, "history", date(2026, 6, 1), description="EXCAVATION, in any material", unit="M3"
    )
    plaster = entry(25, "market", date(2026, 3, 1), description="Plaster work", unit="m2")
    plaster_history = entry(26, "history", date(2026, 3, 1), description="plaster  work", unit="m2")
    proposed = entry(30, "market", date(2020, 1, 1), description="Bulk excavation")
    estimate = entry(5, "ai_estimate", date(2026, 11, 1), code="B9", description="Plaster work")
    library = [by_code, by_description, plaster, plaster_history, proposed, estimate]
    excavation = BoqItem(
        id=uuid.uuid4(),
        tenant_id=tenant,
        tender_id=tid,
        seq=1,
        ref="A1",
        description="Excavation in any material",
        unit="m3",
        quantity=D(1),
    )
    plastering = BoqItem(
        id=uuid.uuid4(),
        tenant_id=tenant,
        tender_id=tid,
        seq=2,
        ref="B9",
        description="Plaster work",
        unit="m2",
        quantity=D(1),
    )
    unmatched = BoqItem(
        id=uuid.uuid4(),
        tenant_id=tenant,
        tender_id=tid,
        seq=3,
        ref=None,
        description="Excavation in any material",
        unit="m2",
        quantity=D(1),
    )
    async with tenant_session(tenant) as session:
        session.add_all(library)
        await session.flush()
        session.add_all([excavation, plastering, unmatched])
        await session.flush()
        accept_me = TenderMatchProposal(
            id=uuid.uuid4(),
            tenant_id=tenant,
            tender_id=tid,
            boq_item_id=excavation.id,
            library_item_id=proposed.id,
            confidence="medium",
        )
        dismiss_me = TenderMatchProposal(
            id=uuid.uuid4(),
            tenant_id=tenant,
            tender_id=tid,
            boq_item_id=plastering.id,
            library_item_id=plaster.id,
            confidence="low",
        )
        # Accepted before; accepting another proposal for the item dismisses it.
        earlier = TenderMatchProposal(
            id=uuid.uuid4(),
            tenant_id=tenant,
            tender_id=tid,
            boq_item_id=excavation.id,
            library_item_id=by_description.id,
            confidence="high",
            status="accepted",
            decided_by="someone",
        )
        session.add_all([accept_me, dismiss_me, earlier])

    async def benchmarks() -> dict[uuid.UUID, D | None]:
        async with tenant_session(tenant) as session:
            items = list(
                (
                    await session.execute(
                        select(BoqItem).where(BoqItem.tender_id == tid).order_by(BoqItem.seq)
                    )
                ).scalars()
            )
            found = await benchmark_for(session, items)
            return {k: None if v is None else v.rate for k, v in found.items()}

    # The code match beats a newer description match; the AI estimate's code (B9) is ignored,
    # so 2.1 falls to its normalised description, where history beats market on the same date.
    # The third item's description matches, but its unit does not.
    assert await benchmarks() == {
        excavation.id: D(10),
        plastering.id: D(26),
        unmatched.id: None,
    }

    url = f"/match-proposals/{accept_me.id}"
    assert (await client.post(f"{url}/accept", headers=viewer)).status_code == 403
    accepted = await client.post(f"{url}/accept", headers=cm)
    assert accepted.status_code == 200, accepted.text
    body = accepted.json()
    assert (body["status"], body["decided_by"]) == ("accepted", "user-1")
    assert body["decided_at"] is not None
    # The confirmed item beats the code match, though older.
    assert (await benchmarks())[excavation.id] == D(30)
    async with tenant_session(tenant) as session:
        replaced = await session.get(TenderMatchProposal, earlier.id)
        assert replaced is not None
        assert (replaced.status, replaced.decided_by) == ("dismissed", "user-1")
        assert replaced.decided_at is not None

    dismissed = await client.post(f"/match-proposals/{dismiss_me.id}/dismiss", headers=cm)
    assert dismissed.status_code == 200, dismissed.text
    assert dismissed.json()["status"] == "dismissed"
    assert (await benchmarks())[plastering.id] == D(26)

    # Dismissing the accepted proposal removes the confirmed link again.
    undone = await client.post(f"{url}/dismiss", headers=cm)
    assert undone.json()["status"] == "dismissed"
    assert (await benchmarks())[excavation.id] == D(10)

    missing = await client.post(f"/match-proposals/{uuid.uuid4()}/accept", headers=cm)
    assert missing.status_code == 404
    other = bearer(tender_tenants[1], CM)
    assert (await client.post(f"{url}/accept", headers=other)).status_code == 404


async def test_history_items_cannot_be_deleted(
    client: httpx.AsyncClient, tender_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = tender_tenants[0]
    cm, viewer = bearer(tenant, CM), bearer(tenant, "viewer", sub="v1")
    tid = uuid.UUID(await new_tender(client, tenant))
    made: dict[str, uuid.UUID] = {}
    async with tenant_session(tenant) as session:
        for source in ("history", "market", "ai_estimate"):
            item = RateLibraryItem(
                id=uuid.uuid4(), tenant_id=tenant, description=source, rate=D(1), source=source
            )
            session.add(item)
            made[source] = item.id
        await session.flush()
        linked = BoqItem(
            id=uuid.uuid4(),
            tenant_id=tenant,
            tender_id=tid,
            seq=1,
            description="Linked",
            library_item_id=made["market"],
        )
        session.add(linked)
        await session.flush()
        session.add(
            TenderMatchProposal(
                tenant_id=tenant,
                tender_id=tid,
                boq_item_id=linked.id,
                library_item_id=made["market"],
                confidence="high",
                status="accepted",
            )
        )

    kept = await client.delete(f"/rate-library/{made['history']}", headers=cm)
    assert (kept.status_code, kept.json()["code"]) == (409, "history_kept")
    assert (
        await client.delete(f"/rate-library/{made['market']}", headers=viewer)
    ).status_code == 403
    for source in ("market", "ai_estimate"):
        gone = await client.delete(f"/rate-library/{made[source]}", headers=cm)
        assert gone.status_code == 204, gone.text
    again = await client.delete(f"/rate-library/{made['market']}", headers=cm)
    assert again.status_code == 404

    left = await rows(
        owner_engine, "select source from rate_library_items where tenant_id = :t", t=tenant
    )
    assert [r.source for r in left] == ["history"]
    link = await rows(
        owner_engine, "select library_item_id from boq_items where id = :i", i=linked.id
    )
    assert link[0].library_item_id is None
    proposals = await rows(
        owner_engine, "select id from tender_match_proposals where tenant_id = :t", t=tenant
    )
    assert proposals == []
    other = bearer(tender_tenants[1], CM)
    assert (
        await client.delete(f"/rate-library/{made['history']}", headers=other)
    ).status_code == 404


async def test_same_titled_tenders_awarded_the_same_day_keep_their_history(
    client: httpx.AsyncClient, tender_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = tender_tenants[0]
    cm = bearer(tenant, CM)
    project = await seed_project(tenant)
    tenders: list[str] = []
    for _ in range(2):
        created = await client.post(
            f"/projects/{project}/tenders", json={"title": "Main works"}, headers=cm
        )
        assert created.status_code == 201, created.text
        tid = created.json()["id"]
        ids = await seed(tenant, tid)
        award = {"status": "awarded", "awarded_bidder_id": str(ids["bidder B"])}
        awarded = await client.patch(f"/tenders/{tid}", json=award, headers=cm)
        assert awarded.status_code == 200, awarded.text
        tenders.append(tid)

    history = await rows(
        owner_engine,
        "select tender_id, boq_item_id, code, source_ref, as_of from rate_library_items"
        " where tenant_id = :t and source = 'history' order by code",
        t=tenant,
    )
    # Same title, project and day: each tender keeps its two priced items.
    assert len(history) == 4
    assert {str(r.tender_id) for r in history} == set(tenders)
    assert len({r.boq_item_id for r in history}) == 4
    assert {(r.source_ref, r.as_of) for r in history} == {("Main works · Tower", riyadh_today())}


async def test_add_history_twice_adds_nothing(
    client: httpx.AsyncClient, tender_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = tender_tenants[0]
    tid = await new_tender(client, tenant)
    ids = await seed(tenant, tid)
    async with tenant_session(tenant) as session:
        tender = await session.get(Tender, uuid.UUID(tid))
        assert tender is not None
        first = await add_history(
            session, tender, ids["A"], project_name="Tower", as_of=date(2026, 11, 1)
        )
        # Even on another day, an awarded item gets one history entry.
        second = await add_history(
            session, tender, ids["A"], project_name="Tower", as_of=date(2026, 11, 2)
        )
    assert (first, second) == (3, 0)
    history = await rows(
        owner_engine,
        "select boq_item_id from rate_library_items where tenant_id = :t and source = 'history'",
        t=tenant,
    )
    assert {r.boq_item_id for r in history} == {ids["1.1"], ids["1.2"], ids["2.1"]}


async def test_list_match_proposals_with_item_and_library_entry(
    client: httpx.AsyncClient, tender_tenants: list[uuid.UUID]
) -> None:
    tenant, other_tenant = tender_tenants
    viewer = bearer(tenant, "viewer", sub="v1")
    tid = uuid.UUID(await new_tender(client, tenant))
    estimate = RateLibraryItem(
        id=uuid.uuid4(),
        tenant_id=tenant,
        code="X-9",
        description="Excavation in rock",
        unit="m3",
        rate=D("42.5"),
        source="ai_estimate",
        source_ref="AI estimate · Bidder A",
        as_of=date(2026, 11, 1),
    )
    market = RateLibraryItem(
        id=uuid.uuid4(),
        tenant_id=tenant,
        code="P-1",
        description="Plaster work",
        unit="m2",
        rate=D(25),
        source="market",
        source_ref="Market Q4.xlsx",
        as_of=date(2026, 10, 1),
    )
    first = BoqItem(
        id=uuid.uuid4(),
        tenant_id=tenant,
        tender_id=tid,
        seq=1,
        ref="1.1",
        description="Excavation",
        unit="m3",
        quantity=D(10),
    )
    second = BoqItem(
        id=uuid.uuid4(),
        tenant_id=tenant,
        tender_id=tid,
        seq=2,
        ref="2.1",
        description="Plastering",
        unit="m2",
        quantity=D(5),
    )
    async with tenant_session(tenant) as session:
        session.add_all([estimate, market])
        await session.flush()
        session.add_all([first, second])
        await session.flush()
        proposed = TenderMatchProposal(
            id=uuid.uuid4(),
            tenant_id=tenant,
            tender_id=tid,
            boq_item_id=second.id,
            library_item_id=market.id,
            confidence="medium",
        )
        also_proposed = TenderMatchProposal(
            id=uuid.uuid4(),
            tenant_id=tenant,
            tender_id=tid,
            boq_item_id=first.id,
            library_item_id=estimate.id,
            confidence="low",
        )
        dismissed = TenderMatchProposal(
            id=uuid.uuid4(),
            tenant_id=tenant,
            tender_id=tid,
            boq_item_id=first.id,
            library_item_id=market.id,
            confidence="high",
            status="dismissed",
            decided_by="someone",
            decided_at=datetime(2026, 11, 20, tzinfo=ZoneInfo("UTC")),
        )
        session.add_all([proposed, also_proposed, dismissed])

    url = f"/tenders/{tid}/match-proposals"
    everything = await client.get(url, headers=viewer)
    assert everything.status_code == 200, everything.text
    listed = everything.json()
    # In BOQ order; every status without the filter.
    assert [p["boq_item"]["seq"] for p in listed] == [1, 1, 2]
    assert {p["status"] for p in listed} == {"proposed", "dismissed"}

    only = (await client.get(url, params={"status": "proposed"}, headers=viewer)).json()
    assert [p["id"] for p in only] == [str(also_proposed.id), str(proposed.id)]
    head = only[0]
    assert (head["confidence"], head["status"]) == ("low", "proposed")
    assert (head["decided_by"], head["decided_at"]) == (None, None)
    assert head["boq_item"] == {
        "id": str(first.id),
        "seq": 1,
        "ref": "1.1",
        "description": "Excavation",
        "unit": "m3",
    }
    assert head["library_item"] == {
        "id": str(estimate.id),
        "code": "X-9",
        "description": "Excavation in rock",
        "unit": "m3",
        "rate": "42.5000",
        "currency": "SAR",
        "source": "ai_estimate",
        "source_ref": "AI estimate · Bidder A",
        "as_of": "2026-11-01",
    }
    gone = (await client.get(url, params={"status": "dismissed"}, headers=viewer)).json()
    assert [(p["id"], p["decided_by"]) for p in gone] == [(str(dismissed.id), "someone")]
    assert (await client.get(url, params={"status": "maybe"}, headers=viewer)).status_code == 422

    other = bearer(other_tenant, CM)
    assert (await client.get(url, headers=other)).status_code == 404
    missing = await client.get(f"/tenders/{uuid.uuid4()}/match-proposals", headers=viewer)
    assert missing.status_code == 404
