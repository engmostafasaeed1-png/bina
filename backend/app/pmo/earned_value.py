"""Earned value (PV, EV, AC, SPI, CPI) of a project's schedule and cost.

It is computed only where P6 activities are linked to cost elements (confirmed
``activity_cost_element`` links) and a budget or cost-loaded figure exists; otherwise the result
says why it is not shown (``EvReason``). It is computed the same way whatever the project's
contract role.

Per element with a BAC (budget at completion), EV and PV are the BAC times the weighted earned
and planned share of its linked activities. The weights are the baseline original durations
(equal weights when they sum to zero). The planned share of an activity grows linearly in time
between its baseline start and finish. Activities without both baseline dates, and linked codes
missing from the latest update, are left out of both and counted. The P6 cost loading of an
activity is split equally among the n linked elements that have no ERP budget line (target_cost / n
to each of their BACs; an element with an ERP budget takes none), so the project's BAC counts
each activity's cost at most once. AC is the element's
current actual cost posted up to the data date, counted lines only: lines with no project
amount, or in another currency than the project's, are left out of AC and BAC alike and counted
in ``lines_left_out``. Amounts are rounded to 4 places, SPI and CPI to 2 (half even).
"""

import uuid
from collections import Counter, defaultdict
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any, Final, Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.pmo.cost import ElementAmounts, element_amounts_many
from app.pmo.links import LinkView, confirmed_links_many
from app.pmo.reasons import CpiReason, EvReason
from app.pmo.schedule import (
    UpdateView,
    current_baselines_many,
    latest_updates_many,
    list_updates,
)

BacSource = Literal["erp_budget", "p6_cost_loading"]
ResultBacSource = Literal["erp_budget", "p6_cost_loading", "mixed"]

AMOUNT: Final = Decimal("0.0001")
RATIO: Final = Decimal("0.01")
_MICROSECOND: Final = timedelta(microseconds=1)


@dataclass
class EvActivity:
    """A linked activity: progress from the latest update, dates and weight from the baseline."""

    code: str
    percent: Decimal
    complete: bool
    weight_hours: Decimal
    bl_start: datetime | None
    bl_finish: datetime | None


@dataclass
class EvElement:
    cost_element_id: uuid.UUID
    bac: Decimal | None
    bac_source: BacSource | None
    actual_to_date: Decimal
    activities: list[EvActivity]


@dataclass
class EvResult:
    shown: bool
    reason: EvReason | None
    data_date: datetime | None
    pv: Decimal | None
    ev: Decimal | None
    ac: Decimal | None
    spi: Decimal | None
    cpi: Decimal | None
    cpi_reason: CpiReason | None
    elements_counted: int  # linked elements with a BAC and an activity in the baseline
    elements_left_out: int  # linked elements without a BAC or any activity in the baseline
    not_in_baseline: int  # distinct activities of elements with a BAC lacking baseline dates
    # The BAC of the counted elements, and where it came from ("mixed": some from each).
    bac: Decimal | None = None
    bac_source: ResultBacSource | None = None
    # Distinct linked activity codes missing from the latest update: left out of PV and EV.
    activities_left_out: int = 0
    # The budget and actual cost lines of linked elements left out of BAC and AC, by
    # "<kind>.<reason>" (as the cost screen counts them).
    lines_left_out: dict[str, int] = field(default_factory=dict)


def without_cost(ev: EvResult) -> EvResult:
    """``ev`` for a reader who sees no cost (``app.roles.sees_cost``): the money (PV, EV, AC,
    BAC and where it came from, CPI and why it is missing, the left-out cost lines) is taken
    out; SPI, the data date, the reason and the counts stay."""
    return replace(
        ev,
        ac=None,
        cpi=None,
        cpi_reason=None,
        bac=None,
        bac_source=None,
        ev=None,
        pv=None,
        lines_left_out={},
    )


def _not_shown(
    reason: EvReason, data_date: datetime | None, elements_left_out: int = 0
) -> EvResult:
    return EvResult(
        shown=False,
        reason=reason,
        data_date=data_date,
        pv=None,
        ev=None,
        ac=None,
        spi=None,
        cpi=None,
        cpi_reason=None,
        elements_counted=0,
        elements_left_out=elements_left_out,
        not_in_baseline=0,
    )


def _planned_share(activity: EvActivity, data_date: datetime) -> Decimal:
    """0 before the baseline start, 1 at or after the baseline finish, linear in between."""
    assert activity.bl_start is not None and activity.bl_finish is not None
    if data_date >= activity.bl_finish:
        return Decimal(1)
    if data_date <= activity.bl_start:
        return Decimal(0)
    elapsed = (data_date - activity.bl_start) // _MICROSECOND
    return Decimal(elapsed) / Decimal((activity.bl_finish - activity.bl_start) // _MICROSECOND)


def _ratio(numerator: Decimal, denominator: Decimal) -> Decimal:
    return (numerator / denominator).quantize(RATIO, rounding=ROUND_HALF_EVEN)


def compute_ev(data_date: datetime, elements: list[EvElement]) -> EvResult:
    """Earned value of ``elements`` on ``data_date``; ``no_budget`` when none has a BAC, and
    ``no_counted_elements`` when no element with a BAC has an activity in the baseline."""
    if all(e.bac is None for e in elements):
        return _not_shown("no_budget", data_date, elements_left_out=len(elements))
    pv = ev = ac = bac = Decimal(0)
    counted = left_out = 0
    unplanned: set[str] = set()
    sources: set[BacSource] = set()
    for element in elements:
        if element.bac is None:
            left_out += 1
            continue
        planned = [
            a for a in element.activities if a.bl_start is not None and a.bl_finish is not None
        ]
        unplanned.update(a.code for a in element.activities if a not in planned)
        if not planned:
            left_out += 1
            continue
        equal = sum(a.weight_hours for a in planned) == 0
        weighted = [(Decimal(1) if equal else a.weight_hours, a) for a in planned]
        total = sum((w for w, _ in weighted), Decimal(0))
        earned = sum(
            (w * (Decimal(1) if a.complete else a.percent / 100) for w, a in weighted), Decimal(0)
        )
        due = sum((w * _planned_share(a, data_date) for w, a in weighted), Decimal(0))
        ev += element.bac * earned / total
        pv += element.bac * due / total
        ac += element.actual_to_date
        bac += element.bac
        if element.bac_source is not None:
            sources.add(element.bac_source)
        counted += 1
    if counted == 0:
        result = _not_shown("no_counted_elements", data_date, elements_left_out=left_out)
        result.not_in_baseline = len(unplanned)
        return result
    return EvResult(
        shown=True,
        reason=None,
        data_date=data_date,
        pv=pv.quantize(AMOUNT, rounding=ROUND_HALF_EVEN),
        ev=ev.quantize(AMOUNT, rounding=ROUND_HALF_EVEN),
        ac=ac.quantize(AMOUNT, rounding=ROUND_HALF_EVEN),
        spi=_ratio(ev, pv) if pv > 0 else None,
        cpi=_ratio(ev, ac) if ac > 0 else None,
        cpi_reason=None if ac > 0 else "no_actuals",
        elements_counted=counted,
        elements_left_out=left_out,
        not_in_baseline=len(unplanned),
        bac=bac.quantize(AMOUNT, rounding=ROUND_HALF_EVEN),
        bac_source=sources.pop() if len(sources) == 1 else "mixed",
    )


def _result_of(
    data_date: datetime,
    codes: dict[uuid.UUID, list[str]],
    progress: Mapping[str, Any],
    planned: Mapping[str, Any],
    loaded: Mapping[str, Decimal],
    amounts: dict[uuid.UUID, ElementAmounts],
    lines_left_out: dict[str, int],
) -> EvResult:
    """The earned value from what was read: the one place it is worked out, for one project
    (``earned_value``) and for many (``earned_values``)."""
    linked = sorted({code for element_codes in codes.values() for code in element_codes})
    # An activity's P6 cost is shared equally among the linked elements without an ERP budget
    # (only they take their BAC from P6 cost loading); with an ERP budget it takes none.
    shares = Counter(
        code
        for element_id, element_codes in codes.items()
        if amounts[element_id].budget is None
        for code in element_codes
    )
    elements = []
    for element_id, element_codes in codes.items():
        activities = []
        for code in element_codes:
            now, base = progress.get(code), planned.get(code)
            if now is None:  # not in the latest update: no progress to read (counted below)
                continue
            activities.append(
                EvActivity(
                    code=code,
                    percent=now.percent_complete or Decimal(0),
                    complete=now.status == "complete",
                    weight_hours=Decimal(0)
                    if base is None
                    else base.original_duration_hours or Decimal(0),
                    bl_start=None if base is None else base.bl_start,
                    bl_finish=None if base is None else base.bl_finish,
                )
            )
        budget = amounts[element_id].budget
        cost_loaded = (
            sum((loaded.get(code, Decimal(0)) / shares[code] for code in element_codes), Decimal(0))
            if budget is None
            else Decimal(0)
        )
        bac: Decimal | None
        source: BacSource | None
        if budget is not None:
            bac, source = budget, "erp_budget"
        elif cost_loaded > 0:
            bac, source = cost_loaded, "p6_cost_loading"
        else:
            bac, source = None, None
        elements.append(
            EvElement(
                cost_element_id=element_id,
                bac=bac,
                bac_source=source,
                actual_to_date=amounts[element_id].actual,
                activities=activities,
            )
        )
    result = compute_ev(data_date, elements)
    result.activities_left_out = sum(1 for code in linked if code not in progress)
    result.lines_left_out = lines_left_out  # also when no_budget: a budget may be all left out
    return result


def _codes_by_element(links: Iterable[LinkView]) -> dict[uuid.UUID, list[str]]:
    codes: dict[uuid.UUID, list[str]] = defaultdict(list)
    for link in links:
        assert link.cost_element_id is not None and link.activity_code is not None
        if link.activity_code not in codes[link.cost_element_id]:
            codes[link.cost_element_id].append(link.activity_code)
    return codes


async def earned_value(session: AsyncSession, project_id: uuid.UUID) -> EvResult:
    """The project's earned value on the latest update's data date, or why it is not shown:
    ``no_schedule``, ``no_links``, ``no_baseline``, ``no_budget``, the first that applies."""
    return (await earned_values(session, [project_id]))[project_id]


async def earned_values(
    session: AsyncSession, project_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, EvResult]:
    """``earned_value`` of each project: the same figures, read with a fixed number of queries
    whatever the number of projects (the portfolio table)."""
    ids = list(project_ids)
    results: dict[uuid.UUID, EvResult] = {}
    latest = await latest_updates_many(session, ids)
    results.update({p: _not_shown("no_schedule", None) for p in ids if p not in latest})
    links = await confirmed_links_many(session, list(latest), "activity_cost_element")
    codes = {p: _codes_by_element(links[p]) for p in latest}
    for p, newest in latest.items():
        if not codes[p]:
            results[p] = _not_shown("no_links", newest.data_date)
    linked_projects = [p for p in latest if codes[p]]
    baseline = await current_baselines_many(session, linked_projects)
    for p in linked_projects:
        if p not in baseline:
            results[p] = _not_shown("no_baseline", latest[p].data_date)
    targets = {
        p: _Target(latest[p].id, latest[p].data_date, codes[p], baseline[p])
        for p in linked_projects
        if p in baseline
    }
    results.update(await _results_of_targets(session, targets))
    return results


@dataclass
class _Target:
    """What to work out earned value for: an update (its progress and data date), the linked
    activity codes of each element and the update that is the project's baseline."""

    update_id: uuid.UUID
    data_date: datetime
    codes: dict[uuid.UUID, list[str]]
    baseline_id: uuid.UUID


async def _results_of_targets(
    session: AsyncSession, targets: Mapping[uuid.UUID, _Target]
) -> dict[uuid.UUID, EvResult]:
    """The earned value of each project (key) on its target's update and data date, read with a
    fixed number of queries: the one loader behind the latest figure (``earned_values``) and the
    history (``earned_value_history``)."""
    if not targets:
        return {}
    every_code = sorted({c for t in targets.values() for cs in t.codes.values() for c in cs})
    progress: dict[uuid.UUID, dict[str, Any]] = defaultdict(dict)
    for row in await session.execute(
        text(
            "select update_id, code, status, percent_complete from schedule_activities"
            " where update_id = any(:u) and code = any(:c)"
        ),
        {"u": [t.update_id for t in targets.values()], "c": every_code},
    ):
        progress[row.update_id][row.code] = row
    planned: dict[uuid.UUID, dict[str, Any]] = defaultdict(dict)
    for row in await session.execute(
        text(
            "select update_id, code, coalesce(target_start, early_start) as bl_start, "
            "coalesce(target_finish, early_finish) as bl_finish, original_duration_hours "
            "from schedule_activities where update_id = any(:u) and code = any(:c)"
        ),
        {"u": [t.baseline_id for t in targets.values()], "c": every_code},
    ):
        planned[row.update_id][row.code] = row
    loaded: dict[uuid.UUID, dict[str, Decimal]] = defaultdict(dict)
    for row in await session.execute(
        text(
            "select s.update_id, a.code, coalesce(sum(s.target_cost), 0) as cost "
            "from schedule_assignments s join schedule_activities a "
            "on a.update_id = s.update_id and a.source_id = s.activity_source_id "
            "where s.update_id = any(:u) and a.code = any(:c) group by s.update_id, a.code"
        ),
        {"u": [t.update_id for t in targets.values()], "c": every_code},
    ):
        loaded[row.update_id][row.code] = row.cost
    amounts = await element_amounts_many(
        session, {p: (t.data_date.date(), list(t.codes)) for p, t in targets.items()}
    )
    return {
        p: _result_of(
            t.data_date,
            t.codes,
            progress[t.update_id],
            planned[t.baseline_id],
            loaded[t.update_id],
            amounts[p][0],
            amounts[p][1],
        )
        for p, t in targets.items()
    }


async def earned_value_history(
    session: AsyncSession, project_id: uuid.UUID
) -> list[tuple[UpdateView, EvResult]]:
    """The earned value on each non-baseline update's data date, oldest first, by the same rules
    as ``earned_value`` (that update's progress, the current baseline, the links as they stand
    now, actual cost posted up to its data date). Empty without links or a baseline; an update
    whose result is not shown (no budget) is kept with its reason."""
    updates = [u for u in await list_updates(session, project_id) if not u.is_baseline]
    if not updates:
        return []
    links = (await confirmed_links_many(session, [project_id], "activity_cost_element"))[project_id]
    codes = _codes_by_element(links)
    baseline = (await current_baselines_many(session, [project_id])).get(project_id)
    if not codes or baseline is None:
        return []
    history: list[tuple[UpdateView, EvResult]] = []
    for update in updates:
        target = _Target(update.id, update.data_date, codes, baseline)
        found = await _results_of_targets(session, {project_id: target})
        history.append((update, found[project_id]))
    return history
