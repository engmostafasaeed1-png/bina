"""The PMO evaluation: truth-table counts on a fake run, link scoring, and the profile checker."""

import csv
import dataclasses
import io
import re
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.ai.fake_backend import FakeBackend
from app.ai.types import MatchedPair, MatchRequest, MatchResult
from app.db import tenant_session
from app.documents.storage import ObjectStore
from app.projects.models import Project
from evals.pmo import run as pmo_run
from evals.pmo.check_profile import main as check_profile_main
from evals.pmo.run import (
    SEED,
    build_case_set,
    link_key,
    run_eval,
    score_links,
)
from evals.pmo.synth import (
    DEVELOPER_CASE,
    ExpectedLink,
    SynthProject,
    erp_export,
    erp_rows,
    synthetic_project,
)
from tests.documents.conftest import store

__all__ = ["store"]

N_IMPORTS = 13


@pytest.fixture(autouse=True)
def opt_in(monkeypatch: pytest.MonkeyPatch) -> None:
    """The tests run against the test database, so they confirm it as the eval requires."""
    monkeypatch.setenv(pmo_run.OPT_IN_ENV, "1")


# 6 + 2 P6 updates, Aconex, Unifier, and the SAP, Fusion and B1 exports


def link(kind: str, basis: str, left: str, right: str, case: str = "main") -> ExpectedLink:
    return ExpectedLink(case, kind, basis, left, right)  # type: ignore[arg-type]


def test_synthetic_project_plants_what_the_brief_lists(tmp_path: Path) -> None:
    project = synthetic_project(SEED, tmp_path)

    assert len(project.imports) == N_IMPORTS
    assert project.updates == {"main": 6, DEVELOPER_CASE: 2}
    assert len(project.delays) == 2
    assert len(project.triggers) == 4
    assert [t.category for t in project.triggers].count("notice") == 2
    assert sum(1 for i in project.imports if i.source_kind == "unifier") == 1
    assert {i.options.get("profile_key") for i in project.imports if i.source_kind == "erp"} == {
        "sap_cji3_actuals",
        "fusion_actuals",
        "b1_project_lines",
    }
    assert {c.contract_role for c in project.cases} == {"contractor", "employer"}
    assert {lnk.kind for lnk in project.links} == {
        "activity_cost_element",
        "mail_unifier",
        "unifier_cost_element",
    }
    (tmp_path / "again").mkdir()
    assert synthetic_project(SEED, tmp_path / "again").links == project.links  # same seed


async def test_truth_table_counts_match_fake_run(
    owner_engine: AsyncEngine, store: ObjectStore, tmp_path: Path
) -> None:
    selected = build_case_set(synthetic_project(SEED, tmp_path), None)

    result = await run_eval("fake", selected)

    differing = [
        (i.label, i.status, i.expected, i.actual, i.errors) for i in result.imports if not i.matches
    ]
    assert not differing
    assert len(result.imports) == N_IMPORTS
    assert result.updates == {"main": (6, 6), DEVELOPER_CASE: (2, 2)}
    assert result.counts_match
    # the rules find every link planted on a code, a reference or a name, and the developer's too
    by_row = {(s.kind, s.basis): s for s in result.links}
    for key in (
        ("activity_cost_element", "code_match"),
        ("activity_cost_element", "name_match"),
        ("mail_unifier", "reference_match"),
        ("unifier_cost_element", "code_match"),
    ):
        assert by_row[key].recall == 1.0, key
        assert by_row[key].precision == 1.0, key
    ai = by_row["activity_cost_element", "ai"]
    assert (ai.expected, ai.found) == (1, 0)  # the model's pair is only asked for with claude


class PlantedMatches(FakeBackend):
    """Pairs the activity and the element that mean the same thing, as the model should."""

    async def match(self, req: MatchRequest) -> MatchResult:
        pairs = [
            MatchedPair(left.key, right.key, "high", "same work")
            for left in req.left
            for right in req.right
            if "Excavation works" in left.text and "Earthworks excavation" in right.text
        ]
        return MatchResult(
            status="done", pairs=pairs, model="planted", input_tokens=0, output_tokens=0
        )


async def test_claude_run_asks_the_proposal_job_and_scores_the_models_pair(
    owner_engine: AsyncEngine, store: ObjectStore, tmp_path: Path
) -> None:
    selected = build_case_set(synthetic_project(SEED, tmp_path), None)

    result = await run_eval("claude", selected, PlantedMatches())

    assert result.counts_match
    assert not result.notes
    by_row = {(s.kind, s.basis): s for s in result.links}
    ai = by_row["activity_cost_element", "ai"]
    assert (ai.expected, ai.found, ai.correct) == (1, 1, 1)
    assert by_row["activity_cost_element", "all"].recall == 1.0


async def test_run_exits_1_when_an_import_count_differs(
    owner_engine: AsyncEngine,
    store: ObjectStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def off_by_one(seed: int, directory: Path) -> SynthProject:
        project = synthetic_project(seed, directory)
        first, *rest = project.imports
        wrong = dataclasses.replace(
            first, expected_counts={"imported": first.expected_counts["imported"] + 1}
        )
        return dataclasses.replace(project, imports=(wrong, *rest))

    monkeypatch.setattr(pmo_run, "synthetic_project", off_by_one)

    assert await pmo_run.main(["--backend", "fake"]) == 1
    out = capsys.readouterr().out
    assert "DIFFERS" in out
    assert "link kind" in out  # link scores are still reported


def test_link_scoring_precision_recall() -> None:
    expected = [
        link("activity_cost_element", "code_match", "A1", "E1"),
        link("activity_cost_element", "code_match", "A2", "E2"),
        link("activity_cost_element", "name_match", "A3", "E3"),
        link("mail_unifier", "reference_match", "M1", "R1"),
    ]
    found = [
        link("activity_cost_element", "code_match", "A1", "E1"),  # right
        link("activity_cost_element", "code_match", "A9", "E9"),  # wrong
        link("activity_cost_element", "code_match", "A3", "E3"),  # right pair, wrong basis
    ]

    scores = {
        (s.kind, s.basis): s
        for s in score_links((link_key(x) for x in expected), (link_key(x) for x in found))
    }

    code = scores["activity_cost_element", "code_match"]
    assert (code.expected, code.found, code.correct) == (2, 3, 1)
    assert code.precision == pytest.approx(1 / 3)
    assert code.recall == pytest.approx(1 / 2)
    name = scores["activity_cost_element", "name_match"]
    assert (name.expected, name.found, name.correct) == (1, 0, 0)
    assert name.precision is None  # nothing found, nothing to be precise about
    assert name.recall == 0.0
    every = scores["activity_cost_element", "all"]  # any basis: the right pair counts
    assert (every.expected, every.found, every.correct) == (3, 3, 2)
    assert every.precision == pytest.approx(2 / 3)
    assert every.recall == pytest.approx(2 / 3)
    missed = scores["mail_unifier", "reference_match"]
    assert (missed.expected, missed.found, missed.recall) == (1, 0, 0.0)


def test_a_link_in_another_project_is_not_the_same_link() -> None:
    mine = link("activity_cost_element", "code_match", "A1", "E1", case="main")
    theirs = link("activity_cost_element", "code_match", "A1", "E1", case="developer")

    (score, _all) = score_links([link_key(mine)], [link_key(theirs)])

    assert (score.found, score.correct) == (1, 0)


def run_check(profile_key: str, path: Path) -> tuple[int, str]:
    out = io.StringIO()
    code = check_profile_main([profile_key, str(path)], out=out)
    return code, out.getvalue()


def test_check_profile_reports_missing_required(tmp_path: Path) -> None:
    path = tmp_path / "cji3.csv"
    # no posting date, no WBS element and no amount: required by sap_cji3_actuals
    path.write_text(
        "Document Number,Posting Row,Fiscal Year,Vendor\n4900000001,1,2025,Al Noor\n",
        encoding="utf-8",
    )

    code, out = run_check("sap_cji3_actuals", path)

    assert code == 1
    assert "header row: 1" in out
    line = next(x for x in out.splitlines() if x.startswith("missing required fields:"))
    assert "cost_element" in line
    assert "posting_date" in line
    assert re.search(r"document_number\s+<- Document Number", out)
    assert "rows not checked" in out
    assert "PASS" not in out


def test_check_profile_finds_a_header_under_title_rows_and_passes(tmp_path: Path) -> None:
    rows = erp_rows("sap_cji3_actuals", 5)
    path = tmp_path / "cji3.xlsx"
    path.write_bytes(erp_export("sap_cji3_actuals", rows, xlsx=True, title_rows=3))

    code, out = run_check("sap_cji3_actuals", path)

    assert code == 0, out
    assert "header row: 4" in out
    assert "missing required fields: none" in out
    assert "rows read: 5, readable: 5, skipped: 0" in out
    assert out.rstrip().endswith("PASS")


def test_check_profile_lists_the_first_20_parse_skips_with_reasons(tmp_path: Path) -> None:
    rows = erp_rows("sap_cji3_actuals", 60)
    parsed = list(
        csv.reader(io.StringIO(erp_export("sap_cji3_actuals", rows, xlsx=False).decode()))
    )
    amount_at = parsed[0].index("Value in Obj. Crcy")
    for line in parsed[1:51]:  # the first 50 rows get an amount nobody can read
        line[amount_at] = "twelve"
    path = tmp_path / "cji3.csv"
    with path.open("w", encoding="utf-8", newline="") as handle:
        csv.writer(handle).writerows(parsed)

    code, out = run_check("sap_cji3_actuals", path)

    assert code == 1
    assert "rows read: 60, readable: 10, skipped: 50" in out
    assert "bad_amount: 50" in out
    listed = [x for x in out.splitlines() if x.startswith("  row ")]
    assert len(listed) == 20
    assert all("bad_amount" in x for x in listed)
    assert "PASS" not in out


def test_check_profile_rejects_an_unknown_profile(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "x.csv"
    path.write_text("a,b\n1,2\n", encoding="utf-8")

    code, _ = run_check("no_such_profile", path)

    assert code == 2
    assert "sap_cji3_actuals" in capsys.readouterr().err


async def test_run_refuses_without_the_opt_in(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv(pmo_run.OPT_IN_ENV)

    assert await pmo_run.main(["--backend", "fake"]) == 2
    assert pmo_run.OPT_IN_ENV in capsys.readouterr().err


@pytest.mark.parametrize(
    ("edition", "url", "expected"),
    [
        ("on_premise", "postgresql+asyncpg://u:p@localhost:5432/bina", "on_premise"),
        ("saas", "postgresql+asyncpg://u:p@db.customer.example:5432/bina", "not local"),
    ],
)
def test_run_refuses_on_premise_and_a_database_that_is_not_local(
    monkeypatch: pytest.MonkeyPatch, edition: str, url: str, expected: str
) -> None:
    monkeypatch.setattr(
        pmo_run, "get_settings", lambda: SimpleNamespace(edition=edition, database_owner_url=url)
    )

    with pytest.raises(pmo_run.CaseError, match=expected):
        pmo_run.check_target()


async def test_sweep_removes_a_tenant_an_earlier_run_left_behind(
    owner_engine: AsyncEngine, store: ObjectStore, app_engine_reset: None
) -> None:
    tenant = uuid.uuid4()
    async with tenant_session(tenant) as session:
        session.add(
            Project(
                id=uuid.uuid4(), tenant_id=tenant, name="Left", code="LEFT", created_by="pmo-eval"
            )
        )
    await store.put(f"{tenant}/pmo/leftover", b"x", "application/octet-stream")

    removed = await pmo_run.sweep_leftovers(owner_engine, store)

    assert tenant in removed
    async with owner_engine.connect() as conn:
        left = (
            await conn.execute(
                text("select count(*) from projects where tenant_id = :t"), {"t": tenant}
            )
        ).scalar_one()
    assert left == 0
    assert await store.keys(f"{tenant}/") == []
