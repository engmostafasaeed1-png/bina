"""Accepting licence files: checks, storage and audit."""

import asyncio
import uuid
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.auth import CurrentUser
from app.config import get_settings
from app.db import tenant_session
from app.licensing import state
from app.licensing.envelope import LicenceFileError
from app.licensing.store import AcceptedLicence, accept_licence
from tests.licensing.conftest import issue_text

pytestmark = pytest.mark.usefixtures("lic_tenants")

NOW = datetime(2026, 6, 1, 9, tzinfo=ZoneInfo("Asia/Riyadh"))


@pytest.fixture(autouse=True)
def fixed_now(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(state, "now", lambda: NOW)


def admin(tenant: uuid.UUID) -> CurrentUser:
    return CurrentUser(
        user_id="admin-1", tenant_id=tenant, email="a@example.com", roles=frozenset({"admin"})
    )


async def accept(tenant: uuid.UUID, file_text: str) -> AcceptedLicence:
    async with tenant_session(tenant) as session:
        return await accept_licence(session, admin(tenant), file_text, get_settings())


async def audit(owner_engine: AsyncEngine, tenant: uuid.UUID) -> list[Any]:
    async with owner_engine.connect() as conn:
        return list(
            await conn.execute(
                text(
                    "select action, actor_id, target_id, outcome, data from audit_events "
                    "where tenant_id = :t and action like 'licence.%' order by id"
                ),
                {"t": tenant},
            )
        )


async def test_accept_valid_licence_audited(
    lic_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = lic_tenants[0]
    file_text = issue_text(tenant_id=tenant, modules=["notices_claims", "bogus"])
    accepted = await accept(tenant, file_text)

    assert accepted.pending is False
    assert accepted.payload.licence_id == "LIC-2026-001"
    assert accepted.warnings == ["Unknown module 'bogus' ignored"]
    rows = await audit(owner_engine, tenant)
    assert [(r.action, r.actor_id, r.target_id, r.outcome) for r in rows] == [
        ("licence.accepted", "admin-1", "LIC-2026-001", "ok")
    ]
    assert rows[0].data == {
        "licence_id": "LIC-2026-001",
        "warnings": ["Unknown module 'bogus' ignored"],
    }
    async with owner_engine.connect() as conn:
        stored = (
            await conn.execute(
                text(
                    "select licence_id, key_id, seat_mode, accepted_by, activated_at, "
                    "file_text from licences where tenant_id = :t"
                ),
                {"t": tenant},
            )
        ).one()
    assert (stored.licence_id, stored.key_id, stored.seat_mode, stored.accepted_by) == (
        "LIC-2026-001",
        "dev-1",
        "pooled",
        "admin-1",
    )
    assert stored.activated_at is None
    assert stored.file_text == file_text


async def test_wrong_tenant_refused_and_audited(
    lic_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    mine, other = lic_tenants
    with pytest.raises(LicenceFileError) as caught:
        await accept(mine, issue_text(tenant_id=other))

    assert caught.value.code == "wrong_tenant"
    rows = await audit(owner_engine, mine)
    assert [(r.action, r.outcome, r.target_id, r.data) for r in rows] == [
        (
            "licence.refused",
            "refused",
            "LIC-2026-001",
            {"code": "wrong_tenant", "licence_id": "LIC-2026-001"},
        )
    ]
    assert await audit(owner_engine, other) == []
    async with owner_engine.connect() as conn:
        count = await conn.scalar(
            text("select count(*) from licences where tenant_id = any(:ids)"), {"ids": lic_tenants}
        )
    assert count == 0


async def test_wrong_edition_refused(
    lic_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = lic_tenants[0]
    assert get_settings().edition == "saas"
    with pytest.raises(LicenceFileError) as caught:
        await accept(tenant, issue_text(tenant_id=tenant, edition="on_premise"))

    assert caught.value.code == "wrong_edition"
    assert [(r.action, r.outcome) for r in await audit(owner_engine, tenant)] == [
        ("licence.refused", "refused")
    ]


async def test_unreadable_file_refused_and_audited_without_licence_id(
    lic_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = lic_tenants[0]
    with pytest.raises(LicenceFileError) as caught:
        await accept(tenant, "not a licence")

    assert caught.value.code == "not_a_licence"
    rows = await audit(owner_engine, tenant)
    assert [(r.outcome, r.data) for r in rows] == [("refused", {"code": "not_a_licence"})]


async def test_older_or_same_issued_at_refused_not_newer(
    lic_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = lic_tenants[0]
    first = issue_text(tenant_id=tenant, licence_id="L-2", issued_at="2026-03-01T00:00:00+00:00")
    await accept(tenant, first)

    older = issue_text(tenant_id=tenant, licence_id="L-1", issued_at="2026-02-01T00:00:00+00:00")
    for refused in (older, first):  # the same file again is "not newer" too
        with pytest.raises(LicenceFileError) as caught:
            await accept(tenant, refused)
        assert caught.value.code == "not_newer"

    newer = issue_text(tenant_id=tenant, licence_id="L-3", issued_at="2026-03-01T00:00:01+00:00")
    await accept(tenant, newer)
    codes = [(r.action, (r.data or {}).get("code")) for r in await audit(owner_engine, tenant)]
    assert codes == [
        ("licence.accepted", None),
        ("licence.refused", "not_newer"),
        ("licence.refused", "not_newer"),
        ("licence.accepted", None),
    ]


async def test_reused_licence_id_refused(lic_tenants: list[uuid.UUID]) -> None:
    tenant = lic_tenants[0]
    await accept(tenant, issue_text(tenant_id=tenant))
    with pytest.raises(LicenceFileError) as caught:
        await accept(tenant, issue_text(tenant_id=tenant, issued_at="2026-03-01T00:00:00+00:00"))
    assert caught.value.code == "duplicate_licence_id"


async def test_licence_rows_cannot_be_changed_or_deleted_by_the_app(
    lic_tenants: list[uuid.UUID],
) -> None:
    tenant = lic_tenants[0]
    await accept(tenant, issue_text(tenant_id=tenant))
    for statement in (
        "delete from licences",
        "update licences set file_text = 'x'",
        "update licences set ends_on = '2099-01-01'",
    ):
        with pytest.raises(DBAPIError, match="permission denied"):
            async with tenant_session(tenant) as session:
                await session.execute(text(statement))
    async with tenant_session(tenant) as session:  # activated_at alone may be set
        await session.execute(text("update licences set activated_at = now()"))


async def test_future_start_is_accepted_as_pending(lic_tenants: list[uuid.UUID]) -> None:
    tenant = lic_tenants[0]
    first = await accept(tenant, issue_text(tenant_id=tenant, licence_id="L-1"))
    renewal = await accept(
        tenant,
        issue_text(
            tenant_id=tenant,
            licence_id="L-2",
            starts_on="2027-01-01",
            ends_on="2027-12-31",
            issued_at="2026-05-01T00:00:00+00:00",
        ),
    )

    assert first.pending is False
    assert renewal.pending is True


async def test_racing_uploads_only_one_wins_and_none_crash(
    lic_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = lic_tenants[0]
    # Same issued_at, different ids: only one may be stored. Same id, different issued_at: ditto.
    files = [
        issue_text(tenant_id=tenant, licence_id="L-A"),
        issue_text(tenant_id=tenant, licence_id="L-B"),
        issue_text(tenant_id=tenant, licence_id="L-A", issued_at="2026-02-01T00:00:00+00:00"),
        issue_text(tenant_id=tenant, licence_id="L-A", issued_at="2026-03-01T00:00:00+00:00"),
    ]
    results = await asyncio.gather(*(accept(tenant, f) for f in files), return_exceptions=True)

    failures = [r for r in results if isinstance(r, Exception)]
    assert all(isinstance(f, LicenceFileError) for f in failures), failures
    assert {f.code for f in failures if isinstance(f, LicenceFileError)} <= {
        "not_newer",
        "duplicate_licence_id",
    }
    async with owner_engine.connect() as conn:
        rows = list(
            await conn.execute(
                text("select licence_id, issued_at from licences where tenant_id = :t"),
                {"t": tenant},
            )
        )
    assert len(rows) == len(results) - len(failures)
    assert len({r.licence_id for r in rows}) == len(rows)
    assert len({r.issued_at for r in rows}) == len(rows)  # every stored one is strictly newer
    refused = [r for r in await audit(owner_engine, tenant) if r.action == "licence.refused"]
    assert len(refused) == len(failures)


async def test_other_tenant_sees_no_rows_through_rls(lic_tenants: list[uuid.UUID]) -> None:
    a, b = lic_tenants
    await accept(a, issue_text(tenant_id=a))
    async with tenant_session(a) as session:
        assert await session.scalar(text("select count(*) from licences")) == 1
        assert await session.scalar(text("select count(*) from licence_clock")) == 1

    async with tenant_session(b) as session:  # no where clause: only row-level security filters
        assert await session.scalar(text("select count(*) from licences")) == 0
        assert await session.scalar(text("select count(*) from licence_clock")) == 0
        await session.execute(text("update licence_clock set latest_seen = '2099-01-01'"))
    async with tenant_session(a) as session:  # b's update touched nothing of a's
        seen = await session.scalar(text("select latest_seen from licence_clock"))
    assert seen == NOW.date()

    with pytest.raises(DBAPIError, match="permission denied"):
        async with tenant_session(a) as session:
            await session.execute(text("delete from licence_clock"))
