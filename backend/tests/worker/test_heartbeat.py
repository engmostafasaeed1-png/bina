"""The worker heartbeat file: the laptop stack's worker health check reads its age."""

import time
from pathlib import Path

import pytest

from app.ai.fake_backend import FakeBackend
from app.ai.gateway import FixedBackends
from app.config import get_settings
from app.directory import FakeDirectory
from app.documents.storage import ObjectStore
from app.mail import MemoryMailer
from app.worker import main as worker_main
from app.worker.handlers import WorkerContext
from app.worker.heartbeat import heartbeat_age, write_heartbeat
from app.worker.main import run_worker


def _ctx() -> WorkerContext:
    return WorkerContext(
        store=ObjectStore.from_settings(),
        backends=FixedBackends(FakeBackend()),
        directory=FakeDirectory({}),
        mailer=MemoryMailer(),
    )


def _quiet_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    async def nothing(*_: object) -> None:
        return None

    monkeypatch.setattr(worker_main, "claim", nothing)
    monkeypatch.setattr(worker_main, "send_due_reminders", nothing)
    monkeypatch.setattr(worker_main, "send_licence_warnings", nothing)
    monkeypatch.setattr(worker_main, "sweep_escrow_imports", nothing)


async def test_each_worker_round_writes_the_heartbeat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _quiet_loop(monkeypatch)
    beat = tmp_path / "worker.heartbeat"

    await run_worker(_ctx(), once=True, heartbeat=beat)

    assert beat.exists()
    age = heartbeat_age(beat)
    assert age is not None and 0 <= age < 5


async def test_no_heartbeat_file_without_a_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _quiet_loop(monkeypatch)
    await run_worker(_ctx(), once=True)
    assert list(tmp_path.iterdir()) == []


def test_heartbeat_age_is_none_for_a_missing_file_and_grows(tmp_path: Path) -> None:
    beat = tmp_path / "hb"
    assert heartbeat_age(beat) is None
    write_heartbeat(beat, now=time.time() - 120)
    age = heartbeat_age(beat)
    assert age is not None and 119 <= age < 130


def test_heartbeat_setting_defaults_to_off() -> None:
    assert get_settings().worker_heartbeat_file == ""
