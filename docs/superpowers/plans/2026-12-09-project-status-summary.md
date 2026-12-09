# AI Project Status Summary Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A "Write status summary" button on the project overview that stores a dated, bilingual, numbers-checked executive summary of one project, written by one model call from the overview's own figures.

**Architecture:** `get_project_overview`'s body moves into a reusable `project_overview()`; a pure `status_figures()` turns its `ProjectOverview` into compact JSON (plus a code-decided headline label). A worker job (`status_summary`) sends those figures once to the model through the gateway, parses a JSON answer, forces "not available" on empty sections, runs a pure numbers check, and stores the row. Three routes list, open and request summaries; a card on the overview page shows them and prints with `window.print()`.

**Tech Stack:** FastAPI, async SQLAlchemy, Alembic, Postgres RLS, pytest; Next.js 15, next-intl, Tailwind v4, Vitest.

**Spec:** `docs/superpowers/specs/2026-12-09-project-status-summary.md`

## Global Constraints

- Reuse the overview's figures: no earned-value, deadline, mail or change-record rule is recomputed. The only new rule is the headline label (spec "Headline rule").
- The model is reached only through `ctx.backends.for_tenant(job.tenant_id)` (the gateway). One `ask` call per summary, `documents=[]`, `task="status_summary"`. `_TASK_JOB["status_summary"] = "drafting"`.
- Tests use `FakeBackend` / the demo `ScriptedBackend` only. No paid calls.
- Migration `0043_status_summaries`, `down_revision = "0042_escrow_line_draw_unique"`; table RLS via `helpers.enable_tenant_rls`; the job-kind check constraint gets `status_summary` (copy the `_set_job_kinds` pattern of `0041_price_escalation.py`, old list = 0041's new list).
- Roles: list/open `CAN_READ`; request `CAN_DECIDE`. Licence: the overview's `_readable_modules` gate. Job licence: `JOB_MODULES["status_summary"] = "pmo"` and `JOB_ANY_MODULES["status_summary"] = ("pmo", "notices_claims")`.
- Audit: `overview.status_summary_requested` (target `project`, data `{summary_id}`), `overview.status_summary_written` (worker actor `system:status_summary`, data `{summary_id, headline, needs_review}`). No text in audit data.
- Fixed "not available" copy: `"Not available."` / `"غير متاح."`.
- English and Arabic for every UI string (`messages/en.json`, `messages/ar.json`, namespace `statusSummary`); dates shown with `DualDate`.
- Backend tests (test database `bina_status_t1`, never `bina`): `MSYS_NO_PATHCONV=1 docker exec -e BINA_REQUIRE_DB=1 -w /repo/.claude/worktrees/status-summary-ffcb46/backend bina-e2e-api sh -c 'export BINA_DATABASE_URL=$(echo $BINA_DATABASE_URL | sed "s#/bina\$#/bina_status_t1#"); export BINA_DATABASE_OWNER_URL=$(echo $BINA_DATABASE_OWNER_URL | sed "s#/bina\$#/bina_status_t1#"); uv run --no-sync python -m pytest <paths> -q'`. After adding the migration, run `uv run --no-sync python -m alembic upgrade head` the same way (same env rewrite) before tests. Lint/types in the same container: `uv run --no-sync ruff format --check . && uv run --no-sync ruff check . && uv run --no-sync mypy`.
- Frontend: `cd frontend && npx vitest run <path> --maxWorkers=1`; `npx tsc --noEmit -p .`; `npx eslint <paths>`; `npx prettier --check <paths>`.
- Stage by path only; never `git add -A` or `git stash`. Commits end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Never read or print `.env`.

## Review Focus

1. **Arabic digits and separators:** the Arabic text writes `٠٫٩٢` and `١٬٢٥٠`; they must match figures `0.92` and `1250`, not be flagged. Test in Task 2.
2. **Rounded figures:** SPI `0.9234` written `0.92` passes; written `0.93` or `92%` is flagged. Test in Task 2.
3. **Model fills a section with no data:** figures have `schedule: null` but the answer has text there → stored text is "Not available." and numbers in the discarded text are not checked. Test in Task 4.
4. **Unparseable answer** (prose, or JSON inside ```` ```json ```` fences): fenced JSON is accepted; prose fails the row with `bad_answer`, nothing else stored. Test in Task 3 (parse) and Task 4 (job).
5. **Viewer without cost role** opens a summary → label, dates, freshness, `withheld: true`, no section text. Test in Task 5.

---

### Task 1: Reusable overview and status figures

**Files:**
- Modify: `backend/app/overview/api.py` (move the body of `get_project_overview` into `project_overview`; expose `days_late`)
- Create: `backend/app/overview/status/__init__.py` (empty), `backend/app/overview/status/figures.py`
- Test: `backend/tests/overview/test_status_figures.py` (no database)

**Interfaces:**
- Produces: `async def project_overview(session: AsyncSession, tenant_id: uuid.UUID, project_id: uuid.UUID, readable: frozenset[ModuleKey], cost_visible: bool) -> ProjectOverview` in `app/overview/api.py` (caller has run `ensure_project`; the route keeps its 404/licence behaviour and calls this).
- Produces: `def days_late(finish: datetime | None, baseline: datetime | None) -> int | None` in `app/overview/api.py`; `_days_late(updates)` delegates to it.
- Produces in `figures.py`: `Headline = Literal["on_track", "at_risk", "late", "not_available"]`; `INDEX_FLOOR: Final = Decimal("0.95")`; `def status_figures(overview: ProjectOverview) -> dict[str, Any]` (JSON-safe via `app.tenders.levelling.json_safe`); `def figure_keys(figures: dict[str, Any]) -> set[str]` (dotted paths of every leaf, list items by index, e.g. `contract.deadlines_overdue`, `changes.by_status.0.count`).

Figures shape (a block is `None` when its overview block is `Unavailable` or has no data):

```python
{
  "project": str, "as_of": "YYYY-MM-DD", "rules": {"index_floor": "0.95"},
  "status": {"headline": Headline, "because": list[str]},  # codes: days_late, spi_below_floor, cpi_below_floor, notices_overdue, letters_overdue
  "schedule": {"data_date", "spi", "cpi", "baseline_finish", "forecast_finish", "days_late"} | None,  # None when finish_trend is empty/unavailable
  "contract": {"deadlines_overdue", "deadlines_due_7", "deadlines_due_30", "their_notices_received", "their_notices_late", "letters_awaiting_reply", "letters_overdue"} | None,  # None when both deadlines and correspondence are unavailable; an unavailable half is None inside
  "changes": {"records", "approved", "by_status": [{"status", "count"}], "approved_value": [{"currency", "amount"}]} | None,  # None when unavailable or records == 0
  "freshness": [{"source": str, "as_of": str | None}],  # "schedule" (EV data_date), each data_health source (last_import_at), "cost_<kind>" per cost.as_of entry
}
```

`forecast_finish` = the last trend point's `finish`; `spi`/`cpi` from `earned_value` (None when not shown). Headline per spec: `not_available` when `schedule` is None; `late` when `days_late > 0`; else `at_risk` when any of spi/cpi `< INDEX_FLOOR`, `deadlines_overdue > 0`, `letters_overdue > 0`; else `on_track`. `because` lists every code that holds, in the order above.

- [ ] **Step 1: Write failing tests** — build `ProjectOverview` objects directly (use `NOT_LICENSED`, `EvResult`, `TrendPoint` etc.):
  - `test_late_when_forecast_after_baseline`: baseline 2027-01-01, last finish 2027-01-11 → `schedule.days_late == 10`, `status == {"headline": "late", "because": ["days_late"]}` (plus others if set).
  - `test_at_risk_on_low_spi_and_overdue_letter`: no delay, spi `0.90`, correspondence overdue 1 → `"at_risk"`, because `["spi_below_floor", "letters_overdue"]`.
  - `test_on_track`: spi/cpi `1.02`, nothing overdue → `"on_track"`, because `[]`.
  - `test_not_licensed_blocks_are_none`: every block `NOT_LICENSED` → `schedule`, `contract`, `changes` None, headline `"not_available"`, `freshness == []`.
  - `test_no_change_records_is_none`: `ChangeRecordCounts(by_status=[], approved=0, value=[])` → `changes is None`.
  - `test_figure_keys`: contains `"schedule.spi"`, `"contract.letters_overdue"`, `"changes.by_status.0.count"`.
  - `test_days_late_helper`: `days_late(None, x) is None`; 10-day gap → 10; earlier finish → negative.
- [ ] **Step 2:** Run `tests/overview/test_status_figures.py` → FAIL (import error).
- [ ] **Step 3:** Implement the refactor and `figures.py`.
- [ ] **Step 4:** Run `tests/overview/test_status_figures.py tests/overview/test_overview_api.py tests/overview/test_late_projects.py` → PASS (the API tests prove the refactor changed nothing).
- [ ] **Step 5:** Commit `feat(overview): reusable project overview and status figures`.

### Task 2: Numbers check

**Files:**
- Create: `backend/app/overview/status/numbers.py`
- Test: `backend/tests/overview/test_status_numbers.py` (no database)

**Interfaces:**
- Produces: `def numbers_in(text: str) -> list[str]` (each number as written, digits normalised to ASCII, separators removed, `٫`→`.`; order of appearance); `def figure_numbers(figures: Any) -> set[Decimal]` (every int/Decimal/numeric string leaf, its absolute value, and year/month/day of every ISO date or datetime string; bools ignored); `def unmatched(texts: Iterable[str], figures: Any) -> list[str]` (numbers as written that do not match, de-duplicated, in order).

Match rule: written `t` with `k` decimals matches figure `f` when `Decimal(t) == f` or (`k <= 2` and `Decimal(t) == f.quantize(Decimal(1).scaleb(-k), ROUND_HALF_UP)`). A thousands separator (`,` or `٬`) counts only between digits; `-` signs are ignored (absolute values).

- [ ] **Step 1: Write failing tests:**
  - `test_arabic_indic_digits_and_separators`: `numbers_in("المؤشر ٠٫٩٢ و ١٬٢٥٠ رسالة")` → `["0.92", "1250"]`; also Eastern `۳` → `"3"`.
  - `test_western_thousands`: `numbers_in("SAR 1,234,567.89")` → `["1234567.89"]`.
  - `test_rounding_allowed`: `unmatched(["SPI 0.92"], {"spi": "0.9234"}) == []`; `unmatched(["SPI 0.93"], ...) == ["0.93"]`; `unmatched(["92%"], ...) == ["92"]`.
  - `test_dates_count_as_parts`: `unmatched(["finish on 11 January 2027"], {"f": "2027-01-11T00:00:00+00:00"}) == []`; `unmatched(["2028"], same) == ["2028"]`.
  - `test_negative_days`: `unmatched(["3 days ahead"], {"days_late": -3}) == []`.
  - `test_bools_not_numbers`: `figure_numbers({"x": True}) == set()`.
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `feat(overview): numbers check for status summaries`.

### Task 3: Table, job kind, prompt and answer parser

**Files:**
- Create: `backend/alembic/versions/0043_status_summaries.py`, `backend/app/overview/status/models.py`, `backend/app/overview/status/prompts.py`, `backend/app/overview/status/answer.py`
- Modify: `backend/app/worker/queue.py` (`JobKind` + `status_summary`), `backend/app/licensing/catalogue.py` (job module maps), `backend/app/ai/jobs.py` (`_TASK_JOB`), wherever the test suite checks models are imported/registered (follow `app/escalation/models.py`)
- Test: `backend/tests/overview/test_status_answer.py` (no database), plus the existing kind/licence/RLS consistency tests must stay green

**Interfaces:**
- Produces ORM `ProjectStatusSummary` (`__tablename__ = "project_status_summaries"`): `id: uuid PK`, `tenant_id`, `project_id` (FK to projects as escalation tables do), `status: str` (check in `queued, running, done, failed, skipped`), `error_code: str | None`, `requested_by: str`, `created_at`, `finished_at: datetime | None`, `headline: str | None`, `sections: dict | None` (JSONB), `figures: dict | None` (JSONB), `unmatched: list[str]` (JSONB, default `[]`), `needs_review: bool` (default false), `model: str | None`, `provider: str | None`. Index `(tenant_id, project_id, created_at desc)`.
- Produces `STATUS_SUMMARY_TASK: Final = "status_summary"`, `STATUS_SUMMARY_INSTRUCTIONS: Final[str]` in `prompts.py`.
- Produces in `answer.py`: `SECTION_KEYS: Final = ("headline", "schedule_cost", "contract", "changes")`; `NOT_AVAILABLE: Final = {"en": "Not available.", "ar": "غير متاح."}`; `@dataclass Decision(figure: str, en: str, ar: str)`; `@dataclass Answer(sections: dict[str, dict[str, str] | None], decisions: list[Decision])`; `def parse_answer(text: str) -> Answer | None` (strips a ```` ```json ```` fence, `json.loads`, requires an object; each section is `{"en": str, "ar": str}` with both non-blank, or null; at most 5 decisions, each with string `figure`, `en`, `ar`; anything else → None).

Prompt content (write it, about 400 words, English): role (executive status writer for a Saudi construction developer); input is the project's figures as JSON; output ONLY a JSON object `{"headline": {"en","ar"}, "schedule_cost": …, "contract": …, "changes": …, "decisions": [{"figure": "<dotted key>", "en", "ar"}]}`; headline states `status.headline` and one reason from `status.because`, never a different label; a section whose figures block is null → null; copy every number exactly as given (no percentages, no new arithmetic, no rounding beyond 2 decimals); dates as given; changes: say the records carry no time effect; decisions: 0–5 actions an executive must take, each `figure` a dotted key into the input (e.g. `contract.deadlines_overdue`); Arabic is Modern Standard Arabic, not a word-for-word translation; at most 2 sentences per section per language.

- [ ] **Step 1: Write failing tests** (`test_status_answer.py`): `test_parses_full_answer`; `test_accepts_json_fence`; `test_prose_is_none` (`parse_answer("The project is late.") is None`); `test_blank_language_is_none` (`schedule_cost.ar == ""` → None); `test_null_section_kept_as_none`; `test_more_than_five_decisions_is_none`; `test_prompt_pins` (instructions mention `"figure"`, `null`, and `"no time effect"` wording you choose — assert the exact phrase you write).
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement migration, model, registrations, prompt, parser. Run `alembic upgrade head` on `bina_status_t1`; check `alembic downgrade -1` then `upgrade head` again works.
- [ ] **Step 4:** Run `tests/overview/test_status_answer.py` and the repo's consistency tests (`grep -rln "JobKind\|JOB_MODULES\|_TASK_JOB\|enable_tenant_rls\|relrowsecurity" backend/tests`) → PASS.
- [ ] **Step 5:** Commit `feat(overview): status summary table, job kind, prompt and parser`.

### Task 4: The worker job

**Files:**
- Create: `backend/app/overview/status/job.py`
- Modify: `backend/app/worker/handlers.py` (`HANDLERS["status_summary"]`, `ON_SKIP["status_summary"]`), `backend/app/demo/scripted.py` (answer for `STATUS_SUMMARY_TASK`)
- Test: `backend/tests/overview/test_status_job.py`

**Interfaces:**
- Consumes: `project_overview`, `status_figures`, `figure_keys` (Task 1); `unmatched` (Task 2); model, prompt, `parse_answer`, `SECTION_KEYS`, `NOT_AVAILABLE` (Task 3).
- Produces: `async def status_summary(job: ClaimedJob, ctx: WorkerContext) -> None`; `async def mark_failed(job: ClaimedJob, code: str) -> None` (row → failed, `error_code=code`, `finished_at` now; used as `ON_SKIP` too); `def summary_request(figures: dict[str, Any]) -> AskRequest` (`question` = `json.dumps(figures, ensure_ascii=False, separators=(",", ":"), sort_keys=True)`).
- Produces in `scripted.py`: `def status_summary_answer(question: str) -> str` — a valid answer built from the figures JSON (headline/sections from its values, `null` for null blocks, one decision on `status.headline`'s first `because` key when present), so the demo company works offline.

Flow (copy `app/escrow/report.py` `_ask` error handling: timeout → `JobStepError("timeout")`; `NO_AI` codes → `queue.skip` and row `skipped` with that code; retryable → `JobStepError`; else `JobEndedError`): load row (gone or not queued/running → return); mark running; in the same session build figures: `readable` from the company's entitlements as `_readable_modules` computes it (factor that computation into a function taking `session, tenant_id` if needed), `cost_visible=True`; one `ask`; parse (None → `JobEndedError("bad_answer")`); for each section key whose figures block is None (`headline` → `schedule`; `schedule_cost` → `schedule`; `contract` → `contract`; `changes` → `changes`) replace with `NOT_AVAILABLE`; then `unmatched` over the kept texts and decisions; a decision whose `figure` is not in `figure_keys` adds `"figure:<key>"` to the unmatched list; store `status="done"`, `headline=figures["status"]["headline"]`, `sections` (`{key: {"en","ar","available": bool}}` plus `"decisions": [{"figure","en","ar"}]`), `figures`, `unmatched`, `needs_review=bool(unmatched)`, model, provider, `finished_at`; audit `overview.status_summary_written`. Write nothing if the row left `running` meanwhile.

- [ ] **Step 1: Write failing tests** (seed a project as `tests/overview/seeding.py` or `tests/escalation/conftest.make_project` does; run the job with `run_job` and `WorkerContext(backends=FixedBackends(FakeBackend(script={"status_summary": AskResult(...)})))` as `tests/escalation/test_suggest.py` does):
  - `test_job_stores_done_summary`: scripted answer whose numbers all exist → `status == "done"`, `needs_review is False`, `sections["headline"]["en"]` as scripted, audit row `overview.status_summary_written` present, `FakeBackend.requests[0].documents == []` and `task == "status_summary"`.
  - `test_unknown_number_needs_review`: answer text with `"SPI 7.77"` → `needs_review is True`, `"7.77" in unmatched`.
  - `test_unknown_decision_figure_needs_review`: decision `figure="schedule.nope"` → `"figure:schedule.nope" in unmatched`.
  - `test_section_without_data_forced_not_available`: project with no schedule → `sections["schedule_cost"] == {"en": "Not available.", "ar": "غير متاح.", "available": False}` even though the answer filled it with `"SPI 9.99"`, and `"9.99" not in unmatched`.
  - `test_prose_answer_fails_bad_answer`: → `status == "failed"`, `error_code == "bad_answer"`, `sections is None`.
  - `test_no_ai_skips`: `AskResult(status="error", error_code=<one of AI_NOT_AVAILABLE_CODES>)` → row `skipped` with that code.
  - `test_demo_answer_parses`: `parse_answer(status_summary_answer(json.dumps(figs))) is not None` and `unmatched(...) == []` for a figures dict from Task 1's tests.
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run `tests/overview/` and `tests/worker/` → PASS.
- [ ] **Step 5:** Commit `feat(overview): status summary worker job`.

### Task 5: API routes

**Files:**
- Create: `backend/app/overview/status/api.py`
- Modify: `backend/app/main.py` (include the router as the overview router is)
- Test: `backend/tests/overview/test_status_api.py`

**Interfaces:**
- Consumes: `ProjectStatusSummary`, `_readable_modules`, `shown_status` (`app/worker/ai_jobs.py`, so a dead worker's row reads as interrupted).
- Produces routes:
  - `POST /projects/{project_id}/status-summaries` (`CAN_DECIDE`) → 202 `SummaryItem`; 409 `{"code": "summary_in_progress"}` when the project's latest row is queued/running (as shown); 404 for another company's project (`ensure_project`); enqueues `status_summary` with `ref_id` = row id; audit `overview.status_summary_requested`.
  - `GET /projects/{project_id}/status-summaries` (`CAN_READ`) → `list[SummaryItem]` newest first, at most 50. `SummaryItem = {id, status, error_code, created_at, finished_at, headline, needs_review}`.
  - `GET /projects/{project_id}/status-summaries/{summary_id}` (`CAN_READ`) → `SummaryDetail = SummaryItem + {sections, decisions, freshness, unmatched, withheld: bool}`; `freshness` from stored `figures["freshness"]`; when `sees_cost(user)` is false: `sections = None`, `decisions = []`, `unmatched = []`, `withheld = True`. 404 when the id is not that project's.
- [ ] **Step 1: Write failing tests:** `test_manager_requests_and_job_queued` (202, one `jobs` row of kind `status_summary`, audit row); `test_second_request_conflicts` (409 `summary_in_progress`); `test_project_user_cannot_request` (403 `forbidden`); `test_viewer_lists_and_gets_withheld` (viewer sees the done row's `headline`, `freshness`, `withheld is True`, `sections is None`); `test_manager_gets_full_detail`; `test_other_company_project_404`; `test_unlicensed_company_403` (no pmo, no notices → `module_not_licensed`).
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run `tests/overview/` → PASS. Then full backend lint/types (Global Constraints).
- [ ] **Step 5:** Commit `feat(overview): status summary routes`.

### Task 6: Frontend card, print, docs

**Files:**
- Create: `frontend/lib/status-summary-api.ts`, `frontend/components/overview/StatusSummary.tsx`, `frontend/tests/status-summary.test.tsx`
- Modify: `frontend/app/[locale]/(portal)/projects/[id]/overview/page.tsx` (render `<StatusSummary projectId={id} />` after `ProjectTools`), `frontend/messages/en.json`, `frontend/messages/ar.json`, `docs/operations/release-notes.md` (new top section: migration `0043_status_summaries`, job kind `status_summary`, no new licence key, roles)

**Interfaces:**
- Consumes: the three routes of Task 5 (via `request` from `@/lib/api`), `canDecide(useRoles())` from `@/lib/notices-api`.
- Produces: `statusSummaryApi.list(projectId)`, `.get(projectId, id)`, `.request(projectId)`; types `SummaryItem`, `SummaryDetail`, `Headline`.

Behaviour: a `Card` titled "Status summaries"; a brass "Write status summary" button only when `canDecide`, disabled while the latest is queued/running; while queued/running, re-fetch the list every 3 s (stop on unmount or when finished); a history list (date with `DualDate`, headline `Pill`: on track green, at risk amber, late red, not available grey; "Needs review" pill) where clicking opens the detail; the open detail shows each section as a two-column grid (English left `dir="ltr"`, Arabic right `dir="rtl" lang="ar"`, one column on narrow screens), decisions with their figure key, freshness as a source/date list, a "Needs review" notice listing unmatched numbers, a "withheld" notice for viewers, and a "Print" button (`window.print()`). Print: the page's other blocks get Tailwind `print:hidden`; the open summary prints alone. Failure codes `bad_answer`, `timeout`, skipped codes shown as one generic "could not be written" line plus the code.

- [ ] **Step 1: Write failing tests** (`tests/status-summary.test.tsx`, mock `@/lib/status-summary-api` and roles as `tests/project-overview.test.tsx` mocks its APIs): `shows write button only for decide role`; `opens a summary with English and Arabic side by side` (both texts present, Arabic container has `dir="rtl"`); `marks needs review and lists unmatched numbers`; `viewer sees withheld notice and no section text`; `print button calls window.print`.
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement (follow `components/tenders/Recommendation.tsx` `DraftCard` for button/status/notice styles).
- [ ] **Step 4:** Run the new test and `tests/project-overview.test.tsx` → PASS; `npx tsc --noEmit -p .`; eslint and prettier on the touched files → clean.
- [ ] **Step 5:** Commit `feat(overview): status summary card with history and print`.
