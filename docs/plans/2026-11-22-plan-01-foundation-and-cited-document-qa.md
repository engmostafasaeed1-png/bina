# Plan 01 — Foundation and Cited Document Q&A Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A running, tested platform skeleton where a contractor user signs in, uploads a contract PDF, asks a question in Arabic or English, and gets an answer from Claude with page-level source citations — inside the construction-identity portal, isolated per tenant, fully audited, with an accuracy evaluation harness in CI.

**Architecture:** Python FastAPI backend with PostgreSQL (row-level security per tenant), S3-compatible object storage, Keycloak for sign-in, and a model gateway that hides Claude behind one interface. Next.js frontend with the hazard-stripe design system and Arabic RTL. Everything runs locally with Docker Compose and uses only services that also exist on Huawei Cloud and on-premise.

**Tech Stack:** Python 3.12, uv, FastAPI, SQLAlchemy 2 (async) + Alembic, asyncpg, PostgreSQL 16 + pgvector, MinIO (S3 API), Keycloak 26, `anthropic` Python SDK, pypdf, pytest + pytest-asyncio + httpx; Node 22, pnpm, Next.js 15 (App Router), React 19, Tailwind v4, next-intl, Vitest, Playwright; GitHub Actions.

**Spec:** `docs/superpowers/specs/2026-11-22-ai-construction-platform-design.md` (approved 2026-11-22).

**This is plan 1 of a series.** Later plans (written after this one ships): 02 notices and claims engine (Temporal timers, Hijri/Gregorian deadlines, FIDIC + Saudi + UAE + Egypt rule sets, human approval workflow); 03 tender analysis and Go/No-Go; 04 Oracle Fusion connector, Primavera P6 import and canonical data model; 05 quote levelling; 06 SAP S/4HANA connector; 07 email (Microsoft Graph) intake and OCR pipeline; 08 Huawei Cloud deployment (Terraform, CCE, RDS, OBS) per country; 09 dedicated/on-premise edition and second model backend.

## Global Constraints

- Code repository lives at `D:\dev\ai-construction` — never inside OneDrive. Spec and plans are copied into `docs/` of the repo.
- Only cloud-neutral building blocks: PostgreSQL, S3-compatible storage, Keycloak, Kubernetes later. No Huawei-only or Azure-only APIs in core code.
- All AI calls go through `app/ai/gateway.py`; no feature imports `anthropic` directly.
- Default model `claude-opus-5-5`, `output_config={"effort": "high"}`, streaming with `get_final_message()`, `max_tokens=64000`, beta `server-side-fallback-2026-07-01` with `fallbacks="default"`. Do not send `thinking`, `temperature`, `top_p`, `top_k`, or assistant prefill.
- Every AI finding shown to a user carries a source citation (document, page). An answer with no citation is shown as "No source found in this document", never as fact.
- Customer data is never used to train models. API keys come from environment variables only.
- Tenant isolation is enforced in PostgreSQL (RLS), not only in application code. A cross-tenant lookup returns 404.
- PDF intake limits for the direct Claude path: ≤ 32 MB and ≤ 600 pages.
- UI: Arabic and English, full RTL mirroring; fonts IBM Plex Sans Arabic (body), Readex Pro (headings).
- Colours: near-black `#14181b`, safety yellow `#f5b301`, concrete grey `#e9e8e4`, white surfaces, steel blue `#1d4e89` links, red `#c62f2f`, orange `#e07b24`, green `#2f8f5b`. Hazard stripe only on: 6px band under top bar, urgent cards, login/loading, empty states. Yellow never as text on light backgrounds. One yellow primary button per view.
- UI copy: sentence case, no "please", no "successfully".

## Review Focus

1. Scanned (image-only) Arabic PDF — upload succeeds, document flagged `has_text_layer=false`, questions still go to Claude as PDF (vision) and get page citations. Test in Task 5 and Task 7.
2. Question and document in Arabic — answer comes back in the question's language and cited text renders correctly inside the English UI (`dir="auto"`). Tests in Task 7 and Task 10.
3. Oversized or over-600-page PDF — rejected with a clear message (HTTP 413 / 422), nothing stored. Test in Task 5.
4. User from tenant B requests tenant A's document ID — 404 with no data leak, at API and database level. Tests in Task 2 and Task 7.
5. Claude refuses, errors, or returns no citations — user sees a clear message, audit log records the failure, no uncited answer shown as fact. Tests in Task 6 and Task 7.

---

## File structure

```
ai-construction/
  docs/specs/…design.md, docs/plans/…plan-01….md
  docker-compose.yml            local Postgres+pgvector, MinIO, Keycloak
  keycloak/realm-bina.json      dev realm: client "bina-web", test users in 2 tenants
  .github/workflows/ci.yml
  .claude/settings.json         Claude Code hooks (format + quick tests after edits)
  backend/
    pyproject.toml
    alembic.ini, alembic/versions/
    app/
      main.py                   create_app()
      config.py                 Settings
      db.py                     engine, tenant-scoped session
      auth.py                   Keycloak JWT -> CurrentUser
      audit.py                  append-only audit log
      documents/{models,storage,intake,router}.py
      ai/{types,gateway,claude_backend,fake_backend}.py
      qa/{service,router}.py
    tests/                      mirrors app/
    evals/{cases.yaml,scoring.py,run.py,fixtures/}
  frontend/
    package.json
    app/[locale]/(portal)/layout.tsx, documents/page.tsx, documents/[id]/page.tsx
    components/shell/{TopBar,Sidebar,HazardBand}.tsx
    components/documents/{UploadButton,DocumentList,AskPanel,CitationList}.tsx
    lib/api.ts, lib/auth.ts
    messages/{en,ar}.json
    styles/tokens.css
    tests/ (vitest), e2e/ (playwright)
```

---

### Task 1: Repository, local services, and Claude Code checks

**Files:**
- Create: `D:\dev\ai-construction\` with `git init`, `.gitignore`, `README.md`, `docker-compose.yml`, `keycloak/realm-bina.json`, `backend/pyproject.toml`, `backend/app/main.py`, `backend/tests/test_health.py`, `.claude/settings.json`, `.github/workflows/ci.yml`
- Copy: the approved spec and this plan into `docs/specs/` and `docs/plans/`

**Interfaces:**
- Produces: `create_app() -> FastAPI` in `app/main.py`; `GET /health -> {"status": "ok"}`; Compose services `db` (port 5432, image `pgvector/pgvector:pg16`), `minio` (9000/9001), `keycloak` (8080, realm `bina` imported from file).

- [ ] **Step 1: Write the failing test** `tests/test_health.py::test_health_returns_ok` — `httpx.AsyncClient(transport=ASGITransport(app=create_app()))`, `GET /health` → status 200, body `{"status": "ok"}`.
- [ ] **Step 2: Run** `cd backend && uv run pytest tests/test_health.py -v` — Expected: FAIL (module not found).
- [ ] **Step 3: Implement** `create_app()` with the health route. `pyproject.toml` dev deps: pytest, pytest-asyncio (`asyncio_mode = "auto"`), httpx, ruff, mypy, pip-audit.
- [ ] **Step 4: Run** the test — Expected: PASS. Then `docker compose up -d` and check: `docker compose ps` shows `db`, `minio`, `keycloak` healthy; `curl http://localhost:8080/realms/bina/.well-known/openid-configuration` returns JSON.
- [ ] **Step 5: Add `.claude/settings.json`** with a `PostToolUse` hook on `Edit|Write` that runs `uv run ruff format` and `uv run ruff check --fix` for `backend/**/*.py`, and `pnpm prettier --write` for `frontend/**`. Add CI job `backend` (ruff, mypy, pytest) — later tasks extend it.
- [ ] **Step 6: Commit** `git commit -m "chore: repository skeleton, local services, CI and Claude Code hooks"`

Realm file contents (exact): realm `bina`; public client `bina-web` (PKCE, redirect `http://localhost:3000/*`); user attribute `tenant_id` mapped into the access token as claim `tenant_id`; roles `contracts_manager`, `viewer`; users `ali@tenant-a.test` (tenant `11111111-1111-1111-1111-111111111111`, contracts_manager) and `sara@tenant-b.test` (tenant `22222222-2222-2222-2222-222222222222`, contracts_manager), passwords from `.env.example` dev values.

---

### Task 2: Settings, database and tenant isolation

**Files:**
- Create: `app/config.py`, `app/db.py`, `alembic/versions/0001_tenants.py`, `tests/test_tenant_isolation.py`

**Interfaces:**
- Produces: `Settings` (pydantic-settings, env prefix `BINA_`): `database_url`, `s3_endpoint`, `s3_bucket`, `s3_access_key`, `s3_secret_key`, `oidc_issuer`, `oidc_audience`, `anthropic_api_key`, `ai_backend: Literal["claude","fake"]`. `get_settings() -> Settings` (cached).
- Produces: `tenant_session(tenant_id: UUID) -> AsyncIterator[AsyncSession]` — opens a transaction and runs `SET LOCAL app.tenant_id = :tid`. Tables with tenant data have column `tenant_id uuid not null` and RLS policy `tenant_id = current_setting('app.tenant_id')::uuid`. The app connects as role `bina_app` (no `BYPASSRLS`); migrations run as owner.
- Migration 0001: tables `tenants(id uuid pk, name text, country text check in ('SA','AE','EG'))`; enable `pgvector` extension.

- [ ] **Step 1: Write failing tests** in `tests/test_tenant_isolation.py` (use the Compose DB; fixture creates a temp table `probe(tenant_id, value)` with the RLS policy):
  - `test_session_sees_only_own_tenant_rows` — insert one row per tenant as owner; via `tenant_session(A)` select returns only A's row.
  - `test_insert_for_other_tenant_is_rejected` — inside `tenant_session(A)`, inserting a row with tenant B raises `sqlalchemy.exc.DBAPIError` (RLS `WITH CHECK`).
  - `test_no_tenant_set_returns_nothing` — session as `bina_app` without `SET LOCAL` returns 0 rows.
- [ ] **Step 2: Run** `uv run pytest tests/test_tenant_isolation.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement** `config.py`, `db.py`, migration 0001 and a reusable Alembic helper `enable_tenant_rls(table: str)` in `alembic/helpers.py` that every later migration calls.
- [ ] **Step 4: Run** tests — Expected: PASS.
- [ ] **Step 5: Commit** `feat: settings, database and row-level tenant isolation`

---

### Task 3: Sign-in token verification

**Files:**
- Create: `app/auth.py`, `tests/test_auth.py`, `tests/jwt_helpers.py`

**Interfaces:**
- Consumes: `get_settings()`.
- Produces: `@dataclass(frozen=True) CurrentUser(user_id: str, tenant_id: UUID, email: str, roles: frozenset[str])`; FastAPI dependency `current_user(authorization header) -> CurrentUser` verifying RS256 against the issuer JWKS (cached 10 min), checking `iss`, `aud`, `exp`, and presence of `tenant_id`. Failure → HTTP 401 with body `{"detail": "Your session expired. Sign in again."}` for expired, `{"detail": "Sign in to continue."}` otherwise.
- Produces: `tests/jwt_helpers.make_token(tenant_id, roles, expired=False) -> str` and a JWKS fixture that patches the JWKS fetch.

- [ ] **Step 1: Write failing tests:** `test_valid_token_returns_current_user` (fields match claims), `test_expired_token_401_with_expired_message`, `test_wrong_audience_401`, `test_missing_tenant_claim_401`.
- [ ] **Step 2: Run** — Expected: FAIL.
- [ ] **Step 3: Implement** with `pyjwt[crypto]`.
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** `feat: verify Keycloak tokens into CurrentUser`

---

### Task 4: Audit log

**Files:**
- Create: `app/audit.py`, `alembic/versions/0002_audit.py`, `tests/test_audit.py`

**Interfaces:**
- Consumes: `tenant_session`, `CurrentUser`.
- Produces: table `audit_events(id bigserial, tenant_id, at timestamptz default now(), actor_id text, action text, target_type text, target_id text, outcome text check in ('ok','failed','refused'), data jsonb)` with RLS; `bina_app` granted INSERT and SELECT only (no UPDATE/DELETE).
- Produces: `async record_event(session, user: CurrentUser, action: str, target_type: str, target_id: str, outcome: str = "ok", data: dict | None = None) -> None`.

- [ ] **Step 1: Write failing tests:** `test_record_event_persists_row`; `test_update_audit_row_is_denied` (UPDATE as `bina_app` raises permission error); `test_audit_rows_are_tenant_scoped`.
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat: append-only tenant-scoped audit log`

---

### Task 5: Document intake and storage

**Files:**
- Create: `app/documents/models.py`, `storage.py`, `intake.py`, `router.py`, `alembic/versions/0003_documents.py`, `tests/documents/test_intake.py`, `tests/fixtures/` (`contract_en.pdf` 3 pages with text, `contract_ar_scanned.pdf` image-only 2 pages, `not_a_pdf.pdf` (PNG bytes renamed))

**Interfaces:**
- Consumes: `tenant_session`, `current_user`, `record_event`.
- Produces: table `documents(id uuid pk, tenant_id, title text, kind text check in ('contract','tender','correspondence','other'), storage_key text, sha256 char(64), size_bytes int, page_count int, has_text_layer bool, uploaded_by text, uploaded_at timestamptz)` with RLS; unique `(tenant_id, sha256)`.
- Produces: `class ObjectStore` with `async put(key: str, data: bytes, content_type: str) -> None` and `async get(key: str) -> bytes` (aioboto3, S3 API; key format `{tenant_id}/documents/{document_id}.pdf`).
- Produces: `async ingest_pdf(session, store, user, title: str, kind: str, data: bytes) -> Document`. Raises `IntakeError(code: Literal["not_pdf","too_large","too_many_pages","duplicate"], message: str)`.
- Produces routes: `POST /documents` (multipart: `file`, `title`, `kind`) → 201 `{id, title, kind, page_count, has_text_layer}`; `GET /documents` → list (newest first); `GET /documents/{id}` → one or 404. Error mapping: `not_pdf`→422, `too_large`→413, `too_many_pages`→422, `duplicate`→409 returning the existing `id`.
- Messages (exact): not_pdf "This file isn't a PDF. Upload a PDF document." · too_large "This file is over 32 MB. Split it into smaller PDFs." · too_many_pages "This file has more than 600 pages. Split it into smaller PDFs." · duplicate "This document is already uploaded."

- [ ] **Step 1: Write failing tests:**
  - `test_ingest_text_pdf_stores_object_and_row` — page_count 3, has_text_layer True, object exists in MinIO, audit event `document.uploaded`.
  - `test_ingest_scanned_pdf_flags_no_text_layer` — page_count 2, has_text_layer False.
  - `test_rejects_non_pdf_by_magic_bytes` (checks `%PDF-` header, not filename).
  - `test_rejects_over_32mb_before_parsing` and `test_rejects_over_600_pages` — nothing written to storage or DB.
  - `test_duplicate_upload_returns_409_with_existing_id`.
  - `test_get_other_tenants_document_returns_404` (token for tenant B, document of tenant A).
- [ ] **Step 2: Run** `uv run pytest tests/documents -v` — FAIL.
- [ ] **Step 3: Implement.** `has_text_layer` = any page's `extract_text()` has ≥ 20 non-space characters. Write object first, then row; on DB failure delete the object.
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat: PDF intake with limits, storage and tenant-scoped document API`

---

### Task 6: Model gateway with Claude and a fake backend

**Files:**
- Create: `app/ai/types.py`, `gateway.py`, `claude_backend.py`, `fake_backend.py`, `tests/ai/test_claude_backend.py`, `tests/ai/test_gateway.py`

**Interfaces:**
- Produces in `types.py`:
  - `@dataclass SourceDocument(document_id: UUID, title: str, pdf_bytes: bytes)`
  - `@dataclass AskRequest(question: str, documents: list[SourceDocument], instructions: str)`
  - `@dataclass Citation(document_id: UUID, document_title: str, start_page: int, end_page: int, cited_text: str)`
  - `@dataclass AnswerPart(text: str, citations: list[Citation])`
  - `@dataclass AskResult(status: Literal["answered","refused","error"], parts: list[AnswerPart], model: str, input_tokens: int, output_tokens: int, error_message: str | None = None)`
- Produces in `gateway.py`: `class ModelBackend(Protocol): async def ask(self, req: AskRequest) -> AskResult`; `get_backend(settings) -> ModelBackend` returning `ClaudeBackend` or `FakeBackend` by `settings.ai_backend`.
- `ClaudeBackend(api_key: str, model: str = "claude-opus-5-5")`: builds one user message with each document as `{"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": …}, "title": doc.title, "citations": {"enabled": True}}` (documents before the question text), `instructions` as `system`; calls `client.beta.messages.stream(model, max_tokens=64000, output_config={"effort": "high"}, betas=["server-side-fallback-2026-07-01"], fallbacks="default", …)` and `get_final_message()`. Maps each `text` block to `AnswerPart`, each `page_location` citation to `Citation` using `document_index` → `documents[i]`. `stop_reason == "refusal"` → status `refused`. `anthropic.APIStatusError` / `APIConnectionError` → status `error` with message "The AI service is unavailable. Try again in a few minutes." (log the exception, never show it).
- `FakeBackend(script: dict[str, AskResult] | None = None)`: returns scripted results by question; default returns one part citing page 1 of the first document.

- [ ] **Step 1: Write failing tests** (`test_claude_backend.py` patches `AsyncAnthropic` with a stub whose stream returns prepared message objects):
  - `test_request_shape` — asserts model, effort `high`, betas, `fallbacks == "default"`, document blocks first with citations enabled, no `thinking`/`temperature` keys.
  - `test_maps_page_citations` — two text blocks, citation `page_location` pages 2–2 with `document_index=0` → `Citation(start_page=2, end_page=2, document_title=…)`.
  - `test_refusal_maps_to_refused_status`.
  - `test_api_error_maps_to_friendly_error` — message text exactly as above.
  - `test_live_answer_cites_page` marked `@pytest.mark.live`, skipped unless `BINA_ANTHROPIC_API_KEY` set: ask "What is the defects notification period?" on `contract_en.pdf`, expect status `answered` and ≥ 1 citation.
- [ ] **Step 2: Run** `uv run pytest tests/ai -v -m "not live"` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — PASS. Run the live test once locally with a key: `uv run pytest tests/ai -m live -v` — PASS.
- [ ] **Step 5: Commit** `feat: model gateway with cited Claude backend and fake backend`

---

### Task 7: Ask a document — service and API

**Files:**
- Create: `app/qa/service.py`, `app/qa/router.py`, `app/qa/prompts.py`, `alembic/versions/0004_questions.py`, `tests/qa/test_ask.py`

**Interfaces:**
- Consumes: `ObjectStore.get`, `ModelBackend.ask`, `record_event`, `Document`.
- Produces: table `questions(id uuid, tenant_id, document_id, asked_by, asked_at, question text, status text, answer jsonb, model text, input_tokens int, output_tokens int)` with RLS.
- Produces: `async ask_document(session, store, backend, user, document_id: UUID, question: str) -> QuestionView` and route `POST /documents/{id}/questions` body `{"question": str}` (1–2000 chars) → 200 `QuestionView{id, status: "answered"|"no_source"|"refused"|"error", parts: [{text, citations: [{document_id, document_title, start_page, end_page, cited_text}]}], message: str | null}`.
- Rules: if backend returns `answered` but no part has a citation → status `no_source`, message "No source found in this document.", parts not returned. `refused` → message "This question can't be answered by the AI. Rephrase it or ask a contracts specialist." Every call writes audit `document.question` with outcome `ok`/`refused`/`failed`.
- `prompts.SYSTEM_INSTRUCTIONS` (exact intent, wording left to builder): act as a construction contracts analyst for a main contractor; answer only from the provided documents; cite every factual statement; answer in the language of the question; say plainly when the document does not cover the question; never give legal advice beyond the document.

- [ ] **Step 1: Write failing tests** (FakeBackend):
  - `test_answer_with_citations_is_returned_and_stored`.
  - `test_answer_without_citations_becomes_no_source`.
  - `test_refusal_returns_refused_message_and_audits_refused`.
  - `test_backend_error_returns_error_and_audits_failed`.
  - `test_arabic_question_is_passed_through_unchanged` (fake records the request; question text identical, instructions contain the answer-in-question-language rule).
  - `test_scanned_pdf_is_sent_as_pdf` — document with `has_text_layer=False` still produces an `AskRequest` with its PDF bytes.
  - `test_other_tenants_document_returns_404` and `test_question_over_2000_chars_422`.
- [ ] **Step 2: Run** `uv run pytest tests/qa -v` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat: ask a document with cited answers, no-source guard and audit`

---

### Task 8: Accuracy evaluation harness

**Files:**
- Create: `backend/evals/cases.yaml`, `evals/scoring.py`, `evals/run.py`, `evals/fixtures/` (start with `contract_en.pdf`; real pilot documents are added later, outside git if not consented), `tests/evals/test_scoring.py`

**Interfaces:**
- Consumes: `get_backend`, `AskRequest`, `AskResult`.
- Produces: case format `{id, document, question, language: "en"|"ar", must_contain: [str], expected_pages: [int]}`; `score_case(case, result: AskResult) -> CaseScore(passed: bool, fact_hits: float, page_hit: bool)` — passed when all `must_contain` strings appear (case-insensitive, Arabic normalised: strip diacritics, unify alef/ya/ta-marbuta forms) and at least one citation page is in `expected_pages`.
- Produces CLI: `uv run python -m evals.run --backend fake|claude --min-pass 0.95` → prints per-case table and overall pass rate; exit code 1 if below `--min-pass`.

- [ ] **Step 1: Write failing tests:** `test_case_passes_when_facts_and_page_match`; `test_case_fails_on_wrong_page`; `test_arabic_normalisation_matches_variant_spelling` (e.g. "الإشعار" vs "الاشعار"); `test_cli_exit_code_below_threshold` (fake backend scripted to fail one of two cases, `--min-pass 0.95` → exit 1).
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** — PASS.
- [ ] **Step 5: Write 10 starter cases** on `contract_en.pdf` (5 English, 5 Arabic questions) and run `--backend claude` once locally; record the pass rate in `evals/README.md`.
- [ ] **Step 6: Commit** `feat: accuracy evaluation harness with Arabic normalisation`

---

### Task 9: Portal shell and design system

**Files:**
- Create: `frontend/` (Next.js 15, Tailwind v4, next-intl), `styles/tokens.css`, `components/shell/TopBar.tsx`, `Sidebar.tsx`, `HazardBand.tsx`, `app/[locale]/(portal)/layout.tsx`, `messages/en.json`, `messages/ar.json`, `lib/auth.ts`, `tests/shell.test.tsx`, `e2e/shell.spec.ts`

**Interfaces:**
- Produces: CSS tokens in `tokens.css` (exact names): `--color-ink #14181b`, `--color-safety #f5b301`, `--color-concrete #e9e8e4`, `--color-surface #ffffff`, `--color-steel #1d4e89`, `--color-urgent #c62f2f`, `--color-soon #e07b24`, `--color-done #2f8f5b`, plus dark-theme values under `[data-theme=dark]` (concrete `#1c1f22`, surface `#25292d`, text `#eceae4`). Fonts via `next/font/google`: IBM Plex Sans Arabic (400, 500) as `--font-sans`, Readex Pro (400, 500) as `--font-display`.
- Produces: `<HazardBand height={6} />` (repeating 45° stripe, yellow/ink, 14px bands, `aria-hidden`); `<TopBar>` (logo, tenant › project switcher placeholder, search, notifications, language switch); `<Sidebar items=…>` with active item marked by a 3px safety-yellow inline-start border; locale routes `/en/...` and `/ar/...` setting `<html lang dir>`.
- Produces: `lib/auth.ts` — Keycloak sign-in with PKCE (`oidc-client-ts`), `getAccessToken(): Promise<string>`.
- Sidebar labels (en / ar): Overview / نظرة عامة · Tenders / المناقصات · Contracts / العقود · Notices and claims / الإشعارات والمطالبات · Quotes / العروض · ERP / ERP. Only "Contracts" is enabled in this plan; others show an empty state "Coming soon" / "قريباً".

- [ ] **Step 1: Write failing tests:** Vitest `shell.test.tsx` — `renders sidebar labels in Arabic with dir rtl`, `active item has safety border class`, `hazard band is aria-hidden`. Playwright `shell.spec.ts` — signs in as `ali@tenant-a.test`, visits `/en/documents` and `/ar/documents`, asserts `html[dir=rtl]` on Arabic, takes screenshots `shell-en.png`, `shell-ar.png`.
- [ ] **Step 2: Run** `pnpm vitest run` and `pnpm playwright test e2e/shell.spec.ts` — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — PASS. Open both screenshots and check against the approved mockup: black top bar, 6px hazard band, concrete page, yellow active marker, mirrored layout in Arabic.
- [ ] **Step 5: Commit** `feat: portal shell with construction design system and Arabic RTL`

---

### Task 10: Documents screens — upload, list, ask with citations

**Files:**
- Create: `lib/api.ts`, `components/documents/UploadButton.tsx`, `DocumentList.tsx`, `AskPanel.tsx`, `CitationList.tsx`, `app/[locale]/(portal)/documents/page.tsx`, `documents/[id]/page.tsx`, `tests/documents.test.tsx`, `e2e/documents.spec.ts`

**Interfaces:**
- Consumes: backend routes from Tasks 5 and 7; `getAccessToken()`.
- Produces: `api.uploadDocument(file, title, kind)`, `api.listDocuments()`, `api.getDocument(id)`, `api.ask(id, question)` returning the `QuestionView` shape from Task 7; API error bodies shown verbatim (they are user copy).
- UI rules: list is a table (title, kind, pages, uploaded) with one yellow primary "Upload document" button; scanned documents show a "Scanned" tag; ask panel shows each answer part with numbered citation chips "p. 2" that expand to the cited text; cited text and answers render with `dir="auto"`; `no_source`, `refused`, `error` render as a notice card with the backend message; while waiting, show "Reading the document…" (Arabic: "جارٍ قراءة المستند…"). Empty list shows the hazard-stripe empty state "Upload your first contract" / "ارفع أول عقد".

- [ ] **Step 1: Write failing tests:** Vitest — `citation chip expands to cited text`, `arabic cited text has dir auto`, `no_source renders notice not answer`, `api error message is shown verbatim`. Playwright (backend with `BINA_AI_BACKEND=fake`) — upload `contract_en.pdf`, see it in the list, open it, ask a question, see an answer with a "p. 1" chip; upload a PNG renamed `.pdf` and see "This file isn't a PDF. Upload a PDF document."; repeat the ask flow in `/ar`.
- [ ] **Step 2: Run** — FAIL. **Step 3: Implement.** **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat: documents upload, list and cited Q&A screens`

---

### Task 11: Full CI gate and security checks

**Files:**
- Modify: `.github/workflows/ci.yml`
- Create: `.gitleaks.toml`, `CONTRIBUTING.md` (how to run everything locally)

**Interfaces:**
- Produces CI jobs (all required to merge): `backend` (ruff, mypy --strict on `app/`, pytest with Compose services, `-m "not live"`), `evals` (`python -m evals.run --backend fake --min-pass 1.0`), `frontend` (eslint, `tsc --noEmit`, vitest), `e2e` (Compose + backend fake AI + Playwright, uploads screenshots as artifacts), `security` (pip-audit, `pnpm audit --audit-level high`, gitleaks).
- A separate manual workflow `evals-live` runs `--backend claude --min-pass 0.95` with the API key from repository secrets.

- [ ] **Step 1:** Push a branch with a deliberately failing unit test — Expected: `backend` job fails and blocks merge. Revert.
- [ ] **Step 2:** Push a commit containing a fake key `sk-ant-api03-…` in a test file — Expected: `security` job fails on gitleaks. Revert.
- [ ] **Step 3:** Push the clean branch — Expected: all jobs green.
- [ ] **Step 4: Commit** `ci: full quality and security gate`

---

## Definition of done for Plan 01

- `docker compose up` + `uv run fastapi dev` + `pnpm dev` gives a working portal at `http://localhost:3000/en` and `/ar`.
- Signed in as a tenant A user: upload a contract, ask in Arabic and English, see cited answers with page numbers; tenant B cannot see tenant A's documents.
- All CI jobs green; live evaluation run recorded in `evals/README.md`.
