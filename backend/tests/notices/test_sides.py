"""Sides of the contract: which parties are "us" for a project's role, and whose a duty is."""

import uuid
from typing import get_args

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import tenant_session
from app.documents.storage import ObjectStore
from app.notices import sides
from app.notices.sides import ROLE_PHRASE, our_parties, owed_by_for
from app.projects.models import ContractRole
from tests.notices.conftest import seed_contract

ROLES: tuple[ContractRole, ...] = get_args(ContractRole)


def test_our_parties_per_role() -> None:
    assert our_parties("contractor") == frozenset({"contractor", "either"})
    assert our_parties("employer") == frozenset({"employer", "engineer", "either"})
    assert our_parties("employer_agent") == frozenset({"employer", "engineer", "either"})


def test_owed_by_for_either_is_us_for_every_role() -> None:
    for role in ROLES:
        assert owed_by_for(role, "either") == "us", role


def test_owed_by_for_none_is_us() -> None:
    for role in ROLES:
        assert owed_by_for(role, None) == "us", role


def test_owed_by_for_the_other_side() -> None:
    assert owed_by_for("contractor", "engineer") == "other_side"
    assert owed_by_for("contractor", "employer") == "other_side"
    assert owed_by_for("contractor", "contractor") == "us"
    assert owed_by_for("employer", "contractor") == "other_side"
    assert owed_by_for("employer", "engineer") == "us"
    assert owed_by_for("employer_agent", "employer") == "us"


def test_board_is_other_side_for_every_role() -> None:
    for role in ROLES:
        assert owed_by_for(role, "board") == "other_side", role


def test_role_phrase_per_role() -> None:
    assert ROLE_PHRASE == {
        "contractor": "the main contractor",
        "employer": "the employer (the developer) and its Engineer",
        "employer_agent": "the Engineer / employer's representative acting for the employer",
    }


@pytest.mark.usefixtures("register_tenants")
async def test_role_for_contract_reads_project(
    register_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = register_tenants[0]
    seeded = await seed_contract(owner_engine, store, tenant)
    async with tenant_session(tenant) as session:
        assert await sides.role_for_contract(session, seeded.contract_id) == "contractor"
        assert await sides.role_for_project(session, seeded.project_id) == "contractor"

    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update projects set contract_role = 'employer' where id = :p"),
            {"p": seeded.project_id},
        )
    async with tenant_session(tenant) as session:
        assert await sides.role_for_contract(session, seeded.contract_id) == "employer"
        assert await sides.role_for_project(session, seeded.project_id) == "employer"

    # Another tenant does not see the contract: its role cannot be read.
    async with tenant_session(register_tenants[1]) as session:
        with pytest.raises(LookupError):
            await sides.role_for_contract(session, seeded.contract_id)
