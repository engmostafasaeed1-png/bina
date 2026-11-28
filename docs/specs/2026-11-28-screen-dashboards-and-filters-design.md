# Screen dashboards and filters — design

Status: approved by the owner ("Proceed") · 2026-11-28 · branch `dashboards-filters`, cut from `main` after PRs #2–#6

## 1. Intent and why

The owner asked: "make dashboard in every screen to help users and filters". Today only a few
screens summarise what they hold (Portfolio, Project overview, Cost, Schedule, Licence, AI token use).
On the others a user has to read the whole list to learn what needs them: what is overdue, what is
due this week, what is waiting for a reply.

Each main screen gets a **small dashboard at the top**: a row of summary cards that tell the user what
needs action. Each list screen gets **filters kept in the web address**, so a filtered view can be
reloaded, bookmarked and sent to a colleague. Clicking a card filters the list under it.

## 2. Decisions the owner made

| Decision | Owner's answer |
|---|---|
| Screens | **All** of them, with the cards and filters proposed on 2026-11-28 (table in 4), no corrections. |
| Look | Dar CRM palette and modern rounded shapes, as the rest of the app (Plan 07). Arabic uses Latin digits (`u-nu-latn`). |

## 3. Goals, non-goals, anti-goals

**Goals**
1. Every screen in 4 opens with a card row that answers "what needs me here?".
2. Every list screen has the filters in 4, held in the URL, with a one-click "Clear filters".
3. A card and the list under it always agree: clicking a card shows exactly the rows it counted.

**Non-goals**
- No chart library and no new kinds of records. Charts stay hand-drawn SVG (as `FinishTrend`).
- No saved filter presets, no exports, no per-user dashboard layout.
- Screens that already are dashboards (Project overview, Cost, Schedule, AI token use) are not reworked.

**Anti-goals** (failure even if it works)
- A screen gets slower. The e2e speed budgets in `frontend/e2e/speed.spec.ts` stay as they are.
- A card counts something the user may not see: another company, an unlicensed module, or cost
  figures for a user without cost access.
- A card number disagrees with the list under it.

## 4. What each screen shows

Paths are under `frontend/app/[locale]/(portal)/`. URL keys are given in `code`.

| Screen | Cards | Filters (URL) |
|---|---|---|
| Portfolio (`portfolio`, home) | today's cards kept, plus **deadlines this week** | `role`, `attention`, `q` (today the filter is `useState` only) |
| Projects (`projects`) | total, contractor side, developer side, behind schedule | `role`, `q` |
| Deadlines / Notices (`notices`, `projects/[id]/deadlines`) | overdue, due in 7 days, due in 8–30 days, failed reminders | `due`, `failed`, `project`, `from`/`to` (due date), `q` (exists) |
| Documents (`documents`) | total, one card per type, scans with no text layer | `kind`, `text` (with/without), `from`/`to` (upload date), `q` (exists) |
| Correspondence (`projects/[id]/correspondence`) | waiting for our reply, reply due in 7 days, in this month, out this month | existing filters, plus `status` (awaiting reply / replied) |
| Change records (`projects/[id]/change-records`) | open, total claimed vs approved, overdue | existing filters, plus `from`/`to` (created date) |
| Contract register (`contracts/[id]/register`) | duties confirmed, to review (proposed), rejected | `status`, `q` |
| Imports (`projects/[id]/imports`) | last import (date + status), failed imports, links to review | `status`, `from`/`to` |
| Licence & seats (`admin/licence`) | seats used, seats free, days until the licence ends, modules on | none (not a list) |
| AI providers (`platform/ai`) | enabled, failing accuracy, cost this month | `status` (enabled / disabled / failing), `q` |
| AI routing (`platform/ai/routing`) | jobs routed, companies with a pinned provider | none |
| Companies (`platform/companies`) | companies, licence ends in 30 days, licence ended, total users | `status` (active / ending / ended), `q` |

Calls I made inside the approved table (owner can reverse):
- **Contract register**: duties have no due date, so "due soon" became **to review** (proposed duties).
- **Companies**: a company row has no status field, so "active" means the licence end date is today
  or later; "ending" is within 30 days; "ended" is before today.
- **AI providers**: "failing" means a provider whose latest current accuracy result for any job did
  not pass.
- **Which cards click.** Cards that count rows are clickable; money cards (Change records "claimed
  vs approved", AI "cost this month") and Licence cards are display-only. Each clickable card sets:
  - Portfolio "deadlines this week" → `attention=week`.
  - Projects "behind schedule" → `behind=1` (the summary returns the ids of late projects).
  - Deadlines cards → `due=overdue|7d|30d`, "failed reminders" → `failed=1`.
  - Documents type cards → `kind`; no text layer → `text=none`.
  - Correspondence "waiting" → `status=awaiting`; "reply due in 7 days" → `due=7d`; "in/out this
    month" → existing `direction` plus `sent_from`/`sent_to` for this month.
  - Change records "open" → `status=open`; "overdue" → `overdue=1`.
  - Register cards → `status`; Companies cards → `status`; AI "enabled"/"failing" → `status`.
  - Imports "failed" → `status=failed`; "links to review" opens the existing links tab,
    `?tab=links&status=proposed` (the project's proposed `PmoLink` rows).
- **Deadline bands do not overlap** and are worked out from the due date in the browser: overdue,
  0–7 days, 8–30 days. The existing urgency badges (`le7`, `le14`, `later`) stay as they are.
  Deadline cards count **our** clocks only, as Portfolio does; when the screen's side switch shows
  theirs, the cards follow it. "Failed reminders" counts clocks with at least one failed reminder.
- **Same definitions as the Overview.** Change records "open" = not approved, as
  `_change_records_all`; "overdue" = `due_on` before today and not approved. Correspondence "waiting"
  = incoming, reply required, no reply yet, as `_correspondence_all`. Reusing these keeps Portfolio,
  Overview and the screens agreeing.
- **Imports status is the shown status** (`shown_status`, from the AI job), not the stored column. The
  imports list is short, so the filter and summary are done in Python on the same rows the list uses.
- **Portfolio "deadlines this week"** = our clocks due in 0–7 days, overdue not included (overdue is
  already in today's "waiting" figure).
- **Card counts ignore the card's own filter** (and the pager) but obey the others. With
  `urgency=overdue`, the "due in 7 days" card still shows its number, so the cards stay useful as a
  switch. Search `q` and project/date filters do narrow the cards.

## 5. Approaches

1. **One summary endpoint per screen** (what the owner saw). Exact counts everywhere, but one extra
   request per screen, including screens that already load their whole list.
2. **Count in the browser from the list**. No backend work, but wrong on paged lists (Correspondence,
   Change records, Imports), which only hold one page.
3. **Mixed (chosen, my call):** where the screen already loads the whole list (Projects list,
   Deadlines, Documents, Register, Companies, AI providers, AI routing, Licence), cards and filters are
   computed in the browser from that list: exact, and no extra request. Where the list is paged
   (Correspondence, Change records, Imports), a new `GET …/summary` endpoint takes the same filters as
   the list and returns the counts. Portfolio adds its new figure to the existing table response, so it
   stays one request (speed budget). Facts the screen does not load get a small endpoint: Projects
   "behind schedule" (PMO data), AI providers "cost this month" (reuses `GET /platform/ai/usage?month=`).

Why 3: it keeps every count exact, adds requests only where the data is not already in the browser,
and keeps Portfolio inside its one-request budget.

## 6. How it is built

### 6.1 Shared frontend pieces (`frontend/components/ui/`)
- **`SummaryStrip`**: a responsive row (2 columns on phones, up to 4 on desktop) of the existing
  `KpiCard`. Shows `SkeletonCards` while loading and nothing on error (the list shows the error).
  A card with a `filter` sets that URL key and shows as pressed while it is set; clicking again clears it.
- **`FilterBar`**: lays out the existing `ListSearch`, `Segmented` and `Field` select, a new
  **`DateRange`** (two date inputs, `from`/`to`, ISO `YYYY-MM-DD` in the URL, Latin digits), and a
  "Clear filters" link shown when any filter is set.
- **`useListFilters(spec)`**: built on the existing `lib/useQueryState.ts`. Each screen declares its
  keys and allowed values. Unknown or malformed values in the URL are ignored, as if absent. Changing
  a filter resets `offset`/`page`.
- Pure count and filter functions live in `frontend/lib/` per screen, so they are unit-tested
  without rendering.

### 6.2 Backend (`backend/app/`)
- New summary endpoints are **read-only**, run inside `tenant_session` like the list beside them,
  use the **same dependencies** (roles, module licence) and return `NOT_LICENSED` / `NOT_PERMITTED`
  for figures the user may not see, as the overview does. Cost amounts follow `sees_cost`.
- Each summary endpoint takes **the same filter params as its list** and shares one query builder
  with it, so the two cannot drift.
- New filter params: Correspondence `status`, `due`; Change records `status=open`, `overdue`,
  `created_from`/`created_to`; Imports `status`, `from`/`to`. Existing params are unchanged.
- Portfolio: `Waiting` gains `deadlines_week` (clocks due in 7 days, the existing `_clock_counts`).
- `GET /projects/summary`: counts by `contract_role`, and `behind` (latest finish later than
  baseline), `NOT_LICENSED` without PMO.
- Documents list already returns `uploaded_at` on detail; the list response adds `uploaded_at` so the
  date filter works in the browser.

### 6.3 Speed
- Lists render first; summary requests run in parallel and never block the list.
- Portfolio stays one Overview request. `speed.spec.ts` budgets are not changed.

### 6.4 Words
- All card labels and filter names in `frontend/messages/en.json` and `ar.json`. Numbers with Latin
  digits. Plain words ("Waiting for our reply", not "Awaiting response flag").

## 7. Tests
- **Backend** (pytest, in Docker via `frontend/e2e/backend-in-docker.sh`, `BINA_AI_BACKEND=fake`): each
  summary endpoint and new filter param — counts match the list, other tenants never counted,
  unlicensed module gives `NOT_LICENSED`, cost hidden without cost access.
- **Frontend** (vitest): `SummaryStrip`, `FilterBar`, `DateRange`, `useListFilters` (URL round-trip,
  bad values ignored, offset reset); each screen's count functions; a card click filters its list.
- Typecheck and lint clean. e2e suite passes with budgets unchanged.

## 8. Left to the builder
- Exact card order and icons/tones within the Dar CRM palette (`lib/status.ts` tones).
- Whether a screen-specific count helper lives in its component folder or `lib/`.
- Task order, as long as the shared pieces come first.

## 9. Constraints
- Never read or print `.env` or secrets; no paid API calls; the dev DB demo company
  "Demo — Wadi Al-Noor Contracting" is kept.
- Stage files by path; ask the owner before pushing or merging.
