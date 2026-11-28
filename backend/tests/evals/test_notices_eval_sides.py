"""The notices eval reads cases from both sides: ``contract_role``, ``owed_by``, event sides."""

import shutil
from datetime import date
from pathlib import Path

import pytest
import yaml

from app.ai.fake_backend import FakeBackend
from app.ai.types import Citation, ExtractedRecord, ExtractRequest, ExtractResult
from app.notices.sides import OwedBy
from evals.notices import run as eval_run
from evals.notices.run import main
from evals.notices.scoring import Duty, Event, score_duties, score_events

CASES = Path(__file__).resolve().parents[2] / "evals" / "notices" / "cases"
CONTRACTOR_FILES = ("synthetic_contract_fidic2017.yaml", "letters.yaml")
EMPLOYER_FILES = ("synthetic_contract_fidic2017_employer.yaml", "letters_employer.yaml")


def _cases_dir(tmp_path: Path, *names: str) -> Path:
    folder = tmp_path / "cases"
    folder.mkdir()
    for name in names:
        shutil.copy(CASES / name, folder / name)
    return folder


def _duty(ref: str, kind: str, owed_by: OwedBy) -> Duty:
    return Duty(ref, kind, 14, "calendar_days", None, owed_by)


# --- Scoring ------------------------------------------------------------------------


def test_scoring_counts_owed_by() -> None:
    """The right kind on the wrong side is a miss, and the found one is an extra."""
    expected = [
        _duty("20.2.1", "notice_to_send", "us"),
        _duty("20.2.1", "notice_to_send", "other_side"),
    ]
    wrong = score_duties(expected, [_duty("20.2.1", "notice_to_send", "us")] * 2)
    assert (wrong.correct, wrong.recall, wrong.precision) == (1, 0.5, 0.5)
    assert [d.owed_by for d in wrong.missed] == ["other_side"]
    assert [d.owed_by for d in wrong.extra] == ["us"]
    # Without a side given, a duty is ours (positional construction keeps working, F21).
    assert Duty("1", "claim", None, None, None).owed_by == "us"
    both = score_duties(expected, list(reversed(expected)))
    assert both.correct == 2


def test_event_side_is_part_of_the_key() -> None:
    """Two events of one clause and kind on different sides do not collide (ruling F3)."""
    day = date(2026, 10, 9)
    expected = [
        Event("20.2.1", "trigger", day, "us"),
        Event("20.2.1", "trigger", day, "other_side"),
    ]
    assert score_events(expected, list(reversed(expected))).hits == 2
    assert score_events(expected, [Event("20.2.1", "trigger", day, "us")] * 2).hits == 1
    assert Event("20.2.1", "trigger", day).owed_by == "us"


# --- Cases and runs -----------------------------------------------------------------


def test_loader_reads_role_and_sides() -> None:
    cases = eval_run.load_cases(CASES)
    roles = {c.id: c.contract_role for c in cases.contracts}
    assert roles == {
        "synthetic-fidic2017": "contractor",
        "synthetic-fidic2017-employer": "employer",
    }
    employer = next(c for c in cases.contracts if c.contract_role == "employer")
    sides = sorted((d.duty.clause_ref, d.duty.owed_by) for d in employer.duties)
    assert ("20.2.1", "us") in sides and ("20.2.1", "other_side") in sides
    assert ("14.6", "us") in sides and ("14.7", "us") in sides
    contractor = next(c for c in cases.contracts if c.contract_role == "contractor")
    # Only the Engineer's 20.2.2 period is the other side's on the contractor project (F17).
    assert [d.duty.clause_ref for d in contractor.duties if d.duty.owed_by == "other_side"] == [
        "20.2.2"
    ]
    kinds = {e.event.kind for c in cases.letters for e in c.events}
    assert "other_side_notice" in kinds


async def test_employer_case_runs_fake_full_score(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = _cases_dir(tmp_path, *EMPLOYER_FILES)
    assert await main(["--backend", "fake", "--min-recall", "1.0", "--cases-dir", str(folder)]) == 0
    out = capsys.readouterr().out
    assert "duty recall: 12/12 = 100%" in out
    assert "duty precision: 12/12 = 100%" in out
    assert "event recall: 5/5 = 100%" in out
    assert "due dates correct: 6/6 = 100%" in out
    assert "    missed" not in out and "    extra " not in out


async def test_contractor_cases_unchanged_scores(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = _cases_dir(tmp_path, *CONTRACTOR_FILES)
    assert await main(["--backend", "fake", "--min-recall", "1.0", "--cases-dir", str(folder)]) == 0
    out = capsys.readouterr().out
    assert "duty recall: 13/13 = 100%" in out
    assert "duty precision: 13/13 = 100%" in out
    # Without an Arabic font (as in CI) the one Arabic letter is skipped: 4 events, 9 dues.
    if "skipped:" in out:
        assert "event recall: 4/4 = 100%" in out
        assert "due dates correct: 9/9 = 100%" in out
    else:
        assert "event recall: 5/5 = 100%" in out
        assert "due dates correct: 10/10 = 100%" in out


async def test_a_read_with_no_sides_misses_the_employer_pairs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A model that never says who owes a duty gets only our side right: the other side's
    duties and the split halves are misses, and recall falls (not a plumbing pass)."""
    folder = _cases_dir(tmp_path, EMPLOYER_FILES[0])
    case = eval_run.load_cases(folder).contracts[0]
    records = [
        {
            "clause_ref": e.duty.clause_ref,
            "title": e.title,
            "kind": e.duty.kind,
            "period_value": "" if e.duty.period_value is None else str(e.duty.period_value),
            "period_unit": e.duty.period_unit or "",
            "standard_only": "no",
        }
        for e in case.duties
        if e.duty.owed_by == "us"
    ]

    class Scripted(FakeBackend):
        async def extract(self, req: ExtractRequest) -> ExtractResult:
            cited = Citation(req.documents[0].document_id, req.documents[0].title, 1, 1, "x")
            return ExtractResult(
                "done", [ExtractedRecord(r, [cited]) for r in records], 0, "scripted", 0, 0
            )

    backend = Scripted()
    assert await main(["--backend", "fake", "--cases-dir", str(folder)], backend=backend) == 1
    out = capsys.readouterr().out
    assert "missed 20.2.1 notice_to_send [other_side]" in out
    assert "missed 16.1 notice_to_send [other_side]" in out
    assert "duty recall: 6/12 = 50%" in out


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"contract_role": "tenant"}, "contract_role"),
        (
            {
                "expected_duties": [
                    {
                        "clause_ref": "1",
                        "kind": "claim",
                        "period_value": 1,
                        "period_unit": "calendar_days",
                        "owed_by": "them",
                    }
                ]
            },
            "owed_by",
        ),
    ],
)
async def test_invalid_role_or_side_is_reported(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], change: dict[str, object], message: str
) -> None:
    case = yaml.safe_load((CASES / EMPLOYER_FILES[0]).read_text(encoding="utf-8"))
    case.update(change)
    (tmp_path / "bad.yaml").write_text(yaml.safe_dump(case), encoding="utf-8")
    assert await main(["--backend", "fake", "--cases-dir", str(tmp_path)]) == 2
    assert message in capsys.readouterr().err
