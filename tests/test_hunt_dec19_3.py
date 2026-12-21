"""Hunt Dec 19 #3: sdist contents, install.sh, doctor missing
optional tools, entry points, Python 3.10 syntax.

Exposed and fixed here:
- Shipped tests read research/* and .gitleaks.toml, which the
  sdist deliberately prunes: the suite died with FileNotFoundError
  from an extracted sdist. Those pins now drop out only when the
  file is absent (checkout behaviour unchanged).
- install.sh printed "Done. Next steps: showproof doctor" even
  when the --user scripts dir was not on PATH, so the very next
  command was "command not found". It now names the directory.
- Doctor called a Python built without sqlite3/zlib "core ready"
  although the engine imports both at startup and no check can
  run; ssl/bz2/lzma absence was not reported at all, and an https
  claim preflighted Ready then FAILed at fetch time.
- `import showproof.__main__` ran the CLI against the host argv
  and raised SystemExit; the entry is guarded now.
- test_loop114 imported tomllib unguarded (3.11+), failing the
  Python 3.10 CI leg; entry-point parity is regex-read now, and
  the 3.10 syntax/API surface is pinned below.
"""
import ast
import os
import re
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import __version__  # noqa: E402
from showproof.doctor import (  # noqa: E402
    claim_preflight, claim_tool_needs, core_ok, format_doctor,
    run_doctor)

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
ENV = dict(os.environ, PYTHONPATH=os.path.join(ROOT, "src"))


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
        return fh.read()


# ------------------------------------------------------------- sdist --

def test_sdist_pruned_files_guarded_in_shipped_tests():
    # research/ and .gitleaks.toml are intentionally unshipped
    # (packaging tests pin that); the tests that read them must
    # guard on absence or the extracted-sdist suite fails.
    for rel in ("tests/test_loop243_docs.py",
                "tests/test_loop268_settle.py",
                "tests/test_loop278_docs.py"):
        text = _read(rel)
        assert "pruned from the sdist" in text, rel
        assert "os.path.exists" in text, rel
    assert "not shipped in the sdist" in _read(
        "tests/test_swarm_dec16_security.py")
    # And the prune itself stays: shipping research to make the
    # tests pass would defeat the deliberate exclusion.
    assert "research" not in _read("MANIFEST.in")


# ---------------------------------------------------------- install.sh --

_STUB = """#!/bin/sh
if [ "$1" = "-m" ]; then exit 0; fi
case "$*" in *sysconfig*) echo "$STUB_SCRIPTS" ;; esac
exit 0
"""


def test_install_sh_warns_when_showproof_not_on_path(tmp_path):
    sh = shutil.which("sh")
    if not sh:
        return
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    shutil.copy(os.path.join(ROOT, "install.sh"),
                checkout / "install.sh")
    (checkout / "pyproject.toml").write_text(
        '[project]\nname = "showproof"\n')
    bindir = tmp_path / "bin"
    bindir.mkdir()
    stub = bindir / "python3"
    stub.write_text(_STUB)
    stub.chmod(0o755)
    scripts = tmp_path / "user-scripts"
    env = dict(os.environ)
    env.pop("VIRTUAL_ENV", None)
    env.pop("CONDA_PREFIX", None)
    # No showproof anywhere on this PATH; /bin+/usr/bin only for
    # the installer's own dirname/readlink.
    env["PATH"] = os.pathsep.join(
        [str(bindir), "/bin", "/usr/bin"])
    env["STUB_SCRIPTS"] = str(scripts)
    proc = subprocess.run(
        [sh, str(checkout / "install.sh")], capture_output=True,
        text=True, timeout=30, env=env, cwd=tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert "not on PATH" in proc.stderr
    assert str(scripts) in proc.stderr
    assert f"{scripts}/showproof doctor" in proc.stderr
    # r5: banner carries the verified installed version.
    assert re.search(r"Done \(.*\)\. Next steps:", proc.stdout)


# -------------------------------------------------------------- doctor --

def _doctor_missing_stdlib(*missing):
    return run_doctor(
        which=lambda name: None,
        find_chromium=lambda: None,
        find_spec=lambda name: None,
        find_stdlib_spec=lambda name: (
            None if name in missing else object()))


def test_doctor_core_broken_without_sqlite3_or_zlib():
    for module in ("sqlite3", "zlib"):
        results = _doctor_missing_stdlib(module)
        python = results[0]
        assert python.name == "python" and python.core
        assert not python.ok, module
        assert not core_ok(results)
        assert module in python.detail
        assert "no check can run" in python.detail
        assert python.hint  # reinstall guidance, not silence


def test_doctor_python_limits_named_not_all_ready():
    results = _doctor_missing_stdlib("ssl", "lzma")
    python = results[0]
    assert python.ok and core_ok(results)  # core itself works
    assert "python limits:" in python.detail
    assert "no ssl module" in python.detail
    assert "no lzma module" in python.detail
    text = format_doctor(results)
    assert "All tools ready." not in text
    assert "Python limits named above" in text


def test_doctor_claim_preflight_blocks_missing_stdlib_feature():
    results = _doctor_missing_stdlib("ssl", "bz2")
    https = claim_tool_needs(
        [{"type": "url", "url": "https://example.com"}])
    assert https["stdlib_features"] == ["ssl"]
    verdict = claim_preflight(results, https)
    assert not verdict["ready"]
    assert verdict["blocking"] == ["python"]
    http = claim_tool_needs(
        [{"type": "url", "url": "http://example.com"}])
    assert http["stdlib_features"] == []
    assert claim_preflight(results, http)["ready"]
    tar = claim_tool_needs(
        [{"type": "archive", "path": "pkg.tar.bz2"}])
    assert tar["stdlib_features"] == ["bz2"]
    assert not claim_preflight(results, tar)["ready"]
    zip_claim = claim_tool_needs(
        [{"type": "archive", "path": "pkg.zip"}])
    assert claim_preflight(results, zip_claim)["ready"]


# -------------------------------------------------------- entry points --

def test_main_module_import_has_no_side_effect():
    proc = subprocess.run(
        [sys.executable, "-c",
         "import showproof.__main__; print('imported')",
         "--bogus-host-argv"],
        capture_output=True, text=True, timeout=30, env=ENV,
        cwd=ROOT)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "imported"
    proc = subprocess.run(
        [sys.executable, "-m", "showproof", "--version"],
        capture_output=True, text=True, timeout=30, env=ENV,
        cwd=ROOT)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == f"showproof {__version__}"


def test_console_scripts_resolve_to_callables():
    scripts = dict(re.findall(
        r'^(showproof[a-z-]*) = "(showproof\.[^"]+)"',
        _read("pyproject.toml"), re.M))
    assert scripts == {
        "showproof": "showproof.cli:main",
        "showproof-precommit": "showproof.precommit:main",
        "showproof-precommit-lint":
            "showproof.precommit:main_lint",
        "showproof-mcp": "showproof.mcp:main",
    }
    import importlib
    for target in scripts.values():
        module_name, attr = target.split(":")
        assert callable(getattr(
            importlib.import_module(module_name), attr)), target


# ------------------------------------------------------------ py3.10 --

def test_runtime_sources_parse_as_python310():
    roots = ("src", "scripts", "evals", "examples", "skills")
    checked = 0
    for root in roots:
        for base, dirs, names in os.walk(os.path.join(ROOT, root)):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            for name in names:
                if not name.endswith(".py"):
                    continue
                path = os.path.join(base, name)
                with open(path, encoding="utf-8") as fh:
                    # feature_version rejects 3.11+ syntax (except*,
                    # type statements, ...) on any host Python.
                    ast.parse(fh.read(), filename=path,
                              feature_version=(3, 10))
                checked += 1
    assert checked >= 40, checked


def test_no_unguarded_tomllib_import_anywhere():
    # tomllib is 3.11+; an unguarded import breaks the minimum
    # Python even when the syntax parses as 3.10.
    for root in ("src", "tests", "scripts", "evals"):
        for base, dirs, names in os.walk(os.path.join(ROOT, root)):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            for name in names:
                if not name.endswith(".py"):
                    continue
                path = os.path.join(base, name)
                with open(path, encoding="utf-8") as fh:
                    text = fh.read()
                if re.search(r"^\s*(import tomllib|"
                             r"from tomllib import)", text, re.M):
                    assert ("except ModuleNotFoundError" in text
                            or "version_info" in text), path
