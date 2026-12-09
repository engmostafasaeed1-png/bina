"""The numbers check: every number a status summary writes must come from its figures.

Pure Python. English and Arabic text are both read; Arabic-Indic digits and separators are
normalised first. A number written in the text matches a numeric figure, equal or rounded to
the 1 or 2 decimals it is written with. A date written as ``YYYY-MM-DD`` matches the date of a
date figure as a whole; a date figure gives no loose year, month or day."""

import re
from collections.abc import Iterable
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

_DIGITS = {ord(c): str(i) for i, c in enumerate("٠١٢٣٤٥٦٧٨٩")}
_DIGITS.update({ord(c): str(i) for i, c in enumerate("۰۱۲۳۴۵۶۷۸۹")})
_DATE = r"(?<!\d)\d{4}-\d{2}-\d{2}(?!\d)"
# thousands groups are a first group of 1-3 digits then groups of exactly 3: "1,234" is one
# number, "1,2" is two
_NUMBER = re.compile(rf"{_DATE}|\d{{1,3}}(?:[,٬]\d{{3}})+(?!\d)(?:[.٫]\d+)?|\d+(?:[.٫]\d+)?")
_PLAIN = re.compile(r"-?\d+(?:\.\d+)?")
_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def numbers_in(text: str) -> list[str]:
    """Each number as written, digits as ASCII, thousands separators dropped, in order. An ISO
    date (``2027-01-11``) is one item, returned as the date string."""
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
    """Absolute value of every numeric leaf (a numeric string counts, a date does not)."""
    found: set[Decimal] = set()
    for leaf in _leaves(figures):
        if isinstance(leaf, bool):
            continue
        if isinstance(leaf, (int, Decimal)):
            found.add(abs(Decimal(leaf)))
        elif isinstance(leaf, float):
            found.add(abs(Decimal(str(leaf))))
        elif isinstance(leaf, str) and _PLAIN.fullmatch(leaf.strip()):
            found.add(abs(Decimal(leaf.strip())))
    return found


def figure_dates(figures: Any) -> set[str]:
    """The ``YYYY-MM-DD`` date of every date or datetime leaf (an ISO string counts)."""
    found: set[str] = set()
    for leaf in _leaves(figures):
        if isinstance(leaf, datetime):
            found.add(leaf.date().isoformat())
        elif isinstance(leaf, date):
            found.add(leaf.isoformat())
        elif isinstance(leaf, str) and _ISO_DATE.match(leaf.strip()):
            try:
                found.add(datetime.fromisoformat(leaf.strip()).date().isoformat())
            except ValueError:
                continue
    return found


def _matches(written: str, figures: set[Decimal]) -> bool:
    value = Decimal(written)
    decimals = len(written.split(".")[1]) if "." in written else 0
    for figure in figures:
        if value == figure:
            return True
        if decimals in (1, 2):  # a rounded figure; a whole number must equal its figure
            try:
                if value == figure.quantize(Decimal(1).scaleb(-decimals), ROUND_HALF_UP):
                    return True
            except InvalidOperation:
                continue
    return False


def unmatched(texts: Iterable[str], figures: Any) -> list[str]:
    """Numbers as written that match no figure, de-duplicated, in order of appearance."""
    allowed, dates = figure_numbers(figures), figure_dates(figures)
    out: list[str] = []
    for text in texts:
        for written in numbers_in(text):
            if written in out:
                continue
            if _ISO_DATE.fullmatch(written):
                ok = written in dates
            else:
                ok = _matches(written, allowed)
            if not ok:
                out.append(written)
    return out
