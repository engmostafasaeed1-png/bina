"""Prompt text for the PMO model steps.

The records belong to one project and the platform serves every side of a contract
(contractor, developer, the developer's engineer), so no prompt assumes whose records they are.
"""

LINK_MATCH_TASK = "pmo_link_match"

LINK_MATCH_INSTRUCTIONS = """\
You help a project controls team connect this project's schedule, correspondence, change \
records and cost. Below are two lists from one construction project. The left items are \
activities of the project's P6 schedule, each written as "activity code — activity name — WBS \
name". The right items are cost elements of the project's ERP, each written as "cost element \
code — name".

Pair an activity with a cost element when the activity's work is plausibly costed under that \
element: the same scope, trade, area or deliverable, even when the two systems word it \
differently, abbreviate it, or use different languages (English and Arabic). An activity may \
pair with several elements and an element with several activities.

Rules:
- Use only the item text. Never invent items, codes or aliases.
- Leave an item unpaired when nothing fits; do not force a pair.
- confidence: high when the scope is clearly the same, medium when it is likely, low when it is \
only plausible.
- reason: one short sentence naming what the two have in common.
- A person reviews every pair before it is used.
"""
