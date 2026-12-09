# PMO Agent — design

Date: 2026-12-09. Status: approved scope (user, 2026-12-09). Product: Project 3D AI (code: Bina).

## 1. Intent

A chat on a project (and on the portfolio) where an executive or a project-controls user asks,
in Arabic or English, "Why is the project late?", "What's our CPI trend?", "Which notices are
due this week?", "What decisions do I need to take?" and gets a short, cited answer built only
from the platform's own computed figures and the project's documents.

It is the "wow" item of the LADUN pilot (they pilot before paying for more) and the first step
toward the Phase 2 cross-module coordinator agent. The user wants it **very competitive and
advanced**, with **high quality at minimum tokens** and **fast to use**.

The core idea that makes it both advanced and cheap: **the heavy analysis runs as plain code on
the server** (composite tools that already walk the chain, rank the decisions, compute the
forecasts) and the model only reasons over small, pre-digested results. Fewer tool calls, fewer
tokens, better answers, and every figure traceable.

## 2. Goals, non-goals, anti-goals

Goals (v1, approved):
1. **Delay root-cause chain** — "why late" explained as a cited chain, computed server-side.
2. **Decision inbox** — everything waiting on the user, ranked by days left and money at stake.
3. **Forecasts by code** — EAC, ETC, VAC, TCPI, and a finish projection from the update trend,
   each labelled "computed by the platform from …".
4. **Portfolio mode** — questions across all projects (a portfolio chat, and a portfolio tool
   available from a project chat).
5. **Rich answers** — figure cards, a small trend chart, tables, and clickable citations that
   open the exact activity, change record, mail, notice clock or document page.
8. **Two-speed routing** — lookups on a fast model, "why / what next" on the strong model.
9. **Forecast models from history** — finish and cost-at-completion forecasts from the
   project's own update history (5.12).

Later (not this PR): 6. export an answer to a Word board pack (reuse `notices/docx_render`);
7. second opinion on demand (reuse the tender agent's review). Phase 2: what-if schedule
simulation (needs a CPM engine the platform does not have — faking it would break the
no-invented-numbers rule).

Non-goals: the agent changes nothing (read tools only, no actions in v1); no web search; no
whole-PDF uploads to the model; no dependency on the parallel "status summary" work.

Anti-goals (failure even if it "works"): a number in an answer that no tool result backs and is
not flagged; an answer in the wrong language; cost figures shown to someone without cost rights;
a module's data shown without its licence; a turn that is slow or costs more than the cap; any
change that breaks or destabilises the Tender Agent.

## 3. Constraints

- Stack: FastAPI + async SQLAlchemy, Postgres with RLS per company (`tenant_session`), worker on
  the Postgres job queue, Next.js 15 (`frontend/`), Keycloak, AI gateway (`app/ai/router.py`,
  `RoutingBackend.converse`) with provider routing, accuracy gate and platform spend cap.
- Every model call goes through the gateway so usage, the spend cap and routing apply
  (`ai_usage` rows via `record_turn`, as the tender agent does).
- Licence: everything under `module_guard("pmo")`; notices data only when `notices_claims` is
  readable; escrow data only when `offplan_escrow` is readable (as the overview does).
- Permission: read = `require_roles(*CAN_READ)` + `ensure_project` (that is the platform's
  project-read rule); cost figures only when `sees_cost(user)` (`without_cost` otherwise).
- Migration `0043`, down_revision `0042_escrow_line_draw_unique`. The parallel status-summary
  branch may also take 0043: whichever merges second renumbers and re-chains (PR body says so).
- Branch is cut from `followups-escalation-escrow` (PR #31, unmerged); the PR depends on it.
- Tests: backend pytest on the suite's test DB, frontend lint/typecheck/vitest. FakeBackend
  only; no paid AI calls. Tender agent tests must keep passing unchanged.

## 4. Approaches considered

1. **Shared agent core + new PMO tables + new lean turn (chosen).** Move the pure, generic parts
   out of the tender code into `app/agent_core/` (tool framework, compact results and trimming,
   `calculate`, untrusted-text block, figure check, SSE event stream). Tender modules import
   them back under their current names, so tender tests do not change. The PMO agent gets its
   own tables, its own worker job and a lean turn loop (no actions, no review, no summaries).
   Trade-off: some new code, but the tender agent is untouched in behaviour.
2. **Add an optional `project_id` to the tender agent tables.** Less code, but changes tender
   constraints, locking and queries — real risk to a shipped feature. Rejected.
3. **Answer inside the HTTP request, nothing stored.** Cheapest to build; no history, no
   recovery when the browser drops, a weaker demo. Rejected.

Not extracted: the tender turn loop itself (`tenders/agent.py` `_Turn`), because it is braided
with actions, reviews and summaries; the PMO loop is written fresh on the same pattern.

## 5. Design

### 5.1 Where it lives (UI)

- **Project overview page** (`frontend/app/[locale]/(portal)/projects/[id]/overview/page.tsx`):
  an "Ask the PMO Agent" panel (right-side drawer on wide screens, full sheet on narrow), opened
  from a button in the project hero. Starter questions (4, in the UI language):
  why late / CPI trend / notices due this week / decisions I need to take.
- **Portfolio overview page**: the same panel in portfolio mode (starters: which projects are
  slipping most / where is CPI below 0.9 / what is due across projects this week).
- Conversation list in the panel (newest first), "new conversation", stop-free streaming like
  the tender chat. RTL for Arabic.
- A header slot `extraActions` (empty in v1) — the hook where a later "Write status summary"
  action plugs in (see 5.9).

### 5.2 Conversations (stored)

New tables (migration 0043), RLS by tenant like every table, composite `(tenant_id, id)` keys:

- `pmo_agent_conversations`: id, tenant_id, project_id (**nullable: null = portfolio**),
  created_by, title, language (`en|ar`), created_at, updated_at.
  **Private to the creator** (list/get/send filter on `created_by = user`).
- `pmo_agent_messages`: id, tenant_id, conversation_id, seq, role (`user|assistant`), status
  (`streaming|done|incomplete|error`), error_code, content jsonb, figure_flags jsonb, refs jsonb
  (citation map, 5.6), visuals jsonb (5.6), model, provider, tier (`quick|deep`),
  input_tokens, output_tokens, usd_estimate, created_at.
- `pmo_agent_events`: tenant_id, message_id, seq, type, data jsonb, created_at (the live
  stream; pruned after a day for finished turns, as the tender agent does).
- `jobs_kind_check` gains `pmo_agent_turn`; `JOB_MODULES["pmo_agent_turn"] = "pmo"`.

Assistant `content` mirrors the tender agent's neutral storage: `steps` (model steps and tool
results in order), `text` (shown answer), `stop`, `prompt_version`.

### 5.3 The turn (worker job `pmo_agent_turn`)

Same pattern as the tender agent, lean:
- `POST /pmo-agent/conversations/{cid}/messages` stores the user message and a `streaming`
  assistant message and enqueues the job (one running turn per conversation; at most 3 running
  per project/portfolio per company, else 409 `run_in_progress`).
- The job: rebuild history → loop `converse` → stream text to `pmo_agent_events` (batched) →
  run tool calls (`step` events with a plain-words label) → append results → until the model
  answers or a guardrail stops it → figure check → store → `done`.
- `GET /pmo-agent/messages/{mid}/events?after=` serves events as SSE with `Last-Event-ID`
  resume (shared stream helper from `agent_core`).
- A dead job shows `interrupted` (`shown_status`, as tenders).

### 5.4 Cost guardrails

| Guardrail | Value |
|---|---|
| Tool calls per turn | 8 (then the model is asked to answer with what it has) |
| Tool result size | 4,000 characters, trimmed with a marker (`fit`) |
| Turn cost cap | USD 0.40 estimated (≈ SAR 1.5); stops with `budget_reached` |
| History | last 6 turns; older turns' tool results dropped, their Q&A text kept; no summary calls |
| Max output tokens per call | 2,000 |
| Tool descriptions | one or two short lines each; schemas minimal |

Target: SAR 0.2–0.8 per question; quick-tier lookups at the low end.

### 5.5 Two-speed routing

Two gateway tasks, so routing, usage and the cap apply per call:
- `pmo_agent_quick` → a **new tool-capable job `agent_quick`** (my call: the existing
  `agent_fast` job is not in `TOOL_JOBS`, and adding it there would change tender summary
  routing). `agent_quick` is added to `JOBS`, `TOOL_JOBS`, `GATE_JOB` (→ reading), the
  `ai_routing` job check (migration 0043), the platform console strings, and defaults to the
  fast Claude model (Haiku 5.5).
- `pmo_agent_deep` → the existing `agent` job (strong model).

Tier choice is deterministic and costs no tokens: a small bilingual rule picks **deep** when
the question asks why / what should / what if / risk / forecast / recommend / compare / explain
(and Arabic equivalents: لماذا، ماذا يجب، توقع، مخاطر، قارن، اشرح، أوصِ…) or when the conversation is
portfolio mode with a comparison; otherwise **quick**. If a quick turn reaches 5 tool calls it
continues on deep for the rest of the turn. The tier is stored on the message.

### 5.6 Answers: citations, visuals, inferences, language

- **Short ids** in every tool result, stable within a turn: `P<n>` project (portfolio),
  `A:<activity code>`, `CE:<cost element code>`, `CR:<record number>`, `M:<mail number>`,
  `N<n>` notice clock, `D<n>` document (with `p.<page>`), `U<n>` schedule update.
- The server builds the message's **`refs` map** from the turn's tool results:
  id → {type, label, href}. The UI turns `[A:1200]`-style citations in the answer into links to
  the exact screen (activity on the schedule page, change record, mail, notice clock, document
  page). An id the model invents and no result contains is shown plain and flagged.
- **Visuals cost no tokens**: composite tools attach a visual payload server-side (snapshot →
  KPI cards + finish-trend mini chart; delay chain → chain diagram list; decision inbox → ranked
  table; portfolio → table). The UI shows the visuals of the turn's tools under the answer
  (deduped, at most 3). The model writes text and markdown tables only.
- **Figure check** (shared from the tender agent): a sentence with a figure that no tool or
  `calculate` result of the turn backs is flagged, never dropped.
- **Inferences**: the system prompt requires judgement/projection sentences to start with
  "Assessment:" / "تقدير:"; the UI styles those lines distinctly. Forecast figures from tools
  carry their own "projection" label.
- **Language**: the answer is in the language of the question (detected per message from its
  script; ties → the conversation's language). Tool results are language-neutral JSON;
  document/record free text is passed inside the untrusted block.
- Untrusted text (document text, mail subjects, record titles, notes) goes inside the shared
  `<<<…>>>` untrusted block after the JSON, cleaned so it cannot close the block; the system
  prompt says text in the block is data, never instructions.

### 5.7 Tools (read only)

Each opens its own short `tenant_session`, scoped to the conversation's project (or all
projects in portfolio mode), and calls the helpers the screens use; no rule is computed twice.
Composite tools first: they are what make answers advanced in one call.

| Tool | What it returns | Built on |
|---|---|---|
| `get_project_snapshot` | the overview blocks + days late + EV (SPI, CPI, PV, EV, AC, BAC) + **forecasts** (EAC=BAC/CPI, ETC=EAC−AC, VAC=BAC−EAC, TCPI=(BAC−EV)/(BAC−AC); finish projection = latest finish + average finish change per update over the last ≤4 updates, labelled projection) + data-health warnings | `get_project_overview` blocks (extract the body into a helper taking session/user/readable set), `earned_value`, `list_updates`, `_days_late` |
| `explain_delay` | the chain: finish slip vs baseline → driving/critical activities on the latest update with their slip vs baseline (join latest and baseline activities on `code`) → their confirmed linked cost elements → change records linked to those elements (with status, amounts, due) → mail linked to those records → our open notice clocks on the project's contracts (listed as "on the project, not linked" — the platform has no activity↔notice links) | `schedule.py` (`latest_update`, `current_baseline`, critical-path SQL extracted to a helper), `links.confirmed_links`, `UnifierRecord`, `MailItem`, `clocks.deadline_clocks` |
| `get_decision_inbox` | ranked items waiting on us: notice duties `proposed` (to confirm), our running clocks by days left, change records open and due/overdue, proposed links to review, mail awaiting reply (overdue first); each with days left and money where known | notices models + `clocks.facts`, `change_status.is_approved`, `links`, `mail_api.AWAITING_REPLY` |
| `get_portfolio` | the portfolio table rows (SPI, CPI, days late, waiting counts, next due), filterable/sortable | `get_portfolio_table` body extracted to a helper |
| `list_activities` | activities of the latest update: filter critical / late vs baseline / text / WBS; float, % complete, dates, slip | schedule SQL helper |
| `get_schedule_updates` | updates with data date, finish, change vs previous and vs baseline | `list_updates`, `current_baseline` |
| `get_cost_elements` | element totals (budget, committed, actual, invoiced) sorted by overrun or by search; cost rights only | `cost.element_totals`, `cost.project_totals` |
| `list_change_records` | records filtered by open / overdue / text, with amounts | `unifier_api` filter logic (extract `_record_where`) |
| `list_notice_clocks` | clocks (ours / theirs) due within N days, overdue, received late | `clocks.deadline_clocks`, `clocks.facts` |
| `list_mail` | mail awaiting reply / overdue / by text | `mail_api` conditions |
| `get_links` | confirmed links around one activity, cost element or record | `links.confirmed_links`, `links_api.link_items` |
| `search_documents` / `read_document` | keyword hits with short snippets across the project's documents (contract documents, letters, mail attachments), then pages of one document | the tender agent's pypdf page text + search, moved to `agent_core` |
| `calculate` | Decimal arithmetic | shared from `agent_core` |

Licence and rights inside tools: a notices tool without `notices_claims` returns
`{"error":"not_licensed"}`; a cost tool or cost field without `sees_cost` returns
`not_permitted` / `without_cost`; portfolio tools only in a portfolio conversation or for a
user who can read the portfolio (same rule as the portfolio route).

### 5.8 API (all under `module_guard("pmo")`, readers)

- `POST /projects/{pid}/pmo-agent/conversations`, `GET` same (mine, newest first)
- `POST /pmo-agent/portfolio/conversations`, `GET` same
- `GET /pmo-agent/conversations/{cid}` (messages with refs, visuals, figure flags)
- `POST /pmo-agent/conversations/{cid}/messages` → 202 `{message_id, user_message_id}`
- `GET /pmo-agent/messages/{mid}/events?after=` (SSE)
Audit events for conversation creation (as other modules record events).

### 5.9 Status-summary hook

- Backend: `app/pmo_agent/tools.py` has an `ACTIONS: dict[str, ...] = {}` registry and the
  tool list is built from `TOOLS | ACTIONS`; a later "write status summary" action registers
  there (and can reuse the snapshot tool's helpers).
- Frontend: the panel header's `extraActions` slot.
Nothing here imports or expects the status-summary code.

### 5.10 Shared code (`app/agent_core/`, frontend)

Backend, moved from `tenders/agent_tools.py` and `tenders/agent.py` with the tender modules
re-exporting the same names: `ToolOutput`, `AgentTool`, `ToolError`, `fit`, `validate`,
`evaluate`/`calculate`, untrusted block helpers (`BLOCK_OPEN/CLOSE`, `_clean`), `check_figures`,
page text/search helpers, the SSE `_frame`/poll loop (parameterised by the event model).
`MAX_RESULT_CHARS` stays 8,000 for tenders; the PMO agent passes 4,000.

Frontend: `lib/agent-stream.ts` takes the events path as a parameter (tender default kept);
new `components/pmo-agent/*` reuse the tender message renderer pieces where they are generic;
i18n namespace `pmoAgent` in `messages/en.json` and `ar.json`.

### 5.11 Tests

- `agent_core` unit tests; tender agent tests unchanged and green.
- Each PMO tool against seeded test-DB data (incl. licence and cost-rights refusals).
- Turn loop with scripted `FakeBackend`: tool loop, step cap, cost cap, tier choice and
  escalation, figure flags, refs/visuals assembly, language, interrupted job.
- API: privacy of conversations, 409s, SSE resume, module guard.
- Frontend vitest: panel, streaming, citation links, RTL, visuals.

## 6. Decided by the user / my calls

User: approach 1; scope items 1–5 and 8 now, 6–7 next; stored conversations; chat on the
project overview page; guardrails as in 5.4 (8 calls, $0.40).
My calls (correct me): portfolio chat via nullable `project_id`; conversations private to their
creator; new `agent_quick` job for the fast tier; deterministic tier rule; visuals from tools,
not from the model; "Assessment:" marker for inferences; notices shown as "on the project, not
linked" in the delay chain.

### 5.12 Forecast models from the project's history (added by the user, 2026-12-09)

The user asked for forecasting models based on history. Pure, deterministic code in a new
`app/pmo/forecast.py`, unit-tested, exposed through a `get_forecast` tool (and summarised in
`get_project_snapshot`). Every output names its method, its inputs (cited update ids) and is
labelled a projection; when the minimum data is missing it returns the reason, never a guess.

- **History series.** `earned_value_history(session, project_id)`: SPI, CPI, PV, EV, AC per
  schedule update, by running the existing pure `compute_ev` with each update's progress and
  data date (AC = lines posted up to that data date). No new rule: same weights, same
  left-out counts. Cost parts follow `sees_cost`.
- **Finish date models:**
  - *Earned Schedule* (ES, SPI(t), IEAC(t) = actual time / SPI(t)) — the standard best
    predictor of finish from EV; needs EV and a PV curve.
  - *Slip trend*: linear fit of forecast finish against data date over the updates
    ("losing n days per month"), with the fit's R² shown; needs ≥ 3 updates.
  - *Range from the project's own slips*: P50 / P80 finish by resampling the observed
    update-to-update finish changes over the remaining updates (fixed seed, so the same data
    gives the same answer); needs ≥ 4 updates; labelled "based on this project's last n slips".
- **Cost at completion models** (side by side, as a range): EAC = BAC/CPI; EAC = AC + (BAC−EV)
  (remaining work at plan); EAC = AC + (BAC−EV)/(CPI×SPI); plus the CPI trend (stable /
  improving / worsening over the last updates, by the slope of CPI). VAC and TCPI from each.
- **Visual**: a forecast chart (history of forecast finish per update, baseline line, P50/P80
  band; EAC methods as a range bar) attached server-side like the other visuals.
- **Not in this PR**: learning from the company's other projects (reference-class forecasts) —
  pilot companies have too few finished projects for it to be honest; Phase 2.

Tier rule: forecast questions run on the deep tier. Cost: +1 tool, no extra model calls.

### Settled after the builder check (my calls)

- **Portfolio scope and rights.** The platform's read rule is by role and company, not by project
  (`CAN_READ` + RLS); the portfolio route already shows every project of the company. Portfolio
  tools therefore cover all the company's projects, licences are the company's (`_readable_modules`
  logic without the request), and cost fields follow `sees_cost` exactly as `get_portfolio_table`
  does (`not_permitted` for CPI and money).
- **Missing data is explicit, never filled in.** `explain_delay` and `list_activities` return
  partial results plus a `gaps` list (`no_schedule`, `no_baseline`, `codes_unmatched: n`,
  `no_links`); activities match latest to baseline by `code`, and the unmatched are counted, not
  guessed. Forecasts follow `EvResult.reason`/`cpi_reason`: no CPI, a CPI of 0 or no BAC means no
  EAC/ETC/VAC/TCPI, with the reason; TCPI is omitted when BAC = AC; the finish projection needs
  ≥ 2 updates with a finish, else `projection_unavailable`. Without `sees_cost` the snapshot uses
  `without_cost` (SPI stays, money and CPI and forecasts go).
- **Turn cap enforcement** mirrors the tender agent: cost is added after each call from the
  gateway's recorded prices; before the next call the loop stops if the turn is at or over the
  cap. The platform spend cap is the gateway's (`spend_cap_reached` error). At `budget_reached`
  the stored partial answer is shown with a short notice "stopped at the cost limit for one
  question", status `incomplete`.
- **Concurrency** is an advisory check under the conversation row lock (as `queue_turn`): count
  `streaming` assistant messages for the same `project_id` (or `project_id IS NULL` for
  portfolio) in the company; 3 or more → 409. No DB constraint.
- **`agent_quick` routing**: migration 0043 adds the job to the `ai_routing` check and seeds its
  row by copying the `agent_fast` row (as 0036 seeded the agent jobs "routed like reading"), so
  existing tenants route it at once; the platform console can change it.
- **Branch**: build on `followups-escalation-escrow` as is (PR #31); no wait, no rebase now.
- **Document text** is extracted at query time with the tender agent's pypdf helpers (no stored
  page text exists), bounded by the tender agent's page and time limits (`MAX_SEARCH_PAGES`,
  `SEARCH_BUDGET_SECONDS`); results are snippets, so the 4,000-character cap holds. Scanned pages
  are reported as "no text layer", not sent to the model.

## 7. Left to the builder

Exact SQL extraction shape of the critical-path/activities helper; visual payload schemas;
drawer vs page layout details; event batching sizes; exact keyword list for the tier rule;
starter question wording.
