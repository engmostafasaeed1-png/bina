# AI project status summary: design

Date: 2026-12-09. Status: confirmed by the user. Pilot bundle item 1 (LADUN).

## What it is

On a project's overview page, a user with decide rights presses **Write status summary**. A
worker job sends the project's figures (the ones `get_project_overview` already computes) to
the model once, and stores an executive narrative in English and Arabic. Every summary is kept
with its date; earlier ones can be opened again. Printing or saving as PDF uses the browser's
print. Target cost: one model call, about 3k input tokens.

Not in this version: scheduled weekly emails, week-on-week comparison.

## Sections

| Key | Content | Written by |
|---|---|---|
| `headline` | Status label (on track / at risk / late / not available) and one reason | label: code; reason: model |
| `schedule_cost` | SPI, CPI, forecast finish against baseline finish, days late | model |
| `contract` | Our notices overdue and due within 7 and 30 days; their notices received and late; letters awaiting reply and overdue | model |
| `changes` | Change records by status, approved count, approved value per currency. Records carry no time effect: the section says time effect is not recorded | model |
| `decisions` | 0 to 5 items, each naming the figure key it rests on | model |
| `freshness` | The date of each source (schedule data date, last import per source, cost snapshot dates) | code only |

A section whose figures are missing (module not licensed, no schedule, no records) is set by
code to "Not available." / "غير متاح." whatever the model wrote. The model is told to return
`null` for it and never to guess.

## Headline rule (code, constants in `figures.py`)

- `not_available`: no schedule figures (no update imported, or PMO not licensed).
- `late`: days late > 0 (latest forecast finish after baseline finish).
- `at_risk`: SPI < 0.95, or CPI < 0.95, or any of our notices overdue, or any letter overdue.
- `on_track`: otherwise.

The rule's reasons travel in the figures (`status.because`) so the model explains, not decides.

## Numbers check

Every number in the English and Arabic text (Western or Arabic-Indic digits, `,` `٬` thousands,
`.` `٫` decimals) must equal a number in the stored figures, or that number rounded to the same
count of decimals (0 to 2) as written. Dates in the figures count as their year, month and day.
Each decision must name a figure key that exists. Any miss sets `needs_review` and lists the
unmatched numbers; the summary is still stored and shown with a "Needs review" mark.

## Permissions and audit

- View (list and open): `CAN_READ`. A reader who does not see cost (`sees_cost` false) gets the
  label, dates and freshness, with the narrative withheld (`withheld: true`), because the text
  carries CPI and change values.
- Write: `CAN_DECIDE`. Licence: the overview's gate (pmo or notices). One summary at a time per
  project: 409 `summary_in_progress`.
- Audit: `overview.status_summary_requested` (user) and `overview.status_summary_written`
  (worker; ids, label, `needs_review`, no text).

## Storage

Table `project_status_summaries` (migration `0043`, down_revision `0042_escrow_line_draw_unique`),
RLS per company: status (queued, running, done, failed, skipped), error code, requester, times,
headline label, sections JSON, figures JSON, unmatched numbers, `needs_review`, model, provider.
Job kind `status_summary` (`job.ref_id` = summary id), AI task `status_summary` routed as
`drafting`. When the company has no usable AI the job ends skipped and the row says so.

A parallel PMO Agent branch may also take 0043: whichever PR merges second renumbers.
