"""Accuracy evaluation CLI: `uv run python -m evals.run --backend fake|claude --min-pass 0.95`."""

import argparse
import asyncio
import os
import sys
import uuid
from pathlib import Path

import yaml
from pydantic import SecretStr

from app.ai.gateway import ModelBackend, get_backend
from app.ai.types import (
    AnswerPart,
    AskRequest,
    AskResult,
    Citation,
    ExtractRequest,
    ExtractResult,
    MatchRequest,
    MatchResult,
    SourceDocument,
)
from app.config import Settings
from app.qa.prompts import SYSTEM_INSTRUCTIONS
from evals.scoring import Case, CaseScore, score_case

BACKEND_DIR = Path(__file__).resolve().parent.parent
DEFAULT_CASES = Path(__file__).resolve().parent / "cases.yaml"

FAKE_BANNER = "Plumbing check with a scripted backend — not a measure of model accuracy."

_FIELDS = {"id", "document", "question", "language", "must_contain", "expected_pages"}


class CaseError(Exception):
    """Invalid cases file or configuration; reported without a traceback."""


def _validate_case(index: int, item: object, seen: set[str]) -> Case:
    if not isinstance(item, dict):
        raise CaseError(f"case #{index}: must be a mapping, got {type(item).__name__}")
    cid = item.get("id")
    if not isinstance(cid, str) or not cid:
        raise CaseError(f"case #{index}: field 'id' must be a non-empty string")
    if cid in seen:
        raise CaseError(f"case {cid}: duplicate id")
    seen.add(cid)
    missing = sorted(_FIELDS - item.keys())
    if missing:
        raise CaseError(f"case {cid}: missing field(s) {', '.join(missing)}")
    extra = sorted(str(k) for k in set(item) - _FIELDS)
    if extra:
        raise CaseError(f"case {cid}: unknown field(s) {', '.join(extra)}")
    for name in ("document", "question"):
        if not isinstance(item[name], str) or not item[name].strip():
            raise CaseError(f"case {cid}: field '{name}' must be a non-empty string")
    if item["language"] not in ("en", "ar"):
        raise CaseError(f"case {cid}: field 'language' must be 'en' or 'ar'")
    facts = item["must_contain"]
    if not isinstance(facts, list) or not all(isinstance(f, str) and f.strip() for f in facts):
        raise CaseError(f"case {cid}: field 'must_contain' must be a list of non-empty strings")
    pages = item["expected_pages"]
    if (
        not isinstance(pages, list)
        or not pages
        or not all(isinstance(n, int) and not isinstance(n, bool) and n >= 1 for n in pages)
    ):
        raise CaseError(
            f"case {cid}: field 'expected_pages' must be a non-empty list of integers >= 1"
        )
    if not (BACKEND_DIR / item["document"]).is_file():
        raise CaseError(f"case {cid}: document not found: {item['document']}")
    return Case(**item)


def load_cases(path: Path) -> list[Case]:
    if not path.exists():
        raise FileNotFoundError(path)
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list) or not raw:
        raise CaseError(f"{path}: must contain a non-empty list of cases")
    seen: set[str] = set()
    return [_validate_case(i, item, seen) for i, item in enumerate(raw, 1)]


async def run_case(case: Case, backend: ModelBackend) -> tuple[CaseScore, AskResult]:
    pdf = (BACKEND_DIR / case.document).read_bytes()
    doc = SourceDocument(document_id=uuid.uuid4(), title=Path(case.document).name, pdf_bytes=pdf)
    result = await backend.ask(
        AskRequest(question=case.question, documents=[doc], instructions=SYSTEM_INSTRUCTIONS)
    )
    return score_case(case, result), result


class OracleBackend:
    """Answers each case perfectly, scripted from the case itself (plumbing check only)."""

    def __init__(self, cases: list[Case]) -> None:
        self._cases = {c.question: c for c in cases}

    async def ask(self, req: AskRequest) -> AskResult:
        case = self._cases[req.question]
        doc = req.documents[0]
        page = case.expected_pages[0]
        citation = Citation(
            document_id=doc.document_id,
            document_title=doc.title,
            start_page=page,
            end_page=page,
            cited_text="oracle",
        )
        return AskResult(
            status="answered",
            parts=[AnswerPart(text="; ".join(case.must_contain), citations=[citation])],
            model="fake-oracle",
            input_tokens=0,
            output_tokens=0,
        )

    async def extract(self, req: ExtractRequest) -> ExtractResult:
        raise NotImplementedError("the Q&A evals never extract")

    async def match(self, req: MatchRequest) -> MatchResult:
        raise NotImplementedError("the Q&A evals never match")


def _build_backend(name: str, cases: list[Case]) -> ModelBackend:
    if name == "claude":
        api_key = os.environ.get("BINA_ANTHROPIC_API_KEY", "").strip()
        if not api_key:
            raise CaseError("--backend claude requires BINA_ANTHROPIC_API_KEY to be set")
        settings = Settings(
            database_url="unused",
            database_owner_url="unused",
            s3_access_key="unused",
            s3_secret_key=SecretStr("unused"),
            ai_backend="claude",
            edition="saas",
            anthropic_api_key=SecretStr(api_key),
        )
        return get_backend(settings)
    return OracleBackend(cases)


async def main(argv: list[str] | None = None, backend: ModelBackend | None = None) -> int:
    parser = argparse.ArgumentParser(prog="evals.run")
    parser.add_argument(
        "--backend",
        choices=["fake", "claude"],
        default="fake",
        help="fake: oracle backend scripted from the cases; verifies harness plumbing "
        "(cases, PDFs, requests, scoring, exit codes), NOT model quality. "
        "claude: live API, measures accuracy.",
    )
    parser.add_argument("--min-pass", type=float, default=0.95)
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES)
    args = parser.parse_args(argv)

    try:
        cases = load_cases(args.cases)
        backend = backend or _build_backend(args.backend, cases)
    except CaseError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.backend == "fake":
        print(f"*** {FAKE_BANNER} ***\n")
    passed = 0
    print(f"{'case':<28}{'lang':<6}{'facts':>7}{'page':>6}  result")
    for case in cases:
        try:
            score, _ = await run_case(case, backend)
        except Exception as exc:  # a backend failure fails that case; the run continues
            print(
                f"{case.id:<28}{case.language:<6}{0.0:>7.2f}{'no':>6}  "
                f"FAIL (error: {type(exc).__name__}: {exc})"
            )
            continue
        passed += score.passed
        print(
            f"{case.id:<28}{case.language:<6}{score.fact_hits:>7.2f}"
            f"{'yes' if score.page_hit else 'no':>6}  {'PASS' if score.passed else 'FAIL'}"
        )
    rate = passed / len(cases)
    print(f"\npass rate: {passed}/{len(cases)} = {rate:.0%} (min {args.min_pass:.0%})")
    return 0 if rate >= args.min_pass else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
