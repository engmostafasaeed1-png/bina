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
import sys
from collections.abc import AsyncGenerator
from decimal import Decimal
from typing import Final

from app.ai import tools_check
from app.ai.jobs import TOOLS_EVAL_JOB
from app.ai.tools_check import (
    CASES,
    ESTIMATED_INPUT_TOKENS_PER_CASE,
    ESTIMATED_OUTPUT_TOKENS_PER_CASE,
    GET_RATE,
    RunScore,
    ToolCase,
    states_rate,
)
from app.ai.types import (
    AskRequest,
    AskResult,
    ConverseEvent,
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
    TurnEnd,
)
from evals import providers

__all__ = ["CASES", "GET_RATE", "ToolCase", "main", "run_all", "states_rate"]

FAKE_BANNER: Final = "fake backend: checks the harness plumbing, not a model"


async def run_all(backend: ModelBackend, cases: tuple[ToolCase, ...] = CASES) -> RunScore:
    """Run every case (``app.ai.tools_check``) and print one line each. A case whose call
    raised fails (reported by the exception's type only); the run continues."""
    score = await tools_check.run_all(backend, cases)
    print(f"{'case':<12}{'tool call':>10}{'answer':>8}  result")
    for case_id, row in score.rows:
        if isinstance(row, str):
            print(f"{case_id:<12}{'no':>10}{'no':>8}  FAIL (error: {row})")
            continue
        print(
            f"{case_id:<12}{'yes' if row.called_right else 'no':>10}"
            f"{'yes' if row.answered_right else 'no':>8}  "
            f"{'PASS' if row.passed else 'FAIL'}"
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
