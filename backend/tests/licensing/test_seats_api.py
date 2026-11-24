"""The seat routes: admin only; list, assign and free."""

import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
import pytest_asyncio
from httpx import ASGITransport
from sqlalchemy import text

from app.db import tenant_session
from app.directory import DirectoryUnavailableError, get_directory
from app.main import create_app
from tests.jwt_helpers import make_token
from tests.licensing.conftest import accept, team

pytestmark = pytest.mark.usefixtures("oidc_patched", "lic_tenants", "fixed_now")

POOLED = {"seat_mode": "pooled", "modules": ["notices_claims", "pmo"], "seats": 2}


class BrokenDirectory:
    async def users(self, tenant_id: uuid.UUID) -> list[Any]:
        raise DirectoryUnavailableError


@pytest_asyncio.fixture
async def client(lic_tenants: list[uuid.UUID]) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app()
    directory = team(*lic_tenants)
    app.dependency_overrides[get_directory] = lambda: directory
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


def auth(tenant: uuid.UUID, *roles: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {make_token(tenant, list(roles), sub='admin-1')}"}


async def seat_rows(tenant: uuid.UUID) -> list[tuple[str, str]]:
    async with tenant_session(tenant) as session:
        result = await session.execute(text("select user_id, seat_key from licence_seats"))
        return sorted((r.user_id, r.seat_key) for r in result)


async def test_list_assign_and_free(
    client: httpx.AsyncClient, lic_tenants: list[uuid.UUID]
) -> None:
    tenant = lic_tenants[0]
    await accept(tenant, **POOLED)
    headers = auth(tenant, "admin")

    put = await client.put("/licence/seats/u2/pooled", headers=headers)
    assert put.status_code == 204 and put.content == b""
    # A holder who is no longer in the directory (a direct row, as after they left the company).
    async with tenant_session(tenant) as session:
        await session.execute(
            text(
                "insert into licence_seats (tenant_id, user_id, seat_key, assigned_by) "
                "values (:t, 'gone-1', 'pooled', 'admin-1')"
            ),
            {"t": tenant},
        )

    body = (await client.get("/licence/seats", headers=headers)).json()

    assert body["seat_mode"] == "pooled"
    assert body["usage"] == [{"seat_key": "pooled", "used": 2, "allowed": 2, "over_by": 0}]
    by_id = {u["user_id"]: u for u in body["users"]}
    assert set(by_id) == {"u1", "u2", "u3", "u4", "v1", "gone-1"}
    assert by_id["u2"] == {
        "user_id": "u2",
        "name": "U2",
        "email": "u2@example.com",
        "roles": ["contracts_manager"],
        "needs_seat": True,
        "seats": ["pooled"],
        "in_directory": True,
    }
    assert (by_id["v1"]["needs_seat"], by_id["u3"]["seats"]) == (False, [])
    assert (by_id["gone-1"]["in_directory"], by_id["gone-1"]["seats"]) == (False, ["pooled"])

    assert (await client.delete("/licence/seats/gone-1/pooled", headers=headers)).status_code == 204
    assert (await client.delete("/licence/seats/gone-1/pooled", headers=headers)).status_code == 204
    assert await seat_rows(tenant) == [("u2", "pooled")]


@pytest.mark.parametrize(
    ("user_id", "key", "status", "code"),
    [
        ("v1", "pooled", 422, "viewer_needs_no_seat"),
        ("nobody", "pooled", 422, "unknown_user"),
        ("u3", "pmo", 422, "wrong_seat_mode"),
        ("u3", "bogus", 422, None),  # not a seat key: rejected by validation
    ],
)
async def test_assign_errors(
    client: httpx.AsyncClient,
    lic_tenants: list[uuid.UUID],
    user_id: str,
    key: str,
    status: int,
    code: str | None,
) -> None:
    tenant = lic_tenants[0]
    await accept(tenant, **POOLED)

    r = await client.put(f"/licence/seats/{user_id}/{key}", headers=auth(tenant, "admin"))

    assert r.status_code == status
    if code:
        assert r.json()["code"] == code
        assert r.json()["detail"]
    assert await seat_rows(tenant) == []


async def test_limit_and_unlicensed_are_409(
    client: httpx.AsyncClient, lic_tenants: list[uuid.UUID]
) -> None:
    tenant = lic_tenants[0]
    await accept(tenant, **{**POOLED, "seats": 1})
    headers = auth(tenant, "admin")
    await client.put("/licence/seats/u2/pooled", headers=headers)

    full = await client.put("/licence/seats/u3/pooled", headers=headers)
    assert (full.status_code, full.json()["code"]) == (409, "seat_limit_reached")

    none = await client.put("/licence/seats/u1/pooled", headers=auth(lic_tenants[1], "admin"))
    assert (none.status_code, none.json()["code"]) == (409, "module_not_licensed")


async def test_seat_routes_admin_only(
    client: httpx.AsyncClient, lic_tenants: list[uuid.UUID]
) -> None:
    tenant = lic_tenants[0]
    await accept(tenant, **POOLED)
    await client.put("/licence/seats/u2/pooled", headers=auth(tenant, "admin"))

    for role in ("contracts_manager", "project_user", "viewer"):
        headers = auth(tenant, role)
        assert (await client.get("/licence/seats", headers=headers)).status_code == 403
        put = await client.put("/licence/seats/u3/pooled", headers=headers)
        assert (put.status_code, put.json()["code"]) == (403, "forbidden")
        assert (await client.delete("/licence/seats/u2/pooled", headers=headers)).status_code == 403
    assert (await client.get("/licence/seats")).status_code == 401
    assert (await client.put("/licence/seats/u3/pooled")).status_code == 401
    assert await seat_rows(tenant) == [("u2", "pooled")]


async def test_directory_unavailable_is_503(lic_tenants: list[uuid.UUID]) -> None:
    tenant = lic_tenants[0]
    await accept(tenant, **POOLED)
    app = create_app()
    app.dependency_overrides[get_directory] = lambda: BrokenDirectory()
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        headers = auth(tenant, "admin")
        listing = await c.get("/licence/seats", headers=headers)
        put = await c.put("/licence/seats/u2/pooled", headers=headers)

    assert [r.status_code for r in (listing, put)] == [503, 503]
    assert put.json()["code"] == "directory_unavailable"
    assert await seat_rows(tenant) == []


async def test_seats_of_another_tenant_are_invisible(
    client: httpx.AsyncClient, lic_tenants: list[uuid.UUID]
) -> None:
    a, b = lic_tenants
    await accept(a, **POOLED)
    await accept(b, **POOLED)
    await client.put("/licence/seats/u2/pooled", headers=auth(a, "admin"))

    body = (await client.get("/licence/seats", headers=auth(b, "admin"))).json()

    assert body["usage"] == [{"seat_key": "pooled", "used": 0, "allowed": 2, "over_by": 0}]
    assert all(u["seats"] == [] for u in body["users"])
