"""Sides of the contract: which parties are "us" for a project's contract role.

A project's ``contract_role`` (migration 0025) says which side the tenant is on. A duty is
``us`` when the party that owes it is one of ours, else ``other_side`` (we watch it). A duty
of "either party" (a Notice of Claim) and a duty whose party is not stated are ``us``. A
dispute board (DAB/DAAB) is never one of ours.
"""

import uuid
from typing import Literal, cast

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.projects.models import Contract, ContractRole, Project

OwedBy = Literal["us", "other_side"]
PartyLabel = Literal["contractor", "employer", "engineer", "either", "board"]

_OUR_PARTIES: dict[ContractRole, frozenset[PartyLabel]] = {
    "contractor": frozenset({"contractor", "either"}),
    # The developer manages its Engineer's periods; the Engineer acts for the Employer.
    "employer": frozenset({"employer", "engineer", "either"}),
    "employer_agent": frozenset({"employer", "engineer", "either"}),
}

# How the prompts name the side the tenant is on.
ROLE_PHRASE: dict[ContractRole, str] = {
    "contractor": "the main contractor",
    "employer": "the employer (the developer) and its Engineer",
    "employer_agent": "the Engineer / employer's representative acting for the employer",
}


def our_parties(role: ContractRole) -> frozenset[PartyLabel]:
    """The party labels that are "us" for ``role``."""
    return _OUR_PARTIES[role]


def owed_by_for(role: ContractRole, party: PartyLabel | None) -> OwedBy:
    """Whose a duty owed by ``party`` is for a project of ``role``; no party means ours."""
    if party is None or party in our_parties(role):
        return "us"
    return "other_side"


async def role_for_project(session: AsyncSession, project_id: uuid.UUID) -> ContractRole:
    """The project's contract role; LookupError when the project is not visible."""
    role = (
        await session.execute(select(Project.contract_role).where(Project.id == project_id))
    ).scalar_one_or_none()
    if role is None:
        raise LookupError(f"project {project_id} not found")
    return cast(ContractRole, role)


async def role_for_contract(session: AsyncSession, contract_id: uuid.UUID) -> ContractRole:
    """The contract role of the contract's project; LookupError when it is not visible."""
    role = (
        await session.execute(
            select(Project.contract_role)
            .join(Contract, Contract.project_id == Project.id)
            .where(Contract.id == contract_id)
        )
    ).scalar_one_or_none()
    if role is None:
        raise LookupError(f"contract {contract_id} not found")
    return cast(ContractRole, role)
