"""The figures a status summary is written from, taken from a project overview.

Nothing is recomputed here: earned value, deadlines, mail and change records are the overview's
own counts. The only rule added is the headline label."""

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Final, Literal

from app.overview.api import ProjectOverview, Unavailable, days_late
from app.pmo.earned_value import EvResult
from app.tenders.levelling import json_safe

Headline = Literal["on_track", "at_risk", "late", "not_available"]

INDEX_FLOOR: Final = Decimal("0.95")  # an SPI or CPI below this puts the project at risk
DUE_WINDOWS: Final = (7, 30)  # the day windows of deadlines_due_7 and deadlines_due_30


def _iso(value: datetime | date | None) -> str | None:
    if value is None:
        return None
    return (value.date() if isinstance(value, datetime) else value).isoformat()


def _schedule(overview: ProjectOverview) -> dict[str, Any] | None:
    trend = overview.finish_trend
    if isinstance(trend, Unavailable) or not trend:
        return None
    ev = overview.earned_value
    baseline = overview.baseline_finish
    baseline = None if isinstance(baseline, Unavailable) else baseline
    forecast = trend[-1].finish
    return {
        "data_date": _iso(ev.data_date) if isinstance(ev, EvResult) else _iso(trend[-1].data_date),
        "spi": ev.spi if isinstance(ev, EvResult) else None,
        "cpi": ev.cpi if isinstance(ev, EvResult) else None,
        "baseline_finish": _iso(baseline),
        "forecast_finish": _iso(forecast),
        "days_late": days_late(forecast, baseline),
    }


def _contract(overview: ProjectOverview) -> dict[str, Any] | None:
    deadlines, watching, mail = overview.deadlines, overview.watching, overview.correspondence
    if isinstance(deadlines, Unavailable) and isinstance(mail, Unavailable):
        return None
    return {
        "deadlines_overdue": None if isinstance(deadlines, Unavailable) else deadlines.overdue,
        "deadlines_due_7": None if isinstance(deadlines, Unavailable) else deadlines.d7,
        "deadlines_due_30": None if isinstance(deadlines, Unavailable) else deadlines.d30,
        "their_notices_received": None if isinstance(watching, Unavailable) else watching.received,
        "their_notices_late": None if isinstance(watching, Unavailable) else watching.late,
        "letters_awaiting_reply": None if isinstance(mail, Unavailable) else mail.awaiting_reply,
        "letters_overdue": None if isinstance(mail, Unavailable) else mail.overdue,
    }


def _changes(overview: ProjectOverview) -> dict[str, Any] | None:
    records = overview.change_records
    if isinstance(records, Unavailable):
        return None
    total = sum(s.count for s in records.by_status)
    if total == 0:
        return None
    return {
        "records": total,
        "approved": records.approved,
        "by_status": [{"status": s.status, "count": s.count} for s in records.by_status],
        "approved_value": [{"currency": v.currency, "amount": v.amount} for v in records.value],
    }


def _freshness(overview: ProjectOverview) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if isinstance(overview.earned_value, EvResult):
        rows.append({"source": "earned_value", "as_of": _iso(overview.earned_value.data_date)})
    if not isinstance(overview.data_health, Unavailable):
        rows.extend(
            {"source": h.source, "as_of": _iso(h.last_import_at)} for h in overview.data_health
        )
    if not isinstance(overview.cost, Unavailable):
        rows.extend(
            {"source": f"cost_{kind}", "as_of": _iso(day)}
            for kind, day in overview.cost.as_of.items()
        )
    return rows


def _status(schedule: dict[str, Any] | None, contract: dict[str, Any] | None) -> dict[str, Any]:
    if schedule is None:
        return {"headline": "not_available", "because": []}
    late = schedule["days_late"]
    spi, cpi = schedule["spi"], schedule["cpi"]
    contract = contract or {}
    reasons = {
        "days_late": late is not None and late > 0,
        "spi_below_floor": spi is not None and spi < INDEX_FLOOR,
        "cpi_below_floor": cpi is not None and cpi < INDEX_FLOOR,
        "notices_overdue": (contract.get("deadlines_overdue") or 0) > 0,
        "letters_overdue": (contract.get("letters_overdue") or 0) > 0,
    }
    because = [code for code, holds in reasons.items() if holds]
    headline: Headline = "late" if reasons["days_late"] else "at_risk" if because else "on_track"
    return {"headline": headline, "because": because}


def status_figures(overview: ProjectOverview) -> dict[str, Any]:
    """The overview's figures for one project, as JSON-safe values. A block is None when its
    overview block is unavailable or holds no data."""
    schedule, contract = _schedule(overview), _contract(overview)
    figures = {
        "as_of": overview.as_of,
        "rules": {"index_floor": INDEX_FLOOR, "due_within_days": list(DUE_WINDOWS)},
        "status": _status(schedule, contract),
        "schedule": schedule,
        "contract": contract,
        "changes": _changes(overview),
        "freshness": _freshness(overview),
    }
    result: dict[str, Any] = json_safe(figures)
    return result


def figure_keys(figures: dict[str, Any]) -> set[str]:
    """The dotted path of every non-null leaf, list items by index (``changes.by_status.0.n``)."""

    def walk(value: Any, path: str) -> set[str]:
        if value is None:  # a decision must point at a value, not at a gap
            return set()
        if isinstance(value, dict):
            return {
                k for key, v in value.items() for k in walk(v, f"{path}.{key}" if path else key)
            }
        if isinstance(value, list):
            return {k for i, v in enumerate(value) for k in walk(v, f"{path}.{i}")}
        return {path}

    return walk(figures, "")
