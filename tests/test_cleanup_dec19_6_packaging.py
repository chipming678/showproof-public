"""Packaging cleanup (dec19 worker 6): lean CI, showproof.zip
delivery naming, wheel build config.

Lean CI was prepared as scripts/lean-ci.patch (dec19) and applied
2026-12-21; the patch file is gone and ci.yml itself now carries
the lean markers this test guards.
"""
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def test_lean_ci_applied():
    # Applied 2026-12-21: the spent patch file must not linger
    # (it would claim NOT APPLIED and no longer apply cleanly).
    assert not (ROOT / "scripts/lean-ci.patch").exists()
    ci = _read(".github/workflows/ci.yml")
    assert "workflow_dispatch:" in ci
    # Lean push/PR matrix and full manual matrix, both present.
    assert '"python":["3.10","3.13"]' in ci
    assert '"os":["ubuntu-latest"]' in ci
    assert '"python":["3.10","3.11","3.12","3.13","3.14"]' in ci
    assert '"macos-latest","windows-latest"' in ci
    # Superseded runs cancel on any ref, not just PRs.
    assert "cancel-in-progress: true" in ci
    # smoke/action/package capped at 15 minutes. The test job's
    # cap comes from the matrix (2026-12-22: unsharded py3.10
    # hit 15 min at ~34% of the suite, ~44 min total): lean
    # 1/4-suite shards get 30, unsharded manual jobs get 90.
    assert ci.count("timeout-minutes: 15") == 3
    assert "timeout-minutes: ${{ matrix.timeout }}" in ci
    assert '"shard":[0,1,2,3],"shards":[4],"timeout":[30]' in ci
    assert '"shard":[0],"shards":[1],"timeout":[90]' in ci
    # Only the composite-action job is manual-dispatch only
    # (2026-12-22): the cheap smoke + package jobs run on every
    # push/PR so a broken claim/wheel fails the push. Pin per
    # job, not just the count, so the gate cannot drift onto
    # smoke/package while the count stays 1.
    assert ci.count(
        "if: github.event_name == 'workflow_dispatch'") == 1
    jobs = ci.split("\n  smoke:\n", 1)[1]
    smoke, rest = jobs.split("\n  action:\n", 1)
    action, package = rest.split("\n  package:\n", 1)
    # Job-level gate is 4-space indented; step-level ifs (e.g.
    # smoke's upload `if: always()`) are 8-space and stay legal.
    assert "\n    if:" not in smoke
    assert "\n    if:" not in package
    assert "\n    if: github.event_name == 'workflow_dispatch'" \
        in action


def test_showproof_zip_is_the_named_delivery_package():
    install = _read("docs/install.md")
    assert "`showproof.zip` is the delivery package" in install
    assert "the main file" in install
    assert "START-HERE" in install
    assert "pip install --no-index" in install
    # The zip itself is not installable; the wheel inside is.
    assert "Do not `pip install\nshowproof.zip`" in install \
        or "Do not `pip install showproof.zip`" in install
    assert "/*.zip" in _read(".gitignore")


def test_manifest_no_longer_ships_lean_ci_patch():
    assert "scripts/lean-ci.patch" not in _read("MANIFEST.in")
    assert "scripts/check_versions.py" in _read("MANIFEST.in")


def test_wheel_build_config():
    # tomllib is 3.11+; the suite must still collect on the
    # 3.10 minimum (guard pattern from test_loop1_perf).
    try:
        import tomllib
    except ModuleNotFoundError:
        pytest.skip("tomllib needs 3.11+")
    data = tomllib.loads(_read("pyproject.toml"))
    assert data["build-system"]["build-backend"] == \
        "setuptools.build_meta"
    assert any(r.startswith("setuptools>=")
               for r in data["build-system"]["requires"])
    project = data["project"]
    assert project["name"] == "showproof"
    assert project["requires-python"] == ">=3.10"
    assert "dependencies" not in project  # zero core deps
    assert set(project["scripts"]) == {
        "showproof", "showproof-precommit",
        "showproof-precommit-lint", "showproof-mcp"}
    assert data["tool"]["setuptools"]["packages"]["find"]["where"] \
        == ["src"]
    assert data["tool"]["setuptools"]["package-data"]["showproof"] \
        == ["py.typed"]
    assert (ROOT / "src/showproof/py.typed").exists()
