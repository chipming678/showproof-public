"""Loop-99 docs-consistency tests (round 4 sweep).

Pins facts the round-3 sweep (test_loop69_docs) did not: entry
points vs pyproject and docs, action inputs/outputs/defaults vs
integrations, OWNER placeholder count in shipped files, demo /
self-proof / template proof strengths, relative links existing in
every doc (not just anchors), `showproof ...` flags in docs being
real flags of that subcommand, env vars documented, the README
check-type table matching the engine, runner-summary lists, and
the safe-mode / cap statements added since round 3.

Run: pytest tests/test_loop99_docs.py
"""
import argparse
import glob
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import load_claim, parse_claim, proof_strength  # noqa: E402
from showproof.claim import _FIELDS  # noqa: E402
from showproof.cli import build_parser  # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DOCS = (["README.md", "CHANGELOG.md", "SECURITY.md", "CONTRIBUTING.md"]
        + sorted(os.path.relpath(p, ROOT)
                 for p in glob.glob(os.path.join(ROOT, "docs/*.md")))
        + ["skills/showproof/SKILL.md", "examples/README.md"]
        + sorted(os.path.relpath(p, ROOT) for p in glob.glob(
            os.path.join(ROOT, "examples/*/README.md"))))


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


def test_entry_points_match_pyproject_and_docs():
    pyproject = _read("pyproject.toml")
    scripts = {name: module for name, module, _func in re.findall(
        r'(?m)^(showproof[\w-]*)\s*=\s*"([\w.]+):(\w+)"', pyproject)}
    assert scripts == {
        "showproof": "showproof.cli",
        "showproof-precommit": "showproof.precommit",
        "showproof-precommit-lint": "showproof.precommit",
        "showproof-mcp": "showproof.mcp"}
    docs = "\n".join(_read(r) for r in DOCS)
    for name in scripts:
        assert name in docs, f"entry point {name} undocumented"
    hooks = _read(".pre-commit-hooks.yaml")
    for entry in re.findall(r"(?m)^  entry: (\S+)$", hooks):
        assert entry in scripts, f"hook entry {entry} not in pyproject"
    assert '"py.typed"' in pyproject
    assert os.path.exists(os.path.join(
        ROOT, "src/showproof/py.typed"))
    assert "py.typed" in _read("CONTRIBUTING.md")


def test_action_outputs_and_defaults_documented():
    action = _read("action.yml")
    integrations = _read("docs/integrations.md")
    outputs = action.split("\noutputs:\n")[1].split("\nruns:\n")[0]
    for name in re.findall(r"(?m)^  ([a-z\-]+):$", outputs):
        assert f"`{name}`" in integrations, \
            f"action output {name} undocumented"
    inputs = action.split("\ninputs:\n")[1].split("\noutputs:\n")[0]
    blocks = re.split(r"(?m)^  ([a-z\-]+):$", inputs)
    pairs = [(blocks[i], re.search(r"(?m)^    default: (.*)$",
                                   blocks[i + 1]).group(1))
             for i in range(1, len(blocks), 2)]
    for name, default in pairs:
        row = [ln for ln in integrations.splitlines()
               if ln.startswith(f"| `{name}` |")]
        assert row, f"action input {name} has no integrations row"
        shown = default.strip().strip('"') or '""'
        assert f"`{shown}`" in row[0] or \
            (shown == '""' and '`""`' in row[0]), \
            f"{name}: action default {default!r}, doc row {row[0]!r}"


def test_owner_placeholders_untouched_count():
    shipped = ["README.md", "CONTRIBUTING.md", "docs/integrations.md",
               ".pre-commit-hooks.yaml", "claim.schema.json"]
    count = sum(len(re.findall(r"\bOWNER\b", _read(rel)))
                for rel in shipped)
    # 5 placeholders left (CONTRIBUTING/pre-commit/schema;
    # integrations fixed Dec 22); the public export substitutes
    # the real owner/repo, leaving only the CONTRIBUTING prose
    # mention (1). Either state is exact, nothing between.
    assert count in (1, 5), f"OWNER placeholders: {count}"


def test_demo_selfproof_template_strengths():
    for rel in ("examples/demo/fake.claim.json",
                "examples/demo/real.claim.json"):
        score = proof_strength(load_claim(os.path.join(ROOT, rel)))
        assert score["score"] == 98, rel
    assert "proof strength 98/100" in _read("examples/demo/README.md")
    score = proof_strength(load_claim(os.path.join(
        ROOT, "examples/self-proof/claim.json")))["score"]
    assert score == 90
    assert "proof strength 90/100" in _read(
        "examples/self-proof/README.md")
    from showproof.templates import _TEMPLATES
    assert set(_TEMPLATES) == {"code", "video", "web", "api",
                                "document", "data"}
    for name, template in _TEMPLATES.items():
        # Placeholder-capped weak until REPLACE_ME is real evidence;
        # docs must not quote a higher template strength.
        assert proof_strength(parse_claim(template))["score"] == 49, name
    assert "code|video|web|api|document|data" in _read("README.md")


def test_relative_links_exist_everywhere():
    for rel in DOCS:
        text = re.sub(r"```.*?```", "", _read(rel), flags=re.S)
        urls = re.findall(r"!?\[[^\]]*\]\(([^)]+)\)", text)
        urls += re.findall(r'<img src="([^"]+)"', text)
        for url in urls:
            url = url.split()[0].strip("<>")
            if re.match(r"^(https?://|mailto:)", url):
                continue
            path = url.partition("#")[0]
            if not path:
                continue
            target = os.path.normpath(os.path.join(
                ROOT, os.path.dirname(rel), path))
            assert os.path.exists(target), f"{rel}: broken link {url}"


def test_doc_showproof_flags_are_real():
    parser = build_parser()
    subs = [a for a in parser._actions
            if isinstance(a, argparse._SubParsersAction)][0]
    valid = {name: {f for a in sub._actions for f in a.option_strings}
             for name, sub in subs.choices.items()}
    valid[None] = {f for a in parser._actions
                   for f in a.option_strings}
    for rel in DOCS:
        if rel == "CHANGELOG.md":
            continue  # historical entries may name removed flags
        for line in _read(rel).splitlines():
            for match in re.finditer(
                    r"`?showproof\s+([a-z][a-z-]*)"
                    r"((?:\s+--?[a-z][a-z-]*)+)", line):
                sub, flags = match.group(1), match.group(2).split()
                if sub not in valid:
                    continue  # prose: "showproof verifies ..."
                for flag in flags:
                    assert flag in valid[sub], \
                        f"{rel}: showproof {sub} {flag} not a flag"


def test_env_vars_documented():
    code = "\n".join(
        open(p, encoding="utf-8").read()
        for p in glob.glob(os.path.join(ROOT, "src/showproof/*.py")))
    docs = "\n".join(_read(r) for r in DOCS)
    for var in sorted(set(re.findall(r"SHOWPROOF_[A-Z_]+", code))):
        assert var in docs, f"{var} undocumented"


def test_readme_check_type_table_matches_engine():
    readme = _read("README.md")
    table = readme.split("## Check types")[1].split("\n### ")[0]
    rows = re.findall(r"(?m)^\| `([a-z\-]+)` \|", table)
    assert rows and set(rows) == set(_FIELDS), rows
    assert len(rows) == len(_FIELDS) == 15
    assert "all 15 check types" in readme
    # Blank detection is stdev + contrast-weighted coverage now;
    # the old luma-variance wording must not creep back.
    for rel in ("README.md", "docs/faq.md"):
        assert "luma variance" not in _read(rel), rel
    assert "contrast-weighted" in readme


def test_runner_summary_lists_current():
    runners = ("pytest", "unittest", "jest", "vitest", "cargo",
               "mocha", "dotnet", "phpunit", "rspec", "node",
               "deno", "surefire", "nextest", "playwright",
               "exunit", "minitest", "crystal", "flutter",
               "testthat", "scalatest", "vstest", "bun",
               "junit-platform")
    claim_format = _read("docs/claim-format.md")
    supported = claim_format.split("Supported summaries:")[1] \
        .split("Errors")[0].lower()
    for runner in runners:
        assert runner in supported, f"{runner} missing in claim-format"
    skill = _read("skills/showproof/SKILL.md").lower()
    for runner in runners:
        assert runner in skill, f"{runner} missing in SKILL.md"


def test_safe_mode_and_caps_stated_where_promised():
    for rel in ("README.md", "SECURITY.md", "skills/showproof/SKILL.md",
                "action.yml", ".pre-commit-hooks.yaml",
                "docs/integrations.md"):
        text = _read(rel)
        assert "screenshot" in text and "public" in text, rel
        assert "blocked" in text, rel
    assert "950KB" in _read("docs/integrations.md")
    assert "20,000 needles" in _read("docs/claim-format.md")
    assert "SMIL" in _read("docs/claim-format.md")
    assert "audio_stream" in _read("README.md")
    assert "notifications/cancelled" in _read("docs/integrations.md")
    assert "ndjson" in _read("docs/claim-format.md")


def test_changelog_unreleased_order_and_no_dup_bullets():
    changelog = _read("CHANGELOG.md")
    unreleased = changelog.split("## [Unreleased]")[1] \
        .split("\n## [")[0]
    sections = re.findall(r"(?m)^### (\w+)$", unreleased)
    order = ["Added", "Changed", "Deprecated", "Removed",
             "Fixed", "Security"]
    assert sections == sorted(sections, key=order.index), sections
    assert len(sections) == len(set(sections)), sections
    bullets = re.findall(r"(?m)^- (.+)$", unreleased)
    assert len(bullets) == len(set(bullets)), "duplicate bullet"
    # Unreleased work must not be dressed as the 0.3.0 release.
    assert "## [0.3.0]" in changelog
    assert changelog.index("## [Unreleased]") < \
        changelog.index("## [0.3.0]")
