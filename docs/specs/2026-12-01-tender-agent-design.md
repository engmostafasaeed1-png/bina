# Tender agent: conversational, tool-using, any LLM — Design

Date: 2026-12-01 · Builds on the tender Assistant (PR #18) · Status: owner chose approach A ("our own agent loop") and asked that it "can link with any LLM".

## 1. Intent

The owner wants an AI agent inside tender analysis for a real back-and-forth discussion that can go deep. "Linked" means all three of these:
1. **Linked to the platform's data:** the agent looks things up and starts analyses itself.
2. **Linked across models:** any LLM can serve; a fast model does routine work and a deep model reasons; a second model can give a second opinion.
3. **Linked across tenders:** the agent compares with the company's own past tenders and awards.

Today's Assistant answers each question in one call from a fixed bundle (PDFs, the facts sheet, the last 6 exchanges). It cannot fetch anything it wasn't given.

## 2. Goals

- **Agent conversation** per tender, in Arabic or English:
  - answers stream live; the person sees each tool step ("Opened the levelling table", "Searched past tenders");
  - the conversation is kept and can be resumed;
  - it replaces the Assistant tab's engine, keeping its threads (existing threads are shown as history).
- **Tools** (§5.3): read tools run without asking. Action tools need a confirm click in the chat, show the cost estimate first, and run as normal worker jobs.
- **Any LLM:**
  - the agent runs on any provider in the AI console: Claude (Anthropic SDK), or any OpenAI-compatible endpoint (OpenAI, Azure OpenAI, Gemini's OpenAI-compatible API, DeepSeek, Mistral, local vLLM/Ollama), all of which the `openai` provider kind with a `base_url` already supports;
  - three routable jobs: `agent` (the reasoning model), `agent_fast` (tool-result summarising and titles), `agent_review` (second opinion);
  - the owner can point each at any provider; the console's fallback and spend cap apply.
- **Second opinion:** a button on any agent answer, plus an automatic one for answers that recommend award or rejection. A different provider reviews the answer and the tool results it used, and returns "agrees" or "disagrees" with reasons, shown under the answer. Disagreement is never hidden.
- **Across tenders:** tools search the company's past tenders, awards, bidders and rate history (same company only, under RLS).
- **Numbers rule kept:** every figure the agent states must come from a tool result. The answer's figures are checked against the tool results of that turn, the same way `check_draft` works. Sentences with unbacked figures are flagged "unverified figure" in the UI, not silently dropped, so the conversation stays readable.

## 3. Non-goals

- Automatic decisions such as award, accept or dismiss, or sending anything to bidders. These stay human clicks outside the chat.
- Multi-company or cross-tenant search.
- Voice.
- An agent outside tender analysis (other modules later).

## 4. Approaches

- **A. Our own agent loop in the gateway (chosen by the owner).**
  - A tool-calling loop per provider family (Anthropic tool use; OpenAI-compatible function calling).
  - Tools run in our process under RLS.
  - Streamed to the browser.
- **B. Anthropic Managed Agents.** Rejected: Claude-only, conversations stored by the vendor, and tools still call back to us.
- **C. A third-party agent framework.** Rejected: the no-new-libraries constraint, and a second abstraction over a gateway we already own.

## 5. Design

### 5.1 Gateway: `converse`
- A new `ModelBackend.converse(req: ConverseRequest) -> AsyncIterator[ConverseEvent]`:
  - **request:** system instructions, a message list (user/assistant/tool turns), tool schemas (JSON Schema), `max_steps`, documents (PDF, Claude only; other providers get page text from `pagetext.py`);
  - **events:** `text_delta`, `tool_call(id, name, input)`, `turn_end(stop_reason, usage)`, `error(code)`.
- The **loop lives in the agent service**, not the backend: it calls `converse` for one model turn, runs the tools, appends the results and repeats. That keeps tools provider-neutral and lets usage be recorded per turn.
- **Claude backend:**
  - streaming Messages API with `tools`, adaptive thinking and model `claude-opus-5-5` by default;
  - tool-input validation before running (eager input streaming is off; we validate the whole input);
  - handles `pause_turn` and `refusal`.
- **OpenAI-compatible backend:** `chat/completions` with `tools` and `stream: true`; it assembles streamed `tool_calls` deltas. A provider without function calling fails with `tools_not_supported`, and routing falls back.
- **Fake and scripted backends:** deterministic scripted tool calls (for tests and the demo).
- **Routing and usage:** the existing `RoutingBackend` gains `converse`. Each model turn is one `ai_usage` row. The monthly spend cap is checked before every turn, and a per-conversation cap stops the loop (§5.5).

### 5.2 Data (migration `0036_tender_agent`, RLS)
- **`agent_conversations`:** tender, title, language, created_by, timestamps. The existing `tender_questions` threads stay readable.
- **`agent_messages`:**
  - conversation, `seq`, role (`user`/`assistant`/`tool`);
  - content (jsonb: text, tool calls, tool results trimmed to 8 kB each, citations);
  - figure-check result, model, provider, usage, created_at.
- **`agent_reviews`:** message, reviewer provider/model, verdict (`agrees`/`disagrees`/`unsure`), reasons, created_at.
- **`agent_pending_actions`:** message, tool name, input, cost estimate, status (`proposed`/`confirmed`/`cancelled`/`done`), run id.

### 5.3 Tools (all scoped to the user's company by RLS, and to the tender unless named "past")

**Read tools:**
- `get_levelling(bid_id?)`
- `get_item(item_ref)`: rates per bid, median, benchmark
- `list_findings(kind?, bid_id?, status?)`
- `get_finding(id)`
- `read_document(document_id, pages)`: text, or a PDF page range on Claude
- `search_documents(query)`
- `get_bid(bid_id)`
- `get_scores()`
- `search_past_tenders(query)`
- `get_past_rates(description or code)`: history and market library, labelled
- `get_bidder_history(name)`
- `search_web(query)`: through `research`, cost shown
- `get_market_signals()`

**Action tools** (need a confirm click):
- `run_levelling`
- `run_check`
- `run_risk_check(bid_id)`
- `explain_outliers`
- `draft_clarifications(bid_id)`
- `draft_recommendation`

Action tools are refused on a decided tender, as the API is.

Tool results are compact JSON with stable ids. Bidder or web text inside a result is wrapped as data (the same delimiter rule as the facts sheet), and DATA_GUARD is in the system prompt.

### 5.4 Streaming and running
- `POST /tenders/{id}/agent/conversations/{cid}/messages` returns an SSE stream (`text/event-stream`) of `text`, `step` (tool name and short label), `action_proposed`, `figures_checked`, `done` and `error`.
- The loop runs in the API process for the life of the request, with a 5-minute cap. If the browser disconnects, the turn keeps running to the end and is stored; the UI reloads it.
- Caddy must pass SSE without buffering; the laptop config is updated.
- One running turn per conversation (409). At most 3 running turns per tender, the same as today's cap.

### 5.5 Limits (Claude's calls; owner can change)
- `max_steps` = 12 tool calls per turn.
- Per-turn cost cap of $2, using the estimate from tokens so far; the turn stops with "budget reached" and keeps what it has.
- Tool results are trimmed to 8 kB each.
- History: the full conversation goes to the model until 150k tokens; after that, older turns are summarised by `agent_fast`.

### 5.6 Screens
- The Assistant tab becomes **"Agent"**:
  - a conversation list, a chat with streaming text and collapsible step chips;
  - action cards with the cost and Confirm/Cancel;
  - figure flags; a "Second opinion" button and the review panel;
  - a model badge per answer;
  - Arabic and English, right-to-left aware.
- In the **AI console** (platform owner): routing rows for `agent`, `agent_fast` and `agent_review`; a "supports tools" test button per provider.

### 5.7 Demo
The scripted backend plays a canned multi-step conversation on the demo tender (tool calls, an action card and a second opinion) at zero tokens.

## 5.8 Settled after the builder check (Claude's calls)
1. **Gates.**
   - `agent`, `agent_fast` and `agent_review` are jobs with `GATE_JOB = "reading"`, the same as `analysis`. `agent` and `agent_review` are in `CITED_JOBS`.
   - A provider also needs a passed **tools check**: a new eval job `tools` that runs a small scripted tool-calling task.
   - A provider without it is skipped for the agent jobs (`provider_not_passed`), and Claude is exempt, as today.
   - The agent prompts get their own version constant. They are not part of `FEATURE_PROMPTS_SHA256`.
2. **Fallback.**
   - The fallback provider is used only if the primary fails **before the first event** of a turn.
   - After that, the turn ends with `error`. What streamed so far is stored, marked incomplete, and the person can retry.
   - The agent service writes one `ai_usage` row per model call, including cut-off calls; the backend reports usage on `turn_end` or on `error`.
3. **Provider-neutral storage.**
   - Messages store only text, tool calls (`id`, `name`, `input`), tool results and citations. Thinking blocks are not stored or replayed.
   - The model may change between turns: each turn is rebuilt for its provider from the neutral history.
   - A `pause_turn` is handled inside one backend call and never stored.
4. **Figures and the calculator.**
   - The agent gets a `calculate(expression)` tool: arithmetic only, Decimal, no names. Its results count as backed figures.
   - The check reuses `check_draft`'s number extraction (Arabic-Indic digits, thousands separators, trailing zeros). A figure is backed if it matches any number in the turn's tool results or calculator results, compared after rounding both to the figure's own decimal places. List markers and ids are ignored.
   - Unbacked sentences get a flag; they are not dropped.
5. **Where a turn runs.**
   - A turn runs as a **worker job** (`agent_turn`), with the same lease, heartbeat and reaper as other jobs, so it survives browser disconnects, API restarts and several API replicas.
   - The worker writes stream events to a short-lived `agent_events` table, keyed by message and seq. The SSE endpoint tails it about every 300 ms and closes on `done`/`error`. Events older than a day are pruned.
   - Each tool call opens its own short `tenant_session`; no transaction stays open across model calls.
   - "One running turn per conversation" is enforced by the job row under the conversation lock, as for questions.
6. **Actions.**
   - A turn that proposes an action **ends** with `action_proposed`. Confirm queues the normal job and shows its estimate; action costs are separate from the $2 turn cap and covered by the monthly cap.
   - When that job finishes, the worker appends a tool result (the run's outcome, as a compact summary) and starts a follow-up turn on its own, so the agent comments on the result. Cancel appends "cancelled" and starts no turn.
7. **Documents on non-Claude providers.**
   - Page text comes from `pagetext.py`, at most 10 pages per `read_document` call; there is no OCR.
   - A scanned page returns `"scanned page — needs a Claude provider"`, so the agent can say so.
8. **Injection with actions.**
   - Actions can be proposed in any turn, but the card always shows the full tool input in plain words.
   - If the turn had read bidder or web text, the card adds "Proposed after reading bidder/web text — check it". Confirm is only ever a click by a person with edit rights.
9. **The Assistant.**
   - The `tender_questions` read endpoints stay; the ask endpoint returns 410 `moved_to_agent` once the agent ships.
   - Questions already queued finish normally, and old threads are listed read-only in the Agent tab.
10. **Demo.** The scripted backend returns scripted tool calls, the **real tools run** on the demo tender's data, and the scripted final text quotes those results, so the demo exercises the real loop.

## 6. Claude's calls (the owner can change these)
- The limits in §5.5.
- The automatic second opinion is limited to award or reject recommendations.
- The second opinion uses a different provider when one is configured, otherwise the same provider with a fresh context, labelled "same model".
- Unbacked figures are flagged, not dropped (unlike the clarification pack, which goes to bidders).
- The old Assistant engine is retired once the agent ships, and its threads are shown read-only.

## 7. Owner hand-offs
- At least one provider key; for second opinions, ideally two different providers.
- Routing for `agent`, `agent_fast` and `agent_review` in the AI console.
- An OK for paid runs.
