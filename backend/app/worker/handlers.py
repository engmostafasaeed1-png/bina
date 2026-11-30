"""Job handlers by kind and the context they get.

The worker holds no transaction while a handler runs. A handler opens its own short
``tenant_session(job.tenant_id)`` transaction for each step (load under RLS, call the model with
no connection held, store results in a new transaction), as ``app.qa.service`` does.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from app.ai.gateway import BackendResolver
from app.directory import Directory
from app.documents.storage import ObjectStore
from app.mail import Mailer
from app.notices.drafting import draft_letter
from app.notices.drafting import mark_failed as mark_draft_failed
from app.notices.letters import mark_failed as mark_letter_failed
from app.notices.letters import read_letter
from app.notices.register import extract_register
from app.notices.register import mark_failed as mark_register_failed
from app.pmo import cost as _cost  # noqa: F401  (registers the ERP importer)
from app.pmo import mail as _mail  # noqa: F401  (registers the Aconex importer)
from app.pmo import schedule as _schedule  # noqa: F401  (registers the P6 importers)
from app.pmo import unifier as _unifier  # noqa: F401  (registers the Unifier importer)
from app.pmo.links import propose_links_job, skip_proposals
from app.pmo.runner import mark_import_failed, run_import
from app.tenders.agent import after_tender_run, agent_turn, mark_turn_failed
from app.tenders.agent_models import AgentMessage
from app.tenders.ai_jobs import (
    bid_analysis,
    bid_pdf_extract,
    tender_check,
    tender_recommendation,
)
from app.tenders.ai_jobs import mark_failed as mark_tender_run_failed
from app.tenders.deep_jobs import (
    bid_clarifications,
    bid_risk_check,
    outlier_explain,
    tender_question,
)
from app.tenders.market import mark_market_run_failed, market_signals
from app.worker.ai_jobs import mark_row_failed
from app.worker.queue import ClaimedJob, JobKind


@dataclass
class WorkerContext:
    """Process-wide services shared by every handler."""

    store: ObjectStore
    # the model backend of each job's company: ``await ctx.backends.for_tenant(job.tenant_id)``
    backends: BackendResolver
    directory: Directory
    mailer: Mailer


Handler = Callable[[ClaimedJob, WorkerContext], Awaitable[None]]


NOT_BUILT = "not_built"
AGENT_STREAMING = ("streaming",)


async def mark_agent_message_failed(job: ClaimedJob, code: str) -> None:
    """Mark the job's agent message ``error`` with ``code`` (``ref_id`` is the message).

    Only a message still ``streaming`` changes, so a finished answer is never overwritten
    (a review job's subject is an answer that is already ``done``).
    """
    await mark_row_failed(job, AgentMessage.status, AGENT_STREAMING, code, failed="error")


async def agent_not_built(job: ClaimedJob, ctx: WorkerContext) -> None:
    """An agent job whose handler is not built yet: its message ends ``error``, ``not_built``."""
    await mark_agent_message_failed(job, NOT_BUILT)


# Later tasks register their handlers here; the worker only claims kinds that have one.
HANDLERS: dict[JobKind, Handler] = {
    "extract_register": extract_register,
    "read_letter": read_letter,
    "draft_letter": draft_letter,
    "pmo_import": run_import,
    "pmo_propose_links": propose_links_job,
    "tender_check": tender_check,
    "bid_analysis": bid_analysis,
    "tender_recommendation": tender_recommendation,
    "bid_pdf_extract": bid_pdf_extract,
    "bid_risk_check": bid_risk_check,
    "outlier_explain": outlier_explain,
    "tender_question": tender_question,
    "bid_clarifications": bid_clarifications,
    "market_signals": market_signals,
    "agent_turn": agent_turn,
    # Placeholder: marks its message ``error`` with ``not_built`` until its task replaces it.
    "agent_review": agent_not_built,
}

# Marks a job's subject row failed (``error_code`` = the licence reason) when the worker skips the
# job because its module is not licensed. Every kind in HANDLERS needs one (a no-op for a job with
# no subject row).
ON_SKIP: dict[JobKind, Callable[[ClaimedJob, str], Awaitable[None]]] = {
    "extract_register": mark_register_failed,
    "read_letter": mark_letter_failed,
    "draft_letter": mark_draft_failed,
    "pmo_import": mark_import_failed,
    "pmo_propose_links": skip_proposals,  # no subject row: the job itself ends skipped
    "tender_check": mark_tender_run_failed,
    "bid_analysis": mark_tender_run_failed,
    "tender_recommendation": mark_tender_run_failed,
    "bid_pdf_extract": mark_tender_run_failed,
    "tender_question": mark_tender_run_failed,
    "bid_clarifications": mark_tender_run_failed,
    "bid_risk_check": mark_tender_run_failed,
    "outlier_explain": mark_tender_run_failed,
    "market_signals": mark_market_run_failed,
    "agent_turn": mark_turn_failed,
    "agent_review": mark_agent_message_failed,
}

# Run after a job of these kinds, once its handler returned or raised, or its skip was marked
# (best effort; never fails the job). A tender run's job lets a confirmed agent action waiting
# for that run hand its outcome to the agent (``after_tender_run`` checks the run finished).
AFTER: dict[JobKind, Callable[[ClaimedJob], Awaitable[None]]] = {
    kind: after_tender_run
    for kind in (
        "tender_check",
        "bid_risk_check",
        "outlier_explain",
        "bid_clarifications",
        "tender_recommendation",
    )
}
