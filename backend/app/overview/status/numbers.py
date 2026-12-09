"""The numbers check: every number a status summary writes must come from its figures.

Pure Python. English and Arabic text are both read; Arabic-Indic digits and separators are
normalised first."""

import re
from collections.abc import Iterable
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

_DIGITS = {ord(c): str(i) for i, c in enumerate("٠١٢٣٤٥٦٧٨٩")}
_DIGITS.update({ord(c): str(i) for i, c in enumerate("۰۱۲۳۴۵۶۷۸۹")})
_NUMBER = re.compile(r"\d+(?:[,٬]\d+)*(?:[.٫]\d+)?")
_PLAIN = re.compile(r"-?\d+(?:\.\d+)?")
_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def numbers_in(text: str) -> list[str]:
    """Each number as written, digits as ASCII, thousands separators dropped, in order."""
    out: list[str] = []
    for match in _NUMBER.finditer(text.translate(_DIGITS)):
        out.append(re.sub(r"[,٬]", "", match.group()).replace("٫", "."))
    return out


def _leaves(value: Any) -> Iterable[Any]:
    if isinstance(value, dict):
        for item in value.values():
            yield from _leaves(item)
    elif isinstance(value, (list, tuple, set)):
        for item in value:
            yield from _leaves(item)
    else:
        yield value


def figure_numbers(figures: Any) -> set[Decimal]:
    """Absolute value of every numeric leaf, and year, month and day of every ISO date."""
    found: set[Decimal] = set()
    for leaf in _leaves(figures):
        if isinstance(leaf, bool):
            continue
        if isinstance(leaf, (int, Decimal)):
            found.add(abs(Decimal(leaf)))
        elif isinstance(leaf, float):
            found.add(abs(Decimal(str(leaf))))
        elif isinstance(leaf, (date, datetime)):
            found.update(Decimal(p) for p in (leaf.year, leaf.month, leaf.day))
        elif isinstance(leaf, str):
            text = leaf.strip()
            if _PLAIN.fullmatch(text):
                found.add(abs(Decimal(text)))
            elif _ISO_DATE.match(text):
                try:
                    parsed = datetime.fromisoformat(text)
                except ValueError:
                    continue
                found.update(Decimal(p) for p in (parsed.year, parsed.month, parsed.day))
    return found


def _matches(written: str, figures: set[Decimal]) -> bool:
    value = Decimal(written)
    decimals = len(written.split(".")[1]) if "." in written else 0
    for figure in figures:
        if value == figure:
            return True
        if decimals <= 2 and value == figure.quantize(Decimal(1).scaleb(-decimals), ROUND_HALF_UP):
            return True
    return False


def unmatched(texts: Iterable[str], figures: Any) -> list[str]:
    """Numbers as written that match no figure, de-duplicated, in order of appearance."""
    allowed = figure_numbers(figures)
    out: list[str] = []
    for text in texts:
        for written in numbers_in(text):
            if written not in out and not _matches(written, allowed):
                out.append(written)
    return out
