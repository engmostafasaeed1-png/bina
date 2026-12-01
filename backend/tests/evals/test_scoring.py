import json
import uuid
from collections.abc import AsyncGenerator
from pathlib import Path

import pytest

from app.ai.fake_backend import FakeBackend
from app.ai.types import (
    AnswerPart,
    AskResult,
    Citation,
    ConverseEvent,
    ConverseRequest,
    ExtractResult,
    MatchResult,
    ResearchResult,
)
from app.qa.prompts import SYSTEM_INSTRUCTIONS
from evals.run import main
from evals.scoring import Case, normalize, score_case


def _result(text: str, start: int, end: int | None = None) -> AskResult:
    citation = Citation(
        document_id=uuid.uuid4(),
        document_title="Contract",
        start_page=start,
        end_page=end if end is not None else start,
        cited_text="x",
    )
    return AskResult(
        status="answered",
        parts=[AnswerPart(text=text, citations=[citation])],
        model="fake",
        input_tokens=0,
        output_tokens=0,
    )


def _case(**overrides: object) -> Case:
    base: dict[str, object] = {
        "id": "c1",
        "document": "tests/fixtures/contract_en.pdf",
        "question": "q",
        "language": "en",
        "must_contain": ["365 days"],
        "expected_pages": [2],
    }
    base.update(overrides)
    return Case(**base)  # type: ignore[arg-type]


def test_case_passes_when_facts_and_page_match() -> None:
    score = score_case(_case(), _result("The period is 365 DAYS.", 2))
    assert score.passed
    assert score.fact_hits == 1.0
    assert score.page_hit


def test_case_fails_on_wrong_page() -> None:
    score = score_case(_case(), _result("365 days", 1))
    assert not score.passed
    assert score.fact_hits == 1.0
    assert not score.page_hit


def test_case_fails_on_missing_fact_and_on_refusal() -> None:
    assert not score_case(_case(), _result("90 days", 2)).passed
    refused = AskResult(status="refused", parts=[], model="m", input_tokens=0, output_tokens=0)
    assert not score_case(_case(), refused).passed


def test_page_range_overlap_counts() -> None:
    assert score_case(_case(), _result("365 days", 1, 2)).page_hit


def test_arabic_normalisation_matches_variant_spelling() -> None:
    assert normalize("الإشعار") == normalize("الاشعار")
    assert normalize("مدّة") == normalize("مدة")
    assert normalize("٣٦٥") == "365"
    case = _case(language="ar", must_contain=["الإشعار", "365"])
    assert score_case(case, _result("يجب الاشعار خلال ٣٦٥ يوما", 2)).passed


async def test_cli_exit_code_below_threshold(tmp_path: Path) -> None:
    cases = [
        {
            "id": "ok",
            "document": "tests/fixtures/contract_en.pdf",
            "question": "q-ok",
            "language": "en",
            "must_contain": ["365"],
            "expected_pages": [2],
        },
        {
            "id": "bad",
            "document": "tests/fixtures/contract_en.pdf",
            "question": "q-bad",
            "language": "en",
            "must_contain": ["365"],
            "expected_pages": [2],
        },
    ]
    path = tmp_path / "cases.json"
    path.write_text(json.dumps(cases), encoding="utf-8")  # JSON is valid YAML
    backend = FakeBackend({"q-ok": _result("365 days", 2), "q-bad": _result("365 days", 1)})
    base = ["--backend", "fake", "--cases", str(path)]
    assert await main([*base, "--min-pass", "0.95"], backend=backend) == 1
    assert await main([*base, "--min-pass", "0.5"], backend=backend) == 0


def test_starter_cases_are_well_formed() -> None:
    from evals.run import DEFAULT_CASES, load_cases

    cases = load_cases(DEFAULT_CASES)
    assert len(cases) == 10
    assert sum(c.language == "en" for c in cases) == 5
    assert sum(c.language == "ar" for c in cases) == 5
    assert len({c.id for c in cases}) == 10
    with pytest.raises(FileNotFoundError):
        load_cases(DEFAULT_CASES.parent / "missing.yaml")


def test_numeric_facts_match_on_digit_boundaries() -> None:
    case = _case(must_contain=["28"])
    assert not score_case(case, _result("within 128 days", 2)).passed
    assert not score_case(case, _result("within 280 days", 2)).passed
    assert score_case(case, _result("within 28 days", 2)).passed
    assert score_case(case, _result("خلال ٢٨ يوما", 2)).passed
    assert not score_case(case, _result("١٢٨", 2)).passed


async def test_fake_backend_oracle_passes_all_starter_cases(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert await main(["--backend", "fake", "--min-pass", "1.0"]) == 0
    out = capsys.readouterr().out
    assert "10/10" in out
    assert out.startswith(
        "*** Plumbing check with a scripted backend — not a measure of model accuracy. ***"
    )


async def test_evals_send_the_production_prompt(tmp_path: Path) -> None:
    import evals.run as run

    assert not hasattr(run, "EVAL_INSTRUCTIONS")
    backend = FakeBackend()
    path = _write_cases(tmp_path, _GOOD)
    await main(["--cases", str(path), "--min-pass", "0"], backend=backend)
    assert [r.instructions for r in backend.requests] == [SYSTEM_INSTRUCTIONS]


async def test_claude_run_has_no_plumbing_banner(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _write_cases(tmp_path, _GOOD)
    await main(["--backend", "claude", "--cases", str(path)], backend=FakeBackend())
    assert "Plumbing check" not in capsys.readouterr().out


def test_digit_boundaries_apply_to_numbers_with_units() -> None:
    case = _case(must_contain=["28 days"])
    assert not score_case(case, _result("within 128 days", 2)).passed
    assert not score_case(case, _result("within 2.28 days", 2)).passed
    assert not score_case(case, _result("within 2,28 days", 2)).passed
    assert score_case(case, _result("within 28 days.", 2)).passed
    assert score_case(case, _result("within ٢٨ days", 2)).passed
    ar = _case(language="ar", must_contain=["٢٨ يوما"])
    assert score_case(ar, _result("خلال 28 يوما", 2)).passed
    assert not score_case(ar, _result("١٢٨ يوما", 2)).passed
    assert not score_case(_case(must_contain=["28"]), _result("28.5 days", 2)).passed


def _write_cases(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "cases.yaml"
    path.write_text(text, encoding="utf-8")
    return path


_GOOD = (
    "- id: g1\n  document: tests/fixtures/contract_en.pdf\n  question: q\n  language: en\n"
    '  must_contain: ["365"]\n  expected_pages: [2]\n'
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("", "non-empty list"),
        ("- id: a\n  document: tests/fixtures/contract_en.pdf\n", "case a: missing field(s)"),
        (_GOOD + "  extra: 1\n", "case g1: unknown field(s) extra"),
        (_GOOD.replace('["365"]', '"365"'), "case g1: field 'must_contain'"),
        (_GOOD.replace("language: en", "language: fr"), "case g1: field 'language'"),
        (_GOOD.replace("[2]", '["2"]'), "case g1: field 'expected_pages'"),
        (_GOOD.replace("[2]", "[0]"), "case g1: field 'expected_pages'"),
        (_GOOD.replace("contract_en.pdf", "nope.pdf"), "case g1: document not found"),
        (_GOOD + _GOOD, "case g1: duplicate id"),
    ],
)
async def test_invalid_cases_fail_early_with_clear_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], text: str, expected: str
) -> None:
    path = _write_cases(tmp_path, text)
    code = await main(["--backend", "fake", "--cases", str(path)])
    captured = capsys.readouterr()
    assert code == 2
    assert expected in captured.err
    assert "result" not in captured.out  # no table printed, nothing ran


class _Boom:
    async def ask(self, req: object) -> AskResult:
        raise RuntimeError("network down")

    async def extract(self, req: object) -> ExtractResult:
        raise RuntimeError("network down")

    async def match(self, req: object) -> MatchResult:
        raise RuntimeError("network down")

    async def research(self, req: object) -> ResearchResult:
        raise RuntimeError("network down")

    async def converse(self, req: ConverseRequest) -> AsyncGenerator[ConverseEvent, None]:
        raise NotImplementedError
        yield  # makes this an async generator


async def test_backend_exception_is_a_failed_case_and_run_continues(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _write_cases(tmp_path, _GOOD + _GOOD.replace("g1", "g2"))
    code = await main(["--cases", str(path), "--min-pass", "0.5"], backend=_Boom())
    out = capsys.readouterr().out
    assert code == 1
    assert out.count("FAIL (error: RuntimeError: network down)") == 2
    assert "0/2" in out


async def test_claude_backend_without_api_key_fails_early(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("BINA_ANTHROPIC_API_KEY", raising=False)
    assert await main(["--backend", "claude"]) == 2
    captured = capsys.readouterr()
    assert "BINA_ANTHROPIC_API_KEY" in captured.err
    assert "result" not in captured.out


async def test_claude_backend_is_built_via_gateway(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.ai.claude_backend import ClaudeBackend
    from evals.run import _build_backend

    monkeypatch.setenv("BINA_ANTHROPIC_API_KEY", "sk-test")
    assert isinstance(_build_backend("claude", []), ClaudeBackend)
