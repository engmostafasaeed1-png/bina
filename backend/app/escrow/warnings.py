"""Step-1 warnings of an escrow account: a stage that can be drawn, a certificate that is
needed or missing, a draw that waits. Only certified progress decides a stage is reached;
expected progress only says a certificate is worth asking for."""

import uuid
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Final, Literal
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.escrow.models import EscrowAccount, EscrowDraw, EscrowDrawCertificate, EscrowStage
from app.escrow.money import collected_total, has_money_data, money, released_total
from app.escrow.progress import Expected, certified_progress, expected_progress, weighted_pct

WarningKind = Literal[
    "draw_ready",
    "certificate_needed",
    "certificate_missing",
    "draw_waiting",
    "sales_ahead",
    "balance_mismatch",
]
Severity = Literal["info", "warn", "alert"]

RIYADH: Final = ZoneInfo("Asia/Riyadh")


@dataclass(frozen=True)
class Warning:  # noqa: A001 - the name the escrow screen and its tests use
    kind: WarningKind
    severity: Severity
    stage_id: uuid.UUID | None = None
    draw_id: uuid.UUID | None = None
    figures: dict[str, str] = field(default_factory=dict)


def stage_expected_pct(expected: Expected, stage: EscrowStage) -> Decimal | None:
    """The expected progress of ``stage``: the total when it has no WBS code, else the scope
    node whose code is exactly the stage's; ``None`` (not available) when there is none."""
    if stage.wbs_code is None:
        return expected.total.expected_pct
    for node in expected.nodes:
        if node.wbs_code == stage.wbs_code:
            return node.expected_pct
    return None


async def step1_warnings(
    session: AsyncSession, account: EscrowAccount, today: date | None = None
) -> list[Warning]:
    """The warnings of the account on ``today`` (default: today's date in Riyadh)."""
    if today is None:
        today = datetime.now(RIYADH).date()
    stages = list(
        (
            await session.execute(
                select(EscrowStage)
                .where(EscrowStage.account_id == account.id)
                .order_by(EscrowStage.position)
            )
        ).scalars()
    )
    draws = list(
        (
            await session.execute(
                select(EscrowDraw)
                .where(EscrowDraw.account_id == account.id)
                .order_by(EscrowDraw.created_at, EscrowDraw.id)
            )
        ).scalars()
    )
    live = {d.stage_id for d in draws if d.status != "rejected"}
    found: list[Warning] = []

    free = next((s for s in stages if s.id not in live), None)
    if free is not None:
        certified = await certified_progress(session, account.id, free.wbs_code)
        expected = stage_expected_pct(await expected_progress(session, account), free)
        figures = {"threshold_pct": str(free.threshold_pct)}
        if certified is not None:
            figures["certified_pct"] = str(certified[0])
        if expected is not None:
            figures["expected_pct"] = str(expected)
        if certified is not None and certified[0] >= free.threshold_pct:
            found.append(Warning("draw_ready", "warn", free.id, None, figures))
        elif expected is not None and expected >= free.threshold_pct:
            found.append(Warning("certificate_needed", "info", free.id, None, figures))

    submitted = [d for d in draws if d.status == "submitted"]
    with_certificate = set(
        (
            await session.execute(
                select(EscrowDrawCertificate.draw_id).where(
                    EscrowDrawCertificate.draw_id.in_([d.id for d in submitted])
                )
            )
        ).scalars()
    )
    for draw in submitted:
        if draw.id not in with_certificate:
            found.append(Warning("certificate_missing", "alert", draw.stage_id, draw.id))
    for draw in submitted:
        if draw.submitted_at is None:
            continue
        days = (today - draw.submitted_at.astimezone(RIYADH).date()).days
        if days > account.waiting_days:
            figures = {"days": str(days), "waiting_days": str(account.waiting_days)}
            found.append(Warning("draw_waiting", "warn", draw.stage_id, draw.id, figures))
    found.extend(await money_warnings(session, account, today))
    return found


async def _certified_total(session: AsyncSession, account: EscrowAccount) -> Decimal | None:
    """The certified progress of the whole scope: the project-wide certificate, else the mean of
    the latest certificates of the scope's codes; ``None`` when there is none."""
    whole = await certified_progress(session, account.id, None)
    if whole is not None:
        return whole[0]
    found = [await certified_progress(session, account.id, code) for code in account.scope_wbs]
    # a scope code with no certificate counts as 0, as ``weighted_pct`` does
    return weighted_pct([(None if c is None else c[0], Decimal(1)) for c in found])


async def money_warnings(
    session: AsyncSession, account: EscrowAccount, today: date
) -> list[Warning]:
    """Step-2 warnings: sales ahead of certified progress, and a bank balance that differs from
    collected less released by more than the tolerance. None when no money was loaded."""
    if not await has_money_data(session, account.id):
        return []
    view = await money(session, account, today)
    found: list[Warning] = []
    if view.collected_share_pct is not None:
        certified = await _certified_total(session, account)
        if (
            certified is not None
            and view.collected_share_pct - certified > account.sales_ahead_points
        ):
            figures = {
                "collected_share_pct": str(view.collected_share_pct),
                "certified_pct": str(certified),
                "points": str(account.sales_ahead_points),
            }
            found.append(Warning("sales_ahead", "warn", None, None, figures))
    if view.bank_balance is not None and view.bank_balance_on is not None:
        # the bank figure is as at its own date: compare it with the expected balance then
        on = view.bank_balance_on
        expected = await collected_total(session, account.id, on) - await released_total(
            session, account.id, on
        )
        allowed = max(abs(expected) * account.tolerance_pct / 100, account.tolerance_min)
        difference = abs(view.bank_balance - expected)
        if difference > allowed:
            figures = {
                "bank_balance": str(view.bank_balance),
                "expected_balance": str(expected),
                "difference": str(difference),
                "tolerance": str(allowed),
            }
            found.append(Warning("balance_mismatch", "alert", None, None, figures))
    return found
