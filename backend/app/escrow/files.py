"""Escrow files (certificates and evidence): bounded read, object storage, one row each."""

import hashlib
import uuid
from typing import Final

from fastapi import UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import record_event
from app.auth import CurrentUser
from app.documents.storage import ObjectStore
from app.escrow.errors import EscrowError
from app.escrow.models import EscrowFile

MAX_BYTES: Final = 25 * 1024 * 1024
_CHUNK: Final = 1024 * 1024


async def _read(upload: UploadFile) -> bytes:
    """The file, read up to ``MAX_BYTES`` (413 past it, whatever Content-Length declared)."""
    chunks: list[bytes] = []
    size = 0
    while chunk := await upload.read(_CHUNK):
        size += len(chunk)
        if size > MAX_BYTES:
            raise EscrowError(413, "too_large")
        chunks.append(chunk)
    return b"".join(chunks)


async def store_file(
    session: AsyncSession,
    store: ObjectStore,
    user: CurrentUser,
    project_id: uuid.UUID,
    kind: str,
    upload: UploadFile,
) -> EscrowFile:
    """Keep the upload under ``<tenant>/escrow/<project>/<uuid>`` and record it."""
    data = await _read(upload)
    filename = (upload.filename or "upload").replace("\\", "/").rsplit("/", 1)[-1][:255]
    row = EscrowFile(
        tenant_id=user.tenant_id,
        project_id=project_id,
        kind=kind,
        filename=filename or "upload",
        content_type=upload.content_type or "application/octet-stream",
        size_bytes=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
        storage_key=f"{user.tenant_id}/escrow/{project_id}/{uuid.uuid4()}",
        uploaded_by=user.user_id,
    )
    session.add(row)
    await session.flush()
    await store.put(row.storage_key, data, row.content_type)
    await record_event(
        session,
        user,
        "escrow.file_uploaded",
        "escrow_file",
        str(row.id),
        data={"kind": kind, "size_bytes": row.size_bytes},
    )
    return row
