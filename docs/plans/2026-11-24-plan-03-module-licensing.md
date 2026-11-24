# Plan 03 — Module Licensing Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Each tenant runs under a vendor-signed licence file that names its modules, seat mode and seat counts, its dates and a grace period. Bina enforces the licence offline in the API, the worker and the UI, and admins assign seats on a Licence & seats screen. Deadline reminders never stop.

**Architecture:** A new `app/licensing` package. It verifies Ed25519-signed `.bina-licence` files against built-in public keys and keeps every accepted licence (current, pending, history) and the seats in tenant-isolated tables. It computes one `Entitlements` value per request. A router-level `module_guard(scope)` dependency enforces licensed / seat / read-only next to `require_roles`, with a small deadline allow-list. The worker checks the same entitlements before AI jobs and sends the expiry warning emails. A vendor CLI (`backend/tools/licence`) creates keys and issues licences. An install command provisions an on-premise tenant. Next.js builds its menu, banner and admin screen from `GET /me/entitlements`.

**Tech Stack:** as Plans 01–02. Ed25519 comes from `cryptography`, which is already installed through `pyjwt[crypto]`; add it as a direct dependency. No new service.

**Spec:** `docs/specs/2026-11-23-plan-03-module-licensing-design.md` (approved 2026-11-23), parent `docs/specs/2026-11-22-ai-construction-platform-design.md`. Plan 02 (`docs/plans/2026-11-23-plan-02-notices-and-claims-engine.md`) is merged first; Tasks 11–16 of it exist.

## Global Constraints

- Every Plan 01 and Plan 02 Global Constraint still holds.
- Module catalogue keys: `notices_claims`, `tender_analysis`, `contract_risk`, `quote_levelling`, `pmo`. Unknown keys in a licence are ignored with a warning. **Core** (sign-in, projects and contracts, document upload and storage, settings, the licence screen, Q&A) is always on and needs no seat.
- Licence file: one text file `.bina-licence`, a JSON payload signed with Ed25519. Fields: `licence_id`, `customer_name`, `tenant_id`, `edition` (`saas` | `on_premise`), `seat_mode` (`pooled` | `per_module`), `modules` (pooled: list of keys plus `seats`; per_module: `{key: seats}`), `starts_on`, `ends_on`, `grace_days` (default 30), `issued_at`, `notes`.
- An upload is accepted only when the signature is valid, `tenant_id` matches, `edition` equals `BINA_EDITION`, and `issued_at` is newer than every stored licence of the tenant. Every upload, accepted or refused, is audited.
- The real vendor private key never enters the repo or any server. The dev/test private key is committed only under `backend/tests/fixtures/licence-dev-keys/`, labelled DEV ONLY, and is never copied into a release image.
- Dev-key trust is decided at build time only. The Docker build argument `BINA_BUILD=release` (the default in `backend/Dockerfile`) produces an image that contains only the production public keys. The dev public key and every code path that trusts it are absent from that image. No environment variable or setting can enable the dev key. Dev, CI and tests run the dev build (the source tree, where `app/licensing/_build.py` says `BUILD = "dev"`).
- While read-only, the only upload allowed is a signed copy attached to a running clock (`POST /clocks/{clock_id}/signed-copy`); every other upload, `POST /documents` included, is refused. After `notices_claims` is dropped while the licence is active, Core `POST /documents` stays open; only notices uploads (letters) are refused, with `module_not_licensed`, and the signed-copy upload stays open.
- No licence check needs the internet. Licensing never deletes customer data, and never removes a seat unless an admin frees it.
- 403 bodies: `{"detail": <sentence>, "code": "module_not_licensed" | "no_seat" | "licence_expired_read_only"}`. Every denial is audited (`licence.denied`, outcome `refused`).
- Reminder emails are never skipped, cancelled or delayed for a licence reason. Marking a clock as sent stays open in every licence state.
- Roles and seats are separate checks; both must pass. A user without a seat in a module acts as a `viewer` there, `admin` included.
- Warning emails go to tenant admins 30, 14 and 7 days before `ends_on`, on `ends_on`, at grace start and at grace end. Each is sent once per licence and step.
- Read-only copy always says "New deadlines are no longer tracked."
- New tables follow Plan 02's rules: `tenant_id uuid not null`, `enable_tenant_rls(table)`, composite FKs. Migrations start at `0015` (Plan 02 ended at `0014_signed_copies`): 0015 licences, 0016 licence_seats, 0017 jobs_skipped, 0018 licence_notices.

## Review Focus

1. **The server clock is set back on-premise, or a check runs just after midnight on `ends_on` in tenant time.** Status uses `max(tenant today, stored latest date, newest issued_at date)`, and `ends_on` counts as a full licensed day. Test in Task 3.
2. **Two admins assign the last free seat at the same moment.** Exactly one succeeds; the other gets 409 `seat_limit_reached`. Test in Task 4.
3. **A renewal lowers the seat count or switches the seat mode while people hold seats.** Nobody loses access, usage shows `over_by`, and new assignments are refused. Test in Task 4.
4. **Someone edits a stored licence row in the database to add seats.** Rows are verified again on every load; a row that fails is ignored and logged. Test in Task 3.
5. **The licence goes read-only, or a renewal drops `notices_claims`, while a clock is running.** Reminders still send. Mark sent works, including the signed-copy upload through its dedicated route, while a general document upload is refused. Queued register, letter and draft jobs end `skipped`, and their rows show the licence code, not `interrupted`. Tests in Tasks 5 and 6.

---

## File structure

```
backend/app/licensing/
  catalogue.py    module keys, Core, job kind → module                      (Task 1)
  envelope.py     .bina-licence encode/decode, Ed25519 sign/verify           (Task 1)
  payload.py      LicencePayload validation, unknown-key warnings             (Task 1)
  keys.py         release public keys; trusted_keys()                         (Task 1)
  _build.py dev_keys.py   build flavour; dev public key (removed in release)   (Task 1)
backend/Dockerfile backend/.dockerignore   release build                     (Task 1)
  models.py store.py state.py   licences, clock, accept, Entitlements          (Task 3)
  seats.py                      seats, usage, mode switch                     (Task 4)
  router.py                     /licence, /licence/seats, /me/entitlements    (Tasks 3–4)
  enforce.py                    module_guard, LicenceDenied                   (Task 5)
  jobs.py                       job_skip_reason                               (Task 6)
  warnings.py emails.py         expiry warning emails                         (Task 7)
  cli.py __main__.py            install, upload                               (Task 8)
backend/tools/licence/          vendor CLI: keygen, issue, inspect            (Task 2)
backend/alembic/versions/0015…0018
frontend/lib/{entitlements,licence-api}.ts  frontend/components/licence/…     (Tasks 9–10)
frontend/app/[locale]/(portal)/admin/licence/page.tsx                         (Task 10)
```

Test commands are as in Plan 02. Tool: `uv run python -m tools.licence …` from `backend/`.

---

### Task 1: Module catalogue and licence file format

**Files:**
- Create: `backend/app/licensing/{__init__,catalogue,envelope,payload,keys,_build,dev_keys}.py`, `backend/tests/fixtures/licence-dev-keys/{dev-private.pem,README.md}` (README: "DEV ONLY — never trusted in a release build, never copied into an image"), `backend/Dockerfile`, `backend/.dockerignore`
- Modify: `backend/app/config.py`, `backend/pyproject.toml` (`cryptography` direct dependency; mypy `files` adds `"tools"`), `.env.example` (`BINA_EDITION=saas`), `.github/workflows/ci.yml` (job `release-image`), `backend/tests/jwt_helpers.py` (`jwks_patched` sets `BINA_EDITION`)
- Test: `backend/tests/licensing/{test_envelope,test_payload,test_catalogue,test_release_build}.py`

**Interfaces:**
- Produces in `catalogue.py`: `ModuleKey = Literal["notices_claims","tender_analysis","contract_risk","quote_levelling","pmo"]`; `MODULES: tuple[ModuleKey, ...]`; `Scope = ModuleKey | Literal["core"]`; `READABLE_WHEN_DROPPED: frozenset[ModuleKey] = {"notices_claims"}` (owner decision 7); `JOB_MODULES: dict[JobKind, ModuleKey]` mapping `extract_register`, `read_letter` and `draft_letter` to `notices_claims`.
- Produces in `envelope.py`: the file is UTF-8 text with exactly four lines:
  ```
  Bina licence v1
  key: <key_id>
  payload: <base64url of the JSON payload bytes, no padding>
  signature: <base64url of the Ed25519 signature over those exact payload bytes>
  ```
  `def encode(payload_bytes: bytes, key_id: str, private_key: Ed25519PrivateKey) -> str`; `def decode(text: str, trusted: Mapping[str, Ed25519PublicKey]) -> tuple[str, bytes]` returns `(key_id, payload_bytes)`. It raises `LicenceFileError(code)` with code `not_a_licence` (bad shape or base64, or more than 64 KB), `untrusted_key` or `bad_signature`.
- Produces in `payload.py`: pydantic `LicencePayload` with the spec's fields. Rules: `licence_id` is 1–100 characters; `tenant_id: UUID`; `issued_at` is a tz-aware datetime; `starts_on <= ends_on`; `grace_days` is 0–365, default 30; pooled needs `modules: list[str]` and `seats >= 1`; per_module needs `modules: dict[str, int]` with every value `>= 1`; `notes` defaults to `""`. Also `def parse_payload(raw: bytes) -> tuple[LicencePayload, list[str]]`, which returns warnings like `"Unknown module 'crm' ignored"` and keeps catalogue keys only. Invalid input raises `LicenceFileError("invalid_payload")`.
- Produces the build flavour and keys:
  - `_build.py`: `BUILD: Literal["dev","release"] = "dev"`. This is committed as `"dev"`, and the release Docker stage overwrites it with `"release"`.
  - `dev_keys.py`: `DEV_KEY_ID = "dev-1"` and `DEV_PUBLIC_KEY` (PEM of the committed dev pair). The release Docker stage deletes this file.
  - `keys.py`: `RELEASE_KEYS: dict[str, str]` (key id → PEM; empty until the owner runs `keygen`, see Done when) and `def trusted_keys() -> dict[str, Ed25519PublicKey]`. It returns the release keys, plus the dev key only when `_build.BUILD == "dev"`, which is the only place `dev_keys` is imported. The function takes no settings argument, so no runtime configuration reaches it.
  - `def is_dev_build() -> bool` drives the dev-licence banner.
- Release build: `backend/Dockerfile` has `ARG BINA_BUILD=release`. When it is `release`, it deletes `app/licensing/dev_keys.py`, writes `BUILD = "release"` into `_build.py`, and fails the build if any file under `/app` contains the dev key id or the PEM header `PRIVATE KEY`. `backend/.dockerignore` excludes `tests/`, `tools/`, `evals/`, `**/*.pem` and `.env*`, so the dev private key and the vendor tool never enter the build context.
- Settings: `edition: Literal["saas","on_premise"]` (`BINA_EDITION`, required, no default, like `ai_backend`). There is no licence-key setting.

- [ ] **Step 1: Write failing tests:**
  - `test_round_trip_with_dev_key`
  - `test_tampered_payload_is_bad_signature`: flip one base64 character
  - `test_unknown_key_id_is_untrusted`
  - `test_dev_build_trusts_dev_key`
  - `test_release_build_trusts_only_release_keys`: monkeypatch `_build.BUILD = "release"` and make `app.licensing.dev_keys` unimportable; `trusted_keys()` has no `dev-1`, and a dev-signed file is `untrusted_key`
  - `test_no_env_var_enables_dev_key`: with `BUILD = "release"`, setting `BINA_BUILD=dev` and any `BINA_*LICENCE*` variable changes nothing
  - `test_dockerignore_excludes_dev_keys_and_tests`: `.dockerignore` covers `tests/`, `tools/` and `**/*.pem`
  - `test_dockerfile_release_stage_removes_dev_keys`: the Dockerfile defaults `BINA_BUILD=release`, deletes `dev_keys.py`, rewrites `_build.py` and runs the forbidden-content check
  - `test_garbage_and_oversize_are_not_a_licence`
  - `test_unknown_module_ignored_with_warning`: `{"notices_claims": 5, "crm": 3}` gives modules `{"notices_claims": 5}` and one warning
  - `test_pooled_needs_seats`
  - `test_ends_before_starts_rejected`
  - `test_grace_days_defaults_to_30`
  - `test_naive_issued_at_rejected`
  - `test_edition_setting_required`
  - `test_every_job_kind_has_a_module`
- [ ] **Step 2: Run; expect FAIL** (`app.licensing` is missing).
- [ ] **Step 3: Implement.** Generate the dev pair once with `cryptography`, commit the private PEM under `tests/fixtures/licence-dev-keys/` and paste the public PEM into `dev_keys.py`. Add CI job `release-image`, which runs three commands:
  - `docker build --build-arg BINA_BUILD=release -t bina-backend:release backend`
  - `docker run --rm bina-backend:release python -c "from app.licensing.keys import trusted_keys; import importlib.util as u; assert 'dev-1' not in trusted_keys(); assert u.find_spec('app.licensing.dev_keys') is None"`
  - a `grep -rl "PRIVATE KEY" /app` inside the image that must find nothing
- [ ] **Step 4: Run; expect PASS**, then the full suite with the new required setting, then the `release-image` commands locally.
- [ ] **Step 5: Commit** `feat(licensing): module catalogue and signed licence file format`

### Task 2: Vendor licence tool

**Files:**
- Create: `backend/tools/__init__.py`, `backend/tools/licence/{__init__,__main__,cli}.py`, `backend/tools/licence/README.md` (vendor procedure: keep the private key offline, ask for the customer's tenant id, issue, send the file)
- Test: `backend/tests/licensing/test_vendor_tool.py`

**Interfaces:**
- Consumes: Task 1 `envelope.encode/decode` and `parse_payload`. The tool never imports `app.config`, so it runs with no `.env`.
- Produces commands (argparse):
  - `keygen --out DIR --key-id ID`: writes `DIR/ID-private.pem` with mode 0600 and `DIR/ID-public.pem`, and refuses to overwrite.
  - `issue --private-key PATH --key-id ID --tenant UUID --customer NAME --edition saas|on_premise --mode pooled|per_module --modules notices_claims[=N],… [--seats N] --starts YYYY-MM-DD --ends YYYY-MM-DD [--grace-days 30] [--notes TEXT] [--issued-at ISO] [--out FILE]`: `issued_at` defaults to now (UTC), `licence_id` defaults to a new UUID, it validates through `parse_payload` before signing, and writes stdout when `--out` is omitted.
  - `inspect FILE [--public-key PATH]`: prints the payload as indented JSON and `signature: valid | invalid | not checked`.
- Exit codes: 0 means OK. 2 means a usage or validation error, with a one-line message that never prints key material.

- [ ] **Step 1: Write failing tests** (subprocess `python -m tools.licence`):
  - `test_keygen_writes_pair_and_refuses_overwrite`
  - `test_issue_pooled_then_inspect_valid`
  - `test_issue_per_module_counts`: `--modules notices_claims=5,pmo=2`
  - `test_issue_rejects_unknown_mode_exit_2`
  - `test_inspect_with_wrong_public_key_invalid`
  - `test_issued_file_decodes_in_backend`: `envelope.decode` with the dev key accepts it
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run; expect PASS.**
- [ ] **Step 5: Commit** `feat(licensing): vendor tool to create keys and issue licences`

### Task 3: Licence store, status and upload

**Files:**
- Create: `backend/app/licensing/{models,store,state,router}.py`, `backend/alembic/versions/0015_licences.py`
- Modify: `backend/app/main.py` (register router)
- Test: `backend/tests/licensing/{test_store,test_state,test_licence_api}.py`, `backend/tests/licensing/conftest.py` (`issue_text(**overrides) -> str` signs with the dev key from `tests/fixtures/licence-dev-keys/`)

**Interfaces:**
- Produces tables:
  - `licences(id, tenant_id, licence_id text, key_id, file_text text, issued_at, starts_on, ends_on, seat_mode, accepted_by, accepted_at, activated_at null)` with `unique (tenant_id, licence_id)`. The columns are copies for querying; `file_text` is the source of truth.
  - `licence_clock(tenant_id pk, latest_seen date)`.
  - RLS on both. `bina_app` gets insert and select on `licences` and update of `activated_at` only. No delete is granted.
- Produces `store.py`: `async def accept_licence(session, user: CurrentUser, text: str, settings: Settings) -> AcceptedLicence` (row id, payload, warnings, `pending: bool`). It raises `LicenceFileError` with codes from Task 1 plus `wrong_tenant`, `wrong_edition` and `not_newer` (issued_at ≤ max stored issued_at, which includes a re-upload of the same file). It audits `licence.accepted` (data: licence_id, warnings) or `licence.refused` (outcome `refused`, data: code and, if parsed, licence_id) in its own transaction, so the refusal is kept.
- Produces `state.py`:
  - `LicenceStatus = Literal["none","active","grace","read_only"]`.
  - `@dataclass(frozen=True) Entitlements(tenant_id, status, today: date, current: VerifiedLicence | None, pending: list[VerifiedLicence], licensed: frozenset[ModuleKey], ever_licensed: frozenset[ModuleKey], days_left: int | None, grace_ends_on: date | None, dev_licence: bool)`, with properties `read_only` and `seat_mode`.
  - `async def load_entitlements(session, tenant_id) -> Entitlements`.
  - Rules:
    - Every row's `file_text` is decoded again with `trusted_keys`. A row that fails, or whose payload `tenant_id` differs, is ignored and logged by row id. Verified payloads are cached per row id in process (rows are immutable).
    - Effective `today` is `max(today in tenant tz from get_work_settings, licence_clock.latest_seen, max issued_at date)`. `latest_seen` is upserted with `greatest` only when it moves forward.
    - The current licence is the started one (`starts_on <= today`) with the greatest `issued_at`. Later-starting licences are `pending`.
    - Status: `active` while `today <= ends_on`; `grace` while `today <= ends_on + grace_days`; `read_only` after that; `none` when there is no current licence.
    - `days_left = (ends_on - today).days`.
    - `ever_licensed` is the union over all verified rows.
- API (`require_roles()`, that is admin only; no `module_guard`):
  - `POST /licence`: multipart `file`, at most 64 KB. Returns 201 with `LicenceView`; 422 `{code}` on refusal.
  - `GET /licence`: returns `{status, days_left, grace_ends_on, current: LicenceView | None, pending: [...], history: [...], dev_licence}`.
  - `LicenceView`: `{licence_id, customer_name, edition, seat_mode, modules, seats, starts_on, ends_on, grace_days, issued_at, notes, accepted_at, warnings}`.

- [ ] **Step 1: Write failing tests:**
  - `test_accept_valid_licence_audited`
  - `test_wrong_tenant_refused_and_audited` (refusal row present)
  - `test_wrong_edition_refused`
  - `test_older_or_same_issued_at_refused_not_newer`
  - `test_future_start_is_pending_and_current_stays`
  - `test_pending_becomes_current_on_start_date`
  - `test_status_active_grace_read_only_boundaries`: `ends_on` itself is active, `ends_on + 30` is grace, `ends_on + 31` is read_only, all in Asia/Riyadh time
  - `test_clock_set_back_uses_latest_seen` (Review Focus 1)
  - `test_issued_at_after_clock_moves_today_forward`
  - `test_edited_row_ignored_on_load` (Review Focus 1 and 4): owner SQL rewrites `file_text` with more seats, and status falls back to the previous licence or `none`
  - `test_no_licence_is_none`
  - `test_only_admin_uploads_and_reads` (403 `forbidden` for contracts_manager)
  - `test_tenant_b_cannot_see_tenant_a_licence`
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement** migration 0015, the store, the state and the router.
- [ ] **Step 4: Run; expect PASS**; `alembic downgrade 0014 && alembic upgrade head` succeeds.
- [ ] **Step 5: Commit** `feat(licensing): licence history, status and upload`

### Task 4: Seats and entitlements endpoint

**Files:**
- Create: `backend/app/licensing/seats.py`, `backend/alembic/versions/0016_licence_seats.py`
- Modify: `backend/app/licensing/{state,router}.py`
- Test: `backend/tests/licensing/{test_seats,test_seats_api,test_me_entitlements}.py`

**Interfaces:**
- Produces table `licence_seats(tenant_id, user_id text, seat_key text, assigned_at, assigned_by, primary key (tenant_id, user_id, seat_key))`, where `seat_key` is a catalogue key or `'pooled'`. RLS is on.
- Produces in `seats.py`:
  - `SeatKey = ModuleKey | Literal["pooled"]`
  - `async def has_seat(session, ent: Entitlements, user_id: str, module: ModuleKey) -> bool`: pooled mode checks `(user, 'pooled')`; per_module checks `(user, module)`.
  - `@dataclass SeatUsage(seat_key, used, allowed, over_by)`; `async def seat_usage(session, ent) -> list[SeatUsage]`: one `pooled` row, or one row per licensed module.
  - `async def assign(session, user, directory: Directory, user_id: str, seat_key: SeatKey) -> None` and `async def free(session, user, user_id, seat_key) -> None`. Both are audited (`seat.assigned`, `seat.freed`). Free is idempotent.
  - `assign` raises `SeatError(code)`:
    - `module_not_licensed` (409)
    - `wrong_seat_mode` (422): `pooled` in per_module mode, or a module key in pooled mode
    - `unknown_user` (422): not in the tenant directory
    - `viewer_needs_no_seat` (422): the user's only Bina role is `viewer`
    - `seat_limit_reached` (409): `used >= allowed`, which also covers over-limit; it is counted after `select … for update` on the current `licences` row, so concurrent assigns serialise (Review Focus 2)
  - Assigning or freeing works in every status, including `read_only`.
- Mode switch: `load_entitlements` calls `async def activate(session, ent) -> None` when the current licence has `activated_at is null`. It locks the row. If the previous activated licence used the other mode, it converts seats, keeping the earliest `assigned_at`:
  - pooled → per_module: each pooled holder gets a seat in every licensed module.
  - per_module → pooled: each holder of any seat gets one pooled seat.
  - In both cases the old-mode rows are deleted and nobody is left out; limits show as `over_by` (spec "Settled" rule).
  - It sets `activated_at` and audits `licence.activated` (actor `system`). Per-module seats for unlicensed modules are kept.
- API (admin):
  - `GET /licence/seats` returns `{seat_mode, usage: [SeatUsage], users: [{user_id, name, email, roles, needs_seat, seats: [SeatKey], in_directory}]}`. The users are the directory users plus seat holders missing from it.
  - `PUT /licence/seats/{user_id}/{seat_key}` returns 204.
  - `DELETE` on the same path returns 204.
- API (any signed-in user): `GET /me/entitlements` returns `{status, days_left, ends_on, grace_ends_on, read_only, seat_mode, dev_licence, is_admin, modules: [{key, licensed, readable, seated, needs_seat}]}`.
  - `readable = licensed or (key in READABLE_WHEN_DROPPED and key in ever_licensed)`.
  - `needs_seat` = the module is licensed, the user holds a Bina role other than `viewer`, and the user has no seat.

- [ ] **Step 1: Write failing tests** (FakeDirectory):
  - `test_assign_and_free_pooled`
  - `test_per_module_seat_only_opens_that_module`
  - `test_limit_reached_409`
  - `test_two_concurrent_assigns_for_last_seat_one_wins` (Review Focus 2; two `tenant_session`s via `asyncio.gather`)
  - `test_renewal_with_fewer_seats_keeps_everyone_and_reports_over_by` (Review Focus 3)
  - `test_switch_pooled_to_per_module_keeps_everyone`
  - `test_switch_per_module_to_pooled_one_seat_each`
  - `test_dropped_module_seats_kept_and_return_when_relicensed`
  - `test_viewer_needs_no_seat`
  - `test_unknown_user_rejected`
  - `test_departed_user_listed_and_freeable`
  - `test_assign_allowed_when_read_only`
  - `test_me_entitlements_shapes` (admin without seat: `needs_seat` true; viewer: false; notices dropped: `readable` true, `licensed` false)
  - `test_seat_routes_admin_only`
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run; expect PASS.**
- [ ] **Step 5: Commit** `feat(licensing): seats, mode switch and /me/entitlements`

### Task 5: API enforcement (`module_guard`) and test licence fixture

**Files:**
- Create: `backend/app/licensing/enforce.py`
- Modify: `backend/app/main.py` (exception handler), `backend/app/notices/router.py` (both routers; new signed-copy route), `backend/app/notices/clocks.py` (`mark_sent` accepts a signed copy of this clock), `backend/app/documents/router.py`, `backend/app/projects/router.py`, `backend/app/qa/router.py`, `backend/app/tenants/router.py` (both routers), `backend/app/directory.py` (router), `backend/tests/conftest.py`
- Test: `backend/tests/licensing/test_enforce.py`

**Interfaces:**
- Consumes: `load_entitlements`, `has_seat`, `record_event`.
- Produces `class LicenceDenied(Exception)` with attribute `code`, and a handler that returns 403 `{"detail", "code"}`. The English sentences are:
  - `module_not_licensed`: "Your company's licence doesn't include this module."
  - `no_seat`: "You don't have a seat in this module. Ask your admin for a seat."
  - `licence_expired_read_only`: "Your licence has expired. Bina is read-only: you can view and export, but not create or change anything. New deadlines are no longer tracked."
- Produces `def module_guard(scope: Scope) -> Callable[..., Awaitable[None]]`, a router-level dependency (`APIRouter(dependencies=[Depends(module_guard(...))])`). It reuses `current_user` (cached per request). The request is a **read** for GET or HEAD and a **write** otherwise. It checks in this order:
  1. `(method, route.path)` is in `DEADLINE_EXEMPT = {("POST", "/clocks/{clock_id}/signed-copy"), ("POST", "/clocks/{clock_id}/sent")}`: pass; roles still apply. `POST /documents` is **not** exempt.
  2. Scope `core`: a read passes; a write raises `licence_expired_read_only` when read-only.
  3. Module, read: passes if `readable`, else `module_not_licensed`.
  4. Module, write: `module_not_licensed` if not licensed; then `licence_expired_read_only` if read-only; then `no_seat` if the user holds a Bina role other than `viewer` and `has_seat` is false. A viewer-only user falls through to `require_roles`, which refuses with `forbidden`.
  - Each denial is audited `licence.denied` (target `route`, `request.url.path`; data `{code, scope}`) in its own transaction.
- Signed-copy upload, the only upload open while read-only:
  - **Already shipped by Plan 02** (migration `0014_signed_copies`, table `signed_copies`, route `POST /clocks/{clock_id}/signed-copy` in `app/notices/router.py`, `clocks.file_signed_copy`, and `mark_sent` accepting a `signed_copies` row of the same clock). Do not create a new table or route; reuse these. Check (and add only if missing) that the route refuses with 409 `clock_not_running` unless the clock is `running`, enqueues no job, creates no `letters` row, and is audited.
  - This task only makes the route deadline-exempt in `module_guard` and ensures `MarkSentDialog` uses it in every licence state (Task 9).
- Applied scopes:
  - `notices_claims`: the notices router, notices `upload_router`, and the Plan 02 Task 11 draft routes.
  - `core`: documents, projects, qa, the settings routers, and directory.
  - None: the licence router (licence upload and seat assign/free stay open).
- Test fixture: an autouse `licensed` fixture in `backend/tests/conftest.py` monkeypatches `app.licensing.state.load_entitlements` to return an active licence with every catalogue module, and `app.licensing.seats.has_seat` to return `True`. Tests marked `@pytest.mark.real_licence` (register the marker) get the real functions. Every caller (`enforce`, `router`, `jobs`) calls them as `state.load_entitlements` / `seats.has_seat`, so the patch applies. The licensing tests from Tasks 3–4 get this marker.

- [ ] **Step 1: Write failing tests** (`real_licence`):
  - `test_no_licence_core_works_notices_403_module_not_licensed`
  - `test_no_seat_403_for_contracts_manager`
  - `test_admin_without_seat_is_viewer_in_module_but_manages_settings`
  - `test_viewer_without_seat_reads_and_gets_forbidden_on_write`
  - `test_read_only_blocks_core_and_module_writes`: `POST /projects`, `PUT /settings`, `POST /documents/{id}/questions` and `POST /duties/{id}/confirm` all return `licence_expired_read_only`
  - `test_read_only_allows_reads_exports_licence_upload_and_seats`: `GET /deadlines`, `GET /drafts/{id}.docx`, `GET …/dismissed.csv`, `POST /licence`, `PUT /licence/seats/…`
  - `test_mark_sent_with_signed_copy_upload_works_read_only_and_when_notices_dropped` (Review Focus 5; upload via `/clocks/{id}/signed-copy`, then `/clocks/{id}/sent`)
  - `test_general_document_upload_refused_when_read_only`: `POST /documents` returns 403 `licence_expired_read_only`, and so does `POST /projects/{id}/letters`
  - `test_signed_copy_refused_for_clock_not_running` (409 `clock_not_running`, including a withdrawn or already-sent clock)
  - `test_signed_copy_creates_no_job_and_no_letter`
  - `test_notices_dropped_reads_ok_writes_403`
  - `test_other_module_dropped_is_hidden`
  - `test_denial_audited_with_code`
  - `test_every_mutating_route_is_guarded`: walks `app.routes` and asserts every non-GET route except `/licence*` has a `module_guard` dependency, so a future route can't slip through
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement** and apply the guards.
- [ ] **Step 4: Run; expect PASS**, then the **full backend suite** (`BINA_REQUIRE_DB=1`). Every Plan 01–02 test must stay green because of the fixture.
- [ ] **Step 5: Commit** `feat(licensing): enforce licensed modules, seats and read-only in the API`

### Task 6: Worker skips unlicensed AI jobs

**Files:**
- Create: `backend/app/licensing/jobs.py`, `backend/alembic/versions/0017_jobs_skipped.py`
- Modify: `backend/app/worker/{queue,handlers,main}.py`, `backend/app/notices/{register,letters,drafting}.py` (rename each `_mark_failed` to public `mark_failed`)
- Test: `backend/tests/worker/test_licence_skip.py`

**Interfaces:**
- Migration 0017: the `jobs.status` check becomes `('queued','running','done','failed','skipped')`, and the table gets the column `skip_reason text null`.
- Produces:
  - `async def job_skip_reason(tenant_id: UUID, kind: JobKind) -> Literal["module_not_licensed","licence_expired_read_only"] | None`: uses `JOB_MODULES` and `load_entitlements` in its own `tenant_session`.
  - `queue.skip(job: ClaimedJob, reason: str) -> None`: status `skipped`, lease cleared, same `_CURRENT_RUN` guard; never retried.
  - `handlers.ON_SKIP: dict[JobKind, Callable[[ClaimedJob, str], Awaitable[None]]]`, pointing at each module's `mark_failed`.
- `_run_job` checks `job_skip_reason` before the handler. If the job is blocked, it calls `ON_SKIP[kind](job, reason)` (the subject row becomes `failed` with `error_code = reason`), then `skip`, and logs the job id and reason. `send_due_reminders` is unchanged and runs whatever the licence state.

- [ ] **Step 1: Write failing tests** (`real_licence`):
  - `test_register_job_skipped_when_module_not_licensed`: job `skipped` with `skip_reason`, register `failed` with code `module_not_licensed`, model never called
  - `test_letter_job_skipped_when_read_only`
  - `test_draft_job_skipped_when_notices_dropped`
  - `test_skipped_job_not_reclaimed`
  - `test_licensed_job_runs_normally`
  - `test_reminders_still_sent_when_read_only_and_when_notices_dropped` (Review Focus 5; MemoryMailer gets the d14 email)
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run; expect PASS.**
- [ ] **Step 5: Commit** `feat(worker): skip AI jobs of unlicensed or read-only modules`

### Task 7: Expiry warning emails

**Files:**
- Create: `backend/app/licensing/{warnings,emails}.py`, `backend/alembic/versions/0018_licence_notices.py`
- Modify: `backend/app/worker/main.py`
- Test: `backend/tests/licensing/{test_warnings,test_warning_emails}.py`

**Interfaces:**
- Produces table `licence_notices(id, tenant_id, licence_row_id → licences(tenant_id, id), step, status, reason, sent_at)` with `step in ('d30','d14','d7','d0','grace_start','grace_end')`, `status in ('sent','skipped')` and `unique (licence_row_id, step)`. RLS is on.
- Produces SQL function `licence_tenants() returns setof uuid`: distinct tenant ids in `licences`. It follows the 0007 pattern: owned by a new NOLOGIN role `bina_licence_scan` that has only `select` on `licences` plus a permissive `using (true)` policy, and `EXECUTE` is granted to `bina_app` only.
- Produces:
  - `def due_steps(ends_on: date, grace_days: int, today: date) -> list[Step]` (pure). The step dates are `ends_on − 30/−14/−7`, `ends_on`, `ends_on + 1` (grace start) and `ends_on + grace_days + 1` (grace end, read-only). It returns the steps whose date ≤ today.
  - `async def send_licence_warnings(ctx: WorkerContext, *, now: datetime | None = None) -> int`: runs at most every 15 minutes per process. For each tenant it works on the current licence only. Only the latest due unsent step is sent; earlier unsent ones are recorded `skipped`, reason "superseded by a later step". The `licence_notices` row is inserted, the email sent and the transaction committed together. A send failure rolls back so the next run retries; two workers conflict on the unique key, so each step goes out at most once.
  - Recipients are the directory users with role `admin`; with none, it logs the tenant id.
  - `def render_licence_warning(step, facts: WarningFacts) -> tuple[str, str, str]` returns subject, text and html. The email holds both English and Arabic, with dates via `format_dual` and a link `{public_app_url}/en/admin/licence`.
  - English subjects:
    - d30/d14/d7: "Bina licence ends in {n} days"
    - d0: "Bina licence ends today"
    - grace_start: "Bina licence has ended: {grace_days}-day grace period started"
    - grace_end: "Bina is now read-only: new deadlines are no longer tracked"
  - Every body says what happens at read-only, including "New deadlines are no longer tracked."
- The worker loop calls `send_licence_warnings(ctx)` after `send_due_reminders`. It is wrapped the same way: logged by class, never ends the loop.

- [ ] **Step 1: Write failing tests:**
  - `test_due_steps_dates`
  - `test_each_step_sent_once_to_admins`: run twice, one email
  - `test_only_latest_missed_step_sent_others_skipped`
  - `test_renewed_licence_stops_old_steps`
  - `test_two_concurrent_runs_send_once`
  - `test_smtp_failure_retried_next_run`
  - `test_grace_end_email_says_new_deadlines_not_tracked_en_and_ar`
  - `test_no_licence_no_email`
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run; expect PASS.**
- [ ] **Step 5: Commit** `feat(licensing): expiry and grace warning emails`

### Task 8: On-premise install and operator upload commands

**Files:**
- Create: `backend/app/licensing/{cli,__main__}.py`, `docs/operations/licensing.md` (on-prem first run, SaaS operator upload, renewal)
- Test: `backend/tests/licensing/test_cli.py`

**Interfaces:**
- `python -m app.licensing install --name NAME --country SA|AE|EG --admin-email EMAIL [--new]`:
  - It refuses unless `BINA_EDITION=on_premise`.
  - It inserts the `tenants` row through `database_owner_url`, because `bina_app` can only read tenants. If a tenant row already exists, it prints that id and exits 0 without creating another, unless `--new` is given.
  - In Keycloak it gets a master-realm `admin-cli` token from `KEYCLOAK_ADMIN` / `KEYCLOAK_ADMIN_PASSWORD`, finds the user with that exact email, sets attribute `tenant_id = [id]` and adds realm role `admin`. It refuses if the user already has a different `tenant_id`.
  - It prints `Tenant id: <uuid>` and "Send this tenant id to your Bina vendor to receive your licence file."
  - It never prints tokens or passwords.
- `python -m app.licensing upload --tenant UUID FILE`: calls `accept_licence` with actor `CurrentUser(user_id="operator:cli", tenant_id, email="", roles={"admin"})`, and prints the accepted summary and warnings or the refusal code (exit 2).
- Function seams for tests: `async def install(settings, http: httpx.AsyncClient, name, country, admin_email, new: bool) -> UUID`.

- [ ] **Step 1: Write failing tests:**
  - `test_install_creates_tenant_and_maps_keycloak_user` (httpx MockTransport asserts the attribute PUT and role POST)
  - `test_install_is_idempotent_prints_existing_tenant`
  - `test_install_refused_on_saas_edition`
  - `test_install_refuses_user_of_other_tenant`
  - `test_install_output_has_no_secrets`
  - `test_upload_cli_accepts_and_audits_operator`
  - `test_upload_cli_refusal_exit_2`
  - `test_install_against_compose_keycloak` (marked `keycloak`)
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run; expect PASS.**
- [ ] **Step 5: Commit** `feat(licensing): on-premise install and operator upload commands`

### Task 9: Frontend — entitlements, menu, banner and seat notice

**Files:**
- Create: `frontend/lib/entitlements.ts`, `frontend/components/licence/{EntitlementsProvider,LicenceBanner,SeatNotice}.tsx`
- Modify: `frontend/lib/nav.ts`, `frontend/components/shell/{SidebarNav,Sidebar}.tsx`, `frontend/app/[locale]/(portal)/layout.tsx`, `frontend/app/[locale]/(portal)/page.tsx` (when the status is `none` and the user is an admin, show a "Upload your licence" card linking to `/admin/licence`), the Plan 02 notices components that show write buttons (`DutyReview`, `EventReview`, `LetterUpload`, `MarkSentDialog`, `DraftEditor`; `MarkSentDialog` uploads the signed copy through `POST /clocks/{id}/signed-copy`), `frontend/messages/{en,ar}.json` (`licence` section; error codes `module_not_licensed`, `no_seat`, `licence_expired_read_only` in `API_ERROR_CODES` and in register/letter/draft failure messages)
- Test: `frontend/tests/{entitlements,licence-banner,nav}.test.tsx`

**Interfaces:**
- Consumes: `GET /me/entitlements` (Task 4).
- Produces:
  - `type Entitlements` mirroring the endpoint.
  - `useEntitlements(): { data: Entitlements | null; error: unknown; refresh(): Promise<void> }` from `EntitlementsProvider`. It fetches once per page load and on `refresh()`.
  - `canWrite(ent: Entitlements, module: ModuleKey): boolean`: licensed, not read-only, and no `needs_seat`.
  - `buildNavItems(t, activeKey, ent: Entitlements | null)`.
- Nav: `ITEMS` entries get `module?: ModuleKey` (`notices` is `notices_claims`, `tenders` is `tender_analysis`, `quotes` is `quote_levelling`). An item is hidden when its module is not `readable`. Until the entitlements load, only Core items show. An `admin` item ("Licence & seats", `/admin/licence`) shows only when `is_admin`.
- Banner (on every portal page):
  - `active` with `days_left <= 30`: "Your licence ends in {n} days."
  - `grace`: "Your licence has ended. Grace period until {date}."
  - `read_only`: "Licence expired: Bina is read-only. New deadlines are no longer tracked."
  - `none`, admins only: "No licence uploaded: only core features work."
  - `dev_licence` (true only in a dev build, from `is_dev_build()` and a dev-signed current licence): "Development licence — not for production".
  - Colour comes with words and an icon, as in Plan 02.
- `SeatNotice`: shows "Ask your admin for a seat" at the top of a module page when `needs_seat`. Write buttons hide when `canWrite` is false. The Mark sent button stays whenever the role allows it.

- [ ] **Step 1: Write failing tests:**
  - `unlicensed module hidden from nav`
  - `notices dropped but readable stays in nav`
  - `admin item only for admin`
  - `banner texts for each status en and ar` (read_only contains "New deadlines are no longer tracked")
  - `seat notice and hidden confirm button without seat`
  - `mark sent visible when read-only`
  - `home shows upload card for admin without licence`
- [ ] **Step 2: Run** `pnpm test`; expect FAIL.
- [ ] **Step 3: Implement.** Update the existing shell and notices tests to wrap their renders in a provider with a full licence.
- [ ] **Step 4: Run** `pnpm test && pnpm typecheck && pnpm lint`; expect PASS.
- [ ] **Step 5: Commit** `feat(web): licence-aware menu, banner and seat notice`

### Task 10: Frontend — Admin → Licence & seats screen

**Files:**
- Create: `frontend/app/[locale]/(portal)/admin/licence/page.tsx`, `frontend/components/licence/{LicenceSummary,SeatUsageTable,SeatUserList,LicenceUpload,LicenceHistory}.tsx`, `frontend/lib/licence-api.ts`
- Modify: `frontend/messages/{en,ar}.json`
- Test: `frontend/tests/licence-screen.test.tsx`

**Interfaces:**
- Consumes: `GET/POST /licence`, `GET /licence/seats`, and `PUT/DELETE /licence/seats/{user_id}/{seat_key}`. After any change it calls `useEntitlements().refresh()`.
- Produces in `licence-api.ts`: `getLicence()`, `uploadLicence(file: File)`, `getSeats()`, `assignSeat(userId, seatKey)` and `freeSeat(userId, seatKey)`, each through `lib/api.ts`'s `request`.
- Screen sections:
  - **Summary**: customer, edition, mode, dates in both calendars, status words, days left, and the pending licence with its start date.
  - **Usage**: one row per module, or a single pooled row, showing "used / allowed". When `over_by > 0` it shows "Over limit — free {n} seats" and the toggles that would add seats are disabled.
  - **Users**: name, email, roles, and one toggle per seat key. A viewer-only user shows "View only — no seat needed". A user missing from the directory shows "No longer in the directory".
  - **Upload**: accepts `.bina-licence` and shows the warnings or the localised refusal code: `not_a_licence`, `bad_signature`, `untrusted_key`, `wrong_tenant`, `wrong_edition`, `not_newer`, `invalid_payload`.
  - **History**.
- A non-admin opening the page sees the localised `forbidden` message.

- [ ] **Step 1: Write failing tests:**
  - `shows used over allowed per module`
  - `over limit disables new seat toggles and shows free N`
  - `toggle calls assign then refreshes`
  - `upload refusal shows localised wrong_tenant`
  - `viewer row has no toggle`
  - `pending licence shown with start date`
  - `arabic layout is rtl`
- [ ] **Step 2: Run; expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** tests, typecheck, lint; expect PASS.
- [ ] **Step 5: Commit** `feat(web): licence and seats admin screen`

### Task 11: End-to-end licensing flow and CI

**Files:**
- Create: `frontend/e2e/licence.setup.ts`, `frontend/e2e/licence.spec.ts`, `frontend/e2e/licence.ts` (`issueDevLicence(opts) -> string` runs `uv run python -m tools.licence issue --private-key tests/fixtures/licence-dev-keys/dev-private.pem …` in `../backend` and writes the file under `e2e/.auth/`)
- Modify: `frontend/playwright.config.ts` (a `licence-setup` project depending on `setup`; `chromium` depends on `licence-setup`; the backend runs from source, which is the dev build), `.github/workflows/ci.yml` (backend job: `uv run python -m tools.licence --help` smoke)
- Test: the specs themselves

**Interfaces:**
- Consumes everything above. `licence.setup.ts`, as `ali`, uploads a pooled `notices_claims` licence for tenant A with 5 seats (issued now, running for a year) through the admin screen, and assigns seats to `ali` and `pat`. This keeps Plan 02's `notices.spec.ts` working.

- [ ] **Step 1: Write the spec** `licence.spec.ts`:
  - The admin screen shows "2 / 5".
  - Uploading a licence issued for tenant B shows the wrong-tenant message.
  - Uploading an older-issued file shows "not newer".
  - `ali` frees their own seat, after which the register page shows "Ask your admin for a seat" with no Confirm button; `ali` assigns it again.
  - `ali` uploads a newer licence that ended 40 days ago with 30 grace days. The read-only banner shows "New deadlines are no longer tracked", the Deadlines page still lists clocks, and Mark sent is still offered.
  - A final fresh active licence (issued later) is uploaded in `finally`.
  - Screenshots in EN and AR of the Licence & seats screen and the read-only banner go to `frontend/e2e/screenshots/`.
- [ ] **Step 2: Run** `pnpm exec playwright test`; expect FAIL until wiring is complete, then fix wiring only.
- [ ] **Step 3: Run the whole suite**: backend (`BINA_REQUIRE_DB=1`), `pnpm test`, typecheck, lint, all Playwright specs (Plan 01–02 specs included), and both eval runs with `--backend fake`. Expect all green.
- [ ] **Step 4: Commit** `test(e2e): licensing flow end to end`

---

## Done when

- All 11 tasks are complete and reviewed, and CI is green on the branch.
- The owner hand-offs are listed in the final report:
  - Generate the release key pair offline with `python -m tools.licence keygen`, keep the private key off every server, and paste the public PEM into `RELEASE_KEYS` before the first customer release.
  - Build customer images only with `BINA_BUILD=release` (the default), so the `release-image` CI check applies to them.
  - Issue the first real licences.
