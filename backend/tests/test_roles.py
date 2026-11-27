"""Role enforcement on the API routes: real tokens through the real auth dependency."""

import uuid
from collections.abc import AsyncIterator
from itertools import combinations

import httpx
import pytest
import pytest_asyncio
from httpx import ASGITransport
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.auth import CurrentUser
from app.db import tenant_session
from app.documents.router import get_object_store
from app.documents.storage import ObjectStore
from app.main import create_app
from app.overview import api as overview_api
from app.roles import CAN_READ, CAN_UPLOAD, COST_ROLES, holds_any, sees_cost
from tests.documents.conftest import oidc_patched, store, tenants
from tests.documents.test_intake import blank_pdf
from tests.jwt_helpers import make_token

pytestmark = pytest.mark.usefixtures("oidc_patched")

__all__ = ["oidc_patched", "store", "tenants"]

FORBIDDEN = {"detail": "You don't have permission to do this.", "code": "forbidden"}


def auth(tenant: uuid.UUID, *roles: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {make_token(tenant, list(roles))}"}


@pytest_asyncio.fixture
async def client(store: ObjectStore) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app()
    app.dependency_overrides[get_object_store] = lambda: store
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


async def upload(client: httpx.AsyncClient, tenant: uuid.UUID, *roles: str) -> httpx.Response:
    return await client.post(
        "/documents",
        headers=auth(tenant, *roles),
        data={"title": "T", "kind": "contract"},
        files={"file": ("c.pdf", blank_pdf(1), "application/pdf")},
    )


def test_role_constants() -> None:
    assert CAN_UPLOAD == ("contracts_manager", "project_user")
    assert CAN_READ == ("contracts_manager", "project_user", "viewer")
    assert COST_ROLES == ("contracts_manager", "project_user")


FOUR_ROLES = ("admin", "contracts_manager", "project_user", "viewer")


def test_cost_readers_are_exactly_the_readers_who_see_cost() -> None:
    """For every combination of the four roles: the cost routes' role check passes exactly when
    the user may read at all and ``sees_cost`` holds. (A user with none of the four roles
    fails both checks; ``sees_cost`` alone says True for them, but they read nothing.)"""
    for size in range(len(FOUR_ROLES) + 1):
        for combo in combinations(FOUR_ROLES, size):
            roles = frozenset(combo)
            user = CurrentUser(user_id="u", tenant_id=uuid.uuid4(), email="u@x", roles=roles)
            reads = holds_any(roles, CAN_READ)
            assert holds_any(roles, COST_ROLES) == (reads and sees_cost(user)), combo
            if reads:
                assert holds_any(roles, COST_ROLES) == sees_cost(user), combo
    only_viewer = CurrentUser(
        user_id="u", tenant_id=uuid.uuid4(), email="u@x", roles=frozenset({"viewer"})
    )
    assert sees_cost(only_viewer) is False


def test_one_definition_of_the_cost_helpers() -> None:
    from app.pmo.earned_value import without_cost

    assert vars(overview_api)["sees_cost"] is sees_cost
    assert vars(overview_api)["without_cost"] is without_cost
    assert not hasattr(overview_api, "_without_cost")


async def test_admin_passes_every_check(
    client: httpx.AsyncClient, tenants: list[uuid.UUID]
) -> None:
    tenant = tenants[0]
    assert (await upload(client, tenant, "admin")).status_code == 201
    assert (await client.get("/documents", headers=auth(tenant, "admin"))).status_code == 200


async def test_viewer_cannot_upload(client: httpx.AsyncClient, tenants: list[uuid.UUID]) -> None:
    response = await upload(client, tenants[0], "viewer")
    assert response.status_code == 403
    assert response.json() == FORBIDDEN


async def test_viewer_can_read(client: httpx.AsyncClient, tenants: list[uuid.UUID]) -> None:
    response = await client.get("/documents", headers=auth(tenants[0], "viewer"))
    assert response.status_code == 200


async def test_project_user_can_upload(client: httpx.AsyncClient, tenants: list[uuid.UUID]) -> None:
    assert (await upload(client, tenants[0], "project_user")).status_code == 201


async def test_user_without_any_bina_role_gets_403_on_read(
    client: httpx.AsyncClient, tenants: list[uuid.UUID]
) -> None:
    response = await client.get("/documents", headers=auth(tenants[0], "offline_access"))
    assert response.status_code == 403
    assert response.json() == FORBIDDEN


async def test_forbidden_is_audited(
    client: httpx.AsyncClient, tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = tenants[0]
    assert (await upload(client, tenant, "viewer")).status_code == 403
    async with tenant_session(tenant) as session:
        rows = (await session.execute(text("select * from audit_events"))).mappings().all()
    assert len(rows) == 1
    assert rows[0]["action"] == "permission.denied"
    assert rows[0]["outcome"] == "refused"
    assert rows[0]["target_type"] == "route"
    assert rows[0]["target_id"] == "/documents"
