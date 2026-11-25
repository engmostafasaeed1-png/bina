"""A 100 MB P6 file through upload and the worker (slow: run with -m slow).

The import job runs on its own, so its memory is the importer's; the link proposal job it queues
is run afterwards and only reported.

The million-line ERP file is ``tests/pmo/test_cost_big.py``. Both finish well inside the 15-minute
job lease; ``backend/evals/README.md`` records the timings.
"""

import gc
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest

from app.worker import queue
from app.worker.handlers import HANDLERS, WorkerContext
from evals.pmo.synth import write_xer_of_size
from tests.pmo.conftest import bearer, drain_jobs, seed_project
from tests.pmo.test_cost_big import LEASE_SECONDS

pytestmark = pytest.mark.slow

XER_BYTES = 100 * 1024 * 1024
MAX_RSS_GROWTH = 300 * 1024 * 1024
MAX_SECONDS = 10 * 60  # the plan's limit; the lease is 15 minutes
PROC_STATUS = Path("/proc/self/status")


def rss_bytes() -> int:
    """Resident memory of this process now (Linux)."""
    for line in PROC_STATUS.read_text().splitlines():
        if line.startswith("VmRSS:"):
            return int(line.split()[1]) * 1024
    raise AssertionError("no VmRSS in /proc/self/status")


class PeakRss:
    """The highest resident memory seen from a sampling thread, which keeps sampling while the
    event loop is busy in a long parse."""

    def __init__(self, every: float = 0.1) -> None:
        self.peak = rss_bytes()
        self._every = every
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._sample, daemon=True)

    def _sample(self) -> None:
        while not self._stop.wait(self._every):
            self.peak = max(self.peak, rss_bytes())

    def __enter__(self) -> "PeakRss":
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._stop.set()
        self._thread.join()
        self.peak = max(self.peak, rss_bytes())


@pytest.mark.skipif(not PROC_STATUS.exists(), reason="reads /proc for resident memory")
async def test_100mb_xer_imports_within_lease_and_flat_memory(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    path = write_xer_of_size(tmp_path / "big.xer", XER_BYTES)
    assert path.stat().st_size >= XER_BYTES

    beats: list[float] = []
    real_heartbeat: Callable[[queue.ClaimedJob], object] = queue.heartbeat

    async def counting_heartbeat(job: queue.ClaimedJob) -> bool:
        beats.append(time.monotonic())
        return bool(await real_heartbeat(job))  # type: ignore[misc]

    monkeypatch.setattr(queue, "heartbeat", counting_heartbeat)

    started = time.monotonic()
    before_upload = rss_bytes()
    with PeakRss() as upload_memory, path.open("rb") as handle:
        # the file is streamed from disk: the test must not hold 100 MB itself
        response = await client.post(
            f"/projects/{project}/pmo/imports",
            headers=bearer(tenant, "contracts_manager"),
            data={"source_kind": "p6_xer"},
            files={"file": (path.name, handle, "application/octet-stream")},
        )
    assert response.status_code == 202, response.text
    uploaded = time.monotonic()
    gc.collect()
    before_import = rss_bytes()
    job = await queue.claim(["pmo_import"])
    assert job is not None
    with PeakRss() as import_memory:
        await HANDLERS["pmo_import"](job, worker_ctx)
    await queue.complete(job)
    finished = time.monotonic()
    # the link proposal job the import queued: reported, not limited (it reads every activity)
    gc.collect()
    before_proposals = rss_bytes()
    with PeakRss() as proposal_memory:
        await drain_jobs(worker_ctx)
    proposals = time.monotonic()

    shown = await client.get(
        f"/pmo/imports/{response.json()['import_id']}", headers=bearer(tenant, "viewer")
    )
    body = shown.json()
    growth = import_memory.peak - before_import
    print(
        f"\n100 MB XER ({path.stat().st_size / 1024**2:.0f} MB, "
        f"{body['report']['counts']['imported']} activities): upload {uploaded - started:.0f}s, "
        f"import {finished - uploaded:.0f}s, heartbeats {len(beats)}, "
        f"peak RSS growth: upload {(upload_memory.peak - before_upload) / 1024**2:.0f} MB, "
        f"import {growth / 1024**2:.0f} MB; link proposals {proposals - finished:.0f}s, "
        f"{(proposal_memory.peak - before_proposals) / 1024**2:.0f} MB"
    )

    assert body["status"] == "done", body
    assert body["report"]["counts"]["imported"] > 100_000
    assert len(beats) >= 1
    assert growth < MAX_RSS_GROWTH
    assert finished - started < MAX_SECONDS < LEASE_SECONDS
