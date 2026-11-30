# Tender deep AI Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add the seven deep-AI tender features from the spec: assistant, clarification pack, risk/exclusion cross-check, outlier explanations, checking pass, web market signals, and scans, plus cost estimates.

**Architecture:** Code builds a "facts sheet" from rule results. The model gets it as data, together with the PDFs, through the existing gateway (`ask`/`extract`), plus a new `research` method for web search. Every job is a worker job with the three-phase lease pattern of `backend/app/tenders/ai_jobs.py`.

**Tech Stack:** FastAPI, SQLAlchemy async, Alembic, Postgres RLS, the anthropic SDK (already a dependency), Next.js 15, next-intl, Vitest.

**Spec:** `docs/specs/2026-11-30-tender-deep-ai-design.md`. Read it first; section numbers below refer to it.

## Global Constraints

- **Numbers come only from rules.** Every figure in an AI prompt comes from `app/tenders/facts.py`. AI output never writes a number into totals, benchmarks or flags.
- **Prompt safety.** Every prompt embeds `DATA_GUARD` (`app/tenders/prompts.py`). Bidder-written text goes only inside a delimited data block.
- **Migration.** One migration, `0035_tender_deep_ai`, revision id `"0035_tender_deep_ai"`, revises `"0034_tenders"`. Every new tenant table gets `enable_tenant_rls` and composite tenant FKs, like 0034.
- **New run kinds** must be registered in all of:
  - `tenders/prompts.py` constants;
  - `ai/jobs.py` `_TASK_JOB` (→ `"analysis"`);
  - `tenders/models.py` `RunKind`/`RUN_KINDS`;
  - `worker/queue.py` `JobKind`;
  - `worker/handlers.py` `HANDLERS` and `ON_SKIP`;
  - `licensing/catalogue.py` `JOB_MODULES` (→ `tender_analysis`);
  - `frontend/lib/tenders-api.ts` `RunKind`.
- **Backends.** Every new task has deterministic output in `ai/fake_backend.py` and scripted demo output in `demo/scripted.py`, with zero tokens.
- **Errors.** All API errors are worded in EN and AR, like existing `TenderError` codes. A decided tender refuses writes (409 `tender_decided`), but asking a question is allowed (a read).
- **No new third-party libraries.** No paid AI calls in tests.
- **Arabic.** All UI strings in EN and AR (`frontend/messages/en.json`, `ar.json`).
- **Tests.** Backend tests run on the scratch DB `bina_tenders_t1`. Run them in the container with:
  ```
  MSYS_NO_PATHCONV=1 docker exec -e BINA_REQUIRE_DB=1 -w /repo/backend bina-e2e-api sh -c 'export BINA_DATABASE_URL=$(echo $BINA_DATABASE_URL | sed "s#/bina\$#/bina_tenders_t1#"); export BINA_DATABASE_OWNER_URL=$(echo $BINA_DATABASE_OWNER_URL | sed "s#/bina\$#/bina_tenders_t1#"); uv run --no-sync python -m pytest <paths> -q'
  ```
  Frontend:
  - vitest: `./node_modules/.bin/vitest run <files> --maxWorkers=1`;
  - tsc: `NODE_OPTIONS=--max-old-space-size=3072 ./node_modules/.bin/tsc --noEmit -p .`
- **Formatting.** Run ruff format/check and mypy on changed backend files, and prettier on changed frontend files only. Never format whole folders.
- **Git.** Stage by path only (never `git add -A`). Commit messages end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. **A model answer citing a document that wasn't sent, or a finding ID it wasn't given.** It must be dropped and counted, never stored.
2. **The checking pass call fails.** The run fails with `verify_failed`, and no unchecked finding is stored.
3. **A question asked while a previous answer in the same thread is still running.** 409 `run_in_progress`.
4. **Arabic question → Arabic answer.** A mixed thread keeps each answer in its question's language.
5. **The web research provider doesn't support search (OpenAI).** The run fails `not_supported` with a worded message, and nothing breaks.

---

### Task 1: Migration, models and run-kind registration
**Files:**
- Create: `backend/alembic/versions/0035_tender_deep_ai.py`
- Modify: `backend/app/tenders/models.py`, `backend/app/tenders/prompts.py` (task constants only), `backend/app/ai/jobs.py`, `backend/app/worker/queue.py`, `backend/app/worker/handlers.py` (placeholder handlers that fail the run with `not_built` until later tasks replace them), `backend/app/licensing/catalogue.py`, `frontend/lib/tenders-api.ts` (types only)
- Test: `backend/tests/tenders/test_models.py`, `backend/tests/tenders/test_deep_ai_models.py`

**Produces:**
- Models `TenderQuestion`, `MarketSignal`, `MarketSignalRun`;
- `TenderFinding.ai_note`, `.ai_note_citations`, `.ai_note_at`;
- `TenderAiRun.unverified_count`;
- `FindingKind` gains `"exposure"`;
- `RunKind` gains `tender_question`, `bid_clarifications`, `bid_risk_check`, `outlier_explain`;
- `JobKind` gains those four plus `market_signals`;
- task constants `TENDER_QUESTION_TASK`, `BID_CLARIFICATIONS_TASK`, `BID_RISK_CHECK_TASK`, `OUTLIER_EXPLAIN_TASK`, `FINDING_VERIFY_TASK`, `MARKET_SIGNALS_TASK`.

**Steps:**
- [ ] Tests:
  - the migration upgrades and downgrades cleanly;
  - RLS hides another tenant's `tender_questions`/`market_signals`/`market_signal_runs`;
  - the kind check constraints accept the new values;
  - every new kind is in `JOB_MODULES`, `HANDLERS`, `ON_SKIP` and `_TASK_JOB`.
- [ ] Implement, run, commit.

### Task 2: Facts sheet
**Files:** Create `backend/app/tenders/facts.py`; Test `backend/tests/tenders/test_facts.py`

**Produces:**
- `async def tender_facts(session, tender_id, *, bid_id: UUID | None = None) -> str`, which loads via `levelling.levelling_view`, findings, benchmarks and market signals;
- a pure `def render_facts(...) -> str` that does the formatting (§5.3), with stable IDs `B<n>` for bidders and `F<n>` for open findings;
- `def finding_ids(...) -> dict[str, UUID]` mapping those IDs back.

**Steps:**
- [ ] Tests (pure, on `render_facts`):
  - totals and scores appear exactly as in the view;
  - the 300 flagged-item cap holds, with a "(N more not shown)" line;
  - bidder text sits only inside the data block;
  - market signals are labelled `web source`;
  - Arabic bidder names round-trip;
  - the same inputs give identical output.
- [ ] Implement, run, commit.

### Task 3: Gateway `research` for web search
**Files:** Modify `backend/app/ai/types.py`, `claude_backend.py`, `openai_backend.py`, `fake_backend.py`, `unavailable.py`, `router.py`, `usage.py` (if the wrapper needs the method), `backend/app/demo/scripted.py`. Test: `backend/tests/ai/test_research.py`

**Produces:**
- `ResearchRequest(task, question, instructions, max_searches=8)`;
- `WebCitation(url, title, cited_text)`;
- `ResearchRecord(fields: dict[str,str], citations: list[WebCitation])`;
- `ResearchResult(status, records, model, input_tokens, output_tokens, error_code=None, retryable=False, provider=None)`;
- `ModelBackend.research`.

Claude uses the `web_search_20260209` server tool (`max_uses=max_searches`) and parses records with the existing `@@record` protocol. Its citations are the `web_search_result_location` citations from the text blocks overlapping each record.

**Steps:**
- [ ] Tests:
  - Claude: a mocked `messages.stream` final message with web citations parses into records with URLs; a record without a URL citation is dropped;
  - OpenAI returns `not_supported`;
  - routing and usage record a call for task `market_signals`;
  - the fake and scripted backends return canned signals.
- [ ] Implement, run, commit.

### Task 4: Checking pass and bid risk/exclusion cross-check
**Files:** Modify `backend/app/tenders/ai_jobs.py` (or create `backend/app/tenders/deep_jobs.py` for the new jobs, importing the shared helpers), `prompts.py`, `api.py`, `worker/handlers.py`, `ai/fake_backend.py`, `demo/scripted.py`. Test: `backend/tests/tenders/test_deep_risk_verify.py`

**Produces:**
- `async def verify_findings(backend, candidates: list[CandidateFinding], documents) -> tuple[list[CandidateFinding], int]`;
- wired into `tender_check`, `bid_analysis` and the new `bid_risk_check` (§5.4);
- `POST /bids/{bid_id}/risk-check` (202) and `RunView.unverified_count`.

**Steps:**
- [ ] Tests:
  - unsupported findings are dropped and counted;
  - a missing verdict counts as unsupported;
  - a verify-call failure fails the run `verify_failed` and stores nothing;
  - an `exposure` finding needs citations to both a tender document and the letter;
  - `no_contract_documents` comes back when the tender has no contract/specification document;
  - a decided tender gives 409;
  - existing tender_check and bid_analysis tests still pass (the fake verify says supported).
- [ ] Implement, run the tenders suite, commit.

### Task 5: Outlier explanations
**Files:** the deep jobs module, `prompts.py`, `api.py`, `handlers.py`, fake/scripted backends. Test: `backend/tests/tenders/test_outlier_explain.py`

**Produces:** `POST /tenders/{tender_id}/explain-outliers` (202; `no_outliers` when none are open). `FindingView` gains `ai_note`, `ai_note_citations` and `ai_note_at`.

**Steps:**
- [ ] Tests:
  - notes land on the right findings by ID;
  - an unknown ID is counted invalid;
  - an uncited note is dropped;
  - a re-run replaces notes;
  - rule re-runs keep the note when the finding is found again (matched by key, like decisions).
- [ ] Implement, run, commit.

### Task 6: Tender assistant (questions and threads)
**Files:** the deep jobs module, `prompts.py`, `api.py`, `handlers.py`, fake/scripted backends. Test: `backend/tests/tenders/test_assistant.py`

**Produces:**
- `POST /tenders/{tender_id}/questions` with body `{question, thread_id?}` (202), returning `QuestionView{id, thread_id, question, language, answer, run: RunView}`;
- `GET /tenders/{tender_id}/questions?thread_id=`;
- `GET /tenders/{tender_id}/threads`, returning `[{thread_id, first_question, count, last_at}]`.

The language is detected as `ar` when the question has Arabic letters. History is capped at the last 6 exchanges, and documents at 20 (§5.4). Readers may ask: asking is allowed on decided tenders, and needs the `tender_analysis` licence.

**Steps:**
- [ ] Tests:
  - the answer is stored with citations;
  - a citation to a document not sent is dropped;
  - a second question in a thread while one runs gives 409 `run_in_progress`;
  - the history sent is capped at 6;
  - an Arabic question gets the Arabic instruction;
  - another tenant can't read a thread.
- [ ] Implement, run, commit.

### Task 7: Clarification and negotiation pack
**Files:** the deep jobs module, `prompts.py`, `api.py`, `handlers.py`, fake/scripted backends. Test: `backend/tests/tenders/test_clarifications.py`

**Produces:**
- `POST /bids/{bid_id}/clarifications` (202);
- `GET /bids/{bid_id}/clarifications`, returning `{run, draft{en, ar, model, drafted_at} | null}`.

Two `ask` calls, en and ar, with the bid-scoped facts sheet plus the letter if there is one.

**Steps:**
- [ ] Tests:
  - both languages are stored;
  - the facts sheet for that bid is in the instructions;
  - a failed language fails the run;
  - a decided tender gives 409.
- [ ] Implement, run, commit.

### Task 8: Web market signals (company level)
**Files:**
- Create `backend/app/tenders/market.py` (job + API router, registered in `app/main.py` under `module_guard("tender_analysis")`)
- Modify `handlers.py`, fake/scripted backends
- Test: `backend/tests/tenders/test_market_signals.py`

**Produces:**
- `POST /rate-library/market-signals/refresh`, body `{tender_id?}` (202): materials come from that tender's BOQ sections and descriptions (keyword list in code, at most 8), else a default list;
- `GET /rate-library/market-signals`, returning the latest signals and the latest run;
- the facts sheet includes the latest signals.

**Steps:**
- [ ] Tests:
  - signals are stored with URLs;
  - no URL means dropped;
  - `not_supported` fails the run with a worded error;
  - one run at a time per company (409);
  - Editors only;
  - signals are never used by `benchmark_for`.
- [ ] Implement, run, commit.

### Task 9: Scans
**Files:** `api.py` (bid-pdf upload, the document check), the `_extract_pdf` and `_check` jobs. Test: extend `backend/tests/tenders/test_pdf_extract.py` and `test_ai_jobs.py`

**Steps:**
- [ ] Tests:
  - a PDF with no text layer is accepted at upload;
  - with a backend returning `verification="native"` the run completes;
  - with `"quotes"` it fails `no_text_layer`.
- [ ] Implement, run, commit.

### Task 10: Cost estimate
**Files:** Create `backend/app/tenders/estimate.py`; modify `api.py`. Test: `backend/tests/tenders/test_estimate.py`

**Produces:** `GET /tenders/{tender_id}/ai-estimate?bid_id=`, returning `{kinds: {kind: {input_tokens, output_tokens, usd, model}}, label: "estimate"}` (§5.6). The prices come from the routed provider's model for `analysis`; scripted/demo gives 0.

**Steps:**
- [ ] Tests: arithmetic on known page counts; ×2 for kinds with a checking pass; the demo tenant gives 0.
- [ ] Implement, run, commit.

### Task 11: Frontend: Assistant tab
**Files:**
- Create `frontend/components/tenders/Assistant.tsx`
- Modify the tender page `TABS`, `frontend/lib/tenders-api.ts`, `frontend/messages/en.json` and `ar.json`
- Test: `frontend/tests/tenders-assistant.test.tsx`

**Steps:**
- [ ] Tests:
  - asking shows the pending state, then the answer with citations (polling via `useAiRuns`);
  - "New thread" starts fresh;
  - thread list switching;
  - the Arabic answer renders `dir="rtl"`;
  - a 409 shows the worded error;
  - suggested questions fill the box;
  - the estimate is shown.
- [ ] Implement, run, commit.

### Task 12: Frontend: risk check, clarifications, outlier notes, web signals, estimates
**Files:** `TenderBidsTab.tsx`/`BidAnalysis.tsx`, `Findings.tsx`, `Levelling.tsx`, `RateLibrary.tsx`, `tenders-api.ts`, the messages files. Test: `frontend/tests/tenders-deep-ai.test.tsx`

**Steps:**
- [ ] Tests:
  - the risk check button queues and shows its run, including "N dropped by the checking pass";
  - the clarifications draft has an EN/AR toggle and a copy button;
  - "Explain outliers" adds the AI note with its label and citations under a finding;
  - the `exposure` filter;
  - web signals have links, dates and the label, and refresh;
  - each AI button shows "≈ $x.xx";
  - buttons are hidden on a decided tender, except the assistant.
- [ ] Implement, run, commit.

### Task 13: Demo
**Files:** `backend/app/demo/scripted.py` (if not done), `backend/app/demo/seed.py`, demo pack data. Test: the existing demo tests plus one new test that the demo tender has a seeded assistant thread, a clarification draft, an exposure finding, an outlier note and web signals.

**Steps:**
- [ ] Implement the seed and scripted answers (zero tokens), run the demo tests, commit.
