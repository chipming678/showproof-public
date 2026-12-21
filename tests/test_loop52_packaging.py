"""Loop cycle-52 tests: packaging/install adversarial round 3.

Proven by building the real artifacts once (wheel: 35 files, .py +
dist-info only, no schema/templates/skill data needed at runtime;
sdist: 250 files, no research/junks/history, rebuilds an identical
wheel; wheel reproducible under SOURCE_DATE_EPOCH; clean-venv
install passes doctor/init x6/check JSON+YAML/completions/MCP).
The bugs that round found were all in install.sh, so these tests
drive it with a stub python that records its arguments instead of
installing anything:

- a symlinked install.sh installed the symlink's directory
  (``ln -s checkout/install.sh ~/bin/`` -> pip error, wrong hint);
- a stale VIRTUAL_ENV (venv deleted after activation) dropped
  ``--user``, aiming pip at the system Python;
- every pip failure blamed PEP 668, including --from-pypi before
  publication and running outside a checkout.

Plus config invariants the artifact audit relied on: the runtime
needs no package data (schema/skill are repo files, never opened
by src/), the only third-party import is the optional yaml extra,
and src/ parses as Python 3.10 (requires-python floor).

Fast, no network, no build. Plain-assert test_* functions; run
with pytest or directly: python3 tests/test_loop52_packaging.py
"""
import ast
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile

ROOT = os.path.join(os.path.dirname(__file__), "..")
SH = shutil.which("sh")

# Stub python: records argv one-per-line to $STUB_LOG, exits
# $STUB_PIP_RC for `-m pip ...`, 0 otherwise (version check).
_STUB = """#!/bin/sh
printf '%s\\n' "$@" >> "$STUB_LOG"
printf -- '---\\n' >> "$STUB_LOG"
if [ "$1" = "-m" ]; then exit "${STUB_PIP_RC:-0}"; fi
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
    """Minimal fake checkout: real install.sh + pyproject marker."""
    dest = os.path.join(tmp, "check out")  # space: quoting guard
    os.makedirs(dest)
    shutil.copy(os.path.join(ROOT, "install.sh"),
                os.path.join(dest, "install.sh"))
    with open(os.path.join(dest, "pyproject.toml"), "w") as fh:
        fh.write('[project]\nname = "showproof"\n')
    return dest


def _stub_python(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        fh.write(_STUB)
    os.chmod(path, 0o755)
    return path


def _run(script, tmp, env_extra=None, args=()):
    log = os.path.join(tmp, "stub.log")
    env = dict(os.environ)
    env.pop("VIRTUAL_ENV", None)
    env.pop("CONDA_PREFIX", None)
    env["STUB_LOG"] = log
    env.update(env_extra or {})
    proc = subprocess.run([SH, script, *args], capture_output=True,
                          text=True, timeout=30, env=env, cwd=tmp)
    calls = []
    if os.path.exists(log):
        calls = [c.splitlines() for c in
                 open(log).read().split("---\n") if c.strip()]
    return proc, calls


def _pip_call(calls):
    pip = [c for c in calls if c[:2] == ["-m", "pip"]]
    assert len(pip) == 1, calls
    return pip[0]


# ------------------------------------------------------------- install.sh --

def test_install_sh_symlink_installs_the_checkout():
    if not SH:
        return
    with tempfile.TemporaryDirectory() as tmp:
        checkout = _checkout(tmp)
        venv = os.path.join(tmp, "venv")
        _stub_python(os.path.join(venv, "bin", "python"))
        link = os.path.join(tmp, "link-install.sh")
        os.symlink(os.path.join(checkout, "install.sh"), link)
        proc, calls = _run(link, tmp, {"VIRTUAL_ENV": venv})
        assert proc.returncode == 0, proc.stderr
        # Target is the real checkout (with its space), not tmp/.
        assert _pip_call(calls)[-1] == checkout, calls
        assert "--user" not in _pip_call(calls)


def test_install_sh_stale_virtual_env_keeps_user_flag():
    if not SH:
        return
    with tempfile.TemporaryDirectory() as tmp:
        checkout = _checkout(tmp)
        bindir = os.path.join(tmp, "bin")
        _stub_python(os.path.join(bindir, "python3"))
        stale = os.path.join(tmp, "deleted-venv")
        os.makedirs(stale)  # activated once, python since removed
        proc, calls = _run(
            os.path.join(checkout, "install.sh"), tmp,
            {"VIRTUAL_ENV": stale,
             "PATH": bindir + os.pathsep + os.environ["PATH"]})
        assert proc.returncode == 0, proc.stderr
        assert "ignoring it" in proc.stderr
        # --user survives: pip must not aim at the system Python.
        assert "--user" in _pip_call(calls), calls


def test_install_sh_conda_env_installs_into_env():
    if not SH:
        return
    with tempfile.TemporaryDirectory() as tmp:
        checkout = _checkout(tmp)
        conda = os.path.join(tmp, "conda-env")
        _stub_python(os.path.join(conda, "bin", "python"))
        proc, calls = _run(os.path.join(checkout, "install.sh"), tmp,
                           {"CONDA_PREFIX": conda})
        assert proc.returncode == 0, proc.stderr
        assert "--user" not in _pip_call(calls), calls
        assert _pip_call(calls)[-1] == checkout


def test_install_sh_outside_checkout_fails_clearly():
    if not SH:
        return
    with tempfile.TemporaryDirectory() as tmp:
        bindir = os.path.join(tmp, "bin")
        _stub_python(os.path.join(bindir, "python3"))
        lone = os.path.join(tmp, "install.sh")
        shutil.copy(os.path.join(ROOT, "install.sh"), lone)
        proc, calls = _run(
            lone, tmp,
            {"PATH": bindir + os.pathsep + os.environ["PATH"]})
        assert proc.returncode == 1
        assert "no pyproject.toml" in proc.stderr
        assert "PEP 668" not in proc.stderr  # wrong diagnosis
        assert not [c for c in calls if c[:2] == ["-m", "pip"]]


def test_install_sh_from_pypi_refuses_not_published():
    # Not on PyPI yet: --from-pypi must refuse before pip runs, so a
    # same-named package can never be installed by mistake.
    if not SH:
        return
    with tempfile.TemporaryDirectory() as tmp:
        checkout = _checkout(tmp)
        bindir = os.path.join(tmp, "bin")
        _stub_python(os.path.join(bindir, "python3"))
        proc, calls = _run(
            os.path.join(checkout, "install.sh"), tmp,
            {"PATH": bindir + os.pathsep + os.environ["PATH"]},
            args=("--from-pypi", "--yaml"))
        assert proc.returncode == 1
        assert not [c for c in calls if c[:2] == ["-m", "pip"]], calls
        assert "not yet on PyPI" in proc.stderr
        assert "no PyPI install was" in proc.stderr
        assert "Done." not in proc.stdout  # no half-install success


def test_install_sh_is_executable_and_parses():
    mode = os.stat(os.path.join(ROOT, "install.sh")).st_mode
    assert mode & stat.S_IXUSR
    if SH:
        proc = subprocess.run(
            [SH, "-n", os.path.join(ROOT, "install.sh")],
            capture_output=True, text=True, timeout=30)
        assert proc.returncode == 0, proc.stderr


# ------------------------------------------------------- artifact invariants --

def test_runtime_needs_no_package_data():
    # The wheel ships .py files plus py.typed (the only declared
    # package-data, loop88). That is sound only while nothing at
    # runtime opens the repo files that stay behind:
    # claim.schema.json, skills/, docs/. Templates and
    # completions are generated from code.
    pyproject = _read("pyproject.toml")
    assert 'showproof = ["py.typed"]' in pyproject
    pkg = os.path.join(ROOT, "src", "showproof")
    for dirpath, dirnames, filenames in os.walk(pkg):
        dirnames[:] = [d for d in dirnames if d != "__pycache__"]
        for name in filenames:
            if not name.endswith(".py"):
                continue
            source = open(os.path.join(dirpath, name),
                          encoding="utf-8").read()
            # Non-docstring strings only: cli.py's verify-dir
            # docstring names claim.schema.json as the schema
            # users copy next to claims -- a mention, not a
            # runtime open of a repo file that stays behind.
            tree = ast.parse(source)
            docstrings = set()
            for node in ast.walk(tree):
                if isinstance(node, (ast.Module, ast.ClassDef,
                                     ast.FunctionDef,
                                     ast.AsyncFunctionDef)):
                    doc = ast.get_docstring(node, clean=False)
                    if doc:
                        docstrings.add(doc)
            strings = [node.value for node in ast.walk(tree)
                       if isinstance(node, ast.Constant)
                       and isinstance(node.value, str)
                       and node.value not in docstrings]
            for repo_file in ("claim.schema.json", "SKILL.md",
                              "skill.yaml"):
                for value in strings:
                    assert repo_file not in value, (name, repo_file)
    # python -m showproof must exist alongside the console script.
    assert os.path.exists(os.path.join(pkg, "__main__.py"))


def test_only_third_party_import_is_the_yaml_extra():
    # dependencies = [] is honest only if src/ imports stdlib plus
    # the one optional extra. A new third-party import must land
    # in pyproject (core or an extra) in the same change.
    pyproject = _read("pyproject.toml")
    assert 'yaml = ["PyYAML>=6"]' in pyproject
    assert not re.search(r"(?m)^dependencies\s*=", pyproject)
    stdlib = sys.stdlib_module_names
    imported = set()
    pkg = os.path.join(ROOT, "src", "showproof")
    for dirpath, dirnames, filenames in os.walk(pkg):
        dirnames[:] = [d for d in dirnames if d != "__pycache__"]
        for name in filenames:
            if not name.endswith(".py"):
                continue
            tree = ast.parse(open(os.path.join(dirpath, name),
                                  encoding="utf-8").read())
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imported.update(a.name.split(".")[0]
                                    for a in node.names)
                elif isinstance(node, ast.ImportFrom) and node.level == 0 \
                        and node.module:
                    imported.add(node.module.split(".")[0])
    third_party = imported - stdlib - {"showproof"}
    # yaml: the [yaml] extra. slopgone: optional and preferred when
    # installed, vendored engine otherwise -- deliberately not a
    # declared dependency, every import guarded by a fallback.
    # compression: stdlib from 3.14 (compression.zstd for zstd
    # tars), ImportError-guarded with an honest refusal below
    # that -- absent from stdlib_module_names on older Pythons.
    assert third_party <= {"yaml", "slopgone", "compression"}, \
        third_party
    assert "yaml" in third_party
    assert "slopgone" not in pyproject


def test_src_parses_as_python310():
    # requires-python >=3.10: syntax from 3.11+ (except*, type
    # statements, ...) would install fine and crash on import for
    # exactly the oldest supported users.
    assert 'requires-python = ">=3.10"' in _read("pyproject.toml")
    pkg = os.path.join(ROOT, "src", "showproof")
    for dirpath, dirnames, filenames in os.walk(pkg):
        dirnames[:] = [d for d in dirnames if d != "__pycache__"]
        for name in filenames:
            if name.endswith(".py"):
                path = os.path.join(dirpath, name)
                ast.parse(open(path, encoding="utf-8").read(), path,
                          feature_version=(3, 10))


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
