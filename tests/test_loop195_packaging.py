"""Loop cycle-195 tests: packaging round 8.

Proven by building the real artifacts offline in scratch with
planted leak probes (.env in skills, .env.local in docs,
.tmp-* in tests, .DS_Store in skills, probe files in
research/junks/.github/docs/tests, a stray .txt inside the
package, nested .showproof{,-evidence} run output, plus the
real gitignored fix-demo evidence frame and root scratch
files): wheel 785,418 B / 37 files (30 modules incl. the new
compare.py + py.typed + 6 dist-info), sdist 3,778,632 B /
396 entries (371 files). No probe, research, junks, history
or secret file shipped; dependabot.yml, docs/chain.md,
docs/scaffold.md, claim.schema.json, skill files and
.gitignore all ship. RECORD hashes/sizes verify and cover
every wheel file; METADATA is Metadata-Version 2.1 with
License: MIT + License-File: LICENSE, markdown long
description, Requires-Python >=3.10, Provides-Extra yaml,
3.10-3.14 + Typing classifiers, no project URLs/OWNER in
pyproject (the README body still carries the labelled OWNER
launch placeholder and relative doc links, which only
resolve once the repo is public). entry_points.txt has
exactly the four console scripts; WHEEL tag py3-none-any.
Reproducibility: with SOURCE_DATE_EPOCH set the wheel is
byte-identical across builds and when rebuilt from the
extracted sdist; without it only the generated dist-info
zip timestamps differ (contents identical). The sdist is
content-identical across builds but not byte-identical --
setuptools 68 stamps tar dir/PKG-INFO/egg-info mtimes with
build time even under SOURCE_DATE_EPOCH. The six prior
packaging suites pass 49/49 from the extracted sdist;
import smoke there loads all 29 non-__main__ modules, the
four entry-point callables resolve, and every __all__ name
(incl. the compare API) resolves. Installed-script
execution was not attempted (system execution-risk block,
prior rounds).

Defect found and fixed: SPEC.md ships in the sdist
(MANIFEST.in include) but had gone stale -- 14 check types
(archive missing), no `compare` in the CLI list, four MCP
tools (showproof_compare missing). Updated to 15 types /
compare / five tools and pinned against checks.py below.

License form: PEP 639 (license = "MIT", license-files,
Metadata 2.4), setuptools floor >=77, no license classifier.

Static assertions only: no network, no build, no imports of
the package (CI's package job builds/installs real artifacts).

Plain-assert test_* functions; run with pytest or directly:
    python3 tests/test_loop195_packaging.py
"""
import json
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


def test_spec_md_matches_shipped_surface():
    # SPEC.md rides the sdist, so its summary must not lag the
    # code: check-type count/names from checks.py, the compare
    # subcommand, and all five MCP tools.
    assert "SPEC.md" in _read("MANIFEST.in")
    spec = _read("SPEC.md")
    block = re.search(r"CHECK_TYPES = \((.*?)\)",
                      _read("src/showproof/checks.py"), re.S).group(1)
    types = re.findall(r'"([^"]+)"', block)
    assert f"Check types ({len(types)}):" in spec, types
    for name in types:
        assert name in spec, name
    assert "log, compare, pr-comment, completions" in spec
    for tool in ("showproof_check", "showproof_fix",
                 "showproof_lint", "showproof_explain",
                 "showproof_compare"):
        assert tool in spec, tool


def test_compare_and_receipt_version_ship_as_code_only():
    # compare.py is a plain module inside packages.find, so it
    # rides the wheel; receipt_version is a constant, not a
    # data file or a claim-schema field (claims != receipts).
    assert os.path.isfile(os.path.join(
        ROOT, "src/showproof/compare.py"))
    pkg = os.path.join(ROOT, "src/showproof")
    modules = [os.path.join(b, f) for b, d, fs in os.walk(pkg)
               for f in fs if f.endswith(".py")
               and "__pycache__" not in b]
    assert len(modules) >= 30, len(modules)
    init = _read("src/showproof/__init__.py")
    for name in ("CompareError", "load_receipt",
                 "compare_receipts", "compare_gate",
                 "format_compare"):
        assert f'"{name}": "compare"' in init, name
        assert f'"{name}"' in init.split("__all__ = [")[1], name
    assert "RECEIPT_VERSION = 1" in _read("src/showproof/report.py")
    assert "RECEIPT_VERSION" in _read("src/showproof/compare.py")
    assert "`receipt_version`" in _read("docs/claim-format.md")
    schema = json.loads(_read("claim.schema.json"))
    assert "receipt_version" not in json.dumps(schema)


def test_entry_points_exactly_four_across_surfaces():
    py = _read("pyproject.toml")
    scripts = dict(re.findall(
        r'^([\w-]+) = "([\w.]+:[\w]+)"',
        py.split("[project.scripts]")[1].split("\n[")[0], re.M))
    assert scripts == {
        "showproof": "showproof.cli:main",
        "showproof-precommit": "showproof.precommit:main",
        "showproof-precommit-lint": "showproof.precommit:main_lint",
        "showproof-mcp": "showproof.mcp:main",
    }, scripts
    # Every other shipped surface names only real entry points:
    # .mcp.json's server command and the pre-commit hook entries.
    mcp = json.loads(_read(".mcp.json"))
    assert mcp["mcpServers"]["showproof"]["command"] in scripts
    hooks = re.findall(r"^  entry: (\S+)$",
                       _read(".pre-commit-hooks.yaml"), re.M)
    assert hooks and set(hooks) <= set(scripts), hooks
    # Completions know all four scripts.
    completions = _read("src/showproof/completions.py")
    for name in scripts:
        assert name in completions, name


def test_manifest_extension_drift_guard():
    # A new file type under a shipped root (examples/*.svg,
    # tests/fixture.json, docs/diagram.png) would silently
    # stay out of the sdist while the repo suite passes --
    # fail here so MANIFEST.in grows with it. Passes from an
    # extracted sdist, where only shipped files exist.
    man = _read("MANIFEST.in")
    allowed = {}
    for root, pats in re.findall(
            r"^recursive-include (\S+) (.+)$", man, re.M):
        allowed[root] = None if "*" in pats.split() else {
            os.path.splitext(p)[1] for p in pats.split()}
    pruned = set(re.findall(r"^prune (\S+)$", man, re.M))
    junk = (".DS_Store", "Thumbs.db", "Desktop.ini")
    for root, exts in allowed.items():
        if exts is None:
            continue  # skills *: everything ships by design
        for base, dirs, files in os.walk(os.path.join(ROOT, root)):
            rel = os.path.relpath(base, ROOT).replace(os.sep, "/")
            dirs[:] = [d for d in dirs
                       if d != "__pycache__"
                       and not d.startswith(".showproof")
                       and f"{rel}/{d}" not in pruned]
            for name in files:
                if name in junk or name.startswith(
                        (".tmp", ".env")) or name.endswith(
                        (".bak", ".orig", ".rej", ".swp", "~")):
                    continue
                path = f"{rel}/{name}"
                if path == "examples/demo/demo.gif":
                    continue  # 5.6 MB, deliberately not shipped
                ext = os.path.splitext(name)[1]
                assert ext in exts, (path, ext, sorted(exts))


def test_dependabot_ships_and_is_owner_free():
    # .github/dependabot.yml rides recursive-include .github
    # *.yml; it must stay valid-shaped and placeholder-free.
    assert "recursive-include .github *.yml" in _read("MANIFEST.in")
    dep = _read(".github/dependabot.yml")
    assert "package-ecosystem: github-actions" in dep
    assert "OWNER" not in dep
    for wf in ("ci.yml", "release.yml"):
        assert os.path.isfile(os.path.join(
            ROOT, ".github/workflows", wf)), wf


def test_license_form_current_and_shipped():
    # PEP 639 form, pinned so changing it is conscious, not drift.
    py = _read("pyproject.toml")
    assert 'license = "MIT"' in py
    assert '"License ::' not in py  # PEP 639
    assert 'requires = ["setuptools>=77"]' in py
    assert _read("LICENSE").startswith("MIT License")
    include = [ln for ln in _read("MANIFEST.in").splitlines()
               if ln.startswith("include ") and "README.md" in ln]
    assert include and "LICENSE" in include[0].split(), include


def test_version_surfaces_precommit_and_plugin():
    version = re.search(r'^version = "([^"]+)"',
                        _read("pyproject.toml"), re.M).group(1)
    assert re.search(r"rev: [0-9a-f]{40}\b", _read(".pre-commit-hooks.yaml"))  # SHA pin, no release tag yet
    plugin = json.loads(_read(".claude-plugin/plugin.json"))
    assert plugin["version"] == version
    assert f'__version__ = "{version}"' in _read(
        "src/showproof/mcp.py")


if __name__ == "__main__":
    for _name, _fn in sorted(globals().items()):
        if _name.startswith("test_"):
            _fn()
            print("ok", _name)
