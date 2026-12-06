"""Payment periods of a project's escalation setup: typed, uploaded as CSV, or proposed from
PMO cost lines (a proposal only: nothing is written until the user saves it)."""

from datetime import date
from decimal import Decimal
from typing import Final, Literal

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import func

from app.audit import record_event
from app.auth import CurrentUser
from app.escalation.calc import first_of_month
from app.escalation.errors import EscalationError
from app.escalation.models import EscalationContract, EscalationPeriod
from app.escalation.schemas import PeriodIn, PmoProposal, ValuesSaved
from app.pmo.models import CostLine
from app.projects.models import Project

MAX_PERIODS: Final = 2000
_MONEY: Final = Decimal("0.0001")


def _no_duplicates(rows: list[PeriodIn]) -> None:
    months = [r.month for r in rows]
    if len(set(months)) != len(months):
        raise EscalationError(422, "duplicate_month")


async def save_periods(
    session: AsyncSession, user: CurrentUser, contract: EscalationContract, rows: list[PeriodIn]
) -> None:
    """Replace the whole list of periods."""
    _no_duplicates(rows)
    await session.execute(
        delete(EscalationPeriod).where(EscalationPeriod.contract_id == contract.id)
    )
    for row in rows:
        session.add(
            EscalationPeriod(
                tenant_id=user.tenant_id,
                contract_id=contract.id,
                month=row.month,
                amount=row.amount.quantize(_MONEY),
                source=row.source,
                note=row.note,
            )
        )
    await session.flush()
    await record_event(
        session,
        user,
        "escalation.periods_saved",
        "escalation_contract",
        str(contract.id),
        data={"contract_id": str(contract.id), "count": len(rows)},
    )


async def upsert_periods(
    session: AsyncSession,
    user: CurrentUser,
    contract: EscalationContract,
    rows: list[PeriodIn],
    *,
    source: Literal["csv"],
) -> ValuesSaved:
    """Add or update the given months and leave the others alone. Only rows that change count
    as updated; a row without a note keeps the note it had."""
    _no_duplicates(rows)
    existing = {
        p.month: p
        for p in (
            await session.execute(
                select(EscalationPeriod).where(
                    EscalationPeriod.contract_id == contract.id,
                    EscalationPeriod.month.in_([r.month for r in rows]),
                )
            )
        ).scalars()
    }
    created = updated = 0
    for row in rows:
        amount = row.amount.quantize(_MONEY)
        current = existing.get(row.month)
        if current is None:
            session.add(
                EscalationPeriod(
                    tenant_id=user.tenant_id,
                    contract_id=contract.id,
                    month=row.month,
                    amount=amount,
                    source=source,
                    note=row.note,
                )
            )
            created += 1
            continue
        note = row.note if row.note is not None else current.note
        if current.amount == amount and current.source == source and current.note == note:
            continue
        current.amount = amount
        current.source = source
        current.note = note
        current.updated_at = func.now()
        updated += 1
    await session.flush()
    await record_event(
        session,
        user,
        "escalation.periods_uploaded",
        "escalation_contract",
        str(contract.id),
        data={"contract_id": str(contract.id), "created": created, "updated": updated},
    )
    return ValuesSaved(created=created, updated=updated)


async def pmo_proposal(
    session: AsyncSession, project: Project, contract: EscalationContract
) -> PmoProposal:
    """The amount invoiced per month, from the project's current PMO cost lines.

    A contractor invoices the employer (customer invoices); an employer or its agent is invoiced
    by the contractor (supplier invoices, narrowed to the contract's ``pmo_party`` when set,
    compared without regard to case). Only lines in the contract's currency are summed; the
    others are counted. A month that nets below zero (credit notes) is left out and listed in
    ``skipped_negative_months``; a zero month stays. Nothing is written.
    """
    contractor = project.contract_role == "contractor"
    query = select(CostLine.posting_date, CostLine.amount_project, CostLine.project_currency).where(
        CostLine.project_id == project.id,
        CostLine.superseded_at.is_(None),
        CostLine.flag.is_(None),
        CostLine.amount_project.is_not(None),
        CostLine.kind == ("customer_invoice" if contractor else "supplier_invoice"),
    )
    if not contractor and contract.pmo_party:
        query = query.where(func.lower(CostLine.party) == func.lower(contract.pmo_party))
    totals: dict[date, Decimal] = {}
    skipped = 0
    for posted, amount, currency in (await session.execute(query)).all():
        assert amount is not None  # filtered in the query
        if currency != contract.currency:
            skipped += 1
            continue
        month = first_of_month(posted)
        totals[month] = totals.get(month, Decimal(0)) + amount
    return PmoProposal(
        rows=[
            PeriodIn(month=month, amount=total.quantize(_MONEY), source="pmo")
            for month, total in sorted(totals.items())
            if total >= 0
        ],
        skipped_other_currency=skipped,
        skipped_negative_months=sorted(m for m, total in totals.items() if total < 0),
    )
