"""Fixtures for escalation tests: the escrow fixtures again, and ``make_project`` (a project of
a given contract role)."""

import uuid

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.documents.storage import ObjectStore
from app.projects.models import ContractRole
from tests.escrow.conftest import (
    client,
    developer_project,
    lic_tenants,
    make_user,
    oidc_patched,
    pmo_tenants,
    store,
    tenants,
    worker_ctx,
)
from tests.pmo.conftest import seed_project

__all__ = [
    "client",
    "developer_project",
    "lic_tenants",
    "make_project",
    "make_user",
    "oidc_patched",
    "pmo_tenants",
    "store",
    "tenants",
    "worker_ctx",
]


async def make_project(
    owner_engine: AsyncEngine,
    store: ObjectStore,
    tenant: uuid.UUID,
    role: ContractRole = "employer",
) -> uuid.UUID:
    """A project of ``tenant`` whose contract role is ``role`` (any of the three).

    ``store`` is unused: the escalation tests need no stored documents, but the signature follows
    ``developer_project``.
    """
    project = await seed_project(tenant)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update projects set contract_role = :role where id = :p"),
            {"role": role, "p": project},
        )
    return project
