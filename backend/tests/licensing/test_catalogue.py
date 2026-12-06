import subprocess
import sys
from pathlib import Path
from typing import get_args

import pytest
from pydantic import ValidationError

from app.config import Settings
from app.licensing.catalogue import JOB_MODULES, MODULES, READABLE_WHEN_DROPPED
from app.worker.queue import JobKind


def test_every_job_kind_has_a_module() -> None:
    assert set(JOB_MODULES) == set(get_args(JobKind))
    assert set(JOB_MODULES.values()) <= set(MODULES)
    assert set(JOB_MODULES.values()) == {
        "notices_claims",
        "pmo",
        "tender_analysis",
        "offplan_escrow",
        "price_escalation",
    }


def test_catalogue_keys() -> None:
    assert MODULES == (
        "notices_claims",
        "tender_analysis",
        "contract_risk",
        "quote_levelling",
        "pmo",
        "offplan_escrow",
        "price_escalation",
    )
    assert READABLE_WHEN_DROPPED == {"notices_claims"}


def test_catalogue_import_does_not_pull_in_app_config() -> None:
    # The vendor tool imports the catalogue and the licence format; they must stay config-free.
    code = (
        "import sys; import app.licensing.catalogue, app.licensing.envelope, "
        "app.licensing.payload, app.licensing.keys; "
        "assert 'app.config' not in sys.modules and 'app.db' not in sys.modules"
    )
    subprocess.run([sys.executable, "-c", code], check=True, cwd=Path(__file__).parents[2])


def test_edition_setting_required(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("BINA_EDITION", raising=False)

    with pytest.raises(ValidationError) as exc:
        Settings(  # type: ignore[call-arg]
            _env_file=None,
            database_url="postgresql+asyncpg://u:p@db/x",
            database_owner_url="postgresql+asyncpg://o:p@db/x",
            s3_access_key="a",
            s3_secret_key="s",  # type: ignore[arg-type]
            ai_backend="fake",
        )

    assert exc.value.errors()[0]["loc"] == ("edition",)
    assert exc.value.errors()[0]["type"] == "missing"
