"""The demo company, seeded through the product's own functions (spec section 12, rulings F12,
F13, F26).

``seed`` fills the company "Demo — Wadi Al-Noor Contracting" from the demo pack
(``app.demo.pack.build_demo_pack``), every step as ``demo-admin`` through the same service
functions the API uses, in-process (no HTTP):

1. the tenant: created when ``platform_settings.demo_tenant_id`` is empty (with the id the users
   file names, if any), else the stored one; ``demo_seed_day`` and ``demo_seed`` are stored at
   once, so the worker's scripted demo backend answers from this pack (ruling F6);
2. a development licence (pooled, 5 seats, notices, PMO and tender analysis) and seats for the
   admin and the planner (the viewer needs none), checked against the ``Directory``;
3. the two projects with their contract roles; the contractor's PMO settings (currency, own
   organisation, Oracle Fusion and its ERP project) before any ERP import;
4. each project's contract with its Particular and General Conditions, the register reading
   started and waited for, every proposed duty with a period confirmed (one without, such as
   "as soon as practicable", cannot be confirmed as read and stays for review);
5. the contractor's imports through ``create_import``, one after the other, each waited for
   until ``done`` (a stop at ``needs_mapping`` confirms the proposed mapping and goes on): six
   P6 updates (the first is the baseline), the Aconex register with its PDFs, the Unifier
   change orders and the three Fusion exports; then the developer's own six P6 updates;
   The developer's escrow account follows (``escrow``): five stages set from the schedule's
   expected progress, certificates for stages 1 to 3, stages 1 and 2 drawn and paid, stage 3
   ready to draw; then price escalation on both projects (``escalation``): four library
   series of demo figures, AR-P1 over its threshold and C2-MARINE within it;
6. the link proposals waited for (the rules and the model's step) and every proposed link
   confirmed;
7. the letters filed against each main contract and read; every event they propose confirmed,
   the other side's Notice of Claim from the awareness date it states, so NBC-0112 shows as
   late (a watching clock with a positive ``late_by_days``) and, on the developer project,
   each such notice opens a claim (NBC-0112 claims 45 days, NBC-0127 12);
8. the demo tender on the developer project (``app.demo.pack``), through the
   tender API's own functions: the market price list uploaded to the rate library; the two
   earlier tenders entered (BOQ, their one bidder and its priced BOQ) and awarded, which adds
   their rates to the library as history; then "Main works — Phase 1": its conditions and
   specification stored and attached, its BOQ imported, the three bidders added with their
   covering letters and priced BOQs and their technical scores, the status set to evaluating,
   the levelling rules run, and the tender check and each bid's analysis queued and waited for
   (the scripted backend answers them). The award recommendation is left for the person to ask.

The worker runs the jobs. ``drain`` (tests) runs this tenant's due jobs in-process before each
wait (``in_process_drain``); without it the seed polls until the worker container has finished
each step (10 minutes at most per step).

``seed`` refuses when the demo company already has projects ("already seeded, use reset").
``reset`` wipes the demo company's rows and files (``app.demo.wipe``) and seeds the same tenant
id again, so the Keycloak demo users, who carry that id, stay valid (ruling F13).

``--users-json`` (written by ``python -m app.platform demo-users``, Task 6) holds the Keycloak
user ids of the three demo users, and the tenant id they carry when it was made first::

    {"tenant_id": "<uuid, optional>", "admin": "<sub>", "planner": "<sub>", "viewer": "<sub>"}
"""

import asyncio
import json
import time
import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from io import BytesIO
from typing import Any, cast

from fastapi import UploadFile
from sqlalchemy import select, text
from sqlalchemy import update as sql_update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine
from starlette.datastructures import Headers

from app.auth import CurrentUser
from app.config import Settings
from app.db import tenant_session
from app.demo.pack import BP_TYPE as UNIFIER_BP_TYPE
from app.demo.pack import (
    CONTRACTOR,
    DEMO_SEED,
    DEVELOPER,
    ERP_PROJECT,
    ESCALATION_AR_P1,
    ESCALATION_C2,
    ESCALATION_NOTE,
    ESCALATION_SERIES,
    ESCALATION_SOURCE,
    ESCALATION_UNIT,
    ESCROW_BANK,
    ESCROW_CERTIFIER,
    ESCROW_DRAWS,
    ESCROW_LAST4,
    ESCROW_LICENCE,
    ESCROW_LICENCE_AGE_DAYS,
    ESCROW_READY_CERTIFICATE_AGE,
    ESCROW_SELLABLE_VALUE,
    ESCROW_STAGES,
    FUSION_PROFILES,
    OWN_ORGANISATION,
    PROJECTS,
    TENDER_FRONT,
    TENDER_PROJECT,
    DemoFile,
    DemoPack,
    DemoTender,
    EscalationStory,
    EscrowRelease,
    ProjectKey,
    build_demo_pack,
    escalation_base_month,
    escalation_period_months,
    escrow_certificate_pdf,
    escrow_evidence_png,
    escrow_money_files,
    escrow_plan,
)
from app.demo.wipe import WipeReport, wipe_tenant
from app.directory import Directory, DirectoryUser
from app.documents.intake import discard_object, ingest_pdf
from app.documents.storage import ObjectStore
from app.escalation import library as escalation_library
from app.escalation import periods as escalation_periods
from app.escalation import setup as escalation_setup
from app.escalation.schemas import ContractIn as EscalationContractIn
from app.escalation.schemas import ItemIn, PeriodIn, SeriesIn, ValueIn
from app.escrow import draws as escrow_draws
from app.escrow import ledger as escrow_ledger
from app.escrow import setup as escrow_setup
from app.escrow.files import store_file
from app.escrow.models import EscrowDraw
from app.escrow.money import suggest_matches
from app.escrow.progress import expected_progress
from app.escrow.schemas import (
    AccountIn,
    CertificateIn,
    DrawChange,
    DrawIn,
    EvidenceIn,
    StageIn,
)
from app.licensing import keys, seats
from app.notices import clocks, letters
from app.notices import register as notice_register
from app.notices.models import NoticeDuty, PossibleEvent, Register
from app.platform.dev_licence import install_dev_licence
from app.platform.events import record_platform_event_now
from app.pmo import api as pmo_api
from app.pmo.links import proposal_state
from app.pmo.links_api import IdsIn, confirm_links
from app.pmo.models import PmoLink
from app.pmo.settings import PmoSettingsIn, put_pmo_settings
from app.projects.models import Letter
from app.projects.router import (
    ContractIn,
    DocumentRoleIn,
    ProjectIn,
    attach_document,
    create_contract,
    create_project,
)
from app.tenders import agent_api
from app.tenders import api as tenders_api
from app.tenders import market as market_api
from app.tenders.agent import TURN_RUNNING
from app.tenders.agent_models import AgentMessage, AgentReview
from app.tenders.agent_review import review_state
from app.tenders.ai_jobs import RUNNING, shown
from app.tenders.models import MarketSignalRun, TenderAiRun
from app.worker.ai_jobs import shown_status
from app.worker.handlers import HANDLERS, WorkerContext
from app.worker.main import run_job
from app.worker.queue import ClaimedJob, JobKind

DEMO_COMPANY = "Demo — Wadi Al-Noor Contracting"
DEMO_COUNTRY = "SA"
DEMO_SEATS = 5
DEMO_MODULES = ("notices_claims", "pmo", "tender_analysis", "offplan_escrow", "price_escalation")
LICENCE_DAYS = 365
# The two messages put to the demo tender's agent, in one conversation: the first is answered from
# the levelling, the past rates and the calculator; the second ends with a proposed risk check.
DEMO_AGENT_MESSAGES = (
    "How do the bids compare, and how do their rates sit against our past tenders?",
    "Please check Gulf Horizon Builders' covering letter for risks.",
)
STEP_TIMEOUT_SECONDS = 600.0
POLL_SECONDS = 2.0
MAX_MAPPING_ROUNDS = 3
ADMIN_EMAIL = "demo-admin@manara.local"
ADMIN_ROLES = frozenset({"admin", "contracts_manager"})
PROJECT_CODES: Mapping[ProjectKey, str] = {"contractor": "C2-MARINE", "developer": "AR-P1"}
CONTRACT_TITLES: Mapping[ProjectKey, str] = {
    "contractor": "Main contract — Package C2 Marine Works and Villas",
    "developer": "Main contract — Al-Rimal Residences Phase 1",
}
ALREADY_SEEDED = "The demo company is already seeded, use reset."
RESET_ACTOR = "demo-reset"  # the platform log's actor for the reset's wipe

Drain = Callable[[], Awaitable[None]]


class SeedError(Exception):
    """The seed cannot go on; the message is safe to show (no secrets, no document text)."""


class AlreadySeededError(SeedError):
    def __init__(self) -> None:
        super().__init__(ALREADY_SEEDED)


@dataclass(frozen=True)
class DemoUsers:
    """The Keycloak user ids (``sub``) of the three demo users, and the tenant id they carry."""

    admin: str
    planner: str
    viewer: str
    tenant_id: uuid.UUID | None = None

    @classmethod
    def from_json(cls, raw: str) -> "DemoUsers":
        try:
            data = json.loads(raw)
        except ValueError:
            raise SeedError("The users file is not JSON.") from None
        if not isinstance(data, dict):
            raise SeedError("The users file must be a JSON object.")
        ids = {}
        for name in ("admin", "planner", "viewer"):
            value = data.get(name)
            if not isinstance(value, str) or not value.strip():
                raise SeedError(f"The users file needs a user id for {name!r}.")
            ids[name] = value.strip()
        tenant = data.get("tenant_id")
        try:
            tenant_id = None if tenant in (None, "") else uuid.UUID(str(tenant))
        except ValueError:
            raise SeedError("The users file's tenant_id is not a UUID.") from None
        return cls(ids["admin"], ids["planner"], ids["viewer"], tenant_id)

    def directory_users(self) -> list[DirectoryUser]:
        """The three users as the directory lists them (spec 12.1: their roles)."""
        return [
            DirectoryUser(self.admin, "Demo Admin", ADMIN_EMAIL, ADMIN_ROLES),
            DirectoryUser(
                self.planner,
                "Demo Planner",
                "demo-planner@manara.local",
                frozenset({"project_user"}),
            ),
            DirectoryUser(
                self.viewer, "Demo Viewer", "demo-viewer@manara.local", frozenset({"viewer"})
            ),
        ]


def _turn_done(status: str, code: str | None) -> bool:
    """Whether an agent turn has answered; a turn that ended otherwise, or whose job died
    (``failed``, from ``shown_status``), stops the seed at once instead of at the timeout."""
    if status in ("error", "incomplete", "failed"):
        raise SeedError(f"The tender agent's turn failed ({code or status}).")
    return status == "done"


@dataclass
class SeedReport:
    tenant_id: uuid.UUID
    projects: dict[str, uuid.UUID] = field(default_factory=dict)
    imports: int = 0
    developer_updates: int = 0
    escrow_draws: int = 0
    duties_confirmed: int = 0
    links_confirmed: int = 0
    events_confirmed: int = 0
    tender_id: uuid.UUID | None = None  # the demo tender "Main works — Phase 1"
    wiped: WipeReport | None = None


def _add_months(day: date, n: int) -> date:
    total = day.year * 12 + (day.month - 1) + n
    month = total % 12 + 1
    year = total // 12
    return date(year, month, min(day.day, 28))


# --- waiting on the worker ---------------------------------------------------------------


async def _wait(
    what: str,
    finished: Callable[[], Awaitable[bool]],
    drain: Drain | None,
    timeout: float,
) -> None:
    """Return once ``finished()``; run ``drain`` first when given (it leaves nothing due, so an
    unfinished step after it is a failure), else poll the worker's progress until ``timeout``."""
    deadline = time.monotonic() + timeout
    while True:
        if drain is not None:
            await drain()
        if await finished():
            return
        if drain is not None:
            raise SeedError(f"{what} did not finish.")
        if time.monotonic() >= deadline:
            raise SeedError(f"{what} did not finish within {timeout:.0f} seconds.")
        await asyncio.sleep(POLL_SECONDS)


def in_process_drain(owner_engine: AsyncEngine, ctx: WorkerContext, tenant_id: uuid.UUID) -> Drain:
    """A ``drain`` that runs the tenant's due jobs in this process, as the worker would, until
    none is due (tests). Only this tenant's jobs are taken, leased as ``claim_next_job`` does."""

    async def take() -> ClaimedJob | None:
        async with owner_engine.begin() as conn:
            row = (
                await conn.execute(
                    text(
                        "update jobs set status = 'running', attempts = attempts + 1, "
                        "lease_until = now() + interval '15 minutes', updated_at = now() "
                        "where id = (select id from jobs where tenant_id = :t "
                        "and kind = any(:kinds) and status = 'queued' and run_after <= now() "
                        "order by run_after, created_at, id limit 1 for update skip locked) "
                        "returning id, tenant_id, kind, ref_id, attempts"
                    ),
                    {"t": tenant_id, "kinds": list(HANDLERS)},
                )
            ).one_or_none()
        if row is None:
            return None
        return ClaimedJob(row.id, row.tenant_id, cast(JobKind, row.kind), row.ref_id, row.attempts)

    async def drain() -> None:
        while (job := await take()) is not None:
            await run_job(job, ctx)

    return drain


# --- the tenant --------------------------------------------------------------------------


async def demo_tenant_id(owner_engine: AsyncEngine) -> uuid.UUID | None:
    async with owner_engine.connect() as conn:
        found = await conn.scalar(text("select demo_tenant_id from platform_settings where id = 1"))
    return None if found is None else uuid.UUID(str(found))


async def _claim_tenant(
    owner_engine: AsyncEngine, users: DemoUsers, today: date, seed_number: int
) -> uuid.UUID:
    """The demo tenant to seed (created when there is none), its seed day and number stored."""
    async with owner_engine.begin() as conn:
        stored = await conn.scalar(
            text("select demo_tenant_id from platform_settings where id = 1 for update")
        )
        tenant_id = None if stored is None else uuid.UUID(str(stored))
        if tenant_id is not None:
            if users.tenant_id is not None and users.tenant_id != tenant_id:
                raise SeedError(
                    "The users file names another tenant than the demo company's; "
                    "make the demo users again."
                )
            has_projects = await conn.scalar(
                text("select exists (select 1 from projects where tenant_id = :t)"),
                {"t": tenant_id},
            )
            if has_projects:
                raise AlreadySeededError
        elif users.tenant_id is not None:
            await _check_adoptable(conn, users.tenant_id)
            tenant_id = users.tenant_id
        else:
            tenant_id = uuid.uuid4()
        await conn.execute(
            text(
                "insert into tenants (id, name, country) values (:i, :n, :c) "
                "on conflict (id) do nothing"
            ),
            {"i": tenant_id, "n": DEMO_COMPANY, "c": DEMO_COUNTRY},
        )
        await conn.execute(
            text(
                "update platform_settings set demo_tenant_id = :t, demo_seed_day = :d, "
                "demo_seed = :s, updated_by = :u, updated_at = now() where id = 1"
            ),
            {"t": tenant_id, "d": today, "s": seed_number, "u": "demo-seed"},
        )
    return tenant_id


async def _check_adoptable(conn: AsyncConnection, tenant_id: uuid.UUID) -> None:
    """Refuse to make the users file's tenant the demo company unless it is a new id, or an
    empty tenant made for the demo: a customer's company or the Platform tenant would get the
    scripted AI and be wiped by the next reset."""
    row = (
        await conn.execute(
            text(
                "select t.name, "
                "exists (select 1 from projects p where p.tenant_id = t.id) as has_projects, "
                "t.id = (select platform_tenant_id from platform_settings where id = 1) "
                "as is_platform from tenants t where t.id = :t"
            ),
            {"t": tenant_id},
        )
    ).one_or_none()
    if row is None:
        return
    if row.is_platform:
        raise SeedError("The users file names the Platform tenant; it cannot be the demo company.")
    if row.name != DEMO_COMPANY:
        raise SeedError(
            "The users file names an existing company that is not the demo company; "
            "make the demo users again."
        )
    if row.has_projects:
        raise SeedError(
            "The users file names a demo company that already has projects but is not the "
            "stored demo company; wipe it first or make the demo users again."
        )


async def _check_users(owner_engine: AsyncEngine, users: DemoUsers) -> uuid.UUID | None:
    """The stored demo tenant, after checking the users file's tenant agrees with it."""
    stored = await demo_tenant_id(owner_engine)
    if stored is not None and users.tenant_id is not None and users.tenant_id != stored:
        raise SeedError(
            "The users file names another tenant than the demo company's; "
            "make the demo users again."
        )
    return stored


async def _check_wipeable(owner_engine: AsyncEngine, tenant_id: uuid.UUID) -> None:
    """Refuse to wipe the stored demo tenant unless it is the demo company and not the Platform
    tenant: the wipe trusts a bare pointer in ``platform_settings``."""
    async with owner_engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "select t.name, t.id = s.platform_tenant_id as is_platform "
                    "from platform_settings s left join tenants t on t.id = :t where s.id = 1"
                ),
                {"t": tenant_id},
            )
        ).one()
    if row.is_platform:
        raise SeedError("The stored demo company is the Platform tenant; nothing was wiped.")
    if row.name != DEMO_COMPANY:
        raise SeedError(
            "The stored demo company is not named as the demo company; nothing was wiped."
        )


# --- the steps ---------------------------------------------------------------------------


def _morning(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, 9, tzinfo=UTC)


def _typed_upload(filename: str, data: bytes, content_type: str) -> UploadFile:
    return UploadFile(
        BytesIO(data),
        size=len(data),
        filename=filename,
        headers=Headers({"content-type": content_type}),
    )


def _upload(file: DemoFile) -> UploadFile:
    return UploadFile(
        BytesIO(file.data),
        size=len(file.data),
        filename=file.filename,
        headers=Headers({"content-type": "application/octet-stream"}),
    )


@dataclass(frozen=True)
class _ImportStep:
    """One ``create_import`` upload: the source kind, its files and its options."""

    source_kind: str
    file: DemoFile
    attachments: DemoFile | None = None
    profile_key: str | None = None
    is_baseline: str | None = None
    bp_type: str | None = None
    bp_category: str | None = None


@dataclass
class _Seeder:
    store: ObjectStore
    directory: Directory
    users: DemoUsers
    pack: DemoPack
    user: CurrentUser
    drain: Drain | None
    timeout: float
    report: SeedReport
    projects: dict[ProjectKey, uuid.UUID] = field(default_factory=dict)
    contracts: dict[ProjectKey, uuid.UUID] = field(default_factory=dict)

    async def wait(self, what: str, finished: Callable[[], Awaitable[bool]]) -> None:
        await _wait(what, finished, self.drain, self.timeout)

    async def seats(self) -> None:
        async with tenant_session(self.user.tenant_id) as session:
            for user_id in (self.users.admin, self.users.planner):
                try:
                    await seats.assign(session, self.user, self.directory, user_id, "pooled")
                except seats.SeatError as exc:
                    raise SeedError(f"A demo user could not get a seat ({exc.code}).") from None

    async def create_projects(self) -> None:
        for project in PROJECTS:
            created = await create_project(
                ProjectIn(
                    name=project.name,
                    code=PROJECT_CODES[project.key],
                    contract_role=project.contract_role,
                ),
                self.user,
            )
            self.projects[project.key] = created.id
            self.report.projects[project.key] = created.id
            await put_pmo_settings(
                created.id,
                PmoSettingsIn(
                    currency=project.currency,
                    own_organisation=OWN_ORGANISATION if project.key == CONTRACTOR else None,
                    erp_system=project.erp_system,
                    erp_project_ref=ERP_PROJECT if project.erp_system else None,
                ),
                self.user,
            )

    async def contracts_and_registers(self) -> None:
        for key, project_id in self.projects.items():
            contract = await create_contract(
                project_id,
                ContractIn(
                    title=CONTRACT_TITLES[key],
                    form="fidic_2017_red",
                    governing_language="en",
                    governing_law="SA",
                ),
                self.user,
            )
            self.contracts[key] = contract.id
            for doc in self.pack.contracts[key]:
                document_id = await self._store_pdf(doc.title, "contract", doc.pdf())
                await attach_document(
                    contract.id, document_id, DocumentRoleIn(role=doc.role), self.user
                )
        for key, contract_id in self.contracts.items():
            async with tenant_session(self.user.tenant_id) as session:
                started = await notice_register.start_extraction(session, self.user, contract_id)
                register_id = started.id
            await self.wait(f"Reading the {key} contract's register", self._read(register_id))
            await self._confirm_duties(register_id)

    async def _store_pdf(self, title: str, kind: str, data: bytes) -> uuid.UUID:
        stored: str | None = None
        try:
            async with tenant_session(self.user.tenant_id) as session:
                document = await ingest_pdf(session, self.store, self.user, title, kind, data)
                stored = document.storage_key
                return document.id
        except BaseException:
            if stored is not None:  # the commit failed after the object was stored
                await discard_object(self.store, stored)
            raise

    def _read(self, register_id: uuid.UUID) -> Callable[[], Awaitable[bool]]:
        async def finished() -> bool:
            async with tenant_session(self.user.tenant_id) as session:
                row = await session.get(Register, register_id)
                assert row is not None
                status, code = await notice_register.effective_status(session, row)
            if status == "failed":
                raise SeedError(f"A register reading failed ({code}).")
            return status != "reading"

        return finished

    async def _confirm_duties(self, register_id: uuid.UUID) -> None:
        async with tenant_session(self.user.tenant_id) as session:
            ids = list(
                (
                    await session.execute(
                        select(NoticeDuty.id)
                        .where(NoticeDuty.register_id == register_id)
                        .where(NoticeDuty.status == "proposed")
                        .order_by(NoticeDuty.clause_ref, NoticeDuty.id)
                    )
                ).scalars()
            )
            confirmed = 0
            for duty_id in ids:
                try:
                    await notice_register.confirm_duty(session, self.user, duty_id)
                except notice_register.DutyDecisionError as exc:
                    # A duty with no fixed period ("as soon as practicable") cannot be confirmed
                    # as read: it stays for a person to review, as it would after a real reading.
                    if exc.code != "invalid_period":
                        raise SeedError(f"A duty could not be confirmed ({exc.code}).") from None
                else:
                    confirmed += 1
        if not confirmed:
            raise SeedError("A register reading proposed no duty to confirm.")
        self.report.duties_confirmed += confirmed

    def _pmo_imports(self) -> list[_ImportStep]:
        """The contractor's imports, in order."""
        pack = self.pack
        steps = [
            _ImportStep("p6_xer", update, is_baseline="true" if n == 0 else None)
            for n, update in enumerate(pack.p6_updates)
        ]
        steps.append(_ImportStep("aconex", pack.aconex_register, attachments=pack.aconex_zip))
        steps.append(
            _ImportStep(
                "unifier", pack.unifier, bp_type=UNIFIER_BP_TYPE, bp_category="change_order"
            )
        )
        steps += [_ImportStep("erp", pack.fusion[key], profile_key=key) for key in FUSION_PROFILES]
        return steps

    async def developer_imports(self) -> None:
        """The developer project's P6 updates (the first is the baseline), one after the other:
        the schedule its claims' activities are read against."""
        for n, update in enumerate(self.pack.developer_p6_updates):
            created = await pmo_api.create_import(
                project_id=self.projects[DEVELOPER],
                user=self.user,
                store=self.store,
                source_kind="p6_xer",
                file=_upload(update),
                attachments=None,
                profile_key=None,
                is_baseline="true" if n == 0 else None,
                bp_type=None,
                bp_category=None,
            )
            await self._finish_import(created.import_id, "The developer's P6 import")
            self.report.developer_updates += 1

    async def escrow(self) -> None:
        """The developer project's escrow account (``app.demo.pack``): five stages whose
        thresholds follow the schedule's latest expected progress, the engineer's certificates
        for stages 1 to 3 (small generated PDFs), stages 1 and 2 drawn with a photograph as
        evidence and paid, stage 3 left ready to draw. Everything goes through the escrow
        services; the draws' dates are then set to fixed days before ``today``."""
        project_id = self.projects[DEVELOPER]
        today = self.pack.today
        scope = [code for code, _ in self.pack.developer_schedule[-1].wbs[1:]]
        async with tenant_session(self.user.tenant_id) as session:
            account = await escrow_setup.save_account(
                session,
                self.user,
                project_id,
                AccountIn(
                    licence_number=ESCROW_LICENCE,
                    licence_date=today - timedelta(days=ESCROW_LICENCE_AGE_DAYS),
                    bank_name=ESCROW_BANK,
                    account_last4=ESCROW_LAST4,
                    sellable_value=ESCROW_SELLABLE_VALUE,
                    scope_wbs=scope,
                ),
            )
            expected = (await expected_progress(session, account)).total.expected_pct
            if expected is None:
                raise SeedError("The developer schedule gave no expected progress for escrow.")
            try:
                plan = escrow_plan(expected)
            except ValueError as exc:
                raise SeedError(str(exc)) from None
            stages = await escrow_setup.save_stages(
                session,
                self.user,
                account,
                [
                    StageIn(
                        name=name,
                        threshold_pct=threshold,
                        release_kind="cumulative_share",
                        release_share_pct=share,
                    )
                    for (name, share), threshold in zip(ESCROW_STAGES, plan.thresholds, strict=True)
                ],
            )
            ages = [story.certificate_age for story in ESCROW_DRAWS] + [
                ESCROW_READY_CERTIFICATE_AGE
            ]
            certificates = []
            for stage, certified, age in zip(stages, plan.certified, ages, strict=False):
                issued_on = today - timedelta(days=age)
                pdf = escrow_certificate_pdf(stage.name, certified, issued_on)
                file = await store_file(
                    session,
                    self.store,
                    self.user,
                    project_id,
                    "certificate",
                    _typed_upload(f"certificate-{stage.position}.pdf", pdf, "application/pdf"),
                )
                certificates.append(
                    await escrow_setup.add_certificate(
                        session,
                        self.user,
                        account,
                        CertificateIn(
                            issued_on=issued_on,
                            issued_by=ESCROW_CERTIFIER,
                            certified_pct=certified,
                            file_id=file.id,
                        ),
                    )
                )
            certificate_ids = [c.id for c in certificates]
            stage_ids = [s.id for s in stages]

        releases: list[EscrowRelease] = []
        for story in ESCROW_DRAWS:
            index = story.stage - 1
            async with tenant_session(self.user.tenant_id) as session:
                account = await escrow_setup.require_account(session, project_id)
                photo = await store_file(
                    session,
                    self.store,
                    self.user,
                    project_id,
                    "evidence",
                    _typed_upload(
                        f"site-photo-stage-{story.stage}.png",
                        escrow_evidence_png(story.stage),
                        "image/png",
                    ),
                )
                draw = await escrow_draws.create_draw(
                    session,
                    self.user,
                    account,
                    DrawIn(
                        stage_id=stage_ids[index],
                        collected_to_date=story.collected,
                        collected_as_of=today - timedelta(days=story.created_age),
                        certificate_ids=[certificate_ids[index]],
                        evidence=[EvidenceIn(file_id=photo.id)],
                    ),
                )
                draw_id, amount = draw.id, draw.requested_amount
            for status in ("submitted", "approved", "paid"):
                async with tenant_session(self.user.tenant_id) as session:
                    await escrow_draws.change_draw(
                        session,
                        self.user,
                        draw_id,
                        DrawChange(status=status, amount_paid=amount if status == "paid" else None),
                    )
            at = {
                name: _morning(today - timedelta(days=age))
                for name, age in (
                    ("created_at", story.created_age),
                    ("submitted_at", story.submitted_age),
                    ("approved_at", story.approved_age),
                    ("paid_at", story.paid_age),
                )
            }
            async with tenant_session(self.user.tenant_id) as session:
                await session.execute(
                    sql_update(EscrowDraw)
                    .where(EscrowDraw.id == draw_id)
                    .values(**at, updated_at=at["paid_at"])
                )
            self.report.escrow_draws += 1
            releases.append(
                EscrowRelease(today - timedelta(days=story.paid_age), amount, len(releases) + 1)
            )
        await self._escrow_money(plan.certified[-1], releases)

    async def escalation(self) -> None:
        """Price escalation on both projects (``app.demo.pack``): four library series of demo
        figures, then AR-P1's setup (12 periods, over its threshold) and C2-MARINE's (6 periods,
        within it). Everything goes through the escalation services. A steel month that was
        revised is saved provisional first and then final, as it happens in real life."""
        series_ids: dict[str, uuid.UUID] = {}
        async with tenant_session(self.user.tenant_id) as session:
            for story in ESCALATION_SERIES:
                series = await escalation_library.save_series(
                    session,
                    self.user,
                    None,
                    SeriesIn(
                        name_en=story.name_en,
                        name_ar=story.name_ar,
                        country="SA",
                        source=ESCALATION_SOURCE,
                        unit=ESCALATION_UNIT,
                    ),
                )
                series_ids[story.key] = series.id
                rows = self.pack.escalation_values[story.key]
                first = [
                    ValueIn(
                        month=month,
                        value=earlier if earlier is not None else value,
                        status="provisional" if earlier is not None else status,
                        note=ESCALATION_NOTE,
                    )
                    for month, value, status, earlier in rows
                ]
                await escalation_library.save_values(
                    session, self.user, series.id, first, source="manual"
                )
                final = [
                    ValueIn(month=month, value=value, status="final", note=ESCALATION_NOTE)
                    for month, value, _, earlier in rows
                    if earlier is not None
                ]
                if final:
                    await escalation_library.save_values(
                        session, self.user, series.id, final, source="manual"
                    )
        for key, setup in ((DEVELOPER, ESCALATION_AR_P1), (CONTRACTOR, ESCALATION_C2)):
            await self._escalation_setup(self.projects[key], setup, series_ids)

    async def _escalation_setup(
        self, project_id: uuid.UUID, story: EscalationStory, series_ids: Mapping[str, uuid.UUID]
    ) -> None:
        today = self.pack.today
        months = escalation_period_months(story, today)
        async with tenant_session(self.user.tenant_id) as session:
            contract = await escalation_setup.save_contract(
                session,
                self.user,
                project_id,
                EscalationContractIn(
                    currency="SAR",
                    contract_value=story.contract_value,
                    completion_date=_add_months(today, story.completion_months),
                    base_month=escalation_base_month(story, today),
                    fixed_portion=story.fixed,
                    items=[
                        ItemIn(series_id=series_ids[key], weight=weight)
                        for key, weight in story.weights
                    ],
                    threshold_pct=story.threshold_pct,
                    threshold_mode=story.threshold_mode,
                    cap_pct=story.cap_pct,
                ),
            )
            await escalation_periods.save_periods(
                session,
                self.user,
                contract,
                [
                    PeriodIn(month=month, amount=amount)
                    for month, amount in zip(months, story.amounts, strict=True)
                ],
            )

    async def _escrow_money(self, certified: Decimal, releases: list[EscrowRelease]) -> None:
        """The unit list, 14 months of buyers' payments and the bank statement go in through the
        escrow import; the statement's two outgoing lines are then confirmed against the paid
        draws (by the suggested match), which audits them."""
        project_id = self.projects[DEVELOPER]
        try:
            files = escrow_money_files(self.pack.today, self.pack.seed, certified, releases)
        except ValueError as exc:
            raise SeedError(str(exc)) from None
        for key, file in zip(
            ("escrow_units", "escrow_payments", "escrow_statement"), files, strict=True
        ):
            created = await pmo_api.create_import(
                project_id=project_id,
                user=self.user,
                store=self.store,
                source_kind="escrow",
                file=_upload(file),
                attachments=None,
                profile_key=key,
                is_baseline=None,
                bp_type=None,
                bp_category=None,
            )
            await self._finish_import(created.import_id, f"The {key} import")
        async with tenant_session(self.user.tenant_id) as session:
            account = await escrow_setup.require_account(session, project_id)
            found = await suggest_matches(session, account)
            if len(found) != len(releases):
                raise SeedError("The statement's releases did not match the paid draws.")
            for match in found:
                await escrow_ledger.match_line(session, self.user, match.line_id, match.draw_id)

    async def imports(self) -> None:
        project_id = self.projects[CONTRACTOR]
        for step in self._pmo_imports():
            created = await pmo_api.create_import(
                project_id=project_id,
                user=self.user,
                store=self.store,
                source_kind=step.source_kind,
                file=_upload(step.file),
                attachments=None if step.attachments is None else _upload(step.attachments),
                profile_key=step.profile_key,
                is_baseline=step.is_baseline,
                bp_type=step.bp_type,
                bp_category=step.bp_category,
            )
            await self._finish_import(created.import_id, f"The {step.source_kind} import")
            self.report.imports += 1

    async def _finish_import(self, import_id: uuid.UUID, what: str) -> None:
        async def finished() -> bool:
            view = await pmo_api.get_import(import_id, self.user)
            if view.status == "failed":
                raise SeedError(f"{what} failed ({view.error_code}).")
            return view.status in ("done", "needs_mapping")

        for _ in range(MAX_MAPPING_ROUNDS):
            await self.wait(what, finished)
            view = await pmo_api.get_import(import_id, self.user)
            if view.status == "done":
                return
            proposal = view.mapping_proposal or {}
            mapping = {k: v for k, v in dict(proposal.get("mapping") or {}).items() if v}
            await pmo_api.confirm_mapping(import_id, pmo_api.MappingIn(mapping=mapping), self.user)
        raise SeedError(f"{what} kept asking for its column mapping.")

    async def links(self) -> None:
        for key, project_id in self.projects.items():

            async def proposed(project_id: uuid.UUID = project_id) -> bool:
                async with tenant_session(self.user.tenant_id) as session:
                    state = await proposal_state(session, project_id)
                if state.ai_unavailable:
                    raise SeedError(f"Proposing links failed ({state.ai_error}).")
                return not state.proposing

            await self.wait(f"Proposing the {key} project's links", proposed)
            async with tenant_session(self.user.tenant_id) as session:
                ids = list(
                    (
                        await session.execute(
                            select(PmoLink.id)
                            .where(PmoLink.project_id == project_id)
                            .where(PmoLink.status == "proposed")
                            .order_by(PmoLink.id)
                        )
                    ).scalars()
                )
            if ids:
                confirmed = await confirm_links(project_id, IdsIn(ids=ids), self.user)
                self.report.links_confirmed += confirmed.confirmed

    async def letters(self) -> None:
        for letter in self.pack.letters:
            async with tenant_session(self.user.tenant_id) as session:
                filed, document = await letters.file_letter(
                    session,
                    self.store,
                    self.user,
                    self.projects[letter.project],
                    None,
                    letter.title,
                    letter.pdf,
                )
                letter_id = filed.id
            await self.wait(f"Reading letter {letter.mail_number}", self._letter_read(letter_id))
            await self._confirm_events(letter_id, letter.mail_number)

    def _letter_read(self, letter_id: uuid.UUID) -> Callable[[], Awaitable[bool]]:
        async def finished() -> bool:
            async with tenant_session(self.user.tenant_id) as session:
                row = await session.get(Letter, letter_id)
                assert row is not None
                status, code = await letters.effective_status(session, row)
            if status == "failed":
                raise SeedError(f"A letter reading failed ({code}).")
            return status == "done"

        return finished

    async def _confirm_events(self, letter_id: uuid.UUID, mail_number: str) -> None:
        """Confirm the letter's proposed events; the other side's own notice from the awareness
        date the letter states (the start the person enters, so its lateness shows)."""
        aware = {
            e.kind: e.aware_on
            for e in self.pack.truth.letter_events.get(mail_number, ())
            if e.aware_on is not None
        }
        async with tenant_session(self.user.tenant_id) as session:
            events = list(
                (
                    await session.execute(
                        select(PossibleEvent.id, PossibleEvent.kind)
                        .where(PossibleEvent.letter_id == letter_id)
                        .where(PossibleEvent.status == "proposed")
                        .order_by(PossibleEvent.kind, PossibleEvent.id)
                    )
                ).all()
            )
            for event_id, kind in events:
                try:
                    await clocks.confirm_event(
                        session,
                        self.user,
                        event_id,
                        start_date=aware.get(kind),
                        owner_user_id=self.users.admin,
                        directory=self.directory,
                    )
                except clocks.ClockError as exc:
                    raise SeedError(
                        f"An event of letter {mail_number} could not be confirmed ({exc.code})."
                    ) from None
        if not events:
            raise SeedError(f"Letter {mail_number} proposed no events.")
        self.report.events_confirmed += len(events)

    async def tender(self) -> None:
        """The demo tender, with its library: the market list and two awarded tenders first."""
        tender: DemoTender = self.pack.tender
        project_id = self.projects[TENDER_PROJECT]
        await tenders_api.upload_market_rates(_upload(tender.market), self.user)
        for past in tender.history:
            created = await tenders_api.create_tender(
                project_id, tenders_api.TenderIn(title=past.title), self.user
            )
            await tenders_api.import_boq(created.id, _upload(past.boq), self.user)
            bidder = await tenders_api.add_bidder(
                created.id, tenders_api.BidderIn(name=past.bidder), self.user
            )
            await tenders_api.import_bid(bidder.id, _upload(past.priced_boq), self.user)
            await tenders_api.update_tender(
                created.id,
                tenders_api.TenderPatch(status="awarded", awarded_bidder_id=bidder.id),
                self.user,
            )
        main = await tenders_api.create_tender(
            project_id, tenders_api.TenderIn(title=tender.title), self.user
        )
        self.report.tender_id = main.id
        for doc in tender.documents:
            document_id = await self._store_pdf(doc.title, "tender", doc.pdf)
            await tenders_api.attach_document(
                main.id,
                tenders_api.TenderDocumentIn(document_id=document_id, role=doc.role),
                self.user,
            )
        await tenders_api.import_boq(main.id, _upload(tender.boq), self.user)
        bid_ids = []
        for bid in tender.bids:
            bidder = await tenders_api.add_bidder(
                main.id, tenders_api.BidderIn(name=bid.bidder), self.user
            )
            letter_id = await self._store_pdf(bid.letter_title, "tender", bid.letter)
            imported = await tenders_api.import_bid(
                bidder.id,
                _upload(bid.priced_boq),
                self.user,
                letter_document_id=str(letter_id),
                submitted_on=bid.submitted_on.isoformat(),
            )
            bid_ids.append(imported.bid_id)
            await tenders_api.update_bidder(
                bidder.id, tenders_api.BidderPatch(technical_score=bid.technical_score), self.user
            )
        await tenders_api.update_tender(
            main.id, tenders_api.TenderPatch(status="evaluating"), self.user
        )
        await tenders_api.run_levelling(main.id, self.user)
        runs = [await tenders_api.run_tender_check(main.id, self.user)]
        runs += [await tenders_api.run_bid_analysis(bid_id, self.user) for bid_id in bid_ids]
        for run in runs:
            await self.wait(f"The tender's {run.kind.replace('_', ' ')}", self._ran(run.id))
        await self._deep_ai(main.id, bid_ids[[b.bidder for b in tender.bids].index(TENDER_FRONT)])

    async def _deep_ai(self, tender_id: uuid.UUID, bid_id: uuid.UUID) -> None:
        """The deep AI the demo shows, through the same functions the API calls: a risk check and
        a clarification draft on the front-loaded bid, a note on each open outlier, one agent
        conversation with two turns and a second opinion on each, and the market signals for the
        BOQ."""
        runs = [
            await tenders_api.run_bid_risk_check(bid_id, self.user),
            await tenders_api.run_clarifications(bid_id, self.user),
            await tenders_api.run_explain_outliers(tender_id, self.user),
        ]
        for run in runs:
            await self.wait(f"The tender's {run.kind.replace('_', ' ')}", self._ran(run.id))
        await self._agent_conversation(tender_id)
        market = await market_api.refresh_market_signals(
            self.user, market_api.RefreshBody(tender_id=tender_id)
        )
        await self.wait("The market signals", self._ran(market.id, market_run=True))

    async def _agent_conversation(self, tender_id: uuid.UUID) -> None:
        """One agent conversation, through the API's own functions and the queue: two turns (the
        second proposes a risk check, left unconfirmed) and a second opinion on each answer."""
        conversation = await agent_api.create_conversation(
            tender_id, agent_api.ConversationIn(language="en"), self.user
        )
        answers = []
        for text_ in DEMO_AGENT_MESSAGES:
            queued = await agent_api.send_message(
                conversation.id, agent_api.MessageIn(text=text_), self.user
            )
            await self.wait("The tender agent's answer", self._answered(queued.message_id))
            answers.append(queued.message_id)
        for message_id in answers:
            await agent_api.request_review(message_id, self.user)
            await self.wait("The second opinion", self._reviewed(message_id))

    def _answered(self, message_id: uuid.UUID) -> Callable[[], Awaitable[bool]]:
        async def finished() -> bool:
            async with tenant_session(self.user.tenant_id) as session:
                message = await session.get(AgentMessage, message_id)
                assert message is not None
                status, code = await shown_status(
                    session,
                    "agent_turn",
                    message.id,
                    message.status,
                    message.error_code,
                    TURN_RUNNING,
                )
            return _turn_done(status, code)

        return finished

    def _reviewed(self, message_id: uuid.UUID) -> Callable[[], Awaitable[bool]]:
        async def finished() -> bool:
            async with tenant_session(self.user.tenant_id) as session:
                message = await session.get(AgentMessage, message_id)
                assert message is not None
                state = await review_state(session, message)
                reviews = (
                    await session.execute(
                        select(AgentReview.id).where(AgentReview.message_id == message_id)
                    )
                ).all()
            if state.error_code is not None:
                raise SeedError(f"A second opinion failed ({state.error_code}).")
            return not state.running and bool(reviews)

        return finished

    def _ran(self, run_id: uuid.UUID, *, market_run: bool = False) -> Callable[[], Awaitable[bool]]:
        async def finished() -> bool:
            async with tenant_session(self.user.tenant_id) as session:
                if market_run:
                    market = await session.get(MarketSignalRun, run_id)
                    assert market is not None
                    status, code = await shown_status(
                        session,
                        "market_signals",
                        market.id,
                        market.status,
                        market.error_code,
                        RUNNING,
                    )
                else:
                    run = await session.get(TenderAiRun, run_id)
                    assert run is not None
                    status, code = await shown(session, run)
            if status == "failed":
                raise SeedError(f"A tender analysis failed ({code}).")
            return status == "done"

        return finished


# --- seed and reset ----------------------------------------------------------------------


async def seed(
    owner_engine: AsyncEngine,
    store: ObjectStore,
    directory: Directory,
    users: DemoUsers,
    *,
    today: date | None = None,
    seed_number: int = DEMO_SEED,
    drain: Callable[[uuid.UUID], Drain] | None = None,
    settings: Settings | None = None,
    timeout: float = STEP_TIMEOUT_SECONDS,
) -> SeedReport:
    """Seed the demo company (see the module docstring). ``drain`` makes the in-process drain
    for the tenant, once its id is known (tests); without it the worker container runs the jobs.
    Raises ``AlreadySeededError`` when the demo company has projects, ``SeedError`` otherwise."""
    if not keys.is_dev_build():  # before anything is written: no demo company in a release
        raise SeedError("The demo company can only be seeded by a dev build.")
    day = today or date.today()
    pack = build_demo_pack(day, seed_number)
    tenant_id = await _claim_tenant(owner_engine, users, day, seed_number)
    await install_dev_licence(
        tenant_id, DEMO_COMPANY, DEMO_SEATS, DEMO_MODULES, LICENCE_DAYS, settings=settings
    )
    admin = CurrentUser(
        user_id=users.admin, tenant_id=tenant_id, email=ADMIN_EMAIL, roles=ADMIN_ROLES
    )
    seeder = _Seeder(
        store=store,
        directory=directory,
        users=users,
        pack=pack,
        user=admin,
        drain=None if drain is None else drain(tenant_id),
        timeout=timeout,
        report=SeedReport(tenant_id=tenant_id),
    )
    await seeder.seats()
    await seeder.create_projects()
    await seeder.contracts_and_registers()
    await seeder.imports()
    await seeder.developer_imports()
    await seeder.escrow()
    await seeder.escalation()
    await seeder.links()
    await seeder.letters()
    await seeder.tender()
    return seeder.report


async def reset(
    owner_engine: AsyncEngine,
    store: ObjectStore,
    directory: Directory,
    users: DemoUsers,
    *,
    force: bool = False,
    **options: Any,
) -> SeedReport:
    """Wipe the demo company's rows and files (keeping its tenant id) and seed it again. The wipe
    is recorded in the platform log as ``demo.wiped``, with its counts. Everything that could
    refuse is checked before anything is wiped: the build, the users file, and that the stored
    tenant is the demo company."""
    if not keys.is_dev_build():  # a release build could wipe but never seed again
        raise SeedError("The demo company can only be reset by a dev build.")
    tenant_id = await _check_users(owner_engine, users)
    wiped = None
    if tenant_id is not None:
        await _check_wipeable(owner_engine, tenant_id)
        wiped = await wipe_tenant(owner_engine, store, tenant_id, force=force)
        await record_platform_event_now(
            owner_engine,
            RESET_ACTOR,
            "demo.wiped",
            str(tenant_id),
            {"name": DEMO_COMPANY, "forced": force, **wiped.summary()},
        )
    report = await seed(owner_engine, store, directory, users, **options)
    report.wiped = wiped
    return report


__all__ = [
    "ALREADY_SEEDED",
    "DEMO_COMPANY",
    "AlreadySeededError",
    "DemoUsers",
    "SeedError",
    "SeedReport",
    "demo_tenant_id",
    "in_process_drain",
    "reset",
    "seed",
]
