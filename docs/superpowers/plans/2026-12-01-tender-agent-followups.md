# Tender agent — follow-ups after merge

From the final whole-branch review (2026-12-01). None block merging.

## Can wait

- **Done (6c8a199)** **No event pruning.** `agent_events` is never pruned, although spec 5.8.5 says events older than a day are. A reload of a finished turn uses `content`, so pruning is safe. Add a small job, or prune at the end of a turn.
- **Done (branch `tender-owner-followups`)** **Undercounted cost on timeouts and cut-offs.** A model call that times out or is cut off is recorded as a zero-token `error` in `_converse_attempt` (`failure()`) and in `_Turn.converse` (`ConverseError("timeout")`). The provider may still have billed it, so both the turn's cost and `ai_usage` undercount.
- **Done (branch `tender-owner-followups`)** **Turn-cap price vs recorded price in `claude` mode.** `_Turn._price` looks up `AiProvider` by name (`"Claude"`), while `UsageRecordingBackend` records with `claude_default_prices(model)`. The turn-cap price can differ from the recorded price; use one source.
- **Done (branch `tender-owner-followups`)** **`agent_review` does not need the tools check.** It is in `TOOL_JOBS` (`jobs.py`), but the review calls no tools (`tools=[]`). The gate needlessly narrows the "different provider" choice for second opinions. Consider gating `agent` alone (with the console's `TOOL_JOBS` to match).
- **Done (release notes)** **The migration's copied routing rows can block saving.** 0036 copies the `reading` routing to the three agent jobs. If `reading` is on a non-Claude provider that has no tools check, every routing PUT (which sends all 8 jobs) is refused with `tools_check_required` until the owner changes the agent rows. The console warns, but a sentence in the release notes, or copying only Claude rows, would avoid the surprise. Existing pins to non-Claude providers now report `ok: false` (Task 10, concern 1).
- **Done (release notes)** **The tools check is outside the spend cap.** It writes no `ai_usage` rows, so the monthly cap does not see it. The in-flight guard is per process, and the run is synchronous for up to 120 s (Task 10, concerns 2 and 3). This is acceptable because only the owner can run it and must confirm; document it.
- **Small turn-storage issues.**
  - **Done (2df23a8)** A summary call's provider/model can end up on the message when the first step fails before an end with a provider (`_count` overwrites from every end).
  - **Done (fa2c897)** A tool call with an empty name, from the OpenAI assembly, is replayed to Claude in a later turn as a `tool_use` with `name: ""`, which Anthropic may reject with `bad_request`. Drop or rename nameless calls when storing.
- **Done (2f43e54)** **The demo seed can hang on a dead job.** `_answered` (`demo/seed.py`) raises only on `error`/`incomplete`. A dead job shows as `failed` (`shown_status`), so the seed waits for the full 600 s before it times out. Treat `failed` as a failure too.
- **Parked items from Task 7.** These stand:
  - **Done (78b7238)** N+1 queries in `GET /agent/conversations/{cid}`: per message `shown_status`, `review_state`, and `_action_view` runs;
  - **Done (9819c48)** a silent cut at 60k in `agent_review_message` (now marked).

  - **Done (branch `tender-followups-locks`)** `reconcile_actions` took `FOR UPDATE` on the tender on every GET of a conversation that has a confirmed action still running (contention while the UI polls).
- **Done (branch `tender-owner-followups`)** **`AGENT_PROMPT_VERSION` is unused.** It is defined but nothing reads it. Wire it into anything versioned, or drop it.
- **Done (1890ffc)** **Stale docstring.** `tools_check.py`'s docstring names `app.platform.ai_providers_api` as the console route; it is `ai_tools_check_api`.

## Declined to judge

- **Readers trigger paid turns, including web searches, and auto-reviews of their turns.** Set aside: the plan says "readers may chat", and the per-tender and monthly caps apply.
- **"Unbacked" means "not in this turn's results", so a figure quoted from an earlier turn is flagged.** Set aside: spec 5.8.4 says "that turn's tool or calculator results".
- **Integer figures are backed by any source that rounds to them** (for example 12 by 12.4). Set aside: the spec defines rounding to the figure's own places.
- **The frontend's internals for the Agent tab (Task 9).** Reviewed in its own task. I only checked the error-code wording and the action card's warning and Confirm gate.
- **Anthropic SDK specifics (`fallbacks`, betas, `output_config`).** Checked in Task 2 against the installed SDK; not re-verified here.

## Assessment

**Ready to merge: With fixes** (3 must-fix).

**Reasoning:** The architecture holds together, and four of the five Review Focus paths hold end to end. Three gaps remain:
- the agent's web search is broken in the deployed `settings` mode;
- the injection warning ignores bidder text from earlier turns, which defeats Review Focus 3 in multi-turn use;
- web-search spend escapes the $2 turn cap.

Each fix is small and local.


## Parked during task reviews
- Task 2: complete (commits a8b761d..52e0ff7 + fix 55e8dd6, review clean after 1 round). Carry: EN/AR wording for bad_request, not_built, tools_not_supported (frontend task 9).
- Task 3: implemented 7af73c4 (base 55e8dd6). Carry to Task 10: console run-eval button for tools check; routing API must validate tools pass (needs_tools_pass/has_tools_pass).
- Task 5: fix round 1 ebc3ce1. Carry: EN/AR for provider_changed, internal_error (Task 9).
- Task 7: complete (commits 2c84d0d..f7279eb, review clean). Parked (done 78b7238 / 9819c48): parse_review echoed-template line; 60k cut drops trailing results silently; N+1 review queries on GET.

## Status 2026-12-02 (branch `brand-and-followups`)

Done: event pruning (end of each turn, finished turns only, best effort), summary call no longer
names the turn's model, nameless tool calls not replayed, demo seed stops on a dead turn job,
review N+1 (latest review job per message and the actions' runs in one query each), the 60k cut
and per-result cut are marked, parse_review ignores an echoed `VERDICT: agrees|disagrees|unsure`
line, stale docstring. The carried EN/AR wording (Task 2/5) was already in place; the agent's
remaining raw English errors got codes in 94ee894.

Still open, with why:
- Undercounted cost on timeouts/cut-offs: the billed tokens are unknown; choosing an estimate
  to record is an owner call.
- Turn-cap price vs recorded price: which source wins (provider row vs built-in table) is a
  pricing decision.
- `agent_review` tools gate, migration routing rows, tools check outside the cap: product /
  release-notes decisions.
- `AGENT_PROMPT_VERSION`: spec 5.8.1 wants it; where to record it (usage rows, messages) needs a
  decision and a migration.

## Status 2026-12-03 (branch `tender-followups-locks`)

- `reconcile_actions` `FOR UPDATE` on every GET: done without moving it to the worker. It first
  reads, without locks, whether each pending action already has its outcome or whether its run
  has ended; only an action that is due goes on to `_apply_outcome` and its locks. Test:
  `test_reading_a_conversation_whose_action_still_runs_takes_no_lock` (tender and conversation
  rows held by another connection, `lock_timeout` 500 ms; the read returns at once).

## Status 2026-12-03 (branch `tender-owner-followups`)

The owner asked to finish the remaining items. These are Claude's calls; each is easy to change.

- **Cost of timeouts and cut-offs.** A turn cut short after it reached the provider is recorded
  with an estimate (`app/ai/cut_turn.py`): the request's characters at 3 per token, 1,600 tokens
  per PDF page sent, and the answer text received at the same rate. It errs high, like the cap.
  The router and the `claude`-mode usage recorder record the estimate in `ai_usage`. The agent
  counts the same tokens toward its turn when its own timeout cuts a call. A call that never
  reached a provider still records nothing.
- **One price source.** The recorder that writes the `ai_usage` row (router or usage recorder)
  stamps the prices it used on the turn's last event (`price_in_usd`, `price_out_usd`, in memory
  only). The agent prices the turn from them, so the turn cap and the usage rows always agree. A
  call the agent cut itself takes the prices of the turn's last recorded call, else Claude's
  price for the model (the highest when unknown). The by-name provider lookup is gone.
- **`agent_review` gate.** Only `agent` is in `TOOL_JOBS` (backend and console). The second
  opinion calls no tools; any provider that passed the reading check may give it.
- **Copied routing rows; tools check outside the cap.** Written up for the owner in
  `docs/operations/release-notes.md`. Only `agent` can block a save now.
- **`AGENT_PROMPT_VERSION`.** Every answer stores it in `content["prompt_version"]` (JSON, no
  migration).

