"""The deep tender jobs added on top of ``app.tenders.ai_jobs`` (spec 5.4), with its three-phase
lease pattern and shared steps: load in one short transaction (the run becomes ``running``),
call the model with no connection held (``_while_held``), store in a new transaction after
``_finish`` checks the attempt still holds the job.

- ``bid_risk_check`` (the risk vs. exclusion cross-check) reads the tender's contract documents
  (role ``contract`` or ``specification``) and one bid's covering letter, and stores cited
  ``exposure`` findings on the bid: a contract clause that puts a risk on the contractor,
  linked to the bid's qualification or exclusion that pushes it back. An exposure must cite
  both a contract document and the letter; otherwise it counts as uncited. The findings then
  go through the checking pass (``verify_findings``): only the supported ones are stored, the
  others are counted on the run (``unverified_count``). A rerun replaces the bid's open
  exposures; decided ones stay.
- ``outlier_explain`` reads the tender's specification (or the contract when there is none)
  and the bid letters, with the facts sheet (``app.tenders.facts``) listing the open outliers
  (kinds ``outlier_bidders``, ``outlier_benchmark``, ``unbalanced``) by their ``F<n>`` ids. Each
  explanation names an outlier by id and must cite a document sent; it is stored as the
  finding's ``ai_note``, beside the rule's figures. An unknown or non-outlier id counts as
  invalid, an uncited note as uncited. It creates no findings, so it has no checking pass. A
  rerun replaces the notes; a rule re-run keeps a note on a finding found again.
- ``tender_question`` (the tender assistant) answers one ``tender_questions`` row (its
  ``run_id`` is the run): an ``ask`` with the tender's documents and the bid letters (newest
  first, at most ``MAX_QUESTION_DOCUMENTS``), the facts sheet in the instructions, and the
  thread's last ``MAX_HISTORY`` answered exchanges inside a delimited block before the new
  question. The answer is written in the question's language (``ar`` when it has Arabic
  letters). A citation to a document that was not sent is dropped and counted on the run
  (``invalid_count``); the answer is stored on the question row as
  ``{"parts": [{"text", "citations"}], "message", "code"}``, the shape of ``app.qa``.
- ``bid_clarifications`` drafts one bid's clarification questions and negotiation brief in
  English and in Arabic (one ``ask`` per language, like ``tender_recommendation``): the
  bid-scoped facts sheet is in the instructions, the bid's covering letter is the only document
  (none when the bid has no letter). Each draft names findings by their sheet ids; an id the
  sheet does not list, and any line with a figure the sheet does not hold, is dropped and counted
  on the run (``invalid_count``); a language left empty fails the run (``draft_rejected``). If
  either language fails, the run fails and nothing is stored; otherwise ``run.result`` is
  ``{en, ar, model, provider, drafted_at}``.
"""

import logging
import re
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Final

from sqlalchemy import null, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.types import (
    AnswerPart,
    AskRequest,
    AskResult,
    Citation,
    ExtractRequest,
    ExtractResult,
    ModelBackend,
    SourceDocument,
)
from app.audit import record_event
from app.db import tenant_session
from app.documents.models import Document
from app.tenders.ai_jobs import (
    LANGUAGES,
    _blank,
    _call,
    _checked,
    _citation_json,
    _cited,
    _Doc,
    _fail_now,
    _failure_code,
    _finding,
    _finish,
    _keep_lease,
    _lacks_text,
    _no_text_layer,
    _pdfs,
    _replace_findings,
    _Sorted,
    _start,
    _unless_reclaimed,
    _while_held,
    _worker,
    mark_failed,
)
from app.tenders.facts import finding_ids, open_findings, tender_facts
from app.tenders.figures import DIGITS as _DIGITS
from app.tenders.figures import numbers as _numbers
from app.tenders.models import Bid, QuestionLanguage, TenderDocument, TenderFinding, TenderQuestion
from app.tenders.prompts import (
    BID_CLARIFICATIONS_TASK,
    BID_RISK_CHECK_KEYS,
    BID_RISK_CHECK_TASK,
    OUTLIER_EXPLAIN_KEYS,
    OUTLIER_EXPLAIN_TASK,
    TENDER_QUESTION_TASK,
    Language,
    bid_clarifications_instructions,
    bid_risk_check_instructions,
    outlier_explain_instructions,
    tender_question_instructions,
    tender_question_message,
)
from app.worker.ai_jobs import run_ai_job
from app.worker.queue import ClaimedJob

if TYPE_CHECKING:  # app.worker.handlers imports this module to register the handlers
    from app.worker.handlers import WorkerContext

logger = logging.getLogger(__name__)

# The tender documents the cross-check reads as the contract.
CONTRACT_ROLES: Final = ("contract", "specification")
EXPOSURE_KINDS: Final = ("exposure",)
OUTLIER_KINDS: Final = ("outlier_bidders", "outlier_benchmark", "unbalanced")
MAX_EXPLAIN_DOCUMENTS: Final = 20
_MAX_NOTE: Final = 2000
_MAX_DETAIL: Final = 4000


# --- risk vs. exclusion cross-check ---------------------------------------------------------


@dataclass
class _RiskInput:
    tender_id: uuid.UUID
    bid_id: uuid.UUID
    contract: list[_Doc]
    letter: _Doc


async def _load_risk(job: ClaimedJob) -> _RiskInput | None:
    async with tenant_session(job.tenant_id) as session:
        run = await _start(session, job)
        if run is None:
            return None
        bid = (await session.execute(select(Bid).where(Bid.id == run.bid_id))).scalar_one_or_none()
        if bid is None:
            _fail_now(run, "no_bid")
            return None
        letter = (
            None
            if bid.letter_document_id is None
            else (
                await session.execute(select(Document).where(Document.id == bid.letter_document_id))
            ).scalar_one_or_none()
        )
        if letter is None:
            _fail_now(run, "no_letter")
            return None
        contract = [
            _Doc(r.id, r.title, r.storage_key, r.role)
            for r in await session.execute(
                select(Document.id, Document.title, Document.storage_key, TenderDocument.role)
                .join(
                    Document,
                    (Document.tenant_id == TenderDocument.tenant_id)
                    & (Document.id == TenderDocument.document_id),
                )
                .where(
                    TenderDocument.tender_id == run.tender_id,
                    TenderDocument.role.in_(CONTRACT_ROLES),
                    TenderDocument.document_id != letter.id,
                )
                .order_by(TenderDocument.created_at, TenderDocument.document_id)
            )
        ]
        if not contract:
            _fail_now(run, "no_contract_documents")
            return None
        return _RiskInput(
            tender_id=run.tender_id,
            bid_id=bid.id,
            contract=contract,
            letter=_Doc(letter.id, letter.title, letter.storage_key, "letter"),
        )


def risk_check_request(loaded: _RiskInput, pdfs: list[bytes]) -> ExtractRequest:
    """The contract documents, then the letter (``pdfs`` in that order)."""
    docs = [*loaded.contract, loaded.letter]
    return ExtractRequest(
        task=BID_RISK_CHECK_TASK,
        documents=[
            SourceDocument(d.document_id, d.title, pdf) for d, pdf in zip(docs, pdfs, strict=True)
        ],
        instructions=bid_risk_check_instructions(
            [(d.title, d.role) for d in loaded.contract], loaded.letter.title
        ),
        keys=BID_RISK_CHECK_KEYS,
        terminal_key="detail",  # a key-like line inside the detail never cuts it short
    )


def sort_exposures(result: ExtractResult, loaded: _RiskInput) -> _Sorted:
    """The cited exposures: each must cite a contract document and the letter, else it is
    uncited. The clause and the exclusion lead the detail (which the checking pass sees too)."""
    contract = {d.document_id for d in loaded.contract}
    letter = loaded.letter.document_id
    sorted_ = _Sorted()
    for record in result.records:
        cited = _cited(record, {*contract, letter})
        documents = set() if cited is None else {c.document_id for c in cited.citations}
        if cited is None or letter not in documents or not documents & contract:
            sorted_.uncited += 1
            continue
        finding = _finding(cited, EXPOSURE_KINDS, {})
        if finding is None:
            sorted_.invalid += 1
            continue
        finding.detail = _with_clause(
            finding.detail,
            _blank(cited.fields.get("clause")),
            _blank(cited.fields.get("exclusion")),
        )
        sorted_.found.append(finding)
    return sorted_


def _with_clause(detail: str | None, clause: str | None, exclusion: str | None) -> str | None:
    lines = [
        *([] if clause is None else [f"Contract clause: {clause}"]),
        *([] if exclusion is None else [f"Bid letter: {exclusion}"]),
        *([] if detail is None else [detail]),
    ]
    return "\n".join(lines)[:_MAX_DETAIL] if lines else None


async def _risk_check(job: ClaimedJob, ctx: "WorkerContext") -> None:
    loaded = await _load_risk(job)
    if loaded is None:
        return
    pdfs = await _pdfs(ctx, [d.storage_key for d in [*loaded.contract, loaded.letter]])
    backend: ModelBackend = await ctx.backends.for_tenant(job.tenant_id)
    request = risk_check_request(loaded, pdfs)

    async def calls() -> tuple[ExtractResult, _Sorted]:
        result: ExtractResult = await _call(backend.extract(request))
        if result.status != "done":
            return result, _Sorted()
        # A model that checks quotes against page text cannot read a scan without text.
        if result.verification == "quotes" and await _lacks_text(pdfs):
            return _no_text_layer(result), _Sorted()
        sorted_ = sort_exposures(result, loaded)
        sorted_.found, sorted_.unverified = await _checked(
            job, backend, sorted_.found, request.documents
        )
        return result, sorted_

    result, sorted_ = await _while_held(job, calls())
    async with tenant_session(job.tenant_id) as session:
        run = await _finish(job, session)
        if run is None:
            return
        run.model, run.provider = result.model, None
        if result.status != "done":
            _fail_now(run, _failure_code(result))
            logger.info("Bid risk check %s failed: %s", run.id, run.error_code)
            return
        rows = await _replace_findings(
            session, loaded.tender_id, run.tenant_id, loaded.bid_id, EXPOSURE_KINDS, sorted_.found
        )
        run.status, run.error_code, run.finished_at = "done", None, datetime.now(UTC)
        run.provider = result.provider
        run.uncited_count = result.uncited_count + sorted_.uncited
        run.invalid_count, run.unverified_count = sorted_.invalid, sorted_.unverified
        await record_event(
            session,
            _worker(job.tenant_id),
            "tender.bid_risk_checked",
            "bid",
            str(loaded.bid_id),
            data={
                "run_id": str(run.id),
                "finding_ids": [str(r.id) for r in rows],
                "uncited_count": run.uncited_count,
                "invalid_count": run.invalid_count,
                "unverified_count": run.unverified_count,
            },
        )
        logger.info(
            "Bid risk check %s: %d findings, %d uncited, %d invalid, %d unverified",
            run.id,
            len(rows),
            run.uncited_count,
            run.invalid_count,
            run.unverified_count,
        )


async def bid_risk_check(job: ClaimedJob, ctx: "WorkerContext") -> None:
    """Worker handler for ``bid_risk_check`` jobs (``job.ref_id`` is the run id)."""
    await run_ai_job(job, lambda: _unless_reclaimed(job, _risk_check(job, ctx)), mark_failed)


# --- outlier explanations --------------------------------------------------------------------


@dataclass
class _ExplainInput:
    tender_id: uuid.UUID
    documents: list[_Doc]
    facts: str
    outliers: dict[str, uuid.UUID]  # the sheet's F<n> id of each open outlier -> its finding id


async def _load_explain(job: ClaimedJob) -> _ExplainInput | None:
    async with tenant_session(job.tenant_id) as session:
        run = await _start(session, job)
        if run is None:
            return None
        findings = await open_findings(session, run.tender_id)
        ids = finding_ids(findings)
        outliers = {
            fid: f.id for fid, f in zip(ids, findings, strict=True) if f.kind in OUTLIER_KINDS
        }
        if not outliers:
            _fail_now(run, "no_outliers")
            return None
        rows = [
            _Doc(r.id, r.title, r.storage_key, r.role)
            for r in await session.execute(
                select(Document.id, Document.title, Document.storage_key, TenderDocument.role)
                .join(
                    Document,
                    (Document.tenant_id == TenderDocument.tenant_id)
                    & (Document.id == TenderDocument.document_id),
                )
                .where(
                    TenderDocument.tender_id == run.tender_id,
                    TenderDocument.role.in_(CONTRACT_ROLES),
                )
                .order_by(TenderDocument.created_at, TenderDocument.document_id)
            )
        ]
        # The specification; the contract only when there is none.
        documents = [d for d in rows if d.role == "specification"] or [
            d for d in rows if d.role == "contract"
        ]
        letters = await session.execute(
            select(Document.id, Document.title, Document.storage_key)
            .join(Bid, Bid.letter_document_id == Document.id)
            .where(Bid.tender_id == run.tender_id)
            .order_by(Bid.created_at, Bid.id)
        )
        sent = {d.document_id for d in documents}
        for r in letters:
            if r.id not in sent:
                sent.add(r.id)
                documents.append(_Doc(r.id, r.title, r.storage_key, "letter"))
        documents = documents[:MAX_EXPLAIN_DOCUMENTS]
        if not documents:
            _fail_now(run, "no_documents")
            return None
        facts = await tender_facts(session, run.tender_id, findings=findings)
        return _ExplainInput(run.tender_id, documents, facts, outliers)


def explain_request(loaded: _ExplainInput, pdfs: list[bytes]) -> ExtractRequest:
    return ExtractRequest(
        task=OUTLIER_EXPLAIN_TASK,
        documents=[
            SourceDocument(d.document_id, d.title, pdf)
            for d, pdf in zip(loaded.documents, pdfs, strict=True)
        ],
        instructions=outlier_explain_instructions(
            [(d.title, d.role) for d in loaded.documents], loaded.facts, list(loaded.outliers)
        ),
        keys=OUTLIER_EXPLAIN_KEYS,
        terminal_key="explanation",  # a key-like line inside the explanation never cuts it short
    )


@dataclass
class _Notes:
    notes: dict[uuid.UUID, tuple[str, list[dict[str, Any]]]] = field(default_factory=dict)
    uncited: int = 0
    invalid: int = 0


def _unbacked_figures(note: str, sheet: set[str], citations: list[Citation]) -> bool:
    """True when ``note`` writes a figure that is neither on the facts sheet nor in the words it
    quotes. The prompt forbids stating totals, rates and differences; a figure the note may
    keep is one copied from the sheet or from its own quotes (a clause number, say). Ids such
    as F2 are not figures."""
    backing = sheet | set().union(*(_numbers(c.cited_text) for c in citations))
    return not _numbers(_ID_TOKEN.sub(" ", note.translate(_DIGITS))) <= backing


def sort_explanations(result: ExtractResult, loaded: _ExplainInput) -> _Notes:
    """The cited explanations by finding id. A record naming an id that is not an outlier on the
    sheet (or one already explained), with no explanation, or whose explanation writes a figure
    found neither on the sheet nor in its quotes, is invalid; one citing no document sent is
    uncited."""
    sent = {d.document_id for d in loaded.documents}
    sheet = _numbers(loaded.facts)
    sorted_ = _Notes()
    for record in result.records:
        cited = _cited(record, sent)
        if cited is None:
            sorted_.uncited += 1
            continue
        key = (_blank(cited.fields.get("finding")) or "").upper()
        note = _blank(cited.fields.get("explanation"))
        finding_id = loaded.outliers.get(key)
        if (
            finding_id is None
            or note is None
            or finding_id in sorted_.notes
            or _unbacked_figures(note, sheet, cited.citations)
        ):
            sorted_.invalid += 1
            continue
        sorted_.notes[finding_id] = (
            note[:_MAX_NOTE],
            [_citation_json(c) for c in cited.citations],
        )
    return sorted_


async def _explain(job: ClaimedJob, ctx: "WorkerContext") -> None:
    loaded = await _load_explain(job)
    if loaded is None:
        return
    pdfs = await _pdfs(ctx, [d.storage_key for d in loaded.documents])
    backend: ModelBackend = await ctx.backends.for_tenant(job.tenant_id)
    request = explain_request(loaded, pdfs)

    async def call() -> ExtractResult:
        result: ExtractResult = await _call(backend.extract(request))
        # A model that checks quotes against page text cannot read a scan without text.
        if result.status == "done" and result.verification == "quotes" and await _lacks_text(pdfs):
            return _no_text_layer(result)
        return result

    result = await _while_held(job, call())
    async with tenant_session(job.tenant_id) as session:
        run = await _finish(job, session)
        if run is None:
            return
        run.model, run.provider = result.model, None
        if result.status != "done":
            _fail_now(run, _failure_code(result))
            logger.info("Outlier explanation %s failed: %s", run.id, run.error_code)
            return
        sorted_ = sort_explanations(result, loaded)
        now = datetime.now(UTC)
        # The notes are replaced: every open outlier loses its old one, then gets a new one.
        await session.execute(
            update(TenderFinding)
            .where(
                TenderFinding.tender_id == loaded.tender_id,
                TenderFinding.kind.in_(OUTLIER_KINDS),
                TenderFinding.status == "open",
            )
            .values(ai_note=None, ai_note_citations=null(), ai_note_at=None)
        )
        for finding_id, (note, citations) in sorted_.notes.items():
            await session.execute(
                update(TenderFinding)
                .where(TenderFinding.id == finding_id, TenderFinding.status == "open")
                .values(ai_note=note, ai_note_citations=citations, ai_note_at=now)
            )
        run.status, run.error_code, run.finished_at = "done", None, now
        run.provider = result.provider
        run.uncited_count = result.uncited_count + sorted_.uncited
        run.invalid_count = sorted_.invalid
        await record_event(
            session,
            _worker(job.tenant_id),
            "tender.outliers_explained",
            "tender",
            str(loaded.tender_id),
            data={
                "run_id": str(run.id),
                "finding_ids": [str(f) for f in sorted_.notes],
                "uncited_count": run.uncited_count,
                "invalid_count": run.invalid_count,
            },
        )
        logger.info(
            "Outlier explanation %s: %d notes, %d uncited, %d invalid",
            run.id,
            len(sorted_.notes),
            run.uncited_count,
            run.invalid_count,
        )


async def outlier_explain(job: ClaimedJob, ctx: "WorkerContext") -> None:
    """Worker handler for ``outlier_explain`` jobs (``job.ref_id`` is the run id)."""
    await run_ai_job(job, lambda: _unless_reclaimed(job, _explain(job, ctx)), mark_failed)


# --- the tender assistant (questions and threads) --------------------------------------------

MAX_QUESTION_DOCUMENTS: Final = 20
MAX_HISTORY: Final = 6  # earlier exchanges of the thread sent with a question
# Arabic letters only: Arabic-Indic digits and Arabic punctuation (U+060C, U+061F) do not count.
_ARABIC: Final = re.compile("[ء-يٱ-ۓۺ-ۼ]")


def question_language(question: str) -> QuestionLanguage:
    """``ar`` when the question has an Arabic letter, else ``en``."""
    return "ar" if _ARABIC.search(question) else "en"


def answer_text(answer: Any) -> str:
    """The stored answer's text (its parts joined), empty when there is none."""
    if not isinstance(answer, dict):
        return ""
    parts = answer.get("parts") or []
    return "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict)).strip()


@dataclass
class _QuestionInput:
    tender_id: uuid.UUID
    question_id: uuid.UUID
    question: str
    language: QuestionLanguage
    history: list[tuple[str, str]]
    documents: list[_Doc]
    facts: str


async def question_documents(session: AsyncSession, tender_id: uuid.UUID) -> list[_Doc]:
    """The tender's documents and its bids' covering letters, newest first, each once, at most
    ``MAX_QUESTION_DOCUMENTS``."""
    dated: list[tuple[datetime, _Doc]] = [
        (r.created_at, _Doc(r.id, r.title, r.storage_key, r.role))
        for r in await session.execute(
            select(
                Document.id,
                Document.title,
                Document.storage_key,
                TenderDocument.role,
                TenderDocument.created_at,
            )
            .join(
                Document,
                (Document.tenant_id == TenderDocument.tenant_id)
                & (Document.id == TenderDocument.document_id),
            )
            .where(TenderDocument.tender_id == tender_id)
        )
    ]
    dated += [
        (r.created_at, _Doc(r.id, r.title, r.storage_key, "letter"))
        for r in await session.execute(
            select(Document.id, Document.title, Document.storage_key, Bid.created_at)
            .join(
                Bid,
                (Bid.tenant_id == Document.tenant_id) & (Bid.letter_document_id == Document.id),
            )
            .where(Bid.tender_id == tender_id)
        )
    ]
    dated.sort(key=lambda pair: (pair[0], str(pair[1].document_id)), reverse=True)
    documents: list[_Doc] = []
    seen: set[uuid.UUID] = set()
    for _, doc in dated:
        if doc.document_id not in seen:
            seen.add(doc.document_id)
            documents.append(doc)
    return documents[:MAX_QUESTION_DOCUMENTS]


async def thread_history(session: AsyncSession, question: TenderQuestion) -> list[tuple[str, str]]:
    """The thread's last ``MAX_HISTORY`` answered exchanges before ``question``, oldest first."""
    earlier = (
        await session.execute(
            select(TenderQuestion)
            .where(
                TenderQuestion.tender_id == question.tender_id,
                TenderQuestion.thread_id == question.thread_id,
                TenderQuestion.created_at < question.created_at,
                TenderQuestion.answer.is_not(None),
            )
            .order_by(TenderQuestion.created_at.desc(), TenderQuestion.id.desc())
        )
    ).scalars()
    history: list[tuple[str, str]] = []
    for row in earlier:
        text = answer_text(row.answer)
        if text:
            history.append((row.question, text))
        if len(history) == MAX_HISTORY:
            break
    return history[::-1]


async def _load_question(job: ClaimedJob) -> _QuestionInput | None:
    async with tenant_session(job.tenant_id) as session:
        run = await _start(session, job)
        if run is None:
            return None
        question = (
            await session.execute(select(TenderQuestion).where(TenderQuestion.run_id == run.id))
        ).scalar_one_or_none()
        if question is None:
            _fail_now(run, "no_question")
            return None
        return _QuestionInput(
            tender_id=run.tender_id,
            question_id=question.id,
            question=question.question,
            language="ar" if question.language == "ar" else "en",
            history=await thread_history(session, question),
            documents=await question_documents(session, run.tender_id),
            facts=await tender_facts(session, run.tender_id),
        )


def question_request(loaded: _QuestionInput, pdfs: list[bytes]) -> AskRequest:
    return AskRequest(
        question=tender_question_message(loaded.history, loaded.question),
        documents=[
            SourceDocument(d.document_id, d.title, pdf)
            for d, pdf in zip(loaded.documents, pdfs, strict=True)
        ],
        instructions=tender_question_instructions(
            [(d.title, d.role) for d in loaded.documents], loaded.facts, loaded.language
        ),
        task=TENDER_QUESTION_TASK,
    )


def sort_answer(parts: list[AnswerPart], sent: set[uuid.UUID]) -> tuple[list[dict[str, Any]], int]:
    """The answer's parts as stored, keeping only citations to a document that was sent; and
    how many citations were dropped."""
    dropped = 0
    stored: list[dict[str, Any]] = []
    for part in parts:
        kept = [c for c in part.citations if c.document_id in sent]
        dropped += len(part.citations) - len(kept)
        stored.append({"text": part.text, "citations": [_citation_json(c) for c in kept]})
    return stored, dropped


async def _answer(job: ClaimedJob, ctx: "WorkerContext") -> None:
    loaded = await _load_question(job)
    if loaded is None:
        return
    pdfs = await _pdfs(ctx, [d.storage_key for d in loaded.documents])
    backend: ModelBackend = await ctx.backends.for_tenant(job.tenant_id)
    request = question_request(loaded, pdfs)

    async def call() -> AskResult:
        result: AskResult = await _call(backend.ask(request))
        # A model that checks quotes against page text cannot read a scan without text.
        if (
            result.status == "answered"
            and result.verification == "quotes"
            and await _lacks_text(pdfs)
        ):
            return AskResult(
                "error",
                [],
                result.model,
                result.input_tokens,
                result.output_tokens,
                error_code="no_text_layer",
            )
        return result

    result = await _while_held(job, call())
    async with tenant_session(job.tenant_id) as session:
        run = await _finish(job, session)
        if run is None:
            return
        run.model, run.provider = result.model, None
        if result.status != "answered":
            _fail_now(run, _failure_code(result))
            logger.info("Tender question %s failed: %s", run.id, run.error_code)
            return
        parts, dropped = sort_answer(result.parts, {d.document_id for d in loaded.documents})
        if not any(p["text"].strip() for p in parts):
            _fail_now(run, "empty_answer")
            logger.info("Tender question %s failed: %s", run.id, run.error_code)
            return
        await session.execute(
            update(TenderQuestion)
            .where(TenderQuestion.id == loaded.question_id)
            .values(answer={"parts": parts, "message": None, "code": None})
        )
        run.status, run.error_code, run.finished_at = "done", None, datetime.now(UTC)
        run.provider = result.provider
        run.invalid_count = dropped
        citations = sum(len(p["citations"]) for p in parts)
        await record_event(
            session,
            _worker(job.tenant_id),
            "tender.question_answered",
            "tender",
            str(loaded.tender_id),
            data={
                "run_id": str(run.id),
                "question_id": str(loaded.question_id),
                "language": loaded.language,
                "citations": citations,
                "dropped_citations": dropped,
            },
        )
        logger.info("Tender question %s: %d citations, %d dropped", run.id, citations, dropped)


async def tender_question(job: ClaimedJob, ctx: "WorkerContext") -> None:
    """Worker handler for ``tender_question`` jobs (``job.ref_id`` is the run id)."""
    await run_ai_job(job, lambda: _unless_reclaimed(job, _answer(job, ctx)), mark_failed)


# --- clarification and negotiation pack -------------------------------------------------------

_FINDING_REF = re.compile(r"F(\d+)")  # no word boundary: an id may touch an Arabic letter
# B1, F3, I1.1, W2: the sheet's own id shapes, not glued to a letter or digit (SAR1250000 stays)
_ID_TOKEN = re.compile(r"(?<![A-Za-z0-9])[BFIW]\d+(?:\.\d+)*(?!\d|\.\d)")
_LIST_MARKER = re.compile(r"^\s*\d+\s*[.)\-:]\s*")


def check_draft(text: str, listed: set[str], sheet: set[str]) -> tuple[str, int]:
    """The draft without the lines that name a finding id the sheet does not list or write a
    figure the sheet does not hold (list markers and ids are not figures); and how many lines
    were dropped."""
    kept: list[str] = []
    dropped = 0
    for line in text.split("\n"):
        normal = line.translate(_DIGITS)
        if any(f"F{n}" not in listed for n in _FINDING_REF.findall(normal)):
            dropped += 1
            continue
        body = _ID_TOKEN.sub(" ", _LIST_MARKER.sub("", normal, count=1))
        if not _numbers(body) <= sheet:
            dropped += 1
            continue
        kept.append(line)
    return "\n".join(kept).strip(), dropped


@dataclass
class _ClarifyInput:
    tender_id: uuid.UUID
    bid_id: uuid.UUID
    facts: str
    letter: _Doc | None
    listed: set[str]  # the F<n> ids the bid-scoped sheet lists


async def _load_clarify(job: ClaimedJob) -> _ClarifyInput | None:
    async with tenant_session(job.tenant_id) as session:
        run = await _start(session, job)
        if run is None:
            return None
        bid = (await session.execute(select(Bid).where(Bid.id == run.bid_id))).scalar_one_or_none()
        if bid is None:
            _fail_now(run, "no_bid")
            return None
        row = (
            None
            if bid.letter_document_id is None
            else (
                await session.execute(
                    select(Document.id, Document.title, Document.storage_key).where(
                        Document.id == bid.letter_document_id
                    )
                )
            ).one_or_none()
        )
        letter = None if row is None else _Doc(row.id, row.title, row.storage_key, "letter")
        findings = await open_findings(session, run.tender_id)
        facts = await tender_facts(session, run.tender_id, bid_id=bid.id, findings=findings)
        # only the ids the bid-scoped sheet shows: this bid's findings and the tender-level ones
        listed = {
            fid
            for fid, f in zip(finding_ids(findings), findings, strict=True)
            if f.bid_id in (None, bid.id)
        }
        return _ClarifyInput(run.tender_id, bid.id, facts, letter, listed)


def clarify_request(loaded: _ClarifyInput, pdfs: list[bytes], language: Language) -> AskRequest:
    return AskRequest(
        question=(
            "Write the clarification questions and the negotiation brief for this bid."
            if language == "en"
            else "اكتب أسئلة التوضيح وموجز التفاوض لهذا العرض."
        ),
        documents=[
            SourceDocument(d.document_id, d.title, pdf)
            for d, pdf in zip([loaded.letter] if loaded.letter else [], pdfs, strict=True)
        ],
        instructions=bid_clarifications_instructions(loaded.facts, language),
        task=BID_CLARIFICATIONS_TASK,
    )


async def _clarify(job: ClaimedJob, ctx: "WorkerContext") -> None:
    loaded = await _load_clarify(job)
    if loaded is None:
        return
    pdfs = await _pdfs(ctx, [loaded.letter.storage_key] if loaded.letter else [])
    backend: ModelBackend = await ctx.backends.for_tenant(job.tenant_id)
    drafts: dict[str, str] = {}
    answers: list[AskResult] = []

    async def calls() -> None:
        for n, language in enumerate(LANGUAGES):
            if n:
                await _keep_lease(job)  # one call per language: a fresh lease for each
            answer: AskResult = await _call(backend.ask(clarify_request(loaded, pdfs, language)))
            answers.append(answer)
            if answer.status != "answered":
                break
            drafts[language] = "\n\n".join(p.text.strip() for p in answer.parts if p.text.strip())

    await _while_held(job, calls())
    async with tenant_session(job.tenant_id) as session:
        run = await _finish(job, session)
        if run is None:
            return
        last = answers[-1]
        run.model, run.provider = last.model, None
        if last.status != "answered" or not all(drafts.get(lang) for lang in LANGUAGES):
            _fail_now(run, _failure_code(last) if last.status != "answered" else "empty_answer")
            logger.info("Clarifications %s failed: %s", run.id, run.error_code)
            return
        sheet = _numbers(loaded.facts)
        checked: dict[str, str] = {}
        dropped = 0
        for language, text in drafts.items():
            checked[language], n = check_draft(text, loaded.listed, sheet)
            dropped += n
        run.invalid_count = dropped
        if not all(checked.get(lang) for lang in LANGUAGES):
            _fail_now(run, "draft_rejected")
            logger.info("Clarifications %s failed: %s", run.id, run.error_code)
            return
        finished = datetime.now(UTC)
        run.status, run.error_code, run.finished_at = "done", None, finished
        run.provider = last.provider
        run.result = {
            "en": checked["en"],
            "ar": checked["ar"],
            "model": last.model,
            "provider": last.provider,
            "drafted_at": finished.isoformat(),
        }
        await record_event(
            session,
            _worker(job.tenant_id),
            "tender.clarifications_drafted",
            "tender",
            str(loaded.tender_id),
            data={
                "run_id": str(run.id),
                "bid_id": str(loaded.bid_id),
                "dropped_lines": dropped,
            },
        )


async def bid_clarifications(job: ClaimedJob, ctx: "WorkerContext") -> None:
    """Worker handler for ``bid_clarifications`` jobs (``job.ref_id`` is the run id)."""
    await run_ai_job(job, lambda: _unless_reclaimed(job, _clarify(job, ctx)), mark_failed)
