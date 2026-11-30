"""Wipe one company's data: every row of its tenant and every object it stored.

``wipe_tenant`` finds the tables from the catalogue (every base table of the ``public`` schema
with a ``tenant_id`` column) and deletes the tenant's rows children first, in the order of the
foreign keys among them (a table's own self-reference is ignored: its rows go in one statement),
in one transaction with every deferrable constraint deferred. A deferrable key is left out of the
order (it is checked at commit, when both tables are empty): that is how two tables may refer to
each other, as ``tenders`` and ``bidders`` do (migration 0034). It keeps:

- the ``tenants`` row itself, so the tenant id stays valid (``reset`` seeds into it again, and
  the Keycloak users carry it; ruling F13). Deleting the company is ``company wipe`` (Task 6);
- the platform tables: ``ai_usage`` keeps the month's spend, so a wipe can never reset it and
  get round the spend cap; ``platform_events`` has no tenant column (ruling F25).

Jobs still queued or running refuse the wipe unless ``force``: a worker could otherwise write
rows of the wiped company back. The tenant's jobs are locked for the transaction (the worker
claims with ``skip locked``), so none starts while the wipe runs; with ``force`` they are deleted
with the rest. A job already running is not stopped: its worker finishes the step it is in, and
whatever it then writes refers to deleted rows and most likely fails; run ``reset`` again if it
left anything.

Objects go after the commit, under ``{tenant_id}/`` (documents, PMO files) and
``tenants/{tenant_id}/`` (the letterhead). It never touches Keycloak, and it does not write the
platform log: its callers record the wipe there with ``WipeReport.summary()``.
"""

import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.documents.storage import ObjectStore

# Platform tables that carry a tenant id but outlive a wipe.
KEPT_TABLES: frozenset[str] = frozenset({"ai_usage"})
IN_FLIGHT = ("queued", "running")


@dataclass(frozen=True)
class WipeReport:
    tables: dict[str, int] = field(default_factory=dict)  # rows deleted per table
    objects: int = 0

    def summary(self) -> dict[str, Any]:
        """The counts for the platform log: rows in all, rows per table (non-zero only), files."""
        return {
            "rows": sum(self.tables.values()),
            "tables": {name: n for name, n in sorted(self.tables.items()) if n},
            "objects": self.objects,
        }


class WipeRefused(Exception):
    """The tenant still has jobs queued or running; wipe with ``force`` to cancel them."""

    def __init__(self, in_flight: int) -> None:
        super().__init__(f"{in_flight} job(s) still queued or running")
        self.in_flight = in_flight


def object_prefixes(tenant_id: uuid.UUID) -> tuple[str, ...]:
    """Where a tenant's objects live: its documents and PMO files, and its letterhead."""
    return (f"{tenant_id}/", f"tenants/{tenant_id}/")


async def tenant_tables(conn: AsyncConnection) -> list[str]:
    """The tables to wipe, children first by foreign key (ties by name, so the order is fixed)."""
    found = await conn.execute(
        text(
            "select c.table_name from information_schema.columns c "
            "join information_schema.tables t using (table_schema, table_name) "
            "where c.table_schema = 'public' and c.column_name = 'tenant_id' "
            "and t.table_type = 'BASE TABLE'"
        )
    )
    tables = {name for (name,) in found} - KEPT_TABLES
    edges = await conn.execute(
        text(
            "select distinct conrelid::regclass::text as child, "
            "confrelid::regclass::text as parent from pg_constraint "
            "where contype = 'f' and connamespace = 'public'::regnamespace "
            "and not condeferrable"
        )
    )
    return delete_order(tables, [(e.child, e.parent) for e in edges])


def delete_order(tables: set[str], edges: list[tuple[str, str]]) -> list[str]:
    """``tables`` with every referencing (child) table before the tables it references.

    Edges to or from other tables and self-references are ignored. ``tenant_tables`` passes no
    deferrable key (such keys are checked at commit), so the tables that refer to each other
    through one (``tenders`` and ``bidders``) form no cycle here. Any other cycle raises
    ``ValueError``: it would need a deferrable key.
    """
    children: dict[str, set[str]] = defaultdict(set)  # parent -> its child tables
    waiting: dict[str, int] = dict.fromkeys(tables, 0)  # child tables not yet placed
    for child, parent in set(edges):
        if child == parent or child not in tables or parent not in tables:
            continue
        children[parent].add(child)
    for parent, kids in children.items():
        waiting[parent] = len(kids)
    parents_of: dict[str, set[str]] = defaultdict(set)
    for parent, kids in children.items():
        for kid in kids:
            parents_of[kid].add(parent)
    order: list[str] = []
    ready = sorted(t for t, n in waiting.items() if n == 0)
    while ready:
        table = ready.pop(0)
        order.append(table)
        for parent in sorted(parents_of[table]):
            waiting[parent] -= 1
            if waiting[parent] == 0:
                ready.append(parent)
        ready.sort()
    if len(order) != len(tables):
        raise ValueError(f"foreign key cycle among {sorted(set(tables) - set(order))}")
    return order


async def wipe_tenant(
    owner_engine: AsyncEngine, store: ObjectStore, tenant_id: uuid.UUID, *, force: bool = False
) -> WipeReport:
    """Delete every row and object of ``tenant_id`` (see the module docstring).

    Runs as the table owner (row-level security does not apply, so every statement names the
    tenant). Raises ``WipeRefused`` when jobs are in flight and ``force`` is not set.
    """
    params = {"t": tenant_id}
    counts: dict[str, int] = {}
    async with owner_engine.begin() as conn:
        await conn.execute(text("set constraints all deferred"))
        # Tenant tables force row-level security, which binds a non-superuser owner too: scope
        # the transaction to the tenant, so the deletes match its rows under either kind of role.
        await conn.execute(
            text("select set_config('app.tenant_id', :t, true)"), {"t": str(tenant_id)}
        )
        statuses = await conn.execute(
            text("select status from jobs where tenant_id = :t for update"), params
        )
        in_flight = sum(1 for (status,) in statuses if status in IN_FLIGHT)
        if in_flight and not force:
            raise WipeRefused(in_flight)
        for table in await tenant_tables(conn):
            result = await conn.execute(
                text(f'delete from "{table}" where tenant_id = :t'),  # names from the catalogue
                params,
            )
            counts[table] = int(result.rowcount)
    objects = 0
    for prefix in object_prefixes(tenant_id):
        for key in await store.keys(prefix):
            await store.delete(key)
            objects += 1
    return WipeReport(tables=counts, objects=objects)
