"""Settings API (admin only): time zone, weekend, holidays and the letterhead template."""

import logging
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, UploadFile
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel

from app.auth import CurrentUser
from app.db import tenant_session
from app.documents.router import SizeLimitedRoute, get_object_store
from app.documents.storage import ObjectStore
from app.licensing.enforce import module_guard
from app.roles import require_roles
from app.tenants import settings as tenant_settings
from app.tenants.settings import LETTERHEAD_MAX_BYTES, MESSAGES, SettingsError

logger = logging.getLogger(__name__)

# The guard sits on the parent router only: ``upload_router`` (letterhead) is included into it.
router = APIRouter(
    prefix="/settings", tags=["settings"], dependencies=[Depends(module_guard("core"))]
)

# Only the admin changes or reads settings; ``require_roles`` lets admin through.
AdminUser = Annotated[CurrentUser, Depends(require_roles())]


def _error(exc: SettingsError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code, content={"detail": exc.message, "code": exc.code}
    )


class HolidayView(BaseModel):
    day: date
    name: str


class SettingsView(BaseModel):
    timezone: str
    weekend: list[int]  # 0-6, 0 = Sunday
    holidays: list[HolidayView]
    has_letterhead: bool


class SettingsIn(BaseModel):
    # Checked by app.tenants.settings so a bad value gets its own code, not a generic 422.
    timezone: Any = None
    weekend: Any = None


class HolidayIn(BaseModel):
    name: Any = None


class LetterheadView(BaseModel):
    has_letterhead: bool
    size_bytes: int


async def _view(user: CurrentUser) -> SettingsView:
    async with tenant_session(user.tenant_id) as session:
        zone, weekend, key = await tenant_settings.current(session, user.tenant_id)
        days = await tenant_settings.holidays(session, user.tenant_id)
    return SettingsView(
        timezone=zone,
        weekend=weekend,
        holidays=[HolidayView(day=h.day, name=h.name) for h in days],
        has_letterhead=key is not None,
    )


@router.get("")
async def get_settings_view(user: AdminUser) -> SettingsView:
    return await _view(user)


@router.put("", response_model=SettingsView)
async def put_settings(body: SettingsIn, user: AdminUser) -> SettingsView | JSONResponse:
    """Change the time zone and weekend. Existing clocks keep their computed due dates."""
    try:
        async with tenant_session(user.tenant_id) as session:
            await tenant_settings.update_settings(session, user, body.timezone, body.weekend)
    except SettingsError as exc:
        return _error(exc)
    return await _view(user)


@router.get("/holidays/{day}", response_model=HolidayView)
async def get_holiday(day: date, user: AdminUser) -> HolidayView | JSONResponse:
    try:
        async with tenant_session(user.tenant_id) as session:
            holiday = await tenant_settings.get_holiday(session, user.tenant_id, day)
            return HolidayView(day=holiday.day, name=holiday.name)
    except SettingsError as exc:
        return _error(exc)


@router.put("/holidays/{day}", response_model=HolidayView)
async def put_holiday(day: date, body: HolidayIn, user: AdminUser) -> HolidayView | JSONResponse:
    try:
        async with tenant_session(user.tenant_id) as session:
            name = await tenant_settings.put_holiday(session, user, day, body.name)
    except SettingsError as exc:
        return _error(exc)
    return HolidayView(day=day, name=name)


@router.delete("/holidays/{day}", status_code=204)
async def delete_holiday(day: date, user: AdminUser) -> Response:
    try:
        async with tenant_session(user.tenant_id) as session:
            await tenant_settings.delete_holiday(session, user, day)
    except SettingsError as exc:
        return _error(exc)
    return Response(status_code=204)


class LetterheadRoute(SizeLimitedRoute):
    """The documents upload checks (sign-in, Content-Length, declared size) at 5 MB."""

    max_bytes = LETTERHEAD_MAX_BYTES
    too_large_message = MESSAGES["too_large"]


# Included into ``router`` below, which adds the /settings prefix.
upload_router = APIRouter(route_class=LetterheadRoute)


@upload_router.put("/letterhead", response_model=LetterheadView)
async def put_letterhead(
    user: AdminUser,
    store: Annotated[ObjectStore, Depends(get_object_store)],
    file: Annotated[UploadFile, File()],
) -> LetterheadView | JSONResponse:
    """Store a ``.docx`` letterhead (object storage, not documents) for draft letters."""
    data = await file.read(LETTERHEAD_MAX_BYTES + 1)  # one byte past the limit is enough
    try:
        async with tenant_session(user.tenant_id) as session:
            size = await tenant_settings.set_letterhead(session, store, user, data)
    except SettingsError as exc:
        return _error(exc)
    return LetterheadView(has_letterhead=True, size_bytes=size)


@router.delete("/letterhead", status_code=204)
async def delete_letterhead(
    user: AdminUser, store: Annotated[ObjectStore, Depends(get_object_store)]
) -> Response:
    try:
        async with tenant_session(user.tenant_id) as session:
            key = await tenant_settings.remove_letterhead(session, user)
    except SettingsError as exc:
        return _error(exc)
    try:
        await store.delete(key)  # after commit: the row no longer points at it
    except Exception as exc:
        logger.warning("Removing the letterhead object failed with %s", type(exc).__name__)
    return Response(status_code=204)


router.include_router(upload_router)
