"""The deep-model jobs of tender analysis: the tender check, the bid analysis and the award
recommendation (spec 5.3). The model is reached only through the gateway, as tasks of the AI
console job ``analysis`` (``app.ai.jobs``); the demo company gets the scripted backend.

Each request is a ``tender_ai_runs`` row (status ``queued``) and a worker job whose ``ref_id`` is
the run's id. The handlers follow the worker rule of ``app.notices.letters``: load in one short
transaction (the run becomes ``running``), call the model with no connection held, store in a new
transaction. Retries and failure marking follow ``app.worker.ai_jobs``; a run left running by a
dead worker shows as ``failed`` / ``interrupted``. Model output and document text never go into
exceptions or logs; only counts and short codes do.

- ``tender_check`` reads the tender's documents with the BOQ text and stores cited ``gap``,
  ``conflict`` and ``risk_clause`` findings (``source="ai"``). A rerun replaces the tender's open
  AI findings of those kinds; decided ones stay, and a finding found again with the same kind and
  title as a decided one is not added twice.
- ``bid_analysis`` reads one bid's covering letter and stores cited ``deviation`` and
  ``qualification`` findings on the bid (a rerun replaces that bid's open ones), labelled
  ``ai_estimate`` library entries for items without a benchmark (one per item and bid, named
  "AI estimate · <bidder>": a new estimate replaces that bid's old one), and, from a second
  call, match proposals to the company's history and market rates (``proposed`` only; a pair
  already proposed or decided is never proposed again). An estimate is never a benchmark
  (``app.tenders.library.benchmark_for``).
- ``tender_recommendation`` drafts the award recommendation in English and in Arabic from the
  stored figures only (``recommendation_figures``): each bidder's stated and corrected totals,
  scores and rank from ``app.tenders.rules``, the open high rule findings (title and figures),
  and the open high AI findings as counts only (kind, severity, bidder): a model-written title,
  read from a bidder's letter, never reaches the prompt. No document and no item text is sent.
  The call is an ``ask`` with no documents under the job ``analysis``: on Claude it is answered
  natively (no citation is required of it and the router gates only non-Claude providers).
  The drafts are kept on the run with the model, the provider and the figures they were written
  from.
- ``bid_pdf_extract`` reads a bidder's priced BOQ from a PDF (filed as a document with a text
  layer; there is no OCR), in parts of at most ``PAGES_PER_CALL`` pages (one call each, the
  citations moved back to the document's page numbers, the rows merged in page order; a part
  that fails fails the run, so no partial draft is kept), and keeps the rows it reads, each
  with its page citation, as a ``bid_extraction_drafts`` row: values as text, exactly as read.
  A row without a citation to that document, or without a description, is dropped and
  counted. The draft is never a bid: a person reviews, edits and confirms it
  (``app.tenders.api``), and only the confirmation imports the rows, through the same reading
  and matching as a spreadsheet.

**The checking pass** (``verify_findings``, spec 5.4). Before the tender check, the bid analysis
(and the cross-check of ``app.tenders.deep_jobs``) store their findings, one more ``extract``
call (task ``finding_verify``) gets the candidates as C1..Cn with only the documents they cite,
and answers ``supported`` or ``unsupported`` for each. Only supported findings are stored; the
others (a missing verdict included) are counted on the run as ``unverified_count``. If that
call fails, the run fails ``verify_failed`` and nothing is stored. Estimates are not findings
and are not checked.

**The lease** (ruling R19). A job's lease is 15 minutes and one model call may take up to
``MODEL_TIMEOUT_SECONDS``; the bid analysis and the recommendation make two calls in a row and
a PDF extraction several. So the model work runs under ``_while_held``: the lease is renewed
(``app.worker.queue.heartbeat``) before each call and every ``HEARTBEAT_SECONDS`` while calls
run. When a renewal finds the job reclaimed by another worker, the calls are cancelled and
the run writes nothing. ``_finish`` also checks, under a lock on the job's row, that this
attempt still holds the job before anything is stored, so a late attempt can never turn a
run that another attempt finished into a failure. A part of a PDF that fails cancels the
parts still being read.

No number the model writes goes into a total: findings carry citations, estimates live only in
the rate library under their label, and extracted rates wait in a draft until a person confirms
them.
"""

import asyncio
import io
import json
import logging
import uuid
from collections.abc import Coroutine
from contextlib import suppress
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Any, Final, cast

from pypdf import PdfReader, PdfWriter
from sqlalchemy import delete, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.pagetext import all_pages_have_text, page_texts
from app.ai.types import (
    AskRequest,
    AskResult,
    Citation,
    ExtractedRecord,
    ExtractRequest,
    ExtractResult,
    MatchItem,
    MatchRequest,
    MatchResult,
    ModelBackend,
    SourceDocument,
)
from app.audit import record_event
from app.auth import CurrentUser
from app.db import tenant_session
from app.documents.models import Document
from app.tenders.levelling import json_safe, levelling_view
from app.tenders.library import BENCHMARK_SOURCES, benchmark_for
from app.tenders.models import (
    CONFIDENCES,
    SEVERITIES,
    Bid,
    Bidder,
    BidExtractionDraft,
    BoqItem,
    RateLibraryItem,
    RunKind,
    Tender,
    TenderAiRun,
    TenderDocument,
    TenderFinding,
    TenderMatchProposal,
)
from app.tenders.prompts import (
    BID_ANALYSIS_KEYS,
    BID_ANALYSIS_TASK,
    BID_MATCH_INSTRUCTIONS,
    BID_MATCH_TASK,
    BID_PDF_EXTRACT_KEYS,
    BID_PDF_EXTRACT_TASK,
    FINDING_VERIFY_KEYS,
    FINDING_VERIFY_TASK,
    MAX_ESTIMATE_ITEMS,
    MAX_EXTRACT_ROWS,
    MAX_MATCH_CANDIDATES,
    RECOMMENDATION_TASK,
    TENDER_CHECK_KEYS,
    TENDER_CHECK_TASK,
    BoqLine,
    Language,
    bid_analysis_instructions,
    bid_pdf_extract_instructions,
    finding_verify_instructions,
    recommendation_instructions,
    tender_check_instructions,
)
from app.worker.ai_jobs import (
    JobEndedError,
    JobStepError,
    run_ai_job,
    shown_status,
)
from app.worker.queue import ClaimedJob, JobKind, enqueue, heartbeat

if TYPE_CHECKING:  # app.worker.handlers imports this module to register the handlers
    from app.worker.handlers import WorkerContext

logger = logging.getLogger(__name__)

# The job lease is 15 minutes: a slower model call fails into a retry instead of being
# reclaimed by another worker while it is still running.
MODEL_TIMEOUT_SECONDS: float = 14 * 60
# How often the lease is renewed while model calls run (well inside the 15-minute lease).
HEARTBEAT_SECONDS: float = 4 * 60
RUNNING: Final = ("queued", "running")  # run statuses while its job has not finished
WORKER_ACTOR: Final = "system:tender_analysis"

CHECK_KINDS: Final = ("gap", "conflict", "risk_clause")
BID_KINDS: Final = ("deviation", "qualification")
ESTIMATE: Final = "estimate"
_EMPTY: Final = frozenset({"", "none", "n/a", "na", "-", "null", "nil"})
_MAX_TITLE: Final = 300
_MAX_DETAIL: Final = 4000
# An estimate above this is not a unit rate (numeric(18,4) holds 14 integer digits).
_MAX_RATE: Final = Decimal("1e12")


class AnalysisError(JobStepError):
    """A step of a tender job failed; the message is a short code, never model text."""


class RunInProgress(Exception):
    """A run of the same kind (and bid) has not finished yet."""


# --- requesting runs (the API) --------------------------------------------------------------


async def shown(session: AsyncSession, run: TenderAiRun) -> tuple[str, str | None]:
    """The run's (status, error_code) as users see it: a dead worker's run is interrupted."""
    return await shown_status(
        session, cast(JobKind, run.kind), run.id, run.status, run.error_code, RUNNING
    )


async def latest_run(
    session: AsyncSession,
    tender_id: uuid.UUID,
    kind: RunKind,
    bid_id: uuid.UUID | None = None,
    bidder_id: uuid.UUID | None = None,
) -> TenderAiRun | None:
    statement = select(TenderAiRun).where(
        TenderAiRun.tender_id == tender_id, TenderAiRun.kind == kind
    )
    if bid_id is not None:
        statement = statement.where(TenderAiRun.bid_id == bid_id)
    if bidder_id is not None:
        statement = statement.where(TenderAiRun.bidder_id == bidder_id)
    return (
        await session.execute(
            statement.order_by(TenderAiRun.created_at.desc(), TenderAiRun.id.desc()).limit(1)
        )
    ).scalar_one_or_none()


async def request_run(
    session: AsyncSession,
    user: CurrentUser,
    tender: Tender,
    kind: RunKind,
    bid_id: uuid.UUID | None = None,
    *,
    bidder_id: uuid.UUID | None = None,
    document_id: uuid.UUID | None = None,
    check_running: bool = True,
) -> TenderAiRun:
    """Queue a run of ``kind`` (the caller holds the tender row locked). Raises
    ``RunInProgress`` when the latest run of that kind (and bid, or bidder) has not finished.
    A PDF extraction names its ``bidder_id`` and ``document_id``. A tender question checks its
    own thread instead (``check_running=False``): questions in other threads may run."""
    previous = (
        await latest_run(session, tender.id, kind, bid_id, bidder_id) if check_running else None
    )
    if previous is not None and (await shown(session, previous))[0] in RUNNING:
        raise RunInProgress(kind)
    run = TenderAiRun(
        id=uuid.uuid4(),
        tenant_id=tender.tenant_id,
        tender_id=tender.id,
        bid_id=bid_id,
        bidder_id=bidder_id,
        document_id=document_id,
        kind=kind,
        status="queued",
        requested_by=user.user_id,
    )
    session.add(run)
    await session.flush()
    await enqueue(session, tender.tenant_id, kind, run.id)
    await record_event(
        session,
        user,
        "tender.ai_run_requested",
        "tender",
        str(tender.id),
        data={
            "run_id": str(run.id),
            "kind": kind,
            "bid_id": None if bid_id is None else str(bid_id),
            **({} if bidder_id is None else {"bidder_id": str(bidder_id)}),
            **({} if document_id is None else {"document_id": str(document_id)}),
        },
    )
    await session.refresh(run)
    return run


# --- shared steps ---------------------------------------------------------------------------


async def _start(session: AsyncSession, job: ClaimedJob) -> TenderAiRun | None:
    """Lock the job's run and mark it running; None when it is gone or already finished."""
    run = (
        await session.execute(
            select(TenderAiRun).where(TenderAiRun.id == job.ref_id).with_for_update()
        )
    ).scalar_one_or_none()
    if run is None or run.status not in RUNNING:
        logger.warning("Run %s of job %s is gone or finished; nothing to do", job.ref_id, job.id)
        return None
    run.status, run.error_code = "running", None
    return run


class LeaseLost(Exception):
    """This attempt no longer holds its job (the lease ran out and another worker took it):
    stop, and write nothing."""


async def _keep_lease(job: ClaimedJob) -> None:
    """Renew the lease now; ``LeaseLost`` when the job is another attempt's."""
    if not await heartbeat(job):
        raise LeaseLost


async def _while_held[T](job: ClaimedJob, work: Coroutine[Any, Any, T]) -> T:
    """Run ``work`` (the model calls) while renewing the job's lease every
    ``HEARTBEAT_SECONDS``. When a renewal finds the job reclaimed, ``work`` is cancelled and
    ``LeaseLost`` raised."""
    await _keep_lease(job)
    task = asyncio.ensure_future(work)
    try:
        while True:
            done, _ = await asyncio.wait({task}, timeout=HEARTBEAT_SECONDS)
            if done:
                return task.result()
            await _keep_lease(job)
    finally:
        if not task.done():
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task


async def _unless_reclaimed(job: ClaimedJob, steps: Coroutine[Any, Any, None]) -> None:
    """Run a handler's steps; a lost lease ends them quietly (the other attempt owns the run,
    and the worker's own completion of this attempt is ignored as stale)."""
    try:
        await steps
    except LeaseLost:
        logger.warning(
            "Job %s attempt %d lost its lease; run %s left to the attempt that holds it",
            job.id,
            job.attempts,
            job.ref_id,
        )


def _fail_now(run: TenderAiRun, code: str) -> None:
    run.status, run.error_code, run.finished_at = "failed", code, datetime.now(UTC)


# This attempt still holds its job; the row lock keeps it so until the result is committed.
_HELD: Final = text(
    "select 1 from jobs where id = :id and status = 'running' and attempts = :attempts for update"
)


async def _finish(job: ClaimedJob, session: AsyncSession) -> TenderAiRun | None:
    """The job's run, locked, for storing a result; None when it was removed meanwhile, or
    when this attempt no longer holds the job (then nothing may be written)."""
    held = (await session.execute(_HELD, {"id": job.id, "attempts": job.attempts})).first()
    if held is None:
        logger.warning(
            "Job %s attempt %d no longer holds its job; result of run %s dropped",
            job.id,
            job.attempts,
            job.ref_id,
        )
        return None
    return (
        await session.execute(
            select(TenderAiRun).where(TenderAiRun.id == job.ref_id).with_for_update()
        )
    ).scalar_one_or_none()


async def _lacks_text(pdfs: list[bytes]) -> bool:
    """True when any of the PDFs has a page without a text layer (blocking: pypdf)."""
    for pdf in pdfs:
        if not all_pages_have_text(await asyncio.to_thread(page_texts, pdf)):
            return True
    return False


def _no_text_layer(result: ExtractResult) -> ExtractResult:
    """``result`` replaced by the failure of a run whose model needed text the PDF lacks."""
    return ExtractResult(
        "error", [], 0, result.model, result.input_tokens, result.output_tokens, "no_text_layer"
    )


def _failure_code(result: AskResult | ExtractResult | MatchResult) -> str:
    return "refused" if result.status == "refused" else result.error_code or "ai_unavailable"


async def _pdfs(ctx: "WorkerContext", keys: list[str]) -> list[bytes]:
    try:
        return [await ctx.store.get(key) for key in keys]
    except Exception as exc:
        raise AnalysisError("storage_unavailable") from exc


async def _call(coro: Any) -> Any:
    try:
        return await asyncio.wait_for(coro, timeout=MODEL_TIMEOUT_SECONDS)
    except TimeoutError as exc:
        raise AnalysisError("timeout") from exc
    except Exception as exc:  # a backend bug or network fault; its message may quote text
        raise AnalysisError("ai_unavailable") from exc


def _blank(value: str | None) -> str | None:
    if value is None or value.strip().lower() in _EMPTY:
        return None
    return value.strip()


def _citation_json(c: Citation) -> dict[str, Any]:
    return {**asdict(c), "document_id": str(c.document_id)}


def _worker(tenant_id: uuid.UUID) -> CurrentUser:
    return CurrentUser(user_id=WORKER_ACTOR, tenant_id=tenant_id, email="", roles=frozenset())


@dataclass
class CandidateFinding:
    kind: str
    severity: str
    title: str
    detail: str | None
    citations: list[dict[str, Any]]
    boq_item_id: uuid.UUID | None = None


def _finding(
    record: ExtractedRecord, kinds: tuple[str, ...], aliases: dict[str, uuid.UUID]
) -> CandidateFinding | None:
    """A cited record as a finding, or None when a value is unusable."""
    f = record.fields
    kind = (_blank(f.get("kind")) or "").lower()
    severity = (_blank(f.get("severity")) or "").lower()
    title = _blank(f.get("title"))
    if kind not in kinds or severity not in SEVERITIES or title is None:
        return None
    detail = _blank(f.get("detail"))
    item = _blank(f.get("item"))
    return CandidateFinding(
        kind=kind,
        severity=severity,
        title=title[:_MAX_TITLE],
        detail=None if detail is None else detail[:_MAX_DETAIL],
        citations=[_citation_json(c) for c in record.citations],
        boq_item_id=None if item is None else aliases.get(item.upper()),
    )


def _cited(record: ExtractedRecord, document_ids: set[uuid.UUID]) -> ExtractedRecord | None:
    """The record with only its citations to the documents sent; None when none is left."""
    citations = [c for c in record.citations if c.document_id in document_ids]
    return ExtractedRecord(record.fields, citations) if citations else None


async def _replace_findings(
    session: AsyncSession,
    tender_id: uuid.UUID,
    tenant_id: uuid.UUID,
    bid_id: uuid.UUID | None,
    kinds: tuple[str, ...],
    found: list[CandidateFinding],
) -> list[TenderFinding]:
    """Replace the open AI findings of ``kinds`` on the tender (bid_id None) or on one bid; a
    decided finding stays, and one found again (same kind and title) is not added twice."""
    scope = TenderFinding.bid_id.is_(None) if bid_id is None else TenderFinding.bid_id == bid_id
    where = (
        TenderFinding.tender_id == tender_id,
        TenderFinding.source == "ai",
        TenderFinding.kind.in_(kinds),
        scope,
    )
    # A row a person decides meanwhile no longer matches status = 'open' once its lock is
    # released (Postgres re-checks the condition), so a decision is never deleted.
    await session.execute(delete(TenderFinding).where(*where, TenderFinding.status == "open"))
    decided = {
        (f.kind, f.title.strip().casefold())
        for f in (await session.execute(select(TenderFinding).where(*where))).scalars()
    }
    rows: list[TenderFinding] = []
    for finding in found:
        key = (finding.kind, finding.title.strip().casefold())
        if key in decided:
            continue
        decided.add(key)  # one per kind and title within a run too
        rows.append(
            TenderFinding(
                id=uuid.uuid4(),
                tenant_id=tenant_id,
                tender_id=tender_id,
                bid_id=bid_id,
                boq_item_id=finding.boq_item_id,
                kind=finding.kind,
                severity=finding.severity,
                source="ai",
                title=finding.title,
                detail=finding.detail,
                citations=finding.citations,
            )
        )
    session.add_all(rows)
    await session.flush()
    return rows


# --- the checking pass (spec 5.4) -----------------------------------------------------------

VERIFY_FAILED: Final = "verify_failed"


def finding_verify_request(
    candidates: dict[str, CandidateFinding], documents: list[SourceDocument]
) -> ExtractRequest:
    titles = {str(d.document_id): d.title for d in documents}
    return ExtractRequest(
        task=FINDING_VERIFY_TASK,
        documents=documents,
        instructions=finding_verify_instructions(
            [
                (
                    key,
                    c.kind,
                    c.severity,
                    c.title,
                    c.detail,
                    [
                        (
                            titles.get(str(cite["document_id"]), str(cite["document_title"])),
                            int(cite["start_page"]),
                            int(cite["end_page"]),
                            str(cite["cited_text"]),
                        )
                        for cite in c.citations
                    ],
                )
                for key, c in candidates.items()
            ]
        ),
        keys=FINDING_VERIFY_KEYS,
        terminal_key="reason",
    )


async def verify_findings(
    backend: ModelBackend,
    candidates: list[CandidateFinding],
    documents: list[SourceDocument],
) -> tuple[list[CandidateFinding], int]:
    """The checking pass: one ``finding_verify`` call is given the candidates (as C1..Cn) and
    only the documents they cite, and answers ``supported`` or ``unsupported`` for each. Returns
    the supported candidates and the count of the others (not stored). A missing verdict, a
    verdict for an id that was not listed, or a record citing no document sent, supports
    nothing. A failed call raises ``AnalysisError("verify_failed")`` (retried), or, when the
    backend says a retry will not help, ``JobEndedError("verify_failed")``: either way nothing
    is stored unchecked. No candidates: no call."""
    if not candidates:
        return [], 0
    listed = {f"C{n}": c for n, c in enumerate(candidates, start=1)}
    cited = {str(cite["document_id"]) for c in candidates for cite in c.citations}
    sent = [d for d in documents if str(d.document_id) in cited]
    try:
        result: ExtractResult = await _call(backend.extract(finding_verify_request(listed, sent)))
    except AnalysisError as exc:
        raise AnalysisError(VERIFY_FAILED) from exc
    if result.status != "done":
        if result.retryable:
            raise AnalysisError(VERIFY_FAILED)
        raise JobEndedError(VERIFY_FAILED)
    sent_ids = {d.document_id for d in sent}
    verdicts: dict[str, bool] = {}
    for record in result.records:
        if _cited(record, sent_ids) is None:
            continue
        key = (_blank(record.fields.get("finding")) or "").upper()
        if key not in listed:
            continue
        supported = (_blank(record.fields.get("verdict")) or "").lower() == "supported"
        verdicts[key] = verdicts.get(key, True) and supported  # any "unsupported" wins
    kept = [c for key, c in listed.items() if verdicts.get(key, False)]
    return kept, len(candidates) - len(kept)


@dataclass
class _Sorted:
    """A run's records sorted: the usable findings, and the counts of those left out."""

    found: list[CandidateFinding] = field(default_factory=list)
    uncited: int = 0
    invalid: int = 0
    unverified: int = 0


def sort_findings(
    records: list[ExtractedRecord],
    sent: set[uuid.UUID],
    kinds: tuple[str, ...],
    aliases: dict[str, uuid.UUID] | None = None,
) -> _Sorted:
    """Records citing a document sent, as findings of ``kinds``; the others counted uncited
    (no citation to a document sent) or invalid (an unusable value)."""
    sorted_ = _Sorted()
    for record in records:
        cited = _cited(record, sent)
        if cited is None:
            sorted_.uncited += 1
            continue
        finding = _finding(cited, kinds, aliases or {})
        if finding is None:
            sorted_.invalid += 1
        else:
            sorted_.found.append(finding)
    return sorted_


async def _checked(
    job: ClaimedJob,
    backend: ModelBackend,
    found: list[CandidateFinding],
    documents: list[SourceDocument],
) -> tuple[list[CandidateFinding], int]:
    """The checking pass of a run's findings, with a fresh lease for its call."""
    if found:
        await _keep_lease(job)
    return await verify_findings(backend, found, documents)


# --- tender check ---------------------------------------------------------------------------


@dataclass
class _Doc:
    document_id: uuid.UUID
    title: str
    storage_key: str
    role: str


@dataclass
class _CheckInput:
    tender_id: uuid.UUID
    documents: list[_Doc]
    items: list[BoqLine]


async def _load_check(job: ClaimedJob) -> _CheckInput | None:
    async with tenant_session(job.tenant_id) as session:
        run = await _start(session, job)
        if run is None:
            return None
        docs = [
            _Doc(r.id, r.title, r.storage_key, r.role)
            for r in await session.execute(
                select(Document.id, Document.title, Document.storage_key, TenderDocument.role)
                .join(
                    Document,
                    (Document.tenant_id == TenderDocument.tenant_id)
                    & (Document.id == TenderDocument.document_id),
                )
                .where(TenderDocument.tender_id == run.tender_id)
                .order_by(TenderDocument.created_at, TenderDocument.document_id)
            )
        ]
        if not docs:
            _fail_now(run, "no_documents")
            return None
        items = [
            (
                row.ref,
                row.section,
                row.description,
                row.unit,
                None if row.quantity is None else format(row.quantity.normalize(), "f"),
            )
            for row in (
                await session.execute(
                    select(BoqItem).where(BoqItem.tender_id == run.tender_id).order_by(BoqItem.seq)
                )
            ).scalars()
        ]
        return _CheckInput(run.tender_id, docs, items)


def check_request(loaded: _CheckInput, pdfs: list[bytes]) -> ExtractRequest:
    return ExtractRequest(
        task=TENDER_CHECK_TASK,
        documents=[
            SourceDocument(d.document_id, d.title, pdf)
            for d, pdf in zip(loaded.documents, pdfs, strict=True)
        ],
        instructions=tender_check_instructions(
            [(d.title, d.role) for d in loaded.documents], loaded.items
        ),
        keys=TENDER_CHECK_KEYS,
        terminal_key="detail",  # a key-like line inside the detail never cuts it short
    )


async def _check(job: ClaimedJob, ctx: "WorkerContext") -> None:
    loaded = await _load_check(job)
    if loaded is None:
        return
    pdfs = await _pdfs(ctx, [d.storage_key for d in loaded.documents])
    backend = await ctx.backends.for_tenant(job.tenant_id)
    request = check_request(loaded, pdfs)
    sent = {d.document_id for d in loaded.documents}

    async def calls() -> tuple[ExtractResult, _Sorted]:
        result: ExtractResult = await _call(backend.extract(request))
        if result.status != "done":
            return result, _Sorted()
        # A model that checks quotes against page text cannot read a scan without text.
        if result.verification == "quotes" and await _lacks_text(pdfs):
            return _no_text_layer(result), _Sorted()
        sorted_ = sort_findings(result.records, sent, CHECK_KINDS)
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
            logger.info("Tender check %s failed: %s", run.id, run.error_code)
            return
        found, uncited, invalid = sorted_.found, sorted_.uncited, sorted_.invalid
        rows = await _replace_findings(
            session, run.tender_id, run.tenant_id, None, CHECK_KINDS, found
        )
        run.status, run.error_code, run.finished_at = "done", None, datetime.now(UTC)
        run.provider = result.provider
        run.uncited_count, run.invalid_count = result.uncited_count + uncited, invalid
        run.unverified_count = sorted_.unverified
        await record_event(
            session,
            _worker(job.tenant_id),
            "tender.checked",
            "tender",
            str(run.tender_id),
            data={
                "run_id": str(run.id),
                "finding_ids": [str(r.id) for r in rows],
                "uncited_count": run.uncited_count,
                "invalid_count": invalid,
                "unverified_count": run.unverified_count,
            },
        )
        logger.info(
            "Tender check %s: %d findings, %d uncited, %d invalid, %d unverified",
            run.id,
            len(rows),
            run.uncited_count,
            invalid,
            run.unverified_count,
        )


async def tender_check(job: ClaimedJob, ctx: "WorkerContext") -> None:
    """Worker handler for ``tender_check`` jobs (``job.ref_id`` is the run id)."""
    await run_ai_job(job, lambda: _unless_reclaimed(job, _check(job, ctx)), mark_failed)


# --- bid analysis ---------------------------------------------------------------------------


@dataclass
class _Item:
    alias: str
    id: uuid.UUID
    ref: str | None
    description: str
    unit: str | None


@dataclass
class _BidInput:
    tender_id: uuid.UUID
    bid_id: uuid.UUID
    bidder: str
    currency: str
    letter: _Doc
    unmatched: list[_Item]
    candidates: list[tuple[uuid.UUID, str]] = field(default_factory=list)  # (id, text)


async def _load_bid(job: ClaimedJob) -> _BidInput | None:
    async with tenant_session(job.tenant_id) as session:
        run = await _start(session, job)
        if run is None:
            return None
        found = (
            await session.execute(
                select(Bid, Bidder, Tender)
                .join(Bidder, (Bidder.tenant_id == Bid.tenant_id) & (Bidder.id == Bid.bidder_id))
                .join(Tender, (Tender.tenant_id == Bid.tenant_id) & (Tender.id == Bid.tender_id))
                .where(Bid.id == run.bid_id)
            )
        ).one_or_none()
        if found is None:
            _fail_now(run, "no_bid")
            return None
        bid, bidder, tender = found
        document = (
            None
            if bid.letter_document_id is None
            else (
                await session.execute(select(Document).where(Document.id == bid.letter_document_id))
            ).scalar_one_or_none()
        )
        if document is None:
            _fail_now(run, "no_letter")
            return None
        rows = list(
            (
                await session.execute(
                    select(BoqItem).where(BoqItem.tender_id == tender.id).order_by(BoqItem.seq)
                )
            ).scalars()
        )
        benchmarks = await benchmark_for(session, rows, currency=tender.currency)
        unmatched = [
            _Item(f"I{n}", row.id, row.ref, row.description, row.unit)
            for n, row in enumerate(
                (r for r in rows if benchmarks.get(r.id) is None and r.library_item_id is None),
                start=1,
            )
        ][:MAX_ESTIMATE_ITEMS]
        candidates: list[tuple[uuid.UUID, str]] = []
        if unmatched:
            library = (
                await session.execute(
                    select(RateLibraryItem)
                    .where(
                        RateLibraryItem.source.in_(BENCHMARK_SOURCES),
                        RateLibraryItem.currency == tender.currency,
                    )
                    .order_by(
                        RateLibraryItem.as_of.desc().nulls_last(),
                        RateLibraryItem.created_at.desc(),
                        RateLibraryItem.id,
                    )
                    .limit(MAX_MATCH_CANDIDATES)
                )
            ).scalars()
            candidates = [
                (e.id, f"{e.code or '-'} — {e.description} — {e.unit or '-'}") for e in library
            ]
        return _BidInput(
            tender_id=tender.id,
            bid_id=bid.id,
            bidder=bidder.name,
            currency=tender.currency,
            letter=_Doc(document.id, document.title, document.storage_key, "letter"),
            unmatched=unmatched,
            candidates=candidates,
        )


def bid_request(loaded: _BidInput, pdf: bytes) -> ExtractRequest:
    return ExtractRequest(
        task=BID_ANALYSIS_TASK,
        documents=[SourceDocument(loaded.letter.document_id, loaded.letter.title, pdf)],
        instructions=bid_analysis_instructions(
            loaded.currency,
            [(i.alias, i.ref, i.description, i.unit) for i in loaded.unmatched],
        ),
        keys=BID_ANALYSIS_KEYS,
        terminal_key="detail",  # a line "item: ..." or "rate: ..." in the detail stays in it
    )


def match_request(loaded: _BidInput) -> MatchRequest:
    return MatchRequest(
        task=BID_MATCH_TASK,
        left=[
            MatchItem(str(i.id), f"{i.ref or '-'} — {i.description} — {i.unit or '-'}")
            for i in loaded.unmatched
        ],
        right=[MatchItem(str(entry_id), text) for entry_id, text in loaded.candidates],
        instructions=BID_MATCH_INSTRUCTIONS,
    )


def _rate(value: str | None) -> Decimal | None:
    text = _blank(value)
    if text is None:
        return None
    try:
        rate = Decimal(text.replace(",", ""))
    except InvalidOperation:
        return None
    if not rate.is_finite() or rate <= 0 or rate >= _MAX_RATE:
        return None
    return rate.quantize(Decimal("0.0001"))


@dataclass
class _Estimate:
    item: _Item
    rate: Decimal


def _sort_bid(
    records: list[ExtractedRecord], loaded: _BidInput
) -> tuple[_Sorted, dict[uuid.UUID, _Estimate]]:
    """A bid analysis's records: its findings and counts, and its estimates by item."""
    aliases = {i.alias: i.id for i in loaded.unmatched}
    by_alias = {i.alias: i for i in loaded.unmatched}
    sorted_ = _Sorted()
    estimates: dict[uuid.UUID, _Estimate] = {}
    for record in records:
        cited = _cited(record, {loaded.letter.document_id})
        if cited is None:
            sorted_.uncited += 1
            continue
        kind = (_blank(cited.fields.get("kind")) or "").lower()
        if kind == ESTIMATE:
            item = by_alias.get((_blank(cited.fields.get("item")) or "").upper())
            rate = _rate(cited.fields.get("rate"))
            if item is None or rate is None:
                sorted_.invalid += 1
            else:
                estimates[item.id] = _Estimate(item, rate)  # the last one for an item wins
            continue
        finding = _finding(cited, BID_KINDS, aliases)
        if finding is None:
            sorted_.invalid += 1
        else:
            sorted_.found.append(finding)
    return sorted_, estimates


async def _analyse(job: ClaimedJob, ctx: "WorkerContext") -> None:
    loaded = await _load_bid(job)
    if loaded is None:
        return
    (pdf,) = await _pdfs(ctx, [loaded.letter.storage_key])
    backend: ModelBackend = await ctx.backends.for_tenant(job.tenant_id)
    request = bid_request(loaded, pdf)

    async def calls() -> tuple[
        ExtractResult, MatchResult | None, _Sorted, dict[uuid.UUID, _Estimate]
    ]:
        result: ExtractResult = await _call(backend.extract(request))
        if result.status != "done":
            return result, None, _Sorted(), {}
        sorted_, estimates = _sort_bid(result.records, loaded)
        sorted_.found, sorted_.unverified = await _checked(
            job, backend, sorted_.found, request.documents
        )
        matched: MatchResult | None = None
        if loaded.unmatched and loaded.candidates:
            await _keep_lease(job)  # another call: a fresh lease for it
            matched = await _call(backend.match(match_request(loaded)))
        return result, matched, sorted_, estimates

    result, matched, sorted_, estimates = await _while_held(job, calls())
    async with tenant_session(job.tenant_id) as session:
        run = await _finish(job, session)
        if run is None:
            return
        run.model, run.provider = result.model, None
        failed = result if result.status != "done" else matched
        if failed is not None and failed.status != "done":
            _fail_now(run, _failure_code(failed))
            logger.info("Bid analysis %s failed: %s", run.id, run.error_code)
            return
        found, uncited, invalid = sorted_.found, sorted_.uncited, sorted_.invalid
        rows = await _replace_findings(
            session, loaded.tender_id, run.tenant_id, loaded.bid_id, BID_KINDS, found
        )
        estimate_ids = await _store_estimates(session, run.tenant_id, loaded, estimates)
        proposal_ids = await _store_proposals(session, run.tenant_id, loaded, matched)
        run.status, run.error_code, run.finished_at = "done", None, datetime.now(UTC)
        run.provider = result.provider
        run.uncited_count, run.invalid_count = result.uncited_count + uncited, invalid
        run.unverified_count = sorted_.unverified
        await record_event(
            session,
            _worker(job.tenant_id),
            "tender.bid_analysed",
            "bid",
            str(loaded.bid_id),
            data={
                "run_id": str(run.id),
                "finding_ids": [str(r.id) for r in rows],
                "estimate_ids": [str(i) for i in estimate_ids],
                "proposal_ids": [str(i) for i in proposal_ids],
                "uncited_count": run.uncited_count,
                "invalid_count": invalid,
                "unverified_count": run.unverified_count,
            },
        )
        logger.info(
            "Bid analysis %s: %d findings, %d estimates, %d proposals, %d uncited, %d invalid",
            run.id,
            len(rows),
            len(estimate_ids),
            len(proposal_ids),
            run.uncited_count,
            invalid,
        )


def estimate_source_ref(bidder: str) -> str:
    """Where an AI estimate came from: the bid analysis of this bidder (bidder names are unique
    within a tender, and the estimate's ``tender_id`` names the tender)."""
    return f"AI estimate · {bidder}"


async def _store_estimates(
    session: AsyncSession,
    tenant_id: uuid.UUID,
    loaded: _BidInput,
    estimates: dict[uuid.UUID, _Estimate],
) -> list[uuid.UUID]:
    """One AI estimate per item and bid, named after the bid (``estimate_source_ref``): a new
    one replaces that bid's earlier estimate of the item, never another bid's."""
    if not estimates:
        return []
    source_ref = estimate_source_ref(loaded.bidder)
    await session.execute(
        delete(RateLibraryItem).where(
            RateLibraryItem.source == "ai_estimate",
            RateLibraryItem.boq_item_id.in_(list(estimates)),
            RateLibraryItem.source_ref == source_ref,
        )
    )
    today = datetime.now(UTC).date()
    rows = [
        RateLibraryItem(
            id=uuid.uuid4(),
            tenant_id=tenant_id,
            code=e.item.ref,
            description=e.item.description,
            unit=e.item.unit,
            rate=e.rate,
            currency=loaded.currency,
            source="ai_estimate",
            source_ref=source_ref,
            as_of=today,
            tender_id=loaded.tender_id,
            boq_item_id=e.item.id,
        )
        for e in estimates.values()
    ]
    session.add_all(rows)
    await session.flush()
    return [r.id for r in rows]


async def _store_proposals(
    session: AsyncSession, tenant_id: uuid.UUID, loaded: _BidInput, matched: MatchResult | None
) -> list[uuid.UUID]:
    """The model's pairs as ``proposed`` matches; a pair already there is left as it is."""
    if matched is None:
        return []
    items = {str(i.id) for i in loaded.unmatched}
    entries = {str(entry_id) for entry_id, _ in loaded.candidates}
    values = [
        {
            "id": uuid.uuid4(),
            "tenant_id": tenant_id,
            "tender_id": loaded.tender_id,
            "boq_item_id": uuid.UUID(pair.left_key),
            "library_item_id": uuid.UUID(pair.right_key),
            "confidence": pair.confidence,
            "status": "proposed",
        }
        for pair in matched.pairs
        if pair.left_key in items and pair.right_key in entries and pair.confidence in CONFIDENCES
    ]
    if not values:
        return []
    inserted = await session.execute(
        insert(TenderMatchProposal)
        .values(values)
        .on_conflict_do_nothing(index_elements=["boq_item_id", "library_item_id"])
        .returning(TenderMatchProposal.id)
    )
    return list(inserted.scalars())


async def bid_analysis(job: ClaimedJob, ctx: "WorkerContext") -> None:
    """Worker handler for ``bid_analysis`` jobs (``job.ref_id`` is the run id)."""
    await run_ai_job(job, lambda: _unless_reclaimed(job, _analyse(job, ctx)), mark_failed)


# --- award recommendation -------------------------------------------------------------------

LANGUAGES: Final[tuple[Language, ...]] = ("en", "ar")
# Rule-finding figure keys that carry text a bidder wrote: left out of the prompt.
_BIDDER_TEXT: Final = frozenset({"note"})


async def recommendation_figures(session: AsyncSession, tender_id: uuid.UUID) -> dict[str, Any]:
    """The stored figures a recommendation is drafted from, as JSON-safe values: the currency
    and commercial weight, and the total the ranking uses (``rank_basis``); per bidder (best
    rank first) the stated, corrected and normalised totals, the scores and the rank, all from
    ``app.tenders.rules``; the open high rule findings with their titles and figures; the
    ranking check of each bid flagged unbalanced (``LevellingView.ranking_checks``: ranks and
    totals only); and the open high AI findings as counts by kind, severity and bidder.
    Raises ``LookupError`` when the tender is not visible."""
    view = await levelling_view(session, tender_id)
    names = {b.bid_id: b.name for b in view.bids}
    bidders = []
    for column in view.bids:
        totals, score = view.totals.get(column.bid_id), view.scores.get(column.bid_id)
        bidders.append(
            {
                "bidder": column.name,
                "stated_total": None if totals is None else totals.stated,
                "corrected_total": None if totals is None else totals.corrected,
                "normalised_total": None if totals is None else totals.normalised,
                "commercial_score": None if score is None else score.commercial,
                "technical_score": None if score is None else score.technical,
                "overall_score": None if score is None else score.overall,
                "rank": None if score is None else score.rank,
            }
        )
    bidders.sort(key=lambda b: (b["rank"] is None, b["rank"] or 0, b["bidder"]))
    findings = (
        await session.execute(
            select(TenderFinding)
            .where(
                TenderFinding.tender_id == tender_id,
                TenderFinding.status == "open",
                TenderFinding.severity == "high",
            )
            .order_by(TenderFinding.kind, TenderFinding.created_at, TenderFinding.id)
        )
    ).scalars()
    # A rule finding's title and figures are written by app.tenders.rules. An AI finding's title
    # is model text read from a bidder's letter or the tender documents: only its kind,
    # severity, bidder and a count reach the prompt, never its words.
    rule_findings: list[dict[str, Any]] = []
    ai_counts: dict[tuple[str, str, str | None], int] = {}
    for f in findings:
        bidder = None if f.bid_id is None else names.get(f.bid_id)
        if f.source == "rule":
            # A missing rate's ``note`` is the bidder's own words in a rate cell ("Included",
            # or anything else): it never reaches the prompt, whatever the severity.
            shown = {k: v for k, v in (f.figures or {}).items() if k not in _BIDDER_TEXT}
            rule_findings.append(
                {"bidder": bidder, "kind": f.kind, "title": f.title, "figures": shown}
            )
        else:
            key = (f.kind, f.severity, bidder)
            ai_counts[key] = ai_counts.get(key, 0) + 1
    figures: dict[str, Any] = json_safe(
        {
            "currency": view.currency,
            "commercial_weight": view.commercial_weight,
            "rank_basis": view.rank_basis,
            "bidders": bidders,
            "open_high_findings": rule_findings,
            "ranking_checks": [
                {
                    "bidder": names.get(bid_id),
                    "rank_now": check.rank_now,
                    "rank_at_median": check.rank_at_median,
                    "changed": check.changed,
                    "total_now": check.total_now,
                    "total_at_median": check.total_at_median,
                }
                for bid_id, check in view.ranking_checks.items()
            ],
            "open_high_ai_findings": [
                {"kind": kind, "severity": severity, "bidder": bidder, "count": count}
                for (kind, severity, bidder), count in sorted(
                    ai_counts.items(), key=lambda kv: (kv[0][0], kv[0][2] or "")
                )
            ],
        }
    )
    return figures


def figures_text(figures: dict[str, Any]) -> str:
    """The figures as the recommendation prompt sends them."""
    return json.dumps(figures, ensure_ascii=False, indent=1, sort_keys=True)


def recommendation_request(figures: dict[str, Any], language: Language) -> AskRequest:
    return AskRequest(
        question=figures_text(figures),
        documents=[],
        instructions=recommendation_instructions(language),
        task=RECOMMENDATION_TASK,
    )


async def _load_recommendation(job: ClaimedJob) -> dict[str, Any] | None:
    async with tenant_session(job.tenant_id) as session:
        run = await _start(session, job)
        if run is None:
            return None
        try:
            figures = await recommendation_figures(session, run.tender_id)
        except LookupError:
            _fail_now(run, "no_tender")
            return None
        if not figures["bidders"]:
            _fail_now(run, "no_bids")
            return None
        return figures


async def _recommend(job: ClaimedJob, ctx: "WorkerContext") -> None:
    figures = await _load_recommendation(job)
    if figures is None:
        return
    backend = await ctx.backends.for_tenant(job.tenant_id)
    drafts: dict[str, str] = {}
    answers: list[AskResult] = []

    async def calls() -> None:
        for n, language in enumerate(LANGUAGES):
            if n:
                await _keep_lease(job)  # one call per language: a fresh lease for each
            answer: AskResult = await _call(backend.ask(recommendation_request(figures, language)))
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
            logger.info("Recommendation %s failed: %s", run.id, run.error_code)
            return
        finished = datetime.now(UTC)
        run.status, run.error_code, run.finished_at = "done", None, finished
        run.provider = last.provider
        run.result = {
            "en": drafts["en"],
            "ar": drafts["ar"],
            "model": last.model,
            "provider": last.provider,
            "drafted_at": finished.isoformat(),
            "figures": figures,
        }
        await record_event(
            session,
            _worker(job.tenant_id),
            "tender.recommendation_drafted",
            "tender",
            str(run.tender_id),
            data={"run_id": str(run.id), "bidders": len(figures["bidders"])},
        )


async def tender_recommendation(job: ClaimedJob, ctx: "WorkerContext") -> None:
    """Worker handler for ``tender_recommendation`` jobs (``job.ref_id`` is the run id)."""
    await run_ai_job(job, lambda: _unless_reclaimed(job, _recommend(job, ctx)), mark_failed)


# --- priced BOQ from a PDF -------------------------------------------------------------------

# How long a stored value may be: a description, and every other cell.
_MAX_DESCRIPTION: Final = 2000
_MAX_CELL: Final = 200
_MAX_QUOTE: Final = 500


@dataclass
class _PdfInput:
    tender_id: uuid.UUID
    bidder_id: uuid.UUID
    currency: str
    document: _Doc


async def _load_pdf(job: ClaimedJob) -> _PdfInput | None:
    async with tenant_session(job.tenant_id) as session:
        run = await _start(session, job)
        if run is None:
            return None
        found = (
            await session.execute(
                select(Document, Tender.currency)
                .join(Tender, Tender.tenant_id == Document.tenant_id)
                .where(Document.id == run.document_id, Tender.id == run.tender_id)
            )
        ).one_or_none()
        if found is None or run.bidder_id is None:
            _fail_now(run, "no_document")
            return None
        document, currency = found
        return _PdfInput(
            tender_id=run.tender_id,
            bidder_id=run.bidder_id,
            currency=currency,
            document=_Doc(document.id, document.title, document.storage_key, "priced_boq"),
        )


# A long priced BOQ is read in parts of at most this many pages, one model call each (R18).
PAGES_PER_CALL: Final = 15
# How many parts are read at the same time.
_PARALLEL_CALLS: Final = 3


@dataclass(frozen=True)
class PdfPart:
    """Pages ``first_page``..``last_page`` (1-based, of the whole document) as their own PDF."""

    first_page: int
    last_page: int
    page_count: int  # of the whole document
    pdf: bytes


def split_pages(pdf: bytes, per_part: int = PAGES_PER_CALL) -> list[PdfPart]:
    """The PDF in parts of at most ``per_part`` pages, in page order (blocking: pypdf). A PDF
    that fits in one part is sent as it is."""
    reader = PdfReader(io.BytesIO(pdf))
    count = len(reader.pages)
    if count <= per_part:
        return [PdfPart(1, max(count, 1), max(count, 1), pdf)]
    parts: list[PdfPart] = []
    for start in range(0, count, per_part):
        end = min(start + per_part, count)
        writer = PdfWriter()
        for index in range(start, end):
            writer.add_page(reader.pages[index])
        buffer = io.BytesIO()
        writer.write(buffer)
        parts.append(PdfPart(start + 1, end, count, buffer.getvalue()))
    return parts


def pdf_extract_request(loaded: _PdfInput, part: PdfPart) -> ExtractRequest:
    whole = part.first_page == 1 and part.last_page == part.page_count
    title = loaded.document.title
    if not whole:
        title = f"{title} (pages {part.first_page}-{part.last_page} of {part.page_count})"
    return ExtractRequest(
        task=BID_PDF_EXTRACT_TASK,
        documents=[SourceDocument(loaded.document.document_id, title, part.pdf)],
        instructions=bid_pdf_extract_instructions(
            loaded.currency,
            None if whole else (part.first_page, part.last_page, part.page_count),
        ),
        keys=BID_PDF_EXTRACT_KEYS,
        terminal_key="description",  # a line "rate: ..." inside a description stays in it
        max_records=MAX_EXTRACT_ROWS,
    )


def _on_document_pages(record: ExtractedRecord, part: PdfPart, title: str) -> ExtractedRecord:
    """The record with its citations moved from the part's pages to the document's pages."""
    offset = part.first_page - 1
    return ExtractedRecord(
        record.fields,
        [
            Citation(c.document_id, title, c.start_page + offset, c.end_page + offset, c.cited_text)
            for c in record.citations
        ],
    )


async def _read_parts(
    backend: ModelBackend, loaded: _PdfInput, parts: list[PdfPart]
) -> list[ExtractResult]:
    """One extraction per part, at most ``_PARALLEL_CALLS`` at a time, in part order. The first
    part that fails (or raises) cancels the parts still waiting or being read: the answer is
    then that one failed result alone (or the exception)."""
    gate = asyncio.Semaphore(_PARALLEL_CALLS)

    async def read(part: PdfPart) -> ExtractResult:
        async with gate:
            result: ExtractResult = await _call(backend.extract(pdf_extract_request(loaded, part)))
            return result

    tasks = [asyncio.ensure_future(read(p)) for p in parts]
    try:
        for next_done in asyncio.as_completed(tasks):
            result = await next_done
            if result.status != "done":
                return [result]
        return [t.result() for t in tasks]
    finally:
        for t in tasks:
            if not t.done():
                t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def _cell(value: str | None, limit: int = _MAX_CELL) -> str | None:
    """A value as read, trimmed; empty is None. Nothing else is changed: "-", "Included" and
    numbers with separators stay as written, as a spreadsheet cell would."""
    if value is None or not value.strip():
        return None
    return value.strip()[:limit]


def draft_row(record: ExtractedRecord) -> dict[str, Any] | None:
    """A cited record as a draft row (text values as read, its first cited page and quote), or
    None without a description."""
    f = record.fields
    description = _cell(f.get("description"), _MAX_DESCRIPTION)
    if description is None:
        return None
    first = min(record.citations, key=lambda c: (c.start_page, c.end_page))
    return {
        "id": str(uuid.uuid4()),
        "ref": _cell(f.get("ref")),
        "description": description,
        "unit": _cell(f.get("unit")),
        "qty": _cell(f.get("qty")),
        "rate": _cell(f.get("rate")),
        "amount": _cell(f.get("amount")),
        "document_id": str(first.document_id),
        "page": first.start_page,
        "cited_text": first.cited_text.strip()[:_MAX_QUOTE],
    }


async def _extract_pdf(job: ClaimedJob, ctx: "WorkerContext") -> None:
    loaded = await _load_pdf(job)
    if loaded is None:
        return
    (pdf,) = await _pdfs(ctx, [loaded.document.storage_key])
    try:
        parts = await asyncio.to_thread(split_pages, pdf)
    except Exception as exc:  # untrusted input; the message may quote it
        raise AnalysisError("document_unreadable") from exc
    backend: ModelBackend = await ctx.backends.for_tenant(job.tenant_id)
    results = await _while_held(job, _read_parts(backend, loaded, parts))
    if any(r.status == "done" and r.verification == "quotes" for r in results) and (
        await _lacks_text([pdf])
    ):
        results = [_no_text_layer(results[0])]
    async with tenant_session(job.tenant_id) as session:
        run = await _finish(job, session)
        if run is None:
            return
        run.model, run.provider = results[0].model, None
        # Any part that failed fails the run: a draft missing some pages is never kept.
        failed = next((r for r in results if r.status != "done"), None)
        if failed is not None:
            _fail_now(run, _failure_code(failed))
            logger.info("PDF extraction %s failed: %s", run.id, run.error_code)
            return
        rows: list[dict[str, Any]] = []
        uncited = invalid = 0
        for part, result in zip(parts, results, strict=True):
            for record in result.records:
                cited = _cited(record, {loaded.document.document_id})
                if cited is None:
                    uncited += 1
                    continue
                row = draft_row(_on_document_pages(cited, part, loaded.document.title))
                if row is None:
                    invalid += 1
                else:
                    rows.append(row)
        rows.sort(key=lambda r: int(r["page"]))  # stable: the rows of a page keep their order
        run.provider = results[0].provider
        uncited += sum(r.uncited_count for r in results)
        run.uncited_count, run.invalid_count = uncited, invalid
        open_draft = (
            await session.execute(
                select(BidExtractionDraft.id).where(
                    BidExtractionDraft.bidder_id == loaded.bidder_id,
                    BidExtractionDraft.status == "draft",
                )
            )
        ).first()
        if not rows or open_draft is not None:
            _fail_now(run, "no_rows" if not rows else "draft_open")
            logger.info("PDF extraction %s failed: %s", run.id, run.error_code)
            return
        draft = BidExtractionDraft(
            id=uuid.uuid4(),
            tenant_id=run.tenant_id,
            tender_id=loaded.tender_id,
            bidder_id=loaded.bidder_id,
            run_id=run.id,
            document_id=loaded.document.document_id,
            status="draft",
            rows=rows,
        )
        session.add(draft)
        run.status, run.error_code, run.finished_at = "done", None, datetime.now(UTC)
        await session.flush()
        await record_event(
            session,
            _worker(job.tenant_id),
            "tender.bid_pdf_extracted",
            "bidder",
            str(loaded.bidder_id),
            data={
                "run_id": str(run.id),
                "draft_id": str(draft.id),
                "document_id": str(loaded.document.document_id),
                "rows": len(rows),
                "parts": len(parts),
                "uncited_count": run.uncited_count,
                "invalid_count": invalid,
            },
        )
        logger.info(
            "PDF extraction %s: %d rows, %d uncited, %d invalid",
            run.id,
            len(rows),
            run.uncited_count,
            invalid,
        )


async def bid_pdf_extract(job: ClaimedJob, ctx: "WorkerContext") -> None:
    """Worker handler for ``bid_pdf_extract`` jobs (``job.ref_id`` is the run id)."""
    await run_ai_job(job, lambda: _unless_reclaimed(job, _extract_pdf(job, ctx)), mark_failed)


# --- failures -------------------------------------------------------------------------------


async def mark_failed(job: ClaimedJob, code: str) -> None:
    """Mark the job's run failed (the final attempt, a ``JobEndedError`` such as
    ``verify_failed``, or a skipped job: the licence reason). Under the same job-row lock as
    ``_finish``: an attempt that no longer holds its job (its lease was lost and another attempt
    runs the run) changes nothing, so it cannot fail the run the newer attempt is working on."""
    async with tenant_session(job.tenant_id) as session:
        held = (await session.execute(_HELD, {"id": job.id, "attempts": job.attempts})).first()
        if held is None:
            logger.warning(
                "Job %s attempt %d no longer holds its job; run %s not marked failed",
                job.id,
                job.attempts,
                job.ref_id,
            )
            return
        run = (
            await session.execute(
                select(TenderAiRun).where(TenderAiRun.id == job.ref_id).with_for_update()
            )
        ).scalar_one_or_none()
        if run is not None and run.status in RUNNING:
            _fail_now(run, code)
