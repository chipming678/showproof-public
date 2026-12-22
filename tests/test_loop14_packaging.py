"""Loop cycle-14 tests: CI + packaging, adversarial round 2.

What a fresh user / CI actually hits: install.sh inside the venv the
README tells you to create (pip refuses --user there, so the old
script always failed in exactly that setup), the sdist contents
(local verdict history from the demo shipped via the examples
*.jsonl pattern), the wheel contents (every runtime module must be
inside a real package or packages.find silently drops it), CI
guarding the packaging it ships (the test job installs editable, so
a broken wheel/sdist used to surface only on release day), and the
composite action keeping user inputs out of shell interpolation.

Static assertions only: no network, no build. The real build +
clean-venv install runs in CI's `package` job.

Plain-assert test_* functions; run with pytest or directly:
    python3 tests/test_loop14_packaging.py
"""
import json
import os
import re
import shutil
import subprocess

ROOT = os.path.join(os.path.dirname(__file__), "..")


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


# ------------------------------------------------------------- install.sh --

def test_install_sh_works_inside_a_venv():
    script = _read("install.sh")
    # pip refuses --user inside a venv; the script must detect the
    # venv and drop the flag instead of always passing it.
    assert "VIRTUAL_ENV" in script
    assert "pip install --user" not in script
    assert "PEP 668" in script  # failure hint for system Python
    sh = shutil.which("sh")
    if sh:
        proc = subprocess.run(
            [sh, "-n", os.path.join(ROOT, "install.sh")],
            capture_output=True, text=True, timeout=30)
        assert proc.returncode == 0, proc.stderr


# --------------------------------------------------------------- MANIFEST --

def test_manifest_sdist_contents():
    manifest = _read("MANIFEST.in")
    # Local run output must never ship: demo verdict history rode in
    # on the examples *.jsonl pattern, junks/bundles are local media.
    for pruned in ("examples/demo/.showproof",
                   "examples/junks",
                   "examples/bundle-demo",
                   "examples/visual-smoke",
                   "examples/lemo-test"):
        assert "prune " + pruned in manifest, pruned
    # Tests ship explicitly, not via setuptools' test*.py default
    # (which would silently drop a future conftest/helper).
    assert "recursive-include tests *.py" in manifest
    # A YAML example claim must not silently vanish from the sdist.
    examples = re.search(r"^recursive-include examples (.+)$",
                         manifest, re.M)
    assert examples and "*.yaml" in examples.group(1)
    assert "*.yml" in examples.group(1)
    # Research notes are repo-internal, never distribution content.
    assert "research" not in manifest
    for shipped in ("claim.schema.json", "action.yml",
                    ".pre-commit-hooks.yaml", "LICENSE"):
        assert shipped in manifest, shipped


def test_gitignore_covers_local_run_output():
    ignore = _read(".gitignore")
    # Root-anchored .showproof/history.jsonl let the demo's history
    # get tracked and dirtied by every run.
    assert "**/.showproof/history.jsonl" in ignore
    for pattern in (".venv/", ".env", "showproof-evidence/",
                    ".showproof-evidence/", "dist/", "*.egg-info/"):
        assert pattern in ignore, pattern


# ------------------------------------------------------------------ wheel --

def test_wheel_ships_every_runtime_module():
    # packages.find only ships .py files inside packages; a module
    # added outside one (or a data file the runtime needs) would be
    # silently missing from the wheel while the editable install
    # keeps working. Fail here instead.
    pkg = os.path.join(ROOT, "src", "showproof")
    for dirpath, dirnames, filenames in os.walk(pkg):
        dirnames[:] = [d for d in dirnames if d != "__pycache__"]
        assert "__init__.py" in filenames, dirpath
        for name in filenames:
            # py.typed is the one declared package-data file
            # (PEP 561, loop88); anything else non-Python would
            # silently not ship in the wheel.
            assert name.endswith(".py") or name == "py.typed", (
                os.path.join(dirpath, name)
                + ": non-Python file in the package needs "
                  "package-data in pyproject.toml or it will not "
                  "ship in the wheel")


def test_entry_points_exist_and_resolve():
    pyproject = _read("pyproject.toml")
    scripts = re.findall(r'^([\w-]+) = "showproof\.(\w+):(\w+)"$',
                         pyproject, re.M)
    assert {name for name, _, _ in scripts} == {
        "showproof", "showproof-mcp", "showproof-precommit",
        "showproof-precommit-lint"}
    for _name, module, func in scripts:
        source = _read(os.path.join("src", "showproof", module + ".py"))
        assert re.search(r"^def %s\(" % func, source, re.M), module
    # The pre-commit manifest entries are those same scripts.
    hooks = _read(".pre-commit-hooks.yaml")
    for entry in re.findall(r"^  entry: (\S+)", hooks, re.M):
        assert entry in {name for name, _, _ in scripts}, entry


def test_license_consistent_everywhere():
    assert _read("LICENSE").startswith("MIT License")
    pyproject = _read("pyproject.toml")
    assert 'license = "MIT"' in pyproject
    assert "License ::" not in pyproject  # PEP 639: no license classifier


# --------------------------------------------------------------------- CI --

def test_ci_matrix_matches_pyproject_classifiers():
    ci = _read(os.path.join(".github", "workflows", "ci.yml"))
    # Lean CI: push/PR = ubuntu x [3.10 floor, 3.13]; manual
    # workflow_dispatch = full 3 OS x 3.10-3.14. Both branches in
    # one fromJSON ternary, dispatch first -- pin both exactly.
    assert "github.event_name == 'workflow_dispatch'" in ci
    branches = [json.loads(m) for m in re.findall(
        r"'(\{\"os\":[^']+\})'", ci)]
    assert len(branches) == 2, branches
    full, lean = branches
    assert ci.index('"3.14"') < ci.index("||")
    classifiers = re.findall(
        r"Programming Language :: Python :: (\d+\.\d+)",
        _read("pyproject.toml"))
    # Claim exactly the versions the full matrix runs.
    assert full["python"] == classifiers, (full, classifiers)
    assert full["os"] == ["ubuntu-latest", "macos-latest",
                          "windows-latest"]
    # Lean shards 4 ways per Python, 30-min cap; manual full
    # matrix unsharded at 90 (2026-12-22 shard change).
    assert lean == {"os": ["ubuntu-latest"],
                    "python": ["3.10", "3.13"],
                    "shard": [0, 1, 2, 3], "shards": [4],
                    "timeout": [30]}
    assert full["shard"] == [0] and full["shards"] == [1]
    assert full["timeout"] == [90]
    assert set(lean["python"]) <= set(full["python"])


def test_ci_guards_packaging_and_examples():
    ci = _read(os.path.join(".github", "workflows", "ci.yml"))
    # Fresh-checkout examples promise (CONTRIBUTING.md) is guarded.
    assert "showproof verify-dir examples" in ci
    # Packaging job: build both artifacts, check metadata, inspect
    # the sdist for leaked junk, install the wheel clean and run it.
    assert "python -m build" in ci
    assert "twine check" in ci
    assert "history\\.jsonl" in ci  # sdist leak grep
    assert "examples/junks/" in ci
    assert "pip install dist/*.whl" in ci
    assert "showproof-mcp" in ci and "showproof-precommit" in ci
    # Least privilege: CI never needs to write to the repo.
    assert "permissions:\n  contents: read" in ci
    assert "contents: write" not in ci
    assert "id-token" not in ci


def test_release_smokes_wheel_before_publishing():
    release = _read(os.path.join(".github", "workflows",
                                  "release.yml"))
    # The installed-wheel smoke runs in the build job, before the
    # artifact upload that feeds the PyPI publish job.
    smoke = release.index("pip install dist/*.whl")
    upload = release.index("actions/upload-artifact")
    publish = release.index("publish-pypi:")
    assert smoke < upload < publish
    assert "twine check" in release
    # Tag/version guard still there; write access only where needed.
    assert 'test "$TAG" = "$VER"' in release
    assert release.count("contents: write") == 1  # github-release


# ------------------------------------------------------------------ action --

def test_action_inputs_never_interpolated_into_shell():
    action = _read("action.yml")
    # User inputs reach the verify step through env:, never spliced
    # into a run: script (shell injection via claim/bundle paths).
    for line in action.splitlines():
        if "${{ inputs." in line:
            assert not re.match(r"\s*(run:|.*\brun:)", line), line
            assert "echo" not in line and "showproof " not in line, line
    for env_name in ("CLAIM:", "CLAIMS_DIR:", "BUNDLE_DIR:", "MAX_AGE:"):
        assert env_name in action, env_name
    # Verdict plumbing: outputs declared, bundle upload always runs,
    # final step re-raises FAIL as the job result.
    assert "steps.check.outputs.verdict" in action
    assert "if: always() && inputs.upload-bundle == 'true'" in action
    assert "if: always() && steps.check.outputs.verdict == 'FAIL'" \
        in action


def test_readme_install_instructions_match_reality():
    readme = _read("README.md")
    # Pre-release: source install is the documented path, and the
    # README must not present `pip install showproof` as working.
    assert "pip install ." in readme
    assert "not yet on PyPI" in readme
    for line in readme.splitlines():
        stripped = line.strip()
        assert stripped not in ("pip install showproof",
                                "pipx install showproof"), line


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
