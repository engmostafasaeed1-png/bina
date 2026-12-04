"""The developer demo story (Plan 10, Task 4): Al-Rimal Residences, the demo company's employer
project, seeded with its own schedule and two Notices of Claim from "Najd Build Co.": NBC-0112
late with the schedule's float against it, and NBC-0127 in time with the Engineer's reply due.

The tests read the claims back through the service functions the API uses."""

import uuid
from datetime import date, timedelta

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.db import tenant_session
from app.demo.pack import (
    DEMO_SEED,
    DETERMINATION_DUE_IN_DAYS,
    DEVELOPER_CONTRACTOR,
    FLOAT_DAYS,
    LATE_NOTICE_DAYS_LATE,
    PROJECTS,
    build_demo_pack,
)
from app.documents.storage import ObjectStore
from app.notices import clocks
from app.notices.claims import ClaimReview, claim_review, list_claims
from app.notices.models import NoticeDuty
from tests.demo.conftest import TODAY, seed_demo

pytestmark = pytest.mark.usefixtures("app_engine_reset")

CLAIMED = {"NBC-0112": 45, "NBC-0127": 12}


def test_the_developer_project_and_its_other_side_are_renamed() -> None:
    developer = next(p for p in PROJECTS if p.contract_role == "employer")
    assert developer.name == "Al-Rimal Residences — Phase 1"
    assert DEVELOPER_CONTRACTOR == "Najd Build Co."


def test_the_pack_has_a_developer_schedule_of_its_own() -> None:
    pack = build_demo_pack(TODAY)
    assert len(pack.developer_p6_updates) == 6 == len(pack.developer_schedule)
    assert pack.developer_schedule[0].project_name == "Al-Rimal Residences Phase 1"
    contractor = [(u.data_date, u.finish) for u in pack.schedule]
    developer = [(u.data_date, u.finish) for u in pack.developer_schedule]
    assert [d for d, _ in contractor] == [d for d, _ in developer]  # same cadence
    assert contractor != developer  # a series of its own
    assert pack.developer_p6_updates[0].data != pack.p6_updates[0].data
    # The truth: both letters claim the days and name their activities.
    claims = {
        number: next(e for e in events if e.kind == "other_side_notice")
        for number, events in pack.truth.letter_events.items()
        if number.startswith("NBC-")
    }
    assert {n: e.claimed_days for n, e in claims.items()} == CLAIMED
    assert len(claims["NBC-0112"].activity_codes) == 2
    assert len(claims["NBC-0127"].activity_codes) == 1
    assert claims["NBC-0112"].aware_on == claims["NBC-0112"].event_date - timedelta(days=37)
    assert any(
        (d.clause_ref, d.kind, d.period_value, d.period_unit, d.owing_party)
        == ("3.7.2", "reply_to_received", 42, "calendar_days", "engineer")
        for d in pack.truth.duties["developer"]
    )


def _by_claimed(reviews: list[ClaimReview]) -> dict[int, ClaimReview]:
    return {r.claimed_days: r for r in reviews if r.claimed_days is not None}


@pytest.mark.usefixtures("demo_slot")
async def test_seeded_developer_story_adds_up(
    owner_engine: AsyncEngine, store: ObjectStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    report = await seed_demo(owner_engine, store)

    async def pack_today(session: AsyncSession, tenant_id: uuid.UUID) -> date:
        return TODAY  # the company's "today" is its time zone's: it can be a day past the pack's

    monkeypatch.setattr(clocks, "company_today", pack_today)
    pack = build_demo_pack(TODAY, DEMO_SEED)
    project_id = report.projects["developer"]
    assert report.developer_updates == 6

    async with tenant_session(report.tenant_id) as session:
        summaries = await list_claims(session, project_id)
        reviews = [await claim_review(session, s.id) for s in summaries]
        developer_updates = (
            await session.execute(
                text("select count(*) from schedule_updates where project_id = :p"),
                {"p": project_id},
            )
        ).scalar_one()
        duty_titles = list(
            (
                await session.execute(
                    select(NoticeDuty.title).where(NoticeDuty.clause_ref == "3.7.2")
                )
            ).scalars()
        )
    assert developer_updates == 6
    assert duty_titles  # the Engineer's determination duty was read and kept

    # Two claims: 45 days (late) and 12 days (in time).
    assert len(summaries) == 2
    by_days = _by_claimed(reviews)
    assert sorted(by_days) == [12, 45]
    late, in_time = by_days[45], by_days[12]
    assert late.title.startswith("Contractor's Notice of Claim NBC-0112")
    assert in_time.title.startswith("Contractor's Notice of Claim NBC-0127")

    # NBC-0112 is 9 days late; NBC-0127 is in time.
    assert late.late_by_days == LATE_NOTICE_DAYS_LATE == 9
    assert in_time.late_by_days is not None and in_time.late_by_days <= 0

    # NBC-0112's evidence: its critical activity is critical now, its float activity had >= 20
    # days of float in the update before awareness.
    critical_code, float_code = late.activity_codes
    evidence = {e.code: e for e in late.evidence}
    assert set(evidence) == {critical_code, float_code}
    now = evidence[critical_code].latest
    assert now is not None and now.found and now.is_critical
    assert now.total_float_days is not None and now.total_float_days <= 0
    then = evidence[float_code].before
    assert then is not None and then.found
    assert then.total_float_days is not None and then.total_float_days >= FLOAT_DAYS
    assert late.aware_on is not None
    assert then.data_date.date() <= late.aware_on  # an update from before awareness
    # the pack and the seed agree on the codes
    named = next(e for e in pack.truth.letter_events["NBC-0112"] if e.activity_codes)
    assert tuple(late.activity_codes) == named.activity_codes

    # NBC-0127 names one critical activity; the Engineer's reply is due 11 days from today.
    assert len(in_time.activity_codes) == 1
    only = in_time.evidence[0].latest
    assert only is not None and only.is_critical
    assert in_time.next_due_days == DETERMINATION_DUE_IN_DAYS == 11
    assert in_time.next_due == TODAY + timedelta(days=11)
