"""Document API tests: real tokens through the real auth dependency, Postgres and S3."""

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio
from fastapi import Request
from httpx import ASGITransport
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.db import tenant_session
from app.documents.router import get_object_store
from app.documents.storage import ObjectStore
from app.main import create_app
from tests.documents.test_intake import (
    MSG_DUPLICATE,
    MSG_NOT_PDF,
    MSG_TOO_LARGE,
    MSG_TOO_MANY_PAGES,
    assert_nothing_written,
    blank_pdf,
)
from tests.jwt_helpers import make_token

pytestmark = pytest.mark.usefixtures("oidc_patched")

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
CONTRACT = FIXTURES / "contract_en.pdf"


def auth(tenant: uuid.UUID) -> dict[str, str]:
    return {"Authorization": f"Bearer {make_token(tenant, ['contracts_manager'])}"}


@pytest_asyncio.fixture
async def client(store: ObjectStore) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app()
    app.dependency_overrides[get_object_store] = lambda: store
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


async def upload(
    client: httpx.AsyncClient,
    tenant: uuid.UUID,
    data: bytes,
    *,
    title: str = "Main contract",
    kind: str = "contract",
    filename: str = "contract.pdf",
) -> httpx.Response:
    return await client.post(
        "/documents",
        headers=auth(tenant),
        data={"title": title, "kind": kind},
        files={"file": (filename, data, "application/pdf")},
    )


async def test_upload_returns_201_with_summary(
    client: httpx.AsyncClient, tenants: list[uuid.UUID]
) -> None:
    # The .png filename shows intake goes by content, not by name.
    response = await upload(client, tenants[0], CONTRACT.read_bytes(), filename="scan.png")

    assert response.status_code == 201
    body = response.json()
    assert set(body) == {"id", "title", "kind", "page_count", "has_text_layer"}
    assert body["title"] == "Main contract"
    assert body["kind"] == "contract"
    assert body["page_count"] == 3
    assert body["has_text_layer"] is True
    uuid.UUID(body["id"])


async def test_list_returns_newest_first_and_only_own_tenant(
    client: httpx.AsyncClient, tenants: list[uuid.UUID]
) -> None:
    a, b = tenants
    first = (await upload(client, a, CONTRACT.read_bytes(), title="First")).json()
    second = (await upload(client, a, blank_pdf(1), title="Second")).json()
    await upload(client, b, blank_pdf(2), title="Other tenant")

    response = await client.get("/documents", headers=auth(a))

    assert response.status_code == 200
    assert [d["id"] for d in response.json()] == [second["id"], first["id"]]


async def test_list_includes_uploaded_at(
    client: httpx.AsyncClient, tenants: list[uuid.UUID]
) -> None:
    created = (await upload(client, tenants[0], blank_pdf(1), title="Dated")).json()

    rows = (await client.get("/documents", headers=auth(tenants[0]))).json()

    row = next(d for d in rows if d["id"] == created["id"])
    assert datetime.fromisoformat(row["uploaded_at"]).tzinfo is not None


async def test_get_document(client: httpx.AsyncClient, tenants: list[uuid.UUID]) -> None:
    created = (await upload(client, tenants[0], CONTRACT.read_bytes())).json()

    response = await client.get(f"/documents/{created['id']}", headers=auth(tenants[0]))

    assert response.status_code == 200
    assert response.json()["id"] == created["id"]
    assert response.json()["title"] == "Main contract"


async def test_get_other_tenants_document_returns_404(
    client: httpx.AsyncClient, tenants: list[uuid.UUID]
) -> None:
    a, b = tenants
    created = (await upload(client, a, CONTRACT.read_bytes())).json()

    cross = await client.get(f"/documents/{created['id']}", headers=auth(b))
    missing = await client.get(f"/documents/{uuid.uuid4()}", headers=auth(b))

    assert cross.status_code == 404
    assert missing.status_code == 404
    assert cross.json() == missing.json()  # existence is not leaked


async def test_duplicate_upload_returns_409_with_existing_id(
    client: httpx.AsyncClient, tenants: list[uuid.UUID]
) -> None:
    first = (await upload(client, tenants[0], CONTRACT.read_bytes())).json()

    response = await upload(client, tenants[0], CONTRACT.read_bytes(), title="Again")

    assert response.status_code == 409
    assert response.json()["id"] == first["id"]
    assert response.json()["detail"] == MSG_DUPLICATE


async def test_not_a_pdf_returns_422_and_writes_nothing(
    client: httpx.AsyncClient,
    tenants: list[uuid.UUID],
    store: ObjectStore,
    owner_engine: AsyncEngine,
) -> None:
    response = await upload(client, tenants[0], (FIXTURES / "not_a_pdf.pdf").read_bytes())

    assert response.status_code == 422
    assert response.json()["detail"] == MSG_NOT_PDF
    await assert_nothing_written(owner_engine, store, tenants[0])


async def test_too_many_pages_returns_422(
    client: httpx.AsyncClient, tenants: list[uuid.UUID]
) -> None:
    response = await upload(client, tenants[0], blank_pdf(601))

    assert response.status_code == 422
    assert response.json()["detail"] == MSG_TOO_MANY_PAGES


async def test_too_large_returns_413_and_writes_nothing(
    client: httpx.AsyncClient,
    tenants: list[uuid.UUID],
    store: ObjectStore,
    owner_engine: AsyncEngine,
) -> None:
    data = b"%PDF-1.7\n" + b"\0" * (32 * 1024 * 1024)

    response = await upload(client, tenants[0], data)

    assert response.status_code == 413
    assert response.json()["detail"] == MSG_TOO_LARGE
    await assert_nothing_written(owner_engine, store, tenants[0])


async def test_unknown_kind_is_rejected(
    client: httpx.AsyncClient, tenants: list[uuid.UUID]
) -> None:
    response = await upload(client, tenants[0], CONTRACT.read_bytes(), kind="invoice")

    assert response.status_code == 422


async def test_requires_authentication(client: httpx.AsyncClient) -> None:
    assert (await client.get("/documents")).status_code == 401


@pytest.fixture
def form_parses(monkeypatch: pytest.MonkeyPatch) -> list[bool]:
    """Records every multipart parse, to prove a request was rejected before it."""
    calls: list[bool] = []
    real = Request.form

    def spy(self: Request, *args: Any, **kwargs: Any) -> Any:
        calls.append(True)
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Request, "form", spy)
    return calls


@pytest.mark.parametrize(
    "headers", [{}, {"Authorization": "Basic abc"}, {"Authorization": "Bearer"}]
)
async def test_upload_without_bearer_token_is_rejected_before_parsing(
    client: httpx.AsyncClient, form_parses: list[bool], headers: dict[str, str]
) -> None:
    response = await client.post(
        "/documents",
        headers=headers,
        data={"title": "x", "kind": "contract"},
        files={"file": ("a.pdf", b"%PDF-1.7", "application/pdf")},
    )

    assert response.status_code == 401
    assert response.json() == {"detail": "Sign in to continue."}
    assert response.headers["www-authenticate"] == "Bearer"
    assert form_parses == []


async def test_upload_without_content_length_is_411_before_parsing(
    client: httpx.AsyncClient, tenants: list[uuid.UUID], form_parses: list[bool]
) -> None:
    async def chunked() -> AsyncIterator[bytes]:  # a streamed body has no Content-Length
        yield b'--b\r\nContent-Disposition: form-data; name="title"\r\n\r\nx\r\n--b--\r\n'

    response = await client.post(
        "/documents",
        headers={**auth(tenants[0]), "Content-Type": "multipart/form-data; boundary=b"},
        content=chunked(),
    )

    assert response.status_code == 411
    assert response.json() == {"detail": "Send the request with a Content-Length header."}
    assert form_parses == []


async def test_valid_upload_still_parses_the_form(
    client: httpx.AsyncClient, tenants: list[uuid.UUID], form_parses: list[bool]
) -> None:
    response = await upload(client, tenants[0], CONTRACT.read_bytes())

    assert response.status_code == 201
    assert form_parses == [True]


async def test_oversized_content_length_is_rejected_before_parsing(
    client: httpx.AsyncClient,
    tenants: list[uuid.UUID],
    store: ObjectStore,
    owner_engine: AsyncEngine,
) -> None:
    # Declared 1 GB, tiny actual body: the declared size alone must be rejected.
    response = await client.post(
        "/documents",
        headers={**auth(tenants[0]), "Content-Length": str(1024**3)},
        data={"title": "x", "kind": "contract"},
        files={"file": ("a.pdf", b"%PDF-1.7", "application/pdf")},
    )

    assert response.status_code == 413
    assert response.json()["detail"] == MSG_TOO_LARGE
    assert response.json()["code"] == "too_large"
    await assert_nothing_written(owner_engine, store, tenants[0])


class CommitBroke(Exception):
    pass


async def test_commit_failure_deletes_the_stored_object(
    client: httpx.AsyncClient,
    tenants: list[uuid.UUID],
    store: ObjectStore,
    owner_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real = tenant_session

    @asynccontextmanager
    async def commit_fails(tenant_id: uuid.UUID) -> AsyncIterator[AsyncSession]:
        async with real(tenant_id) as session:
            yield session
            raise CommitBroke  # inside the transaction block: rolls back like a failed commit

    monkeypatch.setattr("app.documents.router.tenant_session", commit_fails)

    with pytest.raises(CommitBroke):
        await upload(client, tenants[0], CONTRACT.read_bytes())

    await assert_nothing_written(owner_engine, store, tenants[0])
