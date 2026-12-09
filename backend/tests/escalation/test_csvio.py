"""CSV parsing of index values and payment periods: strict, all or nothing."""

import csv
from collections.abc import Callable
from datetime import date
from decimal import Decimal

import pytest

from app.escalation.csvio import CsvInvalid, RowError, parse_index_csv, parse_period_csv


def test_parse_index_csv_with_header_and_bom() -> None:
    data = "\ufeffmonth,value,status\n2025-01,120.0,final\n2025-02-01,121.5,provisional\n"

    rows = parse_index_csv(data.encode("utf-8"))

    assert rows == [
        (date(2025, 1, 1), Decimal("120.0"), "final"),
        (date(2025, 2, 1), Decimal("121.5"), "provisional"),
    ]


def test_parse_index_csv_without_header() -> None:
    rows = parse_index_csv(b"2025-01,120\n")

    assert rows == [(date(2025, 1, 1), Decimal("120"), "final")]


def test_status_defaults_to_final() -> None:
    rows = parse_index_csv(b"2025-01,120\n2025-02,121,\n")

    assert [r[2] for r in rows] == ["final", "final"]


def test_bad_rows_listed() -> None:
    with pytest.raises(CsvInvalid) as caught:
        parse_index_csv(b"2025-13,1\n2025-03,abc\n")

    assert caught.value.rows == [RowError(1, "bad_month"), RowError(2, "bad_value")]


def test_bad_rows_carry_the_file_line_with_the_header_as_row_1() -> None:
    with pytest.raises(CsvInvalid) as caught:
        parse_index_csv(b"month,value\n2025-01,1\n\n2025-02,x,sometimes\n")

    assert caught.value.rows == [RowError(4, "bad_value"), RowError(4, "bad_status")]


@pytest.mark.parametrize("parse", [parse_index_csv, parse_period_csv])
def test_a_bad_first_row_is_reported_not_dropped_as_a_header(
    parse: Callable[[bytes], object],
) -> None:
    with pytest.raises(CsvInvalid) as caught:
        parse(b"2025/01,1\n")

    assert caught.value.rows == [RowError(1, "bad_month")]


def test_a_quoted_multiline_note_keeps_later_rows_on_their_file_line() -> None:
    with pytest.raises(CsvInvalid) as caught:
        parse_period_csv(b'2025-01,1,"two\nlines"\n2025-02,x\n')

    assert caught.value.rows == [RowError(3, "bad_value")]


def test_month_must_be_the_first_day() -> None:
    with pytest.raises(CsvInvalid) as caught:
        parse_index_csv(b"2025-01-15,1\n")

    assert caught.value.rows == [RowError(1, "bad_month")]


@pytest.mark.parametrize("value", ["0", "-5", "nan", "inf", "1.1234567", "1000000000000"])
def test_negative_or_zero_value_refused(value: str) -> None:
    with pytest.raises(CsvInvalid) as caught:
        parse_index_csv(f"2025-01,{value}\n".encode())

    assert caught.value.rows == [RowError(1, "bad_value")]


def test_six_decimals_accepted() -> None:
    assert parse_index_csv(b"2025-01,1.123456\n")[0][1] == Decimal("1.123456")


def test_duplicate_month_refused() -> None:
    with pytest.raises(CsvInvalid) as caught:
        parse_index_csv(b"2025-01,1\n2025-01-01,2\n")

    assert caught.value.rows == [RowError(2, "duplicate_month")]


def test_2001_rows_refused() -> None:
    lines = [f"{2000 + i // 12}-{i % 12 + 1:02d},1" for i in range(2001)]

    with pytest.raises(CsvInvalid) as caught:
        parse_index_csv("\n".join(lines).encode())

    assert [e.error for e in caught.value.rows] == ["too_many_rows"]


def test_2000_rows_accepted() -> None:
    lines = [f"{2000 + i // 12}-{i % 12 + 1:02d},1" for i in range(2000)]

    assert len(parse_index_csv("\n".join(lines).encode())) == 2000


def test_not_utf8_refused() -> None:
    with pytest.raises(CsvInvalid) as caught:
        parse_index_csv(b"2025-01,\xff\xfe\n")

    assert [e.error for e in caught.value.rows] == ["bad_encoding"]


def test_parse_period_csv_with_note() -> None:
    data = "month,amount,note\n2025-01,1000.50,first\n2025-02,0\n"

    rows = parse_period_csv(data.encode("utf-8"))

    assert rows == [
        (date(2025, 1, 1), Decimal("1000.50"), "first"),
        (date(2025, 2, 1), Decimal("0"), None),
    ]


def test_period_amount_negative_refused() -> None:
    with pytest.raises(CsvInvalid) as caught:
        parse_period_csv(b"2025-01,-1\n")

    assert caught.value.rows == [RowError(1, "bad_value")]


@pytest.mark.parametrize(
    "data", [b"", b"\n\n", b"\xef\xbb\xbf", b"month,value,status\n", b"month,value\n\n"]
)
def test_index_csv_without_data_rows_is_empty_file(data: bytes) -> None:
    with pytest.raises(CsvInvalid) as caught:
        parse_index_csv(data)

    assert caught.value.rows == [RowError(0, "empty_file")]


@pytest.mark.parametrize("data", [b"", b"\n\n", b"\xef\xbb\xbf", b"month,amount,note\n"])
def test_period_csv_without_data_rows_is_empty_file(data: bytes) -> None:
    with pytest.raises(CsvInvalid) as caught:
        parse_period_csv(data)

    assert caught.value.rows == [RowError(0, "empty_file")]


def test_period_csv_amount_with_five_decimals_refused() -> None:
    with pytest.raises(CsvInvalid) as caught:
        parse_period_csv(b"2025-01,1.00001\n")

    assert caught.value.rows == [RowError(1, "bad_value")]


def test_period_csv_note_over_500_characters_is_bad_note() -> None:
    data = ("2025-01,100,fine\n2025-02,100," + "x" * 501 + "\n").encode()
    with pytest.raises(CsvInvalid) as caught:
        parse_period_csv(data)

    assert caught.value.rows == [RowError(2, "bad_note")]
    assert parse_period_csv(("2025-01,1," + "x" * 500 + "\n").encode())[0][2] == "x" * 500


def test_period_csv_note_with_nul_is_bad_note() -> None:
    with pytest.raises(CsvInvalid) as caught:
        parse_period_csv(b"2025-01,100,a\x00b\n")

    assert caught.value.rows == [RowError(1, "bad_note")]


@pytest.mark.parametrize("parse", [parse_index_csv, parse_period_csv])
def test_cell_over_field_size_limit_is_bad_row(parse: Callable[[bytes], object]) -> None:
    data = b"2025-01,1\n2025-02,1," + b"y" * (csv.field_size_limit() + 1) + b"\n"
    with pytest.raises(CsvInvalid) as caught:
        parse(data)

    assert caught.value.rows == [RowError(2, "bad_row")]


@pytest.mark.parametrize("parse", [parse_index_csv, parse_period_csv])
def test_nul_in_value_cell_is_a_row_error(parse: Callable[[bytes], object]) -> None:
    with pytest.raises(CsvInvalid) as caught:
        parse(b"2025-01,1\x002\n")

    assert [r.row for r in caught.value.rows] == [1]
    assert caught.value.rows[0].error in {"bad_value", "bad_row"}
