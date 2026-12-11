"""Load test of the API: many simulated users at once, with response-time budgets.

    uv run python -m tools.loadtest --base http://127.0.0.1:8000 --users 20 --duration 30
    LOADTEST_TOKEN=<access token> uv run python -m tools.loadtest --base https://staging.example.sa/api

Each simulated user requests the paths in turn, as fast as the API answers, for ``--duration``
seconds. Without a token only the public health paths are used; with ``LOADTEST_TOKEN`` (a
Keycloak access token of a test user, never printed) the signed-in read paths are added. Run it
against staging or a laptop install, never production: it is meant to push the API hard.

Exit 0 when every path stays within the budgets (``--p95-ms`` and ``--max-error-rate``), 1 when
one does not, 2 on bad arguments. Only GET requests are sent, so no data is written.
"""

from __future__ import annotations

import argparse
import asyncio
import math
import os
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass, field

import httpx

PUBLIC_PATHS = ("/health", "/health/ready")
SIGNED_IN_PATHS = ("/projects", "/overview/portfolio/table", "/overview/projects/late")


@dataclass
class PathStats:
    """Response times (seconds) and failures of one path."""

    times: list[float] = field(default_factory=list)
    errors: int = 0

    @property
    def count(self) -> int:
        return len(self.times) + self.errors

    @property
    def error_rate(self) -> float:
        return self.errors / self.count if self.count else 0.0


def percentile(values: Sequence[float], pct: float) -> float:
    """The nearest-rank percentile of ``values`` (0 for none)."""
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(1, math.ceil(pct / 100 * len(ordered)))
    return ordered[rank - 1]


async def _user(
    client: httpx.AsyncClient, paths: Sequence[str], until: float, stats: dict[str, PathStats]
) -> None:
    i = 0
    while time.monotonic() < until:
        path = paths[i % len(paths)]
        i += 1
        started = time.monotonic()
        try:
            response = await client.get(path)
            ok = response.status_code < 400
        except httpx.HTTPError:
            ok = False
        if ok:
            stats[path].times.append(time.monotonic() - started)
        else:
            stats[path].errors += 1


async def run(
    base: str,
    users: int,
    duration: float,
    paths: Sequence[str],
    token: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, PathStats]:
    """Runs ``users`` simulated users over ``paths`` for ``duration`` seconds."""
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    stats = {p: PathStats() for p in paths}
    until = time.monotonic() + duration
    limits = httpx.Limits(max_connections=users, max_keepalive_connections=users)
    async with httpx.AsyncClient(
        base_url=base, headers=headers, timeout=30, limits=limits, transport=transport
    ) as client:
        await asyncio.gather(*(_user(client, paths, until, stats) for _ in range(users)))
    return stats


def report(
    stats: dict[str, PathStats], duration: float, p95_budget_ms: float, max_error_rate: float
) -> tuple[list[str], bool]:
    """The report's lines and whether every path stayed within the budgets."""
    lines = [
        f"{'path':32} {'requests':>8} {'per s':>7} {'errors':>7} {'p50 ms':>7} "
        f"{'p95 ms':>7} {'p99 ms':>7}  result"
    ]
    passed = True
    for path, s in stats.items():
        p95 = percentile(s.times, 95) * 1000
        ok = s.count > 0 and p95 <= p95_budget_ms and s.error_rate <= max_error_rate
        passed = passed and ok
        lines.append(
            f"{path:32} {s.count:>8} {s.count / duration:>7.1f} {s.error_rate:>7.1%} "
            f"{percentile(s.times, 50) * 1000:>7.0f} {p95:>7.0f} "
            f"{percentile(s.times, 99) * 1000:>7.0f}  {'ok' if ok else 'FAIL'}"
        )
    lines.append(
        f"budgets: p95 <= {p95_budget_ms:.0f} ms, errors <= {max_error_rate:.1%} -> "
        + ("PASS" if passed else "FAIL")
    )
    return lines, passed


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--base", required=True, help="the API's base URL, e.g. .../api")
    parser.add_argument("--users", type=int, default=20, help="simulated users (default 20)")
    parser.add_argument("--duration", type=float, default=30, help="seconds (default 30)")
    parser.add_argument("--p95-ms", type=float, default=800, help="p95 budget (default 800)")
    parser.add_argument(
        "--max-error-rate", type=float, default=0.01, help="share of failed requests (0.01)"
    )
    parser.add_argument("--path", action="append", help="a path to use instead of the defaults")
    args = parser.parse_args(argv)
    if args.users < 1 or args.duration <= 0:
        parser.error("--users must be at least 1 and --duration above 0")

    token = os.environ.get("LOADTEST_TOKEN") or None
    paths = args.path or [*PUBLIC_PATHS, *(SIGNED_IN_PATHS if token else ())]
    print(
        f"{args.users} users for {args.duration:.0f} s against {args.base}"
        f" ({'signed in' if token else 'public paths only; set LOADTEST_TOKEN for more'})"
    )
    stats = asyncio.run(run(args.base, args.users, args.duration, paths, token))
    lines, passed = report(stats, args.duration, args.p95_ms, args.max_error_rate)
    print("\n".join(lines))
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
