# Accuracy evals

Accuracy is the product, so cited answers are scored against known cases.

Run from `backend/`:

    uv run python -m evals.run --backend fake                    # CI; no network, exercises harness plumbing only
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

The default fake backend cites page 1 with a placeholder answer, so most starter cases fail under
`--backend fake`; that is expected and not a quality signal.

## Live pass rate

Not yet measured (no API key was available when the harness was written). Run the live command
above and record the result here.
