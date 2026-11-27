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
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any, Final, Literal

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.pmo.cost import ElementAmounts, element_amounts, element_amounts_many
from app.pmo.links import LinkView, confirmed_links
from app.pmo.models import PmoLink
from app.pmo.reasons import CpiReason, EvReason
from app.pmo.schedule import current_baseline, latest_update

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


def _codes_by_element(links: Iterable[LinkView | PmoLink]) -> dict[uuid.UUID, list[str]]:
    codes: dict[uuid.UUID, list[str]] = defaultdict(list)
    for link in links:
        assert link.cost_element_id is not None and link.activity_code is not None
        if link.activity_code not in codes[link.cost_element_id]:
            codes[link.cost_element_id].append(link.activity_code)
    return codes


async def earned_value(session: AsyncSession, project_id: uuid.UUID) -> EvResult:
    """The project's earned value on the latest update's data date, or why it is not shown:
    ``no_schedule``, ``no_links``, ``no_baseline``, ``no_budget``, the first that applies."""
    latest = await latest_update(session, project_id)
    if latest is None:
        return _not_shown("no_schedule", None)
    data_date: datetime = (
        await session.execute(
            text("select data_date from schedule_updates where id = :u"), {"u": latest}
        )
    ).scalar_one()
    codes = _codes_by_element(await confirmed_links(session, project_id, "activity_cost_element"))
    if not codes:
        return _not_shown("no_links", data_date)
    baseline = await current_baseline(session, project_id)
    if baseline is None:
        return _not_shown("no_baseline", data_date)
    linked = sorted({code for element_codes in codes.values() for code in element_codes})
    progress = {
        row.code: row
        for row in await session.execute(
            text(
                "select code, status, percent_complete from schedule_activities "
                "where update_id = :u and code = any(:c)"
            ),
            {"u": latest, "c": linked},
        )
    }
    planned = {
        row.code: row
        for row in await session.execute(
            text(
                "select code, coalesce(target_start, early_start) as bl_start, "
                "coalesce(target_finish, early_finish) as bl_finish, original_duration_hours "
                "from schedule_activities where update_id = :u and code = any(:c)"
            ),
            {"u": baseline, "c": linked},
        )
    }
    loaded: dict[str, Decimal] = {
        row.code: row.cost
        for row in await session.execute(
            text(
                "select a.code, coalesce(sum(s.target_cost), 0) as cost "
                "from schedule_assignments s join schedule_activities a "
                "on a.update_id = s.update_id and a.source_id = s.activity_source_id "
                "where s.update_id = :u and a.code = any(:c) group by a.code"
            ),
            {"u": latest, "c": linked},
        )
    }
    amounts, lines_left_out = await element_amounts(
        session, project_id, list(codes), data_date.date()
    )
    return _result_of(data_date, codes, progress, planned, loaded, amounts, lines_left_out)


async def earned_values(
    session: AsyncSession, project_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, EvResult]:
    """``earned_value`` of each project: the same figures, read with a fixed number of queries
    whatever the number of projects (the portfolio table)."""
    ids = list(project_ids)
    results: dict[uuid.UUID, EvResult] = {}
    latest = {
        row.project_id: row
        for row in await session.execute(
            text(
                "select distinct on (project_id) project_id, id, data_date from schedule_updates"
                " where project_id = any(:ps) order by project_id, data_date desc"
            ),
            {"ps": ids},
        )
    }
    results.update({p: _not_shown("no_schedule", None) for p in ids if p not in latest})
    linked_rows = (
        await session.execute(
            select(PmoLink)
            .where(
                PmoLink.project_id.in_(list(latest)),
                PmoLink.kind == "activity_cost_element",
                PmoLink.status == "confirmed",
            )
            .order_by(PmoLink.decided_at, PmoLink.id)
        )
    ).scalars()
    by_project: dict[uuid.UUID, list[PmoLink]] = defaultdict(list)
    for link in linked_rows:
        by_project[link.project_id].append(link)
    codes = {p: _codes_by_element(by_project.get(p, [])) for p in latest}
    for p, row in latest.items():
        if not codes[p]:
            results[p] = _not_shown("no_links", row.data_date)
    linked_projects = [p for p in latest if codes[p]]
    baseline = {
        row.project_id: row.id
        for row in await session.execute(
            text(
                "select project_id, id from schedule_updates"
                " where project_id = any(:ps) and is_baseline"
            ),
            {"ps": linked_projects},
        )
    }
    for p in linked_projects:
        if p not in baseline:
            results[p] = _not_shown("no_baseline", latest[p].data_date)
    todo = [p for p in linked_projects if p in baseline]
    if not todo:
        return results
    every_code = sorted({c for p in todo for cs in codes[p].values() for c in cs})
    progress: dict[uuid.UUID, dict[str, Any]] = defaultdict(dict)
    for row in await session.execute(
        text(
            "select update_id, code, status, percent_complete from schedule_activities"
            " where update_id = any(:u) and code = any(:c)"
        ),
        {"u": [latest[p].id for p in todo], "c": every_code},
    ):
        progress[row.update_id][row.code] = row
    planned: dict[uuid.UUID, dict[str, Any]] = defaultdict(dict)
    for row in await session.execute(
        text(
            "select update_id, code, coalesce(target_start, early_start) as bl_start, "
            "coalesce(target_finish, early_finish) as bl_finish, original_duration_hours "
            "from schedule_activities where update_id = any(:u) and code = any(:c)"
        ),
        {"u": [baseline[p] for p in todo], "c": every_code},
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
        {"u": [latest[p].id for p in todo], "c": every_code},
    ):
        loaded[row.update_id][row.code] = row.cost
    amounts = await element_amounts_many(
        session, {p: (latest[p].data_date.date(), list(codes[p])) for p in todo}
    )
    for p in todo:
        results[p] = _result_of(
            latest[p].data_date,
            codes[p],
            progress[latest[p].id],
            planned[baseline[p]],
            loaded[latest[p].id],
            amounts[p][0],
            amounts[p][1],
        )
    return results
