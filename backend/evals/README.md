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
