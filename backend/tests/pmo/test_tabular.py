"""The CSV / XLSX reader: header detection, delimiters, encodings, streaming, safe XLSX."""

import csv
import io
import re
import tracemalloc
import zipfile
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from openpyxl import Workbook

from app.pmo.report import ReportBuilder
from app.pmo.runner import ImportRefused
from app.pmo.sources import tabular
from app.pmo.sources.tabular import open_tabular

CONTENT_TYPES = (
    b'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    b'<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.'
    b'openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>'
)
KNOWN = {"Document Number", "Amount", "Posting Date", "WBS Element"}


def write_xlsx(path: Path, rows: list[list[object]], sheet: str = "Sheet1") -> Path:
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = sheet
    for row in rows:
        ws.append(row)
    wb.save(path)
    return path


def rewrite_zip(
    src_path: Path, dst_path: Path, edit: dict[str, bytes], add: dict[str, bytes]
) -> Path:
    """Copy a zip, replacing the content of some parts (name -> function of nothing) and adding."""
    with zipfile.ZipFile(src_path) as src, zipfile.ZipFile(dst_path, "w") as dst:
        for item in src.infolist():
            dst.writestr(item, edit.get(item.filename, src.read(item.filename)))
        for name, data in add.items():
            dst.writestr(name, data)
    return dst_path


def test_header_found_below_sap_title_rows(tmp_path: Path) -> None:
    path = write_xlsx(
        tmp_path / "cji3.xlsx",
        [
            ["Display Actual Cost Line Items"],
            ["Run on", "2027-02-03"],
            [],
            ["Document Number", "WBS Element", "Amount", "Posting Date", None],
            ["4500", "P1.1", 1234.5, datetime(2027, 2, 3), "ignored"],
            [None, None, None, None, None],
            ["4501", "P1.2", 7, datetime(2027, 2, 4), None],
        ],
    )
    with open_tabular(path, "xlsx", known_headers=KNOWN) as tab:
        assert tab.headers == ["Document Number", "WBS Element", "Amount", "Posting Date"]
        assert tab.header_row == 4
        rows = list(tab.rows)
    assert [n for n, _ in rows] == [5, 7]  # 1-based file rows; the blank row is passed over
    assert rows[0][1] == {
        "Document Number": "4500",
        "WBS Element": "P1.1",
        "Amount": Decimal("1234.5"),
        "Posting Date": datetime(2027, 2, 3),
    }
    assert rows[1][1]["Amount"] == Decimal("7")


def test_header_matching_is_normalised_and_ties_go_to_the_earliest(tmp_path: Path) -> None:
    path = write_xlsx(
        tmp_path / "a.xlsx",
        [
            ["  document   NUMBER ", "amount"],
            ["x", 1],
            ["Document Number", "Amount"],
        ],
    )
    with open_tabular(path, "xlsx", known_headers=KNOWN) as tab:
        assert tab.header_row == 1
        assert tab.headers == ["document NUMBER", "amount"]  # whitespace collapsed, case kept


def test_no_header_is_refused(tmp_path: Path) -> None:
    path = write_xlsx(tmp_path / "n.xlsx", [["a", "b"], [1, 2]])
    with pytest.raises(ImportRefused) as refused, open_tabular(path, "xlsx", known_headers=KNOWN):
        pass
    assert refused.value.code == "no_header"


def test_header_only_searched_in_the_first_20_rows(tmp_path: Path) -> None:
    rows: list[list[object]] = [["note", "x"] for _ in range(20)]
    rows.append(["Document Number", "Amount"])
    path = write_xlsx(tmp_path / "late.xlsx", rows)
    with pytest.raises(ImportRefused) as refused, open_tabular(path, "xlsx", known_headers=KNOWN):
        pass
    assert refused.value.code == "no_header"


def test_named_sheet_and_duplicate_headers(tmp_path: Path) -> None:
    wb = Workbook()
    first = wb.active
    assert first is not None
    first.append(["Document Number", "Amount"])
    second = wb.create_sheet("Lines")
    second.append(["Document Number", "Amount", "Amount"])
    second.append(["D1", 1, 2])
    path = tmp_path / "two.xlsx"
    wb.save(path)
    with open_tabular(path, "xlsx", known_headers=KNOWN, sheet_name="Lines") as tab:
        assert tab.headers == ["Document Number", "Amount", "Amount (2)"]
        assert [r for _, r in tab.rows] == [
            {"Document Number": "D1", "Amount": Decimal("1"), "Amount (2)": Decimal("2")}
        ]
    with (
        pytest.raises(ImportRefused) as refused,
        open_tabular(path, "xlsx", known_headers=KNOWN, sheet_name="Nope"),
    ):
        pass
    assert refused.value.code == "not_tabular"


def test_xlsx_cell_types(tmp_path: Path) -> None:
    path = write_xlsx(
        tmp_path / "t.xlsx",
        [["Document Number", "Amount", "Posting Date"], [4500, 0.1, date(2027, 2, 3)]],
    )
    with open_tabular(path, "xlsx", known_headers=KNOWN) as tab:
        rows = list(tab.rows)
    row = rows[0][1]
    assert row["Document Number"] == Decimal("4500")
    assert row["Amount"] == Decimal("0.1")  # Decimal(str(float)), not the binary expansion
    assert isinstance(row["Posting Date"], datetime)


def test_csv_semicolon_and_cp1256_fallback_warns(tmp_path: Path) -> None:
    text = "Title row\nDocument Number;Amount;Description\n4500;1.234,56-;مشروع\n\n4501;7;x\n"
    path = tmp_path / "ar.csv"
    path.write_bytes(text.encode("cp1256"))
    with open_tabular(path, "csv", known_headers=KNOWN) as tab:
        assert tab.warnings == ["decoded_cp1256"]
        assert tab.headers == ["Document Number", "Amount", "Description"]
        assert tab.header_row == 2
        rows = list(tab.rows)
    assert rows[0] == (
        3,
        {"Document Number": "4500", "Amount": "1.234,56-", "Description": "مشروع"},
    )
    assert rows[1][0] == 5  # the blank line 4 is passed over, numbers stay file rows


def test_csv_utf8_bom_and_each_delimiter(tmp_path: Path) -> None:
    for delimiter in (",", ";", "\t", "|"):
        path = tmp_path / f"d{ord(delimiter)}.csv"
        body = f"Document Number{delimiter}Amount\n4500{delimiter}1\n"
        path.write_bytes(b"\xef\xbb\xbf" + body.encode())
        with open_tabular(path, "csv", known_headers=KNOWN) as tab:
            assert tab.warnings == []
            assert tab.headers == ["Document Number", "Amount"]
            assert [r for _, r in tab.rows] == [{"Document Number": "4500", "Amount": "1"}]


def test_csv_quoted_delimiter_and_short_rows(tmp_path: Path) -> None:
    path = tmp_path / "q.csv"
    path.write_text('Document Number,Amount,Posting Date\n"4,500",1\n', encoding="utf-8")
    with open_tabular(path, "csv", known_headers=KNOWN) as tab:
        assert [r for _, r in tab.rows] == [{"Document Number": "4,500", "Amount": "1"}]


def test_explicit_encoding(tmp_path: Path) -> None:
    path = tmp_path / "l.csv"
    path.write_bytes("Document Number,Amount\nÄ,1\n".encode("latin-1"))
    with open_tabular(path, "csv", known_headers=KNOWN, encoding="latin-1") as tab:
        assert [r["Document Number"] for _, r in tab.rows] == ["Ä"]
    with (
        pytest.raises(ImportRefused) as refused,
        open_tabular(path, "csv", known_headers=KNOWN, encoding="no-such-codec"),
    ):
        pass
    assert refused.value.code == "not_tabular"


def test_sample_rows_do_not_consume_rows(tmp_path: Path) -> None:
    path = tmp_path / "p.csv"
    path.write_text("Document Number,Amount\n" + "".join(f"{i},{i}\n" for i in range(10)))
    with open_tabular(path, "csv", known_headers=KNOWN) as tab:
        sample = tab.sample_rows(5)
        assert len(sample) == 5
        assert [n for n, _ in tab.rows] == list(range(2, 12))


def test_xlsx_with_wrong_dimension_still_reads_all_rows(tmp_path: Path) -> None:
    rows: list[list[object]] = [["Document Number", "Amount"]]
    rows += [[f"D{i}", i] for i in range(50)]
    path = write_xlsx(tmp_path / "dim.xlsx", rows)
    # SAP writers often declare <dimension ref="A1"/>; rewrite the sheet part that way.
    with zipfile.ZipFile(path) as src:
        sheet = re.sub(
            rb'<dimension ref="[^"]*"\s*/>',
            b'<dimension ref="A1"/>',
            src.read("xl/worksheets/sheet1.xml"),
        )
    rewritten = rewrite_zip(path, tmp_path / "dim2.xlsx", {"xl/worksheets/sheet1.xml": sheet}, {})
    with open_tabular(rewritten, "xlsx", known_headers=KNOWN) as tab:
        assert tab.headers == ["Document Number", "Amount"]
        assert sum(1 for _ in tab.rows) == 50


def test_xlsx_external_links_and_macros_are_not_followed(tmp_path: Path) -> None:
    path = write_xlsx(tmp_path / "x.xlsx", [["Document Number", "Amount"], ["D1", 5]])
    link = (
        b'<externalLink xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        b'<externalBook xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/'
        b'relationships" r:id="rId1"/></externalLink>'
    )
    tampered = rewrite_zip(
        path,
        tmp_path / "x2.xlsx",
        {},
        {"xl/externalLinks/externalLink1.xml": link, "xl/vbaProject.bin": b"not executed"},
    )
    with open_tabular(tampered, "xlsx", known_headers=KNOWN) as tab:
        assert [r["Amount"] for _, r in tab.rows] == [Decimal("5")]


def test_xlsx_xml_entity_bomb_is_refused_not_expanded(tmp_path: Path) -> None:
    path = write_xlsx(tmp_path / "b.xlsx", [["Document Number", "Amount"], ["D1", 5]])
    doctype = (
        b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaaaaaaaa">'
        b'<!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">]>'
    )
    with zipfile.ZipFile(path) as src:
        sheet = src.read("xl/worksheets/sheet1.xml")
    sheet = re.sub(rb"^<\?xml[^>]*\?>", b"", sheet)
    bomb = rewrite_zip(
        path, tmp_path / "bomb.xlsx", {"xl/worksheets/sheet1.xml": doctype + sheet}, {}
    )
    with pytest.raises(ImportRefused) as refused:
        with open_tabular(bomb, "xlsx", known_headers=KNOWN) as tab:
            list(tab.rows)
    assert refused.value.code == "not_tabular"


def test_corrupt_xlsx_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "bad.xlsx"
    path.write_bytes(b"PK\x03\x04 this is not a zip")
    with pytest.raises(ImportRefused) as refused, open_tabular(path, "xlsx", known_headers=KNOWN):
        pass
    assert refused.value.code == "not_tabular"


def test_xlsx_zip_bomb_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tabular, "MAX_XLSX_UNCOMPRESSED", 10_000)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("xl/workbook.xml", b"a" * 1_000_000)
        archive.writestr("[Content_Types].xml", CONTENT_TYPES)
    path = tmp_path / "zb.xlsx"
    path.write_bytes(buffer.getvalue())
    with pytest.raises(ImportRefused) as refused, open_tabular(path, "xlsx", known_headers=KNOWN):
        pass
    assert refused.value.code == "not_tabular"


@pytest.mark.slow
def test_xlsx_read_only_streaming_memory(tmp_path: Path) -> None:
    rows = 200_000
    path = tmp_path / "big.xlsx"
    wb = Workbook(write_only=True)
    ws = wb.create_sheet()
    ws.append(["Document Number", "WBS Element", "Amount", "Posting Date"])
    for i in range(rows):
        ws.append([f"D{i}", f"P{i % 50}", i * 0.5, datetime(2027, 2, 3)])
    wb.save(path)

    tracemalloc.start()
    try:
        count = 0
        with open_tabular(path, "xlsx", known_headers=KNOWN) as tab:
            for _ in tab.rows:
                count += 1
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert count == rows
    assert peak < 60 * 1024 * 1024


def test_xlsx_shared_strings_part_over_the_cap_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """openpyxl loads sharedStrings.xml whole; a small zip must not declare a huge one."""
    monkeypatch.setattr(tabular, "MAX_XLSX_LOADED_PART", 100_000)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("xl/workbook.xml", b"<workbook/>")
        archive.writestr("[Content_Types].xml", CONTENT_TYPES)
        archive.writestr("xl/sharedStrings.xml", b"<si><t>a</t></si>" * 20_000)  # 340 KB
    path = tmp_path / "ss.xlsx"
    path.write_bytes(buffer.getvalue())
    assert path.stat().st_size < 10_000  # tiny on disk, huge in memory
    with pytest.raises(ImportRefused) as refused, open_tabular(path, "xlsx", known_headers=KNOWN):
        pass
    assert refused.value.code == "not_tabular"


def test_xlsx_member_with_an_absurd_compression_ratio_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tabular, "RATIO_FLOOR_BYTES", 100_000)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("xl/workbook.xml", b"<workbook/>")
        archive.writestr("[Content_Types].xml", CONTENT_TYPES)
        archive.writestr("xl/worksheets/sheet1.xml", b"a" * 5_000_000)
    path = tmp_path / "ratio.xlsx"
    path.write_bytes(buffer.getvalue())
    with pytest.raises(ImportRefused) as refused, open_tabular(path, "xlsx", known_headers=KNOWN):
        pass
    assert refused.value.code == "not_tabular"


def test_xlsx_with_too_many_entries_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tabular, "MAX_XLSX_ENTRIES", 5)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("xl/workbook.xml", b"<workbook/>")
        archive.writestr("[Content_Types].xml", CONTENT_TYPES)
        for i in range(10):
            archive.writestr(f"xl/junk{i}.xml", b"")
    path = tmp_path / "many.xlsx"
    path.write_bytes(buffer.getvalue())
    with pytest.raises(ImportRefused) as refused, open_tabular(path, "xlsx", known_headers=KNOWN):
        pass
    assert refused.value.code == "not_tabular"


def test_csv_row_numbers_are_file_line_numbers_across_multiline_cells(tmp_path: Path) -> None:
    path = tmp_path / "ml.csv"
    path.write_text(
        'Title\nDocument Number,Amount,Description\n4500,1,"first line\nsecond line"\n'
        "4501,2,x\n\n4502,3,y\n",
        encoding="utf-8",
    )
    with open_tabular(path, "csv", known_headers=KNOWN) as tab:
        assert tab.header_row == 2
        numbers = [n for n, _ in tab.rows]
    assert numbers == [3, 5, 7]  # the multi-line record starts on line 3; blank line 6


@pytest.mark.parametrize("encoding", ["utf-16", "utf-16-le", "utf-16-be"])
def test_utf16_csv_is_detected_and_decoded(tmp_path: Path, encoding: str) -> None:
    text = "Document Number\tAmount\tDescription\n4500\t1.5\tمشروع\n4501\t2\tx\n"
    path = tmp_path / "u16.csv"
    path.write_bytes(text.encode(encoding))  # "utf-16" writes a BOM, the others none
    with open_tabular(path, "csv", known_headers=KNOWN) as tab:
        assert tab.headers == ["Document Number", "Amount", "Description"]
        assert tab.warnings == []
        rows = [r for _, r in tab.rows]
    assert rows[0] == {"Document Number": "4500", "Amount": "1.5", "Description": "مشروع"}
    assert len(rows) == 2


def test_detect_utf16() -> None:
    assert tabular.detect_utf16(b"\xff\xfeA\x00") == "utf-16"
    assert tabular.detect_utf16("a,b,c\n1,2,3\n".encode("utf-16-le")) == "utf-16-le"
    assert tabular.detect_utf16("a,b,c\n1,2,3\n".encode("utf-16-be")) == "utf-16-be"
    assert tabular.detect_utf16(b"plain,ascii,text\n1,2,3\n") is None
    assert tabular.detect_utf16(b"a,b\x00\x01\x02") is None  # binary, not UTF-16
    assert tabular.detect_utf16("مشروع".encode("cp1256") * 20) is None


def test_xlsx_loaded_part_cap_does_not_trust_part_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """openpyxl finds shared strings through [Content_Types].xml, so a renamed part counts."""
    monkeypatch.setattr(tabular, "MAX_XLSX_LOADED_PART", 100_000)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("xl/workbook.xml", b"<workbook/>")
        archive.writestr("[Content_Types].xml", CONTENT_TYPES)
        archive.writestr("xl/s.xml", b"<si><t>a</t></si>" * 20_000)  # declared shared strings
    path = tmp_path / "renamed.xlsx"
    path.write_bytes(buffer.getvalue())
    with pytest.raises(ImportRefused) as refused, open_tabular(path, "xlsx", known_headers=KNOWN):
        pass
    assert refused.value.code == "not_tabular"


def test_xlsx_worksheet_part_may_exceed_the_loaded_part_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Worksheets are streamed, so only the ratio and total limits bound them."""
    monkeypatch.setattr(tabular, "MAX_XLSX_LOADED_PART", 50_000)
    rows: list[list[object]] = [["Document Number", "Amount"]]
    rows += [[i, i] for i in range(10_000)]  # numbers only: no shared strings to grow
    path = write_xlsx(tmp_path / "big_sheet.xlsx", rows)
    with zipfile.ZipFile(path) as archive:
        assert archive.getinfo("xl/worksheets/sheet1.xml").file_size > 50_000
        others = [i for i in archive.infolist() if not i.filename.startswith("xl/worksheets/")]
    assert all(i.file_size <= 50_000 for i in others), "fixture assumption"
    with open_tabular(path, "xlsx", known_headers=KNOWN) as tab:
        assert sum(1 for _ in tab.rows) == 10_000


def test_xlsx_shared_strings_hidden_under_the_worksheets_path_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The worksheet exemption follows the declared content type, not the path."""
    monkeypatch.setattr(tabular, "MAX_XLSX_LOADED_PART", 100_000)
    source = write_xlsx(tmp_path / "base.xlsx", [["Document Number", "Amount"], ["D1", 1]])
    with zipfile.ZipFile(source) as archive:
        content_types = archive.read("[Content_Types].xml")
    sst = (
        b'<Override PartName="/xl/worksheets/ss.xml" ContentType="application/vnd.'
        b'openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>'
    )
    patched = content_types.replace(b"</Types>", sst + b"</Types>")
    path = rewrite_zip(
        source,
        tmp_path / "hidden.xlsx",
        {"[Content_Types].xml": patched},
        {"xl/worksheets/ss.xml": b"<si><t>a</t></si>" * 20_000},
    )
    with pytest.raises(ImportRefused) as refused, open_tabular(path, "xlsx", known_headers=KNOWN):
        pass
    assert refused.value.code == "not_tabular"


@pytest.mark.parametrize("content_types", [None, b"<Types", b"x" * 2_000_000])
def test_xlsx_without_a_usable_content_types_part_is_refused(
    tmp_path: Path, content_types: bytes | None
) -> None:
    source = write_xlsx(tmp_path / "base.xlsx", [["Document Number", "Amount"], ["D1", 1]])
    path = tmp_path / "noct.xlsx"
    with zipfile.ZipFile(source) as src, zipfile.ZipFile(path, "w") as dst:
        for item in src.infolist():
            if item.filename == "[Content_Types].xml":
                if content_types is not None:
                    dst.writestr(item, content_types)
                continue
            dst.writestr(item, src.read(item.filename))
    with pytest.raises(ImportRefused) as refused, open_tabular(path, "xlsx", known_headers=KNOWN):
        pass
    assert refused.value.code == "not_tabular"


SST_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"
SHEET_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"


def _with_overrides(
    tmp_path: Path, overrides: list[tuple[str, str]], member: str = "xl/worksheets/ss.xml"
) -> Path:
    """A real workbook plus extra [Content_Types].xml Overrides and one big extra member."""
    source = write_xlsx(tmp_path / "base.xlsx", [["Document Number", "Amount"], ["D1", 1]])
    with zipfile.ZipFile(source) as archive:
        content_types = archive.read("[Content_Types].xml")
    extra = b"".join(
        f'<Override PartName="{name}" ContentType="{kind}"/>'.encode() for name, kind in overrides
    )
    patched = content_types.replace(b"</Types>", extra + b"</Types>")
    return rewrite_zip(
        source,
        tmp_path / "overrides.xlsx",
        {"[Content_Types].xml": patched},
        {member: b"<si><t>a</t></si>" * 20_000},
    )


@pytest.mark.parametrize(
    "overrides",
    [
        # openpyxl's find(SHARED_STRINGS) takes the sharedStrings Override and loads it whole.
        [("/xl/worksheets/ss.xml", SHEET_TYPE), ("/xl/worksheets/ss.xml", SST_TYPE)],
        [("/xl/worksheets/ss.xml", SST_TYPE), ("/xl/worksheets/ss.xml", SHEET_TYPE)],
        [("/xl/worksheets/ss.xml", SHEET_TYPE), ("/xl/worksheets/ss.xml", SHEET_TYPE)],
        [("/xl/worksheets/ss.xml", SHEET_TYPE), ("/XL/Worksheets/SS.xml", SST_TYPE)],
        [("/xl/worksheets/ss.xml", SHEET_TYPE), ("xl/worksheets/ss.xml", SST_TYPE)],
        [("/xl/worksheets/ss.xml", SHEET_TYPE), ("//xl/worksheets/ss.xml", SST_TYPE)],
    ],
)
def test_xlsx_duplicate_overrides_for_one_part_are_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, overrides: list[tuple[str, str]]
) -> None:
    monkeypatch.setattr(tabular, "MAX_XLSX_LOADED_PART", 100_000)
    path = _with_overrides(tmp_path, overrides)
    with pytest.raises(ImportRefused) as refused:
        tabular._check_zip(path)  # the zip pre-check itself refuses, before openpyxl runs
    assert refused.value.code == "not_tabular"


@pytest.mark.parametrize(
    ("part_name", "member"),
    [
        ("/XL/worksheets/ss.xml", "xl/worksheets/ss.xml"),  # zip names are case-sensitive
        ("xl/worksheets/ss.xml", "xl/worksheets/ss.xml"),  # openpyxl strips exactly one char
        ("//xl/worksheets/ss.xml", "xl/worksheets/ss.xml"),
        ("/xl/styles.xml", "xl/styles.xml"),  # openpyxl reads styles whole by name
        ("/xl/theme/theme1.xml", "xl/theme/theme1.xml"),
        ("/xl/_rels/workbook.xml.rels", "xl/_rels/workbook.xml.rels"),
    ],
)
def test_xlsx_near_miss_worksheet_declaration_does_not_exempt_a_member(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, part_name: str, member: str
) -> None:
    monkeypatch.setattr(tabular, "MAX_XLSX_LOADED_PART", 100_000)
    source = write_xlsx(tmp_path / "base.xlsx", [["Document Number", "Amount"], ["D1", 1]])
    with zipfile.ZipFile(source) as archive:
        content_types = archive.read("[Content_Types].xml")
        existing = set(archive.namelist())
    # Drop any Override already naming this member so only the forged one remains.
    text = re.sub(
        rb'<Override PartName="/' + re.escape(member.encode()) + rb'"[^>]*/>', b"", content_types
    )
    forged = f'<Override PartName="{part_name}" ContentType="{SHEET_TYPE}"/>'.encode()
    patched = text.replace(b"</Types>", forged + b"</Types>")
    big = b"<si><t>a</t></si>" * 20_000
    path = rewrite_zip(
        source,
        tmp_path / "near.xlsx",
        {"[Content_Types].xml": patched, member: big},
        {} if member in existing else {member: big},
    )
    with pytest.raises(ImportRefused) as refused:
        tabular._check_zip(path)  # the zip pre-check itself refuses, before openpyxl runs
    assert refused.value.code == "not_tabular"


def test_xlsx_duplicate_zip_member_names_are_refused(tmp_path: Path) -> None:
    source = write_xlsx(tmp_path / "base.xlsx", [["Document Number", "Amount"], ["D1", 1]])
    path = tmp_path / "dupe.xlsx"
    with zipfile.ZipFile(source) as src, zipfile.ZipFile(path, "w") as dst:
        for item in src.infolist():
            dst.writestr(item, src.read(item.filename))
        with pytest.warns(UserWarning, match="Duplicate name"):
            dst.writestr("xl/worksheets/sheet1.xml", b"<worksheet/>")
    with pytest.raises(ImportRefused) as refused:
        tabular._check_zip(path)  # the zip pre-check itself refuses, before openpyxl runs
    assert refused.value.code == "not_tabular"


CHARTSHEET_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/chartsheet"
WORKBOOK_RELS = "xl/_rels/workbook.xml.rels"


def _relinked(tmp_path: Path, rels_edit: bytes, extra_rel: bytes = b"") -> Path:
    """A real workbook whose sheet1 is grown past a 100 kB cap and whose workbook rels change."""
    rows: list[list[object]] = [["Document Number", "Amount"]]
    rows += [[i, i] for i in range(10_000)]
    source = write_xlsx(tmp_path / "base.xlsx", rows)
    with zipfile.ZipFile(source) as archive:
        rels = archive.read(WORKBOOK_RELS)
        assert archive.getinfo("xl/worksheets/sheet1.xml").file_size > 100_000
    worksheet_rel = b"http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet"
    patched = rels.replace(worksheet_rel, rels_edit).replace(
        b"</Relationships>", extra_rel + b"</Relationships>"
    )
    return rewrite_zip(source, tmp_path / "relinked.xlsx", {WORKBOOK_RELS: patched}, {})


def test_xlsx_worksheet_linked_as_a_chartsheet_is_capped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """openpyxl reads a chartsheet-linked part whole, whatever its content type says."""
    monkeypatch.setattr(tabular, "MAX_XLSX_LOADED_PART", 100_000)
    path = _relinked(tmp_path, CHARTSHEET_REL.encode())
    with pytest.raises(ImportRefused) as refused:
        tabular._check_zip(path)
    assert refused.value.code == "not_tabular"


def test_xlsx_worksheet_also_linked_as_a_chartsheet_is_capped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tabular, "MAX_XLSX_LOADED_PART", 100_000)
    extra = f'<Relationship Id="rX" Type="{CHARTSHEET_REL}" Target="worksheets/sheet1.xml"/>'
    path = _relinked(
        tmp_path,
        b"http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet",
        extra.encode(),
    )
    with pytest.raises(ImportRefused) as refused:
        tabular._check_zip(path)
    assert refused.value.code == "not_tabular"


def test_xlsx_worksheet_without_workbook_rels_is_capped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tabular, "MAX_XLSX_LOADED_PART", 100_000)
    rows: list[list[object]] = [["Document Number", "Amount"]]
    rows += [[i, i] for i in range(10_000)]
    source = write_xlsx(tmp_path / "base.xlsx", rows)
    path = tmp_path / "norels.xlsx"
    with zipfile.ZipFile(source) as src, zipfile.ZipFile(path, "w") as dst:
        for item in src.infolist():
            if item.filename != WORKBOOK_RELS:
                dst.writestr(item, src.read(item.filename))
    with pytest.raises(ImportRefused) as refused:
        tabular._check_zip(path)
    assert refused.value.code == "not_tabular"


def test_xlsx_workbook_part_elsewhere_is_refused(tmp_path: Path) -> None:
    """openpyxl finds the workbook by content type; only xl/workbook.xml is accepted."""
    source = write_xlsx(tmp_path / "base.xlsx", [["Document Number", "Amount"], ["D1", 1]])
    with zipfile.ZipFile(source) as archive:
        content_types = archive.read("[Content_Types].xml")
    patched = content_types.replace(b'PartName="/xl/workbook.xml"', b'PartName="/xl/other.xml"')
    assert patched != content_types, "fixture assumption"
    path = rewrite_zip(
        source, tmp_path / "wb.xlsx", {"[Content_Types].xml": patched}, {"xl/other.xml": b"<x/>"}
    )
    with pytest.raises(ImportRefused) as refused:
        tabular._check_zip(path)
    assert refused.value.code == "not_tabular"


def test_xlsx_row_wider_than_excel_is_refused(tmp_path: Path) -> None:
    rows: list[list[object]] = [["Document Number", "Amount"], ["D1", 1]]
    path = write_xlsx(tmp_path / "wide.xlsx", rows)
    with zipfile.ZipFile(path) as archive:
        sheet = archive.read("xl/worksheets/sheet1.xml")
    # A cell in column XFE (16,385) makes openpyxl pad the row past Excel's 16,384 columns.
    wide = sheet.replace(b"</row></sheetData>", b'<c r="XFE3" t="n"><v>1</v></c></row></sheetData>')
    assert wide != sheet, "fixture assumption"
    wide_path = rewrite_zip(path, tmp_path / "wider.xlsx", {"xl/worksheets/sheet1.xml": wide}, {})
    with pytest.raises(ImportRefused) as refused:
        with open_tabular(wide_path, "xlsx", known_headers=KNOWN) as tab:
            list(tab.rows)
    assert refused.value.code == "not_tabular"


def test_row_at_excel_width_is_read(tmp_path: Path) -> None:
    path = tmp_path / "edge.csv"
    header = ["Document Number", "Amount"] + [f"c{i}" for i in range(16_382)]
    path.write_text(",".join(header) + "\n" + ",".join(["D1", "1"] + ["x"] * 16_382) + "\n")
    with open_tabular(path, "csv", known_headers=KNOWN) as tab:
        assert len(list(tab.rows)) == 1


def test_csv_row_wider_than_excel_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "wide.csv"
    path.write_text("Document Number,Amount\nD1,1" + ",x" * 16_383 + "\n")
    with pytest.raises(ImportRefused) as refused:
        with open_tabular(path, "csv", known_headers=KNOWN) as tab:
            list(tab.rows)
    assert refused.value.code == "not_tabular"


@pytest.mark.parametrize(("length", "refused"), [(32_767, False), (32_768, True)])
def test_cell_longer_than_excel_allows_is_refused(
    tmp_path: Path, length: int, refused: bool
) -> None:
    # openpyxl truncates text to 32,767 on write, so the long value goes into the sheet XML.
    path = write_xlsx(tmp_path / "long.xlsx", [["Document Number", "Amount"], ["PLACEHOLDER", 1]])
    with zipfile.ZipFile(path) as archive:
        sheet = archive.read("xl/worksheets/sheet1.xml")
    patched = sheet.replace(b"PLACEHOLDER", b"D" * length)
    assert patched != sheet, "fixture assumption"
    long_path = rewrite_zip(
        path, tmp_path / "longer.xlsx", {"xl/worksheets/sheet1.xml": patched}, {}
    )
    if not refused:
        with open_tabular(long_path, "xlsx", known_headers=KNOWN) as tab:
            assert len(str(next(iter(tab.rows))[1]["Document Number"])) == length
        return
    with pytest.raises(ImportRefused) as error:
        with open_tabular(long_path, "xlsx", known_headers=KNOWN) as tab:
            list(tab.rows)
    assert error.value.code == "not_tabular"


def test_csv_cell_over_the_limit_skips_its_row_and_is_counted(tmp_path: Path) -> None:
    path = tmp_path / "long.csv"
    long_cell = "L" * 40_000
    huge_cell = "H" * 300_000  # past the csv module's own default field limit too
    path.write_text(
        "Document Number,Amount\nD1,1\n"
        f"D2,{long_cell}\nD3,3\n"
        f"D4,{huge_cell}\nD5,5\nD6,{'e' * 32_767}\n"
    )
    report = ReportBuilder()
    limit_before = csv.field_size_limit()

    with open_tabular(path, "csv", known_headers=KNOWN, report=report) as tab:
        read = [(number, row["Document Number"]) for number, row in tab.rows]

    assert csv.field_size_limit() == limit_before  # raised only while reading

    assert read == [(2, "D1"), (4, "D3"), (6, "D5"), (7, "D6")]
    out = report.to_json()
    assert out["counts"]["skipped"] == 2
    assert out["skipped_by_reason"] == {"cell_too_long": 2}
    assert [(r["row"], r["code"]) for r in out["skipped_rows"]] == [
        (3, "cell_too_long"),
        (5, "cell_too_long"),
    ]


def test_csv_cell_over_the_limit_without_a_report_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "long.csv"
    path.write_text("Document Number,Amount\nD1," + "L" * 32_768 + "\n")
    with pytest.raises(ImportRefused) as refused:
        with open_tabular(path, "csv", known_headers=KNOWN) as tab:
            list(tab.rows)
    assert refused.value.code == "not_tabular"
