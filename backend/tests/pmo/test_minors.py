"""Final fix wave minors: heartbeats per rows read, text encodings only, Unifier amount rounding,
and the reader chosen by the file's content."""

import io
import uuid
import zipfile
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from app.pmo import runner
from app.pmo.sources.tabular import tabular_kind
from app.pmo.unifier import _amount
from app.worker.handlers import WorkerContext
from tests.pmo.conftest import seed_project, token, upload
from tests.pmo.test_cost_import import CM, counts, project_for, run_erp_import
from tests.pmo.test_mail_import import run_mail_import
from tests.pmo.test_unifier_import import run_unifier_import

ROWS = 4001  # two full counts of 2,000 rows read


@pytest.fixture
def beats(monkeypatch: pytest.MonkeyPatch) -> list[bool]:
    """The heartbeats an import asks for (``True`` when forced), without the throttle."""
    asked: list[bool] = []

    async def heartbeat(self: runner.ImportContext, force: bool = False) -> None:
        asked.append(force)

    monkeypatch.setattr(runner.ImportContext, "heartbeat", heartbeat)
    return asked


async def test_cost_heartbeats_while_every_row_is_another_projects(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
    beats: list[bool],
) -> None:
    tenant = pmo_tenants[0]
    project = await project_for(tenant)  # its ERP project is P-1001
    path = tmp_path / "budget.csv"
    path.write_text(
        "Project,Cost Element,Amount\n" + "".join(f"P-9,E{i},1\n" for i in range(ROWS)),
        encoding="utf-8",
    )

    body = await run_erp_import(
        client, worker_ctx, tenant, project, path, "generic_snapshot", record_kind="budget"
    )

    assert body["report"]["skipped_by_reason"] == {"other_project": ROWS}, body
    assert beats.count(False) >= 2


async def test_mail_heartbeats_while_every_row_is_skipped(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
    beats: list[bool],
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    path = tmp_path / "register.csv"
    path.write_text(  # no sent date: every row is skipped
        "Mail No,Subject\n" + "".join(f"ACX-{i},Letter\n" for i in range(ROWS)),
        encoding="utf-8",
    )

    body = await run_mail_import(client, worker_ctx, tenant, project, path)

    assert body["report"]["skipped_by_reason"] == {"missing_required": ROWS}, body
    assert beats.count(False) >= 2


async def test_unifier_heartbeats_while_every_row_is_a_duplicate(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
    beats: list[bool],
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    path = tmp_path / "records.csv"
    path.write_text("Record No,Title\n" + "CO-1,Extra\n" * ROWS, encoding="utf-8")

    body = await run_unifier_import(client, worker_ctx, tenant, project, path)

    assert body["report"]["skipped_by_reason"] == {"duplicate_in_file": ROWS - 1}, body
    assert beats.count(False) >= 2


@pytest.mark.parametrize("encoding", ["rot13", "hex", "base64", "nope"])
async def test_a_codec_that_is_not_a_text_encoding_is_refused_at_upload(
    client: httpx.AsyncClient, pmo_tenants: list[uuid.UUID], tmp_path: Path, encoding: str
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    path = tmp_path / "register.csv"
    path.write_text("Mail No,Subject\nACX-1,Letter\n", encoding="utf-8")

    response = await upload(client, token(tenant, CM), project, "aconex", path, encoding=encoding)

    assert response.status_code == 422, response.text
    assert response.json()["code"] == "invalid_option"


async def test_a_text_encoding_is_accepted_in_any_case(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    path = tmp_path / "register.csv"
    path.write_text("Mail No,Subject,Sent Date\nACX-1,Letter,03/02/2027\n", encoding="cp1256")

    body = await run_mail_import(client, worker_ctx, tenant, project, path, encoding="CP1256")

    assert body["status"] == "done", body
    assert counts(body)["imported"] == 1


def test_unifier_amount_is_rounded_before_the_limit_check() -> None:
    assert _amount(Decimal("1.23456")) == Decimal("1.2346")
    assert _amount(Decimal("9999999999999999.9999")) == Decimal("9999999999999999.9999")
    with pytest.raises(ValueError):
        _amount(Decimal("9999999999999999.99995"))  # rounds up to 10^16
    with pytest.raises(ValueError):
        _amount(Decimal("1e40"))


async def test_unifier_amount_that_rounds_past_the_limit_skips_its_row(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    path = tmp_path / "records.csv"
    path.write_text(
        "Record No,Title,Amount\nCO-1,Big,9999999999999999.99995\nCO-2,Fine,10.5\n",
        encoding="utf-8",
    )

    body = await run_unifier_import(client, worker_ctx, tenant, project, path)

    assert body["status"] == "done", body
    assert body["report"]["skipped_by_reason"] == {"bad_amount": 1}
    assert counts(body)["imported"] == 1


def workbook_bytes() -> bytes:
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.append(["Record No", "Title"])
    sheet.append(["CO-1", "Extra"])
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def test_the_content_decides_xlsx_or_csv(tmp_path: Path) -> None:
    misnamed = tmp_path / "records.csv"
    misnamed.write_bytes(workbook_bytes())
    plain = tmp_path / "records.xlsx"
    plain.write_text("Record No,Title\nCO-1,Extra\n", encoding="utf-8")
    other_zip = tmp_path / "other.xlsx"
    with zipfile.ZipFile(other_zip, "w") as archive:
        archive.writestr("readme.txt", "hello")

    assert tabular_kind(misnamed) == "xlsx"
    assert tabular_kind(plain) == "csv"
    assert tabular_kind(other_zip) == "csv"


async def test_an_xlsx_named_csv_is_read_as_a_workbook(
    client: httpx.AsyncClient,
    pmo_tenants: list[uuid.UUID],
    worker_ctx: WorkerContext,
    tmp_path: Path,
) -> None:
    tenant = pmo_tenants[0]
    project = await seed_project(tenant)
    path = tmp_path / "records.xlsm"  # the upload sniffs a workbook whatever its name
    path.write_bytes(workbook_bytes())

    body = await run_unifier_import(client, worker_ctx, tenant, project, path)

    assert body["status"] == "done", body
    assert counts(body)["imported"] == 1
