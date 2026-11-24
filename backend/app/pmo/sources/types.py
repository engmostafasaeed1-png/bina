"""The typed items a P6 reader yields. This is the seam live connectors implement later.

Dates are naive ``datetime`` exactly as P6 wrote them (project-local time, never converted).
Floats, criticality and the driving flag are the values P6 stored: Bina does not calculate them.
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Literal

CriticalRule = Literal["total_float", "longest_path"]
ActivityStatus = Literal["not_started", "in_progress", "complete"]
RelationshipType = Literal["FS", "SS", "FF", "SF"]
PercentType = Literal["duration", "units", "physical"]


@dataclass(frozen=True, slots=True)
class P6Project:
    source_id: str
    code: str
    name: str
    data_date: datetime | None
    next_data_date: datetime | None
    scheduled_finish: datetime | None
    critical_rule: CriticalRule
    critical_float_hours: Decimal


@dataclass(frozen=True, slots=True)
class P6Calendar:
    source_id: str
    name: str
    hours_per_day: Decimal | None


@dataclass(frozen=True, slots=True)
class P6Wbs:
    source_id: str
    parent_source_id: str | None
    code: str
    name: str


@dataclass(frozen=True, slots=True)
class P6Activity:
    source_id: str
    code: str
    name: str
    wbs_source_id: str | None
    calendar_source_id: str | None
    activity_type: str | None
    status: ActivityStatus
    total_float_hours: Decimal | None
    free_float_hours: Decimal | None
    is_critical: bool
    driving_path: bool | None
    original_duration_hours: Decimal | None
    remaining_duration_hours: Decimal | None
    percent_complete: Decimal | None
    # Which of P6's percent-complete types ``percent_complete`` follows (None: not stated).
    percent_type: PercentType | None
    early_start: datetime | None
    early_finish: datetime | None
    late_start: datetime | None
    late_finish: datetime | None
    actual_start: datetime | None
    actual_finish: datetime | None
    target_start: datetime | None
    target_finish: datetime | None


@dataclass(frozen=True, slots=True)
class P6Relationship:
    source_id: str | None
    pred_source_id: str
    succ_source_id: str
    rel_type: RelationshipType
    lag_hours: Decimal
    driving: bool | None


@dataclass(frozen=True, slots=True)
class P6Assignment:
    activity_source_id: str
    resource_code: str | None
    resource_name: str | None
    target_qty: Decimal | None
    target_cost: Decimal | None
    actual_cost: Decimal | None
    remaining_cost: Decimal | None


P6Item = P6Project | P6Calendar | P6Wbs | P6Activity | P6Relationship | P6Assignment
