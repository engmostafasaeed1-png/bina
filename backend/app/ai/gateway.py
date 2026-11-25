from typing import Protocol

from app.ai.claude_backend import ClaudeBackend
from app.ai.fake_backend import FakeBackend
from app.ai.types import (
    AskRequest,
    AskResult,
    ExtractRequest,
    ExtractResult,
    MatchRequest,
    MatchResult,
)
from app.config import Settings


class ModelBackend(Protocol):
    async def ask(self, req: AskRequest) -> AskResult: ...

    async def extract(self, req: ExtractRequest) -> ExtractResult: ...

    async def match(self, req: MatchRequest) -> MatchResult: ...


def get_backend(settings: Settings) -> ModelBackend:
    if settings.ai_backend == "claude":
        return ClaudeBackend(api_key=settings.anthropic_api_key.get_secret_value())
    return FakeBackend()
