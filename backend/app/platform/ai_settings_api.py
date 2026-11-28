"""AI settings console API (platform owner only): model, key, on/off and the monthly cap.

The API key is write-only: it is stored Fernet-encrypted, shown only as ``sk-ant-…`` plus its
last 4 characters, and never returned, logged or audited.
"""

from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.claude_backend import ClaudeBackend
from app.ai.usage import month_spend_usd
from app.auth import CurrentUser
from app.db import get_engine
from app.platform.auth import require_platform_owner
from app.platform.events import record_platform_event
from app.platform.models import PlatformSettings
from app.platform.secrets import SecretsKeyMissing, SecretUnreadable, decrypt, encrypt

MODELS = ("claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5")
KEY_MASK_PREFIX = "sk-ant-…"
CLEAR_KEY = "-"
INVALID_API_KEY = "invalid_api_key"
KEY_PREFIX = "sk-ant-"
# At least 40 characters, so the last 4 shown in the mask are a small part of the key.
_KEY_MIN, _KEY_MAX = 40, 512

router = APIRouter(prefix="/platform/ai", tags=["platform"])

Owner = Annotated[CurrentUser, Depends(require_platform_owner())]
AiStatus = Literal["ok", "no_key", "cap_reached", "off"]


class AiSettingsView(BaseModel):
    provider: str
    model: str
    models: list[str]
    key_set: bool
    key_masked: str | None
    enabled: bool
    monthly_cap_usd: float
    month_spend_usd: float
    status: AiStatus


class AiSettingsIn(BaseModel):
    model: str | None = None
    # Write-only. Missing or "" keeps the stored key, "-" clears it.
    api_key: str | None = Field(default=None, repr=False)
    enabled: bool | None = None
    monthly_cap_usd: Decimal | None = Field(default=None, ge=0, max_digits=10, decimal_places=2)

    @field_validator("model")
    @classmethod
    def _known_model(cls, value: str | None) -> str | None:
        if value is not None and value not in MODELS:
            raise ValueError("unknown model")
        return value


class AiTestResult(BaseModel):
    ok: bool
    code: str | None = None


def looks_like_key(key: str) -> bool:
    """An Anthropic API key: ``sk-ant-``, printable ASCII with no spaces, 40-512 characters.
    ASCII matters: the key travels in an HTTP header, which cannot carry anything else."""
    return (
        key.startswith(KEY_PREFIX)
        and _KEY_MIN <= len(key) <= _KEY_MAX
        and key.isascii()
        and key.isprintable()
        and not any(c.isspace() for c in key)
    )


def _error(status: int, code: str, detail: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"detail": detail, "code": code})


async def secrets_error_handler(request: Request, exc: Exception) -> Response:
    """A missing or wrong BINA_SECRETS_KEY is a server set-up fault: 500 with its own code."""
    assert isinstance(exc, SecretsKeyMissing | SecretUnreadable)
    return _error(500, exc.code, str(exc))


def _status(row: PlatformSettings, spend: Decimal) -> AiStatus:
    if row.api_key_encrypted is None:
        return "no_key"
    if not row.enabled:
        return "off"
    if spend >= row.monthly_cap_usd:
        return "cap_reached"
    return "ok"


async def _load(session: AsyncSession, *, for_update: bool = False) -> PlatformSettings:
    row = await session.get(PlatformSettings, 1, with_for_update=for_update)
    if row is None:  # migration 0030 inserts it; its absence is a broken install
        raise RuntimeError("platform_settings row 1 is missing")
    return row


async def _view(session: AsyncSession, row: PlatformSettings) -> AiSettingsView:
    spend = await month_spend_usd(session)
    key_set = row.api_key_encrypted is not None
    return AiSettingsView(
        provider=row.provider,
        model=row.model,
        models=list(MODELS),
        key_set=key_set,
        key_masked=f"{KEY_MASK_PREFIX}{row.api_key_last4}" if key_set else None,
        enabled=row.enabled,
        monthly_cap_usd=float(row.monthly_cap_usd),
        month_spend_usd=float(spend),
        status=_status(row, spend),
    )


def _session() -> AsyncSession:
    return AsyncSession(get_engine(), expire_on_commit=False)


@router.get("")
async def get_ai_settings(user: Owner) -> AiSettingsView:
    async with _session() as session, session.begin():
        return await _view(session, await _load(session))


@router.put("", response_model=AiSettingsView)
async def put_ai_settings(body: AiSettingsIn, user: Owner) -> AiSettingsView | JSONResponse:
    key = (body.api_key or "").strip()
    if key and key != CLEAR_KEY and not looks_like_key(key):
        return _error(
            422,
            INVALID_API_KEY,
            "The API key does not look like an Anthropic key (sk-ant-…, at least 40 characters).",
        )

    async with _session() as session, session.begin():
        row = await _load(session, for_update=True)
        changed: list[str] = []
        if body.model is not None and body.model != row.model:
            row.model = body.model
            changed.append("model")
        if body.enabled is not None and body.enabled != row.enabled:
            row.enabled = body.enabled
            changed.append("enabled")
        if body.monthly_cap_usd is not None and body.monthly_cap_usd != row.monthly_cap_usd:
            row.monthly_cap_usd = body.monthly_cap_usd
            changed.append("monthly_cap_usd")
        if key == CLEAR_KEY:
            if row.api_key_encrypted is not None:
                row.api_key_encrypted = None
                row.api_key_last4 = None
                changed.append("api_key")
        elif key:
            row.api_key_encrypted = encrypt(key)
            row.api_key_last4 = key[-4:]
            changed.append("api_key")

        if changed:
            actor = user.email or user.user_id
            row.updated_by = actor
            row.updated_at = datetime.now(UTC)
            await record_platform_event(
                session,
                actor,
                "ai_settings.changed",
                "platform_settings",
                {"fields": sorted(changed)},  # names only: never a value, never the key
            )
        return await _view(session, row)


@router.post("/test")
async def check_ai_connection(user: Owner) -> AiTestResult:
    """One tiny call with the stored key and model. Answers ok or the provider's error type."""
    async with _session() as session, session.begin():
        row = await _load(session)
        stored, model = row.api_key_encrypted, row.model
    if stored is None:
        return AiTestResult(ok=False, code="no_ai_key")
    api_key = decrypt(stored)
    if not looks_like_key(api_key):
        # Stored before the format check, or edited in the database: a non-ASCII key would
        # raise in the HTTP client. Say so instead of answering 500.
        return AiTestResult(ok=False, code=INVALID_API_KEY)
    backend = ClaudeBackend(api_key=api_key, model=model)
    try:
        code = await backend.ping()
    finally:
        await backend.aclose()
    return AiTestResult(ok=code is None, code=code)
