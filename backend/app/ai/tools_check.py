"""The tools check: can a provider call a tool and answer from its result? (eval job ``tools``)

Each case is a two-turn conversation with one tool, ``get_rate(item)``, which returns a fixed
rate. A case passes when the model's first turn calls ``get_rate`` with the case's item (and
nothing else), and its second turn, given the result, ends normally with an answer that
states the rate. The check passes only when every case passes.

This is the shared core. The command line (``python -m evals.tools.run``) and the console's
"Run tools check" button (``app.platform.ai_tools_check_api``) both run it, so the router's gate
reads the same kind of result whichever way it was made. Nothing here prints or stores.
"""

import json
import re
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Final

from app.ai.types import (
    AskRequest,
    AskResult,
    ConverseError,
    ConverseEvent,
    ConverseMessage,
    ConverseRequest,
    ExtractRequest,
    ExtractResult,
    MatchRequest,
    MatchResult,
    ModelBackend,
    ResearchRequest,
    ResearchResult,
    TextDelta,
    ToolCall,
    ToolCallEvent,
    ToolResult,
    ToolSpec,
    TurnEnd,
)

TASK: Final = "agent_turn"  # names the calls in logs; a check writes no usage rows
SYSTEM: Final = (
    "You help a quantity surveyor. Look figures up with the tools you are given; never guess "
    "a rate. Answer in one short sentence."
)
GET_RATE: Final = ToolSpec(
    name="get_rate",
    description="The agreed unit rate of one bill item, by its item code.",
    input_schema={
        "type": "object",
        "properties": {"item": {"type": "string", "description": "The item code, e.g. A-1"}},
        "required": ["item"],
        "additionalProperties": False,
    },
)
# A rough size of one case (two turns) for the cost estimate shown before a provider run.
ESTIMATED_INPUT_TOKENS_PER_CASE: Final = 1200
ESTIMATED_OUTPUT_TOKENS_PER_CASE: Final = 300
MAX_TOKENS: Final = 1024
# The most a console run may take, all cases together.
RUN_TIMEOUT_SECONDS: Final = 120

_ARABIC_DIGITS: Final = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_NUMBER: Final = re.compile(r"\d+(?:\.\d+)?")


@dataclass(frozen=True)
class ToolCase:
    id: str
    question: str
    item: str
    rate: str  # a decimal string; the answer must state this number


CASES: Final[tuple[ToolCase, ...]] = (
    ToolCase(
        id="rate_en",
        question="What is the agreed unit rate for item C-104? Look it up, then tell me.",
        item="C-104",
        rate="387.25",
    ),
    ToolCase(
        id="rate_ar",
        question="ما هو سعر الوحدة المتفق عليه للبند B-220؟ ابحث عنه ثم أخبرني.",
        item="B-220",
        rate="1450.5",
    ),
)


def rate_result(case: ToolCase) -> str:
    """What ``get_rate`` returns for the case's item."""
    return json.dumps({"item": case.item, "rate": case.rate, "currency": "SAR", "unit": "m3"})


def states_rate(text: str, rate: str) -> bool:
    """Whether ``text`` has a number equal to ``rate`` (Arabic-Indic digits and thousands
    separators allowed; ``1,450.50`` states ``1450.5``)."""
    plain = text.translate(_ARABIC_DIGITS).replace("٫", ".")
    plain = re.sub(r"(?<=\d)[,٬](?=\d{3})", "", plain)
    want = Decimal(rate)
    for found in _NUMBER.findall(plain):
        try:
            if Decimal(found) == want:
                return True
        except InvalidOperation:
            continue
    return False


@dataclass
class _Turn:
    text: str = ""
    calls: list[ToolCall] = field(default_factory=list)
    end: TurnEnd | ConverseError | None = None


async def _turn(backend: ModelBackend, messages: list[ConverseMessage]) -> _Turn:
    turn = _Turn()
    parts: list[str] = []
    request = ConverseRequest(
        task=TASK, system=SYSTEM, messages=messages, tools=[GET_RATE], max_tokens=MAX_TOKENS
    )
    async for event in backend.converse(request):
        if isinstance(event, TextDelta):
            parts.append(event.text)
        elif isinstance(event, ToolCallEvent):
            turn.calls.append(event.call)
        else:
            turn.end = event
    turn.text = "".join(parts)
    return turn


@dataclass
class CaseScore:
    called_right: bool  # first turn: get_rate with the case's item, and nothing else
    answered_right: bool  # second turn: ended normally, states the rate
    failed_call: bool  # a turn ended in an error

    @property
    def passed(self) -> bool:
        return self.called_right and self.answered_right


async def run_case(case: ToolCase, backend: ModelBackend) -> CaseScore:
    question = ConverseMessage(role="user", text=case.question)
    first = await _turn(backend, [question])
    if not isinstance(first.end, TurnEnd):
        return CaseScore(False, False, True)
    called_right = (
        first.end.stop_reason == "tool_use"
        and len(first.calls) == 1
        and first.calls[0].name == GET_RATE.name
        and str(first.calls[0].input.get("item", "")).strip().upper() == case.item
    )
    if not first.calls:
        return CaseScore(False, False, False)
    results = [
        ToolResult(call.id, rate_result(case))
        if call.name == GET_RATE.name
        else ToolResult(call.id, f"unknown tool {call.name!r}", is_error=True)
        for call in first.calls
    ]
    history = [
        question,
        ConverseMessage(role="assistant", text=first.text, tool_calls=first.calls),
        ConverseMessage(role="tool", tool_results=results),
    ]
    second = await _turn(backend, history)
    if not isinstance(second.end, TurnEnd):
        return CaseScore(called_right, False, True)
    answered_right = (
        second.end.stop_reason == "end_turn"
        and not second.calls
        and states_rate(second.text, case.rate)
    )
    return CaseScore(called_right, answered_right, False)


@dataclass
class RunScore:
    cases: int = 0
    passed: int = 0
    called_right: int = 0
    answered_right: int = 0
    errors: int = 0
    # Per case, in order: the score, or the exception type's name when the call raised.
    rows: list[tuple[str, CaseScore | str]] = field(default_factory=list)


async def run_all(backend: ModelBackend, cases: tuple[ToolCase, ...] = CASES) -> RunScore:
    """Run every case. A case whose call raised fails (reported by the exception's type only:
    its message may quote the key or the address); the run continues."""
    score = RunScore(cases=len(cases))
    for case in cases:
        try:
            result = await run_case(case, backend)
        except Exception as exc:
            score.errors += 1
            score.rows.append((case.id, type(exc).__name__))
            continue
        score.errors += result.failed_call
        score.called_right += result.called_right
        score.answered_right += result.answered_right
        score.passed += result.passed
        score.rows.append((case.id, result))
    return score


def estimated_tokens() -> tuple[int, int]:
    """(input, output) tokens a whole run is expected to use: a rough size, for the cost
    shown before a provider run."""
    n = len(CASES)
    return n * ESTIMATED_INPUT_TOKENS_PER_CASE, n * ESTIMATED_OUTPUT_TOKENS_PER_CASE


class MeteredConverse:
    """Wraps a backend for the tools check: adds up the tokens of every turn it ends and counts
    the turns that failed. Only ``converse`` is metered; the check calls nothing else."""

    def __init__(self, inner: ModelBackend) -> None:
        self.inner = inner
        self.calls = 0
        self.failures = 0
        self.input_tokens = 0
        self.output_tokens = 0

    async def ask(self, req: AskRequest) -> AskResult:
        raise NotImplementedError("the tools check only converses")

    async def extract(self, req: ExtractRequest) -> ExtractResult:
        raise NotImplementedError("the tools check only converses")

    async def match(self, req: MatchRequest) -> MatchResult:
        raise NotImplementedError("the tools check only converses")

    async def research(self, req: ResearchRequest) -> ResearchResult:
        raise NotImplementedError("the tools check only converses")

    async def converse(self, req: ConverseRequest) -> AsyncGenerator[ConverseEvent, None]:
        self.calls += 1
        try:
            async for event in self.inner.converse(req):
                if isinstance(event, TurnEnd | ConverseError):
                    self.input_tokens += event.input_tokens
                    self.output_tokens += event.output_tokens
                    if isinstance(event, ConverseError):
                        self.failures += 1
                yield event
        except Exception:
            self.failures += 1
            raise
