"""The five jobs the AI does, and which job each task name belongs to.

A task is the label a feature puts on a call (``AskRequest.task`` and its siblings). A job is
what the platform owner routes: each job has a primary provider and an optional fallback.
"""

from typing import Final, Literal, get_args

Job = Literal[
    "questions",
    "reading",
    "drafting",
    "links",
    "analysis",
    "agent",
    "agent_fast",
    "agent_quick",
    "agent_review",
]

JOBS: Final[tuple[Job, ...]] = get_args(Job)

# Jobs whose answers carry citations, so their provider must pass the citation check.
CITED_JOBS: Final[frozenset[Job]] = frozenset(
    {"questions", "reading", "drafting", "analysis", "agent", "agent_quick", "agent_review"}
)

# The job whose evaluation gates a job. Drafting is held to the reading gate: a model that
# cannot read letters faithfully must not draft them. Tender analysis (the deep model reading
# tender documents and bid letters with citations) is a reading task too, so it has the same
# gate: there is no separate tender evaluation set.
GATE_JOB: Final[dict[Job, Job]] = {
    "questions": "questions",
    "reading": "reading",
    "drafting": "reading",
    "links": "links",
    "analysis": "reading",
    "agent": "reading",
    "agent_fast": "reading",
    "agent_quick": "reading",
    "agent_review": "reading",
}

_TASK_JOB: Final[dict[str, Job]] = {
    "ask_document": "questions",
    "notice_register": "reading",
    "letter_events": "reading",
    "notice_letter": "drafting",
    "escrow_report": "drafting",
    "escalation_suggest": "analysis",
    "status_summary": "drafting",
    "pmo_link_match": "links",
    "tender_check": "analysis",
    "bid_analysis": "analysis",
    "bid_library_match": "analysis",
    "tender_recommendation": "analysis",
    "bid_pdf_extract": "analysis",
    "tender_question": "analysis",
    "bid_clarifications": "analysis",
    "bid_risk_check": "analysis",
    "outlier_explain": "analysis",
    "finding_verify": "analysis",
    "market_signals": "analysis",
    "agent_web_search": "analysis",  # the agent's search_web: web research like market_signals
    "agent_turn": "agent",
    "agent_summary": "agent_fast",
    "agent_review": "agent_review",
    "pmo_agent_quick": "agent_quick",
    "pmo_agent_deep": "agent",
}


# The eval job that gates tool use (a small scripted tool-calling task, ``evals.tools``) for
# providers that are not Claude. It is an ``ai_eval_results.job`` value only, not a routed
# ``Job``: nothing is routed to it, so it is not in ``JOBS`` and has no ``GATE_JOB`` entry.
TOOLS_EVAL_JOB: Final = "tools"

# The version of the tools check's own cases and prompt (``evals.tools``). A tools result counts
# as current only when it was run with this version; bump it when that check changes. It is
# separate from ``QV_PROMPT_VERSION``: quote-and-verify changes say nothing about tool use.
TOOLS_EVAL_VERSION: Final = "1"

# The agent's jobs that call tools: on a provider that is not Claude they need a current pass
# on ``TOOLS_EVAL_JOB`` as well as on their ``GATE_JOB`` when cited (spec 5.8.1). Only ``agent``
# calls tools: ``agent_fast`` (history summaries) and ``agent_review`` (the second opinion, sent
# with ``tools=[]``) call none, so they are not held to it, and a second opinion may come from
# any provider that passed the reading check. The PMO agent's quick tier (``agent_quick``) calls
# tools like ``agent`` does.
TOOL_JOBS: Final[frozenset[Job]] = frozenset({"agent", "agent_quick"})


def eval_version(eval_job: str) -> str:
    """The prompt version a result on ``eval_job`` must carry to be current."""
    return TOOLS_EVAL_VERSION if eval_job == TOOLS_EVAL_JOB else QV_PROMPT_VERSION


class UnknownTask(ValueError):
    """A call named a task that no job covers."""


def job_of(task: str) -> Job:
    try:
        return _TASK_JOB[task]
    except KeyError:
        raise UnknownTask(task) from None


# The version of the prompts an accuracy pass measured. An evaluation result counts as current
# only when it was run with this version (and on the provider's present model and address).
#
# Bump it whenever the quote-and-verify prompt changes, AND whenever a feature prompt the gated
# jobs send changes: ``app/qa/prompts.py`` (questions) or ``app/notices/prompts.py`` (register,
# letter reading, drafting). A pass measured on the old prompts says nothing about the new
# ones. ``FEATURE_PROMPTS_SHA256`` is the SHA-256 of those prompt texts as of this version;
# ``tests/ai/test_jobs.py`` fails when they change, until the version is bumped and the new
# hash recorded here.
QV_PROMPT_VERSION: Final = "2"
FEATURE_PROMPTS_SHA256: Final = "b144c342d4b97e4ac4ef599e212202709f7f6e9793665dedd66706706ef022d9"
