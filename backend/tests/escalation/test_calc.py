"""The pure calculation engine, on the spec §5.4 worked example (no database)."""

import uuid
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from app.escalation.calc import (
    Formula,
    FormulaError,
    IndexPoint,
    PeriodInput,
    PeriodResult,
    check_formula,
    default_base_month,
    price_factor,
)
from app.escalation.calc import (
    calculate as run,
)

STEEL = uuid.UUID("00000000-0000-0000-0000-000000000001")
CEMENT = uuid.UUID("00000000-0000-0000-0000-000000000002")
DIESEL = uuid.UUID("00000000-0000-0000-0000-000000000003")

BASE = date(2025, 1, 1)
NOV = date(2025, 11, 1)
DEC = date(2025, 12, 1)
JAN = date(2026, 1, 1)
TODAY = date(2025, 12, 20)

Values = dict[uuid.UUID, dict[date, IndexPoint]]


def _p(v: str, status: str = "final", prov: str | None = None) -> IndexPoint:
    return IndexPoint(
        Decimal(v),
        "provisional" if status == "provisional" else "final",
        Decimal(prov) if prov is not None else None,
    )


def example(
    *, threshold: str | None = "5", mode: str | None = "excess"
) -> tuple[Formula, Values, list[PeriodInput]]:
    formula = Formula(
        fixed=Decimal("0.20"),
        weights={STEEL: Decimal("0.40"), CEMENT: Decimal("0.25"), DIESEL: Decimal("0.15")},
        base_month=BASE,
        lag_months=0,
        threshold_pct=Decimal(threshold) if threshold is not None else None,
        threshold_mode=("full" if mode == "full" else "excess") if mode is not None else None,
        cap_pct=None,
        contract_value=Decimal("20000000"),
        completion_date=date(2026, 6, 30),
    )
    values: Values = {
        STEEL: {BASE: _p("120.0"), NOV: _p("120.0"), DEC: _p("138.0")},
        CEMENT: {BASE: _p("95.0"), NOV: _p("95.0"), DEC: _p("99.75")},
        DIESEL: {BASE: _p("80.0"), NOV: _p("80.0"), DEC: _p("84.0")},
    }
    periods = [
        PeriodInput(DEC, Decimal("2500000")),
        PeriodInput(NOV, Decimal("10000000")),
    ]
    return formula, values, periods


def _by_month(calc_periods: list[PeriodResult], month: date) -> PeriodResult:
    return next(p for p in calc_periods if p.month == month)


def test_default_base_month_28_days_before_tender() -> None:
    assert default_base_month(date(2025, 2, 10)) == date(2025, 1, 1)
    assert default_base_month(date(2025, 1, 20)) == date(2024, 12, 1)


def _items(*weights: str) -> list[tuple[uuid.UUID, Decimal]]:
    return [(uuid.uuid4(), Decimal(w)) for w in weights]


def test_check_formula_sum_must_be_one() -> None:
    fixed = Decimal("0.20")
    for bad in (_items("0.40", "0.25", "0.10"), _items("0.40", "0.25", "0.1501")):
        with pytest.raises(FormulaError) as err:
            check_formula(fixed, bad)
        assert err.value.code == "weights_not_one"
    check_formula(fixed, _items("0.40", "0.25", "0.15"))

    dup = uuid.uuid4()
    with pytest.raises(FormulaError) as err:
        check_formula(fixed, [(dup, Decimal("0.40")), (dup, Decimal("0.40"))])
    assert err.value.code == "duplicate_series"

    with pytest.raises(FormulaError) as err:
        check_formula(Decimal("0.01"), _items(*(["0.09"] * 11)))
    assert err.value.code == "too_many_items"

    with pytest.raises(FormulaError) as err:
        check_formula(fixed, _items("0.80", "0"))
    assert err.value.code == "bad_weight"

    with pytest.raises(FormulaError) as err:
        check_formula(Decimal("1"), [])
    assert err.value.code == "no_items"


def test_worked_example_pn() -> None:
    formula, values, _ = example()
    assert price_factor(formula, values, DEC)[0] == Decimal("1.080000")


def test_worked_example_excess() -> None:
    formula, values, periods = example()
    calc = run(formula, values, periods, TODAY)
    assert [p.month for p in calc.periods] == [NOV, DEC]
    assert _by_month(calc.periods, DEC).adjustment == Decimal("75000.00")
    assert _by_month(calc.periods, NOV).adjustment == Decimal("0.00")
    assert calc.cumulative == Decimal("75000.00")
    assert calc.cap_amount is None
    assert calc.base_missing == ()


def test_worked_example_full_and_no_threshold() -> None:
    formula, values, periods = example(mode="full")
    assert _by_month(run(formula, values, periods, TODAY).periods, DEC).adjustment == Decimal(
        "200000.00"
    )
    formula, values, periods = example(threshold=None, mode=None)
    assert _by_month(run(formula, values, periods, TODAY).periods, DEC).adjustment == Decimal(
        "200000.00"
    )


def test_threshold_exactly_equal_gives_zero() -> None:
    formula, values, periods = example()
    values[STEEL][DEC] = _p("127.5")
    values[CEMENT][DEC] = _p("100.9375")
    values[DIESEL][DEC] = _p("85.0")
    dec = _by_month(run(formula, values, periods, TODAY).periods, DEC)
    assert dec.pn == Decimal("1.050000")
    assert dec.adjustment == Decimal("0.00")


def test_threshold_just_above() -> None:
    formula, values, periods = example()
    values[STEEL][DEC] = _p("127.6")
    values[CEMENT][DEC] = _p("100.9375")
    values[DIESEL][DEC] = _p("85.0")
    dec = _by_month(run(formula, values, periods, TODAY).periods, DEC)
    assert dec.pn == Decimal("1.050333")
    assert dec.adjustment == Decimal("832.50")


def test_negative_move_is_symmetrical() -> None:
    formula, values, periods = example()
    values[STEEL][DEC] = _p("108.0")
    values[CEMENT][DEC] = _p("85.5")
    values[DIESEL][DEC] = _p("72.0")
    dec = _by_month(run(formula, values, periods, TODAY).periods, DEC)
    assert dec.pn == Decimal("0.920000")
    assert dec.adjustment == Decimal("-75000.00")


def test_lag_uses_earlier_month() -> None:
    formula, values, periods = example()
    formula = replace(formula, lag_months=1)
    values[STEEL][date(2025, 10, 1)] = _p("120.0")
    values[CEMENT][date(2025, 10, 1)] = _p("95.0")
    values[DIESEL][date(2025, 10, 1)] = _p("80.0")
    dec = _by_month(run(formula, values, periods, TODAY).periods, DEC)
    assert dec.index_month == NOV
    assert dec.pn == Decimal("1.000000")
    assert dec.adjustment == Decimal("0.00")


def test_missing_value_is_none_not_zero() -> None:
    formula, values, periods = example()
    del values[CEMENT][DEC]
    calc = run(formula, values, periods, TODAY)
    dec = _by_month(calc.periods, DEC)
    assert dec.pn is None
    assert dec.adjustment is None
    assert dec.missing == (CEMENT,)
    assert calc.cumulative == Decimal("0.00")
    assert dec.cumulative == Decimal("0.00")


def test_missing_base_makes_all_none() -> None:
    formula, values, periods = example()
    del values[STEEL][BASE]
    calc = run(formula, values, periods, TODAY)
    assert all(p.pn is None and p.adjustment is None for p in calc.periods)
    assert calc.base_missing == (STEEL,)
    assert calc.forecast.pn is None
    assert calc.forecast.exposure is None


def test_provisional_flag() -> None:
    formula, values, periods = example()
    values[STEEL][DEC] = _p("138.0", "provisional")
    calc = run(formula, values, periods, TODAY)
    assert _by_month(calc.periods, DEC).provisional is True
    assert _by_month(calc.periods, NOV).provisional is False
    assert calc.forecast.provisional is True


def test_revision_after_final() -> None:
    formula, values, periods = example()
    values[STEEL][DEC] = _p("139.2", "final", "138.0")
    calc = run(formula, values, periods, TODAY)
    dec = _by_month(calc.periods, DEC)
    assert dec.adjustment == Decimal("85000.00")
    assert dec.revision == Decimal("10000.00")
    assert dec.provisional is False
    assert _by_month(calc.periods, NOV).revision is None


def test_cap_clamps_sequence() -> None:
    formula, values, periods = example(mode="full")
    formula = replace(formula, cap_pct=Decimal("0.5"))
    calc = run(formula, values, periods, TODAY)
    assert calc.cap_amount == Decimal("100000.00")
    dec = _by_month(calc.periods, DEC)
    assert dec.raw == Decimal("200000.00")
    assert dec.adjustment == Decimal("100000.00")
    assert dec.capped is True
    assert calc.cumulative == Decimal("100000.00")

    values[STEEL][JAN] = _p("110.4")
    values[CEMENT][JAN] = _p("87.4")
    values[DIESEL][JAN] = _p("73.6")
    periods.append(PeriodInput(JAN, Decimal("2500000")))
    calc = run(formula, values, periods, TODAY)
    jan = _by_month(calc.periods, JAN)
    assert jan.pn == Decimal("0.936000")
    assert jan.adjustment == Decimal("-160000.00")
    assert jan.capped is False
    assert calc.cumulative == Decimal("-60000.00")


def test_forecast_worked_example() -> None:
    formula, values, periods = example()
    fc = run(formula, values, periods, TODAY).forecast
    assert fc.remaining_value == Decimal("7500000.00")
    assert fc.months == 6
    assert fc.monthly_amount == Decimal("1250000.00")
    assert fc.pn == Decimal("1.080000")
    assert fc.adjustment == Decimal("225000.00")
    assert fc.exposure == Decimal("300000.00")
    assert fc.provisional is False

    formula, values, periods = example(mode="full")
    assert run(formula, values, periods, TODAY).forecast.adjustment == Decimal("600000.00")


def test_forecast_after_completion_is_one_month() -> None:
    formula, values, periods = example()
    formula = replace(formula, completion_date=date(2025, 12, 31))
    fc = run(formula, values, periods, TODAY).forecast
    assert fc.months == 1
    assert fc.monthly_amount == Decimal("7500000.00")


def test_forecast_nothing_remaining() -> None:
    formula, values, _ = example()
    periods = [PeriodInput(NOV, Decimal("10000000")), PeriodInput(DEC, Decimal("10000000"))]
    fc = run(formula, values, periods, TODAY).forecast
    assert fc.remaining_value == 0
    assert fc.months == 0
    assert fc.adjustment == Decimal("0.00")


def test_forecast_without_periods_starts_this_month() -> None:
    formula, values, _ = example()
    calc = run(formula, values, [], date(2026, 1, 15))
    assert calc.periods == []
    assert calc.cumulative == Decimal("0.00")
    assert calc.forecast.months == 6
    assert calc.forecast.remaining_value == Decimal("20000000.00")


def test_forecast_last_month_takes_remainder_and_cap_continues() -> None:
    formula, values, periods = example(mode="full")
    formula = replace(formula, cap_pct=Decimal("1"), contract_value=Decimal("20000000.01"))
    fc = run(formula, values, periods, TODAY).forecast
    assert fc.monthly_amount == Decimal("1250000.00")
    # cap 200,000.00; cumulative 200,000 already → no room left for the forecast
    assert fc.adjustment == Decimal("0.00")
    assert fc.exposure == Decimal("200000.00")
