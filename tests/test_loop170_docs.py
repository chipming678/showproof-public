"""Loop-170 docs round 6: mechanical truth pins.

Sweep after --min-strength, showproof compare, archive,
expect_headers, displayed-dimension bounds, container-lie cap,
bundle-dir "." contract, MCP did-you-mean/capability guidance.
Pins: counts (15 check types / 6 templates / 6 MCP tools / 12
subcommands), every subcommand+flag documented, min-strength
only where the parser accepts it, json/yaml fences parse,
claim-shaped fences validate, claim-format tables == schema
fields, strength anchors, OWNER placeholder count, relative
links + anchors resolve, no superseded wording, version 0.3.0.

Run: pytest tests/test_loop170_docs.py
"""
import argparse
import glob
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import load_claim, parse_claim, proof_strength  # noqa
from showproof.checks import CHECK_TYPES  # noqa
from showproof.claim import _parse_yaml  # noqa
from showproof.cli import build_parser  # noqa
from showproof.mcp import TOOLS  # noqa
from showproof.templates import TEMPLATE_NAMES, _TEMPLATES  # noqa

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DOCS = (["README.md", "CHANGELOG.md"]
        + sorted(os.path.relpath(p, ROOT)
                 for p in glob.glob(os.path.join(ROOT, "docs/*.md")))
        + ["examples/README.md", "skills/showproof/SKILL.md"]
        + sorted(os.path.relpath(p, ROOT) for p in glob.glob(
            os.path.join(ROOT, "examples/*/README.md"))))
SUBCOMMANDS = ["doctor", "check", "fix", "watch", "init",
               "verify-dir", "badge", "explain", "lint", "interrogate", "prove", "log",
               "compare", "pr-comment", "completions", "draft-claim", "lock-inputs"]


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
    return "\n".join(_read(r) for r in DOCS)


def test_counts_consistent():
    assert len(CHECK_TYPES) == 15
    assert CHECK_TYPES[-1] == "archive"
    assert list(TEMPLATE_NAMES) == ["code", "video", "web", "api",
                                     "document", "data"]
    assert [t["name"] for t in TOOLS] == [
        "showproof_check", "showproof_prove", "showproof_fix", "showproof_lint",
        "showproof_explain", "showproof_compare"]
    parser = build_parser()
    subs = [a for a in parser._actions
            if isinstance(a, argparse._SubParsersAction)][0]
    assert list(subs.choices) == SUBCOMMANDS
    docs = _all_docs()
    assert "15 check types" in docs
    assert "six templates" in docs
    assert "six\ntools" in docs or "six tools" in docs
    # No stale counts in user-facing docs (CHANGELOG release
    # history below Unreleased is exempt by construction here).
    user = "\n".join(_read(r) for r in DOCS if r != "CHANGELOG.md")
    assert not re.search(r"\b(14|fourteen) check types\b", user)
    assert not re.search(r"\bfour tools\b", user)


def test_every_subcommand_and_flag_documented():
    parser = build_parser()
    subs = [a for a in parser._actions
            if isinstance(a, argparse._SubParsersAction)][0]
    docs = _all_docs()
    for name, sub in subs.choices.items():
        assert f"showproof {name}" in docs, name
        for action in sub._actions:
            for flag in action.option_strings:
                if flag.startswith("--"):
                    assert flag in docs, f"{name} {flag} undocumented"


def test_min_strength_only_where_parser_accepts():
    parser = build_parser()
    subs = [a for a in parser._actions
            if isinstance(a, argparse._SubParsersAction)][0]
    have = {name for name, sub in subs.choices.items()
            if any("--min-strength" in a.option_strings
                   for a in sub._actions)}
    # badge (loop172), fix (loop174) and watch (loop202) gained
    # the gate after check/verify-dir/lint (loop155).
    assert have == {"check", "prove", "verify-dir", "lint",
                    "fix", "badge",
                    "watch"}  # loop202 parity
    # Docs must name the gate on watch/badge/fix where the
    # parser accepts it.
    docs = _all_docs()
    assert "watch claim.json --min-strength" in docs  # loop202
    assert "fix --min-strength" in docs
    assert "`badge` gains `--min-strength`" in docs
    assert "strength_gate" in _read("docs/claim-format.md")
    assert "--bundle ." in _read("docs/claim-format.md")


def test_fences_parse_and_claim_fences_validate():
    for rel in DOCS:
        text = _read(rel)
        for lang, body in re.findall(r"```(json|yaml|yml)\n(.*?)```",
                                     text, re.S):
            if lang == "json":
                obj = json.loads(body)
            else:
                obj = _parse_yaml(body, rel)
            cand = None
            if isinstance(obj, dict) and "checks" in obj \
                    and "include" not in obj:
                cand = obj
            elif isinstance(obj, dict) and "type" in obj:
                cand = {"task": "x", "checks": [obj]}
            if cand is not None:
                parse_claim(cand)  # raises on a lying example


def test_claim_format_tables_match_schema_fields():
    schema = json.loads(_read("claim.schema.json"))
    props = set(schema["properties"])
    for one in schema["properties"]["checks"]["items"]["oneOf"]:
        props |= set(one["properties"])
    table_fields = set()
    for line in _read("docs/claim-format.md").splitlines():
        if line.startswith("| `"):
            table_fields |= set(re.findall(
                r"`(\$?[a-z][a-z0-9_]*)`", line.split("|")[1]))
    assert table_fields == props
    types = [o["properties"]["type"]["const"]
             for o in schema["properties"]["checks"]["items"]["oneOf"]]
    assert types == list(CHECK_TYPES)


def test_strength_anchors():
    for rel in ("examples/demo/fake.claim.json",
                "examples/demo/real.claim.json"):
        assert proof_strength(load_claim(
            os.path.join(ROOT, rel)))["score"] == 98
    junk = os.path.join(
        ROOT, "examples/junks/junk-01-bouncing-ball/claim.json")
    if os.path.exists(junk):  # local-only scrap, absent in clones
        assert proof_strength(load_claim(junk))["score"] == 74
    assert proof_strength(load_claim(os.path.join(
        ROOT, "examples/self-proof/claim.json")))["score"] == 90
    anchors = {"code": 89, "video": 100, "web": 98, "api": 91,
               "document": 85, "data": 89}
    for name, template in _TEMPLATES.items():
        assert proof_strength(parse_claim(template))["score"] == 49
        filled = json.loads(re.sub(
            r"REPLACE_ME[A-Z_]*", "a realistic filled value here",
            json.dumps(template)))
        assert proof_strength(filled)["score"] == anchors[name], name
    examples = {"01-code-task": 91, "02-video-task": 98,
                "03-web-task": 90, "04-composed-task": 91}
    for name, score in examples.items():
        claim = load_claim(os.path.join(
            ROOT, f"examples/{name}.claim.json"))
        assert proof_strength(claim)["score"] == score, name


def test_owner_placeholders_and_version():
    shipped = ["README.md", "CONTRIBUTING.md", "docs/integrations.md",
               ".pre-commit-hooks.yaml", "claim.schema.json"]
    count = sum(len(re.findall(r"\bOWNER\b", _read(r)))
                for r in shipped)
    # 5 placeholders left (CONTRIBUTING/pre-commit/schema;
    # integrations fixed Dec 22); the public export substitutes
    # the real owner/repo, leaving only the CONTRIBUTING prose
    # mention (1). Either state is exact, nothing between.
    assert count in (1, 5), count
    assert 'version = "0.3.0"' in _read("pyproject.toml")
    unreleased = _read("CHANGELOG.md").split("## [0.3.0]")[0]
    # The one intentional future mention: the v0.4.0 release-notes
    # draft (version not bumped; pyproject still 0.3.0 above).
    assert unreleased.count("v0.4.0 draft") == 1
    unreleased = unreleased.replace("v0.4.0 draft", "vNEXT draft")
    # (?<![\d.]) so 127.0.0.1 is not read as version 0.0.1.
    for stale in re.findall(r"(?<![\d.])0\.\d+\.\d+(?![\d.])",
                            unreleased):
        assert stale == "0.3.0", stale


def test_relative_links_and_anchors_resolve():
    def slug(head):
        head = re.sub(r"[^\w\- ]", "", head.strip().lower())
        return head.replace(" ", "-")

    for rel in DOCS:
        text = re.sub(r"```.*?```", "", _read(rel), flags=re.S)
        for url in re.findall(r"!?\[[^\]]*\]\(([^)]+)\)", text):
            url = url.split()[0].strip("<>")
            if re.match(r"^(https?://|mailto:)", url):
                continue
            path, _, frag = url.partition("#")
            target = os.path.normpath(os.path.join(
                ROOT, os.path.dirname(rel), path)) if path \
                else os.path.join(ROOT, rel)
            assert os.path.exists(target), f"{rel}: broken {url}"
            if frag and target.endswith(".md"):
                heads = {slug(h) for h in re.findall(
                    r"^#{1,6} (.+)$",
                    open(target, encoding="utf-8").read(), re.M)}
                assert frag in heads, f"{rel}: bad anchor {url}"


def test_no_superseded_wording():
    docs = _all_docs()
    for stale in ("four tools\n  total", "any status < 400",
                  "`sha256` is a `file`-check field",
                  "Exit codes everywhere",
                  "filled to proof-strength\n  80"):
        assert stale not in docs, stale
    # Recent behaviour is named where users look for it.
    readme = _read("README.md")
    assert "displayed resolution" in readme
    assert "container/extension lie" in readme
    assert "expect_headers" in readme
    skill = _read("skills/showproof/SKILL.md")
    assert "did you mean" in skill
    assert "--min-strength N` gates every claim" in skill
    integrations = _read("docs/integrations.md")
    assert "`old_path`" in integrations
    assert "saved\n`check --json`" in integrations


def test_changelog_unreleased_no_duplicate_bullets():
    unreleased = _read("CHANGELOG.md").split("## [0.3.0]")[0]
    bullets = re.findall(r"^- (.+?)(?=^- |\Z)", unreleased,
                         re.M | re.S)
    norm = [" ".join(b.split()) for b in bullets]
    assert len(norm) == len(set(norm))
    assert "loop170" in unreleased
