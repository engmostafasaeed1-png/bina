"""What the XER and the XML readers share: how a cell becomes a value, which activity is
critical, how a percent complete is held, and how a project is chosen.

Both readers hand these a ``{field: text}`` mapping for one record. A value that makes the record
unusable raises ``BadValue``; the reader counts the record as skipped with its reason.
"""

import re
from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal
from typing import Final

from app.pmo.reasons import ReasonCode
from app.pmo.runner import ImportRefused
from app.pmo.sources.types import ActivityStatus, P6Project

ZERO: Final = Decimal(0)
HUNDRED: Final = Decimal(100)
_CENT: Final = Decimal("0.01")
_NUMBER: Final = re.compile(r"[+-]?(\d+(\.\d*)?|\.\d+)")
_MAX_NUMBER_CHARS: Final = 40
_MAX_ABS: Final = Decimal(10) ** 16  # what numeric(20,4) can hold


class BadValue(Exception):
    """A value in a record that makes it unusable; the record is skipped with ``code``."""

    def __init__(self, code: ReasonCode, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


def refuse_file(reason: str, **more: object) -> ImportRefused:
    return ImportRefused("wrong_file_type", {"reason": reason, **more})


def cell_text(row: dict[str, str], field: str) -> str | None:
    value = row.get(field, "").strip()
    return value or None


def cell_required(row: dict[str, str], field: str) -> str:
    value = cell_text(row, field)
    if value is None:
        raise BadValue("missing_required", f"{field} is empty")
    return value


def cell_date(row: dict[str, str], field: str, formats: Sequence[str]) -> datetime | None:
    """A naive timestamp in one of ``formats`` (offsets, ``24:00`` and the like do not parse)."""
    value = cell_text(row, field)
    if value is None:
        return None
    for fmt in formats:
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            continue
    raise BadValue("bad_date", f"{field}={value[:40]!r}")


def cell_number(row: dict[str, str], field: str) -> Decimal | None:
    """A plain decimal number (no exponent, NaN or infinity) that fits ``numeric(20, 4)``."""
    value = cell_text(row, field)
    if value is None:
        return None
    if len(value) > _MAX_NUMBER_CHARS or not _NUMBER.fullmatch(value):
        raise BadValue("bad_amount", f"{field}={value[:40]!r}")
    number = Decimal(value)
    if abs(number) >= _MAX_ABS:
        raise BadValue("bad_amount", f"{field}={value[:40]!r}")
    return number


def is_critical(
    project: P6Project, status: ActivityStatus, total_float: Decimal | None, driving: bool | None
) -> bool:
    """What P6 stored, not a calculation: complete work is never critical; with the longest-path
    setting P6's driving flag decides; otherwise the stored total float is held to the threshold."""
    if status == "complete":
        return False
    if project.critical_rule == "longest_path":
        return driving is True
    return total_float is not None and total_float <= project.critical_float_hours


def share(done: Decimal, total: Decimal) -> Decimal | None:
    """``done`` out of ``total`` as a percentage, held to 0-100; None when there is no total."""
    if total <= 0:
        return None
    return min(HUNDRED, max(ZERO, done / total * HUNDRED)).quantize(_CENT)


def choose_index(
    codes: list[str],
    project_code: str | None,
    seen_codes: list[str],
    default_code: str | None = None,
) -> int:
    """The index in ``codes`` (the valid candidates' codes) of the project to read.

    ``seen_codes`` lists every project code in the file, including a project whose record was
    skipped, so the user is offered what the file holds. ``default_code`` (the project's code from
    earlier updates) picks the project of a file that holds several when none is named; it never
    overrides ``project_code``, and a file with one project is read whatever its code.
    """
    if not codes:
        raise refuse_file("no_valid_project")
    if project_code is None and len(codes) == 1:
        return 0
    wanted = project_code if project_code is not None else default_code
    matches = [i for i, code in enumerate(codes) if code == wanted]
    if len(matches) == 1:
        return matches[0]
    raise ImportRefused("choose_p6_project", {"codes": seen_codes})
