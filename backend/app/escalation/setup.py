"""The escalation setup of a project: contract figures, formula, threshold and cap."""

import uuid
from decimal import Decimal
from typing import Final, cast

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import func

from app.audit import record_event
from app.auth import CurrentUser
from app.escalation.calc import FormulaError, Mode, check_formula, default_base_month
from app.escalation.errors import EscalationError
from app.escalation.models import (
    EscalationContract,
    EscalationFormulaItem,
    EscalationPeriod,
    EscalationSeries,
)
from app.escalation.schemas import (
    ContractIn,
    ContractView,
    Currency,
    EscalationView,
    ItemView,
    PeriodRow,
    PeriodSource,
    Wording,
)
from app.projects.models import Project

_MONEY: Final = Decimal("0.0001")
_WEIGHT: Final = Decimal("0.0001")
_PERCENT: Final = Decimal("0.01")


async def load_project(session: AsyncSession, project_id: uuid.UUID) -> Project:
    """The project, or 404 ``project_not_found`` (also for another tenant's project)."""
    project = (
        await session.execute(select(Project).where(Project.id == project_id))
    ).scalar_one_or_none()
    if project is None:
        raise EscalationError(404, "project_not_found")
    return project


async def find_contract(
    session: AsyncSession, project_id: uuid.UUID, *, lock: bool = False
) -> EscalationContract | None:
    query = select(EscalationContract).where(EscalationContract.project_id == project_id)
    if lock:
        query = query.with_for_update()
    return (await session.execute(query)).scalar_one_or_none()


async def require_contract(
    session: AsyncSession, project_id: uuid.UUID, *, lock: bool = False
) -> EscalationContract:
    """The project's setup, or 409 ``setup_required``."""
    contract = await find_contract(session, project_id, lock=lock)
    if contract is None:
        raise EscalationError(409, "setup_required")
    return contract


def _percent(value: Decimal | None) -> Decimal | None:
    return None if value is None else value.quantize(_PERCENT)


async def save_contract(
    session: AsyncSession, user: CurrentUser, project_id: uuid.UUID, body: ContractIn
) -> EscalationContract:
    """Create or update the setup and replace its formula items. Everything is checked before
    the first write, so a refused formula leaves what was stored untouched."""
    if (body.threshold_pct is None) != (body.threshold_mode is None):
        raise EscalationError(422, "threshold_mode_mismatch")
    if body.base_month is not None:
        base_month = body.base_month
    elif body.tender_date is not None:
        base_month = default_base_month(body.tender_date)
    else:
        raise EscalationError(422, "base_month_required")
    weights = [(item.series_id, item.weight.quantize(_WEIGHT)) for item in body.items]
    fixed = body.fixed_portion.quantize(_WEIGHT)
    try:
        check_formula(fixed, weights)
    except FormulaError as exc:
        raise EscalationError(422, exc.code) from None
    found = set(
        (
            await session.execute(
                select(EscalationSeries.id).where(
                    EscalationSeries.id.in_([sid for sid, _ in weights])
                )
            )
        )
        .scalars()
        .all()
    )
    if found != {sid for sid, _ in weights}:
        raise EscalationError(422, "series_not_found")

    await load_project(session, project_id)
    contract = await find_contract(session, project_id, lock=True)
    if contract is None:
        contract = EscalationContract(
            tenant_id=user.tenant_id, project_id=project_id, created_by=user.user_id
        )
        session.add(contract)
    else:
        contract.updated_at = func.now()
    contract.currency = body.currency
    contract.contract_value = body.contract_value.quantize(_MONEY)
    contract.completion_date = body.completion_date
    contract.tender_date = body.tender_date
    contract.base_month = base_month
    contract.lag_months = body.lag_months
    contract.fixed_portion = fixed
    contract.threshold_pct = _percent(body.threshold_pct)
    contract.threshold_mode = body.threshold_mode
    contract.cap_pct = _percent(body.cap_pct)
    contract.pmo_party = (body.pmo_party or "").strip() or None
    await session.flush()
    await session.execute(
        delete(EscalationFormulaItem).where(EscalationFormulaItem.contract_id == contract.id)
    )
    for position, (item, (series_id, weight)) in enumerate(zip(body.items, weights, strict=True)):
        session.add(
            EscalationFormulaItem(
                tenant_id=user.tenant_id,
                contract_id=contract.id,
                position=position,
                series_id=series_id,
                weight=weight,
                label=(item.label or "").strip() or None,
            )
        )
    await session.flush()
    await record_event(
        session,
        user,
        "escalation.contract_saved",
        "escalation_contract",
        str(contract.id),
        data={
            "contract_id": str(contract.id),
            "fixed_portion": str(fixed),
            "weights": {str(sid): str(w) for sid, w in weights},
            "threshold_pct": None
            if contract.threshold_pct is None
            else str(contract.threshold_pct),
            "threshold_mode": contract.threshold_mode,
            "cap_pct": None if contract.cap_pct is None else str(contract.cap_pct),
            "lag_months": contract.lag_months,
            "base_month": base_month.isoformat(),
        },
    )
    return contract


def wording_for(project: Project) -> Wording:
    return "claimable" if project.contract_role == "contractor" else "exposure"


async def setup_view(
    session: AsyncSession, project: Project, contract: EscalationContract, *, pmo_available: bool
) -> EscalationView:
    """The setup and its periods, without results (those are computed by the results view)."""
    rows = (
        await session.execute(
            select(EscalationFormulaItem, EscalationSeries)
            .join(EscalationSeries, EscalationSeries.id == EscalationFormulaItem.series_id)
            .where(EscalationFormulaItem.contract_id == contract.id)
            .order_by(EscalationFormulaItem.position)
        )
    ).all()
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
    return EscalationView(
        contract=ContractView(
            id=contract.id,
            currency=cast(Currency, contract.currency),
            contract_value=contract.contract_value,
            completion_date=contract.completion_date,
            tender_date=contract.tender_date,
            base_month=contract.base_month,
            lag_months=contract.lag_months,
            fixed_portion=contract.fixed_portion,
            threshold_pct=contract.threshold_pct,
            threshold_mode=cast(Mode | None, contract.threshold_mode),
            cap_pct=contract.cap_pct,
            pmo_party=contract.pmo_party,
            periods=[
                PeriodRow(
                    month=p.month,
                    amount=p.amount,
                    source=cast(PeriodSource, p.source),
                    note=p.note,
                )
                for p in periods
            ],
        ),
        items=[
            ItemView(
                series_id=item.series_id,
                name_en=series.name_en,
                name_ar=series.name_ar,
                weight=item.weight,
                label=item.label,
            )
            for item, series in rows
        ],
        results=None,
        warnings=[],
        wording=wording_for(project),
        pmo_available=pmo_available,
    )
