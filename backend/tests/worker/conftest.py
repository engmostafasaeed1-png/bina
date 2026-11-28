"""Fixtures for queue and worker tests.

The queue is global across tenants (the worker claims any tenant's job), so stray rows from
other tests would be claimed here: every test starts and ends with an empty ``jobs`` table.
This also clears jobs queued by hand on the local dev database, which is acceptable there.
"""

import uuid
from collections.abc import AsyncIterator

import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.documents.conftest import store

__all__ = ["job_tenants", "store"]


async def _clear_jobs(owner_engine: AsyncEngine) -> None:
    async with owner_engine.begin() as conn:
        await conn.execute(text("delete from jobs"))


@pytest_asyncio.fixture
async def job_tenants(
    owner_engine: AsyncEngine, app_engine_reset: None
) -> AsyncIterator[list[uuid.UUID]]:
    """Two fresh tenant ids and an empty job queue, emptied again afterwards."""
    await _clear_jobs(owner_engine)
    yield [uuid.uuid4(), uuid.uuid4()]
    await _clear_jobs(owner_engine)
