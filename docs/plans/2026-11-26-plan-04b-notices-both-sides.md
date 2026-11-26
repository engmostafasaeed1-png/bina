# Plan 04b — Notices & Claims on both sides of the contract

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make Notices & Claims serve a project whose `contract_role` is `employer` (the developer) or `employer_agent` (a PMC or the Engineer acting for the developer), as well as `contractor`. It should track our own duties, watch the other side's time-barred notices, and say when one arrived late.

**Architecture:** Each duty gets `owed_by` (`us` | `other_side`), decided at extraction from the project's role. Our duties keep today's flow: clocks, reminders, drafts, mark sent. The other side's duties get *watching* clocks: no reminders and no drafts. When their notice arrives, the clock records `received_on` and shows how many days early or late it came. The three prompts (register, letter reading, drafting) are built for the role. Nothing changes for contractor projects except new fields defaulting to today's behaviour.

**Tech Stack:** FastAPI, async SQLAlchemy, Alembic, Postgres RLS, the AI gateway (Claude), Next.js and next-intl, Vitest, Playwright. Backend commands run in Docker through the runner, as in Plan 04.

**Spec:** `docs/specs/2026-11-25-developer-fit-addendum.md` §4.2 (approved 2026-11-25). Parent specs: `docs/specs/2026-11-22-ai-construction-platform-design.md` (Notices & Claims) and `docs/specs/2026-11-24-pmo-agent-design.md`.

## Global Constraints

- Roles: `projects.contract_role` in (`contractor`, `employer`, `employer_agent`), default `contractor` (Plan 04 Task 8a). Notices code reads it through `Contract.project_id → Project`.
- Who "we" are:
  - `contractor` → the Contractor.
  - `employer` → the Employer **and** the Engineer/Employer's Representative, because the developer manages its Engineer's periods.
  - `employer_agent` → the Engineer/Employer's Representative **and** the Employer it acts for.
- A duty owed by "either party", such as a Notice of Claim, is `us` for every role. Its time bar binds us when we claim, and it binds the other side's claims to us, which are tracked as separate `other_side` duties when the contract names them.
- **People decide.** Manara never states that a notice or claim is time-barred or invalid. It shows the dates, the clause and the day count, and says "Check this with your contracts team".
  - EN: "Received {days} days after the period ended."
  - AR: "وصل بعد انتهاء المدة بـ {days} يوم" (plural forms keep the number).
  - It never says "time-barred", "invalid" or "باطل" / "سقط الحق".
- Product name in new user-facing text: **Manara** / **منارة**. The code base is renamed later, so keep `Bina` in identifiers and in existing strings this plan does not touch.
- Migrations start at `0029` (`down_revision "0028"`). One migration, `0029_notices_sides.py`.
- No new duty kinds. `notice_to_send`, `claim` and `reply_to_received` keep their meaning *from the owing party's view*; `owed_by` says whose it is.
- Every API body change is additive. Contractor projects get `owed_by = "us"` everywhere and behave as today. Every existing notices test passes unchanged, except the fixture edits listed in Task 3.
- Every new user-visible string is in EN and AR. Arabic statuses are nouns, the list separator is "،", and every plural form keeps its number.
- Commits end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Never stage line-ending-only files.

## Review Focus

1. **The project's role changes after a register exists.** Duties keep the `owed_by` they were extracted with. The register shows "Read for: {role}" and, if that differs from the project's role now, a notice offering to read the register again. Nothing is rewritten silently. *(Task 3 test `test_role_change_keeps_duties_and_flags_register`.)*
2. **Their notice arrives before any start date is known.** A watching clock with no start (no trigger confirmed) shows "No start date: lateness cannot be worked out". It never shows "in time". *(Task 5 test `test_received_without_start_is_unknown_not_in_time`.)*
3. **Their period counts in Hijri months or working days.** Lateness uses the same `compute_due` as our clocks, with the tenant work calendar. *(Task 5 test `test_lateness_hijri_months_and_working_days`.)*
4. **A letter from the other side is a notice to us and also starts one of our periods** (e.g. their Notice of Claim starts our 20.2.2 14-day period). Two events are proposed, and confirming one does not dismiss the other. *(Task 4 test `test_their_claim_notice_proposes_watch_and_our_reply`.)*
5. **Wording:** no response, draft or screen says the other side's claim is barred or invalid. *(Task 6 and 8 tests assert the forbidden words are absent: EN `time-barred`, `invalid`; AR `سقط`, `باطل`.)*

---

## File structure

| File | Responsibility |
|---|---|
| `backend/alembic/versions/0029_notices_sides.py` | New columns and checks |
| `backend/app/notices/sides.py` (new) | Role → "us" parties, `owed_by` from a party label, the role phrase for prompts |
| `backend/app/notices/models.py` | New columns |
| `backend/app/notices/checklists/*.yaml`, `checklists.py` | `owed_by_party` per item; employer-side items |
| `backend/app/notices/prompts.py`, `register.py` | Role-aware register extraction |
| `backend/app/notices/prompts.py`, `letters.py` | Role-aware letter reading; event kind `other_side_notice` |
| `backend/app/notices/clocks.py`, `router.py`, `reminders.py` | Watching clocks, received, lateness |
| `backend/app/notices/prompts.py`, `drafting.py` | Role-aware drafting; refuse other-side clocks |
| `backend/evals/notices/*` | Employer case, `owed_by` scoring, late-notice letters |
| `frontend/lib/notices-api.ts`, `frontend/components/notices/*`, `frontend/messages/{en,ar}.json` | Screens |
| `frontend/e2e/notices.spec.ts` | Developer flow |

---

### Task 1: Sides, schema and views

**Files:**
- Create: `backend/app/notices/sides.py`, `backend/alembic/versions/0029_notices_sides.py`
- Modify: `backend/app/notices/models.py`, `backend/app/notices/router.py` (views only)
- Test: `backend/tests/notices/test_sides.py`, `backend/tests/notices/test_sides_schema.py`

**Interfaces:**
- Produces:
  - `OwedBy = Literal["us", "other_side"]`.
  - `PartyLabel = Literal["contractor", "employer", "engineer", "either"]`.
  - `our_parties(role: ContractRole) -> frozenset[PartyLabel]`. It returns `contractor` → {contractor, either}; `employer` and `employer_agent` → {employer, engineer, either}.
  - `owed_by_for(role: ContractRole, party: PartyLabel | None) -> OwedBy`. `None` → `"us"`.
  - `async def role_for_contract(session, contract_id: UUID) -> ContractRole`.
  - `async def role_for_project(session, project_id: UUID) -> ContractRole`.
  - `ROLE_PHRASE: dict[ContractRole, str]` = {contractor: "the main contractor", employer: "the employer (the developer) and its Engineer", employer_agent: "the Engineer / employer's representative acting for the employer"}.
- Migration 0029:
  - `notice_duties.owed_by text not null default 'us' check in ('us','other_side')`.
  - `notice_duties.owing_party text null check in ('contractor','employer','engineer','either')`.
  - `registers.read_for_role text not null default 'contractor' check in ('contractor','employer','employer_agent')`.
  - `clocks.owed_by text not null default 'us'`, with the same check.
  - `clocks.received_on date null`.
  - `clocks.received_letter_id uuid null`: a composite FK `(tenant_id, received_letter_id)` → letters, matching how clocks reference other rows.
  - Clock status check extended with `'received'`.
  - `possible_events.kind` check extended with `'other_side_notice'`.
  - The runtime role gets column update grants for `clocks.received_on`, `received_letter_id` and `status`, following the existing grants.
  - The downgrade restores the old checks. It refuses if rows use the new values.
- Views (additive):
  - `DutyView.owed_by` and `owing_party`.
  - `RegisterView.read_for_role` and `project_role` (the current one).
  - `DeadlineView.owed_by`, `received_on` and `late_by_days: int | None` (filled in Task 5).

- [ ] **Step 1: Write failing tests.**
  - `test_our_parties_per_role`: one assert per role, with the exact sets above.
  - `test_owed_by_for_either_is_us_for_every_role`.
  - `test_owed_by_for_none_is_us`.
  - `test_role_for_contract_reads_project` (an employer project → "employer").
  - `test_migration_defaults_keep_contractor_behaviour`: an existing duty or clock reads `owed_by == "us"`, and the register reads `read_for_role == "contractor"`.
  - `test_checks_reject_unknown_values`: `owed_by='them'` fails, and clock status `'received'` is accepted.
  - `test_rls_on_new_columns_unchanged`: another tenant cannot read.
  - `test_views_expose_new_fields`.
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run; expect PASS. Then run the full notices tests (`tests/notices`) unchanged.**
- [ ] **Step 5: Commit** `feat(notices): sides of the contract, owed_by and watching-clock columns`

### Task 2: Checklists for both sides

**Files:**
- Modify: `backend/app/notices/checklists/{fidic_2017,fidic_1999,saudi_public_works}.yaml`, `backend/app/notices/checklists.py`
- Test: `backend/tests/notices/test_checklists.py`

**Interfaces:**
- Every item gains `owed_by_party: contractor|employer|engineer|either`. `checklists.py` validates it, and it is required.
- `checklist_items(form, role) -> list[Item]`. Each item gets `owed_by` from `owed_by_for(role, owed_by_party)`. The existing call sites pass the contract's role.
- Classify the existing items by the owing party their clause names. For example, f17 `20.2.1` → `either`, and `20.2.2` → `engineer`. Do not change an item's clause, period or kind.
- Add these employer-side items. Write them in Manara's own words with no form text, and keep `verified: false` for QS sign-off:
  - FIDIC 2017:
    - `14.6` Engineer issues the Interim Payment Certificate: `reply_to_received`, `28 calendar_days` after receiving the Statement, `engineer`.
    - `14.7` Employer pays the interim amount: `notice_to_send` *(the duty is to act)*, `56 calendar_days` after the Engineer receives the Statement, `employer`.
    - `3.7.3` Engineer's determination: `reply_to_received`, `42 calendar_days`, `engineer`. Its `note` explains when the 42 days start.
  - FIDIC 1999:
    - `14.6`: 28 days, `engineer`.
    - `14.7(b)`: 56 days, `employer`.
    - `20.1` Engineer's response to a fully detailed claim: `reply_to_received`, `42 calendar_days`, `engineer`.
  - Saudi public works: add no new items. In the item notes and in the report, list the employer-side duties the owner's QS should add (the owner hand-off).

- [ ] **Step 1: Write failing tests.**
  - `test_every_item_has_owed_by_party`, on all three files.
  - `test_items_for_employer_role`: `20.2.1` → us, `14.7` → us, and a contractor-only item → other_side.
  - `test_items_for_contractor_role_unchanged`: same keys, and `owed_by` is us exactly where the party is contractor or either.
  - `test_new_items_present_with_periods`, with the exact values above.
- [ ] **Step 2: Run; expect FAIL.** **Step 3: Implement.** **Step 4: Run; expect PASS.**
- [ ] **Step 5: Commit** `feat(notices): checklist items say who owes them; employer-side payment and determination duties`

### Task 3: Register extraction for the project's role

**Files:**
- Modify: `backend/app/notices/prompts.py`, `backend/app/notices/register.py`, `backend/tests/notices/conftest.py` (fixtures only)
- Test: `backend/tests/notices/test_register_sides.py`

**Interfaces:**
- Consumes: Task 1 (`role_for_contract`, `ROLE_PHRASE`, `owed_by_for`) and Task 2 (`checklist_items(form, role)`).
- `register_instructions(role: ContractRole) -> str`:
  - Line 1 becomes "You are a construction contracts analyst working for {ROLE_PHRASE[role]}."
  - "costs the contractor money" becomes "costs your side money or a defence".
  - Kinds are described from the owing party's view: "a notice the owing party must give", and so on.
  - Add the record key `owing_party` (one of contractor/employer/engineer/either) to `REGISTER_KEY_ORDER`, after `to_party`. Ask for duties owed by **both** sides.
- `map_result`:
  - It stores `owing_party`. It sets `owed_by = owed_by_for(role, owing_party)`. An unknown value becomes `None` and a warning; the duty is then `us`, with `invalid_count` unchanged.
  - `TIME_BAR_KINDS` applies to `us` duties only. Its comment becomes "duties whose lateness can bar our side".
- The register row stores `read_for_role = role`. `RegisterView.project_role` is the project's role now.
- Fixture edits: the conftest records gain `"owing_party": "contractor"`. `test_register.py:127-129` is otherwise unchanged.

- [ ] **Step 1: Write failing tests.**
  - `test_prompt_names_our_side_per_role`: each role's phrase is present, and "working for a main contractor" is absent for employer.
  - `test_owed_by_set_from_owing_party_per_role`: the same records give contractor → (us, other_side) and employer → (other_side, us).
  - `test_unknown_owing_party_defaults_to_us_with_warning`.
  - `test_time_bar_note_only_on_our_duties`.
  - `test_role_change_keeps_duties_and_flags_register`: extract as contractor, set the project to employer, then GET register. The duties are unchanged, `read_for_role == "contractor"` and `project_role == "employer"`.
  - `test_checklist_gaps_use_role`.
- [ ] **Step 2: Run; expect FAIL.** **Step 3: Implement.** **Step 4: Run; expect PASS. Then run the full `tests/notices`.**
- [ ] **Step 5: Commit** `feat(notices): register extraction reads the contract from our side`

### Task 4: Letter reading for the project's role

**Files:**
- Modify: `backend/app/notices/prompts.py`, `backend/app/notices/letters.py`
- Test: `backend/tests/notices/test_letters_sides.py`

**Interfaces:**
- `letter_instructions(role)` describes three kinds:
  - `trigger`: an event that may start one of **our** notice or claim periods, **or one of the other side's**.
  - `received_notice`: a notice or submission given **to us** that we may need to reply to.
  - `other_side_notice`: the letter **is** the other side giving a notice or claim of their own.

  The duties are sent with their `owed_by` ("ours" / "theirs").
- Matching (`_DUTY_KINDS_FOR_EVENT`, now keyed by event kind and `owed_by`):
  - `trigger` → `notice_to_send` / `claim`, either side. A trigger on a theirs-duty starts a *watching* clock in Task 5.
  - `received_notice` → `reply_to_received`, ours.
  - `other_side_notice` → `notice_to_send` / `claim`, theirs.
- One letter can yield several events. A Notice of Claim from the Contractor to an employer project yields `other_side_notice` (their 20.2.1) **and** `received_notice` (our 20.2.2 reply period).
- A manual event's kind for a theirs-duty is `other_side_notice` when the person marks it as "their notice", otherwise `trigger`. Add the field `as_their_notice: bool = False` to the manual event body.

- [ ] **Step 1: Write failing tests.**
  - `test_letter_prompt_per_role`.
  - `test_their_claim_notice_proposes_watch_and_our_reply`: two events, and confirming one leaves the other proposed.
  - `test_other_side_notice_only_matches_theirs_duties`.
  - `test_contractor_project_letters_unchanged`: the existing letter fixtures give the same events.
  - `test_manual_their_notice`.
- [ ] **Step 2: Run; expect FAIL.** **Step 3: Implement.** **Step 4: Run; expect PASS.**
- [ ] **Step 5: Commit** `feat(notices): letters read from our side; the other side's notices are events too`

### Task 5: Watching clocks and lateness

**Files:**
- Modify: `backend/app/notices/clocks.py`, `backend/app/notices/router.py`, `backend/app/notices/reminders.py`
- Test: `backend/tests/notices/test_watching_clocks.py`, `backend/tests/notices/test_watching_api.py`

**Interfaces:**
- `confirm_event` on a theirs-duty creates a clock with `owed_by='other_side'`, status `running`, and the start and due computed as today. Reminders skip `other_side` clocks, and so does the reminder email query.
- Confirming an `other_side_notice` event matched to a running watching clock of the same duty:
  - sets `received_on` to the event date, `received_letter_id`, and status `received`;
  - proposes the duty's follow-ons (e.g. our 20.2.2) through the existing follow-on mechanism, counted from `received_on`;
  - with no running clock, creates one with start null, status `received`, and `received_on`.
- `POST /clocks/{id}/received` takes `{received_on: date, letter_id?: UUID}` (CAN_DECIDE). It applies to `other_side` clocks only, otherwise 409 `not_their_notice`. It is audited as `notice.clock.received`.
- `mark_sent`, `signed-copy` and `drafts` on an `other_side` clock return 409 `not_our_notice`.
- `late_by_days(clock) -> int | None`. It is `received_on - due_on` in calendar days. It is None when `start` or `received_on` is missing. Negative means early.
- `DeadlineView`: `GET /deadlines` returns both sides with `owed_by`; the filter `?side=us|other_side` defaults to both.
- New codes `not_our_notice` and `not_their_notice`, with English sentences in `reasons.py`.

- [ ] **Step 1: Write failing tests.**
  - `test_trigger_on_theirs_duty_starts_watching_clock_without_reminders`.
  - `test_their_notice_received_late`: start 1 Mar, a 28-day period and received 5 Apr give `late_by_days == 7`.
  - `test_their_notice_received_in_time`: a negative value, and status received.
  - `test_received_without_start_is_unknown_not_in_time`: `late_by_days is None`.
  - `test_lateness_hijri_months_and_working_days`.
  - `test_received_proposes_our_follow_on`.
  - `test_our_actions_refused_on_watching_clock_409`.
  - `test_received_route_roles_and_audit`.
  - `test_deadlines_side_filter`.
  - `test_contractor_project_reminders_unchanged`.
- [ ] **Step 2: Run; expect FAIL.** **Step 3: Implement.** **Step 4: Run; expect PASS. Then run the full `tests/notices`.**
- [ ] **Step 5: Commit** `feat(notices): watch the other side's periods and record when their notice came`

### Task 6: Drafting for the project's role

**Files:**
- Modify: `backend/app/notices/prompts.py`, `backend/app/notices/drafting.py`
- Test: `backend/tests/notices/test_drafting_sides.py`

**Interfaces:**
- `draft_instructions(role)`:
  - "You are a construction contracts manager working for {ROLE_PHRASE[role]}. Draft {our side}'s letter…"
  - "Reserve the contractor's rights" becomes "Reserve your side's rights".
  - For `employer` and `employer_agent`, add: "When the letter answers the other side's notice or claim, state the dates and the clause only; never say their notice or claim is time-barred or invalid."
- Drafting an `other_side` clock returns 409 `not_our_notice` (from Task 5).
- The addressee guidance follows the role. A developer writes to the Contractor. An employer_agent writes as the Engineer to the Contractor, or to the Employer when the duty's `to_party` says so.

- [ ] **Step 1: Write failing tests.**
  - `test_draft_prompt_per_role`.
  - `test_draft_refused_for_watching_clock`.
  - `test_employer_draft_prompt_forbids_time_bar_verdict`.
  - `test_contractor_draft_unchanged`: the prompt has the same text as before, apart from "your side's rights".
- [ ] **Step 2: Run; expect FAIL.** **Step 3: Implement.** **Step 4: Run; expect PASS.**
- [ ] **Step 5: Commit** `feat(notices): drafts written for our side of the contract`

### Task 7: Evals for both sides

**Files:**
- Modify: `backend/evals/notices/{run.py,scoring.py,README.md}`
- Create: `backend/evals/notices/cases/synthetic_contract_fidic2017_employer.yaml`, `backend/evals/notices/cases/letters_employer.yaml`
- Test: `backend/tests/evals/test_notices_eval_sides.py`

**Interfaces:**
- Cases gain `contract_role` (default `contractor`). Expected duties gain `owed_by` (default `us`). Duties match on (clause_ref, kind, owed_by). Expected events may use `other_side_notice`.
- The employer case uses the same FIDIC 2017 synthetic contract, read for `employer`. Its expected duties include:
  - 20.2.1 for both sides;
  - 20.2.2 and 14.6 as `us` (engineer);
  - 14.7 as `us`;
  - the Contractor's 8.3 programme as `other_side`.
- The letters case has:
  - one Contractor Notice of Claim 9 days after the period ended. It expects `other_side_notice` and `received_notice`.
  - one in time.
- `--backend fake` replays as today.

- [ ] **Step 1: Write failing tests.**
  - `test_scoring_counts_owed_by`: a right kind with the wrong side is a miss.
  - `test_employer_case_runs_fake_full_score`.
  - `test_contractor_cases_unchanged_scores`.
- [ ] **Step 2: Run; expect FAIL.** **Step 3: Implement.** **Step 4: Run; expect PASS. Then run `python -m evals.notices.run --backend fake`.**
- [ ] **Step 5: Commit** `test(evals): notices cases read from the employer side`

### Task 8: Screens

**Files:**
- Modify:
  - `frontend/lib/notices-api.ts` (`ProjectView.contract_role`, the new view fields, `markReceived`);
  - `frontend/components/notices/{RegisterTable,DeadlineList,ClockTabs,ClockActions,EventReview,ManualEvent,DraftEditor}.tsx`;
  - the clock page;
  - `frontend/messages/{en,ar}.json`.
- Test: `frontend/tests/notices-sides.test.tsx`

**Interfaces and copy:**
- Register:
  - an "Owed by" column showing "Us" / "Other side" (AR "علينا" / "على الطرف الآخر");
  - the header "Read for: {role}", using the existing PMO role labels;
  - a notice when `read_for_role != project_role`: "This register was read for {old}. The project is now set as {new}. Read the contract again to update it." It has a button that starts a register read (CAN_DECIDE).
- Deadlines: two sections, "Our deadlines" and "Watching the other side". For a contractor project with no theirs-clocks, the second section is hidden.
- Watching clock page:
  - no Mark sent, Draft or Signed copy;
  - a "Record their notice" action (CAN_DECIDE): a date and an optional letter;
  - after a notice is received, one of these lines:
    - "Received {n} days after the period ended."
    - "Received {n} days before the period ended."
    - "Received on the last day."
    - "No start date: lateness cannot be worked out."
  - with each of them, "Check this with your contracts team." (AR "راجِع ذلك مع فريق العقود.").
- Events: `other_side_notice` is labelled "Their notice" / "إشعار من الطرف الآخر". "Reply needed" shows only for `received_notice`.
- The manual event has the checkbox "This letter is their notice" (`as_their_notice`).
- Codes `not_our_notice` and `not_their_notice` in EN and AR. The drift test from Plan 04 covers them if they are in `pmo-codes.json`; otherwise add them to the notices reason text.
- No new string contains `time-barred`, `invalid`, `سقط` or `باطل`.

- [ ] **Step 1: Write failing tests.**
  - `register shows owed by and read-for role`.
  - `stale role notice and re-read button gated`.
  - `deadlines split by side, theirs hidden when empty`.
  - `watching clock has no send or draft actions`.
  - `record their notice posts date and shows late text en and ar`.
  - `unknown lateness text`.
  - `their notice label`.
  - `forbidden verdict words absent from new strings`, which scans the new en/ar keys.
- [ ] **Step 2: Run; expect FAIL.** **Step 3: Implement.** **Step 4: Run `pnpm test`, typecheck and lint; expect PASS.**
- [ ] **Step 5: Commit** `feat(web): notices on both sides — owed by, watching the other side, their notices`

### Task 9: End to end — a developer's notices

**Files:**
- Modify: `frontend/e2e/notices.spec.ts` (or a new `notices-employer.spec.ts`) and its fixtures, using the fake AI backend's scripted records for the employer case.

- [ ] **Step 1: Write the spec.**
  - `ali` creates a project with contract role "Developer (employer)" and uploads the synthetic FIDIC 2017 contract.
  - The register shows "Read for: Developer (employer)", with 20.2.1 as Us and the Contractor's 8.3 as Other side.
  - `pat` uploads a Contractor Notice of Claim letter. Two events are proposed. `ali` confirms both.
  - "Watching the other side" shows the clock. `ali` records their notice 9 days late, and the clock shows "Received 9 days after the period ended. Check this with your contracts team."
  - Our 20.2.2 reply clock appears in "Our deadlines", and a draft can be generated for it. The watching clock has no Draft button.
  - Arabic screenshot of the watching clock.
  - The existing contractor notices spec passes unchanged.
- [ ] **Step 2: Run** `pnpm exec playwright test e2e/notices*.spec.ts`; expect PASS.
- [ ] **Step 3: Run the whole suite**:
  - backend `-m "not live and not slow"`;
  - ruff and mypy;
  - `pnpm test`, typecheck and lint;
  - all Playwright specs;
  - `evals.notices.run --backend fake`.
- [ ] **Step 4: Commit** `test(e2e): a developer's notices and the other side's late notice`

---

## Done when

- All 9 tasks are reviewed, and CI is green on the branch.
- A contractor project behaves exactly as before: the existing notices tests, evals and e2e pass unchanged, apart from the Task 3 fixture field.
- **Owner hand-offs:**
  - QS sign-off of the new employer-side checklist items, and the Saudi public works employer duties to add.
  - Native Arabic review of the new strings.
  - One real employer-side contract for the private evals.
