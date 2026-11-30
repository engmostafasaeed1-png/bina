# Tender analysis: deep AI — Design

Date: 2026-11-30 · Branch `tender-ai-deep` · Builds on `2026-11-30-tender-analysis-design.md` (merged in PR #17).
Status: the owner asked for all seven items ("proceed all") from the list of ways to use AI more heavily. Claude's calls are marked in §6.

## 1. Intent

The owner wants the AI to do far more of the commercial team's reading and reasoning on a tender, while the committee can still trust every figure. One rule from the first design stays: **rules compute every number; the AI reads, reasons, explains and drafts, always with citations to the source.**

## 2. Goals

1. **Tender assistant (Q&A).** On a tender, a person asks a question in Arabic or English, and the deep model answers with citations. It gets the tender's documents and bid letters (PDFs), plus a "facts sheet" built by code from the rule results: levelling totals, outliers, missing rates, unbalanced flags, scores, open findings and benchmarks. Follow-up questions see the earlier questions and answers in the same thread. Answers are saved per tender.
2. **Clarification and negotiation pack (per bid).** A draft in EN and AR of (a) clarification questions to the bidder, built from its findings, and (b) a negotiation brief: where it is above the median or the benchmark, and by how much. Every figure comes from the facts sheet.
3. **Risk vs. exclusion cross-check (per bid).** The model reads the contract (role `contract`/`specification`) and the bidder's letter, and returns `exposure` findings. Each one links a contract clause that puts a risk on the contractor to a bid qualification or exclusion that pushes it back, with citations to both documents.
4. **Outlier explanations.** For a tender's open rule outliers (`outlier_bidders`, `outlier_benchmark`, `unbalanced`), the model reads the specification and the bidders' letters and suggests a likely reason per finding. It is stored on the finding as an AI note, labelled "AI explanation, not a fact", with citations.
5. **Checking pass.** After `tender_check`, `bid_analysis` and the cross-check, a second deep-model call gets each finding and the documents it cites, and answers `supported` or `unsupported`. Unsupported findings are not stored and are counted on the run (`unverified_count`). The scripted and fake backends always say supported.
6. **Market signals from the web.** A company-level job searches the web for current Saudi prices of the main materials (from the tender BOQ: concrete, rebar, cement, blockwork, asphalt and similar; at most 8 per run). It stores each signal with its URL, title, quoted text, price text and date as a `market_signal` row. Signals are shown on the rate library and in the facts sheet, labelled "web source"; they never feed a benchmark or a flag.
7. **Scans.** Scanned PDFs (no text layer) are accepted for bid PDF extraction and for tender documents when the company's analysis provider reads PDFs natively (Claude). With the quotes-verification provider, a scan fails as `no_text_layer`, as today.
8. **Cost estimate before running.** `GET /tenders/{id}/ai-estimate` gives a token and USD estimate per job kind, from page counts, at the routed model's prices. The UI shows it next to each AI button.

## 3. Non-goals

- Agent tool loops; the model calls no tools of ours. The facts sheet is built by code instead.
- Reading drawings as drawings (no quantity takeoff).
- Web prices as benchmarks.
- Automatic award, or sending anything to bidders.

## 4. Approaches

- **A. Code builds a facts sheet; the model gets it as data along with the PDFs (chosen).** It fits the gateway (`ask`/`extract` with PDFs and native citations), every number stays reproducible, and it works on every provider.
- **B. Give the model tools to query the database.** Rejected for now: the gateway has no tool loop, it would need three backends changed, and it gives nothing A doesn't for a single tender's data.
- **C. One giant prompt per tender doing all analyses.** Rejected: there's no per-feature retry, cost control or checking.

## 5. Design

### 5.1 Gateway
- A new `ModelBackend.research(req: ResearchRequest) -> ResearchResult`:
  - Claude uses the web search server tool (`web_search_20260209`, max 8 uses per call), and its citations become `WebCitation(url, title, cited_text)`.
  - The OpenAI and unavailable backends return `status="error", error_code="not_supported"` (or their unavailable code).
  - Fake and scripted return canned signals.
  - Routing and usage go as for `ask` (usage is recorded; the spend cap applies).
- New tasks in `ai/jobs.py` `_TASK_JOB`: `tender_question`, `bid_clarifications`, `bid_risk_check`, `outlier_explain`, `finding_verify` → `analysis`; `market_signals` → `analysis`.

### 5.2 Data (migration `0035_tender_deep_ai`, revises `0034_tenders`; row-level security on new tables)
- **`tender_questions`:**
  - tender, `thread_id` (uuid), `question` (text ≤ 2000), `language` (en/ar);
  - `answer` (jsonb: parts with citations), `run_id`, `asked_by`, `created_at`.
- **`tender_findings`:**
  - kind adds `exposure`;
  - new nullable `ai_note` text, `ai_note_citations` jsonb, `ai_note_at`.
- **`tender_ai_runs`:**
  - kinds add `tender_question`, `bid_clarifications`, `bid_risk_check`, `outlier_explain`;
  - a new `unverified_count` int, default 0.
- **`market_signals`** (company level, row-level security):
  - `material`, `price_text`, `url`, `title`, `cited_text`, `retrieved_at`, `run_id`.
- **`market_signal_runs`:** a company-level run row (status, error_code, model, requested_by, timestamps). It isn't tender-bound, so it gets its own table, and its worker job kind is `market_signals`.

### 5.3 Facts sheet (`app/tenders/facts.py`, pure, unit-tested)
`facts_sheet(levelling_view, findings, benchmarks, signals) -> str`. It is compact plain text with stable IDs (B1…, I12…), and covers:
- bidders, stated, corrected and normalised totals, and scores;
- the per-item median and benchmark for flagged items only (capped at 300 items);
- open findings with their figures;
- market signals, labelled web.

It is the only source of numbers for every AI job in this design. Bidder-written text goes in only inside a delimited data block, under DATA_GUARD.

### 5.4 Jobs (worker, the same three-phase lease pattern as `ai_jobs.py`)
- **`tender_question`:**
  - `ask(question = thread history + new question, documents = tender docs + bid letters (≤ 20 PDFs, newest first), instructions = assistant prompt + facts sheet)`;
  - stores the answer on the question row;
  - EN or AR follows the question's language.
- **`bid_clarifications`:**
  - two `ask` calls (en, ar) with the facts sheet scoped to the bid, plus the bid letter;
  - the result goes to `run.result = {en, ar, model, drafted_at}`.
- **`bid_risk_check`:**
  - `extract` over contract/specification documents + the bid letter;
  - keys: `kind`, `severity`, `title`, `clause`, `exclusion`, `detail`;
  - findings of kind `exposure` on the bid, which need citations to both a tender document and the letter, otherwise they count as uncited;
  - then the checking pass.
- **`outlier_explain`:**
  - `extract` over specification documents + bid letters, with the list of open outlier findings by ID;
  - records `finding`, `explanation`;
  - stores `ai_note` and citations on the matching finding (unknown IDs are counted invalid).
- **Checking pass (`verify_findings`):**
  - one `extract` call per run, task `finding_verify`, keys `finding`, `verdict`, `reason`, given the candidate findings by ID and the cited documents;
  - only `supported` are stored;
  - a missing verdict counts as unsupported;
  - if the call itself fails, the run fails (`verify_failed`); nothing is stored unchecked.
- **`market_signals`:**
  - `research` with the material list and "Saudi Arabia, current prices, cite sources";
  - records `material`, `price_text`, plus web citations;
  - a signal without a URL citation is dropped.

### 5.5 Scans
- `bid-pdf` upload and document check no longer refuse a PDF without a text layer up front.
- The job looks at `result.verification`: with `quotes` and an empty-text page set, it fails `no_text_layer`; with `native`, it proceeds.

### 5.6 Cost estimate (`app/tenders/estimate.py`)
- **Tokens:** pages × 1,600 input tokens per page (a scan counts the same; a Claude PDF page is roughly that), plus the facts sheet's characters ÷ 3.5, plus prompt overhead.
- **Output:** a fixed allowance per kind.
- **Price:** the routed provider's model price from `pricing.py`; ×2 for kinds with the checking pass.
- The result is labelled "estimate".

### 5.7 Screens
- **Tender page, new tab "Assistant":**
  - a thread list and a question box;
  - answers with citations (the existing `CitationList`);
  - a "New thread" button and suggested questions.
- **Bids tab, per bid:**
  - "Check exclusions against the contract" (risk check);
  - "Draft clarifications" (EN/AR toggle, copy button).
- **Levelling/Findings:**
  - "Explain outliers" button;
  - the AI note shown under a finding, with the label and citations.
- **Findings:** the `exposure` kind with its filter; the run card shows "N findings dropped by the checking pass".
- **Rate library:** a "Web price signals" section, with a "Refresh from web" button, a link per signal and the date, plus the label.
- **Cost:** every AI button shows its estimate ("≈ $0.40").
- Arabic and English throughout.

## 6. Claude's calls (the owner can change these)
- The thresholds and caps above: 20 PDFs per question, 300 items in the facts sheet, 8 materials per web run, 1,600 tokens per page.
- The checking pass is always on for kinds that create findings. It roughly doubles their cost.
- The thread history sent per question is capped at the last 6 exchanges.
- Web search runs only when a person clicks; there is no schedule.
- Scripted demo answers for every new task, so the demo company shows all of it free.

## 7. Owner hand-offs
- A Claude key, routing `analysis` to Claude Opus 5.5, and an OK for paid runs. The estimate endpoint shows the cost first.
- Web search must be enabled for the key's organisation.
