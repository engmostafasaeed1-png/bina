# Release notes for the platform owner

Things to know when you upgrade. The newest release comes first.

## AI project status summary

A new card on a project's Overview page that writes a short status summary of the project in English and Arabic, side by side. It is built from the figures the Overview already shows (schedule, cost, contract deadlines, change records); no figure is recomputed. The summary has a headline label (on track, at risk, late, or not available), a section each for schedule and cost, contract and changes, the decisions to take, and where each figure comes from. The user can print it from the browser.

### Upgrade and licence

- **Run the database upgrade on deploy.** One migration is new: `0043_status_summaries`.
- **No new licence key.** The card follows the Overview's licence gate: a section whose module the company does not have reads "Not available."
- **New job kind `status_summary`.** It runs when `pmo` or `notices_claims` is licensed. It goes through the existing AI gateway, so each summary counts toward the company's AI spend cap.

### Who can use it

- **Write:** contracts managers and admins ("Write status summary"). One summary at a time per project; a second request while one is being written is refused. Writing needs `pmo` or `notices_claims` to be licensed; a dropped module that is still readable can open earlier summaries but cannot write a new one (403 `module_not_licensed`).
- **Read:** every reader role. A viewer without the cost role sees the label and dates only (and not the cost sources in the list of where the figures come from); the text is withheld because it may quote cost figures.

### How it checks itself

- **Numbers check.** Every number in the written text is compared with the figures it was built from (Arabic digits and separators included). The check covers values and whole dates: a date must be written as `YYYY-MM-DD` and equal a date in the figures, and a loose year, month or day does not match a date. A count written as a whole number must equal its figure; only a value written with 1 or 2 decimals may be a rounded figure. A number or figure key that matches nothing marks the summary "Needs review" and is listed on the card as "Unmatched figures". The project name is not sent to the model.
- **Print via the browser.** "Print" opens the browser's print dialog; the open summary prints alone, without the rest of the page or the portal frame.

## Price escalation

A new module that works out price escalation on a project's contract with a FIDIC-style formula: a fixed portion plus weighted price indices, each compared with its value in the base month. For every payment period it shows the price factor, the adjustment, the running total and the effect of a threshold or a cap. On a developer project (contract role `employer`) the wording is "exposure"; on a contractor project it is "claimable".

### Upgrade and licence

- **Run the database upgrade on deploy.** One migration is new: `0041_price_escalation`.
- **New licence key: `price_escalation`.** Add it to a customer's licence to switch the module on (see `docs/operations/licensing.md`).
- **It is sold alone.** It does not need `pmo`. With `pmo` as well, the payment periods can be pre-filled from the project's cost lines (a proposal the user checks and saves). With `notices_claims` as well, the screen links to the project's claims (the contract's claims tab on a developer project, meaning the employer or its agent, the deadlines on a contractor project).
- **New job kind `escalation_suggest`** (the optional AI suggestion of the formula from a pasted clause; needs `price_escalation`). It goes through the existing AI gateway. There is no new import kind.

### What the module does

- A library of index series per company (name in English and Arabic, country, source, unit), each with monthly values marked provisional or final. A provisional value that is later replaced by a final one keeps the old figure, so a period shows how much its adjustment changed.
- Per project: contract value, completion date, base month, optional lag, fixed portion, weights, an optional threshold (full or excess) and an optional cap on the total adjustment.
- Results per period, a forecast to completion, warnings (threshold crossed, index value missing, cap near), a CSV export, and values or periods uploaded from CSV.
- Only the FIDIC-style formula is supported. There is no other formula type.

### Known limits

- **Index values are entered by the customer, from the official source.** There is no external feed: values are typed or uploaded as CSV. The catalogue only lists common series and where they are published; its names are to be verified against the official source before a customer relies on them. The product states no law or contract requirement, and no value in it is official.
- **The demo company's index values are demo figures.** The series are named "demo values — not official" and exist only in the demo company.
- **Suggest needs the setup saved first.** The AI suggestion reads the pasted clause and proposes a formula for a project that already has a saved setup.
- **A new clause pasted while a suggestion is running is not saved.** The running suggestion finishes for the clause it started with; paste the new clause again afterwards.
- **Arabic wording is to be reviewed.** The Arabic screen text and export labels were written for this release and have not yet been reviewed by a native speaker.

## Off-plan escrow (Saudi Wafi)

A new module for developers: it tracks an escrow account for an off-plan project, from sales and collections to the draws that ask for money to be released. It shows and works only on projects whose contract role is `employer`.

### Upgrade and licence

- **Run the database upgrade on deploy.** Three migrations are new: `0038_escrow`, `0039_escrow_report_job` and `0040_escrow_money`.
- **New licence key: `offplan_escrow`.** Add it to a customer's licence to switch the module on (see `docs/operations/licensing.md`).
- **It is sold alone.** It does not need `pmo`. A company with `offplan_escrow` only gets the escrow screens and nothing else of PMO. It can open the Portfolio, which shows its escrow column; the PMO and notices figures there show as not licensed.
- **P6 import works with either licence.** The P6 schedule import (`p6_xer`, `p6_xml`) and its `pmo_import` job are allowed with `pmo` or `offplan_escrow`. Every other PMO import kind and every other PMO screen still needs `pmo`. A company with `pmo` only cannot use the escrow screens.
- **New job kind `escrow_report`** (the AI report text of a draw; needs `offplan_escrow`) and **new PMO import kind `escrow`**, with three profiles: `escrow_units`, `escrow_payments`, `escrow_statement`.

### Wafi release rules are not built in

The product does not state any Wafi rule. Stage thresholds and release shares come only from each project's setup. Confirm them against the project's escrow agreement and the regulator's rules, project by project. Schedule progress is shown as "expected"; only certified progress decides whether a stage is reached.

### Warnings and their defaults

The account has three warnings. Each value is per account and can be changed in the project's escrow setup.

- **Draw waiting:** a submitted draw that has waited more than **30 days**.
- **Sales ahead:** sales ahead of certified progress by more than **20 points**.
- **Balance:** the bank balance differs from the expected balance (collected less released) by more than the tolerance, which is the larger of **0.5%** of the expected balance and **SAR 10,000**. Both are taken at the date of the last bank line. A release counts from the posting date of the bank line it is matched to (or, until it is matched, from the time the draw was marked paid), so match the release lines to their draws.

### The draw pack and the AI report

A draw can be downloaded as a ZIP: the report in English and in Arabic, the certificates, the evidence, and an amounts annex when the account has money data (the import in step 2). The annex shows what paid draws had released by the draw's date (as the overview counts it), what was approved but not yet paid on its own row, and the expected balance. A pack whose files together are larger than **200 MB** is refused with a clear message: attach fewer or smaller files. The report's progress paragraph goes through the existing AI gateway, like every other AI job. With no AI provider the pack still works: it uses template text.

### Buyer data: what the product keeps, and what you must tell customers

The product does not store buyer names, national IDs, phones, emails or IBANs. A unit or a payment carries only an optional `buyer_ref`. The bank account is kept as its last 4 digits only.

- **Only mapped columns are kept.** The importer reads the columns the user mapped. A buyer name or ID in any other column is never stored.
- **The uploaded file is deleted when the import ends:** done, refused, failed, or skipped because the licence lapsed. If the worker crashes, a worker sweep ends the dead import and deletes its file, usually within about 15 minutes of the job being declared dead. Only the file's `sha256` stays, to spot duplicates.
- **A file waiting for its column mapping is deleted after 7 days.** If nobody confirms the columns within 7 days of the import stopping to ask, the sweep fails the import (`mapping_expired`) and deletes the file. The user uploads it again.
- **Descriptions of money coming in are not kept.** On a bank statement, a line of money in is stored with an empty description, because the bank usually writes the payer's name there. Lines of money out keep their description.

The product cannot detect two things. Tell customers plainly:

1. **Do not map a column that holds names to any field.** Not to `buyer_ref`, and not to any other field (a reference, a unit type, a description): whatever is mapped is stored. `buyer_ref` must be an opaque code (for example a customer number), never a name.
2. **Descriptions of money going out are stored as the bank wrote them.** If the bank puts a person's name in the description of a payment out (a refund to a buyer, for example), that name is stored. The customer should ask the bank for statements without such names, or accept that they are kept.

### Correcting what was loaded

- **Undo an escrow import.** On the import's page, a contracts manager or admin can undo an escrow import that finished loading. Its payments and bank lines are removed, and the units it created that no later file holds; units it only updated keep their row. A payment or bank line that another loaded file also holds stays, so undoing a cumulative re-export brings the figures back to the earlier file's. The import then shows as undone, and the same file can be loaded again. Undo the payments import first: undoing a units import leaves those units' payments counted in collected.
- **Delete one payment or one bank line.** The payments table and the bank statement table have a delete action per row for a contracts manager or admin. Deleting a bank line also removes its match to a draw.
- **Delete a draft draw, or correct its collected figure.** A draw that is still a draft can be deleted, which frees its stage for a new draw. Its collected amount and date can be changed while it is a draft; the suggested amount is worked out again.
- All of these ask first and are written to the audit trail with ids and counts only.

## Claims review for developer projects

### Providers that are not Claude need a fresh accuracy check

The letter reading now also picks up the claimed days and activity codes from a contractor's claim. The prompts changed, so the prompt version is now **2**: accuracy passes recorded on version 1 no longer count.

- **Who is affected:** a company whose questions, register or letter reading is routed to a provider that is not Claude.
- **What happens:** the AI console shows that provider as needing a check, and the routing cannot be saved to it until it passes.
- **What to do:** in the AI console, run the accuracy check again for that provider (Providers tab), then save the routing. Claude needs no check.

## Tender Agent (first release with the Agent)

### The Agent's routing starts as a copy of "Reading documents"

The upgrade adds three AI jobs: **Agent — reasoning** (`agent`), **Agent — quick steps**
(`agent_fast`) and **Agent — second opinion** (`agent_review`). Each one starts with the same
providers as **Reading documents**.

The reasoning job calls tools. A provider that is not Claude may do it only after it has passed the **tools check**.

- **When Reading documents uses a provider that is not Claude**, and that provider has not passed the tools check, the AI console refuses to save the routing. It shows "Needs a tools check" on the Agent — reasoning row.
- **What to do:** in the AI console, either:
  - set Agent — reasoning to Claude; or
  - run the tools check for that provider on the Providers tab, then save.
- **The other two Agent jobs** (quick steps and second opinion) call no tools, so they need no tools check.

### The tools check is not counted in the monthly spend cap

The tools check (Providers tab, "Run tools check") makes a few small model calls. They are not recorded in AI usage, so the monthly cap does not count them. In the code, this is `app/ai/tools_check.py` and `app/platform/ai_tools_check_api.py`.

- **Who can run it:** only you, the platform owner, and only after you confirm the estimated cost on screen.
- **How long it takes:** up to 120 seconds; after that it stops, saves nothing and says the provider did not answer in time. While it runs, the same server process will not start a second check of the same provider.
- **How much it costs:** a few cents per run, at the provider's own prices.

### Calls that time out are now counted

Sometimes a model call times out or is cut off before the provider reports its token use. Such a call is now recorded with an estimate of what was sent and received, not as zero tokens. The estimate errs high, so the monthly cap may stop a little early, never late. The estimate counts:

- every character of the request at 3 characters a token;
- 1,600 tokens for each PDF page sent;
- the answer text received before the cut, at the same rate.

These rows show the outcome "error".
