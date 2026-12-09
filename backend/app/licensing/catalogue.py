"""The module catalogue: which module keys exist and which module each AI job belongs to.

Imported by the vendor tool, so it must not import `app.config` or the database layer.
"""

from typing import TYPE_CHECKING, Literal, get_args

if TYPE_CHECKING:
    from app.worker.queue import JobKind

ModuleKey = Literal[
    "notices_claims",
    "tender_analysis",
    "contract_risk",
    "quote_levelling",
    "pmo",
    "offplan_escrow",
    "price_escalation",
]
MODULES: tuple[ModuleKey, ...] = get_args(ModuleKey)
# Core (sign-in, projects, documents, settings, the licence screen, Q&A) is always on.
Scope = ModuleKey | Literal["core"]

# Modules whose existing data stays readable after a renewal drops them (owner decision 7).
READABLE_WHEN_DROPPED: frozenset[ModuleKey] = frozenset({"notices_claims"})

JOB_MODULES: "dict[JobKind, ModuleKey]" = {
    "extract_register": "notices_claims",
    "read_letter": "notices_claims",
    "draft_letter": "notices_claims",
    "pmo_import": "pmo",
    "pmo_propose_links": "pmo",
    "tender_check": "tender_analysis",
    "bid_analysis": "tender_analysis",
    "tender_recommendation": "tender_analysis",
    "bid_pdf_extract": "tender_analysis",
    "tender_question": "tender_analysis",
    "bid_clarifications": "tender_analysis",
    "bid_risk_check": "tender_analysis",
    "outlier_explain": "tender_analysis",
    "market_signals": "tender_analysis",
    "agent_turn": "tender_analysis",
    "agent_review": "tender_analysis",
    "escrow_report": "offplan_escrow",
    "escalation_suggest": "price_escalation",
    "status_summary": "pmo",
    "pmo_agent_turn": "pmo",
}
# Jobs that more than one module may run: the P6 import also serves the off-plan escrow module,
# which is sold alone (without ``pmo``). A job listed here runs when any of its modules is licensed.
JOB_ANY_MODULES: "dict[JobKind, tuple[ModuleKey, ...]]" = {
    "pmo_import": ("pmo", "offplan_escrow"),
    "status_summary": ("pmo", "notices_claims"),
}
