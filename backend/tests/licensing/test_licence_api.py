"""The licence API: admin-only upload and status, tenant isolation."""

import uuid
from collections.abc import AsyncIterator, MutableMapping
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest
import pytest_asyncio
from httpx import ASGITransport
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.licensing import state
from app.main import create_app
from tests.jwt_helpers import make_token
from tests.licensing.conftest import issue_text

pytestmark = pytest.mark.usefixtures("oidc_patched", "lic_tenants")

NOW = datetime(2026, 6, 1, 9, tzinfo=ZoneInfo("Asia/Riyadh"))


@pytest.fixture(autouse=True)
def fixed_now(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(state, "now", lambda: NOW)


@pytest_asyncio.fixture
async def client(lic_tenants: list[uuid.UUID]) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app()
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


def auth(tenant: uuid.UUID, *roles: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {make_token(tenant, list(roles), sub='admin-1')}"}


def upload(client: httpx.AsyncClient, tenant: uuid.UUID, file_text: str, *roles: str) -> Any:
    return client.post(
        "/licence",
        headers=auth(tenant, *(roles or ("admin",))),
        files={"file": ("acme.bina-licence", file_text.encode(), "text/plain")},
    )


async def test_upload_then_read_status(
    client: httpx.AsyncClient, lic_tenants: list[uuid.UUID]
) -> None:
    tenant = lic_tenants[0]
    r = await upload(
        client, tenant, issue_text(tenant_id=tenant, modules=["notices_claims", "bogus"])
    )

    assert r.status_code == 201
    body = r.json()
    assert body["licence_id"] == "LIC-2026-001"
    assert (body["customer_name"], body["edition"], body["seat_mode"]) == (
        "Acme Contracting",
        "saas",
        "pooled",
    )
    assert (body["modules"], body["seats"]) == (["notices_claims"], 5)
    assert (body["starts_on"], body["ends_on"], body["grace_days"]) == (
        "2026-01-01",
        "2026-12-31",
        30,
    )
    assert body["warnings"] == ["Unknown module 'bogus' ignored"]
    assert body["accepted_at"]

    status = (await client.get("/licence", headers=auth(tenant, "admin"))).json()
    assert (status["status"], status["days_left"], status["grace_ends_on"]) == (
        "active",
        213,
        "2027-01-30",
    )
    assert status["dev_licence"] is True
    assert status["current"]["licence_id"] == "LIC-2026-001"
    assert (status["pending"], status["history"]) == ([], [])


async def test_status_without_a_licence(
    client: httpx.AsyncClient, lic_tenants: list[uuid.UUID]
) -> None:
    r = await client.get("/licence", headers=auth(lic_tenants[0], "admin"))

    assert r.status_code == 200
    assert r.json() == {
        "status": "none",
        "days_left": None,
        "grace_ends_on": None,
        "current": None,
        "pending": [],
        "history": [],
        "dev_licence": False,
    }


async def test_pending_and_history_lists(
    client: httpx.AsyncClient, lic_tenants: list[uuid.UUID]
) -> None:
    tenant = lic_tenants[0]
    first = {"licence_id": "L-1", "ends_on": "2026-03-31", "starts_on": "2026-01-01"}
    second = {
        "licence_id": "L-2",
        "starts_on": "2026-04-01",
        "ends_on": "2027-03-31",
        "issued_at": "2026-02-01T00:00:00+00:00",
    }
    third = {
        "licence_id": "L-3",
        "starts_on": "2027-04-01",
        "ends_on": "2028-03-31",
        "issued_at": "2026-05-01T00:00:00+00:00",
        "seat_mode": "per_module",
        "seats": None,
        "modules": {"notices_claims": 2},
    }
    for fields in (first, second, third):
        assert (
            await upload(client, tenant, issue_text(tenant_id=tenant, **fields))
        ).status_code == 201

    status = (await client.get("/licence", headers=auth(tenant, "admin"))).json()

    assert status["current"]["licence_id"] == "L-2"
    assert [p["licence_id"] for p in status["pending"]] == ["L-3"]
    assert status["pending"][0]["seats"] == {"notices_claims": 2}
    assert [h["licence_id"] for h in status["history"]] == ["L-1"]


async def test_refusal_is_422_with_code_and_audited(
    client: httpx.AsyncClient, lic_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    mine, other = lic_tenants
    r = await upload(client, mine, issue_text(tenant_id=other))

    assert r.status_code == 422
    assert r.json()["code"] == "wrong_tenant"
    assert r.json()["detail"]
    r = await upload(client, mine, "not a licence")
    assert (r.status_code, r.json()["code"]) == (422, "not_a_licence")
    async with owner_engine.connect() as conn:
        rows = list(
            await conn.execute(
                text(
                    "select action, outcome from audit_events "
                    "where tenant_id = :t and action like 'licence.%' order by id"
                ),
                {"t": mine},
            )
        )
    assert [tuple(row) for row in rows] == [("licence.refused", "refused")] * 2


async def refusals(owner_engine: AsyncEngine, tenant: uuid.UUID) -> list[Any]:
    async with owner_engine.connect() as conn:
        return [
            tuple(row)
            for row in await conn.execute(
                text(
                    "select outcome, data from audit_events "
                    "where tenant_id = :t and action = 'licence.refused' order by id"
                ),
                {"t": tenant},
            )
        ]


async def test_slightly_oversize_file_refused_422_and_audited(
    client: httpx.AsyncClient, lic_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    r = await upload(client, lic_tenants[0], "x" * (64 * 1024 + 1))

    assert (r.status_code, r.json()["code"]) == (422, "not_a_licence")
    assert await refusals(owner_engine, lic_tenants[0]) == [("refused", {"code": "not_a_licence"})]


async def test_declared_oversize_upload_413_and_audited(
    client: httpx.AsyncClient, lic_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = lic_tenants[0]
    r = await upload(client, tenant, "x" * (200 * 1024))

    assert (r.status_code, r.json()["code"]) == (413, "too_large")
    assert await refusals(owner_engine, tenant) == [("refused", {"code": "too_large"})]


async def test_upload_without_content_length_411_and_audited(
    client: httpx.AsyncClient, lic_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = lic_tenants[0]

    async def body() -> AsyncIterator[bytes]:
        yield b"x"

    r = await client.post(
        "/licence",
        headers={**auth(tenant, "admin"), "Content-Type": "multipart/form-data; boundary=b"},
        content=body(),
    )

    assert (r.status_code, r.json()["code"]) == (411, "length_required")
    assert await refusals(owner_engine, tenant) == [("refused", {"code": "length_required"})]


async def test_oversize_upload_by_non_admin_is_not_audited_as_a_licence_refusal(
    client: httpx.AsyncClient, lic_tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    r = await upload(client, lic_tenants[0], "x" * (200 * 1024), "viewer")

    assert r.status_code == 403
    assert await refusals(owner_engine, lic_tenants[0]) == []


async def test_only_admin_uploads_and_reads(
    client: httpx.AsyncClient, lic_tenants: list[uuid.UUID]
) -> None:
    tenant = lic_tenants[0]
    for role in ("contracts_manager", "project_user", "viewer"):
        r = await upload(client, tenant, issue_text(tenant_id=tenant), role)
        assert (r.status_code, r.json()["code"]) == (403, "forbidden"), role
        r = await client.get("/licence", headers=auth(tenant, role))
        assert (r.status_code, r.json()["code"]) == (403, "forbidden"), role

    status = (await client.get("/licence", headers=auth(tenant, "admin"))).json()
    assert status["status"] == "none"  # nothing was stored


async def test_tenant_b_cannot_see_tenant_a_licence(
    client: httpx.AsyncClient, lic_tenants: list[uuid.UUID]
) -> None:
    a, b = lic_tenants
    assert (await upload(client, a, issue_text(tenant_id=a))).status_code == 201

    seen_by_b = (await client.get("/licence", headers=auth(b, "admin"))).json()

    assert (seen_by_b["status"], seen_by_b["current"], seen_by_b["history"]) == ("none", None, [])
    seen_by_a = (await client.get("/licence", headers=auth(a, "admin"))).json()
    assert seen_by_a["current"]["licence_id"] == "LIC-2026-001"


async def test_requires_sign_in(client: httpx.AsyncClient) -> None:
    assert (await client.get("/licence")).status_code == 401
    r = await client.post("/licence", files={"file": ("x", b"x", "text/plain")})
    assert r.status_code == 401


@pytest.mark.parametrize("role", ["viewer", "admin"])
@pytest.mark.parametrize("declared", [str(200 * 1024), None])
async def test_oversize_or_unsized_body_is_never_read(
    lic_tenants: list[uuid.UUID], role: str, declared: str | None
) -> None:
    """Even a signed-in non-admin cannot make the server spool a body it will refuse."""
    app = create_app()
    headers = [
        (b"authorization", auth(lic_tenants[0], role)["Authorization"].encode()),
        (b"content-type", b"multipart/form-data; boundary=b"),
    ]
    if declared is not None:
        headers.append((b"content-length", declared.encode()))
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "path": "/licence",
        "raw_path": b"/licence",
        "query_string": b"",
        "root_path": "",
        "scheme": "http",
        "headers": headers,
        "server": ("test", 80),
        "client": ("test", 1),
    }
    sent: list[MutableMapping[str, Any]] = []

    async def receive() -> dict[str, Any]:
        raise AssertionError("the request body was read")

    async def send(message: MutableMapping[str, Any]) -> None:
        sent.append(message)

    await app(scope, receive, send)

    assert sent[0]["status"] == (403 if role == "viewer" else 413 if declared else 411)
