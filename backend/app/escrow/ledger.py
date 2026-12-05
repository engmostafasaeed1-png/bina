"""Lists of the loaded units, buyers' payments and bank statement lines, and the confirmation of
a statement line against a draw. A ``q`` filter only narrows the list: its value is never echoed
back or logged. Statement descriptions are returned to the reader (their own bank data) and are
never written to the audit trail."""

import uuid
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import record_event
from app.auth import CurrentUser
from app.escrow import setup
from app.escrow.errors import EscrowError
from app.escrow.models import (
    EscrowAccount,
    EscrowDraw,
    EscrowPayment,
    EscrowStatementLine,
    EscrowUnit,
)
from app.escrow.money import suggest_matches
from app.escrow.schemas import PaymentView, StatementLineView, UnitView

LIST_LIMIT: Final = 1000


def _like(q: str) -> str:
    """A contains-pattern for ``q`` with its own ``%``, ``_`` and backslash taken literally."""
    escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


async def list_units(
    session: AsyncSession,
    account_id: uuid.UUID,
    q: str | None,
    status: str | None,
    limit: int,
    offset: int,
) -> list[UnitView]:
    query = select(EscrowUnit).where(EscrowUnit.account_id == account_id)
    if q:
        query = query.where(EscrowUnit.unit_ref.ilike(_like(q), escape="\\"))
    if status:
        query = query.where(EscrowUnit.status == status)
    rows = await session.execute(
        query.order_by(EscrowUnit.unit_ref, EscrowUnit.id).limit(limit).offset(offset)
    )
    return [
        UnitView(
            id=u.id,
            unit_ref=u.unit_ref,
            wbs_code=u.wbs_code,
            unit_type=u.unit_type,
            area_sqm=u.area_sqm,
            price=u.price,
            status=u.status,
            sale_date=u.sale_date,
            buyer_ref=u.buyer_ref,
        )
        for u in rows.scalars()
    ]


async def list_payments(
    session: AsyncSession,
    account_id: uuid.UUID,
    q: str | None,
    status: str | None,
    limit: int,
    offset: int,
) -> list[PaymentView]:
    """``status`` filters the payment kind (reservation, instalment, refund)."""
    query = select(EscrowPayment).where(EscrowPayment.account_id == account_id)
    if q:
        pattern = _like(q)
        query = query.where(
            EscrowPayment.unit_ref.ilike(pattern, escape="\\")
            | EscrowPayment.reference.ilike(pattern, escape="\\")
        )
    if status:
        query = query.where(EscrowPayment.kind == status)
    rows = await session.execute(
        query.order_by(EscrowPayment.paid_on.desc(), EscrowPayment.id).limit(limit).offset(offset)
    )
    return [
        PaymentView(
            id=p.id,
            unit_ref=p.unit_ref,
            paid_on=p.paid_on,
            amount=p.amount,
            kind=p.kind,
            reference=p.reference,
        )
        for p in rows.scalars()
    ]


async def list_statement(
    session: AsyncSession,
    account: EscrowAccount,
    q: str | None,
    status: str | None,
    limit: int,
    offset: int,
) -> list[StatementLineView]:
    """``status`` is ``matched`` (confirmed against a draw) or ``unmatched``. Each unmatched
    outgoing line carries the draw it probably paid (``suggested_draw_id``)."""
    query = select(EscrowStatementLine).where(EscrowStatementLine.account_id == account.id)
    if q:
        query = query.where(EscrowStatementLine.description.ilike(_like(q), escape="\\"))
    if status == "matched":
        query = query.where(EscrowStatementLine.draw_id.is_not(None))
    elif status == "unmatched":
        query = query.where(EscrowStatementLine.draw_id.is_(None))
    rows = await session.execute(
        query.order_by(
            EscrowStatementLine.posted_on.desc(),
            EscrowStatementLine.created_at.desc(),
            EscrowStatementLine.line_no.desc().nulls_last(),
            EscrowStatementLine.id.desc(),
        )
        .limit(limit)
        .offset(offset)
    )
    suggested = {m.line_id: m.draw_id for m in await suggest_matches(session, account)}
    return [
        StatementLineView(
            id=line.id,
            posted_on=line.posted_on,
            description=line.description,
            amount=line.amount,
            balance=line.balance,
            draw_id=line.draw_id,
            suggested_draw_id=suggested.get(line.id),
        )
        for line in rows.scalars()
    ]


def _line_view(line: EscrowStatementLine) -> StatementLineView:
    return StatementLineView(
        id=line.id,
        posted_on=line.posted_on,
        description=line.description,
        amount=line.amount,
        balance=line.balance,
        draw_id=line.draw_id,
    )


async def match_line(
    session: AsyncSession, user: CurrentUser, line_id: uuid.UUID, draw_id: uuid.UUID | None
) -> StatementLineView:
    """Confirm the line against ``draw_id`` (a draw of the same account), or clear it with
    ``None``. 404 ``statement_line_not_found``; 422 ``unknown_draw``, ``line_not_outgoing`` (a
    line of money in) and ``draw_not_payable`` (not approved or paid); 409 ``draw_already_matched``
    (taken by another line). Changes are audited with ids and the amount only."""
    line = (
        await session.execute(select(EscrowStatementLine).where(EscrowStatementLine.id == line_id))
    ).scalar_one_or_none()
    if line is None:
        raise EscrowError(404, "statement_line_not_found")
    account = (
        await session.execute(select(EscrowAccount).where(EscrowAccount.id == line.account_id))
    ).scalar_one()
    await setup.employer_project(session, account.project_id)
    await setup.lock_account(session, account.id)
    await session.refresh(line)
    if draw_id is not None:
        if line.amount >= 0:
            raise EscrowError(422, "line_not_outgoing")
        status = (
            await session.execute(
                select(EscrowDraw.status).where(
                    EscrowDraw.id == draw_id, EscrowDraw.account_id == account.id
                )
            )
        ).scalar_one_or_none()
        if status is None:
            raise EscrowError(422, "unknown_draw")
        if status not in ("approved", "paid"):
            raise EscrowError(422, "draw_not_payable")
        taken = (
            await session.execute(
                select(EscrowStatementLine.id).where(
                    EscrowStatementLine.draw_id == draw_id, EscrowStatementLine.id != line.id
                )
            )
        ).first()
        if taken is not None:
            raise EscrowError(409, "draw_already_matched")
    previous = line.draw_id
    if previous == draw_id:  # nothing changes: no write, no audit event
        return _line_view(line)
    line.draw_id = draw_id
    await session.flush()
    await record_event(
        session,
        user,
        "escrow.statement_line_matched" if draw_id is not None else "escrow.statement_line_cleared",
        "escrow_statement_line",
        str(line.id),
        data={
            "draw_id": None if draw_id is None else str(draw_id),
            "previous_draw_id": None if previous is None else str(previous),
            "amount": str(line.amount),
        },
    )
    return _line_view(line)
