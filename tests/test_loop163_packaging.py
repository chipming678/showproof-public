"""Loop cycle-163 tests: packaging round 7.

Proven by building the real artifacts offline in scratch with
planted leak probes (.env/.env.local/.tmp-*/.DS_Store in
skills/docs/examples/tests/src, junks/lemo/bundle/visual-smoke
probes, nested evidence probes): wheel 709,211 B / 36 files
(29 modules + py.typed + 6 dist-info), byte-identical across
two builds; sdist 3,552,791 B / 361 entries (337 files, 214
test modules), identical names+contents across two builds
(only dir/PKG-INFO mtimes differ -- setuptools 68 does not
apply SOURCE_DATE_EPOCH there). RECORD hashes/sizes all
verify and cover every wheel file; METADATA carries
Requires-Python >=3.10, Provides-Extra yaml ->
Requires-Dist PyYAML>=6, markdown long description, 3.10-3.14
+ Typing classifiers; entry_points.txt has all four console
scripts, WHEEL tag py3-none-any. No probe, research, junks,
history or secret file shipped. Installed-wheel execution
was not attempted (system execution-risk block, prior rounds).

Defect found and fixed: examples/fix-demo/.showproof-evidence/
frame-bad-short-check-0.jpg (gitignored run output) shipped in
a locally built sdist -- MANIFEST.in pruned the demo/video-task
evidence dirs by exact name but not fix-demo's, and CI's fresh
checkout never has the file so its grep never fired. Planted
probes showed any examples/*/.showproof{,-evidence}/ leaks,
nested check-<i>/ included. MANIFEST.in now global-excludes
*/.showproof-evidence/* at three depths and */.showproof/*
at two (suffix-anchored patterns; * does not cross /), which
also covers the old per-dir prunes; tracked
examples/self-proof/evidence/ still ships.

Static assertions only: no network, no build, no imports of
the package (CI's package job builds/installs real artifacts).

Plain-assert test_* functions; run with pytest or directly:
    python3 tests/test_loop163_packaging.py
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


def test_manifest_excludes_run_output_at_any_depth():
    man = _read("MANIFEST.in")
    assert ("global-exclude */.showproof-evidence/* "
            "*/.showproof-evidence/*/* "
            "*/.showproof-evidence/*/*/*") in man
    assert "global-exclude */.showproof/* */.showproof/*/*" in man
    # The tracked self-proof bundle is evidence/ by design and
    # must not be caught by the run-output patterns.
    assert os.path.isfile(os.path.join(
        ROOT, "examples/self-proof/evidence/final.mp4"))
    for pat in re.findall(r"global-exclude (.*)", man):
        assert "self-proof" not in pat


def test_no_run_output_deeper_than_manifest_patterns():
    # Patterns cover .showproof-evidence files 3 levels deep
    # (check-<i>/frame.jpg, one spare) and .showproof 2 deep.
    # A deeper bundle in the tree would leak again -- fail here
    # so the pattern list grows with it. Passes vacuously from
    # an extracted sdist, where run output is absent.
    limits = {".showproof-evidence": 3, ".showproof": 2}
    examples = os.path.join(ROOT, "examples")
    for base, dirs, files in os.walk(examples):
        for name in files:
            parts = os.path.relpath(
                os.path.join(base, name), examples).split(os.sep)
            for marker, limit in limits.items():
                if marker in parts:
                    depth = len(parts) - parts.index(marker) - 1
                    assert depth <= limit, (parts, depth)


def test_min_strength_ships_in_existing_modules_only():
    # The min-strength gate added no module/data file to lose:
    # it lives in strength/report/cli/mcp/precommit/completions,
    # all inside the wheel's packages.find tree.
    for rel in ("src/showproof/strength.py",
                "src/showproof/report.py",
                "src/showproof/cli.py",
                "src/showproof/mcp.py",
                "src/showproof/precommit.py",
                "src/showproof/completions.py"):
        assert "min_strength" in _read(rel) or \
            "min-strength" in _read(rel), rel
    assert '"--min-strength"' in _read("src/showproof/cli.py") or \
        "--min-strength" in _read("src/showproof/cli.py")
    # Shipped docs/skill/action describe the same flag.
    for rel in ("docs/faq.md", "docs/integrations.md",
                "skills/showproof/SKILL.md", "action.yml"):
        assert "min-strength" in _read(rel), rel
    # It is an operator gate, not a claim field: the schema
    # shipped for editors must not promise it.
    schema = json.loads(_read("claim.schema.json"))
    assert "min_strength" not in json.dumps(schema)
    assert "minStrength" not in json.dumps(schema)


def test_metadata_floor_and_extra_consistent():
    py = _read("pyproject.toml")
    assert 'requires-python = ">=3.10"' in py
    minors = re.findall(
        r'"Programming Language :: Python :: 3\.(\d+)"', py)
    assert minors == ["10", "11", "12", "13", "14"], minors
    # Exactly one extra, and it is the yaml one code probes for.
    extras = re.findall(r"^(\w+) = \[", py.split(
        "[project.optional-dependencies]")[1].split("\n[")[0], re.M)
    assert extras == ["yaml"], extras
    # Floor agrees on every install surface.
    assert ">= 3.10" in _read("action.yml")
    # r5: inverted guard so the refusal can name the floor.
    assert "sys.version_info < (3, 10)" in _read("install.sh")
    assert "needs Python 3.10+" in _read("install.sh")


def test_zstd_stdlib_import_guarded_for_old_pythons():
    # compression.zstd is 3.14+ stdlib; requires-python starts
    # at 3.10, so the import must stay ImportError-guarded with
    # an honest refusal, never a hard dependency or crash.
    # zstd import lives in the archive runner module.
    checks = _read("src/showproof/checks_archive.py")
    assert "from compression import zstd" in checks
    guard = checks.split("from compression import zstd")[0]
    assert guard.rstrip().endswith("try:"), guard[-200:]
    after = checks.split("from compression import zstd")[1][:400]
    assert "except ImportError" in after
    assert "compression" not in _read("pyproject.toml")


def test_plugin_marketplace_ships_and_is_owner_free():
    man = _read("MANIFEST.in")
    assert "recursive-include .claude-plugin *.json" in man
    market = json.loads(_read(".claude-plugin/marketplace.json"))
    assert market["name"] == "showproof"
    assert "OWNER" not in json.dumps(market)
    plugin = json.loads(_read(".claude-plugin/plugin.json"))
    version = re.search(r'^version = "([^"]+)"',
                        _read("pyproject.toml"), re.M).group(1)
    assert plugin["version"] == version


if __name__ == "__main__":
    for _name, _fn in sorted(globals().items()):
        if _name.startswith("test_"):
            _fn()
            print("ok", _name)
