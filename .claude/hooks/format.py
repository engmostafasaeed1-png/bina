"""PostToolUse hook: format the edited file (reads the hook payload from stdin)."""

import json
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

Command = tuple[list[str], Path]


def plan(file_path: Path, root: Path, which: Callable[[str], str | None] = shutil.which) -> list[Command]:
    """Return the (command, cwd) pairs to run for an edited file."""
    backend = root / "backend"
    frontend = root / "frontend"
    if file_path.suffix == ".py" and file_path.is_relative_to(backend):
        target = str(file_path)
        return [
            (["uv", "run", "python", "-m", "ruff", "format", target], backend),
            (["uv", "run", "python", "-m", "ruff", "check", "--fix", target], backend),
        ]
    if file_path.is_relative_to(frontend) and (frontend / "package.json").exists():
        pnpm = which("pnpm")
        if pnpm:
            return [([pnpm, "prettier", "--write", str(file_path)], frontend)]
    return []


def main() -> None:
    try:
        payload = json.load(sys.stdin)
        file_path = Path(payload["tool_input"]["file_path"]).resolve()
    except (ValueError, KeyError, TypeError, OSError):
        return
    for cmd, cwd in plan(file_path, ROOT):
        try:
            subprocess.run(cmd, cwd=cwd, check=False)
        except OSError:
            return


if __name__ == "__main__":
    main()
