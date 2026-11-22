import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from app.auth import CurrentUser, current_user
from app.db import tenant_session
from app.documents.intake import MAX_BYTES, IntakeCode, IntakeError, ingest_pdf
from app.documents.models import Document
from app.documents.storage import ObjectStore

router = APIRouter(prefix="/documents", tags=["documents"])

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
    user: Annotated[CurrentUser, Depends(current_user)],
    store: Annotated[ObjectStore, Depends(get_object_store)],
    file: Annotated[UploadFile, File()],
    title: Annotated[str, Form(min_length=1, max_length=200)],
    kind: Annotated[Literal["contract", "tender", "correspondence", "other"], Form()],
) -> DocumentSummary | JSONResponse:
    data = await file.read(MAX_BYTES + 1)  # one byte past the limit is enough to reject
    try:
        async with tenant_session(user.tenant_id) as session:
            document = await ingest_pdf(session, store, user, title, kind, data)
            summary = DocumentSummary.model_validate(document)
    except IntakeError as exc:
        content: dict[str, str] = {"detail": exc.message, "code": exc.code}
        if exc.existing_id is not None:
            content["id"] = str(exc.existing_id)
        return JSONResponse(status_code=_STATUS[exc.code], content=content)
    return summary


@router.get("")
async def list_documents(
    user: Annotated[CurrentUser, Depends(current_user)],
) -> list[DocumentOut]:
    async with tenant_session(user.tenant_id) as session:
        rows = (
            await session.execute(select(Document).order_by(Document.uploaded_at.desc()))
        ).scalars()
        return [DocumentOut.model_validate(row) for row in rows]


@router.get("/{document_id}")
async def get_document(
    document_id: uuid.UUID, user: Annotated[CurrentUser, Depends(current_user)]
) -> DocumentOut:
    async with tenant_session(user.tenant_id) as session:
        # Row-level security hides other tenants' rows, so they look exactly like missing ones.
        document = (
            await session.execute(select(Document).where(Document.id == document_id))
        ).scalar_one_or_none()
        if document is None:
            raise HTTPException(status_code=404, detail="Document not found.")
        return DocumentOut.model_validate(document)
