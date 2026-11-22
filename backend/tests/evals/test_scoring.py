import json
import uuid
from pathlib import Path

import pytest

from app.ai.fake_backend import FakeBackend
from app.ai.types import AnswerPart, AskResult, Citation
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
    assert "10/10" in capsys.readouterr().out
