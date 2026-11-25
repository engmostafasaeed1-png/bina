# Plan 04 — PMO Data Foundation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A project user imports P6 updates (`.xer`, P6 XML), the Aconex mail register with its PDFs, Unifier business-process exports and ERP cost exports (Oracle Fusion PPM, SAP S/4HANA, SAP Business One) into one dated, tenant-isolated set of Bina records per project. Each import ends with a report. A person confirms the cross-system links, and the project gets Schedule, Correspondence, Change records, Cost, Imports and Links screens. All of it is licensed as module `pmo`.

**Architecture:** A new `app/pmo` package. An upload streams to object storage and queues one `pmo_import` worker job. The job streams the file through a **reader** (a pure parser that yields the typed items in `app/pmo/sources/types.py`) and a **loader** that writes all of the import's records in one tenant transaction and fills the report. Tabular sources (Aconex, Unifier, ERP) go through YAML mapping profiles and a column mapping that the tenant confirms once and Bina remembers. Links are proposed by rules and by Claude (new gateway method `match`), and a person confirms them. Live connections later are new readers that yield the same items, so records and screens do not change.

**Tech Stack:** as Plans 01–03, plus `openpyxl` (streaming XLSX, read-only mode), `defusedxml` (safe streaming XML for P6 XML), and stdlib `csv`, `zipfile`, `hashlib`, `tempfile`.

**Spec:** `docs/specs/2026-11-24-pmo-agent-design.md` (approved 2026-11-24): §3 Plan 04 goal, §5 decision 6, §6 "Data foundation", "Settled after the builder check" and "Cross-cutting". Plans 01–03 are merged first (`docs/plans/2026-11-24-plan-03-module-licensing.md`). Plan 05 features are out of scope. Event ↔ activity links and risk-owner fields belong to Plan 05.

## Global Constraints

- Every Plan 01, 02 and 03 Global Constraint still holds.
- **Migrations:** Plan 03 as built ends at `0018` (0015 licences … 0018 licence_notices). Plan 04 uses `0019`–`0026` (0025 is Task 8a, added 2026-11-25), with `0019` having down_revision `0018`. If Plan 03 as built ends at another head (for example, its signed-copies migration is dropped because Plan 02's `0014` already made `signed_copies`), number Plan 04's migrations consecutively after that head, and give `0019`'s replacement that head as `down_revision`.
- **Licensing:** every PMO router has the router-level dependency `Depends(module_guard("pmo"))` from Plan 03. The spec calls it `require_module("pmo")`: use whichever name Plan 03 shipped, with the same semantics. Catalogue key `pmo`. `JOB_MODULES` maps `pmo_import` and `pmo_propose_links` to `pmo`. `ON_SKIP["pmo_import"]` marks the import `failed` with the licence code, and `ON_SKIP["pmo_propose_links"]` does nothing.
- **PMO alone (decision 6):** no Plan 04 route, job or screen needs `notices_claims`. A tenant licensed for `pmo` only gets all of Plan 04. Plan 04 does not read or write Plan 02 tables.
- **Read-only:** Bina never writes to P6, Aconex, Unifier or an ERP, and opens no connection to them.
- **History:** no import overwrites a schedule update or a cost snapshot. `bina_app` gets `insert, select` on `schedule_*`, `cost_snapshots` and `cost_snapshot_lines`, and `update` of only the columns named in Tasks 5 and 8. No `delete` is granted.
- **No silent drops:** every import ends `done`, `needs_mapping` or `failed` with a report. The report counts imported, updated, unchanged, skipped (each with a reason code) and unmapped rows.
- **Duplicates:** a file whose sha256 matches an active file of the same project is refused with 409 `{"code": "already_imported", "existing_import_id"}`. Files of a `failed` import are inactive. ERP lines are de-duplicated on `(project, erp_system, kind, erp_line_id)`.
- **Amounts:** `Decimal` only, stored as `numeric(20,4)`. Totals use project-currency amounts with `flag is null` only. Flagged lines are counted and shown. Bina has no exchange-rate table.
- **Dates:** P6 dates are stored as naive `timestamp` exactly as P6 wrote them (project-local time), never converted. Other sources store `date`. Every screen shows Gregorian and Hijri (`formatDual`).
- **Streaming:** no reader holds the whole file in memory. Inserts go in batches of 2,000 rows (`insert(...)` executemany). `COPY FROM` is not used, because Postgres does not support it on tables with row-level security. A job calls `ImportContext.heartbeat()` at least every 2,000 rows, so the 15-minute lease never runs out.
- **Upload limit:** `IMPORT_MAX_BYTES = 512 * 1024 * 1024` per request. A PDF inside an Aconex zip keeps Plan 01's 32 MB / 600-page limits.
- **Roles:** uploads, mapping confirmation, baseline flag, and link confirm/reject/create: `CAN_UPLOAD`. PMO settings: `CAN_DECIDE`. Reading: `CAN_READ`.
- **Errors:** 4xx bodies are `{"detail": <English sentence>, "code": <code>}`. Report reason codes come only from `app/pmo/reasons.py` (Task 1) and are shown in words in EN and AR.
- **Draft profiles:** a mapping profile with `status: draft` shows the badge "Draft — verify with a real file" / "مسودة — تحقق بملف حقيقي".
- **Critical path copy (exact):** "Critical path as scheduled by P6 in update {n} (data date {date}). Bina does not recalculate the schedule." / "المسار الحرج كما جدولته P6 في التحديث {n} (تاريخ البيانات {date}). لا يعيد Bina حساب الجدول."
- **Test data:** test data is synthetic and generated by code in `backend/evals/pmo/synth.py`. Small fixtures may be committed. Real samples live in `D:\dev\bina-private-evals\pmo\` and are never committed.
- **New dependencies:** runtime `openpyxl>=3.1.5`, `defusedxml>=0.7.1` (already in `uv.lock` transitively; now direct). Dev `types-openpyxl>=3.1.5`, `types-defusedxml>=0.7.0`. Run `uv lock` on the host after adding them.
- **Commands** (Smart App Control blocks compiled extensions on the host, so every backend command runs in Linux through the controller's test-in-docker.sh runner at `D:/dev/ai-construction/.superpowers/sdd/2026-11-24-plan-04-pmo-data-foundation/test-in-docker.sh`, from Git Bash):
  - Tests: `bash <runner> python -m pytest -q -m "not live and not slow" [paths]`
  - Large-file tests: `bash <runner> python -m pytest -q -m slow tests/pmo/test_big_files.py`
  - Static checks: `bash <runner> python -m mypy`, `bash <runner> python -m ruff check .`, `bash <runner> python -m ruff format --check .`
  - Migrations: `bash <runner> python -m alembic upgrade head`
  - Frontend, from `frontend/`: `pnpm test`, `pnpm typecheck`, `pnpm lint`, and `pnpm exec playwright test` with `PLAYWRIGHT_BROWSERS_PATH=D:\dev\ms-playwright`.
  - Register the marker `slow` in `pyproject.toml`, and CI runs `-m "not live and not slow"`.

## Review Focus

1. **A SAP ALV export with title rows above the header, decimal comma and trailing minus (`1.234,56-`), and dates as `dd.mm.yyyy` text or Excel serials.** Expected: the header is found, the amount is −1234.56, the dates are right, and an unparseable cell skips only its row (`bad_amount` / `bad_date`). Test in Task 2.
2. **An XER saved in Windows-1256 with Arabic activity names, with a UTF-8 BOM, or holding several P6 projects.** Expected: names decode correctly (a fallback adds a warning). With several projects and none chosen, the import fails `choose_p6_project` and lists the codes. Test in Task 3.
3. **P6 updates uploaded out of order, or two files with the same data date.** Expected: history sorts by data date, update numbers follow data date, and a second file with the same data date is refused `data_date_exists`. Test in Task 5.
4. **The same ERP lines arrive twice.** Cases: the same file again (refused); an overlapping export with the same line ids (unchanged, or `updated` with the old line kept superseded); a B1 period that partly overlaps a current one (refused `period_overlaps`). Expected: totals never count a line twice. Test in Task 8.
5. **The worker dies, or a step fails, halfway through a 1M-row import.** Expected: nothing of that import is visible, the retry gives the same counts with no duplicates, and an import whose job died shows `failed` / `interrupted`. Tests in Tasks 1 and 8.

---

## File structure

```
backend/app/pmo/
  models.py        ORM for every PMO table                               (Tasks 1–9)
  reasons.py report.py   reason codes; ReportBuilder                     (Task 1)
  uploads.py       streaming upload, sha256, file-type sniff             (Task 1)
  runner.py        ImportContext, Importer, IMPORTERS, run_import job    (Task 1)
  settings.py      PMO project settings                                  (Task 1, 6)
  api.py           pmo router aggregate; settings, imports, profiles     (Tasks 1–2)
  sources/types.py parsed items: the seam live connectors implement      (Task 3)
  sources/tabular.py mapping.py profiles.py profiles/*.yaml              (Task 2)
  sources/xer.py p6xml.py                                                (Tasks 3–4)
  schedule.py schedule_api.py                                            (Task 5)
  mail.py mail_api.py                                                    (Task 6)
  unifier.py unifier_api.py                                              (Task 7)
  cost.py cost_api.py                                                    (Task 8)
  links.py links_api.py                                                  (Tasks 9–10)
  earned_value.py                                                        (Task 11)
backend/app/ai/{types,gateway,claude_backend,fake_backend}.py  match()   (Task 10)
backend/alembic/versions/0019…0026
backend/evals/pmo/{synth,run,check_profile}.py                           (Tasks 3–8, 12)
frontend/lib/pmo-api.ts  frontend/components/pmo/…                       (Tasks 13–15)
frontend/app/[locale]/(portal)/pmo/…                                     (Tasks 13–15)
```

---

### Task 1: PMO settings, import records, streaming upload and the import job

**Files:**
- Create: `backend/app/pmo/{__init__,models,reasons,report,uploads,runner,settings,api}.py`, `backend/app/pmo/sources/__init__.py`, `backend/alembic/versions/0019_pmo_imports.py`
- Modify: `backend/app/documents/storage.py`, `backend/app/worker/{queue,handlers}.py`, `backend/app/licensing/catalogue.py`, `backend/app/main.py`, `backend/pyproject.toml` (marker `slow`), `.github/workflows/ci.yml` (`-m "not live and not slow"`)
- Test: `backend/tests/pmo/{__init__,conftest,test_settings_api,test_imports_api,test_runner,test_rls}.py`

**Interfaces:**
- Migration 0019 creates these tables, each with RLS and composite foreign keys:
  - `pmo_projects(tenant_id, project_id pk, currency text null check (currency ~ '^[A-Z]{3}$'), own_organisation text null, erp_system text null check in ('oracle_fusion','sap_s4hana','sap_b1'), erp_project_ref text null, p6_project_code text null, updated_by, updated_at)`, with an FK to `projects(tenant_id, id)`.
  - `pmo_imports(id, tenant_id, project_id, source_kind check in ('p6_xer','p6_xml','aconex','unifier','erp'), profile_key text null, options jsonb not null default '{}', status check in ('queued','parsing','needs_mapping','done','failed'), error_code text null, report jsonb null, mapping_proposal jsonb null, result_ref uuid null, created_by, created_at, finished_at null)`, with `unique (tenant_id, id)`.
  - `pmo_import_files(id, tenant_id, project_id, import_id, role check in ('primary','attachments'), filename, storage_key, size_bytes bigint, sha256 text, active bool not null default true)`, with a unique index `(tenant_id, project_id, sha256) where active`.
  - The `jobs_kind_check` constraint gains `pmo_import`.
- Storage additions:
  - `ObjectStore.put_stream(key: str, fileobj: BinaryIO, content_type: str) -> None` uses `upload_fileobj`.
  - `ObjectStore.download_to(key: str, path: Path) -> None` uses `download_fileobj` into an open file.
  - Neither one reads the whole object into memory.
- Queue additions:
  - `JobKind` gains `"pmo_import"`.
  - `async def heartbeat(job: ClaimedJob) -> bool` sets `lease_until = now() + 15 min` where `_CURRENT_RUN`, and returns False when the run is stale.
- `reasons.py`: `ReasonCode = Literal["missing_required","bad_date","bad_amount","duplicate_in_file","other_project","outside_period","no_line_id","unknown_activity","unknown_wbs","not_pdf","attachment_too_large","attachment_too_many_pages","attachment_encrypted","attachment_unmatched","unmapped_doc_type"]`. It also defines `ImportErrorCode` with `already_imported, wrong_file_type, too_large, pmo_settings_incomplete, profile_wrong_system, choose_p6_project, p6_project_mismatch, no_data_date, data_date_exists, unexpected_table_order, period_overlaps, period_required, not_tabular, no_header, link_exists, internal_error, interrupted`, and `WarningCode` with `decoded_cp1256, data_date_from_next_data_date, data_date_option_ignored, own_organisation_not_set, no_erp_project_filter`. `MESSAGES: dict[str, str]` holds the English sentence for every reason, error and warning code. No other module adds a code without adding it here.
- `report.py`: `class ReportBuilder` with these methods:
  - `imported(n=1)`, `updated(n=1)`, `unchanged(n=1)`
  - `skip(row: int | None, code: ReasonCode, detail: str | None = None)`
  - `unmapped(field: str, value: str)`
  - `warn(code: str)`
  - `flag(code: Literal["no_project_amount","currency_mismatch"], n=1)`
  - `extra(name: str, n=1)`
  - `to_json() -> dict[str, Any]`, which returns `{"counts": {imported, updated, unchanged, skipped, unmapped}, "skipped_by_reason": {code: n}, "skipped_rows": [{row, code, detail}], "unmapped": [{field, value, count}], "warnings": [...], "flags": {...}, "extra": {...}}`.
  - `skipped_rows` keeps the first 1,000 rows and `unmapped` keeps the first 500 distinct pairs. The counts are always complete. `counts.unmapped` counts rows with at least one unmapped value.
- `runner.py`:
  - `@dataclass ImportContext(import_id: UUID, tenant_id: UUID, project_id: UUID, source_kind: SourceKind, profile_key: str | None, options: dict[str, Any], files: dict[Literal["primary","attachments"], Path], report: ReportBuilder, job: ClaimedJob, store: ObjectStore)`. Its method `async heartbeat()` calls `queue.heartbeat` at most every 30 s, and raises `ImportAbandoned` when the run is stale.
  - `@dataclass ImportOutcome(status: Literal["done","needs_mapping"], result_ref: UUID | None = None, mapping_proposal: dict[str, Any] | None = None)`.
  - `class ImportRefused(Exception)(code: ImportErrorCode, detail: dict[str, Any] | None = None)`.
  - `class Importer(Protocol): async def run(self, ictx: ImportContext) -> ImportOutcome`.
  - `IMPORTERS: dict[SourceKind, Importer]` starts empty. Tasks 5–8 register their importers.
  - The handler `async def run_import(job: ClaimedJob, ctx: WorkerContext) -> None` runs these steps:
    - Set the row to `parsing`.
    - Download the files into a `tempfile.TemporaryDirectory`.
    - Run the importer.
    - `ImportRefused` means `failed` with that code at once, `pmo_import_files.active = false`, and the job completes with no retry.
    - Any other exception follows `run_ai_job`'s policy: retried, and on the final attempt `failed` / `internal_error` plus inactive files.
    - `done` or `needs_mapping` stores the report, `result_ref` and `mapping_proposal`, and sets `finished_at`.
    - Reads use `shown_status(..., running=("queued","parsing"))`, so a dead job shows `interrupted`.
- `settings.py` and `api.py`:
  - `router = APIRouter(tags=["pmo"], dependencies=[Depends(module_guard("pmo"))])`, and `upload_router` with `route_class=ImportUploadRoute` (a `SizeLimitedRoute` subclass with `max_bytes = IMPORT_MAX_BYTES`).
  - `GET/PUT /projects/{project_id}/pmo/settings` takes the body `{currency, own_organisation, erp_system, erp_project_ref}`. `p6_project_code` is read-only.
  - `POST /projects/{project_id}/pmo/imports` is multipart with `source_kind`, `file`, optional `attachments`, and the option fields `profile_key, record_kind, as_of_date, period_start, period_end, data_date, is_baseline, p6_project_code, encoding, bp_type, bp_category, sheet_name`. It returns 202 `{import_id}`, and the options are stored in `options`.
  - `GET /projects/{project_id}/pmo/imports` lists the newest first, and `GET /pmo/imports/{import_id}` shows one import.
  - Audit actions: `pmo.settings.updated`, `pmo.import.created`.
- `uploads.py`:
  - `async def store_upload(session, store, user, project_id, import_id, role, upload: UploadFile) -> PmoImportFile` streams in 1 MB chunks into sha256 and size, refuses over `IMPORT_MAX_BYTES` (`too_large`), checks the duplicate before `put_stream`, and catches the unique-index race as `already_imported`.
  - `def sniff(path_head: bytes, filename: str) -> Literal["xer","xml","csv","xlsx","zip"] | None`. An `.xer` starts with `ERMHDR`. An XML file starts with `<` after an optional BOM. An `.xlsx` or `.zip` starts with `PK`, and an `.xlsx` contains `xl/workbook.xml`. `.csv`, `.txt` and `.tsv` are text.
  - Allowed per source: `p6_xer` → xer; `p6_xml` → xml; `aconex` → primary csv/xlsx plus attachments zip, with at least one of the two; `unifier` and `erp` → csv/xlsx. Anything else is 415 `wrong_file_type`.
- Test helpers in `tests/pmo/conftest.py`:
  - `pmo_tenants` cleans up the PMO tables, jobs and projects.
  - `client`
  - `seed_project(tenant_id) -> UUID`
  - `async def upload(client, token, project_id, source_kind, path, **options) -> httpx.Response`
  - `async def drain_jobs(ctx: WorkerContext) -> int` runs `run_worker(once=True)` until no job is claimed.

- [ ] **Step 1: Write failing tests**
  - `test_settings_round_trip_and_currency_validated`: `"SAR"` is ok, `"sar"` is 422
  - `test_settings_need_contracts_manager`
  - `test_upload_queues_import_and_stores_file_streamed`: the object exists, and `size_bytes` and `sha256` match
  - `test_same_file_twice_is_already_imported_with_existing_id`
  - `test_same_file_allowed_after_failed_import`
  - `test_wrong_file_type_415`
  - `test_declared_oversize_413_before_body_read`
  - `test_viewer_cannot_upload`
  - `test_runner_done_stores_report` (a test importer registered with `monkeypatch.setitem(IMPORTERS, ...)`)
  - `test_import_refused_fails_at_once_without_retry`
  - `test_unexpected_error_retried_then_internal_error_and_files_inactive`
  - `test_dead_job_shows_interrupted`
  - `test_heartbeat_extends_lease_and_detects_stale_run`
  - `test_tenant_b_cannot_see_tenant_a_imports` (API 404 and zero rows under RLS)
  - `test_pmo_routes_guarded_by_pmo_module` (`real_licence`: a licence with only `notices_claims` gives 403 `module_not_licensed`; a licence with only `pmo` gives 2xx)
- [ ] **Step 2: Run**: `bash <runner> python -m pytest -q tests/pmo`. Expect FAIL (`app.pmo` is missing).
- [ ] **Step 3: Implement** migration 0019, the modules and the wiring. Register both routers in `create_app`, `HANDLERS["pmo_import"]`, `JOB_MODULES` and `ON_SKIP`. The import's options are validated by a pydantic `ImportOptions` (every field optional) when the import is created.
- [ ] **Step 4: Run** the tests above, then `alembic downgrade -1 && alembic upgrade head`, then the full suite. Plan 03's `test_every_mutating_route_is_guarded` and `test_every_job_kind_has_a_module` must pass. Expect PASS.
- [ ] **Step 5: Commit** `feat(pmo): import records, streaming upload and import job`

### Task 2: Tabular reader, mapping profiles and the remembered column mapping

**Files:**
- Create: `backend/app/pmo/sources/{tabular,profiles,mapping}.py`, `backend/app/pmo/sources/profiles/{aconex_mail_register,unifier_bp,fusion_budgets,fusion_commitments,fusion_actuals,fusion_billing,sap_cji3_actuals,sap_cji5_commitments,sap_budget,b1_project_lines,b1_project_budget,generic_lines,generic_snapshot}.yaml`, `backend/alembic/versions/0020_pmo_mappings.py`
- Modify: `backend/app/pmo/{api,models}.py`, `backend/pyproject.toml` (`openpyxl`, `types-openpyxl`)
- Test: `backend/tests/pmo/{test_tabular,test_parse_values,test_profiles,test_mapping_api}.py`

**Interfaces:**
- Profile YAML (validated by pydantic `Profile`):

```yaml
key: sap_cji3_actuals
system: sap_s4hana            # oracle_fusion | sap_s4hana | sap_b1 | aconex | unifier | any
record: actual_cost           # budget|commitment|actual_cost|supplier_invoice|customer_invoice|receipt|mixed_lines|aconex_mail|unifier_record|any_line|any_snapshot
status: draft                 # draft | verified
source_report: "CJI3 Display Actual Cost Line Items (ALV, export to XLSX)"
line_identity: {mode: key, parts: [document_number, posting_row]}   # key | period | key_or_period | snapshot
decimal: ","                  # "." or ","
date_formats: ["%d.%m.%Y", "%Y-%m-%d"]
fields:
  document_number: {header: ["Document Number", "DocumentNo", "Ref. document number"], required: true}
  cost_element:    {header: ["WBS Element", "Object"], required: true}
  amount_project:  {header: ["Value in Obj. Crcy", "Val.in Obj.Crcy"], type: amount}
value_maps: {}                # e.g. category: {"Site Instruction": site_instruction}
```

- Canonical fields per record, fixed in `profiles.py` as `RECORD_FIELDS`. Every profile field name must be one of them, and every `required` canonical field must be in the profile. An extra field may be defined with `parts: [f1, f2]` and `join: "/"`.
  - Lines: `line_id, erp_project, cost_element, cost_element_name, posting_date, document_ref, description, party, amount_project, project_currency, amount_txn, txn_currency, doc_type`
  - Snapshots: `erp_project, cost_element, cost_element_name, erp_ref, budget_version, description, party, amount_project, project_currency, amount_txn, txn_currency`
  - `aconex_mail`: `mail_number, mail_type, subject, from_user, from_org, to_users, to_orgs, cc, sent_at, response_required_by, in_reply_to, thread_ref, status, attachment_names`
  - `unifier_record`: `record_number, title, status, created_on, due_on, amount, approved_amount, currency, cost_code, references, aconex_mail_ref`
- Built-in profile contents (all `status: draft`):
  - Fusion actuals: key = `Expenditure Item ID`, amount = project-currency burdened cost.
  - Fusion billing: `customer_invoice`, key = `Invoice Line ID`.
  - Fusion budgets and commitments: snapshots.
  - SAP CJI3: key = document number + posting row (+ fiscal year if present), amount = object-currency value.
  - SAP CJI5: commitment snapshot, `erp_ref` = purchasing document + item.
  - SAP budget: snapshot per WBS element.
  - B1 lines: `mixed_lines`, period mode, `cost_element` = `parts [project_code, phase]`, `doc_type` value map `OPCH→supplier_invoice, OINV→customer_invoice, ORCT→receipt, OJDT→actual_cost`.
  - B1 budget: snapshot.
  - `generic_lines`: `any_line`, `key_or_period`; the record kind comes from the upload option `record_kind`.
  - `generic_snapshot`: `any_snapshot`.
  - Aconex `mail_type` value map: `letter, instruction, site_instruction, rfi, rfi_response, notice, transmittal, submittal, minutes, other`.
  - Unifier: free statuses.
- `tabular.py`:
  - `@dataclass TabularFile(headers: list[str], header_row: int, rows: Iterator[tuple[int, dict[str, CellValue]]])`, where `CellValue = str | Decimal | datetime | date | None`.
  - `def open_tabular(path: Path, kind: Literal["csv","xlsx"], *, known_headers: set[str], sheet_name: str | None = None, encoding: str = "auto") -> ContextManager[TabularFile]`.
  - The header row is, among the first 20 rows with at least 2 non-empty cells, the one that matches the most `known_headers`. Matching is NFKC, case-folded and whitespace-collapsed. Ties go to the earliest row, and no match gives `ImportRefused("no_header")`.
  - CSV: the delimiter is sniffed among `, ; \t |` from the first 64 KB. Encoding `auto` tries `utf-8-sig` and falls back to `cp1256` with warning `decoded_cp1256`.
  - XLSX: `openpyxl.load_workbook(read_only=True, data_only=True)` on the named or first sheet. Numbers become `Decimal(str(v))`.
  - Row numbers are 1-based file rows. Blank rows are passed over and not counted.
- `mapping.py`:
  - `parse_amount(raw: CellValue, decimal: Literal[".",","]) -> Decimal | None` accepts thousands separators, `(1,234.50)`, a leading or trailing minus, and Arabic-Indic digits. It returns None for blank and raises `ValueError` for garbage.
  - `parse_date(raw: CellValue, formats: list[str]) -> date | None` handles `datetime`/`date` cells, Excel serial numbers (1900 system), and the formats in order.
  - `@dataclass MappingProposal(profile_key, headers: list[str], mapping: dict[str, str | None], missing_required: list[str], sample_rows: list[dict[str, str]])` holds up to 5 rows as strings.
  - `def propose(profile: Profile, headers: list[str], saved: SavedMapping | None) -> MappingProposal`: a saved mapping wins when its header exists, otherwise the profile aliases are used.
  - `def map_row(profile, mapping, value_maps, row, report, row_number) -> dict[str, Any] | None` returns None after `report.skip(...)` for a missing required field, `bad_date` or `bad_amount`. An unknown enum value records `report.unmapped(field, value)` and maps to `other`.
  - `async def resolve_mapping(session, ictx, profile, tab) -> SavedMapping | MappingProposal`: a saved mapping is used when every mapped header is present and nothing required is missing. Otherwise the result is a proposal, and the importer returns `ImportOutcome("needs_mapping", mapping_proposal=asdict(p))`.
- Migration 0020: `pmo_mappings(tenant_id, profile_key, mapping jsonb, value_maps jsonb, confirmed_by, confirmed_at, primary key (tenant_id, profile_key))` with RLS. Mappings are remembered per tenant and profile.
- API:
  - `GET /pmo/profiles` returns `[{key, system, record, status, source_report, fields: [{name, required, type}]}]`.
  - `PUT /pmo/imports/{import_id}/mapping` takes `{mapping, value_maps}`. It needs `CAN_UPLOAD` and an import in `needs_mapping`. It is 422 `missing_required` when a required field is unmapped or a header is not in the file. It upserts `pmo_mappings`, sets the import back to `queued`, enqueues `pmo_import`, and audits `pmo.mapping.confirmed`.

- [ ] **Step 1: Write failing tests**
  - `test_parse_amount_cases`: `"1.234,56-"` with `","` gives −1234.56; `"(1,234.50)"` gives −1234.50; `"١٢٣٤٫٥"` gives 1234.5; `"abc"` raises
  - `test_parse_date_cases`: `"03.02.2027"` with `%d.%m.%Y`; Excel serial `46421` → 2027-02-03; datetime cell; blank → None
  - `test_header_found_below_sap_title_rows` (xlsx with 3 title rows)
  - `test_csv_semicolon_and_cp1256_fallback_warns`
  - `test_xlsx_read_only_streaming_memory` (200k rows; `tracemalloc` peak < 60 MB while iterating)
  - `test_every_builtin_profile_loads_and_is_draft`
  - `test_profile_with_unknown_field_rejected`
  - `test_propose_uses_aliases_then_saved_mapping`
  - `test_unknown_value_counted_unmapped_and_mapped_to_other`
  - `test_needs_mapping_then_confirm_requeues_and_is_remembered` (a test importer; the second import of a file with the same headers needs no mapping)
  - `test_mapping_with_missing_required_422`
  - `test_viewer_cannot_confirm_mapping`
- [ ] **Step 2: Run**: `bash <runner> python -m pytest -q tests/pmo/test_tabular.py tests/pmo/test_parse_values.py tests/pmo/test_profiles.py tests/pmo/test_mapping_api.py`. Expect FAIL.
- [ ] **Step 3: Implement.** Profiles are loaded once (`functools.cache`) from the package directory.
- [ ] **Step 4: Run; expect PASS.**
- [ ] **Step 5: Commit** `feat(pmo): tabular reader, mapping profiles and remembered column mapping`

### Task 3: P6 `.xer` reader and the synthetic P6 series

**Files:**
- Create: `backend/app/pmo/sources/{types,xer}.py`, `backend/evals/pmo/{__init__,synth}.py`
- Test: `backend/tests/pmo/test_xer.py`

**Interfaces:**
- `types.py` holds frozen dataclasses. This is the seam that live connectors implement.
  - `P6Project(source_id, code, name, data_date: datetime | None, next_data_date: datetime | None, scheduled_finish: datetime | None, critical_rule: Literal["total_float","longest_path"], critical_float_hours: Decimal)`
  - `P6Calendar(source_id, name, hours_per_day: Decimal | None)`
  - `P6Wbs(source_id, parent_source_id: str | None, code, name)`
  - `P6Activity(source_id, code, name, wbs_source_id, calendar_source_id, activity_type, status: Literal["not_started","in_progress","complete"], total_float_hours: Decimal | None, free_float_hours: Decimal | None, is_critical: bool, driving_path: bool | None, original_duration_hours, remaining_duration_hours, percent_complete: Decimal | None, early_start, early_finish, late_start, late_finish, actual_start, actual_finish, target_start, target_finish)`. The dates are `datetime | None`.
  - `P6Relationship(source_id: str | None, pred_source_id, succ_source_id, rel_type: Literal["FS","SS","FF","SF"], lag_hours: Decimal, driving: bool | None)`
  - `P6Assignment(activity_source_id, resource_code, resource_name, target_qty, target_cost, actual_cost, remaining_cost)`
  - `P6Item = P6Project | P6Calendar | P6Wbs | P6Activity | P6Relationship | P6Assignment`
- `xer.py`:
  - `def iter_xer_rows(path: Path, encoding: Literal["auto","utf-8","cp1252","cp1256"], tables: frozenset[str]) -> Iterator[tuple[str, int, dict[str, str]]]` streams line by line. `%T` sets the table, `%F` sets the fields, `%R` is a row, and `%E` ends the file. Rows of tables not in `tables` are passed over without building dicts.
  - Encoding `auto`: `utf-8-sig` if the whole file decodes (an incremental decoder over a first pass), else `cp1256` with warning `decoded_cp1256`.
  - `def read_xer(path: Path, *, encoding, project_code: str | None, report: ReportBuilder) -> Iterator[P6Item]` reads the tables `PROJECT, CALENDAR, PROJWBS, TASK, TASKPRED, TASKRSRC, RSRC`.
  - Field mapping:
    - data date = `last_recalc_date`, else `next_data_date` with warning `data_date_from_next_data_date`
    - `scheduled_finish = scd_end_date`
    - `critical_rule` = `longest_path` when `critical_path_type == "CT_DrivPath"`, else `total_float`
    - `critical_float_hours = critical_drtn_hr_cnt` (default 0)
    - `total_float_hr_cnt`, `free_float_hr_cnt`, `driving_path_flag` (Y/N)
    - `status_code` `TK_NotStart/TK_Active/TK_Complete`
    - `target_drtn_hr_cnt`, `remain_drtn_hr_cnt`, `phys_complete_pct`
    - `early_start_date, early_end_date, late_start_date, late_end_date, act_start_date, act_end_date, target_start_date, target_end_date`
    - `pred_type` `PR_FS` → `FS` and so on, `lag_hr_cnt`
    - XER relationships have `driving = None`
    - `RSRC` gives the resource code and name for `TASKRSRC`
  - `is_critical`: complete activities are never critical. With `longest_path` it is `driving_path_flag == "Y"`. Otherwise it is `total_float_hours is not None and total_float_hours <= critical_float_hours`. These are values P6 stored; no network calculation.
  - Several `PROJECT` rows with no `project_code` (or an unknown one) raise `ImportRefused("choose_p6_project", {"codes": [...]})` before any activity is yielded. Rows of other projects are passed over.
  - A `TASK` row before `PROJECT` raises `unexpected_table_order`. A duplicate `task_code` is `report.skip(row, "duplicate_in_file")`. XER dates (`YYYY-MM-DD HH:MM`) that cannot be parsed are `bad_date` on that row.
- `evals/pmo/synth.py` (test-data generator, pure Python, no product imports except `types`):
  - `@dataclass SynthActivity(code, name, wbs_code, duration_days, preds: list[str], percent: int = 0)`
  - `@dataclass PlantedDelay(update_index: int, activity_code: str, days: int)`
  - `def p6_update_series(n_updates: int = 6, n_activities: int = 40, delays: list[PlantedDelay] = [], seed: int = 1) -> list[SynthUpdate]`: dates come from a simple forward/backward pass inside the generator, so floats and the critical flag are consistent, and each update moves the data date by 28 days.
  - `def write_xer(path: Path, update: SynthUpdate, *, encoding: str = "utf-8", extra_projects: int = 0, arabic_names: bool = False) -> Path`
  - `def write_xer_of_size(path: Path, target_bytes: int) -> Path`

- [ ] **Step 1: Write failing tests**
  - `test_reads_project_activities_relationships_assignments` (counts equal the generator's)
  - `test_stored_float_dates_and_driving_flag_read_verbatim`
  - `test_critical_by_total_float_threshold_and_by_longest_path`
  - `test_complete_activity_not_critical_even_with_null_float`
  - `test_data_date_falls_back_to_next_data_date_with_warning`
  - `test_cp1256_arabic_names_decoded_with_warning` (Review Focus 2)
  - `test_utf8_bom_ok`
  - `test_multi_project_without_choice_refused_with_codes` (Review Focus 2)
  - `test_multi_project_with_choice_reads_only_that_project`
  - `test_task_before_project_refused`
  - `test_duplicate_task_code_skipped`
  - `test_xer_streaming_memory_is_flat` (20 MB file; `tracemalloc` peak < 40 MB while consuming the iterator)
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run; expect PASS.**
- [ ] **Step 5: Commit** `feat(pmo): streaming P6 XER reader and synthetic update series`

### Task 4: P6 XML reader

**Files:**
- Create: `backend/app/pmo/sources/p6xml.py`
- Modify: `backend/evals/pmo/synth.py` (`write_p6_xml`), `backend/pyproject.toml` (`defusedxml`, `types-defusedxml`)
- Test: `backend/tests/pmo/test_p6xml.py`

**Interfaces:**
- `def read_p6_xml(path: Path, *, project_code: str | None, report: ReportBuilder) -> Iterator[P6Item]` yields the same items as Task 3.
- Parsing uses `defusedxml.ElementTree.iterparse(events=("start","end"))`, matching on local names with any namespace (`{http://xmlns.oracle.com/Primavera/P6/...}`). Each finished object element is cleared (`elem.clear()`). DTDs and entities are refused (`defusedxml` raises), which is `ImportRefused("wrong_file_type")`.
- Elements and fields (mark "verify with a real file" in a module docstring):
  - `Project`: `ObjectId, Id, Name, DataDate, ScheduledFinishDate, CriticalActivityFloatLimit, CriticalActivityPathType`
  - `Calendar`: `ObjectId, Name, HoursPerDay`
  - `WBS`: `ObjectId, ParentObjectId, Code, Name`
  - `Activity`: `ObjectId, Id, Name, WBSObjectId, CalendarObjectId, Type, Status, TotalFloat, FreeFloat, PlannedDuration, RemainingDuration, PhysicalPercentComplete, EarlyStartDate, EarlyFinishDate, LateStartDate, LateFinishDate, ActualStartDate, ActualFinishDate, PlannedStartDate, PlannedFinishDate`, with `IsCritical` and `IsLongestPath` used when present and Task 3's rule otherwise.
  - `Relationship`: `ObjectId, PredecessorActivityObjectId, SuccessorActivityObjectId, Type` (`Finish to Start` → `FS` …), `Lag`, and `Driving` when present.
  - `ResourceAssignment`: `ActivityObjectId, ResourceId, ResourceName, PlannedUnits, PlannedCost, ActualCost, RemainingCost`.
  - Durations and floats are in hours. Dates are ISO local `YYYY-MM-DDTHH:MM:SS`.
- `P6Project` is yielded when the first child object element of `Project` starts, which is after its scalar fields. Activities inside a project that was not chosen are passed over. Multiple projects follow Task 3's `choose_p6_project` rule.
- `def write_p6_xml(path: Path, update: SynthUpdate) -> Path` in synth.

- [ ] **Step 1: Write failing tests**
  - `test_xml_and_xer_of_same_update_yield_equal_items` (compare sets of activities and relationships)
  - `test_namespace_independent`
  - `test_is_critical_and_longest_path_used_when_present`
  - `test_relationship_driving_read_when_present`
  - `test_entity_expansion_refused`
  - `test_xml_streaming_memory_is_flat` (20 MB)
  - `test_multi_project_choice`
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run; expect PASS.**
- [ ] **Step 5: Commit** `feat(pmo): streaming P6 XML reader`

### Task 5: Schedule updates — loader, history and API

**Files:**
- Create: `backend/app/pmo/{schedule,schedule_api}.py`, `backend/alembic/versions/0021_schedule.py`
- Modify: `backend/app/pmo/{models,runner,api}.py`
- Test: `backend/tests/pmo/{test_schedule_import,test_schedule_api}.py`

**Interfaces:**
- Migration 0021 creates these tables. All have RLS, composite FKs, and insert/select only.
  - `schedule_updates(id, tenant_id, project_id, import_id, p6_project_code, p6_project_name, data_date timestamp not null, finish_date timestamp null, finish_source check in ('p6_project','max_activity'), is_baseline bool not null default false, critical_rule, critical_float_hours numeric, activity_count int, critical_count int, created_at)`. It has `unique (tenant_id, project_id, data_date)` and a unique index `(tenant_id, project_id) where is_baseline`. `bina_app` may update only `is_baseline`.
  - `schedule_calendars(id, tenant_id, update_id, source_id, name, hours_per_day)`
  - `schedule_wbs(id, tenant_id, update_id, source_id, parent_source_id, code, name, path_code)`
  - `schedule_activities(id, tenant_id, update_id, source_id, code, name, wbs_source_id, calendar_source_id, activity_type, status, total_float_hours, free_float_hours, is_critical, driving_path, original_duration_hours, remaining_duration_hours, percent_complete, early_start, early_finish, late_start, late_finish, actual_start, actual_finish, target_start, target_finish)`, with `unique (update_id, code)` and `unique (update_id, source_id)`.
  - `schedule_relationships(id, tenant_id, update_id, source_id, pred_source_id, succ_source_id, rel_type, lag_hours, driving bool null)`
  - `schedule_assignments(id, tenant_id, update_id, activity_source_id, resource_code, resource_name, target_qty, target_cost, actual_cost, remaining_cost)`
  - Each child table has `(tenant_id, update_id)` → `schedule_updates(tenant_id, id)`, plus an index on `(update_id, code)` or `(update_id, source_id)`.
- `schedule.py`:
  - `async def load_p6(session, ictx: ImportContext, items: Iterator[P6Item]) -> UUID` loads the whole update in one transaction.
  - Items before `P6Project` are buffered; more than 10,000 gives `unexpected_table_order`.
  - The data date is the file's, else `options.data_date`, else `no_data_date`. If both are given and differ, the file wins and the warning is `data_date_option_ignored`.
  - The first import sets `pmo_projects.p6_project_code`. A different code later gives `p6_project_mismatch`. An existing data date gives `data_date_exists`.
  - After the rows are in, two SQL steps run. Relationships with an end not in the update are deleted and counted as `unknown_activity` skips. `path_code` is filled by a recursive CTE (codes joined by `.`).
  - `finish_date` = `scheduled_finish`, else the maximum over activities of `coalesce(actual_finish, early_finish)`.
  - `options.is_baseline` makes this update the baseline and unflags the previous one (audited `pmo.baseline.changed`).
  - `report.imported` counts activities. `extra` counts `relationships`, `wbs` and `assignments`.
  - `P6XerImporter` and `P6XmlImporter` (`IMPORTERS["p6_xer"]`, `["p6_xml"]`) wrap `read_xer`/`read_p6_xml` + `load_p6`, and call `heartbeat` every 2,000 items.
- Query functions (Plan 05 uses them):
  - `async def list_updates(session, project_id) -> list[UpdateView]`. `UpdateView` is `{id, number, data_date, finish_date, finish_change_days: int | None, is_baseline, activity_count, critical_count, import_id}`. `number` is the 1-based position by `data_date`, computed on read. `finish_change_days` is against the previous update by data date.
  - `async def latest_update(session, project_id) -> UUID | None`
  - `async def current_baseline(session, project_id) -> UUID | None`
- API (`CAN_READ` unless noted):
  - `GET /projects/{project_id}/pmo/schedule/updates`
  - `GET /projects/{project_id}/pmo/schedule/trend` returns `[{number, data_date, finish_date, baseline_finish_date}]`.
  - `GET /projects/{project_id}/pmo/schedule/critical-path` returns `{update: UpdateView, statement_key: "critical_path_as_scheduled", activities: [...]}`, with the latest update's activities where `is_critical or driving_path`, ordered by `early_start`.
  - `GET /pmo/schedule-updates/{update_id}/activities?critical=&q=&wbs=&limit=&offset=` returns `{items, total}`. `total_float_days = total_float_hours / calendar hours_per_day` (default 8).
  - `PATCH /pmo/schedule-updates/{update_id}` takes `{is_baseline}` (`CAN_UPLOAD`).

- [ ] **Step 1: Write failing tests** (the synthetic series through upload and `drain_jobs`)
  - `test_xer_import_creates_update_with_counts_and_report`
  - `test_xml_import_creates_same_records_as_xer` (a new project)
  - `test_series_history_kept_and_trend_sorted_by_data_date`
  - `test_out_of_order_upload_numbers_follow_data_date` (Review Focus 3)
  - `test_same_data_date_refused_data_date_exists` (Review Focus 3)
  - `test_no_data_date_refused_unless_option_given`
  - `test_p6_project_mismatch_refused`
  - `test_planted_delay_moves_finish_and_shows_finish_change_days`
  - `test_critical_path_of_latest_update_uses_stored_values`
  - `test_relationship_to_missing_activity_skipped_unknown_activity`
  - `test_baseline_flag_moves_and_is_audited`
  - `test_runtime_role_cannot_update_or_delete_activities` (SQL as `bina_app` raises a permission error)
  - `test_failed_load_leaves_no_rows` (inject an error after 3 batches; then zero `schedule_*` rows)
  - `test_tenant_isolation`
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run; expect PASS**, plus `alembic downgrade -1 && alembic upgrade head`.
- [ ] **Step 5: Commit** `feat(pmo): schedule updates with stored P6 float, critical and data date`

### Task 6: Aconex mail register and attachments

**Files:**
- Create: `backend/app/pmo/{mail,mail_api}.py`, `backend/alembic/versions/0022_mail.py`
- Modify: `backend/app/pmo/{models,runner,api,settings}.py`, `backend/evals/pmo/synth.py` (`aconex_register`, `aconex_zip`, with `PlantedTrigger(mail_number, category, text)` for Plan 05)
- Test: `backend/tests/pmo/{test_mail_import,test_mail_api}.py`

**Interfaces:**
- Migration 0022 (RLS, composite FKs):
  - `mail_items(id, tenant_id, project_id, mail_number, mail_type_raw, category check in ('letter','instruction','site_instruction','rfi','rfi_response','notice','transmittal','submittal','minutes','other'), direction check in ('incoming','outgoing','other'), subject, from_user, from_org, to_users text[], to_orgs text[], cc text[], sent_on date not null, sent_at timestamp null, response_required_by date null, in_reply_to text null, thread_ref text null, thread_root text not null, status_raw, first_import_id, last_import_id, created_at, updated_at)`, with `unique (tenant_id, project_id, mail_number)` and `unique (tenant_id, id)`.
  - `mail_attachments(tenant_id, mail_id, document_id, filename, import_id, primary key (mail_id, document_id))`, with FKs to `mail_items` and `documents`.
- `mail.py`:
  - `async def load_mail(session, ictx, rows: Iterator[dict]) -> None` maps rows with profile `aconex_mail_register`.
    - The mail number is normalised (NFKC, upper case, trimmed).
    - A new number is `imported`. An existing one with any changed field is `updated` (sets `last_import_id`), otherwise `unchanged`. A repeat inside the file is `duplicate_in_file`.
    - `direction` = `outgoing` when the normalised `from_org` equals `own_organisation`, `incoming` when `to_orgs` contains it, else `other`. If `own_organisation` is unset, the warning is `own_organisation_not_set`.
    - `thread_root` is recomputed for the project after the load: `thread_ref` when present, else the root of the `in_reply_to` chain (recursive CTE, depth ≤ 1,000, cycle-safe), else its own number.
  - `async def attach_zip(ictx, zip_path: Path, user: CurrentUser) -> None`:
    - Entries are processed in transactions of 50.
    - An entry belongs to a mail whose number equals its top folder name, or whose number begins its file name followed by `_`, `-`, space or `.`.
    - Each PDF goes through `ingest_pdf(kind="correspondence")`. A duplicate links the existing document.
    - Skips: `not_pdf`, `attachment_too_large` (checked on `ZipInfo.file_size` before reading, with a bounded read), `attachment_too_many_pages`, `attachment_encrypted`, `attachment_unmatched`.
    - Caps: 5,000 entries and 2 GB uncompressed in total. Past a cap, the rest are skipped `attachment_too_large`.
    - `extra` counts `attachments_linked` and `attachments_already_linked`.
    - The actor is the import's creator, rebuilt as a `CurrentUser`.
  - `AconexImporter`: the register first (when present), then the zip. The zip matches mail already in Bina too.
- `settings.py`: a PUT that changes `own_organisation` recomputes `direction` for all project mail in the same transaction.
- API (`CAN_READ`):
  - `GET /projects/{project_id}/pmo/mail?category=&direction=&from_org=&q=&sent_from=&sent_to=&limit=&offset=` searches `q` in number and subject.
  - `GET /pmo/mail/{mail_id}` returns the mail, `attachments: [{document_id, title, filename}]` and `thread: [{id, mail_number, subject, sent_on, direction}]` ordered by `sent_on`.

- [ ] **Step 1: Write failing tests**
  - `test_register_import_counts_and_categories`
  - `test_reimport_updates_not_duplicates` (a new export with a changed status: 1 `updated`, the rest `unchanged`)
  - `test_unknown_mail_type_unmapped_and_other`
  - `test_direction_from_own_organisation_and_recomputed_on_settings_change`
  - `test_thread_root_from_in_reply_to_chain_and_cycle_safe`
  - `test_zip_links_pdfs_by_folder_and_prefix`
  - `test_zip_skips_non_pdf_encrypted_oversize_unmatched_with_reasons`
  - `test_zip_only_import_matches_existing_mail`
  - `test_duplicate_pdf_links_existing_document`
  - `test_mail_list_filters_and_thread_view`
  - `test_tenant_isolation`
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run; expect PASS.**
- [ ] **Step 5: Commit** `feat(pmo): Aconex mail register and attachment import`

### Task 7: Unifier business-process records

**Files:**
- Create: `backend/app/pmo/{unifier,unifier_api}.py`, `backend/alembic/versions/0023_unifier.py`
- Modify: `backend/app/pmo/{models,runner,api}.py`, `backend/evals/pmo/synth.py` (`unifier_export`)
- Test: `backend/tests/pmo/{test_unifier_import,test_unifier_api}.py`

**Interfaces:**
- Migration 0023 creates `unifier_records(id, tenant_id, project_id, bp_type text, category check in ('change_order','variation','rfi','other'), record_number, title, status_raw, created_on date, due_on date, amount numeric(20,4), approved_amount numeric(20,4), currency text, cost_code text, references text[], aconex_mail_ref text, first_import_id, last_import_id, created_at, updated_at)`, with `unique (tenant_id, project_id, bp_type, record_number)`, `unique (tenant_id, id)` and RLS.
- `UnifierImporter` takes `options.bp_type` (required, 1–100 characters; missing is 422 at upload) and `options.bp_category` (default `other`), with profile `unifier_bp`. Upsert follows Task 6: imported, updated or unchanged. `references` holds every mapped reference column's non-blank values.
- API (`CAN_READ`):
  - `GET /projects/{project_id}/pmo/change-records?bp_type=&category=&status=&q=&limit=&offset=`
  - `GET /pmo/change-records/{record_id}` includes confirmed links (empty until Task 9).

- [ ] **Step 1: Write failing tests**
  - `test_bp_import_counts_amounts_decimal`
  - `test_bp_type_required_422`
  - `test_reimport_updates_status`
  - `test_same_number_different_bp_type_are_two_records`
  - `test_filters`
  - `test_tenant_isolation`
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run; expect PASS.**
- [ ] **Step 5: Commit** `feat(pmo): Unifier business-process record import`

### Task 8: ERP cost — elements, balance snapshots and keyed or period lines

**Files:**
- Create: `backend/app/pmo/{cost,cost_api}.py`, `backend/alembic/versions/0024_cost.py`
- Modify: `backend/app/pmo/{models,runner,api}.py`, `backend/evals/pmo/synth.py` (`erp_export(profile_key, rows, *, xlsx: bool, title_rows: int = 0)` writes in the profile's first header aliases and number format)
- Test: `backend/tests/pmo/{test_cost_import,test_cost_api}.py`

**Interfaces:**
- Migration 0024 creates these tables. All have RLS and composite FKs, and none grants delete.
  - `cost_elements(id, tenant_id, project_id, erp_system, code, name null, created_at)`, with `unique (tenant_id, project_id, erp_system, code)` and `unique (tenant_id, id)`. `bina_app` may update `name`.
  - `cost_snapshots(id, tenant_id, project_id, import_id, erp_system, kind check in ('budget','commitment'), as_of date, line_count, left_out_count, created_at)`, insert-only.
  - `cost_snapshot_lines(id, tenant_id, snapshot_id, cost_element_id, erp_ref null, budget_version null, description, party, amount_project null, project_currency null, amount_txn null, txn_currency null, flag null check in ('no_project_amount','currency_mismatch'))`, insert-only.
  - `cost_line_sets(id, tenant_id, project_id, import_id, erp_system, mode check in ('key','period'), kinds text[], period_start null, period_end null, replaced_by_set_id null, replaced_at null)`. Only the two `replaced_*` columns may be updated.
  - `cost_lines(id, tenant_id, project_id, set_id, erp_system, kind check in ('actual_cost','supplier_invoice','customer_invoice','receipt'), erp_line_id null, row_hash text, cost_element_id, posting_date date, document_ref, description, party, amount_project null, project_currency null, amount_txn null, txn_currency null, flag null, superseded_at null, superseded_by null)`. It has a unique index `(tenant_id, project_id, erp_system, kind, erp_line_id) where superseded_at is null and erp_line_id is not null`. Only `superseded_at` and `superseded_by` may be updated.
  - "Current" means `superseded_at is null`. The current snapshot is the newest `(as_of, created_at)` per `(project, erp_system, kind)`.
- `ErpImporter`. Checks at upload time:
  - It needs `pmo_projects.currency` and `erp_system`, else 409 `pmo_settings_incomplete`.
  - The profile's `system` must be the project's `erp_system` or `any`, else 422 `profile_wrong_system`.
  - Period mode needs `period_start <= period_end`, else 422 `period_required`.
- Per row:
  - `erp_project` ≠ `erp_project_ref` (when the ref is set) is a skip `other_project`. With no ref, the warning is `no_erp_project_filter`.
  - The cost element is upserted by code, and its name is set when given.
  - No `amount_project` gives flag `no_project_amount`. A `project_currency` that differs from the project's gives flag `currency_mismatch`. Both are counted in `report.flag`.
  - `row_hash` is the sha256 of the normalised mapped values.
- Snapshot mode: one `cost_snapshots` row with `as_of = options.as_of_date` (default today in tenant time) plus its lines. Re-importing other content makes a new snapshot; it never edits the old one.
- Key mode works in SQL, never as an in-memory key set:
  - Rows are staged into `create temporary table pmo_stage_lines (...) on commit drop`.
  - Within the file, a repeated key keeps its first row; later ones skip `duplicate_in_file`. A missing key is `no_line_id`.
  - Same key and same `row_hash` as a current line: `unchanged`.
  - Same key with a different hash: the old line is superseded (`superseded_by` = new) and the new one inserted, counted `updated`.
  - A new key is inserted, counted `imported`.
- Period mode (B1, or `generic_lines` with no `line_id` mapped):
  - Rows dated outside the period skip `outside_period`.
  - A current set of the same `(project, erp_system)` that partly overlaps the period refuses `period_overlaps` with `{conflicts: [[start,end],...]}`.
  - Current sets lying wholly inside the period are replaced (`replaced_*` set, their lines superseded) in the same transaction.
- `mixed_lines` takes each row's kind from the `doc_type` value map. An unknown doc type skips `unmapped_doc_type` and is also recorded with `report.unmapped`.
- The whole import is one transaction, with `heartbeat` every 2,000 rows.
- `cost.py` queries (Plan 05 uses them):
  - `async def element_totals(session, project_id) -> list[ElementTotals]`, where `ElementTotals` is `{cost_element_id, code, name, budget, committed, actual, supplier_invoiced, billed, received}` from current, unflagged amounts only.
  - `async def left_out_counts(session, project_id) -> dict[str, int]` counts by kind and flag.
  - `async def element_lines(session, cost_element_id, kind, limit, offset)`
- API (`CAN_READ`):
  - `GET /projects/{project_id}/pmo/cost/elements` returns `{currency, items: [ElementTotals], left_out: {...}, as_of: {budget, commitment}}`.
  - `GET /pmo/cost-elements/{id}/lines?kind=&limit=&offset=`
  - `GET /pmo/cost-elements/{id}/snapshot-lines?kind=` (current snapshot)

- [ ] **Step 1: Write failing tests** (one synthetic file per built-in ERP profile)
  - `test_each_builtin_profile_imports_its_synthetic_export` (parametrised over 11 profiles; totals equal the generator's sums)
  - `test_settings_incomplete_409_and_wrong_system_422`
  - `test_same_file_refused_already_imported` (Review Focus 4)
  - `test_overlapping_export_same_ids_unchanged_not_double_counted` (Review Focus 4)
  - `test_changed_amount_supersedes_and_keeps_old_line` (Review Focus 4)
  - `test_duplicate_key_inside_file_skipped`
  - `test_b1_period_replaces_contained_sets_and_keeps_history`
  - `test_b1_partial_period_overlap_refused` (Review Focus 4)
  - `test_rows_outside_period_skipped`
  - `test_missing_project_amount_flagged_left_out_and_counted`
  - `test_currency_mismatch_flagged`
  - `test_other_erp_project_rows_skipped`
  - `test_budget_snapshots_kept_newest_is_current`
  - `test_unknown_b1_doc_type_skipped_and_unmapped`
  - `test_failure_mid_import_leaves_nothing_and_retry_gives_same_counts` (Review Focus 5: raise on the first attempt after 2 batches, then `drain_jobs`)
  - `test_runtime_role_cannot_delete_or_edit_amounts`
  - `test_tenant_isolation`
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run; expect PASS.**
- [ ] **Step 5: Commit** `feat(pmo): ERP cost import with snapshots, keyed lines and period replacement`

### Task 8a: Contract role per project (developer fit)

Added 2026-11-25 by owner approval of `docs/specs/2026-11-25-developer-fit-addendum.md` §4.1. Only the stored role and its API; no module changes behaviour on it yet (that is Plan 04b and Plan 05).

**Files:**
- Create: `backend/alembic/versions/0025_contract_role.py` (down_revision `"0024"`)
- Modify: `backend/app/projects/models.py`, `backend/app/projects/router.py`, `backend/app/pmo/reasons.py` (no new codes expected; only if needed)
- Test: `backend/tests/test_contract_role.py`

**Interfaces:**
- Produces: `projects.contract_role text not null default 'contractor' check (contract_role in ('contractor','employer','employer_agent'))`; `Project.contract_role: Mapped[str]`; `ContractRole = Literal["contractor", "employer", "employer_agent"]` in `app/projects/models.py`; `ProjectOut.contract_role`; `ProjectIn.contract_role: ContractRole = "contractor"`; `PUT /projects/{project_id}/contract-role` body `{contract_role}` → `ProjectOut`, roles `CAN_DECIDE` (admin always passes), audited `project.contract_role_changed` with `data={"from": old, "to": new}`; unchanged value → 200 with no audit event; unknown project → 404 `Project not found.`
- Later plans read `Project.contract_role`; Plan 04b makes the notices prompts role-aware.

- [ ] **Step 1: Write failing tests** in `test_contract_role.py`:
  - `test_existing_projects_default_to_contractor` (migration on a row created before 0025 → `contractor`)
  - `test_create_project_with_role` (`employer` round-trips in POST and GET `/projects`)
  - `test_change_role_is_audited` (PUT `employer_agent` → audit row with from/to)
  - `test_same_role_no_audit`
  - `test_invalid_role_422` (`owner` → 422)
  - `test_project_user_and_viewer_forbidden` (403 `forbidden`)
  - `test_unknown_project_404`
  - `test_tenant_isolation` (another tenant's project → 404)
  - `test_runtime_role_cannot_bypass_check` (direct SQL update to `'owner'` fails the check constraint)
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement** migration, model, schema fields and the PUT route.
- [ ] **Step 4: Run; expect PASS**, plus the full suite, ruff, mypy and `alembic upgrade head` in Docker.
- [ ] **Step 5: Commit** `feat(projects): contract role per project (contractor, employer, employer agent)`

### Task 9: Links between systems — rule proposals and confirmation

**Files:**
- Create: `backend/app/pmo/{links,links_api}.py`, `backend/alembic/versions/0026_links.py` (down_revision `"0025"`)
- Modify: `backend/app/pmo/{models,runner,api,unifier_api}.py`, `backend/app/worker/{queue,handlers}.py`, `backend/app/licensing/catalogue.py`
- Test: `backend/tests/pmo/{test_link_rules,test_links_api}.py`

**Interfaces:**
- Migration 0026 creates `pmo_links(id, tenant_id, project_id, kind check in ('activity_cost_element','mail_unifier','unifier_cost_element'), activity_code text null, cost_element_id null, mail_id null, unifier_record_id null, status check in ('proposed','confirmed','rejected'), basis check in ('code_match','name_match','reference_match','ai','manual'), confidence check in ('low','medium','high'), reason text null, proposed_at, decided_by null, decided_at null, reject_reason null)`.
  - A check per kind requires exactly that kind's two columns.
  - One partial unique index per kind on its pair.
  - Composite FKs to `cost_elements`, `mail_items` and `unifier_records`, plus RLS.
  - The `jobs_kind_check` constraint gains `pmo_propose_links`.
- A link to an activity uses the P6 activity **code**, which is stable across updates, not an update's row.
- `links.py`:
  - `def norm(s: str) -> str`: NFKC, Arabic-Indic digits to ASCII, upper case, every non-alphanumeric removed.
  - `async def propose_by_rules(session, tenant_id, project_id) -> dict[str, int]` (counts by kind). It uses the latest update's activities and the current records. A pair that already exists in any status is never proposed again. Rules, keeping only the best tier per activity:
    - activity ↔ cost element:
      - `norm(activity.code) == norm(element.code)`: `code_match` / high
      - `norm(wbs.path_code)` or `norm(wbs.code)` == `norm(element.code)`: `code_match` / medium, reason `"WBS {code}"`
      - token Jaccard of names ≥ 0.8: `name_match` / low
    - mail ↔ unifier:
      - `norm(mail_number)` equals `norm(aconex_mail_ref)` or a value of `references`: `reference_match` / high
      - `norm(record_number)` is a substring of `norm(subject)`: `reference_match` / medium
    - unifier (`change_order`, `variation`) ↔ element: `norm(cost_code) == norm(element.code)`: `code_match` / high
  - Job handler `propose_links_job(job, ctx)` (`ref_id` = project id) runs the rules in one transaction, then the AI step (Task 10).
  - `async def request_proposals(session, tenant_id, project_id) -> None` enqueues one job unless a queued or running one exists for the project. `run_import` calls it after every `done` import.
- API (`CAN_UPLOAD` for writes, `CAN_READ` for reads):
  - `GET /projects/{project_id}/pmo/links?status=&kind=&limit=&offset=` returns `{items: [{id, kind, status, basis, confidence, reason, left: {type, id, label}, right: {...}}], total, proposing: bool, ai_unavailable: bool}`.
  - `POST /projects/{project_id}/pmo/links` creates a manual, `confirmed` link from `{kind, activity_code?, cost_element_id?, mail_id?, unifier_record_id?}`. The activity code must exist in some update of the project (else 422 `unknown_activity`), and an existing pair is 409 `link_exists`.
  - `POST /projects/{project_id}/pmo/links/confirm` takes `{ids}` (1–5,000). Only `proposed` links of this project change. It returns `{confirmed, ignored}`.
  - `POST /projects/{project_id}/pmo/links/reject` takes `{ids, reason}`. The reason is required (1–500 characters). It applies to proposed or confirmed links; rejecting a confirmed link is the unlink.
  - `POST /projects/{project_id}/pmo/links/propose` returns 202.
  - Audit: one event per call (`pmo.links.confirmed`, `pmo.links.rejected`, `pmo.link.created`) with ids and counts.
- `async def confirmed_links(session, project_id, kind) -> list[LinkView]` (Plan 05 uses it).

- [ ] **Step 1: Write failing tests**
  - `test_norm_cases` (`"P-1.2.3"` == `"p1.2.3"`, Arabic-Indic digits)
  - `test_activity_code_match_high`
  - `test_wbs_match_medium_and_best_tier_only`
  - `test_name_match_low`
  - `test_mail_reference_in_unifier_refs`
  - `test_change_order_cost_code_match`
  - `test_rejected_pair_never_reproposed`
  - `test_import_done_requests_one_proposal_job`
  - `test_bulk_confirm_only_proposed_of_this_project`
  - `test_reject_needs_reason`
  - `test_unlink_confirmed_by_reject`
  - `test_manual_link_unknown_activity_422_and_duplicate_409`
  - `test_viewer_cannot_confirm`
  - `test_tenant_isolation`
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run; expect PASS.**
- [ ] **Step 5: Commit** `feat(pmo): cross-system link proposals and confirmation`

### Task 10: Gateway `match()` and Claude fuzzy link proposals

**Files:**
- Modify: `backend/app/ai/{types,gateway,claude_backend,fake_backend}.py`, `backend/app/pmo/links.py`, `backend/app/pmo/prompts.py` (create)
- Test: `backend/tests/ai/test_match.py`, `backend/tests/pmo/test_link_ai.py`

**Interfaces:**
- Types:
  - `@dataclass MatchItem(key: str, text: str)`
  - `@dataclass MatchRequest(task: str, left: list[MatchItem], right: list[MatchItem], instructions: str, max_pairs: int = 200)`
  - `@dataclass MatchedPair(left_key: str, right_key: str, confidence: Literal["low","medium","high"], reason: str)`
  - `@dataclass MatchResult(status: Literal["done","refused","error"], pairs: list[MatchedPair], model: str, input_tokens: int, output_tokens: int, error_code: str | None = None)`
  - `ModelBackend.match(req: MatchRequest) -> MatchResult`
- Claude backend:
  - The model and settings are as `ask`. The call is text only, with no documents and no citations.
  - Items are sent as aliases `L1…`, `R1…`, and the model writes `@@record` blocks with `left`, `right`, `confidence` and `reason`, parsed with the extract record parser (shared helper, not a copy).
  - Unknown aliases, repeated pairs and bad confidence values are dropped.
  - Errors map as in `ask`.
- `FakeBackend(match_script: dict[str, MatchResult] | None = None)` keyed by `task`. The default is no pairs.
- AI step in `propose_links_job`:
  - It covers only activity ↔ cost element.
  - The candidates are latest-update activities and elements with no link in any status after the rules.
  - Item text: activity `code — name — WBS name`; element `code — name`. Nothing else is sent.
  - Chunks: 150 left items × up to 300 right items per call (`task="pmo_link_match"`).
  - Pairs are stored `basis="ai"` with the model's confidence and reason (≤ 300 characters), `proposed`, and are never confirmed automatically.
  - A model error raises `JobStepError("ai_unavailable")`, so the job is retried. Rule proposals are already committed. The links API reports `ai_unavailable` while the project's latest proposal job is `failed`.

- [ ] **Step 1: Write failing tests**
  - `test_match_parses_pairs_and_maps_aliases` (patched SDK stream, as in `test_extract.py`)
  - `test_unknown_alias_and_duplicate_dropped`
  - `test_match_error_mapping`
  - `test_fake_match_script`
  - `test_ai_pairs_stored_proposed_basis_ai`
  - `test_ai_sees_only_unlinked_items_and_only_codes_names`
  - `test_ai_failure_keeps_rule_proposals_and_flags_ai_unavailable`
  - `test_chunking_150_by_300`
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run; expect PASS** (`tests/ai` unchanged).
- [ ] **Step 5: Commit** `feat(pmo): Claude fuzzy link proposals through gateway match()`

### Task 11: Earned value where links and a budget exist

**Files:**
- Create: `backend/app/pmo/earned_value.py`
- Modify: `backend/app/pmo/cost_api.py`
- Test: `backend/tests/pmo/test_earned_value.py`

**Interfaces:**
- `@dataclass EvActivity(code, percent: Decimal, complete: bool, weight_hours: Decimal, bl_start: datetime | None, bl_finish: datetime | None)`
- `@dataclass EvElement(cost_element_id, bac: Decimal | None, bac_source: Literal["erp_budget","p6_cost_loading"] | None, actual_to_date: Decimal, activities: list[EvActivity])`
- `@dataclass EvResult(shown: bool, reason: Literal["no_schedule","no_links","no_budget","no_baseline"] | None, data_date, pv, ev, ac, spi, cpi, cpi_reason: Literal["no_actuals"] | None, elements_counted: int, elements_left_out: int, not_in_baseline: int)`
- `def compute_ev(data_date: datetime, elements: list[EvElement]) -> EvResult` is pure.
  - Per element with a BAC: `ev = bac × Σ(p_i·w_i)/Σw_i`, where `p_i` = 1 if complete else `percent/100`.
  - `pv = bac × Σ(q_i·w_i)/Σw_i`, where `q_i` = 0 before `bl_start`, 1 at or after `bl_finish`, and linear in elapsed time in between.
  - If `Σw = 0`, equal weights are used.
  - Activities with no baseline dates are left out of both and counted in `not_in_baseline`.
  - `spi = ev/pv` if `pv > 0`. `cpi = ev/ac` if `ac > 0`, else `cpi_reason = "no_actuals"`. Both are rounded to 2 decimals (`ROUND_HALF_EVEN`).
- `async def earned_value(session, project_id) -> EvResult`. It returns `shown=False` with the first reason that applies, in this order:
  - `no_schedule`: no update
  - `no_links`: no confirmed `activity_cost_element` links
  - `no_baseline`: no baseline flagged
  - `no_budget`: no linked element has a BAC
  - Otherwise it uses the latest update for percent and data date and the baseline for `bl_start`/`bl_finish` (the baseline activity's `target_start`/`target_finish`, else early dates) and weights (`original_duration_hours`).
  - BAC is the current budget snapshot sum, else Σ `target_cost` of the latest update's assignments on linked activities when > 0.
  - Actuals are current, unflagged `actual_cost` lines with `posting_date <= data_date`.
- API: `GET /projects/{project_id}/pmo/earned-value` (`CAN_READ`) returns `EvResult`, with amounts as strings.
- Reason copy (EN):
  - `no_schedule`: "No P6 update imported yet."
  - `no_links`: "No P6 activities are linked to cost elements yet."
  - `no_baseline`: "Flag a baseline update to compute planned value."
  - `no_budget`: "Linked cost elements have no budget or cost-loaded figure."
  - `no_actuals`: "No actual cost up to the data date."

- [ ] **Step 1: Write failing tests**
  - `test_compute_ev_hand_checked_example` (2 elements, 3 activities; expected PV/EV/AC/SPI/CPI written in the test)
  - `test_linear_planned_percent_boundaries`
  - `test_zero_weights_use_equal_weights`
  - `test_not_in_baseline_counted`
  - `test_reasons_in_order` (no update → `no_schedule`; then `no_links`; `no_baseline`; `no_budget`)
  - `test_p6_cost_loading_used_when_no_erp_budget`
  - `test_flagged_and_future_actuals_excluded`
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run; expect PASS.**
- [ ] **Step 5: Commit** `feat(pmo): earned value from linked activities and budgets`

### Task 12: PMO evaluation set, profile checker and full-size file checks

**Files:**
- Create: `backend/evals/pmo/{run,check_profile}.py`, `backend/evals/pmo/README.md`, `backend/tests/pmo/test_big_files.py`
- Modify: `backend/evals/pmo/synth.py` (`synthetic_project(seed) -> SynthProject`: a 6-update P6 series with 2 planted delays, an Aconex register and zip with 4 planted triggers and 2 notices, a Unifier export with 3 change orders, and SAP, Fusion and B1 exports, with a truth table of the expected links), `.github/workflows/ci.yml` (the evals-plumbing job runs `python -m evals.pmo.run --backend fake`), `backend/evals/README.md`
- Test: `backend/tests/evals/test_pmo_eval.py`

**Interfaces:**
- `python -m evals.pmo.run --backend fake|claude [--cases-dir PATH]`:
  - It builds the synthetic project in a temporary directory and runs each reader plus `propose_by_rules` (and `match` with `--backend claude`) against an isolated test tenant in the database.
  - It prints import counts against expected counts and link precision/recall per kind and basis.
  - It exits 1 only when an import count differs from the truth table. Link scores are reported, not gated (spec: not a gate).
- `python -m evals.pmo.check_profile <profile_key> <file>` needs no database. It prints the detected header row, the proposed mapping, the missing required fields and the first 20 parse skips with reasons. The owner uses it to finalise draft profiles with real samples in `D:\dev\bina-private-evals\pmo\`.
- `test_big_files.py` (`@pytest.mark.slow`):
  - `test_100mb_xer_imports_within_lease_and_flat_memory`: `write_xer_of_size(100 MB)`, a full upload, then `drain_jobs`. The import is `done`, a heartbeat happens at least once, the worker RSS growth is < 300 MB, and it takes < 10 min.
  - `test_1m_row_cji3_csv_imports_once` (1,000,000 rows, then the same file again is `already_imported`).

- [ ] **Step 1: Write failing tests**
  - `test_truth_table_counts_match_fake_run`
  - `test_link_scoring_precision_recall`
  - `test_check_profile_reports_missing_required`
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement.** The README documents the owner hand-off: anonymised samples per ERP, one P6 update series, one Aconex export and one Unifier export go in `D:\dev\bina-private-evals\pmo\`. After `check_profile` passes on a real file, set the profile's `status: verified`.
- [ ] **Step 4: Run** `bash <runner> python -m evals.pmo.run --backend fake` (exit 0), the tests above, and the slow tests once: `bash <runner> python -m pytest -q -m slow tests/pmo/test_big_files.py`. Record the timings and memory in `backend/evals/README.md`.
- [ ] **Step 5: Commit** `feat(evals): PMO synthetic set, profile checker and large-file checks`

### Task 13: Frontend — PMO area, settings, imports and mapping

**Files:**
- Create:
  - `frontend/lib/pmo-api.ts`
  - Pages: `frontend/app/[locale]/(portal)/pmo/page.tsx`, `.../pmo/[projectId]/layout.tsx`, `.../pmo/[projectId]/{imports,settings}/page.tsx`, `.../pmo/[projectId]/imports/[importId]/page.tsx`
  - Components: `frontend/components/pmo/{PmoTabs,PmoSettingsForm,ImportUpload,ImportHistory,ImportReport,MappingEditor,ProfileBadge,DualDate,Money}.tsx` and `frontend/components/pmo/reasonText.ts`
- Modify: `frontend/lib/nav.ts`, `frontend/messages/{en,ar}.json` (`nav.pmo`; section `pmo` with every reason and error code from Task 1)
- Test: `frontend/tests/{pmo-imports,pmo-nav}.test.tsx`

**Interfaces:**
- `pmo-api.ts` mirrors the Task 1–2 shapes. Every function goes through `lib/api.ts` `request`:
  - `getPmoSettings`, `putPmoSettings`
  - `uploadImport(projectId, sourceKind, file, attachments?, options)`
  - `listImports`, `getImport`
  - `listProfiles`
  - `confirmMapping(importId, mapping, valueMaps)`
- Nav: the `erp` item is replaced by `{ key: "pmo", href: "/pmo", enabled: true, module: "pmo" }` ("PMO" / "مكتب إدارة المشاريع"). It is hidden unless `pmo` is `readable` (Plan 03 `buildNavItems`).
- `/pmo` lists projects (`GET /projects`), each linking to `/pmo/{id}/schedule`, with a link to create a project (the core projects screen). The layout tabs are Schedule, Correspondence, Change records, Cost, Imports, Links, Settings.
- Imports screen:
  - The upload panel has one source picker. P6: XER/XML, baseline checkbox, optional data date and P6 project code. Aconex: register and/or zip. Unifier: BP type and category. ERP: profile picker filtered by the project's `erp_system`, with `ProfileBadge` for drafts and as-of date or period fields as the profile's identity needs.
  - When settings are incomplete for ERP, it shows a "Set project currency and ERP first" link to Settings.
  - The history table shows source, file name, status in words, counts and created by/at.
  - `already_imported` links to the earlier import.
  - Write controls hide unless `canWrite(ent, "pmo")` and the role is `CAN_UPLOAD`.
- Import detail polls `getImport` every 3 s while the import is `queued` or `parsing`. It stops on unmount, on `done`/`failed`/`needs_mapping`, and after 15 min.
  - `ImportReport` shows the counts, skipped grouped by reason in words with row numbers, unmapped values, warnings, flags and extra counts.
  - `MappingEditor` has one select per canonical field, listing the file headers plus "Not in file", with required fields marked and the 5 sample rows. Value maps for enum fields offer the unmapped values. Submit is disabled until every required field is mapped.
- Contract role (Task 8a, developer fit): Settings shows "Our role on this contract" with Contractor / Developer (employer) / PMC or Engineer for the developer (AR: المقاول / المطور (صاحب العمل) / مدير المشروع أو المهندس عن المطور), saved by `PUT /projects/{id}/contract-role`, editable only for `CAN_DECIDE`. The `/pmo` project list shows the role per project. No screen text says "the contractor" when it means "you".

- [ ] **Step 1: Write failing tests**
  - `contract role shown and saved en and ar`
  - `nav shows PMO only when pmo readable`
  - `upload sends source kind and options`
  - `draft profile shows verify badge en and ar`
  - `erp upload blocked until settings complete`
  - `report shows counts and skipped reasons in words`
  - `polling stops on needs_mapping`
  - `mapping editor requires every required field`
  - `already_imported links to earlier import`
  - `viewer sees no upload`
- [ ] **Step 2: Run** `pnpm test`; expect FAIL.
- [ ] **Step 3: Implement.** `DualDate` wraps `formatDual`. `Money` uses `Intl.NumberFormat(locale, {style: "currency", currency})` with the value parsed from a decimal string.
- [ ] **Step 4: Run** `pnpm test && pnpm typecheck && pnpm lint`; expect PASS.
- [ ] **Step 5: Commit** `feat(web): PMO area, settings, imports and column mapping`

### Task 14: Frontend — Schedule, Correspondence and Change records

**Files:**
- Create: `.../pmo/[projectId]/{schedule,correspondence,changes}/page.tsx`, `.../pmo/[projectId]/correspondence/[mailId]/page.tsx`, `frontend/components/pmo/{ScheduleUpdates,FinishTrend,CriticalPath,MailFilters,MailList,MailThread,ChangeRecordList}.tsx`
- Modify: `frontend/lib/pmo-api.ts`, `frontend/messages/{en,ar}.json`
- Test: `frontend/tests/pmo-schedule.test.tsx`, `frontend/tests/pmo-mail.test.tsx`

**Interfaces:**
- Consumes the Task 5–7 APIs.
- Schedule:
  - The updates table shows number, data date (dual), finish date (dual), finish change in days with words ("{n} days later" / "{n} days earlier"), baseline badge, activities and critical count. The baseline toggle is shown for `CAN_UPLOAD`.
  - `FinishTrend` is an inline SVG line of finish date by update with a dashed baseline-finish line. Every point is labelled with its date, and a table version sits below for screen readers. It reads right to left in Arabic.
  - `CriticalPath` shows the exact critical-path statement from Global Constraints, then code, name, early start and finish, total float in days, and a driving badge.
- Correspondence:
  - Filters: category, direction, from organisation, sent date range, search.
  - The list shows number, subject, from → to organisation, sent (dual), reply-required-by (dual, marked "Overdue" in words when past and no reply in the thread), and attachments count.
  - The mail page shows fields, attachments (opening Plan 01's document viewer) and the thread in date order.
- Change records: filters by BP type, category and status. Amounts use `Money`.

- [ ] **Step 1: Write failing tests**
  - `updates sorted by data date with dual dates`
  - `finish change words`
  - `critical path shows statement with update number`
  - `trend has a text table`
  - `mail filters build query`
  - `thread in date order`
  - `reply overdue shown in words`
  - `arabic layout is rtl`
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** tests, typecheck, lint; expect PASS.
- [ ] **Step 5: Commit** `feat(web): PMO schedule, correspondence and change record screens`

### Task 15: Frontend — Cost, earned value and Links

**Files:**
- Create: `.../pmo/[projectId]/{cost,links}/page.tsx`, `frontend/components/pmo/{CostTable,LeftOutNotice,EarnedValuePanel,LinkList,LinkBulkBar,ManualLinkForm}.tsx`
- Modify: `frontend/lib/pmo-api.ts`, `frontend/messages/{en,ar}.json`
- Test: `frontend/tests/pmo-cost.test.tsx`, `frontend/tests/pmo-links.test.tsx`

**Interfaces:**
- Consumes the Task 8–11 APIs.
- Cost:
  - The table has one row per cost element: code, name, budget, committed, actual, supplier invoiced, billed, received. It has a totals row and the as-of dates (dual).
  - Column labels follow the project's `contract_role` (Task 8a). Contractor: as above. Employer or employer agent: "Committed (contracts awarded)", "Supplier invoiced" → "Contractor and consultant invoices", "Billed" → "Billed to buyers", "Received" → "Received from buyers". Same data and kinds; only the words change, in EN and AR.
  - `LeftOutNotice` says "{n} lines have no project-currency amount and are left out of totals." and "{n} lines are in another currency and are left out of totals.", each when its count is > 0.
  - Element drill-down lists the lines.
  - `EarnedValuePanel` shows PV, EV, AC, SPI and CPI with the data date, or the reason sentence from Task 11 when `shown` is false, or `cpi_reason`.
- Links:
  - Tabs: Proposed, Confirmed, Rejected. Kind filter.
  - Each row shows left label ↔ right label, basis and confidence in words, and the reason. AI rows carry "Suggested by Claude".
  - Select-all-on-page plus `LinkBulkBar`: Confirm, and Reject, which needs a reason.
  - `ManualLinkForm` takes a kind, then a searchable picker for each side.
  - The "Propose links again" button shows "Proposing…" while `proposing`. The `ai_unavailable` notice says "AI suggestions are unavailable right now; rule-based proposals are shown."
  - Write controls show only for `CAN_UPLOAD` and `canWrite(ent, "pmo")`.

- [ ] **Step 1: Write failing tests**
  - `cost totals row and money format`
  - `cost labels follow contract role`
  - `left out notice counts`
  - `earned value reason when not shown`
  - `bulk confirm sends selected ids`
  - `reject needs reason`
  - `ai rows labelled`
  - `viewer sees no confirm`
  - `proposing state`
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** tests, typecheck, lint; expect PASS.
- [ ] **Step 5: Commit** `feat(web): PMO cost, earned value and links screens`

### Task 16: End-to-end PMO flow and screenshots

**Files:**
- Create: `frontend/e2e/pmo.spec.ts`, `frontend/e2e/pmo_fixtures.py` (writes the synthetic files with `evals.pmo.synth` into `e2e/.pmo/`, git-ignored)
- Modify: `frontend/e2e/licence.setup.ts` (the pooled licence includes `pmo`), `frontend/e2e/fixtures.ts`, `.gitignore`, `.github/workflows/ci.yml` (the e2e job generates the PMO fixtures)
- Test: the spec itself

**Interfaces:**
- Consumes everything above with `BINA_AI_BACKEND=fake`, scripting `pmo_link_match` with one AI pair.

- [ ] **Step 1: Write the spec.**
  - `ali` creates a project, sets currency `SAR`, ERP `sap_s4hana` and own organisation.
  - `pat` uploads two XER updates (the second with a planted delay). Schedule shows two updates, the finish moved "{n} days later", and the critical-path statement.
  - `pat` uploads the Aconex CSV and zip. Correspondence lists the mail and the thread, and a PDF opens.
  - `pat` uploads the Unifier export.
  - `pat` uploads CJI3. The import stops at mapping, `pat` maps one renamed column, and the import ends `done`. Cost shows totals.
  - The same CJI3 file again shows "already imported".
  - Links shows rule and AI proposals. `pat` bulk-confirms them, and Cost shows earned value after a baseline is flagged.
  - `vic` (viewer) sees every screen and no upload or confirm button.
  - Developer fit: `ali` creates a second project with contract role "Developer (employer)". `pat` uploads one ERP export to it, and Cost shows the employer labels. The first project still shows the contractor labels.
  - Screenshots in EN and AR of Imports (with report), Schedule, Correspondence, Cost and Links go to `frontend/e2e/screenshots/`.
- [ ] **Step 2: Run** `pnpm exec playwright test e2e/pmo.spec.ts`. Expect FAIL until the wiring is complete, then fix the wiring only.
- [ ] **Step 3: Run the whole suite** and expect all green:
  - backend `bash <runner> python -m pytest -q -m "not live and not slow"`
  - mypy and ruff through the runner
  - `pnpm test`, typecheck, lint
  - all Playwright specs
  - `evals.run`, `evals.notices.run` and `evals.pmo.run` with `--backend fake`
- [ ] **Step 4: Commit** `test(e2e): PMO data foundation end to end`

---

## Done when

- All 17 tasks (1–16 plus 8a) are complete and reviewed, and CI is green on the branch.
- The slow large-file checks pass once, and their numbers are recorded in `backend/evals/README.md`. A live `evals.pmo.run --backend claude` run is recorded (not a gate).
- The owner hand-offs are listed in the final report:
  - Anonymised sample exports go in `D:\dev\bina-private-evals\pmo\`: at least one pilot per ERP, one P6 update series, one Aconex mail export and one Unifier BP export.
  - Run `evals.pmo.check_profile` on each sample and flip verified profiles to `status: verified`.
  - Confirm the P6 XML field names against a real export.
- Plan 05 can rely on these Plan 04 interfaces:
  - `list_updates`, `latest_update`, `current_baseline` and the `schedule_*` tables, with stored float, critical, driving and data date
  - `mail_items` with category, direction, thread and attachments as documents
  - `unifier_records`
  - `element_totals`, cost snapshots and lines with `erp_ref`
  - `confirmed_links` for all three link kinds
  - `ImportContext` and `IMPORTERS` for new sources
