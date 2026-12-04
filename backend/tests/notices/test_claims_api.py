"""Claims API: a developer project's claims with their timing, our follow-on clocks, the
duty's citations and schedule evidence; changed only by a contracts manager or admin
(Plan 10 Task 2)."""

import uuid
from dataclasses import dataclass
from datetime import date, datetime

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import tenant_session
from app.documents.storage import ObjectStore
from app.notices import clocks
from app.notices.claims import activity_evidence
from tests.jwt_helpers import make_token
from tests.notices.conftest import (
    SeededContract,
    add_event,
    add_register,
    chain_duties,
    make_user,
    owners,
    seed_contract,
)
from tests.notices.test_watching_clocks import NOW, START, confirm, set_parties, their_notice

pytestmark = pytest.mark.usefixtures("oidc_patched", "register_tenants")

LIMIT = date(2027, 3, 29)  # START + 28 calendar days
REPLY_DAYS = 42  # our Engineer's 20.2.2 response, counted from their notice received


@pytest.fixture(autouse=True)
def fixed_now(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clocks, "now", lambda: NOW)


def auth(tenant: uuid.UUID, *roles: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {make_token(tenant, list(roles))}"}


@dataclass
class Developer:
    """An employer project: their 20.2.1 (followed on by their 20.2.4 and our Engineer's
    20.2.2), our 20.2.1 and 20.2.4."""

    seeded: SeededContract
    theirs: uuid.UUID
    their_claim: uuid.UUID
    our_reply: uuid.UUID


async def developer(
    owner_engine: AsyncEngine,
    store: ObjectStore,
    tenant: uuid.UUID,
    role: str = "employer",
) -> Developer:
    """The project of ``role`` (employer, or employer_agent for a supervision company)."""
    seeded = await seed_contract(owner_engine, store, tenant)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update projects set contract_role = :role where id = :p"),
            {"role": role, "p": seeded.project_id},
        )
    ours, our_claim, theirs, their_claim, our_reply = await add_register(
        owner_engine,
        seeded,
        [
            ("20.2.1", "notice_to_send", "confirmed"),
            ("20.2.4", "claim", "confirmed"),
            ("20.2.1", "notice_to_send", "confirmed"),
            ("20.2.4", "claim", "confirmed"),
            ("20.2.2", "reply_to_received", "confirmed"),
        ],
    )
    await set_parties(
        owner_engine,
        {
            ours: ("us", "either"),
            our_claim: ("us", "either"),
            theirs: ("other_side", "either"),
            their_claim: ("other_side", "either"),
            our_reply: ("us", "engineer"),
        },
    )
    await chain_duties(owner_engine, ours, our_claim)
    await chain_duties(owner_engine, theirs, their_claim)
    async with owner_engine.begin() as conn:  # their 20.2.1 is also followed by our 20.2.2
        await conn.execute(
            text(
                "update notice_duties set follow_on_refs = array['20.2.4', '20.2.2'] where id = :id"
            ),
            {"id": theirs},
        )
        await conn.execute(
            text("update notice_duties set period_value = :v where id = :id"),
            {"v": REPLY_DAYS, "id": our_reply},
        )
    return Developer(seeded, theirs, their_claim, our_reply)


async def claim_of(
    owner_engine: AsyncEngine,
    project: Developer,
    received_on: date,
    *,
    watched_from: date | None = START,
    codes: tuple[str, ...] = ("A1040", "A2110"),
    confirm_reply: bool = True,
    dated: bool | None = None,
) -> uuid.UUID:
    """Their notice claiming 45 days for ``codes``, received on ``received_on`` by the clock
    watching their 20.2.1 from ``watched_from`` (None: no clock, and the notice is undated
    unless ``dated``), with our 20.2.2 confirmed; returns the claim id."""
    tenant = project.seeded.tenant_id
    if watched_from is not None:
        await confirm(tenant, await add_event(owner_engine, project.seeded, project.theirs, START))
    if dated is None:
        dated = watched_from is not None
    event_id = await their_notice(
        owner_engine, project.seeded, project.theirs, received_on if dated else None
    )
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "update possible_events set claimed_days = 45, activity_codes = :codes "
                "where id = :e"
            ),
            {"codes": list(codes), "e": event_id},
        )
    await confirm(tenant, event_id, received_on=received_on)
    async with owner_engine.connect() as conn:
        claim_id: uuid.UUID = (
            await conn.execute(
                text("select id from claims where notice_event_id = :e"), {"e": event_id}
            )
        ).scalar_one()
        reply = (
            await conn.execute(
                text("select id from clocks where duty_id = :d and status = 'proposed'"),
                {"d": project.our_reply},
            )
        ).scalar_one_or_none()
    if reply is not None and confirm_reply:
        async with tenant_session(tenant) as session:
            await clocks.confirm_proposed(
                session, make_user(tenant), reply, directory=owners(tenant)
            )
    return claim_id


async def add_schedule(
    owner_engine: AsyncEngine,
    seeded: SeededContract,
    updates: list[tuple[datetime, list[tuple[str, bool, float]]]],
) -> None:
    """Schedule updates of ``seeded``'s project: (data date, [(code, critical, float days)]),
    the float stored in hours of the default 8-hour day (no calendar)."""
    import_id = uuid.uuid4()
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "insert into pmo_imports (id, tenant_id, project_id, source_kind, status, "
                "created_by) values (:i, :t, :p, 'p6_xer', 'done', 'u')"
            ),
            {"i": import_id, "t": seeded.tenant_id, "p": seeded.project_id},
        )
        for data_date, activities in updates:
            update_id = (
                await conn.execute(
                    text(
                        "insert into schedule_updates (id, tenant_id, project_id, import_id, "
                        "p6_project_code, p6_project_name, data_date, critical_rule, "
                        "critical_float_hours) values (gen_random_uuid(), :t, :p, :i, 'TWR', "
                        "'Tower', :d, 'total_float', 0) returning id"
                    ),
                    {"t": seeded.tenant_id, "p": seeded.project_id, "i": import_id, "d": data_date},
                )
            ).scalar_one()
            for code, critical, float_days in activities:
                await conn.execute(
                    text(
                        "insert into schedule_activities (tenant_id, update_id, source_id, code, "
                        "name, status, is_critical, total_float_hours) values (:t, :u, :c, :c, "
                        ":n, 'in_progress', :crit, :h)"
                    ),
                    {
                        "t": seeded.tenant_id,
                        "u": update_id,
                        "c": code,
                        "n": f"Activity {code}",
                        "crit": critical,
                        "h": float_days * 8,
                    },
                )


async def test_list_shows_days_late_and_next_due(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = register_tenants[0]
    project = await developer(owner_engine, store, tenant)
    claim_id = await claim_of(owner_engine, project, date(2027, 4, 7))

    r = await client.get(
        f"/projects/{project.seeded.project_id}/claims", headers=auth(tenant, "viewer")
    )

    assert r.status_code == 200, r.text
    [claim] = r.json()
    assert claim["id"] == str(claim_id)
    assert (claim["title"], claim["status"], claim["claimed_days"]) == (
        "Access to Level 3 was refused.",
        "open",
        45,
    )
    assert (claim["received_on"], claim["aware_on"], claim["limit_date"]) == (
        "2027-04-07",
        START.isoformat(),
        LIMIT.isoformat(),
    )
    assert claim["late_by_days"] == 9
    async with owner_engine.connect() as conn:
        reply_due = (
            await conn.execute(
                text("select due_date from clocks where duty_id = :d and status = 'running'"),
                {"d": project.our_reply},
            )
        ).scalar_one()
    assert reply_due == date(2027, 5, 19)  # 7 Apr + 42 days
    assert claim["next_due"] == reply_due.isoformat()
    assert claim["next_due_days"] == (reply_due - NOW.date()).days


async def test_a_supervision_project_opens_claims_from_the_contractors_notice(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = register_tenants[0]
    project = await developer(owner_engine, store, tenant, "employer_agent")
    claim_id = await claim_of(owner_engine, project, date(2027, 4, 7))

    async with owner_engine.connect() as conn:
        count = (
            await conn.execute(
                text("select count(*) from claims where tenant_id = :t"), {"t": tenant}
            )
        ).scalar_one()
    assert count == 1

    r = await client.get(
        f"/projects/{project.seeded.project_id}/claims", headers=auth(tenant, "viewer")
    )
    assert r.status_code == 200, r.text
    [claim] = r.json()
    assert claim["id"] == str(claim_id)
    assert (claim["status"], claim["claimed_days"], claim["late_by_days"]) == ("open", 45, 9)

    r = await client.get(f"/claims/{claim_id}", headers=auth(tenant, "viewer"))
    assert r.status_code == 200, r.text
    review = r.json()
    assert review["id"] == str(claim_id)
    assert review["activity_codes"] == ["A1040", "A2110"]


async def test_next_due_counts_a_proposed_follow_on_clock(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    """A follow-on clock still proposed carries the contract deadline: next due counts it, but
    a reply draft is offered only on a running clock."""
    tenant = register_tenants[0]
    project = await developer(owner_engine, store, tenant)
    claim_id = await claim_of(owner_engine, project, date(2027, 4, 7), confirm_reply=False)
    async with owner_engine.connect() as conn:
        reply_due = (
            await conn.execute(
                text("select due_date from clocks where duty_id = :d and status = 'proposed'"),
                {"d": project.our_reply},
            )
        ).scalar_one()
    assert reply_due == date(2027, 5, 19)

    listed = await client.get(
        f"/projects/{project.seeded.project_id}/claims", headers=auth(tenant, "viewer")
    )
    review = await client.get(f"/claims/{claim_id}", headers=auth(tenant, "viewer"))

    assert listed.status_code == 200, listed.text
    [claim] = listed.json()
    assert claim["next_due"] == reply_due.isoformat()
    assert claim["next_due_days"] == (reply_due - NOW.date()).days
    assert review.status_code == 200, review.text
    assert review.json()["next_due"] == reply_due.isoformat()
    assert review.json()["draft_clock_id"] is None


async def test_review_reports_float_before_and_latest(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = register_tenants[0]
    project = await developer(owner_engine, store, tenant)
    await add_schedule(
        owner_engine,
        project.seeded,
        [
            (datetime(2027, 2, 15, 8), [("A1040", True, 0), ("A2110", False, 30)]),
            (datetime(2027, 4, 1, 8), [("A1040", True, 0), ("A2110", False, 12)]),
        ],
    )
    claim_id = await claim_of(owner_engine, project, date(2027, 4, 7))

    r = await client.get(f"/claims/{claim_id}", headers=auth(tenant, "viewer"))

    assert r.status_code == 200, r.text
    review = r.json()
    assert review["activity_codes"] == ["A1040", "A2110"]
    assert review["contract_id"] == str(project.seeded.contract_id)
    critical, other = review["evidence"]
    assert (critical["code"], critical["name"]) == ("A1040", "Activity A1040")
    for figure in (critical["before"], critical["latest"]):
        assert (figure["found"], figure["is_critical"], figure["total_float_days"]) == (
            True,
            True,
            0,
        )
        assert figure["finished"] is False
    assert other["before"]["total_float_days"] == 30
    assert other["latest"]["total_float_days"] == 12
    assert (other["before"]["update_number"], other["latest"]["update_number"]) == (1, 2)
    assert other["before"]["data_date"].startswith("2027-02-15")
    # Our follow-on clock (the 20.2.2) is listed and is the one to draft on; theirs is not.
    [reply] = review["clocks"]
    assert (reply["clause_ref"], reply["status"], reply["owed_by"]) == ("20.2.2", "running", "us")
    assert review["draft_clock_id"] == reply["id"]
    assert reply["parent_clock_id"] == review["received_clock_id"]
    [citation] = review["citations"]
    assert (citation["document_title"], citation["start_page"]) == ("GC", 1)


async def test_missing_activity_and_no_schedule_are_stated(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant, other = register_tenants
    project = await developer(owner_engine, store, tenant)
    await add_schedule(
        owner_engine, project.seeded, [(datetime(2027, 2, 15), [("A1040", True, 0)])]
    )
    claim_id = await claim_of(owner_engine, project, date(2027, 4, 7), codes=("A1040", "Z9999"))

    r = await client.get(f"/claims/{claim_id}", headers=auth(tenant, "viewer"))

    assert r.status_code == 200, r.text
    known, unknown = r.json()["evidence"]
    assert known["before"]["found"] is True
    assert unknown["name"] is None
    for figure in (unknown["before"], unknown["latest"]):
        assert figure["found"] is False
        assert (figure["total_float_days"], figure["is_critical"], figure["finished"]) == (
            None,
            None,
            None,
        )

    bare = await developer(owner_engine, store, other)
    bare_claim = await claim_of(owner_engine, bare, date(2027, 4, 7))

    r = await client.get(f"/claims/{bare_claim}", headers=auth(other, "viewer"))

    assert r.status_code == 200, r.text
    for evidence in r.json()["evidence"]:
        assert evidence["before"] is None and evidence["latest"] is None


async def test_unknown_awareness_gives_no_late_figure(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = register_tenants[0]
    project = await developer(owner_engine, store, tenant)
    await add_schedule(
        owner_engine, project.seeded, [(datetime(2027, 2, 15), [("A1040", True, 0)])]
    )
    claim_id = await claim_of(owner_engine, project, date(2027, 4, 5), watched_from=None)

    r = await client.get(f"/claims/{claim_id}", headers=auth(tenant, "viewer"))

    assert r.status_code == 200, r.text
    review = r.json()
    assert (review["received_on"], review["aware_on"], review["limit_date"]) == (
        "2027-04-05",
        None,
        None,
    )
    assert review["late_by_days"] is None
    assert review["evidence"][0]["before"] is None  # no awareness date: no "before" update
    assert review["evidence"][0]["latest"]["found"] is True
    async with tenant_session(tenant) as session:
        [direct] = await activity_evidence(session, project.seeded.project_id, ["A1040"], None)
    assert direct.before is None
    assert direct.latest is not None and direct.latest.found is True


async def test_letter_date_is_not_their_awareness(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    """Their notice is dated, but no clock watched their period: the received clock has no
    start. The letter's date is not when they became aware, so awareness stays unknown."""
    tenant = register_tenants[0]
    project = await developer(owner_engine, store, tenant)
    await add_schedule(
        owner_engine, project.seeded, [(datetime(2027, 2, 15), [("A1040", True, 0)])]
    )
    claim_id = await claim_of(
        owner_engine, project, date(2027, 4, 5), watched_from=None, dated=True
    )
    async with owner_engine.connect() as conn:
        event_date = (
            await conn.execute(
                text(
                    "select e.event_date from possible_events e "
                    "join claims c on c.notice_event_id = e.id where c.id = :c"
                ),
                {"c": claim_id},
            )
        ).scalar_one()
    assert event_date == date(2027, 4, 5)  # the letter's date is known

    r = await client.get(f"/claims/{claim_id}", headers=auth(tenant, "viewer"))

    assert r.status_code == 200, r.text
    review = r.json()
    assert review["aware_on"] is None
    assert review["late_by_days"] is None
    assert review["evidence"][0]["before"] is None
    assert review["evidence"][0]["latest"]["found"] is True
    r = await client.get(
        f"/projects/{project.seeded.project_id}/claims", headers=auth(tenant, "viewer")
    )
    assert r.status_code == 200, r.text
    [row] = r.json()
    assert (row["aware_on"], row["late_by_days"]) == (None, None)


async def audit_of(
    owner_engine: AsyncEngine, claim_id: uuid.UUID
) -> list[tuple[str, dict[str, object]]]:
    async with owner_engine.connect() as conn:
        return [
            (row.action, row.data)
            for row in await conn.execute(
                text(
                    "select action, data from audit_events where target_type = 'claim' "
                    "and target_id = :c order by id"
                ),
                {"c": str(claim_id)},
            )
        ]


async def test_only_contracts_manager_or_admin_may_change_a_claim(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = register_tenants[0]
    project = await developer(owner_engine, store, tenant)
    claim_id = await claim_of(owner_engine, project, date(2027, 4, 7))
    url = f"/claims/{claim_id}"

    for role in ("viewer", "project_user"):
        r = await client.patch(url, headers=auth(tenant, role), json={"status": "under_review"})
        assert (r.status_code, r.json()["code"]) == (403, "forbidden"), role

    r = await client.patch(
        url, headers=auth(tenant, "contracts_manager"), json={"status": "under_review"}
    )

    assert r.status_code == 200, r.text
    assert r.json()["status"] == "under_review"
    assert (await audit_of(owner_engine, claim_id))[-1] == (
        "claim.updated",
        {
            "project_id": str(project.seeded.project_id),
            "status": {"from": "open", "to": "under_review"},
        },
    )
    async with owner_engine.connect() as conn:
        created, updated = (
            await conn.execute(
                text("select created_at, updated_at from claims where id = :c"), {"c": claim_id}
            )
        ).one()
    assert updated > created

    r = await client.patch(
        url,
        headers=auth(tenant, "admin"),
        json={"claimed_days": 30, "activity_codes": [" A2110 ", "A2110", "B7"]},
    )
    assert r.status_code == 200, r.text
    assert (r.json()["claimed_days"], r.json()["activity_codes"]) == (30, ["A2110", "B7"])
    assert [e["code"] for e in r.json()["evidence"]] == ["A2110", "B7"]

    # A status outside the four, a negative count or a null status is refused; nothing more is
    # audited, and the same value again writes nothing.
    before = len(await audit_of(owner_engine, claim_id))
    for body in ({"status": "rejected"}, {"claimed_days": -1}, {"status": None}, {"x": 1}):
        r = await client.patch(url, headers=auth(tenant, "contracts_manager"), json=body)
        assert r.status_code == 422, body
    r = await client.patch(
        url, headers=auth(tenant, "contracts_manager"), json={"claimed_days": 30}
    )
    assert r.status_code == 200, r.text
    assert len(await audit_of(owner_engine, claim_id)) == before


async def test_other_tenants_claim_is_404(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant, other = register_tenants
    project = await developer(owner_engine, store, tenant)
    claim_id = await claim_of(owner_engine, project, date(2027, 4, 7))

    r = await client.get(f"/claims/{claim_id}", headers=auth(other, "viewer"))
    assert r.status_code == 404
    r = await client.patch(
        f"/claims/{claim_id}", headers=auth(other, "admin"), json={"status": "closed"}
    )
    assert r.status_code == 404
    r = await client.get(
        f"/projects/{project.seeded.project_id}/claims", headers=auth(other, "viewer")
    )
    assert r.status_code == 404
    r = await client.get(f"/claims/{uuid.uuid4()}", headers=auth(tenant, "viewer"))
    assert r.status_code == 404
    async with owner_engine.connect() as conn:
        status = (
            await conn.execute(text("select status from claims where id = :c"), {"c": claim_id})
        ).scalar_one()
    assert status == "open"


async def test_list_still_loads_after_the_project_becomes_contractor(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = register_tenants[0]
    project = await developer(owner_engine, store, tenant)
    claim_id = await claim_of(owner_engine, project, date(2027, 4, 7))

    r = await client.put(
        f"/projects/{project.seeded.project_id}/contract-role",
        headers=auth(tenant, "contracts_manager"),
        json={"contract_role": "contractor"},
    )
    assert r.status_code == 200, r.text
    # The project still says it has claims, so the screens keep the Claims tab in view.
    assert r.json()["has_claims"] is True
    listed = (await client.get("/projects", headers=auth(tenant, "viewer"))).json()
    flags = {p["id"]: p["has_claims"] for p in listed}
    assert flags[str(project.seeded.project_id)] is True

    r = await client.get(
        f"/projects/{project.seeded.project_id}/claims", headers=auth(tenant, "viewer")
    )
    assert r.status_code == 200, r.text
    assert [c["id"] for c in r.json()] == [str(claim_id)]
    r = await client.get(f"/claims/{claim_id}", headers=auth(tenant, "viewer"))
    assert r.status_code == 200, r.text

    # Their next notice, confirmed now that the project is the contractor's, opens no claim.
    event_id = await their_notice(owner_engine, project.seeded, project.theirs, date(2027, 4, 8))
    received = await confirm(tenant, event_id)
    assert received.status == "received"

    r = await client.get(
        f"/projects/{project.seeded.project_id}/claims", headers=auth(tenant, "viewer")
    )
    assert [c["id"] for c in r.json()] == [str(claim_id)]
    async with owner_engine.connect() as conn:
        count = (
            await conn.execute(
                text("select count(*) from claims where tenant_id = :t"), {"t": tenant}
            )
        ).scalar_one()
    assert count == 1
