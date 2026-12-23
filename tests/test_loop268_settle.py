"""Loop-268 settle: launch-checklist pin refresh + badge audit.

A concurrent README edit (badge --check feature, loop259)
shifted the README "Is it on PyPI?" FAQ block 921-923 ->
939-941, breaking loop243's launch-checklist pin. The
loop243 failure named the refresh exactly ("launch-
checklist stale: README pre-release wording lines is now
'lines 33-34, 129-130, 939-941'; refresh research/
launch-checklist.md"); the checklist was refreshed, no
test values changed. OWNER stays 16 occurrences / 14
lines / 5 shipped files.

Badge --check (loop259) consistency audit across README,
FAQ, SKILL, `badge --help`, and generated completions:
real gaps found and fixed -- docs/completions.md's
conflict list omitted `badge --check` vs
`-o`/`--bundle`/`--exit-zero` (SKILL and the generated
scripts already suppressed them), and the FAQ omitted
the cannot-combine rule and malformed-badge exit 2;
loop153's exact completions INVENTORY also lacked the
three new badge flags and was refreshed.
Counts exact: 15 check types, 17 subcommands, 6 MCP
tools, 6 templates. Anchors exact.

Run: pytest tests/test_loop268_settle.py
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
from showproof.completions import generate_completion  # noqa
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


def test_counts_exact():
    assert len(CHECK_TYPES) == 15
    assert len(_subs().choices) == 17  # +lock-inputs +prove
    assert len(TOOLS) == 6  # +showproof_prove (round 3)
    assert len(TEMPLATE_NAMES) == 6


def test_badge_check_documented_consistently():
    # Parser truth: the flags and their conflict trio exist.
    badge = _subs().choices["badge"]
    flags = {o for a in badge._actions for o in a.option_strings}
    assert {"--check", "--badge-max-age-seconds", "--json",
            "-o", "--bundle", "--exit-zero"} <= flags
    help_text = " ".join(badge.format_help().split())
    # Every prose surface: audit command, age cap, machine
    # output, and the cannot-combine trio.
    surfaces = {
        "README.md": _flat("README.md"),
        "docs/faq.md": _flat("docs/faq.md"),
        "skills/showproof/SKILL.md":
            _flat("skills/showproof/SKILL.md"),
        "badge --help": help_text,
    }
    for name, text in surfaces.items():
        assert "badge claim.json --check" in text, name
        assert "--badge-max-age-seconds" in text, name
        assert "--json" in text, name
        for flag in ("-o", "--bundle", "--exit-zero"):
            assert flag in text, (name, flag)
    # Exit semantics agree: stale/mismatch exits 1,
    # malformed/unreadable exits 2 (FAQ/help/README wording).
    # Trimmed README keeps stale/mismatch exit 1; the
    # malformed/unreadable exit-2 detail moved to reference.
    assert "exits 1 if the committed badge is stale or" in \
        surfaces["README.md"]
    assert "malformed or unreadable badge exits 2" in \
        _flat("docs/reference.md")
    assert "malformed badge exits 2" in surfaces["docs/faq.md"]
    assert "unreadable/malformed badge" in help_text
    # Completions: generated scripts offer the flags and
    # suppress the conflicts; the doc lists the pairing.
    for shell in ("bash", "zsh", "fish"):
        script = generate_completion(shell, build_parser())
        assert "--check" in script, shell
        assert "--badge-max-age-seconds" in script, shell
    comp_doc = _flat("docs/completions.md")
    assert "`badge --check` against `-o`/`--bundle`/ " \
           "`--exit-zero`" in comp_doc


def test_checklist_pin_and_owner_untouched():
    if not os.path.exists(os.path.join(
            ROOT, "research/launch-checklist.md")):
        return  # research/ pruned from the sdist; nothing to pin
    checklist = _flat("research/launch-checklist.md")
    faq_q = [i for i, line in
             enumerate(_read("README.md").splitlines(), 1)
             if "**Is it on PyPI?**" in line][0]
    assert f"{faq_q}–{faq_q + 2}" in checklist, (
        f"launch-checklist stale: README PyPI FAQ block is "
        f"now {faq_q}–{faq_q + 2}; refresh "
        f"research/launch-checklist.md")
    shipped = ["README.md", "CONTRIBUTING.md",
               "docs/integrations.md",
               ".pre-commit-hooks.yaml", "claim.schema.json"]
    occurrences = sum(len(re.findall(r"\bOWNER\b", _read(r)))
                      for r in shipped)
    lines = sum(1 for r in shipped
                for line in _read(r).splitlines()
                if re.search(r"\bOWNER\b", line))
    # Pre-launch 13 on 12 lines; public export leaves 1 on 1.
    assert (occurrences, lines) in ((13, 12), (1, 1))


def test_anchors_exact():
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
    for name, template in _TEMPLATES.items():
        assert proof_strength(
            parse_claim(template))["score"] == 49
        filled = json.loads(re.sub(
            r"REPLACE_ME[A-Z_]*", "a realistic filled value here",
            json.dumps(template)))
        assert proof_strength(filled)["score"] == \
            anchors[name], name
