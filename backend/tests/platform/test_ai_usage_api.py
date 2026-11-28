"""Token use API: owner only, filters, groups, month bounds in UTC, totals equal the rows.

The usage table is shared with the dev database, so every row here is seeded for this file:
companies and providers named ``t8-...``, in a month (2031-03) nothing else uses. Assertions are
computed from the seeded list with plain Python and compared with what the API answers. Only
what this file inserts is removed (``ai_usage`` rows of ``t8-`` providers, the two companies).
"""

import uuid
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
import pytest_asyncio
from cryptography.fernet import Fernet
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app import auth
from app.config import get_settings
from app.main import create_app
from tests.jwt_helpers import AUDIENCE, ISSUER, JWKS, make_token

pytestmark = pytest.mark.usefixtures("app_engine_reset", "oidc_and_secrets")

ACTOR = "usage-owner@platform.test"
PREFIX = "t8-"
USAGE = "/platform/ai/usage"
CALLS = "/platform/ai/usage/calls"
MONTH = "2031-03"


@pytest.fixture
def oidc_and_secrets(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("BINA_OIDC_ISSUER", ISSUER)
    monkeypatch.setenv("BINA_OIDC_AUDIENCE", AUDIENCE)
    monkeypatch.setenv("BINA_SECRETS_KEY", Fernet.generate_key().decode())
    get_settings.cache_clear()

    async def fake_fetch(issuer: str) -> dict[str, Any]:
        return JWKS

    monkeypatch.setattr(auth, "fetch_jwks", fake_fetch)
    auth.clear_jwks_cache()
    yield
    auth.clear_jwks_cache()
    get_settings.cache_clear()


def owner() -> dict[str, str]:
    return {"Authorization": f"Bearer {make_token(uuid.uuid4(), ['platform_owner'], email=ACTOR)}"}


@dataclass
class Row:
    """One seeded call; ``seq`` is its insertion order (its id order)."""

    seq: int
    tenant: uuid.UUID
    job: str
    provider: str
    model: str
    tokens_in: int
    tokens_out: int
    usd: Decimal
    outcome: str
    at: datetime
    task: str = "ask_document"


@dataclass
class Seed:
    a: uuid.UUID
    b: uuid.UUID
    ghost: uuid.UUID  # a company that no longer exists
    names: dict[uuid.UUID, str]
    p1: str
    p2: str
    inside: list[Row]  # the rows of MONTH
    outside: list[Row]


def _at(day: int, h: int = 0, m: int = 0, s: int = 0, us: int = 0, month: int = 3) -> datetime:
    return datetime(2031, month, day, h, m, s, us, tzinfo=UTC)


@pytest_asyncio.fixture
async def seed(owner_engine: AsyncEngine) -> AsyncIterator[Seed]:
    a, b, ghost = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    names = {a: f"{PREFIX}company-a-{a.hex[:6]}", b: f"{PREFIX}company-b-{b.hex[:6]}"}
    tag = uuid.uuid4().hex[:8]
    p1, p2 = f"{PREFIX}alpha-{tag}", f"{PREFIX}beta-{tag}"
    d = Decimal
    inside = [
        Row(1, a, "questions", p1, "m1", 100, 50, d("0.010000"), "answered", _at(1)),
        Row(2, a, "reading", p1, "m1", 200, 20, d("0.020000"), "answered", _at(1, 23, 59, 59)),
        Row(3, b, "drafting", p2, "m2", 300, 30, d("0.500000"), "error", _at(15, 12)),
        Row(
            4,
            ghost,
            "links",
            p2,
            "m2",
            40,
            4,
            d("0.000123"),
            "refused",
            _at(31, 23, 59, 59, 999999),
        ),
        Row(5, b, "questions", p2, "m1", 1000, 100, d("0.250000"), "not_verified", _at(15, 8)),
        # The same instant as row 5: the later insert (higher id) comes first in the list.
        Row(6, a, "reading", p1, "m2", 7, 3, d("0.000500"), "answered", _at(15, 8)),
    ]
    outside = [
        Row(
            7,
            a,
            "questions",
            p1,
            "m1",
            9999,
            9999,
            d("9.000000"),
            "answered",
            _at(28, 23, 59, 59, 999999, month=2),
        ),
        Row(8, a, "questions", p1, "m1", 8888, 8888, d("8.000000"), "answered", _at(1, month=4)),
        # 2031-03-01 02:00 at +03:00 is still February in UTC; 23:30 at -02:00 on the 31st is April.
        Row(
            9,
            b,
            "reading",
            p2,
            "m1",
            777,
            77,
            d("7.000000"),
            "answered",
            datetime(2031, 3, 1, 2, 0, tzinfo=UTC) - timedelta(hours=3),
        ),
        Row(
            10,
            b,
            "reading",
            p2,
            "m1",
            666,
            66,
            d("6.000000"),
            "answered",
            datetime(2031, 3, 31, 23, 30, tzinfo=UTC) + timedelta(hours=2),
        ),
    ]
    async with owner_engine.begin() as conn:
        for tid, name in names.items():
            await conn.execute(
                text("insert into tenants (id, name, country) values (:t, :n, 'SA')"),
                {"t": tid, "n": name},
            )
        for row in sorted([*inside, *outside], key=lambda r: r.seq):
            await conn.execute(
                text(
                    "insert into ai_usage (tenant_id, task, job, provider, model, input_tokens, "
                    "output_tokens, usd_estimate, outcome, created_at) values "
                    "(:t, :task, :job, :p, :m, :i, :o, :usd, :out, :at)"
                ),
                {
                    "t": row.tenant,
                    "task": row.task,
                    "job": row.job,
                    "p": row.provider,
                    "m": row.model,
                    "i": row.tokens_in,
                    "o": row.tokens_out,
                    "usd": row.usd,
                    "out": row.outcome,
                    "at": row.at,
                },
            )
    yield Seed(a, b, ghost, names, p1, p2, inside, outside)
    async with owner_engine.begin() as conn:
        await conn.execute(text("delete from ai_usage where provider like :p"), {"p": f"{PREFIX}%"})
        await conn.execute(text("delete from tenants where id = any(:t)"), {"t": [a, b]})


@pytest_asyncio.fixture
async def client() -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://t") as c:
        yield c


async def _usage(client: AsyncClient, **params: Any) -> dict[str, Any]:
    r = await client.get(USAGE, params={"month": MONTH, **params}, headers=owner())
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


async def _calls(client: AsyncClient, **params: Any) -> dict[str, Any]:
    r = await client.get(CALLS, params={"month": MONTH, **params}, headers=owner())
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


def _sum(rows: list[Row]) -> dict[str, Any]:
    return {
        "calls": len(rows),
        "input_tokens": sum(r.tokens_in for r in rows),
        "output_tokens": sum(r.tokens_out for r in rows),
        "total_tokens": sum(r.tokens_in + r.tokens_out for r in rows),
        "usd_estimate": sum((r.usd for r in rows), Decimal(0)),
    }


def _same(view: dict[str, Any], expected: dict[str, Any]) -> None:
    """A totals object equals the plain sums; the money is a decimal string."""
    assert isinstance(view["usd_estimate"], str)
    assert "e" not in view["usd_estimate"].lower()
    assert Decimal(view["usd_estimate"]) == expected["usd_estimate"]
    for field in ("calls", "input_tokens", "output_tokens", "total_tokens"):
        assert view[field] == expected[field], field


# --- access --------------------------------------------------------------------------------


async def test_usage_needs_platform_owner(client: AsyncClient, seed: Seed) -> None:
    tenant = uuid.uuid4()
    for roles in (["admin"], ["admin", "contracts_manager"], ["viewer"]):
        headers = {"Authorization": f"Bearer {make_token(tenant, roles, email=ACTOR)}"}
        for path in (USAGE, CALLS):
            r = await client.get(path, params={"month": MONTH}, headers=headers)
            assert r.status_code == 403, (roles, path)
            assert r.json()["code"] == "forbidden"
            assert seed.p1 not in r.text
    for path in (USAGE, CALLS):
        r = await client.get(path, params={"month": MONTH})
        assert r.status_code == 401, path


# --- totals and filters ----------------------------------------------------------------------


def _matching(seed: Seed, **f: Any) -> list[Row]:
    return [
        r
        for r in seed.inside
        if all(
            getattr(r, key) == value
            for key, value in {
                "tenant": f.get("tenant"),
                "job": f.get("job"),
                "provider": f.get("provider"),
            }.items()
            if value is not None
        )
    ]


async def test_totals_equal_the_sum_of_the_seeded_rows_for_each_filter(
    client: AsyncClient, seed: Seed
) -> None:
    cases: list[dict[str, Any]] = [
        {},
        {"tenant": seed.a},
        {"tenant": seed.b},
        {"tenant": seed.ghost},
        {"job": "questions"},
        {"job": "reading"},
        {"provider": seed.p1},
        {"provider": seed.p2},
        {"tenant": seed.b, "job": "questions", "provider": seed.p2},
        {"tenant": seed.a, "job": "drafting"},  # nothing matches
    ]
    for case in cases:
        params: dict[str, Any] = {}
        if "tenant" in case:
            params["tenant_id"] = str(case["tenant"])
        if "job" in case:
            params["job"] = case["job"]
        if "provider" in case:
            params["provider"] = case["provider"]
        expected = _sum(_matching(seed, **case))
        for group in ("day", "company", "job", "provider"):
            view = await _usage(client, group=group, **params)
            assert view["month"] == MONTH
            _same(view["totals"], expected)
            # The totals are the sum of the rows, for every group.
            _same(
                {
                    "calls": sum(r["calls"] for r in view["rows"]),
                    "input_tokens": sum(r["input_tokens"] for r in view["rows"]),
                    "output_tokens": sum(r["output_tokens"] for r in view["rows"]),
                    "total_tokens": sum(r["total_tokens"] for r in view["rows"]),
                    "usd_estimate": str(
                        sum((Decimal(r["usd_estimate"]) for r in view["rows"]), Decimal(0))
                    ),
                },
                expected,
            )
        calls = await _calls(client, **params)
        assert calls["total"] == expected["calls"]


async def test_default_group_is_day_and_default_month_is_this_month(
    client: AsyncClient, seed: Seed
) -> None:
    r = await client.get(USAGE, params={"month": MONTH}, headers=owner())
    assert [row["key"] for row in r.json()["rows"]] == ["2031-03-01", "2031-03-15", "2031-03-31"]
    r = await client.get(USAGE, headers=owner())
    assert r.status_code == 200, r.text
    now = datetime.now(UTC)
    assert r.json()["month"] in {
        f"{n.year:04d}-{n.month:02d}" for n in (now, now - timedelta(minutes=1))
    }


# --- groups --------------------------------------------------------------------------------


async def test_group_by_day_one_row_per_utc_day_ascending(client: AsyncClient, seed: Seed) -> None:
    view = await _usage(client, group="day")
    days: dict[str, list[Row]] = {}
    for row in seed.inside:
        days.setdefault(row.at.strftime("%Y-%m-%d"), []).append(row)
    assert [r["key"] for r in view["rows"]] == sorted(days) == [r["label"] for r in view["rows"]]
    assert len(view["rows"]) == 3
    for r in view["rows"]:
        _same(r, _sum(days[r["key"]]))


async def test_group_by_company_shows_names_and_the_id_of_a_deleted_company(
    client: AsyncClient, seed: Seed
) -> None:
    view = await _usage(client, group="company")
    by_key = {r["key"]: r for r in view["rows"]}
    assert set(by_key) == {str(seed.a), str(seed.b), str(seed.ghost)}
    assert by_key[str(seed.a)]["label"] == seed.names[seed.a]
    assert by_key[str(seed.b)]["label"] == seed.names[seed.b]
    assert by_key[str(seed.ghost)]["label"] == str(seed.ghost)  # its rows still appear
    for tenant, r in ((seed.a, by_key[str(seed.a)]), (seed.b, by_key[str(seed.b)])):
        _same(r, _sum([x for x in seed.inside if x.tenant == tenant]))
    _same(by_key[str(seed.ghost)], _sum([x for x in seed.inside if x.tenant == seed.ghost]))
    # Highest estimate first (ties by key).
    usd = [Decimal(r["usd_estimate"]) for r in view["rows"]]
    assert usd == sorted(usd, reverse=True)
    assert [r["key"] for r in view["rows"]] == [str(seed.b), str(seed.a), str(seed.ghost)]


async def test_group_by_job_and_by_provider_and_model(client: AsyncClient, seed: Seed) -> None:
    view = await _usage(client, group="job")
    jobs = {r["key"]: r for r in view["rows"]}
    assert set(jobs) == {"questions", "reading", "drafting", "links"}
    for job, r in jobs.items():
        assert r["label"] == job
        _same(r, _sum([x for x in seed.inside if x.job == job]))
    assert [r["key"] for r in view["rows"]] == ["drafting", "questions", "reading", "links"]

    view = await _usage(client, group="provider")
    pairs = {(x.provider, x.model) for x in seed.inside}
    assert {r["key"] for r in view["rows"]} == {f"{p}|{m}" for p, m in pairs}
    for r in view["rows"]:
        provider, model = r["key"].split("|")
        assert r["label"] == f"{provider} · {model}"
        _same(r, _sum([x for x in seed.inside if (x.provider, x.model) == (provider, model)]))
    usd = [Decimal(r["usd_estimate"]) for r in view["rows"]]
    assert usd == sorted(usd, reverse=True)


# --- month bounds and empty months -----------------------------------------------------------


async def test_month_bounds_are_utc(client: AsyncClient, seed: Seed) -> None:
    view = await _usage(client)
    _same(view["totals"], _sum(seed.inside))  # no row of the neighbouring months
    assert (await _calls(client))["total"] == len(seed.inside)
    # The first instant and the last microsecond of the month are in.
    days = {r["key"] for r in (await _usage(client, group="day"))["rows"]}
    assert {"2031-03-01", "2031-03-31"} <= days
    # February and April hold only the rows seeded there (the two shifted ones sit in them).
    feb = await _usage(client, month="2031-02")
    assert feb["month"] == "2031-02"
    _same(feb["totals"], _sum([x for x in seed.outside if x.at.month == 2]))
    apr = await _usage(client, month="2031-04")
    _same(apr["totals"], _sum([x for x in seed.outside if x.at.month == 4]))
    assert {r["key"] for r in (await _usage(client, month="2031-04", group="day"))["rows"]} == {
        "2031-04-01"
    }


async def test_an_empty_month_has_zero_totals_and_no_rows(client: AsyncClient, seed: Seed) -> None:
    for group in ("day", "company", "job", "provider"):
        view = await _usage(client, month="2030-01", group=group)
        assert view["rows"] == []
        assert view["totals"] == {
            "calls": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "total_tokens": 0,
            "usd_estimate": "0.000000",
        }
    calls = await _calls(client, month="2030-01")
    assert calls == {"total": 0, "items": []}


# --- calls ---------------------------------------------------------------------------------


async def test_calls_page_newest_first_with_a_stable_order(client: AsyncClient, seed: Seed) -> None:
    newest_first = sorted(seed.inside, key=lambda r: (r.at, r.seq), reverse=True)
    seen: list[dict[str, Any]] = []
    for offset in (0, 2, 4, 6):
        page = await _calls(client, limit=2, offset=offset)
        assert page["total"] == len(seed.inside)
        seen.extend(page["items"])
    assert len(seen) == len(seed.inside)
    for item, row in zip(seen, newest_first, strict=True):
        assert datetime.fromisoformat(item["at"]) == row.at
        assert (item["job"], item["provider"], item["model"], item["outcome"]) == (
            row.job,
            row.provider,
            row.model,
            row.outcome,
        )
        assert item["tenant_id"] == str(row.tenant)
        assert (item["input_tokens"], item["output_tokens"]) == (row.tokens_in, row.tokens_out)
        assert isinstance(item["usd_estimate"], str)
        assert Decimal(item["usd_estimate"]) == row.usd
        assert item["task"] == row.task
    # Rows 5 and 6 share an instant: the later one (6) first (checked above, by model and job).
    assert [r.seq for r in newest_first[2:4]] == [6, 5]
    # The page after the end is empty but still counts the filtered set.
    assert (await _calls(client, limit=5, offset=100)) == {"total": len(seed.inside), "items": []}


async def test_calls_show_the_company_name_or_none_when_it_is_gone(
    client: AsyncClient, seed: Seed
) -> None:
    items = (await _calls(client, limit=200))["items"]
    by_tenant = {i["tenant_id"]: i["tenant_name"] for i in items}
    assert by_tenant[str(seed.a)] == seed.names[seed.a]
    assert by_tenant[str(seed.b)] == seed.names[seed.b]
    assert by_tenant[str(seed.ghost)] is None
    assert all(
        set(i)
        == {
            "at",
            "tenant_id",
            "tenant_name",
            "job",
            "task",
            "provider",
            "model",
            "input_tokens",
            "output_tokens",
            "usd_estimate",
            "outcome",
        }
        for i in items
    )
    only = await _calls(client, tenant_id=str(seed.ghost))
    assert only["total"] == 1 and only["items"][0]["tenant_name"] is None


# --- bad requests --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "params",
    [
        {"month": "2031-13"},
        {"month": "2031-00"},
        {"month": "2031-3"},
        {"month": "31-03"},
        {"month": "2031-03-01"},
        {"month": "0000-01"},
        {"month": "1999-12"},
        {"month": "9999-12"},
        {"month": "march"},
        {"month": " 2031-03"},
        {"job": "dancing"},
        {"group": "week"},
        {"tenant_id": "not-a-uuid"},
        {"provider": "x" * 201},
    ],
)
async def test_bad_usage_filters_are_422(client: AsyncClient, params: dict[str, str]) -> None:
    for path in (USAGE, CALLS):
        if path == CALLS and "group" in params:
            continue
        r = await client.get(path, params=params, headers=owner())
        assert r.status_code == 422, (path, params, r.text)


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 201}, {"offset": -1}, {"limit": "x"}])
async def test_bad_paging_is_422(client: AsyncClient, params: dict[str, Any]) -> None:
    r = await client.get(CALLS, params=params, headers=owner())
    assert r.status_code == 422, r.text


async def test_the_longest_provider_and_the_largest_limit_are_accepted(
    client: AsyncClient, seed: Seed
) -> None:
    r = await client.get(USAGE, params={"month": MONTH, "provider": "x" * 200}, headers=owner())
    assert r.status_code == 200 and r.json()["rows"] == []
    assert (await _calls(client, limit=200))["total"] == len(seed.inside)


async def test_an_injection_shaped_provider_is_only_a_value(
    client: AsyncClient, seed: Seed, owner_engine: AsyncEngine
) -> None:
    for value in (
        "x' or '1'='1",
        "'; drop table ai_usage; --",
        f"{seed.p1}' --",
        "%",
        "_" * 10,
    ):
        for group in ("day", "company", "job", "provider"):
            view = await _usage(client, provider=value, group=group)
            assert view["rows"] == [] and view["totals"]["calls"] == 0, value
        assert await _calls(client, provider=value) == {"total": 0, "items": []}
    async with owner_engine.connect() as conn:
        count = await conn.scalar(
            text("select count(*) from ai_usage where provider like :p"), {"p": f"{PREFIX}%"}
        )
    assert count == len(seed.inside) + len(seed.outside)


# --- read only -------------------------------------------------------------------------------


async def test_reading_usage_writes_nothing(
    client: AsyncClient, seed: Seed, owner_engine: AsyncEngine
) -> None:
    async def snapshot() -> tuple[int, int]:
        async with owner_engine.connect() as conn:
            usage = await conn.scalar(text("select count(*) from ai_usage"))
            events = await conn.scalar(text("select count(*) from platform_events"))
        return int(usage or 0), int(events or 0)

    before = await snapshot()
    await _usage(client, group="company")
    await _calls(client)
    assert await snapshot() == before
    r = await client.post(USAGE, headers=owner(), json={})
    assert r.status_code == 405
    r = await client.delete(USAGE, headers=owner())
    assert r.status_code == 405


async def test_december_rolls_into_january(client: AsyncClient, seed: Seed) -> None:
    view = await _usage(client, month="2030-12")
    assert view["month"] == "2030-12" and view["rows"] == []
    assert (await _calls(client, month="9998-12"))["total"] == 0
