"""Refine Dec 20 worker 5: install first-run smoothing.

Exposed friction, fixed here:
- install.sh blamed PEP 668 for every pip failure, including
  inside a venv (where PEP 668 cannot be the cause; the common
  failure is build isolation fetching setuptools>=77 offline).
- install.sh printed Done + bare `showproof ...` next steps even
  when showproof was not on PATH, and never proved the installed
  package answers before declaring success.
- install.sh's Python-floor error named neither the Python found
  nor its version.
- docs/install.md used a `showproof-*.whl` glob (stale-wheel trap
  on POSIX, unexpanded on Windows), had no Windows form for the
  showproof.zip route, no ensurepip/python3-venv hint, and a
  Windows skill copy that did not copy contents with -Force
  (re-run nesting/overwrite friction vs the POSIX form).
- The skill's sticky-Python probe never stated the 3.10+ floor,
  so a 3.9 winner was chosen and only failed at pip time.
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


_STUB = """#!/bin/sh
if [ "$1" = "-m" ] && [ "$2" = "pip" ]; then
  exit "${STUB_PIP_EXIT:-0}"
fi
if [ "$1" = "-m" ] && [ "$2" = "showproof" ]; then
  echo "showproof 0.3.0"
  exit "${STUB_VERIFY_EXIT:-0}"
fi
case "$*" in *sysconfig*) echo "$STUB_SCRIPTS" ;; esac
exit 0
"""


def _checkout(tmp_path):
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    shutil.copy(ROOT / "install.sh", checkout / "install.sh")
    (checkout / "pyproject.toml").write_text(
        '[project]\nname = "showproof"\n')
    return checkout


def _env(tmp_path, bindir):
    env = dict(os.environ)
    env.pop("VIRTUAL_ENV", None)
    env.pop("CONDA_PREFIX", None)
    env["PATH"] = os.pathsep.join([str(bindir), "/bin", "/usr/bin"])
    env["STUB_SCRIPTS"] = str(tmp_path / "user-scripts")
    return env


def _run(tmp_path, env):
    sh = shutil.which("sh")
    if not sh:
        return None
    return subprocess.run(
        [sh, str(_checkout(tmp_path) / "install.sh")],
        capture_output=True, text=True, timeout=30, env=env,
        cwd=tmp_path)


def _stub_python(bindir, name="python3"):
    bindir.mkdir(parents=True, exist_ok=True)
    stub = bindir / name
    stub.write_text(_STUB)
    stub.chmod(0o755)
    return stub


def test_in_venv_pip_failure_does_not_blame_pep668(tmp_path):
    venv = tmp_path / "venv"
    _stub_python(venv / "bin", "python")
    env = _env(tmp_path, tmp_path / "bin")
    env["VIRTUAL_ENV"] = str(venv)
    env["STUB_PIP_EXIT"] = "1"
    proc = _run(tmp_path, env)
    if proc is None:
        return
    assert proc.returncode == 1
    assert "PEP 668 is" in proc.stderr
    assert "not the cause" in proc.stderr
    assert "setuptools>=77" in proc.stderr
    assert "--no-index --force-reinstall" in proc.stderr
    assert "Done" not in proc.stdout


def test_outside_venv_pip_failure_still_names_pep668(tmp_path):
    _stub_python(tmp_path / "bin")
    env = _env(tmp_path, tmp_path / "bin")
    env["STUB_PIP_EXIT"] = "1"
    proc = _run(tmp_path, env)
    if proc is None:
        return
    assert proc.returncode == 1
    assert "PEP 668" in proc.stderr
    assert "venv-only" in proc.stderr


def test_done_only_after_installed_package_answers(tmp_path):
    _stub_python(tmp_path / "bin")
    env = _env(tmp_path, tmp_path / "bin")
    env["STUB_VERIFY_EXIT"] = "1"
    proc = _run(tmp_path, env)
    if proc is None:
        return
    assert proc.returncode == 1
    assert "not usable yet" in proc.stderr
    assert "Done" not in proc.stdout


def test_next_steps_use_runnable_path_when_not_on_path(tmp_path):
    _stub_python(tmp_path / "bin")
    env = _env(tmp_path, tmp_path / "bin")
    proc = _run(tmp_path, env)
    if proc is None:
        return
    assert proc.returncode == 0, proc.stderr
    scripts = env["STUB_SCRIPTS"]
    assert f"Done (showproof 0.3.0)" in proc.stdout
    assert f"{scripts}/showproof doctor" in proc.stdout
    assert f"{scripts}/showproof init claim.json" in proc.stdout
    assert "\n  showproof doctor" not in proc.stdout


def test_next_steps_not_shadowed_by_stale_path_install(tmp_path):
    bindir = tmp_path / "bin"
    _stub_python(bindir)
    stale = bindir / "showproof"
    stale.write_text("#!/bin/sh\necho stale\n")
    stale.chmod(0o755)
    scripts = tmp_path / "user-scripts"
    scripts.mkdir()
    fresh = scripts / "showproof"
    fresh.write_text("#!/bin/sh\necho fresh\n")
    fresh.chmod(0o755)
    proc = _run(tmp_path, _env(tmp_path, bindir))
    if proc is None:
        return
    assert proc.returncode == 0, proc.stderr
    assert "not the install" in proc.stderr
    assert f"{scripts}/showproof doctor" in proc.stdout
    assert "\n  showproof doctor" not in proc.stdout


def test_old_python_error_names_version_and_fix(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    stub = bindir / "python3"
    stub.write_text(
        f"#!{sys.executable}\n"
        "import sys\n"
        "if len(sys.argv) > 1 and sys.argv[1] == '-':\n"
        "    sys.version_info = (3, 9, 7)\n"
        "    exec(sys.stdin.read())\n"
        "sys.exit(0)\n")
    stub.chmod(0o755)
    proc = _run(tmp_path, _env(tmp_path, bindir))
    if proc is None:
        return
    assert proc.returncode == 1
    assert "Python 3.9.7" in proc.stderr
    assert "needs Python 3.10+" in proc.stderr
    assert "python3.11 -m venv" in proc.stderr


def test_install_doc_first_run_pins():
    doc = _read("docs/install.md")
    # Python floor checked before venv creation, both routes.
    assert doc.count("must be 3.10+") >= 2
    # ensurepip / python3-venv first-run failure named with fix.
    assert "ensurepip is not" in doc
    assert "python3-venv" in doc
    # Windows form of the showproof.zip route, exact filename.
    assert r".venv\Scripts\python.exe -m pip install --no-index " \
        r".\showproof-<version>-py3-none-any.whl --force-reinstall" in doc
    # Doctor optional rows are not an install failure.
    assert "does not mean the install" in doc
    # Windows skill copy: contents + -Force, dest folder created.
    assert r'Copy-Item -Recurse -Force skills\showproof\* ' \
        r'"$HOME\.claude\skills\showproof\"' in doc
    assert "showproof\\showproof\\" in doc
    # Update copy does not delete removed files; clean route named.
    assert "does not delete files the new version removed" in doc


def test_skill_sticky_python_states_floor():
    skill = " ".join(
        _read("skills/showproof/SKILL.md").split())
    assert "sticky" in " ".join(_read("skills/showproof/recipes/workflow.md").split())
