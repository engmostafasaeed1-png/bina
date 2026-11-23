# Plan 03 — Module Licensing — Design

Date: 2026-11-23 · Status: APPROVED by owner 2026-11-23 · Parent: `docs/specs/2026-11-22-ai-construction-platform-design.md`

## 1. Intent and why

Bina is sold per customer agreement. Each agreement names the modules the customer bought (Notices & Claims, Tender Analysis, PMO …) and the number of users. Bina must enforce that agreement the same way in SaaS and on-premise, including on-premise servers that have no internet. Module prices differ a lot (a PMO seat runs many more AI calls than a Notices seat), so the owner wants to sell either one pool of seats for all modules or seats per module, and choose per customer.

## 2. Goals, non-goals, anti-goals

**Goals**
- A **licence** per customer (per tenant) that lists licensed modules, seat counts, and start/end dates, issued only by the Bina vendor.
- Two **seat modes**, chosen per licence (owner decision: both):
  - `pooled` — one seat count; a seated user can use every licensed module.
  - `per_module` — a seat count per module; a user uses only the modules they hold a seat in.
- Customer admins assign and free seats on a **Licence & seats** screen showing used / allowed.
- Unlicensed modules are hidden in the UI, refused by the API, and their AI jobs do not run.
- Expiry warnings, a grace period, then read-only (§5).

**Non-goals (this plan)**
- Billing, invoices, payment.
- A vendor web portal; the vendor issues licences with a command-line tool.
- Metering or capping AI usage per customer (possible later plan).
- Floating/concurrent licences.
- Building the modules themselves (PMO etc.).

**Anti-goals (failure even if it works)**
- A contractual deadline reminder that stops because a licence expired or a seat was freed.
- Any customer data deleted or hidden for good because of licensing.
- A user who already holds a seat losing it without an admin freeing it.
- A licence check that needs the internet.
- A customer able to raise their own seat count or add a module.

## 3. Constraints

- Builds on Plans 01–02: tenants with row-level security, Keycloak sign-in and realm roles (`admin`, `contracts_manager`, `project_user`, `viewer`), `require_roles`, audit log, worker jobs, mailer, Keycloak read-only directory (Plan 02 Task 9).
- Same behaviour in SaaS and on-premise; no new external service.
- Roles (what a person may do) and seats (which modules they may use) are separate checks; both must pass.

## 4. Approaches considered

**Seat mode (owner decision: both, chosen per licence)**
| | Approach | Trade-off |
|---|---|---|
| A | Pooled: one seat covers all licensed modules | Simple to sell and administer; no per-module pricing |
| B | Per module: seats counted per module | Price expensive modules separately; more admin work, per-module checks |

**Enforcement (owner decision: A)**
| | Approach | Trade-off |
|---|---|---|
| **A** | **Signed licence file, verified inside Bina with a built-in public key; seats in Bina's database** | **Works offline on-premise and in SaaS, no new system; renewal = a new file; on-prem code patching can't be fully prevented (true of any on-prem licensing)** |
| B | Vendor-hosted licence server checked online | Instant revoke and live usage; breaks offline on-prem; vendor outage hits every customer |
| C | Commercial licensing service (Keygen, Cryptlex …) | Ready-made dashboard; paid outside dependency, offline support varies, licence data with a third party |

## 5. Decided by the owner

1. Licences are per user (seats), plus which modules are licensed.
2. Both seat modes exist; the vendor picks `pooled` or `per_module` per customer licence, changeable at renewal.
3. Enforcement by signed licence file (approach A).
4. Expiry: warnings, **30-day grace** with everything working and a banner, then **read-only** — nothing deleted, export still allowed, nothing new created; **deadline reminder emails keep sending** after expiry.
5. View-only users do not use a seat.
6. At the seat limit, no new seat can be assigned; nobody holding a seat is cut off.
7. **After grace, or when a renewal drops Notices & Claims (owner decision: B):** only the deadline exemptions stay open — reminder emails keep sending and a running clock can still be marked as sent. New letters, letter reading, new events and new clocks are blocked; a deadline that arises after that point is not tracked by Bina. Existing data stays readable and exportable. The expiry warnings and the read-only banner say this plainly ("new deadlines are no longer tracked").

## 6. Claude's calls (owner to check)

**Module catalogue**
- Bina code holds a fixed catalogue of module keys: `notices_claims`, `tender_analysis`, `contract_risk`, `quote_levelling`, `pmo` (future keys added as modules are built). A licence may only name catalogue keys; unknown keys are ignored with a warning, so a newer licence works on an older Bina.
- **Core** is always on and needs no seat: sign-in, projects and contracts, document upload and storage, settings, the licence screen, and Plan 01 cited document questions (Q&A) — every module relies on it and it is already shipped; it can move into a module later.
- Plan 02's notice register, letters, clocks, reminders and drafts belong to `notices_claims`.

**Licence file**
- A JSON payload signed with Ed25519, as one text file (`.bina-licence`). Fields: `licence_id`, `customer_name`, `tenant_id`, `edition` (`saas` | `on_premise`), `seat_mode`, `modules` (pooled: list of keys + one `seats` number; per_module: `{key: seats}`), `starts_on`, `ends_on`, `grace_days` (default 30), `issued_at`, `notes`.
- Bound to one tenant by `tenant_id`, so a file can't be reused by another customer. On-premise, the tenant id is created at install and the customer sends it to the vendor before the first licence is issued.
- The public key is built into the Bina release; a dev/test key pair is used in development and CI. The private key never enters the repo or any server; the vendor keeps it offline.
- Upload replaces the current licence only if the signature is valid, the tenant matches, and `issued_at` is newer than the current one (no rollback to an older, larger licence). Every upload, accepted or refused, is audited.
- **Vendor tool**: a small command-line tool in the repo (`tools/licence`) that creates a key pair and issues/inspects licence files. It reads the private key from a file path the vendor supplies.
- **Clock tampering (on-prem):** Bina stores the latest date it has seen; if the server clock goes backwards, it uses the stored date for expiry checks.

**Seats**
- Seats are stored in Bina's database per tenant: `(user_id, module_key)` in `per_module` mode, `(user_id, 'pooled')` in `pooled` mode. Users come from the Keycloak directory (Plan 02 Task 9).
- Who needs a seat: anyone who uses a licensed module with a role other than `viewer`. A `viewer` can read licensed modules without a seat. An `admin` needs a seat to work in a module but never needs one to manage settings, users' seats or the licence.
- Switching mode at renewal: pooled → per_module gives every seated user a seat in each licensed module up to that module's limit, in order of seat assignment date, and lists who couldn't be placed; per_module → pooled gives one pooled seat to every user who held any seat, up to the limit, same rule.
- **New licence with fewer seats or fewer modules:** accepted; nobody is unseated; the module shows "over limit — free N seats" to admins and no new seats can be assigned there until it is back under the limit. A module removed from the licence becomes hidden; its data is kept and comes back if it is licensed again.

**Enforcement**
- API: a `require_module(key)` dependency next to `require_roles`. It refuses with 403 `{"code":"module_not_licensed"}` when the tenant's licence lacks the module, and 403 `{"code":"no_seat"}` when the user needs a seat and has none. Denials are audited like `permission.denied`.
- Read-only after grace: every create/update/delete request in licensed modules and Core is refused with 403 `{"code":"licence_expired_read_only"}`; reads and exports work. Exempt so deadlines are never missed: the worker's reminder sending, and marking a clock as sent (recording that a notice went out).
- Worker: before running an AI job for a module, the worker checks the tenant's licence; if the module is not licensed or the licence is read-only, the job is completed as `skipped` with a reason, not retried. Reminder emails are never skipped for licence reasons.
- No licence uploaded yet: only Core works (an on-prem first run shows the licence screen to admins).
- UI: the app reads `GET /me/entitlements` (licensed modules, which ones this user holds seats in, licence status and days left) to build the menu; unlicensed modules don't appear; a licensed module without a seat shows "Ask your admin for a seat".

**Warnings**
- Emails to tenant admins 30, 14 and 7 days before `ends_on`, on the end day, and when the grace period starts and ends; in-app banner throughout. Uses the Plan 02 mailer and worker; sent once each (unique key per licence and step).

**Screens**
- **Admin → Licence & seats:** licence summary (customer, mode, dates, status), per module (or pooled) used/allowed, user list with seat toggles, upload new licence, over-limit warnings.

**Settled after the builder check (Claude's calls)**
- **Depends on Plan 02 being merged** (Keycloak directory, mailer, reminder worker). Plan 03 starts after Plan 02.
- **Mode switch at renewal follows the over-limit rule:** everyone who held a seat keeps access in the new mode; modules over their limit show "free N seats" and take no new seats until under. Nobody loses access from a renewal.
- **Licence history, not one row:** every accepted licence is kept. A licence with `starts_on` in the future is stored as **pending** and becomes current on its start date; the current licence stays in force until then. `issued_at` ordering applies among licences for the same period.
- **Edition is checked:** Bina knows its edition from configuration (`BINA_EDITION=saas|on_premise`); a licence for the other edition is refused on upload.
- **Who uploads:** in SaaS the vendor operator uploads (CLI or the admin screen); customer admins may also upload a file the vendor sent. On-premise the customer admin uploads.
- **Tenant id on-premise:** this plan adds a small install command that creates the tenant row and its Keycloak `tenant_id` mapping and prints the tenant id for the vendor. In SaaS tenants stay operator-provisioned as today.
- **Read-only allow-list:** reads, exports, licence upload, seat assign/free, and the deadline exemptions in §6 stay open. Core AI questions (Q&A) are blocked when read-only, since they create records and spend AI calls.
- **Seats and roles:** a user without a seat in a module acts as a `viewer` there (read only), whatever their roles — including `admin`. A seat is needed only to create, change or decide.

## 7. Left to the builder

Table and API design, file format details beyond the fields above, where `require_module` is applied route by route, CLI ergonomics, caching of the parsed licence, and screen layout within parent §6-UX.
