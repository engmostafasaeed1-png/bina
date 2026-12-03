"""The letter reading proposes a contractor claim's days and activities (Plan 10, Task 3)."""

import uuid
from typing import Any

import pytest

from app.ai.types import ExtractedRecord
from app.notices.letters import LetterInput, _event
from app.notices.prompts import LETTER_KEYS, LetterDutyLine, letter_instructions
from app.projects.models import ContractRole

NOC: LetterDutyLine = ("20.2.1", "Notice of Claim", "notice_to_send", "An event.", "28 days", "us")


def _read(**extra: str) -> Any:
    loaded = LetterInput(
        contract_id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        title="Letter 1",
        storage_key="k",
        duties=[],
        role="employer",
    )
    fields = {"kind": "other_side_notice", "what": "The contractor claims time.", **extra}
    return _event(uuid.uuid4(), uuid.uuid4(), loaded, ExtractedRecord(fields, []), [])


def test_claimed_days_and_codes_are_read() -> None:
    event = _read(claimed_days="45", activity_codes="A1040, A2110 ,")
    assert event.claimed_days == 45
    assert event.activity_codes == ["A1040", "A2110"]


@pytest.mark.parametrize("raw", ["forty", "-3", "4.5", "45 days", "", "none", "999999999999"])
def test_bad_days_become_none(raw: str) -> None:
    assert _read(claimed_days=raw, activity_codes="").claimed_days is None


def test_empty_or_missing_codes_are_an_empty_list() -> None:
    assert _read(claimed_days="", activity_codes="").activity_codes == []
    assert _read().activity_codes == []
    assert _read().claimed_days is None


def test_codes_are_capped_at_twenty() -> None:
    codes = ", ".join(f"A{n}" for n in range(30))
    assert _read(activity_codes=codes).activity_codes == [f"A{n}" for n in range(20)]


def test_arabic_digits_are_read() -> None:
    assert _read(claimed_days="٤٥").claimed_days == 45


def test_keys_include_the_claim_fields() -> None:
    assert {"claimed_days", "activity_codes"} <= LETTER_KEYS


def test_employer_prompt_asks_for_claimed_time_and_contractor_prompt_does_not() -> None:
    duties = [NOC]
    roles: list[ContractRole] = ["employer", "employer_agent"]
    for role in roles:
        prompt = letter_instructions(duties, role)
        assert "claimed_days" in prompt
        assert "activity_codes" in prompt
        assert "never guess" in prompt
        assert prompt.index("claimed_days") < prompt.index("Write nothing outside the records.")
    contractor = letter_instructions(duties, "contractor")
    assert "claimed_days" not in contractor
    assert "activity_codes" not in contractor
