"""Synthetic P6 update series with planted delays, written as ``.xer`` files.

Test data only. The generator runs a small forward and backward pass over the activity network so
the floats, dates and critical flags it writes are consistent with each other, the way P6 would
store them. The product never does this: the reader takes what P6 stored. No product imports
except ``app.pmo.sources.types``.
"""

import random
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Literal, NamedTuple

from app.pmo.sources.types import CriticalRule

HOURS_PER_DAY = 8
UPDATE_INTERVAL_DAYS = 28
PROJECT_START = datetime(2025, 1, 5, 8, 0)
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


def _network(n_activities: int, seed: int) -> list[SynthActivity]:
    if n_activities < 3:
        raise ValueError("a synthetic schedule needs at least 3 activities")
    rng = random.Random(seed)
    last = n_activities - 1
    preds: list[set[int]] = [set() for _ in range(n_activities)]
    for i in range(1, last):
        preds[i] = set(rng.sample(range(max(0, i - 8), i), k=min(i, rng.randint(1, 2))))
    has_successor = {p for ps in preds for p in ps}
    preds[last] = {i for i in range(last) if i not in has_successor}
    activities: list[SynthActivity] = []
    for i in range(n_activities):
        code = f"A{i + 1:03d}"
        activities.append(
            SynthActivity(
                code=code,
                name=MILESTONE_NAME if i == last else f"Activity {code}",
                wbs_code=f"1.{i // 10 + 1}",
                duration_days=0 if i == last else rng.randint(3, 20),
                preds=[f"A{p + 1:03d}" for p in sorted(preds[i])],
            )
        )
    return activities


class _Passes(NamedTuple):
    """Early and late days, total float and free float, per activity, in days."""

    es: list[int]
    ef: list[int]
    ls: list[int]
    lf: list[int]
    total: list[int]
    free: list[int]


def _passes(activities: Sequence[SynthActivity], durations: Sequence[int]) -> _Passes:
    """A forward and a backward pass (every predecessor has a lower index than its successor)."""
    index = {a.code: i for i, a in enumerate(activities)}
    n = len(activities)
    es, ef = [0] * n, [0] * n
    successors: list[list[int]] = [[] for _ in range(n)]
    for i, act in enumerate(activities):
        for p in act.preds:
            successors[index[p]].append(i)
        es[i] = max((ef[index[p]] for p in act.preds), default=0)
        ef[i] = es[i] + durations[i]
    finish = max(ef)
    ls, lf = [0] * n, [0] * n
    for i in reversed(range(n)):
        lf[i] = min((ls[s] for s in successors[i]), default=finish)
        ls[i] = lf[i] - durations[i]
    total = [ls[i] - es[i] for i in range(n)]
    free = [min((es[s] for s in successors[i]), default=finish) - ef[i] for i in range(n)]
    return _Passes(es, ef, ls, lf, total, free)


def _at(day: int) -> datetime:
    return PROJECT_START + timedelta(days=day)


def _hours(days: int) -> Decimal:
    return Decimal(days * HOURS_PER_DAY)


def p6_update_series(
    n_updates: int = 6,
    n_activities: int = 40,
    delays: Sequence[PlantedDelay] = (),
    seed: int = 1,
) -> list[SynthUpdate]:
    """``n_updates`` P6 updates, each 28 days after the one before.

    Delays are cumulative from their update on, and may only hit an activity that was not yet
    complete in the update before. The target dates (the baseline) never move.
    """
    base = _network(n_activities, seed)
    codes = [a.code for a in base]
    for delay in delays:
        if delay.activity_code not in codes:
            raise ValueError(f"unknown activity {delay.activity_code}")
        if not 0 <= delay.update_index < n_updates:
            raise ValueError(f"update {delay.update_index} is not in the series")
    base_days = [a.duration_days for a in base]
    baseline = _passes(base, base_days)
    wbs_codes = sorted({a.wbs_code for a in base})
    wbs = [("PRJ-SYN", "Synthetic project")] + [(c, f"Package {c}") for c in wbs_codes]

    series: list[SynthUpdate] = []
    completed_before: set[str] = set()
    for k in range(n_updates):
        durations = list(base_days)
        for delay in delays:
            if delay.update_index <= k:
                durations[codes.index(delay.activity_code)] += delay.days
            if delay.update_index == k and delay.activity_code in completed_before:
                raise ValueError(
                    f"{delay.activity_code} was already complete in update {k - 1}: "
                    "a delay cannot be planted on it"
                )
        es, ef, ls, lf, total, free = _passes(base, durations)
        data_day = UPDATE_INTERVAL_DAYS * (k + 1)
        finish_day = max(ef)
        activities: list[SynthActivity] = []
        schedule: dict[str, SynthSchedule] = {}
        completed_before = set()
        for i, act in enumerate(base):
            if ef[i] <= data_day:
                status: Status = "complete"
                percent, remaining_days = 100, 0
            elif es[i] < data_day:
                status = "in_progress"
                percent = min(99, max(1, round(100 * (data_day - es[i]) / durations[i])))
                remaining_days = ef[i] - data_day
            else:
                status, percent, remaining_days = "not_started", 0, durations[i]
            if status == "complete":
                completed_before.add(act.code)
            critical = status != "complete" and total[i] <= 0
            activities.append(
                SynthActivity(
                    code=act.code,
                    name=act.name,
                    wbs_code=act.wbs_code,
                    duration_days=durations[i],
                    preds=list(act.preds),
                    percent=percent,
                )
            )
            schedule[act.code] = SynthSchedule(
                early_start=_at(es[i]),
                early_finish=_at(ef[i]),
                late_start=_at(ls[i]),
                late_finish=_at(lf[i]),
                target_start=_at(baseline.es[i]),
                target_finish=_at(baseline.ef[i]),
                total_float_hours=None if status == "complete" else _hours(total[i]),
                free_float_hours=None if status == "complete" else _hours(free[i]),
                actual_start=None if status == "not_started" else _at(es[i]),
                actual_finish=_at(ef[i]) if status == "complete" else None,
                original_hours=_hours(base_days[i]),
                remaining_hours=_hours(remaining_days),
                status=status,
                critical=critical,
                driving=critical,
            )
        data_date = _at(data_day)
        series.append(
            SynthUpdate(
                index=k,
                project_code="PRJ-SYN",
                project_name="Synthetic project",
                data_date=data_date,
                next_data_date=data_date + timedelta(days=UPDATE_INTERVAL_DAYS),
                finish=_at(finish_day),
                critical_rule="total_float",
                critical_float_hours=Decimal(0),
                activities=activities,
                schedule=schedule,
                wbs=wbs,
                assignments=_assignments(activities),
            )
        )
    return series


def _assignments(activities: Sequence[SynthActivity]) -> list[SynthAssignment]:
    out: list[SynthAssignment] = []
    for i, act in enumerate(activities):
        if act.duration_days == 0:
            continue
        slot = i % len(RESOURCES)
        qty = _hours(act.duration_days)
        target = qty * RATES[slot]
        actual = (target * act.percent / 100).quantize(Decimal("0.01"))
        out.append(
            SynthAssignment(act.code, RESOURCES[slot][0], qty, target, actual, target - actual)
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
    percent: int,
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
        str(percent),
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
) -> Path:
    """Write ``update`` as an XER. ``extra_projects`` adds that many small other projects (codes
    ``PRJ-X1``..) that reuse the activity codes ``A001``..; ``arabic_names`` writes Arabic names."""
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
                percent=a.percent,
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
                        percent=0,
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
        early_start=_at(10), early_finish=_at(20), late_start=_at(11), late_finish=_at(21),
        target_start=_at(10), target_finish=_at(20), total_float_hours=Decimal(8),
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
            percent=0,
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
