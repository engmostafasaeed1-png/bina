"""Drafting for the project's role: the prompt names our side, and no letter is drafted for a
duty the other side owes (Plan 04b Task 6)."""

import uuid
from datetime import date

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.ai.fake_backend import FakeBackend
from app.documents.storage import ObjectStore
from app.notices.prompts import draft_instructions
from app.notices.sides import ROLE_PHRASE
from app.projects.models import ContractRole
from tests.notices.conftest import add_event, seed_letter
from tests.notices.test_drafting import (
    Setup,
    cm,
    draft_record,
    pdf,
    request_draft,
    result,
    run_draft,
)
from tests.notices.test_drafting import client as client  # with the object store
from tests.notices.test_watching_clocks import Employer, employer

pytestmark = pytest.mark.usefixtures("oidc_patched", "register_tenants")
__all__ = ["client"]

START = date(2027, 3, 1)
ROLES: tuple[ContractRole, ...] = ("contractor", "employer", "employer_agent")
FORBIDDING = (
    "When the letter answers the other side's notice or claim, state the dates and the "
    "clause only; never say their notice or claim is time-barred or invalid."
)

DUTY: dict[str, str | None] = {
    "clause_ref": "20.2.1",
    "title": "Notice of Claim",
    "to_party": "contractor",
}
EVENT: dict[str, str | None] = {"kind": "trigger", "what": "The Engineer instructed a change."}
CLOCK = {"start_date": "1 March 2027", "due_date": "29 March 2027"}


def prompt(role: ContractRole) -> str:
    """The draft prompt for ``role``, with its line breaks folded to single spaces."""
    text_ = draft_instructions("en", DUTY, EVENT, CLOCK, [("GC, pages 1", "clause")], role=role)
    return " ".join(text_.split())


def test_draft_prompt_per_role() -> None:
    for role in ROLES:
        flat = prompt(role)
        assert f"working for {ROLE_PHRASE[role]}. Draft your side's notice letter" in flat
        assert "Reserve your side's rights in general terms" in flat
        assert "the contractor's" not in flat
    assert "You write for the Employer: address the Contractor." in prompt("employer")
    assert (
        "You write as the Engineer: address the Contractor, or the Employer when the duty's "
        "to_party says so."
    ) in prompt("employer_agent")
    assert "address the Contractor" not in prompt("contractor")


def test_contractor_draft_changes_only_the_listed_phrases() -> None:
    """Ruling F22: today's contractor text apart from exactly these two phrases."""
    flat = prompt("contractor")
    assert (
        "You are a construction contracts manager working for the main contractor. Draft your "
        "side's notice letter for the notice duty and the event described below."
    ) in flat
    assert (
        "Do not quantify money or time beyond what the sources state. Reserve your side's "
        "rights in general terms instead."
    ) in flat
    # Put today's two phrases back: the rest is today's text, and no employer guidance is in it.
    today = flat.replace("Draft your side's notice letter", "Draft the contractor's notice letter")
    today = today.replace("Reserve your side's rights", "Reserve the contractor's rights")
    assert "working for the main contractor. Draft the contractor's notice letter" in today
    assert "Reserve the contractor's rights in general terms instead." in today
    assert "time-barred" not in flat
    assert "You write" not in flat


def test_employer_draft_prompt_forbids_time_bar_verdict() -> None:
    """Ruling F23: the prompt names the banned words to forbid them, so the forbidding
    sentence is what is pinned: for the employer and the Engineer, not for the contractor."""
    for role in ("employer", "employer_agent"):
        assert FORBIDDING in prompt(role)
    assert FORBIDDING not in prompt("contractor")
    # Our 20.2.2 reply is legitimately a "your notice came late" letter: dates and clause only.
    assert "say only when it was given and how many days after the period" in prompt("employer")
    assert "with no verdict on its effect" in prompt("employer_agent")


async def employer_clock(
    client: httpx.AsyncClient,
    owner_engine: AsyncEngine,
    store: ObjectStore,
    tenant: uuid.UUID,
    *,
    read_for_role: str,
) -> tuple[Employer, Setup]:
    """An employer project with our running 20.2.1 clock read from a stored letter."""
    project = await employer(owner_engine, store, tenant)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update registers set read_for_role = :r where contract_id = :c"),
            {"r": read_for_role, "c": project.seeded.contract_id},
        )
    gc = project.seeded.documents["general_conditions"]
    await store.put(f"{tenant}/{gc}.pdf", pdf(5), "application/pdf")
    letter_id, letter_doc = await seed_letter(owner_engine, store, project.seeded)
    await store.put(f"{tenant}/{letter_doc}.pdf", pdf(2), "application/pdf")
    event_id = await add_event(
        owner_engine,
        project.seeded,
        project.ours,
        START,
        letter_id=letter_id,
        letter_doc=letter_doc,
    )
    r = await client.post(
        f"/events/{event_id}/confirm", headers=cm(tenant), json={"owner_user_id": "kc-owner-1"}
    )
    assert r.status_code == 201, r.text
    return project, Setup(project.seeded, project.ours, uuid.UUID(r.json()["id"]), gc, letter_doc)


async def test_worker_prompt_uses_the_registers_read_for_role(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    """The project is 'employer'; its register was read for the Engineer: the register wins
    (ruling T4-R2), so the draft is written as the Engineer."""
    tenant = register_tenants[0]
    _, s = await employer_clock(client, owner_engine, store, tenant, read_for_role="employer_agent")
    r = await request_draft(client, tenant, s.clock_id)
    assert r.status_code == 202, r.text
    backend = FakeBackend(extract_script={"notice_letter": result(draft_record(s))})
    await run_draft(owner_engine, store, tenant, uuid.UUID(r.json()["id"]), backend)
    [request] = backend.extract_requests
    flat = " ".join(request.instructions.split())
    assert f"working for {ROLE_PHRASE['employer_agent']}. Draft your side's" in flat
    assert "You write as the Engineer" in flat
    assert FORBIDDING in flat


async def test_draft_refused_for_watching_clock(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = register_tenants[0]
    project = await employer(owner_engine, store, tenant)
    event_id = await add_event(owner_engine, project.seeded, project.theirs, START)
    r = await client.post(
        f"/events/{event_id}/confirm", headers=cm(tenant), json={"owner_user_id": "kc-owner-1"}
    )
    assert r.status_code == 201, r.text
    clock_id = uuid.UUID(r.json()["id"])

    r = await request_draft(client, tenant, clock_id)
    assert (r.status_code, r.json()["code"]) == (409, "not_our_notice")
    r = await client.get(f"/clocks/{clock_id}/drafts", headers=cm(tenant))
    assert (r.status_code, r.json()) == (200, [])  # no draft row was made
    async with owner_engine.connect() as conn:
        jobs = (
            await conn.execute(text("select count(*) from jobs where kind = 'draft_letter'"))
        ).scalar_one()
    assert jobs == 0

    # A draft row that exists anyway cannot be downloaded or edited either.
    draft_id = uuid.uuid4()
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "insert into letter_drafts (id, tenant_id, clock_id, language, version, status, "
                "addressee, subject, body, clause_ref, clause_title, citations, created_by) values "
                "(:id, :t, :c, 'en', 1, 'ready', 'A', 'S', 'B', '20.2.1', 'T', '[]'::jsonb, 'cm-1')"
            ),
            {"id": draft_id, "t": tenant, "c": clock_id},
        )
    r = await client.get(f"/drafts/{draft_id}.docx", headers=cm(tenant))
    assert (r.status_code, r.json()["code"]) == (409, "not_our_notice")
    r = await client.put(
        f"/drafts/{draft_id}",
        headers=cm(tenant),
        json={"addressee": "A", "subject": "S", "body": "B"},
    )
    assert (r.status_code, r.json()["code"]) == (409, "not_our_notice")


async def test_draft_allowed_for_our_clock_in_employer_project(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = register_tenants[0]
    _, s = await employer_clock(client, owner_engine, store, tenant, read_for_role="employer")
    r = await request_draft(client, tenant, s.clock_id)
    assert r.status_code == 202, r.text
