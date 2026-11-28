import asyncio
import io
import os
import uuid
from datetime import date
from pathlib import Path

import pytest
import yaml
from pypdf import PdfReader

from app.ai.fake_backend import FakeBackend
from app.ai.types import Citation, ExtractedRecord, ExtractRequest, ExtractResult
from app.notices import register
from app.notices.letters import TASK as LETTER_TASK
from app.notices.prompts import LETTER_KEYS, REGISTER_KEYS
from app.notices.register import TASK as REGISTER_TASK
from evals.notices import draft_key
from evals.notices.build_pdfs import DEFAULT_FONT, FontMissingError, render_pdf, resolve_font
from evals.notices.run import load_cases, main
from evals.notices.scoring import Duty, Event, due_correct, same_ref, score_duties, score_events

CASES = Path(__file__).resolve().parents[2] / "evals" / "notices" / "cases"


def _font_or_skip() -> Path:
    pytest.importorskip("uharfbuzz", reason="Arabic shaping needs the evals group")
    font = resolve_font(None)
    if not font.is_file():
        pytest.skip(f"Arabic font not present at {font}")
    return font


def _duty(ref: str, kind: str = "notice_to_send", value: int | None = 28) -> Duty:
    return Duty(ref, kind, value, "calendar_days" if value else None, None)


# --- Duty scoring --------------------------------------------------------------------


def test_recall_and_precision() -> None:
    expected = [_duty("20.2.1"), _duty("20.2.4", "claim", 84), _duty("3.7.5")]
    found = [_duty("20.2.1"), _duty("20.2.4", "claim", 84), _duty("8.4", value=None)]
    score = score_duties(expected, found)
    assert score.correct == 2
    assert score.recall == pytest.approx(2 / 3)
    assert score.precision == pytest.approx(2 / 3)
    assert [d.clause_ref for d in score.missed] == ["3.7.5"]
    assert [d.clause_ref for d in score.extra] == ["8.4"]


def test_wrong_period_is_a_miss() -> None:
    expected = [_duty("20.2.1", value=14)]
    found = [_duty("20.2.1", value=28)]  # the GC value, missing the PC override
    score = score_duties(expected, found)
    assert score.correct == 0
    assert score.recall == 0.0
    assert score.precision == 0.0
    assert [(e.period_value, f.period_value) for e, f in score.wrong_period] == [(14, 28)]


def test_wrong_kind_is_a_miss() -> None:
    score = score_duties([_duty("20.2.4", "claim", 84)], [_duty("20.2.4", "notice_to_send", 84)])
    assert score.correct == 0
    assert len(score.missed) == 1
    assert len(score.extra) == 1


def test_hijri_and_gregorian_months_differ() -> None:
    hijri = Duty("20.2.6", "claim", 1, "months", "hijri")
    gregorian = Duty("20.2.6", "claim", 1, "months", "gregorian")
    assert score_duties([hijri], [gregorian]).correct == 0
    assert score_duties([hijri], [hijri]).correct == 1


def test_repeated_clause_pairs_each_duty_once() -> None:
    # 20.2.6 holds two claim duties: monthly updates and the final claim.
    expected = [Duty("20.2.6", "claim", 1, "months", "hijri"), _duty("20.2.6", "claim", 28)]
    found = [_duty("20.2.6", "claim", 28), Duty("20.2.6", "claim", 1, "months", "hijri")]
    assert score_duties(expected, found).correct == 2
    assert score_duties(expected, found[:1]).correct == 1
    assert score_duties(expected, found + found).precision == pytest.approx(0.5)


def test_clause_ref_normalisation() -> None:
    assert same_ref("Sub-Clause 20.2.1", "20.2.1")
    assert same_ref("Clause 3.7.5.", "3.7.5")
    assert same_ref("البند ٢٠٫٢٫١", "20.2.1") or same_ref("البند ٢٠.٢.١", "20.2.1")
    assert not same_ref("20.2.1", "20.2.10")
    score = score_duties([_duty("20.2.1")], [_duty("Sub-Clause 20.2.1")])
    assert score.correct == 1


def test_empty_expected_scores_full_recall() -> None:
    score = score_duties([], [])
    assert score.recall == 1.0
    assert score.precision == 1.0


# --- Event and due-date scoring ------------------------------------------------------


def test_event_recall_needs_ref_kind_and_exact_date() -> None:
    expected = [
        Event("20.2.1", "trigger", date(2026, 9, 1)),
        Event("7.5", "received_notice", date(2026, 10, 5)),
    ]
    found = [
        Event("Sub-Clause 20.2.1", "trigger", date(2026, 9, 1)),
        Event("7.5", "received_notice", date(2026, 10, 6)),  # a day off
        Event(None, "trigger", date(2026, 9, 1)),  # linked to no duty
    ]
    score = score_events(expected, found)
    assert score.hits == 1
    assert score.recall == pytest.approx(0.5)
    assert score.extra == 2


def test_letter_with_nothing() -> None:
    assert score_events([], []).recall == 1.0
    assert score_events([], [Event("20.2.1", "trigger", date(2026, 9, 1))]).extra == 1


def test_due_correct_days_working_days_and_hijri_months() -> None:
    assert due_correct(date(2026, 9, 1), _duty("20.2.1", value=14), date(2026, 9, 15))
    # Thursday + 7 working days, Friday-Saturday weekend.
    working = Duty("4.25", "notice_to_send", 7, "working_days", None)
    assert due_correct(date(2026, 9, 3), working, date(2026, 9, 14))
    # 30 Jumada I 1448 + 1 Hijri month = 29 Jumada II 1448 (month-end rule).
    hijri = Duty("20.2.6", "claim", 1, "months", "hijri")
    assert due_correct(date(2026, 11, 10), hijri, date(2026, 12, 9))
    assert not due_correct(date(2026, 11, 10), hijri, date(2026, 12, 10))
    assert not due_correct(date(2026, 9, 1), _duty("8.4", value=None), date(2026, 9, 1))


# --- PDFs ----------------------------------------------------------------------------


def test_english_pdf_builds_without_an_arabic_font(tmp_path: Path) -> None:
    pdf = render_pdf(["Page one text.", "Page two: Sub-Clause 20.2.1"], "en", tmp_path / "none.ttf")
    reader = PdfReader(io.BytesIO(pdf))
    assert len(reader.pages) == 2
    assert "20.2.1" in reader.pages[1].extract_text()


def test_arabic_pdf_without_font_is_refused(tmp_path: Path) -> None:
    with pytest.raises(FontMissingError, match="BINA_EVAL_FONT"):
        render_pdf(["نص"], "ar", tmp_path / "missing.ttf")


def test_arabic_pdf_builds_with_font() -> None:
    font = _font_or_skip()
    pdf = render_pdf(["بتاريخ ١٤٤٨/٥/١٢هـ أصدر المهندس تعليمات"], "ar", font)
    text = PdfReader(io.BytesIO(pdf)).pages[0].extract_text()
    assert "المهندس" in text


def test_font_path_from_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("BINA_EVAL_FONT", str(tmp_path / "x.ttf"))
    assert resolve_font(None) == tmp_path / "x.ttf"
    assert resolve_font(tmp_path / "y.ttf") == tmp_path / "y.ttf"
    monkeypatch.delenv("BINA_EVAL_FONT")
    assert resolve_font(None) == DEFAULT_FONT


# --- The run -------------------------------------------------------------------------


async def test_fake_run_on_synthetic_set_passes(capsys: pytest.CaptureFixture[str]) -> None:
    assert await main(["--backend", "fake", "--min-recall", "1.0"]) == 0
    out = capsys.readouterr().out
    assert "Plumbing check" in out
    total = sum(len(c.duties) for c in load_cases(CASES).contracts)
    assert f"duty recall: {total}/{total} = 100%" in out
    if not resolve_font(None).is_file():
        assert "skipped: Arabic font not found" in out


async def test_fake_run_with_arabic_letter(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    font = _font_or_skip()
    assert await main(["--backend", "fake", "--min-recall", "1.0", "--font", str(font)]) == 0
    out = capsys.readouterr().out
    assert "ar-suspension-hijri" in out
    events = sum(len(c.events) for c in load_cases(CASES).letters)
    assert f"event recall: {events}/{events} = 100%" in out
    assert "skipped" not in out


def _write(path: Path, data: object, header: str = "") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(header + yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")


def _contract_case(verified_by: str | None, case_id: str = "real-1") -> dict[str, object]:
    return {
        "verified_by": verified_by,
        "id": case_id,
        "documents": [{"build": ["Sub-Clause 20.2.1 notice within 14 days."], "role": "other"}],
        "form": "fidic_2017_red",
        "governing_language": "en",
        "expected_duties": [
            {
                "clause_ref": "20.2.1",
                "kind": "notice_to_send",
                "period_value": 14,
                "period_unit": "calendar_days",
            }
        ],
    }


async def test_unverified_real_key_skipped(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(tmp_path / "contracts" / "checked.yaml", _contract_case("A. Reviewer", "checked"))
    _write(tmp_path / "contracts" / "draft.yaml", _contract_case(None, "draft"))
    code = await main(["--backend", "fake", "--cases-dir", str(tmp_path)])
    out = capsys.readouterr().out
    assert code == 0
    assert "unverified — skipped" in out
    assert "draft.yaml" in out
    assert "duty recall: 1/1 = 100%" in out  # only the verified key is scored


async def test_only_unverified_keys_is_an_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(tmp_path / "draft.yaml", _contract_case(None))
    assert await main(["--backend", "fake", "--cases-dir", str(tmp_path)]) == 2
    assert "no verified cases" in capsys.readouterr().err


async def test_invalid_case_is_reported(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    case = _contract_case("A. Reviewer")
    case["expected_duties"] = [
        {
            "clause_ref": "20.2.1",
            "kind": "notice",
            "period_value": 14,
            "period_unit": "calendar_days",
        }
    ]
    _write(tmp_path / "bad.yaml", case)
    assert await main(["--backend", "fake", "--cases-dir", str(tmp_path)]) == 2
    assert "kind" in capsys.readouterr().err


def _record(fields: dict[str, str]) -> ExtractedRecord:
    citation = Citation(uuid.uuid4(), "doc", 1, 1, "x")
    return ExtractedRecord(fields=fields, citations=[citation])


async def test_injected_backend_low_recall_exits_one(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The live path (any backend but the oracle) with a backend that reads nothing."""
    _write(tmp_path / "c.yaml", _contract_case("A. Reviewer"))
    backend = FakeBackend(
        extract_script={
            REGISTER_TASK: ExtractResult("done", [], 0, "scripted", 0, 0),
        }
    )
    code = await main(["--backend", "claude", "--cases-dir", str(tmp_path)], backend=backend)
    out = capsys.readouterr().out
    assert code == 1
    assert "duty recall: 0/1 = 0%" in out
    assert "Plumbing check" not in out
    assert backend.extract_requests[0].task == REGISTER_TASK
    assert "Notice of Claim" in backend.extract_requests[0].instructions  # the checklist


async def test_uncited_records_are_dropped(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A record citing a document that was not sent is never counted (as in the register)."""
    _write(tmp_path / "c.yaml", _contract_case("A. Reviewer"))
    fields = {
        "clause_ref": "20.2.1",
        "kind": "notice_to_send",
        "period_value": "14",
        "period_unit": "calendar_days",
    }
    backend = FakeBackend(
        extract_script={REGISTER_TASK: ExtractResult("done", [_record(fields)], 0, "s", 0, 0)}
    )
    assert await main(["--cases-dir", str(tmp_path)], backend=backend) == 1
    assert "duty recall: 0/1 = 0%" in capsys.readouterr().out


async def test_claude_backend_needs_api_key(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("BINA_ANTHROPIC_API_KEY", raising=False)
    assert await main(["--backend", "claude"]) == 2
    assert "BINA_ANTHROPIC_API_KEY" in capsys.readouterr().err


async def test_letters_read_against_the_case_duties(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    case = _contract_case("A. Reviewer")
    _write(tmp_path / "c.yaml", case)
    letters = {
        "verified_by": "A. Reviewer",
        "letters": [
            {
                "id": "l1",
                "contract_case": "real-1",
                "letter": {"build": "On 1 September 2026 the Engineer instructed a change."},
                "expected_events": [
                    {
                        "duty_clause_ref": "20.2.1",
                        "kind": "trigger",
                        "event_date": "2026-09-01",
                        "due": "2026-09-15",
                    }
                ],
            }
        ],
    }
    _write(tmp_path / "letters.yaml", letters)
    assert await main(["--backend", "fake", "--cases-dir", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "event recall: 1/1 = 100%" in out
    assert "due dates correct: 1/1 = 100%" in out


# --- Draft answer keys ---------------------------------------------------------------


async def test_draft_key_writes_an_unverified_draft(tmp_path: Path) -> None:
    pdf = tmp_path / "contract.pdf"
    pdf.write_bytes(render_pdf(["Sub-Clause 20.2.1 notice within 14 days."], "en", None))
    fields = {
        "clause_ref": "20.2.1",
        "title": "Notice of Claim",
        "kind": "notice_to_send",
        "period_value": "14",
        "period_unit": "calendar_days",
    }

    class Scripted(FakeBackend):
        async def extract(self, req: ExtractRequest) -> ExtractResult:
            doc = req.documents[0]
            citation = Citation(doc.document_id, doc.title, 3, 3, "x")
            record = ExtractedRecord(fields=fields, citations=[citation])
            return ExtractResult("done", [record], 0, "scripted", 0, 0)

    out = tmp_path / "keys" / "contract.yaml"
    code = await draft_key.main(
        [f"{pdf}=particular_conditions", "--form", "fidic_2017_red", "--out", str(out)],
        backend=Scripted(),
    )
    assert code == 0
    text = out.read_text(encoding="utf-8")
    assert text.startswith("# DRAFT answer key")
    assert "verified_by:\n" in text
    data = yaml.safe_load(text)
    assert data["verified_by"] is None
    assert data["documents"] == [
        {
            "path": os.path.relpath(pdf, out.parent).replace(os.sep, "/"),
            "role": "particular_conditions",
        }
    ]
    assert data["expected_duties"][0]["clause_ref"] == "20.2.1"
    assert data["expected_duties"][0]["period_value"] == 14
    assert data["expected_duties"][0]["cited"] == "contract.pdf p.3"
    # A second run never overwrites the reviewer's work.
    assert await draft_key.main([str(pdf), "--out", str(out)], backend=Scripted()) == 2


async def test_draft_key_output_is_skipped_until_verified(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    pdf = tmp_path / "contract.pdf"
    pdf.write_bytes(render_pdf(["text"], "en", None))
    out = tmp_path / "contract.yaml"
    assert await draft_key.main([str(pdf), "--out", str(out)], backend=FakeBackend()) == 0
    assert await main(["--backend", "fake", "--cases-dir", str(tmp_path)]) == 2
    captured = capsys.readouterr()
    assert "unverified — skipped" in captured.out


def test_synthetic_set_shape() -> None:
    """The synthetic set exercises the PC override, the deletion, a follow-on and Hijri."""
    contract = yaml.safe_load(
        (CASES / "synthetic_contract_fidic2017.yaml").read_text(encoding="utf-8")
    )
    duties = {
        (d["clause_ref"], d["kind"], d.get("period_value")) for d in contract["expected_duties"]
    }
    assert ("20.2.1", "notice_to_send", 14) in duties
    assert ("20.2.4", "claim", 84) in duties
    assert not any(ref == "1.9" for ref, _, _ in duties)
    assert any(d.get("month_calendar") == "hijri" for d in contract["expected_duties"])
    letters = yaml.safe_load((CASES / "letters.yaml").read_text(encoding="utf-8"))["letters"]
    kinds = [tuple(e["kind"] for e in letter["expected_events"]) for letter in letters]
    assert len(letters) == 6
    assert sum(k == ("trigger",) for k in kinds) == 3
    assert sum(k == ("received_notice",) for k in kinds) == 2
    assert sum(k == () for k in kinds) == 1
    assert [letter["letter"].get("language") for letter in letters].count("ar") == 1
    assert LETTER_TASK == "letter_events"


# --- Fix round 1 ---------------------------------------------------------------------


async def test_documents_go_in_the_registers_reading_order(tmp_path: Path) -> None:
    """Same role: by title, as the register orders them (PC first, whatever the file order)."""
    case = _contract_case("A. Reviewer")
    case["documents"] = [
        {"build": "b", "role": "other", "title": "B appendix"},
        {"build": "a", "role": "other", "title": "A appendix"},
        {"build": "pc", "role": "particular_conditions", "title": "Z particular"},
    ]
    _write(tmp_path / "c.yaml", case)
    backend = FakeBackend(extract_script={REGISTER_TASK: ExtractResult("done", [], 0, "s", 0, 0)})
    await main(["--cases-dir", str(tmp_path)], backend=backend)
    request = backend.extract_requests[0]
    assert [d.title for d in request.documents] == ["Z particular", "A appendix", "B appendix"]
    assert request.keys == REGISTER_KEYS


async def test_letter_prompt_lists_duties_by_clause_ref() -> None:
    backend = FakeBackend(
        extract_script={
            REGISTER_TASK: ExtractResult("done", [], 0, "s", 0, 0),
            LETTER_TASK: ExtractResult("done", [], 0, "s", 0, 0),
        }
    )
    await main([], backend=backend)
    letter_request = next(r for r in backend.extract_requests if r.task == LETTER_TASK)
    text = letter_request.instructions
    # The case file lists 20.2.1 first; the product lists confirmed duties by clause_ref.
    assert text.index("clause_ref: 15.1 ") < text.index("clause_ref: 20.2.1 ")
    assert letter_request.keys == LETTER_KEYS


async def test_model_call_uses_the_register_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(tmp_path / "c.yaml", _contract_case("A. Reviewer"))
    monkeypatch.setattr(register, "MODEL_TIMEOUT_SECONDS", 0.01)

    class Stalled(FakeBackend):
        async def extract(self, req: ExtractRequest) -> ExtractResult:
            await asyncio.sleep(5)
            raise AssertionError("not reached")

    assert await main(["--cases-dir", str(tmp_path)], backend=Stalled()) == 1
    assert "FAIL (error: TimeoutError" in capsys.readouterr().out


async def test_a_run_that_scores_nothing_fails_unless_allowed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    case = _contract_case("A. Reviewer")
    case["expected_duties"] = []
    _write(tmp_path / "c.yaml", case)
    assert await main(["--backend", "fake", "--cases-dir", str(tmp_path)]) == 2
    assert "no duty was scored" in capsys.readouterr().err
    assert await main(["--backend", "fake", "--cases-dir", str(tmp_path), "--allow-empty"]) == 0


async def test_letters_against_an_unverified_contract_key_are_skipped(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(tmp_path / "checked.yaml", _contract_case("A. Reviewer", "checked"))
    _write(tmp_path / "draft.yaml", _contract_case(None, "draft"))
    letter = {"build": "On 1 September 2026 the Engineer instructed a change."}
    letters_file = {
        "verified_by": "A. Reviewer",
        "letters": [
            {"id": "on-draft", "contract_case": "draft", "letter": letter, "expected_events": []},
            {
                "id": "on-checked",
                "contract_case": "checked",
                "letter": letter,
                "expected_events": [],
            },
        ],
    }
    _write(tmp_path / "letters.yaml", letters_file)
    assert await main(["--backend", "fake", "--cases-dir", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "on-draft" in out and "skipped: contract case draft is unverified" in out
    assert "duty recall: 1/1 = 100%" in out
    lines = [line for line in out.splitlines() if line.startswith("on-checked")]
    assert lines and "skipped" not in lines[0]


async def test_letter_against_a_missing_contract_case_is_an_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(tmp_path / "c.yaml", _contract_case("A. Reviewer"))
    letters_file = {
        "verified_by": "A. Reviewer",
        "letters": [
            {"id": "l", "contract_case": "typo", "letter": {"build": "x"}, "expected_events": []}
        ],
    }
    _write(tmp_path / "letters.yaml", letters_file)
    assert await main(["--backend", "fake", "--cases-dir", str(tmp_path)]) == 2
    assert "'typo' is not a case" in capsys.readouterr().err


def test_eval_imports_no_private_product_helpers() -> None:
    source = (Path(__file__).resolve().parents[2] / "evals" / "notices").glob("*.py")
    text = "\n".join(p.read_text(encoding="utf-8") for p in source)
    assert "register._" not in text
    assert "letters._" not in text
