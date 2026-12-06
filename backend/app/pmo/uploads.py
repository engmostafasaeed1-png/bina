"""Streaming import uploads: size and sha256 in 1 MB chunks, file-type sniffing, duplicates.

A file is never read whole into memory: it is hashed chunk by chunk, then streamed to object
storage with ``put_stream``. The duplicate check runs before anything is stored, and the unique
index on active file hashes settles a race between two uploads of the same file.
"""

import hashlib
import uuid
import zipfile
from collections.abc import Collection
from typing import Final, Literal

from fastapi import UploadFile
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import CurrentUser
from app.documents.intake import discard_object
from app.documents.storage import ObjectStore
from app.pmo.models import RUNNING, FileRole, PmoImport, PmoImportFile, SourceKind
from app.pmo.reasons import PmoError
from app.pmo.runner import delete_escrow_import_files, fail_import
from app.pmo.sources.tabular import detect_utf16
from app.worker.ai_jobs import latest_job_failed

IMPORT_MAX_BYTES = 512 * 1024 * 1024
CHUNK_BYTES = 1024 * 1024
HEAD_BYTES = 64 * 1024
FileKind = Literal["xer", "xml", "csv", "xlsx", "zip"]

ACTIVE_SHA256_INDEX = "pmo_import_files_active_sha256_key"
_BOM = b"\xef\xbb\xbf"
_TEXT_EXTENSIONS: Final = (".csv", ".txt", ".tsv")
_WORKBOOK_PART = "xl/workbook.xml"

# What each source accepts, by file role. Anything else is 415 ``wrong_file_type``.
ALLOWED: Final[dict[SourceKind, dict[FileRole, frozenset[FileKind]]]] = {
    "p6_xer": {"primary": frozenset({"xer"})},
    "p6_xml": {"primary": frozenset({"xml"})},
    "aconex": {
        "primary": frozenset({"csv", "xlsx"}),
        "attachments": frozenset({"zip"}),
    },
    "unifier": {"primary": frozenset({"csv", "xlsx"})},
    "erp": {"primary": frozenset({"csv", "xlsx"})},
    "escrow": {"primary": frozenset({"csv", "xlsx"})},
}


def sniff(
    path_head: bytes, filename: str, *, zip_names: Collection[str] | None = None
) -> FileKind | None:
    """The kind of file whose first bytes are ``path_head``, or ``None`` when not one we read.

    The content decides; the name only picks among text formats. An ``.xer`` starts with
    ``ERMHDR``; an XML file starts with ``<`` after an optional BOM; ``.csv``, ``.txt`` and
    ``.tsv`` are text (no NUL bytes). A file starting with ``PK`` is a zip, and an xlsx when it
    holds ``xl/workbook.xml``: pass ``zip_names`` (the part names read from the zip directory)
    for a certain answer, otherwise only the head is searched.
    """
    if path_head.startswith(b"PK"):
        if zip_names is not None:
            workbook = _WORKBOOK_PART in zip_names
        else:
            workbook = _WORKBOOK_PART.encode() in path_head
        return "xlsx" if workbook else "zip"
    body = path_head[len(_BOM) :] if path_head.startswith(_BOM) else path_head
    name = filename.lower()
    if name.endswith(".xer"):
        return "xer" if body.startswith(b"ERMHDR") else None
    if name.endswith(".xml"):
        return "xml" if body.lstrip().startswith(b"<") else None
    if name.endswith(_TEXT_EXTENSIONS):
        # UTF-16 text (Excel "Unicode Text") is full of NUL bytes and is read as such.
        text = b"\x00" not in path_head or detect_utf16(path_head) is not None
        return "csv" if text else None
    return None


def _zip_part_names(upload: UploadFile) -> set[str] | None:
    """``{"xl/workbook.xml"}`` or the empty set, from the zip directory; ``None`` when the file
    is not a readable zip."""
    try:
        with zipfile.ZipFile(upload.file) as archive:
            return {_WORKBOOK_PART} & set(archive.NameToInfo)
    except (zipfile.BadZipFile, OSError):
        return None


async def detect_kind(upload: UploadFile) -> FileKind | None:
    """Sniff an uploaded file from its head (and a zip directory), leaving it at the start."""
    await upload.seek(0)
    head = await upload.read(HEAD_BYTES)
    names: set[str] | None = None
    if head.startswith(b"PK"):
        names = await run_in_threadpool(_zip_part_names, upload)
        if names is None:
            await upload.seek(0)
            return None  # a damaged zip: nothing could read it later either
    await upload.seek(0)
    return sniff(head, upload.filename or "", zip_names=names)


async def plan_files(
    source_kind: SourceKind, primary: UploadFile | None, attachments: UploadFile | None
) -> list[tuple[FileRole, UploadFile]]:
    """The files of an import in the order to store them, or ``PmoError`` when they do not fit.

    422 ``missing_file`` when the source's file is absent (Aconex needs a register or a zip of
    attachments, at least one); 415 ``wrong_file_type`` for a file the source does not take.
    """
    given: list[tuple[FileRole, UploadFile]] = []
    if primary is not None:
        given.append(("primary", primary))
    if attachments is not None:
        given.append(("attachments", attachments))
    if not given or (primary is None and source_kind != "aconex"):
        raise PmoError(422, "missing_file")
    allowed = ALLOWED[source_kind]
    for role, upload in given:
        kind = await detect_kind(upload)
        if kind is None or kind not in allowed.get(role, frozenset()):
            raise PmoError(415, "wrong_file_type")
    return given


async def _duplicate_of(
    session: AsyncSession, project_id: uuid.UUID, sha256: str
) -> uuid.UUID | None:
    return (
        await session.execute(
            select(PmoImportFile.import_id)
            .where(PmoImportFile.project_id == project_id, PmoImportFile.sha256 == sha256)
            .where(PmoImportFile.active.is_(True))
        )
    ).scalar_one_or_none()


async def find_active_duplicate(
    session: AsyncSession, project_id: uuid.UUID, sha256: str
) -> uuid.UUID | None:
    """The import that holds an active file of this project with this hash, if any."""
    return await _duplicate_of(session, project_id, sha256)


async def reconcile_interrupted(
    session: AsyncSession, store: ObjectStore, import_id: uuid.UUID
) -> bool:
    """Fail an import that still looks running but whose job ended ``failed`` or ``skipped``.

    The worker leaves such an import ``parsing`` (``claim_next_job`` fails a job whose last
    attempt died without running the handler). Users already see it as ``failed`` /
    ``interrupted`` and are told to upload the file again, so the file must stop counting as
    imported. Returns True when it was failed here (its files are inactive now).
    """
    status = (
        await session.execute(select(PmoImport.status).where(PmoImport.id == import_id))
    ).scalar_one_or_none()
    if status not in RUNNING or not await latest_job_failed(session, "pmo_import", import_id):
        return False
    await fail_import(session, import_id, "interrupted")
    await delete_escrow_import_files(session, store, import_id)  # escrow only: buyer data
    return True


async def _digest(upload: UploadFile) -> tuple[str, int]:
    """sha256 and size of the upload, read in 1 MB chunks; 413 as soon as it passes the limit."""
    digest = hashlib.sha256()
    size = 0
    await upload.seek(0)
    while chunk := await upload.read(CHUNK_BYTES):
        size += len(chunk)
        if size > IMPORT_MAX_BYTES:
            raise PmoError(413, "too_large")
        digest.update(chunk)
    return digest.hexdigest(), size


def _filename(upload: UploadFile) -> str:
    name = (upload.filename or "").replace("\\", "/").rsplit("/", 1)[-1].strip()
    return name[:255] or "upload"


async def store_upload(
    session: AsyncSession,
    store: ObjectStore,
    user: CurrentUser,
    project_id: uuid.UUID,
    import_id: uuid.UUID,
    role: FileRole,
    upload: UploadFile,
) -> PmoImportFile:
    """Hash, check and store one file of an import, and add its ``pmo_import_files`` row.

    413 ``too_large`` over ``IMPORT_MAX_BYTES``; 409 ``already_imported`` (with
    ``existing_import_id``) when an active file of the project has the same hash. The duplicate
    is looked for before the object is stored; if two uploads race past that check, the unique
    index refuses the second and its object is removed. The caller removes the object
    (``row.storage_key``) if its own transaction fails later.
    """
    sha256, size = await _digest(upload)
    existing = await find_active_duplicate(session, project_id, sha256)
    if existing is not None and await reconcile_interrupted(session, store, existing):
        existing = None  # its job died: it is failed now, with inactive files, so this may go on
    if existing is not None:
        raise PmoError(409, "already_imported", existing_import_id=str(existing))
    key = f"{user.tenant_id}/pmo/{project_id}/{import_id}/{uuid.uuid4()}"
    await upload.seek(0)
    await store.put_stream(key, upload.file, "application/octet-stream")
    row = PmoImportFile(
        tenant_id=user.tenant_id,
        project_id=project_id,
        import_id=import_id,
        role=role,
        filename=_filename(upload),
        storage_key=key,
        size_bytes=size,
        sha256=sha256,
    )
    try:
        async with session.begin_nested():  # a savepoint: a refusal leaves the session usable
            session.add(row)
            await session.flush()
    except IntegrityError as exc:
        await discard_object(store, key)
        if ACTIVE_SHA256_INDEX not in str(exc.orig):
            raise
        winner = await _duplicate_of(session, project_id, sha256)
        if winner is None:  # the index fired, so the winner is committed and visible
            raise
        raise PmoError(409, "already_imported", existing_import_id=str(winner)) from None
    except BaseException:
        await discard_object(store, key)
        raise
    return row
