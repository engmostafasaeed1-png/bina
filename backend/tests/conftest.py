"""Shared fixtures. DB tests need the Compose Postgres with `alembic upgrade head` applied.

They skip when the database refuses connections or times out. Set BINA_REQUIRE_DB=1 (CI does)
to fail instead of skip. Other errors, such as a wrong password, always fail.
"""

import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.config import get_settings
from app.db import get_engine
from app.licensing import seats, state
from app.licensing.catalogue import MODULES, ModuleKey
from app.licensing.payload import LicencePayload

pytest_plugins = ["tests.jwt_helpers"]


@pytest_asyncio.fixture
async def owner_engine() -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(get_settings().database_owner_url)
    try:
        async with engine.connect() as conn:
            await conn.execute(text("select 1"))
    except OSError as exc:  # connection refused / timeout; auth or SQL errors propagate
        await engine.dispose()
        if os.environ.get("BINA_REQUIRE_DB") == "1":
            pytest.fail(f"Postgres required (BINA_REQUIRE_DB=1) but not reachable: {exc}")
        pytest.skip(f"Postgres not reachable (start it with docker compose up -d db): {exc}")
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture
async def app_engine_reset() -> AsyncIterator[None]:
    """Drop the cached runtime-role engine after the test (asyncpg pools are loop-bound)."""
    yield
    await get_engine().dispose()
    get_engine.cache_clear()


_EVER = date(2999, 12, 31)


async def _licensed_entitlements(session: object, tenant_id: uuid.UUID) -> state.Entitlements:
    """An active licence with every catalogue module (stands in for ``load_entitlements``)."""
    payload = LicencePayload(
        licence_id="TEST-ALL",
        customer_name="Test Co",
        tenant_id=tenant_id,
        edition="saas",
        seat_mode="pooled",
        seats=9999,
        modules=list(MODULES),
        starts_on=date(2000, 1, 1),
        ends_on=_EVER,
        issued_at=datetime(2000, 1, 1, tzinfo=UTC),
    )
    current = state.VerifiedLicence(
        row_id=uuid.uuid4(),
        key_id="test",
        payload=payload,
        warnings=(),
        accepted_by="test",
        accepted_at=datetime(2000, 1, 1, tzinfo=UTC),
    )
    every: frozenset[ModuleKey] = frozenset(MODULES)
    return state.Entitlements(
        tenant_id=tenant_id,
        status="active",
        today=date(2026, 1, 1),
        current=current,
        pending=[],
        licensed=every,
        ever_licensed=every,
        days_left=None,
        grace_ends_on=None,
        dev_licence=False,
    )


async def _always_seated(*_: object) -> bool:
    return True


@pytest_asyncio.fixture(autouse=True)
async def licensed(request: pytest.FixtureRequest) -> AsyncIterator[None]:
    """Every test runs under an active licence with all modules and a seat for everybody.

    Tests marked ``real_licence`` (the licensing tests) get the real functions. Callers use
    ``state.load_entitlements`` and ``seats.has_seat`` through their modules, so this applies.
    It uses its own ``MonkeyPatch`` rather than the ``monkeypatch`` fixture: that fixture would
    then be set up first and undone last, after fixtures such as ``tenants`` that clean up with
    functions a test has patched.

    The guard opens a tenant session on every request, so the runtime engine now exists in tests
    that never touched the database. asyncpg pools are loop-bound: drop it after each test.
    """
    if request.node.get_closest_marker("real_licence") is not None:
        yield
        return
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(state, "load_entitlements", _licensed_entitlements)
        patch.setattr(seats, "has_seat", _always_seated)
        yield
    if get_engine.cache_info().currsize:
        await get_engine().dispose()
        get_engine.cache_clear()
