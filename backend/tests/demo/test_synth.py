"""The demo data pack: dates relative to the seed day, sizes, profiles, and the moved generators."""

import csv
import io
import zipfile
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from pypdf import PdfReader
from sqlalchemy.ext.asyncio import AsyncEngine

import app.demo.pack as pack_module
import app.demo.synth as demo_synth
import evals.pmo.synth as eval_synth
from app.demo.pack import (
    CONTRACT_DOCUMENTS,
    CONTRACTOR,
    DEVELOPER,
    DEVELOPER_EXTRA_DUTIES,
    DEVELOPER_PERIOD_OVERRIDES,
    LATE_NOTICE_DAYS_LATE,
    DemoPack,
    awaiting_reply,
    build_demo_pack,
    build_demo_truth,
    element_activities,
    fusion_plan,
    series_start,
)
from app.demo.synth import SynthMail
from app.documents.storage import ObjectStore
from app.notices.register import SPLIT_EITHER_KINDS
from app.notices.sides import owed_by_for
from app.pmo.sources.profiles import get_profile
from evals.notices.run import load_cases
from evals.notices.run import main as notices_main
from evals.pmo import run as pmo_run
from evals.pmo.check_profile import check
from tests.documents.conftest import store

__all__ = ["store"]

TODAY = date(2026, 11, 26)  # a Thursday
CASES = Path(__file__).resolve().parents[2] / "evals" / "notices" / "cases"


@pytest.fixture(scope="module")
def pack() -> DemoPack:
    return build_demo_pack(TODAY)


def _sent(p: DemoPack) -> list[date]:
    return [m.sent_at.date() for m in p.mailset.mails]


@pytest.mark.parametrize("today", [TODAY, date(2026, 11, 30), date(2027, 3, 7)])
def test_pack_dates_relative_to_today(today: date) -> None:
    p = build_demo_pack(today)
    # the last data date is a week before the seed day (the Friday before, on a weekend)
    expected = today - timedelta(days=7)
    while expected.weekday() > 4:
        expected -= timedelta(days=1)
    dates = [u.data_date.date() for u in p.schedule if u.data_date is not None]
    assert dates[-1] == expected
    assert dates == [series_start(today) + timedelta(days=28 * (k + 1)) for k in range(6)]
    assert all(today - timedelta(days=200) <= d < today for d in _sent(p))
    assert all(r.created_on < today for r in p.records)
    assert all(letter.letter_date < today for letter in p.letters)
    assert all(e.event_date < today for events in p.truth.letter_events.values() for e in events)
    # a later seed day moves every date by as much, in the same pattern
    later = build_demo_pack(today + timedelta(days=7))
    assert [d + timedelta(days=7) for d in _sent(p)] == _sent(later)
    assert [m.response_required_by for m in later.mailset.mails] == [
        None if m.response_required_by is None else m.response_required_by + timedelta(days=7)
        for m in p.mailset.mails
    ]
    assert later.truth == build_demo_truth(today + timedelta(days=7))
    assert p.truth == build_demo_truth(today)


def test_pack_sizes(pack: DemoPack) -> None:
    assert len(pack.p6_updates) == 6
    assert all(f.data.startswith(b"ERMHDR") for f in pack.p6_updates)
    mails = pack.mailset.mails
    assert 290 <= len(mails) <= 310
    rows = list(csv.DictReader(io.StringIO(pack.aconex_register.data.decode("utf-8"))))
    assert len(rows) == len(mails)
    assert len({m.mail_number for m in mails}) == len(mails)
    threads = [m for m in mails if m.in_reply_to is None]
    assert 55 <= len(threads) <= 65
    waiting = awaiting_reply(pack.mailset)
    assert len(waiting) == 15
    assert sum(1 for m in waiting if m.response_required_by and m.response_required_by < TODAY) == 5
    with zipfile.ZipFile(io.BytesIO(pack.aconex_zip.data)) as archive:
        assert len(archive.namelist()) == sum(len(m.attachments) for m in mails)
    bp = list(csv.DictReader(io.StringIO(pack.unifier.data.decode("utf-8"))))
    assert len(bp) == len(pack.records) == 40
    assert set(pack.fusion) == {"fusion_budgets", "fusion_commitments", "fusion_actuals"}
    for documents in CONTRACT_DOCUMENTS.values():
        assert [d.role for d in documents] == ["particular_conditions", "general_conditions"]
        assert all(d.pdf().startswith(b"%PDF-") for d in documents)


def _has_reply(mail: SynthMail, mails: list[SynthMail], own: str) -> bool:
    """The product's rule (``app.pmo.mail_api``): a mail of its thread names it, or a later
    one goes the other way (threads followed by ``in_reply_to``)."""
    by_number = {m.mail_number: m for m in mails}

    def root(m: SynthMail) -> str:
        while m.in_reply_to is not None:
            m = by_number[m.in_reply_to]
        return m.mail_number

    return any(
        m is not mail
        and root(m) == root(mail)
        and (
            m.in_reply_to == mail.mail_number
            or ((m.from_org == own) != (mail.from_org == own) and m.sent_at > mail.sent_at)
        )
        for m in mails
    )


def test_awaiting_reply_follows_the_product_rule(pack: DemoPack) -> None:
    mails = list(pack.mailset.mails)
    own = pack.mailset.own_organisation
    by_number = {m.mail_number: m for m in mails}
    for m in mails:
        if m.in_reply_to is not None:
            before = by_number[m.in_reply_to]
            assert before.sent_at < m.sent_at
            assert (before.from_org == own) != (m.from_org == own)  # the threads alternate
    asks = [m for m in mails if m.from_org != own and m.response_required_by is not None]
    unanswered = {m.mail_number for m in asks if not _has_reply(m, mails, own)}
    assert unanswered == {m.mail_number for m in awaiting_reply(pack.mailset)}


@pytest.mark.parametrize("key", ["fusion_budgets", "fusion_commitments", "fusion_actuals"])
def test_fusion_exports_pass_their_profiles(pack: DemoPack, key: str, tmp_path: Path) -> None:
    profile = get_profile(key)
    assert profile is not None
    path = tmp_path / pack.fusion[key].filename
    path.write_bytes(pack.fusion[key].data)
    out = io.StringIO()
    assert check(profile, path, out), out.getvalue()


def _fusion_totals(pack: DemoPack, key: str) -> dict[str, Decimal]:
    """The export's project-currency amount per task (cost element), checking on the way that
    a SAR row's transaction amount is its project amount."""
    rows = list(csv.reader(io.StringIO(pack.fusion[key].data.decode("utf-8"))))
    head = rows[0]
    task, cur, txn_cur = (
        head.index("Task Number"),
        head.index("Project Currency"),
        head.index("Transaction Currency"),
    )
    totals: dict[str, Decimal] = defaultdict(Decimal)
    for row in rows[1:]:
        amount = Decimal(row[cur - 1].replace(",", ""))
        if row[txn_cur] == row[cur]:
            assert row[txn_cur - 1] == row[cur - 1], row
        totals[row[task]] += amount
    return dict(totals)


def test_fusion_cost_tells_a_believable_story(pack: DemoPack) -> None:
    """Each linked element has spent a little more than it has earned (CPI near 0.95), and
    its open commitments fit in what is left of its budget: the demo reads as a job running
    slightly over, not as a sixfold overrun."""
    plan = fusion_plan(list(pack.schedule), pack.seed)
    budgets = _fusion_totals(pack, "fusion_budgets")
    actuals = _fusion_totals(pack, "fusion_actuals")
    commitments = _fusion_totals(pack, "fusion_commitments")
    assert budgets == plan.budget
    assert actuals == {e: a for e, a in plan.actual.items() if a > 0}
    assert commitments == {e: c for e, c in plan.committed.items() if c > 0}
    linked = [e for e, codes in element_activities(list(pack.schedule)).items() if codes]
    assert len(linked) == 8  # all but GEN-FAC
    ev = ac = Decimal(0)
    for element in linked:
        earned = plan.budget[element] * plan.earned_share[element]
        if plan.actual[element]:
            assert Decimal("0.85") <= earned / plan.actual[element] <= Decimal("1.05"), element
        else:
            assert earned == 0, element  # nothing spent on what has not started
        ev += earned
        ac += plan.actual[element]
    assert Decimal("0.85") <= ev / ac <= Decimal("1.05")
    for element, budget in plan.budget.items():
        left = max(budget - plan.actual[element], Decimal(0))
        assert commitments.get(element, Decimal(0)) <= left


def test_demo_duties_match_the_eval_contract_cases() -> None:
    """The truth's duties are the notices eval cases' expected duties, read for each side."""
    cases = {c.id: c for c in load_cases(CASES).contracts}
    truth = build_demo_truth(TODAY)
    for project, case_id in (
        (CONTRACTOR, "synthetic-fidic2017"),
        (DEVELOPER, "synthetic-fidic2017-employer"),
    ):
        case = cases[case_id]
        expected = sorted(
            (d.duty.clause_ref, d.duty.kind, d.duty.period_value, d.duty.period_unit,
             d.duty.month_calendar, d.duty.owed_by)
            for d in case.duties
        )  # fmt: skip
        if project == DEVELOPER:
            # The planned differences, named in pack.py (the demo is not the 14-day eval case).
            expected = sorted(
                [
                    (ref, kind, DEVELOPER_PERIOD_OVERRIDES.get(ref, value), *rest)
                    for ref, kind, value, *rest in expected
                ]
                + [
                    (
                        d.clause_ref,
                        d.kind,
                        d.period_value,
                        d.period_unit,
                        d.month_calendar,
                        owed_by_for(case.contract_role, d.owing_party),  # type: ignore[arg-type]
                    )
                    for d in DEVELOPER_EXTRA_DUTIES
                ]  # fmt: skip
            )
        got = []
        for d in truth.duties[project]:
            if d.owing_party == "either" and d.kind in SPLIT_EITHER_KINDS:
                sides = ["us", "other_side"]
            else:
                sides = [owed_by_for(case.contract_role, d.owing_party)]  # type: ignore[arg-type]
            got += [
                (d.clause_ref, d.kind, d.period_value, d.period_unit, d.month_calendar, side)
                for side in sides
            ]
        assert sorted(got) == expected, project


def test_the_developer_has_a_late_contractor_notice() -> None:
    truth = build_demo_truth(TODAY)
    gaps = [
        (e.event_date - e.aware_on).days
        for events in truth.letter_events.values()
        for e in events
        if e.kind == "other_side_notice" and e.aware_on is not None
    ]
    assert 28 + LATE_NOTICE_DAYS_LATE in gaps  # late against the 28 days of 20.2.1
    assert any(gap <= 28 for gap in gaps)  # and one in time


def test_letters_are_titled_with_their_mail_number(pack: DemoPack) -> None:
    mails = {m.mail_number: m for m in pack.mailset.mails}
    assert {letter.mail_number for letter in pack.letters} == set(pack.truth.letter_events)
    for letter in pack.letters:
        assert letter.title.startswith(letter.mail_number)
        assert letter.pdf.startswith(b"%PDF-")
        if letter.project == CONTRACTOR:  # the contractor's letters are mails of the register
            assert mails[letter.mail_number].sent_at.date() == letter.letter_date


def test_shim_reexports_the_moved_generators_with_default_dates() -> None:
    for name in ("p6_update_series", "write_xer", "aconex_mail_set", "erp_rows", "pdf_bytes"):
        assert getattr(eval_synth, name) is getattr(demo_synth, name)
    default = eval_synth.p6_update_series(n_updates=2, n_activities=12)
    explicit = demo_synth.p6_update_series(
        n_updates=2, n_activities=12, start=demo_synth.PROJECT_START.date()
    )
    assert default == explicit
    assert default[0].data_date == demo_synth.PROJECT_START + timedelta(days=28)


def test_a_series_may_start_on_any_working_day() -> None:
    wednesday = date(2026, 6, 3)
    series = demo_synth.p6_update_series(n_updates=2, n_activities=12, start=wednesday)
    assert series[0].data_date is not None
    assert series[0].data_date.date() == wednesday + timedelta(days=28)
    for update in series:
        for sched in update.schedule.values():
            assert sched.early_start.weekday() < 5
            assert sched.early_finish.weekday() < 5
            assert demo_synth.workday_index(sched.early_start, wednesday) >= 0
    with pytest.raises(ValueError, match="working day"):
        demo_synth.p6_update_series(n_updates=1, n_activities=12, start=date(2026, 6, 6))


def test_committed_contract_pdfs_are_the_built_ones() -> None:
    """The PDFs under app/demo/data are what ``build_pdfs --demo`` makes of the eval cases."""
    pytest.importorskip("fpdf")
    from evals.notices.build_pdfs import demo_contract_pdfs

    committed = {d.filename: d.pdf() for docs in CONTRACT_DOCUMENTS.values() for d in docs}
    assert demo_contract_pdfs(CASES) == committed


async def test_evals_still_pass_with_moved_generators(
    owner_engine: AsyncEngine, store: ObjectStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(pmo_run.OPT_IN_ENV, "1")  # the run confirms the test database
    assert await pmo_run.main(["--backend", "fake"]) == 0
    assert await notices_main(["--backend", "fake"]) == 0


def test_truth_tells_the_schedules_own_story(pack: DemoPack) -> None:
    """The truth's chains are the schedule's: the planted slip is on the first activity of the
    slipped chain, which is critical before the switch, and the branch is critical at the end."""
    names = {a.code: a.name for a in pack.schedule[-1].activities}
    for code, name in (*pack.truth.slipped_chain, *pack.truth.critical_branch):
        assert names[code] == name
    first, last = pack.schedule[0], pack.schedule[-1]
    slipped = pack.truth.slipped_chain[0][0]
    assert first.schedule[slipped].critical
    assert last.schedule[slipped].original_hours > first.schedule[slipped].original_hours
    open_branch = [
        code for code, _ in pack.truth.critical_branch if last.schedule[code].status != "complete"
    ]
    assert open_branch and all(last.schedule[code].critical for code in open_branch)


def _page_text(data: bytes) -> str:
    reader = PdfReader(io.BytesIO(data))
    return " ".join(" ".join((page.extract_text() or "").split()) for page in reader.pages)


def test_letter_text_is_all_on_the_page(pack: DemoPack) -> None:
    """Every sentence of a letter is on its page, the awareness date of a Notice of Claim
    included (one unwrapped line would run off the right edge)."""
    for letter in pack.letters:
        # pypdf reads Helvetica's quotesingle as a right single quotation mark
        text = _page_text(letter.pdf).replace("’", "'")
        events = pack.truth.letter_events[letter.mail_number]
        assert f"Ref: {letter.mail_number}. Date: {letter.letter_date:%d %B %Y}." in text
        for event in events:
            assert f"{event.what}." in text
            if event.aware_on is not None:
                sentence = f"The Contractor became aware of the event on {event.aware_on:%d %B %Y}."
                assert sentence in text, letter.mail_number
    long = demo_synth.wrapped_pdf_bytes(["word " * 400])
    assert len(PdfReader(io.BytesIO(long)).pages) == 1
    longer = demo_synth.wrapped_pdf_bytes(["word " * 1200])
    assert len(PdfReader(io.BytesIO(longer)).pages) == 2
    for raw in (long, longer):
        lines = [seg for seg in raw.split(b"(")[1:]]
        assert all(len(seg.split(b")")[0]) <= demo_synth.WRAP_CHARACTERS for seg in lines)


def test_a_demo_contract_rename_that_matches_nothing_is_an_error() -> None:
    from evals.notices.build_pdfs import demo_contract_pdfs, missing_renames

    assert missing_renames(
        ["Jeddah Office Tower"], (("Jeddah Office Tower", "X"), ("Nowhere", "Y"))
    ) == ["Nowhere"]
    demo_contract_pdfs(CASES)  # every rename of the committed setup finds its text
    stale = {
        **pack_module.CONTRACT_RENAMES,
        DEVELOPER: (*pack_module.CONTRACT_RENAMES[DEVELOPER], ("Absent name", "x")),
    }
    with (
        pytest.MonkeyPatch.context() as patch,
        pytest.raises(ValueError, match="Absent name"),
    ):
        patch.setattr(pack_module, "CONTRACT_RENAMES", stale)
        demo_contract_pdfs(CASES)
