"""The streaming P6 .xer reader, against the synthetic update series and hand-written files."""

import dataclasses
import tracemalloc
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

import pytest

from app.pmo.report import ReportBuilder
from app.pmo.runner import ImportRefused
from app.pmo.sources.types import (
    P6Activity,
    P6Assignment,
    P6Calendar,
    P6Item,
    P6Project,
    P6Relationship,
    P6Wbs,
)
from app.pmo.sources.xer import iter_xer_rows, read_xer
from evals.pmo.synth import (
    PlantedDelay,
    SynthUpdate,
    chain_codes,
    p6_update_series,
    workday_index,
    write_xer,
    write_xer_of_size,
)

ARABIC_WORD = "أعمال"
Encoding = Literal["auto", "utf-8", "cp1252", "cp1256"]


def read(
    path: Path,
    *,
    encoding: Encoding = "auto",
    project_code: str | None = None,
) -> tuple[list[P6Item], dict[str, Any]]:
    report = ReportBuilder()
    items = list(read_xer(path, encoding=encoding, project_code=project_code, report=report))
    return items, report.to_json()


def of_type[T](items: list[P6Item], kind: type[T]) -> list[T]:
    return [item for item in items if isinstance(item, kind)]


def late_update(n_updates: int = 4) -> SynthUpdate:
    return p6_update_series(n_updates=n_updates, n_activities=40)[-1]


# --- hand-written files ---------------------------------------------------------------

PROJECT_FIELDS = [
    "proj_id",
    "proj_short_name",
    "last_recalc_date",
    "next_data_date",
    "scd_end_date",
    "critical_drtn_hr_cnt",
    "critical_path_type",
]
TASK_FIELDS = [
    "task_id",
    "proj_id",
    "wbs_id",
    "clndr_id",
    "task_code",
    "task_name",
    "task_type",
    "status_code",
    "total_float_hr_cnt",
    "free_float_hr_cnt",
    "driving_path_flag",
    "target_drtn_hr_cnt",
    "remain_drtn_hr_cnt",
    "phys_complete_pct",
    "early_start_date",
    "early_end_date",
    "late_start_date",
    "late_end_date",
    "act_start_date",
    "act_end_date",
    "target_start_date",
    "target_end_date",
]


def project_row(
    proj_id: str = "1", code: str = "PRJ", recalc: str = "2025-02-01 08:00", **over: str
) -> list[str]:
    values = {
        "proj_id": proj_id,
        "proj_short_name": code,
        "last_recalc_date": recalc,
        "next_data_date": "2025-03-01 08:00",
        "scd_end_date": "2025-09-01 17:00",
        "critical_drtn_hr_cnt": "0",
        "critical_path_type": "CT_TotFloat",
    } | over
    return [values[f] for f in PROJECT_FIELDS]


def task_row(task_id: str, code: str, proj_id: str = "1", **over: str) -> list[str]:
    values = {f: "" for f in TASK_FIELDS} | {
        "task_id": task_id,
        "proj_id": proj_id,
        "task_code": code,
        "task_name": f"Task {code}",
        "task_type": "TT_Task",
        "status_code": "TK_NotStart",
    }
    return [(values | over)[f] for f in TASK_FIELDS]


Table = tuple[str, list[str], list[list[str]]]


def xer_text(*tables: Table, header: bool = True, end: bool = True) -> str:
    lines = (
        ["ERMHDR\t19.12\t2025-02-01\tProject\tadmin\tdb\tProject Management\tUSD"] if header else []
    )
    for name, fields, rows in tables:
        lines.append(f"%T\t{name}")
        lines.append("%F\t" + "\t".join(fields))
        lines.extend("%R\t" + "\t".join(row) for row in rows)
    if end:
        lines.append("%E")
    return "\r\n".join(lines) + "\r\n"


def write_text(path: Path, text: str, encoding: str = "utf-8") -> Path:
    path.write_bytes(text.encode(encoding))
    return path


def simple(tmp_path: Path, tasks: list[list[str]], project: list[str] | None = None) -> Path:
    return write_text(
        tmp_path / "s.xer",
        xer_text(
            ("PROJECT", PROJECT_FIELDS, [project or project_row()]),
            ("TASK", TASK_FIELDS, tasks),
        ),
    )


# --- the synthetic series ---------------------------------------------------------------


def test_reads_project_activities_relationships_assignments(tmp_path: Path) -> None:
    update = late_update()
    path = write_xer(tmp_path / "u.xer", update)
    items, report = read(path)

    assert isinstance(items[0], P6Project)
    assert len(of_type(items, P6Project)) == 1
    assert len(of_type(items, P6Activity)) == len(update.activities) == 40
    assert len(of_type(items, P6Relationship)) == sum(len(a.preds) for a in update.activities)
    assert len(of_type(items, P6Assignment)) == len(update.assignments) > 0
    assert len(of_type(items, P6Wbs)) == len(update.wbs)
    assert len(of_type(items, P6Calendar)) == 1
    assert report["counts"]["skipped"] == 0
    assert report["warnings"] == []
    project = of_type(items, P6Project)[0]
    assert (project.code, project.data_date) == (update.project_code, update.data_date)
    assert project.scheduled_finish == update.finish
    assert project.next_data_date == update.next_data_date


def test_series_moves_the_data_date_28_days_and_plants_delays() -> None:
    delays = [PlantedDelay(update_index=2, activity_code="A010", days=15)]
    series = p6_update_series(n_updates=5, n_activities=40, delays=delays)
    gaps = {
        (b.next_data_date - a.next_data_date).days for a, b in zip(series, series[1:], strict=False)
    }
    assert gaps == {28}
    plain = p6_update_series(n_updates=5, n_activities=40)
    before = {a.code: a.duration_days for a in series[1].activities}
    assert before == {a.code: a.duration_days for a in plain[1].activities}
    after = {a.code: a.duration_days for a in series[2].activities}
    assert after["A010"] == {a.code: a.duration_days for a in plain[2].activities}["A010"] + 15
    assert p6_update_series(n_updates=3) == p6_update_series(n_updates=3)  # seeded


def test_a_delay_on_a_critical_activity_moves_the_finish_by_its_working_days() -> None:
    plain = p6_update_series(n_updates=4, switch_update=None)
    critical = chain_codes(40)[0][0]  # the first activity of the critical chain
    assert plain[1].schedule[critical].critical
    delays = [PlantedDelay(update_index=2, activity_code=critical, days=10)]
    series = p6_update_series(n_updates=4, delays=delays, switch_update=None)
    assert series[1] == plain[1]  # nothing changes before the planted update
    for k in (2, 3):
        slip = workday_index(series[k].finish) - workday_index(plain[k].finish)
        assert slip == 10
    assert series[2].schedule[critical].early_finish > plain[2].schedule[critical].early_finish


def test_history_is_fixed_and_the_plan_of_unstarted_work_follows_the_reschedule() -> None:
    series = p6_update_series(n_updates=5)
    first = series[0].schedule
    assert all(s.target_start == s.early_start for s in first.values())  # update 1 is the baseline
    for before, after in zip(series, series[1:], strict=False):
        for code, new in after.schedule.items():
            old = before.schedule[code]
            if old.actual_start is not None:
                assert new.actual_start == old.actual_start  # actuals are history
            if old.actual_finish is not None:
                assert new.actual_finish == old.actual_finish
            if new.status == "not_started":
                assert new.target_start == new.early_start  # planned dates follow the reschedule
                assert after.data_date is not None and new.early_start >= after.data_date
            else:
                assert new.target_start == old.target_start  # started work keeps its last plan
    moved = [
        c
        for c, s in series[-1].schedule.items()
        if s.status == "not_started" and s.target_start != first[c].target_start
    ]
    assert moved  # the baseline (update 1) differs from the later plan
    slipped = [
        c
        for c, s in series[-1].schedule.items()
        if s.actual_start and s.actual_start > first[c].target_start
    ]
    assert slipped  # progress varies: some work started later than baseline


def test_the_critical_path_switches_to_the_branch_when_it_is_delayed_past_its_float() -> None:
    main, branch = chain_codes(40)
    series = p6_update_series(n_updates=6, switch_update=3)
    before, after = series[2].schedule, series[3].schedule
    assert all(before[c].critical for c in main)
    assert not any(before[c].critical for c in branch)
    assert before[branch[1]].total_float_hours == Decimal("16")  # 2 working days of float
    assert all(after[c].critical for c in branch)
    assert not any(after[c].critical for c in main)
    assert after[main[0]].total_float_hours == Decimal("24")  # 5 delay days - 2 float = 3 days
    assert series[3].finish > series[2].finish
    plain = p6_update_series(n_updates=6, switch_update=None)
    assert not any(plain[3].schedule[c].critical for c in branch)
    assert all(plain[3].schedule[c].critical for c in main)


def test_the_budget_is_fixed_while_actual_plus_remaining_cost_grows_with_a_delay() -> None:
    plain = p6_update_series(n_updates=4, switch_update=None)
    branch = chain_codes(40)[0][1]
    series = p6_update_series(
        n_updates=4,
        delays=[PlantedDelay(update_index=2, activity_code=branch, days=6)],
        switch_update=None,
    )
    pick = {r.task_code: r for r in series[2].assignments}[branch]
    base = {r.task_code: r for r in plain[2].assignments}[branch]
    assert pick.target_cost == base.target_cost and pick.target_qty == base.target_qty
    assert pick.actual_cost + pick.remaining_cost > base.actual_cost + base.remaining_cost


def test_the_calendar_is_five_days_and_floats_are_working_days() -> None:
    update = late_update()
    for code, s in update.schedule.items():
        for stamp in (s.early_start, s.early_finish, s.late_start, s.late_finish):
            assert stamp.weekday() < 5, code
        if s.total_float_hours is not None:
            slip = workday_index(s.late_finish) - workday_index(s.early_finish)
            assert Decimal(slip * 8) == s.total_float_hours or s.early_start == s.early_finish


def test_planting_a_delay_on_an_already_complete_activity_is_refused() -> None:
    with pytest.raises(ValueError, match="complete"):
        p6_update_series(
            n_updates=4, delays=[PlantedDelay(update_index=3, activity_code="A001", days=5)]
        )


def test_stored_float_dates_and_driving_flag_read_verbatim(tmp_path: Path) -> None:
    update = late_update()
    items, _ = read(write_xer(tmp_path / "u.xer", update))
    by_code = {a.code: a for a in of_type(items, P6Activity)}
    assert set(by_code) == {a.code for a in update.activities}
    for code, sched in update.schedule.items():
        act = by_code[code]
        assert act.total_float_hours == sched.total_float_hours
        assert act.free_float_hours == sched.free_float_hours
        assert act.driving_path is sched.driving
        assert act.status == sched.status
        assert act.early_start == sched.early_start
        assert act.early_finish == sched.early_finish
        assert act.late_start == sched.late_start
        assert act.late_finish == sched.late_finish
        assert act.actual_start == sched.actual_start
        assert act.actual_finish == sched.actual_finish
        assert act.remaining_duration_hours == sched.remaining_hours
        assert act.is_critical is sched.critical
        assert act.target_start == sched.target_start
        assert act.target_finish == sched.target_finish
        assert act.original_duration_hours == sched.original_hours
        assert act.early_start.tzinfo is None  # naive, as P6 wrote it (F21)
    statuses = {a.status for a in by_code.values()}
    assert statuses == {"not_started", "in_progress", "complete"}


def test_critical_by_total_float_threshold_and_by_longest_path(tmp_path: Path) -> None:
    update = late_update()
    open_codes = [c for c, s in update.schedule.items() if s.status != "complete"]
    a, b, c = open_codes[:3]
    sched = dict(update.schedule)
    sched[a] = dataclasses.replace(sched[a], total_float_hours=Decimal("16"), driving=False)
    sched[b] = dataclasses.replace(sched[b], total_float_hours=Decimal("24"), driving=True)
    sched[c] = dataclasses.replace(sched[c], total_float_hours=None, driving=False)

    by_float = dataclasses.replace(
        update,
        schedule=sched,
        critical_rule="total_float",
        critical_float_hours=Decimal("16"),
    )
    items, _ = read(write_xer(tmp_path / "f.xer", by_float))
    acts = {x.code: x for x in of_type(items, P6Activity)}
    assert of_type(items, P6Project)[0].critical_rule == "total_float"
    assert of_type(items, P6Project)[0].critical_float_hours == Decimal("16")
    assert acts[a].is_critical is True  # 16 <= 16
    assert acts[b].is_critical is False  # 24 > 16, although P6 flagged it driving
    assert acts[c].is_critical is False  # null float is never critical

    by_path = dataclasses.replace(by_float, critical_rule="longest_path")
    items, _ = read(write_xer(tmp_path / "p.xer", by_path))
    acts = {x.code: x for x in of_type(items, P6Activity)}
    assert of_type(items, P6Project)[0].critical_rule == "longest_path"
    assert acts[a].is_critical is False  # float is ignored; P6 did not flag it driving
    assert acts[b].is_critical is True
    assert acts[c].is_critical is False


def test_complete_activity_not_critical_even_with_null_float(tmp_path: Path) -> None:
    update = late_update()
    done = [c for c, s in update.schedule.items() if s.status == "complete"]
    assert len(done) >= 2
    sched = dict(update.schedule)
    sched[done[0]] = dataclasses.replace(
        sched[done[0]], total_float_hours=None, driving=True, critical=True
    )
    sched[done[1]] = dataclasses.replace(
        sched[done[1]], total_float_hours=Decimal("0"), driving=True, critical=True
    )
    for rule in ("total_float", "longest_path"):
        mod = dataclasses.replace(update, schedule=sched, critical_rule=rule)
        items, _ = read(write_xer(tmp_path / f"{rule}.xer", mod))
        acts = {x.code: x for x in of_type(items, P6Activity)}
        assert acts[done[0]].total_float_hours is None
        assert acts[done[0]].is_critical is False
        assert acts[done[1]].is_critical is False
        assert acts[done[1]].driving_path is True  # stored flag is still read verbatim


def test_data_date_falls_back_to_next_data_date_with_warning(tmp_path: Path) -> None:
    update = dataclasses.replace(late_update(), data_date=None)
    items, report = read(write_xer(tmp_path / "u.xer", update))
    assert of_type(items, P6Project)[0].data_date == update.next_data_date
    assert "data_date_from_next_data_date" in report["warnings"]


def test_no_data_date_at_all_yields_none_without_warning(tmp_path: Path) -> None:
    path = simple(tmp_path, [], project_row(recalc="", next_data_date=""))
    items, report = read(path)
    assert of_type(items, P6Project)[0].data_date is None
    assert report["warnings"] == []


def test_cp1256_arabic_names_decoded_with_warning(tmp_path: Path) -> None:
    update = late_update()
    path = write_xer(tmp_path / "a.xer", update, encoding="cp1256", arabic_names=True)
    with pytest.raises(UnicodeDecodeError):
        path.read_bytes().decode("utf-8")
    items, report = read(path)
    names = [a.name for a in of_type(items, P6Activity)]
    assert any(ARABIC_WORD in n for n in names)
    assert "�" not in "".join(names)
    assert any("ا" in w.name for w in of_type(items, P6Wbs))
    assert report["warnings"] == ["decoded_cp1256"]


def test_utf8_bom_ok(tmp_path: Path) -> None:
    update = late_update()
    path = write_xer(tmp_path / "b.xer", update, encoding="utf-8-sig", arabic_names=True)
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")
    items, report = read(path)
    assert isinstance(items[0], P6Project)
    assert any(ARABIC_WORD in a.name for a in of_type(items, P6Activity))
    assert report["warnings"] == []
    # and without a BOM
    plain = write_xer(tmp_path / "n.xer", update, encoding="utf-8", arabic_names=True)
    items, report = read(plain)
    assert any(ARABIC_WORD in a.name for a in of_type(items, P6Activity))
    assert report["warnings"] == []


def test_multi_project_without_choice_refused_with_codes(tmp_path: Path) -> None:
    update = late_update()
    path = write_xer(tmp_path / "m.xer", update, extra_projects=2)
    report = ReportBuilder()
    stream = read_xer(path, encoding="auto", project_code=None, report=report)
    with pytest.raises(ImportRefused) as raised:
        next(stream)  # refused before anything is yielded
    assert raised.value.code == "choose_p6_project"
    assert raised.value.detail == {"codes": [update.project_code, "PRJ-X1", "PRJ-X2"]}
    with pytest.raises(ImportRefused) as unknown:
        list(read_xer(path, encoding="auto", project_code="NOPE", report=ReportBuilder()))
    assert unknown.value.code == "choose_p6_project"
    assert unknown.value.detail == {"codes": [update.project_code, "PRJ-X1", "PRJ-X2"]}


def test_multi_project_with_choice_reads_only_that_project(tmp_path: Path) -> None:
    update = late_update()
    path = write_xer(tmp_path / "m.xer", update, extra_projects=2)

    items, report = read(path, project_code=update.project_code)
    assert len(of_type(items, P6Activity)) == 40
    assert len(of_type(items, P6Relationship)) == sum(len(a.preds) for a in update.activities)
    assert {a.code for a in of_type(items, P6Activity)} == {a.code for a in update.activities}
    assert report["skipped_by_reason"]["other_project"] > 0  # counted, never silent
    assert "duplicate_in_file" not in report["skipped_by_reason"]  # same codes in other projects

    other, _ = read(path, project_code="PRJ-X2")
    assert of_type(other, P6Project)[0].code == "PRJ-X2"
    assert len(of_type(other, P6Activity)) == 3
    assert len(of_type(other, P6Wbs)) == 1
    assert len(of_type(other, P6Relationship)) == 2


# --- structure and refusals ---------------------------------------------------------------


def test_task_before_project_refused(tmp_path: Path) -> None:
    path = write_text(
        tmp_path / "o.xer",
        xer_text(
            ("TASK", TASK_FIELDS, [task_row("1", "A")]),
            ("PROJECT", PROJECT_FIELDS, [project_row()]),
        ),
    )
    with pytest.raises(ImportRefused) as raised:
        read(path)
    assert raised.value.code == "unexpected_table_order"


def test_project_rows_after_other_tables_refused(tmp_path: Path) -> None:
    path = write_text(
        tmp_path / "o.xer",
        xer_text(
            ("PROJECT", PROJECT_FIELDS, [project_row()]),
            ("TASK", TASK_FIELDS, [task_row("1", "A")]),
            ("PROJECT", PROJECT_FIELDS, [project_row("2", "LATE")]),
        ),
    )
    with pytest.raises(ImportRefused) as raised:
        read(path)
    assert raised.value.code == "unexpected_table_order"


def test_file_without_a_project_is_refused(tmp_path: Path) -> None:
    path = write_text(tmp_path / "n.xer", xer_text(("OBS", ["obs_id"], [["1"]])))
    with pytest.raises(ImportRefused) as raised:
        read(path)
    assert raised.value.code == "wrong_file_type"
    assert raised.value.detail == {"reason": "no_project"}


def test_duplicate_task_code_skipped(tmp_path: Path) -> None:
    path = simple(tmp_path, [task_row("1", "A100"), task_row("2", "A200"), task_row("3", "A100")])
    items, report = read(path)
    assert [a.code for a in of_type(items, P6Activity)] == ["A100", "A200"]
    assert [a.source_id for a in of_type(items, P6Activity)] == ["1", "2"]  # first one wins
    assert report["skipped_by_reason"] == {"duplicate_in_file": 1}
    assert report["skipped_rows"][0]["row"] == 9  # the file line of the duplicate


def test_unparsable_date_skips_the_row_as_bad_date(tmp_path: Path) -> None:
    path = simple(
        tmp_path,
        [
            task_row("1", "OK", early_start_date="2025-03-04 08:00"),
            task_row("2", "BAD", early_start_date="04/03/2025"),
            task_row("3", "ZONE", late_end_date="2025-03-04T08:00:00+03:00"),
            task_row("4", "NOON", act_end_date="2025-03-04 24:00"),
        ],
    )
    items, report = read(path)
    acts = of_type(items, P6Activity)
    assert [a.code for a in acts] == ["OK"]
    assert acts[0].early_start == datetime(2025, 3, 4, 8, 0)
    assert report["skipped_by_reason"] == {"bad_date": 3}


def test_project_row_with_a_bad_date_leaves_no_valid_project(tmp_path: Path) -> None:
    path = simple(tmp_path, [task_row("1", "A")], project_row(scd_end_date="soon"))
    with pytest.raises(ImportRefused) as raised:
        read(path)
    assert raised.value.code == "wrong_file_type"
    assert raised.value.detail == {"reason": "no_valid_project"}


def test_bad_numbers_skip_the_row_as_bad_amount(tmp_path: Path) -> None:
    path = simple(
        tmp_path,
        [
            task_row("1", "OK", total_float_hr_cnt="-24.5"),
            task_row("2", "TXT", total_float_hr_cnt="lots"),
            task_row("3", "NAN", free_float_hr_cnt="NaN"),
            task_row("4", "INF", target_drtn_hr_cnt="Infinity"),
            task_row("5", "HUGE", remain_drtn_hr_cnt="1e30"),
        ],
    )
    items, report = read(path)
    acts = of_type(items, P6Activity)
    assert [a.code for a in acts] == ["OK"]
    assert acts[0].total_float_hours == Decimal("-24.5")
    assert report["skipped_by_reason"] == {"bad_amount": 4}


def test_unknown_status_and_missing_keys_are_counted_not_dropped(tmp_path: Path) -> None:
    path = simple(
        tmp_path,
        [
            task_row("1", "OK", status_code="TK_Complete", act_end_date="2025-01-30 17:00"),
            task_row("2", "ODD", status_code="TK_Weird"),
            task_row("3", "", status_code="TK_Active"),
            task_row("", "NOID"),
            task_row("5", "FLAG", driving_path_flag="maybe"),
        ],
    )
    items, report = read(path)
    assert [a.code for a in of_type(items, P6Activity)] == ["OK"]
    assert report["skipped_by_reason"] == {"missing_required": 4}
    assert report["counts"]["skipped"] == 4


def test_activity_with_blank_driving_flag_is_none(tmp_path: Path) -> None:
    path = simple(
        tmp_path,
        [task_row("1", "A", driving_path_flag=""), task_row("2", "B", driving_path_flag="y")],
    )
    acts = of_type(read(path)[0], P6Activity)
    assert [a.driving_path for a in acts] == [None, True]


def test_relationship_types_lags_and_unknown_types(tmp_path: Path) -> None:
    pred_fields = [
        "task_pred_id",
        "task_id",
        "pred_task_id",
        "proj_id",
        "pred_proj_id",
        "pred_type",
        "lag_hr_cnt",
    ]
    path = write_text(
        tmp_path / "r.xer",
        xer_text(
            ("PROJECT", PROJECT_FIELDS, [project_row()]),
            ("TASK", TASK_FIELDS, [task_row("1", "A"), task_row("2", "B")]),
            (
                "TASKPRED",
                pred_fields,
                [
                    ["10", "2", "1", "1", "1", "PR_FS", ""],
                    ["11", "2", "1", "1", "1", "PR_SS", "16"],
                    ["12", "2", "1", "1", "1", "PR_FF", "-8.5"],
                    ["13", "2", "1", "1", "1", "PR_SF", "0"],
                    ["14", "2", "1", "1", "1", "PR_XX", "0"],
                    ["15", "2", "", "1", "1", "PR_FS", "0"],
                    ["16", "2", "1", "9", "9", "PR_FS", "0"],
                    ["17", "2", "77", "1", "5", "PR_FS", "0"],
                ],
            ),
        ),
    )
    items, report = read(path)
    rels = of_type(items, P6Relationship)
    assert [(r.source_id, r.rel_type, r.lag_hours) for r in rels] == [
        ("10", "FS", Decimal("0")),
        ("11", "SS", Decimal("16")),
        ("12", "FF", Decimal("-8.5")),
        ("13", "SF", Decimal("0")),
        ("17", "FS", Decimal("0")),  # an end in another project: the loader stages it
    ]
    assert {(r.pred_source_id, r.succ_source_id) for r in rels[:4]} == {("1", "2")}
    assert all(r.driving is None for r in rels)
    assert report["skipped_by_reason"] == {"missing_required": 2, "other_project": 1}


def test_assignments_use_resource_codes_and_need_rsrc_first(tmp_path: Path) -> None:
    rsrc = ("RSRC", ["rsrc_id", "rsrc_short_name", "rsrc_name"], [["7", "CRN", "Crane crew"]])
    ra_fields = [
        "taskrsrc_id",
        "task_id",
        "proj_id",
        "rsrc_id",
        "target_qty",
        "target_cost",
        "act_reg_cost",
        "act_ot_cost",
        "remain_cost",
    ]
    ra = (
        "TASKRSRC",
        ra_fields,
        [
            ["1", "1", "1", "7", "80", "4000.50", "1000", "250.25", "2750.25"],
            ["2", "1", "1", "", "", "10", "", "", ""],
            ["3", "1", "9", "7", "1", "1", "1", "1", "1"],
        ],
    )
    head = [
        ("PROJECT", PROJECT_FIELDS, [project_row()]),
        ("TASK", TASK_FIELDS, [task_row("1", "A")]),
    ]
    ok = write_text(tmp_path / "ok.xer", xer_text(*head, rsrc, ra))
    items, report = read(ok)
    first, second = of_type(items, P6Assignment)
    assert (first.resource_code, first.resource_name) == ("CRN", "Crane crew")
    assert (first.target_qty, first.target_cost) == (Decimal("80"), Decimal("4000.50"))
    assert first.actual_cost == Decimal("1250.25")
    assert first.remaining_cost == Decimal("2750.25")
    assert (second.resource_code, second.actual_cost, second.target_cost) == (
        None,
        None,
        Decimal("10"),
    )
    assert report["skipped_by_reason"] == {"other_project": 1}

    wrong = write_text(tmp_path / "wrong.xer", xer_text(*head, ra, rsrc))
    with pytest.raises(ImportRefused) as raised:
        read(wrong)
    assert raised.value.code == "unexpected_table_order"


def test_wbs_calendar_and_activity_fields(tmp_path: Path) -> None:
    path = write_text(
        tmp_path / "w.xer",
        xer_text(
            (
                "PROJECT",
                PROJECT_FIELDS,
                [project_row(critical_path_type="CT_DrivPath", critical_drtn_hr_cnt="")],
            ),
            (
                "CALENDAR",
                ["clndr_id", "clndr_name", "day_hr_cnt", "proj_id"],
                [
                    ["5", "Std", "8", ""],
                    ["6", "Mine", "10", "1"],
                    ["7", "Theirs", "8", "2"],
                    ["8", "NoHrs", "", ""],
                ],
            ),
            (
                "PROJWBS",
                [
                    "wbs_id",
                    "proj_id",
                    "parent_wbs_id",
                    "wbs_short_name",
                    "wbs_name",
                    "proj_node_flag",
                ],
                [
                    ["100", "1", "", "PRJ", "Whole project", "Y"],
                    ["101", "1", "100", "1.1", "Civil", "N"],
                    ["102", "2", "", "X", "x", "Y"],
                ],
            ),
            (
                "TASK",
                TASK_FIELDS,
                [
                    task_row(
                        "1",
                        "A1",
                        wbs_id="101",
                        clndr_id="5",
                        status_code="TK_Active",
                        target_drtn_hr_cnt="80",
                        remain_drtn_hr_cnt="40",
                        phys_complete_pct="50",
                        total_float_hr_cnt="0",
                        driving_path_flag="N",
                        act_start_date="2025-01-10 08:00",
                        target_start_date="2025-01-09 08:00",
                        target_end_date="2025-01-20 17:00",
                    )
                ],
            ),
        ),
    )
    items, report = read(path)
    project = items[0]
    assert isinstance(project, P6Project)
    assert (project.critical_rule, project.critical_float_hours) == ("longest_path", Decimal("0"))
    cals = of_type(items, P6Calendar)
    assert [(c.source_id, c.hours_per_day) for c in cals] == [
        ("5", Decimal("8")),
        ("6", Decimal("10")),
        ("8", None),
    ]
    wbs = of_type(items, P6Wbs)
    assert [(w.source_id, w.parent_source_id, w.code, w.name) for w in wbs] == [
        ("100", None, "PRJ", "Whole project"),
        ("101", "100", "1.1", "Civil"),
    ]
    act = of_type(items, P6Activity)[0]
    assert (act.wbs_source_id, act.calendar_source_id, act.activity_type) == ("101", "5", "TT_Task")
    assert act.status == "in_progress"
    assert (act.original_duration_hours, act.remaining_duration_hours) == (
        Decimal("80"),
        Decimal("40"),
    )
    assert act.percent_complete == Decimal("50")
    assert (
        act.is_critical is False
    )  # longest_path: the stored driving flag is N, float 0 is ignored
    assert act.actual_start == datetime(2025, 1, 10, 8, 0)
    assert (act.target_start, act.target_finish) == (
        datetime(2025, 1, 9, 8, 0),
        datetime(2025, 1, 20, 17, 0),
    )
    assert report["skipped_by_reason"] == {"other_project": 2}  # calendar 7 and WBS 102


def test_explicit_encodings(tmp_path: Path) -> None:
    text = xer_text(
        ("PROJECT", PROJECT_FIELDS, [project_row()]),
        ("TASK", TASK_FIELDS, [task_row("1", "A", task_name="Café “slab”")]),
    )
    latin = write_text(tmp_path / "l.xer", text, "cp1252")
    items, report = read(latin, encoding="cp1252")
    assert of_type(items, P6Activity)[0].name == "Café “slab”"
    assert report["warnings"] == []
    with pytest.raises(ImportRefused) as raised:
        read(latin, encoding="utf-8")
    assert raised.value.code == "wrong_file_type"
    arabic = write_text(
        tmp_path / "a.xer",
        xer_text(
            ("PROJECT", PROJECT_FIELDS, [project_row()]),
            ("TASK", TASK_FIELDS, [task_row("1", "A", task_name=ARABIC_WORD)]),
        ),
        "cp1256",
    )
    items, report = read(arabic, encoding="cp1256")
    assert of_type(items, P6Activity)[0].name == ARABIC_WORD
    assert report["warnings"] == []  # chosen by the user, so it is not a guess
    with pytest.raises(ImportRefused):
        read(latin, encoding="latin-9")  # type: ignore[arg-type]


def test_not_an_xer_truncated_or_ragged_files(tmp_path: Path) -> None:
    for name, text, reason in [
        ("csv", "a,b,c\r\n1,2,3\r\n", "no_ermhdr"),
        ("trunc", xer_text(("PROJECT", PROJECT_FIELDS, [project_row()]), end=False), "truncated"),
        (
            "long",
            "ERMHDR\t1\r\n%T\tPROJECT\r\n%F\t" + "x" * 2_000_000 + "\r\n%E\r\n",
            "line_too_long",
        ),
    ]:
        with pytest.raises(ImportRefused) as raised:
            read(write_text(tmp_path / f"{name}.xer", text))
        assert raised.value.code == "wrong_file_type"
        assert raised.value.detail is not None
        assert raised.value.detail["reason"] == reason


def test_ragged_rows_are_padded_or_counted(tmp_path: Path) -> None:
    short = task_row("1", "SHORT")[:8]  # ends at status_code: the rest is blank
    too_long = [*task_row("2", "LONG"), "extra"]
    trailing = [*task_row("3", "TAIL"), "", ""]  # empty extra cells carry nothing
    path = simple(tmp_path, [short, too_long, trailing])
    items, report = read(path)
    assert [a.code for a in of_type(items, P6Activity)] == ["SHORT", "TAIL"]
    assert report["skipped_by_reason"] == {"missing_required": 1}
    assert "cells" in report["skipped_rows"][0]["detail"]


def test_row_before_fields_is_counted(tmp_path: Path) -> None:
    lines = (
        "ERMHDR\t1\r\n%T\tPROJECT\r\n%R\tx\r\n%F\t"
        + "\t".join(PROJECT_FIELDS)
        + "\r\n%R\t"
        + "\t".join(project_row())
        + "\r\n%E\r\n"
    )
    items, report = read(write_text(tmp_path / "f.xer", lines))
    assert isinstance(items[0], P6Project)
    assert report["skipped_by_reason"] == {"missing_required": 1}


def test_iter_xer_rows_only_builds_the_tables_asked_for(tmp_path: Path) -> None:
    path = write_text(
        tmp_path / "t.xer",
        xer_text(
            ("OBS", ["obs_id"], [["1"], ["2"]]),
            ("PROJECT", PROJECT_FIELDS, [project_row()]),
            ("MEMO", ["memo"], [["note"]]),
            ("TASK", TASK_FIELDS, [task_row("1", "A")]),
        ),
    )
    rows = list(iter_xer_rows(path, "auto", frozenset({"PROJECT", "TASK"})))
    assert [(t, n) for t, n, _ in rows] == [("PROJECT", 8), ("TASK", 14)]
    assert rows[1][2]["task_code"] == "A"
    assert rows[0][2]["proj_short_name"] == "PRJ"


@pytest.mark.slow
def test_xer_streaming_memory_is_flat(tmp_path: Path) -> None:
    path = write_xer_of_size(tmp_path / "big.xer", 20 * 1024 * 1024)
    assert path.stat().st_size >= 20 * 1024 * 1024
    report = ReportBuilder()
    count = 0
    tracemalloc.start()
    try:
        for item in read_xer(path, encoding="auto", project_code=None, report=report):
            if isinstance(item, P6Activity):
                count += 1
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert count > 10_000
    assert peak < 40 * 1024 * 1024
    assert report.to_json()["counts"]["skipped"] == 0


def test_long_rows_of_tables_nobody_reads_are_skipped_not_refused(tmp_path: Path) -> None:
    memo = "%R\t1\t" + "<p>note</p>" * 190_000 + "\t9"  # a 2 MB notebook row
    assert len(memo) > 2_000_000
    text = xer_text(
        ("PROJECT", PROJECT_FIELDS, [project_row()]),
        ("TASK", TASK_FIELDS, [task_row("1", "A"), task_row("2", "B")]),
        ("TASKMEMO", ["memo_id", "memo"], []),
    )
    head, _, tail = text.rpartition("%E")
    text = (
        head
        + memo
        + "\r\n"
        + "%T\tTASKPRED\r\n%F\t"
        + "\t".join(["task_id", "pred_task_id", "proj_id", "pred_type"])
    )
    text += "\r\n%R\t2\t1\t1\tPR_FS\r\n%E\r\n"
    items, report = read(write_text(tmp_path / "memo.xer", text))
    assert [a.code for a in of_type(items, P6Activity)] == ["A", "B"]
    assert len(of_type(items, P6Relationship)) == 1
    assert report["counts"]["skipped"] == 0
    # line numbers after the long row are still right
    rows = list(iter_xer_rows(tmp_path / "memo.xer", "auto", frozenset({"TASKPRED"})))
    assert rows[0][1] == 14


def test_a_long_row_of_a_table_that_is_read_is_still_refused(tmp_path: Path) -> None:
    row = task_row("1", "A", task_name="x" * 1_500_000)
    with pytest.raises(ImportRefused) as raised:
        read(simple(tmp_path, [row]))
    assert raised.value.detail is not None
    assert raised.value.detail["reason"] == "line_too_long"


def test_codes_offered_include_a_project_row_that_was_skipped(tmp_path: Path) -> None:
    path = write_text(
        tmp_path / "c.xer",
        xer_text(
            (
                "PROJECT",
                PROJECT_FIELDS,
                [
                    project_row("1", "GOOD"),
                    project_row("2", "BROKEN", scd_end_date="soon"),
                    project_row("3", "ALSO"),
                ],
            ),
            ("TASK", TASK_FIELDS, [task_row("1", "A")]),
        ),
    )
    with pytest.raises(ImportRefused) as raised:
        read(path)
    assert raised.value.detail == {"codes": ["GOOD", "BROKEN", "ALSO"]}


PERCENT_EXTRA = [
    "complete_pct_type",
    "act_work_qty",
    "act_equip_qty",
    "remain_work_qty",
    "remain_equip_qty",
]


def percent_read(tmp_path: Path, **over: str) -> tuple[list[P6Item], dict[str, Any]]:
    values = (
        dict(
            zip(
                TASK_FIELDS,
                task_row(
                    "1",
                    "A",
                    target_drtn_hr_cnt="80",
                    remain_drtn_hr_cnt="20",
                    phys_complete_pct="7",
                ),
                strict=True,
            )
        )
        | dict.fromkeys(PERCENT_EXTRA, "")
        | over
    )
    fields = [*TASK_FIELDS, *PERCENT_EXTRA]
    path = write_text(
        tmp_path / "pct.xer",
        xer_text(
            ("PROJECT", PROJECT_FIELDS, [project_row()]),
            ("TASK", fields, [[values[f] for f in fields]]),
        ),
    )
    return read(path)


def percent_of(tmp_path: Path, **over: str) -> P6Activity:
    return of_type(percent_read(tmp_path, **over)[0], P6Activity)[0]


def test_percent_complete_follows_the_complete_pct_type(tmp_path: Path) -> None:
    units = {
        "act_work_qty": "30",
        "act_equip_qty": "10",
        "remain_work_qty": "50",
        "remain_equip_qty": "10",
    }
    duration = percent_of(tmp_path, complete_pct_type="CP_Drtn", status_code="TK_Active")
    assert (duration.percent_type, duration.percent_complete) == ("duration", Decimal("75.00"))
    by_units = percent_of(tmp_path, complete_pct_type="CP_Units", status_code="TK_Active", **units)
    assert (by_units.percent_type, by_units.percent_complete) == ("units", Decimal("40.00"))
    physical = percent_of(tmp_path, complete_pct_type="CP_Phys", status_code="TK_Active")
    assert (physical.percent_type, physical.percent_complete) == ("physical", Decimal("7"))
    legacy = percent_of(tmp_path, status_code="TK_Active")
    assert (legacy.percent_type, legacy.percent_complete) == (None, Decimal("7"))


def test_percent_complete_edges(tmp_path: Path) -> None:
    zero = {"target_drtn_hr_cnt": "0", "remain_drtn_hr_cnt": "0", "complete_pct_type": "CP_Drtn"}
    done = percent_of(tmp_path, status_code="TK_Complete", **zero)
    assert done.percent_complete == Decimal(100)  # finished work with nothing to divide
    assert percent_of(tmp_path, status_code="TK_Active", **zero).percent_complete is None
    over = percent_of(
        tmp_path, complete_pct_type="CP_Drtn", status_code="TK_Active", remain_drtn_hr_cnt="120"
    )
    assert over.percent_complete == Decimal("0.00")  # remaining above the original is held at 0
    no_units = percent_of(tmp_path, complete_pct_type="CP_Units", status_code="TK_Active")
    assert no_units.percent_complete is None


def test_unknown_complete_pct_type_skips_the_row(tmp_path: Path) -> None:
    items, report = percent_read(tmp_path, complete_pct_type="CP_Weird")
    assert of_type(items, P6Activity) == []
    assert report["skipped_by_reason"] == {"missing_required": 1}
