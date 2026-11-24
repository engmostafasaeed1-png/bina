# Plans 04–05 — PMO Agent (data foundation and first features) — Design

Date: 2026-11-24 · Status: APPROVED by owner 2026-11-24 · Parent: `docs/specs/2026-11-22-ai-construction-platform-design.md` · Builds on Plan 02 (notices and claims) and Plan 03 (module licensing) · Market research: `pmo-market-research.md` (owner's project folder)

## 1. Intent and why

The owner wants a powerful PMO agent that does the work of a main contractor's PMO team, using the company's own systems: Primavera P6, Oracle Aconex, Oracle Unifier, and the ERP (Oracle Fusion, SAP S/4HANA, SAP Business One). It is sold as its own licensed module (`pmo`, Plan 03).

Market research (Nov 2026) shows the gap Bina can own: tools today either automate documents (Procore, Trunk Tools), analyse schedules (nPlan, ALICE, SmartPM) or chat inside one product (Oracle, Hexagon, Kahua). **None joins contract entitlement, schedule, cost and correspondence for the contractor**, none is Arabic/Hijri or FIDIC/Saudi aware, and all are cloud-only. Bina already has the contract side (Plan 02's notice register and deadline clocks), so the PMO agent starts where only Bina can win: linking letters, schedule and cost to what the contractor is owed.

People decide; Bina suggests. The agent reads systems, analyses, drafts and warns. It never writes into P6, Aconex, Unifier or the ERP, and a person confirms every finding before it is used.

## 2. The PMO work, by topic (owner decision)

The PMO agent's work is organised into 11 topics. Only the first-stage features (§5) are built in Plans 04–05; the rest are the roadmap.

| # | Topic | Main sources |
|---|---|---|
| 1 | Schedule and progress | P6 |
| 2 | Delay analysis and extension of time (EOT) | P6, Aconex, Plan 02 notices |
| 3 | Cost, budget and earned value | ERP, Unifier |
| 4 | Cash flow and billing | ERP, Unifier |
| 5 | Change orders and variations | Unifier, Aconex, ERP |
| 6 | Documents and correspondence | Aconex |
| 7 | Risks and issues | all |
| 8 | Reports and dashboards (Arabic and English) | topics 1–7 |
| 9 | Governance and procurement | ERP, Unifier |
| 10 | Contract entitlement and claims | contract, Plan 02 |
| 11 | Field capture and site intelligence | site feeds (consume, not build) |

Roadmap ideas from the research, in rank order: (1) notice-trigger detector, (2) entitlement-linked delay analysis with EOT draft, (3) variation value tracker, (4) contractor cash-flow and billing forecast, (5) bilingual weekly PMO report traced to sources, (6) schedule-health and manipulation watch, (7) correspondence obligation register, (8) submittal/RFI bottleneck predictor, (9) risk library learned from own projects, (10) on-premise deployment (already a Bina property).

## 3. Goals, non-goals, anti-goals

**Goals**
- **Plan 04 — PMO data foundation:** bring P6, Aconex, Unifier and ERP data into one set of Bina records per project, by file import, with a dated snapshot per import, and screens to see it.
- **Plan 05 — first PMO features:** ideas 1, 2 and 3 (§5), each cited to source records and confirmed by a person.
- ERP support for **Oracle Fusion Project Management, SAP S/4HANA WBS elements and SAP Business One Projects** (owner decision).
- Licensed as module `pmo`; all of it works on-premise and offline.

**Non-goals (these plans)**
- Live API connections (Aconex REST, P6 EPPM, Fusion REST, SAP OData, B1 Service Layer). The import design must let them plug in later without changing records; they are a later plan per system.
- ERPs that keep cost only in the general ledger by cost centre (owner decision: target project-costing setups only).
- Any write-back to an external system.
- Topics 4, 7, 8, 9, 11 features (roadmap); a chat "ask the PMO" assistant; Microsoft Project files.
- Certified forensic delay opinions. Bina drafts; the contractor's planner or expert signs.

**Anti-goals (failure even if it works)**
- An EOT draft or delay finding stated as fact without citations to the schedule updates and letters it rests on.
- An import that overwrites an earlier schedule update or cost snapshot (delay analysis needs history).
- Rows silently dropped: every import ends with counts of imported, skipped (with reason) and unmapped rows.
- Cost counted twice (the same ERP line imported twice, or from two files).
- A notice clock started from an Aconex letter without a person confirming the event (Plan 02 rule holds).
- One tenant's data visible to another.

## 4. Approaches considered

**Getting the data**
| | Approach | Trade-off |
|---|---|---|
| A | File import only | Works offline and on-premise, no customer IT approval, fast pilots; data as fresh as the last upload |
| B | Live API connections from the start | Always fresh; needs per-customer API access (Aconex per-project Oracle registration), slow for pilots, more failure points |
| **C** | **Import first, built so live connections plug in later** | **A's speed now, B per customer later, no rework. Chosen.** |

**How the agent runs**
| | Approach | Trade-off |
|---|---|---|
| **A** | **Background jobs in Bina's worker (as Plan 02): fixed analysis steps, Claude reads letters and explains; every finding cited and confirmed** | **Predictable, auditable, same in SaaS and on-premise, reuses Plan 02's worker, clocks, citations. Chosen.** |
| B | Open-ended agent on Anthropic's hosted agent service | Flexible for one-off questions; cannot run on-premise/offline, harder to audit, less repeatable |

## 5. Decided by the owner

1. PMO work organised into the 11 topics of §2.
2. Research-backed priorities; start with ideas 1 and 2 on Aconex and P6, and (after the owner added ERP) idea 3 with the ERP cost side.
3. Sources: P6, Aconex, Unifier (original request), Oracle Fusion, SAP S/4HANA, SAP Business One.
4. ERP target: Fusion Project Management, SAP WBS elements, B1 Projects (project costing).
5. Read-only; people approve (Bina principle, accepted when the topics were proposed).
6. **Licensing is flexible: PMO sells alone or together with Notices & Claims.** A customer can license `pmo` on its own, connected to their ERP, P6, Aconex and Unifier, or license it alongside `notices_claims`, where the two work as one.
   - **PMO alone:** all Plan 04 data and screens. Delay analysis per P6 update, where the planner sets who carries each window's delay by hand. Variation tracker with status, value and cost links.
   - **PMO with Notices & Claims:** adds the notice-trigger detector (idea 1), the risk owner taken from the confirmed contract register and events linked to clocks (idea 2), and the "instruction with no variation notice" flag (idea 3).
   - Features that need the other module show "Needs the Notices & Claims module" to admins rather than disappearing silently. In `per_module` seat mode, a user needs a seat in each module they act in (Plan 03 rule).
7. Approaches: the owner asked for the best and most flexible choice. Data is imported first, built so live connections plug in later (§4 C). The agent runs as background jobs in Bina's worker (§4 A).

## 6. Claude's calls (owner to check)

**Data foundation (Plan 04)**
- **One set of records** per tenant and project: schedule (snapshot, activity, relationship, WBS, calendar, resource assignment optional), correspondence (Aconex mail: number, type, from/to organisation, dates, subject, reply-required-by, thread, attachments as Plan 01 documents), Unifier business-process records (type such as change order / variation / RFI, number, status, amounts, dates, links), ERP cost (project, task/WBS element/B1 project-and-phase as "cost element", budget, commitment/PO, actual cost, supplier invoice, customer invoice/billing, receipt; currency and amount in source and in project currency).
- **Imports:**
  - P6: `.xer` and P6 XML; each upload is a dated **schedule update** (data date kept); baseline flagged by the user.
  - Aconex: the mail register export (CSV/XLSX) plus the attached PDFs (zip); mail already in Bina by number is updated, not duplicated.
  - Unifier: business-process record export (CSV/XLSX) per BP type.
  - ERP: CSV/XLSX exports from each ERP's own reporting tool (Fusion OTBI/BI Publisher, SAP CDS/ALV export, B1 query export), with a **built-in mapping profile per ERP** listing expected columns; the customer confirms or adjusts the column mapping once per source and Bina remembers it.
  - Every import is a job with a report: rows imported, updated, skipped with reason, unmapped values. Re-importing the same file is detected (content hash) and refused. ERP lines carry their source id so a line is never counted twice.
- **Links between systems** are records a person confirms: P6 activity ↔ ERP cost element, Aconex mail ↔ Unifier record, Unifier change order ↔ ERP cost element. Bina proposes links (matching codes, names, references; Claude for fuzzy matches) and a person confirms in bulk.
- **Live connections later** implement the same import interface (source → records), so records and features do not change.
- **Screens (Plan 04):** per project — Schedule (updates list, finish-date trend, critical path of the latest update), Correspondence (Aconex mail list with filters and threads), Change records (Unifier), Cost (budget / committed / actual / billed by cost element), Imports (history and reports), Links (proposed / confirmed).
- **Earned value** (SPI/CPI) is computed only where P6 activities are linked to cost elements and a cost-loaded or budgeted figure exists; otherwise the screen says why it is not shown.

**First PMO features (Plan 05)**
- **Idea 1 — Notice-trigger detector.** Imported Aconex mail (and its PDFs) runs through Plan 02's letter reading against the confirmed notice register, automatically on import, for incoming mail of chosen types (instruction, letter, site instruction, RFI response). Proposed events go to Plan 02's confirm/dismiss queue; confirmed events start Plan 02 clocks. Outgoing mail of type "notice" is matched to running clocks and **proposed** as "sent" for a person to confirm.
- **Idea 2 — Entitlement-linked delay analysis.** Method: **windows analysis on contemporaneous P6 updates** (compare each update with the previous one: finish-date and critical-path movement per window, which activities drove it). Each window's movement is linked to confirmed events (Plan 02) whose activities are on the driving path, and to the event's risk owner from the contract register (employer-risk event vs contractor). Output: a delay register per window, and an **EOT draft** (`.docx`, Arabic/English, Plan 02's letter rendering) citing the updates, activities, letters and clauses, marked "Draft — for planner review". The planner can override any attribution with a reason; overrides are logged.
- **Idea 3 — Variation value tracker.** A variation record per instruction: source letters and Unifier records, status (instructed → notified → priced → submitted → approved / rejected), value claimed / approved, and the ERP cost elements it hits. Flags: cost booked to a variation's cost element with no approved variation; an instruction with no variation notice (linked to Plan 02 clocks); approved value below cost to date. Claude proposes variation candidates from mail and Unifier; a person confirms.

**Settled after the builder check (Claude's calls)**
- **Critical path: trust P6, no CPM engine in these plans.** Delay windows use the values P6 stored in each update (total float, critical flag, driving relationships, data date, finish dates). Bina states this on screen and in the EOT draft ("as scheduled in update N"). A Bina CPM engine is a later roadmap item.
- **Concurrent delay: the planner decides.** When a window has driving delays from both an employer-risk event and a contractor cause, Bina marks the window "concurrent — planner to decide" and does not apportion. The EOT draft includes only windows the planner has attributed, and shows concurrency plainly.
- **Event ↔ P6 activity link:** a new confirmed link. Claude proposes the activities an event affects (from letter text vs activity names/codes/WBS); a `contracts_manager` confirms. Without a confirmed link the event is not used in delay attribution.
- **Risk owner per duty/event:** Plan 05 adds a field to Plan 02 register duties and events: `employer_risk` · `contractor_risk` · `shared` · `unknown`. Register extraction proposes it from the clause; a `contracts_manager` confirms; `unknown` events are not attributed. Plan 05 extends Plan 02's extraction prompt for this; existing confirmed duties show "risk owner not set" until a person sets it.
- **ERP data shape:** budgets and commitments are imported as **dated balance snapshots** (each import kept, the newest one per source is current). Actual costs and invoices are **lines keyed by the ERP's own id** (SAP document + line item, Fusion expenditure item / invoice line id). When an export has no stable line id (common in B1 queries), the import covers a stated **period** and replaces that period's lines for that source as one unit, with the replaced set kept in history.
- **Mapping profiles** start from named standard reports and are finalised from real sample exports (hand-off below): SAP S/4HANA line items CJI3 (actuals) / CJI5 (commitments) / budget report; Fusion Project Costing and Project Control subject areas via OTBI or BI Publisher; B1 Projects via a query export. Until a sample exists, a profile is marked "draft — verify with a real file".
- **Variation cost link:** both practices are supported. If the customer opens a cost element per variation, cost links through it. Otherwise cost links through the commitment/PO lines a person attaches to the variation. If neither link exists, the tracker shows "cost not linked" rather than a figure.
- **Currency:** Bina uses the project-currency amounts the ERP export already carries (Fusion PPM and SAP PS hold them) and keeps the transaction currency and amount. No Bina exchange-rate table; if an export lacks project-currency amounts, its lines import with a "no project-currency amount" flag and are left out of totals, with the count shown.
- **Owner hand-off:** sample exports from at least one pilot per ERP (anonymised), one P6 update series, one Aconex mail export and one Unifier BP export, stored outside git like Plan 02's real documents.

**Cross-cutting**
- Module `pmo` covers all Plan 04–05 screens, imports and jobs (Plan 03 `require_module`).
- Roles: imports and link confirmation — `project_user` and up; attribution overrides, variation status, EOT drafts — `contracts_manager`; reading — `viewer`.
- Dates shown in Hijri and Gregorian; amounts in project currency with source currency kept.
- Large files: P6 `.xer` up to ~100 MB and ERP exports up to ~1M rows are parsed streaming in the worker.
- Accuracy: synthetic test sets in git (P6 update series with planted delays, Aconex exports with planted triggers, ERP exports per profile); measured: trigger recall, delay-window attribution correctness, variation-to-cost link precision; real customer data stays outside git as in Plan 02. Not a gate for merging.

**Order:** Plan 03 (licensing) → Plan 04 (data foundation) → Plan 05 (first features). The parent design's ERP-connector plan is replaced by Plan 04's ERP import.

## 7. Left to the builder

Table and API design, parser libraries, mapping-profile file format, link-matching rules and thresholds, prompt wording, worker limits, how Plans 04–05 split into tasks, and screen layout within parent §6-UX.
