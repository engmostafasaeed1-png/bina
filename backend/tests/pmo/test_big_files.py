"""A 100 MB P6 file through upload and the worker (slow: run with -m slow).

The 300 MB budget covers the whole worker drain: the import and the link proposal job it queues.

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
from sqlalchemy import text

from app.ai.fake_backend import FakeBackend
from app.ai.gateway import FixedBackends
from app.ai.types import MatchRequest, MatchResult
from app.db import tenant_session
from app.worker import queue
from app.worker.handlers import WorkerContext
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


CODE_MATCHES = 5_000  # activities B0000000.. that have an element of the same code
NAME_MATCHES = 50  # activities (from B0100000) that have an element with the same name only
N_ELEMENTS = 20_000
FILLER = "structural works level " + "x" * 60  # the name of every activity, before its number


class ForgetfulBackend(FakeBackend):
    """The fake model without its log of requests: over a hundred thousand match calls the log
    alone would be hundreds of megabytes, which is the test's memory, not the worker's."""

    async def match(self, req: MatchRequest) -> MatchResult:
        return MatchResult(status="done", pairs=[], model="fake", input_tokens=0, output_tokens=0)


async def seed_cost_elements(tenant: uuid.UUID, project: uuid.UUID) -> None:
    """20,000 cost elements, as a large ERP import leaves them: most unrelated to the schedule,
    5,000 with the code of an activity and 50 with the name of one."""
    rows = (
        [{"c": f"B{i:07d}", "n": f"Element {i} of the budget"} for i in range(CODE_MATCHES)]
        + [{"c": f"N{i}", "n": f"{FILLER} {100_000 + i}"} for i in range(NAME_MATCHES)]
        + [
            {"c": f"E{i:06d}", "n": f"Cost element {i}"}
            for i in range(N_ELEMENTS - CODE_MATCHES - NAME_MATCHES)
        ]
    )
    async with tenant_session(tenant) as session:
        await session.execute(
            text(
                "insert into cost_elements (tenant_id, project_id, erp_system, code, name) "
                "values (:t, :p, 'sap_s4hana', :c, :n)"
            ),
            [{"t": tenant, "p": project, **r} for r in rows],
        )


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

    worker_ctx.backends = FixedBackends(ForgetfulBackend())
    await seed_cost_elements(tenant, project)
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
    with PeakRss() as drain_memory:
        await drain_jobs(worker_ctx)  # the import and the link proposal job it queues
    finished = time.monotonic()

    shown = await client.get(
        f"/pmo/imports/{response.json()['import_id']}", headers=bearer(tenant, "viewer")
    )
    body = shown.json()
    growth = drain_memory.peak - before_import
    print(
        f"\n100 MB XER ({path.stat().st_size / 1024**2:.0f} MB, "
        f"{body['report']['counts']['imported']} activities): upload {uploaded - started:.0f}s, "
        f"heartbeats {len(beats)}, "
        f"peak RSS growth: upload {(upload_memory.peak - before_upload) / 1024**2:.0f} MB, "
        f"worker drain (import and proposals) {finished - uploaded:.0f}s, "
        f"{growth / 1024**2:.0f} MB"
    )

    async with tenant_session(tenant) as session:
        proposed = (
            await session.execute(
                text("select count(*) from pmo_links where project_id = :p"), {"p": project}
            )
        ).scalar_one()
    print(f"link proposals: {proposed} for {N_ELEMENTS} cost elements")

    assert proposed == CODE_MATCHES + NAME_MATCHES
    assert body["status"] == "done", body
    assert body["report"]["counts"]["imported"] > 100_000
    assert len(beats) >= 1
    assert growth < MAX_RSS_GROWTH
    assert finished - started < MAX_SECONDS < LEASE_SECONDS
