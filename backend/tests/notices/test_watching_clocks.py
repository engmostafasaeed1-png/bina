"""Watching clocks: the other side's periods, counted without reminders, and when their notice
came (Plan 04b Task 5)."""

import uuid
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import tenant_session
from app.documents.storage import ObjectStore
from app.notices import clocks, reasons, reminders
from app.notices.calendar import Period, WorkCalendar, compute_due
from app.notices.clocks import ClockError
from app.notices.models import Clock, NoticeDuty
from app.notices.reasons import ReasonCode
from app.notices.reminders import ClaimedStep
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
NOW = datetime(2027, 4, 10, 9, tzinfo=RIYADH)
START = date(2027, 3, 1)  # + 28 calendar days = 29 Mar 2027
RECEIVED = "notice.clock.received"


@pytest.fixture(autouse=True)
def fixed_now(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clocks, "now", lambda: NOW)


async def set_theirs(owner_engine: AsyncEngine, *duty_ids: uuid.UUID) -> None:
    async with owner_engine.begin() as conn:  # these rows only, by id
        await conn.execute(
            text(
                "update notice_duties set owed_by = 'other_side', owing_party = 'either' "
                "where id = any(:ids)"
            ),
            {"ids": list(duty_ids)},
        )


async def set_period(
    owner_engine: AsyncEngine, duty_id: uuid.UUID, value: int, unit: str, months: str | None
) -> None:
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "update notice_duties set period_value = :v, period_unit = :u, "
                "month_calendar = :m where id = :id"
            ),
            {"v": value, "u": unit, "m": months, "id": duty_id},
        )


class Employer:
    """An employer project: our 20.2.1 and 20.2.4, their 20.2.1 and 20.2.4 (ruling F2), each
    20.2.1 followed on by the 20.2.4 claim (84 days)."""

    seeded: SeededContract
    ours: uuid.UUID
    theirs: uuid.UUID
    our_claim: uuid.UUID
    their_claim: uuid.UUID


async def employer(owner_engine: AsyncEngine, store: ObjectStore, tenant: uuid.UUID) -> Employer:
    project = Employer()
    project.seeded = await seed_contract(owner_engine, store, tenant)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update projects set contract_role = 'employer' where id = :p"),
            {"p": project.seeded.project_id},
        )
    project.ours, project.theirs, project.our_claim, project.their_claim = await add_register(
        owner_engine,
        project.seeded,
        [
            ("20.2.1", "notice_to_send", "confirmed"),
            ("20.2.1", "notice_to_send", "confirmed"),
            ("20.2.4", "claim", "confirmed"),
            ("20.2.4", "claim", "confirmed"),
        ],
    )
    await set_theirs(owner_engine, project.theirs, project.their_claim)
    async with owner_engine.begin() as conn:  # our halves of the F2 pairs, by id
        await conn.execute(
            text("update notice_duties set owing_party = 'either' where id = any(:ids)"),
            {"ids": [project.ours, project.our_claim]},
        )
    await chain_duties(owner_engine, project.ours, project.our_claim)
    await chain_duties(owner_engine, project.theirs, project.their_claim)
    return project


async def their_notice(
    owner_engine: AsyncEngine,
    seeded: SeededContract,
    duty_id: uuid.UUID | None,
    on: date | None,
    *,
    letter_id: uuid.UUID | None = None,
    letter_doc: uuid.UUID | None = None,
) -> uuid.UUID:
    """A proposed event of the other side's own notice (``other_side_notice``) dated ``on``."""
    event_id = await add_event(
        owner_engine, seeded, duty_id, on, letter_id=letter_id, letter_doc=letter_doc
    )
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update possible_events set kind = 'other_side_notice' where id = :e"),
            {"e": event_id},
        )
    return event_id


async def confirm(
    tenant: uuid.UUID, event_id: uuid.UUID, start: date | None = None, **extra: Any
) -> Clock:
    async with tenant_session(tenant) as session:
        return await clocks.confirm_event(
            session,
            make_user(tenant),
            event_id,
            start_date=start,
            owner_user_id="kc-owner-1",
            directory=owners(tenant),
            **extra,
        )


async def watching(owner_engine: AsyncEngine, project: Employer, start: date = START) -> Clock:
    """A running watching clock of their 20.2.1, started by a trigger on ``start``."""
    event_id = await add_event(owner_engine, project.seeded, project.theirs, start)
    return await confirm(project.seeded.tenant_id, event_id)


async def step_count(owner_engine: AsyncEngine, clock_id: uuid.UUID) -> int:
    async with owner_engine.connect() as conn:
        count: int = (
            await conn.execute(
                text("select count(*) from reminder_steps where clock_id = :c"), {"c": clock_id}
            )
        ).scalar_one()
    return count


async def audit_of(owner_engine: AsyncEngine, clock_id: uuid.UUID) -> list[Any]:
    async with owner_engine.connect() as conn:
        return list(
            await conn.execute(
                text(
                    "select action, data from audit_events where target_type = 'clock' "
                    "and target_id = :c order by id"
                ),
                {"c": str(clock_id)},
            )
        )


async def received(
    tenant: uuid.UUID, clock_id: uuid.UUID, on: date, letter_id: uuid.UUID | None = None
) -> tuple[Clock, list[Clock]]:
    async with tenant_session(tenant) as session:
        return await clocks.record_received(session, make_user(tenant), clock_id, on, letter_id)


async def test_trigger_on_theirs_duty_starts_watching_clock_without_reminders(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = register_tenants[0]
    project = await employer(owner_engine, store, tenant)

    clock = await watching(owner_engine, project)

    assert (clock.status, clock.duty_id) == ("running", project.theirs)
    assert (clock.start_date, clock.due_date) == (START, date(2027, 3, 29))
    assert await step_count(owner_engine, clock.id) == 0
    [started] = [row for row in await audit_of(owner_engine, clock.id)]
    assert started.action == "clock.started"
    assert (started.data["generation"], started.data["watching"]) == (None, True)
    assert clocks.late_by_days(clock) is None  # not received yet


async def test_their_notice_received_late(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = register_tenants[0]
    project = await employer(owner_engine, store, tenant)
    clock = await watching(owner_engine, project)
    letter_id, doc_id = await seed_letter(owner_engine, store, project.seeded)
    event_id = await their_notice(
        owner_engine,
        project.seeded,
        project.theirs,
        date(2027, 4, 5),
        letter_id=letter_id,
        letter_doc=doc_id,
    )

    got = await confirm(tenant, event_id)

    assert got.id == clock.id  # the one running watching clock receives it
    assert (got.status, got.received_on) == ("received", date(2027, 4, 5))
    assert (got.received_letter_id, got.received_event_id) == (letter_id, event_id)
    assert clocks.late_by_days(got) == 7
    actions = [row.action for row in await audit_of(owner_engine, clock.id)]
    assert actions == ["clock.started", "notice.clock.received"]


async def test_their_notice_received_in_time(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = register_tenants[0]
    project = await employer(owner_engine, store, tenant)
    clock = await watching(owner_engine, project)

    got, _ = await received(tenant, clock.id, date(2027, 3, 20))

    assert (got.status, got.received_on) == ("received", date(2027, 3, 20))
    assert clocks.late_by_days(got) == -9
    on_time = clocks.facts(got, NOW.date())
    assert (on_time.days_left, on_time.urgency) == (None, None)  # a received clock is done


async def test_received_without_start_is_unknown_not_in_time(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    """Review Focus 2: their notice arrives before any start is known."""
    tenant = register_tenants[0]
    project = await employer(owner_engine, store, tenant)
    event_id = await their_notice(owner_engine, project.seeded, project.theirs, date(2027, 4, 5))

    clock = await confirm(tenant, event_id)

    assert (clock.status, clock.received_on, clock.event_id) == (
        "received",
        date(2027, 4, 5),
        event_id,
    )
    assert (clock.start_date, clock.due_date, clock.explanation_en) == (None, None, None)
    assert clock.start_reason == clocks.NO_START_REASON
    assert clocks.late_by_days(clock) is None
    shown = clocks.facts(clock, NOW.date())
    assert (shown.days_left, shown.urgency, shown.due_dual_en) == (None, None, None)
    assert await step_count(owner_engine, clock.id) == 0

    # A person adds the start later: the due date and lateness follow, still no reminders.
    async with tenant_session(tenant) as session:
        edited = await clocks.edit_start(
            session, make_user(tenant), clock.id, START, "Awareness date in their letter"
        )
    assert (edited.status, edited.due_date) == ("received", date(2027, 3, 29))
    assert clocks.late_by_days(edited) == 7
    assert await step_count(owner_engine, clock.id) == 0
    assert (await audit_of(owner_engine, clock.id))[-1].data["old_start_date"] is None


async def test_received_with_start_from_confirm(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    """Ruling F11: with no clock to receive it, the start entered on confirming is used."""
    tenant = register_tenants[0]
    project = await employer(owner_engine, store, tenant)
    event_id = await their_notice(owner_engine, project.seeded, project.theirs, date(2027, 4, 5))

    clock = await confirm(tenant, event_id, START)

    assert (clock.status, clock.start_date, clock.due_date) == (
        "received",
        START,
        date(2027, 3, 29),
    )
    assert clock.start_reason == clocks.ENTERED_REASON
    assert clocks.late_by_days(clock) == 7


async def test_lateness_hijri_months_and_working_days(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    """Review Focus 3: lateness uses the same compute_due and tenant calendar as our clocks;
    the period counts in its own unit, the lateness in calendar days (ruling F28)."""
    tenant = register_tenants[0]
    project = await employer(owner_engine, store, tenant)
    cases = (
        (1, "months", "hijri", date(2027, 4, 2)),
        (10, "working_days", None, date(2027, 3, 20)),
    )
    for value, unit, months, on in cases:
        await set_period(owner_engine, project.theirs, value, unit, months)
        clock = await watching(owner_engine, project)
        due = compute_due(START, Period(value, unit, months), WorkCalendar())  # type: ignore[arg-type]
        assert clock.due_date == due.due, unit

        got, _ = await received(tenant, clock.id, on)

        assert clocks.late_by_days(got) == (on - due.due).days, unit
    # The two periods differ from a plain count of days: a Hijri month and Fri/Sat weekends.
    hijri = compute_due(START, Period(1, "months", "hijri"), WorkCalendar()).due
    assert hijri != compute_due(START, Period(1, "months", "gregorian"), WorkCalendar()).due
    assert compute_due(START, Period(10, "working_days"), WorkCalendar()).due == date(2027, 3, 15)


async def test_received_proposes_their_follow_on_not_ours(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    """Rulings F9 and T5-R1: receiving their 20.2.1 proposes their 20.2.4 (a watching clock,
    counted from received_on), never our 20.2.4. Our reply period is started by the letter's
    own received_notice event (Task 4), so it is not proposed here."""
    tenant = register_tenants[0]
    project = await employer(owner_engine, store, tenant)
    clock = await watching(owner_engine, project)

    _, follow_ons = await received(tenant, clock.id, date(2027, 4, 5))

    [follow_on] = follow_ons
    assert (follow_on.duty_id, follow_on.status) == (project.their_claim, "proposed")
    assert (follow_on.parent_clock_id, follow_on.start_date) == (clock.id, date(2027, 4, 5))
    assert follow_on.due_date == date(2027, 6, 28)  # 84 days

    # Confirmed, it runs as a watching clock: no reminder steps.
    async with tenant_session(tenant) as session:
        running = await clocks.confirm_proposed(
            session, make_user(tenant), follow_on.id, directory=owners(tenant)
        )
    assert running.status == "running"
    assert await step_count(owner_engine, follow_on.id) == 0


async def test_each_received_claim_gets_its_own_follow_on(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    """Ruling T5-R3: two of their notices received on the same day are two claims, and each
    gets its own watching 20.2.4."""
    tenant = register_tenants[0]
    project = await employer(owner_engine, store, tenant)
    first = await watching(owner_engine, project)
    second = await watching(owner_engine, project)

    _, made = await received(tenant, first.id, date(2027, 4, 5))
    _, also = await received(tenant, second.id, date(2027, 4, 5))

    [one], [two] = made, also
    assert (one.duty_id, one.parent_clock_id) == (project.their_claim, first.id)
    assert (two.duty_id, two.parent_clock_id) == (project.their_claim, second.id)
    assert one.start_date == two.start_date == date(2027, 4, 5)


async def test_two_same_day_sends_each_get_their_own_follow_on(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    """Ruling T5-R3, contractor side: two Notices of Claim sent on the same day each get a
    20.2.4 follow-on, and each runs with its own reminders once confirmed."""
    tenant = register_tenants[0]
    seeded = await seed_contract(owner_engine, store, tenant)
    notice, claim = await add_register(
        owner_engine,
        seeded,
        [("20.2.1", "notice_to_send", "confirmed"), ("20.2.4", "claim", "confirmed")],
    )
    await chain_duties(owner_engine, notice, claim)
    parents = [
        await confirm(tenant, await add_event(owner_engine, seeded, notice, day))
        for day in (date(2027, 4, 1), date(2027, 4, 2))
    ]

    follow_ons = []
    for parent in parents:
        async with tenant_session(tenant) as session:
            follow_ons += await clocks.mark_sent(
                session,
                make_user(tenant),
                parent.id,
                date(2027, 4, 9),
                seeded.documents["general_conditions"],
            )

    assert [(f.duty_id, f.parent_clock_id) for f in follow_ons] == [
        (claim, parents[0].id),
        (claim, parents[1].id),
    ]
    for follow_on in follow_ons:
        async with tenant_session(tenant) as session:
            await clocks.confirm_proposed(
                session, make_user(tenant), follow_on.id, directory=owners(tenant)
            )
        assert await step_count(owner_engine, follow_on.id) == 5


async def test_follow_on_not_proposed_twice(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    """Rulings F9, T5-R3: no second follow-on for the same parent clock, nor for a period the
    same letter already started."""
    tenant = register_tenants[0]
    project = await employer(owner_engine, store, tenant)
    clock = await watching(owner_engine, project)
    _, [made] = await received(tenant, clock.id, date(2027, 4, 5))

    # Run again for the same parent: nothing new.
    async with tenant_session(tenant) as session:
        parent = await session.get(Clock, clock.id)
        duty = await session.get(NoticeDuty, project.theirs)
        assert parent is not None and duty is not None
        again = await clocks.propose_follow_ons(
            session,
            make_user(tenant),
            parent,
            duty,
            date(2027, 4, 5),
            WorkCalendar(),
            reason="again",
        )
    assert again == []
    assert made.parent_clock_id == clock.id

    # The same letter already started their 20.2.4: receiving their 20.2.1 through it
    # proposes no second 20.2.4.
    letter_id, doc_id = await seed_letter(owner_engine, store, project.seeded)
    claim_event = await add_event(
        owner_engine,
        project.seeded,
        project.their_claim,
        date(2027, 4, 6),
        letter_id=letter_id,
        letter_doc=doc_id,
    )
    await confirm(tenant, claim_event)
    other = await watching(owner_engine, project)

    _, through_letter = await received(tenant, other.id, date(2027, 4, 6), letter_id)

    assert through_letter == []


async def test_sending_ours_does_not_propose_their_follow_on(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    """Ruling T5-R1: our 20.2.1 marked sent proposes our 20.2.4 only, not theirs (F2 pair)."""
    tenant = register_tenants[0]
    project = await employer(owner_engine, store, tenant)
    event_id = await add_event(owner_engine, project.seeded, project.ours, START)
    ours = await confirm(tenant, event_id)

    async with tenant_session(tenant) as session:
        follow_ons = await clocks.mark_sent(
            session,
            make_user(tenant),
            ours.id,
            date(2027, 3, 20),
            project.seeded.documents["general_conditions"],
        )

    assert [f.duty_id for f in follow_ons] == [project.our_claim]


async def test_sending_ours_proposes_the_engineers_period_as_watching(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    """Ruling FW-R1: on a contractor project, our 20.2.4 sent proposes the Engineer's 3.7.2.
    It is not the twin of an F2 pair, so its other side does not hold it back; confirmed, it
    runs as a watching clock, with no reminders."""
    tenant = register_tenants[0]
    seeded = await seed_contract(owner_engine, store, tenant)
    claim, determination = await add_register(
        owner_engine,
        seeded,
        [("20.2.4", "claim", "confirmed"), ("3.7.2", "reply_to_received", "confirmed")],
    )
    async with owner_engine.begin() as conn:  # these rows only, by id
        await conn.execute(
            text("update notice_duties set owing_party = 'contractor' where id = :id"),
            {"id": claim},
        )
        await conn.execute(
            text(
                "update notice_duties set owed_by = 'other_side', owing_party = 'engineer' "
                "where id = :id"
            ),
            {"id": determination},
        )
    await chain_duties(owner_engine, claim, determination)
    ours = await confirm(tenant, await add_event(owner_engine, seeded, claim, date(2027, 4, 1)))

    async with tenant_session(tenant) as session:
        follow_ons = await clocks.mark_sent(
            session,
            make_user(tenant),
            ours.id,
            date(2027, 4, 9),
            seeded.documents["general_conditions"],
        )

    [follow_on] = follow_ons
    assert (follow_on.duty_id, follow_on.status) == (determination, "proposed")
    assert (follow_on.parent_clock_id, follow_on.start_date) == (ours.id, date(2027, 4, 9))
    assert await step_count(owner_engine, follow_on.id) == 0
    async with tenant_session(tenant) as session:
        running = await clocks.confirm_proposed(
            session, make_user(tenant), follow_on.id, directory=owners(tenant)
        )
    assert running.status == "running"
    assert await step_count(owner_engine, follow_on.id) == 0


async def set_parties(owner_engine: AsyncEngine, sides: dict[uuid.UUID, tuple[str, str]]) -> None:
    """Give these duties (by id) their (owed_by, owing_party)."""
    async with owner_engine.begin() as conn:
        for duty_id, (owed_by, party) in sides.items():
            await conn.execute(
                text("update notice_duties set owed_by = :o, owing_party = :p where id = :id"),
                {"o": owed_by, "p": party, "id": duty_id},
            )


async def set_role(owner_engine: AsyncEngine, seeded: SeededContract, role: str) -> None:
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update projects set contract_role = :r where id = :p"),
            {"r": role, "p": seeded.project_id},
        )


@pytest.mark.parametrize(
    ("clause", "kind", "follow_clause"),
    [
        ("3.7.2", "reply_to_received", "3.7.5"),  # FIDIC 2017: determination, then NOD
        ("20.1", "reply_to_received", "20.4"),  # FIDIC 1999: Engineer's response, referral
    ],
)
async def test_engineers_period_received_proposes_our_either_follow_on(
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
    clause: str,
    kind: str,
    follow_clause: str,
) -> None:
    """Ruling FW-R3: on a contractor project the Engineer's period (a one-party duty) is
    watched; its receipt proposes our single "either" follow-on (3.7.5 NOD, or the FIDIC 1999
    referral), which runs with our reminders once confirmed."""
    tenant = register_tenants[0]
    seeded = await seed_contract(owner_engine, store, tenant)
    engineer, ours = await add_register(
        owner_engine,
        seeded,
        [(clause, kind, "confirmed"), (follow_clause, "notice_to_send", "confirmed")],
    )
    await set_parties(owner_engine, {engineer: ("other_side", "engineer"), ours: ("us", "either")})
    await chain_duties(owner_engine, engineer, ours)
    watched = await confirm(tenant, await add_event(owner_engine, seeded, engineer, START))
    assert await step_count(owner_engine, watched.id) == 0

    _, follow_ons = await received(tenant, watched.id, date(2027, 4, 5))

    [follow_on] = follow_ons
    assert (follow_on.duty_id, follow_on.status) == (ours, "proposed")
    assert (follow_on.parent_clock_id, follow_on.start_date) == (watched.id, date(2027, 4, 5))
    async with tenant_session(tenant) as session:
        await clocks.confirm_proposed(
            session, make_user(tenant), follow_on.id, directory=owners(tenant)
        )
    assert await step_count(owner_engine, follow_on.id) == 5


async def test_our_determination_sent_proposes_both_sides_nod(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    """Ruling FW-R3: on an employer project our Engineer's 3.7.2 is a one-party duty, so its
    sending proposes both halves of the "either" 3.7.5: ours, and theirs as a watching clock."""
    tenant = register_tenants[0]
    seeded = await seed_contract(owner_engine, store, tenant)
    await set_role(owner_engine, seeded, "employer")
    determination, our_nod, their_nod = await add_register(
        owner_engine,
        seeded,
        [
            ("3.7.2", "reply_to_received", "confirmed"),
            ("3.7.5", "notice_to_send", "confirmed"),
            ("3.7.5", "notice_to_send", "confirmed"),
        ],
    )
    await set_parties(
        owner_engine,
        {
            determination: ("us", "engineer"),
            our_nod: ("us", "either"),
            their_nod: ("other_side", "either"),
        },
    )
    await chain_duties(owner_engine, determination, our_nod)
    ours = await confirm(tenant, await add_event(owner_engine, seeded, determination, START))

    async with tenant_session(tenant) as session:
        follow_ons = await clocks.mark_sent(
            session,
            make_user(tenant),
            ours.id,
            date(2027, 3, 20),
            seeded.documents["general_conditions"],
        )

    assert sorted(f.duty_id for f in follow_ons) == sorted([our_nod, their_nod])
    by_duty = {f.duty_id: f for f in follow_ons}
    for duty_id, steps in ((our_nod, 5), (their_nod, 0)):
        assert by_duty[duty_id].status == "proposed"
        async with tenant_session(tenant) as session:
            await clocks.confirm_proposed(
                session, make_user(tenant), by_duty[duty_id].id, directory=owners(tenant)
            )
        assert await step_count(owner_engine, by_duty[duty_id].id) == steps


async def test_our_actions_refused_on_watching_clock(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = register_tenants[0]
    project = await employer(owner_engine, store, tenant)
    clock = await watching(owner_engine, project)

    async with tenant_session(tenant) as session:
        with pytest.raises(ClockError) as exc:
            await clocks.mark_sent(
                session,
                make_user(tenant),
                clock.id,
                date(2027, 3, 20),
                project.seeded.documents["general_conditions"],
            )
    assert (exc.value.status_code, exc.value.code) == (409, "not_our_notice")
    async with tenant_session(tenant) as session:
        with pytest.raises(ClockError) as exc:
            await clocks.file_signed_copy(
                session, store, make_user(tenant), clock.id, "Signed", b"%PDF-1.4 x"
            )
    assert (exc.value.status_code, exc.value.code) == (409, "not_our_notice")

    # And the other way round: our clock records no notice of theirs.
    event_id = await add_event(owner_engine, project.seeded, project.ours, START)
    ours = await confirm(tenant, event_id)
    with pytest.raises(ClockError) as exc:
        await received(tenant, ours.id, date(2027, 3, 20))
    assert (exc.value.status_code, exc.value.code) == (409, "not_their_notice")


async def test_their_notice_on_our_duty_is_refused(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = register_tenants[0]
    project = await employer(owner_engine, store, tenant)
    event_id = await their_notice(owner_engine, project.seeded, project.theirs, date(2027, 4, 5))

    with pytest.raises(ClockError) as exc:
        await confirm(tenant, event_id, duty_id=project.ours)
    assert (exc.value.status_code, exc.value.code) == (422, "not_their_duty")


async def test_several_watching_clocks_need_clock_id(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    """Ruling F10: with several running watching clocks of the duty, the person picks one."""
    tenant = register_tenants[0]
    project = await employer(owner_engine, store, tenant)
    first = await watching(owner_engine, project)
    second = await watching(owner_engine, project, date(2027, 3, 2))
    event_id = await their_notice(owner_engine, project.seeded, project.theirs, date(2027, 4, 5))

    with pytest.raises(ClockError) as exc:
        await confirm(tenant, event_id)
    assert (exc.value.status_code, exc.value.code) == (422, "clock_required")
    with pytest.raises(ClockError) as exc:
        await confirm(tenant, event_id, clock_id=uuid.uuid4())
    assert (exc.value.status_code, exc.value.code) == (422, "invalid_clock")

    got = await confirm(tenant, event_id, clock_id=second.id)

    assert (got.id, got.status, got.received_event_id) == (second.id, "received", event_id)
    async with owner_engine.connect() as conn:
        status = (
            await conn.execute(text("select status from clocks where id = :c"), {"c": first.id})
        ).scalar_one()
    assert status == "running"


async def test_their_claim_arrives_onto_the_proposed_follow_on(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    """Ruling FW-R2: their 20.2.1 received proposes their 20.2.4 watching clock; their detailed
    claim then arrives onto that proposed clock, which becomes received. No second clock."""
    tenant = register_tenants[0]
    project = await employer(owner_engine, store, tenant)
    clock = await watching(owner_engine, project)
    _, [proposed] = await received(tenant, clock.id, date(2027, 3, 20))
    assert proposed.status == "proposed"
    event_id = await their_notice(
        owner_engine, project.seeded, project.their_claim, date(2027, 4, 5)
    )

    got = await confirm(tenant, event_id)

    assert (got.id, got.status) == (proposed.id, "received")
    assert (got.received_on, got.received_event_id) == (date(2027, 4, 5), event_id)
    async with owner_engine.connect() as conn:
        rows = list(
            await conn.execute(
                text("select id, status from clocks where duty_id = :d"),
                {"d": project.their_claim},
            )
        )
    assert [(r.id, r.status) for r in rows] == [(proposed.id, "received")]
    [receipt] = [a for a in await audit_of(owner_engine, got.id) if a.action == RECEIVED]
    assert receipt.data["previous_status"] == "proposed"


async def test_entered_start_wins_over_the_running_clocks_start(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    """Ruling FW-R2: a start the person enters on confirm replaces the receiving clock's start;
    the due date and lateness follow, and the audit keeps the old and new start."""
    tenant = register_tenants[0]
    project = await employer(owner_engine, store, tenant)
    clock = await watching(owner_engine, project)  # from 1 Mar, due 29 Mar
    event_id = await their_notice(owner_engine, project.seeded, project.theirs, date(2027, 4, 5))

    got = await confirm(tenant, event_id, date(2027, 3, 5))

    assert (got.id, got.status) == (clock.id, "received")
    assert (got.start_date, got.due_date) == (date(2027, 3, 5), date(2027, 4, 2))
    assert clocks.late_by_days(got) == 3  # was 7 from the old start
    audit = await audit_of(owner_engine, clock.id)
    [edited] = [a for a in audit if a.action == "clock.start_edited"]
    assert (edited.data["old_start_date"], edited.data["start_date"]) == (
        "2027-03-01",
        "2027-03-05",
    )
    assert (edited.data["old_due_date"], edited.data["due_date"]) == ("2027-03-29", "2027-04-02")
    [receipt] = [a for a in audit if a.action == RECEIVED]
    assert receipt.data["late_by_days"] == 3
    assert await step_count(owner_engine, clock.id) == 0

    # The same start as the clock's changes nothing and adds no edit.
    again = await watching(owner_engine, project, date(2027, 3, 2))
    other = await their_notice(owner_engine, project.seeded, project.theirs, date(2027, 4, 5))
    got = await confirm(tenant, other, date(2027, 3, 2), clock_id=again.id)
    assert got.start_date == date(2027, 3, 2)
    assert not [
        a for a in await audit_of(owner_engine, again.id) if a.action == "clock.start_edited"
    ]


async def test_their_notice_in_future_is_refused(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = register_tenants[0]
    project = await employer(owner_engine, store, tenant)
    clock = await watching(owner_engine, project)

    with pytest.raises(ClockError) as exc:
        await received(tenant, clock.id, date(2027, 4, 11))
    assert (exc.value.status_code, exc.value.code) == (422, "received_in_future")


async def test_reopen_watching_clock_runs_again(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    """Ruling F8: a withdrawn watching clock had run (it has no steps), so it runs again."""
    tenant = register_tenants[0]
    project = await employer(owner_engine, store, tenant)
    clock = await watching(owner_engine, project)
    received_clock = await confirm(
        tenant, await their_notice(owner_engine, project.seeded, project.theirs, date(2027, 4, 5))
    )
    assert received_clock.id == clock.id
    fresh = await watching(owner_engine, project)

    for target, after in ((fresh, "running"), (clock, "received")):
        async with tenant_session(tenant) as session:
            await clocks.withdraw(session, make_user(tenant), target.id, "Entered twice.")
        async with tenant_session(tenant) as session:
            reopened = await clocks.reopen(session, make_user(tenant), target.id)
        assert reopened.status == after
        assert await step_count(owner_engine, target.id) == 0


async def test_reminder_worker_cancels_a_step_of_a_watching_clock(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    """Ruling F7 (defence): a step on a watching clock is cancelled, never sent."""
    tenant = register_tenants[0]
    project = await employer(owner_engine, store, tenant)
    clock = await watching(owner_engine, project)
    step_id = uuid.uuid4()
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "insert into reminder_steps (id, tenant_id, clock_id, generation, step, send_at, "
                "status, attempts, lease_until) values (:id, :t, :c, 1, 'd7', now(), "
                "'sending', 1, now() + interval '10 minutes')"
            ),
            {"id": step_id, "t": tenant, "c": clock.id},
        )

    assert await reminders._prepare(ClaimedStep(step_id, tenant, 1)) is None

    async with owner_engine.connect() as conn:
        row = (
            await conn.execute(
                text("select status, reason from reminder_steps where id = :s"), {"s": step_id}
            )
        ).one()
    assert (row.status, row.reason) == ("cancelled", reminders.WATCHING_REASON)


async def test_contractor_project_reminders_unchanged(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    """The Contractor's own duties keep their reminders, mark sent and follow-ons."""
    tenant = register_tenants[0]
    seeded = await seed_contract(owner_engine, store, tenant)
    notice, claim = await add_register(
        owner_engine,
        seeded,
        [("20.2.1", "notice_to_send", "confirmed"), ("20.2.4", "claim", "confirmed")],
    )
    await chain_duties(owner_engine, notice, claim)
    event_id = await add_event(owner_engine, seeded, notice, date(2027, 4, 1))
    clock = await confirm(tenant, event_id)
    assert clock.status == "running"
    assert await step_count(owner_engine, clock.id) == 5
    assert (await audit_of(owner_engine, clock.id))[0].data["generation"] == 1

    async with tenant_session(tenant) as session:
        [follow_on] = await clocks.mark_sent(
            session,
            make_user(tenant),
            clock.id,
            date(2027, 4, 9),
            seeded.documents["general_conditions"],
        )
    assert (follow_on.duty_id, follow_on.status) == (claim, "proposed")
    async with tenant_session(tenant) as session:
        await clocks.confirm_proposed(
            session, make_user(tenant), follow_on.id, directory=owners(tenant)
        )
    assert await step_count(owner_engine, follow_on.id) == 5


def test_watching_reason_codes() -> None:
    """The phrases this task writes have codes the UI can say in the user's language."""
    assert reasons.step_reason_codes(reminders.WATCHING_REASON) == [ReasonCode("watching")]
    assert reasons.start_reason_code(clocks.NO_START_REASON) == ReasonCode("no_start")
    follow_on = clocks.RECEIVED_FOLLOW_ON_REASON.format(clause_ref="20.2.1")
    assert reasons.start_reason_code(follow_on) == ReasonCode(
        "received_follow_on", clause_ref="20.2.1"
    )
