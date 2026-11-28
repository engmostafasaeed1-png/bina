# PMO evaluation: imports and links on synthetic data

Bina reads schedule updates, correspondence, change records and cost exports into one dated set
of records per project, and proposes links between systems for a person to confirm. This
evaluation checks both on data made by code (`synth.py`), the same way for a project on the
contractor side and for one on the developer (employer) side of a contract.

Run from `backend/`. It needs the database and object storage of the tests (`docker compose up
-d db s3`, then `python -m alembic upgrade head`):

    uv run python -m evals.pmo.run --backend fake                   # CI: rules only, no model
    uv run python -m evals.pmo.run --backend claude                 # live; needs BINA_ANTHROPIC_API_KEY
    uv run python -m evals.pmo.run --backend fake --cases-dir D:\dev\bina-private-evals\pmo

CI runs the first form in the `backend` job (after the migrations, where the database and storage
are up); the `evals-plumbing` job has neither. It refuses to run unless `BINA_EVAL_DB_OK=1` is
set (CI and the Docker test runner set it), the edition is `saas` and the database host is
local. It prints its tenant id, works in that tenant only, deletes it afterwards, and at the
start removes the tenants an earlier killed run left behind. Run it against a development or
test database only.

## What it does

`synthetic_project(seed, directory)` writes every source file and returns the truth table. The
run imports each file through the product's own path (stored file, `pmo_import` job, reader,
loader, confirmed column mapping), then asks for link proposals.

| Project | Contract role | ERP | Files |
|---|---|---|---|
| main | contractor | SAP S/4HANA | 6 P6 updates (40 activities, 2 planted delays and the series' own critical-path switch); an Aconex register of 24 mails with a zip of their PDFs (4 planted triggers, 2 of them notices); 3 Unifier change orders; a CJI3 export (title rows, decimal comma, 12 lines over 7 WBS elements) |
| developer | employer | Oracle Fusion | 2 P6 updates (12 activities); a Fusion actuals export |
| b1 | contractor | SAP Business One | one project-lines export for a period |

For every file the truth table gives the expected counts (imported, updated, unchanged, skipped,
unmapped) and the source-specific extras (relationships, WBS rows, assignments, linked
attachments). The expected links are planted by name, not worked out with the product's rules:
elements called after an activity code, a WBS code shared by ten activities, an element whose
name equals an activity's name, a pair that only the model can see (`Excavation works` and
`Earthworks excavation`), a Unifier record naming an Aconex mail, a mail subject naming a record,
and a change order whose cost code is an element.

## Output and exit codes

The run prints each import against its expected counts, the number of schedule updates found,
and the precision and recall of the links per kind and basis (`all` is any basis). With `fake`
the model's pair is expected but not asked for, so its recall reads 0%.

- Exit 1 only when an import does not end `done`, its counts differ from the truth table, or the
  number of schedule updates differs. Link scores are reported, not gated: a person confirms
  every link.
- Exit 2 for a configuration error (no API key for `claude`, a bad case file).

## Checking a profile against a real file (no database)

    uv run python -m evals.pmo.check_profile <profile_key> <file> [--sheet NAME] [--encoding E]

Prints the header row found, the mapping Bina would propose, the required fields that no column
was found for, and the first 20 rows that cannot be read, each with its reason. It passes (exit
0) when the header is found, no required field is missing and no row is skipped.

## Owner hand-off: finishing the draft profiles with real samples

Every profile in `app/pmo/sources/profiles/` is `status: draft` until it has been tried on a real
export. Real samples never go into git or the repo: keep them in
`D:\dev\bina-private-evals\pmo\`. Put there, anonymised:

1. one export per ERP the first customers use: SAP S/4HANA (CJI3 actuals, CJI5 commitments, the
   budget report), Oracle Fusion (actuals, commitments, budgets, billing) and SAP Business One
   (project lines, budgets, commitments);
2. one P6 update series (at least two `.xer` files of one project, or the same as P6 XML);
3. one Aconex mail register (CSV or XLSX), with a few of its PDFs in a zip if possible;
4. one Unifier business-process export (change orders or variations).

Then, for each file:

1. `uv run python -m evals.pmo.check_profile <profile_key> <file>`. Fix the profile's header
   aliases, date formats, decimal sign or value maps until it passes.
2. Write a case file next to the samples (see `--cases-dir` in `run.py`) with the counts you
   expect, set `verified_by`, and run `python -m evals.pmo.run --backend fake --cases-dir ...`.
   A case file without `verified_by` is a draft and is listed, not run.
3. Once the profile passes on a real file and the counts match, change its `status:` to
   `verified`. The "Draft — verify with a real file" badge then goes away.

The run prints counts and codes, never the contents of a sample. `check_profile` is different:
it prints cell values (skip details, unmapped values). Run it only in your own terminal, and
never paste its output on a private sample into a chat, a ticket or a commit.
