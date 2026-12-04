"""Fixtures for escrow tests: the PMO test client and tenants, licence-row cleanup, and
``developer_project`` (a project of a given contract role)."""

import uuid
from collections.abc import AsyncIterator

import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.documents.storage import ObjectStore
from tests.licensing.conftest import lic_tenants
from tests.pmo.conftest import (
    client,
    make_user,
    oidc_patched,
    pmo_tenants,
    seed_project,
    store,
    tenants,
)

__all__ = [
    "client",
    "draws_go_before_projects",
    "developer_project",
    "lic_tenants",
    "make_user",
    "oidc_patched",
    "pmo_tenants",
    "store",
    "tenants",
]


async def developer_project(
    owner_engine: AsyncEngine, store: ObjectStore, tenant: uuid.UUID, role: str = "employer"
) -> uuid.UUID:
    """A project of ``tenant`` whose contract role is ``role`` (employer, employer_agent, ...).

    ``store`` is unused: the escrow tests need no stored contract documents, but the signature
    follows the notices ``developer()`` helper.
    """
    project = await seed_project(tenant)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update projects set contract_role = :role where id = :p"),
            {"role": role, "p": project},
        )
    return project


@pytest_asyncio.fixture
async def draws_go_before_projects(
    pmo_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> AsyncIterator[None]:
    """Delete the test tenants' draws before ``pmo_tenants`` deletes their projects.

    ``escrow_draw_certificates`` references ``escrow_certificates`` without a cascade, so the
    project cascade fails once a draw uses a certificate.
    """
    yield
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("delete from escrow_draws where tenant_id = any(:ids)"), {"ids": pmo_tenants}
        )
