"""About must identify the image, not stale deployment environment values."""
import json
from pathlib import Path

from shared.version import build_metadata


def test_docker_context_excludes_private_session_artefacts():
    rules = (Path(__file__).resolve().parents[1] / ".dockerignore").read_text().splitlines()
    for directory in ("_IMAGES/", "_CONSULTANT/"):
        assert directory in rules
        assert not any(rule.startswith("!" + directory.rstrip("/")) for rule in rules)


def test_baked_stamp_wins_over_stale_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("BUILD_DATE", "2020-01-01")
    monkeypatch.setenv("BUILD_TIME", "01:00 UTC")
    path = tmp_path / "build.json"
    path.write_text(json.dumps({"date": "2026-12-04", "time": "04:00 UTC"}))
    assert build_metadata(path) == {"date": "2026-12-04", "time": "04:00 UTC"}


def test_unbaked_build_uses_explicit_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("BUILD_DATE", "2026-12-04")
    monkeypatch.delenv("BUILD_TIME", raising=False)
    assert build_metadata(tmp_path / "missing.json") == {"date": "2026-12-04", "time": None}


def test_baked_empty_or_damaged_metadata_never_uses_runtime_stamp(tmp_path, monkeypatch):
    monkeypatch.setenv("BUILD_DATE", "2020-01-01")
    path = tmp_path / "build.json"
    for body in ('{}', '[]', '{bad json', '{"date": 12, "time": false}'):
        path.write_text(body)
        assert build_metadata(path) == {"date": None, "time": None}
