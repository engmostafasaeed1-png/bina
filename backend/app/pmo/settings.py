"""PMO project settings: the currency, own organisation and ERP details imports rely on.

The routes carry no licence guard of their own: ``app.pmo.api.router`` includes this router and
holds the one ``module_guard("pmo")`` for every PMO route.
"""

import re
import uuid
from typing import Annotated, Final

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import record_event
from app.auth import CurrentUser
from app.db import tenant_session
from app.pmo.mail import recompute_directions
from app.pmo.models import PmoProject
from app.pmo.reasons import PmoError
from app.projects.models import Project
from app.roles import CAN_DECIDE, CAN_READ, require_roles

ERP_SYSTEMS: Final = ("oracle_fusion", "sap_s4hana", "sap_b1")
_CURRENCY = re.compile(r"[A-Z]{3}")

settings_router = APIRouter(tags=["pmo"])


class PmoSettingsIn(BaseModel):
    """The editable settings. A blank value clears the setting."""

    currency: str | None = None
    own_organisation: str | None = None
    erp_system: str | None = None
    erp_project_ref: str | None = None


class PmoSettingsOut(PmoSettingsIn):
    """The settings as stored; ``p6_project_code`` is set by schedule imports, never by hand."""

    p6_project_code: str | None = None


def _clean(value: str | None) -> str | None:
    stripped = (value or "").strip()
    return stripped or None


async def ensure_project(session: AsyncSession, project_id: uuid.UUID) -> None:
    """404 ``project_not_found`` unless the project exists in the caller's tenant."""
    found = (
        await session.execute(select(Project.id).where(Project.id == project_id))
    ).scalar_one_or_none()
    if found is None:
        raise PmoError(404, "project_not_found")


def _validated(body: PmoSettingsIn) -> PmoSettingsIn:
    cleaned = PmoSettingsIn(
        currency=_clean(body.currency),
        own_organisation=_clean(body.own_organisation),
        erp_system=_clean(body.erp_system),
        erp_project_ref=_clean(body.erp_project_ref),
    )
    if cleaned.currency is not None and not _CURRENCY.fullmatch(cleaned.currency):
        raise PmoError(422, "invalid_currency")
    if cleaned.erp_system is not None and cleaned.erp_system not in ERP_SYSTEMS:
        raise PmoError(422, "invalid_erp_system")
    return cleaned


def _view(row: PmoProject | None) -> PmoSettingsOut:
    if row is None:
        return PmoSettingsOut()
    return PmoSettingsOut(
        currency=row.currency,
        own_organisation=row.own_organisation,
        erp_system=row.erp_system,
        erp_project_ref=row.erp_project_ref,
        p6_project_code=row.p6_project_code,
    )


@settings_router.get("/projects/{project_id}/pmo/settings")
async def get_pmo_settings(
    project_id: uuid.UUID, user: Annotated[CurrentUser, Depends(require_roles(*CAN_READ))]
) -> PmoSettingsOut:
    async with tenant_session(user.tenant_id) as session:
        await ensure_project(session, project_id)
        return _view(await session.get(PmoProject, project_id))


@settings_router.put("/projects/{project_id}/pmo/settings")
async def put_pmo_settings(
    project_id: uuid.UUID,
    body: PmoSettingsIn,
    user: Annotated[CurrentUser, Depends(require_roles(*CAN_DECIDE))],
) -> PmoSettingsOut:
    new = _validated(body)
    async with tenant_session(user.tenant_id) as session:
        await ensure_project(session, project_id)
        row = await session.get(PmoProject, project_id)
        if row is None:
            row = PmoProject(tenant_id=user.tenant_id, project_id=project_id, updated_by="")
            session.add(row)
        changed = [
            name for name in PmoSettingsIn.model_fields if getattr(row, name) != getattr(new, name)
        ]
        for name in PmoSettingsIn.model_fields:
            setattr(row, name, getattr(new, name))
        row.updated_by = user.user_id
        row.updated_at = func.now()
        await session.flush()
        if "own_organisation" in changed:  # every mail is in or out relative to the new name
            await recompute_directions(session, project_id, new.own_organisation)
        await record_event(
            session,
            user,
            action="pmo.settings.updated",
            target_type="project",
            target_id=str(project_id),
            data={"changed": changed},
        )
        return _view(row)
