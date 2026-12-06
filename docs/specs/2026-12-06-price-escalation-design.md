# Contract price escalation tracker — Design

Date: 2026-12-06 · Status: DRAFT, design calls made by us under the owner's "proceed and finish asap" (each marked **our call**) · Builds on: licensing, the PMO cost import (ERP lines), the AI gateway and job queue, the off-plan escrow module (`2026-12-04-offplan-escrow-design.md`) for structure and screen patterns

## 1. Intent and why

Most construction contracts in the Gulf and Egypt that run longer than a year carry a **price adjustment clause**: the contract price moves with official cost indices (steel, cement, fuel, labour, exchange rates). FIDIC 1999 Sub-Clause 13.8 and FIDIC 2017 Sub-Clause 13.7 ("Adjustments for Changes in Cost") give the usual shape: each payment is multiplied by a factor Pn built from a fixed portion and weighted index ratios.

Today the calculation lives in a spreadsheet on one engineer's laptop. Index values are typed by hand from the statistics office's site, months later; provisional values are used and never revisited; nobody sees the total exposure until the final account. A developer learns about a large escalation claim when it lands, and a contractor misses money it could claim because nobody noticed that an index crossed the contract's threshold.

**Who uses it and for what (our call):** on a **developer (employer) project**, the cost manager and the contracts team: they see the exposure the formula creates, and check the contractor's escalation claims against their own figures. On a **contractor project**, the commercial manager: the same calculation shows what can be claimed and when a claim or notice is due. The calculation is the same on both sides; only the wording changes ("exposure" vs "claimable").

## 2. Goals, non-goals, anti-goals

**Goals**
1. A **Price escalation** tool on each project where the user records the contract's price-adjustment formula: fixed portion, weighted indices, base month, lag, threshold, cap, contract value and currency, completion date.
2. A **tenant-level index library**: series with monthly values (provisional or final), entered by hand or uploaded as CSV, picked from a seeded catalogue of common series **names** (no values).
3. **Payment periods** per contract (month, amount subject to adjustment), typed in, uploaded as CSV, or pre-filled from PMO cost data when `pmo` is licensed.
4. For each period: the factor **Pn**, the **adjustment**, the **cumulative** adjustment, a **provisional** flag, and the **revision** when final index values replace provisional ones.
5. A **forecast** of the remaining exposure: the unbilled contract value spread to completion, priced with the latest index values.
6. **Warnings**: threshold crossed (a claim or notice is due), index value missing, cap nearly reached. With `notices_claims` licensed, the threshold warning links to the place to start a claim or notice.
7. **CSV export** of the calculation per contract, for a claim submission.
8. **"Suggest from contract"** (optional AI): from the pasted clause text, the AI proposes the formula; the user confirms before anything is saved.
9. The demo company gets an escalation story on both demo projects.

**Non-goals (now)**
- No external data feed from GASTAT, CAPMAS, central banks or anyone else. Values come in by hand or CSV. (A feed is later work.)
- No other formula shapes (cost-plus, basket-of-materials with quantities, labour-hour adjustments). Only the FIDIC-style weighted-index formula.
- No automatic claim or notice creation, no letter drafting. The threshold warning only links to the notices/claims module.
- No variation or dayworks pricing, no adjustment of individual BOQ items.
- No portfolio column (YAGNI, our call); the warnings show on the tool only.
- No more than one formula per project in this version (one main contract per project, like escrow's one account).

**Anti-goals (would make it a failure even if it works)**
- **Stating that a country's law requires a formula, threshold or index.** The formula, threshold and cap come only from the contract as entered. The catalogue lists series names only, each marked "verify the official source"; no copy says what is legally required.
- **Inventing index values.** The product never fills a missing value (no interpolation, no carry-forward for actual periods). A period with a missing value shows "not available", never 0.
- **Silently changing a past result.** When a final value replaces a provisional one, the earlier periods are recomputed and the change is shown next to them.
- **Downloading anything at runtime** or adding a third-party library.

## 3. Constraints

- New licence key **`price_escalation`**, sold alone: it needs neither `pmo` nor `notices_claims` (**owner brief**). Older installs ignore unknown keys already.
- All project roles: the tool shows on `employer`, `contractor` and `employer_agent` projects (**our call**: the supervision consultant checks escalation claims for the employer; the calculation is the same). Wording follows the role: "exposure" for employer and employer_agent, "claimable" for contractor.
- Money `Numeric(20, 4)` in the contract currency, one of `SAR`, `EGP`, `AED`, `QAR`, `USD` (a field of the setup; no conversion). Index values `Numeric(18, 6)`; weights and fixed portion `Numeric(7, 4)`; percentages `Numeric(7, 2)`.
- Arabic and English for every screen and the export headings, RTL included. Dates (tender date, base date, completion date) show Hijri beside Gregorian. Index and period **months** show as Gregorian month and year only (**our call**: index publishers and payment certificates use Gregorian months).
- Tenant isolation by row-level security on every new table; an audit event for every change (ids and figures only, no personal data).
- Roles: read `CAN_READ`; change setup, library series, index values and periods `CAN_DECIDE`; CSV uploads `CAN_UPLOAD`.
- Works with no AI key: the suggestion is optional; the job ends `skipped` and nothing changes.
- Dar CRM look; the frontend follows `frontend/components/escrow/` patterns.

## 4. Approaches considered

- **A. Formula tracker with a tenant index library (chosen, our call).** One formula per project, a shared library of series, periods typed or pre-filled, results computed on read. Small enough for one step.
- **B. Spreadsheet import only** (upload the engineer's workbook). Rejected: every workbook differs; the product would compute nothing and catch nothing.
- **C. Live index feeds.** Rejected for now (anti-goal: no runtime downloads; no open APIs we have checked).

## 5. Design

### 5.1 Index library (tenant level)
- **Series:** name EN and AR, country (`SA`, `EG`, `AE`, `QA`, `other`), source text (free, e.g. "GASTAT — Building Materials Cost Index, table 3"), unit (e.g. "index points", "SAR per USD"), optional `catalogue_key`.
- **Values:** one per series and month: month (stored as the first day), value (> 0), status `provisional` | `final`, optional note. When a provisional value is replaced by a final one, the old figure is kept as `provisional_value` (it drives the revision, §5.4). A final value can be corrected but never turned back to provisional (**our call**, 409 `already_final`).
- **CSV upload** per series: `month,value[,status]`, header optional, month as `YYYY-MM` or `YYYY-MM-01`, status default `final`, UTF-8 with or without BOM, at most 1 MB and 2,000 rows. All or nothing: any bad row refuses the whole file with the list of row errors (**our call**). Rows upsert by month.
- **Catalogue (seeded in code, names only):** Saudi GASTAT building materials — steel rebar, cement, ready-mix concrete, diesel; Egypt CAPMAS building materials — reinforcing steel, cement; SAMA USD/SAR exchange rate; CBE USD/EGP exchange rate; UAE and Qatar statistics office construction materials (generic). Each entry carries "verify the official source" and no values. "Add from catalogue" creates a library series the user then fills.
- **Exchange rates are just series.** A foreign-currency portion of the price is one more weighted item whose series is an exchange rate (owner brief: "exchange rate as just another index"). No special currency logic.
- A series used by a formula cannot be deleted (409 `series_in_use`).

### 5.2 Contract setup (per project)
One setup per project in this version:
- **currency** (`SAR`/`EGP`/`AED`/`QAR`/`USD`), **contract value**, **completion date**;
- **tender submission date** (optional) and **base month**: default = the month of (tender date − 28 days), editable (FIDIC's base date is 28 days before the latest date for submission of the tender; the user may enter another month from the contract);
- **lag** in months (0–12, default 0): period month m uses index values of month m − lag;
- **fixed portion a** and **items**: up to 10, each a library series, a weight bᵢ > 0 and an optional label ("Steel"). **a + Σbᵢ must equal exactly 1.0000**, else 422 `weights_not_one`. a ≥ 0. A series appears at most once;
- **threshold** (optional, %) with **mode** `excess` (only the part beyond the threshold is paid) or `full` (the whole move is paid once the threshold is passed); mode is set iff the threshold is set;
- **cap** (optional, % of contract value) on the absolute cumulative adjustment;
- **PMO party** (optional, employer side only): the contractor's name as it appears on ERP supplier invoices, to filter the PMO pre-fill (§5.3).

### 5.3 Periods
- One row per month: month, **amount subject to adjustment** (≥ 0, contract currency), source `manual` | `csv` | `pmo`, optional note. Typed in (the whole list saved at once), uploaded as CSV (`month,amount[,note]`, same rules as §5.1, upsert by month), or pre-filled.
- **PMO pre-fill (our call on which lines):** when `pmo` is licensed, "Fill from PMO" proposes one row per posting month from the current (not superseded, not flagged) ERP cost lines of the project in the contract currency: `customer_invoice` on a contractor project; `supplier_invoice` on an employer or employer_agent project, filtered by PMO party when set. It is a **proposal**: the rows are shown and saved only when the user confirms. Lines in another currency are left out and counted. Without `pmo` the button is hidden and the endpoint answers 403 `module_not_licensed`.

### 5.4 Calculation (on read, nothing stored)
For each period in month order:

- Iᵢ0 = value of series i for the base month; Iᵢn = value of series i for (period month − lag).
- **Pn = a + Σ bᵢ · (Iᵢn / Iᵢ0)**, ratios unrounded, Pn rounded to 6 places (half-even).
- **Move** d = Pn − 1; threshold t = threshold % / 100 (0 when unset).
  - no threshold: factor = d;
  - `full`: factor = d when |d| > t, else 0;
  - `excess`: factor = sign(d) · (|d| − t) when |d| > t, else 0.
  - **|d| exactly equal to t gives no adjustment and no warning** ("exceeds" is strict).
- **Raw adjustment** = amount × factor, rounded to 2 places (half-even). Adjustments are symmetrical: a fall in the indices gives a negative adjustment (**our call**, as FIDIC's formula does).
- **Cap:** cap amount = contract value × cap % / 100. Applied adjustment = clamp(cumulative before + raw, −cap, +cap) − cumulative before; the period is marked `capped` when applied ≠ raw.
- **Provisional:** a period is `provisional` when any value it uses (base or current) is provisional.
- **Missing values:** when any value it needs is missing, the period's Pn and adjustment are "not available" (null), it adds nothing to the cumulative, and an `index_missing` warning names it. A missing base value makes every period not available.
- **Revision:** when any value a period uses carries a `provisional_value` (a provisional figure later replaced by a final one), the period's adjustment is also computed with those provisional figures, through the same cap sequence; `revision` = adjustment now − adjustment then. Shown next to the period.
- **Forecast:** remaining value = max(0, contract value − Σ period amounts). Remaining months = the months after the last period (or from the current month when there is none) up to the completion month inclusive; when that count is 0 and value remains, one month (**our call**). The remaining value is spread evenly (the last month takes the rounding remainder) and each month is priced with **the latest value of each series** (any status; the forecast is marked provisional when one is provisional), the same threshold rule, and the cap continuing from the actual cumulative. **Exposure** = cumulative adjustment + forecast adjustment.

**Worked example (used verbatim by the tests).** Contract value SAR 20,000,000; completion 2026-06-30; tender submission 2025-02-10 → base date 2025-01-13 → base month **2025-01**; lag 0; a = 0.20; steel b = 0.40, cement b = 0.25, diesel b = 0.15 (sum 1.00); threshold 5 %.

| Series | Base 2025-01 | 2025-12 | Ratio |
|---|---|---|---|
| Steel | 120.0 | 138.0 | 1.15 |
| Cement | 95.0 | 99.75 | 1.05 |
| Diesel | 80.0 | 84.0 | 1.05 |

Pn = 0.20 + 0.40 × 1.15 + 0.25 × 1.05 + 0.15 × 1.05 = 0.20 + 0.46 + 0.2625 + 0.1575 = **1.080000**; d = 8 %.
Period 2025-12, amount SAR 2,500,000:
- `excess` mode: 2,500,000 × (0.08 − 0.05) = **SAR 75,000.00**;
- `full` mode: 2,500,000 × 0.08 = **SAR 200,000.00**;
- no threshold: **SAR 200,000.00**.

Earlier periods total SAR 10,000,000 with |d| ≤ 5 % (adjustment 0), so cumulative (excess) = SAR 75,000.00 and Σ amounts = SAR 12,500,000.
Forecast (latest values = the 2025-12 values): remaining 20,000,000 − 12,500,000 = SAR 7,500,000 over 2026-01 … 2026-06 = 6 months → SAR 1,250,000 a month; excess factor 0.03 → SAR 37,500 a month → forecast **SAR 225,000.00**; exposure **SAR 300,000.00** (`full` mode: forecast SAR 600,000.00).
Revision: steel 2025-12 was provisional at 138.0, then final at 139.2 → ratio 1.16 → Pn 1.084000 → excess adjustment SAR 85,000.00; revision **+SAR 10,000.00**.
Threshold boundary: steel 127.5, cement 100.9375, diesel 85.0 (all ratios 1.0625) → Pn **1.050000** → |d| = 5 % exactly → adjustment 0, no warning. Steel 127.6 instead → Pn 1.050333 → excess adjustment **SAR 832.50** and a warning.
Cap: cap 0.5 % → SAR 100,000; `full` mode raw 200,000 → applied **SAR 100,000.00**, `capped`.

### 5.5 Warnings (computed on read)
- **`threshold_crossed`** (warn): the latest period with a computed Pn has |Pn − 1| above the threshold — "an adjustment claim or notice is due". Only when a threshold is set (**our call**: without one every period adjusts and nothing is "crossed"). When `notices_claims` is licensed the warning carries a link: on employer and employer_agent projects (the developer side, like the rest of the app) to the Contract tool's Claims tab, on contractor projects to the Deadlines tool. Link only; nothing is created.
- **`index_missing`** (info): one per period (and one for the base month) that lacks a value; figures name the month and the series.
- **`cap_near`** (warn): |cumulative adjustment| ≥ 90 % of the cap (includes reached). Based on actual periods only, not the forecast (**our call**).

### 5.6 AI: "Suggest from contract" (optional)
- The user **pastes** the price-adjustment clause text (at most 20,000 characters). Picking it from a project document is later work (**our call**: text extraction from PDFs is not needed for the first version).
- A queued job `escalation_suggest` asks the model, through the existing gateway (AI router, token counting), for the fixed portion, the items (a description and a weight each — descriptions, not library series), the base date rule, lag, threshold and mode, and cap, in a fixed line format the backend parses. The answer is stored on the setup as a **suggestion**; the screen shows it next to the form with "Apply to form", and the user maps each description to a library series and saves. Nothing in the setup changes until the user saves.
- The model gets only the pasted clause text. No paid calls in tests (fake backend); the demo company uses the scripted backend. With no usable AI the job ends `skipped`.

### 5.7 Screens
Project → **Price escalation** tool (tabs in the address, like escrow):
- **Results** (default): warnings on top; summary strip (cumulative adjustment, forecast, exposure, latest Pn, cap used); the periods table (month, amount, Pn, adjustment, cumulative, provisional / capped / revision badges, "not available" when missing); a chart of cumulative adjustment by month with the index ratios (Iᵢn / Iᵢ0) as lines; the forecast card; "Export CSV"; periods editor (add, edit, CSV upload, "Fill from PMO" when allowed).
- **Setup:** the form of §5.2 with a live "a + Σb = 1.0000" check, dual dates, and "Suggest from contract".
- **Indices:** the library: series list with latest value and status, add from catalogue or new, values table per series (edit, add, CSV upload), each catalogue series marked "verify the official source".
- Launchpad: a "Price escalation" tile with the functions Results and Indices.

### 5.8 Export
`GET …/escalation/export.csv`: one row per period — month, amount, one column per series (Iᵢn), Pn, factor, adjustment, cumulative, provisional, capped, revision — then the formula on header lines (currency, contract value, base month, lag, fixed portion, threshold with its mode or none, cap or none, and each index with its weight and base value), in the user's language (UTF-8 with BOM so Excel opens Arabic correctly). Audit event `escalation.exported`.

### 5.9 Demo (deterministic, generated in the pack)
- **AR-P1** (developer, SAR): contract with the demo contractor, contract value SAR 96,000,000, completion 10 months after today; a = 0.20, steel 0.35, cement 0.20, ready-mix 0.15, diesel 0.10; threshold 5 % excess; cap 10 %. Library series labelled "demo values — not official". 12 monthly periods ending last month; steel and cement rise so |Pn − 1| climbs from under 1 % to over 6 %: periods 11 and 12 exceed 5 % (`threshold_crossed` on first open), period 12's steel value is provisional, period 11's steel value was revised from provisional to final (a visible revision). No `cap_near`.
- **C2-MARINE** (contractor, SAR): a = 0.30, steel 0.40, diesel 0.30, threshold 5 % full, no cap, 6 periods, all within the threshold — no warnings; shows "claimable" wording.

## 6. Decisions (owner brief, 2026-12-06)
- Build the price escalation tracker; licence `price_escalation`, sold alone; uses PMO cost data when `pmo` is also licensed.
- FIDIC-style formula only, with threshold (excess or full), cap, lag and provisional values.
- Tenant index library with a names-only catalogue; no external feed.
- One optional AI task (suggest from contract); user confirms before saving.
- Demo on AR-P1 and C2-MARINE; release notes and licence key documented.

## 7. Left to the builder
- Exact copy in both languages, chart styling, icons.
- Table and endpoint names within the plan, test names beyond those the plan fixes.
- The AI prompt wording (with its own prompt version and pinned hash).

## 8. Open points (to confirm with a lawyer or the first customer)
- Q1: Is "symmetrical" (negative adjustments when indices fall) right for the customer's contracts, or do some clauses adjust upwards only? (Easy to add as a setup flag later.)
- Q2: Does the threshold apply to each period's move (as built) or to the cumulative move? Some particular conditions word it differently.
- Q3: Which official series the first customer's contracts name (GASTAT table numbers, CAPMAS series), so the catalogue names match the contract wording.
- Q4: Should the cap count the forecast for the `cap_near` warning? Built on actuals only.
