"""The price adjustment calculation (pure, no database): Pn = a + Σ bᵢ·(Iᵢn/Iᵢ0) per payment
period, the threshold rule, the cap on the running cumulative, the lag, the revision of periods
priced on provisional figures that have since become final, and the forecast to completion.

Ratios are left unrounded; Pn is quantized to 6 places and money to 2 places, both half-even.
A missing index value gives ``None`` (never 0) and the period adds nothing to the cumulative.
|Pn − 1| exactly equal to the threshold gives no adjustment ("exceeds" is strict)."""

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Final, Literal

Status = Literal["provisional", "final"]
Mode = Literal["excess", "full"]

MAX_ITEMS: Final = 10
_ONE: Final = Decimal(1)
_ZERO: Final = Decimal(0)
_HUNDRED: Final = Decimal(100)
_PN_PLACES: Final = Decimal("0.000001")
_CENT: Final = Decimal("0.01")
_WEIGHT_SUM: Final = Decimal("1.0000")


class FormulaError(ValueError):
    """A formula that cannot be stored. ``code`` is one of ``weights_not_one``, ``no_items``,
    ``too_many_items``, ``duplicate_series``, ``bad_weight``."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class IndexPoint:
    value: Decimal
    status: Status
    provisional_value: Decimal | None = None


Values = Mapping[uuid.UUID, Mapping[date, IndexPoint]]  # series_id -> month -> point


@dataclass(frozen=True)
class Formula:
    fixed: Decimal
    weights: Mapping[uuid.UUID, Decimal]  # series_id -> b, insertion order = display order
    base_month: date
    lag_months: int
    threshold_pct: Decimal | None
    threshold_mode: Mode | None
    cap_pct: Decimal | None
    contract_value: Decimal
    completion_date: date


@dataclass(frozen=True)
class PeriodInput:
    month: date
    amount: Decimal


@dataclass(frozen=True)
class PeriodResult:
    month: date
    index_month: date
    amount: Decimal
    pn: Decimal | None
    factor: Decimal | None
    raw: Decimal | None
    adjustment: Decimal | None
    cumulative: Decimal
    provisional: bool
    capped: bool
    revision: Decimal | None
    missing: tuple[uuid.UUID, ...]


@dataclass(frozen=True)
class Forecast:
    remaining_value: Decimal
    months: int
    monthly_amount: Decimal
    pn: Decimal | None
    adjustment: Decimal | None
    provisional: bool
    exposure: Decimal | None  # cumulative + adjustment; None when pn is None


@dataclass(frozen=True)
class Calculation:
    periods: list[PeriodResult]
    cumulative: Decimal
    cap_amount: Decimal | None
    base_missing: tuple[uuid.UUID, ...]
    forecast: Forecast


def _money(x: Decimal) -> Decimal:
    return x.quantize(_CENT, rounding=ROUND_HALF_EVEN)


def first_of_month(d: date) -> date:
    return d.replace(day=1)


def add_months(month: date, n: int) -> date:
    """The first day of the month ``n`` months after (or before, when negative) ``month``."""
    total = month.year * 12 + (month.month - 1) + n
    return date(total // 12, total % 12 + 1, 1)


def _months_between(start: date, end: date) -> int:
    """Months from ``start`` to ``end`` inclusive (both first-of-month); ≤ 0 when end < start."""
    return (end.year - start.year) * 12 + (end.month - start.month) + 1


def default_base_month(tender_date: date) -> date:
    return first_of_month(tender_date - timedelta(days=28))


def check_formula(fixed: Decimal, weights: Sequence[tuple[uuid.UUID, Decimal]]) -> None:
    """Raise :class:`FormulaError` unless the formula has 1–10 distinct series, each weight > 0,
    the fixed portion ≥ 0 and fixed + Σ weights exactly 1.0000."""
    if not weights:
        raise FormulaError("no_items")
    if len(weights) > MAX_ITEMS:
        raise FormulaError("too_many_items")
    if len({sid for sid, _ in weights}) != len(weights):
        raise FormulaError("duplicate_series")
    if fixed < _ZERO or any(b <= _ZERO for _, b in weights):
        raise FormulaError("bad_weight")
    if fixed + sum((b for _, b in weights), _ZERO) != _WEIGHT_SUM:
        raise FormulaError("weights_not_one")


def _figure(point: IndexPoint, use_provisional: bool) -> Decimal:
    if use_provisional and point.provisional_value is not None:
        return point.provisional_value
    return point.value


def _pn(
    formula: Formula,
    current: Mapping[uuid.UUID, IndexPoint | None],
    values: Values,
    use_provisional: bool,
) -> tuple[Decimal | None, bool, tuple[uuid.UUID, ...]]:
    """Pn from the base points and the given current point of each series."""
    total = formula.fixed
    provisional = False
    missing: list[uuid.UUID] = []
    for sid, weight in formula.weights.items():
        base = values.get(sid, {}).get(formula.base_month)
        now = current.get(sid)
        if base is None or now is None:
            missing.append(sid)
            continue
        provisional = provisional or base.status == "provisional" or now.status == "provisional"
        total += weight * (_figure(now, use_provisional) / _figure(base, use_provisional))
    if missing:
        return None, provisional, tuple(missing)
    return total.quantize(_PN_PLACES, rounding=ROUND_HALF_EVEN), provisional, ()


def price_factor(
    formula: Formula, values: Values, month: date, *, use_provisional: bool = False
) -> tuple[Decimal | None, bool, tuple[uuid.UUID, ...]]:
    """(Pn, provisional, missing series) for the period ``month``: Iᵢn is the value of
    ``month − lag``, Iᵢ0 the value of the base month. ``use_provisional`` prices with the
    provisional figure a final value replaced, where there is one (the revision pass)."""
    index_month = add_months(month, -formula.lag_months)
    current = {sid: values.get(sid, {}).get(index_month) for sid in formula.weights}
    return _pn(formula, current, values, use_provisional)


def adjustment_factor(pn: Decimal, threshold_pct: Decimal | None, mode: Mode | None) -> Decimal:
    """The share of the period amount to adjust by: d = Pn − 1, with the threshold rule."""
    d = pn - _ONE
    if threshold_pct is None or mode is None:
        return d
    t = threshold_pct / _HUNDRED
    if abs(d) <= t:
        return _ZERO
    if mode == "full":
        return d
    return (abs(d) - t).copy_sign(d)


def _clamp(cumulative: Decimal, raw: Decimal, cap: Decimal | None) -> Decimal:
    """The applied adjustment: clamp(cumulative + raw, −cap, +cap) − cumulative."""
    if cap is None:
        return raw
    return max(-cap, min(cap, cumulative + raw)) - cumulative


@dataclass(frozen=True)
class _Pass:
    pn: Decimal | None
    factor: Decimal | None
    raw: Decimal | None
    adjustment: Decimal | None
    cumulative: Decimal


def _run(
    formula: Formula,
    values: Values,
    periods: Sequence[PeriodInput],
    cap: Decimal | None,
    use_provisional: bool,
) -> list[_Pass]:
    out: list[_Pass] = []
    cumulative = _money(_ZERO)
    for period in periods:
        pn, _, _ = price_factor(formula, values, period.month, use_provisional=use_provisional)
        if pn is None:
            out.append(_Pass(None, None, None, None, cumulative))
            continue
        factor = adjustment_factor(pn, formula.threshold_pct, formula.threshold_mode)
        raw = _money(period.amount * factor)
        applied = _clamp(cumulative, raw, cap)
        cumulative += applied
        out.append(_Pass(pn, factor, raw, applied, cumulative))
    return out


def _has_provisional_figure(formula: Formula, values: Values, month: date) -> bool:
    """Whether any point the period uses (base or current) carries a replaced provisional
    figure."""
    index_month = add_months(month, -formula.lag_months)
    for sid in formula.weights:
        series = values.get(sid, {})
        for m in (formula.base_month, index_month):
            point = series.get(m)
            if point is not None and point.provisional_value is not None:
                return True
    return False


def _forecast(
    formula: Formula,
    values: Values,
    periods: Sequence[PeriodInput],
    cumulative: Decimal,
    cap: Decimal | None,
    today: date,
) -> Forecast:
    remaining = _money(max(_ZERO, formula.contract_value - sum((p.amount for p in periods), _ZERO)))
    start = add_months(periods[-1].month, 1) if periods else first_of_month(today)
    if remaining > _ZERO:
        months = max(1, _months_between(start, first_of_month(formula.completion_date)))
        monthly = _money(remaining / months)
    else:
        months = 0
        monthly = _money(_ZERO)

    latest: dict[uuid.UUID, IndexPoint | None] = {}
    for sid in formula.weights:
        series = values.get(sid, {})
        latest[sid] = series[max(series)] if series else None
    pn, provisional, _ = _pn(formula, latest, values, use_provisional=False)
    if pn is None:
        return Forecast(remaining, months, monthly, None, None, provisional, None)

    factor = adjustment_factor(pn, formula.threshold_pct, formula.threshold_mode)
    running = cumulative
    for i in range(months):
        amount = monthly if i < months - 1 else remaining - monthly * (months - 1)
        running += _clamp(running, _money(amount * factor), cap)
    adjustment = _money(running - cumulative)
    return Forecast(
        remaining, months, monthly, pn, adjustment, provisional, _money(cumulative + adjustment)
    )


def calculate(
    formula: Formula, values: Values, periods: Sequence[PeriodInput], today: date
) -> Calculation:
    """Every period in month order with its Pn, adjustment, running cumulative, provisional and
    capped flags and revision, plus the forecast to completion."""
    ordered = sorted(periods, key=lambda p: p.month)
    cap = (
        _money(formula.contract_value * formula.cap_pct / _HUNDRED)
        if formula.cap_pct is not None
        else None
    )
    base_missing = tuple(
        sid for sid in formula.weights if formula.base_month not in values.get(sid, {})
    )

    now = _run(formula, values, ordered, cap, use_provisional=False)
    revised = [_has_provisional_figure(formula, values, p.month) for p in ordered]
    then = _run(formula, values, ordered, cap, use_provisional=True) if any(revised) else None

    results: list[PeriodResult] = []
    for i, period in enumerate(ordered):
        cur = now[i]
        _, provisional, missing = price_factor(formula, values, period.month)
        revision: Decimal | None = None
        if then is not None and revised[i]:
            before = then[i].adjustment
            if cur.adjustment is not None and before is not None:
                revision = _money(cur.adjustment - before)
        results.append(
            PeriodResult(
                month=period.month,
                index_month=add_months(period.month, -formula.lag_months),
                amount=period.amount,
                pn=cur.pn,
                factor=cur.factor,
                raw=cur.raw,
                adjustment=cur.adjustment,
                cumulative=cur.cumulative,
                provisional=provisional,
                capped=cur.adjustment is not None and cur.adjustment != cur.raw,
                revision=revision,
                missing=missing,
            )
        )

    cumulative = now[-1].cumulative if now else _money(_ZERO)
    return Calculation(
        periods=results,
        cumulative=cumulative,
        cap_amount=cap,
        base_missing=base_missing,
        forecast=_forecast(formula, values, ordered, cumulative, cap, today),
    )
