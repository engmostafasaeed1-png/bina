import json
import time
import uuid
from collections.abc import Iterator
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

from app import auth
from app.config import get_settings

ISSUER = "http://localhost:8080/realms/bina"
AUDIENCE = "bina-web"
KID = "test-key"

_private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_jwk: dict[str, Any] = json.loads(RSAAlgorithm.to_jwk(_private_key.public_key()))
_jwk.update({"kid": KID, "use": "sig", "alg": "RS256"})
JWKS: dict[str, Any] = {"keys": [_jwk]}


def make_token(
    tenant_id: uuid.UUID | str | None,
    roles: list[str],
    expired: bool = False,
    *,
    audience: str | list[str] = AUDIENCE,
    issuer: str = ISSUER,
    sub: str = "user-123",
    email: str = "ali@example.com",
    typ: str | None = "Bearer",
) -> str:
    now = int(time.time())
    claims: dict[str, Any] = {
        "iss": issuer,
        "aud": audience,
        "sub": sub,
        "email": email,
        "iat": now - 7200 if expired else now,
        "exp": now - 3600 if expired else now + 3600,
        "realm_access": {"roles": roles},
    }
    if typ is not None:  # Keycloak access tokens carry typ "Bearer"; ID tokens carry "ID"
        claims["typ"] = typ
    if tenant_id is not None:
        claims["tenant_id"] = str(tenant_id)
    return jwt.encode(claims, _private_key, algorithm="RS256", headers={"kid": KID})


@pytest.fixture
def jwks_patched(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Settings point at the test issuer and the JWKS fetch returns the test key (no network)."""
    monkeypatch.setenv("BINA_DATABASE_URL", "postgresql+asyncpg://u:p@localhost/x")
    monkeypatch.setenv("BINA_S3_ACCESS_KEY", "x")
    monkeypatch.setenv("BINA_S3_SECRET_KEY", "x")
    monkeypatch.setenv("BINA_AI_BACKEND", "fake")
    monkeypatch.setenv("BINA_EDITION", "saas")
    monkeypatch.setenv("BINA_OIDC_ISSUER", ISSUER)
    monkeypatch.setenv("BINA_OIDC_AUDIENCE", AUDIENCE)
    get_settings.cache_clear()

    async def fake_fetch(issuer: str) -> dict[str, Any]:
        return JWKS

    monkeypatch.setattr(auth, "fetch_jwks", fake_fetch)
    auth.clear_jwks_cache()
    yield
    auth.clear_jwks_cache()
    get_settings.cache_clear()
