# Redesign: project-first, Look 1, developer portfolio first — design

Status: draft for owner approval · 2026-11-27 · branch base `demo-poc`

## 1. Intent and why

The owner wants Manara to be "very accurate and very easy to use … like Procore … user friendly,
includes dashboards", and screens that are "easy to navigate and fast".

Today the app is organised **by tool** (Contracts, Deadlines, Project controls), so one project's
letters, deadlines, schedule and cost live under different menu items, and the only dashboard
(Overview, Plan 06) is admin-only. Procore feels easy because you always know which project you are
in, every tool sits inside it, and a home screen tells you what needs you.

This redesign reorganises **what already exists**. It adds no new module and no new kind of record.

## 2. Decisions the owner made

| Decision | Owner's answer |
|---|---|
| Scope | Redesign existing features only, nothing new ("Redesign existing, don't make new"). Payment applications, submittals and Saudi code-checking are out. |
| Approach | **C**: a full visual redesign on top of a project-first structure (A). |
| First user | **Developer** side: projects whose `contract_role` is `employer` (or `employer_agent`). Their directors get the portfolio home first. |
| Look | **Same as the owner's Dar CRM** (changed 2026-11-27 from Look 1 · Site office): its colours, shapes and screen types, see 6.4 and 6.4a. Mockups: https://claude.ai/artifact/8eiAK4mFfiBm8WEn4GrgLQ. Readex Pro headings, IBM Plex Sans Arabic body. |
| Feel | Easy to navigate and fast. |

## 3. Goals, non-goals, anti-goals

**Goals**
1. Project-first navigation: Portfolio → a project → that project's tools, everywhere.
2. A portfolio home for company users (not only admins), built from the Overview data.
3. One visual system (Look 1) applied to every screen, in Arabic (RTL) and English, light and dark.
4. Fewer clicks: anything on the home screen is one click from where it is handled.
5. Fast: see §7.

**Non-goals**
- New records, modules, imports or AI features. New *endpoints* only where an existing screen's
  data must be read in one call (the portfolio list for non-admins, §6.3).
- Per-project membership/permissions (today every reader in a company sees every project; unchanged).
- The Bina → Manara code rename (separate, later).
- A mobile app. Screens must still work at phone width.

**Anti-goals** (a failure even if it works)
- A figure on the new home screen that differs from the screen behind it. Every number keeps coming
  from the same functions the detail screens use (as the Overview API does today).
- Breaking a contractor's daily flow: contractors get the same menu structure, and their home
  stays the Deadlines list they use today.
- Sample or placeholder data shown as if real (the mockup's figures are samples).
- A slower app than today.

## 4. Constraints

- Stack stays: Next.js 15 (app router, `[locale]` segment, next-intl), React 19, Tailwind 4 with tokens
  in `frontend/styles/tokens.css`; FastAPI backend with RLS. No new UI framework.
- Roles stay: `admin`, `contracts_manager`, `project_user`, `viewer` (`backend/app/roles.py`), plus the
  platform owner who sees only the platform console.
- Licence gating stays: menu items for unlicensed modules are hidden as today (`lib/nav.ts`).
- Yellow (`--color-safety`) is a fill, never text on a light ground (existing token rule).
- Every visible string in `messages/en.json` and `messages/ar.json`; Arabic needs native review (owner hand-off).
- Existing Playwright and Vitest suites stay green; URLs that change keep a redirect (§5.4).

## 5. Approaches considered

| | Approach | Trade-off | Outcome |
|---|---|---|---|
| A | Project-first menu + portfolio home + clean-up | Biggest structural change, gives the Procore feel | Included |
| B | Portfolio home only, menu unchanged | Quick, but users still jump between tools for one project | Rejected |
| C | Full visual redesign on top of A | Most work, most polish | **Chosen** |

Looks considered (mockups): 1 Site office (**chosen**), 2 Calm and clear (Procore-like white/blue),
3 Boardroom dark (executive cards). Look 1 keeps today's identity, so existing screens change less.

## 6. The design

### 6.1 Navigation (all company users)

Side menu (Look 1), top to bottom:
1. **Portfolio** — the home for developer-side companies (§6.2).
2. **Projects** — the user's recent projects (up to 5, from local storage, falling back to the first 5
   by name), then "All projects".
3. Inside a project, the menu shows that project's tools, in this order, each only when its module is
   licensed: **Overview** (the project dashboard), **Schedule**, **Cost**, **Change records**,
   **Correspondence**, **Contract & letters** (the project's documents, registers and letters),
   **Deadlines** (the Deadlines list filtered to the project), **Imports**, **Settings**.
4. Company-wide items stay below a divider: **Deadlines (all projects)**, **Documents**, **Admin**
   (admins), **Coming next** preview (admins).

A **breadcrumb** at the top of every page shows `Portfolio › <Project> › <Tool>`; the project part is
a switcher (a list of projects, type to filter).

The **top bar search** becomes a "jump to" box: it searches project names/codes and the tool names, and
opens the result. It searches only what the menu could reach; it is not a full-text search.
Keyboard: `/` focuses it.

### 6.2 Portfolio home

Shown as the home screen when the company has at least one `employer`/`employer_agent` project.
A company with only contractor projects keeps today's Deadlines home. (Builder: a mixed company gets
Portfolio.)

Layout as in the Look 1 mockup:
- Greeting line with today's date, Gregorian and Hijri (existing `lib/hijri.ts`).
- Four tiles: **Projects**, **Behind schedule**, **Over budget**, **Waiting on you**. Each tile is a
  link that filters the table below.
- **Project table**: Project · Schedule (SPI, with days late from the finish trend) · Cost (CPI) ·
  Contractor claims (the other side's notices received, open) · Waiting on you (the most urgent item,
  with its due date). Rows sort worst-first by default: the most urgent waiting item, then lowest SPI.
  A row opens the project's Overview.
- "Waiting on you" means, per project: our deadlines due (from `deadline_clocks`), incoming mail
  awaiting our reply (`HAS_REPLY`), and change records whose status is not approved. Same sources as
  the Overview tiles.
- A cell whose module is not licensed or has no data shows a short reason ("No schedule imported"),
  never 0.

Thresholds (status colour): SPI or CPI below 0.95 is red-tinted, 0.95–0.99 orange, ≥1.00 neutral.
Always shown as number plus words, not colour alone.

### 6.3 Who sees what

- Portfolio and project Overview become readable by `CAN_READ` (`contracts_manager`, `project_user`,
  `viewer`) and `admin`, instead of admin only. The licence gate stays "pmo or notices" (Plan 06 F22).
- Cost figures are hidden from `viewer` (8a item 5).
- The Plan 06 admin-only rule (F37) is superseded for these two read endpoints; an audit event is not
  needed for reads (as today).
- New read endpoint `GET /overview/portfolio/table` (or an extension of `/overview/portfolio`) returns
  the table rows in one call, built from the same functions as `/projects/{id}/overview`. Builder picks
  which; the anti-goal on matching figures is binding.

### 6.4 Visual system (Dar CRM style)

- Colours follow the owner's Dar CRM (owner request, 2026-11-27; this replaces the ink/safety-yellow
  palette in `tokens.css` and the "yellow is never text" rule no longer applies because yellow is
  gone). Light: page `#eef2f2`, surface `#ffffff`, surface-2 `#f6f9f9`, text `#0f2430`, muted
  `#5e7480`, line `#dce5e5`, side menu `#0f2430` with `#c9d8dd` text. Dark: page `#0a1a22`, surface
  `#10262f`, surface-2 `#142e39`, text `#e8f0f2`, muted `#8fa6b0`, line `#1f3b47`, side menu
  `#071419`. Accent (primary buttons, links, current-item icon, badges) lapis `#2b59e8`; urgent
  coral `#e5553d`; warning amber `#e8a21b`; good green `#1fa97a`. Fonts unchanged.
- Tokens also add spacing (4-px scale), radii (12 px controls and menu items, 18 px cards, 22 px
  side menu, full-round pills and search), two soft elevations (resting, hover), and status tints
  (red `#fce3de`/`#a8301d`, amber `#fbeecd`/`#8a5a00`, green `#d8f3e8`/`#1f6b43`, lapis `#e3eafd`
  with body text). The builder checks every text/background pair for 4.5:1.
- Shared components, used by every screen: PageHeader (title, breadcrumb, actions), Tile, DataTable
  (sortable, sticky header, horizontal scroll at narrow widths), StatusPill, EmptyState (says why and
  what to do), Skeleton, Tabs, Button (primary ink / secondary outline), SideMenu.
- Every existing screen is moved onto these components; behaviour unchanged.
- Touch targets ≥ 44 px; text contrast ≥ 4.5:1; full keyboard use; RTL mirrors via logical CSS
  properties (`ms-`, `ps-`, `border-s`).

### 6.4a Screen types (same as the owner's Dar CRM; owner request, 2026-11-27)

Every Manara screen is one of these types, built from the same parts as Dar CRM
(https://claude.ai/artifact/7twmuXUJ5ZPBtVSUT5j6KL). Where this section and 6.1, 6.2 or the old
Look 1 layout disagree, this section wins.

- **Shell (all screens).** Dark side menu, 256 px, collapsible to a 76-px icon rail: brand mark with
  the company name under it, then the menu items of 6.1 with icons, then recent projects. White top
  bar with the "Jump to" box (`/`), an all-tools button and the user chip (name, role, menu). Under
  it a thin strip with Back, Forward and the breadcrumb. Page content is centred, max 1400 px,
  32 px padding; title 30 px with a one-line subtitle and actions on the right.
- **Dashboard screen** (Portfolio; the mockup is `2026-11-27-look1-mockup.html`). Four KPI cards
  (label, big figure, coloured dot with one line of context). Then two cards side by side at
  1.35 : 1: "Waiting on you" as a list (days-left badge, item, project, chevron) and "Needs attention"
  as tinted rows (coral for late, amber for over budget). Then the projects table of 6.2 in a card.
- **Module screen** (project Overview; `2026-11-27-project-overview-mockup.html`). Hero banner,
  24-px corners, gradient, with the project name, role tag, one-line description and four figures
  (SPI, CPI, other side's notices, waiting on you). Below it the project's tools as tiles grouped
  under three headings: Project controls (Schedule, Cost, Change records), Contract and letters
  (Contract & letters, Correspondence, Deadlines), Data and settings (Imports, Settings). Each tile:
  icon chip, name, one-line description, one live figure, chevron, 4-px coloured edge. Unlicensed
  tools are left out (8a item 4).
- **List-and-detail screen** (Deadlines, Correspondence, Change records, Documents;
  `2026-11-27-deadlines-mockup.html`). Left column 280 px: search box, then selectable cards. Right:
  a header card for the chosen record (title, pills, progress ring, actions) and detail cards in
  two-column rows (what the contract says, the notice, deadlines table, timeline). It shows only
  data the existing screens already show.
- **Table screen** (All projects, Imports, Admin lists). One card: title and a segmented filter,
  then a table with a sticky tinted header and row hover.
- **Parts.** Cards 16-px corners with a 1-px line and no resting shadow (shadow on hover only).
  Segmented controls with the dark side-menu colour for the chosen option. Buttons 12-px corners:
  primary brass gradient `#d8b055` to `#c79a3b` with dark text, secondary outlined, dark for
  confirm. Pills full-round. Row height at least 44 px.

### 6.5 Contractor companies

Same menu, breadcrumb, components and look. Home stays Deadlines. The portfolio screen is still
reachable from the menu for them (it works for any role).

## 7. Fast

"Fast" means both fewer clicks and quick screens:

- **Clicks:** any home-screen item is ≤ 1 click from the screen that handles it; any tool of the
  current project is ≤ 1 click from anywhere in that project; switching project keeps the tool you are on.
- **Speed budgets** (on the laptop kit, LAN, warm cache, demo company):
  - Portfolio home usable (table visible) ≤ 1.0 s after navigation; ≤ 2.0 s on first load after sign-in.
  - Moving between tools of one project ≤ 0.5 s to first content (skeleton shown immediately).
  - Portfolio table built in one API call; backend responds ≤ 300 ms for 20 projects.
- Means (builder's choice within these): client-side navigation without full reloads, a small shared
  cache of recent API responses so going back is instant, skeletons instead of blank pages, no new
  heavy dependencies, fonts preloaded.
- A Playwright check measures the two navigation budgets on the demo company.

### 7.1 Smooth cuts (owner: "and smooth cuts")

Moving between screens should feel like one continuous app, not page reloads:
- The side menu, top bar and breadcrumb stay still; only the content area changes.
- Content changes with a short cross-fade (150–200 ms, ease-out), using the browser's View
  Transitions where supported and an instant swap elsewhere. Never longer than 200 ms, so it never
  slows the speed budgets above.
- No layout jumps: skeletons have the final layout's size, tables keep their column widths while
  data loads, and numbers do not shift as they arrive (tabular figures).
- Opening a project from the portfolio keeps the row's project name in place as the page header
  (a shared-element transition where supported).
- Menus, the project switcher and tooltips open with a 120 ms fade; hover and focus states change
  without delay.
- With "reduce motion" set in the operating system, all of these become instant swaps.

## 8. URL changes

Project tools move under one prefix: `/[locale]/projects/[id]/<tool>` (overview, schedule, cost,
change-records, correspondence, letters, deadlines, imports, settings). Old URLs (`/pmo/[projectId]/…`,
`/projects/[id]/letters`, `/contracts/[id]/register`, `/notices?project=`) redirect permanently to the
new ones, so bookmarks and e-mailed links keep working.

## 8a. Builder-check answers (designer's calls unless marked)

1. **Overview and the project list.** The company-wide `/overview` becomes Portfolio at `/[locale]/portfolio`;
   `/overview` redirects there. The per-project dashboard is `/projects/[id]/overview`. `/pmo` (today's
   project picker) becomes **All projects** at `/projects` and redirects there. The admin-only `overview`
   item in `lib/nav.ts` is replaced by Portfolio.
2. **Mixed companies.** Portfolio lists **all** projects. Columns are role-neutral: "Waiting on you" is
   already from our side (our deadlines, mail awaiting our reply, change records not approved);
   "Contractor claims" is labelled **"Other side's notices"** for every project. A small role tag
   (Developer / Contractor / PMC) shows beside each project name.
3. **Project tool mapping.** `pmo/[projectId]/{schedule,cost,change-records,correspondence,imports,links,settings}`
   → `projects/[id]/{same}` one-to-one (Links sits under Imports as a tab). **Contract & letters** is
   `projects/[id]/contract` with three tabs: Documents (the project's documents), Register
   (today's `contracts/[id]/register`, with a contract picker when a project has several) and Letters
   (today's `projects/[id]/letters`). **Deadlines** is `projects/[id]/deadlines`, the Deadlines list
   filtered to the project. The company-wide `/documents` and `/notices` stay as company items.
   `documents/[id]`, `letters/[id]`, `notices/[id]`, correspondence mail and import detail pages keep their
   detail role and gain the breadcrumb.
4. **Licence gating.** A column or tool whose module is **not licensed** is hidden, not shown with a
   reason. The short reason ("No schedule imported") is only for a licensed module with no data. A
   notices-only company therefore sees Overview, Contract & letters and Deadlines in a project. That is intended.
5. **Who may see cost figures (designer's call; the owner was asked and gave no preference).** Cost
   figures (CPI, budget, over-budget counts and the Cost tile's figure) are shown to `admin`,
   `contracts_manager` and `project_user`, and hidden from `viewer`. The API leaves those fields out for
   viewers; the screen hides the column, tile and "Over budget" card rather than showing blanks.
   Schedule figures are shown to every reader. This is the cautious choice; opening cost to viewers
   later is a one-line change.
6. **Speed test data.** The speed check seeds 20 projects in a test-only fixture (not the demo pack).
   Recent projects are kept per browser; that is acceptable.
7. **Switching project on a tool the target lacks** (not licensed): open that project's Overview. A tool
   that is licensed but empty opens and shows its empty state.
8. **Tests.** Existing tests move to the new URLs; one test covers every old-URL redirect.
9. **Mockups in the repo.** `docs/specs/assets/2026-11-27-look1-mockup.html` (Portfolio),
   `2026-11-27-project-overview-mockup.html` and `2026-11-27-deadlines-mockup.html` (Design-canvas source;
   read them as HTML for spacing, sizes and colours). The mockup figures are samples.

## 9. Left to the builder

- Order of migrating screens (suggest: shell + components, then portfolio, then project tools, then the rest).
- Whether the portfolio table is a new endpoint or an extension (§6.3).
- Exact skeleton and empty-state wording (English, with Arabic drafts for native review).
- The cache mechanism (§7), within "no heavy new dependency".

## 10. Done means

- Every screen uses the Look 1 components, in en/ar and light/dark.
- Developer-side company opens on Portfolio; contractor-only company on Deadlines.
- Non-admin readers see Portfolio and project Overview; figures equal the detail screens'.
- Screen changes cross-fade without layout jumps, and are instant with reduce-motion on.
- Old URLs redirect; existing tests pass; new tests cover navigation, roles, redirects, RTL and the speed budgets.
