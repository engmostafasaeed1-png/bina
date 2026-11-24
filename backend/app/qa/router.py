import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, StringConstraints

from app.ai.gateway import ModelBackend
from app.auth import CurrentUser
from app.documents.router import get_object_store
from app.documents.storage import ObjectStore
from app.licensing.enforce import module_guard
from app.qa.service import DocumentNotFoundError, QuestionView, ask_document
from app.roles import CAN_READ, require_roles

router = APIRouter(tags=["qa"], dependencies=[Depends(module_guard("core"))])


def get_model_backend(request: Request) -> ModelBackend:
    """The process-wide backend created at startup; tests override this dependency."""
    backend: ModelBackend = request.app.state.model_backend
    return backend


class AskBody(BaseModel):
    question: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)
    ]


@router.post("/documents/{document_id}/questions")
async def ask_a_document(
    document_id: uuid.UUID,
    body: AskBody,
    user: Annotated[CurrentUser, Depends(require_roles(*CAN_READ))],
    store: Annotated[ObjectStore, Depends(get_object_store)],
    backend: Annotated[ModelBackend, Depends(get_model_backend)],
) -> QuestionView:
    try:
        return await ask_document(store, backend, user, document_id, body.question)
    except DocumentNotFoundError:
        raise HTTPException(status_code=404, detail="Document not found.") from None
