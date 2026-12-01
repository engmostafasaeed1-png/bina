# Accuracy evals

Accuracy is the product, so cited answers are scored against known cases.

Run from `backend/`:

    uv run python -m evals.run --backend fake                    # CI; oracle backend, no network
    uv run python -m evals.run --backend claude --min-pass 0.95  # live; needs BINA_ANTHROPIC_API_KEY

Exit code is 1 when the pass rate is below `--min-pass`.

A case passes when every `must_contain` string appears in the answer text (case-insensitive;
Arabic normalised: diacritics and tatweel stripped, alef forms unified, alef-maqsura/ya and
ta-marbuta/ha unified, Arabic-Indic digits mapped to ASCII) and at least one citation covers a page
in `expected_pages`.

`cases.yaml` fields: `id`, `document` (path relative to `backend/`; starter cases reuse
`tests/fixtures/contract_en.pdf` rather than duplicating it), `question`, `language` (`en`|`ar`),
`must_contain`, `expected_pages` (1-based). Real pilot documents go in `evals/fixtures/` and stay
out of git unless consent is given.

`--backend fake` uses an oracle backend scripted from the cases themselves (answer text containing
every `must_contain` string, one citation on the first `expected_pages` page), so it reports 10/10.
It verifies the harness plumbing (loading cases and PDFs, building requests, scoring, exit codes),
not model quality. CI runs `--backend fake --min-pass 1.0`. Numeric `must_contain` items match on
digit boundaries ("28" does not match inside "128").

## Running a set against a configured provider (the accuracy gate)

A provider that is not Claude may answer the cited jobs (questions, reading, drafting) only after
it has passed the matching set. That pass is stored by these commands, run from `backend/` with
the platform database configured:

    uv run python -m evals.run         --provider "<name>"   # job questions: pass rate >= --min-pass (0.95)
    uv run python -m evals.notices.run --provider "<name>"   # job reading: duty recall >= --min-recall (0.95)
                                                             #   and duty precision >= --min-precision (0.95)
    BINA_EVAL_DB_OK=1 uv run python -m evals.pmo.run --provider "<name>"   # job links: figures only

**Cost warning: every `--provider` run sends the whole set to that provider, and costs what the
provider charges.** Before anything is sent the command prints the provider's name, kind, model,
both prices, the number of cases and a rough cost estimate, then asks `Continue? [y/N]`. Only `y`
runs; when stdin is not a terminal the answer is "no" (nothing runs, exit 1) unless `--yes` is
given. The key and the address are never printed. The estimate assumes a short document per case:
longer documents cost more.

- The provider's own connector is called directly: no routing, no fallback, no spend cap, no
  usage rows for any company. **Accuracy test runs are not counted in token use or the spend
  cap**: they write no `ai_usage` rows, so the console's Token use screen and the monthly cap
  never see them. Their tokens and estimated cost are in the stored result's `detail` only.
  A provider that is switched off can be evaluated: that is how it
  earns its pass before it is switched on. An unknown name, a refused address
  (`invalid_provider_address`) or a key that cannot be used exits 2 before anything is sent.
- `--provider` and `--backend` cannot be combined (exit 2). `--backend fake|claude` works as
  before and records nothing.
- A stored pass always means the standard bar. With `--provider`, a `--min-pass`,
  `--min-recall` or `--min-precision` below 0.95, or one that is not a finite number (`nan`,
  `inf`), is refused before anything runs (exit 2); a
  higher mark is allowed and stored with the result. A run on a custom set (`--cases` or
  `--cases-dir` other than the bundled set, or the owner's PMO cases) prints its figures, says
  `not recorded: custom set` and stores nothing; its exit code follows the marks.
- A finished run stores one row in `ai_eval_results`: the provider's model and address (as read
  at the start; if either changes or the provider is removed during the run, nothing is stored
  and the exit is 1), the job, the score, passed or not, the prompt version
  (`QV_PROMPT_VERSION`) and `detail`. The router and the console read the latest row per
  provider and job (a pass and a fail at the same time count as a fail): it counts only when it
  passed on the provider's present model, address and prompt version, so changing the model,
  the address or the prompt needs a new run. Rows recorded before migration 0033 have no
  address and never count for an OpenAI-compatible provider.
- `detail` holds figures only, never text: case counts, passes, errors, rates, the thresholds
  used, the calls, failed calls, input and output
  tokens and their estimated cost (`usd_estimate`, a decimal string such as `"0.000270"`) at
  the provider's prices. Notices also store
  duty, event and due-date counts; links store per kind and basis `expected`, `found`, `correct`.
- A case whose call fails (an error answer or an exception, reported by its type only) counts as
  failed. A run that stops before every case ran (interrupted, crashed) stores nothing. For
  notices, a skipped case (for example no Arabic font) or no duty scored stores nothing (exit 2),
  and any failed case fails the run.
- The notices run stores `reading` only: drafting is gated on the reading result. The links run
  stores `passed = true` unless a model call failed; its exit code is then that of the stored
  result. A `claude` provider can be run too; the result is stored, though Claude is never
  gated.
- The score is the pass rate (questions), the lower of duty recall and precision (notices) and
  link recall over every kind (links).

## Tools check (job `tools`, the tender agent)

The agent's tool-calling jobs (`agent`, `agent_review`; not `agent_fast`, which only
summarises) go to a provider that is not Claude only when it also holds a current pass on
`tools`:

    uv run python -m evals.tools.run --backend fake                 # plumbing only, records nothing
    uv run python -m evals.tools.run --provider "<name>" [--yes]    # job tools: every case must pass

Two short cases (EN, AR), each a two-turn conversation with one tool, `get_rate(item)`: the
model must call it with the case's item and nothing else, then answer with the returned rate.
Confirmation, cost, the stored row and the "current" rules are as above, except that the
stored prompt version is `TOOLS_EVAL_VERSION` (bumped when this check changes), not
`QV_PROMPT_VERSION`.

The platform owner can also run it from the AI console (Providers tab, "Run tools check"): the console
shows the estimated cost and asks first, then runs the same cases (`app/ai/tools_check.py`) and stores
the same row. Routing and company pins refuse a provider without a current tools pass for the agent jobs
(`tools_check_required`).

## Live pass rate

| Date | Model | Cases | Pass rate | Wall time |
|------|-------|-------|-----------|-----------|
| 2026-11-23 | `claude-opus-5-5` (effort high, streaming) | 10 (5 EN, 5 AR) on `contract_en.pdf` | 10/10 = 100% | 34 s for all 10 |

Every case met both checks: all facts present and a citation on an expected page. The live test
`pytest -m live` also passed the same day: the defects-period citation maps to page 2 exactly,
which confirms the exclusive `end_page_number` mapping.

These cases use one short contract. Re-run on longer pilot documents before trusting latency or
the request-size limit at scale, and add a row here each time.

## Notices: duty and event accuracy

The notice register and letter reading have their own eval, `evals/notices/` (see its
README): duty recall and precision per contract, event recall per letter, and due-date
correctness. CI runs `python -m evals.notices.run --backend fake --min-recall 1.0` (plumbing
only). Target before pilots rely on it: at least 95% duty recall on verified real answer keys.

| Date | Model | Cases | Duty recall | Duty precision | Event recall | Due dates | Wall time |
|------|-------|-------|-------------|----------------|--------------|-----------|-----------|
| 2026-11-24 | `claude-opus-5-5` | synthetic set: 1 contract (13 duties), 6 letters (1 AR) | 13/13 (100%) | 13/13 (100%) | 5/5 (100%), 1 extra event | 10/10 (100%) | not recorded |

Real answer keys verified so far: none.

## PMO: imports and links

`evals/pmo/` checks the PMO data foundation on synthetic data (see its README): every import
against the counts it must report, and the precision and recall of the proposed links per kind
and basis. It covers a contractor project and a developer (employer) project. CI runs
`python -m evals.pmo.run --backend fake` (with `BINA_EVAL_DB_OK=1`, which the eval requires
before it writes into a database) in the `backend` job, where the database and object
storage are up (the `evals-plumbing` job has neither); it exits 1 only when an import count
differs from the truth table. Link scores are reported, not gated.

`python -m evals.pmo.check_profile <profile_key> <file>` needs no database. It checks a mapping
profile against a real export. Real customer samples stay out of git, in
`D:\dev\bina-private-evals\pmo\`; the PMO README lists what the owner puts there and how a draft
profile becomes `verified`.

| Date | Backend | Imports matching | Links found / expected | Wall time |
|------|---------|------------------|------------------------|-----------|
| 2026-11-25 | `fake` (rules only) | 13/13 | 22 of 23 (the model's one pair is not asked for) | 10 s |

### Full-size file checks (`pytest -m slow`)

Run in Docker (Linux, Postgres 16 and SeaweedFS S3 on the same machine), one after the other;
neither is part of CI. Both finish far inside the 15-minute job lease.

    bash <runner> python -m pytest -q -s -m slow tests/pmo/test_big_files.py tests/pmo/test_cost_big.py

| Check | Size | Result | Time | Memory (resident, growth) |
|-------|------|--------|------|---------------------------|
| `test_100mb_xer_imports_within_lease_and_flat_memory` | 100 MB XER, 332,049 activities, plus 20,000 cost elements (5,000 with an activity's code, 50 with an activity's name) | `done`, 3 import heartbeats, 5,050 link proposals (exactly the planted ones) | upload 1 s; the whole worker drain (import and the link proposal job it queues) 330 s (limit 10 min) | whole drain +170 MB (limit 300 MB, asserted); the upload to storage +114 MB (S3 part buffers) |
| `test_a_million_keyed_lines_load_and_reload_within_the_lease` (ERP, `generic_lines`, one million lines) | 1,000,000 lines per file, 50 MB CSV | first load `done`, reload 999,999 unchanged and 1 updated, the identical file again refused 409 `already_imported` | first load 66 s, reload 56 s (lease 15 min) | not measured |

The 330 s is almost all the model step of the proposal job: it pairs every unlinked activity
with every unlinked cost element in blocks of 150 x 300, so this project makes about 109,000
`match` calls (the test's fake model answers at once; a live model would not). That is a cost
and time limit of the design for very large projects, not a memory one. Before the fix round the
link proposal job alone peaked at +513 MB on the same file, because the
rules read every activity into memory. They now read none when the project has no cost element,
and otherwise stream activities in batches of 5,000 against small indexes of the elements.

The million-line ERP check is the existing `tests/pmo/test_cost_big.py`; it was extended with the
refusal of the identical file rather than duplicated in `test_big_files.py`. Whole run: 7 min
46 s for both tests. A real customer export has fewer, wider rows than these synthetic ones, so
read the numbers as an upper bound on the lease risk, not as a promise for every file.
