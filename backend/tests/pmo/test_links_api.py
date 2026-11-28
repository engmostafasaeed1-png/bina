"""The links API: listing, confirm, reject (the unlink), manual links, roles and tenants."""

import uuid
from datetime import datetime
from typing import Any

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import tenant_session
from app.pmo.links import confirmed_links
from tests.pmo.conftest import bearer, seed_project
from tests.pmo.test_link_rules import (
    links,
    propose,
    seed_element,
    seed_mail,
    seed_record,
    seed_update,
)

CM = "contracts_manager"
PU = "project_user"


async def seeded(tenant: uuid.UUID) -> dict[str, Any]:
    """A project with one proposal of each kind."""
    project = await seed_project(tenant)
    await seed_update(
        tenant,
        project,
        datetime(2026, 2, 1),
        [("A1010", "Excavation", None), ("A2020", "Backfill", None)],
    )
    element = await seed_element(tenant, project, "A1010", "Earthworks")
    package = await seed_element(tenant, project, "CC-100", "Package 100")
    mail = await seed_mail(tenant, project, "ACX-LTR-0007", "Revised drawings")
    record = await seed_record(
        tenant,
        project,
        "CO-1",
        title="Extra rebar",
        cost_code="CC-100",
        references=["ACX-LTR-0007"],
    )
    await propose(tenant, project)
    ids = {r.kind: r.id for r in await links(tenant, project)}
    return {
        "project": project,
        "element": element,
        "package": package,
        "mail": mail,
        "record": record,
        "ids": ids,
    }


async def listing(
    client: httpx.AsyncClient, tenant: uuid.UUID, project: uuid.UUID, **params: Any
) -> dict[str, Any]:
    response = await client.get(
        f"/projects/{project}/pmo/links", headers=bearer(tenant, "viewer"), params=params
    )
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def post(
    client: httpx.AsyncClient,
    tenant: uuid.UUID,
    project: uuid.UUID,
    path: str,
    body: dict[str, Any],
    role: str = PU,
) -> httpx.Response:
    return await client.post(
        f"/projects/{project}/pmo/links{path}", headers=bearer(tenant, role), json=body
    )


async def audit(owner_engine: AsyncEngine, tenant: uuid.UUID, action: str) -> list[Any]:
    async with owner_engine.connect() as conn:
        return list(
            (
                await conn.execute(
                    text(
                        "select actor_id, target_id, data from audit_events "
                        "where tenant_id = :t and action = :a"
                    ),
                    {"t": tenant, "a": action},
                )
            ).all()
        )


async def test_list_shape_filters_and_propose(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]
) -> None:
    tenant = pmo_tenants[0]
    s = await seeded(tenant)

    body = await listing(client, tenant, s["project"])

    assert body["total"] == 3
    assert (body["proposing"], body["ai_unavailable"]) == (False, False)
    by_kind = {item["kind"]: item for item in body["items"]}
    activity = by_kind["activity_cost_element"]
    assert set(activity) == {
        "id",
        "kind",
        "status",
        "basis",
        "confidence",
        "reason",
        "left",
        "right",
    }
    assert activity["left"] == {"type": "activity", "id": "A1010", "label": "A1010 — Excavation"}
    assert activity["right"] == {
        "type": "cost_element",
        "id": str(s["element"]),
        "label": "A1010 — Earthworks",
    }
    assert by_kind["mail_unifier"]["left"] == {
        "type": "mail",
        "id": str(s["mail"]),
        "label": "ACX-LTR-0007 — Revised drawings",
    }
    assert by_kind["mail_unifier"]["right"] == {
        "type": "unifier_record",
        "id": str(s["record"]),
        "label": "CO-1 — Extra rebar",
    }
    assert by_kind["unifier_cost_element"]["left"]["type"] == "unifier_record"
    assert by_kind["unifier_cost_element"]["right"]["id"] == str(s["package"])

    only = await listing(client, tenant, s["project"], kind="mail_unifier", status="proposed")
    assert [i["kind"] for i in only["items"]] == ["mail_unifier"]
    paged = await listing(client, tenant, s["project"], limit=1, offset=1)
    assert (paged["total"], len(paged["items"])) == (3, 1)
    assert (await listing(client, tenant, s["project"], status="confirmed"))["total"] == 0

    started = await post(client, tenant, s["project"], "/propose", {})
    assert started.status_code == 202, started.text
    assert (await listing(client, tenant, s["project"]))["proposing"] is True


async def test_bulk_confirm_proposed_and_rejected_of_this_project(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = pmo_tenants[0]
    mine = await seeded(tenant)
    other = await seeded(tenant)
    rejected = mine["ids"]["mail_unifier"]
    first = await post(
        client, tenant, mine["project"], "/reject", {"ids": [str(rejected)], "reason": "No"}
    )
    assert first.status_code == 200, first.text
    asked = [
        mine["ids"]["activity_cost_element"],
        mine["ids"]["unifier_cost_element"],
        rejected,  # rejected: linked again
        other["ids"]["activity_cost_element"],  # another project
        uuid.uuid4(),  # no such link
    ]

    response = await post(
        client, tenant, mine["project"], "/confirm", {"ids": [str(i) for i in asked]}
    )

    assert response.status_code == 200, response.text
    assert response.json() == {"confirmed": 3, "ignored": 2}
    statuses = {r.id: (r.status, r.reject_reason) for r in await decisions(tenant, mine["project"])}
    assert statuses == {
        mine["ids"]["activity_cost_element"]: ("confirmed", None),
        mine["ids"]["unifier_cost_element"]: ("confirmed", None),
        rejected: ("confirmed", None),
    }
    [relinked] = await audit(owner_engine, tenant, "pmo.link.relinked")
    assert relinked.data == {"ids": [str(rejected)], "count": 1, "via": "confirm"}
    assert {r.status for r in await links(tenant, other["project"])} == {"proposed"}
    [event] = await audit(owner_engine, tenant, "pmo.links.confirmed")
    assert event.actor_id == "user-1"
    assert event.target_id == str(mine["project"])
    assert event.data["count"] == 2
    assert sorted(event.data["ids"]) == sorted(
        str(mine["ids"][k]) for k in ("activity_cost_element", "unifier_cost_element")
    )
    again = await post(client, tenant, mine["project"], "/confirm", {"ids": [str(rejected)]})
    assert again.json() == {"confirmed": 0, "ignored": 1}  # confirmed already
    async with tenant_session(tenant) as session:
        views = await confirmed_links(session, mine["project"], "activity_cost_element")
    assert [(v.activity_code, v.cost_element_id) for v in views] == [("A1010", mine["element"])]

    too_many = await post(
        client, tenant, mine["project"], "/confirm", {"ids": [str(uuid.uuid4())] * 5001}
    )
    assert too_many.status_code == 422
    none = await post(client, tenant, mine["project"], "/confirm", {"ids": []})
    assert none.status_code == 422


async def test_reject_needs_reason(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = pmo_tenants[0]
    s = await seeded(tenant)
    ids = [str(s["ids"]["activity_cost_element"])]

    for body in ({"ids": ids}, {"ids": ids, "reason": ""}, {"ids": ids, "reason": "x" * 501}):
        response = await post(client, tenant, s["project"], "/reject", body)
        assert response.status_code == 422, body
        assert response.json()["code"] == "reject_reason_required"
    assert {r.status for r in await links(tenant, s["project"])} == {"proposed"}

    done = await post(client, tenant, s["project"], "/reject", {"ids": ids, "reason": " Wrong "})
    assert done.status_code == 200, done.text
    assert done.json() == {"rejected": 1, "ignored": 0}
    [event] = await audit(owner_engine, tenant, "pmo.links.rejected")
    assert event.data == {"ids": ids, "count": 1, "reason": "Wrong"}


async def test_unlink_confirmed_by_reject(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]
) -> None:
    tenant = pmo_tenants[0]
    s = await seeded(tenant)
    link = str(s["ids"]["mail_unifier"])
    await post(client, tenant, s["project"], "/confirm", {"ids": [link]})
    detail = await client.get(
        f"/pmo/change-records/{s['record']}", headers=bearer(tenant, "viewer")
    )
    assert [x["id"] for x in detail.json()["links"]] == [link]

    response = await post(
        client, tenant, s["project"], "/reject", {"ids": [link], "reason": "Not this mail"}
    )

    assert response.json() == {"rejected": 1, "ignored": 0}
    async with tenant_session(tenant) as session:
        assert await confirmed_links(session, s["project"], "mail_unifier") == []
    detail = await client.get(
        f"/pmo/change-records/{s['record']}", headers=bearer(tenant, "viewer")
    )
    assert detail.json()["links"] == []
    again = await post(client, tenant, s["project"], "/reject", {"ids": [link], "reason": "Twice"})
    assert again.json() == {"rejected": 0, "ignored": 1}  # a rejected link stays as it was
    [row] = [r for r in await links(tenant, s["project"]) if str(r.id) == link]
    assert row.status == "rejected"


async def test_manual_link_unknown_activity_422_and_duplicate_409(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = pmo_tenants[0]
    s = await seeded(tenant)
    project = s["project"]

    unknown = await post(
        client,
        tenant,
        project,
        "",
        {
            "kind": "activity_cost_element",
            "activity_code": "Z9",
            "cost_element_id": str(s["package"]),
        },
    )
    assert unknown.status_code == 422
    assert unknown.json()["code"] == "unknown_activity"

    wrong_shape = await post(
        client, tenant, project, "", {"kind": "mail_unifier", "mail_id": str(s["mail"])}
    )
    assert (wrong_shape.status_code, wrong_shape.json()["code"]) == (422, "invalid_link")

    created = await post(
        client,
        tenant,
        project,
        "",
        {
            "kind": "activity_cost_element",
            "activity_code": "A2020",
            "cost_element_id": str(s["package"]),
        },
    )
    assert created.status_code == 201, created.text
    item = created.json()
    assert (item["status"], item["basis"], item["confidence"]) == ("confirmed", "manual", "high")
    assert item["left"]["label"] == "A2020 — Backfill"
    [event] = await audit(owner_engine, tenant, "pmo.link.created")
    assert event.target_id == item["id"]

    duplicate = await post(
        client,
        tenant,
        project,
        "",
        {
            "kind": "activity_cost_element",
            "activity_code": "A1010",  # proposed by the rules already
            "cost_element_id": str(s["element"]),
        },
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["code"] == "link_exists"
    assert duplicate.json()["existing_link_id"] == str(s["ids"]["activity_cost_element"])

    other = await seeded(tenant)  # an element of another project is not found in this one
    foreign = await post(
        client,
        tenant,
        project,
        "",
        {
            "kind": "unifier_cost_element",
            "unifier_record_id": str(s["record"]),
            "cost_element_id": str(other["package"]),
        },
    )
    assert (foreign.status_code, foreign.json()["code"]) == (422, "cost_element_not_found")


async def test_viewer_cannot_confirm(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]
) -> None:
    tenant = pmo_tenants[0]
    s = await seeded(tenant)
    ids = [str(i) for i in s["ids"].values()]

    for path, body in (
        ("/confirm", {"ids": ids}),
        ("/reject", {"ids": ids, "reason": "No"}),
        ("/propose", {}),
        ("", {"kind": "mail_unifier", "mail_id": ids[0], "unifier_record_id": ids[1]}),
    ):
        response = await post(client, tenant, s["project"], path, body, role="viewer")
        assert response.status_code == 403, path
    assert {r.status for r in await links(tenant, s["project"])} == {"proposed"}
    contracts_manager = await post(client, tenant, s["project"], "/confirm", {"ids": ids}, CM)
    assert contracts_manager.json() == {"confirmed": 3, "ignored": 0}


async def test_tenant_isolation(client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]) -> None:
    tenant_a, tenant_b = pmo_tenants
    a = await seeded(tenant_a)
    b_project = await seed_project(tenant_b)
    ids = [str(i) for i in a["ids"].values()]

    seen = await client.get(f"/projects/{a['project']}/pmo/links", headers=bearer(tenant_b, PU))
    assert (seen.status_code, seen.json()["code"]) == (404, "project_not_found")
    blocked = await post(client, tenant_b, a["project"], "/confirm", {"ids": ids})
    assert blocked.status_code == 404
    # through B's own project, A's ids are simply not there
    ignored = await post(client, tenant_b, b_project, "/confirm", {"ids": ids})
    assert ignored.json() == {"confirmed": 0, "ignored": 3}
    rejected = await post(client, tenant_b, b_project, "/reject", {"ids": ids, "reason": "x"})
    assert rejected.json() == {"rejected": 0, "ignored": 3}
    manual = await post(
        client,
        tenant_b,
        b_project,
        "",
        {
            "kind": "mail_unifier",
            "mail_id": str(a["mail"]),
            "unifier_record_id": str(a["record"]),
        },
    )
    assert (manual.status_code, manual.json()["code"]) == (422, "mail_not_found")
    assert {r.status for r in await links(tenant_a, a["project"])} == {"proposed"}
    async with tenant_session(tenant_b) as session:
        assert (await session.execute(text("select count(*) from pmo_links"))).scalar_one() == 0


async def decisions(tenant: uuid.UUID, project: uuid.UUID) -> list[Any]:
    async with tenant_session(tenant) as session:
        found = await session.execute(
            text(
                "select id, status, reject_reason, decided_by, decided_at from pmo_links "
                "where project_id = :p"
            ),
            {"p": project},
        )
        return list(found.all())


async def test_an_unlinked_pair_can_be_linked_again_by_hand(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = pmo_tenants[0]
    s = await seeded(tenant)
    project = s["project"]
    link = s["ids"]["activity_cost_element"]  # A1010 -> Earthworks, proposed by the rules
    await post(client, tenant, project, "/confirm", {"ids": [str(link)]})
    unlink = await post(client, tenant, project, "/reject", {"ids": [str(link)], "reason": "Oops"})
    assert unlink.json() == {"rejected": 1, "ignored": 0}
    pair = {
        "kind": "activity_cost_element",
        "activity_code": "A1010",
        "cost_element_id": str(s["element"]),
    }

    again = await post(client, tenant, project, "", pair)

    assert again.status_code == 200, again.text
    item = again.json()
    assert item["id"] == str(link)
    assert (item["status"], item["basis"], item["confidence"]) == ("confirmed", "manual", "high")
    [row] = [r for r in await decisions(tenant, project) if r.id == link]
    assert (row.status, row.reject_reason, row.decided_by) == ("confirmed", None, "user-1")
    assert row.decided_at is not None
    [event] = await audit(owner_engine, tenant, "pmo.link.relinked")
    assert event.target_id == str(project)
    assert event.data == {"ids": [str(link)], "count": 1, "via": "manual"}
    assert await audit(owner_engine, tenant, "pmo.link.created") == []
    async with tenant_session(tenant) as session:
        views = await confirmed_links(session, project, "activity_cost_element")
    assert [(v.activity_code, v.cost_element_id) for v in views] == [("A1010", s["element"])]

    twice = await post(client, tenant, project, "", pair)  # confirmed now: a duplicate
    assert (twice.status_code, twice.json()["code"]) == (409, "link_exists")
    assert twice.json()["existing_status"] == "confirmed"


async def test_rules_never_propose_a_rejected_pair_again(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]
) -> None:
    tenant = pmo_tenants[0]
    s = await seeded(tenant)
    project = s["project"]
    rejected = s["ids"]["mail_unifier"]
    await post(client, tenant, project, "/reject", {"ids": [str(rejected)], "reason": "No"})

    await propose(tenant, project)

    rows = await links(tenant, project)
    assert [(r.id, r.status) for r in rows if r.kind == "mail_unifier"] == [(rejected, "rejected")]

    await post(client, tenant, project, "/confirm", {"ids": [str(rejected)]})
    await propose(tenant, project)  # linked again: still one link, now confirmed
    rows = await links(tenant, project)
    assert [(r.id, r.status) for r in rows if r.kind == "mail_unifier"] == [(rejected, "confirmed")]


async def test_a_viewer_cannot_link_again(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]
) -> None:
    tenant = pmo_tenants[0]
    s = await seeded(tenant)
    link = str(s["ids"]["mail_unifier"])
    await post(client, tenant, s["project"], "/reject", {"ids": [link], "reason": "No"})

    response = await post(client, tenant, s["project"], "/confirm", {"ids": [link]}, "viewer")

    assert response.status_code == 403
    [row] = [r for r in await links(tenant, s["project"]) if str(r.id) == link]
    assert row.status == "rejected"
