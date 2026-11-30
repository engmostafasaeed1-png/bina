"""Levelling and findings API: running the rules, the levelling table, deciding findings."""

import uuid
from datetime import date
from decimal import Decimal as D

import httpx
import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import tenant_session
from app.tenders.library import benchmark_for
from app.tenders.models import Bid, Bidder, BidRate, BoqItem, RateLibraryItem
from tests.documents.conftest import oidc_patched, store, tenants
from tests.tenders.test_api import CM, bearer, client, new_tender, rows

__all__ = ["client", "oidc_patched", "store", "tenants"]

pytestmark = pytest.mark.usefixtures("oidc_patched")


async def seed(tenant: uuid.UUID, tender_id: str) -> dict[str, uuid.UUID]:
    """Three items in two sections; bidders A, B, C with bids.

    - item 1.1 (qty 10): A 100, B 100, C 200 (C is 100% above the median);
    - item 1.2 (qty 2): A 50 written as 150 (arithmetic), B 50, C 50;
    - item 2.1 (qty 4): A 30, B unpriced (missing rate), C 30.

    The library has an AI estimate for 1.1 (10, never a benchmark) and a market rate for 1.2
    (50, matching every bid).
    """
    tid = uuid.UUID(tender_id)
    ids: dict[str, uuid.UUID] = {}
    async with tenant_session(tenant) as session:
        for seq, ref, section, quantity in (
            (1, "1.1", "Concrete", "10"),
            (2, "1.2", "Concrete", "2"),
            (3, "2.1", "Masonry", "4"),
        ):
            row = BoqItem(
                id=uuid.uuid4(),
                tenant_id=tenant,
                tender_id=tid,
                seq=seq,
                ref=ref,
                section=section,
                description=f"Item {ref}",
                unit="m3",
                quantity=D(quantity),
            )
            session.add(row)
            ids[ref] = row.id
        session.add_all(
            [
                RateLibraryItem(
                    tenant_id=tenant,
                    code="1.1",
                    description="Item 1.1",
                    unit="m3",
                    rate=D(10),
                    source="ai_estimate",
                    as_of=date(2026, 11, 1),
                ),
                RateLibraryItem(
                    tenant_id=tenant,
                    code="1.2",
                    description="Item 1.2",
                    unit="m3",
                    rate=D(50),
                    source="market",
                    as_of=date(2026, 9, 1),
                ),
            ]
        )
        await session.flush()
        prices: dict[str, dict[str, tuple[str | None, str | None]]] = {
            "A": {"1.1": ("100", "1000"), "1.2": ("50", "150"), "2.1": ("30", "120")},
            "B": {"1.1": ("100", "1000"), "1.2": ("50", "100"), "2.1": (None, None)},
            "C": {"1.1": ("200", "2000"), "1.2": ("50", "100"), "2.1": ("30", "120")},
        }
        for name, priced in prices.items():
            bidder = Bidder(id=uuid.uuid4(), tenant_id=tenant, tender_id=tid, name=name)
            session.add(bidder)
            await session.flush()
            bid = Bid(id=uuid.uuid4(), tenant_id=tenant, tender_id=tid, bidder_id=bidder.id)
            session.add(bid)
            await session.flush()
            ids[name] = bid.id
            ids[f"bidder {name}"] = bidder.id
            for ref, (rate, amount) in priced.items():
                session.add(
                    BidRate(
                        tenant_id=tenant,
                        tender_id=tid,
                        bid_id=bid.id,
                        boq_item_id=ids[ref],
                        rate=None if rate is None else D(rate),
                        amount=None if amount is None else D(amount),
                    )
                )
    return ids


def keys(findings: list[dict[str, object]], ids: dict[str, uuid.UUID]) -> set[tuple[object, ...]]:
    names = {str(v): k for k, v in ids.items()}
    return {
        (f["kind"], names.get(str(f["bid_id"])), names.get(str(f["boq_item_id"])), f["status"])
        for f in findings
    }


async def test_rerun_keeps_dismissed_status(
    client: httpx.AsyncClient, tender_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = tender_tenants[0]
    tid = await new_tender(client, tenant)
    ids = await seed(tenant, tid)
    cm, viewer = bearer(tenant, CM), bearer(tenant, "viewer", sub="v1")

    assert (await client.post(f"/tenders/{tid}/levelling/run", headers=viewer)).status_code == 403
    run = await client.post(f"/tenders/{tid}/levelling/run", headers=cm)
    assert run.status_code == 200, run.text
    findings = (await client.get(f"/tenders/{tid}/findings", headers=viewer)).json()
    # No outlier_benchmark: the AI estimate for 1.1 is ignored, and 1.2 matches its market rate.
    assert keys(findings, ids) == {
        ("outlier_bidders", "C", "1.1", "open"),
        ("arithmetic", "A", "1.2", "open"),
        ("missing_rate", "B", "2.1", "open"),
    }
    [outlier] = [f for f in findings if f["kind"] == "outlier_bidders"]
    assert outlier["severity"] == "high"
    assert outlier["source"] == "rule"
    assert outlier["figures"] == {
        "rate": "200.0000",
        "median": "100.0000",
        "deviation_pct": "100.00",
        "n_rates": 3,
    }
    assert findings[0]["severity"] == "high"  # most severe first

    refused = await client.patch(
        f"/findings/{outlier['id']}", json={"status": "dismissed"}, headers=viewer
    )
    assert refused.status_code == 403
    bad = await client.patch(f"/findings/{outlier['id']}", json={"status": "gone"}, headers=cm)
    assert bad.status_code == 422
    dismissed = await client.patch(
        f"/findings/{outlier['id']}", json={"status": "dismissed"}, headers=cm
    )
    assert dismissed.status_code == 200, dismissed.text
    assert (dismissed.json()["status"], dismissed.json()["decided_by"]) == ("dismissed", "user-1")
    decided_at = dismissed.json()["decided_at"]
    assert decided_at is not None

    # Run again: the same finding, still dismissed, nothing duplicated.
    assert (await client.post(f"/tenders/{tid}/levelling/run", headers=cm)).status_code == 200
    again = (await client.get(f"/tenders/{tid}/findings", headers=cm)).json()
    assert len(again) == 3
    [kept] = [f for f in again if f["kind"] == "outlier_bidders"]
    assert (kept["id"], kept["status"], kept["decided_by"], kept["decided_at"]) == (
        outlier["id"],
        "dismissed",
        "user-1",
        decided_at,
    )

    # A's arithmetic is fixed and C reprices 1.1: the open arithmetic finding goes, the
    # dismissed outlier stays as it was decided.
    async with tenant_session(tenant) as session:
        await session.execute(
            update(BidRate)
            .where(BidRate.bid_id == ids["A"], BidRate.boq_item_id == ids["1.2"])
            .values(amount=D(100))
        )
        await session.execute(
            update(BidRate)
            .where(BidRate.bid_id == ids["C"], BidRate.boq_item_id == ids["1.1"])
            .values(rate=D(100), amount=D(1000))
        )
    assert (await client.post(f"/tenders/{tid}/levelling/run", headers=cm)).status_code == 200
    after = (await client.get(f"/tenders/{tid}/findings", headers=cm)).json()
    assert keys(after, ids) == {
        ("outlier_bidders", "C", "1.1", "dismissed"),
        ("missing_rate", "B", "2.1", "open"),
    }
    only_open = await client.get(f"/tenders/{tid}/findings", params={"status": "open"}, headers=cm)
    assert keys(only_open.json(), ids) == {("missing_rate", "B", "2.1", "open")}
    by_bid = await client.get(
        f"/tenders/{tid}/findings",
        params={"bid": str(ids["C"]), "kind": "outlier_bidders"},
        headers=cm,
    )
    assert [f["id"] for f in by_bid.json()] == [outlier["id"]]
    assert (
        await client.get(f"/tenders/{tid}/findings", params={"kind": "nope"}, headers=cm)
    ).status_code == 422

    reopened = await client.patch(f"/findings/{outlier['id']}", json={"status": "open"}, headers=cm)
    assert (reopened.json()["status"], reopened.json()["decided_by"]) == ("open", None)
    actions = await rows(
        owner_engine,
        "select action from audit_events where tenant_id = :t and action in "
        "('tender.levelling_run', 'tender.finding_decided')",
        t=tenant,
    )
    assert (
        sorted(a.action for a in actions)
        == ["tender.finding_decided"] * 2 + ["tender.levelling_run"] * 3
    )


async def test_levelling_table_totals_sections_scores_and_benchmarks(
    client: httpx.AsyncClient, tender_tenants: list[uuid.UUID]
) -> None:
    tenant = tender_tenants[0]
    tid = await new_tender(client, tenant)
    ids = await seed(tenant, tid)
    cm, viewer = bearer(tenant, CM), bearer(tenant, "viewer", sub="v1")
    scored = await client.patch(
        f"/bidders/{ids['bidder A']}", json={"technical_score": 80}, headers=cm
    )
    assert scored.status_code == 200
    await client.post(f"/tenders/{tid}/levelling/run", headers=cm)

    view = (await client.get(f"/tenders/{tid}/levelling", headers=viewer)).json()

    a, b, c = (str(ids[n]) for n in "ABC")
    assert [col["name"] for col in view["bids"]] == ["A", "B", "C"]
    first, second, third = view["items"]
    assert first["median"] == "100.0000"
    assert first["benchmark"] is None  # the AI estimate is not a benchmark
    assert second["benchmark"]["source"] == "market"
    assert second["benchmark"]["rate"] == "50.0000"
    assert second["benchmark"]["as_of"] == "2026-09-01"
    assert second["rates"][a] == {
        "rate": "50.0000",
        "amount": "150.0000",
        "corrected_amount": "100.0000",
        "note": None,
    }
    assert [f["kind"] for f in second["flags"][a]] == ["arithmetic"]
    assert [f["kind"] for f in first["flags"][c]] == ["outlier_bidders"]
    assert third["rates"][b]["rate"] is None
    assert third["median"] == "30.0000"  # 2 rates: too few to flag, but the median shows
    assert view["totals"][a] == {
        "stated": None,
        "computed": "1270.0000",
        "corrected": "1220.0000",
        "normalised": "1220.0000",
    }
    assert view["totals"][b]["corrected"] == "1100.0000"
    assert view["totals"][c]["corrected"] == "2220.0000"
    assert [(s["section"], s["median"]) for s in view["sections"]] == [
        ("Concrete", "1100.0000"),
        ("Masonry", "120.0000"),
    ]
    assert view["sections"][1]["index"][b] == "0.00"
    # Commercial from the lowest corrected total (B, 1100); overall only where scored (A).
    # Only A has a technical score, so the rank is still by commercial (ruling R6).
    assert view["scores"][b] == {
        "commercial": "100.00",
        "technical": None,
        "overall": None,
        "rank": 1,
        "commercial_corrected": "100.00",
        "commercial_normalised": "100.00",
    }
    assert view["scores"][a]["commercial"] == "90.16"
    assert view["scores"][a]["overall"] == "87.11"  # 90.16 x 0.7 + 80 x 0.3
    assert view["scores"][a]["rank"] == 2
    assert view["scores"][c]["rank"] == 3
    assert view["open_findings"] == 3
    assert view["commercial_weight"] == "70.0000"

    # A confirmed library item beats the code match; the newest market or history rate wins.
    async with tenant_session(tenant) as session:
        newer = RateLibraryItem(
            tenant_id=tenant,
            code="1.2",
            description="x",
            rate=D(60),
            source="history",
            as_of=date(2026, 9, 1),
        )
        confirmed = RateLibraryItem(
            tenant_id=tenant, description="y", rate=D(70), source="market", as_of=date(2020, 1, 1)
        )
        session.add_all([newer, confirmed])
        await session.flush()
        loaded = list(
            (
                await session.execute(
                    select(BoqItem).where(BoqItem.tender_id == uuid.UUID(tid)).order_by(BoqItem.seq)
                )
            ).scalars()
        )
        found = await benchmark_for(session, loaded)
        # history beats market on the same as_of
        history = found[ids["1.2"]]
        assert history is not None and history.rate == D(60)
        assert found[ids["1.1"]] is None
        assert found[ids["2.1"]] is None
        loaded[0].library_item_id = confirmed.id
        await session.flush()
        chosen = (await benchmark_for(session, loaded))[ids["1.1"]]
        assert chosen is not None and chosen.rate == D(70)

    missing = await client.get(f"/tenders/{uuid.uuid4()}/levelling", headers=viewer)
    assert missing.status_code == 404
    other = bearer(tender_tenants[1], CM)
    assert (await client.post(f"/tenders/{tid}/levelling/run", headers=other)).status_code == 404
