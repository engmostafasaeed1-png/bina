import dataclasses
import logging
import uuid
from typing import Any, Literal

from pydantic import BaseModel
from sqlalchemy import select

from app.ai.gateway import ModelBackend
from app.ai.types import AnswerPart, AskRequest, AskResult, SourceDocument
from app.audit import record_event
from app.auth import CurrentUser
from app.db import tenant_session
from app.documents.models import Document
from app.documents.storage import ObjectStore
from app.qa.models import Question
from app.qa.prompts import SYSTEM_INSTRUCTIONS

logger = logging.getLogger(__name__)

NO_SOURCE_MESSAGE = "No source found in this document."
REFUSED_MESSAGE = (
    "This question can't be answered by the AI. Rephrase it or ask a contracts specialist."
)
UNAVAILABLE_MESSAGE = "The AI service is unavailable. Try again in a few minutes."
STORAGE_MESSAGE = "This document can't be opened right now. Try again in a few minutes."
ASK_TASK = "ask_document"  # the usage records' label for a document question

QuestionStatus = Literal["answered", "no_source", "refused", "error"]
Verification = Literal["native", "quotes"]
_AUDIT_OUTCOME: dict[QuestionStatus, Literal["ok", "failed", "refused"]] = {
    "answered": "ok",
    "no_source": "ok",
    "refused": "refused",
    "error": "failed",
}


class DocumentNotFoundError(Exception):
    """The document does not exist for this tenant (other tenants' rows look the same)."""


class CitationView(BaseModel):
    document_id: uuid.UUID
    document_title: str
    start_page: int
    end_page: int  # inclusive
    cited_text: str


class PartView(BaseModel):
    text: str
    citations: list[CitationView]


class QuestionView(BaseModel):
    id: uuid.UUID
    status: QuestionStatus
    parts: list[PartView]
    message: str | None  # English fallback; the UI localises by status and code
    # Why a status "error" happened (ai_unavailable, storage_unavailable, document_too_large,
    # answer_cut_off), so the UI can say it in the user's language. None otherwise.
    code: str | None = None
    # Where an answer came from: the provider's display name and how its citations were checked
    # ("native": the provider's own citations; "quotes": each quote found in the page text).
    # Only on an answer; None on a failure, and on questions asked before this was recorded.
    ai_provider: str | None = None
    ai_verification: Verification | None = None


def _jsonable(parts: list[AnswerPart]) -> list[dict[str, Any]]:
    return [
        {
            "text": part.text,
            "citations": [
                {**dataclasses.asdict(c), "document_id": str(c.document_id)} for c in part.citations
            ],
        }
        for part in parts
    ]


def _classify(result: AskResult) -> tuple[QuestionStatus, str | None, str | None]:
    """Map the backend result to the status shown to the user, its message and error code.

    An answer without a single citation is never shown as fact.
    """
    if result.status == "refused":
        return "refused", REFUSED_MESSAGE, None
    if result.status == "error":
        if result.error_message is None:
            return "error", UNAVAILABLE_MESSAGE, result.error_code or "ai_unavailable"
        return "error", result.error_message, result.error_code
    if any(part.citations for part in result.parts):
        return "answered", None, None
    return "no_source", NO_SOURCE_MESSAGE, None


async def _call_backend(backend: ModelBackend, request: AskRequest) -> AskResult | None:
    """The backend's result, or None if it raised (logged; the caller reports an error)."""
    try:
        return await backend.ask(request)
    except Exception:  # a backend bug or network fault must become an error answer, not a 500
        logger.exception("Model backend raised while answering a document question")
        return None


async def ask_document(
    store: ObjectStore,
    backend: ModelBackend,
    user: CurrentUser,
    document_id: uuid.UUID,
    question: str,
) -> QuestionView:
    """Ask one document a question and record the outcome.

    Three steps, each holding a database transaction only as long as it needs one: load the
    document under row-level security, call the model with no connection held (it can take
    minutes), then store the question and its audit event together. Every outcome is recorded.
    """
    async with tenant_session(user.tenant_id) as session:
        document = (
            await session.execute(select(Document).where(Document.id == document_id))
        ).scalar_one_or_none()
        if document is None:
            raise DocumentNotFoundError
        title, storage_key = document.title, document.storage_key

    result: AskResult | None = None
    fault_message, fault_code = STORAGE_MESSAGE, "storage_unavailable"
    try:
        pdf_bytes = await store.get(storage_key)
    except Exception:  # S3 down or object missing: record a failed question, do not 500
        logger.exception("Could not read document %s from the object store", document_id)
    else:
        # Scanned PDFs (no text layer) are sent like any other: the model reads the page images.
        request = AskRequest(
            question=question,
            documents=[SourceDocument(document_id=document_id, title=title, pdf_bytes=pdf_bytes)],
            instructions=SYSTEM_INSTRUCTIONS,
            task=ASK_TASK,
        )
        result = await _call_backend(backend, request)
        fault_message, fault_code = UNAVAILABLE_MESSAGE, "ai_unavailable"

    if result is None:
        status: QuestionStatus = "error"
        message: str | None = fault_message
        code: str | None = fault_code
        parts: list[AnswerPart] = []
        model, input_tokens, output_tokens = None, None, None
        provider: str | None = None
        verification: Verification | None = None
    else:
        status, message, code = _classify(result)
        parts = result.parts
        model, input_tokens, output_tokens = result.model, result.input_tokens, result.output_tokens
        # Recorded only for a question that ends answered: a failure, or an answer without a
        # source, names no provider, even one that was tried.
        answered = status == "answered"
        provider = result.provider if answered else None
        verification = result.verification if answered else None

    row = Question(
        id=uuid.uuid4(),
        tenant_id=user.tenant_id,
        document_id=document_id,
        asked_by=user.user_id,
        question=question,
        status=status,
        answer={"parts": _jsonable(parts), "message": message, "code": code},
        model=model,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        ai_provider=provider,
        ai_verification=verification,
    )
    async with tenant_session(user.tenant_id) as session:
        session.add(row)
        await session.flush()
        await record_event(
            session,
            user,
            "document.question",
            "document",
            str(document_id),
            _AUDIT_OUTCOME[status],
            {
                "question_id": str(row.id),
                "status": status,
                "model": model,
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
            },
        )

    shown = _jsonable(parts) if status == "answered" else []
    return QuestionView(
        id=row.id,
        status=status,
        parts=[PartView.model_validate(part) for part in shown],
        message=message,
        code=code,
        ai_provider=provider,
        ai_verification=verification,
    )
