"""Audit log tests against the Compose Postgres (needs `alembic upgrade head` applied)."""

import uuid
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.audit import record_event
from app.auth import CurrentUser
from app.db import tenant_session


def make_user(tenant_id: uuid.UUID) -> CurrentUser:
    return CurrentUser(
        user_id="user-1", tenant_id=tenant_id, email="u@example.com", roles=frozenset({"admin"})
    )


@pytest_asyncio.fixture
async def tenants(
    owner_engine: AsyncEngine, app_engine_reset: None
) -> AsyncIterator[list[uuid.UUID]]:
    ids = [uuid.uuid4(), uuid.uuid4()]
    yield ids
    async with owner_engine.begin() as conn:  # bina_app cannot delete audit rows; the owner can
        await conn.execute(
            text("delete from audit_events where tenant_id = any(:ids)"), {"ids": ids}
        )


async def test_record_event_persists_row(tenants: list[uuid.UUID]) -> None:
    tenant = tenants[0]
    async with tenant_session(tenant) as session:
        await record_event(
            session, make_user(tenant), "document.upload", "document", "doc-1", data={"pages": 3}
        )
    async with tenant_session(tenant) as session:
        row = (await session.execute(text("select * from audit_events"))).mappings().one()
    assert row["tenant_id"] == tenant
    assert row["actor_id"] == "user-1"
    assert row["action"] == "document.upload"
    assert row["target_type"] == "document"
    assert row["target_id"] == "doc-1"
    assert row["outcome"] == "ok"
    assert row["data"] == {"pages": 3}
    assert row["at"] is not None


async def test_record_event_without_data_stores_sql_null(tenants: list[uuid.UUID]) -> None:
    tenant = tenants[0]
    await _seed(tenant)
    async with tenant_session(tenant) as session:
        is_null = (
            await session.execute(text("select data is null from audit_events"))
        ).scalar_one()
    assert is_null is True


async def test_record_event_rejects_unknown_outcome(tenants: list[uuid.UUID]) -> None:
    tenant = tenants[0]
    with pytest.raises(IntegrityError) as exc:
        async with tenant_session(tenant) as session:
            await record_event(
                session,
                make_user(tenant),
                "a",
                "t",
                "1",
                outcome="bogus",  # type: ignore[arg-type]
            )
    assert "audit_events_outcome_check" in str(exc.value)


async def _seed(tenant: uuid.UUID) -> None:
    async with tenant_session(tenant) as session:
        await record_event(session, make_user(tenant), "x", "thing", "1")


@pytest.mark.parametrize(
    "statement", ["update audit_events set action = 'tampered'", "delete from audit_events"]
)
async def test_update_and_delete_audit_rows_are_denied(
    tenants: list[uuid.UUID], statement: str
) -> None:
    tenant = tenants[0]
    await _seed(tenant)
    with pytest.raises(DBAPIError) as excinfo:
        async with tenant_session(tenant) as session:
            await session.execute(text(statement))
    assert "permission denied" in str(excinfo.value.orig).lower()
    assert type(excinfo.value.orig.__cause__).__name__ == "InsufficientPrivilegeError"  # type: ignore[union-attr]


async def test_truncate_audit_is_denied(tenants: list[uuid.UUID]) -> None:
    tenant = tenants[0]
    with pytest.raises(DBAPIError) as excinfo:
        async with tenant_session(tenant) as session:
            await session.execute(text("truncate audit_events"))
    assert "permission denied" in str(excinfo.value.orig).lower()


async def test_audit_rows_are_tenant_scoped(tenants: list[uuid.UUID]) -> None:
    a, b = tenants
    await _seed(a)
    async with tenant_session(b) as session:
        await record_event(session, make_user(b), "y", "thing", "2")
    async with tenant_session(a) as session:
        actions = (await session.execute(text("select action from audit_events"))).scalars().all()
    assert actions == ["x"]
    with pytest.raises(DBAPIError) as exc:  # cannot write an event for another tenant
        async with tenant_session(a) as session:
            await record_event(session, make_user(b), "z", "thing", "3")
    assert "row-level security" in str(exc.value)
