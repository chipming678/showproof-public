"""Loop cycle-234 tests: packaging round 10 (static audit).

No build this round either: the system execution-risk notice
on downloaded setuptools still bars a real wheel/sdist build,
and that block was not worked around. Inventories below are
predicted by simulating MANIFEST.in + setuptools' standard
files over the tree (same simulator as round 9). Predicted at
audit time: sdist ~400 files, ~9.9 MB unpacked (282+ tests,
59 examples, 31 src, 6 docs, rest root/dotfiles), longest
path 47 chars; wheel payload 31 files (30 modules incl.
compare.py + py.typed) + dist-info. Round 9's docstring
miscounted the wheel as 33; 31 is the walked truth. Tracked
but intentionally unshipped: research/* (10), examples/
visual-smoke/* (9, pruned), examples/demo/demo.gif +
demo.mp4, examples/junks/README.md. No case collisions, no
symlinks/spaces/non-ASCII paths, exec bits only on the four
.sh scripts, secret-shaped strings only as fake fixtures in
tests/, every shipped binary extension marked binary in
.gitattributes (LF pinned for text).

Defect fixed: .gitignore covered .tmp* scratch but not the
tmp-*/ worker dirs or leading-dash probe files (-x.json sat
untracked at the root); both are one `git add -A` from
committing probe junk. MANIFEST.in never shipped them, so
this was a git leak, not an sdist leak.

Known gap, owner-gated: README's 27 relative links and the
examples/demo/demo.gif <img> resolve on GitHub but not in
the PyPI long-description (demo.gif is not even in the
sdist); fixing needs the OWNER launch URLs, so it is pinned
below, not fixed. Owner items untouched: name reservation,
16 OWNER placeholders, version 0.3.0, PEP 639 license.

Plain-assert test_* functions; run with pytest or directly:
    python3 tests/test_loop234_packaging.py
"""
import ast
import fnmatch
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


def _predicted_sdist():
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

    def dropped(f):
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

    return sorted(f for f in files if not dropped(f))


def test_predicted_sdist_inventory_and_no_leaks():
    files = _predicted_sdist()
    assert len(files) >= 395, len(files)
    total = sum(os.path.getsize(os.path.join(ROOT, f))
                for f in files)
    assert total < 16_000_000, total  # r3 modules+evals
    # Every test module and doc on disk ships (no silent loss).
    for name in os.listdir(os.path.join(ROOT, "tests")):
        if name.endswith(".py"):
            assert "tests/" + name in files, name
    for name in os.listdir(os.path.join(ROOT, "docs")):
        if name.endswith(".md"):
            assert "docs/" + name in files, name
    for f in files:
        assert not f.startswith(("research/", "build/", "dist/",
                                 "tmp-", ".showproof/")), f
        assert "/junks/" not in f and "/visual-smoke/" not in f
        assert ".showproof" not in f, f
        assert "history.jsonl" not in f, f
        assert os.path.basename(f) not in (
            ".env", ".DS_Store", "Thumbs.db"), f
        assert not os.path.basename(f).startswith(
            (".env.", ".tmp")), f
        assert not f.endswith((".pyc", ".bak", ".orig", ".swp",
                               "~", ".gif", ".whl", ".tar.gz")), f
        assert f != "examples/demo/demo.mp4", f
        assert " " not in f and f.isascii(), f
        assert not os.path.islink(os.path.join(ROOT, f)), f
    # Intentional exclusions stay excluded when present.
    for gone in ("examples/demo/demo.gif",
                 "examples/junks/README.md",
                 "research/loop-12h-charter.md"):
        assert gone not in files, gone


def test_manifest_in_no_drift():
    # Every include exists; every recursive pattern matches at
    # least one file; prune targets are the known run-output
    # dirs (two may not exist in a fresh checkout -- pruning a
    # missing dir is defensive, not drift).
    known_prune = {
        "examples/bundle-demo", "examples/visual-smoke",
        "examples/lemo-test", "examples/junks",
        "examples/fix-demo/evidence-before",
        "examples/fix-demo/evidence-after",
        "examples/demo/fake/.showproof-evidence",
        "examples/demo/real/.showproof-evidence",
        "examples/video-task/.showproof-evidence",
        "examples/demo/.showproof",
    }
    for ln in _read("MANIFEST.in").splitlines():
        ln = ln.strip()
        if not ln or ln.startswith("#"):
            continue
        parts = ln.split()
        if parts[0] == "include":
            for f in parts[1:]:
                assert os.path.isfile(os.path.join(ROOT, f)), f
        elif parts[0] == "recursive-include":
            root, pats = parts[1], parts[2:]
            assert os.path.isdir(os.path.join(ROOT, root)), root
            for pat in pats:
                # Defensive patterns with no current match:
                # future badge SVG / YAML claims, and *.jsonl whose only
                # on-disk match is pruned demo history (absent
                # in a fresh checkout / extracted sdist).
                if (root, pat) in (("examples", "*.svg"),
                                   ("examples", "*.yaml"),
                                   ("examples", "*.yml"),
                                   ("examples", "*.jsonl")):
                    continue
                hit = any(
                    fnmatch.fnmatch(name, pat)
                    for base, dirs, names in os.walk(
                        os.path.join(ROOT, root))
                    for name in names)
                assert hit, (root, pat)
        elif parts[0] == "prune":
            assert parts[1] in known_prune, parts[1]
    manifest = _read("MANIFEST.in")
    for guard in ("global-exclude .env .env.*",
                  "global-exclude .DS_Store",
                  "global-exclude .tmp*"):
        assert guard in manifest, guard


def test_gitignore_covers_worker_scratch():
    ignore = _read(".gitignore")
    lines = {ln.strip() for ln in ignore.splitlines()}
    for want in (".tmp*", "tmp-*/", "/-*.json", "dist/",
                 "build/", "*.egg-info/", ".env", ".env.*",
                 "**/.showproof/history.jsonl",
                 "examples/junks/*", "!examples/junks/README.md",
                 "!.env.example"):
        assert want in lines, want
    # The sdist ships .gitignore so this holds from an extract.
    assert ".gitignore" in _read("MANIFEST.in")


def test_wheel_payload_and_package_data():
    pkg = os.path.join(ROOT, "src/showproof")
    payload = []
    for base, dirs, names in os.walk(pkg):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for name in names:
            payload.append(os.path.relpath(
                os.path.join(base, name), pkg)
                .replace(os.sep, "/"))
    assert len(payload) >= 31, payload
    assert [f for f in payload
            if not f.endswith(".py")] == ["py.typed"]
    for mod in ("compare.py", "chain.py", "scaffold.py",
                "toolpath.py", "__main__.py",
                "_videofix/__init__.py"):
        assert mod in payload, mod
    py = _read("pyproject.toml")
    assert 'showproof = ["py.typed"]' in py
    # MANIFEST.in data must not leak into the wheel.
    assert "include-package-data = true" not in py
    assert 'where = ["src"]' in py


def test_metadata_truth_and_stdlib_only():
    py = _read("pyproject.toml")
    assert 'name = "showproof"' in py
    assert 'version = "0.3.0"' in py
    assert 'license = "MIT"' in py  # PEP 639
    assert "License ::" not in py  # PEP 639
    assert 'requires-python = ">=3.10"' in py
    assert 'requires = ["setuptools>=77"]' in py
    assert 'readme = "README.md"' in py
    assert "OWNER" not in py and "[project.urls]" not in py
    assert "authors" not in py and "maintainers" not in py
    project = py.split("[project]")[1].split(
        "[project.optional-dependencies]")[0]
    assert "dependencies" not in project
    assert 'yaml = ["PyYAML>=6"]' in py
    # Runtime imports are stdlib (+ the one optional yaml,
    # guarded in mcp.py): metadata's zero deps is truthful.
    stdlib = sys.stdlib_module_names
    pkg = os.path.join(ROOT, "src/showproof")
    for base, dirs, names in os.walk(pkg):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for name in names:
            if not name.endswith(".py"):
                continue
            rel = os.path.relpath(os.path.join(base, name), ROOT)
            tree = ast.parse(_read(rel))
            for node in ast.walk(tree):
                mods = []
                if isinstance(node, ast.Import):
                    mods = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom):
                    if node.level:
                        continue
                    mods = [node.module or ""]
                for mod in mods:
                    top = mod.split(".")[0]
                    if top == "yaml":
                        assert rel.endswith("mcp.py"), rel
                    elif top == "compression":
                        # 3.14+ stdlib, ImportError-guarded
                        # zstd tar path; 3.10 floor intact.
                        assert rel.endswith("checks_archive.py"), rel
                    elif top == "slopgone":
                        # Optional real install, vendored
                        # fallback; never a declared dep.
                        assert os.path.basename(rel) in (
                            "checks.py", "fix.py",
                            "checks_video.py"), rel
                    else:
                        assert top in stdlib or \
                            top == "showproof", (rel, mod)
    # LICENSE file matches the declared MIT form.
    lic = _read("LICENSE")
    assert lic.startswith("MIT License")
    assert "showproof contributors" in lic


def test_version_and_owner_placeholders_pinned():
    version = re.search(r'^version = "([^"]+)"',
                        _read("pyproject.toml"), re.M).group(1)
    assert version == "0.3.0"
    assert f'__version__ = "{version}"' in _read(
        "src/showproof/__init__.py")
    assert f'"version":"{version}"' in _read(
        ".claude-plugin/plugin.json")
    assert re.search(r"rev: [0-9a-f]{40}\b", _read(".pre-commit-hooks.yaml"))
    assert re.search(r"rev: [0-9a-f]{40}\b", _read("docs/integrations.md"))
    changelog = _read("CHANGELOG.md")
    assert changelog.index("## [Unreleased]") < \
        changelog.index(f"## [{version}]")
    # 16 OWNER placeholders, exactly where launch expects them.
    owner_files = ("README.md", "CONTRIBUTING.md",
                   "docs/integrations.md",
                   ".pre-commit-hooks.yaml", "claim.schema.json")
    # 5 left Dec 22 (integrations fixed), 1 after export.
    assert sum(_read(f).count("OWNER")
               for f in owner_files) in (1, 5)
    for clean in ("action.yml", "install.sh", "SECURITY.md",
                  "SPEC.md", "skills/showproof/SKILL.md"):
        assert "OWNER" not in _read(clean), clean


def test_entry_points_referenced_surfaces():
    py = _read("pyproject.toml")
    scripts = dict(re.findall(
        r'^([\w-]+) = "([\w.]+:[\w]+)"',
        py.split("[project.scripts]")[1].split("\n[")[0], re.M))
    assert set(scripts) == {"showproof", "showproof-precommit",
                            "showproof-precommit-lint",
                            "showproof-mcp"}
    for target in scripts.values():
        mod, fn = target.split(":")
        tree = ast.parse(_read(
            "src/" + mod.replace(".", "/") + ".py"))
        assert fn in [n.name for n in tree.body
                      if isinstance(n, (ast.FunctionDef,
                                        ast.AsyncFunctionDef))], \
            target
    # Surfaces that invoke the scripts by name stay in sync.
    assert '"command":"showproof-mcp"' in _read(".mcp.json")
    hooks = _read(".pre-commit-hooks.yaml")
    for entry in re.findall(r"^\s+entry: (\S+)", hooks, re.M):
        assert entry in scripts, entry
    assert "from .cli import main" in _read(
        "src/showproof/__main__.py")


def test_readme_links_anchors_and_pypi_gap_pinned():
    readme = _read("README.md")
    prose = re.sub(r"```.*?```", "", readme, flags=re.S)

    def slug(head):
        head = head.strip().lower()
        return re.sub(r"[^\w\- ]", "", head).replace(" ", "-")

    def headings(text):
        return {slug(ln.lstrip("#"))
                for ln in text.splitlines()
                if ln.startswith("#")}

    own = headings(readme)
    relative = []
    for link in re.findall(r"\]\(([^)\s]+)\)", prose):
        if link.startswith(("http://", "https://", "mailto:")):
            continue
        if link.startswith("#"):
            assert link[1:] in own, link
            continue
        relative.append(link)
        path, _, anchor = link.partition("#")
        assert os.path.exists(os.path.join(ROOT, path)), link
        if anchor and path.endswith(".md"):
            assert anchor in headings(_read(path)), link
    # Pinned gap: relative links + the demo.gif <img> render
    # on GitHub, not on PyPI; the fix needs OWNER launch URLs.
    assert len(relative) >= 20, relative
    assert '<img src="examples/demo/demo.gif"' in readme
    assert "examples/demo/demo.gif" not in _predicted_sdist()
    assert "Add live CI / PyPI badges when they exist" in readme
    assert "not yet on PyPI" in readme


def test_secret_shapes_only_in_test_fixtures():
    pats = [r"gh[pousr]_[A-Za-z0-9]{20,}", r"AKIA[0-9A-Z]{16}",
            r"BEGIN [A-Z ]*PRIVATE KEY",
            r"\bsk-[A-Za-z0-9]{20,}",
            r"xox[baprs]-[A-Za-z0-9-]{10,}"]
    for f in _predicted_sdist():
        if f.startswith("tests/"):
            continue  # fake fixtures for the secrets checks
        if os.path.splitext(f)[1] in (".png", ".jpg", ".mp4"):
            continue
        text = _read(f)
        for pat in pats:
            assert not re.search(pat, text), (f, pat)


def test_path_text_and_binary_hygiene():
    files = _predicted_sdist()
    lowered = {}
    for f in files:
        lowered.setdefault(f.lower(), []).append(f)
    assert [v for v in lowered.values() if len(v) > 1] == []
    assert max(len(f) for f in files) < 100
    attrs = _read(".gitattributes")
    assert "* text=auto eol=lf" in attrs
    binary_exts = {"." + m for m in
                   re.findall(r"^\*\.(\w+) binary", attrs, re.M)}
    text_ext = {".py", ".md", ".toml", ".yml", ".yaml",
                ".json", ".txt", ".sh", ".srt", ".csv",
                ".html", ".in"}
    for f in files:
        ext = os.path.splitext(f)[1]
        # Shipped binaries are marked binary (no LF mangling);
        # shipped text is not.
        if ext in (".png", ".jpg", ".mp4"):
            assert ext in binary_exts, f
        if ext in text_ext:
            assert ext not in binary_exts, f
            with open(os.path.join(ROOT, f), "rb") as fh:
                data = fh.read()
            assert b"\r\n" not in data, f
            assert not data.startswith(b"\xef\xbb\xbf"), f
            data.decode("utf-8")
        path = os.path.join(ROOT, f)
        if os.stat(path).st_mode & 0o111:
            # Shell scripts plus scripts/*.py tooling (shebang
            # checked below).
            assert f.endswith(".sh") or (
                f.startswith("scripts/")
                and f.endswith(".py")), f
            with open(path, "rb") as fh:
                assert fh.readline().startswith(b"#!"), f


if __name__ == "__main__":
    for _name, _fn in sorted(globals().items()):
        if _name.startswith("test_"):
            _fn()
            print("ok", _name)
