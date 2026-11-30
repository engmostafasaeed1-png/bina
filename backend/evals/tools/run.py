"""The tools check: can a provider call a tool and answer from its result? (eval job ``tools``)

    uv run python -m evals.tools.run --backend fake
    uv run python -m evals.tools.run --provider <name> [--yes]

Each case is a two-turn conversation with one tool, ``get_rate(item)``, which returns a fixed
rate. A case passes when the model's first turn calls ``get_rate`` with the case's item (and
nothing else), and its second turn, given the result, ends normally with an answer that
states the rate. The check passes only when every case passes.

``--provider`` runs the cases against one configured provider's own connector and stores the
result (job ``tools``) that the router reads before it sends the agent's jobs to a provider
that is not Claude (see ``evals.providers`` for the confirmation, the stored row and what it
costs). ``--backend fake`` (the default) runs a scripted backend that answers perfectly: it
checks the plumbing, not a model, and stores nothing.
"""

import argparse
import asyncio
import json
import re
import sys
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Final

from app.ai.jobs import TOOLS_EVAL_JOB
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
from evals import providers

FAKE_BANNER: Final = "fake backend: checks the harness plumbing, not a model"
TASK: Final = "agent_turn"  # names the calls in logs; a provider run writes no usage rows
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


async def run_all(backend: ModelBackend, cases: tuple[ToolCase, ...] = CASES) -> RunScore:
    """Run and print every case. A case whose call raised fails (reported by the exception's
    type only); the run continues."""
    score = RunScore(cases=len(cases))
    print(f"{'case':<12}{'tool call':>10}{'answer':>8}  result")
    for case in cases:
        try:
            result = await run_case(case, backend)
        except Exception as exc:  # its message may quote the key or the address
            score.errors += 1
            print(f"{case.id:<12}{'no':>10}{'no':>8}  FAIL (error: {type(exc).__name__})")
            continue
        score.errors += result.failed_call
        score.called_right += result.called_right
        score.answered_right += result.answered_right
        score.passed += result.passed
        print(
            f"{case.id:<12}{'yes' if result.called_right else 'no':>10}"
            f"{'yes' if result.answered_right else 'no':>8}  "
            f"{'PASS' if result.passed else 'FAIL'}"
        )
    return score


class ScriptedToolsBackend:
    """Answers every case perfectly (plumbing check only): calls ``get_rate`` with the item
    named in the question, then states the rate the tool returned."""

    async def ask(self, req: AskRequest) -> AskResult:
        raise NotImplementedError("the tools check only converses")

    async def extract(self, req: ExtractRequest) -> ExtractResult:
        raise NotImplementedError("the tools check only converses")

    async def match(self, req: MatchRequest) -> MatchResult:
        raise NotImplementedError("the tools check only converses")

    async def research(self, req: ResearchRequest) -> ResearchResult:
        raise NotImplementedError("the tools check only converses")

    async def converse(self, req: ConverseRequest) -> AsyncGenerator[ConverseEvent, None]:
        last = req.messages[-1]
        if last.role == "user":
            item = next(c.item for c in CASES if c.question == last.text)
            yield ToolCallEvent(ToolCall("call_1", GET_RATE.name, {"item": item}))
            yield TurnEnd("tool_use", 0, 0, "fake-tools")
            return
        rate = json.loads(last.tool_results[0].content)["rate"]
        yield TextDelta(f"The rate is {rate} SAR per m3.")
        yield TurnEnd("end_turn", 0, 0, "fake-tools")


async def provider_run(name: str, yes: bool) -> int:
    """The cases against one provider; stores the ``tools`` result."""
    opened = await providers.open_run(
        name,
        cases=len(CASES),
        input_tokens=len(CASES) * ESTIMATED_INPUT_TOKENS_PER_CASE,
        output_tokens=len(CASES) * ESTIMATED_OUTPUT_TOKENS_PER_CASE,
        yes=yes,
    )
    if isinstance(opened, int):
        return opened
    provider, backend = opened
    try:
        score = await run_all(backend)
    finally:
        await backend.aclose()
    ok = score.passed == score.cases
    print(f"\npassed: {score.passed}/{score.cases} (all must pass)")
    detail = {
        "cases": score.cases,
        "passed": score.passed,
        "called_right": score.called_right,
        "answered_right": score.answered_right,
        "errors": score.errors,
        **providers.usage_figures(provider, backend),
    }
    value = Decimal(score.passed) / score.cases
    return await providers.finish_run(provider, TOOLS_EVAL_JOB, value, ok, detail)


async def main(argv: list[str] | None = None, backend: ModelBackend | None = None) -> int:
    parser = argparse.ArgumentParser(prog="evals.tools.run")
    parser.add_argument(
        "--backend",
        choices=["fake"],
        default=None,
        help="fake (the default): a scripted backend that answers perfectly; checks the "
        "plumbing, NOT a model. Records nothing.",
    )
    parser.add_argument(
        "--provider",
        default=None,
        help="the name of a configured AI provider: runs the check against it (it costs what "
        "the provider charges) and records the result the router reads for the agent's jobs",
    )
    parser.add_argument("--yes", action="store_true", help="with --provider: do not ask")
    args = parser.parse_args(argv)
    if args.provider is not None and args.backend is not None:
        print("error: --provider and --backend cannot be used together", file=sys.stderr)
        return 2
    if args.provider is not None:
        return await provider_run(args.provider, args.yes)
    print(f"*** {FAKE_BANNER} ***\n")
    score = await run_all(backend or ScriptedToolsBackend())
    print(f"\npassed: {score.passed}/{score.cases} (all must pass)")
    return 0 if score.passed == score.cases else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
