"""CSV parsing for index values (``month,value[,status]``) and payment periods
(``month,amount[,note]``). UTF-8 with or without a BOM, header optional, at most 2,000 rows.
All or nothing: any bad row raises ``CsvInvalid`` with the list of row errors. A row number is
the file's own line, as a spreadsheet shows it: the header, if any, is row 1. A first row is a
header only when its first cell has no digit, so a bad first data row is reported, not dropped."""

import csv
import io
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Final, cast, get_args

from app.escalation.calc import Status

MAX_ROWS: Final = 2000
MAX_NOTE: Final = 500  # PeriodIn.note
_MONTH_SHAPE: Final = re.compile(r"^\d{4}-\d{2}(-\d{2})?$")
_STATUSES: Final = frozenset(get_args(Status))
_INDEX_DIGITS: Final = (12, 6)  # Numeric(18, 6): integer digits, decimal places
_MONEY_DIGITS: Final = (16, 4)  # Numeric(20, 4)


@dataclass(frozen=True)
class RowError:
    row: int
    error: (
        # bad_month | bad_value | bad_status | bad_note | bad_row | duplicate_month |
        # too_many_rows | bad_encoding | empty_file (row 0: nothing but blank lines or a header)
        str
    )


class CsvInvalid(Exception):
    def __init__(self, rows: list[RowError]) -> None:
        super().__init__(f"{len(rows)} bad row(s)")
        self.rows = rows


def _month(cell: str) -> date | None:
    """The first day of the month named by ``YYYY-MM`` or ``YYYY-MM-01``, else ``None``."""
    if not _MONTH_SHAPE.match(cell):
        return None
    parts = cell.split("-")
    if len(parts) == 3 and parts[2] != "01":
        return None
    try:
        return date(int(parts[0]), int(parts[1]), 1)
    except ValueError:
        return None


def _decimal(cell: str, digits: tuple[int, int], *, allow_zero: bool) -> Decimal | None:
    try:
        value = Decimal(cell)
    except InvalidOperation:
        return None
    if not value.is_finite() or value < 0 or (value == 0 and not allow_zero):
        return None
    exponent = cast(int, value.as_tuple().exponent)
    places = max(-exponent, 0)
    integer_digits = max(value.adjusted() + 1, 1)
    if places > digits[1] or integer_digits > digits[0]:
        return None
    return value


def _rows(data: bytes) -> list[tuple[int, list[str]]]:
    """The non-blank rows, each with its line number in the file."""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise CsvInvalid([RowError(1, "bad_encoding")]) from None
    rows: list[tuple[int, list[str]]] = []
    reader = csv.reader(io.StringIO(text))
    line = 0  # the last line read; a record starts on the line after
    try:
        for row in reader:
            start, line = line + 1, reader.line_num
            if any(cell.strip() for cell in row):
                rows.append((start, [cell.strip() for cell in row]))
    except csv.Error:  # a cell over the field-size limit, or a NUL on older Pythons
        raise CsvInvalid([RowError(line + 1, "bad_row")]) from None
    if rows and not any(ch.isdigit() for ch in rows[0][1][0]):
        rows = rows[1:]  # header
    if not rows:
        raise CsvInvalid([RowError(0, "empty_file")])
    if len(rows) > MAX_ROWS:
        raise CsvInvalid([RowError(rows[MAX_ROWS][0], "too_many_rows")])
    return rows


def _cell(row: list[str], index: int) -> str:
    return row[index] if len(row) > index else ""


def parse_index_csv(data: bytes) -> list[tuple[date, Decimal, Status]]:
    parsed: list[tuple[date, Decimal, Status]] = []
    errors: list[RowError] = []
    seen: set[date] = set()
    for number, row in _rows(data):
        month = _month(row[0])
        if month is None:
            errors.append(RowError(number, "bad_month"))
            continue
        before = len(errors)
        if month in seen:
            errors.append(RowError(number, "duplicate_month"))
        seen.add(month)
        value = _decimal(_cell(row, 1), _INDEX_DIGITS, allow_zero=False)
        if value is None:
            errors.append(RowError(number, "bad_value"))
        status = _cell(row, 2).lower() or "final"
        if status not in _STATUSES:
            errors.append(RowError(number, "bad_status"))
        if len(errors) == before and value is not None:
            parsed.append((month, value, cast(Status, status)))
    if errors:
        raise CsvInvalid(errors)
    return parsed


def parse_period_csv(data: bytes) -> list[tuple[date, Decimal, str | None]]:
    parsed: list[tuple[date, Decimal, str | None]] = []
    errors: list[RowError] = []
    seen: set[date] = set()
    for number, row in _rows(data):
        month = _month(row[0])
        if month is None:
            errors.append(RowError(number, "bad_month"))
            continue
        before = len(errors)
        if month in seen:
            errors.append(RowError(number, "duplicate_month"))
        seen.add(month)
        amount = _decimal(_cell(row, 1), _MONEY_DIGITS, allow_zero=True)
        if amount is None:
            errors.append(RowError(number, "bad_value"))
        note = _cell(row, 2)
        if len(note) > MAX_NOTE or "\x00" in note:
            errors.append(RowError(number, "bad_note"))
        if len(errors) == before and amount is not None:
            parsed.append((month, amount, note or None))
    if errors:
        raise CsvInvalid(errors)
    return parsed
