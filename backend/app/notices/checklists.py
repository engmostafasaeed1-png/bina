"""Built-in notice checklists per contract form family (YAML files in ``checklists/``).

A checklist lists the notice duties a standard contract of that form contains, in our own
words. Extraction uses it only as a list of what to look for; afterwards the register shows the
checklist items no duty was found for, so a deleted or renumbered clause gets a human look.
Every checklist is unverified until the owner's contracts reviewer signs it off.
"""

from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any, Literal, cast, get_args

import yaml

from app.notices.calendar import MonthCalendar, Period, PeriodUnit
from app.notices.sides import OwedBy, PartyLabel, owed_by_for
from app.projects.models import ContractRole

DutyKind = Literal["notice_to_send", "claim", "reply_to_received"]
Family = Literal["fidic_1999", "fidic_2017", "saudi_public_works"]

CHECKLIST_DIR = Path(__file__).parent / "checklists"
# A typical period for a duty the form says to perform at once (no number of days).
IMMEDIATE_PERIOD = "immediately"
FAMILIES: tuple[Family, ...] = get_args(Family)

# Contract form -> checklist family. Form "other" has no checklist.
FORM_FAMILY: dict[str, Family] = {
    "fidic_1999_red": "fidic_1999",
    "fidic_1999_yellow": "fidic_1999",
    "fidic_1999_silver": "fidic_1999",
    "fidic_2017_red": "fidic_2017",
    "fidic_2017_yellow": "fidic_2017",
    "fidic_2017_silver": "fidic_2017",
    "saudi_public_works": "saudi_public_works",
}


@dataclass(frozen=True)
class ChecklistItem:
    key: str
    clause_ref: str
    title: str
    kind: DutyKind
    owed_by_party: PartyLabel  # who the clause says must act
    # "28 calendar_days", "24 hours", "1 months gregorian", or "immediately" (no number)
    typical_period: str | None
    follow_on: tuple[str, ...]
    note: str | None


@dataclass(frozen=True)
class Checklist:
    family: Family
    verified: bool
    verified_by: str | None
    items: tuple[ChecklistItem, ...]

    def item(self, key: str) -> ChecklistItem | None:
        return next((i for i in self.items if i.key == key), None)


def parse_typical_period(value: str) -> Period:
    """``"<n> <unit>"`` or ``"<n> months <calendar>"`` as a validated ``Period``."""
    parts = value.split()
    if len(parts) not in (2, 3) or not parts[0].isdigit():
        raise ValueError(f"Typical period must be '<n> <unit> [calendar]', got {value!r}")
    unit = cast(PeriodUnit, parts[1])
    calendar = cast(MonthCalendar, parts[2]) if len(parts) == 3 else None
    return Period(int(parts[0]), unit, calendar)


def _item(raw: dict[str, Any]) -> ChecklistItem:
    kind = raw["kind"]
    if kind not in get_args(DutyKind):
        raise ValueError(f"Checklist item {raw['key']!r} has unknown kind {kind!r}")
    party = raw.get("owed_by_party")
    if party not in get_args(PartyLabel):
        raise ValueError(f"Checklist item {raw['key']!r} has no valid owed_by_party: {party!r}")
    period = raw.get("typical_period")
    if period is not None and period != IMMEDIATE_PERIOD:
        parse_typical_period(period)
    return ChecklistItem(
        key=str(raw["key"]),
        clause_ref=str(raw["clause_ref"]),
        title=str(raw["title"]),
        kind=kind,
        owed_by_party=cast(PartyLabel, party),
        typical_period=period,
        follow_on=tuple(raw.get("follow_on") or ()),
        note=raw.get("note"),
    )


@cache
def load_checklist(family: Family) -> Checklist:
    raw = yaml.safe_load((CHECKLIST_DIR / f"{family}.yaml").read_text(encoding="utf-8"))
    items = tuple(_item(entry) for entry in raw["items"])
    keys = [item.key for item in items]
    if len(keys) != len(set(keys)):
        raise ValueError(f"Checklist {family} repeats a key")
    for item in items:
        unknown = set(item.follow_on) - set(keys)
        if unknown:
            raise ValueError(f"Checklist {family} item {item.key} follows unknown {unknown}")
    return Checklist(
        family=family,
        verified=raw["verified"] is True,
        verified_by=raw.get("verified_by"),
        items=items,
    )


def checklist_for_form(form: str) -> Checklist | None:
    family = FORM_FAMILY.get(form)
    return None if family is None else load_checklist(family)


def item_owed_by(item: ChecklistItem, role: ContractRole) -> OwedBy:
    """Whose the item's duty is for a project of ``role``."""
    return owed_by_for(role, item.owed_by_party)


def checklist_owed_by(form: str, role: ContractRole) -> dict[str, OwedBy]:
    """Each checklist item's ``owed_by`` (by key) for ``role``; empty when the form has none."""
    checklist = checklist_for_form(form)
    if checklist is None:
        return {}
    return {item.key: item_owed_by(item, role) for item in checklist.items}
