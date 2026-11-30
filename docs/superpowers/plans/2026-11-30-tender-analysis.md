# Tender Analysis (Plan 11) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A complete `tender_analysis` module for developers: tender package check, BOQ and bid import, rule-based levelling against bidders, history and market benchmarks, deep-model bid analysis and an award recommendation, with screens in English and Arabic.

**Architecture:**
- A new backend package `app/tenders` holds the models, importers, pure rule functions, the AI jobs and the API.
- Every number comes from rules, and the AI reads, matches and drafts through the existing gateway on a new routed job `analysis`.
- On the frontend, a project tool "Tenders" opens a tender page with tabs, and a company "Rate library" screen sits beside it.

**Tech Stack:**
- Backend: FastAPI, SQLAlchemy async, Alembic, Postgres with row-level security, openpyxl through `app/pmo/sources/tabular.py`, and the worker queue (`app/worker/queue.py`).
- Frontend: Next.js 15, next-intl, Tailwind v4, Vitest.

**Spec:** `docs/specs/2026-11-30-tender-analysis-design.md`

## Global Constraints
- Every number shown (totals, medians, deviations, scores) is computed by `app/tenders/rules.py`, never by the model.
- Every finding carries either its rule figures (`figures`) or its citations (AI).
- AI estimates are stored with `source="ai_estimate"`, shown with the label "AI estimate — not a market price", and never drive a flag.
- The rule thresholds are exactly the values in spec §5.2:
  - arithmetic: max(1, 0.5% of the amount);
  - bidders: 30% (high above 60%), when an item has at least 3 rates;
  - benchmark: 25% (high above 50%);
  - unbalanced: 1.25 / 0.85.
- The commercial weight defaults to 70.
- Enum values are exactly as given in spec §5.1.
- AI only through the gateway job `analysis`. The demo tenant uses the scripted backend. No paid run without the owner's OK.
- Tender data is under the `tender_analysis` module guard. Changing things (import, runs, accepting or dismissing, award) is allowed for `contracts_manager`, `project_manager` (if that role exists) and `admin`; check the roles that exist in `app/auth`. Reading is allowed for every user of the module.
- English and Arabic copy for all UI, with Hijri beside Gregorian dates.
- No new third-party libraries. No change to e2e speed budgets.
- Shared rules for implementers: `.superpowers/sdd/2026-11-30-tender-analysis/implementer-rules.md`.

## Review Focus
1. An Excel BOQ with merged header rows, Arabic headers, blank spacer rows and subtotal rows: the items import, subtotals are skipped, and the report counts the skipped rows.
2. A bid whose rows don't match the BOQ (different refs, extra items, items missing): matching is by ref, then by normalised description. The unmatched rows are listed, and items with no rate are flagged `missing_rate`.
3. Fewer than 3 bidders: there is no bidder-outlier flag, and the median is still shown.
4. A zero or blank quantity, a lump-sum item (unit "LS"), and a negative rate: no division by zero; a negative rate is a high-severity `arithmetic` flag.
5. Re-running the rules after a person dismissed a finding: the dismissal stays.

---

### Task 1: Data model and migration
**Files:**
- Create `backend/alembic/versions/0034_tenders.py`, `backend/app/tenders/__init__.py`, `backend/app/tenders/models.py`.
- Test: `backend/tests/tenders/test_models.py`.
**Produces:** the ORM classes `Tender`, `TenderDocument`, `BoqItem`, `Bidder`, `Bid`, `BidRate`, `TenderFinding`, `RateLibraryItem` and `TenderMatchProposal`, with the columns and enums of spec §5.1.
- Every table has `tenant_id`, `enable_tenant_rls`, and the composite tenant foreign keys as in `0034_claims` on branch developer-first / `0010_clocks.py`.
- `bid_rates` is unique on (bid_id, boq_item_id).
- `bids` is unique on bidder_id.
- `RateLibraryItem` is company level (no project).
- Numeric columns are `Numeric(18,4)`.
- [ ] Write tests:
  - `test_a_tender_with_items_bidders_and_rates_round_trips`;
  - `test_enum_checks_refuse_unknown_values` (a status or finding kind outside the enum raises an IntegrityError);
  - `test_other_tenant_sees_no_tender_rows`.
- [ ] Run them and see them fail. Write the migration and the models. Run them and see them pass, along with mypy and ruff.
- [ ] Commit: `feat(tenders): tender, BOQ, bid, finding and rate library tables`.

### Task 2: BOQ import, bid import, and the tender API
**Files:**
- Create `backend/app/tenders/importing.py`, `backend/app/tenders/api.py` (registered in `app/main.py` with `module_guard("tender_analysis")`).
- Fixtures in `backend/tests/tenders/fixtures/` (generated in tests with openpyxl).
- Tests: `test_importing.py`, `test_api.py`.
**Produces:**
- `def read_boq(data: bytes, filename: str) -> BoqImport`:
  - it finds the header row within the first 30 rows by matching English and Arabic synonyms (ref: item/no/ref/رقم/البند; description: description/الوصف; unit: unit/الوحدة; qty: qty/quantity/الكمية; rate: rate/unit price/سعر الوحدة/الفئة; amount: amount/total/المبلغ/الإجمالي);
  - a row with a description but no quantity and no unit starts a `section`;
  - it skips subtotal rows (a description that starts with total/subtotal/carried/المجموع/الإجمالي) and blank rows;
  - `BoqImport` has `items: list[BoqRow]`, `skipped: int` and `warnings: list[str]`.
- `def read_priced_bid(data, filename, items: list[BoqItem]) -> BidImport`: it matches by `ref`, then by normalised description (case and space folded, Arabic diacritics removed), and returns `rates`, `unmatched_rows` and `stated_total` (from a total row when one exists).
- Routes:
  - `GET/POST /projects/{id}/tenders`;
  - `GET/PATCH /tenders/{id}`;
  - `POST /tenders/{id}/documents` (document_id, role);
  - `POST /tenders/{id}/boq` (an upload; it replaces items only while the tender has no bids, else 409);
  - `GET /tenders/{id}/boq`;
  - `POST /tenders/{id}/bidders`;
  - `PATCH /bidders/{id}` (technical_score 0–100);
  - `POST /bidders/{id}/bid` (an upload of the priced BOQ, plus an optional letter `document_id`; it returns the import report).
- [ ] Write tests:
  - `test_boq_with_arabic_headers_sections_and_subtotals`: 4 items and 2 sections, with `skipped == 2`;
  - `test_boq_header_below_title_rows`;
  - `test_bid_matches_by_ref_then_description_and_lists_unmatched`;
  - `test_stated_total_read_from_total_row`;
  - `test_boq_cannot_be_replaced_once_bids_exist` (409);
  - `test_viewer_cannot_import` (403);
  - `test_routes_need_the_tender_module`.
- [ ] Red, green, mypy and ruff. Commit: `feat(tenders): BOQ and priced bid import with tender API`.

### Task 3: Rules engine, levelling and findings API
**Files:**
- Create `backend/app/tenders/rules.py` (pure functions, no DB) and `backend/app/tenders/levelling.py` (it loads data, calls the rules, and upserts the rule findings).
- Modify `api.py`.
- Tests: `test_rules.py`, `test_levelling_api.py`.
**Produces:**
- `rules.py` functions:
  - `missing_rates(...)`, `arithmetic(...)`, `bidder_outliers(...)`, `benchmark_outliers(...)`, `unbalanced(...)`;
  - `totals(...) -> dict[bid_id, Totals(stated, computed, corrected)]`;
  - `scores(totals, technical, weight) -> dict[bid_id, Score(commercial, technical, overall, rank)]`.
  Each check returns `list[RuleFinding(kind, severity, bid_id, boq_item_id, title, figures: dict)]`, with the thresholds from Global Constraints.
- `async def run_rules(session, tender_id) -> LevellingView`: it replaces the rule findings but keeps the `status` of a finding with the same (kind, bid_id, boq_item_id) key.
- Routes:
  - `POST /tenders/{id}/levelling/run`;
  - `GET /tenders/{id}/levelling` returns `items[]` (with `rates` per bidder, `median`, `benchmark{rate,source,as_of}`, `flags` per bidder), `totals` per bidder, `sections` (an index per bidder per section) and `scores`;
  - `GET /tenders/{id}/findings?kind=&bid=&status=`;
  - `PATCH /findings/{id}` (status).
- [ ] Write tests:
  - `test_arithmetic_tolerance_is_max_of_1_or_half_percent`;
  - `test_negative_rate_is_high_arithmetic`;
  - `test_bidder_outlier_needs_three_rates_and_grades_30_and_60_percent`;
  - `test_benchmark_outlier_ignores_ai_estimates`;
  - `test_unbalanced_front_loaded_bid_is_flagged`;
  - `test_lump_sum_and_zero_quantity_do_not_divide_by_zero`;
  - `test_scores_commercial_from_lowest_corrected_total_and_70_30_weight`;
  - `test_rerun_keeps_dismissed_status`.
- [ ] Red, green, mypy and ruff. Commit: `feat(tenders): levelling rules, scores and findings`.

### Task 4: Rate library and history on award
**Files:**
- Create `backend/app/tenders/library.py`. Modify `api.py`.
- Test: `test_library.py`.
**Produces:**
- `POST /rate-library/upload` (Excel or CSV with code, description, unit, rate, currency, as_of and region; source `market`; `source_ref` is the filename);
- `GET /rate-library?q=&source=`;
- `DELETE /rate-library/{id}` (market and ai_estimate only; history stays);
- benchmark lookup: a confirmed `boq_items.library_item_id`, else an exact code match, else a normalised description plus unit match. The newest `as_of` wins, and history comes before market;
- `PATCH /tenders/{id}` with `status="awarded"` and `awarded_bidder_id` adds history items, idempotently;
- `POST /match-proposals/{id}/accept|dismiss`.
- [ ] Write tests:
  - `test_market_upload_and_search`;
  - `test_award_adds_history_once`;
  - `test_benchmark_prefers_confirmed_then_code_then_description`;
  - `test_history_items_cannot_be_deleted`.
- [ ] Red, green. Commit: `feat(tenders): rate library, market uploads and award history`.

### Task 5: The deep-model AI jobs
**Files:**
- Create `backend/app/tenders/prompts.py`, `backend/app/tenders/ai_jobs.py`.
- Modify:
  - `app/worker/queue.py` (`JobKind` gains `tender_check`, `bid_analysis`, `tender_recommendation`);
  - `app/licensing/catalogue.py` (`JOB_MODULES` maps them to `tender_analysis`);
  - the gateway and router job list (a new job `analysis` beside questions, reading, drafting and links; it is cited, so the accuracy gate rules apply as for other cited jobs: follow how `reading` is declared);
  - `app/demo/scripted.py` and `app/ai/fake_backend.py` (answers for the new tasks);
  - frontend `lib/platform-api.ts` `AI_JOBS` and its messages, so the console can route `analysis`.
- Routes: `POST /tenders/{id}/check`, `POST /bids/{id}/analyse`, `POST /tenders/{id}/recommendation` enqueue their jobs, and `GET /tenders/{id}/recommendation` returns the drafts.
- Tests: `test_ai_jobs.py` (with the fake backend).
**Produces:**
- **tender_check** records, with fields `kind` (gap|conflict|risk_clause), `severity`, `title`, `detail` and citations. They are saved as `TenderFinding(source="ai")`; a re-run replaces the open AI findings of that tender and keeps the people-decided ones.
- **bid_analysis** records, with kind deviation|qualification, the same fields and citations. Match proposals arrive as `TenderMatchProposal`, and AI estimates as `RateLibraryItem(source="ai_estimate")`.
- **tender_recommendation** stores the EN and AR draft text. It receives only stored figures (totals, scores, high findings) in the prompt.
- No numbers are parsed from the model into totals.
- [ ] Write tests:
  - `test_check_saves_cited_findings_and_rerun_keeps_decided`;
  - `test_bid_analysis_saves_deviations_proposals_and_labelled_estimates`;
  - `test_estimates_never_create_benchmark_flags`;
  - `test_recommendation_prompt_contains_only_stored_figures`;
  - `test_jobs_need_the_tender_module`;
  - `test_analysis_job_is_routable` (it appears in the routing view).
- [ ] Red, green, mypy, ruff and the frontend tsc. Commit: `feat(tenders): deep-model tender check, bid analysis and recommendation`.

### Task 6: Frontend — tenders list and tender page (Documents & check, BOQ, Bids)
**Files:**
- Create `frontend/lib/tenders-api.ts`, `frontend/app/[locale]/(portal)/projects/[id]/tenders/page.tsx`, `frontend/app/[locale]/(portal)/projects/[id]/tenders/[tenderId]/page.tsx`, `frontend/components/tenders/*`.
- Modify:
  - `frontend/lib/nav.ts` (`PROJECT_TOOLS` gains `tenders` with module `tender_analysis`);
  - `frontend/lib/launchpad.ts` (a module `tenders` with functions: all tenders, findings to review, rate library);
  - `frontend/messages/en.json` and `ar.json` (namespace `tenders`).
- Test: `frontend/tests/tenders-page.test.tsx`.
**Produces:**
- **The list:** a DataTable with sort values, FilterBar and saved views (screen `tenders`), a SummaryStrip with `charts` (by status) and a "New tender" form.
- **The tender page** with LinkTabs `?tab=documents|boq|bids|levelling|findings|recommendation`. This task builds the first three:
  - **Documents:** attach a document with its role (pick from the project's documents), Run check, and the check findings.
  - **BOQ:** upload, the import report, and the items table.
  - **Bids:** add a bidder, upload the priced BOQ, and the import report with the unmatched rows.
- [ ] Write tests:
  - `the tenders tool appears only with the tender module`;
  - `the BOQ import report shows skipped rows`;
  - `a bid import lists unmatched rows`;
  - `run check shows queued then findings`;
  - `tenders words exist in both languages`.
- [ ] Red, green, tsc and eslint on the changed files. Commit: `feat(frontend): tenders list, documents check, BOQ and bids`.

### Task 7: Frontend — Levelling, Findings, Recommendation
**Files:** `frontend/components/tenders/Levelling.tsx`, `Findings.tsx`, `Recommendation.tsx`, and the messages. Test: `frontend/tests/tenders-levelling.test.tsx`.
**Produces:**
- **Levelling:**
  - an items × bidders table: a cell's tone follows its worst flag, with a tooltip of the figures; a median column; a benchmark column with its source label (history, market, or "AI estimate — not a market price");
  - total rows (stated, corrected);
  - a Run rules button;
  - charts: GroupedBars of corrected totals by bidder, StackedBars of section index by bidder, and a BarChart of findings by bidder.
- **Findings:** a table with filters (kind, bidder, status, source) and saved views. Each row shows its figures or citations, with Accept and Dismiss.
- **Recommendation:** the commercial weight, technical score inputs per bidder, the ranking table, the AI draft (EN/AR), and an Award button with a confirm step.
- [ ] Write tests:
  - `cells take the tone of their worst flag`;
  - `ai estimates are labelled and never coloured as flags`;
  - `dismissing a finding updates its row`;
  - `ranking follows the scores and award asks to confirm`.
- [ ] Red, green, tsc and eslint. Commit: `feat(frontend): levelling, findings and award recommendation`.

### Task 8: Frontend — Rate library screen
**Files:** `frontend/app/[locale]/(portal)/admin/rate-library/page.tsx` (or wherever company admin screens live), `frontend/components/tenders/RateLibrary.tsx`, and the messages. Test: `frontend/tests/rate-library.test.tsx`.
**Produces:**
- the list with search, a source filter and saved views;
- a source Pill (History, Market, "AI estimate — not a market price");
- a market upload with an import report;
- delete for market and AI estimate rows only;
- a summary strip by source.
- [ ] Write tests: `upload shows counts`, `history rows have no delete`, `ai estimates carry the label`. Red, green. Commit: `feat(frontend): rate library`.

### Task 9: Demo tender
**Files:** `backend/app/demo/pack.py`, `seed.py` and `scripted.py`. Test: `backend/tests/demo/test_demo_tender.py`.
**Produces:**
- On the demo developer project, a tender "Main works — Phase 1": a 40-item BOQ in 5 sections, with Arabic and English descriptions.
- 3 bidders, with these planted problems:
  - one bidder has 2 missing rates and 1 arithmetic error;
  - one bidder is front-loaded (sections 1–2 ×1.4, sections 4–5 ×0.8);
  - one rate is 70% above the median;
  - one bidder has 2 qualifications in its letter.
- A market price list with 30 items, plus 2 past awarded tenders as history.
- The scripted answers for the check (3 findings), the bid analyses and the recommendation.
- [ ] Write the test `test_demo_tender_flags_add_up`: after the seed and `run_rules`, the planted findings exist with the expected kinds and severities, and the scores rank the clean bidder first. Red, green. Commit: `feat(demo): demo tender with three bidders`.


---

## Addendum (2026-11-30, the owner's "proceed with best solution" on the market scan)

Source: `docs/research/2026-11-30-tender-market-scan.md`. These tasks run after Task 9 and keep every Global Constraint.

### Task 10: Plug missing rates, with an audit trail and a normalised total
**Files:**
- Backend: `app/tenders/plugs.py`, plus api.py, rules.py (totals) and a column or table edit in 0034 (unmerged, so edit in place).
- Frontend: Levelling cell action, Findings.
- Tests: `tests/tenders/test_plugs.py` and a vitest file.

**Produces:**
- `bid_plugs` rows (bid, boq_item, rate, basis ∈ {median, benchmark, manual}, note, created_by, created_at, `removed_at`). A plug is reversible; it is never deleted, only marked removed.
- **Normalised total:** corrected total plus the plugged amounts, shown beside the corrected total, with its own commercial score. The ranking keeps the corrected total, unless the tender's `rank_basis` is `normalised`. That setting is a tender field, default `corrected`.
- A plug never changes `bid_rates`, and the missing-rate finding stays, showing "plugged".
- A plug of basis `benchmark` refuses `ai_estimate`.

**Tests:**
- `test_plug_from_median_adds_to_normalised_total_only`
- `test_plug_is_reversible_and_audited`
- `test_ai_estimate_cannot_be_a_plug_basis`
- `test_rank_basis_normalised_reorders`

### Task 11: Sealed bid submission (minimal)
**Files:**
- Backend: `app/tenders/submission.py`, the public route `POST /submit/{token}`, plus api.py.
- Frontend: a public page `app/[locale]/submit/[token]/page.tsx` (no sign-in) and a Bidders panel.
- Tests: `test_submission.py` and a vitest file.

**Produces:**
- Each bidder gets a secret submission link: a random 32-byte token. Only its SHA-256 hash is stored, and the link is shown once.
- The tender gets `submission_deadline` (timestamptz).
- Before the deadline, a bidder uploads two envelopes: technical (PDFs) and commercial (the priced BoQ plus a letter).
- Each upload gets a receipt: a time stamp and the file's SHA-256, shown to the bidder.
- After the deadline, uploads are refused (410).
- Opening the envelopes is the evaluator's job (CAN_DECIDE):
  - the technical envelopes can be opened any time after the deadline;
  - the commercial envelopes open only after every technical score is entered, or by an explicit, audited "open commercial" action.
  - Before opening, nobody (admins included) sees file names, sizes or contents through the API, only "received at".
- Opening a commercial envelope runs the existing bid import.
- **Security:**
  - the token is checked in constant time;
  - per-token and per-IP rate limits;
  - 20 MB per file, and only PDF and xlsx/csv by magic bytes;
  - the public route has no tenant data beyond the tender title and the deadline;
  - every action is audited.

**Tests:**
- `test_token_is_hashed_and_shown_once`
- `test_upload_after_deadline_is_refused`
- `test_envelopes_are_sealed_until_opened`
- `test_commercial_opens_only_after_technical_scores_or_audited_override`
- `test_wrong_or_reused_token_reveals_nothing`
- `test_rate_limit`

### Task 12: Priced BoQ from PDF and scans (AI extraction, person-confirmed)
**Files:**
- Backend: a new task `bid_pdf_extract` under the job `analysis`, in `app/tenders/ai_jobs.py`, prompts.py and api.py.
- Frontend: a Bids tab upload option and a review table.
- Tests: `test_pdf_extract.py` and a vitest file.

**Produces:**
- A bidder's PDF or scan is read by the model into rows (ref, description, unit, qty, rate, amount), each with a page citation.
- The rows are held as an **extraction draft**. A person reviews them in a table: they edit cells, and the table flags rows where qty × rate ≠ amount.
- The person confirms, and only then are the rows imported through the existing bid import path.
- No extracted number reaches the rules before that confirmation.
- The data guard (document text is data) is in the prompt.

**Tests:**
- `test_extraction_is_a_draft_until_confirmed`
- `test_confirmed_draft_goes_through_the_normal_import`
- `test_every_row_carries_a_page_citation`
- `test_prompt_has_the_data_guard`

### Task 13: Unbalanced bids, with the ranking check and the pitch
**Files:**
- Backend: rules.py and levelling.py.
- Frontend: Levelling, the Recommendation tab, and the tenders list empty state and guide copy.
- Tests: rules and vitest.

**Produces:**
- For each bid flagged `unbalanced`, its section totals are re-priced at the median section rates. If that makes the ranking change, it is shown as "Ranking would change: <bidder> moves from #2 to #1".
- This is stored in the finding's figures and shown on the Recommendation tab. It is a rule figure, never model output.
- The pitch: the tenders list empty state and the screen guide lead with two points:
  - "Check your tender package before you issue it";
  - "Arabic and English bills of quantities".

**Tests:**
- `test_rerank_at_median_reports_changed_order`
- `test_no_change_reports_nothing`
- `the recommendation shows when unbalanced pricing would change the ranking`
