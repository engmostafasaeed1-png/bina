"""The report an import ends with: what was imported, skipped (and why) and left unmapped.

Counts are always complete. The lists that show *which* rows are capped, so a file with a
million bad rows does not make a million-row report.
"""

from typing import Any, Literal

from app.pmo.reasons import ReasonCode

MAX_SKIPPED_ROWS = 1000
MAX_UNMAPPED = 500
MAX_WARNING_DETAILS = 50  # columns (or other details) listed per warning

FlagCode = Literal["no_project_amount", "currency_mismatch"]


class ReportBuilder:
    """Collects the outcome of one import; ``to_json`` is what ``pmo_imports.report`` stores."""

    def __init__(self) -> None:
        self._imported = 0
        self._updated = 0
        self._unchanged = 0
        self._skipped = 0
        self._skipped_by_reason: dict[str, int] = {}
        self._skipped_rows: list[dict[str, Any]] = []
        self._unmapped: dict[tuple[str, str], int] = {}
        self._unmapped_rows: set[int] = set()
        self._unmapped_anonymous = 0
        self._warnings: list[str] = []
        self._warning_details: dict[str, list[str]] = {}
        self._flags: dict[str, int] = {}
        self._extra: dict[str, int] = {}

    def imported(self, n: int = 1) -> None:
        self._imported += n

    def updated(self, n: int = 1) -> None:
        self._updated += n

    def unchanged(self, n: int = 1) -> None:
        self._unchanged += n

    def skip(self, row: int | None, code: ReasonCode, detail: str | None = None) -> None:
        """Count one skipped row (``row`` is its number in the file, if it has one)."""
        self._skipped += 1
        self._skipped_by_reason[code] = self._skipped_by_reason.get(code, 0) + 1
        if len(self._skipped_rows) < MAX_SKIPPED_ROWS:
            self._skipped_rows.append({"row": row, "code": code, "detail": detail})

    def unmapped(self, field: str, value: str, row: int | None = None) -> None:
        """Record a value no mapping covers. Pass ``row`` so a row with several unmapped
        values counts once in ``counts.unmapped``; without it each call counts as a row."""
        if row is None:
            self._unmapped_anonymous += 1
        else:
            self._unmapped_rows.add(row)
        pair = (field, value)
        if pair in self._unmapped or len(self._unmapped) < MAX_UNMAPPED:
            self._unmapped[pair] = self._unmapped.get(pair, 0) + 1

    def warn(self, code: str, detail: str | None = None) -> None:
        """Add a warning; each code shows once. A ``detail`` (such as the column it is about)
        is listed under ``warning_details``, each detail once."""
        if code not in self._warnings:
            self._warnings.append(code)
        if detail is not None:
            details = self._warning_details.setdefault(code, [])
            if detail not in details and len(details) < MAX_WARNING_DETAILS:
                details.append(detail)

    def flag(self, code: FlagCode, n: int = 1) -> None:
        self._flags[code] = self._flags.get(code, 0) + n

    def extra(self, name: str, n: int = 1) -> None:
        """A count specific to one source, for example attachments already linked."""
        self._extra[name] = self._extra.get(name, 0) + n

    def to_json(self) -> dict[str, Any]:
        return {
            "counts": {
                "imported": self._imported,
                "updated": self._updated,
                "unchanged": self._unchanged,
                "skipped": self._skipped,
                "unmapped": len(self._unmapped_rows) + self._unmapped_anonymous,
            },
            "skipped_by_reason": dict(self._skipped_by_reason),
            "skipped_rows": list(self._skipped_rows),
            "unmapped": [
                {"field": field, "value": value, "count": count}
                for (field, value), count in self._unmapped.items()
            ],
            "warnings": list(self._warnings),
            "warning_details": {code: list(d) for code, d in self._warning_details.items()},
            "flags": dict(self._flags),
            "extra": dict(self._extra),
        }
