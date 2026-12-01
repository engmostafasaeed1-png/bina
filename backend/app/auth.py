import logging
import time
import uuid
from dataclasses import dataclass
from typing import Annotated, Any

import httpx
import jwt
from fastapi import Header, HTTPException

from app.config import get_settings
from app.logs import tenant_id_var

logger = logging.getLogger(__name__)

JWKS_TTL_SECONDS = 600
# Minimum gap between JWKS fetches beyond the TTL: for an unknown kid (key rotation) and after
# a failed fetch, so neither unauthenticated callers nor an outage make us hammer the provider.
JWKS_MIN_REFRESH_SECONDS = 60
SIGN_IN_MESSAGE = "Sign in to continue."
_EXPIRED = "Your session expired. Sign in again."
_SIGN_IN_UNAVAILABLE = "The sign-in service is unavailable. Try again in a few minutes."
_NO_COMPANY = "Your account isn't linked to a company. Contact your administrator."

_jwks_cache: tuple[float, dict[str, Any]] | None = None  # (fetched at, keys)
_last_failure: float | None = None  # when the last fetch failed, for throttling


@dataclass(frozen=True)
class CurrentUser:
    user_id: str
    tenant_id: uuid.UUID
    email: str
    roles: frozenset[str]


class SignInUnavailableError(Exception):
    """No signing keys could be obtained from the identity provider."""


def backchannel_url(url: str, issuer: str, internal: str) -> str:
    """``url`` with the issuer's Keycloak base replaced by ``internal`` (when one is set).

    Inside the container network the public address (``https://<laptop>/auth``) neither resolves
    nor has a trusted certificate, so the backend talks to Keycloak at ``BINA_OIDC_INTERNAL_URL``
    (e.g. ``http://keycloak:8080/auth``). Only where it connects changes: tokens are still
    checked against the public issuer.
    """
    internal = internal.strip().rstrip("/")
    public_base = issuer.rstrip("/").rpartition("/realms/")[0]
    if not internal or not public_base or not url.startswith(f"{public_base}/"):
        return url
    return internal + url[len(public_base) :]


async def fetch_jwks(
    issuer: str, *, transport: httpx.AsyncBaseTransport | None = None
) -> dict[str, Any]:
    """Fetch the issuer's signing keys via OIDC discovery, over the internal URL when set."""
    base = issuer.rstrip("/")
    internal = get_settings().oidc_internal_url
    async with httpx.AsyncClient(timeout=5.0, transport=transport) as client:
        discovery = await client.get(
            backchannel_url(f"{base}/.well-known/openid-configuration", base, internal)
        )
        discovery.raise_for_status()
        response = await client.get(backchannel_url(discovery.json()["jwks_uri"], base, internal))
        response.raise_for_status()
        jwks: dict[str, Any] = response.json()
        return jwks


def clear_jwks_cache() -> None:
    global _jwks_cache, _last_failure
    _jwks_cache = None
    _last_failure = None


def _now() -> float:
    return time.monotonic()


async def _refresh(issuer: str) -> dict[str, Any] | None:
    """Fetch new keys and cache them; None if the fetch failed or is throttled after a failure."""
    global _jwks_cache, _last_failure
    if _last_failure is not None and _now() - _last_failure < JWKS_MIN_REFRESH_SECONDS:
        return None
    try:
        jwks = await fetch_jwks(issuer)
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        _last_failure = _now()
        logger.warning("Could not fetch the identity provider's signing keys", exc_info=True)
        return None
    _jwks_cache = (_now(), jwks)
    _last_failure = None
    return jwks


async def _get_jwks(issuer: str) -> tuple[dict[str, Any], bool]:
    """Return (keys, freshly_fetched). Cached for JWKS_TTL_SECONDS.

    If a refresh fails, the stale cached keys are served (with a warning) rather than signing
    everyone out; with no keys at all, SignInUnavailableError is raised.
    """
    if _jwks_cache is not None and _now() - _jwks_cache[0] < JWKS_TTL_SECONDS:
        return _jwks_cache[1], False
    jwks = await _refresh(issuer)
    if jwks is not None:
        return jwks, True
    if _jwks_cache is not None:
        logger.warning("Serving stale signing keys: the identity provider is unreachable")
        return _jwks_cache[1], False
    raise SignInUnavailableError


def _find_key(jwks: dict[str, Any], kid: object) -> Any | None:
    for jwk in jwks.get("keys", []):
        if jwk.get("kid") == kid:
            return jwt.PyJWK(jwk).key
    return None


def unauthorized(detail: str = SIGN_IN_MESSAGE) -> HTTPException:
    return HTTPException(status_code=401, detail=detail, headers={"WWW-Authenticate": "Bearer"})


async def _signing_key(token: str, issuer: str) -> Any:
    kid = jwt.get_unverified_header(token).get("kid")
    jwks, fresh = await _get_jwks(issuer)
    key = _find_key(jwks, kid)
    if key is None and not fresh and _jwks_cache is not None:
        # Possible key rotation: refetch, but at most once per JWKS_MIN_REFRESH_SECONDS so
        # unauthenticated callers cannot make us hammer the identity provider.
        if _now() - _jwks_cache[0] >= JWKS_MIN_REFRESH_SECONDS:
            refreshed = await _refresh(issuer)
            if refreshed is not None:
                key = _find_key(refreshed, kid)
    if key is None:
        raise jwt.InvalidTokenError("unknown signing key")
    return key


async def current_user(authorization: Annotated[str | None, Header()] = None) -> CurrentUser:
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise unauthorized()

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
    except SignInUnavailableError:
        raise HTTPException(status_code=503, detail=_SIGN_IN_UNAVAILABLE) from None
    except jwt.ExpiredSignatureError:
        raise unauthorized(_EXPIRED) from None
    except jwt.PyJWTError:
        raise unauthorized() from None
    # Keycloak access tokens carry typ "Bearer"; ID tokens ("ID") must not work as bearer tokens.
    if claims.get("typ") != "Bearer":
        raise unauthorized()

    # A valid sign-in whose account is not linked to a company: not a session problem.
    try:
        tenant_id = uuid.UUID(str(claims["tenant_id"]))
    except (KeyError, ValueError):
        raise HTTPException(status_code=403, detail=_NO_COMPANY) from None
    tenant_id_var.set(str(tenant_id))  # for this request's log lines (app.logs)

    realm_access = claims.get("realm_access")
    roles = realm_access.get("roles", []) if isinstance(realm_access, dict) else []
    return CurrentUser(
        user_id=str(claims["sub"]),
        tenant_id=tenant_id,
        email=str(claims.get("email", "")),
        roles=frozenset(str(r) for r in roles),
    )
