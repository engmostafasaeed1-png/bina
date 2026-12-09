"""The PMO agent's composite read tools: the project snapshot and the forecast.

The analysis is done here, on the server, by the helpers the screens use (``project_overview``,
``app.pmo.forecast``), so the model gets a small, cited result and the chart is attached as a
visual at no token cost. A projection is never a fact: each carries ``label: "projection"``, its
``method`` and the updates it used (``inputs``, as ``U<n>`` ids); a model that has too little
history says ``projection_unavailable`` (or its own reason) instead of a figure.
"""

from collections.abc import Iterable
from datetime import date, datetime
from typing import Any, Final

from pydantic import BaseModel
from sqlalchemy import select

from app.overview.api import Unavailable, project_overview, updates_days_late
from app.pmo import forecast, schedule
from app.pmo.earned_value import EvResult, earned_value, earned_value_history, without_cost
from app.pmo.models import PmoProject
from app.pmo.schedule import UpdateView
from app.pmo_agent.tools.base import (
    PmoTool,
    PmoToolContext,
    Ref,
    ToolOutput,
    Visual,
    object_schema,
    require_project,
    result,
    tool,
)
from app.pmo_agent.tools.lists import CURRENCY
from app.tenders.levelling import json_safe

UNAVAILABLE: Final = "projection_unavailable"
PROJECTION: Final = "projection"


def _day(value: date | datetime | None) -> str | None:
    if value is None:
        return None
    return (value.date() if isinstance(value, datetime) else value).isoformat()


def _uid(number: int) -> str:
    return f"U{number}"


def _refs(pid: Any, numbers: Iterable[int]) -> dict[str, Ref]:
    return {
        _uid(n): Ref("update", f"Update {n}", f"/projects/{pid}/schedule") for n in set(numbers)
    }


def _entry(method: str, numbers: Iterable[int], **figures: Any) -> dict[str, Any]:
    """One projection: its figures, ``method`` and the updates it used."""
    return {
        "label": PROJECTION,
        "method": method,
        "inputs": [_uid(n) for n in sorted(set(numbers))],
        **figures,
    }


def _unavailable(method: str, reason: str | None = None) -> dict[str, Any]:
    return {"method": method, "label": PROJECTION, "reason": reason or UNAVAILABLE}


def _trend_points(updates: list[UpdateView]) -> list[dict[str, Any]]:
    return [
        {"update": _uid(u.number), "data_date": _day(u.data_date), "finish": _day(u.finish_date)}
        for u in updates
    ]


def _baseline_finish(updates: list[UpdateView], baseline_id: Any) -> datetime | None:
    return next((u.finish_date for u in updates if u.id == baseline_id), None)


def _plan_start(updates: list[UpdateView], baseline_id: Any) -> datetime | None:
    """Where the plan's clock starts: the baseline update's data date."""
    return next((u.data_date for u in updates if u.id == baseline_id), None)


def _iso_currency(value: str | None) -> str | None:
    return value if value and CURRENCY.fullmatch(value) else None


def _with_finish(updates: list[UpdateView]) -> list[int]:
    return [u.number for u in sorted(updates, key=lambda u: u.data_date) if u.finish_date]


def _finish_range(updates: list[UpdateView]) -> dict[str, Any]:
    found = forecast.finish_range(updates)
    if found is None:
        return _unavailable("finish_range")
    return _entry(
        "finish_range",
        _with_finish(updates),
        p50=_day(found.p50),
        p80=_day(found.p80),
        slips_used=found.slips_used,  # "based on the last n slips"
        **({"steps_capped": True} if found.steps_capped else {}),
    )


def _block(value: BaseModel) -> dict[str, Any]:
    dumped: dict[str, Any] = value.model_dump(mode="json")
    return dumped


def _ev_figures(ev: EvResult, cost_visible: bool) -> dict[str, Any]:
    shown = ev if cost_visible else without_cost(ev)
    figures: dict[str, Any] = {
        "shown": shown.shown,
        "data_date": _day(shown.data_date),
        "spi": shown.spi,
    }
    if shown.reason is not None:
        figures["reason"] = shown.reason
    if cost_visible and shown.shown:
        for key in ("pv", "ev", "ac", "bac", "cpi"):
            figures[key] = getattr(shown, key)
        if shown.cpi_reason is not None:
            figures["cpi_reason"] = shown.cpi_reason
    return figures


def _eac_range(ev: EvResult | None, ctx: PmoToolContext) -> tuple[Any, Any]:
    if ev is None or not ctx.cost_visible:
        return None, None
    found = forecast.cost_forecasts(ev)
    return found.low, found.high


# --- get_project_snapshot ------------------------------------------------------------------


async def get_project_snapshot(ctx: PmoToolContext, args: dict[str, Any]) -> ToolOutput:
    pid = require_project(ctx)
    async with ctx.session_factory(ctx.tenant_id) as session:
        overview = await project_overview(
            session, ctx.tenant_id, pid, ctx.readable, ctx.cost_visible
        )
        updates = await schedule.list_updates(session, pid)
    late = updates_days_late(updates)
    ev = overview.earned_value if isinstance(overview.earned_value, EvResult) else None
    gaps: list[str] = []
    if not any(u.is_baseline for u in updates):
        gaps.append("no_baseline")
    if ev is not None and ev.reason is not None and ev.reason not in gaps:
        gaps.append(ev.reason)
    if not isinstance(overview.data_health, Unavailable):
        gaps.extend(f"skipped_rows:{h.source}" for h in overview.data_health if h.skipped)

    if not ctx.cost_visible:
        gaps.append("cost_not_permitted")
    low, high = _eac_range(ev, ctx)
    summary: dict[str, Any] = {"finish_range": _finish_range(updates)}
    if summary["finish_range"].get("steps_capped"):
        gaps.append("finish_range_steps_capped")
    if low is not None:  # the EAC range is its own projection, citing the newest update
        newest = [u.number for u in updates if not u.is_baseline][-1:]
        summary["eac_range"] = (
            _entry("eac_range", newest, eac_low=low, eac_high=high)
            if newest
            else _unavailable("eac_range")
        )

    data: dict[str, Any] = {
        "project": {"id": str(pid), "contract_role": overview.contract_role},
        "as_of": overview.as_of,
        "updates": len(updates),
        "days_late": late,
        "baseline_finish": _day(
            overview.baseline_finish if isinstance(overview.baseline_finish, datetime) else None
        ),
        "latest_finish": _day(updates[-1].finish_date) if updates else None,
        "earned_value": _ev_figures(ev, ctx.cost_visible) if ev is not None else None,
        "forecast": summary,
        "gaps": gaps,
    }
    for name in ("deadlines", "watching", "correspondence", "links"):
        data[name] = _block(getattr(overview, name))
    records = overview.change_records
    texts: list[tuple[str, str | None]] = [("project", overview.name)]
    if isinstance(records, BaseModel):
        block = _block(records)
        if not ctx.cost_visible:
            block.pop("value", None)
        statuses = block.get("by_status", [])
        for n, row in enumerate(statuses, 1):  # the export's free text goes in the block
            texts.append((f"S{n}", row.get("status")))
            row["status"] = f"S{n}"
        data["change_records"] = block
    else:
        data["change_records"] = _block(records)
    if ctx.cost_visible and not isinstance(overview.cost, Unavailable):
        if iso := _iso_currency(overview.cost.currency):
            data["currency"] = iso

    kpis: dict[str, Any] = {"spi": ev.spi if ev is not None else None, "days_late": late}
    if ctx.cost_visible:
        if ev is not None:
            kpis["cpi"] = ev.cpi
        if low is not None:
            kpis.update(eac_low=low, eac_high=high)
        if data.get("currency"):
            kpis["currency"] = data["currency"]
    trend = {
        "points": _trend_points(updates),
        "baseline_finish": data["baseline_finish"],
    }
    out = result(ctx, data, texts=texts, refs=_refs(pid, (u.number for u in updates)))
    ctx.visuals.extend((Visual("kpis", json_safe(kpis)), Visual("trend", json_safe(trend))))
    return out


# --- get_forecast --------------------------------------------------------------------------


async def get_forecast(ctx: PmoToolContext, args: dict[str, Any]) -> ToolOutput:
    pid = require_project(ctx)
    async with ctx.session_factory(ctx.tenant_id) as session:
        updates = await schedule.list_updates(session, pid)
        baseline_id = await schedule.current_baseline(session, pid)
        history = await earned_value_history(session, pid)
        currency = (
            await session.execute(select(PmoProject.currency).where(PmoProject.project_id == pid))
        ).scalar_one_or_none()
    results = [r for _, r in history]
    used: set[int] = set()

    finish: dict[str, Any] = {}
    es, es_reason = forecast.earned_schedule_checked(
        results, _baseline_finish(updates, baseline_id), _plan_start(updates, baseline_id)
    )
    if es is None:
        finish["earned_schedule"] = _unavailable("earned_schedule", es_reason)
    else:
        numbers = [u.number for u, _ in history]
        used.update(numbers)
        finish["earned_schedule"] = _entry(
            "earned_schedule",
            numbers,
            es_days=es.es_days,
            at_days=es.at_days,
            spi_t=es.spi_t,
            finish=_day(es.ieac_finish),
        )
    slip, slip_reason = forecast.slip_trend_checked(updates)
    if slip is None:
        finish["slip_trend"] = _unavailable("slip_trend", slip_reason)
    else:
        numbers = _with_finish(updates)
        used.update(numbers)
        finish["slip_trend"] = _entry(
            "slip_trend",
            numbers,
            days_per_month=slip.days_per_month,
            r2=slip.r2,
            finish=_day(slip.projected_finish),
        )
    finish["finish_range"] = _finish_range(updates)
    if "inputs" in finish["finish_range"]:
        used.update(_with_finish(updates))

    data: dict[str, Any] = {"finish": finish}
    gaps: list[str] = []
    if finish["finish_range"].get("steps_capped"):
        gaps.append("finish_range_steps_capped")
    eac_low = eac_high = None
    if not ctx.cost_visible:
        gaps.append("cost_not_permitted")
    else:
        latest = history[-1] if history else None
        latest_ev = latest[1] if latest else None
        data["cost"], eac_low, eac_high = await _cost(ctx, pid, history, latest_ev, updates, used)
        if iso := _iso_currency(currency):
            data["currency"] = iso
    data["gaps"] = gaps

    points = _trend_points(updates)
    chart: dict[str, Any] = {
        "history": points,
        "baseline_finish": _day(_baseline_finish(updates, baseline_id)),
    }
    ranged = finish["finish_range"]
    if "p50" in ranged:
        chart.update(p50=ranged["p50"], p80=ranged["p80"])
    if eac_low is not None:
        chart.update(eac_low=eac_low, eac_high=eac_high)
    if "currency" in data:
        chart["currency"] = data["currency"]
    out = result(ctx, data, refs=_refs(pid, used))
    ctx.visuals.append(Visual("forecast", json_safe(chart)))
    return out


async def _cost(
    ctx: PmoToolContext,
    pid: Any,
    history: list[tuple[UpdateView, EvResult]],
    latest_ev: EvResult | None,
    updates: list[UpdateView],
    used: set[int],
) -> tuple[dict[str, Any], Any, Any]:
    if latest_ev is None:
        async with ctx.session_factory(ctx.tenant_id) as session:
            latest_ev = await earned_value(session, pid)
        newest = [u.number for u in updates if not u.is_baseline][-1:]
    else:
        newest = [history[-1][0].number]
    if not newest:  # never a projection without the updates it used
        return {"eac": _unavailable("eac"), "cpi_trend": _unavailable("cpi_trend")}, None, None
    found = forecast.cost_forecasts(latest_ev)
    used.update(newest)
    eac: dict[str, Any] = {
        "methods": [
            _entry(
                m.key,
                newest,
                eac=m.eac,
                etc=m.etc,
                vac=m.vac,
                tcpi=m.tcpi,
            )
            for m in found.methods
        ]
    }
    if found.low is not None:
        eac.update(low=found.low, high=found.high)
    if found.reason is not None:
        eac["reason"] = found.reason
    cpis = [(u.number, r) for u, r in history if r.cpi is not None][-forecast.TREND_WINDOW :]
    direction = forecast.cpi_trend([r for _, r in cpis])
    if direction is None:
        trend = _unavailable("cpi_trend")
    else:
        used.update(n for n, _ in cpis)
        trend = _entry("cpi_trend", [n for n, _ in cpis], direction=direction)
    return {"eac": eac, "cpi_trend": trend}, found.low, found.high


SNAPSHOT_TOOLS: Final[dict[str, PmoTool]] = {
    t.spec.name: t
    for t in (
        tool(
            "get_project_snapshot",
            "The project at a glance: days late against the baseline, earned value, deadlines, "
            "other side's periods, correspondence, change records, links, a one-line forecast "
            "(finish P50/P80, the EAC range when cost is visible) and the gaps in the data. "
            "Start here for a status question. Attaches a KPI card and a finish trend chart.",
            get_project_snapshot,
            object_schema(),
        ),
        tool(
            "get_forecast",
            "Projections of the finish (earned schedule, slip trend, a P50/P80 range from the "
            "observed slips) and, when cost is visible, of the cost (EAC by three methods and "
            "the CPI trend). Each is labelled a projection with its method and the updates it "
            "used; one that cannot be worked out says why. Attaches a forecast chart.",
            get_forecast,
            object_schema(),
        ),
    )
}
