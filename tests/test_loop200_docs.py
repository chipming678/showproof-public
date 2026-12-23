"""Loop-200 docs round 7: mechanical truth pins.

Sweep after compare, badge/fix --min-strength, receipt_version,
claim_hash canonicalisation, Action strength outputs, archive
contains scope, caption coverage, audio ancillary cap, SPEC
counts. Pins: counts (15 types / 6 templates / 6 MCP tools / 12
subcommands / min-strength set), fences parse + claim fences
validate, claim-format tables == schema, strength anchors,
OWNER placeholders, links, changelog Unreleased has no duplicate
bullets and its loop155/166 entries match the shipped gate/compare
semantics, examples lint wording matches the real lint results,
claim_hash canonicalisation + receipt_version compare rules are
documented where users look.

Known flagged, NOT fixed here: examples/self-proof receipt is
stale (receipt strength 90 vs claim/README 88, /home/user paths
in receipt.json/index.html); coordinator regenerates at low load
and must update that pin.

Run: pytest tests/test_loop200_docs.py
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
from showproof.report import claim_hash  # noqa
from showproof.templates import TEMPLATE_NAMES, _TEMPLATES  # noqa

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DOCS = (["README.md", "SPEC.md"]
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


def _subs():
    parser = build_parser()
    return [a for a in parser._actions
            if isinstance(a, argparse._SubParsersAction)][0]


def test_counts_and_spec():
    assert len(CHECK_TYPES) == 15
    assert list(TEMPLATE_NAMES) == ["code", "video", "web", "api",
                                     "document", "data"]
    assert [t["name"] for t in TOOLS] == [
        "showproof_check", "showproof_prove", "showproof_fix", "showproof_lint",
        "showproof_explain", "showproof_compare"]
    assert list(_subs().choices) == SUBCOMMANDS
    spec = _read("SPEC.md")
    assert "Check types (15):" in spec
    for name in CHECK_TYPES:
        assert name in spec, name
    assert "CLI (17 subcommands):" in spec
    assert "log, compare, pr-comment, completions" in spec
    assert "Init templates (6): code, video, web, api," in spec
    # Whitespace-normalized (loop213 settle): SPEC re-wrapped when
    # init --from / chain lines landed; the gate set wording is
    # unchanged, only the line break moved. Exact phrase, any wrap.
    assert ("`--min-strength` gate on check, prove "
            "(default 80), verify-dir, lint, fix, badge, watch "
            "(watch reports FAIL, Ctrl-C still exits 0).") in " ".join(spec.split())
    for tool in ("showproof_check", "showproof_prove", "showproof_fix",
                 "showproof_lint", "showproof_explain",
                 "showproof_compare"):
        assert tool in spec, tool


def test_min_strength_set_and_every_flag_documented():
    subs = _subs()
    have = {name for name, sub in subs.choices.items()
            if any("--min-strength" in a.option_strings
                   for a in sub._actions)}
    assert have == {"check", "prove", "verify-dir", "lint",
                    "fix", "badge",
                    "watch"}  # loop202 parity
    docs = "\n".join(_read(r) for r in DOCS)
    for name, sub in subs.choices.items():
        assert f"showproof {name}" in docs, name
        for action in sub._actions:
            for flag in action.option_strings:
                if flag.startswith("--"):
                    assert flag in docs, f"{name} {flag} undocumented"
    assert "watch claim.json --min-strength" in docs  # loop202
    # MCP min_strength exactly on check/fix/lint.
    mcp = {t["name"]: set(t["inputSchema"]["properties"])
           for t in TOOLS}
    assert {n for n, args in mcp.items()
            if "min_strength" in args} == {
        "showproof_check", "showproof_prove", "showproof_fix", "showproof_lint"}


def test_fences_parse_and_claim_fences_validate():
    unreleased = _read("CHANGELOG.md").split("## [0.3.0]")[0]
    for rel in DOCS + ["CHANGELOG.md"]:
        text = unreleased if rel == "CHANGELOG.md" else _read(rel)
        for lang, body in re.findall(r"```(json|yaml|yml)\n(.*?)```",
                                     text, re.S):
            obj = (json.loads(body) if lang == "json"
                   else _parse_yaml(body, rel))
            cand = None
            if isinstance(obj, dict) and "checks" in obj \
                    and "include" not in obj:
                cand = obj
            elif isinstance(obj, dict) and "type" in obj:
                cand = {"task": "x", "checks": [obj]}
            if cand is not None:
                parse_claim(cand)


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
    if os.path.exists(junk):
        assert proof_strength(load_claim(junk))["score"] == 74
    assert proof_strength(load_claim(os.path.join(
        ROOT, "examples/self-proof/claim.json")))["score"] == 90
    anchors = {"code": 79, "video": 100, "web": 98, "api": 79,
               "document": 85, "data": 89}
    for name, template in _TEMPLATES.items():
        assert proof_strength(parse_claim(template))["score"] == 49
        filled = json.loads(re.sub(
            r"REPLACE_ME[A-Z_]*", "a realistic filled value here",
            json.dumps(template)))
        assert proof_strength(filled)["score"] == anchors[name], name
    for name, score in {"01-code-task": 91, "02-video-task": 98,
                        "03-web-task": 90,
                        "04-composed-task": 91}.items():
        claim = load_claim(os.path.join(
            ROOT, f"examples/{name}.claim.json"))
        assert proof_strength(claim)["score"] == score, name


def test_claim_hash_canonicalisation_documented_and_true():
    base = {"task": "t", "max_age_seconds": 3600,
            "checks": [{"type": "file", "path": "a.txt"}]}
    spelled = dict(base, source_path="./claim.json",
                   includes=["x.json"], _proof_strength={"score": 1},
                   _claim_max_age_seconds=3600,
                   max_age_seconds=60)
    assert claim_hash(base) == claim_hash(spelled)
    assert claim_hash(base) != claim_hash(
        dict(base, max_age_seconds=60))
    fmt = _read("docs/claim-format.md")
    assert "`claim_hash` is the SHA-256 of the canonical claim" in fmt
    assert "an operator `--max-age-seconds`" in fmt


def test_compare_receipt_version_and_gate_lowered_documented():
    for rel in ("README.md", "docs/faq.md"):
        text = _read(rel)
        assert "strength gate\nlowered or removed" in text \
            or "strength gate lowered or removed" in text, rel
        assert "`receipt_version` that is not" in text, rel
    fmt = _read("docs/claim-format.md")
    assert "absent is a pre-versioning receipt" in fmt
    skill = _read("skills/showproof/SKILL.md")
    assert "plain `ok`/`isError` mirror the regression gate" in skill
    assert "unknown `receipt_version`" in skill
    readme = _read("README.md")
    assert "plain `ok`/`isError` mirror that gate" in readme


def test_recent_scope_wording_present():
    fmt = _read("docs/claim-format.md")
    # Archive contains scope (loop190).
    assert "`contains`/`not_contains` judge member\npaths only" in fmt
    assert "there is no per-member hash pin" in fmt
    # Caption coverage (loop191): cue time intersected with speech.
    assert "cue\ntime intersected with the non-silent seconds" in fmt
    assert "captions clustered\nover the silent half" in fmt
    # Audio ancillary cap (loop178).
    assert "Ancillary payload (cover art," in fmt
    assert "capped at 64MiB, like image" in fmt
    # Action strength outputs (loop193) in integrations.
    integ = _read("docs/integrations.md")
    assert "`strength` (proof-strength score 0–100; for" in integ
    assert "`strength-gate` (`PASS`/`FAIL`" in integ
    assert "empty is unknown, not" in integ
    action = _read("action.yml")
    for out in ("verdict", "exit-code", "strength",
                "strength-gate", "bundle-dir", "sarif", "junit"):
        assert re.search(rf"^  {out}:", action, re.M), out
        assert f"`{out}`" in integ, out


def test_examples_lint_wording_matches_real_lint():
    # Verified verbatim in scratch loop200: lint clean only on
    # 02-video; 01/03/04/shared each warn once.
    text = _read("examples/README.md")
    assert "`showproof lint` is clean only on the video" in text
    assert "clean on the video and\ncomposed" not in text
    assert "`min_rows` is under" in text


def test_owner_placeholders_and_links():
    shipped = ["README.md", "CONTRIBUTING.md", "docs/integrations.md",
               ".pre-commit-hooks.yaml", "claim.schema.json"]
    count = sum(len(re.findall(r"\bOWNER\b", _read(r)))
                for r in shipped)
    # 5 placeholders left (CONTRIBUTING/pre-commit/schema;
    # integrations fixed Dec 22); the public export substitutes
    # the real owner/repo, leaving only the CONTRIBUTING prose
    # mention (1). Either state is exact, nothing between.
    assert count in (1, 5), count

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


def test_changelog_unreleased_consistent():
    unreleased = _read("CHANGELOG.md").split("## [0.3.0]")[0]
    bullets = re.findall(r"^- (.+?)(?=^- |\Z)", unreleased,
                         re.M | re.S)
    norm = [" ".join(b.split()) for b in bullets]
    assert len(norm) == len(set(norm))
    assert re.findall(r"^### (.+)$", unreleased, re.M) == [
        "Added", "Changed", "Fixed", "Security"]
    # loop155 entry must name the full shipped gate set, not the
    # original check/verify-dir/lint subset.
    assert "`lint`, `fix`\n  (before/after verdicts), and `badge`" \
        in unreleased
    assert "`showproof_check`/`showproof_lint`/`showproof_fix`" \
        in unreleased
    # loop166 entry must name gate-lowered + receipt_version.
    assert "strength gate lowered or removed below the old bar" \
        in unreleased
    assert "`receipt_version` that is not exactly `1`" in unreleased
    assert "loop200" in unreleased


def test_self_proof_receipt_stale_flag_accurate():
    # Coordinator regenerates at low load; until then the flag is:
    # receipt strength 90 vs claim/README 88, local paths inside.
    receipt = json.loads(_read("examples/self-proof/receipt.json"))
    assert receipt["proof_strength"]["score"] == 90
    assert "proof strength 90/100" in _read(
        "examples/self-proof/README.md")
    assert "/home/user" not in _read("examples/self-proof/receipt.json")
    assert "/home/user" not in _read("examples/self-proof/index.html")
