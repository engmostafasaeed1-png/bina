"""Read a Primavera P6 ``.xer`` export as a stream of typed items.

An XER is tab-separated text: ``%T`` names a table, ``%F`` lists its fields, ``%R`` is a row and
``%E`` ends the file. The file is read one line at a time, rows of tables nobody asked for are
passed over without being split, and no row is kept once it has been yielded. The only things
held across rows are the resource names (``RSRC``) and the activity codes seen so far (to refuse
a duplicate).

P6 stores the schedule: dates, floats, the driving-path flag, the critical-path settings and the
data date are read exactly as P6 wrote them. Bina does not calculate a schedule, and dates are
naive timestamps in the project's own time, never converted.

Every row that is not turned into an item is counted in the report with a reason; a problem with
the file itself is an ``ImportRefused``.
"""

import codecs
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Final, Literal, cast

from app.pmo.reasons import ReasonCode
from app.pmo.report import ReportBuilder
from app.pmo.runner import ImportRefused
from app.pmo.sources.types import (
    ActivityStatus,
    CriticalRule,
    P6Activity,
    P6Assignment,
    P6Calendar,
    P6Item,
    P6Project,
    P6Relationship,
    P6Wbs,
    PercentType,
    RelationshipType,
)

XerEncoding = Literal["auto", "utf-8", "cp1252", "cp1256"]

XER_TABLES: Final = frozenset(
    {"PROJECT", "CALENDAR", "PROJWBS", "TASK", "TASKPRED", "TASKRSRC", "RSRC"}
)
# A line (the longest P6 text field is far shorter) is refused past this, so a file with no line
# breaks cannot fill memory.
MAX_LINE_CHARS: Final = 1_000_000
_CHUNK: Final = 1024 * 1024
_NEWLINES: Final = "\r\n"
_PYTHON_CODEC: Final = {"utf-8": "utf-8-sig", "cp1252": "cp1252", "cp1256": "cp1256"}
_DATE_FORMATS: Final = ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d")
_NUMBER: Final = re.compile(r"[+-]?(\d+(\.\d*)?|\.\d+)")
_MAX_NUMBER_CHARS: Final = 40
_MAX_ABS: Final = Decimal(10) ** 16  # what numeric(20,4) can hold
_STATUS: Final[dict[str, ActivityStatus]] = {
    "TK_NotStart": "not_started",
    "TK_Active": "in_progress",
    "TK_Complete": "complete",
}
_REL_TYPE: Final[dict[str, RelationshipType]] = {
    "PR_FS": "FS",
    "PR_SS": "SS",
    "PR_FF": "FF",
    "PR_SF": "SF",
}
_ZERO: Final = Decimal(0)


def _refuse_file(reason: str, **more: object) -> ImportRefused:
    return ImportRefused("wrong_file_type", {"reason": reason, **more})


# --- the stream of rows ----------------------------------------------------------------


def _resolve_encoding(path: Path, encoding: str) -> tuple[XerEncoding, list[str]]:
    """The encoding to read ``path`` with, and the warnings that go with the choice.

    ``auto`` is UTF-8 (with or without a BOM) when the whole file decodes as such, else
    Windows-1256 (Arabic), which is warned about because it is a guess. An encoding the caller
    names is used as given, without a warning.
    """
    if encoding == "auto":
        decoder = codecs.getincrementaldecoder("utf-8-sig")()
        try:
            with path.open("rb") as handle:
                while chunk := handle.read(_CHUNK):
                    decoder.decode(chunk)
            decoder.decode(b"", final=True)
        except UnicodeDecodeError:
            return "cp1256", ["decoded_cp1256"]
        return "utf-8", []
    if encoding not in _PYTHON_CODEC:
        raise _refuse_file("unknown_encoding", encoding=encoding)
    return cast(XerEncoding, encoding), []


def iter_xer_rows(
    path: Path,
    encoding: XerEncoding,
    tables: frozenset[str],
    *,
    on_malformed: Callable[[int, str], None] | None = None,
) -> Iterator[tuple[str, int, dict[str, str]]]:
    """Yield ``(table, line number, {field: value})`` for each row of the tables asked for.

    A row with more cells than fields (and a non-empty extra cell), or a row before its ``%F``,
    is passed to ``on_malformed(line, detail)`` and not yielded; without a callback it refuses
    the file. A row with fewer cells is padded with empty values. A file that does not start
    with ``ERMHDR``, ends without ``%E`` (it was cut short) or cannot be decoded is refused.
    """
    label, _ = _resolve_encoding(path, encoding)
    codec = _PYTHON_CODEC[label]
    table = ""
    wanted = False
    fields: list[str] | None = None
    ended = False
    line_no = 0
    try:
        with path.open("r", encoding=codec, newline="") as handle:
            while raw := handle.readline(MAX_LINE_CHARS + 2):
                line_no += 1
                if len(raw) > MAX_LINE_CHARS + 1 and not raw.endswith(("\n", "\r")):
                    # A long row of a table nobody asked for (a notebook memo, a layout blob)
                    # is skipped in bounded chunks; anywhere else the file is refused.
                    if line_no > 1 and raw.startswith("%R") and not wanted:
                        while (rest := handle.readline(MAX_LINE_CHARS + 2)) and not rest.endswith(
                            ("\n", "\r")
                        ):
                            pass
                        continue
                    raise _refuse_file("line_too_long", line=line_no)
                if line_no == 1:
                    if not raw.startswith("ERMHDR"):
                        raise _refuse_file("no_ermhdr")
                    continue
                kind = raw[:2]
                if kind == "%R":
                    if not wanted:
                        continue
                    cells = raw.rstrip(_NEWLINES).split("\t")[1:]
                    problem = None
                    if fields is None:
                        problem = "row before its field list"
                    elif len(cells) > len(fields):
                        if any(cells[len(fields) :]):
                            problem = f"row has {len(cells)} cells for {len(fields)} fields"
                        del cells[len(fields) :]
                    if problem is not None:
                        if on_malformed is None:
                            raise _refuse_file("malformed_row", line=line_no, detail=problem)
                        on_malformed(line_no, problem)
                        continue
                    assert fields is not None
                    if len(cells) < len(fields):
                        cells.extend([""] * (len(fields) - len(cells)))
                    yield table, line_no, dict(zip(fields, cells, strict=True))
                elif kind == "%T":
                    parts = raw.rstrip(_NEWLINES).split("\t")
                    table = parts[1] if len(parts) > 1 else ""
                    wanted = table in tables
                    fields = None
                elif kind == "%F":
                    if wanted:
                        fields = raw.rstrip(_NEWLINES).split("\t")[1:]
                elif kind == "%E":
                    ended = True
                    break
                elif raw.strip(_NEWLINES + " \t") and wanted:
                    problem = "line is not a table, field list or row"
                    if on_malformed is None:
                        raise _refuse_file("malformed_row", line=line_no, detail=problem)
                    on_malformed(line_no, problem)
    except UnicodeDecodeError:
        raise _refuse_file("undecodable", encoding=encoding) from None
    if line_no == 0:
        raise _refuse_file("no_ermhdr")
    if not ended:
        raise _refuse_file("truncated")


# --- values ------------------------------------------------------------------------------


class _BadValue(Exception):
    """A value in a row that makes the row unusable; the row is skipped with ``code``."""

    def __init__(self, code: ReasonCode, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


def _text(row: dict[str, str], field: str) -> str | None:
    value = row.get(field, "").strip()
    return value or None


def _required(row: dict[str, str], field: str) -> str:
    value = _text(row, field)
    if value is None:
        raise _BadValue("missing_required", f"{field} is empty")
    return value


def _date(row: dict[str, str], field: str) -> datetime | None:
    value = _text(row, field)
    if value is None:
        return None
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            continue
    raise _BadValue("bad_date", f"{field}={value[:40]!r}")


def _number(row: dict[str, str], field: str) -> Decimal | None:
    value = _text(row, field)
    if value is None:
        return None
    if len(value) > _MAX_NUMBER_CHARS or not _NUMBER.fullmatch(value):
        raise _BadValue("bad_amount", f"{field}={value[:40]!r}")
    number = Decimal(value)
    if abs(number) >= _MAX_ABS:
        raise _BadValue("bad_amount", f"{field}={value[:40]!r}")
    return number


def _flag(row: dict[str, str], field: str) -> bool | None:
    value = (_text(row, field) or "").upper()
    if value in ("", "Y", "N"):
        return {"": None, "Y": True, "N": False}[value]
    raise _BadValue("missing_required", f"{field}={value[:20]!r} is neither Y nor N")


# --- tables to items ---------------------------------------------------------------------


@dataclass(frozen=True)
class _Candidate:
    project: P6Project
    data_date_from_next: bool


def _project(row: dict[str, str]) -> _Candidate:
    source_id = _required(row, "proj_id")
    code = _required(row, "proj_short_name")
    recalc = _date(row, "last_recalc_date")
    next_date = _date(row, "next_data_date")
    rule: CriticalRule = (
        "longest_path" if _text(row, "critical_path_type") == "CT_DrivPath" else "total_float"
    )
    project = P6Project(
        source_id=source_id,
        code=code,
        name=code,
        data_date=recalc or next_date,
        next_data_date=next_date,
        scheduled_finish=_date(row, "scd_end_date"),
        critical_rule=rule,
        critical_float_hours=_number(row, "critical_drtn_hr_cnt") or _ZERO,
    )
    return _Candidate(project, data_date_from_next=recalc is None and next_date is not None)


def _choose(
    candidates: list[_Candidate], project_code: str | None, seen_codes: list[str]
) -> _Candidate:
    """The project to read. ``seen_codes`` lists every project code in the file, including a
    project whose row was skipped, so the user is offered what the file holds."""
    if not candidates:
        raise _refuse_file("no_valid_project")
    if project_code is None and len(candidates) == 1:
        return candidates[0]
    matches = [c for c in candidates if c.project.code == project_code]
    if len(matches) == 1:
        return matches[0]
    raise ImportRefused("choose_p6_project", {"codes": seen_codes})


def _calendar(row: dict[str, str]) -> P6Calendar:
    return P6Calendar(
        source_id=_required(row, "clndr_id"),
        name=_text(row, "clndr_name") or "",
        hours_per_day=_number(row, "day_hr_cnt"),
    )


def _wbs(row: dict[str, str]) -> P6Wbs:
    return P6Wbs(
        source_id=_required(row, "wbs_id"),
        parent_source_id=_text(row, "parent_wbs_id"),
        code=_required(row, "wbs_short_name"),
        name=_text(row, "wbs_name") or "",
    )


def _is_critical(
    project: P6Project, status: ActivityStatus, total_float: Decimal | None, driving: bool | None
) -> bool:
    """What P6 stored, not a calculation: complete work is never critical; with the longest-path
    setting P6's driving flag decides; otherwise the stored total float is held to the threshold."""
    if status == "complete":
        return False
    if project.critical_rule == "longest_path":
        return driving is True
    return total_float is not None and total_float <= project.critical_float_hours


_PERCENT_TYPE: Final[dict[str, PercentType]] = {
    "CP_Drtn": "duration",
    "CP_Units": "units",
    "CP_Phys": "physical",
}
_HUNDRED: Final = Decimal(100)
_CENT: Final = Decimal("0.01")


def _share(done: Decimal, total: Decimal) -> Decimal | None:
    """``done`` out of ``total`` as a percentage, held to 0-100; None when there is no total."""
    if total <= 0:
        return None
    return min(_HUNDRED, max(_ZERO, done / total * _HUNDRED)).quantize(_CENT)


def _percent_complete(
    row: dict[str, str], original: Decimal | None, remaining: Decimal | None
) -> tuple[PercentType | None, Decimal | None]:
    """The percent complete P6 reports under the activity's own ``complete_pct_type``.

    Duration (P6's default) is worked out from the stored original and remaining durations, as
    P6 does; units from the stored actual and remaining work and equipment units; physical is
    ``phys_complete_pct``. A row with no type (an older export) keeps the physical value, with
    no type recorded. The percentage is never taken from a field of another type.
    """
    raw = _text(row, "complete_pct_type")
    if raw is None:
        return None, _number(row, "phys_complete_pct")
    if raw not in _PERCENT_TYPE:
        raise _BadValue("missing_required", f"complete_pct_type={raw[:30]!r}")
    kind = _PERCENT_TYPE[raw]
    if kind == "physical":
        return kind, _number(row, "phys_complete_pct")
    if kind == "duration":
        if original is None or remaining is None:
            return kind, None
        return kind, _share(original - remaining, original)
    actual = (_number(row, "act_work_qty") or _ZERO) + (_number(row, "act_equip_qty") or _ZERO)
    left = (_number(row, "remain_work_qty") or _ZERO) + (_number(row, "remain_equip_qty") or _ZERO)
    return kind, _share(actual, actual + left)


def _activity(row: dict[str, str], project: P6Project) -> P6Activity:
    source_id = _required(row, "task_id")
    code = _required(row, "task_code")
    raw_status = _text(row, "status_code")
    if raw_status not in _STATUS:
        raise _BadValue("missing_required", f"status_code={(raw_status or '')[:30]!r}")
    status = _STATUS[raw_status]
    total_float = _number(row, "total_float_hr_cnt")
    driving = _flag(row, "driving_path_flag")
    original = _number(row, "target_drtn_hr_cnt")
    remaining = _number(row, "remain_drtn_hr_cnt")
    percent_type, percent = _percent_complete(row, original, remaining)
    if percent is None and percent_type in ("duration", "units") and status == "complete":
        percent = _HUNDRED  # finished work is 100%, even with no durations or units to divide
    return P6Activity(
        source_id=source_id,
        code=code,
        name=_text(row, "task_name") or "",
        wbs_source_id=_text(row, "wbs_id"),
        calendar_source_id=_text(row, "clndr_id"),
        activity_type=_text(row, "task_type"),
        status=status,
        total_float_hours=total_float,
        free_float_hours=_number(row, "free_float_hr_cnt"),
        is_critical=_is_critical(project, status, total_float, driving),
        driving_path=driving,
        original_duration_hours=original,
        remaining_duration_hours=remaining,
        percent_complete=percent,
        percent_type=percent_type,
        early_start=_date(row, "early_start_date"),
        early_finish=_date(row, "early_end_date"),
        late_start=_date(row, "late_start_date"),
        late_finish=_date(row, "late_end_date"),
        actual_start=_date(row, "act_start_date"),
        actual_finish=_date(row, "act_end_date"),
        target_start=_date(row, "target_start_date"),
        target_finish=_date(row, "target_end_date"),
    )


def _relationship(row: dict[str, str]) -> P6Relationship:
    raw_type = _text(row, "pred_type")
    if raw_type not in _REL_TYPE:
        raise _BadValue("missing_required", f"pred_type={(raw_type or '')[:30]!r}")
    return P6Relationship(
        source_id=_text(row, "task_pred_id"),
        pred_source_id=_required(row, "pred_task_id"),
        succ_source_id=_required(row, "task_id"),
        rel_type=_REL_TYPE[raw_type],
        lag_hours=_number(row, "lag_hr_cnt") or _ZERO,
        driving=None,
    )


def _assignment(
    row: dict[str, str], resources: dict[str, tuple[str | None, str | None]]
) -> P6Assignment:
    activity = _required(row, "task_id")
    code = name = None
    rsrc_id = _text(row, "rsrc_id")
    if rsrc_id is not None:
        if rsrc_id not in resources:
            raise _BadValue("missing_required", f"rsrc_id {rsrc_id[:30]!r} is not in RSRC")
        code, name = resources[rsrc_id]
    regular, overtime = _number(row, "act_reg_cost"), _number(row, "act_ot_cost")
    actual = (
        None if regular is None and overtime is None else (regular or _ZERO) + (overtime or _ZERO)
    )
    return P6Assignment(
        activity_source_id=activity,
        resource_code=code,
        resource_name=name,
        target_qty=_number(row, "target_qty"),
        target_cost=_number(row, "target_cost"),
        actual_cost=actual,
        remaining_cost=_number(row, "remain_cost"),
    )


# --- the reader --------------------------------------------------------------------------


def read_xer(
    path: Path,
    *,
    encoding: XerEncoding,
    project_code: str | None,
    report: ReportBuilder,
) -> Iterator[P6Item]:
    """Yield the chosen project first, then its calendars, WBS, activities, relationships and
    assignments in file order.

    A file with several projects needs ``project_code``: without a (known) one it is refused
    with the codes to choose from before any item is yielded, and rows of the other projects
    are counted as skipped (``other_project``). ``RSRC`` must come before ``TASKRSRC``, as P6
    writes it.
    """
    resolved, warnings = _resolve_encoding(path, encoding)
    for code in warnings:
        report.warn(code)

    def malformed(line: int, detail: str) -> None:
        report.skip(line, "missing_required", detail)

    candidates: list[_Candidate] = []
    project_codes: list[str] = []
    project_rows = 0
    project: P6Project | None = None
    resources: dict[str, tuple[str | None, str | None]] = {}
    codes_seen: set[str] = set()
    assignments_started = False

    def choose_project() -> P6Project:
        chosen = _choose(candidates, project_code, project_codes)
        if chosen.data_date_from_next:
            report.warn("data_date_from_next_data_date")
        return chosen.project

    rows = iter_xer_rows(path, resolved, XER_TABLES, on_malformed=malformed)
    for table, line, row in rows:
        try:
            if table == "PROJECT":
                if project is not None:
                    raise ImportRefused("unexpected_table_order", {"table": table, "line": line})
                project_rows += 1
                if (listed := _text(row, "proj_short_name")) is not None:
                    project_codes.append(listed)
                candidates.append(_project(row))
                continue
            if project is None:
                if project_rows == 0:
                    raise ImportRefused("unexpected_table_order", {"table": table, "line": line})
                project = choose_project()
                yield project
            if table == "RSRC":
                if assignments_started:
                    raise ImportRefused("unexpected_table_order", {"table": table, "line": line})
                resources[_required(row, "rsrc_id")] = (
                    _text(row, "rsrc_short_name"),
                    _text(row, "rsrc_name"),
                )
                continue
            assignments_started = assignments_started or table == "TASKRSRC"
            owner = _text(row, "proj_id")
            if owner != project.source_id and not (table == "CALENDAR" and owner is None):
                if owner is None:
                    raise _BadValue("missing_required", "proj_id is empty")
                report.skip(line, "other_project", owner[:40])
                continue
            if table == "CALENDAR":
                yield _calendar(row)
            elif table == "PROJWBS":
                yield _wbs(row)
            elif table == "TASK":
                activity = _activity(row, project)
                if activity.code in codes_seen:
                    raise _BadValue("duplicate_in_file", activity.code[:60])
                codes_seen.add(activity.code)
                yield activity
            elif table == "TASKPRED":
                yield _relationship(row)
            else:  # TASKRSRC
                yield _assignment(row, resources)
        except _BadValue as bad:
            report.skip(line, bad.code, bad.detail)
    if project is None:
        if project_rows == 0:
            raise _refuse_file("no_project")
        yield choose_project()
