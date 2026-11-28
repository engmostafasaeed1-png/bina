"""The Aconex mail register and the zip of PDFs through upload and the worker."""

import dataclasses
import io
import os
import uuid
import zipfile
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.documents import intake
from app.documents.storage import ObjectStore
from app.pmo import mail, runner
from app.worker.handlers import WorkerContext
from evals.pmo.synth import (
    MAIL_ORGS,
    SynthMail,
    SynthMailSet,
    aconex_mail_set,
    aconex_register,
    aconex_zip,
    pdf_bytes,
)
from tests.pmo.conftest import bearer, drain_jobs, own_tenants, seed_project, token, upload

CM = "contracts_manager"
ALICE = "alice"


async def rows(owner_engine: AsyncEngine, sql: str, **params: Any) -> list[Any]:
    async with owner_engine.connect() as conn:
        return list((await conn.execute(text(sql), params)).all())


async def set_own_organisation(
    client: httpx.AsyncClient, tenant: uuid.UUID, project: uuid.UUID, name: str | None
) -> None:
    response = await client.put(
        f"/projects/{project}/pmo/settings",
        headers=bearer(tenant, CM),
        json={"own_organisation": name},
    )
    assert response.status_code == 200, response.text


async def shown(
    client: httpx.AsyncClient, tenant: uuid.UUID, import_id: str, role: str = "project_user"
) -> dict[str, Any]:
    """The import as a reader who may upload sees it (a viewer gets no mapping proposal)."""
    response = await client.get(f"/pmo/imports/{import_id}", headers=bearer(tenant, role))
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def run_mail_import(
    client: httpx.AsyncClient,
    ctx: WorkerContext,
    tenant: uuid.UUID,
    project: uuid.UUID,
    register: Path | None = None,
    attachments: Path | None = None,
    **options: Any,
) -> dict[str, Any]:
    """Upload, run the worker, confirm the column mapping when asked for it, return the import."""
    response = await upload(
        client,
        token(tenant, CM, sub=ALICE),
        project,
        "aconex",
        register,
        attachments=attachments,
        **options,
    )
    assert response.status_code == 202, response.text
    import_id = str(response.json()["import_id"])
    await drain_jobs(ctx)
    body = await shown(client, tenant, import_id)
    if body["status"] == "needs_mapping":
        put = await client.put(
            f"/pmo/imports/{import_id}/mapping",
            headers=bearer(tenant, CM, sub=ALICE),
            json={"mapping": body["mapping_proposal"]["mapping"], "value_maps": {}},
        )
        assert put.status_code == 200, put.text
        await drain_jobs(ctx)
        body = await shown(client, tenant, import_id)
    return body


def expected_direction(mail_item: SynthMail, own: str | None) -> str:
    def norm(value: str) -> str:
        return " ".join(value.casefold().split())

    if own is None:
        return "other"
    if norm(mail_item.from_org) == norm(own):
        return "outgoing"
    if norm(own) in {norm(o) for o in mail_item.to_orgs}:
        return "incoming"
    return "other"


async def mail_rows(owner_engine: AsyncEngine, project: uuid.UUID) -> dict[str, Any]:
    found = await rows(
        owner_engine,
        "select * from mail_items where project_id = :p order by mail_number",
        p=project,
    )
    return {r.mail_number: r for r in found}


def with_mails(mailset: SynthMailSet, **changes: dict[int, Any]) -> SynthMailSet:
    """A copy of ``mailset`` where mail ``i`` (1-based) takes ``changes[field][i]``."""
    mails = list(mailset.mails)
    for field, by_index in changes.items():
        for index, value in by_index.items():
            mails[index - 1] = dataclasses.replace(mails[index - 1], **{field: value})
    return dataclasses.replace(mailset, mails=tuple(mails))


# --- the register ----------------------------------------------------------------------


async def test_register_import_counts_and_categories(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    mailset = aconex_mail_set(24)
    await set_own_organisation(client, tenant, project, mailset.own_organisation)
    register = aconex_register(tmp_path / "register.csv", mailset)

    done = await run_mail_import(client, worker_ctx, tenant, project, register)

    assert done["status"] == "done", done
    assert done["report"]["counts"] == {
        "imported": 24,
        "updated": 0,
        "unchanged": 0,
        "skipped": 0,
        "unmapped": 0,
    }
    assert done["report"]["warnings"] == []
    found = await mail_rows(owner_engine, project)
    assert len(found) == 24
    for mail_item in mailset.mails:
        row = found[mail_item.mail_number]
        assert row.category == mail_item.category
        assert row.mail_type_raw == mail_item.mail_type
        assert row.direction == expected_direction(mail_item, mailset.own_organisation)
        assert row.subject == mail_item.subject
        assert row.from_org == mail_item.from_org
        assert list(row.to_users) == list(mail_item.to_users)
        assert list(row.to_orgs) == list(mail_item.to_orgs)
        assert list(row.cc) == list(mail_item.cc)
        assert row.sent_on == mail_item.sent_at.date()
        assert row.sent_at == mail_item.sent_at
        assert row.response_required_by == mail_item.response_required_by
        assert row.status_raw == mail_item.status
        assert str(row.first_import_id) == done["id"] == str(row.last_import_id)
    assert {r.direction for r in found.values()} == {"incoming", "outgoing"}


async def test_register_in_xlsx(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    mailset = aconex_mail_set(10)
    register = aconex_register(tmp_path / "register.xlsx", mailset, fmt="xlsx")

    done = await run_mail_import(client, worker_ctx, tenant, project, register)

    assert done["status"] == "done", done
    assert done["report"]["counts"]["imported"] == 10
    assert len(await mail_rows(owner_engine, project)) == 10


async def test_reimport_updates_not_duplicates(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    mailset = aconex_mail_set(24)
    first = await run_mail_import(
        client, worker_ctx, tenant, project, aconex_register(tmp_path / "one.csv", mailset)
    )
    changed = with_mails(mailset, status={5: "Superseded"})

    second = await run_mail_import(
        client, worker_ctx, tenant, project, aconex_register(tmp_path / "two.csv", changed)
    )

    assert second["status"] == "done", second
    assert second["report"]["counts"] == {
        "imported": 0,
        "updated": 1,
        "unchanged": 23,
        "skipped": 0,
        "unmapped": 0,
    }
    found = await mail_rows(owner_engine, project)
    assert len(found) == 24
    assert found["PRJ-COR-0005"].status_raw == "Superseded"
    assert str(found["PRJ-COR-0005"].last_import_id) == second["id"]
    assert str(found["PRJ-COR-0005"].first_import_id) == first["id"]
    assert {str(r.last_import_id) for n, r in found.items() if n != "PRJ-COR-0005"} == {first["id"]}


async def test_unknown_mail_type_unmapped_and_other(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    odd = ["PRJ-COR-9001", "Pigeon Post", "Odd", "a@x.test", "Org", "", "", "", "01/02/2025 10:00"]
    odd += ["", "", "", "Open", ""]
    register = aconex_register(tmp_path / "register.csv", aconex_mail_set(6), extra_rows=[odd])

    done = await run_mail_import(client, worker_ctx, tenant, project, register)

    assert done["status"] == "done", done
    assert done["report"]["counts"]["imported"] == 7
    assert done["report"]["counts"]["unmapped"] == 1
    assert done["report"]["unmapped"] == [
        {"field": "mail_type", "value": "Pigeon Post", "count": 1}
    ]
    row = (await mail_rows(owner_engine, project))["PRJ-COR-9001"]
    assert (row.category, row.mail_type_raw) == ("other", "Pigeon Post")


async def test_register_skips_bad_rows_with_reasons(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    base = [
        "Letter",
        "S",
        "u@x.test",
        "Org",
        "",
        "",
        "",
        "01/02/2025 10:00",
        "",
        "",
        "",
        "Open",
        "",
    ]

    def row(number: str, **cells: str) -> list[str]:
        values = [number, *base]
        for index, value in cells.items():
            values[int(index.removeprefix("c"))] = value
        return values

    long_cell = "x" * 40_000
    register = aconex_register(
        tmp_path / "register.csv",
        aconex_mail_set(3),
        extra_rows=[
            row("PRJ-COR-7001"),
            row(""),  # no number
            row("PRJ-COR-7002", c8="not a date"),  # sent date unreadable
            row("PRJ-COR-7003", c8=""),  # no sent date: a mail has a date
            row(" prj-cor-7001 "),  # the same number as the first row, written differently
            row("PRJ-COR-7004", c6=long_cell),  # a cell no spreadsheet could hold
            row("PRJ-COR-7005"),
        ],
    )

    done = await run_mail_import(client, worker_ctx, tenant, project, register)

    assert done["status"] == "done", done
    report = done["report"]
    assert report["counts"]["imported"] == 3 + 2
    assert report["counts"]["skipped"] == 5
    assert report["skipped_by_reason"] == {
        "missing_required": 2,
        "bad_date": 1,
        "duplicate_in_file": 1,
        "cell_too_long": 1,
    }
    assert {r["row"]: r["code"] for r in report["skipped_rows"]} == {
        2 + 3 + 1: "missing_required",
        2 + 3 + 2: "bad_date",
        2 + 3 + 3: "missing_required",
        2 + 3 + 4: "duplicate_in_file",
        2 + 3 + 5: "cell_too_long",
    }
    stored = set(await mail_rows(owner_engine, project))
    assert {"PRJ-COR-7001", "PRJ-COR-7005"} <= stored
    assert stored.isdisjoint({"PRJ-COR-7002", "PRJ-COR-7003", "PRJ-COR-7004"})


async def test_direction_from_own_organisation_and_recomputed_on_settings_change(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    mailset = aconex_mail_set(24)
    done = await run_mail_import(
        client, worker_ctx, tenant, project, aconex_register(tmp_path / "r.csv", mailset)
    )
    assert done["report"]["warnings"] == ["own_organisation_not_set"]
    assert {r.direction for r in (await mail_rows(owner_engine, project)).values()} == {"other"}

    # the name is compared in NFKC, case-folded, whitespace-collapsed form
    await set_own_organisation(client, tenant, project, "  BINA   contracting ")
    found = await mail_rows(owner_engine, project)
    assert {n: r.direction for n, r in found.items()} == {
        m.mail_number: expected_direction(m, mailset.own_organisation) for m in mailset.mails
    }
    assert {"incoming", "outgoing"} <= {r.direction for r in found.values()}

    other_org = MAIL_ORGS[2]
    await set_own_organisation(client, tenant, project, other_org)
    found = await mail_rows(owner_engine, project)
    assert {n: r.direction for n, r in found.items()} == {
        m.mail_number: expected_direction(m, other_org) for m in mailset.mails
    }
    assert "other" in {r.direction for r in found.values()}

    await set_own_organisation(client, tenant, project, None)
    found = await mail_rows(owner_engine, project)
    assert {r.direction for r in found.values()} == {"other"}


async def test_settings_change_without_new_organisation_leaves_directions(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    mailset = aconex_mail_set(12)
    await set_own_organisation(client, tenant, project, mailset.own_organisation)
    await run_mail_import(
        client, worker_ctx, tenant, project, aconex_register(tmp_path / "r.csv", mailset)
    )
    before = await rows(owner_engine, "select id, updated_at from mail_items order by id")

    response = await client.put(
        f"/projects/{project}/pmo/settings",
        headers=bearer(tenant, CM),
        json={"own_organisation": mailset.own_organisation, "currency": "SAR"},
    )

    assert response.status_code == 200
    assert await rows(owner_engine, "select id, updated_at from mail_items order by id") == before


def thread_mailset() -> SynthMailSet:
    base = aconex_mail_set(12, triggers=())
    return with_mails(
        base,
        in_reply_to={
            2: "PRJ-COR-0001",
            3: "ＰＲＪ-COR-0002",  # full-width letters: NFKC
            5: "PRJ-COR-0004",
            6: "PRJ-COR-0007",
            7: "prj-cor-0006",  # a cycle with 6
            8: "PRJ-COR-0008",  # a reply to itself
            9: " ghost-1 ",  # a mail that is not in the register
            10: "PRJ-COR-0009",
            11: "PRJ-COR-0001",
            12: None,
        },
        thread_ref={4: "THREAD-A", 11: "T-X"},
        mail_number={3: " prj-cor-0003 "},
    )


async def test_thread_root_from_in_reply_to_chain_and_cycle_safe(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)

    done = await run_mail_import(
        client,
        worker_ctx,
        tenant,
        project,
        aconex_register(tmp_path / "r.csv", thread_mailset()),
    )

    assert done["status"] == "done", done
    found = await mail_rows(owner_engine, project)
    roots = {n.removeprefix("PRJ-COR-"): r.thread_root for n, r in found.items()}
    assert roots == {
        "0001": "PRJ-COR-0001",  # no reply, no thread: its own number
        "0002": "PRJ-COR-0001",
        "0003": "PRJ-COR-0001",  # two hops, number and reference normalised
        "0004": "THREAD-A",  # a thread reference wins
        "0005": "THREAD-A",  # a reply to a mail that has one
        "0006": "PRJ-COR-0006",  # a cycle: one root for every member
        "0007": "PRJ-COR-0006",
        "0008": "PRJ-COR-0008",
        "0009": "GHOST-1",  # the chain ends at a mail that is not there
        "0010": "GHOST-1",
        "0011": "T-X",
        "0012": "PRJ-COR-0012",
    }
    assert found["PRJ-COR-0003"].in_reply_to == "PRJ-COR-0002"
    assert found["PRJ-COR-0009"].in_reply_to == "GHOST-1"
    assert found["PRJ-COR-0004"].thread_ref == "THREAD-A"


async def test_thread_root_recomputed_when_the_parent_arrives_later(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    full = aconex_mail_set(4, triggers=())
    chain = with_mails(
        full,
        in_reply_to={1: None, 2: "PRJ-COR-0001", 3: "PRJ-COR-0002", 4: None},
        thread_ref={1: "T-1"},
    )
    early = dataclasses.replace(chain, mails=chain.mails[1:3])
    await run_mail_import(
        client, worker_ctx, tenant, project, aconex_register(tmp_path / "a.csv", early)
    )
    found = await mail_rows(owner_engine, project)
    assert {r.thread_root for r in found.values()} == {"PRJ-COR-0001"}

    await run_mail_import(
        client, worker_ctx, tenant, project, aconex_register(tmp_path / "b.csv", chain)
    )

    found = await mail_rows(owner_engine, project)
    assert [found[f"PRJ-COR-000{i}"].thread_root for i in (1, 2, 3, 4)] == [
        "T-1",
        "T-1",
        "T-1",
        "PRJ-COR-0004",
    ]


async def test_thread_walk_is_bounded(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(mail, "MAX_THREAD_DEPTH", 50)
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    base = aconex_mail_set(1, triggers=())
    first = base.mails[0]
    long_chain = tuple(
        dataclasses.replace(
            first,
            mail_number=f"C-{i:05d}",
            in_reply_to=f"C-{i - 1:05d}" if i > 1 else None,
            attachments=(),
        )
        for i in range(1, 54)
    )
    mailset = dataclasses.replace(base, mails=long_chain)

    done = await run_mail_import(
        client, worker_ctx, tenant, project, aconex_register(tmp_path / "r.csv", mailset)
    )

    assert done["status"] == "done", done
    found = await mail_rows(owner_engine, project)
    assert found["C-00001"].thread_root == "C-00001"
    assert found["C-00026"].thread_root == "C-00001"
    assert found["C-00051"].thread_root == "C-00001"  # 50 hops, the bound
    assert found["C-00053"].thread_root.startswith("C-")  # past the bound: a mail of the chain


async def test_decoded_cp1256_warning_reaches_the_report(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    mailset = with_mails(aconex_mail_set(3, triggers=()), subject={1: "أعمال الحفر"})
    path = aconex_register(tmp_path / "r.csv", mailset)
    path.write_bytes(path.read_text(encoding="utf-8").encode("cp1256"))

    done = await run_mail_import(client, worker_ctx, tenant, project, path)

    assert done["status"] == "done", done
    assert "decoded_cp1256" in done["report"]["warnings"]


async def test_wrong_profile_fails_the_import(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    register = aconex_register(tmp_path / "r.csv", aconex_mail_set(3))

    done = await run_mail_import(
        client, worker_ctx, tenant, project, register, profile_key="sap_cji3_actuals"
    )

    assert (done["status"], done["error_code"]) == ("failed", "profile_wrong_system")


async def test_import_is_done_before_the_runner_stores_the_outcome(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A crash after the load transaction committed cannot fail a good import."""
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    mailset = aconex_mail_set(6)
    register = aconex_register(tmp_path / "r.csv", mailset)
    pdfs = tmp_path / "p.zip"
    aconex_zip(pdfs, mailset)
    first = await run_mail_import(client, worker_ctx, tenant, project, register)  # the mapping
    assert first["status"] == "done"

    async def crash(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("worker died after the commit")

    monkeypatch.setattr(runner, "_store_outcome", crash)
    other = aconex_register(tmp_path / "r2.csv", with_mails(mailset, subject={1: "Changed"}))
    response = await upload(client, token(tenant, CM), project, "aconex", other, attachments=pdfs)
    import_id = str(response.json()["import_id"])
    await drain_jobs(worker_ctx)

    body = await shown(client, tenant, import_id)
    assert body["status"] == "done"
    assert body["report"]["counts"]["updated"] == 1
    assert body["report"]["extra"]["attachments_linked"] == 3
    assert body["finished_at"] is not None


# --- the zip ---------------------------------------------------------------------------


async def links_of(owner_engine: AsyncEngine, project: uuid.UUID) -> set[tuple[str, str]]:
    found = await rows(
        owner_engine,
        "select m.mail_number, a.filename from mail_attachments a "
        "join mail_items m on m.id = a.mail_id where m.project_id = :p",
        p=project,
    )
    return {(r.mail_number, r.filename) for r in found}


async def test_zip_links_pdfs_by_folder_and_prefix(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    mailset = aconex_mail_set(24)
    register = aconex_register(tmp_path / "r.csv", mailset)
    placed = aconex_zip(tmp_path / "pdfs.zip", mailset)
    assert any("/" in entry for entry in placed) and any("/" not in entry for entry in placed)

    done = await run_mail_import(
        client, worker_ctx, tenant, project, register, tmp_path / "pdfs.zip"
    )

    assert done["status"] == "done", done
    assert done["report"]["counts"]["imported"] == 24
    assert done["report"]["extra"] == {"attachments_linked": len(placed)}
    assert await links_of(owner_engine, project) == {
        (number, entry.rsplit("/", 1)[-1]) for entry, number in placed.items()
    }
    docs = await rows(
        owner_engine,
        "select d.kind, d.uploaded_by, d.title from documents d "
        "join mail_attachments a on a.document_id = d.id join mail_items m on m.id = a.mail_id "
        "where m.project_id = :p",
        p=project,
    )
    assert len(docs) == len(placed)
    assert {d.kind for d in docs} == {"correspondence"}
    assert {d.uploaded_by for d in docs} == {ALICE}
    assert {d.title for d in docs} == {e.rsplit("/", 1)[-1] for e in placed}
    audit = await rows(
        owner_engine,
        "select actor_id from audit_events where tenant_id = :t and action = 'document.uploaded'",
        t=tenant,
    )
    assert {a.actor_id for a in audit} == {ALICE}
    link = (
        await rows(
            owner_engine,
            "select a.import_id from mail_attachments a join mail_items m on m.id = a.mail_id "
            "where m.project_id = :p limit 1",
            p=project,
        )
    )[0]
    assert str(link.import_id) == done["id"]


async def test_zip_skips_non_pdf_encrypted_oversize_unmatched_with_reasons(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    mailset = aconex_mail_set(16)
    register = aconex_register(tmp_path / "r.csv", mailset)
    path = tmp_path / "pdfs.zip"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(zipfile.ZipInfo("PRJ-COR-0003/"), b"")  # a folder entry: nothing to do
        archive.writestr("PRJ-COR-0003/good.pdf", pdf_bytes("good"))
        archive.writestr("PRJ-COR-0003/notes.txt", b"not a pdf")
        archive.writestr("PRJ-COR-0003/inner.zip", b"PK\x03\x04 nested")
        archive.writestr("PRJ-COR-0003/broken.pdf", b"%PDF-1.4 garbage")
        archive.writestr("PRJ-COR-0006/secret.pdf", pdf_bytes("secret", password="pw"))
        archive.writestr(
            zipfile.ZipInfo("PRJ-COR-0009/big.pdf"), b"%PDF-" + os.urandom(33 * 1024 * 1024)
        )
        archive.writestr("PRJ-COR-0012/bomb.pdf", b"%PDF-" + b"\0" * (20 * 1024 * 1024))
        archive.writestr("PRJ-COR-0015/long.pdf", pdf_bytes("long", pages=601))
        archive.writestr("ZZZ-NOPE.pdf", pdf_bytes("nope"))
        archive.writestr("loose/other.pdf", pdf_bytes("loose"))
        archive.writestr("../PRJ-COR-0003/evil.pdf", pdf_bytes("evil"))
        archive.writestr("/PRJ-COR-0003/absolute.pdf", pdf_bytes("absolute"))
        archive.writestr("PRJ-COR-0003\\win.pdf", pdf_bytes("win"))  # a separator
        archive.writestr(".." + "\\PRJ-COR-0003\\evil2.pdf", pdf_bytes("evil2"))
        archive.writestr("PRJ-COR-0003/../PRJ-COR-0006/up.pdf", pdf_bytes("up"))

    done = await run_mail_import(client, worker_ctx, tenant, project, register, path)

    assert done["status"] == "done", done
    report = done["report"]
    assert report["extra"] == {"attachments_linked": 2}
    assert report["skipped_by_reason"] == {
        "not_pdf": 3,
        "attachment_encrypted": 1,
        "attachment_too_large": 2,
        "attachment_too_many_pages": 1,
        "attachment_unmatched": 6,
    }
    skipped = {r["detail"] or r["code"]: r["code"] for r in report["skipped_rows"]}
    assert skipped["PRJ-COR-0003/notes.txt"] == "not_pdf"
    assert skipped["PRJ-COR-0003/inner.zip"] == "not_pdf"
    assert skipped["PRJ-COR-0009/big.pdf"] == "attachment_too_large"
    assert skipped["PRJ-COR-0012/bomb.pdf"] == "attachment_too_large"
    assert skipped["../PRJ-COR-0003/evil.pdf"] == "attachment_unmatched"
    assert await links_of(owner_engine, project) == {
        ("PRJ-COR-0003", "good.pdf"),
        ("PRJ-COR-0003", "win.pdf"),
    }
    names = await rows(
        owner_engine, "select title from documents where tenant_id = :t order by title", t=tenant
    )
    assert [n.title for n in names] == ["good.pdf", "win.pdf"]


async def test_zip_entry_and_size_caps_skip_the_rest(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    register = aconex_register(tmp_path / "r.csv", aconex_mail_set(4, triggers=()))
    entries = {f"PRJ-COR-0003/a{i}.pdf": pdf_bytes(f"entry {i}") for i in range(6)}
    path = tmp_path / "pdfs.zip"
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    size = len(next(iter(entries.values())))
    monkeypatch.setattr(mail, "MAX_ENTRIES", 5)
    monkeypatch.setattr(mail, "MAX_TOTAL_BYTES", size * 3 + 10)

    done = await run_mail_import(client, worker_ctx, tenant, project, register, path)

    assert done["status"] == "done", done
    assert done["report"]["extra"] == {"attachments_linked": 3}
    assert done["report"]["skipped_by_reason"] == {"attachment_too_large": 3}
    assert len(await links_of(owner_engine, project)) == 3


def test_bounded_read_stops_at_the_limit_whatever_the_header_says() -> None:
    assert mail.read_limited(io.BytesIO(b"x" * 10), 10) == b"x" * 10
    assert mail.read_limited(io.BytesIO(b"x" * 11), 10) is None
    assert mail.read_limited(io.BytesIO(b""), 10) == b""


async def test_zip_only_import_matches_existing_mail(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    mailset = aconex_mail_set(24)
    await run_mail_import(
        client, worker_ctx, tenant, project, aconex_register(tmp_path / "r.csv", mailset)
    )
    assert await links_of(owner_engine, project) == set()
    placed = aconex_zip(tmp_path / "pdfs.zip", mailset)

    done = await run_mail_import(client, worker_ctx, tenant, project, None, tmp_path / "pdfs.zip")

    assert done["status"] == "done", done
    assert done["report"]["counts"]["imported"] == 0
    assert done["report"]["extra"] == {"attachments_linked": len(placed)}
    assert len(await links_of(owner_engine, project)) == len(placed)


async def test_duplicate_pdf_links_existing_document(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    await run_mail_import(
        client,
        worker_ctx,
        tenant,
        project,
        aconex_register(tmp_path / "r.csv", aconex_mail_set(10, triggers=())),
    )
    shared = pdf_bytes("the same drawing")
    one = tmp_path / "one.zip"
    with zipfile.ZipFile(one, "w") as archive:
        archive.writestr("PRJ-COR-0003/a.pdf", shared)
        archive.writestr("PRJ-COR-0006/b.pdf", shared)  # the same bytes under another mail
    two = tmp_path / "two.zip"
    with zipfile.ZipFile(two, "w") as archive:
        archive.writestr("PRJ-COR-0003/a.pdf", shared)  # linked by the first import already
        archive.writestr("PRJ-COR-0009/c.pdf", shared)

    first = await run_mail_import(client, worker_ctx, tenant, project, None, one)
    second = await run_mail_import(client, worker_ctx, tenant, project, None, two)

    assert first["report"]["extra"] == {"attachments_linked": 2}
    assert second["report"]["extra"] == {"attachments_linked": 1, "attachments_already_linked": 1}
    documents = await rows(owner_engine, "select id from documents where tenant_id = :t", t=tenant)
    assert len(documents) == 1
    assert await links_of(owner_engine, project) == {
        ("PRJ-COR-0003", "a.pdf"),
        ("PRJ-COR-0006", "b.pdf"),
        ("PRJ-COR-0009", "c.pdf"),
    }


async def test_zip_batches_commit_and_a_retry_finishes_the_rest(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    await run_mail_import(
        client,
        worker_ctx,
        tenant,
        project,
        aconex_register(tmp_path / "r.csv", aconex_mail_set(4, triggers=())),
    )
    path = tmp_path / "pdfs.zip"
    with zipfile.ZipFile(path, "w") as archive:
        for i in range(120):
            archive.writestr(f"PRJ-COR-0003/n{i:03d}.pdf", pdf_bytes(f"document {i}"))
    real_ingest = intake.ingest_pdf
    calls = 0

    async def dying(*args: Any, **kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls == 60:  # in the second batch of 50
            raise RuntimeError("worker died")
        return await real_ingest(*args, **kwargs)

    discarded: list[str] = []
    real_discard = intake.discard_object

    async def spy(store: ObjectStore, key: str) -> None:
        discarded.append(key)
        await real_discard(store, key)

    monkeypatch.setattr("app.pmo.mail.ingest_pdf", dying)
    monkeypatch.setattr("app.pmo.mail.discard_object", spy)
    response = await upload(
        client, token(tenant, CM, sub=ALICE), project, "aconex", None, attachments=path
    )
    import_id = str(response.json()["import_id"])
    await drain_jobs(worker_ctx)

    assert (await shown(client, tenant, import_id))["status"] == "parsing"
    assert len(await links_of(owner_engine, project)) == 50  # the first batch is in
    assert len(discarded) == 9  # the objects of the batch that rolled back are removed

    monkeypatch.setattr("app.pmo.mail.ingest_pdf", real_ingest)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update jobs set run_after = now() where tenant_id = any(:own)"),
            {"own": own_tenants()},
        )
    await drain_jobs(worker_ctx)

    done = await shown(client, tenant, import_id)
    assert done["status"] == "done", done
    assert done["report"]["extra"] == {"attachments_linked": 70, "attachments_already_linked": 50}
    assert len(await links_of(owner_engine, project)) == 120
    documents = await rows(
        owner_engine, "select count(*) as n from documents where tenant_id = :t", t=tenant
    )
    assert documents[0].n == 120


async def test_zip_entry_with_the_encryption_flag_is_skipped_unread(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    register = aconex_register(tmp_path / "r.csv", aconex_mail_set(4, triggers=()))
    path = tmp_path / "pdfs.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("PRJ-COR-0003/locked.pdf", b"not readable without a password")
        archive.writestr("PRJ-COR-0003/open.pdf", pdf_bytes("open"))
    raw = bytearray(path.read_bytes())
    central = raw.index(b"PK\x01\x02")  # the first entry's central directory header
    raw[central + 8] |= 0x1  # general purpose flag bit 0: encrypted
    path.write_bytes(bytes(raw))

    done = await run_mail_import(client, worker_ctx, tenant, project, register, path)

    assert done["status"] == "done", done
    assert done["report"]["skipped_by_reason"] == {"attachment_encrypted": 1}
    assert done["report"]["extra"] == {"attachments_linked": 1}
    assert await links_of(owner_engine, project) == {("PRJ-COR-0003", "open.pdf")}


async def upload_with_mapping(
    client: httpx.AsyncClient,
    ctx: WorkerContext,
    tenant: uuid.UUID,
    project: uuid.UUID,
    register: Path,
    archive: Path,
) -> str:
    """Upload register and zip, confirm the mapping, and stop before the job runs again."""
    response = await upload(
        client, token(tenant, CM, sub=ALICE), project, "aconex", register, attachments=archive
    )
    import_id = str(response.json()["import_id"])
    await drain_jobs(ctx)
    body = await shown(client, tenant, import_id)
    assert body["status"] == "needs_mapping", body
    put = await client.put(
        f"/pmo/imports/{import_id}/mapping",
        headers=bearer(tenant, CM, sub=ALICE),
        json={"mapping": body["mapping_proposal"]["mapping"], "value_maps": {}},
    )
    assert put.status_code == 200, put.text
    return import_id


def zip_of_120(path: Path) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        for i in range(120):
            archive.writestr(f"PRJ-COR-0003/n{i:03d}.pdf", pdf_bytes(f"document {i}"))
    return path


async def test_retry_after_a_partial_commit_counts_the_same_as_a_clean_run(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    before = aconex_mail_set(2, triggers=())
    await run_mail_import(
        client, worker_ctx, tenant, project, aconex_register(tmp_path / "a.csv", before)
    )
    # this import creates mails 3 and 4, changes mail 2 and leaves mail 1 alone
    after = with_mails(aconex_mail_set(4, triggers=()), status={2: "Superseded"})
    register = aconex_register(tmp_path / "b.csv", after)
    archive = zip_of_120(tmp_path / "pdfs.zip")
    real_ingest = intake.ingest_pdf
    calls = 0

    async def dying(*args: Any, **kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls == 60:  # in the second batch of 50
            raise RuntimeError("worker died")
        return await real_ingest(*args, **kwargs)

    monkeypatch.setattr("app.pmo.mail.ingest_pdf", dying)
    response = await upload(
        client, token(tenant, CM, sub=ALICE), project, "aconex", register, attachments=archive
    )
    import_id = str(response.json()["import_id"])
    await drain_jobs(worker_ctx)
    interrupted = await shown(client, tenant, import_id)
    assert interrupted["status"] == "parsing"
    assert interrupted["report"]["counts"]["imported"] == 2  # stored with the register commit

    monkeypatch.setattr("app.pmo.mail.ingest_pdf", real_ingest)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update jobs set run_after = now() where tenant_id = any(:own)"),
            {"own": own_tenants()},
        )
    await drain_jobs(worker_ctx)

    done = await shown(client, tenant, import_id)
    assert done["status"] == "done", done
    assert done["report"]["counts"] == {
        "imported": 2,
        "updated": 1,
        "unchanged": 1,
        "skipped": 0,
        "unmapped": 0,
    }
    assert done["report"]["extra"] == {"attachments_linked": 70, "attachments_already_linked": 50}


async def test_final_attempt_failure_keeps_the_report_of_what_was_committed(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    register = aconex_register(tmp_path / "r.csv", aconex_mail_set(4, triggers=()))
    archive = zip_of_120(tmp_path / "pdfs.zip")
    import_id = await upload_with_mapping(client, worker_ctx, tenant, project, register, archive)
    real_ingest = intake.ingest_pdf

    async def dying(session: Any, store: Any, user: Any, title: str, *rest: Any) -> Any:
        if title >= "n050.pdf":  # every run: the second batch fails
            raise RuntimeError("worker died")
        return await real_ingest(session, store, user, title, *rest)

    monkeypatch.setattr("app.pmo.mail.ingest_pdf", dying)
    for _ in range(8):
        await drain_jobs(worker_ctx)
        if (await shown(client, tenant, import_id))["status"] == "failed":
            break
        async with owner_engine.begin() as conn:
            await conn.execute(
                text("update jobs set run_after = now() where tenant_id = any(:own)"),
                {"own": own_tenants()},
            )

    failed = await shown(client, tenant, import_id)
    assert (failed["status"], failed["error_code"]) == ("failed", "internal_error")
    assert failed["report"]["counts"]["imported"] == 4  # the register that is in history
    extra = failed["report"]["extra"]
    assert extra.get("attachments_linked", 0) + extra.get("attachments_already_linked", 0) == 50
    assert len(await links_of(owner_engine, project)) == 50
