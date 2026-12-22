"""Loop cycle-264 tests: packaging round 11 (static audit).

No build: the execution-risk block on downloaded setuptools
still bars a real wheel/sdist build and was not worked around.
Inventories are predicted by simulating MANIFEST.in +
setuptools' standard files (same simulator as rounds 9-10).
Predicted at audit time: sdist 427 files incl. this one,
~10.6 MB unpacked (309 tests incl. conftest.py and the loop259 badge
tests, 59 examples, 31 src, 6 docs, 3 .github, 2 skills,
2 .claude-plugin, rest root/dotfiles), longest path
examples/self-proof/evidence/README-1716c25c.md (47 chars);
wheel payload 31 files (30 modules incl. badge.py +
py.typed) + dist-info (METADATA/WHEEL/RECORD/entry_points/
top_level/licenses/LICENSE). The sdist also carries generated
PKG-INFO + src/showproof.egg-info/*, which are build output,
not source, so the simulator does not list them.

Defects fixed: nested worker-scratch/cache dirs rode the
recursive-include patterns into the sdist -- global-exclude
without a slash matches basenames only, so tests/tmp-*/x.py,
docs/.tmp*/y.md and __pycache__/x.py shipped while the root
tmp-*/ dirs (never included) hid the class. Per-depth
global-exclude guards added, same shape as the
.showproof-evidence guards. Also examples *.svg: a committed
badge.svg example was silently unshipped (the generated
examples/*/.showproof/badge.svg stays excluded).

Known, pinned not fixed: /home/user paths only inside the
stale self-proof bundle (receipt.json/index.html, regen owed
at quiesce) and the test that pins that staleness; OWNER 13,
version 0.3.0, PEP 639 license form untouched.

Plain-assert test_* functions; run with pytest or directly:
    python3 tests/test_loop264_packaging.py
"""
import ast
import fnmatch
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


def _manifest():
    inc, rec, prune, excl, gexcl = [], [], [], [], []
    for ln in _read("MANIFEST.in").splitlines():
        ln = ln.strip()
        if not ln or ln.startswith("#"):
            continue
        parts = ln.split()
        if parts[0] == "include":
            inc += parts[1:]
        elif parts[0] == "recursive-include":
            rec.append((parts[1], parts[2:]))
        elif parts[0] == "prune":
            prune.append(parts[1])
        elif parts[0] == "exclude":
            excl += parts[1:]
        elif parts[0] == "global-exclude":
            gexcl += parts[1:]
    return inc, rec, prune, excl, gexcl


def _dropped(f, prune, excl, gexcl):
    if any(f == p or f.startswith(p + "/") for p in prune):
        return True
    if f in excl:
        return True
    for pat in gexcl:
        if "/" in pat:
            if fnmatch.fnmatch(f, pat):
                return True
        elif fnmatch.fnmatch(os.path.basename(f), pat):
            return True
    return False


def _predicted_sdist():
    inc, rec, prune, excl, gexcl = _manifest()
    files = {f for f in inc
             if os.path.isfile(os.path.join(ROOT, f))}
    for root, pats in rec:
        for base, dirs, names in os.walk(os.path.join(ROOT, root)):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            for name in names:
                if any(fnmatch.fnmatch(name, p) for p in pats):
                    files.add(os.path.relpath(
                        os.path.join(base, name), ROOT)
                        .replace(os.sep, "/"))
    for base, dirs, names in os.walk(os.path.join(ROOT, "src")):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for name in names:
            if name.endswith(".py"):
                files.add(os.path.relpath(
                    os.path.join(base, name), ROOT)
                    .replace(os.sep, "/"))
    files |= {"pyproject.toml", "MANIFEST.in",
              "src/showproof/py.typed"}
    return sorted(f for f in files
                  if not _dropped(f, prune, excl, gexcl))


def test_predicted_sdist_inventory_new_files_no_leaks():
    files = _predicted_sdist()
    assert len(files) >= 426, len(files)
    total = sum(os.path.getsize(os.path.join(ROOT, f))
                for f in files)
    assert total < 16_000_000, total  # r3 modules+evals
    # New since round 10 ships: conftest, badge feature tests.
    for want in ("tests/conftest.py",
                 "tests/test_loop259_feature.py",
                 "src/showproof/badge.py",
                 "claim.schema.json",
                 "skills/showproof/SKILL.md",
                 "skills/showproof/skill.yaml",
                 ".github/dependabot.yml", ".gitattributes"):
        assert want in files, want
    for name in os.listdir(os.path.join(ROOT, "tests")):
        if name.endswith(".py"):
            assert "tests/" + name in files, name
    for f in files:
        assert not f.startswith(("research/", "build/", "dist/",
                                 "tmp-", ".showproof/")), f
        assert "/tmp-" not in f and "/.tmp" not in f, f
        assert "__pycache__" not in f, f
        assert "/junks/" not in f and "/visual-smoke/" not in f
        assert ".showproof" not in f, f
        assert os.path.basename(f) not in (
            ".env", ".DS_Store", "Thumbs.db"), f
        assert not f.endswith((".pyc", ".bak", ".orig", ".swp",
                               "~", ".gif", ".whl", ".tar.gz")), f
        assert " " not in f and f.isascii(), f
        assert not os.path.islink(os.path.join(ROOT, f)), f


def test_nested_scratch_and_badge_svg_guards():
    _, rec, prune, excl, gexcl = _manifest()
    manifest = _read("MANIFEST.in")
    for guard in ("global-exclude */tmp-*/*",
                  "global-exclude */.tmp*/*",
                  "global-exclude */__pycache__/*"):
        assert guard in manifest, guard
    examples_pats = dict(rec)["examples"]
    assert "*.svg" in examples_pats
    # Planted paths the old MANIFEST shipped are now dropped;
    # a committed example badge still ships.
    for planted in ("tests/tmp-pack11/x.py",
                    "tests/tmp-x/deep/y.py",
                    "docs/.tmp-x/y.md",
                    "examples/tmp-x/frame.png",
                    "tests/__pycache__/x.py",
                    "examples/demo/.showproof/badge.svg"):
        assert _dropped(planted, prune, excl, gexcl), planted
    assert not _dropped("examples/demo/badge.svg",
                        prune, excl, gexcl)
    assert not _dropped("tests/conftest.py", prune, excl, gexcl)


def test_wheel_payload_package_data_boundaries():
    pkg = os.path.join(ROOT, "src/showproof")
    payload = []
    for base, dirs, names in os.walk(pkg):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for name in names:
            payload.append(os.path.relpath(
                os.path.join(base, name), pkg)
                .replace(os.sep, "/"))
    assert len(payload) >= 31, payload
    # Only package data is py.typed: templates are code
    # (templates.py), the schema and skill ship in the sdist
    # only -- nothing at runtime loads them from the package.
    assert [f for f in payload
            if not f.endswith(".py")] == ["py.typed"]
    for mod in ("badge.py", "templates.py", "__main__.py",
                "_videofix/__init__.py"):
        assert mod in payload, mod
    py = _read("pyproject.toml")
    assert 'showproof = ["py.typed"]' in py
    assert "include-package-data = true" not in py
    assert 'where = ["src"]' in py
    assert not os.path.exists(os.path.join(ROOT, "setup.py"))
    assert not os.path.exists(os.path.join(ROOT, "setup.cfg"))
    sdist = _predicted_sdist()
    assert "claim.schema.json" in sdist
    assert "skills/showproof/SKILL.md" in sdist


def test_metadata_entry_points_license_readme():
    py = _read("pyproject.toml")
    assert 'name = "showproof"' in py
    assert 'version = "0.3.0"' in py
    assert 'readme = "README.md"' in py
    # Pre-PEP-639 form pinned; switching is an owner call.
    assert 'license = "MIT"' in py
    assert 'license-files = ["LICENSE"]' in py
    assert "License ::" not in py  # PEP 639
    assert _read("LICENSE").startswith("MIT License")
    assert "OWNER" not in py and "[project.urls]" not in py
    scripts = dict(re.findall(
        r'^([\w-]+) = "([\w.]+:[\w]+)"',
        py.split("[project.scripts]")[1].split("\n[")[0], re.M))
    assert scripts == {
        "showproof": "showproof.cli:main",
        "showproof-precommit": "showproof.precommit:main",
        "showproof-precommit-lint":
            "showproof.precommit:main_lint",
        "showproof-mcp": "showproof.mcp:main"}
    for target in scripts.values():
        mod, fn = target.split(":")
        tree = ast.parse(_read(
            "src/" + mod.replace(".", "/") + ".py"))
        assert fn in [n.name for n in tree.body
                      if isinstance(n, ast.FunctionDef)], target
    owner_files = ("README.md", "CONTRIBUTING.md",
                   "docs/integrations.md",
                   ".pre-commit-hooks.yaml", "claim.schema.json")
    # 5 left Dec 22 (integrations fixed), 1 after export.
    assert sum(_read(f).count("OWNER")
               for f in owner_files) in (1, 5)


def test_python_floor_and_optional_deps_honesty():
    py = _read("pyproject.toml")
    assert 'requires-python = ">=3.10"' in py
    assert 'requires = ["setuptools>=77"]' in py
    classifiers = sorted(re.findall(
        r"Programming Language :: Python :: (3\.\d+)", py))
    assert classifiers == ["3.10", "3.11", "3.12", "3.13",
                           "3.14"], classifiers
    ci = _read(".github/workflows/ci.yml")
    # Lean CI: push/PR = ubuntu x [3.10 floor, 3.13]; manual
    # workflow_dispatch = full 3 OS x 3.10-3.14 (15 combos).
    # Pin both fromJSON branches exactly, dispatch first.
    assert "github.event_name == 'workflow_dispatch'" in ci
    # Sharded lean matrix / unsharded manual matrix, with the
    # per-shape timeouts (2026-12-22).
    assert ('\'{"os":["ubuntu-latest","macos-latest",'
            '"windows-latest"],"python":["3.10","3.11",'
            '"3.12","3.13","3.14"],"shard":[0],"shards":[1],'
            '"timeout":[90]}\'') in ci
    assert ('\'{"os":["ubuntu-latest"],'
            '"python":["3.10","3.13"],"shard":[0,1,2,3],'
            '"shards":[4],"timeout":[30]}\'') in ci
    assert ci.index('"3.14"') < ci.index("||")
    # Every shipped module parses under the 3.10 grammar; the
    # one post-floor stdlib import (3.14 compression.zstd) is
    # ImportError-guarded, and yaml is the only optional dep,
    # imported only by the MCP fallback path.
    pkg = os.path.join(ROOT, "src/showproof")
    yaml_sites = []
    for base, dirs, names in os.walk(pkg):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for name in names:
            if not name.endswith(".py"):
                continue
            rel = os.path.relpath(
                os.path.join(base, name), ROOT)
            ast.parse(_read(rel), rel, feature_version=(3, 10))
            if re.search(r"^\s+(import yaml|from yaml)",
                         _read(rel), re.M):
                yaml_sites.append(rel)
    assert yaml_sites == ["src/showproof/mcp.py"], yaml_sites
    # zstd import lives in the archive runner module.
    checks = _read("src/showproof/checks_archive.py")
    zstd = checks.index("from compression import zstd")
    assert "except ImportError" in checks[zstd:zstd + 200]
    project = py.split("[project]")[1].split(
        "[project.optional-dependencies]")[0]
    assert "dependencies" not in project
    assert 'yaml = ["PyYAML>=6"]' in py


def test_no_home_paths_in_fresh_self_proof():
    # Test modules may name it only as the fresh-bundle pin.
    allowed = set()
    for f in _predicted_sdist():
        if os.path.splitext(f)[1] in (".png", ".jpg", ".mp4"):
            continue
        if "/home/user" in _read(f):
            assert f in allowed or f.startswith("tests/"), f
    # Fresh bundle: no stale label.
    assert "Known stale" not in _read("examples/self-proof/README.md")


def test_git_hygiene_files():
    ignore = {ln.strip()
              for ln in _read(".gitignore").splitlines()}
    for want in ("tmp-*/", ".tmp*", "/-*.json", "dist/",
                 "build/", "*.egg-info/", ".env", ".env.*",
                 "examples/junks/*"):
        assert want in ignore, want
    attrs = _read(".gitattributes")
    assert "* text=auto eol=lf" in attrs
    for ext in ("png", "jpg", "jpeg", "gif", "mp4", "wav",
                "mp3", "zip", "whl", "gz"):
        assert "*.%s binary" % ext in attrs, ext
    # Badge SVG is text: LF-pinned, never binary-converted.
    assert "*.svg binary" not in attrs


if __name__ == "__main__":
    for _name, _fn in sorted(globals().items()):
        if _name.startswith("test_"):
            _fn()
            print("ok", _name)
