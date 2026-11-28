"""Notices accuracy evaluation CLI.

    uv run python -m evals.notices.run --backend fake|claude [--min-recall 0.95]
        [--min-precision 0.95] [--cases-dir DIR] [--font PATH] [--allow-empty]
    uv run python -m evals.notices.run --provider <name> [--yes] [...]

Reads every ``*.yaml`` case file under ``--cases-dir`` (default: the synthetic set in
``evals/notices/cases``). A file without ``verified_by`` is a draft answer key: it is reported
as "unverified — skipped" and never scored (nor is a letter case against it). Contracts and
letters are read through the product's own request builders and record mapping
(``app.notices.register`` and ``app.notices.letters``: ``build_request``, ``map_result``,
with the same model timeout); letters are read against the contract case's expected duties as
if a person had confirmed them. A contract case may say which side we are (``contract_role``,
default ``contractor``); its expected duties say whose they are (``owed_by``: ``us`` by default,
or ``other_side``) and its letters are read from the same side. Exit 1 when duty recall is
below ``--min-recall`` or duty precision below ``--min-precision``; 2 on a case or
configuration error, or when no duty was scored (unless ``--allow-empty``).

``--provider`` runs the set against one configured provider and stores the result (job
``reading``, which also gates ``drafting``) that the router's accuracy gate reads; see
``evals.providers``. It passes when duty recall and precision both reach their marks and no
case failed with an error. When a case was skipped or no duty was scored, nothing is stored.
"""

import argparse
import asyncio
import os
import sys
import uuid
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, cast, get_args

import yaml
from pydantic import SecretStr

from app.ai.fake_backend import FakeBackend
from app.ai.gateway import ModelBackend, get_backend
from app.ai.types import Citation, ExtractedRecord, ExtractResult, SourceDocument
from app.config import Settings
from app.notices import letters, register
from app.notices.calendar import Period
from app.notices.checklists import FORM_FAMILY, DutyKind
from app.notices.models import NoticeDuty
from app.notices.sides import OwedBy, PartyLabel
from app.projects.models import ContractRole
from evals import providers
from evals.notices.build_pdfs import ArabicUnavailableError, render_pdf, resolve_font
from evals.notices.scoring import (
    Duty,
    DutyScore,
    Event,
    EventScore,
    due_correct,
    score_duties,
    score_events,
)

DEFAULT_CASES_DIR = Path(__file__).resolve().parent / "cases"
FAKE_BANNER = "Plumbing check with a scripted backend — not a measure of model accuracy."
UNVERIFIED = "unverified — skipped"

# A rough size of one read for the cost estimate shown before a provider run.
ESTIMATED_TOKENS_PER_CONTRACT = (40_000, 6_000)
ESTIMATED_TOKENS_PER_LETTER = (10_000, 1_500)

ROLES = register.ROLE_ORDER
FORMS = (*FORM_FAMILY, "other")
ROLE_VALUES: tuple[str, ...] = get_args(ContractRole)
OWED_BY_VALUES: tuple[str, ...] = get_args(OwedBy)
_CONTRACT_FIELDS = {"verified_by", "id", "documents", "form", "governing_language"}
_CONTRACT_FIELDS_ALL = _CONTRACT_FIELDS | {"expected_duties", "contract_role"}
_DOC_FIELDS = {"path", "build", "role", "title", "language"}
_DUTY_FIELDS = {"clause_ref", "kind", "period_value", "period_unit"}
_DUTY_FIELDS_ALL = _DUTY_FIELDS | {
    "month_calendar",
    "title",
    "trigger",
    "cited",
    "due_checks",
    "owed_by",
}
_LETTER_FIELDS = {"id", "contract_case", "letter", "expected_events"}
_EVENT_FIELDS = {"duty_clause_ref", "kind", "event_date"}
_EVENT_FIELDS_ALL = _EVENT_FIELDS | {"event_date_text", "due", "owed_by"}


class CaseError(Exception):
    """Invalid case file or configuration; reported without a traceback."""


# --- Cases ---------------------------------------------------------------------------


@dataclass
class DocSpec:
    title: str
    role: str
    language: str
    path: Path | None = None
    pages: list[str] | None = None


@dataclass
class ExpectedDuty:
    duty: Duty
    title: str
    trigger: str | None
    due_checks: list[tuple[date, date]]  # (start, due)


@dataclass
class ContractCase:
    id: str
    file: Path
    documents: list[DocSpec]
    form: str
    governing_language: str
    duties: list[ExpectedDuty]
    contract_role: ContractRole = "contractor"


@dataclass
class ExpectedEvent:
    event: Event
    event_date_text: str | None
    due: date | None


@dataclass
class LetterCase:
    id: str
    file: Path
    contract_case: str
    letter: DocSpec
    events: list[ExpectedEvent]


@dataclass
class CaseSet:
    contracts: list[ContractCase] = field(default_factory=list)
    letters: list[LetterCase] = field(default_factory=list)
    unverified: list[Path] = field(default_factory=list)
    unverified_ids: set[str] = field(default_factory=set)  # ids of draft contract keys


def _fields(where: str, item: object, required: set[str], allowed: set[str]) -> dict[str, Any]:
    if not isinstance(item, dict):
        raise CaseError(f"{where}: must be a mapping, got {type(item).__name__}")
    missing = sorted(required - item.keys())
    if missing:
        raise CaseError(f"{where}: missing field(s) {', '.join(missing)}")
    extra = sorted(str(k) for k in set(item) - allowed)
    if extra:
        raise CaseError(f"{where}: unknown field(s) {', '.join(extra)}")
    return item


def _text(where: str, value: object, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CaseError(f"{where}: field '{name}' must be a non-empty string")
    return value.strip()


def _date(where: str, value: object, name: str) -> date:
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        raise CaseError(f"{where}: field '{name}' must be a date YYYY-MM-DD") from None


def _doc(where: str, item: object, base: Path, default_title: str, *, role: bool) -> DocSpec:
    required = {"role"} if role else set()
    raw = _fields(where, item, required, _DOC_FIELDS if role else _DOC_FIELDS - {"role"})
    if ("path" in raw) == ("build" in raw):
        raise CaseError(f"{where}: give exactly one of 'path' or 'build'")
    language = raw.get("language", "en")
    if language not in ("en", "ar"):
        raise CaseError(f"{where}: field 'language' must be 'en' or 'ar'")
    doc_role = raw.get("role", "other")
    if doc_role not in ROLES:
        raise CaseError(f"{where}: field 'role' must be one of {', '.join(ROLES)}")
    title = _text(where, raw.get("title", default_title), "title")
    if "path" in raw:
        path = base / _text(where, raw["path"], "path")
        if not path.is_file():
            raise CaseError(f"{where}: document not found: {path}")
        return DocSpec(title, doc_role, language, path=path)
    build = raw["build"]
    pages = [build] if isinstance(build, str) else build
    if not isinstance(pages, list) or not pages or not all(isinstance(p, str) for p in pages):
        raise CaseError(f"{where}: field 'build' must be text or a list of page texts")
    return DocSpec(title, doc_role, language, pages=pages)


def _owed_by(where: str, value: object) -> OwedBy:
    if value not in OWED_BY_VALUES:
        raise CaseError(f"{where}: field 'owed_by' must be one of {', '.join(OWED_BY_VALUES)}")
    return cast(OwedBy, value)


def _expected_duty(where: str, item: object) -> ExpectedDuty:
    raw = _fields(where, item, _DUTY_FIELDS, _DUTY_FIELDS_ALL)
    clause_ref = _text(where, str(raw["clause_ref"]), "clause_ref")
    kind = raw["kind"]
    if kind not in get_args(DutyKind):
        raise CaseError(f"{where}: field 'kind' must be one of {', '.join(get_args(DutyKind))}")
    owed_by = _owed_by(where, raw.get("owed_by", "us"))
    value, unit, calendar = raw["period_value"], raw["period_unit"], raw.get("month_calendar")
    if value is None and unit is None and calendar is None:
        pass  # a duty with no fixed period ("as soon as practicable")
    else:
        try:
            Period(value, unit, calendar)
        except (ValueError, TypeError) as exc:
            raise CaseError(f"{where}: invalid period: {exc}") from None
    checks = raw.get("due_checks") or []
    if not isinstance(checks, list):
        raise CaseError(f"{where}: field 'due_checks' must be a list")
    due_checks = []
    for n, check in enumerate(checks, 1):
        c = _fields(f"{where} due check #{n}", check, {"start", "due"}, {"start", "due"})
        due_checks.append((_date(where, c["start"], "start"), _date(where, c["due"], "due")))
    if due_checks and value is None:
        raise CaseError(f"{where}: due_checks need a period")
    trigger = raw.get("trigger")
    return ExpectedDuty(
        duty=Duty(clause_ref, kind, value, unit, calendar if unit == "months" else None, owed_by),
        title=str(raw.get("title") or ""),
        trigger=str(trigger) if trigger else None,
        due_checks=due_checks,
    )


def _contract_case(path: Path, raw: dict[str, Any]) -> ContractCase:
    where = str(path)
    raw = _fields(
        where, raw, _CONTRACT_FIELDS_ALL - {"verified_by", "contract_role"}, _CONTRACT_FIELDS_ALL
    )
    cid = _text(where, raw["id"], "id")
    where = f"{path.name} case {cid}"
    if raw["form"] not in FORMS:
        raise CaseError(f"{where}: field 'form' must be one of {', '.join(FORMS)}")
    if raw["governing_language"] not in ("en", "ar"):
        raise CaseError(f"{where}: field 'governing_language' must be 'en' or 'ar'")
    docs = raw["documents"]
    if not isinstance(docs, list) or not docs:
        raise CaseError(f"{where}: field 'documents' must be a non-empty list")
    documents = [
        _doc(f"{where} document #{n}", d, path.parent, f"{cid} document {n}", role=True)
        for n, d in enumerate(docs, 1)
    ]
    contract_role = raw.get("contract_role", "contractor")
    if contract_role not in ROLE_VALUES:
        raise CaseError(f"{where}: field 'contract_role' must be one of {', '.join(ROLE_VALUES)}")
    duties = raw["expected_duties"]
    if not isinstance(duties, list):
        raise CaseError(f"{where}: field 'expected_duties' must be a list")
    return ContractCase(
        id=cid,
        file=path,
        documents=documents,
        form=raw["form"],
        governing_language=raw["governing_language"],
        duties=[_expected_duty(f"{where} duty #{n}", d) for n, d in enumerate(duties, 1)],
        contract_role=contract_role,
    )


def _letter_case(path: Path, item: object, n: int) -> LetterCase:
    raw = _fields(f"{path.name} letter #{n}", item, _LETTER_FIELDS, _LETTER_FIELDS)
    lid = _text(f"{path.name} letter #{n}", raw["id"], "id")
    where = f"{path.name} letter {lid}"
    letter = _doc(f"{where} letter", raw["letter"], path.parent, lid, role=False)
    events_raw = raw["expected_events"]
    if not isinstance(events_raw, list):
        raise CaseError(f"{where}: field 'expected_events' must be a list (may be empty)")
    events = []
    for m, item_raw in enumerate(events_raw, 1):
        ew = f"{where} event #{m}"
        e = _fields(ew, item_raw, _EVENT_FIELDS, _EVENT_FIELDS_ALL)
        if e["kind"] not in letters.EVENT_KINDS:
            raise CaseError(f"{ew}: field 'kind' must be one of {', '.join(letters.EVENT_KINDS)}")
        text = e.get("event_date_text")
        events.append(
            ExpectedEvent(
                event=Event(
                    _text(ew, str(e["duty_clause_ref"]), "duty_clause_ref"),
                    e["kind"],
                    _date(ew, e["event_date"], "event_date"),
                    _owed_by(ew, e.get("owed_by", "us")),
                ),
                event_date_text=_text(ew, text, "event_date_text") if text else None,
                due=_date(ew, e["due"], "due") if e.get("due") is not None else None,
            )
        )
    return LetterCase(
        id=lid,
        file=path,
        contract_case=_text(where, raw["contract_case"], "contract_case"),
        letter=letter,
        events=events,
    )


def load_cases(cases_dir: Path) -> CaseSet:
    if not cases_dir.is_dir():
        raise CaseError(f"cases folder not found: {cases_dir}")
    files = sorted({*cases_dir.rglob("*.yaml"), *cases_dir.rglob("*.yml")})
    cases = CaseSet()
    for path in files:
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        except yaml.YAMLError as exc:
            raise CaseError(f"{path}: not valid YAML ({exc})") from None
        if not isinstance(raw, dict):
            raise CaseError(f"{path}: must be a mapping")
        verified_by = raw.get("verified_by")
        if not isinstance(verified_by, str) or not verified_by.strip():
            cases.unverified.append(path)
            if isinstance(raw.get("id"), str):
                cases.unverified_ids.add(raw["id"])
            continue
        if "letters" in raw:
            _fields(str(path), raw, {"letters"}, {"verified_by", "letters"})
            items = raw["letters"]
            if not isinstance(items, list):
                raise CaseError(f"{path}: field 'letters' must be a list")
            cases.letters += [_letter_case(path, item, n) for n, item in enumerate(items, 1)]
        elif "expected_duties" in raw:
            cases.contracts.append(_contract_case(path, raw))
        else:
            raise CaseError(f"{path}: has neither 'expected_duties' nor 'letters'")
    ids = [c.id for c in cases.contracts] + [c.id for c in cases.letters]
    duplicates = sorted({i for i in ids if ids.count(i) > 1})
    if duplicates:
        raise CaseError(f"duplicate case id(s): {', '.join(duplicates)}")
    known = {c.id for c in cases.contracts}
    for letter in cases.letters:
        # A letter against a draft (unverified) contract key is skipped at run time.
        if letter.contract_case not in known | cases.unverified_ids:
            raise CaseError(
                f"letter {letter.id}: contract case {letter.contract_case!r} is not a case in "
                "this folder"
            )
    return cases


def built_documents(cases_dir: Path) -> list[tuple[str, list[str], str]]:
    """(file name, pages, language) of every ``build:`` document of the verified cases."""
    cases = load_cases(cases_dir)
    out = []
    for contract in cases.contracts:
        for n, doc in enumerate(contract.documents, 1):
            if doc.pages is not None:
                out.append((f"{contract.id}-{n}-{doc.role}", doc.pages, doc.language))
    for letter in cases.letters:
        if letter.letter.pages is not None:
            out.append((letter.id, letter.letter.pages, letter.letter.language))
    return out


def pdf_bytes(doc: DocSpec, font: Path) -> bytes:
    if doc.path is not None:
        return doc.path.read_bytes()
    assert doc.pages is not None
    return render_pdf(doc.pages, doc.language, font)


# --- Reading, through the product's own request builders and record mapping ----------


class ReadError(Exception):
    """The backend did not finish (refused or failed); carries a short code."""


@dataclass
class RegisterRead:
    duties: list[NoticeDuty]
    uncited: int
    invalid: int
    model: str


def register_input(
    documents: list[tuple[SourceDocument, str]], form: str, role: ContractRole = "contractor"
) -> tuple[register.RegisterInput, list[SourceDocument]]:
    """The register's input for (document, role) pairs, and the documents in reading order."""
    by_id = {doc.document_id: doc for doc, _ in documents}
    sources = register.reading_order(
        register.RegisterSource(doc.document_id, doc.title, role) for doc, role in documents
    )
    gc_missing = not any(s.role == "general_conditions" for s in sources)
    loaded = register.RegisterInput(uuid.uuid4(), form, "", sources, gc_missing, role)
    return loaded, [by_id[s.document_id] for s in sources]


async def read_register(
    backend: ModelBackend,
    documents: list[tuple[SourceDocument, str]],
    form: str,
    role: ContractRole = "contractor",
) -> RegisterRead:
    loaded, ordered = register_input(documents, form, role)
    result = await asyncio.wait_for(
        backend.extract(register.build_request(loaded, ordered)),
        timeout=register.MODEL_TIMEOUT_SECONDS,
    )
    if result.status != "done":
        raise ReadError(result.error_code or result.status)
    mapped = register.map_result(uuid.uuid4(), uuid.uuid4(), loaded, result)
    return RegisterRead(mapped.duties, mapped.uncited, mapped.invalid, result.model)


def as_duty(d: NoticeDuty) -> Duty:
    # A mapped duty always has its side; a row not yet flushed reads None, which is ours.
    owed_by: OwedBy = "other_side" if d.owed_by == "other_side" else "us"
    return Duty(d.clause_ref, d.kind, d.period_value, d.period_unit, d.month_calendar, owed_by)


def _confirmed(case: ContractCase) -> list[tuple[letters.LetterDuty, Duty]]:
    """The contract case's expected duties as the confirmed duties a letter is read against."""
    out = []
    for expected in case.duties:
        d = expected.duty
        stand_in = NoticeDuty(
            id=uuid.uuid4(),
            clause_ref=d.clause_ref,
            title=expected.title,
            kind=d.kind,
            trigger_text=expected.trigger,
            period_value=d.period_value,
            period_unit=d.period_unit,
            month_calendar=d.month_calendar,
            owed_by=d.owed_by,
        )
        out.append((letters.letter_duty(stand_in), d))
    return out


async def read_letter(
    backend: ModelBackend,
    document: SourceDocument,
    confirmed: list[tuple[letters.LetterDuty, Duty]],
    role: ContractRole = "contractor",
) -> list[tuple[Event, Duty | None]]:
    """Each event the letter reading proposes, with the confirmed duty it links to."""
    loaded = letters.LetterInput(
        uuid.uuid4(), document.document_id, document.title, "", [c for c, _ in confirmed], role
    )
    result = await asyncio.wait_for(
        backend.extract(letters.build_request(loaded, document.pdf_bytes)),
        timeout=letters.MODEL_TIMEOUT_SECONDS,
    )
    if result.status != "done":
        raise ReadError(result.error_code or result.status)
    mapped = letters.map_result(uuid.uuid4(), uuid.uuid4(), loaded, result)
    by_id = {c.id: (c, d) for c, d in confirmed}
    found: list[tuple[Event, Duty | None]] = []
    for event in mapped.events:
        linked = by_id.get(event.duty_id) if event.duty_id else None
        ref = linked[0].clause_ref if linked else None
        side = linked[0].owed_by if linked else "us"
        found.append(
            (Event(ref, event.kind, event.event_date, side), linked[1] if linked else None)
        )
    return found


# --- The oracle (fake backend scripted from the cases) -------------------------------


# The party label the oracle writes for a duty of each side, by the project's role.
_OWING_PARTY: dict[str, dict[str, PartyLabel]] = {
    "contractor": {"us": "contractor", "other_side": "employer"},
    "employer": {"us": "employer", "other_side": "contractor"},
    "employer_agent": {"us": "employer", "other_side": "contractor"},
}


def _citation(doc: SourceDocument) -> Citation:
    return Citation(doc.document_id, doc.title, 1, 1, "oracle")


def _done(records: list[ExtractedRecord]) -> ExtractResult:
    return ExtractResult("done", records, 0, "fake-oracle", 0, 0)


def _same_duty_other_side(d: Duty, other: Duty) -> bool:
    return (
        d.key()[:2] == other.key()[:2]
        and d.period() == other.period()
        and d.owed_by != other.owed_by
    )


def oracle_register(case: ContractCase, documents: list[SourceDocument]) -> FakeBackend:
    """A fake backend that writes exactly the case's expected duties, citing page 1.

    A notice or claim expected for both sides on an employer project is one record owed by
    "either party", which the register splits into the two duties (ruling F2).
    """
    records = []
    splits = case.contract_role in register.SPLIT_EITHER_ROLES
    skip: set[int] = set()
    for expected in case.duties:
        if id(expected) in skip:
            continue
        d = expected.duty
        party: PartyLabel = _OWING_PARTY[case.contract_role][d.owed_by]
        if splits and d.kind in register.SPLIT_EITHER_KINDS:
            partner = next(
                (
                    e
                    for e in case.duties
                    if id(e) not in skip and e is not expected and _same_duty_other_side(d, e.duty)
                ),
                None,
            )
            if partner is not None:
                skip.add(id(partner))
                party = "either"
        fields = {
            "clause_ref": d.clause_ref,
            "title": expected.title,
            "kind": d.kind,
            "period_value": "" if d.period_value is None else str(d.period_value),
            "period_unit": d.period_unit or "",
            "month_calendar": d.month_calendar or "",
            "owing_party": party,
            "standard_only": "no",
        }
        records.append(ExtractedRecord(fields=fields, citations=[_citation(documents[0])]))
    return FakeBackend(extract_script={register.TASK: _done(records)})


def oracle_letter(case: LetterCase, document: SourceDocument) -> FakeBackend:
    """A fake backend that writes the case's expected events; a Hijri date goes as text."""
    records = []
    for expected in case.events:
        e = expected.event
        hijri = expected.event_date_text
        fields = {
            "kind": e.kind,
            "duty_clause_ref": e.duty_clause_ref or "",
            "side": "theirs" if e.owed_by == "other_side" else "ours",
            "what": "oracle",
            "event_date": "" if hijri or e.event_date is None else e.event_date.isoformat(),
            "event_date_text": hijri or "",
            "confidence": "high",
        }
        records.append(ExtractedRecord(fields=fields, citations=[_citation(document)]))
    return FakeBackend(extract_script={letters.TASK: _done(records)})


def claude_backend() -> ModelBackend:
    api_key = os.environ.get("BINA_ANTHROPIC_API_KEY", "").strip()
    if not api_key:
        raise CaseError("--backend claude requires BINA_ANTHROPIC_API_KEY to be set")
    settings = Settings(
        database_url="unused",
        database_owner_url="unused",
        s3_access_key="unused",
        s3_secret_key=SecretStr("unused"),
        ai_backend="claude",
        edition="saas",
        anthropic_api_key=SecretStr(api_key),
    )
    return get_backend(settings)


# --- The run -------------------------------------------------------------------------


@dataclass
class Totals:
    duties: DutyScore = field(default_factory=lambda: DutyScore(0, 0, 0))
    events: EventScore = field(default_factory=lambda: EventScore(0, 0, 0))
    due_checked: int = 0
    due_correct: int = 0
    due_failures: list[str] = field(default_factory=list)
    errors: int = 0  # cases whose read raised or did not finish

    def add_duties(self, s: DutyScore) -> None:
        self.duties.expected += s.expected
        self.duties.found += s.found
        self.duties.correct += s.correct

    def add_events(self, s: EventScore) -> None:
        self.events.expected += s.expected
        self.events.found += s.found
        self.events.hits += s.hits

    def check_due(self, label: str, start: date | None, duty: Duty | None, due: date) -> None:
        self.due_checked += 1
        if start is not None and duty is not None and due_correct(start, duty, due):
            self.due_correct += 1
            return
        got = f"{start} + {duty.period_text()}" if start and duty else "no matching read"
        self.due_failures.append(f"{label}: expected due {due}, got {got}")


def _pct(n: int, d: int) -> str:
    return f"{n}/{d} = {n / d:.0%}" if d else "0/0 = n/a"


def _contract_details(score: DutyScore) -> list[str]:
    lines = []
    for want, got in score.wrong_period:
        lines.append(
            f"    wrong period {want.label()}: expected {want.period_text()}, "
            f"found {got.period_text()}"
        )
    lines += [f"    missed {d.label()} ({d.period_text()})" for d in score.missed]
    lines += [f"    extra  {d.label()} ({d.period_text()})" for d in score.extra]
    return lines


async def _run_contract(
    case: ContractCase, backend: ModelBackend | None, font: Path, totals: Totals
) -> bool:
    """Score one contract case; False when it was skipped."""
    try:
        pdfs = [(doc, pdf_bytes(doc, font)) for doc in case.documents]
    except ArabicUnavailableError as exc:
        print(f"{case.id:<30}skipped: {exc}")
        return False
    sources = [(SourceDocument(uuid.uuid4(), doc.title, data), doc.role) for doc, data in pdfs]
    expected = [e.duty for e in case.duties]
    if backend is None:
        ordered = register_input(sources, case.form, case.contract_role)[1]
        backend = oracle_register(case, ordered)
    try:
        read = await read_register(backend, sources, case.form, case.contract_role)
        found = [as_duty(d) for d in read.duties]
        note = f"  ({read.uncited} uncited, {read.invalid} invalid dropped)"
    except Exception as exc:  # a backend failure fails the case; the run continues
        totals.errors += 1
        found, note = [], f"  FAIL (error: {type(exc).__name__}: {exc})"
    score = score_duties(expected, found)
    totals.add_duties(score)
    print(
        f"{case.id:<30}{score.expected:>9}{score.found:>7}{score.correct:>9}"
        f"{len(score.wrong_period):>14}{score.recall:>9.0%}{score.precision:>11.0%}{note}"
    )
    for line in _contract_details(score):
        print(line)
    paired = {id(w): f for w, f in score.pairs + score.wrong_period}
    for e in case.duties:
        for start, due in e.due_checks:
            label = f"{case.id} {e.duty.label()} from {start}"
            totals.check_due(label, start, paired.get(id(e.duty)), due)
    return True


async def _run_letter(
    case: LetterCase,
    contract: ContractCase,
    backend: ModelBackend | None,
    font: Path,
    totals: Totals,
) -> bool:
    """Score one letter case; False when it was skipped."""
    try:
        data = pdf_bytes(case.letter, font)
    except ArabicUnavailableError as exc:
        print(f"{case.id:<30}skipped: {exc}")
        return False
    document = SourceDocument(uuid.uuid4(), case.letter.title, data)
    try:
        found = await read_letter(
            backend or oracle_letter(case, document),
            document,
            _confirmed(contract),
            contract.contract_role,
        )
        note = ""
    except Exception as exc:  # a backend failure fails the case; the run continues
        totals.errors += 1
        found, note = [], f"  FAIL (error: {type(exc).__name__}: {exc})"
    score = score_events([e.event for e in case.events], [event for event, _ in found])
    totals.add_events(score)
    print(
        f"{case.id:<30}{case.letter.language:<6}{score.expected:>9}{score.found:>7}"
        f"{score.hits:>6}{score.extra:>7}{score.recall:>9.0%}{note}"
    )
    hit = {id(want): got for want, got in score.matched}
    linked = {id(event): duty for event, duty in found}
    for e in case.events:
        if e.due is None:
            continue
        got = hit.get(id(e.event))
        start = got.event_date if got else None
        duty = linked.get(id(got)) if got else None
        totals.check_due(f"{case.id} {e.event.duty_clause_ref}", start, duty, e.due)
    for want in case.events:
        if id(want.event) not in hit:
            w = want.event
            print(f"    missed {w.duty_clause_ref} {w.kind} [{w.owed_by}] on {w.event_date}")
    return True


async def run_all(cases: CaseSet, live: ModelBackend | None, font: Path, totals: Totals) -> int:
    """Run and print every verified case (the oracle when ``live`` is None); the number of
    cases skipped (letters against an unverified contract case are drafts, not skipped)."""
    skipped = 0
    print(
        f"{'contract case':<30}{'expected':>9}{'found':>7}{'correct':>9}"
        f"{'wrong period':>14}{'recall':>9}{'precision':>11}"
    )
    ran: dict[str, ContractCase] = {}
    for contract in cases.contracts:
        if await _run_contract(contract, live, font, totals):
            ran[contract.id] = contract
        else:
            skipped += 1
    if cases.letters:
        print(
            f"\n{'letter case':<30}{'lang':<6}{'expected':>9}{'found':>7}"
            f"{'hits':>6}{'extra':>7}{'recall':>9}"
        )
    for letter in cases.letters:
        if letter.contract_case not in ran:
            draft = letter.contract_case in cases.unverified_ids
            why = "is unverified (no verified_by)" if draft else "was skipped"
            print(f"{letter.id:<30}skipped: contract case {letter.contract_case} {why}")
            skipped += not draft
            continue
        if not await _run_letter(letter, ran[letter.contract_case], live, font, totals):
            skipped += 1
    return skipped


def _rates(totals: Totals) -> tuple[float, float]:
    """Duty recall and precision. Nothing found against expected duties is precision 0."""
    d = totals.duties
    recall = d.correct / d.expected if d.expected else 1.0
    precision = d.correct / d.found if d.found else (1.0 if d.expected == 0 else 0.0)
    return recall, precision


def _print_totals(totals: Totals, min_recall: float, min_precision: float) -> None:
    for failure in totals.due_failures:
        print(f"due date wrong: {failure}")
    d, e = totals.duties, totals.events
    print(f"\nduty recall: {_pct(d.correct, d.expected)} (min {min_recall:.0%})")
    print(f"duty precision: {_pct(d.correct, d.found)} (min {min_precision:.0%})")
    print(f"event recall: {_pct(e.hits, e.expected)} (extra events: {e.extra})")
    print(f"due dates correct: {_pct(totals.due_correct, totals.due_checked)}")


async def provider_run(args: argparse.Namespace, cases: CaseSet, font: Path) -> int:
    """The set against one provider; stores the ``reading`` result."""
    if not cases.contracts:
        print("error: no verified cases to score; nothing was run", file=sys.stderr)
        return 2
    n_contracts, n_letters = len(cases.contracts), len(cases.letters)
    opened = await providers.open_run(
        args.provider,
        cases=n_contracts + n_letters,
        input_tokens=n_contracts * ESTIMATED_TOKENS_PER_CONTRACT[0]
        + n_letters * ESTIMATED_TOKENS_PER_LETTER[0],
        output_tokens=n_contracts * ESTIMATED_TOKENS_PER_CONTRACT[1]
        + n_letters * ESTIMATED_TOKENS_PER_LETTER[1],
        yes=args.yes,
    )
    if isinstance(opened, int):
        return opened
    provider, backend = opened
    totals = Totals()
    try:
        skipped = await run_all(cases, backend, font, totals)
    finally:
        await backend.aclose()
    _print_totals(totals, args.min_recall, args.min_precision)
    d, e = totals.duties, totals.events
    if skipped or d.expected == 0:
        print(
            f"error: {skipped} case(s) skipped, {d.expected} duties scored: not a full run; "
            "nothing was recorded",
            file=sys.stderr,
        )
        return 2
    recall, precision = _rates(totals)
    passed = recall >= args.min_recall and precision >= args.min_precision and totals.errors == 0
    detail = {
        "contract_cases": n_contracts,
        "letter_cases": n_letters,
        "errors": totals.errors,
        "duties_expected": d.expected,
        "duties_found": d.found,
        "duties_correct": d.correct,
        "duty_recall": round(recall, 4),
        "duty_precision": round(precision, 4),
        "min_recall": args.min_recall,
        "min_precision": args.min_precision,
        "events_expected": e.expected,
        "events_found": e.found,
        "events_hit": e.hits,
        "due_dates_checked": totals.due_checked,
        "due_dates_correct": totals.due_correct,
        **providers.usage_figures(provider, backend),
    }
    if args.cases_dir.resolve() != DEFAULT_CASES_DIR:
        return providers.not_recorded_custom_set(passed)
    # The score is the lower of recall and precision: the run passes only when both reach theirs.
    score = min(
        Decimal(d.correct) / d.expected,
        Decimal(d.correct) / d.found if d.found else Decimal(0),
    )
    return await providers.finish_run(provider, "reading", score, passed, detail)


async def main(argv: list[str] | None = None, backend: ModelBackend | None = None) -> int:
    parser = argparse.ArgumentParser(prog="evals.notices.run")
    parser.add_argument(
        "--backend",
        choices=["fake", "claude"],
        default=None,
        help="fake (the default): oracle backend scripted from the cases; verifies harness "
        "plumbing (cases, PDFs, requests, record mapping, scoring, exit codes), NOT model "
        "quality. claude: live API, measures accuracy. Records nothing.",
    )
    parser.add_argument(
        "--provider",
        default=None,
        help="the name of a configured AI provider: runs the set against it (it costs what "
        "the provider charges) and records the reading result the accuracy gate reads",
    )
    parser.add_argument("--yes", action="store_true", help="with --provider: do not ask")
    parser.add_argument("--min-recall", type=float, default=0.95)
    parser.add_argument("--min-precision", type=float, default=0.95)
    parser.add_argument(
        "--allow-empty",
        action="store_true",
        help="exit 0 even when no duty is scored (default: exit 2; never with --provider)",
    )
    parser.add_argument("--cases-dir", type=Path, default=DEFAULT_CASES_DIR)
    parser.add_argument(
        "--font", type=Path, default=None, help="Arabic font for build: text (or BINA_EVAL_FONT)"
    )
    args = parser.parse_args(argv)
    if args.provider is not None and args.backend is not None:
        print("error: --provider and --backend cannot be used together", file=sys.stderr)
        return 2
    if args.provider is not None:
        refused = providers.lowered_marks(
            min_recall=args.min_recall, min_precision=args.min_precision
        )
        if refused is not None:
            print(f"error: {refused}", file=sys.stderr)
            return 2
    font = resolve_font(args.font)

    try:
        cases = load_cases(args.cases_dir)
        live = None
        if args.provider is None:
            live = backend or (claude_backend() if args.backend == "claude" else None)
    except CaseError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    for path in cases.unverified:
        print(f"{UNVERIFIED}: {path} (no verified_by)")
    if args.provider is not None:
        return await provider_run(args, cases, font)
    if not cases.contracts and not args.allow_empty:
        print(
            "error: no verified cases to score (pass --allow-empty to accept that)",
            file=sys.stderr,
        )
        return 2
    if live is None:
        print(f"*** {FAKE_BANNER} ***\n")

    totals = Totals()
    try:
        await run_all(cases, live, font, totals)
    finally:
        close = getattr(live, "aclose", None)
        if close is not None:
            await close()

    _print_totals(totals, args.min_recall, args.min_precision)
    if totals.duties.expected == 0 and not args.allow_empty:
        print(
            "error: no duty was scored (every contract case was skipped or has no expected "
            "duties); pass --allow-empty to accept that",
            file=sys.stderr,
        )
        return 2
    recall, precision = _rates(totals)
    return 0 if recall >= args.min_recall and precision >= args.min_precision else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
