"""Migration 0001's pgvector step: self-hosted (superuser) and managed (control_extension)."""

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest
from sqlalchemy.exc import ProgrammingError

HELPERS = Path(__file__).resolve().parents[1] / "alembic" / "helpers.py"


def _load_helpers() -> ModuleType:
    spec = importlib.util.spec_from_file_location("alembic_helpers_under_test", HELPERS)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


helpers = _load_helpers()


class _PgError(Exception):
    def __init__(self, sqlstate: str) -> None:
        super().__init__(f"sqlstate {sqlstate}")
        self.sqlstate = sqlstate


def _db_error(sqlstate: str) -> ProgrammingError:
    return ProgrammingError("create extension vector", {}, _PgError(sqlstate))


class FakeServer:
    """Records the calls the decision makes, standing in for one PostgreSQL server."""

    def __init__(
        self,
        *,
        installed: bool = False,
        create_error: BaseException | None = None,
        has_control: bool = False,
        control_installs: bool = True,
    ) -> None:
        self.is_installed = installed
        self.create_error = create_error
        self.has_control = has_control
        self.control_installs = control_installs
        self.calls: list[str] = []

    def installed(self) -> bool:
        self.calls.append("installed")
        return self.is_installed

    def create(self) -> None:
        self.calls.append("create")
        if self.create_error is not None:
            raise self.create_error
        self.is_installed = True

    def has_control_extension(self) -> bool:
        self.calls.append("has_control_extension")
        return self.has_control

    def control_extension(self) -> None:
        self.calls.append("control_extension")
        if self.control_installs:
            self.is_installed = True

    def run(self) -> str:
        result: str = helpers.enable_vector_extension(
            installed=self.installed,
            create=self.create,
            has_control_extension=self.has_control_extension,
            control_extension=self.control_extension,
        )
        return result


def test_already_installed_does_nothing() -> None:
    server = FakeServer(installed=True)
    assert server.run() == "present"
    assert server.calls == ["installed"]


def test_superuser_creates_it() -> None:
    server = FakeServer()
    assert server.run() == "created"
    assert server.calls == ["installed", "create"]


def test_managed_server_uses_control_extension() -> None:
    server = FakeServer(create_error=_db_error("42501"), has_control=True)
    assert server.run() == "control_extension"
    assert server.calls == [
        "installed",
        "create",
        "has_control_extension",
        "control_extension",
        "installed",
    ]


def test_refused_without_control_extension_raises_a_clear_error() -> None:
    server = FakeServer(create_error=_db_error("42501"))
    with pytest.raises(helpers.VectorExtensionUnavailable, match="control_extension"):
        server.run()
    assert "control_extension" not in server.calls


def test_control_extension_that_installs_nothing_raises() -> None:
    server = FakeServer(create_error=_db_error("42501"), has_control=True, control_installs=False)
    with pytest.raises(helpers.VectorExtensionUnavailable, match="still missing"):
        server.run()


def test_other_create_failures_are_raised_unchanged() -> None:
    error = _db_error("58P01")  # undefined_file: pgvector is not on the server at all
    server = FakeServer(create_error=error, has_control=True)
    with pytest.raises(ProgrammingError) as raised:
        server.run()
    assert raised.value is error
    assert "has_control_extension" not in server.calls


def test_is_insufficient_privilege() -> None:
    assert helpers.is_insufficient_privilege(_db_error("42501"))
    assert helpers.is_insufficient_privilege(_PgError("42501"))
    assert not helpers.is_insufficient_privilege(_db_error("42P01"))
    assert not helpers.is_insufficient_privilege(RuntimeError("42501"))


def test_migration_0001_uses_the_helper() -> None:
    source = (HELPERS.parent / "versions" / "0001_tenants.py").read_text(encoding="utf-8")
    assert 'revision: str = "0001"' in source
    assert "ensure_vector_extension()" in source
    assert 'op.execute("create extension if not exists vector")' not in source
