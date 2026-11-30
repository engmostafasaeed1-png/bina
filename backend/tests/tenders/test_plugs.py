"""Plugging a missing rate: the plug's basis, the normalised total and its ranking, the audit.

The seed is the levelling seed (``tests.tenders.test_levelling_api.seed``): B left item 2.1
(quantity 4) unpriced; A and C priced it at 30. Corrected totals: A 1220, B 1100, C 2220.
"""

import uuid
from datetime import date
from decimal import Decimal as D

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import tenant_session
from app.tenders import rules
from app.tenders.models import RateLibraryItem
from tests.documents.conftest import oidc_patched, store, tenants
from tests.tenders.fixtures import priced_bid
from tests.tenders.test_api import CM, bearer, client, new_tender, rows, upload
from tests.tenders.test_levelling_api import seed

__all__ = ["client", "oidc_patched", "store", "tenants"]

pytestmark = pytest.mark.usefixtures("oidc_patched")


async def plug(
    client: httpx.AsyncClient,
    tid: str,
    headers: dict[str, str],
    bid: uuid.UUID,
    item: uuid.UUID,
    basis: str,
    **extra: object,
) -> httpx.Response:
    return await client.post(
        f"/tenders/{tid}/plugs",
        json={"bid_id": str(bid), "boq_item_id": str(item), "basis": basis, **extra},
        headers=headers,
    )


# --- the rules: pure ------------------------------------------------------------------------


def test_normalised_total_adds_only_plugs_on_missing_rates() -> None:
    one, two = uuid.uuid4(), uuid.uuid4()
    items = [
        rules.Item(id=one, seq=1, section=None, unit="m3", quantity=D(10)),
        rules.Item(id=two, seq=2, section=None, unit="m3", quantity=D(4)),
    ]
    bid = rules.BidData(
        id=uuid.uuid4(),
        name="B",
        prices={one: rules.Price(rate=D(100), amount=D(1000)), two: rules.Price(rate=None)},
    )
    plugs = {
        (bid.id, two): rules.Plug(rate=D("30.5"), basis="median"),
        # A plug on a priced item never counts (the bid's own rate stands).
        (bid.id, one): rules.Plug(rate=D(999), basis="manual"),
    }
    [total] = rules.totals(items, [bid], plugs).values()
    assert total.corrected == D("1000.0000")
    assert total.normalised == D("1122.0000")
    [no_plugs] = rules.totals(items, [bid]).values()
    assert no_plugs.normalised == no_plugs.corrected

    [finding] = rules.missing_rates(items, [bid], plugs)
    assert finding.figures["plugged"] == {"rate": D("30.5"), "basis": "median"}
    [bare] = rules.missing_rates(items, [bid])
    assert "plugged" not in bare.figures


# --- the API --------------------------------------------------------------------------------


async def test_plug_from_median_adds_to_normalised_total_only(
    client: httpx.AsyncClient, tender_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = tender_tenants[0]
    tid = await new_tender(client, tenant)
    ids = await seed(tenant, tid)
    cm = bearer(tenant, CM)
    a, b, c = (str(ids[n]) for n in "ABC")
    assert (await client.post(f"/tenders/{tid}/levelling/run", headers=cm)).status_code == 200

    # The server computes a median plug's rate: the client never sends it.
    sent_rate = await plug(client, tid, cm, ids["B"], ids["2.1"], "median", rate="1")
    assert sent_rate.status_code == 422
    assert sent_rate.json()["code"] == "plug_rate_not_allowed"

    plugged = await plug(client, tid, cm, ids["B"], ids["2.1"], "median")
    assert plugged.status_code == 200, plugged.text
    view = plugged.json()
    assert view["rank_basis"] == "corrected"
    # The normalised total gains median x quantity (30 x 4); the corrected total does not.
    assert view["totals"][b] == {
        "stated": None,
        "computed": "1100.0000",
        "corrected": "1100.0000",
        "normalised": "1220.0000",
    }
    assert view["totals"][a]["normalised"] == view["totals"][a]["corrected"] == "1220.0000"
    assert view["totals"][c]["normalised"] == "2220.0000"
    # The cell keeps the bid's own (missing) rate; the plug is shown beside it.
    third = view["items"][2]
    assert third["rates"][b]["rate"] is None
    cell = third["plugs"][b]
    assert (cell["rate"], cell["basis"], cell["note"], cell["created_by"]) == (
        "30.0000",
        "median",
        None,
        "user-1",
    )
    assert third["median"] == "30.0000"  # the plug is not a rate: the median is unchanged
    # The ranking stays on the corrected total; the normalised score is shown beside it.
    assert view["scores"][b]["rank"] == 1
    assert view["scores"][b]["commercial"] == view["scores"][b]["commercial_corrected"]
    assert view["scores"][b]["commercial_corrected"] == "100.00"
    assert view["scores"][b]["commercial_normalised"] == "100.00"  # 1220 vs A's 1220
    assert view["scores"][c]["commercial_normalised"] == "54.95"  # 100 x 1220 / 2220

    # bid_rates is untouched, and the missing-rate finding stays, marked plugged.
    [rate] = await rows(
        owner_engine,
        "select rate, amount from bid_rates where bid_id = :b and boq_item_id = :i",
        b=ids["B"],
        i=ids["2.1"],
    )
    assert (rate.rate, rate.amount) == (None, None)
    findings = (await client.get(f"/tenders/{tid}/findings", headers=cm)).json()
    [missing] = [f for f in findings if f["kind"] == "missing_rate"]
    assert missing["status"] == "open"
    assert missing["figures"]["plugged"] == {"rate": "30.0000", "basis": "median"}

    # One active plug per cell; a priced cell cannot be plugged.
    again = await plug(client, tid, cm, ids["B"], ids["2.1"], "median")
    assert (again.status_code, again.json()["code"]) == (409, "already_plugged")
    priced = await plug(client, tid, cm, ids["A"], ids["2.1"], "median")
    assert (priced.status_code, priced.json()["code"]) == (409, "rate_given")

    # A manual plug needs its rate and a note.
    no_note = await plug(client, tid, cm, ids["B"], ids["2.1"], "manual", rate="35")
    assert (no_note.status_code, no_note.json()["code"]) == (422, "plug_needs_note")


async def test_plug_is_reversible_and_audited(
    client: httpx.AsyncClient, tender_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant, other = tender_tenants
    tid = await new_tender(client, tenant)
    ids = await seed(tenant, tid)
    cm, viewer = bearer(tenant, CM), bearer(tenant, "viewer", sub="v1")
    b = str(ids["B"])

    refused = await plug(client, tid, viewer, ids["B"], ids["2.1"], "manual", rate="40", note="x")
    assert refused.status_code == 403
    added = await plug(
        client, tid, cm, ids["B"], ids["2.1"], "manual", rate="40", note="Supplier quote"
    )
    assert added.status_code == 200, added.text
    view = added.json()
    assert view["totals"][b]["normalised"] == "1260.0000"  # 1100 + 40 x 4
    plug_id = view["items"][2]["plugs"][b]["id"]
    assert view["items"][2]["plugs"][b]["note"] == "Supplier quote"

    # Another company cannot see or remove it.
    hidden = await client.post(f"/plugs/{plug_id}/remove", headers=bearer(other, CM))
    assert hidden.status_code == 404
    assert (await client.post(f"/plugs/{plug_id}/remove", headers=viewer)).status_code == 403

    removed = await client.post(f"/plugs/{plug_id}/remove", headers=cm)
    assert removed.status_code == 200, removed.text
    after = removed.json()
    assert after["totals"][b]["normalised"] == after["totals"][b]["corrected"] == "1100.0000"
    assert b not in after["items"][2]["plugs"]
    gone = await client.post(f"/plugs/{plug_id}/remove", headers=cm)
    assert (gone.status_code, gone.json()["code"]) == (409, "plug_removed")
    findings = (await client.get(f"/tenders/{tid}/findings", headers=cm)).json()
    [missing] = [f for f in findings if f["kind"] == "missing_rate"]
    assert "plugged" not in missing["figures"]

    # The plug is kept, marked removed, and the cell can be plugged again.
    [row] = await rows(
        owner_engine,
        "select rate, basis, note, created_by, removed_at, removed_by from bid_plugs "
        "where id = :id",
        id=plug_id,
    )
    assert (row.rate, row.basis, row.note, row.created_by, row.removed_by) == (
        D("40.0000"),
        "manual",
        "Supplier quote",
        "user-1",
        "user-1",
    )
    assert row.removed_at is not None
    again = await plug(client, tid, cm, ids["B"], ids["2.1"], "median")
    assert again.status_code == 200, again.text
    trail = (await client.get(f"/tenders/{tid}/plugs", headers=viewer)).json()
    assert [(p["basis"], p["removed_at"] is None) for p in trail] == [
        ("manual", False),
        ("median", True),
    ]

    events = await rows(
        owner_engine,
        "select action, target_type, target_id, data from audit_events where tenant_id = :t "
        "and action like 'tender.plug_%' order by at",
        t=tenant,
    )
    assert [(e.action, e.target_type) for e in events] == [
        ("tender.plug_added", "bid_plug"),
        ("tender.plug_removed", "bid_plug"),
        ("tender.plug_added", "bid_plug"),
    ]
    assert events[0].target_id == plug_id == events[1].target_id
    assert events[0].data["basis"] == "manual"
    assert events[0].data["rate"] == "40.0000"
    assert events[0].data["note"] == "Supplier quote"

    # Row-level security on the plugs table.
    [flags] = await rows(
        owner_engine,
        "select relrowsecurity, relforcerowsecurity from pg_class where relname = 'bid_plugs'",
    )
    assert tuple(flags) == (True, True)
    async with tenant_session(other) as session:
        assert (await session.execute(text("select count(*) from bid_plugs"))).scalar_one() == 0


async def test_ai_estimate_cannot_be_a_plug_basis(
    client: httpx.AsyncClient, tender_tenants: list[uuid.UUID]
) -> None:
    tenant = tender_tenants[0]
    tid = await new_tender(client, tenant)
    ids = await seed(tenant, tid)
    cm = bearer(tenant, CM)
    b = str(ids["B"])

    assert (await plug(client, tid, cm, ids["B"], ids["2.1"], "ai_estimate")).status_code == 422
    # The library has only an AI estimate for 2.1: it is not a benchmark, so no plug.
    async with tenant_session(tenant) as session:
        session.add(
            RateLibraryItem(
                tenant_id=tenant,
                code="2.1",
                description="Item 2.1",
                unit="m3",
                rate=D(5),
                source="ai_estimate",
                as_of=date(2026, 11, 1),
            )
        )
    none = await plug(client, tid, cm, ids["B"], ids["2.1"], "benchmark")
    assert (none.status_code, none.json()["code"]) == (409, "no_benchmark")
    sent_rate = await plug(client, tid, cm, ids["B"], ids["2.1"], "benchmark", rate="5")
    assert sent_rate.status_code == 422

    # A market rate is a benchmark: the plug takes its rate.
    async with tenant_session(tenant) as session:
        session.add(
            RateLibraryItem(
                tenant_id=tenant,
                code="2.1",
                description="Item 2.1",
                unit="m3",
                rate=D(35),
                source="market",
                as_of=date(2026, 10, 1),
            )
        )
    plugged = await plug(client, tid, cm, ids["B"], ids["2.1"], "benchmark")
    assert plugged.status_code == 200, plugged.text
    cell = plugged.json()["items"][2]["plugs"][b]
    assert (cell["rate"], cell["basis"]) == ("35.0000", "benchmark")
    assert plugged.json()["totals"][b]["normalised"] == "1240.0000"  # 1100 + 35 x 4


async def test_rank_basis_normalised_reorders(
    client: httpx.AsyncClient, tender_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = tender_tenants[0]
    tid = await new_tender(client, tenant)
    ids = await seed(tenant, tid)
    cm, viewer = bearer(tenant, CM), bearer(tenant, "viewer", sub="v1")
    a, b = str(ids["A"]), str(ids["B"])

    plugged = await plug(
        client, tid, cm, ids["B"], ids["2.1"], "manual", rate="100", note="Worst case"
    )
    assert plugged.status_code == 200, plugged.text
    view = plugged.json()
    # On the corrected total B (1100) leads A (1220); normalised, B is 1500.
    assert (view["scores"][b]["rank"], view["scores"][a]["rank"]) == (1, 2)
    assert view["totals"][b]["normalised"] == "1500.0000"

    refused = await client.patch(
        f"/tenders/{tid}", json={"rank_basis": "normalised"}, headers=viewer
    )
    assert refused.status_code == 403
    bad = await client.patch(f"/tenders/{tid}", json={"rank_basis": "stated"}, headers=cm)
    assert bad.status_code == 422
    patched = await client.patch(f"/tenders/{tid}", json={"rank_basis": "normalised"}, headers=cm)
    assert patched.status_code == 200, patched.text
    assert patched.json()["rank_basis"] == "normalised"

    view = (await client.get(f"/tenders/{tid}/levelling", headers=viewer)).json()
    assert view["rank_basis"] == "normalised"
    assert (view["scores"][a]["rank"], view["scores"][b]["rank"]) == (1, 2)
    assert view["scores"][a]["commercial"] == view["scores"][a]["commercial_normalised"]
    assert view["scores"][b]["commercial"] == "81.33"  # 100 x 1220 / 1500
    assert view["scores"][b]["commercial_corrected"] == "100.00"

    [event] = await rows(
        owner_engine,
        "select data from audit_events where tenant_id = :t and action = 'tender.updated'",
        t=tenant,
    )
    assert event.data == {"rank_basis": "normalised"}


async def test_a_decided_tender_refuses_plug_changes(
    client: httpx.AsyncClient, tender_tenants: list[uuid.UUID]
) -> None:
    """Ruling R14: once awarded or cancelled, no new plug, no removal, no rank basis change."""
    tenant = tender_tenants[0]
    tid = await new_tender(client, tenant)
    ids = await seed(tenant, tid)
    cm = bearer(tenant, CM)
    added = await plug(client, tid, cm, ids["B"], ids["2.1"], "median")
    assert added.status_code == 200, added.text
    plug_id = added.json()["items"][2]["plugs"][str(ids["B"])]["id"]

    awarded = await client.patch(
        f"/tenders/{tid}",
        json={"status": "awarded", "awarded_bidder_id": str(ids["bidder A"])},
        headers=cm,
    )
    assert awarded.status_code == 200, awarded.text
    for status in ("awarded", "cancelled"):
        if status == "cancelled":
            cancelled = await client.patch(
                f"/tenders/{tid}", json={"status": "cancelled"}, headers=cm
            )
            assert cancelled.status_code == 200, cancelled.text
        removed = await client.post(f"/plugs/{plug_id}/remove", headers=cm)
        assert (removed.status_code, removed.json()["code"]) == (409, "tender_decided")
        new = await plug(client, tid, cm, ids["B"], ids["2.1"], "manual", rate="1", note="x")
        assert (new.status_code, new.json()["code"]) == (409, "tender_decided")
        basis = await client.patch(f"/tenders/{tid}", json={"rank_basis": "normalised"}, headers=cm)
        assert (basis.status_code, basis.json()["code"]) == (409, "tender_decided")
        # Sending the basis it already has changes nothing, so it is not refused.
        same = await client.patch(f"/tenders/{tid}", json={"rank_basis": "corrected"}, headers=cm)
        assert same.status_code == 200, same.text
    trail = (await client.get(f"/tenders/{tid}/plugs", headers=cm)).json()
    assert [p["removed_at"] for p in trail] == [None]


async def test_reimport_removes_plugs_on_cells_now_priced(
    client: httpx.AsyncClient, tender_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    """Ruling R14: a bid imported again that prices a plugged cell removes the plug as system."""
    tenant = tender_tenants[0]
    tid = await new_tender(client, tenant)
    ids = await seed(tenant, tid)
    cm = bearer(tenant, CM)
    b = str(ids["B"])
    added = await plug(client, tid, cm, ids["B"], ids["2.1"], "median")
    assert added.status_code == 200, added.text
    plug_id = added.json()["items"][2]["plugs"][b]["id"]

    # B prices 2.1 now (and still leaves nothing else out).
    file = priced_bid(
        [
            ("1.1", "Item 1.1", "m3", 10, 100, 1000),
            ("1.2", "Item 1.2", "m3", 2, 50, 100),
            ("2.1", "Item 2.1", "m3", 4, 25, 100),
        ]
    )
    imported = await client.post(f"/bidders/{ids['bidder B']}/bid", files=upload(file), headers=cm)
    assert imported.status_code == 200, imported.text
    assert imported.json()["unpriced_items"] == 0

    [row] = await rows(
        owner_engine, "select removed_at, removed_by from bid_plugs where id = :id", id=plug_id
    )
    assert row.removed_at is not None and row.removed_by == "system"
    view = (await client.get(f"/tenders/{tid}/levelling", headers=cm)).json()
    assert b not in view["items"][2]["plugs"]
    assert view["totals"][b]["normalised"] == view["totals"][b]["corrected"] == "1200.0000"
    [event] = await rows(
        owner_engine,
        "select target_id, data from audit_events where tenant_id = :t "
        "and action = 'tender.plug_removed'",
        t=tenant,
    )
    assert event.target_id == plug_id
    assert (event.data["removed_by"], event.data["reason"]) == ("system", "repriced")
