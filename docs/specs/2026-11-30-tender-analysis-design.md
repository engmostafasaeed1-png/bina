# Tender analysis for developers — Design

Date: 2026-11-30 · Status: owner asked for the complete module ("using complex model for AI to get detailed analysis according to history and market prices"); Claude's calls in §6 · Licence module: `tender_analysis` (the key already exists)

## 1. Intent and why

Saudi developers tender every package. Two stages carry real money and risk:

1. **Before issue:** the tender package (contract, specs, BOQ, drawings list) has gaps and conflicts. These later become contractor claims.
2. **After bids arrive:** a commercial team compares 3–8 priced BOQs by hand in Excel. Missing rates, arithmetic errors, unbalanced (front-loaded) pricing, rates far from what the developer paid before, and qualifications hidden in cover letters are easy to miss.

The module does both. A deep AI model reads and explains, and plain rules compute every number, so every flag can be checked.

## 2. Goals, non-goals, anti-goals

**Goals**
- **A tender per project:** documents, a BOQ (imported from Excel or CSV, English or Arabic headers), bidders, and bids (each bidder's priced BOQ plus its letter or qualifications PDF).
- **Pre-issue check (AI):** findings of kind `gap`, `conflict` or `risk_clause`, each with a severity, an explanation and a quoted source.
- **Bid levelling (rules):** a line-by-line table with every bidder's rate per item. The rules flag:
  - a missing rate;
  - an arithmetic error;
  - an outlier against the median of the bidders;
  - an outlier against the benchmark;
  - unbalanced pricing by section.

  The table also shows totals and corrected totals.
- **Benchmarks:** each item compares against the company's **rate library**, which has three sources, always labelled:
  - `history`: the awarded rates of past tenders, added automatically on award;
  - `market`: price lists the company uploads, such as a QS or consultant price book or supplier quotes;
  - `ai_estimate`: the model's estimate, shown only as an estimate with a "not a market price" label, and never used for a flag.
- **Bid analysis (AI, deep model):** for each bid, the AI produces:
  - its deviations and qualifications, quoted from the bidder's documents;
  - matches of BOQ items to library items where codes differ, which a person confirms;
  - a risk narrative.

  For the tender as a whole, it drafts an award recommendation that cites the rule figures. A person decides.
- **Scoring:** commercial and technical weights (default 70/30). The technical score is entered by people; commercial scores come from corrected totals. The bidders are ranked.
- **Screens:**
  - a project tool "Tenders" with a list and charts;
  - a tender page with tabs: Documents & check, BOQ, Bids, Levelling, Findings, Recommendation;
  - a company "Rate library" screen.
- Arabic and English throughout; Hijri dates beside Gregorian.

**Non-goals (this round)**
- A live feed of external market prices. There is no reliable Saudi API; prices come in as uploads.
- Reading drawings.
- e-Tendering: issuing to bidders, a bidder portal, sealed bids.
- Automatic award.

**Anti-goals**
- Presenting an AI number as a market price.
- A flag no one can trace: every flag shows its rule and its figures.
- Saying a bidder "should" win. It is a recommendation for people to decide, and it says so.

## 3. Constraints
- AI only through the existing gateway, with new jobs routed per job.
  - The platform owner routes the job **`analysis`** to the deep model (Claude Opus 5.5) in the AI console.
  - Paid calls need the owner's OK.
  - The demo tenant uses the scripted backend.
- Tenant tables use row-level security, like other tenant data.
- Excel and CSV go through the existing reader (`pmo/sources/tabular.py`, openpyxl in read-only mode) and its size limits.
- No new third-party libraries.

## 4. Approaches
- **A. Rules for numbers, the deep model for reading and judgement (chosen).** Every figure is reproducible, and the model explains, matches and drafts with citations. It costs one deep-model call per document set or bid, run as background jobs.
- **B. The model does the whole comparison.** This was rejected: the numbers can't be reproduced, a long BOQ costs a lot, and no one can check a flag.
- **C. Rules only.** This was rejected: it misses qualifications, scope gaps and clause risk, which is where the owner wants depth.

## 5. Design

### 5.1 Data (one migration, row-level security on every table)
- **`tenders`:** project, title, `status` ∈ {draft, issued, evaluating, awarded, cancelled}, `currency`, `commercial_weight` (default 70), `awarded_bidder_id`, timestamps.
- **`tender_documents`:** tender, document (the existing documents table), `role` ∈ {contract, specification, boq, drawings_list, addendum, other}.
- **`boq_items`:**
  - tender, `seq`, `ref`, `section`, `description`, `unit`, `quantity` (numeric);
  - `library_item_id` (the confirmed benchmark, nullable).
- **`bidders`:** tender, `name`, `technical_score` (0–100, nullable).
- **`bids`:** bidder (one bid each), `submitted_on`, `source_filename`, `stated_total`, `currency`.
- **`bid_rates`:** bid, boq_item, `rate`, `amount`, `note`. A rate is null when missing.
- **`tender_findings`:**
  - tender, bid (nullable), boq_item (nullable);
  - `kind` ∈ {gap, conflict, risk_clause, missing_rate, arithmetic, outlier_bidders, outlier_benchmark, unbalanced, deviation, qualification};
  - `severity` ∈ {high, medium, low};
  - `source` ∈ {rule, ai};
  - `title`, `detail`, `figures` (JSON), `citations` (JSON);
  - `status` ∈ {open, accepted, dismissed}.
- **`rate_library_items`** (company level):
  - `code`, `description`, `unit`, `rate`, `currency`;
  - `source` ∈ {history, market, ai_estimate}, `source_ref`, `as_of`, `region`.
- **`tender_match_proposals`** (AI matches waiting for a person): boq_item, library item, `confidence`, `status`.

### 5.2 Rules (`app/tenders/rules.py`, pure functions, fully unit-tested)
- **missing_rate:** the bid has no rate for an item with a quantity above 0.
- **arithmetic:** |quantity × rate − amount| > max(1, 0.5% of the amount). The corrected amount is quantity × rate.
- **outlier_bidders:** an item with at least 3 rates is flagged when a rate is more than 30% above or below the item's median.
  - high above 60%;
  - medium from 30% to 60%.
- **outlier_benchmark:** a rate more than 25% from the confirmed benchmark (history or market only).
  - high above 50%;
  - medium from 25% to 50%.
- **unbalanced:** per section, the bid's section total is divided by the median section total. A bid is flagged when the first sections by `seq` have a ratio above 1.25 and later sections are below 0.85, or the reverse. Medium severity.
- **Totals:** stated, computed and corrected. Commercial score = 100 × lowest corrected total ÷ this bid's corrected total.
- **Overall:** weighted score = commercial × w + technical × (1 − w). It is null until the technical score is entered.

Running the rules is quick, synchronous and idempotent: rule findings are replaced on each run, and people's accept or dismiss decisions are kept, matched by key.

### 5.3 AI jobs (worker jobs; the module is `tender_analysis`; the gateway job is `analysis`)
- **`tender_check`:** reads the tender's documents and the BOQ text. It returns gap, conflict and risk_clause findings with citations to page and quote. The prompt is written for the developer's side, Saudi practice and FIDIC with Saudi amendments.
- **`bid_analysis`:** for one bid, it reads the bidder's letter and qualifications and returns `deviation` and `qualification` findings with citations. It also proposes library matches for unmatched items, with a confidence, as proposals only. It may add an `ai_estimate` per item, stored labelled as an estimate.
- **`tender_recommendation`:** from the rule results and the scores, it drafts an award recommendation in English and Arabic. Every figure comes from the stored results, and the draft says the decision is the committee's.
- The scripted demo backend answers all three for the demo tenant.

### 5.4 History
When a tender's status becomes `awarded`, each priced item of the winning bid is added to the rate library as `history`. The `source_ref` is the tender title and project, and `as_of` is the award date. This is idempotent.

### 5.5 Screens
- **Project tool "Tenders":**
  - the list (status, bidders, lowest corrected total, open high findings), with saved views;
  - a summary strip and a chart panel: by status, and findings by kind.
- **The tender page** has six tabs:
  1. **Documents & check:** attach documents with their roles, run the check, see the findings.
  2. **BOQ:** import, then the item table with its benchmark.
  3. **Bids:** add a bidder, upload the priced BOQ and the letter, see the import report.
  4. **Levelling:**
     - an items × bidders table, coloured by flag, with the median, the benchmark and the source label per item;
     - totals rows (stated, corrected);
     - charts: corrected totals by bidder, section index by bidder (stacked), findings by bidder.
  5. **Findings:** filterable, with accept or dismiss and their citations.
  6. **Recommendation:** weights, technical score entry, ranking, the AI draft, and Award, which sets `awarded` and feeds history.
- **Rate library (company level, under Administration):** a list with source labels, an Excel or CSV market upload, and the history entries.

## 6. Claude's calls (the owner can change these)
- The rule thresholds are the ones in 5.2.
- The weights default to 70/30, editable per tender.
- Market prices come only from uploads. AI estimates are shown labelled and never drive a flag.
- The deep model is routed through the existing AI console job `analysis`, with Claude Opus 5.5 recommended.
- The module lives in each project as a "Tenders" tool. The rate library is company-wide.
- The claims build (Plan 10) stays paused on branch `developer-first`.

## 7. Owner hand-offs
- A Claude key, and an OK for paid deep-model runs. The cost per tender will be quoted from token counts before any run.
- A sample real tender (BOQ plus 2–3 priced bids) and a price book, if one is available, to tune the import and the thresholds.
- A native Arabic review.
