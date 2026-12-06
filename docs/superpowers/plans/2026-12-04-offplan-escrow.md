# Off-plan Escrow Tracker Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give developer projects an Escrow tool that tracks Saudi Wafi escrow draws against P6 and certified progress, builds a draw pack, and (step 2) tracks units, buyer payments and the bank statement with warnings.

**Architecture:** A new backend package `app/escrow` (models, progress, money, warnings, pack, API) on new RLS tables (migrations 0038 and 0039), licensed by a new module key `offplan_escrow` that is sold alone: a P6 import is allowed with either `pmo` or `offplan_escrow`. Units, payments and statements come in through the existing PMO import pipeline as a new `source_kind = "escrow"` with its own importer and three mapping profiles. The frontend adds a project tool `escrow` with Overview, Draws, Units & payments, Bank statement and Setup tabs.

**Tech Stack:** FastAPI, SQLAlchemy async, Alembic, Postgres RLS, python-docx, pytest (backend); Next.js 15, next-intl, Tailwind v4, Vitest (frontend).

**Spec:** `docs/specs/2026-12-04-offplan-escrow-design.md`

## Global Constraints

- Escrow shows and works only on projects whose `contract_role` is `employer`. API calls for any other role answer 404 `escrow_not_available` (`employer_agent` included, spec §8 Q1).
- Module key is exactly `offplan_escrow`. It does not require `pmo`. P6 import (`source_kind` `p6_xer`/`p6_xml`) and the `pmo_import` job are allowed with `pmo` **or** `offplan_escrow`; every other PMO import kind and every other PMO screen still needs `pmo`.
- `regime` values: exactly `sa_wafi`. Currency: `SAR`. Money columns `Numeric(20, 4)`; percentages `Numeric(7, 2)`.
- No buyer personal data: no buyer names, national IDs, phones, emails or IBANs in any table, log, audit event or stored file. Units and payments carry only an optional opaque `buyer_ref`. The original uploaded escrow import file is deleted from object storage after it is loaded (its `sha256` stays for duplicate detection). Bank account is stored as its last 4 digits only.
- Draw status values exactly: `draft`, `submitted`, `approved`, `rejected`, `paid`. Allowed transitions: draft→submitted, submitted→approved, submitted→rejected, approved→paid. Nothing else.
- Unit status values exactly: `available`, `reserved`, `sold`, `cancelled`. Payment kinds exactly: `reservation`, `instalment`, `refund` (refund amounts are negative).
- Warning defaults: draw waiting N = 30 days; sales ahead M = 20 points; balance tolerance = max(0.5% of the expected balance, SAR 10,000).
- Schedule progress is labelled "expected"; only certified progress decides whether a stage is reached. The product never states Wafi release rules: stage thresholds and release figures come only from the project's setup.
- Roles: read = `CAN_READ`; change setup, stages, certificates and draws = `CAN_DECIDE` (admin passes); escrow imports = `CAN_UPLOAD`.
- Every change of setup, stage, certificate or draw status/amount writes an audit event (`app.audit.record_event`) with no personal data in `data`.
- English and Arabic for every string; dates shown with Hijri beside Gregorian (`DualDate` / `formatDual`).
- AI only through the existing gateway; the pack works with no AI provider (template text). Demo tenant uses the scripted backend. No paid call without the owner's OK.
- No new third-party libraries (zip via the standard library `zipfile`).
- Stage by path only; never `git add -A`. Commits end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Backend tests: `MSYS_NO_PATHCONV=1 docker exec -e BINA_REQUIRE_DB=1 -w //repo/backend bina-e2e-api uv run --no-sync python -m pytest <path> -q`. Lint/types: `uv run --no-sync ruff check app tests`, `ruff format --check`, `mypy` (no path: CI checks tests too).
- Frontend tests: `cd frontend && npx vitest run <path> --maxWorkers=1`; `npx tsc --noEmit -p .`; `npx eslint <paths>`; `npx prettier --check <paths>`.

## Review Focus

1. **A project with no P6 schedule, or a progress scope whose WBS nodes are missing from the latest update** → expected progress is "not available" (or the manual figure), never 0% and never a crash. Test in Task 3.
2. **Re-importing the same units file, or a file with extra columns such as "Buyer Name" or "National ID"** → units update by `unit_ref`, nothing duplicates, and no extra column value is stored anywhere (DB rows, audit, object store). Test in Task 10.
3. **A refund larger than the unit's paid total, or a cancelled unit** → collected never goes negative for the project; cancelled units leave sold value. Test in Task 11.
4. **Two draws for the same stage** → a second non-rejected draw for a stage that already has a draft/submitted/approved/paid draw is refused with 409 `stage_has_draw`. Test in Task 5.
5. **Escrow licensed but PMO not** → P6 upload works, an ERP upload is refused 403 `module_not_licensed`, the PMO cost screen stays locked; and the reverse (PMO without escrow) leaves escrow endpoints 403. Test in Task 1.

---

## File map

Backend (`backend/`):
- `app/licensing/catalogue.py`, `app/licensing/enforce.py`, `app/licensing/jobs.py`, `app/pmo/api.py` — licence change (Task 1)
- `alembic/versions/0038_escrow.py` (Task 2), `alembic/versions/0039_escrow_money.py` (Task 10)
- `app/escrow/__init__.py`, `models.py` (Tasks 2, 10), `progress.py` (Task 3), `setup.py` + `files.py` (Task 4), `draws.py` (Task 5), `warnings.py` (Tasks 5, 11), `pack.py` + `prompts.py` (Tasks 6, 7), `importer.py` (Task 10), `money.py` (Task 11), `api.py` (Tasks 4–7, 11)
- `app/pmo/sources/profiles.py` + `profiles/escrow_units.yaml`, `escrow_payments.yaml`, `escrow_statement.yaml` (Task 10)
- `app/main.py` (include router), `app/worker/queue.py` + `app/ai/jobs.py` (Task 7), `app/demo/seed.py` + `pack.py` (Tasks 9, 13)
- Tests under `tests/escrow/` (new `conftest.py` reusing `tests/notices/conftest.py` fixtures).

Frontend (`frontend/`):
- `lib/entitlements.ts`, `lib/nav.ts`, `lib/launchpad.ts`, `lib/escrow-api.ts` (new), `components/escrow/*` (new), `app/[locale]/(portal)/projects/[id]/escrow/page.tsx` (new), `components/pmo/ToolHeader.tsx`, `messages/en.json`, `messages/ar.json`, `app/[locale]/(portal)/portfolio/page.tsx` (Task 12), tests `tests/escrow.test.tsx`.

---

# Step 1 — setup, progress, draws and the pack

### Task 1: Licence key `offplan_escrow`, sold alone

**Files:**
- Modify: `backend/app/licensing/catalogue.py:11-40`, `backend/app/licensing/enforce.py:107`, `backend/app/licensing/jobs.py:31`, `backend/app/pmo/api.py:108,251`, `backend/app/demo/seed.py:126`, `frontend/lib/entitlements.ts:4-11`
- Test: `backend/tests/escrow/test_licence.py`, `frontend/tests/entitlements.test.tsx`

**Interfaces:**
- Produces: `ModuleKey` gains `"offplan_escrow"`; `JOB_ANY_MODULES: dict[JobKind, tuple[ModuleKey, ...]]` with `{"pmo_import": ("pmo", "offplan_escrow")}`; `any_module_guard(*scopes: ModuleKey) -> Callable[..., Awaitable[None]]` in `enforce.py` (passes when the first scope that is licensed passes `_refusal`; refuses with the code `_refusal` gives for the first scope otherwise); `P6_KINDS = frozenset({"p6_xer", "p6_xml"})` in `pmo/api.py`.

- [ ] **Step 1: Write the failing tests** in `tests/escrow/test_licence.py` (mark `real_licence`, install licences with the helpers the licensing tests use):
  - `test_p6_upload_allowed_with_escrow_only`: licence `{"offplan_escrow"}`; POST `/projects/{p}/pmo/imports` with `source_kind=p6_xer` → 202.
  - `test_erp_upload_refused_with_escrow_only`: same licence, `source_kind=erp` → 403, `detail.code == "module_not_licensed"`.
  - `test_pmo_cost_screen_locked_with_escrow_only`: GET `/projects/{p}/pmo/cost` (an existing PMO GET) → 403.
  - `test_import_job_runs_with_escrow_only`: `job_skip_reason(tenant, "pmo_import")` is `None` with `{"offplan_escrow"}` and `"module_not_licensed"` with `{"notices_claims"}`.
  - `test_escrow_needs_its_licence`: licence `{"pmo"}`; GET `/projects/{p}/escrow` → 403 `module_not_licensed` (after Task 4 exists; write it now as `xfail(strict=True)` and remove the mark in Task 4).
- [ ] **Step 2: Run** → FAIL (unknown module / 403 on p6 upload).
- [ ] **Step 3: Implement.** Add the key in `catalogue.py` and `JOB_ANY_MODULES`; `job_skip_reason` refuses only when none of `JOB_ANY_MODULES.get(kind, (JOB_MODULES[kind],))` is licensed. In `ImportUploadRoute.handler` replace `module_guard("pmo")` with `any_module_guard("pmo", "offplan_escrow")`; in `create_import`, when `source_kind not in P6_KINDS` (and not `"escrow"`, added in Task 10) and `"pmo"` is not licensed, raise `LicenceDenied("module_not_licensed")`. Add `"offplan_escrow"` to `DEMO_MODULES` and to `MODULE_KEYS` in `frontend/lib/entitlements.ts`.
- [ ] **Step 4: Run** the new tests and `tests/licensing tests/pmo tests/demo` → PASS.
- [ ] **Step 5: Commit** `feat(escrow): offplan_escrow licence key; P6 import allowed with pmo or escrow`.

### Task 2: Escrow tables (migration 0038) and models

**Files:**
- Create: `backend/alembic/versions/0038_escrow.py` (`revision="0038_escrow"`, `down_revision="0037_claims"`), `backend/app/escrow/__init__.py`, `backend/app/escrow/models.py`
- Test: `backend/tests/escrow/test_models.py`

**Interfaces (tables; every table has `id uuid pk default gen_random_uuid()`, `tenant_id`, `UniqueConstraint(tenant_id, id)`, `created_at`/`updated_at` timestamptz default now(), composite FKs on `(tenant_id, …)` like `0037_claims`, and `enable_tenant_rls(table)`):**
- `escrow_accounts`: `project_id` (FK projects, unique per tenant+project), `regime` check `in ('sa_wafi')`, `licence_number text`, `licence_date date null`, `bank_name text`, `account_last4 char(4) null` check `~ '^[0-9]{4}$'`, `currency` check `= 'SAR'`, `sellable_value numeric(20,4) null`, `scope_wbs text[] not null default '{}'` (WBS **codes**; empty = whole schedule), `waiting_days int not null default 30`, `sales_ahead_points numeric(7,2) not null default 20`, `tolerance_pct numeric(7,2) not null default 0.5`, `tolerance_min numeric(20,4) not null default 10000`.
- `escrow_stages`: `account_id` FK, `position int` (unique per account), `name text`, `wbs_code text null` (null = whole project), `threshold_pct numeric(7,2)` check 0–100, `release_kind` check `in ('cumulative_share','fixed_amount')`, `release_share_pct numeric(7,2) null`, `release_amount numeric(20,4) null`; check: share set iff kind = cumulative_share, amount set iff fixed_amount.
- `escrow_files`: `project_id`, `kind` check `in ('certificate','evidence')`, `filename`, `content_type`, `size_bytes bigint`, `sha256 char(64)`, `storage_key text`, `uploaded_by`, `uploaded_at`.
- `escrow_certificates`: `account_id`, `issued_on date`, `issued_by text`, `wbs_code text null`, `certified_pct numeric(7,2)` check 0–100, `file_id` FK escrow_files null, `created_by`.
- `escrow_manual_progress`: `account_id`, `as_of date`, `wbs_code text null`, `expected_pct numeric(7,2)`, `created_by` — used only when the project has no P6 update.
- `escrow_draws`: `account_id`, `stage_id` FK, `status` check (Global Constraints), `collected_to_date numeric(20,4) null`, `collected_as_of date null`, `suggested_amount numeric(20,4) null`, `requested_amount numeric(20,4)`, `amount_paid numeric(20,4) null`, `expected_pct numeric(7,2) null`, `schedule_update_id uuid null` (FK schedule_updates), `report_text_en text null`, `report_text_ar text null`, `report_source` check `in ('template','ai')` null, `decision_note text null`, `submitted_at/approved_at/rejected_at/paid_at timestamptz null`, `created_by`; partial unique index `escrow_draws_one_live_per_stage` on `(tenant_id, stage_id) where status <> 'rejected'`.
- `escrow_draw_certificates` (draw_id, certificate_id; pk both) and `escrow_draw_evidence` (draw_id, `file_id` null, `document_id` null; check exactly one set).
- SQLAlchemy models with the same names in `app/escrow/models.py`, PascalCase: `EscrowAccount`, `EscrowStage`, `EscrowFile`, `EscrowCertificate`, `EscrowManualProgress`, `EscrowDraw`, `EscrowDrawCertificate`, `EscrowDrawEvidence`.

- [ ] **Step 1: Failing tests** `test_models.py`: `test_rls_hides_other_tenants_escrow` (insert an account per tenant via `owner_engine`; `tenant_session(t1)` sees only its own); `test_second_live_draw_for_stage_violates_index` (two `draft` draws for one stage → `IntegrityError`; a `rejected` + a `draft` is fine); `test_stage_release_check` (cumulative_share without share → `IntegrityError`); `test_account_last4_must_be_digits`.
- [ ] **Step 2: Run** → FAIL (no tables).
- [ ] **Step 3: Implement** the migration (downgrade drops the tables in reverse order) and models.
- [ ] **Step 4: Run** `tests/escrow tests/demo/test_wipe.py` → PASS (the wipe test discovers tenant tables itself).
- [ ] **Step 5: Commit** `feat(escrow): escrow tables with row-level security`.

### Task 3: Progress — expected (P6 or manual) and certified

**Files:**
- Create: `backend/app/escrow/progress.py`
- Test: `backend/tests/escrow/test_progress.py`

**Interfaces:**
- Consumes: `app.pmo.schedule.latest_update(session, project_id) -> uuid | None`, `current_baseline(session, project_id) -> uuid | None`; `ScheduleActivity`, `ScheduleWbs`.
- Produces:
  ```python
  @dataclass(frozen=True)
  class NodeProgress:
      wbs_code: str | None        # None = the whole scope
      name: str
      expected_pct: Decimal | None  # None = not available
      activities: int

  @dataclass(frozen=True)
  class Expected:
      source: Literal["schedule", "manual", "none"]
      update_id: uuid.UUID | None
      data_date: date | None
      total: NodeProgress
      nodes: list[NodeProgress]   # one per scope code (empty scope: one per top-level WBS)
      missing_codes: list[str]    # scope codes not found in the update

  async def expected_progress(session: AsyncSession, account: EscrowAccount) -> Expected
  async def certified_progress(session: AsyncSession, account_id: uuid.UUID, wbs_code: str | None) -> tuple[Decimal, date] | None
  def weighted_pct(items: Sequence[tuple[Decimal | None, Decimal]]) -> Decimal | None
  ```
- Rules: activities in scope = those whose WBS (or an ancestor, via `parent_source_id` within the same update) has a code in `scope_wbs`; empty scope = all. Weight = the activity's `original_duration_hours` in the current baseline (matched by `code`), else in the latest update; if the weights sum to 0, equal weights. `percent_complete` None counts as 0 for an activity with a weight. `weighted_pct([])` is `None`. Rounded to 2 places half-even. With no P6 update: `source="manual"` with the latest `escrow_manual_progress` per `wbs_code`, else `source="none"` and `expected_pct=None`. `certified_progress` returns the certificate with the latest `issued_on` (ties: latest `created_at`) for exactly that `wbs_code` (None = whole project).

- [ ] **Step 1: Failing tests** (build updates with the PMO test helpers or direct inserts via `owner_engine`):
  - `test_weighted_by_baseline_duration`: two activities 100h at 50% and 300h at 10% → `Decimal("20.00")`.
  - `test_equal_weights_when_durations_zero` → mean of percents.
  - `test_scope_includes_child_wbs`: scope `["T1"]`, an activity under `T1.2` counts; one under `T2` does not.
  - `test_no_schedule_uses_manual_then_none`: no updates + a manual 35% → `source="manual"`, total 35.00; no manual → `source="none"`, `expected_pct is None` (Review Focus 1).
  - `test_missing_scope_code_reported`: scope `["T9"]` absent → `missing_codes == ["T9"]`, that node `expected_pct is None`, no exception (Review Focus 1).
  - `test_certified_latest_by_issue_date_per_node`.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat(escrow): expected and certified progress`.

### Task 4: Setup, stages, certificates and files API

**Files:**
- Create: `backend/app/escrow/setup.py`, `backend/app/escrow/files.py`, `backend/app/escrow/api.py`; Modify: `backend/app/main.py` (include `escrow_router` after `claims_router`)
- Test: `backend/tests/escrow/conftest.py`, `backend/tests/escrow/test_setup_api.py`

**Interfaces:**
- `router = APIRouter(tags=["escrow"], dependencies=[Depends(module_guard("offplan_escrow"))])` in `api.py`; every handler first loads the project and raises 404 `{"code": "escrow_not_available"}` unless `contract_role == "employer"`.
- Endpoints:
  - `GET /projects/{project_id}/escrow` → `EscrowView` (`account: AccountView | None`, `stages: list[StageView]`, `expected: ExpectedView`, `certificates: list[CertificateView]`, `warnings: list[WarningView]` (Task 5 fills), `money: MoneyView | None` (Task 11 fills)). With no account: 200 with `account=None`.
  - `PUT /projects/{project_id}/escrow` body `AccountIn` (all account fields above except ids; `account_last4` accepts only 4 digits — a longer value is 422, never stored) → `EscrowView`; creates or updates; audit `escrow.account_saved`.
  - `PUT /projects/{project_id}/escrow/stages` body `list[StageIn]` (replaces the list; a stage that has a non-rejected draw cannot be removed or have its `release_*` changed → 409 `stage_has_draw`) → `EscrowView`; audit `escrow.stages_saved`.
  - `POST /projects/{project_id}/escrow/files` multipart (`kind`, `file`) → `FileView`; size limit 25 MB (413), stored at `f"{tenant}/escrow/{project}/{uuid}"` via `ObjectStore.put`; `GET /escrow/files/{file_id}` downloads with `Content-Disposition` attachment, `Cache-Control: no-store`, `X-Content-Type-Options: nosniff` (as `tenders/api.py` does).
  - `POST /projects/{project_id}/escrow/certificates` body `CertificateIn(issued_on, issued_by, wbs_code | None, certified_pct, file_id | None)` → `CertificateView`; audit `escrow.certificate_added`.
  - `POST /projects/{project_id}/escrow/manual-progress` body `ManualProgressIn(as_of, wbs_code | None, expected_pct)`; refused 409 `schedule_exists` when the project has a P6 update.
- `setup.py`: `async def save_account(session, user, project_id, body: AccountIn) -> EscrowAccount`, `async def save_stages(session, user, account, stages: list[StageIn]) -> list[EscrowStage]`, `async def escrow_view(session, project_id) -> EscrowView`. `files.py`: `async def store_file(session, store, user, project_id, kind, upload) -> EscrowFile`.
- `tests/escrow/conftest.py` re-exports the notices fixtures (`client`, `register_tenants`, `owner_engine`, `store`, `oidc_patched`) and adds `async def developer_project(owner_engine, store, tenant, role="employer") -> uuid.UUID` built like `developer()` in `tests/notices/test_claims_api.py`.

- [ ] **Step 1: Failing tests:** `test_contractor_project_is_404`, `test_employer_agent_project_is_404`; `test_viewer_reads_cannot_write` (PUT as viewer → 403); `test_save_account_and_stages_roundtrip`; `test_last4_rejects_full_iban` (422, and no row contains the submitted value); `test_stage_with_draw_cannot_change_release` (create a draw directly, then PUT stages changing its share → 409 `stage_has_draw`); `test_certificate_file_upload_and_download`; `test_manual_progress_refused_when_schedule_exists`; remove the `xfail` on `test_escrow_needs_its_licence` (Task 1).
- [ ] **Step 2–4:** run → FAIL; implement; run `tests/escrow` → PASS.
- [ ] **Step 5: Commit** `feat(escrow): escrow setup, stages, certificates and files API`.

### Task 5: Draws, suggested amount, step-1 warnings

**Files:**
- Create: `backend/app/escrow/draws.py`, `backend/app/escrow/warnings.py`; Modify: `backend/app/escrow/api.py`
- Test: `backend/tests/escrow/test_draws.py`, `backend/tests/escrow/test_warnings.py`

**Interfaces:**
- `def suggested_amount(stage: EscrowStage, collected: Decimal | None, released_before: Decimal) -> Decimal | None` — cumulative: `max(0, collected × share/100 − released_before)` rounded to 4 places (None when `collected` is None); fixed: `release_amount`.
- `released_before` = sum over the account's other draws of `amount_paid` where `paid`, plus `requested_amount` where `approved`.
- `async def create_draw(session, user, account, body: DrawIn) -> EscrowDraw` — `DrawIn(stage_id, requested_amount | None, collected_to_date | None, collected_as_of | None, certificate_ids: list[uuid], evidence: list[EvidenceIn])`; freezes `expected_pct` and `schedule_update_id` from `expected_progress` (stage node if set, else total); stores `suggested_amount`; `requested_amount` defaults to the suggestion; 409 `stage_has_draw` if the stage has a live draw (Review Focus 4).
- `async def change_draw(session, user, draw_id, body: DrawChange) -> EscrowDraw` — `DrawChange(status | None, requested_amount | None, amount_paid | None, decision_note | None, certificate_ids | None, evidence | None)`; illegal transition → 409 `bad_transition`; `paid` needs `amount_paid` (422); amounts/evidence editable only in `draft`; stamps `*_at`; audit `escrow.draw_changed` with `{from, to, requested_amount, amount_paid}`.
- `POST /escrow/draws/{id}/copy` (rejected draws only, else 409 `bad_transition`) → a new `draft` for the same stage with the same amounts, certificates and evidence (spec §5.4).
- Endpoints: `GET /projects/{p}/escrow/draws` → `list[DrawSummary]`; `POST /projects/{p}/escrow/draws` → `DrawView`; `GET /escrow/draws/{id}` → `DrawView` (with `suggestion_explained: str` in en and ar, e.g. "40% × SAR 12,000,000 − SAR 2,500,000 released before"); `PATCH /escrow/draws/{id}`.
- `warnings.py`: `WarningKind = Literal["draw_ready", "certificate_needed", "certificate_missing", "draw_waiting", "sales_ahead", "balance_mismatch"]`; `@dataclass Warning(kind, severity: Literal["info","warn","alert"], stage_id | None, draw_id | None, figures: dict[str, str])`; `async def step1_warnings(session, account, today: date) -> list[Warning]`:
  - `draw_ready` (warn): the lowest-position stage with no live draw whose certified progress (for its `wbs_code`) ≥ threshold.
  - `certificate_needed` (info): that stage's expected progress ≥ threshold but certified is below or absent.
  - `certificate_missing` (alert): a `submitted` draw with no certificate.
  - `draw_waiting` (warn): `submitted` and `today − submitted_at.date() > waiting_days`.
- `EscrowView.warnings` is filled from `step1_warnings` (today = Riyadh date).

- [ ] **Step 1: Failing tests:**
  - `test_suggested_cumulative`: share 40, collected 12,000,000, released 2,500,000 → `Decimal("2300000.0000")`; released 5,000,000 → `0`.
  - `test_suggested_fixed_ignores_collected`.
  - `test_create_draw_freezes_progress_and_update`.
  - `test_second_live_draw_409`, `test_rejected_draw_then_new_draft_ok` (Review Focus 4).
  - `test_transitions` (draft→approved is 409 `bad_transition`; approved→paid without `amount_paid` is 422; full path draft→submitted→approved→paid works; each step audited).
  - `test_amounts_locked_after_submit` (PATCH `requested_amount` on submitted → 409 `draw_locked`).
  - `test_copy_rejected_draw_to_new_draft` (copying a non-rejected draw → 409 `bad_transition`).
  - `test_draw_ready_and_certificate_needed`, `test_certificate_missing_on_submitted`, `test_draw_waiting_after_n_days` (N=30: 30 days → none, 31 → warn).
- [ ] **Step 2–4:** FAIL; implement; PASS.
- [ ] **Step 5: Commit** `feat(escrow): draws, suggested amount and step-1 warnings`.

### Task 6: Draw pack (ZIP with DOCX report and files)

**Files:**
- Create: `backend/app/escrow/pack.py`; Modify: `backend/app/escrow/api.py`
- Test: `backend/tests/escrow/test_pack.py`

**Interfaces:**
- `def render_report_docx(data: PackData, *, lang: Literal["en", "ar"]) -> bytes` (python-docx, RTL paragraphs for `ar` like `notices/docx_render.py`); `PackData` dataclass: project name/code, licence number, stage name, draw status, dates (dual strings), progress rows (`NodeProgress` list from the draw's frozen update — recomputed with that `update_id`), certificate rows, evidence names, report text, money annex (None in step 1).
- `async def build_pack(session, store, draw_id) -> tuple[str, bytes]` → filename `escrow-draw-{project_code}-{stage_position}.zip` and ZIP bytes containing `report-en.docx`, `report-ar.docx`, `certificates/<original names>`, `evidence/<original names>` (duplicate names get ` (2)`, ` (3)` before the extension; documents by their title + `.pdf`).
- Template report text (used when `report_text_*` is empty): EN "Construction of {project} has reached {expected}% according to the schedule update of {data_date}. The certified progress is {certified}% ({issued_by}, {issued_on}). This request is for stage “{stage}”." and the Arabic equivalent in `messages`-style constants in `pack.py`.
- Endpoint `GET /escrow/draws/{id}/pack` → `Response(media_type="application/zip", headers=Content-Disposition attachment + no-store + nosniff)`.

- [ ] **Step 1: Failing tests:** `test_pack_contains_reports_and_files` (open the ZIP; names as above; `report-ar.docx` paragraph is RTL); `test_pack_progress_uses_frozen_update` (import a newer update after the draw; the pack still shows the frozen figures); `test_pack_template_text_without_ai`; `test_duplicate_file_names_numbered`.
- [ ] **Step 2–4:** FAIL; implement; PASS.
- [ ] **Step 5: Commit** `feat(escrow): draw pack as a ZIP with Arabic and English reports`.

### Task 7: AI progress report (optional)

**Files:**
- Create: `backend/app/escrow/prompts.py`; Modify: `backend/app/worker/queue.py` (`JobKind` += `"escrow_report"`), `backend/app/licensing/catalogue.py` (`JOB_MODULES["escrow_report"] = "offplan_escrow"`), `backend/app/ai/jobs.py` (`_TASK_JOB["escrow_report"] = "drafting"`), `backend/app/escrow/draws.py`, `backend/app/escrow/api.py`, `backend/app/demo/scripted.py`
- Test: `backend/tests/escrow/test_report_ai.py`

**Interfaces:**
- `POST /escrow/draws/{id}/report` → 202 `{job_id}` (draft draws only, else 409 `draw_locked`); the job builds an `ExtractRequest` like `notices/drafting.py:563` from the `PackData` facts only (no buyer data, no file contents), asks for `{"en": str, "ar": str}`, stores `report_text_en/ar` and `report_source="ai"`. With no provider the job ends `skipped` and the template stays. `PATCH /escrow/draws/{id}` accepts `report_text_en/ar` edits in `draft` only; an edit keeps `report_source` as it was.
- `prompts.py`: `ESCROW_REPORT_SYSTEM: Final[str]`, `ESCROW_REPORT_PROMPT_VERSION: Final = "1"`. Not part of `FEATURE_PROMPTS_SHA256` (that covers only `qa` and `notices` prompts); add a test pinning its own sha256 like `tests/ai/test_jobs.py` does.
- Scripted demo backend returns fixed bilingual text for `escrow_report`.

- [ ] **Steps:** failing tests `test_report_job_fills_text_with_fake_backend`, `test_report_skipped_without_provider_keeps_template`, `test_report_refused_on_submitted_draw`, `test_escrow_prompt_hash_pinned`; run → FAIL; implement; PASS; commit `feat(escrow): optional AI progress report for the draw pack`.

### Task 8: Frontend — Escrow tool (Overview, Draws, Setup)

**Files:**
- Create: `frontend/lib/escrow-api.ts`, `frontend/components/escrow/EscrowOverview.tsx`, `EscrowDraws.tsx`, `DrawDetail.tsx`, `EscrowSetup.tsx`, `frontend/app/[locale]/(portal)/projects/[id]/escrow/page.tsx`
- Modify: `frontend/lib/nav.ts:5-16,99` (`"escrow"` in `PROJECT_TOOLS`; `TOOLS.escrow = { icon: "vault", module: "offplan_escrow" }` — use an existing icon if `vault` is absent), `frontend/components/pmo/ToolHeader.tsx:13-24`, `frontend/lib/launchpad.ts` (new module tile `escrow` with `module: "offplan_escrow"` and function `{ key: "draws", tool: "escrow", rest: "?tab=draws", developerOnly: true }`), `messages/en.json`, `messages/ar.json` (namespace `escrow`, `nav`/tool names, `home.functions.escrow.*`, guide)
- Test: `frontend/tests/escrow.test.tsx`

**Interfaces:**
- `escrow-api.ts` mirrors Task 4–7 shapes: `getEscrow(projectId)`, `saveAccount`, `saveStages`, `uploadEscrowFile`, `addCertificate`, `addManualProgress`, `listDraws`, `createDraw`, `getDraw`, `updateDraw`, `requestReport`, `packHref(drawId)`; writes go through `written(..., OVERVIEW_PREFIX)` like `notices-api.ts`.
- Page: `?tab=overview|draws|setup` (`units` and `statement` added in Task 12) via `LinkTabs`/`pickTab`; the tab bar and the tool show only when `isReadable(ent, "offplan_escrow")` and the project's `contract_role === "employer"`; otherwise the page shows `EmptyState` "Escrow is for developer projects".
- Overview: `SummaryStrip` cards (certified progress, expected progress with its source label — "from schedule {date}" / "entered by hand" / "no schedule" —, next stage and threshold, open draw status), then the warnings list (each with a link: draw_ready → `?tab=draws` with a "Prepare draw" action; certificate_needed → `?tab=setup#certificates`; certificate_missing / draw_waiting → the draw).
- Draws: `DataTable` with filters in the address (`status`, `q`) via `useListFilters`; DrawDetail shows the timeline, suggested vs requested with the explanation, certificates, evidence picker (upload or pick project documents), report text (editable in draft, "Write with AI" button when AI is configured), status buttons allowed by the flow, and "Download pack".
- Deadlines page (`app/[locale]/(portal)/projects/[id]/deadlines`): when the project has escrow warnings, one row/notice "Escrow: {n} warnings" linking to `?tab=overview` of the escrow tool (spec §5.5); add a test `deadlines shows escrow warnings link`.
- Setup: account form (last 4 digits field only), stages editor (cumulative share vs fixed amount; when the user enters per-stage shares, show the running cumulative total), scope WBS picker (codes from the latest update; free text when none), certificates list + add, manual progress form shown only when there is no schedule, and a P6 upload link to the existing imports page.

- [ ] **Step 1: Failing tests:** `escrow tab hidden on contractor project`, `escrow tool hidden without licence`, `overview shows expected source label and warnings with links`, `draw detail shows suggestion explanation and only allowed status buttons`, `setup refuses more than 4 digits for the account`, `stage editor shows cumulative total`, `escrow words exist in both languages` (key parity like `claims.test.tsx`).
- [ ] **Step 2–4:** FAIL; implement; PASS plus `npx tsc`, `eslint`, `prettier`.
- [ ] **Step 5: Commit** `feat(escrow): escrow tool with overview, draws and setup`.

### Task 9: Demo — escrow on AR-P1 (step 1)

**Files:**
- Modify: `backend/app/demo/seed.py` (new `_Seeder.escrow()` after `developer_imports`), `backend/app/demo/pack.py` (fixed demo data)
- Test: `backend/tests/demo/test_escrow_demo.py`

**Interfaces:**
- `escrow()` creates the AR-P1 account: `licence_number="WAFI-DEMO-0417"` (fictional), bank "Demo Bank", `account_last4="4417"`, scope = the AR-P1 tower WBS codes, 5 stages whose thresholds are picked from AR-P1's latest expected progress so that stages 1–2 are below it and stage 3 sits just below the latest certified figure; certificates for stages 1–3; draws: stage 1 paid, stage 2 paid, no draw for stage 3; certificate and evidence files are small generated PDFs/PNGs from the pack.
- [ ] **Steps:** failing test `test_demo_escrow_story` (after `seed(...)`: AR-P1 `GET /escrow` has 5 stages, 2 paid draws, a `draw_ready` warning for stage 3 and no other alert); run → FAIL; implement; run `tests/demo` → PASS (update counts in `test_seed.py` only where the new data changes them); commit `feat(demo): escrow story on Al-Rimal Residences`.

---

# Step 2 — units, payments, bank statement and money warnings

### Task 10: Money tables (migration 0039) and the escrow importer

**Files:**
- Create: `backend/alembic/versions/0039_escrow_money.py` (`down_revision="0038_escrow"`), `backend/app/escrow/importer.py`, `backend/app/pmo/sources/profiles/escrow_units.yaml`, `escrow_payments.yaml`, `escrow_statement.yaml`
- Modify: `backend/app/escrow/models.py`, `backend/app/pmo/models.py:23` + `backend/app/pmo/api.py:~76` (`SourceKind`/`SOURCE_KINDS` += `"escrow"`; `create_import` lets `"escrow"` through with `offplan_escrow` only, refusing 403 when it is not licensed), `backend/app/pmo/sources/profiles.py` (`System` += `"escrow"`; `Record` += `"offplan_unit"`, `"offplan_payment"`, `"escrow_statement"`; `RECORD_FIELDS` entries), `frontend/lib/pmo-api.ts` (`SOURCE_KINDS`)
- Test: `backend/tests/escrow/test_import.py`

**Interfaces:**
- Tables: `escrow_units` (`account_id`, `unit_ref text` unique per account, `wbs_code text null`, `unit_type text null`, `area_sqm numeric(12,2) null`, `price numeric(20,4)`, `status` check, `sale_date date null`, `buyer_ref text null`, `import_id uuid null`); `escrow_payments` (`account_id`, `unit_ref text`, `paid_on date`, `amount numeric(20,4)`, `kind` check, `reference text null`, `line_key text` unique per account, `import_id`); `escrow_statement_lines` (`account_id`, `posted_on date`, `description text`, `amount numeric(20,4)` (+in/−out), `balance numeric(20,4) null`, `line_key text` unique per account, `draw_id uuid null` (confirmed match), `import_id`).
- `RECORD_FIELDS`: `offplan_unit = ("unit_ref","wbs_code","unit_type","area_sqm","price","status","sale_date","buyer_ref")`; `offplan_payment = ("unit_ref","paid_on","amount","kind","reference")`; `escrow_statement = ("posted_on","description","amount_in","amount_out","amount","balance")` (amount = `amount` or `amount_in − amount_out`). Profiles use `system: escrow`, `status: draft`, `value_maps` for unit status and payment kind (Arabic and English labels).
- `class EscrowImporter` registered as `IMPORTERS["escrow"]`; `run(ictx)` follows `ErpImporter.run` (`get_profile`, `open_import_table`, `resolve_mapping`, `settle_date_formats`) and upserts: units by `unit_ref`; payments and statement lines by `line_key` = sha256 of the mapped values (so re-import does not duplicate); then **deletes the stored source file(s)** with `ObjectStore.delete`. Rows whose unit is unknown are reported as import problems, not stored.
- [ ] **Step 1: Failing tests:** `test_units_import_and_reimport_updates` (Review Focus 2); `test_extra_columns_never_stored` (file with "Buyer Name" and "National ID" columns and unique values → those values appear in no `escrow_*` row, no `audit_events.data`, no `pmo_import*` row, and `store.keys(f"{tenant}/pmo/{project}")` is empty after the import — Review Focus 2); `test_payments_need_known_unit`; `test_statement_in_out_columns`; `test_escrow_import_needs_escrow_licence`.
- [ ] **Step 2–4:** FAIL; implement; PASS (`tests/escrow tests/pmo`).
- [ ] **Step 5: Commit** `feat(escrow): import units, payments and bank statements without personal data`.

### Task 11: Money figures, matching and step-2 warnings

**Files:**
- Create: `backend/app/escrow/money.py`; Modify: `backend/app/escrow/warnings.py`, `backend/app/escrow/draws.py`, `backend/app/escrow/api.py`
- Test: `backend/tests/escrow/test_money.py`

**Interfaces:**
- `@dataclass MoneyView(sold_value, collected, released, expected_balance, bank_balance: Decimal | None, bank_balance_on: date | None, collected_share_pct: Decimal | None, monthly: list[MonthPoint])`; `MonthPoint(month: str "YYYY-MM", collected_share_pct: Decimal | None, certified_pct: Decimal | None)` for each month from the first payment to today.
- `async def money(session, account, today: date) -> MoneyView`: sold value = sum `price` of units `sold` or `reserved`; collected = max(0, sum of payments up to today) (Review Focus 3); released = sum `amount_paid` of `paid` draws; expected balance = collected − released; bank balance = `balance` of the latest statement line by `posted_on` (then by import order); `collected_share_pct = collected / sold_value × 100` (None when sold value is 0).
- Matching: `async def suggest_matches(session, account) -> list[MatchSuggestion(line_id, draw_id)]` — an outgoing line whose `-amount` equals a paid/approved draw's `amount_paid`/`requested_amount` within SAR 1 and is dated within 30 days after `approved_at`; `POST /escrow/statement-lines/{id}/match` body `{draw_id | null}` confirms or clears (CAN_DECIDE, audited).
- Collected funds for a new draw (step 2): `create_draw` uses `money().collected` when `collected_to_date` is not given, and records `collected_as_of = today`.
- Warnings (added to the list): `sales_ahead` (warn) when `collected_share_pct − certified total > sales_ahead_points`; `balance_mismatch` (alert) when a bank balance exists and `|bank − expected| > max(expected × tolerance_pct/100, tolerance_min)`.
- Endpoints: `GET /projects/{p}/escrow/units`, `/payments`, `/statement` (lists with server-side `q`/`status` filters) and `EscrowView.money`.
- [ ] **Step 1: Failing tests:** `test_collected_excludes_cancelled_units_from_sold_value`; `test_refund_larger_than_paid_never_negative` (Review Focus 3); `test_sales_ahead_threshold` (exactly 20 points → none, 20.01 → warn); `test_balance_mismatch_tolerance` (expected 1,000,000: diff 10,000 → none, 10,001 → alert; expected 5,000,000: diff 25,000 → none, 25,001 → alert); `test_match_suggestion_and_confirm`; `test_monthly_series`.
- [ ] **Step 2–4:** FAIL; implement; PASS.
- [ ] **Step 5: Commit** `feat(escrow): collected, released, balance and money warnings`.

### Task 12: Frontend — money tabs, chart, portfolio column

**Files:**
- Create: `frontend/components/escrow/EscrowUnits.tsx`, `EscrowStatement.tsx`; Modify: `EscrowOverview.tsx`, `escrow/page.tsx`, `frontend/lib/escrow-api.ts`, `frontend/app/[locale]/(portal)/portfolio/page.tsx`, `frontend/lib/overview-api.ts` + `backend/app/overview/*` (portfolio row gains `escrow: {next_draw_status, worst_warning} | null`), messages
- Test: `frontend/tests/escrow.test.tsx`, `backend/tests/overview/test_overview_api.py`

**Interfaces:**
- Overview gains money cards (escrow balance, collected, released, sold value) and the chart "Collected vs certified progress" (`ChartPanel` + a two-series line/bar from `components/ui/Charts`) over `money.monthly`.
- Units & payments tab: two `DataTable`s with address filters (`status`, `q`), an "Import" link to the imports page preselecting `source_kind=escrow` and the right profile; no column for buyer data beyond `buyer_ref`.
- Bank statement tab: lines with the suggested/confirmed draw match and Confirm/Clear buttons (CAN_DECIDE).
- Portfolio: column "Escrow" showing the next draw status and the worst warning (alert > warn > info) for employer projects with an account; empty otherwise.
- [ ] **Steps:** failing tests (`overview shows money cards and chart`, `units table filters by status in the address`, `statement match confirm calls the API`, `portfolio shows escrow column only for projects with an account`, backend `test_portfolio_escrow_column`), FAIL → implement → PASS + tsc/eslint/prettier; commit `feat(escrow): units, payments, statement tabs and portfolio column`.

### Task 13: Demo — money story

**Files:** Modify `backend/app/demo/seed.py` (`escrow()` imports demo units/payments/statement files through the importer), `backend/app/demo/pack.py` (generated CSVs: ~120 units, 14 months of payments, statements); Test: `backend/tests/demo/test_escrow_demo.py`.

- [ ] **Steps:** extend `test_demo_escrow_story`: ~120 units, collected share about 20+ points above certified progress → a `sales_ahead` warning, no `balance_mismatch`, statement lines for the two paid draws matched; run → FAIL; implement; run `tests/demo` → PASS; commit `feat(demo): escrow money story on Al-Rimal Residences`.

### Task 14: Docs and release notes

**Files:** Modify `docs/operations/release-notes.md` (section "Off-plan escrow (Saudi Wafi)": licence key, sold alone, P6 import with either licence, no buyer data, Wafi rules to be confirmed per project), `docs/operations/licensing.md` (new key).

- [ ] **Steps:** write; commit `docs: off-plan escrow release notes and licence key`.
