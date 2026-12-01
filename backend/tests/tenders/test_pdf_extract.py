"""A bidder's priced BOQ read from a PDF by the deep model (``bid_pdf_extract``): the rows are a
draft a person reviews, edits and confirms; only the confirmation imports them, through the same
matching and storing as a spreadsheet. The fake backend answers; no model is called."""

import io
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
from pypdf import PdfReader
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.ai.fake_backend import FakeBackend
from app.ai.jobs import job_of
from app.ai.types import (
    Citation,
    ExtractedRecord,
    ExtractRequest,
    ExtractResult,
    SourceDocument,
)
from app.db import tenant_session
from app.documents.storage import ObjectStore
from app.licensing.catalogue import JOB_MODULES
from app.tenders.ai_jobs import PAGES_PER_CALL
from app.tenders.prompts import BID_PDF_EXTRACT_TASK, DATA_GUARD, bid_pdf_extract_instructions
from app.worker.handlers import HANDLERS, ON_SKIP
from tests.documents.conftest import oidc_patched, store, tenants
from tests.documents.test_intake import blank_pdf
from tests.tenders.fixtures import arabic_boq, priced_bid
from tests.tenders.test_ai_jobs import ai_tenants, done, run_queued, run_row
from tests.tenders.test_api import CM, bearer, new_tender, rows, upload
from tests.tenders.test_submission import client

__all__ = ["ai_tenants", "client", "oidc_patched", "store", "tenants"]

pytestmark = pytest.mark.usefixtures("oidc_patched")

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
TEXT_PDF = (FIXTURES / "contract_en.pdf").read_bytes()
SCANNED_PDF = (FIXTURES / "contract_ar_scanned.pdf").read_bytes()

# The priced rows of the bid, as a bidder writes them (ref, description, unit, qty, rate, amount).
BID_ROWS: list[tuple[str | None, str, str | None, Any, Any, Any]] = [
    ("1.1", "خرسانة مسلحة للأساسات", "م3", 120, 450, 54000),
    (None, "حديد التسليح", "طن", 15, 3200, 48000),
    ("2.1", "بلوك خرساني ٢٠ سم", "م2", 800, "مشمول", None),
    ("7.7", "بند غير موجود", "م2", 1, 10, 10),
    (None, "الإجمالي", None, None, None, 102010),
]


def pdf_upload(data: bytes = TEXT_PDF) -> dict[str, Any]:
    return {"file": ("priced-bid.pdf", data, "application/pdf")}


def row_record(document_id: uuid.UUID | None, page: int = 2, **fields: object) -> ExtractedRecord:
    citations = (
        [] if document_id is None else [Citation(document_id, "Priced BOQ", page, page, "4.1 ...")]
    )
    return ExtractedRecord({k: "" if v is None else str(v) for k, v in fields.items()}, citations)


def bid_records(document_id: uuid.UUID) -> list[ExtractedRecord]:
    return [
        row_record(
            document_id, page=n, ref=ref, description=desc, unit=unit, qty=q, rate=r, amount=a
        )
        for n, (ref, desc, unit, q, r, a) in enumerate(BID_ROWS, start=1)
    ]


async def tender_with_bidder(
    client: httpx.AsyncClient, tenant: uuid.UUID, name: str = "Al-Bina Co"
) -> tuple[str, str]:
    tid = await new_tender(client, tenant)
    cm = bearer(tenant, CM)
    boq = await client.post(f"/tenders/{tid}/boq", files=upload(arabic_boq()), headers=cm)
    assert boq.status_code == 200, boq.text
    return tid, await add_bidder(client, tenant, tid, name)


async def add_bidder(client: httpx.AsyncClient, tenant: uuid.UUID, tid: str, name: str) -> str:
    added = await client.post(
        f"/tenders/{tid}/bidders", json={"name": name}, headers=bearer(tenant, CM)
    )
    assert added.status_code == 201, added.text
    return str(added.json()["id"])


async def extract(
    client: httpx.AsyncClient,
    owner_engine: AsyncEngine,
    store: ObjectStore,
    tenant: uuid.UUID,
    tid: str,
    bidder_id: str,
    records: Any = bid_records,
    data: bytes = TEXT_PDF,
) -> tuple[dict[str, Any], FakeBackend]:
    """Upload the PDF, run the queued extraction on the fake backend, answer the open draft."""
    queued = await client.post(
        f"/bidders/{bidder_id}/bid-pdf", files=pdf_upload(data), headers=bearer(tenant, CM)
    )
    assert queued.status_code == 202, queued.text
    run = queued.json()
    assert (run["kind"], run["bidder_id"], run["status"]) == (
        "bid_pdf_extract",
        bidder_id,
        "queued",
    )
    document_id = uuid.UUID(run["document_id"])
    backend = FakeBackend(extract_script={BID_PDF_EXTRACT_TASK: done(*records(document_id))})
    await run_queued(owner_engine, store, run["id"], backend)
    drafts = await client.get(f"/tenders/{tid}/extraction-drafts", headers=bearer(tenant, CM))
    assert drafts.status_code == 200, drafts.text
    (draft,) = [d for d in drafts.json() if d["run_id"] == run["id"]]
    return draft, backend


def test_the_job_is_registered() -> None:
    assert "bid_pdf_extract" in HANDLERS and "bid_pdf_extract" in ON_SKIP
    assert JOB_MODULES["bid_pdf_extract"] == "tender_analysis"
    assert job_of(BID_PDF_EXTRACT_TASK) == "analysis"


def test_prompt_has_the_data_guard() -> None:
    instructions = bid_pdf_extract_instructions("SAR")
    assert DATA_GUARD in instructions
    assert "@@record" in instructions and "page" in instructions.lower()


async def test_extraction_is_a_draft_until_confirmed(
    client: httpx.AsyncClient,
    ai_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = ai_tenants[0]
    tid, bidder_id = await tender_with_bidder(client, tenant)

    def records(document_id: uuid.UUID) -> list[ExtractedRecord]:
        found = bid_records(document_id)
        # 120 x 450 = 54,000, written as 50,000: past the rules' tolerance, so flagged.
        found[0].fields["amount"] = "50,000"
        return found

    draft, backend = await extract(client, owner_engine, store, tenant, tid, bidder_id, records)
    (sent,) = backend.extract_requests
    assert sent.task == BID_PDF_EXTRACT_TASK and DATA_GUARD in sent.instructions
    assert [d.document_id for d in sent.documents] == [uuid.UUID(draft["document_id"])]

    assert (draft["status"], draft["bidder_id"]) == ("draft", bidder_id)
    assert [r["description"] for r in draft["rows"]] == [r[1] for r in BID_ROWS]  # Arabic as is
    assert [r["check"] for r in draft["rows"]] == [True, False, False, False, False]
    assert draft["rows"][0]["amount"] == "50,000"  # stored as the model read it

    # Nothing reached the bid tables, so nothing reaches the rules.
    assert await rows(owner_engine, "select id from bids where tender_id = :t", t=tid) == []
    assert await rows(owner_engine, "select id from bid_rates where tender_id = :t", t=tid) == []
    levelled = await client.post(f"/tenders/{tid}/levelling/run", headers=bearer(tenant, CM))
    assert levelled.status_code == 200, levelled.text
    assert levelled.json()["bids"] == []
    tender = (await client.get(f"/tenders/{tid}", headers=bearer(tenant, CM))).json()
    assert tender["bidders"][0]["bid"] is None

    # A second upload while the draft is open is refused.
    again = await client.post(
        f"/bidders/{bidder_id}/bid-pdf", files=pdf_upload(), headers=bearer(tenant, CM)
    )
    assert (again.status_code, again.json()["code"]) == (409, "draft_open")

    # The run is listed with its bidder and document, and the draft is readable on its own.
    runs = (await client.get(f"/tenders/{tid}/ai-runs", headers=bearer(tenant, "viewer"))).json()
    (run,) = [r for r in runs if r["kind"] == "bid_pdf_extract"]
    assert (run["status"], run["bidder_id"]) == ("done", bidder_id)
    one = await client.get(f"/extraction-drafts/{draft['id']}", headers=bearer(tenant, "viewer"))
    assert one.status_code == 200 and one.json()["rows"] == draft["rows"]


async def test_every_row_carries_a_page_citation(
    client: httpx.AsyncClient,
    ai_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = ai_tenants[0]
    tid, bidder_id = await tender_with_bidder(client, tenant)
    other_document = uuid.uuid4()

    def records(document_id: uuid.UUID) -> list[ExtractedRecord]:
        def priced(cited_by: uuid.UUID | None, page: int = 2) -> ExtractedRecord:
            return row_record(
                cited_by, page, ref="1.1", description="خرسانة", unit="م3", qty=1, rate=2, amount=2
            )

        return [
            priced(document_id, page=3),
            priced(None),  # no citation
            priced(other_document),  # cites a document not sent
            row_record(document_id, page=4, ref="1.2", description="", qty="1"),  # no description
        ]

    draft, _ = await extract(client, owner_engine, store, tenant, tid, bidder_id, records)
    assert len(draft["rows"]) == 1
    (row,) = draft["rows"]
    assert (row["page"], row["document_id"]) == (3, draft["document_id"])
    assert row["cited_text"] and row["id"]
    run = await run_row(owner_engine, draft["run_id"])
    assert (run.status, run.uncited_count, run.invalid_count) == ("done", 2, 1)

    # A run whose every record is uncited fails and leaves no draft.
    await client.post(f"/extraction-drafts/{draft['id']}/discard", headers=bearer(tenant, CM))
    queued = await client.post(
        f"/bidders/{bidder_id}/bid-pdf", files=pdf_upload(), headers=bearer(tenant, CM)
    )
    assert queued.status_code == 202, queued.text
    uncited = FakeBackend(
        extract_script={BID_PDF_EXTRACT_TASK: done(row_record(None, description="x", rate="1"))}
    )
    await run_queued(owner_engine, store, queued.json()["id"], uncited)
    failed = await run_row(owner_engine, queued.json()["id"])
    assert (failed.status, failed.error_code) == ("failed", "no_rows")
    found = await rows(
        owner_engine, "select id from bid_extraction_drafts where run_id = :r", r=failed.id
    )
    assert found == []


async def test_confirmed_draft_goes_through_the_normal_import(
    client: httpx.AsyncClient,
    ai_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = ai_tenants[0]
    cm = bearer(tenant, CM)
    tid, bidder_id = await tender_with_bidder(client, tenant)

    def records(document_id: uuid.UUID) -> list[ExtractedRecord]:
        found = bid_records(document_id)
        found[0].fields["amount"] = "50000"
        return found

    draft, _ = await extract(client, owner_engine, store, tenant, tid, bidder_id, records)
    edited = [{k: r[k] for k in ("id", "ref", "description", "unit", "qty", "rate", "amount")}
              for r in draft["rows"]]  # fmt: skip
    edited[0]["amount"] = "54,000"  # the reviewer corrects the misread amount
    unmatched_id = edited[3]["id"]
    edited = [r for r in edited if r["id"] != unmatched_id]  # and drops the row matching nothing
    patched = await client.patch(
        f"/extraction-drafts/{draft['id']}", json={"rows": edited}, headers=cm
    )
    assert patched.status_code == 200, patched.text
    body = patched.json()
    assert [r["check"] for r in body["rows"]] == [False, False, False, False]
    assert body["rows"][0]["page"] == 1  # the citation stays with its row
    # A row the draft never had cannot be added: it would have no citation.
    stranger = await client.patch(
        f"/extraction-drafts/{draft['id']}",
        json={"rows": [{**edited[0], "id": str(uuid.uuid4())}]},
        headers=cm,
    )
    assert (stranger.status_code, stranger.json()["code"]) == (422, "unknown_row")
    # A row without a description is refused in words, not saved.
    for blank in ("", "   "):
        empty = await client.patch(
            f"/extraction-drafts/{draft['id']}",
            json={"rows": [{**edited[0], "description": blank}, *edited[1:]]},
            headers=cm,
        )
        assert (empty.status_code, empty.json()["code"]) == (422, "empty_description")
        assert empty.json()["detail"] == "Every row needs a description. Remove the row instead."

    confirmed = await client.post(f"/extraction-drafts/{draft['id']}/confirm", headers=cm)
    assert confirmed.status_code == 200, confirmed.text
    result = confirmed.json()
    assert result["draft"]["status"] == "confirmed"
    assert result["draft"]["confirmed_by"] == "user-1"
    report = result["import"]
    assert (report["matched"], report["matched_by_ref"], report["unmatched_rows"]) == (3, 2, [])
    assert report["stated_total"] == "102010"

    (bid,) = await rows(owner_engine, "select * from bids where tender_id = :t", t=tid)
    # R17: who confirmed is in the draft and the audit, never in the file name.
    assert bid.source_filename == f"{draft['document_title']} (AI extraction, confirmed)"
    assert "@" not in bid.source_filename
    rates = await rows(
        owner_engine,
        "select i.ref, r.rate, r.amount, r.note from bid_rates r "
        "join boq_items i on i.id = r.boq_item_id where r.bid_id = :b order by i.seq",
        b=bid.id,
    )
    assert [(r.ref, r.rate, r.amount, r.note) for r in rates] == [
        ("1.1", 450, 54000, None),
        ("1.2", 3200, 48000, None),
        ("2.1", None, None, "مشمول"),
        ("2.2", None, None, None),
    ]
    events = await rows(
        owner_engine,
        "select action, target_id, data from audit_events where tenant_id = :t "
        "and action like 'tender.%' order by id",
        t=tenant,
    )
    actions = [e.action for e in events]
    assert actions.index("tender.extraction_edited") < actions.index("tender.bid_imported")
    assert actions.index("tender.bid_imported") < actions.index("tender.extraction_confirmed")
    (confirm_event,) = [e for e in events if e.action == "tender.extraction_confirmed"]
    assert confirm_event.target_id == draft["id"]
    assert confirm_event.data["bid_id"] == str(bid.id)

    # The draft is closed, and the levelling now sees the bid.
    for call in (
        client.post(f"/extraction-drafts/{draft['id']}/confirm", headers=cm),
        client.post(f"/extraction-drafts/{draft['id']}/discard", headers=cm),
        client.patch(f"/extraction-drafts/{draft['id']}", json={"rows": edited}, headers=cm),
    ):
        closed = await call
        assert (closed.status_code, closed.json()["code"]) == (409, "draft_closed")
    levelled = await client.post(f"/tenders/{tid}/levelling/run", headers=cm)
    assert [b["name"] for b in levelled.json()["bids"]] == ["Al-Bina Co"]


async def test_confirm_and_xlsx_give_identical_rates(
    client: httpx.AsyncClient,
    ai_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = ai_tenants[0]
    cm = bearer(tenant, CM)
    tid, from_pdf = await tender_with_bidder(client, tenant, "From PDF")
    from_xlsx = await add_bidder(client, tenant, tid, "From XLSX")

    imported = await client.post(
        f"/bidders/{from_xlsx}/bid", files=upload(priced_bid(BID_ROWS)), headers=cm
    )
    assert imported.status_code == 200, imported.text
    draft, _ = await extract(client, owner_engine, store, tenant, tid, from_pdf)
    confirmed = await client.post(f"/extraction-drafts/{draft['id']}/confirm", headers=cm)
    assert confirmed.status_code == 200, confirmed.text

    def report(view: dict[str, Any]) -> tuple[Any, ...]:
        unmatched = [(r["ref"], r["description"], r["reason"]) for r in view["unmatched_rows"]]
        return (view["matched"], view["matched_by_ref"], view["stated_total"], unmatched)

    assert report(confirmed.json()["import"]) == report(imported.json())

    async def rates(bidder_id: str) -> list[tuple[Any, ...]]:
        found = await rows(
            owner_engine,
            "select r.boq_item_id, r.rate, r.amount, r.note from bid_rates r "
            "join bids b on b.id = r.bid_id where b.bidder_id = :b order by r.boq_item_id",
            b=bidder_id,
        )
        return [tuple(r) for r in found]

    assert await rates(from_pdf) == await rates(from_xlsx)
    assert len(await rates(from_pdf)) == 4
    totals = await rows(
        owner_engine,
        "select stated_total from bids where tender_id = :t order by created_at",
        t=tid,
    )
    assert totals[0].stated_total == totals[1].stated_total == 102010


async def test_non_editor_cannot_upload_patch_confirm_or_discard(
    client: httpx.AsyncClient,
    ai_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = ai_tenants[0]
    viewer = bearer(tenant, "viewer", sub="v1")
    tid, bidder_id = await tender_with_bidder(client, tenant)
    refused = await client.post(f"/bidders/{bidder_id}/bid-pdf", files=pdf_upload(), headers=viewer)
    assert refused.status_code == 403
    draft, _ = await extract(client, owner_engine, store, tenant, tid, bidder_id)
    url = f"/extraction-drafts/{draft['id']}"
    for call in (
        client.patch(url, json={"rows": []}, headers=viewer),
        client.post(f"{url}/confirm", headers=viewer),
        client.post(f"{url}/discard", headers=viewer),
    ):
        assert (await call).status_code == 403
    assert (await client.get(url, headers=viewer)).json()["status"] == "draft"
    assert await rows(owner_engine, "select id from bids where tender_id = :t", t=tid) == []

    # An editor may discard it; a new upload is then allowed.
    discarded = await client.post(f"{url}/discard", headers=bearer(tenant, CM))
    assert (discarded.status_code, discarded.json()["status"]) == (200, "discarded")
    again = await client.post(
        f"/bidders/{bidder_id}/bid-pdf", files=pdf_upload(), headers=bearer(tenant, CM)
    )
    assert again.status_code == 202, again.text


async def _scanned_run(
    client: httpx.AsyncClient,
    tenant: uuid.UUID,
    bidder_id: str,
) -> dict[str, Any]:
    queued = await client.post(
        f"/bidders/{bidder_id}/bid-pdf", files=pdf_upload(SCANNED_PDF), headers=bearer(tenant, CM)
    )
    assert queued.status_code == 202, queued.text  # a scan is accepted at upload
    run: dict[str, Any] = queued.json()
    return run


async def test_a_scan_without_text_is_accepted_and_read_natively(
    client: httpx.AsyncClient,
    ai_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = ai_tenants[0]
    tid, bidder_id = await tender_with_bidder(client, tenant)
    run = await _scanned_run(client, tenant, bidder_id)
    assert (
        len(await rows(owner_engine, "select id from documents where tenant_id = :t", t=tenant))
        == 1
    )
    native = done(*bid_records(uuid.UUID(run["document_id"])))
    native.verification = "native"
    await run_queued(
        owner_engine, store, run["id"], FakeBackend(extract_script={BID_PDF_EXTRACT_TASK: native})
    )
    assert (await run_row(owner_engine, run["id"])).status == "done"
    drafts = await client.get(f"/tenders/{tid}/extraction-drafts", headers=bearer(tenant, CM))
    assert len(drafts.json()) == 1


async def test_a_file_that_is_not_a_pdf_is_refused_415(
    client: httpx.AsyncClient,
    ai_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = ai_tenants[0]
    tid, bidder_id = await tender_with_bidder(client, tenant)
    not_pdf = await client.post(
        f"/bidders/{bidder_id}/bid-pdf",
        files={"file": ("bid.pdf", b"not a pdf", "application/pdf")},
        headers=bearer(tenant, CM),
    )
    assert (not_pdf.status_code, not_pdf.json()["code"]) == (415, "not_pdf")
    assert await rows(owner_engine, "select id from documents where tenant_id = :t", t=tenant) == []
    assert (
        await rows(owner_engine, "select id from tender_ai_runs where tender_id = :t", t=tid) == []
    )
    assert [k for k in await store.keys(f"{tenant}/") if k.endswith(".pdf")] == []


async def test_a_scan_with_a_quotes_provider_fails_no_text_layer(
    client: httpx.AsyncClient,
    ai_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = ai_tenants[0]
    tid, bidder_id = await tender_with_bidder(client, tenant)
    run = await _scanned_run(client, tenant, bidder_id)
    quotes = done(*bid_records(uuid.UUID(run["document_id"])))
    quotes.verification = "quotes"
    await run_queued(
        owner_engine, store, run["id"], FakeBackend(extract_script={BID_PDF_EXTRACT_TASK: quotes})
    )
    failed = await run_row(owner_engine, run["id"])
    assert (failed.status, failed.error_code) == ("failed", "no_text_layer")
    drafts = await client.get(f"/tenders/{tid}/extraction-drafts", headers=bearer(tenant, CM))
    assert drafts.json() == []


async def test_a_text_pdf_with_a_quotes_provider_still_completes(
    client: httpx.AsyncClient,
    ai_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = ai_tenants[0]
    tid, bidder_id = await tender_with_bidder(client, tenant)
    queued = (
        await client.post(
            f"/bidders/{bidder_id}/bid-pdf", files=pdf_upload(), headers=bearer(tenant, CM)
        )
    ).json()
    quotes = done(*bid_records(uuid.UUID(queued["document_id"])))
    quotes.verification = "quotes"
    await run_queued(
        owner_engine,
        store,
        queued["id"],
        FakeBackend(extract_script={BID_PDF_EXTRACT_TASK: quotes}),
    )
    assert (await run_row(owner_engine, queued["id"])).status == "done"
    assert (
        len(
            (
                await client.get(f"/tenders/{tid}/extraction-drafts", headers=bearer(tenant, CM))
            ).json()
        )
        == 1
    )


async def test_scripted_demo_backend_answers_the_extraction() -> None:
    from app.demo.pack import EMPTY_TRUTH
    from app.demo.scripted import ScriptedDemoBackend

    demo = ScriptedDemoBackend(EMPTY_TRUTH)
    doc = SourceDocument(uuid.uuid4(), "Priced BOQ", TEXT_PDF)
    answer = await demo.extract(
        ExtractRequest(BID_PDF_EXTRACT_TASK, [doc], bid_pdf_extract_instructions("SAR"))
    )
    assert answer.status == "done" and answer.records
    for record in answer.records:
        assert record.fields["description"]
        assert [c.document_id for c in record.citations] == [doc.document_id]


async def test_drafts_are_tenant_isolated_and_checked(
    client: httpx.AsyncClient,
    ai_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    own, other = ai_tenants
    tid, bidder_id = await tender_with_bidder(client, own)
    draft, _ = await extract(client, owner_engine, store, own, tid, bidder_id)

    flags = await rows(
        owner_engine,
        "select relrowsecurity, relforcerowsecurity from pg_class "
        "where relname = 'bid_extraction_drafts' and relkind = 'r'",
    )
    assert [tuple(f) for f in flags] == [(True, True)]
    for tenant, expected in ((own, 1), (other, 0)):
        async with tenant_session(tenant) as session:
            count = await session.execute(text("select count(*) from bid_extraction_drafts"))
            assert count.scalar_one() == expected
    hidden = await client.get(f"/extraction-drafts/{draft['id']}", headers=bearer(other, CM))
    assert hidden.status_code == 404

    for sql in (
        "update bid_extraction_drafts set status = 'pending'",
        "update bid_extraction_drafts set status = 'confirmed'",  # without who and when
        "update bid_extraction_drafts set rows = '{}'::jsonb",
        "update tender_ai_runs set bidder_id = null where kind = 'bid_pdf_extract'",
    ):
        with pytest.raises(IntegrityError, match="check"):
            async with tenant_session(own) as session:
                await session.execute(text(sql))


class PagedBackend(FakeBackend):
    """Answers each part with two rows citing its first and last page; ``fail_part`` (1-based)
    answers that part with an error instead."""

    def __init__(self, fail_part: int | None = None) -> None:
        super().__init__()
        self.fail_part = fail_part

    async def extract(self, req: ExtractRequest) -> ExtractResult:
        self.extract_requests.append(req)
        (doc,) = req.documents
        pages = len(PdfReader(io.BytesIO(doc.pdf_bytes)).pages)
        title = doc.title
        if self.fail_part is not None and f"pages {1 + (self.fail_part - 1) * 15}-" in title:
            return ExtractResult("error", [], 0, "fake", 0, 0, error_code="ai_unavailable")
        records = [
            ExtractedRecord(
                {"ref": f"{title}:{page}", "description": f"row on part page {page}"},
                [Citation(doc.document_id, title, page, page, f"part page {page}")],
            )
            for page in (pages, 1)  # written last page first: the merge orders by page
        ]
        return ExtractResult("done", records, 0, "fake", 0, 0)


async def queue_paged(
    client: httpx.AsyncClient, owner_engine: AsyncEngine, store: ObjectStore, tenant: uuid.UUID
) -> tuple[str, str]:
    """Upload a PDF, then replace the stored copy with a 32-page one; the queued run's id."""
    tid, bidder_id = await tender_with_bidder(client, tenant)
    queued = await client.post(
        f"/bidders/{bidder_id}/bid-pdf", files=pdf_upload(), headers=bearer(tenant, CM)
    )
    assert queued.status_code == 202, queued.text
    (key,) = await rows(
        owner_engine,
        "select storage_key from documents where id = :d",
        d=queued.json()["document_id"],
    )
    await store.put(key.storage_key, blank_pdf(32), "application/pdf")
    return tid, queued.json()["id"]


async def test_a_long_pdf_is_read_in_parts_of_fifteen_pages(
    client: httpx.AsyncClient,
    ai_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = ai_tenants[0]
    tid, run_id = await queue_paged(client, owner_engine, store, tenant)
    backend = PagedBackend()
    await run_queued(owner_engine, store, run_id, backend)

    assert PAGES_PER_CALL == 15
    sent = backend.extract_requests
    assert len(sent) == 3
    assert sorted(len(PdfReader(io.BytesIO(r.documents[0].pdf_bytes)).pages) for r in sent) == [
        2,
        15,
        15,
    ]
    for request in sent:
        assert DATA_GUARD in request.instructions
        assert "of a 32-page priced BOQ" in request.instructions

    drafts = (
        await client.get(f"/tenders/{tid}/extraction-drafts", headers=bearer(tenant, CM))
    ).json()
    (draft,) = drafts
    # Each part's pages are moved back to the document's pages; the rows come in page order.
    assert [r["page"] for r in draft["rows"]] == [1, 15, 16, 30, 31, 32]
    assert all(r["document_id"] == draft["document_id"] for r in draft["rows"])
    assert [r["cited_text"] for r in draft["rows"]] == [
        "part page 1", "part page 15", "part page 1", "part page 15", "part page 1", "part page 2"
    ]  # fmt: skip


async def test_a_failed_part_fails_the_run_and_keeps_no_draft(
    client: httpx.AsyncClient,
    ai_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = ai_tenants[0]
    _, run_id = await queue_paged(client, owner_engine, store, tenant)
    await run_queued(owner_engine, store, run_id, PagedBackend(fail_part=2))
    run = await run_row(owner_engine, run_id)
    assert (run.status, run.error_code) == ("failed", "ai_unavailable")
    found = await rows(
        owner_engine, "select id from bid_extraction_drafts where run_id = :r", r=run_id
    )
    assert found == []


async def test_confirming_rows_without_an_item_is_refused(
    client: httpx.AsyncClient,
    ai_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = ai_tenants[0]
    tid, bidder_id = await tender_with_bidder(client, tenant)

    def records(document_id: uuid.UUID) -> list[ExtractedRecord]:
        return [
            row_record(document_id, description="أعمال الخرسانة"),  # a heading
            row_record(document_id, description="الإجمالي", amount="100"),  # a total
        ]

    draft, _ = await extract(client, owner_engine, store, tenant, tid, bidder_id, records)
    refused = await client.post(
        f"/extraction-drafts/{draft['id']}/confirm", headers=bearer(tenant, CM)
    )
    assert (refused.status_code, refused.json()["code"]) == (422, "no_items")
    assert await rows(owner_engine, "select id from bids where tender_id = :t", t=tid) == []
