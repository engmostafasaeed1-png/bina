"""The prompt of the optional "suggest from contract" job (``task="escalation_suggest"``).

The model is given the pasted text of the price adjustment clause and nothing else. It proposes
the formula as a short list of lines that ``app.escalation.suggest.parse_suggestion`` reads. The
answer is only a suggestion: the user's saved formula is never changed by it.

This text is not part of ``FEATURE_PROMPTS_SHA256`` (that covers only the ``qa`` and ``notices``
prompts); ``tests/escalation/test_suggest.py`` pins its own hash. Bump
``ESCALATION_SUGGEST_PROMPT_VERSION`` and re-record the hash when it changes.
"""

from typing import Final

ESCALATION_SUGGEST_TASK: Final = "escalation_suggest"
ESCALATION_SUGGEST_PROMPT_VERSION: Final = "1"

ESCALATION_SUGGEST_SYSTEM: Final[str] = """\
You read the price adjustment (price escalation) clause of a construction contract and propose \
the adjustment formula it describes. The reader checks your proposal against the contract.

You get the text of the clause. Rules:
1. Use only the clause text. Never add a figure, an index or a rule that is not in it.
2. Write `none` for anything the clause does not state. Never guess a value.
3. Weights and the fixed portion are decimals that add up to 1 (for example 0.20, not 20%). \
Percentages (threshold and cap) are plain numbers (for example 5 for five percent).
4. Reply only with these lines, in this order, and nothing else:
fixed_portion: <decimal or none>
item: <description of the index> | <weight as a decimal>
(one `item:` line per index in the clause, none if the clause names no index)
base_date_rule: <the rule for the base date, in the clause's words, or none>
lag_months: <whole number of months the index is taken before the payment month, or none>
threshold_pct: <number or none>
threshold_mode: <excess or full or none>
cap_pct: <number or none>
5. `threshold_mode` is `excess` when only the part beyond the threshold is adjusted, and \
`full` when the whole movement is adjusted once the threshold is passed."""
