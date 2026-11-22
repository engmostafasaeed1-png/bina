"""Accuracy evaluation CLI: `uv run python -m evals.run --backend fake|claude --min-pass 0.95`."""

import argparse
import asyncio
import os
import sys
import uuid
from pathlib import Path

import yaml

from app.ai.claude_backend import ClaudeBackend
from app.ai.fake_backend import FakeBackend
from app.ai.gateway import ModelBackend
from app.ai.types import AskRequest, AskResult, SourceDocument
from evals.scoring import Case, CaseScore, score_case

BACKEND_DIR = Path(__file__).resolve().parent.parent
DEFAULT_CASES = Path(__file__).resolve().parent / "cases.yaml"

# Evals-only prompt; the production prompt is owned by a later task.
EVAL_INSTRUCTIONS = (
    "You are a construction-contract analyst. Answer only from the provided document. "
    "Cite every statement you make. Answer in the language of the question."
)


def load_cases(path: Path) -> list[Case]:
    if not path.exists():
        raise FileNotFoundError(path)
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return [Case(**item) for item in raw]


async def run_case(case: Case, backend: ModelBackend) -> tuple[CaseScore, AskResult]:
    pdf = (BACKEND_DIR / case.document).read_bytes()
    doc = SourceDocument(document_id=uuid.uuid4(), title=Path(case.document).name, pdf_bytes=pdf)
    result = await backend.ask(
        AskRequest(question=case.question, documents=[doc], instructions=EVAL_INSTRUCTIONS)
    )
    return score_case(case, result), result


def _build_backend(name: str) -> ModelBackend:
    if name == "claude":
        return ClaudeBackend(api_key=os.environ.get("BINA_ANTHROPIC_API_KEY", ""))
    return FakeBackend()


async def main(argv: list[str] | None = None, backend: ModelBackend | None = None) -> int:
    parser = argparse.ArgumentParser(prog="evals.run")
    parser.add_argument("--backend", choices=["fake", "claude"], default="fake")
    parser.add_argument("--min-pass", type=float, default=0.95)
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES)
    args = parser.parse_args(argv)

    cases = load_cases(args.cases)
    backend = backend or _build_backend(args.backend)

    passed = 0
    print(f"{'case':<28}{'lang':<6}{'facts':>7}{'page':>6}  result")
    for case in cases:
        score, _ = await run_case(case, backend)
        passed += score.passed
        print(
            f"{case.id:<28}{case.language:<6}{score.fact_hits:>7.2f}"
            f"{'yes' if score.page_hit else 'no':>6}  {'PASS' if score.passed else 'FAIL'}"
        )
    rate = passed / len(cases) if cases else 0.0
    print(f"\npass rate: {passed}/{len(cases)} = {rate:.0%} (min {args.min_pass:.0%})")
    return 0 if rate >= args.min_pass else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
