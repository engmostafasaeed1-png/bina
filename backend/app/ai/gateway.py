"""Which model backend serves a company.

``BINA_AI_BACKEND`` picks the mode:

- ``claude``: one process-wide Claude backend with the environment's key (``FixedBackends``).
  Every call is recorded in ``ai_usage`` as provider ``Claude``, priced with Claude's default
  prices; no switch and no cap apply. The providers, routing and pins are not read, so the
  console refuses routing, pins and switching a provider on (``routing_not_active``).
- ``fake``: one process-wide fake backend; nothing is recorded. Routing and pins are not read
  either; the console still takes them (the end-to-end tests run in this mode) and says they
  are not used.
- ``settings``: chosen per company on every request (``SettingsBackends.for_tenant``):

  - the demo company gets the demo backend (``demo_backend_factory``, by default the scripted
    demo backend of ``app.demo.scripted``);
  - any other company gets a ``RoutingBackend`` (``app.ai.router``), which reads the master
    switch, the cap, the company's pin and the job's routing before every call, sends it to
    the right provider and records it. A customer company never gets scripted or fake output.
"""

from collections.abc import Callable
from datetime import date
from typing import Protocol
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.claude_backend import ClaudeBackend
from app.ai.fake_backend import FakeBackend
from app.ai.router import ProviderClients, RoutingBackend
from app.ai.types import ModelBackend
from app.ai.usage import UsageRecordingBackend
from app.config import Settings
from app.db import get_engine
from app.platform.models import PlatformSettings

__all__ = [
    "BackendResolver",
    "DemoBackendFactory",
    "FixedBackends",
    "ModelBackend",
    "SettingsBackends",
    "get_backend",
    "make_backends",
]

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
    """The same backend for every company: the ``claude`` and ``fake`` modes, and tests. With
    ``record`` each company's calls are recorded (``UsageRecordingBackend``)."""

    def __init__(self, backend: ModelBackend, *, record: bool = False) -> None:
        self.backend = backend
        self.record = record

    async def for_tenant(self, tenant_id: UUID) -> ModelBackend:
        if self.record:
            return UsageRecordingBackend(self.backend, tenant_id)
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
    """The ``settings`` mode: the demo company's scripted backend, or a ``RoutingBackend``.

    The providers' clients (``ProviderClients``) are shared by every company and cached per
    provider settings; ``aclose`` closes them at shutdown.
    """

    def __init__(
        self,
        demo_backend_factory: DemoBackendFactory = _scripted_demo,
        clients: ProviderClients | None = None,
    ) -> None:
        self._demo_backend_factory = demo_backend_factory
        self.clients = clients if clients is not None else ProviderClients()

    async def for_tenant(self, tenant_id: UUID) -> ModelBackend:
        # A plain session on the runtime engine: the platform tables have no row-level security.
        async with AsyncSession(get_engine(), expire_on_commit=False) as session, session.begin():
            row = await session.get(PlatformSettings, 1)
            if row is None:  # migration 0030 inserts it; its absence is a broken install
                raise RuntimeError("platform_settings row 1 is missing")
            if row.demo_tenant_id is not None and row.demo_tenant_id == tenant_id:
                return self._demo_backend_factory(row.demo_seed_day, row.demo_seed)
        return RoutingBackend(tenant_id, self.clients)

    async def aclose(self) -> None:
        await self.clients.aclose()


def make_backends(
    settings: Settings, *, demo_backend_factory: DemoBackendFactory | None = None
) -> BackendResolver:
    """The process's resolver for ``settings.ai_backend``."""
    if settings.ai_backend == "settings":
        return SettingsBackends(demo_backend_factory or _scripted_demo)
    return FixedBackends(get_backend(settings), record=settings.ai_backend == "claude")
