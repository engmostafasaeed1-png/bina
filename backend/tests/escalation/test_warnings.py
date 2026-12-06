"""The three warnings, on results of the pure calculation."""

import uuid
from dataclasses import replace
from datetime import date
from decimal import Decimal
from typing import Any

from app.escalation.calc import Formula, IndexPoint, PeriodInput, calculate
from app.escalation.warnings import Warning, warnings_for

STEEL = uuid.UUID("00000000-0000-0000-0000-000000000001")
CEMENT = uuid.UUID("00000000-0000-0000-0000-000000000002")
NAMES = {STEEL: "Steel", CEMENT: "Cement"}
BASE = date(2025, 1, 1)
NOV = date(2025, 11, 1)
DEC = date(2025, 12, 1)
TODAY = date(2025, 12, 20)


def _formula(**changes: Any) -> Formula:
    formula = Formula(
        fixed=Decimal("0.50"),
        weights={STEEL: Decimal("0.50")},
        base_month=BASE,
        lag_months=0,
        threshold_pct=Decimal("5"),
        threshold_mode="excess",
        cap_pct=None,
        contract_value=Decimal("1000000"),
        completion_date=date(2026, 6, 30),
    )
    return replace(formula, **changes)


def _values(**by_month: str) -> dict[uuid.UUID, dict[date, IndexPoint]]:
    """Steel index values: ``base`` and the month keys ``nov`` and ``dec``."""
    months = {"base": BASE, "nov": NOV, "dec": DEC}
    return {
        STEEL: {months[k]: IndexPoint(Decimal(v), "final") for k, v in by_month.items()},
    }


def _run(
    formula: Formula, values: dict[uuid.UUID, dict[date, IndexPoint]], *periods: PeriodInput
) -> list[Warning]:
    calc = calculate(formula, values, periods, TODAY)
    return warnings_for(calc, formula, NAMES)


def test_threshold_crossed_on_latest() -> None:
    # Pn = 0.5 + 0.5 * 1.2 = 1.10: 10% move against a 5% threshold
    found = _run(_formula(), _values(base="100", dec="120"), PeriodInput(DEC, Decimal("100000")))

    assert [w.kind for w in found] == ["threshold_crossed"]
    assert found[0].severity == "warn"
    assert found[0].month == DEC
    assert found[0].figures == {"pn": "1.100000", "move_pct": "10.00", "threshold_pct": "5"}


def test_threshold_exactly_equal_no_warning() -> None:
    # Pn = 0.5 + 0.5 * 1.1 = 1.050000: exactly the threshold
    found = _run(_formula(), _values(base="100", dec="110"), PeriodInput(DEC, Decimal("100000")))

    assert found == []


def test_threshold_just_above_warns() -> None:
    # Pn = 1.050333 (steel 110.0666...): use a ratio that gives Pn 1.050333 exactly
    found = _run(
        _formula(),
        _values(base="1000000", dec="1100666"),
        PeriodInput(DEC, Decimal("100000")),
    )

    assert [w.kind for w in found] == ["threshold_crossed"]


def test_threshold_crossed_only_latest_counts() -> None:
    found = _run(
        _formula(),
        _values(base="100", nov="120", dec="101"),
        PeriodInput(NOV, Decimal("100000")),
        PeriodInput(DEC, Decimal("100000")),
    )

    assert found == []


def test_threshold_uses_latest_period_with_a_pn() -> None:
    # December has no value: the latest period with a Pn is November (crossed)
    found = _run(
        _formula(),
        _values(base="100", nov="120"),
        PeriodInput(NOV, Decimal("100000")),
        PeriodInput(DEC, Decimal("100000")),
    )

    assert [w.kind for w in found] == ["threshold_crossed", "index_missing"]
    assert found[0].month == NOV


def test_no_threshold_no_warning() -> None:
    found = _run(
        _formula(threshold_pct=None, threshold_mode=None),
        _values(base="100", dec="150"),
        PeriodInput(DEC, Decimal("100000")),
    )

    assert found == []


def test_index_missing_per_period_and_base() -> None:
    formula = _formula(
        fixed=Decimal("0.30"), weights={STEEL: Decimal("0.40"), CEMENT: Decimal("0.30")}
    )
    values = {
        STEEL: {
            BASE: IndexPoint(Decimal("100"), "final"),
            NOV: IndexPoint(Decimal("100"), "final"),
        },
        CEMENT: {BASE: IndexPoint(Decimal("100"), "final")},
    }
    periods = (PeriodInput(NOV, Decimal("1000")), PeriodInput(DEC, Decimal("1000")))

    per_period = _run(formula, values, *periods)

    assert [(w.kind, w.severity, w.month) for w in per_period] == [
        ("index_missing", "info", NOV),
        ("index_missing", "info", DEC),
    ]
    assert per_period[0].figures == {"series": "Cement"}
    assert per_period[1].figures == {"series": "Steel, Cement"}

    no_base = _run(formula, {STEEL: values[STEEL]}, *periods)

    assert [(w.kind, w.month) for w in no_base] == [("index_missing", BASE)]
    assert no_base[0].figures == {"series": "Cement"}


def _capped(cumulative: str) -> list[Warning]:
    """A cap of 100,000 (10% of 1,000,000) and a single period whose adjustment is
    ``cumulative``: Pn 1.10, no threshold, amount = cumulative / 0.10."""
    formula = _formula(threshold_pct=None, threshold_mode=None, cap_pct=Decimal("10"))
    amount = Decimal(cumulative) / Decimal("0.1")
    return _run(formula, _values(base="100", dec="120"), PeriodInput(DEC, amount))


def test_cap_near_boundary() -> None:
    assert _capped("89999.99") == []

    near = _capped("90000.00")
    assert [w.kind for w in near] == ["cap_near"]
    assert near[0].severity == "warn"
    assert near[0].figures == {
        "cumulative": "90000.00",
        "cap_amount": "100000.00",
        "used_pct": "90.00",
    }
    assert [w.kind for w in _capped("100000.00")] == ["cap_near"]


def test_cap_near_counts_negative_cumulative() -> None:
    formula = _formula(threshold_pct=None, threshold_mode=None, cap_pct=Decimal("10"))

    found = _run(formula, _values(base="100", dec="80"), PeriodInput(DEC, Decimal("1000000")))

    assert [w.kind for w in found] == ["cap_near"]
