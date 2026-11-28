"""The company list (platform owner only), read-only: the fields of ``company list``.

Creating and wiping companies stay in the CLI (``python -m app.platform``), which holds the
owner database URL and the provisioning client; this route reads with the runtime role, each
tenant's counts inside its own row-level-security scope, and the users from the read-only user
directory. When the directory cannot be read, ``users`` is null rather than the list failing.
"""

import uuid
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import CurrentUser
from app.db import get_engine, tenant_session
from app.directory import Directory, DirectoryUnavailableError, get_directory
from app.platform.auth import require_platform_owner
from app.platform.models import PlatformSettings

router = APIRouter(prefix="/platform/companies", tags=["platform"])

Owner = Annotated[CurrentUser, Depends(require_platform_owner())]


class CompanyView(BaseModel):
    name: str
    tenant_id: uuid.UUID
    users: int | None  # null when the user directory cannot be read
    projects: int
    licence_ends_on: date | None
    label: Literal["platform", "demo", ""]


@router.get("")
async def list_companies(
    user: Owner, directory: Annotated[Directory, Depends(get_directory)]
) -> list[CompanyView]:
    special: dict[uuid.UUID, Literal["platform", "demo"]] = {}
    async with AsyncSession(get_engine()) as session, session.begin():
        settings = await session.get(PlatformSettings, 1)
        if settings is not None and settings.platform_tenant_id is not None:
            special[settings.platform_tenant_id] = "platform"
        if settings is not None and settings.demo_tenant_id is not None:
            special[settings.demo_tenant_id] = "demo"
        tenants = (
            await session.execute(text("select id, name from tenants order by name, id"))
        ).all()
    rows: list[CompanyView] = []
    directory_up = True
    for tenant in tenants:
        async with tenant_session(tenant.id) as session:
            counts = (
                await session.execute(
                    text(
                        "select (select count(*) from projects where tenant_id = :t) as projects, "
                        "(select max(ends_on) from licences where tenant_id = :t) as ends_on"
                    ),
                    {"t": tenant.id},
                )
            ).one()
        users: int | None = None
        if directory_up:
            try:
                users = len(await directory.users(tenant.id))
            except DirectoryUnavailableError:
                directory_up = False  # do not wait on it again for every other company
        rows.append(
            CompanyView(
                name=tenant.name,
                tenant_id=tenant.id,
                users=users,
                projects=int(counts.projects),
                licence_ends_on=counts.ends_on,
                label=special.get(tenant.id, ""),
            )
        )
    return rows
