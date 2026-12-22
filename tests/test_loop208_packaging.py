"""Loop cycle-208 tests: packaging round 9.

Static audit (no build, no imports of the package): a system
execution-risk notice barred running the locally installed
build tooling / installed scripts this round, so wheel and
sdist contents are predicted by simulating MANIFEST.in +
setuptools' standard files over the tree, and everything
else is verified by reading the shipped surfaces. Predicted
inventory at audit time: wheel payload 33 files (32 modules
incl. chain/scaffold/toolpath + py.typed) + 6 dist-info;
sdist 374 files before PKG-INFO/egg-info (372 by MANIFEST.in
simulation + MANIFEST.in + py.typed, which setuptools adds
as standard/package-data files), ~9.2 MB unpacked, longest
path 47 chars, no case collisions, no CRLF/BOM/non-UTF-8
text, exec bits only on the four .sh scripts, no research/
junks/history/evidence/secret/scratch leak. The seven prior
packaging suites pass 56/56 from a simulated extracted
sdist (MANIFEST.in + py.typed restored as setuptools would
ship them). Reproducibility and installed-wheel CLI smoke
were NOT re-proven this round (execution-risk block, above);
round 8's SOURCE_DATE_EPOCH result stands unrechecked.

Defects found and fixed: (1) no .gitattributes -- a Windows
checkout with core.autocrlf=true would CRLF install.sh and
the example shell scripts (broken under sh) and bake CRLF
into an sdist built from that checkout; added LF pinning +
binary media markers, shipped via MANIFEST.in so these
tests pass from an extracted sdist too. (2) SPEC.md ships
in the sdist but never mentioned `init --from` scaffolding
or the history hash chain (`log --verify-chain`); updated
and pinned below.

Owner items untouched: name reservation, OWNER placeholders
(README/CONTRIBUTING/docs/claim.schema.json, all labelled),
version 0.3.0, PEP 639 license form.

Plain-assert test_* functions; run with pytest or directly:
    python3 tests/test_loop208_packaging.py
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
    # setuptools defaults: package modules + pyproject, plus
    # the standard MANIFEST.in and package-data py.typed.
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


def test_predicted_sdist_no_leaks_and_intent():
    files = _predicted_sdist()
    assert len(files) >= 370, len(files)
    for f in files:
        assert not f.startswith(("research/", "build/", "dist/",
                                 "tmp-")), f
        assert "/junks/" not in f and not f.startswith(
            "examples/junks"), f
        assert ".showproof" not in f, f
        assert os.path.basename(f) not in (
            ".env", ".DS_Store", "Thumbs.db"), f
        assert not os.path.basename(f).startswith(
            (".env.", ".tmp")), f
        assert not f.endswith((".pyc", ".bak", ".orig", ".swp",
                               "~", ".gif")), f
        assert f != "examples/demo/demo.mp4", f
    for want in ("README.md", "LICENSE", "CHANGELOG.md",
                 "SPEC.md", "claim.schema.json", "install.sh",
                 "action.yml", ".pre-commit-hooks.yaml",
                 ".gitignore", ".gitattributes", ".mcp.json",
                 "docs/chain.md", "docs/scaffold.md",
                 "skills/showproof/SKILL.md",
                 "skills/showproof/skill.yaml",
                 ".github/dependabot.yml",
                 ".claude-plugin/plugin.json",
                 ".claude-plugin/marketplace.json",
                 "src/showproof/chain.py",
                 "src/showproof/scaffold.py",
                 "src/showproof/toolpath.py",
                 "src/showproof/py.typed"):
        assert want in files, want


def test_predicted_sdist_path_and_text_hygiene():
    files = _predicted_sdist()
    lowered = {}
    for f in files:
        lowered.setdefault(f.lower(), []).append(f)
    assert [v for v in lowered.values() if len(v) > 1] == []
    # ustar long-name territory starts well above this; keep
    # paths short enough for every tar/zip reader.
    assert max(len(f) for f in files) < 100
    text_ext = {".py", ".md", ".toml", ".yml", ".yaml",
                ".json", ".txt", ".sh", ".srt", ".csv",
                ".html", ".in"}
    for f in files:
        if os.path.splitext(f)[1] in text_ext or \
                os.path.basename(f) in ("LICENSE",
                                        ".gitignore",
                                        ".gitattributes"):
            with open(os.path.join(ROOT, f), "rb") as fh:
                data = fh.read()
            assert b"\r\n" not in data, f
            assert not data.startswith(b"\xef\xbb\xbf"), f
            data.decode("utf-8")  # raises if not UTF-8
        # Only shell scripts and scripts/*.py tooling may carry
        # an exec bit, and each must start with a shebang. (Bit
        # itself not required: Windows checkouts do not
        # preserve it.)
        path = os.path.join(ROOT, f)
        if os.stat(path).st_mode & 0o111:
            assert f.endswith(".sh") or (
                f.startswith("scripts/")
                and f.endswith(".py")), f
            with open(path, "rb") as fh:
                assert fh.readline().startswith(b"#!"), f


def test_gitattributes_pins_lf_and_binary_media():
    attrs = _read(".gitattributes")
    assert "* text=auto eol=lf" in attrs
    for ext in ("png", "jpg", "gif", "mp4", "wav"):
        assert f"*.{ext} binary" in attrs, ext
    assert ".gitattributes" in _read("MANIFEST.in")


def test_wheel_payload_is_code_plus_py_typed_only():
    pkg = os.path.join(ROOT, "src/showproof")
    payload = []
    for base, dirs, names in os.walk(pkg):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for name in names:
            payload.append(os.path.relpath(
                os.path.join(base, name), pkg)
                .replace(os.sep, "/"))
    non_py = [f for f in payload if not f.endswith(".py")]
    assert non_py == ["py.typed"], non_py
    for mod in ("chain.py", "scaffold.py", "toolpath.py",
                "compare.py", "templates.py",
                "completions.py", "__main__.py",
                "_videofix/__init__.py"):
        assert mod in payload, mod
    py = _read("pyproject.toml")
    assert 'showproof = ["py.typed"]' in py
    # Runtime loads no data files: schema/templates/skill/
    # completions are code or sdist docs, never package data.
    # The only __file__-relative loads are sibling .py modules.
    for f in payload:
        if f.endswith(".py"):
            src = _read(os.path.join("src/showproof", f))
            assert "importlib.resources" not in src, f
            assert "pkg_resources" not in src, f


def test_metadata_truth_and_python_claims():
    py = _read("pyproject.toml")
    assert 'name = "showproof"' in py
    assert 'version = "0.3.0"' in py
    assert 'license = "MIT"' in py  # PEP 639
    assert 'requires-python = ">=3.10"' in py
    assert 'requires = ["setuptools>=77"]' in py
    # No runtime dependencies; the only extra is bounded.
    assert "dependencies" not in py.split(
        "[project.optional-dependencies]")[0].split(
        "[project]")[1]
    assert 'yaml = ["PyYAML>=6"]' in py
    # Classifiers, CI matrix and README badge agree.
    for v in ("3.10", "3.11", "3.12", "3.13", "3.14"):
        assert f"Programming Language :: Python :: {v}" in py
        assert f'"{v}"' in _read(".github/workflows/ci.yml")
    assert "python-3.10%2B" in _read("README.md")
    assert "Typing :: Typed" in py
    # No project URLs / OWNER in metadata (owner item).
    assert "OWNER" not in py and "[project.urls]" not in py
    # Every module parses under the 3.10 grammar floor.
    pkg = os.path.join(ROOT, "src/showproof")
    for base, dirs, names in os.walk(pkg):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for name in names:
            if name.endswith(".py"):
                ast.parse(_read(os.path.relpath(
                    os.path.join(base, name), ROOT)),
                    feature_version=(3, 10))


def test_entry_point_callables_exist_statically():
    py = _read("pyproject.toml")
    scripts = {name: f"{mod}:{fn}" for name, mod, fn in
               re.findall(
                   r'^([\w-]+) = "([\w.]+):([\w]+)"',
                   py.split("[project.scripts]")[1]
                   .split("\n[")[0], re.M)}
    assert len(scripts) == 4, scripts
    for target in scripts.values():
        mod, fn = target.split(":")
        rel = "src/" + mod.replace(".", "/") + ".py"
        tree = ast.parse(_read(rel))
        names = [n.name for n in tree.body
                 if isinstance(n, (ast.FunctionDef,
                                   ast.AsyncFunctionDef))]
        assert fn in names, target


def test_readme_rendering_inputs_and_owner_placeholders():
    readme = _read("README.md")
    # Strip fenced code: the badge example inside one points
    # at a file the reader generates, not a shipped asset.
    prose = re.sub(r"```.*?```", "", readme, flags=re.S)
    for link in re.findall(r"\]\(([^)#\s]+)(?:#[^)]*)?\)",
                           prose):
        if link.startswith(("http://", "https://",
                            "mailto:")):
            continue
        assert os.path.exists(os.path.join(ROOT, link)), link
    # README already names the public repo; the schema $id is
    # the OWNER placeholder pre-launch and the substituted
    # public URL in the export. Either state is exact.
    assert "chipming678/showproof-public" in readme
    assert "https://github.com/chipming678/showproof-public.git" in readme
    schema = _read("claim.schema.json")
    assert any(
        f'"$id": "https://raw.githubusercontent.com/{repo}'
        '/main/claim.schema.json"' in schema
        for repo in ("chipming678/showproof-public",
                     "chipming678/showproof-public"))


def test_spec_md_covers_chain_and_scaffold():
    spec = _read("SPEC.md")
    assert "init --from" in spec
    assert "log --verify-chain" in spec
    assert "docs/chain.md" in spec
    # The surfaces SPEC summarises still exist in code.
    cli = _read("src/showproof/cli.py")
    assert '"--verify-chain"' in cli
    assert '"--from"' in cli


if __name__ == "__main__":
    for _name, _fn in sorted(globals().items()):
        if _name.startswith("test_"):
            _fn()
            print("ok", _name)
