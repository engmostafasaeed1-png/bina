"""The demo company's AI: answers scripted from the demo pack's ground truth, no model called.

``platform_settings.demo_tenant_id`` gets this backend (``app.ai.gateway``), even when an API
key is set: the demo is free and gives the same answers every time. It answers only what the
demo seed planted (``app.demo.pack.DemoTruth``), matched on content, never on database ids,
which do not exist when the pack is built (ruling F7):

- a contract register reading (``notice_register``) returns the duties of the demo contract
  read for the project's side (the employer's when the instructions name it), each with its
  owing party, citing page 1 of the first document sent, so none is dropped as uncited;
- a letter reading (``letter_events``) returns the events of the mail whose number starts the
  letter's title, citing page 1 of the letter; any other letter holds none;
- the link matching (``pmo_link_match``) returns the planted activity and cost element pairs
  among the items offered, by activity code and by the element code its text starts with;
- a notice letter draft (``notice_letter``) is a fixed demo draft in the language asked for;
- a question gets a short cited answer for delays, notices or cost, else a hint of what to ask;
- the tender jobs (``app.tenders.ai_jobs``) get generic demo answers: the tender check a gap, a
  conflict and a risk clause citing page 1 of the first document, the bid analysis a deviation
  and a qualification citing page 1 of the letter (no estimates, no matches), and the award
  recommendation a fixed demo draft in the language asked for, which states no figure.
"""

import re
from datetime import date
from functools import lru_cache

from app.ai.types import (
    AnswerPart,
    AskRequest,
    AskResult,
    Citation,
    ExtractedRecord,
    ExtractRequest,
    ExtractResult,
    MatchedPair,
    MatchRequest,
    MatchResult,
    SourceDocument,
)
from app.demo.pack import (
    CONTRACTOR,
    DEMO_SEED,
    DEVELOPER,
    EMPTY_TRUTH,
    DemoTruth,
    build_demo_truth,
)
from app.notices.drafting import TASK as DRAFT_TASK
from app.notices.letters import TASK as LETTER_TASK
from app.notices.register import TASK as REGISTER_TASK
from app.notices.sides import ROLE_PHRASE
from app.pmo.prompts import LINK_MATCH_TASK
from app.tenders.prompts import BID_ANALYSIS_TASK, RECOMMENDATION_TASK, TENDER_CHECK_TASK

MODEL = "scripted-demo"
_EMPLOYER_SIDES = (ROLE_PHRASE["employer"], ROLE_PHRASE["employer_agent"])
_ARABIC = re.compile(r"[؀-ۿ]")

DEFAULT_ANSWER = "Demo answer: ask about delays, notices or cost."
DEFAULT_ANSWER_AR = "إجابة توضيحية: اسأل عن التأخير أو الإشعارات أو التكلفة."

# The words a question names a topic by: whole English words (so "late" is not "latest"), or
# Arabic stems found anywhere (Arabic attaches the article and other prefixes to the word).
DELAY = "delay"
NOTICE = "notice"
COST = "cost"
TOPIC_WORDS: tuple[tuple[str, frozenset[str], tuple[str, ...]], ...] = (
    (
        DELAY,
        frozenset(
            {"delay", "delays", "delayed", "late", "slip", "slips", "slipped", "slipping",
             "behind", "critical", "schedule", "programme"}
        ),
        ("تأخير", "تأخر", "الحرج", "البرنامج الزمني"),
    ),
    (
        NOTICE,
        frozenset({"notice", "notices", "claim", "claims", "deadline", "deadlines", "time-bar"}),
        ("إشعار", "مطالبة", "مهلة", "مهل"),
    ),
    (
        COST,
        frozenset({"cost", "costs", "budget", "budgets", "spend", "spent", "payment", "payments"}),
        ("تكلفة", "تكاليف", "ميزانية", "دفع"),
    ),
)  # fmt: skip
_LATIN_WORD = re.compile(r"[a-z]+(?:-[a-z]+)*")

STATIC_ANSWERS: dict[str, tuple[str, str]] = {
    NOTICE: (
        "Demo answer: the cited clause sets the period for a Notice of Claim, counted from when "
        "the party became aware of the event. Open Deadlines for the running clocks.",
        "إجابة توضيحية: يحدد البند المشار إليه مهلة إشعار المطالبة، وتُحسب من تاريخ العلم "
        "بالحدث. افتح صفحة المهل لرؤية المهل الجارية.",
    ),
    COST: (
        "Demo answer: the Fusion exports give the budget, commitments and actual cost per task; "
        "the cited clause sets how interim payments are certified.",
        "إجابة توضيحية: تعرض بيانات Fusion الميزانية والالتزامات والتكلفة الفعلية لكل بند؛ "
        "ويحدد البند المشار إليه طريقة اعتماد الدفعات المرحلية.",
    ),
}


def topic_of(question: str) -> str | None:
    """The first topic the question names, or None."""
    lowered = question.lower()
    words = set(_LATIN_WORD.findall(lowered))
    for topic, english, arabic in TOPIC_WORDS:
        if words & english or any(stem in lowered for stem in arabic):
            return topic
    return None


def _names(activities: tuple[tuple[str, str], ...]) -> str:
    """ "A034 Villa internal walls, A035 Villa screeds and A036 Villa joinery"."""
    named = [f"{code} {name}" for code, name in activities]
    return named[0] if len(named) == 1 else ", ".join(named[:-1]) + " and " + named[-1]


def delay_answer(truth: DemoTruth, arabic: bool) -> str:
    """The delay answer, naming the schedule's own chains (from the truth, so it says what the
    Schedule pages show)."""
    if not truth.slipped_chain or not truth.critical_branch:
        if arabic:
            return "إجابة توضيحية: لا توجد بيانات برنامج زمني تجريبية بعد."
        return "Demo answer: there is no demo schedule yet."
    chain, branch = _names(truth.slipped_chain), _names(truth.critical_branch)
    first = f"{truth.slipped_chain[0][0]} {truth.slipped_chain[0][1]}"
    if arabic:
        return (
            f"إجابة توضيحية: تأخر النشاط {first} في المسار الحرج ({chain})، وانتقل المسار الحرج "
            f"إلى مسار ({branch}). قد يستلزم حدث التأخير إشعار مطالبة بموجب البند المشار إليه."
        )
    return (
        f"Demo answer: the P6 updates show {first} slipping on the critical chain ({chain}), and "
        f"the critical path has moved to the branch {branch}. A delay event may need a Notice "
        "of Claim under the cited clause."
    )


DRAFT_EN = {
    "subject": "Notice under the contract (demo draft)",
    "body": (
        "This is a demo draft written by the demo company's scripted assistant, not by an AI "
        "model.\n\nIt shows where your notice letter appears. Check the clause, the event and "
        "the dates against the cited pages before you use a letter like it."
    ),
}
DRAFT_AR = {
    "subject": "إشعار بموجب العقد (مسودة توضيحية)",
    "body": (
        "هذه مسودة توضيحية كتبها المساعد المبرمج للشركة التجريبية، وليست من نموذج ذكاء "
        "اصطناعي.\n\nتبيّن أين يظهر خطاب الإشعار. راجع البند والحدث والتواريخ في الصفحات "
        "المشار إليها قبل استخدام أي خطاب مماثل."
    ),
}


TENDER_FINDINGS: tuple[dict[str, str], ...] = (
    {
        "kind": "gap",
        "severity": "medium",
        "title": "Demo: an item is specified but not in the BOQ",
        "detail": "Demo finding from the scripted assistant. The specification calls for work "
        "the bill of quantities does not price. Add the item or say where it is priced.",
    },
    {
        "kind": "conflict",
        "severity": "medium",
        "title": "Demo: the specification and the BOQ differ",
        "detail": "Demo finding from the scripted assistant. Two documents describe the same "
        "work differently. Say which one governs in an addendum.",
    },
    {
        "kind": "risk_clause",
        "severity": "high",
        "title": "Demo: delay damages have no cap",
        "detail": "Demo finding from the scripted assistant. The delay damages clause sets no "
        "maximum. Check it against FIDIC practice with the Saudi amendments.",
    },
)
BID_FINDINGS: tuple[dict[str, str], ...] = (
    {
        "kind": "deviation",
        "severity": "medium",
        "title": "Demo: the bid validity is shorter than asked",
        "detail": "Demo finding from the scripted assistant. The letter offers a shorter bid "
        "validity than the tender asks for. Ask the bidder to confirm the tender's period.",
    },
    {
        "kind": "qualification",
        "severity": "high",
        "title": "Demo: the price is subject to steel escalation",
        "detail": "Demo finding from the scripted assistant. The letter makes the price "
        "conditional on the steel price. Ask the bidder to withdraw it or price the risk.",
    },
)
RECOMMENDATION_EN = (
    "Demo draft written by the demo company's scripted assistant, not by an AI model. It "
    "shows where the award recommendation appears: the bidder ranked first in the stored "
    "results, the reasons from the scores and the corrected totals, and the open high "
    "findings to resolve before an award.\n\nThis is a draft. The decision is the tender "
    "committee's."
)
RECOMMENDATION_AR = (
    "مسودة توضيحية كتبها المساعد المبرمج للشركة التجريبية، وليست من نموذج ذكاء اصطناعي. "
    "تبيّن أين تظهر توصية الترسية: المتقدّم صاحب المرتبة الأولى في النتائج المحفوظة، "
    "وأسباب ذلك من الدرجات والإجماليات المصحّحة، والملاحظات المفتوحة عالية الخطورة الواجب "
    "معالجتها قبل الترسية.\n\nهذه مسودة، والقرار للجنة المناقصات."
)


def _cite(doc: SourceDocument, text: str) -> Citation:
    return Citation(doc.document_id, doc.title, 1, 1, text)


def _done(records: list[ExtractedRecord]) -> ExtractResult:
    return ExtractResult("done", records, 0, MODEL, 0, 0)


class ScriptedDemoBackend:
    """The demo company's backend (see the module docstring)."""

    def __init__(self, truth: DemoTruth) -> None:
        self.truth = truth

    async def aclose(self) -> None:
        """Nothing to release; present to satisfy the backend protocol."""

    async def ask(self, req: AskRequest) -> AskResult:
        if req.task == RECOMMENDATION_TASK:
            arabic = "Write Arabic only" in req.instructions
            text = RECOMMENDATION_AR if arabic else RECOMMENDATION_EN
            return AskResult("answered", [AnswerPart(text, [])], MODEL, 0, 0)
        arabic = bool(_ARABIC.search(req.question))
        topic = topic_of(req.question)
        if topic == DELAY:
            text = delay_answer(self.truth, arabic)
        elif topic is not None:
            text = STATIC_ANSWERS[topic][1 if arabic else 0]
        else:
            text = DEFAULT_ANSWER_AR if arabic else DEFAULT_ANSWER
        citations = (
            [_cite(req.documents[0], "Demo citation: page 1 of the document.")]
            if req.documents
            else []
        )
        return AskResult("answered", [AnswerPart(text, citations)], MODEL, 0, 0)

    async def extract(self, req: ExtractRequest) -> ExtractResult:
        if req.task == REGISTER_TASK:
            return self._register(req)
        if req.task == LETTER_TASK:
            return self._letter(req)
        if req.task == DRAFT_TASK:
            return self._draft(req)
        if req.task == TENDER_CHECK_TASK:
            return self._findings(req, TENDER_FINDINGS, "Demo tender document, page 1.")
        if req.task == BID_ANALYSIS_TASK:
            return self._findings(req, BID_FINDINGS, "Demo bid letter, page 1.")
        return _done([])

    @staticmethod
    def _findings(
        req: ExtractRequest, findings: tuple[dict[str, str], ...], quote: str
    ) -> ExtractResult:
        if not req.documents:
            return _done([])
        cite = _cite(req.documents[0], quote)
        return _done([ExtractedRecord(fields=dict(f), citations=[cite]) for f in findings])

    def _register(self, req: ExtractRequest) -> ExtractResult:
        if not req.documents:
            return _done([])
        project = DEVELOPER if any(p in req.instructions for p in _EMPLOYER_SIDES) else CONTRACTOR
        cite = _cite(req.documents[0], "Demo contract, page 1.")
        records = [
            ExtractedRecord(
                fields={
                    "clause_ref": d.clause_ref,
                    "title": d.title,
                    "kind": d.kind,
                    "trigger": d.trigger,
                    "period_value": "" if d.period_value is None else str(d.period_value),
                    "period_unit": d.period_unit or "",
                    "month_calendar": d.month_calendar or "",
                    "owing_party": d.owing_party,
                    "follow_on": d.follow_on,
                    "standard_only": "no",
                },
                citations=[cite],
            )
            for d in self.truth.duties.get(project, ())
        ]
        return _done(records)

    def _letter(self, req: ExtractRequest) -> ExtractResult:
        if not req.documents:
            return _done([])
        doc = req.documents[0]
        # the longest number first, so one number that starts another never takes its events
        number = next(
            (
                n
                for n in sorted(self.truth.letter_events, key=len, reverse=True)
                if doc.title.startswith(n)
            ),
            None,
        )
        if number is None:
            return _done([])
        cite = _cite(doc, "Demo letter, page 1.")
        return _done(
            [
                ExtractedRecord(
                    fields={
                        "kind": e.kind,
                        "duty_clause_ref": e.duty_clause_ref,
                        "side": e.side,
                        "what": e.what,
                        "event_date": e.event_date.isoformat(),
                        "event_date_text": "",
                        "confidence": "high",
                    },
                    citations=[cite],
                )
                for e in self.truth.letter_events[number]
            ]
        )

    @staticmethod
    def _draft(req: ExtractRequest) -> ExtractResult:
        arabic = "Write the letter in Arabic" in req.instructions
        employer = any(p in req.instructions for p in _EMPLOYER_SIDES)
        if arabic:
            addressee = "المقاول" if employer else "المهندس"
        else:
            addressee = "The Contractor" if employer else "The Engineer"
        fields = {"reference": "", "addressee": addressee, **(DRAFT_AR if arabic else DRAFT_EN)}
        citations = [_cite(doc, "Demo citation, page 1.") for doc in req.documents]
        return _done([ExtractedRecord(fields=fields, citations=citations)])

    async def match(self, req: MatchRequest) -> MatchResult:
        if req.task != LINK_MATCH_TASK:
            return MatchResult("done", [], MODEL, 0, 0)
        pairs = []
        for activity, element in self.truth.link_pairs:
            # an activity is sent by its code; a cost element as "code — name"
            left = next((i for i in req.left if i.key == activity), None)
            right = next(
                (i for i in req.right if i.text == element or i.text.startswith(f"{element} — ")),
                None,
            )
            if left is not None and right is not None:
                pairs.append(
                    MatchedPair(left.key, right.key, "medium", "Both name the same works.")
                )
        return MatchResult("done", pairs, MODEL, 0, 0)


@lru_cache(maxsize=8)
def _truth(seed_day: date, seed: int) -> DemoTruth:
    return build_demo_truth(seed_day, seed)


def demo_backend(seed_day: date | None, seed: int | None) -> ScriptedDemoBackend:
    """The demo company's backend, its truth rebuilt from the seed's day and number (cached in
    the process). Before the first seed (no day stored) it knows nothing and proposes nothing."""
    if seed_day is None:
        return ScriptedDemoBackend(EMPTY_TRUTH)
    return ScriptedDemoBackend(_truth(seed_day, DEMO_SEED if seed is None else seed))
