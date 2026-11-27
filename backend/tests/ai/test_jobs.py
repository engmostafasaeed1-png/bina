"""Task -> job table: the table covers every task the features actually send."""

import re
from pathlib import Path

import pytest

from app.ai.jobs import CITED_JOBS, GATE_JOB, JOBS, UnknownTask, job_of

APP = Path(__file__).parents[2] / "app"


@pytest.mark.parametrize(
    ("task", "job"),
    [
        ("ask_document", "questions"),
        ("notice_register", "reading"),
        ("letter_events", "reading"),
        ("notice_letter", "drafting"),
        ("pmo_link_match", "links"),
    ],
)
def test_task_maps_to_its_job(task: str, job: str) -> None:
    assert job_of(task) == job


def test_unknown_task_raises() -> None:
    with pytest.raises(UnknownTask):
        job_of("nope")


def test_job_constants() -> None:
    assert JOBS == ("questions", "reading", "drafting", "links")
    assert CITED_JOBS == {"questions", "reading", "drafting"}
    assert GATE_JOB == {
        "questions": "questions",
        "reading": "reading",
        "drafting": "reading",
        "links": "links",
    }


def test_every_task_in_the_app_has_a_job() -> None:
    """Scan app/ (outside app/ai) for ``task="..."`` and ``..._TASK = "..."`` literals."""
    pattern = re.compile(r"""(?:\btask\s*=|\b\w*TASK\w*\s*=)\s*["']([a-z_]+)["']""")
    found: dict[str, Path] = {}
    for path in APP.rglob("*.py"):
        if "ai" in path.relative_to(APP).parts[:1]:
            continue
        for task in pattern.findall(path.read_text(encoding="utf-8")):
            found[task] = path
    assert found, "the scan found no task literals; the pattern is stale"
    missing: dict[str, str] = {}
    for task, path in found.items():
        try:
            job_of(task)
        except UnknownTask:
            missing[task] = str(path)
    assert missing == {}
