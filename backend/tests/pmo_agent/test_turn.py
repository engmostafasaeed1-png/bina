"""The PMO agent's turn (``app.pmo_agent.turn``, worker job ``pmo_agent_turn``): a scripted fake
backend drives the loop through the worker; the guardrails, routing, history and events. No model
is called."""

import uuid
from collections.abc import AsyncGenerator, AsyncIterator
from dataclasses import replace
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.ai.fake_backend import FakeBackend
from app.ai.types import ConverseError, ConverseEvent, TextDelta, ToolCall, ToolCallEvent, TurnEnd
from app.db import tenant_session
from app.documents.storage import ObjectStore
from app.pmo_agent.models import PmoAgentConversation, PmoAgentEvent, PmoAgentMessage
from app.pmo_agent.turn import (
    MAX_RUNNING,
    MAX_STEPS,
    QueuedTurn,
    TurnInProgress,
    conversation_running,
    mark_turn_failed,
    queue_turn,
)
from app.worker.handlers import HANDLERS, ON_SKIP
from app.worker.main import run_job
from app.worker.queue import ClaimedJob
from tests.documents.conftest import oidc_patched, store, tenants
from tests.overview.seeding import seed_project
from tests.overview.test_overview_api import client, own_tenants
from tests.overview.test_portfolio_table import table_tenants
from tests.tenders.test_ai_jobs import ctx as worker_ctx
from tests.tenders.test_ai_jobs import queued_job

__all__ = ["client", "oidc_patched", "own_tenants", "store", "table_tenants", "tenants"]

pytestmark = pytest.mark.usefixtures("app_engine_reset")

Script = list[list[ConverseEvent]]
ADMIN = ["admin"]


@pytest_asyncio.fixture
async def turn_tenants(
    table_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> AsyncIterator[list[uuid.UUID]]:
    """The seeded tenants; their jobs, usage and conversations go afterwards."""
    yield table_tenants
    async with owner_engine.begin() as conn:
        for table in ("jobs", "ai_usage", "pmo_agent_conversations"):
            await conn.execute(
                text(f"delete from {table} where tenant_id = any(:ids)"), {"ids": table_tenants}
            )


def tool(call_id: str, name: str, **args: Any) -> ToolCallEvent:
    return ToolCallEvent(ToolCall(call_id, name, args))


def end(
    stop: str = "end_turn", tin: int = 0, tout: int = 0, price_in: str | None = None
) -> TurnEnd:
    return TurnEnd(
        stop,  # type: ignore[arg-type]
        tin,
        tout,
        "fake",
        price_in_usd=None if price_in is None else Decimal(price_in),
        price_out_usd=None if price_in is None else Decimal(0),
    )


def calling(call_id: str, name: str = "get_schedule_updates", **args: Any) -> list[ConverseEvent]:
    return [tool(call_id, name, **args), end("tool_use")]


def answering(answer: str) -> list[ConverseEvent]:
    return [TextDelta(answer), end()]


async def project_of(owner_engine: AsyncEngine, tenant: uuid.UUID) -> uuid.UUID:
    return await seed_project(owner_engine, tenant, "Tower", date.today())


async def conversation(
    tenant: uuid.UUID, project: uuid.UUID | None, language: str = "en"
) -> uuid.UUID:
    cid = uuid.uuid4()
    async with tenant_session(tenant) as session:
        session.add(
            PmoAgentConversation(
                id=cid,
                tenant_id=tenant,
                project_id=project,
                title="Chat",
                language=language,
                created_by="user-1",
            )
        )
    return cid


async def ask(
    tenant: uuid.UUID,
    cid: uuid.UUID,
    question: str = "What is the status?",
    roles: list[str] | None = None,
) -> QueuedTurn:
    async with tenant_session(tenant) as session:
        return await queue_turn(session, cid, text=question, user_id="user-1", roles=roles or ADMIN)


async def run(
    owner_engine: AsyncEngine, store: ObjectStore, queued: QueuedTurn, script: Script
) -> FakeBackend:
    backend = FakeBackend(converse_script=script)
    await run_job(
        await queued_job(owner_engine, str(queued.message_id)), worker_ctx(store, backend)
    )
    return backend


async def turn(
    owner_engine: AsyncEngine,
    store: ObjectStore,
    tenant: uuid.UUID,
    script: Script,
    *,
    question: str = "What is the status?",
    roles: list[str] | None = None,
) -> tuple[QueuedTurn, FakeBackend]:
    project = await project_of(owner_engine, tenant)
    cid = await conversation(tenant, project)
    queued = await ask(tenant, cid, question, roles)
    return queued, await run(owner_engine, store, queued, script)


async def message(tenant: uuid.UUID, message_id: uuid.UUID) -> PmoAgentMessage:
    async with tenant_session(tenant) as session:
        row = await session.get(PmoAgentMessage, message_id)
        assert row is not None
        return row


async def events(tenant: uuid.UUID, message_id: uuid.UUID) -> list[PmoAgentEvent]:
    async with tenant_session(tenant) as session:
        return list(
            (
                await session.execute(
                    select(PmoAgentEvent)
                    .where(PmoAgentEvent.message_id == message_id)
                    .order_by(PmoAgentEvent.seq)
                )
            ).scalars()
        )


def results_of(row: PmoAgentMessage) -> list[dict[str, Any]]:
    return [r for s in row.content["steps"] for r in s.get("tool_results") or []]


async def test_answer_with_tool_and_refs(
    turn_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = turn_tenants[0]
    queued, backend = await turn(
        owner_engine,
        store,
        tenant,
        [calling("c1"), answering("Finish moved 15 days [U2]. See [U9] and [U2].")],
    )
    row = await message(tenant, queued.message_id)
    assert row.status == "done" and row.error_code is None
    assert row.content["stop"] == "end_turn"
    assert row.content["prompt_version"] == "pmo-agent-1"
    assert row.content["language"] == "en"
    assert row.content["text"] == "Finish moved 15 days [U2]. See [U9] and [U2]."
    assert list(row.refs) == ["U2"]  # U9 was never handed out by a tool
    assert row.refs["U2"]["type"] == "update"
    assert row.figure_flags == []
    assert row.tier == "quick"
    assert len(results_of(row)) == 1 and not results_of(row)[0]["is_error"]
    rows = await events(tenant, queued.message_id)
    kinds = [e.type for e in rows]
    assert kinds[0] == "step" and kinds[-4:] == ["refs", "visuals", "figures_checked", "done"]
    assert rows[0].data["label"] == {"tool": "get_schedule_updates"}
    assert "text" in kinds
    assert [e.seq for e in rows] == list(range(1, len(rows) + 1))
    assert backend.converse_requests[0].task == "pmo_agent_quick"
    assert backend.converse_requests[0].max_tokens == 2000
    assert backend.converse_requests[0].messages[-1].text == "What is the status?"


async def test_unbacked_figure_flagged(
    turn_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = turn_tenants[0]
    queued, _ = await turn(owner_engine, store, tenant, [answering("CPI is 0.7.")])
    row = await message(tenant, queued.message_id)
    assert row.status == "done"
    assert len(row.figure_flags) == 1 and row.figure_flags[0]["figures"] == ["0.7"]
    figures = [e for e in await events(tenant, queued.message_id) if e.type == "figures_checked"]
    assert len(figures[0].data["flags"]) == 1


async def test_step_limit(
    turn_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = turn_tenants[0]
    script = [calling(f"c{n}") for n in range(MAX_STEPS + 1)]
    queued, backend = await turn(owner_engine, store, tenant, script)
    row = await message(tenant, queued.message_id)
    # the script's last call answers with no text: nothing was said, so the turn is incomplete
    assert row.content["stop"] == "step_limit" and row.status == "incomplete"
    assert row.error_code == "no_answer"
    assert len(results_of(row)) == MAX_STEPS == 8
    final = backend.converse_requests[MAX_STEPS]
    assert final.tools == [] and len(backend.converse_requests) == MAX_STEPS + 1
    last = (await events(tenant, queued.message_id))[-1]
    assert last.type == "error" and last.data == {"code": "no_answer", "incomplete": True}


async def test_step_limit_with_an_answer_is_done(
    turn_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = turn_tenants[0]
    script = [calling(f"c{n}") for n in range(MAX_STEPS)] + [answering("What I have.")]
    queued, _ = await turn(owner_engine, store, tenant, script)
    row = await message(tenant, queued.message_id)
    assert row.status == "done" and row.content["stop"] == "step_limit"
    assert row.content["text"] == "What I have."


async def test_max_tokens_without_text_is_an_error(
    turn_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = turn_tenants[0]
    queued, _ = await turn(owner_engine, store, tenant, [[end("max_tokens")]])
    row = await message(tenant, queued.message_id)
    assert row.status == "error" and row.error_code == "max_tokens"
    other, _ = await turn(owner_engine, store, tenant, [[TextDelta("Cut o"), end("max_tokens")]])
    assert (await message(tenant, other.message_id)).status == "incomplete"


async def test_budget_cap(
    turn_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = turn_tenants[0]
    script: Script = [
        [tool("c1", "get_schedule_updates"), end("tool_use", tin=1_000_000, price_in="0.41")],
        answering("never asked"),
    ]
    queued, backend = await turn(owner_engine, store, tenant, script)
    row = await message(tenant, queued.message_id)
    assert row.content["stop"] == "budget_reached" and row.status == "incomplete"
    assert row.usd_estimate == Decimal("0.41")
    assert len(backend.converse_requests) == 1
    assert (await events(tenant, queued.message_id))[-1].type == "done"


async def test_quick_escalates_after_five_calls(
    turn_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = turn_tenants[0]
    script = [calling(f"c{n}") for n in range(5)] + [answering("Done.")]
    queued, backend = await turn(owner_engine, store, tenant, script)
    tasks = [r.task for r in backend.converse_requests]
    assert tasks == ["pmo_agent_quick"] * 5 + ["pmo_agent_deep"]
    assert (await message(tenant, queued.message_id)).tier == "deep"


async def test_tier_from_question(
    turn_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = turn_tenants[0]
    queued, backend = await turn(
        owner_engine, store, tenant, [answering("Because.")], question="Why late?"
    )
    assert backend.converse_requests[0].task == "pmo_agent_deep"
    assert (await message(tenant, queued.message_id)).tier == "deep"


async def test_history_limited_to_six_turns(
    turn_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = turn_tenants[0]
    project = await project_of(owner_engine, tenant)
    cid = await conversation(tenant, project)
    for n in range(8):
        queued = await ask(tenant, cid, f"question {n}")
        script = [calling(f"c{n}"), answering(f"answer {n}")]
        await run(owner_engine, store, queued, script)
    queued = await ask(tenant, cid, "question 8")
    backend = await run(owner_engine, store, queued, [answering("answer 8")])
    sent = backend.converse_requests[0].messages
    users = [m.text for m in sent if m.role == "user"]
    assert users == [f"question {n}" for n in range(3, 9)]
    assert [m.text for m in sent if m.role == "assistant"] == [f"answer {n}" for n in range(3, 8)]
    assert not any(m.tool_calls or m.tool_results for m in sent)


async def test_running_limit(
    turn_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = turn_tenants[0]
    project = await project_of(owner_engine, tenant)
    other = await project_of(owner_engine, tenant)
    for _ in range(MAX_RUNNING):
        await ask(tenant, await conversation(tenant, project))
    mine = await conversation(tenant, project)
    with pytest.raises(TurnInProgress):
        await ask(tenant, mine)
    await ask(tenant, await conversation(tenant, other))  # another project is free
    await ask(tenant, await conversation(tenant, None))  # so is the portfolio
    busy = await conversation(tenant, None)
    await ask(tenant, busy)
    with pytest.raises(TurnInProgress):  # the conversation's own turn is running
        await ask(tenant, busy)
    async with tenant_session(tenant) as session:
        assert await conversation_running(session, busy)


async def test_viewer_turn_has_no_cost(
    turn_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = turn_tenants[0]
    queued, _ = await turn(
        owner_engine,
        store,
        tenant,
        [calling("c1", "get_cost_elements"), answering("No cost data.")],
        roles=["viewer"],
    )
    result = results_of(await message(tenant, queued.message_id))[0]
    assert result["is_error"] and "not_permitted" in result["content"]


async def test_language_follows_the_question(
    turn_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = turn_tenants[0]
    project = await project_of(owner_engine, tenant)
    cid = await conversation(tenant, project)
    first = await ask(tenant, cid, "ما هي حالة المشروع؟")
    backend = await run(owner_engine, store, first, [answering("تقدير: جيد")])
    assert "Arabic" in backend.converse_requests[0].system
    assert (await message(tenant, first.message_id)).content["language"] == "ar"
    second = await ask(tenant, cid, "12345")  # no letters: keeps the previous language
    backend = await run(owner_engine, store, second, [answering("ok")])
    assert "Arabic" in backend.converse_requests[0].system


async def test_model_error_after_text_is_incomplete(
    turn_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = turn_tenants[0]
    queued, _ = await turn(
        owner_engine, store, tenant, [[TextDelta("Half an ans"), ConverseError("ai_unavailable")]]
    )
    row = await message(tenant, queued.message_id)
    assert row.status == "incomplete" and row.error_code == "ai_unavailable"
    last = (await events(tenant, queued.message_id))[-1]
    assert last.type == "error" and last.data == {"code": "ai_unavailable", "incomplete": True}


async def test_the_handler_is_registered() -> None:
    assert "pmo_agent_turn" in HANDLERS and "pmo_agent_turn" in ON_SKIP


async def test_a_message_with_events_is_interrupted_not_run_again(
    turn_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = turn_tenants[0]
    project = await project_of(owner_engine, tenant)
    queued = await ask(tenant, await conversation(tenant, project))
    async with tenant_session(tenant) as session:  # a dead attempt got as far as an event
        session.add(
            PmoAgentEvent(
                id=uuid.uuid4(),
                tenant_id=tenant,
                message_id=queued.message_id,
                seq=1,
                type="step",
                data={},
            )
        )
    backend = await run(owner_engine, store, queued, [answering("never asked")])
    assert backend.converse_requests == []
    row = await message(tenant, queued.message_id)
    assert row.status == "error" and row.error_code == "interrupted"
    rows = await events(tenant, queued.message_id)
    assert [e.type for e in rows] == ["step", "error"]
    assert rows[1].data == {"code": "interrupted", "incomplete": False}


async def test_mark_turn_failed_ends_a_streaming_turn_only(
    turn_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = turn_tenants[0]
    assert ON_SKIP["pmo_agent_turn"] is mark_turn_failed
    project = await project_of(owner_engine, tenant)
    cid = await conversation(tenant, project)
    streaming = await ask(tenant, cid)
    await mark_turn_failed(
        ClaimedJob(uuid.uuid4(), tenant, "pmo_agent_turn", streaming.message_id, 1), "not_licensed"
    )
    row = await message(tenant, streaming.message_id)
    assert row.status == "error" and row.error_code == "not_licensed"
    rows = await events(tenant, streaming.message_id)
    assert [(e.type, e.data) for e in rows] == [
        ("error", {"code": "not_licensed", "incomplete": False})
    ]
    finished = await ask(tenant, cid)
    await run(owner_engine, store, finished, [answering("All good.")])
    await ON_SKIP["pmo_agent_turn"](
        ClaimedJob(uuid.uuid4(), tenant, "pmo_agent_turn", finished.message_id, 1), "late"
    )
    row = await message(tenant, finished.message_id)
    assert row.status == "done" and row.error_code is None
    assert (await events(tenant, finished.message_id))[-1].type == "done"


async def test_a_dead_job_does_not_count_as_running(
    turn_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = turn_tenants[0]
    project = await project_of(owner_engine, tenant)
    dead = [await ask(tenant, await conversation(tenant, project)) for _ in range(MAX_RUNNING)]
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update jobs set status = 'failed' where ref_id = any(:ids)"),
            {"ids": [d.message_id for d in dead]},
        )
    async with tenant_session(tenant) as session:
        mine = await session.get(PmoAgentMessage, dead[0].message_id)
        assert mine is not None and mine.status == "streaming"
        assert not await conversation_running(session, mine.conversation_id)
    await ask(tenant, await conversation(tenant, project))  # not blocked by the dead turns
    await ask(tenant, mine.conversation_id)  # nor is a new question in a dead turn's chat


async def test_history_never_has_two_user_messages_in_a_row(
    turn_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = turn_tenants[0]
    project = await project_of(owner_engine, tenant)
    cid = await conversation(tenant, project)
    first = await ask(tenant, cid, "question one")
    await run(owner_engine, store, first, [[ConverseError("ai_unavailable")]])
    assert (await message(tenant, first.message_id)).status == "error"
    second = await ask(tenant, cid, "question two")
    backend = await run(owner_engine, store, second, [answering("Two.")])
    sent = backend.converse_requests[0].messages
    assert [(m.role, m.text) for m in sent] == [("user", "question two")]


class _DeepIsAnotherProvider(FakeBackend):
    """The deep route is another provider than the quick one the turn pinned: the router refuses
    a deep step that carries the pin, as it does when the pinned provider is not on the route."""

    refused: list[str] = []

    async def converse(self, req: Any) -> AsyncGenerator[ConverseEvent, None]:
        if req.task == "pmo_agent_deep" and req.pin_provider is not None:
            self.refused.append(req.task)  # not a scripted call
            yield ConverseError("provider_changed", provider=req.pin_provider)
            return
        async for event in super().converse(req):  # the router stamps the provider's name
            yield replace(event, provider="quickco") if isinstance(event, TurnEnd) else event


async def test_no_escalation_when_the_deep_route_is_another_provider(
    turn_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = turn_tenants[0]
    project = await project_of(owner_engine, tenant)
    queued = await ask(tenant, await conversation(tenant, project))
    backend = _DeepIsAnotherProvider(
        converse_script=[calling(f"c{n}") for n in range(5)] + [answering("Done.")]
    )
    backend.refused = []
    await run_job(
        await queued_job(owner_engine, str(queued.message_id)), worker_ctx(store, backend)
    )

    row = await message(tenant, queued.message_id)
    assert row.status == "done" and row.error_code is None
    assert row.tier == "quick" and row.content["text"] == "Done."
    assert backend.refused == ["pmo_agent_deep"]  # tried once, never again
    assert [r.task for r in backend.converse_requests] == ["pmo_agent_quick"] * 6
    assert row.usd_estimate == Decimal(0)


async def test_final_answer_call_does_not_die_on_a_split_route(
    turn_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = turn_tenants[0]
    project = await project_of(owner_engine, tenant)
    queued = await ask(tenant, await conversation(tenant, project))
    # one step makes all MAX_STEPS calls, so the first escalation is the final no-tools call
    first: list[ConverseEvent] = [
        *(tool(f"c{n}", "get_schedule_updates") for n in range(MAX_STEPS)),
        end("tool_use"),
    ]
    backend = _DeepIsAnotherProvider(converse_script=[first, answering("Final.")])
    backend.refused = []
    await run_job(
        await queued_job(owner_engine, str(queued.message_id)), worker_ctx(store, backend)
    )

    row = await message(tenant, queued.message_id)
    assert row.status == "done" and row.error_code is None
    assert row.tier == "quick" and row.content["text"] == "Final."
    assert backend.refused == ["pmo_agent_deep"]
    assert [r.task for r in backend.converse_requests] == ["pmo_agent_quick"] * 2
