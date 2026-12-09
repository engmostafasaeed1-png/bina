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
        ("tender_check", "analysis"),
        ("bid_analysis", "analysis"),
        ("bid_library_match", "analysis"),
        ("tender_recommendation", "analysis"),
    ],
)
def test_task_maps_to_its_job(task: str, job: str) -> None:
    assert job_of(task) == job


def test_unknown_task_raises() -> None:
    with pytest.raises(UnknownTask):
        job_of("nope")


def test_job_constants() -> None:
    assert JOBS == (
        "questions",
        "reading",
        "drafting",
        "links",
        "analysis",
        "agent",
        "agent_fast",
        "agent_quick",
        "agent_review",
    )
    assert CITED_JOBS == {
        "questions",
        "reading",
        "drafting",
        "analysis",
        "agent",
        "agent_quick",
        "agent_review",
    }
    assert GATE_JOB == {
        "questions": "questions",
        "reading": "reading",
        "drafting": "reading",
        "links": "links",
        "analysis": "reading",
        "agent": "reading",
        "agent_fast": "reading",
        "agent_quick": "reading",
        "agent_review": "reading",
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


def _prompt_texts() -> str:
    """Every prompt text of the features the accuracy gate covers: the module-level strings,
    tuples of strings and string tables of ``app.qa.prompts`` and ``app.notices.prompts``."""
    import json

    from app.notices import prompts as notices_prompts
    from app.qa import prompts as qa_prompts

    texts: dict[str, object] = {}
    for module in (qa_prompts, notices_prompts):
        for name, value in sorted(vars(module).items()):
            if name.startswith("__"):
                continue
            if isinstance(value, str):
                texts[f"{module.__name__}.{name}"] = value
            elif isinstance(value, tuple | frozenset) and all(isinstance(v, str) for v in value):
                texts[f"{module.__name__}.{name}"] = (
                    sorted(value) if isinstance(value, frozenset) else list(value)
                )
            elif isinstance(value, dict) and all(isinstance(v, str) for v in value.values()):
                texts[f"{module.__name__}.{name}"] = {str(k): v for k, v in value.items()}
    return json.dumps(texts, sort_keys=True, ensure_ascii=False)


def test_feature_prompts_match_the_recorded_hash() -> None:
    """A pass is bound to ``QV_PROMPT_VERSION``. Changing a feature prompt changes what a pass
    measured: bump ``QV_PROMPT_VERSION``, then record the new hash in ``FEATURE_PROMPTS_SHA256``
    (both in ``app/ai/jobs.py``)."""
    import hashlib

    from app.ai.jobs import FEATURE_PROMPTS_SHA256

    found = hashlib.sha256(_prompt_texts().encode()).hexdigest()
    assert found == FEATURE_PROMPTS_SHA256, (
        f"the feature prompts changed (sha256 {found}): bump QV_PROMPT_VERSION and record the "
        "new hash in FEATURE_PROMPTS_SHA256"
    )
