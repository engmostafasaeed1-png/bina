"""Links between systems: rule proposals, the proposal job, and the confirmed links Plan 05 reads.

A link joins two records of one project that come from different systems:

- ``activity_cost_element``: a P6 activity (by its activity **code**, stable across updates)
  and an ERP cost element;
- ``mail_unifier``: an Aconex mail and a Unifier record;
- ``unifier_cost_element``: a Unifier change order or variation and a cost element.

Rules and the model only ever *propose*. A person confirms or rejects (the
links API); a rejected link stays, so its pair is never proposed again. Links do not depend on
the project's contract role: the same records link the same way on every side of a contract.

``propose_by_rules`` compares codes after ``norm`` (NFKC, Arabic-Indic digits to ASCII, upper
case, every non-alphanumeric character removed), so ``P-1.2.3`` and ``p1.2.3`` match. For an
activity only its best tier is proposed: a code match (high), else a match of its WBS path or
WBS code (medium), else names whose token Jaccard is at least 0.8 (low). The best tier is chosen
among all candidates, before pairs that already exist are left out: a rejected code match does
not let a weaker match of the same activity take its place.

After the rules, the job asks the model (gateway ``match``) to pair the activities and cost
elements that still have no ``activity_cost_element`` link in any status. Only codes and names
(and the activity's WBS name) are sent. Its pairs are stored ``basis="ai"``, ``proposed``. A
transient model failure (one flagged ``retryable``) raises ``JobStepError("ai_unavailable")``
after the rule proposals are committed, so the job is retried, and the links API shows
``ai_unavailable`` once it has failed; an ``ai_unavailable`` not flagged ``retryable`` ends the
job at once. When the company may not use the AI (``no_ai_key``, ``ai_off``,
``spend_cap_reached``) or its provider for this job is off or not cleared (``provider_off``,
``provider_not_passed``), the job ends failed at once with no retries, and the links API shows
that code (``ai_error``).
A refused chunk, or one with a permanent error, is skipped and logged. Only candidate pairs
(a shared name word or code branch) are sent, and a job makes at most
``pmo_ai_match_max_calls`` calls (see "the model" below).

A finished import asks for one ``pmo_propose_links`` job (``request_proposals``) in the
transaction that ends it, so an import that rolls back never queues one.
"""

import asyncio
import json
import logging
import re
import unicodedata
import uuid
from collections import Counter, defaultdict
from collections.abc import AsyncIterator, Collection, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any, Final, cast, get_args

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.gateway import ModelBackend
from app.ai.types import MatchedPair, MatchItem, MatchRequest
from app.config import get_settings
from app.db import tenant_session
from app.pmo.models import Confidence, LinkBasis, LinkKind, PmoLink
from app.pmo.prompts import LINK_MATCH_INSTRUCTIONS, LINK_MATCH_TASK
from app.pmo.reasons import LinkErrorCode, LinkWarningCode
from app.worker import queue
from app.worker.ai_jobs import JobEndedError, JobStepError, run_ai_job
from app.worker.queue import ClaimedJob, JobKind

if TYPE_CHECKING:  # app.worker.handlers imports this module to register the handler
    from app.worker.handlers import WorkerContext

logger = logging.getLogger(__name__)

KINDS: Final[tuple[LinkKind, ...]] = get_args(LinkKind)
JOB_KIND: Final[JobKind] = "pmo_propose_links"
NAME_MATCH_MIN: Final = (4, 5)  # token Jaccard of at least 4/5 = 0.8 (kept as a fraction)
MIN_SUBJECT_NUMBER: Final = 3  # a shorter record number would be found in almost any subject
COST_CATEGORIES: Final = ("change_order", "variation")
BATCH: Final = 2000
MATCH_LEFT_CHUNK: Final = 150  # activities per model call
MATCH_RIGHT_CHUNK: Final = 300  # cost elements per model call
AI_REASON_MAX: Final = 300  # characters of the model's reason kept on a link
MODEL_TIMEOUT_SECONDS: float = 14 * 60  # under the 15-minute lease, renewed before each call
# The code of a model error worth retrying: one its connector flagged ``retryable`` (rate limit,
# overload, 5xx, connection), or a timeout. An ``ai_unavailable`` not flagged so (a refused
# provider address, no key, a connector fault) would fail every chunk alike: the run ends.
TRANSIENT_MATCH_ERROR: Final = "ai_unavailable"
# the company may not use the AI (the gateway's unavailable codes), or its provider is off or not
# cleared for this job (the router's set-up codes): the job ends at once
LINK_ERROR_CODES: Final = frozenset(get_args(LinkErrorCode))

_DIGITS = str.maketrans(
    "٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹",  # Arabic-Indic, then Extended Arabic-Indic (Persian/Urdu)
    "01234567890123456789",
)
_WORD = re.compile(r"[^\W_]+")  # runs of alphanumeric characters (letters of any script)


def _fold(s: str) -> str:
    return unicodedata.normalize("NFKC", s).translate(_DIGITS).upper()


def norm(s: str) -> str:
    """The comparable form of a code or number: NFKC, ASCII digits, upper case, alphanumerics."""
    return "".join(_WORD.findall(_fold(s)))


def tokens(s: str | None) -> frozenset[str]:
    """The words of a name, folded like ``norm``."""
    return frozenset(_WORD.findall(_fold(s))) if s else frozenset()


@dataclass(frozen=True)
class Proposal:
    kind: LinkKind
    basis: LinkBasis
    confidence: Confidence
    activity_code: str | None = None
    cost_element_id: uuid.UUID | None = None
    mail_id: uuid.UUID | None = None
    unifier_record_id: uuid.UUID | None = None
    reason: str | None = None

    @property
    def pair(self) -> tuple[Any, Any]:
        return pair_of(self.kind, self)


def pair_of(kind: str, row: Any) -> tuple[Any, Any]:
    """The two ends a link of ``kind`` joins (the key of its unique index)."""
    if kind == "activity_cost_element":
        return row.activity_code, row.cost_element_id
    if kind == "mail_unifier":
        return row.mail_id, row.unifier_record_id
    return row.unifier_record_id, row.cost_element_id


@dataclass(frozen=True)
class LinkView:
    """A link as Plan 05 reads it (``confirmed_links``)."""

    id: uuid.UUID
    kind: LinkKind
    activity_code: str | None
    cost_element_id: uuid.UUID | None
    mail_id: uuid.UUID | None
    unifier_record_id: uuid.UUID | None
    basis: LinkBasis
    confidence: Confidence
    reason: str | None
    decided_by: str | None
    decided_at: datetime | None


# --- the rules -----------------------------------------------------------------------------


def _by_code(elements: Iterable[Any]) -> dict[str, list[uuid.UUID]]:
    found: dict[str, list[uuid.UUID]] = defaultdict(list)
    for e in elements:
        if key := norm(e.code):
            found[key].append(e.id)
    return found


class _NameIndex:
    """The cost elements' names, indexed for the 0.8 token Jaccard test (prefix filtering: two
    names whose Jaccard is at least 0.8 share one of their rarest words, ``|x| - ceil(0.8 |x|) +
    1`` of them, under one global order). Built from the elements only, so it stays small
    however many activities are streamed against it."""

    def __init__(self, elements: list[tuple[uuid.UUID, frozenset[str]]]) -> None:
        self._elements = elements
        self._frequency = Counter(w for _, words in elements for w in words)
        self._index: dict[str, list[int]] = defaultdict(list)
        for i, (_, words) in enumerate(elements):
            for w in self._prefix(words):
                self._index[w].append(i)

    def _prefix(self, words: frozenset[str]) -> list[str]:
        ordered = sorted(words, key=lambda w: (self._frequency.get(w, 0), w))
        num, den = NAME_MATCH_MIN
        return ordered[: len(ordered) - (num * len(ordered) + den - 1) // den + 1]

    def matches(self, words: frozenset[str]) -> list[uuid.UUID]:
        """The elements whose name has a token Jaccard of at least 0.8 with ``words``."""
        seen = {i for w in self._prefix(words) for i in self._index.get(w, ())}
        num, den = NAME_MATCH_MIN
        hits = []
        for i in sorted(seen):
            other = self._elements[i][1]
            shared = len(words & other)
            if shared * den >= num * (len(words) + len(other) - shared):
                hits.append(self._elements[i][0])
        return hits


def _activity_proposals(
    activities: Iterable[Any], by_code: Mapping[str, list[uuid.UUID]], names: _NameIndex
) -> list[Proposal]:
    """The proposals of one batch of activities: each gets only its best tier."""
    proposals: list[Proposal] = []
    for a in activities:
        key = norm(a.code)
        if key and (hits := by_code.get(key)):
            proposals += [
                Proposal("activity_cost_element", "code_match", "high", a.code, e) for e in hits
            ]
            continue
        wbs: dict[uuid.UUID, str] = {}
        for value in (a.wbs_path_code, a.wbs_code):  # the path first: it names more
            if value and (wbs_key := norm(value)):
                for e in by_code.get(wbs_key, ()):
                    wbs.setdefault(e, value)
        if wbs:
            proposals += [
                Proposal(
                    "activity_cost_element",
                    "code_match",
                    "medium",
                    a.code,
                    e,
                    reason=f"WBS {value}",
                )
                for e, value in wbs.items()
            ]
            continue
        if words := tokens(a.name):
            proposals += [
                Proposal("activity_cost_element", "name_match", "low", a.code, e)
                for e in names.matches(words)
            ]
    return proposals


def _mail_proposals(mails: list[Any], records: list[Any]) -> list[Proposal]:
    by_number: dict[str, list[uuid.UUID]] = defaultdict(list)
    for m in mails:
        if key := norm(m.mail_number):
            by_number[key].append(m.id)
    best: dict[tuple[uuid.UUID, uuid.UUID], Confidence] = {}
    for r in records:
        for ref in (r.aconex_mail_ref, *r.references):
            if ref and (key := norm(ref)):
                for mail in by_number.get(key, ()):
                    best[mail, r.id] = "high"
    # a record number inside a mail subject: look up every substring of a known length
    numbers: dict[str, list[uuid.UUID]] = defaultdict(list)
    for r in records:
        if len(key := norm(r.record_number)) >= MIN_SUBJECT_NUMBER:
            numbers[key].append(r.id)
    lengths = sorted({len(k) for k in numbers})
    for m in mails:
        subject = norm(m.subject or "")
        for size in lengths:
            for start in range(len(subject) - size + 1):
                for record in numbers.get(subject[start : start + size], ()):
                    best.setdefault((m.id, record), "medium")
    return [
        Proposal("mail_unifier", "reference_match", confidence, mail_id=m, unifier_record_id=r)
        for (m, r), confidence in best.items()
    ]


def _record_proposals(records: list[Any], elements: list[Any]) -> list[Proposal]:
    by_code = _by_code(elements)
    return [
        Proposal(
            "unifier_cost_element", "code_match", "high", cost_element_id=e, unifier_record_id=r.id
        )
        for r in records
        if r.category in COST_CATEGORIES and r.cost_code and (key := norm(r.cost_code))
        for e in by_code.get(key, ())
    ]


async def _rows(session: AsyncSession, sql: str, project_id: uuid.UUID) -> list[Any]:
    return list((await session.execute(text(sql), {"p": project_id})).all())


ACTIVITY_BATCH: Final = 5000  # activities read at a time


async def _activity_batches(
    session: AsyncSession, project_id: uuid.UUID, after: str = "", through: str | None = None
) -> AsyncIterator[list[Any]]:
    """The activities of the update with the latest data date, with their WBS codes, by code in
    batches of ``ACTIVITY_BATCH`` (keyed on the code, unique within an update): a large schedule
    is never held whole. Only codes after ``after`` and, with ``through``, up to it are read."""
    update_id = (
        await session.execute(
            text(
                "select id from schedule_updates where project_id = :p "
                "order by data_date desc limit 1"
            ),
            {"p": project_id},
        )
    ).scalar_one_or_none()
    if update_id is None:
        return
    upper = "" if through is None else "and a.code <= :through "
    while True:
        batch = list(
            (
                await session.execute(
                    text(
                        "select a.code, a.name, w.code as wbs_code, w.path_code as wbs_path_code, "
                        "w.name as wbs_name from schedule_activities a "
                        "left join schedule_wbs w on w.update_id = a.update_id "
                        "and w.source_id = a.wbs_source_id "
                        f"where a.update_id = :u and a.code > :after {upper}"
                        "order by a.code limit :n"
                    ),
                    {"u": update_id, "after": after, "through": through, "n": ACTIVITY_BATCH},
                )
            ).all()
        )
        if not batch:
            return
        yield batch
        after = batch[-1].code


async def _store_proposals(
    session: AsyncSession,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    proposals: list[Proposal],
    counts: dict[str, int],
) -> None:
    """Insert ``proposals`` in batches. A pair that exists in any status (the unique index of
    its kind) is left as it is, so a rejected pair is never proposed again."""
    for start in range(0, len(proposals), BATCH):
        batch = [
            {
                "tenant_id": tenant_id,
                "project_id": project_id,
                "status": "proposed",
                "kind": p.kind,
                "basis": p.basis,
                "confidence": p.confidence,
                "activity_code": p.activity_code,
                "cost_element_id": p.cost_element_id,
                "mail_id": p.mail_id,
                "unifier_record_id": p.unifier_record_id,
                "reason": p.reason,
            }
            for p in proposals[start : start + BATCH]
        ]
        added = await session.execute(
            pg_insert(PmoLink).values(batch).on_conflict_do_nothing().returning(PmoLink.kind)
        )
        for kind in added.scalars():  # a pair a person linked meanwhile is left as it is
            counts[kind] += 1


async def propose_by_rules(
    session: AsyncSession, tenant_id: uuid.UUID, project_id: uuid.UUID
) -> dict[str, int]:
    """Propose the rule links of the project in the caller's transaction; counts by kind.

    Reads the latest update's activities (streamed in batches against small indexes of the cost
    elements; none are read when the project has no cost element), and the current cost
    elements, mails and records. A pair that already exists in any status is never proposed
    again.
    """
    elements = await _rows(
        session,
        "select id, code, name from cost_elements where project_id = :p order by code",
        project_id,
    )
    mails = await _rows(
        session,
        "select id, mail_number, subject from mail_items where project_id = :p "
        "order by mail_number",
        project_id,
    )
    records = await _rows(
        session,
        'select id, category, record_number, cost_code, "references", aconex_mail_ref '
        "from unifier_records where project_id = :p order by bp_type, record_number",
        project_id,
    )
    counts: dict[str, int] = dict.fromkeys(KINDS, 0)
    await _store_proposals(
        session,
        tenant_id,
        project_id,
        [*_mail_proposals(mails, records), *_record_proposals(records, elements)],
        counts,
    )
    if elements:
        by_code = _by_code(elements)
        names = _NameIndex([(e.id, words) for e in elements if (words := tokens(e.name))])
        async for batch in _activity_batches(session, project_id):
            await _store_proposals(
                session, tenant_id, project_id, _activity_proposals(batch, by_code, names), counts
            )
    return counts


# --- the model ---------------------------------------------------------------------------
#
# The model never sees the cross product of activities and elements. An activity and an element
# are a *candidate pair* only when they share a key:
#
# - a name word: a word (folded like ``norm``) of at least ``MIN_KEY_WORD`` characters, not
#   only digits, in the activity's name or WBS name and in the element's name;
# - a code branch: the leading segments, two or more, of a code split on its separators
#   (``P-1.2.3`` gives ``P1``, ``P12`` and ``P123``), from the activity's code, WBS path code or
#   WBS code and from the element's code. A same WBS branch or cost-code prefix shares one.
#
# A key carried by more than 1/20 of the unlinked elements (and by more than 20 of them) says
# nothing and is not used. An activity keeps at most ``MATCH_RIGHT_CHUNK`` candidates, those
# sharing the most keys (ties to the element first by code). Activities are taken in code
# order and grouped greedily into calls of at most 150 activities and the union of their
# candidates, at most 300 elements. A pair the model writes is kept only if it is a candidate.
#
# A job makes at most ``pmo_ai_match_max_calls`` calls (setting, default 40) over all its
# attempts: the calls used are recorded on the job row (``jobs.result``) before each call, and a
# retry plans only what is left. The candidate pairs the budget cut are counted, logged and
# recorded as ``ai_budget_reached``.
#
# A pass goes through the activities in code order. A job that stops at the budget records the
# last activity code it sent (``resume_after``). The project's next proposal job starts after
# it, reaches the last code and wraps around to the first, up to that code: asking again
# continues, and repeated asks cover the whole schedule. A job that covers its pass within the
# budget records no resume point, so the next one starts from the first code. A retry of the
# same job continues after the last call it finished (``progress``), in the same pass.
#
# jobs.result of a proposal job:
#   start_after    the code its pass starts after (null: from the first code)
#   calls_used     model calls made so far, by every attempt
#   progress       [segment, code] of the last activity of the last call handled (segment 0:
#                  codes after start_after; 1: wrapped, codes up to it)
#   warning        "ai_budget_reached" or null, when the job finished
#   pairs_not_sent candidate pairs cut by the budget only (pairs that are not candidates, or
#                  beyond an activity's 300, are not candidate pairs and are not counted)
#   resume_after   the code the next job starts after, or null

MIN_KEY_WORD: Final = 3
COMMON_KEY_SHARE: Final = (1, 20)
COMMON_KEY_MIN: Final = 20
AI_BUDGET_REACHED: Final[LinkWarningCode] = "ai_budget_reached"


def activity_text(a: Any) -> str:
    """What the model sees of an activity: ``code — name — WBS name`` (the parts it has)."""
    return " — ".join(part for part in (a.code, a.name, a.wbs_name) if part)


def element_text(e: Any) -> str:
    """What the model sees of a cost element: ``code — name``."""
    return " — ".join(part for part in (e.code, e.name) if part)


def _word_keys(*names: str | None) -> set[str]:
    return {
        f"w:{w}"
        for name in names
        for w in tokens(name)
        if len(w) >= MIN_KEY_WORD and not w.isdigit()
    }


def _code_keys(*codes: str | None) -> set[str]:
    keys: set[str] = set()
    for code in codes:
        parts = _WORD.findall(_fold(code)) if code else []
        keys.update(f"c:{''.join(parts[:k])}" for k in range(2, len(parts) + 1))
    return keys


def activity_keys(a: Any) -> set[str]:
    """The keys an activity shares with the elements it may be paired with."""
    return _word_keys(a.name, a.wbs_name) | _code_keys(a.code, a.wbs_path_code, a.wbs_code)


def element_keys(e: Any) -> set[str]:
    """The keys a cost element shares with the activities it may be paired with."""
    return _word_keys(e.name) | _code_keys(e.code)


class _ElementIndex:
    """The unlinked elements by key, without the keys too common to say anything."""

    def __init__(self, elements: list[Any]) -> None:
        self.items = [MatchItem(str(e.id), element_text(e)) for e in elements]
        keys = [element_keys(e) for e in elements]
        count = Counter(k for ks in keys for k in ks)
        num, den = COMMON_KEY_SHARE
        limit = max(COMMON_KEY_MIN, len(elements) * num // den)
        self._by_key: dict[str, list[int]] = defaultdict(list)
        for i, ks in enumerate(keys):
            for k in ks:
                if count[k] <= limit:
                    self._by_key[k].append(i)

    def candidates(self, keys: set[str]) -> list[int]:
        """The elements (by position, in code order) sharing a key, the best 300 at most."""
        score = Counter(i for k in keys for i in self._by_key.get(k, ()))
        best = sorted(score, key=lambda i: (-score[i], i))[:MATCH_RIGHT_CHUNK]
        return sorted(best)


@dataclass
class ModelCall:
    """One planned call: the items sent and the candidate pairs it may answer."""

    left: list[MatchItem]
    right: list[MatchItem]
    candidates: dict[str, set[str]]  # activity code -> keys of its candidate elements
    last: tuple[int, str]  # (segment, code) of its last activity in the pass


@dataclass
class ModelPlan:
    calls: list[ModelCall]
    # Candidate pairs left out because the call budget was reached, and only those: pairs that
    # share no key, or beyond an activity's 300 best, are not candidate pairs.
    pairs_not_sent: int

    @property
    def budget_reached(self) -> bool:
        return self.pairs_not_sent > 0


async def _pass(
    session: AsyncSession,
    project_id: uuid.UUID,
    start_after: str | None,
    progress: tuple[int, str] | None,
) -> AsyncIterator[tuple[int, Any]]:
    """(segment, activity) of the latest update in the order of a pass that starts after
    ``start_after`` (segment 0) and wraps around to the first code, up to it (segment 1), from
    just after ``progress``."""
    segments = (
        [(0, "", None)] if start_after is None else [(0, start_after, None), (1, "", start_after)]
    )
    for segment, after, through in segments:
        if progress is not None:
            if segment < progress[0]:
                continue
            if segment == progress[0]:
                after = progress[1]
        async for batch in _activity_batches(session, project_id, after, through):
            for a in batch:
                yield segment, a


async def plan_model_calls(
    session: AsyncSession,
    project_id: uuid.UUID,
    max_calls: int,
    start_after: str | None = None,
    progress: tuple[int, str] | None = None,
) -> ModelPlan:
    """The calls for the latest update's activities and the cost elements that have no
    ``activity_cost_element`` link in any status (a rejected pair links both its ends, so it is
    never sent again, and nothing a rule proposed is sent), at most ``max_calls`` of them, in
    the order of the pass that starts after ``start_after``, from just after ``progress``.

    Activities are streamed in batches; only those in a planned call are kept."""
    linked = await _rows(
        session,
        "select activity_code, cost_element_id from pmo_links "
        "where project_id = :p and kind = 'activity_cost_element'",
        project_id,
    )
    linked_codes = {row.activity_code for row in linked}
    linked_elements = {row.cost_element_id for row in linked}
    elements = [
        e
        for e in await _rows(
            session,
            "select id, code, name from cost_elements where project_id = :p order by code",
            project_id,
        )
        if e.id not in linked_elements
    ]
    plan = ModelPlan(calls=[], pairs_not_sent=0)
    if not elements:  # nothing to pair with: the activities are not read
        return plan
    index = _ElementIndex(elements)
    left: list[MatchItem] = []
    right: set[int] = set()
    candidates: dict[str, set[str]] = {}
    last = (0, "")

    def close_call() -> None:
        plan.calls.append(
            ModelCall(
                left=left.copy(),
                right=[index.items[i] for i in sorted(right)],
                candidates=dict(candidates),
                last=last,
            )
        )
        left.clear()
        right.clear()
        candidates.clear()

    async for segment, a in _pass(session, project_id, start_after, progress):
        if a.code in linked_codes:
            continue
        found = index.candidates(activity_keys(a))
        if not found:
            continue
        if left and (len(left) >= MATCH_LEFT_CHUNK or len(right | set(found)) > MATCH_RIGHT_CHUNK):
            close_call()
        if len(plan.calls) >= max_calls:
            plan.pairs_not_sent += len(found)
            continue
        left.append(MatchItem(a.code, activity_text(a)))
        right.update(found)
        candidates[a.code] = {index.items[i].key for i in found}
        last = (segment, a.code)
    if left:  # started only while the budget had room
        close_call()
    return plan


async def _store_model_pairs(job: ClaimedJob, pairs: list[MatchedPair], call: ModelCall) -> int:
    """Store one call's candidate pairs as ``proposed`` ``ai`` links; returns how many were
    added. A pair that is not a candidate of the call is dropped."""
    rows = [
        {
            "tenant_id": job.tenant_id,
            "project_id": job.ref_id,
            "status": "proposed",
            "kind": "activity_cost_element",
            "basis": "ai",
            "confidence": pair.confidence,
            "activity_code": pair.left_key,
            "cost_element_id": uuid.UUID(pair.right_key),
            "reason": pair.reason.strip()[:AI_REASON_MAX] or None,
        }
        for pair in pairs
        if pair.right_key in call.candidates.get(pair.left_key, ())
    ]
    if not rows:
        return 0
    async with tenant_session(job.tenant_id) as session:
        added = await session.execute(
            pg_insert(PmoLink).values(rows).on_conflict_do_nothing().returning(PmoLink.id)
        )
        return len(added.all())  # a pair linked meanwhile (a rule, a person) is left as it is


def _as_dict(value: Any) -> dict[str, Any]:
    """A jsonb value as a dict (the driver may hand it over as text); {} for null."""
    if isinstance(value, str):
        value = json.loads(value)
    return value if isinstance(value, dict) else {}


async def _record_result(
    job: ClaimedJob, result: dict[str, Any], session: AsyncSession | None = None
) -> None:
    """Write the model step's state (see "the model" above) on the job row, for this run only:
    a stale run writes nothing."""
    statement = text(
        "update jobs set result = cast(:r as jsonb) "
        "where id = :id and status = 'running' and attempts = :a"
    )
    values = {"r": json.dumps(result), "id": job.id, "a": job.attempts}
    if session is not None:
        await session.execute(statement, values)
        return
    async with tenant_session(job.tenant_id) as own:
        await own.execute(statement, values)


async def _step_state(session: AsyncSession, job: ClaimedJob) -> dict[str, Any]:
    """This job's model-step state: what an earlier attempt recorded, or, on its first attempt,
    a new pass that starts after the resume point of the project's latest finished job."""
    own = _as_dict(
        (
            await session.execute(text("select result from jobs where id = :id"), {"id": job.id})
        ).scalar_one_or_none()
    )
    if "calls_used" in own:
        return own
    previous = _as_dict(
        (
            await session.execute(
                text(
                    "select result from jobs where kind = :k and ref_id = :p and status = 'done' "
                    "and id <> :id order by created_at desc limit 1"
                ),
                {"k": JOB_KIND, "p": job.ref_id, "id": job.id},
            )
        ).scalar_one_or_none()
    )
    return {"start_after": previous.get("resume_after"), "calls_used": 0, "progress": None}


async def propose_by_model(job: ClaimedJob, backend: ModelBackend, max_calls: int) -> int:
    """Ask the model for activity <-> cost element pairs the rules left; returns links added.

    Plans the calls in a short transaction (at most what is left of ``max_calls`` for the whole
    job), calls the model with no connection held and stores each call's pairs in a
    transaction of its own. Each call is counted on the job row before it is made, and its end
    of the pass after it is handled, so a retry continues after it with the calls left. When
    the plan stopped at the budget, the warning ``ai_budget_reached``, the number of candidate
    pairs the budget cut and the resume point are logged and recorded on the job; the job still
    ends done.

    A chunk the model refuses, or that fails with a permanent error (``document_too_large``,
    ``answer_cut_off`` or any code other than ``ai_unavailable``), would fail the same way
    again: it is skipped with a warning naming its code, and the next chunk runs (as
    ``app.notices.register`` treats a refusal as final). A transient failure, one the result
    flags ``retryable`` (rate limit, overload, connection) or a timeout, raises
    ``JobStepError("ai_unavailable")``, so the job is retried. A ``LinkErrorCode`` (the company
    may not use the AI, or its provider is off or not cleared for this job) is recorded on the
    job as ``error_code`` and raises ``JobEndedError``: the job fails at once. So does an
    ``ai_unavailable`` (or code-less) error not flagged ``retryable``, such as a refused
    provider address: every chunk would fail alike, so it raises
    ``JobEndedError("ai_unavailable")`` with no ``error_code`` recorded.

    When the heartbeat finds the run stale, it returns at once. The worker then calls
    ``queue.complete``, which only updates the run it holds (``_CURRENT_RUN``), so the job is
    left to the worker that took it over.
    """
    async with tenant_session(job.tenant_id) as session:
        state = await _step_state(session, job)
        progress = state.get("progress")
        plan = await plan_model_calls(
            session,
            job.ref_id,
            max(0, max_calls - int(state["calls_used"])),
            state.get("start_after"),
            None if progress is None else (int(progress[0]), str(progress[1])),
        )
        await _record_result(job, state, session)
    added = 0
    for number, call in enumerate(plan.calls, 1):
        if not await queue.heartbeat(job):  # another worker took the job: it owns the result
            return added
        state["calls_used"] = int(state["calls_used"]) + 1
        await _record_result(job, state)  # counted before it is made: a failed call costs too
        request = MatchRequest(
            task=LINK_MATCH_TASK,
            left=call.left,
            right=call.right,
            instructions=LINK_MATCH_INSTRUCTIONS,
        )
        try:
            result = await asyncio.wait_for(backend.match(request), timeout=MODEL_TIMEOUT_SECONDS)
        except Exception as exc:  # a timeout, a backend bug or a network fault
            raise JobStepError(TRANSIENT_MATCH_ERROR) from exc
        if result.status == "error" and result.retryable:
            raise JobStepError(TRANSIENT_MATCH_ERROR)
        if result.status == "error" and result.error_code in (TRANSIENT_MATCH_ERROR, None):
            # not flagged retryable: the next chunk, or a retry, would fail the same way
            raise JobEndedError(TRANSIENT_MATCH_ERROR)
        if result.status == "error" and result.error_code in LINK_ERROR_CODES:
            # no retry can help until the owner changes the AI settings: end the job now
            state["error_code"] = result.error_code
            await _record_result(job, state)
            raise JobEndedError(result.error_code)
        if result.status != "done":
            logger.warning(
                "Link match for project %s (job %s): chunk %d skipped, %s",
                job.ref_id,
                job.id,
                number,
                result.error_code if result.status == "error" else result.status,
            )
        else:
            added += await _store_model_pairs(job, result.pairs, call)
        state["progress"] = list(call.last)
        await _record_result(job, state)
    state["warning"] = state["pairs_not_sent"] = state["resume_after"] = None
    if plan.budget_reached:
        progress = state.get("progress")
        # the last code sent; none sent at all: the pass did not move
        state["resume_after"] = progress[1] if progress else state.get("start_after")
        state["warning"] = AI_BUDGET_REACHED
        state["pairs_not_sent"] = plan.pairs_not_sent
        logger.warning(
            "Link match for project %s (job %s): %s after %d calls, %d candidate pairs not sent, "
            "next pass starts after %s",
            job.ref_id,
            job.id,
            AI_BUDGET_REACHED,
            state["calls_used"],
            plan.pairs_not_sent,
            state["resume_after"],
        )
    await _record_result(job, state)
    return added


# --- reading -------------------------------------------------------------------------------


async def confirmed_links_many(
    session: AsyncSession, project_ids: Collection[uuid.UUID], kind: LinkKind
) -> dict[uuid.UUID, list[LinkView]]:
    """The confirmed links of ``kind`` of each of the projects, in one query, in the order they
    were decided; a project with none maps to an empty list."""
    found = await session.execute(
        select(PmoLink)
        .where(
            PmoLink.project_id.in_(list(project_ids)),
            PmoLink.kind == kind,
            PmoLink.status == "confirmed",
        )
        .order_by(PmoLink.decided_at, PmoLink.id)
    )
    views: dict[uuid.UUID, list[LinkView]] = {p: [] for p in project_ids}
    for link in found.scalars():
        views[link.project_id].append(
            LinkView(
                id=link.id,
                kind=link.kind,
                activity_code=link.activity_code,
                cost_element_id=link.cost_element_id,
                mail_id=link.mail_id,
                unifier_record_id=link.unifier_record_id,
                basis=link.basis,
                confidence=link.confidence,
                reason=link.reason,
                decided_by=link.decided_by,
                decided_at=link.decided_at,
            )
        )
    return views


async def confirmed_links(
    session: AsyncSession, project_id: uuid.UUID, kind: LinkKind
) -> list[LinkView]:
    """The project's confirmed links of ``kind`` (what Plan 05's analyses join on)."""
    return (await confirmed_links_many(session, [project_id], kind))[project_id]


@dataclass(frozen=True)
class ProposalState:
    """What the Links screen says about proposing.

    ``proposing``: a proposal job is queued or running. ``ai_unavailable``: the project's latest
    proposal job failed (the model step could not run); ``ai_error`` says why when the company
    may not use the AI (a ``LinkErrorCode``). ``ai_warning`` and
    ``ai_pairs_not_sent``: the latest job that finished stopped its model step at the call
    budget (``ai_budget_reached``), leaving that many candidate pairs unsent."""

    proposing: bool
    ai_unavailable: bool
    ai_error: LinkErrorCode | None
    ai_warning: LinkWarningCode | None
    ai_pairs_not_sent: int | None


async def proposal_state(session: AsyncSession, project_id: uuid.UUID) -> ProposalState:
    """The project's ``ProposalState``, from its proposal jobs."""
    rows = (
        await session.execute(
            text(
                "select status, result from jobs where kind = :k and ref_id = :p "
                "order by created_at desc"
            ),
            {"k": JOB_KIND, "p": project_id},
        )
    ).all()
    proposing = any(row.status in ("queued", "running") for row in rows)
    done = next((row.result for row in rows if row.status == "done"), None) or {}
    if isinstance(done, str):  # jsonb as text, when the driver has no json codec
        done = json.loads(done)
    warning = done.get("warning")
    failed = bool(rows) and rows[0].status == "failed"
    error = _as_dict(rows[0].result).get("error_code") if failed else None
    return ProposalState(
        proposing=proposing,
        ai_unavailable=failed,
        ai_error=cast(LinkErrorCode, error) if error in LINK_ERROR_CODES else None,
        ai_warning=AI_BUDGET_REACHED if warning == AI_BUDGET_REACHED else None,
        ai_pairs_not_sent=done.get("pairs_not_sent") if warning == AI_BUDGET_REACHED else None,
    )


# --- the proposal job ----------------------------------------------------------------------


def _lock_key(purpose: str, project_id: uuid.UUID) -> dict[str, str]:
    return {"k": f"{purpose}:{project_id}"}


async def request_proposals(
    session: AsyncSession, tenant_id: uuid.UUID, project_id: uuid.UUID
) -> None:
    """Queue one proposal job for the project in the caller's transaction, unless one is queued.

    A job that is already running may have read the records before the caller's commit, so a
    new one is queued behind it; a queued one has not started and will see them. The advisory
    lock (held to the end of the transaction) keeps two finishing imports from both queueing.
    """
    await session.execute(
        text("select pg_advisory_xact_lock(hashtextextended(:k, 0))"),
        _lock_key("pmo_request_proposals", project_id),
    )
    waiting = (
        await session.execute(
            text(
                "select 1 from jobs where kind = :k and ref_id = :p and status = 'queued' limit 1"
            ),
            {"k": JOB_KIND, "p": project_id},
        )
    ).scalar_one_or_none()
    if waiting is None:
        await queue.enqueue(session, tenant_id, JOB_KIND, project_id)


async def _propose(job: ClaimedJob, backend: ModelBackend) -> None:
    # An import that saw this job queued and so queued none holds the request lock until it
    # commits. The claim does not take that lock, so wait for it here (a short transaction of
    # its own, so finishing imports are not held up by the rule run): the reads below then see
    # every import that counted on this job.
    async with tenant_session(job.tenant_id) as session:
        await session.execute(
            text("select pg_advisory_xact_lock(hashtextextended(:k, 0))"),
            _lock_key("pmo_request_proposals", job.ref_id),
        )
    async with tenant_session(job.tenant_id) as session:
        project = (
            await session.execute(text("select id from projects where id = :p"), {"p": job.ref_id})
        ).scalar_one_or_none()
        if project is None:  # the project was deleted after the job was queued
            return
        # one rule run per project at a time; a second job waits and then finds the pairs
        await session.execute(
            text("select pg_advisory_xact_lock(hashtextextended(:k, 0))"),
            _lock_key("pmo_propose_links", job.ref_id),
        )
        counts = await propose_by_rules(session, job.tenant_id, job.ref_id)
    logger.info("Links proposed by rules for project %s: %s", job.ref_id, counts)
    # The rule proposals are committed, so a failing model step leaves them in place. It runs
    # outside both locks: imports and other proposal jobs never wait on the model.
    added = await propose_by_model(job, backend, get_settings().pmo_ai_match_max_calls)
    logger.info("Links proposed by the model for project %s: %d", job.ref_id, added)


async def _nothing_to_mark(job: ClaimedJob, code: str) -> None:
    """A proposal job has no subject row to fail: the links API reads the job's own status."""


async def propose_links_job(job: ClaimedJob, ctx: "WorkerContext") -> None:
    """Worker handler for ``pmo_propose_links`` jobs (``job.ref_id`` is the project id)."""

    async def steps() -> None:
        await _propose(job, await ctx.backends.for_tenant(job.tenant_id))

    await run_ai_job(job, steps, _nothing_to_mark)


async def skip_proposals(job: ClaimedJob, reason: str) -> None:
    """``ON_SKIP`` of the proposal job: nothing to mark (the job itself ends ``skipped``)."""
