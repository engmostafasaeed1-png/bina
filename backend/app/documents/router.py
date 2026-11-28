import uuid
from collections.abc import Callable, Coroutine
from datetime import datetime
from typing import Annotated, ClassVar, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, Response
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from app.auth import SIGN_IN_MESSAGE, CurrentUser
from app.db import tenant_session
from app.documents.intake import (
    MAX_BYTES,
    MESSAGES,
    IntakeCode,
    IntakeError,
    discard_object,
    ingest_pdf,
)
from app.documents.models import Document
from app.documents.storage import ObjectStore
from app.licensing.enforce import module_guard
from app.roles import CAN_READ, CAN_UPLOAD, require_roles

# Allowance for multipart boundaries, the title field and headers on top of the file itself.
_MULTIPART_OVERHEAD = 1024 * 1024
_BODY_METHODS = frozenset({"POST", "PUT", "PATCH"})
LENGTH_REQUIRED_MESSAGE = "Send the request with a Content-Length header."


def _error(code: IntakeCode, message: str, **extra: str) -> JSONResponse:
    return JSONResponse(
        status_code=_STATUS[code], content={"detail": message, "code": code, **extra}
    )


class SizeLimitedRoute(APIRoute):
    """Cheap checks before Starlette parses (and spools) a multipart body.

    Dependencies, including ``current_user``, run only after the body is parsed, so this wraps
    the route handler. It rejects, without reading the body: requests with no bearer token
    (401, the same body as ``current_user``), bodies with no Content-Length (411) and a declared
    oversize body (413). The token itself is still verified by ``current_user``, and a lying
    Content-Length is still caught by the bounded read in the endpoint.

    Subclass and set ``max_bytes`` and ``too_large_message`` for another file limit.
    """

    max_bytes: ClassVar[int] = MAX_BYTES
    too_large_message: ClassVar[str] = MESSAGES["too_large"]

    def get_route_handler(self) -> Callable[[Request], Coroutine[None, None, Response]]:
        original = super().get_route_handler()

        async def handler(request: Request) -> Response:
            scheme, _, token = request.headers.get("authorization", "").partition(" ")
            if scheme.lower() != "bearer" or not token:
                return JSONResponse(
                    status_code=401,
                    content={"detail": SIGN_IN_MESSAGE},
                    headers={"WWW-Authenticate": "Bearer"},
                )
            declared = request.headers.get("content-length", "")
            if request.method in _BODY_METHODS and not declared.isdigit():
                return JSONResponse(status_code=411, content={"detail": LENGTH_REQUIRED_MESSAGE})
            if declared.isdigit() and int(declared) > self.max_bytes + _MULTIPART_OVERHEAD:
                return _error("too_large", self.too_large_message)
            return await original(request)

        return handler


router = APIRouter(
    prefix="/documents",
    tags=["documents"],
    route_class=SizeLimitedRoute,
    dependencies=[Depends(module_guard("core"))],
)

_STATUS: dict[IntakeCode, int] = {
    "not_pdf": 422,
    "too_large": 413,
    "too_many_pages": 422,
    "duplicate": 409,
}


def get_object_store(request: Request) -> ObjectStore:
    """The process-wide store created at startup; tests override this dependency."""
    store: ObjectStore = request.app.state.object_store
    return store


class DocumentSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    kind: str
    page_count: int
    has_text_layer: bool


class DocumentOut(DocumentSummary):
    size_bytes: int
    uploaded_at: datetime


@router.post("", status_code=201, response_model=DocumentSummary)
async def upload_document(
    user: Annotated[CurrentUser, Depends(require_roles(*CAN_UPLOAD))],
    store: Annotated[ObjectStore, Depends(get_object_store)],
    file: Annotated[UploadFile, File()],
    title: Annotated[str, Form(min_length=1, max_length=200)],
    kind: Annotated[Literal["contract", "tender", "correspondence", "other"], Form()],
) -> DocumentSummary | JSONResponse:
    data = await file.read(MAX_BYTES + 1)  # one byte past the limit is enough to reject
    stored_key: str | None = None
    try:
        async with tenant_session(user.tenant_id) as session:
            document = await ingest_pdf(session, store, user, title, kind, data)
            stored_key = document.storage_key
            summary = DocumentSummary.model_validate(document)
    except IntakeError as exc:
        extra = {"id": str(exc.existing_id)} if exc.existing_id is not None else {}
        return _error(exc.code, exc.message, **extra)
    except BaseException:
        if stored_key is not None:  # the commit failed after ingest_pdf returned
            await discard_object(store, stored_key)
        raise
    return summary


@router.get("")
async def list_documents(
    user: Annotated[CurrentUser, Depends(require_roles(*CAN_READ))],
) -> list[DocumentOut]:
    async with tenant_session(user.tenant_id) as session:
        rows = (
            await session.execute(select(Document).order_by(Document.uploaded_at.desc()))
        ).scalars()
        return [DocumentOut.model_validate(row) for row in rows]


@router.get("/{document_id}")
async def get_document(
    document_id: uuid.UUID, user: Annotated[CurrentUser, Depends(require_roles(*CAN_READ))]
) -> DocumentOut:
    async with tenant_session(user.tenant_id) as session:
        # Row-level security hides other tenants' rows, so they look exactly like missing ones.
        document = (
            await session.execute(select(Document).where(Document.id == document_id))
        ).scalar_one_or_none()
        if document is None:
            raise HTTPException(status_code=404, detail="Document not found.")
        return DocumentOut.model_validate(document)
