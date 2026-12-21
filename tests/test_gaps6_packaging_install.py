"""Packaging/install surface: version consistency + install docs."""
import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_script():
    spec = importlib.util.spec_from_file_location(
        "check_versions", ROOT / "scripts" / "check_versions.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_version_surfaces_consistent():
    mod = _load_script()
    found = mod.collect(ROOT)
    assert all(found.values()), found
    assert len(set(found.values())) == 1, found
    assert mod.main([str(ROOT)]) == 0


def test_version_mismatch_detected(tmp_path):
    for rel in ("pyproject.toml", "src/showproof/__init__.py",
                "skills/showproof/skill.yaml", "CHANGELOG.md",
                ".claude-plugin/plugin.json"):
        dst = tmp_path / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, dst)
    mod = _load_script()
    assert mod.main([str(tmp_path)]) == 0
    skill = tmp_path / "skills/showproof/skill.yaml"
    skill.write_text(skill.read_text().replace("0.3.0", "9.9.9"))
    assert mod.main([str(tmp_path)]) == 1
    assert mod.main([str(tmp_path / "nope")]) == 2


def test_install_doc_covers_runtimes_and_no_pypi():
    doc = (ROOT / "docs" / "install.md").read_text(encoding="utf-8")
    for needle in ("Claude Code", "Codex", "Gemini", "manual",
                   "Not on PyPI", "showproof doctor", "pip wheel",
                   "check_versions.py"):
        assert needle in doc, needle
    assert "pip install showproof`" not in doc.replace(
        "no\n`pip install showproof`", "")
    # Pin the link target, not its label: README nav distinguishes
    # the in-page [Install](#install) section from the Docs-line
    # [Install guide](docs/install.md) link.
    assert "](docs/install.md)" in (
        ROOT / "README.md").read_text(encoding="utf-8")


def test_check_versions_script_runs_standalone():
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "check_versions.py")],
        capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    assert "OK: all surfaces at" in proc.stdout
