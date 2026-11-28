# Plan 08: Any LLM Provider and Token Use — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let the platform owner connect any OpenAI-compatible AI provider beside Claude, route each AI job to a provider, keep cited answers trustworthy through quote-and-verify, and see token use and estimated cost.

**Architecture:** Providers, routing, company pins and accuracy results become platform tables. A new `OpenAICompatibleBackend` implements the existing `ModelBackend` interface; for cited jobs it sends page text and accepts only quotes it finds in the document. A `RoutingBackend` picks the provider per request from the task, with fallback, pins and the accuracy gate. Every call is recorded with provider, job and outcome, and a console screen reads those records.

**Tech Stack:** FastAPI, SQLAlchemy async, Alembic, `httpx`, `pypdf`, pytest; Next.js 15.5, next-intl, the UI kit in `frontend/components/ui/`, Vitest.

**Spec:** `docs/specs/2026-11-27-any-llm-and-token-use-design.md` (approved 2026-11-27).

## Global Constraints

- **Branch:** `any-llm-tokens` (cut from `redesign-dar`). Never push without the owner's OK. Never merge.
- **Staging:** `git add` named paths only; never `git add -A`. Do not run a formatter over directories.
- **Secrets:** never print, log or commit an API key or anything from `.env`. Logs and error bodies carry an error *type* only, never a provider's message, a request body or document text.
- **No paid calls in tests.** Every automated test uses a fake or a local stub server. The e2e suite keeps `BINA_AI_BACKEND=fake`.
- **`ClaudeBackend` is not changed** apart from what a task names.
- **Kinds:** `claude`, `openai_compatible`.
- **Jobs:** `questions`, `reading`, `drafting`, `links`. Task → job: `ask_document` → `questions`; `notice_register`, `letter_events` → `reading`; `notice_letter` → `drafting`; `pmo_link_match` → `links`. Cited jobs: `questions`, `reading`, `drafting`.
- **New error codes** (each with a sentence in `frontend/messages/en.json` and `ar.json` beside the existing AI codes): `answer_not_verified`, `scanned_needs_claude`, `provider_not_passed`, `provider_off`, `provider_in_use`, `invalid_provider_address`.
- **Quote-and-verify constants:** `MIN_QUOTE_CHARS = 20` (after normalisation), page tolerance ±1, `QV_PROMPT_VERSION = "1"`.
- **Addresses:** `https` required; `http` allowed only to `localhost`, `127.0.0.1`, `[::1]`, `host.docker.internal` and private ranges (10/8, 172.16/12, 192.168/16). Redirects are never followed.
- **Prices:** USD per million tokens, required on every provider, `0` allowed. Estimates are labelled "estimate".
- **Pinned company:** every job goes to its provider; no fallback; never another provider.
- **Fallback:** used only on a connection, server (5xx) or rate-limit failure of the primary. Never after a refusal or a failed verification.
- **Accuracy gate:** a non-Claude provider serves a cited job only with a passing result for that job at the current `QV_PROMPT_VERSION`; `drafting` requires a pass on `reading`.
- **Console access:** platform owner only (`Owner` dependency, `OwnerGate`).
- **UI:** the kit and tokens only (`frontend/tests/tokens.test.ts` rules apply); every visible string in both message files; RTL logical utilities; one `<h1>` per page.
- **Commands:** backend only through Docker: `bash <runner> python -m pytest -q -m "not live and not slow" [paths]`, `bash <runner> python -m mypy`, `bash <runner> python -m ruff check .`, `bash <runner> python -m ruff format --check .`, where `<runner>` is the controller's `test-in-docker.sh`. Frontend from `frontend/`: `pnpm test`, `pnpm typecheck`, `pnpm lint`.
- **Known local noise:** two demo tests fail on this laptop because the owner's demo company exists (`tests/demo/test_seed.py`, `tests/platform/test_cli.py`); a few `tests/pmo` tests are order-dependent in combined runs. Neither is a regression.
- **Commits** end with `Co-Authored-By: Claude Fable 5.2 <noreply@anthropic.com>`.

## Review Focus

1. **A quote that is a paraphrase, or real text cited two pages away.** The answer is refused with `answer_not_verified`; nothing partial is shown. (Tasks 3, 4)
2. **A provider that answers with malformed output, an empty body or HTML.** The call ends with an error code, no exception escapes, and tokens are recorded when the provider reported them. (Task 4)
3. **Arabic contracts.** A quote that differs from the page only in diacritics, tatweel, alef and yaa forms, or Arabic-Indic digits verifies; a different word does not. (Task 3)
4. **A pinned company whose provider is down or switched off mid-job.** The call fails closed with `provider_off` or `ai_unavailable`; no other provider is contacted. (Task 5)
5. **A provider error that echoes the key or the document.** Neither appears in logs, in the API response or in the stored job error. (Tasks 2, 4)

---

## File Structure

| Path | Responsibility |
|---|---|
| `backend/alembic/versions/0031_ai_providers.py` | Tables, columns, data move |
| `backend/app/platform/models.py` | `AiProvider`, `AiRouting`, `AiCompanyPin`, `AiEvalResult`; `AiUsage` columns |
| `backend/app/ai/jobs.py` | Jobs, task → job, cited jobs |
| `backend/app/ai/addresses.py` | Address rule |
| `backend/app/ai/pagetext.py` | Page text of a PDF |
| `backend/app/ai/verify.py` | Normalise and find a quote |
| `backend/app/ai/openai_backend.py` | The OpenAI-compatible connector |
| `backend/app/ai/router.py` | `RoutingBackend` |
| `backend/app/ai/gateway.py`, `usage.py`, `pricing.py` | Resolver, recording, prices |
| `backend/app/platform/ai_providers_api.py`, `ai_routing_api.py`, `ai_usage_api.py` | Console APIs |
| `backend/evals/providers.py`, `evals/run.py`, `evals/notices/run.py` | Accuracy runs against a provider |
| `frontend/app/[locale]/(portal)/platform/ai/{layout,page}.tsx`, `routing/page.tsx`, `usage/page.tsx` | Console |
| `frontend/components/platform/ai/*` | Console parts |
| `frontend/lib/platform-api.ts` | Client types and calls |

---

### Task 1: Tables, jobs and the data move

**Files:**
- Create: `backend/alembic/versions/0031_ai_providers.py`, `backend/app/ai/jobs.py`, `backend/tests/ai/test_jobs.py`, `backend/tests/platform/test_ai_migration.py`
- Modify: `backend/app/platform/models.py`

**Interfaces (produced):**

```python
# app/ai/jobs.py
Job = Literal["questions", "reading", "drafting", "links"]
JOBS: Final[tuple[Job, ...]]
CITED_JOBS: Final[frozenset[Job]]            # questions, reading, drafting
GATE_JOB: Final[dict[Job, Job]]              # drafting -> reading; others -> themselves
def job_of(task: str) -> Job                 # raises UnknownTask for a task not in the table

# app/platform/models.py
class AiProvider: id (uuid), name (unique), kind, base_url, model, api_key_encrypted, api_key_last4,
    price_in_usd, price_out_usd (Numeric(12,6)), context_tokens (int), confirmed_by, confirmed_at,
    enabled, created_at, updated_at, updated_by
class AiRouting: job (pk), primary_id (fk), fallback_id (fk, nullable)
class AiCompanyPin: tenant_id (pk), provider_id (fk)
class AiEvalResult: id, provider_id (fk, cascade), model, job, prompt_version, score (Numeric(5,4)),
    passed (bool), detail (JSONB), ran_at
class AiUsage: + provider (Text), job (Text), outcome (Text)
```

- Migration: creates the tables; adds the three `ai_usage` columns; inserts one `AiProvider` named `Claude` (kind `claude`) from `platform_settings` row 1 (model, encrypted key, last4, `enabled`, prices from `pricing.PRICES` for that model, `context_tokens` 200000, `confirmed_by` `migration`); inserts four `AiRouting` rows with that provider as primary; sets `ai_usage.provider = 'Claude'`, `job` from the task table (`questions` for an unknown task), `outcome = 'answered'`. `platform_settings` keeps `enabled` and `monthly_cap_usd`; its `provider`, `model` and key columns stay but are no longer read. Downgrade drops what it added.

- [ ] **Step 1: Write the failing tests.** `test_jobs.py`: each task in Global Constraints maps to its job; `job_of("nope")` raises `UnknownTask`; a scan of `backend/app` (outside `app/ai`) for `task="..."` literals finds no task missing from the table. `test_ai_migration.py`: after `alembic upgrade head` on a database with a key and two usage rows, there is one provider `Claude` with the same model and key bytes, four routing rows, and the usage rows carry `provider`, `job`, `outcome`; `downgrade -1` then `upgrade head` succeeds.
- [ ] **Step 2: Run** `bash <runner> python -m pytest -q tests/ai/test_jobs.py tests/platform/test_ai_migration.py`. Expect FAIL.
- [ ] **Step 3: Implement** `jobs.py`, the models and the migration.
- [ ] **Step 4: Run** the tests, `mypy`, `ruff check`. Expect PASS.
- [ ] **Step 5: Commit** `feat(ai): provider, routing and result tables; jobs`.

### Task 2: Providers API

**Files:**
- Create: `backend/app/ai/addresses.py`, `backend/app/platform/ai_providers_api.py`, `backend/tests/ai/test_addresses.py`, `backend/tests/platform/test_ai_providers_api.py`
- Modify: `backend/app/platform/ai_settings_api.py`, `backend/app/main.py` (router), `backend/tests/platform/` tests of the old settings shape

**Interfaces:**

```python
# app/ai/addresses.py
def check_address(base_url: str) -> str | None   # None when allowed, else "invalid_provider_address"

# routes, all Owner only, prefix /platform/ai
GET    /providers                -> list[ProviderView]
POST   /providers  ProviderIn    -> ProviderView (201)
PUT    /providers/{id} ProviderChange -> ProviderView
DELETE /providers/{id}           -> 204, or 409 {"code": "provider_in_use"}
POST   /providers/test  ProviderTestIn (either {"id"} or draft fields with a typed key) -> AiTestResult
ProviderView: id, name, kind, base_url, model, key_set, key_masked, price_in_usd, price_out_usd,
    context_tokens, confirmed_by, confirmed_at, enabled, in_use (routing or a pin refers to it),
    results: list[{job, passed, score, ran_at, prompt_version, current: bool}]
GET/PUT /platform/ai  -> AiSettingsView reduced to: enabled, monthly_cap_usd, month_spend_usd, status
```

- Rules: `name` unique; `kind` one of the two; `base_url` required for `openai_compatible` and checked with `check_address`; `claude` rows accept only an `sk-ant-` key (existing `looks_like_key`); other keys are printable ASCII without spaces, 1–512 characters, optional; prices and `context_tokens` required and non-negative; `enabled` may be set true only when the confirmation is ticked (`confirmed: true` in the body stores the actor and the time); changing `model` deletes that provider's `AiEvalResult` rows; switching off a provider that is in use requires `force: true`, otherwise 409 `provider_in_use`; every change records a platform event with field names only.
- `test`: for `claude` uses `ClaudeBackend.ping`; for `openai_compatible` calls `OpenAICompatibleBackend.ping` (Task 4 — until then the route returns `not_implemented` for that kind and its test is marked to be completed in Task 4).

- [ ] **Step 1: Write the failing tests.** `test_addresses.py`: `https://api.x.ai/v1` allowed; `http://localhost:11434/v1`, `http://host.docker.internal:11434/v1`, `http://192.168.1.5/v1` allowed; `http://api.x.ai/v1`, `ftp://x`, `https://`, `http://8.8.8.8/v1` and a URL with credentials (`https://u:p@x/v1`) refused. `test_ai_providers_api.py`: a non-owner gets 403 on every route; create, list, edit, delete; the response never contains the key, only the mask; a second provider with the same name is 409; `enabled: true` without `confirmed` is 422; a model change clears results; deleting or switching off the routed provider is 409 `provider_in_use`; the platform event's payload holds no value of any field; `GET /platform/ai` returns the reduced shape.
- [ ] **Step 2: Run** those tests. Expect FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the tests, `mypy`, `ruff check`. Expect PASS.
- [ ] **Step 5: Commit** `feat(ai): providers API with address and confirmation rules`.

### Task 3: Page text and quote verification

**Files:**
- Create: `backend/app/ai/pagetext.py`, `backend/app/ai/verify.py`, `backend/tests/ai/test_pagetext.py`, `backend/tests/ai/test_verify.py`

**Interfaces:**

```python
# pagetext.py
def page_texts(pdf_bytes: bytes) -> list[str]            # one string per page, "" for a page without text
def all_pages_have_text(pages: list[str]) -> bool        # False when any page is blank after stripping

# verify.py
MIN_QUOTE_CHARS: Final = 20
def normalise(text: str) -> str
def find_quote(quote: str, pages: list[str], page: int) -> tuple[int, int] | None
#   page is 1-based; searches page-1, page, page+1 (within range); returns the (start_page, end_page)
#   where the normalised quote was found, a quote may run across two neighbouring pages; None when
#   it is not found or is shorter than MIN_QUOTE_CHARS after normalisation
```

`normalise`: Unicode NFKC; lower-case; collapse all whitespace to one space; join a word split by a hyphen at a line break; map curly quotes and dashes to plain ones; remove Arabic diacritics (U+064B–U+0652, U+0670) and tatweel (U+0640); map `أ إ آ ٱ` → `ا`, `ى` → `ي`, `ة` → `ه`; map Arabic-Indic and Eastern Arabic digits to ASCII digits.

- [ ] **Step 1: Write the failing tests.** `test_verify.py`: an exact quote on its page is found; the same quote cited one page off is found and two pages off is not; extra spaces, a line-break hyphen and curly quotes do not prevent a match; an Arabic quote differing only in diacritics, tatweel, alef and yaa forms and digit style is found, and one with a different word is not; a 19-character quote is rejected; a paraphrase is not found; a quote that starts at the end of one page and ends on the next returns both pages; page numbers out of range return `None`. `test_pagetext.py`: a generated two-page text PDF gives two strings; a PDF with one image-only page gives `""` for it and `all_pages_have_text` is false.
- [ ] **Step 2: Run** those tests. Expect FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the tests, `mypy`, `ruff check`. Expect PASS.
- [ ] **Step 5: Commit** `feat(ai): page text and quote verification`.

### Task 4: The OpenAI-compatible connector

**Files:**
- Create: `backend/app/ai/openai_backend.py`, `backend/tests/ai/test_openai_backend.py`, `backend/tests/ai/stub_provider.py`
- Modify: `backend/app/ai/types.py`, `backend/app/platform/ai_providers_api.py` (the `test` route for this kind)

**Interfaces:**

```python
# types.py: AskResult, ExtractResult gain
verification: Literal["native", "quotes"] | None = None   # ClaudeBackend sets "native"

# openai_backend.py
QV_PROMPT_VERSION: Final = "1"
class OpenAICompatibleBackend:   # implements ModelBackend
    def __init__(self, *, base_url: str, api_key: str | None, model: str, context_tokens: int,
                 transport: httpx.AsyncBaseTransport | None = None) -> None
    async def ping(self) -> str | None            # None, or an error type
    async def aclose(self) -> None
```

- Wire: `POST {base_url}/chat/completions` with `model`, `messages` (one `system`, one `user`), `stream: false`; `Authorization: Bearer <key>` when a key is set; `follow_redirects=False`; timeouts in line with `ClaudeBackend`. Tokens from `usage.prompt_tokens` and `usage.completion_tokens`; when absent, `0` and a warning that names no content.
- `match`: the same item lists and output format `ClaudeBackend.match` uses, parsed with the same `_matched_pairs`.
- Cited calls (`ask`, `extract`): documents are sent as text, each page wrapped as `[[doc N page P]] … [[end]]`. The instructions (the caller's, plus a fixed quote-and-verify block) require, after each answer paragraph or inside each `@@record`, one line per supporting quote: `@@quote <doc N> <page P> <exact text copied from the page>`. The model is told that statements without a quote will be discarded.
  - `ask`: the answer is split into parts at blank lines; each part's `@@quote` lines are verified with `find_quote`; verified quotes become `Citation`s. If any part has no verified quote the result is `status="error"`, `error_code="answer_not_verified"`, no parts. A reply that is exactly a refusal sentence defined in the block gives `status="refused"`.
  - `extract`: records parsed with the existing `parse_records` (the `@@quote` lines removed first); a record keeps only verified quotes as citations; a record with none adds to `uncited_count`. When `req.documents` holds more than one document, one call per document and the records merged in document order, stopping at `max_records`.
  - Before any call: if `all_pages_have_text` is false for a document, return `error_code="scanned_needs_claude"` with zero tokens. If the estimated input (characters / 3) exceeds `context_tokens`, return `document_too_large`.
  - `finish_reason` other than `stop` → `answer_cut_off`. HTTP 401/403/404 → `ai_unavailable` with the type logged; 429 and 5xx and connection errors → `ai_unavailable` and the result marked `retryable` (a private attribute the router reads); a body that is not the expected JSON → `ai_unavailable`.
  - `verification="quotes"` on every answered or done result.
- Nothing from a response body or a request is logged; only status code and error type.

- [ ] **Step 1: Write the failing tests** with `httpx.MockTransport` (`stub_provider.py` builds canned replies): `ping` ok, 401 → `authentication_error`, connection error → `connection_error`; `match` returns the same pairs as the Claude parser for the same text; `ask` with correct quotes returns parts with `Citation` pages and `verification == "quotes"`; `ask` with one part whose quote is invented → `answer_not_verified`, no parts, tokens kept; a quote two pages off → not verified; `extract` drops the unquoted record and counts it; two documents make two calls and merge; a scanned document makes no call; an oversized document makes no call; `finish_reason: "length"` → `answer_cut_off`; replies of `""`, `"<html>"`, `{}` and a body without `choices` → `ai_unavailable` without raising; a 302 reply is not followed; a 500 whose body contains the request's `Authorization` value and a document sentence leaves neither in `caplog` nor in the result; the request carries no document bytes, only text.
- [ ] **Step 2: Run** `bash <runner> python -m pytest -q tests/ai/test_openai_backend.py`. Expect FAIL.
- [ ] **Step 3: Implement.** Complete the providers `test` route and its test.
- [ ] **Step 4: Run** the tests, `mypy`, `ruff check`. Expect PASS.
- [ ] **Step 5: Commit** `feat(ai): OpenAI-compatible connector with quote-and-verify`.

### Task 5: Routing, pins, the gate and recording

**Files:**
- Create: `backend/app/ai/router.py`, `backend/tests/ai/test_router.py`
- Modify: `backend/app/ai/gateway.py`, `backend/app/ai/usage.py`, `backend/app/ai/pricing.py`, `backend/app/ai/unavailable.py`, `backend/tests/ai/test_gateway*.py`, `backend/tests/ai/test_usage*.py`

**Interfaces:**

```python
# router.py
class RoutingBackend:            # implements ModelBackend; one per (process, tenant) call
    def __init__(self, tenant_id: UUID, clients: ProviderClients) -> None
class ProviderClients:           # caches backends per (provider id, key fingerprint, model, base_url); aclose()
    async def backend_for(self, provider: AiProvider) -> ModelBackend

# usage.py
async def record_usage(session, tenant_id, task, *, provider: str, model: str, in_tokens: int,
                       out_tokens: int, outcome: str, price_in: Decimal, price_out: Decimal) -> None
# pricing.py
def estimate_usd(price_in: Decimal, price_out: Decimal, in_tokens: int, out_tokens: int) -> Decimal
def claude_default_prices(model: str) -> tuple[Decimal, Decimal]   # today's table, highest price when unknown
```

- Each call: read settings, routing, the pin and the providers in one short transaction, then decide:
  1. master switch off → `ai_off`; cap reached → `spend_cap_reached` (as today).
  2. `job = job_of(req.task)`; an unknown task fails closed with `ai_unavailable`.
  3. Pinned company → its provider only. Otherwise primary, then fallback.
  4. A provider that is off → `provider_off` (for a pinned company and for a primary with no fallback); otherwise skip to the fallback.
  5. Cited job on an `openai_compatible` provider without a current pass on `GATE_JOB[job]` → `provider_not_passed` (pinned) or skip to the fallback; none left → `provider_not_passed`.
  6. Call. `scanned_needs_claude` from a non-pinned primary retries on the first enabled `claude` provider among primary and fallback; for a pinned company it is returned.
  7. A `retryable` failure of the primary goes to the fallback once. A refusal, `answer_not_verified`, `answer_cut_off` or `document_too_large` does not.
- Every attempt that reached a provider is recorded with that provider's name, the model that answered, tokens, and outcome `answered` | `refused` | `error` | `not_verified`, priced with the provider's prices.
- `SettingsBackends.for_tenant` returns `RoutingBackend` for every non-demo company. In `claude` fixed mode calls are also recorded (provider `Claude`, default prices); `fake` records nothing.
- `outcome` and `provider` reach the features: `AskResult`/`ExtractResult`/`MatchResult` gain `provider: str | None`.

- [ ] **Step 1: Write the failing tests** (two stub backends, in-memory rows): each job goes to its primary; a retryable failure goes to the fallback and both attempts are recorded; a refusal does not fall back; a cited job on a provider with no pass, an old `prompt_version`, or a pass for another model is skipped; `drafting` accepts a `reading` pass; a pinned company never reaches another provider when its provider is down, off, not passed, or returns `scanned_needs_claude`; a non-pinned scanned document goes to Claude; the cap counts both providers' estimates; a free provider (`0` prices) records `0`; `not_verified` is recorded and counted; the demo company still gets the scripted backend; the master switch off refuses before any provider is read; `claude` fixed mode records a row.
- [ ] **Step 2: Run** `bash <runner> python -m pytest -q tests/ai`. Expect FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `tests/ai tests/qa tests/notices tests/pmo tests/platform`, `mypy`, `ruff check`. Expect PASS.
- [ ] **Step 5: Commit** `feat(ai): routing by job with fallback, pins, accuracy gate and usage records`.

### Task 6: Routing API and where an answer came from

**Files:**
- Create: `backend/app/platform/ai_routing_api.py`, `backend/tests/platform/test_ai_routing_api.py`
- Modify: `backend/app/qa/service.py` and `models.py`, `backend/app/notices/{register,letters,drafting}.py` and their models, one Alembic migration `0032_answer_source.py`, their API views and tests

**Interfaces:**

```python
GET /platform/ai/routing -> RoutingView { jobs: {job: {primary_id, fallback_id, cited: bool}},
                                          pins: [{tenant_id, tenant_name, provider_id}],
                                          companies: [{tenant_id, name}] }
PUT /platform/ai/routing  RoutingChange  -> RoutingView
```

- Rules: a primary is required for every job; a provider chosen for a cited job must be `claude` or hold a current pass (else 422 `provider_not_passed`); primary and fallback differ; a pin's provider must be enabled; the demo company cannot be pinned; changes record a platform event.
- The question, the register read, the letter read and the draft each store `ai_provider` (Text, nullable) and `ai_verification` (`native` | `quotes`, nullable) from the result, and their API views return them.

- [ ] **Step 1: Write the failing tests:** non-owner 403; set and read routing; a not-passed provider on a cited job is 422; equal primary and fallback is 422; pin, re-pin and unpin a company; the demo company cannot be pinned; a question answered through a stub `openai_compatible` provider returns `ai_provider` and `ai_verification == "quotes"`, and one answered by Claude returns `native`.
- [ ] **Step 2: Run** those tests. Expect FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the tests, `mypy`, `ruff check`. Expect PASS.
- [ ] **Step 5: Commit** `feat(ai): routing API; answers record their provider`.

### Task 7: Accuracy runs against a provider

**Files:**
- Create: `backend/evals/providers.py`, `backend/tests/evals/test_provider_runs.py`
- Modify: `backend/evals/run.py`, `backend/evals/notices/run.py`, `backend/evals/pmo/run.py`, `backend/evals/README.md`

**Interfaces:**

```python
# evals/providers.py
async def provider_backend(name: str) -> tuple[AiProvider, ModelBackend]      # direct, no routing, no cap
async def record_result(provider: AiProvider, job: Job, score: Decimal, passed: bool, detail: dict) -> None
def estimate_run_usd(provider: AiProvider, input_tokens: int, output_tokens: int) -> Decimal
```

- `python -m evals.run --provider <name>`: runs the questions set; pass = pass rate ≥ `--min-pass` (0.95); records job `questions`.
- `python -m evals.notices.run --provider <name>`: pass = duty recall ≥ `--min-recall` (0.95) **and** duty precision ≥ `--min-precision` (new, default 0.95); records job `reading`.
- `python -m evals.pmo.run --provider <name>`: records job `links` with `passed = True` and the measured figures in `detail` (no pass mark).
- With `--provider` the command prints the provider, model, prices and an estimated cost from the set's size, then asks `Continue? [y/N]` unless `--yes` is given. `--backend fake|claude` keeps working and records nothing.
- A result stores `QV_PROMPT_VERSION`.

- [ ] **Step 1: Write the failing tests** (stub provider rows, fake backends injected): a passing questions run stores a passed result with the prompt version; a run at 0.90 stores a failed one; the notices run fails on precision 0.90 even with recall 1.0; without `--yes` and with `n` on stdin nothing runs and nothing is stored; `--backend fake` stores nothing; an unknown provider name exits 2.
- [ ] **Step 2: Run** `bash <runner> python -m pytest -q tests/evals`. Expect FAIL.
- [ ] **Step 3: Implement.** Document the commands and the cost warning in `evals/README.md`.
- [ ] **Step 4: Run** the tests, `mypy`, `ruff check`. Expect PASS.
- [ ] **Step 5: Commit** `feat(evals): accuracy runs against a provider, with stored results`.

### Task 8: Token use API

**Files:**
- Create: `backend/app/platform/ai_usage_api.py`, `backend/tests/platform/test_ai_usage_api.py`

**Interfaces:**

```python
GET /platform/ai/usage?month=YYYY-MM&tenant_id=&job=&provider=&group=day|company|job|provider
  -> UsageView { month, totals: Totals, rows: [{key, label, **Totals}] }
GET /platform/ai/usage/calls?month=&tenant_id=&job=&provider=&limit=50&offset=0
  -> CallsView { total, items: [{at, tenant_id, tenant_name, job, task, provider, model,
                                 input_tokens, output_tokens, usd_estimate, outcome}] }
Totals: calls, input_tokens, output_tokens, total_tokens, usd_estimate
```

- `month` defaults to the current month (UTC); `group=provider` keys on provider and model together; rows sorted by `usd_estimate` descending, days ascending; `limit` at most 200.

- [ ] **Step 1: Write the failing tests:** non-owner 403; totals equal a direct `sum()` over the seeded rows for each filter; each `group`; month boundaries in UTC; an empty month gives zero totals and no rows; calls paging and order (newest first); a company name is shown, and a deleted company's rows still appear with its id.
- [ ] **Step 2: Run** those tests. Expect FAIL.
- [ ] **Step 3: Implement** with grouped SQL (no per-row Python loops).
- [ ] **Step 4: Run** the tests, `mypy`, `ruff check`. Expect PASS.
- [ ] **Step 5: Commit** `feat(ai): token use API`.

### Task 9: Console — providers

**Files:**
- Create: `frontend/app/[locale]/(portal)/platform/ai/layout.tsx`, `frontend/components/platform/ai/{ProviderList,ProviderForm,AccuracyResults}.tsx`, `frontend/tests/platform-ai-providers.test.tsx`
- Modify: `frontend/app/[locale]/(portal)/platform/ai/page.tsx`, `frontend/lib/platform-api.ts`, `frontend/messages/{en,ar}.json`, `frontend/tests/platform.test.tsx`

**Interfaces:**
- `platform-api.ts`: `Provider`, `ProviderIn`, `ProviderChange`, `listProviders`, `createProvider`, `updateProvider`, `deleteProvider`, `testProvider`; `AiSettings` reduced to `enabled`, `monthly_cap_usd`, `month_spend_usd`, `status`. `PROVIDER_PRESETS`: OpenAI `https://api.openai.com/v1`, OpenRouter `https://openrouter.ai/api/v1`, Groq `https://api.groq.com/openai/v1`, Mistral `https://api.mistral.ai/v1`, Gemini `https://generativelanguage.googleapis.com/v1beta/openai`, Ollama (local) `http://host.docker.internal:11434/v1`.
- `layout.tsx`: `OwnerGate`, `PageHeader` "AI settings", `LinkTabs` Providers (`/platform/ai`), Routing (`/platform/ai/routing`), Token use (`/platform/ai/usage`), and the master switch, the monthly cap and "estimated spend this month" in one card above the tabs' content.
- Providers page: a `DataTable` (Name, Kind, Model, Key (masked), Price in / out, Accuracy, On) with Edit, Test and Delete; "Add provider" opens `ProviderForm` (`Field`s; preset picker fills the address; the key field is `type="password"`, never shows a stored key, and has "Remove key"; the confirmation tick box with its full sentence; Save is `brass`). `AccuracyResults` lists each job's result with its date and "Small synthetic test: a minimum, not proof on real contracts."

- [ ] **Step 1: Write the failing tests:** the table lists providers with masked keys; choosing the Groq preset fills its address; saving sends the typed key once and the field is empty afterwards; "On" cannot be ticked until the confirmation is ticked; an `invalid_provider_address` answer shows its sentence beside the address field (`aria-invalid`, `role="alert"`); Delete on an in-use provider shows the `provider_in_use` sentence; Test shows ok or the error type's sentence; a provider with a failed result shows "Not passed" as words, not colour alone; the page has one `<h1>`; a non-owner sees the gate.
- [ ] **Step 2: Run** `pnpm test tests/platform-ai-providers.test.tsx`. Expect FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `pnpm test`, `pnpm typecheck`, `pnpm lint`. Expect PASS.
- [ ] **Step 5: Commit** `feat(console): AI providers`.

### Task 10: Console — routing and pins

**Files:**
- Create: `frontend/app/[locale]/(portal)/platform/ai/routing/page.tsx`, `frontend/components/platform/ai/{JobRouting,CompanyPins}.tsx`, `frontend/tests/platform-ai-routing.test.tsx`
- Modify: `frontend/lib/platform-api.ts`, `frontend/messages/{en,ar}.json`

**Interfaces:** `Routing`, `getRouting`, `putRouting` in `platform-api.ts`.
- `JobRouting`: one row per job (name, one-line description, "Cited" pill on the three cited jobs), a primary select and a fallback select ("None" allowed). A provider that may not serve a cited job is listed disabled with the reason "Not passed the accuracy test". Save is `brass`.
- `CompanyPins`: a table of pinned companies with their provider, "Pin a company" (company select, provider select), Unpin with a `dark` confirm, and the sentence "A pinned company's AI work goes only to this provider. There is no fallback."

- [ ] **Step 1: Write the failing tests:** the four jobs render with their current choices; a not-passed provider is disabled in the cited jobs' selects and enabled for Link suggestions; choosing the same provider as primary and fallback shows a validation sentence and does not save; saving sends the changed job only with the full routing; pin and unpin call the API and update the table; a `provider_not_passed` answer shows its sentence.
- [ ] **Step 2: Run** `pnpm test tests/platform-ai-routing.test.tsx`. Expect FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `pnpm test`, `pnpm typecheck`, `pnpm lint`. Expect PASS.
- [ ] **Step 5: Commit** `feat(console): AI routing and company pins`.

### Task 11: Console — token use

**Files:**
- Create: `frontend/app/[locale]/(portal)/platform/ai/usage/page.tsx`, `frontend/components/platform/ai/{UsageFilters,UsageTable,UsageCalls}.tsx`, `frontend/tests/platform-ai-usage.test.tsx`
- Modify: `frontend/lib/platform-api.ts`, `frontend/messages/{en,ar}.json`

**Interfaces:** `Usage`, `UsageCalls`, `getUsage`, `getUsageCalls` in `platform-api.ts`.
- Filters (month, company, job, provider) live in the URL through `useQueryState`. A `Segmented` switches the view: By day, By company, By job, By provider, Calls.
- Four `KpiCard`s: Calls, Tokens in, Tokens out, Estimated cost (USD). Tables through `DataTable` with a totals footer; numbers `tabular-nums`, grouped with the locale's separators; cost to four decimals with the word "estimate" in the column header. Calls view pages with the kit pager. Empty month → `EmptyState`.

- [ ] **Step 1: Write the failing tests:** totals cards show the API totals; each view requests its `group` and renders its rows; the footer equals the totals; changing a filter updates the URL and the request; the Calls view pages; an outcome of `not_verified` reads "Not verified" in words; an empty month shows the empty state; Arabic renders with the same figures.
- [ ] **Step 2: Run** `pnpm test tests/platform-ai-usage.test.tsx`. Expect FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `pnpm test`, `pnpm typecheck`, `pnpm lint`. Expect PASS.
- [ ] **Step 5: Commit** `feat(console): token use screen`.

### Task 12: Show where an answer came from, and the new reasons

**Files:**
- Modify: `frontend/components/documents/{AskPanel,CitationList}.tsx`, the register, letter and draft components that show a read's status, `frontend/lib/api.ts` / `notices-api.ts` types, `frontend/messages/{en,ar}.json`, their tests

- An answer or read with `ai_verification == "quotes"` shows a grey `Pill` "Verified quotes · <provider>" beside its citations; `native` shows nothing new.
- The four new failure codes (`answer_not_verified`, `scanned_needs_claude`, `provider_not_passed`, `provider_off`) show their sentences wherever AI failure codes are shown today (question, register read, letter read, draft, link proposals).

- [ ] **Step 1: Write the failing tests:** a quotes-verified answer shows the pill with the provider's name; a native one does not; each new code renders its sentence in English and Arabic in the question panel and the register read status.
- [ ] **Step 2: Run** the affected test files. Expect FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `pnpm test`, `pnpm typecheck`, `pnpm lint`. Expect PASS.
- [ ] **Step 5: Commit** `feat(ui): verified-quotes label and the new AI reasons`.

---

## Done means

- All twelve tasks reviewed; the backend suite (apart from the known local noise), `mypy`, `ruff`, `pnpm test`, `pnpm typecheck` and `pnpm lint` are green on `any-llm-tokens`.
- A second provider can be added, tested, priced and routed to Link suggestions with no code change.
- With a stub provider holding a pass, the three cited jobs work through quote-and-verify and an invented quote is refused.
- A pinned company's calls reach only its provider.
- The token screen's totals equal a direct sum of `ai_usage`.
- Owner hand-offs in the final report: a real provider and key to try, the paid accuracy run on it (needs the owner's OK), native Arabic review of the new strings, and the merge decision.
