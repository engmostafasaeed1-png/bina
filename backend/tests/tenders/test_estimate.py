"""The cost estimate (``app.tenders.estimate``): arithmetic on known page counts, the doubled
checking-pass kinds, the market kind's searches, bid scoping, and free or missing prices. No
model is called."""

import uuid
from decimal import Decimal as D

import httpx
import pytest
from sqlalchemy import text, update
from sqlalchemy.ext.asyncio import AsyncEngine

from app.ai.pricing import WEB_SEARCH_USD
from app.config import get_settings
from app.db import tenant_session
from app.documents.models import Document
from app.tenders import estimate as est
from app.tenders.facts import tender_facts
from app.tenders.models import Bid, TenderDocument
from tests.documents.conftest import oidc_patched, store, tenants
from tests.tenders.test_ai_jobs import ai_tenants
from tests.tenders.test_api import CM, bearer, client, new_tender, seed_document
from tests.tenders.test_levelling_api import seed

__all__ = ["ai_tenants", "client", "oidc_patched", "store", "tenants"]

pytestmark = pytest.mark.usefixtures("oidc_patched")

PRICE = est.Price("claude-opus-5-5", D(4), D(20))
# the levelling seed's items as the estimate counts them: ref section description unit quantity
SEED_BOQ_CHARS = sum(
    len(line)
    for line in (
        "1.1 Concrete Item 1.1 m3 10",
        "1.2 Concrete Item 1.2 m3 2",
        "2.1 Masonry Item 2.1 m3 4",
    )
)


async def attach(tenant: uuid.UUID, tid: str, role: str, pages: int) -> uuid.UUID:
    document_id = await seed_document(tenant, f"{role} {pages}")
    async with tenant_session(tenant) as session:
        await session.execute(
            update(Document).where(Document.id == document_id).values(page_count=pages)
        )
        session.add(
            TenderDocument(
                tenant_id=tenant, tender_id=uuid.UUID(tid), document_id=document_id, role=role
            )
        )
    return document_id


def usd(tokens_in: int, tokens_out: int, searches: int = 0) -> str:
    cost = (D(4) * tokens_in + D(20) * tokens_out) / 1_000_000 + WEB_SEARCH_USD * searches
    return format(cost.quantize(D("0.0001")), "f")


def test_tokens_are_pages_plus_facts_plus_overhead_and_doubled_when_checked() -> None:
    single = est.kind_tokens("tender_question", pages=10, chars=350)
    assert single == (10 * 1_600 + 100 + 3_000, 1_500)
    checked = est.kind_tokens("tender_check", pages=10, chars=350)
    assert checked == ((10 * 1_600 + 100 + 3_000) * 2, 6_000 * 2)
    assert est.kind_tokens("market_signals", pages=99, chars=99) == (4_000, 3_000)
    # drafted twice: once in English, once in Arabic
    two = est.kind_tokens("tender_recommendation", pages=0, chars=350)
    assert two == ((100 + 3_000) * 2, 2_500 * 2)
    assert est.text_tokens(351) == 101  # rounded up


def test_the_price_of_a_kind_and_the_market_searches() -> None:
    one = est.kind_estimate("tender_question", PRICE, pages=10, chars=350)
    assert (one.input_tokens, one.output_tokens) == (19_100, 1_500)
    assert one.usd == usd(19_100, 1_500) and one.model == "claude-opus-5-5"
    market = est.kind_estimate("market_signals", PRICE, pages=0, chars=0)
    assert market.usd == usd(4_000, 3_000, searches=8)
    free = est.kind_estimate("tender_check", est.Price("scripted-demo"), pages=3, chars=0)
    assert (free.usd, free.model) == ("0.0000", "scripted-demo")
    none = est.kind_estimate("tender_check", est.Price(None, reason="ai_off"), pages=3, chars=0)
    assert (none.usd, none.model, none.reason) == (None, None, "ai_off")


async def test_the_endpoint_counts_the_stored_pages(
    client: httpx.AsyncClient,
    ai_tenants: list[uuid.UUID],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def priced(*_: object) -> est.Price:
        return PRICE

    monkeypatch.setattr(est, "resolve_price", priced)
    tenant = ai_tenants[0]
    tid = await new_tender(client, tenant)
    ids = await seed(tenant, tid)
    await attach(tenant, tid, "contract", 10)
    await attach(tenant, tid, "specification", 20)
    await attach(tenant, tid, "boq", 5)
    letter = await seed_document(tenant, "Letter A")  # 2 pages
    async with tenant_session(tenant) as session:
        await session.execute(
            update(Bid).where(Bid.id == ids["A"]).values(letter_document_id=letter)
        )
    cm, viewer = bearer(tenant, CM), bearer(tenant, "viewer", sub="v1")

    got = await client.get(f"/tenders/{tid}/ai-estimate", headers=viewer)
    assert got.status_code == 200, got.text
    body = got.json()
    assert body["label"] == "estimate"
    assert set(body["kinds"]) == set(est.TENDER_KINDS)  # no bid kinds without a bid

    async with tenant_session(tenant) as session:
        facts = len(await tender_facts(session, uuid.UUID(tid)))
        scoped = len(await tender_facts(session, uuid.UUID(tid), bid_id=ids["A"]))
    boq = est.text_tokens(SEED_BOQ_CHARS)
    check = body["kinds"]["tender_check"]  # 35 tender pages, checked: twice
    assert check["input_tokens"] == (35 * 1_600 + boq + 3_000) * 2
    assert check["output_tokens"] == 12_000
    assert check["usd"] == usd(check["input_tokens"], 12_000)
    asking = body["kinds"]["tender_question"]  # 35 tender pages and the letter's 2
    assert asking["input_tokens"] == 37 * 1_600 + est.text_tokens(facts) + 3_000
    outliers = body["kinds"]["outlier_explain"]  # the specification (20) and the letter (2)
    assert outliers["input_tokens"] == 22 * 1_600 + est.text_tokens(facts) + 3_000
    assert body["kinds"]["market_signals"]["usd"] == usd(4_000, 3_000, searches=8)

    bid = (await client.get(f"/tenders/{tid}/ai-estimate?bid_id={ids['A']}", headers=cm)).json()
    assert set(bid["kinds"]) == set(est.TENDER_KINDS) | set(est.BID_KINDS)
    # the risk check: contract and specification (30) and the letter (2), twice
    assert bid["kinds"]["bid_risk_check"]["input_tokens"] == (32 * 1_600 + 3_000) * 2
    assert bid["kinds"]["bid_analysis"]["input_tokens"] == (2 * 1_600 + boq + 3_000) * 2
    clar = bid["kinds"]["bid_clarifications"]
    # one call in English and one in Arabic
    assert clar["input_tokens"] == (2 * 1_600 + est.text_tokens(scoped) + 3_000) * 2
    assert clar["output_tokens"] == 2_500 * 2

    other = await client.get(f"/tenders/{tid}/ai-estimate?bid_id={uuid.uuid4()}", headers=cm)
    assert other.status_code == 404
    assert (await client.get(f"/tenders/{uuid.uuid4()}/ai-estimate", headers=cm)).status_code == 404


async def test_the_demo_company_is_free_and_ai_off_is_not_an_error(
    client: httpx.AsyncClient,
    ai_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant = ai_tenants[0]
    tid = await new_tender(client, tenant)
    await attach(tenant, tid, "contract", 4)
    cm = bearer(tenant, CM)
    monkeypatch.setattr(get_settings(), "ai_backend", "settings")
    async with owner_engine.connect() as conn:
        before = (
            await conn.execute(text("select enabled, demo_tenant_id from platform_settings"))
        ).one()
    try:
        async with owner_engine.begin() as conn:
            await conn.execute(
                text("update platform_settings set enabled = true, demo_tenant_id = :t"),
                {"t": tenant},
            )
        demo = (await client.get(f"/tenders/{tid}/ai-estimate", headers=cm)).json()
        assert {(k["usd"], k["model"]) for k in demo["kinds"].values()} == {
            ("0.0000", "scripted-demo")
        }
        async with owner_engine.begin() as conn:
            await conn.execute(text("update platform_settings set enabled = false"))
        off = (await client.get(f"/tenders/{tid}/ai-estimate", headers=cm)).json()
        assert {(k["usd"], k["model"], k["reason"]) for k in off["kinds"].values()} == {
            (None, None, "ai_off")
        }
        assert off["kinds"]["tender_check"]["input_tokens"] > 0
    finally:
        async with owner_engine.begin() as conn:
            await conn.execute(
                text("update platform_settings set enabled = :e, demo_tenant_id = :d"),
                {"e": before.enabled, "d": before.demo_tenant_id},
            )


async def test_the_web_refresh_estimate_needs_no_tender(
    client: httpx.AsyncClient,
    ai_tenants: list[uuid.UUID],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def priced(*_: object) -> est.Price:
        return PRICE

    monkeypatch.setattr(est, "resolve_price", priced)
    tenant = ai_tenants[0]
    viewer = bearer(tenant, "viewer", sub="v1")
    got = await client.get("/rate-library/market-signals/estimate", headers=viewer)
    assert got.status_code == 200, got.text
    body = got.json()
    assert body["label"] == "estimate"
    assert set(body["kinds"]) == {"market_signals"}
    market = body["kinds"]["market_signals"]
    assert (market["input_tokens"], market["output_tokens"]) == (4_000, 3_000)
    assert market["usd"] == usd(4_000, 3_000, searches=8)
    assert market["model"] == "claude-opus-5-5"
    # the same figure a tender's estimate gives
    tid = await new_tender(client, tenant)
    tender = (await client.get(f"/tenders/{tid}/ai-estimate", headers=viewer)).json()
    assert tender["kinds"]["market_signals"] == market

    async def off(*_: object) -> est.Price:
        return est.Price(None, reason="ai_off")

    monkeypatch.setattr(est, "resolve_price", off)
    none = (await client.get("/rate-library/market-signals/estimate", headers=viewer)).json()
    assert (none["kinds"]["market_signals"]["usd"], none["kinds"]["market_signals"]["reason"]) == (
        None,
        "ai_off",
    )
