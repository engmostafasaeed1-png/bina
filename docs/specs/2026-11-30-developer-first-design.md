# Developer-first: claim review, developer demo, developer defaults — Design

Date: 2026-11-30 · Status: DRAFT, for the owner's approval · Builds on: `2026-11-25-developer-fit-addendum.md` (approved)

## 1. Intent and why

Saudi developer companies are the buyers (owner, 2026-11-30). The owner looked through the portal and could not find "real added value" yet. Three reasons:

- What a visitor sees is reporting: imports, cards, filters and charts. Power BI already gives developers that.
- The parts no other tool has (contract reading, notice clocks, late-notice evidence) are hidden. On this laptop there is no AI key, and the developer side is never shown as a story.
- The dev data is test noise: 116 "Speed check" and "Redirect …" projects.

The goal is one use that a developer's commercial or contracts director would pay for, shown end to end on a believable project: **reviewing a contractor's claim**. A contractor claims time or money. The developer and its Engineer must reply in time and on evidence: was the notice late, is the delay on the critical path, what does the contract say, and what do we answer, by when?

## 2. Goals, non-goals, anti-goals

**Goals**
1. A **Claims** screen per developer project. It lists each contractor claim with:
   - when it was notified against its limit;
   - our response clock;
   - the claimed days;
   - the status.
2. A **claim review** page, one claim at a time, showing:
   - **Notice timing:** awareness date, notice date, the contract limit, and days late or in time. The figures come from `late_by_days` (it exists).
   - **Our clocks:** the Engineer's and employer's response periods for this claim, counting down. These are the existing follow-on clocks, for example 20.2.2 / 3.7.3 (2017) or 20.1 (1999).
   - **Schedule evidence:** for each activity the claim names, its total float and critical/driving flags in the P6 update before the event and in the latest update, so a reviewer sees whether the delay sits on the critical path.
   - **Contract basis:** the clauses quoted, from the register's citations.
   - **Draft response:** an employer/Engineer letter drafted with the existing drafting, on our running response clock, in Arabic and English, for a person to edit and approve.
3. A **developer demo company** with a realistic Riyadh development and a full story: a FIDIC contract, 6 P6 updates, cost, letters, one late claim and one claim in time.
4. **Developer defaults and wording:**
   - a new project is "developer" unless chosen otherwise;
   - the Home roles are a developer's roles;
   - labels speak the developer's language.

**Non-goals (this round)**
- A full windows or time-impact delay analysis. We show float and critical flags per update, which is evidence, not a determination.
- Valuing the money of a claim (quantum).
- Payment-application checks, reading contractor reports, escrow (Wafi) reporting. These are candidates for the next round.
- Removing the contractor side. It stays, and works as today.

**Anti-goals: what would make this a failure even if it works**
- The product says a claim **is** time-barred, rejected or valid. It never decides. It shows dates, float and clauses, and a person decides. This follows the existing prompt rule in `notices/prompts.py` `_role_rules`.
- A demo whose figures don't add up. Dates, days late and float must agree on every screen.
- English only. Arabic and Hijri dates are required on every new screen and letter.

## 3. Constraints

- Saudi customers:
  - Arabic first;
  - Hijri beside Gregorian;
  - the contract forms supported today are FIDIC 1999, FIDIC 2017 and Saudi public works (`notices/checklists/*.yaml`).
- AI runs only through the existing gateway:
  - the demo tenant uses the scripted backend, at no cost;
  - a real Claude run needs the owner's key and the owner's OK before any paid call.
- The existing demo company ("Demo — Wadi Al-Noor Contracting") is kept, as the owner decided earlier.
- No new third-party libraries. Tests must cover the new backend and frontend code. Existing e2e speed budgets stay.

## 4. Approaches considered

**A. A thin `claims` record on top of the existing clocks (recommended).** A claim row points at the contractor's notice:
- the confirmed `other_side_notice` event and its received clock;
- the claimed EOT days and the claimed activity codes;
- a status: open → under review → responded → closed.

Timing, response periods and drafting all reuse the clocks, `late_by_days`, follow-on clocks and drafting that exist. The AI's letter reading also proposes the claimed days and activity codes, and a person confirms them.

**B. Derive claims from the clock chain, with no new table.** This is less schema, but there is nowhere to keep the claimed days, the activities or the review status, so the schedule-evidence part cannot work. Rejected.

**C. A full claims module** with particulars, quantum, a determination workflow and dispute stages. This is too big for one round, and it would duplicate the clocks. It is a later step, on top of A.

## 5. Design (approach A)

### 5.1 Data
New table `claims` (tenant-scoped, under the same row-level security as other notices tables):
- `id`, `project_id`, `contract_id`;
- `notice_event_id` → the confirmed other-side notice event (unique);
- `received_clock_id`;
- `title`;
- `claimed_days` (int, null);
- `claimed_amount` and `currency` (null; stored only, not analysed);
- `activity_codes` (text array);
- `status` ∈ {open, under_review, responded, closed};
- `created_by`, `created_at`, `updated_at`.

A claim is created when a person confirms an `other_side_notice` event on an employer or employer_agent project. The claimed days and activities come from the event's reading (5.3) and can be edited. Each change is audited like other notices changes.

### 5.2 API (backend/app/notices)
- `GET /projects/{id}/claims`: the list, with days late, our next clock due, claimed days and status.
- `GET /claims/{id}`: the review. It returns:
  - timing (awareness, received on, limit, `late_by_days`);
  - our clocks (the follow-ons of the received clock);
  - citations (from the duty);
  - schedule evidence (5.4);
  - the drafts of our running response clock.
- `PATCH /claims/{id}`: claimed days, activity codes and status, for `contracts_manager`/`admin` only.
- Drafting reuses the existing draft route on our running follow-on clock. The claim page links to it. There are no new drafting rules.

### 5.3 AI reading
`letter_instructions` (employer roles) also asks, for an other-side claim, for:
- the claimed extension in days, if stated;
- the activity IDs or names the letter blames, if stated;
- each with a citation to the letter page.

Missing values stay null; the AI never guesses. The scripted demo backend returns these values from `DemoTruth`.

### 5.4 Schedule evidence
For each claimed activity code, look it up in two updates:
- the latest P6 update with a data date on or before the event (awareness) date;
- the latest update of all.

Show:
- total float (days);
- the critical and driving flags;
- whether the activity is still open.

An activity not found in an update says so. This reads `schedule_activities` only; no new analysis.

### 5.5 Screens (frontend)
- **Contract module → "Claims"** tab per project, shown only on employer and employer_agent projects:
  - a table with sorting and saved views like the other lists;
  - a summary strip: open, notified late, responses due in 7 days, claimed days in total;
  - charts in the new chart panel: claims by status, days late by claim, responses due in the next 8 weeks.
- **Claim review page `/projects/{id}/claims/{claimId}`** with five panels in order:
  1. Timing: a timeline showing awareness → limit → received, with days late in a pill, never "time-barred".
  2. Our clocks.
  3. Schedule evidence.
  4. Contract basis.
  5. Response: open or start the draft.

  A line under the timing says: "Dates and float are evidence. The decision is yours and your Engineer's."
- **Launchpad:** the Contract module gains a "Claims to review" function.

### 5.6 Developer defaults and wording
- `ProjectIn.contract_role` defaults to `employer`. The DB server default stays `contractor`, so existing rows don't change. The New project form gets a role choice, with Developer selected.
- New `JOB_ROLES`:
  - developmentDirector: portfolio, cost, contract, projects;
  - projectDirector: portfolio, schedule, contract, changeRecords;
  - contractsClaims: contract, correspondence, documents, changeRecords;
  - costManager: cost, changeRecords, integrations;
  - planningManager: schedule, integrations, projects;
  - documentController and admin, as today.

  The stored role keys are migrated: an unknown saved key falls back to "all modules".
- Wording follows the project's role where it differs; cost already does. The product's own lines ("Notices to send" and similar) get developer phrasing on employer projects. The full list is left to the builder, in both languages.

### 5.7 Developer demo company
- A new demo tenant, **"Demo — Al-Rimal Development"** (a fictional Riyadh developer), seeded by the same `python -m app.demo seed` flow. Its licence and seats are like the existing demo's.
- One project, **"Al-Rimal Residences — Phase 1"**:
  - role employer;
  - main contractor "Najd Build Co.";
  - FIDIC 2017 with Saudi amendments;
  - 6 P6 updates with a planted delay on the critical path, plus cost, Aconex and Unifier, through the existing synth.
- Two contractor claims:
  - **NBC-0112:** a 28-day limit, notified 9 days late; claims 45 days on two activities, one critical and one with 30 days of float.
  - **NBC-0127:** in time; claims 12 days on a critical activity; the Engineer's response is due in 11 days of the demo's "today".
- Users come from `python -m app.platform demo-users` as today. The scripted backend answers for this tenant. The existing contractor demo tenant stays.

## 6. Claude's calls (owner to check)
- The new table is the thin `claims` record (approach A). A full claims module comes later.
- The schedule evidence is float and flags per update, not a delay analysis. It is labelled as evidence.
- The default role for new projects becomes developer. Existing projects keep their role.
- The developer demo is a **second** demo company. The contractor demo stays, as decided.
- Developer Home roles are as listed in 5.6.
- The demo names (Al-Rimal Development, Najd Build Co.) are fictional and can be changed.

## 7. Owner hand-offs
- A Claude API key, and an OK for a small paid run on the demo letters, to show real (not scripted) reading. The cost will be quoted first.
- A native Arabic review of the new screens and of the employer response letter.
- If possible, one real developer's anonymised claim letter and P6 export, to check the reading.

## 8. Left to the builder
- Exact copy in both languages, panel layout and chart choices within 5.5.
- Migration numbering, endpoint names and test names.
- How the summary strip's figures filter the list (following the existing pattern).
