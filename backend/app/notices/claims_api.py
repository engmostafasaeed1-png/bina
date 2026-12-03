"""Claims API (Plan 10 Task 2): a developer project's claims, one claim to review, and the
changes a contracts manager makes to it. The logic is in ``app.notices.claims``."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from app.auth import CurrentUser
from app.db import tenant_session
from app.licensing.enforce import module_guard
from app.notices.claims import (
    ClaimChanges,
    ClaimReview,
    ClaimSummary,
    claim_review,
    list_claims,
    update_claim,
)
from app.roles import CAN_DECIDE, CAN_READ, require_roles

router = APIRouter(tags=["claims"], dependencies=[Depends(module_guard("notices_claims"))])

CLAIM_NOT_FOUND = "Claim not found."


@router.get("/projects/{project_id}/claims", response_model=list[ClaimSummary])
async def get_claims(
    project_id: uuid.UUID, user: Annotated[CurrentUser, Depends(require_roles(*CAN_READ))]
) -> list[ClaimSummary]:
    """The project's claims, newest first (404 when the company has no such project)."""
    async with tenant_session(user.tenant_id) as session:
        try:
            return await list_claims(session, project_id)
        except LookupError:
            raise HTTPException(status_code=404, detail="Project not found.") from None


@router.get("/claims/{claim_id}", response_model=ClaimReview)
async def get_claim(
    claim_id: uuid.UUID, user: Annotated[CurrentUser, Depends(require_roles(*CAN_READ))]
) -> ClaimReview:
    async with tenant_session(user.tenant_id) as session:
        try:
            return await claim_review(session, claim_id)
        except LookupError:
            raise HTTPException(status_code=404, detail=CLAIM_NOT_FOUND) from None


@router.patch("/claims/{claim_id}", response_model=ClaimReview)
async def patch_claim(
    claim_id: uuid.UUID,
    body: ClaimChanges,
    user: Annotated[CurrentUser, Depends(require_roles(*CAN_DECIDE))],
) -> ClaimReview:
    """Change the claimed days, activity codes or status (contracts manager or admin)."""
    async with tenant_session(user.tenant_id) as session:
        try:
            return await update_claim(session, user, claim_id, body)
        except LookupError:
            raise HTTPException(status_code=404, detail=CLAIM_NOT_FOUND) from None
