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

import re
import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.tenders.levelling import LevellingItem, LevellingView, levelling_view
from app.tenders.models import MarketSignal, MarketSignalRun, TenderFinding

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
    title: str | None = None
    cited_text: str | None = None


def _clean(text: str | None) -> str:
    """One line, without the block delimiters."""
    if not text:
        return ""
    text = " ".join(text.split())
    while BLOCK_OPEN in text or BLOCK_CLOSE in text:
        text = " ".join(text.replace(BLOCK_OPEN, "").replace(BLOCK_CLOSE, "").split())
    return text


def _num(value: Decimal | None) -> str:
    """A number as plain digits (never scientific notation)."""
    return "-" if value is None else format(value, "f")


_NUMERIC = re.compile(r"-?\d+(\.\d+)?")


def _split_figures(
    figures: dict[str, object] | None, prefix: str = ""
) -> tuple[list[str], list[str]]:
    """Figures as (numbers, texts): ``key=value`` for numbers, ``key: text`` for any other string.
    Texts may come from a bidder, so the caller puts them inside the data block."""
    numbers: list[str] = []
    texts: list[str] = []
    for key, value in sorted((figures or {}).items()):
        name = f"{prefix}{key}"
        if value is None:
            continue
        if isinstance(value, dict):
            n, t = _split_figures(value, f"{name}.")
            numbers += n
            texts += t
        elif isinstance(value, Decimal):
            numbers.append(f"{name}={format(value, 'f')}")
        elif isinstance(value, bool | int | float):
            numbers.append(f"{name}={value}")
        elif isinstance(value, str) and _NUMERIC.fullmatch(value):
            numbers.append(f"{name}={value}")
        else:
            texts.append(f"{name}: {_clean(str(value))}")
    return numbers, texts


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
            f"{_num(totals.corrected)} | {_num(totals.normalised)} | {_num(score.commercial)} | "
            f"{_num(score.technical)} | {_num(score.overall)} | {rank}"
        )
    if bid_id is not None and view.totals:
        lowest = min(view.totals.values(), key=lambda t: t.corrected).corrected
        lines.append(f"lowest corrected total of all {len(view.totals)} bids: {_num(lowest)}")

    flagged = _flagged(view, in_scope)
    shown_items = flagged[:MAX_ITEMS]
    lines += ["", "FLAGGED ITEMS (quantity | median rate | benchmark rate and source)"]
    for item in shown_items:
        bench = "-" if item.benchmark is None else f"{item.benchmark.rate} {item.benchmark.source}"
        lines.append(f"I{item.seq}: {_num(item.quantity)} | {_num(item.median)} | {bench}")
    if len(flagged) > MAX_ITEMS:
        lines.append(f"({len(flagged) - MAX_ITEMS} more not shown)")

    lines += ["", "OPEN FINDINGS (kind | severity | bidder | item | figures)"]
    seq_of = {i.id: i.seq for i in view.items}
    for fid, f in in_scope:
        figures = ", ".join(_split_figures(f.figures)[0])
        who = bidder_ids.get(f.bid_id, "-") if f.bid_id else "-"
        what = f"I{seq_of[f.boq_item_id]}" if f.boq_item_id in seq_of else "-"
        lines.append(f"{fid}: {f.kind} | {f.severity} | {who} | {what} | {figures or '-'}")

    lines += ["", "MARKET SIGNALS (web source, not a bid or library figure; text in the block)"]
    for n, s in enumerate(signals, 1):
        lines.append(f"web source W{n}: retrieved {s.retrieved_at.date().isoformat()}")

    lines += ["", BLOCK_OPEN]
    for col in shown_bids:
        lines.append(f"{bidder_ids[col.bid_id]}: {_clean(col.name)}")
    for item in shown_items:
        unit = _clean(item.unit)
        lines.append(
            f"I{item.seq}: {_clean(item.description)}" + (f" [unit: {unit}]" if unit else "")
        )
    for fid, f in in_scope:
        detail = _clean(f.detail)
        lines.append(f"{fid}: {_clean(f.title)}" + (f" - {detail}" if detail else ""))
        lines += [f"{fid} {text}" for text in _split_figures(f.figures)[1]]
    for n, s in enumerate(signals, 1):
        parts = [s.material, s.price_text, s.url, s.title, s.cited_text]
        lines.append(f"W{n}: " + " | ".join(_clean(p) for p in parts if p))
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
    session: AsyncSession,
    tender_id: uuid.UUID,
    *,
    bid_id: uuid.UUID | None = None,
    findings: list[FactFinding] | None = None,
) -> str:
    """Load the tender's view, open findings and market signals, and render the sheet. A caller
    that maps the sheet's ``F<n>`` ids back (``finding_ids``) passes the ``findings`` it
    mapped, so the sheet and the map are one list."""
    view = await levelling_view(session, tender_id)
    if findings is None:
        findings = await open_findings(session, tender_id)
    signals = [
        FactSignal(r.material, r.price_text, r.url, r.retrieved_at)
        for r in await latest_signals(session)
    ]
    return render_facts(view, findings, signals, bid_id=bid_id)


async def latest_signals(session: AsyncSession, limit: int = MAX_SIGNALS) -> list[MarketSignal]:
    """The signals of the latest market-signals run that finished (newest first), as the rate
    library shows them; none when no run has finished."""
    latest_done = (
        select(MarketSignalRun.id)
        .where(MarketSignalRun.status == "done")
        .order_by(MarketSignalRun.created_at.desc(), MarketSignalRun.id.desc())
        .limit(1)
        .scalar_subquery()
    )
    rows = await session.execute(
        select(MarketSignal)
        .where(MarketSignal.run_id == latest_done)
        .order_by(MarketSignal.retrieved_at.desc(), MarketSignal.id)
        .limit(limit)
    )
    return list(rows.scalars())
