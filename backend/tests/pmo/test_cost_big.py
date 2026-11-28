"""A million keyed ERP lines through upload and the worker, twice (slow: run with -m slow)."""

import time
import uuid
from pathlib import Path

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from app.worker.handlers import WorkerContext
from tests.pmo.conftest import token, upload
from tests.pmo.test_cost_import import counts, project_for, run_erp_import
from tests.pmo.test_mail_import import rows

pytestmark = pytest.mark.slow

N_LINES = 1_000_000
LEASE_SECONDS = 15 * 60


def keyed_export(path: Path, *, changed: int | None = None) -> Path:
    """``N_LINES`` lines of ``generic_lines`` with ids, written row by row (never all in memory).
    Line ``changed`` gets another amount."""
    with path.open("w", encoding="utf-8", newline="") as out:
        out.write("Line ID,Project,Cost Element,Posting Date,Amount\n")
        for i in range(N_LINES):
            amount = "1.00" if i == changed else f"{i % 9973}.{i % 100:02d}"
            out.write(f"L{i:07d},P-1001,E-{i % 50:02d},2025-{i % 12 + 1:02d}-15,{amount}\n")
    return path


async def test_a_million_keyed_lines_load_and_reload_within_the_lease(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    owner_engine: AsyncEngine,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await project_for(tenant, "oracle_fusion")
    options = {"record_kind": "actual_cost"}

    started = time.monotonic()
    first = await run_erp_import(
        client,
        worker_ctx,
        tenant,
        project,
        keyed_export(tmp_path / "a.csv"),
        "generic_lines",
        **options,
    )
    first_seconds = time.monotonic() - started
    started = time.monotonic()
    second = await run_erp_import(
        client,
        worker_ctx,
        tenant,
        project,
        keyed_export(tmp_path / "b.csv", changed=7),
        "generic_lines",
        **options,
    )
    second_seconds = time.monotonic() - started
    print(f"\n1M keyed lines: first load {first_seconds:.0f}s, reload {second_seconds:.0f}s")

    assert first["status"] == "done", first
    assert counts(first)["imported"] == N_LINES
    assert second["status"] == "done", second
    assert (counts(second)["unchanged"], counts(second)["updated"]) == (N_LINES - 1, 1)
    assert max(first_seconds, second_seconds) < LEASE_SECONDS
    # the very same file again is refused, whatever its size (409 already_imported)
    again = await upload(
        client,
        token(tenant, "contracts_manager"),
        project,
        "erp",
        tmp_path / "a.csv",
        profile_key="generic_lines",
        record_kind=options["record_kind"],
    )
    assert again.status_code == 409, again.text
    assert again.json()["code"] == "already_imported"
    assert again.json()["existing_import_id"] == first["id"]
    current = await rows(
        owner_engine,
        "select count(*) as n from cost_lines where project_id = :p and superseded_at is null",
        p=project,
    )
    assert current[0].n == N_LINES
