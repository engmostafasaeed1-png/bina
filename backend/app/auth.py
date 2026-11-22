import time
import uuid
from dataclasses import dataclass
from typing import Annotated, Any

import httpx
import jwt
from fastapi import Header, HTTPException

from app.config import get_settings

JWKS_TTL_SECONDS = 600
_SIGN_IN = "Sign in to continue."
_EXPIRED = "Your session expired. Sign in again."

_jwks_cache: tuple[float, dict[str, Any]] | None = None


@dataclass(frozen=True)
class CurrentUser:
    user_id: str
    tenant_id: uuid.UUID
    email: str
    roles: frozenset[str]


async def fetch_jwks(issuer: str) -> dict[str, Any]:
    """Fetch the issuer's signing keys via OIDC discovery."""
    base = issuer.rstrip("/")
    async with httpx.AsyncClient(timeout=5.0) as client:
        discovery = await client.get(f"{base}/.well-known/openid-configuration")
        discovery.raise_for_status()
        response = await client.get(discovery.json()["jwks_uri"])
        response.raise_for_status()
        jwks: dict[str, Any] = response.json()
        return jwks


def clear_jwks_cache() -> None:
    global _jwks_cache
    _jwks_cache = None


async def _get_jwks(issuer: str, *, refresh: bool = False) -> dict[str, Any]:
    global _jwks_cache
    now = time.monotonic()
    if not refresh and _jwks_cache is not None and now - _jwks_cache[0] < JWKS_TTL_SECONDS:
        return _jwks_cache[1]
    jwks = await fetch_jwks(issuer)
    _jwks_cache = (now, jwks)
    return jwks


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(status_code=401, detail=detail, headers={"WWW-Authenticate": "Bearer"})


async def _signing_key(token: str, issuer: str) -> Any:
    kid = jwt.get_unverified_header(token).get("kid")
    for refresh in (False, True):  # retry once with fresh keys to survive key rotation
        jwks = await _get_jwks(issuer, refresh=refresh)
        for jwk in jwks.get("keys", []):
            if jwk.get("kid") == kid:
                return jwt.PyJWK(jwk).key
    raise jwt.InvalidTokenError("unknown signing key")


async def current_user(authorization: Annotated[str | None, Header()] = None) -> CurrentUser:
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise _unauthorized(_SIGN_IN)

    settings = get_settings()
    try:
        key = await _signing_key(token, settings.oidc_issuer)
        claims = jwt.decode(
            token,
            key,
            algorithms=["RS256"],
            audience=settings.oidc_audience,
            issuer=settings.oidc_issuer,
            options={"require": ["exp", "iss", "aud", "sub"]},
        )
        tenant_id = uuid.UUID(str(claims["tenant_id"]))
    except jwt.ExpiredSignatureError:
        raise _unauthorized(_EXPIRED) from None
    except (jwt.PyJWTError, KeyError, ValueError, httpx.HTTPError):
        raise _unauthorized(_SIGN_IN) from None

    realm_access = claims.get("realm_access")
    roles = realm_access.get("roles", []) if isinstance(realm_access, dict) else []
    return CurrentUser(
        user_id=str(claims["sub"]),
        tenant_id=tenant_id,
        email=str(claims.get("email", "")),
        roles=frozenset(str(r) for r in roles),
    )
