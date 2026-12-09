"""Forecast models worked out from a project's history (cost and schedule).

Deterministic and honest: every function returns a reason or ``None`` when its input is missing
or too thin, never an invented figure. Cost forecasts (EAC by three methods) come from one
``EvResult``; the CPI trend and earned schedule from the history of results
(``earned_value.earned_value_history``); the slip trend and the finish range from the schedule
updates. Amounts are rounded to 4 places and ratios to 2 (half even), as earned value is.
"""

import math
import random
import statistics
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Final, Literal

from app.pmo.earned_value import AMOUNT, RATIO, EvResult
from app.pmo.schedule import UpdateView

EacKey = Literal["cpi", "plan_rate", "cpi_spi"]
ForecastReason = Literal["no_cpi", "zero_cpi", "no_bac"]
EsReason = Literal["no_baseline_finish", "no_plan_start", "no_progress", "ahead_of_plan_curve"]
SlipReason = Literal["slip_exceeds_time"]
Trend = Literal["improving", "stable", "worsening"]

TREND_WINDOW: Final = 6
TREND_MIN_POINTS: Final = 3
TREND_STABLE_SLOPE: Final = 0.01  # CPI per update
SLIP_MIN_UPDATES: Final = 3
RANGE_MIN_UPDATES: Final = 4
DAYS_PER_MONTH: Final = 30
RANGE_MAX_STEPS: Final = 52
RANGE_MIN_INTERVAL_DAYS: Final = 1.0
_DAY_SECONDS: Final = Decimal(86_400)


def _amount(value: Decimal) -> Decimal:
    return value.quantize(AMOUNT, rounding=ROUND_HALF_EVEN)


def _ratio(value: Decimal) -> Decimal:
    return value.quantize(RATIO, rounding=ROUND_HALF_EVEN)


def _days(delta: timedelta) -> float:
    return delta.total_seconds() / 86_400


# --- cost: estimate at completion ----------------------------------------------------------


@dataclass
class EacMethod:
    key: EacKey
    eac: Decimal
    etc: Decimal  # estimate to complete: EAC - AC
    vac: Decimal  # variance at completion: BAC - EAC
    tcpi: Decimal | None  # to-complete performance index (BAC - EV) / (BAC - AC)


@dataclass
class CostForecast:
    methods: list[EacMethod] = field(default_factory=list)
    low: Decimal | None = None  # the lowest and highest EAC, when two or more methods apply
    high: Decimal | None = None
    reason: ForecastReason | None = None  # why a CPI-based method is left out (or all of them)


def _exact(
    numerator: Decimal, denominator: Decimal | None, rounded: Decimal | None
) -> Decimal | None:
    """The ratio unrounded; the 2-place figure only when it cannot be worked out."""
    if rounded is None or not denominator:
        return rounded
    return numerator / denominator


def cost_forecasts(ev: EvResult) -> CostForecast:
    """The EAC by CPI (BAC / CPI), by plan rate (AC + BAC - EV) and by CPI and SPI
    (AC + (BAC - EV) / (CPI x SPI)), from the unrounded CPI (EV / AC) and SPI (EV / PV). With no
    CPI (``no_cpi``, or ``zero_cpi``) no method applies and ``reason`` says so, as it does with
    no BAC (``no_bac``): the plan rate needs the CPI too."""
    bac, earned, actual = ev.bac, ev.ev, ev.ac
    if not ev.shown or bac is None or earned is None or actual is None:
        return CostForecast(reason="no_bac")
    cpi = _exact(earned, actual, ev.cpi)
    if cpi is None:
        return CostForecast(reason="no_cpi")
    if cpi == 0:
        return CostForecast(reason="zero_cpi")
    spi = _exact(earned, ev.pv, ev.spi)
    remaining = bac - earned
    tcpi = None if bac == actual else _ratio(remaining / (bac - actual))

    def method(key: EacKey, eac: Decimal) -> EacMethod:
        return EacMethod(
            key=key,
            eac=_amount(eac),
            etc=_amount(eac - actual),
            vac=_amount(bac - eac),
            tcpi=tcpi,
        )

    methods = [method("cpi", bac / cpi), method("plan_rate", actual + remaining)]
    if spi is not None and spi != 0:
        methods.append(method("cpi_spi", actual + remaining / (cpi * spi)))
    amounts = [m.eac for m in methods]
    return CostForecast(methods=methods, low=min(amounts), high=max(amounts))


# --- cost: CPI trend ------------------------------------------------------------------------


def _slope(xs: list[float], ys: list[float]) -> tuple[float, float, float]:
    """Least-squares slope and intercept of ``ys`` against ``xs`` and R squared; the slope is
    zero when ``xs`` has no spread."""
    mean_x, mean_y = sum(xs) / len(xs), sum(ys) / len(ys)
    sxx = sum((x - mean_x) ** 2 for x in xs)
    if sxx == 0:
        return 0.0, mean_y, 0.0
    slope = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys, strict=True)) / sxx
    intercept = mean_y - slope * mean_x
    ss_tot = sum((y - mean_y) ** 2 for y in ys)
    ss_res = sum((y - (intercept + slope * x)) ** 2 for x, y in zip(xs, ys, strict=True))
    return slope, intercept, 1.0 if ss_tot == 0 else 1 - ss_res / ss_tot


def cpi_trend(history: list[EvResult]) -> Trend | None:
    """The direction of CPI over the last 6 updates that have one (least-squares slope per
    update; ``stable`` under 0.01); ``None`` with fewer than 3 such updates."""
    points = [float(r.cpi) for r in history if r.cpi is not None][-TREND_WINDOW:]
    if len(points) < TREND_MIN_POINTS:
        return None
    slope, _, _ = _slope([float(i) for i in range(len(points))], points)
    if abs(slope) < TREND_STABLE_SLOPE:
        return "stable"
    return "improving" if slope > 0 else "worsening"


# --- schedule: earned schedule --------------------------------------------------------------


@dataclass
class EarnedSchedule:
    es_days: Decimal  # the time at which the planned value curve reached today's EV
    at_days: Decimal  # actual time from the plan start to the latest data date
    spi_t: Decimal  # ES / AT
    ieac_finish: date  # plan start + planned duration / SPI(t)


def _seconds(delta: timedelta) -> Decimal:
    return Decimal(delta.days * 86_400 + delta.seconds) + Decimal(delta.microseconds) / 1_000_000


def _as_datetime(value: date | datetime) -> datetime:
    return value if isinstance(value, datetime) else datetime.combine(value, datetime.min.time())


def earned_schedule_checked(
    history: list[EvResult],
    baseline_finish: date | datetime | None,
    plan_start: date | datetime | None,
) -> tuple[EarnedSchedule | None, EsReason | None]:
    """Earned schedule at the latest result, and why there is none. Time runs from ``plan_start``
    (the baseline's start, where the planned value is zero); the PV curve is that point and the
    history's (data date, PV) points after it. ES is the time the curve reached the latest EV by
    linear interpolation; an EV beyond the curve's last point is not extrapolated
    (``ahead_of_plan_curve``). Reasons: ``no_baseline_finish``, ``no_plan_start``,
    ``no_progress`` (no EV, PV, time span or progress)."""
    if baseline_finish is None:
        return None, "no_baseline_finish"
    if plan_start is None:
        return None, "no_plan_start"
    start = _as_datetime(plan_start)
    points = [
        (r.data_date, r.pv)
        for r in history
        if r.data_date is not None and r.pv is not None and r.data_date > start
    ]
    if not history or not points or history[-1].ev is None:
        return None, "no_progress"
    latest_ev = history[-1].ev
    curve: list[tuple[Decimal, Decimal]] = [(Decimal(0), Decimal(0))]
    curve.extend((_seconds(when - start), pv) for when, pv in points)
    at = curve[-1][0]
    if at <= 0 or latest_ev <= 0:
        return None, "no_progress"
    es: Decimal | None = None
    for (t0, v0), (t1, v1) in zip(curve, curve[1:], strict=False):
        if t1 > t0 and v1 > v0 and v0 <= latest_ev <= v1:
            es = t0 + (latest_ev - v0) / (v1 - v0) * (t1 - t0)
            break
    if es is None:
        return None, "ahead_of_plan_curve"
    planned = _seconds(_as_datetime(baseline_finish) - start)
    spi_t = es / at
    if planned <= 0 or spi_t <= 0:
        return None, "no_progress"
    ieac = start + timedelta(seconds=float(planned / spi_t))
    return (
        EarnedSchedule(
            es_days=(es / _DAY_SECONDS).quantize(RATIO, rounding=ROUND_HALF_EVEN),
            at_days=(at / _DAY_SECONDS).quantize(RATIO, rounding=ROUND_HALF_EVEN),
            spi_t=_ratio(spi_t),
            ieac_finish=ieac.date(),
        ),
        None,
    )


def earned_schedule(
    history: list[EvResult],
    baseline_finish: date | datetime | None,
    plan_start: date | datetime | None,
) -> EarnedSchedule | None:
    """``earned_schedule_checked`` without the reason."""
    return earned_schedule_checked(history, baseline_finish, plan_start)[0]


# --- schedule: slip trend and finish range --------------------------------------------------


def _with_finish(updates: list[UpdateView]) -> list[UpdateView]:
    return sorted((u for u in updates if u.finish_date is not None), key=lambda u: u.data_date)


@dataclass
class SlipTrend:
    days_per_month: float  # slope of the finish date against the data date, per 30 days
    r2: float
    projected_finish: date
    updates_used: int


def slip_trend_checked(updates: list[UpdateView]) -> tuple[SlipTrend | None, SlipReason | None]:
    """A straight line of the forecast finish against the data date over the updates that have
    a finish (at least 3), and why there is none. The projection is where the line, continued
    from the latest finish, meets the clock: ``t_L + (F_L - t_L) / (1 - s)`` for a slope ``s``
    (days of finish lost per day). With ``s`` of 1 or more the finish runs away from the clock
    and there is none (``slip_exceeds_time``)."""
    used = _with_finish(updates)
    if len(used) < SLIP_MIN_UPDATES:
        return None, None
    finishes = [u.finish_date for u in used if u.finish_date is not None]
    origin = used[0].data_date
    xs = [_days(u.data_date - origin) for u in used]
    ys = [_days(f - origin) for f in finishes]
    if len(set(xs)) < 2:
        return None, None
    slope, _, r2 = _slope(xs, ys)
    if slope >= 1:
        return None, "slip_exceeds_time"
    crossing = xs[-1] + (ys[-1] - xs[-1]) / (1 - slope)
    return (
        SlipTrend(
            days_per_month=round(slope * DAYS_PER_MONTH, 2),
            r2=round(r2, 4),
            projected_finish=(origin + timedelta(days=crossing)).date(),
            updates_used=len(used),
        ),
        None,
    )


def slip_trend(updates: list[UpdateView]) -> SlipTrend | None:
    """``slip_trend_checked`` without the reason."""
    return slip_trend_checked(updates)[0]


@dataclass
class FinishRange:
    p50: date
    p80: date
    slips_used: int  # observed slips the draws came from
    steps: int  # updates still to come, each drawing one slip
    steps_capped: bool = False  # the updates to come were more than RANGE_MAX_STEPS


def finish_range(
    updates: list[UpdateView], *, seed: int = 7, runs: int = 2000
) -> FinishRange | None:
    """A P50 and P80 finish by resampling the observed slips between updates (at least 4
    updates with a finish). Each run adds ``steps`` slips drawn with replacement, ``steps``
    being the time left to the latest finish over the median update interval (at least 1, and
    at most 52, flagged ``steps_capped``). Updates on the same day count once for the interval,
    which is at least a day."""
    used = _with_finish(updates)
    if len(used) < RANGE_MIN_UPDATES:
        return None
    slips = [u.finish_change_days for u in used if u.finish_change_days is not None]
    gaps = (_days(b.data_date - a.data_date) for a, b in zip(used, used[1:], strict=False))
    intervals = [g for g in gaps if g >= RANGE_MIN_INTERVAL_DAYS]
    latest_finish = used[-1].finish_date
    if not slips or not intervals or latest_finish is None:
        return None
    interval = statistics.median(intervals)
    wanted = max(1, math.ceil(_days(latest_finish - used[-1].data_date) / interval))
    steps = min(wanted, RANGE_MAX_STEPS)
    rng = random.Random(seed)
    sums = sorted(sum(rng.choices(slips, k=steps)) for _ in range(runs))

    def percentile(p: float) -> date:
        days = sums[max(0, math.ceil(p * len(sums)) - 1)]
        return (latest_finish + timedelta(days=days)).date()

    return FinishRange(
        p50=percentile(0.5),
        p80=percentile(0.8),
        slips_used=len(slips),
        steps=steps,
        steps_capped=wanted > RANGE_MAX_STEPS,
    )
