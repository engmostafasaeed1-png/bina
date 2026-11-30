"""Claims: the other side's notice on a developer project, kept as a record to review.

A claim is opened when a person confirms an ``other_side_notice`` event on an employer or
employer_agent project (Plan 10, spec 5.1). It is a thin record over the notices clocks: it
points at the clock that received the notice, and takes its title, claimed days and activity
codes from the event. One claim per event; opening it again returns the same claim.
"""

import uuid
from typing import cast

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import record_event
from app.auth import CurrentUser
from app.notices.models import Claim, Clock, PossibleEvent
from app.projects.models import Contract, ContractRole, Project

CLAIM_STATUSES = ("open", "under_review", "responded", "closed")
DEVELOPER_ROLES: frozenset[ContractRole] = frozenset({"employer", "employer_agent"})


async def _project_and_role(
    session: AsyncSession, contract_id: uuid.UUID
) -> tuple[uuid.UUID, ContractRole]:
    row = (
        await session.execute(
            select(Project.id, Project.contract_role)
            .join(Contract, Contract.project_id == Project.id)
            .where(Contract.id == contract_id)
        )
    ).one_or_none()
    if row is None:
        raise LookupError(f"contract {contract_id} not found")
    return row[0], cast(ContractRole, row[1])


async def _claim_of(session: AsyncSession, event_id: uuid.UUID) -> Claim | None:
    return (
        await session.execute(select(Claim).where(Claim.notice_event_id == event_id))
    ).scalar_one_or_none()


async def ensure_claim(
    session: AsyncSession, user: CurrentUser, event: PossibleEvent, clock: Clock
) -> Claim | None:
    """The claim of ``event``, opened now when there is none; ``clock`` received the notice.

    None unless ``event`` is the other side's notice on an employer or employer_agent project.
    Opening is audited (``claim.opened``) once; a second call returns the same claim.
    """
    if event.kind != "other_side_notice":
        return None
    project_id, role = await _project_and_role(session, event.contract_id)
    if role not in DEVELOPER_ROLES:
        return None
    existing = await _claim_of(session, event.id)
    if existing is not None:
        return existing
    claim_id = uuid.uuid4()
    activity_codes = list(event.activity_codes or [])
    inserted = (
        await session.execute(
            insert(Claim)
            .values(
                id=claim_id,
                tenant_id=user.tenant_id,
                project_id=project_id,
                contract_id=event.contract_id,
                notice_event_id=event.id,
                received_clock_id=clock.id,
                title=event.what,
                claimed_days=event.claimed_days,
                activity_codes=activity_codes,
                created_by=user.user_id,
            )
            .on_conflict_do_nothing(index_elements=[Claim.notice_event_id])
            .returning(Claim.id)
        )
    ).scalar_one_or_none()
    claim = await _claim_of(session, event.id)
    if claim is None:  # pragma: no cover - the row was just inserted or already there
        raise LookupError(f"claim of event {event.id} not found")
    if inserted is not None:
        await record_event(
            session,
            user,
            "claim.opened",
            "claim",
            str(claim.id),
            data={
                "project_id": str(project_id),
                "contract_id": str(event.contract_id),
                "event_id": str(event.id),
                "clock_id": str(clock.id),
                "claimed_days": event.claimed_days,
                "activity_codes": activity_codes,
            },
        )
    return claim
