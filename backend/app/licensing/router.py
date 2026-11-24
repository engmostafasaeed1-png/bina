"""Licence API (admin only): upload a licence file, read the status and the history."""

from collections.abc import Callable, Coroutine
from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, Response
from fastapi.routing import APIRoute
from pydantic import BaseModel

from app.audit import record_event
from app.auth import CurrentUser, current_user
from app.config import Settings, get_settings
from app.db import tenant_session
from app.licensing.envelope import MAX_BYTES, LicenceFileError
from app.licensing.state import LicenceStatus, VerifiedLicence, load_state
from app.licensing.store import accept_licence, audit_refusal
from app.roles import ForbiddenError, forbidden_handler, require_roles

TOO_LARGE_MESSAGE = "This file is over 64 KB. Upload the .bina-licence file you were sent."
LENGTH_REQUIRED_MESSAGE = "Send the request with a Content-Length header."
_MULTIPART_OVERHEAD = 16 * 1024


class LicenceUploadRoute(APIRoute):
    """Refuse a missing or oversize body before Starlette spools it, and audit that refusal.

    Dependencies run only after the body is parsed, so this wraps the handler: it signs the
    caller in itself, and for an admin writes ``licence.refused`` (``too_large`` or
    ``length_required``) before answering 413 or 411. A non-admin gets 403 and a bad token 401, both
    without the body ever being read.
    """

    def get_route_handler(self) -> Callable[[Request], Coroutine[None, None, Response]]:
        original = super().get_route_handler()

        async def handler(request: Request) -> Response:
            if request.method != "POST":
                return await original(request)
            declared = request.headers.get("content-length", "")
            if declared.isdigit() and int(declared) <= MAX_BYTES + _MULTIPART_OVERHEAD:
                return await original(request)
            try:
                user = await current_user(request.headers.get("authorization"))
            except HTTPException as exc:
                return JSONResponse(
                    status_code=exc.status_code, content={"detail": exc.detail}, headers=exc.headers
                )
            if "admin" not in user.roles:  # never parse this body: answer 403 straight away
                async with tenant_session(user.tenant_id) as session:
                    await record_event(
                        session,
                        user,
                        action="permission.denied",
                        target_type="route",
                        target_id=request.url.path,
                        outcome="refused",
                    )
                return await forbidden_handler(request, ForbiddenError())
            code, status, message = (
                ("too_large", 413, TOO_LARGE_MESSAGE)
                if declared.isdigit()
                else ("length_required", 411, LENGTH_REQUIRED_MESSAGE)
            )
            await audit_refusal(user, code, None)
            return JSONResponse(status_code=status, content={"detail": message, "code": code})

        return handler


router = APIRouter(prefix="/licence", tags=["licence"], route_class=LicenceUploadRoute)

# Only an admin uploads or reads licences; ``require_roles`` lets admin through.
AdminUser = Annotated[CurrentUser, Depends(require_roles())]

MESSAGES: dict[str, str] = {
    "not_a_licence": "This isn't a Bina licence file. Upload the .bina-licence file you were sent.",
    "untrusted_key": "This licence was not signed by a key Bina trusts.",
    "bad_signature": "This licence file was changed or damaged. Ask for a new copy.",
    "invalid_payload": "This licence file is incomplete or invalid. Ask for a new copy.",
    "wrong_tenant": "This licence was issued to a different company.",
    "wrong_edition": "This licence is for a different edition of Bina.",
    "not_newer": "This licence is not newer than the one already stored.",
    "duplicate_licence_id": "A licence with this ID is already stored.",
}


class LicenceView(BaseModel):
    licence_id: str
    customer_name: str
    edition: str
    seat_mode: str
    modules: list[str]
    seats: int | dict[str, int] | None  # pooled: the shared count; per_module: seats per module
    starts_on: date
    ends_on: date
    grace_days: int
    issued_at: datetime
    notes: str
    accepted_at: datetime
    warnings: list[str]


class LicenceStatusView(BaseModel):
    status: LicenceStatus
    days_left: int | None
    grace_ends_on: date | None
    current: LicenceView | None
    pending: list[LicenceView]
    history: list[LicenceView]
    dev_licence: bool


def view(licence: VerifiedLicence, warnings: list[str] | None = None) -> LicenceView:
    payload = licence.payload
    seats = payload.seats if isinstance(payload.modules, list) else dict(payload.modules)
    return LicenceView(
        licence_id=payload.licence_id,
        customer_name=payload.customer_name,
        edition=payload.edition,
        seat_mode=payload.seat_mode,
        modules=list(payload.modules),
        seats=seats,
        starts_on=payload.starts_on,
        ends_on=payload.ends_on,
        grace_days=payload.grace_days,
        issued_at=payload.issued_at,
        notes=payload.notes,
        accepted_at=licence.accepted_at,
        warnings=list(licence.warnings) if warnings is None else warnings,
    )


@router.get("", response_model=LicenceStatusView)
async def get_licence(user: AdminUser) -> LicenceStatusView:
    async with tenant_session(user.tenant_id) as session:
        entitlements, verified = await load_state(session, user.tenant_id)
    shown = {entitlements.current.row_id} if entitlements.current else set()
    shown.update(p.row_id for p in entitlements.pending)
    history = [v for v in reversed(verified) if v.row_id not in shown]
    return LicenceStatusView(
        status=entitlements.status,
        days_left=entitlements.days_left,
        grace_ends_on=entitlements.grace_ends_on,
        current=view(entitlements.current) if entitlements.current else None,
        pending=[view(p) for p in entitlements.pending],
        history=[view(h) for h in history],
        dev_licence=entitlements.dev_licence,
    )


@router.post("", status_code=201, response_model=LicenceView)
async def upload_licence(
    user: AdminUser,
    settings: Annotated[Settings, Depends(get_settings)],
    file: Annotated[UploadFile, File()],
) -> LicenceView | JSONResponse:
    data = await file.read(MAX_BYTES + 1)  # one byte past the limit is enough
    try:
        text = data.decode("utf-8", errors="replace")  # bad bytes then fail as not_a_licence
        async with tenant_session(user.tenant_id) as session:
            accepted = await accept_licence(session, user, text, settings)
            _, verified = await load_state(session, user.tenant_id)
    except LicenceFileError as exc:
        return JSONResponse(
            status_code=422, content={"detail": MESSAGES[exc.code], "code": exc.code}
        )
    stored = next(v for v in verified if v.row_id == accepted.row_id)
    return view(stored, accepted.warnings)
