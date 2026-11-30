"""Every code the tender API or its AI runs can answer has a sentence in the screens, in
English and Arabic (``frontend/lib/tenders-api.ts`` and ``frontend/messages``)."""

import json
import re
from pathlib import Path
from typing import Any, get_args

import pytest

from app.licensing.jobs import SkipReason
from app.tenders import ai_jobs, api

FRONTEND = Path(__file__).resolve().parents[3] / "frontend"
pytestmark = pytest.mark.skipif(
    not (FRONTEND / "messages").is_dir(), reason="the frontend sources are not here"
)


def _codes(literal: Any) -> set[str]:
    found: set[str] = set()
    for arg in get_args(literal):
        found |= {arg} if isinstance(arg, str) else _codes(arg)
    return found


def _listed(name: str) -> set[str]:
    source = (FRONTEND / "lib" / "tenders-api.ts").read_text(encoding="utf-8")
    block = re.search(rf"export const {name} = \[([^\]]*)\]", source)
    assert block is not None, name
    return set(re.findall(r'"([^"]+)"', block.group(1)))


def _messages(language: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(
        (FRONTEND / "messages" / f"{language}.json").read_text(encoding="utf-8")
    )
    tenders: dict[str, Any] = data["tenders"]
    return tenders


def test_every_api_error_code_is_worded() -> None:
    backend = _codes(api.ErrorCode)
    listed = _listed("TENDER_ERROR_CODES")
    assert sorted(backend - listed) == []
    for language in ("en", "ar"):
        worded = _messages(language)["errors"]
        assert sorted(c for c in backend if not worded.get(c)) == [], language


def test_every_run_failure_is_worded() -> None:
    source = Path(ai_jobs.__file__).read_text(encoding="utf-8")
    failed = set(re.findall(r'_fail_now\(\s*run,[^)]*?"([a-z_]+)"', source))
    failed |= set(re.findall(r'"([a-z_]+)" if not rows else "([a-z_]+)"', source)[0])
    failed |= set(re.findall(r'AnalysisError\("([a-z_]+)"\)', source))
    failed |= {"empty_answer", "answer_not_verified", "answer_cut_off"}
    failed |= set(get_args(SkipReason))
    assert {"no_bid", "no_letter", "no_tender", "module_not_licensed"} <= failed
    listed = _listed("RUN_FAILURE_CODES")
    assert sorted(failed - listed) == []
    for language in ("en", "ar"):
        worded = _messages(language)["failed"]
        assert sorted(c for c in failed if not worded.get(c)) == [], language
