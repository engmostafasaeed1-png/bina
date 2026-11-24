"""Seats: who may use which module, how many are taken, and the conversion at a mode switch.

A seat is a row ``(tenant, user, seat_key)``. ``seat_key`` is a module key in ``per_module``
mode and ``'pooled'`` in ``pooled`` mode. A renewal never deletes a seat: usage above the new
limit shows as ``over_by``, rows for a module the licence no longer names stay (and count again
if it comes back), and only an admin frees a seat. The one place rows are rewritten is
``activate``, when a renewal in the other seat mode first becomes the current licence; there
everybody who had access keeps it.
"""

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Final, Literal

from sqlalchemy import delete, func, select, update
from sqlalchemy import text as sql
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import record_event
from app.auth import CurrentUser
from app.directory import BINA_ROLES, Directory
from app.licensing import state
from app.licensing.catalogue import MODULES, ModuleKey
from app.licensing.models import Licence, LicenceSeat
from app.licensing.state import Entitlements, verify_row

POOLED: Final = "pooled"
SeatKey = ModuleKey | Literal["pooled"]

STATUS: dict[str, int] = {
    "module_not_licensed": 409,
    "seat_limit_reached": 409,
    "wrong_seat_mode": 422,
    "unknown_user": 422,
    "viewer_needs_no_seat": 422,
}
MESSAGES: dict[str, str] = {
    "module_not_licensed": "This module is not in your licence.",
    "seat_limit_reached": "All seats are taken. Free a seat first, or ask for a larger licence.",
    "wrong_seat_mode": "This licence does not use that kind of seat.",
    "unknown_user": "This person is not in your company's user list.",
    "viewer_needs_no_seat": "Viewers can read everything without a seat.",
}


class SeatError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class SeatUsage:
    seat_key: SeatKey
    used: int
    allowed: int
    over_by: int


def needs_seat(roles: Iterable[str]) -> bool:
    """A user needs a seat when they hold a Bina role other than ``viewer``."""
    return bool((frozenset(roles) & BINA_ROLES) - {"viewer"})


def _allowed(ent: Entitlements) -> dict[SeatKey, int]:
    """Seats the current licence allows, by seat key (empty without a licence)."""
    if ent.current is None:
        return {}
    payload = ent.current.payload
    if isinstance(payload.modules, dict):
        return {m: payload.modules[m] for m in MODULES if m in payload.modules}
    return {POOLED: payload.seats or 0}


def seated_in(ent: Entitlements, held: set[str], module: ModuleKey) -> bool:
    """Whether a user holding the seat keys ``held`` has a seat for ``module``."""
    if ent.seat_mode == "pooled":
        return POOLED in held
    if ent.seat_mode == "per_module":
        return module in held
    return False


async def held_keys(session: AsyncSession, tenant_id: uuid.UUID, user_id: str) -> set[str]:
    rows = await session.scalars(
        select(LicenceSeat.seat_key).where(
            LicenceSeat.tenant_id == tenant_id, LicenceSeat.user_id == user_id
        )
    )
    return set(rows)


async def has_seat(
    session: AsyncSession, ent: Entitlements, user_id: str, module: ModuleKey
) -> bool:
    return seated_in(ent, await held_keys(session, ent.tenant_id, user_id), module)


async def holders(session: AsyncSession, tenant_id: uuid.UUID) -> dict[str, list[str]]:
    """Every seat holder of the tenant (in the directory or not) with their seat keys."""
    rows = await session.execute(
        select(LicenceSeat.user_id, LicenceSeat.seat_key)
        .where(LicenceSeat.tenant_id == tenant_id)
        .order_by(LicenceSeat.user_id, LicenceSeat.seat_key)
    )
    found: dict[str, list[str]] = {}
    for user_id, seat_key in rows:
        found.setdefault(user_id, []).append(seat_key)
    return found


async def seat_usage(session: AsyncSession, ent: Entitlements) -> list[SeatUsage]:
    """One ``pooled`` row, or one row per licensed module."""
    rows = await session.execute(
        select(LicenceSeat.seat_key, func.count())
        .where(LicenceSeat.tenant_id == ent.tenant_id)
        .group_by(LicenceSeat.seat_key)
    )
    counts = {seat_key: count for seat_key, count in rows}
    return [
        SeatUsage(key, counts.get(key, 0), allowed, max(0, counts.get(key, 0) - allowed))
        for key, allowed in _allowed(ent).items()
    ]


async def _count_used(session: AsyncSession, tenant_id: uuid.UUID, seat_key: str) -> int:
    return (
        await session.scalar(
            select(func.count())
            .select_from(LicenceSeat)
            .where(LicenceSeat.tenant_id == tenant_id, LicenceSeat.seat_key == seat_key)
        )
        or 0
    )


def _check_key(ent: Entitlements, seat_key: SeatKey) -> None:
    if ent.current is None:
        raise SeatError("module_not_licensed")
    if (seat_key == POOLED) != (ent.seat_mode == "pooled"):
        raise SeatError("wrong_seat_mode")
    if seat_key != POOLED and seat_key not in ent.licensed:
        raise SeatError("module_not_licensed")


async def assign(
    session: AsyncSession, user: CurrentUser, directory: Directory, user_id: str, seat_key: SeatKey
) -> None:
    """Give ``user_id`` a seat. Works in every licence status. Raises ``SeatError``."""
    ent = await state.load_entitlements(session, user.tenant_id)
    _check_key(ent, seat_key)
    assert ent.current is not None  # _check_key refuses a tenant without a licence
    people = {u.user_id: u for u in await directory.users(user.tenant_id)}
    if user_id not in people:
        raise SeatError("unknown_user")
    if not needs_seat(people[user_id].roles):
        raise SeatError("viewer_needs_no_seat")

    # Serialise on the current licence row, then count: two admins taking the last seat at the
    # same moment queue here and the second sees the first one's row.
    await session.execute(
        select(Licence.id).where(Licence.id == ent.current.row_id).with_for_update()
    )
    if seat_key in await held_keys(session, user.tenant_id, user_id):
        return
    if await _count_used(session, user.tenant_id, seat_key) >= _allowed(ent)[seat_key]:
        raise SeatError("seat_limit_reached")
    session.add(
        LicenceSeat(
            tenant_id=user.tenant_id, user_id=user_id, seat_key=seat_key, assigned_by=user.user_id
        )
    )
    await session.flush()
    await record_event(
        session,
        user,
        action="seat.assigned",
        target_type="seat",
        target_id=f"{user_id}:{seat_key}",
        data={"user_id": user_id, "seat_key": seat_key},
    )


async def free(session: AsyncSession, user: CurrentUser, user_id: str, seat_key: SeatKey) -> None:
    """Take a seat away. Idempotent, and works in every status (and for people who have left)."""
    removed = await session.scalar(
        delete(LicenceSeat)
        .where(
            LicenceSeat.tenant_id == user.tenant_id,
            LicenceSeat.user_id == user_id,
            LicenceSeat.seat_key == seat_key,
        )
        .returning(LicenceSeat.user_id)
    )
    if removed is not None:
        await record_event(
            session,
            user,
            action="seat.freed",
            target_type="seat",
            target_id=f"{user_id}:{seat_key}",
            data={"user_id": user_id, "seat_key": seat_key},
        )


_POOLED_TO_MODULES = sql(
    """
    insert into licence_seats (tenant_id, user_id, seat_key, assigned_at, assigned_by)
    select s.tenant_id, s.user_id, m.module, s.assigned_at, s.assigned_by
    from licence_seats s cross join unnest(cast(:modules as text[])) as m(module)
    where s.tenant_id = :tenant and s.seat_key = 'pooled'
    on conflict do nothing
    """
)
_MODULES_TO_POOLED = sql(
    """
    insert into licence_seats (tenant_id, user_id, seat_key, assigned_at, assigned_by)
    select distinct on (user_id) tenant_id, user_id, 'pooled', assigned_at, assigned_by
    from licence_seats
    where tenant_id = :tenant and seat_key <> 'pooled'
    order by user_id, assigned_at
    on conflict do nothing
    """
)


async def _has_rows(session: AsyncSession, tenant_id: uuid.UUID, *, pooled: bool) -> bool:
    key = LicenceSeat.seat_key
    found = await session.scalar(
        select(LicenceSeat.user_id)
        .where(LicenceSeat.tenant_id == tenant_id, key == POOLED if pooled else key != POOLED)
        .limit(1)
    )
    return found is not None


async def activate(session: AsyncSession, ent: Entitlements) -> None:
    """First time a licence is current: convert seats if the seat mode changed, then mark it.

    Locks the licence row, so concurrent first loads convert once. Nobody loses access: a pooled
    holder gets a seat in every module of the new licence *and* of the previous one (rows for
    modules the new licence does not name stay inert, so a running clock of a dropped module can
    still be marked sent), and every holder of any module seat (a holder only in dropped modules
    included; over-limit then shows as ``over_by``) gets a pooled seat. The conversion is decided
    from the seat rows present, so a previous licence row that no longer verifies cannot cost
    anyone access: pooled rows are only ever left over from a pooled licence.
    """
    current = ent.current
    if current is None:
        return
    locked = (
        await session.execute(
            select(Licence.activated_at).where(Licence.id == current.row_id).with_for_update()
        )
    ).first()
    if locked is None or locked.activated_at is not None:
        return  # another request activated it first

    previous_row = await session.scalar(
        select(Licence)
        .where(
            Licence.tenant_id == ent.tenant_id,
            Licence.id != current.row_id,
            Licence.activated_at.is_not(None),
        )
        .order_by(Licence.activated_at.desc())
        .limit(1)
    )
    previous = verify_row(previous_row) if previous_row is not None else None
    mode = current.payload.seat_mode
    converted = 0
    modules = [m for m in MODULES if m in current.modules]
    kept: frozenset[ModuleKey] = frozenset()
    if mode == "per_module":
        # Without a verified previous licence its modules are unknown: keep every module any
        # verified licence ever named.
        kept = previous.modules if previous is not None else ent.ever_licensed
        convert = await _has_rows(session, ent.tenant_id, pooled=True)
    else:
        if previous is not None:
            convert = previous.payload.seat_mode == "per_module"
        else:  # unverifiable previous row: per_module left module rows and no pooled ones
            convert = previous_row is not None and not await _has_rows(
                session, ent.tenant_id, pooled=True
            )
        convert = convert and await _has_rows(session, ent.tenant_id, pooled=False)
    if convert and modules:
        if mode == "per_module":
            targets = [m for m in MODULES if m in current.modules or m in kept]
            args = {"tenant": ent.tenant_id, "modules": targets}
            await session.execute(_POOLED_TO_MODULES, args)
            result = await session.execute(
                delete(LicenceSeat).where(
                    LicenceSeat.tenant_id == ent.tenant_id, LicenceSeat.seat_key == POOLED
                )
            )
        else:
            await session.execute(_MODULES_TO_POOLED, {"tenant": ent.tenant_id})
            result = await session.execute(
                delete(LicenceSeat).where(
                    LicenceSeat.tenant_id == ent.tenant_id, LicenceSeat.seat_key.in_(modules)
                )
            )
        converted = int(result.rowcount)  # type: ignore[attr-defined]  # a CursorResult
    await session.execute(
        update(Licence).where(Licence.id == current.row_id).values(activated_at=func.now())
    )
    system = CurrentUser(user_id="system", tenant_id=ent.tenant_id, email="", roles=frozenset())
    await record_event(
        session,
        system,
        action="licence.activated",
        target_type="licence",
        target_id=current.payload.licence_id,
        data={
            "licence_id": current.payload.licence_id,
            "seat_mode": mode,
            "previous_seat_mode": previous.payload.seat_mode if previous else None,
            "seat_rows_converted": converted,
        },
    )
