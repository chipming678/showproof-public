"""Loop-278 docs round 11.

Audit after rounds through loop277 (badge --check, fix
[RE-ENCODED], video/audio cap legs, lint r9, masking).
Inventory verified by running the CLI: 15 check types,
17 subcommands, 6 MCP tools, 6 templates; examples PASS
91/98/90/91, demo fake FAIL 0/5 / real PASS 5/5 at
strength 98, exit codes 0/1/2 as documented.

Lies fixed: launch-checklist pre-release line pin
(939-941 -> current), fix-demo captured output and README
snippet missing the loop275 verify-with claim.fixed.json
line, FAQ fix answer missing [RE-ENCODED]/not-auto-fixable,
README masking sentence missing adjacent/glued labels;
CHANGELOG gained the missing loop264/268/273 entries.
Self-proof stale flag verified only, bundle NOT
regenerated (coordinator, quiesced).

Counts below are derived from code, then checked against
what the docs claim. Anchors exact. OWNER 13.

Run: pytest tests/test_loop278_docs.py
"""
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import load_claim, parse_claim, proof_strength  # noqa
from showproof.checks import CHECK_TYPES  # noqa
from showproof.cli import build_parser, main as cli_main  # noqa
from showproof.mcp import TOOLS  # noqa
from showproof.templates import TEMPLATE_NAMES, _TEMPLATES  # noqa

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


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
    # Docs claim the same counts.
    assert f"all {len(CHECK_TYPES)} check types" in _flat("README.md")
    assert f"CLI ({len(_subs().choices)} subcommands):" in _flat("SPEC.md")
    assert f"Init templates ({len(TEMPLATE_NAMES)}):" in _flat("SPEC.md")
    assert "exposing six" in _flat("README.md")
    assert "six templates" in _flat("skills/showproof/SKILL.md")
    assert 'version = "0.3.0"' in _read("pyproject.toml")


def test_badge_check_flags_help_and_docs():
    assert {"--check", "--badge-max-age-seconds", "--json",
            "--no-commands", "--min-strength",
            "--max-age-seconds"} <= _flags("badge")
    help_text = " ".join(_subs().choices["badge"].format_help().split())
    assert "--check: badge current and fresh run PASS" in help_text
    assert "unreadable/malformed badge" in help_text
    for rel in ("README.md", "docs/faq.md",
                "skills/showproof/SKILL.md"):
        flat = _flat(rel)
        assert "badge claim.json --check" in flat, rel
        assert "--badge-max-age-seconds" in flat, rel
        assert "cannot combine with `-o`" in flat, rel


def test_badge_check_exit_codes(tmp_path):
    claim = tmp_path / "claim.json"
    claim.write_text(json.dumps({
        "task": "t", "claim": "c",
        "checks": [{"type": "file", "path": "claim.json",
                    "min_bytes": 1}]}))
    bad = tmp_path / "bad.svg"
    bad.write_text("not svg")
    # Malformed and missing badges exit 2 before any check runs.
    assert cli_main(["badge", str(claim), "--check", str(bad),
                     "--no-history"]) == 2
    assert cli_main(["badge", str(claim), "--check",
                     str(tmp_path / "nope.svg"),
                     "--no-history"]) == 2
    # Generated badge audits current: exit 0.
    out = tmp_path / "b.svg"
    assert cli_main(["badge", str(claim), "-o", str(out),
                     "--no-history"]) == 0
    assert cli_main(["badge", str(claim), "--check", str(out),
                     "--no-history"]) == 0


def test_fix_reencoded_and_cap_legs_documented():
    for rel in ("README.md", "docs/faq.md",
                "skills/showproof/SKILL.md"):
        flat = _flat(rel)
        assert "[RE-ENCODED]" in flat, rel
        assert "[FIXED]" in flat, rel
        assert "not auto-fixable" in flat, rel
    for leg in ("picture-area", "decode-errors",
                "structural-change", "stream-coverage"):
        assert leg in _read("README.md"), leg
        assert leg in _read("docs/claim-format.md"), leg
    # Captured fix-demo output matches the current CLI shape.
    for rel in ("examples/fix-demo/fix-output.txt",
                "examples/fix-demo/README.md"):
        flat = _flat(rel)
        assert "Verify the fixed work with: showproof check" in flat, rel
        assert "claim.fixed.json" in flat, rel
        assert "[FIXED]" in flat, rel


def test_lint_r9_and_masking_documented():
    skill = _flat("skills/showproof/SKILL.md")
    for term in ("Exclusion filters deduct however spelled",
                 "constant-derived", "reserved example domain",
                 "image+screenshot of one file",
                 "loose audio bound"):
        assert term in skill, term
    claim_format = _flat("docs/claim-format.md")
    assert "reserved example domain earns boilerplate credit" in \
        claim_format
    # Masking parity (loop274): adjacent/glued labels named.
    assert "adjacent/glued" in _flat("README.md")
    assert "adjacent/glued/filename labels" in _flat("SECURITY.md")


def test_anchors_examples_demo_owner_self_proof():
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
    shipped = ["README.md", "CONTRIBUTING.md",
               "docs/integrations.md",
               ".pre-commit-hooks.yaml", "claim.schema.json"]
    occurrences = sum(len(re.findall(r"\bOWNER\b", _read(r)))
                      for r in shipped)
    # 5 left Dec 22 (integrations fixed), 1 after export.
    assert occurrences in (1, 5)
    # research/ is pruned from the sdist; pin only in a checkout.
    if os.path.exists(os.path.join(
            ROOT, "research/launch-checklist.md")):
        assert "showproof.io" in _read(
            "research/launch-checklist.md")
    # Stale note accurate; bundle deliberately not regenerated.
    receipt = json.loads(_read("examples/self-proof/receipt.json"))
    assert receipt["proof_strength"]["score"] == 90
    assert proof_strength(load_claim(os.path.join(
        ROOT, "examples/self-proof/claim.json")))["score"] == 90
    assert "/home/user" not in _read("examples/self-proof/receipt.json")
    readme = _read("examples/self-proof/README.md")
    assert "Known stale" not in readme
    assert "predates the current claim" not in readme
    assert "90/100" in readme


def test_changelog_recent_rounds_no_duplicates():
    unreleased = _read("CHANGELOG.md").split("## [0.3.0]")[0]
    for loop in (257, 259, 260, 261, 262, 264, 265, 266, 268,
                 269, 270, 271, 273, 274, 275, 276):
        assert f"loop{loop}" in unreleased, loop
    assert "Docs round 11 (loop278)" in unreleased
    bullets = re.findall(r"^- (.+?)(?=^- |\Z)", unreleased,
                         re.M | re.S)
    norm = [" ".join(b.split()) for b in bullets]
    assert len(norm) == len(set(norm))
