"""Draft an answer key for a real contract, for the owner's contracts/QS person to correct.

    uv run python -m evals.notices.draft_key CONTRACT.pdf[=ROLE] [MORE.pdf[=ROLE] ...]
        [--form fidic_2017_red] [--language en|ar] [--backend claude|fake] [--out KEY.yaml]

Reads the documents the way the notice register does and writes a contract case YAML with
``verified_by:`` left empty. The run scores a key only once a reviewer has corrected it and
filled in ``verified_by``. ROLE is one of particular_conditions, general_conditions, appendix,
other (default general_conditions). The key goes next to the first PDF unless ``--out`` is
given, and an existing key is never overwritten.
"""

import argparse
import asyncio
import os
import sys
import uuid
from datetime import date
from pathlib import Path
from typing import Any

import yaml

from app.ai.fake_backend import FakeBackend
from app.ai.gateway import ModelBackend
from app.ai.types import SourceDocument
from app.notices.models import NoticeDuty
from evals.notices.run import FORMS, ROLES, CaseError, claude_backend, read_register

HEADER = """\
# DRAFT answer key, written by Bina's notice-register extraction ({model}) on {today}.
# It is NOT scored until a contracts/QS reviewer has checked it and filled in verified_by.
#
# To review, open the contract and go through expected_duties line by line:
# - correct clause_ref (quote it, e.g. "20.2.1"), kind (notice_to_send | claim |
#   reply_to_received), period_value, period_unit (calendar_days | working_days | months)
#   and month_calendar (gregorian | hijri, only for months). A duty with no fixed period
#   ("as soon as practicable") has period_value: null and period_unit: null;
# - delete every duty the contract does not have (for example a clause the Particular
#   Conditions delete), and fix any period the Particular Conditions change;
# - add every duty the draft missed: the draft is a starting point, not the answer;
# - optionally add due_checks: [{{start: YYYY-MM-DD, due: YYYY-MM-DD}}] under a duty;
# - check form and governing_language, and each document's role.
# "title", "trigger" and "cited" are notes for the reviewer; they are not scored.
# When done, set verified_by to your name and the date, e.g.
#   verified_by: A. Reviewer, 2026-12-01
# Keep this file in D:\\dev\\bina-private-evals\\ (never in git).
"""


def _document(arg: str) -> tuple[Path, str]:
    path_text, sep, role = arg.rpartition("=")
    if not sep or role not in ROLES:
        return Path(arg), "general_conditions"
    return Path(path_text), role


def _relative(path: Path, base: Path) -> str:
    try:
        return os.path.relpath(path, base).replace(os.sep, "/")
    except ValueError:  # another drive on Windows
        return str(path.resolve())


def _cited(duty: NoticeDuty, titles: dict[str, str]) -> str:
    c = duty.citations[0]
    pages = (
        f"{c['start_page']}"
        if c["start_page"] == c["end_page"]
        else (f"{c['start_page']}-{c['end_page']}")
    )
    return f"{titles.get(c['document_id'], c['document_title'])} p.{pages}"


def _duty_entry(duty: NoticeDuty, titles: dict[str, str]) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "clause_ref": duty.clause_ref,
        "title": duty.title,
        "kind": duty.kind,
        "period_value": duty.period_value,
        "period_unit": duty.period_unit,
    }
    if duty.period_unit == "months":
        entry["month_calendar"] = duty.month_calendar
    if duty.trigger_text:
        entry["trigger"] = duty.trigger_text
    entry["cited"] = _cited(duty, titles)
    return entry


async def main(argv: list[str] | None = None, backend: ModelBackend | None = None) -> int:
    parser = argparse.ArgumentParser(prog="evals.notices.draft_key")
    parser.add_argument("documents", nargs="+", help="PDF[=ROLE]")
    parser.add_argument("--form", choices=FORMS, default="other")
    parser.add_argument("--language", choices=["en", "ar"], default="en")
    parser.add_argument("--backend", choices=["claude", "fake"], default="claude")
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--id", default=None, help="case id (default: the first PDF's name)")
    args = parser.parse_args(argv)

    documents = [_document(a) for a in args.documents]
    first = documents[0][0]
    out: Path = args.out or first.with_suffix(".yaml")
    try:
        if out.exists():
            raise CaseError(f"{out} exists; never overwritten (move it, or pass --out)")
        for path, _ in documents:
            if not path.is_file():
                raise CaseError(f"document not found: {path}")
        if backend is None:
            backend = claude_backend() if args.backend == "claude" else FakeBackend()
    except CaseError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    sources = [
        (SourceDocument(uuid.uuid4(), path.name, path.read_bytes()), role)
        for path, role in documents
    ]
    titles = {str(doc.document_id): doc.title for doc, _ in sources}
    try:
        read = await read_register(backend, sources, args.form)
    except Exception as exc:
        print(f"error: reading failed ({type(exc).__name__}: {exc})", file=sys.stderr)
        return 1
    finally:
        close = getattr(backend, "aclose", None)
        if close is not None:
            await close()

    case = {
        "id": args.id or first.stem,
        "form": args.form,
        "governing_language": args.language,
        "documents": [
            {"path": _relative(path, out.parent), "role": role} for path, role in documents
        ],
        "expected_duties": [_duty_entry(d, titles) for d in read.duties],
    }
    header = HEADER.format(model=read.model, today=date.today().isoformat())
    body = yaml.safe_dump(case, allow_unicode=True, sort_keys=False, width=100)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(header + "verified_by:\n" + body, encoding="utf-8")
    print(
        f"wrote {out}: {len(read.duties)} draft duties "
        f"({read.uncited} uncited and {read.invalid} invalid records dropped). "
        "Have it checked and set verified_by before it is scored."
    )
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
