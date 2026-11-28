"""What the platform AI APIs share: the owner dependency, the key rules, the error shape and
the server's AI mode."""

from typing import Annotated, Literal

from fastapi import Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import CurrentUser
from app.config import get_settings
from app.db import get_engine
from app.platform.auth import require_platform_owner

Owner = Annotated[CurrentUser, Depends(require_platform_owner())]

KEY_MASK_PREFIX = "sk-ant-…"
CLEAR_KEY = "-"
INVALID_API_KEY = "invalid_api_key"
KEY_PREFIX = "sk-ant-"
# At least 40 characters, so the last 4 shown in the mask are a small part of the key.
KEY_MIN, KEY_MAX = 40, 512


class AiTestResult(BaseModel):
    ok: bool
    code: str | None = None


def looks_like_key(key: str) -> bool:
    """An Anthropic API key: ``sk-ant-``, printable ASCII with no spaces, 40-512 characters.
    ASCII matters: the key travels in an HTTP header, which cannot carry anything else."""
    return (
        key.startswith(KEY_PREFIX)
        and KEY_MIN <= len(key) <= KEY_MAX
        and key.isascii()
        and key.isprintable()
        and not any(c.isspace() for c in key)
    )


def error(status: int, code: str, detail: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"detail": detail, "code": code})


def open_session() -> AsyncSession:
    return AsyncSession(get_engine(), expire_on_commit=False)


AiMode = Literal["claude", "fake", "settings"]
ROUTING_NOT_ACTIVE = "routing_not_active"


def ai_mode() -> AiMode:
    """``BINA_AI_BACKEND``. Only ``settings`` routes calls by the providers, routing and pins;
    ``claude`` and ``fake`` send every call to the server's fixed set-up."""
    return get_settings().ai_backend


def routing_not_active() -> JSONResponse | None:
    """The refusal for a change that only routing would use (routing, pins, switching a
    provider on) while the server runs in the ``claude`` mode; None otherwise. The ``fake``
    mode (development and the end-to-end tests) does not refuse."""
    if ai_mode() != "claude":
        return None
    return error(
        409,
        ROUTING_NOT_ACTIVE,
        "This server sends every AI call to its fixed Claude set-up: routing, company pins "
        "and switching providers on are not used.",
    )
