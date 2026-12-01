"""The demo tender (Task 9): seeded into the demo company's developer project through the tender
API's own functions, it shows every planted problem as the rules and the scripted readings find
it, and nothing else."""

import re
from collections import Counter
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine

from app.ai.gateway import SettingsBackends
from app.auth import CurrentUser
from app.db import tenant_session
from app.demo.pack import (
    PROPOSED_MATCHES,
    TENDER_CLEAN,
    TENDER_FLAWED,
    TENDER_FRONT,
    TENDER_PROJECT,
    TENDER_TITLE,
    letter_title,
)
from app.demo.pack import TENDER_CONDITIONS as CONDITIONS
from app.demo.pack import TENDER_SPECIFICATION as SPECIFICATION
from app.demo.seed import ADMIN_ROLES, in_process_drain
from app.documents.storage import ObjectStore
from app.mail import MemoryMailer
from app.projects.models import Project
from app.tenders import agent_api
from app.tenders import api as tenders_api
from app.tenders.agent_models import AgentMessage, AgentReview
from app.tenders.ai_jobs import figures_text
from app.tenders.levelling import run_rules
from app.tenders.models import (
    BoqItem,
    MarketSignal,
    MarketSignalRun,
    RateLibraryItem,
    Tender,
    TenderAiRun,
    TenderFinding,
    TenderMatchProposal,
)
from app.worker.handlers import WorkerContext
from tests.demo.conftest import USERS, DemoDirectory, seed_demo

pytestmark = pytest.mark.usefixtures("app_engine_reset")

_ARABIC = re.compile(r"[؀-ۿ]")
_NUMBER = re.compile(r"\d+(?:\.\d+)?")

# (kind, severity, bidder, item ref): exactly what the rules find, and nothing else.
RULE_FINDINGS = Counter(
    {
        ("missing_rate", "medium", TENDER_FLAWED, "2.08"): 1,
        ("missing_rate", "medium", TENDER_FLAWED, "3.10"): 1,
        ("arithmetic", "medium", TENDER_FLAWED, "4.04"): 1,
        ("outlier_bidders", "high", TENDER_FLAWED, "3.04"): 1,
        ("unbalanced", "medium", TENDER_FRONT, None): 1,
    }
)
# (kind, severity, bidder, first cited document title, its page) of the scripted readings.
AI_FINDINGS = Counter(
    {
        ("gap", "medium", None, SPECIFICATION, 2): 1,
        ("conflict", "medium", None, SPECIFICATION, 1): 1,
        ("risk_clause", "high", None, CONDITIONS, 2): 1,
        ("qualification", "high", TENDER_FRONT, letter_title(TENDER_FRONT), 2): 1,
        ("qualification", "medium", TENDER_FRONT, letter_title(TENDER_FRONT), 2): 1,
        # the risk check's exposure: the conditions' clause 5 against the VAT exclusion
        ("exposure", "high", TENDER_FRONT, CONDITIONS, 1): 1,
    }
)


def _bare(number: str) -> str:
    return number.rstrip("0").rstrip(".") if "." in number else number


@pytest.mark.real_licence
@pytest.mark.usefixtures("demo_slot")
async def test_demo_tender_flags_add_up(owner_engine: AsyncEngine, store: ObjectStore) -> None:
    report = await seed_demo(owner_engine, store)
    tenant_id, tender_id = report.tenant_id, report.tender_id
    assert tender_id is not None
    admin = CurrentUser(USERS.admin, tenant_id, "", ADMIN_ROLES)

    async with tenant_session(tenant_id) as session:
        tender = (await session.execute(select(Tender).where(Tender.id == tender_id))).scalar_one()
        project = await session.get(Project, tender.project_id)
        assert project is not None and project.contract_role == "employer"
        assert report.projects[TENDER_PROJECT] == tender.project_id
        assert (tender.title, tender.status) == (TENDER_TITLE, "evaluating")
        view = await run_rules(session, tender_id)  # again: the seed already ran it
        refs = {
            i.id: i.ref
            for i in (await session.execute(select(BoqItem).where(BoqItem.tender_id == tender_id)))
            .scalars()
            .all()
        }
        findings = list(
            (
                await session.execute(
                    select(TenderFinding).where(TenderFinding.tender_id == tender_id)
                )
            ).scalars()
        )
        others = list(
            (await session.execute(select(Tender).where(Tender.id != tender_id))).scalars()
        )
        library = Counter((await session.execute(select(RateLibraryItem.source))).scalars().all())

    # The BOQ: 40 items in five sections, each described in Arabic, then English.
    assert len(view.items) == 40
    assert len({item.section for item in view.items}) == 5
    assert all(_ARABIC.search(i.description) and " — " in i.description for i in view.items)

    # The rules find the planted flags, and nothing else.
    names = {bid.bid_id: bid.name for bid in view.bids}
    assert [bid.name for bid in view.bids] == [TENDER_FLAWED, TENDER_FRONT, TENDER_CLEAN]
    rule = [f for f in findings if f.source == "rule"]
    found = Counter(
        (
            f.kind,
            f.severity,
            names[f.bid_id] if f.bid_id else None,
            refs[f.boq_item_id] if f.boq_item_id else None,
        )
        for f in rule
    )
    assert found == RULE_FINDINGS
    outlier = next(f for f in rule if f.kind == "outlier_bidders")
    assert outlier.figures is not None and outlier.figures["deviation_pct"] == "70.00"
    unbalanced = next(f for f in rule if f.kind == "unbalanced")
    assert unbalanced.figures is not None and unbalanced.figures["pattern"] == "front_loaded"
    ratios = [float(s["ratio"]) for s in unbalanced.figures["sections"]]
    assert ratios[0] >= 1.35 and ratios[1] >= 1.35, ratios  # sections 1-2 at about x1.4
    assert 0.85 < ratios[2] < 1.25, ratios
    assert ratios[3] <= 0.82 and ratios[4] <= 0.82, ratios  # sections 4-5 at about x0.8

    # Benchmarks from history and market (no flag on any of them), and the library itself.
    benchmarked = Counter(i.benchmark.source for i in view.items if i.benchmark is not None)
    assert benchmarked == {"history": 6, "market": 10}
    assert library == {"market": 30, "history": 12}

    # Ruling R13: two items worded unlike their market entries get no benchmark until a person
    # confirms the match the clean bidder's analysis proposed. Confirming adds no flag.
    proposals = await tenders_api.list_match_proposals(tender_id, admin, status="proposed")
    assert sorted((p.boq_item.ref, p.library_item.description) for p in proposals) == sorted(
        PROPOSED_MATCHES.items()
    )
    unbenchmarked = {i.ref for i in view.items if i.benchmark is None}
    assert set(PROPOSED_MATCHES) <= unbenchmarked
    for proposal in proposals:
        await tenders_api.accept_match_proposal(proposal.id, admin)
    async with tenant_session(tenant_id) as session:
        after = await run_rules(session, tender_id)
        rule_after = list(
            (
                await session.execute(
                    select(TenderFinding).where(
                        TenderFinding.tender_id == tender_id, TenderFinding.source == "rule"
                    )
                )
            ).scalars()
        )
        statuses = Counter(
            (await session.execute(select(TenderMatchProposal.status))).scalars().all()
        )
    assert statuses == {"accepted": 2}
    confirmed = {i.ref: i.benchmark for i in after.items if i.ref in PROPOSED_MATCHES}
    assert all(b is not None and b.source == "market" for b in confirmed.values()), confirmed
    assert (
        Counter(
            (
                f.kind,
                f.severity,
                names[f.bid_id] if f.bid_id else None,
                refs[f.boq_item_id] if f.boq_item_id else None,
            )
            for f in rule_after
        )
        == RULE_FINDINGS
    )
    assert sorted(t.status for t in others) == ["awarded", "awarded"]

    # The scores: commercially the front-loaded bid is lowest; with the technical scores the
    # clean bidder ranks first and the front-loaded one second.
    by_name = {names[bid_id]: score for bid_id, score in view.scores.items()}
    assert by_name[TENDER_FRONT].commercial == 100
    assert all(score.technical is not None for score in by_name.values())
    assert {name: score.rank for name, score in by_name.items()} == {
        TENDER_CLEAN: 1,
        TENDER_FRONT: 2,
        TENDER_FLAWED: 3,
    }
    # The ranking check: priced at the median section totals, the front-loaded bid would fall
    # from second to third. Stored in the finding's figures, and the same on the screen.
    totals = {names[bid_id]: t for bid_id, t in view.totals.items()}
    rerank = unbalanced.figures["rerank"]
    assert {k: rerank[k] for k in ("rank_now", "rank_at_median", "changed")} == {
        "rank_now": 2,
        "rank_at_median": 3,
        "changed": True,
    }
    assert rerank["total_now"] == str(totals[TENDER_FRONT].corrected)
    assert Decimal(rerank["total_at_median"]) > totals[TENDER_FLAWED].corrected
    [(checked, check)] = view.ranking_checks.items()
    assert names[checked] == TENDER_FRONT and check.finding_id == unbalanced.id
    assert (check.rank_now, check.rank_at_median, check.changed) == (2, 3, True)
    assert str(check.total_at_median) == rerank["total_at_median"]

    # The scripted check and bid analyses: cited to the demo documents' pages.
    ai = [f for f in findings if f.source == "ai"]
    cited = Counter(
        (
            f.kind,
            f.severity,
            names[f.bid_id] if f.bid_id else None,
            f.citations[0]["document_title"],
            f.citations[0]["start_page"],
        )
        for f in ai
    )
    assert cited == AI_FINDINGS
    assert all(len(f.citations) == (2 if f.kind == "exposure" else 1) for f in ai)
    assert all(c["cited_text"] for f in ai for c in f.citations)

    # The recommendation, asked for as a person would: drafted from the stored figures only.
    ctx = WorkerContext(
        store=store,
        backends=SettingsBackends(),
        directory=DemoDirectory(),
        mailer=MemoryMailer(),
    )
    await tenders_api.run_recommendation(tender_id, admin)
    await in_process_drain(owner_engine, ctx, tenant_id)()
    recommendation = await tenders_api.get_recommendation(tender_id, admin)
    assert recommendation.run is not None and recommendation.run.status == "done"
    draft = recommendation.draft
    assert draft is not None
    figures: dict[str, Any] = draft.figures
    assert figures["bidders"][0]["bidder"] == TENDER_CLEAN
    [ranking_check] = figures["ranking_checks"]
    assert ranking_check == {
        "bidder": TENDER_FRONT,
        "rank_now": 2,
        "rank_at_median": 3,
        "changed": True,
        "total_now": rerank["total_now"],
        "total_at_median": rerank["total_at_median"],
    }
    assert draft.en.startswith("Demo draft") and f"We recommend {TENDER_CLEAN}" in draft.en
    assert f"نوصي بترسية المناقصة على {TENDER_CLEAN}" in draft.ar
    top = figures["bidders"][0]
    for text in (draft.en, draft.ar):
        for key in ("overall_score", "corrected_total", "commercial_score"):
            assert _bare(top[key]) in text, (key, text)
    given = {_bare(n) for n in _NUMBER.findall(figures_text(figures))}
    for text in (draft.en, draft.ar):
        assert {_bare(n) for n in _NUMBER.findall(text)} <= given, text


@pytest.mark.real_licence
@pytest.mark.usefixtures("demo_slot")
async def test_demo_tender_shows_the_deep_ai(owner_engine: AsyncEngine, store: ObjectStore) -> None:
    """A fresh demo tender has a clarification draft and an exposure finding for the front-loaded
    bid, notes on its outliers and a market-signals run with signals, all from the scripted
    backend (no tokens)."""
    report = await seed_demo(owner_engine, store)
    tenant_id, tender_id = report.tenant_id, report.tender_id
    assert tender_id is not None
    admin = CurrentUser(USERS.admin, tenant_id, "", ADMIN_ROLES)

    async with tenant_session(tenant_id) as session:
        front = next(
            b
            for b in (await tenders_api.get_levelling(tender_id, admin)).bids
            if b.name == TENDER_FRONT
        )
        findings = list(
            (
                await session.execute(
                    select(TenderFinding).where(TenderFinding.tender_id == tender_id)
                )
            ).scalars()
        )
        runs = list(
            (
                await session.execute(select(TenderAiRun).where(TenderAiRun.tender_id == tender_id))
            ).scalars()
        )
        signals = list((await session.execute(select(MarketSignal))).scalars())
        market = list((await session.execute(select(MarketSignalRun))).scalars())

    exposures = [f for f in findings if f.kind == "exposure"]
    assert [(f.bid_id, f.severity) for f in exposures] == [(front.bid_id, "high")]
    assert "VAT" in exposures[0].title and exposures[0].citations

    draft = await tenders_api.get_clarifications(front.bid_id, admin)
    assert draft.draft is not None and draft.draft.en and _ARABIC.search(draft.draft.ar)

    outliers = [f for f in findings if f.kind == "outlier_bidders" and f.status == "open"]
    assert outliers and all(f.ai_note and f.ai_note_citations for f in outliers)

    assert len(market) == 1 and market[0].status == "done"
    assert signals and all(s.url.startswith("https://example.com/") for s in signals)
    # Nothing the demo shows was paid for: the scripted backend answered every run.
    assert {r.model for r in runs} == {"scripted-demo"}


@pytest.mark.real_licence
@pytest.mark.usefixtures("demo_slot")
async def test_demo_tender_has_an_agent_conversation(
    owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    """The demo has one agent conversation of two turns: real tools ran (levelling, past rates,
    calculator), its figures are all backed, the second turn left a proposed risk check, and each
    answer has a second opinion (it agrees, then disagrees with a reason), at zero tokens."""
    report = await seed_demo(owner_engine, store)
    tenant_id, tender_id = report.tenant_id, report.tender_id
    assert tender_id is not None
    admin = CurrentUser(USERS.admin, tenant_id, "", ADMIN_ROLES)

    conversations = await agent_api.list_conversations(tender_id, admin)
    assert len(conversations) == 1
    detail = await agent_api.get_conversation(conversations[0].id, admin)
    assert [m.role for m in detail.messages] == ["user", "assistant", "user", "assistant"]
    first, second = (m for m in detail.messages if m.role == "assistant")

    for message in (first, second):
        assert message.status == "done"
        assert message.model == "scripted-demo"
        assert message.figure_flags == []
    steps = first.content["steps"]
    called = [c["name"] for s in steps for c in s.get("tool_calls", [])]
    assert called == ["get_levelling", "get_past_rates", "calculate"]
    results = [r for s in steps for r in s.get("tool_results", [])]
    assert len(results) == 3 and not any(r["is_error"] for r in results)
    assert first.content["recommends"] == "none"
    assert first.content["text"]

    assert [a.tool for a in detail.actions] == ["run_risk_check"]
    action = detail.actions[0]
    assert action.status == "proposed" and action.message_id == second.id

    assert [r.verdict for r in first.reviews] == ["agrees"]
    assert [r.verdict for r in second.reviews] == ["disagrees"]
    assert second.reviews[0].reasons

    async with tenant_session(tenant_id) as session:
        rows = list(
            (
                await session.execute(select(AgentMessage).where(AgentMessage.role == "assistant"))
            ).scalars()
        )
        reviews = list((await session.execute(select(AgentReview))).scalars())
    assert len(rows) == 2 and {r.model for r in rows} == {"scripted-demo"}
    assert {(r.input_tokens, r.output_tokens, r.usd_estimate) for r in rows} == {(0, 0, Decimal(0))}
    assert len(reviews) == 2 and {r.model for r in reviews} == {"scripted-demo"}
