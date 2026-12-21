"""init --suggest (template experience/token saving) + PEP 639.

Suggestion is deterministic and local: repo signals pick the
starter template, a previous claim's check structure is reused
blanked. PEP 639: license expression + license-files, setuptools
floor, no license classifier.
"""
import json
import os
import subprocess
import sys

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "src"))

from showproof.templates import suggest_claim  # noqa: E402


def _touch(root, rel, text="x"):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    return path


def test_suggest_video_from_media(tmp_path):
    _touch(str(tmp_path), "out/final.mp4")
    _touch(str(tmp_path), "out/clip.mov")
    label, claim, reasons = suggest_claim(str(tmp_path))
    assert label == "video"
    assert any("video" in r for r in reasons)
    assert claim["checks"]


def test_suggest_data_from_csv(tmp_path):
    _touch(str(tmp_path), "data/export.csv")
    _touch(str(tmp_path), "data/more.csv")
    label, _, reasons = suggest_claim(str(tmp_path))
    assert label == "data"
    assert reasons


def test_suggest_code_default_empty(tmp_path):
    label, _, reasons = suggest_claim(str(tmp_path))
    assert label == "code"
    assert "defaulting" in reasons[0]


def test_suggest_past_claim_shape_blanked(tmp_path):
    past = {
        "task": "old task", "claim": "old claim",
        "max_age_seconds": 7200,
        "checks": [
            {"type": "file", "name": "thing", "path": "secret/path.py",
             "contains": "needle", "min_bytes": 10},
            {"type": "command", "name": "run", "command": "make test",
             "expect_exit": 0},
        ],
    }
    _touch(str(tmp_path), "claim.json", json.dumps(past))
    _touch(str(tmp_path), "final.mp4")
    label, claim, reasons = suggest_claim(
        str(tmp_path), exclude=str(tmp_path / "new-claim.json"))
    assert label == "past-claim"
    assert [c["type"] for c in claim["checks"]] == ["file", "command"]
    blob = json.dumps(claim)
    assert "secret/path.py" not in blob
    assert "needle" not in blob
    assert "make test" not in blob
    assert "REPLACE_ME" in blob
    assert claim["max_age_seconds"] == 7200
    assert "previous claim" in reasons[0]


def test_cli_init_suggest_writes_and_explains(tmp_path):
    _touch(str(tmp_path), "final.mp4")
    env = dict(os.environ, PYTHONPATH=os.path.join(ROOT, "src"))
    proc = subprocess.run(
        [sys.executable, "-m", "showproof", "init",
         str(tmp_path / "claim.json"), "--suggest"],
        capture_output=True, text=True, env=env, cwd=str(tmp_path))
    assert proc.returncode == 0, proc.stderr
    assert "Suggested video template" in proc.stdout
    claim = json.loads((tmp_path / "claim.json").read_text())
    assert any(c["type"] == "video" for c in claim["checks"])


def test_cli_init_suggest_conflicts(tmp_path):
    env = dict(os.environ, PYTHONPATH=os.path.join(ROOT, "src"))
    proc = subprocess.run(
        [sys.executable, "-m", "showproof", "init",
         str(tmp_path / "claim.json"), "--suggest",
         "--template", "code"],
        capture_output=True, text=True, env=env, cwd=str(tmp_path))
    assert proc.returncode == 2
    assert "--suggest" in proc.stderr


def test_pep639_license_metadata():
    with open(os.path.join(ROOT, "pyproject.toml"),
              encoding="utf-8") as fh:
        py = fh.read()
    assert 'license = "MIT"' in py
    assert 'license-files = ["LICENSE"]' in py
    assert "License ::" not in py
    assert 'requires = ["setuptools>=77"]' in py
    with open(os.path.join(ROOT, "LICENSE"), encoding="utf-8") as fh:
        assert fh.read().startswith("MIT License")
