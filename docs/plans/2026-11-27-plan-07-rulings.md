# Plan 07 rulings

Decisions the controller made while building Plan 07 (redesign in the Dar CRM style), in the
order they were made. Each line says what was decided, why, and what it costs if it is wrong.
The owner reviews this list and reverses anything they disagree with.

## Owner decisions still open

| # | Question | Where it stands today |
|---|---|---|
| O1 | Should read-only viewers be able to open the Cost tool? | **Decided 2026-11-27: no.** The Cost tool is hidden from viewers and the cost data calls refuse them (403, logged). They keep schedule figures; the earned-value call gives them SPI without money. Import column-mapping previews, which can hold raw cost rows, go only to people who may upload. |
| O2 | Should `/contracts/[id]/register` and `/notices?project=` redirect to project addresses? | They keep working without a redirect. In-app links already use the project addresses. |
| O3 | Dark mode | Colour values exist; nothing in the app switches it on, as before this work. |

## Setup

- Work in place on branch `redesign-dar`, no separate working copy. The test runner and the installed packages are tied to `D:/dev/ai-construction`. Cost: a branch switch if PR #4 needs a fix.
- The "no removed colour name" test matches Tailwind utilities only, so unrelated words do not trip it.
- The old company overview page was moved to `/portfolio` with `git mv` in Task 5; Task 8 then replaced its content.
- Redirect rules list the specific addresses before the catch-all.
- Task 6 kept the old sidebar compiling with a minimal edit; Task 7 deleted it.
- Until Task 8, the home address highlighted Deadlines.
- Tasks 10 and 11 were allowed to commit per screen.

## Access and data (Tasks 1, 2, 12)

- A viewer's earned value also loses the budget total, earned value and planned value, not only actual cost and CPI. The design hides cost figures and budget from viewers. Cost: a viewer's earned-value panel shows SPI only.
- The portfolio table's "other side's notices" is the count of notices received from the other side.
- "Waiting on you" is our deadlines overdue or due within 30 days, plus mail awaiting our reply, plus change records not approved.
- The per-project earned value and cost amounts now run through the same batched queries as the portfolio table, so each rule is written once. Cost: none measured; the per-project call uses one statement fewer.
- The old `GET /overview/portfolio` cards endpoint was deleted. Nothing called it, and this branch had opened it to all readers.
- `PortfolioRow` gained `has_schedule`, so "No schedule imported" is said only when true.

## Colours and the shared parts (Tasks 3, 4, 11)

- Text on a blue fill is white (5.7:1). Dark text on blue was 2.8:1.
- Status colours used as text take darker shades (`on-red`, `on-amber`, `on-green`). Solid coral badges with white text became dark red with white text. Coral, amber and green remain for borders, dots and fills without text. Cost: status text is slightly darker than in Dar CRM.
- Parked: blue text on dark-mode surfaces is 2.8:1. Dark mode cannot be reached in the app, so it was left.
- Tool tile figures and icons use dark shades; the accent colour stays on the 4-px edge and the chip tint. A dark teal `#0b6b62` was added for this. Cost: tiles are slightly less colourful than the mockup.
- The banner gradient ends in a darker teal (`#0e7f8f`, was `#12b5a6`) and mirrors in Arabic; banner text is full white; figure chips are dark-translucent. White on the lighter teal was 2.6:1.
- Grey pill text darkened to `#4f6470`.
- The segmented control supports arrow keys; the KPI card lifts on hover only when it is a link; avatars carry an accessible name; a blank index is neutral; the icon package is pinned to an exact version.
- The red error border on a form field appears only when the field has an error. A pristine required field must not look like an error.
- "One main (brass) action" means per form or card, not per page. The Links bulk bar's Confirm is the dark confirm style.
- Cards can render as named sections; empty lists use the shared empty-state part.
- The shared field classes lost `outline-none`, which made the keyboard focus outline invisible under Tailwind 4.

## Addresses and menu (Tasks 5, 6, 7)

- The Register and Letters tabs of the Contract screen show only with the notices module; without it the screen shows Documents only. Cost: none; those tabs would have answered "not licensed".
- `/projects/:id` redirects to the project's Overview and keeps the query string.
- The old PMO project picker page was deleted; All projects replaces it, with the Role column restored in Task 11.
- Recent projects in the side menu have no status dot. The menu has no status data and must not fetch it on every page.
- The notifications bell was removed from the top bar; it did nothing.
- The old project dropdown was deleted; the breadcrumb switcher replaces it. The Deadlines filter never depended on it.
- The user chip shows name and role with no menu. The app has no sign-out today, and none was added.
- A read-only `getProfile()` was added to the sign-in code to show the user's name. It returns name and email only.
- The brand shows the product name only; no company name is available without a new data call.
- Tenders and Quotes left the side menu; they stay reachable from "Coming next".

## Portfolio and project Overview (Tasks 8, 9, final)

- One schedule status rule for both screens. Tone: red if days late is above zero or the index is below 0.95; amber for 0.95–0.99; green only when the index is 1.00 or above and the project is known not to be late. Words: "N days late", "behind plan", "slightly behind plan", "on time". A red or amber index never reads "on time". Cost: the banner now says "45 days late" where the mockup said "45 days behind schedule".
- The overdue days badge shows the count without a minus sign; the sentence beside it says "Overdue by N days".
- The menu highlights nothing on the home address until the project list has loaded.
- The banner shows the project code and role. The mockup's contractor name and contract form are not available on this screen.
- A schedule with no earned value yet reads "Schedule imported · no earned value yet". A cost block with no CPI reads "No CPI yet".
- The Settings tile shows the short role name.
- The Overview's details block leaves out anything a viewer or the licence does not allow, with no "not licensed" placeholder.
- No Export report button; the old overview had none.

## List-and-detail screens (Task 10, final)

- Correspondence and Change records keep one search box, their existing server search.
- The list search text, filters and page number live in the address, so they survive choosing an item and can be shared.
- After an action on a deadline, follow-up proposals show in one place (the details), the list reloads, and the shown deadline is pinned so a reload cannot swap it.
- On a deadline's own address the "Needs confirmation" group starts collapsed, so a reminder link lands on its deadline.
- A Change records link to a record that is not on the current page shows a notice, not another record.
- The first item shown by default is highlighted visually but is not announced as the current item.
- A failed reload keeps the last list on screen.
- Filter forms follow Back and Forward, and keep keyboard focus after Apply and Clear.

## Speed and motion (Task 12)

- The content area morph is 180 ms; the browser default was 250 ms.
- One navigation watcher in the shell; links do not each watch the address.
- No transition when the target is the current page, or when a link asks to replace history, keep scroll or change language.
- The speed check warms each screen before timing it. Budgets unchanged.
- The query-count guard runs with the normal test suite; the 20-project timing test stays in the slow group.

## Final review

- The one regression introduced by the final fix round (filter forms losing focus on Apply) was fixed straight away with the same builder, and the controller checked it. The process normally allows one fix round only. Cost: that small change had no separate reviewer.
