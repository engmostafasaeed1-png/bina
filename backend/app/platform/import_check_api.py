"""Import check (platform owner only): a mapping profile against an uploaded export.

The upload is copied to a temporary file, checked with ``app.pmo.profile_check.check_file`` and
deleted again. Nothing is stored: no import row, no object, no audit or platform event. The size
limit is the import upload's (``uploads.IMPORT_MAX_BYTES``), and a request that is refused (no
token, not the owner, a declared oversize body) is answered before its body is read.
"""

import tempfile
from collections.abc import Callable, Coroutine
from pathlib import Path
from typing import Annotated, ClassVar

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.auth import CurrentUser, current_user
from app.documents.router import SizeLimitedRoute
from app.platform.auth import require_platform_owner
from app.pmo import uploads
from app.pmo.api import text_encoding
from app.pmo.profile_check import check_file
from app.pmo.reasons import MESSAGES, PmoError
from app.pmo.sources.profiles import get_profile, load_profiles
from app.roles import ForbiddenError, forbidden_handler

Owner = Annotated[CurrentUser, Depends(require_platform_owner())]
CHECKED_KINDS = frozenset({"csv", "xlsx"})


class OwnerUploadRoute(SizeLimitedRoute):
    """The token and the owner role are checked before Starlette spools the body, then the size
    checks of ``SizeLimitedRoute`` (the import limit). Same 401 / 403 bodies as the
    dependencies, which still run on the route."""

    max_bytes: ClassVar[int] = uploads.IMPORT_MAX_BYTES
    too_large_message: ClassVar[str] = MESSAGES["too_large"]

    def get_route_handler(self) -> Callable[[Request], Coroutine[None, None, Response]]:
        size_checked = super().get_route_handler()

        async def handler(request: Request) -> Response:
            try:
                user = await current_user(request.headers.get("authorization"))
                await require_platform_owner()(user)
            except HTTPException as exc:
                return JSONResponse(
                    status_code=exc.status_code, content={"detail": exc.detail}, headers=exc.headers
                )
            except ForbiddenError as exc:
                return await forbidden_handler(request, exc)
            return await size_checked(request)

        return handler


router = APIRouter(prefix="/platform/import-check", tags=["platform"])
upload_router = APIRouter(
    prefix="/platform/import-check", tags=["platform"], route_class=OwnerUploadRoute
)


class ProfileSummary(BaseModel):
    key: str
    system: str
    record: str
    status: str
    source_report: str


class SkipView(BaseModel):
    row: int | None
    reason: str
    detail: str | None


class ImportCheckView(BaseModel):
    header_row: int | None
    # Every field the profile maps, in its order, with the column found for it (or null).
    mapping: dict[str, str | None]
    required: list[str]
    missing_required: list[str]
    skips: list[SkipView]  # the first 20 rows that cannot be read
    # The file cannot be read (``no_header``, ``not_tabular``, ...): nothing below is counted.
    refused: str | None
    warnings: list[str]
    rows_read: int
    rows_skipped: int
    passed: bool


@router.get("/profiles")
async def list_check_profiles(user: Owner) -> list[ProfileSummary]:
    """The built-in mapping profiles (the Platform tenant has no PMO licence for /pmo/profiles)."""
    return [
        ProfileSummary(
            key=p.key,
            system=p.system,
            record=p.record,
            status=p.status,
            source_report=p.source_report,
        )
        for p in load_profiles().values()
    ]


async def _spool(upload: UploadFile, path: Path) -> None:
    """Copy the upload to ``path`` in 1 MB chunks; 413 ``too_large`` past the import limit."""
    size = 0
    await upload.seek(0)
    with path.open("wb") as out:
        while chunk := await upload.read(uploads.CHUNK_BYTES):
            size += len(chunk)
            if size > uploads.IMPORT_MAX_BYTES:
                raise PmoError(413, "too_large")
            await run_in_threadpool(out.write, chunk)


def _option_error(name: str) -> PmoError:
    return PmoError(422, "invalid_option", f"{MESSAGES['invalid_option']} ({name})")


@upload_router.post("")
async def check_import_file(
    user: Owner,
    file: Annotated[UploadFile, File()],
    profile_key: Annotated[str, Form()],
    sheet_name: Annotated[str | None, Form()] = None,
    encoding: Annotated[str | None, Form()] = None,
) -> ImportCheckView:
    profile = get_profile(profile_key.strip())
    if profile is None:
        raise _option_error("profile_key")
    raw_encoding = (encoding or "").strip()
    try:
        chosen_encoding = (text_encoding(raw_encoding) or "auto") if raw_encoding else "auto"
    except ValueError:
        raise _option_error("encoding") from None
    kind = await uploads.detect_kind(file)
    if kind not in CHECKED_KINDS:
        raise PmoError(415, "wrong_file_type")

    handle = tempfile.NamedTemporaryFile(suffix=f".{kind}", delete=False)  # noqa: SIM115
    path = Path(handle.name)
    handle.close()
    try:
        await _spool(file, path)
        result = await run_in_threadpool(
            check_file, profile, path, (sheet_name or "").strip() or None, chosen_encoding
        )
    finally:
        path.unlink(missing_ok=True)
    return ImportCheckView(
        header_row=result.header_row,
        mapping=result.mapping,
        required=result.required,
        missing_required=result.missing_required,
        skips=[SkipView(row=s.row, reason=s.reason, detail=s.detail) for s in result.skips],
        refused=result.refused,
        warnings=result.warnings,
        rows_read=result.rows_read,
        rows_skipped=result.rows_skipped,
        passed=result.passed,
    )
