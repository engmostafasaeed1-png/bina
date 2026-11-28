"""Source-level guards for the release image (the image itself is checked by the CI job)."""

from pathlib import Path

REPO = Path(__file__).parents[3]
BACKEND = REPO / "backend"
APP = BACKEND / "app"


def _scanned_files() -> list[Path]:
    # The same paths and file types the Dockerfile's grep covers: every file under these two.
    return [
        p
        for root in (APP, BACKEND / "alembic")
        for p in root.rglob("*")
        if p.is_file() and "__pycache__" not in p.parts
    ]


def test_dev_key_id_and_private_key_header_appear_only_where_allowed() -> None:
    # The release stage fails the build on these strings anywhere in app/ and alembic/, so the
    # only file allowed to hold the dev key id is the one the stage deletes.
    for path in _scanned_files():
        text = path.read_text(encoding="utf-8", errors="ignore")
        assert "PRIVATE KEY" not in text, path
        if path.name != "dev_keys.py":
            assert "dev-1" not in text, path


def test_only_keys_py_imports_dev_keys() -> None:
    for path in APP.rglob("*.py"):
        if path.parent.name == "licensing" and path.name in {"keys.py", "dev_keys.py"}:
            continue
        assert "dev_keys" not in path.read_text(encoding="utf-8"), path


def test_ci_has_release_image_job() -> None:
    ci = (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")

    assert "release-image:" in ci
    assert "--build-arg BINA_BUILD=release" in ci
    assert "check-release-image.sh" in ci


def test_dockerignore_excludes_dev_keys_and_tests() -> None:
    lines = {
        line.strip()
        for line in (BACKEND / ".dockerignore").read_text().splitlines()
        if line.strip()
    }

    assert {"tests/", "tools/", "**/*.pem"} <= lines


def test_dockerfile_release_stage_removes_dev_keys() -> None:
    dockerfile = (BACKEND / "Dockerfile").read_text()

    assert "ARG BINA_BUILD=release" in dockerfile
    assert "rm -f app/licensing/dev_keys.py" in dockerfile
    assert '= "release"' in dockerfile
    assert "app/licensing/_build.py" in dockerfile
    assert "grep -rIl" in dockerfile and "PRIVATE KEY" in dockerfile


def test_dockerfile_final_stage_copies_only_the_stripped_source() -> None:
    dockerfile = (BACKEND / "Dockerfile").read_text()
    final = dockerfile.split("FROM ")[-1]

    assert "AS src" in dockerfile
    assert "COPY --from=src /app/app" in final
    assert "COPY app" not in final  # the unstripped source must never be a final-stage layer
    assert "BINA_BUILD must be 'release' or 'dev'" in dockerfile
