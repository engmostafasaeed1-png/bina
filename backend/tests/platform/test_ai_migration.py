"""Migration 0031 (AI providers, routing, pins, results): schema, grants and the data move.

The shared development database holds the owner's real settings and demo data, so these tests
never run a downgrade/upgrade cycle against it (0030's round trip test already drops and
rebuilds the platform tables). The data move is a function of the migration, ``move_data``;
each test sets up its rows inside a transaction on the owner connection, calls it, asserts, and
rolls back, so nothing it does is kept.
"""

import importlib.util
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from types import ModuleType

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.ai import pricing

KEY = b"\x00encrypted-key-bytes\xff"
JOBS = {"questions", "reading", "drafting", "links"}
NOW = datetime(2026, 11, 27, 9, 30, tzinfo=UTC)
NEW_TABLES = ("ai_providers", "ai_routing", "ai_company_pins", "ai_eval_results")


def _migration() -> ModuleType:
    path = Path(__file__).parents[2] / "alembic" / "versions" / "0031_ai_providers.py"
    spec = importlib.util.spec_from_file_location("migration_0031", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@asynccontextmanager
async def _rolled_back(
    engine: AsyncEngine,
    *,
    model: str = "claude-sonnet-5-5-20261101",
    key: bytes | None = KEY,
    enabled: bool = True,
    tasks: tuple[str, ...] = ("ask_document", "letter_events", "mystery"),
) -> AsyncIterator[AsyncConnection]:
    """A transaction with the state the migration starts from, after ``move_data`` has run."""
    async with engine.connect() as conn:
        trans = await conn.begin()
        try:
            await conn.execute(text("delete from ai_routing"))
            await conn.execute(text("delete from ai_company_pins"))
            await conn.execute(text("delete from ai_providers"))
            await conn.execute(text("delete from ai_usage"))
            await conn.execute(
                text(
                    "update platform_settings set model = :m, api_key_encrypted = :k, "
                    "api_key_last4 = :l, enabled = :e where id = 1"
                ),
                {"m": model, "k": key, "l": None if key is None else "wxyz", "e": enabled},
            )
            for task in tasks:
                await conn.execute(
                    text(
                        "insert into ai_usage (tenant_id, task, model, input_tokens, "
                        "output_tokens, usd_estimate, provider, job, outcome) values "
                        "(gen_random_uuid(), :t, :m, 10, 5, 0.01, 'x', 'x', 'x')"
                    ),
                    {"t": task, "m": model},
                )
            await conn.run_sync(lambda c: _migration().move_data(c, NOW))
            yield conn
        finally:
            await trans.rollback()


async def test_key_and_model_move_to_the_claude_provider(owner_engine: AsyncEngine) -> None:
    async with _rolled_back(owner_engine) as conn:
        rows = (await conn.execute(text("select * from ai_providers"))).mappings().all()
        assert len(rows) == 1
        row = rows[0]
        assert (row["name"], row["kind"], row["base_url"]) == ("Claude", "claude", None)
        assert row["model"] == "claude-sonnet-5-5-20261101"
        assert bytes(row["api_key_encrypted"]) == KEY
        assert row["api_key_last4"] == "wxyz"
        assert row["enabled"] is True
        assert (row["price_in_usd"], row["price_out_usd"]) == (Decimal(2), Decimal(10))
        assert row["context_tokens"] == 200_000
        assert (row["confirmed_by"], row["confirmed_at"]) == ("migration", NOW)
        routing = (await conn.execute(text("select * from ai_routing"))).mappings().all()
        assert {r["job"] for r in routing} == JOBS
        assert {r["primary_id"] for r in routing} == {row["id"]}
        assert {r["fallback_id"] for r in routing} == {None}


async def test_usage_rows_carry_provider_job_and_outcome(owner_engine: AsyncEngine) -> None:
    async with _rolled_back(owner_engine) as conn:
        rows = (await conn.execute(text("select task, provider, job, outcome from ai_usage"))).all()
    assert {r.task: (r.provider, r.job, r.outcome) for r in rows} == {
        "ask_document": ("Claude", "questions", "answered"),
        "letter_events": ("Claude", "reading", "answered"),
        "mystery": ("Claude", "questions", "answered"),
    }


async def test_every_known_task_gets_its_job(owner_engine: AsyncEngine) -> None:
    tasks = ("ask_document", "notice_register", "letter_events", "notice_letter", "pmo_link_match")
    async with _rolled_back(owner_engine, tasks=tasks) as conn:
        rows = (await conn.execute(text("select task, job from ai_usage"))).all()
    assert {r.task: r.job for r in rows} == {
        "ask_document": "questions",
        "notice_register": "reading",
        "letter_events": "reading",
        "notice_letter": "drafting",
        "pmo_link_match": "links",
    }


async def test_provider_is_created_without_a_key(owner_engine: AsyncEngine) -> None:
    async with _rolled_back(owner_engine, key=None, enabled=False) as conn:
        row = (await conn.execute(text("select * from ai_providers"))).mappings().one()
        routed = (await conn.execute(text("select count(*) from ai_routing"))).scalar_one()
    assert row["name"] == "Claude"
    assert row["api_key_encrypted"] is None and row["api_key_last4"] is None
    assert row["enabled"] is False
    assert routed == 4


@pytest.mark.parametrize(
    ("model", "prices"),
    [
        ("claude-opus-5-5", (Decimal(4), Decimal(20))),
        ("claude-haiku-5-5", (Decimal("0.1"), Decimal("0.5"))),
        ("some-unpriced-model", (Decimal(4), Decimal(20))),
    ],
)
async def test_prices_follow_the_model_family(
    owner_engine: AsyncEngine, model: str, prices: tuple[Decimal, Decimal]
) -> None:
    async with _rolled_back(owner_engine, model=model) as conn:
        row = (await conn.execute(text("select * from ai_providers"))).mappings().one()
    assert (row["price_in_usd"], row["price_out_usd"]) == prices


def test_migration_prices_match_the_application_table() -> None:
    migration = _migration()
    assert migration.PRICES == pricing.PRICES
    assert migration.HIGHEST == pricing._HIGHEST


async def test_new_tables_have_no_row_level_security(owner_engine: AsyncEngine) -> None:
    async with owner_engine.connect() as conn:
        rows = (
            await conn.execute(
                text("select relname, relrowsecurity from pg_class where relname = any(:t)"),
                {"t": list(NEW_TABLES)},
            )
        ).all()
    assert {r.relname for r in rows} == set(NEW_TABLES)
    assert not any(r.relrowsecurity for r in rows)


async def test_runtime_role_has_exactly_the_granted_rights(owner_engine: AsyncEngine) -> None:
    async with owner_engine.connect() as conn:
        granted = {
            (r.table_name, r.privilege_type)
            for r in await conn.execute(
                text(
                    "select table_name, privilege_type from information_schema.role_table_grants "
                    "where grantee = 'bina_app' and table_name = any(:t)"
                ),
                {"t": list(NEW_TABLES)},
            )
        }
    crud = ("SELECT", "INSERT", "UPDATE", "DELETE")
    assert granted == {
        (table, right)
        for table in ("ai_providers", "ai_routing", "ai_company_pins")
        for right in crud
    } | {("ai_eval_results", "SELECT"), ("ai_eval_results", "INSERT")}


async def test_database_enforces_kind_job_and_cascade(owner_engine: AsyncEngine) -> None:
    insert = (
        "insert into ai_providers (name, kind, model, price_in_usd, price_out_usd, "
        "context_tokens) values (:n, :k, 'm', 1, 1, 1000) returning id"
    )
    async with owner_engine.connect() as conn:
        trans = await conn.begin()
        try:
            with pytest.raises(IntegrityError):
                async with conn.begin_nested():
                    await conn.execute(text(insert), {"n": "Bad", "k": "other"})
            provider = (
                await conn.execute(text(insert), {"n": "Test", "k": "openai_compatible"})
            ).scalar_one()
            with pytest.raises(IntegrityError):
                async with conn.begin_nested():
                    await conn.execute(
                        text("insert into ai_routing (job, primary_id) values ('nope', :p)"),
                        {"p": provider},
                    )
            await conn.execute(
                text(
                    "insert into ai_eval_results (provider_id, model, job, prompt_version, "
                    "score, passed) values (:p, 'm', 'questions', 'v1', 0.9, true)"
                ),
                {"p": provider},
            )
            await conn.execute(text("delete from ai_providers where id = :p"), {"p": provider})
            left = (
                await conn.execute(
                    text("select count(*) from ai_eval_results where provider_id = :p"),
                    {"p": provider},
                )
            ).scalar_one()
            assert left == 0
        finally:
            await trans.rollback()


async def test_0033_adds_a_nullable_address_to_results(owner_engine: AsyncEngine) -> None:
    """Migration 0033: columns only; the runtime role still may only select and insert."""
    async with owner_engine.connect() as conn:
        column = (
            await conn.execute(
                text(
                    "select data_type, is_nullable from information_schema.columns "
                    "where table_name = 'ai_eval_results' and column_name = 'base_url'"
                )
            )
        ).one()
    assert (column.data_type, column.is_nullable) == ("text", "YES")
