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

The file is parsed as a stream (expat through ``defusedxml``): DTDs, entity declarations and
external references are refused, and no tree is built. Only the text of the fields listed above
is kept (each capped at ``MAX_FIELD_CHARS``); the text of every other element, such as a
notebook note with embedded images, is dropped as it arrives whatever its size. A tag longer
than ``MAX_MARKUP_BYTES`` is refused as it is read, nesting is capped at ``MAX_DEPTH``, and
comments, CDATA sections, processing instructions and non-ASCII-compatible encodings (UTF-16)
are refused, since their extent cannot be bounded without parsing them. Records are read
wherever they are (a ``BaselineProject`` is passed over without being held).

The file is read twice: a first pass over the whole file lists the projects (and finds every
problem with the file itself) so that a project choice or a refusal happens before any item is
yielded; the second pass yields. In ``report.skip`` the ``row`` of an XML record is its number
among the records of the file (projects, calendars, WBS, activities, ... in file order).
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import BinaryIO, Final, NamedTuple
from xml.sax import SAXParseException
from xml.sax.handler import ContentHandler

from defusedxml import DefusedXmlException
from defusedxml.expatreader import create_parser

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
# One wanted field's text, and one tag (with its attribute values), may not run past these. Any
# other text (a notebook note with embedded images, say) is dropped as it arrives, whatever size.
MAX_FIELD_CHARS: Final = 100_000
MAX_MARKUP_BYTES: Final = 100_000
MAX_DEPTH: Final = 100
MAX_PROJECTS: Final = 10_000  # the first pass keeps one line per project
# Calendars are listed before the project in a P6 file, so the ones that apply wait for it.
MAX_WAITING_CALENDARS: Final = 20_000
_READ_CHUNK: Final = 16 * 1024
_MARKUP_STOP: Final = re.compile(rb"[>\"']")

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


class _Unsupported(Exception):
    """Raised by the source for markup or bytes the reader refuses (``reason`` says which)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class _BoundedSource:
    """Wraps the file so the parser is never fed a long run of markup.

    Expat buffers a whole tag, attribute value or comment before it reports it, so those are what
    must be bounded: a tag (up to its closing ``>``, quoted attribute values included) longer
    than ``MAX_MARKUP_BYTES`` is refused as it is read. Text between tags is not bounded here:
    the handler drops the text of every element nobody reads as it arrives. Comments, CDATA
    sections and processing instructions (other than the XML declaration at the very start) are
    refused, since their end cannot be found without parsing them; P6 writes none of them. Only
    ASCII-compatible encodings are read (a UTF-16/32 file is refused)."""

    def __init__(self, handle: BinaryIO) -> None:
        self._handle = handle
        self._offset = 0  # bytes handed out so far
        self._in_markup = False
        self._quote = b""
        self._run = 0
        self._head = b""  # the first two bytes after the ``<`` of the tag being scanned
        self._lt = 0

    def read(self, size: int = -1) -> bytes:
        chunk = self._handle.read(size)
        if self._offset == 0 and (chunk[:2] in (b"\xff\xfe", b"\xfe\xff") or b"\x00" in chunk[:4]):
            raise _Unsupported("unsupported_encoding")
        self._scan(chunk)
        self._offset += len(chunk)
        return chunk

    def _grow(self, count: int) -> None:
        self._run += count
        if self._run > MAX_MARKUP_BYTES:
            raise _Unsupported("markup_too_long")

    def _check_head(self) -> None:
        first = self._head[:1]
        if first == b"?" and self._lt <= 3:
            return  # the XML declaration (after an optional byte order mark)
        if self._head == b"!D":  # a DOCTYPE: DTDs are refused, as defusedxml would a moment later
            raise _Unsupported("dtd_or_entities")
        if first in (b"?", b"!"):
            raise _Unsupported("unsupported_markup")

    def _scan(self, chunk: bytes) -> None:
        pos, size = 0, len(chunk)
        while pos < size:
            if not self._in_markup:
                found = chunk.find(b"<", pos)
                if found < 0:
                    return
                self._in_markup, self._run, self._quote, self._head = True, 0, b"", b""
                self._lt = self._offset + found
                pos = found + 1
                continue
            if len(self._head) < 2:
                self._head += chunk[pos : pos + 2 - len(self._head)]
                if len(self._head) == 2:
                    self._check_head()
            if self._quote:
                end = chunk.find(self._quote, pos)
                if end < 0:
                    self._grow(size - pos)
                    return
                self._grow(end - pos)
                self._quote = b""
                pos = end + 1
                continue
            match = _MARKUP_STOP.search(chunk, pos)
            if match is None:
                self._grow(size - pos)
                return
            self._grow(match.start() - pos)
            pos = match.end()
            if match.group() == b">":
                self._in_markup = False
            else:
                self._quote = match.group()


def _local(tag: str) -> str:
    return tag.rpartition(":")[2]


class _Node(NamedTuple):
    """One record. ``project`` is the number (from 1) of the Project it is in, 0 for a calendar
    outside any project and ``OUTSIDE`` for any other record outside a project. ``fields`` is
    empty for a record of a project nobody asked for."""

    kind: str
    record: int
    fields: dict[str, str]
    project: int


OUTSIDE: Final = -1


class _Collector(ContentHandler):
    """Turns the parser's events into ``_Node``s without keeping a tree.

    Only the text of a wanted field of a wanted record (and of the Project's own fields) is kept,
    and each is capped at ``MAX_FIELD_CHARS``; all other character data (notebook HTML with
    embedded images, for example) is dropped as it arrives.

    A record is any ``_RECORD_FIELDS`` element directly inside ``Project`` (or directly in the
    root, which is counted but not read, except for calendars). The Project node is emitted when
    its first record starts (``early``), or when the Project ends with every field it had.
    """

    def __init__(self, *, only_project: int | None, objects: bool, early: bool) -> None:
        super().__init__()
        self.nodes: list[_Node] = []
        self.root_seen = False
        self._only_project = only_project
        self._objects = objects
        self._early = early
        self._depth = 0
        self._project_no = 0
        self._inside = 0  # number of the Project being read, 0 outside one
        self._head: dict[str, str] = {}
        self._head_sent = False
        self._record = 0
        self._kind = ""  # the record being read ("" outside one)
        self._record_depth = 0
        self._record_project = 0
        self._fields: dict[str, str] | None = None
        self._field = ""
        self._field_into: dict[str, str] | None = None
        self._field_depth = 0
        self._text: list[str] = []
        self._text_chars = 0

    def _send_project(self) -> None:
        self._record += 1
        self.nodes.append(_Node("Project", self._record, dict(self._head), self._inside))
        self._head_sent = True

    def startElement(self, name: str, attrs: object) -> None:
        local = _local(name)
        self._depth += 1
        depth = self._depth
        if depth > MAX_DEPTH:
            raise refuse_file("too_deep", limit=MAX_DEPTH)
        if depth == 1:
            if local != ROOT:
                raise refuse_file("not_p6_xml", root=local[:60])
            self.root_seen = True
        elif depth == 2:
            if local == "Project":
                self._project_no += 1
                if self._project_no > MAX_PROJECTS:
                    raise refuse_file("too_many_projects", limit=MAX_PROJECTS)
                self._inside = self._project_no
                self._head, self._head_sent = {}, False
            elif local in _RECORD_FIELDS:
                self._begin_record(local, depth, 0 if local == "Calendar" else OUTSIDE)
        elif depth == 3 and self._inside:
            if local in _RECORD_FIELDS:
                if self._early and not self._head_sent:
                    self._send_project()
                self._begin_record(local, depth, self._inside)
            elif local in _PROJECT_FIELDS:
                self._begin_field(local, self._head, depth)
        elif self._kind and depth == self._record_depth + 1 and self._fields is not None:
            if local in _RECORD_FIELDS[self._kind]:
                self._begin_field(local, self._fields, depth)

    def _begin_record(self, kind: str, depth: int, project: int) -> None:
        self._kind, self._record_depth, self._record_project = kind, depth, project
        # The first pass reads (and discards) every wanted field, so that an oversized one is
        # refused before the second pass yields anything.
        wanted = not self._objects or project == 0 or project == self._only_project
        self._fields = {} if wanted else None

    def _begin_field(self, name: str, into: dict[str, str], depth: int) -> None:
        self._field, self._field_into, self._field_depth = name, into, depth
        self._text, self._text_chars = [], 0

    def characters(self, content: str) -> None:
        if self._field_into is None:
            return  # text nobody reads is dropped as it arrives
        self._text_chars += len(content)
        if self._text_chars > MAX_FIELD_CHARS:
            raise refuse_file("text_too_long", field=self._field[:40], limit=MAX_FIELD_CHARS)
        self._text.append(content)

    def endElement(self, name: str) -> None:
        depth = self._depth
        self._depth -= 1
        if self._field_into is not None and depth == self._field_depth:
            self._field_into[self._field] = "".join(self._text)
            self._field_into = None
            self._text = []
            return
        if self._kind and depth == self._record_depth:
            if self._objects:
                self._record += 1
                self.nodes.append(
                    _Node(self._kind, self._record, self._fields or {}, self._record_project)
                )
            self._kind, self._fields = "", None
        elif depth == 2 and self._inside and _local(name) == "Project":
            if not self._head_sent:
                self._send_project()
            self._inside = 0


def _walk(path: Path, *, only_project: int | None, objects: bool, early: bool) -> Iterator[_Node]:
    """Yield a ``Project`` node, then each record of the file as it ends.

    ``early`` yields the Project when its first record starts (it then has only the fields
    written before it); otherwise it is yielded at its end with all of them. ``objects=False``
    yields the Project nodes only. Records of a project other than ``only_project`` are yielded
    with no fields (they are only counted).
    """
    collector = _Collector(only_project=only_project, objects=objects, early=early)
    parser = create_parser(forbid_dtd=True, forbid_entities=True, forbid_external=True)
    parser.setContentHandler(collector)
    try:
        with path.open("rb") as handle:
            source = _BoundedSource(handle)
            while chunk := source.read(_READ_CHUNK):
                parser.feed(chunk)
                yield from collector.nodes
                collector.nodes.clear()
            parser.close()
            yield from collector.nodes
            collector.nodes.clear()
        if not collector.root_seen:
            raise refuse_file("malformed_xml", detail="no element found")
    except DefusedXmlException:
        raise refuse_file("dtd_or_entities") from None
    except _Unsupported as unsupported:
        raise refuse_file(unsupported.reason) from None
    except SAXParseException as error:
        raise refuse_file("malformed_xml", detail=str(error)[:200]) from None
    except LookupError:  # the declared encoding is not one Python knows
        raise refuse_file("unknown_encoding") from None
    except UnicodeError:
        raise refuse_file("undecodable") from None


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


def _physical(row: dict[str, str]) -> Decimal | None:
    """``PhysicalPercentComplete``: P6 XML stores a fraction (1 is complete); held to 0-100."""
    fraction = cell_number(row, "PhysicalPercentComplete")
    return None if fraction is None else share(fraction, Decimal(1))


def _percent_complete(
    row: dict[str, str], original: Decimal | None, remaining: Decimal | None
) -> tuple[PercentType | None, Decimal | None]:
    """The percent complete under the activity's own ``PercentCompleteType``, by the same rules
    as the XER reader: duration from the stored durations, units from the stored units, physical
    as given; a row with no type keeps the physical value and records no type."""
    raw = cell_text(row, "PercentCompleteType")
    if raw is None:
        return None, _physical(row)
    if raw not in _PERCENT_TYPE:
        raise BadValue("missing_required", f"PercentCompleteType={raw[:30]!r}")
    kind = _PERCENT_TYPE[raw]
    if kind == "physical":
        return kind, _physical(row)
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
    """What the first pass found: the project to read, the code of every project and the
    projects whose own fields cannot be read."""

    chosen_no: int
    chosen: P6Project
    codes_by_no: dict[int, str]
    bad_heads: dict[int, BadValue]


def _list_projects(path: Path, project_code: str | None, default_code: str | None) -> _Listing:
    candidates: list[tuple[int, P6Project]] = []
    codes_by_no: dict[int, str] = {}
    bad_heads: dict[int, BadValue] = {}
    projects = 0
    for node in _walk(path, only_project=None, objects=False, early=False):
        projects += 1
        listed = cell_text(node.fields, "Id")
        if listed is not None:
            codes_by_no[node.project] = listed
        try:
            candidates.append((node.project, _project(node.fields)))
        except BadValue as bad:
            bad_heads[node.project] = bad  # the second pass counts it
    if projects == 0:
        raise refuse_file("no_project")
    index = choose_index(
        [p.code for _, p in candidates], project_code, list(codes_by_no.values()), default_code
    )
    return _Listing(candidates[index][0], candidates[index][1], codes_by_no, bad_heads)


def read_p6_xml(
    path: Path,
    *,
    project_code: str | None,
    report: ReportBuilder,
    default_code: str | None = None,
) -> Iterator[P6Item]:
    """Yield the chosen project first, then its calendars (global ones and its own), WBS,
    activities, relationships and assignments in file order.

    A file with several projects needs ``project_code``: without a (known) one it is refused with
    the codes to choose from before any item is yielded, and every record of the other projects
    is counted as skipped (``other_project``), as is a record outside any project (other than a
    calendar).
    """
    listing = _list_projects(path, project_code, default_code)
    chosen = listing.chosen
    yielded_project = False
    waiting: list[P6Calendar] = []  # applicable calendars the file lists before the project
    codes_seen: set[str] = set()
    for node in _walk(path, only_project=listing.chosen_no, objects=True, early=True):
        try:
            if node.kind == "Project":
                if node.project != listing.chosen_no:
                    if node.project in listing.bad_heads:
                        raise listing.bad_heads[node.project]  # a project that cannot be read
                    continue
                yielded_project = True
                yield chosen
                yield from waiting
                waiting.clear()
            elif node.project == OUTSIDE:
                report.skip(node.record, "other_project", f"{node.kind} outside any project")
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
