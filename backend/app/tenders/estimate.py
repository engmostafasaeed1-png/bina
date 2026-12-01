"""What a tender's AI buttons would cost (spec 2 item 8 and 5.6): an estimate, never a quote.

Input tokens: ``TOKENS_PER_PAGE`` for each page of the documents the job would send (a scan counts
the same; the page count is the one stored with the document), plus the facts sheet's characters
/ ``CHARS_PER_TOKEN``, plus ``PROMPT_OVERHEAD``. Output tokens: a fixed allowance per kind. A kind
with the checking pass (``CHECKED_KINDS``) makes a second call about as large as the first, so its
tokens and cost are doubled, as are those of a kind drafted in English and Arabic
(``TWO_LANGUAGE_KINDS``, two calls). The market kind adds ``MARKET_SEARCHES`` web searches at
``WEB_SEARCH_USD``. The price is the routed provider's model for the ``analysis`` job; the demo
company and the fake backend are free (0 USD); with AI off or no key there is no price, so
``usd`` and ``model`` are null with a ``reason`` code and nothing errors. The bid kinds are
estimated only for the bid asked for (``bid_id``).
"""

import math
import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Final

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.claude_backend import DEFAULT_MODEL
from app.ai.pricing import claude_default_prices, estimate_usd
from app.ai.router import read_route
from app.ai.unavailable import AI_OFF, AI_UNAVAILABLE, NO_AI_KEY, PROVIDER_OFF
from app.config import get_settings
from app.documents.models import Document
from app.platform.models import PlatformSettings
from app.tenders.deep_jobs import CONTRACT_ROLES, MAX_EXPLAIN_DOCUMENTS, MAX_QUESTION_DOCUMENTS
from app.tenders.facts import tender_facts
from app.tenders.models import Bid, BoqItem, TenderDocument

TOKENS_PER_PAGE: Final = 1_600
CHARS_PER_TOKEN: Final = Decimal("3.5")
PROMPT_OVERHEAD: Final = 3_000
MARKET_INPUT_TOKENS: Final = 4_000
MARKET_SEARCHES: Final = 8

# The tokens a kind may write (a fixed allowance; the model's own limit is the ceiling).
OUTPUT_TOKENS: Final[dict[str, int]] = {
    "tender_check": 6_000,
    "bid_analysis": 4_000,
    "bid_risk_check": 5_000,
    "outlier_explain": 3_000,
    "tender_question": 1_500,
    "bid_clarifications": 2_500,
    "tender_recommendation": 2_500,
    "market_signals": 3_000,
}
CHECKED_KINDS: Final = frozenset({"tender_check", "bid_analysis", "bid_risk_check"})
# one call in English, one in Arabic
TWO_LANGUAGE_KINDS: Final = frozenset({"bid_clarifications", "tender_recommendation"})
BID_KINDS: Final = ("bid_analysis", "bid_risk_check", "bid_clarifications")
TENDER_KINDS: Final = (
    "tender_check",
    "outlier_explain",
    "tender_question",
    "tender_recommendation",
    "market_signals",
)


@dataclass(frozen=True)
class Price:
    """The routed model and its prices (USD per million tokens), or why there is none."""

    model: str | None
    price_in: Decimal = Decimal(0)
    price_out: Decimal = Decimal(0)
    reason: str | None = None


class KindEstimate(BaseModel):
    input_tokens: int
    output_tokens: int
    usd: str | None
    model: str | None
    reason: str | None = None


class EstimateView(BaseModel):
    kinds: dict[str, KindEstimate]
    label: str = "estimate"


def text_tokens(chars: int) -> int:
    """Tokens for ``chars`` characters of text, rounded up."""
    return math.ceil(Decimal(chars) / CHARS_PER_TOKEN)


def kind_tokens(kind: str, *, pages: int, chars: int) -> tuple[int, int]:
    """(input, output) tokens for one kind, the checking pass included."""
    if kind == "market_signals":
        return MARKET_INPUT_TOKENS, OUTPUT_TOKENS[kind]
    tokens_in = pages * TOKENS_PER_PAGE + text_tokens(chars) + PROMPT_OVERHEAD
    tokens_out = OUTPUT_TOKENS[kind]
    if kind in CHECKED_KINDS or kind in TWO_LANGUAGE_KINDS:
        return tokens_in * 2, tokens_out * 2
    return tokens_in, tokens_out


def kind_estimate(kind: str, price: Price, *, pages: int, chars: int) -> KindEstimate:
    tokens_in, tokens_out = kind_tokens(kind, pages=pages, chars=chars)
    usd: str | None = None
    if price.model is not None:
        searches = MARKET_SEARCHES if kind == "market_signals" else 0
        free = price.price_in == 0 and price.price_out == 0
        cost = (
            Decimal(0)
            if free
            else estimate_usd(price.price_in, price.price_out, tokens_in, tokens_out, searches)
        )
        usd = format(cost.quantize(Decimal("0.0001")), "f")
    return KindEstimate(
        input_tokens=tokens_in,
        output_tokens=tokens_out,
        usd=usd,
        model=price.model,
        reason=price.reason,
    )


async def resolve_price(session: AsyncSession, tenant_id: uuid.UUID) -> Price:
    """The price of the model the ``analysis`` job would use for this company."""
    mode = get_settings().ai_backend
    if mode == "fake":
        return Price("fake")
    if mode == "claude":
        return Price(DEFAULT_MODEL, *claude_default_prices(DEFAULT_MODEL))
    platform = await session.get(PlatformSettings, 1)
    if platform is None or not platform.enabled:
        return Price(None, reason=AI_OFF)
    if platform.demo_tenant_id is not None and platform.demo_tenant_id == tenant_id:
        return Price("scripted-demo")
    route = await read_route(session, tenant_id, "analysis")
    if isinstance(route, str):
        return Price(None, reason=route)
    provider = route.providers[0]
    if not provider.enabled:
        return Price(None, reason=PROVIDER_OFF)
    if provider.kind == "claude" and provider.api_key_encrypted is None:
        return Price(None, reason=NO_AI_KEY)
    if not provider.model:
        return Price(None, reason=AI_UNAVAILABLE)
    return Price(provider.model, provider.price_in_usd, provider.price_out_usd)


async def _tender_pages(
    session: AsyncSession, tender_id: uuid.UUID, *conditions: object
) -> dict[uuid.UUID, int]:
    """Page count of each tender document matching ``conditions``, oldest attached first."""
    rows = await session.execute(
        select(Document.id, Document.page_count)
        .join(
            TenderDocument,
            (Document.tenant_id == TenderDocument.tenant_id)
            & (Document.id == TenderDocument.document_id),
        )
        .where(TenderDocument.tender_id == tender_id, *conditions)  # type: ignore[arg-type]
        .order_by(TenderDocument.created_at, TenderDocument.document_id)
    )
    return {r.id: r.page_count for r in rows}


async def _letter_pages(session: AsyncSession, letters: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    if not letters:
        return {}
    rows = await session.execute(
        select(Document.id, Document.page_count).where(Document.id.in_(letters))
    )
    return {r.id: r.page_count for r in rows}


def _total(*sets: dict[uuid.UUID, int], cap: int | None = None) -> int:
    """Pages of the documents of all ``sets``, each document once, at most ``cap`` documents."""
    merged: dict[uuid.UUID, int] = {}
    for found in sets:
        for document_id, pages in found.items():
            merged.setdefault(document_id, pages)
    counts = list(merged.values())
    return sum(counts if cap is None else counts[:cap])


def market_kind(price: Price) -> KindEstimate:
    """The web price refresh's estimate: it sends no document, so no tender is needed."""
    return kind_estimate("market_signals", price, pages=0, chars=0)


async def market_estimate(session: AsyncSession, tenant_id: uuid.UUID) -> EstimateView:
    """The estimate of the rate library's "Refresh from web" (``market_signals`` only)."""
    return EstimateView(
        kinds={"market_signals": market_kind(await resolve_price(session, tenant_id))}
    )


async def tender_estimate(
    session: AsyncSession, tenant_id: uuid.UUID, tender_id: uuid.UUID, bid_id: uuid.UUID | None
) -> EstimateView:
    """The estimate of every kind (the bid kinds only with ``bid_id``)."""
    price = await resolve_price(session, tenant_id)
    facts_chars = len(await tender_facts(session, tender_id, bid_id=bid_id))
    boq_chars = sum(
        len(
            f"{r.ref or ''} {r.section or ''} {r.description} {r.unit or ''} "
            f"{'' if r.quantity is None else format(r.quantity.normalize(), 'f')}"
        )
        for r in (
            await session.execute(select(BoqItem).where(BoqItem.tender_id == tender_id))
        ).scalars()
    )
    all_letters = list(
        (
            await session.execute(
                select(Bid.letter_document_id)
                .where(Bid.tender_id == tender_id, Bid.letter_document_id.is_not(None))
                .order_by(Bid.created_at, Bid.id)
            )
        ).scalars()
    )
    letter: uuid.UUID | None = None
    if bid_id is not None:
        letter = (
            await session.execute(select(Bid.letter_document_id).where(Bid.id == bid_id))
        ).scalar_one_or_none()
    mine = await _letter_pages(session, [] if letter is None else [letter])
    theirs = await _letter_pages(session, [d for d in all_letters if d is not None])

    everything = await _tender_pages(session, tender_id)
    contract = await _tender_pages(session, tender_id, TenderDocument.role.in_(CONTRACT_ROLES))
    for document_id in mine:  # the risk check never reads the letter twice
        contract.pop(document_id, None)
    spec = await _tender_pages(session, tender_id, TenderDocument.role == "specification")
    spec = spec or await _tender_pages(session, tender_id, TenderDocument.role == "contract")

    # (pages, characters of text sent besides the documents) of each kind
    inputs: dict[str, tuple[int, int]] = {
        "tender_check": (_total(everything), boq_chars),
        "outlier_explain": (_total(spec, theirs, cap=MAX_EXPLAIN_DOCUMENTS), facts_chars),
        "tender_question": (_total(everything, theirs, cap=MAX_QUESTION_DOCUMENTS), facts_chars),
        "tender_recommendation": (0, facts_chars),
        "market_signals": (0, 0),
        "bid_analysis": (_total(mine), boq_chars),
        "bid_risk_check": (_total(contract, mine), 0),
        "bid_clarifications": (_total(mine), facts_chars),
    }
    kinds = TENDER_KINDS + (BID_KINDS if bid_id is not None else ())
    return EstimateView(
        kinds={
            kind: kind_estimate(kind, price, pages=inputs[kind][0], chars=inputs[kind][1])
            for kind in kinds
        }
    )
