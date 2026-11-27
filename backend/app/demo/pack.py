"""The demo company's data pack: every source file the demo seed imports, and its ground truth.

``build_demo_pack(today, seed)`` makes the files of two projects, with every date relative to
``today`` (the seed day), so the demo never looks stale:

- *contractor* ("Package C2 — Marine Works & Villas", contract role contractor): its contract
  (Particular and General Conditions), six monthly P6 updates whose last data date is a week
  before ``today`` (a planted slip and a critical-path switch), an Aconex register of 300
  mails in 60 threads (15 awaiting our reply, 5 of them overdue) with a zip of their PDFs, 40
  Unifier change orders, Oracle Fusion budget, commitment and actual exports, and four letters
  to file;
- *developer* ("Wadi Al-Noor Resort (Developer view)", contract role employer): its contract
  and two Contractor's Notices of Claim to file, one of them late.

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

import random
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Literal

from app.demo.synth import (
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
DEVELOPER_CONTRACTOR = "Coral Bay Builders"


@dataclass(frozen=True)
class DemoProject:
    key: ProjectKey
    name: str
    contract_role: Literal["contractor", "employer"]
    erp_system: str | None
    currency: str = "SAR"


PROJECTS: tuple[DemoProject, ...] = (
    DemoProject(CONTRACTOR, "Package C2 — Marine Works & Villas", "contractor", "oracle_fusion"),
    DemoProject(DEVELOPER, "Wadi Al-Noor Resort (Developer view)", "employer", None),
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
            "Particular Conditions - Wadi Al-Noor Resort",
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
        ("Jeddah Office Tower", "Wadi Al-Noor Resort"),
        ("Northgate Health Holding", "Wadi Al-Noor Resort Company"),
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


@dataclass(frozen=True)
class DemoTruth:
    duties: Mapping[ProjectKey, tuple[DemoDuty, ...]]
    letter_events: Mapping[str, tuple[DemoEvent, ...]]  # mail number -> events
    link_pairs: tuple[tuple[str, str], ...]  # (activity code, cost element code)
    # The schedule's story, as (activity code, name): the critical chain the planted delay
    # slips, and the near-critical branch the critical path moves to (``p6_update_series``).
    slipped_chain: tuple[tuple[str, str], ...] = ()
    critical_branch: tuple[tuple[str, str], ...] = ()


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

# The employer case's expected duties (synthetic_contract_fidic2017_employer.yaml), read for
# the developer: a notice or claim both Parties give is one record owed by "either" party.
DEVELOPER_DUTIES: tuple[DemoDuty, ...] = (
    DemoDuty(
        "20.2.1", "Notice of Claim", "notice_to_send", _CLAIMING, 14, "calendar_days", None,
        "either", follow_on="20.2.4",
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


# Days of the Contractor's late Notice of Claim: the letter says it became aware 23 days
# before it wrote, the 14 days of 20.2.1 (as the Particular Conditions amend it) plus 9.
LATE_NOTICE_AWARE_DAYS = 23
LATE_NOTICE_DAYS_LATE = 9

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
        DEVELOPER, "CBB-0231", "Letter", DEVELOPER_CONTRACTOR,
        "Notice of Claim - late access to the villa podium", 2,
        (
            ("other_side_notice", "20.2.1", "theirs",
             "Contractor's Notice of Claim CBB-0231 for late access to the villa podium"),
            ("received_notice", "20.2.2", "ours",
             "Notice of Claim CBB-0231 received, which the Engineer may answer under 20.2.2"),
        ),
        aware_days_before=LATE_NOTICE_AWARE_DAYS,
    ),
    _PlannedLetter(
        DEVELOPER, "CBB-0244", "Letter", DEVELOPER_CONTRACTOR,
        "Notice of Claim - relocation of the tower crane", 5,
        (
            ("other_side_notice", "20.2.1", "theirs",
             "Contractor's Notice of Claim CBB-0244 for relocating the tower crane"),
            ("received_notice", "20.2.2", "ours",
             "Notice of Claim CBB-0244 received, which the Engineer may answer under 20.2.2"),
        ),
        aware_days_before=7,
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
        events[letter.mail_number] = tuple(
            DemoEvent(kind, clause, side, what, on, aware if kind == "other_side_notice" else None)
            for kind, clause, side, what in letter.events
        )
    chain, branch = chain_codes(ACTIVITIES)
    names = _activity_names()
    return DemoTruth(
        duties={CONTRACTOR: CONTRACTOR_DUTIES, DEVELOPER: DEVELOPER_DUTIES},
        letter_events=events,
        link_pairs=LINK_PAIRS,
        slipped_chain=tuple((code, names[code]) for code in chain),
        critical_branch=tuple((code, names[code]) for code in branch),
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


def _schedule(today: date, seed: int) -> list[SynthUpdate]:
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
    names = _activity_names()
    root = ("C2-MW", "Package C2 Marine Works and Villas")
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


def letter_paragraphs(planned: _PlannedLetter, on: date) -> list[str]:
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
    return paragraphs


def _letter_pdf(planned: _PlannedLetter, on: date) -> bytes:
    return wrapped_pdf_bytes(letter_paragraphs(planned, on))


def _file(path: Path, write: Callable[[Path], object]) -> DemoFile:
    write(path)
    return DemoFile(path.name, path.read_bytes())


def build_demo_pack(today: date, seed: int = DEMO_SEED) -> DemoPack:
    """Every file of the demo company's two projects, dated relative to ``today``."""
    schedule = _schedule(today, seed)
    mailset = demo_mail_set(today, seed)
    records = _records(mailset, today, seed)
    with tempfile.TemporaryDirectory(prefix="manara-demo-") as tmp:
        folder = Path(tmp)
        updates = []
        for update in schedule:
            path = write_xer(folder / f"c2-update-{update.index + 1}.xer", update)
            updates.append(DemoFile(path.name, path.read_bytes()))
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
                _letter_pdf(planned, on),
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
    )


__all__ = [
    "BP_TYPE",
    "CONTRACTOR",
    "DEMO_SEED",
    "DEVELOPER",
    "EMPTY_TRUTH",
    "PROJECTS",
    "DemoContractDocument",
    "DemoDuty",
    "DemoEvent",
    "DemoFile",
    "DemoLetter",
    "DemoPack",
    "DemoTruth",
    "awaiting_reply",
    "build_demo_pack",
    "build_demo_truth",
    "demo_mail_set",
]
