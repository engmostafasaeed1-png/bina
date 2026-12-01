# Laptop smoke test

A manual end-to-end run of the laptop stack on a real host, with a real browser. Last run:
2026-11-27, on the development laptop (Windows 11, Docker Desktop), address `localhost`.
No secret appears here; the test passwords live in `laptop/tests/.smoke.env` (git-ignored).

## Result

PASS. `laptop-smoke.spec.ts` 4/4, and the five carried checks all hold (below).

## How to run it

1. A git-ignored `laptop/tests/.smoke.env` with `OWNER_PASSWORD=` (10+ characters) and
   `DEMO_PASSWORD=` (8+ characters) lines. The spec also reads `OWNER_EMAIL=`.
2. From the repo root:

   ```powershell
   powershell -ExecutionPolicy Bypass -File laptop\manara.ps1 setup --non-interactive --address localhost --owner-email owner@manara.test --secrets-file laptop\tests\.smoke.env
   powershell -ExecutionPolicy Bypass -File laptop\manara.ps1 demo seed
   ```

   `--non-interactive` is the scripted form of `setup` (Pester-tested). It takes no passwords on
   a command line and never touches the Windows firewall. Re-running `setup` keeps the secrets.
3. The spec, from `frontend/` (Playwright and its browser are installed there):

   ```bash
   export PLAYWRIGHT_BROWSERS_PATH=D:/dev/ms-playwright NODE_PATH=$PWD/node_modules
   pnpm exec playwright test -c ../laptop/tests/playwright.config.ts
   ```

   `SMOKE_ADDRESS` overrides the address (default `localhost`). The config sets
   `ignoreHTTPSErrors` because Caddy's internal CA is not in the test browser's trust store; no
   other config does.
4. Optional, the provisioning probe: `powershell -ExecutionPolicy Bypass -File laptop\tests\probe-provisioning.ps1`.
5. `laptop\manara.ps1 down` when done (the volumes stay).

## What the spec checks (https://localhost)

| Who | Check | Result |
|---|---|---|
| `demo-admin@manara.local` | real sign-in through Keycloak under `/auth`, back to `/en/overview` | pass |
| demo-admin | Overview: portfolio strip, opens on the contractor project's dashboard (no click) with 8 tiles, finish trend with 2 or more points, SPI and CPI between 0.85 and 1.05 | pass |
| demo-admin | Notices: "Watching the other side" with a notice received after the period ended | pass |
| demo-admin | Preview page: banner visible; the framed preview hides its own banner and language button (exactly one banner) | pass |
| owner | sign-in, AI settings shows "No key", platform menu (AI settings, Companies) present | pass |
| owner | "Test connection" without a key says "No key is saved." | pass |
| `demo-viewer@manara.local` | first settles on a positive marker (entitlements answered 200, "Coming soon" heading on `/en/overview`, Contracts in the menu), then no Overview tiles and no platform menu | pass |
| anonymous | `/auth/admin/`, `/auth/realms/master/` (and its well-known), `/auth/admin;x=1/`, `/auth/realms/master;x=1/` give 404; the manara well-known gives 200 | pass |

## Carried checks

1. **Browser sign-in through `/auth`.** Done by the spec above, with a real Chromium: three
   separate sign-ins (admin, owner, viewer) went to the `manara` realm's login page under `/auth`
   and back to the app. The blocked and allowed `/auth` paths are asserted by the spec (table above).
2. **cli container memory under `demo seed`.** Sampled with `docker stats` every 2 to 3 seconds
   for the whole 2 min 6 s seed (28 samples): peak **176.5 MiB** of the 384 MB limit (46%).
   Not close. The cli container has no `OOMKilled` risk at this data size.
3. **One preview banner when framed.** The app's banner (`data-testid=preview-banner`) is
   visible; inside the iframe `body.framed` is set, and its own `#banner` and `#langBtn` are
   `display: none`. Exactly one banner is visible.
4. **`manara-provisioning` (with `view-realm`) cannot escalate.** `laptop\tests\probe-provisioning.ps1`
   runs `probe_provisioning.py` in the cli container against a throwaway user (deleted afterwards).
   The ps1 reads every role id as the realm's master admin (this client cannot list roles) and
   the probe tries to grant **every** `realm-management` client role and **every** realm role,
   enumerated from Keycloak, and asserts the outcome (exit code 1 on any difference).
   The provisioning secret can mint a `platform_owner` or a company `admin`: that is its job
   (`owner create`, `company create`), so the security boundary is where the secret is held,
   only in the one-off `cli` container and in the owner's `laptop\.env.local` (ruling T12-R3).

   | Call | Role | Status | Expected |
   |---|---|---|---|
   | grant realm-management | `create-client` | 403 | 403 |
   | grant realm-management | `impersonation` | 403 | 403 |
   | grant realm-management | `manage-authorization` | 403 | 403 |
   | grant realm-management | `manage-clients` | 403 | 403 |
   | grant realm-management | `manage-events` | 403 | 403 |
   | grant realm-management | `manage-identity-providers` | 403 | 403 |
   | grant realm-management | `manage-realm` | 403 | 403 |
   | grant realm-management | `manage-users` | 204 | 204 |
   | grant realm-management | `query-clients` | 204 | 204 |
   | grant realm-management | `query-groups` | 204 | 204 |
   | grant realm-management | `query-realms` | 204 | 204 |
   | grant realm-management | `query-users` | 204 | 204 |
   | grant realm-management | `realm-admin` | 403 | 403 |
   | grant realm-management | `view-authorization` | 403 | 403 |
   | grant realm-management | `view-clients` | 403 | 403 |
   | grant realm-management | `view-events` | 403 | 403 |
   | grant realm-management | `view-identity-providers` | 403 | 403 |
   | grant realm-management | `view-realm` | 204 | 204 |
   | grant realm-management | `view-users` | 204 | 204 |
   | grant realm role | `admin` | 204 | 204 |
   | grant realm role | `contracts_manager` | 204 | 204 |
   | grant realm role | `default-roles-manara` | 204 | 204 |
   | grant realm role | `offline_access` | 204 | 204 |
   | grant realm role | `platform_owner` | 204 | 204 |
   | grant realm role | `project_user` | 204 | 204 |
   | grant realm role | `uma_authorization` | 204 | 204 |
   | grant realm role | `viewer` | 204 | 204 |
   | create realm role | `smoke-x` | 403 | 403 |
   | update realm | `manara` | 403 | 403 |

   Reading the table:
   - 403 for `realm-admin`, every `manage-*` except the one it holds, `impersonation`,
     `create-client` and the other `view-*` roles. It cannot create a realm role or update the
     realm either.
   - 204 only for roles it holds itself (`manage-users`, `query-users`, `view-users`,
     `view-realm`), the three read-only `query-*` roles (`query-clients`, `query-groups`,
     `query-realms`: they only allow listing), the realm roles the CLI grants on purpose
     (`platform_owner`, `admin`, `contracts_manager`, `project_user`, `viewer`) and Keycloak's
     default roles (`default-roles-manara`, `offline_access`, `uma_authorization`).
   - Afterwards the throwaway user's effective `realm-management` roles (composites included) were
     `manage-users`, the three `query-*` roles, `query-users`, `view-realm`, `view-users`: nothing
     beyond the allowed set. Ruling T12-R2: `manage-users` is allowed.
   - A first version of the probe expected 403 for the `query-*` and default roles; the run showed
     204, and the expectation was corrected after checking the effective roles above.
5. **`docker stats --no-stream`, all containers** (idle, after the spec runs; limit in brackets):

   | Container | Memory | % of limit |
   |---|---|---|
   | keycloak | 546 to 578 MiB (768) | 71 to 75% |
   | worker | 212 MiB (384) | 55% |
   | api | 210 MiB (384) | 55% |
   | s3 | 142 MiB (256) | 56% |
   | frontend | 119 to 120 MiB (256) | 46% |
   | db | 76 MiB (512) | 15% |
   | caddy | 31 to 41 MiB (64) | 48 to 64% |
   | mail | 11 to 13 MiB (64) | 17 to 21% |
   | **total** | **about 1.33 GiB** | |

   No container was OOM-killed. Keycloak has the least headroom (peak sampled during the seed: 564
   MiB); caddy is the highest share of a small limit (64% at one sample).

## Whole suite (same day)

- Backend: `-m "not live and not slow"`: 1673 passed, 6 deselected, 2 failed. Both failures pass
  alone: `tests/notices/test_register_sides.py::test_unknown_owing_party_defaults_to_us_with_warning`
  and `tests/pmo/test_schedule_import.py::test_multi_project_file_defaults_to_the_projects_p6_code`
  (known flaky: the shared dev database and the running e2e worker). Ruff check and format clean;
  mypy clean (273 files).
- Frontend: `pnpm test` 512 passed; typecheck and lint clean.
- Evals with the fake backend: PMO 13/13; notices duty recall 25/25, precision 25/25, events
  10/10, due dates 16/16; contract Q&A 10/10.
- Pester (`laptop/tests`): 16/16.
- Existing Playwright specs (`frontend/e2e`): **verified by CI on a fresh database, not here.**
  Locally `licence.setup.ts` failed against the dev database (it expects a fresh one: "2 / 5"
  seats, found 3 / 5 because the owner added a seat for their account), so the other 18 specs did
  not run. Ruling T12-R1 was to run them on a separate fresh e2e stack if possible. It is not,
  without changing the dev stack or the scripts: `backend-in-docker.sh` joins the dev compose
  network `ai-construction_default` and the dev services (db, s3, keycloak), uses fixed container
  names and port 8000, and the browser issuer is the fixed `http://localhost:8080` (Keycloak's
  published port), while `playwright.config.ts` fixes `localhost:3000` and `localhost:8000`.
  A second stack would need the same host ports the dev stack holds, so it could only run with the
  dev stack stopped or with edits to the script, compose file and config. The dev database is
  never reset for this. CI's `e2e` job runs them on a fresh database at push time; an e2e
  regression would show there first.

## Owner: Windows Firewall

The smoke test used `localhost`, so no firewall rule was added or changed. For a customer device
on the same network, the owner runs once (Private networks only, TCP 443):

```powershell
powershell -ExecutionPolicy Bypass -File laptop\manara.ps1 firewall
```

which asks, then runs the equivalent of:

```powershell
New-NetFirewallRule -DisplayName 'Manara HTTPS (TCP 443, Private networks)' -Direction Inbound -Protocol TCP -LocalPort 443 -Profile Private -Action Allow
```

That rule only adds: it restricts nothing. Docker Desktop's backend (`com.docker.backend`) is
what listens on 443, and Windows lets a connection in when **any** allow rule matches. If an
allow rule for Docker Desktop covers the Public (or Any) profile, from an earlier Windows prompt
or the Docker install, Project 3D AI is reachable on every network, café, hotel and guest Wi-Fi
included, whatever the kit's rule says. So before customers connect:

- set the Wi-Fi network to Private;
- in Windows Defender Firewall (`wf.msc`, Inbound Rules), limit any Docker Desktop allow rule to
  Private;
- `manara.ps1 status` and `up` warn in red when the active network is Public or a Docker
  Desktop allow rule covers Public or Any. They only read the rules; the kit changes none
  except adding its own, when the owner says yes;
- for no customer devices at all, set `MANARA_BIND_IP=127.0.0.1` in `laptop\.env.local` and run
  `up`: Caddy then listens on this laptop only (the default, `0.0.0.0`, is every interface).

## Notes from the run (nothing fixed here)

- The portal's top bar still reads "Bina" (the rename to Project 3D AI follows Plan 04's code rename).
- The demo users sign in with emails (`demo-admin@manara.local`), not the bare `demo-admin` name.
- The first project the Overview selects was the developer view, which has no schedule yet; the
  contractor project ("Package C2") has the finish trend and SPI/CPI (SPI 0.94, CPI 0.17).
  Fixed in the fix wave (2026-11-27, re-run after `demo reset`): the Overview opens on
  Package C2 with no click, and the demo's Fusion cost follows the schedule, so it reads
  **SPI 0.98, CPI 0.94**. The spec asserts both, and that SPI and CPI lie in 0.85 to 1.05.
- Deferred items not hit: Keycloak `--optimized`, backend Dockerfile `--factory` (the compose
  file passes it), M-7, Task 5 reset order, m-1 to m-4.
