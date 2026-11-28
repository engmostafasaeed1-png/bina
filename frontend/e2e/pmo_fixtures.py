"""Fixtures of the PMO e2e test (frontend/e2e/pmo.spec.ts). Test harness only.

    uv run python ../frontend/e2e/pmo_fixtures.py   # from backend/

Writes the synthetic PMO set of the evaluation (``evals.pmo.synth.synthetic_project``) into
``frontend/e2e/.pmo/`` (git ignored), never the owner's real samples, and ``pmo.json``: the
files the spec uploads and what the screens must then show, taken from the set's own truth.

- two P6 updates of the main series, the second with a planted delay, and how many days the
  finish moved between them;
- the Aconex register and the zip of its PDFs, and one mail that replies to another and has a
  PDF (the spec opens its thread and the PDF);
- the Unifier change orders;
- the CJI3 actual cost lines as CSV, with the amount column renamed to a header no profile
  alias knows and a ``__RUN__`` mark the spec replaces per run, so every run stops at the column
  mapping (the tenant's remembered mapping names an earlier run's header). The WBS elements are
  the activity and WBS codes of the schedule (code links, so earned value has its links), and
  the XER is cost-loaded (``TASKRSRC`` with ``target_cost`` > 0), which gives the BAC;
- the developer project's Oracle Fusion actuals;
- the one pair the scripted AI match returns (``notices_harness.py worker``).
"""

import csv
import io
import json
import shutil
import sys
from pathlib import Path

from openpyxl import load_workbook

BACKEND = Path(__file__).resolve().parents[2] / "backend"
sys.path.insert(0, str(BACKEND))

from evals.pmo import synth  # noqa: E402

OUT = Path(__file__).resolve().parent / ".pmo"
SEED = 7
AMOUNT_HEADER = "Value in Obj. Crcy"  # the CJI3 profile's first alias of amount_project
RENAMED_HEADER = "Line amount __RUN__"
FIRST_UPDATE, SECOND_UPDATE = 1, 2  # 0-based: the planted delay starts at update index 2
AI_PAIR = ("A010", "EL-EARTH")  # the set's one AI link (activity code, cost element code)


def _cji3_csv(xlsx: Path, out: Path) -> None:
    """The CJI3 export as CSV (title rows kept), the amount column renamed."""
    sheet = load_workbook(xlsx, read_only=True).active
    assert sheet is not None
    rows = [["" if v is None else str(v) for v in row] for row in sheet.iter_rows(values_only=True)]
    header = next(i for i, row in enumerate(rows) if AMOUNT_HEADER in row)
    rows[header] = [RENAMED_HEADER if h == AMOUNT_HEADER else h for h in rows[header]]
    text = io.StringIO()
    csv.writer(text).writerows(rows)
    out.write_bytes(text.getvalue().encode("utf-8"))


def build() -> None:
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir()
    work = OUT / "set"
    work.mkdir()
    project = synth.synthetic_project(SEED, work)
    series = synth._renamed(  # the series synthetic_project wrote, with its planted delays
        synth.p6_update_series(n_updates=6, n_activities=40, delays=project.delays, seed=SEED)
    )
    first, second = series[FIRST_UPDATE], series[SECOND_UPDATE]
    assert any(d.update_index == SECOND_UPDATE for d in project.delays), "no delay planted"
    mailset = synth.aconex_mail_set(24, seed=SEED + 10, triggers=synth.MAIN_TRIGGERS)
    # The truth here must be that of the files written: rebuilt, they must be the same bytes.
    check = OUT / "check"
    check.mkdir()
    for update in (first, second):
        name = f"main-update-{update.index + 1}.xer"
        same = synth.write_xer(check / name, update).read_bytes() == (work / name).read_bytes()
        assert same, f"{name} differs from the rebuilt update"
    register = synth.aconex_register(check / "register.csv", mailset).read_bytes()
    assert register == (work / "aconex-register.csv").read_bytes(), "the register differs"
    shutil.rmtree(check)
    by_number = {m.mail_number: m for m in mailset.mails}
    reply = next(m for m in mailset.mails if m.in_reply_to and m.attachments)
    assert reply.in_reply_to is not None

    files = {
        "update1": f"main-update-{FIRST_UPDATE + 1}.xer",
        "update2": f"main-update-{SECOND_UPDATE + 1}.xer",
        "register": "aconex-register.csv",
        "attachments": "aconex-pdfs.zip",
        "unifier": "unifier-change-orders.csv",
        "fusion": "fusion-actuals.csv",
    }
    for name in files.values():
        shutil.copyfile(work / name, OUT / name)
    files["cji3"] = "sap-cji3.csv"
    _cji3_csv(work / "sap-cji3.xlsx", OUT / files["cji3"])
    shutil.rmtree(work)

    developer = next(c for c in project.cases if c.key == synth.DEVELOPER_CASE)
    main = next(c for c in project.cases if c.key == synth.MAIN_CASE)
    manifest = {
        "files": files,
        "main": {"own_organisation": main.own_organisation, "erp_system": main.erp_system},
        "developer": {"erp_system": developer.erp_system},
        "finish_change_days": (second.finish.date() - first.finish.date()).days,
        "renamed_header": RENAMED_HEADER,
        "bp_type": synth.BP_TYPE,
        "mail": {
            "number": reply.mail_number,
            "subject": reply.subject,
            "in_reply_to": reply.in_reply_to,
            "in_reply_to_subject": by_number[reply.in_reply_to].subject,
            "attachment": reply.attachments[0],
        },
        "mail_count": len(mailset.mails),
        "ai_pair": list(AI_PAIR),
    }
    (OUT / "pmo.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"wrote the PMO e2e fixtures and pmo.json to {OUT}")


if __name__ == "__main__":
    build()
