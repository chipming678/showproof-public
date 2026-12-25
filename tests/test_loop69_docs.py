"""Loop-69 docs-consistency tests (round 3 sweep).

Pins the mechanical drift found this round so it fails loudly next
time: every CLI flag documented somewhere, claim-format field
tables covering every accepted field as a table row, the JSON
schema matching the engine's field sets, MCP tools/args and GitHub
Action inputs documented in integrations, one Added/Changed/Fixed
section each in CHANGELOG Unreleased, example proof-strength
numbers matching the engine, anchors resolving, and the skill
teaching the current fields/exit codes (installed copy identical
when present).

Run: pytest tests/test_loop69_docs.py
"""
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import __version__, load_claim, proof_strength  # noqa: E402
from showproof.claim import _FIELDS  # noqa: E402
from showproof.cli import build_parser  # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DOCS = ["README.md", "docs/claim-format.md", "docs/faq.md",
        "docs/integrations.md", "docs/completions.md", "docs/chain.md",
        "docs/scaffold.md", "docs/reference.md", "docs/ab-results.md",
        "skills/showproof/SKILL.md"]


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


def _all_docs():
    return "\n".join(_read(rel) for rel in DOCS)


def test_every_cli_flag_documented():
    docs = _all_docs()
    parser = build_parser()
    subs = [a for a in parser._actions
            if isinstance(a, argparse._SubParsersAction)][0]
    parsers = [parser] + list(subs.choices.values())
    for sub in parsers:
        for action in sub._actions:
            for flag in action.option_strings:
                if flag.startswith("--") and flag != "--help":
                    assert flag in docs, f"{flag} undocumented"


def test_claim_format_field_tables_cover_every_field():
    text = _read("docs/claim-format.md")
    sections = re.split(r"\n## `([a-z\-]+)`\n", text)
    by_type = {sections[i]: sections[i + 1]
               for i in range(1, len(sections), 2)}
    common = text.split("## Common check fields")[1].split("\n## ")[0]
    for ctype, fields in _FIELDS.items():
        body = by_type[ctype]
        for field in fields:
            row = re.search(r"(?m)^\|[^|]*`%s`" % re.escape(field), body)
            in_common = re.search(
                r"(?m)^\|[^|]*`%s`" % re.escape(field), common)
            assert row or in_common, \
                f"{ctype}.{field} has no claim-format table row"


def test_schema_matches_engine_fields():
    schema = json.loads(_read("claim.schema.json"))
    found = {}

    def walk(obj):
        if isinstance(obj, dict):
            props = obj.get("properties") or {}
            ctype = (props.get("type") or {}).get("const")
            if ctype:
                found[ctype] = set(props)
            for value in obj.values():
                walk(value)
        elif isinstance(obj, list):
            for value in obj:
                walk(value)

    walk(schema)
    for ctype, fields in _FIELDS.items():
        assert found[ctype] == set(fields) | {"type", "name"}, ctype
    assert set(schema["properties"]) == {
        "$schema", "agent", "checks", "claim", "fixed_from", "id",
        "include", "input_lock", "max_age_seconds",
        "requirement_map", "requirements", "task"}


def test_mcp_tools_and_args_documented():
    from showproof.mcp import TOOLS
    integrations = _read("docs/integrations.md")
    assert len(TOOLS) == 6  # +showproof_prove (round 3)
    for tool in TOOLS:
        assert f"`{tool['name']}`" in integrations, tool["name"]
        for arg in tool["inputSchema"]["properties"]:
            assert f"`{arg}`" in integrations or \
                f"`{arg}:" in integrations, \
                f"{tool['name']} arg {arg} undocumented"


def test_action_inputs_documented():
    action = _read("action.yml")
    integrations = _read("docs/integrations.md")
    inputs_block = action.split("\ninputs:\n")[1].split("\noutputs:\n")[0]
    inputs = re.findall(r"(?m)^  ([a-z\-]+):$", inputs_block)
    assert inputs, "no action inputs parsed"
    for name in inputs:
        assert f"| `{name}` |" in integrations, \
            f"action input {name} undocumented in integrations"


def test_changelog_unreleased_single_sections():
    changelog = _read("CHANGELOG.md")
    unreleased = changelog.split("## [Unreleased]")[1] \
        .split("\n## [")[0]
    for section in ("Added", "Changed", "Fixed", "Security"):
        count = len(re.findall(r"(?m)^### %s$" % section, unreleased))
        assert count <= 1, f"Unreleased has {count} {section} sections"


def test_example_strength_numbers_true():
    readme = _read("examples/README.md")
    for claim_file in ("01-code-task", "02-video-task",
                       "03-web-task", "04-composed-task"):
        claim = load_claim(os.path.join(
            ROOT, "examples", claim_file + ".claim.json"))
        score = proof_strength(claim)["score"]
        line = [ln for ln in readme.splitlines()
                if claim_file in ln and "proof strength" in ln]
        assert line, f"{claim_file} strength line missing"
        assert f"**{score}/100**" in line[0], \
            f"{claim_file}: README says {line[0]!r}, engine {score}"


def _slug(heading):
    heading = heading.strip().lower().replace("`", "")
    heading = re.sub(r"[^\w\- ]", "", heading)
    return heading.replace(" ", "-")


def test_anchors_resolve():
    for rel in DOCS:
        text = re.sub(r"```.*?```", "", _read(rel), flags=re.S)
        for url in re.findall(r"!?\[[^\]]*\]\(([^)]+)\)", text):
            url = url.split()[0].strip("<>")
            if re.match(r"^(https?://|mailto:)", url):
                continue
            path, _, frag = url.partition("#")
            if not frag:
                continue
            target = os.path.normpath(os.path.join(
                ROOT, os.path.dirname(rel), path)) if path else \
                os.path.join(ROOT, rel)
            if not target.endswith(".md"):
                continue
            with open(target, encoding="utf-8") as fh:
                headings = [_slug(m.group(1)) for m in re.finditer(
                    r"(?m)^#{1,6}\s+(.*)$", fh.read())]
            assert frag in headings or any(
                re.fullmatch(re.escape(h) + r"-\d+", frag)
                for h in headings), f"{rel}: broken anchor {url}"


def test_skill_teaches_current_fields_and_exits():
    skill = _read("skills/showproof/SKILL.md")
    for token in ("stdout_not_contains", "stderr_not_contains",
                  "max_changed_fraction", "not_static", "141",
                  "--no-commands", "max_age_seconds"):
        assert token in skill, f"SKILL.md missing {token}"
    for rel in ("README.md", "docs/claim-format.md"):
        assert "141" in _read(rel), f"{rel} missing broken-pipe exit"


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


def test_command_not_contains_folds_lookalikes():
    # Docs sweep found the changelog's unqualified "not_contains
    # folds lookalike spellings" was false for command streams:
    # a homoglyph TODO on stdout PASSed stdout_not_contains while
    # the text check FAILed it. Pin engine + MCP builtin parity.
    from showproof import parse_claim, run_checks
    homoglyph = "print('T\u041eDO')"  # Cyrillic O
    claim = parse_claim({"checks": [{
        "type": "command",
        "command": [sys.executable, "-c", homoglyph],
        "stdout_not_contains": "TODO"}]})
    result = run_checks(claim)[0]
    assert not result.passed, result.failures
    # Positive contains stays exact-spelling.
    claim = parse_claim({"checks": [{
        "type": "command",
        "command": [sys.executable, "-c", homoglyph],
        "stdout_contains": "TODO"}]})
    assert not run_checks(claim)[0].passed
    from showproof.mcp import _stream_contains
    assert _stream_contains(("T\u041eDO", ""), "TODO", forbidden=True)
    assert not _stream_contains(("T\u041eDO", ""), "TODO")


def test_version_mentions_consistent():
    integrations = _read("docs/integrations.md")
    # Pre-launch placeholder or substituted public repo; the
    # uses: examples must exist in either state (not vacuous).
    refs = re.findall(
        r"(?:chipming678/showproof-public|chipming678/showproof-public)"
        r"@([0-9a-f]{40}|[0-9.]+)", integrations)
    assert refs, "no showproof uses: example in integrations"
    for ref in refs:
        assert re.fullmatch(r"[0-9a-f]{40}", ref) or ref == __version__, ref  # SHA pin, no release tag yet
    assert re.search(r"rev: [0-9a-f]{40}\b", integrations)
    pyproject = _read("pyproject.toml")
    assert f'version = "{__version__}"' in pyproject
