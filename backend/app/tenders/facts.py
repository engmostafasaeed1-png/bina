"""The facts sheet: the only source of numbers for every tender AI job.

``render_facts`` is pure: plain dataclasses and the levelling view in, text out. It computes
nothing; every figure is copied from the view, the stored findings or the market signals.
``tender_facts`` loads those and calls it; ``finding_ids`` maps the sheet's ``F<n>`` ids back to
finding ids.

Stable ids: ``B<n>`` is the n-th bidder (the view's bid order), ``F<n>`` the n-th open finding
(in the order given), ``I<seq>`` a BOQ item. They are numbered over the whole tender, so a sheet
scoped to one bid uses the same ids as the full one.

Bidder-written text (bidder names, finding titles and detail, item descriptions) appears only
inside one delimited block, from the line ``<<<BIDDER TEXT`` to the line ``BIDDER TEXT>>>``; the
figures above it refer to that text by id. A prompt tells the model the block is data (see
``DATA_GUARD`` in ``app.tenders.prompts``). The delimiters are removed from the text itself, so
it cannot close the block early. The sheet does not carry the guard.

Scoped to a bid (``bid_id``), the sheet shows that bid's totals, scores and findings, and
tender-level findings, but still the medians, benchmarks and the lowest corrected total of all
bids for comparison.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.tenders.levelling import LevellingItem, LevellingView, levelling_view
from app.tenders.models import MarketSignal, TenderFinding

BLOCK_OPEN = "<<<BIDDER TEXT"
BLOCK_CLOSE = "BIDDER TEXT>>>"
MAX_ITEMS = 300
MAX_SIGNALS = 50


@dataclass(frozen=True)
class FactFinding:
    id: uuid.UUID
    kind: str
    severity: str
    title: str
    detail: str | None
    bid_id: uuid.UUID | None
    boq_item_id: uuid.UUID | None
    figures: dict[str, object] | None


@dataclass(frozen=True)
class FactSignal:
    material: str
    price_text: str
    url: str
    retrieved_at: datetime


def _clean(text: str | None) -> str:
    """One line, without the block delimiters."""
    if not text:
        return ""
    for token in (BLOCK_OPEN, BLOCK_CLOSE):
        text = text.replace(token, "")
    return " ".join(text.split())


def _num(value: Decimal | None) -> str:
    return "-" if value is None else str(value)


def finding_ids(findings: list[FactFinding]) -> dict[str, uuid.UUID]:
    """``F<n>`` to finding id, in the order given."""
    return {f"F{n}": f.id for n, f in enumerate(findings, 1)}


def _flagged(view: LevellingView, findings: list[tuple[str, FactFinding]]) -> list[LevellingItem]:
    wanted = {f.boq_item_id for _, f in findings if f.boq_item_id is not None}
    return [i for i in view.items if i.id in wanted]


def render_facts(
    view: LevellingView,
    findings: list[FactFinding],
    signals: list[FactSignal],
    *,
    bid_id: uuid.UUID | None = None,
) -> str:
    """The sheet as text. ``findings`` are the open ones, in a stable order."""
    bidder_ids = {c.bid_id: f"B{n}" for n, c in enumerate(view.bids, 1)}
    numbered = [(f"F{n}", f) for n, f in enumerate(findings, 1)]
    in_scope = [(fid, f) for fid, f in numbered if bid_id is None or f.bid_id in (None, bid_id)]
    shown_bids = [c for c in view.bids if bid_id is None or c.bid_id == bid_id]

    lines = [
        "FACTS",
        f"currency: {view.currency}",
        f"ranking basis: {view.rank_basis}; commercial weight: {view.commercial_weight}",
    ]
    if bid_id is not None:
        lines.append(f"scope: bid {bidder_ids.get(bid_id, '?')} only")

    lines += [
        "",
        "BIDDERS (stated | computed | corrected | normalised | commercial | technical | "
        "overall | rank)",
    ]
    for col in shown_bids:
        totals, score = view.totals[col.bid_id], view.scores[col.bid_id]
        rank = "-" if score.rank is None else score.rank
        lines.append(
            f"{bidder_ids[col.bid_id]}: {_num(totals.stated)} | {_num(totals.computed)} | "
            f"{totals.corrected} | {totals.normalised} | {_num(score.commercial)} | "
            f"{_num(score.technical)} | {_num(score.overall)} | {rank}"
        )
    if bid_id is not None and view.totals:
        lowest = min(view.totals.values(), key=lambda t: t.corrected).corrected
        lines.append(f"lowest corrected total of all {len(view.totals)} bids: {lowest}")

    flagged = _flagged(view, in_scope)
    shown_items = flagged[:MAX_ITEMS]
    lines += ["", "FLAGGED ITEMS (unit | quantity | median rate | benchmark rate and source)"]
    for item in shown_items:
        bench = "-" if item.benchmark is None else f"{item.benchmark.rate} {item.benchmark.source}"
        lines.append(
            f"I{item.seq}: {item.unit or '-'} | {_num(item.quantity)} | "
            f"{_num(item.median)} | {bench}"
        )
    if len(flagged) > MAX_ITEMS:
        lines.append(f"({len(flagged) - MAX_ITEMS} more not shown)")

    lines += ["", "OPEN FINDINGS (kind | severity | bidder | item | figures)"]
    seq_of = {i.id: i.seq for i in view.items}
    for fid, f in in_scope:
        figures = ", ".join(f"{k}={v}" for k, v in sorted((f.figures or {}).items()))
        who = bidder_ids.get(f.bid_id, "-") if f.bid_id else "-"
        what = f"I{seq_of[f.boq_item_id]}" if f.boq_item_id in seq_of else "-"
        lines.append(f"{fid}: {f.kind} | {f.severity} | {who} | {what} | {figures or '-'}")

    lines += ["", "MARKET SIGNALS (web source, not a bid or library figure)"]
    for s in signals:
        lines.append(
            f"web source: {_clean(s.material)} | {_clean(s.price_text)} | "
            f"{_clean(s.url)} | {s.retrieved_at.date().isoformat()}"
        )

    lines += ["", BLOCK_OPEN]
    for col in shown_bids:
        lines.append(f"{bidder_ids[col.bid_id]}: {_clean(col.name)}")
    for item in shown_items:
        lines.append(f"I{item.seq}: {_clean(item.description)}")
    for fid, f in in_scope:
        detail = _clean(f.detail)
        lines.append(f"{fid}: {_clean(f.title)}" + (f" - {detail}" if detail else ""))
    lines.append(BLOCK_CLOSE)
    return "\n".join(lines) + "\n"


def _fact(row: TenderFinding) -> FactFinding:
    return FactFinding(
        id=row.id,
        kind=row.kind,
        severity=row.severity,
        title=row.title,
        detail=row.detail,
        bid_id=row.bid_id,
        boq_item_id=row.boq_item_id,
        figures=row.figures,
    )


async def open_findings(session: AsyncSession, tender_id: uuid.UUID) -> list[FactFinding]:
    """The tender's open findings in a stable order (creation, then id)."""
    rows = await session.execute(
        select(TenderFinding)
        .where(TenderFinding.tender_id == tender_id, TenderFinding.status == "open")
        .order_by(TenderFinding.created_at, TenderFinding.id)
    )
    return [_fact(r) for r in rows.scalars()]


async def tender_facts(
    session: AsyncSession, tender_id: uuid.UUID, *, bid_id: uuid.UUID | None = None
) -> str:
    """Load the tender's view, open findings and market signals, and render the sheet."""
    view = await levelling_view(session, tender_id)
    findings = await open_findings(session, tender_id)
    rows = await session.execute(
        select(MarketSignal)
        .order_by(MarketSignal.retrieved_at.desc(), MarketSignal.id)
        .limit(MAX_SIGNALS)
    )
    signals = [FactSignal(r.material, r.price_text, r.url, r.retrieved_at) for r in rows.scalars()]
    return render_facts(view, findings, signals, bid_id=bid_id)
