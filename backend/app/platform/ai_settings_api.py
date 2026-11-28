"""AI settings console API (platform owner only): the on/off switch and the monthly cap.

Providers, their keys and the routing of jobs live in ``ai_providers_api``. This module is
also where the secrets-key fault handler lives. The view says the server's AI mode
(``BINA_AI_BACKEND``): in ``claude`` and ``fake`` routing and pins are not used.
"""

from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.usage import month_spend_usd
from app.platform.ai_common import AiMode, Owner, ai_mode, error, open_session
from app.platform.events import record_platform_event
from app.platform.models import PlatformSettings
from app.platform.secrets import SecretsKeyMissing, SecretUnreadable

router = APIRouter(prefix="/platform/ai", tags=["platform"])

AiStatus = Literal["ok", "cap_reached", "off"]


class AiSettingsView(BaseModel):
    enabled: bool
    monthly_cap_usd: float
    month_spend_usd: float
    status: AiStatus
    # BINA_AI_BACKEND: only "settings" uses the providers, routing and pins.
    mode: AiMode


class AiSettingsIn(BaseModel):
    # A leftover ``api_key`` or ``model`` (keys moved to providers) is refused, not ignored.
    model_config = ConfigDict(extra="forbid")

    enabled: bool | None = None
    monthly_cap_usd: Decimal | None = Field(default=None, ge=0, max_digits=10, decimal_places=2)


async def secrets_error_handler(request: Request, exc: Exception) -> Response:
    """A missing or wrong BINA_SECRETS_KEY is a server set-up fault: 500 with its own code."""
    assert isinstance(exc, SecretsKeyMissing | SecretUnreadable)
    return error(500, exc.code, str(exc))


def _status(row: PlatformSettings, spend: Decimal) -> AiStatus:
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
    return AiSettingsView(
        enabled=row.enabled,
        monthly_cap_usd=float(row.monthly_cap_usd),
        month_spend_usd=float(spend),
        status=_status(row, spend),
        mode=ai_mode(),
    )


@router.get("")
async def get_ai_settings(user: Owner) -> AiSettingsView:
    async with open_session() as session, session.begin():
        return await _view(session, await _load(session))


@router.put("", response_model=AiSettingsView)
async def put_ai_settings(body: AiSettingsIn, user: Owner) -> AiSettingsView:
    async with open_session() as session, session.begin():
        row = await _load(session, for_update=True)
        changed: list[str] = []
        if body.enabled is not None and body.enabled != row.enabled:
            row.enabled = body.enabled
            changed.append("enabled")
        if body.monthly_cap_usd is not None and body.monthly_cap_usd != row.monthly_cap_usd:
            row.monthly_cap_usd = body.monthly_cap_usd
            changed.append("monthly_cap_usd")

        if changed:
            actor = user.email or user.user_id
            row.updated_by = actor
            row.updated_at = datetime.now(UTC)
            await record_platform_event(
                session,
                actor,
                "ai_settings.changed",
                "platform_settings",
                {"fields": sorted(changed)},  # names only: never a value
            )
        return await _view(session, row)
