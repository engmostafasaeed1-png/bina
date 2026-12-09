"""The draw pack: a ZIP with the English and Arabic reports and the files, on real rows."""

import io
import uuid
import zipfile
from datetime import datetime
from typing import Any

import httpx
import pytest
from docx import Document
from docx.oxml.ns import qn
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import tenant_session
from app.documents.storage import ObjectStore
from app.escrow import pack as pack_module
from app.escrow.pack import build_pack
from tests.escrow.helpers import MANAGER, escrow_project, share_stage
from tests.escrow.test_progress import _update as import_update
from tests.pmo.conftest import bearer

pytestmark = pytest.mark.usefixtures("oidc_patched", "pmo_tenants")

PDF = "application/pdf"
WBS = [("T", None, "Tower"), ("T1", "T", "Foundations")]


async def _upload(
    client: httpx.AsyncClient,
    tenant: uuid.UUID,
    project: uuid.UUID,
    kind: str,
    name: str,
    data: bytes,
) -> str:
    r = await client.post(
        f"/projects/{project}/escrow/files",
        headers=bearer(tenant, MANAGER),
        data={"kind": kind},
        files={"file": (name, data, PDF)},
    )
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


async def _certificate(
    client: httpx.AsyncClient, tenant: uuid.UUID, project: uuid.UUID, file_id: str | None
) -> str:
    r = await client.post(
        f"/projects/{project}/escrow/certificates",
        headers=bearer(tenant, MANAGER),
        json={
            "issued_on": "2026-06-01",
            "issued_by": "Engineer",
            "certified_pct": "25",
            "file_id": file_id,
        },
    )
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


async def _draw(
    client: httpx.AsyncClient, tenant: uuid.UUID, project: uuid.UUID, stage: str, **body: Any
) -> str:
    r = await client.post(
        f"/projects/{project}/escrow/draws",
        headers=bearer(tenant, MANAGER),
        json={"stage_id": stage, "requested_amount": "1000", **body},
    )
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


async def _pack(tenant: uuid.UUID, store: ObjectStore, draw: str) -> tuple[str, bytes]:
    async with tenant_session(tenant) as session:
        return await build_pack(session, store, uuid.UUID(draw))


def _zip(data: bytes) -> zipfile.ZipFile:
    return zipfile.ZipFile(io.BytesIO(data))


def _text(zf: zipfile.ZipFile, name: str) -> str:
    return "\n".join(p.text for p in Document(io.BytesIO(zf.read(name))).paragraphs)


async def test_pack_contains_reports_and_files(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project, stages = await escrow_project(
        client, owner_engine, store, tenant, [share_stage("Foundations", "20", "40")]
    )
    cert_file = await _upload(client, tenant, project, "certificate", "cert.pdf", b"CERT")
    evidence_file = await _upload(client, tenant, project, "evidence", "photo.pdf", b"PHOTO")
    cert = await _certificate(client, tenant, project, cert_file)
    doc = uuid.uuid4()
    await store.put(f"docs/{doc}", b"%PDF-contract", PDF)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "insert into documents (id, tenant_id, title, kind, storage_key, sha256, "
                "size_bytes, page_count, has_text_layer, uploaded_by) values (:d, :t, 'Permit', "
                "'contract', :k, :h, 1, 1, true, 'u')"
            ),
            {"d": doc, "t": tenant, "k": f"docs/{doc}", "h": doc.hex + doc.hex},
        )
        contract = (
            await conn.execute(
                text(
                    "insert into contracts (tenant_id, project_id, title, form, "
                    "governing_language, governing_law, is_main) values (:t, :p, 'C', "
                    "'fidic_1999_red', 'en', 'SA', true) returning id"
                ),
                {"t": tenant, "p": project},
            )
        ).scalar_one()
        await conn.execute(
            text(
                "insert into contract_documents (tenant_id, contract_id, document_id, role) "
                "values (:t, :c, :d, 'general_conditions')"
            ),
            {"t": tenant, "c": contract, "d": doc},
        )
    draw = await _draw(
        client,
        tenant,
        project,
        stages[0]["id"],
        certificate_ids=[cert],
        evidence=[{"file_id": evidence_file}, {"document_id": str(doc)}],
    )

    filename, data = await _pack(tenant, store, draw)

    assert filename == "escrow-draw-TWR-1.zip"
    zf = _zip(data)
    assert sorted(zf.namelist()) == [
        "certificates/cert.pdf",
        "evidence/Permit.pdf",
        "evidence/photo.pdf",
        "report-ar.docx",
        "report-en.docx",
    ]
    assert zf.read("certificates/cert.pdf") == b"CERT"
    assert zf.read("evidence/photo.pdf") == b"PHOTO"
    assert zf.read("evidence/Permit.pdf") == b"%PDF-contract"
    english = _text(zf, "report-en.docx")
    assert "WAFI-2026-001" in english and "Foundations" in english and "Tower" in english
    arabic = Document(io.BytesIO(zf.read("report-ar.docx")))
    paragraphs = [p for p in arabic.paragraphs if p.text]
    assert paragraphs and all(
        p._p.pPr is not None and p._p.pPr.find(qn("w:bidi")) is not None for p in paragraphs
    )
    assert "WAFI-2026-001" in "\n".join(p.text for p in paragraphs)

    served = await client.get(f"/escrow/draws/{draw}/pack", headers=bearer(tenant, MANAGER))
    assert served.status_code == 200
    assert served.headers["content-type"] == "application/zip"
    assert served.headers["cache-control"] == "no-store"
    assert served.headers["x-content-type-options"] == "nosniff"
    assert "escrow-draw-TWR-1.zip" in served.headers["content-disposition"]
    assert sorted(_zip(served.content).namelist()) == sorted(zf.namelist())
    assert served.headers["content-length"] == str(len(served.content))


async def test_pack_is_not_served_to_a_non_employer(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project, stages = await escrow_project(
        client, owner_engine, store, tenant, [share_stage("A", "20", "40")]
    )
    draw = await _draw(client, tenant, project, stages[0]["id"])
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update projects set contract_role = 'contractor' where id = :p"), {"p": project}
        )
    r = await client.get(f"/escrow/draws/{draw}/pack", headers=bearer(tenant, MANAGER))
    assert r.status_code == 404 and r.json()["code"] == "escrow_not_available"


async def test_pack_progress_uses_frozen_update(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project, stages = await escrow_project(
        client, owner_engine, store, tenant, [share_stage("Foundations", "20", "40")]
    )
    await import_update(
        owner_engine, tenant, project, datetime(2026, 3, 1), WBS, [("A", "T1", "31", "100")]
    )
    draw = await _draw(client, tenant, project, stages[0]["id"])
    await import_update(
        owner_engine, tenant, project, datetime(2026, 4, 1), WBS, [("A", "T1", "77", "100")]
    )

    _, data = await _pack(tenant, store, draw)

    for name in ("report-en.docx", "report-ar.docx"):
        report = _text(_zip(data), name)
        assert "31%" in report
        assert "77%" not in report
    english = _text(_zip(data), "report-en.docx")
    assert "1 Mar 2026" in english  # the frozen update's data date, Hijri beside it
    assert "Foundations" in english


async def test_pack_template_text_without_ai(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project, stages = await escrow_project(
        client, owner_engine, store, tenant, [share_stage("Foundations", "20", "40")]
    )
    await import_update(
        owner_engine, tenant, project, datetime(2026, 3, 1), WBS, [("A", "T1", "31", "100")]
    )
    cert = await _certificate(client, tenant, project, None)
    draw = await _draw(client, tenant, project, stages[0]["id"], certificate_ids=[cert])

    _, data = await _pack(tenant, store, draw)

    english = _text(_zip(data), "report-en.docx")
    assert "Construction of Tower has reached 31% according to the schedule update of" in english
    assert "The certified progress is 25% (Engineer, " in english
    assert "This request is for stage “Foundations”." in english
    arabic = _text(_zip(data), "report-ar.docx")
    assert "Tower" in arabic and "31%" in arabic and "Foundations" in arabic

    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update escrow_draws set report_text_en = 'Own words.' where id = :d"),
            {"d": draw},
        )
    _, again = await _pack(tenant, store, draw)
    assert "Own words." in _text(_zip(again), "report-en.docx")
    assert "has reached" not in _text(_zip(again), "report-en.docx")


async def test_duplicate_file_names_numbered(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project, stages = await escrow_project(
        client, owner_engine, store, tenant, [share_stage("A", "20", "40")]
    )
    files = [
        await _upload(client, tenant, project, "evidence", "site.pdf", bytes([n])) for n in range(3)
    ]
    draw = await _draw(
        client, tenant, project, stages[0]["id"], evidence=[{"file_id": f} for f in files]
    )

    _, data = await _pack(tenant, store, draw)

    zf = _zip(data)
    names = sorted(n for n in zf.namelist() if n.startswith("evidence/"))
    assert names == ["evidence/site (2).pdf", "evidence/site (3).pdf", "evidence/site.pdf"]
    assert sorted(zf.read(n) for n in names) == [bytes([0]), bytes([1]), bytes([2])]


async def test_unsafe_file_names_are_neutralised(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project, stages = await escrow_project(
        client, owner_engine, store, tenant, [share_stage("A", "20", "40")]
    )
    files = [
        await _upload(client, tenant, project, "evidence", "../../x.pdf", b"1"),
        await _upload(client, tenant, project, "evidence", "..\\..\\y.pdf", b"2"),
        await _upload(client, tenant, project, "evidence", "..", b"3"),
    ]
    draw = await _draw(
        client, tenant, project, stages[0]["id"], evidence=[{"file_id": f} for f in files]
    )

    _, data = await _pack(tenant, store, draw)

    evidence = [n for n in _zip(data).namelist() if n.startswith("evidence/")]
    assert len(evidence) == 3
    for name in evidence:
        leaf = name.removeprefix("evidence/")
        assert "/" not in leaf and "\\" not in leaf and ".." not in leaf and leaf
    assert "evidence/x.pdf" in evidence and "evidence/y.pdf" in evidence


def _tables(zf: zipfile.ZipFile, name: str) -> list[list[list[str]]]:
    doc = Document(io.BytesIO(zf.read(name)))
    return [[[c.text for c in row.cells] for row in t.rows] for t in doc.tables]


async def test_pack_progress_is_a_table(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project, stages = await escrow_project(
        client, owner_engine, store, tenant, [share_stage("Foundations", "20", "40")]
    )
    await import_update(
        owner_engine, tenant, project, datetime(2026, 3, 1), WBS, [("A", "T1", "31", "100")]
    )
    cert = await _certificate(client, tenant, project, None)
    draw = await _draw(client, tenant, project, stages[0]["id"], certificate_ids=[cert])

    _, data = await _pack(tenant, store, draw)

    zf = _zip(data)
    progress, certificates = _tables(zf, "report-en.docx")
    assert progress == [["Scope", "Name", "Expected %"], ["T", "Tower", "31%"]]
    assert certificates[0] == ["Scope", "Certified %", "Issued by", "Date"]
    assert certificates[1][:3] == ["Whole project", "25%", "Engineer"]
    assert _tables(zf, "report-ar.docx")[0][1][1:] == ["Tower", "31%"]
    arabic = Document(io.BytesIO(zf.read("report-ar.docx")))
    assert all(t._tbl.tblPr.find(qn("w:bidiVisual")) is not None for t in arabic.tables)
    assert all(
        t._tbl.tblPr.find(qn("w:bidiVisual")) is None
        for t in Document(io.BytesIO(zf.read("report-en.docx"))).tables
    )


async def test_pack_certified_uses_linked_certificate(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project, stages = await escrow_project(
        client, owner_engine, store, tenant, [share_stage("Foundations", "20", "40")]
    )
    linked = await _certificate(client, tenant, project, None)
    unlinked_draw = await _draw(client, tenant, project, stages[0]["id"])
    await client.patch(
        f"/escrow/draws/{unlinked_draw}",
        headers=bearer(tenant, MANAGER),
        json={"certificate_ids": [linked]},
    )
    newer = await client.post(
        f"/projects/{project}/escrow/certificates",
        headers=bearer(tenant, MANAGER),
        json={"issued_on": "2026-07-01", "issued_by": "Later", "certified_pct": "90"},
    )
    assert newer.status_code == 201

    _, data = await _pack(tenant, store, unlinked_draw)

    english = _text(_zip(data), "report-en.docx")
    assert "The certified progress is 25% (Engineer, " in english
    assert "90%" not in english and "Later" not in english


async def test_pack_without_linked_certificate_omits_the_clause(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project, stages = await escrow_project(
        client, owner_engine, store, tenant, [share_stage("Foundations", "20", "40")]
    )
    await _certificate(client, tenant, project, None)  # on the account, not on the draw
    draw = await _draw(client, tenant, project, stages[0]["id"])

    _, data = await _pack(tenant, store, draw)

    assert "certified progress" not in _text(_zip(data), "report-en.docx")


async def test_project_delete_with_draw_on_p6_update(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = pmo_tenants[0]
    project, stages = await escrow_project(
        client, owner_engine, store, tenant, [share_stage("Foundations", "20", "40")]
    )
    await import_update(
        owner_engine, tenant, project, datetime(2026, 3, 1), WBS, [("A", "T1", "31", "100")]
    )
    await _draw(client, tenant, project, stages[0]["id"])

    async with owner_engine.begin() as conn:
        await conn.execute(text("delete from projects where id = :p"), {"p": project})
        left = await conn.execute(
            text("select count(*) from escrow_draws where tenant_id = :t"), {"t": tenant}
        )
    assert left.scalar_one() == 0


async def test_pack_over_the_size_cap_is_refused_before_reading_files(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ruling R26: a pack whose files total more than the cap (200 MB) is refused clearly."""
    tenant = pmo_tenants[0]
    project, stages = await escrow_project(
        client, owner_engine, store, tenant, [share_stage("Foundations", "20", "40")]
    )
    cert_file = await _upload(client, tenant, project, "certificate", "cert.pdf", b"CERT")
    evidence_file = await _upload(client, tenant, project, "evidence", "photo.pdf", b"PHOTO")
    cert = await _certificate(client, tenant, project, cert_file)
    draw = await _draw(
        client,
        tenant,
        project,
        stages[0]["id"],
        certificate_ids=[cert],
        evidence=[{"file_id": evidence_file}],
    )
    assert pack_module.PACK_MAX_BYTES == 200 * 1024 * 1024
    monkeypatch.setattr(pack_module, "PACK_MAX_BYTES", 8)  # the files are 4 + 5 bytes
    read: list[str] = []
    original = store.get

    async def counting_get(key: str) -> bytes:
        read.append(key)
        return await original(key)

    monkeypatch.setattr(store, "get", counting_get)
    r = await client.get(f"/escrow/draws/{draw}/pack", headers=bearer(tenant, MANAGER))
    assert (r.status_code, r.json()["code"]) == (422, "pack_too_large")
    assert read == []
    monkeypatch.setattr(pack_module, "PACK_MAX_BYTES", 9)
    ok = await client.get(f"/escrow/draws/{draw}/pack", headers=bearer(tenant, MANAGER))
    assert ok.status_code == 200
