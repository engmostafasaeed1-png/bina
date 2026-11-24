"""Helpers shared by the licensing tests: the committed dev private key and payload builders."""

import json
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import load_pem_private_key
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.licensing import envelope
from app.licensing.dev_keys import DEV_KEY_ID
from tests.documents.conftest import oidc_patched, store, tenants

__all__ = ["lic_tenants", "oidc_patched", "store", "tenants"]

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
        for table in ("licences", "licence_clock"):
            await conn.execute(
                text(f"delete from {table} where tenant_id = any(:ids)"), {"ids": tenants}
            )
