"""GET /me/entitlements: what the signed-in user's menu and buttons are built from."""

import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
import pytest_asyncio
from httpx import ASGITransport
from sqlalchemy import text

from app.db import tenant_session
from app.main import create_app
from tests.jwt_helpers import make_token
from tests.licensing.conftest import accept

pytestmark = pytest.mark.usefixtures("oidc_patched", "lic_tenants", "fixed_now")

KEYS = [
    "notices_claims",
    "tender_analysis",
    "contract_risk",
    "quote_levelling",
    "pmo",
    "offplan_escrow",
    "price_escalation",
]


@pytest_asyncio.fixture
async def client(lic_tenants: list[uuid.UUID]) -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(
        transport=ASGITransport(app=create_app()), base_url="http://test"
    ) as c:
        yield c


def auth(tenant: uuid.UUID, sub: str, *roles: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {make_token(tenant, list(roles), sub=sub)}"}


async def seat(tenant: uuid.UUID, user_id: str, key: str) -> None:
    async with tenant_session(tenant) as session:
        await session.execute(
            text(
                "insert into licence_seats (tenant_id, user_id, seat_key, assigned_by) "
                "values (:t, :u, :k, 'admin-1')"
            ),
            {"t": tenant, "u": user_id, "k": key},
        )


def module(body: dict[str, Any], key: str) -> dict[str, Any]:
    return next(m for m in body["modules"] if m["key"] == key)


async def me(client: httpx.AsyncClient, tenant: uuid.UUID, sub: str, role: str) -> dict[str, Any]:
    r = await client.get("/me/entitlements", headers=auth(tenant, sub, role))
    assert r.status_code == 200
    body: dict[str, Any] = r.json()
    return body


async def test_me_entitlements_shapes(
    client: httpx.AsyncClient, lic_tenants: list[uuid.UUID]
) -> None:
    tenant = lic_tenants[0]
    await accept(tenant, modules=["notices_claims", "pmo"], seats=2, ends_on="2026-06-11")

    admin = await me(client, tenant, "a1", "admin")

    assert admin["status"] == "active"
    assert (admin["days_left"], admin["ends_on"], admin["grace_ends_on"]) == (
        10,
        "2026-06-11",
        "2026-07-11",
    )
    assert (admin["read_only"], admin["seat_mode"], admin["is_admin"], admin["dev_licence"]) == (
        False,
        "pooled",
        True,
        True,
    )
    assert [m["key"] for m in admin["modules"]] == KEYS
    # An admin without a seat needs one; a module the licence lacks never does.
    assert module(admin, "notices_claims") == {
        "key": "notices_claims",
        "licensed": True,
        "readable": True,
        "seated": False,
        "needs_seat": True,
    }
    assert module(admin, "tender_analysis") == {
        "key": "tender_analysis",
        "licensed": False,
        "readable": False,
        "seated": False,
        "needs_seat": False,
    }

    viewer = await me(client, tenant, "v1", "viewer")
    assert viewer["is_admin"] is False
    assert module(viewer, "notices_claims")["needs_seat"] is False

    await seat(tenant, "a1", "pooled")
    seated = await me(client, tenant, "a1", "admin")
    assert (module(seated, "pmo")["seated"], module(seated, "pmo")["needs_seat"]) == (True, False)


async def test_per_module_seat_is_per_module(
    client: httpx.AsyncClient, lic_tenants: list[uuid.UUID]
) -> None:
    tenant = lic_tenants[0]
    await accept(
        tenant, seat_mode="per_module", modules={"notices_claims": 1, "pmo": 1}, seats=None
    )
    await seat(tenant, "p1", "pmo")

    body = await me(client, tenant, "p1", "project_user")

    assert body["seat_mode"] == "per_module"
    pmo, notices = module(body, "pmo"), module(body, "notices_claims")
    assert (pmo["seated"], pmo["needs_seat"]) == (True, False)
    assert (notices["seated"], notices["needs_seat"]) == (False, True)


async def test_dropped_notices_stay_readable_but_not_licensed(
    client: httpx.AsyncClient, lic_tenants: list[uuid.UUID]
) -> None:
    tenant = lic_tenants[0]
    await accept(tenant, modules=["notices_claims", "pmo"])
    await accept(tenant, licence_id="LIC-2", issued_at="2026-05-01T00:00:00+00:00", modules=["pmo"])

    body = await me(client, tenant, "a1", "admin")

    notices = module(body, "notices_claims")
    assert (notices["licensed"], notices["readable"], notices["needs_seat"]) == (False, True, False)
    assert module(body, "pmo")["licensed"] is True


async def test_no_licence_and_read_only(
    client: httpx.AsyncClient, lic_tenants: list[uuid.UUID]
) -> None:
    none = await me(client, lic_tenants[0], "a1", "admin")
    assert (none["status"], none["seat_mode"], none["days_left"], none["ends_on"]) == (
        "none",
        None,
        None,
        None,
    )
    assert not any(m["licensed"] or m["readable"] for m in none["modules"])

    expired = lic_tenants[1]
    await accept(expired, ends_on="2026-03-01", grace_days=0)
    body = await me(client, expired, "a1", "admin")
    assert (body["status"], body["read_only"]) == ("read_only", True)
    assert module(body, "notices_claims")["readable"] is True


async def test_sign_in_required(client: httpx.AsyncClient) -> None:
    assert (await client.get("/me/entitlements")).status_code == 401


async def test_platform_owner_flag_and_no_licence_needed(
    client: httpx.AsyncClient, lic_tenants: list[uuid.UUID]
) -> None:
    """The owner's Platform tenant has no licence: /me answers, and says it is the owner."""
    owner = await me(client, lic_tenants[0], "o1", "platform_owner")
    assert (owner["status"], owner["is_platform_owner"], owner["is_admin"]) == ("none", True, False)
    assert owner["sees_cost"] is False  # no company role
    admin = await me(client, lic_tenants[0], "a1", "admin")
    assert admin["is_platform_owner"] is False


async def test_sees_cost_false_only_for_a_viewer(
    client: httpx.AsyncClient, lic_tenants: list[uuid.UUID]
) -> None:
    tenant = lic_tenants[0]
    await accept(tenant, modules=["pmo"], seats=2, ends_on="2026-06-11")
    expected = {
        ("viewer",): False,
        ("admin",): True,
        ("contracts_manager",): True,
        ("project_user",): True,
        ("viewer", "project_user"): True,
        ("viewer", "contracts_manager"): True,
        ("viewer", "admin"): True,
        ("offline_access",): False,  # no company role
    }
    for roles, sees in expected.items():
        r = await client.get("/me/entitlements", headers=auth(tenant, "u1", *roles))
        assert r.status_code == 200
        assert r.json()["sees_cost"] is sees, roles
