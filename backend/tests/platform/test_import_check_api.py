"""Platform console API: the import check (a mapping profile against an uploaded file, nothing
stored) and the read-only company list."""

import csv
import io
import tempfile
import uuid
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app import auth
from app.config import get_settings
from app.directory import DirectoryUnavailableError, DirectoryUser, FakeDirectory, get_directory
from app.main import create_app
from app.platform import import_check_api
from evals.pmo.synth import erp_export, erp_rows
from tests.jwt_helpers import AUDIENCE, ISSUER, JWKS, make_token

pytestmark = pytest.mark.usefixtures("app_engine_reset", "oidc")

PROFILE = "sap_cji3_actuals"
# Every table an import upload writes to; the check must leave all of them as they were.
STORED_TABLES = ("pmo_imports", "pmo_import_files", "documents", "audit_events", "platform_events")


@pytest.fixture
def oidc(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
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


@pytest_asyncio.fixture
async def client() -> AsyncIterator[AsyncClient]:
    app = create_app()
    app.state.directory = FakeDirectory({})
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        c.app = app  # type: ignore[attr-defined]
        yield c


def headers(*roles: str, tenant: uuid.UUID | None = None) -> dict[str, str]:
    token = make_token(tenant or uuid.uuid4(), list(roles), email="owner@platform.test")
    return {"Authorization": f"Bearer {token}"}


OWNER = ("platform_owner",)


def _bad_amount_csv(rows: int, bad: int) -> bytes:
    lines = list(
        csv.reader(io.StringIO(erp_export(PROFILE, erp_rows(PROFILE, rows), xlsx=False).decode()))
    )
    at = lines[0].index("Value in Obj. Crcy")
    for line in lines[1 : bad + 1]:
        line[at] = "twelve"
    out = io.StringIO()
    csv.writer(out).writerows(lines)
    return out.getvalue().encode("utf-8")


async def _check(
    client: AsyncClient,
    content: bytes,
    filename: str = "cji3.csv",
    profile_key: str = PROFILE,
    roles: tuple[str, ...] = OWNER,
) -> Any:
    return await client.post(
        "/platform/import-check",
        files={"file": (filename, content, "application/octet-stream")},
        data={"profile_key": profile_key},
        headers=headers(*roles),
    )


async def _counts(owner_engine: AsyncEngine) -> dict[str, int]:
    async with owner_engine.connect() as conn:
        return {
            t: int(await conn.scalar(text(f"select count(*) from {t}")) or 0) for t in STORED_TABLES
        }


async def test_import_check_stores_nothing(
    client: AsyncClient,
    owner_engine: AsyncEngine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))  # where the upload is spooled
    before = await _counts(owner_engine)

    r = await _check(client, _bad_amount_csv(60, 50))

    assert r.status_code == 200, r.text
    assert await _counts(owner_engine) == before
    assert list(tmp_path.iterdir()) == []  # the temporary copy is gone


async def test_import_check_result_shape(client: AsyncClient) -> None:
    r = await _check(client, _bad_amount_csv(60, 50))

    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) >= {"header_row", "mapping", "missing_required", "skips"}
    assert body["header_row"] == 1
    assert body["mapping"]["document_number"] == "Document Number"
    assert body["missing_required"] == []
    assert (body["rows_read"], body["rows_skipped"]) == (60, 50)
    assert len(body["skips"]) == 20  # the first 20 only
    assert body["skips"][0]["row"] == 2
    assert {s["reason"] for s in body["skips"]} == {"bad_amount"}


async def test_import_check_xlsx_under_title_rows_and_missing_required(client: AsyncClient) -> None:
    xlsx = erp_export(PROFILE, erp_rows(PROFILE, 5), xlsx=True, title_rows=3)
    r = await _check(client, xlsx, filename="cji3.xlsx")
    assert r.status_code == 200, r.text
    assert (r.json()["header_row"], r.json()["rows_skipped"]) == (4, 0)

    r = await _check(client, b"Document Number,Vendor\n4900000001,Al Noor\n")
    assert r.status_code == 200, r.text
    body = r.json()
    assert "posting_date" in body["missing_required"]
    assert body["mapping"]["posting_date"] is None
    assert body["skips"] == [] and body["rows_read"] == 0  # rows are not checked


async def test_import_check_refusals(client: AsyncClient) -> None:
    r = await _check(client, b"a,b\n1,2\n", profile_key="no_such_profile")
    assert (r.status_code, r.json()["code"]) == (422, "invalid_option")
    assert "profile_key" in r.json()["detail"]

    r = await _check(client, b"%PDF-1.7 not a table", filename="x.pdf")
    assert (r.status_code, r.json()["code"]) == (415, "wrong_file_type")

    sent = await raw_post(headers(*OWNER), declared=10**10)
    assert sent[0]["status"] == 413


async def raw_post(auth_headers: dict[str, str], declared: int = 1000) -> list[Any]:
    """POST through the ASGI app with a receive() that fails the test if the body is read."""
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "path": "/platform/import-check",
        "raw_path": b"/platform/import-check",
        "query_string": b"",
        "root_path": "",
        "scheme": "http",
        "headers": [
            (b"content-type", b"multipart/form-data; boundary=b"),
            (b"content-length", str(declared).encode()),
            *((k.lower().encode(), v.encode()) for k, v in auth_headers.items()),
        ],
        "server": ("test", 80),
        "client": ("test", 1),
    }
    sent: list[Any] = []

    async def receive() -> dict[str, Any]:
        raise AssertionError("the request body was read")

    async def send(message: Any) -> None:
        sent.append(message)

    await create_app()(scope, receive, send)
    return sent


async def test_import_check_needs_platform_owner(client: AsyncClient) -> None:
    for role in ("admin", "viewer"):
        assert (await raw_post(headers(role)))[0]["status"] == 403, role  # body never read
    assert (await raw_post({}))[0]["status"] == 401
    company_roles: list[tuple[str, ...]] = [("admin",), ("admin", "contracts_manager"), ("viewer",)]
    for roles in company_roles:
        r = await _check(client, b"a,b\n1,2\n", roles=roles)
        assert (r.status_code, r.json()["code"]) == (403, "forbidden"), roles
        r = await client.get("/platform/import-check/profiles", headers=headers(*roles))
        assert r.status_code == 403, roles
    r = await client.post(
        "/platform/import-check", files={"file": ("x.csv", b"a\n")}, data={"profile_key": PROFILE}
    )
    assert r.status_code == 401


async def test_import_check_profiles(client: AsyncClient) -> None:
    r = await client.get("/platform/import-check/profiles", headers=headers(*OWNER))
    assert r.status_code == 200
    found = {p["key"]: p for p in r.json()}
    assert set(found[PROFILE]) == {"key", "system", "record", "status", "source_report"}


# --- companies -----------------------------------------------------------------------------


@pytest_asyncio.fixture
async def companies(owner_engine: AsyncEngine) -> AsyncIterator[list[uuid.UUID]]:
    """Two company rows, one of them set as the Platform tenant for the test."""
    ids = [uuid.uuid4(), uuid.uuid4()]
    async with owner_engine.begin() as conn:
        before = (
            await conn.execute(
                text("select platform_tenant_id, demo_tenant_id from platform_settings")
            )
        ).one()
        for n, tenant in enumerate(ids):
            await conn.execute(
                text("insert into tenants (id, name, country) values (:id, :n, 'SA')"),
                {"id": tenant, "n": f"Console test {n} {tenant}"},
            )
        await conn.execute(
            text("update platform_settings set platform_tenant_id = :p"), {"p": ids[0]}
        )
    yield ids
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update platform_settings set platform_tenant_id = :p, demo_tenant_id = :d"),
            {"p": before.platform_tenant_id, "d": before.demo_tenant_id},
        )
        await conn.execute(text("delete from tenants where id = any(:ids)"), {"ids": ids})


async def test_companies_list_is_read_only_and_owner_only(
    client: AsyncClient, companies: list[uuid.UUID]
) -> None:
    platform, company = companies
    user = DirectoryUser(user_id="u1", name="A", email="a@x.test", roles=frozenset({"admin"}))
    client.app.dependency_overrides[get_directory] = lambda: FakeDirectory(  # type: ignore[attr-defined]
        {company: [user, user]}
    )
    r = await client.get("/platform/companies", headers=headers(*OWNER))
    assert r.status_code == 200, r.text
    rows = {row["tenant_id"]: row for row in r.json()}
    assert rows[str(company)] == {
        "name": f"Console test 1 {company}",
        "tenant_id": str(company),
        "users": 2,
        "projects": 0,
        "licence_ends_on": None,
        "label": "",
    }
    assert rows[str(platform)]["label"] == "platform"

    for roles in (("admin",), ("viewer",)):
        r = await client.get("/platform/companies", headers=headers(*roles))
        assert (r.status_code, r.json()["code"]) == (403, "forbidden")
    r = await client.post("/platform/companies", headers=headers(*OWNER), json={})
    assert r.status_code == 405  # nothing to create or change from the web


async def test_companies_list_without_directory(
    client: AsyncClient, companies: list[uuid.UUID]
) -> None:
    class Down:
        async def users(self, tenant_id: uuid.UUID) -> list[DirectoryUser]:
            raise DirectoryUnavailableError("down")

    client.app.dependency_overrides[get_directory] = lambda: Down()  # type: ignore[attr-defined]
    r = await client.get("/platform/companies", headers=headers(*OWNER))
    assert r.status_code == 200
    assert next(x for x in r.json() if x["tenant_id"] == str(companies[1]))["users"] is None


def test_module_has_no_object_store_dependency() -> None:
    """The check never touches object storage: nothing in the module refers to it."""
    source = Path(import_check_api.__file__).read_text(encoding="utf-8")
    assert "ObjectStore" not in source and "get_object_store" not in source
