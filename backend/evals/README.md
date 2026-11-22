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

Not yet measured (no API key was available when the harness was written). Run the live command
above and record the result here.
