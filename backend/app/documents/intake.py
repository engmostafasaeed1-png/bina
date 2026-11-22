import asyncio
import hashlib
import io
import logging
import uuid
from dataclasses import dataclass
from typing import Literal

from pypdf import PdfReader
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import record_event
from app.auth import CurrentUser
from app.documents.models import Document
from app.documents.storage import ObjectStore

logger = logging.getLogger(__name__)

MAX_BYTES = 32 * 1024 * 1024
MAX_PAGES = 600
_MIN_TEXT_CHARS = 20

IntakeCode = Literal["not_pdf", "too_large", "too_many_pages", "duplicate"]

MESSAGES: dict[IntakeCode, str] = {
    "not_pdf": "This file isn't a PDF. Upload a PDF document.",
    "too_large": "This file is over 32 MB. Split it into smaller PDFs.",
    "too_many_pages": "This file has more than 600 pages. Split it into smaller PDFs.",
    "duplicate": "This document is already uploaded.",
}


class IntakeError(Exception):
    def __init__(self, code: IntakeCode, existing_id: uuid.UUID | None = None) -> None:
        self.code = code
        self.message = MESSAGES[code]
        self.existing_id = existing_id  # set for "duplicate"
        super().__init__(self.message)


@dataclass(frozen=True)
class _PdfFacts:
    page_count: int
    has_text_layer: bool


def _inspect_pdf(data: bytes) -> _PdfFacts:
    """Parse the PDF (blocking). Raises IntakeError for unreadable or over-long files."""
    try:
        reader = PdfReader(io.BytesIO(data))
        page_count = len(reader.pages)
        if page_count > MAX_PAGES:
            raise IntakeError("too_many_pages")
        has_text = False
        for page in reader.pages:
            if len("".join((page.extract_text() or "").split())) >= _MIN_TEXT_CHARS:
                has_text = True
                break
    except IntakeError:
        raise
    except Exception:  # untrusted input: any parser failure (corrupt, encrypted) means unusable
        raise IntakeError("not_pdf") from None
    return _PdfFacts(page_count=page_count, has_text_layer=has_text)


async def ingest_pdf(
    session: AsyncSession,
    store: ObjectStore,
    user: CurrentUser,
    title: str,
    kind: str,
    data: bytes,
) -> Document:
    """Validate and store one PDF in the caller's tenant transaction.

    Checks run cheapest first (size, header, duplicate, then parsing), and a rejected upload
    writes nothing. The object is written before the row; if the row (or audit event) fails,
    the object is deleted again. ``session`` must come from ``tenant_session(user.tenant_id)``.
    """
    if len(data) > MAX_BYTES:
        raise IntakeError("too_large")
    if not data.startswith(b"%PDF-"):
        raise IntakeError("not_pdf")

    sha256 = hashlib.sha256(data).hexdigest()
    await _raise_if_duplicate(session, sha256)
    facts = await asyncio.to_thread(_inspect_pdf, data)

    document_id = uuid.uuid4()
    key = f"{user.tenant_id}/documents/{document_id}.pdf"
    document = Document(
        id=document_id,
        tenant_id=user.tenant_id,
        title=title,
        kind=kind,
        storage_key=key,
        sha256=sha256,
        size_bytes=len(data),
        page_count=facts.page_count,
        has_text_layer=facts.has_text_layer,
        uploaded_by=user.user_id,
    )

    await store.put(key, data, "application/pdf")
    try:
        try:
            async with session.begin_nested():
                session.add(document)
                await session.flush()
        except IntegrityError:
            # A concurrent upload of the same file won the unique (tenant_id, sha256) race.
            await discard_object(store, key)
            await _raise_if_duplicate(session, sha256)
            raise
        await record_event(
            session,
            user,
            "document.uploaded",
            "document",
            str(document_id),
            data={"page_count": facts.page_count, "size_bytes": len(data)},
        )
    except IntakeError:
        raise
    except BaseException:
        await discard_object(store, key)
        raise
    return document


async def discard_object(store: ObjectStore, key: str) -> None:
    """Best-effort compensating delete: a failure is logged, never raised, so it cannot mask
    the error that made the cleanup necessary."""
    try:
        await store.delete(key)
    except Exception:
        logger.exception("could not delete orphaned object %s", key)


async def _raise_if_duplicate(session: AsyncSession, sha256: str) -> None:
    # Row-level security limits this to the caller's tenant.
    existing = (
        await session.execute(select(Document.id).where(Document.sha256 == sha256))
    ).scalar_one_or_none()
    if existing is not None:
        raise IntakeError("duplicate", existing_id=existing)
