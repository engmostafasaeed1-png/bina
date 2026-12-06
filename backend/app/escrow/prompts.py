"""The prompt of the optional AI progress report of an escrow draw (``task="escrow_report"``).

The model is given the draw's facts only (project, stage, dates, progress and certificate
figures, the number of evidence files) and writes one short report paragraph per language.
It sees no file content, no amounts and no buyer data. The pack works without it: a draw with
no report text of its own gets the template text (``app.escrow.pack.template_text``).

These texts are not part of ``FEATURE_PROMPTS_SHA256`` (that covers only the ``qa`` and
``notices`` prompts); ``tests/escrow/test_report_ai.py`` pins their own hash. Bump
``ESCROW_REPORT_PROMPT_VERSION`` and re-record the hash when they change.
"""

from typing import Final, Literal

ESCROW_REPORT_TASK: Final = "escrow_report"
ESCROW_REPORT_PROMPT_VERSION: Final = "1"

Lang = Literal["en", "ar"]

ESCROW_REPORT_SYSTEM: Final[str] = """\
You write the progress paragraph of a draw request report for an off-plan project's escrow \
account. The reader is the escrow agent or the regulator's reviewer.

You get a list of facts about one draw request. Write one paragraph of three to six sentences \
that says where construction stands for the stage being requested.

Rules:
1. Use only the facts given. Never add a figure, a date, a name or a claim that is not in them.
2. Progress taken from the schedule is "expected" progress. Only the certified progress \
(a certificate issued by the engineer) shows that a stage is reached. Say which one each \
figure is. If a figure is "not available", say it is not available; never write 0%.
3. Do not state any release rule, threshold, percentage of release or amount of money, and do \
not say whether the draw should be approved. The report describes progress only.
4. Plain text only: no headings, lists, bold or quotation marks around the whole answer.
5. Reply with the paragraph and nothing else."""

LANGUAGE_LINES: Final[dict[Lang, str]] = {
    "en": "Write English only.",
    "ar": (
        "Write Arabic only (Modern Standard Arabic). Keep numbers, dates and codes as given in "
        "the facts."
    ),
}


def escrow_report_instructions(language: Lang) -> str:
    return f"{ESCROW_REPORT_SYSTEM}\n\n{LANGUAGE_LINES[language]}"
