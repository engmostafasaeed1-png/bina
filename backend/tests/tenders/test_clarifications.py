"""The clarification and negotiation pack (``bid_clarifications``, ``app.tenders.deep_jobs``)
against the fake backend. No model is called."""

import uuid
from typing import Any

import httpx
import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncEngine

from app.ai.fake_backend import FakeBackend
from app.ai.types import AnswerPart, AskRequest, AskResult
from app.db import tenant_session
from app.demo.pack import EMPTY_TRUTH
from app.demo.scripted import CLARIFICATIONS_AR, CLARIFICATIONS_EN, ScriptedDemoBackend
from app.documents.storage import ObjectStore
from app.tenders.deep_jobs import bid_clarifications, check_draft
from app.tenders.figures import numbers as _numbers
from app.tenders.models import Tender, TenderFinding
from app.tenders.prompts import DATA_GUARD, bid_clarifications_instructions
from app.worker.handlers import HANDLERS
from tests.documents.conftest import oidc_patched, store, tenants
from tests.tenders.test_ai_jobs import _bid_ready, ai_tenants, run_queued, run_row
from tests.tenders.test_api import CM, bearer, client

__all__ = ["ai_tenants", "client", "oidc_patched", "store", "tenants"]

pytestmark = pytest.mark.usefixtures("oidc_patched")

ARABIC_LINE = "Write Arabic only"


class _Drafting(FakeBackend):
    """Answers the English call with ``en`` and the Arabic call with ``ar``; the language named
    in ``refuse`` is refused instead."""

    def __init__(self, en: str, ar: str, refuse: str | None = None) -> None:
        super().__init__()
        self.texts = {"en": en, "ar": ar}
        self.refuse = refuse

    async def ask(self, req: AskRequest) -> AskResult:
        await super().ask(req)
        language = "ar" if ARABIC_LINE in req.instructions else "en"
        if language == self.refuse:
            return AskResult("refused", [], "fake-deep", 0, 0)
        part = AnswerPart(self.texts[language], [])
        return AskResult("answered", [part], "fake-deep", 10, 5, provider="X")


def test_the_handler_is_registered() -> None:
    assert HANDLERS["bid_clarifications"] is bid_clarifications


def test_the_prompt_holds_the_sheet_the_guard_and_the_language() -> None:
    en = bid_clarifications_instructions("FACTS\nB1: x\n", "en")
    ar = bid_clarifications_instructions("FACTS\nB1: x\n", "ar")
    assert DATA_GUARD in en and DATA_GUARD in ar
    assert "Write English only" in en and ARABIC_LINE in ar
    assert en.rstrip().endswith("B1: x") and "Negotiation brief" in en and "موجز التفاوض" in ar


async def test_both_languages_are_stored_with_the_bid_scoped_sheet(
    client: httpx.AsyncClient,
    ai_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = ai_tenants[0]
    tid, ids, letter, _ = await _bid_ready(client, store, tenant)
    cm, viewer = bearer(tenant, CM), bearer(tenant, "viewer", sub="v1")

    # nothing yet; a missing bid; a viewer may not queue
    empty = await client.get(f"/bids/{ids['A']}/clarifications", headers=viewer)
    assert empty.status_code == 200 and empty.json() == {"run": None, "draft": None}
    missing = uuid.uuid4()
    assert (await client.post(f"/bids/{missing}/clarifications", headers=cm)).status_code == 404
    assert (await client.get(f"/bids/{missing}/clarifications", headers=cm)).status_code == 404
    forbidden = await client.post(f"/bids/{ids['A']}/clarifications", headers=viewer)
    assert forbidden.status_code == 403

    async with tenant_session(tenant) as session:
        session.add(
            TenderFinding(
                tenant_id=tenant,
                tender_id=uuid.UUID(tid),
                bid_id=ids["A"],
                kind="arithmetic",
                severity="high",
                source="rule",
                figures={"stated": "10"},
                title="Validity 60 days",
            )
        )
    queued = await client.post(f"/bids/{ids['A']}/clarifications", headers=cm)
    assert queued.status_code == 202, queued.text
    run = queued.json()
    assert (run["kind"], run["bid_id"], run["status"]) == (
        "bid_clarifications",
        str(ids["A"]),
        "queued",
    )
    again = await client.post(f"/bids/{ids['A']}/clarifications", headers=cm)
    assert (again.status_code, again.json()["code"]) == (409, "run_in_progress")
    other = await client.post(f"/bids/{ids['B']}/clarifications", headers=cm)
    assert other.status_code == 202  # another bid may run meanwhile

    backend = _Drafting(
        "Clarification questions\n1. F1: confirm the validity.\n\nNegotiation brief\nPress.",
        "أسئلة التوضيح\n1. F1: أكّد الصلاحية.\n\nموجز التفاوض\nاضغط.",
    )
    await run_queued(owner_engine, store, run["id"], backend)

    english, arabic = backend.requests
    assert [english.task, arabic.task] == ["bid_clarifications"] * 2
    assert "Write English only" in english.instructions
    assert ARABIC_LINE in arabic.instructions
    for request in (english, arabic):
        assert DATA_GUARD in request.instructions
        assert "scope: bid B1 only" in request.instructions  # the sheet of this bid
        assert "F1: arithmetic | high | B1" in request.instructions
        assert [d.document_id for d in request.documents] == [letter]

    finished = await run_row(owner_engine, run["id"])
    assert (finished.status, finished.error_code, finished.invalid_count) == ("done", None, 0)
    assert finished.result["en"].startswith("Clarification questions")
    assert finished.result["ar"].startswith("أسئلة التوضيح")
    view = (await client.get(f"/bids/{ids['A']}/clarifications", headers=viewer)).json()
    assert view["run"]["status"] == "done"
    draft = view["draft"]
    assert set(draft) == {"run_id", "en", "ar", "model", "drafted_at"}
    assert draft["en"].endswith("Press.") and draft["ar"].endswith("اضغط.")
    assert draft["model"] == "fake-deep" and draft["drafted_at"]
    # the other bid has no draft yet
    other_view = (await client.get(f"/bids/{ids['B']}/clarifications", headers=viewer)).json()
    assert other_view["draft"] is None


async def test_a_bid_without_a_letter_sends_no_document_and_bad_lines_are_dropped(
    client: httpx.AsyncClient,
    ai_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = ai_tenants[0]
    _, ids, _, _ = await _bid_ready(client, store, tenant)
    cm = bearer(tenant, CM)
    run = (await client.post(f"/bids/{ids['B']}/clarifications", headers=cm)).json()
    backend = _Drafting(
        "Clarification questions\n1. Confirm the scope.\n2. Explain F9.\n3. Confirm 987654 days.",
        "أسئلة التوضيح\n1. أكّد النطاق.\n2. اشرح البند F8.\n3. أكّد ٩٨٧٦٥٤ يوماً.",
    )
    await run_queued(owner_engine, store, run["id"], backend)
    assert all(r.documents == [] for r in backend.requests)
    finished = await run_row(owner_engine, run["id"])
    assert (finished.status, finished.invalid_count) == ("done", 4)
    assert finished.result["en"] == "Clarification questions\n1. Confirm the scope."
    assert finished.result["ar"] == "أسئلة التوضيح\n1. أكّد النطاق."
    listed = (await client.get(f"/bids/{ids['B']}/clarifications", headers=cm)).json()
    assert listed["run"]["invalid_count"] == 4


async def test_another_bids_finding_id_is_dropped(
    client: httpx.AsyncClient,
    ai_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    """The bid-scoped sheet does not show another bid's findings, so their ids are not valid."""
    tenant = ai_tenants[0]
    tid, ids, _, _ = await _bid_ready(client, store, tenant)
    cm = bearer(tenant, CM)
    async with tenant_session(tenant) as session:
        session.add(
            TenderFinding(
                tenant_id=tenant,
                tender_id=uuid.UUID(tid),
                bid_id=ids["A"],
                kind="arithmetic",
                severity="high",
                source="rule",
                figures={"stated": "10"},
                title="Bid A only",
            )
        )
    run = (await client.post(f"/bids/{ids['B']}/clarifications", headers=cm)).json()
    backend = _Drafting(
        "Clarification questions\n1. Confirm the scope.\n2. Explain F1.",
        "أسئلة التوضيح\n1. أكّد النطاق.\n2. اشرح F1.",
    )
    await run_queued(owner_engine, store, run["id"], backend)
    assert "F1:" not in backend.requests[0].instructions  # not on bid B's sheet
    finished = await run_row(owner_engine, run["id"])
    assert (finished.status, finished.invalid_count) == ("done", 2)
    assert finished.result["en"] == "Clarification questions\n1. Confirm the scope."


def test_check_draft_keeps_sheet_figures_in_any_digits_and_drops_the_rest() -> None:
    sheet = _numbers("B1: 1,250.50 | 3\nF2: x | 12.5")
    listed = {"F1", "F2"}
    assert sheet >= {"1250.5", "12.5", "3", "1", "2"}
    text = "\n".join(
        [
            "Heading",
            "1. Confirm 1,250.50 SAR for F2.",  # a sheet figure
            "2) أكّد ١٢٥٠٫٥٠ للبند F2.",  # the same figure in Arabic-Indic digits
            "3. The letter says 4,000 on page 2.",  # a figure only the letter has
            "4. See F7 about the bond.",  # an id the sheet does not list
            "5. Check F2،وB1 on I1.1.",  # ids next to Arabic letters, and sheet ids
        ]
    )
    kept, dropped = check_draft(text, listed, sheet)
    assert dropped == 2
    assert kept.splitlines() == [
        "Heading",
        "1. Confirm 1,250.50 SAR for F2.",
        "2) أكّد ١٢٥٠٫٥٠ للبند F2.",
        "5. Check F2،وB1 on I1.1.",
    ]
    # a figure glued to letters is still a figure (SAR1250000.00, x1.15), not an id
    assert check_draft("1. Pay SAR1250000.00 now.", listed, sheet) == ("", 1)
    assert check_draft("1. Pay SR 1250000 now.", listed, sheet) == ("", 1)
    assert check_draft("1. Apply x1.15 uplift.", listed, sheet) == ("", 1)
    assert check_draft("1. Check B1, F1, I1.1 and W2.", listed, sheet)[1] == 0
    # an id touching an Arabic letter is still read
    assert check_draft("اقرأF9", listed, sheet) == ("", 1)


async def test_a_draft_with_nothing_valid_left_fails_the_run(
    client: httpx.AsyncClient,
    ai_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = ai_tenants[0]
    _, ids, _, _ = await _bid_ready(client, store, tenant)
    cm = bearer(tenant, CM)
    run = (await client.post(f"/bids/{ids['A']}/clarifications", headers=cm)).json()
    backend = _Drafting("Confirm F9.\nThe letter offers 987654.", "أكّد البند F9.")
    await run_queued(owner_engine, store, run["id"], backend)
    failed = await run_row(owner_engine, run["id"])
    assert (failed.status, failed.error_code, failed.result) == ("failed", "draft_rejected", None)
    assert failed.invalid_count == 3
    view = (await client.get(f"/bids/{ids['A']}/clarifications", headers=cm)).json()
    assert view["draft"] is None


def test_the_prompt_takes_figures_from_the_sheet_only() -> None:
    text = bid_clarifications_instructions("FACTS\n", "en")
    assert "only in the letter" in text and "quote the words" not in text
    assert "paraphrase" in text


@pytest.mark.parametrize("failing", ["en", "ar"])
async def test_a_failed_language_fails_the_run_and_stores_nothing(
    client: httpx.AsyncClient,
    ai_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
    failing: str,
) -> None:
    tenant = ai_tenants[0]
    _, ids, _, _ = await _bid_ready(client, store, tenant)
    cm = bearer(tenant, CM)
    run = (await client.post(f"/bids/{ids['A']}/clarifications", headers=cm)).json()
    await run_queued(owner_engine, store, run["id"], _Drafting("A draft.", "A draft.", failing))
    failed = await run_row(owner_engine, run["id"])
    assert (failed.status, failed.error_code, failed.result) == ("failed", "refused", None)
    view = (await client.get(f"/bids/{ids['A']}/clarifications", headers=cm)).json()
    assert view["draft"] is None
    assert (view["run"]["status"], view["run"]["error_code"]) == ("failed", "refused")


async def test_an_empty_language_fails_the_run(
    client: httpx.AsyncClient,
    ai_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = ai_tenants[0]
    _, ids, _, _ = await _bid_ready(client, store, tenant)
    run = (await client.post(f"/bids/{ids['A']}/clarifications", headers=bearer(tenant, CM))).json()
    await run_queued(owner_engine, store, run["id"], _Drafting("A draft.", "  "))
    failed = await run_row(owner_engine, run["id"])
    assert (failed.status, failed.error_code, failed.result) == ("failed", "empty_answer", None)


async def test_a_decided_tender_refuses_the_pack(
    client: httpx.AsyncClient,
    ai_tenants: list[uuid.UUID],
    store: ObjectStore,
) -> None:
    tenant = ai_tenants[0]
    tid, ids, _, _ = await _bid_ready(client, store, tenant)
    cm = bearer(tenant, CM)
    async with tenant_session(tenant) as session:
        await session.execute(
            update(Tender).where(Tender.id == uuid.UUID(tid)).values(status="cancelled")
        )
    refused = await client.post(f"/bids/{ids['A']}/clarifications", headers=cm)
    assert (refused.status_code, refused.json()["code"]) == (409, "tender_decided")
    # reading stays allowed
    assert (await client.get(f"/bids/{ids['A']}/clarifications", headers=cm)).status_code == 200


async def test_the_demo_backend_writes_the_pack_in_each_language() -> None:
    backend = ScriptedDemoBackend(EMPTY_TRUTH)
    expected: dict[Any, str] = {"en": CLARIFICATIONS_EN, "ar": CLARIFICATIONS_AR}
    for language, text in expected.items():
        result = await backend.ask(
            AskRequest(
                question="Write the pack.",
                documents=[],
                instructions=bid_clarifications_instructions("FACTS\n", language),
                task="bid_clarifications",
            )
        )
        assert result.status == "answered" and result.parts[0].text == text
        assert result.input_tokens == 0 and result.output_tokens == 0
