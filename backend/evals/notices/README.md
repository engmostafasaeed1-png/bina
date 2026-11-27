# Notices accuracy eval

Measures how well Bina reads notice duties out of contracts and events out of letters. Run from
`backend/`, with the `evals` dependency group installed (`uv sync --group evals`; it brings
uharfbuzz for Arabic text shaping):

    uv run python -m evals.notices.run --backend fake --min-recall 1.0     # CI plumbing check
    uv run python -m evals.notices.run --backend claude --min-recall 0.95  # live; needs BINA_ANTHROPIC_API_KEY
    uv run python -m evals.notices.run --backend claude --cases-dir D:\dev\bina-private-evals

Options: `--cases-dir DIR` (default `evals/notices/cases`), `--font PATH` (Arabic font for
`build:` text; else `BINA_EVAL_FONT`, else `fonts/IBMPlexSansArabic-Regular.ttf`). Exit code 1
when duty recall is below `--min-recall` (default 0.95, the spec's target) or duty precision
below `--min-precision` (default 0.95), 2 on a case or
configuration error, and 2 when no duty was scored (no verified case, or every contract case
skipped or empty) unless `--allow-empty` is given.

## What is measured

- **Duty recall and precision**, per contract. The contract's documents are sent exactly as the
  notice register sends them: the eval calls the product's own `register.reading_order`,
  `register.build_request` and `register.map_result`, the functions the worker handler calls,
  with the same `MODEL_TIMEOUT_SECONDS`. So the prompt, checklist, document order (role, then
  title), keys and record mapping are the product's, and records without a citation to a sent
  document, or with unusable values, are dropped as the register drops them. A found duty matches an expected one on (normalised `clause_ref`,
  `kind`, `owed_by`); `"Sub-Clause 20.2.1"` equals `"20.2.1"`. **The right duty on the wrong
  side (`us` or `other_side`) is a miss.** **A matched duty with a different period
  (value, unit, or Hijri/Gregorian months) is a miss**, counted against both recall and
  precision and listed as "wrong period". Several duties of one kind under one clause (20.2.6
  updates and final claim) are paired one to one, exact periods first.
- **Event recall**, per letter. The letter is read through `letters.build_request` and
  `letters.map_result` (duties listed by clause_ref, as the product lists them), against the
  contract case's expected duties as if a person had confirmed that register, so a register miss
  does not hide a letter result.
  An event matches on the duty it links to (normalised clause ref), its `kind`, the side
  of that duty (`owed_by`) and the exact event date. A Hijri date is converted the way the product converts it. Extra events (not
  expected, or linked to no duty) are counted.
- **Due-date correctness**: each `due_checks` entry of an expected duty is computed from its
  `start` with the period Bina found for that duty; each expected event with `due` is computed
  from the event date Bina found and the confirmed duty's period. Both use
  `app.notices.calendar.compute_due` (Friday-Saturday weekend, no holidays). A missed duty or
  event fails its due checks.

`--backend fake` scripts a fake backend from the cases themselves (every expected duty and
event, citing page 1; the Arabic letter's date is sent as Hijri text so the conversion runs). It
checks the plumbing (cases, PDFs, requests, record mapping, scoring, exit codes), not the model.

## Case files

Every `*.yaml` file under the cases folder is read. **A file is scored only when
`verified_by` is set**; otherwise it is reported as "unverified — skipped". A verified letter
case against an unverified contract key is skipped with that reason; the rest of the run goes
on.

Contract case (one per file):

    verified_by: A. Reviewer, 2026-12-01
    id: clinic-main-contract
    form: fidic_2017_red          # a form in app.notices.checklists.FORM_FAMILY, or other
    contract_role: contractor     # contractor (default) | employer | employer_agent: whose side we are
    governing_language: en        # en | ar
    documents:                    # path (relative to this file) or build (text to render)
      - {path: clinic-pc.pdf, role: particular_conditions}
      - {path: clinic-gc.pdf, role: general_conditions}
    expected_duties:
      - clause_ref: "20.2.1"      # quote it: YAML reads 20.20 as the number 20.2
        kind: notice_to_send      # notice_to_send | claim | reply_to_received
        period_value: 14          # null with period_unit null when there is no fixed period
        period_unit: calendar_days  # calendar_days | working_days | months
        month_calendar: null      # gregorian | hijri, for months only
        owed_by: us               # us (default) | other_side: whose duty it is for contract_role
        due_checks: [{start: 2026-09-01, due: 2026-09-15}]   # optional
        # title, trigger, cited: optional notes (title and trigger go into the letter prompt)

Letter cases (a list per file):

    verified_by: A. Reviewer, 2026-12-01
    letters:
      - id: eng-0412
        contract_case: clinic-main-contract    # a verified contract case in the same run
        letter: {path: letters/eng-0412.pdf}   # or build: text, plus language: ar
        expected_events:                       # [] for a letter with nothing
          - duty_clause_ref: "20.2.1"
            kind: trigger                      # trigger | received_notice | other_side_notice
            owed_by: us                        # us (default) | other_side: the side of the duty it links to
            event_date: 2026-09-01             # Gregorian, even when the letter writes Hijri
            due: 2026-09-15                    # optional
            # event_date_text: optional; the fake backend sends it as the letter's date text

`build:` is one text or a list of page texts; paragraphs are separated by blank lines. English
build text must be Latin-1 (fpdf2 core font). Arabic (`language: ar`) needs the Arabic font
(see `fonts/README.md`); without it that case is skipped with a message. Look at the built
PDFs with `uv run python -m evals.notices.build_pdfs --out evals/notices/out` (git-ignored, as
is any PDF under `evals/notices/`).

## The synthetic set (in git)

`cases/synthetic_contract_fidic2017.yaml` and `cases/letters.yaml`, written in our own words
(no FIDIC text). One FIDIC-2017-style contract with General and Particular Conditions: the PC
change 20.2.1 from 28 to 14 days, delete 1.9, change the 20.2.6 updates to one Hijri month, and
add a working-days notice (4.25); the 20.2.1 notice is followed by the 20.2.4 detailed claim (84
days). 13 expected duties. Six letters: three triggering events, two received notices, one
with nothing; one letter is in Arabic and dates its event `بتاريخ ١٤٤٨/٥/١٢هـ`.

### Both sides

A contract case read for `contract_role: employer` (or `employer_agent`) lists the duties of both
sides: `owed_by: us` for the Employer's and the Engineer's periods, `other_side` for the
Contractor's, which we only watch. A notice or claim both Parties can give (20.2.1, 3.7.5) is
expected twice, once on each side, because the register splits an "either party" duty in two on
an employer project. A contractor case lists the Engineer's and Employer's periods as
`other_side` (20.2.2 in the synthetic contract); everything the Contractor owes stays `us`. The
fake oracle writes the party label that gives each expected side (or "either" for a pair), so
the plumbing run checks the side mapping as well as the periods. Letter cases are read from the
side of the contract case they name, and an event is matched with the side of the duty it links to.

`cases/synthetic_contract_fidic2017_employer.yaml` has its own contract text (the contractor
case's clauses plus 14.6 and 14.7, minus the ones the employer case does not need) and
12 expected duties; `cases/letters_employer.yaml` has two Contractor Notices of Claim (one nine
days after the 14-day period ended, one in time), each expecting an `other_side_notice` on 20.2.1
and a `received_notice` on 20.2.2, and one Engineer letter whose event starts our own 20.2.1
period (a `trigger` that fits both halves of the pair, so its `side` picks ours). The eval scores the events and dates; lateness is the product's.

## Answer keys for real documents

Real contracts and letters live in `D:\dev\bina-private-evals\` (`contracts\`, `letters\`) and
are never committed or copied into the repo.

1. Draft a key from a contract (a live, paid call; `--backend fake` writes an empty draft):

       uv run python -m evals.notices.draft_key D:\dev\bina-private-evals\contracts\clinic-pc.pdf=particular_conditions D:\dev\bina-private-evals\contracts\clinic-gc.pdf=general_conditions --form fidic_2017_red --out D:\dev\bina-private-evals\contracts\clinic.yaml

   ROLE is `particular_conditions`, `general_conditions`, `appendix` or `other` (default
   `general_conditions`). The key goes next to the first PDF unless `--out` is given; an
   existing key is never overwritten.
2. The owner's contracts/QS person corrects it line by line, following the instructions at the
   top of the file (fix clause refs, kinds and periods; delete duties the contract does not
   have; add the ones Bina missed), then sets `verified_by` to their name and the date.
3. Letter keys are written by hand in the letter case format above, in `letters\`, against a
   verified contract key.
4. Run `uv run python -m evals.notices.run --backend claude --cases-dir D:\dev\bina-private-evals`
   and record the result in `backend/evals/README.md`. Drafts not yet verified are listed as
   "unverified — skipped".
