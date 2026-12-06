"""Lists of the loaded units, buyers' payments and bank statement lines, the confirmation of
a statement line against a draw, and the corrections: undoing an escrow import, deleting one
payment or one statement line (ruling R22; audited with ids and counts only). A ``q`` filter
only narrows the list: its value is never echoed back or logged. Statement descriptions are
returned to the reader (their own bank data) and are never written to the audit trail."""

import uuid
from typing import Any, Final

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.expression import Executable

from app.audit import record_event
from app.auth import CurrentUser
from app.escrow import setup
from app.escrow.errors import EscrowError
from app.escrow.models import (
    EscrowAccount,
    EscrowDraw,
    EscrowPayment,
    EscrowPaymentImport,
    EscrowStatementLine,
    EscrowStatementLineImport,
    EscrowUnit,
)
from app.escrow.money import suggest_matches
from app.escrow.schemas import PaymentView, StatementLineView, UndoView, UnitView
from app.pmo.models import PmoImport, PmoImportFile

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


async def _account_of(session: AsyncSession, account_id: uuid.UUID) -> EscrowAccount:
    """The account, once its project is checked as the company's own as employer; its row lock
    is taken, so no import loads while rows are removed."""
    account = (
        await session.execute(select(EscrowAccount).where(EscrowAccount.id == account_id))
    ).scalar_one()
    await setup.employer_project(session, account.project_id)
    await setup.lock_account(session, account.id)
    return account


async def delete_payment(session: AsyncSession, user: CurrentUser, payment_id: uuid.UUID) -> None:
    """Delete one buyer payment (404 ``payment_not_found``)."""
    payment = (
        await session.execute(select(EscrowPayment).where(EscrowPayment.id == payment_id))
    ).scalar_one_or_none()
    if payment is None:
        raise EscrowError(404, "payment_not_found")
    await _account_of(session, payment.account_id)
    removed = await session.execute(
        delete(EscrowPayment).where(EscrowPayment.id == payment_id).returning(EscrowPayment.id)
    )
    if removed.first() is None:  # removed meanwhile
        raise EscrowError(404, "payment_not_found")
    await record_event(
        session,
        user,
        "escrow.payment_deleted",
        "escrow_payment",
        str(payment_id),
        data={"import_id": None if payment.import_id is None else str(payment.import_id)},
    )


async def delete_statement_line(
    session: AsyncSession, user: CurrentUser, line_id: uuid.UUID
) -> None:
    """Delete one bank statement line, and with it its match to a draw (404
    ``statement_line_not_found``). The description is never audited."""
    line = (
        await session.execute(select(EscrowStatementLine).where(EscrowStatementLine.id == line_id))
    ).scalar_one_or_none()
    if line is None:
        raise EscrowError(404, "statement_line_not_found")
    await _account_of(session, line.account_id)
    removed = await session.execute(
        delete(EscrowStatementLine)
        .where(EscrowStatementLine.id == line_id)
        .returning(EscrowStatementLine.draw_id)
    )
    row = removed.first()
    if row is None:
        raise EscrowError(404, "statement_line_not_found")
    await record_event(
        session,
        user,
        "escrow.statement_line_deleted",
        "escrow_statement_line",
        str(line_id),
        data={
            "import_id": None if line.import_id is None else str(line.import_id),
            "draw_id": None if row[0] is None else str(row[0]),
        },
    )


async def undo_import(session: AsyncSession, user: CurrentUser, import_id: uuid.UUID) -> UndoView:
    """Undo an escrow import that finished loading: unlink it from the payments and statement
    lines its file holds and delete those no other import still holds, and delete the units it
    created that no later file holds; a unit it only updated keeps its row. The import ends
    ``failed`` / ``undone`` and its file no longer counts as imported, so the same file can be
    loaded again. 404 ``import_not_found`` (not an escrow import of an employer project of the
    company); 409 ``import_not_done``."""
    row = (
        await session.execute(
            select(PmoImport).where(PmoImport.id == import_id, PmoImport.source_kind == "escrow")
        )
    ).scalar_one_or_none()
    if row is None:
        raise EscrowError(404, "import_not_found")
    try:
        await setup.employer_project(session, row.project_id)
    except EscrowError:
        raise EscrowError(404, "import_not_found") from None
    account = await setup.get_account(session, row.project_id)
    if account is None:
        raise EscrowError(404, "import_not_found")
    await setup.lock_account(session, account.id)
    await session.refresh(row)
    if row.status != "done":
        raise EscrowError(409, "import_not_done")

    async def count(statement: Executable) -> int:
        return len((await session.execute(statement)).all())

    async def unhold(
        table: type[EscrowPayment] | type[EscrowStatementLine],
        link: type[EscrowPaymentImport] | type[EscrowStatementLineImport],
        row_column: Any,
    ) -> int:
        """Delete the lines the import holds that no other import holds; unlink it from the rest."""
        holders = select(link.import_id).where(row_column == table.id)
        deleted = await count(
            delete(table)
            .where(
                table.account_id == account.id,
                holders.where(link.import_id == import_id).exists(),
                ~holders.where(link.import_id != import_id).exists(),
            )
            .returning(table.id)
        )
        await session.execute(delete(link).where(link.import_id == import_id))
        return deleted

    payments = await unhold(EscrowPayment, EscrowPaymentImport, EscrowPaymentImport.payment_id)
    lines = await unhold(
        EscrowStatementLine, EscrowStatementLineImport, EscrowStatementLineImport.line_id
    )
    units = await count(
        delete(EscrowUnit)
        .where(
            EscrowUnit.account_id == account.id,
            EscrowUnit.import_id == import_id,
            EscrowUnit.created_import_id == import_id,
        )
        .returning(EscrowUnit.id)
    )
    await session.execute(
        update(PmoImport)
        .where(PmoImport.id == import_id)
        .values(status="failed", error_code="undone", finished_at=func.now())
    )
    await session.execute(
        update(PmoImportFile).where(PmoImportFile.import_id == import_id).values(active=False)
    )
    await record_event(
        session,
        user,
        "escrow.import_undone",
        "pmo_import",
        str(import_id),
        data={"units": units, "payments": payments, "statement_lines": lines},
    )
    return UndoView(units=units, payments=payments, statement_lines=lines)
