"""Document intake against the Compose Postgres (migrated to head) and S3 store."""

import hashlib
import io
import uuid
from pathlib import Path

import pytest
from pypdf import PdfWriter
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import tenant_session
from app.documents import intake
from app.documents.intake import MAX_BYTES, IntakeError, ingest_pdf
from app.documents.storage import ObjectStore
from tests.documents.conftest import make_user

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"

MSG_NOT_PDF = "This file isn't a PDF. Upload a PDF document."
MSG_TOO_LARGE = "This file is over 32 MB. Split it into smaller PDFs."
MSG_TOO_MANY_PAGES = "This file has more than 600 pages. Split it into smaller PDFs."
MSG_DUPLICATE = "This document is already uploaded."


def blank_pdf(pages: int) -> bytes:
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=200, height=200)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


async def assert_nothing_written(
    owner_engine: AsyncEngine, store: ObjectStore, tenant: uuid.UUID
) -> None:
    async with owner_engine.connect() as conn:
        documents = (
            await conn.execute(
                text("select count(*) from documents where tenant_id = :t"), {"t": tenant}
            )
        ).scalar_one()
        audits = (
            await conn.execute(
                text("select count(*) from audit_events where tenant_id = :t"), {"t": tenant}
            )
        ).scalar_one()
    assert documents == 0
    assert audits == 0
    assert await store.keys(f"{tenant}/") == []


async def test_ingest_text_pdf_stores_object_and_row(
    tenants: list[uuid.UUID], store: ObjectStore
) -> None:
    tenant = tenants[0]
    user = make_user(tenant)
    data = (FIXTURES / "contract_en.pdf").read_bytes()

    async with tenant_session(tenant) as session:
        document = await ingest_pdf(session, store, user, "Main contract", "contract", data)

    assert document.page_count == 3
    assert document.has_text_layer is True
    assert document.storage_key == f"{tenant}/documents/{document.id}.pdf"
    assert document.sha256 == hashlib.sha256(data).hexdigest()
    assert document.size_bytes == len(data)
    assert document.uploaded_by == "user-1"
    assert await store.get(document.storage_key) == data

    async with tenant_session(tenant) as session:
        row = (await session.execute(text("select * from documents"))).mappings().one()
        event = (await session.execute(text("select * from audit_events"))).mappings().one()
    assert row["id"] == document.id
    assert row["title"] == "Main contract"
    assert row["kind"] == "contract"
    assert row["page_count"] == 3
    assert row["has_text_layer"] is True
    assert row["uploaded_at"] is not None
    assert event["action"] == "document.uploaded"
    assert event["target_type"] == "document"
    assert event["target_id"] == str(document.id)
    assert event["outcome"] == "ok"


async def test_ingest_scanned_pdf_flags_no_text_layer(
    tenants: list[uuid.UUID], store: ObjectStore
) -> None:
    tenant = tenants[0]
    data = (FIXTURES / "contract_ar_scanned.pdf").read_bytes()

    async with tenant_session(tenant) as session:
        document = await ingest_pdf(session, store, make_user(tenant), "Scan", "contract", data)

    assert document.page_count == 2
    assert document.has_text_layer is False


async def test_rejects_non_pdf_by_magic_bytes(
    tenants: list[uuid.UUID], store: ObjectStore, owner_engine: AsyncEngine
) -> None:
    tenant = tenants[0]
    png = (FIXTURES / "not_a_pdf.pdf").read_bytes()  # PNG bytes with a .pdf name

    with pytest.raises(IntakeError) as exc_info:
        async with tenant_session(tenant) as session:
            await ingest_pdf(session, store, make_user(tenant), "x.pdf", "other", png)

    assert exc_info.value.code == "not_pdf"
    assert exc_info.value.message == MSG_NOT_PDF
    await assert_nothing_written(owner_engine, store, tenant)


async def test_rejects_corrupt_pdf_with_valid_header(
    tenants: list[uuid.UUID], store: ObjectStore, owner_engine: AsyncEngine
) -> None:
    tenant = tenants[0]

    with pytest.raises(IntakeError) as exc_info:
        async with tenant_session(tenant) as session:
            await ingest_pdf(
                session, store, make_user(tenant), "bad", "other", b"%PDF-1.7\ngarbage\n"
            )

    assert exc_info.value.code == "not_pdf"
    await assert_nothing_written(owner_engine, store, tenant)


async def test_rejects_over_32mb_before_parsing(
    tenants: list[uuid.UUID],
    store: ObjectStore,
    owner_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant = tenants[0]
    assert MAX_BYTES == 32 * 1024 * 1024

    def explode(*args: object, **kwargs: object) -> None:
        raise AssertionError("PDF parser must not run on an oversized file")

    monkeypatch.setattr(intake, "PdfReader", explode)
    data = b"%PDF-1.7\n" + b"\0" * MAX_BYTES  # one header over the limit

    with pytest.raises(IntakeError) as exc_info:
        async with tenant_session(tenant) as session:
            await ingest_pdf(session, store, make_user(tenant), "huge", "contract", data)

    assert exc_info.value.code == "too_large"
    assert exc_info.value.message == MSG_TOO_LARGE
    await assert_nothing_written(owner_engine, store, tenant)


async def test_rejects_over_600_pages(
    tenants: list[uuid.UUID], store: ObjectStore, owner_engine: AsyncEngine
) -> None:
    tenant = tenants[0]

    with pytest.raises(IntakeError) as exc_info:
        async with tenant_session(tenant) as session:
            await ingest_pdf(session, store, make_user(tenant), "long", "tender", blank_pdf(601))

    assert exc_info.value.code == "too_many_pages"
    assert exc_info.value.message == MSG_TOO_MANY_PAGES
    await assert_nothing_written(owner_engine, store, tenant)


async def test_accepts_exactly_600_pages(tenants: list[uuid.UUID], store: ObjectStore) -> None:
    tenant = tenants[0]
    async with tenant_session(tenant) as session:
        document = await ingest_pdf(
            session, store, make_user(tenant), "limit", "tender", blank_pdf(600)
        )
    assert document.page_count == 600
    assert document.has_text_layer is False


async def test_duplicate_upload_raises_with_existing_id(
    tenants: list[uuid.UUID], store: ObjectStore
) -> None:
    tenant = tenants[0]
    data = (FIXTURES / "contract_en.pdf").read_bytes()
    async with tenant_session(tenant) as session:
        first = await ingest_pdf(session, store, make_user(tenant), "One", "contract", data)

    with pytest.raises(IntakeError) as exc_info:
        async with tenant_session(tenant) as session:
            await ingest_pdf(session, store, make_user(tenant), "Two", "contract", data)

    assert exc_info.value.code == "duplicate"
    assert exc_info.value.message == MSG_DUPLICATE
    assert exc_info.value.existing_id == first.id
    assert len(await store.keys(f"{tenant}/")) == 1


async def test_same_file_in_two_tenants_is_not_a_duplicate(
    tenants: list[uuid.UUID], store: ObjectStore
) -> None:
    data = (FIXTURES / "contract_en.pdf").read_bytes()
    for tenant in tenants:
        async with tenant_session(tenant) as session:
            await ingest_pdf(session, store, make_user(tenant), "Same", "contract", data)
    for tenant in tenants:
        assert len(await store.keys(f"{tenant}/")) == 1


class AuditBroke(Exception):
    pass


async def test_database_failure_deletes_the_stored_object(
    tenants: list[uuid.UUID],
    store: ObjectStore,
    owner_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant = tenants[0]

    async def broken_record_event(*args: object, **kwargs: object) -> None:
        raise AuditBroke

    monkeypatch.setattr(intake, "record_event", broken_record_event)
    data = (FIXTURES / "contract_en.pdf").read_bytes()

    with pytest.raises(AuditBroke):
        async with tenant_session(tenant) as session:
            await ingest_pdf(session, store, make_user(tenant), "x", "contract", data)

    await assert_nothing_written(owner_engine, store, tenant)


async def test_failed_cleanup_does_not_mask_the_original_error(
    tenants: list[uuid.UUID],
    store: ObjectStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant = tenants[0]

    async def broken_record_event(*args: object, **kwargs: object) -> None:
        raise AuditBroke

    async def broken_delete(key: str) -> None:
        raise RuntimeError("s3 down")

    monkeypatch.setattr(intake, "record_event", broken_record_event)
    monkeypatch.setattr(store, "delete", broken_delete)
    data = (FIXTURES / "contract_en.pdf").read_bytes()

    with pytest.raises(AuditBroke):
        async with tenant_session(tenant) as session:
            await ingest_pdf(session, store, make_user(tenant), "x", "contract", data)
