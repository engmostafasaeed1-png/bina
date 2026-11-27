"""PMO evaluation CLI:

    uv run python -m evals.pmo.run --backend fake|claude [--cases-dir PATH]
    uv run python -m evals.pmo.run --provider <name> [--yes] [--cases-dir PATH]

Builds the synthetic project (``evals.pmo.synth.synthetic_project``) in a temporary directory and
imports each file through the product's own import path (the stored file, the ``pmo_import`` job,
the reader and the loader), then asks for link proposals: ``propose_by_rules`` with ``fake``, the
whole proposal job (rules, then the model's ``match``) with ``claude``. It needs the database and
object storage the tests use (``bina_app`` and owner URLs, S3), and works in a tenant of its own
that it deletes afterwards. It refuses to run unless BINA_EVAL_DB_OK=1 is set, the edition is
saas and the database host is local (or the Compose service ``db``); it prints its tenant id
and, at the start, removes the tenants an earlier killed run left behind. Never point it at a
customer's database.

It prints each import's counts against the truth table, and the precision and recall of the
links per kind and basis. Exit 1 only when an import's counts (or the number of schedule updates)
differ from the truth table, or an import does not end ``done``. Link scores are reported, not
gated (spec: the links are checked by a person). Exit 2 for a configuration error.

``--provider`` runs the whole proposal job with one configured provider's ``match`` (as
``claude`` does) and stores a ``links`` result (see ``evals.providers``): the measured figures
in its detail, with no pass mark. It is stored as passed unless a model call failed. The exit
code is then that of the stored result, not of the import counts (they are printed as usual).

``--cases-dir`` adds the owner's own samples (kept outside git, for example in
``D:\\dev\\bina-private-evals\\pmo\\``). Each ``*.yaml`` file there is one project:

    id: customer-sap-1
    verified_by: Name            # without it the file is a draft: listed, not run
    project: {contract_role: contractor, erp_system: sap_s4hana, currency: SAR,
              own_organisation: null}
    imports:
      - {file: cji3.xlsx, source_kind: erp, options: {profile_key: sap_cji3_actuals},
         expected: {imported: 120, skipped: 3}}

``file`` (and ``attachments``) are paths relative to the case file. Only counts are printed, never
the contents of a sample.
"""

import argparse
import asyncio
import hashlib
import os
import sys
import tempfile
import uuid
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, get_args

import yaml
from pydantic import SecretStr
from sqlalchemy import select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.ai.fake_backend import FakeBackend
from app.ai.gateway import FixedBackends, ModelBackend, get_backend
from app.config import Settings, get_settings
from app.db import get_engine, tenant_session
from app.directory import FakeDirectory
from app.documents.storage import ObjectStore
from app.mail import MemoryMailer
from app.pmo import links
from app.pmo.api import parse_options
from app.pmo.models import FileRole, PmoImport, PmoImportFile, PmoMapping, SourceKind
from app.projects.models import ContractRole, Project
from app.worker import queue
from app.worker.handlers import HANDLERS, WorkerContext
from app.worker.queue import ClaimedJob, JobKind
from evals import providers
from evals.pmo.synth import (
    ExpectedLink,
    SynthCase,
    SynthImport,
    SynthProject,
    synthetic_project,
)

FAKE_BANNER = "Plumbing check with the rules only — not a measure of model accuracy."
UNVERIFIED = "unverified — skipped"
EVAL_USER = "pmo-eval"
EVAL_BUCKET = "bina-eval-documents"
OPT_IN_ENV = "BINA_EVAL_DB_OK"
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1", "db")  # "db": the Compose service
SEED = 1
# A rough size for the cost estimate shown before a provider run: one match call per link
# kind per project (a large project makes many more).
ESTIMATED_MATCH_CALLS_PER_PROJECT = 3
ESTIMATED_TOKENS_PER_MATCH = (6_000, 1_500)
MAX_MAPPING_ROUNDS = 3  # a file is read, mapped, read again: more means something is wrong
SOURCE_KINDS = ("p6_xer", "p6_xml", "aconex", "unifier", "erp")
ALL_BASES = "all"
COUNT_KEYS = ("imported", "updated", "unchanged", "skipped", "unmapped")
_CASE_FIELDS = {"id", "verified_by", "project", "imports"}
_PROJECT_FIELDS = {"contract_role", "erp_system", "currency", "own_organisation"}
_IMPORT_FIELDS = {"file", "attachments", "source_kind", "options", "expected", "expected_extra"}


class CaseError(Exception):
    """Invalid case file or configuration; reported without a traceback."""


# --- Link scoring --------------------------------------------------------------------------

LinkKey = tuple[str, str, str, str, str]  # case, kind, basis, left end, right end


@dataclass(frozen=True)
class LinkScore:
    """Expected, found and correct links of one kind and basis (``all``: any basis)."""

    kind: str
    basis: str
    expected: int
    found: int
    correct: int

    @property
    def precision(self) -> float | None:
        return self.correct / self.found if self.found else None

    @property
    def recall(self) -> float | None:
        return self.correct / self.expected if self.expected else None


def link_key(link: ExpectedLink) -> LinkKey:
    return (link.case, link.kind, link.basis, link.left, link.right)


def score_links(expected: Iterable[LinkKey], found: Iterable[LinkKey]) -> list[LinkScore]:
    """Precision and recall per ``(kind, basis)`` and per kind over every basis.

    A found link is correct for a ``(kind, basis)`` row when the same pair was expected on the same
    basis; in the ``all`` row of its kind it is correct when the pair was expected on any basis.
    """
    want = set(expected)
    got = set(found)
    rows: dict[tuple[str, str], tuple[set[LinkKey], set[LinkKey]]] = defaultdict(
        lambda: (set(), set())
    )
    for key in want:
        rows[key[1], key[2]][0].add(key)
        rows[key[1], ALL_BASES][0].add(key[:2] + (ALL_BASES,) + key[3:])
    for key in got:
        rows[key[1], key[2]][1].add(key)
        rows[key[1], ALL_BASES][1].add(key[:2] + (ALL_BASES,) + key[3:])
    return [
        LinkScore(kind, basis, len(e), len(f), len(e & f))
        for (kind, basis), (e, f) in sorted(
            rows.items(), key=lambda i: (i[0][0], i[0][1] != ALL_BASES, i[0][1])
        )
    ]


# --- Cases ---------------------------------------------------------------------------------


@dataclass
class CaseSet:
    """What to run: the synthetic project and the owner's cases, as projects with imports."""

    cases: list[SynthCase] = field(default_factory=list)
    imports: list[SynthImport] = field(default_factory=list)
    expected_updates: dict[str, int] = field(default_factory=dict)
    expected_links: list[ExpectedLink] = field(default_factory=list)
    unverified: list[Path] = field(default_factory=list)


def _check_fields(
    where: str, item: object, allowed: set[str], required: set[str]
) -> dict[str, Any]:
    if not isinstance(item, dict):
        raise CaseError(f"{where}: must be a mapping")
    unknown = sorted(str(k) for k in set(item) - allowed)
    if unknown:
        raise CaseError(f"{where}: unknown field(s) {', '.join(unknown)}")
    missing = sorted(required - set(item))
    if missing:
        raise CaseError(f"{where}: missing field(s) {', '.join(missing)}")
    return item


def _int_map(where: str, value: object) -> dict[str, int]:
    if not isinstance(value, dict) or not all(
        isinstance(k, str) and isinstance(v, int) and not isinstance(v, bool)
        for k, v in value.items()
    ):
        raise CaseError(f"{where}: must map names to whole numbers")
    return dict(value)


def load_case_file(path: Path, into: CaseSet) -> None:
    """Add the project of one case file to ``into`` (a draft is only listed)."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    item = _check_fields(path.name, raw, _CASE_FIELDS, {"id", "project", "imports"})
    if not item.get("verified_by"):
        into.unverified.append(path)
        return
    case_id = str(item["id"])
    project = _check_fields(
        f"{path.name} project", item["project"], _PROJECT_FIELDS, {"contract_role", "erp_system"}
    )
    if project["contract_role"] not in get_args(ContractRole):
        raise CaseError(
            f"{path.name}: contract_role must be one of {', '.join(get_args(ContractRole))}"
        )
    into.cases.append(
        SynthCase(
            key=case_id,
            name=case_id,
            contract_role=project["contract_role"],
            erp_system=str(project["erp_system"]),
            currency=str(project.get("currency") or "SAR"),
            own_organisation=project.get("own_organisation"),
        )
    )
    if not isinstance(item["imports"], list) or not item["imports"]:
        raise CaseError(f"{path.name}: imports must be a non-empty list")
    for number, step in enumerate(item["imports"], 1):
        where = f"{path.name} import #{number}"
        step = _check_fields(where, step, _IMPORT_FIELDS, {"file", "source_kind", "expected"})
        if step["source_kind"] not in SOURCE_KINDS:
            raise CaseError(f"{where}: source_kind must be one of {', '.join(SOURCE_KINDS)}")
        files = {"primary": (path.parent / str(step["file"]))}
        if step.get("attachments"):
            files["attachments"] = path.parent / str(step["attachments"])
        for role, file in files.items():
            if not file.is_file():
                raise CaseError(f"{where}: {role} file not found")
        into.imports.append(
            SynthImport(
                label=f"{case_id} #{number} ({step['source_kind']})",
                case=case_id,
                source_kind=step["source_kind"],
                files=files,
                options={str(k): str(v) for k, v in dict(step.get("options") or {}).items()},
                expected_counts=_int_map(f"{where} expected", step["expected"]),
                expected_extra=_int_map(
                    f"{where} expected_extra", step.get("expected_extra") or {}
                ),
            )
        )


def build_case_set(synth: SynthProject, cases_dir: Path | None) -> CaseSet:
    selected = CaseSet(
        cases=list(synth.cases),
        imports=list(synth.imports),
        expected_updates=dict(synth.updates),
        expected_links=list(synth.links),
    )
    if cases_dir is not None:
        if not cases_dir.is_dir():
            raise CaseError(f"--cases-dir {cases_dir} is not a directory")
        for path in sorted(cases_dir.glob("*.yaml")):
            load_case_file(path, selected)
    return selected


# --- Results -------------------------------------------------------------------------------


@dataclass
class ImportResult:
    label: str
    status: str
    error_code: str | None
    expected: dict[str, dict[str, int]]
    actual: dict[str, dict[str, int]]
    errors: list[str] = field(default_factory=list)  # job steps that raised

    @property
    def matches(self) -> bool:
        return self.status == "done" and not self.errors and self.expected == self.actual


@dataclass
class EvalResult:
    imports: list[ImportResult] = field(default_factory=list)
    updates: dict[str, tuple[int, int]] = field(default_factory=dict)  # case -> expected, actual
    links: list[LinkScore] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def counts_match(self) -> bool:
        return all(i.matches for i in self.imports) and all(
            e == a for e, a in self.updates.values()
        )


def _report_counts(
    report: Mapping[str, Any] | None, expected: Mapping[str, Any]
) -> dict[str, dict[str, int]]:
    """The part of an import's report the truth table speaks about: every count, and the extras
    the truth table names."""
    report = report or {}
    counts = report.get("counts") or {}
    extra = report.get("extra") or {}
    return {
        "counts": {k: int(counts.get(k, 0)) for k in COUNT_KEYS},
        "extra": {k: int(extra.get(k, 0)) for k in expected["extra"]},
    }


# --- The harness ---------------------------------------------------------------------------


class Harness:
    """One tenant of its own, its projects and the worker steps, driven from here."""

    def __init__(self, owner: AsyncEngine, store: ObjectStore, ctx: WorkerContext) -> None:
        self.owner = owner
        self.store = store
        self.ctx = ctx
        self.tenant = uuid.uuid4()
        self.projects: dict[str, uuid.UUID] = {}

    async def add_project(self, case: SynthCase) -> None:
        project_id = uuid.uuid4()
        async with tenant_session(self.tenant) as session:
            session.add(
                Project(
                    id=project_id,
                    tenant_id=self.tenant,
                    name=case.name,
                    code=case.key[:20].upper(),
                    contract_role=case.contract_role,
                    created_by=EVAL_USER,
                )
            )
            await session.flush()
            await session.execute(
                text(
                    "insert into pmo_projects (tenant_id, project_id, currency, erp_system, "
                    "own_organisation, updated_by) values (:t, :p, :c, :e, :o, :u)"
                ),
                {
                    "t": self.tenant,
                    "p": project_id,
                    "c": case.currency,
                    "e": case.erp_system,
                    "o": case.own_organisation,
                    "u": EVAL_USER,
                },
            )
        self.projects[case.key] = project_id

    async def submit(self, project_id: uuid.UUID, step: SynthImport) -> uuid.UUID:
        """Store the files and queue the import, as an upload does."""
        import_id = uuid.uuid4()
        options = parse_options(dict(step.options)).model_dump(mode="json", exclude_none=True)
        kind: SourceKind = step.source_kind
        async with tenant_session(self.tenant) as session:
            session.add(
                PmoImport(
                    id=import_id,
                    tenant_id=self.tenant,
                    project_id=project_id,
                    source_kind=kind,
                    profile_key=options.get("profile_key"),
                    options=options,
                    created_by=EVAL_USER,
                )
            )
            await session.flush()
            for role, path in step.files.items():
                key = f"{self.tenant}/pmo/{project_id}/{import_id}/{uuid.uuid4()}"
                digest = hashlib.sha256()
                with path.open("rb") as handle:
                    while chunk := handle.read(1024 * 1024):
                        digest.update(chunk)
                with path.open("rb") as handle:
                    await self.store.put_stream(key, handle, "application/octet-stream")
                file_role: FileRole = "attachments" if role == "attachments" else "primary"
                session.add(
                    PmoImportFile(
                        tenant_id=self.tenant,
                        project_id=project_id,
                        import_id=import_id,
                        role=file_role,
                        filename=path.name,
                        storage_key=key,
                        size_bytes=path.stat().st_size,
                        sha256=digest.hexdigest(),
                    )
                )
            await queue.enqueue(session, self.tenant, "pmo_import", import_id)
        return import_id

    async def _take(self, kind: JobKind) -> ClaimedJob | None:
        """Lease this tenant's next queued job of ``kind`` (never another tenant's)."""
        async with self.owner.begin() as conn:
            row = (
                await conn.execute(
                    text(
                        "update jobs set status = 'running', attempts = attempts + 1, "
                        "lease_until = now() + interval '15 minutes', updated_at = now() "
                        "where id = (select id from jobs where tenant_id = :t and kind = :k "
                        "and status = 'queued' and run_after <= now() "
                        "order by created_at, id limit 1 for update "
                        "skip locked) returning id, tenant_id, kind, ref_id, attempts"
                    ),
                    {"t": self.tenant, "k": kind},
                )
            ).one_or_none()
        if row is None:
            return None
        return ClaimedJob(row.id, row.tenant_id, kind, row.ref_id, row.attempts)

    async def _run_jobs(self, kind: JobKind) -> list[str]:
        """Run every queued job of ``kind``; the failures, as class names."""
        failures: list[str] = []
        while (job := await self._take(kind)) is not None:
            try:
                await HANDLERS[kind](job, self.ctx)
            except Exception as exc:  # the import or proposal is then reported as not done
                failures.append(f"{kind}: {type(exc).__name__}")
                await queue.fail(job, type(exc).__name__)
            else:
                await queue.complete(job)
        return failures

    async def _confirm_mapping(self, import_id: uuid.UUID) -> None:
        """Confirm the proposed column mapping, as the person who uploaded the file would."""
        async with tenant_session(self.tenant) as session:
            row = (
                await session.execute(select(PmoImport).where(PmoImport.id == import_id))
            ).scalar_one()
            proposal = row.mapping_proposal or {}
            stmt = pg_insert(PmoMapping).values(
                tenant_id=self.tenant,
                profile_key=proposal["profile_key"],
                mapping=proposal["mapping"],
                value_maps={},
                confirmed_by=EVAL_USER,
            )
            await session.execute(
                stmt.on_conflict_do_update(
                    index_elements=[PmoMapping.tenant_id, PmoMapping.profile_key],
                    set_={"mapping": stmt.excluded.mapping, "value_maps": stmt.excluded.value_maps},
                )
            )
            await session.execute(
                update(PmoImport)
                .where(PmoImport.id == import_id)
                .values(
                    status="queued",
                    mapping_proposal=None,
                    error_code=None,
                    finished_at=None,
                    report=None,
                )
            )
            await queue.enqueue(session, self.tenant, "pmo_import", import_id)

    async def _import_row(self, import_id: uuid.UUID) -> PmoImport:
        async with tenant_session(self.tenant) as session:
            return (
                await session.execute(select(PmoImport).where(PmoImport.id == import_id))
            ).scalar_one()

    async def run_import(self, step: SynthImport) -> ImportResult:
        import_id = await self.submit(self.projects[step.case], step)
        failures: list[str] = []
        row = await self._import_row(import_id)
        for _ in range(MAX_MAPPING_ROUNDS):
            failures += await self._run_jobs("pmo_import")
            row = await self._import_row(import_id)
            if row.status != "needs_mapping":
                break
            await self._confirm_mapping(import_id)
        return ImportResult(
            step.label,
            row.status,
            row.error_code,
            step.expected_report(),
            _report_counts(row.report, step.expected_report()),
            failures,
        )

    async def update_counts(self, case: str) -> int:
        async with tenant_session(self.tenant) as session:
            return int(
                (
                    await session.execute(
                        text("select count(*) from schedule_updates where project_id = :p"),
                        {"p": self.projects[case]},
                    )
                ).scalar_one()
            )

    async def propose(self, backend_name: str) -> list[str]:
        """Link proposals for every project: the rules, and with ``claude`` the model too."""
        if backend_name == "claude":
            return await self._run_jobs("pmo_propose_links")
        for project_id in self.projects.values():
            async with tenant_session(self.tenant) as session:
                await links.propose_by_rules(session, self.tenant, project_id)
        return []

    async def found_links(self) -> list[LinkKey]:
        by_project = {v: k for k, v in self.projects.items()}
        async with tenant_session(self.tenant) as session:
            result = await session.execute(
                text(
                    "select l.project_id, l.kind, l.basis, l.activity_code, ce.code as element, "
                    "m.mail_number, ur.record_number from pmo_links l "
                    "left join cost_elements ce on ce.id = l.cost_element_id "
                    "left join mail_items m on m.id = l.mail_id "
                    "left join unifier_records ur on ur.id = l.unifier_record_id"
                )
            )
            rows = result.all()
        found: list[LinkKey] = []
        for r in rows:
            ends = {
                "activity_cost_element": (r.activity_code, r.element),
                "mail_unifier": (r.mail_number, r.record_number),
                "unifier_cost_element": (r.record_number, r.element),
            }[r.kind]
            found.append((by_project[r.project_id], r.kind, r.basis, *ends))
        return found

    async def cleanup(self) -> None:
        """Remove the tenant's rows and objects (the owner role can delete audit rows)."""
        await purge_tenant(self.owner, self.store, self.tenant)


async def purge_tenant(owner: AsyncEngine, store: ObjectStore, tenant: uuid.UUID) -> None:
    """Delete everything of one eval tenant: projects (and what cascades from them), documents,
    audit rows, mappings, jobs and stored objects."""
    async with owner.begin() as conn:
        params = {"t": tenant}
        await conn.execute(text("delete from projects where tenant_id = :t"), params)
        for table in ("documents", "audit_events", "pmo_mappings", "jobs"):
            await conn.execute(text(f"delete from {table} where tenant_id = :t"), params)
    for key in await store.keys(f"{tenant}/"):
        await store.delete(key)


async def sweep_leftovers(owner: AsyncEngine, store: ObjectStore) -> list[uuid.UUID]:
    """Remove the tenants an earlier run left behind (it was killed before its cleanup): those
    with a project created by the eval user."""
    async with owner.connect() as conn:
        found = (
            await conn.execute(
                text("select distinct tenant_id from projects where created_by = :u"),
                {"u": EVAL_USER},
            )
        ).scalars()
        leftovers = list(found)
    for tenant in leftovers:
        await purge_tenant(owner, store, tenant)
    return leftovers


def check_target() -> None:
    """Refuse to run against anything but a development or test database: an explicit opt-in
    (``BINA_EVAL_DB_OK=1``), a saas edition, and a database on this machine or the compose
    network. The eval writes into that database and its object store."""
    if os.environ.get(OPT_IN_ENV) != "1":
        raise CaseError(
            f"refusing to run: this evaluation writes projects, jobs and objects into the "
            f"configured database. Set {OPT_IN_ENV}=1 to confirm it is a development or test one."
        )
    settings = get_settings()
    if settings.edition == "on_premise":
        raise CaseError("refusing to run with BINA_EDITION=on_premise (a customer's installation)")
    host = make_url(settings.database_owner_url).host or ""
    if host not in LOCAL_HOSTS:
        raise CaseError(f"refusing to run: the database host {host!r} is not local")


# --- The run -------------------------------------------------------------------------------


def _backend(name: str) -> ModelBackend:
    if name == "claude":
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
    return FakeBackend()


async def run_eval(
    backend_name: str, selected: CaseSet, backend: ModelBackend | None = None
) -> EvalResult:
    """Run ``selected`` in a tenant of its own and return what came of it. ``backend`` replaces
    the model of ``claude`` (a test scripts it)."""
    check_target()
    store = ObjectStore.from_settings(bucket=EVAL_BUCKET)
    owner = create_async_engine(get_settings().database_owner_url)
    ctx = WorkerContext(
        store=store,
        backends=FixedBackends(backend or _backend(backend_name)),
        directory=FakeDirectory({}),
        mailer=MemoryMailer(),
    )
    harness = Harness(owner, store, ctx)
    result = EvalResult()
    try:
        await store.ensure_bucket()
        for tenant in await sweep_leftovers(owner, store):
            print(f"removed the leftovers of an earlier run (tenant {tenant})")
        print(f"eval tenant {harness.tenant}")
        for case in selected.cases:
            await harness.add_project(case)
        for step in selected.imports:
            result.imports.append(await harness.run_import(step))
        for key, expected in selected.expected_updates.items():
            result.updates[key] = (expected, await harness.update_counts(key))
        result.notes += await harness.propose(backend_name)
        if selected.expected_links:
            result.links = score_links(
                (link_key(link) for link in selected.expected_links), await harness.found_links()
            )
    finally:
        await harness.cleanup()
        await owner.dispose()
        await store.aclose()
        await get_engine().dispose()
        get_engine.cache_clear()
    return result


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.0%}"


def print_result(result: EvalResult, selected: CaseSet) -> None:
    print(f"{'import':<34}{'status':<14}result")
    for item in result.imports:
        print(f"{item.label:<34}{item.status:<14}{'ok' if item.matches else 'DIFFERS'}")
        if not item.matches:
            print(f"    expected {item.expected}")
            print(f"    actual   {item.actual}")
            if item.error_code:
                print(f"    error {item.error_code}")
        for error in item.errors:
            print(f"    step raised {error}")
    for case, (expected, actual) in result.updates.items():
        print(
            f"schedule updates, {case}: expected {expected}, found {actual}"
            + ("" if expected == actual else "  DIFFERS")
        )
    for path in selected.unverified:
        print(f"{path.name}: {UNVERIFIED}")
    for note in result.notes:
        print(f"note: {note}")
    if result.links:
        print(
            f"\n{'link kind':<24}{'basis':<18}{'expected':>9}{'found':>7}{'correct':>9}"
            f"{'precision':>11}{'recall':>8}"
        )
        for score in result.links:
            print(
                f"{score.kind:<24}{score.basis:<18}{score.expected:>9}{score.found:>7}"
                f"{score.correct:>9}{_pct(score.precision):>11}{_pct(score.recall):>8}"
            )
    matched = sum(i.matches for i in result.imports)
    print(f"\nimports matching the truth table: {matched}/{len(result.imports)}")


def link_figures(result: EvalResult) -> dict[str, Any]:
    """The measured figures of a run, for a stored result: counts and rates only."""
    per_kind = [s for s in result.links if s.basis == ALL_BASES]
    expected = sum(s.expected for s in per_kind)
    found = sum(s.found for s in per_kind)
    correct = sum(s.correct for s in per_kind)
    return {
        "imports": len(result.imports),
        "imports_matching": sum(i.matches for i in result.imports),
        "counts_match": result.counts_match,
        "links_expected": expected,
        "links_found": found,
        "links_correct": correct,
        "link_recall": round(correct / expected, 4) if expected else None,
        "link_precision": round(correct / found, 4) if found else None,
        "links": {
            f"{s.kind}:{s.basis}": {"expected": s.expected, "found": s.found, "correct": s.correct}
            for s in result.links
        },
    }


async def provider_run(name: str, selected: CaseSet, yes: bool, *, default_set: bool = True) -> int:
    """The proposal job with one provider's model; stores the ``links`` result (no pass mark:
    passed unless a model call failed). With the owner's cases (``--cases-dir``) the figures
    are printed and nothing is stored."""
    calls = len(selected.cases) * ESTIMATED_MATCH_CALLS_PER_PROJECT
    opened = await providers.open_run(
        name,
        cases=len(selected.cases),
        input_tokens=calls * ESTIMATED_TOKENS_PER_MATCH[0],
        output_tokens=calls * ESTIMATED_TOKENS_PER_MATCH[1],
        yes=yes,
    )
    if isinstance(opened, int):
        return opened
    provider, backend = opened
    try:
        result = await run_eval("claude", selected, backend=backend)
    finally:
        await backend.aclose()
    print_result(result, selected)
    detail = {**link_figures(result), **providers.usage_figures(provider, backend)}
    expected, correct = detail["links_expected"], detail["links_correct"]
    score = Decimal(correct) / expected if expected else Decimal(0)
    passed = backend.failures == 0
    if not default_set:
        return providers.not_recorded_custom_set(passed)
    return await providers.finish_run(provider, "links", score, passed, detail)


async def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="evals.pmo.run")
    parser.add_argument(
        "--backend",
        choices=["fake", "claude"],
        default=None,
        help="fake (the default): link rules only, checks the plumbing and the import counts; "
        "claude: the proposal job too (the model's match), measures link accuracy. "
        "Records nothing.",
    )
    parser.add_argument(
        "--provider",
        default=None,
        help="the name of a configured AI provider: the proposal job with its model (it costs "
        "what the provider charges); records the links result",
    )
    parser.add_argument("--yes", action="store_true", help="with --provider: do not ask")
    parser.add_argument("--cases-dir", type=Path, default=None, help="the owner's own case files")
    args = parser.parse_args(argv)
    if args.provider is not None and args.backend is not None:
        print("error: --provider and --backend cannot be used together", file=sys.stderr)
        return 2
    backend_name = args.backend or "fake"
    try:
        if backend_name == "claude":
            _backend("claude")  # fail early without a key
        with tempfile.TemporaryDirectory(prefix="bina-pmo-eval-") as tmp:
            selected = build_case_set(synthetic_project(SEED, Path(tmp)), args.cases_dir)
            if args.provider is not None:
                return await provider_run(
                    args.provider, selected, args.yes, default_set=args.cases_dir is None
                )
            if backend_name == "fake":
                print(f"*** {FAKE_BANNER} ***\n")
            result = await run_eval(backend_name, selected)
    except CaseError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print_result(result, selected)
    return 0 if result.counts_match else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
