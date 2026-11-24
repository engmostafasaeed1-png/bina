"""Helpers shared by the licensing tests: the committed dev private key and payload builders."""

import json
import uuid
from collections.abc import AsyncIterator
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
import pytest_asyncio
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import load_pem_private_key
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.auth import CurrentUser
from app.config import get_settings
from app.db import tenant_session
from app.directory import DirectoryUser, FakeDirectory
from app.licensing import envelope, state
from app.licensing.dev_keys import DEV_KEY_ID
from app.licensing.store import accept_licence
from tests.documents.conftest import oidc_patched, store, tenants

__all__ = ["lic_tenants", "oidc_patched", "store", "tenants"]

LICENSING_TESTS = Path(__file__).parent


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Every test in this package runs against the real licence state (see tests/conftest.py)."""
    for item in items:
        if LICENSING_TESTS in item.path.parents:
            item.add_marker(pytest.mark.real_licence)


DEV_PRIVATE_PEM = Path(__file__).parents[1] / "fixtures" / "licence-dev-keys" / "dev-private.pem"


@pytest.fixture
def dev_private_key() -> Ed25519PrivateKey:
    key = load_pem_private_key(DEV_PRIVATE_PEM.read_bytes(), password=None)
    assert isinstance(key, Ed25519PrivateKey)
    return key


def payload_dict(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "licence_id": "LIC-2026-001",
        "customer_name": "Acme Contracting",
        "tenant_id": str(uuid.UUID(int=1)),
        "edition": "saas",
        "seat_mode": "pooled",
        "seats": 5,
        "modules": ["notices_claims"],
        "starts_on": "2026-01-01",
        "ends_on": "2026-12-31",
        "issued_at": "2026-01-01T00:00:00+00:00",
    }
    base.update(overrides)
    return {k: v for k, v in base.items() if v is not None}


def payload_bytes(**overrides: Any) -> bytes:
    return json.dumps(payload_dict(**overrides)).encode("utf-8")


def issue_text(**overrides: Any) -> str:
    """A `.bina-licence` file signed with the committed dev key (a None override drops a field)."""
    key = load_pem_private_key(DEV_PRIVATE_PEM.read_bytes(), password=None)
    assert isinstance(key, Ed25519PrivateKey)
    fields = {k: (str(v) if isinstance(v, uuid.UUID) else v) for k, v in overrides.items()}
    return envelope.encode(payload_bytes(**fields), DEV_KEY_ID, key)


@pytest_asyncio.fixture
async def lic_tenants(
    tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> AsyncIterator[list[uuid.UUID]]:
    """Two fresh tenant ids; their licence rows are removed afterwards (before the base cleanup)."""
    yield tenants
    async with owner_engine.begin() as conn:
        for table in ("licence_notices", "licence_seats", "licences", "licence_clock"):
            await conn.execute(
                text(f"delete from {table} where tenant_id = any(:ids)"), {"ids": tenants}
            )


# --- seats ---------------------------------------------------------------------------------

NOW = datetime(2026, 6, 1, 9, tzinfo=ZoneInfo("Asia/Riyadh"))


@pytest.fixture
def fixed_now(monkeypatch: pytest.MonkeyPatch) -> datetime:
    monkeypatch.setattr(state, "now", lambda: NOW)
    return NOW


def admin_user(tenant: uuid.UUID, user_id: str = "admin-1") -> CurrentUser:
    return CurrentUser(
        user_id=user_id, tenant_id=tenant, email="a@example.com", roles=frozenset({"admin"})
    )


def person(user_id: str, *roles: str) -> DirectoryUser:
    return DirectoryUser(user_id, user_id.title(), f"{user_id}@example.com", frozenset(roles))


def team(*tenants: uuid.UUID) -> FakeDirectory:
    """In each tenant: u1 admin, u2 contracts manager, u3 and u4 project users, v1 viewer."""
    return FakeDirectory(
        {
            tenant: [
                person("u1", "admin"),
                person("u2", "contracts_manager"),
                person("u3", "project_user"),
                person("u4", "project_user"),
                person("v1", "viewer"),
            ]
            for tenant in tenants
        }
    )


async def accept(tenant: uuid.UUID, **overrides: Any) -> uuid.UUID:
    """Store a dev-signed licence (default: one pooled licence over 2026); return its row id."""
    async with tenant_session(tenant) as session:
        accepted = await accept_licence(
            session, admin_user(tenant), issue_text(tenant_id=tenant, **overrides), get_settings()
        )
    return accepted.row_id


async def audit_rows(tenant: uuid.UUID, action: str) -> list[Any]:
    async with tenant_session(tenant) as session:
        result = await session.execute(
            text("select actor_id, target_id, data from audit_events where action = :a"),
            {"a": action},
        )
        return list(result.all())
