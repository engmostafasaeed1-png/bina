"""Where an answer came from: a question records the provider and how its quotes were checked.

The question goes through the real router (``RoutingBackend``) to a company pinned to a
provider row; the ``openai_compatible`` provider is ``StubProvider`` (an ``httpx.MockTransport``,
no network) and the Claude provider a stub backend. Pins are per company, so the shared routing
rows are never touched. This file's providers are named ``t6q-...`` and removed afterwards.
"""

import uuid
from collections.abc import AsyncGenerator, AsyncIterator, Iterator
from typing import Any

import httpx
import pytest
import pytest_asyncio
from cryptography.fernet import Fernet
from fpdf import FPDF
from httpx import ASGITransport
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.ai.jobs import QV_PROMPT_VERSION
from app.ai.router import ProviderClients, RoutingBackend, build_backend
from app.ai.types import (
    AnswerPart,
    AskRequest,
    AskResult,
    Citation,
    ConverseEvent,
    ConverseRequest,
    ExtractRequest,
    ExtractResult,
    MatchRequest,
    MatchResult,
    ModelBackend,
    ResearchRequest,
    ResearchResult,
)
from app.config import get_settings
from app.documents.router import get_object_store
from app.documents.storage import ObjectStore
from app.main import create_app
from app.platform.models import AiProvider
from app.platform.secrets import encrypt
from app.qa.router import get_model_backend
from tests.ai.stub_provider import StubProvider, chat, status
from tests.jwt_helpers import make_token

pytestmark = pytest.mark.usefixtures("oidc_patched", "secrets_key", "platform_row", "cleanup")

PREFIX = "t6q-"
KEY = "sk-t6q-provider-key-NEVER-SHOWN-0001"
P1 = "Clause 1. The Contractor shall complete the Works within 365 days of the Commencement Date."
P2 = "Clause 2. The Employer shall pay each interim certificate within 56 days of receipt."
Q2 = "The Employer shall pay each interim certificate within 56 days"
QUESTION = "When must the Employer pay?"


@pytest.fixture
def secrets_key(oidc_patched: None, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("BINA_SECRETS_KEY", Fernet.generate_key().decode())
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest_asyncio.fixture
async def platform_row(owner_engine: AsyncEngine) -> AsyncIterator[None]:
    """AI on with room under the cap; the shared settings row is put back afterwards."""
    async with owner_engine.connect() as conn:
        before = (
            await conn.execute(
                text("select enabled, monthly_cap_usd from platform_settings where id = 1")
            )
        ).one()
    async with owner_engine.begin() as conn:
        await conn.execute(
            text(
                "update platform_settings set enabled = true, monthly_cap_usd = "
                "(select coalesce(sum(usd_estimate), 0) + 1000 from ai_usage) where id = 1"
            )
        )
    yield
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("update platform_settings set enabled = :e, monthly_cap_usd = :c where id = 1"),
            {"e": before.enabled, "c": before.monthly_cap_usd},
        )


@pytest_asyncio.fixture
async def cleanup(owner_engine: AsyncEngine, tenants: list[uuid.UUID]) -> AsyncIterator[None]:
    yield
    p = {"p": f"{PREFIX}%"}
    ids = "(select id from ai_providers where name like :p)"
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("delete from ai_company_pins where tenant_id = any(:t)"), {"t": tenants}
        )
        await conn.execute(text("delete from ai_usage where tenant_id = any(:t)"), {"t": tenants})
        await conn.execute(text(f"delete from ai_eval_results where provider_id in {ids}"), p)
        await conn.execute(text("delete from ai_providers where name like :p"), p)


def _pdf() -> bytes:
    pdf = FPDF(format="A4")
    pdf.set_font("Helvetica", size=10)
    for page in (P1, P2):
        pdf.add_page()
        pdf.multi_cell(0, 6, page)
    return bytes(pdf.output())


async def _pinned_provider(owner_engine: AsyncEngine, tenant: uuid.UUID, kind: str) -> str:
    """A provider of ``kind`` that passed every cited job, with ``tenant`` pinned to it."""
    name = f"{PREFIX}{uuid.uuid4().hex[:10]}"
    async with owner_engine.begin() as conn:
        pid = (
            await conn.execute(
                text(
                    "insert into ai_providers (name, kind, base_url, model, api_key_encrypted, "
                    "price_in_usd, price_out_usd, context_tokens, enabled) "
                    "values (:n, :k, :u, 'm1', :key, 1, 2, 100000, true) returning id"
                ),
                {
                    "n": name,
                    "k": kind,
                    "u": None if kind == "claude" else "http://localhost:11434/v1",
                    "key": encrypt(KEY),
                },
            )
        ).scalar_one()
        for job in ("questions", "reading"):
            await conn.execute(
                text(
                    "insert into ai_eval_results (provider_id, model, job, prompt_version, score, "
                    "passed, base_url) values (:p, 'm1', :j, :v, 0.99, true, "
                    "(select base_url from ai_providers where id = :p))"
                ),
                {"p": pid, "j": job, "v": QV_PROMPT_VERSION},
            )
        await conn.execute(
            text("insert into ai_company_pins (tenant_id, provider_id) values (:t, :p)"),
            {"t": tenant, "p": pid},
        )
    return name


class NativeClaude:
    """Stands in for ``ClaudeBackend``: an answer cited by the provider's own citations."""

    async def ask(self, req: AskRequest) -> AskResult:
        doc = req.documents[0]
        citation = Citation(doc.document_id, doc.title, 2, 2, Q2)
        part = AnswerPart("Within 56 days.", [citation])
        return AskResult("answered", [part], "claude-test", 10, 5, verification="native")

    async def extract(self, req: ExtractRequest) -> ExtractResult:
        raise NotImplementedError

    async def match(self, req: MatchRequest) -> MatchResult:
        raise NotImplementedError

    async def research(self, req: ResearchRequest) -> ResearchResult:
        raise NotImplementedError

    async def converse(self, req: ConverseRequest) -> AsyncGenerator[ConverseEvent, None]:
        raise NotImplementedError
        yield  # makes this an async generator


def _client(store: ObjectStore, backend: ModelBackend) -> httpx.AsyncClient:
    app = create_app()
    app.dependency_overrides[get_object_store] = lambda: store
    app.dependency_overrides[get_model_backend] = lambda: backend
    return httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


def _auth(tenant: uuid.UUID) -> dict[str, str]:
    return {"Authorization": f"Bearer {make_token(tenant, ['contracts_manager'])}"}


async def _ask(client: httpx.AsyncClient, tenant: uuid.UUID) -> dict[str, Any]:
    up = await client.post(
        "/documents",
        headers=_auth(tenant),
        data={"title": "Main contract", "kind": "contract"},
        files={"file": ("c.pdf", _pdf(), "application/pdf")},
    )
    assert up.status_code == 201, up.text
    r = await client.post(
        f"/documents/{up.json()['id']}/questions",
        headers=_auth(tenant),
        json={"question": QUESTION},
    )
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


async def _row(owner_engine: AsyncEngine, question_id: str) -> Any:
    async with owner_engine.connect() as conn:
        return (
            await conn.execute(
                text("select status, ai_provider, ai_verification from questions where id = :i"),
                {"i": question_id},
            )
        ).one()


def _stub_router(tenant: uuid.UUID, stub: StubProvider) -> RoutingBackend:
    def build(provider: AiProvider, api_key: str | None) -> ModelBackend:
        return build_backend(provider, api_key, transport=stub.transport())

    return RoutingBackend(tenant, ProviderClients(build=build))


async def test_answer_through_another_provider_records_quotes(
    store: ObjectStore, tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = tenants[0]
    name = await _pinned_provider(owner_engine, tenant, "openai_compatible")
    stub = StubProvider(chat(f"The Employer pays within 56 days.\n@@quote 1 2 {Q2}"))
    async with _client(store, _stub_router(tenant, stub)) as client:
        body = await _ask(client, tenant)
    assert body["status"] == "answered", body
    assert (body["ai_provider"], body["ai_verification"]) == (name, "quotes")
    assert body["parts"][0]["citations"][0]["cited_text"] == Q2
    row = await _row(owner_engine, body["id"])
    assert (row.status, row.ai_provider, row.ai_verification) == ("answered", name, "quotes")
    assert len(stub.requests) == 1


async def test_answer_by_claude_records_native(
    store: ObjectStore, tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = tenants[0]
    name = await _pinned_provider(owner_engine, tenant, "claude")
    router = RoutingBackend(tenant, ProviderClients(build=lambda p, k: NativeClaude()))
    async with _client(store, router) as client:
        body = await _ask(client, tenant)
    assert body["status"] == "answered", body
    assert (body["ai_provider"], body["ai_verification"]) == (name, "native")
    row = await _row(owner_engine, body["id"])
    assert (row.ai_provider, row.ai_verification) == (name, "native")


async def test_failed_answer_records_no_provider(
    store: ObjectStore, tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = tenants[0]
    await _pinned_provider(owner_engine, tenant, "openai_compatible")
    stub = StubProvider(status(500))
    async with _client(store, _stub_router(tenant, stub)) as client:
        body = await _ask(client, tenant)
    assert body["status"] == "error", body
    assert (body["ai_provider"], body["ai_verification"]) == (None, None)
    row = await _row(owner_engine, body["id"])
    assert (row.ai_provider, row.ai_verification) == (None, None)


class UncitedClaude:
    """The provider finished, but the answer carries no citation: the question ends no_source."""

    async def ask(self, req: AskRequest) -> AskResult:
        return AskResult(
            "answered",
            [AnswerPart("Within 56 days.", [])],
            "claude-test",
            10,
            5,
            verification="native",
        )

    async def extract(self, req: ExtractRequest) -> ExtractResult:
        raise NotImplementedError

    async def match(self, req: MatchRequest) -> MatchResult:
        raise NotImplementedError

    async def research(self, req: ResearchRequest) -> ResearchResult:
        raise NotImplementedError

    async def converse(self, req: ConverseRequest) -> AsyncGenerator[ConverseEvent, None]:
        raise NotImplementedError
        yield  # makes this an async generator


async def test_no_source_answer_records_no_provider(
    store: ObjectStore, tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = tenants[0]
    await _pinned_provider(owner_engine, tenant, "claude")
    router = RoutingBackend(tenant, ProviderClients(build=lambda p, k: UncitedClaude()))
    async with _client(store, router) as client:
        body = await _ask(client, tenant)
    assert body["status"] == "no_source", body
    assert (body["ai_provider"], body["ai_verification"]) == (None, None)
    row = await _row(owner_engine, body["id"])
    assert (row.status, row.ai_provider, row.ai_verification) == ("no_source", None, None)
