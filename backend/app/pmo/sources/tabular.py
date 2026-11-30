"""Read a CSV or XLSX export row by row, finding the header row among the title rows.

``open_tabular`` never reads the whole file into memory: CSV is read through the ``csv`` module
on a text stream, XLSX through ``openpyxl`` in read-only mode (the shared-string table is the one
thing it keeps whole). An XLSX is read for its cell values only: formulas are not evaluated
(``data_only``), external links and macros are not loaded or run (``keep_links=False``,
``keep_vba=False``), the XML is parsed with ``defusedxml`` (entity declarations are refused), and
a zip is refused before it is opened when it has too many entries, would expand past
``MAX_XLSX_UNCOMPRESSED``, has duplicate member names or a part named by two content-type
Overrides, holds any member not declared a worksheet by its one Override past
``MAX_XLSX_LOADED_PART`` (openpyxl loads shared strings and styles whole, and finds shared
strings by content type, so part names are not trusted) unless the workbook also links it as a
worksheet and nothing else, or has a large member that deflates by more than
``MAX_COMPRESSION_RATIO``. A row wider than ``MAX_ROW_CELLS`` or a cell longer than
``MAX_CELL_CHARS`` (Excel's limits) is refused as it streams, in CSV and XLSX alike, with one
exception: a CSV cell over the limit (a long Aconex recipient list) skips its row, counted in the
report as ``cell_too_long``, when the caller passes a ``ReportBuilder``. The csv module's own
field limit is raised to ``CSV_FIELD_LIMIT`` around each read for that; a cell past it is still
``not_tabular``.

Every file problem is an ``ImportRefused``: ``no_header`` when no row looks like a header,
``not_tabular`` when the file cannot be read as a table.
"""

import codecs
import csv
import posixpath
import unicodedata
import zipfile
import zlib
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from itertools import chain, islice
from pathlib import Path
from typing import Any, Final, Literal
from xml.etree.ElementTree import ParseError

from defusedxml import DefusedXmlException
from defusedxml.ElementTree import fromstring as parse_xml
from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from openpyxl.xml.constants import (
    ARC_APP,
    ARC_CONTENT_TYPES,
    ARC_CORE,
    ARC_CUSTOM,
    ARC_STYLE,
    ARC_THEME,
    ARC_WORKBOOK,
    REL_NS,
    XLSM,
    XLSX,
    XLTM,
    XLTX,
)

from app.pmo.report import ReportBuilder
from app.pmo.runner import ImportRefused

CellValue = str | Decimal | datetime | date | None
Row = tuple[int, dict[str, CellValue]]

HEADER_SEARCH_ROWS: Final = 20
SNIFF_BYTES: Final = 64 * 1024
DELIMITERS: Final = (",", ";", "\t", "|")
MAX_XLSX_UNCOMPRESSED: Final = 4 * 1024**3  # what a 512 MB upload may legitimately expand to
# openpyxl keeps shared strings and styles whole in memory even in read-only mode, and locates
# them through [Content_Types].xml, not by name: every member but a streamed worksheet is capped.
MAX_XLSX_LOADED_PART: Final = 256 * 1024**2
WORKSHEET_TYPE: Final = "application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"
CONTENT_TYPES_PART: Final = "[Content_Types].xml"
# Names openpyxl reads whole by fixed path, whatever [Content_Types].xml says they are.
WHOLE_LOADED_NAMES: Final = frozenset(
    name.casefold()
    for name in (
        ARC_CONTENT_TYPES,
        ARC_WORKBOOK,
        ARC_STYLE,
        ARC_THEME,
        ARC_CORE,
        ARC_APP,
        ARC_CUSTOM,
    )
)
MAX_CONTENT_TYPES_BYTES: Final = 1024 * 1024
MAX_XLSX_ENTRIES: Final = 10_000
# openpyxl picks how to read a sheet from its workbook relationship type: a chartsheet link is
# parsed whole, so only a worksheet link (plus a worksheet Override) earns the exemption.
WORKBOOK_RELS_PART: Final = "xl/_rels/workbook.xml.rels"
WORKSHEET_REL: Final = REL_NS + "/worksheet"
WORKBOOK_TYPES: Final = frozenset({XLSX, XLSM, XLTX, XLTM})
# Excel's own limits: a row or cell past them is not an export, and is refused as it streams.
MAX_ROW_CELLS: Final = 16_384
MAX_CELL_CHARS: Final = 32_767
CSV_FIELD_LIMIT: Final = 1024 * 1024  # characters; the csv module's default is 131,072
# A member this big that deflates by more than the ratio is a bomb, not a spreadsheet.
RATIO_FLOOR_BYTES: Final = 16 * 1024**2
MAX_COMPRESSION_RATIO: Final = 200
_CHUNK: Final = 1024 * 1024

_READ_ERRORS: Final = (
    zipfile.BadZipFile,
    KeyError,
    DefusedXmlException,
    ParseError,
    InvalidFileException,
    csv.Error,
    UnicodeError,
    zlib.error,
    EOFError,
)


def normalize_header(value: object) -> str:
    """NFKC, case-folded, whitespace-collapsed: how headers are compared."""
    return " ".join(unicodedata.normalize("NFKC", str(value)).casefold().split())


class PeekableRows(Iterator[Row]):
    """The data rows, with a look-ahead that does not consume them."""

    def __init__(self, source: Iterator[Row]) -> None:
        self._source = source
        self._buffer: deque[Row] = deque()

    def __iter__(self) -> "PeekableRows":
        return self

    def __next__(self) -> Row:
        if self._buffer:
            return self._buffer.popleft()
        return next(self._source)

    def peek(self, n: int) -> list[Row]:
        while len(self._buffer) < n:
            try:
                self._buffer.append(next(self._source))
            except StopIteration:
                break
        return list(islice(self._buffer, n))


@dataclass
class TabularFile:
    headers: list[str]
    header_row: int
    rows: PeekableRows
    warnings: list[str] = field(default_factory=list)
    # With ``keep_blank_headers``, the names given to columns with no header (``column 3``).
    blank_headers: frozenset[str] = frozenset()

    def sample_rows(self, n: int = 5) -> list[dict[str, CellValue]]:
        """The first ``n`` data rows, still available from ``rows`` afterwards."""
        return [row for _, row in self.rows.peek(n)]


def _records(reader: Iterator[list[str]]) -> Iterator[list[str]]:
    """The records of a csv reader, read with ``CSV_FIELD_LIMIT`` as the field limit. The limit
    is a process-wide setting of the csv module, so it is raised only around each read."""
    while True:
        previous = csv.field_size_limit(max(csv.field_size_limit(), CSV_FIELD_LIMIT))
        try:
            record = next(reader)
        except StopIteration:
            return
        finally:
            csv.field_size_limit(previous)
        yield record


def _is_blank(cell: CellValue) -> bool:
    return cell is None


_CSV_ERRORS: Final = (csv.Error, UnicodeError)


def _guard[T](source: Iterator[T], errors: tuple[type[Exception], ...]) -> Iterator[T]:
    """Turn the errors of a damaged file, raised while reading, into ``not_tabular``."""
    try:
        yield from source
    except errors:
        raise ImportRefused("not_tabular") from None


def _clean_headers(cells: list[CellValue], keep_blank: bool = False) -> list[tuple[int, str]]:
    """``(column index, header)`` of every column with a header; duplicates get ``(2)``...

    With ``keep_blank`` a column with no header is kept too, named ``column <n>`` (1-based).
    """
    seen: dict[str, int] = {}
    found: list[tuple[int, str]] = []
    for index, cell in enumerate(cells):
        name = "" if cell is None else " ".join(str(cell).split())
        if not name:
            if not keep_blank:
                continue
            name = f"column {index + 1}"
        seen[name] = seen.get(name, 0) + 1
        found.append((index, name if seen[name] == 1 else f"{name} ({seen[name]})"))
    return found


def _within_excel_limits(
    raw: Iterator[tuple[int, list[CellValue]]],
    on_long_cell: Callable[[int], None] | None,
) -> Iterator[tuple[int, list[CellValue]]]:
    """Refuse a row wider than Excel allows, or a cell longer, as soon as the row is read.

    With ``on_long_cell`` a row with a too long cell is passed to it (its number) and left out
    instead of refusing the file.
    """
    for number, cells in raw:
        if len(cells) > MAX_ROW_CELLS:
            raise ImportRefused("not_tabular")
        if any(isinstance(c, str) and len(c) > MAX_CELL_CHARS for c in cells):
            if on_long_cell is None:
                raise ImportRefused("not_tabular")
            on_long_cell(number)
            continue
        yield number, cells


def _build(
    raw: Iterator[tuple[int, list[CellValue]]],
    known_headers: set[str],
    warnings: list[str],
    on_long_cell: Callable[[int], None] | None = None,
    header_rows: int = HEADER_SEARCH_ROWS,
    keep_blank_headers: bool = False,
) -> TabularFile:
    known = {normalize_header(h) for h in known_headers}
    raw = _within_excel_limits(raw, on_long_cell)
    window = list(islice(raw, header_rows))
    best: tuple[int, int] | None = None  # (matches, index in window)
    for index, (_, cells) in enumerate(window):
        filled = [c for c in cells if not _is_blank(c)]
        if len(filled) < 2:
            continue
        matches = len({normalize_header(c) for c in filled} & known)
        if matches and (best is None or matches > best[0]):
            best = (matches, index)
    if best is None:
        raise ImportRefused("no_header")
    header_number, header_cells = window[best[1]]
    if keep_blank_headers:
        # A row ends at its last written cell: a header whose last cells were merged away is
        # shorter than the rows below it, so it is widened to the widest row searched.
        width = max(len(cells) for _, cells in window)
        header_cells = [*header_cells, *([None] * (width - len(header_cells)))]
    columns = _clean_headers(header_cells, keep_blank_headers)
    blank = frozenset(
        name for i, name in columns if i >= len(header_cells) or _is_blank(header_cells[i])
    )

    def data() -> Iterator[Row]:
        for number, cells in chain(window[best[1] + 1 :], raw):
            row = {name: cells[i] for i, name in columns if i < len(cells)}
            if any(v is not None for v in row.values()):  # a blank row is passed over
                yield number, row

    return TabularFile(
        headers=[name for _, name in columns],
        header_row=header_number,
        rows=PeekableRows(data()),
        warnings=warnings,
        blank_headers=blank,
    )


# --- CSV -------------------------------------------------------------------------------


def detect_utf16(head: bytes) -> str | None:
    """``utf-16`` (BOM present: the codec reads it), ``utf-16-le`` / ``utf-16-be`` (no BOM, but
    ASCII characters leave NUL bytes at every other position), or ``None``.

    Excel's "Unicode Text" export is UTF-16LE with a BOM. The same check lets the upload sniff
    accept such a file although it contains NUL bytes.
    """
    if head[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return "utf-16"
    pairs = len(head) // 2
    if pairs < 4:
        return None
    even = head[0 : pairs * 2 : 2].count(0)  # first byte of each pair
    odd = head[1 : pairs * 2 : 2].count(0)
    if odd >= pairs // 10 and even <= odd // 50:
        return "utf-16-le"
    if even >= pairs // 10 and odd <= even // 50:
        return "utf-16-be"
    return None


def _resolve_encoding(path: Path, encoding: str) -> tuple[str, list[str]]:
    if encoding != "auto":
        try:
            "".encode(encoding)  # unknown codecs and non-text ones (rot13) both raise
        except LookupError:
            raise ImportRefused("not_tabular") from None
        return encoding, []
    with path.open("rb") as handle:
        utf16 = detect_utf16(handle.read(SNIFF_BYTES))
    if utf16 is not None:
        return utf16, []
    decoder = codecs.getincrementaldecoder("utf-8-sig")()
    try:
        with path.open("rb") as handle:
            while chunk := handle.read(_CHUNK):
                decoder.decode(chunk)
        decoder.decode(b"", final=True)
    except UnicodeDecodeError:
        return "cp1256", ["decoded_cp1256"]
    return "utf-8-sig", []


def sniff_delimiter(sample: str) -> str:
    """The delimiter that splits most lines into the same number of cells."""
    lines = [line for line in sample.splitlines() if line.strip()][:50]
    best = ","
    best_score = (0, 0)
    for delimiter in DELIMITERS:
        counts = [line.count(delimiter) for line in lines]
        counts = [c for c in counts if c > 0]
        if not counts:
            continue
        common = max(set(counts), key=lambda c: (counts.count(c), c))
        score = (counts.count(common), common)
        if score > best_score:
            best, best_score = delimiter, score
    return best


def _csv_cell(value: str) -> CellValue:
    stripped = value.strip()
    return stripped or None


@contextmanager
def _open_csv(
    path: Path,
    known_headers: set[str],
    encoding: str,
    report: ReportBuilder | None,
    header_rows: int = HEADER_SEARCH_ROWS,
    keep_blank_headers: bool = False,
) -> Iterator[TabularFile]:
    name, warnings = _resolve_encoding(path, encoding)
    errors = "replace" if name == "cp1256" else "strict"
    with path.open("r", encoding=name, errors=errors, newline="") as handle:
        try:
            delimiter = sniff_delimiter(handle.read(SNIFF_BYTES))
            handle.seek(0)
        except _READ_ERRORS:
            raise ImportRefused("not_tabular") from None
        reader = csv.reader(handle, delimiter=delimiter)

        def raw() -> Iterator[tuple[int, list[CellValue]]]:
            ended = 0
            for record in _records(reader):
                # The row number is the file line the record starts on: a quoted cell may span
                # several lines, and a report must point at the line a person sees.
                yield ended + 1, [_csv_cell(cell) for cell in record]
                ended = reader.line_num

        def long_cell(number: int) -> None:
            assert report is not None
            report.skip(number, "cell_too_long")

        yield _build(
            _guard(raw(), _CSV_ERRORS),
            known_headers,
            warnings,
            long_cell if report is not None else None,
            header_rows,
            keep_blank_headers,
        )


# --- XLSX ------------------------------------------------------------------------------


def _xlsx_cell(value: Any) -> CellValue:
    if value is None:
        return None
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, int | float):
        number = Decimal(str(value))
        return number if number.is_finite() else None
    if isinstance(value, datetime | date):
        return value
    if isinstance(value, time | timedelta):
        return str(value)
    text = str(value).strip()
    return text or None


def _part_key(part_name: str) -> str:
    """How two part names are compared for sameness: case-insensitive, leading slashes ignored."""
    return part_name.lstrip("/").casefold()


def _worksheet_parts(archive: zipfile.ZipFile) -> set[str]:
    """Exact names of the members whose single content-type Override is a worksheet.

    The path says nothing: openpyxl locates parts by content type, so only the type exempts a
    member from the size cap. A missing, oversized or unreadable ``[Content_Types].xml`` means
    nothing can be exempted and the file is refused, and so does one that names a part in more
    than one Override (even by a case or slash variant): openpyxl takes the first Override of the
    type it wants, so a part declared twice can be loaded whole as shared strings. A member is
    exempt only under the name openpyxl reads (``PartName[1:]``, case-sensitive) and never when
    openpyxl reads that name whole regardless of its type (styles, theme, workbook, rels), and
    only when ``xl/_rels/workbook.xml.rels`` links it as a worksheet and as nothing else.
    """
    root = _read_small_xml(archive, CONTENT_TYPES_PART)
    seen: set[str] = set()
    found: set[str] = set()
    for element in root:
        if element.tag.rpartition("}")[2] != "Override":
            continue
        part_name = element.get("PartName") or ""
        key = _part_key(part_name)
        if key in seen:
            raise ImportRefused("not_tabular")
        seen.add(key)
        if element.get("ContentType") in WORKBOOK_TYPES and part_name != "/" + ARC_WORKBOOK:
            raise ImportRefused("not_tabular")  # openpyxl would read the workbook elsewhere
        member = part_name[1:]
        if (
            element.get("ContentType") == WORKSHEET_TYPE
            and part_name.startswith("/")
            and not member.startswith("/")
            and member.casefold() not in WHOLE_LOADED_NAMES
            and not member.casefold().endswith(".rels")
        ):
            found.add(member)
    return found & _worksheet_links(archive)


def _read_small_xml(archive: zipfile.ZipFile, name: str) -> Any:
    """Parse a small package part with defusedxml; an oversized or broken one is refused."""
    try:
        info = archive.getinfo(name)
        if info.file_size > MAX_CONTENT_TYPES_BYTES:
            raise ImportRefused("not_tabular")
        return parse_xml(archive.read(info))
    except (KeyError, zipfile.BadZipFile, DefusedXmlException, ParseError, ValueError):
        raise ImportRefused("not_tabular") from None


def _worksheet_links(archive: zipfile.ZipFile) -> set[str]:
    """Members the workbook links only as worksheets, resolved as openpyxl resolves them.

    A target linked by any other relationship type too (a chartsheet, a pivot cache) is left
    out, since openpyxl may read it whole through that link. No workbook rels, no exemptions.
    """
    if WORKBOOK_RELS_PART not in archive.namelist():
        return set()
    root = _read_small_xml(archive, WORKBOOK_RELS_PART)
    worksheet: set[str] = set()
    other: set[str] = set()
    for element in root:
        if element.tag.rpartition("}")[2] != "Relationship":
            continue
        if element.get("TargetMode") == "External":
            continue
        target = element.get("Target") or ""
        # openpyxl.packaging.relationship.get_dependents: relative to xl/, or absolute.
        member = target[1:] if target.startswith("/") else posixpath.normpath("xl/" + target)
        (worksheet if element.get("Type") == WORKSHEET_REL else other).add(member)
    return worksheet - other


def _check_zip(path: Path) -> None:
    try:
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
            names = [item.filename for item in infos]
            if "xl/workbook.xml" not in names or len(infos) > MAX_XLSX_ENTRIES:
                raise ImportRefused("not_tabular")
            if len(set(names)) != len(names):  # zipfile reads the last of two same-named members
                raise ImportRefused("not_tabular")
            worksheets = _worksheet_parts(archive)
    except (zipfile.BadZipFile, OSError):
        raise ImportRefused("not_tabular") from None
    if sum(item.file_size for item in infos) > MAX_XLSX_UNCOMPRESSED:
        raise ImportRefused("not_tabular")
    for item in infos:
        if item.filename not in worksheets and item.file_size > MAX_XLSX_LOADED_PART:
            raise ImportRefused("not_tabular")
        if item.file_size > RATIO_FLOOR_BYTES and item.file_size > MAX_COMPRESSION_RATIO * max(
            item.compress_size, 1
        ):
            raise ImportRefused("not_tabular")


@contextmanager
def _open_xlsx(
    path: Path,
    known_headers: set[str],
    sheet_name: str | None,
    header_rows: int = HEADER_SEARCH_ROWS,
    keep_blank_headers: bool = False,
) -> Iterator[TabularFile]:
    _check_zip(path)
    try:
        workbook = load_workbook(
            path, read_only=True, data_only=True, keep_links=False, keep_vba=False
        )
    except (*_READ_ERRORS, ValueError):  # openpyxl wraps XML errors in ValueError
        raise ImportRefused("not_tabular") from None
    try:
        sheets = {sheet.title: sheet for sheet in workbook.worksheets}
        if sheet_name is None:
            if not sheets:
                raise ImportRefused("not_tabular")
            sheet = next(iter(sheets.values()))
        elif sheet_name in sheets:
            sheet = sheets[sheet_name]
        else:
            raise ImportRefused("not_tabular")
        sheet.reset_dimensions()  # some writers declare A1 only

        def raw() -> Iterator[tuple[int, list[CellValue]]]:
            for number, cells in enumerate(sheet.iter_rows(values_only=True), start=1):
                yield number, [_xlsx_cell(cell) for cell in cells]

        yield _build(
            _guard(raw(), _READ_ERRORS),
            known_headers,
            [],
            header_rows=header_rows,
            keep_blank_headers=keep_blank_headers,
        )
    finally:
        workbook.close()


def tabular_kind(path: Path) -> Literal["csv", "xlsx"]:
    """``xlsx`` for a zip that holds ``xl/workbook.xml``, else ``csv``: the content decides, as
    the upload's sniff does, whatever the file is called."""
    try:
        with zipfile.ZipFile(path) as archive:
            return "xlsx" if "xl/workbook.xml" in archive.NameToInfo else "csv"
    except (zipfile.BadZipFile, OSError):
        return "csv"


@contextmanager
def open_tabular(
    path: Path,
    kind: Literal["csv", "xlsx"],
    *,
    known_headers: set[str],
    sheet_name: str | None = None,
    encoding: str = "auto",
    report: ReportBuilder | None = None,
    header_rows: int = HEADER_SEARCH_ROWS,
    keep_blank_headers: bool = False,
) -> Iterator[TabularFile]:
    """Open ``path`` as a table. ``known_headers`` are the column names the profile knows; the
    header row is the one of the first ``header_rows`` rows (20 unless given) that matches the
    most of them (earliest on a tie).

    Pass ``report`` to skip, and count as ``cell_too_long``, the CSV rows that have a cell over
    ``MAX_CELL_CHARS``; without it such a file is refused as ``not_tabular``.

    With ``keep_blank_headers`` a column whose header cell is empty (merged away) is kept, named
    ``column <n>`` and listed in ``blank_headers``, so a caller can name it from the next row.
    """
    opener = (
        _open_csv(path, known_headers, encoding, report, header_rows, keep_blank_headers)
        if kind == "csv"
        else _open_xlsx(path, known_headers, sheet_name, header_rows, keep_blank_headers)
    )
    with opener as tab:
        yield tab
