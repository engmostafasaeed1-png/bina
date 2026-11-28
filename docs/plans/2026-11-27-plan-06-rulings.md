# Plan 06 — rulings made during the build

Collected from the build ledger on 2026-11-27. Each is a decision the controller made on the owner's behalf, with what it costs if wrong. Pre-flight rulings F1–F38 settled conflicts in the plan before Task 1; the task rulings and the final fix-wave ruling follow; parked minors close the file.

## Pre-flight rulings


**F1 Migration 0030 grants.**
- What to do: in 0030, for each new table, `revoke all on <t> from bina_app`, then grant:
  - `platform_settings`: select, update (and insert only if needed; the row is inserted by the migration);
  - `ai_usage` and `platform_events`: select, insert, plus `usage` on their id sequences.
  The downgrade drops the tables.
- Why: the default privileges from 0001 grant delete as well.
- Cost if wrong: the runtime role can delete usage and erase spend history, and the Task 1 test fails.

**F2 Unavailable reasons as error codes.**
- What to do:
  - `UnavailableBackend` returns `status="error"` with `error_code` set to the reason itself: `no_ai_key`, `ai_off` or `spend_cap_reached`. There is no separate `reason` field.
  - Register, letters and drafting store that code on the row as they do today.
  - QA `_classify` passes the code through.
  - `pmo/links.py` treats these three codes as job-ending, not as skip-and-continue: the job fails at once, without retries, and `proposal_state` exposes the code.
  - Add EN and AR texts for the three codes in every error map that has `ai_unavailable` (3 maps in `messages/*.json`, plus the PMO codes list and its test).
- Why: the rows have one `error_code` column; `ai_unavailable` triggers 5 retries in links and is generic in the UI.
- Cost if wrong: customers see "unavailable, try again" instead of "not set up", and links jobs churn.

**F3 `ai_off`.**
- What to do: keep `ai_off` as a third code, with the text "AI is switched off for this company". Amend the Global Constraints and Review Focus wording to list three codes.
- Why: the plan contradicts itself, and "off" is a real state.
- Cost if wrong: small (wording).

**F4 Cap checked per call; Claude clients cached.**
- What to do:
  - `UsageRecordingBackend` checks `month_spend_usd >= cap` before every call and returns `spend_cap_reached` when it is.
  - It records usage after the call, in its own short transaction on `get_engine()`.
  - `ClaudeBackend` instances are cached per (key fingerprint, model) and closed on change and at shutdown.
- Why: Review Focus 2, and a links job makes up to 40 calls.
- Cost if wrong: the cap is overrun inside one job, or connections leak.

**F5 Tenant-aware backend in worker and API.**
- What to do:
  - Replace `WorkerContext.backend` with `ctx.backends: BackendResolver` and `await ctx.backends.for_tenant(job.tenant_id)` at each worker call site (register, letters, drafting, links).
  - In QA, resolve the backend from `user.tenant_id` (keep the `get_model_backend` dependency for test overrides).
  - The signature becomes `backend_for(tenant_id) -> ModelBackend`, reading `platform_settings` with a plain session on `get_engine()` (no RLS).
  - Keep `get_backend(settings)` for the `claude` and `fake` modes and for `evals/notices/run.py`, which imports it.
- Why: the code has no session factory, and handlers get no tenant today.
- Cost if wrong: Task 3 rewires the wrong layer, or the evals break.

**F6 Demo truth lives in the database, not on disk.**
- What to do: 0030 adds `platform_settings.demo_seed_day date null` and `demo_seed int null`. `ScriptedDemoBackend` rebuilds the truth deterministically with `build_demo_pack(demo_seed_day, demo_seed)`, cached in the process, and drops `app/demo/pack/`.
- Why: the seed runs in a one-off container, and `/app` in the image belongs to the build.
- Cost if wrong: the worker cannot load the truth and demo AI steps give empty or fake answers.

**F7 Scripted matching by content.**
- What to do:
  - `match` pairs items by codes in `MatchItem.text`, such as activity code ↔ element code, as `frontend/e2e/notices_harness.py::ScriptedBackend` does.
  - Letters are filed with titles that start with the mail number, and `extract(task="letter_events")` keys on `documents[0].title`.
  - Register records cite page 1 of the contract document sent, so none are dropped as uncited.
  - Drafts are `extract(task="notice_letter")`.
  - Reuse the harness's patterns.
- Why: database ids do not exist when the pack is built.
- Cost if wrong: no links and no events get proposed, so the Overview tiles stay empty.

**F8 Task 3 tests a demo backend factory.**
- What to do: rename the test to `test_demo_tenant_gets_demo_backend`. It asserts that `backend_for` returns what an injectable `demo_backend_factory` builds (FakeBackend until Task 4). Task 4 adds `test_backend_for_demo_is_scripted`.
- Why: TDD order. Task 4 lands after Task 3.
- Cost if wrong: Task 3 cannot go green honestly.

**F9 Demo PDFs without dev dependencies.**
- What to do:
  - Commit a pre-rendered English FIDIC 2017 demo contract PDF under `app/demo/data/`, built once with `evals.notices.build_pdfs` (the build command goes in a docstring). It ships with the image because `app/` is copied.
  - Letter PDFs come from synth's dependency-free `_plain_pdf`.
  - No `fpdf2` or `uharfbuzz` at runtime.
- Why: the image installs `--no-dev`.
- Cost if wrong: `seed` crashes in the container with `ModuleNotFoundError: fpdf`.

**F10 Issuing dev licences.**
- What to do: add `app/platform/dev_licence.py: issue_dev_licence(tenant_id, customer, seats, modules, days) -> str`. It:
  - refuses unless `keys.is_dev_build()`;
  - reads the private key from `BINA_DEV_LICENCE_KEY_FILE`, a file the run kit mounts read-only into CLI containers only, sourced from `backend/tests/fixtures/licence-dev-keys/dev-private.pem`;
  - builds the payload the way `tools/licence/cli.py::_issue` does, with `edition="saas"`;
  - signs it with `envelope.encode`;
  - installs it with `app.licensing.cli.upload`.

  No key material goes under `app/`, because the release scan greps for `PRIVATE KEY`.
- Why: no existing CLI function issues licences, and the key is not in the image.
- Cost if wrong: seed and company create cannot license tenants, or a private key ships in `app/`.

**F11 Laptop images are dev builds.**
- What to do: Task 11 builds the backend with `--build-arg BINA_BUILD=dev` and sets `BINA_EDITION=saas`. `manara.ps1 status` shows the dev-build fact.
- Why: the release build strips the dev key, and `require_release_keys()` aborts because `RELEASE_KEYS` is empty.
- Cost if wrong: api and worker fail to start.

**F12 Seed takes users as a parameter.**
- What to do:
  - `seed(owner_engine, store, directory: Directory, users: DemoUsers)`, where `DemoUsers = {admin, planner, viewer: user_id}`. Tests pass a `FakeDirectory` and fixed ids.
  - Task 5 defines the `--users-json` schema, and Task 6's `demo-users` writes it.
  - The real run order is `setup` (`owner create`, `demo-users`) → `up` → `demo seed`.
- Why: Task 5 comes before Task 6, and `seats.assign` checks the user in the directory.
- Cost if wrong: Task 5 blocks on Task 6, or seats fail with `unknown_user`.

**F13 Reset keeps the tenant.**
- What to do:
  - `reset` = `wipe_tenant` (rows and objects only), keeping the `tenants` row, its id and `demo_tenant_id`, then re-seeding into the same tenant.
  - `seed` refuses when `demo_tenant_id` is set *and* that tenant has projects ("already seeded, use reset").
  - The seed creates the tenant only when `demo_tenant_id` is null.
  - The test also asserts the id is unchanged.
- Why: Keycloak demo users carry the `tenant_id` attribute, and seed and reset otherwise contradict each other.
- Cost if wrong: demo users are orphaned after the first reset and cannot sign in.

**F14 Internal Keycloak URL.**
- What to do:
  - Add `BINA_OIDC_INTERNAL_URL` (default empty, meaning "derive from the issuer"), e.g. `http://keycloak:8080/auth`.
  - `auth.fetch_jwks`, `KeycloakDirectory` and the provisioning client use it. The `iss` check stays on `oidc_issuer`.
  - Keycloak runs with `--hostname-backchannel-dynamic=true` so internal discovery returns internal endpoints.
  - Add `provisioning_client_id` and `provisioning_client_secret` settings, given to the CLI container only.
  - The backend change lands in Task 2's `config.py` edit; Task 11 wires it.
- Why: inside containers, `<host>.local` does not resolve and Caddy's internal CA is not trusted.
- Cost if wrong: every sign-in on the laptop fails with 503 "sign-in service unavailable".

**F15 `address` uses the admin API.**
- What to do: `manara.ps1 address`:
  - rewrites `.env.local` (`KC_HOSTNAME`, `BINA_OIDC_ISSUER`, `BINA_PUBLIC_APP_URL`), the Caddyfile and `config.json`;
  - updates `bina-web` `redirectUris` and `webOrigins` through `kcadm.sh` inside the Keycloak container;
  - restarts keycloak, api, worker and caddy.

  The Pester test checks the kcadm command it would run.
- Why: `--import-realm` skips a realm that already exists, so file edits are ignored after first start.
- Cost if wrong: Review Focus 5 fails: redirect URI invalid, or token issuer mismatch.

**F16 Keycloak production mode.**
- What to do: run `start --import-realm --http-enabled=true --proxy-headers=xforwarded --hostname=https://<addr>/auth --http-relative-path=/auth --hostname-backchannel-dynamic=true --health-enabled=true`, with these settings:
  - `KC_DB=postgres` and its URL and credentials;
  - the healthcheck on management port 9000 (`/auth/health/ready`);
  - `JAVA_OPTS_KC_HEAP` capped.

  The `db` service gets a second init script that creates the `keycloak` role and database. Init scripts run on an empty volume only, so `setup` creates them idempotently on an existing volume. Caddy blocks `/auth/admin*` from the network.
- Why: production mode refuses plain HTTP without `--http-enabled`, and dev-mode health is on 8080.
- Cost if wrong: Keycloak will not start, or its admin console is exposed on the LAN.

**F17 Laptop realm content.**
- What to do: `realm-manara.json` copies from `realm-bina.json`:
  - the `tenant_id` and `audience-bina-web` mappers on `bina-web`;
  - the user-profile component declaring `tenant_id` (admin-only edit);
  - the `bina-directory` service-account user with `view-users` and `query-users`.

  It adds:
  - `manara-provisioning` (confidential, service account with `manage-users`, `view-users`, `query-users`; secret `${MANARA_PROVISIONING_CLIENT_SECRET}`);
  - realm role `platform_owner`;
  - `bina-web` redirect URIs and web origins from `${MANARA_ORIGIN}`;
  - `sslRequired: external`;
  - no other users.
- Why: the plan lists only clients and the role.
- Cost if wrong: tokens lack `tenant_id` or `aud` (403 or 401 everywhere), and the CLI cannot create users.

**F18 Runtime OIDC config.**
- What to do:
  - `config.json` = `{oidcIssuer, oidcClientId}`. Drop `apiBase`: `lib/api.ts` hard-codes `/api`, and Caddy serves it.
  - `redirect_uri` and `post_logout_redirect_uri` derive from `window.location.origin`.
  - `createAuth` takes an async `makeManager` that fetches `/config.json` once (falling back to `NEXT_PUBLIC_*` on 404), and memoises the promise. Keep `getAuthConfig(env)` for tests.
  - Caddy routes `/api/*` straight to `api:8000` with the prefix stripped (`handle_path`) and a 10-minute response timeout, so the build-time `rewrites()` value does not matter.
- Why: `NEXT_PUBLIC_*` and rewrites are fixed at build time, and the redirect URIs change with the address.
- Cost if wrong: an address change needs a rebuild, or sign-in redirects to the old host.

**F19 Frontend Dockerfile.**
- What to do: Task 11 adds `frontend/Dockerfile`:
  - multi-stage node 22 with pnpm, `next build`, and `output: "standalone"` in `next.config.ts`;
  - runs `node server.js` as non-root;
  - a test asserts `output === "standalone"` in `next-config.test.ts`.
- Why: compose's `frontend` needs an image, and standalone keeps memory and image size down.
- Cost if wrong: Task 11 cannot bring up the stack.

**F20 Owner URL optional at runtime.**
- What to do: `database_owner_url` becomes optional (default `""`). The migrations, the licensing CLI, `app.demo` and `app.platform.cli` raise a clear error when it is empty. Compose gives the owner URL and the provisioning secret only to one-off CLI containers, never to `api` or `worker`. Add a test that `Settings()` loads without it.
- Why: the constraint "web API never gets owner rights" against a required field.
- Cost if wrong: either the api holds owner rights (a security defect) or it does not start.

**F21 Route-walk test exempts `/platform`.**
- What to do: in `test_every_mutating_route_is_guarded`, `/platform` routes assert zero `module_guard`s, as `/licence` does. Platform routes carry `require_platform_owner` instead. Task 2 changes the test.
- Why: the Platform tenant has no licence, and platform routes are not tenant features.
- Cost if wrong: the suite goes red, or a fake `module_guard("core")` is added.

**F22 Overview licence gate.**
- What to do: no router-level `module_guard`. The handler loads `state.load_entitlements`. It answers 403 `module_not_licensed` when neither `pmo` nor `notices_claims` is readable, and otherwise marks each block `{"unavailable": "not_licensed"}`. GET routes are outside the route-walk check.
- Why: `module_guard` takes one scope.
- Cost if wrong: a notices-only tenant gets 403 on the whole Overview.

**F23 Owner's shell.**
- What to do:
  - Add `is_platform_owner` to `/me/entitlements`. It must work for a tenant with no licence, and `/me` must not 403 the owner.
  - The nav shows platform items only for it.
  - A user with `platform_owner` and no company roles lands on `/platform/ai` and sees only platform items. No Core links that would 403.
- Why: nav reads `/me`, not token roles. Otherwise the owner's home is a Core landing whose links all 403 and fill `audit_events` with `permission.denied`.
- Cost if wrong: a confusing console, and audit noise in the Platform tenant.

**F24 Overview routing.**
- What to do: remove `overview` from `COMING_SOON_SLUGS` (set `enabled: true` for admins). `overview/page.tsx` renders `<ComingSoon/>` for non-admins. `buildNavItems` computes `enabled` and the "Soon" badge per role (`is_admin`). `preview` uses the existing `adminOnly`.
- Why: a static `overview` route shadows `[section]` for everyone.
- Cost if wrong: non-admins hit admin API 403s, or the build has route conflicts.

**F25 Wipe scope.**
- What to do: `wipe_tenant`:
  - deletes objects under both `"{tenant_id}/"` and `"tenants/{tenant_id}/"` (the letterhead key);
  - excludes platform tables (`ai_usage` keeps spend history, so a wipe cannot reset the month's spend and evade the cap; `platform_events`);
  - refuses when the tenant has `queued` or `running` jobs, unless `--force`, which cancels queued ones first;
  - orders deletes by foreign keys, ignoring self-references (`cost_lines.superseded_by` is deferrable), with `SET CONSTRAINTS ALL DEFERRED`, in one transaction.

  Tests cover the letterhead object and the `ai_usage` survival.
- Why: the key layouts and the cap anti-goal.
- Cost if wrong: an orphaned letterhead file (a data-retention defect), or the spend cap can be bypassed.

**F26 Seed calls and waits.**
- What to do:
  - The seed calls `create_import(...)` directly with `starlette.datastructures.UploadFile` objects.
  - It stores the PMO mappings first, or calls `confirm_mapping` whenever an import stops at `needs_mapping`, and waits for `done` or `needs_mapping`.
  - It sets the project's ERP currency and system before Fusion imports.
  - It confirms duties (factor `confirm_duty`'s body into `register.confirm_duty(session, user, duty_id, ...)`, used by the router and the seed) before filing letters.
  - `seed(..., drain=None)`: the CLI waits on the worker container. Tests pass `drain` that runs `run_worker(..., once=True)` in-process with the scripted backend until the queue is empty.
- Why: route-only logic, mapping stops, `RegisterNotConfirmedError`, and the jobs need a worker.
- Cost if wrong: the seed times out or fails part-way.

**F27 Demo tenant always scripted.**
- What to do: keep it as the plan says (spec 12.1 and 12.4). Say in the console that the demo company always uses the scripted AI.
- Why: removes the ambiguity with spec 7.4.
- Cost if wrong: small.

**F28 CLI inputs.**
- What to do:
  - `company create` gets `--country {SA,AE,EG}` (default SA). `owner create` makes the Platform tenant with SA.
  - Passwords are read from stdin or generated, and printed once. They are never argv, because `docker compose run` argv shows in the process list and in PowerShell history.
  - Keycloak temporary passwords use `temporary: true`.
  - `company list` excludes the Platform and demo tenants or labels them.
- Why: `tenants.country` is NOT NULL with a check, and secret hygiene.
- Cost if wrong: an insert error, or leaked passwords.

**F29** Merged into F28. No separate ruling.

**F30 Pricing and test call.**
- What to do:
  - `PRICES` holds the three current models, dated 2026-11-03. Haiku 5.5 is tiered by prompt size ($0.10 / $0.50 up to 100K input tokens, $0.50 / $2.50 above).
  - Estimate with the `model` the result reports, since `ClaudeBackend` sends the server-side fallback beta and a fallback model may answer. An unknown model falls back to the highest price.
  - Add `ClaudeBackend.ping() -> str | None`, which makes one `max_tokens=1` call. A 200 with `stop_reason` `max_tokens` is ok. Thinking on Opus 5.5 cannot be disabled, so do not send `thinking`. On failure it returns the Anthropic error type (`authentication_error`, `permission_error`, `not_found_error`, `rate_limit_error`, or `connection_error`) without the message text.
- Why: `_call` hides provider codes, and the price tiers.
- Cost if wrong: the cap is mis-estimated, or the console shows "unavailable" for a bad key.

**F31 Memory.**
- What to do: the budget is in `Get-MemoryBudget`:
  - Keycloak 768 MB (heap capped at 512 MB);
  - db 512 MB, api 384 MB, worker 384 MB, frontend 256 MB;
  - s3 256 MB, caddy 64 MB, mail 64 MB;
  - total about 2.7 GB.

  Measure in Task 12.
- Why: Keycloak's JVM is the largest risk.
- Cost if wrong: out-of-memory kills during a demo.

**F32 Preview HTML.**
- What to do: commit a cleaned copy of `demo/pmo-demo.html` (that source is untracked) with Manara branding and fonts inlined or using a system stack. Add a test asserting no `http(s)://` external loads and no Bina, Murshed, بناء or مرشد. Serve it in an iframe under the banner.
- Why: the offline anti-goal and the branding rule.
- Cost if wrong: broken fonts offline, and a wording defect.

**F33 `profile_check` API.**
- What to do: `app/pmo/profile_check.py: check_file(profile, path, sheet, encoding) -> ProfileCheck` (a dataclass). `evals/pmo/check_profile.py` keeps its CLI and `main`, printing from the dataclass. The API writes the upload to a `NamedTemporaryFile`, deleted in `finally`, with the size limit from `uploads`.
- Why: the current function prints, and the existing tests import `main`.
- Cost if wrong: duplicated logic, or broken eval tests.

**F34 Moving synth.**
- What to do: `app/demo/synth.py` holds the generators with a `start: date` parameter. `evals/pmo/synth.py` stays as a re-export shim with today's default `PROJECT_START`, so the 17 test modules and the e2e fixtures keep byte-identical output.
- Why: there are many importers.
- Cost if wrong: a wide test breakage in Task 4.

**F35** None. No separate ruling.

**F36 Overview test speed.**
- What to do: `test_project_overview_blocks_from_seeded_data` uses a session-scoped seeded fixture, or is marked `slow` with a fast fixture-based variant kept in the default run.
- Why: the seed drains many jobs.
- Cost if wrong: a slow CI and memory pressure on this laptop.

**F37** None. "Admin-only" holds through `require_roles()` (section A).

**F38 Secrets key format.**
- What to do: `New-EnvLocal` writes `BINA_SECRETS_KEY` as urlsafe base64 of 32 random bytes (`+`→`-`, `/`→`_`). The backend treats an invalid key like a missing one (`SecretsKeyMissing`, a clear 500 code).
- Why: Fernet raises `ValueError` otherwise.
- Cost if wrong: the console 500s on the first save.


## Rulings during tasks and the final review

- Ruling T1-R1 (carry to Task 11): the laptop stack uses its own compose project name and named volumes (e.g. project `manara-laptop`), never the dev `ai-construction` DB, because tests downgrade/upgrade and reset platform_settings on the shared dev DB. — cost if wrong: owner's saved key wiped by a test run.
- Task 5: review spec ✅, Needs fixes — I-1 seed adopts any tenant_id from users file when demo_tenant_id null (could hijack customer/Platform tenant). Rulings: accept tenant-scoped drain (replaces run_worker once); period-less duties stay proposed (OK); platform_events for reset wipe -> Task 6.
- Ruling T7-R1 (I-1): watching.received/late and theirs_late count ALL received other-side clocks (own query, no 28-day window). — cost if wrong: one query.
- Ruling T7-R2 (I-2): change_records returns by_status: [{status (raw), count}] ordered by count; approved = records whose normalised status (lowercase, trimmed, punctuation-collapsed) starts with "approved" or equals "closed approved"/"closed - approved"; value = sum of approved amounts per currency; drop "open". — cost if wrong: a status mapping edit.
- Ruling T8-R1: add a project filter — GET /deadlines?project_id=… (backend, CAN_READ, tenant-scoped); /notices honours ?project=<id> with a clearable "Project: <name>" chip and shows the project name; when filtered by project, received notices are shown without the 28-day window so counts match the tile. Tiles link with the filter. Also: M-2 null skipped shows "—"; Arabic: "As of" → "حتى", deadline labels agree with مهل ("متأخرة", "تستحق"), "الصفوف المتخطاة", tanween spelling consistent with existing strings. — cost if wrong: one filter.
- Ruling T11-R1: accept view-realm on manara-provisioning (read-only, needed for role reads). — cost if wrong: one realm role.
- Ruling T12-R1: the dev DB seat state belongs to the owner (seat added for their account) and is not reset. Existing Playwright specs run on a fresh, separate e2e stack if backend-in-docker.sh can be pointed at its own compose project/volumes without touching dev; otherwise they are verified by CI on the fresh DB at push time, recorded in SMOKE.md — cost if wrong: an e2e regression caught only at CI.
- Ruling T12-R2: provisioning may hold/grant manage-users (spec allows, T11-R1); the probe must cover every realm-management client role and realm roles platform_owner, admin, and default composite, asserting 403 for all except the allowed set.
- Verified (controller): provisioning secret is in compose only for keycloak (realm import) and cli; api/worker do not receive it.
- Ruling T12-R3: provisioning may grant platform_owner/admin realm roles — accepted by design (spec §12.2/§12.7, CLI owner/company create); boundary is secret custody (cli container + .env.local only). Amend T12-R2: allowed 204 set also includes query-clients/groups/realms and KC default realm roles (effective-role check). Cost if wrong: stolen .env.local mints owner — but it already holds DB/KC admin secrets.
- Ruling FW-R1: one fix wave covers A-I1, B-I1/C-I3, B-I2, C-I1 (warn + MANARA_BIND_IP, docs; no host firewall changes by agents), C-I2, plus small local demo-day/safety minors from the three files (reset with dead worker, scrypt param bound, raw backslash, kcadm stderr, SMOKE notes). Larger minors parked to the rulings doc. Cost if wrong: a parked minor surfaces later as a follow-up.

## Residual minors accepted after the fix-wave re-review

- Docker firewall rule matched by display name (laptop/manara.ps1); real controls are MANARA_BIND_IP=127.0.0.1 and the wf.msc step in the README.
- A replaced (not cleared) AI key keeps a running job on its cached client until the job ends (backend/app/ai/usage.py).
- The worker check trusts the healthcheck window (laptop/manara.ps1).
- Possible test leftovers in the dev DB from an interrupted RED run — owner to check (tenants named 'Real Customer Co' or 'Demo — Wadi Al-Noor Contracting'; platform_settings id=1 pointers).

## Parked minors (left alone, per FW-R1)
- A M-1: the column-level grant on `platform_settings` lets bina_app update `demo_tenant_id` — `backend/alembic/versions/0030_platform.py`
- A M-2: `company user add` accepts the demo tenant — `backend/app/platform/cli.py`
- A M-3: a stored key that cannot be decrypted shows as "ok", and the worker raises instead of failing closed — `backend/app/platform/ai_settings_api.py`, `backend/app/ai/gateway.py`
- A M-4: a lasting failure to insert usage is swallowed, so the cap never trips — `backend/app/ai/usage.py`
- A M-5: a key or model change can close a client that a running QA request is using — `backend/app/ai/gateway.py`
- A M-6: refusals on `/platform/*` are not audited — `backend/app/platform/auth.py`
- A M-7: the import check uses the full 512 MB limit on the api container — `backend/app/platform/import_check_api.py`
- A M-8: other licensing CLI commands do not use `require_owner_url()` — `backend/app/licensing/cli.py`
- A M-9: data health hides failed imports — `backend/app/overview/api.py`
- A T3-b and T3-d: calls that time out are not recorded, and ping bypasses usage; neither is documented yet — `backend/app/ai/usage.py`
- A T6-R3 to R5, M6 and M7: CLI wipe and event-log edge cases — `backend/app/platform/cli.py`
- B 2: the heartbeat stays fresh while the database is unreachable — `backend/app/worker/main.py`
- B 3: the default CMD of the backend Dockerfile needs `--factory` — `backend/Dockerfile`
- B 4: "Bina Contracting" in `MAIL_ORGS` — `backend/app/demo/synth.py`
- B 5: the `demo_slot` fixture nulls the shared dev `demo_tenant_id` during tests — `backend/tests/demo/test_seed.py`
- B 6: "schedule" counts as a delay word, before cost — `backend/app/demo/scripted.py`
- B T5 m4 to m10: force does not stop a running job, plus other seed edge cases — `backend/app/demo/seed.py`, `backend/app/demo/wipe.py`
- C M-1: `/api/docs` and `openapi.json` are open on the LAN — `backend/app/main.py`, `laptop/Caddyfile.tmpl`
- C M-2: the browser may offer to save the Claude key — `frontend/app/[locale]/(portal)/platform/ai/page.tsx`
- C M-3: a missing `config.json` silently falls back to localhost — `frontend/lib/auth.ts`
- C M-4: `.env.local` inherits the drive's ACL — `laptop/manara.ps1` (`Write-TextFile`)
- C M-5: the preview footer says the Arabic wording is unreviewed — `frontend/public/preview/index.html`
- C M-6: the top bar still says "Bina" — `frontend/components/shell/TopBar.tsx`
- C M-8: `OwnerGate` misreports a failed `/me` — `frontend/components/platform/OwnerGate.tsx`
- C M-9: an unhealthy worker is never restarted, and `status` does not point at `up` — `laptop/docker-compose.laptop.yml`, `laptop/manara.ps1`
- C M-10: devices that accepted the certificate warning see it again after 12 h — `laptop/README.md`
- C M-11: reminder emails stay in MailPit — `laptop/README.md`
- T11 m-1, second half: raise scrypt n to 2^17 (not done: backups already written with 2^15 would then need both accepted) — `laptop/db/manara_backup.py`
- T11 m-4: restore has a window between verify and decrypt — `laptop/db/restore.sh`
- T11: Keycloak `--optimized`, and `completeSignIn` retry (M-7) — `laptop/docker-compose.laptop.yml`, `frontend/lib/auth.ts`
- T12: an optional compose-config check for secret custody in the probe — `laptop/tests/probe-provisioning.ps1`
- T7 M-2, M-4, M-8 to M-10, T8 m-1 and m-3, T9 items, T10 preview generator: as triaged "can wait" in the review files — `backend/app/overview/`, `frontend/components/`

