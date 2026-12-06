"""Money figures of an escrow account from the units, buyers' payments, draws and bank
statement: sold value, collected, released, expected balance, and the matching of bank lines to
draws. Collected is never negative; cancelled units leave the sold value. No buyer data is read:
a statement line's description is only ever returned to the reader, never logged or audited."""

import uuid
from calendar import monthrange
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any, Final
from zoneinfo import ZoneInfo

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.escrow.models import (
    EscrowAccount,
    EscrowCertificate,
    EscrowDraw,
    EscrowPayment,
    EscrowStatementLine,
    EscrowUnit,
)

RIYADH: Final = ZoneInfo("Asia/Riyadh")
_ZERO: Final = Decimal(0)
_HUNDRED: Final = Decimal(100)
_CENT: Final = Decimal("0.01")
MATCH_TOLERANCE: Final = Decimal(1)  # SAR
MATCH_DAYS: Final = 30
SOLD_STATUSES: Final = ("sold", "reserved")


@dataclass(frozen=True)
class MonthPoint:
    month: str  # YYYY-MM
    collected_share_pct: Decimal | None
    certified_pct: Decimal | None


@dataclass(frozen=True)
class MoneyView:
    sold_value: Decimal
    collected: Decimal
    released: Decimal
    expected_balance: Decimal
    bank_balance: Decimal | None
    bank_balance_on: date | None
    collected_share_pct: Decimal | None
    monthly: list[MonthPoint] = field(default_factory=list)


@dataclass(frozen=True)
class MatchSuggestion:
    line_id: uuid.UUID
    draw_id: uuid.UUID


def share_pct(collected: Decimal, sold_value: Decimal) -> Decimal | None:
    """``collected`` as a percent of ``sold_value`` (two places); ``None`` when nothing is sold."""
    if sold_value <= 0:
        return None
    return (collected / sold_value * _HUNDRED).quantize(_CENT, rounding=ROUND_HALF_EVEN)


async def has_payments(session: AsyncSession, account_id: uuid.UUID) -> bool:
    found = (
        await session.execute(
            select(EscrowPayment.id).where(EscrowPayment.account_id == account_id).limit(1)
        )
    ).first()
    return found is not None


async def has_money_data(session: AsyncSession, account_id: uuid.UUID) -> bool:
    """Whether any unit, payment or statement line was loaded for the account."""
    for model in (EscrowUnit, EscrowPayment, EscrowStatementLine):
        found = (
            await session.execute(select(model.id).where(model.account_id == account_id).limit(1))
        ).first()
        if found is not None:
            return True
    return False


async def sold_value(session: AsyncSession, account_id: uuid.UUID) -> Decimal:
    total = (
        await session.execute(
            select(func.coalesce(func.sum(EscrowUnit.price), 0)).where(
                EscrowUnit.account_id == account_id, EscrowUnit.status.in_(SOLD_STATUSES)
            )
        )
    ).scalar_one()
    return Decimal(total or 0)


def release_posted_on() -> Any:
    """The posting date of the bank line a draw was matched to (``None`` when unmatched), as a
    subquery correlated with ``EscrowDraw``."""
    return (
        select(func.min(EscrowStatementLine.posted_on))
        .where(EscrowStatementLine.draw_id == EscrowDraw.id)
        .correlate(EscrowDraw)
        .scalar_subquery()
    )


def released_by(until: date) -> Any:
    """Whether a paid draw had released its money by the end of ``until`` (ruling R21): the
    matched bank line's posting date when matched, else the payment time (Riyadh); a paid draw
    with neither counts as released."""
    posted_on = release_posted_on()
    cutoff = datetime.combine(until + timedelta(days=1), time.min, tzinfo=RIYADH)
    return case(
        (posted_on.is_not(None), posted_on <= until),
        else_=EscrowDraw.paid_at.is_(None) | (EscrowDraw.paid_at < cutoff),
    )


async def released_total(
    session: AsyncSession, account_id: uuid.UUID, until: date | None = None
) -> Decimal:
    """What the paid draws released; with ``until``, only those released by the end of that day
    (``released_by``)."""
    query = select(func.coalesce(func.sum(EscrowDraw.amount_paid), 0)).where(
        EscrowDraw.account_id == account_id, EscrowDraw.status == "paid"
    )
    if until is not None:
        query = query.where(released_by(until))
    total = (await session.execute(query)).scalar_one()
    return Decimal(total or 0)


async def collected_total(session: AsyncSession, account_id: uuid.UUID, today: date) -> Decimal:
    """Payments less refunds up to ``today``; never below 0."""
    total = (
        await session.execute(
            select(func.coalesce(func.sum(EscrowPayment.amount), 0)).where(
                EscrowPayment.account_id == account_id, EscrowPayment.paid_on <= today
            )
        )
    ).scalar_one()
    return max(_ZERO, Decimal(total or 0))


async def bank_balance(
    session: AsyncSession, account_id: uuid.UUID, today: date | None = None
) -> tuple[Decimal, date] | None:
    """The balance of the latest statement line that has one (by date, then import order)."""
    query = select(EscrowStatementLine.balance, EscrowStatementLine.posted_on).where(
        EscrowStatementLine.account_id == account_id, EscrowStatementLine.balance.is_not(None)
    )
    if today is not None:
        query = query.where(EscrowStatementLine.posted_on <= today)
    row = (
        await session.execute(
            query.order_by(
                EscrowStatementLine.posted_on.desc(),
                EscrowStatementLine.created_at.desc(),
                EscrowStatementLine.line_no.desc().nulls_last(),
                EscrowStatementLine.id.desc(),
            ).limit(1)
        )
    ).first()
    return None if row is None or row[0] is None else (row[0], row[1])


def _month_end(year: int, month: int) -> date:
    return date(year, month, monthrange(year, month)[1])


async def monthly_series(
    session: AsyncSession, account_id: uuid.UUID, sold: Decimal, today: date
) -> list[MonthPoint]:
    """One point per month from the first payment to ``today``: the collected share at the end
    of the month and the whole-project certified progress then (``None`` when none yet)."""
    payments = (
        await session.execute(
            select(EscrowPayment.paid_on, EscrowPayment.amount)
            .where(EscrowPayment.account_id == account_id, EscrowPayment.paid_on <= today)
            .order_by(EscrowPayment.paid_on)
        )
    ).all()
    if not payments:
        return []
    certificates = (
        await session.execute(
            select(EscrowCertificate.issued_on, EscrowCertificate.certified_pct)
            .where(EscrowCertificate.account_id == account_id, EscrowCertificate.wbs_code.is_(None))
            .order_by(EscrowCertificate.issued_on, EscrowCertificate.created_at)
        )
    ).all()
    points: list[MonthPoint] = []
    year, month = payments[0][0].year, payments[0][0].month
    while (year, month) <= (today.year, today.month):
        end = _month_end(year, month)
        cumulative = max(_ZERO, sum((a for d, a in payments if d <= end), _ZERO))
        certified = next((pct for d, pct in reversed(certificates) if d <= end), None)
        points.append(MonthPoint(f"{year:04d}-{month:02d}", share_pct(cumulative, sold), certified))
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return points


async def money(session: AsyncSession, account: EscrowAccount, today: date) -> MoneyView:
    sold = await sold_value(session, account.id)
    collected = await collected_total(session, account.id, today)
    released = await released_total(session, account.id)
    bank = await bank_balance(session, account.id, today)
    return MoneyView(
        sold_value=sold,
        collected=collected,
        released=released,
        expected_balance=collected - released,
        bank_balance=None if bank is None else bank[0],
        bank_balance_on=None if bank is None else bank[1],
        collected_share_pct=share_pct(collected, sold),
        monthly=await monthly_series(session, account.id, sold, today),
    )


async def suggest_matches(session: AsyncSession, account: EscrowAccount) -> list[MatchSuggestion]:
    """Unmatched outgoing lines paired with a paid or approved draw of the same amount (within
    SAR 1) dated 0 to 30 days after the draw's approval. One line per draw and one draw per line,
    the closest amount first."""
    draws = (
        await session.execute(
            select(EscrowDraw).where(
                EscrowDraw.account_id == account.id,
                EscrowDraw.status.in_(("paid", "approved")),
                EscrowDraw.approved_at.is_not(None),
            )
        )
    ).scalars()
    matched = set(
        (
            await session.execute(
                select(EscrowStatementLine.draw_id).where(
                    EscrowStatementLine.account_id == account.id,
                    EscrowStatementLine.draw_id.is_not(None),
                )
            )
        ).scalars()
    )
    lines = (
        await session.execute(
            select(EscrowStatementLine)
            .where(
                EscrowStatementLine.account_id == account.id,
                EscrowStatementLine.draw_id.is_(None),
                EscrowStatementLine.amount < 0,
            )
            .order_by(
                EscrowStatementLine.posted_on,
                EscrowStatementLine.created_at,
                EscrowStatementLine.line_no,
            )
        )
    ).scalars()
    open_draws = []
    for draw in draws:
        if draw.id in matched or draw.approved_at is None:
            continue
        amount = draw.amount_paid if draw.status == "paid" else draw.requested_amount
        if amount is not None:
            open_draws.append((draw, amount, draw.approved_at.astimezone(RIYADH).date()))
    pairs: list[tuple[Decimal, date, uuid.UUID, uuid.UUID]] = []
    for line in lines:
        for draw, amount, approved_on in open_draws:
            diff = abs(-line.amount - amount)
            days = (line.posted_on - approved_on).days
            if diff <= MATCH_TOLERANCE and 0 <= days <= MATCH_DAYS:
                pairs.append((diff, line.posted_on, line.id, draw.id))
    pairs.sort(key=lambda p: (p[0], p[1]))
    used_lines: set[uuid.UUID] = set()
    used_draws: set[uuid.UUID] = set()
    found: list[MatchSuggestion] = []
    for _, _, line_id, draw_id in pairs:
        if line_id in used_lines or draw_id in used_draws:
            continue
        used_lines.add(line_id)
        used_draws.add(draw_id)
        found.append(MatchSuggestion(line_id, draw_id))
    return found
