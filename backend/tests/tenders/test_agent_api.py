"""The tender agent's API (``app.tenders.agent_api``): conversations, messages, the event
stream, and confirming or cancelling a proposed action. Turns run on the scripted fake backend;
stream events are seeded directly. No model is called."""

import json
import uuid
from typing import Any

import httpx
import pytest
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncEngine

from app.ai.fake_backend import FakeBackend
from app.ai.types import TextDelta
from app.db import tenant_session
from app.documents.storage import ObjectStore
from app.tenders import agent, agent_api
from app.tenders.agent_models import AgentEvent, AgentMessage, AgentPendingAction
from app.tenders.agent_tools import ACTIONS
from app.tenders.models import Tender, TenderAiRun
from app.worker.handlers import HANDLERS
from app.worker.main import run_job
from app.worker.queue import ClaimedJob
from tests.documents.conftest import oidc_patched, store, tenants
from tests.tenders.test_agent_loop import Script, end, run_turn, tool
from tests.tenders.test_ai_jobs import ai_tenants
from tests.tenders.test_ai_jobs import ctx as worker_ctx
from tests.tenders.test_api import CM, bearer, client
from tests.tenders.test_models import Seeded, seed

__all__ = ["ai_tenants", "client", "oidc_patched", "store", "tenants"]

pytestmark = pytest.mark.usefixtures("oidc_patched")


# --- helpers --------------------------------------------------------------------------------


@pytest.fixture
def fast_stream(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(agent_api, "poll_seconds", 0.01)


async def new_conversation(
    client: httpx.AsyncClient, tenant: uuid.UUID, tender_id: uuid.UUID, **body: Any
) -> dict[str, Any]:
    created = await client.post(
        f"/tenders/{tender_id}/agent/conversations", json=body, headers=bearer(tenant, CM)
    )
    assert created.status_code == 201, created.text
    result: dict[str, Any] = created.json()
    return result


async def send(
    client: httpx.AsyncClient, cid: str, headers: dict[str, str], words: str = "Lowest bid?"
) -> httpx.Response:
    return await client.post(
        f"/agent/conversations/{cid}/messages", json={"text": words}, headers=headers
    )


async def add_events(
    tenant: uuid.UUID, message_id: uuid.UUID, *events: tuple[str, dict[str, Any]]
) -> None:
    async with tenant_session(tenant) as session:
        start = (
            await session.execute(
                select(AgentEvent.seq)
                .where(AgentEvent.message_id == message_id)
                .order_by(AgentEvent.seq.desc())
                .limit(1)
            )
        ).scalar_one_or_none() or 0
        for i, (kind, data) in enumerate(events, start=start + 1):
            session.add(
                AgentEvent(tenant_id=tenant, message_id=message_id, seq=i, type=kind, data=data)
            )


def frames(body: str) -> list[dict[str, Any]]:
    """The stream's frames: ``{"id", "event", "data"}``; a comment is ``{"comment"}``."""
    out: list[dict[str, Any]] = []
    for block in body.split("\n\n"):
        if not block.strip():
            continue
        frame: dict[str, Any] = {}
        for line in block.split("\n"):
            key, _, value = line.partition(": ")
            if key == "":
                frame["comment"] = value
            elif key == "data":
                frame["data"] = json.loads(value)
            else:
                frame[key] = value
        out.append(frame)
    return out


async def stream(
    client: httpx.AsyncClient, mid: str, headers: dict[str, str], **params: Any
) -> httpx.Response:
    return await client.get(f"/agent/messages/{mid}/events", params=params, headers=headers)


async def proposed(
    client: httpx.AsyncClient,
    owner_engine: AsyncEngine,
    store: ObjectStore,
    tenant: uuid.UUID,
    seeded: Seeded,
    action: str,
    **args: Any,
) -> tuple[str, uuid.UUID]:
    """A conversation whose first turn (run on the scripted backend) proposed ``action``:
    the conversation id and the action id."""
    cid = (await new_conversation(client, tenant, seeded.tender_id))["id"]
    queued = await send(client, cid, bearer(tenant, CM), "Run it?")
    assert queued.status_code == 202, queued.text
    script: Script = [[TextDelta("Shall I?"), tool("c1", action, **args), end("tool_use")]]
    message_id = uuid.UUID(queued.json()["message_id"])
    await run_turn(owner_engine, store, message_id, FakeBackend(converse_script=script))
    async with tenant_session(tenant) as session:
        action_id = (
            await session.execute(
                select(AgentPendingAction.id).where(AgentPendingAction.message_id == message_id)
            )
        ).scalar_one()
    return cid, action_id


async def later_messages(tenant: uuid.UUID, cid: str, after_seq: int) -> list[AgentMessage]:
    async with tenant_session(tenant) as session:
        return list(
            (
                await session.execute(
                    select(AgentMessage)
                    .where(
                        AgentMessage.conversation_id == uuid.UUID(cid),
                        AgentMessage.seq > after_seq,
                    )
                    .order_by(AgentMessage.seq)
                )
            ).scalars()
        )


# --- conversations and messages -------------------------------------------------------------


async def test_conversations_are_created_and_listed(
    client: httpx.AsyncClient, ai_tenants: list[uuid.UUID]
) -> None:
    tenant = ai_tenants[0]
    seeded = await seed(tenant)
    viewer = bearer(tenant, "viewer", sub="v1")
    first = await client.post(
        f"/tenders/{seeded.tender_id}/agent/conversations",
        json={"title": "  Bids  ", "language": "ar"},
        headers=viewer,  # a reader may chat
    )
    assert first.status_code == 201, first.text
    view = first.json()
    assert (view["title"], view["language"], view["created_by"], view["running"]) == (
        "Bids",
        "ar",
        "v1",
        False,
    )
    second = await new_conversation(client, tenant, seeded.tender_id)
    assert (second["title"], second["language"]) == ("", "en")
    bad = await client.post(
        f"/tenders/{seeded.tender_id}/agent/conversations",
        json={"language": "fr"},
        headers=viewer,
    )
    assert bad.status_code == 422

    # an untitled conversation takes its first message's words
    assert (await send(client, second["id"], viewer, "  Which bid is lowest?  ")).status_code == 202
    listed = (
        await client.get(f"/tenders/{seeded.tender_id}/agent/conversations", headers=viewer)
    ).json()
    assert [(c["id"], c["title"], c["running"]) for c in listed] == [
        (second["id"], "Which bid is lowest?", True),
        (view["id"], "Bids", False),
    ]


async def test_a_message_queues_a_turn_and_a_second_waits(
    client: httpx.AsyncClient, ai_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = ai_tenants[0]
    seeded = await seed(tenant)
    cid = (await new_conversation(client, tenant, seeded.tender_id))["id"]
    viewer = bearer(tenant, "viewer", sub="v1")

    queued = await send(client, cid, viewer, "Which bid is lowest?")
    assert queued.status_code == 202, queued.text
    body = queued.json()
    async with owner_engine.connect() as conn:
        (job,) = (
            await conn.execute(
                text("select kind, status from jobs where ref_id = :r"),
                {"r": body["message_id"]},
            )
        ).all()
    assert (job.kind, job.status) == ("agent_turn", "queued")

    busy = await send(client, cid, bearer(tenant, CM))
    assert (busy.status_code, busy.json()["code"]) == (409, "run_in_progress")
    blank = await send(client, cid, viewer, "   ")
    assert (blank.status_code, blank.json()["code"]) == (422, "message_empty")

    detail = (await client.get(f"/agent/conversations/{cid}", headers=viewer)).json()
    messages = detail["messages"]
    assert [(m["role"], m["status"]) for m in messages] == [
        ("user", "done"),
        ("assistant", "streaming"),
    ]
    assert messages[0]["id"] == body["user_message_id"]
    assert messages[1]["id"] == body["message_id"]
    # a reader's turn gets the read tools only
    assert messages[0]["content"] == {
        "text": "Which bid is lowest?",
        "user": "v1",
        "can_act": False,
    }
    assert detail["conversation"]["running"] is True and detail["actions"] == []

    # the turn's job died: the turn shows interrupted and the conversation takes a new message
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update jobs set status = 'failed' where ref_id = :r"), {"r": body["message_id"]}
        )
    detail = (await client.get(f"/agent/conversations/{cid}", headers=viewer)).json()
    assert (detail["messages"][1]["status"], detail["messages"][1]["error_code"]) == (
        "error",
        "interrupted",
    )
    again = await send(client, cid, bearer(tenant, CM))
    assert again.status_code == 202, again.text
    detail = (await client.get(f"/agent/conversations/{cid}", headers=viewer)).json()
    assert detail["messages"][2]["content"]["can_act"] is True


# --- the stream -----------------------------------------------------------------------------


@pytest.mark.usefixtures("fast_stream")
async def test_the_stream_gives_the_stored_events_in_order_and_closes(
    client: httpx.AsyncClient, ai_tenants: list[uuid.UUID]
) -> None:
    tenant = ai_tenants[0]
    seeded = await seed(tenant)
    cid = (await new_conversation(client, tenant, seeded.tender_id))["id"]
    viewer = bearer(tenant, "viewer", sub="v1")
    mid = (await send(client, cid, viewer)).json()["message_id"]
    await add_events(
        tenant,
        uuid.UUID(mid),
        ("text", {"text": "B1 is "}),
        ("step", {"call_id": "c1", "tool": "get_scores", "kind": "read", "label": "get_scores"}),
        ("text", {"text": "the lowest — أقل عطاء."}),
        ("figures_checked", {"flags": []}),
        ("done", {"stop": "end_turn"}),
        ("text", {"text": "never sent: after done"}),
    )

    response = await stream(client, mid, viewer)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-cache"
    assert response.headers["x-accel-buffering"] == "no"
    got = frames(response.text)
    assert [(f["id"], f["event"]) for f in got] == [
        ("1", "text"),
        ("2", "step"),
        ("3", "text"),
        ("4", "figures_checked"),
        ("5", "done"),
    ]
    assert got[2]["data"] == {"text": "the lowest — أقل عطاء."}

    # resuming: after=, or the browser's Last-Event-ID (which wins)
    resumed = frames((await stream(client, mid, viewer, after=3)).text)
    assert [f["id"] for f in resumed] == ["4", "5"]
    header = {**viewer, "Last-Event-ID": "4"}
    assert [f["id"] for f in frames((await stream(client, mid, header, after=1)).text)] == ["5"]


@pytest.mark.usefixtures("fast_stream")
async def test_the_stream_closes_on_a_dead_turn_and_after_its_cap(
    client: httpx.AsyncClient,
    ai_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant = ai_tenants[0]
    seeded = await seed(tenant)
    cid = (await new_conversation(client, tenant, seeded.tender_id))["id"]
    viewer = bearer(tenant, "viewer", sub="v1")
    mid = (await send(client, cid, viewer)).json()["message_id"]
    await add_events(tenant, uuid.UUID(mid), ("text", {"text": "Half"}))

    # still running and nothing new: heartbeats, then the six-minute cap (shortened) closes it
    monkeypatch.setattr(agent_api, "stream_seconds", 0.3)
    monkeypatch.setattr(agent_api, "heartbeat_seconds", 0.05)
    got = frames((await stream(client, mid, viewer)).text)
    assert got[0]["event"] == "text"
    assert len(got) > 1 and all(f.get("comment") == "keep-alive" for f in got[1:])

    # the reaper ended the job: the stream says interrupted and closes
    async with owner_engine.begin() as conn:
        await conn.execute(text("update jobs set status = 'failed' where ref_id = :r"), {"r": mid})
    got = frames((await stream(client, mid, viewer)).text)
    assert [f["event"] for f in got] == ["text", "error"]
    assert got[1]["data"] == {"code": "interrupted", "incomplete": True}
    assert "id" not in got[1]

    # a finished turn's stream replays its events and closes on its own error event
    async with tenant_session(tenant) as session:
        await session.execute(
            update(AgentMessage)
            .where(AgentMessage.id == uuid.UUID(mid))
            .values(status="incomplete", error_code="timeout")
        )
    await add_events(tenant, uuid.UUID(mid), ("error", {"code": "timeout", "incomplete": True}))
    got = frames((await stream(client, mid, viewer)).text)
    assert [(f["id"], f["event"]) for f in got] == [("1", "text"), ("2", "error")]


# --- actions --------------------------------------------------------------------------------


async def test_confirm_queues_the_run_and_its_end_queues_the_follow_up(
    client: httpx.AsyncClient,
    ai_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant = ai_tenants[0]
    seeded = await seed(tenant)
    cid, action_id = await proposed(client, owner_engine, store, tenant, seeded, "run_check")
    viewer = bearer(tenant, "viewer", sub="v1")

    detail = (await client.get(f"/agent/conversations/{cid}", headers=viewer)).json()
    (card,) = detail["actions"]
    assert (card["id"], card["tool"], card["status"], card["run"]) == (
        str(action_id),
        "run_check",
        "proposed",
        None,
    )
    head_seq = detail["messages"][-1]["seq"]

    refused = await client.post(f"/agent/actions/{action_id}/confirm", headers=viewer)
    assert refused.status_code == 403  # a reader never confirms

    confirmed = await client.post(f"/agent/actions/{action_id}/confirm", headers=bearer(tenant, CM))
    assert confirmed.status_code == 200, confirmed.text
    view = confirmed.json()
    assert (view["status"], view["decided_by"]) == ("confirmed", "user-1")
    assert (view["run"]["kind"], view["run"]["status"]) == ("tender_check", "queued")
    again = await client.post(f"/agent/actions/{action_id}/confirm", headers=bearer(tenant, CM))
    assert (again.status_code, again.json()["code"]) == (409, "action_not_pending")
    missing = await client.post(
        f"/agent/actions/{uuid.uuid4()}/confirm", headers=bearer(tenant, CM)
    )
    assert (missing.status_code, missing.json()["code"]) == (404, "action_not_found")
    assert await later_messages(tenant, cid, head_seq) == []  # nothing until the run ends

    async def finish(job: ClaimedJob, ctx: Any) -> None:
        async with tenant_session(job.tenant_id) as session:
            await session.execute(
                update(TenderAiRun).where(TenderAiRun.id == job.ref_id).values(status="done")
            )

    monkeypatch.setitem(HANDLERS, "tender_check", finish)
    run_id = uuid.UUID(view["run"]["id"])
    await run_job(
        ClaimedJob(uuid.uuid4(), tenant, "tender_check", run_id, 1), worker_ctx(store, None)
    )

    later = await later_messages(tenant, cid, head_seq)
    assert [(m.role, m.status) for m in later] == [("tool", "done"), ("assistant", "streaming")]
    assert json.loads(later[0].content["tool_results"][0]["content"])["status"] == "done"
    assert later[1].content["follow_up"] == str(action_id)
    detail = (await client.get(f"/agent/conversations/{cid}", headers=viewer)).json()
    assert detail["actions"][0]["status"] == "done"


async def test_confirming_the_levelling_runs_the_rules_and_follows_up_at_once(
    client: httpx.AsyncClient,
    ai_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = ai_tenants[0]
    seeded = await seed(tenant)
    cid, action_id = await proposed(client, owner_engine, store, tenant, seeded, "run_levelling")
    head_seq = (await later_messages(tenant, cid, 0))[-1].seq

    confirmed = await client.post(f"/agent/actions/{action_id}/confirm", headers=bearer(tenant, CM))
    assert confirmed.status_code == 200, confirmed.text
    assert (confirmed.json()["status"], confirmed.json()["run"]) == ("done", None)
    later = await later_messages(tenant, cid, head_seq)
    assert [(m.role, m.status) for m in later] == [("tool", "done"), ("assistant", "streaming")]
    outcome = json.loads(later[0].content["tool_results"][0]["content"])
    assert (outcome["status"], outcome["bids"]) == ("done", 2)
    async with owner_engine.connect() as conn:
        audited = (
            await conn.execute(
                text(
                    "select action from audit_events where tenant_id = :t "
                    "and action in ('tender.levelling_run', 'tender.agent_action_confirmed') "
                    "order by action"
                ),
                {"t": tenant},
            )
        ).scalars()
        assert list(audited) == ["tender.agent_action_confirmed", "tender.levelling_run"]


async def test_a_levelling_confirm_that_fails_midway_stays_proposed(
    client: httpx.AsyncClient,
    ai_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant = ai_tenants[0]
    seeded = await seed(tenant)
    cid, action_id = await proposed(client, owner_engine, store, tenant, seeded, "run_levelling")
    head_seq = (await later_messages(tenant, cid, 0))[-1].seq

    async def broken(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("the database went away")

    monkeypatch.setattr(agent, "_apply_outcome", broken)
    with pytest.raises(RuntimeError):
        await client.post(f"/agent/actions/{action_id}/confirm", headers=bearer(tenant, CM))
    async with tenant_session(tenant) as session:
        action = await session.get(AgentPendingAction, action_id)
        assert action is not None and (action.status, action.decided_by) == ("proposed", None)
    assert await later_messages(tenant, cid, head_seq) == []

    monkeypatch.undo()  # retried: the rules, the outcome and the follow-up commit together
    confirmed = await client.post(f"/agent/actions/{action_id}/confirm", headers=bearer(tenant, CM))
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["status"] == "done"
    later = await later_messages(tenant, cid, head_seq)
    assert [(m.role, m.status) for m in later] == [("tool", "done"), ("assistant", "streaming")]
    assert later[1].content["follow_up"] == str(action_id)


def test_every_action_tool_can_be_confirmed() -> None:
    assert set(agent_api.QUEUERS) | {agent_api.LEVELLING} == set(ACTIONS)


async def test_a_bid_action_queues_its_run_for_that_bid(
    client: httpx.AsyncClient,
    ai_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = ai_tenants[0]
    seeded = await seed(tenant)
    _, action_id = await proposed(
        client, owner_engine, store, tenant, seeded, "draft_clarifications", bid_id="B1"
    )
    confirmed = await client.post(f"/agent/actions/{action_id}/confirm", headers=bearer(tenant, CM))
    assert confirmed.status_code == 200, confirmed.text
    run = confirmed.json()["run"]
    assert run["kind"] == "bid_clarifications" and run["bid_id"] in {str(b) for b in seeded.bids}


async def test_cancel_adds_the_outcome_and_starts_no_turn(
    client: httpx.AsyncClient,
    ai_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = ai_tenants[0]
    seeded = await seed(tenant)
    cid, action_id = await proposed(client, owner_engine, store, tenant, seeded, "run_check")
    head_seq = (await later_messages(tenant, cid, 0))[-1].seq
    viewer = bearer(tenant, "viewer", sub="v1")
    assert (
        await client.post(f"/agent/actions/{action_id}/cancel", headers=viewer)
    ).status_code == 403

    cancelled = await client.post(f"/agent/actions/{action_id}/cancel", headers=bearer(tenant, CM))
    assert cancelled.status_code == 200, cancelled.text
    assert (cancelled.json()["status"], cancelled.json()["run"]) == ("cancelled", None)
    (outcome,) = await later_messages(tenant, cid, head_seq)
    assert outcome.role == "tool"
    result = outcome.content["tool_results"][0]
    assert (result["call_id"], json.loads(result["content"])) == ("c1", {"status": "cancelled"})
    for verb in ("confirm", "cancel"):
        late = await client.post(f"/agent/actions/{action_id}/{verb}", headers=bearer(tenant, CM))
        assert (late.status_code, late.json()["code"]) == (409, "action_not_pending")
    async with owner_engine.connect() as conn:
        runs = (
            await conn.execute(
                text("select count(*) from tender_ai_runs where tender_id = :t"),
                {"t": seeded.tender_id},
            )
        ).scalar_one()
    assert runs == 1  # the seed's own run only


async def test_a_decided_tender_refuses_a_confirm(
    client: httpx.AsyncClient,
    ai_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = ai_tenants[0]
    seeded = await seed(tenant)
    _, action_id = await proposed(client, owner_engine, store, tenant, seeded, "run_check")
    async with tenant_session(tenant) as session:
        await session.execute(
            update(Tender).where(Tender.id == seeded.tender_id).values(status="cancelled")
        )
    refused = await client.post(f"/agent/actions/{action_id}/confirm", headers=bearer(tenant, CM))
    assert (refused.status_code, refused.json()["code"]) == (409, "tender_decided")
    async with tenant_session(tenant) as session:
        action = await session.get(AgentPendingAction, action_id)
        assert action is not None and (action.status, action.run_id) == ("proposed", None)


async def test_another_tenant_sees_nothing(
    client: httpx.AsyncClient,
    ai_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    own, other = ai_tenants
    seeded = await seed(own)
    cid, action_id = await proposed(client, owner_engine, store, own, seeded, "run_check")
    mid = (await later_messages(own, cid, 0))[-1].id
    theirs = bearer(other, CM)

    for response in (
        await client.post(
            f"/tenders/{seeded.tender_id}/agent/conversations", json={}, headers=theirs
        ),
        await client.get(f"/tenders/{seeded.tender_id}/agent/conversations", headers=theirs),
        await client.get(f"/agent/conversations/{cid}", headers=theirs),
        await send(client, cid, theirs),
        await stream(client, str(mid), theirs),
        await client.post(f"/agent/actions/{action_id}/confirm", headers=theirs),
        await client.post(f"/agent/actions/{action_id}/cancel", headers=theirs),
    ):
        assert response.status_code == 404, response.text
    missing = await client.get(f"/agent/conversations/{cid}", headers=theirs)
    assert missing.json()["code"] == "conversation_not_found"
    assert (await stream(client, str(mid), theirs)).json()["code"] == "message_not_found"
    cancel = await client.post(f"/agent/actions/{action_id}/cancel", headers=theirs)
    assert cancel.json()["code"] == "action_not_found"


async def test_the_old_assistant_ask_is_gone(
    client: httpx.AsyncClient, ai_tenants: list[uuid.UUID]
) -> None:
    tenant = ai_tenants[0]
    seeded = await seed(tenant)
    asked = await client.post(
        f"/tenders/{seeded.tender_id}/questions",
        json={"question": "Who carries the ground risk?"},
        headers=bearer(tenant, CM),
    )
    assert (asked.status_code, asked.json()["code"]) == (410, "moved_to_agent")
    listed = await client.get(f"/tenders/{seeded.tender_id}/questions", headers=bearer(tenant, CM))
    assert (listed.status_code, listed.json()) == (200, [])
