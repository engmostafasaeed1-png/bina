"""Fixtures for escrow tests: the PMO test client and tenants, licence-row cleanup, and
``developer_project`` (a project of a given contract role)."""

import uuid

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
    worker_ctx,
)

__all__ = [
    "client",
    "developer_project",
    "lic_tenants",
    "make_user",
    "oidc_patched",
    "pmo_tenants",
    "store",
    "tenants",
    "worker_ctx",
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
