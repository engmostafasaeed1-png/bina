# Manara on the owner's laptop: customer demo, proof of concept and AI settings — design

Date: 2026-11-27 · Status: APPROVED by owner 2026-11-27 · Builds on Plans 03, 04 and 04b (branch `demo-poc`, cut from `plan-04b`)

## 1. Why

The owner shows Manara to Saudi contractors and developers, and wants to run proofs of concept on a customer's own data. Two things are needed:

- **A full, believable demo inside the real app.** Today the running app has the working screens but no dashboard ("Overview" says Soon). Its screens are empty unless test data happens to be there. The HTML demo looks complete, but it is a slideshow on sample data.
- **A proof of concept on real data on the owner's laptop.** The customer's people sign in from the same office network and see their own company's figures. Manara reads their contract and letters with the real Claude model, using a key the owner sets in an admin console.

The owner decided:
- The dashboards are for the admin, for demos.
- Both the demo and the proof of concept matter.
- It runs on the owner's laptop, and customers are given access to it.
- An admin console links the app to the LLM API.

## 2. Goals

1. **Demo company in one command.** Create a demo company with realistic data, loaded through the real imports:
   - two projects: a contractor project and a developer project;
   - a FIDIC 2017 contract and its notice register;
   - a P6 update series, Aconex correspondence, Unifier change records and an Oracle Fusion cost export;
   - confirmed links between them, with earned value showing;
   - running deadlines, including a contractor notice that arrived late.

   It can be reset to a clean state at any time.
2. **Admin Overview dashboard.** One page per company, for the `admin` role. It has a portfolio strip across projects and a per-project dashboard built only from data the app really has. Every figure links to the screen behind it. EN and AR.
3. **"Coming next" section.** An admin-only menu item that shows the HTML demo's prediction and analytics pages. Every page carries the banner "Preview on sample data, not your project".
4. **AI settings console.** A settings page for the laptop's owner:
   - Claude API key, stored encrypted and only ever shown masked;
   - model choice;
   - a "Test connection" button;
   - a monthly spend cap.

   With no key set, the app uses the scripted stand-in AI, so demos still work offline.
5. **Laptop run kit.** One command each to start, stop, back up and check health. Everything runs in Docker, with memory limits that fit the laptop. Customers on the same network reach it over HTTPS.
6. **Proof-of-concept tools for the owner:**
   - create a customer company with its users, roles and seats;
   - check a customer export file before importing it;
   - wipe a customer company's data completely when the proof of concept ends.

## 3. Non-goals

- Predictions, forecasts and risk scoring. These are Plan 05; the "Coming next" section only previews them.
- Access over the internet. A later, separate step: a tunnel, stronger sign-in and an always-on laptop.
- Production hosting, high availability, or a multi-server setup.
- AI providers other than Anthropic Claude. The product is Claude-based.
- Per-company backup and restore. One whole-laptop backup is enough for now.

## 4. Anti-goals (failure even if it works)

- One customer seeing another customer's data, or the demo company's.
- The API key appearing anywhere after it is saved: on screen, in logs, in backups as plain text, in git.
- Sample or preview data shown as if it were the customer's real figures.
- A demo that breaks because the laptop has no internet. Without a key, or offline, the scripted AI keeps every demo flow working.
- An unexpected AI bill. The spend cap stops AI jobs, and they say why.

## 5. Constraints

- **Docker only.** Windows Smart App Control blocks the backend's Python wheels on the host, so every service runs in Docker.
- **Memory.** The laptop is low on memory: Docker crashed during big test runs. The whole stack has an explicit memory budget, about 3 GB for the app containers. The frontend runs as a production build, not `next dev`.
- **Sign-in issuer.** OIDC issuer URLs must match the address users type. Keycloak and the app are served under one HTTPS origin on the laptop's network name, e.g. `https://manara.local` or the laptop's IP. That name is set once at setup.
- **No secrets in git.** Generated secrets live in a git-ignored `laptop/.env.local`: the encryption key, Keycloak admin, DB passwords and the TLS CA.
- **Existing rules stay.** RLS tenant isolation, roles, licensing and seats, audit, EN/AR with Hijri dates, and "people decide" all still apply.
- **The code still says Bina.** User-facing new text says Manara. The full rename is separate work.

## 6. Approaches considered (owner chose C)

- **A. Demo company inside the real app.** Seeded through the real imports, plus a real Overview dashboard. Honest and behaves like the product; no predictions.
- **B. The HTML demo embedded in the app.** Fast and shows everything, but it is a slideshow and falls apart under questions.
- **C. Both (chosen).** A is the main demo and the base for proofs of concept. B's analytics and prediction pages sit under "Coming next", clearly labelled as a preview.

## 7. Design

### 7.1 Demo company: `manara demo seed` and `manara demo reset`

- **Company and users.** A tenant "Demo — Wadi Al-Noor Contracting", with Keycloak users:
  - `demo-admin@manara.local` (admin, contracts_manager);
  - `demo-planner@manara.local` (project_user);
  - `demo-viewer@manara.local` (viewer).

  Passwords are generated into `laptop/.env.local`. A demo development licence gives it pooled seats.
- **Projects:**
  - "Package C2 — Marine Works & Villas", role contractor;
  - "Wadi Al-Noor Resort (Developer view)", role employer.
- **How the data is loaded.** Through the real import jobs and the worker, not direct SQL inserts, so every screen behaves as it would for a customer. Generators come from `backend/evals/pmo/synth.py` and the notices synthetic cases:
  - P6: 6 monthly updates, with a planted slip and a critical-path switch;
  - about 300 Aconex mails, with replies and overdue items;
  - 40 Unifier change records;
  - Oracle Fusion budget, commitment and actual exports;
  - the FIDIC 2017 contract PDF, reusing the eval contract.
- **Confirmations.** The seed confirms the contract register, a set of link proposals and a few events. It does this through the same service functions the API uses, recorded as made by `demo-admin`, so deadlines, watching clocks and a late contractor notice exist.
- **Reset.** `reset` deletes the demo tenant's data, using the same wipe as §7.6, then seeds again.
- **Dates.** Seed dates are relative to the day the seed runs, so the demo never looks stale.

### 7.2 Admin Overview dashboard (`/[locale]/overview`)

- **Who sees it.** The `admin` role only. Other roles keep today's placeholder.
- **Portfolio strip.** One card per project with the contract role badge. Each card shows:
  - forecast finish and its movement since the last update;
  - SPI and CPI;
  - notices of ours due within 14 days;
  - the other side's notices received late;
  - links waiting for review.
- **Project dashboard.** Each tile links to its screen:
  1. Finish date trend: the P6 finish per update, with the baseline.
  2. Earned value: PV, EV, AC, SPI and CPI, with the "left out" counts when there are any.
  3. Cost against budget: budget, committed, actual and supplier invoiced, using the role's labels.
  4. Our deadlines: due in 7, 14 and 30 days, and overdue.
  5. Watching the other side: periods running, notices received, late counts.
  6. Correspondence: mails awaiting our reply, overdue.
  7. Change records: open and approved, and value where the source carries it.
  8. Data health: last import per source and its date, skipped rows, links proposed and confirmed.
- **Data.** A new read-only API, `GET /projects/{id}/overview` and `GET /overview/portfolio`, gated to the admin role and the pmo or notices licence. It computes from the existing tables, with no new stored data. A tile whose module is not licensed shows "Not in your licence".
- **No predictions.** Wording rules hold: no verdicts, and "Received N days after the period ended" style only.

### 7.3 "Coming next" (`/[locale]/preview`)

- **Content.** An admin-only menu item that serves a cleaned copy of the HTML demo's analytics, predictions and model pages, as a static page under `frontend/public/preview/`. The demo file goes into the repo, renamed to Manara.
- **Labelling.** A fixed banner on every view, in EN and AR: "Preview of features in development, on sample data. Not your project's figures."

### 7.4 AI settings console (`/[locale]/platform/ai`)

- **New realm role `platform_owner`.** It is not a company role. It is held only by the laptop owner's account, set by the run kit at setup. The console and its API need this role.
- **Settings.** Stored in a new `platform_settings` table. It is not tenant-scoped, and only the `platform_owner` routes can read or write it:
  - provider: Anthropic;
  - model: a choice from a list kept in code, default `claude-opus-5-5`;
  - API key: encrypted with Fernet. The key comes from `BINA_SECRETS_KEY` in `laptop/.env.local`, never from the database;
  - monthly spend cap in USD;
  - on/off.
- **API:**
  - `GET /platform/ai`: shows the masked key (`sk-ant-…` plus the last 4), the model, the cap, this month's estimated spend and the status;
  - `PUT /platform/ai`: write-only key field, with an empty value meaning keep the current key;
  - `POST /platform/ai/test`: one tiny call that returns ok or the provider's error code, never the key;
  - every change is audited without the key.
- **Backend selection at runtime.** A new value `BINA_AI_BACKEND=settings`, used by the run kit:
  - the gateway reads `platform_settings` when a job runs;
  - with a key on and the cap not reached, it uses the Claude backend; otherwise it uses the fake backend;
  - the run kit's default, with no key, is the scripted demo backend that the e2e harness uses, so demo flows still produce results;
  - the existing `claude` and `fake` values keep working for CI and servers.
- **Spend.** Each AI call already returns its input and output token counts. Store them per call in a small `ai_usage` table: tenant, task, model, tokens, estimated USD from a price table in code, and time. When this month's estimate reaches the cap, AI steps stop with the existing `ai_unavailable` path and a new reason, `spend_cap_reached`. The console shows that reason.

### 7.5 Laptop run kit (`laptop/`)

- **The command.** `laptop/manara.ps1` (PowerShell, Windows) with these subcommands:
  - `setup`: first time only. It asks for the laptop's network name or IP and the owner's email and password, generates the secrets and the local TLS CA, creates the owner's account with `platform_owner`, admin and a seat, and pulls or builds the images.
  - `up` and `down`.
  - `status`: health of each service and the URL to share.
  - `backup`: a pg_dump plus object storage, into a dated folder on D:, encrypted with the owner's passphrase.
  - `demo seed` and `demo reset`.
  - `logs`.
- **Docker Compose profile `laptop`.** Services:
  - db, s3, keycloak, mail (MailPit);
  - api (uvicorn) and worker (the real worker, not the e2e harness);
  - frontend: a production `next start`;
  - Caddy as the only exposed port, 443. Caddy serves the app at `/`, the API at `/api` and Keycloak at `/auth` under one origin, using its internal CA.

  Each service has a memory limit, totalling about 3 GB. All data lives in named volumes.
- **Customer devices.** Users on the same Wi-Fi or LAN open `https://<laptop-name>`. On first visit they either install the CA certificate, from a download link on the status page with instructions, or accept the browser warning. The kit prints both options.
- **Keeping the laptop safe.** Only port 443 is exposed. Keycloak's admin console is not reachable from the network. The Windows firewall rule the kit adds is limited to Private networks.

### 7.6 Proof-of-concept tools (platform console, `/[locale]/platform/companies`)

- **Companies list.** Create a company: its name, an optional licence (a dev or trial licence file), and its first admin user (email and a temporary password that must be changed at first sign-in). Users are created in Keycloak through the directory service account, which gains create-user rights limited to the `bina` realm.
- **Import check.** "Check a file before import": upload a sample and see the detected header row, the proposed mapping, missing required fields and the first parse skips. It reuses `evals.pmo.check_profile` logic as an API. Nothing is stored.
- **Wipe company.** This deletes every row of that tenant in every tenant-scoped table, its stored files and its Keycloak users. The owner must type the company's name to confirm. It is audited in the platform log, not the tenant's. The demo reset uses the same wipe.

## 8. Decided by the owner

- **Approach C:** the real-app demo company plus a "Coming next" preview.
- **Admin only** for the dashboards, for demos.
- **Runs on the owner's laptop,** and customers are given access to it.
- **An admin console** for the LLM API.

## 9. Claude's calls (owner to check)

- **Network.** Customers reach the laptop over the office network with HTTPS through Caddy's local CA. Internet access is a later step.
- **Owner role.** The console is for a new `platform_owner` role held only by the laptop owner, not for customer admins.
- **Anthropic only.** The model list lives in code, and the default is `claude-opus-5-5`.
- **Spend cap.** Enforced from an estimate per call (a token × price table), not from the Anthropic bill.
- **Backups.** A whole-laptop backup only, encrypted with a passphrase. Per-company export is later.
- **Demo-data dates** are relative to the seed day.
- **Overview** is admin-only, and other roles keep the placeholder for now.

## 10. Left to the builder

- **Dashboard look and layout,** following the existing portal styles and the demo's style.
- **Exact memory limits** per service, within the budget.
- **How the seed waits for import jobs to finish:** polling the import status.
- **Price table values** per model, from Anthropic's published prices at build time, marked with the date.

## 11. Owner hand-offs

- An Anthropic API key, entered in the console. Never put it in a file or a chat.
- The laptop's network name and the Windows firewall approval prompt.
- A real customer's sample exports for the import check.
- Free memory on the laptop before a customer session: close other heavy apps.

## 12. Settled after the builder check (Claude's calls, owner to check)

These override §7 where they differ.

1. **AI fallback.** The scripted backend serves only the demo tenant. It is marked as such in `platform_settings`: `demo_tenant_id`. A customer tenant with no key, AI switched off, or the cap reached **fails closed**: AI steps end with `ai_unavailable` and the reason `no_ai_key` or `spend_cap_reached`. It never returns fake answers on real documents. To make this work, the gateway chooses the backend per call from the job's tenant, not once per process.
2. **Wipe and company creation run from the CLI only.** `manara.ps1 company create|wipe` runs a backend CLI with the database owner's URL and the provisioning client. The web API never holds owner database rights or user-management rights. The web console (§7.6) keeps the import check, which stores nothing. It lists companies read-only and shows the CLI command to run.
3. **Owner account.** It belongs to a separate "Platform" tenant and holds only `platform_owner`: no company roles, no seat. Demos run as `demo-admin`. A wipe deletes everything of that tenant, including its `audit_events` and files. The platform log (new table `platform_events`, outside RLS, written only by the CLI and the platform routes) records who wiped which company and when.
4. **The demo seed always uses the scripted backend**, even when a key is set. It is free and deterministic. The scripted backend moves into the product as `app/demo/scripted.py`, and gives answers from the seed's own ground truth: register duties, letter events per generated mail, link pairs.
5. **Address changes.** `manara.ps1 address <name-or-ip>` updates Caddy, the Keycloak redirect URIs and the issuer, then restarts the services. The frontend reads its OIDC settings at runtime from a `/config.json` that Caddy serves, not from `NEXT_PUBLIC_*` at build time. The default name is the laptop's Windows hostname, reached over mDNS as `<hostname>.local`, or the IP when mDNS is not available.
6. **Laptop realm.** The laptop gets its own realm file (`laptop/keycloak/realm-manara.json`) with no test users. Keycloak runs in production mode with its data in the laptop Postgres (a separate database `keycloak`), so users survive container restarts and are part of `backup`. `manara.ps1 restore <folder>` is added.
7. **Plumbing:**
   - The demo generators move into `app/demo/` and are extended: dates relative to the seed day, about 300 mails, and Fusion budget, commitment and actual exports.
   - A separate Keycloak client, `manara-provisioning`, is used only by the CLI.
   - The seed calls service functions in-process, with a `CurrentUser` for `demo-admin`. It does not go through HTTP.
   - `BINA_EDITION=saas` on the laptop, since it holds several tenants.
   - There is one spend cap for the whole platform, and `ai_usage` records the task per call.

## 13. Owner decision on licences (2026-11-27)

Proofs of concept use **development licences for now**. The laptop runs a dev build that trusts the dev key, and companies show the "Development licence — not for production" banner. `manara.ps1 company create` issues a dev licence for the new tenant with the existing licensing CLI and installs it. The real release key pair comes before the first paying customer. That is still an owner hand-off, and it is out of scope here.
