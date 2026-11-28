"""Shared by the portfolio table's statement-count guard and its speed check: seeding a company
with projects that have every block, and counting the SQL statements one request runs."""

import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from typing import Any

import httpx
from sqlalchemy import event
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import get_engine
from tests.overview.seeding import seed_project

TABLE = "/overview/portfolio/table"
# What one request costs whatever the number of projects (licence, settings, today, the
# per-company reads).
STATEMENTS_FIXED = 30


async def seed_projects(
    client: httpx.AsyncClient,
    owner: AsyncEngine,
    tenant: uuid.UUID,
    headers: dict[str, str],
    numbers: range,
    today: date | None = None,
) -> date:
    """Projects ``P-<n>`` for each n of ``numbers``, each with every block, dated on the
    company's day: ``today``, or (none given) read from the first project's overview. Returns
    that day, for the next call."""
    for n in numbers:
        project = await seed_project(owner, tenant, f"P-{n:02d}", today or date.today())
        if today is None:
            overview = await client.get(f"/projects/{project}/overview", headers=headers)
            today = date.fromisoformat(overview.json()["as_of"])
    assert today is not None
    return today


@contextmanager
def statements() -> Iterator[list[str]]:
    """The SQL statements the application's engine runs inside the block."""
    engine = get_engine()
    seen: list[str] = []

    def before(conn: Connection, cursor: Any, statement: str, *args: Any) -> None:
        seen.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", before)
    try:
        yield seen
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", before)


async def get_table(client: httpx.AsyncClient, headers: dict[str, str]) -> tuple[float, list[Any]]:
    """One request of the table: its time in seconds and its rows."""
    started = time.perf_counter()
    response = await client.get(TABLE, headers=headers)
    elapsed = time.perf_counter() - started
    assert response.status_code == 200, response.text
    rows: list[Any] = response.json()
    return elapsed, rows


async def statements_per_request(client: httpx.AsyncClient, headers: dict[str, str]) -> int:
    """The statements one table request runs, after a warming request."""
    await get_table(client, headers)
    with statements() as seen:
        await get_table(client, headers)
    return len(seen)
