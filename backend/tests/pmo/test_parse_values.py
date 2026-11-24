"""Amount and date parsing: SAP text formats, Excel serials, Arabic-Indic digits."""

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from app.pmo.sources.mapping import parse_amount, parse_date


@pytest.mark.parametrize(
    ("raw", "decimal", "expected"),
    [
        ("1.234,56-", ",", Decimal("-1234.56")),
        ("-1.234,56", ",", Decimal("-1234.56")),
        ("(1,234.50)", ".", Decimal("-1234.50")),
        ("1,234.50", ".", Decimal("1234.50")),
        ("1 234,5", ",", Decimal("1234.5")),
        ("1234.5", ".", Decimal("1234.5")),
        ("1234,5", ",", Decimal("1234.5")),
        ("١٢٣٤٫٥", ".", Decimal("1234.5")),
        ("١٢٣٤٫٥", ",", Decimal("1234.5")),
        ("١٬٢٣٤٫٥٠", ".", Decimal("1234.50")),
        ("−12", ".", Decimal("-12")),
        ("  7  ", ".", Decimal("7")),
        (Decimal("12.50"), ".", Decimal("12.50")),
        (None, ".", None),
        ("", ".", None),
        ("   ", ",", None),
    ],
)
def test_parse_amount_cases(raw: object, decimal: str, expected: Decimal | None) -> None:
    assert parse_amount(raw, decimal) == expected  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("raw", "decimal"),
    [
        ("abc", "."),
        ("1,234,5", "."),
        ("1234,5", "."),  # a comma that is not a thousands group must not be silently dropped
        ("12-34", "."),
        ("--5", "."),
        ("(5)-", "."),
        ("1e3", "."),
        ("SAR 5", "."),
        (datetime(2027, 1, 1, tzinfo=UTC), "."),
        (date(2027, 1, 1), "."),
        (Decimal("NaN"), "."),
    ],
)
def test_parse_amount_garbage_raises(raw: object, decimal: str) -> None:
    with pytest.raises(ValueError):
        parse_amount(raw, decimal)  # type: ignore[arg-type]


def test_parse_date_cases() -> None:
    assert parse_date("03.02.2027", ["%d.%m.%Y"]) == date(2027, 2, 3)
    assert parse_date("2027-02-03", ["%d.%m.%Y", "%Y-%m-%d"]) == date(2027, 2, 3)
    assert parse_date(Decimal("46421"), ["%d.%m.%Y"]) == date(2027, 2, 3)  # Excel serial
    assert parse_date(Decimal("46421.75"), []) == date(2027, 2, 3)
    assert parse_date("46421", ["%d.%m.%Y"]) == date(2027, 2, 3)  # serial kept as text
    assert parse_date(datetime(2027, 2, 3, 14, 30), []) == date(2027, 2, 3)
    assert parse_date(date(2027, 2, 3), []) == date(2027, 2, 3)
    assert parse_date("٠٣.٠٢.٢٠٢٧", ["%d.%m.%Y"]) == date(2027, 2, 3)
    assert parse_date("2027-02-03 00:00:00", ["%Y-%m-%d"]) == date(2027, 2, 3)
    assert parse_date(None, ["%d.%m.%Y"]) is None
    assert parse_date("  ", ["%d.%m.%Y"]) is None


def test_parse_date_serial_1900_system() -> None:
    assert parse_date(Decimal("61"), []) == date(1900, 3, 1)  # after Excel's phantom 29 Feb 1900
    assert parse_date(Decimal("1"), []) == date(1899, 12, 31)


@pytest.mark.parametrize(
    "raw", ["2027", "1", "31.02.2027", "tomorrow", Decimal("-3"), Decimal("99999999")]
)
def test_parse_date_garbage_raises(raw: object) -> None:
    with pytest.raises(ValueError):
        parse_date(raw, ["%d.%m.%Y"])  # type: ignore[arg-type]
