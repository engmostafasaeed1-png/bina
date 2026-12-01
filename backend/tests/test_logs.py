"""JSON logs, request ids and the submission-token redaction under the JSON format."""

import io
import json
import logging
import uuid
from collections.abc import Iterator
from types import TracebackType

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport

from app.logs import (
    ContextFilter,
    JsonFormatter,
    RequestIdMiddleware,
    configure_logging,
    log_format,
    request_id_var,
    safe_request_id,
    tenant_id_var,
)
from app.tenders.submission import RedactSubmissionTokens, install_log_redaction

ExcInfo = tuple[type[BaseException], BaseException, TracebackType | None]


def test_safe_request_id_keeps_a_short_plain_token() -> None:
    assert safe_request_id("abc-123_X.y") == "abc-123_X.y"
    assert safe_request_id("a" * 64) == "a" * 64


@pytest.mark.parametrize(
    "candidate",
    [None, "", "a" * 65, "has space", "line\nbreak", '{"x":1}', "-leading", "é", "a/b"],
)
def test_safe_request_id_replaces_anything_else(candidate: str | None) -> None:
    replaced = safe_request_id(candidate)
    assert replaced != candidate
    assert len(replaced) == 32
    uuid.UUID(hex=replaced)


def test_log_format_defaults_to_text(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("BINA_LOG_FORMAT", raising=False)
    assert log_format() == "text"
    monkeypatch.setenv("BINA_LOG_FORMAT", " JSON ")
    assert log_format() == "json"
    monkeypatch.setenv("BINA_LOG_FORMAT", "pretty")
    assert log_format() == "text"


def _record(name: str, msg: str, *args: object, exc: bool = False) -> logging.LogRecord:
    exc_info: ExcInfo | None = None
    if exc:
        try:
            raise ValueError("postgresql://bina:secret@db/bina")
        except ValueError as err:
            exc_info = (ValueError, err, err.__traceback__)
    return logging.LogRecord(name, logging.WARNING, __file__, 1, msg, args or None, exc_info)


def test_json_formatter_fields_and_context() -> None:
    record = _record("app.test", "hello %s", "world")
    req = request_id_var.set("req-1")
    ten = tenant_id_var.set("11111111-1111-1111-1111-111111111111")
    try:
        ContextFilter().filter(record)
    finally:
        tenant_id_var.reset(ten)
        request_id_var.reset(req)
    entry = json.loads(JsonFormatter().format(record))
    assert entry["level"] == "WARNING"
    assert entry["logger"] == "app.test"
    assert entry["msg"] == "hello world"
    assert entry["request_id"] == "req-1"
    assert entry["tenant_id"] == "11111111-1111-1111-1111-111111111111"
    assert entry["ts"].endswith("+00:00")


def test_json_formatter_leaves_out_unknown_ids_and_exception_text() -> None:
    record = _record("app.test", "failed", exc=True)
    ContextFilter().filter(record)
    line = JsonFormatter().format(record)
    entry = json.loads(line)
    assert "request_id" not in entry and "tenant_id" not in entry
    assert entry["exc_type"] == "ValueError"
    assert "secret" not in line


def test_redaction_still_applies_to_uvicorn_access_under_json() -> None:
    access = logging.getLogger("uvicorn.access")
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    access.addHandler(handler)
    saved_propagate, saved_level = access.propagate, access.level
    access.propagate = False
    access.setLevel(logging.INFO)  # as uvicorn's own logging config sets it
    install_log_redaction()
    try:
        assert any(isinstance(f, RedactSubmissionTokens) for f in access.filters)
        # The shape of uvicorn's access record: the request line is an argument.
        access.info(
            '%s - "%s %s HTTP/%s" %d',
            "10.0.0.1:5000",
            "GET",
            "/submit/tok_SECRET123?x=1",
            "1.1",
            200,
        )
    finally:
        access.removeHandler(handler)
        access.propagate = saved_propagate
        access.setLevel(saved_level)
    entry = json.loads(stream.getvalue().strip())
    assert "tok_SECRET123" not in stream.getvalue()
    assert "/submit/***" in entry["msg"]


@pytest.fixture
def saved_logging() -> Iterator[logging.Logger]:
    """Put back the root and uvicorn loggers (their handlers, formatters, filters, level)."""
    loggers = [logging.getLogger(n) for n in ("", "uvicorn", "uvicorn.access")]
    saved = [
        (lg, lg.level, [(h, h.formatter, h.filters[:]) for h in lg.handlers]) for lg in loggers
    ]
    try:
        yield logging.getLogger()
    finally:
        for lg, level, handlers in saved:
            lg.setLevel(level)
            lg.handlers = [h for h, _, _ in handlers]
            for handler, formatter, filters in handlers:
                handler.setFormatter(formatter)
                handler.filters = filters


def test_configure_logging_json_sets_every_handler(saved_logging: logging.Logger) -> None:
    access_handler = logging.StreamHandler(io.StringIO())
    logging.getLogger("uvicorn.access").handlers = [access_handler]
    configure_logging("json")
    configure_logging("json")  # safe to repeat
    assert saved_logging.handlers
    for handler in [*saved_logging.handlers, access_handler]:
        assert isinstance(handler.formatter, JsonFormatter)
        assert sum(isinstance(f, ContextFilter) for f in handler.filters) == 1


def test_configure_logging_text_adds_one_plain_root_handler(
    saved_logging: logging.Logger,
) -> None:
    saved_logging.handlers = []  # as in ``python -m app.worker``: nothing configured yet
    configure_logging("text")
    configure_logging("text")
    assert len(saved_logging.handlers) == 1
    formatter = saved_logging.handlers[0].formatter
    assert formatter is not None and not isinstance(formatter, JsonFormatter)
    assert saved_logging.level == logging.INFO


def _echo_app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(RequestIdMiddleware)

    @app.get("/echo")
    async def echo() -> dict[str, str | None]:
        tenant_id_var.set("t-1")  # as app.auth.current_user does
        return {"request_id": request_id_var.get(), "tenant_id": tenant_id_var.get()}

    return app


async def test_middleware_accepts_a_safe_incoming_id() -> None:
    async with httpx.AsyncClient(
        transport=ASGITransport(app=_echo_app()), base_url="http://test"
    ) as client:
        response = await client.get("/echo", headers={"X-Request-ID": "lb-abc.123"})
    assert response.headers["X-Request-ID"] == "lb-abc.123"
    assert response.json() == {"request_id": "lb-abc.123", "tenant_id": "t-1"}
    # Nothing leaks past the request.
    assert request_id_var.get() is None and tenant_id_var.get() is None


async def test_middleware_replaces_an_unsafe_id_and_sets_one_when_missing() -> None:
    async with httpx.AsyncClient(
        transport=ASGITransport(app=_echo_app()), base_url="http://test"
    ) as client:
        unsafe = await client.get("/echo", headers={"X-Request-ID": "x" * 200})
        missing = await client.get("/echo")
    for response in (unsafe, missing):
        rid = response.headers["X-Request-ID"]
        assert len(rid) == 32 and response.json()["request_id"] == rid
    assert unsafe.headers["X-Request-ID"] != missing.headers["X-Request-ID"]
