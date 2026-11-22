"""PostToolUse hook: format the edited file (reads the hook payload from stdin)."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def run(cmd: list[str], cwd: Path) -> None:
    subprocess.run(cmd, cwd=cwd, check=False)


def main() -> None:
    try:
        payload = json.load(sys.stdin)
        file_path = Path(payload["tool_input"]["file_path"]).resolve()
    except (ValueError, KeyError, OSError):
        return

    backend = ROOT / "backend"
    frontend = ROOT / "frontend"
    if file_path.suffix == ".py" and file_path.is_relative_to(backend):
        run(["uv", "run", "ruff", "format", str(file_path)], backend)
        run(["uv", "run", "ruff", "check", "--fix", str(file_path)], backend)
    elif file_path.is_relative_to(frontend) and (frontend / "package.json").exists():
        pnpm = shutil.which("pnpm")
        if pnpm:
            run([pnpm, "prettier", "--write", str(file_path)], frontend)


if __name__ == "__main__":
    main()
