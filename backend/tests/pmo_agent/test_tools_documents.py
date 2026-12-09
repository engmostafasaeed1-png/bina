"""The PMO agent's document tools: search and read the project's own documents only."""

import json
import re
import uuid
from typing import Any

import pytest
from fpdf import FPDF
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.auth import CurrentUser
from app.documents.storage import ObjectStore
from app.licensing.catalogue import ModuleKey
from app.pmo_agent.tools import run_tool
from app.pmo_agent.tools.base import PmoToolContext, ToolOutput
from tests.documents.conftest import oidc_patched, store, tenants
from tests.overview.seeding import add_import, add_project
from tests.overview.test_overview_api import client, own_tenants
from tests.overview.test_portfolio_table import table_tenants

__all__ = ["client", "oidc_patched", "own_tenants", "store", "table_tenants", "tenants"]

pytestmark = pytest.mark.usefixtures("app_engine_reset")

CLAUSE = "The Contractor shall give notice of a claim within 28 days of the event."
FILLER = "General conditions of the works, nothing more to say on this page."


def _pdf(pages: list[str | None]) -> bytes:
    pdf = FPDF(format="A4")
    pdf.set_font("Helvetica", size=11)
    for page in pages:
        pdf.add_page()
        if page is None:
            pdf.rect(20, 20, 50, 50, style="F")
        else:
            pdf.multi_cell(0, 6, page)
    return bytes(pdf.output())


def _ctx(
    tenant: uuid.UUID,
    project: uuid.UUID | None,
    store: ObjectStore | None,
    modules: frozenset[ModuleKey] = frozenset({"pmo", "notices_claims"}),
) -> PmoToolContext:
    user = CurrentUser(user_id="user-1", tenant_id=tenant, email="", roles=frozenset({"admin"}))
    return PmoToolContext(tenant, user, project, modules, True, store=store)


def _head(out: ToolOutput) -> dict[str, Any]:
    head: dict[str, Any] = json.loads(out.content.split("\n")[0])
    return head


async def _document(
    owner: AsyncEngine, store: ObjectStore, tenant: uuid.UUID, title: str, pages: list[str | None]
) -> uuid.UUID:
    document_id = uuid.uuid4()
    key = f"{tenant}/{document_id}.pdf"
    data = _pdf(pages)
    await store.put(key, data, "application/pdf")
    async with owner.begin() as conn:
        await conn.execute(
            text(
                "insert into documents (id, tenant_id, title, kind, storage_key, sha256, "
                "size_bytes, page_count, has_text_layer, uploaded_by) values (:i, :t, :n, "
                "'other', :k, :h, :s, :c, true, 'u')"
            ),
            {"i": document_id, "t": tenant, "n": title, "k": key, "h": document_id.hex * 2,
             "s": len(data), "c": len(pages)},
        )  # fmt: skip
    return document_id


async def _contract(owner: AsyncEngine, tenant: uuid.UUID, project: uuid.UUID) -> uuid.UUID:
    contract = uuid.uuid4()
    async with owner.begin() as conn:
        await conn.execute(
            text(
                "insert into contracts (id, tenant_id, project_id, title, form, "
                "governing_language, governing_law, is_main) "
                "values (:c, :t, :p, 'Works', 'fidic_2017_red', 'en', 'SA', false)"
            ),
            {"c": contract, "t": tenant, "p": project},
        )
    return contract


async def _letter(
    owner: AsyncEngine, tenant: uuid.UUID, project: uuid.UUID, contract: uuid.UUID, doc: uuid.UUID
) -> None:
    async with owner.begin() as conn:
        await conn.execute(
            text(
                "insert into letters (tenant_id, project_id, contract_id, document_id) "
                "values (:t, :p, :c, :d)"
            ),
            {"t": tenant, "p": project, "c": contract, "d": doc},
        )


async def test_search_finds_letter_text(
    own_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = own_tenants[0]
    project = await add_project(owner_engine, tenant, "Tower")
    contract = await _contract(owner_engine, tenant, project)
    plain = await _document(owner_engine, store, tenant, "A cover", [FILLER])
    letter = await _document(owner_engine, store, tenant, "B notice", [FILLER, FILLER, CLAUSE])
    await _letter(owner_engine, tenant, project, contract, plain)
    await _letter(owner_engine, tenant, project, contract, letter)
    ctx = _ctx(tenant, project, store)

    out = await run_tool(ctx, "search_documents", {"query": "NOTICE of a CLAIM"})

    head = _head(out)
    assert head["hits"] == [
        {"id": "D2 p.3", "doc": "D2", "page": 3}
    ]  # D1 is "A cover": title order
    assert head["gaps"] == []
    assert "B notice" not in json.dumps(head)  # titles and snippets only in the block
    assert out.untrusted
    assert "<<<SOURCE TEXT" in out.content
    assert "D2 p.3: " in out.content
    assert ctx.refs["D2 p.3"].href == f"/documents/{letter}?page=3"

    read = await run_tool(ctx, "read_document", {"doc": "D2", "pages": "3"})
    assert _head(read)["pages_returned"] == "3-3"
    assert "28 days" in read.content


async def test_attachments_and_contract_documents_found_once(
    own_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = own_tenants[0]
    project = await add_project(owner_engine, tenant, "Tower")
    contract = await _contract(owner_engine, tenant, project)
    both = await _document(owner_engine, store, tenant, "Both", [CLAUSE])
    attached = await _document(owner_engine, store, tenant, "Attached", [CLAUSE])
    await _letter(owner_engine, tenant, project, contract, both)
    import_id = await add_import(owner_engine, tenant, project, "aconex")
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("insert into contract_documents values (:t, :c, :d, 'general_conditions')"),
            {"t": tenant, "c": contract, "d": both},
        )
        mail = (
            await conn.execute(
                text(
                    "insert into mail_items (tenant_id, project_id, mail_number, category, "
                    "direction, sent_on, thread_root, first_import_id, last_import_id) values "
                    "(:t, :p, 'M1', 'letter', 'incoming', '2026-01-05', 'M1', :i, :i) "
                    "returning id"
                ),
                {"t": tenant, "p": project, "i": import_id},
            )
        ).scalar_one()
        await conn.execute(
            text(
                "insert into mail_attachments (tenant_id, mail_id, document_id, filename, "
                "import_id) values (:t, :m, :d, 'a.pdf', :i)"
            ),
            {"t": tenant, "m": mail, "d": attached, "i": import_id},
        )

    out = await run_tool(_ctx(tenant, project, store), "search_documents", {"query": "claim"})

    assert [h["doc"] for h in _head(out)["hits"]] == ["D1", "D2"]  # Both is listed once


async def test_letters_need_the_notices_module(
    own_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = own_tenants[0]
    project = await add_project(owner_engine, tenant, "Tower")
    contract = await _contract(owner_engine, tenant, project)
    letter = await _document(owner_engine, store, tenant, "A letter", [CLAUSE])
    conditions = await _document(owner_engine, store, tenant, "B conditions", [CLAUSE])
    await _letter(owner_engine, tenant, project, contract, letter)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("insert into contract_documents values (:t, :c, :d, 'general_conditions')"),
            {"t": tenant, "c": contract, "d": conditions},
        )
    ctx = _ctx(tenant, project, store, frozenset({"pmo"}))

    out = await run_tool(ctx, "search_documents", {"query": "claim"})

    head = _head(out)
    assert head["gaps"] == ["notices_not_licensed"]
    assert head["documents"] == [{"id": "D1", "pages": 1}]  # the contract document, not the letter
    assert ctx.refs["D1"].href == f"/documents/{conditions}?page=1"
    ctx.numbered[("D", str(letter))] = "D9"  # the letter cannot be read by a hand-made id either
    refused = await run_tool(ctx, "read_document", {"doc": "D9", "pages": "1"})
    assert _head(refused)["error"] == "not_found"


async def test_other_project_documents_excluded(
    own_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = own_tenants[0]
    mine = await add_project(owner_engine, tenant, "Tower")
    other = await add_project(owner_engine, tenant, "Bridge")
    mine_contract = await _contract(owner_engine, tenant, mine)
    other_contract = await _contract(owner_engine, tenant, other)
    ours = await _document(owner_engine, store, tenant, "Ours", [FILLER])
    theirs = await _document(owner_engine, store, tenant, "Theirs", [CLAUSE])
    await _letter(owner_engine, tenant, mine, mine_contract, ours)
    await _letter(owner_engine, tenant, other, other_contract, theirs)
    ctx = _ctx(tenant, mine, store)

    out = await run_tool(ctx, "search_documents", {"query": "claim"})
    assert _head(out)["hits"] == []
    assert _head(out)["documents"] == [{"id": "D1", "pages": 1}]
    assert "Theirs" not in out.content

    # An id numbered by hand for the other project's document is refused too.
    ctx.numbered[("D", str(theirs))] = "D9"
    refused = await run_tool(ctx, "read_document", {"doc": "D9", "pages": "1"})
    assert refused.is_error
    assert _head(refused)["error"] == "not_found"
    assert "28 days" not in refused.content


async def test_read_document_page_limit(
    own_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = own_tenants[0]
    project = await add_project(owner_engine, tenant, "Tower")
    contract = await _contract(owner_engine, tenant, project)
    pages: list[str | None] = [
        f"Page number {n} of the general conditions of contract." for n in range(1, 10)
    ]
    doc = await _document(owner_engine, store, tenant, "Long", pages)
    await _letter(owner_engine, tenant, project, contract, doc)
    ctx = _ctx(tenant, project, store)
    await run_tool(ctx, "search_documents", {"query": "conditions"})

    out = await run_tool(ctx, "read_document", {"doc": "d1", "pages": "1-9"})

    head = _head(out)
    assert head["pages_returned"] == "1-5"
    assert head["page_count"] == 9
    assert "5 pages" in head["note"]
    assert "D1 p.5: " in out.content
    assert "D1 p.6" not in out.content


async def test_page_without_text_layer_and_unknown_id(
    own_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = own_tenants[0]
    project = await add_project(owner_engine, tenant, "Tower")
    contract = await _contract(owner_engine, tenant, project)
    doc = await _document(owner_engine, store, tenant, "Scan", [CLAUSE, None])
    await _letter(owner_engine, tenant, project, contract, doc)
    ctx = _ctx(tenant, project, store)

    unknown = await run_tool(ctx, "read_document", {"doc": "D1", "pages": "1"})
    assert _head(unknown)["error"] == "not_found"
    assert "search_documents" in unknown.content

    await run_tool(ctx, "search_documents", {"query": "claim"})
    out = await run_tool(ctx, "read_document", {"doc": "D1", "pages": "1-2"})
    assert "D1 p.2: no text layer" in out.content
    past = await run_tool(ctx, "read_document", {"doc": "D1", "pages": "7"})
    assert _head(past)["error"] == "page_out_of_range"


async def test_no_documents_and_portfolio_chat(
    own_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = own_tenants[0]
    project = await add_project(owner_engine, tenant, "Tower")

    empty = await run_tool(_ctx(tenant, project, store), "search_documents", {"query": "claim"})
    assert _head(empty)["gaps"] == ["no_documents"]

    portfolio = await run_tool(_ctx(tenant, None, store), "search_documents", {"query": "claim"})
    assert _head(portfolio)["error"] == "project_only"


async def test_out_of_range_start_does_not_parse(
    own_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant = own_tenants[0]
    project = await add_project(owner_engine, tenant, "Tower")
    contract = await _contract(owner_engine, tenant, project)
    doc = await _document(owner_engine, store, tenant, "Short", [CLAUSE])
    await _letter(owner_engine, tenant, project, contract, doc)
    ctx = _ctx(tenant, project, store)
    await run_tool(ctx, "search_documents", {"query": "claim"})
    ctx.page_cache.clear()

    def fail(*_: Any) -> Any:
        raise AssertionError("parsed")

    monkeypatch.setattr("app.pmo_agent.tools.documents.parse_pages", fail)
    out = await run_tool(ctx, "read_document", {"doc": "D1", "pages": "100000-100004"})

    assert _head(out)["error"] == "page_out_of_range"


async def test_read_reports_only_pages_that_fit(
    own_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = own_tenants[0]
    project = await add_project(owner_engine, tenant, "Tower")
    contract = await _contract(owner_engine, tenant, project)
    big: list[str | None] = [("Clause text of the conditions. " * 40) for _ in range(5)]
    doc = await _document(owner_engine, store, tenant, "Big", big)
    await _letter(owner_engine, tenant, project, contract, doc)
    ctx = _ctx(tenant, project, store)
    await run_tool(ctx, "search_documents", {"query": "clause"})

    out = await run_tool(ctx, "read_document", {"doc": "D1", "pages": "1-5"})

    head = _head(out)
    last = int(head["pages_returned"].split("-")[1])
    assert 1 <= last < 5
    assert "text_trimmed" in head["gaps"]
    assert head["next_page"] == last + 1
    assert f"D1 p.{last}: " in out.content
    assert f"D1 p.{last + 1}: " not in out.content
    assert "[trimmed" not in out.content


async def test_many_hits_keep_head_and_text_together(
    own_tenants: list[uuid.UUID], owner_engine: AsyncEngine, store: ObjectStore
) -> None:
    tenant = own_tenants[0]
    project = await add_project(owner_engine, tenant, "Tower")
    contract = await _contract(owner_engine, tenant, project)
    for n in range(12):
        doc = await _document(
            owner_engine, store, tenant, f"Letter {n:02d} " + "x" * 120, [CLAUSE, CLAUSE]
        )
        await _letter(owner_engine, tenant, project, contract, doc)

    out = await run_tool(_ctx(tenant, project, store), "search_documents", {"query": "claim"})

    head = _head(out)
    kept = {h["id"] for h in head["hits"]}
    shown = {
        line.split(":")[0] for line in out.content.splitlines() if re.match(r"D\d+ p\.\d+:", line)
    }
    assert shown <= kept
