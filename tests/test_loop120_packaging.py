"""Loop cycle-120 tests: packaging round 5.

Proven by building the real artifacts offline in scratch
(wheel 588,083 B / 36 files: 29 modules incl. chain/scaffold/
toolpath + _videofix, py.typed, 4 entry points; sdist
3,209,654 B / 291 files, no research/junks/.env/.tmp/history
leaks) and by rebuilding a wheel from the extracted sdist:
identical file list and contents. The archive check type ships
inside checks.py (no separate module to lose). install.sh
--help exits 0, unknown flag exits 2. Install smoke was
stopped by a system execution-risk notice after pip --target
into scratch; installed scripts were not run.

Static assertions only: no network, no build, no imports of
the package (CI's package job builds/installs real artifacts).

Plain-assert test_* functions; run with pytest or directly:
    python3 tests/test_loop120_packaging.py
"""
import os
import re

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


def test_entry_points_complete_and_targets_exist():
    py = _read("pyproject.toml")
    scripts = {name: (mod, func) for name, mod, func in re.findall(
        r'^(showproof[\w-]*) = "(showproof\.[\w.]+):(\w+)"', py, re.M)}
    assert scripts == {
        "showproof": ("showproof.cli", "main"),
        "showproof-precommit": ("showproof.precommit", "main"),
        "showproof-precommit-lint": ("showproof.precommit", "main_lint"),
        "showproof-mcp": ("showproof.mcp", "main"),
    }, scripts
    for module, func in scripts.values():
        rel = "src/" + module.replace(".", "/") + ".py"
        assert re.search(rf"^def {func}\(", _read(rel), re.M), rel
    # Consumers name the same commands.
    assert 'command":"showproof-mcp"' in _read(".mcp.json").replace(" ", "")
    hooks = _read(".pre-commit-hooks.yaml")
    assert "entry: showproof-precommit\n" in hooks
    assert "entry: showproof-precommit-lint" in hooks


def test_py_typed_ships_as_package_data():
    assert os.path.isfile(os.path.join(ROOT, "src/showproof/py.typed"))
    py = _read("pyproject.toml")
    assert '[tool.setuptools.package-data]\nshowproof = ["py.typed"]' in py
    assert '"Typing :: Typed"' in py


def test_every_src_module_is_findable_package_code():
    # Wheel parity (29/29 modules) rests on packages.find over src;
    # a module outside src/showproof would silently not ship.
    py = _read("pyproject.toml")
    assert '[tool.setuptools.packages.find]\nwhere = ["src"]' in py
    pkg = os.path.join(ROOT, "src/showproof")
    modules = [f for f in os.listdir(pkg) if f.endswith(".py")]
    assert len(modules) >= 23, modules
    for name in ("chain.py", "scaffold.py", "toolpath.py", "mcp.py",
                 "precommit.py", "checks.py"):
        assert name in modules
    assert os.path.isfile(os.path.join(pkg, "_videofix/__init__.py"))
    # archive is a check type registered in checks.py; its
    # runner lives in checks_archive.py (split module).
    assert '"archive"' in _read("src/showproof/checks.py")


def test_manifest_excludes_secrets_research_junks():
    man = _read("MANIFEST.in")
    assert "research" not in man
    for line in ("prune examples/junks",
                 "global-exclude .env .env.*",
                 "global-exclude .tmp*",
                 "global-exclude *.pyc",
                 "prune examples/demo/.showproof",
                 "exclude examples/demo/demo.mp4"):
        assert line in man, line
    for line in ("include README.md LICENSE",
                 "include claim.schema.json",
                 "recursive-include tests *.py",
                 "recursive-include docs *.md"):
        assert line in man, line


def test_version_in_sync_and_owner_placeholder_untouched():
    py = _read("pyproject.toml")
    version = re.search(r'^version = "([^"]+)"', py, re.M).group(1)
    init = _read("src/showproof/__init__.py")
    assert f'__version__ = "{version}"' in init
    # OWNER is a launch-day placeholder: README only, never metadata.
    assert "OWNER" not in py
    assert "github.com/chipming678/showproof-public" in _read("README.md")
    assert 'name = "showproof"' in py
    assert 'requires-python = ">=3.10"' in py
    assert 'yaml = ["PyYAML>=6"]' in py


def test_install_sh_flags_and_guards():
    sh = _read("install.sh")
    assert os.access(os.path.join(ROOT, "install.sh"), os.X_OK)
    for flag in ("--yaml", "--from-pypi", "-h|--help"):
        assert flag in sh, flag
    assert "unknown option" in sh and "exit 2" in sh
    assert "set -eu" in sh
    assert "not yet on PyPI" in sh  # --from-pypi honesty pre-launch


if __name__ == "__main__":
    for _name, _fn in sorted(globals().items()):
        if _name.startswith("test_"):
            _fn()
            print("ok", _name)
