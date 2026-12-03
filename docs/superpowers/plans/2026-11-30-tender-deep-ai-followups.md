# Tender deep AI — follow-ups after merge

From the final whole-branch review (2026-12-01). None block merging.


Parked items from the ledger:

- **Done (d96320d)** **Titles outside the data block** (Task 4 parked) — `prompts.py:526,531` (risk check), `:585`
  (outlier explain), `:654` (questions). `DATA_GUARD` explicitly covers titles, the titles are
  set by the company's users at upload, and tender_check (`prompts.py:110`, pre-branch) does the
  same. Later: pass titles through a `_one_line`-style cleaner and quote them.
- **Done (branch `tender-followups-locks`)** **Non-retryable verify failure without the `_finish` lock** (Task 4 parked) —
  `ai_jobs.py` `verify_findings` raises `JobEndedError` inside `_while_held`; `run_ai_job` then
  marks the run failed without checking that this attempt still holds the job. `mark_row_failed`
  only touches a running row, the window (between heartbeats, after a reclaim) is tiny, and the
  newer attempt's `_finish` would overwrite. Later: return a failed result and let `_finish`
  write it, like the other failures.
- **422 vs 409 for `no_contract_documents`** (Task 4) — consistent with `no_outliers` and the
  docstring; the frontend keys on the code. No change needed.
- **Done (94ee894)** **AR wording for "Thread not found." / "The question is empty."** (Task 6) — raw English
  `HTTPException`/validator text; the UI prevents both in practice. Later: `TenderError` codes.
- **Done (906f71c)** **`/ai-runs` includes the latest `tender_question` run** (Task 6) — harmless; screens pick
  runs by kind. Later: exclude it there.
- **Done (906f71c)** **N+1 in `list_questions`** (`api.py:2457`, one run query plus a jobs query per question).
  Later: load runs in one query.
- **Done (428b836)** **Facts sheet takes the latest 50 signals of all runs** (`facts.py:232`), while the rate library
  shows only the latest finished run's. Old prices carry their date, so not misleading; later:
  filter to the latest done run, like `list_market_signals`.
- **Done (d96320d)** **Unused `MARKET_SIGNALS_KEY_ORDER`/`MARKET_SIGNALS_KEYS`** (`prompts.py`) — remove or use.
- **Done (ffdb2c1)** **`not_pdf` 415 upload test; token count on the `no_text_layer` path** (Task 9) — restore the
  test; tokens are kept by `_no_text_layer` already.
- **Done (0339be8)** **a11y (announce the answer, list names, `aria-describedby`), AR wording of stalled/intro,
  polling-stop tests** (Task 11).
- **Done (a67e634)** **Company-level estimate for web refresh** (Task 12) — closed.
- **Strict figure check drops lines with computed %** (Task 7 note) — by design; keep.

Found in this review:

- **Done (d765c0d, 69dafec)** **Estimate under-counts the clarification pack** — `estimate.py:244` and `kind_tokens`: the job
  makes two `ask` calls (EN and AR), each with the letter and the facts sheet, but the estimate
  counts one; the cost shown is about half. (The pre-branch `tender_recommendation` has the same
  shape.) Fix: a `TWO_CALL_KINDS = {"bid_clarifications", "tender_recommendation"}` doubled like
  `CHECKED_KINDS`.
- **Done for notes (branch `tender-owner-followups`)** **Question answers and outlier notes are not figure-checked.** The prompts forbid invented
  figures, but only the clarification pack runs `check_draft`. Answers carry citations and notes
  are labelled "AI explanation, not a fact", so this is acceptable for now; later, run the same
  check on notes (which should hold no figures at all).
- **Done (e1088c9)** **Clarifications accept ids of other bids' findings** — `deep_jobs.py:745` passes all tender
  `F<n>` ids as `listed`, while the scoped sheet shows only this bid's and tender-level ones.
  Later: pass the in-scope ids.
- **Done (95c2782)** **Web research never falls back to Claude** — `router.py:105` makes `not_supported` final, so a
  company with OpenAI primary and Claude fallback cannot refresh. The worded error says what to
  do; later, treat it like `SCANNED_NEEDS_CLAUDE` (go to the Claude provider).
- **Done (branch `tender-owner-followups`)** **Scans in the deep jobs with a quotes-verifying provider** — risk check, outlier explain and
  questions do not apply the `_lacks_text` check, so with OpenAI a scan yields only uncited
  records (dropped, counted) instead of `no_text_layer`. Safe, but the message is less clear.
- **Done (906f71c)** **`question_language`** treats Arabic-Indic digits or punctuation as Arabic (`U+0600-06FF`).
  Later: letters only (`U+0621-064A` and friends).
- **Done (428b836)** **`facts.py:148`** prints `totals.corrected` / `normalised` with `str(Decimal)`, unlike the
  `_num` used beside them; a value like `1E+6` would read oddly. Use `_num`.

## Declined to judge

- Whether readers (viewers) should be allowed to ask paid questions at all — the plan's ruling
  ("asking is a read") is the owner's call; Must fix 1 only bounds the concurrency.
- Live behaviour of `web_search_20260209`, `pause_turn` continuation and the search-count field
  on a real Claude call — deferred by the ledger to the owner's first paid run.
- The `MAX_*` caps and the 1,600-tokens-per-page constant — spec §6 marks them as Claude's calls
  the owner may change.
- Retrying a retryable `verify_failed` re-runs the paid first call too — the same retry policy as
  every pre-branch AI job; out of this plan's scope.

## Assessment

**Ready to merge: With fixes** (2 must-fix items).

**Reasoning:** The branch is well built: registries, failure codes, EN/AR strings, migration
symmetry, RLS, the lease pattern and the injection boundaries all check out across tasks, and the
demo seed is correct. Two small fixes are needed first: a concurrency cap on reader-triggered
paid question runs, and closing the regex hole in the clarification pack's figure check.

## Status 2026-12-02 (branch `brand-and-followups`)

- Titles in the risk check, outlier explain, questions and tender check prompts go through the
  facts `_clean` and are quoted; the risk check's letter title too.
- The assistant's "Thread not found" / "question empty" no longer exist (the ask route answers
  410 `moved_to_agent`); the agent's equivalents got worded codes (`message_empty`,
  `action_not_found`, `action_not_runnable`, `message_not_found` on the stream).
- The estimate fix covered the clarification pack in d765c0d; the recommendation's two calls
  were added in 69dafec.
- a11y: the Assistant is now read-only (earlier questions), so the items were applied to the
  Agent: one status line announces a finished turn (the streamed answer is no longer a live
  region), the lists have accessible names, a disabled Send is described by "wait for the
  answer". The polling stop is covered by the agent's lost-turn test.
- Still open, with why:
  - `_lacks_text` in risk check / outlier explain / questions: safe as is (records dropped and
    counted); a clearer message is a product wording choice per job.
  - figure check on question answers and outlier notes: a product call on what "no figures"
    means for notes.

## Status 2026-12-03 (branch `tender-followups-locks`)

- Verify failure without the `_finish` lock: done in one place instead of three handlers.
  `mark_failed` now takes the job row under the same `_HELD` lock as `_finish` and changes
  nothing when this attempt no longer holds the job. Every tender run kind (and a skipped job)
  goes through it. Tests: `test_a_stale_attempt_cannot_fail_the_run_a_newer_attempt_holds`
  (fails with the guard removed) and `test_the_attempt_that_holds_the_job_fails_its_run`.

## Status 2026-12-03 (branch `tender-owner-followups`)

The owner asked to finish the remaining items. These are Claude's calls.

- **Scans in the risk check, outlier explanation and questions.** These jobs now use the same
  rule as the tender check. When the provider verifies quotes against page text and a PDF sent
  has a page with no text layer, the run fails `no_text_layer`. The worded message is already in
  `tenders.failed`. The risk check makes no checking call in that case.
- **Figure check on outlier notes.** A note may write a figure only when it is on the facts
  sheet or in the words the note quotes (a clause number, say). Ids such as F2 are not figures.
  Any other figure makes the note invalid (dropped and counted in `invalid_count`), like the
  clarification pack's check.
- **Question answers stay unchecked.** Every part cites its source, and the Assistant is
  read-only now: the Agent took over new questions and has its own figure check. Dropping parts
  of a cited answer would break its sentences.

