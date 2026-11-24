"""Seat assignment, limits, concurrency and the seat conversion when a renewal switches mode."""

import asyncio
import uuid
from datetime import datetime

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import tenant_session
from app.directory import FakeDirectory
from app.licensing import seats
from app.licensing.seats import SeatError, SeatKey, SeatUsage, has_seat, seat_usage
from app.licensing.state import Entitlements, load_entitlements
from tests.licensing.conftest import accept, admin_user, audit_rows, person, team

pytestmark = pytest.mark.usefixtures("lic_tenants", "fixed_now")

POOLED = {"seat_mode": "pooled", "modules": ["notices_claims", "pmo"], "seats": 3}
PER_MODULE = {
    "seat_mode": "per_module",
    "modules": {"notices_claims": 2, "pmo": 1},
    "seats": None,
}
RENEWAL = {"licence_id": "LIC-2", "issued_at": "2026-05-01T00:00:00+00:00"}


async def ent_of(tenant: uuid.UUID) -> Entitlements:
    async with tenant_session(tenant) as session:
        return await load_entitlements(session, tenant)


async def assign(
    tenant: uuid.UUID, user_id: str, key: SeatKey, directory: FakeDirectory | None = None
) -> None:
    async with tenant_session(tenant) as session:
        await seats.assign(session, admin_user(tenant), directory or team(tenant), user_id, key)


async def free(tenant: uuid.UUID, user_id: str, key: SeatKey) -> None:
    async with tenant_session(tenant) as session:
        await seats.free(session, admin_user(tenant), user_id, key)


async def holds(tenant: uuid.UUID, user_id: str, module: str) -> bool:
    ent = await ent_of(tenant)
    async with tenant_session(tenant) as session:
        return await has_seat(session, ent, user_id, module)  # type: ignore[arg-type]


async def usage(tenant: uuid.UUID) -> list[SeatUsage]:
    ent = await ent_of(tenant)
    async with tenant_session(tenant) as session:
        return await seat_usage(session, ent)


async def rows(tenant: uuid.UUID) -> dict[tuple[str, str], datetime]:
    async with tenant_session(tenant) as session:
        result = await session.execute(
            text("select user_id, seat_key, assigned_at from licence_seats")
        )
        return {(r.user_id, r.seat_key): r.assigned_at for r in result}


async def refusal(tenant: uuid.UUID, user_id: str, key: SeatKey) -> str:
    with pytest.raises(SeatError) as raised:
        await assign(tenant, user_id, key)
    return raised.value.code


async def test_assign_and_free_pooled(lic_tenants: list[uuid.UUID]) -> None:
    tenant = lic_tenants[0]
    await accept(tenant, **POOLED)

    await assign(tenant, "u2", "pooled")
    await assign(tenant, "u2", "pooled")  # holding it already is not an error

    assert await holds(tenant, "u2", "notices_claims") and await holds(tenant, "u2", "pmo")
    assert not await holds(tenant, "u3", "notices_claims")
    assert await usage(tenant) == [SeatUsage("pooled", 1, 3, 0)]

    await free(tenant, "u2", "pooled")
    await free(tenant, "u2", "pooled")  # idempotent

    assert not await holds(tenant, "u2", "notices_claims")
    assert await usage(tenant) == [SeatUsage("pooled", 0, 3, 0)]
    assigned = await audit_rows(tenant, "seat.assigned")
    freed = await audit_rows(tenant, "seat.freed")
    assert [(r.actor_id, r.target_id) for r in assigned] == [("admin-1", "u2:pooled")]
    assert [(r.actor_id, r.target_id) for r in freed] == [("admin-1", "u2:pooled")]


async def test_per_module_seat_only_opens_that_module(lic_tenants: list[uuid.UUID]) -> None:
    tenant = lic_tenants[0]
    await accept(tenant, **PER_MODULE)

    await assign(tenant, "u2", "notices_claims")

    assert await holds(tenant, "u2", "notices_claims")
    assert not await holds(tenant, "u2", "pmo")
    assert await usage(tenant) == [
        SeatUsage("notices_claims", 1, 2, 0),
        SeatUsage("pmo", 0, 1, 0),
    ]


async def test_assign_refusals(lic_tenants: list[uuid.UUID]) -> None:
    pooled, per_module = lic_tenants
    await accept(pooled, **POOLED)
    await accept(per_module, **PER_MODULE)

    assert await refusal(pooled, "u2", "notices_claims") == "wrong_seat_mode"
    assert await refusal(per_module, "u2", "pooled") == "wrong_seat_mode"
    assert await refusal(per_module, "u2", "tender_analysis") == "module_not_licensed"


async def test_limit_reached_409(lic_tenants: list[uuid.UUID]) -> None:
    tenant = lic_tenants[0]
    await accept(tenant, **{**POOLED, "seats": 2})
    await assign(tenant, "u2", "pooled")
    await assign(tenant, "u3", "pooled")

    assert await refusal(tenant, "u4", "pooled") == "seat_limit_reached"
    assert seats.STATUS["seat_limit_reached"] == 409
    assert await usage(tenant) == [SeatUsage("pooled", 2, 2, 0)]
    assert not await holds(tenant, "u4", "pmo")


async def test_two_concurrent_assigns_for_last_seat_one_wins(
    lic_tenants: list[uuid.UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    tenant = lic_tenants[0]
    await accept(tenant, **{**POOLED, "seats": 1})
    await ent_of(tenant)  # activate first, so the race is only about the seat
    count_used = seats._count_used  # noqa: SLF001

    async def slow_count(*args: object) -> int:
        used = await count_used(*args)  # type: ignore[arg-type]
        await asyncio.sleep(0.3)  # without the row lock both sessions would count 0 meanwhile
        return used

    monkeypatch.setattr(seats, "_count_used", slow_count)

    async def one(user_id: str) -> str:
        try:
            await assign(tenant, user_id, "pooled")
        except SeatError as exc:
            return exc.code
        return "ok"

    results = await asyncio.gather(one("u2"), one("u3"))

    assert sorted(results) == ["ok", "seat_limit_reached"]
    assert len(await rows(tenant)) == 1


async def test_renewal_with_fewer_seats_keeps_everyone_and_reports_over_by(
    lic_tenants: list[uuid.UUID],
) -> None:
    tenant = lic_tenants[0]
    await accept(tenant, **POOLED)
    for user in ("u2", "u3", "u4"):
        await assign(tenant, user, "pooled")

    await accept(tenant, **{**POOLED, **RENEWAL, "seats": 1})

    assert await usage(tenant) == [SeatUsage("pooled", 3, 1, 2)]
    for user in ("u2", "u3", "u4"):
        assert await holds(tenant, user, "notices_claims")
    assert await refusal(tenant, "u1", "pooled") == "seat_limit_reached"
    await free(tenant, "u4", "pooled")
    assert await usage(tenant) == [SeatUsage("pooled", 2, 1, 1)]
    assert await refusal(tenant, "u1", "pooled") == "seat_limit_reached"  # still over


async def test_switch_pooled_to_per_module_keeps_everyone(lic_tenants: list[uuid.UUID]) -> None:
    tenant = lic_tenants[0]
    await accept(tenant, **POOLED)
    await assign(tenant, "u2", "pooled")
    await asyncio.sleep(0.05)
    await assign(tenant, "u3", "pooled")
    before = await rows(tenant)

    await accept(tenant, **{**PER_MODULE, **RENEWAL})
    await ent_of(tenant)
    await ent_of(tenant)  # a second load must not convert again

    after = await rows(tenant)
    assert set(after) == {
        (user, module) for user in ("u2", "u3") for module in ("notices_claims", "pmo")
    }
    assert after[("u2", "pmo")] == before[("u2", "pooled")]  # earliest assigned_at is kept
    assert after[("u3", "notices_claims")] == before[("u3", "pooled")]
    assert await usage(tenant) == [
        SeatUsage("notices_claims", 2, 2, 0),
        SeatUsage("pmo", 2, 1, 1),
    ]
    assert await refusal(tenant, "u4", "pmo") == "seat_limit_reached"
    activated = await audit_rows(tenant, "licence.activated")
    assert [(r.actor_id, r.target_id) for r in activated] == [
        ("system", "LIC-2026-001"),
        ("system", "LIC-2"),
    ]


async def test_switch_per_module_to_pooled_one_seat_each(lic_tenants: list[uuid.UUID]) -> None:
    tenant = lic_tenants[0]
    await accept(tenant, **PER_MODULE)
    await assign(tenant, "u2", "notices_claims")
    await asyncio.sleep(0.05)
    await assign(tenant, "u2", "pmo")
    await assign(tenant, "u3", "notices_claims")
    before = await rows(tenant)

    await accept(tenant, **{**POOLED, **RENEWAL, "seats": 1})
    await ent_of(tenant)

    after = await rows(tenant)
    assert set(after) == {("u2", "pooled"), ("u3", "pooled")}  # one each, nobody dropped
    assert after[("u2", "pooled")] == before[("u2", "notices_claims")]  # the earliest of its two
    assert await usage(tenant) == [SeatUsage("pooled", 2, 1, 1)]
    assert await holds(tenant, "u3", "pmo")


async def test_switch_to_pooled_covers_a_holder_whose_only_seat_is_in_a_dropped_module(
    lic_tenants: list[uuid.UUID],
) -> None:
    tenant = lic_tenants[0]
    await accept(tenant, **PER_MODULE)
    await assign(tenant, "u2", "notices_claims")
    await assign(tenant, "u3", "pmo")

    await accept(tenant, **{**POOLED, **RENEWAL, "modules": ["notices_claims"]})
    await ent_of(tenant)

    assert set(await rows(tenant)) == {("u2", "pooled"), ("u3", "pooled"), ("u3", "pmo")}
    assert await holds(tenant, "u3", "notices_claims")  # u3 keeps access; the pmo row is inert


async def test_switch_pooled_to_per_module_keeps_previous_modules_inert(
    lic_tenants: list[uuid.UUID],
) -> None:
    """A renewal that switches to per_module and drops a module keeps that module's rows, so a
    running clock of a dropped module can still be marked sent."""
    tenant = lic_tenants[0]
    await accept(tenant, **POOLED)
    await assign(tenant, "u2", "pooled")

    await accept(tenant, **{**PER_MODULE, **RENEWAL, "modules": {"pmo": 1}})
    await ent_of(tenant)

    assert set(await rows(tenant)) == {("u2", "notices_claims"), ("u2", "pmo")}
    assert await holds(tenant, "u2", "notices_claims")  # inert for writes, enough for Mark sent
    assert await usage(tenant) == [SeatUsage("pmo", 1, 1, 0)]


async def tamper(owner_engine: AsyncEngine, row_id: uuid.UUID) -> None:
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update licences set file_text = 'tampered' where id = :id"), {"id": row_id}
        )


async def test_switch_to_per_module_converts_when_previous_row_no_longer_verifies(
    lic_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = lic_tenants[0]
    first = await accept(tenant, **POOLED)
    await assign(tenant, "u2", "pooled")
    await tamper(owner_engine, first)

    await accept(tenant, **{**PER_MODULE, **RENEWAL})
    await ent_of(tenant)

    assert set(await rows(tenant)) == {("u2", "notices_claims"), ("u2", "pmo")}
    assert await holds(tenant, "u2", "notices_claims")


async def test_switch_to_pooled_converts_when_previous_row_no_longer_verifies(
    lic_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = lic_tenants[0]
    first = await accept(tenant, **PER_MODULE)
    await assign(tenant, "u2", "notices_claims")
    await tamper(owner_engine, first)

    await accept(tenant, **{**POOLED, **RENEWAL})
    await ent_of(tenant)

    assert set(await rows(tenant)) == {("u2", "pooled")}
    assert await holds(tenant, "u2", "pmo")


async def test_dropped_module_seats_kept_and_return_when_relicensed(
    lic_tenants: list[uuid.UUID],
) -> None:
    tenant = lic_tenants[0]
    await accept(tenant, **PER_MODULE)
    await assign(tenant, "u2", "pmo")

    await accept(tenant, **{**PER_MODULE, **RENEWAL, "modules": {"notices_claims": 2}})
    assert await usage(tenant) == [SeatUsage("notices_claims", 0, 2, 0)]
    assert ("u2", "pmo") in await rows(tenant)  # nothing is deleted by a renewal
    assert await refusal(tenant, "u3", "pmo") == "module_not_licensed"

    await accept(
        tenant,
        **{**PER_MODULE, "licence_id": "LIC-3", "issued_at": "2026-05-02T00:00:00+00:00"},
    )
    assert await holds(tenant, "u2", "pmo")
    assert await usage(tenant) == [
        SeatUsage("notices_claims", 0, 2, 0),
        SeatUsage("pmo", 1, 1, 0),
    ]


async def test_viewer_needs_no_seat(lic_tenants: list[uuid.UUID]) -> None:
    tenant = lic_tenants[0]
    await accept(tenant, **POOLED)

    assert await refusal(tenant, "v1", "pooled") == "viewer_needs_no_seat"
    assert seats.STATUS["viewer_needs_no_seat"] == 422
    assert await rows(tenant) == {}


async def test_unknown_user_rejected(lic_tenants: list[uuid.UUID]) -> None:
    tenant = lic_tenants[0]
    await accept(tenant, **POOLED)
    elsewhere = FakeDirectory({lic_tenants[1]: [person("u9", "admin")]})

    with pytest.raises(SeatError) as raised:
        await assign(tenant, "u9", "pooled", elsewhere)  # u9 belongs to another tenant

    assert raised.value.code == "unknown_user"
    assert seats.STATUS["unknown_user"] == 422
    assert await rows(tenant) == {}


async def test_departed_user_listed_and_freeable(lic_tenants: list[uuid.UUID]) -> None:
    tenant = lic_tenants[0]
    await accept(tenant, **POOLED)
    await assign(tenant, "u2", "pooled")

    # A holder stays listed and counted whether or not the directory still knows them.
    async with tenant_session(tenant) as session:
        holders = await seats.holders(session, tenant)
    assert holders == {"u2": ["pooled"]}
    assert await usage(tenant) == [SeatUsage("pooled", 1, 3, 0)]  # still counted until freed

    await free(tenant, "u2", "pooled")
    assert await usage(tenant) == [SeatUsage("pooled", 0, 3, 0)]


async def test_assign_allowed_when_read_only(lic_tenants: list[uuid.UUID]) -> None:
    tenant = lic_tenants[0]
    await accept(tenant, **{**POOLED, "ends_on": "2026-03-01", "grace_days": 0})
    assert (await ent_of(tenant)).status == "read_only"

    await assign(tenant, "u2", "pooled")
    assert await holds(tenant, "u2", "pmo")
    await free(tenant, "u2", "pooled")
    assert await rows(tenant) == {}
