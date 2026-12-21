"""Loop cycle-88 tests: packaging round 4.

Proven by building the real artifacts once from the current tree
(wheel 519,837 B / 35 files incl. chain/scaffold/toolpath, sdist
2,988,955 B / 263 files, no research/junks/history/.tmp leaks,
exec bits preserved, no case collisions or non-ASCII names) and
by planting junk in a scratch copy: `recursive-include skills *`
shipped a planted .env, .DS_Store and SKILL.md.bak into the
sdist, and .tmp-* scratch shipped from docs/ and tests/. Worker
scratch (.tmp-loop55/, .tmp-j24-*.png) also sat untracked in git
status. install.sh skipped a valid conda env after a stale
VIRTUAL_ENV, silently ignored a stale CONDA_PREFIX, and blamed
PEP 668 when the chosen python simply had no pip. The package
is fully annotated but shipped no py.typed, so downstream type
checkers ignored the annotations.

Static/stub assertions only: no network, no build (CI's package
job builds and installs the real artifacts).

Plain-assert test_* functions; run with pytest or directly:
    python3 tests/test_loop88_packaging.py
"""
import os
import re
import shutil
import subprocess
import tempfile

ROOT = os.path.join(os.path.dirname(__file__), "..")
SH = shutil.which("sh")

_STUB = """#!/bin/sh
printf '%s\\n' "$@" >> "$STUB_LOG"
printf -- '---\\n' >> "$STUB_LOG"
if [ "$1" = "-m" ]; then exit "${STUB_PIP_RC:-0}"; fi
exit 0
"""

# Same stub, but `python -c "import pip"` fails: a pip-less python.
_STUB_NO_PIP = """#!/bin/sh
printf '%s\\n' "$@" >> "$STUB_LOG"
printf -- '---\\n' >> "$STUB_LOG"
case "$*" in *"import pip"*) exit 1 ;; esac
if [ "$1" = "-m" ]; then exit 0; fi
exit 0
"""


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
        text = fh.read()
    if rel == "skills/showproof/SKILL.md":
        # Skill split: core + per-task recipes; pins read the bundle.
        import glob as _glob
        for _f in sorted(_glob.glob(os.path.join(
                ROOT, "skills/showproof/recipes/*.md"))):
            with open(_f, encoding="utf-8") as fh:
                text += "\n" + fh.read()
    return text


def _checkout(tmp):
    dest = os.path.join(tmp, "checkout")
    os.makedirs(dest)
    shutil.copy(os.path.join(ROOT, "install.sh"),
                os.path.join(dest, "install.sh"))
    with open(os.path.join(dest, "pyproject.toml"), "w") as fh:
        fh.write('[project]\nname = "showproof"\n')
    return dest


def _stub_python(path, body=_STUB):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        fh.write(body)
    os.chmod(path, 0o755)
    return path


def _run(script, tmp, env_extra=None):
    log = os.path.join(tmp, "stub.log")
    env = dict(os.environ)
    env.pop("VIRTUAL_ENV", None)
    env.pop("CONDA_PREFIX", None)
    env["STUB_LOG"] = log
    env.update(env_extra or {})
    proc = subprocess.run([SH, script], capture_output=True,
                          text=True, timeout=30, env=env, cwd=tmp)
    calls = []
    if os.path.exists(log):
        calls = [c.splitlines() for c in
                 open(log).read().split("---\n") if c.strip()]
    return proc, calls


def _pip_calls(calls):
    return [c for c in calls if c[:2] == ["-m", "pip"]]


# ------------------------------------------------------------- install.sh --

def test_install_sh_stale_venv_falls_back_to_conda():
    # The old elif skipped conda entirely after a stale venv and
    # aimed --user at the system Python.
    if not SH:
        return
    with tempfile.TemporaryDirectory() as tmp:
        checkout = _checkout(tmp)
        stale = os.path.join(tmp, "deleted-venv")
        os.makedirs(stale)
        conda = os.path.join(tmp, "conda-env")
        _stub_python(os.path.join(conda, "bin", "python"))
        proc, calls = _run(os.path.join(checkout, "install.sh"), tmp,
                           {"VIRTUAL_ENV": stale,
                            "CONDA_PREFIX": conda})
        assert proc.returncode == 0, proc.stderr
        assert "ignoring it" in proc.stderr
        pip = _pip_calls(calls)
        assert len(pip) == 1 and "--user" not in pip[0], calls


def test_install_sh_stale_conda_warns_and_keeps_user():
    if not SH:
        return
    with tempfile.TemporaryDirectory() as tmp:
        checkout = _checkout(tmp)
        bindir = os.path.join(tmp, "bin")
        _stub_python(os.path.join(bindir, "python3"))
        stale = os.path.join(tmp, "deleted-conda")
        os.makedirs(stale)
        proc, calls = _run(
            os.path.join(checkout, "install.sh"), tmp,
            {"CONDA_PREFIX": stale,
             "PATH": bindir + os.pathsep + os.environ["PATH"]})
        assert proc.returncode == 0, proc.stderr
        assert "CONDA_PREFIX" in proc.stderr
        assert "ignoring it" in proc.stderr
        pip = _pip_calls(calls)
        assert len(pip) == 1 and "--user" in pip[0], calls


def test_install_sh_no_pip_fails_with_honest_hint():
    if not SH:
        return
    with tempfile.TemporaryDirectory() as tmp:
        checkout = _checkout(tmp)
        venv = os.path.join(tmp, "venv")
        _stub_python(os.path.join(venv, "bin", "python"),
                     _STUB_NO_PIP)
        proc, calls = _run(os.path.join(checkout, "install.sh"), tmp,
                           {"VIRTUAL_ENV": venv})
        assert proc.returncode == 1
        assert "no pip module" in proc.stderr
        assert "PEP 668" not in proc.stderr  # wrong diagnosis
        assert not _pip_calls(calls)  # never reached the install


# ------------------------------------------------------- sdist / gitignore --

def test_manifest_global_excludes_scratch_and_secrets():
    manifest = _read("MANIFEST.in")
    for pattern in (".DS_Store", ".env", ".env.*", "*.bak",
                    "*.orig", "*.rej", "*.swp", ".tmp*"):
        assert re.search(r"(?m)^global-exclude .*%s( |$)"
                         % re.escape(pattern), manifest), pattern
    # skills assets still ship wholesale; the excludes above are
    # what keep a stray secret/editor file out of that net.
    assert "recursive-include skills *" in manifest


def test_gitignore_covers_scratch_and_root_sdist():
    ignore = _read(".gitignore")
    lines = {line.strip() for line in ignore.splitlines()}
    for pattern in (".tmp*", "/*.tar.gz", ".eggs/", ".coverage.*"):
        assert pattern in lines, pattern
    # The badge is meant to be committed (README "Badge + history"):
    # only the history file is ignored, never the whole directory.
    assert "**/.showproof/history.jsonl" in lines
    assert ".showproof/" not in lines
    assert ".showproof" not in lines


# ------------------------------------------------------------------ typing --

def test_py_typed_ships_and_matches_annotations():
    marker = os.path.join(ROOT, "src", "showproof", "py.typed")
    assert os.path.exists(marker)
    assert os.path.getsize(marker) == 0  # PEP 561 marker, no content
    pyproject = _read("pyproject.toml")
    assert 'showproof = ["py.typed"]' in pyproject
    assert '"Typing :: Typed"' in pyproject
    # The marker is honest only while the package stays annotated.
    pkg = os.path.join(ROOT, "src", "showproof")
    annotated = 0
    for name in os.listdir(pkg):
        if name.endswith(".py"):
            source = open(os.path.join(pkg, name),
                          encoding="utf-8").read()
            if "from __future__ import annotations" in source:
                annotated += 1
    assert annotated >= 15, annotated


# ------------------------------------------------------------- metadata --

def test_version_consistent_across_surfaces():
    pyproject = _read("pyproject.toml")
    version = re.search(r'(?m)^version = "([^"]+)"', pyproject)
    assert version
    init = _read(os.path.join("src", "showproof", "__init__.py"))
    assert '__version__ = "%s"' % version.group(1) in init
    changelog = _read("CHANGELOG.md")
    assert "## [Unreleased]" in changelog
    assert "## [%s]" % version.group(1) in changelog


def test_pyproject_metadata_honest_until_launch():
    pyproject = _read("pyproject.toml")
    description = re.search(r'(?m)^description = "([^"]+)"',
                            pyproject)
    assert description and len(description.group(1)) <= 200
    assert 'readme = "README.md"' in pyproject
    assert "keywords = [" in pyproject
    # No project URLs until the owner fills the OWNER placeholder
    # (launch day): a guessed URL would ship in every wheel.
    # Update this test in the same change that adds them.
    assert "[project.urls]" not in pyproject
    assert "OWNER" not in pyproject


def test_readme_relative_links_resolve_in_repo():
    # README is the PyPI long description (text/markdown): relative
    # links break there until OWNER URLs land, but every target
    # must at least exist in the repo/sdist so GitHub renders and
    # launch day is a prefix swap, not a link hunt. Fenced code
    # (the badge-embed example) is not a live link.
    readme = _read("README.md")
    prose = re.sub(r"```.*?```", "", readme, flags=re.S)
    targets = re.findall(r"\]\(([^)]+)\)", prose)
    relative = [t for t in targets
                if not t.startswith(("http://", "https://", "#"))]
    assert relative  # docs/CHANGELOG/LICENSE links exist
    for target in relative:
        path = target.split("#")[0]
        assert os.path.exists(os.path.join(ROOT, path)), target


def test_shipped_filenames_case_and_ascii_clean():
    # Case-insensitive filesystems (macOS/Windows checkouts) and
    # zip/tar tooling choke on collisions and non-ASCII names in
    # the shipped trees; local-only junks are out of scope.
    seen = {}
    for top in ("src", "docs", "skills", "tests", "examples"):
        for dirpath, dirnames, filenames in os.walk(
                os.path.join(ROOT, top)):
            dirnames[:] = [d for d in dirnames
                           if d not in ("__pycache__", "junks",
                                        "bundle-demo", "visual-smoke",
                                        "lemo-test", ".showproof",
                                        ".showproof-evidence")]
            for name in filenames:
                rel = os.path.relpath(os.path.join(dirpath, name),
                                      ROOT)
                assert rel.isascii(), rel
                key = rel.lower()
                assert key not in seen, (rel, seen[key])
                seen[key] = rel


if __name__ == "__main__":
    failures = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"PASS {name}")
            except Exception as exc:  # noqa: BLE001
                failures += 1
                print(f"FAIL {name}: {exc!r}")
    total = sum(1 for n in globals() if n.startswith("test_"))
    print(f"\n{total - failures}/{total} passed")
    raise SystemExit(1 if failures else 0)
