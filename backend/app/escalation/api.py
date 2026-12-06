"""Price escalation API. The tenant's index library: series, monthly values, CSV upload and a
names-only catalogue. Reads need CAN_READ, changes CAN_DECIDE, CSV uploads CAN_UPLOAD (admin
passes)."""

import uuid
from collections.abc import Callable, Coroutine
from typing import Annotated, ClassVar, Final

from fastapi import APIRouter, Depends, File, HTTPException, Request, Response, UploadFile
from fastapi.responses import JSONResponse
from pydantic import Field

from app.auth import CurrentUser, current_user
from app.db import tenant_session
from app.documents.router import SizeLimitedRoute
from app.escalation import library
from app.escalation.catalogue import CATALOGUE, CatalogueEntry
from app.escalation.csvio import CsvInvalid, parse_index_csv
from app.escalation.errors import MESSAGES, EscalationError
from app.escalation.schemas import (
    SeriesIn,
    SeriesView,
    ValueIn,
    ValuesSaved,
    ValueView,
)
from app.licensing.enforce import LicenceDenied, licence_denied_handler, module_guard
from app.roles import (
    CAN_DECIDE,
    CAN_READ,
    CAN_UPLOAD,
    ForbiddenError,
    forbidden_handler,
    require_roles,
)

MODULE: Final = "price_escalation"
MAX_CSV_BYTES: Final = 1024 * 1024
_MULTIPART_OVERHEAD: Final = 1024 * 1024

Readers = Annotated[CurrentUser, Depends(require_roles(*CAN_READ))]
Deciders = Annotated[CurrentUser, Depends(require_roles(*CAN_DECIDE))]
Uploaders = Annotated[CurrentUser, Depends(require_roles(*CAN_UPLOAD))]


class CsvUploadRoute(SizeLimitedRoute):
    """The token, the licence and the uploading role are checked before Starlette spools the
    body; an oversize declared body is 413 ``file_too_large``."""

    max_bytes: ClassVar[int] = MAX_CSV_BYTES
    too_large_message: ClassVar[str] = MESSAGES["file_too_large"]

    def get_route_handler(self) -> Callable[[Request], Coroutine[None, None, Response]]:
        size_checked = super().get_route_handler()

        async def handler(request: Request) -> Response:
            try:
                user = await current_user(request.headers.get("authorization"))
                await module_guard(MODULE)(request, user)
                await require_roles(*CAN_UPLOAD)(request, user)
            except HTTPException as exc:
                return JSONResponse(
                    status_code=exc.status_code, content={"detail": exc.detail}, headers=exc.headers
                )
            except LicenceDenied as exc:
                return await licence_denied_handler(request, exc)
            except ForbiddenError as exc:
                return await forbidden_handler(request, exc)
            declared = request.headers.get("content-length", "")
            if declared.isdigit() and int(declared) > MAX_CSV_BYTES + _MULTIPART_OVERHEAD:
                return JSONResponse(
                    status_code=413,
                    content={"detail": MESSAGES["file_too_large"], "code": "file_too_large"},
                )
            return await size_checked(request)

        return handler


router = APIRouter(tags=["escalation"], dependencies=[Depends(module_guard(MODULE))])
upload_router = APIRouter(tags=["escalation"], route_class=CsvUploadRoute)


@router.get("/escalation/catalogue")
async def get_catalogue(user: Readers) -> list[CatalogueEntry]:
    return list(CATALOGUE)


@router.get("/escalation/series")
async def get_series(user: Readers) -> list[SeriesView]:
    async with tenant_session(user.tenant_id) as session:
        return await library.list_series(session)


@router.post("/escalation/series", status_code=201)
async def post_series(body: SeriesIn, user: Deciders) -> SeriesView:
    async with tenant_session(user.tenant_id) as session:
        series = await library.save_series(session, user, None, body)
        return library.series_view(series)


@router.patch("/escalation/series/{series_id}")
async def patch_series(series_id: uuid.UUID, body: SeriesIn, user: Deciders) -> SeriesView:
    async with tenant_session(user.tenant_id) as session:
        series = await library.save_series(session, user, series_id, body)
        return library.series_view(series)


@router.delete("/escalation/series/{series_id}", status_code=204)
async def delete_series(series_id: uuid.UUID, user: Deciders) -> Response:
    async with tenant_session(user.tenant_id) as session:
        await library.delete_series(session, user, series_id)
    return Response(status_code=204)


@router.get("/escalation/series/{series_id}/values")
async def get_values(series_id: uuid.UUID, user: Readers) -> list[ValueView]:
    async with tenant_session(user.tenant_id) as session:
        return await library.list_values(session, series_id)


@router.put("/escalation/series/{series_id}/values")
async def put_values(
    series_id: uuid.UUID,
    body: Annotated[list[ValueIn], Field(max_length=library.MAX_VALUES)],
    user: Deciders,
) -> ValuesSaved:
    """Upsert the given months. 409 ``already_final`` if any would turn a final value back to
    provisional (nothing is saved then)."""
    async with tenant_session(user.tenant_id) as session:
        return await library.save_values(session, user, series_id, body, source="manual")


@upload_router.post("/escalation/series/{series_id}/values/csv")
async def post_values_csv(
    series_id: uuid.UUID, file: Annotated[UploadFile, File()], user: Uploaders
) -> ValuesSaved:
    """Upload ``month,value[,status]``. All or nothing: any bad row is 422 ``csv_invalid`` with
    ``rows: [{row, error}]``."""
    data = await file.read(MAX_CSV_BYTES + 1)
    if len(data) > MAX_CSV_BYTES:
        raise EscalationError(413, "file_too_large")
    try:
        parsed = parse_index_csv(data)
    except CsvInvalid as exc:
        raise EscalationError(
            422, "csv_invalid", {"rows": [{"row": r.row, "error": r.error} for r in exc.rows]}
        ) from None
    values = [ValueIn(month=m, value=v, status=s) for m, v, s in parsed]
    async with tenant_session(user.tenant_id) as session:
        return await library.save_values(session, user, series_id, values, source="csv")


router.include_router(upload_router)
