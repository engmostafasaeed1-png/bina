"""Market signals from the web (``app.tenders.market``) against the fake backend: the materials a
tender's BOQ names, cited signals stored with their addresses, the run's counts and failures,
one run per company, and signals never being a benchmark. No model is called."""

import json
import uuid
from decimal import Decimal as D
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncEngine

from app.ai.fake_backend import FAKE_SIGNALS, FakeBackend
from app.ai.types import ResearchRecord, ResearchResult, WebCitation
from app.db import tenant_session
from app.documents.storage import ObjectStore
from app.tenders.facts import tender_facts
from app.tenders.library import benchmark_for
from app.tenders.market import (
    DEFAULT_MATERIALS,
    MAX_MATERIALS,
    market_request,
    market_signals,
    materials_for,
)
from app.tenders.models import BoqItem, MarketSignalRun, Tender
from app.tenders.prompts import DATA_GUARD, MARKET_SIGNALS_TASK
from app.worker.handlers import HANDLERS, ON_SKIP
from tests.documents.conftest import oidc_patched, store, tenants
from tests.tenders.test_ai_jobs import ai_tenants, run_queued
from tests.tenders.test_api import CM, bearer, client, new_tender, rows
from tests.tenders.test_levelling_api import seed

__all__ = ["ai_tenants", "client", "oidc_patched", "store", "tenants"]

pytestmark = pytest.mark.usefixtures("oidc_patched")

REFRESH = "/rate-library/market-signals/refresh"
LIST = "/rate-library/market-signals"
MESSAGES = Path(__file__).resolve().parents[3] / "frontend" / "messages"


def signal(material: str, price: str, *urls: str, title: str = "Price list") -> ResearchRecord:
    return ResearchRecord(
        fields={"material": material, "price_text": price},
        citations=[WebCitation(url=u, title=title, cited_text=price) for u in urls],
    )


def found(*records: ResearchRecord, uncited: int = 0) -> ResearchResult:
    return ResearchResult(
        "done", list(records), "fake-web", 100, 20, provider="Claude", uncited_count=uncited
    )


async def market_run(owner_engine: AsyncEngine, run_id: str) -> Any:
    (row,) = await rows(owner_engine, "select * from market_signal_runs where id = :id", id=run_id)
    return row


# --- materials and the prompt ---------------------------------------------------------------


def test_the_handler_is_registered() -> None:
    assert HANDLERS["market_signals"] is market_signals
    assert ON_SKIP["market_signals"].__name__ == "mark_market_run_failed"


def test_materials_come_from_boq_keywords_in_english_and_arabic() -> None:
    assert materials_for(["Reinforcement to slabs", "Blockwork 200 mm", None]) == [
        "Reinforcement steel (rebar)",
        "Concrete blocks (blockwork)",
    ]  # "cement" inside "reinforcement" is not cement
    # alef and teh marbuta forms are folded ("اسمنت" is "أسمنت"); a word may carry the article
    assert materials_for(["توريد وصب الخرسانة المسلحة", "حديد التسليح", "اسمنت بورتلاندي"]) == [
        "Ready-mix concrete",
        "Reinforcement steel (rebar)",
        "Cement",
    ]
    assert materials_for(["حديد تسليح قطر 16", "طبقة أسفلت", "بلوك خرساني"]) == [
        "Reinforcement steel (rebar)",
        "Concrete blocks (blockwork)",
        "Asphalt",
    ]
    assert materials_for(["Excavation", "Painting"]) == list(DEFAULT_MATERIALS)
    assert materials_for([]) == list(DEFAULT_MATERIALS)
    everything = materials_for(
        ["concrete rebar cement block asphalt structural steel aggregate ready-mix"]
    )
    assert len(everything) <= MAX_MATERIALS and len(DEFAULT_MATERIALS) <= MAX_MATERIALS


def test_the_request_asks_for_saudi_prices_with_sources_under_the_guard() -> None:
    request = market_request(["Ready-mix concrete", "Cement"])
    assert request.task == MARKET_SIGNALS_TASK
    assert request.max_searches == 8
    assert "Saudi Arabia" in request.question and "source" in request.question
    assert "- Ready-mix concrete\n- Cement" in request.question
    assert DATA_GUARD in request.instructions
    assert "material:" in request.instructions and "price_text:" in request.instructions


# --- the API and the job --------------------------------------------------------------------


async def test_editors_only_and_one_run_at_a_time_per_company(
    client: httpx.AsyncClient, ai_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant, other = ai_tenants
    tid = await new_tender(client, tenant)
    await seed(tenant, tid)  # sections Concrete and Masonry
    cm, viewer = bearer(tenant, CM), bearer(tenant, "viewer", sub="v1")

    assert (await client.post(REFRESH, json={}, headers=viewer)).status_code == 403
    missing = await client.post(REFRESH, json={"tender_id": str(uuid.uuid4())}, headers=cm)
    assert missing.status_code == 404
    empty = (await client.get(LIST, headers=viewer)).json()
    assert empty == {"signals": [], "run": None}

    queued = await client.post(REFRESH, json={"tender_id": tid}, headers=cm)
    assert queued.status_code == 202, queued.text
    run = queued.json()
    assert run["status"] == "queued"
    assert run["materials"] == ["Ready-mix concrete", "Concrete blocks (blockwork)"]
    again = await client.post(REFRESH, headers=cm)  # no body at all: the default list
    assert (again.status_code, again.json()["code"]) == (409, "run_in_progress")
    assert "already running" in again.json()["detail"]
    # another company is not blocked
    other_run = await client.post(REFRESH, headers=bearer(other, CM))
    assert other_run.status_code == 202
    assert other_run.json()["materials"] == list(DEFAULT_MATERIALS)

    listed = (await client.get(LIST, headers=viewer)).json()
    assert (listed["signals"], listed["run"]["id"]) == ([], run["id"])
    jobs = await rows(owner_engine, "select kind, ref_id from jobs where tenant_id = :t", t=tenant)
    assert [(j.kind, str(j.ref_id)) for j in jobs] == [("market_signals", run["id"])]

    # a decided tender can still be named (nothing on it changes); once the run is done,
    # another may start
    async with tenant_session(tenant) as session:
        await session.execute(
            update(Tender).where(Tender.id == uuid.UUID(tid)).values(status="cancelled")
        )
        await session.execute(
            update(MarketSignalRun)
            .where(MarketSignalRun.id == uuid.UUID(run["id"]))
            .values(status="done")
        )
    assert (await client.post(REFRESH, json={"tender_id": tid}, headers=cm)).status_code == 202


async def test_cited_signals_are_stored_with_their_urls_and_uncited_ones_dropped(
    client: httpx.AsyncClient,
    ai_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = ai_tenants[0]
    cm = bearer(tenant, CM)
    queued = (await client.post(REFRESH, headers=cm)).json()
    backend = FakeBackend(
        research_script={
            MARKET_SIGNALS_TASK: found(
                signal("Ready-mix concrete C35", "SAR 260 per m3", "https://example.com/rmc"),
                # the first web address is the source; a non-web one is skipped
                signal("Rebar 16 mm", "SAR 2,750 per tonne", "javascript:x", "http://steel.sa/p"),
                signal("Rebar 16 mm", "SAR 2,750 per tonne", "http://steel.sa/p"),  # repeat
                signal("Cement", "SAR 15 per bag"),  # no citation: uncited
                signal("Asphalt", "SAR 900 per tonne", "ftp://example.com/a"),  # not web: uncited
                signal("Aggregate", "  ", "https://example.com/agg"),  # no price: invalid
                uncited=2,  # dropped by the backend
            )
        }
    )
    await run_queued(owner_engine, store, queued["id"], backend)

    (request,) = backend.research_requests
    assert request.task == MARKET_SIGNALS_TASK
    for material in DEFAULT_MATERIALS:
        assert f"- {material}" in request.question
    finished = await market_run(owner_engine, queued["id"])
    assert (finished.status, finished.error_code) == ("done", None)
    assert (finished.model, finished.provider) == ("fake-web", "Claude")
    assert (finished.uncited_count, finished.invalid_count) == (4, 1)
    assert finished.finished_at is not None

    listed = (await client.get(LIST, headers=bearer(tenant, "viewer", sub="v1"))).json()
    assert listed["run"]["status"] == "done"
    assert sorted((s["material"], s["price_text"], s["url"]) for s in listed["signals"]) == [
        ("Ready-mix concrete C35", "SAR 260 per m3", "https://example.com/rmc"),
        ("Rebar 16 mm", "SAR 2,750 per tonne", "http://steel.sa/p"),
    ]
    for s in listed["signals"]:
        assert s["source"] == "web source" and s["run_id"] == queued["id"]
        assert (s["title"], s["cited_text"]) == ("Price list", s["price_text"])
    events = await rows(
        owner_engine,
        "select action from audit_events where tenant_id = :t order by id",
        t=tenant,
    )
    assert [e.action for e in events] == [
        "tender.market_signals_requested",
        "tender.market_signals_found",
    ]


async def test_not_supported_fails_the_run_and_keeps_the_last_signals(
    client: httpx.AsyncClient,
    ai_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = ai_tenants[0]
    cm = bearer(tenant, CM)
    first = (await client.post(REFRESH, headers=cm)).json()
    await run_queued(owner_engine, store, first["id"], FakeBackend())  # the canned signals

    second = (await client.post(REFRESH, headers=cm)).json()
    not_supported = ResearchResult("error", [], "gpt-x", 0, 0, error_code="not_supported")
    backend = FakeBackend(research_script={MARKET_SIGNALS_TASK: not_supported})
    await run_queued(owner_engine, store, second["id"], backend)

    failed = await market_run(owner_engine, second["id"])
    assert (failed.status, failed.error_code) == ("failed", "not_supported")
    assert failed.finished_at is not None
    listed = (await client.get(LIST, headers=cm)).json()
    assert (listed["run"]["id"], listed["run"]["status"]) == (second["id"], "failed")
    assert listed["run"]["error_code"] == "not_supported"
    # the signals shown are the last finished run's
    assert {s["run_id"] for s in listed["signals"]} == {first["id"]}
    assert sorted(s["material"] for s in listed["signals"]) == sorted(m for m, _, _ in FAKE_SIGNALS)
    # a new run may start after a failed one
    assert (await client.post(REFRESH, headers=cm)).status_code == 202


@pytest.mark.parametrize("language", ["en", "ar"])
def test_run_failures_are_worded(language: str) -> None:
    path = MESSAGES / f"{language}.json"
    if not path.exists():
        pytest.skip("the frontend messages are not mounted here")
    failed = json.loads(path.read_text(encoding="utf-8"))["tenders"]["failed"]
    for code in ("not_supported", "ai_unavailable", "spend_cap_reached", "refused", "timeout"):
        assert failed.get(code), code


async def test_signals_are_in_the_facts_sheet_and_never_a_benchmark(
    client: httpx.AsyncClient,
    ai_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = ai_tenants[0]
    cm = bearer(tenant, CM)
    tid = await new_tender(client, tenant)
    ids = await seed(tenant, tid)  # a market rate for 1.2 only; none for 1.1 or 2.1
    queued = (await client.post(REFRESH, json={"tender_id": tid}, headers=cm)).json()
    # signals named exactly as the BOQ items, with their refs as the material
    backend = FakeBackend(
        research_script={
            MARKET_SIGNALS_TASK: found(
                signal("Item 2.1", "SAR 1 per m3", "https://example.com/i21"),
                signal("Item 1.2", "SAR 2 per m3", "https://example.com/i12"),
                signal("1.1", "SAR 3 per m3", "https://example.com/i11"),
            )
        }
    )
    await run_queued(owner_engine, store, queued["id"], backend)
    assert (await market_run(owner_engine, queued["id"])).status == "done"

    async with tenant_session(tenant) as session:
        items = list(
            (
                await session.execute(select(BoqItem).where(BoqItem.tender_id == uuid.UUID(tid)))
            ).scalars()
        )
        benchmarks = await benchmark_for(session, items)
        facts = await tender_facts(session, uuid.UUID(tid))
    assert benchmarks[ids["1.1"]] is None
    assert benchmarks[ids["2.1"]] is None
    kept = benchmarks[ids["1.2"]]
    assert kept is not None and (kept.source, kept.rate) == ("market", D(50))
    assert "web source" in facts
    assert "SAR 1 per m3" in facts and "https://example.com/i21" in facts
