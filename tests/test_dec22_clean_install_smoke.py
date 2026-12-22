"""Dec 22 clean-install smoke script pins.

The CI packaging job (wheel -> clean venv -> run elsewhere) runs
on every push/PR; scripts/clean_install_smoke.py is the same
receipt locally, before pushing. These pins keep the script shipped in the
sdist and documented where contributors look, and keep its
--help working without building anything (the full smoke builds
a wheel and a venv; it is run by hand / pre-release, not in the
unit suite). The script itself must stay able to fail: it checks
a false claim and requires a nonzero exit.
Run: pytest tests/test_dec22_clean_install_smoke.py
"""
import os
import subprocess
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
        return fh.read()


def test_smoke_script_ships_and_is_documented():
    assert os.path.isfile(
        os.path.join(ROOT, "scripts", "clean_install_smoke.py"))
    assert "scripts/clean_install_smoke.py" in _read("MANIFEST.in")
    assert "scripts/clean_install_smoke.py" in _read("CONTRIBUTING.md")


def test_smoke_script_can_fail_and_stays_offline_at_install():
    src = _read("scripts/clean_install_smoke.py")
    # Install step must not contact an index (zero core deps),
    # and the false claim must be required to fail.
    assert '"--no-index"' in src
    assert "false claim PASSed" in src
    assert "set(c._RUNNERS) == set(c.CHECK_TYPES)" in src


def test_smoke_script_help_runs():
    proc = subprocess.run(
        [sys.executable,
         os.path.join(ROOT, "scripts", "clean_install_smoke.py"),
         "--help"],
        capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    assert "clean venv" in proc.stdout
