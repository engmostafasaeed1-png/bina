"""Helpers shared by the licensing tests: the committed dev private key and payload builders."""

import json
import uuid
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import load_pem_private_key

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
