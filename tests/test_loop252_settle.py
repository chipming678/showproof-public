"""Loop-252 settle: launch-checklist OWNER pin + integrations audit.

A concurrent docs/integrations.md edit shifted its OWNER
lines (275... -> 288...) and its pre-release line
(381 -> 394), breaking loop243's hard-coded table. The
checklist is refreshed and loop243 now derives every
expected line/count from the tree, failing with a named
refresh instruction. OWNER stays 16 occurrences / 14
lines / 5 shipped files (owner decision, never filled).

integrations.md (MCP round 10 / CI rounds) audited
against code: 5 MCP tools with the documented argument
scope (min_strength on check/fix/lint only, no_commands
on check/fix only), CLI --min-strength / --no-commands
scope lists, and the doctor --claim recipe (exit 1
missing/broken needed tool, exit 2 unloadable claim,
--strict fails degraded). No lies found; pinned here so
the next drift fails by name. Anchors exact.

Run: pytest tests/test_loop252_settle.py
"""
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import load_claim, parse_claim, proof_strength  # noqa
from showproof.cli import build_parser  # noqa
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


def _mcp_rows():
    rows = {}
    for line in _read("docs/integrations.md").splitlines():
        m = re.match(r"\| `(showproof_[a-z]+)` \| (.*) \|$", line)
        if m:
            rows[m.group(1)] = m.group(2)
    return rows


def test_mcp_table_matches_tools_and_argument_scope():
    doc = _flat("docs/integrations.md")
    assert "exposing six tools" in doc
    assert len(TOOLS) == 6
    rows = _mcp_rows()
    assert list(rows) == [t["name"] for t in TOOLS]
    props = {t["name"]: set(t["inputSchema"]["properties"])
             for t in TOOLS}
    # Documented scope == schema scope, both directions.
    for arg in ("min_strength", "no_commands"):
        in_schema = {n for n, p in props.items() if arg in p}
        in_doc = {n for n, row in rows.items() if arg in row}
        assert in_doc == in_schema, (arg, in_doc, in_schema)
    assert {n for n, p in props.items()
            if "min_strength" in p} == {
        "showproof_check", "showproof_prove", "showproof_fix", "showproof_lint"}
    assert {n for n, p in props.items()
            if "no_commands" in p} == {
        "showproof_check", "showproof_prove", "showproof_fix"}
    # fix/compare required args as documented.
    req = {t["name"]: t["inputSchema"].get("required") or []
           for t in TOOLS}
    assert req["showproof_fix"] == ["claim_path"]
    assert "`claim_path` required (inline claims are " \
           "rejected)" in rows["showproof_fix"]
    assert req["showproof_compare"] == ["old_path", "new_path"]
    assert "`old_path` -> `new_path`" in rows["showproof_compare"]
    # Runs-nothing tools say so; check/fix never claim it.
    for name in ("showproof_lint", "showproof_explain",
                 "showproof_compare"):
        assert "without running anything" in rows[name], name
    for name in ("showproof_check", "showproof_prove", "showproof_fix"):
        assert "without running anything" not in rows[name], name


def test_cli_gate_and_safe_mode_scope_in_doc():
    doc = _flat("docs/integrations.md")
    gate = {n for n in _subs().choices
            if "--min-strength" in _flags(n)}
    assert gate == {"check", "prove", "verify-dir", "lint",
                    "fix",
                    "badge", "watch"}
    assert ("proof-strength gate (0–100) on `check`, "
            "`prove` (default 80), `verify-dir`, `lint`, "
            "`fix`, `badge`, and `watch`") in doc
    safe = {n for n in _subs().choices
            if "--no-commands" in _flags(n)}
    assert safe == {"check", "prove", "fix", "verify-dir",
                    "badge", "watch", "interrogate"}
    assert ("Works on `check`, `prove`, `fix`, `verify-dir`, "
            "`badge` (blocked = red FAIL badge), `watch`, and "
            "`interrogate`") in doc
    # Action + pre-commit forward both gates, as claimed.
    action = _read("action.yml")
    assert "min-strength:" in action and "no-commands:" in action
    assert "the Action's `min-strength` input and pre-commit " \
           "`args` forward it" in doc
    precommit = _read("src/showproof/precommit.py")
    assert '"--min-strength"' in precommit
    assert '"--no-commands"' in precommit


def test_doctor_claim_recipe_matches_cli():
    assert {"--claim", "--strict"} <= _flags("doctor")
    doc = _flat("docs/integrations.md")
    for phrase in (
            "showproof doctor --claim claim.json",
            "showproof doctor --claim claim.json --strict",
            "exit 1: a tool this",
            "claim needs is missing",
            "exit 2: the",
            "claim does not load",
            "also fail on degraded",
            "needs (a fallback would",
            "prove less)",
            "`doctor --claim` reports only the tools that "
            "claim's checks need",
            "runs no check, executes no claim command, and "
            "writes no history",
            "exit 0 means the tools are ready, never that "
            "the claim is proven"):
        assert phrase in doc, phrase


def test_owner_count_and_anchors():
    shipped = ["README.md", "CONTRIBUTING.md",
               "docs/integrations.md",
               ".pre-commit-hooks.yaml", "claim.schema.json"]
    occurrences = sum(len(re.findall(r"\bOWNER\b", _read(r)))
                      for r in shipped)
    lines = sum(1 for r in shipped
                for line in _read(r).splitlines()
                if re.search(r"\bOWNER\b", line))
    # Pre-launch 13 on 12 lines (README already substituted);
    # public export leaves 1 prose mention on 1 line.
    assert (occurrences, lines, len(shipped)) in \
        ((13, 12, 5), (1, 1, 5))
    for rel in ("examples/demo/fake.claim.json",
                "examples/demo/real.claim.json"):
        assert proof_strength(load_claim(
            os.path.join(ROOT, rel)))["score"] == 98
    junk = os.path.join(
        ROOT, "examples/junks/junk-01-bouncing-ball/claim.json")
    if os.path.exists(junk):
        assert proof_strength(load_claim(junk))["score"] == 74
    anchors = {"code": 89, "video": 100, "web": 98, "api": 91,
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
