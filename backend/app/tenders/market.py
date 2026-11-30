"""Market signals from the web (company level, spec 2 item 6 and 5.4): current Saudi prices of
the main materials, each with its source.

- ``POST /rate-library/market-signals/refresh`` (an editor), body ``{tender_id?}``, queues a
  ``market_signal_runs`` row and its ``market_signals`` job (202). The materials come from that
  tender's BOQ (sections and descriptions matched against ``MATERIALS``' keywords, English and
  Arabic; at most ``MAX_MATERIALS``), else the default list. Only one run per company at a time
  (409 ``run_in_progress``). A decided tender may still be named: nothing on it changes.
- ``GET /rate-library/market-signals`` (every reader) returns the latest run and the signals of
  the latest run that finished (newest first), each labelled a web source.
- The job follows the three-phase lease of ``app.tenders.ai_jobs``: load in one short
  transaction (the run becomes ``running``), ``research`` with no connection held
  (``_while_held``), store in a new transaction once the attempt still holds its job. A record
  without an http(s) citation is dropped and counted (``uncited_count``, with those the backend
  dropped); one without a material or a price is counted invalid. A provider that cannot search
  the web (OpenAI-compatible) fails the run ``not_supported``.

Signals are shown on the rate library and in the facts sheet (``app.tenders.facts``), labelled
web source. They are never a benchmark: ``app.tenders.library.benchmark_for`` reads
``rate_library_items`` only, and nothing here writes there.
"""

import logging
import re
import unicodedata
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.types import ModelBackend, ResearchRequest, ResearchResult
from app.audit import record_event
from app.db import tenant_session
from app.licensing.enforce import module_guard
from app.tenders import estimate
from app.tenders.ai_jobs import (
    _HELD,
    RUNNING,
    _blank,
    _call,
    _unless_reclaimed,
    _while_held,
    _worker,
)
from app.tenders.api import MODULE, Editors, Readers, TenderError, _tender_or_404
from app.tenders.estimate import EstimateView
from app.tenders.models import BoqItem, MarketSignal, MarketSignalRun
from app.tenders.prompts import (
    MARKET_SIGNALS_TASK,
    market_signals_instructions,
    market_signals_question,
)
from app.worker.ai_jobs import run_ai_job, shown_status
from app.worker.queue import ClaimedJob, enqueue

if TYPE_CHECKING:  # app.worker.handlers imports this module to register the handler
    from app.worker.handlers import WorkerContext

__all__ = [
    "DEFAULT_MATERIALS",
    "MATERIALS",
    "MAX_MATERIALS",
    "mark_market_run_failed",
    "market_signals",
    "materials_for",
    "router",
]

logger = logging.getLogger(__name__)

MAX_MATERIALS: Final = 8
MAX_SEARCHES: Final = 8
WEB_SOURCE: Final = "web source"

# Each material the research may ask about: its name in the question (a fixed name, never text
# from a document) and the keywords that find it in a BOQ section or description. English
# keywords match at the start of a word (so "cement" is not found in "reinforcement"); Arabic
# ones anywhere (a word may carry a prefix such as "ال"). Both sides are normalised first.
MATERIALS: Final[tuple[tuple[str, tuple[str, ...]], ...]] = (
    ("Ready-mix concrete", ("concrete", "ready-mix", "ready mix", "readymix", "خرسانة")),
    (
        "Reinforcement steel (rebar)",
        ("rebar", "reinforcement", "reinforcing", "حديد تسليح", "حديد التسليح"),
    ),
    ("Cement", ("cement", "أسمنت", "إسمنت")),
    ("Concrete blocks (blockwork)", ("blockwork", "block", "masonry", "بلوك")),
    ("Asphalt", ("asphalt", "bitumen", "أسفلت", "إسفلت")),
    ("Structural steel", ("structural steel", "steelwork", "steel structure", "حديد إنشائي")),
    ("Aggregate", ("aggregate", "gravel", "ركام", "بحص")),
)
DEFAULT_MATERIALS: Final[tuple[str, ...]] = tuple(name for name, _ in MATERIALS)[:MAX_MATERIALS]

_ARABIC: Final = re.compile(f"[{chr(0x0600)}-{chr(0x06FF)}]")  # the Arabic block
_ALEF: Final = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ة": "ه", "ى": "ي", "ـ": None})
_MAX_MATERIAL: Final = 200
_MAX_PRICE: Final = 500
_MAX_TITLE: Final = 300
_MAX_CITED: Final = 1000


def _normal(value: str) -> str:
    """Lower case, Arabic diacritics and tatweel removed, alef/teh marbuta/yeh forms folded."""
    value = unicodedata.normalize("NFKC", value).lower()
    value = "".join(c for c in value if unicodedata.category(c) != "Mn")
    return " ".join(value.translate(_ALEF).split())


def _pattern(keyword: str) -> re.Pattern[str]:
    word = re.escape(_normal(keyword))
    return re.compile(word if _ARABIC.search(keyword) else rf"(?<![a-z]){word}")


_PATTERNS: Final = tuple((name, tuple(_pattern(k) for k in keys)) for name, keys in MATERIALS)


def materials_for(texts: Iterable[str | None]) -> list[str]:
    """The materials the texts (BOQ sections and descriptions) mention, in ``MATERIALS`` order,
    at most ``MAX_MATERIALS``; the default list when none is mentioned."""
    found: set[str] = set()
    for value in texts:
        if not value:
            continue
        normal = _normal(value)
        for name, patterns in _PATTERNS:
            if name not in found and any(p.search(normal) for p in patterns):
                found.add(name)
        if len(found) == len(_PATTERNS):
            break
    named = [name for name, _ in MATERIALS if name in found][:MAX_MATERIALS]
    return named or list(DEFAULT_MATERIALS)


def market_request(materials: Sequence[str]) -> ResearchRequest:
    return ResearchRequest(
        task=MARKET_SIGNALS_TASK,
        question=market_signals_question(materials),
        instructions=market_signals_instructions(),
        max_searches=MAX_SEARCHES,
    )


# --- the job --------------------------------------------------------------------------------


async def _run(session: AsyncSession, run_id: uuid.UUID) -> MarketSignalRun | None:
    return (
        await session.execute(
            select(MarketSignalRun).where(MarketSignalRun.id == run_id).with_for_update()
        )
    ).scalar_one_or_none()


def _fail_now(run: MarketSignalRun, code: str) -> None:
    run.status, run.error_code, run.finished_at = "failed", code, datetime.now(UTC)


def _failure_code(result: ResearchResult) -> str:
    return "refused" if result.status == "refused" else result.error_code or "ai_unavailable"


async def _load(job: ClaimedJob) -> list[str] | None:
    """Lock the run and mark it running; its materials, or None when it is gone or finished."""
    async with tenant_session(job.tenant_id) as session:
        run = await _run(session, job.ref_id)
        if run is None or run.status not in RUNNING:
            logger.warning("Market run %s of job %s is gone or finished", job.ref_id, job.id)
            return None
        run.status, run.error_code = "running", None
        return list(run.materials) or list(DEFAULT_MATERIALS)


@dataclass
class _Signal:
    material: str
    price_text: str
    url: str
    title: str | None
    cited_text: str | None


@dataclass
class _Found:
    signals: list[_Signal] = field(default_factory=list)
    uncited: int = 0
    invalid: int = 0


def _cut(value: str | None, limit: int) -> str | None:
    value = _blank(value)
    return None if value is None else value[:limit]


def _web_url(url: str) -> bool:
    return url.strip().lower().startswith(("https://", "http://"))


def sort_signals(result: ResearchResult) -> _Found:
    """The signals to store: each record's first http(s) citation is its source. A record with
    no such citation is uncited; one without a material or a price is invalid. A repeat of the
    same material, price and address is kept once."""
    found = _Found()
    seen: set[tuple[str, str, str]] = set()
    for record in result.records:
        citation = next((c for c in record.citations if _web_url(c.url)), None)
        if citation is None:
            found.uncited += 1
            continue
        material = _blank(record.fields.get("material"))
        price = _blank(record.fields.get("price_text"))
        if material is None or price is None:
            found.invalid += 1
            continue
        signal = _Signal(
            material=material[:_MAX_MATERIAL],
            price_text=price[:_MAX_PRICE],
            url=citation.url.strip(),
            title=_cut(citation.title, _MAX_TITLE),
            cited_text=_cut(citation.cited_text, _MAX_CITED),
        )
        key = (signal.material, signal.price_text, signal.url)
        if key not in seen:
            seen.add(key)
            found.signals.append(signal)
    return found


async def _refresh(job: ClaimedJob, ctx: "WorkerContext") -> None:
    materials = await _load(job)
    if materials is None:
        return
    backend: ModelBackend = await ctx.backends.for_tenant(job.tenant_id)
    result: ResearchResult = await _while_held(
        job, _call(backend.research(market_request(materials)))
    )
    async with tenant_session(job.tenant_id) as session:
        held = (await session.execute(_HELD, {"id": job.id, "attempts": job.attempts})).first()
        if held is None:
            logger.warning("Job %s attempt %d no longer holds its job", job.id, job.attempts)
            return
        run = await _run(session, job.ref_id)
        if run is None:
            return
        run.model, run.provider = result.model, result.provider
        if result.status != "done":
            _fail_now(run, _failure_code(result))
            logger.info("Market run %s failed: %s", run.id, run.error_code)
            return
        found = sort_signals(result)
        now = datetime.now(UTC)
        session.add_all(
            MarketSignal(
                tenant_id=run.tenant_id,
                run_id=run.id,
                material=s.material,
                price_text=s.price_text,
                url=s.url,
                title=s.title,
                cited_text=s.cited_text,
                retrieved_at=now,
            )
            for s in found.signals
        )
        run.status, run.error_code, run.finished_at = "done", None, now
        run.uncited_count = result.uncited_count + found.uncited
        run.invalid_count = found.invalid
        await record_event(
            session,
            _worker(job.tenant_id),
            "tender.market_signals_found",
            "market_signal_run",
            str(run.id),
            data={
                "signals": len(found.signals),
                "uncited_count": run.uncited_count,
                "invalid_count": run.invalid_count,
            },
        )
        logger.info(
            "Market run %s: %d signals, %d uncited, %d invalid",
            run.id,
            len(found.signals),
            run.uncited_count,
            run.invalid_count,
        )


async def market_signals(job: ClaimedJob, ctx: "WorkerContext") -> None:
    """Worker handler for ``market_signals`` jobs (``job.ref_id`` is the run id)."""
    await run_ai_job(
        job, lambda: _unless_reclaimed(job, _refresh(job, ctx)), mark_market_run_failed
    )


async def mark_market_run_failed(job: ClaimedJob, code: str) -> None:
    """Mark the job's run failed, with its finish time, in one transaction (the final attempt,
    or a skipped job: the licence reason). A finished run is never overwritten."""
    async with tenant_session(job.tenant_id) as session:
        await session.execute(
            update(MarketSignalRun)
            .where(MarketSignalRun.id == job.ref_id, MarketSignalRun.status.in_(RUNNING))
            .values(status="failed", error_code=code, finished_at=datetime.now(UTC))
        )


# --- the API --------------------------------------------------------------------------------

router = APIRouter(tags=["tenders"], dependencies=[Depends(module_guard(MODULE))])


class RefreshBody(BaseModel):
    tender_id: uuid.UUID | None = None


class MarketRunView(BaseModel):
    id: uuid.UUID
    status: str
    error_code: str | None
    materials: list[str]
    model: str | None
    provider: str | None
    uncited_count: int
    invalid_count: int
    requested_by: str
    created_at: datetime
    finished_at: datetime | None


class MarketSignalView(BaseModel):
    id: uuid.UUID
    material: str
    price_text: str
    url: str
    title: str | None
    cited_text: str | None
    retrieved_at: datetime
    run_id: uuid.UUID
    source: str = WEB_SOURCE  # always a web source: never a benchmark


class MarketSignalsView(BaseModel):
    signals: list[MarketSignalView]
    run: MarketRunView | None


async def _run_view(session: AsyncSession, run: MarketSignalRun) -> MarketRunView:
    status, code = await shown_status(
        session, "market_signals", run.id, run.status, run.error_code, RUNNING
    )
    return MarketRunView(
        id=run.id,
        status=status,
        error_code=code,
        materials=list(run.materials),
        model=run.model,
        provider=run.provider,
        uncited_count=run.uncited_count,
        invalid_count=run.invalid_count,
        requested_by=run.requested_by,
        created_at=run.created_at,
        finished_at=run.finished_at,
    )


async def _latest(session: AsyncSession, *, done: bool = False) -> MarketSignalRun | None:
    statement = select(MarketSignalRun)
    if done:
        statement = statement.where(MarketSignalRun.status == "done")
    return (
        await session.execute(
            statement.order_by(MarketSignalRun.created_at.desc(), MarketSignalRun.id.desc()).limit(
                1
            )
        )
    ).scalar_one_or_none()


@router.get("/rate-library/market-signals/estimate")
async def market_signals_estimate(user: Readers) -> EstimateView:
    """What "Refresh from web" would cost, labelled "estimate" (``app.tenders.estimate``); the
    same for every tender, so none is named."""
    async with tenant_session(user.tenant_id) as session:
        return await estimate.market_estimate(session, user.tenant_id)


# One refresh at a time per company: requests take this lock, then look at the latest run.
_LOCK: Final = text("select pg_advisory_xact_lock(hashtextextended(:k, 0))")


@router.post("/rate-library/market-signals/refresh", status_code=202)
async def refresh_market_signals(user: Editors, body: RefreshBody | None = None) -> MarketRunView:
    """Queue a web research run for current Saudi material prices (from the tender's BOQ when
    one is named, else the default materials). 409 ``run_in_progress`` while one is running."""
    tender_id = None if body is None else body.tender_id
    async with tenant_session(user.tenant_id) as session:
        await session.execute(_LOCK, {"k": f"market_signals:{user.tenant_id}"})
        texts: list[str | None] = []
        if tender_id is not None:
            await _tender_or_404(session, tender_id)
            for row in await session.execute(
                select(BoqItem.section, BoqItem.description)
                .where(BoqItem.tender_id == tender_id)
                .order_by(BoqItem.seq)
            ):
                texts.extend((row.section, row.description))
        previous = await _latest(session)
        if previous is not None and (await _run_view(session, previous)).status in RUNNING:
            raise TenderError("run_in_progress")
        run = MarketSignalRun(
            id=uuid.uuid4(),
            tenant_id=user.tenant_id,
            status="queued",
            requested_by=user.user_id,
            materials=materials_for(texts),
        )
        session.add(run)
        await session.flush()
        await enqueue(session, user.tenant_id, "market_signals", run.id)
        await record_event(
            session,
            user,
            "tender.market_signals_requested",
            "market_signal_run",
            str(run.id),
            data={
                "tender_id": None if tender_id is None else str(tender_id),
                "materials": run.materials,
            },
        )
        await session.refresh(run)
        return await _run_view(session, run)


@router.get("/rate-library/market-signals")
async def list_market_signals(user: Readers) -> MarketSignalsView:
    """The latest run, and the signals of the latest run that finished (newest first)."""
    async with tenant_session(user.tenant_id) as session:
        latest = await _latest(session)
        found = await _latest(session, done=True)
        signals: Iterable[MarketSignal] = (
            []
            if found is None
            else (
                await session.execute(
                    select(MarketSignal)
                    .where(MarketSignal.run_id == found.id)
                    .order_by(
                        MarketSignal.retrieved_at.desc(),
                        MarketSignal.created_at.desc(),
                        MarketSignal.id,
                    )
                )
            ).scalars()
        )
        return MarketSignalsView(
            signals=[
                MarketSignalView(
                    id=s.id,
                    material=s.material,
                    price_text=s.price_text,
                    url=s.url,
                    title=s.title,
                    cited_text=s.cited_text,
                    retrieved_at=s.retrieved_at,
                    run_id=s.run_id,
                )
                for s in signals
            ],
            run=None if latest is None else await _run_view(session, latest),
        )
