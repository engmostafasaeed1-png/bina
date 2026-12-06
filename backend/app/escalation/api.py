"""Price escalation API. The tenant's index library: series, monthly values, CSV upload and a
names-only catalogue. Reads need CAN_READ, changes CAN_DECIDE, CSV uploads CAN_UPLOAD (admin
passes)."""

import uuid
from collections.abc import Callable, Coroutine
from typing import Annotated, ClassVar, Final, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import JSONResponse
from pydantic import Field
from sqlalchemy import text

from app.audit import record_event
from app.auth import CurrentUser, current_user
from app.db import tenant_session
from app.documents.router import SizeLimitedRoute
from app.escalation import library, periods, setup, view
from app.escalation.catalogue import CATALOGUE, CatalogueEntry
from app.escalation.csvio import CsvInvalid, parse_index_csv, parse_period_csv
from app.escalation.errors import MESSAGES, EscalationError
from app.escalation.export import export_csv
from app.escalation.schemas import (
    ContractIn,
    EscalationView,
    PeriodIn,
    PmoProposal,
    SeriesIn,
    SeriesView,
    SuggestIn,
    ValueIn,
    ValuesSaved,
    ValueView,
)
from app.escalation.suggest import MAX_CLAUSE_CHARS
from app.licensing import state
from app.licensing.enforce import LicenceDenied, licence_denied_handler, module_guard
from app.roles import (
    CAN_DECIDE,
    CAN_READ,
    CAN_UPLOAD,
    ForbiddenError,
    forbidden_handler,
    require_roles,
)
from app.worker.queue import enqueue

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


async def _parse_csv[T](file: UploadFile, parser: Callable[[bytes], T]) -> T:
    """Read an uploaded CSV (at most 1 MB, else 413 ``file_too_large``) and parse it all or
    nothing: any bad row is 422 ``csv_invalid`` with ``rows: [{row, error}]``."""
    data = await file.read(MAX_CSV_BYTES + 1)
    if len(data) > MAX_CSV_BYTES:
        raise EscalationError(413, "file_too_large")
    try:
        return parser(data)
    except CsvInvalid as exc:
        raise EscalationError(
            422, "csv_invalid", {"rows": [{"row": r.row, "error": r.error} for r in exc.rows]}
        ) from None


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
    parsed = await _parse_csv(file, parse_index_csv)
    values = [ValueIn(month=m, value=v, status=s) for m, v, s in parsed]
    async with tenant_session(user.tenant_id) as session:
        return await library.save_values(session, user, series_id, values, source="csv")


@router.get("/projects/{project_id}/escalation")
async def get_escalation(project_id: uuid.UUID, user: Readers) -> EscalationView:
    """The setup, the calculation per period, the forecast and the warnings (``contract`` is
    null before the setup is saved)."""
    async with tenant_session(user.tenant_id) as session:
        return await view.escalation_view(session, user, project_id, view.riyadh_today())


@router.get("/projects/{project_id}/escalation/export.csv")
async def get_export(
    project_id: uuid.UUID, user: Readers, lang: Annotated[Literal["en", "ar"], Query()] = "en"
) -> Response:
    """The results as a CSV file (UTF-8 with BOM), audited."""
    async with tenant_session(user.tenant_id) as session:
        project = await setup.load_project(session, project_id)
        full = await view.escalation_view(session, user, project_id, view.riyadh_today())
        if full.contract is None:
            raise EscalationError(409, "setup_required")
        await record_event(
            session,
            user,
            "escalation.exported",
            "escalation_contract",
            str(full.contract.id),
            data={
                "contract_id": str(full.contract.id),
                "lang": lang,
                "periods": len(full.contract.periods),
            },
        )
        data = export_csv(full, lang)
        filename = f"escalation-{project.code}.csv"
    return Response(
        content=data,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}",
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.put("/projects/{project_id}/escalation")
async def put_escalation(project_id: uuid.UUID, body: ContractIn, user: Deciders) -> EscalationView:
    """Create or update the project's setup (formula, base month, threshold, cap)."""
    async with tenant_session(user.tenant_id) as session:
        await setup.save_contract(session, user, project_id, body)
        return await view.escalation_view(session, user, project_id, view.riyadh_today())


@router.put("/projects/{project_id}/escalation/periods")
async def put_periods(
    project_id: uuid.UUID,
    body: Annotated[list[PeriodIn], Field(max_length=periods.MAX_PERIODS)],
    user: Deciders,
) -> EscalationView:
    """Replace the list of payment periods."""
    async with tenant_session(user.tenant_id) as session:
        await setup.load_project(session, project_id)
        contract = await setup.require_contract(session, project_id, lock=True)
        await periods.save_periods(session, user, contract, body)
        return await view.escalation_view(session, user, project_id, view.riyadh_today())


@router.get("/projects/{project_id}/escalation/pmo-periods")
async def get_pmo_periods(project_id: uuid.UUID, user: Readers) -> PmoProposal:
    """The amounts invoiced per month in the PMO cost lines, as a proposal (nothing is saved).
    Needs the ``pmo`` licence as well."""
    async with tenant_session(user.tenant_id) as session:
        ent = await state.load_entitlements(session, user.tenant_id)
        if "pmo" not in ent.licensed:
            raise LicenceDenied("module_not_licensed")
        project = await setup.load_project(session, project_id)
        contract = await setup.require_contract(session, project_id)
        return await periods.pmo_proposal(session, project, contract)


@upload_router.post("/projects/{project_id}/escalation/periods/csv")
async def post_periods_csv(
    project_id: uuid.UUID, file: Annotated[UploadFile, File()], user: Uploaders
) -> ValuesSaved:
    """Upload ``month,amount[,note]``: months are added or updated, the others stay. All or
    nothing."""
    parsed = await _parse_csv(file, parse_period_csv)
    rows = [PeriodIn(month=m, amount=a, source="csv", note=n) for m, a, n in parsed]
    async with tenant_session(user.tenant_id) as session:
        await setup.load_project(session, project_id)
        contract = await setup.require_contract(session, project_id, lock=True)
        return await periods.upsert_periods(session, user, contract, rows, source="csv")


@router.post("/projects/{project_id}/escalation/suggest", status_code=202)
async def post_suggest(
    project_id: uuid.UUID, body: SuggestIn, user: Deciders
) -> dict[str, uuid.UUID]:
    """Ask the AI to propose the formula from the pasted clause text. Only a suggestion is
    stored; the saved formula is never changed. 409 ``setup_required`` before the setup is
    saved, 422 ``clause_too_long`` over 20,000 characters. The job ends ``skipped`` when the
    company has no usable AI. While a suggestion job of the contract is queued or running, its id
    is returned and no second job is queued."""
    if len(body.clause_text) > MAX_CLAUSE_CHARS:
        raise EscalationError(422, "clause_too_long")
    async with tenant_session(user.tenant_id) as session:
        await setup.load_project(session, project_id)
        contract = await setup.require_contract(session, project_id, lock=True)
        pending = (
            await session.execute(
                text(
                    "select id from jobs where kind = 'escalation_suggest' and ref_id = :c "
                    "and status in ('queued', 'running') limit 1"
                ),
                {"c": contract.id},
            )
        ).scalar_one_or_none()
        if pending is not None:
            return {"job_id": pending}
        contract.clause_text = body.clause_text
        contract.suggestion = None
        contract.suggested_at = None
        job_id = await enqueue(session, user.tenant_id, "escalation_suggest", contract.id)
        await record_event(
            session,
            user,
            "escalation.suggestion_requested",
            "escalation_contract",
            str(contract.id),
            data={"contract_id": str(contract.id), "chars": len(body.clause_text)},
        )
    return {"job_id": job_id}


router.include_router(upload_router)
