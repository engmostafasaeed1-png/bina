"""The escalation tables: tenant isolation, the column checks and the job kind."""

import uuid
from collections.abc import AsyncIterator
from datetime import date

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import tenant_session

pytestmark = pytest.mark.usefixtures("tenants")


@pytest_asyncio.fixture
async def own(owner_engine: AsyncEngine) -> AsyncIterator[list[uuid.UUID]]:
    """Two tenant ids whose projects and series (and, by cascade, the rest) go afterwards."""
    ids = [uuid.uuid4(), uuid.uuid4()]
    yield ids
    async with owner_engine.begin() as conn:
        await conn.execute(text("delete from projects where tenant_id = any(:ids)"), {"ids": ids})
        await conn.execute(
            text("delete from escalation_series where tenant_id = any(:ids)"), {"ids": ids}
        )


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


async def _series(owner: AsyncEngine, tenant: uuid.UUID, name: str = "Steel") -> uuid.UUID:
    async with owner.begin() as conn:
        row = await conn.execute(
            text(
                "insert into escalation_series (tenant_id, name_en, name_ar, country, created_by) "
                "values (:t, :n, :n, 'SA', 'u') returning id"
            ),
            {"t": tenant, "n": name},
        )
        return uuid.UUID(str(row.scalar_one()))


async def _value(
    owner: AsyncEngine, tenant: uuid.UUID, series: uuid.UUID, month: str = "2025-12-01"
) -> None:
    async with owner.begin() as conn:
        await conn.execute(
            text(
                "insert into escalation_index_values (tenant_id, series_id, month, value, "
                "status, updated_by) values (:t, :s, :m, 138, 'final', 'u')"
            ),
            {"t": tenant, "s": series, "m": date.fromisoformat(month)},
        )


async def _contract(owner: AsyncEngine, tenant: uuid.UUID, **over: str | int | None) -> None:
    cols: dict[str, str | int | None] = {"lag_months": 0, "threshold_pct": None}
    cols.update(over)
    project = await _project(owner, tenant)
    async with owner.begin() as conn:
        await conn.execute(
            text(
                "insert into escalation_contracts (tenant_id, project_id, currency, "
                "contract_value, completion_date, base_month, lag_months, fixed_portion, "
                "threshold_pct, threshold_mode, created_by) values (:t, :p, 'SAR', 1000000, "
                "'2027-01-31', '2025-01-01', :lag_months, 0.2, :threshold_pct, :mode, 'u')"
            ),
            {"t": tenant, "p": project, "mode": cols.pop("mode", None), **cols},
        )


async def test_rls_hides_other_tenants_series(
    owner_engine: AsyncEngine, own: list[uuid.UUID]
) -> None:
    t1, t2 = own
    mine = await _series(owner_engine, t1)
    await _series(owner_engine, t2)

    async with tenant_session(t1) as session:
        seen = (await session.execute(text("select id from escalation_series"))).scalars().all()

    assert seen == [mine]


async def test_month_must_be_first_day(owner_engine: AsyncEngine, own: list[uuid.UUID]) -> None:
    series = await _series(owner_engine, own[0])

    with pytest.raises(IntegrityError):
        await _value(owner_engine, own[0], series, "2025-12-15")


async def test_one_value_per_series_month(owner_engine: AsyncEngine, own: list[uuid.UUID]) -> None:
    series = await _series(owner_engine, own[0])
    await _value(owner_engine, own[0], series)

    with pytest.raises(IntegrityError):
        await _value(owner_engine, own[0], series)


async def test_threshold_mode_needs_threshold(
    owner_engine: AsyncEngine, own: list[uuid.UUID]
) -> None:
    with pytest.raises(IntegrityError):
        await _contract(owner_engine, own[0], mode="full")


async def test_threshold_with_mode_is_accepted(
    owner_engine: AsyncEngine, own: list[uuid.UUID]
) -> None:
    await _contract(owner_engine, own[0], mode="excess", threshold_pct="5")


async def test_lag_range(owner_engine: AsyncEngine, own: list[uuid.UUID]) -> None:
    with pytest.raises(IntegrityError):
        await _contract(owner_engine, own[0], lag_months=13)


async def test_job_kind_escalation_suggest_accepted(
    owner_engine: AsyncEngine, own: list[uuid.UUID]
) -> None:
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "insert into jobs (tenant_id, kind, ref_id) values (:t, 'escalation_suggest', :r)"
            ),
            {"t": own[0], "r": uuid.uuid4()},
        )
        await conn.execute(
            text("delete from jobs where tenant_id = :t and kind = 'escalation_suggest'"),
            {"t": own[0]},
        )
