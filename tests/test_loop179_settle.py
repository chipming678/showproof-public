"""Loop 179 (settle): skill/inventory drift after compare + badge gate.

Settle176 found loop91's skill-subcommands pin failing: SKILL.md
named the new `compare` subcommand (feature round 7, loop166)
while the pin's SUBCOMMANDS list still had eleven entries. The
skill was right, the pin was stale. Auditing the whole inventory
surface against the parser/engine found the same class of drift
in five more pins, all pin-wrong, no surface wrong:

- loop91 SUBCOMMANDS missing `compare` (help loop never ran it);
- loop153 completions INVENTORY missing `fix --min-strength`
  (loop174; badge's loop172 gate was already inventoried);
- loop170 min-strength set still {check, verify-dir, lint} and
  forbidding docs from promising the gate on badge/fix, both of
  which now accept it (watch still does not);
- loop2_mcp tools/list pin still four tools, no showproof_compare;
- loop4_cli every-subcommand-help parametrize missing `compare`;
- loop66 --json parity set missing `compare` (and no shape pin).

Surfaces verified correct as-is: SKILL.md (compare, badge/fix
--min-strength, five MCP tools, six templates, hard rule),
skill.yaml, .claude-plugin plugin/marketplace, generated
bash/zsh/fish completions (parser-derived), README/docs counts
(15 check types, five tools) and the min-strength command set.
Those agreements are pinned here so the next subcommand, tool,
check type, template, or gate flag fails loudly in one place.

Run: pytest tests/test_loop179_settle.py
"""
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import __version__  # noqa: E402
from showproof.checks import CHECK_TYPES  # noqa: E402
from showproof.cli import build_parser, main  # noqa: E402
from showproof.completions import _commands, generate_completion  # noqa: E402
from showproof.mcp import TOOLS  # noqa: E402
from showproof.templates import TEMPLATE_NAMES  # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

SUBCOMMANDS = ["doctor", "check", "fix", "watch", "init",
               "verify-dir", "badge", "explain", "lint", "interrogate", "prove", "log",
               "compare", "pr-comment", "completions", "draft-claim",
               "lock-inputs"]
MCP_TOOLS = ["showproof_check", "showproof_prove", "showproof_fix", "showproof_lint",
             "showproof_explain", "showproof_compare"]
MIN_STRENGTH_COMMANDS = {"check", "prove", "verify-dir", "lint",
                         "fix", "badge", "watch"}
JSON_COMMANDS = {"doctor", "check", "fix", "verify-dir", "explain",
                 "lint", "interrogate", "log", "compare", "badge",
                 "prove", "lock-inputs"}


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


def _subparsers():
    parser = build_parser()
    action = [a for a in parser._actions
              if isinstance(a, argparse._SubParsersAction)][0]
    return action.choices


def _flag_commands(flag):
    return {name for name, sub in _subparsers().items()
            if any(flag in a.option_strings for a in sub._actions)}


def test_inventory_counts_exact():
    assert list(_subparsers()) == SUBCOMMANDS
    assert len(SUBCOMMANDS) == 17  # +lock-inputs +prove
    assert [t["name"] for t in TOOLS] == MCP_TOOLS
    assert len(CHECK_TYPES) == 15
    assert list(TEMPLATE_NAMES) == ["code", "video", "web", "api",
                                     "document", "data"]


def test_flag_inventories_exact():
    # The gate lives on exactly these seven (prove added Dec 22;
    # round 8, loop202); compare/log/doctor/init/explain/
    # completions must not grow it silently.
    assert _flag_commands("--min-strength") == MIN_STRENGTH_COMMANDS
    assert _flag_commands("--json") == JSON_COMMANDS
    compare = _subparsers()["compare"]
    assert {f for a in compare._actions
            for f in a.option_strings} == {
                "-h", "--help", "--json", "--fail-on-regression"}


def test_skill_names_whole_inventory_and_hard_rule():
    skill = _read("skills/showproof/SKILL.md")
    named = set(re.findall(r"`showproof ([a-z][a-z-]*)", skill))
    # lint is named in a fenced example, not backticked inline.
    assert "showproof lint claim.json" in skill
    assert "showproof interrogate claim.json" in skill
    assert named | {"lint", "interrogate"} == set(SUBCOMMANDS)
    for tool in MCP_TOOLS:
        assert f"`{tool}`" in skill, tool
    assert "code|video|web|api|document|data" in skill
    assert "(six templates)" in skill
    # compare + the badge/fix gates, accurately, with exit shape.
    assert "`showproof compare OLD NEW`" in skill
    assert "--fail-on-regression" in skill
    assert "Plain compare exits 0 as a report" in skill
    assert "`--min-strength N` makes a weak" in skill  # badge bullet
    assert "`fix --min-strength N`" in skill
    assert "(also `verify-dir`/`lint`/`fix`/`badge`/`watch`;" in skill
    # The hard rule is intact and compare is not a PASS substitute.
    assert "**Never claim a task is done, fixed, built, or working " \
           "until `showproof" in skill
    assert "never read that as PASS" in skill


def test_installed_skill_copy_identical_when_present():
    # Skill split: installed tree must match repo tree file-for-file
    # (core SKILL.md + skill.yaml + recipes/*.md), raw bytes.
    import glob
    installed_root = os.path.expanduser(
        "~/workspace/custom-skills/showproof")
    if not os.path.isdir(installed_root):
        return  # fresh clone / CI: no installed copy to sync
    repo_root = os.path.join(ROOT, "skills", "showproof")
    def _tree(root):
        out = {}
        for path in sorted(glob.glob(os.path.join(root, "**", "*"),
                                     recursive=True)):
            if os.path.isfile(path):
                out[os.path.relpath(path, root)] = open(path, "rb").read()
        return out
    assert _tree(installed_root) == _tree(repo_root), \
        "installed skill tree drifted from skills/showproof/"


def test_skill_yaml_and_plugin_metadata_no_stale_inventory():
    skill_yaml = _read("skills/showproof/skill.yaml")
    assert skill_yaml.startswith("name: showproof\n")
    plugin = json.loads(_read(".claude-plugin/plugin.json"))
    assert plugin["name"] == "showproof"
    assert plugin["skills"] == "./skills/"
    assert plugin["version"] == __version__
    marketplace = json.loads(_read(".claude-plugin/marketplace.json"))
    assert [p["name"] for p in marketplace["plugins"]] == ["showproof"]
    for text in (skill_yaml, json.dumps(plugin),
                 json.dumps(marketplace)):
        assert not re.search(r"\b(four|eleven|fourteen)\b", text)


def test_completions_carry_compare_and_badge_gate():
    parser = build_parser()
    commands = {c.name: c for c in _commands(parser)}
    assert list(commands) == SUBCOMMANDS
    badge_flags = {s for o in commands["badge"].options
                   for s in o.strings}
    fix_flags = {s for o in commands["fix"].options
                 for s in o.strings}
    assert "--min-strength" in badge_flags
    assert "--min-strength" in fix_flags
    assert {s for o in commands["compare"].options
            for s in o.strings} == {"--json", "--fail-on-regression"}
    for shell in ("bash", "zsh", "fish"):
        script = generate_completion(shell, parser)
        assert "compare" in script, shell
        assert "min-strength" in script, shell
        assert "fail-on-regression" in script, shell
    fish = generate_completion("fish", parser)
    assert "__showproof_cmd badge' -l min-strength" in fish
    assert "__showproof_cmd compare" in fish


def test_docs_and_readme_counts_current():
    readme = _read("README.md")
    docs = "\n".join(_read(os.path.join("docs", name))
                     for name in sorted(os.listdir(
                         os.path.join(ROOT, "docs")))
                     if name.endswith(".md"))
    user = readme + docs + _read("skills/showproof/SKILL.md")
    assert "15 check types" in user
    assert re.search(r"exposing six\s+tools", readme)
    assert "exposing six" in docs  # integrations MCP count
    assert not re.search(r"\b(14|fourteen) check types\b", user)
    assert not re.search(r"\bfour tools\b", user)
    assert not re.search(r"\beleven (sub)?commands\b", user)
    # Every subcommand is named for users somewhere in README/docs.
    for name in SUBCOMMANDS:
        assert f"showproof {name}" in readme + docs, name
    # The documented min-strength set is the parser's set.
    assert "`check`/`verify-dir`/`lint`/`fix`/`badge`" in docs
    assert "showproof compare OLD NEW" in readme + docs


def test_badge_min_strength_gate_is_real(tmp_path, monkeypatch,
                                         capsys):
    # Surface behaviour behind the inventory: a weak PASS under
    # the bar is a red FAIL badge and exit 1, never green.
    monkeypatch.chdir(tmp_path)
    (tmp_path / "out.txt").write_text("hello\n")
    (tmp_path / "claim.json").write_text(json.dumps({
        "task": "t", "claim": "c", "checks": [
            {"type": "file", "path": "out.txt",
             "contains": "hello"}]}))
    code = main(["badge", "claim.json", "-o", "badge.svg",
                 "--min-strength", "100", "--no-history"])
    capsys.readouterr()
    assert code == 1
    svg = (tmp_path / "badge.svg").read_text()
    assert "FAIL" in svg
    code = main(["badge", "claim.json", "-o", "badge.svg",
                 "--no-history"])
    capsys.readouterr()
    assert code == 0
    assert "PASS" in (tmp_path / "badge.svg").read_text()
