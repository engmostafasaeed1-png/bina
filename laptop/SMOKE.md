# Laptop smoke test

A manual end-to-end run of the laptop stack on a real host, with a real browser. Last run:
2026-11-27, on the development laptop (Windows 11, Docker Desktop), address `localhost`.
No secret appears here; the test passwords live in `laptop/tests/.smoke.env` (git-ignored).

## Result

PASS. `laptop-smoke.spec.ts` 3/3, and the five carried checks all hold (below).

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
4. `laptop\manara.ps1 down` when done (the volumes stay).

## What the spec checks (https://localhost)

| Who | Check | Result |
|---|---|---|
| `demo-admin@manara.local` | real sign-in through Keycloak under `/auth`, back to `/en/overview` | pass |
| demo-admin | Overview: portfolio strip, the contractor project's dashboard with 8 tiles, finish trend with 2 or more points, SPI and CPI numbers | pass |
| demo-admin | Notices: "Watching the other side" with a notice received after the period ended | pass |
| demo-admin | Preview page: banner visible; the framed preview hides its own banner and language button (exactly one banner) | pass |
| owner | sign-in, AI settings shows "No key", platform menu (AI settings, Companies) present | pass |
| owner | "Test connection" without a key says "No key is saved." | pass |
| `demo-viewer@manara.local` | sees no Overview tiles and no platform menu | pass |

## Carried checks

1. **Browser sign-in through `/auth`.** Done by the spec above, with a real Chromium: three
   separate sign-ins (admin, owner, viewer) went to the `manara` realm's login page under `/auth`
   and back to the app. `/auth/admin/` and `/auth/realms/master/` answer 404 through Caddy;
   `/auth/realms/manara/.well-known/openid-configuration` and `/config.json` answer 200.
2. **cli container memory under `demo seed`.** Sampled with `docker stats` every 2 to 3 seconds
   for the whole 2 min 6 s seed (28 samples): peak **176.5 MiB** of the 384 MB limit (46%).
   Not close. The cli container has no `OOMKilled` risk at this data size.
3. **One preview banner when framed.** The app's banner (`data-testid=preview-banner`) is
   visible; inside the iframe `body.framed` is set, and its own `#banner` and `#langBtn` are
   `display: none`. Exactly one banner is visible.
4. **`view-realm` on `manara-provisioning`.** `laptop/tests/probe_provisioning.py` (run inside the
   cli container, throwaway user, deleted afterwards; role ids read as the master admin because
   this client cannot list roles):

   | Call | Status |
   |---|---|
   | list the realm-management roles | 403 |
   | grant `realm-admin` | 403 |
   | grant `manage-realm` | 403 |
   | grant `manage-clients` | 403 |
   | grant `manage-authorization` | 403 |
   | grant `manage-users` | **204** |
   | create a realm role, update the realm | 403, 403 |

   So the client cannot make anyone a realm admin and cannot change the realm. It can grant
   `manage-users`, which it holds itself (Keycloak lets a caller grant only roles it has). Holding
   that secret already means holding `manage-users`, so this is no escalation beyond the client's
   own power. Only the cli container has the secret.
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
- Existing Playwright specs (`frontend/e2e`): **not run to completion.** `licence.setup.ts`
  expects a fresh dev database ("2 / 5" seats) and the dev database already has 3 of 5 seats, so
  the 18 specs behind it did not run. Resetting it would touch the dev stack, so it was left alone.
  CI's e2e job starts from a fresh database.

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

Docker Desktop may add its
own inbound rule for `com.docker.backend` on the **Public** profile when the stack first
publishes port 443; if the Wi-Fi is set to Public, customer devices are blocked until the
network is switched to Private or the owner allows it deliberately.

## Notes from the run (nothing fixed here)

- The portal's top bar still reads "Bina" (the rename to Manara follows Plan 04's code rename).
- The demo users sign in with emails (`demo-admin@manara.local`), not the bare `demo-admin` name.
- The first project the Overview selects is the developer view, which has no schedule yet; the
  contractor project ("Package C2") has the finish trend and SPI/CPI (SPI 0.94, CPI 0.17).
- Deferred items not hit: Keycloak `--optimized`, backend Dockerfile `--factory` (the compose
  file passes it), M-7, Task 5 reset order, m-1 to m-4.
