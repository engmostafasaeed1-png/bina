"""The company rate library as a benchmark for BOQ items (ruling R1).

``benchmark_for`` finds each item's benchmark in three steps, stopping at the first that
finds any candidate:

1. the library item a person confirmed (``boq_items.library_item_id``);
2. an exact code match: ``rate_library_items.code == boq_items.ref``;
3. the same normalised description (``app.tenders.importing.normalise``) and unit.

Among candidates the newest ``as_of`` wins (an undated entry is the oldest), and ``history``
beats ``market`` on a tie. An ``ai_estimate`` is never a benchmark, at any step. When a
currency is given, only library rates in that currency count.

Task 4 adds market uploads, history from awards, and accepting match proposals on top of this.
"""

import uuid
from collections.abc import Sequence
from datetime import date
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.tenders.importing import normalise
from app.tenders.models import BoqItem, RateLibraryItem
from app.tenders.rules import Benchmark

__all__ = ["BENCHMARK_SOURCES", "Benchmark", "benchmark_for"]

BENCHMARK_SOURCES: Final = ("history", "market")
_SOURCE_RANK: Final = {"history": 1, "market": 0}


def _best(candidates: Sequence[RateLibraryItem]) -> RateLibraryItem | None:
    if not candidates:
        return None
    return max(
        candidates,
        key=lambda c: (
            c.as_of or date.min,
            _SOURCE_RANK.get(c.source, -1),
            c.created_at,
            str(c.id),
        ),
    )


def _benchmark(entry: RateLibraryItem | None) -> Benchmark | None:
    if entry is None:
        return None
    return Benchmark(
        rate=entry.rate, source=entry.source, as_of=entry.as_of, library_item_id=entry.id
    )


def _unit(value: str | None) -> str:
    return normalise(value) if value else ""


async def benchmark_for(
    session: AsyncSession, items: list[BoqItem], *, currency: str | None = None
) -> dict[uuid.UUID, Benchmark | None]:
    """Each item's benchmark (or None), by item id."""
    if not items:
        return {}
    statement = select(RateLibraryItem).where(RateLibraryItem.source.in_(BENCHMARK_SOURCES))
    if currency is not None:
        statement = statement.where(RateLibraryItem.currency == currency)

    confirmed_ids = {i.library_item_id for i in items if i.library_item_id is not None}
    confirmed: dict[uuid.UUID, RateLibraryItem] = {}
    if confirmed_ids:
        rows = await session.execute(statement.where(RateLibraryItem.id.in_(confirmed_ids)))
        confirmed = {entry.id: entry for entry in rows.scalars()}

    refs = {i.ref for i in items if i.ref}
    by_code: dict[str, list[RateLibraryItem]] = {}
    if refs:
        rows = await session.execute(statement.where(RateLibraryItem.code.in_(refs)))
        for entry in rows.scalars():
            if entry.code is not None:
                by_code.setdefault(entry.code, []).append(entry)

    by_description: dict[tuple[str, str], list[RateLibraryItem]] | None = None
    result: dict[uuid.UUID, Benchmark | None] = {}
    for item in items:
        if item.library_item_id is not None and item.library_item_id in confirmed:
            result[item.id] = _benchmark(confirmed[item.library_item_id])
            continue
        if item.ref and item.ref in by_code:
            result[item.id] = _benchmark(_best(by_code[item.ref]))
            continue
        if by_description is None:
            # Loaded once, and only when an item gets this far.
            by_description = {}
            for entry in (await session.execute(statement)).scalars():
                key = (normalise(entry.description), _unit(entry.unit))
                by_description.setdefault(key, []).append(entry)
        key = (normalise(item.description), _unit(item.unit))
        result[item.id] = _benchmark(_best(by_description.get(key, [])))
    return result
