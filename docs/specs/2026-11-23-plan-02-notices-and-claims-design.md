# Plan 02 — Notices and Claims Engine — Design

Date: 2026-11-23 · Status: APPROVED by owner 2026-11-23 · Parent: `docs/specs/2026-11-22-ai-construction-platform-design.md` (Phase 1 item 3)

## 1. Intent and why

A main contractor loses money when a contractual notice is sent late or not at all: a missed FIDIC 20.2 claim notice can bar the whole claim. Plan 02 makes sure a contracts person never misses one. Bina reads the signed contract to learn every notice duty, reads the letters the project uploads to spot events that start a notice clock, counts each confirmed clock down in Hijri and Gregorian dates, reminds the owner by email, and drafts the notice letter. People decide everything; Bina suggests and reminds.

It works from the contractor's side (parent design §8): notices **we must send**, claims **we can make**, and notices **we receive** and must answer.

## 2. Goals, non-goals, anti-goals

**Goals**
- A **notice register** per contract, extracted by AI from the actual signed (often amended) contract, each entry cited to its page, confirmed by a contracts manager.
- **Event detection** on uploaded letters, instructions and minutes: possible triggering events and received notices needing a reply, each cited, each confirmed or dismissed by a person.
- **Deadlines** home screen: confirmed clocks counted down in days, Hijri + Gregorian, coloured by urgency (parent §6-UX colours and rules).
- **Email reminders** to the item owner and the contracts lead at 14, 7, 3, 1 days before and on the day it becomes overdue.
- **Draft notice letters** (Arabic or English) citing clause, event and date, edited by a person and sent outside Bina.
- **User roles** enforced (parked from Plan 01).
- Accuracy measured: target ≥95% recall of notice clauses (parent §8a), measured on real owner-supplied contracts once their answer keys are verified.

**Non-goals (this plan)**
- Email intake (Plan 07); letters arrive only by upload.
- ERP money at stake on items (Plan 04).
- Sending notices from Bina, or any write to an external system.
- OCR of scanned letters beyond what Claude reads from the PDF directly (Plan 07).
- Claim quantification (cost/time amounts).

**Anti-goals (failure even if it works)**
- A clock that starts or stops without a person confirming it.
- A finding without a page citation.
- A reminder email that contains contract text or letter content.
- A duplicate reminder, or a silently skipped one.
- A deadline date the user can't check against the clause (the calculation must be shown).

## 3. Constraints

- Builds on Plan 01: documents upload and storage, tenant isolation by row-level security, audit log, AI gateway (`app/ai/gateway.py`, Claude `claude-opus-5-5` with citations), Keycloak sign-in, Next.js EN/AR RTL UI.
- All AI calls through the gateway; the fake backend must cover every new AI call so CI runs without a key.
- Runs identically in SaaS and on-premise: no new cloud-only service.
- Real test documents stay outside git, in `D:\dev\bina-private-evals\` (contracts/, letters/).

## 4. Approaches considered

**Event source (owner decision: B)**
| | Approach | Trade-off |
|---|---|---|
| A | Contract register only; people log events by hand | Smaller, safer; little more than a smart spreadsheet |
| **B** | **Register plus AI reading of uploaded letters** | **Catches events nobody noticed — the money-saving part; needs a person to confirm each flag** |

**After a clock starts (owner decision: both)** — email reminders and draft notice letters, rather than on-screen countdown only.

**Background running (owner decision: A)**
| | Approach | Trade-off |
|---|---|---|
| **A** | **Database worker: deadlines and jobs are rows in PostgreSQL; one worker process polls, sends due reminders, runs AI reading jobs** | **No new system, same everywhere; we write retry/locking ourselves** |
| B | Temporal | Built for durable timers and approvals, but a whole extra system in every edition; deferred until approvals grow complex |
| C | Celery + Redis | Adds Redis and still needs a deadline table; no gain over A |

## 5. Decided by the owner

1. Events come from the contract register **and** AI reading of uploaded letters (§4).
2. Email reminders **and** draft notice letters.
3. Database worker, not Temporal.
4. Owner will supply real contracts and letters for the accuracy test.
5. Draft letters download as Word files (`.docx`), Arabic right-to-left done properly.

## 6. Claude's calls (owner to check)

**Projects and contracts** (added after the builder check)
- New **project** and **contract** records; the top-bar project switcher becomes real. A project has one or more contracts (main contract first; subcontracts later).
- A contract is a **set of documents** with a role each: General Conditions, Particular Conditions, Appendix/Contract Data, other. Extraction reads them together; Particular Conditions override General Conditions clause by clause, and the register shows which document each duty comes from.
- If the General Conditions are not uploaded, Bina extracts from what is there, marks duties that rely only on the form checklist as "standard clause — General Conditions not uploaded", and shows a banner asking for them. It never invents clause wording.
- Letters are uploaded into a project and linked to its main contract by default; the uploader can pick another contract of that project.

**Data and flow**
- **Notice duty** (register entry): clause number and title, kind (`notice_to_send` · `claim` · `reply_to_received`), trigger in plain words, period (number + unit: calendar days, working days, months), whose awareness starts it (e.g. "became aware or should have become aware"), from → to party, consequence if late (e.g. time bar), citation, status (`proposed` → `confirmed` / `rejected`), and an optional legal note.
- **Possible event** (from a letter): the letter and page, what happened, its date, the duty it matches, AI confidence in words, status (`proposed` → `confirmed` / `dismissed` with a required reason). Dismissals are logged and exported to the test set (parent §6-UX).
- **Clock**: created only when a person confirms an event. Holds start date (editable, with reason), computed due date, owner, status (`running` → `sent` with date and attached signed copy / `withdrawn` with reason). The due-date calculation is shown in words ("event 3 Mar 2027 + 28 calendar days = 31 Mar 2027").
- **Chained duties.** A duty can name its follow-on duties (e.g. FIDIC 2017 20.2: 28-day notice → 84-day fully detailed claim → monthly updates; the Engineer's response periods as duties *we receive* answers to). When a clock is marked sent, Bina **proposes** the follow-on clocks with start date = the sent date (or the clause's own start), and a contracts manager confirms them. Nothing starts automatically.
- A person can also log an event by hand against a duty (no letter).
- Re-uploading or amending a contract proposes a new register version; confirmed duties are not changed silently.

**Dates**
- Hijri uses the Umm al-Qura calendar (official in KSA). Dates entered in either calendar are stored as Gregorian dates; both are shown everywhere.
- Periods count calendar days unless the clause says otherwise. Working days and public holidays: a per-tenant weekend setting (default Fri–Sat for KSA) and a holiday list the admin maintains; no built-in holiday feed in this plan.
- Due date that falls on a non-working day: shown as is, with a warning; the clause decides, not Bina.
- **Months.** A period in months carries its calendar: Hijri months when the clause or the contract's dates are Hijri (common in Saudi government contracts), Gregorian otherwise. Extraction proposes the calendar, the contracts manager confirms it with the duty. Month-end rule: same day number in the target month, or the last day if that month is shorter. Every calculation is shown in words in both calendars.
- **Time zone.** Per tenant, default Asia/Riyadh. A deadline is the end of its due day in that zone.

**Contract forms**
- First: FIDIC 1999 and 2017 (Red/Yellow/Silver) and the Saudi government public-works contract. A built-in **checklist** per form lists the notice clauses a standard contract has; after extraction Bina shows which checklist items were not found, so a deleted or renumbered clause gets a human look. Checklists are written in our own words (no FIDIC text copied).
- UAE and Egypt forms only if time allows; otherwise next plan. Contracts under UAE law carry a note that local law may soften time bars (parent §8).

**AI**
- Register extraction: one Claude call per contract over the whole PDF with citations and structured output; large contracts may be split by page range, merged, and de-duplicated by clause number.
- Letter reading: one call per letter, with the confirmed register in the prompt.
- Letter drafting: one call per draft, given the duty, the event and the cited pages; output marked "Draft — not sent".
- **Letter format (owner decision): Word file.** The draft is edited in Bina, then downloaded as `.docx` with correct right-to-left layout for Arabic. Arabic-governed contracts get an Arabic draft with an optional English version; English-governed contracts the reverse. A per-tenant letterhead template (`.docx` uploaded by an admin) is used when present, otherwise a plain layout with reference, date (both calendars), addressee, subject, clause reference and body. The Word file carries a "Draft" watermark until the letter is marked sent. Bina never sends it.
- All three run as jobs in the worker, so the user gets a "reading…" status instead of a 10-minute request (the same worker can later run Plan 01 document questions in the background; moving them is not part of this plan).

**Worker and email**
- Jobs and reminders are rows; workers claim them with `FOR UPDATE SKIP LOCKED`, retry with backoff, and record each attempt. A unique key (clock, reminder step) makes a second send impossible.
- The worker sets the tenant scope per job, so row-level security still applies.
- Email via SMTP. Development uses a local test mailbox (Mailpit in Docker Compose); production uses the customer's or company's mail server. Reminder body: item title, due date (both calendars), days left, owner, and a link — no contract or letter text.
- Reminder steps: 14, 7, 3, 1 days before, and the overdue day, sent at 08:00 tenant time. Recipients: the clock's owner and every contracts manager in the tenant.
- **Steps already past.** When a clock is confirmed (or its start date edited) after some steps have passed, those steps are recorded as "skipped — clock started after this step" and one immediate "new deadline" email goes out instead. Every step ends up either sent or skipped with a reason; none is silent. Editing a start date recomputes only unsent steps; withdrawing a clock cancels its unsent steps, and reopening proposes a fresh schedule.
- **Users.** Users stay in Keycloak; Bina does not build user-management screens in this plan. The worker reads each tenant's users and roles through a read-only Keycloak service account (owner picker, recipient lists), cached briefly. Admins add users and assign roles in the Keycloak console. A clock owner need not have signed in to Bina yet.

**Roles** (Keycloak realm roles, checked in the API)
| Role | Can |
|---|---|
| `admin` | manage users, weekend and holiday settings; everything below |
| `contracts_manager` | confirm/reject duties and events, start/stop clocks, edit and mark letters sent |
| `project_user` | upload documents, log possible events (as proposed), see everything in their tenant |
| `viewer` | read only |

**Accuracy**
- Test sets: (1) synthetic contracts and letters Claude writes, in git, for CI and plumbing; (2) the owner's real documents in `D:\dev\bina-private-evals\`, never in git.
- Answer keys for real documents: Claude drafts the list of notice clauses, the owner's contracts/QS person checks and corrects it line by line; only corrected keys are scored.
- Measured: recall and precision of notice duties per contract; recall of triggering events per letter; due-date correctness. Target ≥95% duty recall before pilots rely on it.
- **Not a gate for finishing this plan.** The plan is done when the measurement runs on the synthetic set and reports on whatever real answer keys are verified by then. The ≥95% bar gates pilots relying on the feature, not merging the code. Results are recorded in `backend/evals/README.md`, as in Plan 01.
- **Checklists are "unverified" until reviewed.** Claude writes the per-form checklists; they show as unverified in the app until the owner's contracts/QS person signs each one off. That review, and the answer-key review, are hand-offs to the owner, not tasks that block the build.

**Screens**
- **Deadlines** (home): running clocks by days left, both calendars, urgency colour and words, hazard edge on ≤7 days.
- **Contracts → Notice register**: proposed/confirmed duties with citations, the checklist "not found" list, confirm/reject.
- **Letters**: upload, reading status, proposed events with citations, confirm/dismiss.
- **Clock detail** (tabs: General, Evidence, Letter draft, History).

## 7. Left to the builder

Table and API design, prompt wording, page-splitting thresholds, worker poll interval, retry limits, which Hijri conversion library, screen layout details within parent §6-UX, and how tasks are split across the plan.
