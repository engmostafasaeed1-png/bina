# Developer-first (Plan 10) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give developer (employer-side) projects a Claims list and a claim review page, built on the existing clocks, with a believable developer demo story and developer defaults.

**Architecture:** A thin `claims` table points at a confirmed other-side notice event and its received clock. It adds the claimed days, the claimed activity codes and a review status. Timing, response clocks, citations and drafting reuse the notices module. Schedule evidence reads `schedule_activities` from two P6 updates. The frontend adds a Claims tab to the project's Contract page and a review page.

**Tech Stack:** FastAPI, SQLAlchemy async, Alembic, Postgres with row-level security, pytest (backend); Next.js 15, next-intl, Tailwind v4, Vitest (frontend).

**Spec:** `docs/specs/2026-11-30-developer-first-design.md`

## Global Constraints

- A claim exists only on projects whose `contract_role` is `employer` or `employer_agent`. Contractor projects behave exactly as today.
- The product never says a claim is "time-barred", "rejected" or "valid". It shows dates, days late, float and clauses. A person decides. Copy under the timing reads (EN): "Dates and float are evidence. The decision is yours and your Engineer's."
- Every new screen and letter has English and Arabic copy. Dates are shown with Hijri beside Gregorian (the existing `DualDate` / `formatDual`).
- The claim `status` values are exactly `open`, `under_review`, `responded`, `closed`.
- Only `contracts_manager` and `admin` may change a claim. Everyone with the notices module may read.
- No new third-party libraries. No change to e2e speed budgets.
- AI calls go only through the existing gateway. The demo tenant uses `ScriptedDemoBackend` at no cost. No paid call without the owner's OK.
- Stage by path only. Commits end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Backend tests:
  ```
  MSYS_NO_PATHCONV=1 docker exec -e BINA_REQUIRE_DB=1 -w /repo/backend bina-e2e-api uv run --no-sync python -m pytest <path> -q
  ```
  Stop `bina-e2e-worker` while they run, and start it again afterwards.
- Frontend tests:
  ```
  cd frontend && npx vitest run <path> --maxWorkers=1
  ```
  Type check:
  ```
  NODE_OPTIONS=--max-old-space-size=4096 npx tsc --noEmit -p .
  ```
- Run prettier and eslint only on the files you changed, never on whole folders.

## Ruling (deviation from spec §5.7, owner to confirm at plan review)

The scripted, cost-free AI is bound to one demo tenant (`platform_settings.demo_tenant_id`, `ai/gateway.py:12-18`). So the developer story goes into the **existing demo company's developer project** instead of a second demo company. The project is renamed "Al-Rimal Residences — Phase 1". The other side becomes "Najd Build Co.", and the project gets its own P6 series. The company name "Demo — Wadi Al-Noor Contracting" stays, as decided earlier.

## Review Focus

1. A project that is switched from employer to contractor after claims exist: the claims list still loads, and new contractor-side confirmations create no claims.
2. The same notice event confirmed twice, or a claim's clock re-received: there is still one claim per event (unique `notice_event_id`), not a 500.
3. No P6 updates, an update older than the event that is missing, or a claimed activity code missing from an update: the evidence says so per update, with no error.
4. An unknown awareness date (the event has no `event_date` and the clock has no start): timing shows "not stated" and no days-late figure.
5. Another tenant's claim id: 404, never data, under row-level security.

---

### Task 1: The `claims` table, the event's claimed values, and claim creation on confirm

**Files:**
- Create: `backend/alembic/versions/0034_claims.py`
- Create: `backend/app/notices/claims.py`
- Modify: `backend/app/notices/models.py` (add `Claim`, and `PossibleEvent.claimed_days`, `PossibleEvent.activity_codes`)
- Modify: `backend/app/notices/clocks.py` (`confirm_event`, ~:341-451)
- Test: `backend/tests/notices/test_claims_create.py`

**Interfaces:**
- Produces:
  - `Claim` ORM model, table `claims`:
    - `id uuid pk`, `tenant_id`, `project_id`, `contract_id`;
    - `notice_event_id uuid unique` → `possible_events.id`;
    - `received_clock_id` → `clocks.id`;
    - `title text`, `claimed_days int null`, `claimed_amount numeric null`, `currency text null`;
    - `activity_codes text[] not null default '{}'`;
    - `status text not null default 'open'` (check in the four values);
    - `created_by text`, `created_at`, `updated_at`.
  - `PossibleEvent.claimed_days: int | None`, `PossibleEvent.activity_codes: list[str]` (default `[]`).
  - `async def ensure_claim(session: AsyncSession, user: CurrentUser, event: PossibleEvent, clock: Clock) -> Claim | None` in `claims.py`:
    - returns `None` unless the project role is employer or employer_agent and `event.kind == "other_side_notice"`;
    - is idempotent on `notice_event_id`;
    - takes `title` from `event.what`, and `claimed_days` and `activity_codes` from the event;
    - writes an audit row like other notices changes.

- [ ] **Step 1: Write the failing tests** in `test_claims_create.py`:
  - `test_confirming_a_contractor_notice_on_a_developer_project_opens_one_claim`: the claim exists with `status == "open"`, `claimed_days == 45`, `activity_codes == ["A1040", "A2110"]` (set on the event before confirm), and `received_clock_id` equal to the returned clock's id.
  - `test_confirming_twice_keeps_one_claim`: calling `ensure_claim` again returns the same id, and `count(claims) == 1`.
  - `test_contractor_projects_get_no_claim`: role `contractor` → no claim row.
  - `test_a_claim_is_invisible_to_another_tenant`: under the other tenant's session, `select(Claim)` returns nothing.

  Build fixtures with the existing notices test helpers in `backend/tests/notices/` (follow `test_clocks*.py`).
- [ ] **Step 2: Run them and see them fail** (`ModuleNotFoundError` / missing table).
- [ ] **Step 3: Write migration `0034_claims.py`** (revises `0033`):
  - the table, with `enable_tenant_rls("claims")` from `helpers` as in `0010_clocks.py`;
  - grants as `0010` gives clocks;
  - the two `possible_events` columns;
  - a downgrade that drops them.
- [ ] **Step 4: Implement** the models and `ensure_claim`. Call `ensure_claim` at the end of `confirm_event` for the `other_side_notice` path (after `_confirm_their_notice` returns the clock).
- [ ] **Step 5: Run the tests**, plus `tests/notices -q`. Expect PASS.
- [ ] **Step 6: Commit:** `feat(notices): claims record for contractor notices on developer projects`

### Task 2: Claims API with timing, clocks, citations and schedule evidence

**Files:**
- Modify: `backend/app/notices/claims.py`
- Create: `backend/app/notices/claims_api.py`, registered in `backend/app/main.py` next to `notices_router`, with the same `module_guard("notices_claims")` dependency
- Test: `backend/tests/notices/test_claims_api.py`

**Interfaces:**
- Consumes: `Claim`, `ensure_claim` (Task 1); `late_by_days(clock) -> int | None` (clocks.py:607); `ScheduleUpdate`, `ScheduleActivity` (pmo/models.py); `ActivityView.total_float_days` computing (schedule_api.py:54, :96).
- Produces (JSON, `snake_case`):
  - `GET /projects/{project_id}/claims` → `list[ClaimSummary]`, newest first. A `ClaimSummary` has:
    - `id`, `title`, `status`, `claimed_days`;
    - `received_on`, `aware_on`, `limit_date`, `late_by_days`;
    - `next_due` (the earliest `due_date` among our running follow-on clocks, or null);
    - `next_due_days` (the days left).
  - `GET /claims/{claim_id}` → `ClaimReview`, which is a `ClaimSummary` plus:
    - `clocks: list[DeadlineView]` (the received clock's follow-ons, ours);
    - `citations` (the duty's citations, the same shape as event citations);
    - `contract_id`, `received_clock_id`, `activity_codes`;
    - `draft_clock_id` (our running follow-on clock to draft on, or null);
    - `evidence: list[ActivityEvidence]`.
  - An `ActivityEvidence` has `code`, `name | null`, `before: UpdateFigure | null` and `latest: UpdateFigure | null`. An `UpdateFigure` has `update_number`, `data_date`, `found: bool`, `total_float_days: float | null`, `is_critical: bool | null`, `driving_path: bool | null`, `finished: bool | null`.
  - `PATCH /claims/{claim_id}` body `{claimed_days?, activity_codes?, status?}`. It is allowed for `contracts_manager`/`admin`, else 403; it is audited.
  - `async def activity_evidence(session, project_id: uuid.UUID, codes: list[str], aware_on: date | None) -> list[ActivityEvidence]` in `claims.py`:
    - `before` is the latest update with `data_date <= aware_on` (null when `aware_on` is null or there is none);
    - `latest` is the newest update.

- [ ] **Step 1: Write the failing tests:**
  - `test_list_shows_days_late_and_next_due`: a notice received 9 days after its limit gives `late_by_days == 9`, and `next_due` equals the 20.2.2 clock's due date.
  - `test_review_reports_float_before_and_latest`:
    - two updates, activity `A1040` critical with float 0 in both, `A2110` with float 30 then 12;
    - assert `evidence[1].before.total_float_days == 30` and `evidence[1].latest.total_float_days == 12`.
  - `test_missing_activity_and_no_schedule_are_stated`: an unknown code gives `found is False`; a project with no updates gives `before is None and latest is None`; the status is 200.
  - `test_unknown_awareness_gives_no_late_figure`: `aware_on is None` and `late_by_days is None`.
  - `test_only_contracts_manager_or_admin_may_change_a_claim`: a viewer gets 403; a contracts manager sets `status="under_review"` and gets 200, and an audit row exists.
  - `test_other_tenants_claim_is_404`.
  - `test_list_still_loads_after_the_project_becomes_contractor`: switch the role with `PUT /projects/{id}/contract-role` → the list returns the old claims, and a new contractor-side confirmation adds none.
- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement** the views and routes; reuse the router's `DeadlineView` builder for `clocks`.
- [ ] **Step 4: Run them, plus `tests/notices -q`, and see them pass.** Also run `uv run --no-sync mypy app` in the container.
- [ ] **Step 5: Commit:** `feat(notices): claims list and review API with schedule evidence`

### Task 3: The AI reading proposes the claimed days and activities

**Files:**
- Modify: `backend/app/notices/prompts.py` (letter fields at ~:152, `letter_instructions` :226, `_role_rules` :281-304)
- Modify: `backend/app/notices/letters.py` (`_event`, :447-482)
- Modify: `backend/app/demo/scripted.py` (letter events, ~:240-250), `backend/app/ai/fake_backend.py` if it lists fields
- Test: `backend/tests/notices/test_letter_claim_fields.py`

**Interfaces:**
- Consumes: `PossibleEvent.claimed_days`, `PossibleEvent.activity_codes` (Task 1).
- Produces:
  - two letter fields, `claimed_days` (a whole number as text, or empty) and `activity_codes` (comma-separated activity IDs, or empty);
  - `_event` parses them: a non-integer or negative value becomes `None`; codes are stripped and empty codes dropped, at most 20;
  - the employer-role prompt asks for them only for an `other_side_notice` that claims time, with a citation, and never guesses.

- [ ] **Step 1: Write the failing tests:**
  - `test_claimed_days_and_codes_are_read`: fields `{"claimed_days": "45", "activity_codes": "A1040, A2110 ,"}` → `45` and `["A1040", "A2110"]`.
  - `test_bad_values_become_empty`: `"forty"` → `None`, `"-3"` → `None`, `""` → `[]`.
  - `test_employer_prompt_asks_for_claimed_time_and_contractor_prompt_does_not`: `"claimed_days" in letter_instructions(duties, "employer")`, and not in the `"contractor"` one.
- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement.** `ScriptedDemoBackend` returns these fields from the new `DemoEvent.claimed_days`/`activity_codes` (Task 4 fills the values; default `None`/`()`).
- [ ] **Step 4: Run them, plus `tests/notices tests/demo -q`, and see them pass.**
- [ ] **Step 5: Commit:** `feat(notices): read claimed days and activities from contractor claims`

### Task 4: The developer demo story

**Files:**
- Modify: `backend/app/demo/pack.py` (`PROJECTS` :79-82, developer letters :300-362, `DemoEvent` :163, `DEVELOPER_DUTIES` :254-294, the schedule helpers :490-548)
- Modify: `backend/app/demo/seed.py` (imports for the developer project, ~:521; contract titles :114)
- Test: `backend/tests/demo/test_developer_story.py`

**Interfaces:**
- Consumes: Tasks 1–3.
- Produces, after `seed`:
  - **The developer project**, renamed "Al-Rimal Residences — Phase 1" (role `employer`). Its other side is "Najd Build Co.", and its main contract is "Main contract — Al-Rimal Residences Phase 1".
  - **6 P6 updates** for the developer project from the existing synth, with a seed distinct from the contractor project's.
  - **Duties:** `DEVELOPER_DUTIES` gains the Engineer determination duty (42 days, reply_to_received, engineer), with the clause ref exactly as `fidic_2017.yaml` gives it (~:54-65).
  - **Two letters:**
    - **NBC-0112:** awareness 37 days before the letter, so 9 days late against 28; `claimed_days=45`; activity codes `(critical_code, float_code)`, where `critical_code` is on the critical path with float ≤ 0 in the latest update, and `float_code` has float ≥ 20 in the update before awareness.
    - **NBC-0127:** in time; `claimed_days=12`; one critical code. Its Engineer response clock (20.2.2 or the 42-day determination) is due 11 days after the pack's `today`.
  - **Claims:** after seed, both claims exist with these values.

- [ ] **Step 1: Write the failing test** `test_seeded_developer_story_adds_up`. Run `build_demo_pack(today=date(2026, 12, 1))` and the seed against the test DB, as the existing `tests/demo` seed test does. Then assert, through the Task 2 service functions:
  - two claims;
  - `late_by_days` values of `9` and a value `<= 0`;
  - claimed days `45` and `12`;
  - NBC-0112's evidence: the critical code `is_critical` in `latest`, and the float code with `before.total_float_days >= 20`;
  - NBC-0127's `next_due_days == 11`.
- [ ] **Step 2: Run it and see it fail.**
- [ ] **Step 3: Implement** the pack and seed changes. Pick the activity codes from the developer schedule series so the asserted float facts hold.
- [ ] **Step 4: Run it, plus the whole `tests/demo -q`, and see them pass.** Update existing demo tests that assert the old developer project name or letter numbers. Keep their intent.
- [ ] **Step 5: Commit:** `feat(demo): developer claim story for Al-Rimal Residences`

### Task 5: Claims tab and claim review page (frontend)

**Files:**
- Modify: `frontend/lib/notices-api.ts` (types `ClaimSummary`, `ClaimReview`, `ActivityEvidence`, `UpdateFigure`; `noticesApi.listClaims(projectId)`, `getClaim(id)`, `updateClaim(id, patch)`)
- Create: `frontend/components/notices/ClaimsList.tsx`, `frontend/components/notices/ClaimReview.tsx`
- Create: `frontend/app/[locale]/(portal)/projects/[id]/claims/[claimId]/page.tsx`
- Modify: `frontend/app/[locale]/(portal)/projects/[id]/contract/page.tsx` (a `claims` tab, shown only when the project's `contract_role` is `employer`/`employer_agent`)
- Modify: `frontend/lib/launchpad.ts` (contract module function `claims`, `href` `contract?tab=claims`)
- Modify: `frontend/messages/en.json`, `frontend/messages/ar.json` (namespace `claims`)
- Test: `frontend/tests/claims.test.tsx`

**Interfaces:**
- Consumes: the Task 2 JSON. Existing UI: `DataTable` (with `sortValue`), `SummaryStrip` with `charts`, `FilterBar` with `views`, `useListFilters`, `ChartPanel`/`BarChart`/`RingChart`, `Columns`/`useWeekBucketsFn`, `DualDate`, `Pill`, `Card`, `PageHeader`.
- Produces:
  - **The Claims tab:** the table (title, received, days late as a Pill — amber when `> 0`, plain otherwise — claimed days, next due, status).
    - Filters: `CLAIM_FILTERS = {q: text, status: enum, late: flag}`. Saved views on screen `claims`.
    - Summary cards: Open, Notified late, Responses due in 7 days, Claimed days (total); the first three filter the list.
    - Charts: claims by status (a ring), days late by claim (bars, `additive={false}`), responses due in the next 8 weeks (`Columns`).
  - **The review page:** five panels in order (Timing, Our clocks, Schedule evidence, Contract basis, Response), with the evidence copy line from Global Constraints under Timing.
    - Response opens the existing clock draft (`/notices/{draft_clock_id}?tab=draft`) when `draft_clock_id` is set. Otherwise it says no response clock is running.
    - The status select and claimed-days edit show only for contracts managers and admins (use the existing notices access hook).

- [ ] **Step 1: Write the failing tests** (mock `@/i18n/navigation` as the other tests do, and mock `noticesApi`):
  - `the claims tab lists claims with days late, and the late card filters to them`;
  - `a contractor project has no claims tab`;
  - `the review shows the timing, the evidence per update and the evidence line, never "time-barred"`: assert `queryByText(/time-barred/i)` is null in both languages, and `before`/`latest` float values are shown;
  - `a missing activity and no schedule are stated`;
  - `only a contracts manager sees the status control`;
  - `the claims words exist in both languages`: key parity of `en.claims` and `ar.claims`.
- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them, plus the full `npx vitest run --maxWorkers=1`, tsc and eslint on the changed files, and see them pass.**
- [ ] **Step 5: Commit:** `feat(frontend): claims tab and claim review for developer projects`

### Task 6: Developer defaults and wording

**Files:**
- Modify: `backend/app/projects/router.py:37` (`ProjectIn.contract_role` default `"employer"`), with a test in `backend/tests/test_contract_role.py`
- Modify: `frontend/app/[locale]/(portal)/projects/page.tsx` (`NewProjectForm`: a role select, defaulting to `employer`, with options developer / PMC / contractor using `projectOverview.roles` labels; it sends `contract_role`)
- Modify: `frontend/lib/notices-api.ts` (`createProject` accepts `contract_role`)
- Modify: `frontend/lib/launchpad.ts` `JOB_ROLES`, exactly:
  - developmentDirector: portfolio, cost, contract, projects
  - projectDirector: portfolio, schedule, contract, changeRecords
  - contractsClaims: contract, correspondence, documents, changeRecords
  - costManager: cost, changeRecords, integrations
  - planningManager: schedule, integrations, projects
  - documentController: documents, correspondence, contract
  - admin: admin, integrations, projects

  `loadRole` returns null for any saved key no longer in `JOB_ROLES`.
- Modify: `frontend/messages/en.json`, `ar.json` (`home.roles.*`, and the employer-project wording of the deadlines and notices lines that say "send" where the developer replies; the builder lists them)
- Test: `frontend/tests/launchpad.test.tsx` (or the existing launchpad test file), `frontend/tests/projects-summary.test.tsx`

- [ ] **Step 1: Write the failing tests:**
  - backend `test_a_new_project_is_a_developer_project_unless_told`: POST without a role → `contract_role == "employer"`; with `"contractor"` → contractor.
  - frontend:
    - `the new project form sends the chosen role, developer by default`;
    - `the home roles are the developer roles, and an old saved role falls back to all modules` (localStorage `manara.home.role = "planner"` → no role pressed).
- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement.** Update the existing tests that assert the old role keys, keeping their intent.
- [ ] **Step 4: Run the full backend `tests/projects tests/test_contract_role.py -q`, the full vitest suite, tsc and eslint on the changed files, and see them pass.**
- [ ] **Step 5: Commit:** `feat: developer defaults and developer home roles`
