"""The levelling rules (spec §5.2): pure functions, no database."""

import json
import re
import uuid
from dataclasses import replace
from datetime import date
from decimal import Decimal as D
from pathlib import Path

import pytest

from app.tenders import rules
from app.tenders.rules import Benchmark, BidData, Item, Price


def item(seq: int = 1, quantity: str | None = "10", section: str | None = "A", **kw: str) -> Item:
    return Item(
        id=uuid.uuid4(),
        seq=seq,
        section=section,
        unit=kw.get("unit", "m3"),
        quantity=None if quantity is None else D(quantity),
        ref=kw.get("ref", f"{seq}"),
    )


def bid(name: str, prices: dict[uuid.UUID, Price], stated: str | None = None) -> BidData:
    return BidData(
        id=uuid.uuid4(),
        name=name,
        stated_total=None if stated is None else D(stated),
        prices=prices,
    )


def priced(rate: str | None, amount: str | None = None) -> Price:
    return Price(
        rate=None if rate is None else D(rate), amount=None if amount is None else D(amount)
    )


def test_arithmetic_tolerance_is_max_of_1_or_half_percent() -> None:
    small = item(1, "10")  # 10 x 10 = 100: the tolerance is the 1, not 0.5% of ~100
    large = item(2, "1000")  # 1000 x 100 = 100000: the tolerance is 0.5% of the amount
    bids = [
        bid("inside 1", {small.id: priced("10", "101"), large.id: priced("100", "100400")}),
        bid("outside", {small.id: priced("10", "101.5"), large.id: priced("100", "100600")}),
    ]

    found = rules.arithmetic([small, large], bids)

    assert [(f.bid_id, f.boq_item_id, f.severity) for f in found] == [
        (bids[1].id, small.id, "medium"),
        (bids[1].id, large.id, "medium"),
    ]
    assert found[0].figures == {
        "quantity": D("10"),
        "rate": D("10"),
        "amount": D("101.5"),
        "expected_amount": D("100.0000"),
        "difference": D("-1.5000"),
        "tolerance": D("1.0000"),
    }
    assert found[1].figures["tolerance"] == D("503.0000")
    assert found[1].figures["difference"] == D("-600.0000")
    # The corrected total uses quantity x rate, not the written amount.
    assert rules.totals([small, large], bids)[bids[1].id] == rules.Totals(
        stated=None,
        computed=D("100701.5000"),
        corrected=D("100100.0000"),
        normalised=D("100100.0000"),
    )


def test_negative_rate_is_high_arithmetic() -> None:
    line = item(1, "5")
    bids = [bid("Minus", {line.id: priced("-20", "-100")})]

    [finding] = rules.arithmetic([line], bids)

    assert (finding.kind, finding.severity, finding.boq_item_id) == ("arithmetic", "high", line.id)
    assert finding.figures["rate"] == D("-20")
    assert finding.figures["difference"] == D("0.0000")  # the sum is right; the sign is not


def test_bidder_outlier_needs_three_rates_and_grades_30_and_60_percent() -> None:
    line = item(1)
    two = [bid("A", {line.id: priced("100")}), bid("B", {line.id: priced("500")})]
    assert rules.bidder_outliers([line], two) == []  # 2 rates: no median to judge by

    def graded(rate: str) -> list[tuple[str, dict[str, object]]]:
        bids = [
            bid("A", {line.id: priced("100")}),
            bid("B", {line.id: priced("100")}),
            bid("X", {line.id: priced(rate)}),
        ]
        return [(f.severity, f.figures) for f in rules.bidder_outliers([line], bids)]

    assert graded("130") == []  # exactly 30%: not more than 30%
    assert graded("70") == []
    assert graded("131") == [
        (
            "medium",
            {"rate": D("131"), "median": D("100.0000"), "deviation_pct": D("31.00"), "n_rates": 3},
        )
    ]
    assert [s for s, _ in graded("160")] == ["medium"]  # exactly 60%: still medium
    assert [s for s, _ in graded("161")] == ["high"]
    assert [s for s, _ in graded("69")] == ["medium"]
    assert graded("39")[0][1]["deviation_pct"] == D("-61.00")
    assert [s for s, _ in graded("39")] == ["high"]
    # An unpriced bid is not a rate.
    unpriced = [
        bid("A", {line.id: priced("100")}),
        bid("B", {line.id: priced("100")}),
        bid("C", {line.id: priced(None)}),
    ]
    assert rules.bidder_outliers([line], unpriced) == []


def test_benchmark_outlier_ignores_ai_estimates() -> None:
    line = item(1)
    bids = [
        bid("Near", {line.id: priced("125")}),
        bid("Medium", {line.id: priced("126")}),
        bid("High", {line.id: priced("151")}),
        bid("Below", {line.id: priced("74")}),
    ]
    library_id = uuid.uuid4()

    def benchmark(source: str) -> dict[uuid.UUID, Benchmark | None]:
        return {line.id: Benchmark(D("100"), source, date(2026, 6, 1), library_id)}

    assert rules.benchmark_outliers([line], bids, benchmark("ai_estimate")) == []
    assert rules.benchmark_outliers([line], bids, {line.id: None}) == []
    found = rules.benchmark_outliers([line], bids, benchmark("market"))
    assert [(f.bid_id, f.severity) for f in found] == [
        (bids[1].id, "medium"),
        (bids[2].id, "high"),
        (bids[3].id, "medium"),
    ]
    assert found[1].figures == {
        "rate": D("151"),
        "benchmark": D("100"),
        "deviation_pct": D("51.00"),
        "source": "market",
        "as_of": "2026-06-01",
        "library_item_id": str(library_id),
    }


def test_unbalanced_front_loaded_bid_is_flagged() -> None:
    # Three sections in BOQ order, one item each, quantity 1.
    a, b, c = item(1, "1", "Substructure"), item(2, "1", "Frame"), item(3, "1", "Finishes")

    def even(name: str) -> BidData:
        return bid(name, {a.id: priced("100"), b.id: priced("100"), c.id: priced("100")})

    front = bid("Front", {a.id: priced("200"), b.id: priced("100"), c.id: priced("50")})
    back = bid("Back", {a.id: priced("50"), b.id: priced("100"), c.id: priced("200")})
    bids = [even("A"), even("B"), even("C"), front, back]

    found = rules.unbalanced([a, b, c], bids)

    assert [(f.bid_id, f.figures["pattern"], f.severity) for f in found] == [
        (front.id, "front_loaded", "medium"),
        (back.id, "back_loaded", "medium"),
    ]
    assert found[0].boq_item_id is None
    assert found[0].figures["sections"] == [
        {
            "section": "Substructure",
            "total": D("200.0000"),
            "median": D("100.0000"),
            "ratio": D("2.00"),
        },
        {"section": "Frame", "total": D("100.0000"), "median": D("100.0000"), "ratio": D("1.00")},
        {"section": "Finishes", "total": D("50.0000"), "median": D("100.0000"), "ratio": D("0.50")},
    ]
    # Below 3 priced bids there is no median section total to compare against.
    assert rules.unbalanced([a, b, c], [even("A"), front]) == []
    # A mild tilt (1.2 / 0.9) is not unbalanced.
    mild = bid("Mild", {a.id: priced("120"), b.id: priced("100"), c.id: priced("90")})
    assert rules.unbalanced([a, b, c], [even("A"), even("B"), mild]) == []


def test_lump_sum_and_zero_quantity_do_not_divide_by_zero() -> None:
    lump = item(1, "1", "General", unit="LS")
    zero = item(2, "0", "General")
    free = item(3, "4", "Works")
    bids = [
        bid(
            "A",
            {
                lump.id: priced("5000", "5000"),
                zero.id: priced("10", "0"),
                free.id: priced("0", "0"),
            },
        ),
        bid(
            "B", {lump.id: priced("6000", "6000"), zero.id: priced(None), free.id: priced("0", "0")}
        ),
        bid(
            "Nil", {lump.id: priced("0", "0"), zero.id: priced("0", "0"), free.id: priced("0", "0")}
        ),
    ]
    items = [lump, zero, free]
    benchmarks: dict[uuid.UUID, Benchmark | None] = {
        free.id: Benchmark(D("0"), "history", None, uuid.uuid4())
    }

    found = rules.check_all(items, bids, benchmarks)

    # B's unpriced zero-quantity item is not missing; nothing divides by a zero median, a zero
    # benchmark, a zero section median or a zero total.
    assert [(f.kind, f.bid_id) for f in found if f.kind == "missing_rate"] == []
    assert [f.kind for f in found if f.boq_item_id == free.id] == []
    lump_flags = [(f.kind, f.bid_id) for f in found if f.boq_item_id == lump.id]
    assert lump_flags == [("outlier_bidders", bids[2].id)]  # 0 against a median of 5000
    assert rules.item_medians(items, bids)[free.id] == D("0")
    totals = rules.totals(items, bids)
    assert totals[bids[2].id].corrected == D("0.0000")
    scored = rules.scores(totals, {b.id: None for b in bids})
    assert scored[bids[2].id] == rules.Score(
        commercial=None, technical=None, overall=None, rank=None
    )
    assert scored[bids[0].id].commercial == D("100.00")
    sections = rules.section_index(items, bids)
    assert [s.section for s in sections] == ["General", "Works"]
    assert sections[1].median == D("0.0000")
    assert set(sections[1].index.values()) == {None}


def test_scores_commercial_from_lowest_corrected_total_and_70_30_weight() -> None:
    line = item(1, "1")
    cheap = bid("Cheap", {line.id: priced("100", "100")}, stated="90")
    dear = bid("Dear", {line.id: priced("125", "125")})
    unscored = bid("Unscored", {line.id: priced("200", "200")})
    totals = rules.totals([line], [cheap, dear, unscored])
    assert totals[cheap.id] == rules.Totals(
        stated=D("90"), computed=D("100.0000"), corrected=D("100.0000"), normalised=D("100.0000")
    )

    scored = rules.scores(totals, {cheap.id: D("60"), dear.id: D("90"), unscored.id: None}, D(70))

    # Cheap: 100 x 0.7 + 60 x 0.3 = 88; Dear: 80 x 0.7 + 90 x 0.3 = 83.
    assert scored[cheap.id] == rules.Score(
        D("100.00"), D("60"), D("88.00"), 1, D("100.00"), D("100.00")
    )
    assert scored[dear.id] == rules.Score(
        D("80.00"), D("90"), D("83.00"), 2, D("80.00"), D("80.00")
    )
    # No technical score: no overall. Ranked by commercial while a priced bid lacks one.
    assert scored[unscored.id] == rules.Score(D("50.00"), None, None, 3, D("50.00"), D("50.00"))
    # The weight is the tender's: at 50/50 Dear wins.
    even = rules.scores(totals, {cheap.id: D("60"), dear.id: D("90"), unscored.id: D("0")}, D(50))
    assert (even[dear.id].overall, even[dear.id].rank) == (D("85.00"), 1)
    assert (even[cheap.id].overall, even[cheap.id].rank) == (D("80.00"), 2)


def test_rank_by_commercial_until_every_priced_bid_has_a_technical_score() -> None:
    line = item(1, "1")
    cheap = bid("Cheap", {line.id: priced("100", "100")})
    dear = bid("Dear", {line.id: priced("125", "125")})
    nil = bid("Nil", {line.id: priced("0", "0")})  # no corrected total: never ranked
    totals = rules.totals([line], [cheap, dear, nil])

    # Phase 1: Cheap has no technical score yet, so commercial ranks (Dear has 83 overall).
    partial = rules.scores(totals, {dear.id: D("90")}, D(70))
    assert [(partial[b.id].rank, partial[b.id].overall) for b in (cheap, dear, nil)] == [
        (1, None),
        (2, D("83.00")),
        (None, None),
    ]
    # Phase 2: every priced bid is scored (Nil needs none): rank by overall.
    full = rules.scores(totals, {cheap.id: D("20"), dear.id: D("90")}, D(70))
    assert [(full[b.id].rank, full[b.id].overall) for b in (cheap, dear, nil)] == [
        (2, D("76.00")),
        (1, D("83.00")),
        (None, None),
    ]
    tied = rules.scores(totals, {cheap.id: D("20"), dear.id: D("90"), nil.id: D("99")}, D(70))
    assert tied[nil.id].rank is None


def test_rate_given_as_text_is_a_low_missing_rate() -> None:
    line = item(1, "10")
    bids = [
        bid("Text", {line.id: Price(rate=None, note="مشمول")}),
        bid("Blank", {line.id: Price(rate=None)}),
    ]

    found = rules.missing_rates([line], bids)

    assert [(f.severity, f.figures["note"], f.figures["quantity"]) for f in found] == [
        ("low", "مشمول", D("10")),
        ("medium", None, D("10")),
    ]


def test_missing_rate_only_for_a_quantity_above_zero() -> None:
    line, nil, provisional = item(1, "10"), item(2, "0"), item(3, None)
    included = Price(rate=None, amount=None, note="Included")
    bids = [bid("A", {line.id: included}), bid("B", {})]

    found = rules.missing_rates([line, nil, provisional], bids)

    assert [(f.bid_id, f.boq_item_id, f.figures["note"]) for f in found] == [
        (bids[0].id, line.id, "Included"),
        (bids[1].id, line.id, None),
    ]


def _front_loaded_tender(
    front_rates: tuple[str, str, str] = ("200", "100", "40"),
) -> tuple[list[Item], list[BidData]]:
    """Three sections (one item each, quantity 1) and four bids: Even (300), Low (295), High
    (310), and Front, which prices the first section high and the last one low. The section
    medians are 102.5 (of 95, 100, 105 and Front's), 100 and 100, so re-priced at the median
    sections Front's total is 302.5 in each test here."""
    a, b, c = item(1, "1", "Substructure"), item(2, "1", "Frame"), item(3, "1", "Finishes")

    def priced_bid(name: str, rates: tuple[str, str, str]) -> BidData:
        return BidData(
            id=uuid.uuid4(),
            name=name,
            prices={i.id: priced(r) for i, r in zip((a, b, c), rates, strict=True)},
            bidder_id=uuid.uuid4(),
        )

    bids = [
        priced_bid("Even", ("100", "100", "100")),
        priced_bid("Low", ("95", "100", "100")),
        priced_bid("High", ("105", "100", "105")),
        priced_bid("Front", front_rates),
    ]
    return [a, b, c], bids


def test_rerank_at_median_reports_changed_order() -> None:
    items, bids = _front_loaded_tender()
    even, low, high, front = bids
    [finding] = rules.unbalanced(items, bids)
    assert (finding.bid_id, finding.figures["pattern"]) == (front.id, "front_loaded")
    technical = {b.id: D("80") for b in bids}
    now = rules.scores(rules.totals(items, bids), technical, D(70))
    assert [now[b.id].rank for b in bids] == [2, 1, 3, 4]

    reranked = rules.rerank_at_median(items, bids, [front.id], technical, D(70))

    # Front's 340 re-priced at the median sections is 302.5: between Even (300) and High (310).
    assert reranked == {
        front.id: {
            "bidder_id": front.bidder_id,
            "rank_now": 4,
            "rank_at_median": 3,
            "changed": True,
            "total_now": D("340.0000"),
            "total_at_median": D("302.5000"),
        }
    }
    # with_rerank stores it in the unbalanced finding's figures, and touches no other finding.
    found = rules.with_rerank(rules.check_all(items, bids, {}), items, bids, technical, D(70))
    [stored] = [f for f in found if f.kind == "unbalanced"]
    assert stored.figures["rerank"] == reranked[front.id]
    assert stored.figures["pattern"] == "front_loaded"
    assert all("rerank" not in f.figures for f in found if f.kind != "unbalanced")


def test_no_change_reports_nothing() -> None:
    # Front loaded at 305, third; at the median sections it is 302.5, still third.
    items, bids = _front_loaded_tender(("200", "100", "5"))
    front = bids[3]
    [finding] = rules.unbalanced(items, bids)
    assert finding.bid_id == front.id
    technical = {b.id: D("80") for b in bids}

    reranked = rules.rerank_at_median(items, bids, [front.id], technical, D(70))

    check = reranked[front.id]
    assert check["changed"] is False
    assert check["rank_now"] == check["rank_at_median"] == 3
    assert (check["total_now"], check["total_at_median"]) == (D("305.0000"), D("302.5000"))
    # Still stored (the screen says the ranking holds), with no "would change" anywhere.
    [stored] = rules.with_rerank([finding], items, bids, technical, D(70))
    assert stored.figures["rerank"] == check
    assert "Ranking would change" not in stored.title
    # No unbalanced finding: the findings come back as they were.
    plain = rules.arithmetic(items, bids)
    assert rules.with_rerank(plain, items, bids, technical) == plain


def test_rerank_at_median_on_the_normalised_basis_keeps_the_plugs() -> None:
    # Low leaves its Frame rate out (corrected 195); a plug of 110 makes its normalised 305.
    items, bids = _front_loaded_tender()
    even, low, high, front = bids
    frame = items[1]
    low = replace(low, prices={**low.prices, frame.id: priced(None)})
    bids = [even, low, high, front]
    plugs = {(low.id, frame.id): rules.Plug(D("110"), "manual")}
    technical: dict[uuid.UUID, D | None] = {b.id: None for b in bids}  # ranked by commercial

    corrected = rules.rerank_at_median(items, bids, [front.id], technical, D(70), "corrected")
    normalised = rules.rerank_at_median(
        items, bids, [front.id], technical, D(70), "normalised", plugs
    )

    # Corrected: Low 195, Even 300, Front 302.5, High 310. Frame's median is still 100.
    assert corrected[front.id] == {
        "bidder_id": front.bidder_id,
        "rank_now": 4,
        "rank_at_median": 3,
        "changed": True,
        "total_now": D("340.0000"),
        "total_at_median": D("302.5000"),
    }
    # Normalised: Even 300, Front 302.5, Low 305, High 310: the plug decides second place.
    assert normalised[front.id] == {
        "bidder_id": front.bidder_id,
        "rank_now": 4,
        "rank_at_median": 2,
        "changed": True,
        "total_now": D("340.0000"),
        "total_at_median": D("302.5000"),
    }
    # A plug on the re-priced bid is not counted twice. Front without a Frame rate: corrected
    # 200 + 0 + 40 = 240, normalised 240 + plug 90 = 330. Frame's median becomes 50 (of 0, 0,
    # 100, 100). At median every section is the median total: 102.5 + 50 + 100 = 252.5, and
    # the plug (on Frame, now at its median) is not added again: normalised at median 252.5,
    # not 342.5.
    gap = replace(front, prices={**front.prices, frame.id: priced(None)})
    gap_bids = [even, low, high, gap]
    gap_plugs = {**plugs, (gap.id, frame.id): rules.Plug(D("90"), "manual")}
    [check] = rules.rerank_at_median(
        items, gap_bids, [gap.id], technical, D(70), "normalised", gap_plugs
    ).values()
    assert (check["total_now"], check["total_at_median"]) == (D("330.0000"), D("252.5000"))
    # A bid with no rate of its own has no section total to re-price: its plugs are all kept.
    blank = BidData(id=uuid.uuid4(), name="Blank", prices={i.id: priced(None) for i in items})
    blank_plugs = {(blank.id, frame.id): rules.Plug(D("70"), "manual")}
    [kept] = rules.rerank_at_median(
        items, [*bids, blank], [blank.id], technical, D(70), "normalised", blank_plugs
    ).values()
    assert (kept["total_now"], kept["total_at_median"]) == (D("70.0000"), D("70.0000"))
    assert kept["changed"] is False


def _figure_keys(value: object, into: set[str]) -> set[str]:
    if isinstance(value, dict):
        for key, inner in value.items():
            into.add(key)
            _figure_keys(inner, into)
    elif isinstance(value, list):
        for inner in value:
            _figure_keys(inner, into)
    return into


def test_every_figure_key_has_a_label_in_english_and_arabic() -> None:
    """Ruling R12: each key a rule finding's figures carry (nested ones too) is named in the
    screens' messages, in both languages, or is hidden there (``HIDDEN_FIGURES``)."""
    frontend = Path(__file__).resolve().parents[3] / "frontend"
    if not (frontend / "messages").is_dir():
        pytest.skip("the frontend sources are not here")
    a1, a2 = item(1, section="A"), item(2, section="A")
    b1, b2 = item(3, section="B"), item(4, section="B")
    items = [a1, a2, b1, b2]
    bids = [
        bid("X", {a1.id: priced("200"), a2.id: priced("100"), b1.id: priced("50"),
                  b2.id: priced("50")}),
        bid("Y", {a1.id: priced("100", "900"), a2.id: priced("100"), b1.id: priced("100"),
                  b2.id: priced("100")}),
        bid("Z", {a1.id: priced("100"), a2.id: priced("100"), b1.id: priced("120"),
                  b2.id: Price(rate=None, note="Included")}),
    ]  # fmt: skip
    benchmarks = {a2.id: Benchmark(D(50), "market", date(2026, 11, 1), uuid.uuid4())}
    plugs = {(bids[2].id, b2.id): rules.Plug(D(80), "median")}
    found = rules.with_rerank(
        rules.check_all(items, bids, benchmarks, plugs), items, bids, {}, plugs=plugs
    )
    assert {f.kind for f in found} == {
        "missing_rate",
        "arithmetic",
        "outlier_bidders",
        "outlier_benchmark",
        "unbalanced",
    }
    keys: set[str] = set()
    for finding in found:
        _figure_keys(finding.figures, keys)
    hidden_list = re.search(
        r"export const HIDDEN_FIGURES[^=]*=\s*\[([^\]]*)\]",
        (frontend / "lib" / "tenders-api.ts").read_text(encoding="utf-8"),
    )
    assert hidden_list is not None
    hidden = set(re.findall(r'"([^"]+)"', hidden_list.group(1)))
    for language in ("en", "ar"):
        messages = json.loads((frontend / "messages" / f"{language}.json").read_text("utf-8"))
        labels = messages["tenders"]["figures"]["labels"]
        missing = sorted(k for k in keys - hidden if not labels.get(k))
        assert missing == [], (language, missing)
