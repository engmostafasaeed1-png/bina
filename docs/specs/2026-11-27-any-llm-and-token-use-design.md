# Any LLM provider, and token use the owner can see — design

Date: 2026-11-27. Status: draft for the owner's approval.

## 1. Intent

The owner wants Manara to work with any AI provider that has an API, free or paid, and wants to
see how many tokens each AI job uses and what it costs.

Three reasons, all of which count:
1. **Lower cost.** Cheaper or free models for the jobs they can do well.
2. **Customer requirements.** A customer may require its documents to go only to a named provider,
   for example a local or in-country model.
3. **Not depending on one supplier.** If Claude is down, too expensive or unavailable, the product
   keeps working.

Today only Anthropic Claude is wired in, and token counts are stored but not shown anywhere.

## 2. Owner decisions

| Decision | Choice |
|---|---|
| How other providers handle cited answers | Claude keeps its built-in citations. Any other provider may do a cited job only through **quote-and-verify** (section 6.3). |
| How it is built | **One built-in connector** for the common API style, plus the verify step. No separate gateway program. |
| Accuracy bar for a new provider | The existing small tests, tightened (section 7a item 1). A larger test from real contracts comes later. |

## 3. Goals, non-goals, anti-goals

**Goals**
1. The platform owner can add any provider that speaks the common chat API style (OpenAI-compatible):
   OpenAI, OpenRouter, Groq, Mistral, Google Gemini's compatible endpoint, and local servers such as
   Ollama. Free or paid.
2. The owner chooses which provider does each AI job, with an optional fallback provider.
3. The owner can pin one company to one provider for every job (customer requirement).
4. Answers that cite the contract stay trustworthy on every provider: shown only when each quote is
   found in the document.
5. A provider may do a cited job only after it passes Manara's accuracy tests for that job.
6. A token screen shows tokens and estimated cost per call, with totals, by company, job, provider,
   model and day.
7. Prices per model are entered and edited by the owner.

**Non-goals**
- A company bringing its own API key. Keys are set by the platform owner only.
- Reading scanned PDFs (no text layer) through other providers. Those documents need Claude.
- Embeddings, fine-tuning, image input, streaming to the screen.
- Fetching prices automatically from providers.
- A separate gateway program (LiteLLM or similar).

**Anti-goals** (a failure even if it works)
- An answer shown with citations that were not checked against the document.
- A pinned company's documents sent to any provider other than its pinned one, including as a fallback.
- A key, or text that quotes a customer document, written to a log or an error message.
- An automated test that calls a paid API.
- A weaker model switched on for a cited job without a passing accuracy test.

## 4. Constraints

- Every AI feature already goes through one interface, `ModelBackend` in `backend/app/ai/types.py`
  (`ask`, `extract`, `match`). Features are not changed; new providers implement the same interface.
- `ClaudeBackend` stays as it is, including native citations and PDF input.
- Keys are stored encrypted with the existing `app.platform.secrets` and shown masked, as today.
- The AI console stays platform-owner only (`OwnerGate`).
- Backend commands run in Linux through Docker on the owner's laptop. Tests use the fake backend; the
  e2e suite keeps asserting `BINA_AI_BACKEND=fake`.
- New screens use the UI kit in `frontend/components/ui/` and the tokens in `frontend/styles/tokens.css`.
  Every visible string in `frontend/messages/en.json` and `ar.json`.
- New dependency: none expected. The connector uses `httpx`, which the backend already has.

## 5. Approaches considered

| | Approach | Trade-off | Outcome |
|---|---|---|---|
| 1 | One built-in OpenAI-compatible connector plus quote-and-verify | We build and maintain the verify step; weak models fail it often | **Chosen** |
| 2 | A gateway program (LiteLLM) in front of all providers | One more program on every laptop kit; verify step still needed | Rejected |
| 3 | Claude only, reached through different clouds | Keeps citations; does not lower cost or reduce dependence | Rejected |

For cited answers on other providers: A (Claude only for cited jobs), B (quote-and-verify), C (show
unverified answers). The owner first chose A; because A leaves the three large jobs on Claude and so
serves none of the three reasons well, the owner agreed to A as the default plus B for other providers.
C is rejected.

## 6. The design

### 6.1 Providers

A **provider** is one row the owner adds in the AI console:

| Field | Notes |
|---|---|
| Name | Free text, for example "OpenRouter free" |
| Kind | `claude` or `openai_compatible` |
| Address (base URL) | Not asked for `claude`. Must be `https`, except a local or private-network address for a local model |
| Key | Stored encrypted; optional for a local model |
| Model name | As the provider spells it |
| Price in, price out | USD per million tokens; `0` for a free model. Required |
| Context size | The model's input limit in tokens; used to refuse a document that will not fit |
| Customer-document confirmation | A tick box: "This provider's terms allow confidential customer documents and it does not train on them." Stored with who ticked it and when. A provider without the tick cannot be switched on |
| On / off | |

The console offers presets that fill the address for OpenAI, OpenRouter, Groq, Mistral, Gemini and
Ollama. The owner can still type any address.

"Test connection" works for every provider and returns only "ok" or an error type, never the message.

Today's single key, model, switch and cap in `platform_settings` become the first provider row
("Claude") by migration, so an installed system keeps working with no action.

### 6.2 Jobs and routing

Four **jobs**, mapped from the `task` names the features already send:

| Job | What it is | Cited |
|---|---|---|
| Questions | Questions over contract documents (`qa`) | Yes |
| Reading documents | Contract register and incoming letters (`extract`) | Yes |
| Drafting | Notices and letters (`extract` in drafting) | Yes |
| Link suggestions | Schedule-to-cost links (`match`) | No |

Routing is platform-wide: for each job, a **primary** provider and an optional **fallback**.

- The fallback is used only when the primary cannot be reached or answers with a server or rate-limit
  error. It is never used after a refusal or a failed verification.
- A provider can be chosen for a cited job only if it holds a passing accuracy result for that job (6.4),
  or is of kind `claude`.
- **Pinned company.** The owner may pin a company to one provider. Every job of that company goes to it.
  There is no fallback for a pinned company. A cited job that the pinned provider has not passed is
  unavailable for that company, with a plain reason; it never goes to another provider.
- The demo company keeps its scripted backend.
- The monthly cap stays platform-wide and counts every provider's estimated cost.

### 6.3 Quote-and-verify (cited jobs on `openai_compatible` providers)

1. The app extracts the text of each PDF page with `pypdf` (already used at intake) and sends the
   documents as text with page markers. Nothing else about the document is sent.
2. The instructions require the model to return, for every statement or record, the **exact quotes**
   it relies on, each with its document and page.
3. The app checks every quote: after normalising whitespace, line-break hyphens, quotation marks and
   Arabic diacritics and letter forms, the quote must appear in the text of the stated page or the page
   next to it. A quote shorter than a set minimum length does not count.
4. Results:
   - **Questions:** if any part of the answer has no verified quote, the whole answer is refused with
     the reason "could not be verified against the document". Never a partial answer.
   - **Reading documents and drafting:** a record without a verified quote is dropped and counted in
     `uncited_count`, exactly as an uncited record is today.
   - Verified quotes become ordinary `Citation` values (document, page range, cited text), so every
     screen shows them as it shows Claude's today.
5. A document with no text layer (scanned) cannot be verified. The job goes to a `claude` provider if
   routing allows one for that company; otherwise it stops with the reason "this document is scanned and
   needs Claude".
6. A document longer than the provider's context size stops with the existing "document too large" reason.

The answer's source is shown: a small label "Verified quotes · <provider name>" beside the citations of
an answer that came through this path. Claude's answers are shown as today.

### 6.4 Accuracy test before a provider does a cited job

- The existing evaluation sets (`backend/evals/`: questions, notices, PMO) run against a chosen provider
  and job.
- A provider **passes** a job when it meets the same pass bar those evaluations already define for Claude.
- The result (date, provider, model, job, score, pass or fail) is stored and shown in the console beside
  the provider.
- Changing a provider's model name clears its results.
- The run is started by the operator from the command line (`python -m evals.run --provider <name> --job <job>`),
  which prints an estimated cost first and asks to continue. Running it on a paid provider costs money.
- `match` (link suggestions) needs no pass, but its PMO evaluation can be run the same way and is shown.

### 6.5 Token use

**Recording.** Every model call is recorded, in every backend mode except `fake`: company, job, task,
provider, model, input tokens, output tokens, estimated cost, outcome (answered, refused, error,
not verified), and time. `ai_usage` gains `provider`, `job` and `outcome`.

**Estimated cost** = tokens × the provider's prices at the time of the call. It is labelled "estimate"
everywhere. Claude keeps its built-in price table as the default prices of the Claude provider row,
editable like the others.

**Screen.** `/platform/ai/usage`, platform owner only, a table screen:
- Filters: month, company, job, provider.
- Totals row: calls, input tokens, output tokens, total tokens, estimated cost.
- Grouped view by day, by company, by job, or by provider and model (a segmented switch).
- A "Calls" view: one row per call with all recorded fields.
- The AI console's existing "spend this month" line links to it.

### 6.6 Console layout

The AI console becomes three tabs (link tabs): **Providers** (list, add, edit, test, accuracy results),
**Routing** (the four jobs with primary and fallback; pinned companies), **Token use**.

## 7. Left to the builder

- Table and column names; how routing is stored.
- The exact prompt wording for quote-and-verify and the minimum quote length, tuned on the evaluations.
- How job names map from the existing `task` strings.
- Retry and timeout values for the connector, in line with `ClaudeBackend`.

## 7a. Reviewer's questions, settled (designer's calls unless marked)

1. **The accuracy bar (owner confirmed 2026-11-27: start with the existing tests, tightened as below).** What exists today: Questions has 10 cases on one short
   contract, pass at 95 %. Reading documents gates one measure (duties found, 95 %). Drafting has no
   test. Link suggestions is measured but has no pass mark. Proposed bar for a non-Claude provider:
   - Questions: the existing 95 % pass.
   - Reading documents: the existing 95 % on duties found, **and** the same 95 % on precision (few
     wrong duties), which is measured today but not gated.
   - Drafting: no separate test is built. A provider may draft once it has passed Reading documents,
     because drafting uses the same reading step on excerpts, every quote in a draft is verified, and a
     person reviews every draft before it is marked sent.
   - These sets are small and synthetic. Passing them is a minimum, not proof of quality on real
     contracts. The console says so beside each result.
2. **The accuracy run and the database.** The command-line run reads the provider row, decrypts its
   key and writes the result row, so it needs the database and the secrets key. The CI job keeps
   running the fake backend and writes nothing. A result also records the version of the
   quote-and-verify instructions; changing those instructions clears earlier passes.
3. **Pinned companies.** A scanned document is unavailable for a company pinned to a non-Claude
   provider. A company may be pinned to a Claude row, and there may be several Claude rows. A provider
   that is in routing or has a pinned company cannot be deleted. Switching it off is allowed after a
   confirmation that lists what will stop; calls then fail closed with a plain reason.
4. **Partly scanned PDFs.** For a non-Claude provider, a document counts as scanned if any page has no
   text. The existing intake flag is not changed; this is a new per-page check.
5. **Excerpts and long jobs.** Quotes are verified against the excerpt that was sent and then mapped to
   the original pages, as citations are today. On a non-Claude provider, Reading documents is run one
   document per call and the records are merged. An answer cut off by the provider's output limit is
   refused with the existing "answer cut off" reason, never used in part.
6. **Recording and prices.** A call whose answer fails verification is still recorded and counted
   towards the cap, with outcome "not verified". The migration marks existing usage rows as provider
   "Claude" and derives the job from the task. A price is required on every provider row; the
   "highest price for an unknown model" fallback remains only for Claude models missing from the table.
7. **Addresses and testing.** `https` is required, except `http` to `localhost`, `host.docker.internal`
   and private-network addresses, for local models. Redirects are not followed. "Test connection"
   works on the form before saving, with the typed key, and on a saved provider.
8. **Routing by job.** `for_tenant` returns a small router backend that picks the provider from the
   request's task.

## 8. Done means

- A second provider can be added in the console, tested, priced, and chosen for Link suggestions with no
  code change.
- With a provider that passed, Questions, Reading documents and Drafting work through quote-and-verify,
  and a fabricated quote is refused in a test.
- A pinned company's calls go only to its provider; a test proves no fallback.
- The token screen shows the same totals as a direct sum of `ai_usage`.
- No key or document text appears in logs in a test that greps them.
- Existing tests and e2e stay green; no test calls a paid API.
