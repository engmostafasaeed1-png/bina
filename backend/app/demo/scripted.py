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
- a question gets a short cited answer for delays, notices or cost, else a hint of what to ask.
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

MODEL = "scripted-demo"
_EMPLOYER_SIDES = (ROLE_PHRASE["employer"], ROLE_PHRASE["employer_agent"])
_ARABIC = re.compile(r"[؀-ۿ]")

DEFAULT_ANSWER = "Demo answer: ask about delays, notices or cost."
DEFAULT_ANSWER_AR = "إجابة توضيحية: اسأل عن التأخير أو الإشعارات أو التكلفة."
# (keywords, English answer, Arabic answer): the first topic whose keyword the question holds.
ANSWERS: tuple[tuple[tuple[str, ...], str, str], ...] = (
    (
        ("delay", "late", "slip", "critical", "تأخير", "تأخر", "الحرج"),
        "Demo answer: the latest P6 update shows the quay wall chain running late, and the "
        "critical path has moved to the villa branch. A delay event may need a Notice of Claim "
        "under the cited clause.",
        "إجابة توضيحية: يُظهر آخر تحديث للبرنامج الزمني تأخر أعمال جدار الرصيف، وانتقال المسار "
        "الحرج إلى أعمال الفلل. قد يستلزم حدث التأخير إشعار مطالبة بموجب البند المشار إليه.",
    ),
    (
        ("notice", "claim", "deadline", "إشعار", "مطالبة", "مهلة"),
        "Demo answer: the cited clause sets the period for a Notice of Claim, counted from when "
        "the party became aware of the event. Open Deadlines for the running clocks.",
        "إجابة توضيحية: يحدد البند المشار إليه مهلة إشعار المطالبة، وتُحسب من تاريخ العلم "
        "بالحدث. افتح صفحة المهل لرؤية المهل الجارية.",
    ),
    (
        ("cost", "budget", "spend", "payment", "تكلفة", "تكاليف", "ميزانية", "دفع"),
        "Demo answer: the Fusion exports give the budget, commitments and actual cost per task; "
        "the cited clause sets how interim payments are certified.",
        "إجابة توضيحية: تعرض بيانات Fusion الميزانية والالتزامات والتكلفة الفعلية لكل بند؛ "
        "ويحدد البند المشار إليه طريقة اعتماد الدفعات المرحلية.",
    ),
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
        arabic = bool(_ARABIC.search(req.question))
        lowered = req.question.lower()
        text = DEFAULT_ANSWER_AR if arabic else DEFAULT_ANSWER
        for keywords, english, in_arabic in ANSWERS:
            if any(k in lowered for k in keywords):
                text = in_arabic if arabic else english
                break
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
        return _done([])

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
