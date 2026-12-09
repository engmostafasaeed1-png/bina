"""Escrow API (off-plan escrow tracker): setup, stages, certificates, files and typed-in progress
of an employer project. Reads need CAN_READ, changes CAN_DECIDE (admin passes). Any project that
is not the company's own as employer answers 404 ``escrow_not_available``."""

import tempfile
import uuid
from collections.abc import Callable, Coroutine, Iterator
from typing import Annotated, ClassVar, Final
from urllib.parse import quote

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
)
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import Field
from sqlalchemy import select, text

from app.audit import record_event
from app.auth import CurrentUser, current_user
from app.db import tenant_session
from app.documents.router import SizeLimitedRoute, get_object_store
from app.documents.storage import ObjectStore
from app.escrow import draws, ledger, setup
from app.escrow.errors import EscrowError
from app.escrow.files import MAX_BYTES, store_file
from app.escrow.models import EscrowFile
from app.escrow.pack import write_pack
from app.escrow.schemas import (
    AccountIn,
    CertificateIn,
    CertificateView,
    DrawChange,
    DrawIn,
    DrawSummary,
    DrawView,
    EscrowView,
    FileKind,
    FileView,
    ManualProgressIn,
    MatchIn,
    PaymentView,
    StageIn,
    StatementLineView,
    UndoView,
    UnitView,
)
from app.licensing.enforce import LicenceDenied, licence_denied_handler, module_guard
from app.roles import CAN_DECIDE, CAN_READ, ForbiddenError, forbidden_handler, require_roles
from app.worker.queue import enqueue

MODULE: Final = "offplan_escrow"

Readers = Annotated[CurrentUser, Depends(require_roles(*CAN_READ))]
Deciders = Annotated[CurrentUser, Depends(require_roles(*CAN_DECIDE))]


class EscrowUploadRoute(SizeLimitedRoute):
    """The token, the licence and the deciding role are checked before Starlette spools the
    body, then the size checks of ``SizeLimitedRoute``; same 401 / 403 bodies as the
    dependencies, which still run on the route."""

    max_bytes: ClassVar[int] = MAX_BYTES
    too_large_message: ClassVar[str] = "The file is larger than 25 MB."

    def get_route_handler(self) -> Callable[[Request], Coroutine[None, None, Response]]:
        size_checked = super().get_route_handler()

        async def handler(request: Request) -> Response:
            try:
                user = await current_user(request.headers.get("authorization"))
                await module_guard(MODULE)(request, user)
                await require_roles(*CAN_DECIDE)(request, user)
            except HTTPException as exc:
                return JSONResponse(
                    status_code=exc.status_code, content={"detail": exc.detail}, headers=exc.headers
                )
            except LicenceDenied as exc:
                return await licence_denied_handler(request, exc)
            except ForbiddenError as exc:
                return await forbidden_handler(request, exc)
            return await size_checked(request)

        return handler


def _download_headers(filename: str) -> dict[str, str]:
    return {
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}",
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
    }


router = APIRouter(tags=["escrow"], dependencies=[Depends(module_guard(MODULE))])
upload_router = APIRouter(tags=["escrow"], route_class=EscrowUploadRoute)


@router.get("/projects/{project_id}/escrow")
async def get_escrow(project_id: uuid.UUID, user: Readers) -> EscrowView:
    async with tenant_session(user.tenant_id) as session:
        await setup.employer_project(session, project_id)
        return await setup.escrow_view(session, project_id)


@router.put("/projects/{project_id}/escrow")
async def put_escrow(project_id: uuid.UUID, body: AccountIn, user: Deciders) -> EscrowView:
    """Create or change the escrow account (licence number and bank are required)."""
    async with tenant_session(user.tenant_id) as session:
        await setup.employer_project(session, project_id)
        await setup.save_account(session, user, project_id, body)
        return await setup.escrow_view(session, project_id)


@router.put("/projects/{project_id}/escrow/stages")
async def put_stages(
    project_id: uuid.UUID,
    body: Annotated[list[StageIn], Field(max_length=100)],
    user: Deciders,
) -> EscrowView:
    """Replace the stages. 409 ``stage_has_draw`` for a stage with a draw that is removed, or
    one whose release changes while its draw is not rejected."""
    async with tenant_session(user.tenant_id) as session:
        await setup.employer_project(session, project_id)
        account = await setup.require_account(session, project_id)
        await setup.save_stages(session, user, account, body)
        return await setup.escrow_view(session, project_id)


@router.post("/projects/{project_id}/escrow/certificates", status_code=201)
async def post_certificate(
    project_id: uuid.UUID, body: CertificateIn, user: Deciders
) -> CertificateView:
    async with tenant_session(user.tenant_id) as session:
        await setup.employer_project(session, project_id)
        account = await setup.require_account(session, project_id)
        return setup.certificate_view(await setup.add_certificate(session, user, account, body))


@router.post("/projects/{project_id}/escrow/manual-progress", status_code=201)
async def post_manual_progress(
    project_id: uuid.UUID, body: ManualProgressIn, user: Deciders
) -> EscrowView:
    """Type in expected progress; 409 ``schedule_exists`` once the project has a P6 update."""
    async with tenant_session(user.tenant_id) as session:
        await setup.employer_project(session, project_id)
        account = await setup.require_account(session, project_id)
        await setup.add_manual_progress(session, user, account, body)
        return await setup.escrow_view(session, project_id)


Q = Annotated[str | None, Query(max_length=100)]
Status = Annotated[str | None, Query(max_length=40)]
Limit = Annotated[int, Query(ge=1, le=ledger.LIST_LIMIT)]
Offset = Annotated[int, Query(ge=0)]


@router.get("/projects/{project_id}/escrow/units")
async def list_units(
    project_id: uuid.UUID,
    user: Readers,
    q: Q = None,
    status: Status = None,
    limit: Limit = 200,
    offset: Offset = 0,
) -> list[UnitView]:
    async with tenant_session(user.tenant_id) as session:
        await setup.employer_project(session, project_id)
        account = await setup.get_account(session, project_id)
        if account is None:
            return []
        return await ledger.list_units(session, account.id, q, status, limit, offset)


@router.get("/projects/{project_id}/escrow/payments")
async def list_payments(
    project_id: uuid.UUID,
    user: Readers,
    q: Q = None,
    status: Status = None,
    limit: Limit = 200,
    offset: Offset = 0,
) -> list[PaymentView]:
    """``status`` is the payment kind: reservation, instalment or refund."""
    async with tenant_session(user.tenant_id) as session:
        await setup.employer_project(session, project_id)
        account = await setup.get_account(session, project_id)
        if account is None:
            return []
        return await ledger.list_payments(session, account.id, q, status, limit, offset)


@router.get("/projects/{project_id}/escrow/statement")
async def list_statement(
    project_id: uuid.UUID,
    user: Readers,
    q: Q = None,
    status: Status = None,
    limit: Limit = 200,
    offset: Offset = 0,
) -> list[StatementLineView]:
    """``status`` is ``matched`` or ``unmatched`` (against a draw)."""
    async with tenant_session(user.tenant_id) as session:
        await setup.employer_project(session, project_id)
        account = await setup.get_account(session, project_id)
        if account is None:
            return []
        return await ledger.list_statement(session, account, q, status, limit, offset)


@router.post("/escrow/statement-lines/{line_id}/match")
async def match_statement_line(
    line_id: uuid.UUID, body: MatchIn, user: Deciders
) -> StatementLineView:
    """Confirm a bank line against a draw, or clear it with ``draw_id: null``."""
    async with tenant_session(user.tenant_id) as session:
        return await ledger.match_line(session, user, line_id, body.draw_id)


@router.delete("/escrow/statement-lines/{line_id}", status_code=204)
async def delete_statement_line(line_id: uuid.UUID, user: Deciders) -> Response:
    """Delete one bank statement line (its match to a draw goes with it)."""
    async with tenant_session(user.tenant_id) as session:
        await ledger.delete_statement_line(session, user, line_id)
    return Response(status_code=204)


@router.delete("/escrow/payments/{payment_id}", status_code=204)
async def delete_payment(payment_id: uuid.UUID, user: Deciders) -> Response:
    """Delete one buyer payment."""
    async with tenant_session(user.tenant_id) as session:
        await ledger.delete_payment(session, user, payment_id)
    return Response(status_code=204)


@router.post("/escrow/imports/{import_id}/undo")
async def undo_import(import_id: uuid.UUID, user: Deciders) -> UndoView:
    """Undo an escrow import: its payments and statement lines go, and the units it created
    that no later file holds (409 ``import_not_done`` unless it finished loading)."""
    async with tenant_session(user.tenant_id) as session:
        return await ledger.undo_import(session, user, import_id)


@router.get("/projects/{project_id}/escrow/draws")
async def list_draws(project_id: uuid.UUID, user: Readers) -> list[DrawSummary]:
    async with tenant_session(user.tenant_id) as session:
        await setup.employer_project(session, project_id)
        account = await setup.get_account(session, project_id)
        return [] if account is None else await draws.draw_summaries(session, account.id)


@router.post("/projects/{project_id}/escrow/draws", status_code=201)
async def post_draw(project_id: uuid.UUID, body: DrawIn, user: Deciders) -> DrawView:
    """A new draft draw for a stage; 409 ``stage_has_draw`` when it has a live draw."""
    async with tenant_session(user.tenant_id) as session:
        await setup.employer_project(session, project_id)
        account = await setup.require_account(session, project_id)
        return await draws.draw_view(session, await draws.create_draw(session, user, account, body))


@router.get("/escrow/draws/{draw_id}")
async def get_draw(draw_id: uuid.UUID, user: Readers) -> DrawView:
    async with tenant_session(user.tenant_id) as session:
        draw, _ = await draws.load_draw(session, draw_id)
        return await draws.draw_view(session, draw)


@router.patch("/escrow/draws/{draw_id}")
async def patch_draw(draw_id: uuid.UUID, body: DrawChange, user: Deciders) -> DrawView:
    """Move a draw along and/or edit it: 409 ``bad_transition`` / ``draw_locked``."""
    async with tenant_session(user.tenant_id) as session:
        return await draws.draw_view(session, await draws.change_draw(session, user, draw_id, body))


@router.delete("/escrow/draws/{draw_id}", status_code=204)
async def delete_draw(draw_id: uuid.UUID, user: Deciders) -> Response:
    """Delete a draft draw (409 ``draw_not_draft`` once it has left ``draft``)."""
    async with tenant_session(user.tenant_id) as session:
        await draws.delete_draw(session, user, draw_id)
    return Response(status_code=204)


@router.post("/escrow/draws/{draw_id}/report", status_code=202)
async def post_report(draw_id: uuid.UUID, user: Deciders) -> dict[str, uuid.UUID]:
    """Ask the AI to write the report text of a draft draw (English and Arabic) from its facts.
    409 ``draw_locked`` once the draw has left ``draft``. The job ends ``skipped`` when the
    company has no usable AI, and the template text stays. While a report job of the draw is
    queued or running, its id is returned and no second job is queued."""
    async with tenant_session(user.tenant_id) as session:
        draw, account = await draws.load_draw(session, draw_id)
        await setup.lock_account(session, account.id)
        await session.refresh(draw)
        if draw.status != "draft":
            raise EscrowError(409, "draw_locked")
        pending = (
            await session.execute(
                text(
                    "select id from jobs where kind = 'escrow_report' and ref_id = :d "
                    "and status in ('queued', 'running') limit 1"
                ),
                {"d": draw.id},
            )
        ).scalar_one_or_none()
        if pending is not None:
            return {"job_id": pending}
        job_id = await enqueue(session, user.tenant_id, "escrow_report", draw.id)
        await record_event(
            session, user, "escrow.report_requested", "escrow_draw", str(draw.id), data={}
        )
    return {"job_id": job_id}


@router.post("/escrow/draws/{draw_id}/copy", status_code=201)
async def copy_draw(draw_id: uuid.UUID, user: Deciders) -> DrawView:
    """A new draft from a rejected draw."""
    async with tenant_session(user.tenant_id) as session:
        return await draws.draw_view(session, await draws.copy_draw(session, user, draw_id))


@upload_router.post("/projects/{project_id}/escrow/files", status_code=201)
async def post_file(
    project_id: uuid.UUID,
    kind: Annotated[FileKind, Form()],
    file: Annotated[UploadFile, File()],
    user: Deciders,
    store: Annotated[ObjectStore, Depends(get_object_store)],
) -> FileView:
    async with tenant_session(user.tenant_id) as session:
        await setup.employer_project(session, project_id)
        row = await store_file(session, store, user, project_id, kind, file)
        return FileView(
            id=row.id,
            kind=kind,
            filename=row.filename,
            content_type=row.content_type,
            size_bytes=row.size_bytes,
            uploaded_at=row.uploaded_at,
        )


@router.get("/escrow/files/{file_id}")
async def download_file(
    file_id: uuid.UUID, user: Readers, store: Annotated[ObjectStore, Depends(get_object_store)]
) -> Response:
    async with tenant_session(user.tenant_id) as session:
        row = (
            await session.execute(select(EscrowFile).where(EscrowFile.id == file_id))
        ).scalar_one_or_none()
        if row is None:
            raise EscrowError(404, "file_not_found")
        await setup.employer_project(session, row.project_id)
        key, content_type, filename = row.storage_key, row.content_type, row.filename
    return Response(
        content=await store.get(key),
        media_type=content_type,
        headers=_download_headers(filename),
    )


_PACK_IN_MEMORY: Final = 16 * 1024 * 1024  # a bigger pack is built on disk
_PACK_CHUNK: Final = 1024 * 1024


@router.get("/escrow/draws/{draw_id}/pack")
async def download_pack(
    draw_id: uuid.UUID, user: Readers, store: Annotated[ObjectStore, Depends(get_object_store)]
) -> Response:
    """The draw pack: a ZIP with the report in English and Arabic and the files. It is built in
    a temporary file (on disk past ``_PACK_IN_MEMORY`` bytes) and streamed from there."""
    spool = tempfile.SpooledTemporaryFile(max_size=_PACK_IN_MEMORY)  # noqa: SIM115 (closed below)
    try:
        async with tenant_session(user.tenant_id) as session:
            filename = await write_pack(session, store, draw_id, spool)
        size = spool.tell()
        spool.seek(0)
    except BaseException:
        spool.close()
        raise

    def chunks() -> Iterator[bytes]:
        try:
            while chunk := spool.read(_PACK_CHUNK):
                yield chunk
        finally:
            spool.close()

    headers = {**_download_headers(filename), "Content-Length": str(size)}
    return StreamingResponse(chunks(), media_type="application/zip", headers=headers)


router.include_router(upload_router)
