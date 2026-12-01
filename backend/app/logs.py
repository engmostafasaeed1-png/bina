"""Log format and request ids for the api and the worker (standard library ``logging`` only).

``BINA_LOG_FORMAT=json`` writes one JSON object per line (``ts``, ``level``, ``logger``, ``msg``,
plus ``request_id`` and ``tenant_id`` when known) for the cloud log service; anything else, or
unset, keeps the plain text format used in development.

The request id and tenant id live in context variables: ``RequestIdMiddleware`` sets the request
id for each HTTP request, ``app.auth.current_user`` the tenant id once a caller is signed in, and
the worker both for each job. ``ContextFilter`` copies them onto every record.

Nothing here logs a request body, a header other than ``X-Request-ID``, or a token. Filters on a
logger (such as ``RedactSubmissionTokens`` on ``uvicorn.access``) run before any handler, so
they apply whatever the format.
"""

import json
import logging
import os
import re
import uuid
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Final

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

FORMAT_ENV: Final = "BINA_LOG_FORMAT"
REQUEST_ID_HEADER: Final = "X-Request-ID"
TEXT_FORMAT: Final = "%(asctime)s %(levelname)s %(name)s %(message)s"
# The loggers uvicorn configures with their own handlers (propagate off for access).
UVICORN_LOGGERS: Final = ("uvicorn", "uvicorn.error", "uvicorn.access")

request_id_var: ContextVar[str | None] = ContextVar("bina_request_id", default=None)
tenant_id_var: ContextVar[str | None] = ContextVar("bina_tenant_id", default=None)

# An incoming id is kept only when it is a short plain token: anything else (long, or with
# characters that could forge log lines or carry data) is replaced by a fresh one.
_SAFE_REQUEST_ID: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


def safe_request_id(candidate: str | None) -> str:
    """``candidate`` when it is a safe short token (1-64 of ``A-Za-z0-9._-``), else a new id."""
    if candidate is not None and _SAFE_REQUEST_ID.fullmatch(candidate):
        return candidate
    return uuid.uuid4().hex


class ContextFilter(logging.Filter):
    """Adds ``request_id`` and ``tenant_id`` (None when unknown) to every record it sees."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.__dict__["request_id"] = request_id_var.get()
        record.__dict__["tenant_id"] = tenant_id_var.get()
        return True


class JsonFormatter(logging.Formatter):
    """One JSON object per line. The exception, if any, is reduced to its type name: exception
    messages can quote document text or connection strings."""

    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, object] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        request_id = getattr(record, "request_id", None) or request_id_var.get()
        tenant_id = getattr(record, "tenant_id", None) or tenant_id_var.get()
        if request_id:
            entry["request_id"] = request_id
        if tenant_id:
            entry["tenant_id"] = tenant_id
        if record.exc_info and record.exc_info[0] is not None:
            entry["exc_type"] = record.exc_info[0].__name__
        return json.dumps(entry, ensure_ascii=False, default=str)


def log_format() -> str:
    """``json`` or ``text``, from ``BINA_LOG_FORMAT`` (default text)."""
    return "json" if os.environ.get(FORMAT_ENV, "").strip().lower() == "json" else "text"


def _prepare(handler: logging.Handler, formatter: logging.Formatter | None) -> None:
    if formatter is not None:
        handler.setFormatter(formatter)
    if not any(isinstance(f, ContextFilter) for f in handler.filters):
        handler.addFilter(ContextFilter())


def configure_logging(fmt: str | None = None, *, level: int = logging.INFO) -> None:
    """Set the root logger's (and uvicorn's) handlers to the chosen format. Safe to repeat.

    The root logger gets one stream handler if it has none. In text mode uvicorn's own
    formatters are left as they are; in JSON mode every handler gets ``JsonFormatter``.
    """
    fmt = fmt or log_format()
    root = logging.getLogger()
    if not root.handlers:
        root.addHandler(logging.StreamHandler())
        if fmt != "json":
            root.handlers[0].setFormatter(logging.Formatter(TEXT_FORMAT))
    root.setLevel(level)
    json_formatter = JsonFormatter() if fmt == "json" else None
    for handler in root.handlers:
        _prepare(handler, json_formatter)
    for name in UVICORN_LOGGERS:
        for handler in logging.getLogger(name).handlers:
            _prepare(handler, json_formatter)


class RequestIdMiddleware:
    """Gives every HTTP request an id: the caller's ``X-Request-ID`` when it is a safe short
    token, else a new one. The id is in the logs of that request and in the response header.

    A plain ASGI wrapper (the request and its possibly streamed response pass through), so the
    context variables it sets are seen by the routes and by uvicorn's access log line.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        incoming: str | None = None
        for key, value in scope.get("headers", []):
            if key == b"x-request-id":
                incoming = value.decode("latin-1")
                break
        request_id = safe_request_id(incoming)
        request_token = request_id_var.set(request_id)
        tenant_token = tenant_id_var.set(None)

        async def send_with_id(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers[REQUEST_ID_HEADER] = request_id
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        finally:
            tenant_id_var.reset(tenant_token)
            request_id_var.reset(request_token)
