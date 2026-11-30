"""Levelling: load a tender into the rules' dataclasses, run the checks, store the findings.

``run_rules`` replaces the tender's rule findings with what the checks find now. A finding is
matched to a stored one by its key ``(kind, bid_id, boq_item_id)``:

- a key found again is updated in place (severity, title, figures), and keeps its ``status``,
  ``decided_by`` and ``decided_at``;
- a new key is inserted, open;
- a stored key the checks no longer find is deleted if it is still open; a decided one
  (accepted or dismissed) is kept as it is.

AI findings (``source = 'ai'``) are never touched. ``levelling_view`` computes the screen's
numbers (rates, medians, benchmarks, totals, section indices, scores) with ``app.tenders.rules``
and reads the flags from the stored findings; it writes nothing.

The tender's active plugs (``app.tenders.plugs``) go into the rules as plain data: they add to
the normalised total, mark the missing-rate findings ``plugged``, and are shown beside the cell
(``LevellingItem.plugs``), never as the bid's rate. The scores rank on ``tender.rank_basis``.

An unbalanced finding's figures carry ``rerank`` (``rules.rerank_at_median``) as of the run. The
view's ``ranking_checks`` give the same check on the current scores, weight and basis, for each
bid with an unbalanced rule finding that is not dismissed.
"""

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel
from sqlalchemy import null, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.tenders import rules
from app.tenders.library import benchmark_for
from app.tenders.models import Bid, Bidder, BidPlug, BidRate, BoqItem, Tender, TenderFinding
from app.tenders.plugs import active_plugs, as_rules


class Flag(BaseModel):
    finding_id: uuid.UUID
    kind: str
    severity: str
    source: str
    status: str


class RateCell(BaseModel):
    rate: Decimal | None
    amount: Decimal | None
    corrected_amount: Decimal | None
    note: str | None


class PlugCell(BaseModel):
    """An active plug on a cell: the reviewer's rate (never the bid's), its basis and note,
    and its rate x quantity (what it adds to the normalised total)."""

    id: uuid.UUID
    rate: Decimal
    basis: str
    note: str | None
    amount: Decimal | None
    created_by: str
    created_at: datetime


class BenchmarkView(BaseModel):
    rate: Decimal
    source: str
    as_of: date | None
    library_item_id: uuid.UUID


class LevellingItem(BaseModel):
    id: uuid.UUID
    seq: int
    ref: str | None
    section: str | None
    description: str
    unit: str | None
    quantity: Decimal | None
    rates: dict[uuid.UUID, RateCell]
    median: Decimal | None
    benchmark: BenchmarkView | None
    flags: dict[uuid.UUID, list[Flag]]
    plugs: dict[uuid.UUID, PlugCell]


class BidColumn(BaseModel):
    bid_id: uuid.UUID
    bidder_id: uuid.UUID
    name: str
    technical_score: Decimal | None


class TotalsView(BaseModel):
    stated: Decimal | None
    computed: Decimal | None
    corrected: Decimal
    normalised: Decimal


class SectionView(BaseModel):
    section: str | None
    first_seq: int
    median: Decimal | None
    totals: dict[uuid.UUID, Decimal]
    index: dict[uuid.UUID, Decimal | None]


class ScoreView(BaseModel):
    """``commercial``, ``overall`` and ``rank`` on the tender's ``rank_basis``; the commercial
    score on each basis beside them."""

    commercial: Decimal | None
    technical: Decimal | None
    overall: Decimal | None
    rank: int | None
    commercial_corrected: Decimal | None
    commercial_normalised: Decimal | None


class RankingCheck(BaseModel):
    """``rules.rerank_at_median`` for one bid flagged unbalanced: its rank and total on the
    ranking's basis now, and if its sections were priced at the median section totals."""

    finding_id: uuid.UUID
    bidder_id: uuid.UUID | None
    rank_now: int | None
    rank_at_median: int | None
    changed: bool
    total_now: Decimal
    total_at_median: Decimal


class LevellingView(BaseModel):
    """Bids are keyed by bid id everywhere; ``bids`` names them, in the order bidders were
    added. ``bid_flags`` holds the findings on a whole bid (unbalanced); ``ranking_checks``,
    by bid id, whether an unbalanced bid's pricing decides the ranking."""

    tender_id: uuid.UUID
    currency: str
    commercial_weight: Decimal
    rank_basis: str
    bids: list[BidColumn]
    items: list[LevellingItem]
    totals: dict[uuid.UUID, TotalsView]
    sections: list[SectionView]
    scores: dict[uuid.UUID, ScoreView]
    bid_flags: dict[uuid.UUID, list[Flag]]
    ranking_checks: dict[uuid.UUID, RankingCheck]
    open_findings: int


@dataclass
class _Loaded:
    tender: Tender
    rows: list[BoqItem]
    columns: list[BidColumn]
    items: list[rules.Item]
    bids: list[rules.BidData]
    benchmarks: dict[uuid.UUID, rules.Benchmark | None]
    plug_rows: list[BidPlug]

    @property
    def plugs(self) -> dict[rules.PlugKey, rules.Plug]:
        return as_rules(self.plug_rows)

    @property
    def technical(self) -> dict[uuid.UUID, Decimal | None]:
        return {c.bid_id: c.technical_score for c in self.columns}

    @property
    def basis(self) -> rules.RankBasis:
        return "normalised" if self.tender.rank_basis == "normalised" else "corrected"


def json_safe(value: Any) -> Any:
    """Figures as JSON: decimals as strings (exact), ids and dates as strings."""
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [json_safe(v) for v in value]
    return value


async def _load(session: AsyncSession, tender: Tender) -> _Loaded:
    rows = list(
        (
            await session.execute(
                select(BoqItem).where(BoqItem.tender_id == tender.id).order_by(BoqItem.seq)
            )
        ).scalars()
    )
    bid_rows = (
        await session.execute(
            select(Bid, Bidder)
            .join(Bidder, (Bidder.tenant_id == Bid.tenant_id) & (Bidder.id == Bid.bidder_id))
            .where(Bid.tender_id == tender.id)
            .order_by(Bidder.created_at, Bidder.name, Bidder.id)
        )
    ).all()
    prices: dict[uuid.UUID, dict[uuid.UUID, rules.Price]] = {bid.id: {} for bid, _ in bid_rows}
    for rate in (
        await session.execute(select(BidRate).where(BidRate.tender_id == tender.id))
    ).scalars():
        if rate.bid_id in prices:
            prices[rate.bid_id][rate.boq_item_id] = rules.Price(
                rate=rate.rate, amount=rate.amount, note=rate.note
            )
    return _Loaded(
        tender=tender,
        rows=rows,
        columns=[
            BidColumn(
                bid_id=bid.id,
                bidder_id=bidder.id,
                name=bidder.name,
                technical_score=bidder.technical_score,
            )
            for bid, bidder in bid_rows
        ],
        items=[
            rules.Item(
                id=row.id,
                seq=row.seq,
                section=row.section,
                unit=row.unit,
                quantity=row.quantity,
                ref=row.ref,
                description=row.description,
            )
            for row in rows
        ],
        bids=[
            rules.BidData(
                id=bid.id,
                name=bidder.name,
                stated_total=bid.stated_total,
                prices=prices[bid.id],
                bidder_id=bidder.id,
            )
            for bid, bidder in bid_rows
        ],
        benchmarks=await benchmark_for(session, rows, currency=tender.currency),
        plug_rows=await active_plugs(session, tender.id),
    )


async def _store(session: AsyncSession, loaded: _Loaded, found: list[rules.RuleFinding]) -> None:
    tender = loaded.tender
    stored = list(
        (
            await session.execute(
                select(TenderFinding)
                .where(TenderFinding.tender_id == tender.id, TenderFinding.source == "rule")
                .order_by(TenderFinding.created_at, TenderFinding.id)
                # A dismissal (PATCH, which locks the finding) at the same moment waits for
                # this run, or this run for it: neither decision nor update is lost.
                .with_for_update()
            )
        ).scalars()
    )
    by_key: dict[tuple[str, uuid.UUID | None, uuid.UUID | None], TenderFinding] = {}
    for finding in stored:
        key = (finding.kind, finding.bid_id, finding.boq_item_id)
        if key in by_key:
            # Not expected (one finding per key), but keep a decided copy over an open one.
            kept = by_key[key]
            if kept.status == "open" and finding.status != "open":
                by_key[key] = finding
                await session.delete(kept)
            elif finding.status == "open":
                await session.delete(finding)
            continue
        by_key[key] = finding
    fresh = {f.key: f for f in found}
    for key, rule in fresh.items():
        figures = json_safe(rule.figures)
        existing = by_key.get(key)
        if existing is not None:
            if (existing.severity, existing.title, existing.figures) != (
                rule.severity,
                rule.title,
                figures,
            ):
                # The AI note explained the old numbers: it goes (a note on an unchanged
                # finding stays, as a decision does).
                existing.ai_note = None
                existing.ai_note_citations = null()
                existing.ai_note_at = None
            existing.severity = rule.severity
            existing.title = rule.title
            existing.figures = figures
            continue
        session.add(
            TenderFinding(
                tenant_id=tender.tenant_id,
                tender_id=tender.id,
                bid_id=rule.bid_id,
                boq_item_id=rule.boq_item_id,
                kind=rule.kind,
                severity=rule.severity,
                source="rule",
                title=rule.title,
                figures=figures,
            )
        )
    for key, finding in by_key.items():
        if key not in fresh and finding.status == "open":
            await session.delete(finding)
    await session.flush()


async def _view(session: AsyncSession, loaded: _Loaded) -> LevellingView:
    tender, items, bids = loaded.tender, loaded.items, loaded.bids
    findings = list(
        (
            await session.execute(
                select(TenderFinding)
                .where(TenderFinding.tender_id == tender.id)
                .order_by(TenderFinding.created_at, TenderFinding.id)
            )
        ).scalars()
    )
    item_flags: dict[uuid.UUID, dict[uuid.UUID, list[Flag]]] = {}
    bid_flags: dict[uuid.UUID, list[Flag]] = {}
    for f in findings:
        if f.bid_id is None:
            continue
        flag = Flag(
            finding_id=f.id, kind=f.kind, severity=f.severity, source=f.source, status=f.status
        )
        if f.boq_item_id is None:
            bid_flags.setdefault(f.bid_id, []).append(flag)
        else:
            item_flags.setdefault(f.boq_item_id, {}).setdefault(f.bid_id, []).append(flag)

    plugs = loaded.plugs
    plug_rows = {(p.bid_id, p.boq_item_id): p for p in loaded.plug_rows}
    medians = rules.item_medians(items, bids)
    totals = rules.totals(items, bids, plugs)
    scores = rules.scores(totals, loaded.technical, tender.commercial_weight, loaded.basis)
    unbalanced = {
        f.bid_id: f.id
        for f in findings
        if f.kind == "unbalanced"
        and f.source == "rule"
        and f.status != "dismissed"
        and f.bid_id is not None
    }
    reranked = rules.rerank_at_median(
        items, bids, unbalanced, loaded.technical, tender.commercial_weight, loaded.basis, plugs
    )
    level_items: list[LevellingItem] = []
    for row, item in zip(loaded.rows, items, strict=True):
        benchmark = loaded.benchmarks.get(item.id)
        cells: dict[uuid.UUID, RateCell] = {}
        for bid in bids:
            price = bid.prices.get(item.id)
            if price is None:
                continue
            corrected = rules.corrected_amount(item, price)
            cells[bid.id] = RateCell(
                rate=price.rate,
                amount=price.amount,
                corrected_amount=None if corrected is None else rules.money(corrected),
                note=price.note,
            )
        plugged: dict[uuid.UUID, PlugCell] = {}
        for bid in bids:
            row_plug = plug_rows.get((bid.id, item.id))
            if row_plug is None:
                continue
            amount = rules.plugged_amount(item, bid.prices.get(item.id), plugs[(bid.id, item.id)])
            plugged[bid.id] = PlugCell(
                id=row_plug.id,
                rate=row_plug.rate,
                basis=row_plug.basis,
                note=row_plug.note,
                amount=None if amount is None else rules.money(amount),
                created_by=row_plug.created_by,
                created_at=row_plug.created_at,
            )
        mid = medians[item.id]
        level_items.append(
            LevellingItem(
                id=row.id,
                seq=row.seq,
                ref=row.ref,
                section=row.section,
                description=row.description,
                unit=row.unit,
                quantity=row.quantity,
                rates=cells,
                median=None if mid is None else rules.money(mid),
                benchmark=None
                if benchmark is None
                else BenchmarkView(
                    rate=benchmark.rate,
                    source=benchmark.source,
                    as_of=benchmark.as_of,
                    library_item_id=benchmark.library_item_id,
                ),
                flags=item_flags.get(item.id, {}),
                plugs=plugged,
            )
        )
    return LevellingView(
        tender_id=tender.id,
        currency=tender.currency,
        commercial_weight=tender.commercial_weight,
        rank_basis=tender.rank_basis,
        bids=loaded.columns,
        items=level_items,
        totals={
            bid_id: TotalsView(
                stated=t.stated, computed=t.computed, corrected=t.corrected, normalised=t.normalised
            )
            for bid_id, t in totals.items()
        },
        sections=[
            SectionView(
                section=s.section,
                first_seq=s.first_seq,
                median=s.median,
                totals=s.totals,
                index=s.index,
            )
            for s in rules.section_index(items, bids)
        ],
        scores={
            bid_id: ScoreView(
                commercial=s.commercial,
                technical=s.technical,
                overall=s.overall,
                rank=s.rank,
                commercial_corrected=s.commercial_corrected,
                commercial_normalised=s.commercial_normalised,
            )
            for bid_id, s in scores.items()
        },
        bid_flags=bid_flags,
        ranking_checks={
            bid_id: RankingCheck.model_validate({**check, "finding_id": unbalanced[bid_id]})
            for bid_id, check in reranked.items()
        },
        open_findings=sum(1 for f in findings if f.status == "open"),
    )


async def _tender(session: AsyncSession, tender_id: uuid.UUID, *, lock: bool) -> Tender | None:
    statement = select(Tender).where(Tender.id == tender_id)
    if lock:
        statement = statement.with_for_update()
    return (await session.execute(statement)).scalar_one_or_none()


async def run_rules(session: AsyncSession, tender_id: uuid.UUID) -> LevellingView:
    """Run every rule on the tender and store the findings (see the module notes). The tender
    row is locked, so two runs on one tender happen one after the other. Raises ``LookupError``
    when the tender is not visible."""
    tender = await _tender(session, tender_id, lock=True)
    if tender is None:
        raise LookupError(tender_id)
    loaded = await _load(session, tender)
    found = rules.with_rerank(
        rules.check_all(loaded.items, loaded.bids, loaded.benchmarks, loaded.plugs),
        loaded.items,
        loaded.bids,
        loaded.technical,
        tender.commercial_weight,
        loaded.basis,
        loaded.plugs,
    )
    await _store(session, loaded, found)
    return await _view(session, loaded)


async def item_medians(session: AsyncSession, tender: Tender) -> dict[uuid.UUID, Decimal | None]:
    """Each item's median, from ``rules.item_medians`` over the prices the table is built from
    (the one path for a median: a median plug takes its rate from here)."""
    loaded = await _load(session, tender)
    return rules.item_medians(loaded.items, loaded.bids)


async def levelling_view(session: AsyncSession, tender_id: uuid.UUID) -> LevellingView:
    """The levelling table as of the last run's findings; writes nothing."""
    tender = await _tender(session, tender_id, lock=False)
    if tender is None:
        raise LookupError(tender_id)
    return await _view(session, await _load(session, tender))
