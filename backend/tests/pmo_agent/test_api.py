"""The PMO agent's API (``app.pmo_agent.api``): conversations (private to their creator),
messages, and the event stream. Stream events are seeded directly. No model is called."""

import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import tenant_session
from app.licensing import state
from app.pmo_agent import api
from app.pmo_agent.models import PmoAgentEvent, PmoAgentMessage
from tests.jwt_helpers import make_token
from tests.overview.seeding import add_project
from tests.overview.test_overview_api import (
    _only,
    client,
    oidc_patched,
    own_tenants,
    store,
    tenants,
)

__all__ = ["client", "oidc_patched", "own_tenants", "store", "tenants"]

pytestmark = [pytest.mark.usefixtures("app_engine_reset", "oidc_patched")]

LEAD = "contracts_manager"


def bearer(tenant: uuid.UUID, *roles: str, sub: str = "user-a") -> dict[str, str]:
    return {"Authorization": f"Bearer {make_token(tenant, list(roles), sub=sub)}"}


@pytest_asyncio.fixture
async def api_tenants(
    own_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> AsyncIterator[list[uuid.UUID]]:
    """The tenants; their jobs and conversations go before their projects do."""
    yield own_tenants
    async with owner_engine.begin() as conn:
        for table in ("jobs", "pmo_agent_conversations"):
            await conn.execute(
                text(f"delete from {table} where tenant_id = any(:ids)"), {"ids": own_tenants}
            )


@pytest.fixture
def fast_stream(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(api, "poll_seconds", 0.01)


async def start(
    client: httpx.AsyncClient, tenant: uuid.UUID, project: uuid.UUID | None, **body: Any
) -> dict[str, Any]:
    url = (
        "/pmo-agent/portfolio/conversations"
        if project is None
        else f"/projects/{project}/pmo-agent/conversations"
    )
    created = await client.post(url, json=body, headers=bearer(tenant, LEAD))
    assert created.status_code == 201, created.text
    result: dict[str, Any] = created.json()
    return result


async def send(
    client: httpx.AsyncClient, cid: str, headers: dict[str, str], words: str = "Status?"
) -> httpx.Response:
    return await client.post(
        f"/pmo-agent/conversations/{cid}/messages", json={"text": words}, headers=headers
    )


async def add_events(
    tenant: uuid.UUID, message_id: uuid.UUID, *events: tuple[str, dict[str, Any]]
) -> None:
    async with tenant_session(tenant) as session:
        for i, (kind, data) in enumerate(events, start=1):
            session.add(
                PmoAgentEvent(tenant_id=tenant, message_id=message_id, seq=i, type=kind, data=data)
            )


def frames(body: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for block in body.split("\n\n"):
        if not block.strip():
            continue
        found: dict[str, Any] = {}
        for line in block.split("\n"):
            key, _, value = line.partition(": ")
            if key == "":
                found["comment"] = value
            elif key == "data":
                found["data"] = json.loads(value)
            else:
                found[key] = value
        out.append(found)
    return out


async def stream(
    client: httpx.AsyncClient, mid: str, headers: dict[str, str], **params: Any
) -> httpx.Response:
    return await client.get(f"/pmo-agent/messages/{mid}/events", params=params, headers=headers)


# --- conversations --------------------------------------------------------------------------


async def test_create_list_get_private(
    client: httpx.AsyncClient, api_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = api_tenants[0]
    project = await add_project(owner_engine, tenant, "Tower")
    mine = bearer(tenant, "viewer", sub="user-a")  # a reader may chat
    other = bearer(tenant, "viewer", sub="user-b")
    url = f"/projects/{project}/pmo-agent/conversations"

    created = await client.post(url, json={"title": "  Plan  ", "language": "ar"}, headers=mine)
    assert created.status_code == 201, created.text
    view = created.json()
    assert (view["project_id"], view["title"], view["language"], view["running"]) == (
        str(project),
        "Plan",
        "ar",
        False,
    )
    bare = await client.post(url, headers=mine)  # no body: the defaults
    assert (bare.status_code, bare.json()["language"]) == (201, "en")
    assert (await client.post(url, json={"language": "fr"}, headers=mine)).status_code == 422

    assert len((await client.get(url, headers=mine)).json()) == 2
    assert (await client.get(url, headers=other)).json() == []
    cid = view["id"]
    detail = await client.get(f"/pmo-agent/conversations/{cid}", headers=mine)
    assert detail.status_code == 200
    assert detail.json()["messages"] == [] and detail.json()["conversation"]["id"] == cid

    # another user of the same company: 404, never 403
    for refused in (
        await client.get(f"/pmo-agent/conversations/{cid}", headers=other),
        await send(client, cid, other),
    ):
        assert (refused.status_code, refused.json()["code"]) == (404, "conversation_not_found")

    missing = await client.get(f"/projects/{uuid.uuid4()}/pmo-agent/conversations", headers=mine)
    assert (missing.status_code, missing.json()["code"]) == (404, "project_not_found")

    async with owner_engine.connect() as conn:
        audit = (
            await conn.execute(
                text(
                    "select target_type, target_id from audit_events "
                    "where tenant_id = :t and action = 'pmo_agent.conversation_created'"
                ),
                {"t": tenant},
            )
        ).all()
    assert [(a.target_type, a.target_id) for a in audit] == [("project", str(project))] * 2


async def test_portfolio_conversation(
    client: httpx.AsyncClient, api_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = api_tenants[0]
    project = await add_project(owner_engine, tenant, "Tower")
    portfolio = await start(client, tenant, None, title="All")
    about_project = await start(client, tenant, project)
    assert portfolio["project_id"] is None and about_project["project_id"] == str(project)
    listed = (
        await client.get("/pmo-agent/portfolio/conversations", headers=bearer(tenant, LEAD))
    ).json()
    assert [c["id"] for c in listed] == [portfolio["id"]]
    unauthorised = await client.get(
        "/pmo-agent/portfolio/conversations", headers=bearer(tenant, sub="nobody")
    )
    assert unauthorised.status_code == 403


async def test_other_company_404(
    client: httpx.AsyncClient, api_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    mine, theirs = api_tenants
    project = await add_project(owner_engine, mine, "Tower")
    conversation = await start(client, mine, project)
    mid = (await send(client, conversation["id"], bearer(mine, LEAD))).json()["message_id"]
    foreign = bearer(theirs, LEAD)  # the same user id, another company
    cid = conversation["id"]
    assert (await client.get(f"/pmo-agent/conversations/{cid}", headers=foreign)).status_code == 404
    assert (await send(client, cid, foreign)).status_code == 404
    assert (await stream(client, mid, foreign)).status_code == 404
    assert (
        await client.get(f"/projects/{project}/pmo-agent/conversations", headers=foreign)
    ).status_code == 404


async def test_module_guard(
    client: httpx.AsyncClient,
    api_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant = api_tenants[0]
    project = await add_project(owner_engine, tenant, "Tower")
    monkeypatch.setattr(state, "load_entitlements", _only("tender_analysis"))
    headers = bearer(tenant, LEAD)
    for response in (
        await client.get(f"/projects/{project}/pmo-agent/conversations", headers=headers),
        await client.post("/pmo-agent/portfolio/conversations", json={}, headers=headers),
        await client.get(f"/pmo-agent/conversations/{uuid.uuid4()}", headers=headers),
    ):
        assert response.status_code == 403
        assert response.json()["code"] == "module_not_licensed"


# --- messages -------------------------------------------------------------------------------


async def test_send_queues_and_409_while_running(
    client: httpx.AsyncClient, api_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = api_tenants[0]
    project = await add_project(owner_engine, tenant, "Tower")
    cid = (await start(client, tenant, project))["id"]
    mine = bearer(tenant, "project_user", sub="user-a")

    queued = await send(client, cid, mine, "  Which activities are late?  ")
    assert queued.status_code == 202, queued.text
    body = queued.json()
    async with owner_engine.connect() as conn:
        (job,) = (
            await conn.execute(
                text("select kind, status from jobs where ref_id = :r"), {"r": body["message_id"]}
            )
        ).all()
    assert (job.kind, job.status) == ("pmo_agent_turn", "queued")

    busy = await send(client, cid, mine)
    assert (busy.status_code, busy.json()["code"]) == (409, "run_in_progress")

    detail = (await client.get(f"/pmo-agent/conversations/{cid}", headers=mine)).json()
    user_message, head = detail["messages"]
    assert (user_message["id"], head["id"]) == (body["user_message_id"], body["message_id"])
    assert (user_message["role"], user_message["status"]) == ("user", "done")
    assert user_message["content"] == {"text": "Which activities are late?", "language": "en"}
    assert (head["role"], head["status"], head["tier"]) == ("assistant", "streaming", "quick")
    assert head["refs"] == {} and head["visuals"] == [] and head["figure_flags"] == []
    assert detail["conversation"]["running"] is True
    assert detail["conversation"]["title"] == "Which activities are late?"  # from the first message

    async with tenant_session(tenant) as session:  # the asker's roles ride on the stored message
        stored = (
            await session.execute(
                select(PmoAgentMessage.content).where(
                    PmoAgentMessage.id == uuid.UUID(body["user_message_id"])
                )
            )
        ).scalar_one()
    assert stored["roles"] == ["project_user"] and stored["user"] == "user-a"

    # the turn's job died: the turn shows interrupted and the conversation takes a new message
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update jobs set status = 'failed' where ref_id = :r"), {"r": body["message_id"]}
        )
    detail = (await client.get(f"/pmo-agent/conversations/{cid}", headers=mine)).json()
    assert (detail["messages"][1]["status"], detail["messages"][1]["error_code"]) == (
        "error",
        "interrupted",
    )
    assert (await send(client, cid, mine)).status_code == 202


async def test_blank_message_422(
    client: httpx.AsyncClient, api_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = api_tenants[0]
    cid = (await start(client, tenant, await add_project(owner_engine, tenant, "Tower")))["id"]
    headers = bearer(tenant, LEAD)
    blank = await send(client, cid, headers, "   ")
    assert (blank.status_code, blank.json()["code"]) == (422, "message_empty")
    long = await send(client, cid, headers, "x" * 2_001)
    assert (long.status_code, long.json()["code"]) == (422, "message_too_long")
    assert (await send(client, cid, headers, "x" * 2_000)).status_code == 202


# --- the stream -----------------------------------------------------------------------------


@pytest.mark.usefixtures("fast_stream")
async def test_events_stream_and_resume(
    client: httpx.AsyncClient, api_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = api_tenants[0]
    cid = (await start(client, tenant, await add_project(owner_engine, tenant, "Tower")))["id"]
    mine = bearer(tenant, LEAD)
    mid = (await send(client, cid, mine)).json()["message_id"]
    await add_events(
        tenant,
        uuid.UUID(mid),
        ("text", {"text": "Two "}),
        ("step", {"call_id": "c1", "tool": "get_schedule_updates"}),
        ("text", {"text": "activities — نشاطان."}),
        ("done", {"stop": "end_turn"}),
        ("text", {"text": "never sent: after done"}),
    )

    response = await stream(client, mid, mine)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-cache"
    got = frames(response.text)
    assert [(f["id"], f["event"]) for f in got] == [
        ("1", "text"),
        ("2", "step"),
        ("3", "text"),
        ("4", "done"),
    ]
    assert got[2]["data"] == {"text": "activities — نشاطان."}

    resumed = frames((await stream(client, mid, mine, after=2)).text)
    assert [f["id"] for f in resumed] == ["3", "4"]
    header = {**mine, "Last-Event-ID": "2"}  # the browser's header wins over ?after=
    resumed = frames((await stream(client, mid, header, after=0)).text)
    assert resumed[0]["id"] == "3"


@pytest.mark.usefixtures("fast_stream")
async def test_a_dead_turn_closes_with_interrupted(
    client: httpx.AsyncClient, api_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = api_tenants[0]
    cid = (await start(client, tenant, await add_project(owner_engine, tenant, "Tower")))["id"]
    mine = bearer(tenant, LEAD)
    mid = (await send(client, cid, mine)).json()["message_id"]
    await add_events(tenant, uuid.UUID(mid), ("text", {"text": "Half"}))
    async with owner_engine.begin() as conn:
        await conn.execute(text("update jobs set status = 'failed' where ref_id = :r"), {"r": mid})
    got = frames((await stream(client, mid, mine)).text)
    assert [f["event"] for f in got] == ["text", "error"]
    assert got[1]["data"] == {"code": "interrupted", "incomplete": True}


async def test_stream_refuses_other_users_message(
    client: httpx.AsyncClient, api_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = api_tenants[0]
    cid = (await start(client, tenant, await add_project(owner_engine, tenant, "Tower")))["id"]
    mid = (await send(client, cid, bearer(tenant, LEAD, sub="user-a"))).json()["message_id"]
    other = await stream(client, mid, bearer(tenant, LEAD, sub="user-b"))
    assert (other.status_code, other.json()["code"]) == (404, "message_not_found")
    user_message = (
        await client.get(
            f"/pmo-agent/conversations/{cid}", headers=bearer(tenant, LEAD, sub="user-a")
        )
    ).json()["messages"][0]["id"]
    # a person's own message has no stream
    own = await stream(client, user_message, bearer(tenant, LEAD, sub="user-a"))
    assert own.status_code == 404
    assert (await stream(client, str(uuid.uuid4()), bearer(tenant, LEAD))).status_code == 404


async def test_steps_show_tool_names_only(
    client: httpx.AsyncClient, api_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = api_tenants[0]
    cid = (await start(client, tenant, await add_project(owner_engine, tenant, "Tower")))["id"]
    mine = bearer(tenant, LEAD)
    mid = uuid.UUID((await send(client, cid, mine)).json()["message_id"])
    steps = [
        {"text": "Checking", "tool_calls": [{"id": "c1", "name": "get_a", "input": {"x": 1}}]},
        {"tool_results": [{"id": "c1", "output": {"secret": 1}}]},
        {
            "text": "",
            "tool_calls": [
                {"id": "c2", "name": "get_b", "input": {}},
                {"id": "c3", "name": "get_c", "input": {}},
            ],
        },
        {"tool_results": []},
    ]
    async with tenant_session(tenant) as session:
        message = await session.get(PmoAgentMessage, mid)
        assert message is not None
        message.content = {**message.content, "steps": steps, "roles": ["admin"]}
    detail = (await client.get(f"/pmo-agent/conversations/{cid}", headers=mine)).json()
    user_message, head = detail["messages"]
    assert head["status"] == "streaming"  # a running turn shows its progress on reload
    assert head["content"]["steps"] == [{"tool": "get_a"}, {"tool": "get_b"}, {"tool": "get_c"}]
    assert set(head["content"]) <= {"text", "stop", "language", "steps"}
    assert "steps" not in user_message["content"]


@pytest.mark.usefixtures("fast_stream")
async def test_huge_resume_points_do_not_fail(
    client: httpx.AsyncClient,
    api_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(api, "stream_seconds", 0.2)  # nothing follows a huge point: the cap ends it
    tenant = api_tenants[0]
    cid = (await start(client, tenant, await add_project(owner_engine, tenant, "Tower")))["id"]
    mine = bearer(tenant, LEAD)
    mid = (await send(client, cid, mine)).json()["message_id"]
    await add_events(tenant, uuid.UUID(mid), ("done", {"stop": "end_turn"}))
    header = {**mine, "Last-Event-ID": str(10**30)}
    assert frames((await stream(client, mid, header)).text) == []
    assert (await stream(client, mid, mine, after=10**30)).status_code == 422
    assert [f["id"] for f in frames((await stream(client, mid, mine, after=0)).text)] == ["1"]
