"""Check a mapping profile against a real export, with no database:

    uv run python -m evals.pmo.check_profile <profile_key> <file> [--sheet NAME] [--encoding E]

Prints the header row found in the file, the mapping Bina would propose, the required fields
that no column was found for, and the first 20 rows that cannot be read, each with its reason.
The owner uses it to finalise a draft profile with a real sample (kept outside git, in
``D:\\dev\\bina-private-evals\\pmo\\``). A profile passes on a file when its header is found,
no required field is missing and no row is skipped; exit code 0 then, 1 otherwise, 2 for a
usage error. Set the profile's ``status: verified`` only after it passes on a real file.
The check itself is ``app.pmo.profile_check.check_file``, which the platform console uses too.
"""

import argparse
import sys
from pathlib import Path
from typing import TextIO

from app.pmo.profile_check import MAX_ROWS, SHOWN_SKIPS, ProfileCheck, check_file
from app.pmo.sources.profiles import Profile, get_profile, load_profiles

__all__ = ["MAX_ROWS", "SHOWN_SKIPS", "check", "main", "print_check"]


def print_check(result: ProfileCheck, out: TextIO) -> None:
    """Print what ``check_file`` found, in the order it was found."""
    profile = result.profile
    if result.header_row is not None:
        print(f"profile {profile.key} ({profile.status}): {profile.source_report}", file=out)
        print(f"header row: {result.header_row} ({result.columns} columns)", file=out)
        for warning in result.warnings:
            print(f"warning: {warning}", file=out)
        print("proposed mapping (field <- column):", file=out)
        for name, column in result.mapping.items():
            need = "required" if name in result.required else "optional"
            print(
                f"  {name:<20} <- {column if column is not None else '(none)'}  [{need}]",
                file=out,
            )
        if result.missing_required:
            print(f"missing required fields: {', '.join(result.missing_required)}", file=out)
            print("rows not checked: map the missing fields first", file=out)
            return
        print("missing required fields: none", file=out)
    if result.refused is not None:
        print(f"the file cannot be read: {result.refused}", file=out)
        return
    if result.stopped_at_limit:
        print(f"stopped after {MAX_ROWS} rows", file=out)
    rows, skipped = result.rows_read, result.rows_skipped
    print(f"rows read: {rows}, readable: {rows - skipped}, skipped: {skipped}", file=out)
    for code, count in result.skipped_by_reason.items():
        print(f"  {code}: {count}", file=out)
    for item in result.skips:
        detail = f" ({item.detail})" if item.detail else ""
        print(f"  row {item.row}: {item.reason}{detail}", file=out)
    for unmapped in result.unmapped:
        print(
            f"  value not in the profile's map: {unmapped.field} = {unmapped.value!r} "
            f"({unmapped.count} rows)",
            file=out,
        )


def check(
    profile: Profile,
    path: Path,
    out: TextIO,
    *,
    sheet: str | None = None,
    encoding: str = "auto",
) -> bool:
    """Print the check of ``path`` against ``profile``; True when the profile passes."""
    result = check_file(profile, path, sheet=sheet, encoding=encoding)
    print_check(result, out)
    return result.passed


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
