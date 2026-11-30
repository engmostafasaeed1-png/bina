"""Sealed bid submission: each bidder's secret link, the public upload route and the envelopes.

**The link.** An editor gives a bidder a link (``POST /bidders/{id}/submission-link``). Its
token is ``secrets.token_urlsafe(32)`` (32 random bytes); only its SHA-256 is stored
(``bidder_submission_tokens``), and the token is in that one response only. Asking again
rotates it (the old link stops working); ``DELETE`` revokes it. A rotated or revoked token is
answered exactly like one that never existed.

**The public route** (``GET`` and ``POST /submit``) needs no sign-in: it is the only route
with neither a user nor the licence guard (``SubmissionRoute``). The token comes in the
``X-Submission-Token`` header, so it is in no access log; ``/submit/{token}`` (any path shape)
is still read, and ``RedactSubmissionTokens`` masks such paths in ``uvicorn.access``. Before
the body is read, in this order:

1. the caller's address (IPv6 per /64) and the token's digest may each have had at most
   ``IP_LIMIT`` and ``TOKEN_LIMIT`` *failed* lookups (an unknown, rotated or revoked token) in
   the current ``WINDOW_SECONDS``; past either, 429 ``rate_limited`` with ``Retry-After``. Only
   failures count there, so a bidder uploading its ``MAX_FILES`` files per envelope is never
   held back by them; a valid token's own requests count against the generous
   ``VALID_TOKEN_LIMIT`` instead. Each lookup is counted as a failure before it runs and
   handed back when it succeeds, so a burst of concurrent guesses can't all slip past the
   check. The counts live in ``submission_rate_counters`` (fixed windows), keyed by an HMAC
   under ``BINA_SUBMISSION_RATE_KEY``. The address is the peer's, or
   the last ``X-Forwarded-For`` entry when the peer is in ``BINA_TRUSTED_PROXIES`` (addresses
   or CIDR networks; the laptop stack trusts its Caddy). Startup warns when either setting is
   empty, and refuses to start in production when the rate key is still the placeholder;
2. the token's digest is looked up by ``submission_token_lookup`` (migration 0034), the one
   path that crosses tenants: a SECURITY DEFINER function, owned by a role that may read only
   the token's tenant, bidder and tender and the tender's deadline and status. The stored digest
   is compared with ``hmac.compare_digest`` (against a dummy when nothing matched, so a miss
   does the same work). Any bad token, whatever its shape, is the same 404 body;
3. an upload must declare its length (411), at most ``MAX_FILE_BYTES`` plus the multipart
   overhead (413).

Everything after the lookup runs in ``tenant_session`` of the token's tenant, so row-level
security still applies, and only for the token's own bidder and tender. A company whose licence
does not cover ``tender_analysis`` (or is read-only) gets the same 404. The page answers the
tender's title and deadline, the server's time, whether uploads are open, and the bidder's own
receipts; nothing else of the company.

**Uploads** go into the ``technical`` envelope (PDF only) or the ``commercial`` one (the priced
BOQ as .xlsx or .csv, and PDFs such as the letter), at most ``MAX_FILE_BYTES`` each and
``MAX_FILES`` per envelope. The content decides the type (``sniff``): ``%PDF``; a zip holding
``[Content_Types].xml`` and the workbook part; UTF-8 text without NUL bytes named ``.csv``. A
file is accepted while the server's clock (UTC) is before the deadline and the tender is not
awarded or cancelled; after it, 410 ``submission_closed``. The file is stored under
``{tenant}/tenders/{tender}/envelopes/{id}`` and its receipt is the server's time and the
file's SHA-256. Every upload and every refused upload of a valid link is audited, as the actor
``bidder:{bidder_id}``.

**Sealed until opened.** The tender API shows, per bidder and envelope, only how many files
were received and when the last one came, until that kind is opened; then each file's name,
size, type and SHA-256, and the file itself. Opening is ``CAN_DECIDE``'s (``app.tenders.api``).
"""

import hashlib
import hmac
import io
import ipaddress
import logging
import re
import secrets
import unicodedata
import uuid
import zipfile
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Final, Literal

from fastapi import APIRouter, Depends, File, Form, Request, Response, UploadFile
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import record_event
from app.auth import CurrentUser
from app.config import get_settings
from app.db import get_engine, tenant_session
from app.documents.router import get_object_store
from app.documents.storage import ObjectStore
from app.licensing import state
from app.licensing.keys import is_dev_build
from app.tenants.settings import get_work_settings
from app.tenders.models import (
    Bidder,
    EnvelopeFile,
    EnvelopeKind,
    RevokeReason,
    SubmissionToken,
    Tender,
)

logger = logging.getLogger(__name__)

MODULE: Final = "tender_analysis"
MAX_FILE_BYTES: Final = 20 * 1024 * 1024
MAX_FILES: Final = 20
# Room for the multipart boundaries and part headers around the file.
_MULTIPART_OVERHEAD: Final = 64 * 1024
_CHUNK: Final = 1024 * 1024
# Per fixed window. Module attributes, so tests lower them. IP_LIMIT and TOKEN_LIMIT count
# failed lookups only (per address, per token digest); VALID_TOKEN_LIMIT counts every request of
# a valid token (2 envelopes x MAX_FILES uploads plus page loads stay well inside it).
WINDOW_SECONDS = 600
IP_LIMIT = 60
TOKEN_LIMIT = 30
VALID_TOKEN_LIMIT = 200
# Counter rows older than this many windows are deleted as new ones come.
_KEEP_WINDOWS: Final = 6
# Tender statuses that close the uploads whatever the deadline says.
_CLOSED_STATUSES: Final = frozenset({"awarded", "cancelled"})
XLSX_TYPE: Final = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
FileKind = Literal["pdf", "xlsx", "csv"]
CONTENT_TYPES: Final[dict[FileKind, str]] = {
    "pdf": "application/pdf",
    "xlsx": XLSX_TYPE,
    "csv": "text/csv",
}
ALLOWED: Final[dict[EnvelopeKind, frozenset[FileKind]]] = {
    "technical": frozenset({"pdf"}),
    "commercial": frozenset({"pdf", "xlsx", "csv"}),
}

PublicCode = Literal[
    "not_found",
    "rate_limited",
    "length_required",
    "too_large",
    "wrong_file_type",
    "too_many_files",
    "submission_closed",
]
PUBLIC_MESSAGES: Final[dict[PublicCode, str]] = {
    "not_found": "This submission link is not valid.",
    "rate_limited": "Too many requests. Try again in a few minutes.",
    "length_required": "The upload must declare its size.",
    "too_large": "This file is over 20 MB.",
    "wrong_file_type": (
        "Upload a PDF to the technical envelope; a PDF, an Excel workbook (.xlsx) or a CSV "
        "file to the commercial one."
    ),
    "too_many_files": "This envelope already holds 20 files.",
    "submission_closed": "Submissions for this tender are closed.",
}
_PUBLIC_STATUS: Final[dict[PublicCode, int]] = {
    "not_found": 404,
    "rate_limited": 429,
    "length_required": 411,
    "too_large": 413,
    "wrong_file_type": 415,
    "too_many_files": 409,
    "submission_closed": 410,
}


def now() -> datetime:
    """The server's clock, in UTC: every deadline comparison reads it (tests replace it)."""
    return datetime.now(UTC)


Network = ipaddress.IPv4Network | ipaddress.IPv6Network


def trusted_proxies() -> tuple[Network, ...]:
    """Peers whose ``X-Forwarded-For`` is believed: ``BINA_TRUSTED_PROXIES``, comma-separated
    addresses or networks (CIDR); the setting is validated at startup."""
    return tuple(
        ipaddress.ip_network(p.strip(), strict=False)
        for p in get_settings().trusted_proxies.split(",")
        if p.strip()
    )


# The HMAC key of the rate-limit counters when BINA_SUBMISSION_RATE_KEY is empty: random, per
# process, never written anywhere.
_PROCESS_RATE_KEY: Final = secrets.token_bytes(32)


def _rate_key() -> bytes:
    configured = get_settings().submission_rate_key.get_secret_value()
    return configured.encode() if configured else _PROCESS_RATE_KEY


# The value .env.example ships for BINA_SUBMISSION_RATE_KEY: public, so never a real key.
RATE_KEY_PLACEHOLDER: Final = "replace-with-a-generated-secret"


def warn_if_unconfigured() -> list[str]:
    """Log (loudly) what weakens the public route's rate limits; returns the warnings. Called
    at startup. Never logs a setting's value. A release build refuses to start while the rate
    key is still the ``.env.example`` placeholder (anyone can compute its counter keys)."""
    settings = get_settings()
    warnings = []
    if settings.submission_rate_key.get_secret_value().strip() == RATE_KEY_PLACEHOLDER:
        message = (
            "BINA_SUBMISSION_RATE_KEY is still the placeholder from .env.example: set a long "
            "random value (e.g. `openssl rand -hex 32`)."
        )
        if not is_dev_build():
            raise RuntimeError(message)
        warnings.append(message)
    if not settings.trusted_proxies.strip():
        warnings.append(
            "BINA_TRUSTED_PROXIES is empty: the public submission route (/submit) counts "
            "requests per peer address. Behind a reverse proxy every bidder then shares one "
            "count, and one caller can lock all of them out. Set it to the proxy's address or "
            "network."
        )
    if not settings.submission_rate_key.get_secret_value():
        warnings.append(
            "BINA_SUBMISSION_RATE_KEY is empty: the submission rate limits use a random key per "
            "process, so each api process counts on its own. Set a long random value."
        )
    for message in warnings:
        logger.warning(message)
    return warnings


def public_error(code: PublicCode, headers: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse(
        status_code=_PUBLIC_STATUS[code],
        content={"detail": PUBLIC_MESSAGES[code], "code": code},
        headers=headers,
    )


# --- tokens ---------------------------------------------------------------------------------


def digest(token: str) -> bytes:
    """The SHA-256 of a token: what is stored and looked up, never the token itself."""
    return hashlib.sha256(token.encode("utf-8", "replace")).digest()


def new_token() -> tuple[str, bytes]:
    token = secrets.token_urlsafe(32)
    return token, digest(token)


@dataclass(frozen=True)
class Grant:
    """What a valid token gives: one bidder of one tender, in one tenant. Nothing more."""

    tenant_id: uuid.UUID
    bidder_id: uuid.UUID
    tender_id: uuid.UUID
    deadline: datetime | None
    status: str


# Compared against when no token matched, so a miss does the same work as a hit.
_NO_MATCH: Final = hashlib.sha256(b"no submission token matched").digest()
_LOOKUP: Final = text(
    "select token_hash, tenant_id, bidder_id, tender_id, deadline, status "
    "from submission_token_lookup(:digest)"
)


async def lookup(token_digest: bytes) -> Grant | None:
    """The grant of an active token's digest, or None (unknown, rotated or revoked alike).

    The only query that crosses tenants: ``submission_token_lookup`` runs as its owner
    ``bina_submission`` (migration 0034), not under the caller's tenant scope. No tenant is set
    on this connection.
    """
    async with AsyncSession(get_engine()) as session, session.begin():
        row = (await session.execute(_LOOKUP, {"digest": token_digest})).first()
    stored = bytes(row.token_hash) if row is not None else _NO_MATCH
    matched = hmac.compare_digest(stored, token_digest)
    if row is None or not matched:
        return None
    return Grant(
        tenant_id=row.tenant_id,
        bidder_id=row.bidder_id,
        tender_id=row.tender_id,
        deadline=row.deadline,
        status=row.status,
    )


async def active_link(session: AsyncSession, bidder_id: uuid.UUID) -> SubmissionToken | None:
    return (
        await session.execute(
            select(SubmissionToken).where(
                SubmissionToken.bidder_id == bidder_id, SubmissionToken.revoked_at.is_(None)
            )
        )
    ).scalar_one_or_none()


async def _revoke(
    session: AsyncSession, user: CurrentUser, link: SubmissionToken, reason: RevokeReason
) -> None:
    link.revoked_at = now()
    link.revoked_by = user.user_id
    link.revoke_reason = reason
    await session.flush()


async def issue_link(session: AsyncSession, user: CurrentUser, bidder: Bidder) -> tuple[str, bool]:
    """A new link for the bidder, rotating its active one: (token, rotated). The token is in
    the caller's response only; the row keeps its digest."""
    old = await active_link(session, bidder.id)
    if old is not None:
        await _revoke(session, user, old, "rotated")
    token, token_digest = new_token()
    session.add(
        SubmissionToken(
            tenant_id=bidder.tenant_id,
            tender_id=bidder.tender_id,
            bidder_id=bidder.id,
            token_hash=token_digest,
            created_by=user.user_id,
        )
    )
    await session.flush()
    return token, old is not None


async def revoke_link(session: AsyncSession, user: CurrentUser, bidder: Bidder) -> bool:
    """Revoke the bidder's active link; False when it had none."""
    link = await active_link(session, bidder.id)
    if link is None:
        return False
    await _revoke(session, user, link, "revoked")
    return True


# --- rate limits ----------------------------------------------------------------------------

_HIT: Final = text(
    "insert into submission_rate_counters (key, window_start) values (:key, :window) "
    "on conflict (key, window_start) "
    "do update set hits = submission_rate_counters.hits + 1 returning hits"
)
_PRUNE: Final = text("delete from submission_rate_counters where window_start < :before")


def _hashed(kind: str, value: bytes) -> str:
    """The counter key: an HMAC under the server's key, so a stored key reveals no address."""
    mac = hmac.new(_rate_key(), kind.encode() + b":" + value, hashlib.sha256).hexdigest()
    return f"{kind}:{mac}"


_PEEK: Final = text(
    "select coalesce(max(hits), 0) from submission_rate_counters "
    "where key = :key and window_start = :window"
)


def _window() -> tuple[datetime, int]:
    """The current window's start and the seconds until it ends (``Retry-After``)."""
    at = int(now().timestamp())
    start = at // WINDOW_SECONDS * WINDOW_SECONDS
    return datetime.fromtimestamp(start, UTC), max(1, start + WINDOW_SECONDS - at)


async def over_limit(key: str, limit: int, *, prune: bool = False) -> int | None:
    """Count one request for ``key`` in the current window: None while within ``limit``,
    else the seconds until the window ends (``Retry-After``)."""
    window, retry = _window()
    async with AsyncSession(get_engine()) as session, session.begin():
        if prune:
            await session.execute(
                _PRUNE, {"before": window - timedelta(seconds=WINDOW_SECONDS * _KEEP_WINDOWS)}
            )
        hits = (await session.execute(_HIT, {"key": key, "window": window})).scalar_one()
    return None if hits <= limit else retry


_UNHIT: Final = text(
    "update submission_rate_counters set hits = greatest(hits - 1, 0) "
    "where key = :key and window_start = :window"
)


class _OverLimit(Exception):
    """Rolls back a reservation that took a key past its limit."""


async def reserve_failure(limits: list[tuple[str, int]]) -> tuple[int | None, datetime]:
    """Count this request as a failed lookup against every ``key`` *before* the lookup, in one
    transaction, so concurrent requests can't all pass a check made before any of them is
    counted. Returns (seconds until the window ends when a key would go past its ``limit``,
    else None; the window counted in). A refused reservation is rolled back, so it counts
    nothing. A lookup that then succeeds hands the count back with ``release``."""
    window, retry = _window()
    try:
        async with AsyncSession(get_engine()) as session, session.begin():
            await session.execute(
                _PRUNE, {"before": window - timedelta(seconds=WINDOW_SECONDS * _KEEP_WINDOWS)}
            )
            for key, limit in limits:
                hits = (await session.execute(_HIT, {"key": key, "window": window})).scalar_one()
                if hits > limit:
                    raise _OverLimit
    except _OverLimit:
        return retry, window
    return None, window


async def release(keys: list[str], window: datetime) -> None:
    """Hand back the counts ``reserve_failure`` took, once the lookup succeeded."""
    async with AsyncSession(get_engine()) as session, session.begin():
        for key in keys:
            await session.execute(_UNHIT, {"key": key, "window": window})


def _address(value: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        return ipaddress.ip_address(value.strip())
    except ValueError:
        return None


def client_ip(request: Request) -> str:
    """The caller's address. When the peer is a trusted proxy, ``X-Forwarded-For`` is walked
    from the right (each proxy appends the address it saw) past every trusted proxy, and the
    first other address is the caller: two proxies in a row still name the real client. An
    entry that is not an address stops the walk (the nearest trusted hop is used)."""
    peer = request.client.host if request.client is not None else ""
    peer_address = _address(peer)
    networks = trusted_proxies()

    def trusted(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
        return any(address in net for net in networks)

    if peer_address is None or not trusted(peer_address):
        return peer
    nearest = peer
    for entry in reversed(request.headers.get("x-forwarded-for", "").split(",")):
        address = _address(entry)
        if address is None:
            break
        if not trusted(address):
            return str(address)
        nearest = str(address)
    return nearest


def address_bucket(address: str) -> str:
    """What one caller's count is kept under: the address, or its /64 for IPv6 (a single
    host usually holds a whole /64, so per-address counts would be trivial to escape)."""
    parsed = _address(address)
    if isinstance(parsed, ipaddress.IPv6Address) and parsed.ipv4_mapped is None:
        return str(ipaddress.ip_network(f"{parsed}/64", strict=False))
    if isinstance(parsed, ipaddress.IPv6Address) and parsed.ipv4_mapped is not None:
        return str(parsed.ipv4_mapped)
    return address


TOKEN_HEADER: Final = "x-submission-token"


def request_token(request: Request) -> str:
    """The token of the request: the ``X-Submission-Token`` header (what the page sends, so the
    token is in no access log), else the path after ``/submit/``. Anything else is no token."""
    header = request.headers.get(TOKEN_HEADER)
    if header is not None:
        return header
    return str(request.path_params.get("token", ""))


_SUBMIT_PATH: Final = re.compile(r"/submit/[^\s\"?#]*")


def redact(text_: str) -> str:
    """``/submit/<token>`` as ``/submit/***``."""
    return _SUBMIT_PATH.sub("/submit/***", text_)


class RedactSubmissionTokens(logging.Filter):
    """A backstop on ``uvicorn.access``: a token that came in the path never reaches the log."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(redact(a) if isinstance(a, str) else a for a in record.args)
        return True


def install_log_redaction() -> None:
    """Add the filter to ``uvicorn.access`` once (safe to call for every app created)."""
    access = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, RedactSubmissionTokens) for f in access.filters):
        access.addFilter(RedactSubmissionTokens())


# --- the public route -----------------------------------------------------------------------


class SubmissionRoute(APIRoute):
    """The public route's checks, before the body is parsed: rate limits, the token, and the
    upload's declared size. The endpoint gets the grant in ``request.state.grant``."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[None, None, Response]]:
        original = super().get_route_handler()

        async def handler(request: Request) -> Response:
            address = client_ip(request)
            token_digest = digest(request_token(request))
            ip_key = _hashed("ip", address_bucket(address).encode())
            token_key = _hashed("token", token_digest)
            retry, window = await reserve_failure([(ip_key, IP_LIMIT), (token_key, TOKEN_LIMIT)])
            if retry is not None:
                return public_error("rate_limited", {"Retry-After": str(retry)})
            grant = await lookup(token_digest)
            if grant is None:
                return public_error("not_found")  # already counted by the reservation
            await release([ip_key, token_key], window)
            retry = await over_limit(_hashed("valid", token_digest), VALID_TOKEN_LIMIT)
            if retry is not None:
                return public_error("rate_limited", {"Retry-After": str(retry)})
            if request.method == "POST":
                declared = request.headers.get("content-length", "")
                if not declared.isdigit():
                    return public_error("length_required")
                if int(declared) > MAX_FILE_BYTES + _MULTIPART_OVERHEAD:
                    return public_error("too_large")
            request.state.grant = grant
            request.state.address = address
            return await original(request)

        return handler


public_router = APIRouter(tags=["submission"], route_class=SubmissionRoute)


class Receipt(BaseModel):
    """A bidder's proof of one upload: the server's time it was received and its SHA-256."""

    id: uuid.UUID
    envelope: str
    filename: str
    size_bytes: int
    sha256: str
    received_at: datetime


class UploadReceipt(Receipt):
    server_time: datetime


class SubmissionPage(BaseModel):
    """All the public page gets: the tender's title and deadline, and the bidder's receipts."""

    title: str
    deadline: datetime | None
    server_time: datetime
    open: bool
    receipts: list[Receipt]


def is_open(deadline: datetime | None, status: str, at: datetime) -> bool:
    return deadline is not None and at < deadline and status not in _CLOSED_STATUSES


def _actor(grant: Grant) -> CurrentUser:
    """The bidder as the audit actor of what its link does."""
    return CurrentUser(
        user_id=f"bidder:{grant.bidder_id}",
        tenant_id=grant.tenant_id,
        email="",
        roles=frozenset(),
    )


async def _licensed(session: AsyncSession, tenant_id: uuid.UUID) -> bool:
    entitlements = await state.load_entitlements(session, tenant_id)
    return MODULE in entitlements.licensed and not entitlements.read_only


def _receipt(row: EnvelopeFile) -> Receipt:
    return Receipt(
        id=row.id,
        envelope=row.kind,
        filename=row.filename,
        size_bytes=row.size_bytes,
        sha256=row.sha256,
        received_at=row.received_at,
    )


def clean_filename(name: str | None) -> str:
    """The last path part of the uploaded name, without control or format characters."""
    base = (name or "").replace("\\", "/").rsplit("/", 1)[-1]
    base = "".join(c for c in base if unicodedata.category(c) not in ("Cc", "Cf"))
    return " ".join(base.split())[:255] or "upload"


def sniff(data: bytes, filename: str) -> FileKind | None:
    """What the content is: a PDF, an xlsx workbook or a UTF-8 CSV; None for anything else."""
    if data.startswith(b"%PDF"):
        return "pdf"
    if data.startswith(b"PK"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                names = set(archive.NameToInfo)
        except (zipfile.BadZipFile, OSError):
            return None
        return "xlsx" if {"[Content_Types].xml", "xl/workbook.xml"} <= names else None
    if filename.lower().endswith(".csv") and data and b"\x00" not in data:
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            return None
        return "csv"
    return None


async def _read_bounded(upload: UploadFile) -> bytes | None:
    """The file, or None once it passes ``MAX_FILE_BYTES`` (whatever Content-Length said)."""
    chunks: list[bytes] = []
    size = 0
    while chunk := await upload.read(_CHUNK):
        size += len(chunk)
        if size > MAX_FILE_BYTES:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


def _grant(request: Request) -> Grant:
    grant: Grant = request.state.grant
    return grant


async def _open_tender(session: AsyncSession, grant: Grant, *, lock: bool) -> Tender | None:
    statement = select(Tender).where(Tender.id == grant.tender_id)
    if lock:  # orders an upload against opening the envelopes and moving the deadline
        statement = statement.with_for_update(read=True)
    return (await session.execute(statement)).scalar_one_or_none()


# The token comes in the X-Submission-Token header (``/submit``) or, for older links and
# scripts, in the path; ``{token:path}`` takes any shape there, so ``/submit/a/b`` is the same
# uniform 404 as any other bad token.
@public_router.get("/submit")
@public_router.get("/submit/{token:path}")
async def submission_page(request: Request) -> Response:
    grant = _grant(request)
    async with tenant_session(grant.tenant_id) as session:
        tender = await _open_tender(session, grant, lock=False)
        if tender is None or not await _licensed(session, grant.tenant_id):
            return public_error("not_found")
        files = (
            await session.execute(
                select(EnvelopeFile)
                .where(
                    EnvelopeFile.tender_id == grant.tender_id,
                    EnvelopeFile.bidder_id == grant.bidder_id,
                )
                .order_by(EnvelopeFile.received_at, EnvelopeFile.id)
            )
        ).scalars()
        at = now()
        page = SubmissionPage(
            title=tender.title,
            deadline=tender.submission_deadline,
            server_time=at,
            open=is_open(tender.submission_deadline, tender.status, at),
            receipts=[_receipt(f) for f in files],
        )
    return JSONResponse(page.model_dump(mode="json"), headers={"Cache-Control": "no-store"})


@public_router.post("/submit", status_code=201)
@public_router.post("/submit/{token:path}", status_code=201)
async def submit_file(
    request: Request,
    envelope: Annotated[EnvelopeKind, Form()],
    file: Annotated[UploadFile, File()],
    store: Annotated[ObjectStore, Depends(get_object_store)],
) -> Response:
    grant = _grant(request)
    data = await _read_bounded(file)
    filename = clean_filename(file.filename)
    kind = sniff(data, filename) if data is not None else None
    actor = _actor(grant)
    async with tenant_session(grant.tenant_id) as session:
        tender = await _open_tender(session, grant, lock=True)
        if tender is None or not await _licensed(session, grant.tenant_id):
            return public_error("not_found")
        at = now()
        code: PublicCode | None = None
        if not is_open(tender.submission_deadline, tender.status, at):
            code = "submission_closed"
        elif data is None:
            code = "too_large"
        elif kind is None or kind not in ALLOWED[envelope]:
            code = "wrong_file_type"
        else:
            held = (
                await session.execute(
                    select(func.count()).where(
                        EnvelopeFile.bidder_id == grant.bidder_id, EnvelopeFile.kind == envelope
                    )
                )
            ).scalar_one()
            if held >= MAX_FILES:
                code = "too_many_files"
        if code is not None or data is None or kind is None:
            refused: PublicCode = code or "wrong_file_type"
            await record_event(
                session,
                actor,
                "tender.envelope_refused",
                "bidder",
                str(grant.bidder_id),
                outcome="refused",
                data={"code": refused, "envelope": envelope, "address": request.state.address},
            )
            return public_error(refused)

        file_id = uuid.uuid4()
        key = f"{grant.tenant_id}/tenders/{grant.tender_id}/envelopes/{file_id}"
        row = EnvelopeFile(
            id=file_id,
            tenant_id=grant.tenant_id,
            tender_id=grant.tender_id,
            bidder_id=grant.bidder_id,
            kind=envelope,
            filename=filename,
            content_type=CONTENT_TYPES[kind],
            size_bytes=len(data),
            sha256=hashlib.sha256(data).hexdigest(),
            storage_key=key,
            received_at=at,
        )
        await store.put(key, data, CONTENT_TYPES[kind])
        try:
            session.add(row)
            await session.flush()
            # No name, size or hash here: the envelope is sealed, and so is its audit trail.
            await record_event(
                session,
                actor,
                "tender.envelope_received",
                "envelope_file",
                str(file_id),
                data={"envelope": envelope, "address": request.state.address},
            )
        except Exception:
            await store.delete(key)
            raise
        receipt = UploadReceipt(**_receipt(row).model_dump(), server_time=at)
    return JSONResponse(
        receipt.model_dump(mode="json"), status_code=201, headers={"Cache-Control": "no-store"}
    )


# --- the sealed view (authenticated, app.tenders.api) ---------------------------------------


class EnvelopeFileView(BaseModel):
    id: uuid.UUID
    filename: str
    content_type: str
    size_bytes: int
    sha256: str
    received_at: datetime


class EnvelopeView(BaseModel):
    """One bidder's envelope of one kind. ``files`` is null until that kind is opened."""

    count: int
    last_received_at: datetime | None
    opened_at: datetime | None
    files: list[EnvelopeFileView] | None


class LinkView(BaseModel):
    active: bool
    created_at: datetime | None


class BidderSubmissionView(BaseModel):
    bidder_id: uuid.UUID
    name: str
    technical_score: Decimal | None
    link: LinkView
    technical: EnvelopeView
    commercial: EnvelopeView


class SubmissionsView(BaseModel):
    tender_id: uuid.UUID
    deadline: datetime | None
    server_time: datetime
    open: bool
    technical_opened_at: datetime | None
    technical_opened_by: str | None
    commercial_opened_at: datetime | None
    commercial_opened_by: str | None
    commercial_override_reason: str | None
    bidders: list[BidderSubmissionView]
    # The company's work time zone (IANA): the deadline is entered and shown in it.
    timezone: str


def _envelope(files: list[EnvelopeFile], opened_at: datetime | None) -> EnvelopeView:
    return EnvelopeView(
        count=len(files),
        last_received_at=max((f.received_at for f in files), default=None),
        opened_at=opened_at,
        files=None
        if opened_at is None
        else [
            EnvelopeFileView(
                id=f.id,
                filename=f.filename,
                content_type=f.content_type,
                size_bytes=f.size_bytes,
                sha256=f.sha256,
                received_at=f.received_at,
            )
            for f in files
        ],
    )


async def envelope_files(
    session: AsyncSession, tender_id: uuid.UUID, kind: EnvelopeKind | None = None
) -> list[EnvelopeFile]:
    statement = select(EnvelopeFile).where(EnvelopeFile.tender_id == tender_id)
    if kind is not None:
        statement = statement.where(EnvelopeFile.kind == kind)
    return list(
        (
            await session.execute(statement.order_by(EnvelopeFile.received_at, EnvelopeFile.id))
        ).scalars()
    )


async def submissions_view(session: AsyncSession, tender: Tender) -> SubmissionsView:
    bidders = list(
        (
            await session.execute(
                select(Bidder)
                .where(Bidder.tender_id == tender.id)
                .order_by(Bidder.created_at, Bidder.id)
            )
        ).scalars()
    )
    links = {
        link.bidder_id: link
        for link in (
            await session.execute(
                select(SubmissionToken).where(
                    SubmissionToken.tender_id == tender.id, SubmissionToken.revoked_at.is_(None)
                )
            )
        ).scalars()
    }
    files = await envelope_files(session, tender.id)
    zone, _ = await get_work_settings(session, tender.tenant_id)
    at = now()
    rows = []
    for bidder in bidders:
        own = [f for f in files if f.bidder_id == bidder.id]
        link = links.get(bidder.id)
        rows.append(
            BidderSubmissionView(
                bidder_id=bidder.id,
                name=bidder.name,
                technical_score=bidder.technical_score,
                link=LinkView(
                    active=link is not None, created_at=link.created_at if link else None
                ),
                technical=_envelope(
                    [f for f in own if f.kind == "technical"], tender.technical_opened_at
                ),
                commercial=_envelope(
                    [f for f in own if f.kind == "commercial"], tender.commercial_opened_at
                ),
            )
        )
    return SubmissionsView(
        tender_id=tender.id,
        deadline=tender.submission_deadline,
        server_time=at,
        open=is_open(tender.submission_deadline, tender.status, at),
        technical_opened_at=tender.technical_opened_at,
        technical_opened_by=tender.technical_opened_by,
        commercial_opened_at=tender.commercial_opened_at,
        commercial_opened_by=tender.commercial_opened_by,
        commercial_override_reason=tender.commercial_override_reason,
        bidders=rows,
        timezone=zone.key,
    )


async def mark_opened(
    session: AsyncSession, user: CurrentUser, tender: Tender, kind: EnvelopeKind, at: datetime
) -> int:
    """Open every envelope of ``kind``: the tender's and each file's opened time and opener.
    Returns how many files it opened."""
    if kind == "technical":
        tender.technical_opened_at, tender.technical_opened_by = at, user.user_id
    else:
        tender.commercial_opened_at, tender.commercial_opened_by = at, user.user_id
    result = await session.execute(
        update(EnvelopeFile)
        .where(
            EnvelopeFile.tender_id == tender.id,
            EnvelopeFile.kind == kind,
            EnvelopeFile.opened_at.is_(None),
        )
        .values(opened_at=at, opened_by=user.user_id)
        .execution_options(synchronize_session=False)
    )
    await session.flush()
    return int(getattr(result, "rowcount", 0) or 0)
