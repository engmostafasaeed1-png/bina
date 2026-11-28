# Plan 06: Manara on the owner's laptop (demo company, Overview, AI settings, proof-of-concept kit)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Run Manara on the owner's laptop for customer demos and real-data proofs of concept. That means:
- a seeded demo company;
- an admin Overview dashboard;
- a "Coming next" preview;
- an AI settings console with a spend cap;
- one PowerShell command to set up, run, back up and provision companies.

**Architecture:**
- Platform-level settings and usage live in new tables that sit outside tenant RLS, reachable only through `platform_owner` routes and the CLI.
- The AI gateway chooses a backend per call, by tenant:
  - the demo tenant gets the scripted backend;
  - a customer tenant gets Claude when a key is set and under the cap, and otherwise fails closed.
- The demo seed loads data through the real import and service functions.
- The laptop stack is a Docker Compose profile behind Caddy, on one HTTPS origin.

**Tech Stack:**
- Backend: FastAPI, async SQLAlchemy, Alembic, Postgres RLS, the existing worker and gateway, `cryptography` (Fernet).
- Frontend: Next.js (production build).
- Infrastructure: Keycloak 26 in production mode on Postgres, Caddy 2 with internal TLS.
- Run kit: PowerShell.

**Spec:** `docs/specs/2026-11-27-demo-and-poc-on-laptop-design.md` (approved 2026-11-27). Sections 12 and 13 override §7 where they differ.

## Global Constraints

- **Migrations** start at `0030` (`down_revision "0029"`).
- **Roles.** The new realm role `platform_owner` is checked only by platform routes. Company roles (`admin`, `contracts_manager`, `project_user`, `viewer`) are unchanged. `admin` does **not** pass `platform_owner` checks.
- **The API key:**
  - Fernet-encrypted with `BINA_SECRETS_KEY` from the environment.
  - Never returned, logged, audited or stored in plain text.
  - Shown only masked, as `sk-ant-…` plus the last 4 characters.
- **AI backend.** `BINA_AI_BACKEND` gains the value `settings`. `claude` and `fake` keep working unchanged for CI and servers.
- **Fallback.** The scripted backend serves **only** the demo tenant (`platform_settings.demo_tenant_id`). Customer tenants fail closed with `ai_unavailable` and the reason `no_ai_key` or `spend_cap_reached`.
- **Owner-only actions.** Company create and wipe run only from the CLI, with `BINA_DATABASE_OWNER_URL` and the `manara-provisioning` Keycloak client. The web API never gets owner database rights or user-management rights.
- **The owner's account** lives in a "Platform" tenant with only `platform_owner`: no company roles and no seat.
- **Wording.**
  - New user-facing text says **Manara / منارة**; identifiers keep `bina`.
  - Strings come in EN and AR, and Arabic statuses are nouns.
  - No verdict words (time-barred, invalid).
  - Preview pages carry the banner "Preview of features in development, on sample data. Not your project's figures."
- **Laptop limits.**
  - Everything runs in Docker (Smart App Control).
  - The app containers total about 3 GB of memory.
  - Only Caddy's port 443 is published.
  - Generated secrets live in git-ignored `laptop/.env.local`.
- **Licences.** Development licences only (spec §13).
- **Commits** end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Never stage files whose only change is line endings.

## Review Focus

1. **A customer tenant with no key** must never get scripted or fake output: the job ends `ai_unavailable` with `no_ai_key`. *(Task 3, `test_customer_tenant_without_key_fails_closed`.)*
2. **Spend cap crossed in the middle of a job.** The call that reaches the cap is recorded, and the next call is refused with `spend_cap_reached`. No call starts once the estimate is ≥ the cap. *(Task 3, `test_cap_stops_next_call`.)*
3. **Wiping one company leaves every other company's rows and files untouched,** the demo tenant included. *(Task 5, `test_wipe_touches_only_that_tenant`.)*
4. **The seed run twice:** `seed` on an existing demo tenant refuses with "already seeded, use reset". `reset` leaves exactly one demo tenant. *(Task 5, `test_seed_twice_refuses_reset_is_idempotent`.)*
5. **Address change.** After `manara.ps1 address`, sign-in works at the new address with no frontend rebuild: the frontend reads its OIDC settings from `/config.json`. *(Task 11, `config.json drives auth` vitest, plus the manual check in Task 12.)*

---

## File structure

| Area | Files |
|---|---|
| Platform data and auth | `backend/alembic/versions/0030_platform.py`, `backend/app/platform/{__init__,models,auth,secrets,ai_settings_api,events}.py` |
| AI per tenant and spend | `backend/app/ai/gateway.py`, `backend/app/ai/pricing.py`, `backend/app/ai/usage.py`, `backend/app/config.py`, the worker and app wiring |
| Demo | `backend/app/demo/{__init__,__main__,synth,scripted,seed,wipe}.py` |
| Platform CLI | `backend/app/platform/cli.py` (`python -m app.platform`) |
| Overview | `backend/app/overview/{__init__,api}.py`, the frontend overview page and components |
| Console | the frontend `platform/` pages, `backend/app/platform/import_check_api.py`, `backend/app/pmo/profile_check.py` |
| Preview | `frontend/public/preview/index.html`, the frontend preview page |
| Laptop kit | `laptop/{manara.ps1,docker-compose.laptop.yml,Caddyfile.tmpl,keycloak/realm-manara.json,README.md}`, `frontend/lib/auth.ts` (runtime config), `.gitignore` |

---

### Task 1: Platform tenant, role and tables

**Files:** Create `0030_platform.py` and `app/platform/{models,auth,events}.py`. Test `tests/platform/test_platform_schema.py`.

**Interfaces:**
- **Migration 0030** creates three tables. None has RLS. Grants to `bina_app`: select, insert and update on `platform_settings`, and select and insert on `ai_usage` and `platform_events`.
  - `platform_settings`: one row, `id smallint primary key check (id = 1)`. Columns:
    - `provider text not null default 'anthropic'`;
    - `model text not null default 'claude-opus-5-5'`;
    - `api_key_encrypted bytea null`, `api_key_last4 text null`;
    - `enabled bool not null default false`;
    - `monthly_cap_usd numeric(10,2) not null default 50`;
    - `demo_tenant_id uuid null`, `platform_tenant_id uuid null`;
    - `updated_by text`, `updated_at timestamptz`.

    The row is inserted by the migration.
  - `ai_usage`: `id`, `tenant_id`, `task text`, `model text`, `input_tokens int`, `output_tokens int`, `usd_estimate numeric(12,6)`, `created_at`. Index on `created_at`.
  - `platform_events`: `id`, `actor text`, `action text`, `subject text`, `data jsonb`, `created_at`.
- `require_platform_owner()` is a FastAPI dependency: 403 `forbidden` unless `"platform_owner"` is in `user.roles`. `admin` does not pass.
- `async def record_platform_event(session, actor: str, action: str, subject: str, data: dict) -> None`.

- [ ] **Step 1: Write failing tests.**
  - `test_settings_singleton_row_exists_with_defaults`
  - `test_runtime_role_cannot_delete_settings_or_usage`
  - `test_require_platform_owner_rejects_admin_and_accepts_owner`
  - `test_platform_event_recorded`
- [ ] **Step 2: Run them; expect FAIL.** **Step 3: Implement.** **Step 4: Run; expect PASS, including the downgrade and upgrade round trip.**
- [ ] **Step 5: Commit** `feat(platform): platform settings, usage and events tables; platform_owner role`

### Task 2: AI settings API and key encryption

**Files:** Create `app/platform/{secrets,ai_settings_api}.py`. Modify `app/main.py` and `config.py` (`secrets_key: SecretStr | None`, env `BINA_SECRETS_KEY`). Test `tests/platform/test_ai_settings_api.py`.

**Interfaces:**
- `encrypt(plain: str) -> bytes` and `decrypt(token: bytes) -> str`. Both use Fernet with `settings.secrets_key`. They raise `SecretsKeyMissing` when it is unset.
- `GET /platform/ai` returns `{provider, model, models: [...], key_set: bool, key_masked: str|None, enabled, monthly_cap_usd, month_spend_usd, status: "ok"|"no_key"|"cap_reached"|"off"}`.
- `PUT /platform/ai` takes `{model?, api_key?, enabled?, monthly_cap_usd?}`:
  - `api_key` is write-only;
  - an empty string or a missing field keeps the current key;
  - `"-"` clears it;
  - it is audited to `platform_events` as `ai_settings.changed` with the changed field names only, never the key.
- `POST /platform/ai/test` makes one `max_tokens=1` call through the Claude backend with the stored key. It returns `{ok: true}` or `{ok: false, code}`, where code is the provider error code. It never echoes the key.
- `MODELS = ("claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5")`.

- [ ] **Step 1: Write failing tests.**
  - `test_key_stored_encrypted_and_masked` (the DB bytes do not contain the key; the mask is `sk-ant-…` plus the last 4)
  - `test_get_never_returns_key`
  - `test_put_empty_keeps_key_dash_clears`
  - `test_audit_lists_fields_not_key`
  - `test_routes_need_platform_owner`
  - `test_model_must_be_in_list_422`
  - `test_test_endpoint_reports_provider_error_without_key` (the Claude client is mocked)
  - `test_missing_secrets_key_is_clear_500_code`
- [ ] **Steps 2–4: RED, implement, GREEN.**
- [ ] **Step 5: Commit** `feat(platform): AI settings console API with encrypted key`

### Task 3: Per-tenant backend choice and spend cap

**Files:** Modify `app/ai/gateway.py`, `config.py` (`ai_backend: Literal["claude","fake","settings"]`), `app/main.py`, `app/worker/main.py`. Create `app/ai/{pricing,usage}.py`. Test `tests/ai/test_backend_per_tenant.py`.

**Interfaces:**
- `async def backend_for(session_factory, tenant_id: UUID) -> ModelBackend`. With `ai_backend == "settings"`:
  - for the demo tenant, it returns `ScriptedDemoBackend` (Task 4). Until Task 4 lands, the `FakeBackend` stands in for it.
  - when `enabled`, a key is set and this month's spend is below the cap, it returns a `ClaudeBackend(api_key, model)`;
  - otherwise it returns `UnavailableBackend(reason)`, whose every call yields the existing error result with `error_code="ai_unavailable"` and `reason` set to `"no_ai_key"`, `"ai_off"` or `"spend_cap_reached"`.

  With `claude` or `fake`, it returns today's process-wide backend.
- `PRICES: dict[str, tuple[Decimal, Decimal]]` gives USD per million input and output tokens, with a dated comment and the source URL. `estimate_usd(model, in_tokens, out_tokens) -> Decimal`.
- `async def record_usage(session, tenant_id, task, model, in_tokens, out_tokens) -> None` is called after every Claude call by a `UsageRecordingBackend` wrapper. `month_spend_usd(session) -> Decimal` sums the current calendar month in UTC.
- Every call site that today uses the process backend (ask/QA, notices register, letters, drafts, PMO match) gets its backend through `backend_for` with the job's tenant. Ask gains a `task` label.
- The `ai_unavailable` reason reaches the job's error, and appears in EN/AR in the existing error texts as "AI is not set up for this company" and "This month's AI spend limit is reached".

- [ ] **Step 1: Write failing tests.**
  - `test_customer_tenant_without_key_fails_closed`
  - `test_demo_tenant_gets_scripted_backend`
  - `test_customer_with_key_under_cap_gets_claude`
  - `test_cap_stops_next_call`
  - `test_usage_recorded_per_call_with_estimate`
  - `test_claude_and_fake_modes_unchanged`
  - `test_each_call_site_uses_job_tenant` (one per site, using a spy)
- [ ] **Steps 2–4: RED, implement, GREEN, then run the full backend suite once.**
- [ ] **Step 5: Commit** `feat(ai): backend chosen per tenant from platform settings; spend cap and usage`

### Task 4: Demo data generators and scripted demo backend

**Files:** Create `app/demo/{synth,scripted}.py`, moving and extending what is needed from `evals/pmo/synth.py` and the notices cases. `evals/` then imports from `app.demo`. Modify `backend/Dockerfile` only if `app/demo` needs data files. Test `tests/demo/test_synth.py` and `tests/demo/test_scripted.py`.

**Interfaces:**
- `DemoPack` holds:
  - the contract PDF bytes;
  - P6 XER updates (6, monthly, ending at seed day minus 7);
  - an Aconex register CSV and zip (about 300 mails, about 60 threads, 15 awaiting our reply and 5 overdue);
  - a Unifier BP export (40 records);
  - Oracle Fusion exports (budget snapshot, commitments and actuals);
  - `truth`: duties, letter events per mail number and link pairs.
- `build_demo_pack(today: date, seed: int = 7) -> DemoPack`. All dates are relative to `today`.
- `ScriptedDemoBackend(truth)` implements `ModelBackend`:
  - `extract` returns the register duties for the demo contract, with `owing_party`;
  - letter reading returns `truth.letter_events[mail_number]`, or none;
  - `match` returns `truth.link_pairs` among the offered items;
  - drafts return a fixed, clearly worded demo draft in the request language;
  - `ask` returns a short cited answer from a small table keyed by keywords, or "Demo answer: ask about delays, notices or cost.".

  Its output never contains "Fake answer".
- The pack and the truth serialise to `app/demo/pack/` at seed time, so the worker's backend can load the truth.

- [ ] **Step 1: Write failing tests.**
  - `test_pack_dates_relative_to_today`
  - `test_pack_sizes` (6 updates, 300±10 mails, 40 BP records, three Fusion files)
  - `test_fusion_exports_pass_their_profiles` (with `check_profile`)
  - `test_scripted_register_matches_truth`
  - `test_scripted_letter_events_by_mail_number`
  - `test_scripted_match_only_among_offered`
  - `test_scripted_never_says_fake`
  - `test_evals_still_pass_with_moved_generators` (`evals.pmo.run` and `evals.notices.run --backend fake`)
- [ ] **Steps 2–4: RED, implement, GREEN.**
- [ ] **Step 5: Commit** `feat(demo): demo data pack and scripted demo backend`

### Task 5: Tenant wipe, then demo seed and reset

**Files:** Create `app/demo/{wipe,seed,__main__}.py`. Test `tests/demo/test_wipe.py` and `tests/demo/test_seed.py`.

**Interfaces:**
- `async def wipe_tenant(owner_engine, store, tenant_id: UUID) -> WipeReport`:
  - deletes every row with that `tenant_id` from every table that has a `tenant_id` column, found from the catalogue, children first by foreign-key order;
  - deletes the tenant's stored objects, under the tenant's S3 prefix;
  - does **not** touch Keycloak (Task 6 does that).

  `WipeReport` holds `{tables: dict[str,int], objects: int}`.
- `python -m app.demo seed|reset` runs with the owner URL:
  - `seed` creates the tenant "Demo — Wadi Al-Noor Contracting" and writes `platform_settings.demo_tenant_id`;
  - it installs a dev licence with the existing licensing CLI functions, using pooled seats (5) and both modules;
  - it creates the two projects with their contract roles and seats;
  - it runs the imports through the real upload and import functions, waiting on each import's status until it reaches `done` (timeout 10 min each);
  - it starts the register read and waits, then confirms the register as `demo-admin`;
  - it confirms the link proposals and confirms the planted events, including one other-side notice that arrived late.
  - `seed` refuses when a demo tenant exists. `reset` runs `wipe_tenant` and then `seed`.
- `demo-admin`, `demo-planner` and `demo-viewer` must exist in Keycloak with the demo tenant's id. The seed takes their subject ids from `--users-json`, which the run kit writes in Task 6.

- [ ] **Step 1: Write failing tests.**
  - `test_wipe_touches_only_that_tenant` (two tenants with rows in notices, pmo, documents and audit, plus objects)
  - `test_wipe_order_respects_foreign_keys`
  - `test_seed_produces_populated_screens`: after seed there is at least one schedule update with a slip, mail, change records, cost elements with earned value shown, running clocks, and one watching clock with a positive `late_by_days`
  - `test_seed_twice_refuses_reset_is_idempotent`
- [ ] **Steps 2–4: RED, implement, GREEN.** The seed test is marked `slow` if it takes more than 60 s.
- [ ] **Step 5: Commit** `feat(demo): tenant wipe and one-command demo seed and reset`

### Task 6: Platform CLI for companies and users

**Files:** Create `app/platform/cli.py` (`python -m app.platform`). Test `tests/platform/test_cli.py`, with Keycloak calls faked.

**Interfaces:**
- `company create --name N --admin-email E --admin-password P [--seats 5]`:
  - creates the tenant;
  - creates the admin user in Keycloak through the `manara-provisioning` client, with `tenant_id` set, the roles admin and contracts_manager, and a temporary password;
  - issues and installs a dev licence with pooled seats for both modules;
  - gives the admin a seat;
  - records a `platform_events` entry `company.created`.
- `company user add --company N --email E --role R --password P [--seat]`.
- `company list` prints the name, tenant id, user count, project count and licence end.
- `company wipe --name N --confirm N`:
  - the two names must match;
  - it runs `wipe_tenant`, deletes that tenant's Keycloak users and the tenant row;
  - it records `company.wiped` with the counts.
- `owner create --email E --password P`: creates the Platform tenant if missing, and a user holding only `platform_owner`.
- `demo-users`: creates the three demo users and writes `laptop/.state/demo-users.json`.

- [ ] **Step 1: Write failing tests.**
  - `test_company_create_sets_tenant_roles_seat_licence`
  - `test_wipe_requires_matching_confirm`
  - `test_wipe_removes_keycloak_users_of_that_tenant_only`
  - `test_owner_has_only_platform_owner`
  - `test_events_recorded`
- [ ] **Steps 2–4: RED, implement, GREEN.**
- [ ] **Step 5: Commit** `feat(platform): company and user provisioning CLI`

### Task 7: Overview API

**Files:** Create `app/overview/{__init__,api}.py`. Test `tests/overview/test_overview_api.py`.

**Interfaces:**
- `GET /overview/portfolio` requires the admin role (it is not part of `CAN_READ`) and either licence. It returns `[{project_id, name, contract_role, forecast_finish, finish_moved_days, spi, cpi, ours_due_14d, theirs_late, links_to_review}]`.
- `GET /projects/{id}/overview` has the same gate. It returns:
  - `finish_trend: [{data_date, finish}]` and `baseline_finish`;
  - `earned_value`: the existing `EvResult`;
  - `cost`: the existing element totals, with the role's labels decided on the frontend;
  - `deadlines: {overdue, d7, d14, d30}`;
  - `watching: {running, received, late}`;
  - `correspondence: {awaiting_reply, overdue}`;
  - `change_records: {open, approved, value}`;
  - `data_health: [{source, last_import_at, skipped}]` and `links: {proposed, confirmed}`.
- Every block is computed from existing tables and functions. A block whose module is not licensed is `{"unavailable": "not_licensed"}`.

- [ ] **Step 1: Write failing tests.**
  - `test_portfolio_admin_only`
  - `test_project_overview_blocks_from_seeded_data` (uses the Task 4 pack loaded by the Task 5 seed functions)
  - `test_unlicensed_module_block_marked`
  - `test_tenant_isolation`
- [ ] **Steps 2–4: RED, implement, GREEN.**
- [ ] **Step 5: Commit** `feat(overview): admin portfolio and project overview API`

### Task 8: Overview screen

**Files:** Frontend `app/[locale]/(portal)/overview/page.tsx`, `components/overview/*`, `lib/overview-api.ts` and the message files. The `[section]` placeholder stays for non-admins. Test `tests/overview.test.tsx`.

**Interfaces:**
- Admins see the portfolio strip, then the project dashboard for the selected project.
- The project dashboard has 8 tiles in spec §7.2 order. Each tile links to its screen, reusing the existing `FinishTrend`, `EarnedValuePanel`, `Money` and `DualDate`.
- Non-admins get today's placeholder.
- EN/AR, RTL.
- A tile marked `not_licensed` shows "Not in your licence".

- [ ] **Step 1: Write failing tests.**
  - `admin sees portfolio and eight tiles`
  - `tiles link to their screens`
  - `non-admin sees placeholder`
  - `not licensed tile`
  - `arabic rtl and numbers keep sign`
- [ ] **Steps 2–4: RED, implement, GREEN** (`pnpm test`, typecheck, lint).
- [ ] **Step 5: Commit** `feat(web): admin Overview dashboard`

### Task 9: Platform console screens and import check

**Files:**
- Backend: `app/pmo/profile_check.py` (the logic moved from `evals/pmo/check_profile.py`, with evals importing it), `app/platform/import_check_api.py`.
- Frontend: `app/[locale]/(portal)/platform/{ai,companies,import-check}/page.tsx`, `lib/platform-api.ts`.
- Tests: `tests/platform/test_import_check_api.py`, `frontend/tests/platform.test.tsx`.

**Interfaces:**
- `POST /platform/import-check` takes a multipart file and `profile_key`, and needs `platform_owner`. It returns `{header_row, mapping, missing_required, skips: [{row, reason}]}` (first 20 skips). Nothing is stored. The size limit is the same as for uploads.
- `GET /platform/companies` is read-only and needs `platform_owner`. It returns the same fields as `company list`.
- The platform menu shows only for `platform_owner`, with three pages:
  - **AI settings:** the form from Task 2's API, with a masked key and a "Test connection" button.
  - **Companies:** a read-only list, plus the exact CLI commands to create or wipe a company.
  - **Import check:** pick a profile and a file, then show the result.

- [ ] **Step 1: Write failing tests.**
  - Backend:
    - `test_import_check_stores_nothing`
    - `test_import_check_needs_platform_owner`
  - Frontend:
    - `platform menu only for owner`
    - `key field never shows saved key`
    - `test connection shows result`
    - `companies list shows cli commands`
    - `import check renders mapping and skips`
- [ ] **Steps 2–4: RED, implement, GREEN.**
- [ ] **Step 5: Commit** `feat(platform): console screens — AI settings, companies, import check`

### Task 10: "Coming next" preview

**Files:**
- `frontend/public/preview/index.html`: a cleaned copy of the HTML demo, with Manara branding. It keeps only the analytics, predictions and models pages.
- `app/[locale]/(portal)/preview/page.tsx`, which frames it with the banner.
- The menu item, shown to admins only.
- Test `tests/preview.test.tsx`.

- [ ] **Step 1: Write failing tests.**
  - `preview admin only`
  - `banner always visible en and ar`
  - `preview html has no Bina or Murshed`
- [ ] **Steps 2–4: RED, implement, GREEN.**
- [ ] **Step 5: Commit** `feat(web): Coming next preview on sample data`

### Task 11: Laptop run kit

**Files:**
- Create:
  - `laptop/docker-compose.laptop.yml`;
  - `laptop/Caddyfile.tmpl`;
  - `laptop/keycloak/realm-manara.json`, with no users, clients `bina-web`, `bina-directory` and `manara-provisioning`, and the realm role `platform_owner`;
  - `laptop/manara.ps1`;
  - `laptop/README.md`.
- Modify:
  - `frontend/lib/auth.ts`: read the OIDC issuer and client from `/config.json` at runtime, falling back to `NEXT_PUBLIC_*`;
  - `.gitignore`: add `laptop/.env.local`, `laptop/.state/` and `laptop/backups/`.
- Test: `frontend/tests/auth-config.test.ts`, plus `laptop/tests/manara.Tests.ps1` (Pester) for the pure functions.

**Interfaces:**
- **Compose services:**
  - `db`: with an extra `keycloak` database;
  - `s3`;
  - `keycloak`: `start --hostname=https://<addr>/auth --http-relative-path=/auth --proxy-headers=xforwarded`, on Postgres;
  - `mail`;
  - `api` (uvicorn, `BINA_AI_BACKEND=settings`);
  - `worker` (`python -m app.worker`);
  - `frontend` (`next start`);
  - `caddy`, the only published port (443), with internal TLS.

  Memory limits per service total ≤ 3 GB.
- **`manara.ps1` subcommands:**
  - `setup`: asks for the address (default `<hostname>.local`) and the owner's email and password; generates `laptop/.env.local` (secrets key, DB, Keycloak and S3 passwords, client secrets); builds the images; runs migrations; then runs `owner create` and `demo-users`.
  - `up`, `down` and `status`. `status` shows health and the URL to share.
  - `address <name-or-ip>`: rewrites the Caddy config, the Keycloak hostname and redirect URIs, and `config.json`, then restarts.
  - `backup [-Passphrase]`: writes `pg_dump` of both databases and the S3 data to `D:\ManaraBackups\<date>`, encrypted.
  - `restore <folder>`.
  - `demo seed|reset`.
  - `company …`: passes through to `python -m app.platform`.
  - `logs [service]`.
- **Firewall.** One inbound rule for TCP 443 on Private profiles only, added after a confirmation prompt.
- **`/config.json`** is served by Caddy from `laptop/.state/config.json`, as `{oidcIssuer, oidcClientId, apiBase}`.

- [ ] **Step 1: Write failing tests.**
  - Vitest:
    - `auth uses config.json when present`
    - `falls back to env`
  - Pester:
    - `New-EnvLocal makes all secrets`
    - `Set-Address rewrites caddy keycloak and config`
    - `Get-MemoryBudget totals at most 3GB`
- [ ] **Steps 2–4: RED, implement, GREEN.** Also run `docker compose -f laptop/docker-compose.laptop.yml config` and expect it to validate.
- [ ] **Step 5: Commit** `feat(laptop): one-command run kit with HTTPS, runtime sign-in config and backups`

### Task 12: Laptop end-to-end check

**Files:** Create `laptop/tests/laptop-smoke.spec.ts` (Playwright, run against the laptop stack) and `laptop/SMOKE.md`.

- [ ] **Step 1: Write the smoke spec**, against `https://<addr>`:
  - `demo-admin` signs in.
  - Overview shows the portfolio strip, 8 tiles, a finish trend with at least 2 points, and SPI and CPI numbers.
  - The Notices page shows "Watching the other side" with a late notice.
  - The preview banner is visible.
  - The owner signs in, sees the platform menu, and AI settings shows "No key".
  - Test connection without a key gives a clear message.
  - `demo-viewer` sees no Overview tiles and no platform menu.
- [ ] **Step 2: Run the stack on this host.**
  1. `laptop/manara.ps1 setup` with test inputs.
  2. `laptop/manara.ps1 up`, then `laptop/manara.ps1 demo seed`.
  3. Run the spec with `PLAYWRIGHT_BROWSERS_PATH=D:/dev/ms-playwright`.

  Expect PASS. Record each container's memory use (`docker stats --no-stream`) in `SMOKE.md`.
- [ ] **Step 3: Run the whole suite.**
  - Backend: `-m "not live and not slow"`, ruff and mypy.
  - Frontend: `pnpm test`, typecheck and lint.
  - The existing Playwright specs.
  - The evals with the fake backend.
- [ ] **Step 4: Commit** `test(laptop): end-to-end smoke of the laptop stack`

---

## Done when

- All 12 tasks are reviewed and CI is green on the branch. The laptop smoke is a documented manual run: `SMOKE.md` records its result and the memory figures.
- On the laptop, the owner can:
  - `setup`, then `up`, then `demo seed`;
  - present the Overview;
  - set the Claude key in the console and test it;
  - `company create` for a customer;
  - check a customer file;
  - `company wipe` at the end.
- **Owner hand-offs:**
  - the Anthropic API key, entered in the console;
  - approving the Windows firewall prompt;
  - closing heavy apps before a customer session;
  - customer sample exports.
