"""Deadline clocks: started by confirming an event, edited, sent, followed on, withdrawn."""

import uuid
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import tenant_session
from app.documents.storage import ObjectStore
from app.notices import clocks, letters
from app.notices.clocks import ClockError
from tests.notices.conftest import (
    SeededContract,
    add_event,
    add_register,
    chain_duties,
    make_user,
    owners,
    seed_contract,
    seed_letter,
)

pytestmark = pytest.mark.usefixtures("register_tenants")

RIYADH = ZoneInfo("Asia/Riyadh")
NOW = datetime(2027, 3, 4, 9, tzinfo=RIYADH)
EVENT_DAY = date(2027, 3, 3)  # + 28 calendar days = 31 Mar 2027


@pytest.fixture(autouse=True)
def fixed_now(monkeypatch: pytest.MonkeyPatch) -> list[datetime]:
    """``clocks.now`` returns the last value of the list; tests move time by appending."""
    times = [NOW]
    monkeypatch.setattr(clocks, "now", lambda: times[-1])
    return times


async def contract_with_chain(
    owner_engine: AsyncEngine, store: ObjectStore, tenant: uuid.UUID
) -> tuple[SeededContract, uuid.UUID, uuid.UUID]:
    """A contract whose 20.2.1 notice (28 days) is followed on by the 20.2.4 claim (84 days)."""
    seeded = await seed_contract(owner_engine, store, tenant)
    notice, claim = await add_register(
        owner_engine,
        seeded,
        [("20.2.1", "notice_to_send", "confirmed"), ("20.2.4", "claim", "confirmed")],
    )
    await chain_duties(owner_engine, notice, claim)
    return seeded, notice, claim


async def steps_of(owner_engine: AsyncEngine, clock_id: uuid.UUID) -> list[Any]:
    async with owner_engine.connect() as conn:
        return list(
            await conn.execute(
                text(
                    "select generation, step, send_at, status, reason from reminder_steps "
                    "where clock_id = :c order by generation, send_at, step"
                ),
                {"c": clock_id},
            )
        )


async def started(
    owner_engine: AsyncEngine, store: ObjectStore, tenant: uuid.UUID
) -> tuple[SeededContract, uuid.UUID, uuid.UUID, uuid.UUID]:
    seeded, notice, claim = await contract_with_chain(owner_engine, store, tenant)
    event_id = await add_event(owner_engine, seeded, notice, EVENT_DAY)
    async with tenant_session(tenant) as session:
        clock = await clocks.confirm_event(
            session,
            make_user(tenant),
            event_id,
            start_date=None,
            owner_user_id="kc-owner-1",
            directory=owners(tenant),
        )
    return seeded, notice, claim, clock.id


async def test_confirm_event_creates_running_clock_and_steps(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = register_tenants[0]
    seeded, notice, _ = await contract_with_chain(owner_engine, store, tenant)
    event_id = await add_event(owner_engine, seeded, notice, EVENT_DAY)

    async with tenant_session(tenant) as session:
        clock = await clocks.confirm_event(
            session,
            make_user(tenant),
            event_id,
            start_date=None,
            owner_user_id="  kc-owner-1  ",
            directory=owners(tenant),
        )

    assert clock.status == "running"
    assert (clock.start_date, clock.due_date) == (EVENT_DAY, date(2027, 3, 31))
    assert (clock.duty_id, clock.event_id, clock.parent_clock_id) == (notice, event_id, None)
    assert (clock.owner_user_id, clock.created_by) == ("kc-owner-1", "user-1")
    rows = await steps_of(owner_engine, clock.id)
    assert [(r.generation, r.step, r.status) for r in rows] == [
        (1, "d14", "pending"),
        (1, "d7", "pending"),
        (1, "d3", "pending"),
        (1, "d1", "pending"),
        (1, "overdue", "pending"),
    ]
    assert rows[0].send_at == datetime(2027, 3, 17, 8, tzinfo=RIYADH)
    async with owner_engine.connect() as conn:
        event = (
            await conn.execute(
                text("select status, decided_by, decided_at from possible_events where id = :e"),
                {"e": event_id},
            )
        ).one()
    assert (event.status, event.decided_by) == ("confirmed", "user-1")
    assert event.decided_at is not None

    # An event is confirmed once.
    async with tenant_session(tenant) as session:
        with pytest.raises(ClockError) as exc:
            await clocks.confirm_event(
                session,
                make_user(tenant),
                event_id,
                start_date=None,
                owner_user_id="kc-owner-1",
                directory=owners(tenant),
            )
    assert (exc.value.status_code, exc.value.code) == (409, "already_decided")


async def test_confirm_late_clock_skips_passed_steps(
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
    fixed_now: list[datetime],
) -> None:
    tenant = register_tenants[0]
    seeded, notice, _ = await contract_with_chain(owner_engine, store, tenant)
    event_id = await add_event(owner_engine, seeded, notice, EVENT_DAY)
    fixed_now.append(datetime(2027, 3, 29, 10, tzinfo=RIYADH))  # 2 days left

    async with tenant_session(tenant) as session:
        clock = await clocks.confirm_event(
            session,
            make_user(tenant),
            event_id,
            start_date=None,
            owner_user_id="kc-owner-1",
            directory=owners(tenant),
        )

    rows = await steps_of(owner_engine, clock.id)
    assert {r.step: (r.status, r.reason) for r in rows} == {
        "d14": ("skipped", "clock started after this step"),
        "d7": ("skipped", "clock started after this step"),
        "d3": ("skipped", "clock started after this step"),
        "d1": ("pending", None),
        "new_deadline": ("pending", None),
        "overdue": ("pending", None),
    }
    [new] = [r for r in rows if r.step == "new_deadline"]
    assert new.send_at == fixed_now[-1]


async def test_event_duty_rules(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    """An event without a duty needs one picked: a confirmed duty of the latest version."""
    tenant = register_tenants[0]
    user = make_user(tenant)
    seeded, old_notice, _ = await contract_with_chain(owner_engine, store, tenant)
    [proposed] = await add_register(
        owner_engine, seeded, [("4.1", "notice_to_send", "proposed")], version=2
    )
    stale_event = await add_event(owner_engine, seeded, old_notice, EVENT_DAY)
    [new_notice] = await add_register(
        owner_engine, seeded, [("20.2.1", "notice_to_send", "confirmed")], version=3
    )
    no_duty = await add_event(owner_engine, seeded, None, EVENT_DAY)

    async def confirm(event_id: uuid.UUID, duty_id: uuid.UUID | None) -> Any:
        async with tenant_session(tenant) as session:
            return await clocks.confirm_event(
                session,
                user,
                event_id,
                start_date=None,
                owner_user_id="kc",
                directory=owners(tenant),
                duty_id=duty_id,
            )

    for event_id, duty_id, expected in (
        (no_duty, None, (422, "duty_required")),
        (no_duty, proposed, (422, "invalid_duty")),
        (no_duty, uuid.uuid4(), (422, "invalid_duty")),
        (no_duty, old_notice, (409, "stale_duty")),
        (stale_event, None, (409, "stale_duty")),
    ):
        with pytest.raises(ClockError) as exc:
            await confirm(event_id, duty_id)
        assert (exc.value.status_code, exc.value.code) == expected, (event_id, duty_id)

    clock = await confirm(no_duty, new_notice)
    assert clock.duty_id == new_notice
    async with owner_engine.connect() as conn:
        duty = (
            await conn.execute(
                text("select duty_id from possible_events where id = :e"), {"e": no_duty}
            )
        ).scalar_one()
    assert duty == new_notice  # the event records the duty the person picked


async def test_edit_start_cancels_unsent_and_keeps_sent(
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
    fixed_now: list[datetime],
) -> None:
    tenant = register_tenants[0]
    _, _, _, clock_id = await started(owner_engine, store, tenant)
    # The worker sent the 14-day reminder on 17 March.
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "update reminder_steps set status = 'sent', sent_at = send_at "
                "where clock_id = :c and step = 'd14'"
            ),
            {"c": clock_id},
        )
    fixed_now.append(datetime(2027, 3, 20, 9, tzinfo=RIYADH))

    async with tenant_session(tenant) as session:
        clock = await clocks.edit_start(
            session, make_user(tenant), clock_id, date(2027, 3, 10), "  Letter dated 10 March.  "
        )

    assert (clock.start_date, clock.due_date) == (date(2027, 3, 10), date(2027, 4, 7))
    assert clock.start_reason == "Letter dated 10 March."
    rows = await steps_of(owner_engine, clock_id)
    assert [(r.generation, r.step, r.status, r.reason) for r in rows] == [
        (1, "d14", "sent", None),
        (1, "d7", "cancelled", "start date changed"),
        (1, "d3", "cancelled", "start date changed"),
        (1, "d1", "cancelled", "start date changed"),
        (1, "overdue", "cancelled", "start date changed"),
        # The 14-day reminder already went out; it is not sent again.
        (2, "d7", "pending", None),
        (2, "d3", "pending", None),
        (2, "d1", "pending", None),
        (2, "overdue", "pending", None),
    ]
    assert rows[5].send_at == datetime(2027, 3, 31, 8, tzinfo=RIYADH)

    for bad in ("", "   "):
        async with tenant_session(tenant) as session:
            with pytest.raises(ClockError) as exc:
                await clocks.edit_start(session, make_user(tenant), clock_id, date(2027, 3, 9), bad)
        assert (exc.value.status_code, exc.value.code) == (422, "reason_required")


async def _start_with_d14_sent(
    owner_engine: AsyncEngine, store: ObjectStore, tenant: uuid.UUID
) -> uuid.UUID:
    """A clock due 31 Mar 2027 whose 14-day reminder (17 March) has gone out."""
    _, _, _, clock_id = await started(owner_engine, store, tenant)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "update reminder_steps set status = 'sent', sent_at = send_at "
                "where clock_id = :c and step = 'd14'"
            ),
            {"c": clock_id},
        )
    return clock_id


async def test_edit_start_skips_passed_steps_with_one_new_deadline(
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
    fixed_now: list[datetime],
) -> None:
    tenant = register_tenants[0]
    clock_id = await _start_with_d14_sent(owner_engine, store, tenant)
    fixed_now.append(datetime(2027, 3, 22, 9, tzinfo=RIYADH))

    async with tenant_session(tenant) as session:  # due moves to 28 Mar; d7 was 21 Mar
        clock = await clocks.edit_start(
            session, make_user(tenant), clock_id, date(2027, 2, 28), "Earlier letter found."
        )

    assert clock.due_date == date(2027, 3, 28)
    fresh = [r for r in await steps_of(owner_engine, clock_id) if r.generation == 2]
    assert [(r.step, r.status, r.reason) for r in fresh] == [
        ("d7", "skipped", "clock started after this step"),
        ("new_deadline", "pending", None),
        ("d3", "pending", None),
        ("d1", "pending", None),
        ("overdue", "pending", None),
    ]
    assert [r.send_at for r in fresh if r.step == "new_deadline"] == [fixed_now[-1]]


async def test_edit_start_past_only_sent_steps_adds_no_new_deadline(
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
    fixed_now: list[datetime],
) -> None:
    tenant = register_tenants[0]
    clock_id = await _start_with_d14_sent(owner_engine, store, tenant)
    fixed_now.append(datetime(2027, 3, 20, 9, tzinfo=RIYADH))

    async with tenant_session(tenant) as session:  # due moves to 2 Apr; only d14 is past
        clock = await clocks.edit_start(
            session, make_user(tenant), clock_id, date(2027, 3, 5), "Letter dated 5 March."
        )

    assert clock.due_date == date(2027, 4, 2)
    fresh = [r for r in await steps_of(owner_engine, clock_id) if r.generation == 2]
    # The past d14 was already sent: it is not planned again, so nothing is skipped and no
    # new-deadline email goes out.
    assert [(r.step, r.status) for r in fresh] == [
        ("d7", "pending"),
        ("d3", "pending"),
        ("d1", "pending"),
        ("overdue", "pending"),
    ]


async def test_mark_sent_proposes_follow_on_84_day_claim(
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
    fixed_now: list[datetime],
) -> None:
    tenant = register_tenants[0]
    seeded, _, claim, clock_id = await started(owner_engine, store, tenant)
    fixed_now.append(datetime(2027, 3, 20, 15, tzinfo=RIYADH))
    signed = seeded.documents["particular_conditions"]  # a document of the project

    async with tenant_session(tenant) as session:
        follow_ons = await clocks.mark_sent(
            session, make_user(tenant), clock_id, date(2027, 3, 20), signed
        )

    [follow_on] = follow_ons
    assert follow_on.status == "proposed"
    assert (follow_on.duty_id, follow_on.parent_clock_id) == (claim, clock_id)
    assert follow_on.event_id is None
    assert (follow_on.start_date, follow_on.due_date) == (date(2027, 3, 20), date(2027, 6, 12))
    assert follow_on.owner_user_id == "kc-owner-1"
    assert await steps_of(owner_engine, follow_on.id) == []  # no reminders until confirmed

    async with owner_engine.connect() as conn:
        parent = (
            await conn.execute(text("select * from clocks where id = :c"), {"c": clock_id})
        ).one()
    assert (parent.status, parent.sent_on, parent.signed_copy_document_id) == (
        "sent",
        date(2027, 3, 20),
        signed,
    )
    assert {(r.status, r.reason) for r in await steps_of(owner_engine, clock_id)} == {
        ("cancelled", "notice sent")
    }

    # Marking it sent again is refused; no second follow-on appears.
    async with tenant_session(tenant) as session:
        with pytest.raises(ClockError) as exc:
            await clocks.mark_sent(session, make_user(tenant), clock_id, date(2027, 3, 20), signed)
    assert (exc.value.status_code, exc.value.code) == (409, "invalid_state")
    async with owner_engine.connect() as conn:
        count = (
            await conn.execute(
                text("select count(*) from clocks where parent_clock_id = :c"), {"c": clock_id}
            )
        ).scalar_one()
    assert count == 1


async def test_signed_copy_must_be_a_document_of_the_project(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = register_tenants[0]
    seeded, _, _, clock_id = await started(owner_engine, store, tenant)
    elsewhere = await seed_contract(owner_engine, store, tenant)  # another project
    other_tenant = await seed_contract(owner_engine, store, register_tenants[1])
    for document_id in (
        elsewhere.documents["general_conditions"],
        other_tenant.documents["general_conditions"],
        uuid.uuid4(),
    ):
        async with tenant_session(tenant) as session:
            with pytest.raises(ClockError) as exc:
                await clocks.mark_sent(
                    session, make_user(tenant), clock_id, date(2027, 3, 4), document_id
                )
        assert (exc.value.status_code, exc.value.code) == (422, "invalid_document")

    # A letter filed in the project is accepted as the signed copy.
    _, letter_doc = await seed_letter(owner_engine, store, seeded)
    async with tenant_session(tenant) as session:
        await clocks.mark_sent(session, make_user(tenant), clock_id, date(2027, 3, 4), letter_doc)


async def test_follow_on_not_running_until_confirmed(
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
    fixed_now: list[datetime],
) -> None:
    tenant = register_tenants[0]
    seeded, _, _, clock_id = await started(owner_engine, store, tenant)
    fixed_now.append(datetime(2027, 3, 20, 15, tzinfo=RIYADH))
    async with tenant_session(tenant) as session:
        [follow_on] = await clocks.mark_sent(
            session,
            make_user(tenant),
            clock_id,
            date(2027, 3, 20),
            seeded.documents["general_conditions"],
        )
    assert follow_on.status == "proposed"
    # A proposed follow-on cannot be sent, nor reopened.
    for action in (
        lambda s: clocks.mark_sent(
            s,
            make_user(tenant),
            follow_on.id,
            date(2027, 3, 21),
            seeded.documents["general_conditions"],
        ),
        lambda s: clocks.reopen(s, make_user(tenant), follow_on.id),
    ):
        async with tenant_session(tenant) as session:
            with pytest.raises(ClockError) as exc:
                await action(session)
        assert (exc.value.status_code, exc.value.code) == (409, "invalid_state")

    fixed_now.append(datetime(2027, 3, 22, 9, tzinfo=RIYADH))
    async with tenant_session(tenant) as session:
        confirmed = await clocks.confirm_proposed(
            session, make_user(tenant), follow_on.id, "kc-claims-lead", directory=owners(tenant)
        )

    assert (confirmed.status, confirmed.owner_user_id) == ("running", "kc-claims-lead")
    rows = await steps_of(owner_engine, follow_on.id)
    assert [(r.generation, r.step, r.status) for r in rows] == [
        (1, "d14", "pending"),
        (1, "d7", "pending"),
        (1, "d3", "pending"),
        (1, "d1", "pending"),
        (1, "overdue", "pending"),
    ]
    async with tenant_session(tenant) as session:
        with pytest.raises(ClockError) as exc:
            await clocks.confirm_proposed(
                session, make_user(tenant), follow_on.id, None, directory=owners(tenant)
            )
    assert (exc.value.status_code, exc.value.code) == (409, "invalid_state")


async def test_withdraw_requires_reason_cancels_steps(
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
    fixed_now: list[datetime],
) -> None:
    tenant = register_tenants[0]
    _, _, _, clock_id = await started(owner_engine, store, tenant)

    for bad in ("", "  "):
        async with tenant_session(tenant) as session:
            with pytest.raises(ClockError) as exc:
                await clocks.withdraw(session, make_user(tenant), clock_id, bad)
        assert (exc.value.status_code, exc.value.code) == (422, "reason_required")

    async with tenant_session(tenant) as session:
        clock = await clocks.withdraw(
            session, make_user(tenant), clock_id, " Instruction withdrawn by the Engineer. "
        )
    assert (clock.status, clock.withdraw_reason) == (
        "withdrawn",
        "Instruction withdrawn by the Engineer.",
    )
    assert {(r.status, r.reason) for r in await steps_of(owner_engine, clock_id)} == {
        ("cancelled", "clock withdrawn")
    }

    # Reopening proposes a fresh schedule in a new generation.
    fixed_now.append(datetime(2027, 3, 26, 9, tzinfo=RIYADH))
    async with tenant_session(tenant) as session:
        reopened = await clocks.reopen(session, make_user(tenant), clock_id)
    assert (reopened.status, reopened.withdraw_reason) == ("running", None)
    fresh = [r for r in await steps_of(owner_engine, clock_id) if r.generation == 2]
    assert {r.step: r.status for r in fresh} == {
        "d14": "skipped",
        "d7": "skipped",
        "d3": "pending",
        "d1": "pending",
        "overdue": "pending",
        "new_deadline": "pending",
    }


async def test_deleting_a_letter_whose_event_has_a_clock_is_refused(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = register_tenants[0]
    seeded, notice, _ = await contract_with_chain(owner_engine, store, tenant)
    letter_id, letter_doc = await seed_letter(owner_engine, store, seeded)
    event_id = await add_event(
        owner_engine, seeded, notice, EVENT_DAY, letter_id=letter_id, letter_doc=letter_doc
    )
    async with tenant_session(tenant) as session:
        await clocks.confirm_event(
            session,
            make_user(tenant),
            event_id,
            start_date=None,
            owner_user_id="kc",
            directory=owners(tenant),
        )

    for statement in (
        "delete from letters where id = :id",
        "delete from documents where id = :doc",
        "delete from possible_events where id = :event",
        "delete from contracts where id = :contract",
    ):
        with pytest.raises(IntegrityError):
            async with owner_engine.begin() as conn:
                await conn.execute(
                    text(statement),
                    {
                        "id": letter_id,
                        "doc": letter_doc,
                        "event": event_id,
                        "contract": seeded.contract_id,
                    },
                )
    async with owner_engine.connect() as conn:
        letters = (
            await conn.execute(
                text("select count(*) from letters where id = :id"), {"id": letter_id}
            )
        ).scalar_one()
    assert letters == 1


async def test_clocks_force_row_level_security(owner_engine: AsyncEngine) -> None:
    async with owner_engine.connect() as conn:
        rows = await conn.execute(
            text(
                "select relname, relrowsecurity, relforcerowsecurity from pg_class "
                "where relname in ('clocks', 'reminder_steps') order by relname"
            )
        )
        assert [tuple(r) for r in rows] == [
            ("clocks", True, True),
            ("reminder_steps", True, True),
        ]


# --- Failed reminder history survives clock actions (ruling R26) ---------------------------

GAVE_UP = "email send failed (SMTPDataError); gave up after 5 attempts"
RETRYING = (
    "email send failed (TimeoutError) (attempt 1); will retry; "
    "an earlier attempt may have been delivered"
)
NOTE = "an earlier attempt may have been delivered"


async def _fail_d14_and_retry_d7(owner_engine: AsyncEngine, clock_id: uuid.UUID) -> None:
    """The 14-day step gave up; the 7-day step is retrying after a send that may have gone."""
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "update reminder_steps set status = 'failed', attempts = 5, reason = :r "
                "where clock_id = :c and step = 'd14'"
            ),
            {"c": clock_id, "r": GAVE_UP},
        )
        await conn.execute(
            text(
                "update reminder_steps set attempts = 1, maybe_delivered = true, reason = :r "
                "where clock_id = :c and step = 'd7'"
            ),
            {"c": clock_id, "r": RETRYING},
        )


@pytest.mark.parametrize(
    ("action", "reason"),
    [
        (
            lambda s, u, c, docs: clocks.withdraw(s, u, c, "Settled on site."),
            "clock withdrawn",
        ),
        (
            lambda s, u, c, docs: clocks.mark_sent(
                s, u, c, date(2027, 3, 4), docs["general_conditions"]
            ),
            "notice sent",
        ),
        (
            lambda s, u, c, docs: clocks.edit_start(
                s, u, c, date(2027, 3, 1), "Letter dated 1 March."
            ),
            "start date changed",
        ),
    ],
    ids=["withdraw", "mark_sent", "edit_start"],
)
async def test_clock_action_keeps_failed_step_and_maybe_delivered_note(
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
    action: Any,
    reason: str,
) -> None:
    tenant = register_tenants[0]
    seeded, _, _, clock_id = await started(owner_engine, store, tenant)
    await _fail_d14_and_retry_d7(owner_engine, clock_id)

    async with tenant_session(tenant) as session:
        await action(session, make_user(tenant), clock_id, seeded.documents)

    first = {
        r.step: (r.status, r.reason)
        for r in await steps_of(owner_engine, clock_id)
        if r.generation == 1
    }
    assert first == {
        "d14": ("failed", GAVE_UP),  # a step that gave up stays failed, its reason intact
        "d7": ("cancelled", f"{reason}; {NOTE}"),  # the note survives the cancel
        "d3": ("cancelled", reason),
        "d1": ("cancelled", reason),
        "overdue": ("cancelled", reason),
    }


# --- The current register version (ruling R25) ---------------------------------------------


async def _confirm(tenant: uuid.UUID, event_id: uuid.UUID) -> Any:
    async with tenant_session(tenant) as session:
        return await clocks.confirm_event(
            session,
            make_user(tenant),
            event_id,
            start_date=None,
            owner_user_id="kc",
            directory=owners(tenant),
        )


async def _current_ids(tenant: uuid.UUID, contract_id: uuid.UUID) -> set[uuid.UUID]:
    async with tenant_session(tenant) as session:
        return {d.id for d in await letters.confirmed_duties(session, contract_id)}


async def test_partly_reviewed_new_version_keeps_the_previous_one_current(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = register_tenants[0]
    seeded, v1_notice, v1_claim = await contract_with_chain(owner_engine, store, tenant)
    # Version 2 is under review: its 20.2.1 is confirmed, its 20.2.4 not yet decided.
    v2_notice, _ = await add_register(
        owner_engine,
        seeded,
        [("20.2.1", "notice_to_send", "confirmed"), ("20.2.4", "claim", "proposed")],
        version=2,
    )

    assert await _current_ids(tenant, seeded.contract_id) == {v1_notice, v1_claim}
    async with tenant_session(tenant) as session:
        current = await letters.current_register(session, seeded.contract_id)
    assert current is not None and current[1] == 1
    # Events on version 1 duties still start clocks; version 2's duty waits for its review.
    clock = await _confirm(tenant, await add_event(owner_engine, seeded, v1_notice, EVENT_DAY))
    assert clock.duty_id == v1_notice
    with pytest.raises(ClockError) as exc:
        await _confirm(tenant, await add_event(owner_engine, seeded, v2_notice, EVENT_DAY))
    assert (exc.value.status_code, exc.value.code) == (409, "stale_duty")


async def test_finishing_the_review_makes_the_new_version_current(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = register_tenants[0]
    seeded, v1_notice, _ = await contract_with_chain(owner_engine, store, tenant)
    v2_notice, v2_claim = await add_register(
        owner_engine,
        seeded,
        [("20.2.1", "notice_to_send", "confirmed"), ("20.2.4", "claim", "proposed")],
        version=2,
    )
    v1_event = await add_event(owner_engine, seeded, v1_notice, EVENT_DAY)
    async with owner_engine.begin() as conn:  # the reviewer rejects the last proposed duty
        await conn.execute(
            text(
                "update notice_duties set status = 'rejected', decided_by = 'cm-1', "
                "decided_at = now(), reject_reason = 'Deleted by the PC.' where id = :d"
            ),
            {"d": v2_claim},
        )

    assert await _current_ids(tenant, seeded.contract_id) == {v2_notice}
    clock = await _confirm(tenant, await add_event(owner_engine, seeded, v2_notice, EVENT_DAY))
    assert clock.duty_id == v2_notice
    with pytest.raises(ClockError) as exc:
        await _confirm(tenant, v1_event)
    assert (exc.value.status_code, exc.value.code) == (409, "stale_duty")


async def test_first_version_partly_confirmed_is_usable(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = register_tenants[0]
    seeded = await seed_contract(owner_engine, store, tenant)
    notice, _ = await add_register(
        owner_engine,
        seeded,
        [("20.2.1", "notice_to_send", "confirmed"), ("20.2.4", "claim", "proposed")],
    )

    assert await _current_ids(tenant, seeded.contract_id) == {notice}
    clock = await _confirm(tenant, await add_event(owner_engine, seeded, notice, EVENT_DAY))
    assert clock.status == "running"


async def test_partly_reviewed_old_version_stays_current_until_new_review_done(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    # Ruling R27: an older version's proposed duties can never be decided (stale_version), so
    # they do not keep it "under review"; only the newest version's proposed duties count.
    tenant = register_tenants[0]
    seeded = await seed_contract(owner_engine, store, tenant)
    v1_notice, _ = await add_register(
        owner_engine,
        seeded,
        [("20.2.1", "notice_to_send", "confirmed"), ("20.2.4", "claim", "proposed")],
    )
    v2_notice, v2_claim = await add_register(
        owner_engine,
        seeded,
        [("20.2.1", "notice_to_send", "confirmed"), ("20.2.4", "claim", "proposed")],
        version=2,
    )

    async with tenant_session(tenant) as session:
        current = await letters.current_register(session, seeded.contract_id)
    assert current is not None and current[1] == 1
    assert await _current_ids(tenant, seeded.contract_id) == {v1_notice}

    async with owner_engine.begin() as conn:  # the reviewer rejects v2's last proposed duty
        await conn.execute(
            text(
                "update notice_duties set status = 'rejected', decided_by = 'cm-1', "
                "decided_at = now(), reject_reason = 'Not a duty.' where id = :d"
            ),
            {"d": v2_claim},
        )

    async with tenant_session(tenant) as session:
        current = await letters.current_register(session, seeded.contract_id)
    assert current is not None and current[1] == 2
    assert await _current_ids(tenant, seeded.contract_id) == {v2_notice}


async def _current_version(tenant: uuid.UUID, contract_id: uuid.UUID) -> int | None:
    async with tenant_session(tenant) as session:
        current = await letters.current_register(session, contract_id)
    return None if current is None else current[1]


async def test_complete_old_version_stays_current_over_a_partial_one(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    # Ruling R27b (a): v1 complete, v2 partial, v3 read and still proposed -> v1.
    tenant = register_tenants[0]
    seeded = await seed_contract(owner_engine, store, tenant)
    v1 = await add_register(
        owner_engine,
        seeded,
        [("20.2.1", "notice_to_send", "confirmed"), ("20.2.4", "claim", "confirmed")],
    )
    await add_register(
        owner_engine,
        seeded,
        [("20.2.1", "notice_to_send", "confirmed"), ("20.2.4", "claim", "proposed")],
        version=2,
    )
    await add_register(
        owner_engine,
        seeded,
        [("20.2.1", "notice_to_send", "proposed"), ("20.2.4", "claim", "proposed")],
        version=3,
    )

    assert await _current_version(tenant, seeded.contract_id) == 1
    assert await _current_ids(tenant, seeded.contract_id) == set(v1)


async def test_latest_complete_older_version_is_current_while_newest_is_reviewed(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    # Ruling R27b (c): v1 partial, v2 complete, v3 partial -> v2.
    tenant = register_tenants[0]
    seeded = await seed_contract(owner_engine, store, tenant)
    await add_register(
        owner_engine,
        seeded,
        [("20.2.1", "notice_to_send", "confirmed"), ("20.2.4", "claim", "proposed")],
    )
    v2_notice, _ = await add_register(
        owner_engine,
        seeded,
        [("20.2.1", "notice_to_send", "confirmed"), ("20.2.4", "claim", "rejected")],
        version=2,
    )
    await add_register(
        owner_engine,
        seeded,
        [("20.2.1", "notice_to_send", "confirmed"), ("20.2.4", "claim", "proposed")],
        version=3,
    )

    assert await _current_version(tenant, seeded.contract_id) == 2
    assert await _current_ids(tenant, seeded.contract_id) == {v2_notice}
