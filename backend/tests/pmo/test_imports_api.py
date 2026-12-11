"""Import records: streaming upload, duplicate and type checks, size limit, roles, licence."""

import hashlib
import io
import uuid
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import Request, UploadFile
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.db import tenant_session
from app.documents.storage import ObjectStore
from app.licensing import state
from app.pmo import uploads
from app.pmo.api import ImportUploadRoute
from app.pmo.reasons import PmoError
from app.pmo.runner import IMPORTERS, ImportContext, ImportOutcome, ImportRefused
from app.worker.handlers import WorkerContext
from tests.documents.conftest import make_user
from tests.licensing.conftest import accept, lic_tenants
from tests.pmo.conftest import (
    bearer,
    drain_jobs,
    own_tenants,
    seed_pmo_settings,
    seed_project,
    token,
    upload,
    xer_bytes,
)
from tests.pmo.test_earned_value import seed_element, seed_link

__all__ = ["lic_tenants"]

CM = "contracts_manager"


def write(tmp_path: Path, name: str, data: bytes) -> Path:
    path = tmp_path / name
    path.write_bytes(data)
    return path


def make_zip(*names: str) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name in names:
            archive.writestr(name, b"%PDF-1.4 " + name.encode())
    return buffer.getvalue()


async def rows(owner_engine: AsyncEngine, sql: str, **params: Any) -> list[Any]:
    async with owner_engine.connect() as conn:
        return list((await conn.execute(text(sql), params)).all())


class Refusing:
    """A test importer that refuses every file."""

    async def run(self, ictx: ImportContext) -> ImportOutcome:
        raise ImportRefused("no_data_date")


async def test_upload_queues_import_and_stores_file_streamed(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    store: ObjectStore,
    owner_engine: AsyncEngine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    data = xer_bytes(padding=2_500_000)  # more than two 1 MB chunks

    async def not_buffered(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("an import file must be streamed with put_stream, not put")

    monkeypatch.setattr(store, "put", not_buffered)

    response = await upload(
        client,
        token(tenant, CM),
        project,
        "p6_xer",
        write(tmp_path, "update.xer", data),
        profile_key="p6",
        is_baseline="true",
        data_date="2026-03-01",
    )

    assert response.status_code == 202, response.text
    import_id = uuid.UUID(response.json()["import_id"])
    [file] = await rows(
        owner_engine,
        "select role, filename, storage_key, size_bytes, sha256, active "
        "from pmo_import_files where import_id = :i",
        i=import_id,
    )
    assert (file.role, file.filename, file.active) == ("primary", "update.xer", True)
    assert file.size_bytes == len(data)
    assert file.sha256 == hashlib.sha256(data).hexdigest()
    assert file.storage_key.startswith(f"{tenant}/")
    assert await store.get(file.storage_key) == data
    [imp] = await rows(
        owner_engine,
        "select status, source_kind, profile_key, options, created_by from pmo_imports "
        "where id = :i",
        i=import_id,
    )
    assert (imp.status, imp.source_kind, imp.profile_key, imp.created_by) == (
        "queued",
        "p6_xer",
        "p6",
        "user-1",
    )
    assert imp.options == {"profile_key": "p6", "is_baseline": True, "data_date": "2026-03-01"}
    [job] = await rows(
        owner_engine, "select kind, status, ref_id from jobs where tenant_id = :t", t=tenant
    )
    assert (job.kind, job.status, job.ref_id) == ("pmo_import", "queued", import_id)
    [audit] = await rows(
        owner_engine,
        "select actor_id, target_id from audit_events "
        "where tenant_id = :t and action = 'pmo.import.created'",
        t=tenant,
    )
    assert (audit.actor_id, audit.target_id) == ("user-1", str(import_id))

    shown = await client.get(f"/pmo/imports/{import_id}", headers=bearer(tenant, "viewer"))
    assert shown.status_code == 200
    body = shown.json()
    assert (body["status"], body["error_code"], body["source_kind"]) == ("queued", None, "p6_xer")
    assert body["files"] == [
        {
            "role": "primary",
            "filename": "update.xer",
            "size_bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "active": True,
        }
    ]


async def test_invalid_option_is_422_with_code(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID], tmp_path: Path
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)

    response = await upload(
        client,
        token(tenant, CM),
        project,
        "p6_xer",
        write(tmp_path, "a.xer", xer_bytes()),
        data_date="not-a-date",
    )

    assert response.status_code == 422
    assert response.json()["code"] == "invalid_option"
    assert "data_date" in response.json()["detail"]


async def test_same_file_twice_is_already_imported_with_existing_id(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    store: ObjectStore,
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    path = write(tmp_path, "update.xer", xer_bytes())
    first = await upload(client, token(tenant, CM), project, "p6_xer", path)

    second = await upload(client, token(tenant, CM), project, "p6_xer", path)

    assert first.status_code == 202
    assert second.status_code == 409
    body = second.json()
    assert body["code"] == "already_imported"
    assert body["existing_import_id"] == first.json()["import_id"]
    assert isinstance(body["detail"], str)
    imports = await rows(owner_engine, "select 1 from pmo_imports where tenant_id = :t", t=tenant)
    assert len(imports) == 1
    assert len(await store.keys(f"{tenant}/pmo/")) == 1  # the second copy was never stored


async def test_same_file_in_another_project_is_not_a_duplicate(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID], tmp_path: Path
) -> None:
    tenant = pmo_tenants[0]
    path = write(tmp_path, "update.xer", xer_bytes())
    one, two = await seed_project(tenant), await seed_project(tenant)

    first = await upload(client, token(tenant, CM), one, "p6_xer", path)
    second = await upload(client, token(tenant, CM), two, "p6_xer", path)

    assert (first.status_code, second.status_code) == (202, 202)


async def test_same_file_allowed_after_failed_import(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(IMPORTERS, "p6_xer", Refusing())
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    path = write(tmp_path, "update.xer", xer_bytes())
    first = await upload(client, token(tenant, CM), project, "p6_xer", path)
    await drain_jobs(worker_ctx)
    failed = await client.get(
        f"/pmo/imports/{first.json()['import_id']}", headers=bearer(tenant, CM)
    )
    assert failed.json()["status"] == "failed"

    again = await upload(client, token(tenant, CM), project, "p6_xer", path)

    assert again.status_code == 202
    assert again.json()["import_id"] != first.json()["import_id"]


@pytest.mark.parametrize(
    ("source_kind", "name", "data"),
    [
        ("p6_xer", "plan.csv", b"a,b\n1,2\n"),  # a CSV is not an XER
        ("p6_xer", "plan.xer", b"<xml/>"),  # an .xer must start with ERMHDR
        ("p6_xml", "plan.xer", xer_bytes()),
        ("p6_xml", "plan.xml", b"not xml at all"),
        ("erp", "cost.zip", make_zip("a.pdf")),  # a zip is not tabular
        ("erp", "cost.csv", b"a,b\x00\x01\x02"),  # binary under a text name
        ("unifier", "report.xer", xer_bytes()),
    ],
)
async def test_wrong_file_type_415(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
    tmp_path: Path,
    source_kind: str,
    name: str,
    data: bytes,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)

    response = await upload(
        client, token(tenant, CM), project, source_kind, write(tmp_path, name, data)
    )

    assert response.status_code == 415
    assert response.json()["code"] == "wrong_file_type"
    imports = await rows(owner_engine, "select 1 from pmo_imports where tenant_id = :t", t=tenant)
    assert imports == []
    assert await store.keys(f"{tenant}/pmo/") == []


async def test_upload_without_a_file_is_422(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)

    for kind in ("p6_xer", "aconex"):
        response = await upload(client, token(tenant, CM), project, kind, None)
        assert response.status_code == 422, kind
        assert response.json()["code"] == "missing_file"


async def test_unknown_source_kind_is_422(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID], tmp_path: Path
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)

    response = await upload(
        client, token(tenant, CM), project, "primavera", write(tmp_path, "a.xer", xer_bytes())
    )

    assert response.status_code == 422
    assert response.json()["code"] == "invalid_source_kind"


async def test_aconex_takes_register_and_zip_of_attachments(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    register = write(tmp_path, "register.csv", b"Document No,Title\nA-1,Letter\n")
    pdfs = write(tmp_path, "pdfs.zip", make_zip("A-1.pdf"))
    other = write(tmp_path, "more.zip", make_zip("B-1.pdf"))

    both = await upload(client, token(tenant, CM), project, "aconex", register, attachments=pdfs)
    only_zip = await upload(client, token(tenant, CM), project, "aconex", None, attachments=other)

    assert both.status_code == 202, both.text
    assert only_zip.status_code == 202, only_zip.text
    files = await rows(
        owner_engine,
        "select role, filename from pmo_import_files where import_id = :i order by role desc",
        i=uuid.UUID(both.json()["import_id"]),
    )
    assert [(f.role, f.filename) for f in files] == [
        ("primary", "register.csv"),
        ("attachments", "pdfs.zip"),
    ]


async def test_attachments_are_refused_for_other_sources(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID], tmp_path: Path
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)

    response = await upload(
        client,
        token(tenant, CM),
        project,
        "erp",
        write(tmp_path, "cost.csv", b"a,b\n1,2\n"),
        attachments=write(tmp_path, "a.zip", make_zip("a.pdf")),
    )

    assert response.status_code == 415
    assert response.json()["code"] == "wrong_file_type"


async def test_xlsx_is_recognised_by_its_workbook_part(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID], tmp_path: Path
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    workbook = write(tmp_path, "cost.xlsx", make_zip("docProps/app.xml", "xl/workbook.xml"))
    not_a_workbook = write(tmp_path, "fake.xlsx", make_zip("a.pdf"))

    await seed_pmo_settings(tenant, project)
    erp: dict[str, Any] = {"profile_key": "generic_lines", "record_kind": "actual_cost"}
    good = await upload(client, token(tenant, CM), project, "erp", workbook, **erp)
    bad = await upload(client, token(tenant, CM), project, "erp", not_a_workbook, **erp)

    assert good.status_code == 202, good.text
    assert (bad.status_code, bad.json()["code"]) == (415, "wrong_file_type")


async def test_declared_oversize_413_before_body_read(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parses: list[bool] = []
    real = Request.form

    def spy(self: Request, *args: Any, **kwargs: Any) -> Any:
        parses.append(True)
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Request, "form", spy)
    monkeypatch.setattr(ImportUploadRoute, "max_bytes", 1000)
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)

    response = await client.post(
        f"/projects/{project}/pmo/imports",
        headers=bearer(tenant, CM),
        data={"source_kind": "p6_xer"},
        files={"file": ("big.xer", xer_bytes(padding=2_000_000), "application/octet-stream")},
    )

    assert response.status_code == 413
    assert response.json()["code"] == "too_large"
    assert parses == []  # rejected on Content-Length, before Starlette parsed the body
    imports = await rows(owner_engine, "select 1 from pmo_imports where tenant_id = :t", t=tenant)
    assert imports == []


def test_import_limit_is_512_mib() -> None:
    assert uploads.IMPORT_MAX_BYTES == 512 * 1024 * 1024
    assert ImportUploadRoute.max_bytes == uploads.IMPORT_MAX_BYTES


async def test_upload_without_token_is_401(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]
) -> None:
    project = await seed_project(pmo_tenants[0])

    anonymous = await client.post(
        f"/projects/{project}/pmo/imports",
        data={"source_kind": "p6_xer"},
        files={"file": ("a.xer", xer_bytes(), "application/octet-stream")},
    )

    assert anonymous.status_code == 401


async def test_viewer_cannot_upload(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)

    response = await upload(
        client, token(tenant, "viewer"), project, "p6_xer", write(tmp_path, "a.xer", xer_bytes())
    )

    assert response.status_code == 403
    assert response.json()["code"] == "forbidden"
    imports = await rows(owner_engine, "select 1 from pmo_imports where tenant_id = :t", t=tenant)
    assert imports == []


async def test_upload_to_unknown_project_is_404(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID], tmp_path: Path
) -> None:
    response = await upload(
        client,
        token(pmo_tenants[0], CM),
        uuid.uuid4(),
        "p6_xer",
        write(tmp_path, "a.xer", xer_bytes()),
    )

    assert (response.status_code, response.json()["code"]) == (404, "project_not_found")


async def test_list_is_newest_first_and_light(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID], tmp_path: Path
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    ids = []
    for n in range(3):
        r = await upload(
            client,
            token(tenant, CM),
            project,
            "p6_xer",
            write(tmp_path, f"u{n}.xer", xer_bytes()),
        )
        ids.append(r.json()["import_id"])

    listing = await client.get(f"/projects/{project}/pmo/imports", headers=bearer(tenant, "viewer"))

    assert listing.status_code == 200
    assert [i["id"] for i in listing.json()] == list(reversed(ids))
    first = listing.json()[0]
    assert first["status"] == "queued"
    assert "report" not in first
    assert first["counts"] is None
    assert first["filenames"] == ["u2.xer"]


async def test_unknown_import_is_404(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]
) -> None:
    response = await client.get(f"/pmo/imports/{uuid.uuid4()}", headers=bearer(pmo_tenants[0], CM))

    assert (response.status_code, response.json()["code"]) == (404, "import_not_found")


# --- store_upload and sniff, below the API --------------------------------------------------


async def _new_import(session: AsyncSession, tenant: uuid.UUID, project: uuid.UUID) -> uuid.UUID:
    import_id = uuid.uuid4()
    await session.execute(
        text(
            "insert into pmo_imports (id, tenant_id, project_id, source_kind, created_by) "
            "values (:i, :t, :p, 'p6_xer', 'u')"
        ),
        {"i": import_id, "t": tenant, "p": project},
    )
    return import_id


async def test_store_upload_refuses_over_limit_without_storing(
    pmo_tenants: list[uuid.UUID], store: ObjectStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(uploads, "IMPORT_MAX_BYTES", 100)
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)

    with pytest.raises(PmoError) as exc:
        async with tenant_session(tenant) as session:
            imp = await _new_import(session, tenant, project)
            await uploads.store_upload(
                session,
                store,
                make_user(tenant),
                project,
                imp,
                "primary",
                UploadFile(io.BytesIO(xer_bytes(padding=500)), filename="a.xer"),
            )

    assert (exc.value.status, exc.value.code) == (413, "too_large")
    assert await store.keys(f"{tenant}/pmo/") == []


async def test_store_upload_race_on_unique_index_is_already_imported(
    pmo_tenants: list[uuid.UUID], store: ObjectStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two requests pass the duplicate check together: the unique index decides, and the
    loser's object is removed."""
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    user = make_user(tenant)
    data = xer_bytes()
    async with tenant_session(tenant) as session:
        first = await _new_import(session, tenant, project)
        await uploads.store_upload(
            session,
            store,
            user,
            project,
            first,
            "primary",
            UploadFile(io.BytesIO(data), filename="a.xer"),
        )

    async def never_found(*args: Any, **kwargs: Any) -> None:
        return None

    monkeypatch.setattr(uploads, "find_active_duplicate", never_found)  # both pass the check
    with pytest.raises(PmoError) as exc:
        async with tenant_session(tenant) as session:
            second = await _new_import(session, tenant, project)
            await uploads.store_upload(
                session,
                store,
                user,
                project,
                second,
                "primary",
                UploadFile(io.BytesIO(data), filename="b.xer"),
            )

    assert (exc.value.status, exc.value.code) == (409, "already_imported")
    assert exc.value.extra["existing_import_id"] == str(first)
    assert len(await store.keys(f"{tenant}/pmo/")) == 1


@pytest.mark.parametrize(
    ("head", "name", "expected"),
    [
        (b"ERMHDR\t20.12\n", "a.xer", "xer"),
        (b"\xef\xbb\xbfERMHDR\t20.12\n", "A.XER", "xer"),
        (b"NOTXER\n", "a.xer", None),
        (b"<?xml version='1.0'?><APIBusinessObjects/>", "a.xml", "xml"),
        (b"\xef\xbb\xbf<Project/>", "a.xml", "xml"),
        (b"hello", "a.xml", None),
        (b"a,b\n1,2\n", "a.csv", "csv"),
        (b"a\tb\n", "a.tsv", "csv"),
        (b"a b\n", "a.txt", "csv"),
        (b"a,b\x00\x01", "a.csv", None),
        ("a,b\n1,2\n".encode("utf-16"), "a.csv", "csv"),  # UTF-16 "Unicode Text" is text
        ("a,b\n1,2\n".encode("utf-16-le"), "a.csv", "csv"),
        ("a,b\n1,2\n".encode("utf-16-be"), "a.txt", "csv"),
        (b"a,b\n", "a.docx", None),
    ],
)
def test_sniff_text_formats(head: bytes, name: str, expected: str | None) -> None:
    assert uploads.sniff(head, name) == expected


def test_sniff_zip_family() -> None:
    zip_head = b"PK\x03\x04" + b"\x00" * 26
    assert uploads.sniff(zip_head, "a.zip") == "zip"
    assert uploads.sniff(zip_head + b"xl/workbook.xml", "a.xlsx") == "xlsx"
    assert uploads.sniff(zip_head, "a.xlsx", zip_names={"xl/workbook.xml"}) == "xlsx"
    assert uploads.sniff(zip_head, "a.xlsx", zip_names={"a.pdf"}) == "zip"
    assert uploads.sniff(zip_head, "a.csv") == "zip"  # the content decides, not the name


# --- the module licence ---------------------------------------------------------------------


@pytest.mark.real_licence
@pytest.mark.usefixtures("lic_tenants")
async def test_pmo_routes_guarded_by_pmo_module(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(state, "now", lambda: datetime(2027, 3, 4, 9, tzinfo=UTC))
    one_year = {"starts_on": "2027-01-01", "ends_on": "2027-12-31"}
    notices_only, pmo_only = pmo_tenants
    await accept(notices_only, modules=["notices_claims"], **one_year)
    await accept(pmo_only, modules=["pmo"], **one_year)
    blocked_project = await seed_project(notices_only)
    open_project = await seed_project(pmo_only)
    path = write(tmp_path, "a.xer", xer_bytes())

    for call in (
        client.get(
            f"/projects/{blocked_project}/pmo/settings", headers=bearer(notices_only, "viewer")
        ),
        client.get(
            f"/projects/{blocked_project}/pmo/imports", headers=bearer(notices_only, "viewer")
        ),
        client.get(f"/pmo/imports/{uuid.uuid4()}", headers=bearer(notices_only, "viewer")),
    ):
        denied = await call
        assert denied.status_code == 403
        assert denied.json()["code"] == "module_not_licensed"

    # the upload route is guarded too: its parent router carries the one guard
    upload_denied = await upload(
        client, token(notices_only, "admin"), blocked_project, "p6_xer", path
    )
    assert upload_denied.status_code == 403
    assert upload_denied.json()["code"] == "module_not_licensed"

    allowed = await client.get(
        f"/projects/{open_project}/pmo/settings", headers=bearer(pmo_only, "viewer")
    )
    listing = await client.get(
        f"/projects/{open_project}/pmo/imports", headers=bearer(pmo_only, "viewer")
    )
    assert allowed.status_code == 200
    assert (listing.status_code, listing.json()) == (200, [])


# --- refusals before the body is read -------------------------------------------------------


async def raw_post(path: str, headers: list[tuple[bytes, bytes]]) -> list[Any]:
    """POST through the ASGI app with a receive() that fails the test if the body is read."""
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "scheme": "http",
        "headers": [
            (b"content-type", b"multipart/form-data; boundary=b"),
            (b"content-length", b"1000"),
            *headers,
        ],
        "server": ("test", 80),
        "client": ("test", 1),
    }
    sent: list[Any] = []

    async def receive() -> dict[str, Any]:
        raise AssertionError("the request body was read")

    async def send(message: Any) -> None:
        sent.append(message)

    from app.main import create_app

    await create_app()(scope, receive, send)
    return sent


@pytest.mark.usefixtures("oidc_patched")
@pytest.mark.parametrize(("role", "status"), [("viewer", 403), (None, 401)])
async def test_refused_upload_never_reads_the_body(
    pmo_tenants: list[uuid.UUID], role: str | None, status: int
) -> None:
    headers = (
        []
        if role is None
        else [(b"authorization", f"Bearer {token(pmo_tenants[0], role)}".encode())]
    )

    sent = await raw_post(f"/projects/{uuid.uuid4()}/pmo/imports", headers)

    assert sent[0]["status"] == status


@pytest.mark.real_licence
@pytest.mark.usefixtures("lic_tenants", "oidc_patched")
async def test_unlicensed_upload_never_reads_the_body(
    pmo_tenants: list[uuid.UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(state, "now", lambda: datetime(2027, 3, 4, 9, tzinfo=UTC))
    tenant = pmo_tenants[0]
    await accept(tenant, modules=["notices_claims"], starts_on="2027-01-01", ends_on="2027-12-31")
    auth_header = (b"authorization", f"Bearer {token(tenant, 'admin')}".encode())

    sent = await raw_post(f"/projects/{uuid.uuid4()}/pmo/imports", [auth_header])

    assert sent[0]["status"] == 403
    assert b"module_not_licensed" in sent[1]["body"]


# --- request validation shape ---------------------------------------------------------------


async def test_missing_source_kind_and_bad_limit_are_detail_code_422(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)

    no_kind = await client.post(
        f"/projects/{project}/pmo/imports",
        headers=bearer(tenant, CM),
        files={"file": ("a.xer", xer_bytes(), "application/octet-stream")},
    )
    bad_limit = await client.get(
        f"/projects/{project}/pmo/imports?limit=0", headers=bearer(tenant, "viewer")
    )
    bad_field = await client.put(
        f"/projects/{project}/pmo/settings", headers=bearer(tenant, CM), json={"currency": 5}
    )

    for response in (no_kind, bad_limit, bad_field):
        assert response.status_code == 422
        assert response.json()["code"] == "invalid_option"
        assert isinstance(response.json()["detail"], str)


# --- an import whose job died ---------------------------------------------------------------


async def test_dead_job_import_is_failed_and_its_file_can_be_uploaded_again(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    path = write(tmp_path, "update.xer", xer_bytes())
    first = await upload(client, token(tenant, CM), project, "p6_xer", path)
    async with owner_engine.begin() as conn:  # the worker died on its last attempt
        await conn.execute(
            text("update pmo_imports set status = 'parsing' where tenant_id = any(:own)"),
            {"own": own_tenants()},
        )
        await conn.execute(
            text("update jobs set status = 'failed' where tenant_id = any(:own)"),
            {"own": own_tenants()},
        )

    again = await upload(client, token(tenant, CM), project, "p6_xer", path)

    assert again.status_code == 202, again.text
    old = await client.get(f"/pmo/imports/{first.json()['import_id']}", headers=bearer(tenant, CM))
    body = old.json()
    assert (body["status"], body["error_code"]) == ("failed", "interrupted")
    assert [f["active"] for f in body["files"]] == [False]
    assert body["report"]["counts"]["imported"] == 0  # a failed import has a report too
    [row] = await rows(
        owner_engine, "select status from pmo_imports where id = :i", i=first.json()["import_id"]
    )
    assert row.status == "failed"


async def test_live_import_still_blocks_the_same_file(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID], tmp_path: Path
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    path = write(tmp_path, "update.xer", xer_bytes())
    await upload(client, token(tenant, CM), project, "p6_xer", path)  # job still queued

    again = await upload(client, token(tenant, CM), project, "p6_xer", path)

    assert again.status_code == 409


# --- the imports summary and the list filters -----------------------------------------------


async def _seed_import(
    tenant: uuid.UUID,
    project: uuid.UUID,
    status: str,
    created_at: datetime,
    source_kind: str = "p6_xer",
    finished_at: datetime | None = None,
) -> uuid.UUID:
    """An import row with the given stored status and creation time (no job is queued)."""
    import_id = uuid.uuid4()
    async with tenant_session(tenant) as session:
        await session.execute(
            text(
                "insert into pmo_imports (id, tenant_id, project_id, source_kind, created_by, "
                "status, created_at, finished_at) values (:i, :t, :p, :k, 'u', :s, :c, :f)"
            ),
            {
                "i": import_id,
                "t": tenant,
                "p": project,
                "k": source_kind,
                "s": status,
                "c": created_at,
                "f": finished_at,
            },
        )
    return import_id


async def _seed_link(tenant: uuid.UUID, project: uuid.UUID, status: str) -> None:
    element = await seed_element(tenant, project, f"CE-{uuid.uuid4().hex[:6]}")
    await seed_link(tenant, project, f"A-{uuid.uuid4().hex[:6]}", element, status)


async def test_summary_counts_failed_by_shown_status_and_names_the_newest(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    old = datetime(2026, 3, 1, 9, tzinfo=UTC)
    new = datetime(2026, 3, 5, 9, tzinfo=UTC)
    # Stored "parsing" with no live job shows as failed (interrupted).
    await _seed_import(tenant, project, "parsing", old)
    newest = await _seed_import(tenant, project, "done", new)
    await _seed_link(tenant, project, "proposed")
    await _seed_link(tenant, project, "proposed")
    await _seed_link(tenant, project, "confirmed")

    response = await client.get(
        f"/projects/{project}/pmo/imports/summary", headers=bearer(tenant, "viewer")
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["failed"], body["links_proposed"]) == (1, 2)
    assert body["last"]["id"] == str(newest)
    assert body["last"]["status"] == "done"


async def test_summary_of_an_empty_project_is_null_and_zeros(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)

    response = await client.get(
        f"/projects/{project}/pmo/imports/summary", headers=bearer(tenant, "viewer")
    )

    assert response.status_code == 200, response.text
    assert response.json() == {
        "last": None,
        "last_day": None,
        "failed": 0,
        "links_proposed": 0,
        "by_source": {},
    }


async def test_summary_names_each_sources_latest_import_and_last_success(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)

    def day(d: int) -> datetime:
        return datetime(2026, 3, d, 9, tzinfo=UTC)

    done_p6 = await _seed_import(tenant, project, "done", day(1), "p6_xer", day(1))
    # The newer P6 import failed: it is the latest, the earlier one the last success.
    failed_p6 = await _seed_import(tenant, project, "failed", day(3), "p6_xer")
    erp_old = await _seed_import(tenant, project, "done", day(2), "erp", day(2))
    erp_new = await _seed_import(tenant, project, "done", day(4), "erp", None)
    await _seed_import(tenant, project, "failed", day(5), "unifier")

    response = await client.get(
        f"/projects/{project}/pmo/imports/summary", headers=bearer(tenant, "viewer")
    )

    assert response.status_code == 200, response.text
    by = response.json()["by_source"]
    assert set(by) == {"p6_xer", "erp", "unifier"}
    assert by["p6_xer"]["last"]["id"] == str(failed_p6)
    assert by["p6_xer"]["last"]["status"] == "failed"
    assert by["p6_xer"]["last_done_at"].startswith("2026-03-01")
    assert by["erp"]["last"]["id"] == str(erp_new)
    # A done import without a finish time counts from its creation.
    assert by["erp"]["last_done_at"].startswith("2026-03-04")
    assert by["unifier"]["last_done_at"] is None
    # The older imports of each kind are not shown as the latest.
    assert {done_p6, erp_old}.isdisjoint({uuid.UUID(b["last"]["id"]) for b in by.values()})


async def test_list_status_filter_uses_the_shown_status(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    stored_parsing = await _seed_import(
        tenant, project, "parsing", datetime(2026, 3, 1, tzinfo=UTC)
    )
    done = await _seed_import(tenant, project, "done", datetime(2026, 3, 2, tzinfo=UTC))
    headers = bearer(tenant, "viewer")

    failed = await client.get(f"/projects/{project}/pmo/imports?status=failed", headers=headers)
    finished = await client.get(f"/projects/{project}/pmo/imports?status=done", headers=headers)
    parsing = await client.get(f"/projects/{project}/pmo/imports?status=parsing", headers=headers)

    assert [i["id"] for i in failed.json()] == [str(stored_parsing)]
    assert [i["id"] for i in finished.json()] == [str(done)]
    assert parsing.json() == []  # the stored status is not what is shown


async def test_list_date_range_is_in_the_company_time_zone(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    # 22:30 UTC on the 10th is 01:30 on the 11th in the company zone (Asia/Riyadh, UTC+3).
    late = await _seed_import(tenant, project, "done", datetime(2026, 3, 10, 22, 30, tzinfo=UTC))
    early = await _seed_import(tenant, project, "done", datetime(2026, 3, 9, 12, tzinfo=UTC))
    headers = bearer(tenant, "viewer")
    base = f"/projects/{project}/pmo/imports"

    on_11 = await client.get(f"{base}?from=2026-03-11&to=2026-03-11", headers=headers)
    on_10 = await client.get(f"{base}?from=2026-03-10&to=2026-03-10", headers=headers)
    from_9 = await client.get(f"{base}?from=2026-03-09", headers=headers)
    to_9 = await client.get(f"{base}?to=2026-03-09", headers=headers)

    assert [i["id"] for i in on_11.json()] == [str(late)]
    assert on_10.json() == []
    assert [i["id"] for i in from_9.json()] == [str(late), str(early)]
    assert [i["id"] for i in to_9.json()] == [str(early)]


async def test_summary_failed_count_follows_the_date_range_but_last_does_not(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    await _seed_import(tenant, project, "failed", datetime(2026, 3, 1, 9, tzinfo=UTC))
    await _seed_import(tenant, project, "failed", datetime(2026, 3, 10, 22, 30, tzinfo=UTC))
    newest = await _seed_import(tenant, project, "done", datetime(2026, 3, 12, 9, tzinfo=UTC))
    base = f"/projects/{project}/pmo/imports/summary"
    headers = bearer(tenant, "viewer")

    wide = await client.get(base, headers=headers)
    narrow = await client.get(f"{base}?from=2026-03-11&to=2026-03-11", headers=headers)

    assert wide.json()["failed"] == 2
    # 22:30 UTC on the 10th is the 11th in the company zone.
    assert narrow.json()["failed"] == 1
    assert narrow.json()["last"]["id"] == str(newest)


async def test_summary_last_day_is_in_the_company_time_zone(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    # 22:30 UTC on the 10th is 01:30 on the 11th in the company zone (Asia/Riyadh, UTC+3).
    await _seed_import(tenant, project, "done", datetime(2026, 3, 10, 22, 30, tzinfo=UTC))

    response = await client.get(
        f"/projects/{project}/pmo/imports/summary", headers=bearer(tenant, "viewer")
    )

    assert response.status_code == 200, response.text
    assert response.json()["last_day"] == "2026-03-11"


async def test_list_status_filter_with_a_limit_below_the_matches(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID]
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)

    def day(d: int) -> datetime:
        return datetime(2026, 3, d, 9, tzinfo=UTC)

    done = [await _seed_import(tenant, project, "done", day(d)) for d in (1, 3, 5)]
    stored_failed = await _seed_import(tenant, project, "failed", day(2))
    died = await _seed_import(tenant, project, "parsing", day(4))  # no live job: shows failed
    await _seed_import(tenant, project, "failed", day(6))
    newest_failed = await _seed_import(tenant, project, "queued", day(7))  # no job either
    headers = bearer(tenant, "viewer")
    base = f"/projects/{project}/pmo/imports"

    two_done = await client.get(f"{base}?status=done&limit=2", headers=headers)
    three_failed = await client.get(f"{base}?status=failed&limit=3", headers=headers)
    summary = await client.get(f"{base}/summary", headers=headers)

    # newest first, cut at the limit, and only rows that show the status asked for
    assert [i["id"] for i in two_done.json()] == [str(done[2]), str(done[1])]
    failed_ids = [i["id"] for i in three_failed.json()]
    assert len(failed_ids) == 3
    assert failed_ids[0] == str(newest_failed)
    assert failed_ids[2] == str(died)
    assert str(stored_failed) not in failed_ids
    assert {i["status"] for i in three_failed.json()} == {"failed"}
    # the cards count every one of them
    assert summary.json()["failed"] == 4
