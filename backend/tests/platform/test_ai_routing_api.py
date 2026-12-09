"""AI routing API: owner only, all-or-nothing, the accuracy gate, company pins.

The providers, results, companies and routing are real rows. The routing table has one shared
row per job: ``state`` snapshots it and puts it back, then removes only this file's providers
(named ``t6-...``), companies, pins and platform events. The demo company's id is read from the
shared settings row, or a company made here is set as demo for the test and the row put back.
"""

import json
import uuid
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import httpx
import pytest
import pytest_asyncio
from cryptography.fernet import Fernet
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app import auth
from app.ai.jobs import JOBS, TOOL_JOBS, eval_version
from app.config import get_settings
from app.main import create_app
from app.platform.secrets import encrypt
from tests.jwt_helpers import AUDIENCE, ISSUER, JWKS, make_token

pytestmark = pytest.mark.usefixtures("app_engine_reset", "oidc_and_secrets", "state")

ACTOR = "routing-owner@platform.test"
PREFIX = "t6-"
KEY = "sk-t6-provider-key-NEVER-SHOWN-9876"
URL = "http://localhost:11434/v1"
ROUTING = "/platform/ai/routing"


# --- fixtures ------------------------------------------------------------------------------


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


@dataclass
class State:
    companies: list[uuid.UUID]
    demo: uuid.UUID


@pytest_asyncio.fixture
async def state(owner_engine: AsyncEngine) -> AsyncIterator[State]:
    """Two companies of this file and the demo company; everything shared is put back."""
    async with owner_engine.connect() as conn:
        before = {
            r.job: r
            for r in (
                await conn.execute(text("select job, primary_id, fallback_id from ai_routing"))
            ).all()
        }
        demo_before = await conn.scalar(
            text("select demo_tenant_id from platform_settings where id = 1")
        )
    companies = [uuid.uuid4(), uuid.uuid4()]
    async with owner_engine.begin() as conn:
        for n, tid in enumerate(companies):
            await conn.execute(
                text("insert into tenants (id, name, country) values (:t, :n, 'SA')"),
                {"t": tid, "n": f"{PREFIX}company-{n}-{tid.hex[:6]}"},
            )
    demo = demo_before
    if demo is None:
        demo = uuid.uuid4()
        async with owner_engine.begin() as conn:
            await conn.execute(
                text("insert into tenants (id, name, country) values (:t, :n, 'SA')"),
                {"t": demo, "n": f"{PREFIX}demo-{demo.hex[:6]}"},
            )
            await conn.execute(
                text("update platform_settings set demo_tenant_id = :t where id = 1"), {"t": demo}
            )
    yield State(companies, demo)
    p = {"p": f"{PREFIX}%"}
    ids = "(select id from ai_providers where name like :p)"
    made = [*companies, *([demo] if demo_before is None else [])]
    async with owner_engine.begin() as conn:
        for job in JOBS:
            if job in before:
                row = before[job]
                await conn.execute(
                    text("update ai_routing set primary_id = :a, fallback_id = :b where job = :j"),
                    {"a": row.primary_id, "b": row.fallback_id, "j": job},
                )
            else:
                await conn.execute(text("delete from ai_routing where job = :j"), {"j": job})
        await conn.execute(
            text("delete from ai_company_pins where tenant_id = any(:t)"), {"t": made}
        )
        await conn.execute(text(f"delete from ai_company_pins where provider_id in {ids}"), p)
        await conn.execute(text(f"delete from ai_eval_results where provider_id in {ids}"), p)
        await conn.execute(text("delete from ai_providers where name like :p"), p)
        await conn.execute(text("delete from platform_events where actor = :a"), {"a": ACTOR})
        if demo_before is None:
            await conn.execute(
                text("update platform_settings set demo_tenant_id = null where id = 1")
            )
        await conn.execute(text("delete from tenants where id = any(:t)"), {"t": made})


@pytest_asyncio.fixture
async def client() -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://t") as c:
        yield c


def owner() -> dict[str, str]:
    return {"Authorization": f"Bearer {make_token(uuid.uuid4(), ['platform_owner'], email=ACTOR)}"}


# --- rows ----------------------------------------------------------------------------------


@dataclass
class P:
    id: uuid.UUID
    name: str


async def _provider(
    owner_engine: AsyncEngine, *, kind: str = "openai_compatible", enabled: bool = True
) -> P:
    name = f"{PREFIX}{uuid.uuid4().hex[:10]}"
    async with owner_engine.begin() as conn:
        pid = (
            await conn.execute(
                text(
                    "insert into ai_providers (name, kind, base_url, model, api_key_encrypted, "
                    "api_key_last4, price_in_usd, price_out_usd, context_tokens, enabled) "
                    "values (:n, :k, :u, 'm1', :key, '9876', 1.25, 7.75, 100000, :e) returning id"
                ),
                {
                    "n": name,
                    "k": kind,
                    "u": None if kind == "claude" else URL,
                    "key": encrypt(KEY),
                    "e": enabled,
                },
            )
        ).scalar_one()
    return P(pid, name)


async def _passed(
    owner_engine: AsyncEngine, provider: P, *jobs: str, model: str = "m1", passed: bool = True
) -> None:
    async with owner_engine.begin() as conn:
        for job in jobs:
            await conn.execute(
                text(
                    "insert into ai_eval_results (provider_id, model, job, prompt_version, score, "
                    "passed, base_url) values (:p, :m, :j, :v, :s, :ok, "
                    "(select base_url from ai_providers where id = :p))"
                ),
                {
                    "p": provider.id,
                    "m": model,
                    "j": job,
                    "v": eval_version(job),
                    "s": Decimal("0.99") if passed else Decimal("0.5"),
                    "ok": passed,
                },
            )


async def _routing_rows(owner_engine: AsyncEngine) -> dict[str, tuple[Any, Any]]:
    async with owner_engine.connect() as conn:
        rows = await conn.execute(text("select job, primary_id, fallback_id from ai_routing"))
        return {r.job: (r.primary_id, r.fallback_id) for r in rows}


async def _pins(owner_engine: AsyncEngine, tenants: list[uuid.UUID]) -> dict[uuid.UUID, Any]:
    async with owner_engine.connect() as conn:
        rows = await conn.execute(
            text("select tenant_id, provider_id from ai_company_pins where tenant_id = any(:t)"),
            {"t": tenants},
        )
        return {r.tenant_id: r.provider_id for r in rows}


async def _events(owner_engine: AsyncEngine) -> list[Any]:
    async with owner_engine.connect() as conn:
        rows = await conn.execute(
            text("select action, subject, data from platform_events where actor = :a order by id"),
            {"a": ACTOR},
        )
        return list(rows)


def _jobs(
    default: P, **over: tuple[P | uuid.UUID | None, P | uuid.UUID | None]
) -> dict[str, dict[str, str | None]]:
    """Every job on ``default`` with no fallback, but for the jobs given as (primary, fallback)."""

    def _id(p: P | uuid.UUID | None) -> str | None:
        if p is None:
            return None
        return str(p.id if isinstance(p, P) else p)

    out: dict[str, dict[str, str | None]] = {
        job: {"primary_id": str(default.id), "fallback_id": None} for job in JOBS
    }
    for job, (primary, fallback) in over.items():
        out[job] = {"primary_id": _id(primary), "fallback_id": _id(fallback)}
    return out


async def _put(client: AsyncClient, **body: Any) -> httpx.Response:
    return await client.put(ROUTING, json=body, headers=owner())


async def _get(client: AsyncClient) -> dict[str, Any]:
    r = await client.get(ROUTING, headers=owner())
    assert r.status_code == 200, r.text
    view: dict[str, Any] = r.json()
    return view


async def _refused(
    client: AsyncClient, owner_engine: AsyncEngine, state: State, code: str, **body: Any
) -> None:
    """The PUT is a 422 with ``code`` and changes no routing row, no pin and no event."""
    routing = await _routing_rows(owner_engine)
    tenants = [*state.companies, state.demo]
    pins = await _pins(owner_engine, tenants)
    events = await _events(owner_engine)
    r = await _put(client, **body)
    assert r.status_code == 422, r.text
    assert r.json()["code"] == code, r.text
    assert await _routing_rows(owner_engine) == routing
    assert await _pins(owner_engine, tenants) == pins
    assert await _events(owner_engine) == events


# --- access ----------------------------------------------------------------------------------


async def test_routing_needs_platform_owner(client: AsyncClient, owner_engine: AsyncEngine) -> None:
    claude = await _provider(owner_engine, kind="claude")
    before = await _routing_rows(owner_engine)
    tenant = uuid.uuid4()
    body = {"jobs": _jobs(claude)}
    for roles in (["admin"], ["admin", "contracts_manager"], ["viewer"]):
        headers = {"Authorization": f"Bearer {make_token(tenant, roles, email=ACTOR)}"}
        for method in ("GET", "PUT"):
            r = await client.request(method, ROUTING, headers=headers, json=body)
            assert r.status_code == 403, (roles, method)
            assert r.json()["code"] == "forbidden"
    for method in ("GET", "PUT"):
        r = await client.request(method, ROUTING, json=body)
        assert r.status_code == 401, method
    assert await _routing_rows(owner_engine) == before
    assert await _events(owner_engine) == []


# --- routing ---------------------------------------------------------------------------------


async def test_set_and_read_routing(client: AsyncClient, owner_engine: AsyncEngine) -> None:
    claude = await _provider(owner_engine, kind="claude")
    other = await _provider(owner_engine)
    await _passed(owner_engine, other, "questions", "reading")
    links = await _provider(owner_engine)  # no pass: links is not a cited job

    jobs = _jobs(
        claude,
        questions=(other, claude),
        drafting=(other, None),  # drafting is held to the reading pass
        links=(links, other),
        analysis=(other, None),  # tender analysis too
    )
    r = await _put(client, jobs=jobs)
    assert r.status_code == 200, r.text
    view = r.json()
    assert view == await _get(client)
    assert view["jobs"] == {
        "questions": {
            "primary_id": str(other.id),
            "fallback_id": str(claude.id),
            "cited": True,
            "tools": False,
            "primary_ok": True,
            "fallback_ok": True,
        },
        "reading": {
            "primary_id": str(claude.id),
            "fallback_id": None,
            "cited": True,
            "tools": False,
            "primary_ok": True,
            "fallback_ok": None,
        },
        "drafting": {
            "primary_id": str(other.id),
            "fallback_id": None,
            "cited": True,
            "tools": False,
            "primary_ok": True,
            "fallback_ok": None,
        },
        "links": {
            "primary_id": str(links.id),
            "fallback_id": str(other.id),
            "cited": False,
            "tools": False,
            "primary_ok": True,
            "fallback_ok": True,
        },
        "analysis": {
            "primary_id": str(other.id),
            "fallback_id": None,
            "cited": True,
            "tools": False,
            "primary_ok": True,
            "fallback_ok": None,
        },
        "agent": {
            "primary_id": str(claude.id),
            "fallback_id": None,
            "cited": True,
            "tools": True,
            "primary_ok": True,
            "fallback_ok": None,
        },
        "agent_fast": {
            "primary_id": str(claude.id),
            "fallback_id": None,
            "cited": False,
            "tools": False,
            "primary_ok": True,
            "fallback_ok": None,
        },
        "agent_quick": {
            "primary_id": str(claude.id),
            "fallback_id": None,
            "cited": False,
            "tools": True,
            "primary_ok": True,
            "fallback_ok": None,
        },
        "agent_review": {
            "primary_id": str(claude.id),
            "fallback_id": None,
            "cited": True,
            "tools": False,
            "primary_ok": True,
            "fallback_ok": None,
        },
    }
    assert await _routing_rows(owner_engine) == {
        "questions": (other.id, claude.id),
        "reading": (claude.id, None),
        "drafting": (other.id, None),
        "links": (links.id, other.id),
        "analysis": (other.id, None),
        "agent": (claude.id, None),
        "agent_fast": (claude.id, None),
        "agent_quick": (claude.id, None),
        "agent_review": (claude.id, None),
    }
    # Ids only: never a key, an address, a price or a model.
    assert KEY not in r.text and URL not in r.text
    raw = json.dumps({"jobs": view["jobs"], "pins": view["pins"]})
    for secret in ("1.25", "7.75", "m1", other.name):
        assert secret not in raw, secret
    assert set(view) == {"jobs", "pins", "companies"}
    assert all(set(p) == {"tenant_id", "tenant_name", "provider_id", "ok"} for p in view["pins"])
    assert all(set(c) == {"tenant_id", "name"} for c in view["companies"])

    [event] = await _events(owner_engine)
    assert (event.action, event.subject) == ("ai_routing.changed", "ai_routing")
    assert event.data["jobs"] == sorted(JOBS)
    dumped = json.dumps(event.data)
    for secret in (KEY, URL, str(other.id)):
        assert secret not in dumped

    # The same routing again changes nothing and records nothing.
    r = await _put(client, jobs=jobs)
    assert r.status_code == 200, r.text
    assert len(await _events(owner_engine)) == 1
    # One job changed: only it is named.
    r = await _put(client, jobs={**jobs, "reading": {"primary_id": str(other.id)}})
    assert r.status_code == 200, r.text
    assert [e.data["jobs"] for e in await _events(owner_engine)] == [sorted(JOBS), ["reading"]]


async def test_not_passed_provider_on_a_cited_job_is_refused(
    client: AsyncClient, owner_engine: AsyncEngine, state: State
) -> None:
    claude = await _provider(owner_engine, kind="claude")
    fresh = await _provider(owner_engine)  # no results
    failed = await _provider(owner_engine)
    await _passed(owner_engine, failed, "questions", passed=False)
    stale = await _provider(owner_engine)
    await _passed(owner_engine, stale, "questions", model="m0")  # passed on an older model
    questions_only = await _provider(owner_engine)
    await _passed(owner_engine, questions_only, "questions")
    await _put(client, jobs=_jobs(claude))
    for job, choice in (
        ("questions", (fresh, None)),
        ("questions", (claude, fresh)),  # the fallback is gated too
        ("reading", (failed, claude)),
        ("questions", (stale, None)),
        ("drafting", (questions_only, None)),  # drafting needs the reading pass
        ("drafting", (claude, questions_only)),
    ):
        await _refused(
            client, owner_engine, state, "provider_not_passed", jobs=_jobs(claude, **{job: choice})
        )
    # Not a cited job: no pass needed.
    r = await _put(client, jobs=_jobs(claude, links=(fresh, failed)))
    assert r.status_code == 200, r.text


async def test_equal_primary_and_fallback_is_refused(
    client: AsyncClient, owner_engine: AsyncEngine, state: State
) -> None:
    claude = await _provider(owner_engine, kind="claude")
    await _put(client, jobs=_jobs(claude))
    await _refused(
        client, owner_engine, state, "same_provider", jobs=_jobs(claude, links=(claude, claude))
    )


async def test_every_job_needs_a_known_primary(
    client: AsyncClient, owner_engine: AsyncEngine, state: State
) -> None:
    claude = await _provider(owner_engine, kind="claude")
    await _put(client, jobs=_jobs(claude))
    jobs = _jobs(claude)
    missing = {job: choice for job, choice in jobs.items() if job != "links"}
    await _refused(client, owner_engine, state, "primary_required", jobs=missing)
    await _refused(
        client, owner_engine, state, "primary_required", jobs=_jobs(claude, links=(None, claude))
    )
    await _refused(
        client, owner_engine, state, "unknown_job", jobs={**jobs, "poetry": jobs["links"]}
    )
    nobody = uuid.uuid4()
    await _refused(
        client, owner_engine, state, "unknown_provider", jobs=_jobs(claude, links=(nobody, None))
    )
    await _refused(
        client, owner_engine, state, "unknown_provider", jobs=_jobs(claude, links=(claude, nobody))
    )


async def test_a_provider_that_is_off_cannot_be_chosen(
    client: AsyncClient, owner_engine: AsyncEngine, state: State
) -> None:
    claude = await _provider(owner_engine, kind="claude")
    off = await _provider(owner_engine, kind="claude", enabled=False)
    await _put(client, jobs=_jobs(claude))
    await _refused(
        client, owner_engine, state, "provider_off", jobs=_jobs(claude, links=(off, None))
    )
    await _refused(
        client, owner_engine, state, "provider_off", jobs=_jobs(claude, reading=(claude, off))
    )
    company = state.companies[0]
    await _refused(
        client,
        owner_engine,
        state,
        "provider_off",
        pins=[{"tenant_id": str(company), "provider_id": str(off.id)}],
    )


async def test_a_refused_part_leaves_everything_unchanged(
    client: AsyncClient, owner_engine: AsyncEngine, state: State
) -> None:
    claude = await _provider(owner_engine, kind="claude")
    other = await _provider(owner_engine)
    await _put(client, jobs=_jobs(claude))
    # A valid routing change with a refused pin: neither is applied.
    await _refused(
        client,
        owner_engine,
        state,
        "demo_company",
        jobs=_jobs(claude, links=(other, None)),
        pins=[
            {"tenant_id": str(state.companies[0]), "provider_id": str(claude.id)},
            {"tenant_id": str(state.demo), "provider_id": str(claude.id)},
        ],
    )
    # A valid pin with a refused routing change: neither is applied.
    await _refused(
        client,
        owner_engine,
        state,
        "provider_not_passed",
        jobs=_jobs(claude, questions=(other, None)),
        pins=[{"tenant_id": str(state.companies[0]), "provider_id": str(claude.id)}],
    )


# --- pins ------------------------------------------------------------------------------------


async def test_pin_repin_and_unpin_a_company(
    client: AsyncClient, owner_engine: AsyncEngine, state: State
) -> None:
    claude = await _provider(owner_engine, kind="claude")
    other = await _provider(owner_engine)
    await _passed(owner_engine, other, "questions", "reading", "tools")
    company = state.companies[0]

    r = await _put(client, pins=[{"tenant_id": str(company), "provider_id": str(claude.id)}])
    assert r.status_code == 200, r.text
    [pin] = [p for p in r.json()["pins"] if p["tenant_id"] == str(company)]
    assert pin["provider_id"] == str(claude.id)
    assert pin["tenant_name"].startswith(f"{PREFIX}company-0")
    assert await _pins(owner_engine, [company]) == {company: claude.id}

    r = await _put(client, pins=[{"tenant_id": str(company), "provider_id": str(other.id)}])
    assert r.status_code == 200, r.text
    assert await _pins(owner_engine, [company]) == {company: other.id}

    r = await _put(client, pins=[{"tenant_id": str(company), "provider_id": None}])
    assert r.status_code == 200, r.text
    assert str(company) not in [p["tenant_id"] for p in r.json()["pins"]]
    assert await _pins(owner_engine, [company]) == {}
    # Unpinning a company that is not pinned changes nothing.
    r = await _put(client, pins=[{"tenant_id": str(company), "provider_id": None}])
    assert r.status_code == 200, r.text

    events = await _events(owner_engine)
    assert [(e.action, e.data) for e in events] == [
        ("ai_routing.changed", {"jobs": [], "pinned": [str(company)], "unpinned": []}),
        ("ai_routing.changed", {"jobs": [], "pinned": [str(company)], "unpinned": []}),
        ("ai_routing.changed", {"jobs": [], "pinned": [], "unpinned": [str(company)]}),
    ]
    assert all(KEY not in json.dumps(e.data) for e in events)


async def test_a_pinned_provider_must_have_passed_every_cited_job(
    client: AsyncClient, owner_engine: AsyncEngine, state: State
) -> None:
    fresh = await _provider(owner_engine)
    questions_only = await _provider(owner_engine)
    await _passed(owner_engine, questions_only, "questions", "links")
    company = str(state.companies[0])
    for provider in (fresh, questions_only):
        await _refused(
            client,
            owner_engine,
            state,
            "provider_not_passed",
            pins=[{"tenant_id": company, "provider_id": str(provider.id)}],
        )


async def test_demo_or_unknown_company_cannot_be_pinned(
    client: AsyncClient, owner_engine: AsyncEngine, state: State
) -> None:
    claude = await _provider(owner_engine, kind="claude")
    await _refused(
        client,
        owner_engine,
        state,
        "demo_company",
        pins=[{"tenant_id": str(state.demo), "provider_id": str(claude.id)}],
    )
    await _refused(
        client,
        owner_engine,
        state,
        "unknown_company",
        pins=[{"tenant_id": str(uuid.uuid4()), "provider_id": str(claude.id)}],
    )
    await _refused(
        client,
        owner_engine,
        state,
        "unknown_provider",
        pins=[{"tenant_id": str(state.companies[0]), "provider_id": str(uuid.uuid4())}],
    )
    company = str(state.companies[0])
    await _refused(
        client,
        owner_engine,
        state,
        "invalid_request",
        pins=[
            {"tenant_id": company, "provider_id": str(claude.id)},
            {"tenant_id": company, "provider_id": None},
        ],
    )


async def test_companies_list_leaves_out_the_demo_company(
    client: AsyncClient, owner_engine: AsyncEngine, state: State
) -> None:
    view = await _get(client)
    listed = {c["tenant_id"]: c["name"] for c in view["companies"]}
    assert str(state.demo) not in listed
    for n, company in enumerate(state.companies):
        assert listed[str(company)].startswith(f"{PREFIX}company-{n}")
    assert set(view["jobs"]) == set(JOBS)


async def test_routed_or_pinned_provider_stays_in_use(
    client: AsyncClient, owner_engine: AsyncEngine, state: State
) -> None:
    claude = await _provider(owner_engine, kind="claude")
    routed = await _provider(owner_engine, kind="claude")
    pinned = await _provider(owner_engine, kind="claude")
    r = await _put(
        client,
        jobs=_jobs(claude, links=(routed, None)),
        pins=[{"tenant_id": str(state.companies[1]), "provider_id": str(pinned.id)}],
    )
    assert r.status_code == 200, r.text
    for provider in (routed, pinned):
        r = await client.delete(f"/platform/ai/providers/{provider.id}", headers=owner())
        assert r.status_code == 409, r.text
        assert r.json()["code"] == "provider_in_use"


async def test_ok_flags_follow_the_providers_state(
    client: AsyncClient, owner_engine: AsyncEngine, state: State
) -> None:
    """Changing a provider's model voids its pass; switching it off turns it off. Only a report."""
    claude = await _provider(owner_engine, kind="claude")
    other = await _provider(owner_engine)
    await _passed(owner_engine, other, "questions", "reading", "tools")
    company = str(state.companies[0])
    r = await _put(
        client,
        jobs=_jobs(claude, questions=(other, claude), links=(other, None)),
        pins=[{"tenant_id": company, "provider_id": str(other.id)}],
    )
    assert r.status_code == 200, r.text
    view = await _get(client)
    assert view["jobs"]["questions"]["primary_ok"] is True
    assert view["jobs"]["links"]["primary_ok"] is True
    [pin] = [p for p in view["pins"] if p["tenant_id"] == company]
    assert pin["ok"] is True

    # A new model: the pass no longer counts on the cited jobs; links needs none.
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update ai_providers set model = 'm2' where id = :i"), {"i": other.id}
        )
    view = await _get(client)
    questions = view["jobs"]["questions"]
    assert (questions["primary_ok"], questions["fallback_ok"]) == (False, True)
    assert view["jobs"]["links"]["primary_ok"] is True
    [pin] = [p for p in view["pins"] if p["tenant_id"] == company]
    assert pin["ok"] is False
    # Nothing was changed by the report.
    assert (await _routing_rows(owner_engine))["questions"] == (other.id, claude.id)
    assert (await _pins(owner_engine, [state.companies[0]])) == {state.companies[0]: other.id}

    # Passed again on the new model: ok again. Then switched off: not ok on any job.
    await _passed(owner_engine, other, "questions", "reading", "tools", model="m2")
    view = await _get(client)
    assert view["jobs"]["questions"]["primary_ok"] is True
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update ai_providers set enabled = false where id = :i"), {"i": other.id}
        )
    view = await _get(client)
    assert view["jobs"]["questions"]["primary_ok"] is False
    assert view["jobs"]["links"]["primary_ok"] is False
    assert view["jobs"]["questions"]["fallback_ok"] is True
    [pin] = [p for p in view["pins"] if p["tenant_id"] == company]
    assert pin["ok"] is False


async def test_platform_company_is_not_listed_or_pinnable(
    client: AsyncClient, owner_engine: AsyncEngine, state: State
) -> None:
    claude = await _provider(owner_engine, kind="claude")
    platform = state.companies[1]
    async with owner_engine.connect() as conn:
        before = await conn.scalar(
            text("select platform_tenant_id from platform_settings where id = 1")
        )
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update platform_settings set platform_tenant_id = :t where id = 1"),
            {"t": platform},
        )
    try:
        view = await _get(client)
        listed = {c["tenant_id"] for c in view["companies"]}
        assert str(platform) not in listed
        assert str(state.companies[0]) in listed
        await _refused(
            client,
            owner_engine,
            state,
            "platform_company",
            pins=[{"tenant_id": str(platform), "provider_id": str(claude.id)}],
        )
    finally:
        async with owner_engine.begin() as conn:
            await conn.execute(
                text("update platform_settings set platform_tenant_id = :t where id = 1"),
                {"t": before},
            )


async def test_routing_view_asks_the_gate_once_per_provider_and_job(
    client: AsyncClient,
    owner_engine: AsyncEngine,
    state: State,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.ai.jobs import GATE_JOB
    from app.ai.router import has_current_pass as real

    other = await _provider(owner_engine)
    await _passed(owner_engine, other, "questions", "reading", "tools")
    extra = [uuid.uuid4() for _ in range(4)]
    async with owner_engine.begin() as conn:
        for tid in extra:
            await conn.execute(
                text("insert into tenants (id, name, country) values (:t, :n, 'SA')"),
                {"t": tid, "n": f"{PREFIX}extra-{tid.hex[:6]}"},
            )
    try:
        claude = await _provider(owner_engine, kind="claude")
        pins = [
            {"tenant_id": str(t), "provider_id": str(other.id)} for t in [*state.companies, *extra]
        ]
        r = await _put(client, jobs=_jobs(claude, questions=(other, None)), pins=pins)
        assert r.status_code == 200, r.text
        calls: list[tuple[uuid.UUID, str]] = []

        async def counting(session: Any, provider: Any, job: Any) -> bool:
            calls.append((provider.id, GATE_JOB[job]))
            return bool(await real(session, provider, job))

        monkeypatch.setattr("app.platform.ai_routing_api.has_current_pass", counting)
        view = await _get(client)
        assert len([p for p in view["pins"] if p["ok"]]) == len(pins)
        assert len(calls) == len(set(calls))  # never twice for the same pair
        assert {c[0] for c in calls} == {other.id}
    finally:
        async with owner_engine.begin() as conn:
            await conn.execute(
                text("delete from ai_company_pins where tenant_id = any(:t)"), {"t": extra}
            )
            await conn.execute(text("delete from tenants where id = any(:t)"), {"t": extra})


# --- the tools check gate -------------------------------------------------------------------


async def test_agent_jobs_need_a_tools_pass_on_a_provider_that_is_not_claude(
    client: AsyncClient, owner_engine: AsyncEngine, state: State
) -> None:
    claude = await _provider(owner_engine, kind="claude")
    other = await _provider(owner_engine)
    await _passed(owner_engine, other, "questions", "reading")  # accuracy only: no tools pass
    for job in sorted(TOOL_JOBS):
        await _refused(
            client,
            owner_engine,
            state,
            "tools_check_required",
            jobs=_jobs(claude, **{job: (other, None)}),
        )
        # The fallback is held to the same rule.
        await _refused(
            client,
            owner_engine,
            state,
            "tools_check_required",
            jobs=_jobs(claude, **{job: (claude, other)}),
        )
    # agent_fast calls no tools and is not cited: any provider that is on will do.
    r = await _put(client, jobs=_jobs(claude, agent_fast=(other, None)))
    assert r.status_code == 200, r.text
    # agent_review calls no tools either: the reading pass is enough.
    r = await _put(client, jobs=_jobs(claude, agent_review=(other, None)))
    assert r.status_code == 200, r.text
    assert r.json()["jobs"]["agent_review"]["tools"] is False

    await _passed(owner_engine, other, "tools")
    jobs = _jobs(claude, agent=(other, claude), agent_review=(other, None))
    r = await _put(client, jobs=jobs)
    assert r.status_code == 200, r.text
    view = r.json()["jobs"]
    assert (view["agent"]["primary_ok"], view["agent"]["tools"]) == (True, True)
    assert view["agent_fast"]["tools"] is False


async def test_the_accuracy_pass_does_not_stand_in_for_the_tools_pass(
    client: AsyncClient, owner_engine: AsyncEngine, state: State
) -> None:
    """A tools pass alone does not make a cited job allowed: ``provider_not_passed`` comes first."""
    claude = await _provider(owner_engine, kind="claude")
    tools_only = await _provider(owner_engine)
    await _passed(owner_engine, tools_only, "tools")
    await _refused(
        client,
        owner_engine,
        state,
        "provider_not_passed",
        jobs=_jobs(claude, agent=(tools_only, None)),
    )


async def test_a_failed_or_out_of_date_tools_result_does_not_count(
    client: AsyncClient, owner_engine: AsyncEngine, state: State
) -> None:
    claude = await _provider(owner_engine, kind="claude")
    other = await _provider(owner_engine)
    await _passed(owner_engine, other, "questions", "reading")
    await _passed(owner_engine, other, "tools", passed=False)
    jobs = _jobs(claude, agent=(other, None))
    await _refused(client, owner_engine, state, "tools_check_required", jobs=jobs)
    # Passed on another model: not current.
    await _passed(owner_engine, other, "tools", model="other-model")
    await _refused(client, owner_engine, state, "tools_check_required", jobs=jobs)
    # An older tools version: not current either.
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "insert into ai_eval_results (provider_id, model, job, prompt_version, score, "
                "passed, base_url) values (:p, 'm1', 'tools', 'old', 1, true, "
                "(select base_url from ai_providers where id = :p))"
            ),
            {"p": other.id},
        )
    await _refused(client, owner_engine, state, "tools_check_required", jobs=jobs)
    # The latest result is a current pass: allowed.
    await _passed(owner_engine, other, "tools")
    r = await _put(client, jobs=jobs)
    assert r.status_code == 200, r.text


async def test_a_pin_needs_the_tools_pass_too(
    client: AsyncClient, owner_engine: AsyncEngine, state: State
) -> None:
    other = await _provider(owner_engine)
    await _passed(owner_engine, other, "questions", "reading")
    company = str(state.companies[0])
    pin = [{"tenant_id": company, "provider_id": str(other.id)}]
    await _refused(client, owner_engine, state, "tools_check_required", pins=pin)
    await _passed(owner_engine, other, "tools")
    r = await _put(client, pins=pin)
    assert r.status_code == 200, r.text
    assert [p["ok"] for p in r.json()["pins"] if p["tenant_id"] == company] == [True]
    # The report follows a later fail: only a report, the pin stays.
    await _passed(owner_engine, other, "tools", passed=False)
    view = await _get(client)
    assert [p["ok"] for p in view["pins"] if p["tenant_id"] == company] == [False]
    assert [p["provider_id"] for p in view["pins"] if p["tenant_id"] == company] == [str(other.id)]


async def test_the_view_reports_a_stored_agent_choice_without_a_tools_pass(
    client: AsyncClient, owner_engine: AsyncEngine, state: State
) -> None:
    claude = await _provider(owner_engine, kind="claude")
    other = await _provider(owner_engine)
    await _passed(owner_engine, other, "questions", "reading", "tools")
    r = await _put(client, jobs=_jobs(claude, agent=(other, None)))
    assert r.status_code == 200, r.text
    await _passed(owner_engine, other, "tools", passed=False)
    view = await _get(client)
    assert view["jobs"]["agent"]["primary_ok"] is False
    assert view["jobs"]["agent_review"]["primary_ok"] is True  # still on Claude
    assert view["jobs"]["reading"]["primary_ok"] is True


# --- BINA_AI_BACKEND=claude: routing and pins are not used --------------------------------


@pytest.fixture
def claude_mode(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("BINA_AI_BACKEND", "claude")
    monkeypatch.setenv("BINA_ANTHROPIC_API_KEY", "sk-ant-api03-mode-test-not-a-real-key-0000")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.mark.usefixtures("claude_mode")
async def test_claude_mode_refuses_routing_and_pins_and_changes_nothing(
    client: AsyncClient, owner_engine: AsyncEngine, state: State
) -> None:
    claude = await _provider(owner_engine, kind="claude")
    routing = await _routing_rows(owner_engine)
    pins = await _pins(owner_engine, state.companies)
    events = await _events(owner_engine)
    for body in (
        {"jobs": _jobs(claude)},
        {"pins": [{"tenant_id": str(state.companies[0]), "provider_id": str(claude.id)}]},
    ):
        r = await _put(client, **body)
        assert (r.status_code, r.json()["code"]) == (409, "routing_not_active"), r.text
    assert await _routing_rows(owner_engine) == routing
    assert await _pins(owner_engine, state.companies) == pins
    assert await _events(owner_engine) == events
    assert (await client.get(ROUTING, headers=owner())).status_code == 200  # reading is fine
