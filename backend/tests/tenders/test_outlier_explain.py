"""The outlier explanations (``outlier_explain``, ``app.tenders.deep_jobs``) against the fake
backend: notes land on findings by their facts-sheet id, and a rule re-run keeps them. No model
is called."""

import uuid
from typing import Any

import httpx
import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncEngine

from app.ai.fake_backend import FakeBackend
from app.ai.types import Citation, ExtractedRecord, ExtractRequest, ExtractResult, SourceDocument
from app.db import tenant_session
from app.documents.storage import ObjectStore
from app.tenders.facts import finding_ids, open_findings
from app.tenders.models import Tender, TenderFinding
from app.tenders.prompts import DATA_GUARD, outlier_explain_instructions, outlier_ids
from app.worker.handlers import HANDLERS
from tests.documents.conftest import oidc_patched, store, tenants
from tests.tenders.test_ai_jobs import (
    PDF,
    _bid_ready,
    ai_tenants,
    document,
    done,
    run_queued,
    run_row,
)
from tests.tenders.test_api import CM, bearer, client, new_tender
from tests.tenders.test_deep_risk_verify import SCANNED, attach, cited
from tests.tenders.test_levelling_api import seed

__all__ = ["ai_tenants", "client", "oidc_patched", "store", "tenants"]

pytestmark = pytest.mark.usefixtures("oidc_patched")

OUTLIERS = ("outlier_bidders", "unbalanced")


def note(finding: str, *documents: uuid.UUID, text: str = "The spec adds scope.") -> Any:
    return cited(*documents, finding=finding, explanation=text)


async def sheet(tenant: uuid.UUID, tid: str) -> dict[str, TenderFinding]:
    """The tender's open findings by their ``F<n>`` id on the facts sheet."""
    async with tenant_session(tenant) as session:
        facts = await open_findings(session, uuid.UUID(tid))
        rows = {
            r.id: r
            for r in (
                await session.execute(
                    select(TenderFinding).where(TenderFinding.id.in_([f.id for f in facts]))
                )
            ).scalars()
        }
        return {fid: rows[i] for fid, i in finding_ids(facts).items()}


async def findings_by_id(client: httpx.AsyncClient, tid: str, cm: dict[str, str]) -> dict[str, Any]:
    listed = (await client.get(f"/tenders/{tid}/findings", headers=cm)).json()
    return {f["id"]: f for f in listed}


async def _levelled(
    client: httpx.AsyncClient, store: ObjectStore, tenant: uuid.UUID
) -> tuple[str, dict[str, uuid.UUID], uuid.UUID, dict[str, str]]:
    """The levelling seed with its rules run (an outlier_bidders on C, an arithmetic on A, a
    missing_rate on B), and one more outlier of another kind (unbalanced) on A."""
    tid, ids, letter, _ = await _bid_ready(client, store, tenant)
    cm = bearer(tenant, CM)
    assert (await client.post(f"/tenders/{tid}/levelling/run", headers=cm)).status_code == 200
    async with tenant_session(tenant) as session:
        session.add(
            TenderFinding(
                tenant_id=tenant,
                tender_id=uuid.UUID(tid),
                bid_id=ids["A"],
                kind="unbalanced",
                severity="medium",
                source="rule",
                title="Unbalanced",
                figures={"n": 1},
            )
        )
    return tid, ids, letter, cm


def test_the_handler_is_registered() -> None:
    from app.tenders.deep_jobs import outlier_explain

    assert HANDLERS["outlier_explain"] is outlier_explain


def test_the_prompt_lists_the_outliers_and_keeps_the_facts() -> None:
    text = outlier_explain_instructions(
        [("Spec", "specification"), ("Bidder A letter", "letter")], "FACTS\nF1: x\n", ["F1", "F3"]
    )
    assert DATA_GUARD in text
    assert '"Spec" (specification)' in text and '"Bidder A letter" (letter)' in text
    assert outlier_ids(text) == ["F1", "F3"]
    assert "F1: x" in text


async def test_requests_are_refused_without_outliers_or_on_a_decided_tender(
    client: httpx.AsyncClient, ai_tenants: list[uuid.UUID], store: ObjectStore
) -> None:
    tenant = ai_tenants[0]
    tid, _, _, _ = await _bid_ready(client, store, tenant)
    cm, viewer = bearer(tenant, CM), bearer(tenant, "viewer", sub="v1")
    url = f"/tenders/{tid}/explain-outliers"
    missing = await client.post(f"/tenders/{uuid.uuid4()}/explain-outliers", headers=cm)
    assert missing.status_code == 404
    assert (await client.post(url, headers=viewer)).status_code == 403
    none = await client.post(url, headers=cm)  # the rules have not run: no finding
    assert (none.status_code, none.json()["code"]) == (422, "no_outliers")
    assert "outliers" in none.json()["detail"]

    assert (await client.post(f"/tenders/{tid}/levelling/run", headers=cm)).status_code == 200
    queued = await client.post(url, headers=cm)
    assert queued.status_code == 202, queued.text
    assert (queued.json()["kind"], queued.json()["bid_id"]) == ("outlier_explain", None)
    again = await client.post(url, headers=cm)
    assert (again.status_code, again.json()["code"]) == (409, "run_in_progress")

    async with tenant_session(tenant) as session:
        await session.execute(
            update(Tender).where(Tender.id == uuid.UUID(tid)).values(status="cancelled")
        )
    refused = await client.post(url, headers=cm)
    assert (refused.status_code, refused.json()["code"]) == (409, "tender_decided")


async def test_notes_land_on_the_right_findings_and_bad_ones_are_counted(
    client: httpx.AsyncClient,
    ai_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = ai_tenants[0]
    tid, _, letter, cm = await _levelled(client, store, tenant)
    spec = await document(store, tenant, "Specification")
    boq = await document(store, tenant, "BOQ")
    await attach(client, tid, spec, "specification", cm)
    await attach(client, tid, boq, "boq", cm)  # not sent
    by_f = await sheet(tenant, tid)
    outliers = {f.kind: fid for fid, f in by_f.items() if f.kind in OUTLIERS}
    arithmetic = next(fid for fid, f in by_f.items() if f.kind == "arithmetic")

    queued = (await client.post(f"/tenders/{tid}/explain-outliers", headers=cm)).json()
    backend = FakeBackend(
        extract_script={
            "outlier_explain": done(
                note(outliers["outlier_bidders"].lower(), spec, text="Spec adds a premium finish."),
                note(outliers["unbalanced"], spec, letter),
                # not an outlier, an id that does not exist, one explained twice, an empty
                # explanation: invalid
                note(arithmetic, spec),
                note("F99", spec),
                note(outliers["unbalanced"], spec, text="Said twice."),
                cited(spec, finding=outliers["outlier_bidders"], explanation="  "),
                # cites nothing that was sent (the BOQ was not): uncited, even with a good id
                note(outliers["outlier_bidders"], boq),
            )
        }
    )
    await run_queued(owner_engine, store, queued["id"], backend)

    (request,) = backend.extract_requests
    assert request.task == "outlier_explain"
    assert [d.document_id for d in request.documents] == [spec, letter]  # not the BOQ
    assert DATA_GUARD in request.instructions and request.terminal_key == "explanation"
    assert '"Specification" (specification)' in request.instructions
    assert '"Bidder A covering letter" (letter)' in request.instructions
    assert sorted(outlier_ids(request.instructions)) == sorted(outliers.values())
    assert arithmetic not in outlier_ids(request.instructions)

    finished = await run_row(owner_engine, queued["id"])
    assert (finished.status, finished.error_code) == ("done", None)
    assert (finished.uncited_count, finished.invalid_count) == (1, 4)
    findings = await findings_by_id(client, tid, cm)
    for fid, f in by_f.items():
        view = findings[str(f.id)]
        if fid == outliers["outlier_bidders"]:
            assert view["ai_note"] == "Spec adds a premium finish."
            assert {c["document_id"] for c in view["ai_note_citations"]} == {str(spec)}
            assert view["ai_note_at"] is not None
            assert view["figures"] == f.figures  # the rule's figures are untouched
        elif fid == outliers["unbalanced"]:
            assert view["ai_note"] == "The spec adds scope."
            ids = {c["document_id"] for c in view["ai_note_citations"]}
            assert ids == {str(spec), str(letter)}
        else:
            assert (view["ai_note"], view["ai_note_citations"], view["ai_note_at"]) == (None,) * 3

    # a rerun replaces the notes: only the outlier explained this time has one
    rerun = (await client.post(f"/tenders/{tid}/explain-outliers", headers=cm)).json()
    backend = FakeBackend(
        extract_script={
            "outlier_explain": done(note(outliers["unbalanced"], spec, text="A new note."))
        }
    )
    await run_queued(owner_engine, store, rerun["id"], backend)
    findings = await findings_by_id(client, tid, cm)
    notes = {fid: findings[str(by_f[fid].id)]["ai_note"] for fid in outliers.values()}
    assert notes == {outliers["unbalanced"]: "A new note.", outliers["outlier_bidders"]: None}


async def test_a_rule_rerun_keeps_the_note_of_a_finding_found_again(
    client: httpx.AsyncClient,
    ai_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = ai_tenants[0]
    tid, _, _, cm = await _levelled(client, store, tenant)
    spec = await document(store, tenant, "Specification")
    await attach(client, tid, spec, "specification", cm)
    by_f = await sheet(tenant, tid)
    target = next(fid for fid, f in by_f.items() if f.kind == "outlier_bidders")
    handmade = next(fid for fid, f in by_f.items() if f.kind == "unbalanced")
    queued = (await client.post(f"/tenders/{tid}/explain-outliers", headers=cm)).json()
    backend = FakeBackend(
        extract_script={
            "outlier_explain": done(
                note(target, spec, text="Kept through a re-run."),
                note(handmade, spec, text="Goes with its finding."),
            )
        }
    )
    await run_queued(owner_engine, store, queued["id"], backend)

    before = (await findings_by_id(client, tid, cm))[str(by_f[target].id)]
    assert before["ai_note"] == "Kept through a re-run."
    assert (await client.post(f"/tenders/{tid}/levelling/run", headers=cm)).status_code == 200
    after = await findings_by_id(client, tid, cm)
    kept = after[before["id"]]
    assert (kept["ai_note"], kept["ai_note_citations"], kept["ai_note_at"]) == (
        before["ai_note"],
        before["ai_note_citations"],
        before["ai_note_at"],
    )
    # the finding the rules do not find again goes, with its note
    assert str(by_f[handmade].id) not in after


async def test_the_contract_stands_in_for_a_missing_specification_and_a_failure_keeps_notes(
    client: httpx.AsyncClient,
    ai_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = ai_tenants[0]
    tid, _, letter, cm = await _levelled(client, store, tenant)
    url = f"/tenders/{tid}/explain-outliers"

    # no specification, no contract: the bid letter alone is sent
    queued = (await client.post(url, headers=cm)).json()
    backend = FakeBackend()
    await run_queued(owner_engine, store, queued["id"], backend)
    (request,) = backend.extract_requests
    assert [d.document_id for d in request.documents] == [letter]
    assert (await run_row(owner_engine, queued["id"])).status == "done"

    contract = await document(store, tenant, "Conditions")
    await attach(client, tid, contract, "contract", cm)
    queued = (await client.post(url, headers=cm)).json()
    backend = FakeBackend()
    await run_queued(owner_engine, store, queued["id"], backend)
    assert [d.document_id for d in backend.extract_requests[0].documents] == [contract, letter]
    # the default fake explains every outlier listed, citing the first document
    findings = (await client.get(f"/tenders/{tid}/findings", headers=cm)).json()
    assert {f["kind"] for f in findings if f["ai_note"]} == set(OUTLIERS)

    # the model fails: the run fails and the notes stay as they were
    queued = (await client.post(url, headers=cm)).json()
    error = ExtractResult("error", [], 0, "fake-deep", 0, 0, error_code="ai_unavailable")
    await run_queued(
        owner_engine, store, queued["id"], FakeBackend(extract_script={"outlier_explain": error})
    )
    failed = await run_row(owner_engine, queued["id"])
    assert (failed.status, failed.error_code) == ("failed", "ai_unavailable")
    again = (await client.get(f"/tenders/{tid}/findings", headers=cm)).json()
    assert {f["kind"] for f in again if f["ai_note"]} == set(OUTLIERS)


async def test_a_run_with_nothing_to_send_or_nothing_to_explain_fails_worded(
    client: httpx.AsyncClient,
    ai_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = ai_tenants[0]
    tid = await new_tender(client, tenant)
    await seed(tenant, tid)
    cm = bearer(tenant, CM)
    assert (await client.post(f"/tenders/{tid}/levelling/run", headers=cm)).status_code == 200
    queued = (await client.post(f"/tenders/{tid}/explain-outliers", headers=cm)).json()
    backend = FakeBackend()
    await run_queued(owner_engine, store, queued["id"], backend)  # no letter, no spec
    failed = await run_row(owner_engine, queued["id"])
    assert (failed.status, failed.error_code) == ("failed", "no_documents")
    assert backend.extract_requests == []

    # the outliers are decided between the request and the job: nothing left to explain
    spec = await document(store, tenant, "Specification")
    await attach(client, tid, spec, "specification", cm)
    queued = (await client.post(f"/tenders/{tid}/explain-outliers", headers=cm)).json()
    async with tenant_session(tenant) as session:
        await session.execute(
            update(TenderFinding)
            .where(TenderFinding.tender_id == uuid.UUID(tid))
            .values(status="dismissed")
        )
    await run_queued(owner_engine, store, queued["id"], backend)
    gone = await run_row(owner_engine, queued["id"])
    assert (gone.status, gone.error_code) == ("failed", "no_outliers")
    assert backend.extract_requests == []


async def test_the_demo_backend_explains_every_outlier_listed() -> None:
    from app.demo.pack import EMPTY_TRUTH
    from app.demo.scripted import ScriptedDemoBackend

    demo = ScriptedDemoBackend(EMPTY_TRUTH)
    spec = SourceDocument(uuid.uuid4(), "Spec", PDF)
    text = outlier_explain_instructions([("Spec", "specification")], "FACTS\n", ["F2", "F5"])
    answer = await demo.extract(ExtractRequest("outlier_explain", [spec], text))
    assert [r.fields["finding"] for r in answer.records] == ["F2", "F5"]
    assert all(r.citations[0].document_id == spec.document_id for r in answer.records)
    nothing = await demo.extract(ExtractRequest("outlier_explain", [], text))
    assert nothing.records == []


async def test_a_rule_rerun_clears_the_note_when_the_figures_changed(
    client: httpx.AsyncClient,
    ai_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = ai_tenants[0]
    tid, _, _, cm = await _levelled(client, store, tenant)
    spec = await document(store, tenant, "Specification")
    await attach(client, tid, spec, "specification", cm)
    by_f = await sheet(tenant, tid)
    target = next(fid for fid, f in by_f.items() if f.kind == "outlier_bidders")
    queued = (await client.post(f"/tenders/{tid}/explain-outliers", headers=cm)).json()
    backend = FakeBackend(extract_script={"outlier_explain": done(note(target, spec))})
    await run_queued(owner_engine, store, queued["id"], backend)
    finding_id = by_f[target].id
    assert (await findings_by_id(client, tid, cm))[str(finding_id)]["ai_note"] is not None

    # the figures the rule found change (as if a rate were repriced): the note is stale
    async with tenant_session(tenant) as session:
        row = await session.get(TenderFinding, finding_id)
        assert row is not None
        row.figures = {**(row.figures or {}), "median": "1.0000"}
    assert (await client.post(f"/tenders/{tid}/levelling/run", headers=cm)).status_code == 200
    after = (await findings_by_id(client, tid, cm))[str(finding_id)]
    assert (after["ai_note"], after["ai_note_citations"], after["ai_note_at"]) == (None,) * 3
    assert after["figures"]["median"] == "100.0000"  # the rule's own figures again


async def test_a_scan_with_a_quotes_provider_fails_no_text_layer_and_keeps_notes(
    client: httpx.AsyncClient,
    ai_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = ai_tenants[0]
    tid, _, _, cm = await _levelled(client, store, tenant)
    contract = await document(store, tenant, "Scanned conditions")
    await store.put(f"{tenant}/{contract}.pdf", SCANNED, "application/pdf")
    await attach(client, tid, contract, "contract", cm)
    queued = (await client.post(f"/tenders/{tid}/explain-outliers", headers=cm)).json()
    result = ExtractResult("done", [], 0, "fake-deep", 100, 20, verification="quotes")
    backend = FakeBackend(extract_script={"outlier_explain": result})
    await run_queued(owner_engine, store, queued["id"], backend)
    failed = await run_row(owner_engine, queued["id"])
    assert (failed.status, failed.error_code) == ("failed", "no_text_layer")
    findings = (await client.get(f"/tenders/{tid}/findings", headers=cm)).json()
    assert [f for f in findings if f["ai_note"]] == []


async def test_a_note_that_writes_a_figure_not_on_the_sheet_or_in_its_quotes_is_invalid(
    client: httpx.AsyncClient,
    ai_tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
    store: ObjectStore,
) -> None:
    tenant = ai_tenants[0]
    tid, _, _, cm = await _levelled(client, store, tenant)
    spec = await document(store, tenant, "Specification")
    await attach(client, tid, spec, "specification", cm)
    by_f = await sheet(tenant, tid)
    outliers = {f.kind: fid for fid, f in by_f.items() if f.kind in OUTLIERS}
    quoting = ExtractedRecord(
        fields={
            "finding": outliers["unbalanced"],
            "explanation": "Clause 4.12 moves the ground risk to the contractor.",
        },
        citations=[
            Citation(spec, "Spec", 2, 2, "Clause 4.12: ground conditions are the contractor's")
        ],
    )
    queued = (await client.post(f"/tenders/{tid}/explain-outliers", headers=cm)).json()
    backend = FakeBackend(
        extract_script={
            "outlier_explain": done(
                # a computed difference the sheet does not hold: invalid
                note(outliers["outlier_bidders"], spec, text="It is 12.5% above the median."),
                # a clause number from its own quote: kept
                quoting,
            )
        }
    )
    await run_queued(owner_engine, store, queued["id"], backend)
    finished = await run_row(owner_engine, queued["id"])
    assert (finished.status, finished.invalid_count) == ("done", 1)
    findings = await findings_by_id(client, tid, cm)
    notes = {fid: findings[str(by_f[fid].id)]["ai_note"] for fid in outliers.values()}
    assert notes == {
        outliers["unbalanced"]: "Clause 4.12 moves the ground risk to the contractor.",
        outliers["outlier_bidders"]: None,
    }
