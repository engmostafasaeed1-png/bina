"""The four jobs the AI does, and which job each task name belongs to.

A task is the label a feature puts on a call (``AskRequest.task`` and its siblings). A job is
what the platform owner routes: each job has a primary provider and an optional fallback.
"""

from typing import Final, Literal, get_args

Job = Literal["questions", "reading", "drafting", "links"]

JOBS: Final[tuple[Job, ...]] = get_args(Job)

# Jobs whose answers carry citations, so their provider must pass the citation check.
CITED_JOBS: Final[frozenset[Job]] = frozenset({"questions", "reading", "drafting"})

# The job whose evaluation gates a job. Drafting is held to the reading gate: a model that
# cannot read letters faithfully must not draft them.
GATE_JOB: Final[dict[Job, Job]] = {
    "questions": "questions",
    "reading": "reading",
    "drafting": "reading",
    "links": "links",
}

_TASK_JOB: Final[dict[str, Job]] = {
    "ask_document": "questions",
    "notice_register": "reading",
    "letter_events": "reading",
    "notice_letter": "drafting",
    "pmo_link_match": "links",
}


class UnknownTask(ValueError):
    """A call named a task that no job covers."""


def job_of(task: str) -> Job:
    try:
        return _TASK_JOB[task]
    except KeyError:
        raise UnknownTask(task) from None


# The version of the quote-and-verify prompt. An evaluation result counts as current only when
# it was run with this version (and on the provider's present model).
QV_PROMPT_VERSION: Final = "1"
