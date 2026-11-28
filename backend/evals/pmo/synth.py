"""The PMO evaluation set, on the synthetic source generators of ``app.demo.synth``.

The generators moved into the product (``app.demo.synth``) so the demo seed can run in the
runtime image. This module re-exports them unchanged, with their default dates
(``PROJECT_START``), so the tests and e2e fixtures that import ``evals.pmo.synth`` get
byte-identical files, and keeps the evaluation set built from them (``synthetic_project``).
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from typing import Literal

from app.demo.synth import (
    ARABIC_PHRASES,
    ARABIC_RESOURCES,
    BRANCH_FLOAT_DAYS,
    CALENDAR_FIELDS,
    CHAIN_ACTIVITIES,
    CHAIN_DAYS,
    DATE_FORMAT,
    DEFAULT_TRIGGERS,
    ERP_DOC_TYPES,
    ERP_PARTIES,
    EXTRA_TASKS,
    HOURS_PER_DAY,
    MAIL_CATEGORY,
    MAIL_DATE_FORMAT,
    MAIL_HEADERS,
    MAIL_ORGS,
    MAIL_SENT_FORMAT,
    MAIL_TYPES,
    MAIN_PROJECT_ID,
    MILESTONE_NAME,
    PRED_FIELDS,
    PROJECT_FIELDS,
    PROJECT_START,
    RATES,
    RESOURCES,
    RSRC_FIELDS,
    STATUS_CODES,
    SWITCH_DAYS,
    TASK_FIELDS,
    TASKRSRC_FIELDS,
    UNIFIER_DATE_FORMAT,
    UNIFIER_HEADERS,
    UNIFIER_MAIL_REFS,
    UNIFIER_STATUSES,
    WBS_FIELDS,
    WORKDAYS_PER_UPDATE,
    XML_DATE_FORMAT,
    XML_NAMESPACE,
    XML_STATUS,
    XML_TYPE,
    ErpRow,
    ErpValue,
    PlantedDelay,
    PlantedTrigger,
    Status,
    SynthActivity,
    SynthAssignment,
    SynthMail,
    SynthMailSet,
    SynthRecord,
    SynthSchedule,
    SynthUpdate,
    aconex_mail_set,
    aconex_register,
    aconex_zip,
    chain_codes,
    erp_export,
    erp_rows,
    p6_update_series,
    pdf_bytes,
    unifier_export,
    unifier_records,
    workday_index,
    write_p6_xml,
    write_p6_xml_of_size,
    write_xer,
    write_xer_of_size,
)

__all__ = [
    "ARABIC_PHRASES",
    "ARABIC_RESOURCES",
    "BRANCH_FLOAT_DAYS",
    "CALENDAR_FIELDS",
    "CHAIN_ACTIVITIES",
    "CHAIN_DAYS",
    "DATE_FORMAT",
    "DEFAULT_TRIGGERS",
    "ERP_DOC_TYPES",
    "ERP_PARTIES",
    "EXTRA_TASKS",
    "ErpRow",
    "ErpValue",
    "HOURS_PER_DAY",
    "MAIL_CATEGORY",
    "MAIL_DATE_FORMAT",
    "MAIL_HEADERS",
    "MAIL_ORGS",
    "MAIL_SENT_FORMAT",
    "MAIL_TYPES",
    "MAIN_PROJECT_ID",
    "MILESTONE_NAME",
    "PRED_FIELDS",
    "PROJECT_FIELDS",
    "PROJECT_START",
    "PlantedDelay",
    "PlantedTrigger",
    "RATES",
    "RESOURCES",
    "RSRC_FIELDS",
    "STATUS_CODES",
    "SWITCH_DAYS",
    "Status",
    "SynthActivity",
    "SynthAssignment",
    "SynthMail",
    "SynthMailSet",
    "SynthRecord",
    "SynthSchedule",
    "SynthUpdate",
    "TASKRSRC_FIELDS",
    "TASK_FIELDS",
    "UNIFIER_DATE_FORMAT",
    "UNIFIER_HEADERS",
    "UNIFIER_MAIL_REFS",
    "UNIFIER_STATUSES",
    "WBS_FIELDS",
    "WORKDAYS_PER_UPDATE",
    "XML_DATE_FORMAT",
    "XML_NAMESPACE",
    "XML_STATUS",
    "XML_TYPE",
    "aconex_mail_set",
    "aconex_register",
    "aconex_zip",
    "chain_codes",
    "erp_export",
    "erp_rows",
    "p6_update_series",
    "pdf_bytes",
    "unifier_export",
    "unifier_records",
    "workday_index",
    "write_p6_xml",
    "write_p6_xml_of_size",
    "write_xer",
    "write_xer_of_size",
    "ACTIVITY_NAMES",
    "B1_CASE",
    "B1_PERIOD",
    "BP_TYPE",
    "CHANGE_ORDER_COST_CODES",
    "CHANGE_ORDER_MAILS",
    "DEVELOPER_CASE",
    "DEVELOPER_ELEMENTS",
    "ExpectedLink",
    "LinkBasisName",
    "LinkKindName",
    "MAIN_CASE",
    "MAIN_TRIGGERS",
    "SAP_ELEMENTS",
    "SourceName",
    "SynthCase",
    "SynthImport",
    "SynthProject",
    "WBS_ELEMENT",
    "synthetic_project",
]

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
