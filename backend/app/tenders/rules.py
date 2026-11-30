"""The levelling rules of spec §5.2: pure functions over plain dataclasses, no database.

``app.tenders.levelling`` loads a tender into these dataclasses, calls the checks, and stores
what they return. Every number the levelling screen shows (corrected amounts, medians,
deviations, section indices, totals, scores) is computed here, never by the model.

Money is ``Decimal`` throughout. Amounts and totals are rounded to 4 places (the database's
``numeric(18, 4)``); percentages, ratios and scores to 2 places, half up. Rounding happens on
the result only; thresholds are compared on the unrounded value.

The thresholds are exactly those of spec §5.2:

- missing_rate: a bid has no rate for an item whose quantity is above 0; medium when the rate
  is blank, low when it was given as text ("Included"), which is kept as ``note``;
- arithmetic: ``|quantity x rate - amount| > max(1, 0.5% of the amount)``; a negative rate or
  amount is a high arithmetic finding;
- outlier_bidders: an item with at least 3 rates; a rate more than 30% from the item's median
  is medium, more than 60% high;
- outlier_benchmark: a rate more than 25% from the confirmed benchmark (history or market,
  never an AI estimate) is medium, more than 50% high;
- unbalanced: per section, the bid's total over the median section total; the leading sections
  by ``seq`` above 1.25 and the trailing ones below 0.85 (front loaded), or the reverse (back
  loaded). It needs at least 3 bids with section totals. Medium. ``rerank_at_median`` then
  checks whether the bid's pricing decides the ranking: the bid's total with each section total
  replaced by the median section total, ranked again (``figures["rerank"]``).

Plugs (``app.tenders.plugs``) come in as plain data, by ``(bid_id, boq_item_id)``: a rate a
reviewer put in a bid's missing rate. A plug never counts as the bid's rate (medians, outliers
and the corrected total ignore it); it adds ``rate x quantity`` to the normalised total only,
and a missing-rate finding carries it in its figures as ``plugged``.

A finding's key is ``(kind, bid_id, boq_item_id)``; each check returns at most one finding per
key, so a rerun can keep a person's accept or dismiss decision.
"""

import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Final, Literal

Kind = Literal["missing_rate", "arithmetic", "outlier_bidders", "outlier_benchmark", "unbalanced"]
Severity = Literal["high", "medium", "low"]
BenchmarkSource = Literal["history", "market"]
RankBasis = Literal["corrected", "normalised"]

ARITHMETIC_MIN: Final = Decimal(1)
ARITHMETIC_SHARE: Final = Decimal("0.005")
BIDDER_MIN_RATES: Final = 3
BIDDER_MEDIUM_PCT: Final = Decimal(30)
BIDDER_HIGH_PCT: Final = Decimal(60)
BENCHMARK_MEDIUM_PCT: Final = Decimal(25)
BENCHMARK_HIGH_PCT: Final = Decimal(50)
UNBALANCED_HIGH: Final = Decimal("1.25")
UNBALANCED_LOW: Final = Decimal("0.85")
UNBALANCED_MIN_BIDS: Final = 3
DEFAULT_COMMERCIAL_WEIGHT: Final = Decimal(70)

_MONEY: Final = Decimal("0.0001")
_RATIO: Final = Decimal("0.01")
_HUNDRED: Final = Decimal(100)
_ZERO: Final = Decimal(0)


def money(value: Decimal) -> Decimal:
    return value.quantize(_MONEY, rounding=ROUND_HALF_UP)


def ratio(value: Decimal) -> Decimal:
    return value.quantize(_RATIO, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class Item:
    """A BOQ item. A lump sum has unit ``LS`` and quantity 1."""

    id: uuid.UUID
    seq: int
    section: str | None
    unit: str | None
    quantity: Decimal | None
    ref: str | None = None
    description: str = ""


@dataclass(frozen=True)
class Price:
    """A bid's price for one item. ``rate`` is None when the bidder left it out."""

    rate: Decimal | None
    amount: Decimal | None = None
    note: str | None = None


@dataclass(frozen=True)
class BidData:
    """A bid with its prices by BOQ item id, and its bidder's id when known."""

    id: uuid.UUID
    name: str
    stated_total: Decimal | None = None
    prices: Mapping[uuid.UUID, Price] = field(default_factory=dict)
    bidder_id: uuid.UUID | None = None


@dataclass(frozen=True)
class Benchmark:
    """An item's benchmark rate from the company rate library (history or market)."""

    rate: Decimal
    source: str
    as_of: date | None
    library_item_id: uuid.UUID


@dataclass(frozen=True)
class Plug:
    """A reviewer's rate for a bid's missing rate, and where it came from."""

    rate: Decimal
    basis: str


PlugKey = tuple[uuid.UUID, uuid.UUID]  # (bid_id, boq_item_id)


@dataclass(frozen=True)
class RuleFinding:
    kind: Kind
    severity: Severity
    bid_id: uuid.UUID | None
    boq_item_id: uuid.UUID | None
    title: str
    figures: dict[str, object]

    @property
    def key(self) -> tuple[str, uuid.UUID | None, uuid.UUID | None]:
        return (self.kind, self.bid_id, self.boq_item_id)


@dataclass(frozen=True)
class Totals:
    """``stated``: the bid's own grand total. ``computed``: the sum of its line amounts as
    written. ``corrected``: the sum of quantity x rate (the line amount where an item has no
    quantity); unpriced items count 0. ``normalised``: the corrected total plus each active
    plug's rate x quantity (equal to ``corrected`` when the bid has no plug)."""

    stated: Decimal | None
    computed: Decimal | None
    corrected: Decimal
    normalised: Decimal


@dataclass(frozen=True)
class Score:
    """``commercial``, ``overall`` and ``rank`` are on the ranking's basis; the commercial score
    on each basis is also given (``commercial_corrected``, ``commercial_normalised``)."""

    commercial: Decimal | None
    technical: Decimal | None
    overall: Decimal | None
    rank: int | None
    commercial_corrected: Decimal | None = None
    commercial_normalised: Decimal | None = None


@dataclass(frozen=True)
class SectionIndex:
    """One section: its first ``seq``, each bid's section total, the median of those totals,
    and each bid's total over the median (None when the median is 0)."""

    section: str | None
    first_seq: int
    totals: dict[uuid.UUID, Decimal]
    median: Decimal | None
    index: dict[uuid.UUID, Decimal | None]


def _label(item: Item) -> str:
    return item.ref or f"#{item.seq}"


def median(values: Iterable[Decimal]) -> Decimal | None:
    ordered = sorted(values)
    if not ordered:
        return None
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2


def corrected_amount(item: Item, price: Price | None) -> Decimal | None:
    """quantity x rate; the written amount when the item has no quantity; None if unpriced."""
    if price is None or price.rate is None:
        return None
    if item.quantity is None:
        return price.amount
    return item.quantity * price.rate


def _price(bid: BidData, item: Item) -> Price | None:
    return bid.prices.get(item.id)


def _missing(item: Item, price: Price | None) -> bool:
    """The rule's missing rate: a quantity above 0 and no rate (blank or given as text)."""
    if item.quantity is None or item.quantity <= 0:
        return False
    return price is None or price.rate is None


def missing_rates(
    items: Sequence[Item],
    bids: Sequence[BidData],
    plugs: Mapping[PlugKey, Plug] | None = None,
) -> list[RuleFinding]:
    """One finding per missing rate. While a plug is active its figures gain ``plugged``
    (rate and basis): the finding stays, the bid's rate is still missing."""
    plugs = plugs or {}
    found: list[RuleFinding] = []
    for bid in bids:
        for item in items:
            price = _price(bid, item)
            if not _missing(item, price):
                continue
            note = price.note if price is not None and price.note else None
            figures: dict[str, object] = {
                "quantity": item.quantity,
                "unit": item.unit,
                "note": note,
            }
            plugged = plugs.get((bid.id, item.id))
            if plugged is not None:
                figures["plugged"] = {"rate": plugged.rate, "basis": plugged.basis}
            found.append(
                RuleFinding(
                    kind="missing_rate",
                    # Ruling R5: a rate given as text ("Included", "مشمول") is low; blank medium.
                    severity="low" if note is not None else "medium",
                    bid_id=bid.id,
                    boq_item_id=item.id,
                    title=f"{bid.name}: no rate for item {_label(item)}",
                    figures=figures,
                )
            )
    return found


def arithmetic_tolerance(amount: Decimal) -> Decimal:
    """How far a written amount may be from quantity x rate: max(1, 0.5% of the amount)."""
    return max(ARITHMETIC_MIN, ARITHMETIC_SHARE * abs(amount))


def amount_is_off(quantity: Decimal | None, rate: Decimal | None, amount: Decimal | None) -> bool:
    """quantity x rate differs from the written amount by more than ``arithmetic_tolerance``;
    False when one of the three is missing. The arithmetic rule's test, also used to flag the
    rows of an AI extraction draft before a person confirms them."""
    if quantity is None or rate is None or amount is None:
        return False
    return abs(quantity * rate - amount) > arithmetic_tolerance(amount)


def arithmetic(items: Sequence[Item], bids: Sequence[BidData]) -> list[RuleFinding]:
    found: list[RuleFinding] = []
    for bid in bids:
        for item in items:
            price = _price(bid, item)
            if price is None or price.rate is None:
                continue
            negative = price.rate < 0 or (price.amount is not None and price.amount < 0)
            expected = item.quantity * price.rate if item.quantity is not None else None
            difference = (
                expected - price.amount
                if expected is not None and price.amount is not None
                else None
            )
            tolerance = arithmetic_tolerance(price.amount) if price.amount is not None else None
            wrong = amount_is_off(item.quantity, price.rate, price.amount)
            if not (negative or wrong):
                continue
            figures: dict[str, object] = {
                "quantity": item.quantity,
                "rate": price.rate,
                "amount": price.amount,
                "expected_amount": None if expected is None else money(expected),
                "difference": None if difference is None else money(difference),
                "tolerance": None if tolerance is None else money(tolerance),
            }
            title = (
                f"{bid.name}: negative price on item {_label(item)}"
                if negative
                else f"{bid.name}: amount on item {_label(item)} is not quantity x rate"
            )
            found.append(
                RuleFinding(
                    kind="arithmetic",
                    severity="high" if negative else "medium",
                    bid_id=bid.id,
                    boq_item_id=item.id,
                    title=title,
                    figures=figures,
                )
            )
    return found


def item_medians(items: Sequence[Item], bids: Sequence[BidData]) -> dict[uuid.UUID, Decimal | None]:
    """Each item's median rate over the bids that priced it."""
    result: dict[uuid.UUID, Decimal | None] = {}
    for item in items:
        rates = [p.rate for b in bids if (p := _price(b, item)) is not None and p.rate is not None]
        result[item.id] = median(rates)
    return result


def _deviation_pct(rate: Decimal, reference: Decimal) -> Decimal:
    return (rate - reference) / reference * _HUNDRED


def bidder_outliers(items: Sequence[Item], bids: Sequence[BidData]) -> list[RuleFinding]:
    found: list[RuleFinding] = []
    for item in items:
        rated = [
            (bid, price.rate)
            for bid in bids
            if (price := _price(bid, item)) is not None and price.rate is not None
        ]
        if len(rated) < BIDDER_MIN_RATES:
            continue
        mid = median(rate for _, rate in rated)
        if mid is None or mid <= 0:
            continue
        for bid, rate in rated:
            deviation = _deviation_pct(rate, mid)
            if abs(deviation) <= BIDDER_MEDIUM_PCT:
                continue
            direction = "above" if deviation > 0 else "below"
            found.append(
                RuleFinding(
                    kind="outlier_bidders",
                    severity="high" if abs(deviation) > BIDDER_HIGH_PCT else "medium",
                    bid_id=bid.id,
                    boq_item_id=item.id,
                    title=(
                        f"{bid.name}: rate for item {_label(item)} is "
                        f"{abs(ratio(deviation))}% {direction} the bidders' median"
                    ),
                    figures={
                        "rate": rate,
                        "median": money(mid),
                        "deviation_pct": ratio(deviation),
                        "n_rates": len(rated),
                    },
                )
            )
    return found


def benchmark_outliers(
    items: Sequence[Item],
    bids: Sequence[BidData],
    benchmarks: Mapping[uuid.UUID, Benchmark | None],
) -> list[RuleFinding]:
    """Rates against the confirmed benchmark. An AI estimate is never a benchmark, so it is
    ignored here even if one is passed in."""
    found: list[RuleFinding] = []
    for item in items:
        benchmark = benchmarks.get(item.id)
        if benchmark is None or benchmark.source not in ("history", "market"):
            continue
        if benchmark.rate <= 0:
            continue
        for bid in bids:
            price = _price(bid, item)
            if price is None or price.rate is None:
                continue
            deviation = _deviation_pct(price.rate, benchmark.rate)
            if abs(deviation) <= BENCHMARK_MEDIUM_PCT:
                continue
            direction = "above" if deviation > 0 else "below"
            found.append(
                RuleFinding(
                    kind="outlier_benchmark",
                    severity="high" if abs(deviation) > BENCHMARK_HIGH_PCT else "medium",
                    bid_id=bid.id,
                    boq_item_id=item.id,
                    title=(
                        f"{bid.name}: rate for item {_label(item)} is "
                        f"{abs(ratio(deviation))}% {direction} the {benchmark.source} benchmark"
                    ),
                    figures={
                        "rate": price.rate,
                        "benchmark": benchmark.rate,
                        "deviation_pct": ratio(deviation),
                        "source": benchmark.source,
                        "as_of": None if benchmark.as_of is None else benchmark.as_of.isoformat(),
                        "library_item_id": str(benchmark.library_item_id),
                    },
                )
            )
    return found


def _priced(bid: BidData, items: Sequence[Item]) -> bool:
    return any((p := _price(bid, i)) is not None and p.rate is not None for i in items)


def section_index(items: Sequence[Item], bids: Sequence[BidData]) -> list[SectionIndex]:
    """Per section, in BOQ order (by the section's first ``seq``): each priced bid's section
    total (corrected amounts), their median, and each bid's total over that median."""
    first_seq: dict[str | None, int] = {}
    members: dict[str | None, list[Item]] = {}
    for item in sorted(items, key=lambda i: i.seq):
        first_seq.setdefault(item.section, item.seq)
        members.setdefault(item.section, []).append(item)
    priced = [bid for bid in bids if _priced(bid, items)]
    result: list[SectionIndex] = []
    for section in sorted(first_seq, key=lambda s: first_seq[s]):
        totals = {
            bid.id: money(
                sum(
                    (corrected_amount(i, _price(bid, i)) or _ZERO for i in members[section]),
                    _ZERO,
                )
            )
            for bid in priced
        }
        mid = median(totals.values())
        index = {
            bid_id: (ratio(total / mid) if mid is not None and mid > 0 else None)
            for bid_id, total in totals.items()
        }
        result.append(
            SectionIndex(
                section=section,
                first_seq=first_seq[section],
                totals=totals,
                median=None if mid is None else money(mid),
                index=index,
            )
        )
    return result


def _leading(values: Sequence[Decimal | None], test: Callable[[Decimal], bool]) -> int:
    """How many values at the start pass ``test`` (a None stops the run)."""
    count = 0
    for value in values:
        if value is None or not test(value):
            break
        count += 1
    return count


def unbalanced(items: Sequence[Item], bids: Sequence[BidData]) -> list[RuleFinding]:
    sections = section_index(items, bids)
    priced = [bid for bid in bids if _priced(bid, items)]
    if len(priced) < UNBALANCED_MIN_BIDS or len(sections) < 2:
        return []
    found: list[RuleFinding] = []
    for bid in priced:
        # Unrounded ratios for the threshold; the rounded index for the figures.
        raw: list[Decimal | None] = [
            (s.totals[bid.id] / s.median if s.median is not None and s.median > 0 else None)
            for s in sections
        ]

        def high(v: Decimal) -> bool:
            return v > UNBALANCED_HIGH

        def low(v: Decimal) -> bool:
            return v < UNBALANCED_LOW

        pattern: str | None = None
        for name, front, back in (("front_loaded", high, low), ("back_loaded", low, high)):
            lead = _leading(raw, front)
            trail = _leading(list(reversed(raw)), back)
            if lead and trail and lead + trail <= len(raw):
                pattern = name
                break
        if pattern is None:
            continue
        found.append(
            RuleFinding(
                kind="unbalanced",
                severity="medium",
                bid_id=bid.id,
                boq_item_id=None,
                title=(
                    f"{bid.name}: bid looks "
                    f"{'front' if pattern == 'front_loaded' else 'back'} loaded"
                ),
                figures={
                    "pattern": pattern,
                    "high_above": UNBALANCED_HIGH,
                    "low_below": UNBALANCED_LOW,
                    "n_bids": len(priced),
                    "sections": [
                        {
                            "section": s.section,
                            "total": s.totals[bid.id],
                            "median": s.median,
                            "ratio": s.index[bid.id],
                        }
                        for s in sections
                    ],
                },
            )
        )
    return found


def check_all(
    items: Sequence[Item],
    bids: Sequence[BidData],
    benchmarks: Mapping[uuid.UUID, Benchmark | None],
    plugs: Mapping[PlugKey, Plug] | None = None,
) -> list[RuleFinding]:
    return [
        *missing_rates(items, bids, plugs),
        *arithmetic(items, bids),
        *bidder_outliers(items, bids),
        *benchmark_outliers(items, bids, benchmarks),
        *unbalanced(items, bids),
    ]


def plugged_amount(item: Item, price: Price | None, plug: Plug | None) -> Decimal | None:
    """A plug's rate x quantity, when the item's rate is missing (else None: never counted)."""
    if plug is None or not _missing(item, price):
        return None
    assert item.quantity is not None
    return item.quantity * plug.rate


def totals(
    items: Sequence[Item],
    bids: Sequence[BidData],
    plugs: Mapping[PlugKey, Plug] | None = None,
) -> dict[uuid.UUID, Totals]:
    plugs = plugs or {}
    result: dict[uuid.UUID, Totals] = {}
    for bid in bids:
        amounts = [p.amount for i in items if (p := _price(bid, i)) is not None]
        computed = (
            money(sum((a for a in amounts if a is not None), _ZERO))
            if any(a is not None for a in amounts)
            else None
        )
        corrected = sum((corrected_amount(i, _price(bid, i)) or _ZERO for i in items), _ZERO)
        added = sum(
            (plugged_amount(i, _price(bid, i), plugs.get((bid.id, i.id))) or _ZERO for i in items),
            _ZERO,
        )
        result[bid.id] = Totals(
            stated=bid.stated_total,
            computed=computed,
            corrected=money(corrected),
            normalised=money(corrected + added),
        )
    return result


def _commercial(totals: Mapping[uuid.UUID, Totals], basis: RankBasis) -> dict[uuid.UUID, Decimal]:
    """100 x the lowest positive total / each bid's total, on one basis (unrounded)."""
    values = {
        b: (t.normalised if basis == "normalised" else t.corrected) for b, t in totals.items()
    }
    positive = [v for v in values.values() if v > 0]
    if not positive:
        return {}
    lowest = min(positive)
    return {b: _HUNDRED * lowest / v for b, v in values.items() if v > 0}


def scores(
    totals: Mapping[uuid.UUID, Totals],
    technical: Mapping[uuid.UUID, Decimal | None],
    weight: Decimal = DEFAULT_COMMERCIAL_WEIGHT,
    basis: RankBasis = "corrected",
) -> dict[uuid.UUID, Score]:
    """Commercial = 100 x lowest total / this bid's total (None for a bid with no positive
    total), on ``basis``: the corrected total (the default) or the normalised one. Overall =
    commercial x w + technical x (1 - w), with ``weight`` the commercial percent; None until
    the technical score is entered.

    Rank (ruling R6): by commercial score until every priced bid (one with a commercial score)
    has a technical score, then by overall score. A bid with no total on the basis has rank
    None. Ties share a rank (1, 1, 3)."""
    share = weight / _HUNDRED
    by_basis: dict[RankBasis, dict[uuid.UUID, Decimal]] = {
        "corrected": _commercial(totals, "corrected"),
        "normalised": _commercial(totals, "normalised"),
    }
    raw: dict[uuid.UUID, tuple[Decimal | None, Decimal | None, Decimal | None]] = {}
    for bid_id in totals:
        commercial = by_basis[basis].get(bid_id)
        tech = technical.get(bid_id)
        overall = (
            commercial * share + tech * (1 - share)
            if commercial is not None and tech is not None
            else None
        )
        raw[bid_id] = (commercial, tech, overall)

    priced = [b for b, (commercial, _, _) in raw.items() if commercial is not None]
    by_overall = bool(priced) and all(raw[b][2] is not None for b in priced)

    def order(bid_id: uuid.UUID) -> Decimal:
        commercial, _, overall = raw[bid_id]
        value = overall if by_overall else commercial
        assert value is not None
        return -ratio(value)

    ranked = sorted(priced, key=order)
    rank: dict[uuid.UUID, int] = {}
    for position, bid_id in enumerate(ranked, start=1):
        previous = ranked[position - 2] if position > 1 else None
        rank[bid_id] = (
            rank[previous]
            if previous is not None and order(previous) == order(bid_id)
            else position
        )

    def rounded(value: Decimal | None) -> Decimal | None:
        return None if value is None else ratio(value)

    return {
        bid_id: Score(
            commercial=rounded(commercial),
            technical=tech,
            overall=rounded(overall),
            rank=rank.get(bid_id),
            commercial_corrected=rounded(by_basis["corrected"].get(bid_id)),
            commercial_normalised=rounded(by_basis["normalised"].get(bid_id)),
        )
        for bid_id, (commercial, tech, overall) in raw.items()
    }


def rerank_at_median(
    items: Sequence[Item],
    bids: Sequence[BidData],
    flagged: Iterable[uuid.UUID],
    technical: Mapping[uuid.UUID, Decimal | None],
    weight: Decimal = DEFAULT_COMMERCIAL_WEIGHT,
    basis: RankBasis = "corrected",
    plugs: Mapping[PlugKey, Plug] | None = None,
) -> dict[uuid.UUID, dict[str, object]]:
    """For each bid in ``flagged`` (the bids flagged ``unbalanced``): its total on ``basis`` with
    each of its section totals replaced by the median section total (``section_index``), and the
    rank it would then have, scored by ``scores`` with the same technical scores, weight and
    basis and only that bid's total changed. By bid id: ``bidder_id``, ``rank_now``,
    ``rank_at_median``, ``changed`` (the two ranks differ), ``total_now`` and
    ``total_at_median``.

    A re-priced section is the median section total and nothing else: the bid's plugs on items
    in it are not added again. So the normalised total at median is the corrected total at
    median plus only the bid's plugs on items in sections that kept the bid's own total (a
    section with no median, or one the bid has no total in). Other bids' plugs stay as they
    are."""
    plugs = plugs or {}
    sections = section_index(items, bids)
    now = totals(items, bids, plugs)
    ranked_now = scores(now, technical, weight, basis)
    by_id = {bid.id: bid for bid in bids}
    result: dict[uuid.UUID, dict[str, object]] = {}
    for bid_id in flagged:
        bid = by_id.get(bid_id)
        if bid is None or bid_id in result:
            continue
        repriced = [s for s in sections if s.median is not None and bid_id in s.totals]
        shift = sum((s.median - s.totals[bid_id] for s in repriced if s.median is not None), _ZERO)
        at_median = {s.section for s in repriced}
        kept_plugs = sum(
            (
                plugged_amount(i, _price(bid, i), plugs.get((bid_id, i.id))) or _ZERO
                for i in items
                if i.section not in at_median
            ),
            _ZERO,
        )
        own = now[bid_id]
        corrected = money(own.corrected + shift)
        moved = replace(own, corrected=corrected, normalised=money(corrected + kept_plugs))
        ranked = scores({**now, bid_id: moved}, technical, weight, basis)
        rank_now, rank_at_median = ranked_now[bid_id].rank, ranked[bid_id].rank
        result[bid_id] = {
            "bidder_id": bid.bidder_id,
            "rank_now": rank_now,
            "rank_at_median": rank_at_median,
            "changed": rank_now != rank_at_median,
            "total_now": own.normalised if basis == "normalised" else own.corrected,
            "total_at_median": moved.normalised if basis == "normalised" else moved.corrected,
        }
    return result


def with_rerank(
    found: Sequence[RuleFinding],
    items: Sequence[Item],
    bids: Sequence[BidData],
    technical: Mapping[uuid.UUID, Decimal | None],
    weight: Decimal = DEFAULT_COMMERCIAL_WEIGHT,
    basis: RankBasis = "corrected",
    plugs: Mapping[PlugKey, Plug] | None = None,
) -> list[RuleFinding]:
    """``found`` with each unbalanced finding's figures given ``rerank`` (``rerank_at_median``),
    whether the ranking would change or not."""
    flagged = [f.bid_id for f in found if f.kind == "unbalanced" and f.bid_id is not None]
    if not flagged:
        return list(found)
    reranked = rerank_at_median(items, bids, flagged, technical, weight, basis, plugs)
    return [
        replace(f, figures={**f.figures, "rerank": reranked[f.bid_id]})
        if f.kind == "unbalanced" and f.bid_id in reranked
        else f
        for f in found
    ]
