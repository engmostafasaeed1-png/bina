"""The escrow tables: tenant isolation, one live draw per stage, and the column checks."""

import uuid
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import tenant_session

pytestmark = pytest.mark.usefixtures("tenants")


@pytest_asyncio.fixture
async def own(owner_engine: AsyncEngine) -> AsyncIterator[list[uuid.UUID]]:
    """Two tenant ids whose projects (and, by cascade, escrow rows) go afterwards."""
    ids = [uuid.uuid4(), uuid.uuid4()]
    yield ids
    async with owner_engine.begin() as conn:
        await conn.execute(text("delete from projects where tenant_id = any(:ids)"), {"ids": ids})


async def _project(owner: AsyncEngine, tenant: uuid.UUID) -> uuid.UUID:
    async with owner.begin() as conn:
        row = await conn.execute(
            text(
                "insert into projects (tenant_id, name, code, created_by, contract_role) "
                "values (:t, 'Tower', 'TWR', 'u', 'employer') returning id"
            ),
            {"t": tenant},
        )
        return uuid.UUID(str(row.scalar_one()))


async def _account(
    owner: AsyncEngine, tenant: uuid.UUID, project: uuid.UUID, last4: str | None = "1234"
) -> uuid.UUID:
    async with owner.begin() as conn:
        row = await conn.execute(
            text(
                "insert into escrow_accounts (tenant_id, project_id, regime, licence_number, "
                "bank_name, account_last4, currency) "
                "values (:t, :p, 'sa_wafi', 'L-1', 'Bank', :l, 'SAR') returning id"
            ),
            {"t": tenant, "p": project, "l": last4},
        )
        return uuid.UUID(str(row.scalar_one()))


async def _stage(
    owner: AsyncEngine,
    tenant: uuid.UUID,
    account: uuid.UUID,
    kind: str = "cumulative_share",
    share: str | None = "10",
) -> uuid.UUID:
    async with owner.begin() as conn:
        row = await conn.execute(
            text(
                "insert into escrow_stages (tenant_id, account_id, position, name, "
                "threshold_pct, release_kind, release_share_pct) "
                "values (:t, :a, 1, 'Foundations', 20, :k, :s) returning id"
            ),
            {"t": tenant, "a": account, "k": kind, "s": share},
        )
        return uuid.UUID(str(row.scalar_one()))


async def _draw(owner: AsyncEngine, tenant: uuid.UUID, stage: uuid.UUID, status: str) -> None:
    async with owner.begin() as conn:
        await conn.execute(
            text(
                "insert into escrow_draws (tenant_id, account_id, stage_id, status, "
                "requested_amount, created_by) "
                "select :t, account_id, id, :s, 1000, 'u' from escrow_stages where id = :st"
            ),
            {"t": tenant, "st": stage, "s": status},
        )


async def test_rls_hides_other_tenants_escrow(
    owner_engine: AsyncEngine, own: list[uuid.UUID]
) -> None:
    t1, t2 = own
    mine = await _account(owner_engine, t1, await _project(owner_engine, t1))
    await _account(owner_engine, t2, await _project(owner_engine, t2))

    async with tenant_session(t1) as session:
        seen = (await session.execute(text("select id from escrow_accounts"))).scalars().all()

    assert seen == [mine]


async def test_second_live_draw_for_stage_violates_index(
    owner_engine: AsyncEngine, own: list[uuid.UUID]
) -> None:
    t1 = own[0]
    account = await _account(owner_engine, t1, await _project(owner_engine, t1))
    stage = await _stage(owner_engine, t1, account)

    await _draw(owner_engine, t1, stage, "rejected")
    await _draw(owner_engine, t1, stage, "draft")
    with pytest.raises(IntegrityError):
        await _draw(owner_engine, t1, stage, "draft")


async def test_stage_release_check(owner_engine: AsyncEngine, own: list[uuid.UUID]) -> None:
    t1 = own[0]
    account = await _account(owner_engine, t1, await _project(owner_engine, t1))

    with pytest.raises(IntegrityError):
        await _stage(owner_engine, t1, account, kind="cumulative_share", share=None)


async def test_account_last4_must_be_digits(
    owner_engine: AsyncEngine, own: list[uuid.UUID]
) -> None:
    t1 = own[0]
    project = await _project(owner_engine, t1)

    with pytest.raises(IntegrityError):
        await _account(owner_engine, t1, project, last4="12ab")
