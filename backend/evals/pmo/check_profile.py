"""Check a mapping profile against a real export, with no database:

    uv run python -m evals.pmo.check_profile <profile_key> <file> [--sheet NAME] [--encoding E]

Prints the header row found in the file, the mapping Bina would propose, the required fields
that no column was found for, and the first 20 rows that cannot be read, each with its reason.
The owner uses it to finalise a draft profile with a real sample (kept outside git, in
``D:\\dev\\bina-private-evals\\pmo\\``). A profile passes on a file when its header is found,
no required field is missing and no row is skipped; exit code 0 then, 1 otherwise, 2 for a
usage error. Set the profile's ``status: verified`` only after it passes on a real file.
"""

import argparse
import sys
from pathlib import Path
from typing import Final, Literal, TextIO

from app.pmo.report import ReportBuilder
from app.pmo.runner import ImportRefused
from app.pmo.sources.mapping import (
    SAMPLE_ROWS,
    map_row,
    merged_value_maps,
    missing_required,
    propose,
)
from app.pmo.sources.profiles import Profile, get_profile, load_profiles
from app.pmo.sources.tabular import open_tabular

SHOWN_SKIPS: Final = 20
MAX_ROWS: Final = 1_000_000  # rows read at most; the rest of a longer file is not checked
XLSX_SUFFIXES: Final = (".xlsx", ".xlsm", ".xltx", ".xltm")


def _kind(path: Path) -> Literal["csv", "xlsx"]:
    return "xlsx" if path.suffix.lower() in XLSX_SUFFIXES else "csv"


def check(
    profile: Profile,
    path: Path,
    out: TextIO,
    *,
    sheet: str | None = None,
    encoding: str = "auto",
) -> bool:
    """Print the check of ``path`` against ``profile``; True when the profile passes."""
    report = ReportBuilder()
    rows = 0
    try:
        with open_tabular(
            path,
            _kind(path),
            known_headers=profile.known_headers(),
            sheet_name=sheet,
            encoding=encoding,
            report=report,
        ) as tab:
            proposal = propose(profile, tab.headers, None, tab.sample_rows(SAMPLE_ROWS))
            print(f"profile {profile.key} ({profile.status}): {profile.source_report}", file=out)
            print(f"header row: {tab.header_row} ({len(tab.headers)} columns)", file=out)
            for warning in tab.warnings:
                print(f"warning: {warning}", file=out)
            print("proposed mapping (field <- column):", file=out)
            for name, spec in profile.mappable().items():
                column = proposal.mapping.get(name)
                need = "required" if spec.required else "optional"
                print(
                    f"  {name:<20} <- {column if column is not None else '(none)'}  [{need}]",
                    file=out,
                )
            missing = missing_required(profile, proposal.mapping)
            if missing:
                print(f"missing required fields: {', '.join(missing)}", file=out)
                print("rows not checked: map the missing fields first", file=out)
                return False
            print("missing required fields: none", file=out)
            value_maps = merged_value_maps(profile, None)
            for number, row in tab.rows:
                if rows >= MAX_ROWS:
                    print(f"stopped after {MAX_ROWS} rows", file=out)
                    break
                rows += 1
                map_row(profile, proposal.mapping, value_maps, row, report, number)
    except ImportRefused as refused:
        print(f"the file cannot be read: {refused.code}", file=out)
        return False
    summary = report.to_json()
    skipped = int(summary["counts"]["skipped"])
    print(f"rows read: {rows}, readable: {rows - skipped}, skipped: {skipped}", file=out)
    for code, count in summary["skipped_by_reason"].items():
        print(f"  {code}: {count}", file=out)
    for item in summary["skipped_rows"][:SHOWN_SKIPS]:
        detail = f" ({item['detail']})" if item["detail"] else ""
        print(f"  row {item['row']}: {item['code']}{detail}", file=out)
    for unmapped in summary["unmapped"][:SHOWN_SKIPS]:
        print(
            f"  value not in the profile's map: {unmapped['field']} = {unmapped['value']!r} "
            f"({unmapped['count']} rows)",
            file=out,
        )
    return skipped == 0


def main(argv: list[str] | None = None, out: TextIO | None = None) -> int:
    parser = argparse.ArgumentParser(prog="evals.pmo.check_profile")
    parser.add_argument("profile_key")
    parser.add_argument("file", type=Path)
    parser.add_argument("--sheet", default=None, help="worksheet name (XLSX; default: the first)")
    parser.add_argument("--encoding", default="auto", help="CSV encoding (default: detect)")
    args = parser.parse_args(argv)
    out = out or sys.stdout
    profile = get_profile(args.profile_key)
    if profile is None:
        print(
            f"error: no profile {args.profile_key!r}; known: {', '.join(sorted(load_profiles()))}",
            file=sys.stderr,
        )
        return 2
    if not args.file.is_file():
        print(f"error: {args.file} is not a file", file=sys.stderr)
        return 2
    passed = check(profile, args.file, out, sheet=args.sheet, encoding=args.encoding)
    print("PASS" if passed else "NOT YET: fix the profile or the file, then run it again", file=out)
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
