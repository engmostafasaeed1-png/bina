from uuid import uuid4

from pydantic import SecretStr

from app.ai.claude_backend import ClaudeBackend
from app.ai.fake_backend import FakeBackend
from app.ai.gateway import get_backend
from app.ai.types import AnswerPart, AskRequest, AskResult, SourceDocument
from app.config import Settings


def _settings(backend: str) -> Settings:
    return Settings(
        database_url="postgresql://x",
        database_owner_url="postgresql://x",
        s3_access_key="a",
        s3_secret_key=SecretStr("s"),
        anthropic_api_key=SecretStr("key"),
        ai_backend=backend,  # type: ignore[arg-type]
        edition="saas",
    )


def test_get_backend_selects_by_setting() -> None:
    assert isinstance(get_backend(_settings("fake")), FakeBackend)
    assert isinstance(get_backend(_settings("claude")), ClaudeBackend)


async def test_fake_default_cites_page_one_of_first_document() -> None:
    doc = SourceDocument(document_id=uuid4(), title="A", pdf_bytes=b"")
    result = await FakeBackend().ask(AskRequest("q", [doc], "i"))
    assert result.status == "answered"
    cit = result.parts[0].citations[0]
    assert (cit.document_id, cit.start_page, cit.end_page) == (doc.document_id, 1, 1)


async def test_fake_returns_scripted_result() -> None:
    scripted = AskResult("answered", [AnswerPart("scripted", [])], "fake", 1, 2)
    result = await FakeBackend({"q": scripted}).ask(AskRequest("q", [], "i"))
    assert result is scripted
