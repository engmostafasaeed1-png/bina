"""Amount and date parsing: SAP text formats, Excel serials, Arabic-Indic digits."""

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from app.pmo.report import ReportBuilder
from app.pmo.sources.mapping import DateColumns, date_order, parse_amount, parse_date
from app.pmo.sources.profiles import DateOrder, get_profile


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


def settled(
    profile_key: str,
    values: list[object],
    order: DateOrder | None = None,
) -> tuple[list[date | None], list[str], dict[str, list[str]]]:
    """Settle the posting date column over ``values``, then read every value with the choice."""
    profile = get_profile(profile_key)
    assert profile is not None
    columns = DateColumns(
        profile,
        {"posting_date": "Posting Date"},
        order or profile.date_order,
        order_given=order is not None,
    )
    for value in values:
        columns.see({"Posting Date": value})  # type: ignore[dict-item]
    report = ReportBuilder()
    chosen = columns.settle(report)
    formats = chosen.get("posting_date", profile.date_formats)
    read: list[date | None] = []
    for value in values:
        try:
            read.append(parse_date(value, formats))  # type: ignore[arg-type]
        except ValueError:
            read.append(None)
    return read, report.to_json()["warnings"], report.to_json()["warning_details"]


def test_date_order_of_a_format() -> None:
    assert date_order("%d/%m/%Y") == "dmy"
    assert date_order("%m/%d/%Y") == "mdy"
    assert date_order("%Y-%m-%d") == "ymd"
    assert date_order("%d-%b-%Y") == "dmy"
    assert date_order("%d/%m/%Y %H:%M") == "dmy"
    assert date_order("%Y") is None


def test_a_day_above_12_settles_the_whole_column_day_first() -> None:
    # Fusion lists %m/%d/%Y before %d/%m/%Y: cell by cell 03/04 was read 4 March.
    read, warnings, _ = settled("fusion_actuals", ["03/04/2026", "13/04/2026"])

    assert read == [date(2026, 4, 3), date(2026, 4, 13)]
    assert warnings == []


def test_a_day_above_12_settles_the_whole_column_month_first() -> None:
    # The generic profile lists %d/%m/%Y first: a US file must not be half swapped either.
    read, warnings, _ = settled("generic_lines", ["03/04/2026", "04/13/2026"])

    assert read == [date(2026, 3, 4), date(2026, 4, 13)]
    assert warnings == []


def test_an_all_ambiguous_column_uses_the_profile_order_and_warns() -> None:
    read, warnings, details = settled("fusion_actuals", ["03/04/2026", "05/06/2026"])
    assert read == [date(2026, 3, 4), date(2026, 5, 6)]  # fusion: month first
    assert warnings == ["date_order_assumed"]
    assert details == {"date_order_assumed": ["Posting Date"]}

    read, warnings, _ = settled("generic_lines", ["03/04/2026", "05/06/2026"])
    assert read == [date(2026, 4, 3), date(2026, 6, 5)]  # generic: day first
    assert warnings == ["date_order_assumed"]


def test_the_upload_order_overrides_the_profile_and_does_not_warn() -> None:
    read, warnings, _ = settled("fusion_actuals", ["03/04/2026", "05/06/2026"], order="dmy")

    assert read == [date(2026, 4, 3), date(2026, 6, 5)]
    assert warnings == []


def test_the_upload_order_does_not_override_what_the_file_proves() -> None:
    read, _, _ = settled("fusion_actuals", ["03/04/2026", "13/04/2026"], order="mdy")

    assert read == [date(2026, 4, 3), date(2026, 4, 13)]  # 13/04 can only be day first


def test_one_format_for_every_value_needs_no_order() -> None:
    read, warnings, _ = settled("fusion_actuals", ["2026-04-03", "2026-12-01"])

    assert read == [date(2026, 4, 3), date(2026, 12, 1)]
    assert warnings == []


def test_mixed_formats_keep_one_day_month_order_and_skip_what_it_cannot_read() -> None:
    # No one format reads all: ISO stays readable, day first wins (two values against one),
    # and the month-first-only value is a bad date rather than a silent swap.
    read, _, _ = settled(
        "generic_lines", ["2026-04-03", "13/04/2026", "14/04/2026", "04/15/2026", "03/04/2026"]
    )

    assert read == [
        date(2026, 4, 3),
        date(2026, 4, 13),
        date(2026, 4, 14),
        None,
        date(2026, 4, 3),
    ]


def test_date_cells_and_serials_do_not_count() -> None:
    read, warnings, _ = settled(
        "fusion_actuals", [date(2026, 1, 2), Decimal("46421"), "46421", "03/04/2026", "13/04/2026"]
    )

    assert read == [
        date(2026, 1, 2),
        date(2027, 2, 3),
        date(2027, 2, 3),
        date(2026, 4, 3),
        date(2026, 4, 13),
    ]
    assert warnings == []
