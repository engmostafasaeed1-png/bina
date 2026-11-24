"""Source-level guards for the release image (the image itself is checked by the CI job)."""

from pathlib import Path

REPO = Path(__file__).parents[3]
APP = REPO / "backend" / "app"


def test_dev_key_id_and_private_key_header_appear_only_where_allowed() -> None:
    # The release stage fails the build on these strings anywhere in /app/app, so the only file
    # allowed to hold the dev key id is the one the stage deletes.
    for path in APP.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "PRIVATE KEY" not in text, path
        if path.name != "dev_keys.py":
            assert "dev-1" not in text, path


def test_only_keys_py_imports_dev_keys() -> None:
    for path in APP.rglob("*.py"):
        if path.name in {"keys.py", "dev_keys.py"} and path.parent.name == "licensing":
            continue
        assert "dev_keys" not in path.read_text(encoding="utf-8"), path


def test_ci_has_release_image_job() -> None:
    ci = (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")

    assert "release-image:" in ci
    assert "--build-arg BINA_BUILD=release" in ci
