"""Claims: confirming the other side's notice on a developer project opens one claim
(Plan 10 Task 1)."""

import uuid
from datetime import date

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import tenant_session
from app.documents.storage import ObjectStore
from app.notices import clocks
from app.notices.claims import ensure_claim
from app.notices.models import Claim, PossibleEvent
from tests.notices.conftest import make_user
from tests.notices.test_watching_clocks import (
    NOW,
    confirm,
    employer,
    their_notice,
)

pytestmark = pytest.mark.usefixtures("register_tenants")

RECEIVED_ON = date(2027, 4, 5)


@pytest.fixture(autouse=True)
def fixed_now(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clocks, "now", lambda: NOW)


async def set_role(owner_engine: AsyncEngine, project_id: uuid.UUID, role: str) -> None:
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update projects set contract_role = :r where id = :p"),
            {"r": role, "p": project_id},
        )


async def claimed_notice(
    owner_engine: AsyncEngine, store: ObjectStore, tenant: uuid.UUID, role: str = "employer"
) -> tuple[uuid.UUID, uuid.UUID]:
    """Their notice on ``role``'s project, claiming 45 days for A1040 and A2110; returns
    (project id, event id)."""
    project = await employer(owner_engine, store, tenant)
    if role != "employer":
        await set_role(owner_engine, project.seeded.project_id, role)
    event_id = await their_notice(owner_engine, project.seeded, project.theirs, RECEIVED_ON)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "update possible_events set claimed_days = 45, "
                "activity_codes = array['A1040', 'A2110'] where id = :e"
            ),
            {"e": event_id},
        )
    return project.seeded.project_id, event_id


async def claims_count(owner_engine: AsyncEngine, tenant: uuid.UUID) -> int:
    async with owner_engine.connect() as conn:
        count: int = (
            await conn.execute(
                text("select count(*) from claims where tenant_id = :t"), {"t": tenant}
            )
        ).scalar_one()
    return count


async def test_confirming_a_contractor_notice_on_a_developer_project_opens_one_claim(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = register_tenants[0]
    project_id, event_id = await claimed_notice(owner_engine, store, tenant)

    clock = await confirm(tenant, event_id)

    async with tenant_session(tenant) as session:
        claim = (
            await session.execute(select(Claim).where(Claim.notice_event_id == event_id))
        ).scalar_one()
    assert claim.status == "open"
    assert claim.claimed_days == 45
    assert claim.activity_codes == ["A1040", "A2110"]
    assert claim.received_clock_id == clock.id
    assert (claim.project_id, claim.contract_id) == (project_id, clock.contract_id)
    assert claim.title == "Access to Level 3 was refused."
    assert (claim.claimed_amount, claim.currency) == (None, None)
    async with owner_engine.connect() as conn:
        actions = list(
            (
                await conn.execute(
                    text(
                        "select action from audit_events where target_type = 'claim' "
                        "and target_id = :c"
                    ),
                    {"c": str(claim.id)},
                )
            ).scalars()
        )
    assert actions == ["claim.opened"]


async def test_confirming_twice_keeps_one_claim(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = register_tenants[0]
    _, event_id = await claimed_notice(owner_engine, store, tenant)
    clock = await confirm(tenant, event_id)
    async with tenant_session(tenant) as session:
        first = (await session.execute(select(Claim.id))).scalar_one()

    async with tenant_session(tenant) as session:
        event = await session.get(PossibleEvent, event_id)
        assert event is not None
        again = await ensure_claim(session, make_user(tenant), event, clock)

    assert again is not None and again.id == first
    assert await claims_count(owner_engine, tenant) == 1


async def test_contractor_projects_get_no_claim(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = register_tenants[0]
    _, event_id = await claimed_notice(owner_engine, store, tenant, role="contractor")

    await confirm(tenant, event_id)

    assert await claims_count(owner_engine, tenant) == 0


async def test_a_claim_is_invisible_to_another_tenant(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant, other = register_tenants
    _, event_id = await claimed_notice(owner_engine, store, tenant)
    await confirm(tenant, event_id)
    assert await claims_count(owner_engine, tenant) == 1

    async with tenant_session(other) as session:
        seen = (await session.execute(select(func.count()).select_from(Claim))).scalar_one()
    assert seen == 0
