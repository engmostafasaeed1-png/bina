# Plan 02 — Notices and Claims Engine Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A contracts manager uploads a signed contract and project letters; Bina extracts a cited notice register, flags triggering events and received notices in letters, counts confirmed deadlines down in Hijri and Gregorian dates, emails reminders, and drafts the notice letter as a Word file — with a person confirming every step.

**Architecture:** New `projects` and `notices` packages on the Plan 01 FastAPI backend, all tables tenant-isolated by row-level security. Slow AI work and reminder emails run in one database-backed worker process (`python -m app.worker`) that claims rows with `FOR UPDATE SKIP LOCKED` through `SECURITY DEFINER` functions, then works inside `tenant_session`. The AI gateway gains one method, `extract()`, that returns cited records. Next.js gets Projects, Notice register, Letters and Deadlines screens.

**Tech Stack:** as Plan 01, plus `hijridate` (Umm al-Qura), `python-docx`, `aiosmtplib`, Mailpit (local test mailbox), Keycloak Admin REST API (read-only service account).

**Spec:** `docs/specs/2026-11-23-plan-02-notices-and-claims-design.md` (approved 2026-11-23), parent `docs/specs/2026-11-22-ai-construction-platform-design.md`.

## Global Constraints

- Every Plan 01 Global Constraint still holds (repo location, cloud-neutral services, gateway-only AI, model settings, citations, RLS, 32 MB / 600 pages, fonts, colours, copy rules). Read them in `docs/plans/2026-11-22-plan-01-foundation-and-cited-document-qa.md`.
- No clock starts, stops or changes date without a person's action recorded in `audit_events`.
- A duty or event without at least one page citation is never shown as a finding; it is counted in `uncited_count` and dropped.
- Reminder steps: 14, 7, 3, 1 days before the due date and on the overdue day, sent at 08:00 tenant time. Each step ends `sent`, `skipped` (with reason), or `cancelled` (with reason). Never silent.
- Reminder emails contain only: item title, clause ref, due date (both calendars), days left, owner name, a link. Never contract or letter text.
- Hijri = Umm al-Qura. Dates stored as Gregorian `date`; shown in both calendars everywhere.
- Default tenant time zone `Asia/Riyadh`; default weekend Friday–Saturday. A deadline is the end of its due day in tenant time.
- Bina never sends a notice. Draft letters are labelled "Draft — not sent" until marked sent.
- Roles: `admin`, `contracts_manager`, `project_user`, `viewer` (Keycloak realm roles). Users are not stored in Bina.
- Real customer documents live in `D:\dev\bina-private-evals\` and are never committed.
- FIDIC text is copyrighted: checklists and synthetic contracts are written in our own words.
- New tables: `tenant_id uuid not null`, `enable_tenant_rls(table)`, and composite foreign keys `(tenant_id, x_id) → parent(tenant_id, id)` (parents get `unique (tenant_id, id)`).

## Review Focus

1. Particular Conditions change a General Conditions notice clause (28 → 14 days, renumbered, or deleted) — the register shows the amended value cited to the Particular Conditions page, and a deleted clause appears in "checklist items not found". Test in Task 6.
2. Month periods across Hijri and Gregorian month ends (31 Jan + 1 Gregorian month; 30 Jumada I + 1 Hijri month; Ramadan) — due date follows the month-end rule and the explanation shows both calendars. Test in Task 3.
3. A clock confirmed with 2 days left, or already overdue — passed steps are `skipped` with reason, one `new_deadline` email goes out at once, overdue fires. Test in Task 8.
4. Two workers running, or a worker killed mid-send — no step is sent twice by two live workers; an expired lease is retried and recorded as "resent after interruption" (a duplicate beats a missed reminder). Test in Task 10.
5. Arabic letter citing a Hijri date against an English contract — the event date converts correctly and the draft follows the contract's governing language. Tests in Task 7 and Task 11.

---

## File structure

```
backend/app/
  roles.py                      Role names, require_roles()            (Task 1)
  projects/models.py router.py  projects, contracts, contract docs     (Task 2)
  notices/calendar.py           Hijri/Gregorian, periods, explanation  (Task 3)
  worker/queue.py main.py handlers.py                                   (Task 4)
  ai/types.py gateway.py claude_backend.py fake_backend.py  extract()   (Task 5)
  notices/checklists/*.yaml checklists.py                              (Task 6)
  notices/models.py register.py prompts.py router.py                   (Tasks 6–8)
  notices/letters.py            letter reading → possible events       (Task 7)
  notices/clocks.py             clocks, reminder schedule, follow-ons  (Task 8)
  tenants/settings.py router.py time zone, weekend, holidays, letterhead (Task 9)
  directory.py                  Keycloak users (read-only)             (Task 9)
  mail.py notices/reminders.py  SMTP + reminder sending                (Task 10)
  notices/drafting.py docx_render.py                                   (Task 11)
backend/alembic/versions/0006…0013                                     (one per DB task)
backend/evals/notices/          synthetic set, runner, scoring          (Task 12)
frontend/app/[locale]/(portal)/projects/… notices/… letters/…          (Tasks 13–15)
frontend/components/notices/…   frontend/lib/hijri.ts                  (Tasks 13–15)
```

Test commands (from `backend/`): `uv run python -m pytest <path> -v`; full suite with `BINA_REQUIRE_DB=1`. Frontend (from `frontend/`): `pnpm test`, `pnpm typecheck`, `pnpm lint`, `pnpm exec playwright test`.

---

### Task 1: Roles and permission checks

**Files:**
- Create: `backend/app/roles.py`
- Modify: `keycloak/realm-bina.json` (realm roles; test users), `backend/app/documents/router.py`, `backend/app/qa/router.py`, `.env.example`
- Test: `backend/tests/test_roles.py`

**Interfaces:**
- Produces: `Role = Literal["admin","contracts_manager","project_user","viewer"]`; `require_roles(*allowed: Role) -> Callable[..., Awaitable[CurrentUser]]` (FastAPI dependency; `admin` always passes; missing role → 403 `{"detail": "You don't have permission to do this.", "code": "forbidden"}`). Constants `CAN_UPLOAD = ("contracts_manager","project_user")`, `CAN_DECIDE = ("contracts_manager",)`, `CAN_READ = ("contracts_manager","project_user","viewer")`.

- [ ] **Step 1: Write failing tests** `test_admin_passes_every_check`, `test_viewer_cannot_upload` (POST /documents → 403, code `forbidden`), `test_project_user_can_upload`, `test_user_without_any_bina_role_gets_403_on_read`, `test_forbidden_is_audited` (one `audit_events` row, outcome `refused`, action `permission.denied`).
- [ ] **Step 2: Run; expect FAIL** (`app.roles` missing).
- [ ] **Step 3: Implement `require_roles`** wrapping `current_user`; apply `CAN_UPLOAD` to `POST /documents`, `CAN_READ` to document list/get and `POST /questions`. Realm: add roles `admin` and `project_user` (keep `contracts_manager`, `viewer`); add dev test users `pat@tenant-a.test` (`project_user`) and `vic@tenant-a.test` (`viewer`) with passwords from `.env` (`PAT_PASSWORD`, `VIC_PASSWORD`, documented in `.env.example`, never committed values); give `ali@tenant-a.test` `contracts_manager` + `admin`.
- [ ] **Step 4: Run tests; expect PASS**, then the full backend suite (existing tests must still pass with their users' roles).
- [ ] **Step 5: Commit** `feat(auth): enforce roles on API routes`

### Task 2: Projects, contracts and contract documents

**Files:**
- Create: `backend/app/projects/{__init__,models,router}.py`, `backend/alembic/versions/0006_projects_contracts.py`
- Modify: `backend/app/main.py`, `backend/app/documents/models.py` (add `unique (tenant_id, id)` via migration), `backend/app/qa/models.py`
- Test: `backend/tests/projects/{test_api,test_rls}.py`

**Interfaces:**
- Produces tables: `projects(id, tenant_id, name, code, created_by, created_at)`; `contracts(id, tenant_id, project_id, title, form, governing_language, governing_law, is_main, created_at)` with `form in ('fidic_1999_red','fidic_1999_yellow','fidic_1999_silver','fidic_2017_red','fidic_2017_yellow','fidic_2017_silver','saudi_public_works','other')`, `governing_language in ('ar','en')`, `governing_law in ('SA','AE','EG','other')`; `contract_documents(tenant_id, contract_id, document_id, role)` with `role in ('general_conditions','particular_conditions','appendix','other')`, PK `(contract_id, document_id)`; `letters(id, tenant_id, project_id, contract_id, document_id, reading_status, created_at)` with `reading_status in ('queued','reading','done','failed')`.
- Produces API: `POST/GET /projects`; `POST /projects/{id}/contracts`; `GET /contracts/{id}`; `PUT /contracts/{id}/documents/{document_id}` body `{role}`; `DELETE` same path. Create/attach need `CAN_DECIDE`; reads `CAN_READ`. Exactly one `is_main` contract per project (the first one; partial unique index).
- Produces ORM `Project`, `Contract`, `ContractDocument`, `Letter` in `app/projects/models.py`; `ContractView` pydantic model with `documents: list[{document_id, title, role, page_count}]` and `has_general_conditions: bool`.
- Also: parked Plan 01 item M5 — `questions` gets composite FK `(tenant_id, document_id) → documents(tenant_id, id)`.

- [ ] **Step 1: Write failing tests** `test_create_project_and_main_contract`, `test_second_contract_is_not_main`, `test_attach_document_with_role`, `test_has_general_conditions_false_without_gc`, `test_cannot_attach_other_tenants_document` (404, and a direct SQL insert fails on the composite FK), `test_tenant_b_cannot_see_tenant_a_project` (404 at API, zero rows under `tenant_session(b)`), `test_viewer_cannot_create_project` (403).
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement** migration 0006 (tables, checks, RLS on all four, composite FKs, `documents unique (tenant_id, id)`, questions composite FK), models, router; register router in `create_app`. Every create writes an audit event (`project.created`, `contract.created`, `contract.document_attached`).
- [ ] **Step 4: Run; expect PASS.** `uv run alembic downgrade 0005 && uv run alembic upgrade head` must succeed.
- [ ] **Step 5: Commit** `feat(projects): projects, contracts and contract documents`

### Task 3: Calendar and due-date calculation

**Files:**
- Create: `backend/app/notices/{__init__,calendar}.py`
- Modify: `backend/pyproject.toml` (add `hijridate`)
- Test: `backend/tests/notices/test_calendar.py`

**Interfaces:**
- Produces: `PeriodUnit = Literal["calendar_days","working_days","months"]`; `MonthCalendar = Literal["gregorian","hijri"]`; `@dataclass Period(value: int, unit: PeriodUnit, month_calendar: MonthCalendar | None = None)` (`month_calendar` required iff `unit == "months"`); `@dataclass WorkCalendar(weekend: frozenset[int], holidays: frozenset[date])` (ISO weekday numbers, default `{5, 6}` = Fri, Sat); `to_hijri(d: date) -> HijriDate`; `from_hijri(year: int, month: int, day: int) -> date`; `format_dual(d: date, lang: Literal["en","ar"]) -> str`; `@dataclass DueDate(due: date, falls_on_non_working_day: bool, explanation_en: str, explanation_ar: str)`; `compute_due(start: date, period: Period, work: WorkCalendar) -> DueDate`.
- Rules: calendar days = start + n. Working days = count forward n days skipping weekend and holidays (start day not counted). Months = same day number in the target month, else that month's last day (Hijri months via Umm al-Qura month lengths). `falls_on_non_working_day` flags weekend/holiday due dates; the date is not moved.
- Explanation format (English): `"Event {start_dual} + {n} {unit words} = {due_dual}"`, e.g. `"Event 3 Mar 2027 (25 Shaʻban 1448) + 28 calendar days = 31 Mar 2027 (23 Ramadan 1448)"`; Arabic equivalent with Arabic month names.

- [ ] **Step 1: Write failing tests** (values computed with an independent Umm al-Qura table in the test, not with the code under test):
  `test_28_calendar_days`, `test_working_days_skip_fri_sat_and_holiday`, `test_gregorian_month_end_31_jan_plus_1_month_is_end_feb` (2027-01-31 → 2027-02-28; 2028-01-31 → 2028-02-29), `test_hijri_month_plus_1_from_30th_into_29_day_month_gives_29th`, `test_hijri_round_trip_for_every_day_1446_to_1450`, `test_due_on_saturday_flagged_not_moved`, `test_explanation_shows_both_calendars_en_and_ar`, `test_months_without_calendar_rejected` (`ValueError`), `test_date_outside_umm_al_qura_range_raises_clear_error`.
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement** with `hijridate` (`Gregorian(...).to_hijri()`, `Hijri(...).to_gregorian()`, `Hijri.month_length()`).
- [ ] **Step 4: Run; expect PASS.**
- [ ] **Step 5: Commit** `feat(notices): Hijri/Gregorian due-date calculation`

### Task 4: Job queue and worker process

**Files:**
- Create: `backend/app/worker/{__init__,queue,handlers,main}.py`, `backend/app/worker/__main__.py`, `backend/alembic/versions/0007_jobs.py`
- Modify: `docker-compose.yml` (no new service; document `uv run python -m app.worker`), `.github/workflows/ci.yml` (nothing to add unless the suite needs it)
- Test: `backend/tests/worker/{test_queue,test_worker}.py`

**Interfaces:**
- Produces table `jobs(id, tenant_id, kind, ref_id uuid, status, attempts, run_after timestamptz, lease_until timestamptz, last_error text, created_at, updated_at)`, `status in ('queued','running','done','failed')`, RLS on. Max attempts 5; backoff `30s * 2^(attempts-1)`; lease 15 min.
- Produces SQL function `claim_next_job(kinds text[]) returns table(id uuid, tenant_id uuid, kind text, ref_id uuid, attempts int)` — `SECURITY DEFINER`, owned by `bina`, `set search_path = public`, `EXECUTE` granted to `bina_app` only; selects one row where `status='queued' and run_after <= now()` or `status='running' and lease_until < now()`, `FOR UPDATE SKIP LOCKED`, sets `running`, `lease_until = now() + 15 min`, `attempts + 1`. It returns ids only — no customer content leaves RLS.
- Produces Python: `JobKind = Literal["extract_register","read_letter","draft_letter"]`; `async def enqueue(session: AsyncSession, tenant_id: UUID, kind: JobKind, ref_id: UUID) -> UUID` (inside the caller's tenant transaction); `async def claim(kinds: Sequence[JobKind]) -> ClaimedJob | None`; `async def complete(job: ClaimedJob) -> None`; `async def fail(job: ClaimedJob, error: str) -> None` (requeue with backoff, or `failed` at max attempts); `HANDLERS: dict[JobKind, Callable[[ClaimedJob, WorkerContext], Awaitable[None]]]`; `@dataclass WorkerContext(store: ObjectStore, backend: ModelBackend)` (Task 9 adds `directory: Directory`, Task 10 adds `mailer: Mailer`); `async def run_worker(ctx: WorkerContext, *, poll_seconds: float = 5.0, once: bool = False) -> None` — each loop claims and runs one job inside `tenant_session(job.tenant_id)`, then runs `send_due_reminders` (Task 10; a no-op hook until then).
- Errors: handler exceptions are logged without document text; `last_error` stores the exception class and a short message only.

- [ ] **Step 1: Write failing tests** `test_enqueue_and_claim_once` (second claim returns None), `test_two_concurrent_claims_get_different_jobs` (two connections, `asyncio.gather`), `test_failed_job_retries_with_backoff_then_fails_at_5`, `test_expired_lease_is_reclaimed`, `test_handler_runs_in_job_tenant_scope` (handler sees tenant A rows, not tenant B), `test_runtime_role_cannot_select_other_tenants_jobs`, `test_worker_once_processes_one_job`.
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement** migration 0007 (table, RLS, function, grants) and the module. `python -m app.worker` builds `WorkerContext` from settings like `lifespan` does, runs `check_runtime_role`, and loops until SIGINT/SIGTERM.
- [ ] **Step 4: Run; expect PASS.**
- [ ] **Step 5: Commit** `feat(worker): database job queue and worker process`

### Task 5: Gateway `extract()` — cited records

**Files:**
- Modify: `backend/app/ai/{types,gateway,claude_backend,fake_backend}.py`
- Test: `backend/tests/ai/test_extract.py`, `backend/tests/ai/fixtures/extract_message.json` (a recorded-shape message, hand-written)

**Interfaces:**
- Produces: `@dataclass ExtractRequest(task: str, documents: list[SourceDocument], instructions: str, max_records: int = 400)`; `@dataclass ExtractedRecord(fields: dict[str, str], citations: list[Citation])`; `@dataclass ExtractResult(status: Literal["done","refused","error"], records: list[ExtractedRecord], uncited_count: int, model: str, input_tokens: int, output_tokens: int, error_code: str | None = None)`; `ModelBackend.extract(req: ExtractRequest) -> ExtractResult`.
- Record format the model is instructed to write (part of `instructions`, owned by each caller):

```
@@record
key: value
key: value
@@end
```

- Algorithm (Claude backend): same streaming call settings as `ask` with citations on. Concatenate text blocks, keeping each block's character span; split the full text on `@@record`…`@@end`; parse `key: value` lines (keys lower-case, values trimmed, a repeated key keeps the first); a record's citations are those of blocks whose span overlaps the record's span. Records with no citation are not returned; they add to `uncited_count`. Error mapping reuses `ask`'s (`document_too_large`, `answer_cut_off`, `ai_unavailable`). Ignore text outside records.
- Fake backend: `FakeBackend(extract_script: dict[str, ExtractResult])` keyed by `task`; default returns one record `{"note": "fake"}` cited to page 1 of the first document.

- [ ] **Step 1: Write failing tests** `test_records_parsed_with_their_citations`, `test_record_without_citation_is_counted_not_returned`, `test_record_split_across_text_blocks`, `test_text_outside_records_ignored`, `test_stop_reason_max_tokens_is_answer_cut_off`, `test_fake_backend_extract_script`. Claude tests patch the SDK stream to return the fixture message (no network).
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement.** Share the request-building and error mapping with `ask` (one private helper), no second copy of the call settings.
- [ ] **Step 4: Run; expect PASS** (and `tests/ai` unchanged tests).
- [ ] **Step 5: Commit** `feat(ai): extract() returns cited records`

### Task 6: Notice register extraction and review

**Files:**
- Create: `backend/app/notices/{models,register,prompts,router,checklists}.py`, `backend/app/notices/checklists/{fidic_1999,fidic_2017,saudi_public_works}.yaml`, `backend/alembic/versions/0008_notice_register.py`
- Modify: `backend/app/worker/handlers.py`, `backend/app/main.py`
- Test: `backend/tests/notices/{test_register,test_register_api,test_checklists}.py`

**Interfaces:**
- Produces tables: `registers(id, tenant_id, contract_id, version, status, gc_missing bool, uncited_count, unmatched_checklist jsonb, model, created_at)` with `status in ('reading','ready','failed')`; `notice_duties(id, tenant_id, register_id, contract_id, clause_ref, title, kind, trigger_text, period_value, period_unit, month_calendar, awareness_rule, from_party, to_party, consequence, source_role, standard_only bool, citations jsonb, legal_note, follow_on_refs text[], checklist_key, status, decided_by, decided_at, reject_reason)`, `kind in ('notice_to_send','claim','reply_to_received')`, `status in ('proposed','confirmed','rejected')`.
- Checklist YAML item: `{key, clause_ref, title, kind, typical_period: "28 calendar_days", follow_on: [keys], note}`; file has `verified: false` and `verified_by: null` at top. FIDIC 2017 includes at least 20.2.1 (28 days), 20.2.4 (84 days), 20.2.6 monthly updates, 3.7.2 Engineer's 42-day response, 8.5 extension notice, 13.3.1 variation, 1.9 delayed drawings, 4.12 unforeseeable conditions, 16.1 suspension, 18.2 exceptional event (14 days). FIDIC 1999: 20.1 (28/42 days), 8.4, 1.9, 4.12, 13.7, 16.1, 19.2. Saudi public works: the notice/claim provisions of the government contract written in our own words, marked `verified: false`.
- Produces: `async def start_extraction(session, user, contract_id) -> Register` (creates `registers` row `reading`, enqueues `extract_register`); handler `extract_register(job, ctx)` loads the contract's documents (GC + PC + appendices, order: PC first, then GC), calls `backend.extract` with `REGISTER_INSTRUCTIONS` and the checklist for the contract form, maps records to duties (`status='proposed'`), sets `gc_missing`, `standard_only` (record says the duty comes only from the checklist), `unmatched_checklist` (checklist keys with no duty), `legal_note` for `governing_law == 'AE'` time bars (`"UAE law may soften this time bar; check with counsel."`). Re-extraction makes `version + 1`; confirmed duties of older versions stay untouched and are shown as "previous version".
- Record keys the prompt demands: `clause_ref, title, kind, trigger, period_value, period_unit, month_calendar, awareness_rule, from_party, to_party, consequence, source_role, follow_on, checklist_key, standard_only`.
- API: `POST /contracts/{id}/register` (`CAN_DECIDE`, 202 with register id); `GET /contracts/{id}/register` (`CAN_READ`: latest register, duties, `gc_missing`, `unmatched_checklist`, `checklists_verified`); `POST /duties/{id}/confirm` body may correct `period_value`, `period_unit`, `month_calendar` (`CAN_DECIDE`); `POST /duties/{id}/reject` body `{reason}` required (`CAN_DECIDE`). Each decision is audited (`duty.confirmed`, `duty.rejected`).

- [ ] **Step 1: Write failing tests** (FakeBackend scripted by `task="notice_register"`):
  `test_extraction_creates_proposed_duties_with_citations`, `test_pc_amendment_wins_over_gc` (scripted record cites PC page with 14 days), `test_deleted_clause_listed_in_unmatched_checklist`, `test_gc_missing_flag_and_standard_only_duties`, `test_uae_contract_gets_time_bar_note`, `test_confirm_requires_contracts_manager`, `test_reject_requires_reason`, `test_reextract_is_new_version_and_keeps_confirmed`, `test_months_duty_cannot_be_confirmed_without_calendar` (422), `test_checklists_load_and_are_unverified`.
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement.** Prompt text in `prompts.py` tells the model: read PC over GC, one record per duty, cite the clause wording, use the checklist only as a list of what to look for, never invent clause text, mark `standard_only: yes` when the duty is known only from the checklist because GC is absent.
- [ ] **Step 4: Run; expect PASS.**
- [ ] **Step 5: Commit** `feat(notices): cited notice register with checklist cross-check`

### Task 7: Letter reading and possible events

**Files:**
- Create: `backend/app/notices/letters.py`, `backend/alembic/versions/0009_events.py`
- Modify: `backend/app/notices/{models,prompts,router}.py`, `backend/app/worker/handlers.py`
- Test: `backend/tests/notices/{test_letters,test_letters_api}.py`

**Interfaces:**
- Produces table `possible_events(id, tenant_id, letter_id, contract_id, duty_id null, kind, what, event_date date, event_date_text, confidence, citations jsonb, source, status, decided_by, decided_at, dismiss_reason)`; `kind in ('trigger','received_notice')`, `confidence in ('low','medium','high')`, `source in ('ai','manual')`, `status in ('proposed','confirmed','dismissed')`.
- API: `POST /projects/{id}/letters` multipart (`CAN_UPLOAD`): ingests the PDF with Plan 01 `ingest_pdf` (kind `correspondence`), creates `letters` row (contract = form field `contract_id` or the main contract), enqueues `read_letter`; 409 if the contract has no confirmed duties (`code: "register_not_confirmed"`). `GET /letters/{id}` with `reading_status` and its events. `POST /contracts/{id}/events` manual event `{duty_id, what, event_date}` (`CAN_UPLOAD`, `source='manual'`, status `proposed`). `POST /events/{id}/dismiss` `{reason}` (`CAN_DECIDE`). Confirm is in Task 8.
- Handler `read_letter(job, ctx)`: sends the letter PDF and the confirmed duties (as text: clause, title, trigger, period) to `backend.extract` with `task="letter_events"`; record keys `kind, duty_clause_ref, what, event_date, event_date_text, confidence`. `event_date` is ISO Gregorian; if the model gives only `event_date_text` in Hijri (e.g. `"١٢ جمادى الأولى ١٤٤٨"` or `"12 Jumada I 1448"`), convert with `calendar.from_hijri` via `parse_hijri_text(text: str) -> date | None` in `letters.py`; unparseable → `event_date = null` and the reviewer must enter it on confirm.
- Dismissals export: `GET /contracts/{id}/events/dismissed.csv` (`CAN_DECIDE`) for the test set.

- [ ] **Step 1: Write failing tests** `test_upload_letter_enqueues_reading`, `test_letter_rejected_when_register_not_confirmed`, `test_reading_creates_proposed_events_with_citations`, `test_received_notice_event_kind`, `test_hijri_event_date_text_converted` (Arabic digits and English transliteration), `test_unknown_duty_ref_kept_with_null_duty`, `test_dismiss_requires_reason_and_is_audited`, `test_manual_event`, `test_dismissed_csv_contains_reason_not_letter_text`, `test_project_user_cannot_dismiss`.
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run; expect PASS.**
- [ ] **Step 5: Commit** `feat(notices): read letters for triggering events and received notices`

### Task 8: Clocks, reminder schedule and follow-on deadlines

**Files:**
- Create: `backend/app/notices/clocks.py`, `backend/alembic/versions/0010_clocks.py`
- Modify: `backend/app/notices/{models,router}.py`
- Test: `backend/tests/notices/{test_clocks,test_schedule,test_clocks_api}.py`

**Interfaces:**
- Produces tables `clocks(id, tenant_id, contract_id, duty_id, event_id null, parent_clock_id null, start_date, start_reason, due_date, owner_user_id, status, sent_on, signed_copy_document_id, withdraw_reason, created_by, created_at)`, `status in ('proposed','running','sent','withdrawn')`; `reminder_steps(id, tenant_id, clock_id, generation int, step, send_at timestamptz, status, reason, attempts, lease_until, sent_at)`, `step in ('d14','d7','d3','d1','overdue','new_deadline')`, `status in ('pending','sending','sent','skipped','cancelled','failed')`, `unique (clock_id, generation, step)`.
- Produces: `def plan_steps(due: date, now: datetime, tz: ZoneInfo) -> list[PlannedStep]` (pure: `send_at` = 08:00 tz on due−14/−7/−3/−1 and on due+1 for `overdue`; steps with `send_at <= now` become `skipped` with reason `"clock started after this step"`, and if any were skipped a `new_deadline` step at `now`); `async def confirm_event(session, user, event_id, *, start_date: date | None, owner_user_id: str) -> Clock`; `async def edit_start(session, user, clock_id, start_date, reason) -> Clock` (new generation: unsent steps of the old generation → `cancelled` "start date changed"; sent steps are not re-created); `async def mark_sent(session, user, clock_id, sent_on: date, signed_copy_document_id: UUID) -> list[Clock]` (cancels unsent steps "notice sent"; returns proposed follow-on clocks, one per `follow_on_refs` duty that is confirmed, `start_date = sent_on`); `async def confirm_proposed(session, user, clock_id, owner_user_id) -> Clock`; `async def withdraw(session, user, clock_id, reason) -> Clock`; `async def reopen(session, user, clock_id) -> Clock` (new generation, fresh schedule).
- API (`CAN_DECIDE` unless noted): `POST /events/{id}/confirm` `{start_date?, owner_user_id}`; `PATCH /clocks/{id}/start` `{start_date, reason}`; `POST /clocks/{id}/sent` `{sent_on, signed_copy_document_id}`; `POST /clocks/{id}/confirm`; `POST /clocks/{id}/withdraw` `{reason}`; `POST /clocks/{id}/reopen`; `GET /deadlines` (`CAN_READ`, running and proposed clocks across the tenant, sorted by due date, each with `days_left`, `due_dual_en`, `due_dual_ar`, `explanation_en/ar`, `falls_on_non_working_day`, `urgency in ('overdue','le7','le14','later')`); `GET /clocks/{id}` with steps and history.
- Due date = `compute_due(start, duty period, tenant WorkCalendar)` (tenant settings from Task 9; until then defaults). `days_left` counted in tenant time.

- [ ] **Step 1: Write failing tests** `test_plan_steps_all_future`, `test_plan_steps_2_days_left_skips_and_adds_new_deadline`, `test_plan_steps_already_overdue`, `test_confirm_event_creates_running_clock_and_steps`, `test_event_without_date_needs_start_date` (422), `test_edit_start_cancels_unsent_and_keeps_sent`, `test_mark_sent_proposes_follow_on_84_day_claim`, `test_follow_on_not_running_until_confirmed`, `test_withdraw_requires_reason_cancels_steps`, `test_deadlines_sorted_with_urgency_and_dual_dates`, `test_every_clock_action_audited`, `test_viewer_cannot_confirm`.
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run; expect PASS.**
- [ ] **Step 5: Commit** `feat(notices): deadline clocks with reminder schedule and follow-ons`

### Task 9: Tenant settings and user directory

**Files:**
- Create: `backend/app/tenants/{__init__,settings,router}.py`, `backend/app/directory.py`, `backend/alembic/versions/0011_tenant_settings.py`
- Modify: `keycloak/realm-bina.json` (confidential client `bina-directory` with service account, realm-management roles `view-users` and `query-users` only), `backend/app/config.py` (`directory_client_id`, `directory_client_secret: SecretStr`, `public_app_url`), `.env.example`, `backend/app/notices/clocks.py` (use tenant settings)
- Test: `backend/tests/tenants/test_settings.py`, `backend/tests/test_directory.py`

**Interfaces:**
- Produces tables `tenant_settings(tenant_id pk, timezone text default 'Asia/Riyadh', weekend int[] default '{5,6}', letterhead_key text null)`, `tenant_holidays(tenant_id, day date, name, pk (tenant_id, day))`.
- Produces: `async def get_work_settings(session, tenant_id) -> tuple[ZoneInfo, WorkCalendar]` (defaults when no row); API `GET/PUT /settings` and `GET/PUT/DELETE /settings/holidays/{day}` (`admin`); `PUT /settings/letterhead` multipart `.docx` (`admin`; ≤ 5 MB; must be a zip containing `[Content_Types].xml` and `word/document.xml`; stored in object storage under `tenants/{tenant_id}/letterhead.docx`, not in `documents`); `DELETE /settings/letterhead`.
- `WorkerContext` gains `directory: Directory`.
- Produces: `@dataclass DirectoryUser(user_id: str, name: str, email: str, roles: frozenset[str])`; `class Directory(Protocol): async def users(self, tenant_id: UUID) -> list[DirectoryUser]`; `KeycloakDirectory` (client-credentials token, `GET /admin/realms/bina/users?q=tenant_id:{id}&briefRepresentation=true` plus `GET /admin/realms/bina/users/{id}/role-mappings/realm`, cached 5 minutes per tenant, never logs tokens); `FakeDirectory(users: dict[UUID, list[DirectoryUser]])`. API `GET /directory/users` (`CAN_READ`) for the owner picker.
- `clocks.confirm_event` rejects an `owner_user_id` not in the tenant directory (422 `unknown_owner`).

- [ ] **Step 1: Write failing tests** `test_default_settings`, `test_weekend_change_moves_working_day_due_date`, `test_holiday_counted`, `test_only_admin_changes_settings`, `test_keycloak_directory_filters_by_tenant` (httpx MockTransport), `test_directory_cache_expires`, `test_unknown_owner_rejected`.
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement.** Live check: with Compose Keycloak up, `KeycloakDirectory.users(tenant_a)` returns ali, pat, vic and not sara (`-m live`-style test marked `keycloak`, skipped when Keycloak is not reachable).
- [ ] **Step 4: Run; expect PASS.**
- [ ] **Step 5: Commit** `feat: tenant work calendar settings and read-only user directory`

### Task 10: Email reminders

**Files:**
- Create: `backend/app/mail.py`, `backend/app/notices/reminders.py`, `backend/app/notices/email_templates.py`, `backend/alembic/versions/0012_reminder_claim.py`
- Modify: `docker-compose.yml` (service `mail`: image `axllent/mailpit` pinned to a release tag that pulls, SMTP 1025, UI 8025), `backend/app/config.py` (`smtp_host`, `smtp_port`, `smtp_from`, `smtp_username`, `smtp_password: SecretStr`, `smtp_starttls: bool`), `backend/app/worker/main.py`, `backend/pyproject.toml` (`aiosmtplib`), `.env.example`
- Test: `backend/tests/notices/{test_reminders,test_email_templates}.py`, `backend/tests/test_mail.py`

**Interfaces:**
- Produces SQL `claim_due_reminders(max_rows int) returns table(id uuid, tenant_id uuid)` — `SECURITY DEFINER`, picks `status='pending' and send_at <= now()` or `status='sending' and lease_until < now()`, `FOR UPDATE SKIP LOCKED`, sets `sending`, `lease_until = now() + 10 min`, `attempts + 1`.
- Produces: `class Mailer(Protocol): async def send(self, to: list[str], subject: str, text: str, html: str) -> None`; `SmtpMailer(settings)`; `MemoryMailer` (tests). `def render_reminder(clock_summary: ReminderContext, lang: Literal["en","ar"]) -> tuple[str, str, str]` (subject, text, html) — fields only: title, clause ref, due date dual, days left, owner name, link `{public_app_url}/{lang}/notices/{clock_id}`. `async def send_due_reminders(ctx: WorkerContext, max_rows: int = 50) -> int`.
- `WorkerContext` gains `mailer: Mailer`.
- Behaviour: recipients = owner + every `contracts_manager` in the tenant directory (deduplicated); language = contract `governing_language`. A step whose clock is no longer `running` → `cancelled` with reason. A reclaimed expired lease sends again with `reason = "resent after interruption"`. Send failure → back to `pending` with `send_at + 5 min * attempts`, `failed` after 5 attempts (shown on the clock's History tab). The worker loop calls `send_due_reminders` every poll.

- [ ] **Step 1: Write failing tests** `test_due_step_sent_once_to_owner_and_managers`, `test_two_concurrent_senders_send_each_step_once`, `test_expired_lease_resent_with_reason`, `test_step_of_withdrawn_clock_cancelled`, `test_smtp_failure_retries_then_failed`, `test_email_contains_no_contract_text` (scripted duty trigger text and letter `what` must not appear in subject/text/html), `test_arabic_email_rtl_and_dual_date`, `test_smtp_mailer_against_mailpit` (skipped when Mailpit is down; checks Mailpit's `/api/v1/messages`).
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run; expect PASS.**
- [ ] **Step 5: Commit** `feat(notices): email reminders from the worker`

### Task 11: Draft notice letters as Word files

**Files:**
- Create: `backend/app/notices/{drafting,docx_render}.py`, `backend/alembic/versions/0013_letter_drafts.py`
- Modify: `backend/app/notices/{models,router,prompts}.py`, `backend/app/worker/handlers.py`, `backend/pyproject.toml` (`python-docx`)
- Test: `backend/tests/notices/{test_drafting,test_docx_render}.py`

**Interfaces:**
- Produces table `letter_drafts(id, tenant_id, clock_id, language, version, status, reference, addressee, subject, body, citations jsonb, model, created_by, created_at)`, `language in ('ar','en')`, `status in ('generating','ready','failed')`.
- API (`CAN_DECIDE`): `POST /clocks/{id}/drafts` `{language?}` (default contract `governing_language`; 202, enqueues `draft_letter`); `GET /clocks/{id}/drafts`; `PUT /drafts/{id}` edits `addressee, subject, body` (new version); `GET /drafts/{id}.docx` downloads.
- Handler `draft_letter(job, ctx)`: `backend.extract` with `task="notice_letter"`, inputs: duty, event, its cited letter pages and contract clause pages; one record with keys `reference, addressee, subject, body`; the body must cite the clause and the event; uncited → draft `failed` with code `no_source`.
- `def render_docx(draft: LetterDraft, *, letterhead: bytes | None, sent: bool, date_dual: str) -> bytes`: start from the letterhead `.docx` if given, else a blank document; add reference, date (both calendars), addressee, subject, clause reference line, body paragraphs; for Arabic set section and paragraph `w:bidi` and run `w:rtl`, font IBM Plex Sans Arabic with `w:cs` font slot; header line `"Draft — not sent"` / `"مسودة — لم تُرسل"` in red `#c62f2f` unless `sent`.

- [ ] **Step 1: Write failing tests** `test_draft_generated_in_governing_language`, `test_english_option_for_arabic_contract`, `test_uncited_draft_fails_no_source`, `test_edit_creates_new_version`, `test_docx_arabic_paragraphs_are_bidi_and_rtl` (inspect XML with python-docx), `test_docx_uses_letterhead_header`, `test_docx_draft_label_until_sent`, `test_docx_dual_date_line`, `test_letterhead_upload_rejects_non_docx` (the Task 9 endpoint; tested here because this task first uses the file).
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run; expect PASS.** Open one generated Arabic `.docx` in Word or LibreOffice (`soffice --headless --convert-to pdf`) and check the text runs right to left; save the PDF as a screenshot artefact under `backend/tests/notices/out/` (git-ignored).
- [ ] **Step 5: Commit** `feat(notices): draft notice letters as Word files`

### Task 12: Notices accuracy evaluation

**Files:**
- Create: `backend/evals/notices/{__init__,run,scoring,build_pdfs}.py`, `backend/evals/notices/cases/{synthetic_contract_fidic2017.yaml,letters.yaml}`, `backend/evals/notices/fonts/IBMPlexSansArabic-Regular.ttf` (OFL), `backend/evals/notices/README.md`
- Modify: `.github/workflows/ci.yml` (evals-plumbing job also runs `python -m evals.notices.run --backend fake --min-recall 1.0`), `.github/workflows/evals-live.yml`, `backend/evals/README.md`
- Test: `backend/tests/evals/test_notices_scoring.py`

**Interfaces:**
- Case format: contract case `{id, documents: [{path or build, role}], form, governing_language, expected_duties: [{clause_ref, kind, period_value, period_unit, month_calendar?}]}`; letter case `{id, contract_case, letter: {path or build}, expected_events: [{duty_clause_ref, kind, event_date}]}`. `build:` entries are text that `build_pdfs.py` renders to PDF with fpdf2 (Arabic with the bundled font and text shaping). Paths may point into `D:\dev\bina-private-evals\` via `--cases-dir`.
- Scoring: duty recall/precision matched on `(normalised clause_ref, kind)`; a matched duty with a wrong period counts as a miss; event recall matched on `(duty_clause_ref, kind)` and exact `event_date`; due-date correctness on expected `(start, period) → due` pairs from the case. Output table and totals; exit 1 if duty recall `< --min-recall`.
- Synthetic set (in git, our own wording): one FIDIC-2017-style contract with GC + PC (PC changes 20.2.1 from 28 to 14 days and deletes 1.9), 6 letters (3 triggering events, 2 received notices, 1 with nothing), one letter in Arabic with a Hijri date.
- Answer-key workflow for real documents (README): `python -m evals.notices.draft_key <contract.pdf>` writes a draft YAML for the owner's contracts person to correct; only files with `verified_by:` set are scored.

- [ ] **Step 1: Write failing tests** `test_recall_and_precision`, `test_wrong_period_is_a_miss`, `test_clause_ref_normalisation` (`"Sub-Clause 20.2.1"` == `"20.2.1"`), `test_unverified_real_key_skipped`.
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement**; fake backend is scripted from the cases (as Plan 01's oracle).
- [ ] **Step 4: Run** `uv run python -m evals.notices.run --backend fake --min-recall 1.0` → exit 0; then live `--backend claude` on the synthetic set and record recall/precision in `backend/evals/README.md`.
- [ ] **Step 5: Commit** `feat(evals): notices accuracy evaluation`

### Task 13: Frontend — projects, contracts and notice register

**Files:**
- Create: `frontend/app/[locale]/(portal)/projects/page.tsx`, `.../projects/[id]/page.tsx`, `.../contracts/[id]/register/page.tsx`, `frontend/components/notices/{ProjectSwitcher,ContractDocuments,RegisterTable,DutyReview,ChecklistGaps}.tsx`, `frontend/lib/hijri.ts`, `frontend/lib/notices-api.ts`
- Modify: `frontend/components/shell/TopBar.tsx` (real project switcher), `frontend/lib/nav.ts` (`notices` enabled → `/notices`), `frontend/messages/{en,ar}.json` (new `projects`, `register` sections)
- Test: `frontend/tests/{hijri,register}.test.tsx`

**Interfaces:**
- Consumes: Task 2, 6 APIs. Role shown from the token's `realm_access.roles`; buttons a role can't use are hidden, and a 403 still shows the localised `forbidden` message.
- Produces: `formatDual(isoDate: string, locale: "en"|"ar"): string` using `Intl.DateTimeFormat(locale + "-u-ca-islamic-umalqura")` — must match the backend's `format_dual` for the test dates.
- Register screen: banner when `gc_missing`; "Checklist not verified" badge while `checklists_verified` is false; table columns clause, title, kind, period (with calendar), from → to, status, source page link (opens the document at the page, reusing Plan 01's citation link); Confirm (with editable period/calendar) and Reject (reason required) for `contracts_manager`.

- [ ] **Step 1: Write failing tests** `formatDual matches backend samples (3 dates, en and ar)`, `register shows gc banner`, `reject requires a reason`, `viewer sees no confirm button`, `months duty requires calendar before confirm`.
- [ ] **Step 2: Run** `pnpm test`; expect FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `pnpm test && pnpm typecheck && pnpm lint`; expect PASS.
- [ ] **Step 5: Commit** `feat(web): projects, contracts and notice register screens`

### Task 14: Frontend — letters and event review

**Files:**
- Create: `.../projects/[id]/letters/page.tsx`, `.../letters/[id]/page.tsx`, `frontend/components/notices/{LetterUpload,EventReview,ManualEvent,OwnerPicker}.tsx`
- Modify: `frontend/messages/{en,ar}.json` (`letters`, `events`)
- Test: `frontend/tests/events.test.tsx`

**Interfaces:**
- Consumes: Task 7, 8 (`POST /events/{id}/confirm`), 9 (`GET /directory/users`) APIs.
- Letter page polls `GET /letters/{id}` every 3 s while `reading_status` is `queued` or `reading` (stops on unmount, on `done`/`failed`, and after 15 min). Each event: what, date (dual), matched duty, confidence in words, citation link; Confirm opens a form with start date (pre-filled, editable, required if empty), owner picker; Dismiss requires a reason.

- [ ] **Step 1: Write failing tests** `polling stops when done`, `confirm needs owner`, `dismiss needs reason`, `received notice shows reply label`, `upload blocked message when register not confirmed`.
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** tests, typecheck, lint; expect PASS.
- [ ] **Step 5: Commit** `feat(web): letter upload and event review`

### Task 15: Frontend — Deadlines home, clock detail and letter draft

**Files:**
- Create: `.../notices/page.tsx` (Deadlines), `.../notices/[id]/page.tsx` (clock detail), `frontend/components/notices/{DeadlineList,ClockTabs,DraftEditor,MarkSentDialog,FollowOnProposals}.tsx`
- Modify: `frontend/app/[locale]/(portal)/page.tsx` (home = Deadlines), `frontend/messages/{en,ar}.json` (`deadlines`, `clock`, `draft`)
- Test: `frontend/tests/deadlines.test.tsx`

**Interfaces:**
- Consumes: Task 8, 10, 11 APIs.
- Deadlines: rows sorted by due date; urgency colour **and** words and icon (`overdue` red, `le7` red with hazard edge, `le14` orange, `later` neutral); days left; both dates; non-working-day warning; proposed follow-ons in their own "Needs confirmation" group.
- Clock detail tabs: General (duty, event, explanation text, owner), Evidence (citations), Letter draft (generate, edit, download `.docx`, language switch), History (audit trail and every reminder step with status and reason). Mark sent: date + signed copy upload (required). Withdraw: reason required.

- [ ] **Step 1: Write failing tests** `deadlines sorted and labelled with words`, `hazard edge only on 7 days or less`, `mark sent requires signed copy`, `history lists skipped steps with reason`, `download link points to docx`.
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** tests, typecheck, lint; expect PASS.
- [ ] **Step 5: Commit** `feat(web): deadlines home, clock detail and letter drafts`

### Task 16: End-to-end flow and screenshots

**Files:**
- Create: `frontend/e2e/notices.spec.ts`
- Modify: `frontend/e2e/fixtures.ts` (seed a project, contract with the synthetic GC + PC, confirmed register via API as `ali`), `.github/workflows/ci.yml` (e2e job starts the worker and Mailpit)
- Test: the spec itself

**Interfaces:**
- Consumes everything above with `BINA_AI_BACKEND=fake` scripted for the synthetic set.

- [ ] **Step 1: Write the spec**: `ali` extracts and confirms the register → `pat` uploads a letter → `ali` confirms the 20.2.1 event with owner `pat` → Deadlines shows it with both dates → Mailpit received the `new_deadline` or `d14` email with no letter text → generate draft, download `.docx` → mark sent with signed copy → follow-on 20.2.4 proposed. Also `vic` (viewer) sees Deadlines but no Confirm buttons. Screenshots EN and AR of register, event review, Deadlines and clock detail into `frontend/e2e/screenshots/` (git-ignored).
- [ ] **Step 2: Run** `pnpm exec playwright test e2e/notices.spec.ts`; expect FAIL until wiring is complete, then fix wiring only (no feature changes).
- [ ] **Step 3: Run the whole suite**: backend (`BINA_REQUIRE_DB=1`), `pnpm test`, typecheck, lint, all Playwright specs, `evals.run --backend fake`, `evals.notices.run --backend fake`; expect all green.
- [ ] **Step 4: Commit** `test(e2e): notices flow end to end`

---

## Done when

- All 16 tasks complete and reviewed; CI green on the branch.
- Live: `evals.notices.run --backend claude` on the synthetic set recorded in `backend/evals/README.md`; real-document results recorded for whatever answer keys the owner's contracts person has verified (not a gate).
- Owner hand-offs listed in the final report: verify the three checklists; verify answer keys in `D:\dev\bina-private-evals\`; set SMTP settings for production.
