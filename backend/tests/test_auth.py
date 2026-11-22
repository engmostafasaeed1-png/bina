import uuid
from typing import Annotated

import httpx
import pytest
from fastapi import Depends, FastAPI
from httpx import ASGITransport

from app.auth import CurrentUser, current_user
from tests.jwt_helpers import make_token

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


async def test_missing_tenant_claim_401() -> None:
    response = await _get(make_token(None, []))

    assert response.status_code == 401
    assert response.json() == {"detail": "Sign in to continue."}


async def test_invalid_tenant_claim_401() -> None:
    response = await _get(make_token("not-a-uuid", []))

    assert response.status_code == 401


async def test_missing_or_garbage_header_401() -> None:
    assert (await _get(None)).status_code == 401
    assert (await _get("garbage")).json() == {"detail": "Sign in to continue."}
