"""Which model backend serves a company.

``BINA_AI_BACKEND`` picks the mode:

- ``claude`` and ``fake``: one process-wide backend for every company, as before
  (``FixedBackends``). Nothing is recorded and no cap applies.
- ``settings``: chosen per company from ``platform_settings`` on every request
  (``SettingsBackends.for_tenant``, the plan's ``backend_for(tenant_id)``):

  - the demo company gets the demo backend (``demo_backend_factory``, by default the scripted
    demo backend of ``app.demo.scripted``);
  - any other company gets Claude with the stored key and model, wrapped in
    ``UsageRecordingBackend`` (cap checked before every call, usage recorded after), when a key
    is set, AI is on and this month's spend is below the cap;
  - otherwise ``UnavailableBackend`` with ``no_ai_key``, ``ai_off`` or ``spend_cap_reached``:
    a customer company never gets scripted or fake output.
"""

import hashlib
import logging
from collections.abc import Callable
from datetime import date
from typing import Protocol
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.claude_backend import ClaudeBackend
from app.ai.fake_backend import FakeBackend
from app.ai.types import ModelBackend
from app.ai.unavailable import AI_OFF, NO_AI_KEY, SPEND_CAP_REACHED, UnavailableBackend
from app.ai.usage import UsageRecordingBackend, month_spend_usd
from app.config import Settings
from app.db import get_engine
from app.platform.models import PlatformSettings
from app.platform.secrets import decrypt

__all__ = [
    "BackendResolver",
    "DemoBackendFactory",
    "FixedBackends",
    "ModelBackend",
    "SettingsBackends",
    "get_backend",
    "make_backends",
]

logger = logging.getLogger(__name__)

# Builds the demo company's backend from the seed its answers are rebuilt from
# (platform_settings.demo_seed_day and demo_seed).
DemoBackendFactory = Callable[[date | None, int | None], ModelBackend]


class BackendResolver(Protocol):
    """Hands out the backend for one company; the worker and the API hold one per process."""

    async def for_tenant(self, tenant_id: UUID) -> ModelBackend: ...

    async def aclose(self) -> None: ...


def get_backend(settings: Settings) -> ModelBackend:
    """The process-wide backend of the ``claude`` and ``fake`` modes (also used by the evals)."""
    if settings.ai_backend == "claude":
        return ClaudeBackend(api_key=settings.anthropic_api_key.get_secret_value())
    if settings.ai_backend == "fake":
        return FakeBackend()
    raise ValueError("BINA_AI_BACKEND=settings has no process-wide backend; use make_backends")


class FixedBackends:
    """The same backend for every company: the ``claude`` and ``fake`` modes, and tests."""

    def __init__(self, backend: ModelBackend) -> None:
        self.backend = backend

    async def for_tenant(self, tenant_id: UUID) -> ModelBackend:
        return self.backend

    async def aclose(self) -> None:
        close = getattr(self.backend, "aclose", None)  # optional: not every backend holds a client
        if close is not None:
            await close()


def _scripted_demo(seed_day: date | None, seed: int | None) -> ModelBackend:
    """The scripted demo backend (``app.demo.scripted``), its answers rebuilt from the seed."""
    from app.demo.scripted import demo_backend  # imported late: it imports the notices modules

    return demo_backend(seed_day, seed)


class SettingsBackends:
    """The ``settings`` mode: each company's backend from ``platform_settings``.

    Claude clients are cached per (key fingerprint, model). A change of key or model closes the
    old client; ``aclose`` closes the rest at shutdown.
    """

    def __init__(self, demo_backend_factory: DemoBackendFactory = _scripted_demo) -> None:
        self._demo_backend_factory = demo_backend_factory
        self._clients: dict[tuple[str, str], ClaudeBackend] = {}

    async def for_tenant(self, tenant_id: UUID) -> ModelBackend:
        # A plain session on the runtime engine: the platform tables have no row-level security.
        async with AsyncSession(get_engine(), expire_on_commit=False) as session, session.begin():
            row = await session.get(PlatformSettings, 1)
            if row is None:  # migration 0030 inserts it; its absence is a broken install
                raise RuntimeError("platform_settings row 1 is missing")
            if row.demo_tenant_id is not None and row.demo_tenant_id == tenant_id:
                return self._demo_backend_factory(row.demo_seed_day, row.demo_seed)
            if row.api_key_encrypted is None:
                return UnavailableBackend(NO_AI_KEY)
            if not row.enabled:
                return UnavailableBackend(AI_OFF)
            if await month_spend_usd(session) >= row.monthly_cap_usd:
                return UnavailableBackend(SPEND_CAP_REACHED)
            stored, model = bytes(row.api_key_encrypted), row.model
        claude = await self._claude(decrypt(stored), model)
        return UsageRecordingBackend(claude, tenant_id)

    async def _claude(self, api_key: str, model: str) -> ClaudeBackend:
        cache_key = (hashlib.sha256(api_key.encode("utf-8")).hexdigest(), model)
        found = self._clients.get(cache_key)
        if found is not None:
            return found
        # One key and one model are current at a time: whatever else is cached is stale.
        await self._close_all()
        client = ClaudeBackend(api_key=api_key, model=model)
        self._clients[cache_key] = client
        return client

    async def _close_all(self) -> None:
        stale, self._clients = list(self._clients.values()), {}
        for client in stale:
            try:
                await client.aclose()
            except Exception as exc:
                logger.warning("Closing a Claude client failed with %s", type(exc).__name__)

    async def aclose(self) -> None:
        await self._close_all()


def make_backends(
    settings: Settings, *, demo_backend_factory: DemoBackendFactory | None = None
) -> BackendResolver:
    """The process's resolver for ``settings.ai_backend``."""
    if settings.ai_backend == "settings":
        return SettingsBackends(demo_backend_factory or _scripted_demo)
    return FixedBackends(get_backend(settings))
