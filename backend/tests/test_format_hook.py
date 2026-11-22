import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType

HOOK = Path(__file__).resolve().parents[2] / ".claude" / "hooks" / "format.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("format_hook", HOOK)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


hook = _load()


def test_backend_python_file_gets_ruff(tmp_path: Path) -> None:
    f = tmp_path / "backend" / "app" / "x.py"
    cmds = hook.plan(f, tmp_path)
    assert [c[0][4:6] for c in cmds] == [["ruff", "format"], ["ruff", "check"]]
    assert all(c[1] == tmp_path / "backend" for c in cmds)


def test_non_python_and_outside_files_ignored(tmp_path: Path) -> None:
    assert hook.plan(tmp_path / "backend" / "README.md", tmp_path) == []
    assert hook.plan(tmp_path / "other" / "x.py", tmp_path) == []


def test_frontend_needs_package_json(tmp_path: Path) -> None:
    f = tmp_path / "frontend" / "a.ts"
    assert hook.plan(f, tmp_path, which=lambda _: "pnpm") == []
    (tmp_path / "frontend").mkdir()
    (tmp_path / "frontend" / "package.json").write_text("{}")
    cmds = hook.plan(f, tmp_path, which=lambda _: "pnpm")
    assert cmds[0][0][:3] == ["pnpm", "prettier", "--write"]
    assert hook.plan(f, tmp_path, which=lambda _: None) == []


def test_main_never_crashes_on_bad_payload() -> None:
    for payload in ["not json", json.dumps({"tool_input": "oops"}), json.dumps({})]:
        result = subprocess.run(
            [sys.executable, str(HOOK)], input=payload, text=True, capture_output=True
        )
        assert result.returncode == 0
        assert result.stderr == ""
