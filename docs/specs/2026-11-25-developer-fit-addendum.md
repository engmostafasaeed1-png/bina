# Murshed for developer companies — design addendum

Date: 2026-11-25 · Status: APPROVED by owner 2026-11-25 · Amends: `2026-11-22-ai-construction-platform-design.md`, `2026-11-24-pmo-agent-design.md`

## 1. Why

The owner wants Murshed to fit **construction developer companies** (the employer/owner side: real-estate and giga-project developers), not only main contractors. Today the platform is contractor-side by design.

## 2. What fits today, what does not

| Area | Fits a developer? | Why |
|---|---|---|
| PMO data imports (Plan 04: P6, Aconex, Unifier, Oracle Fusion / SAP / B1 cost) | **Yes** | Built relative to `own_organisation` and mail direction, not to "the contractor". Unifier and Aconex are often owner-mandated, so developers hold this data first. |
| Licensing, seats, on-premise (Plan 03) | **Yes** | Role-neutral. |
| ERP cost meaning | **Mostly** | For a developer, commitments are contracts with contractors and consultants, and actuals are certified IPCs. Same tables, different labels. |
| Notices & Claims (Plan 02) | **No** | Prompts say "working for a main contractor". They find duties the contractor must give, and draft the contractor's notices. |
| PMO design ideas 1–4 (Plan 05) | **No** | Contractor-side: "what the contractor is owed", contractor EOT draft, contractor cash flow. |
| Deck and demo | **No** | Titled "for main contractors" and "contractor side". |

## 3. Approaches

- **A. One platform, a contract role per project (recommended).** Each project records our role on its contract: `contractor`, `employer` (developer) or `employer_agent` (a PMC or Engineer acting for the developer). The same modules read the role and mirror their behaviour. One code base; a developer and its contractors could even both use Murshed on the same job.
- **B. A separate developer edition.** It duplicates prompts, screens and tests, and the two drift apart. Rejected.
- **C. Sell developers dashboards only.** This leaves Notices & Claims wrong for them, and the contract side is where Murshed wins. Rejected.

## 4. Proposed design (approach A)

1. **Data:** a `contract_role` on `projects`, shared by every module. Values: `contractor` | `employer` | `employer_agent`. Default `contractor`, so existing projects behave as now. It is set by a `contracts_manager` or `admin` and audited.
2. **Notices & Claims, by role:**
   - *Developer / PMC:* track the **employer's own duties**: payment periods for IPCs, replies to contractor claims and EOT requests, the Engineer's determination periods, and notices of employer claims (delay damages, defects).
   - Register **incoming contractor notices** with their reply clocks.
   - Flag a **contractor notice that came late** (a possible time-bar defence), for the contracts manager to decide.
   - Draft employer letters.
   - People still decide everything. Murshed never states that a claim is time-barred; it shows the dates and clauses.
3. **PMO agent for a developer:**
   - **Portfolio across contractors:** many projects and contractors, compared on progress, cost and claims.
   - **Contractor EOT claim review:** the same windows analysis on the contractor's P6 updates, used to test the contractor's claim.
   - **Schedule-health watch:** the same checks, plus a flag for manipulation in submitted programmes.
   - **Development budget:** budget, committed, certified and forecast-to-complete per project, with variation exposure.
   - **Consultant and contractor performance:** response times on submittals and RFIs, per party.
4. **Later, after pilots:** off-plan sales and escrow progress reporting (construction progress certified for escrow release in KSA, UAE and Egypt). Handover and snagging. This needs owner research per market first.
5. **Positioning:** the deck and demo become "for contractors and developers", with a developer version of the value and PMO slides.

## 5. Effect on the build

- **Plan 04 (in progress):** add `contract_role` in one small migration plus the setting API (one task, after Task 8). No other Plan 04 change.
- **Plan 02 code (merged):** role-aware prompts and duty kinds. A new **Plan 04b** after Plan 04, before the Bina → Murshed rename.
- **Plan 05:** each idea gets its employer-side variant, as in §4.3.
- **Owner hand-off:** one developer pilot and its sample exports, and native review of employer-side Arabic letters.

## 6. Owner to confirm

- Approach A, and `contract_role` added in Plan 04 now.
- Developers are a **second segment beside contractors**, not a switch away from contractors.
