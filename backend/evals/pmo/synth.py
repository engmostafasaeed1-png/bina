"""Synthetic P6 update series with planted delays, written as ``.xer`` or P6 XML files.

Test data only. The generator runs a small forward and backward pass over the activity network so
the floats, dates and critical flags it writes are consistent with each other, the way P6 would
store them. The product never does this: the reader takes what P6 stored. No product imports
except ``app.pmo.sources.types`` and, for the ERP exports, the mapping profiles (an export is
written in its profile's column names and number format).
"""

import csv
import io
import random
import zipfile
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Literal
from xml.sax.saxutils import escape

from openpyxl import Workbook
from pypdf import PdfReader, PdfWriter

from app.pmo.sources.profiles import Profile, get_profile
from app.pmo.sources.types import CriticalRule

HOURS_PER_DAY = 8
WORKDAYS_PER_UPDATE = 20  # 28 calendar days: the data date moves a month at a time
PROJECT_START = datetime(2025, 1, 6, 8, 0)  # a Monday
DATE_FORMAT = "%Y-%m-%d %H:%M"
MILESTONE_NAME = "Project completion"

ARABIC_PHRASES = ("أعمال الحفر", "أعمال الخرسانة", "أعمال التشطيب", "أعمال الكهرباء")
ARABIC_RESOURCES = ("طاقم العمالة", "حفارة", "مقاول الباطن", "مواد البناء")
RESOURCES = (
    ("LAB-01", "Labour crew"),
    ("EQP-01", "Excavator"),
    ("SUB-01", "Subcontractor"),
    ("MAT-01", "Materials"),
)
RATES = (50, 75, 100, 125)  # cost per hour for each resource above

Status = Literal["not_started", "in_progress", "complete"]


@dataclass(frozen=True)
class SynthActivity:
    code: str
    name: str
    wbs_code: str
    duration_days: int
    preds: list[str]
    percent: int = 0


@dataclass(frozen=True)
class PlantedDelay:
    """From ``update_index`` on, the activity takes ``days`` longer than it did before."""

    update_index: int
    activity_code: str
    days: int


@dataclass(frozen=True)
class SynthSchedule:
    """What the writer stores for one activity: consistent with the network, like P6's."""

    early_start: datetime
    early_finish: datetime
    late_start: datetime
    late_finish: datetime
    target_start: datetime
    target_finish: datetime
    total_float_hours: Decimal | None
    free_float_hours: Decimal | None
    actual_start: datetime | None
    actual_finish: datetime | None
    original_hours: Decimal
    remaining_hours: Decimal
    status: Status
    critical: bool
    driving: bool


@dataclass(frozen=True)
class SynthAssignment:
    task_code: str
    resource_code: str
    target_qty: Decimal
    target_cost: Decimal
    actual_cost: Decimal
    remaining_cost: Decimal


@dataclass(frozen=True)
class SynthUpdate:
    index: int
    project_code: str
    project_name: str
    data_date: datetime | None
    next_data_date: datetime
    finish: datetime
    critical_rule: CriticalRule
    critical_float_hours: Decimal
    activities: list[SynthActivity]
    schedule: dict[str, SynthSchedule]
    wbs: list[tuple[str, str]]  # the project root first, then its groups
    assignments: list[SynthAssignment]


# --- the network ------------------------------------------------------------------------

# The network ends in two parallel chains of three activities that both feed the completion
# milestone: the first is the critical path, the second has 2 working days of float. A delay on
# the second chain longer than that makes it the critical path (a planted critical-path switch).
CHAIN_DAYS = {"main": (10, 12, 8), "branch": (9, 11, 8)}
BRANCH_FLOAT_DAYS = 2
SWITCH_DAYS = 5
CHAIN_ACTIVITIES = 7  # two chains of three and the completion milestone


def chain_codes(n_activities: int) -> tuple[list[str], list[str]]:
    """The activity codes of the critical chain and of the near-critical branch."""
    first = n_activities - CHAIN_ACTIVITIES
    return (
        [f"A{first + j + 1:03d}" for j in range(3)],
        [f"A{first + 3 + j + 1:03d}" for j in range(3)],
    )


def _network(n_activities: int, seed: int) -> list[SynthActivity]:
    if n_activities < CHAIN_ACTIVITIES + 3:
        raise ValueError(f"a synthetic schedule needs at least {CHAIN_ACTIVITIES + 3} activities")
    rng = random.Random(seed)
    last = n_activities - 1
    n_free = n_activities - CHAIN_ACTIVITIES
    preds: list[set[int]] = [set() for _ in range(n_activities)]
    for i in range(1, n_free):
        preds[i] = set(rng.sample(range(max(0, i - 8), i), k=min(i, rng.randint(1, 2))))
    sinks = {i for i in range(n_free)} - {p for ps in preds for p in ps}
    for start in (n_free, n_free + 3):
        preds[start] = set(sinks)
        preds[start + 1] = {start}
        preds[start + 2] = {start + 1}
    preds[last] = {n_free + 2, n_free + 5}
    durations = [rng.randint(3, 20) for _ in range(n_free)]
    durations += [*CHAIN_DAYS["main"], *CHAIN_DAYS["branch"], 0]
    return [
        SynthActivity(
            code=f"A{i + 1:03d}",
            name=MILESTONE_NAME if i == last else f"Activity A{i + 1:03d}",
            wbs_code=f"1.{i // 10 + 1}",
            duration_days=durations[i],
            preds=[f"A{p + 1:03d}" for p in sorted(preds[i])],
        )
        for i in range(n_activities)
    ]


# --- working days -----------------------------------------------------------------------
# Index 0 is the first working day (a Monday); the calendar is Monday to Friday, 08:00-17:00,
# 8 hours a day, the same as the "Standard 5 day" calendar the writer declares. An activity
# that starts on day s and lasts d days starts at 08:00 of day s and finishes at 17:00 of day
# s + d - 1; a milestone (d = 0) sits at 17:00 of the day before s.


def _day(index: int) -> datetime:
    weeks, weekday = divmod(index, 5)
    return PROJECT_START + timedelta(days=7 * weeks + weekday)


def workday_index(moment: datetime) -> int:
    """The working-day number of ``moment`` (a weekend counts as the Friday before it)."""
    weeks, rest = divmod((moment.date() - PROJECT_START.date()).days, 7)
    return weeks * 5 + min(rest, 4)


def _span(start: int, finish: int, days: int) -> tuple[datetime, datetime]:
    """The start and finish stamps of an activity from working-day indexes (``finish`` is
    exclusive: the day after the last working day)."""
    if days > 0:
        return _day(start), _day(finish - 1).replace(hour=17)
    stamp = _day(start - 1).replace(hour=17) if start > 0 else _day(0)
    return stamp, stamp


def _hours(days: int) -> Decimal:
    return Decimal(days * HOURS_PER_DAY)


def p6_update_series(
    n_updates: int = 6,
    n_activities: int = 40,
    delays: Sequence[PlantedDelay] = (),
    seed: int = 1,
    switch_update: int | None = 3,
) -> list[SynthUpdate]:
    """``n_updates`` P6 updates, each 28 days (20 working days) after the one before.

    Delays are cumulative from their update on, and may only hit an activity that was not yet
    complete in the update before. Beyond the delays the series behaves like real P6 data:

    - progress varies: some activities run a day over or under, and some start a day late, so
      actual dates never equal the plan;
    - actual dates are history and never change; the not-started activities are rescheduled at
      every update and cannot start before the data date, and their planned (target) dates
      follow the early dates, while started and finished activities keep their last plan. Only
      the first update's planned dates are the baseline;
    - the budget (target quantity and cost) is fixed, and actual and remaining cost follow the
      hours worked and left, so the cost at completion grows with a delay;
    - at update ``switch_update`` (None for none) the near-critical branch is delayed past its
      float, so the critical path moves from the main chain to the branch.
    """
    base = _network(n_activities, seed)
    codes = [a.code for a in base]
    index = {c: i for i, c in enumerate(codes)}
    n_free = n_activities - CHAIN_ACTIVITIES
    switch = []
    if switch_update is not None and switch_update < n_updates:
        switch = [PlantedDelay(switch_update, chain_codes(n_activities)[1][1], SWITCH_DAYS)]
    all_delays = [*delays, *switch]
    for delay in all_delays:
        if delay.activity_code not in index:
            raise ValueError(f"unknown activity {delay.activity_code}")
        if not 0 <= delay.update_index < n_updates:
            raise ValueError(f"update {delay.update_index} is not in the series")
    base_days = [a.duration_days for a in base]
    vary = random.Random(seed * 1000 + 7)
    over = [
        vary.choice((-1, 0, 0, 0, 1)) if i < n_free and base_days[i] >= 4 else 0
        for i in range(n_activities)
    ]
    slip = [vary.choice((0, 0, 0, 1)) if i < n_free else 0 for i in range(n_activities)]
    wbs_codes = sorted({a.wbs_code for a in base})
    wbs = [("PRJ-SYN", "Synthetic project")] + [(c, f"Package {c}") for c in wbs_codes]
    successors: list[list[int]] = [[] for _ in base]
    for i, act in enumerate(base):
        for p in act.preds:
            successors[index[p]].append(i)

    series: list[SynthUpdate] = []
    actuals: dict[str, tuple[int, int | None]] = {}  # start, finish: history, never changes
    plan: dict[str, tuple[int, int]] = {}
    done_before: set[str] = set()
    for k in range(n_updates):
        data_day = WORKDAYS_PER_UPDATE * (k + 1)
        dur = list(base_days)
        for delay in all_delays:
            if delay.update_index <= k:
                dur[index[delay.activity_code]] += delay.days
            if delay.update_index == k and delay.activity_code in done_before:
                raise ValueError(
                    f"{delay.activity_code} was already complete in update {k - 1}: "
                    "a delay cannot be planted on it"
                )
        # Running over or under, and starting late, only show once the work has started.
        planned = list(dur)
        dur = [max(1, d + over[i]) if base_days[i] else 0 for i, d in enumerate(dur)]
        es, ef, remaining = [0] * len(base), [0] * len(base), [0] * len(base)
        status: list[Status] = ["not_started"] * len(base)
        for i, act in enumerate(base):
            code = act.code
            pred_finish = max((ef[index[p]] for p in act.preds), default=0)
            start = actuals[code][0] if code in actuals else pred_finish + slip[i]
            es[i] = start
            if code not in actuals and start >= data_day:
                # Not started: P6 reschedules it from its predecessors, but never before the
                # data date, and knows nothing yet of a late start or an overrun.
                es[i] = max(pred_finish, data_day)
                dur[i] = planned[i]
                ef[i], remaining[i] = es[i] + dur[i], dur[i]
                continue
            known_finish = actuals[code][1] if code in actuals else None
            finish = known_finish if known_finish is not None else start + dur[i]
            if finish <= data_day:
                status[i], ef[i] = "complete", finish
                actuals[code] = (start, finish)
            else:
                status[i], ef[i], remaining[i] = "in_progress", finish, finish - data_day
                actuals[code] = (start, None)
        end = max(ef)
        ls, lf = list(es), list(ef)
        for i in reversed(range(len(base))):
            if status[i] != "complete":
                lf[i] = min((ls[s] for s in successors[i]), default=end)
                ls[i] = lf[i] - (ef[i] - es[i])
        total = [ls[i] - es[i] for i in range(len(base))]
        free = [min((es[s] for s in successors[i]), default=end) - ef[i] for i in range(len(base))]

        activities: list[SynthActivity] = []
        schedule: dict[str, SynthSchedule] = {}
        for i, act in enumerate(base):
            done = status[i] == "complete"
            if k == 0 or status[i] == "not_started" or act.code not in plan:
                plan[act.code] = (es[i], ef[i])
            percent = 0
            if done:
                percent = 100
            elif status[i] == "in_progress":
                percent = min(99, max(1, round(100 * (dur[i] - remaining[i]) / dur[i])))
            critical = not done and total[i] <= 0
            early = _span(es[i], ef[i], dur[i])
            late = _span(ls[i], lf[i], dur[i])
            target = _span(*plan[act.code], dur[i])
            activities.append(
                SynthActivity(act.code, act.name, act.wbs_code, dur[i], list(act.preds), percent)
            )
            schedule[act.code] = SynthSchedule(
                early_start=early[0],
                early_finish=early[1],
                late_start=late[0],
                late_finish=late[1],
                target_start=target[0],
                target_finish=target[1],
                total_float_hours=None if done else _hours(total[i]),
                free_float_hours=None if done else _hours(free[i]),
                actual_start=None if status[i] == "not_started" else early[0],
                actual_finish=early[1] if done else None,
                original_hours=_hours(dur[i]),
                remaining_hours=_hours(remaining[i]),
                status=status[i],
                critical=critical,
                driving=critical,
            )
            if done:
                done_before.add(act.code)
        series.append(
            SynthUpdate(
                index=k,
                project_code="PRJ-SYN",
                project_name="Synthetic project",
                data_date=_day(data_day),
                next_data_date=_day(data_day + WORKDAYS_PER_UPDATE),
                finish=_span(end, end, 0)[0],
                critical_rule="total_float",
                critical_float_hours=Decimal(0),
                activities=activities,
                schedule=schedule,
                wbs=wbs,
                assignments=_assignments(base_days, activities, schedule),
            )
        )
    return series


def _assignments(
    base_days: Sequence[int],
    activities: Sequence[SynthActivity],
    schedule: dict[str, SynthSchedule],
) -> list[SynthAssignment]:
    """One resource per activity. The budget is fixed at the planned hours; actual and remaining
    cost follow the hours worked and the hours still to go."""
    out: list[SynthAssignment] = []
    for i, act in enumerate(activities):
        if base_days[i] == 0:
            continue
        slot = i % len(RESOURCES)
        rate = Decimal(RATES[slot])
        sched = schedule[act.code]
        qty = _hours(base_days[i])
        worked = sched.original_hours - sched.remaining_hours
        out.append(
            SynthAssignment(
                act.code,
                RESOURCES[slot][0],
                qty,
                qty * rate,
                worked * rate,
                sched.remaining_hours * rate,
            )
        )
    return out


# --- the .xer writer --------------------------------------------------------------------

PROJECT_FIELDS = (
    "proj_id",
    "proj_short_name",
    "last_recalc_date",
    "next_data_date",
    "scd_end_date",
    "critical_drtn_hr_cnt",
    "critical_path_type",
)
CALENDAR_FIELDS = ("clndr_id", "clndr_name", "day_hr_cnt", "proj_id")
WBS_FIELDS = ("wbs_id", "proj_id", "parent_wbs_id", "wbs_short_name", "wbs_name", "proj_node_flag")
RSRC_FIELDS = ("rsrc_id", "rsrc_short_name", "rsrc_name")
TASK_FIELDS = (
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
    "complete_pct_type",
    "phys_complete_pct",
    "early_start_date",
    "early_end_date",
    "late_start_date",
    "late_end_date",
    "act_start_date",
    "act_end_date",
    "target_start_date",
    "target_end_date",
)
PRED_FIELDS = (
    "task_pred_id",
    "task_id",
    "pred_task_id",
    "proj_id",
    "pred_proj_id",
    "pred_type",
    "lag_hr_cnt",
)
TASKRSRC_FIELDS = (
    "taskrsrc_id",
    "task_id",
    "proj_id",
    "rsrc_id",
    "target_qty",
    "target_cost",
    "act_reg_cost",
    "act_ot_cost",
    "remain_cost",
)
STATUS_CODES = {"not_started": "TK_NotStart", "in_progress": "TK_Active", "complete": "TK_Complete"}
MAIN_PROJECT_ID = 1001
EXTRA_TASKS = 3


class _XerFile:
    """Writes tables the way P6 does: a header, then ``%T``/``%F``/``%R`` blocks, then ``%E``."""

    def __init__(self, path: Path, encoding: str) -> None:
        self.path = path
        self._encoding = encoding
        self.bytes_written = 0

    def __enter__(self) -> "_XerFile":
        self._handle = self.path.open("w", encoding=self._encoding, newline="")
        self.line("ERMHDR\t19.12\t2025-01-05\tProject\tadmin\tsynthetic\tProject Management\tUSD")
        return self

    def __exit__(self, *exc: object) -> None:
        if exc[0] is None:
            self.line("%E")
        self._handle.close()

    def line(self, text: str) -> None:
        self._handle.write(text + "\r\n")
        self.bytes_written += len(text.encode(self._encoding)) + 2

    def table(self, name: str, fields: Sequence[str], rows: Iterable[Sequence[str]]) -> None:
        self.line(f"%T\t{name}")
        self.line("%F\t" + "\t".join(fields))
        for row in rows:
            self.line("%R\t" + "\t".join(row))


def _stamp(value: datetime | None) -> str:
    return value.strftime(DATE_FORMAT) if value else ""


def _task_row(
    task_id: int,
    proj_id: int,
    wbs_id: int,
    code: str,
    name: str,
    *,
    task_type: str,
    sched: SynthSchedule,
    physical: Decimal | None = None,
) -> list[str]:
    return [
        str(task_id),
        str(proj_id),
        str(wbs_id),
        "9000",
        code,
        name,
        task_type,
        STATUS_CODES[sched.status],
        "" if sched.total_float_hours is None else str(sched.total_float_hours),
        "" if sched.free_float_hours is None else str(sched.free_float_hours),
        "Y" if sched.driving else "N",
        str(sched.original_hours),
        str(sched.remaining_hours),
        # P6's default type, with the physical percent left at 0 as P6 leaves it; an activity
        # in ``physical`` is measured by physical percent instead (0-100 in an XER)
        "CP_Drtn" if physical is None else "CP_Phys",
        "0" if physical is None else str(physical),
        _stamp(sched.early_start),
        _stamp(sched.early_finish),
        _stamp(sched.late_start),
        _stamp(sched.late_finish),
        _stamp(sched.actual_start),
        _stamp(sched.actual_finish),
        _stamp(sched.target_start),
        _stamp(sched.target_finish),
    ]


def write_xer(
    path: Path,
    update: SynthUpdate,
    *,
    encoding: str = "utf-8",
    extra_projects: int = 0,
    arabic_names: bool = False,
    physical: Mapping[str, Decimal] | None = None,
) -> Path:
    """Write ``update`` as an XER. ``physical`` maps activity codes to a physical percent
    complete (0-100) that replaces their duration percent. ``extra_projects`` adds that many
    small other projects (codes ``PRJ-X1``..) that reuse the activity codes ``A001``..;
    ``arabic_names`` writes Arabic names."""
    activities = update.activities
    last = len(activities) - 1

    def name_of(i: int, act: SynthActivity) -> str:
        return f"{ARABIC_PHRASES[i % len(ARABIC_PHRASES)]} {act.code}" if arabic_names else act.name

    wbs_ids = {code: 2000 + n for n, (code, _) in enumerate(update.wbs)}
    root_code = update.wbs[0][0]
    task_ids = {a.code: 5000 + i for i, a in enumerate(activities)}
    with _XerFile(path, encoding) as out:
        projects = [
            [
                str(MAIN_PROJECT_ID),
                update.project_code,
                _stamp(update.data_date),
                _stamp(update.next_data_date),
                _stamp(update.finish),
                str(update.critical_float_hours),
                "CT_DrivPath" if update.critical_rule == "longest_path" else "CT_TotFloat",
            ]
        ]
        for x in range(1, extra_projects + 1):
            projects.append(
                [str(MAIN_PROJECT_ID + x), f"PRJ-X{x}", _stamp(update.data_date), "",
                 _stamp(update.finish), "0", "CT_TotFloat"]
            )  # fmt: skip
        out.table("PROJECT", PROJECT_FIELDS, projects)
        calendars = [["9000", "Standard 5 day", "8", ""]]
        calendars += [
            [str(9000 + x), f"X{x} calendar", "8", str(MAIN_PROJECT_ID + x)]
            for x in range(1, extra_projects + 1)
        ]
        out.table("CALENDAR", CALENDAR_FIELDS, calendars)

        wbs_rows = []
        for n, (code, name) in enumerate(update.wbs):
            if arabic_names:
                name = "المشروع" if n == 0 else f"المرحلة {code}"
            wbs_rows.append(
                [
                    str(wbs_ids[code]),
                    str(MAIN_PROJECT_ID),
                    "" if n == 0 else str(wbs_ids[root_code]),
                    code,
                    name,
                    "Y" if n == 0 else "N",
                ]
            )
        for x in range(1, extra_projects + 1):
            wbs_rows.append(
                [str(2900 + x), str(MAIN_PROJECT_ID + x), "", f"PRJ-X{x}", f"Extra {x}", "Y"]
            )
        out.table("PROJWBS", WBS_FIELDS, wbs_rows)

        out.table(
            "RSRC",
            RSRC_FIELDS,
            [
                [str(3000 + n), code, ARABIC_RESOURCES[n] if arabic_names else name]
                for n, (code, name) in enumerate(RESOURCES)
            ],
        )

        task_rows = [
            _task_row(
                task_ids[a.code],
                MAIN_PROJECT_ID,
                wbs_ids[a.wbs_code],
                a.code,
                name_of(i, a),
                task_type="TT_FinMile" if i == last else "TT_Task",
                sched=update.schedule[a.code],
                physical=(physical or {}).get(a.code),
            )  # fmt: skip
            for i, a in enumerate(activities)
        ]
        extra_sched = update.schedule[activities[0].code]
        for x in range(1, extra_projects + 1):
            for j in range(EXTRA_TASKS):
                task_rows.append(
                    _task_row(
                        100_000 * x + j,
                        MAIN_PROJECT_ID + x,
                        2900 + x,
                        f"A{j + 1:03d}",
                        f"Extra {x} task {j + 1}",
                        task_type="TT_Task",
                        sched=extra_sched,
                    )  # fmt: skip
                )
        out.table("TASK", TASK_FIELDS, task_rows)

        pred_rows: list[list[str]] = []
        for a in activities:
            for p in a.preds:
                pred_rows.append(
                    [str(7000 + len(pred_rows)), str(task_ids[a.code]), str(task_ids[p]),
                     str(MAIN_PROJECT_ID), str(MAIN_PROJECT_ID), "PR_FS", "0"]
                )  # fmt: skip
        for x in range(1, extra_projects + 1):
            for j in range(1, EXTRA_TASKS):
                pred_rows.append(
                    [str(100_000 * x + 50 + j), str(100_000 * x + j), str(100_000 * x + j - 1),
                     str(MAIN_PROJECT_ID + x), str(MAIN_PROJECT_ID + x), "PR_FS", "0"]
                )  # fmt: skip
        out.table("TASKPRED", PRED_FIELDS, pred_rows)

        resource_ids = {code: 3000 + n for n, (code, _) in enumerate(RESOURCES)}
        ra_rows = [
            [str(8000 + n), str(task_ids[r.task_code]), str(MAIN_PROJECT_ID),
             str(resource_ids[r.resource_code]), str(r.target_qty), str(r.target_cost),
             str(r.actual_cost), "0", str(r.remaining_cost)]
            for n, r in enumerate(update.assignments)
        ]  # fmt: skip
        for x in range(1, extra_projects + 1):
            for j in range(EXTRA_TASKS):
                ra_rows.append(
                    [str(90_000 * x + j), str(100_000 * x + j), str(MAIN_PROJECT_ID + x), "3000",
                     "8", "400", "0", "0", "400"]
                )  # fmt: skip
        out.table("TASKRSRC", TASKRSRC_FIELDS, ra_rows)
    return path


def _big_tasks(n: int) -> Iterator[list[str]]:
    sched = SynthSchedule(
        early_start=_day(10), early_finish=_day(20), late_start=_day(11), late_finish=_day(21),
        target_start=_day(10), target_finish=_day(20), total_float_hours=Decimal(8),
        free_float_hours=Decimal(0), actual_start=None, actual_finish=None,
        original_hours=Decimal(80), remaining_hours=Decimal(80), status="not_started",
        critical=False, driving=False,
    )  # fmt: skip
    filler = "structural works level " + "x" * 60
    for i in range(n):
        yield _task_row(
            10_000 + i,
            1,
            2000,
            f"B{i:07d}",
            f"{filler} {i}",
            task_type="TT_Task",
            sched=sched,
        )


def write_xer_of_size(path: Path, target_bytes: int) -> Path:
    """One project with as many activities as fit, then padded with a table the reader skips,
    until the file is at least ``target_bytes`` long. Written line by line."""
    sample = next(_big_tasks(1))
    row_bytes = len("%R\t" + "\t".join(sample)) + 2
    pred_bytes = len("%R\t100000\t100001\t100000\t1\t1\tPR_FS\t0") + 2
    n = max(2, int(0.95 * target_bytes / (row_bytes + pred_bytes)))
    with _XerFile(path, "utf-8") as out:
        out.table(
            "PROJECT",
            PROJECT_FIELDS,
            [["1", "PRJ-BIG", _stamp(PROJECT_START), "", "", "0", "CT_TotFloat"]],
        )
        out.table("CALENDAR", CALENDAR_FIELDS, [["9000", "Standard 5 day", "8", ""]])
        out.table("PROJWBS", WBS_FIELDS, [["2000", "1", "", "PRJ-BIG", "Big project", "Y"]])
        out.table("TASK", TASK_FIELDS, _big_tasks(n))
        out.table(
            "TASKPRED",
            PRED_FIELDS,
            (
                [str(500_000 + i), str(10_000 + i), str(10_000 + i - 1), "1", "1", "PR_FS", "0"]
                for i in range(1, n)
            ),
        )
        out.line("%T\tMEMOTYPE")
        out.line("%F\tmemo_id\tmemo")
        pad = "\t".join(["%R", "1", "n" * 900])
        while out.bytes_written < target_bytes:
            out.line(pad)
    return path


# --- P6 XML ------------------------------------------------------------------------------

XML_NAMESPACE = "http://xmlns.oracle.com/Primavera/P6/V19.12/API/BusinessObjects"
XML_DATE_FORMAT = "%Y-%m-%dT%H:%M:%S"
XML_STATUS = {"not_started": "Not Started", "in_progress": "In Progress", "complete": "Completed"}
XML_TYPE = {"TT_Task": "Task Dependent", "TT_FinMile": "Finish Milestone"}


def _xml(name: str, value: object | None) -> str:
    """One element; ``None`` is written the way P6 writes a null, ``xsi:nil``."""
    if value is None:
        return f'<{name} xsi:nil="true"/>'
    return f"<{name}>{escape(str(value))}</{name}>"


def _xml_record(kind: str, fields: Sequence[tuple[str, object | None]]) -> str:
    return f"<{kind}>" + "".join(_xml(k, v) for k, v in fields) + f"</{kind}>"


def _xml_stamp(value: datetime | None) -> str | None:
    return value.strftime(XML_DATE_FORMAT) if value else None


def _xml_activity(
    task_id: int,
    wbs_id: int,
    code: str,
    name: str,
    task_type: str,
    sched: SynthSchedule,
    physical: Decimal | None = None,
) -> str:
    return _xml_record(
        "Activity",
        (
            ("ObjectId", task_id),
            ("Id", code),
            ("Name", name),
            ("WBSObjectId", wbs_id),
            ("CalendarObjectId", 9000),
            ("Type", XML_TYPE[task_type]),
            ("Status", XML_STATUS[sched.status]),
            ("IsCritical", str(sched.critical).lower()),
            ("IsLongestPath", str(sched.driving).lower()),
            ("TotalFloat", sched.total_float_hours),
            ("FreeFloat", sched.free_float_hours),
            ("PlannedDuration", sched.original_hours),
            ("RemainingDuration", sched.remaining_hours),
            ("PercentCompleteType", "Duration" if physical is None else "Physical"),
            # P6 XML stores percentages as fractions (1 is complete)
            ("PhysicalPercentComplete", 0 if physical is None else physical / 100),
            ("EarlyStartDate", _xml_stamp(sched.early_start)),
            ("EarlyFinishDate", _xml_stamp(sched.early_finish)),
            ("LateStartDate", _xml_stamp(sched.late_start)),
            ("LateFinishDate", _xml_stamp(sched.late_finish)),
            ("ActualStartDate", _xml_stamp(sched.actual_start)),
            ("ActualFinishDate", _xml_stamp(sched.actual_finish)),
            ("PlannedStartDate", _xml_stamp(sched.target_start)),
            ("PlannedFinishDate", _xml_stamp(sched.target_finish)),
        ),
    )


def _xml_relationship(rel_id: int, pred_id: int, succ_id: int) -> str:
    return _xml_record(
        "Relationship",
        (
            ("ObjectId", rel_id),
            ("PredecessorActivityObjectId", pred_id),
            ("SuccessorActivityObjectId", succ_id),
            ("Type", "Finish to Start"),
            ("Lag", 0),
        ),
    )


class _XmlFile:
    """Writes a P6 XML document element by element, UTF-8, tracking the bytes written."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.bytes_written = 0

    def __enter__(self) -> "_XmlFile":
        self._handle = self.path.open("w", encoding="utf-8", newline="")
        self.write('<?xml version="1.0" encoding="UTF-8"?>\n')
        self.write(
            f'<APIBusinessObjects xmlns="{XML_NAMESPACE}" '
            'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">\n'
        )
        return self

    def __exit__(self, *exc: object) -> None:
        if exc[0] is None:
            self.write("</APIBusinessObjects>\n")
        self._handle.close()

    def write(self, text: str) -> None:
        self._handle.write(text)
        self.bytes_written += len(text.encode("utf-8"))


def _xml_project_head(update: SynthUpdate) -> str:
    fields = (
        ("ObjectId", MAIN_PROJECT_ID),
        ("Id", update.project_code),
        ("Name", update.project_name),
        ("DataDate", _xml_stamp(update.data_date)),
        ("ScheduledFinishDate", _xml_stamp(update.finish)),
        ("CriticalActivityFloatLimit", update.critical_float_hours),
        (
            "CriticalActivityPathType",
            "Longest Path" if update.critical_rule == "longest_path" else "Critical Float",
        ),
    )
    return "<Project>" + "".join(_xml(k, v) for k, v in fields)


def write_p6_xml(
    path: Path, update: SynthUpdate, *, physical: Mapping[str, Decimal] | None = None
) -> Path:
    """Write ``update`` as P6 XML with the same ids, values and flags as ``write_xer``
    (``physical`` is in percent, 0-100, and written as a fraction)."""
    activities = update.activities
    last = len(activities) - 1
    wbs_ids = {code: 2000 + n for n, (code, _) in enumerate(update.wbs)}
    root_code = update.wbs[0][0]
    task_ids = {a.code: 5000 + i for i, a in enumerate(activities)}
    resource_names = dict(RESOURCES)
    with _XmlFile(path) as out:
        calendar = (("ObjectId", 9000), ("Name", "Standard 5 day"), ("HoursPerDay", 8))
        out.write(_xml_record("Calendar", calendar) + "\n")
        out.write(_xml_project_head(update) + "\n")
        for n, (code, name) in enumerate(update.wbs):
            parent = None if n == 0 else wbs_ids[root_code]
            wbs = (("ObjectId", wbs_ids[code]), ("ParentObjectId", parent), ("Code", code))
            out.write(_xml_record("WBS", (*wbs, ("Name", name))) + "\n")
        for i, a in enumerate(activities):
            task_type = "TT_FinMile" if i == last else "TT_Task"
            out.write(
                _xml_activity(
                    task_ids[a.code], wbs_ids[a.wbs_code], a.code, a.name, task_type,
                    update.schedule[a.code], (physical or {}).get(a.code),
                ) + "\n"
            )  # fmt: skip
        rel_id = 7000
        for a in activities:
            for pred in a.preds:
                out.write(_xml_relationship(rel_id, task_ids[pred], task_ids[a.code]) + "\n")
                rel_id += 1
        for r in update.assignments:
            assignment = (
                ("ActivityObjectId", task_ids[r.task_code]),
                ("ResourceId", r.resource_code),
                ("ResourceName", resource_names[r.resource_code]),
                ("PlannedUnits", r.target_qty),
                ("PlannedCost", r.target_cost),
                ("ActualCost", r.actual_cost),
                ("RemainingCost", r.remaining_cost),
            )
            out.write(_xml_record("ResourceAssignment", assignment) + "\n")
        out.write("</Project>\n")
    return path


def write_p6_xml_of_size(path: Path, target_bytes: int) -> Path:
    """One project with as many activities and relationships as fit, then padded with notes (an
    element nobody reads) until the file is at least ``target_bytes`` long. Written element by
    element."""
    sched = SynthSchedule(
        early_start=_day(10), early_finish=_day(20), late_start=_day(11), late_finish=_day(21),
        target_start=_day(10), target_finish=_day(20), total_float_hours=Decimal(8),
        free_float_hours=Decimal(0), actual_start=None, actual_finish=None,
        original_hours=Decimal(80), remaining_hours=Decimal(80), status="not_started",
        critical=False, driving=False,
    )  # fmt: skip
    filler = "structural works level " + "x" * 60

    def activity(i: int) -> str:
        return _xml_activity(10_000 + i, 2000, f"B{i:07d}", f"{filler} {i}", "TT_Task", sched)

    row_bytes = len(activity(0)) + len(_xml_relationship(500_000, 10_000, 10_001)) + 2
    n = max(2, int(0.95 * target_bytes / row_bytes))
    head = SynthUpdate(
        index=0, project_code="PRJ-BIG", project_name="Big project", data_date=_day(0),
        next_data_date=_day(20), finish=_day(300), critical_rule="total_float",
        critical_float_hours=Decimal(0), activities=[], schedule={}, wbs=[], assignments=[],
    )  # fmt: skip
    with _XmlFile(path) as out:
        out.write(_xml_record("Calendar", (("ObjectId", 9000), ("HoursPerDay", 8))) + "\n")
        out.write(_xml_project_head(head) + "\n")
        out.write(_xml_record("WBS", (("ObjectId", 2000), ("Code", "PRJ-BIG"))) + "\n")
        for i in range(n):
            out.write(activity(i) + "\n")
        for i in range(1, n):
            out.write(_xml_relationship(500_000 + i, 10_000 + i - 1, 10_000 + i) + "\n")
        note = "<Note>" + "n" * 900 + "</Note>\n"
        while out.bytes_written < target_bytes:
            out.write(note)
        out.write("</Project>\n")
    return path


# --- Aconex mail register and the zip of its PDFs ---------------------------------------

MAIL_ORGS = ("Bina Contracting", "Al Noor Consultants", "Gulf Employer Authority", "Desert Steel")
MAIL_TYPES = (
    "Letter",
    "Instruction",
    "Site Instruction",
    "RFI",
    "RFI Response",
    "Notice",
    "Transmittal",
    "Submittal",
    "Minutes",
)
MAIL_CATEGORY = {
    "Letter": "letter",
    "Instruction": "instruction",
    "Site Instruction": "site_instruction",
    "RFI": "rfi",
    "RFI Response": "rfi_response",
    "Notice": "notice",
    "Transmittal": "transmittal",
    "Submittal": "submittal",
    "Minutes": "minutes",
}
MAIL_HEADERS = (
    "Mail No",
    "Mail Type",
    "Subject",
    "From",
    "From Organization",
    "To",
    "To Organization",
    "CC",
    "Sent Date",
    "Response Required By",
    "In Reply To",
    "Thread",
    "Status",
    "Attachments",
)
MAIL_SENT_FORMAT = "%d/%m/%Y %H:%M"
MAIL_DATE_FORMAT = "%d/%m/%Y"


@dataclass(frozen=True)
class PlantedTrigger:
    """A mail that carries something Plan 05 must find: ``text`` is its subject and the text of
    its first PDF, ``category`` the mail category the register gives it."""

    mail_number: str
    category: str
    text: str


@dataclass(frozen=True)
class SynthMail:
    mail_number: str
    mail_type: str
    subject: str
    from_user: str
    from_org: str
    to_users: tuple[str, ...]
    to_orgs: tuple[str, ...]
    cc: tuple[str, ...]
    sent_at: datetime
    response_required_by: date | None
    in_reply_to: str | None
    thread_ref: str | None
    status: str
    attachments: tuple[str, ...]  # PDF file names

    @property
    def category(self) -> str:
        return MAIL_CATEGORY.get(self.mail_type, "other")


@dataclass(frozen=True)
class SynthMailSet:
    own_organisation: str
    mails: tuple[SynthMail, ...]
    triggers: tuple[PlantedTrigger, ...]


DEFAULT_TRIGGERS = (
    PlantedTrigger("PRJ-COR-0003", "notice", "Notice of delay: late hand-over of the site"),
    PlantedTrigger("PRJ-COR-0008", "instruction", "Instruction to accelerate the slab works"),
    PlantedTrigger("PRJ-COR-0012", "rfi", "RFI on the conflict between drawings A-101 and S-204"),
)
_TRIGGER_TYPE = {
    "notice": "Notice",
    "instruction": "Instruction",
    "site_instruction": "Site Instruction",
    "rfi": "RFI",
    "letter": "Letter",
}


def aconex_mail_set(
    n_mails: int = 24,
    *,
    seed: int = 11,
    own_organisation: str = MAIL_ORGS[0],
    triggers: Sequence[PlantedTrigger] = DEFAULT_TRIGGERS,
) -> SynthMailSet:
    """A register of ``n_mails`` mails numbered ``PRJ-COR-0001`` upward, one a day. Every fourth
    mail replies to the one before it, every third is sent by ``own_organisation`` (the others
    come from its counterparties), and every third has a PDF (two for each sixth). ``triggers``
    set the subject and type of the mails they name."""
    rng = random.Random(seed)
    planted = {t.mail_number: t for t in triggers}
    others = [o for o in MAIL_ORGS if o != own_organisation]
    mails: list[SynthMail] = []
    for i in range(1, n_mails + 1):
        number = f"PRJ-COR-{i:04d}"
        trigger = planted.get(number)
        mail_type = (
            _TRIGGER_TYPE[trigger.category]
            if trigger
            else MAIL_TYPES[rng.randrange(len(MAIL_TYPES))]
        )
        outgoing = i % 3 == 0
        counterparty = others[i % len(others)]
        sent = PROJECT_START.replace(hour=9) + timedelta(days=i, minutes=7 * i)
        attachments: tuple[str, ...] = ()
        if i % 3 == 0:
            attachments = (f"{number}-main.pdf",)
            if i % 6 == 0:
                attachments += (f"{number}-annex.pdf",)
        mails.append(
            SynthMail(
                mail_number=number,
                mail_type=mail_type,
                subject=trigger.text if trigger else f"{mail_type} {i}: works progress",
                from_user=f"user{i}@{'bina' if outgoing else 'other'}.example",
                from_org=own_organisation if outgoing else counterparty,
                to_users=(f"to{i}@example.test", f"to{i + 1}@example.test"),
                to_orgs=(counterparty,) if outgoing else (own_organisation, others[0]),
                cc=(f"cc{i}@example.test",) if i % 5 == 0 else (),
                sent_at=sent,
                response_required_by=(sent + timedelta(days=14)).date() if i % 2 == 0 else None,
                in_reply_to=f"PRJ-COR-{i - 1:04d}" if i % 4 == 0 else None,
                thread_ref=None,
                status="Open" if i % 2 else "Closed",
                attachments=attachments,
            )
        )
    return SynthMailSet(own_organisation, tuple(mails), tuple(triggers))


def _register_row(mail: SynthMail) -> list[str]:
    due = mail.response_required_by
    return [
        mail.mail_number,
        mail.mail_type,
        mail.subject,
        mail.from_user,
        mail.from_org,
        "; ".join(mail.to_users),
        "; ".join(mail.to_orgs),
        "; ".join(mail.cc),
        mail.sent_at.strftime(MAIL_SENT_FORMAT),
        due.strftime(MAIL_DATE_FORMAT) if due else "",
        mail.in_reply_to or "",
        mail.thread_ref or "",
        mail.status,
        "; ".join(mail.attachments),
    ]


def aconex_register(
    path: Path,
    mailset: SynthMailSet,
    *,
    fmt: Literal["csv", "xlsx"] = "csv",
    extra_rows: Sequence[Sequence[str]] = (),
) -> Path:
    """Write the register as the profile ``aconex_mail_register`` reads it. ``extra_rows`` are
    appended as written (a repeated number, a long cell, a type nobody mapped)."""
    rows = [_register_row(m) for m in mailset.mails] + [list(r) for r in extra_rows]
    if fmt == "xlsx":
        workbook = Workbook()
        sheet = workbook.active
        assert sheet is not None
        sheet.append(list(MAIL_HEADERS))
        for row in rows:
            sheet.append(row)
        workbook.save(path)
        return path
    with path.open("w", encoding="utf-8", newline="") as out:
        writer = csv.writer(out)
        writer.writerow(MAIL_HEADERS)
        writer.writerows(rows)
    return path


def _plain_pdf(text: str, pages: int) -> bytes:
    safe = text.encode("latin-1", "replace").decode("latin-1")
    safe = safe.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    kids = " ".join(f"{3 + 2 * i} 0 R" for i in range(pages))
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {pages} >>",
    ]
    font = "<< /Font << /F1 << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> >> >>"
    for i in range(pages):
        objects.append(
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Contents {4 + 2 * i} 0 R /Resources {font} >>"
        )
        stream = f"BT /F1 12 Tf 72 720 Td ({safe} - page {i + 1}) Tj ET"
        objects.append(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream")
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n"
    ).encode()
    return bytes(out)


def pdf_bytes(text: str, *, pages: int = 1, password: str | None = None) -> bytes:
    """A small PDF whose pages carry ``text`` (so its bytes, and sha256, differ per text); with a
    ``password`` it is encrypted."""
    plain = _plain_pdf(text, pages)
    if password is None:
        return plain
    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(plain)))
    writer.encrypt(password)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def aconex_zip(path: Path, mailset: SynthMailSet) -> dict[str, str]:
    """Write the PDFs the register lists into a zip and return ``{entry name: mail number}``.
    The PDFs of every other mail sit in a folder named after the mail, the rest carry the number
    as the start of the file name. A planted trigger's text is the text of its first PDF."""
    triggers = {t.mail_number: t for t in mailset.triggers}
    placed: dict[str, str] = {}
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for index, mail in enumerate(mailset.mails):
            for position, name in enumerate(mail.attachments):
                trigger = triggers.get(mail.mail_number)
                text = trigger.text if trigger and position == 0 else f"{mail.subject} {name}"
                entry = f"{mail.mail_number}/{name}" if index % 2 else name
                archive.writestr(entry, pdf_bytes(f"{mail.mail_number} {text}"))
                placed[entry] = mail.mail_number
    return placed


# --- Unifier business-process records ---------------------------------------------------

UNIFIER_HEADERS = (
    "Record No",
    "Title",
    "Status",
    "Creation Date",
    "Due Date",
    "Amount",
    "Approved Amount",
    "Currency",
    "Cost Code",
    "References",
    "Aconex Mail No",
)
UNIFIER_DATE_FORMAT = "%Y-%m-%d"
UNIFIER_MAIL_REFS = ("PRJ-COR-0003", "PRJ-COR-0008", "PRJ-COR-0012")  # the planted triggers
UNIFIER_STATUSES = ("Draft", "Under Review", "Approved", "Rejected")


@dataclass(frozen=True)
class SynthRecord:
    """One business-process record as the export lists it."""

    record_number: str
    title: str
    status: str
    created_on: date
    due_on: date | None
    amount: Decimal
    approved_amount: Decimal | None
    currency: str
    cost_code: str
    references: tuple[str, ...]
    aconex_mail_ref: str | None


def unifier_records(
    n_records: int = 12,
    *,
    prefix: str = "CO",
    seed: int = 5,
    mail_numbers: Sequence[str] = UNIFIER_MAIL_REFS,
) -> tuple[SynthRecord, ...]:
    """``n_records`` records numbered ``<prefix>-001`` upward. Every third names a mail of the
    Aconex register (cycling through ``mail_numbers``), every second carries an approved amount
    and every fourth two references. Amounts have cents, so a float would lose them."""
    rng = random.Random(seed)
    records: list[SynthRecord] = []
    for i in range(1, n_records + 1):
        created = PROJECT_START.date() + timedelta(days=9 * i)
        amount = Decimal(rng.randrange(10_000, 9_000_000)) + Decimal(rng.randrange(100)) / 100
        records.append(
            SynthRecord(
                record_number=f"{prefix}-{i:03d}",
                title=f"{prefix} {i}: additional works, level {i}",
                status=UNIFIER_STATUSES[i % len(UNIFIER_STATUSES)],
                created_on=created,
                due_on=created + timedelta(days=30) if i % 2 else None,
                amount=amount,
                approved_amount=(amount * Decimal("0.8")).quantize(Decimal("0.01"))
                if i % 2 == 0
                else None,
                currency="SAR",
                cost_code=f"CC-{100 + i % 5}",
                references=(f"{prefix}-REF-{i}", f"DWG-{i}") if i % 4 == 0 else (),
                aconex_mail_ref=mail_numbers[(i // 3) % len(mail_numbers)]
                if mail_numbers and i % 3 == 0
                else None,
            )
        )
    return tuple(records)


def _unifier_row(record: SynthRecord) -> list[str]:
    return [
        record.record_number,
        record.title,
        record.status,
        record.created_on.strftime(UNIFIER_DATE_FORMAT),
        record.due_on.strftime(UNIFIER_DATE_FORMAT) if record.due_on else "",
        f"{record.amount:,.2f}",
        f"{record.approved_amount:,.2f}" if record.approved_amount is not None else "",
        record.currency,
        record.cost_code,
        "; ".join(record.references),
        record.aconex_mail_ref or "",
    ]


def unifier_export(
    path: Path,
    records: Sequence[SynthRecord],
    *,
    fmt: Literal["csv", "xlsx"] = "csv",
    extra_rows: Sequence[Sequence[str]] = (),
) -> Path:
    """Write the records as the profile ``unifier_bp`` reads them. ``extra_rows`` are appended as
    written (a repeated number, a long cell, a bad amount)."""
    rows = [_unifier_row(r) for r in records] + [list(r) for r in extra_rows]
    if fmt == "xlsx":
        workbook = Workbook()
        sheet = workbook.active
        assert sheet is not None
        sheet.append(list(UNIFIER_HEADERS))
        for row in rows:
            sheet.append(row)
        workbook.save(path)
        return path
    with path.open("w", encoding="utf-8", newline="") as out:
        writer = csv.writer(out)
        writer.writerow(UNIFIER_HEADERS)
        writer.writerows(rows)
    return path


# --- ERP cost exports --------------------------------------------------------------------

ErpValue = str | Decimal | date
ErpRow = dict[str, ErpValue]
ERP_DOC_TYPES = (
    "supplier_invoice",
    "customer_invoice",
    "receipt",
    "actual_cost",
    "supplier_credit",
    "customer_credit",
)
ERP_PARTIES = ("Al Noor Supplies", "Gulf Steel Trading")


def _erp_profile(profile_key: str) -> Profile:
    profile = get_profile(profile_key)
    if profile is None:
        raise KeyError(profile_key)
    return profile


def _erp_value(
    name: str,
    i: int,
    rng: random.Random,
    erp_project: str,
    currency: str,
    start: date,
    negative_every: int,
) -> ErpValue | None:
    amount = Decimal(rng.randrange(1_000, 900_000)) + Decimal(rng.randrange(100)) / 100
    if negative_every and i % negative_every == 0:
        amount = -amount  # a reversal posting
    values: dict[str, ErpValue] = {
        "line_id": f"L-{i:05d}",
        "document_number": f"{4_900_000_000 + i}",
        "posting_row": str(i % 3 + 1),
        "fiscal_year": str(start.year),
        "purchasing_document": f"45{i:08d}",
        "item_number": "10",
        "erp_project": erp_project,
        "project_code": erp_project,
        "phase": f"PH{i % 3 + 1}",
        "cost_element": f"{erp_project}.{i % 4 + 1:02d}",
        "cost_element_name": f"Element {i % 4 + 1}",
        "posting_date": start + timedelta(days=i),
        "document_ref": f"DOC-{i:05d}",
        "description": f"Line {i}: site works",
        "party": ERP_PARTIES[i % 2],
        "erp_ref": f"PO-{i:05d}",
        "budget_version": "V1",
        "amount_project": amount,
        "project_currency": currency,
        "amount_txn": amount,
        "txn_currency": "USD" if i % 5 == 0 else currency,
    }
    return values.get(name)


def erp_rows(
    profile_key: str,
    n_rows: int = 12,
    *,
    seed: int = 11,
    erp_project: str = "P-1001",
    currency: str = "SAR",
    start: date = date(2025, 2, 3),
    negative_every: int = 7,
) -> list[ErpRow]:
    """``n_rows`` rows of the profile's columns (keyed by the profile's field names), one per
    day from ``start``. Amounts have cents and every ``negative_every``-th is negative. A
    ``mixed_lines`` profile cycles through every document type (credit memos are written with a
    positive total, as B1 exports them); its elements are ``project_code/phase``."""
    profile = _erp_profile(profile_key)
    rng = random.Random(seed)
    rows: list[ErpRow] = []
    for i in range(1, n_rows + 1):
        row: ErpRow = {}
        for name in profile.mappable():
            if name == "doc_type":
                if profile.record == "mixed_lines":
                    row[name] = ERP_DOC_TYPES[i % len(ERP_DOC_TYPES)]
                continue
            value = _erp_value(name, i, rng, erp_project, currency, start, negative_every)
            if value is not None:
                row[name] = value
        if row.get("doc_type") in ("supplier_credit", "customer_credit"):
            for name in ("amount_project", "amount_txn"):
                if isinstance(row.get(name), Decimal):
                    row[name] = abs(row[name])  # type: ignore[arg-type]
        rows.append(row)
    return rows


def _erp_amount(value: Decimal, decimal_sign: str) -> str:
    text = f"{abs(value):,.2f}"
    if decimal_sign == ",":  # SAP ALV: 1.234,56 with a trailing minus
        text = text.replace(",", "_").replace(".", ",").replace("_", ".")
        return text + ("-" if value < 0 else "")
    return ("-" if value < 0 else "") + text


def _erp_cell(profile: Profile, name: str, value: ErpValue | None) -> str:
    if value is None:
        return ""
    if isinstance(value, Decimal):
        return _erp_amount(value, profile.decimal)
    if isinstance(value, date):
        return value.strftime(profile.date_formats[0])
    if name in profile.value_maps:  # write the export's own code for a canonical value
        codes = [k for k, v in profile.value_maps[name].items() if v == value]
        return codes[0] if codes else value
    return value


def erp_export(
    profile_key: str,
    rows: Sequence[Mapping[str, ErpValue]],
    *,
    xlsx: bool,
    title_rows: int = 0,
    omit: Sequence[str] = (),
) -> bytes:
    """The rows as the profile's export: each column under the field's first header alias (a
    field whose first alias another field already took reads that column, so it gets none),
    amounts and dates in the profile's format, all cells as text. ``title_rows`` report-title
    lines come above the header, as an ALV export writes them. The fields in ``omit`` get no
    column (an export without line ids, say)."""
    profile = _erp_profile(profile_key)
    columns: list[tuple[str, str]] = []
    used: set[str] = set()
    for name, spec in profile.mappable().items():
        if spec.header[0] not in used and name not in omit:
            used.add(spec.header[0])
            columns.append((name, spec.header[0]))
    lines: list[list[str]] = [
        [profile.source_report] if t == 0 else [f"Page {t}"] for t in range(title_rows)
    ]
    lines.append([header for _, header in columns])
    for row in rows:
        lines.append([_erp_cell(profile, name, row.get(name)) for name, _ in columns])
    if xlsx:
        workbook = Workbook()
        sheet = workbook.active
        assert sheet is not None
        for line in lines:
            sheet.append(line)
        out = io.BytesIO()
        workbook.save(out)
        return out.getvalue()
    text = io.StringIO()
    csv.writer(text).writerows(lines)
    return text.getvalue().encode("utf-8")


# --- The whole synthetic project, with its truth table ------------------------------------
# One call builds every source file of the PMO evaluation set and what the product must make of
# them: the import counts of each file and the links a person would confirm. The links are
# planted by name (an element is called after an activity), never worked out with the product's
# own rules.

LinkKindName = Literal["activity_cost_element", "mail_unifier", "unifier_cost_element"]
LinkBasisName = Literal["code_match", "reference_match", "name_match", "ai"]
SourceName = Literal["p6_xer", "aconex", "unifier", "erp"]

MAIN_CASE = "main"  # a contractor project on SAP S/4HANA
DEVELOPER_CASE = "developer"  # a developer's (employer's) project on Oracle Fusion
B1_CASE = "b1"  # a contractor project on SAP Business One

# Elements of the SAP export (code, name): the first three carry the code of an activity, "1.3"
# is the WBS code of ten activities, the next two meet an activity only by name or by meaning,
# and the last meets nothing.
SAP_ELEMENTS = (
    ("A012", "Structural frame"),
    ("A025", "MEP rough-in"),
    ("A031", "Finishing works"),
    ("1.3", "Level three package"),
    ("EL-FOUND", "Foundation excavation"),
    ("EL-EARTH", "Earthworks excavation"),
    ("EL-DECOY", "Temporary site facilities"),
)
ACTIVITY_NAMES = {"A005": "Foundation excavation", "A010": "Excavation works"}
WBS_ELEMENT = "1.3"  # the WBS code of A021-A030
CHANGE_ORDER_COST_CODES = ("A012", "A025", "EL-DECOY")
CHANGE_ORDER_MAILS = ("PRJ-COR-0003", "PRJ-COR-0008", "PRJ-COR-0012")
DEVELOPER_ELEMENTS = (("A003", "Piling"), ("A004", "Capping beams"), ("T-9", "Site office"))
BP_TYPE = "Change Order"
MAIN_TRIGGERS = (
    PlantedTrigger("PRJ-COR-0003", "notice", "Notice of delay: late hand-over of the site"),
    PlantedTrigger("PRJ-COR-0008", "instruction", "Instruction to accelerate the slab works"),
    PlantedTrigger("PRJ-COR-0012", "rfi", "RFI on the conflict between drawings A-101 and S-204"),
    PlantedTrigger("PRJ-COR-0015", "notice", "Notice of claim: time and cost, see CO-003"),
)
B1_PERIOD = (date(2025, 2, 1), date(2025, 2, 28))


@dataclass(frozen=True)
class SynthCase:
    """One project of the set, as the tenant would set it up."""

    key: str
    name: str
    contract_role: Literal["contractor", "employer", "employer_agent"]
    erp_system: str
    currency: str = "SAR"
    own_organisation: str | None = None


@dataclass(frozen=True)
class SynthImport:
    """A file (or two) to import and the report the product must give for it."""

    label: str
    case: str
    source_kind: SourceName
    files: Mapping[str, Path]  # role -> path
    options: Mapping[str, str]
    expected_counts: Mapping[str, int]  # imported, updated, unchanged, skipped, unmapped
    expected_extra: Mapping[str, int]

    def expected_report(self) -> dict[str, dict[str, int]]:
        counts = dict.fromkeys(("imported", "updated", "unchanged", "skipped", "unmapped"), 0)
        return {"counts": counts | dict(self.expected_counts), "extra": dict(self.expected_extra)}


@dataclass(frozen=True)
class ExpectedLink:
    """A link a person would confirm. The ends are natural keys: an activity code, a mail number,
    a Unifier record number or a cost element code, in the order the kind joins them."""

    case: str
    kind: LinkKindName
    basis: LinkBasisName
    left: str
    right: str


@dataclass(frozen=True)
class SynthProject:
    seed: int
    cases: tuple[SynthCase, ...]
    imports: tuple[SynthImport, ...]  # in the order they run
    links: tuple[ExpectedLink, ...]
    updates: Mapping[str, int]  # case -> schedule updates expected
    delays: tuple[PlantedDelay, ...]
    triggers: tuple[PlantedTrigger, ...]


def _renamed(series: list[SynthUpdate]) -> list[SynthUpdate]:
    """The series with the planted activity names (the same in every update)."""
    out: list[SynthUpdate] = []
    for update in series:
        acts = [replace(a, name=ACTIVITY_NAMES.get(a.code, a.name)) for a in update.activities]
        out.append(replace(update, activities=acts))
    return out


def _xer_imports(
    case: str, series: Sequence[SynthUpdate], directory: Path, tag: str
) -> list[SynthImport]:
    imports = []
    for update in series:
        path = write_xer(directory / f"{tag}-update-{update.index + 1}.xer", update)
        imports.append(
            SynthImport(
                label=f"{tag} p6 update {update.index + 1}",
                case=case,
                source_kind="p6_xer",
                files={"primary": path},
                options={},
                expected_counts={"imported": len(update.activities)},
                expected_extra={
                    "relationships": sum(len(a.preds) for a in update.activities),
                    "wbs": len(update.wbs),
                    "assignments": len(update.assignments),
                },
            )
        )
    return imports


def _spread(rows: list[ErpRow], elements: Sequence[tuple[str, str]]) -> list[ErpRow]:
    """The rows spread over ``elements`` (code and name), one row after the other."""
    for i, row in enumerate(rows):
        row["cost_element"], row["cost_element_name"] = elements[i % len(elements)]
    return rows


def synthetic_project(seed: int, directory: Path) -> SynthProject:
    """Write the evaluation set into ``directory`` and return its truth table.

    - *main* (contractor, SAP S/4HANA): a 6-update P6 series of 40 activities with two planted
      delays (and the series' own critical-path switch), an Aconex register of 24 mails with a
      zip of their PDFs (four planted triggers, two of them notices), a Unifier export of three
      change orders, and a CJI3 export of 12 lines over seven WBS elements;
    - *developer* (the employer's side, contract role "employer", Oracle Fusion): a 2-update
      series of 12 activities and a Fusion actuals export, to show that imports and links do
      not depend on the contract role;
    - *b1* (contractor, SAP Business One): one project-lines export for a period.
    """
    delays = (
        PlantedDelay(2, chain_codes(40)[0][0], 4),
        PlantedDelay(4, chain_codes(40)[1][2], 3),
    )
    series = _renamed(p6_update_series(n_updates=6, n_activities=40, delays=delays, seed=seed))
    cases = (
        SynthCase(
            MAIN_CASE, "Main tower", "contractor", "sap_s4hana", own_organisation=MAIL_ORGS[0]
        ),
        SynthCase(DEVELOPER_CASE, "Employer villas", "employer", "oracle_fusion"),
        SynthCase(B1_CASE, "Warehouse fit-out", "contractor", "sap_b1"),
    )
    imports = _xer_imports(MAIN_CASE, series, directory, "main")

    mailset = aconex_mail_set(24, seed=seed + 10, triggers=MAIN_TRIGGERS)
    register = aconex_register(directory / "aconex-register.csv", mailset)
    zip_path = directory / "aconex-pdfs.zip"
    placed = aconex_zip(zip_path, mailset)
    imports.append(
        SynthImport(
            "aconex register and pdfs",
            MAIN_CASE,
            "aconex",
            {"primary": register, "attachments": zip_path},
            {},
            {"imported": len(mailset.mails)},
            {"attachments_linked": len(placed)},
        )
    )

    records = tuple(
        replace(r, aconex_mail_ref=mail, cost_code=code, references=())
        for r, mail, code in zip(
            unifier_records(3, prefix="CO", seed=seed + 4),
            CHANGE_ORDER_MAILS,
            CHANGE_ORDER_COST_CODES,
            strict=True,
        )
    )
    imports.append(
        SynthImport(
            "unifier change orders",
            MAIN_CASE,
            "unifier",
            {"primary": unifier_export(directory / "unifier-change-orders.csv", records)},
            {"bp_type": BP_TYPE, "bp_category": "change_order"},
            {"imported": len(records)},
            {},
        )
    )

    sap = _spread(erp_rows("sap_cji3_actuals", 12, seed=seed + 20), SAP_ELEMENTS)
    sap_path = directory / "sap-cji3.xlsx"
    sap_path.write_bytes(erp_export("sap_cji3_actuals", sap, xlsx=True, title_rows=3))
    imports.append(
        SynthImport(
            "sap cji3 actual cost",
            MAIN_CASE,
            "erp",
            {"primary": sap_path},
            {"profile_key": "sap_cji3_actuals"},
            {"imported": len(sap)},
            {},
        )
    )

    developer_series = _renamed(p6_update_series(n_updates=2, n_activities=12, seed=seed + 1))
    imports += _xer_imports(DEVELOPER_CASE, developer_series, directory, "developer")
    fusion = _spread(erp_rows("fusion_actuals", 6, seed=seed + 30), DEVELOPER_ELEMENTS)
    fusion_path = directory / "fusion-actuals.csv"
    fusion_path.write_bytes(erp_export("fusion_actuals", fusion, xlsx=False))
    imports.append(
        SynthImport(
            "fusion actual cost",
            DEVELOPER_CASE,
            "erp",
            {"primary": fusion_path},
            {"profile_key": "fusion_actuals"},
            {"imported": len(fusion)},
            {},
        )
    )

    b1 = erp_rows("b1_project_lines", 12, seed=seed + 40)
    b1_path = directory / "b1-lines.csv"
    b1_path.write_bytes(erp_export("b1_project_lines", b1, xlsx=False))
    imports.append(
        SynthImport(
            "b1 project lines",
            B1_CASE,
            "erp",
            {"primary": b1_path},
            {
                "profile_key": "b1_project_lines",
                "period_start": B1_PERIOD[0].isoformat(),
                "period_end": B1_PERIOD[1].isoformat(),
            },
            {"imported": len(b1)},
            {},
        )
    )

    coded = {code for code, _ in SAP_ELEMENTS}
    in_wbs = [a.code for a in series[-1].activities if a.wbs_code == WBS_ELEMENT]
    links = [
        ExpectedLink(MAIN_CASE, "activity_cost_element", "code_match", code, code)
        for code in ("A012", "A025", "A031")
    ]
    links += [
        ExpectedLink(MAIN_CASE, "activity_cost_element", "code_match", code, WBS_ELEMENT)
        for code in in_wbs
        if code not in coded  # an activity with an element of its own keeps only that link
    ]
    links += [
        ExpectedLink(MAIN_CASE, "activity_cost_element", "name_match", "A005", "EL-FOUND"),
        ExpectedLink(MAIN_CASE, "activity_cost_element", "ai", "A010", "EL-EARTH"),
    ]
    links += [
        ExpectedLink(MAIN_CASE, "mail_unifier", "reference_match", mail, record.record_number)
        for mail, record in zip(CHANGE_ORDER_MAILS, records, strict=True)
    ]
    links.append(
        ExpectedLink(MAIN_CASE, "mail_unifier", "reference_match", "PRJ-COR-0015", "CO-003")
    )
    links += [
        ExpectedLink(MAIN_CASE, "unifier_cost_element", "code_match", record.record_number, code)
        for record, code in zip(records, CHANGE_ORDER_COST_CODES, strict=True)
    ]
    links += [
        ExpectedLink(DEVELOPER_CASE, "activity_cost_element", "code_match", code, code)
        for code in ("A003", "A004")
    ]
    return SynthProject(
        seed=seed,
        cases=cases,
        imports=tuple(imports),
        links=tuple(links),
        updates={MAIN_CASE: len(series), DEVELOPER_CASE: len(developer_series)},
        delays=delays,
        triggers=MAIN_TRIGGERS,
    )
