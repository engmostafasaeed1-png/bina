"""Letter reading from the project's side: the prompt, matching by side, the other side's
own notices, and manual events on their duties (Plan 04b Task 4, rulings F3, F21, F22)."""

import uuid
from collections.abc import AsyncIterator, Callable
from datetime import date
from typing import Any

import httpx
import pytest
import pytest_asyncio
from httpx import ASGITransport
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.ai.fake_backend import FakeBackend
from app.ai.gateway import FixedBackends
from app.ai.types import ExtractedRecord, ExtractResult, SourceDocument
from app.db import tenant_session
from app.directory import FakeDirectory
from app.documents.router import get_object_store
from app.documents.storage import ObjectStore
from app.mail import MemoryMailer
from app.main import create_app
from app.notices import clocks
from app.notices.letters import (
    LetterDuty,
    LetterInput,
    letter_duty,
    map_result,
    read_letter,
    reading_role,
)
from app.notices.models import NoticeDuty
from app.notices.prompts import (
    LETTER_KEY_ORDER,
    LETTER_KEYS,
    LetterDutyLine,
    letter_instructions,
)
from app.notices.router import ManualEventIn
from app.notices.sides import ROLE_PHRASE, OwedBy
from app.projects.models import ContractRole
from app.worker.handlers import WorkerContext
from app.worker.queue import ClaimedJob
from evals.notices import run as eval_run
from tests.documents.conftest import make_user
from tests.jwt_helpers import make_token
from tests.notices.conftest import (
    SeededContract,
    add_register,
    letter_record,
    owners,
    seed_contract,
    seed_letter,
)
from tests.notices.test_register_sides import _two_records, run_job, start

ROLES: tuple[ContractRole, ...] = ("contractor", "employer", "employer_agent")

# The letter prompt as it was before Plan 04b (Plan 04's LETTER_INSTRUCTIONS).
TODAYS_LETTER_INSTRUCTIONS = """\
You are a construction contracts analyst working for a main contractor. Read the project \
letter provided and find, against the contract's confirmed notice duties listed below:
- trigger: an event the letter reports or shows that may start one of the contractor's \
notice or claim periods (for example an instruction, a delay, a change, late information or \
access, a suspension);
- received_notice: a notice, claim or submission the letter itself gives to the contractor \
that the contractor may need to reply to within a period.

Rules:
- Write one record per event. A letter can hold several events, or none.
- Cite the letter for every record: quote the words that show the event and, if it is in the \
letter, its date. An event you cannot cite must not be written.
- Use only the letter. Never invent events, dates or clause numbers.
- duty_clause_ref: the clause_ref of the listed duty the event relates to, exactly as listed; \
leave it empty if no listed duty fits.
- event_date: the date the event happened (or the notice was given) as YYYY-MM-DD, only when \
the letter gives that date in the Gregorian calendar. Do not convert a Hijri date: leave \
event_date empty and copy the Hijri date into event_date_text.
- event_date_text: the event's date exactly as the letter writes it (any calendar or \
language); leave it empty if the letter gives no date for the event.
- confidence: high when the letter states the event plainly, medium when it is implied, low \
when it is only possible.
- Write "what" in English, in a short plain sentence. Keep clause numbers, defined terms and \
party names as written.

Write each event as a record in exactly this format, one key per line:

@@record
kind: trigger | received_notice
duty_clause_ref: the clause_ref of the matching duty, or empty
what: what happened, in one sentence
event_date: YYYY-MM-DD, or empty
event_date_text: the date as written in the letter, or empty
confidence: low | medium | high
@@end

Write nothing outside the records.
"""

# Every phrase Plan 04b changes in the contractor letter prompt (ruling F22): (today's, new).
CONTRACTOR_LETTER_PROMPT_CHANGES = (
    ("working for a main contractor.", "working for the main contractor."),
    (
        "confirmed notice duties listed below:\n",
        "confirmed notice duties listed below (owed by: ours for a duty your side owes, theirs "
        "for one the other side owes):\n",
    ),
    (
        "may start one of the contractor's notice or claim periods (for example an instruction, "
        "a delay, a change, late information or access, a suspension);",
        "may start one of your side's notice or claim periods, or one of the other side's (for "
        "example an instruction, a delay, a change, late information or access, a suspension);",
    ),
    (
        "the letter itself gives to the contractor that the contractor may need to reply to "
        "within a period.\n",
        "the letter itself gives to your side that your side may need to reply to within a "
        "period;\n- other_side_notice: the letter itself is the other side giving a notice or "
        "claim of their own under one of their duties (theirs), for example their notice of "
        "claim.\n",
    ),
    (
        "A letter can hold several events, or none.\n",
        "A letter can hold several events, or none. The other side's notice or claim is an "
        "other_side_notice under their duty and, when one of your side's duties is to reply to "
        "it, also a received_notice under that duty.\n",
    ),
    (
        "leave it empty if no listed duty fits.\n",
        "leave it empty if no listed duty fits.\n- side: for a trigger, ours when the period it "
        "may start is one your side owes and theirs when the other side owes it; leave it empty "
        "when you cannot tell, and for the other kinds.\n",
    ),
    ("kind: trigger | received_notice\n", "kind: trigger | received_notice | other_side_notice\n"),
    (
        "duty_clause_ref: the clause_ref of the matching duty, or empty\n",
        "duty_clause_ref: the clause_ref of the matching duty, or empty\n"
        "side: ours | theirs | empty (trigger only)\n",
    ),
    # Each listed duty says whose it is.
    ("period: 28 calendar days\n", "period: 28 calendar days | owed by: ours\n"),
    ("period: no fixed period\n", "period: no fixed period | owed by: theirs\n"),
)

Record = Callable[[uuid.UUID], ExtractedRecord]


def _apply(text_: str, changes: tuple[tuple[str, str], ...]) -> str:
    for old, new in changes:
        assert text_.count(old) == 1, old
        text_ = text_.replace(old, new)
    return text_


def duty(ref: str, kind: str, owed_by: OwedBy = "us") -> LetterDuty:
    return LetterDuty(
        uuid.uuid4(), ref, f"Duty {ref}", kind, "An event happens.", "28 calendar days", owed_by
    )


def result(*records: ExtractedRecord) -> ExtractResult:
    return ExtractResult("done", list(records), 0, "fake-model", 10, 5)


def rec(**fields: str) -> Record:
    def build(doc_id: uuid.UUID) -> ExtractedRecord:
        return letter_record(doc_id, cite=True, **fields)

    return build


def events_for(
    duties: list[LetterDuty], *records: Record, role: ContractRole = "employer"
) -> list[tuple[str, uuid.UUID | None]]:
    """The (kind, duty id) of each event the records map to, in record order."""
    doc_id = uuid.uuid4()
    loaded = LetterInput(uuid.uuid4(), doc_id, "Letter", "", duties, role)
    mapped = map_result(uuid.uuid4(), uuid.uuid4(), loaded, result(*(r(doc_id) for r in records)))
    return [(e.kind, e.duty_id) for e in mapped.events]


# --- The prompt -------------------------------------------------------------------------

NOC = ("20.2.1", "Notice of Claim", "notice_to_send", "An event.", "28 calendar days")


@pytest.mark.parametrize("role", ROLES)
def test_letter_prompt_per_role(role: ContractRole) -> None:
    duties: list[LetterDutyLine] = [
        (*NOC, "us"),
        (*NOC, "other_side"),
        ("20.2.2", "Engineer's response", "reply_to_received", None, None, "us"),
    ]
    prompt = letter_instructions(duties, role)
    assert prompt.startswith(
        f"You are a construction contracts analyst working for {ROLE_PHRASE[role]}."
    )
    # The three kinds, from our side.
    assert "- trigger: an event the letter reports" in prompt
    assert "notice or claim periods, or one of the other side's" in prompt
    assert "- received_notice: a notice, claim or submission the letter itself gives" in prompt
    assert "- other_side_notice: the letter itself is the other side giving a notice" in prompt
    assert "kind: trigger | received_notice | other_side_notice" in prompt
    assert "side: ours | theirs | empty (trigger only)" in prompt
    # The duties are sent with whose they are.
    assert prompt.count("clause_ref: 20.2.1 ") == 2
    assert "period: 28 calendar days | owed by: ours\n" in prompt
    assert "period: 28 calendar days | owed by: theirs\n" in prompt
    assert "period: no fixed period | owed by: ours\n" in prompt
    assert "the contractor's notice" not in prompt
    if role != "contractor":
        assert "main contractor" not in prompt
        assert "gives to the contractor" not in prompt


def test_side_key_follows_duty_clause_ref() -> None:
    assert "side" in LETTER_KEYS
    assert LETTER_KEY_ORDER[LETTER_KEY_ORDER.index("duty_clause_ref") + 1] == "side"


def test_contractor_letter_prompt_is_todays_text_with_listed_changes() -> None:
    """Ruling F22: only the listed phrases of the contractor letter prompt change."""
    duties: list[LetterDutyLine] = [
        (*NOC, "us"),
        ("20.2.2", "Engineer's response", "reply_to_received", None, None, "other_side"),
    ]
    todays = (
        TODAYS_LETTER_INSTRUCTIONS + "\n\nConfirmed notice duties of the contract:\n\n"
        "- clause_ref: 20.2.1 | title: Notice of Claim | kind: notice_to_send | trigger: An "
        "event. | period: 28 calendar days\n"
        "- clause_ref: 20.2.2 | title: Engineer's response | kind: reply_to_received | trigger: "
        "not stated | period: no fixed period\n"
    )
    prompt = letter_instructions(duties, "contractor")
    assert prompt == _apply(todays, CONTRACTOR_LETTER_PROMPT_CHANGES)
    assert letter_instructions(duties) == prompt  # the default role is the contractor's


# --- Matching by side -------------------------------------------------------------------


def test_other_side_notice_only_matches_theirs_duties() -> None:
    ours_notice = duty("20.2.1", "notice_to_send")
    theirs_notice = duty("20.2.1", "notice_to_send", "other_side")
    ours_only = duty("15.2", "notice_to_send")
    theirs_claim = duty("20.2.4", "claim", "other_side")
    ours_claim = duty("20.2.4", "claim")
    theirs_reply = duty("3.7.3", "reply_to_received", "other_side")
    duties = [ours_notice, theirs_notice, ours_only, theirs_claim, ours_claim, theirs_reply]

    found = events_for(
        duties,
        rec(kind="other_side_notice", duty_clause_ref="20.2.1"),
        rec(kind="other_side_notice", duty_clause_ref="Sub-Clause 20.2.4"),
        rec(kind="other_side_notice", duty_clause_ref="15.2"),  # ours only: no match
        rec(kind="other_side_notice", duty_clause_ref="3.7.3"),  # not a notice or claim
        # The side only narrows a trigger: their notice is always under their duty.
        rec(kind="other_side_notice", duty_clause_ref="20.2.1", side="ours"),
        # A received notice is ours to reply to: their reply duty is not one.
        rec(kind="received_notice", duty_clause_ref="3.7.3"),
    )
    assert found == [
        ("other_side_notice", theirs_notice.id),
        ("other_side_notice", theirs_claim.id),
        ("other_side_notice", None),
        ("other_side_notice", None),
        ("other_side_notice", theirs_notice.id),
        ("received_notice", None),
    ]


def test_trigger_matches_the_side_the_letter_names() -> None:
    """Ruling F3: with a duty of one kind on each side of a clause, the side picks one."""
    ours_notice = duty("20.2.1", "notice_to_send")
    theirs_notice = duty("20.2.1", "notice_to_send", "other_side")
    theirs_only = duty("1.9", "notice_to_send", "other_side")
    duties = [ours_notice, theirs_notice, theirs_only]

    found = events_for(
        duties,
        rec(duty_clause_ref="20.2.1", side="ours"),
        rec(duty_clause_ref="20.2.1", side="Theirs"),
        rec(duty_clause_ref="20.2.1", side=""),  # both fit: the reviewer chooses
        rec(duty_clause_ref="20.2.1", side="both"),  # not a side: as if not stated
        rec(duty_clause_ref="1.9"),  # a trigger may start the other side's period
        rec(duty_clause_ref="1.9", side="ours"),  # one duty fits: the side is ignored (T4-R1)
    )
    assert found == [
        ("trigger", ours_notice.id),
        ("trigger", theirs_notice.id),
        ("trigger", None),
        ("trigger", None),
        ("trigger", theirs_only.id),
        ("trigger", theirs_only.id),
    ]


def test_trigger_side_only_breaks_a_tie_on_a_contractor_project() -> None:
    """Ruling T4-R1: a trigger labelled theirs under a clause with only our duty still
    matches our duty."""
    notice = duty("20.2.1", "notice_to_send")
    claim = duty("20.2.4", "claim")
    found = events_for(
        [notice, claim],
        rec(duty_clause_ref="20.2.1", side="theirs"),
        rec(duty_clause_ref="20.2.4", side="theirs"),
        role="contractor",
    )
    assert found == [("trigger", notice.id), ("trigger", claim.id)]


def test_trigger_side_picks_the_duty_of_an_employer_pair() -> None:
    """Ruling T4-R1: on an employer project's F2 pair, ours and theirs each pick their duty."""
    ours_notice = duty("20.2.1", "notice_to_send")
    theirs_notice = duty("20.2.1", "notice_to_send", "other_side")
    found = events_for(
        [theirs_notice, ours_notice],
        rec(duty_clause_ref="20.2.1", side="ours"),
        rec(duty_clause_ref="20.2.1", side="theirs"),
        role="employer",
    )
    assert found == [("trigger", ours_notice.id), ("trigger", theirs_notice.id)]


def test_duty_without_owed_by_is_ours() -> None:
    """Ruling F21: a duty row not yet flushed (the eval's stand-in) reads owed_by None, which
    is ours; positional construction (test_letters.py, the evals) still works."""
    row = NoticeDuty(id=uuid.uuid4(), clause_ref="20.2.1", title="t", kind="notice_to_send")
    assert letter_duty(row).owed_by == "us"
    assert LetterDuty(uuid.uuid4(), "1", "t", "claim", None, None).owed_by == "us"


# --- Contractor projects: unchanged -----------------------------------------------------


async def test_contractor_project_letters_unchanged() -> None:
    """The existing letter fixtures give the same events for a contractor project."""
    notice = duty("20.2.1", "notice_to_send")
    reply = duty("3.7.3", "reply_to_received")
    claim = duty("20.2.4", "claim")
    found = events_for(
        [notice, reply, claim],
        rec(),  # test_letters' default record: a trigger under 20.2.1
        rec(kind="Received_Notice", duty_clause_ref="Sub-Clause 3.7.3", confidence="medium"),
        rec(duty_clause_ref="20.2.4"),
        rec(duty_clause_ref="14.6"),
        rec(duty_clause_ref=""),
        rec(kind="received_notice", duty_clause_ref="20.2.1"),
        role="contractor",
    )
    assert found == [
        ("trigger", notice.id),
        ("received_notice", reply.id),
        ("trigger", claim.id),
        ("trigger", None),
        ("trigger", None),
        ("received_notice", None),
    ]

    # The eval's letter cases, through the product's request and mapping, with the oracle.
    cases = eval_run.load_cases(eval_run.DEFAULT_CASES_DIR)
    contracts = {c.id: c for c in cases.contracts}
    assert cases.letters
    for case in cases.letters:
        confirmed = eval_run._confirmed(contracts[case.contract_case])
        document = SourceDocument(uuid.uuid4(), case.letter.title, b"%PDF-1.4")
        read = await eval_run.read_letter(
            eval_run.oracle_letter(case, document), document, confirmed
        )
        assert [event for event, _ in read] == [e.event for e in case.events], case.id


# --- Against the database ---------------------------------------------------------------


async def set_role(owner_engine: AsyncEngine, seeded: SeededContract, role: str) -> None:
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update projects set contract_role = :r where id = :p"),
            {"r": role, "p": seeded.project_id},
        )


async def set_theirs(owner_engine: AsyncEngine, duty_id: uuid.UUID) -> None:
    async with owner_engine.begin() as conn:  # one row, by id
        await conn.execute(
            text(
                "update notice_duties set owed_by = 'other_side', owing_party = 'either' "
                "where id = :id"
            ),
            {"id": duty_id},
        )


async def employer_contract(
    owner_engine: AsyncEngine, store: ObjectStore, tenant: uuid.UUID
) -> tuple[SeededContract, uuid.UUID, uuid.UUID, uuid.UUID]:
    """An employer project whose register has our 20.2.1, their 20.2.1 (ruling F2) and our
    20.2.2 reply period; returns the contract and the three duty ids in that order."""
    seeded = await seed_contract(owner_engine, store, tenant)
    await set_role(owner_engine, seeded, "employer")
    ours, theirs, reply = await add_register(
        owner_engine,
        seeded,
        [
            ("20.2.1", "notice_to_send", "confirmed"),
            ("20.2.1", "notice_to_send", "confirmed"),
            ("20.2.2", "reply_to_received", "confirmed"),
        ],
    )
    await set_theirs(owner_engine, theirs)
    async with owner_engine.begin() as conn:  # the register was read for the employer
        await conn.execute(
            text("update registers set read_for_role = 'employer' where contract_id = :c"),
            {"c": seeded.contract_id},
        )
    return seeded, ours, theirs, reply


@pytest.mark.usefixtures("register_tenants")
async def test_their_claim_notice_proposes_watch_and_our_reply(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    """Review Focus 4: the Contractor's Notice of Claim to an employer project is their own
    notice (their 20.2.1) and starts our 20.2.2 reply period. Two events are proposed, and
    confirming one leaves the other proposed."""
    tenant = register_tenants[0]
    seeded, _, theirs, reply = await employer_contract(owner_engine, store, tenant)
    letter_id, doc_id = await seed_letter(owner_engine, store, seeded)
    backend = FakeBackend(
        extract_script={
            "letter_events": result(
                letter_record(
                    doc_id,
                    kind="other_side_notice",
                    duty_clause_ref="20.2.1",
                    what="The Contractor gave notice of a claim for the Zone B access delay.",
                ),
                letter_record(
                    doc_id,
                    kind="received_notice",
                    duty_clause_ref="20.2.2",
                    what="The Contractor's notice of claim was received.",
                ),
            )
        }
    )
    await read_letter(
        ClaimedJob(uuid.uuid4(), tenant, "read_letter", letter_id, 1),
        WorkerContext(
            store=store,
            backends=FixedBackends(backend),
            directory=FakeDirectory({}),
            mailer=MemoryMailer(),
        ),
    )

    [request] = backend.extract_requests
    assert request.instructions.startswith(
        f"You are a construction contracts analyst working for {ROLE_PHRASE['employer']}."
    )
    assert "owed by: theirs" in request.instructions
    assert request.keys == LETTER_KEYS
    async with owner_engine.connect() as conn:
        rows = list(
            await conn.execute(
                text(
                    "select id, kind, duty_id, status from possible_events where letter_id = :l "
                    "order by kind"
                ),
                {"l": letter_id},
            )
        )
    assert [(r.kind, r.duty_id, r.status) for r in rows] == [
        ("other_side_notice", theirs, "proposed"),
        ("received_notice", reply, "proposed"),
    ]
    watch, our_reply = rows

    async with tenant_session(tenant) as session:
        clock = await clocks.confirm_event(
            session,
            make_user(tenant),
            our_reply.id,
            start_date=None,
            owner_user_id="kc-owner-1",
            directory=owners(tenant),
        )
    assert clock.duty_id == reply
    async with owner_engine.connect() as conn:
        statuses = {
            row.id: row.status
            for row in await conn.execute(
                text("select id, status from possible_events where letter_id = :l"),
                {"l": letter_id},
            )
        }
    assert statuses == {watch.id: "proposed", our_reply.id: "confirmed"}


@pytest_asyncio.fixture
async def api(store: ObjectStore) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app()
    app.dependency_overrides[get_object_store] = lambda: store
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


@pytest.mark.usefixtures("oidc_patched", "register_tenants")
async def test_manual_their_notice(
    api: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = register_tenants[0]
    seeded, ours, theirs, reply = await employer_contract(owner_engine, store, tenant)
    headers = {"Authorization": f"Bearer {make_token(tenant, ['project_user'])}"}
    url = f"/contracts/{seeded.contract_id}/events"
    body = {"what": "Their notice of claim.", "event_date": "2026-11-05"}

    async def add(duty_id: uuid.UUID, **extra: Any) -> httpx.Response:
        return await api.post(url, headers=headers, json={**body, "duty_id": str(duty_id), **extra})

    # Marked as their notice, on their duty: their own notice.
    r = await add(theirs, as_their_notice=True)
    assert r.status_code == 201, r.text
    assert (r.json()["kind"], r.json()["duty_id"]) == ("other_side_notice", str(theirs))
    # Not marked, on their duty: a trigger (it starts a watching clock, Task 5).
    r = await add(theirs)
    assert (r.status_code, r.json()["kind"]) == (201, "trigger")
    r = await add(theirs, as_their_notice=False)
    assert (r.status_code, r.json()["kind"]) == (201, "trigger")
    # Our duties keep today's kinds.
    assert (await add(ours)).json()["kind"] == "trigger"
    assert (await add(reply)).json()["kind"] == "received_notice"
    # Only their duty can take their notice.
    for duty_id in (ours, reply):
        r = await add(duty_id, as_their_notice=True)
        assert (r.status_code, r.json()["code"]) == (422, "not_their_duty")

    async with owner_engine.connect() as conn:
        kinds = [
            row.data["kind"]
            for row in await conn.execute(
                text(
                    "select data from audit_events where tenant_id = :t "
                    "and action = 'event.created' order by id"
                ),
                {"t": tenant},
            )
        ]
    assert kinds == ["other_side_notice", "trigger", "trigger", "trigger", "received_notice"]


def test_manual_event_body_is_not_their_notice_by_default() -> None:
    body = ManualEventIn(duty_id=uuid.uuid4(), what="x", event_date=date(2026, 11, 5))
    assert body.as_their_notice is False


async def read(store: ObjectStore, seeded: SeededContract, letter_id: uuid.UUID) -> FakeBackend:
    backend = FakeBackend(extract_script={"letter_events": result()})
    await read_letter(
        ClaimedJob(uuid.uuid4(), seeded.tenant_id, "read_letter", letter_id, 1),
        WorkerContext(
            store=store,
            backends=FixedBackends(backend),
            directory=FakeDirectory({}),
            mailer=MemoryMailer(),
        ),
    )
    return backend


@pytest.mark.usefixtures("register_tenants")
async def test_letters_read_for_the_registers_role_after_a_role_change(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    """Ruling T4-R2: the prompt's side and the duty labels both follow the current register
    version's read_for_role, not a later project role."""
    seeded = await seed_contract(owner_engine, store, register_tenants[0])
    register_id = await start(seeded)  # read as contractor
    await run_job(owner_engine, store, seeded, register_id, *_two_records(seeded))
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "update notice_duties set status = 'confirmed', decided_by = 'cm', "
                "decided_at = now() where register_id = :r"
            ),
            {"r": register_id},
        )
    await set_role(owner_engine, seeded, "employer")
    letter_id, _ = await seed_letter(owner_engine, store, seeded)

    [request] = (await read(store, seeded, letter_id)).extract_requests

    prompt = request.instructions
    assert prompt.startswith(
        f"You are a construction contracts analyst working for {ROLE_PHRASE['contractor']}."
    )
    assert ROLE_PHRASE["employer"] not in prompt
    # The Contractor's 1.9 is ours and the Engineer's 20.2.2 theirs, as the duties were read.
    lines = [line for line in prompt.splitlines() if line.startswith("- clause_ref:")]
    assert [(line.split(" | ")[0], line.split(" | ")[-1]) for line in lines] == [
        ("- clause_ref: 1.9", "owed by: ours"),
        ("- clause_ref: 20.2.2", "owed by: theirs"),
    ]


@pytest.mark.usefixtures("register_tenants")
async def test_reading_role_without_a_register_is_the_projects(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    seeded = await seed_contract(owner_engine, store, register_tenants[0])
    await set_role(owner_engine, seeded, "employer_agent")
    async with tenant_session(seeded.tenant_id) as session:
        assert await reading_role(session, seeded.contract_id) == "employer_agent"


@pytest.mark.usefixtures("oidc_patched", "register_tenants")
async def test_their_notice_only_on_their_notice_or_claim(
    api: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    """Their notice relates to a notice or claim they owe, as letter matching does: a theirs
    reply_to_received duty cannot take it (it still takes a trigger)."""
    tenant = register_tenants[0]
    seeded = await seed_contract(owner_engine, store, tenant)
    await set_role(owner_engine, seeded, "employer")
    claim, reply = await add_register(
        owner_engine,
        seeded,
        [("20.2.4", "claim", "confirmed"), ("3.7.3", "reply_to_received", "confirmed")],
    )
    await set_theirs(owner_engine, claim)
    await set_theirs(owner_engine, reply)
    headers = {"Authorization": f"Bearer {make_token(tenant, ['project_user'])}"}
    url = f"/contracts/{seeded.contract_id}/events"
    body = {"what": "Their letter.", "event_date": "2026-11-05"}

    async def add(duty_id: uuid.UUID, **extra: Any) -> httpx.Response:
        return await api.post(url, headers=headers, json={**body, "duty_id": str(duty_id), **extra})

    r = await add(reply, as_their_notice=True)
    assert (r.status_code, r.json()["code"]) == (422, "not_their_duty")
    assert (await add(reply)).json()["kind"] == "trigger"
    r = await add(claim, as_their_notice=True)
    assert (r.status_code, r.json()["kind"]) == (201, "other_side_notice")
