"""Migration 0030 (platform tables): singleton settings, grants, owner role, event log."""

import subprocess
import sys
import uuid
from pathlib import Path
from typing import Annotated, Any

import pytest
from fastapi import Depends, FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.auth import CurrentUser
from app.db import get_engine
from app.platform.auth import require_platform_owner
from app.platform.events import record_platform_event
from app.roles import ForbiddenError, forbidden_handler
from tests.jwt_helpers import make_token

pytestmark = pytest.mark.usefixtures("app_engine_reset")

BACKEND = Path(__file__).parents[2]


async def test_settings_singleton_row_exists_with_defaults(owner_engine: AsyncEngine) -> None:
    async with owner_engine.connect() as conn:
        rows = (await conn.execute(text("select * from platform_settings"))).mappings().all()
    assert len(rows) == 1
    row = rows[0]
    assert row["id"] == 1
    assert row["provider"] == "anthropic"
    assert row["model"] == "claude-opus-5-5"
    assert row["enabled"] is False
    assert str(row["monthly_cap_usd"]) == "50.00"
    for column in (
        "api_key_encrypted",
        "api_key_last4",
        "demo_tenant_id",
        "platform_tenant_id",
        "demo_seed_day",
        "demo_seed",
    ):
        assert column in row, column
    assert row["api_key_encrypted"] is None
    assert row["demo_seed_day"] is None and row["demo_seed"] is None


async def test_settings_stays_a_single_row(owner_engine: AsyncEngine) -> None:
    with pytest.raises(DBAPIError):
        async with owner_engine.begin() as conn:
            await conn.execute(text("insert into platform_settings (id) values (2)"))


async def test_runtime_role_cannot_delete_settings_or_usage() -> None:
    engine = get_engine()
    async with engine.begin() as conn:
        assert (await conn.execute(text("select count(*) from platform_settings"))).scalar() == 1
        await conn.execute(text("update platform_settings set updated_by = 'test' where id = 1"))
        await conn.execute(
            text(
                "insert into ai_usage (tenant_id, task, model, input_tokens, output_tokens, "
                "usd_estimate) values (:t, 'ask', 'm', 1, 1, 0.001)"
            ),
            {"t": uuid.uuid4()},
        )
    for statement in (
        "delete from platform_settings",
        "delete from ai_usage",
        "update ai_usage set task = 'x'",
        "delete from platform_events",
        "update platform_events set action = 'x'",
    ):
        with pytest.raises(ProgrammingError, match="permission denied"):
            async with engine.begin() as conn:
                await conn.execute(text(statement))


async def test_runtime_role_has_exactly_the_granted_rights(owner_engine: AsyncEngine) -> None:
    async with owner_engine.connect() as conn:
        granted = {
            (r.table_name, r.privilege_type)
            for r in await conn.execute(
                text(
                    "select table_name, privilege_type from information_schema.role_table_grants "
                    "where grantee = 'bina_app' and table_name in "
                    "('platform_settings', 'ai_usage', 'platform_events')"
                )
            )
        }
        sequences = {
            r.relname
            for r in await conn.execute(
                text(
                    "select c.relname from pg_class c where c.relkind = 'S' and "
                    "c.relname in ('ai_usage_id_seq', 'platform_events_id_seq') and "
                    "has_sequence_privilege('bina_app', c.oid, 'usage')"
                )
            )
        }
    assert granted == {
        ("platform_settings", "SELECT"),
        ("platform_settings", "UPDATE"),
        ("ai_usage", "SELECT"),
        ("ai_usage", "INSERT"),
        ("platform_events", "SELECT"),
        ("platform_events", "INSERT"),
    }
    assert sequences == {"ai_usage_id_seq", "platform_events_id_seq"}


async def test_platform_tables_have_no_row_level_security(owner_engine: AsyncEngine) -> None:
    async with owner_engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "select relname, relrowsecurity from pg_class where relname in "
                    "('platform_settings', 'ai_usage', 'platform_events')"
                )
            )
        ).all()
    assert len(rows) == 3
    assert not any(r.relrowsecurity for r in rows)


def _owner_app() -> FastAPI:
    app = FastAPI()
    app.add_exception_handler(ForbiddenError, forbidden_handler)

    @app.get("/probe")
    async def probe(
        user: Annotated[CurrentUser, Depends(require_platform_owner())],
    ) -> dict[str, str]:
        return {"user": user.user_id}

    return app


@pytest.mark.usefixtures("jwks_patched")
async def test_require_platform_owner_rejects_admin_and_accepts_owner() -> None:
    tenant = uuid.uuid4()
    async with AsyncClient(transport=ASGITransport(app=_owner_app()), base_url="http://t") as c:

        async def get(*roles: str) -> Any:
            token = make_token(tenant, list(roles))
            return await c.get("/probe", headers={"Authorization": f"Bearer {token}"})

        for roles in (["admin"], ["admin", "contracts_manager"], []):
            denied = await get(*roles)
            assert denied.status_code == 403, roles
            assert denied.json()["code"] == "forbidden"
        assert (await get("platform_owner")).status_code == 200
        assert (await get("platform_owner", "admin")).status_code == 200


async def test_platform_event_recorded() -> None:
    subject = f"demo-{uuid.uuid4()}"
    async with AsyncSession(get_engine()) as session, session.begin():
        await record_platform_event(
            session, "owner@example.com", "ai.key_set", subject, {"last4": "1234"}
        )
    async with get_engine().connect() as conn:
        row = (
            await conn.execute(
                text(
                    "select actor, action, subject, data, created_at from platform_events "
                    "where subject = :s"
                ),
                {"s": subject},
            )
        ).one()
    assert (row.actor, row.action, row.subject) == ("owner@example.com", "ai.key_set", subject)
    assert row.data == {"last4": "1234"}
    assert row.created_at is not None


def _alembic(*args: str) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


async def test_downgrade_and_upgrade_round_trip(owner_engine: AsyncEngine) -> None:
    tables = ("platform_settings", "ai_usage", "platform_events")

    async def present() -> set[str]:
        async with owner_engine.connect() as conn:
            return {
                r[0]
                for r in await conn.execute(
                    text("select tablename from pg_tables where tablename = any(:t)"),
                    {"t": list(tables)},
                )
            }

    assert await present() == set(tables)
    _alembic("downgrade", "0029")
    try:
        assert await present() == set()
    finally:
        _alembic("upgrade", "head")
    assert await present() == set(tables)
    async with owner_engine.connect() as conn:
        count = (await conn.execute(text("select count(*) from platform_settings"))).scalar()
    assert count == 1
