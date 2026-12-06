"""Progress of an escrow project: expected (from the P6 schedule, else typed in) and certified.

Expected progress comes from the schedule (or a figure typed in when there is no P6 update) and is
only a guide. Only certified progress decides whether a stage is reached. A missing figure is
``None`` ("not available"), never 0%.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.escrow.models import EscrowAccount, EscrowCertificate, EscrowManualProgress
from app.pmo.models import ScheduleActivity, ScheduleUpdate, ScheduleWbs
from app.pmo.schedule import current_baseline, latest_update

_CENT = Decimal("0.01")
_ZERO = Decimal(0)


@dataclass(frozen=True)
class NodeProgress:
    wbs_code: str | None  # None = the whole scope
    name: str
    expected_pct: Decimal | None  # None = not available
    activities: int


@dataclass(frozen=True)
class Expected:
    source: Literal["schedule", "manual", "none"]
    update_id: uuid.UUID | None
    data_date: date | None
    total: NodeProgress
    nodes: list[NodeProgress]  # one per scope code (empty scope: one per top-level WBS)
    missing_codes: list[str]  # scope codes not found in the update
    # short scope codes that match several WBS elements: left out of the total
    ambiguous_codes: list[str] = field(default_factory=list)


def _round(value: Decimal) -> Decimal:
    return value.quantize(_CENT, rounding=ROUND_HALF_EVEN)


def weighted_pct(items: Sequence[tuple[Decimal | None, Decimal]]) -> Decimal | None:
    """The mean of the percents weighted by the weights (a missing percent counts as 0); equal
    weights when the weights sum to 0; ``None`` when there are no items."""
    if not items:
        return None
    total = sum((w for _, w in items), _ZERO)
    if total <= 0:
        return _round(sum((p or _ZERO for p, _ in items), _ZERO) / len(items))
    return _round(sum(((p or _ZERO) * w for p, w in items), _ZERO) / total)


@dataclass(frozen=True)
class _Wbs:
    source_id: str
    parent: str | None
    code: str
    name: str
    path: str | None


def _subtree(roots: Sequence[str], children: dict[str, list[str]]) -> set[str]:
    """The source ids of the WBS elements ``roots`` and all their descendants."""
    seen: set[str] = set()
    todo = list(roots)
    while todo:
        current = todo.pop()
        if current not in seen:
            seen.add(current)
            todo.extend(children.get(current, ()))
    return seen


async def _schedule_expected(
    session: AsyncSession, account: EscrowAccount, update_id: uuid.UUID, data_date: date
) -> Expected:
    wbs = [
        _Wbs(r.source_id, r.parent_source_id, r.code, r.name, r.path_code)
        for r in await session.execute(
            select(
                ScheduleWbs.source_id,
                ScheduleWbs.parent_source_id,
                ScheduleWbs.code,
                ScheduleWbs.name,
                ScheduleWbs.path_code,
            ).where(ScheduleWbs.update_id == update_id)
        )
    ]
    activities = (
        await session.execute(
            select(
                ScheduleActivity.code,
                ScheduleActivity.wbs_source_id,
                ScheduleActivity.percent_complete,
                ScheduleActivity.original_duration_hours,
            ).where(ScheduleActivity.update_id == update_id)
        )
    ).all()
    baseline = await current_baseline(session, account.project_id)
    baseline_hours: dict[str, Decimal | None] = {}
    if baseline is not None:
        baseline_hours = {
            r.code: r.original_duration_hours
            for r in await session.execute(
                select(ScheduleActivity.code, ScheduleActivity.original_duration_hours).where(
                    ScheduleActivity.update_id == baseline
                )
            )
        }

    known = {w.source_id for w in wbs}
    children: dict[str, list[str]] = {}
    for w in wbs:
        if w.parent is not None:
            children.setdefault(w.parent, []).append(w.source_id)

    def measure(wbs_ids: set[str] | None) -> tuple[Decimal | None, int]:
        """Expected percent and activity count of the activities under ``wbs_ids`` (None: all)."""
        items: list[tuple[Decimal | None, Decimal]] = []
        for a in activities:
            if wbs_ids is not None and a.wbs_source_id not in wbs_ids:
                continue
            hours = baseline_hours.get(a.code)
            if hours is None:
                hours = a.original_duration_hours
            items.append((a.percent_complete, hours if hours is not None else _ZERO))
        return weighted_pct(items), len(items)

    by_code: dict[str, list[_Wbs]] = {}
    by_path: dict[str, list[_Wbs]] = {}
    for w in wbs:
        by_code.setdefault(w.code, []).append(w)
        if w.path is not None:
            by_path.setdefault(w.path, []).append(w)

    nodes: list[NodeProgress] = []
    missing: list[str] = []
    ambiguous: list[str] = []
    scope_ids: set[str] = set()
    if account.scope_wbs:
        for code in account.scope_wbs:
            # the path code as the PMO list shows it first; a short code only when it is unique
            found = by_path.get(code) or by_code.get(code, [])
            if not found:
                missing.append(code)
                nodes.append(NodeProgress(code, code, None, 0))
                continue
            if code not in by_path and len(found) > 1:
                ambiguous.append(code)
                nodes.append(NodeProgress(code, code, None, 0))
                continue
            ids = _subtree([w.source_id for w in found], children)
            scope_ids |= ids
            pct, count = measure(ids)
            nodes.append(NodeProgress(code, found[0].name, pct, count))
    else:
        for w in wbs:
            if w.parent is None or w.parent not in known:
                pct, count = measure(_subtree([w.source_id], children))
                nodes.append(NodeProgress(w.code, w.name, pct, count))

    pct, count = measure(scope_ids if account.scope_wbs else None)
    return Expected(
        source="schedule",
        update_id=update_id,
        data_date=data_date,
        total=NodeProgress(None, "", pct, count),
        nodes=nodes,
        missing_codes=missing,
        ambiguous_codes=ambiguous,
    )


async def _manual_expected(session: AsyncSession, account: EscrowAccount) -> Expected:
    rows = (
        await session.execute(
            select(EscrowManualProgress.wbs_code, EscrowManualProgress.expected_pct)
            .where(EscrowManualProgress.account_id == account.id)
            .order_by(EscrowManualProgress.as_of.desc(), EscrowManualProgress.created_at.desc())
        )
    ).all()
    latest: dict[str | None, Decimal] = {}
    for r in rows:
        latest.setdefault(r.wbs_code, r.expected_pct)
    if not latest:
        return Expected(
            source="none",
            update_id=None,
            data_date=None,
            total=NodeProgress(None, "", None, 0),
            nodes=[NodeProgress(c, c, None, 0) for c in account.scope_wbs],
            missing_codes=[],
        )
    codes = list(account.scope_wbs) or sorted(c for c in latest if c is not None)
    total = latest.get(None)
    return Expected(
        source="manual",
        update_id=None,
        data_date=None,
        total=NodeProgress(None, "", None if total is None else _round(total), 0),
        nodes=[
            NodeProgress(c, c, None if c not in latest else _round(latest[c]), 0) for c in codes
        ],
        missing_codes=[],
    )


async def expected_progress(
    session: AsyncSession, account: EscrowAccount, update_id: uuid.UUID | None = None
) -> Expected:
    """The expected progress of the account's scope.

    From the schedule update ``update_id`` (a draw passes the update it froze), else the latest
    update; with no update, from the figures typed in; with none of those, "not available".
    """
    if update_id is not None:
        own = await session.execute(
            select(ScheduleUpdate.id).where(
                ScheduleUpdate.id == update_id, ScheduleUpdate.project_id == account.project_id
            )
        )
        if own.scalar_one_or_none() is None:
            raise ValueError("update_id is not a schedule update of the account's project")
    chosen = (
        update_id if update_id is not None else await latest_update(session, account.project_id)
    )
    if chosen is not None:
        data_date = (
            await session.execute(
                select(ScheduleUpdate.data_date).where(ScheduleUpdate.id == chosen)
            )
        ).scalar_one_or_none()
        if data_date is not None:
            return await _schedule_expected(session, account, chosen, data_date.date())
    return await _manual_expected(session, account)


async def certified_progress(
    session: AsyncSession, account_id: uuid.UUID, wbs_code: str | None
) -> tuple[Decimal, date] | None:
    """The certified percent and issue date of the latest certificate for exactly ``wbs_code``
    (None: the whole project); ties on the issue date go to the one created last."""
    row = (
        await session.execute(
            select(EscrowCertificate.certified_pct, EscrowCertificate.issued_on)
            .where(
                EscrowCertificate.account_id == account_id,
                EscrowCertificate.wbs_code.is_(None)
                if wbs_code is None
                else EscrowCertificate.wbs_code == wbs_code,
            )
            .order_by(EscrowCertificate.issued_on.desc(), EscrowCertificate.created_at.desc())
            .limit(1)
        )
    ).first()
    return None if row is None else (row.certified_pct, row.issued_on)
