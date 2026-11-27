# Plan 07: Redesign in the Dar CRM Style — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Move every existing Manara screen onto a project-first menu and the Dar CRM colours, parts and screen types, with a Portfolio home, without adding features.

**Architecture:** The backend opens the two Overview reads to every reader (cost hidden from viewers) and adds one table endpoint. The frontend gets new tokens, a small UI kit (`components/ui/`), a new shell, and project tools under `/projects/[id]/<tool>` with permanent redirects from the old addresses. Each existing screen is then re-housed in one of four screen types; its data calls and behaviour do not change.

**Tech Stack:** Next.js 15.5 (app router, `[locale]`, next-intl), React 19.1, Tailwind 4.3 (`frontend/styles/tokens.css`), Vitest, Playwright; FastAPI, SQLAlchemy async, pytest.

**Spec:** `docs/specs/2026-11-27-redesign-look1-design.md` (approved 2026-11-27). Mockups: `docs/specs/assets/2026-11-27-look1-mockup.html` (Portfolio), `2026-11-27-project-overview-mockup.html`, `2026-11-27-deadlines-mockup.html`. Read them as HTML for sizes, spacing and colours; their figures are samples.

## Global Constraints

- **Branch:** work on a new branch `redesign-dar` cut from `demo-poc`. Never commit to `demo-poc` (PR #4 auto-fix pushes it). Never push without the owner's OK.
- **Staging:** `git add` named paths only. The working tree has frontend files modified by line endings only; never stage a file this plan did not change.
- **No new features:** no new records, modules, imports or AI features. The only new endpoint is `GET /overview/portfolio/table`.
- **Figures match:** every number on Portfolio and project Overview comes from the same backend functions the detail screens use.
- **Roles:** `admin`, `contracts_manager`, `project_user`, `viewer` unchanged. Cost figures are hidden from `viewer` (spec 8a item 5).
- **Licence gating:** an unlicensed tool or column is hidden. A licensed module with no data shows a short reason, never `0`.
- **Colours (light):** page `#eef2f2`, surface `#ffffff`, surface-2 `#f6f9f9`, text `#0f2430`, muted `#5e7480`, line `#dce5e5`, nav `#0f2430`, nav text `#c9d8dd`, lapis `#2b59e8`, coral `#e5553d`, amber `#e8a21b`, green `#1fa97a`, brass `#c79a3b`, teal `#12b5a6`.
- **Colours (dark):** page `#0a1a22`, surface `#10262f`, surface-2 `#142e39`, text `#e8f0f2`, muted `#8fa6b0`, line `#1f3b47`, nav `#071419`.
- **Tints (background / text):** red `#fce3de` / `#a8301d`, amber `#fbeecd` / `#8a5a00`, green `#d8f3e8` / `#1f6b43`, lapis `#e3eafd` / `#1f43b8`, grey `#eef2f2` / `#5e7480`.
- **Shapes:** cards 16 px corners, 1 px line, shadow on hover only; controls and menu items 12 px; hero 24 px; pills full-round; side menu 256 px, 76 px collapsed; page max width 1400 px, 32 px padding.
- **Status thresholds:** SPI or CPI below 0.95 red tint, 0.95–0.99 amber tint, 1.00 and above neutral. Always number plus words.
- **Accessibility:** touch targets at least 44 px, text contrast at least 4.5:1, full keyboard use, RTL through logical properties (`ms-`, `ps-`, `border-s`).
- **Strings:** every visible string in `frontend/messages/en.json` and `ar.json`. Arabic is machine-drafted and flagged for native review.
- **Speed budgets** (laptop kit, warm cache, 20 projects): Portfolio table visible in 1.0 s after navigation (2.0 s first load); tool-to-tool in one project 0.5 s to first content; `GET /overview/portfolio/table` answers in 300 ms.
- **Motion:** content cross-fade 150–200 ms; menus 120 ms; all instant under `prefers-reduced-motion: reduce`.
- **New dependency:** `lucide-react` only (icons). Run `pnpm add lucide-react` in `frontend/` on the host and commit the lockfile.
- **Commands:** frontend from `frontend/`: `pnpm test`, `pnpm typecheck`, `pnpm lint`, `pnpm e2e`. Backend commands run in Docker through the controller's `test-in-docker.sh` runner (as in Plans 04 and 06): `bash <runner> python -m pytest -q -m "not live and not slow" [paths]`, `bash <runner> python -m mypy`, `bash <runner> python -m ruff check .`.
- **Commits** end with `Co-Authored-By: Claude Fable 5.2 <noreply@anthropic.com>`.

## Review Focus

1. **A company with no projects.** Portfolio shows the empty state with one sentence and a link to All projects; no `NaN`, no empty table frame. (Task 8)
2. **A viewer.** The API omits cost for viewers and the screen removes the Cost column, the Cost tile figure and the "Over budget" card; no blank column or `0`. (Tasks 1, 2, 8, 9)
3. **An old bookmarked address with a locale and a query string** (`/ar/pmo/<id>/cost?from=mail`). It lands on `/ar/projects/<id>/cost?from=mail`. (Task 5)
4. **Recent projects that no longer exist, or storage that throws.** A stored id that is not in the company's project list is dropped silently; with storage blocked the menu shows the first five projects by name. (Task 6)
5. **A long Arabic project name in RTL.** The side menu, breadcrumb, hero and table truncate it with the full name in `title`; nothing overflows or pushes the layout. (Tasks 7, 9)

---

## File Structure

| Path | Responsibility |
|---|---|
| `backend/app/overview/api.py` | Roles, cost hiding, the table endpoint |
| `backend/tests/overview/test_overview_api.py`, `test_portfolio_table.py` | Backend tests |
| `frontend/styles/tokens.css` | Colour, radius and shadow tokens, light and dark |
| `frontend/components/ui/*.tsx` | The kit: `Card`, `Button`, `Segmented`, `Pill`, `Avatar`, `KpiCard`, `PageHeader`, `DataTable`, `EmptyState`, `Skeleton`, `Hero`, `ToolTile`, `MasterDetail`, `NavLink` |
| `frontend/components/shell/SideMenu.tsx`, `TopBar.tsx`, `Trail.tsx`, `JumpTo.tsx`, `UserChip.tsx` | The shell |
| `frontend/lib/nav.ts` | Menu model: company items, project tools, active key |
| `frontend/lib/recent-projects.ts`, `jump.ts`, `cache.ts`, `status.ts` | Recent projects, jump-to search, response cache, SPI/CPI status |
| `frontend/lib/overview-api.ts` | Client types for the changed and new endpoints |
| `frontend/app/[locale]/(portal)/portfolio/page.tsx` | Portfolio |
| `frontend/app/[locale]/(portal)/projects/[id]/…` | Project layout and tools |
| `frontend/next.config.ts` | Permanent redirects |
| `frontend/e2e/redesign.spec.ts`, `speed.spec.ts`, `speed_fixtures.py` | Redirect, navigation and speed checks |

---

### Task 1: Open the Overview reads to every reader and hide cost from viewers

**Files:**
- Modify: `backend/app/overview/api.py`
- Test: `backend/tests/overview/test_overview_api.py`

**Interfaces:**
- Produces: `READERS: Final = require_roles(*CAN_READ)`; `NOT_PERMITTED: Final = Unavailable(unavailable="not_permitted")`; `Unavailable.unavailable: Literal["not_licensed", "not_permitted"]`; `def sees_cost(user: CurrentUser) -> bool` (true unless the user's only company role is `viewer`).

- [ ] **Step 1: Write the failing tests** in `test_overview_api.py`:
  - `test_portfolio_readable_by_each_reader`: for `contracts_manager`, `project_user`, `viewer`, `GET /overview/portfolio` is 200.
  - `test_project_overview_readable_by_viewer`: 200.
  - `test_viewer_gets_no_cost`: as `viewer` on a project with budget and actuals, `cost == {"unavailable": "not_permitted"}`, `earned_value["cpi"] is None`, `earned_value["ac"] is None`, `earned_value["cpi_reason"] is None`, and `earned_value["spi"]` equals the admin's value; portfolio card `cpi == {"unavailable": "not_permitted"}`.
  - `test_project_user_gets_cost`: `cost` and `cpi` equal the admin's.
  - Update the existing admin-only refusal tests: a user with no company role still gets 403.
- [ ] **Step 2: Run** `bash <runner> python -m pytest -q tests/overview`. Expect FAIL (403 for readers).
- [ ] **Step 3: Implement.** Replace `ADMIN_ONLY` with `READERS` on both routes. Widen `Unavailable`. Add `sees_cost`. When it is false: set `cost` and card `cpi` to `NOT_PERMITTED`, and return the earned value with `ac`, `cpi`, `cpi_reason` set to `None` (`dataclasses.replace`). Update the module docstring: F37 is superseded for these reads by spec 6.3.
- [ ] **Step 4: Run** the tests, `mypy`, `ruff check`. Expect PASS.
- [ ] **Step 5: Commit** `feat(overview): readers see the overview; cost hidden from viewers`.

### Task 2: The portfolio table endpoint

**Files:**
- Modify: `backend/app/overview/api.py`
- Create: `backend/tests/overview/test_portfolio_table.py`

**Interfaces:**
- Consumes: `READERS`, `sees_cost`, `NOT_LICENSED`, `NOT_PERMITTED`, `_clock_counts`, `_correspondence`, `_change_records`, `_baseline_finish`, `list_updates`, `earned_value`.
- Produces: `GET /overview/portfolio/table -> list[PortfolioRow]`:

```python
class Waiting(BaseModel):
    deadlines: int        # our running deadlines: overdue plus due within 30 days
    mail: int             # incoming mail awaiting our reply
    change_records: int   # change records whose status is not approved
    next_due: date | None # the earliest due date among our running deadlines and reply-by dates

class PortfolioRow(BaseModel):
    project_id: uuid.UUID
    name: str
    code: str | None
    contract_role: str
    spi: Decimal | None | Unavailable
    cpi: Decimal | None | Unavailable
    days_late: int | None | Unavailable   # latest finish minus baseline finish, whole days; None without both
    theirs_received: int | Unavailable    # the other side's notices received (WatchingCounts.received)
    waiting: Waiting                       # a part whose module is not licensed counts 0
```

Rows are sorted: `waiting.next_due` ascending with `None` last, then `spi` ascending with `None` and `Unavailable` last, then `name`.

- [ ] **Step 1: Write the failing tests:**
  - `test_table_matches_project_overview`: for each project, `spi`, `cpi`, `theirs_received`, `waiting.mail` and `waiting.change_records` equal the values derived from `GET /projects/{id}/overview` (`earned_value.spi`, `.cpi`, `watching.received`, `correspondence.awaiting_reply`, total of `change_records.by_status` minus `approved`), and `waiting.deadlines == deadlines.overdue + deadlines.d30`.
  - `test_days_late`: baseline finish 1 March, latest finish 15 April gives `days_late == 45`; one update only gives `None`.
  - `test_sort_worst_first`: a project with `next_due` in 3 days precedes one with 9 days, which precedes one with `None`.
  - `test_notices_only_company`: `spi`, `cpi`, `days_late` are `{"unavailable": "not_licensed"}` and `waiting.mail == 0`.
  - `test_viewer_table_has_no_cpi`: `cpi == {"unavailable": "not_permitted"}`.
  - `test_no_projects`: `[]`.
  - `test_other_company_projects_absent`: tenant B's project is not listed for tenant A.
- [ ] **Step 2: Run** `bash <runner> python -m pytest -q tests/overview/test_portfolio_table.py`. Expect FAIL (404).
- [ ] **Step 3: Implement** `get_portfolio_table`. Compute `_clock_counts` once per request. Add `async def _next_due(session, on) -> dict[uuid.UUID, date]` reading the same running-deadline rows as `_clock_counts` and the same awaiting-reply rows as `_correspondence`; do not write a second definition of "running" or "awaiting reply".
- [ ] **Step 4: Run** tests, `mypy`, `ruff check`. Expect PASS.
- [ ] **Step 5: Commit** `feat(overview): portfolio table endpoint`.

### Task 3: Tokens

**Files:**
- Modify: `frontend/styles/tokens.css`, `frontend/app/globals.css`, `frontend/tests/tokens.test.ts`, every `.tsx` under `frontend/app` and `frontend/components` that uses a removed token class
- Delete: `frontend/components/shell/HazardBand.tsx` and its use in `app/[locale]/(portal)/layout.tsx`

**Interfaces:**
- Produces Tailwind colours: `ink` (`#0f2430`), `page` (`#eef2f2`), `surface`, `surface-2`, `text`, `muted`, `line`, `nav`, `navfg`, `lapis`, `coral`, `amber`, `green`, `brass`, `teal`, and tints `tint-red`/`on-red`, `tint-amber`/`on-amber`, `tint-green`/`on-green`, `tint-lapis`/`on-lapis`, `tint-grey`/`on-grey`; radii `--radius-ctl: 12px`, `--radius-card: 16px`, `--radius-hero: 24px`; `--shadow-hover: 0 6px 18px rgb(15 36 48 / 0.08)`.
- Removed names and their replacements: `safety` → `lapis`, `concrete` → `page`, `steel` → `lapis`, `urgent` → `coral`, `soon` → `amber`, `done` → `green`.

- [ ] **Step 1: Rewrite `tokens.test.ts`:** one `it.each` row per token above with its light value from Global Constraints; the dark block asserts `--color-page: #0a1a22`, `--color-surface: #10262f`, `--color-text: #e8f0f2`, `--color-nav: #071419`; a test that no file under `app/` or `components/` contains `safety`, `concrete`, `steel`, `-urgent`, `-soon` or `-done` as a class fragment.
- [ ] **Step 2: Run** `pnpm test tests/tokens.test.ts`. Expect FAIL.
- [ ] **Step 3: Implement.** Rewrite `tokens.css`; set `html` background to `var(--color-page)`; replace the removed class names across `app/` and `components/`; remove `HazardBand`.
- [ ] **Step 4: Run** `pnpm test`, `pnpm typecheck`, `pnpm lint`. Expect PASS.
- [ ] **Step 5: Commit** `feat(ui): Dar CRM colour and shape tokens`.

### Task 4: The UI kit

**Files:**
- Create: `frontend/components/ui/{Card,Button,Segmented,Pill,Avatar,KpiCard,PageHeader,DataTable,EmptyState,Skeleton,Hero,ToolTile,MasterDetail}.tsx`, `frontend/lib/status.ts`
- Test: `frontend/tests/ui-kit.test.tsx`, `frontend/tests/status.test.ts`
- Modify: `frontend/package.json` (`lucide-react`)

**Interfaces (all produced here, used by Tasks 7–11):**

```ts
// lib/status.ts
export type Tone = "red" | "amber" | "green" | "lapis" | "grey";
export function indexTone(value: string | null): "red" | "amber" | "neutral"; // <0.95, 0.95–0.99, else
// components/ui
Card({ className?, children })                         // rounded card, 1px line, surface
Button({ kind: "brass" | "ghost" | "dark", ...buttonProps })  // min-h 44px, 12px corners
Segmented<T>({ value: T, options: { value: T; label: string }[], onChange, label })  // role="tablist"
Pill({ tone: Tone, children })
Avatar({ name: string, size?: number })               // initials from the first two words; colour from a stable hash of name
KpiCard({ label, value, dot: Tone, hint?, href? })
PageHeader({ title, sub?, actions? })                 // h1 with style viewTransitionName "page-title"
DataTable<Row>({ columns: { key; header; cell(row); align? }[], rows, rowKey, rowHref?, caption })
EmptyState({ title, body, action? })
Skeleton({ lines?: number, className? })
Hero({ title, tags?, description?, figures: { label; value }[] })
ToolTile({ href, icon, label, description, figure?, accent: "lapis" | "brass" | "teal" })
MasterDetail({ list, detail, listLabel })             // 280px + 1fr; stacks below 1024px
```

- [ ] **Step 1: Write the failing tests:**
  - `status.test.ts`: `indexTone("0.94") === "red"`, `("0.95") === "amber"`, `("0.99") === "amber"`, `("1.00") === "neutral"`, `(null) === "neutral"`.
  - `ui-kit.test.tsx`: `Segmented` marks the chosen option `aria-selected="true"` and calls `onChange` with the clicked value; `DataTable` renders one `<tr>` per row, a `<caption>`, and with `rows=[]` renders nothing but the header (callers show `EmptyState`); `Avatar name="Tower A"` shows `TA` and `name="برج النور"` shows two Arabic initials; `KpiCard` with `href` is a link; `Button` has `min-h-11`; `ToolTile` without `figure` renders no empty line; `Hero` renders each figure's label and value.
- [ ] **Step 2: Run** `pnpm test tests/ui-kit.test.tsx tests/status.test.ts`. Expect FAIL (modules missing).
- [ ] **Step 3: Implement** the files, taking sizes and colours from the three mockups' CSS (`.card`, `.kpi`, `.seg`, `.btn`, `.pill`, `.hero`, `.tile`, `.md`, `.li`). Icons come from `lucide-react`.
- [ ] **Step 4: Run** `pnpm test`, `pnpm typecheck`, `pnpm lint`. Expect PASS.
- [ ] **Step 5: Commit** `feat(ui): shared kit for the redesigned screens`.

### Task 5: Move project tools under `/projects/[id]` with redirects

**Files:**
- Move: `app/[locale]/(portal)/pmo/[projectId]/{schedule,cost,change-records,correspondence,correspondence/[mailId],imports,imports/[importId],settings}` → `app/[locale]/(portal)/projects/[id]/<same>`; `pmo/[projectId]/links/page.tsx` content becomes a tab of `projects/[id]/imports` (`?tab=links`); `pmo/[projectId]/layout.tsx` → `projects/[id]/layout.tsx`
- Create: `projects/[id]/contract/page.tsx` (tabs Documents, Register, Letters from today's `ContractDocuments`, `contracts/[id]/register` and `projects/[id]/letters`), `projects/[id]/deadlines/page.tsx` (the Deadlines list filtered to the project), `projects/[id]/overview/page.tsx` (today's `ProjectDashboard`, replaced in Task 9), `portfolio/page.tsx` (today's `AdminOverview` body, replaced in Task 8)
- Modify: `frontend/next.config.ts`, `frontend/components/pmo/usePmoProject.ts` and every `Link` or `router.push` to a moved address, `frontend/e2e/*.spec.ts`, affected `frontend/tests/*.test.tsx`
- Create: `frontend/e2e/redesign.spec.ts`

**Interfaces:**
- Produces: `export const PROJECT_TOOLS = ["overview","schedule","cost","change-records","correspondence","contract","deadlines","imports","settings"] as const` in `lib/nav.ts`; `projectHref(id: string, tool: ProjectTool): string`.
- Redirects (`permanent: true`, each also under `/:locale(en|ar)`): `/overview` → `/portfolio`; `/pmo` → `/projects`; `/pmo/:id/links` → `/projects/:id/imports?tab=links`; `/pmo/:id/:path*` → `/projects/:id/:path*`; `/pmo/:id` → `/projects/:id/overview`; `/projects/:id/letters` → `/projects/:id/contract?tab=letters`. `/projects/:id` (today's project page) renders the redirect to `/projects/:id/overview` and its present content moves into the Contract screen's Documents tab. Query strings carry over.
- `contracts/[id]/register`, `documents/[id]`, `letters/[id]`, `notices/[id]`, `/documents`, `/notices` keep their addresses.

- [ ] **Step 1: Write the failing e2e** `redesign.spec.ts`: `test("old addresses redirect")` visits `/en/pmo/<id>/cost?from=mail`, `/ar/pmo/<id>/links`, `/en/overview`, `/en/pmo`, `/en/projects/<id>/letters` and expects the URLs in the table above with the locale and query kept; `test("contract screen has three tabs")` expects tabs Documents, Register, Letters on `/en/projects/<id>/contract`.
- [ ] **Step 2: Run** `pnpm e2e e2e/redesign.spec.ts`. Expect FAIL.
- [ ] **Step 3: Implement** the moves with `git mv`, the redirects, and the link updates. Point existing specs and unit tests at the new addresses.
- [ ] **Step 4: Run** `pnpm test`, `pnpm typecheck`, `pnpm lint`, `pnpm e2e`. Expect PASS.
- [ ] **Step 5: Commit** `refactor(routes): project tools under /projects/[id], old addresses redirect`.

### Task 6: Menu model, recent projects and jump-to

**Files:**
- Modify: `frontend/lib/nav.ts`, `frontend/tests/nav.test.tsx`, `frontend/tests/pmo-nav.test.tsx`
- Create: `frontend/lib/recent-projects.ts`, `frontend/lib/jump.ts`, `frontend/tests/recent-projects.test.ts`, `frontend/tests/jump.test.ts`

**Interfaces:**

```ts
// lib/nav.ts
export type NavItem = { key: string; label: string; href: string; active: boolean; icon: string; badge?: number };
export function buildNavItems(t, activeKey, ent): NavItem[];
//   company users: portfolio, projects, deadlines (module notices_claims), documents, preview (admin), admin (admin)
//   platform owner: the three platform items only (unchanged)
export function buildProjectTools(t, projectId, activeTool, ent): NavItem[];
//   overview always; schedule, cost, change-records, correspondence, imports, settings need pmo readable;
//   contract always; deadlines needs notices_claims readable
export function activeKeyForPath(pathname): string | undefined;  // "/" → home key decided by HomeGate
export function projectFromPath(pathname): { id: string; tool: ProjectTool } | null;
export function switchProjectHref(toId: string, tool: ProjectTool, ent): string; // the same tool if licensed, else overview
// lib/recent-projects.ts  (localStorage key "manara.recentProjects", newest first, max 5)
export function readRecent(): string[];        // [] when storage throws or holds anything but string[]
export function pushRecent(id: string): void;  // no-op when storage throws
export function recentProjects<P extends { id: string; name: string }>(all: P[], recent: string[]): P[];
//   stored ids present in `all`, in stored order, then filled to 5 from `all` sorted by name
// lib/jump.ts
export type JumpResult = { kind: "project" | "tool" | "screen"; label: string; href: string };
export function jumpResults(query, projects, toolsOfCurrentProject, companyItems): JumpResult[]; // max 8, case-insensitive, matches name or code
```

- [ ] **Step 1: Write the failing tests:**
  - `nav.test.tsx`: a pmo+notices admin gets keys `["portfolio","projects","deadlines","documents","preview","admin"]`; a notices-only user gets no pmo tool and `buildProjectTools` returns `["overview","contract","deadlines"]`; `tenders` and `quotes` are gone from the menu; the platform owner list is unchanged; `projectFromPath("/projects/p1/cost/x")` is `{ id: "p1", tool: "cost" }`; `switchProjectHref("p2","cost", notices-only ent)` ends `/projects/p2/overview`.
  - `recent-projects.test.ts`: push order and cap of 5; a stored id missing from `all` is dropped; `localStorage.getItem` throwing gives `[]`; stored `"not json"` gives `[]`; fewer than 5 stored fills by name.
  - `jump.test.ts`: `"tow"` finds project "Tower A"; `"cost"` finds the Cost tool of the current project; an empty query returns `[]`; a query matching 20 projects returns 8.
- [ ] **Step 2: Run** `pnpm test tests/nav.test.tsx tests/recent-projects.test.ts tests/jump.test.ts`. Expect FAIL.
- [ ] **Step 3: Implement.** Keep `COMING_SOON_SLUGS` so `/tenders` and `/quotes` still render the placeholder; they are reachable from the "Coming next" page only.
- [ ] **Step 4: Run** `pnpm test`, `pnpm typecheck`, `pnpm lint`. Expect PASS.
- [ ] **Step 5: Commit** `feat(nav): project-first menu model, recent projects, jump-to`.

### Task 7: The shell

**Files:**
- Create: `frontend/components/shell/{SideMenu,Trail,JumpTo,UserChip}.tsx`
- Modify: `frontend/components/shell/TopBar.tsx`, `frontend/app/[locale]/(portal)/layout.tsx`, `frontend/messages/{en,ar}.json`, `frontend/tests/shell.test.tsx`, `frontend/e2e/shell.spec.ts`
- Delete: `frontend/components/shell/Sidebar.tsx`, `SidebarNav.tsx`

**Interfaces:**
- Consumes: Task 6 functions; `pmoApi` project list (the call `pmo/page.tsx` uses today); `useEntitlements`.
- Produces: `SideMenu` (`<nav aria-label>`; brand with company name; company items; inside a project, that project's tools under its name; "Recent projects" with a status dot; a collapse button whose state is kept in `localStorage` key `manara.menuCollapsed`); `TopBar` (surface background, `JumpTo`, `LanguageSwitch`, `UserChip`); `Trail` (Back, Forward, breadcrumb whose project crumb is a switcher using `switchProjectHref`); `JumpTo` (`role="combobox"`, focus on `/` unless typing in a field, arrow keys and Enter, Escape closes).
- Layout: `<div class="flex min-h-dvh"><SideMenu/><div class="flex min-w-0 flex-1 flex-col"><TopBar/><Trail/><LicenceBanner/><main style="view-transition-name: content">…</main></div></div>`; `main` content is centred at max 1400 px with 32 px padding (16 px below 768 px).

- [ ] **Step 1: Write the failing tests** in `shell.test.tsx`: the menu lists the Task 6 company keys with one `aria-current="page"`; on `/projects/p1/cost` it shows the project's tools with Cost current; pressing `/` focuses the jump box and typing in an `<input>` elsewhere does not; choosing a jump result navigates to its `href`; collapsing hides labels but keeps each link's accessible name; the project switcher on `/projects/p1/cost` offers `/projects/p2/cost`; a 120-character project name renders with `title` equal to the full name and a `truncate` class. In `shell.spec.ts`: Portfolio → a project → Cost → another project through the switcher lands on that project's Cost; the menu and top bar DOM nodes are the same elements before and after (no remount).
- [ ] **Step 2: Run** `pnpm test tests/shell.test.tsx`. Expect FAIL.
- [ ] **Step 3: Implement** from the mockups' `.side`, `.top`, `.trail`, `.ask`, `.user` rules. Add `nav.*`, `topbar.*` and `trail.*` strings in both languages. Remove the old `ProjectSwitcher` from the top bar only if no other screen imports it.
- [ ] **Step 4: Run** `pnpm test`, `pnpm typecheck`, `pnpm lint`, `pnpm e2e e2e/shell.spec.ts`. Expect PASS.
- [ ] **Step 5: Commit** `feat(shell): Dar-style side menu, top bar and trail`.

### Task 8: Portfolio (dashboard screen) and the home rule

**Files:**
- Modify: `frontend/lib/overview-api.ts`, `frontend/app/[locale]/(portal)/portfolio/page.tsx`, `frontend/app/[locale]/(portal)/HomeGate.tsx`, `frontend/messages/{en,ar}.json`, `frontend/tests/overview.test.tsx`
- Create: `frontend/components/overview/{PortfolioKpis,WaitingList,AttentionList,ProjectsTable}.tsx`, `frontend/tests/portfolio.test.tsx`
- Delete: `frontend/components/overview/PortfolioStrip.tsx`, `frontend/app/[locale]/(portal)/overview/page.tsx`

**Interfaces:**
- Consumes: Task 2 endpoint; kit; `lib/hijri.ts`; `lib/status.ts`.
- Produces in `overview-api.ts`: `Unavailable = { unavailable: "not_licensed" | "not_permitted" }`; `isUnavailable` accepts both; `type Waiting`, `type PortfolioRow` mirroring Task 2; `overviewApi.getPortfolioTable(): Promise<PortfolioRow[]>`.
- Home rule in `HomeGate`: platform owner → `/platform/ai` (unchanged); else if any project has `contract_role` `employer` or `employer_agent` → Portfolio; else Deadlines when notices is readable; else the Core landing (unchanged).

- [ ] **Step 1: Write the failing tests** in `portfolio.test.tsx` (API mocked):
  - four KPI cards: Projects = row count; Behind schedule = rows with `days_late > 0`; Over budget = rows with numeric `cpi < 1`; Waiting on you = sum of `deadlines + mail + change_records`.
  - a viewer's rows (`cpi` not permitted) show no "Over budget" card and no Cost column; three KPI cards remain.
  - a notices-only company shows no Schedule or Cost column.
  - a licensed project with `spi: null` shows "No schedule imported", not `0`.
  - `spi "0.91"` with `days_late 45` renders a red pill "0.91 · 45 days late"; `cpi "0.94"` renders "0.94 · over budget".
  - the Waiting list is ordered by `next_due` and shows "Overdue by 2 days" for a past date and "Due in 3 days" for a future one.
  - each project name links to `/projects/<id>/overview`; the role tag reads Developer, Contractor or PMC.
  - `[]` renders the empty state with a link to `/projects`.
  - choosing the "Behind schedule" card filters the table to rows with `days_late > 0`; choosing "Projects" clears the filter.
  - the "Needs attention" filter leaves only rows with a red or amber index or a non-zero waiting count.
  - `HomeGate`: a company with one `employer` project renders Portfolio; contractor-only renders Deadlines.
- [ ] **Step 2: Run** `pnpm test tests/portfolio.test.tsx`. Expect FAIL.
- [ ] **Step 3: Implement** the page as `PageHeader` (greeting, Gregorian and Hijri date, project count; actions: `Segmented` Portfolio / All projects, Export report only if today's Overview has it), `PortfolioKpis`, a `1.35fr 1fr` grid of `WaitingList` and `AttentionList`, then `ProjectsTable` in a `Card`. One call: `getPortfolioTable`. Show `Skeleton` of the final layout's size while loading.
- [ ] **Step 4: Run** `pnpm test`, `pnpm typecheck`, `pnpm lint`. Expect PASS.
- [ ] **Step 5: Commit** `feat(portfolio): dashboard home for developer-side companies`.

### Task 9: Project Overview (module screen) and the project layout

**Files:**
- Modify: `frontend/app/[locale]/(portal)/projects/[id]/layout.tsx`, `projects/[id]/overview/page.tsx`, `frontend/components/overview/ProjectDashboard.tsx`, `frontend/messages/{en,ar}.json`, `frontend/tests/overview.test.tsx`
- Delete: `frontend/components/pmo/PmoTabs.tsx` (the side menu and tiles replace it)
- Create: `frontend/tests/project-overview.test.tsx`

**Interfaces:**
- Consumes: `overviewApi.getProjectOverview`, `Hero`, `ToolTile`, `buildProjectTools`, `pushRecent`.
- Produces: the layout calls `pushRecent(id)` on mount and provides `PmoProjectContext` as today; it renders no header of its own (each tool's `PageHeader` does).

- [ ] **Step 1: Write the failing tests:**
  - the hero shows the project name, the role tag, and the figures SPI, CPI, other side's notices and waiting on you from the overview response.
  - tiles appear under three headings in the spec 6.4a order; each links to `projectHref(id, tool)`.
  - tile figures: Schedule "SPI 0.91 · 45 days late"; Cost "CPI 0.98"; Change records "3 open"; Correspondence "2 waiting for a reply"; Deadlines "1 due in 7 days"; Imports "Last import 24 November".
  - a viewer sees the Cost tile without a figure and no CPI in the hero.
  - a notices-only company sees only Contract & letters and Deadlines tiles and one heading.
  - a licensed module with no data shows its reason line ("No schedule imported") on the tile.
  - opening the page calls `pushRecent` with the project id.
  - a 120-character Arabic project name in `dir="rtl"` renders in the hero with `title` equal to the full name and wraps to at most two lines (`line-clamp-2`).
  - the existing `ProjectDashboard` blocks (finish trend, earned value, data health, links) still render below the tiles with unchanged figures.
- [ ] **Step 2: Run** `pnpm test tests/project-overview.test.tsx`. Expect FAIL.
- [ ] **Step 3: Implement** from the project-overview mockup. The hero gradient is `linear-gradient(100deg, #2b59e8 0%, #2f6fe0 45%, #12b5a6 100%)` with the decorative shapes `aria-hidden`.
- [ ] **Step 4: Run** `pnpm test`, `pnpm typecheck`, `pnpm lint`. Expect PASS.
- [ ] **Step 5: Commit** `feat(project): module-style overview with tool tiles`.

### Task 10: List-and-detail screens

**Files:**
- Modify: `frontend/app/[locale]/(portal)/notices/page.tsx`, `notices/[id]/page.tsx`, `projects/[id]/deadlines/page.tsx`, `projects/[id]/correspondence/page.tsx`, `projects/[id]/correspondence/[mailId]/page.tsx`, `projects/[id]/change-records/page.tsx`, `documents/page.tsx`, `documents/[id]/page.tsx`; `frontend/components/notices/DeadlineList.tsx`, `frontend/components/pmo/{MailList,ChangeRecordList}.tsx`, `frontend/components/documents/DocumentList.tsx`; `frontend/tests/{deadlines,pmo-mail,documents}.test.tsx`

**Interfaces:**
- Consumes: `MasterDetail`, `Card`, `Pill`, `PageHeader`, `Segmented`.
- Rule: the list page and the detail page render the same `MasterDetail`; the detail address stays (`/notices/[id]`, `…/correspondence/[mailId]`, `/documents/[id]`) and selects that record. The list page with no selection shows the first record on wide screens and the list alone below 1024 px. Change records have no detail address today: the selection is `?record=<id>`.

- [ ] **Step 1: Write the failing tests:** in each of the three test files, the list renders as selectable cards in a region labelled by `listLabel`; the selected card has `aria-current="true"`; the detail region shows the same fields the detail page shows today (assert the existing field labels); choosing another card navigates to its detail address; the search box filters the cards by the text the list shows today; an empty list shows the `EmptyState` with the existing empty sentence. Every existing assertion on actions (mark sent, decide, upload, ask) still passes.
- [ ] **Step 2: Run** those tests. Expect FAIL.
- [ ] **Step 3: Implement.** Move each screen's existing detail body into detail cards as in the deadlines mockup (header card with title, pills and actions; then two-column rows). Add nothing the detail page does not already show; the mockup's progress ring appears only where a start and a due date already exist.
- [ ] **Step 4: Run** `pnpm test`, `pnpm typecheck`, `pnpm lint`, `pnpm e2e e2e/notices.spec.ts e2e/notices-employer.spec.ts e2e/documents.spec.ts e2e/pmo.spec.ts`. Expect PASS.
- [ ] **Step 5: Commit** `feat(screens): list-and-detail layout for deadlines, mail, change records, documents`.

### Task 11: Table and form screens

**Files:**
- Modify: `frontend/app/[locale]/(portal)/projects/page.tsx`, `projects/[id]/{schedule,cost,imports,imports/[importId],settings,contract}/page.tsx`, `contracts/[id]/register/page.tsx`, `letters/[id]/page.tsx`, `admin/licence/page.tsx`, `platform/{ai,companies,import-check}/page.tsx`, `preview/page.tsx`, `[section]/page.tsx`, `frontend/components/pmo/ui.tsx`, `frontend/components/shell/ComingSoon.tsx`, and the components those pages render
- Delete: `frontend/app/[locale]/(portal)/pmo/page.tsx` (All projects is `projects/page.tsx`)
- Test: the existing tests of each screen

**Interfaces:**
- Consumes: the kit. Each page: `PageHeader`, then `Card`s; tables through `DataTable` (sticky `surface-2` header, row hover); filters through `Segmented`; buttons through `Button`.
- All projects merges today's `/pmo` picker and `/projects` list into one table: Project, Code, Role, Contracts, and Open (the project's Overview).

- [ ] **Step 1: Update the tests first:** in each screen's test file, add one assertion that the page has exactly one `h1` and that its tables carry a `<caption>`; in the All projects test, assert the merged columns and that every row links to `/projects/<id>/overview`. No behavioural assertion is removed.
- [ ] **Step 2: Run** `pnpm test`. Expect FAIL on the new assertions.
- [ ] **Step 3: Implement** screen by screen. No data call, permission check or copy text changes except headings moved into `PageHeader`.
- [ ] **Step 4: Run** `pnpm test`, `pnpm typecheck`, `pnpm lint`, `pnpm e2e`. Expect PASS. Run a class-name scan: no `rounded-sm` border-only buttons remain outside `components/ui/`.
- [ ] **Step 5: Commit** `feat(screens): table and form screens on the shared kit`.

### Task 12: Smooth cuts, caching and the speed check

**Files:**
- Create: `frontend/lib/cache.ts`, `frontend/components/ui/NavLink.tsx`, `frontend/tests/cache.test.ts`, `frontend/tests/navlink.test.tsx`, `frontend/e2e/speed.spec.ts`, `frontend/e2e/speed_fixtures.py`
- Modify: `frontend/app/globals.css`, `frontend/components/shell/SideMenu.tsx`, `Trail.tsx`, `JumpTo.tsx`, `frontend/components/overview/ProjectsTable.tsx`, `frontend/lib/overview-api.ts`, `frontend/lib/pmo-api.ts` (project list only), `frontend/app/[locale]/layout.tsx` (font preload)

**Interfaces:**

```ts
// lib/cache.ts — in memory, per tab
export function cached<T>(key: string, load: () => Promise<T>, maxAgeMs = 30_000): Promise<T>; // returns the stored value while fresh; one in-flight load per key
export function useCached<T>(key: string, load: () => Promise<T>): { data: T | null; error: unknown };  // shows the stored value at once, then refreshes
export function invalidate(prefix: string): void;  // called after every write in the same area
// components/ui/NavLink.tsx
NavLink(props: LinkProps & { transitionName?: string })  // wraps router.push in document.startViewTransition when it exists and reduce-motion is off; a plain Link otherwise
```

- CSS: `::view-transition-old(content)`, `::view-transition-new(content)` cross-fade 180 ms ease-out; `page-title` morphs; `@media (prefers-reduced-motion: reduce)` sets all view-transition animations to `none`; menus and the switcher fade in 120 ms.
- Cached reads: the project list, `getPortfolioTable`, `getProjectOverview`. Writes that change them call `invalidate`.
- `speed_fixtures.py` seeds 20 projects with schedule, cost and deadlines in the e2e tenant, test-only.

- [ ] **Step 1: Write the failing tests:**
  - `cache.test.ts`: two calls inside 30 s load once; after `invalidate("overview")` the next call loads again; a rejected load is not stored; two concurrent calls share one load.
  - `navlink.test.tsx`: with `document.startViewTransition` defined it is called once on click; undefined, navigation still happens; with `matchMedia("(prefers-reduced-motion: reduce)")` matching, `startViewTransition` is not called; a modified click (Ctrl) is left to the browser.
  - `speed.spec.ts` (20 projects seeded, warm): Portfolio table visible within 1000 ms of clicking Portfolio; Cost → Schedule in one project shows first content within 500 ms; `GET /api/overview/portfolio/table` answers within 300 ms; the Portfolio makes exactly one `/overview/` request.
- [ ] **Step 2: Run** `pnpm test tests/cache.test.ts tests/navlink.test.tsx`. Expect FAIL.
- [ ] **Step 3: Implement.** Use `NavLink` in the side menu, trail, jump results and the projects table (the row's name carries `transitionName="page-title"`).
- [ ] **Step 4: Run** `pnpm test`, `pnpm typecheck`, `pnpm lint`, `pnpm e2e`. Expect PASS. If a speed budget fails, record the measured figure and the cause in the ledger and fix the cause; do not raise the budget.
- [ ] **Step 5: Commit** `feat(ui): smooth screen changes, response cache, speed check`.

---

## Done means

- All twelve tasks reviewed; `pnpm test`, `pnpm typecheck`, `pnpm lint`, `pnpm e2e` and the backend suite are green on `redesign-dar`.
- Every screen in `app/[locale]/(portal)` is one of the four screen types and uses only the kit and the new tokens.
- Old addresses redirect; the speed check passes; with reduce-motion on, screen changes are instant.
- Owner hand-offs listed in the final report: native Arabic review of the new strings, a look at the three screens on the laptop kit, and the merge decision.
