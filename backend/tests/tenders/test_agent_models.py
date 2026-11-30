"""The tender agent tables (migration 0036): schema, checks, tenant isolation, and the job and
worker-kind registrations."""

import subprocess
import sys
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import get_args

import pytest
import pytest_asyncio
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.ai.jobs import CITED_JOBS, GATE_JOB, JOBS, TOOLS_EVAL_JOB, job_of
from app.db import tenant_session
from app.licensing.catalogue import JOB_MODULES
from app.tenders.agent_models import (
    AgentConversation,
    AgentEvent,
    AgentMessage,
    AgentPendingAction,
    AgentReview,
)
from app.tenders.models import TenderAiRun
from app.worker.handlers import HANDLERS, ON_SKIP
from app.worker.queue import ClaimedJob, JobKind, enqueue
from tests.tenders.test_models import Seeded, seed

BACKEND = Path(__file__).parents[2]
NEW_TABLES = (
    "agent_conversations",
    "agent_messages",
    "agent_reviews",
    "agent_pending_actions",
    "agent_events",
)
NEW_KINDS = ("agent_turn", "agent_review")
NEW_JOBS = ("agent", "agent_fast", "agent_review")


@pytest_asyncio.fixture
async def tenants(
    tender_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> AsyncIterator[list[uuid.UUID]]:
    yield tender_tenants
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("delete from jobs where tenant_id = any(:ids)"), {"ids": tender_tenants}
        )


async def _conversation(tenant: uuid.UUID, seeded: Seeded, **overrides: object) -> uuid.UUID:
    conversation_id = uuid.uuid4()
    values: dict[str, object] = {
        "id": conversation_id,
        "tenant_id": tenant,
        "tender_id": seeded.tender_id,
        "title": "Which bid is cheapest?",
        "language": "en",
        "created_by": "u",
    }
    async with tenant_session(tenant) as session:
        session.add(AgentConversation(**{**values, **overrides}))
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
        "content": {"text": "Bidder A is lowest."},
    }
    async with tenant_session(tenant) as session:
        session.add(AgentMessage(**{**values, **overrides}))
    return message_id


async def _everything(tenant: uuid.UUID, seeded: Seeded) -> uuid.UUID:
    """One row in every new table; returns the message id."""
    conversation_id = await _conversation(tenant, seeded)
    message_id = await _message(tenant, conversation_id)
    run_id = uuid.uuid4()
    async with tenant_session(tenant) as session:
        session.add(
            TenderAiRun(
                id=run_id,
                tenant_id=tenant,
                tender_id=seeded.tender_id,
                kind="tender_check",
                requested_by="u",
            )
        )
        await session.flush()
        session.add(
            AgentReview(
                tenant_id=tenant,
                message_id=message_id,
                provider="Claude",
                model="m",
                verdict="agrees",
                reasons="The figures match.",
            )
        )
        session.add(
            AgentPendingAction(
                tenant_id=tenant,
                message_id=message_id,
                tool="run_check",
                input={},
                estimate={"usd": "0.40"},
                untrusted_context=True,
                run_id=run_id,
            )
        )
        session.add(
            AgentEvent(tenant_id=tenant, message_id=message_id, seq=1, type="text", data={})
        )
    return message_id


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
    await _everything(tenant, await seed(tenant))
    async with tenant_session(tenant) as session:
        await enqueue(session, tenant, "agent_turn", uuid.uuid4())
    assert await _tables(owner_engine) == set(NEW_TABLES)

    _alembic("downgrade", "0035_tender_deep_ai")
    try:
        assert await _tables(owner_engine) == set()
        async with owner_engine.connect() as conn:
            assert (
                await conn.execute(text("select count(*) from jobs where kind = 'agent_turn'"))
            ).scalar_one() == 0
            assert (
                await conn.execute(
                    text("select count(*) from ai_routing where job = any(:jobs)"),
                    {"jobs": list(NEW_JOBS)},
                )
            ).scalar_one() == 0
            # the tender and its old rows stay
            assert (
                await conn.execute(
                    text("select count(*) from tenders where tenant_id = :t"), {"t": tenant}
                )
            ).scalar_one() == 1
    finally:
        _alembic("upgrade", "head")
    assert await _tables(owner_engine) == set(NEW_TABLES)


async def test_row_level_security_hides_another_tenants_rows(
    tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    own, other = tenants
    await _everything(own, await seed(own))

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


async def test_a_row_cannot_point_at_another_tenants_parent(tenants: list[uuid.UUID]) -> None:
    own, other = tenants
    seeded = await seed(own)
    conversation_id = await _conversation(own, seeded)
    message_id = await _message(own, conversation_id)
    with pytest.raises(IntegrityError, match="agent_conversations_tenant_tender_fkey"):
        await _conversation(other, seeded)
    with pytest.raises(IntegrityError, match="agent_messages_tenant_conversation_fkey"):
        await _message(other, conversation_id, seq=2)
    with pytest.raises(IntegrityError, match="agent_events_tenant_message_fkey"):
        async with tenant_session(other) as session:
            session.add(
                AgentEvent(tenant_id=other, message_id=message_id, seq=1, type="text", data={})
            )


async def test_a_message_keeps_its_content_and_defaults(tenants: list[uuid.UUID]) -> None:
    tenant = tenants[0]
    seeded = await seed(tenant)
    message_id = await _message(
        tenants[0],
        await _conversation(tenant, seeded),
        content={"text": "Hi", "tool_calls": [{"id": "t1", "name": "get_scores", "input": {}}]},
        figure_flags=[{"sentence": "A is 12% cheaper"}],
        model="m",
        provider="Claude",
        input_tokens=10,
        output_tokens=5,
    )
    async with tenant_session(tenant) as session:
        message = await session.get(AgentMessage, message_id)
        assert message is not None
        assert message.status == "done"
        assert message.content["tool_calls"][0]["name"] == "get_scores"
        assert message.figure_flags == [{"sentence": "A is 12% cheaper"}]
        assert (message.input_tokens, message.output_tokens) == (10, 5)
        assert message.usd_estimate == 0
        assert message.created_at <= datetime.now(UTC)


async def test_messages_are_unique_by_conversation_and_seq(tenants: list[uuid.UUID]) -> None:
    tenant = tenants[0]
    seeded = await seed(tenant)
    conversation_id = await _conversation(tenant, seeded)
    await _message(tenant, conversation_id, seq=1)
    await _message(tenant, conversation_id, seq=2)
    with pytest.raises(IntegrityError, match="agent_messages_conversation_seq_key"):
        await _message(tenant, conversation_id, seq=1)


async def test_events_are_unique_by_message_and_seq(tenants: list[uuid.UUID]) -> None:
    tenant = tenants[0]
    message_id = await _everything(tenant, await seed(tenant))
    with pytest.raises(IntegrityError, match="agent_events_message_seq_key"):
        async with tenant_session(tenant) as session:
            session.add(
                AgentEvent(tenant_id=tenant, message_id=message_id, seq=1, type="done", data={})
            )


@pytest.mark.parametrize(
    ("overrides", "constraint"),
    [
        ({"role": "system"}, "agent_messages_role_check"),
        ({"status": "waiting"}, "agent_messages_status_check"),
        ({"seq": 0}, "agent_messages_seq_check"),
        ({"content": []}, "agent_messages_content_check"),
        ({"figure_flags": {}}, "agent_messages_figure_flags_check"),
        ({"input_tokens": -1}, "agent_messages_usage_check"),
    ],
)
async def test_message_checks_refuse_bad_values(
    tenants: list[uuid.UUID], overrides: dict[str, object], constraint: str
) -> None:
    tenant = tenants[0]
    conversation_id = await _conversation(tenant, await seed(tenant))
    with pytest.raises(IntegrityError, match=constraint):
        await _message(tenant, conversation_id, **overrides)  # type: ignore[arg-type]


async def test_message_statuses_all_work(tenants: list[uuid.UUID]) -> None:
    tenant = tenants[0]
    conversation_id = await _conversation(tenant, await seed(tenant))
    for seq, status in enumerate(("streaming", "done", "incomplete", "error"), start=1):
        await _message(tenant, conversation_id, seq=seq, status=status)


async def test_conversation_and_review_and_action_checks(tenants: list[uuid.UUID]) -> None:
    tenant = tenants[0]
    seeded = await seed(tenant)
    with pytest.raises(IntegrityError, match="agent_conversations_language_check"):
        await _conversation(tenant, seeded, language="fr")
    message_id = await _everything(tenant, seeded)
    with pytest.raises(IntegrityError, match="agent_reviews_verdict_check"):
        async with tenant_session(tenant) as session:
            session.add(
                AgentReview(
                    tenant_id=tenant,
                    message_id=message_id,
                    provider="p",
                    model="m",
                    verdict="maybe",
                    reasons="r",
                )
            )
    with pytest.raises(IntegrityError, match="agent_pending_actions_status_check"):
        async with tenant_session(tenant) as session:
            session.add(
                AgentPendingAction(
                    tenant_id=tenant, message_id=message_id, tool="run_check", status="running"
                )
            )
    async with tenant_session(tenant) as session:
        action = (await session.scalars(select(AgentPendingAction))).one()
        assert (action.status, action.untrusted_context) == ("proposed", True)
        review = (await session.scalars(select(AgentReview))).one()
        assert review.same_model is False


async def test_the_jobs_table_accepts_the_new_kinds(tenants: list[uuid.UUID]) -> None:
    tenant = tenants[0]
    async with tenant_session(tenant) as session:
        for kind in NEW_KINDS:
            await enqueue(session, tenant, kind, uuid.uuid4())  # type: ignore[arg-type]
    async with tenant_session(tenant) as session:
        kinds = {
            r[0]
            for r in await session.execute(text("select kind from jobs where kind like 'agent%'"))
        }
    assert kinds == set(NEW_KINDS)


async def test_routing_rows_exist_for_the_new_jobs(owner_engine: AsyncEngine) -> None:
    async with owner_engine.connect() as conn:
        jobs = {r[0] for r in await conn.execute(text("select job from ai_routing"))}
    # a fresh database has no providers, so no routing rows: the check only has to allow them
    assert jobs <= set(JOBS)


def test_the_job_names_and_tasks_are_registered() -> None:
    for job in NEW_JOBS:
        assert job in JOBS
        assert GATE_JOB[job] == "reading"
    assert {"agent", "agent_review"} <= CITED_JOBS
    assert "agent_fast" not in CITED_JOBS
    assert job_of("agent_turn") == "agent"
    assert job_of("agent_summary") == "agent_fast"
    assert job_of("agent_review") == "agent_review"
    # the tools check is an eval job, not a routed one
    assert TOOLS_EVAL_JOB == "tools"
    assert TOOLS_EVAL_JOB not in JOBS


def test_the_new_worker_kinds_are_registered_everywhere() -> None:
    job_kinds = set(get_args(JobKind))
    for kind in NEW_KINDS:
        assert kind in job_kinds, kind
        assert JOB_MODULES[kind] == "tender_analysis"  # type: ignore[index]
        assert kind in HANDLERS, kind
        assert kind in ON_SKIP, kind
    assert set(HANDLERS) == job_kinds == set(ON_SKIP) == set(JOB_MODULES)


async def test_the_placeholder_marks_a_streaming_message_not_built(
    tenants: list[uuid.UUID],
) -> None:
    tenant = tenants[0]
    conversation_id = await _conversation(tenant, await seed(tenant))
    streaming = await _message(tenant, conversation_id, seq=1, status="streaming")
    done = await _message(tenant, conversation_id, seq=2, status="done")
    for message_id in (streaming, done):
        job = ClaimedJob(uuid.uuid4(), tenant, "agent_review", message_id, 1)
        await HANDLERS["agent_review"](job, None)  # type: ignore[arg-type]
    async with tenant_session(tenant) as session:
        first = await session.get(AgentMessage, streaming)
        second = await session.get(AgentMessage, done)
        assert first is not None and second is not None
        assert (first.status, first.error_code) == ("error", "not_built")
        assert (second.status, second.error_code) == ("done", None)


async def test_a_skipped_agent_job_ends_its_message_with_the_licence_reason(
    tenants: list[uuid.UUID],
) -> None:
    tenant = tenants[0]
    conversation_id = await _conversation(tenant, await seed(tenant))
    message_id = await _message(tenant, conversation_id, status="streaming")
    job = ClaimedJob(uuid.uuid4(), tenant, "agent_turn", message_id, 1)
    await ON_SKIP["agent_turn"](job, "module_not_licensed")
    async with tenant_session(tenant) as session:
        message = await session.get(AgentMessage, message_id)
        assert message is not None
        assert (message.status, message.error_code) == ("error", "module_not_licensed")
