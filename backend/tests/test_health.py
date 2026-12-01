import asyncio
import logging
from collections.abc import AsyncIterator, Iterator

import httpx
import pytest
from httpx import ASGITransport
from sqlalchemy.ext.asyncio import AsyncEngine

from app import health
from app.main import create_app


async def test_health_returns_ok() -> None:
    async with httpx.AsyncClient(
        transport=ASGITransport(app=create_app()), base_url="http://test"
    ) as client:
        response = await client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert response.headers["X-Request-ID"]


class FakeStore:
    def __init__(self, error: BaseException | None = None, delay: float = 0.0) -> None:
        self.error = error
        self.delay = delay
        self.pings = 0

    async def ping(self) -> None:
        self.pings += 1
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.error is not None:
            raise self.error


@pytest.fixture(autouse=True)
def fresh_keycloak_cache() -> Iterator[None]:
    health.clear_keycloak_cache()
    yield
    health.clear_keycloak_cache()


@pytest.fixture
def all_ok(monkeypatch: pytest.MonkeyPatch) -> dict[str, int]:
    calls = {"database": 0, "keycloak": 0}

    async def database() -> None:
        calls["database"] += 1

    async def discovery() -> None:
        calls["keycloak"] += 1

    monkeypatch.setattr(health, "check_database", database)
    monkeypatch.setattr(health, "fetch_discovery", discovery)
    return calls


async def _ready(store: object | None = None) -> httpx.Response:
    app = create_app()
    if store is not None:
        app.state.object_store = store
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        return await c.get("/health/ready")


async def test_ready_when_every_check_passes(all_ok: dict[str, int]) -> None:
    response = await _ready(FakeStore())
    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "checks": {"database": "ok", "object_storage": "ok", "keycloak": "ok"},
    }
    assert response.headers["Cache-Control"] == "no-store"


async def test_not_ready_names_the_failed_check_without_its_message(
    monkeypatch: pytest.MonkeyPatch, all_ok: dict[str, int], caplog: pytest.LogCaptureFixture
) -> None:
    async def database() -> None:
        raise OSError("connect to postgresql://bina_app:s3cret@db:5432 failed")

    monkeypatch.setattr(health, "check_database", database)
    with caplog.at_level(logging.WARNING, logger="app.health"):
        response = await _ready(FakeStore())
    assert response.status_code == 503
    assert response.json() == {
        "status": "not_ready",
        "checks": {"database": "unavailable", "object_storage": "ok", "keycloak": "ok"},
    }
    assert "s3cret" not in response.text
    assert "s3cret" not in caplog.text
    assert "OSError" in caplog.text


async def test_slow_storage_times_out(
    monkeypatch: pytest.MonkeyPatch, all_ok: dict[str, int]
) -> None:
    monkeypatch.setattr(health, "STORAGE_TIMEOUT_SECONDS", 0.05)
    response = await _ready(FakeStore(delay=1.0))
    assert response.status_code == 503
    assert response.json()["checks"]["object_storage"] == "timeout"


async def test_storage_not_started_is_not_ready(all_ok: dict[str, int]) -> None:
    response = await _ready(None)  # no lifespan ran: no store on app.state
    assert response.status_code == 503
    assert response.json()["checks"]["object_storage"] == "not_started"


async def test_keycloak_result_is_cached_for_a_few_seconds(all_ok: dict[str, int]) -> None:
    store = FakeStore()
    await _ready(store)
    await _ready(store)
    assert all_ok["keycloak"] == 1
    assert all_ok["database"] == 2 and store.pings == 2


async def test_keycloak_failure_is_cached_and_reported(
    monkeypatch: pytest.MonkeyPatch, all_ok: dict[str, int]
) -> None:
    calls = 0

    async def discovery() -> None:
        nonlocal calls
        calls += 1
        raise httpx.ConnectError("no route to keycloak")

    monkeypatch.setattr(health, "fetch_discovery", discovery)
    first = await _ready(FakeStore())
    second = await _ready(FakeStore())
    assert first.status_code == second.status_code == 503
    assert first.json()["checks"]["keycloak"] == "unavailable"
    assert calls == 1


async def test_fetch_discovery_requires_200() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200 if len(seen) == 1 else 503, json={"issuer": "x"})

    transport = httpx.MockTransport(handler)
    await health.fetch_discovery(transport=transport)
    with pytest.raises(health.CheckFailed):
        await health.fetch_discovery(transport=transport)
    assert seen[0].endswith("/.well-known/openid-configuration")


async def test_ready_needs_no_sign_in_or_licence(all_ok: dict[str, int]) -> None:
    # No Authorization header at all: still answered (200 here, everything is up).
    response = await _ready(FakeStore())
    assert response.status_code == 200


@pytest.fixture
async def runtime_engine_reset(app_engine_reset: None) -> AsyncIterator[None]:
    yield


async def test_database_check_runs_as_the_runtime_role(
    owner_engine: AsyncEngine, runtime_engine_reset: None
) -> None:
    """Needs the Compose Postgres (skips otherwise, like every DB test)."""
    assert await health.run_check("database", health.check_database, 5.0) == health.OK
