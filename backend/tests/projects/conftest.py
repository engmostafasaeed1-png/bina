"""Fixtures for project tests: reuse the document fixtures, plus project cleanup and seeding."""

import uuid
from collections.abc import AsyncIterator

import httpx
import pytest_asyncio
from httpx import ASGITransport
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.main import create_app
from tests.documents.conftest import oidc_patched, store, tenants

__all__ = ["client", "oidc_patched", "project_tenants", "store", "tenants"]


@pytest_asyncio.fixture
async def project_tenants(
    tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> AsyncIterator[list[uuid.UUID]]:
    """Two fresh tenant ids; their projects (and contracts, links) are removed afterwards."""
    yield tenants
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("delete from projects where tenant_id = any(:ids)"), {"ids": tenants}
        )


@pytest_asyncio.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    app = create_app()
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


async def insert_document(
    owner_engine: AsyncEngine, tenant: uuid.UUID, title: str = "GC", pages: int = 12
) -> uuid.UUID:
    doc_id = uuid.uuid4()
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "insert into documents (id, tenant_id, title, kind, storage_key, sha256, "
                "size_bytes, page_count, has_text_layer, uploaded_by) values "
                "(:id, :t, :title, 'contract', 'k', :sha, 1, :pages, true, 'u')"
            ),
            {
                "id": doc_id,
                "t": tenant,
                "title": title,
                "sha": uuid.uuid4().hex * 2,
                "pages": pages,
            },
        )
    return doc_id
