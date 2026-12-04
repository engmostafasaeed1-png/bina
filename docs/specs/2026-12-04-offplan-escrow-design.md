# Off-plan escrow tracker for developers (Saudi Wafi first) — Design

Date: 2026-12-04 · Status: DRAFT, for the owner's approval · Builds on: PMO schedule import (P6), the import wizard, licensing, the developer-first work (`2026-11-30-developer-first-design.md`)

## 1. Intent and why

Saudi developers are the buyers. A developer that sells units off-plan in Saudi Arabia must do it under the Wafi programme (the Law of Selling and Leasing Off-Plan Real Estate Projects). In outline (⚠️ items are to be confirmed against the current Wafi regulations before go-live, see §8):

- each licensed project has its own **escrow account** at a bank, opened only after the Wafi committee licenses the project;
- buyers' payments, including reservation deposits (⚠️ capped at 5% of the unit price), go into that account;
- money is **released to the developer in stages**, against construction progress certified through engineering reports by a licensed consultant, with the committee's approval ⚠️.

No tool a developer uses ties these together. Sales sit in a CRM, the escrow account at the bank, progress in P6 and the consultant's reports in email. The result is draws that are late because evidence is missing, and sales that run ahead of construction without anyone seeing it until the bank or the committee does.

**Who uses it and for what (Claude's working assumption, accepted by the owner with "proceed"):** the developer's **project director** and **finance team**. They use it to get every escrow draw released on time, and to see early when collected money and site progress drift apart.

## 2. Goals, non-goals, anti-goals

**Goals**
1. An **Escrow** screen on each developer project that shows, in one place: units sold, money collected into escrow, money released, the escrow balance, construction progress, and the next draw.
2. **Draws** that the product prepares from the P6 schedule and tracks: the draw's stage, the progress the schedule shows, the progress the consultant certified, the requested amount, and the status (draft → submitted → approved → paid, or rejected).
3. A **draw pack** per draw, downloadable as one ZIP: a DOCX report with progress by building and stage from the latest P6 update, the consultant certificate, attached site evidence, and a progress report in Arabic and English. The report text can be written by AI when an AI provider is configured, and is a plain template otherwise.
4. **Warnings** that a director would act on:
   - **draw ready, not requested:** progress has reached the next stage's threshold and no draw is open;
   - **certificate missing:** a draw is submitted without a consultant certificate attached;
   - **draw waiting:** a submitted draw has had no decision for more than N days (default 30);
   - **sales ahead of progress:** the collected share of sold value exceeds construction progress by more than M points (default 20);
   - **balance mismatch:** the bank-statement balance differs from collected minus released by more than a tolerance (default 0.5% or SAR 10,000, whichever is larger).
5. **Data in by file, no live connection:** units and sales, buyer payments and escrow bank statements come in as Excel or CSV exports through the existing import wizard, with mapping profiles like the ERP ones. Each list can also be edited by hand.
6. The **developer demo company** gets one off-plan project with a full escrow story.

**Non-goals (now)**
- No live connection to a bank, to Wafi, or to a CRM (there is no open API we can use).
- No filing of anything with Wafi or the bank. The product prepares; a person submits.
- No buyer-facing features (buyer portal, receipts, statements to buyers).
- No other countries yet. The data model keeps a `regime` field (`sa_wafi` only) so Dubai/Abu Dhabi escrow can be added later without a migration of the tables.
- No sales or CRM features (pricing, reservations workflow, payment plans per buyer).

**Anti-goals (would make it a failure even if it works)**
- **Storing buyers' personal data.** No buyer names, national IDs, phone numbers or IBANs. Units and payments are kept at unit level with an optional opaque buyer reference from the developer's own system. Imports drop any other columns. (Saudi PDPL; it also keeps the product out of the CRM business.)
- **Claiming a draw is due when the rules say otherwise.** Thresholds and release shares come from the project's own escrow setup, entered from its Wafi licence. The product never invents release percentages.
- **The P6 figure replacing the consultant's.** Schedule progress is labelled "expected"; only the consultant's certified figure counts for a draw.

## 3. Constraints

- Developer projects only: the Escrow tab shows when the project's `contract_role` is `employer`. On `employer_agent` (supervision) projects it is not shown in this version (see §8 Q1). On `contractor` projects it is never shown.
- New licence module key **`offplan_escrow`** (how it relates to the `pmo` module: see §6) in `app/licensing/catalogue.py`. Older Bina versions ignore unknown keys already (plan 03), so new licences stay valid on older installs.
- Money in **SAR**, stored as `Numeric(20, 4)` like cost; dates shown as dual Gregorian/Hijri like the rest of the product.
- Arabic and English for every screen and the pack, RTL included.
- Tenant isolation by row-level security, like every other table; audit events for every change of status, amount or certificate.
- Works with no AI key: the pack's report falls back to a template. AI use goes through the existing any-LLM router and counts tokens like other jobs.
- The same roles as elsewhere: `viewer` reads; `contracts_manager` and `admin` (CAN_DECIDE) change setup, draws and certificates; imports by the same roles that may import PMO data today, under the licence rule in §6.

## 4. Approaches considered

- **A. Escrow tracker per project (chosen by the owner, 2026-12-04).** Sales, payments, balance, draws and warnings, with the draw pack. Data in by file import. The biggest of the three (about the size of the claims review), so it is built in two steps: the draw pack and draws first, then sales, balances and warnings.
- **B. Draw pack only.** Quick and useful, but shows no money side. It becomes step 1 of A.
- **C. Live bank and Wafi connection.** Rejected for now: no open API exists that we can use; it would depend on agreements we don't have.

## 5. Design

### 5.1 Escrow setup (per project)
One `escrow_accounts` row per project (a project has at most one in this version):
- `regime` (`sa_wafi`), Wafi licence number, licence date, bank name, account reference (last 4 digits only, shown masked), currency (`SAR`);
- the project's **total sellable value** (for the progress ratio), optional;
- **draw stages**, an ordered list: name (e.g. "Foundations", "Structure 50%"), the **certified progress threshold** (%) that makes the stage claimable, and what may be released by that stage ⚠️, typed in from the licence, as one of:
  - a **cumulative share**: the % of collected funds that may have been released in total once this stage is reached (e.g. 40% by "Structure 50%"). If the licence states each stage's own share, the setup form adds them up for the user and shows both; or
  - a **fixed amount** for this stage alone.
  (Claude's call, after the builder check: one stored meaning — cumulative — avoids a wrong subtraction later.)
- the **progress scope**: which P6 WBS nodes (buildings, phases) make up this escrow project, so progress is computed for those only. Default: the whole schedule.
- warning settings: N (draw waiting days), M (sales-ahead points), balance tolerance.

### 5.2 Progress
- **Expected progress** = the weighted % complete of the activities under the progress scope in the **latest P6 update**, weighted by baseline original duration (the same weights earned value uses; equal weights when they sum to zero). Shown per WBS node and in total, with the update's data date.
- **Certified progress** = the figure on the latest consultant certificate, entered with the certificate (date, %, issued by, file). It is the only figure used to decide whether a stage is reached.
- A certificate may name **one WBS node** (a building or tower) or none (the whole escrow project). A stage can likewise be set for the whole project (default) or for one node; a node stage is reached by a certificate for that node. (Claude's call: costs little now and avoids a data migration if consultants certify per tower.)
- When expected progress passes a stage threshold but no certificate says so, the screen says "the schedule shows stage X reached; a certificate is needed" (input to the warning in §5.5).

### 5.3 Units, payments and the bank statement (step 2)
- **Units:** unit reference, building/WBS node (optional), type, area (optional), price, status (`available`, `reserved`, `sold`, `cancelled`), sale date, optional opaque buyer reference.
- **Buyer payments:** unit reference, date, amount, kind (`reservation`, `instalment`, `refund`), optional reference. Refunds are negative.
- **Escrow statement lines:** date, description, amount in/out, running balance as the bank gives it. Released amounts are matched to draws by amount and date (suggested, confirmed by a person), like PMO links.
- Each comes in through the import wizard with a new record kind (`offplan_unit`, `offplan_payment`, `escrow_statement`) and one generic mapping profile per kind; columns not in the profile are dropped (anti-goal: no personal data). Re-importing the same file updates by unit reference / statement line identity, like the existing `key_or_period` identity modes.

### 5.4 Draws
- A draw belongs to one stage. Fields: stage, requested amount, expected progress at creation (frozen with the P6 update id), certificate(s), status, dates of each status, decision note, amount paid.
- Status flow: `draft` → `submitted` → `approved` | `rejected` → `paid` (only from approved). A rejected draw can be copied into a new draft. Every transition is audited with who and when.
- **Collected funds** for a draw: in step 1, typed in on the draw ("collected to date", with the date); in step 2, computed from imported payments, still overridable with a note.
- **Suggested amount** = for a cumulative-share stage, the share × collected funds, minus what earlier paid or approved draws released (never below zero); for a fixed-amount stage, the fixed amount. Editable; the screen shows both and how the suggestion was worked out.
- **Draw pack**: one ZIP holding a DOCX report (Arabic and English, using the existing DOCX rendering) plus the certificate and evidence files as they were uploaded. No PDF engine is added to the install image in this version (Claude's call: the backend renders DOCX only, and the first customer installs on its own OCI; a PDF can be added later). The DOCX has: cover with project, licence number and stage; progress table by WBS node from the frozen P6 update; certificate details and the certificate file; attached evidence (photos and documents the user picks from project documents); the progress report text; an annex with the escrow figures at the draw date (step 2 only).

### 5.5 Warnings
Computed on read (no stored state), shown on the Escrow summary strip and in the project's Deadlines/alerts area where other alerts appear. The five warnings in §2 goal 4, each with a link to the place to fix it. "Draw waiting" uses the existing deadline-clock display (days waiting against N) but is not a contract clock.

### 5.6 Screens
- Project → **Escrow** tool (new tab in the project's tools, shown per §3), with tabs **Overview**, **Draws**, **Units & payments** (step 2), **Bank statement** (step 2), **Setup**.
- **Overview:** summary strip (escrow balance, collected, released, sold value, expected and certified progress, next stage and its threshold), the warnings, and a chart of **collected % vs certified progress % over time** (monthly).
- **Draws:** list with filters in the address, like other lists; draw detail with the timeline, the certificate, the pack download.
- **Portfolio:** one column per developer project: next draw status and the worst open warning.
- Launchpad: a developer-only "Escrow" function, like the claims function.

### 5.7 Demo
Escrow is added to the existing demo developer project **"Al-Rimal Residences — Phase 1" (AR-P1)** in the kept demo company, which already has six P6 updates (Claude's call: no new company or schedule series to build). It gets a fictional Wafi licence number, 5 draw stages whose thresholds fit AR-P1's existing progress curve, ~120 units, 14 months of payments and statements. The story: draw 2 paid, draw 3 **ready but not requested**, and sales about 20+ points ahead of certified progress — both warnings visible on first open.

### 5.8 Delivery in two steps
1. **Step 1 — setup, progress, draws and the pack** (goals 2–3, warnings "draw ready", "certificate missing", "draw waiting"). Usable on its own: a developer can prepare and track draws.
2. **Step 2 — units, payments, bank statement**, the money side of the overview, the "sales ahead" and "balance mismatch" warnings, the portfolio column, and the demo's money story.

## 6. Owner decisions so far
- Build option A, the escrow tracker (2026-12-04).
- **Escrow is sold alone** (2026-12-04): `offplan_escrow` does not require the `pmo` licence.
  - The P6 schedule import (and the schedule data it writes) is allowed when the tenant holds **either** `pmo` or `offplan_escrow`. With escrow alone, the user can import P6 updates and see them used for escrow progress; the other PMO screens (cost, earned value, mail, links) stay locked.
  - A project with **no P6 schedule** can still use escrow: expected progress is then typed in by hand per stage or node (with a date), and the screen says it is a manual figure. Certified progress works the same either way.
  - Imports of units, payments and statements need only `offplan_escrow`.
- Saudi Arabia (Wafi) first; price escalation (option 2) is designed after this.

## 7. Left to the builder
- Table and endpoint names, migration numbering, test names.
- Exact copy in both languages, chart choices and layout within §5.6.
- How evidence files are picked (reuse the project documents picker).
- The AI prompt for the progress report, with its prompt version and the accuracy-check rule that applies to other prompts.

## 8. Open points (to confirm before go-live)
- ⚠️ The current Wafi release rules: who issues the progress certificate (licensed consultant or developer), the release shares by stage, and the 5% reservation cap. The design takes these as project setup, so the product does not depend on the answer, but the demo and the copy must not state them as law.
- Q1: should a supervision company (employer_agent) that acts as the Wafi consultant see the Escrow tab, read-only, to issue certificates? Not in this version unless the owner says so.
