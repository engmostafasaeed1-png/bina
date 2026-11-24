"""Read a Primavera P6 XML export (``APIBusinessObjects``) as the same stream of typed items as
``xer.read_xer``.

Verify with a real file: the element and field names below follow the P6 XML (BO) schema from the
Plan 04 brief and have only been tried against files Bina's own test generator writes. The pieces
most likely to differ in a real export are listed here so they are easy to find:

- ``Project``: ``ObjectId, Id, Name, DataDate, ScheduledFinishDate, CriticalActivityFloatLimit,
  CriticalActivityPathType`` ("Critical Float" or "Longest Path").
- ``Calendar``: ``ObjectId, Name, HoursPerDay`` (``ProjectObjectId`` when it belongs to a project).
- ``WBS``: ``ObjectId, ParentObjectId, Code, Name``.
- ``Activity``: ``ObjectId, Id, Name, WBSObjectId, CalendarObjectId, Type, Status, TotalFloat,
  FreeFloat, PlannedDuration, RemainingDuration, PhysicalPercentComplete, PercentCompleteType``
  (+ the four ``Actual/RemainingLabor/NonLaborUnits`` for the units type), the eight schedule
  dates, and ``IsCritical`` / ``IsLongestPath`` when P6 wrote them.
- ``Relationship``: ``ObjectId, PredecessorActivityObjectId, SuccessorActivityObjectId, Type,
  Lag`` and ``Driving`` when present.
- ``ResourceAssignment``: ``ActivityObjectId, ResourceId, ResourceName, PlannedUnits,
  PlannedCost, ActualCost, RemainingCost``.

Durations, lags and floats are hours; dates are ISO local ``YYYY-MM-DDTHH:MM:SS`` read as naive
timestamps, exactly as P6 wrote them (an offset, ``Z`` or ``24:00`` is a ``bad_date``). Element
names are matched by local name, so the namespace (or the lack of one) does not matter.

The file is parsed as a stream with ``defusedxml``: DTDs, entity declarations and external
references are refused, each record is released as soon as it has been read, and a crafted file
cannot make the reader hold much: text (or a tag, attribute or comment) longer than
``MAX_TEXT_BYTES`` is refused as it is read, nesting is capped at ``MAX_DEPTH`` and one record may
not hold more than ``MAX_ELEMENTS_PER_RECORD`` elements.

The file is read twice: a first pass over the whole file lists the projects (and finds every
problem with the file itself) so that a project choice or a refusal happens before any item is
yielded; the second pass yields. In ``report.skip`` the ``row`` of an XML record is its number
among the records of the file (projects, calendars, WBS, activities, ... in file order).
"""

from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import BinaryIO, Final, NamedTuple
from xml.etree.ElementTree import Element, ParseError

from defusedxml import DefusedXmlException
from defusedxml.ElementTree import iterparse

from app.pmo.report import ReportBuilder
from app.pmo.sources.p6rules import (
    HUNDRED,
    ZERO,
    BadValue,
    cell_date,
    cell_number,
    cell_required,
    cell_text,
    choose_index,
    is_critical,
    refuse_file,
    share,
)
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

ROOT: Final = "APIBusinessObjects"
# Text, a tag, an attribute or a comment longer than this is refused as it is read (the longest
# real text is a few thousand characters), so one element cannot fill memory.
MAX_TEXT_BYTES: Final = 1_000_000
MAX_DEPTH: Final = 100
MAX_PROJECTS: Final = 10_000  # the first pass keeps one line per project
# Elements one record (an activity, a calendar with its work weeks, ...) may hold at once.
MAX_ELEMENTS_PER_RECORD: Final = 100_000
# Calendars are listed before the project in a P6 file, so the ones that apply wait for it.
MAX_WAITING_CALENDARS: Final = 20_000
_READ_CHUNK: Final = 16 * 1024

_DATE_FORMATS: Final = (
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%dT%H:%M:%S.%f",
    "%Y-%m-%dT%H:%M",
    "%Y-%m-%d",
)
_PROJECT_FIELDS: Final = frozenset(
    {
        "ObjectId",
        "Id",
        "Name",
        "DataDate",
        "ScheduledFinishDate",
        "CriticalActivityFloatLimit",
        "CriticalActivityPathType",
    }
)
_RECORD_FIELDS: Final[dict[str, frozenset[str]]] = {
    "Calendar": frozenset({"ObjectId", "Name", "HoursPerDay", "ProjectObjectId"}),
    "WBS": frozenset({"ObjectId", "ParentObjectId", "Code", "Name"}),
    "Activity": frozenset(
        {
            "ObjectId",
            "Id",
            "Name",
            "WBSObjectId",
            "CalendarObjectId",
            "Type",
            "Status",
            "TotalFloat",
            "FreeFloat",
            "PlannedDuration",
            "RemainingDuration",
            "PhysicalPercentComplete",
            "PercentCompleteType",
            "ActualLaborUnits",
            "ActualNonLaborUnits",
            "RemainingLaborUnits",
            "RemainingNonLaborUnits",
            "EarlyStartDate",
            "EarlyFinishDate",
            "LateStartDate",
            "LateFinishDate",
            "ActualStartDate",
            "ActualFinishDate",
            "PlannedStartDate",
            "PlannedFinishDate",
            "IsCritical",
            "IsLongestPath",
        }
    ),  # fmt: skip
    "Relationship": frozenset(
        {
            "ObjectId",
            "PredecessorActivityObjectId",
            "SuccessorActivityObjectId",
            "Type",
            "Lag",
            "Driving",
        }
    ),  # fmt: skip
    "ResourceAssignment": frozenset(
        {
            "ActivityObjectId",
            "ResourceId",
            "ResourceName",
            "PlannedUnits",
            "PlannedCost",
            "ActualCost",
            "RemainingCost",
        }
    ),  # fmt: skip
}
_STATUS: Final[dict[str, ActivityStatus]] = {
    "Not Started": "not_started",
    "In Progress": "in_progress",
    "Completed": "complete",
}
# P6's XER codes for the activity types, so both readers give the same ``activity_type``.
_ACTIVITY_TYPE: Final = {
    "Task Dependent": "TT_Task",
    "Resource Dependent": "TT_Rsrc",
    "Level of Effort": "TT_LOE",
    "Start Milestone": "TT_Mile",
    "Finish Milestone": "TT_FinMile",
    "WBS Summary": "TT_WBS",
}
_REL_TYPE: Final[dict[str, RelationshipType]] = {
    "Finish to Start": "FS",
    "Start to Start": "SS",
    "Finish to Finish": "FF",
    "Start to Finish": "SF",
}
_PERCENT_TYPE: Final[dict[str, PercentType]] = {
    "Duration": "duration",
    "Units": "units",
    "Physical": "physical",
}
_BOOLEAN: Final = {"true": True, "1": True, "false": False, "0": False}


# --- the stream of records ---------------------------------------------------------------


class _TextTooLong(Exception):
    """Raised by the source when text runs on past ``MAX_TEXT_BYTES`` without a ``<``."""


class _BoundedSource:
    """Wraps the file so the parser is never fed more than ``MAX_TEXT_BYTES`` of anything
    between two ``<`` characters: that bounds a text node, a CDATA section, a comment, an
    attribute value and a tag name, none of which the parser would otherwise limit."""

    def __init__(self, handle: BinaryIO) -> None:
        self._handle = handle
        self._run = 0

    def read(self, size: int = -1) -> bytes:
        chunk = self._handle.read(size)
        first = chunk.find(b"<")
        if first < 0:
            self._run += len(chunk)
        else:
            if self._run + first > MAX_TEXT_BYTES:
                raise _TextTooLong
            self._run = len(chunk) - 1 - chunk.rfind(b"<")
        if self._run > MAX_TEXT_BYTES:
            raise _TextTooLong
        return chunk


def _local(tag: str) -> str:
    return tag.rpartition("}")[2]


def _events(path: Path) -> Iterator[tuple[str, Element]]:
    """The parser's start and end events, with every way the parser can fail turned into a
    refusal of the file."""
    try:
        with path.open("rb") as handle:
            yield from iterparse(
                _BoundedSource(handle),
                events=("start", "end"),
                forbid_dtd=True,
                forbid_entities=True,
                forbid_external=True,
            )
    except DefusedXmlException:
        raise refuse_file("dtd_or_entities") from None
    except _TextTooLong:
        raise refuse_file("text_too_long", limit=MAX_TEXT_BYTES) from None
    except ParseError as error:
        raise refuse_file("malformed_xml", detail=str(error)[:200]) from None
    except LookupError:  # the declared encoding is not one Python knows
        raise refuse_file("unknown_encoding") from None
    except UnicodeError:
        raise refuse_file("undecodable") from None


class _Node(NamedTuple):
    """One record. ``project`` is the number (from 1) of the Project it is in, 0 for a calendar
    outside any project. ``fields`` is empty for a record of a project nobody asked for."""

    kind: str
    record: int
    fields: dict[str, str]
    project: int


def _fields(element: Element, kind: str) -> dict[str, str]:
    wanted = _RECORD_FIELDS[kind]
    found: dict[str, str] = {}
    for child in element:
        name = _local(child.tag)
        if name in wanted:
            found[name] = child.text or ""
    return found


def _walk(path: Path, *, only_project: int | None, objects: bool) -> Iterator[_Node]:
    """Yield a ``Project`` node (its own fields) as soon as the first record inside it starts,
    then each record of the file as it ends and is released.

    ``objects=False`` yields the Project nodes only. Records of a project other than
    ``only_project`` are yielded with no fields (they are only counted).
    """
    stack: list[str] = []
    elements: list[Element] = []
    held = 0  # elements alive: the open ones, plus what the current record has built
    project_no = 0
    inside = 0  # number of the Project being read, 0 outside one
    head: dict[str, str] | None = None  # the Project's own fields, until it is yielded
    record = 0
    for event, element in _events(path):
        if event == "start":
            name = _local(element.tag)
            stack.append(name)
            elements.append(element)
            depth = len(stack)
            held += 1
            if depth > MAX_DEPTH:
                raise refuse_file("too_deep", limit=MAX_DEPTH)
            if held > MAX_ELEMENTS_PER_RECORD:
                raise refuse_file("too_many_elements", limit=MAX_ELEMENTS_PER_RECORD)
            if depth == 1:
                if name != ROOT:
                    raise refuse_file("not_p6_xml", root=name[:60])
            elif depth == 2 and name == "Project":
                project_no += 1
                if project_no > MAX_PROJECTS:
                    raise refuse_file("too_many_projects", limit=MAX_PROJECTS)
                inside = project_no
                head = {}
            elif depth == 3 and head is not None and name in _RECORD_FIELDS:
                record += 1
                yield _Node("Project", record, head, inside)
                head = None
            continue
        depth = len(stack)
        name = stack.pop()
        elements.pop()
        if depth == 3 and inside:
            if head is not None and name in _PROJECT_FIELDS:
                head[name] = element.text or ""
            elif objects and name in _RECORD_FIELDS:
                record += 1
                fields = _fields(element, name) if inside == only_project else {}
                yield _Node(name, record, fields, inside)
            elements[-1].clear()
            held = len(stack)
        elif depth == 2:
            if name == "Project":
                if head is not None:
                    record += 1
                    yield _Node("Project", record, head, inside)
                head = None
                inside = 0
            elif objects and name == "Calendar":
                record += 1
                yield _Node(name, record, _fields(element, name), 0)
            elements[-1].clear()
            held = len(stack)


# --- records to items --------------------------------------------------------------------


def _flag(row: dict[str, str], field: str) -> bool | None:
    value = (cell_text(row, field) or "").lower()
    if value == "":
        return None
    if value in _BOOLEAN:
        return _BOOLEAN[value]
    raise BadValue("missing_required", f"{field}={value[:20]!r} is not true or false")


def _project(row: dict[str, str]) -> P6Project:
    source_id = cell_required(row, "ObjectId")
    code = cell_required(row, "Id")
    path_type = cell_text(row, "CriticalActivityPathType")
    rule: CriticalRule = (
        "longest_path" if path_type in ("Longest Path", "CT_DrivPath") else "total_float"
    )
    return P6Project(
        source_id=source_id,
        code=code,
        name=cell_text(row, "Name") or code,
        data_date=cell_date(row, "DataDate", _DATE_FORMATS),
        next_data_date=None,
        scheduled_finish=cell_date(row, "ScheduledFinishDate", _DATE_FORMATS),
        critical_rule=rule,
        critical_float_hours=cell_number(row, "CriticalActivityFloatLimit") or ZERO,
    )


def _calendar(row: dict[str, str]) -> P6Calendar:
    return P6Calendar(
        source_id=cell_required(row, "ObjectId"),
        name=cell_text(row, "Name") or "",
        hours_per_day=cell_number(row, "HoursPerDay"),
    )


def _wbs(row: dict[str, str]) -> P6Wbs:
    return P6Wbs(
        source_id=cell_required(row, "ObjectId"),
        parent_source_id=cell_text(row, "ParentObjectId"),
        code=cell_required(row, "Code"),
        name=cell_text(row, "Name") or "",
    )


def _percent_complete(
    row: dict[str, str], original: Decimal | None, remaining: Decimal | None
) -> tuple[PercentType | None, Decimal | None]:
    """The percent complete under the activity's own ``PercentCompleteType``, by the same rules
    as the XER reader: duration from the stored durations, units from the stored units, physical
    as given; a row with no type keeps the physical value and records no type."""
    raw = cell_text(row, "PercentCompleteType")
    if raw is None:
        return None, cell_number(row, "PhysicalPercentComplete")
    if raw not in _PERCENT_TYPE:
        raise BadValue("missing_required", f"PercentCompleteType={raw[:30]!r}")
    kind = _PERCENT_TYPE[raw]
    if kind == "physical":
        return kind, cell_number(row, "PhysicalPercentComplete")
    if kind == "duration":
        if original is None or remaining is None:
            return kind, None
        return kind, share(original - remaining, original)
    actual = (cell_number(row, "ActualLaborUnits") or ZERO) + (
        cell_number(row, "ActualNonLaborUnits") or ZERO
    )
    left = (cell_number(row, "RemainingLaborUnits") or ZERO) + (
        cell_number(row, "RemainingNonLaborUnits") or ZERO
    )
    return kind, share(actual, actual + left)


def _activity(row: dict[str, str], project: P6Project) -> P6Activity:
    source_id = cell_required(row, "ObjectId")
    code = cell_required(row, "Id")
    raw_status = cell_text(row, "Status")
    if raw_status not in _STATUS:
        raise BadValue("missing_required", f"Status={(raw_status or '')[:30]!r}")
    status = _STATUS[raw_status]
    total_float = cell_number(row, "TotalFloat")
    longest_path = _flag(row, "IsLongestPath")
    stored_critical = _flag(row, "IsCritical")
    original = cell_number(row, "PlannedDuration")
    remaining = cell_number(row, "RemainingDuration")
    percent_type, percent = _percent_complete(row, original, remaining)
    if percent is None and percent_type in ("duration", "units") and status == "complete":
        percent = HUNDRED  # finished work is 100%, even with no durations or units to divide
    # P6's own IsCritical is used when it is there and the project goes by total float; the
    # longest-path setting goes by the longest-path flag; otherwise the stored float decides.
    if (
        stored_critical is not None
        and status != "complete"
        and project.critical_rule == "total_float"
    ):
        critical = stored_critical
    else:
        critical = is_critical(project, status, total_float, longest_path)
    raw_type = cell_text(row, "Type")
    return P6Activity(
        source_id=source_id,
        code=code,
        name=cell_text(row, "Name") or "",
        wbs_source_id=cell_text(row, "WBSObjectId"),
        calendar_source_id=cell_text(row, "CalendarObjectId"),
        activity_type=None if raw_type is None else _ACTIVITY_TYPE.get(raw_type, raw_type),
        status=status,
        total_float_hours=total_float,
        free_float_hours=cell_number(row, "FreeFloat"),
        is_critical=critical,
        driving_path=longest_path,
        original_duration_hours=original,
        remaining_duration_hours=remaining,
        percent_complete=percent,
        percent_type=percent_type,
        early_start=cell_date(row, "EarlyStartDate", _DATE_FORMATS),
        early_finish=cell_date(row, "EarlyFinishDate", _DATE_FORMATS),
        late_start=cell_date(row, "LateStartDate", _DATE_FORMATS),
        late_finish=cell_date(row, "LateFinishDate", _DATE_FORMATS),
        actual_start=cell_date(row, "ActualStartDate", _DATE_FORMATS),
        actual_finish=cell_date(row, "ActualFinishDate", _DATE_FORMATS),
        target_start=cell_date(row, "PlannedStartDate", _DATE_FORMATS),
        target_finish=cell_date(row, "PlannedFinishDate", _DATE_FORMATS),
    )


def _relationship(row: dict[str, str]) -> P6Relationship:
    raw_type = cell_text(row, "Type")
    if raw_type not in _REL_TYPE:
        raise BadValue("missing_required", f"Type={(raw_type or '')[:30]!r}")
    return P6Relationship(
        source_id=cell_text(row, "ObjectId"),
        pred_source_id=cell_required(row, "PredecessorActivityObjectId"),
        succ_source_id=cell_required(row, "SuccessorActivityObjectId"),
        rel_type=_REL_TYPE[raw_type],
        lag_hours=cell_number(row, "Lag") or ZERO,
        driving=_flag(row, "Driving"),
    )


def _assignment(row: dict[str, str]) -> P6Assignment:
    return P6Assignment(
        activity_source_id=cell_required(row, "ActivityObjectId"),
        resource_code=cell_text(row, "ResourceId"),
        resource_name=cell_text(row, "ResourceName"),
        target_qty=cell_number(row, "PlannedUnits"),
        target_cost=cell_number(row, "PlannedCost"),
        actual_cost=cell_number(row, "ActualCost"),
        remaining_cost=cell_number(row, "RemainingCost"),
    )


# --- the reader --------------------------------------------------------------------------


@dataclass(frozen=True)
class _Listing:
    """What the first pass found: the project to read and the code of every project."""

    chosen_no: int
    chosen: P6Project
    codes_by_no: dict[int, str]


def _list_projects(path: Path, project_code: str | None) -> _Listing:
    candidates: list[tuple[int, P6Project]] = []
    codes_by_no: dict[int, str] = {}
    projects = 0
    for node in _walk(path, only_project=None, objects=False):
        projects += 1
        listed = cell_text(node.fields, "Id")
        if listed is not None:
            codes_by_no[node.project] = listed
        try:
            candidates.append((node.project, _project(node.fields)))
        except BadValue:
            continue  # the second pass counts it
    if projects == 0:
        raise refuse_file("no_project")
    index = choose_index([p.code for _, p in candidates], project_code, list(codes_by_no.values()))
    return _Listing(candidates[index][0], candidates[index][1], codes_by_no)


def read_p6_xml(
    path: Path,
    *,
    project_code: str | None,
    report: ReportBuilder,
) -> Iterator[P6Item]:
    """Yield the chosen project first, then its calendars (global ones and its own), WBS,
    activities, relationships and assignments in file order.

    A file with several projects needs ``project_code``: without a (known) one it is refused with
    the codes to choose from before any item is yielded, and every record of the other projects
    is counted as skipped (``other_project``).
    """
    listing = _list_projects(path, project_code)
    chosen = listing.chosen
    yielded_project = False
    waiting: list[P6Calendar] = []  # applicable calendars the file lists before the project
    codes_seen: set[str] = set()
    for node in _walk(path, only_project=listing.chosen_no, objects=True):
        try:
            if node.kind == "Project":
                if node.project != listing.chosen_no:
                    _project(node.fields)  # a project that cannot be read is counted
                    continue
                yielded_project = True
                yield chosen
                yield from waiting
                waiting.clear()
            elif node.project not in (0, listing.chosen_no):
                owner = listing.codes_by_no.get(node.project, str(node.project))
                report.skip(node.record, "other_project", owner[:40])
            elif node.kind == "Calendar":
                owner_id = cell_text(node.fields, "ProjectObjectId")
                if owner_id is not None and owner_id != chosen.source_id:
                    report.skip(node.record, "other_project", owner_id[:40])
                    continue
                calendar = _calendar(node.fields)
                if yielded_project:
                    yield calendar
                elif len(waiting) >= MAX_WAITING_CALENDARS:
                    raise refuse_file("too_many_calendars", limit=MAX_WAITING_CALENDARS)
                else:
                    waiting.append(calendar)
            elif node.kind == "WBS":
                yield _wbs(node.fields)
            elif node.kind == "Activity":
                activity = _activity(node.fields, chosen)
                if activity.code in codes_seen:
                    raise BadValue("duplicate_in_file", activity.code[:60])
                codes_seen.add(activity.code)
                yield activity
            elif node.kind == "Relationship":
                yield _relationship(node.fields)
            else:  # ResourceAssignment
                yield _assignment(node.fields)
        except BadValue as bad:
            report.skip(node.record, bad.code, bad.detail)
    if not yielded_project:  # the first pass saw it, so the file changed in between
        raise refuse_file("malformed_xml", detail="the file changed while it was read")
