"""Register extraction from the project's side: prompt, owed_by mapping, role snapshot, gaps."""

import logging
import uuid
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.ai.fake_backend import FakeBackend
from app.ai.gateway import FixedBackends
from app.ai.types import ExtractResult
from app.db import tenant_session
from app.directory import FakeDirectory
from app.documents.storage import ObjectStore
from app.mail import MemoryMailer
from app.notices.checklists import checklist_for_form, item_owed_by
from app.notices.prompts import REGISTER_KEY_ORDER, register_instructions
from app.notices.register import (
    UAE_TIME_BAR_NOTE,
    RegisterInput,
    RegisterSource,
    extract_register,
    map_result,
    start_extraction,
)
from app.notices.sides import ROLE_PHRASE
from app.projects.models import ContractRole
from app.worker.handlers import WorkerContext
from app.worker.queue import ClaimedJob
from tests.documents.conftest import make_user
from tests.jwt_helpers import make_token
from tests.notices.conftest import SeededContract, job_for, record, seed_contract

ROLES: tuple[ContractRole, ...] = ("contractor", "employer", "employer_agent")
DOCS = [("PC", "particular_conditions"), ("GC", "general_conditions")]

# The contractor prompt as it was before Plan 04b (Plan 04's REGISTER_INSTRUCTIONS).
TODAYS_REGISTER_INSTRUCTIONS = """\
You are a construction contracts analyst working for a main contractor. Read the signed \
contract provided (its Particular Conditions, General Conditions and appendices) and list every \
notice duty in it: every notice, claim or reply that must be given or received within a period \
or by a time. A missed notice duty costs the contractor money, so find all of them.

Rules:
- The Particular Conditions amend the General Conditions clause by clause. Where the \
Particular Conditions change, renumber, replace or delete a clause, report the clause as \
amended and cite the Particular Conditions page. Do not report a clause the Particular \
Conditions delete.
- Write one record per duty. A clause with several duties (for example a notice, then a \
detailed claim, then monthly updates) gives one record per duty.
- Cite the clause wording for every record: quote the words that create the duty and its \
period. A duty you cannot cite must not be written.
- Use only the documents. Never invent clause text, numbers or periods, and do not fill a gap \
with what a standard form says.
- The checklist below lists the duties a standard contract of this form usually has. Use it \
only as a list of what to look for. A checklist item that is not in the documents is not a \
duty of this contract.
- standard_only: write "yes" only when the General Conditions are not among the documents and \
the duty is known only because a provided document refers to a standard clause by its number \
(cite that reference). Otherwise write "no".
- Keep clause numbers, defined terms and party names exactly as the contract writes them. \
Write the other values in English.

Write each duty as a record in exactly this format, one key per line:

@@record
clause_ref: the clause number, e.g. 20.2.1
title: the clause or sub-clause title
kind: notice_to_send | claim | reply_to_received
trigger: what starts the period, in plain words
period_value: the number in the period as digits (e.g. 28); leave empty if the clause sets no \
number (e.g. "as soon as practicable")
period_unit: calendar_days | working_days | months; leave empty when period_value is empty
month_calendar: gregorian | hijri when period_unit is months (hijri when the clause or the \
contract's dates use Hijri months); otherwise leave empty
awareness_rule: whose awareness starts the period, in the contract's terms (e.g. became aware \
or should have become aware); leave empty if none
from_party: who gives the notice, claim or reply
to_party: who receives it
consequence: what happens if it is late (e.g. time bar: no extension and no payment); leave \
empty if the contract says nothing
source_role: particular_conditions | general_conditions | appendix | other (the document the \
duty comes from)
follow_on: clause numbers of the duties that follow from this one, comma-separated; leave \
empty if none
checklist_key: the key of the matching checklist item, or empty if none matches
standard_only: yes | no
@@end

Kinds:
- notice_to_send: a notice the contractor must give (notice of claim, of delay, of an event, \
of dissatisfaction, of intention to suspend or terminate).
- claim: a claim submission or its particulars (detailed claim, interim updates, final \
claim, statements).
- reply_to_received: a period to reply to a notice or submission: the contractor's reply to \
one it receives, or the other side's period to reply to the contractor (from_party and \
to_party say which).

Write nothing outside the records.
"""

# Every phrase Plan 04b changes in the contractor prompt (ruling F22): (today's, new).
CONTRACTOR_PROMPT_CHANGES = (
    ("working for a main contractor.", "working for the main contractor."),
    (
        "A missed notice duty costs the contractor money, so find all of them.",
        "A missed notice duty costs your side money or a defence, so find all of them.",
    ),
    (
        "gives one record per duty.\n",
        "gives one record per duty.\n"
        "- List the duties of both sides: those your side owes and those the other side owes "
        "(the Contractor's, the Employer's, the Engineer's and a dispute board's). owing_party "
        "says which party owes each one.\n",
    ),
    (
        "to_party: who receives it\n",
        "to_party: who receives it\n"
        "owing_party: contractor | employer | engineer | either | board (the party the "
        "contract says must give the notice, claim or reply: either when the clause binds "
        "whichever party claims, board for a dispute board such as a DAB or DAAB)\n",
    ),
    (
        "Kinds:\n"
        "- notice_to_send: a notice the contractor must give (notice of claim, of delay, of an "
        "event, of dissatisfaction, of intention to suspend or terminate).\n"
        "- claim: a claim submission or its particulars (detailed claim, interim updates, final "
        "claim, statements).\n"
        "- reply_to_received: a period to reply to a notice or submission: the contractor's "
        "reply to one it receives, or the other side's period to reply to the contractor "
        "(from_party and to_party say which).\n",
        "Kinds, each from the view of the owing party:\n"
        "- notice_to_send: a notice the owing party must give (notice of claim, of delay, of an "
        "event, of dissatisfaction, of intention to suspend or terminate).\n"
        "- claim: a claim submission or its particulars that the owing party must give "
        "(detailed claim, interim updates, final claim, statements).\n"
        "- reply_to_received: a period for the owing party to reply to, or act on, a notice or "
        "submission it receives (for example the Engineer's response to a claim, or a reply to "
        "the other side's notice); from_party and to_party say who replies to whom.\n",
    ),
    # Added later, for periods in hours and duties due immediately.
    (
        'number (e.g. "as soon as practicable")\n'
        "period_unit: calendar_days | working_days | months; leave empty when period_value is "
        "empty\n",
        'number (e.g. "as soon as practicable", "immediately") or leaves the number blank for '
        'the parties to fill in (e.g. "[enter period]", "[أدخل المدة]")\n'
        "period_unit: calendar_days | working_days | months | hours; leave empty when "
        'period_value is empty. Use hours when the clause counts hours (e.g. "within 24 '
        'hours"); use working_days when the clause says working days or when the contract '
        "defines a day as a working day\n",
    ),
    (
        "otherwise leave empty\nawareness_rule",
        "otherwise leave empty\n"
        "immediate: yes when the clause sets no number but says to act immediately, at once, "
        'forthwith, as soon as possible or upon the event (e.g. "فوراً", "على الفور", "فور", '
        '"في أقرب وقت ممكن"); otherwise no. Write no when period_value is given, when the '
        "period is left blank for the parties to fill in, and when the clause gives no time at "
        "all\nawareness_rule",
    ),
)


def _apply(text_: str, changes: tuple[tuple[str, str], ...]) -> str:
    for old, new in changes:
        assert text_.count(old) == 1, old
        text_ = text_.replace(old, new)
    return text_


def _seeded() -> SeededContract:
    doc = uuid.uuid4()
    return SeededContract(
        tenant_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        contract_id=uuid.uuid4(),
        documents={"general_conditions": doc},
        titles={doc: "GC"},
    )


def _loaded(seeded: SeededContract, role: ContractRole, law: str = "SA") -> RegisterInput:
    doc = seeded.documents["general_conditions"]
    return RegisterInput(
        seeded.contract_id,
        "fidic_2017_red",
        law,
        [RegisterSource(doc, "GC", "general_conditions")],
        False,
        role,
    )


def _result(*records: Any) -> ExtractResult:
    return ExtractResult(
        status="done",
        records=list(records),
        uncited_count=0,
        model="fake-model",
        input_tokens=1,
        output_tokens=1,
    )


def _sides(duties: list[Any]) -> list[tuple[str, str, str | None]]:
    return [(d.clause_ref, d.owed_by, d.owing_party) for d in duties]


# --- The prompt -------------------------------------------------------------------------


@pytest.mark.parametrize("role", ROLES)
def test_prompt_names_our_side_per_role(role: ContractRole) -> None:
    prompt = register_instructions(DOCS, checklist_for_form("fidic_2017_red"), False, role=role)
    assert prompt.startswith(
        f"You are a construction contracts analyst working for {ROLE_PHRASE[role]}."
    )
    assert "costs your side money or a defence" in prompt
    assert "owing_party: contractor | employer | engineer | either | board" in prompt
    assert "List the duties of both sides" in prompt
    if role != "contractor":
        assert "working for a main contractor" not in prompt
        assert "working for the main contractor" not in prompt
        assert "the contractor must give" not in prompt


def test_owing_party_key_follows_to_party() -> None:
    i = REGISTER_KEY_ORDER.index("to_party")
    assert REGISTER_KEY_ORDER[i + 1] == "owing_party"


def test_contractor_prompt_is_todays_text_with_listed_changes() -> None:
    """Ruling F22: only the listed phrases of the contractor prompt change."""
    prompt = register_instructions(DOCS, None, False, role="contractor")
    todays = (
        TODAYS_REGISTER_INSTRUCTIONS
        + "\n\nDocuments, in the order provided:\n\n1. PC (particular_conditions)\n2. GC "
        "(general_conditions)\n\nThere is no checklist for this contract form; leave "
        "checklist_key empty.\n"
    )
    assert prompt == _apply(todays, CONTRACTOR_PROMPT_CHANGES)
    # The default role is the contractor's.
    assert register_instructions(DOCS, None, False) == prompt


@pytest.mark.parametrize(
    ("role", "engineer_side", "contractor_side"),
    [("contractor", "the other side", "your side"), ("employer", "your side", "the other side")],
)
def test_checklist_lines_say_who_owes_each_item(
    role: ContractRole, engineer_side: str, contractor_side: str
) -> None:
    checklist = checklist_for_form("fidic_2017_red")
    assert checklist is not None
    lines = register_instructions(DOCS, checklist, False, role=role).splitlines()
    response = next(x for x in lines if x.startswith("- f17_engineer_initial_response:"))
    drawings = next(x for x in lines if x.startswith("- f17_delayed_drawings:"))
    claim = next(x for x in lines if x.startswith("- f17_claim_notice:"))
    assert response.endswith(f", owed by engineer: {engineer_side})")
    assert drawings.endswith(f", owed by contractor: {contractor_side})")
    assert claim.endswith(", owed by either: your side)")


# --- Mapping records to duties ------------------------------------------------------------


def _two_records(seeded: SeededContract) -> list[Any]:
    return [
        record(
            seeded,
            clause_ref="1.9",
            title="Delayed Drawings",
            owing_party="contractor",
            checklist_key="f17_delayed_drawings",
        ),
        record(
            seeded,
            clause_ref="20.2.2",
            title="Engineer's initial response",
            kind="reply_to_received",
            owing_party="engineer",
            checklist_key="f17_engineer_initial_response",
        ),
    ]


@pytest.mark.parametrize(
    ("role", "expected"),
    [
        ("contractor", ["us", "other_side"]),
        ("employer", ["other_side", "us"]),
        ("employer_agent", ["other_side", "us"]),
    ],
)
def test_owed_by_set_from_owing_party_per_role(role: ContractRole, expected: list[str]) -> None:
    seeded = _seeded()
    mapped = map_result(
        seeded.tenant_id, uuid.uuid4(), _loaded(seeded, role), _result(*_two_records(seeded))
    )
    assert [d.owed_by for d in mapped.duties] == expected
    assert [d.owing_party for d in mapped.duties] == ["contractor", "engineer"]
    assert (mapped.invalid, mapped.unstated_party) == (0, 0)


def test_board_duty_is_always_the_other_side() -> None:
    seeded = _seeded()
    for role in ROLES:
        rec = record(seeded, clause_ref="21.4.3", kind="reply_to_received", owing_party="board")
        mapped = map_result(seeded.tenant_id, uuid.uuid4(), _loaded(seeded, role), _result(rec))
        [duty] = mapped.duties
        assert (duty.owed_by, duty.owing_party) == ("other_side", "board")


@pytest.mark.parametrize(
    "answer",
    [
        "DAAB",
        "DAB",
        "daab",
        "Dispute Board",
        "dispute board",
        "Dispute Adjudication Board",
        "Dispute Avoidance/Adjudication Board",
        "the DAAB",
        "Dispute Avoidance Board",
        "dispute avoidance board",
        "Dispute Adjudication Board",
        "DISPUTE ADJUDICATION BOARD",
        "Dispute Avoidance and Adjudication Board",
    ],
)
def test_dispute_board_names_map_to_board(answer: str) -> None:
    """Final review FW-7: a dispute board named as the model reads it is the board, never us."""
    seeded = _seeded()
    for role in ROLES:
        rec = record(seeded, clause_ref="21.4.3", kind="reply_to_received", owing_party=answer)
        mapped = map_result(seeded.tenant_id, uuid.uuid4(), _loaded(seeded, role), _result(rec))
        [duty] = mapped.duties
        assert (duty.owed_by, duty.owing_party) == ("other_side", "board"), (answer, role)
        assert mapped.unstated_party == 0


@pytest.mark.parametrize("role", ["employer", "employer_agent"])
def test_either_notice_and_claim_are_two_duties_on_the_employer_side(
    role: ContractRole,
) -> None:
    """Ruling F2: our claims and the other side's claims under one "either party" clause."""
    seeded = _seeded()
    records = [
        record(seeded, owing_party="either"),  # 20.2.1 notice_to_send
        record(seeded, clause_ref="20.2.4", kind="claim", owing_party="Either"),
        record(seeded, clause_ref="3.7.5", kind="reply_to_received", owing_party="either"),
    ]
    mapped = map_result(seeded.tenant_id, uuid.uuid4(), _loaded(seeded, role), _result(*records))
    assert _sides(mapped.duties) == [
        ("20.2.1", "us", "either"),
        ("20.2.1", "other_side", "either"),
        ("20.2.4", "us", "either"),
        ("20.2.4", "other_side", "either"),
        ("3.7.5", "us", "either"),
    ]
    ours, theirs = mapped.duties[0], mapped.duties[1]
    assert ours.id != theirs.id
    assert ours.checklist_key == theirs.checklist_key == "f17_claim_notice"
    assert ours.citations == theirs.citations
    assert ours.citations is not theirs.citations
    assert ours.follow_on_refs is not theirs.follow_on_refs
    assert mapped.invalid == 0


def test_either_notice_stays_one_duty_for_a_contractor() -> None:
    seeded = _seeded()
    records = [
        record(seeded, owing_party="either"),
        record(seeded, clause_ref="20.2.4", kind="claim", owing_party="either"),
    ]
    mapped = map_result(
        seeded.tenant_id, uuid.uuid4(), _loaded(seeded, "contractor"), _result(*records)
    )
    assert _sides(mapped.duties) == [("20.2.1", "us", "either"), ("20.2.4", "us", "either")]


@pytest.mark.parametrize("value", ["subcontractor", "", "n/a", None])
def test_unknown_owing_party_is_ours_and_not_invalid(value: str | None) -> None:
    seeded = _seeded()
    rec = record(seeded, owing_party=value or "")
    if value is None:
        del rec.fields["owing_party"]  # an answer without the key, as before Plan 04b
    mapped = map_result(seeded.tenant_id, uuid.uuid4(), _loaded(seeded, "employer"), _result(rec))
    [duty] = mapped.duties
    assert (duty.owed_by, duty.owing_party) == ("us", None)
    assert (mapped.invalid, mapped.unstated_party) == (0, 1)


@pytest.mark.parametrize("role", ROLES)
def test_uae_note_on_both_sides_under_uae_law(role: ContractRole) -> None:
    """Ruling F31: their late notice may be a defence that UAE law softens, so both sides."""
    seeded = _seeded()
    records = [
        record(seeded, clause_ref="1.9", owing_party="contractor"),
        record(seeded, clause_ref="2.5", kind="claim", owing_party="employer"),
        record(seeded, clause_ref="3.7.2", kind="reply_to_received", owing_party="engineer"),
    ]
    mapped = map_result(
        seeded.tenant_id, uuid.uuid4(), _loaded(seeded, role, law="AE"), _result(*records)
    )
    sides = {d.clause_ref: d.owed_by for d in mapped.duties}
    assert {sides["1.9"], sides["2.5"]} == {"us", "other_side"}
    notes = {d.clause_ref: d.legal_note for d in mapped.duties}
    assert notes == {"1.9": UAE_TIME_BAR_NOTE, "2.5": UAE_TIME_BAR_NOTE, "3.7.2": None}


# --- Through the worker and the API --------------------------------------------------------


def auth(tenant: uuid.UUID, *roles: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {make_token(tenant, list(roles))}"}


async def set_role(owner_engine: AsyncEngine, seeded: SeededContract, role: str) -> None:
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update projects set contract_role = :r where id = :p"),
            {"r": role, "p": seeded.project_id},
        )


async def start(seeded: SeededContract) -> uuid.UUID:
    async with tenant_session(seeded.tenant_id) as session:
        reg = await start_extraction(session, make_user(seeded.tenant_id), seeded.contract_id)
        return reg.id


async def run_job(
    owner_engine: AsyncEngine,
    store: ObjectStore,
    seeded: SeededContract,
    register_id: uuid.UUID,
    *records: Any,
) -> FakeBackend:
    backend = FakeBackend(extract_script={"notice_register": _result(*records)})
    job = ClaimedJob(
        id=await job_for(owner_engine, register_id),
        tenant_id=seeded.tenant_id,
        kind="extract_register",
        ref_id=register_id,
        attempts=1,
    )
    await extract_register(
        job,
        WorkerContext(
            store=store,
            backends=FixedBackends(backend),
            directory=FakeDirectory({}),
            mailer=MemoryMailer(),
        ),
    )
    return backend


async def register_body(client: httpx.AsyncClient, seeded: SeededContract) -> dict[str, Any]:
    got = await client.get(
        f"/contracts/{seeded.contract_id}/register", headers=auth(seeded.tenant_id, "viewer")
    )
    assert got.status_code == 200, got.text
    body: dict[str, Any] = got.json()
    return body


@pytest.mark.usefixtures("register_tenants")
async def test_role_is_snapshotted_when_extraction_starts(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    """Ruling F20: a role change while the job waits does not change what it reads for."""
    seeded = await seed_contract(owner_engine, store, register_tenants[0])
    await set_role(owner_engine, seeded, "employer")
    register_id = await start(seeded)
    await set_role(owner_engine, seeded, "contractor")

    backend = await run_job(owner_engine, store, seeded, register_id, *_two_records(seeded))

    [request] = backend.extract_requests
    assert f"working for {ROLE_PHRASE['employer']}." in request.instructions
    async with owner_engine.connect() as conn:
        role = (
            await conn.execute(
                text("select read_for_role from registers where id = :id"), {"id": register_id}
            )
        ).scalar_one()
        duties = list(
            await conn.execute(
                text(
                    "select clause_ref, owed_by, owing_party from notice_duties "
                    "where register_id = :id order by clause_ref"
                ),
                {"id": register_id},
            )
        )
    assert role == "employer"
    assert [tuple(d) for d in duties] == [
        ("1.9", "other_side", "contractor"),
        ("20.2.2", "us", "engineer"),
    ]


@pytest.mark.usefixtures("oidc_patched", "register_tenants")
async def test_role_change_keeps_duties_and_flags_register(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    seeded = await seed_contract(owner_engine, store, register_tenants[0])
    register_id = await start(seeded)
    await run_job(owner_engine, store, seeded, register_id, *_two_records(seeded))
    before = await register_body(client, seeded)
    assert (before["read_for_role"], before["project_role"]) == ("contractor", "contractor")

    await set_role(owner_engine, seeded, "employer")
    after = await register_body(client, seeded)

    assert after["duties"] == before["duties"]
    assert [(d["clause_ref"], d["owed_by"]) for d in after["duties"]] == [
        ("1.9", "us"),
        ("20.2.2", "other_side"),
    ]
    assert (after["read_for_role"], after["project_role"]) == ("contractor", "employer")


@pytest.mark.usefixtures("oidc_patched", "register_tenants")
@pytest.mark.parametrize("role", ROLES)
async def test_checklist_gaps_use_role(
    role: ContractRole,
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    seeded = await seed_contract(owner_engine, store, register_tenants[0])
    await set_role(owner_engine, seeded, role)
    register_id = await start(seeded)
    await run_job(owner_engine, store, seeded, register_id, record(seeded, owing_party="either"))

    body = await register_body(client, seeded)

    checklist = checklist_for_form("fidic_2017_red")
    assert checklist is not None
    gaps = {g["key"]: g["owed_by"] for g in body["unmatched_checklist"]}
    assert "f17_claim_notice" not in gaps
    assert gaps == {
        item.key: item_owed_by(item, role)
        for item in checklist.items
        if item.key != "f17_claim_notice"
    }
    engineer, contractor = gaps["f17_engineer_initial_response"], gaps["f17_delayed_drawings"]
    if role == "contractor":
        assert (engineer, contractor) == ("other_side", "us")
    else:
        assert (engineer, contractor) == ("us", "other_side")


@pytest.mark.usefixtures("register_tenants")
async def test_unknown_owing_party_defaults_to_us_with_warning(
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Ruling F24: no warning store; the duty shows no owing party and the log counts it."""
    seeded = await seed_contract(owner_engine, store, register_tenants[0])
    await set_role(owner_engine, seeded, "employer")
    register_id = await start(seeded)
    caplog.set_level(logging.INFO, logger="app.notices.register")

    await run_job(
        owner_engine, store, seeded, register_id, record(seeded, owing_party="the Subcontractor")
    )

    async with owner_engine.connect() as conn:
        reg = (
            await conn.execute(text("select * from registers where id = :id"), {"id": register_id})
        ).one()
        duty = (
            await conn.execute(
                text("select owed_by, owing_party from notice_duties where register_id = :id"),
                {"id": register_id},
            )
        ).one()
    assert (reg.status, reg.invalid_count) == ("ready", 0)
    assert tuple(duty) == ("us", None)
    assert "1 with no owing party" in caplog.text
    assert "Subcontractor" not in caplog.text  # counts only, never model output


@pytest.mark.usefixtures("oidc_patched", "register_tenants")
async def test_confirm_corrects_owed_by_and_audits_it(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    """Ruling F24: a person can correct whose a proposed duty is when confirming it."""
    seeded = await seed_contract(owner_engine, store, register_tenants[0])
    tenant = seeded.tenant_id
    register_id = await start(seeded)
    await run_job(
        owner_engine,
        store,
        seeded,
        register_id,
        record(seeded, owing_party=""),
        record(seeded, clause_ref="20.2.4", kind="claim"),
    )
    body = await register_body(client, seeded)
    by_ref = {d["clause_ref"]: d for d in body["duties"]}
    unstated, plain = by_ref["20.2.1"], by_ref["20.2.4"]
    assert (unstated["owed_by"], unstated["owing_party"]) == ("us", None)

    r = await client.post(
        f"/duties/{unstated['id']}/confirm",
        json={"owed_by": "other_side"},
        headers=auth(tenant, "contracts_manager"),
    )
    assert r.status_code == 200, r.text
    assert (r.json()["status"], r.json()["owed_by"]) == ("confirmed", "other_side")
    kept = await client.post(
        f"/duties/{plain['id']}/confirm", json={}, headers=auth(tenant, "contracts_manager")
    )
    assert kept.status_code == 200, kept.text
    assert kept.json()["owed_by"] == "us"
    bad = await client.post(
        f"/duties/{plain['id']}/confirm",
        json={"owed_by": "nobody"},
        headers=auth(tenant, "contracts_manager"),
    )
    assert bad.status_code == 422

    async with owner_engine.connect() as conn:
        events = list(
            await conn.execute(
                text(
                    "select target_id, data from audit_events where tenant_id = :t "
                    "and action = 'duty.confirmed'"
                ),
                {"t": tenant},
            )
        )
    data = {e.target_id: e.data for e in events}
    assert data[unstated["id"]]["owed_by"] == {"from": "us", "to": "other_side"}
    assert "owed_by" not in data[plain["id"]]
