"""Ask-a-document API tests: real tokens, Postgres and S3; only the model backend is faked."""

import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio
from httpx import ASGITransport
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app import main
from app.ai.fake_backend import FakeBackend
from app.ai.gateway import FixedBackends
from app.ai.types import AnswerPart, AskRequest, AskResult, Citation
from app.db import get_engine
from app.documents.router import get_object_store
from app.documents.storage import ObjectStore
from app.main import create_app
from app.qa.prompts import SYSTEM_INSTRUCTIONS
from app.qa.router import get_model_backend
from tests.jwt_helpers import make_token

pytestmark = pytest.mark.usefixtures("oidc_patched")

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
MSG_NO_SOURCE = "No source found in this document."
MSG_REFUSED = (
    "This question can't be answered by the AI. Rephrase it or ask a contracts specialist."
)
MSG_UNAVAILABLE = "The AI service is unavailable. Try again in a few minutes."
MSG_STORAGE = "This document can't be opened right now. Try again in a few minutes."


def auth(tenant: uuid.UUID) -> dict[str, str]:
    return {"Authorization": f"Bearer {make_token(tenant, ['contracts_manager'])}"}


@pytest.fixture
def backend() -> FakeBackend:
    return FakeBackend()


def make_client(store: ObjectStore, backend: Any) -> httpx.AsyncClient:
    app = create_app()
    app.dependency_overrides[get_object_store] = lambda: store
    app.dependency_overrides[get_model_backend] = lambda: backend
    return httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


@pytest_asyncio.fixture
async def client(store: ObjectStore, backend: FakeBackend) -> AsyncIterator[httpx.AsyncClient]:
    async with make_client(store, backend) as c:
        yield c


async def upload(client: httpx.AsyncClient, tenant: uuid.UUID, fixture: str) -> dict[str, Any]:
    response = await client.post(
        "/documents",
        headers=auth(tenant),
        data={"title": "Main contract", "kind": "contract"},
        files={"file": ("c.pdf", (FIXTURES / fixture).read_bytes(), "application/pdf")},
    )
    assert response.status_code == 201
    body: dict[str, Any] = response.json()
    return body


async def ask(
    client: httpx.AsyncClient, tenant: uuid.UUID, document_id: str, question: str
) -> httpx.Response:
    return await client.post(
        f"/documents/{document_id}/questions",
        headers=auth(tenant),
        json={"question": question},
    )


def cited(document_id: str, answer: str = "Answer.") -> AskResult:
    citation = Citation(
        document_id=uuid.UUID(document_id),
        document_title="Main contract",
        start_page=2,
        end_page=3,
        cited_text="Liquidated damages are 0.1% per day.",
    )
    return AskResult(
        status="answered",
        parts=[AnswerPart(text=answer, citations=[citation])],
        model="fake-model",
        input_tokens=120,
        output_tokens=30,
    )


async def question_rows(owner_engine: AsyncEngine, tenant: uuid.UUID) -> list[Any]:
    async with owner_engine.connect() as conn:
        result = await conn.execute(
            text("select * from questions where tenant_id = :t order by asked_at"), {"t": tenant}
        )
        return list(result.mappings())


async def audit_rows(owner_engine: AsyncEngine, tenant: uuid.UUID) -> list[Any]:
    async with owner_engine.connect() as conn:
        result = await conn.execute(
            text(
                "select * from audit_events where tenant_id = :t and action = 'document.question'"
            ),
            {"t": tenant},
        )
        return list(result.mappings())


async def test_answer_with_citations_is_returned_and_stored(
    client: httpx.AsyncClient,
    backend: FakeBackend,
    tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
) -> None:
    tenant = tenants[0]
    doc = await upload(client, tenant, "contract_en.pdf")
    backend.script["What are the damages?"] = cited(doc["id"], "0.1% per day.")

    response = await ask(client, tenant, doc["id"], "What are the damages?")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "answered"
    assert body["message"] is None
    assert body["code"] is None
    assert body["parts"] == [
        {
            "text": "0.1% per day.",
            "citations": [
                {
                    "document_id": doc["id"],
                    "document_title": "Main contract",
                    "start_page": 2,
                    "end_page": 3,
                    "cited_text": "Liquidated damages are 0.1% per day.",
                }
            ],
        }
    ]
    [row] = await question_rows(owner_engine, tenant)
    assert str(row["id"]) == body["id"]
    assert str(row["document_id"]) == doc["id"]
    assert row["asked_by"] == "user-123"
    assert row["question"] == "What are the damages?"
    assert row["status"] == "answered"
    assert row["model"] == "fake-model"
    assert (row["input_tokens"], row["output_tokens"]) == (120, 30)
    assert row["answer"]["parts"][0]["text"] == "0.1% per day."
    assert row["answer"]["parts"][0]["citations"][0]["start_page"] == 2
    [audit] = await audit_rows(owner_engine, tenant)
    assert audit["outcome"] == "ok"
    assert audit["target_type"] == "document"
    assert audit["target_id"] == doc["id"]
    assert audit["data"] == {
        "question_id": body["id"],
        "status": "answered",
        "model": "fake-model",
        "input_tokens": 120,
        "output_tokens": 30,
    }


async def test_answer_without_citations_becomes_no_source(
    client: httpx.AsyncClient,
    backend: FakeBackend,
    tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
) -> None:
    tenant = tenants[0]
    doc = await upload(client, tenant, "contract_en.pdf")
    backend.script["Who won the cup?"] = AskResult(
        status="answered",
        parts=[AnswerPart(text="Probably the home team.", citations=[])],
        model="fake-model",
        input_tokens=10,
        output_tokens=5,
    )

    response = await ask(client, tenant, doc["id"], "Who won the cup?")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "no_source"
    assert body["message"] == MSG_NO_SOURCE
    assert body["code"] is None
    assert body["parts"] == []
    [row] = await question_rows(owner_engine, tenant)
    assert row["status"] == "no_source"
    assert row["answer"]["parts"][0]["text"] == "Probably the home team."
    assert (row["input_tokens"], row["output_tokens"]) == (10, 5)
    [audit] = await audit_rows(owner_engine, tenant)
    assert audit["outcome"] == "ok"
    assert audit["data"]["status"] == "no_source"


async def test_refusal_returns_refused_message_and_audits_refused(
    client: httpx.AsyncClient,
    backend: FakeBackend,
    tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
) -> None:
    tenant = tenants[0]
    doc = await upload(client, tenant, "contract_en.pdf")
    backend.script["Bad?"] = AskResult(
        status="refused", parts=[], model="fake-model", input_tokens=4, output_tokens=0
    )

    response = await ask(client, tenant, doc["id"], "Bad?")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "refused"
    assert body["message"] == MSG_REFUSED
    assert body["parts"] == []
    [row] = await question_rows(owner_engine, tenant)
    assert row["status"] == "refused"
    [audit] = await audit_rows(owner_engine, tenant)
    assert audit["outcome"] == "refused"
    assert "Bad?" not in str(audit["data"])


async def test_backend_error_returns_error_and_audits_failed(
    client: httpx.AsyncClient,
    backend: FakeBackend,
    tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
) -> None:
    tenant = tenants[0]
    doc = await upload(client, tenant, "contract_en.pdf")
    backend.script["Down?"] = AskResult(
        status="error",
        parts=[],
        model="fake-model",
        input_tokens=0,
        output_tokens=0,
        error_message="Custom outage text.",
    )

    response = await ask(client, tenant, doc["id"], "Down?")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "error"
    assert body["message"] == "Custom outage text."
    assert body["code"] is None  # no code: the UI falls back to the message
    assert body["parts"] == []
    [row] = await question_rows(owner_engine, tenant)
    assert row["status"] == "error"
    [audit] = await audit_rows(owner_engine, tenant)
    assert audit["outcome"] == "failed"


async def test_error_without_message_uses_default_text(
    client: httpx.AsyncClient, backend: FakeBackend, tenants: list[uuid.UUID]
) -> None:
    doc = await upload(client, tenants[0], "contract_en.pdf")
    backend.script["Down?"] = AskResult(
        status="error", parts=[], model="m", input_tokens=0, output_tokens=0
    )

    body = (await ask(client, tenants[0], doc["id"], "Down?")).json()

    assert body["message"] == MSG_UNAVAILABLE
    assert body["code"] == "ai_unavailable"


async def test_error_code_is_returned_and_stored(
    client: httpx.AsyncClient,
    backend: FakeBackend,
    tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
) -> None:
    doc = await upload(client, tenants[0], "contract_en.pdf")
    message = (
        "This document is too large or complex for the AI to read. Split it into smaller PDFs."
    )
    backend.script["Big?"] = AskResult(
        status="error",
        parts=[],
        model="m",
        input_tokens=0,
        output_tokens=0,
        error_message=message,
        error_code="document_too_large",
    )

    body = (await ask(client, tenants[0], doc["id"], "Big?")).json()

    assert (body["status"], body["code"], body["message"]) == (
        "error",
        "document_too_large",
        message,
    )
    [row] = await question_rows(owner_engine, tenants[0])
    assert row["answer"]["code"] == "document_too_large"


class ExplodingBackend:
    async def ask(self, req: AskRequest) -> AskResult:
        raise RuntimeError("socket exploded")


async def test_backend_exception_is_an_error_answer_not_a_500(
    store: ObjectStore, tenants: list[uuid.UUID], owner_engine: AsyncEngine
) -> None:
    tenant = tenants[0]
    async with make_client(store, ExplodingBackend()) as c:
        doc = await upload(c, tenant, "contract_en.pdf")
        response = await ask(c, tenant, doc["id"], "Anything?")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "error"
    assert body["message"] == MSG_UNAVAILABLE
    assert body["code"] == "ai_unavailable"
    [row] = await question_rows(owner_engine, tenant)
    assert row["status"] == "error"
    assert row["model"] is None
    [audit] = await audit_rows(owner_engine, tenant)
    assert audit["outcome"] == "failed"


async def test_arabic_question_is_passed_through_unchanged(
    client: httpx.AsyncClient, backend: FakeBackend, tenants: list[uuid.UUID]
) -> None:
    doc = await upload(client, tenants[0], "contract_en.pdf")
    question = "ما هي غرامة التأخير في هذا العقد؟"

    response = await ask(client, tenants[0], doc["id"], f"  {question}\n")

    assert response.status_code == 200
    [req] = backend.requests
    assert req.question == question
    assert "language of the question" in req.instructions
    assert req.instructions == SYSTEM_INSTRUCTIONS


async def test_scanned_pdf_is_sent_as_pdf(
    client: httpx.AsyncClient, backend: FakeBackend, tenants: list[uuid.UUID]
) -> None:
    doc = await upload(client, tenants[0], "contract_ar_scanned.pdf")
    assert doc["has_text_layer"] is False

    response = await ask(client, tenants[0], doc["id"], "ما مدة العقد؟")

    assert response.status_code == 200
    [req] = backend.requests
    [source] = req.documents
    assert str(source.document_id) == doc["id"]
    assert source.title == "Main contract"
    assert source.pdf_bytes == (FIXTURES / "contract_ar_scanned.pdf").read_bytes()


async def test_other_tenants_document_returns_404(
    client: httpx.AsyncClient,
    backend: FakeBackend,
    tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
) -> None:
    doc = await upload(client, tenants[0], "contract_en.pdf")

    other = await ask(client, tenants[1], doc["id"], "Anything?")
    missing = await ask(client, tenants[1], str(uuid.uuid4()), "Anything?")

    assert other.status_code == 404
    assert other.json() == missing.json() == {"detail": "Document not found."}
    assert backend.requests == []
    assert await question_rows(owner_engine, tenants[1]) == []
    assert await audit_rows(owner_engine, tenants[1]) == []


@pytest.mark.parametrize("question", ["x" * 2001, "", "   \n\t "])
async def test_question_over_2000_chars_or_blank_is_422(
    client: httpx.AsyncClient,
    backend: FakeBackend,
    tenants: list[uuid.UUID],
    question: str,
) -> None:
    doc = await upload(client, tenants[0], "contract_en.pdf")

    response = await ask(client, tenants[0], doc["id"], question)

    assert response.status_code == 422
    assert backend.requests == []


async def test_question_of_exactly_2000_chars_is_accepted(
    client: httpx.AsyncClient, tenants: list[uuid.UUID]
) -> None:
    doc = await upload(client, tenants[0], "contract_en.pdf")

    assert (await ask(client, tenants[0], doc["id"], "x" * 2000)).status_code == 200


async def test_requires_sign_in(client: httpx.AsyncClient) -> None:
    response = await client.post(f"/documents/{uuid.uuid4()}/questions", json={"question": "q"})

    assert response.status_code == 401


class PoolProbeBackend(FakeBackend):
    """Records how many database connections are checked out while the model call runs."""

    checked_out: int | None = None

    async def ask(self, req: AskRequest) -> AskResult:
        self.checked_out = get_engine().sync_engine.pool.checkedout()  # type: ignore[attr-defined]
        return await super().ask(req)


async def test_no_database_connection_is_held_during_the_model_call(
    store: ObjectStore, tenants: list[uuid.UUID]
) -> None:
    probe = PoolProbeBackend()
    async with make_client(store, probe) as c:
        doc = await upload(c, tenants[0], "contract_en.pdf")
        response = await ask(c, tenants[0], doc["id"], "Anything?")

    assert response.status_code == 200
    assert probe.checked_out == 0


class BrokenStore:
    async def get(self, key: str) -> bytes:
        raise ConnectionError("s3 is down")


async def test_storage_failure_is_a_failed_question_and_backend_is_not_called(
    store: ObjectStore,
    backend: FakeBackend,
    tenants: list[uuid.UUID],
    owner_engine: AsyncEngine,
) -> None:
    tenant = tenants[0]
    app = create_app()
    app.dependency_overrides[get_object_store] = lambda: store
    app.dependency_overrides[get_model_backend] = lambda: backend
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        doc = await upload(c, tenant, "contract_en.pdf")
        app.dependency_overrides[get_object_store] = lambda: BrokenStore()
        response = await ask(c, tenant, doc["id"], "Anything?")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "error"
    assert body["message"] == MSG_STORAGE
    assert body["code"] == "storage_unavailable"
    assert body["parts"] == []
    assert backend.requests == []
    [row] = await question_rows(owner_engine, tenant)
    assert row["status"] == "error"
    assert row["model"] is None
    [audit] = await audit_rows(owner_engine, tenant)
    assert audit["outcome"] == "failed"
    assert audit["data"]["question_id"] == body["id"]


async def test_lifespan_builds_one_backend_and_closes_it(monkeypatch: pytest.MonkeyPatch) -> None:
    closed: list[bool] = []

    class Closing(FakeBackend):
        async def aclose(self) -> None:
            closed.append(True)

    class StubStore:
        async def ensure_bucket(self) -> None: ...

        async def aclose(self) -> None: ...

    monkeypatch.setattr(ObjectStore, "from_settings", classmethod(lambda cls: StubStore()))
    monkeypatch.setattr(main, "make_backends", lambda settings: FixedBackends(Closing()))

    async def role_ok(engine: object) -> None: ...

    monkeypatch.setattr(main, "check_runtime_role", role_ok)  # covered in test_db_safety.py
    app = create_app()
    async with app.router.lifespan_context(app):
        assert isinstance(app.state.backends, FixedBackends)
        assert isinstance(app.state.backends.backend, Closing)
        assert closed == []
    assert closed == [True]
