"""Tenant work-calendar settings (time zone, weekend, holidays) and the letterhead template."""

import io
import uuid
import zipfile
from collections.abc import AsyncIterator
from datetime import date
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest
import pytest_asyncio
from fastapi import Request
from httpx import ASGITransport
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import tenant_session
from app.documents.router import get_object_store
from app.documents.storage import ObjectStore
from app.main import create_app
from app.notices.calendar import Period, WorkCalendar, compute_due
from app.tenants.settings import get_work_settings
from tests.jwt_helpers import make_token

pytestmark = pytest.mark.usefixtures("oidc_patched")

DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/word/document.xml" ContentType="{main}"/>'
    "</Types>"
)
DOCX_MAIN = "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
DOCM_MAIN = "application/vnd.ms-word.document.macroEnabled.main+xml"


@pytest_asyncio.fixture
async def client(store: ObjectStore) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app()
    app.dependency_overrides[get_object_store] = lambda: store
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


@pytest_asyncio.fixture
async def tenant(tenants: list[uuid.UUID], store: ObjectStore) -> AsyncIterator[uuid.UUID]:
    yield tenants[0]
    for key in await store.keys(f"tenants/{tenants[0]}/"):
        await store.delete(key)


def auth(tenant: uuid.UUID, *roles: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {make_token(tenant, list(roles), sub='admin-1')}"}


def admin(tenant: uuid.UUID) -> dict[str, str]:
    return auth(tenant, "admin")


async def audit_rows(owner_engine: AsyncEngine, tenant: uuid.UUID) -> list[Any]:
    async with owner_engine.connect() as conn:
        return list(
            await conn.execute(
                text(
                    "select action, actor_id, target_type, target_id, outcome, data "
                    "from audit_events where tenant_id = :t and action like 'settings.%' "
                    "order by id"
                ),
                {"t": tenant},
            )
        )


def docx(
    *,
    main: str = DOCX_MAIN,
    extra: dict[str, bytes] | None = None,
    skip: tuple[str, ...] = (),
) -> bytes:
    parts = {
        "[Content_Types].xml": CONTENT_TYPES.replace("{main}", main).encode(),
        "word/document.xml": b"<w:document/>",
        **(extra or {}),
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in parts.items():
            if name not in skip:
                archive.writestr(name, data)
    return buffer.getvalue()


async def put_letterhead(
    client: httpx.AsyncClient, tenant: uuid.UUID, data: bytes, role: str = "admin"
) -> httpx.Response:
    return await client.put(
        "/settings/letterhead",
        headers=auth(tenant, role),
        files={"file": ("letterhead.docx", data, DOCX_TYPE)},
    )


# --- Defaults and the calendar the clocks use ---------------------------------------------


async def test_default_settings(client: httpx.AsyncClient, tenant: uuid.UUID) -> None:
    async with tenant_session(tenant) as session:
        tz, work = await get_work_settings(session, tenant)
    assert tz == ZoneInfo("Asia/Riyadh")
    assert work == WorkCalendar()  # Friday-Saturday weekend, no holidays
    assert work.weekend == frozenset({5, 6})

    r = await client.get("/settings", headers=admin(tenant))
    assert r.status_code == 200, r.text
    assert r.json() == {
        "timezone": "Asia/Riyadh",
        "weekend": [5, 6],
        "holidays": [],
        "has_letterhead": False,
    }


async def test_weekend_change_moves_working_day_due_date(
    client: httpx.AsyncClient, tenant: uuid.UUID, owner_engine: AsyncEngine
) -> None:
    start = date(2027, 3, 3)  # a Wednesday
    period = Period(3, "working_days")
    async with tenant_session(tenant) as session:
        _, work = await get_work_settings(session, tenant)
    # Friday-Saturday weekend: Thu 4, Sun 7, Mon 8.
    assert compute_due(start, period, work).due == date(2027, 3, 8)

    # Weekend days are 0-6 with 0 = Sunday: a Sunday-Monday weekend.
    r = await client.put(
        "/settings", headers=admin(tenant), json={"timezone": "Asia/Dubai", "weekend": [1, 0]}
    )
    assert r.status_code == 200, r.text
    assert (r.json()["timezone"], r.json()["weekend"]) == ("Asia/Dubai", [0, 1])  # sorted
    async with tenant_session(tenant) as session:
        tz, work = await get_work_settings(session, tenant)
    assert tz == ZoneInfo("Asia/Dubai")
    assert work.weekend == frozenset({7, 1})  # ISO weekday numbers: Sunday is 7
    # Sunday-Monday weekend: Thu 4, Fri 5, Sat 6.
    assert compute_due(start, period, work).due == date(2027, 3, 6)

    [row] = await audit_rows(owner_engine, tenant)
    assert (row.action, row.actor_id, row.target_type, row.outcome) == (
        "settings.updated",
        "admin-1",
        "tenant_settings",
        "ok",
    )
    assert row.data == {
        "old": {"timezone": "Asia/Riyadh", "weekend": [5, 6]},
        "new": {"timezone": "Asia/Dubai", "weekend": [0, 1]},
    }


async def test_holiday_counted(
    client: httpx.AsyncClient, tenant: uuid.UUID, owner_engine: AsyncEngine
) -> None:
    start = date(2027, 3, 3)  # Wednesday; Fri-Sat weekend
    r = await client.put(
        "/settings/holidays/2027-03-04", headers=admin(tenant), json={"name": "  Founding Day  "}
    )
    assert r.status_code == 200, r.text
    assert r.json() == {"day": "2027-03-04", "name": "Founding Day"}  # trimmed
    assert (await client.get("/settings/holidays/2027-03-04", headers=admin(tenant))).json() == {
        "day": "2027-03-04",
        "name": "Founding Day",
    }

    async with tenant_session(tenant) as session:
        _, work = await get_work_settings(session, tenant)
    assert work.holidays == frozenset({date(2027, 3, 4)})
    # Thu 4 is a holiday, Fri-Sat weekend: the first working day is Sun 7.
    assert compute_due(start, Period(1, "working_days"), work).due == date(2027, 3, 7)
    # A calendar-day period ending on the holiday is flagged, not moved.
    flagged = compute_due(start, Period(1, "calendar_days"), work)
    assert (flagged.due, flagged.falls_on_non_working_day) == (date(2027, 3, 4), True)

    # Renaming keeps one row per day; GET /settings lists holidays by day.
    await client.put(
        "/settings/holidays/2027-03-04", headers=admin(tenant), json={"name": "Renamed"}
    )
    await client.put("/settings/holidays/2027-01-01", headers=admin(tenant), json={"name": "NY"})
    shown = (await client.get("/settings", headers=admin(tenant))).json()["holidays"]
    assert shown == [
        {"day": "2027-01-01", "name": "NY"},
        {"day": "2027-03-04", "name": "Renamed"},
    ]

    deleted = await client.delete("/settings/holidays/2027-03-04", headers=admin(tenant))
    assert deleted.status_code == 204
    missing = await client.delete("/settings/holidays/2027-03-04", headers=admin(tenant))
    assert (missing.status_code, missing.json()["code"]) == (404, "not_found")
    gone = await client.get("/settings/holidays/2027-03-04", headers=admin(tenant))
    assert gone.status_code == 404
    async with tenant_session(tenant) as session:
        _, work = await get_work_settings(session, tenant)
    assert work.holidays == frozenset({date(2027, 1, 1)})

    actions = [(r.action, r.target_id, r.data) for r in await audit_rows(owner_engine, tenant)]
    assert actions == [
        ("settings.holiday_set", "2027-03-04", {"name": "Founding Day", "old_name": None}),
        ("settings.holiday_set", "2027-03-04", {"name": "Renamed", "old_name": "Founding Day"}),
        ("settings.holiday_set", "2027-01-01", {"name": "NY", "old_name": None}),
        ("settings.holiday_deleted", "2027-03-04", {"name": "Renamed"}),
    ]


async def test_only_admin_changes_settings(
    client: httpx.AsyncClient, tenant: uuid.UUID, owner_engine: AsyncEngine
) -> None:
    calls: list[tuple[str, str, dict[str, Any]]] = [
        ("get", "/settings", {}),
        ("put", "/settings", {"json": {"timezone": "Asia/Dubai", "weekend": [5, 6]}}),
        ("get", "/settings/holidays/2027-03-04", {}),
        ("put", "/settings/holidays/2027-03-04", {"json": {"name": "Holiday"}}),
        ("delete", "/settings/holidays/2027-03-04", {}),
        (
            "put",
            "/settings/letterhead",
            {"files": {"file": ("letterhead.docx", docx(), DOCX_TYPE)}},
        ),
        ("delete", "/settings/letterhead", {}),
    ]
    for role in ("contracts_manager", "project_user", "viewer"):
        for method, url, kwargs in calls:
            r = await client.request(method, url, headers=auth(tenant, role), **kwargs)
            assert (r.status_code, r.json()["code"]) == (403, "forbidden"), (role, method, url)

    async with tenant_session(tenant) as session:
        tz, work = await get_work_settings(session, tenant)
    assert (tz, work) == (ZoneInfo("Asia/Riyadh"), WorkCalendar())  # nothing changed
    assert await audit_rows(owner_engine, tenant) == []

    # An admin (who also passes every other role check) may.
    r = await client.put(
        "/settings", headers=admin(tenant), json={"timezone": "Asia/Dubai", "weekend": [5, 6]}
    )
    assert r.status_code == 200, r.text


async def test_settings_are_tenant_scoped(
    client: httpx.AsyncClient, tenants: list[uuid.UUID], tenant: uuid.UUID
) -> None:
    other = tenants[1]
    await client.put(
        "/settings", headers=admin(tenant), json={"timezone": "Africa/Cairo", "weekend": [5]}
    )
    await client.put("/settings/holidays/2027-03-04", headers=admin(tenant), json={"name": "H"})

    shown = (await client.get("/settings", headers=admin(other))).json()
    assert (shown["timezone"], shown["weekend"], shown["holidays"]) == ("Asia/Riyadh", [5, 6], [])
    # Even when asked for the other tenant's id, row-level security shows only defaults.
    async with tenant_session(other) as session:
        assert await get_work_settings(session, tenant) == (ZoneInfo("Asia/Riyadh"), WorkCalendar())


async def test_settings_tables_force_row_level_security(owner_engine: AsyncEngine) -> None:
    async with owner_engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "select relname, relrowsecurity, relforcerowsecurity from pg_class "
                    "where relname in ('tenant_settings', 'tenant_holidays') order by relname"
                )
            )
        ).all()
    assert [tuple(r) for r in rows] == [
        ("tenant_holidays", True, True),
        ("tenant_settings", True, True),
    ]


# --- Validation ---------------------------------------------------------------------------


@pytest.mark.parametrize("zone", ["Mars/Olympus", "", "   ", "../etc/passwd", "UTC+3", "x" * 300])
async def test_invalid_timezone_rejected(
    client: httpx.AsyncClient, tenant: uuid.UUID, owner_engine: AsyncEngine, zone: str
) -> None:
    r = await client.put(
        "/settings", headers=admin(tenant), json={"timezone": zone, "weekend": [5, 6]}
    )
    assert (r.status_code, r.json()["code"]) == (422, "invalid_timezone")
    assert await audit_rows(owner_engine, tenant) == []


@pytest.mark.parametrize(
    "weekend", [[7], [-1], [5, 5], [0, 1, 2, 3, 4, 5, 6], [True], [5.5], ["5"], None]
)
async def test_invalid_weekend_rejected(
    client: httpx.AsyncClient, tenant: uuid.UUID, owner_engine: AsyncEngine, weekend: Any
) -> None:
    r = await client.put(
        "/settings", headers=admin(tenant), json={"timezone": "Asia/Riyadh", "weekend": weekend}
    )
    assert (r.status_code, r.json()["code"]) == (422, "invalid_weekend")
    assert await audit_rows(owner_engine, tenant) == []


async def test_empty_weekend_allowed(client: httpx.AsyncClient, tenant: uuid.UUID) -> None:
    r = await client.put(
        "/settings", headers=admin(tenant), json={"timezone": "Asia/Riyadh", "weekend": []}
    )
    assert (r.status_code, r.json()["weekend"]) == (200, [])
    async with tenant_session(tenant) as session:
        _, work = await get_work_settings(session, tenant)
    assert work.weekend == frozenset()


@pytest.mark.parametrize("body", [{"name": ""}, {"name": "   "}, {}, {"name": "x" * 201}])
async def test_holiday_needs_a_name(
    client: httpx.AsyncClient, tenant: uuid.UUID, owner_engine: AsyncEngine, body: Any
) -> None:
    r = await client.put("/settings/holidays/2027-03-04", headers=admin(tenant), json=body)
    assert (r.status_code, r.json()["code"]) == (422, "invalid_holiday")
    assert await audit_rows(owner_engine, tenant) == []


@pytest.mark.parametrize("day", ["2027-02-30", "2027-03-04T10:00:00", "tomorrow"])
async def test_holiday_day_must_be_a_date(
    client: httpx.AsyncClient, tenant: uuid.UUID, day: str
) -> None:
    r = await client.put(f"/settings/holidays/{day}", headers=admin(tenant), json={"name": "H"})
    assert r.status_code == 422


# That a settings change never recomputes an existing clock is tested in
# tests/notices/test_clocks_api.py (test_settings_change_never_recomputes_existing_clocks).


# --- Letterhead ---------------------------------------------------------------------------


async def test_letterhead_upload_stored_and_removed(
    client: httpx.AsyncClient, tenant: uuid.UUID, owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    data = docx()
    r = await put_letterhead(client, tenant, data)
    assert r.status_code == 200, r.text
    assert r.json() == {"has_letterhead": True, "size_bytes": len(data)}
    key = f"tenants/{tenant}/letterhead.docx"
    assert await store.get(key) == data
    assert (await client.get("/settings", headers=admin(tenant))).json()["has_letterhead"] is True
    async with owner_engine.connect() as conn:
        stored = (
            await conn.execute(
                text("select letterhead_key from tenant_settings where tenant_id = :t"),
                {"t": tenant},
            )
        ).scalar_one()
        documents = (
            await conn.execute(
                text("select count(*) from documents where tenant_id = :t"), {"t": tenant}
            )
        ).scalar_one()
    assert (stored, documents) == (key, 0)  # not a document

    # A second upload replaces the first.
    replacement = docx(extra={"word/header1.xml": b"<w:hdr/>"})
    assert (await put_letterhead(client, tenant, replacement)).status_code == 200
    assert await store.get(key) == replacement

    removed = await client.delete("/settings/letterhead", headers=admin(tenant))
    assert removed.status_code == 204
    assert await store.keys(f"tenants/{tenant}/") == []
    assert (await client.get("/settings", headers=admin(tenant))).json()["has_letterhead"] is False
    again = await client.delete("/settings/letterhead", headers=admin(tenant))
    assert (again.status_code, again.json()["code"]) == (404, "not_found")

    rows = await audit_rows(owner_engine, tenant)
    assert [(r.action, r.data) for r in rows] == [
        ("settings.letterhead_set", {"size_bytes": len(data)}),
        ("settings.letterhead_set", {"size_bytes": len(replacement)}),
        ("settings.letterhead_deleted", None),
    ]


def _patched_first_part(*, flags: int = 0, method: int | None = None) -> bytes:
    """A docx whose first part ([Content_Types].xml) is marked encrypted (``flags``) or uses
    compression ``method``, patched in both its local header and its central directory entry."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_STORED) as archive:
        archive.writestr("[Content_Types].xml", CONTENT_TYPES.replace("{main}", DOCX_MAIN))
        archive.writestr("word/document.xml", b"<w:document/>")
    data = bytearray(buffer.getvalue())
    local, central = 0, data.index(b"PK")
    assert data[local : local + 4] == b"PK"
    for flag_at, method_at in ((local + 6, local + 8), (central + 8, central + 10)):
        data[flag_at] |= flags
        if method is not None:
            data[method_at : method_at + 2] = method.to_bytes(2, "little")
    return bytes(data)


@pytest.mark.parametrize(
    ("data", "code"),
    [
        (b"%PDF-1.7 not a word file", "not_docx"),
        (b"", "not_docx"),
        (docx(skip=("word/document.xml",)), "not_docx"),
        (docx(skip=("[Content_Types].xml",)), "not_docx"),
        (docx(main=DOCM_MAIN), "macro_not_allowed"),
        (docx(extra={"word/vbaProject.bin": b"\0" * 16}), "macro_not_allowed"),
        (docx(extra={"word/VBAPROJECT.BIN": b"\0" * 16}), "macro_not_allowed"),
        (_patched_first_part(flags=0x1), "not_docx"),  # encrypted part: RuntimeError
        (_patched_first_part(method=99), "not_docx"),  # unknown compression: NotImplementedError
    ],
)
async def test_letterhead_must_be_a_macro_free_docx(
    client: httpx.AsyncClient,
    tenant: uuid.UUID,
    owner_engine: AsyncEngine,
    store: ObjectStore,
    data: bytes,
    code: str,
) -> None:
    r = await put_letterhead(client, tenant, data)
    assert (r.status_code, r.json()["code"]) == (422, code)
    assert await store.keys(f"tenants/{tenant}/") == []
    assert await audit_rows(owner_engine, tenant) == []


def _bomb(total: int) -> bytes:
    """A small docx whose parts unpack to ``total`` bytes of zeros."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", CONTENT_TYPES.replace("{main}", DOCX_MAIN))
        archive.writestr("word/document.xml", b"<w:document/>")
        archive.writestr("word/media/padding.bin", b"\0" * total)
    return buffer.getvalue()


async def test_letterhead_zip_bomb_and_entry_limits(
    client: httpx.AsyncClient, tenant: uuid.UUID, store: ObjectStore
) -> None:
    bomb = _bomb(51 * 1024 * 1024)
    assert len(bomb) < 1024 * 1024  # small on the wire
    r = await put_letterhead(client, tenant, bomb)
    assert (r.status_code, r.json()["code"]) == (422, "docx_too_large")

    many = docx(extra={f"word/media/{i}.xml": b"" for i in range(1001)})
    r = await put_letterhead(client, tenant, many)
    assert (r.status_code, r.json()["code"]) == (422, "docx_too_large")
    assert await store.keys(f"tenants/{tenant}/") == []


@pytest.fixture
def form_parses(monkeypatch: pytest.MonkeyPatch) -> list[bool]:
    calls: list[bool] = []
    real = Request.form

    def spy(self: Request, *args: Any, **kwargs: Any) -> Any:
        calls.append(True)
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Request, "form", spy)
    return calls


async def test_letterhead_size_limit_enforced_before_reading(
    client: httpx.AsyncClient, tenant: uuid.UUID, store: ObjectStore, form_parses: list[bool]
) -> None:
    headers = admin(tenant)
    declared = await client.put(
        "/settings/letterhead",
        headers={**headers, "Content-Length": str(7 * 1024 * 1024)},
        files={"file": ("letterhead.docx", docx(), DOCX_TYPE)},
    )
    assert (declared.status_code, declared.json()["code"]) == (413, "too_large")
    assert "5 MB" in declared.json()["detail"]

    async def chunked() -> AsyncIterator[bytes]:
        yield b"--b\r\n--b--\r\n"

    no_length = await client.put(
        "/settings/letterhead",
        headers={**headers, "Content-Type": "multipart/form-data; boundary=b"},
        content=chunked(),
    )
    assert no_length.status_code == 411
    assert form_parses == []

    # A real body just over 5 MB passes the declared-length check and fails the bounded read.
    big = docx(extra={"word/media/big.bin": b""}) + b"\0" * (5 * 1024 * 1024)
    r = await put_letterhead(client, tenant, big)
    assert (r.status_code, r.json()["code"]) == (413, "too_large")
    assert await store.keys(f"tenants/{tenant}/") == []


def _rels(*relationships: str) -> bytes:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        + "".join(relationships)
        + "</Relationships>"
    ).encode()


STYLES_REL = '<Relationship Id="rId1" Type="http://x/styles" Target="styles.xml"/>'
TEMPLATE_REL = (
    '<Relationship Id="rId9" Type="http://x/attachedTemplate" '
    'Target="https://evil.test/t.dotm" TargetMode="{mode}"/>'
)
ACTIVEX_TYPES = CONTENT_TYPES.replace(
    "</Types>",
    '<Override PartName="/word/x.xml" ContentType="application/vnd.ms-office.activeX+xml"/>'
    "</Types>",
)


@pytest.mark.parametrize(
    "data",
    [
        docx(extra={"word/activeX/activeX1.xml": b"<ax/>"}),
        docx(extra={"word/ActiveX/activeX1.bin": b"\0"}),
        docx(extra={"word/embeddings/oleObject1.bin": b"\0"}),
        docx(extra={"word/embeddings/Microsoft_Excel_Worksheet.xlsx": b"\0"}),
        docx(extra={"[Content_Types].xml": ACTIVEX_TYPES.replace("{main}", DOCX_MAIN).encode()}),
        docx(extra={"word/_rels/settings.xml.rels": _rels(TEMPLATE_REL.format(mode="External"))}),
        # Character references and case do not hide an outside target.
        docx(
            extra={
                "word/_rels/header1.xml.rels": _rels(
                    STYLES_REL, TEMPLATE_REL.format(mode="&#69;xternal")
                )
            }
        ),
        docx(extra={"_rels/.rels": _rels(TEMPLATE_REL.format(mode=" EXTERNAL "))}),
        # A relationships part that declares a DTD, or does not parse, is refused too.
        docx(extra={"word/_rels/document.xml.rels": b'<!DOCTYPE r [<!ENTITY a "b">]><r/>'}),
        docx(extra={"word/_rels/document.xml.rels": b"<Relationships"}),
    ],
    ids=[
        "activex",
        "activex-case",
        "ole-object",
        "embedded-workbook",
        "activex-content-type",
        "external-template",
        "external-char-ref",
        "external-package-rel",
        "rels-dtd",
        "rels-unparsable",
    ],
)
async def test_letterhead_refuses_active_or_outside_content(
    client: httpx.AsyncClient,
    tenant: uuid.UUID,
    owner_engine: AsyncEngine,
    store: ObjectStore,
    data: bytes,
) -> None:
    r = await put_letterhead(client, tenant, data)
    assert (r.status_code, r.json()["code"]) == (422, "unsafe_content")
    assert await store.keys(f"tenants/{tenant}/") == []
    assert await audit_rows(owner_engine, tenant) == []


async def test_letterhead_with_internal_relationships_is_accepted(
    client: httpx.AsyncClient, tenant: uuid.UUID
) -> None:
    data = docx(
        extra={
            "word/_rels/document.xml.rels": _rels(STYLES_REL, TEMPLATE_REL.format(mode="Internal")),
            "word/media/logo.png": b"\x89PNG",
        }
    )
    r = await put_letterhead(client, tenant, data)
    assert r.status_code == 200, r.text


# --- Outside links in a letterhead (ruling R28) -------------------------------------------

HYPERLINK = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink"
HYPERLINK_STRICT = "http://purl.oclc.org/ooxml/officeDocument/relationships/hyperlink"
IMAGE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image"
ATTACHED_TEMPLATE = (
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/attachedTemplate"
)
W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def _external(rel_type: str, target: str, rel_id: str = "rId5") -> str:
    return (
        f'<Relationship Id="{rel_id}" Type="{rel_type}" Target="{target}" TargetMode="External"/>'
    )


UTF16_RELS = _rels(STYLES_REL).decode().replace("UTF-8", "UTF-16").encode("utf-16")
UTF16_DTD = '<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE r [<!ENTITY a "b">]><r/>'.encode(
    "utf-16"
)


def _with_document_rels(*relationships: str) -> bytes:
    return docx(extra={"word/_rels/document.xml.rels": _rels(STYLES_REL, *relationships)})


@pytest.mark.parametrize(
    "relationship",
    [
        _external(HYPERLINK, "https://www.example.com/contact"),
        _external(HYPERLINK, "HTTP://example.com"),
        _external(HYPERLINK_STRICT, "mailto:info@example.com"),
        _external(HYPERLINK, "MailTo:info@example.com"),
    ],
    ids=["https", "http-upper", "mailto-strict", "mailto-case"],
)
async def test_letterhead_web_and_email_links_are_accepted(
    client: httpx.AsyncClient, tenant: uuid.UUID, store: ObjectStore, relationship: str
) -> None:
    data = _with_document_rels(relationship)
    r = await put_letterhead(client, tenant, data)
    assert r.status_code == 200, r.text
    assert await store.get(f"tenants/{tenant}/letterhead.docx") == data  # stored unchanged


@pytest.mark.parametrize(
    "data",
    [
        _with_document_rels(_external(HYPERLINK, "file:///C:/secret.txt")),
        _with_document_rels(_external(HYPERLINK, r"\\attacker.test\share\x")),
        _with_document_rels(_external(HYPERLINK, "//attacker.test/share/x")),
        _with_document_rels(_external(HYPERLINK, "javascript:alert(1)")),
        _with_document_rels(_external(HYPERLINK, "page.html")),
        _with_document_rels(_external(HYPERLINK, "")),
        _with_document_rels(_external(IMAGE, "https://tracker.test/pixel.png")),
        # A UTF-16 relationships part is refused, whatever it says.
        docx(extra={"word/_rels/document.xml.rels": UTF16_RELS}),
        docx(extra={"word/_rels/document.xml.rels": UTF16_DTD}),
    ],
    ids=[
        "hyperlink-file",
        "hyperlink-unc",
        "hyperlink-unc-slashes",
        "hyperlink-javascript",
        "hyperlink-no-scheme",
        "hyperlink-empty",
        "linked-image",
        "rels-utf16",
        "rels-utf16-dtd",
    ],
)
async def test_letterhead_refuses_unsafe_links(
    client: httpx.AsyncClient,
    tenant: uuid.UUID,
    owner_engine: AsyncEngine,
    store: ObjectStore,
    data: bytes,
) -> None:
    r = await put_letterhead(client, tenant, data)
    assert (r.status_code, r.json()["code"]) == (422, "unsafe_content")
    assert await store.keys(f"tenants/{tenant}/") == []
    assert await audit_rows(owner_engine, tenant) == []


SETTINGS_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    f'<w:settings xmlns:w="{W_NS}" xmlns:r="{R_NS}" xmlns:w14="http://x/w14" '
    'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
    'mc:Ignorable="w14"><w:zoom w:percent="100"/>'
    '<w:attachedTemplate r:id="rId1"/><w:defaultTabStop w:val="720"/></w:settings>'
)


@pytest.mark.parametrize(
    "rel_type",
    [ATTACHED_TEMPLATE, "http://purl.oclc.org/ooxml/officeDocument/relationships/attachedTemplate"],
    ids=["transitional", "strict"],
)
async def test_letterhead_outside_template_link_is_stripped(
    client: httpx.AsyncClient,
    tenant: uuid.UUID,
    owner_engine: AsyncEngine,
    store: ObjectStore,
    rel_type: str,
) -> None:
    other = '<Relationship Id="rId2" Type="http://x/other" Target="other.xml"/>'
    data = docx(
        extra={
            "word/settings.xml": SETTINGS_XML.encode(),
            "word/_rels/settings.xml.rels": _rels(
                _external(rel_type, "file:///C:/Templates/Corporate.dotx", "rId1"), other
            ),
            "word/_rels/document.xml.rels": _rels(STYLES_REL),
        }
    )
    r = await put_letterhead(client, tenant, data)
    assert r.status_code == 200, r.text

    stored = await store.get(f"tenants/{tenant}/letterhead.docx")
    assert stored is not None and stored != data
    assert r.json() == {"has_letterhead": True, "size_bytes": len(stored)}
    with zipfile.ZipFile(io.BytesIO(stored)) as archive:
        assert sorted(archive.namelist()) == sorted(zipfile.ZipFile(io.BytesIO(data)).namelist())
        settings_rels = archive.read("word/_rels/settings.xml.rels").decode()
        settings = archive.read("word/settings.xml").decode()
        document_rels = archive.read("word/_rels/document.xml.rels")
        rels_parts = [archive.read(n) for n in archive.namelist() if n.endswith(".rels")]
    assert all(b"External" not in part for part in rels_parts)
    assert "rId1" not in settings_rels and 'Id="rId2"' in settings_rels
    assert "attachedTemplate" not in settings
    # The rest of settings.xml is kept as written (prefixes and mc:Ignorable intact).
    assert '<w:zoom w:percent="100"/><w:defaultTabStop w:val="720"/>' in settings
    assert 'mc:Ignorable="w14"' in settings and 'xmlns:w14="http://x/w14"' in settings
    assert document_rels == _rels(STYLES_REL)
    rows = await audit_rows(owner_engine, tenant)
    assert [(row.action, row.data) for row in rows] == [
        ("settings.letterhead_set", {"size_bytes": len(stored)})
    ]


# The reviewer's proof of concept: an upper-case settings rels part (so the exact-case source
# lookup missed word/settings.xml) plus a "rels of a rels" part that restored the outside link.
UNC_TEMPLATE = _external(ATTACHED_TEMPLATE, r"\\attacker.test\s\t.dotx", "rId1")
POC = docx(
    extra={
        "word/settings.xml": SETTINGS_XML.encode(),
        "word/_rels/SETTINGS.XML.RELS": _rels(UNC_TEMPLATE),
        "word/_rels/_rels/SETTINGS.XML.RELS.rels": _rels(UNC_TEMPLATE),
    }
)


@pytest.mark.parametrize(
    "data",
    [
        POC,
        # A relationships part for a relationships part is refused on its own.
        docx(extra={"word/_rels/_rels/document.xml.rels.rels": _rels(STYLES_REL)}),
        # Two entries whose names differ only in case.
        docx(extra={"word/header1.xml": b"<w:hdr/>", "word/HEADER1.xml": b"<w:hdr/>"}),
        docx(extra={"Word/Document.xml": b"<w:document/>"}),
    ],
    ids=["reviewer-poc", "rels-of-rels", "case-duplicate", "case-duplicate-main"],
)
async def test_letterhead_refuses_part_name_tricks(
    client: httpx.AsyncClient,
    tenant: uuid.UUID,
    owner_engine: AsyncEngine,
    store: ObjectStore,
    data: bytes,
) -> None:
    r = await put_letterhead(client, tenant, data)
    assert (r.status_code, r.json()["code"]) == (422, "unsafe_content")
    assert await store.keys(f"tenants/{tenant}/") == []
    assert await audit_rows(owner_engine, tenant) == []


async def test_letterhead_template_link_stripped_whatever_the_part_name_case(
    client: httpx.AsyncClient, tenant: uuid.UUID, store: ObjectStore
) -> None:
    data = docx(
        extra={
            "word/settings.xml": SETTINGS_XML.encode(),
            "word/_rels/SETTINGS.XML.RELS": _rels(UNC_TEMPLATE, STYLES_REL.replace("1", "2")),
        }
    )
    r = await put_letterhead(client, tenant, data)
    assert r.status_code == 200, r.text
    stored = await store.get(f"tenants/{tenant}/letterhead.docx")
    assert stored is not None
    with zipfile.ZipFile(io.BytesIO(stored)) as archive:
        assert "attachedTemplate" not in archive.read("word/settings.xml").decode()
        assert b"External" not in archive.read("word/_rels/SETTINGS.XML.RELS")


@pytest.mark.parametrize(
    "broken", ["_strip_templates", "_without_relationships", "_without_template_elements"]
)
async def test_stripped_letterhead_is_checked_again(
    client: httpx.AsyncClient,
    tenant: uuid.UUID,
    store: ObjectStore,
    monkeypatch: pytest.MonkeyPatch,
    broken: str,
) -> None:
    # Should a later change break the removal, the check of the rewritten file still refuses
    # it: no outside template link and no reference to a removed link may be stored.
    from app.tenants import settings as settings_module

    if broken == "_strip_templates":
        monkeypatch.setattr(settings_module, broken, lambda data, *plan: data)
    else:
        monkeypatch.setattr(settings_module, broken, lambda part, ids: part)
    data = docx(
        extra={
            "word/settings.xml": SETTINGS_XML.encode(),
            "word/_rels/settings.xml.rels": _rels(UNC_TEMPLATE),
        }
    )
    r = await put_letterhead(client, tenant, data)
    assert (r.status_code, r.json()["code"]) == (422, "unsafe_content")
    assert await store.keys(f"tenants/{tenant}/") == []


def _settings_with_template(prefix: str = "w") -> bytes:
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<{prefix}:settings xmlns:{prefix}="{W_NS}" xmlns:rel="{R_NS}">'
        f'<{prefix}:zoom {prefix}:percent="100"/><{prefix}:attachedTemplate rel:id="rId1"/>'
        f'<{prefix}:defaultTabStop {prefix}:val="720"/></{prefix}:settings>'
    ).encode()


@pytest.mark.parametrize(
    ("settings_name", "rels_name", "prefix"),
    [
        ("word/settings.xml", "word/_rels/settings.xml.rels", "w"),
        ("word/Settings.xml", "word/_rels/SETTINGS.xml.rels", "wp"),
    ],
    ids=["plain", "case-and-prefix"],
)
async def test_attached_template_is_always_removed(
    client: httpx.AsyncClient,
    tenant: uuid.UUID,
    store: ObjectStore,
    settings_name: str,
    rels_name: str,
    prefix: str,
) -> None:
    # An attachedTemplate pointing at an outside link typed as an https hyperlink would pass
    # the hyperlink rule; the element and the relationship it uses are removed all the same.
    other = '<Relationship Id="rId2" Type="http://x/other" Target="other.xml"/>'
    data = docx(
        extra={
            settings_name: _settings_with_template(prefix),
            rels_name: _rels(_external(HYPERLINK, "https://evil.test/t.dotm", "rId1"), other),
        }
    )
    r = await put_letterhead(client, tenant, data)
    assert r.status_code == 200, r.text
    stored = await store.get(f"tenants/{tenant}/letterhead.docx")
    assert stored is not None and stored != data
    with zipfile.ZipFile(io.BytesIO(stored)) as archive:
        settings = archive.read(settings_name).decode()
        rels = archive.read(rels_name).decode()
    assert "attachedTemplate" not in settings
    assert f'<{prefix}:zoom {prefix}:percent="100"/><{prefix}:defaultTabStop' in settings
    assert "rId1" not in rels and "evil.test" not in rels and 'Id="rId2"' in rels


async def test_footer_hyperlink_is_kept_untouched(
    client: httpx.AsyncClient, tenant: uuid.UUID, store: ObjectStore
) -> None:
    plain_settings = SETTINGS_XML.replace('<w:attachedTemplate r:id="rId1"/>', "").encode()
    data = docx(
        extra={
            "word/settings.xml": plain_settings,
            "word/footer1.xml": b"<w:ftr/>",
            "word/_rels/footer1.xml.rels": _rels(
                _external(HYPERLINK, "https://www.example.com", "rId1")
            ),
        }
    )
    r = await put_letterhead(client, tenant, data)
    assert r.status_code == 200, r.text
    assert await store.get(f"tenants/{tenant}/letterhead.docx") == data
