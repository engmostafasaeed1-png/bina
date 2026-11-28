"""Drafting notice letters: request, the draft_letter handler, edits and the Word download."""

import io
import logging
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, replace
from datetime import date, datetime
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

import httpx
import pytest
import pytest_asyncio
from docx import Document
from httpx import ASGITransport
from pypdf import PdfReader, PdfWriter
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.ai.fake_backend import FakeBackend
from app.ai.gateway import FixedBackends
from app.ai.types import Citation, ExtractedRecord, ExtractRequest, ExtractResult
from app.directory import get_directory
from app.documents.router import get_object_store
from app.documents.storage import ObjectStore
from app.mail import MemoryMailer
from app.main import create_app
from app.notices.calendar import format_dual
from app.notices.docx_render import DRAFT_LABEL_AR, DRAFT_LABEL_EN
from app.notices.drafting import DraftingError, draft_letter
from app.notices.prompts import DRAFT_KEYS
from app.worker.handlers import HANDLERS, WorkerContext
from app.worker.queue import MAX_ATTEMPTS, ClaimedJob
from tests.jwt_helpers import make_token
from tests.notices.conftest import (
    SeededContract,
    add_event,
    add_register,
    owners,
    seed_contract,
    seed_letter,
)

pytestmark = pytest.mark.usefixtures("oidc_patched", "register_tenants")

DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
EVENT_DAY = date(2026, 11, 2)
RIYADH = ZoneInfo("Asia/Riyadh")
MANUAL_WHAT = "The Engineer refused access to Level 3 at the site meeting."
AR_BODY = "نشير إلى تعليمات المهندس.\n\nونخطركم بمطالبتنا بموجب البند 20.2.1."
EN_BODY = "We refer to the Engineer's instruction.\n\nWe give notice of our claim."


@pytest_asyncio.fixture
async def client(
    store: ObjectStore, register_tenants: list[uuid.UUID]
) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app()
    app.dependency_overrides[get_object_store] = lambda: store
    app.dependency_overrides[get_directory] = lambda: owners(*register_tenants)
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
    for tenant in register_tenants:
        for key in await store.keys(f"tenants/{tenant}/"):
            await store.delete(key)


def auth(tenant: uuid.UUID, *roles: str, sub: str = "cm-1") -> dict[str, str]:
    return {"Authorization": f"Bearer {make_token(tenant, list(roles), sub=sub)}"}


def cm(tenant: uuid.UUID) -> dict[str, str]:
    return auth(tenant, "contracts_manager")


def pdf(pages: int) -> bytes:
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=200, height=200)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


@dataclass
class Setup:
    seeded: SeededContract
    duty_id: uuid.UUID
    clock_id: uuid.UUID
    gc: uuid.UUID
    letter_doc: uuid.UUID


async def running_clock(
    client: httpx.AsyncClient,
    owner_engine: AsyncEngine,
    store: ObjectStore,
    tenant: uuid.UUID,
    *,
    language: str = "en",
    clause_page: int = 1,
    manual: bool = False,
) -> Setup:
    """A running clock for 20.2.1 started by an event read from a letter (or a manual one)."""
    seeded = await seed_contract(owner_engine, store, tenant)
    [duty_id] = await add_register(
        owner_engine, seeded, [("20.2.1", "notice_to_send", "confirmed")]
    )
    gc = seeded.documents["general_conditions"]
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update contracts set governing_language = :l where id = :id"),
            {"l": language, "id": seeded.contract_id},
        )
        await conn.execute(
            text(
                "update notice_duties set citations = jsonb_set(jsonb_set(citations, "
                "'{0,start_page}', to_jsonb(cast(:p as int))), "
                "'{0,end_page}', to_jsonb(cast(:p as int))) where id = :id"
            ),
            {"p": clause_page, "id": duty_id},
        )
    await store.put(f"{tenant}/{gc}.pdf", pdf(5), "application/pdf")
    letter_id, letter_doc = await seed_letter(owner_engine, store, seeded)
    await store.put(f"{tenant}/{letter_doc}.pdf", pdf(2), "application/pdf")
    if manual:  # logged by hand through the API, by a project user
        r = await client.post(
            f"/contracts/{seeded.contract_id}/events",
            headers=auth(tenant, "project_user", sub="pu-entry"),
            json={
                "duty_id": str(duty_id),
                "what": MANUAL_WHAT,
                "event_date": EVENT_DAY.isoformat(),
            },
        )
        assert r.status_code == 201, r.text
        event_id = uuid.UUID(r.json()["id"])
    else:
        event_id = await add_event(
            owner_engine, seeded, duty_id, EVENT_DAY, letter_id=letter_id, letter_doc=letter_doc
        )
    r = await client.post(
        f"/events/{event_id}/confirm", headers=cm(tenant), json={"owner_user_id": "kc-owner-1"}
    )
    assert r.status_code == 201, r.text
    return Setup(seeded, duty_id, uuid.UUID(r.json()["id"]), gc, letter_doc)


def cite(doc: uuid.UUID, page: int = 1, title: str = "doc") -> Citation:
    return Citation(
        document_id=doc, document_title=title, start_page=page, end_page=page, cited_text="Quote."
    )


def draft_record(
    s: Setup, *, clause: bool = True, event: bool = True, language: str = "en", **fields: str
) -> ExtractedRecord:
    values = {
        "reference": "ENG/0456",
        "addressee": "The Engineer\nConsult Co." if language == "en" else "المهندس",
        "subject": "Notice of Claim" if language == "en" else "إشعار بمطالبة",
        "body": EN_BODY if language == "en" else AR_BODY,
    }
    values.update(fields)
    citations = ([cite(s.gc)] if clause else []) + ([cite(s.letter_doc)] if event else [])
    return ExtractedRecord(fields=values, citations=citations)


def result(*records: ExtractedRecord, uncited: int = 0, status: str = "done") -> ExtractResult:
    return ExtractResult(
        status=status,  # type: ignore[arg-type]
        records=list(records),
        uncited_count=uncited,
        model="fake-model",
        input_tokens=1,
        output_tokens=1,
    )


async def request_draft(
    client: httpx.AsyncClient, tenant: uuid.UUID, clock_id: uuid.UUID, **body: Any
) -> httpx.Response:
    return await client.post(f"/clocks/{clock_id}/drafts", headers=cm(tenant), json=body or None)


async def run_draft(
    owner_engine: AsyncEngine,
    store: ObjectStore,
    tenant: uuid.UUID,
    draft_id: uuid.UUID,
    backend: Any,
    attempts: int = 1,
) -> None:
    async with owner_engine.connect() as conn:
        job_id = (
            await conn.execute(
                text("select id from jobs where kind = 'draft_letter' and ref_id = :r"),
                {"r": draft_id},
            )
        ).scalar_one()
    job = ClaimedJob(
        id=job_id, tenant_id=tenant, kind="draft_letter", ref_id=draft_id, attempts=attempts
    )
    ctx = WorkerContext(
        store=store, backends=FixedBackends(backend), directory=owners(), mailer=MemoryMailer()
    )
    await draft_letter(job, ctx)


async def drafts(client: httpx.AsyncClient, tenant: uuid.UUID, clock_id: uuid.UUID) -> Any:
    r = await client.get(f"/clocks/{clock_id}/drafts", headers=cm(tenant))
    assert r.status_code == 200, r.text
    return r.json()


async def ready_draft(
    client: httpx.AsyncClient,
    owner_engine: AsyncEngine,
    store: ObjectStore,
    tenant: uuid.UUID,
    **setup: Any,
) -> tuple[Setup, dict[str, Any]]:
    s = await running_clock(client, owner_engine, store, tenant, **setup)
    r = await request_draft(client, tenant, s.clock_id)
    assert r.status_code == 202, r.text
    draft_id = uuid.UUID(r.json()["id"])
    language = r.json()["language"]
    backend = FakeBackend(
        extract_script={"notice_letter": result(draft_record(s, language=language))}
    )
    await run_draft(owner_engine, store, tenant, draft_id, backend)
    [draft] = await drafts(client, tenant, s.clock_id)
    assert draft["status"] == "ready", draft
    return s, draft


async def audit_rows(owner_engine: AsyncEngine, tenant: uuid.UUID) -> list[Any]:
    async with owner_engine.connect() as conn:
        return list(
            await conn.execute(
                text(
                    "select action, actor_id, target_id, data from audit_events "
                    "where tenant_id = :t and action like 'draft.%' order by id"
                ),
                {"t": tenant},
            )
        )


def test_handler_is_registered() -> None:
    assert HANDLERS["draft_letter"] is draft_letter


async def test_draft_generated_in_governing_language(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = register_tenants[0]
    s = await running_clock(client, owner_engine, store, tenant, language="ar", clause_page=3)
    r = await request_draft(client, tenant, s.clock_id)
    assert r.status_code == 202, r.text
    started = r.json()
    assert (started["status"], started["language"], started["version"]) == ("generating", "ar", 1)
    assert started["body"] is None

    # The model cites page 1 of each excerpt; the clause excerpt is page 3 of the GC.
    backend = FakeBackend(extract_script={"notice_letter": result(draft_record(s, language="ar"))})
    await run_draft(owner_engine, store, tenant, uuid.UUID(started["id"]), backend)

    [request] = backend.extract_requests
    assert isinstance(request, ExtractRequest)
    assert (request.task, request.max_records, request.keys) == ("notice_letter", 1, DRAFT_KEYS)
    assert request.terminal_key == "body"  # a key-like line never cuts the letter short
    assert format_dual(EVENT_DAY, "ar") in request.instructions  # the event date, both calendars
    assert "Write the letter in Arabic" in request.instructions
    assert "Never invent contract wording" in request.instructions
    assert "20.2.1" in request.instructions
    assert [d.document_id for d in request.documents] == [s.gc, s.letter_doc]
    assert [len(PdfReader(io.BytesIO(d.pdf_bytes)).pages) for d in request.documents] == [1, 1]

    [draft] = await drafts(client, tenant, s.clock_id)
    assert (draft["status"], draft["language"], draft["error_code"]) == ("ready", "ar", None)
    assert (draft["subject"], draft["body"], draft["reference"]) == (
        "إشعار بمطالبة",
        AR_BODY,
        "ENG/0456",
    )
    assert (draft["clause_ref"], draft["clause_title"]) == ("20.2.1", "Duty 20.2.1")
    assert draft["model"] == "fake-model"
    pages = {(c["document_id"], c["start_page"]) for c in draft["citations"]}
    assert pages == {(str(s.gc), 3), (str(s.letter_doc), 1)}
    assert draft["sent"] is False

    actions = [(row.action, row.actor_id) for row in await audit_rows(owner_engine, tenant)]
    assert actions == [("draft.requested", "cm-1"), ("draft.generated", "system:draft_letter")]


async def test_english_option_for_arabic_contract(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = register_tenants[0]
    s = await running_clock(client, owner_engine, store, tenant, language="ar")
    r = await request_draft(client, tenant, s.clock_id, language="en")
    assert r.status_code == 202, r.text
    assert r.json()["language"] == "en"
    backend = FakeBackend(extract_script={"notice_letter": result(draft_record(s))})
    await run_draft(owner_engine, store, tenant, uuid.UUID(r.json()["id"]), backend)
    assert "Write the letter in English" in backend.extract_requests[0].instructions
    assert format_dual(EVENT_DAY, "en") in backend.extract_requests[0].instructions
    [draft] = await drafts(client, tenant, s.clock_id)
    assert (draft["language"], draft["body"]) == ("en", EN_BODY)

    # The Arabic version is numbered on its own.
    r = await request_draft(client, tenant, s.clock_id)
    assert (r.json()["language"], r.json()["version"]) == ("ar", 1)

    r = await request_draft(client, tenant, s.clock_id, language="fr")
    assert r.status_code == 422


async def test_uncited_draft_fails_no_source(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = register_tenants[0]
    s = await running_clock(client, owner_engine, store, tenant)
    for scripted in (
        result(draft_record(s, event=False)),  # cites the clause only
        result(draft_record(s, clause=False)),  # cites the event only
        result(uncited=1),  # wrote a draft with no citation at all
    ):
        r = await request_draft(client, tenant, s.clock_id)
        assert r.status_code == 202, r.text
        backend = FakeBackend(extract_script={"notice_letter": scripted})
        await run_draft(owner_engine, store, tenant, uuid.UUID(r.json()["id"]), backend)
        latest = (await drafts(client, tenant, s.clock_id))[0]
        assert (latest["status"], latest["error_code"]) == ("failed", "no_source")
        assert latest["body"] is None and latest["subject"] is None


async def test_manual_event_draft_cites_the_clause_only(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = register_tenants[0]
    s = await running_clock(client, owner_engine, store, tenant, language="ar", manual=True)
    r = await request_draft(client, tenant, s.clock_id)
    backend = FakeBackend(
        extract_script={"notice_letter": result(draft_record(s, event=False, language="ar"))}
    )
    await run_draft(owner_engine, store, tenant, uuid.UUID(r.json()["id"]), backend)

    [request] = backend.extract_requests
    assert [d.document_id for d in request.documents] == [s.gc]  # no letter: clause pages only
    entered_on = format_dual(datetime.now(RIYADH).date(), "ar")
    assert f"entered by pu-entry on {entered_on}" in request.instructions
    assert MANUAL_WHAT in request.instructions
    assert format_dual(EVENT_DAY, "ar") in request.instructions
    assert "never add an event fact" in request.instructions
    assert "project letter pages" not in request.instructions
    [draft] = await drafts(client, tenant, s.clock_id)
    assert (draft["status"], draft["error_code"]) == ("ready", None)
    assert [c["document_id"] for c in draft["citations"]] == [str(s.gc)]

    # The clause citation is still required.
    for scripted in (result(uncited=1), result(draft_record(s, clause=False, event=False))):
        r = await request_draft(client, tenant, s.clock_id)
        backend = FakeBackend(extract_script={"notice_letter": scripted})
        await run_draft(owner_engine, store, tenant, uuid.UUID(r.json()["id"]), backend)
        latest = (await drafts(client, tenant, s.clock_id))[0]
        assert (latest["status"], latest["error_code"]) == ("failed", "no_source")


async def test_ai_event_without_letter_citation_has_no_source(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = register_tenants[0]
    s = await running_clock(client, owner_engine, store, tenant)
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "update possible_events set citations = jsonb_set(jsonb_set(citations, "
                "'{0,start_page}', '9'), '{0,end_page}', '9') "
                "where id = (select event_id from clocks where id = :c)"
            ),
            {"c": s.clock_id},
        )
    r = await request_draft(client, tenant, s.clock_id)
    backend = FakeBackend()
    await run_draft(owner_engine, store, tenant, uuid.UUID(r.json()["id"]), backend)
    # The cited page is not in the 2-page letter: an AI-read event must have its letter page.
    assert backend.extract_requests == []
    [draft] = await drafts(client, tenant, s.clock_id)
    assert (draft["status"], draft["error_code"]) == ("failed", "no_source")


async def test_fake_backend_default_draft_is_ready(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = register_tenants[0]
    for manual in (False, True):
        s = await running_clock(client, owner_engine, store, tenant, manual=manual)
        r = await request_draft(client, tenant, s.clock_id)
        await run_draft(owner_engine, store, tenant, uuid.UUID(r.json()["id"]), FakeBackend())
        [draft] = await drafts(client, tenant, s.clock_id)
        assert (draft["status"], draft["model"]) == ("ready", "fake"), manual
        assert len(draft["citations"]) == (1 if manual else 2)


async def test_long_reference_dropped_not_failed(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = register_tenants[0]
    s = await running_clock(client, owner_engine, store, tenant)
    r = await request_draft(client, tenant, s.clock_id)
    backend = FakeBackend(
        extract_script={"notice_letter": result(draft_record(s, reference="R" * 201))}
    )
    await run_draft(owner_engine, store, tenant, uuid.UUID(r.json()["id"]), backend)
    [draft] = await drafts(client, tenant, s.clock_id)
    assert (draft["status"], draft["reference"], draft["body"]) == ("ready", None, EN_BODY)


async def test_edit_creates_new_version(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = register_tenants[0]
    s, v1 = await ready_draft(client, owner_engine, store, tenant)
    edit = {
        "addressee": "The Engineer\nConsult Co.\nRiyadh",
        "subject": "Notice of Claim — Level 3 suspension",
        "body": "First\x00 paragraph.\n\nSecond paragraph.",
    }
    r = await client.put(
        f"/drafts/{v1['id']}", headers=auth(tenant, "contracts_manager", sub="cm-2"), json=edit
    )
    assert r.status_code == 200, r.text
    v2 = r.json()
    assert v2["id"] != v1["id"]
    assert (v2["version"], v2["status"], v2["created_by"]) == (2, "ready", "cm-2")
    assert (v1["model"], v2["model"]) == ("fake-model", None)  # a person wrote v2
    assert v2["body"] == "First paragraph.\n\nSecond paragraph."  # control character dropped
    assert (v2["subject"], v2["addressee"]) == (edit["subject"], edit["addressee"])
    assert (v2["reference"], v2["clause_ref"], v2["citations"]) == (
        v1["reference"],
        v1["clause_ref"],
        v1["citations"],
    )

    listed = await drafts(client, tenant, s.clock_id)
    assert [d["version"] for d in listed] == [2, 1]
    assert listed[1] == v1  # the old version is kept unchanged

    edited = [row for row in await audit_rows(owner_engine, tenant) if row.action == "draft.edited"]
    [row] = edited
    assert (row.actor_id, row.target_id) == ("cm-2", v2["id"])
    assert row.data["from_draft_id"] == v1["id"]
    assert set(row.data["changed"]) == {"addressee", "subject", "body"}
    assert "paragraph" not in str(row.data)  # the audit never holds letter text

    for bad in (
        {**edit, "subject": "x" * 301},
        {**edit, "addressee": "x" * 1001},
        {**edit, "body": "x" * 20001},
        {**edit, "body": "   "},
        {**edit, "subject": "\x00\x01"},
        {"subject": "Only a subject"},
    ):
        r = await client.put(f"/drafts/{v2['id']}", headers=cm(tenant), json=bad)
        assert r.status_code == 422, bad
    assert len(await drafts(client, tenant, s.clock_id)) == 2

    # Only a ready draft can be edited.
    r = await request_draft(client, tenant, s.clock_id)
    generating = r.json()["id"]
    r = await client.put(f"/drafts/{generating}", headers=cm(tenant), json=edit)
    assert (r.status_code, r.json()["code"]) == (409, "invalid_state")
    backend = FakeBackend(extract_script={"notice_letter": result(uncited=1)})
    await run_draft(owner_engine, store, tenant, uuid.UUID(generating), backend)
    r = await client.put(f"/drafts/{generating}", headers=cm(tenant), json=edit)
    assert (r.status_code, r.json()["code"]) == (409, "invalid_state")

    r = await client.put(f"/drafts/{uuid.uuid4()}", headers=cm(tenant), json=edit)
    assert r.status_code == 404

    # A withdrawn clock's drafts can't be edited either (the same rule as requesting one).
    r = await client.post(
        f"/clocks/{s.clock_id}/withdraw", headers=cm(tenant), json={"reason": "Not needed."}
    )
    assert r.status_code == 200, r.text
    r = await client.put(f"/drafts/{v2['id']}", headers=cm(tenant), json=edit)
    assert (r.status_code, r.json()["code"]) == (409, "invalid_state")
    assert len(await drafts(client, tenant, s.clock_id)) == 3


async def test_draft_only_for_running_or_sent_clock(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = register_tenants[0]
    s = await running_clock(client, owner_engine, store, tenant)
    r = await request_draft(client, tenant, s.clock_id)
    assert r.status_code == 202
    r = await request_draft(client, tenant, s.clock_id)
    assert (r.status_code, r.json()["code"]) == (409, "draft_in_progress")

    r = await client.post(
        f"/clocks/{s.clock_id}/withdraw", headers=cm(tenant), json={"reason": "Not needed."}
    )
    assert r.status_code == 200, r.text
    r = await request_draft(client, tenant, s.clock_id, language="ar")
    assert (r.status_code, r.json()["code"]) == (409, "invalid_state")

    r = await request_draft(client, tenant, uuid.uuid4())
    assert r.status_code == 404
    r = await client.get(f"/clocks/{uuid.uuid4()}/drafts", headers=cm(tenant))
    assert r.status_code == 404


async def test_viewer_cannot_draft(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = register_tenants[0]
    s, draft = await ready_draft(client, owner_engine, store, tenant)
    viewer = auth(tenant, "viewer")
    edit = {"addressee": "a", "subject": "b", "body": "c"}
    calls: list[tuple[str, str, dict[str, str] | None]] = [
        ("post", f"/clocks/{s.clock_id}/drafts", None),
        ("get", f"/clocks/{s.clock_id}/drafts", None),
        ("put", f"/drafts/{draft['id']}", edit),
        ("get", f"/drafts/{draft['id']}.docx", None),
    ]
    for method, url, body in calls:
        r = await client.request(method, url, headers=viewer, json=body)
        assert r.status_code == 403, url

    # Another tenant sees nothing.
    other = register_tenants[1]
    r = await client.get(f"/clocks/{s.clock_id}/drafts", headers=cm(other))
    assert r.status_code == 404
    r = await client.get(f"/drafts/{draft['id']}.docx", headers=cm(other))
    assert r.status_code == 404


async def test_failure_marks_failed_only_on_final_attempt(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = register_tenants[0]
    s = await running_clock(client, owner_engine, store, tenant)
    draft_id = uuid.UUID((await request_draft(client, tenant, s.clock_id)).json()["id"])

    class Broken(FakeBackend):
        async def extract(self, req: ExtractRequest) -> ExtractResult:
            raise RuntimeError("secret model text")

    with pytest.raises(DraftingError):
        await run_draft(owner_engine, store, tenant, draft_id, Broken())
    [draft] = await drafts(client, tenant, s.clock_id)
    assert draft["status"] == "generating"

    with pytest.raises(DraftingError):
        await run_draft(owner_engine, store, tenant, draft_id, Broken(), attempts=MAX_ATTEMPTS)
    [draft] = await drafts(client, tenant, s.clock_id)
    assert (draft["status"], draft["error_code"]) == ("failed", "ai_unavailable")

    # A rerun of a finished job changes nothing, and a missing draft is a no-op.
    backend = FakeBackend(extract_script={"notice_letter": result(draft_record(s))})
    await run_draft(owner_engine, store, tenant, draft_id, backend)
    assert backend.extract_requests == []
    job = ClaimedJob(
        id=uuid.uuid4(), tenant_id=tenant, kind="draft_letter", ref_id=uuid.uuid4(), attempts=1
    )
    ctx = WorkerContext(
        store=store, backends=FixedBackends(backend), directory=owners(), mailer=MemoryMailer()
    )
    await draft_letter(job, ctx)


async def test_download_docx(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
    caplog: pytest.LogCaptureFixture,
) -> None:
    tenant = register_tenants[0]
    s, draft = await ready_draft(client, owner_engine, store, tenant, language="ar")
    caplog.set_level(logging.DEBUG)
    r = await client.get(f"/drafts/{draft['id']}.docx", headers=cm(tenant))
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == DOCX_TYPE
    assert r.headers["content-disposition"] == (
        "attachment; filename=\"ENG-0456-v1.docx\"; filename*=UTF-8''ENG-0456-v1.docx"
    )
    doc = Document(io.BytesIO(r.content))
    assert DRAFT_LABEL_AR in [p.text for p in doc.sections[0].header.paragraphs]
    assert "البند التعاقدي: 20.2.1 — Duty 20.2.1" in [p.text for p in doc.paragraphs]
    assert "نشير" not in caplog.text  # draft text is never logged

    [row] = [r for r in await audit_rows(owner_engine, tenant) if r.action == "draft.downloaded"]
    assert row.target_id == draft["id"]
    assert row.data["letterhead"] is False and row.data["sent"] is False

    # An Arabic reference keeps its Unicode name in filename*; the ASCII name uses the clock.
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update letter_drafts set reference = 'مرجع' where id = :id"), {"id": draft["id"]}
        )
    r = await client.get(f"/drafts/{draft['id']}.docx", headers=cm(tenant))
    assert r.headers["content-disposition"] == (
        f'attachment; filename="draft-{s.clock_id}-v1.docx"; '
        f"filename*=UTF-8''{quote('مرجع-v1.docx')}"
    )

    # Once the notice is marked sent, the label goes.
    r = await client.post(
        f"/clocks/{s.clock_id}/sent",
        headers=cm(tenant),
        json={"sent_on": date.today().isoformat(), "signed_copy_document_id": str(s.letter_doc)},
    )
    assert r.status_code == 200, r.text
    r = await client.get(f"/drafts/{draft['id']}.docx", headers=cm(tenant))
    doc = Document(io.BytesIO(r.content))
    assert DRAFT_LABEL_AR not in [p.text for p in doc.sections[0].header.paragraphs]
    assert (await drafts(client, tenant, s.clock_id))[0]["sent"] is True

    # Drafting stays possible for a sent clock.
    r = await request_draft(client, tenant, s.clock_id)
    assert r.status_code == 202, r.text
    r = await client.get(f"/drafts/{r.json()['id']}.docx", headers=cm(tenant))
    assert (r.status_code, r.json()["code"]) == (409, "invalid_state")


async def test_download_uses_letterhead_and_falls_back(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
    caplog: pytest.LogCaptureFixture,
) -> None:
    tenant = register_tenants[0]
    _, draft = await ready_draft(client, owner_engine, store, tenant)
    head = Document()
    head.sections[0].header.paragraphs[0].text = "ACME Contracting Co."
    buffer = io.BytesIO()
    head.save(buffer)
    r = await client.put(
        "/settings/letterhead",
        headers=auth(tenant, "admin"),
        files={"file": ("letterhead.docx", buffer.getvalue(), DOCX_TYPE)},
    )
    assert r.status_code == 200, r.text

    r = await client.get(f"/drafts/{draft['id']}.docx", headers=cm(tenant))
    assert r.status_code == 200, r.text
    headers = [p.text for p in Document(io.BytesIO(r.content)).sections[0].header.paragraphs]
    assert "ACME Contracting Co." in headers and DRAFT_LABEL_EN in headers

    # The stored object goes missing: the plain layout, logged, never a 500.
    await store.delete(f"tenants/{tenant}/letterhead.docx")
    caplog.set_level(logging.WARNING)
    r = await client.get(f"/drafts/{draft['id']}.docx", headers=cm(tenant))
    assert r.status_code == 200, r.text
    headers = [p.text for p in Document(io.BytesIO(r.content)).sections[0].header.paragraphs]
    assert "ACME Contracting Co." not in headers and DRAFT_LABEL_EN in headers
    assert "letterhead" in caplog.text.lower()

    # A stored letterhead python-docx cannot open falls back the same way.
    await store.put(f"tenants/{tenant}/letterhead.docx", b"not a docx", DOCX_TYPE)
    r = await client.get(f"/drafts/{draft['id']}.docx", headers=cm(tenant))
    assert r.status_code == 200, r.text
    rows = [
        row for row in await audit_rows(owner_engine, tenant) if row.action == "draft.downloaded"
    ]
    assert [row.data["letterhead"] for row in rows] == [True, False, False]


async def test_letterhead_upload_rejects_non_docx(
    client: httpx.AsyncClient, register_tenants: list[uuid.UUID], store: ObjectStore
) -> None:
    tenant = register_tenants[0]
    for name, data in (("letter.pdf", pdf(1)), ("notes.docx", b"plain text, not a zip")):
        r = await client.put(
            "/settings/letterhead",
            headers=auth(tenant, "admin"),
            files={"file": (name, data, DOCX_TYPE)},
        )
        assert (r.status_code, r.json()["code"]) == (422, "not_docx"), name
    assert await store.keys(f"tenants/{tenant}/") == []


async def test_letter_drafts_force_row_level_security(owner_engine: AsyncEngine) -> None:
    async with owner_engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "select relrowsecurity, relforcerowsecurity from pg_class "
                    "where relname = 'letter_drafts'"
                )
            )
        ).one()
    assert tuple(row) == (True, True)


async def test_draft_shows_where_it_came_from(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = register_tenants[0]
    s = await running_clock(client, owner_engine, store, tenant)
    r = await request_draft(client, tenant, s.clock_id)
    assert r.status_code == 202, r.text
    assert (r.json()["ai_provider"], r.json()["ai_verification"]) == (None, None)
    done = replace(result(draft_record(s)), provider="Local model", verification="quotes")
    await run_draft(
        owner_engine,
        store,
        tenant,
        uuid.UUID(r.json()["id"]),
        FakeBackend(extract_script={"notice_letter": done}),
    )
    [draft] = await drafts(client, tenant, s.clock_id)
    assert draft["status"] == "ready", draft
    assert (draft["ai_provider"], draft["ai_verification"]) == ("Local model", "quotes")

    # A refused draft names no provider.
    r = await request_draft(client, tenant, s.clock_id)
    assert r.status_code == 202, r.text
    refused = replace(result(status="refused"), provider="Local model")
    await run_draft(
        owner_engine,
        store,
        tenant,
        uuid.UUID(r.json()["id"]),
        FakeBackend(extract_script={"notice_letter": refused}),
    )
    latest = next(d for d in await drafts(client, tenant, s.clock_id) if d["id"] == r.json()["id"])
    assert latest["status"] == "failed", latest
    assert (latest["ai_provider"], latest["ai_verification"]) == (None, None)


async def test_draft_that_fails_our_checks_names_no_provider(
    client: httpx.AsyncClient,
    register_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    """The provider finished, but the draft failed no_source: nothing is stored about it."""
    tenant = register_tenants[0]
    s = await running_clock(client, owner_engine, store, tenant)
    r = await request_draft(client, tenant, s.clock_id)
    assert r.status_code == 202, r.text
    scripted = replace(result(uncited=1), provider="Local model", verification="quotes")
    await run_draft(
        owner_engine,
        store,
        tenant,
        uuid.UUID(r.json()["id"]),
        FakeBackend(extract_script={"notice_letter": scripted}),
    )
    latest = next(d for d in await drafts(client, tenant, s.clock_id) if d["id"] == r.json()["id"])
    assert (latest["status"], latest["error_code"]) == ("failed", "no_source")
    assert (latest["ai_provider"], latest["ai_verification"]) == (None, None)
