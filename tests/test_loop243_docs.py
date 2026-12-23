"""Loop-243 docs round 10.

Audit after rounds through loop242. Inventory verified by
running the CLI: 15 check types, 17 subcommands, 6 MCP tools,
6 templates, --min-strength gate on check/verify-dir/lint/
fix/badge/watch + MCP check/fix/lint, doctor --claim,
compare, receipt_version 1, safe mode, hash chain/HMAC,
log --trend/--fail-on-regression, JUnit/GitHub summary/
SARIF, GitHub Action + pre-commit, HTML bundle, fix loop.

Lies fixed: launch checklist OWNER audit (16 occurrences /
14 lines / 5 files, current line numbers), stale pre-release
line refs, SECURITY line ref, three->four console scripts,
README relative-link count; v0.4.0 draft four->five MCP
tools, showproof_fix no_commands exists, templates filled
80-100 / raw cap 49, stale test-count snapshot, uses: count,
missing compare/gate/doctor/archive highlights; FAQ and
CONTRIBUTING bare pip copy-pastes -> python3 -m pip; FAQ
compare exit-2 list completed. CHANGELOG gained the missing
loop236 entry. Self-proof stale flag verified only, bundle
NOT regenerated (coordinator, quiesced).

Counts below are derived from code, then checked against
what the docs claim. Anchors exact. OWNER 13.

Run: pytest tests/test_loop243_docs.py
"""
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import load_claim, parse_claim, proof_strength  # noqa
from showproof.checks import CHECK_TYPES  # noqa
from showproof.cli import build_parser  # noqa
from showproof.mcp import TOOLS  # noqa
from showproof.report import RECEIPT_VERSION  # noqa
from showproof.templates import TEMPLATE_NAMES, _TEMPLATES  # noqa

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
_DOCS = ["README.md", "SPEC.md", "skills/showproof/SKILL.md",
         "docs/claim-format.md", "docs/faq.md",
         "docs/integrations.md", "docs/chain.md",
         "docs/scaffold.md", "docs/completions.md",
         "research/launch-checklist.md",
         "research/v0.4.0-release-notes-draft.md",
         "CONTRIBUTING.md", "SECURITY.md"]
# research/ is deliberately pruned from the sdist, so the shipped
# suite must not die with FileNotFoundError from an extracted
# sdist: research entries drop out only when absent; every other
# entry stays and still fails loudly if it goes missing.
DOCS = [rel for rel in _DOCS
        if not rel.startswith("research/")
        or os.path.exists(os.path.join(ROOT, rel))]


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


def _flat(rel):
    return " ".join(_read(rel).split())


def _subs():
    return [a for a in build_parser()._actions
            if isinstance(a, argparse._SubParsersAction)][0]


def _flags(name):
    return {o for a in _subs().choices[name]._actions
            for o in a.option_strings}


def test_inventory_derived_from_code():
    assert len(CHECK_TYPES) == 15
    assert list(TEMPLATE_NAMES) == ["code", "video", "web",
                                     "api", "document", "data"]
    assert [t["name"] for t in TOOLS] == [
        "showproof_check", "showproof_prove", "showproof_fix", "showproof_lint",
        "showproof_explain", "showproof_compare"]
    assert list(_subs().choices) == [
        "doctor", "check", "fix", "watch", "init",
        "verify-dir", "badge", "explain", "lint", "interrogate", "prove", "log",
        "compare", "pr-comment", "completions", "draft-claim", "lock-inputs"]
    gate = {n for n in _subs().choices
            if "--min-strength" in _flags(n)}
    assert gate == {"check", "prove", "verify-dir", "lint",
                    "fix",
                    "badge", "watch"}
    mcp = {t["name"]: set(t["inputSchema"]["properties"])
           for t in TOOLS}
    assert {n for n, a in mcp.items()
            if "min_strength" in a} == {
        "showproof_check", "showproof_prove", "showproof_fix", "showproof_lint"}
    assert "--claim" in _flags("doctor")
    assert {"--trend", "--fail-on-regression",
            "--verify-chain"} <= _flags("log")
    assert "--fail-on-regression" in _flags("compare")
    for name in ("check", "fix", "verify-dir", "badge",
                 "watch"):
        assert "--no-commands" in _flags(name), name
    for flag in ("--junit", "--sarif", "--github-summary",
                 "--bundle", "--markdown"):
        assert flag in _flags("check"), flag
        assert flag in _flags("verify-dir"), flag
    assert RECEIPT_VERSION == 1


def test_doc_counts_match_code():
    spec = _flat("SPEC.md")
    assert f"Check types ({len(CHECK_TYPES)}):" in spec
    for ctype in CHECK_TYPES:
        assert ctype in spec, ctype
    assert f"CLI ({len(_subs().choices)} subcommands):" in spec
    assert f"Init templates ({len(TEMPLATE_NAMES)}):" in spec
    for rel in ("README.md", "docs/integrations.md"):
        assert "exposing six" in _flat(rel) or \
            "exposing six tools" in _flat(rel), rel
    # No stale count claims anywhere in the audited docs.
    for rel in DOCS:
        flat = _flat(rel)
        for stale in ("14 check types", "four tools total",
                      "four MCP tools", "5 templates",
                      "11 subcommands", "12 subcommands"):
            assert stale not in flat, (rel, stale)
    # Claim-format has a section per check type.
    cf = _read("docs/claim-format.md")
    for ctype in CHECK_TYPES:
        assert f"## `{ctype}`" in cf, ctype


def test_every_documented_showproof_flag_exists():
    # `showproof <sub> ... --flag` in docs: flag must belong
    # to that subcommand (unambiguous prefix allowed).
    for rel in DOCS:
        for line in _read(rel).splitlines():
            for cmd, rest in re.findall(
                    r"showproof\s+([a-z][a-z-]*)\b([^\n`|]*)",
                    line):
                if cmd not in _subs().choices:
                    continue  # prose: "showproof verifies..."
                for flag in re.findall(r"--[a-z][a-z0-9-]*",
                                       rest):
                    assert any(f.startswith(flag)
                               for f in _flags(cmd)), \
                        (rel, cmd, flag, line.strip())


def test_pip_copy_pastes_are_python3_safe():
    for rel in DOCS:
        for line in _read(rel).splitlines():
            assert not re.match(r"^\s*pip install", line), \
                (rel, line)
            assert "&& pip install" not in line, (rel, line)
    assert "python3 -m pip install ." in _read("README.md")
    assert "python3 -m pip install ." in _read("docs/faq.md")
    assert 'python3 -m pip install -e ".[yaml]" pytest' in \
        _read("CONTRIBUTING.md")


def _line_of(rel, needle):
    hits = [i for i, line in
            enumerate(_read(rel).splitlines(), 1)
            if needle in line]
    assert hits, (rel, needle)
    return hits


def _checklist_pin(checklist, needle, what):
    # Every expected value is derived from the tree, so a
    # line shift fails here naming the refresh to make --
    # update research/launch-checklist.md, not this test.
    assert needle in checklist, (
        f"launch-checklist stale: {what} is now "
        f"{needle!r}; refresh research/launch-checklist.md "
        f"to match the current tree")


def test_launch_checklist_owner_audit_exact():
    if not os.path.exists(os.path.join(
            ROOT, "research/launch-checklist.md")):
        return  # research/ pruned from the sdist; nothing to pin
    shipped = ["README.md", "CONTRIBUTING.md",
               "docs/integrations.md",
               ".pre-commit-hooks.yaml", "claim.schema.json"]
    occurrences = sum(len(re.findall(r"\bOWNER\b", _read(r)))
                      for r in shipped)
    lines = sum(1 for r in shipped
                for line in _read(r).splitlines()
                if re.search(r"\bOWNER\b", line))
    # Pre-launch 13 on 12 lines; public export substitutes the
    # real owner/repo, leaving 1 prose mention on 1 line.
    assert (occurrences, lines) in ((13, 12), (1, 1))
    checklist = _flat("research/launch-checklist.md")
    _checklist_pin(
        checklist,
        f"{occurrences} occurrences on {lines} lines in "
        f"{len(shipped)} shipped files", "OWNER audit count")
    assert "10 lines in 5 shipped files" not in checklist
    # OWNER table rows match the files today (derived).
    table = dict(re.findall(
        r"\| `([^`]+)` \| ([0-9, ]+) \|",
        _read("research/launch-checklist.md")))
    for rel in shipped:
        actual = ", ".join(
            str(i) for i, line in
            enumerate(_read(rel).splitlines(), 1)
            if re.search(r"\bOWNER\b", line))
        assert table.get(rel) == actual, (
            f"launch-checklist stale: OWNER lines in {rel} "
            f"are now {actual!r} (table says "
            f"{table.get(rel)!r}); refresh the OWNER audit "
            f"table in research/launch-checklist.md")
    assert "showproof.io" in checklist  # collision stays flagged
    # Other line-number pins, all derived from the tree.
    _checklist_pin(
        checklist,
        f"`SECURITY.md` (line "
        f"{_line_of('SECURITY.md', 'GitHub Security tab')[0]})",
        "SECURITY reporting line")
    badge = _line_of("README.md", "status-pre--release")[0]
    _checklist_pin(checklist, f"README badge (line {badge})",
                   "README pre-release badge line")
    prerel = [n for n in _line_of("README.md",
                                  "not yet on PyPI")
              if n != badge]
    faq_q = _line_of("README.md", "**Is it on PyPI?**")[0]
    assert len(prerel) == 2, prerel
    _checklist_pin(
        checklist,
        f"lines {prerel[0]}–{prerel[0] + 1}, "
        f"{prerel[1]}–{prerel[1] + 1}, {faq_q}–{faq_q + 2}",
        "README pre-release wording lines")
    _checklist_pin(
        checklist,
        f"`docs/faq.md` line "
        f"{_line_of('docs/faq.md', 'pre-release')[0]}",
        "FAQ pre-release line")
    _checklist_pin(
        checklist,
        f"`docs/integrations.md` line "
        f"{_line_of('docs/integrations.md', 'not yet on PyPI')[0]}",
        "integrations pre-release line")
    _checklist_pin(
        checklist,
        f"`install.sh` `--from-pypi` comment (line "
        f"{_line_of('install.sh', 'not yet on PyPI')[0]})",
        "install.sh --from-pypi comment line")
    _checklist_pin(
        checklist,
        f"`examples/demo/demo.gif` at README line "
        f"{_line_of('README.md', 'examples/demo/demo.gif')[0]}",
        "README demo.gif line")
    _checklist_pin(
        checklist,
        f"README line-{_line_of('README.md', 'Launch day:')[0]} "
        f"note", "README launch-comment line")
    # Console scripts: pyproject vs checklist claim.
    scripts = re.findall(r'^(showproof[a-z-]*) = "showproof\.',
                         _read("pyproject.toml"), re.M)
    assert len(scripts) == 4
    words = {1: "one", 2: "two", 3: "three", 4: "four",
             5: "five", 6: "six"}
    _checklist_pin(checklist,
                   f"{words[len(scripts)]} console scripts",
                   "console script count")
    for name in scripts:
        assert f"`{name}`" in checklist, name
    # PyPI summary length claim.
    desc = re.search(r'^description = "(.*)"$',
                     _read("pyproject.toml"), re.M).group(1)
    _checklist_pin(checklist, f"{len(desc)}-char summary",
                   "pyproject description length")
    # README relative doc/example links.
    links = [l for l in re.findall(r"\]\(([^)]+)\)",
                                   _read("README.md"))
             if l.startswith(("docs/", "examples/"))
             or l in ("CONTRIBUTING.md", "SECURITY.md",
                      "CHANGELOG.md")]
    assert len(links) == 32  # cleanup nav: install/completions/chain links and len(set(links)) == 14
    _checklist_pin(
        checklist,
        f"{len(links)} doc/example link occurrences, "
        f"{len(set(links))} distinct", "README link count")


def test_release_notes_draft_current():
    if not os.path.exists(os.path.join(
            ROOT, "research/v0.4.0-release-notes-draft.md")):
        return  # research/ pruned from the sdist; nothing to pin
    draft = _flat("research/v0.4.0-release-notes-draft.md")
    assert "five tools total: check, fix, lint, explain, " \
           "compare" in draft
    assert "four tools" not in draft
    assert "`showproof_fix` does accept `no_commands: true`" \
        in draft
    assert "has no `no_commands` equivalent" not in draft
    assert "score 80–100 once filled in" in draft
    assert "cap them at 49" in draft
    assert "Templates now emit strength 80–100" not in draft
    for highlight in ("`showproof compare`",
                      "`--min-strength` gate",
                      "`doctor --claim PATH`",
                      "`archive` check type"):
        assert highlight in draft, highlight
    assert "16 occurrences, 5 shipped files" in draft
    assert "showproof.io collision" in draft
    # Version still unbumped everywhere the draft says so.
    assert 'version = "0.3.0"' in _read("pyproject.toml")


def test_faq_compare_and_offline_wording():
    faq = _flat("docs/faq.md")
    assert "strength stripped from the new receipt, or " \
           "swapped/missing/future timestamps" in faq
    assert "require `ffmpeg`/`ffprobe` and FAIL rather " \
           "than guess" in faq
    assert "use `ffmpeg`/`ffprobe` if present" not in faq


def test_help_exit_codes_documented():
    for name, sub in _subs().choices.items():
        help_text = " ".join(sub.format_help().split())
        assert "exit codes:" in help_text, name
    top = " ".join(build_parser().format_help().split())
    assert "exit codes: 0 PASS, 1 FAIL" in top
    for name in _subs().choices:
        assert name in top, name


def test_anchors_owner_and_self_proof_fresh_note():
    for rel in ("examples/demo/fake.claim.json",
                "examples/demo/real.claim.json"):
        assert proof_strength(load_claim(
            os.path.join(ROOT, rel)))["score"] == 98
    junk = os.path.join(
        ROOT, "examples/junks/junk-01-bouncing-ball/claim.json")
    if os.path.exists(junk):
        assert proof_strength(load_claim(junk))["score"] == 74
    anchors = {"code": 79, "video": 100, "web": 98, "api": 79,
               "document": 85, "data": 89}
    assert set(anchors) == set(TEMPLATE_NAMES)
    for name, template in _TEMPLATES.items():
        assert proof_strength(
            parse_claim(template))["score"] == 49
        filled = json.loads(re.sub(
            r"REPLACE_ME[A-Z_]*", "a realistic filled value here",
            json.dumps(template)))
        assert proof_strength(filled)["score"] == \
            anchors[name], name
    examples = {"01-code-task": 91, "02-video-task": 98,
                "03-web-task": 90, "04-composed-task": 91}
    for name, score in examples.items():
        assert proof_strength(load_claim(os.path.join(
            ROOT, f"examples/{name}.claim.json")))["score"] \
            == score, name
    # Fresh receipt: score equals claim, no home paths.
    receipt = json.loads(_read("examples/self-proof/receipt.json"))
    assert receipt["proof_strength"]["score"] == 90
    assert proof_strength(load_claim(os.path.join(
        ROOT, "examples/self-proof/claim.json")))["score"] == 90
    assert "/home/user" not in _read(
        "examples/self-proof/receipt.json")
    readme = _read("examples/self-proof/README.md")
    assert "Known stale" not in readme
    assert "predates the current claim" not in readme
    assert "90/100" in readme


def test_changelog_recent_rounds_no_duplicates():
    unreleased = _read("CHANGELOG.md").split("## [0.3.0]")[0]
    for loop in range(232, 244):
        assert f"loop{loop}" in unreleased, loop
    assert "Docs round 10 (loop243)" in unreleased
    bullets = re.findall(r"^- (.+?)(?=^- |\Z)", unreleased,
                         re.M | re.S)
    norm = [" ".join(b.split()) for b in bullets]
    assert len(norm) == len(set(norm))
