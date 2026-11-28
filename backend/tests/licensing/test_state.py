"""Licence status, the never-backwards clock and re-verification of stored rows."""

import base64
import json
import uuid
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.auth import CurrentUser
from app.config import get_settings
from app.db import tenant_session
from app.licensing import state
from app.licensing.state import Entitlements, load_entitlements
from app.licensing.store import accept_licence
from tests.licensing.conftest import issue_text

pytestmark = pytest.mark.usefixtures("lic_tenants")

RIYADH = ZoneInfo("Asia/Riyadh")


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[datetime]:
    """The current instant; append a later one to move time on (or back)."""
    times = [datetime(2026, 6, 1, 9, tzinfo=RIYADH)]
    monkeypatch.setattr(state, "now", lambda: times[-1])
    return times


def admin(tenant: uuid.UUID) -> CurrentUser:
    return CurrentUser(
        user_id="admin-1", tenant_id=tenant, email="a@example.com", roles=frozenset({"admin"})
    )


async def accept(tenant: uuid.UUID, **overrides: object) -> uuid.UUID:
    async with tenant_session(tenant) as session:
        accepted = await accept_licence(
            session, admin(tenant), issue_text(tenant_id=tenant, **overrides), get_settings()
        )
    return accepted.row_id


async def entitlements(tenant: uuid.UUID) -> Entitlements:
    async with tenant_session(tenant) as session:
        return await load_entitlements(session, tenant)


async def test_no_licence_is_none(lic_tenants: list[uuid.UUID], clock: list[datetime]) -> None:
    ent = await entitlements(lic_tenants[0])

    assert (ent.status, ent.current, ent.pending) == ("none", None, [])
    assert (ent.days_left, ent.grace_ends_on, ent.seat_mode) == (None, None, None)
    assert (ent.licensed, ent.ever_licensed, ent.read_only) == (frozenset(), frozenset(), False)
    assert ent.today == date(2026, 6, 1)


async def test_active_licence_entitlements(
    lic_tenants: list[uuid.UUID], clock: list[datetime]
) -> None:
    tenant = lic_tenants[0]
    row_id = await accept(tenant, modules=["notices_claims", "pmo"], ends_on="2026-06-11")

    ent = await entitlements(tenant)

    assert ent.status == "active"
    assert ent.current is not None and ent.current.row_id == row_id
    assert ent.licensed == frozenset({"notices_claims", "pmo"})
    assert ent.ever_licensed == ent.licensed
    assert (ent.days_left, ent.grace_ends_on) == (10, date(2026, 7, 11))
    assert (ent.seat_mode, ent.read_only, ent.dev_licence) == ("pooled", False, True)


async def test_future_start_is_pending_and_current_stays(
    lic_tenants: list[uuid.UUID], clock: list[datetime]
) -> None:
    tenant = lic_tenants[0]
    first = await accept(tenant, licence_id="L-1", ends_on="2026-12-31")
    renewal = await accept(
        tenant,
        licence_id="L-2",
        modules=["notices_claims", "pmo"],
        starts_on="2027-01-01",
        ends_on="2027-12-31",
        issued_at="2026-05-01T00:00:00+00:00",
    )

    ent = await entitlements(tenant)

    assert ent.current is not None and ent.current.row_id == first
    assert [p.row_id for p in ent.pending] == [renewal]
    assert ent.licensed == frozenset({"notices_claims"})
    assert ent.ever_licensed == frozenset({"notices_claims", "pmo"})  # both files count


async def test_pending_becomes_current_on_start_date(
    lic_tenants: list[uuid.UUID], clock: list[datetime]
) -> None:
    tenant = lic_tenants[0]
    await accept(tenant, licence_id="L-1", ends_on="2026-12-31")
    renewal = await accept(
        tenant,
        licence_id="L-2",
        starts_on="2027-01-01",
        ends_on="2027-12-31",
        issued_at="2026-05-01T00:00:00+00:00",
    )

    clock.append(datetime(2026, 12, 31, 23, 59, tzinfo=RIYADH))
    before = await entitlements(tenant)
    clock.append(datetime(2027, 1, 1, 0, 0, tzinfo=RIYADH))
    after = await entitlements(tenant)

    assert before.current is not None and before.current.row_id != renewal
    assert [p.row_id for p in before.pending] == [renewal]
    assert after.current is not None and after.current.row_id == renewal
    assert after.pending == []
    assert (after.status, after.days_left) == ("active", 364)


async def test_status_active_grace_read_only_boundaries(
    lic_tenants: list[uuid.UUID], clock: list[datetime]
) -> None:
    tenant = lic_tenants[0]
    await accept(tenant, ends_on="2026-12-31", grace_days=30)

    seen: list[tuple[str, int | None]] = []
    # Times run forward (the stored date never moves back), all read in Asia/Riyadh time.
    for moment in (
        datetime(2026, 12, 31, 23, 59, tzinfo=RIYADH),  # ends_on itself is a full licensed day
        datetime(2027, 1, 1, 0, 0, tzinfo=RIYADH),  # ends_on + 1: grace starts
        datetime(2027, 1, 30, 23, 59, tzinfo=RIYADH),  # ends_on + 30: last grace day
        datetime(2027, 1, 31, 0, 0, tzinfo=RIYADH),  # ends_on + 31: read-only
    ):
        clock.append(moment)
        ent = await entitlements(tenant)
        seen.append((ent.status, ent.days_left))

    assert seen == [("active", 0), ("grace", -1), ("grace", -30), ("read_only", -31)]
    assert ent.read_only is True
    assert ent.grace_ends_on == date(2027, 1, 30)


async def test_tenant_time_not_utc_decides_the_day(
    lic_tenants: list[uuid.UUID], clock: list[datetime]
) -> None:
    tenant = lic_tenants[0]
    await accept(tenant, ends_on="2026-12-31")

    clock.append(datetime(2026, 12, 31, 20, 59, tzinfo=UTC))  # 23:59 in Riyadh
    assert (await entitlements(tenant)).status == "active"
    clock.append(datetime(2026, 12, 31, 21, 0, tzinfo=UTC))  # midnight in Riyadh
    assert (await entitlements(tenant)).status == "grace"


async def test_clock_set_back_uses_latest_seen(
    lic_tenants: list[uuid.UUID], clock: list[datetime], owner_engine: AsyncEngine
) -> None:
    tenant = lic_tenants[0]
    await accept(tenant, ends_on="2026-12-31", grace_days=30)
    clock.append(datetime(2027, 2, 15, 9, tzinfo=RIYADH))
    assert (await entitlements(tenant)).status == "read_only"

    clock.append(datetime(2026, 6, 1, 9, tzinfo=RIYADH))  # an administrator sets the clock back
    ent = await entitlements(tenant)

    assert ent.status == "read_only"
    assert ent.today == date(2027, 2, 15)
    async with owner_engine.connect() as conn:
        stored = await conn.scalar(
            text("select latest_seen from licence_clock where tenant_id = :t"), {"t": tenant}
        )
    assert stored == date(2027, 2, 15)  # never moved back


async def test_issued_at_after_clock_moves_today_forward(
    lic_tenants: list[uuid.UUID], clock: list[datetime]
) -> None:
    tenant = lic_tenants[0]
    # The server clock says 2026-06-01, but this licence was issued on 2027-02-10.
    await accept(
        tenant,
        starts_on="2026-01-01",
        ends_on="2027-01-31",
        issued_at="2027-02-10T08:00:00+00:00",
    )

    ent = await entitlements(tenant)

    assert ent.today == date(2027, 2, 10)
    assert ent.status == "grace"  # not "active" as the stale clock would say


async def test_future_issued_at_never_advances_the_stored_clock(
    lic_tenants: list[uuid.UUID], clock: list[datetime], owner_engine: AsyncEngine
) -> None:
    """The stored clock holds only real time seen: a mistyped future ``issued_at`` must not push
    it forward for good."""
    tenant = lic_tenants[0]
    await accept(tenant, ends_on="2027-12-31", issued_at="2027-02-10T08:00:00+00:00")

    await entitlements(tenant)

    async with owner_engine.connect() as conn:
        stored = await conn.scalar(
            text("select latest_seen from licence_clock where tenant_id = :t"), {"t": tenant}
        )
    assert stored == date(2026, 6, 1)


def _tamper(file_text: str, **changes: object) -> str:
    """Rewrite the payload line (more seats, say) and keep the old signature."""
    lines = file_text.splitlines()
    raw = base64.urlsafe_b64decode(lines[2].removeprefix("payload: ") + "==")
    edited = json.dumps({**json.loads(raw), **changes}).encode()
    lines[2] = "payload: " + base64.urlsafe_b64encode(edited).rstrip(b"=").decode()
    return "\n".join(lines) + "\n"


async def test_edited_row_ignored_on_load(
    lic_tenants: list[uuid.UUID], clock: list[datetime], owner_engine: AsyncEngine
) -> None:
    tenant = lic_tenants[0]
    old = await accept(tenant, licence_id="L-1", seats=5)
    new = await accept(tenant, licence_id="L-2", seats=5, issued_at="2026-05-01T00:00:00+00:00")
    ent = await entitlements(tenant)  # loads and caches both rows
    assert ent.current is not None and ent.current.row_id == new

    async with owner_engine.begin() as conn:  # someone edits the stored file: 500 seats
        file_text = await conn.scalar(
            text("select file_text from licences where id = :i"), {"i": new}
        )
        await conn.execute(
            text("update licences set file_text = :f where id = :i"),
            {"f": _tamper(file_text, seats=500), "i": new},
        )
    ent = await entitlements(tenant)

    assert ent.current is not None and ent.current.row_id == old  # back to the previous licence
    assert ent.current.payload.seats == 5

    async with owner_engine.begin() as conn:  # and the same for the only one that is left
        file_text = await conn.scalar(
            text("select file_text from licences where id = :i"), {"i": old}
        )
        await conn.execute(
            text("update licences set file_text = :f where id = :i"),
            {"f": _tamper(file_text, seats=500), "i": old},
        )
    ent = await entitlements(tenant)

    assert (ent.status, ent.current, ent.ever_licensed) == ("none", None, frozenset())


async def test_row_for_another_tenant_is_ignored(
    lic_tenants: list[uuid.UUID], clock: list[datetime], owner_engine: AsyncEngine
) -> None:
    mine, other = lic_tenants
    # A genuine licence of tenant `other`, copied into tenant `mine` by owner SQL.
    genuine = issue_text(tenant_id=other)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "insert into licences (tenant_id, licence_id, key_id, file_text, issued_at, "
                "starts_on, ends_on, seat_mode, accepted_by) values (:t, 'X', 'dev-1', :f, "
                "'2026-01-01Z', '2026-01-01', '2026-12-31', 'pooled', 'owner')"
            ),
            {"t": mine, "f": genuine},
        )

    assert (await entitlements(mine)).status == "none"
