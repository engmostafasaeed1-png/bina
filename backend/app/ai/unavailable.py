"""The backend a company gets when it may not use the AI: every call fails closed, with a code.

The code goes straight into ``error_code`` (there is no separate reason field), so the subject
row, the question or the links job shows why in the user's language. These codes are final:
retrying cannot help until the platform owner changes the AI settings.

``AI_NOT_AVAILABLE_CODES`` are the codes that end a links job at once (``LinkErrorCode``). The
router adds two more set-up codes of its own (``ROUTING_CODES``): the company's provider is
switched off, or it has not passed the accuracy test for a cited job.
"""

from collections.abc import AsyncGenerator
from typing import Final

from app.ai.types import (
    AskRequest,
    AskResult,
    ConverseError,
    ConverseEvent,
    ConverseRequest,
    ExtractRequest,
    ExtractResult,
    MatchRequest,
    MatchResult,
    ResearchRequest,
    ResearchResult,
)

NO_AI_KEY: Final = "no_ai_key"
AI_OFF: Final = "ai_off"
SPEND_CAP_REACHED: Final = "spend_cap_reached"
AI_NOT_AVAILABLE_CODES: Final = frozenset({NO_AI_KEY, AI_OFF, SPEND_CAP_REACHED})
PROVIDER_OFF: Final = "provider_off"
PROVIDER_NOT_PASSED: Final = "provider_not_passed"
ROUTING_CODES: Final = frozenset({PROVIDER_OFF, PROVIDER_NOT_PASSED})
# The transient code (a provider could not be reached); not a set-up code.
AI_UNAVAILABLE: Final = "ai_unavailable"

# English fallback sentences; the screens say each code in the user's language.
MESSAGES: Final = {
    NO_AI_KEY: "AI is not set up for this company.",
    AI_OFF: "AI is switched off for this company.",
    SPEND_CAP_REACHED: "This month's AI spend limit is reached.",
    PROVIDER_OFF: "The AI provider for this work is switched off.",
    PROVIDER_NOT_PASSED: "The AI provider for this work has not passed the accuracy test.",
}
MODEL: Final = "unavailable"  # no model was called


class UnavailableBackend:
    """Answers every call with ``status="error"`` and ``error_code=code``; calls no model."""

    def __init__(self, code: str) -> None:
        if code not in AI_NOT_AVAILABLE_CODES | ROUTING_CODES:
            raise ValueError(f"unknown unavailable code {code!r}")
        self.code = code

    async def aclose(self) -> None:
        """Nothing to release."""

    async def ask(self, req: AskRequest) -> AskResult:
        return AskResult("error", [], MODEL, 0, 0, MESSAGES[self.code], self.code)

    async def extract(self, req: ExtractRequest) -> ExtractResult:
        return ExtractResult("error", [], 0, MODEL, 0, 0, self.code)

    async def match(self, req: MatchRequest) -> MatchResult:
        return MatchResult("error", [], MODEL, 0, 0, self.code)

    async def research(self, req: ResearchRequest) -> ResearchResult:
        return ResearchResult("error", [], MODEL, 0, 0, self.code)

    async def converse(self, req: ConverseRequest) -> AsyncGenerator[ConverseEvent, None]:
        yield ConverseError(self.code)
