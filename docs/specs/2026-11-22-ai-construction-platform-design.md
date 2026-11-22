# AI Construction Platform — Design Document

Date: 2026-11-22 · Status: APPROVED by owner 2026-11-22 · Target: main contractors in Saudi Arabia, the UAE and Egypt on Oracle Fusion or SAP, hosted on Huawei Cloud

## 1. Intent and why

Build an AI platform for GCC construction contractors that analyses tenders, contracts and project correspondence, catches commercial risk (missed notices, scope gaps, underpriced bids), and connects to the ERP the contractor already runs.

Why this position (from market research, Nov 2026):
- Procore, Autodesk and Oracle offer AI only on data inside their own platforms. CMiC NEXUS offers AI only on its own ERP. SAP's agents work only on SAP.
- Nobody clearly owns "AI layer across the contractor's existing ERP (SAP / Oracle / Dynamics / Odoo)" in the GCC.
- Tender and contract AI is proven abroad (Aitenders, Document Crunch, Nomic) but not built for FIDIC Gulf editions, Arabic documents, or local practice.
- Gulf contech startups (BRKZ, WakeCap, Opteam, TruBuild, 1001 AI) are small or in other niches.

## 2. Goals, non-goals, anti-goals

**Goals (first 12 months)**
- Phase 1 MVP live with 3–5 pilot contractors within 6 months.
- One ERP connected read-only in the MVP; 2–3 ERPs by month 12.
- At least one documented case of a recovered claim or avoided loss.
- At least 2 pilots willing to pay by month 6 (gate for Phase 2).

**Non-goals (now)**
- Hardware, robotics, IoT, LiDAR, drones, live CCTV.
- Generative design, digital twin / facility management.
- Replacing the ERP or the project management system.

**Anti-goals (failure even if it "works")**
- AI output without source citations: users can't verify it, so they won't trust it.
- Any write into a customer ERP without human approval and an audit trail.
- Customer data leaving the agreed region or being used to train models.
- Building all 23 functions at once.

## 3. Constraints

- Market: GCC (UAE and/or Saudi Arabia). Arabic + English documents, right-to-left UI.
- Data protection: UAE PDPL, Saudi PDPL, Saudi NCA cybersecurity controls; data hosted in-region.
- Contracts: FIDIC 1999 / 2017 and Gulf-amended versions are the main forms.
- Schedules: mostly Primavera P6.
- Accuracy is the product: a missed notice clause costs the customer money.

## 4. Approaches considered

| Approach | Trade-off | Decision |
|---|---|---|
| A. Plug-in on Procore / Autodesk / SAP BTP | Fastest, but locked to one platform's data and rules; easily copied | Rejected as core; later as sales channel |
| **B. Standalone AI layer with ERP connectors** | Full control, best AI quality, fits ERP goal; integration work per ERP | **Chosen by owner** |
| C. Fully on-premise with open-source models | Data sovereignty; weaker models, high cost, slow sales | Rejected; B is designed so a private single-tenant deployment is possible later |

## 5. Scope and priorities (owner-reviewed roadmap)

**Phase 0 — Foundation (months 0–2)**
F1 document intake (PDF, scans, Arabic/English OCR, drawings as images, email) · F2 data model, permissions, audit, citations · F3 ERP connector #1 read-only (Oracle Fusion) · F4 Primavera P6 / MS Project connector · F5 approval workflow.
ERP connector #2 (SAP S/4HANA, read-only) is built during Phase 1 and ready by month 6.

**Phase 1 — MVP (months 2–6), P1**
1. Tender package analysis + Go/No-Go summary
2. Contract & spec risk analysis (FIDIC Gulf editions, LDs, retention, liability)
3. Notice-window & claims detection (e.g. FIDIC 20.2, 28 days) with deadline tracking
4. Subcontractor / supplier quote levelling

**Phase 2 — ERP data (months 6–12), P2**
5 variation cost impact · 6 bid rate benchmarking from actuals · 7 long-lead / supply risk from POs · 8 daily logs from voice/photo · 9 ERP write-back with approval · 10 ERP connectors #2–3 · 11 RFI/submittal drafting · 12 schedule delay forecasting.

**Phase 3 (12–24 months), P3:** 2D and BIM quantity takeoff, as-built / O&M handover.
**Phase 4 (24+), partner/integrate:** clash, photo progress, CCTV safety, LiDAR, equipment telematics.
**Not now:** generative design, digital twin, robotics.

Continuity principle: a risk found at tender stage becomes a tracked obligation after award, watched by the notice/claims engine.

## 6. Architecture (decided: option B)

```
Web app (Arabic RTL + English) · mobile later
API & auth · SSO (Microsoft Entra) · roles/permissions · audit log
AI services | Workflow engine | Integration hub
Document intake (PDF, scans, OCR, drawings, email)
Data: PostgreSQL · vector search · object storage
  ↕ SAP S/4HANA · Oracle Fusion · Dynamics 365 · Odoo · Primavera P6
```

Builder's call unless noted ("proposed" = Claude's recommendation, not yet owner-confirmed):

- **AI models (proposed):** Claude Opus 5.5 for tender/contract/claims reasoning; Claude Haiku 5.5 for high-volume triage of emails and logs. Use citations, structured outputs, Batch API for overnight tender jobs, prompt caching for large contracts. MVP uses code-controlled workflows, not free-running agents.
- **Workflow engine (proposed):** Temporal — long document jobs, durable notice-deadline timers, approval steps.
- **Integration hub (proposed):** one canonical data model (project, cost code, budget, commitment, actual, vendor, PO, contract, schedule activity). Connectors: SAP OData/BTP, Oracle Fusion REST, Dynamics 365 OData/Dataverse, Odoo JSON-RPC, P6 API or XER import. Read-only first; write-back only through the approval queue. Later: expose platform as an MCP server.
- **Document intake (proposed):** PDF parsing; Arabic/English OCR (Azure Document Intelligence or Claude vision); drawings as page images; email via Microsoft Graph.
- **Data (proposed):** PostgreSQL with row-level tenant isolation; pgvector or OpenSearch for hybrid Arabic/English search; object storage.
- **App (proposed):** Python + FastAPI backend; Next.js/React frontend with RTL; React Native mobile in Phase 2.
- **Cloud (owner decision): Huawei Cloud**, region ME-Riyadh for Saudi Arabia, Cairo for Egypt, and for the UAE either a Huawei Cloud Abu Dhabi region (Huawei marketing says it launched in 2021; current public availability to be confirmed with Huawei) or du's "National Hypercloud – Huawei Edition" (UAE-hosted, announced May 2026). Claude is not offered on Huawei Cloud, so the app calls the Anthropic API directly — inference runs outside Saudi Arabia and must be disclosed in pilot agreements.
- **Cloud-neutral by rule (proposed):** only services that also run on-premise — Kubernetes (Huawei CCE), PostgreSQL (Huawei RDS for PostgreSQL), S3-compatible object storage (Huawei OBS), OpenSearch (Huawei CSS), self-hosted Temporal, Keycloak for identity (federates with customers' Microsoft Entra / AD). No Huawei-only APIs in the core.
- **Model gateway (required):** all AI calls go through one internal gateway, never directly from features. Claude is the first and default backend. Other backends (open models on Huawei ModelArts MaaS in Riyadh, e.g. DeepSeek or Qwen, or models self-hosted on customer GPUs) can be added per edition and are only enabled after passing the same gold test set.
- **Quality (required):** gold test set of 20–30 real tenders/contracts with expert-verified answers; every AI change measured against it.

## 6-UX. User experience (proposed; sample mockup reviewed 2026-11-22)

- **Layout (owner direction: enterprise construction-app pattern like Procore):** dark top bar with company › project switcher and a "Tools" menu (Tenders, Contracts, Notices and claims, Quote levelling, ERP); each tool is a filterable log/list with Export and Create; selecting a row opens a detail panel with tabs (General, Evidence, ERP cost, History). Patterns only — own brand, colours and name; no copying of Procore's visual identity. 
- **Visual identity (owner direction, supersedes the Dar palette below for colours): construction "site safety" identity** based on the black/safety-yellow hazard stripe over concrete grey.
  - Colours: near-black `#14181b` (top bar, sidebar), safety yellow `#f5b301` (brand, primary buttons with black text, active menu marker), concrete grey `#e9e8e4` (page), white surfaces, steel blue `#1d4e89` (links), status red `#c62f2f` (≤7 days / overdue), orange `#e07b24` (8–14 days), green `#2f8f5b` (sent / done). Full dark theme.
  - Hazard stripe used sparingly as a signature: 6px band under the top bar, edge of urgent cards only (deadline ≤7 days), login and loading screens, empty states. Never as page background.
  - Rules: yellow never as text on light backgrounds; one primary (yellow) button per view; urgency always also shown in words and icons.
  - Layout, fonts (IBM Plex Sans Arabic / Readex Pro) and Tailwind setup still follow the Dar CRM so both products share components.
- **Original reference — the owner's existing Dar CRM** (https://claude.ai/artifact/7twmuXUJ5ZPBtVSUT5j6KL) so both products feel like one family: Tailwind v4; fonts IBM Plex Sans Arabic (body) and Readex Pro (headings); navy sidebar `#0f2430` (dark `#071419`); page `#eef2f2`; surfaces `#fff` / `#f6f9f9`; lines `#dce5e5`; muted text `#5e7480`; accent lapis `#2b59e8`; alerts coral `#e5553d`; full dark theme (`#0a1a22` page). Consider extracting the shared tokens into one design package used by both products.
- **Arabic first-class:** one-click Arabic/English switch; full right-to-left mirroring; Arabic font such as IBM Plex Sans Arabic or Noto Kufi Arabic.
- **Deadlines first:** the home screen leads with the notices due, counted down in days, showing both Gregorian and Hijri dates, coloured by urgency.
- **Money from the ERP next to every risk:** exposure figures come from Oracle Fusion / SAP and show when they were last synced.
- **Every AI finding shows its source:** document, item and page, one click to open the source.
- **People decide:** AI suggests, the user confirms ("Draft notice letter", "Not a claim"). Dismissals are logged and feed the quality test set.
- **Tender view:** Go/No-Go score with the top risks in plain language.
- **Design system (proposed):** React + Tailwind + shadcn/ui components (RTL-capable), light and dark mode, accessible contrast.
- Working product name in mockups: "Bina AI" (placeholder).

## 6a. Deployment editions (owner decision: Claude first, then SaaS and on-premise)

| Edition | Where | AI models | When |
|---|---|---|---|
| 1. SaaS (multi-tenant) | Huawei Cloud ME-Riyadh | Claude via Anthropic API | MVP (months 0–6) |
| 2. Dedicated cloud (single-tenant) | Separate Huawei Cloud environment per client | Claude, or in-region open model | After MVP, on demand |
| 3. On-premise | Customer data centre / Huawei Cloud Stack, on Kubernetes | Self-hosted open model on customer GPUs (no internet) | Phase 2–3, for government / giga-projects |

The same code base and Helm charts serve all three; only configuration differs. The on-premise edition will likely be less accurate than Claude; the gold test set shows by how much, and the client is told before buying.

## 6b. Development, testing and checking with Claude Code (owner requirement)

Claude Code builds the platform and must be able to check its own work at every step:

- **Code location:** move the code repository out of OneDrive (e.g. `D:\dev\ai-construction`). OneDrive sync corrupts `.git` folders and dependency folders. Keep documents in OneDrive.
- **Source control:** Git + GitHub (works with Claude Code via the `gh` CLI). Huawei CodeArts Repo is an alternative if required.
- **Automated tests Claude runs itself:** unit tests (pytest), API tests, frontend tests, browser end-to-end tests (Playwright; Claude can also drive the app in its built-in browser), Arabic RTL screenshot checks.
- **AI accuracy tests:** the gold test set runs as an automated evaluation; any prompt or model change must not lower the score.
- **Continuous integration:** every change runs lint, type checks, tests, the evaluation and a security scan before merging.
- **Claude Code hooks:** automatically run formatter, linter and quick tests after each edit, so mistakes are caught immediately.
- **Working method:** test-first development, a written plan per feature, independent code review by a second agent before merge, and verification before anything is reported done.
- **Cloud access:** Huawei KooCLI for infrastructure; community Huawei Cloud MCP servers only after review and read-only on production. Infrastructure changes go through code (Terraform with the Huawei provider), never manual clicks.
- **Local environment:** Docker Compose running PostgreSQL, OpenSearch, Temporal and Keycloak so the full platform runs and is tested on a developer machine.
- **ERP testing:** recorded ERP responses and mock servers for each connector, plus a sandbox from the first pilot.

## 7. What is needed to start

**People:** 2 backend/AI engineers, 1 frontend engineer, 1 integration engineer (ERP), 1 part-time contracts/QS expert (test set + review). Owner as product lead and sales to pilots.

**Pilots and data:** 3–5 contractors who sign a pilot/NDA agreement and provide: 20–30 past tenders and contracts (with known outcomes: claims, disputes, missed notices), sample correspondence/daily logs, sandbox or read-only ERP access, P6 exports.

**Accounts and services:** Huawei Cloud account (ME-Riyadh); Anthropic API account (Claude); GitHub organisation with CI; Claude Code for the team; domain and email; Terraform; Docker Desktop on developer machines.

**Legal and compliance:** company entity and pilot agreement template; data processing agreement (PDPL); privacy policy; security baseline to work toward NCA ECC / ISO 27001.

**Budget items (to estimate):** team salaries (largest), cloud hosting, AI usage per tender/contract, OCR, legal.

## 8. Decisions

**Confirmed by owner**
- **Customer:** main contractors. The platform works from the contractor's side: notices *we must send*, claims *we can make*, notices *we receive* and must answer, tenders *we bid*, subcontractor quotes *we compare*.
- **Markets:** Saudi Arabia first (Huawei Cloud ME-Riyadh), then the UAE and Egypt (Huawei Cloud Cairo region, live since May 2024). Each country's customer data is stored in its own country.
- **ERPs:** Oracle Fusion Cloud ERP (connector #1) and SAP (connector #2).
- **Cloud:** Huawei Cloud; editions SaaS → dedicated → on-premise.

**Saudi-specific requirements this adds**
- Contract forms: support both **FIDIC** (1999/2017, private and giga-projects) and the **Saudi government public-works contract** under the Government Tenders and Procurement Law (public projects), with notice and claim rules for each.
- Saudi Civil Transactions Law (2023) as background law in risk analysis.
- **Hijri and Gregorian dates:** deadlines computed and shown in both; contract dates may be in either.
- Arabic-governed contracts are the primary language, English secondary.
- Compliance: Saudi PDPL and NCA Essential Cybersecurity Controls.

**Oracle Fusion connector (Phase 0, read-only)**
- Oracle Fusion Cloud REST APIs with OAuth: Project Management (projects, tasks, budgets, commitments, costs), Procurement (suppliers, purchase orders, contracts), Financials (invoices, payments).
- Bulk/historical data via Oracle BI Cloud Connector (BICC) extracts, for Phase 2 rate benchmarking.
- Note: Oracle Fusion includes its own AI agents (Oracle AI Agent Studio). Our position is construction-specific contract/tender/claims intelligence across documents + ERP, which Oracle's generic agents don't cover. Many Saudi giga-projects also use Oracle Aconex and Primavera P6 — likely the correspondence and schedule sources.

**SAP connector (Phase 1, read-only)**
- **SAP S/4HANA (cloud and on-premise):** OData APIs — Enterprise Projects / Project System (projects, WBS, budgets), purchase orders, purchase contracts, suppliers (Business Partner), supplier invoices, actual costs from the Universal Journal via CDS views. On-premise systems reached through SAP Cloud Connector / BTP or the customer's SAP Gateway.
- **SAP ECC 6.0** (still common at older contractors): RFC/BAPI access to the PS, MM and FI modules — built only when a paying customer needs it.
- Maps into the same canonical data model as Oracle Fusion, so AI features need no changes per ERP.
- Note: SAP has its own assistant (Joule); same positioning as for Oracle.

**UAE-specific requirements**
- Hosting: Huawei Cloud Abu Dhabi region or du National Hypercloud – Huawei Edition (confirm which is available and supports CCE/RDS/OBS before committing). Fallback: UAE customers hosted in Riyadh if they accept it in writing.
- Contract forms: **FIDIC** (dominant, often heavily amended) and Abu Dhabi / Dubai government standard conditions (FIDIC-based); **UAE Civil Transactions Law** as background law, including decennial liability and the uncertain enforceability of time bars — the claims engine flags notice clauses but says when local law may soften them.
- Data protection: federal **PDPL (Federal Decree-Law 45 of 2021)** — its executive regulations had still not been issued as of mid-2026; a new Federal Authority for AI and Data (June 2026) is expected to finalise them. Free zones have their own laws: **DIFC Data Protection Law** and **ADGM Data Protection Regulations**. Cross-border transfer is allowed to adequate jurisdictions or with safeguards; government entities and giga-project owners may require UAE hosting regardless.
- ERPs: SAP and Oracle common; **Microsoft Dynamics 365** also widespread — candidate for connector #3 in Phase 2.
- Correspondence: Oracle Aconex very common on large UAE projects, which raises the priority of the Aconex connector.
- Competitors present: Procore (UAE site, AI agents), Opteam (UAE startup).

**Egypt-specific requirements**
- Contract forms: **FIDIC** (very common, including donor-funded projects using the MDB edition) and public works under the **Public Contracts Law No. 182 of 2018**; Egyptian Civil Code as background law.
- **Currency and price escalation:** EGP devaluation makes price-adjustment and escalation clauses a major claims source — the contract risk and claims engine must flag them explicitly.
- Data protection: **Personal Data Protection Law No. 151 of 2020**; its Executive Regulations (issued Nov 2025, one-year compliance window) require a **licence from the Personal Data Protection Centre before transferring personal data outside Egypt**. Contracts and correspondence contain personal data (names, signatures, contact details). So Egyptian SaaS customers need either (a) a PDPC cross-border transfer licence covering Claude inference, or (b) the dedicated/on-premise edition with an in-country model. Legal advice required before the first Egyptian pilot.
- Local competitor: Kuadra (AI tender procurement, Egypt).

**Still open (confirm with first pilots; plan proceeds on these assumptions)**
1. Where correspondence lives. *Assumption:* Outlook/Exchange email intake + manual upload in the MVP; Oracle Aconex connector added early in Phase 2 if pilots use it.
2. Residency. *Assumption:* pilots accept data stored in Riyadh with Claude inference outside KSA, disclosed in the pilot agreement. If a pilot refuses, it waits for the dedicated/on-premise edition.
3. Standalone app vs plug-in. *Assumption:* standalone app only for now.

## 8a. Claude's calls after the builder check (owner to review)

- **Human always confirms in the MVP.** Notice/claims alerts are assistive flags reviewed by a contracts/QS person, not autonomous actions. Target on the gold set: ≥95% recall on notice-triggering clauses and events before pilots rely on it; the pilot agreement states the tool is decision support.
- **What ERP does in the MVP:** read project master, cost codes, contract values, budgets/commitments and vendor master — used to show money at stake on notice/claims items and vendor history in quote levelling. Hence the canonical data model is built in Phase 0.
- **Use of pilot documents for quality:** pilot agreement asks for consent to use anonymised documents in a shared evaluation set; without consent, that customer's documents are evaluated only for that customer. No model training on customer data either way.
- **Tenancy:** shared multi-tenant with row-level isolation by default, but infrastructure defined as code from Phase 0 so a dedicated environment per large/NCA-regulated client can be stood up on request.
- **Fallback if in-country inference is mandatory and Claude isn't available there:** offer that client a dedicated deployment and evaluate alternatives against the gold set before committing; do not lower the accuracy bar.

## 9. Left to the builder

Internal module boundaries, database schema details, API design, library choices within the stack, CI/CD, test strategy, UI layout details, prompt design and evaluation scripts.
