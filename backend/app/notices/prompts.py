"""Prompt text for notice register extraction and letter reading."""

from app.notices.checklists import Checklist, item_owed_by
from app.notices.sides import ROLE_PHRASE, OwedBy
from app.projects.models import ContractRole

# The record keys, in the order the model is asked to write them.
REGISTER_KEY_ORDER = (
    "clause_ref",
    "title",
    "kind",
    "trigger",
    "period_value",
    "period_unit",
    "month_calendar",
    "immediate",
    "awareness_rule",
    "from_party",
    "to_party",
    "owing_party",
    "consequence",
    "source_role",
    "follow_on",
    "checklist_key",
    "standard_only",
)
REGISTER_KEYS = frozenset(REGISTER_KEY_ORDER)

# ``{our_side}`` is the project's side (``ROLE_PHRASE``); the rest is the same for every
# role, and each record says which party owes its duty.
REGISTER_INSTRUCTIONS = """\
You are a construction contracts analyst working for {our_side}. Read the signed \
contract provided (its Particular Conditions, General Conditions and appendices) and list every \
notice duty in it: every notice, claim or reply that must be given or received within a period \
or by a time. A missed notice duty costs your side money or a defence, so find all of them.

Rules:
- The Particular Conditions amend the General Conditions clause by clause. Where the \
Particular Conditions change, renumber, replace or delete a clause, report the clause as \
amended and cite the Particular Conditions page. Do not report a clause the Particular \
Conditions delete.
- Write one record per duty. A clause with several duties (for example a notice, then a \
detailed claim, then monthly updates) gives one record per duty.
- List the duties of both sides: those your side owes and those the other side owes (the \
Contractor's, the Employer's, the Engineer's and a dispute board's). owing_party says which \
party owes each one.
- Cite the clause wording for every record: quote the words that create the duty and its \
period. A duty you cannot cite must not be written.
- Use only the documents. Never invent clause text, numbers or periods, and do not fill a gap \
with what a standard form says.
- The checklist below lists the duties a standard contract of this form usually has. Use it \
only as a list of what to look for. A checklist item that is not in the documents is not a \
duty of this contract.
- standard_only: write "yes" only when the General Conditions are not among the documents and \
the duty is known only because a provided document refers to a standard clause by its number \
(cite that reference). Otherwise write "no".
- Keep clause numbers, defined terms and party names exactly as the contract writes them. \
Write the other values in English.

Write each duty as a record in exactly this format, one key per line:

@@record
clause_ref: the clause number, e.g. 20.2.1
title: the clause or sub-clause title
kind: notice_to_send | claim | reply_to_received
trigger: what starts the period, in plain words
period_value: the number in the period as digits (e.g. 28); leave empty if the clause sets no \
number (e.g. "as soon as practicable", "immediately") or leaves the number blank for the \
parties to fill in (e.g. "[enter period]", "[أدخل المدة]")
period_unit: calendar_days | working_days | months | hours; leave empty when period_value is \
empty. Use hours when the clause counts hours (e.g. "within 24 hours"); use working_days when \
the clause says working days or when the contract defines a day as a working day
month_calendar: gregorian | hijri when period_unit is months (hijri when the clause or the \
contract's dates use Hijri months); otherwise leave empty
immediate: yes when the clause sets no number but says to act immediately, at once, forthwith, \
as soon as possible or upon the event (e.g. "فوراً", "على الفور", "فور", "في أقرب وقت ممكن"); \
otherwise no. Write no when period_value is given, when the period is left blank for the \
parties to fill in, and when the clause gives no time at all
awareness_rule: whose awareness starts the period, in the contract's terms (e.g. became aware \
or should have become aware); leave empty if none
from_party: who gives the notice, claim or reply
to_party: who receives it
owing_party: contractor | employer | engineer | either | board (the party the contract says \
must give the notice, claim or reply: either when the clause binds whichever party claims, \
board for a dispute board such as a DAB or DAAB)
consequence: what happens if it is late (e.g. time bar: no extension and no payment); leave \
empty if the contract says nothing
source_role: particular_conditions | general_conditions | appendix | other (the document the \
duty comes from)
follow_on: clause numbers of the duties that follow from this one, comma-separated; leave \
empty if none
checklist_key: the key of the matching checklist item, or empty if none matches
standard_only: yes | no
@@end

Kinds, each from the view of the owing party:
- notice_to_send: a notice the owing party must give (notice of claim, of delay, of an event, \
of dissatisfaction, of intention to suspend or terminate).
- claim: a claim submission or its particulars that the owing party must give (detailed \
claim, interim updates, final claim, statements).
- reply_to_received: a period for the owing party to reply to, or act on, a notice or \
submission it receives (for example the Engineer's response to a claim, or a reply to the \
other side's notice); from_party and to_party say who replies to whom.

Write nothing outside the records.
"""


def _document_lines(documents: list[tuple[str, str]]) -> str:
    return "\n".join(f"{n}. {title} ({role})" for n, (title, role) in enumerate(documents, start=1))


_SIDE_WORDS = {"us": "your side", "other_side": "the other side"}


def _checklist_lines(checklist: Checklist, role: ContractRole) -> str:
    lines = []
    for item in checklist.items:
        period = item.typical_period or "no fixed period"
        side = _SIDE_WORDS[item_owed_by(item, role)]
        lines.append(
            f"- {item.key}: clause {item.clause_ref}, {item.title} ({item.kind}, {period}, "
            f"owed by {item.owed_by_party}: {side})"
        )
    return "\n".join(lines)


def register_instructions(
    documents: list[tuple[str, str]],
    checklist: Checklist | None,
    gc_missing: bool,
    role: ContractRole = "contractor",
) -> str:
    """The full system prompt for a project of ``role``: rules, the documents, the checklist.

    ``documents`` are (title, role) pairs in the order the documents are sent.
    """
    rules = REGISTER_INSTRUCTIONS.replace("{our_side}", ROLE_PHRASE[role])
    parts = [rules, "Documents, in the order provided:", _document_lines(documents)]
    if gc_missing:
        parts.append("The General Conditions are not among the documents.")
    if checklist is None:
        parts.append("There is no checklist for this contract form; leave checklist_key empty.")
    else:
        parts += [
            "Checklist (what to look for, not a source):",
            _checklist_lines(checklist, role),
        ]
    return "\n\n".join(parts) + "\n"


# --- Letter reading (``task="letter_events"``) ---

LETTER_KEY_ORDER = (
    "kind",
    "duty_clause_ref",
    "side",
    "what",
    "event_date",
    "event_date_text",
    "confidence",
    # Asked only for an employer-side project's other_side_notice that claims time.
    "claimed_days",
    "activity_codes",
)
LETTER_KEYS = frozenset(LETTER_KEY_ORDER)

# ``{our_side}`` is the project's side (``ROLE_PHRASE``); the rest is the same for every
# role, and each listed duty says whose it is (``SIDE_WORDS``).
LETTER_INSTRUCTIONS = """\
You are a construction contracts analyst working for {our_side}. Read the project \
letter provided and find, against the contract's confirmed notice duties listed below (owed \
by: ours for a duty your side owes, theirs for one the other side owes):
- trigger: an event the letter reports or shows that may start one of your side's notice or \
claim periods, or one of the other side's (for example an instruction, a delay, a change, \
late information or access, a suspension);
- received_notice: a notice, claim or submission the letter itself gives to your side that \
your side may need to reply to within a period;
- other_side_notice: the letter itself is the other side giving a notice or claim of their \
own under one of their duties (theirs), for example their notice of claim.

Rules:
- Write one record per event. A letter can hold several events, or none. The other side's \
notice or claim is an other_side_notice under their duty and, when one of your side's duties \
is to reply to it, also a received_notice under that duty.
- Cite the letter for every record: quote the words that show the event and, if it is in the \
letter, its date. An event you cannot cite must not be written.
- Use only the letter. Never invent events, dates or clause numbers.
- duty_clause_ref: the clause_ref of the listed duty the event relates to, exactly as listed; \
leave it empty if no listed duty fits.
- side: for a trigger, ours when the period it may start is one your side owes and theirs \
when the other side owes it; leave it empty when you cannot tell, and for the other kinds.
- event_date: the date the event happened (or the notice was given) as YYYY-MM-DD, only when \
the letter gives that date in the Gregorian calendar. Do not convert a Hijri date: leave \
event_date empty and copy the Hijri date into event_date_text.
- event_date_text: the event's date exactly as the letter writes it (any calendar or \
language); leave it empty if the letter gives no date for the event.
- confidence: high when the letter states the event plainly, medium when it is implied, low \
when it is only possible.
- Write "what" in English, in a short plain sentence. Keep clause numbers, defined terms and \
party names as written.

Write each event as a record in exactly this format, one key per line:

@@record
kind: trigger | received_notice | other_side_notice
duty_clause_ref: the clause_ref of the matching duty, or empty
side: ours | theirs | empty (trigger only)
what: what happened, in one sentence
event_date: YYYY-MM-DD, or empty
event_date_text: the date as written in the letter, or empty
confidence: low | medium | high
@@end

Write nothing outside the records.
"""

# How the letter prompt names whose a duty is; also the ``side`` values it asks for.
SIDE_WORDS: dict[OwedBy, str] = {"us": "ours", "other_side": "theirs"}

# A confirmed duty as the letter prompt lists it: (clause_ref, title, kind, trigger, period
# text, owed_by).
LetterDutyLine = tuple[str, str, str, str | None, str | None, OwedBy]


def _duty_lines(duties: list[LetterDutyLine]) -> str:
    lines = []
    for clause_ref, title, kind, trigger, period, owed_by in duties:
        lines.append(
            f"- clause_ref: {clause_ref} | title: {title} | kind: {kind} | "
            f"trigger: {trigger or 'not stated'} | period: {period or 'no fixed period'} | "
            f"owed by: {SIDE_WORDS[owed_by]}"
        )
    return "\n".join(lines)


# Asked only on the employer's side (the developer, or the Engineer acting for it): when the
# contractor's letter claims time, the days and activities it names open the claim review.
# The contractor's prompt does not carry it.
CLAIM_FIELD_INSTRUCTIONS = """\
Claimed time. When an other_side_notice is the other side's claim for more time, add two more \
lines to its record, after confidence:
claimed_days: the number of days of extension the letter claims, as a whole number only (for \
example 45); leave it empty when the letter gives no number of days
activity_codes: the programme activity IDs the letter names as delayed, separated by commas (for \
example A1040, A2110); leave it empty when the letter names none
Write them only for such a claim, only from words you cite in the letter, and never guess a \
number or an activity ID. For any other record, leave both empty or omit them."""


def letter_instructions(duties: list[LetterDutyLine], role: ContractRole = "contractor") -> str:
    """The full system prompt for reading a letter for a project of ``role``.

    ``duties`` are the contract's confirmed duties as (clause_ref, title, kind, trigger,
    period text, owed_by) tuples.
    """
    rules = LETTER_INSTRUCTIONS.replace("{our_side}", ROLE_PHRASE[role])
    if role != "contractor":
        rules = rules.replace(
            "\nWrite nothing outside the records.\n",
            "\n" + CLAIM_FIELD_INSTRUCTIONS + "\n\nWrite nothing outside the records.\n",
        )
    parts = [rules, "Confirmed notice duties of the contract:", _duty_lines(duties)]
    return "\n\n".join(parts) + "\n"


# --- Notice letter drafting (``task="notice_letter"``) ---

# ``body`` comes last: its lines run on until @@end.
DRAFT_KEY_ORDER = ("reference", "addressee", "subject", "body")
DRAFT_KEYS = frozenset(DRAFT_KEY_ORDER)

_LANGUAGE_NAMES = {"ar": "Arabic", "en": "English"}

DRAFT_INSTRUCTIONS = """\
You are a construction contracts manager working for {role_phrase}. Draft your side's \
notice letter for the notice duty and the event described below. A person will \
check and edit the draft and send it outside this system; it is never sent by you.

{sources}

Rules:
- Never invent contract wording. Quote or refer only to the clause and event sources \
given, and quote clause words exactly as the contract writes them (in its own language, in \
quotation marks). Do not state any other clause, fact, date or amount.
- {citing}
- Do not quantify money or time beyond what the sources state. Reserve your side's \
rights in general terms instead.
- Write a clear, formal letter: say what happened and when, which clause the notice is given \
under, and that this letter is that notice.
- Do not write the reference, date, addressee, subject or clause reference line into the body; \
they are laid out separately. Do not add a signature block.
- Keep clause numbers, defined terms and party names exactly as the sources write them.{role_rules}

Write the draft as one record in exactly this format, one key per line, with body last:

@@record
reference: {reference}
addressee: who the letter goes to (role, then organisation), one per line
subject: a short subject line
body: the letter text in plain paragraphs separated by blank lines (everything up to @@end \
is the body)
@@end

Write nothing outside the record.
"""

# Extra rules for a letter written for the employer's side (the developer, or the Engineer
# acting for it): who it goes to, no verdict on the other side's notice, and the one
# exception that lets a late-notice letter state a day count. Each starts with a line break.
_NO_VERDICT_RULE = (
    "\n- When the letter answers the other side's notice or claim, state the dates and the "
    "clause only; never say their notice or claim is time-barred or invalid. If their notice "
    "was given after the period, say only when it was given and how many days after the "
    "period in the clause, citing that clause, with no verdict on its effect."
)
_DAY_COUNT_EXCEPTION = (
    "\n- Exception to the rule above on quantifying time: in a letter about a late notice you "
    "may state the number of days, worked out only from the dates given below."
)
_ADDRESSEE_RULES: dict[str, str] = {
    "employer": "\n- You write for the Employer: address the Contractor.",
    "employer_agent": (
        "\n- You write as the Engineer: address the Contractor, or the Employer when the "
        "duty's to_party says so."
    ),
}


def _role_rules(role: ContractRole) -> str:
    """The extra rules for ``role``, each starting with a line break; none for the contractor."""
    if role == "contractor":
        return ""
    return _ADDRESSEE_RULES[role] + _NO_VERDICT_RULE + _DAY_COUNT_EXCEPTION


_LETTER_SOURCES = (
    "The documents provided are excerpts: first the contract clause pages that create the "
    "duty, then the pages of the project letter that show the event."
)
_LETTER_CITING = (
    "Cite the clause pages for what the letter says about the clause, and cite the letter "
    "pages for what it says about the event. A draft without both citations is not usable."
)
_LETTER_REFERENCE = (
    "the reference number of the project letter the notice concerns, exactly as that letter "
    "writes it; leave empty if it shows none"
)
_MANUAL_SOURCES = (
    "The documents provided are excerpts of the contract clause pages that create the duty. "
    "There is no project letter: the event was entered by hand by a person, and the event "
    "facts listed below are its only source."
)
_MANUAL_CITING = (
    "Cite the clause pages for what the letter says about the clause. For the event, use only "
    "the event facts listed below as entered by hand; never add an event fact, date, place, "
    "person or document beyond them. A draft without a clause citation is not usable."
)
_MANUAL_REFERENCE = "leave empty (there is no project letter to refer to)"


def draft_instructions(
    language: str,
    duty: dict[str, str | None],
    event: dict[str, str | None],
    clock: dict[str, str],
    documents: list[tuple[str, str]],
    *,
    manual: bool = False,
    role: ContractRole = "contractor",
) -> str:
    """The full system prompt for drafting a notice letter in ``language`` ("ar" or "en")
    for a project of ``role`` (the side the letter is written for).

    ``duty``, ``event`` and ``clock`` are labelled facts (a ``None`` value is left out);
    ``documents`` are (title, role) pairs in the order the excerpts are sent. ``manual`` means
    the event was entered by hand: no letter pages are sent and the event facts are its source.
    """

    def facts(values: dict[str, str | None] | dict[str, str]) -> str:
        return "\n".join(f"- {key}: {value}" for key, value in values.items() if value)

    name = _LANGUAGE_NAMES[language]
    rules = DRAFT_INSTRUCTIONS.format(
        sources=_MANUAL_SOURCES if manual else _LETTER_SOURCES,
        citing=_MANUAL_CITING if manual else _LETTER_CITING,
        reference=_MANUAL_REFERENCE if manual else _LETTER_REFERENCE,
        role_phrase=ROLE_PHRASE[role],
        role_rules=_role_rules(role),
    )
    event_heading = (
        "Event (entered by hand; the only event facts you may use):"
        if manual
        else "Event (confirmed by the contracts manager):"
    )
    parts = [
        rules,
        f"Write the letter in {name}: the addressee, subject and body all in {name}.",
        "Notice duty (from the contract's confirmed register):",
        facts(duty),
        event_heading,
        facts(event),
        "Deadline:",
        facts(clock),
        "Documents, in the order provided:",
        _document_lines(documents),
    ]
    return "\n\n".join(parts) + "\n"
