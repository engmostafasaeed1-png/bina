"""Check a mapping profile against a real export, with no database and nothing stored.

``check_file`` reads the file the way an import would: it finds the header row, proposes the
mapping, lists the required fields no column was found for and, when none is missing, reads
every row (up to ``MAX_ROWS``) and keeps the first ``SHOWN_SKIPS`` rows that cannot be read,
each with its reason. The owner uses it to finalise a draft profile with a real sample: from the
command line (``evals/pmo/check_profile.py``) or from the platform console (``POST
/platform/import-check``).
"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, Literal

from app.pmo.report import ReportBuilder
from app.pmo.runner import ImportRefused
from app.pmo.sources.mapping import (
    SAMPLE_ROWS,
    map_row,
    merged_value_maps,
    missing_required,
    propose,
)
from app.pmo.sources.profiles import Profile
from app.pmo.sources.tabular import open_tabular

SHOWN_SKIPS: Final = 20
MAX_ROWS: Final = 1_000_000  # rows read at most; the rest of a longer file is not checked
XLSX_SUFFIXES: Final = (".xlsx", ".xlsm", ".xltx", ".xltm")


@dataclass(frozen=True)
class Skip:
    """A row that cannot be read: its number in the file, the reason code and its detail."""

    row: int | None
    reason: str
    detail: str | None


@dataclass(frozen=True)
class Unmapped:
    """A value the profile's value map does not cover, with how many rows have it."""

    field: str
    value: str
    count: int


@dataclass(frozen=True)
class ProfileCheck:
    """What ``check_file`` found. ``header_row`` is None when the file could not be opened."""

    profile: Profile
    header_row: int | None = None
    columns: int = 0
    warnings: list[str] = field(default_factory=list)
    # Every field the profile maps, in the profile's order, with the column found (or None).
    mapping: dict[str, str | None] = field(default_factory=dict)
    required: list[str] = field(default_factory=list)
    missing_required: list[str] = field(default_factory=list)
    # The code of an ``ImportRefused`` when the file cannot be read; rows are then not counted.
    refused: str | None = None
    rows_read: int = 0
    rows_skipped: int = 0
    stopped_at_limit: bool = False
    skipped_by_reason: dict[str, int] = field(default_factory=dict)
    skips: list[Skip] = field(default_factory=list)  # the first SHOWN_SKIPS
    unmapped: list[Unmapped] = field(default_factory=list)  # the first SHOWN_SKIPS

    @property
    def rows_checked(self) -> bool:
        """The rows were read: the file opened and no required field is missing."""
        return self.header_row is not None and self.refused is None and not self.missing_required

    @property
    def passed(self) -> bool:
        """Header found, no required field missing, the file read and no row skipped."""
        return self.rows_checked and self.rows_skipped == 0


def file_kind(path: Path) -> Literal["csv", "xlsx"]:
    return "xlsx" if path.suffix.lower() in XLSX_SUFFIXES else "csv"


def check_file(
    profile: Profile,
    path: Path,
    sheet: str | None = None,
    encoding: str = "auto",
) -> ProfileCheck:
    """Check ``path`` against ``profile``; the kind (CSV or XLSX) comes from the file suffix."""
    report = ReportBuilder()
    opened: dict[str, Any] = {}  # what is known once the header row is found
    rows = 0
    stopped = False
    try:
        with open_tabular(
            path,
            file_kind(path),
            known_headers=profile.known_headers(),
            sheet_name=sheet,
            encoding=encoding,
            report=report,
        ) as tab:
            proposal = propose(profile, tab.headers, None, tab.sample_rows(SAMPLE_ROWS))
            mappable = profile.mappable()
            opened = {
                "header_row": tab.header_row,
                "columns": len(tab.headers),
                "warnings": list(tab.warnings),
                "mapping": {name: proposal.mapping.get(name) for name in mappable},
                "required": [name for name, spec in mappable.items() if spec.required],
                "missing_required": list(missing_required(profile, proposal.mapping)),
            }
            if opened["missing_required"]:
                return ProfileCheck(profile, **opened)  # rows are not checked
            value_maps = merged_value_maps(profile, None)
            for number, row in tab.rows:
                if rows >= MAX_ROWS:
                    stopped = True
                    break
                rows += 1
                map_row(profile, proposal.mapping, value_maps, row, report, number)
    except ImportRefused as refused:
        return ProfileCheck(profile, refused=refused.code, **opened)
    summary = report.to_json()
    return ProfileCheck(
        profile,
        rows_read=rows,
        rows_skipped=int(summary["counts"]["skipped"]),
        stopped_at_limit=stopped,
        skipped_by_reason=dict(summary["skipped_by_reason"]),
        skips=[
            Skip(row=item["row"], reason=item["code"], detail=item["detail"])
            for item in summary["skipped_rows"][:SHOWN_SKIPS]
        ],
        unmapped=[
            Unmapped(field=item["field"], value=item["value"], count=item["count"])
            for item in summary["unmapped"][:SHOWN_SKIPS]
        ],
        **opened,
    )
