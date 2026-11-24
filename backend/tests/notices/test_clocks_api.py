"""Clocks API: confirm an event, act on a clock, and the Deadlines list."""

import uuid
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.documents.storage import ObjectStore
from app.notices import clocks
from app.notices.calendar import Period, WorkCalendar, compute_due
from tests.jwt_helpers import make_token
from tests.notices.conftest import (
    SeededContract,
    add_event,
    add_register,
    chain_duties,
    seed_contract,
)

pytestmark = pytest.mark.usefixtures("oidc_patched", "register_tenants")

RIYADH = ZoneInfo("Asia/Riyadh")
NOW = datetime(2027, 3, 4, 9, tzinfo=RIYADH)


@pytest.fixture(autouse=True)
def fixed_now(monkeypatch: pytest.MonkeyPatch) -> list[datetime]:
    times = [NOW]
    monkeypatch.setattr(clocks, "now", lambda: times[-1])
    return times


def auth(tenant: uuid.UUID, *roles: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {make_token(tenant, list(roles))}"}


async def chained(
    owner_engine: AsyncEngine, store: ObjectStore, tenant: uuid.UUID
) -> tuple[SeededContract, uuid.UUID, uuid.UUID]:
    seeded = await seed_contract(owner_engine, store, tenant)
    notice, claim = await add_register(
        owner_engine,
        seeded,
        [("20.2.1", "notice_to_send", "confirmed"), ("20.2.4", "claim", "confirmed")],
    )
    await chain_duties(owner_engine, notice, claim)
    return seeded, notice, claim


async def confirm(
    client: httpx.AsyncClient, tenant: uuid.UUID, event_id: uuid.UUID, **body: Any
) -> httpx.Response:
    return await client.post(
        f"/events/{event_id}/confirm",
        headers=auth(tenant, "contracts_manager"),
        json={"owner_user_id": "kc-owner-1", **body},
    )


async def audit_rows(owner_engine: AsyncEngine, tenant: uuid.UUID) -> list[Any]:
    async with owner_engine.connect() as conn:
        return list(
            await conn.execute(
                text(
                    "select action, actor_id, target_type, target_id, data from audit_events "
                    "where tenant_id = :t and (action like 'clock.%' or action like 'event.%') "
                    "order by id"
                ),
                {"t": tenant},
            )
        )


async def test_event_without_date_needs_start_date(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = register_tenants[0]
    seeded, notice, _ = await chained(owner_engine, store, tenant)
    event_id = await add_event(owner_engine, seeded, notice, None)

    r = await confirm(client, tenant, event_id)
    assert (r.status_code, r.json()["code"]) == (422, "start_date_required")

    for bad in ({"owner_user_id": ""}, {"owner_user_id": "   "}):
        r = await confirm(client, tenant, event_id, start_date="2027-03-03", **bad)
        assert r.status_code == 422, bad

    r = await confirm(client, tenant, event_id, start_date="2027-03-03")
    assert r.status_code == 201, r.text
    clock = r.json()
    assert (clock["status"], clock["start_date"], clock["due_date"]) == (
        "running",
        "2027-03-03",
        "2027-03-31",
    )
    assert clock["event_id"] == str(event_id)
    assert clock["explanation_en"].startswith("Event 3 Mar 2027 (")
    assert "+ 28 calendar days = 31 Mar 2027 (" in clock["explanation_en"]
    assert [s["step"] for s in clock["steps"]] == ["d14", "d7", "d3", "d1", "overdue"]


async def test_confirm_with_picked_duty(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = register_tenants[0]
    seeded, notice, _ = await chained(owner_engine, store, tenant)
    event_id = await add_event(owner_engine, seeded, None, date(2027, 3, 3))

    r = await confirm(client, tenant, event_id)
    assert (r.status_code, r.json()["code"]) == (422, "duty_required")
    r = await confirm(client, tenant, event_id, duty_id=str(uuid.uuid4()))
    assert (r.status_code, r.json()["code"]) == (422, "invalid_duty")
    r = await confirm(client, tenant, event_id, duty_id=str(notice))
    assert r.status_code == 201, r.text
    assert (r.json()["duty_id"], r.json()["clause_ref"]) == (str(notice), "20.2.1")

    again = await confirm(client, tenant, event_id, duty_id=str(notice))
    assert (again.status_code, again.json()["code"]) == (409, "already_decided")
    missing = await confirm(client, tenant, uuid.uuid4())
    assert missing.status_code == 404
    other_tenant = await client.post(
        f"/events/{event_id}/confirm",
        headers=auth(register_tenants[1], "contracts_manager"),
        json={"owner_user_id": "kc"},
    )
    assert other_tenant.status_code == 404


async def test_deadlines_sorted_with_urgency_and_dual_dates(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
    fixed_now: list[datetime],
) -> None:
    tenant = register_tenants[0]
    seeded, notice, _ = await chained(owner_engine, store, tenant)
    ids: dict[str, str] = {}
    # Event days + 28 calendar days: due 31 Mar, 10 Mar, 12 Mar (a Friday), 1 Mar.
    for name, day in (
        ("later", date(2027, 3, 3)),
        ("le7", date(2027, 2, 10)),
        ("le14", date(2027, 2, 12)),
        ("overdue", date(2027, 2, 1)),
        ("withdrawn", date(2027, 2, 20)),
    ):
        event_id = await add_event(owner_engine, seeded, notice, day)
        r = await confirm(client, tenant, event_id)
        assert r.status_code == 201, r.text
        ids[name] = r.json()["id"]
    cm = auth(tenant, "contracts_manager")
    r = await client.post(
        f"/clocks/{ids['withdrawn']}/withdraw", headers=cm, json={"reason": "No."}
    )
    assert r.status_code == 200, r.text
    r = await client.post(
        f"/clocks/{ids['later']}/sent",
        headers=cm,
        json={
            "sent_on": "2027-03-04",
            "signed_copy_document_id": str(seeded.documents["general_conditions"]),
        },
    )
    assert r.status_code == 200, r.text
    [follow_on] = r.json()["follow_ons"]  # due 4 Mar + 84 days = 27 May
    other_seeded, other_notice, _ = await chained(owner_engine, store, register_tenants[1])
    other_event = await add_event(owner_engine, other_seeded, other_notice, date(2027, 3, 3))
    assert (await confirm(client, register_tenants[1], other_event)).status_code == 201

    r = await client.get("/deadlines", headers=auth(tenant, "viewer"))

    assert r.status_code == 200, r.text
    items = r.json()
    assert [i["id"] for i in items] == [ids["overdue"], ids["le7"], ids["le14"], follow_on["id"]]
    assert [(i["status"], i["days_left"], i["urgency"]) for i in items] == [
        ("running", -3, "overdue"),
        ("running", 6, "le7"),
        ("running", 8, "le14"),
        ("proposed", 84, "later"),
    ]
    le14 = items[2]
    assert le14["due_date"] == "2027-03-12"
    assert le14["falls_on_non_working_day"] is True
    assert items[1]["falls_on_non_working_day"] is False
    assert le14["due_dual_en"].startswith("12 Mar 2027 (")
    assert "هـ" in le14["due_dual_ar"]
    assert le14["explanation_en"].startswith("Event 12 Feb 2027 (")
    assert le14["explanation_en"].endswith(le14["due_dual_en"])
    assert le14["explanation_ar"].startswith("الحدث ")
    assert (le14["clause_ref"], le14["title"], le14["owner_user_id"]) == (
        "20.2.1",
        "Duty 20.2.1",
        "kc-owner-1",
    )
    assert items[3]["clause_ref"] == "20.2.4"
    assert items[3]["parent_clock_id"] == ids["later"]

    # Days are counted in tenant time: 22:30 UTC on 4 March is already 5 March in Riyadh.
    fixed_now.append(datetime(2027, 3, 4, 22, 30, tzinfo=UTC))
    r = await client.get("/deadlines", headers=auth(tenant, "viewer"))
    assert [i["days_left"] for i in r.json()] == [-4, 5, 7, 83]
    assert [i["urgency"] for i in r.json()] == ["overdue", "le7", "le7", "later"]


async def test_every_clock_action_audited(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = register_tenants[0]
    seeded, notice, _ = await chained(owner_engine, store, tenant)
    event_id = await add_event(owner_engine, seeded, notice, date(2027, 3, 3))
    cm = auth(tenant, "contracts_manager")

    clock_id = (await confirm(client, tenant, event_id)).json()["id"]
    r = await client.patch(
        f"/clocks/{clock_id}/start",
        headers=cm,
        json={"start_date": "2027-03-02", "reason": "Letter dated 2 March."},
    )
    assert (r.status_code, r.json()["due_date"]) == (200, "2027-03-30"), r.text
    r = await client.post(f"/clocks/{clock_id}/withdraw", headers=cm, json={"reason": "Mistake."})
    assert r.status_code == 200, r.text
    r = await client.post(f"/clocks/{clock_id}/reopen", headers=cm)
    assert (r.status_code, r.json()["status"]) == (200, "running"), r.text
    r = await client.post(
        f"/clocks/{clock_id}/sent",
        headers=cm,
        json={
            "sent_on": "2027-03-04",
            "signed_copy_document_id": str(seeded.documents["general_conditions"]),
        },
    )
    assert r.status_code == 200, r.text
    assert r.json()["clock"]["status"] == "sent"
    follow_on_id = r.json()["follow_ons"][0]["id"]
    r = await client.post(f"/clocks/{follow_on_id}/confirm", headers=cm)
    assert (r.status_code, r.json()["status"]) == (200, "running"), r.text
    assert r.json()["owner_user_id"] == "kc-owner-1"  # kept from the parent clock

    rows = await audit_rows(owner_engine, tenant)
    assert [(row.action, row.target_id) for row in rows] == [
        ("event.confirmed", str(event_id)),
        ("clock.started", clock_id),
        ("clock.start_edited", clock_id),
        ("clock.withdrawn", clock_id),
        ("clock.reopened", clock_id),
        ("clock.sent", clock_id),
        ("clock.follow_on_proposed", follow_on_id),
        ("clock.confirmed", follow_on_id),
    ]
    assert {row.actor_id for row in rows} == {"user-123"}
    edited = rows[2].data
    assert (edited["old_start_date"], edited["start_date"], edited["reason"]) == (
        "2027-03-03",
        "2027-03-02",
        "Letter dated 2 March.",
    )
    assert rows[3].data["reason"] == "Mistake."

    detail = await client.get(f"/clocks/{clock_id}", headers=auth(tenant, "viewer"))
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert [h["action"] for h in body["history"]] == [
        "clock.started",
        "clock.start_edited",
        "clock.withdrawn",
        "clock.reopened",
        "clock.sent",
    ]
    assert all(h["actor_id"] == "user-123" and h["at"] for h in body["history"])
    generations = {s["generation"] for s in body["steps"]}
    assert generations == {1, 2, 3}
    assert all(s["status"] in ("cancelled", "skipped", "sent") for s in body["steps"])
    assert body["sent_on"] == "2027-03-04"


async def test_illegal_transitions_are_refused(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = register_tenants[0]
    seeded, notice, _ = await chained(owner_engine, store, tenant)
    event_id = await add_event(owner_engine, seeded, notice, date(2027, 3, 3))
    cm = auth(tenant, "contracts_manager")
    clock_id = (await confirm(client, tenant, event_id)).json()["id"]

    r = await client.post(f"/clocks/{clock_id}/reopen", headers=cm)
    assert (r.status_code, r.json()["code"]) == (409, "invalid_state")
    r = await client.post(f"/clocks/{clock_id}/confirm", headers=cm)
    assert (r.status_code, r.json()["code"]) == (409, "invalid_state")
    for body in ({}, {"reason": " "}):
        r = await client.post(f"/clocks/{clock_id}/withdraw", headers=cm, json=body)
        assert r.status_code == 422, body
    r = await client.post(
        f"/clocks/{clock_id}/sent",
        headers=cm,
        json={"sent_on": "2027-03-04", "signed_copy_document_id": str(uuid.uuid4())},
    )
    assert (r.status_code, r.json()["code"]) == (422, "invalid_document")
    r = await client.post(
        f"/clocks/{clock_id}/sent",
        headers=cm,
        json={
            "sent_on": "2027-03-05",  # tomorrow in tenant time
            "signed_copy_document_id": str(seeded.documents["general_conditions"]),
        },
    )
    assert (r.status_code, r.json()["code"]) == (422, "sent_in_future")
    r = await client.patch(
        f"/clocks/{clock_id}/start", headers=cm, json={"start_date": "2027-03-03", "reason": ""}
    )
    assert r.status_code == 422

    r = await client.post(f"/clocks/{clock_id}/withdraw", headers=cm, json={"reason": "No."})
    assert r.status_code == 200
    for method, path, body in (
        ("post", "withdraw", {"reason": "Again."}),
        ("patch", "start", {"start_date": "2027-03-01", "reason": "x"}),
        (
            "post",
            "sent",
            {
                "sent_on": "2027-03-04",
                "signed_copy_document_id": str(seeded.documents["general_conditions"]),
            },
        ),
    ):
        r = await client.request(method, f"/clocks/{clock_id}/{path}", headers=cm, json=body)
        assert (r.status_code, r.json()["code"]) == (409, "invalid_state"), path

    other = await client.get(f"/clocks/{clock_id}", headers=auth(register_tenants[1], "viewer"))
    assert other.status_code == 404
    other = await client.post(
        f"/clocks/{clock_id}/reopen", headers=auth(register_tenants[1], "contracts_manager")
    )
    assert other.status_code == 404


async def test_viewer_cannot_confirm(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = register_tenants[0]
    seeded, notice, _ = await chained(owner_engine, store, tenant)
    event_id = await add_event(owner_engine, seeded, notice, date(2027, 3, 3))
    clock_id = uuid.uuid4()
    for role in ("viewer", "project_user"):
        headers = auth(tenant, role)
        for method, path, body in (
            ("post", f"/events/{event_id}/confirm", {"owner_user_id": "kc"}),
            ("patch", f"/clocks/{clock_id}/start", {"start_date": "2027-03-01", "reason": "x"}),
            ("post", f"/clocks/{clock_id}/sent", {}),
            ("post", f"/clocks/{clock_id}/confirm", None),
            ("post", f"/clocks/{clock_id}/withdraw", {"reason": "x"}),
            ("post", f"/clocks/{clock_id}/reopen", None),
        ):
            r = await client.request(method, path, headers=headers, json=body)
            assert (r.status_code, r.json()["code"]) == (403, "forbidden"), (role, path)
    async with owner_engine.connect() as conn:
        count = (
            await conn.execute(
                text("select count(*) from clocks where tenant_id = :t"), {"t": tenant}
            )
        ).scalar_one()
    assert count == 0

    for role in ("viewer", "project_user"):
        r = await client.get("/deadlines", headers=auth(tenant, role))
        assert (r.status_code, r.json()) == (200, [])


async def test_settings_change_never_recomputes_existing_clocks(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    """A weekend or holiday change applies to new calculations only: an existing clock keeps
    its stored due date, calculation, flag and schedule."""
    tenant = register_tenants[0]
    seeded, notice, _ = await chained(owner_engine, store, tenant)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "update notice_duties set period_value = 20, period_unit = 'working_days' "
                "where id = :id"
            ),
            {"id": notice},
        )
    event_id = await add_event(owner_engine, seeded, notice, date(2027, 3, 3))
    r = await confirm(client, tenant, event_id)
    assert r.status_code == 201, r.text
    clock_id = r.json()["id"]
    keys = ("due_date", "explanation_en", "explanation_ar", "falls_on_non_working_day")
    before = {k: r.json()[k] for k in keys}
    steps_before = r.json()["steps"]
    assert "+ 20 working days = " in before["explanation_en"]

    # The admin makes the weekend Sunday-Monday (0 = Sunday) and the due day a holiday.
    admin = auth(tenant, "admin")
    put = await client.put(
        "/settings", headers=admin, json={"timezone": "Asia/Riyadh", "weekend": [0, 1]}
    )
    assert put.status_code == 200, put.text
    holiday = await client.put(
        f"/settings/holidays/{before['due_date']}", headers=admin, json={"name": "Holiday"}
    )
    assert holiday.status_code == 200, holiday.text
    changed = WorkCalendar(
        weekend=frozenset({7, 1}), holidays=frozenset({date.fromisoformat(before["due_date"])})
    )
    recomputed = compute_due(date(2027, 3, 3), Period(20, "working_days"), changed)
    assert recomputed.explanation_en != before["explanation_en"]  # the change would show

    detail = await client.get(f"/clocks/{clock_id}", headers=auth(tenant, "viewer"))
    [listed] = (await client.get("/deadlines", headers=auth(tenant, "viewer"))).json()
    for shown in (detail.json(), listed):
        assert {k: shown[k] for k in keys} == before
    assert detail.json()["steps"] == steps_before

    # A clock started after the change uses the new calendar.
    second = await add_event(owner_engine, seeded, notice, date(2027, 3, 3))
    r = await confirm(client, tenant, second)
    assert r.status_code == 201, r.text
    assert r.json()["due_date"] == recomputed.due.isoformat()
    assert r.json()["explanation_en"] == recomputed.explanation_en


async def test_failed_reminder_is_surfaced_with_reason_codes(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    """A step that gave up shows on Deadlines and on the clock (R26); reasons carry codes."""
    tenant = register_tenants[0]
    seeded, notice, _ = await chained(owner_engine, store, tenant)
    event_id = await add_event(owner_engine, seeded, notice, date(2027, 3, 3))
    r = await confirm(client, tenant, event_id)
    assert r.status_code == 201, r.text
    clock = r.json()
    assert clock["failed_reminders"] == 0
    assert clock["start_reason"] == "Event date"  # the text stays, the code is added
    assert clock["start_reason_code"] == {
        "code": "event_date",
        "attempt": None,
        "count": None,
        "clause_ref": None,
    }
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "update reminder_steps set status = 'failed', attempts = 5, "
                "reason = 'email send failed (SMTPDataError); gave up after 5 attempts' "
                "where clock_id = :c and step = 'd14'"
            ),
            {"c": clock["id"]},
        )

    [listed] = (await client.get("/deadlines", headers=auth(tenant, "viewer"))).json()
    assert (listed["id"], listed["failed_reminders"]) == (clock["id"], 1)
    detail = (await client.get(f"/clocks/{clock['id']}", headers=auth(tenant, "viewer"))).json()
    assert detail["failed_reminders"] == 1
    d14 = next(s for s in detail["steps"] if s["step"] == "d14")
    assert d14["reason"] == "email send failed (SMTPDataError); gave up after 5 attempts"
    assert [c["code"] for c in d14["reason_codes"]] == ["send_failed", "gave_up"]
    assert d14["reason_codes"][1]["count"] == 5
    assert all(s["reason_codes"] is None for s in detail["steps"] if s["step"] != "d14")

    # Withdrawing the clock leaves the failed step failed, so the clock page still warns.
    r = await client.post(
        f"/clocks/{clock['id']}/withdraw",
        headers=auth(tenant, "contracts_manager"),
        json={"reason": "Settled."},
    )
    assert (r.status_code, r.json()["failed_reminders"]) == (200, 1)
