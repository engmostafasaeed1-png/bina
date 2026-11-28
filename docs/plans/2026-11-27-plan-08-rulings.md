# Plan 08 rulings

Decisions the controller made while building Plan 08 (any LLM through an API, and token use), in the
order they were made. Each line says what was decided, why, and what it costs if it is wrong.
The owner reviews this list and reverses anything they disagree with.

## Setup

- Work in place on branch `any-llm-tokens`, cut from `redesign-dar`, with no separate working copy. The Docker test runner and `node_modules` are tied to `D:/dev/ai-construction`. Cost: a branch switch if PR #5 needs a fix.
- From Task 9 on, builders and reviewers ran on Opus 5.5 because the Sonnet weekly limit was reached. Cost: more usage per task; no change to what was built.

## Quote checking (Task 3)

- Quotes are matched on word and number boundaries. Hyphens and line breaks follow fixed rules. Edge punctuation is trimmed. Arabic letter forms, hamza seats, diacritics and digits are unified. Double quote marks are ignored and apostrophes are kept.
- A quote may not sit inside a larger number, a range, a decimal or after a minus sign. A match at a page edge is refused when the neighbouring page shows the word continues there. The joined two-page search gets the same refusals and must cross the page join. A superscript after a digit or a unit (m², m³) becomes `^n`. Quotes must be 20 to 2,000 characters after normalisation.
- Arabic text extracted in reversed (visual) order is a documented limit. The eight known limits are written in `backend/app/ai/verify.py`.

## Providers and the connector (Tasks 2, 4)

- Accuracy results are append-only. A change of model does not delete results; they simply stop counting. Cost: none; it keeps a record of what was tested.
- The key is stripped on create as on change, and `api_key` is a SecretStr. Cloud metadata addresses and port 0 are always refused.
- `extract` answering `@@refuse` means done with zero records, as on the Claude path.
- The connector makes one attempt; retries and fallback belong to the router. Only transport errors, 429 and 5xx are retryable. The provider's reported model is used only when it extends the configured one. Every call has a total deadline and an 8 MB answer cap. An address with a query string or fragment is refused.

## Routing and recording (Task 5)

- The spend cap is checked once per routed call, so a primary attempt plus its fallback can exceed it by that one call. That is as today.
- `claude_backend.py` was changed only to flag retryable failures (connection, 429, 5xx) and to log the error type only. The fallback rule needs the HTTP status, and only that file knows it. Cost: a small risk to the Claude path, which its tests cover.
- The model name stays visible to companies, as it is today for Claude; `provider` is the display name. If this is wrong, the features switch to showing the provider name.
- Zero-token error rows from a connector that was actually called are kept.

## Accuracy runs (Task 7)

- A stored pass always means the standard bar. With `--provider`, a threshold below 0.95 is refused and a custom case set stores nothing. Otherwise the gate could be passed by lowering the bar.
- A links run whose model call failed stores `passed=False`. Links are not gated, so this has no effect in practice.

## Token use and the console (Tasks 8–11)

- Letter and register reads store their provider only when the read ends successfully, the same as drafts and questions.
- The routing fix round waited until the token-use screen was committed. Both edited the same files in one tree. Cost: some minutes.
- Saving routing re-reads the server first and applies only the owner's edits. An edit that conflicts with a change made elsewhere is not saved.
- Arabic shows Latin digits with the locale's separators, like the rest of the console.

## Final review

- An address change on a provider with a saved key needs a new key (or explicit removal) and confirmation again. An accuracy pass now counts only for the address it was earned on (migration `0033_eval_address`). Without this, a repoint would send the key and contract text to an untested server. Cost: one more migration, and passes recorded before 0033 for non-Claude providers no longer count. They need one new accuracy run each.
- In `BINA_AI_BACKEND=claude` mode, routing changes and switching a provider on are refused (409 `routing_not_active`). The console shows a notice in `claude` and `fake` modes. `fake` mode does not refuse, because the e2e suite uses it.
- Accuracy runs are not counted in token use or the spend cap, because there is no company to charge. The README and the console say so.
- The feature prompt texts are hashed next to `QV_PROMPT_VERSION`, so changing them requires a version bump.
- Not fixed: the schema round-trip test still drops dev provider data when it runs (an existing pattern). The `scanned_needs_claude` sentence still names Claude.
- Parked as minor, for a later small round:
  - prompt text inside the builder functions is not yet hashed;
  - the "changed elsewhere" path ignores a failed reload;
  - an address change that only adds a trailing slash still sends the confirmation;
  - a brief race in the switch card's "no provider on" sentence;
  - in `claude` mode the master switch and cap still save silently;
  - the settings view's cap and spend are floats;
  - replacing only the key keeps the pass.

## Owner hand-offs

- A real provider and key to try, and the owner's OK for the paid accuracy run on it.
- Native Arabic review of the new wording.
- Release note: non-Claude providers need a new accuracy run after 0033 before they can do cited jobs.
- Merge order: #2, #3, #4, #5, then this branch.

## Owner review

- 2026-11-28: the owner approved every ruling above as written. None is reversed.
