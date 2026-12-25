"""Loop cycle-130 tests: packaging round 6.

Proven by building the real artifacts offline in scratch
(wheel 621,437 B / 36 files, byte-identical across two builds
and when rebuilt from the extracted sdist; sdist 3,288,028 B /
300 files, 301 after the fix below). RECORD hashes all verify,
entry_points/WHEEL (py3-none-any) match pyproject, METADATA
carries name/version/summary (168 chars)/markdown long
description/Requires-Python/Provides-Extra yaml, and
pip install --no-deps of the wheel succeeded with all four
console scripts present (running them hit the system
execution-risk block again; not worked around).

Defect found and fixed: the sdist shipped the test suite but
not .gitignore, so the shipped packaging tests
(test_loop14/test_loop88 gitignore checks) failed with
FileNotFoundError from an extracted sdist while passing in a
git checkout (34 passed, 2 failed). MANIFEST.in now includes
.gitignore and CI's sdist step greps for it; the same four
packaging suites then pass 36/36 from the extracted sdist.

Static assertions only: no network, no build, no imports of
the package (CI's package job builds/installs real artifacts).

Plain-assert test_* functions; run with pytest or directly:
    python3 tests/test_loop130_packaging.py
"""
import ast
import json
import os
import re
import sys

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


def _version():
    return re.search(r'^version = "([^"]+)"',
                     _read("pyproject.toml"), re.M).group(1)


def test_sdist_ships_gitignore_for_shipped_tests():
    man = _read("MANIFEST.in")
    include = [ln for ln in man.splitlines()
               if ln.startswith("include ") and "README.md" in ln]
    assert include and ".gitignore" in include[0].split(), include
    # The tests that read it are themselves shipped in the sdist.
    assert "recursive-include tests *.py" in man
    for rel in ("tests/test_loop14_packaging.py",
                "tests/test_loop88_packaging.py"):
        assert '_read(".gitignore")' in _read(rel), rel
    assert os.path.isfile(os.path.join(ROOT, ".gitignore"))
    ci = _read(".github/workflows/ci.yml")
    assert "grep -q '/.gitignore' sdist-list.txt" in ci


def test_wheel_is_modules_plus_py_typed_only():
    # Wheel parity (36 files = 29 modules + py.typed + 6
    # dist-info) rests on the package holding no other data
    # files: a stray .json/.txt under src/showproof would not
    # ship (package-data is py.typed only) and would break an
    # installed wheel while passing in the repo.
    pkg = os.path.join(ROOT, "src/showproof")
    others = []
    modules = 0
    for base, dirs, files in os.walk(pkg):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for name in files:
            if name.endswith(".py"):
                modules += 1
            elif name != "py.typed":
                others.append(os.path.join(base, name))
    assert others == [], others
    assert modules >= 29, modules
    assert 'showproof = ["py.typed"]' in _read("pyproject.toml")
    # Nothing at runtime reaches for package data files.
    for base, _dirs, files in os.walk(pkg):
        for name in files:
            if name.endswith(".py"):
                src = open(os.path.join(base, name),
                           encoding="utf-8").read()
                assert "importlib.resources" not in src, name
                assert "pkg_resources" not in src, name


def test_pure_wheel_tag_is_honest_stdlib_only():
    # py3-none-any is honest only while every import is stdlib
    # (plus the optional yaml extra) and no extension ships.
    pkg = os.path.join(ROOT, "src/showproof")
    roots = set()
    for base, dirs, files in os.walk(pkg):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for name in files:
            assert not name.endswith((".so", ".pyd", ".dll", ".dylib")), name
            if not name.endswith(".py"):
                continue
            tree = ast.parse(open(os.path.join(base, name),
                                  encoding="utf-8").read())
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    roots.update(a.name.split(".")[0]
                                 for a in node.names)
                elif isinstance(node, ast.ImportFrom) and node.level == 0 \
                        and node.module:
                    roots.add(node.module.split(".")[0])
    # slopgone is the optional external scoring engine, probed
    # via find_spec in checks.py with the vendored _videofix as
    # fallback -- never a hard dependency either.
    # compression is 3.14+ stdlib (zstd tars), guarded by an
    # ImportError refusal on older Pythons, so the pure tag
    # stays honest across the whole >=3.10 range.
    allowed = set(sys.stdlib_module_names) | {"yaml", "showproof",
                                              "slopgone",
                                              "compression"}
    assert roots <= allowed, sorted(roots - allowed)
    # yaml stays an extra, never a hard dependency.
    py = _read("pyproject.toml")
    assert 'yaml = ["PyYAML>=6"]' in py
    assert "dependencies" not in py.split("[project.optional-dependencies]")[0] \
        .split("[project]")[1]


def test_metadata_fields_complete_and_owner_free():
    py = _read("pyproject.toml")
    assert 'name = "showproof"' in py
    summary = re.search(r'^description = "([^"]+)"', py, re.M).group(1)
    assert 0 < len(summary) <= 512, len(summary)
    # readme = README.md is what makes the long description
    # text/markdown in METADATA; a rename breaks PyPI rendering.
    assert 'readme = "README.md"' in py
    assert os.path.isfile(os.path.join(ROOT, "README.md"))
    assert 'requires-python = ">=3.10"' in py
    for minor in ("3.10", "3.11", "3.12", "3.13", "3.14"):
        assert f'"Programming Language :: Python :: {minor}"' in py
    # No project URLs / author placeholders until launch: an
    # OWNER URL in metadata would ship to PyPI verbatim.
    assert "OWNER" not in py
    assert "[project.urls]" not in py
    assert 'license = "MIT"' in py
    assert _read("LICENSE").startswith("MIT License")


def test_version_single_source_across_surfaces():
    version = _version()
    assert f'__version__ = "{version}"' in _read(
        "src/showproof/__init__.py")
    # mcp.py standalone fallback carries its own copy.
    assert f'__version__ = "{version}"' in _read("src/showproof/mcp.py")
    plugin = json.loads(_read(".claude-plugin/plugin.json"))
    assert plugin["version"] == version, plugin
    assert re.search(r"rev: [0-9a-f]{40}\b", _read("docs/integrations.md"))  # SHA pin, no release tag yet
    changelog = _read("CHANGELOG.md")
    assert changelog.index("## [Unreleased]") < changelog.index(
        f"## [{version}]")
    # CLI --version derives from the package, not a literal.
    cli = _read("src/showproof/cli.py")
    assert "from . import __version__" in cli
    assert f'"{version}"' not in cli


def test_sdist_intent_docs_skills_schema_tests():
    man = _read("MANIFEST.in")
    for line in ("include claim.schema.json",
                 "recursive-include docs *.md",
                 "recursive-include skills *",
                 "recursive-include tests *.py",
                 "recursive-include .claude-plugin *.json",
                 "prune examples/junks",
                 "global-exclude .env .env.*"):
        assert line in man, line
    assert "research" not in man
    # Newer docs ride the recursive-include, no per-file list.
    for rel in ("docs/chain.md", "docs/scaffold.md",
                "skills/showproof/SKILL.md",
                "skills/showproof/skill.yaml"):
        assert os.path.isfile(os.path.join(ROOT, rel)), rel
    # The schema is a repo-root editor file by design, not
    # package data: docs say so (raw GitHub URL once published).
    assert "raw GitHub URL once published" in _read(
        "docs/claim-format.md")
    schema = json.loads(_read("claim.schema.json"))
    assert schema.get("$schema"), schema.keys()


def test_entry_point_modules_and_main_exist():
    assert os.path.isfile(os.path.join(
        ROOT, "src/showproof/__main__.py"))
    assert "from .cli import main" in _read("src/showproof/__main__.py")
    for rel, func in (("src/showproof/cli.py", "main"),
                      ("src/showproof/mcp.py", "main"),
                      ("src/showproof/precommit.py", "main"),
                      ("src/showproof/precommit.py", "main_lint")):
        assert re.search(rf"^def {func}\(", _read(rel), re.M), rel


if __name__ == "__main__":
    for _name, _fn in sorted(globals().items()):
        if _name.startswith("test_"):
            _fn()
            print("ok", _name)
