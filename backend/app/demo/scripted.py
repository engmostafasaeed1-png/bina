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
- the tender agent (``converse``): a first message is answered in three steps with the real tools
  (levelling and past rates, then the calculator, then a text quoting their figures); a second
  proposes the risk check of the front-loaded bid; ``agent_review`` agrees, or disagrees on
  an answer that proposed an action. Zero tokens, model ``scripted-demo``;
- the tender jobs (``app.tenders.ai_jobs``): the demo tender's check (its documents named as the
  pack names them) gets the planted gap, conflict and risk clause, each citing the page of the
  conditions or specification it is on; a demo bidder's covering letter gets that letter's
  findings (the front-loaded bidder's two qualifications, citing page 2; none for the others).
  Any other tender gets generic answers: a gap, a conflict and a risk clause citing page 1 of
  the first document, and a deviation and a qualification citing page 1 of the letter. The
  bid analysis never returns estimates; its library matching proposes the pairs planted for
  the demo bid whose letter it just read (the clean bidder's two, ruling R13), else none. The
  award recommendation is drafted, in the language asked for, from the figures the message
  gives (each written as given, trailing zeros dropped, nothing computed); a message with no
  ranked bidder gets a fixed draft with no figure. A priced BOQ read from a PDF
  (``bid_pdf_extract``) gets four generic demo rows citing page 1 (a heading, two items, one
  of them with an amount that is not quantity x rate, and a total).
- the checking pass (``finding_verify``) says every candidate it is given is supported; the
  risk vs. exclusion cross-check (``bid_risk_check``) gets the demo bid's planted exposure (the
  front-loaded bidder's VAT exclusion against the conditions' clause 5), else one generic demo
  exposure citing page 1 of the first contract document and of the bid letter; the outlier
  explanations (``outlier_explain``) get one demo note per outlier listed, citing page 1 of
  the first document.
- the escrow draw report (``escrow_report``) is a fixed demo paragraph in the language asked for;
- the escalation formula suggestion (``escalation_suggest``) is a fixed demo answer;
- the project status summary (``status_summary``) is written from the figures JSON it is given
  (``status_summary_answer``): each number as given, null for a block with no data, and one
  decision on the first reason of the headline;
- web research for market prices (``market_signals``) gets fixed demo signals (``DEMO_SIGNALS``),
  each citing one demo web page; any other research finds nothing. No search is run.
"""

import json
import re
from collections.abc import AsyncGenerator
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from functools import lru_cache
from typing import Any, cast

from app.ai.types import (
    AnswerPart,
    AskRequest,
    AskResult,
    Citation,
    ConverseEvent,
    ConverseMessage,
    ConverseRequest,
    ExtractedRecord,
    ExtractRequest,
    ExtractResult,
    MatchedPair,
    MatchRequest,
    MatchResult,
    ResearchRecord,
    ResearchRequest,
    ResearchResult,
    SourceDocument,
    StopReason,
    TextDelta,
    ToolCall,
    ToolCallEvent,
    ToolResult,
    TurnEnd,
    WebCitation,
)
from app.demo.pack import (
    CONTRACTOR,
    DEMO_SEED,
    DEVELOPER,
    EMPTY_TRUTH,
    TENDER_FRONT,
    DemoCitedFinding,
    DemoTruth,
    build_demo_truth,
)
from app.escalation.prompts import ESCALATION_SUGGEST_TASK
from app.escrow.prompts import ESCROW_REPORT_TASK
from app.notices.drafting import TASK as DRAFT_TASK
from app.notices.letters import TASK as LETTER_TASK
from app.notices.register import TASK as REGISTER_TASK
from app.notices.sides import ROLE_PHRASE
from app.overview.status.prompts import STATUS_SUMMARY_TASK
from app.pmo.prompts import LINK_MATCH_TASK
from app.tenders.prompts import (
    AGENT_REVIEW_TASK,
    AGENT_SUMMARY_TASK,
    ANSWER_LANGUAGE_LINE,
    BID_ANALYSIS_TASK,
    BID_CLARIFICATIONS_TASK,
    BID_MATCH_TASK,
    BID_PDF_EXTRACT_TASK,
    BID_RISK_CHECK_TASK,
    CLARIFICATION_HEADINGS,
    FINDING_VERIFY_TASK,
    MARKET_SIGNALS_TASK,
    OUTLIER_EXPLAIN_TASK,
    RECOMMENDATION_TASK,
    RECOMMENDS_LINE,
    TENDER_CHECK_TASK,
    TENDER_QUESTION_TASK,
    candidate_ids,
    outlier_ids,
)

MODEL = "scripted-demo"
DEMO_SUPPORTED = "Demo check: the cited passage says what the finding claims."
DEMO_OUTLIER_NOTE = (
    "Demo note: the documents add scope here that the other bidders' prices may not cover. "
    "Ask the bidder to confirm what its price includes."
)
DEMO_EXPOSURE = {
    "kind": "exposure",
    "severity": "high",
    "title": "Ground conditions risk excluded by the bidder",
    "clause": "Clause 4.12 Unforeseeable physical conditions",
    "exclusion": "The price excludes unforeseen ground conditions.",
    "detail": (
        "The contract puts the risk of ground conditions on the contractor; the bidder's letter "
        "excludes it, so it would return to the developer. Ask the bidder to withdraw the "
        "exclusion or price it."
    ),
}
_EMPLOYER_SIDES = (ROLE_PHRASE["employer"], ROLE_PHRASE["employer_agent"])
_ARABIC = re.compile(r"[؀-ۿ]")

DEFAULT_ANSWER = "Demo answer: ask about delays, notices or cost."
TENDER_ANSWER = (
    "Demo answer: the facts sheet gives each bidder's totals and scores, and the cited "
    "document page is where the tender sets this out. Ask about a bidder, an outlier or a "
    "clause."
)
TENDER_ANSWER_AR = (
    "إجابة توضيحية: تعرض ورقة الحقائق إجماليات كل مقدم عطاء ودرجاته، والصفحة المستشهد بها هي "
    "موضع ذلك في وثائق المناقصة. اسأل عن مقدم عطاء أو قيمة شاذة أو بند."
)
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
# A priced BOQ read from a PDF (``bid_pdf_extract``): generic rows, one of them with an amount
# that is not quantity x rate, so the review table shows its check.
PRICED_ROWS: tuple[dict[str, str], ...] = (
    {"ref": "", "description": "Demo: concrete works", "unit": "", "qty": "", "rate": "",
     "amount": ""},
    {"ref": "1.1", "description": "Demo: reinforced concrete in foundations", "unit": "m3",
     "qty": "120", "rate": "450", "amount": "54,000"},
    {"ref": "1.2", "description": "Demo: reinforcement steel", "unit": "t", "qty": "15",
     "rate": "3,200", "amount": "46,000"},
    {"ref": "", "description": "Demo: total", "unit": "", "qty": "", "rate": "",
     "amount": "100,000"},
)  # fmt: skip
RECOMMENDATION_EN = (
    "Demo draft written by the demo company's scripted assistant, not by an AI model. It "
    "shows where the award recommendation appears: the bidder ranked first in the stored "
    "results, the reasons from the scores and the corrected totals, and the open high "
    "findings to resolve before an award.\n\nThis is a draft. The decision is the tender "
    "committee's."
)
CLARIFICATIONS_EN = (
    f"{CLARIFICATION_HEADINGS['en'][0]}\n1. Demo question written by the demo company's "
    "scripted assistant, not by an AI model: it shows where the questions on a bid's open "
    "findings (each naming its finding id) appear.\n\n"
    f"{CLARIFICATION_HEADINGS['en'][1]}\nDemo brief: what to press on and what to confirm "
    "in writing before an award. This is a draft. The decision is the tender committee's."
)
CLARIFICATIONS_AR = (
    f"{CLARIFICATION_HEADINGS['ar'][0]}\n1. سؤال توضيحي كتبه المساعد المبرمج للشركة "
    "التجريبية، وليس من نموذج ذكاء اصطناعي: يبيّن أين تظهر أسئلة الملاحظات المفتوحة على "
    "العرض (كل سؤال يذكر رقم ملاحظته).\n\n"
    f"{CLARIFICATION_HEADINGS['ar'][1]}\nموجز توضيحي: ما يجب الضغط عليه وما يجب تأكيده "
    "كتابةً قبل الترسية. هذه مسودة، والقرار للجنة المناقصات."
)
RECOMMENDATION_AR = (
    "مسودة توضيحية كتبها المساعد المبرمج للشركة التجريبية، وليست من نموذج ذكاء اصطناعي. "
    "تبيّن أين تظهر توصية الترسية: المتقدّم صاحب المرتبة الأولى في النتائج المحفوظة، "
    "وأسباب ذلك من الدرجات والإجماليات المصحّحة، والملاحظات المفتوحة عالية الخطورة الواجب "
    "معالجتها قبل الترسية.\n\nهذه مسودة، والقرار للجنة المناقصات."
)


_RULE_KINDS_AR = {
    "missing_rate": "سعر مفقود",
    "arithmetic": "خطأ حسابي",
    "outlier_bidders": "سعر بعيد عن وسيط المتقدمين",
    "outlier_benchmark": "سعر بعيد عن السعر المرجعي",
    "unbalanced": "عرض غير متوازن",
}
_AI_KINDS = {
    "gap": ("gap", "نقص"),
    "conflict": ("conflict", "تعارض"),
    "risk_clause": ("risk clause", "بند عالي المخاطر"),
    "deviation": ("deviation", "انحراف"),
    "qualification": ("qualification", "تحفّظ"),
}


def _ai_kind(finding: dict[str, Any], *, arabic: bool) -> str:
    kind = str(finding.get("kind"))
    names = _AI_KINDS.get(kind)
    return kind if names is None else names[1 if arabic else 0]


def _figure(value: Any) -> str:
    """A figure as given, with trailing zeros after the decimal point dropped (the prompt
    allows that, and nothing else)."""
    text = str(value)
    try:
        Decimal(text)
    except InvalidOperation:
        return text
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


# The escrow draw report (``escrow_report``): fixed demo text, whatever the facts say.
ESCROW_REPORT_EN = (
    "Demo report: the tower is progressing according to the schedule update. The progress shown "
    "is expected progress from the schedule; the engineer's certificate attached to this request "
    "is the figure that shows whether the stage is reached."
)
ESCROW_REPORT_AR = (
    "تقرير تجريبي: يسير العمل في البرج وفق تحديث الجدول الزمني. التقدّم المعروض هو تقدّم متوقع "
    "من الجدول الزمني، وشهادة المهندس المرفقة بهذا الطلب هي ما يبيّن بلوغ المرحلة."
)


# The escalation formula suggestion (``escalation_suggest``): a fixed demo answer, whatever the
# clause says.
ESCALATION_SUGGEST_ANSWER = """\
fixed_portion: 0.20
item: Reinforcing steel | 0.35
item: Cement | 0.20
item: Ready-mix concrete | 0.15
item: Diesel | 0.10
base_date_rule: 28 days before the latest date for submission of the Tender
lag_months: 0
threshold_pct: 5
threshold_mode: excess
cap_pct: 10"""


_HEADLINE_WORDS = {
    "on_track": ("on track", "على المسار"),
    "at_risk": ("at risk", "معرّض للخطر"),
    "late": ("late", "متأخر"),
    "not_available": ("not available", "غير متاح"),
}
_REASON_WORDS = {
    "days_late": ("the forecast finish is after the baseline", "الانتهاء المتوقع بعد خط الأساس"),
    "spi_below_floor": ("the schedule index is below the floor", "مؤشر الجدول دون الحد"),
    "cpi_below_floor": ("the cost index is below the floor", "مؤشر التكلفة دون الحد"),
    "notices_overdue": ("notice deadlines are overdue", "مواعيد الإشعارات متأخرة"),
    "letters_overdue": ("letters are overdue for a reply", "رسائل تجاوزت موعد الرد"),
}


def _facts(
    block: dict[str, Any], labels: tuple[tuple[str, str, str], ...]
) -> tuple[str, str] | None:
    """``"label value, ..."`` in English and Arabic for the labelled keys of ``block`` that have
    a value, each value as the figures give it; None when none has."""
    found = [(en, ar, block[key]) for key, en, ar in labels if block.get(key) is not None]
    if not found:
        return None
    return (
        ", ".join(f"{en} {value}" for en, _, value in found) + ".",
        "، ".join(f"{ar} {value}" for _, ar, value in found) + ".",
    )


def status_summary_answer(question: str) -> str:
    """A valid status summary answer (JSON) written from the figures JSON in ``question``."""
    figures = json.loads(question)
    status = figures["status"]
    label_en, label_ar = _HEADLINE_WORDS[status["headline"]]
    because: list[str] = status["because"]
    headline_en, headline_ar = f"The project is {label_en}.", f"المشروع {label_ar}."
    if because:
        reason_en, reason_ar = _REASON_WORDS[because[0]]
        headline_en = f"The project is {label_en}: {reason_en}."
        headline_ar = f"المشروع {label_ar}: {reason_ar}."

    def section(key: str, labels: tuple[tuple[str, str, str], ...]) -> dict[str, str] | None:
        block = figures.get(key)
        if block is None:
            return None
        facts = _facts(block, labels)
        return None if facts is None else {"en": facts[0], "ar": facts[1]}

    answer: dict[str, Any] = {
        "headline": {"en": headline_en, "ar": headline_ar},
        "schedule_cost": section(
            "schedule",
            (
                ("spi", "Schedule index", "مؤشر الجدول"),
                ("cpi", "Cost index", "مؤشر التكلفة"),
                ("days_late", "Days late", "أيام التأخير"),
            ),
        ),
        "contract": section(
            "contract",
            (
                ("deadlines_overdue", "Overdue deadlines", "مواعيد متأخرة"),
                ("letters_awaiting_reply", "Letters awaiting reply", "رسائل بانتظار الرد"),
                ("letters_overdue", "Letters overdue", "رسائل متأخرة"),
            ),
        ),
        "changes": section(
            "changes",
            (
                ("records", "Change records", "سجلات التغيير"),
                ("approved", "Approved", "المعتمد"),
            ),
        ),
        "decisions": [],
    }
    if because:
        answer["decisions"].append(
            {
                "figure": "status.because.0",
                "en": "Decide how to address the first reason for this status.",
                "ar": "قرّر كيفية معالجة السبب الأول لهذه الحالة.",
            }
        )
    return json.dumps(answer, ensure_ascii=False)


def recommendation_draft(question: str, arabic: bool) -> str | None:
    """The award recommendation from the figures the message gives (``recommendation_figures``
    as JSON), or None when it names no ranked bidder. Every figure is one of the message's."""
    try:
        figures = json.loads(question)
    except ValueError:
        return None
    bidders = figures.get("bidders") if isinstance(figures, dict) else None
    if not isinstance(bidders, list) or not bidders or not isinstance(bidders[0], dict):
        return None
    first = bidders[0]
    if first.get("rank") is None or first.get("commercial_score") is None:
        return None
    currency = str(figures.get("currency") or "")
    weight = _figure(figures.get("commercial_weight"))
    scored = all(b.get("overall_score") is not None for b in bidders if b.get("rank") is not None)
    rules = [f for f in figures.get("open_high_findings") or [] if isinstance(f, dict)]
    ai = [f for f in figures.get("open_high_ai_findings") or [] if isinstance(f, dict)]
    others = [b for b in bidders[1:] if isinstance(b, dict) and b.get("rank") is not None]

    def money(bidder: dict[str, Any]) -> str:
        return f"{_figure(bidder.get('corrected_total'))} {currency}"

    if arabic:
        lead = (
            f"نوصي بترسية المناقصة على {first['bidder']}، صاحب المرتبة {first['rank']} بدرجة "
            f"إجمالية {_figure(first['overall_score'])} (الدرجة المالية "
            f"{_figure(first['commercial_score'])} والدرجة الفنية "
            f"{_figure(first['technical_score'])}، بوزن مالي {weight}%). إجمالي عرضه المصحّح "
            f"{money(first)}."
            if scored
            else f"بحسب الدرجة المالية وحدها يتصدّر {first['bidder']} بدرجة "
            f"{_figure(first['commercial_score'])} وإجمالي مصحّح {money(first)}. الترتيب "
            "بالدرجة المالية فقط إلى أن تُدخل الدرجة الفنية لكل العروض."
        )
        rest = " ".join(
            f"{b['bidder']} في المرتبة {b['rank']} بدرجة "
            f"{_figure(b['overall_score'] if scored else b['commercial_score'])} "
            f"وإجمالي مصحّح {money(b)}."
            for b in others
        )
        named = [
            f"{_RULE_KINDS_AR.get(str(f.get('kind')), str(f.get('kind')))} لدى {f.get('bidder')}"
            + (
                f" ({_figure(f['figures']['deviation_pct'])}%)"
                if isinstance(f.get("figures"), dict) and "deviation_pct" in f["figures"]
                else ""
            )
            for f in rules
        ] + [
            f"{f.get('count')} ملاحظة من نوع «{_ai_kind(f, arabic=True)}» "
            f"على {f.get('bidder') or 'وثائق المناقصة'}"
            for f in ai
        ]
        findings = (
            "قبل الترسية ينبغي للجنة معالجة الملاحظات المفتوحة عالية الخطورة: "
            + "؛ ".join(named)
            + "."
            if named
            else "لا توجد ملاحظات مفتوحة عالية الخطورة."
        )
        return "\n\n".join(
            p
            for p in (
                "مسودة توضيحية كتبها المساعد المبرمج للشركة التجريبية، وليست من نموذج ذكاء "
                "اصطناعي، من نتائج التقييم المحفوظة وحدها.",
                lead,
                rest,
                findings,
                "هذه مسودة، والقرار للجنة المناقصات.",
            )
            if p
        )
    lead = (
        f"We recommend {first['bidder']} for the award. It is ranked {first['rank']} with an "
        f"overall score of {_figure(first['overall_score'])} (commercial "
        f"{_figure(first['commercial_score'])}, technical {_figure(first['technical_score'])}, "
        f"at a commercial weight of {weight}%), and its corrected total is {money(first)}."
        if scored
        else f"On the commercial score alone, {first['bidder']} ranks first with "
        f"{_figure(first['commercial_score'])} and a corrected total of {money(first)}. The "
        "ranking is by the commercial score only until every bid has a technical score."
    )
    rest = " ".join(
        f"{b['bidder']} is ranked {b['rank']} with "
        f"{'an overall' if scored else 'a commercial'} score of "
        f"{_figure(b['overall_score'] if scored else b['commercial_score'])} and a corrected "
        f"total of {money(b)}."
        for b in others
    )
    named = [str(f.get("title")) for f in rules] + [
        f"{f.get('count')} {_ai_kind(f, arabic=False)} "
        f"finding{'' if str(f.get('count')) == '1' else 's'} "
        f"on {f.get('bidder') or 'the tender documents'}"
        for f in ai
    ]
    findings = (
        "Before an award, the committee should resolve the open high-severity findings: "
        + "; ".join(named)
        + "."
        if named
        else "There are no open high-severity findings."
    )
    return "\n\n".join(
        p
        for p in (
            "Demo draft written by the demo company's scripted assistant, not by an AI model, "
            "from the stored evaluation results only.",
            lead,
            rest,
            findings,
            "This is a draft. The decision is the tender committee's.",
        )
        if p
    )


# (material, price text, page title, address): the demo's web price signals. ``example.com`` is
# reserved, so a demo link never points at a real supplier's page.
DEMO_SIGNALS: tuple[tuple[str, str, str, str], ...] = (
    (
        "Ready-mix concrete C35",
        "Demo: SAR 255–275 per m³ delivered, Riyadh",
        "Demo price list — ready-mix concrete",
        "https://example.com/demo/ready-mix-concrete",
    ),
    (
        "Reinforcing steel (rebar) 12–32 mm",
        "Demo: SAR 2,650–2,850 per tonne",
        "Demo market report — steel",
        "https://example.com/demo/rebar",
    ),
    (
        "Ordinary Portland cement",
        "Demo: SAR 14–16 per 50 kg bag",
        "Demo price list — cement",
        "https://example.com/demo/cement",
    ),
    (
        "Concrete blocks 20 cm",
        "Demo: SAR 3.2–3.8 per block",
        "Demo price list — blockwork",
        "https://example.com/demo/blocks",
    ),
)


def _cite(doc: SourceDocument, text: str, page: int = 1) -> Citation:
    return Citation(doc.document_id, doc.title, page, page, text)


def _planted(finding: DemoCitedFinding, doc: SourceDocument) -> ExtractedRecord:
    fields = {
        "kind": finding.kind,
        "severity": finding.severity,
        "title": finding.title,
        "detail": finding.detail,
    }
    return ExtractedRecord(fields=fields, citations=[_cite(doc, finding.quote, finding.page)])


def _done(records: list[ExtractedRecord]) -> ExtractResult:
    return ExtractResult("done", records, 0, MODEL, 0, 0)


class ScriptedDemoBackend:
    """The demo company's backend (see the module docstring)."""

    def __init__(self, truth: DemoTruth) -> None:
        self.truth = truth
        # The demo letter this backend last read: a bid analysis reads the letter, then asks
        # for the library matches of the same bid, on the same backend.
        self._last_letter: str | None = None

    async def aclose(self) -> None:
        """Nothing to release; present to satisfy the backend protocol."""

    async def ask(self, req: AskRequest) -> AskResult:
        if req.task == ESCALATION_SUGGEST_TASK:
            return AskResult("answered", [AnswerPart(ESCALATION_SUGGEST_ANSWER, [])], MODEL, 0, 0)
        if req.task == STATUS_SUMMARY_TASK:
            return AskResult(
                "answered", [AnswerPart(status_summary_answer(req.question), [])], MODEL, 0, 0
            )
        if req.task == ESCROW_REPORT_TASK:
            arabic = "Write Arabic only" in req.instructions
            text = ESCROW_REPORT_AR if arabic else ESCROW_REPORT_EN
            return AskResult("answered", [AnswerPart(text, [])], MODEL, 0, 0)
        if req.task == RECOMMENDATION_TASK:
            arabic = "Write Arabic only" in req.instructions
            text = recommendation_draft(req.question, arabic) or (
                RECOMMENDATION_AR if arabic else RECOMMENDATION_EN
            )
            return AskResult("answered", [AnswerPart(text, [])], MODEL, 0, 0)
        if req.task == BID_CLARIFICATIONS_TASK:
            arabic = "Write Arabic only" in req.instructions
            text = CLARIFICATIONS_AR if arabic else CLARIFICATIONS_EN
            return AskResult("answered", [AnswerPart(text, [])], MODEL, 0, 0)
        if req.task == TENDER_QUESTION_TASK:
            # The answer's language is the instructions' (the message may hold earlier
            # exchanges in the other language).
            arabic = "Answer in Arabic only" in req.instructions
            citations = (
                [_cite(req.documents[0], "Demo citation: page 1 of the document.")]
                if req.documents
                else []
            )
            text = TENDER_ANSWER_AR if arabic else TENDER_ANSWER
            return AskResult("answered", [AnswerPart(text, citations)], MODEL, 0, 0)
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
            return self._tender_check(req) or self._findings(
                req, TENDER_FINDINGS, "Demo tender document, page 1."
            )
        if req.task == BID_ANALYSIS_TASK:
            return self._bid_letter(req) or self._findings(
                req, BID_FINDINGS, "Demo bid letter, page 1."
            )
        if req.task == BID_PDF_EXTRACT_TASK:
            return self._findings(req, PRICED_ROWS, "Demo priced BOQ, page 1.")
        if req.task == FINDING_VERIFY_TASK:
            return self._verify(req)
        if req.task == BID_RISK_CHECK_TASK:
            return self._exposure(req)
        if req.task == OUTLIER_EXPLAIN_TASK:
            return self._explanations(req)
        return _done([])

    @staticmethod
    def _explanations(req: ExtractRequest) -> ExtractResult:
        """The outlier explanations: each outlier listed gets one demo note citing page 1 of the
        first document sent."""
        if not req.documents:
            return _done([])
        cite = _cite(req.documents[0], "Demo document: the scope that explains the price.")
        return _done(
            [
                ExtractedRecord(
                    fields={"finding": key, "explanation": DEMO_OUTLIER_NOTE},
                    citations=[cite],
                )
                for key in outlier_ids(req.instructions)
            ]
        )

    @staticmethod
    def _verify(req: ExtractRequest) -> ExtractResult:
        """The checking pass: every candidate listed is supported."""
        if not req.documents:
            return _done([])
        cite = _cite(req.documents[0], "Demo citation: the finding's own passage.")
        return _done(
            [
                ExtractedRecord(
                    fields={"finding": key, "verdict": "supported", "reason": DEMO_SUPPORTED},
                    citations=[cite],
                )
                for key in candidate_ids(req.instructions)
            ]
        )

    def _exposure(self, req: ExtractRequest) -> ExtractResult:
        """The cross-check: the demo bid's planted exposure when its letter (sent last) is
        known, else one generic demo exposure citing page 1 of the first contract document and
        of the letter."""
        if len(req.documents) < 2:
            return _done([])
        contract, letter = req.documents[0], req.documents[-1]
        tender = self.truth.tender
        planted = None if tender is None else tender.exposures.get(letter.title)
        if planted is not None:
            doc = next((d for d in req.documents[:-1] if d.title == planted.contract_title), None)
            if doc is not None:
                fields = {
                    "kind": "exposure",
                    "severity": "high",
                    "title": planted.title,
                    "clause": planted.clause,
                    "exclusion": planted.exclusion,
                    "detail": planted.detail,
                }
                citations = [
                    _cite(doc, planted.contract_quote, planted.contract_page),
                    _cite(letter, planted.letter_quote, planted.letter_page),
                ]
                return _done([ExtractedRecord(fields=fields, citations=citations)])
        citations = [
            _cite(contract, "Demo contract: the contractor bears the risk of ground conditions."),
            _cite(letter, "Demo letter: our price excludes unforeseen ground conditions."),
        ]
        return _done([ExtractedRecord(fields=dict(DEMO_EXPOSURE), citations=citations)])

    def _tender_check(self, req: ExtractRequest) -> ExtractResult | None:
        """The demo tender's planted findings, when its documents are among those sent."""
        tender = self.truth.tender
        if tender is None:
            return None
        by_title = {doc.title: doc for doc in req.documents}
        records = [
            _planted(f, by_title[f.document_title])
            for f in tender.check
            if f.document_title in by_title
        ]
        return _done(records) if records else None

    def _bid_letter(self, req: ExtractRequest) -> ExtractResult | None:
        """A demo bidder's letter's findings (none for a clean letter); None for any other."""
        tender = self.truth.tender
        if tender is None or not req.documents:
            return None
        doc = req.documents[0]
        if doc.title not in tender.letters:
            return None
        self._last_letter = doc.title
        return _done([_planted(f, doc) for f in tender.letters[doc.title]])

    def _bid_match(self, req: MatchRequest) -> MatchResult:
        """The planted library matches of the bid whose letter was just read, among the items
        and entries offered (an item is sent as "ref — description — unit", an entry as
        "code — description — unit")."""
        tender = self.truth.tender
        planted = (
            ()
            if tender is None or self._last_letter is None
            else tender.matches.get(self._last_letter, ())
        )
        pairs = []
        for ref, description in planted:
            left = next((i for i in req.left if i.text.startswith(f"{ref} — ")), None)
            right = next((i for i in req.right if f" — {description} — " in i.text), None)
            if left is not None and right is not None:
                pairs.append(
                    MatchedPair(left.key, right.key, "high", "The same work and the same unit.")
                )
        return MatchResult("done", pairs, MODEL, 0, 0)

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
                        "claimed_days": "" if e.claimed_days is None else str(e.claimed_days),
                        "activity_codes": ", ".join(e.activity_codes),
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
        if req.task == BID_MATCH_TASK:
            return self._bid_match(req)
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

    async def research(self, req: ResearchRequest) -> ResearchResult:
        if req.task != MARKET_SIGNALS_TASK:
            return ResearchResult("done", [], MODEL, 0, 0)
        records = [
            ResearchRecord(
                fields={"material": material, "price_text": price},
                citations=[WebCitation(url=url, title=title, cited_text=price)],
            )
            for material, price, title, url in DEMO_SIGNALS
        ]
        return ResearchResult("done", records, MODEL, 0, 0)

    async def converse(self, req: ConverseRequest) -> AsyncGenerator[ConverseEvent, None]:
        """The demo's agent: ``agent_review`` gets a fixed verdict, ``agent_summary`` a short
        note, and a turn is scripted (``_agent_step``) from the tool results it already has."""
        if req.task == AGENT_REVIEW_TASK:
            events = _review_events(req)
        elif req.task == AGENT_SUMMARY_TASK:
            events = [TextDelta("Earlier turns: levelling and past rates were read."), _end()]
        else:
            events = _agent_step(req)
        for event in events:
            yield event


def _end(stop: StopReason = "end_turn") -> TurnEnd:
    return TurnEnd(stop, 0, 0, MODEL)


# --- the demo agent (tender agent, spec 5.7) --------------------------------------------------

_BID_LINE = re.compile(r"^(B\d+): (.+)$", re.MULTILINE)
_REVIEW_ARABIC = "reasons in Arabic"


def _arabic(system: str) -> bool:
    return ANSWER_LANGUAGE_LINE.format(language="Arabic") in system


def _head(content: str) -> dict[str, Any]:
    """The JSON head of a tool result (its first line), or nothing when it is cut or not JSON."""
    try:
        head = json.loads(content.split("\n", 1)[0])
    except ValueError:
        return {}
    return head if isinstance(head, dict) else {}


def _current_results(messages: list[ConverseMessage]) -> list[ToolResult]:
    """The tool results of the turn in progress: those after the last user message."""
    results: list[ToolResult] = []
    for message in reversed(messages):
        if message.role == "user":
            break
        results[:0] = message.tool_results
    return results


def _front_ref(messages: list[ConverseMessage]) -> str | None:
    """The bid ref (B<n>) of the front-loaded demo bidder in any earlier levelling result."""
    for message in messages:
        for result in message.tool_results:
            for ref, name in cast(list[tuple[str, str]], _BID_LINE.findall(result.content)):
                if name.strip() == TENDER_FRONT:
                    return ref
    return None


def _agent_step(req: ConverseRequest) -> list[ConverseEvent]:
    """One model step of the demo tender's agent. The first message of the person: step 1 reads
    the levelling and the past rates, step 2 calculates the spread of the bids' corrected
    totals, step 3 answers from those results. The second message: the risk check of the
    front-loaded bid is proposed (an action ends the turn); the levelling is read first when it
    is not in the history. Any later message gets a short answer."""
    users = sum(m.role == "user" for m in req.messages)
    results = _current_results(req.messages)
    arabic = _arabic(req.system)
    if users == 1:
        return _first_turn(results, arabic)
    if users == 2:
        ref = _front_ref(req.messages)
        if ref is None and not results:
            return [ToolCallEvent(ToolCall("demo-lv", "get_levelling", {})), _end("tool_use")]
        ref = ref or _front_ref([ConverseMessage("tool", tool_results=results)]) or "B1"
        text = (
            f"سأقترح فحص المخاطر لخطاب {TENDER_FRONT} ({ref}). يحتاج إلى تأكيد شخص."
            if arabic
            else f"I will propose the risk check of {TENDER_FRONT}'s letter ({ref}). "
            "A person must confirm it."
        )
        return [
            TextDelta(text),
            ToolCallEvent(ToolCall("demo-rc", "run_risk_check", {"bid_id": ref})),
            _end("tool_use"),
        ]
    return [TextDelta(f"{'تم.' if arabic else 'Done.'}\n{RECOMMENDS_LINE} none"), _end()]


def _first_turn(results: list[ToolResult], arabic: bool) -> list[ConverseEvent]:
    if not results:
        return [
            ToolCallEvent(ToolCall("demo-lv", "get_levelling", {})),
            ToolCallEvent(ToolCall("demo-pr", "get_past_rates", {"query": "concrete"})),
            _end("tool_use"),
        ]
    bids = [b for b in _head(results[0].content).get("bids") or [] if isinstance(b, dict)]
    totals = [
        (str(b["totals"]["corrected"]), str(b["id"]))
        for b in bids
        if (b.get("totals") or {}).get("corrected") is not None
    ]
    totals.sort(key=lambda t: Decimal(t[0]))
    if len(results) == 2 and len(totals) >= 2:
        low, high = totals[0][0], totals[-1][0]
        expression = f"({high} - {low}) / {low} * 100"
        return [
            ToolCallEvent(ToolCall("demo-calc", "calculate", {"expression": expression})),
            _end("tool_use"),
        ]
    return [TextDelta(_first_answer(results, totals, arabic)), _end()]


def _first_answer(results: list[ToolResult], totals: list[tuple[str, str]], arabic: bool) -> str:
    """The answer of step 3, quoting only figures the tool results hold."""
    names = dict(_BID_LINE.findall(results[0].content))
    rates = _head(results[1].content).get("rates") if len(results) > 1 else None
    rate = rates[0] if isinstance(rates, list) and rates and isinstance(rates[0], dict) else None
    calc = _head(results[2].content).get("result") if len(results) > 2 else None
    lines: list[str] = []
    if len(totals) >= 2:
        (low, low_ref), (high, high_ref) = totals[0], totals[-1]
        low_name, high_name = names.get(low_ref, low_ref), names.get(high_ref, high_ref)
        lines.append(
            f"أقل إجمالٍ مصحح هو {low} ({low_name}) وأعلاه {high} ({high_name})."
            if arabic
            else f"The lowest corrected total is {low} ({low_name}) and the highest is {high} "
            f"({high_name})."
        )
    if calc is not None:
        spread = format(Decimal(str(calc)).quantize(Decimal("0.1"), ROUND_HALF_UP), "f")
        lines.append(
            f"الفرق بينهما {spread}% من الأقل (محسوب بالآلة الحاسبة)."
            if arabic
            else f"The spread is {spread}% of the lowest (from the calculator)."
        )
    if rate is not None:
        lines.append(
            f"أقرب سعر سابق: {rate['rate']} {rate['currency']} لكل {rate['unit']}."
            if arabic
            else f"The nearest past rate is {rate['rate']} {rate['currency']} per {rate['unit']}."
        )
    lines.append(
        f"أقترح تشغيل فحص المخاطر لخطاب {TENDER_FRONT}."
        if arabic
        else f"I suggest the risk check of {TENDER_FRONT}'s letter next."
    )
    lines.append(f"{RECOMMENDS_LINE} none")
    return "\n".join(lines)


def _review_events(req: ConverseRequest) -> list[ConverseEvent]:
    """The second opinion: it agrees, except on an answer that proposed the risk check, where it
    disagrees with a reason (so the demo shows a disagreement)."""
    text = req.messages[0].text if req.messages else ""
    arabic = _REVIEW_ARABIC in req.system
    if "TOOL RESULT (run_risk_check)" in text:
        reason = (
            "الإجراء المقترح يعتمد على فحص لم يُشغَّل بعد، "
            "ولا تثبت نتائج الأدوات أن هذا العرض هو الأولى بالفحص."
            if arabic
            else "The proposal rests on a check that has not run yet; the tool results do not "
            "show that this bid is the one to check first."
        )
        return [TextDelta(f"VERDICT: disagrees\nREASONS: {reason}"), _end()]
    reason = (
        "الأرقام المذكورة مطابقة لنتائج الأدوات."
        if arabic
        else "The figures quoted match the tool results."
    )
    return [TextDelta(f"VERDICT: agrees\nREASONS: {reason}"), _end()]


@lru_cache(maxsize=8)
def _truth(seed_day: date, seed: int) -> DemoTruth:
    return build_demo_truth(seed_day, seed)


def demo_backend(seed_day: date | None, seed: int | None) -> ScriptedDemoBackend:
    """The demo company's backend, its truth rebuilt from the seed's day and number (cached in
    the process). Before the first seed (no day stored) it knows nothing and proposes nothing."""
    if seed_day is None:
        return ScriptedDemoBackend(EMPTY_TRUTH)
    return ScriptedDemoBackend(_truth(seed_day, DEMO_SEED if seed is None else seed))
