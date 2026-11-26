"""Watching clocks over the API: record their notice, refusals, and Deadlines by side."""

import uuid
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.documents.storage import ObjectStore
from app.notices import clocks
from tests.notices.conftest import add_contract, add_event, seed_letter
from tests.notices.test_clocks_api import auth
from tests.notices.test_signed_copy_api import client  # with the object store
from tests.notices.test_watching_clocks import Employer, employer, their_notice

pytestmark = pytest.mark.usefixtures("oidc_patched", "register_tenants")
__all__ = ["client"]

RIYADH = ZoneInfo("Asia/Riyadh")
NOW = datetime(2027, 4, 10, 9, tzinfo=RIYADH)
START = date(2027, 3, 1)


@pytest.fixture(autouse=True)
def fixed_now(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clocks, "now", lambda: NOW)


async def confirm(
    client: httpx.AsyncClient, tenant: uuid.UUID, event_id: uuid.UUID, **body: Any
) -> httpx.Response:
    return await client.post(
        f"/events/{event_id}/confirm",
        headers=auth(tenant, "contracts_manager"),
        json={"owner_user_id": "kc-owner-1", **body},
    )


async def watching_id(
    client: httpx.AsyncClient, owner_engine: AsyncEngine, project: Employer, start: date = START
) -> str:
    event_id = await add_event(owner_engine, project.seeded, project.theirs, start)
    r = await confirm(client, project.seeded.tenant_id, event_id)
    assert r.status_code == 201, r.text
    clock_id: str = r.json()["id"]
    return clock_id


async def test_received_route_roles_and_audit(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = register_tenants[0]
    project = await employer(owner_engine, store, tenant)
    clock_id = await watching_id(client, owner_engine, project)
    letter_id, _ = await seed_letter(owner_engine, store, project.seeded)
    elsewhere = await add_contract(owner_engine, project.seeded)
    other_letter, _ = await seed_letter(owner_engine, store, elsewhere)
    cm = auth(tenant, "contracts_manager")
    path = f"/clocks/{clock_id}/received"

    r = await client.post(path, headers=auth(tenant, "viewer"), json={"received_on": "2027-04-05"})
    assert r.status_code == 403
    r = await client.post(path, headers=cm, json={"received_on": "2027-04-11"})
    assert (r.status_code, r.json()["code"]) == (422, "received_in_future")
    r = await client.post(
        path, headers=cm, json={"received_on": "2027-04-05", "letter_id": str(other_letter)}
    )
    assert (r.status_code, r.json()["code"]) == (422, "invalid_letter")
    r = await client.post(
        path,
        headers=auth(register_tenants[1], "contracts_manager"),
        json={"received_on": "2027-04-05"},
    )
    assert r.status_code == 404

    r = await client.post(
        path, headers=cm, json={"received_on": "2027-04-05", "letter_id": str(letter_id)}
    )

    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["clock"]["status"], body["clock"]["received_on"]) == ("received", "2027-04-05")
    assert (body["clock"]["owed_by"], body["clock"]["late_by_days"]) == ("other_side", 7)
    assert (body["clock"]["days_left"], body["clock"]["urgency"]) == (None, None)
    assert [f["duty_id"] for f in body["follow_ons"]] == [str(project.their_claim)]
    assert body["follow_ons"][0]["owed_by"] == "other_side"
    async with owner_engine.connect() as conn:
        audit = (
            await conn.execute(
                text(
                    "select actor_id, data from audit_events "
                    "where action = 'notice.clock.received' "
                    "and target_id = :c"
                ),
                {"c": clock_id},
            )
        ).one()
        letter = (
            await conn.execute(
                text("select received_letter_id from clocks where id = :c"), {"c": clock_id}
            )
        ).scalar_one()
    assert audit.data["received_on"] == "2027-04-05"
    assert audit.data["letter_id"] == str(letter_id)
    assert audit.data["late_by_days"] == 7
    assert letter == letter_id

    # Recorded once (ruling F12).
    r = await client.post(path, headers=cm, json={"received_on": "2027-04-06"})
    assert (r.status_code, r.json()["code"]) == (409, "invalid_state")


async def test_our_actions_refused_on_watching_clock_409(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = register_tenants[0]
    project = await employer(owner_engine, store, tenant)
    clock_id = await watching_id(client, owner_engine, project)
    cm = auth(tenant, "contracts_manager")

    r = await client.post(
        f"/clocks/{clock_id}/sent",
        headers=cm,
        json={
            "sent_on": "2027-04-01",
            "signed_copy_document_id": str(project.seeded.documents["general_conditions"]),
        },
    )
    assert (r.status_code, r.json()["code"]) == (409, "not_our_notice")
    r = await client.post(
        f"/clocks/{clock_id}/signed-copy",
        headers=cm,
        data={"title": "Signed"},
        files={"file": ("signed.pdf", b"%PDF-1.4 x", "application/pdf")},
    )
    assert (r.status_code, r.json()["code"]) == (409, "not_our_notice")

    event_id = await add_event(owner_engine, project.seeded, project.ours, START)
    ours = (await confirm(client, tenant, event_id)).json()["id"]
    r = await client.post(
        f"/clocks/{ours}/received", headers=cm, json={"received_on": "2027-04-05"}
    )
    assert (r.status_code, r.json()["code"]) == (409, "not_their_notice")


async def test_confirm_their_notice_picks_the_clock(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    """Ruling F10 over the API: clock_id in the confirm body."""
    tenant = register_tenants[0]
    project = await employer(owner_engine, store, tenant)
    await watching_id(client, owner_engine, project)
    second = await watching_id(client, owner_engine, project, date(2027, 3, 2))
    event_id = await their_notice(owner_engine, project.seeded, project.theirs, date(2027, 4, 5))

    r = await confirm(client, tenant, event_id)
    assert (r.status_code, r.json()["code"]) == (422, "clock_required")

    r = await confirm(client, tenant, event_id, clock_id=second)

    assert r.status_code == 201, r.text
    assert (r.json()["id"], r.json()["status"], r.json()["late_by_days"]) == (
        second,
        "received",
        6,
    )


async def test_deadlines_side_filter(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = register_tenants[0]
    project = await employer(owner_engine, store, tenant)
    cm = auth(tenant, "contracts_manager")
    async with owner_engine.begin() as conn:  # no follow-ons to list here
        await conn.execute(
            text("update notice_duties set follow_on_refs = '{}' where id = :d"),
            {"d": project.theirs},
        )
    ours_event = await add_event(owner_engine, project.seeded, project.ours, date(2027, 4, 1))
    ours = (await confirm(client, tenant, ours_event)).json()["id"]
    watched = await watching_id(client, owner_engine, project, date(2027, 4, 2))
    recent = await watching_id(client, owner_engine, project)
    old = await watching_id(client, owner_engine, project, date(2027, 1, 1))
    nothing_known = (
        await confirm(
            client,
            tenant,
            await their_notice(owner_engine, project.seeded, project.theirs, date(2027, 4, 8)),
            clock_id=recent,
        )
    ).json()["id"]
    assert nothing_known == recent
    r = await client.post(f"/clocks/{old}/received", headers=cm, json={"received_on": "2027-03-01"})
    assert r.status_code == 200
    # A start-less received clock (no running clock left to receive it).
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update clocks set status = 'withdrawn', withdraw_reason = 'x' where id = :c"),
            {"c": watched},
        )
    startless = (
        await confirm(
            client,
            tenant,
            await their_notice(owner_engine, project.seeded, project.theirs, date(2027, 4, 9)),
        )
    ).json()
    assert (startless["start_date"], startless["due_date"], startless["late_by_days"]) == (
        None,
        None,
        None,
    )

    async def ids(query: str = "") -> list[str]:
        r = await client.get(f"/deadlines{query}", headers=auth(tenant, "viewer"))
        assert r.status_code == 200, r.text
        return [row["id"] for row in r.json()]

    rows = {
        row["id"]: row
        for row in (await client.get("/deadlines", headers=auth(tenant, "viewer"))).json()
    }
    every = await ids()
    # Open clocks first (soonest due), then their notices received in the last 28 days; one
    # received more than 28 days ago and the withdrawn clock are not listed.
    assert every[0] == ours
    assert set(every) == {ours, recent, startless["id"]}
    assert every[1:] == [startless["id"], recent]  # newest receipt first
    assert rows[ours]["owed_by"] == "us"
    assert rows[recent]["owed_by"] == "other_side"
    assert rows[recent]["status"] == "received"
    assert (rows[recent]["received_on"], rows[recent]["late_by_days"]) == ("2027-04-08", 10)
    assert await ids("?side=us") == [ours]
    assert await ids("?side=other_side") == [startless["id"], recent]
    r = await client.get("/deadlines?side=them", headers=auth(tenant, "viewer"))
    assert r.status_code == 422


async def test_deadlines_name_the_letter_of_each_clock(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    """Ruling FW-6: each clock carries the title of the letter it came from (its event's, or
    the letter that brought the notice its parent received), so the clock picker can tell two
    clocks of one duty apart."""
    tenant = register_tenants[0]
    project = await employer(owner_engine, store, tenant)
    letter_id, doc_id = await seed_letter(owner_engine, store, project.seeded)
    from_letter = await add_event(
        owner_engine, project.seeded, project.theirs, START, letter_id=letter_id, letter_doc=doc_id
    )
    r = await confirm(client, tenant, from_letter)
    assert r.status_code == 201, r.text
    lettered = r.json()["id"]
    manual = await watching_id(client, owner_engine, project, date(2027, 3, 2))
    r = await client.post(
        f"/clocks/{lettered}/received",
        headers=auth(tenant, "contracts_manager"),
        json={"received_on": "2027-04-05", "letter_id": str(letter_id)},
    )
    assert r.status_code == 200, r.text
    [follow_on] = r.json()["follow_ons"]

    r = await client.get("/deadlines?side=other_side", headers=auth(tenant, "viewer"))
    assert r.status_code == 200, r.text
    titles = {row["id"]: row["letter_title"] for row in r.json()}
    assert titles[manual] is None
    assert titles[follow_on["id"]] == "Letter 7"
    assert titles[lettered] == "Letter 7"


async def test_deadlines_project_filter(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    """Ruling T8-R1: ``project_id`` keeps one project's clocks, each row names its project, and
    their notices received come back however long ago (the Overview's watching counts)."""
    tenant = register_tenants[0]
    tower = await employer(owner_engine, store, tenant)
    mall = await employer(owner_engine, store, tenant)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update projects set name = 'Mall' where id = :p"),
            {"p": mall.seeded.project_id},
        )
    cm = auth(tenant, "contracts_manager")
    running = await watching_id(client, owner_engine, tower, date(2027, 4, 2))
    old = await watching_id(client, owner_engine, tower, date(2027, 1, 1))
    r = await client.post(f"/clocks/{old}/received", headers=cm, json={"received_on": "2027-03-01"})
    assert r.status_code == 200, r.text
    elsewhere = await watching_id(client, owner_engine, mall, date(2027, 4, 2))
    viewer = auth(tenant, "viewer")

    async def listed(query: str = "") -> dict[str, dict[str, Any]]:
        r = await client.get(f"/deadlines{query}", headers=viewer)
        assert r.status_code == 200, r.text
        return {row["id"]: row for row in r.json()}

    in_tower = await listed(f"?project_id={tower.seeded.project_id}")
    assert {running, old} <= set(in_tower)  # received 40 days ago: no 28-day window
    assert elsewhere not in in_tower
    assert {row["project_id"] for row in in_tower.values()} == {str(tower.seeded.project_id)}
    assert in_tower[old]["project_name"] == "Tower"
    in_mall = await listed(f"?project_id={mall.seeded.project_id}&side=other_side")
    assert elsewhere in in_mall and running not in in_mall
    assert in_mall[elsewhere]["project_name"] == "Mall"
    # Without the filter: every project, each row named, and the 28-day window as before.
    every = await listed()
    assert {running, elsewhere} <= set(every) and old not in every
    assert every[elsewhere]["project_id"] == str(mall.seeded.project_id)

    r = await client.get(f"/deadlines?project_id={uuid.uuid4()}", headers=viewer)
    assert r.status_code == 404
    r = await client.get(
        f"/deadlines?project_id={tower.seeded.project_id}",
        headers=auth(register_tenants[1], "viewer"),
    )
    assert r.status_code == 404
