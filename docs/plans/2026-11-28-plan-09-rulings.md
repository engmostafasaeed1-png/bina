# Plan 09 rulings

These are the decisions the controller made while building Plan 09 (screen dashboards and filters), in the order they were made. Each line says what was decided, why, and what it costs if it is wrong. The owner reviews this list and reverses anything they disagree with.

## Setup

- Work in place on branch `dashboards-filters`, cut from `main` at 9b1e20a, with no separate working copy. The Docker test runner and `node_modules` are tied to `D:/dev/ai-construction`. Cost: none, unless another session edits this checkout.

## Shared pieces (Task 1)

- `SummaryStrip` formats numbers itself with Latin digits (`u-nu-latn`). The plan's Arabic-digits test would have passed whatever the code did, so it now asserts exactly "1,234". Cost: a formatting change in one place.

## Portfolio and Projects (Tasks 2–3)

- Projects cards for the test fixture read 6/4/2/1. The plan's "6/3/2/1" was wrong, because late projects are a subset of the others. Cost: none.
- Every Portfolio card filter is kept in the address: `attention` takes all, attention, week, behind or over. Cost: none.
- The role filter on Portfolio and Projects takes contractor or developer. Developer means employer or employer's agent, and the role cards can be clicked. Cost: you cannot filter employer and employer's agent separately.
- Portfolio's "Deadlines this week" counts deadlines, as the spec says, with an "in N projects" hint. Clicking it lists projects. Cost: on this one card the number differs from the row count.

## Deadlines (Task 4)

- The screen has no ours/theirs switch, so the cards count our deadlines and match the "Our deadlines" list. Cost: none.
- The due band, failed, date and search filters narrow every group on the screen. A due band therefore hides the other side's notices, which have no countdown. Cost: a user may wonder where those notices went; "Clear filters" brings them back.

## Documents (Task 5)

- The document list already returned the upload date, so no backend change was needed. A regression test pins it. Cost: none.
- Document dates use the browser's day, while Imports and Correspondence use the company's day. Cost: up to one day's difference near midnight, for users outside the company's time zone.

## Correspondence and Change records (Tasks 6–7)

- Correspondence keeps its apply-on-submit filter form. Every address value is now checked against the same rules as the other screens. Cost: none seen.
- A card sets its own filters and clears the other cards' filters, so the list always matches the card. Cost: clicking a card drops a direction or date you set by hand.
- "Approved" is worked out with an ASCII-only rule. Python and the database apply it the same way before lower-casing, so they agree whatever the database locale is. Non-ASCII characters count as separators. Cost: a status written only in Arabic is never counted as approved, as before.
- The Change records "Open" card uses its own address key, `open=1`. `status` is always an exact match on the exported status. The reason: Unifier often exports a real status called "Open". Cost: this replaces the spec's `status=open` wording.

## Imports (Task 8)

- The imports summary takes an optional date range, which narrows only the "failed" count. This keeps that card equal to its list. Cost: none.
- The status filter uses the status the screen shows, not the stored one, and is applied in Python. Cost: a project with a very long import history reads it all when this filter is on.
- A new public `clocks.company_today` replaces a private helper that two modules imported. Cost: none.

## Process

- Tasks 9+10 and 11+12 were built in pairs, with one review each, because they are small and of the same shape. Cost: a larger review diff.
- Shared code was not de-duplicated: day arithmetic, role/search scoping, and the summary-fetch and card logic on Correspondence and Change records. This is left for after merge. Cost: some copied code for now.

## Test notes

- The two demo tests that fail locally (`test_seed_twice_refuses_reset_is_idempotent`, `test_wipe_refuses_the_platform_and_demo_tenants`) fail because the dev DB keeps the demo company. That is expected.
- Import-job tests sometimes failed when the e2e worker container was running. The worker shares the test database and picks up the tests' import jobs. The full backend run was done with the e2e containers stopped.

## Owner review

- 2026-11-28: the owner approved every ruling above as written. None is reversed.
