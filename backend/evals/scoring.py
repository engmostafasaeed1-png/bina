import re
import unicodedata
from dataclasses import dataclass
from typing import Literal

from app.ai.types import AskResult

_DIACRITICS = re.compile("[ً-ٰٟۖ-ۭـ]")  # harakat, dagger alef, tatweel
_ALEF_FORMS = str.maketrans("أإآٱ", "اااا")
_ARABIC_DIGITS = str.maketrans(
    "٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹",
    "01234567890123456789",
)


def normalize(text: str) -> str:
    """Case-fold and normalise Arabic so spelling variants compare equal.

    Strips diacritics and tatweel; unifies alef forms to bare alef, alef maqsura to ya and
    ta marbuta to ha; maps Arabic-Indic digits to ASCII; collapses whitespace.
    """
    text = unicodedata.normalize("NFKC", text)
    text = _DIACRITICS.sub("", text)
    text = text.translate(_ALEF_FORMS).translate(_ARABIC_DIGITS)
    text = text.replace("ى", "ي").replace("ة", "ه")
    return " ".join(text.casefold().split())


def contains_fact(answer: str, fact: str) -> bool:
    """Normalised containment that never matches inside a larger number.

    A needle starting with a digit must not be preceded by a digit (or by a "." or "," that is
    itself attached to a digit); one ending with a digit must not be followed by a digit (or by
    "." / "," followed by a digit). So "28 days" does not match "128 days" or "2.28 days".
    """
    needle = normalize(fact)
    if not needle:
        return True
    pattern = re.escape(needle)
    if needle[0].isdecimal():
        pattern = r"(?<!\d)(?<!\d[.,])" + pattern
    if needle[-1].isdecimal():
        pattern += r"(?![.,]?\d)"
    return re.search(pattern, answer) is not None


@dataclass(frozen=True)
class Case:
    id: str
    document: str  # path relative to backend/
    question: str
    language: Literal["en", "ar"]
    must_contain: list[str]
    expected_pages: list[int]


@dataclass(frozen=True)
class CaseScore:
    passed: bool
    fact_hits: float
    page_hit: bool


def score_case(case: Case, result: AskResult) -> CaseScore:
    answer = normalize(" ".join(part.text for part in result.parts))
    if case.must_contain:
        found = sum(contains_fact(answer, fact) for fact in case.must_contain)
        fact_hits = found / len(case.must_contain)
    else:
        fact_hits = 1.0
    expected = set(case.expected_pages)
    page_hit = any(
        expected & set(range(c.start_page, c.end_page + 1))
        for part in result.parts
        for c in part.citations
    )
    passed = result.status == "answered" and fact_hits == 1.0 and page_hit
    return CaseScore(passed=passed, fact_hits=fact_hits, page_hit=page_hit)
