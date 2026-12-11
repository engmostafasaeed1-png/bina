import httpx

from tools.loadtest import PathStats, percentile, report, run


def test_percentile_nearest_rank() -> None:
    values = [0.1 * i for i in range(1, 11)]  # 0.1 .. 1.0
    assert percentile(values, 50) == 0.5
    assert percentile(values, 95) == 1.0
    assert percentile([], 95) == 0.0


def test_report_fails_a_path_over_budget() -> None:
    stats = {
        "/fast": PathStats(times=[0.05] * 20),
        "/slow": PathStats(times=[0.05] * 18 + [2.0, 2.0]),
    }
    lines, passed = report(stats, duration=10, p95_budget_ms=800, max_error_rate=0.01)
    assert not passed
    assert lines[1].endswith("ok")
    assert lines[2].endswith("FAIL")


def test_report_fails_on_errors_and_on_no_requests() -> None:
    _, passed = report(
        {"/x": PathStats(times=[0.01] * 9, errors=1)}, 1, p95_budget_ms=800, max_error_rate=0.01
    )
    assert not passed
    _, passed = report({"/x": PathStats()}, 1, p95_budget_ms=800, max_error_rate=0.01)
    assert not passed


async def test_run_counts_requests_and_errors_and_sends_the_token() -> None:
    seen_auth: set[str | None] = set()

    def answer(request: httpx.Request) -> httpx.Response:
        seen_auth.add(request.headers.get("authorization"))
        return httpx.Response(500 if request.url.path == "/broken" else 200)

    stats = await run(
        "http://api.test",
        users=3,
        duration=0.2,
        paths=["/ok", "/broken"],
        token="t0ken",
        transport=httpx.MockTransport(answer),
    )
    assert stats["/ok"].count > 0 and stats["/ok"].errors == 0
    assert stats["/broken"].count > 0 and stats["/broken"].error_rate == 1.0
    assert seen_auth == {"Bearer t0ken"}
