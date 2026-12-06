"""The demo company's data pack: every source file the demo seed imports, and its ground truth.

``build_demo_pack(today, seed)`` makes the files of two projects, with every date relative to
``today`` (the seed day), so the demo never looks stale:

- *contractor* ("Package C2 — Marine Works & Villas", contract role contractor): its contract
  (Particular and General Conditions), six monthly P6 updates whose last data date is a week
  before ``today`` (a planted slip and a critical-path switch), an Aconex register of 300
  mails in 60 threads (15 awaiting our reply, 5 of them overdue) with a zip of their PDFs, 40
  Unifier change orders, Oracle Fusion budget, commitment and actual exports, and four letters
  to file;
- *developer* ("Al-Rimal Residences — Phase 1", contract role employer; the same demo company,
  whose other side is "Najd Build Co."): its contract, six P6 updates of its own (a series
  distinct from the contractor's) and two Contractor's Notices of Claim to file, each claiming
  days and naming activities of that schedule: NBC-0112 late and NBC-0127 in time.

``truth`` is what the scripted demo backend (``app.demo.scripted``) answers from: the register
duties of each contract (with their owing party), the events of each letter by its mail number,
and the activity and cost element pairs the link matching proposes. It depends only on
``today`` and ``seed`` (``build_demo_truth``), so the worker rebuilds it from
``platform_settings.demo_seed_day`` and ``demo_seed`` instead of reading a file (ruling F6).

The contract PDFs are committed under ``app/demo/data`` (the runtime image has no PDF
library); rebuild them from the notices eval cases with

    uv run python -m evals.notices.build_pdfs --demo --out app/demo/data

Letter PDFs are made here with ``wrapped_pdf_bytes``, which needs no dependency.
"""

import csv
import io
import random
import struct
import tempfile
import zlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Literal

from openpyxl import Workbook

from app.demo.synth import (
    HOURS_PER_DAY,
    PlantedDelay,
    SynthMail,
    SynthMailSet,
    SynthRecord,
    SynthUpdate,
    aconex_register,
    aconex_zip,
    chain_codes,
    erp_export,
    erp_rows,
    p6_update_series,
    paged_pdf_bytes,
    unifier_export,
    unifier_records,
    wrapped_pdf_bytes,
    write_xer,
)

DEMO_SEED = 7
DATA_DIR = Path(__file__).resolve().parent / "data"

ProjectKey = Literal["contractor", "developer"]
CONTRACTOR: ProjectKey = "contractor"
DEVELOPER: ProjectKey = "developer"

OWN_ORGANISATION = "Wadi Al-Noor Contracting"
ENGINEER = "Coastal Engineering Consultants"
EMPLOYER = "Red Sea Coast Developments"
SUPPLIER = "Desert Steel Trading"
DEVELOPER_CONTRACTOR = "Najd Build Co."
DEVELOPER_SCHEDULE_SEED_OFFSET = 11  # the developer's P6 series differs from the contractor's
# The demo's developer contract differs from the employer eval case in two planned ways (Plan
# 10): its Notice of Claim period is the 28 days of the General Conditions (the eval case's
# Particular Conditions say 14; the demo's PDF copy is rewritten to match), and it has the
# Engineer's 42-day determination (3.7.2), which a received Notice of Claim proposes.
DEVELOPER_PERIOD_OVERRIDES: Mapping[str, int] = {"20.2.1": 28}


@dataclass(frozen=True)
class DemoProject:
    key: ProjectKey
    name: str
    contract_role: Literal["contractor", "employer"]
    erp_system: str | None
    currency: str = "SAR"


PROJECTS: tuple[DemoProject, ...] = (
    DemoProject(CONTRACTOR, "Package C2 — Marine Works & Villas", "contractor", "oracle_fusion"),
    DemoProject(DEVELOPER, "Al-Rimal Residences — Phase 1", "employer", None),
)


# --- the contracts ------------------------------------------------------------------------


@dataclass(frozen=True)
class DemoContractDocument:
    """One contract PDF committed under ``app/demo/data``."""

    role: Literal["particular_conditions", "general_conditions"]
    title: str
    filename: str

    def pdf(self) -> bytes:
        return (DATA_DIR / self.filename).read_bytes()


CONTRACT_DOCUMENTS: Mapping[ProjectKey, tuple[DemoContractDocument, ...]] = {
    CONTRACTOR: (
        DemoContractDocument(
            "particular_conditions",
            "Particular Conditions - Package C2 Marine Works and Villas",
            "c2-particular-conditions.pdf",
        ),
        DemoContractDocument(
            "general_conditions", "General Conditions of Contract", "c2-general-conditions.pdf"
        ),
    ),
    DEVELOPER: (
        DemoContractDocument(
            "particular_conditions",
            "Particular Conditions - Al-Rimal Residences",
            "resort-particular-conditions.pdf",
        ),
        DemoContractDocument(
            "general_conditions",
            "General Conditions of Contract",
            "resort-general-conditions.pdf",
        ),
    ),
}
# Where the committed PDFs come from (``evals.notices.build_pdfs --demo``): the notices eval
# contract case of each project, with its names replaced by the demo's.
CONTRACT_SOURCES: Mapping[ProjectKey, str] = {
    CONTRACTOR: "synthetic-fidic2017",
    DEVELOPER: "synthetic-fidic2017-employer",
}
CONTRACT_RENAMES: Mapping[ProjectKey, tuple[tuple[str, str], ...]] = {
    CONTRACTOR: (
        ("Riyadh Clinic Extension", "Package C2 - Marine Works and Villas"),
        ("Northgate Health Holding", EMPLOYER),
        ("Sandline Building Contracting", OWN_ORGANISATION),
    ),
    DEVELOPER: (
        ("Jeddah Office Tower", "Al-Rimal Residences"),
        ("Northgate Health Holding", "Al-Rimal Residences Company"),
        # The Notice of Claim period of the demo's Particular Conditions is the contract's 28
        # days (the demo's late notice is 9 days late against it).
        (
            "within 14 days after it became aware",
            f"within {DEVELOPER_PERIOD_OVERRIDES['20.2.1']} days after it became aware",
        ),
        ("Sandline Building Contracting", DEVELOPER_CONTRACTOR),
    ),
}


# --- the truth ----------------------------------------------------------------------------


@dataclass(frozen=True)
class DemoDuty:
    """A register duty as the scripted reading writes it (one record)."""

    clause_ref: str
    title: str
    kind: str
    trigger: str
    period_value: int | None
    period_unit: str | None
    month_calendar: str | None
    owing_party: str  # "either" on the employer's side is split into ours and theirs
    follow_on: str = ""


@dataclass(frozen=True)
class DemoEvent:
    """An event the scripted reading finds in a letter."""

    kind: str
    duty_clause_ref: str
    side: Literal["ours", "theirs"]
    what: str
    event_date: date
    # The day the letter says its writer became aware (a Notice of Claim): the start the seed
    # enters when it confirms the event, so the notice is late or in time as planted.
    aware_on: date | None = None
    # What a contractor's claim letter claims (Plan 10): the extension in days and the
    # activities it names; the scripted reading returns them as the letter's fields.
    claimed_days: int | None = None
    activity_codes: tuple[str, ...] = ()


@dataclass(frozen=True)
class DemoCitedFinding:
    """A finding the scripted tender check or bid analysis returns, citing one page of a demo
    document (by its title, since the document ids do not exist when the pack is built)."""

    kind: str
    severity: str
    title: str
    detail: str
    document_title: str
    page: int
    quote: str  # words on that page of the document


@dataclass(frozen=True)
class DemoExposure:
    """A planted exposure: a contract clause that puts a risk on the contractor, and the words
    of a bid letter that push it back to the employer (each with its page)."""

    title: str
    detail: str
    clause: str
    exclusion: str
    contract_title: str
    contract_page: int
    contract_quote: str
    letter_page: int
    letter_quote: str


@dataclass(frozen=True)
class DemoTenderTruth:
    """What the scripted backend answers for the demo tender: the check's findings on the
    tender documents, each covering letter's findings by the letter's title (none for a clean
    letter), and the library matches proposed with one bid's analysis."""

    check: tuple[DemoCitedFinding, ...]
    letters: Mapping[str, tuple[DemoCitedFinding, ...]]
    # The library matches the analysis of a letter's bid proposes: (BOQ item ref, the library
    # entry's description), by the letter's title.
    matches: Mapping[str, tuple[tuple[str, str], ...]]
    # The exposure the risk check of a letter's bid finds, by the letter's title.
    exposures: Mapping[str, DemoExposure] = field(default_factory=dict)


@dataclass(frozen=True)
class DemoTruth:
    duties: Mapping[ProjectKey, tuple[DemoDuty, ...]]
    letter_events: Mapping[str, tuple[DemoEvent, ...]]  # mail number -> events
    link_pairs: tuple[tuple[str, str], ...]  # (activity code, cost element code)
    # The schedule's story, as (activity code, name): the critical chain the planted delay
    # slips, and the near-critical branch the critical path moves to (``p6_update_series``).
    slipped_chain: tuple[tuple[str, str], ...] = ()
    critical_branch: tuple[tuple[str, str], ...] = ()
    tender: DemoTenderTruth | None = None


_AWARE = "the Contractor became aware, or should have become aware, of the event"
_CLAIMING = "the claiming Party became aware, or should have become aware, of the event"

# The contractor case's expected duties (evals/notices/cases/synthetic_contract_fidic2017.yaml).
CONTRACTOR_DUTIES: tuple[DemoDuty, ...] = (
    DemoDuty(
        "20.2.1", "Notice of Claim", "notice_to_send", _AWARE, 14, "calendar_days", None,
        "contractor", follow_on="20.2.4",
    ),
    DemoDuty(
        "20.2.2", "Engineer's initial response", "reply_to_received",
        "the Engineer receives a Notice of Claim", 14, "calendar_days", None, "engineer",
    ),
    DemoDuty(
        "20.2.4", "Fully detailed Claim", "claim", _AWARE, 84, "calendar_days", None,
        "contractor",
    ),
    DemoDuty(
        "20.2.6", "Interim updates of a claim of continuing effect", "claim",
        "the previous submission of the claim", 1, "months", "hijri", "contractor",
    ),
    DemoDuty(
        "20.2.6", "Final claim of a claim of continuing effect", "claim",
        "the end of the effects of the event", 28, "calendar_days", None, "contractor",
    ),
    DemoDuty(
        "3.7.5", "Notice of dissatisfaction with a determination", "notice_to_send",
        "the Contractor receives the Engineer's determination", 28, "calendar_days", None,
        "contractor",
    ),
    DemoDuty(
        "21.4.1", "Reference of a dispute to the DAAB", "notice_to_send",
        "the notice of dissatisfaction is given", 42, "calendar_days", None, "contractor",
    ),
    DemoDuty(
        "16.1", "Notice of suspension by the Contractor", "notice_to_send",
        "the Employer fails to pay a certified amount", 21, "calendar_days", None, "contractor",
    ),
    DemoDuty(
        "4.12.1", "Unforeseeable physical conditions", "notice_to_send",
        "the Contractor encounters unforeseeable physical conditions", None, None, None,
        "contractor",
    ),
    DemoDuty(
        "8.4", "Advance warning", "notice_to_send",
        "a known or probable future event that may affect the work", None, None, None,
        "contractor",
    ),
    DemoDuty(
        "4.25", "Authority permits", "notice_to_send",
        "the Contractor receives an authority's decision refusing or withdrawing a permit", 7,
        "working_days", None, "contractor",
    ),
    DemoDuty(
        "7.5", "Reply to a notice rejecting work", "reply_to_received",
        "the Contractor receives the Engineer's notice rejecting Plant, Materials or work", 7,
        "calendar_days", None, "contractor",
    ),
    DemoDuty(
        "15.1", "Reply to a Notice to Correct", "reply_to_received",
        "the Contractor receives the Employer's Notice to Correct", 14, "calendar_days", None,
        "contractor",
    ),
)  # fmt: skip

# (the second planned difference, DEVELOPER_EXTRA_DUTIES, is below with the duties)
DEVELOPER_EXTRA_DUTIES: tuple[DemoDuty, ...] = (
    DemoDuty(
        "3.7.2", "Engineer's determination of a matter or claim", "reply_to_received",
        "the Engineer receives the claim or the matter to be determined", 42, "calendar_days",
        None, "engineer", follow_on="3.7.5",
    ),
)  # fmt: skip

# The employer case's expected duties (synthetic_contract_fidic2017_employer.yaml), read for
# the developer: a notice or claim both Parties give is one record owed by "either" party.
DEVELOPER_DUTIES: tuple[DemoDuty, ...] = (
    DemoDuty(
        "20.2.1", "Notice of Claim", "notice_to_send", _CLAIMING,
        DEVELOPER_PERIOD_OVERRIDES["20.2.1"], "calendar_days", None, "either",
        follow_on="20.2.4, 3.7.2",
    ),
    DemoDuty(
        "20.2.2", "Engineer's initial response", "reply_to_received",
        "the Engineer receives a Notice of Claim", 14, "calendar_days", None, "engineer",
    ),
    DemoDuty(
        "20.2.4", "Fully detailed Claim", "claim", _CLAIMING, 84, "calendar_days", None, "either",
    ),
    DemoDuty(
        "3.7.5", "Notice of dissatisfaction with a determination", "notice_to_send",
        "a Party receives the Engineer's determination", 28, "calendar_days", None, "either",
    ),
    DemoDuty(
        "4.12.1", "Unforeseeable physical conditions", "notice_to_send",
        "the Contractor encounters unforeseeable physical conditions", None, None, None,
        "contractor",
    ),
    DemoDuty(
        "14.6", "Engineer issues the Interim Payment Certificate", "reply_to_received",
        "the Engineer receives the Contractor's Statement", 28, "calendar_days", None,
        "engineer",
    ),
    DemoDuty(
        "14.7", "Employer pays the interim amount", "reply_to_received",
        "the Engineer receives the Contractor's Statement", 56, "calendar_days", None,
        "employer",
    ),
    DemoDuty(
        "15.1", "Reply to a Notice to Correct", "reply_to_received",
        "the Contractor receives the Employer's Notice to Correct", 14, "calendar_days", None,
        "contractor",
    ),
    DemoDuty(
        "16.1", "Notice of suspension by the Contractor", "notice_to_send",
        "the Employer fails to pay a certified amount", 21, "calendar_days", None, "contractor",
    ),
    *DEVELOPER_EXTRA_DUTIES,
)  # fmt: skip


@dataclass(frozen=True)
class _PlannedLetter:
    project: ProjectKey
    mail_number: str
    mail_type: str
    sender: str
    subject: str
    age_days: int  # the letter is dated this many days before the seed day
    events: tuple[tuple[str, str, Literal["ours", "theirs"], str], ...]  # kind, clause, side, what
    aware_days_before: int | None = None  # a Notice of Claim: awareness before the letter date
    # A claim letter (Plan 10): the days it claims and the activities it names, as roles that
    # ``claim_codes`` resolves against the developer's schedule: "critical" and "critical_last"
    # are critical-path activities of the newest update, "float" one with at least
    # ``FLOAT_DAYS`` of float in the update before awareness.
    claimed_days: int | None = None
    code_roles: tuple[str, ...] = ()


# Days of the Contractor's late Notice of Claim (NBC-0112): the letter says it became aware 37
# days before it wrote, the 28 days of 20.2.1 plus 9.
LATE_NOTICE_AWARE_DAYS = 37
LATE_NOTICE_DAYS_LATE = 9
# The Contractor's Notice of Claim in time (NBC-0127): aware 10 days before it wrote. It is 31
# days old, so the Engineer's 42 days to determine it (3.7.2, counted from its receipt) end 11
# days after the seed day.
IN_TIME_AWARE_DAYS = 10
IN_TIME_AGE_DAYS = 31
ENGINEER_DETERMINATION_DAYS = 42
DETERMINATION_DUE_IN_DAYS = ENGINEER_DETERMINATION_DAYS - IN_TIME_AGE_DAYS  # 11
FLOAT_DAYS = 20  # the float a "float" activity has in the update before awareness

# The contractor's letters are mails of the Aconex register (placed in the mail set under these
# numbers); the developer's come from its Contractor, outside the register.
_LETTERS: tuple[_PlannedLetter, ...] = (
    _PlannedLetter(
        CONTRACTOR, "C2-COR-0291", "Instruction", ENGINEER,
        "Engineer's Instruction EI-014: revised quay wall alignment", 6,
        (("trigger", "20.2.1", "ours",
          "Engineer's Instruction EI-014 changing the alignment of the quay wall"),),
    ),
    _PlannedLetter(
        CONTRACTOR, "C2-COR-0295", "Letter", EMPLOYER,
        "Authority decision: marina dredging permit suspended", 3,
        (("trigger", "4.25", "ours",
          "The port authority suspended the marina dredging permit"),),
    ),
    _PlannedLetter(
        CONTRACTOR, "C2-COR-0297", "Notice", ENGINEER,
        "Notice rejecting the Villa block 3 slab concrete", 2,
        (("received_notice", "7.5", "ours",
          "The Engineer's notice rejecting the concrete of the Villa block 3 slab"),),
    ),
    _PlannedLetter(
        CONTRACTOR, "C2-COR-0270", "Letter", ENGINEER,
        "Engineer's determination of claim CL-02 (breakwater access)", 20,
        (("trigger", "3.7.5", "ours",
          "The Engineer's determination of claim CL-02 on access to the breakwater"),),
    ),
    _PlannedLetter(
        DEVELOPER, "NBC-0112", "Letter", DEVELOPER_CONTRACTOR,
        "Notice of Claim - late access to the Block A podium", 6,
        (
            ("other_side_notice", "20.2.1", "theirs",
             "Contractor's Notice of Claim NBC-0112 for late access to the Block A podium"),
            ("received_notice", "20.2.2", "ours",
             "Notice of Claim NBC-0112 received, which the Engineer may answer under 20.2.2"),
        ),
        aware_days_before=LATE_NOTICE_AWARE_DAYS,
        claimed_days=45,
        code_roles=("critical", "float"),
    ),
    _PlannedLetter(
        DEVELOPER, "NBC-0127", "Letter", DEVELOPER_CONTRACTOR,
        "Notice of Claim - revised facade design information", IN_TIME_AGE_DAYS,
        (
            ("other_side_notice", "20.2.1", "theirs",
             "Contractor's Notice of Claim NBC-0127 for the revised facade design information"),
        ),
        aware_days_before=IN_TIME_AWARE_DAYS,
        claimed_days=12,
        code_roles=("critical_last",),
    ),
)  # fmt: skip

# Activities and cost elements that share a word but neither a code nor a name close enough
# for the rules: the pairs the link matching (the model's step) proposes.
LINK_PAIRS: tuple[tuple[str, str], ...] = (
    ("A005", "MAR-PILE"),
    ("A010", "MAR-DRG"),
    ("A015", "VIL-FDN"),
    ("A018", "MAR-RCK"),
)


def claim_codes(planned: _PlannedLetter, today: date, seed: int = DEMO_SEED) -> tuple[str, ...]:
    """The activity codes a claim letter names (``code_roles``), picked from the developer's
    schedule so the schedule's own figures back them: a "critical" one is on the critical path
    with float <= 0 in the newest update (the first such code of the two chains), "critical_last"
    the last of them, and a "float" one has at least ``FLOAT_DAYS`` of float in the update
    before awareness (the first such open activity)."""
    if not planned.code_roles:
        return ()
    schedule = developer_schedule(today, seed)
    latest = schedule[-1]
    chains = [code for chain in chain_codes(ACTIVITIES) for code in chain]
    open_critical = [
        code
        for code, sched in latest.schedule.items()
        if sched.critical
        and sched.status != "complete"
        and sched.original_hours > 0
        and sched.total_float_hours is not None
        and sched.total_float_hours <= 0
    ]
    critical = [c for c in chains if c in open_critical] or sorted(open_critical)
    aware_on = today - timedelta(days=planned.age_days + (planned.aware_days_before or 0))
    earlier = [u for u in schedule if u.data_date is not None and u.data_date.date() <= aware_on]
    spare: list[str] = []
    if earlier:
        spare = sorted(
            code
            for code, sched in earlier[-1].schedule.items()
            if sched.status != "complete"
            and sched.original_hours > 0
            and sched.total_float_hours is not None
            and sched.total_float_hours >= FLOAT_DAYS * HOURS_PER_DAY
        )
    pools = {"critical": critical[:1], "critical_last": critical[-1:], "float": spare[:1]}
    codes = []
    for role in planned.code_roles:
        if not pools[role]:
            raise ValueError(
                f"the developer schedule has no {role!r} activity for {planned.mail_number}"
            )
        codes.append(pools[role][0])
    return tuple(codes)


def build_demo_truth(today: date, seed: int = DEMO_SEED) -> DemoTruth:
    """The pack's ground truth (``seed`` is accepted for symmetry: the truth does not depend on
    it, only the files' incidental values do)."""
    events: dict[str, tuple[DemoEvent, ...]] = {}
    for letter in _LETTERS:
        on = today - timedelta(days=letter.age_days)
        aware = (
            None
            if letter.aware_days_before is None
            else on - timedelta(days=letter.aware_days_before)
        )
        codes = claim_codes(letter, today, seed)
        events[letter.mail_number] = tuple(
            DemoEvent(
                kind, clause, side, what, on,
                aware if kind == "other_side_notice" else None,
                letter.claimed_days if kind == "other_side_notice" else None,
                codes if kind == "other_side_notice" else (),
            )
            for kind, clause, side, what in letter.events
        )  # fmt: skip
    chain, branch = chain_codes(ACTIVITIES)
    names = _activity_names()
    return DemoTruth(
        duties={CONTRACTOR: CONTRACTOR_DUTIES, DEVELOPER: DEVELOPER_DUTIES},
        letter_events=events,
        link_pairs=LINK_PAIRS,
        slipped_chain=tuple((code, names[code]) for code in chain),
        critical_branch=tuple((code, names[code]) for code in branch),
        tender=tender_truth(),
    )


EMPTY_TRUTH = DemoTruth(duties={}, letter_events={}, link_pairs=())


# --- the pack -----------------------------------------------------------------------------


@dataclass(frozen=True)
class DemoFile:
    filename: str
    data: bytes


@dataclass(frozen=True)
class DemoLetter:
    """A letter to file in notices: its title starts with its mail number (ruling F7)."""

    project: ProjectKey
    mail_number: str
    title: str
    letter_date: date
    pdf: bytes


@dataclass(frozen=True)
class DemoPack:
    today: date
    seed: int
    contracts: Mapping[ProjectKey, tuple[DemoContractDocument, ...]]
    schedule: tuple[SynthUpdate, ...]  # the P6 updates, oldest first
    p6_updates: tuple[DemoFile, ...]  # their XER files
    mailset: SynthMailSet
    aconex_register: DemoFile  # CSV, profile aconex_mail_register
    aconex_zip: DemoFile  # the mails' PDFs
    records: tuple[SynthRecord, ...]
    unifier: DemoFile  # CSV, profile unifier_bp
    fusion: Mapping[str, DemoFile]  # profile key -> CSV export
    letters: tuple[DemoLetter, ...]
    truth: DemoTruth
    tender: "DemoTender"
    # The developer project's own six P6 updates (the first the baseline), and their XER files.
    developer_schedule: tuple[SynthUpdate, ...] = ()
    developer_p6_updates: tuple[DemoFile, ...] = ()
    escalation_values: Mapping[str, list["EscalationRow"]] = field(default_factory=dict)


ERP_PROJECT = "C2-1001"
BP_TYPE = "Change Order"
UPDATES = 6
ACTIVITIES = 40
MAILS = 300
THREADS = 60
AWAITING = 15
OVERDUE = 5
RECORDS = 40
FUSION_PROFILES = ("fusion_budgets", "fusion_commitments", "fusion_actuals")

# The Fusion tasks (cost elements): three carry an activity code, "1.3" is the WBS code of ten
# activities, four meet an activity only by meaning (LINK_PAIRS) and the last meets nothing.
COST_ELEMENTS = (
    ("A012", "Quay wall concrete"),
    ("A025", "Villa MEP rough-in"),
    ("A031", "Villa finishing works"),
    ("1.3", "Marina package"),
    ("MAR-PILE", "Marine piling works"),
    ("MAR-DRG", "Marine dredging works"),
    ("VIL-FDN", "Villa foundations concrete"),
    ("MAR-RCK", "Rock armour supply"),
    ("GEN-FAC", "Temporary site facilities"),
)
ACTIVITY_NAMES = (
    "Mobilisation", "Site survey and setting out", "Temporary jetty", "Site clearance",
    "Quay wall piling", "Haul road construction", "Batching plant set-up", "Survey of seabed",
    "Silt curtain installation", "Seabed dredging for the marina", "Reclamation fill",
    "Quay wall capping beam", "Ground improvement", "Utility diversions",
    "Villa block foundations", "Precast yard", "Revetment toe", "Breakwater rock armour placement",
    "Navigation aids", "Fender supply", "Marina pontoons", "Gangway installation",
    "Fuel berth", "Boat lift pit", "Marina services trench", "Lighting columns",
    "Paving to the promenade", "Landscaping of the promenade", "Security kiosk",
    "Marina office fit-out", "Villa superstructure", "Villa roofing", "Villa facades",
    "Villa internal walls", "Villa screeds", "Villa joinery", "Villa external works",
    "Testing and commissioning", "Snagging",
)  # fmt: skip
MAIL_TOPICS = (
    "Quay wall alignment", "Dredging programme", "Silt curtain monitoring", "Rock armour grading",
    "Villa block 3 slab", "Pontoon supplier approval", "Fender submittal", "Site access hours",
    "Haul road maintenance", "Concrete mix design", "Revetment survey", "Marina services route",
    "Villa facade samples", "Monthly progress report", "Health and safety audit",
    "Tower crane relocation", "Night works permit", "Utility diversion drawings",
    "Landscaping proposal", "Payment application",
)  # fmt: skip
_ROOT_TYPES = ("Letter", "Instruction", "RFI", "Submittal", "Transmittal", "Notice")
_COUNTERPARTIES = (ENGINEER, ENGINEER, EMPLOYER, SUPPLIER)


def series_start(today: date) -> date:
    """The first working day of the P6 series: its last data date is a week before ``today``
    (the Friday before when that is a weekend: data dates fall on working days)."""
    last = today - timedelta(days=7)
    while last.weekday() > 4:
        last -= timedelta(days=1)
    return last - timedelta(days=28 * UPDATES)


def _activity_names() -> dict[str, str]:
    """The demo's activity names by code (the completion milestone keeps its own)."""
    codes = (f"A{i + 1:03d}" for i in range(len(ACTIVITY_NAMES)))
    return dict(zip(codes, ACTIVITY_NAMES, strict=True))


# The developer's activities (39 and the completion milestone): a residential job, the last six
# being the two blocks' finishing chains (the critical chain and the near-critical branch).
DEVELOPER_ACTIVITY_NAMES = (
    "Mobilisation", "Site survey and setting out", "Temporary site offices", "Site clearance",
    "Bulk excavation", "Dewatering", "Piling rig set-up", "Pile caps", "Basement raft",
    "Basement walls", "Basement waterproofing", "Podium slab formwork", "Podium slab concrete",
    "Utility connections", "Block A foundations", "Precast yard", "Block B foundations",
    "Block A core walls", "Block A frame levels 1-5", "Block A frame levels 6-10",
    "Block B core walls", "Block B frame", "Roof slabs", "Facade brackets", "Podium curtain wall",
    "External blockwork", "Roof waterproofing", "MEP risers", "Internal partitions",
    "Mechanical plant room", "Electrical switchrooms", "Fire-fighting systems",
    "Landscaping and pool", "Block A facade installation", "Block A internal finishes",
    "Block A lift commissioning", "Block B facade installation", "Block B internal finishes",
    "Block B lift commissioning",
)  # fmt: skip


def _schedule(today: date, seed: int) -> list[SynthUpdate]:
    return _series(today, seed, ACTIVITY_NAMES, ("C2-MW", "Package C2 Marine Works and Villas"))


@lru_cache(maxsize=4)
def _developer_series(today: date, seed: int) -> tuple[SynthUpdate, ...]:
    return tuple(
        _series(
            today,
            seed + DEVELOPER_SCHEDULE_SEED_OFFSET,
            DEVELOPER_ACTIVITY_NAMES,
            ("AR-P1", "Al-Rimal Residences Phase 1"),
        )
    )


def developer_schedule(today: date, seed: int = DEMO_SEED) -> list[SynthUpdate]:
    """The developer project's six P6 updates: the same shape as the contractor's (data dates
    28 days apart, the last a week before ``today``) from a seed of its own."""
    return list(_developer_series(today, seed))


def _series(
    today: date, seed: int, activity_names: tuple[str, ...], root: tuple[str, str]
) -> list[SynthUpdate]:
    # The planted slip: the first activity of the critical chain takes 4 days longer from the
    # third update on. The series' own switch (update 4: the branch's middle activity takes 5
    # days longer) and a later slip of the branch's last activity (update 5, 3 days) then make
    # the branch the longer path, so the critical path moves to it, as in the PMO eval set.
    main, branch = chain_codes(ACTIVITIES)
    delays = (PlantedDelay(2, main[0], 4), PlantedDelay(4, branch[2], 3))
    series = p6_update_series(
        n_updates=UPDATES,
        n_activities=ACTIVITIES,
        delays=delays,
        seed=seed,
        start=series_start(today),
    )
    codes = (f"A{i + 1:03d}" for i in range(len(activity_names)))
    names = dict(zip(codes, activity_names, strict=True))
    out = []
    for update in series:
        acts = [replace(a, name=names.get(a.code, a.name)) for a in update.activities]
        out.append(
            replace(
                update,
                project_code=root[0],
                project_name=root[1],
                activities=acts,
                wbs=[root, *update.wbs[1:]],
            )
        )
    return out


@dataclass
class _Draft:
    thread: int
    position: int
    incoming: bool
    sent_at: datetime
    due: date | None
    mail_type: str
    subject: str
    counterparty: str
    number: str = ""


def _thread_lengths(rng: random.Random, fixed: Mapping[int, int]) -> list[int]:
    """``THREADS`` lengths summing to ``MAILS``; the threads in ``fixed`` have those lengths."""
    free = [t for t in range(THREADS) if t not in fixed]
    lengths = [fixed.get(t, 0) for t in range(THREADS)]
    left = MAILS - sum(lengths)
    for n, t in enumerate(free):  # share the rest out as evenly as it goes
        lengths[t] = left // len(free) + (1 if n < left % len(free) else 0)
    for _ in range(40):  # vary the lengths, keeping the sum
        a, b = rng.sample(free, 2)
        if lengths[a] > 2 and lengths[b] < 9:
            lengths[a] -= 1
            lengths[b] += 1
    return lengths


def demo_mail_set(today: date, seed: int = DEMO_SEED) -> SynthMailSet:
    """``MAILS`` mails of the contractor project in ``THREADS`` threads, sent in the 200 days
    before ``today``. Each thread alternates between a counterparty and us, every reply naming
    the mail it answers. ``AWAITING`` threads end with a mail to us that asks for a reply by a
    date, unanswered: ``OVERDUE`` of them are past that date. Four one-mail threads are the
    letters of ``_LETTERS``; no other thread's last mail to us asks for a reply."""
    rng = random.Random(seed * 31 + 3)
    letters = [p for p in _LETTERS if p.project == CONTRACTOR]
    letter_threads = {t: p for t, p in zip(range(len(letters)), letters, strict=True)}
    awaiting = rng.sample(range(len(letters), THREADS), AWAITING)
    overdue = set(awaiting[:OVERDUE])
    lengths = _thread_lengths(rng, dict.fromkeys(letter_threads, 1))
    drafts: list[_Draft] = []
    for t in range(THREADS):
        planned = letter_threads.get(t)
        if planned is not None:
            on = today - timedelta(days=planned.age_days)
            drafts.append(
                _Draft(t, 0, True, datetime.combine(on, time(10, 15)), None,
                       planned.mail_type, planned.subject, planned.sender, planned.mail_number)
            )  # fmt: skip
            continue
        n = lengths[t]
        topic = f"{MAIL_TOPICS[t % len(MAIL_TOPICS)]} (thread {t + 1:02d})"
        counterparty = _COUNTERPARTIES[t % len(_COUNTERPARTIES)]
        root_type = _ROOT_TYPES[rng.randrange(len(_ROOT_TYPES))]
        if t in awaiting:
            last_incoming = True
            end_age = rng.randint(16, 24) if t in overdue else rng.randint(1, 10)
        else:
            last_incoming = rng.random() < 0.5
            end_age = rng.randint(1, 150)
        day = today - timedelta(days=end_age)
        stamps: list[date] = []
        for _ in range(n):
            stamps.append(day)
            day -= timedelta(days=rng.randint(1, 5))
        stamps.reverse()
        for j, on in enumerate(stamps):
            incoming = last_incoming == ((n - 1 - j) % 2 == 0)
            last = j == n - 1
            due: date | None = None
            if incoming and (t in awaiting if last else rng.random() < 0.4):
                due = on + timedelta(days=14)
            reply_type = "RFI Response" if root_type == "RFI" else "Letter"
            drafts.append(
                _Draft(
                    t, j, incoming,
                    datetime.combine(on, time(8)) + timedelta(minutes=rng.randrange(540)),
                    due, root_type if j == 0 else reply_type,
                    topic if j == 0 else f"Re: {topic}", counterparty,
                )
            )  # fmt: skip
    taken = {p.mail_number for p in letters}
    numbers = (f"C2-COR-{i:04d}" for i in range(1, MAILS + len(taken) + 1))
    free_numbers = (n for n in numbers if n not in taken)
    drafts.sort(key=lambda d: (d.sent_at, d.thread, d.position))
    for d in drafts:
        if not d.number:
            d.number = next(free_numbers)
    by_place = {(d.thread, d.position): d.number for d in drafts}
    mails = []
    for i, d in enumerate(drafts):
        attachments: tuple[str, ...] = ()
        if d.mail_type in ("Letter", "Instruction", "Notice", "Submittal") or i % 4 == 0:
            attachments = (f"{d.number}-main.pdf",)
        ours, theirs = OWN_ORGANISATION, d.counterparty
        mails.append(
            SynthMail(
                mail_number=d.number,
                mail_type=d.mail_type,
                subject=d.subject,
                from_user=f"{'cm' if not d.incoming else 'office'}{d.thread + 1}@"
                f"{'wadi-alnoor' if not d.incoming else 'partner'}.example",
                from_org=theirs if d.incoming else ours,
                to_users=(f"to{d.thread + 1}@example.test",),
                to_orgs=(ours,) if d.incoming else (theirs,),
                cc=(),
                sent_at=d.sent_at,
                response_required_by=d.due,
                in_reply_to=by_place.get((d.thread, d.position - 1)) if d.position else None,
                thread_ref=None,
                status="Open" if d.due is not None else "Closed",
                attachments=attachments,
            )
        )
    return SynthMailSet(OWN_ORGANISATION, tuple(mails), ())


def awaiting_reply(mailset: SynthMailSet) -> list[SynthMail]:
    """The mails to us that ask for a reply and have none: no mail names them in
    ``in_reply_to`` (every reply of the demo mail set names the mail it answers)."""
    own = mailset.own_organisation
    answered = {m.in_reply_to for m in mailset.mails if m.in_reply_to}
    return [
        m
        for m in mailset.mails
        if m.from_org != own
        and m.response_required_by is not None
        and m.mail_number not in answered
    ]


def _records(mailset: SynthMailSet, today: date, seed: int) -> tuple[SynthRecord, ...]:
    """``RECORDS`` change orders created in the 170 days before ``today``; every fourth names a
    mail to us (an instruction or a notice), every third a cost element."""
    asks = [
        m.mail_number
        for m in mailset.mails
        if m.from_org != OWN_ORGANISATION and m.mail_type in ("Instruction", "Notice")
    ]
    first = today - timedelta(days=170)
    out = []
    for i, record in enumerate(unifier_records(RECORDS, prefix="CO", seed=seed + 4), start=1):
        created = first + timedelta(days=4 * i)
        out.append(
            replace(
                record,
                title=f"CO {i}: {MAIL_TOPICS[i % len(MAIL_TOPICS)].lower()}",
                created_on=created,
                due_on=created + timedelta(days=30) if i % 2 else None,
                cost_code=COST_ELEMENTS[i % len(COST_ELEMENTS)][0] if i % 3 == 0 else "",
                aconex_mail_ref=asks[i % len(asks)] if i % 4 == 0 else None,
            )
        )
    return tuple(out)


# The demo's cost story: each element spends a little more than it has earned (a CPI of about
# 0.95), so the contractor project reads as a believable job running slightly over budget.
FUSION_TARGET_CPI = Decimal("0.95")
FUSION_CPI_SPREAD = 0.05  # each element's own CPI is drawn within this of the target
# The P6 cost loading prices hours at a few resource rates; the ERP budget of an element is
# that cost loading times this, so the budgets keep the schedule's proportions at package size.
BUDGET_PER_COST_LOADED = Decimal(75)
UNLINKED_BUDGET = Decimal("420000.00")  # GEN-FAC, which no activity links to
UNLINKED_SPENT = Decimal("0.4")  # the share of its budget it has spent
SAR_PER_USD = Decimal("3.75")
_CENT = Decimal("0.01")


def element_activities(schedule: list[SynthUpdate]) -> dict[str, tuple[str, ...]]:
    """The activities each cost element is linked to once the seed has confirmed every
    proposal: the rules' best tier (the activity's own code, else its WBS code), then the
    model's planted ``LINK_PAIRS``. An element in neither has none (GEN-FAC)."""
    by_element: dict[str, list[str]] = {code: [] for code, _ in COST_ELEMENTS}
    for activity in schedule[-1].activities:
        if activity.code in by_element:
            by_element[activity.code].append(activity.code)
        elif activity.wbs_code in by_element:
            by_element[activity.wbs_code].append(activity.code)
    for activity_code, element in LINK_PAIRS:
        by_element[element].append(activity_code)
    return {code: tuple(codes) for code, codes in by_element.items()}


@dataclass(frozen=True)
class FusionPlan:
    """What the Fusion exports add up to per cost element, in SAR."""

    budget: dict[str, Decimal]  # the BAC
    earned_share: dict[str, Decimal]  # 0-1, from the last update, weighted as earned value is
    actual: dict[str, Decimal]  # actual cost to date
    committed: dict[str, Decimal]  # open commitments, never more than budget - actual


def fusion_plan(schedule: list[SynthUpdate], seed: int) -> FusionPlan:
    """Budgets from the schedule's cost loading (the baseline target cost of the linked
    activities, scaled by ``BUDGET_PER_COST_LOADED``), actuals from each element's earned value
    at a CPI near ``FUSION_TARGET_CPI``, and commitments within what is left of each budget."""
    rng = random.Random(seed + 40)
    baseline, latest = schedule[0], schedule[-1]
    cost: dict[str, Decimal] = {}
    for assignment in baseline.assignments:
        cost[assignment.task_code] = cost.get(assignment.task_code, Decimal(0)) + (
            assignment.target_cost
        )
    weight = {code: s.original_hours for code, s in baseline.schedule.items()}
    percent = {a.code: Decimal(a.percent) for a in latest.activities}
    budget: dict[str, Decimal] = {}
    share: dict[str, Decimal] = {}
    actual: dict[str, Decimal] = {}
    committed: dict[str, Decimal] = {}
    for element, codes in element_activities(schedule).items():
        if codes:
            loaded = sum((cost.get(c, Decimal(0)) for c in codes), Decimal(0))
            budget[element] = (loaded * BUDGET_PER_COST_LOADED or UNLINKED_BUDGET).quantize(_CENT)
            weights = [weight.get(c, Decimal(0)) for c in codes]
            if sum(weights) == 0:  # equal weights, as earned value uses then
                weights = [Decimal(1)] * len(codes)
            earned = sum(
                (w * percent.get(c, Decimal(0)) / 100 for w, c in zip(weights, codes, strict=True)),
                Decimal(0),
            )
            share[element] = earned / sum(weights, Decimal(0))
            cpi = FUSION_TARGET_CPI + Decimal(
                str(round(rng.uniform(-FUSION_CPI_SPREAD, FUSION_CPI_SPREAD), 3))
            )
            actual[element] = (budget[element] * share[element] / cpi).quantize(_CENT)
        else:
            budget[element] = UNLINKED_BUDGET
            share[element] = Decimal(0)
            actual[element] = (UNLINKED_BUDGET * UNLINKED_SPENT).quantize(_CENT)
        left = budget[element] - actual[element]
        committed[element] = (
            (left * Decimal(str(round(rng.uniform(0.5, 0.9), 3)))).quantize(_CENT)
            if left > 0
            else Decimal(0)
        )
    return FusionPlan(budget, share, actual, committed)


def _split(total: Decimal, n_rows: int, reversals: set[int], rng: random.Random) -> list[Decimal]:
    """``total`` over ``n_rows`` rows with seeded weights. The rows in ``reversals`` are small
    negative postings (1-3 % of the total), which the other rows make up for."""
    if not reversals < set(range(n_rows)):
        reversals = set()  # at least one row stays positive
    out = {
        i: -(total * Decimal(str(round(rng.uniform(0.01, 0.03), 4)))).quantize(_CENT)
        for i in sorted(reversals)
    }
    positive = [i for i in range(n_rows) if i not in out]
    weights = [Decimal(str(round(rng.uniform(0.5, 1.5), 4))) for _ in positive]
    rest = total - sum(out.values(), Decimal(0))
    running = Decimal(0)
    for k, (i, w) in enumerate(zip(positive, weights, strict=True)):
        if k == len(positive) - 1:
            out[i] = rest - running  # the last row takes the rounding
        else:
            out[i] = (rest * w / sum(weights, Decimal(0))).quantize(_CENT)
            running += out[i]
    return [out[i] for i in range(n_rows)]


def _fusion(today: date, seed: int, schedule: list[SynthUpdate]) -> dict[str, bytes]:
    plan = fusion_plan(schedule, seed)
    totals = {
        "fusion_budgets": plan.budget,
        "fusion_commitments": plan.committed,
        "fusion_actuals": plan.actual,
    }
    names = dict(COST_ELEMENTS)
    rng = random.Random(seed + 50)
    first = today - timedelta(days=150)
    counts = {"fusion_budgets": len(COST_ELEMENTS), "fusion_commitments": 18, "fusion_actuals": 60}
    out: dict[str, bytes] = {}
    for n, key in enumerate(FUSION_PROFILES):
        rows = erp_rows(
            key,
            counts[key],
            seed=seed + 30 + n,
            erp_project=ERP_PROJECT,
            start=first,
            negative_every=0,
        )
        # The rows go round the elements that have an amount of this kind, in element order.
        elements = [code for code, _ in COST_ELEMENTS if totals[key][code] > 0]
        rows_of: dict[str, list[int]] = {code: [] for code in elements}
        for i in range(len(rows)):
            rows_of[elements[i % len(elements)]].append(i)
        for code, indexes in rows_of.items():
            reversals = (
                {k for k, i in enumerate(indexes) if (i + 1) % 11 == 0}
                if key == "fusion_actuals"
                else set()
            )
            amounts = _split(totals[key][code], len(indexes), reversals, rng)
            for i, amount in zip(indexes, amounts, strict=True):
                row = rows[i]
                row["cost_element"], row["cost_element_name"] = code, names[code]
                row["amount_project"] = amount
                if "amount_txn" in row:  # the same amount in SAR, at the peg in USD
                    row["amount_txn"] = (
                        amount
                        if row.get("txn_currency") == row.get("project_currency", "SAR")
                        else (amount / SAR_PER_USD).quantize(_CENT)
                    )
        for i, row in enumerate(rows):
            if "posting_date" in row:
                row["posting_date"] = first + timedelta(days=2 * i)
        out[key] = erp_export(key, rows, xlsx=False)
    return out


def letter_paragraphs(planned: _PlannedLetter, on: date, codes: tuple[str, ...] = ()) -> list[str]:
    """The letter's text, paragraph by paragraph (``wrapped_pdf_bytes`` keeps it on the page)."""
    to = OWN_ORGANISATION if planned.project == CONTRACTOR else "The Engineer"
    paragraphs = [
        f"Ref: {planned.mail_number}. Date: {on:%d %B %Y}.",
        f"From: {planned.sender}. To: {to}.",
        f"Subject: {planned.subject}.",
    ]
    paragraphs += [f"{what}." for _, _, _, what in planned.events]
    if planned.aware_days_before is not None:
        aware = on - timedelta(days=planned.aware_days_before)
        paragraphs.append(f"The Contractor became aware of the event on {aware:%d %B %Y}.")
    if planned.claimed_days is not None:
        named = f", affecting activities {', '.join(codes)}" if codes else ""
        paragraphs.append(
            f"The Contractor claims an extension of time of {planned.claimed_days} days{named}."
        )
    return paragraphs


def _letter_pdf(planned: _PlannedLetter, on: date, codes: tuple[str, ...] = ()) -> bytes:
    return wrapped_pdf_bytes(letter_paragraphs(planned, on, codes))


def _file(path: Path, write: Callable[[Path], object]) -> DemoFile:
    write(path)
    return DemoFile(path.name, path.read_bytes())


def build_demo_pack(today: date, seed: int = DEMO_SEED) -> DemoPack:
    """Every file of the demo company's two projects, dated relative to ``today``."""
    schedule = _schedule(today, seed)
    developer = developer_schedule(today, seed)
    mailset = demo_mail_set(today, seed)
    records = _records(mailset, today, seed)
    with tempfile.TemporaryDirectory(prefix="manara-demo-") as tmp:
        folder = Path(tmp)
        updates = []
        for update in schedule:
            path = write_xer(folder / f"c2-update-{update.index + 1}.xer", update)
            updates.append(DemoFile(path.name, path.read_bytes()))
        developer_updates = []
        for update in developer:
            path = write_xer(folder / f"al-rimal-update-{update.index + 1}.xer", update)
            developer_updates.append(DemoFile(path.name, path.read_bytes()))
        register = _file(folder / "c2-aconex-register.csv", lambda p: aconex_register(p, mailset))
        archive = _file(folder / "c2-aconex-pdfs.zip", lambda p: aconex_zip(p, mailset))
        unifier = _file(
            folder / "c2-unifier-change-orders.csv", lambda p: unifier_export(p, records)
        )
    fusion = {
        key: DemoFile(f"c2-{key}.csv", data) for key, data in _fusion(today, seed, schedule).items()
    }
    letters = []
    for planned in _LETTERS:
        on = today - timedelta(days=planned.age_days)
        letters.append(
            DemoLetter(
                planned.project,
                planned.mail_number,
                f"{planned.mail_number} {planned.subject}",
                on,
                _letter_pdf(planned, on, claim_codes(planned, today, seed)),
            )
        )
    return DemoPack(
        today=today,
        seed=seed,
        contracts=CONTRACT_DOCUMENTS,
        schedule=tuple(schedule),
        p6_updates=tuple(updates),
        mailset=mailset,
        aconex_register=register,
        aconex_zip=archive,
        records=records,
        unifier=unifier,
        fusion=fusion,
        letters=tuple(letters),
        truth=build_demo_truth(today, seed),
        tender=build_demo_tender(today),
        developer_schedule=tuple(developer),
        developer_p6_updates=tuple(developer_updates),
        escalation_values=escalation_values(today),
    )


# --- the demo escrow (the developer project) --------------------------------------------------
#
# The escrow account of "Al-Rimal Residences — Phase 1" (fictional licence and bank): five stages,
# the engineer's certificates for the first three, the first two stages drawn and paid, the third
# ready to draw. The stage thresholds follow the schedule's latest expected progress (known only
# once the P6 updates are imported), so ``escrow_plan`` makes them from that one figure; every
# date is a fixed number of days before the seed day.

ESCROW_LICENCE = "WAFI-DEMO-0417"
ESCROW_BANK = "Demo Bank"
ESCROW_LAST4 = "4417"
ESCROW_SELLABLE_VALUE = Decimal(180_000_000)
ESCROW_LICENCE_AGE_DAYS = 420
ESCROW_STAGES: tuple[tuple[str, Decimal], ...] = (  # name, cumulative share of collected
    ("Foundations and basement", Decimal(10)),
    ("Podium slab", Decimal(25)),
    ("Structure to roof", Decimal(45)),
    ("Envelope and facade", Decimal(70)),
    ("Finishes and handover", Decimal(100)),
)


@dataclass(frozen=True)
class EscrowPlan:
    thresholds: tuple[Decimal, ...]  # one per stage, rising
    certified: tuple[Decimal, ...]  # the certificates of stages 1 to 3, rising


@dataclass(frozen=True)
class EscrowDrawStory:
    """One paid draw: the stage's position, what was collected, and its days before ``today``."""

    stage: int
    collected: Decimal
    certificate_age: int
    created_age: int
    submitted_age: int
    approved_age: int
    paid_age: int


ESCROW_DRAWS: tuple[EscrowDrawStory, ...] = (
    EscrowDrawStory(1, Decimal(12_000_000), 150, 145, 143, 135, 128),
    EscrowDrawStory(2, Decimal(30_000_000), 80, 75, 73, 62, 55),
)
ESCROW_READY_CERTIFICATE_AGE = 12  # stage 3's certificate: the latest, no draw yet
ESCROW_CERTIFIER = ENGINEER


def escrow_plan(expected: Decimal) -> EscrowPlan:
    """Thresholds and certified figures from the latest expected progress: stages 1 and 2 sit
    below it, stage 3 one point below the latest certified figure (which is just under it)."""
    top = int(expected)
    first, second, latest = int(top * 0.35), int(top * 0.65), top - 2
    third = latest - 1
    if not 0 < first < second < third - 1 or latest >= 100:
        raise ValueError(f"expected progress {expected} leaves no room for the demo stages")
    fourth = third + (100 - third) // 2
    return EscrowPlan(
        thresholds=tuple(Decimal(t) for t in (first, second, third, fourth, 100)),
        certified=(Decimal(first + 2), Decimal(second + 2), Decimal(latest)),
    )


def escrow_certificate_pdf(stage: str, certified: Decimal, issued_on: date) -> bytes:
    return wrapped_pdf_bytes(
        [
            f"Certificate of progress. Date: {issued_on:%d %B %Y}.",
            f"Project: Al-Rimal Residences - Phase 1. Issued by: {ESCROW_CERTIFIER}.",
            f"Stage: {stage}.",
            f"The works are certified {certified}% complete.",
        ]
    )


def escrow_evidence_png(stage: int) -> bytes:
    """A small striped image standing for a site photograph (the stripes differ by stage)."""
    width, height = 96, 64
    rows = b"".join(
        b"\x00"  # the filter byte of each scanline
        + b"".join(bytes([(x // 8 + y // 8 + stage) % 2 * 90 + 100] * 3) for x in range(width))
        for y in range(height)
    )

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )


# The money behind that account: the unit list, the buyers' payments over 14 months and the
# bank statement, as the CSV files the escrow import reads. Buyers are opaque codes ("B-0001");
# the bank's descriptions are generic. Sales run ahead of the certified progress by about
# ``ESCROW_SALES_LEAD`` points; the statement's running balance is collected less released at
# every line, so the bank figure agrees with the expected balance to the riyal.

ESCROW_UNIT_FLOORS = 12
ESCROW_UNITS_PER_FLOOR = 10
ESCROW_SALES_LEAD = 26  # points of collected share above the latest certified progress
ESCROW_SALES_DAYS = 425  # about 14 months of payments
ESCROW_INSTALMENT_DAYS = 30
ESCROW_RESERVATION_PCT = 10
_ESCROW_TYPES: tuple[tuple[str, int, int], ...] = (  # name, area (sqm), price per sqm
    ("Studio", 48, 9_000),
    ("1 bedroom", 76, 9_600),
    ("2 bedrooms", 118, 10_200),
    ("3 bedrooms", 164, 10_800),
)
_ESCROW_HEADERS = ("Unit", "Type", "Area (sqm)", "Price", "Status", "Sale Date", "Buyer Ref")


@dataclass(frozen=True)
class EscrowRelease:
    """A draw paid out of the escrow account: the day it was paid and the amount."""

    paid_on: date
    amount: Decimal
    number: int


@dataclass(frozen=True)
class _EscrowUnit:
    ref: str
    type_name: str
    area: int
    price: int
    status: str
    sold_on: date | None
    buyer: str | None


def _escrow_units(today: date, seed: int) -> list[_EscrowUnit]:
    rng = random.Random(f"{seed}-escrow-units")
    refs = [
        f"U-{floor:02d}{number:02d}"
        for floor in range(1, ESCROW_UNIT_FLOORS + 1)
        for number in range(1, ESCROW_UNITS_PER_FLOOR + 1)
    ]
    # statuses: mostly sold, some reserved or cancelled, the rest still available
    statuses = ["sold"] * 84 + ["reserved"] * 10 + ["cancelled"] * 5
    statuses += ["available"] * (len(refs) - len(statuses))
    rng.shuffle(statuses)
    sale_days = sorted(
        rng.sample(range(12, ESCROW_SALES_DAYS), len(refs) - statuses.count("available"))
    )
    buyers = iter(range(1, len(refs) + 1))
    days = iter(sale_days)
    units = []
    for ref, status in zip(refs, statuses, strict=True):
        name, area, rate = rng.choice(_ESCROW_TYPES)
        price = round(area * rate * rng.uniform(0.94, 1.08), -3)
        if status == "available":
            units.append(_EscrowUnit(ref, name, area, int(price), status, None, None))
        else:
            sold_on = today - timedelta(days=next(days))
            units.append(
                _EscrowUnit(ref, name, area, int(price), status, sold_on, f"B-{next(buyers):04d}")
            )
    return units


def _escrow_payments(
    units: list[_EscrowUnit], today: date, step_permille: int
) -> list[tuple[str, date, int, str]]:
    """(unit, day, amount, kind) of every payment: a reservation on the sale day, then (sold
    units) one instalment of ``step_permille``/1000 of the price every 30 days, to 100%; a
    cancelled unit is refunded what it paid, 20 days after its last payment."""
    rows: list[tuple[str, date, int, str]] = []
    for unit in units:
        if unit.sold_on is None:
            continue
        reservation = unit.price * ESCROW_RESERVATION_PCT // 100
        rows.append((unit.ref, unit.sold_on, reservation, "Reservation"))
        paid, last = reservation, unit.sold_on
        instalments = 2 if unit.status == "cancelled" else 99
        if unit.status != "reserved":
            for k in range(1, instalments + 1):
                day = unit.sold_on + timedelta(days=ESCROW_INSTALMENT_DAYS * k)
                if day >= today:
                    break
                amount = min(unit.price * step_permille // 1000, unit.price - paid)
                if amount <= 0:
                    break
                rows.append((unit.ref, day, amount, "Instalment"))
                paid, last = paid + amount, day
        if unit.status == "cancelled":
            rows.append(
                (
                    unit.ref,
                    min(last + timedelta(days=20), today - timedelta(days=1)),
                    -paid,
                    "Refund",
                )
            )
    return rows


def _escrow_collected(rows: list[tuple[str, date, int, str]]) -> int:
    return sum(amount for _, _, amount, _ in rows)


def escrow_money_files(
    today: date, seed: int, certified: Decimal, releases: list[EscrowRelease]
) -> tuple[DemoFile, DemoFile, DemoFile]:
    """The units, payments and statement CSV files. The instalment size is the one that puts the
    collected share ``ESCROW_SALES_LEAD`` points above ``certified``; ``releases`` are the draws
    paid out of the account (each becomes an outgoing statement line)."""
    units = _escrow_units(today, seed)
    sold = sum(u.price for u in units if u.status in ("sold", "reserved"))
    target = (certified + ESCROW_SALES_LEAD) / 100
    if target >= Decimal("0.95"):
        raise ValueError(f"certified progress {certified} leaves no room for the sales lead")
    best = min(
        range(1, 401),
        key=lambda step: abs(
            Decimal(_escrow_collected(_escrow_payments(units, today, step))) - target * sold
        ),
    )
    payments = _escrow_payments(units, today, best)

    def csv_file(name: str, header: tuple[str, ...], rows: list[list[str]]) -> DemoFile:
        out = io.StringIO(newline="")
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)
        return DemoFile(name, out.getvalue().encode("utf-8"))

    unit_rows = [
        [
            u.ref,
            u.type_name,
            str(u.area),
            str(u.price),
            u.status.capitalize(),
            "" if u.sold_on is None else u.sold_on.isoformat(),
            u.buyer or "",
        ]
        for u in units
    ]
    payment_rows = [
        [ref, day.isoformat(), str(amount), kind, f"RCPT-{n:05d}"]
        for n, (ref, day, amount, kind) in enumerate(
            sorted(payments, key=lambda p: (p[1], p[0])), 1
        )
    ]

    # The statement: per day the buyers' money in, the refunds and the releases, with the balance
    # after each line (collected less released up to that line).
    events: dict[date, list[tuple[str, int]]] = {}
    for _, day, amount, kind in payments:
        label = "Buyer refund" if kind == "Refund" else "Buyer instalments"
        events.setdefault(day, []).append((label, amount))
    for release in releases:
        events.setdefault(release.paid_on, []).append(
            (f"Escrow release - draw {release.number}", -int(release.amount))
        )
    statement_rows: list[list[str]] = []
    balance = 0
    order = {"Buyer instalments": 0, "Buyer refund": 1}
    for day in sorted(events):
        merged: dict[str, int] = {}
        for label, amount in sorted(events[day], key=lambda e: (order.get(e[0], 2), e[0])):
            merged[label] = merged.get(label, 0) + amount
        for label, amount in merged.items():
            balance += amount
            statement_rows.append(
                [
                    day.isoformat(),
                    label,
                    str(amount) if amount > 0 else "",
                    str(-amount) if amount < 0 else "",
                    str(balance),
                ]
            )
    return (
        csv_file("al-rimal-units.csv", _ESCROW_HEADERS, unit_rows),
        csv_file(
            "al-rimal-payments.csv",
            ("Unit", "Payment Date", "Amount", "Kind", "Reference"),
            payment_rows,
        ),
        csv_file(
            "al-rimal-escrow-statement.csv",
            ("Date", "Description", "Credit", "Debit", "Balance"),
            statement_rows,
        ),
    )


# --- the demo tender (the developer project) ------------------------------------------------
#
# "Main works — Phase 1" on the developer project (the employer's side): a 40-item BOQ in five
# sections, each description in Arabic then English; three bidders with their covering
# letters; the tender's conditions and specification; a market price list of 30 rates; and two
# earlier tenders on the same project, each awarded to its one bidder, whose rates become the
# library's history.
#
# The rates are set so the levelling rules (``app.tenders.rules``) find the planted flags and
# nothing else:
#
# - TENDER_FLAWED leaves 2.08 and 3.10 unpriced (two medium missing rates), writes the amount of
#   4.04 off by ARITHMETIC_SLIP (a medium arithmetic finding), and prices 3.04 at 1.70 x the
#   higher of the other two rates, which is then the item's median (a high outlier, 70% above);
# - TENDER_FRONT prices sections 1-2 at FRONT_HIGH and sections 4-5 at FRONT_LOW x each item's
#   base rate. That is within 30% of every item's median, so no item is an outlier; but the
#   other two bidders alternate, item by item, between the base rate and SPLIT_LOW (SPLIT_HIGH
#   in sections 4-5), so each section's median total sits near 0.89 (1.06) of the base, and
#   TENDER_FRONT's section index is about 1.4 in sections 1-2 and 0.8 in sections 4-5: front
#   loaded. It is also the lowest total, and ranks second once the technical scores are in;
#   priced at the median section totals (``rules.rerank_at_median``) it would be dearer than
#   TENDER_FLAWED and fall to third: "Ranking would change";
# - TENDER_CLEAN has no flag, and ranks first once the technical scores are in.
#
# Every rate carries a fixed jitter within 2%, so the table does not look generated. The
# benchmarks (history and market entries with an item's description and unit) are only on
# items of sections 3-5 other than 3.04, where every rate is within 25% of them; the other
# library entries match no item.

TENDER_PROJECT: ProjectKey = DEVELOPER
TENDER_TITLE = "Main works — Phase 1"
TENDER_FLAWED = "Al-Rashid Contracting Co."
TENDER_FRONT = "Gulf Horizon Builders"
TENDER_CLEAN = "Najd Modern Construction"
TENDER_BIDDERS = (TENDER_FLAWED, TENDER_FRONT, TENDER_CLEAN)  # in the order they are added
TECHNICAL_SCORES: Mapping[str, Decimal] = {
    TENDER_FLAWED: Decimal(74),
    TENDER_FRONT: Decimal(70),
    TENDER_CLEAN: Decimal(88),
}
MISSING_REFS = ("2.08", "3.10")
ARITHMETIC_REF = "4.04"
ARITHMETIC_SLIP = Decimal(18000)
OUTLIER_REF = "3.04"
OUTLIER_FACTOR = Decimal("1.70")
FRONT_HIGH = Decimal("1.24")
FRONT_LOW = Decimal("0.84")
SPLIT_LOW = Decimal("0.78")
SPLIT_HIGH = Decimal("1.12")
CLEAN_SHARE = Decimal("0.97")  # the clean bidder's level in section 3
JITTER = 0.02
SUBMITTED_DAYS_AGO = 6
MARKET_AGE_DAYS = 45
MARKET_REGION = "Makkah Province"
_ONE = Decimal(1)
_CENTS = Decimal("0.01")


@dataclass(frozen=True)
class TenderLine:
    ref: str
    description: str  # Arabic, then English
    unit: str
    quantity: int
    rate: Decimal  # the base rate (SAR) the bids are set around, or a past tender's winning rate


def _lines(*rows: tuple[str, str, int, str, str, str]) -> tuple[TenderLine, ...]:
    """Lines from (ref, unit, quantity, rate, Arabic description, English description)."""
    return tuple(
        TenderLine(ref, f"{arabic} — {english}", unit, quantity, Decimal(rate))
        for ref, unit, quantity, rate, arabic, english in rows
    )


TENDER_SECTIONS: tuple[tuple[str, tuple[TenderLine, ...]], ...] = (
    ("القسم 1: أعمال الموقع — Section 1: Site works", _lines(
        ("1.01", "m2", 18000, "6.00", "تجهيز الموقع وإزالة المخلفات",
         "Site clearance and removal of debris"),
        ("1.02", "m3", 9500, "28.00", "الحفر في جميع أنواع التربة",
         "Excavation in all types of soil"),
        ("1.03", "m3", 6200, "35.00", "الردم بمواد مختارة مع الدمك",
         "Backfilling with selected material, compacted"),
        ("1.04", "m3", 2400, "95.00", "طبقة أساس من الحصى المدكوك",
         "Compacted aggregate sub-base course"),
        ("1.05", "m2", 4200, "85.00", "أرصفة من البلاط المتداخل",
         "Interlocking paving to walkways"),
        ("1.06", "m", 1300, "140.00", "سور مؤقت للموقع بارتفاع 2.4 م",
         "Temporary site hoarding 2.4 m high"),
    )),
    ("القسم 2: الأعمال تحت الأرض — Section 2: Substructure", _lines(
        ("2.01", "m2", 7800, "22.00", "خرسانة نظافة بسماكة 50 مم",
         "Blinding concrete 50 mm thick"),
        ("2.02", "m3", 3600, "720.00", "خرسانة مسلحة C35 للأساسات",
         "Reinforced concrete grade C35 to foundations"),
        ("2.03", "m3", 420, "980.00", "خرسانة مسلحة للأعمدة الرقبية",
         "Reinforced concrete to neck columns"),
        ("2.04", "m3", 950, "860.00", "خرسانة مسلحة للميدات",
         "Reinforced concrete to ground beams"),
        ("2.05", "ton", 640, "3400.00", "حديد تسليح عالي المقاومة للأساسات",
         "High-yield steel reinforcement to foundations"),
        ("2.06", "m2", 8600, "48.00", "عزل مائي بالأغشية البيتومينية للأساسات",
         "Bituminous membrane waterproofing to foundations"),
        ("2.07", "m2", 7400, "165.00", "بلاطة أرضية مسلحة بسماكة 150 مم",
         "Ground-bearing slab 150 mm thick"),
        ("2.08", "m2", 7800, "9.00", "معالجة التربة ضد النمل الأبيض",
         "Anti-termite soil treatment"),
    )),
    ("القسم 3: الهيكل الإنشائي — Section 3: Superstructure", _lines(
        ("3.01", "m3", 880, "1050.00", "أعمدة خرسانية مسلحة لجميع الأدوار",
         "RC columns, all floors"),
        ("3.02", "m3", 3100, "890.00", "خرسانة مسلحة للبلاطات المصمتة",
         "Reinforced concrete to solid slabs"),
        ("3.03", "m3", 1150, "940.00", "خرسانة مسلحة للكمرات",
         "Reinforced concrete to beams"),
        ("3.04", "m3", 160, "1250.00", "خرسانة مسلحة للسلالم",
         "Reinforced concrete to staircases"),
        ("3.05", "ton", 720, "3450.00", "حديد تسليح للهيكل الخرساني",
         "Steel reinforcement to superstructure"),
        ("3.06", "m2", 16500, "78.00", "بلوك خرساني مصمت بسماكة 200 مم",
         "Solid concrete blockwork 200 mm"),
        ("3.07", "m2", 9200, "125.00", "بلوك خرساني معزول بسماكة 250 مم للجدران الخارجية",
         "Insulated concrete blockwork 250 mm to external walls"),
        ("3.08", "m2", 6900, "145.00", "عزل حراري ومائي للأسطح",
         "Roof thermal insulation and waterproofing"),
        ("3.09", "ton", 85, "9800.00", "أعمال حديد إنشائي للمظلات",
         "Structural steelwork to canopies"),
        ("3.10", "m", 1400, "620.00", "درابزين من الفولاذ المقاوم للصدأ",
         "Stainless steel balustrades"),
    )),
    ("القسم 4: التشطيبات — Section 4: Finishes", _lines(
        ("4.01", "m2", 31000, "32.00", "لياسة أسمنتية داخلية",
         "Internal cement plaster"),
        ("4.02", "m2", 12500, "48.00", "لياسة خارجية مع طبقة مانعة للماء",
         "External render with waterproof coat"),
        ("4.03", "m2", 31000, "24.00", "دهان أكريليك للجدران الداخلية",
         "Acrylic emulsion paint to internal walls"),
        ("4.04", "m2", 14800, "145.00", "بلاط بورسلين للأرضيات 60×60 سم",
         "Porcelain floor tiles 600 x 600 mm"),
        ("4.05", "m2", 5200, "420.00", "تكسية الواجهات بالحجر الطبيعي",
         "Natural stone cladding to facades"),
        ("4.06", "m2", 12600, "95.00", "أسقف مستعارة من ألواح الجبس",
         "Gypsum board false ceilings"),
        ("4.07", "nr", 640, "2300.00", "أبواب خشبية داخلية مع الإطارات",
         "Internal timber doors with frames"),
        ("4.08", "m2", 3900, "780.00", "نوافذ ألمنيوم بزجاج مزدوج",
         "Aluminium windows with double glazing"),
    )),
    ("القسم 5: الأعمال الكهروميكانيكية — Section 5: MEP", _lines(
        ("5.01", "m", 9800, "85.00", "تمديدات مياه الشرب",
         "Domestic water supply pipework"),
        ("5.02", "m", 7600, "110.00", "تمديدات الصرف الصحي",
         "Drainage and soil pipework"),
        ("5.03", "nr", 380, "14500.00", "مكيفات سبليت مخفية مع مجاري الهواء",
         "Concealed ducted split AC units"),
        ("5.04", "m2", 9400, "160.00", "مجاري هواء معدنية معزولة",
         "Insulated sheet-metal ductwork"),
        ("5.05", "nr", 46, "26000.00", "لوحات التوزيع الكهربائي الرئيسية",
         "Main electrical distribution boards"),
        ("5.06", "m", 42000, "38.00", "كابلات وتمديدات القوى الكهربائية",
         "Power cabling and wiring"),
        ("5.07", "nr", 5200, "310.00", "وحدات إنارة LED",
         "LED light fittings"),
        ("5.08", "nr", 4800, "240.00", "رشاشات إطفاء الحريق مع التمديدات",
         "Fire sprinkler heads with pipework"),
    )),
)  # fmt: skip
TENDER_LINES: Mapping[str, TenderLine] = {
    line.ref: line for _, lines in TENDER_SECTIONS for line in lines
}


def _cents(value: Decimal) -> Decimal:
    return value.quantize(_CENTS)


def _jitter(ref: str, bidder: str) -> Decimal:
    """A fixed factor within ``JITTER`` of 1 for one bidder's rate of one item."""
    drawn = random.Random(f"{ref}|{bidder}").uniform(-JITTER, JITTER)
    return _ONE + Decimal(f"{drawn:.4f}")


def _factors(section: int, first: bool) -> dict[str, Decimal]:
    """Each bidder's level against an item's base rate in ``section`` (1-5). ``first``: the
    item is first, third... in its section, which decides which of the other two is lower."""
    if section in (1, 2):
        return {
            TENDER_FLAWED: _ONE if first else SPLIT_LOW,
            TENDER_FRONT: FRONT_HIGH,
            TENDER_CLEAN: SPLIT_LOW if first else _ONE,
        }
    if section == 3:
        return {TENDER_FLAWED: _ONE, TENDER_FRONT: _ONE, TENDER_CLEAN: CLEAN_SHARE}
    return {
        TENDER_FLAWED: _ONE if first else SPLIT_HIGH,
        TENDER_FRONT: FRONT_LOW,
        TENDER_CLEAN: SPLIT_HIGH if first else _ONE,
    }


def tender_rates() -> dict[str, dict[str, Decimal | None]]:
    """Each bidder's rate by item ref (None: left unpriced), the planted flags included."""
    rates: dict[str, dict[str, Decimal | None]] = {name: {} for name in TENDER_BIDDERS}
    for number, (_, lines) in enumerate(TENDER_SECTIONS, start=1):
        for position, line in enumerate(lines):
            for name, factor in _factors(number, position % 2 == 0).items():
                rates[name][line.ref] = _cents(line.rate * factor * _jitter(line.ref, name))
    others = [rates[TENDER_FRONT][OUTLIER_REF], rates[TENDER_CLEAN][OUTLIER_REF]]
    median = max(rate for rate in others if rate is not None)
    rates[TENDER_FLAWED][OUTLIER_REF] = _cents(median * OUTLIER_FACTOR)
    for ref in MISSING_REFS:
        rates[TENDER_FLAWED][ref] = None
    return rates


def tender_amounts(bidder: str, rates: Mapping[str, Decimal | None]) -> dict[str, Decimal | None]:
    """The amounts the bidder writes: quantity x rate, but for the planted slip."""
    amounts: dict[str, Decimal | None] = {}
    for ref, rate in rates.items():
        amount = None if rate is None else rate * TENDER_LINES[ref].quantity
        if amount is not None and bidder == TENDER_FLAWED and ref == ARITHMETIC_REF:
            amount += ARITHMETIC_SLIP
        amounts[ref] = amount
    return amounts


@dataclass(frozen=True)
class PastTender:
    """An earlier tender on the project, awarded to its one bidder at its lines' rates."""

    title: str
    winner: str
    section: str
    lines: tuple[TenderLine, ...]


# The show villa's items repeat main-works items (description and unit), so their history
# rates are those items' benchmarks; the enabling works' items match nothing of the main works.
SHOW_VILLA_REFS = ("3.06", "3.08", "4.01", "4.03", "4.06", "5.06")
HISTORY_FACTOR = Decimal("1.02")
PAST_TENDERS: tuple[PastTender, ...] = (
    PastTender(
        "Enabling works — Phase 0",
        "Sahara Earthworks Co.",
        "أعمال تمهيدية — Enabling works",
        _lines(
            ("EW-01", "item", 1, "85000.00", "الرفع المساحي وتوقيع المحاور",
             "Topographic survey and setting out"),
            ("EW-02", "m", 850, "420.00", "طريق وصول مؤقت للموقع",
             "Temporary site access road"),
            ("EW-03", "item", 1, "310000.00", "مكاتب الموقع ومرافق العمال",
             "Site offices and welfare facilities"),
            ("EW-04", "item", 1, "145000.00", "توصيلات الكهرباء والمياه المؤقتة",
             "Temporary power and water connections"),
            ("EW-05", "m", 2100, "95.00", "سياج أمني حول الموقع",
             "Perimeter security fencing"),
            ("EW-06", "m2", 22000, "7.50", "تسوية الموقع للمناسيب التصميمية",
             "Site grading to design levels"),
        ),
    ),
    PastTender(
        "Show villa — Phase 0A",
        DEVELOPER_CONTRACTOR,
        "فيلا العرض — Show villa",
        tuple(
            replace(
                TENDER_LINES[ref],
                ref=f"SV-{n:02d}",
                quantity=max(1, TENDER_LINES[ref].quantity // 40),
                rate=_cents(TENDER_LINES[ref].rate * HISTORY_FACTOR),
            )
            for n, ref in enumerate(SHOW_VILLA_REFS, start=1)
        ),
    ),
)  # fmt: skip

# The market price list: twelve rates for main-works items (description and unit), at these
# factors of their base rate in turn, and eighteen for other work. Two of the twelve are worded
# differently from their BOQ items (ruling R13), so no code or description matches them: the
# scripted analysis of TENDER_CLEAN's bid proposes them as matches, for a person to confirm.
# Their rates are within 25% of every bid's, so confirming them raises no benchmark flag.
MARKET_REFS = (
    "3.01", "3.02", "3.03", "3.05", "3.07", "4.04", "4.05", "4.08", "5.01", "5.03", "5.05", "5.07",
)  # fmt: skip
MARKET_FACTORS = (Decimal("0.98"), Decimal("1.01"), Decimal("1.03"), Decimal("0.99"))
PROPOSED_MATCHES: Mapping[str, str] = {  # BOQ item ref -> its market entry's description
    "3.01": "خرسانة مسلحة للأعمدة — Reinforced concrete to columns",
    "5.03": "وحدات تكييف مجزأة بمجاري هواء — Ducted split air-conditioning units",
}
MARKET_OTHER: tuple[tuple[str, str, str], ...] = (
    ("خرسانة جاهزة C40 توريد فقط — Ready-mixed concrete C40, supply only", "m3", "310.00"),
    ("بردورات خرسانية مسبقة الصب — Precast concrete kerbs", "m", "65.00"),
    ("بلاط سيراميك للجدران — Ceramic wall tiles", "m2", "92.00"),
    ("أرضيات إيبوكسي — Epoxy floor coating", "m2", "118.00"),
    ("مواسير PPR قطر 25 مم — PPR water pipe 25 mm", "m", "24.00"),
    ("كابلات بيانات Cat 6 — Cat 6 data cabling", "m", "9.50"),
    ("كواشف حريق قابلة للعنونة — Addressable fire detectors", "nr", "385.00"),
    ("لوحة إنذار حريق رئيسية — Main fire alarm panel", "nr", "48000.00"),
    ("سخانات مياه كهربائية 80 لتر — Electric water heaters 80 litres", "nr", "1250.00"),
    ("أدوات صحية للحمامات — Sanitary ware to bathrooms", "set", "4200.00"),
    ("عزل مائي للحمامات — Wet-area waterproofing", "m2", "58.00"),
    ("زراعة نخيل — Palm tree planting", "nr", "2600.00"),
    ("شبكة ري بالتنقيط — Drip irrigation network", "m2", "28.00"),
    ("طبقة إسفلت سطحية بسماكة 50 مم — Asphalt wearing course 50 mm", "m2", "46.00"),
    ("أعمدة إنارة خارجية — External lighting columns", "nr", "5400.00"),
    ("مصاعد ركاب لثمانية أشخاص — Passenger lifts, 8 persons", "nr", "185000.00"),
    ("مولد احتياطي 500 ك.ف.أ — Standby generator 500 kVA", "nr", "410000.00"),
    ("خزان مياه أرضي خرساني — Concrete underground water tank", "m3", "780.00"),
)  # fmt: skip

# The tender documents and letters are English: the PDF writer has only a Latin font.
TENDER_CONDITIONS = "Conditions of Contract - Main works Phase 1"
TENDER_SPECIFICATION = "Technical Specification - Main works Phase 1"
_DELAY_DAMAGES_QUOTE = "maximum amount of Delay Damages - not applicable"
_C40_QUOTE = "shall be grade C40 with sulphate-resisting cement"
_FIRE_ALARM_QUOTE = "Provide an addressable fire detection and alarm system with voice evacuation"
_CONDITIONS_PAGES: tuple[tuple[str, ...], ...] = (
    (
        "Al-Rimal Residences - Main works Phase 1. Conditions of Contract.",
        f"Employer: {EMPLOYER}. The Conditions of Contract are the General Conditions of the "
        "FIDIC Conditions of Contract for Construction, Second Edition 2017, as amended by "
        "these Particular Conditions.",
        "Instructions to Tenderers, clause 4. Each tender shall remain valid for 90 days after "
        "the closing date for tenders.",
        "Instructions to Tenderers, clause 5. The rates and prices shall include all taxes, "
        "duties and charges, including Value Added Tax at the rate in force in the Kingdom of "
        "Saudi Arabia.",
        "Clause 14.3. Retention of 10% of each interim payment, up to a limit of 5% of the "
        "Accepted Contract Amount.",
    ),
    (
        "Clause 8.8 Delay Damages. The Contractor shall pay Delay Damages to the Employer at "
        "the rate of 0.1% of the Accepted Contract Amount for each day of delay.",
        f"Contract Data: {_DELAY_DAMAGES_QUOTE}.",
        "Clause 17.6. Limitation of liability as the General Conditions.",
    ),
)
_SPECIFICATION_PAGES: tuple[tuple[str, ...], ...] = (
    (
        "Al-Rimal Residences - Main works Phase 1. Technical Specification.",
        "Section 03 30 00 Cast-in-place concrete. 3.2 Concrete to foundations, neck columns "
        f"and ground beams {_C40_QUOTE}, to SBC 304.",
        "3.3 Concrete to the superstructure shall be grade C35, to SBC 304.",
    ),
    (
        "Section 21 13 13 Wet-pipe sprinkler systems. Sprinklers to all habitable areas, to "
        "NFPA 13.",
        f"Section 28 31 00 Fire detection and alarm. {_FIRE_ALARM_QUOTE} throughout all "
        "buildings, to NFPA 72 and SBC 801.",
    ),
)
_VAT_QUOTE = "Our rates and prices exclude Value Added Tax (VAT)"
_VALIDITY_QUOTE = "This offer is valid for 30 days from the closing date for tenders"


def letter_title(bidder: str) -> str:
    return f"Covering letter - {bidder}"


def _letter_pages(bidder: str, on: date) -> list[list[str]]:
    """The covering letter: one page, or for TENDER_FRONT a second page of qualifications."""
    head = [
        f"From: {bidder}. To: {EMPLOYER}. Date: {on:%d %B %Y}.",
        "Subject: Tender for the Main works - Phase 1, Al-Rimal Residences.",
        "We are pleased to submit our offer for the Main works - Phase 1, with our priced bill "
        "of quantities attached.",
    ]
    if bidder != TENDER_FRONT:
        return [
            [
                *head,
                "Our rates and prices include Value Added Tax as the Instructions to "
                "Tenderers ask, and our offer remains valid for 90 days after the closing "
                "date for tenders.",
                "We look forward to your favourable reply.",
            ]
        ]
    return [
        [*head, "Our offer is subject to the clarifications and qualifications on the next "
         "page."],
        [
            "Clarifications and qualifications.",
            f"1. {_VAT_QUOTE}, which shall be added to each payment at the prevailing rate.",
            f"2. {_VALIDITY_QUOTE}.",
        ],
    ]  # fmt: skip


def tender_truth() -> DemoTenderTruth:
    """The scripted answers for the demo tender (see ``DemoTenderTruth``)."""
    check = (
        DemoCitedFinding(
            "gap", "medium", "The specified fire alarm system is not in the BOQ",
            "Specification section 28 31 00 calls for an addressable fire detection and alarm "
            "system with voice evacuation, but the MEP section of the BOQ prices only the "
            "sprinklers (item 5.08). Add an item, or say in an addendum where it is priced.",
            TENDER_SPECIFICATION, 2, _FIRE_ALARM_QUOTE,
        ),
        DemoCitedFinding(
            "conflict", "medium", "Foundation concrete: C40 in the specification, C35 in the BOQ",
            "Specification clause 3.2 asks for grade C40 with sulphate-resisting cement in the "
            "foundations, but BOQ item 2.02 is described as grade C35. Say in an addendum which "
            "grade governs, so every bidder prices the same concrete.",
            TENDER_SPECIFICATION, 1, _C40_QUOTE,
        ),
        DemoCitedFinding(
            "risk_clause", "high", "Delay damages have no maximum",
            "Clause 8.8 sets delay damages at 0.1% of the Accepted Contract Amount per day, and "
            "the Contract Data says the maximum is not applicable. Uncapped delay damages are "
            "unusual under FIDIC 2017, and bidders may price the risk; consider a cap.",
            TENDER_CONDITIONS, 2, _DELAY_DAMAGES_QUOTE,
        ),
    )  # fmt: skip
    front = letter_title(TENDER_FRONT)
    qualifications = (
        DemoCitedFinding(
            "qualification", "high", "Prices exclude VAT",
            "The covering letter says the rates and prices exclude VAT, to be added to each "
            "payment. The Instructions to Tenderers (clause 5) ask for prices including VAT, so "
            "this bid is not on the same basis as the others. Ask the bidder to confirm its "
            "prices include VAT before they are compared.",
            front, 2, _VAT_QUOTE,
        ),
        DemoCitedFinding(
            "qualification", "medium", "Bid validity is 30 days instead of 90",
            "The letter limits the offer's validity to 30 days from the closing date; the "
            "Instructions to Tenderers (clause 4) ask for 90 days. Ask the bidder to extend it "
            "to 90 days before the evaluation ends.",
            front, 2, _VALIDITY_QUOTE,
        ),
    )  # fmt: skip
    letters: dict[str, tuple[DemoCitedFinding, ...]] = {
        letter_title(name): () for name in TENDER_BIDDERS
    }
    letters[front] = qualifications
    matches = {letter_title(TENDER_CLEAN): tuple(PROPOSED_MATCHES.items())}
    exposures = {
        front: DemoExposure(
            title="VAT exclusion returns a tax cost to the employer",
            detail=(
                "The Instructions to Tenderers put all taxes, VAT included, in the contractor's "
                "prices. The bidder's letter excludes VAT and asks for it to be added to each "
                "payment, so a cost the contractor should carry moves to the employer. Ask the "
                "bidder to withdraw the exclusion and confirm VAT is in its prices."
            ),
            clause="Instructions to Tenderers, clause 5 (prices include all taxes and VAT)",
            exclusion=_VAT_QUOTE,
            contract_title=TENDER_CONDITIONS,
            contract_page=1,
            contract_quote="The rates and prices shall include all taxes, duties and charges",
            letter_page=2,
            letter_quote=_VAT_QUOTE,
        )
    }
    return DemoTenderTruth(check=check, letters=letters, matches=matches, exposures=exposures)


# --- the tender's files ---


@dataclass(frozen=True)
class DemoTenderDocument:
    title: str
    role: Literal["contract", "specification"]
    pdf: bytes


@dataclass(frozen=True)
class DemoTenderBid:
    bidder: str
    technical_score: Decimal
    priced_boq: DemoFile
    letter_title: str
    letter: bytes  # the covering letter's PDF
    submitted_on: date


@dataclass(frozen=True)
class DemoPastTender:
    title: str
    boq: DemoFile
    bidder: str
    priced_boq: DemoFile


@dataclass(frozen=True)
class DemoTender:
    title: str
    boq: DemoFile
    documents: tuple[DemoTenderDocument, ...]
    bids: tuple[DemoTenderBid, ...]  # in the order the bidders are added
    market: DemoFile
    history: tuple[DemoPastTender, ...]  # awarded before the main tender is entered


_BOQ_HEADER = ("Item No.", "Description of Works", "Unit", "Qty", "Unit Rate (SAR)", "Amount (SAR)")
_Cell = str | int | float | date | None


def _xlsx(rows: list[tuple[_Cell, ...]]) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    for row in rows:
        sheet.append(list(row))
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _number(value: Decimal | None) -> float | None:
    return None if value is None else float(value)


def _bill(
    title: str,
    sections: tuple[tuple[str, tuple[TenderLine, ...]], ...],
    bidder: str | None = None,
    rates: Mapping[str, Decimal | None] | None = None,
    amounts: Mapping[str, Decimal | None] | None = None,
) -> bytes:
    """A bill of quantities as Gulf tenders send it: title rows, the header, and each section's
    title row and items. Priced (``rates`` given), each section ends with its sub-total and the
    bill with its grand total: the sums of the amounts as written."""
    priced = rates is not None
    rows: list[tuple[_Cell, ...]] = [
        (f"Al-Rimal Residences - {title}",),
        (f"Priced bill of quantities - {bidder}" if priced else "Bill of quantities",),
        ("Rates in SAR",),
        (),
        _BOQ_HEADER,
    ]
    grand = Decimal(0)
    for number, (section, lines) in enumerate(sections, start=1):
        rows.append((None, section))
        subtotal = Decimal(0)
        for line in lines:
            rate = None if rates is None else rates.get(line.ref)
            amount = None if amounts is None else amounts.get(line.ref)
            subtotal += amount or 0
            rows.append(
                (line.ref, line.description, line.unit, line.quantity, _number(rate),
                 _number(amount))
            )  # fmt: skip
        if priced:
            rows.append((None, f"Sub-total {number}", None, None, None, _number(subtotal)))
            grand += subtotal
    if priced:
        rows.append((None, "Grand total", None, None, None, _number(grand)))
    return _xlsx(rows)


def _past_files(past: PastTender, slug: str) -> DemoPastTender:
    sections = ((past.section, past.lines),)
    rates: dict[str, Decimal | None] = {line.ref: line.rate for line in past.lines}
    amounts: dict[str, Decimal | None] = {
        line.ref: line.rate * line.quantity for line in past.lines
    }
    return DemoPastTender(
        title=past.title,
        boq=DemoFile(f"{slug}-boq.xlsx", _bill(past.title, sections)),
        bidder=past.winner,
        priced_boq=DemoFile(
            f"{slug}-priced-boq.xlsx", _bill(past.title, sections, past.winner, rates, amounts)
        ),
    )


def _market(today: date) -> bytes:
    as_of = today - timedelta(days=MARKET_AGE_DAYS)
    entries = [
        (PROPOSED_MATCHES.get(ref, TENDER_LINES[ref].description), TENDER_LINES[ref].unit,
         _cents(TENDER_LINES[ref].rate * MARKET_FACTORS[n % len(MARKET_FACTORS)]))
        for n, ref in enumerate(MARKET_REFS)
    ] + [(d, u, Decimal(r)) for d, u, r in MARKET_OTHER]  # fmt: skip
    rows: list[tuple[_Cell, ...]] = [
        ("Market price list - building works, Western Region",),
        (),
        ("Code", "Description", "Unit", "Rate", "Currency", "Date", "Region"),
    ]
    rows += [
        (f"MP-{1000 + n}", description, unit, float(rate), "SAR", as_of, MARKET_REGION)
        for n, (description, unit, rate) in enumerate(entries, start=1)
    ]
    return _xlsx(rows)


def build_demo_tender(today: date) -> DemoTender:
    """The demo tender's files (see the section notes), dated relative to ``today``."""
    rates = tender_rates()
    submitted = today - timedelta(days=SUBMITTED_DAYS_AGO)
    bids = tuple(
        DemoTenderBid(
            bidder=name,
            technical_score=TECHNICAL_SCORES[name],
            priced_boq=DemoFile(
                f"main-works-bid-{n}.xlsx",
                _bill(TENDER_TITLE, TENDER_SECTIONS, name, rates[name],
                      tender_amounts(name, rates[name])),
            ),
            letter_title=letter_title(name),
            letter=paged_pdf_bytes(_letter_pages(name, submitted)),
            submitted_on=submitted,
        )
        for n, name in enumerate(TENDER_BIDDERS, start=1)
    )  # fmt: skip
    return DemoTender(
        title=TENDER_TITLE,
        boq=DemoFile("main-works-boq.xlsx", _bill(TENDER_TITLE, TENDER_SECTIONS)),
        documents=(
            DemoTenderDocument(TENDER_CONDITIONS, "contract", paged_pdf_bytes(_CONDITIONS_PAGES)),
            DemoTenderDocument(
                TENDER_SPECIFICATION, "specification", paged_pdf_bytes(_SPECIFICATION_PAGES)
            ),
        ),
        bids=bids,
        market=DemoFile("market-prices-western-region.xlsx", _market(today)),
        history=tuple(
            _past_files(past, slug)
            for past, slug in zip(PAST_TENDERS, ("enabling-works", "show-villa"), strict=True)
        ),
    )


__all__ = [
    "BP_TYPE",
    "CONTRACTOR",
    "DEMO_SEED",
    "DEVELOPER",
    "EMPTY_TRUTH",
    "PROJECTS",
    "PROPOSED_MATCHES",
    "TENDER_BIDDERS",
    "TENDER_CLEAN",
    "TENDER_FLAWED",
    "TENDER_FRONT",
    "TENDER_PROJECT",
    "TENDER_TITLE",
    "DemoCitedFinding",
    "DemoContractDocument",
    "DemoDuty",
    "DemoEvent",
    "DemoFile",
    "DemoLetter",
    "DemoPack",
    "DemoTender",
    "DemoExposure",
    "DemoTenderTruth",
    "DemoTruth",
    "awaiting_reply",
    "build_demo_pack",
    "build_demo_tender",
    "build_demo_truth",
    "demo_mail_set",
    "tender_rates",
    "tender_truth",
]


# --- the demo price escalation (both projects) ------------------------------------------------
#
# Four library series with demo figures (never official index values: every name says so) and two
# setups that use them. AR-P1 (the developer's project) has 12 monthly periods against a base
# month 24 months before the latest one: the weighted price move is under 1 % in period 1 and
# above 6 % in period 12, over the 5 % threshold (excess mode) from period 9, with the latest
# month's steel value provisional and period 11's steel value final after a visible revision.
# C2-MARINE (the contractor's project) uses steel and diesel from a base month 6 months before
# the latest one: six periods, all within its 5 % threshold. Everything is derived from the
# month of ``today``, so a second run gives the same figures.

EscalationRow = tuple[date, Decimal, Literal["provisional", "final"], Decimal | None]

ESCALATION_SOURCE = "Demo values for the demo company only"
ESCALATION_NOTE = "Demo figure, not an official value"
ESCALATION_UNIT = "index points"


@dataclass(frozen=True)
class EscalationSeriesStory:
    key: str
    name_en: str
    name_ar: str
    scale: Decimal  # the series' share of the weighted price move (the weights times it sum to 1)


ESCALATION_SERIES: tuple[EscalationSeriesStory, ...] = (
    EscalationSeriesStory(
        "steel",
        "Steel rebar (demo values — not official)",
        "حديد التسليح (قيم تجريبية — غير رسمية)",
        Decimal("1.625"),
    ),
    EscalationSeriesStory(
        "cement",
        "Cement (demo values — not official)",
        "الإسمنت (قيم تجريبية — غير رسمية)",
        Decimal("1.125"),
    ),
    EscalationSeriesStory(
        "ready_mix",
        "Ready-mix concrete (demo values — not official)",
        "الخرسانة الجاهزة (قيم تجريبية — غير رسمية)",
        Decimal("0.875"),
    ),
    EscalationSeriesStory(
        "diesel",
        "Diesel (demo values — not official)",
        "الديزل (قيم تجريبية — غير رسمية)",
        Decimal("0.75"),
    ),
)

_ESCALATION_BASE_LEVEL = Decimal(100)
_ESCALATION_QUIET_STEP = Decimal("0.0005")  # weighted move per month up to the first period
_ESCALATION_STEP = Decimal("0.0055")  # per month after it
_ESCALATION_FIRST_PERIOD = 13  # months from the base month to AR-P1's first period
_ESCALATION_MONTHS = 24  # base month to the latest month, AR-P1
_ESCALATION_REVISED_PERIOD = 11  # AR-P1's period whose steel value was revised
_ESCALATION_REVISION = Decimal("1.80")  # the provisional steel figure was this far below the final


def _month_start(day: date) -> date:
    return day.replace(day=1)


def _months_before(month: date, n: int) -> date:
    total = month.year * 12 + (month.month - 1) - n
    return date(total // 12, total % 12 + 1, 1)


def escalation_last_month(today: date) -> date:
    """The latest month with index values: the month before ``today``'s."""
    return _months_before(_month_start(today), 1)


def _weighted_move(k: int) -> Decimal:
    """The weighted price move k months after the base month: quiet at first, rising later."""
    quiet = _ESCALATION_FIRST_PERIOD
    if k <= quiet:
        return _ESCALATION_QUIET_STEP * k
    return _ESCALATION_QUIET_STEP * quiet + _ESCALATION_STEP * (k - quiet)


def escalation_values(today: date) -> dict[str, list[EscalationRow]]:
    """Monthly demo values for every series, from AR-P1's base month to the latest month, as
    ``(month, value, status, provisional_value)``. The latest steel value is provisional; the
    steel value of period 11 is final and replaced a provisional one."""
    last = escalation_last_month(today)
    revised_month = _months_before(last, 12 - _ESCALATION_REVISED_PERIOD)
    out: dict[str, list[EscalationRow]] = {}
    for story in ESCALATION_SERIES:
        rows: list[EscalationRow] = []
        for k in range(_ESCALATION_MONTHS + 1):
            month = _months_before(last, _ESCALATION_MONTHS - k)
            value = (_ESCALATION_BASE_LEVEL * (1 + _weighted_move(k) * story.scale)).quantize(
                Decimal("0.01")
            )
            status: Literal["provisional", "final"] = "final"
            earlier: Decimal | None = None
            if story.key == "steel" and month == last:
                status = "provisional"
            if story.key == "steel" and month == revised_month:
                earlier = value - _ESCALATION_REVISION
            rows.append((month, value, status, earlier))
        out[story.key] = rows
    return out


@dataclass(frozen=True)
class EscalationStory:
    """One project's setup: formula as ``(series key, weight)``, the periods' amounts (oldest
    first, the last in the latest month) and the base month's distance before the first one."""

    currency: str
    contract_value: Decimal
    completion_months: int  # months after today
    fixed: Decimal
    weights: tuple[tuple[str, Decimal], ...]
    threshold_pct: Decimal
    threshold_mode: Literal["full", "excess"]
    cap_pct: Decimal | None
    amounts: tuple[Decimal, ...]
    base_before_first: int


ESCALATION_AR_P1 = EscalationStory(
    currency="SAR",
    contract_value=Decimal(96_000_000),
    completion_months=10,
    fixed=Decimal("0.20"),
    weights=(
        ("steel", Decimal("0.35")),
        ("cement", Decimal("0.20")),
        ("ready_mix", Decimal("0.15")),
        ("diesel", Decimal("0.10")),
    ),
    threshold_pct=Decimal(5),
    threshold_mode="excess",
    cap_pct=Decimal(10),
    amounts=tuple(Decimal(3_200_000 + 400_000 * i) for i in range(12)),
    base_before_first=13,
)

ESCALATION_C2 = EscalationStory(
    currency="SAR",
    contract_value=Decimal(48_000_000),
    completion_months=8,
    fixed=Decimal("0.30"),
    weights=(("steel", Decimal("0.40")), ("diesel", Decimal("0.30"))),
    threshold_pct=Decimal(5),
    threshold_mode="full",
    cap_pct=None,
    amounts=tuple(Decimal(2_400_000 + 300_000 * i) for i in range(6)),
    base_before_first=1,
)


def escalation_period_months(story: EscalationStory, today: date) -> list[date]:
    """The story's period months, oldest first, ending with the latest month."""
    last = escalation_last_month(today)
    return [_months_before(last, len(story.amounts) - 1 - i) for i in range(len(story.amounts))]


def escalation_base_month(story: EscalationStory, today: date) -> date:
    return _months_before(escalation_period_months(story, today)[0], story.base_before_first)
