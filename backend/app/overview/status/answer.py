"""Reads the model's answer to the status summary prompt.

The answer is one JSON object: four sections (each ``{"en", "ar"}`` or null) and up to five
decisions (the first five are kept, a missing list is empty). Anything else that does not fit
is rejected as a whole (``None``)."""

import json
import re
from dataclasses import dataclass
from typing import Any, Final

SECTION_KEYS: Final = ("headline", "schedule_cost", "contract", "changes")
NOT_AVAILABLE: Final = {"en": "Not available.", "ar": "غير متاح."}
MAX_DECISIONS: Final = 5

_FENCE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL | re.IGNORECASE)


@dataclass
class Decision:
    figure: str
    en: str
    ar: str


@dataclass
class Answer:
    sections: dict[str, dict[str, str] | None]
    decisions: list[Decision]


def _section(value: Any) -> dict[str, str] | None | bool:
    """The section, None for null, or False when it is malformed."""
    if value is None:
        return None
    if not isinstance(value, dict):
        return False
    en, ar = value.get("en"), value.get("ar")
    if not (isinstance(en, str) and isinstance(ar, str) and en.strip() and ar.strip()):
        return False
    return {"en": en, "ar": ar}


def parse_answer(text: str) -> Answer | None:
    stripped = text.strip()
    fenced = _FENCE.match(stripped)
    if fenced:
        stripped = fenced.group(1)
    try:
        data = json.loads(stripped)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    sections: dict[str, dict[str, str] | None] = {}
    for key in SECTION_KEYS:
        if key not in data:
            return None
        section = _section(data[key])
        if section is False:
            return None
        sections[key] = section  # type: ignore[assignment]
    raw = data.get("decisions", [])
    if not isinstance(raw, list):
        return None
    decisions: list[Decision] = []
    for item in raw[:MAX_DECISIONS]:
        if not isinstance(item, dict):
            return None
        figure, en, ar = item.get("figure"), item.get("en"), item.get("ar")
        if not (isinstance(figure, str) and isinstance(en, str) and isinstance(ar, str)):
            return None
        decisions.append(Decision(figure, en, ar))
    return Answer(sections, decisions)
