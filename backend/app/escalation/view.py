"""The results view of a project's escalation: the setup plus the calculation per period, the
cumulative, the forecast, the warnings and the link to the claims tool. Computed on every read;
nothing derived is stored."""

import uuid
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Final, Literal, cast
from zoneinfo import ZoneInfo

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import CurrentUser
from app.escalation import setup
from app.escalation.calc import (
    Calculation,
    Formula,
    IndexPoint,
    Mode,
    PeriodInput,
    Status,
    Values,
    add_months,
    calculate,
)
from app.escalation.models import (
    EscalationContract,
    EscalationFormulaItem,
    EscalationIndexValue,
    EscalationPeriod,
    EscalationSeries,
)
from app.escalation.schemas import (
    EscalationView,
    ForecastView,
    PeriodView,
    RatioSeries,
    ResultsView,
    SuggestionView,
    WarningView,
)
from app.escalation.warnings import warnings_for
from app.licensing import state
from app.licensing.catalogue import READABLE_WHEN_DROPPED
from app.notices.claims import DEVELOPER_ROLES
from app.projects.models import Project

RIYADH: Final = ZoneInfo("Asia/Riyadh")
_HUNDRED: Final = Decimal(100)
_RATIO_PLACES: Final = Decimal("0.000001")
_PERCENT: Final = Decimal("0.01")


def riyadh_today() -> date:
    return datetime.now(UTC).astimezone(RIYADH).date()


async def load_inputs(
    session: AsyncSession, contract: EscalationContract
) -> tuple[Formula, Values, list[PeriodInput]]:
    """The calculation's inputs as stored: the formula (items in display order), the index
    values of its series and the payment periods."""
    items = (
        (
            await session.execute(
                select(EscalationFormulaItem)
                .where(EscalationFormulaItem.contract_id == contract.id)
                .order_by(EscalationFormulaItem.position)
            )
        )
        .scalars()
        .all()
    )
    formula = Formula(
        fixed=contract.fixed_portion,
        weights={item.series_id: item.weight for item in items},
        base_month=contract.base_month,
        lag_months=contract.lag_months,
        threshold_pct=contract.threshold_pct,
        threshold_mode=cast(Mode | None, contract.threshold_mode),
        cap_pct=contract.cap_pct,
        contract_value=contract.contract_value,
        completion_date=contract.completion_date,
    )
    values: dict[uuid.UUID, dict[date, IndexPoint]] = {item.series_id: {} for item in items}
    rows = (
        (
            await session.execute(
                select(EscalationIndexValue).where(EscalationIndexValue.series_id.in_(list(values)))
            )
        )
        .scalars()
        .all()
    )
    for row in rows:
        values[row.series_id][row.month] = IndexPoint(
            row.value, cast(Status, row.status), row.provisional_value
        )
    periods = (
        (
            await session.execute(
                select(EscalationPeriod)
                .where(EscalationPeriod.contract_id == contract.id)
                .order_by(EscalationPeriod.month)
            )
        )
        .scalars()
        .all()
    )
    return formula, values, [PeriodInput(p.month, p.amount) for p in periods]


def _ratio(values: Values, sid: uuid.UUID, base: date, month: date) -> Decimal | None:
    series = values.get(sid, {})
    now, then = series.get(month), series.get(base)
    if now is None or then is None:
        return None
    return (now.value / then.value).quantize(_RATIO_PLACES, rounding=ROUND_HALF_EVEN)


def _ratio_months(formula: Formula, values: Values, calc: Calculation) -> list[date]:
    """The months of the chart: from the base month (or an earlier index month) to the latest
    index month of a period or the latest stored value."""
    months = {formula.base_month}
    months.update(p.index_month for p in calc.periods)
    stored = [m for series in values.values() for m in series]
    if not calc.periods and stored:
        months.add(max(stored))
    start, end = min(months), max(months)
    out: list[date] = []
    while start <= end:
        out.append(start)
        start = add_months(start, 1)
    return out


def _results(formula: Formula, values: Values, calc: Calculation) -> ResultsView:
    latest = next((p for p in reversed(calc.periods) if p.pn is not None), None)
    cap_used = (
        None
        if calc.cap_amount is None
        else (abs(calc.cumulative) / calc.cap_amount * _HUNDRED).quantize(_PERCENT)
    )
    forecast = calc.forecast
    months = _ratio_months(formula, values, calc)
    return ResultsView(
        periods=[
            PeriodView(
                month=p.month,
                index_month=p.index_month,
                amount=p.amount,
                pn=p.pn,
                factor=p.factor,
                adjustment=p.adjustment,
                cumulative=p.cumulative,
                provisional=p.provisional,
                capped=p.capped,
                revision=p.revision,
                missing=list(p.missing),
                index_values={
                    sid: None
                    if (pt := values.get(sid, {}).get(p.index_month)) is None
                    else pt.value
                    for sid in formula.weights
                },
            )
            for p in calc.periods
        ],
        cumulative=calc.cumulative,
        cap_amount=calc.cap_amount,
        cap_used_pct=cap_used,
        forecast=ForecastView(
            remaining_value=forecast.remaining_value,
            months=forecast.months,
            monthly_amount=forecast.monthly_amount,
            pn=forecast.pn,
            adjustment=forecast.adjustment,
            provisional=forecast.provisional,
            exposure=forecast.exposure,
        ),
        latest_pn=None if latest is None else latest.pn,
        ratios=[
            RatioSeries(
                series_id=sid,
                points=[(m, _ratio(values, sid, formula.base_month, m)) for m in months],
            )
            for sid in formula.weights
        ],
    )


def claims_link_for(project: Project) -> str:
    """Where the claims work of this project's contract role is (the frontend prefixes the
    project path)."""
    return "contract?tab=claims" if project.contract_role in DEVELOPER_ROLES else "deadlines"


_SUGGEST_STATUS: Final[dict[str, Literal["pending", "ready", "skipped", "failed"]]] = {
    "queued": "pending",
    "running": "pending",
    "done": "ready",
    "skipped": "skipped",
    "failed": "failed",
}


async def suggestion_view(
    session: AsyncSession, contract: EscalationContract
) -> SuggestionView | None:
    """The state of the latest "suggest from contract" job of the contract, with its proposal
    once ready; ``None`` when none was ever asked for."""
    status = (
        await session.execute(
            text(
                "select status from jobs where kind = 'escalation_suggest' and ref_id = :c "
                "order by created_at desc limit 1"
            ),
            {"c": contract.id},
        )
    ).scalar_one_or_none()
    if status is None:
        return None
    shown = _SUGGEST_STATUS.get(status, "pending")
    if shown != "ready":
        return SuggestionView(status=shown)
    return SuggestionView(
        status="ready", suggestion=contract.suggestion, suggested_at=contract.suggested_at
    )


async def escalation_view(
    session: AsyncSession, user: CurrentUser, project_id: uuid.UUID, today: date
) -> EscalationView:
    """The full view of ``project_id``: setup, results, warnings and the claims link. Before
    the setup is saved: only the wording and the licence flags."""
    project = await setup.load_project(session, project_id)
    ent = await state.load_entitlements(session, user.tenant_id)
    pmo_available = "pmo" in ent.licensed
    contract = await setup.find_contract(session, project_id)
    if contract is None:
        return EscalationView(
            contract=None,
            items=[],
            results=None,
            warnings=[],
            wording=setup.wording_for(project),
            pmo_available=pmo_available,
        )

    view = await setup.setup_view(session, project, contract, pmo_available=pmo_available)
    formula, values, periods = await load_inputs(session, contract)
    calc = calculate(formula, values, periods, today)
    for item in view.items:
        base = values.get(item.series_id, {}).get(formula.base_month)
        item.base_value = None if base is None else base.value

    names = {
        sid: name
        for sid, name in (
            await session.execute(
                select(EscalationSeries.id, EscalationSeries.name_en).where(
                    EscalationSeries.id.in_(list(formula.weights))
                )
            )
        ).all()
    }
    found = warnings_for(calc, formula, names)
    view.suggestion = await suggestion_view(session, contract)
    view.results = _results(formula, values, calc)
    view.warnings = [
        WarningView(code=w.kind, severity=w.severity, month=w.month, figures=dict(w.figures))
        for w in found
    ]
    notices_readable = "notices_claims" in ent.licensed or (
        "notices_claims" in READABLE_WHEN_DROPPED and "notices_claims" in ent.ever_licensed
    )
    if notices_readable and any(w.kind == "threshold_crossed" for w in found):
        view.claims_link = claims_link_for(project)
    return view
