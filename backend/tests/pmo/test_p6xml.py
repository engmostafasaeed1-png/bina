"""The streaming P6 XML reader: same items as the XER reader, and safe against crafted files."""

import tracemalloc
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, NamedTuple
from xml.sax.saxutils import escape

import pytest

from app.pmo.report import ReportBuilder
from app.pmo.runner import ImportRefused
from app.pmo.sources.p6xml import read_p6_xml
from app.pmo.sources.types import (
    P6Activity,
    P6Assignment,
    P6Calendar,
    P6Item,
    P6Project,
    P6Relationship,
    P6Wbs,
)
from app.pmo.sources.xer import read_xer
from evals.pmo.synth import (
    SynthUpdate,
    p6_update_series,
    write_p6_xml,
    write_p6_xml_of_size,
    write_xer,
)

NS = "http://xmlns.oracle.com/Primavera/P6/V19.12/API/BusinessObjects"
ARABIC_WORD = "أعمال"


def read(path: Path, *, project_code: str | None = None) -> tuple[list[P6Item], dict[str, Any]]:
    report = ReportBuilder()
    items = list(read_p6_xml(path, project_code=project_code, report=report))
    return items, report.to_json()


def of_type[T](items: list[P6Item], kind: type[T]) -> list[T]:
    return [item for item in items if isinstance(item, kind)]


class Refused(NamedTuple):
    code: str
    detail: dict[str, Any]


def refusal(path: Path, **kwargs: Any) -> Refused:
    """The refusal ``read_p6_xml`` raises, with nothing yielded before it."""
    report = ReportBuilder()
    yielded: list[P6Item] = []
    with pytest.raises(ImportRefused) as caught:
        for item in read_p6_xml(path, project_code=kwargs.get("project_code"), report=report):
            yielded.append(item)
    assert yielded == []
    return Refused(caught.value.code, caught.value.detail or {})


def late_update(n_updates: int = 4) -> SynthUpdate:
    return p6_update_series(n_updates=n_updates, n_activities=40)[-1]


# --- hand-written files ---------------------------------------------------------------


def obj(kind: str, **fields: str) -> str:
    body = "".join(f"<{k}>{escape(v)}</{k}>" for k, v in fields.items())
    return f"<{kind}>{body}</{kind}>"


def project_head(oid: str = "1", code: str = "PRJ", **over: str) -> dict[str, str]:
    return {
        "ObjectId": oid,
        "Id": code,
        "Name": f"Project {code}",
        "DataDate": "2025-02-01T08:00:00",
        "ScheduledFinishDate": "2025-09-01T17:00:00",
        "CriticalActivityFloatLimit": "0",
        "CriticalActivityPathType": "Critical Float",
    } | over


def project(*children: str, **head: str) -> str:
    fields = project_head(**head)
    return (
        "<Project>"
        + "".join(f"<{k}>{escape(v)}</{k}>" for k, v in fields.items())
        + ("".join(children) + "</Project>")
    )


def activity(oid: str, code: str, **over: str) -> str:
    return obj(
        "Activity",
        **{
            "ObjectId": oid,
            "Id": code,
            "Name": f"Task {code}",
            "Type": "Task Dependent",
            "Status": "Not Started",
        }
        | over,
    )


def document(*parts: str, ns: str | None = NS, root: str = "APIBusinessObjects") -> str:
    xmlns = f' xmlns="{ns}"' if ns else ""
    return (
        f'<?xml version="1.0" encoding="UTF-8"?>\n<{root}{xmlns}>' + "".join(parts) + f"</{root}>"
    )


def write_text(path: Path, text: str, encoding: str = "utf-8") -> Path:
    path.write_bytes(text.encode(encoding))
    return path


def simple(tmp_path: Path, *children: str, **head: str) -> Path:
    return write_text(tmp_path / "s.xml", document(project(*children, **head)))


# --- same items as the XER reader -------------------------------------------------------


@pytest.mark.parametrize("index", [0, 2, 3])
def test_xml_and_xer_of_same_update_yield_equal_items(tmp_path: Path, index: int) -> None:
    update = p6_update_series(n_updates=4, n_activities=40)[index]
    xer = ReportBuilder()
    # Three activities are measured by physical percent: 45% is 45 in the XER, 0.45 in the XML.
    physical = {a.code: Decimal(45) for a in update.activities[2:5]}
    xer_items = list(
        read_xer(
            write_xer(tmp_path / "u.xer", update, physical=physical),
            encoding="auto",
            project_code=None,
            report=xer,
        )
    )
    xml_items, xml_report = read(write_p6_xml(tmp_path / "u.xml", update, physical=physical))

    assert xml_report["counts"]["skipped"] == 0
    assert xml_report["warnings"] == []
    for kind in (P6Activity, P6Relationship, P6Assignment, P6Wbs, P6Calendar):
        xml_of = of_type(xml_items, kind)
        assert len(xml_of) == len(of_type(xer_items, kind)) > 0
        assert set(xml_of) == set(of_type(xer_items, kind)), kind.__name__
    # The activities carry critical and driving flags, floats, dates and percent type verbatim.
    assert any(a.is_critical for a in of_type(xml_items, P6Activity))
    assert {a.percent_type for a in of_type(xml_items, P6Activity)} == {"duration", "physical"}
    by_type = {a.code: a for a in of_type(xml_items, P6Activity) if a.percent_type == "physical"}
    assert set(by_type) == set(physical)
    assert {a.percent_complete for a in by_type.values()} == {Decimal(45)}
    xml_project, xer_project = of_type(xml_items, P6Project)[0], of_type(xer_items, P6Project)[0]
    for field in ("source_id", "code", "data_date", "scheduled_finish", "critical_rule"):
        assert getattr(xml_project, field) == getattr(xer_project, field)
    assert xml_project.critical_float_hours == xer_project.critical_float_hours
    assert xml_project.name == update.project_name
    assert isinstance(xml_items[0], P6Project)


def test_dates_are_naive_local_timestamps(tmp_path: Path) -> None:
    items, _ = read(write_p6_xml(tmp_path / "u.xml", late_update()))
    activity_ = of_type(items, P6Activity)[0]
    assert activity_.early_start is not None
    assert activity_.early_start.tzinfo is None
    assert of_type(items, P6Project)[0].data_date is not None
    assert of_type(items, P6Project)[0].data_date.tzinfo is None  # type: ignore[union-attr]


def test_namespace_independent(tmp_path: Path) -> None:
    update = late_update()
    plain = write_p6_xml(tmp_path / "u.xml", update)
    text = plain.read_text(encoding="utf-8")
    assert f'xmlns="{NS}"' in text
    base, _ = read(plain)
    other = write_text(
        tmp_path / "other.xml",
        text.replace(NS, "http://xmlns.oracle.com/Primavera/P6/V8.4/API/BusinessObjects"),
    )
    none = write_text(tmp_path / "none.xml", text.replace(f' xmlns="{NS}"', ""))
    prefixed = write_text(
        tmp_path / "prefixed.xml",
        text.replace(f' xmlns="{NS}"', f' xmlns:p6="{NS}"')
        .replace("<", "<p6:")
        .replace("<p6:/", "</p6:")
        .replace("<p6:?xml", "<?xml"),
    )
    for path in (other, none, prefixed):
        items, report = read(path)
        assert items == base, path.name
        assert report["counts"]["skipped"] == 0


# --- criticality and the driving flag ---------------------------------------------------


def test_is_critical_and_longest_path_used_when_present(tmp_path: Path) -> None:
    def critical(*, rule: str, **fields: str) -> bool:
        path = simple(
            tmp_path,
            activity("10", "A", **fields),
            CriticalActivityPathType=rule,
            CriticalActivityFloatLimit="0",
        )
        items, report = read(path)
        assert report["counts"]["skipped"] == 0
        return of_type(items, P6Activity)[0].is_critical

    # Total-float rule: P6's IsCritical wins over the stored float when it is there.
    assert critical(rule="Critical Float", TotalFloat="400", IsCritical="true") is True
    assert critical(rule="Critical Float", TotalFloat="0", IsCritical="false") is False
    # ... and the stored float decides when it is not.
    assert critical(rule="Critical Float", TotalFloat="0") is True
    assert critical(rule="Critical Float", TotalFloat="8") is False
    # Longest-path rule: IsLongestPath decides (float and IsCritical are ignored).
    assert critical(rule="Longest Path", TotalFloat="400", IsLongestPath="true") is True
    assert critical(rule="Longest Path", TotalFloat="0", IsLongestPath="false") is False
    assert critical(rule="Longest Path", TotalFloat="0", IsCritical="true") is False
    # Finished work is never critical, whatever P6 stored.
    assert critical(rule="Critical Float", Status="Completed", IsCritical="true") is False
    assert critical(rule="Longest Path", Status="Completed", IsLongestPath="true") is False

    path = simple(
        tmp_path,
        activity("10", "A", IsLongestPath="true"),
        activity("11", "B", IsLongestPath="false"),
        activity("12", "C"),
    )
    driving = {a.code: a.driving_path for a in of_type(read(path)[0], P6Activity)}
    assert driving == {"A": True, "B": False, "C": None}


def test_a_boolean_that_is_not_one_skips_the_row(tmp_path: Path) -> None:
    path = simple(tmp_path, activity("10", "A", IsCritical="maybe"), activity("11", "B"))
    items, report = read(path)
    assert [a.code for a in of_type(items, P6Activity)] == ["B"]
    assert report["counts"]["skipped"] == 1
    assert report["skipped_rows"][0]["code"] == "missing_required"


def test_boolean_spellings(tmp_path: Path) -> None:
    path = simple(
        tmp_path,
        activity("10", "A", IsLongestPath="1"),
        activity("11", "B", IsLongestPath="0"),
        activity("12", "C", IsLongestPath="True"),
    )
    driving = {a.code: a.driving_path for a in of_type(read(path)[0], P6Activity)}
    assert driving == {"A": True, "B": False, "C": True}


# --- relationships and assignments ------------------------------------------------------


def test_relationship_driving_read_when_present(tmp_path: Path) -> None:
    def rel(oid: str, kind: str, **extra: str) -> str:
        return obj(
            "Relationship",
            ObjectId=oid,
            PredecessorActivityObjectId="10",
            SuccessorActivityObjectId="11",
            Type=kind,
            Lag="16",
            **extra,
        )

    path = simple(
        tmp_path,
        activity("10", "A"),
        activity("11", "B"),
        rel("1", "Finish to Start", Driving="true"),
        rel("2", "Start to Start", Driving="false"),
        rel("3", "Finish to Finish"),
        rel("4", "Start to Finish", Driving="1"),
    )
    items, report = read(path)
    rels = {r.source_id: r for r in of_type(items, P6Relationship)}
    assert {k: (r.rel_type, r.driving) for k, r in rels.items()} == {
        "1": ("FS", True),
        "2": ("SS", False),
        "3": ("FF", None),
        "4": ("SF", True),
    }
    assert rels["1"].lag_hours == Decimal(16)
    assert (rels["1"].pred_source_id, rels["1"].succ_source_id) == ("10", "11")
    assert report["counts"]["skipped"] == 0


def test_relationship_problems_are_counted(tmp_path: Path) -> None:
    path = simple(
        tmp_path,
        obj(
            "Relationship",
            PredecessorActivityObjectId="1",
            SuccessorActivityObjectId="2",
            Type="Sideways",
        ),  # fmt: skip
        obj("Relationship", SuccessorActivityObjectId="2", Type="Finish to Start"),
        obj(
            "Relationship",
            PredecessorActivityObjectId="1",
            SuccessorActivityObjectId="2",
            Type="Finish to Start",
            Lag="soon",
        ),  # fmt: skip
        obj(
            "Relationship",
            PredecessorActivityObjectId="1",
            SuccessorActivityObjectId="2",
            Type="Finish to Start",
        ),  # fmt: skip
    )
    items, report = read(path)
    assert len(of_type(items, P6Relationship)) == 1
    assert report["counts"]["skipped"] == 3
    assert sorted(s["code"] for s in report["skipped_rows"]) == [
        "bad_amount",
        "missing_required",
        "missing_required",
    ]


def test_assignments(tmp_path: Path) -> None:
    path = simple(
        tmp_path,
        activity("10", "A"),
        obj(
            "ResourceAssignment",
            ActivityObjectId="10",
            ResourceId="LAB-01",
            ResourceName="Labour crew",
            PlannedUnits="80",
            PlannedCost="4000",
            ActualCost="1000.50",
            RemainingCost="3000",
        ),  # fmt: skip
        obj("ResourceAssignment", ActivityObjectId="10", PlannedCost="12"),
        obj("ResourceAssignment", ResourceId="X"),
        obj("ResourceAssignment", ActivityObjectId="10", PlannedCost="12e3"),
    )
    items, report = read(path)
    assignments = of_type(items, P6Assignment)
    assert assignments == [
        P6Assignment(
            "10",
            "LAB-01",
            "Labour crew",
            Decimal(80),
            Decimal(4000),
            Decimal("1000.50"),
            Decimal(3000),
        ),  # fmt: skip
        P6Assignment("10", None, None, None, Decimal(12), None, None),
    ]
    assert report["counts"]["skipped"] == 2


# --- activity fields --------------------------------------------------------------------


def test_activity_fields_and_type_names(tmp_path: Path) -> None:
    path = simple(
        tmp_path,
        activity(
            "10",
            "A",
            Name=f"{ARABIC_WORD} <&> حفر",
            WBSObjectId="3",
            CalendarObjectId="9",
            Type="Finish Milestone",
            Status="In Progress",
            TotalFloat="16",
            FreeFloat="8",
            PlannedDuration="80",
            RemainingDuration="40",
            PhysicalPercentComplete="0.125",  # P6 XML stores a fraction
            EarlyStartDate="2025-02-03T08:00:00",
            EarlyFinishDate="2025-02-07T17:00:00",
            LateStartDate="2025-02-04T08:00:00",
            LateFinishDate="2025-02-10T17:00:00",
            ActualStartDate="2025-02-03T08:00:00",
            PlannedStartDate="2025-02-03T08:00:00",
            PlannedFinishDate="2025-02-07T17:00:00",
        ),
        activity("11", "B", Type="Task Dependent"),
        activity("12", "C", Type="Level of Effort"),
        activity("13", "D", Type="Start Milestone"),
        activity("14", "E", Type="Resource Dependent"),
        activity("15", "F", Type="WBS Summary"),
        activity("16", "G", Type="Something Else"),
    )
    items, report = read(path)
    acts = {a.code: a for a in of_type(items, P6Activity)}
    a = acts["A"]
    assert report["counts"]["skipped"] == 0
    assert a.name == f"{ARABIC_WORD} <&> حفر"
    assert (a.source_id, a.wbs_source_id, a.calendar_source_id) == ("10", "3", "9")
    assert a.status == "in_progress"
    assert (a.total_float_hours, a.free_float_hours) == (Decimal(16), Decimal(8))
    assert (a.original_duration_hours, a.remaining_duration_hours) == (Decimal(80), Decimal(40))
    assert a.percent_complete == Decimal("12.5") and a.percent_type is None
    assert a.early_start == datetime(2025, 2, 3, 8, 0)
    assert a.late_finish == datetime(2025, 2, 10, 17, 0)
    assert a.actual_start == datetime(2025, 2, 3, 8, 0) and a.actual_finish is None
    assert a.target_start == datetime(2025, 2, 3, 8, 0)
    assert a.target_finish == datetime(2025, 2, 7, 17, 0)
    assert {c: acts[c].activity_type for c in "ABCDEFG"} == {
        "A": "TT_FinMile",
        "B": "TT_Task",
        "C": "TT_LOE",
        "D": "TT_Mile",
        "E": "TT_Rsrc",
        "F": "TT_WBS",
        "G": "Something Else",
    }


def test_nil_and_empty_elements_are_none(tmp_path: Path) -> None:
    nil = '<ActualStartDate xsi:nil="true"/>'
    path = write_text(
        tmp_path / "n.xml",
        document(
            project(
                "<Activity><ObjectId>10</ObjectId><Id>A</Id><Name/><Status>Not Started</Status>"
                f"{nil}<TotalFloat></TotalFloat><EarlyStartDate>  </EarlyStartDate></Activity>"
            )
        ).replace(
            f'xmlns="{NS}"', f'xmlns="{NS}" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"'
        ),
    )
    items, report = read(path)
    a = of_type(items, P6Activity)[0]
    assert (a.name, a.actual_start, a.total_float_hours, a.early_start) == ("", None, None, None)
    assert report["counts"]["skipped"] == 0


def test_wbs_and_calendars(tmp_path: Path) -> None:
    path = write_text(
        tmp_path / "c.xml",
        document(
            obj("Calendar", ObjectId="9", Name="Standard 5 day", HoursPerDay="8"),
            obj(
                "Calendar",
                ObjectId="10",
                Name="Other project",
                HoursPerDay="10",
                ProjectObjectId="77",
            ),  # fmt: skip
            obj("Calendar", ObjectId="11", Name="Ours", HoursPerDay="9", ProjectObjectId="1"),
            obj("Resource", ObjectId="5", Id="R", Name="Not read"),
            project(
                obj("WBS", ObjectId="2", Code="PRJ", Name="Root"),
                obj("WBS", ObjectId="3", ParentObjectId="2", Code="PRJ.1", Name="Civil"),
                obj("Calendar", ObjectId="12", Name="Inside", HoursPerDay="8"),
                obj("WBS", Name="No id", Code="X"),
            ),
            obj("Calendar", ObjectId="13", Name="After", HoursPerDay="8"),
        ),
    )
    items, report = read(path)
    assert isinstance(items[0], P6Project)
    assert of_type(items, P6Wbs) == [
        P6Wbs("2", None, "PRJ", "Root"),
        P6Wbs("3", "2", "PRJ.1", "Civil"),
    ]
    assert [(c.source_id, c.hours_per_day) for c in of_type(items, P6Calendar)] == [
        ("9", Decimal(8)),
        ("11", Decimal(9)),
        ("12", Decimal(8)),
        ("13", Decimal(8)),
    ]
    # The calendar of another project and the WBS without an id are counted, not dropped.
    assert sorted(s["code"] for s in report["skipped_rows"]) == [
        "missing_required",
        "other_project",
    ]


# --- percent complete -------------------------------------------------------------------


def percent_of(tmp_path: Path, **over: str) -> P6Activity:
    items, report = read(simple(tmp_path, activity("10", "A", **over)))
    assert report["counts"]["skipped"] == 0
    return of_type(items, P6Activity)[0]


def test_percent_complete_follows_the_complete_pct_type(tmp_path: Path) -> None:
    base = {"PlannedDuration": "80", "RemainingDuration": "20", "PhysicalPercentComplete": "0.05"}
    units = {
        "ActualLaborUnits": "30",
        "ActualNonLaborUnits": "10",
        "RemainingLaborUnits": "50",
        "RemainingNonLaborUnits": "10",
    }
    duration = percent_of(tmp_path, PercentCompleteType="Duration", **base)
    assert (duration.percent_type, duration.percent_complete) == ("duration", Decimal("75.00"))
    by_units = percent_of(tmp_path, PercentCompleteType="Units", **base, **units)
    assert (by_units.percent_type, by_units.percent_complete) == ("units", Decimal("40.00"))
    physical = percent_of(tmp_path, PercentCompleteType="Physical", **base)
    assert (physical.percent_type, physical.percent_complete) == ("physical", Decimal(5))
    untyped = percent_of(tmp_path, **base)
    assert (untyped.percent_type, untyped.percent_complete) == (None, Decimal(5))


def test_percent_complete_edges(tmp_path: Path) -> None:
    nothing = percent_of(tmp_path, PercentCompleteType="Duration")
    assert nothing.percent_complete is None
    done = percent_of(tmp_path, PercentCompleteType="Duration", Status="Completed")
    assert done.percent_complete == Decimal(100)
    over = percent_of(
        tmp_path, PercentCompleteType="Duration", PlannedDuration="80", RemainingDuration="-8"
    )
    assert over.percent_complete == Decimal(100)
    zero = percent_of(
        tmp_path, PercentCompleteType="Duration", PlannedDuration="0", RemainingDuration="0"
    )
    assert zero.percent_complete is None


def test_unknown_percent_type_skips_the_row(tmp_path: Path) -> None:
    items, report = read(simple(tmp_path, activity("10", "A", PercentCompleteType="Vibes")))
    assert of_type(items, P6Activity) == []
    assert report["skipped_rows"][0]["code"] == "missing_required"


# --- rows that cannot be used are counted -----------------------------------------------


def test_bad_values_skip_the_row_with_a_reason(tmp_path: Path) -> None:
    path = simple(
        tmp_path,
        activity("10", "OK"),
        activity("11", "OFFSET", EarlyStartDate="2025-02-03T08:00:00+03:00"),
        activity("12", "ZULU", EarlyStartDate="2025-02-03T08:00:00Z"),
        activity("13", "TWENTYFOUR", EarlyStartDate="2025-02-03T24:00:00"),
        activity("14", "SPACEDATE", EarlyStartDate="2025-02-03 08:00"),
        activity("15", "JUNK", TotalFloat="12 hours"),
        activity("16", "HUGE", TotalFloat="1" + "0" * 30),
        activity("17", "NAN", TotalFloat="NaN"),
        activity("18", "STATUS", Status="Sleeping"),
        activity("", "NOID"),
        activity("19", ""),
        activity("20", "OK"),  # duplicate code
        activity("10", "SAMEOBJECT"),
    )
    items, report = read(path)
    assert [a.code for a in of_type(items, P6Activity)] == ["OK", "SAMEOBJECT"]
    codes = sorted(s["code"] for s in report["skipped_rows"])
    assert codes == sorted(
        ["bad_date"] * 4 + ["bad_amount"] * 3 + ["missing_required"] * 3 + ["duplicate_in_file"]
    )
    assert report["counts"]["skipped"] == 11


def test_date_only_and_minutes_are_accepted(tmp_path: Path) -> None:
    path = simple(
        tmp_path,
        activity("10", "A", EarlyStartDate="2025-02-03", EarlyFinishDate="2025-02-03T17:30"),
    )
    a = of_type(read(path)[0], P6Activity)[0]
    assert (a.early_start, a.early_finish) == (datetime(2025, 2, 3), datetime(2025, 2, 3, 17, 30))


def test_project_data_date_and_critical_settings(tmp_path: Path) -> None:
    path = simple(
        tmp_path,
        CriticalActivityPathType="Longest Path",
        CriticalActivityFloatLimit="16",
        DataDate="2025-03-03T08:00:00",
        Name="Riyadh Tower",
    )
    p = of_type(read(path)[0], P6Project)[0]
    assert (p.source_id, p.code, p.name) == ("1", "PRJ", "Riyadh Tower")
    assert p.critical_rule == "longest_path" and p.critical_float_hours == Decimal(16)
    assert p.data_date == datetime(2025, 3, 3, 8, 0) and p.next_data_date is None
    assert p.scheduled_finish == datetime(2025, 9, 1, 17, 0)
    bare = of_type(read(simple(tmp_path, DataDate="", Name="", CriticalActivityPathType=""))[0],
                   P6Project)[0]  # fmt: skip
    assert (bare.data_date, bare.name, bare.critical_rule) == (None, "PRJ", "total_float")
    assert bare.critical_float_hours == 0 or bare.critical_float_hours == Decimal(0)


# --- several projects -------------------------------------------------------------------


def two_projects(tmp_path: Path) -> Path:
    return write_text(
        tmp_path / "two.xml",
        document(
            obj("Calendar", ObjectId="9", Name="Global", HoursPerDay="8"),
            project(
                activity("10", "A1"),
                obj("WBS", ObjectId="2", Code="ONE", Name="One"),
                oid="1",
                code="ONE",
            ),
            project(
                activity("20", "A1"),  # the same activity code in the other project
                activity("21", "A2"),
                obj(
                    "Relationship",
                    PredecessorActivityObjectId="20",
                    SuccessorActivityObjectId="21",
                    Type="Finish to Start",
                ),  # fmt: skip
                obj("ResourceAssignment", ActivityObjectId="20", ResourceId="R"),
                obj("WBS", ObjectId="5", Code="TWO", Name="Two"),
                oid="2",
                code="TWO",
            ),
        ),
    )


def test_multi_project_choice(tmp_path: Path) -> None:
    path = two_projects(tmp_path)
    needs = refusal(path)
    assert (needs.code, needs.detail) == ("choose_p6_project", {"codes": ["ONE", "TWO"]})
    unknown = refusal(path, project_code="NOPE")
    assert (unknown.code, unknown.detail) == ("choose_p6_project", {"codes": ["ONE", "TWO"]})

    items, report = read(path, project_code="TWO")
    assert isinstance(items[0], P6Project) and items[0].code == "TWO"
    assert [a.source_id for a in of_type(items, P6Activity)] == ["20", "21"]
    assert len(of_type(items, P6Relationship)) == 1
    assert len(of_type(items, P6Assignment)) == 1
    assert [w.code for w in of_type(items, P6Wbs)] == ["TWO"]
    assert [c.source_id for c in of_type(items, P6Calendar)] == ["9"]
    # Everything inside the project that was not chosen is counted: 1 activity, 1 WBS.
    assert report["counts"]["skipped"] == 2
    assert {s["code"] for s in report["skipped_rows"]} == {"other_project"}

    first, first_report = read(path, project_code="ONE")
    assert [a.source_id for a in of_type(first, P6Activity)] == ["10"]
    # 2 activities, a relationship, an assignment and a WBS record
    assert first_report["counts"]["skipped"] == 5
    assert {s["code"] for s in first_report["skipped_rows"]} == {"other_project"}


def test_a_single_project_needs_no_choice_and_a_wrong_code_is_refused(tmp_path: Path) -> None:
    path = simple(tmp_path, activity("10", "A"))
    assert len(of_type(read(path)[0], P6Activity)) == 1
    assert len(of_type(read(path, project_code="PRJ")[0], P6Activity)) == 1
    assert refusal(path, project_code="OTHER").code == "choose_p6_project"


def test_the_codes_offered_include_a_project_that_was_skipped(tmp_path: Path) -> None:
    path = write_text(
        tmp_path / "p.xml",
        document(
            project(activity("10", "A"), oid="1", code="GOOD"),
            project(activity("20", "B"), oid="2", code="BAD", DataDate="not a date"),
        ),
    )
    # The bad project is counted and the good one is the only candidate.
    items, report = read(path)
    assert of_type(items, P6Project)[0].code == "GOOD"
    assert [s["code"] for s in report["skipped_rows"]] == ["bad_date", "other_project"]
    assert refusal(path, project_code="BAD").detail == {"codes": ["GOOD", "BAD"]}


def test_project_without_valid_head_leaves_no_project(tmp_path: Path) -> None:
    only_bad = write_text(
        tmp_path / "b.xml", document(project(activity("10", "A"), DataDate="soon"))
    )
    assert refusal(only_bad).detail["reason"] == "no_valid_project"
    no_id = write_text(tmp_path / "i.xml", document(project(activity("10", "A"), Id="")))
    assert refusal(no_id).detail["reason"] == "no_valid_project"
    none = write_text(tmp_path / "n.xml", document(obj("Calendar", ObjectId="9")))
    assert refusal(none).detail["reason"] == "no_project"


# --- files that are not a P6 XML --------------------------------------------------------


def test_not_an_xml_wrong_root_and_truncated_files_are_refused(tmp_path: Path) -> None:
    for name, data in {
        "garbage.xml": b"%T\tPROJECT\r\n\x00\x01 not xml",
        "empty.xml": b"",
        "wrongroot.xml": document(project(), root="html").encode(),
        "truncated.xml": document(project(activity("10", "A"))).encode()[:-60],
        "mismatched.xml": b"<APIBusinessObjects><Project></Task></APIBusinessObjects>",
    }.items():
        error = refusal(write_text_bytes(tmp_path / name, data))
        assert error.code == "wrong_file_type", name
        assert "reason" in error.detail, name
    assert refusal(tmp_path / "wrongroot.xml").detail["reason"] == "not_p6_xml"
    assert refusal(tmp_path / "garbage.xml").detail["reason"] == "malformed_xml"


def write_text_bytes(path: Path, data: bytes) -> Path:
    path.write_bytes(data)
    return path


def test_utf8_bom_and_other_declared_encodings(tmp_path: Path) -> None:
    text = document(project(activity("10", "A", Name=ARABIC_WORD)))
    bom = tmp_path / "bom.xml"
    bom.write_bytes(b"\xef\xbb\xbf" + text.encode("utf-8"))
    assert of_type(read(bom)[0], P6Activity)[0].name == ARABIC_WORD
    utf16 = tmp_path / "u16.xml"
    utf16.write_bytes(text.replace('encoding="UTF-8"', 'encoding="UTF-16"').encode("utf-16"))
    error = refusal(utf16)  # only ASCII-compatible encodings are read
    assert (error.code, error.detail["reason"]) == ("wrong_file_type", "unsupported_encoding")
    cp1256 = tmp_path / "w.xml"
    cp1256.write_bytes(text.replace('encoding="UTF-8"', 'encoding="windows-1256"').encode("cp1256"))
    assert of_type(read(cp1256)[0], P6Activity)[0].name == ARABIC_WORD
    wrong = tmp_path / "w2.xml"
    wrong.write_bytes(text.replace("UTF-8", "no-such-codec").encode())
    assert refusal(wrong).code == "wrong_file_type"
    bad_bytes = tmp_path / "bad.xml"
    bad_bytes.write_bytes(text.encode().replace(ARABIC_WORD.encode(), b"\xff\xfe"))
    assert refusal(bad_bytes).code == "wrong_file_type"


# --- crafted files ----------------------------------------------------------------------

LAUGHS = (
    '<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol">'
    '<!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;">'
    '<!ENTITY lol3 "&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;">'
    '<!ENTITY lol4 "&lol3;&lol3;&lol3;&lol3;&lol3;&lol3;&lol3;&lol3;&lol3;&lol3;">]>'
    "<APIBusinessObjects><Project><ObjectId>1</ObjectId><Id>&lol4;</Id></Project>"
    "</APIBusinessObjects>"
)
EXTERNAL = (
    '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY secret SYSTEM "file:///etc/passwd">]>'
    "<APIBusinessObjects><Project><ObjectId>1</ObjectId><Id>&secret;</Id></Project>"
    "</APIBusinessObjects>"
)
DOCTYPE_ONLY = '<?xml version="1.0"?><!DOCTYPE APIBusinessObjects><APIBusinessObjects/>'
EXTERNAL_DTD = (
    '<?xml version="1.0"?><!DOCTYPE a SYSTEM "http://169.254.169.254/evil.dtd">'
    "<APIBusinessObjects/>"
)


def test_entity_expansion_refused(tmp_path: Path) -> None:
    tracemalloc.start()
    try:
        for name, text in {
            "laughs": LAUGHS,
            "external": EXTERNAL,
            "doctype": DOCTYPE_ONLY,
            "dtd": EXTERNAL_DTD,
        }.items():
            error = refusal(write_text(tmp_path / f"{name}.xml", text))
            assert error.code == "wrong_file_type", name
            assert error.detail["reason"] == "dtd_or_entities", name
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert peak < 5 * 1024 * 1024  # nothing was expanded


def test_an_undefined_entity_reference_is_refused(tmp_path: Path) -> None:
    text = document(
        project(
            "<Activity><ObjectId>10</ObjectId><Id>A</Id><Name>&undefined;</Name>"
            "<Status>Not Started</Status></Activity>"
        )
    )
    assert refusal(write_text(tmp_path / "u.xml", text)).detail["reason"] == "malformed_xml"


def test_crafted_long_fields_and_markup_are_refused_without_being_held(tmp_path: Path) -> None:
    blob = "x" * (3 * 1024 * 1024)
    cases = {
        "name": (activity("10", "A", Name=blob), "text_too_long"),
        "attribute": (f'<Activity a="{blob}"><ObjectId>1</ObjectId></Activity>', "markup_too_long"),
        "tag": (f"<Activity {blob}/>", "markup_too_long"),
        "quoted_gt": (f'<Activity a="{">" * 3_000_000}"/>', "markup_too_long"),
        "comment": (f"<!--{blob}-->" + activity("10", "A"), "unsupported_markup"),
        "cdata": (f"<Activity><Name><![CDATA[{blob}]]></Name></Activity>", "unsupported_markup"),
        "pi": (f"<?x {blob}?>", "unsupported_markup"),
    }
    for where, (body, reason) in cases.items():
        path = write_text(tmp_path / f"{where}.xml", document(project(body)))
        tracemalloc.start()
        try:
            error = refusal(path)
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        assert (error.code, error.detail["reason"]) == ("wrong_file_type", reason), where
        assert peak < 8 * 1024 * 1024, where


def test_a_2mb_note_in_an_unread_element_is_dropped_not_refused(tmp_path: Path) -> None:
    # P6 writes notebook HTML escaped, with embedded images: one big text node, no literal '<'.
    note = "&lt;img src=&quot;data:image/png;base64," + "QUJD" * 600_000 + "&quot;&gt;"
    body = (
        activity("10", "A")
        + f"<ActivityNote><Note>{note}</Note></ActivityNote>"
        + f"<Note>{note}</Note>"
        + obj(
            "Relationship",
            PredecessorActivityObjectId="10",
            SuccessorActivityObjectId="11",
            Type="Finish to Start",
        )  # fmt: skip
        + activity("11", "B")
    )
    path = write_text(tmp_path / "note.xml", document(project(body)))
    assert path.stat().st_size > 4_000_000
    tracemalloc.start()
    try:
        items, report = read(path)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert [a.code for a in of_type(items, P6Activity)] == ["A", "B"]
    assert len(of_type(items, P6Relationship)) == 1
    assert report["counts"]["skipped"] == 0
    assert peak < 8 * 1024 * 1024


def test_a_2mb_wanted_field_is_still_refused(tmp_path: Path) -> None:
    error = refusal(simple(tmp_path, activity("10", "A", Name="n" * 2_000_000)))
    assert (error.code, error.detail["reason"]) == ("wrong_file_type", "text_too_long")


def test_text_just_under_the_cap_is_read(tmp_path: Path) -> None:
    name = "n" * 90_000
    items, _ = read(simple(tmp_path, activity("10", "A", Name=name)))
    assert of_type(items, P6Activity)[0].name == name


def test_a_baseline_project_is_passed_over_without_being_held(tmp_path: Path) -> None:
    kids = "<k/>" * 20  # 5,000 activities of 24 elements: over 100k elements in one sibling
    baseline = "".join(
        f"<Activity><ObjectId>{i}</ObjectId><Id>B{i}</Id><Status>Not Started</Status>{kids}"
        "</Activity>"
        for i in range(5_000)
    )
    path = write_text(
        tmp_path / "baseline.xml",
        document(project(activity("10", "A")), f"<BaselineProject>{baseline}</BaselineProject>"),
    )
    tracemalloc.start()
    try:
        items, report = read(path)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert [a.code for a in of_type(items, P6Activity)] == ["A"]
    assert report["counts"]["skipped"] == 0
    assert peak < 8 * 1024 * 1024


def test_records_outside_any_project_are_counted(tmp_path: Path) -> None:
    path = write_text(
        tmp_path / "stray.xml",
        document(
            obj(
                "Relationship",
                PredecessorActivityObjectId="1",
                SuccessorActivityObjectId="2",
                Type="Finish to Start",
            ),  # fmt: skip
            obj("ResourceAssignment", ActivityObjectId="1"),
            activity("5", "STRAY"),
            project(activity("10", "A")),
        ),
    )
    items, report = read(path)
    assert [a.code for a in of_type(items, P6Activity)] == ["A"]
    assert report["skipped_by_reason"] == {"other_project": 3}


def test_project_fields_are_read_wherever_they_are_in_the_project(tmp_path: Path) -> None:
    body = (
        "<Project><ObjectId>1</ObjectId>"
        + obj("WBS", ObjectId="2", Code="W", Name="Root")
        + "<Id>LATE</Id><Name>Written late</Name>"
        + activity("10", "A")
        + "<DataDate>2025-03-03T08:00:00</DataDate></Project>"
    )
    items, report = read(write_text(tmp_path / "late.xml", document(body)))
    project_ = of_type(items, P6Project)[0]
    assert (project_.code, project_.name) == ("LATE", "Written late")
    assert project_.data_date == datetime(2025, 3, 3, 8, 0)
    assert isinstance(items[0], P6Project)
    assert report["counts"]["skipped"] == 0


def test_deep_nesting_is_refused(tmp_path: Path) -> None:
    deep = "<a>" * 5_000 + "</a>" * 5_000
    path = write_text(tmp_path / "deep.xml", document(project(f"<Activity>{deep}</Activity>")))
    error = refusal(path)
    assert (error.code, error.detail["reason"]) == ("wrong_file_type", "too_deep")


def test_a_file_of_endless_projects_is_refused(tmp_path: Path) -> None:
    path = write_text(tmp_path / "projects.xml", document("<Project/>" * 20_000))
    error = refusal(path)
    assert (error.code, error.detail["reason"]) == ("wrong_file_type", "too_many_projects")


def test_one_element_with_endless_children_streams(tmp_path: Path) -> None:
    kids = "<k/>" * 300_000
    path = write_text(
        tmp_path / "wide.xml",
        document(project(f"<Activity><ObjectId>1</ObjectId><Id>A</Id>{kids}</Activity>")),
    )
    items, report = read(path)
    assert of_type(items, P6Activity) == []  # no Status: counted, nothing held
    assert report["counts"]["skipped"] == 1
    assert len(of_type(items, P6Project)) == 1


def test_many_small_records_are_not_held(tmp_path: Path) -> None:
    # 150k activities under one Project: well past the per-record element cap, no refusal.
    path = tmp_path / "many.xml"
    with path.open("w", encoding="utf-8") as out:
        out.write(f'<APIBusinessObjects xmlns="{NS}"><Project>')
        out.write("".join(f"<{k}>{v}</{k}>" for k, v in project_head().items()))
        for i in range(150_000):
            out.write(
                f"<Activity><ObjectId>{i}</ObjectId><Id>A{i}</Id>"
                "<Status>Not Started</Status></Activity>"
            )
        out.write("</Project></APIBusinessObjects>")
    items, report = read(path)
    assert len(of_type(items, P6Activity)) == 150_000
    assert report["counts"]["skipped"] == 0


@pytest.mark.slow
def test_xml_streaming_memory_is_flat(tmp_path: Path) -> None:
    path = write_p6_xml_of_size(tmp_path / "big.xml", 20 * 1024 * 1024)
    assert path.stat().st_size >= 20 * 1024 * 1024
    report = ReportBuilder()
    count = 0
    tracemalloc.start()
    try:
        for item in read_p6_xml(path, project_code=None, report=report):
            if isinstance(item, P6Activity):
                count += 1
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert count > 10_000
    assert peak < 40 * 1024 * 1024
    assert report.to_json()["counts"]["skipped"] == 0
