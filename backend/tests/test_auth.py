import json
import time
import uuid
from typing import Annotated, Any

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import Depends, FastAPI
from httpx import ASGITransport
from jwt.algorithms import RSAAlgorithm

from app import auth
from app.auth import CurrentUser, current_user
from tests.jwt_helpers import AUDIENCE, ISSUER, JWKS, KID, make_token

pytestmark = pytest.mark.usefixtures("jwks_patched")

TENANT = uuid.UUID("11111111-1111-1111-1111-111111111111")


async def _get(token: str | None) -> httpx.Response:
    app = FastAPI()

    @app.get("/me")
    async def me(user: Annotated[CurrentUser, Depends(current_user)]) -> dict[str, object]:
        return {
            "user_id": user.user_id,
            "tenant_id": str(user.tenant_id),
            "email": user.email,
            "roles": sorted(user.roles),
        }

    headers = {"Authorization": f"Bearer {token}"} if token else {}
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        return await c.get("/me", headers=headers)


async def test_valid_token_returns_current_user() -> None:
    response = await _get(make_token(TENANT, ["engineer", "admin"]))

    assert response.status_code == 200
    assert response.json() == {
        "user_id": "user-123",
        "tenant_id": str(TENANT),
        "email": "ali@example.com",
        "roles": ["admin", "engineer"],
    }


async def test_audience_as_list_is_accepted() -> None:
    response = await _get(make_token(TENANT, [], audience=["account", "bina-web"]))

    assert response.status_code == 200


async def test_expired_token_401_with_expired_message() -> None:
    response = await _get(make_token(TENANT, [], expired=True))

    assert response.status_code == 401
    assert response.json() == {"detail": "Your session expired. Sign in again."}


async def test_wrong_audience_401() -> None:
    response = await _get(make_token(TENANT, [], audience="other-app"))

    assert response.status_code == 401
    assert response.json() == {"detail": "Sign in to continue."}


async def test_wrong_issuer_401() -> None:
    response = await _get(make_token(TENANT, [], issuer="http://evil/realms/x"))

    assert response.status_code == 401
    assert response.json() == {"detail": "Sign in to continue."}


NO_COMPANY = "Your account isn't linked to a company. Contact your administrator."
SIGN_IN_UNAVAILABLE = "The sign-in service is unavailable. Try again in a few minutes."


async def test_missing_tenant_claim_403() -> None:
    response = await _get(make_token(None, []))

    assert response.status_code == 403
    assert response.json() == {"detail": NO_COMPANY}


async def test_invalid_tenant_claim_403() -> None:
    response = await _get(make_token("not-a-uuid", []))

    assert response.status_code == 403
    assert response.json() == {"detail": NO_COMPANY}


async def test_id_token_is_rejected_as_bearer() -> None:
    response = await _get(make_token(TENANT, [], typ="ID"))

    assert response.status_code == 401
    assert response.json() == {"detail": "Sign in to continue."}


async def test_token_without_typ_is_rejected() -> None:
    assert (await _get(make_token(TENANT, [], typ=None))).status_code == 401


async def test_missing_or_garbage_header_401() -> None:
    assert (await _get(None)).status_code == 401
    assert (await _get("garbage")).json() == {"detail": "Sign in to continue."}


# --- core security behaviours -------------------------------------------------


def _other_key_token() -> str:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = int(time.time())
    claims = {
        "iss": ISSUER,
        "aud": AUDIENCE,
        "sub": "u",
        "exp": now + 3600,
        "tenant_id": str(TENANT),
        "typ": "Bearer",
    }
    return jwt.encode(claims, key, algorithm="RS256", headers={"kid": KID})


async def test_token_signed_by_different_key_rejected() -> None:
    response = await _get(_other_key_token())

    assert response.status_code == 401
    assert response.json() == {"detail": "Sign in to continue."}


async def test_hs256_token_using_public_key_as_secret_rejected() -> None:
    secret = JWKS["keys"][0]["n"] * 2  # public key material as HMAC secret
    claims = {
        "iss": ISSUER,
        "aud": AUDIENCE,
        "sub": "u",
        "exp": int(time.time()) + 3600,
        "tenant_id": str(TENANT),
    }
    token = jwt.encode(claims, secret, algorithm="HS256", headers={"kid": KID})

    assert (await _get(token)).status_code == 401


async def test_alg_none_token_rejected() -> None:
    claims = {
        "iss": ISSUER,
        "aud": AUDIENCE,
        "sub": "u",
        "exp": int(time.time()) + 3600,
        "tenant_id": str(TENANT),
    }
    token = jwt.encode(claims, "", algorithm="none", headers={"kid": KID})

    assert (await _get(token)).status_code == 401


async def test_non_bearer_scheme_rejected() -> None:
    app = FastAPI()

    @app.get("/me")
    async def me(user: Annotated[CurrentUser, Depends(current_user)]) -> dict[str, str]:
        return {"user_id": user.user_id}

    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        response = await c.get("/me", headers={"Authorization": "Basic abc"})

    assert response.status_code == 401
    assert response.json() == {"detail": "Sign in to continue."}


class _Fetcher:
    def __init__(self, jwks_seq: list[dict[str, Any]]) -> None:
        self.seq = jwks_seq
        self.calls = 0

    async def __call__(self, issuer: str) -> dict[str, Any]:
        self.calls += 1
        return self.seq[min(self.calls - 1, len(self.seq) - 1)]


def _rotated_jwks() -> tuple[dict[str, Any], str]:
    new = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk: dict[str, Any] = json.loads(RSAAlgorithm.to_jwk(new.public_key()))
    jwk.update({"kid": "new-key", "use": "sig", "alg": "RS256"})
    claims = {
        "iss": ISSUER,
        "aud": AUDIENCE,
        "sub": "u",
        "exp": int(time.time()) + 3600,
        "tenant_id": str(TENANT),
        "typ": "Bearer",
    }
    token = jwt.encode(claims, new, algorithm="RS256", headers={"kid": "new-key"})
    return {"keys": [*JWKS["keys"], jwk]}, token


async def test_key_rotation_refreshes_once_then_throttles(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rotated, new_token = _rotated_jwks()
    fetcher = _Fetcher([JWKS, rotated])
    monkeypatch.setattr(auth, "fetch_jwks", fetcher)
    clock = [1000.0]
    monkeypatch.setattr(auth, "_now", lambda: clock[0])

    assert (await _get(make_token(TENANT, []))).status_code == 200
    assert fetcher.calls == 1

    # Unknown kid inside the throttle window: no refetch, rejected.
    clock[0] += 10
    assert (await _get(new_token)).status_code == 401
    assert fetcher.calls == 1

    # After the window, the unknown kid triggers one refresh and succeeds.
    clock[0] += 60
    assert (await _get(new_token)).status_code == 200
    assert fetcher.calls == 2

    # Another unknown kid right after: throttled again.
    unknown = jwt.encode({"sub": "x"}, "s" * 40, algorithm="HS256", headers={"kid": "nope"})
    assert (await _get(unknown)).status_code == 401
    assert fetcher.calls == 2


async def test_cold_cache_unknown_kid_fetches_once(monkeypatch: pytest.MonkeyPatch) -> None:
    fetcher = _Fetcher([JWKS])
    monkeypatch.setattr(auth, "fetch_jwks", fetcher)
    unknown = jwt.encode({"sub": "x"}, "s" * 40, algorithm="HS256", headers={"kid": "nope"})

    assert (await _get(unknown)).status_code == 401
    assert fetcher.calls == 1


async def test_jwks_unavailable_with_no_cached_keys_returns_503(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0

    async def boom(issuer: str) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        raise httpx.ConnectError("down")

    monkeypatch.setattr(auth, "fetch_jwks", boom)
    clock = [1000.0]
    monkeypatch.setattr(auth, "_now", lambda: clock[0])

    response = await _get(make_token(TENANT, []))

    assert response.status_code == 503
    assert response.json() == {"detail": SIGN_IN_UNAVAILABLE}
    assert calls == 1

    # During the outage failed fetches are throttled too: no refetch on every request.
    clock[0] += 10
    assert (await _get(make_token(TENANT, []))).status_code == 503
    assert calls == 1

    clock[0] += 60
    assert (await _get(make_token(TENANT, []))).status_code == 503
    assert calls == 2


async def test_jwks_refresh_failure_serves_stale_cached_keys(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    calls = 0
    up = True

    async def flaky(issuer: str) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        if not up:
            raise httpx.ConnectError("down")
        return JWKS

    monkeypatch.setattr(auth, "fetch_jwks", flaky)
    clock = [1000.0]
    monkeypatch.setattr(auth, "_now", lambda: clock[0])

    assert (await _get(make_token(TENANT, []))).status_code == 200
    assert calls == 1

    # The cache expires while the identity provider is down: the stale keys still work.
    up = False
    clock[0] += auth.JWKS_TTL_SECONDS + 1
    assert (await _get(make_token(TENANT, []))).status_code == 200
    assert calls == 2
    assert "stale signing keys" in caplog.text

    # And the failed fetch is throttled: the next request does not refetch.
    clock[0] += 5
    assert (await _get(make_token(TENANT, []))).status_code == 200
    assert calls == 2


# --- Keycloak reached inside the container network (ruling F14) ---------------------------

_REAL_FETCH_JWKS = auth.fetch_jwks  # captured before the fixture patches it


def test_backchannel_url_moves_the_issuer_base_to_the_internal_url() -> None:
    issuer = "https://manara.local/auth/realms/manara"
    internal = "http://keycloak:8080/auth"
    assert (
        auth.backchannel_url(f"{issuer}/protocol/openid-connect/certs", issuer, internal)
        == "http://keycloak:8080/auth/realms/manara/protocol/openid-connect/certs"
    )
    # Already internal (hostname-backchannel-dynamic), or no internal URL: unchanged.
    certs = "http://keycloak:8080/auth/realms/manara/protocol/openid-connect/certs"
    assert auth.backchannel_url(certs, issuer, internal) == certs
    assert auth.backchannel_url(f"{issuer}/x", issuer, "") == f"{issuer}/x"


async def test_jwks_fetched_from_the_internal_url_while_iss_stays_public(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.config import get_settings

    monkeypatch.setenv("BINA_OIDC_INTERNAL_URL", "http://keycloak:8080/auth/")
    get_settings.cache_clear()
    issuer = "https://manara.local/auth/realms/manara"
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if request.url.path.endswith("/.well-known/openid-configuration"):
            # Keycloak may still name the public host; the fetch must not follow it.
            return httpx.Response(
                200, json={"issuer": issuer, "jwks_uri": f"{issuer}/protocol/openid-connect/certs"}
            )
        return httpx.Response(200, json=JWKS)

    jwks = await _REAL_FETCH_JWKS(issuer, transport=httpx.MockTransport(handler))

    assert jwks == JWKS
    assert seen == [
        "http://keycloak:8080/auth/realms/manara/.well-known/openid-configuration",
        "http://keycloak:8080/auth/realms/manara/protocol/openid-connect/certs",
    ]
    get_settings.cache_clear()
