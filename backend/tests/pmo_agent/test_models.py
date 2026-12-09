"""The PMO agent tables (migration 0043): tenant isolation, the job kind, and the agent_quick
routing."""

import subprocess
import sys
import uuid
from collections.abc import AsyncIterator
from decimal import Decimal
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.ai.jobs import GATE_JOB, JOBS, TOOL_JOBS, job_of
from app.db import tenant_session
from app.licensing.catalogue import JOB_MODULES
from app.pmo_agent.models import PmoAgentConversation, PmoAgentEvent, PmoAgentMessage
from app.projects.models import Project
from app.worker.queue import enqueue

BACKEND = Path(__file__).parents[2]
NEW_TABLES = ("pmo_agent_conversations", "pmo_agent_messages", "pmo_agent_events")


@pytest_asyncio.fixture
async def tenants(
    owner_engine: AsyncEngine, app_engine_reset: None
) -> AsyncIterator[list[uuid.UUID]]:
    """Two fresh tenant ids; their projects (and so their conversations) and jobs go afterwards."""
    ids = [uuid.uuid4(), uuid.uuid4()]
    yield ids
    async with owner_engine.begin() as conn:
        await conn.execute(text("delete from jobs where tenant_id = any(:ids)"), {"ids": ids})
        await conn.execute(text("delete from projects where tenant_id = any(:ids)"), {"ids": ids})
        await conn.execute(
            text("delete from pmo_agent_conversations where tenant_id = any(:ids)"), {"ids": ids}
        )


async def _project(tenant: uuid.UUID) -> uuid.UUID:
    project_id = uuid.uuid4()
    async with tenant_session(tenant) as session:
        session.add(
            Project(id=project_id, tenant_id=tenant, name="Tower", code="TWR", created_by="u")
        )
    return project_id


async def _conversation(
    tenant: uuid.UUID, project_id: uuid.UUID | None, **overrides: object
) -> uuid.UUID:
    conversation_id = uuid.uuid4()
    values: dict[str, object] = {
        "id": conversation_id,
        "tenant_id": tenant,
        "project_id": project_id,
        "title": "Why is CPI low?",
        "language": "en",
        "created_by": "u",
    }
    async with tenant_session(tenant) as session:
        session.add(PmoAgentConversation(**{**values, **overrides}))
    return conversation_id


async def _message(
    tenant: uuid.UUID, conversation_id: uuid.UUID, seq: int = 1, **overrides: object
) -> uuid.UUID:
    message_id = uuid.uuid4()
    values: dict[str, object] = {
        "id": message_id,
        "tenant_id": tenant,
        "conversation_id": conversation_id,
        "seq": seq,
        "role": "assistant",
    }
    async with tenant_session(tenant) as session:
        session.add(PmoAgentMessage(**{**values, **overrides}))
    return message_id


async def test_tables_have_rls(tenants: list[uuid.UUID], owner_engine: AsyncEngine) -> None:
    own, other = tenants
    conversation_id = await _conversation(own, await _project(own))
    message_id = await _message(own, conversation_id)
    async with tenant_session(own) as session:
        session.add(
            PmoAgentEvent(tenant_id=own, message_id=message_id, seq=1, type="text", data={})
        )

    async with owner_engine.connect() as conn:
        flags = (
            await conn.execute(
                text(
                    "select relname, relrowsecurity, relforcerowsecurity from pg_class "
                    "where relname = any(:names) and relkind = 'r'"
                ),
                {"names": list(NEW_TABLES)},
            )
        ).all()
    assert sorted(flags) == sorted((name, True, True) for name in NEW_TABLES)

    for tenant, expected_nonzero in ((own, True), (other, False)):
        async with tenant_session(tenant) as session:
            for table in NEW_TABLES:
                count = (await session.execute(text(f"select count(*) from {table}"))).scalar_one()
                assert (count > 0) is expected_nonzero, (table, tenant == own)
            visible = (
                await session.execute(
                    select(PmoAgentConversation.id).where(
                        PmoAgentConversation.id == conversation_id
                    )
                )
            ).all()
            assert bool(visible) is expected_nonzero


async def test_a_row_cannot_point_at_another_tenants_parent(tenants: list[uuid.UUID]) -> None:
    own, other = tenants
    project_id = await _project(own)
    conversation_id = await _conversation(own, project_id)
    message_id = await _message(own, conversation_id)
    with pytest.raises(IntegrityError, match="pmo_agent_conversations_tenant_project_fkey"):
        await _conversation(other, project_id)
    with pytest.raises(IntegrityError, match="pmo_agent_messages_tenant_conversation_fkey"):
        await _message(other, conversation_id, seq=2)
    with pytest.raises(IntegrityError, match="pmo_agent_events_tenant_message_fkey"):
        async with tenant_session(other) as session:
            session.add(
                PmoAgentEvent(tenant_id=other, message_id=message_id, seq=1, type="text", data={})
            )


async def test_a_portfolio_conversation_has_no_project(tenants: list[uuid.UUID]) -> None:
    tenant = tenants[0]
    conversation_id = await _conversation(tenant, None)
    async with tenant_session(tenant) as session:
        row = await session.get(PmoAgentConversation, conversation_id)
        assert row is not None
        assert row.project_id is None


async def test_a_message_has_defaults_and_unique_seq(tenants: list[uuid.UUID]) -> None:
    tenant = tenants[0]
    conversation_id = await _conversation(tenant, await _project(tenant))
    message_id = await _message(tenant, conversation_id)
    async with tenant_session(tenant) as session:
        row = await session.get(PmoAgentMessage, message_id)
        assert row is not None
        assert row.status == "done"
        assert row.content == {}
        assert row.refs == {}
        assert row.visuals == []
        assert row.figure_flags == []
        assert row.tier is None
        assert (row.input_tokens, row.output_tokens, row.usd_estimate) == (0, 0, Decimal(0))
    with pytest.raises(IntegrityError, match="pmo_agent_messages_conversation_seq_key"):
        await _message(tenant, conversation_id, seq=1)
    with pytest.raises(IntegrityError, match="pmo_agent_messages_tier_check"):
        await _message(tenant, conversation_id, seq=2, tier="slow")
    with pytest.raises(IntegrityError, match="pmo_agent_messages_role_check"):
        await _message(tenant, conversation_id, seq=3, role="tool")


async def test_job_kind_accepted(tenants: list[uuid.UUID]) -> None:
    tenant = tenants[0]
    async with tenant_session(tenant) as session:
        job_id = await enqueue(session, tenant, "pmo_agent_turn", uuid.uuid4())
    assert job_id
    assert JOB_MODULES["pmo_agent_turn"] == "pmo"


async def test_agent_quick_routed_like_agent_fast(owner_engine: AsyncEngine) -> None:
    async with owner_engine.connect() as conn:
        rows = {
            r.job: (r.primary_id, r.fallback_id)
            for r in await conn.execute(
                text(
                    "select job, primary_id, fallback_id from ai_routing "
                    "where job in ('agent_fast', 'agent_quick')"
                )
            )
        }
    assert set(rows) == {"agent_fast", "agent_quick"}
    assert rows["agent_quick"] == rows["agent_fast"]


def test_task_jobs() -> None:
    assert job_of("pmo_agent_quick") == "agent_quick"
    assert job_of("pmo_agent_deep") == "agent"
    assert "agent_quick" in TOOL_JOBS
    assert "agent_quick" in JOBS
    assert GATE_JOB["agent_quick"] == "reading"


def _alembic(*args: str) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


async def _tables(owner_engine: AsyncEngine) -> set[str]:
    async with owner_engine.connect() as conn:
        return {
            r[0]
            for r in await conn.execute(
                text("select tablename from pg_tables where tablename = any(:t)"),
                {"t": list(NEW_TABLES)},
            )
        }


async def test_the_migration_downgrades_and_upgrades_cleanly(
    tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = tenants[0]
    await _conversation(tenant, await _project(tenant))
    async with tenant_session(tenant) as session:
        await enqueue(session, tenant, "pmo_agent_turn", uuid.uuid4())
    assert await _tables(owner_engine) == set(NEW_TABLES)

    _alembic("downgrade", "0042_escrow_line_draw_unique")
    try:
        assert await _tables(owner_engine) == set()
        async with owner_engine.connect() as conn:
            assert (
                await conn.execute(text("select count(*) from jobs where kind = 'pmo_agent_turn'"))
            ).scalar_one() == 0
            assert (
                await conn.execute(
                    text("select count(*) from ai_routing where job = 'agent_quick'")
                )
            ).scalar_one() == 0
            # the project and the other routing rows stay
            assert (
                await conn.execute(
                    text("select count(*) from projects where tenant_id = :t"), {"t": tenant}
                )
            ).scalar_one() == 1
            assert (
                await conn.execute(text("select count(*) from ai_routing where job = 'agent_fast'"))
            ).scalar_one() == 1
    finally:
        _alembic("upgrade", "head")
    assert await _tables(owner_engine) == set(NEW_TABLES)
    async with owner_engine.connect() as conn:
        assert (
            await conn.execute(text("select count(*) from ai_routing where job = 'agent_quick'"))
        ).scalar_one() == 1
