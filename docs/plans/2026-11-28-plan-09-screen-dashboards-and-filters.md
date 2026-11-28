# Plan 09 — Screen dashboards and filters — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A row of summary cards at the top of every main screen, and filters kept in the URL on every list screen, where clicking a card filters the list under it.

**Architecture:** Shared UI pieces (`SummaryStrip`, `FilterBar`, `DateRange`, `useListFilters`) come first. Screens that already load their whole list work out cards and filters in the browser with pure functions in `frontend/lib/summaries/`. Paged screens (Correspondence, Change records, Imports) get a `GET …/summary` endpoint that shares one `where` builder with its list. Portfolio adds `deadlines_week` to its single existing request.

**Tech Stack:** FastAPI, SQLAlchemy async, pytest. Next.js 15, next-intl, Tailwind 4 tokens, Vitest, Playwright. No new dependencies.

**Spec:** `docs/specs/2026-11-28-screen-dashboards-and-filters-design.md` (approved 2026-11-28). Read section 4, including the calls list, before any task.

## Global Constraints

- **Backend commands only through Docker:** `bash <runner> python -m pytest -q -m "not live and not slow" [paths]`, `bash <runner> python -m mypy`, `bash <runner> python -m ruff check .`, `bash <runner> python -m ruff format --check .`. Here `<runner>` is `.superpowers/sdd/2026-11-28-plan-09-screen-dashboards/test-in-docker.sh`, a copy of Plan 08's runner. The e2e backend uses `frontend/e2e/backend-in-docker.sh` (`BINA_AI_BACKEND=fake`).
- **Frontend commands** run from `frontend/`: `pnpm test`, `pnpm typecheck`, `pnpm lint`, `pnpm e2e`.
- **Never read or print `.env`** or any secret. No paid API calls. No downloads.
- **Keep the dev DB demo company** "Demo — Wadi Al-Noor Contracting".
- **Do not change the budgets** in `frontend/e2e/speed.spec.ts`. Do not add SQL statements to `GET /overview/portfolio/table` (`backend/tests/overview/test_portfolio_table_statements.py` must pass unchanged).
- **Stage files by path.** No `git add -A`, no `git stash`, no branch switches. Each commit ends with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- **Look:** existing UI kit and `lib/status.ts` tones only (Dar CRM palette, rounded cards). Numbers use Latin digits in Arabic (`u-nu-latn`, as `KpiCard` already renders through the screens' formatters).
- **Words:** every label in both `frontend/messages/en.json` and `ar.json`. Card labels go under `summary.<screen>.<card>`; shared filter words go under `filters.*` (`clear`, `from`, `to`, `any`). Plain words, as in the spec's table.
- **Permissions:** a summary endpoint uses the same `Depends(require_roles(*CAN_READ))`, the same `tenant_session` and the same `ensure_project` as its list. A figure from an unlicensed module is `NOT_LICENSED`, as in `overview/api.py`.
- **Bad URL values** (unknown enum, malformed date, `from` after `to`) are ignored as if absent. They are never sent to the backend and never cause an error screen.
- **Card counts** ignore the card's own filter and the pager, but follow the screen's other filters (spec section 4, "Card counts ignore…").

## Review Focus

1. **A card that disagrees with its list** after a filter is clicked. Each screen task has a test where clicking a card gives `list rows === card value`.
2. **A filtered link opened fresh** (reload, or sent to a colleague) must show the same filtered view. Each screen task has a test that renders with a preset query and asserts the filtered rows and the pressed card.
3. **Arabic screen**: filter controls and cards must lay out right-to-left and show Latin digits. The Task 1 `SummaryStrip` test renders with `ar` messages and asserts the digits are `0-9`.
4. **An empty company** (no projects, no documents) shows cards with `0`, not a blank strip and not an error. Each backend summary test includes an empty-project case.
5. **A filter change while on page 3** of a paged list must go back to the first page. The Task 1 `useListFilters` test covers this, and Tasks 6 and 7 assert that `offset` is dropped.

---

## File structure

- `frontend/lib/useListFilters.ts`: declares a screen's filter keys and parses and validates them from the URL. Built on `lib/useQueryState.ts`.
- `frontend/components/ui/SummaryStrip.tsx`, `FilterBar.tsx`, `DateRange.tsx`: shared UI.
- `frontend/lib/summaries/<screen>.ts`: pure count and filter functions, one file per screen (`projects`, `deadlines`, `documents`, `register`, `companies`, `providers`, `routing`, `licence`).
- `backend/app/pmo/change_status.py`: `normalised_status`, `is_approved`, `approved_sql`, `CurrencyAmount`, moved out of `overview/api.py`, which re-imports them.
- Summary endpoints sit beside their lists: `pmo/mail_api.py`, `pmo/unifier_api.py`, `pmo/api.py` (imports), `overview/api.py` (late projects).

---

### Task 1: Shared filters and summary strip

**Files:**
- Create: `frontend/lib/useListFilters.ts`, `frontend/components/ui/SummaryStrip.tsx`, `frontend/components/ui/FilterBar.tsx`, `frontend/components/ui/DateRange.tsx`
- Modify: `frontend/messages/en.json`, `frontend/messages/ar.json` (`filters.*`)
- Test: `frontend/tests/list-filters.test.tsx`

**Interfaces:**
- Produces:
  - `type FilterSpec = Record<string, { kind: "enum"; values: readonly string[] } | { kind: "date" } | { kind: "text" } | { kind: "flag" }>`. A `flag` accepts only `"1"`; a `date` accepts only a real `YYYY-MM-DD`.
  - `useListFilters<S extends FilterSpec>(spec: S, opts?: { resetKeys?: readonly string[] }): { filters: Partial<Record<keyof S, string>>; set(changes: Partial<Record<keyof S, string | null>>): void; clear(): void; active: boolean; query: string }`. Any `set`/`clear` also nulls each `resetKeys` key (default `["offset", "page"]`). A `from` later than `to` drops both.
  - `SummaryStrip({ cards, loading, label }: { cards: SummaryCard[]; loading?: boolean; label: string })` with `type SummaryCard = { key: string; label: string; value: ReactNode; tone: Tone; hint?: string; pressed?: boolean; onToggle?: () => void; href?: string }`. It renders a `<section aria-label={label}>` with a grid `grid-cols-2 lg:grid-cols-4` of `KpiCard`, or `SkeletonCards` while loading.
  - `FilterBar({ children, active, onClear })`: a wrapping row of its children, plus a "Clear filters" button (`filters.clear`) when `active`.
  - `DateRange({ from, to, onChange, label }: { from?: string; to?: string; onChange(v: { from: string | null; to: string | null }): void; label: string })`: two `<input type="date">` using `FIELD_CLASS`.

- [ ] **Step 1: Write failing tests** in `list-filters.test.tsx`:
  - `ignores bad values`: with `?status=bogus&from=2026-13-40&flag=yes` and spec `{status: enum[open,closed], from: date, flag: flag}`, `filters` equals `{}`.
  - `drops a reversed range`: with `?from=2026-11-30&to=2026-11-01`, `filters` has neither key.
  - `set resets the pager`: start with `?offset=100&q=a`; after `set({status:"open"})`, `window.location.search` has `status=open` and `q=a`, and no `offset`.
  - `clear removes only spec keys`: start with `?status=open&tab=links`; after `clear()`, the search is `?tab=links`.
  - `SummaryStrip toggles`: a card with `onToggle` renders `aria-pressed="false"`; clicking it calls `onToggle` once. `pressed` gives `aria-pressed="true"`.
  - `SummaryStrip Arabic digits`: rendered with `ar` messages and value `1234`, the card text matches `/^[0-9,]+$/` for the value.
  - `FilterBar clear`: with `active`, the button "Clear filters" calls `onClear`. Without `active`, there is no button.
- [ ] **Step 2: Run** `pnpm test tests/list-filters.test.tsx`. Expect FAIL (modules missing).
- [ ] **Step 3: Implement** the four files and the `filters.*` messages in en and ar.
- [ ] **Step 4: Run** `pnpm test tests/list-filters.test.tsx tests/ui-kit.test.tsx tests/i18n.test.ts && pnpm typecheck`. Expect PASS.
- [ ] **Step 5: Commit** `feat(ui): shared list filters and summary strip`.

### Task 2: Backend for Portfolio "this week" and late projects

**Files:**
- Modify: `backend/app/overview/api.py` (`Waiting`, `get_portfolio_table`, new route)
- Test: `backend/tests/overview/test_portfolio_table.py`, new `backend/tests/overview/test_late_projects.py`

**Interfaces:**
- Produces:
  - `Waiting.deadlines_week: int`, taken from `counts.deadlines.d7` (our clocks due in 0–7 days; overdue excluded). `0` without notices.
  - `GET /overview/projects/late -> LateProjects | Unavailable`, where `class LateProjects(BaseModel): project_ids: list[uuid.UUID]`. A project is late when it has more than one update and the latest finish is after the baseline finish, which is the same rule as `days_late > 0` in the table. It reuses `list_updates_many` and `_baseline_finish`. It returns `NOT_LICENSED` without `pmo`.

- [ ] **Step 1: Write failing tests:**
  - `test_portfolio_row_counts_deadlines_this_week`: seed clocks due in −1, 0, 7 and 8 days → `deadlines_week == 2`, and `deadlines` is unchanged from today.
  - `test_late_projects_lists_only_late`: one late project, one on time and one with a single update → `project_ids == [late.id]`.
  - `test_late_projects_not_licensed`: without pmo → body is the `NOT_LICENSED` shape.
  - `test_late_projects_other_tenant_hidden`: a late project of tenant B is not in tenant A's list.
- [ ] **Step 2: Run** `bash <runner> python -m pytest -q tests/overview`. Expect FAIL.
- [ ] **Step 3: Implement.** Add no statement to the portfolio route.
- [ ] **Step 4: Run** `bash <runner> python -m pytest -q tests/overview` (the statements and speed tests must pass unchanged), then mypy and ruff. Expect PASS.
- [ ] **Step 5: Commit** `feat(overview): deadlines this week and late projects`.

### Task 3: Portfolio and Projects screens

**Files:**
- Modify: `frontend/lib/overview-api.ts` (`Waiting.deadlines_week`, `getLateProjects()`), `frontend/app/[locale]/(portal)/portfolio/page.tsx`, `frontend/components/overview/PortfolioKpis.tsx`, `frontend/app/[locale]/(portal)/projects/page.tsx`, messages
- Create: `frontend/lib/summaries/projects.ts`
- Test: `frontend/tests/portfolio.test.tsx`, new `frontend/tests/projects-summary.test.tsx`

**Interfaces:**
- Consumes: Task 1 hooks and components; Task 2 fields.
- Produces:
  - Portfolio filter spec `{ role: enum ContractRole values, attention: enum["all","attention","week"], q: text }`. It replaces the `useState` `TableFilter` at `portfolio/page.tsx:90`. Portfolio still makes exactly one Overview request.
  - `summariseProjects(rows: ProjectRow[], late: Set<string> | null): { total; contractor; developer; behind: number | null }`. Contractor means `contract_role === "contractor"`. Developer means `employer` or `employer_agent`. `behind` is null when late projects are `NOT_LICENSED` (the card is hidden).
  - `filterProjects(rows, filters, late)`.

- [ ] **Step 1: Write failing tests:**
  - Portfolio `keeps the filter in the URL`: clicking the "Deadlines this week" card sets `?attention=week`. The table shows only rows with `waiting.deadlines_week > 0`. A fresh render with `?attention=week` shows the same rows with the card pressed.
  - Portfolio `one request`: the fetch mock sees exactly one `/overview/portfolio/table` call and no other `/overview` call.
  - Projects `cards match rows`: for 3 contractor, 2 developer and 1 late, the cards read 6/3/2/1. Clicking "Behind schedule" leaves 1 row. `?role=contractor&q=Tower` filters by role and name/code.
  - Projects `late not licensed`: with `getLateProjects` returning not licensed, there is no "Behind schedule" card and the other cards still show.
- [ ] **Step 2: Run** `pnpm test tests/portfolio.test.tsx tests/projects-summary.test.tsx`. Expect FAIL.
- [ ] **Step 3: Implement.** Projects fetches `/projects` and `/overview/projects/late` in parallel. The list renders without waiting for the late request.
- [ ] **Step 4: Run** the tests, `pnpm typecheck` and `pnpm lint`. Expect PASS.
- [ ] **Step 5: Commit** `feat(ui): portfolio and projects dashboards with URL filters`.

### Task 4: Deadlines and Notices

**Files:**
- Create: `frontend/lib/summaries/deadlines.ts`
- Modify: `frontend/components/notices/DeadlinesView.tsx` (replace the ad-hoc `useSearchParams` reads at lines 82–85 with `useListFilters`), messages
- Test: `frontend/tests/deadlines.test.tsx`

**Interfaces:**
- Produces:
  - `dueBand(row: DeadlineView): "overdue" | "7d" | "30d" | null`. It uses the row's `days_left`: `< 0` gives `overdue`, `0–7` gives `7d`, `8–30` gives `30d`, otherwise null. A received or no-due-date row gives null.
  - `summariseDeadlines(rows, side): { overdue; d7; d30; failed }`. It counts only rows whose `owed_by` is ours, unless the screen's side switch shows theirs. `failed` counts rows with `failed_reminders > 0`.
  - Filter spec `{ due: enum["overdue","7d","30d"], failed: flag, project: text (uuid), from: date, to: date, q: text }`. `from`/`to` apply to `due_date`, inclusive. `project` keeps today's `?project=` key, so existing links still work.

- [ ] **Step 1: Write failing tests:**
  - `bands do not overlap`: rows with days_left −2, 0, 7, 8, 30, 31 and null give overdue, 7d, 7d, 30d, 30d, null, null.
  - `card click filters`: clicking "Overdue" sets `?due=overdue`, and the list row count equals the card value. The "Due in 7 days" card keeps its own number while the Overdue filter is on.
  - `old project links work`: `?project=<id>` still filters to that project.
  - `date range`: `?from=2026-12-01&to=2026-12-07` keeps only rows with due dates in that range, both ends included.
- [ ] **Step 2: Run** `pnpm test tests/deadlines.test.tsx`. Expect FAIL.
- [ ] **Step 3: Implement.** Keep the existing `le7`/`le14` urgency badges as they are.
- [ ] **Step 4: Run** the tests and `pnpm typecheck`. Expect PASS.
- [ ] **Step 5: Commit** `feat(ui): deadlines dashboard and filters`.

### Task 5: Documents

**Files:**
- Modify: `backend/app/documents/router.py` (list returns `uploaded_at`), `frontend/lib/api.ts` (`DocumentSummary.uploaded_at: string`), `frontend/components/documents/DocumentsView.tsx`, `DocumentList.tsx`, messages
- Create: `frontend/lib/summaries/documents.ts`
- Test: `backend/tests/documents/` (the list test), `frontend/tests/documents.test.tsx`

**Interfaces:**
- Produces:
  - `summariseDocuments(rows): { total; byKind: Record<DocumentKind, number>; noText: number }`.
  - Filter spec `{ kind: enum DocumentKind, text: enum["with","none"], from: date, to: date, q: text }`. `from`/`to` apply to the date part of `uploaded_at` in the browser's time zone.

- [ ] **Step 1: Write failing tests.** Backend: `test_list_includes_uploaded_at`. Frontend: the card values for a mixed list; clicking "Contract" gives `?kind=contract` and the row count equals the card; `?text=none` keeps only rows where `has_text_layer` is false.
- [ ] **Step 2: Run** `bash <runner> python -m pytest -q tests/documents` and `pnpm test tests/documents.test.tsx`. Expect FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the same commands. Expect PASS.
- [ ] **Step 5: Commit** `feat: documents dashboard and filters`.

### Task 6: Correspondence summary

**Files:**
- Modify: `backend/app/pmo/mail_api.py`, `frontend/lib/pmo-api.ts`, `frontend/components/pmo/CorrespondenceView.tsx`, `MailFilters.tsx`, messages
- Test: `backend/tests/pmo/test_mail_api.py`, `frontend/tests/pmo-mail.test.tsx`

**Interfaces:**
- Produces:
  - `_mail_where(project_id, *, category, direction, from_org, q, sent_from, sent_to, status, due, on: date) -> list[ColumnElement[bool]]`. Both the list and the summary use it.
  - New list params `status: Literal["awaiting","replied"] | None` and `due: Literal["7d"] | None`. `awaiting` uses `AWAITING_REPLY`; move that constant from `overview/api.py` into `mail_api.py`, and have overview import it. `replied` means incoming with `HAS_REPLY`. `due=7d` means awaiting with `response_required_by` from `on` to `on + 7 days`. `on` comes from `clocks.today(tz)`, where `tz` is from `get_work_settings`.
  - `GET /projects/{project_id}/pmo/mail/summary?category&from_org&q -> MailSummary` with fields `{awaiting: int, due_7d: int, in_month: int, out_month: int, month_from: date, month_to: date}`. The month is the company's current calendar month. The frontend's month cards set `direction` with `sent_from=month_from` and `sent_to=month_to`.

- [ ] **Step 1: Write failing tests.** Backend: `test_mail_summary_matches_list`, where each summary number equals the list `total` for the matching filters on the seeded `MAILSET`; `test_mail_summary_empty_project` gives all zeros; `test_mail_summary_other_tenant` returns 404, as the list does. Frontend: clicking "Waiting for our reply" sets `?status=awaiting` and drops `offset`; the summary request carries only `category`, `from_org` and `q`.
- [ ] **Step 2: Run** `bash <runner> python -m pytest -q tests/pmo/test_mail_api.py tests/overview` and `pnpm test tests/pmo-mail.test.tsx`. Expect FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the same commands. Expect PASS.
- [ ] **Step 5: Commit** `feat(pmo): correspondence summary and status filters`.

### Task 7: Change records summary

**Files:**
- Create: `backend/app/pmo/change_status.py` (move `normalised_status`, `is_approved`, `APPROVED_PREFIX`, `APPROVED_EXACT`, `_NOT_WORD`, `CurrencyAmount` out of `overview/api.py`; overview re-imports them)
- Modify: `backend/app/pmo/unifier_api.py`, `frontend/lib/pmo-api.ts`, the change-records page and `ChangeRecordFilters`, messages
- Test: new `backend/tests/pmo/test_change_status.py`, `backend/tests/pmo/test_unifier_api.py`, `frontend/tests/` (the change-records test file)

**Interfaces:**
- Produces:
  - `approved_sql(column) -> ColumnElement[bool]`: the SQL twin of `is_approved`, built with `regexp_replace`/`btrim` on Postgres.
  - `_record_where(project_id, *, bp_type, category, status, q, overdue, created_from, created_to, on) -> list[...]`. `status="open"` means `~approved_sql`. Any other `status` keeps today's exact match. `overdue` (`bool`) means `due_on < on` and not approved.
  - `GET /projects/{project_id}/pmo/change-records/summary?bp_type&category&q&created_from&created_to -> ChangeRecordSummary` with `{open: int, overdue: int, claimed: list[CurrencyAmount], approved: list[CurrencyAmount]}`. `claimed` sums `amount` and `approved` sums `approved_amount` of approved records, both per currency. Amounts are shown to the same readers as the list, which today means all readers.

- [ ] **Step 1: Write failing tests:**
  - `test_approved_sql_agrees_with_python`: for `["Approved", "approved - final", "Closed/Approved", "closed  approved", "Pending", "", None, "Not approved"]`, the SQL `select approved_sql(literal(v))` equals `is_approved(v)` for every value.
  - `test_change_record_summary_matches_list`: `open` equals the list total with `status=open`, and `overdue` equals the list total with `overdue=true`.
  - An empty project gives zeros and empty amount lists.
  - Frontend: claimed and approved amounts render display-only, with no `aria-pressed`; clicking "Overdue" sets `?overdue=1`.
- [ ] **Step 2: Run** `bash <runner> python -m pytest -q tests/pmo/test_change_status.py tests/pmo/test_unifier_api.py tests/overview` and the frontend test. Expect FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the same commands. Expect PASS.
- [ ] **Step 5: Commit** `feat(pmo): change records summary and filters`.

### Task 8: Imports summary

**Files:**
- Modify: `backend/app/pmo/api.py` (`list_imports`), `frontend/lib/pmo-api.ts`, `frontend/app/[locale]/(portal)/projects/[id]/imports/page.tsx`, `ImportHistory`, messages
- Test: `backend/tests/pmo/test_imports_api.py`, the imports frontend test

**Interfaces:**
- Produces:
  - New `list_imports` params `status: str | None`, `from_: date | None = Query(None, alias="from")` and `to: date | None`. The status filter applies to the **shown** status (`shown_status`), in Python, after the rows are read. The date range applies to `created_at` in the company's time zone.
  - `GET /projects/{project_id}/pmo/imports/summary -> ImportsSummary` with `{last: ImportSummary | None, failed: int, links_proposed: int}`. `failed` counts shown status `failed` over all of the project's imports. `links_proposed` counts the project's `PmoLink` rows with `status == "proposed"`.
  - The "Links to review" card links to `?tab=links&status=proposed`.

- [ ] **Step 1: Write failing tests.** Backend: a summary over a failed and a done import gives `failed == 1` and `last` is the newest; `status=failed` on the list returns only the failed import, even when the stored status differs from the shown one (stub the AI job state as in the existing imports tests); an empty project gives `last` null and zeros. Frontend: the card link href and the `?status=failed` filter.
- [ ] **Step 2: Run** `bash <runner> python -m pytest -q tests/pmo/test_imports_api.py` and the frontend test. Expect FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the same commands. Expect PASS.
- [ ] **Step 5: Commit** `feat(pmo): imports summary and filters`.

### Task 9: Contract register

**Files:**
- Create: `frontend/lib/summaries/register.ts`
- Modify: `ContractRegister` / `RegisterTable` under `frontend/components/notices/`, messages
- Test: the register frontend test file

**Interfaces:**
- Produces: `summariseRegister(duties: DutyView[]): Record<DutyStatus, number>`. Filter spec `{ status: enum DutyStatus, q: text }`, where `q` matches `clause_ref` or `title`. The cards read Confirmed, To review (`proposed`) and Rejected.

- [ ] **Step 1: Write failing tests**: the counts for a mixed register; clicking "To review" filters to the proposed duties; a fresh render with `?status=rejected` shows the rejected duties with that card pressed.
- [ ] **Step 2: Run.** Expect FAIL. **Step 3: Implement.** **Step 4: Run.** Expect PASS.
- [ ] **Step 5: Commit** `feat(ui): contract register dashboard and filters`.

### Task 10: Licence and seats

**Files:**
- Create: `frontend/lib/summaries/licence.ts`
- Modify: `frontend/app/[locale]/(portal)/admin/licence/page.tsx`, `components/licence/LicenceSummary.tsx`, messages
- Test: the licence frontend test file

**Interfaces:**
- Produces: `summariseLicence(licence, seats, today: string): { used; free; daysLeft: number | null; modulesOn: number }`. `daysLeft` is the licence end date minus `today`, in days, and is negative once the licence has ended. All four cards are display-only, built from the two requests the page already makes.

- [ ] **Steps 1–5** as above. Test: for 7 of 10 seats used, an end date 12 days ahead and 2 modules, the cards read 7, 3, 12 and 2. Commit `feat(ui): licence summary cards`.

### Task 11: AI providers and routing

**Files:**
- Create: `frontend/lib/summaries/providers.ts`, `frontend/lib/summaries/routing.ts`
- Modify: `frontend/app/[locale]/(portal)/platform/ai/page.tsx`, `ProviderList`, `platform/ai/routing/page.tsx`, messages
- Test: the platform AI tests (`platform-ai-*.test.tsx`)

**Interfaces:**
- Produces:
  - `isFailing(p: Provider): boolean`: some `results` entry with `current && !passed`.
  - `summariseProviders(list): { enabled; failing }`. The provider filter spec is `{ status: enum["enabled","disabled","failing"], q: text }`, where `q` matches name or model.
  - "Cost this month" is display-only. It comes from the existing usage call for the current month (`platform-api.ts:471`), made in parallel with the provider list.
  - `summariseRouting(routing, pins): { routedJobs; pinnedCompanies }`. Both cards are display-only.

- [ ] **Steps 1–5** as above. Tests: a provider with one current failing result counts as failing and an old failing result does not; `?status=failing` filters the list; the usage request carries this month's `month`. Commit `feat(ui): AI console summaries and filters`.

### Task 12: Companies

**Files:**
- Create: `frontend/lib/summaries/companies.ts`
- Modify: `frontend/app/[locale]/(portal)/platform/companies/page.tsx`, messages
- Test: the companies frontend test file

**Interfaces:**
- Produces: `companyStatus(row, today): "active" | "ending" | "ended" | null`. It is null with no end date. `ended` means the end date is before today, `ending` means it is within 30 days of today, and `active` covers everything else. `summariseCompanies(rows, today): { total; ending; ended; users }`, where `users` sums the rows whose `users` is not null. Filter spec `{ status: enum[...], q: text }`.

- [ ] **Steps 1–5** as above. Tests: end dates of yesterday, today, today+30, today+31 and null give ended, ending, ending, active and null; null users are skipped in the sum. Commit `feat(ui): companies summary and filters`.

### Task 13: Whole-branch checks, rulings and PR

- [ ] **Step 1:** Run the full backend suite, mypy and ruff format/check through `<runner>`. Expect PASS.
- [ ] **Step 2:** Run `pnpm test`, `pnpm typecheck` and `pnpm lint`. Expect PASS.
- [ ] **Step 3:** Run `bash frontend/e2e/backend-in-docker.sh up`, then `pnpm e2e`, then `… down`. Expect PASS with `speed.spec.ts` unchanged (`git diff origin/main -- frontend/e2e/speed.spec.ts` is empty).
- [ ] **Step 4:** Write `docs/plans/2026-11-28-plan-09-rulings.md` in the format of the Plan 08 rulings. Commit it.
- [ ] **Step 5:** Ask the owner before pushing. Then push `dashboards-filters` and open a PR against `main`.
