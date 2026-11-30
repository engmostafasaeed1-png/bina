"""Fixtures for tender analysis tests: real Postgres (migrated to head)."""

import uuid
from collections.abc import AsyncIterator

import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine


@pytest_asyncio.fixture
async def tender_tenants(
    owner_engine: AsyncEngine, app_engine_reset: None
) -> AsyncIterator[list[uuid.UUID]]:
    """Two fresh tenant ids; their rows go afterwards, so the shared dev DB stays usable.

    Projects go first and cascade to their tenders and everything under a tender (documents
    links, BOQ items, bidders, bids, rates, findings, match proposals). The rate library is
    company level, so it goes on its own after the BOQ items that point at it; documents last.
    """
    ids = [uuid.uuid4(), uuid.uuid4()]
    yield ids
    async with owner_engine.begin() as conn:
        for table in (
            "projects",
            "rate_library_items",
            "market_signal_runs",  # cascades to its signals
            "documents",
            "audit_events",
        ):
            await conn.execute(
                text(f"delete from {table} where tenant_id = any(:ids)"), {"ids": ids}
            )
