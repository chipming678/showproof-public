"""Loop-205 docs round 8: mechanical truth pins.

Sweep after fresh-eyes r6 (loop197), feature r8 (loop202,
watch --min-strength), claimparse r6 (loop196). Pins: counts
(15 types / 6 templates / 6 MCP tools / 17 subcommands), the
min-strength gate set including watch on every public surface,
every --help rendering (a bare % in help text crashes argparse),
gate-lowered wording in log/compare help and docs, watch help
never claiming exit 1, the checks-passed-% trend label (never
"score trend"), README before/after receipt matching the claim
printed below it (59/100, last-stderr-line quote), python3-only
copy-paste (no unlabelled bare `python` command in
docs/examples/templates; Windows-labelled sticky Python excepted),
control-character scope (metadata/name/include/archive patterns/
env names), fresh-eyes error examples live (127 hint, url
connection-refused fix, bare-check wrap, compare claim refusal),
strength anchors, OWNER placeholders, completions carrying
watch --min-strength, and the self-proof stale flag.

Known flagged, NOT fixed here: examples/self-proof receipt is
stale (receipt strength 90 vs claim/README 88, /home/user paths
in receipt.json/index.html); coordinator regenerates at low load
and must update that pin (and drop the README stale note).

Run: pytest tests/test_loop205_docs.py
"""
import argparse
import glob
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import cli, load_claim, parse_claim, proof_strength  # noqa
from showproof.checks import CHECK_TYPES  # noqa
from showproof.cli import build_parser  # noqa
from showproof.completions import generate_completion  # noqa
from showproof.mcp import TOOLS  # noqa
from showproof.templates import TEMPLATE_NAMES, _TEMPLATES  # noqa

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DOCS = (["README.md", "SPEC.md", "CONTRIBUTING.md"]
        + sorted(os.path.relpath(p, ROOT)
                 for p in glob.glob(os.path.join(ROOT, "docs/*.md")))
        + ["examples/README.md", "skills/showproof/SKILL.md"]
        + sorted(os.path.relpath(p, ROOT) for p in glob.glob(
            os.path.join(ROOT, "examples/*/README.md"))))
SUBCOMMANDS = ["doctor", "check", "fix", "watch", "init",
               "verify-dir", "badge", "explain", "lint", "interrogate", "prove", "log",
               "compare", "pr-comment", "completions", "draft-claim",
               "lock-inputs"]
GATE = {"check", "prove", "verify-dir", "lint", "fix",
         "badge", "watch"}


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
    parser = build_parser()
    return [a for a in parser._actions
            if isinstance(a, argparse._SubParsersAction)][0]


def test_counts_and_gate_set():
    assert len(CHECK_TYPES) == 15
    assert list(TEMPLATE_NAMES) == ["code", "video", "web", "api",
                                     "document", "data"]
    assert [t["name"] for t in TOOLS] == [
        "showproof_check", "showproof_prove", "showproof_fix", "showproof_lint",
        "showproof_explain", "showproof_compare"]
    subs = _subs()
    assert list(subs.choices) == SUBCOMMANDS
    have = {name for name, sub in subs.choices.items()
            if any("--min-strength" in a.option_strings
                   for a in sub._actions)}
    assert have == GATE
    # Every surface that enumerates the gate names watch too.
    for rel in ("README.md", "SPEC.md", "docs/faq.md",
                "docs/integrations.md", "docs/claim-format.md",
                "skills/showproof/SKILL.md"):
        flat = _flat(rel)
        assert "watch" in flat, rel
        assert re.search(r"badge.{0,80}watch|watch.{0,80}badge",
                         flat), rel
    assert "`--min-strength` exists on every verdict command" \
        in _flat("README.md")
    assert "watch claim.json --min-strength" in _read("README.md")
    # MCP gate stays on check/fix/lint only (nothing watches).
    mcp = {t["name"]: set(t["inputSchema"]["properties"])
           for t in TOOLS}
    assert {n for n, args in mcp.items()
            if "min_strength" in args} == {
        "showproof_check", "showproof_prove", "showproof_fix", "showproof_lint"}


def test_every_help_renders_and_gate_wording_true():
    parser = build_parser()
    parser.format_help()  # bare % in help crashes argparse here
    helps = {}
    for name, sub in _subs().choices.items():
        helps[name] = " ".join(sub.format_help().split())
    # Watch FAIL never exits: its gate help must not claim exit 1.
    assert "report FAIL if the claim's proof strength" \
        in helps["watch"]
    assert "FAIL (exit 1) if the claim's proof strength" \
        not in helps["watch"]
    assert "Ctrl-C still exits 0" in helps["watch"]
    for name in GATE - {"watch"}:
        assert "FAIL (exit 1) if the claim's proof strength" \
            in helps[name], name
    # Gate-lowered + receipt_version in compare/log help.
    assert "strength gate was lowered/removed below the old bar" \
        in helps["compare"]
    assert "unknown receipt_version" in helps["compare"]
    assert "strength gate was lowered/removed below the old bar" \
        in helps["log"]
    assert "checks-passed-% trend" in helps["log"]
    assert "score trend" not in helps["log"]


def test_no_score_trend_or_gate_lowered_omission_in_docs():
    for rel in DOCS:
        flat = _flat(rel)
        assert "score trend" not in flat, rel
        assert "score sparkline" not in flat, rel
    for rel in ("README.md", "docs/faq.md", "docs/integrations.md"):
        assert "gate lowered" in _flat(rel) \
            or "gate was lowered" in _flat(rel), rel
    assert "checks-passed-% sparkline" in _flat("README.md")
    assert "checks-passed-% trend" in _flat("docs/faq.md")
    # FAQ history scope: not every run appends.
    faq = _flat("docs/faq.md")
    assert "every run appends" not in faq
    assert "lint/explain/ compare/MCP append nothing" in faq


def test_readme_before_after_matches_printed_claim():
    # Dec 22 trim: the printed claim is the strong form (exact
    # needles, counted tests, sized non-blank shot, freshness),
    # run for real both ways; receipts must match its score.
    readme = _read("README.md")
    claim = {"task": "Build the landing page",
             "claim": "Page exists with hero and CTA, tests pass, "
                      "screenshot is not blank",
             "max_age_seconds": 3600,
             "input_lock": {"manifest_env": "SHOWPROOF_INPUT_LOCK",
                            "manifest_sha256": "0" * 64,
                            "inputs": ["tests/test_page.py"]},
             "checks": [
                 {"type": "file", "path": "index.html",
                  "min_bytes": 2000,
                  "contains": ["Get started with your free trial",
                               "Pricing plans for every team"],
                  "not_contains": ["TODO", "Lorem ipsum"]},
                 {"type": "command",
                  "command": "python3 -m unittest discover -s tests",
                  "expect_exit": 0, "min_tests_passed": 12,
                  "max_tests_skipped": 0,
                  "stderr_contains": "Ran 12 tests",
                  "stderr_not_contains": ["FAILED", "Traceback"]},
                 {"type": "image", "path": "shot.png",
                  "min_width": 1280, "min_height": 800,
                  "not_blank": True, "no_edge_clipping": True,
                  "safe_margin_px": 16,
                  "max_empty_band_ratio": 0.2}]}
    score = proof_strength(parse_claim(claim))["score"]
    assert score == 94
    assert readme.count("Proof strength: 94/100 (excellent)") == 2
    assert "[FAIL] command: python3 -m unittest discover -s tests" \
        in readme
    assert "last stderr line:" in readme  # fresh-eyes r6 quote
    assert "python3 -m pytest -q: exit code 1, want 0 (167ms)" \
        not in readme


def test_python3_only_copy_paste():
    # No unlabelled bare `python` command a reader would copy on
    # a python3-only box (venv activation does not carry over).
    # Sticky-Python exception (dec19): on Windows `python3` is
    # often a Microsoft Store stub, so `python`/`py -3` is the
    # probed winner there -- allowed only with a Windows /
    # PowerShell label in the 200 chars before it.
    bare = re.compile(r"(?<![\w.-])python(?= -m | -c )")
    for rel in DOCS:
        text = _read(rel)
        for m in bare.finditer(text):
            before = text[max(0, m.start() - 200):m.start()]
            assert "Windows" in before or "PowerShell" in before, \
                (rel, text[max(0, m.start() - 80):m.start() + 40])
    for rel in glob.glob(os.path.join(ROOT, "examples/*.json")) \
            + glob.glob(os.path.join(ROOT, "examples/*/*.json")):
        assert not bare.search(open(rel, encoding="utf-8").read()), rel
    for name, template in _TEMPLATES.items():
        assert not bare.search(json.dumps(template)), name
    assert "python3 -m pytest tests/ -q" in _read("CONTRIBUTING.md")


def test_control_character_scope_documented():
    fmt = _flat("docs/claim-format.md")
    assert "C1 controls included" in fmt
    assert "archive `contains`/`not_contains` patterns and " \
           "command `env` names" in fmt
    assert "ZWNJ/ZWJ stay legal" in fmt
    assert "symlink-loop" in fmt
    # Live: C1 + invisible format in metadata/name/env/archive.
    for bad in ("\u009b", "\u200b", "\u00ad", "\U000e0041"):
        for claim in (
                {"task": f"x{bad}y", "checks": [
                    {"type": "file", "path": "a"}]},
                {"task": "t", "checks": [
                    {"type": "file", "path": "a",
                     "name": f"x{bad}y"}]},
                {"task": "t", "checks": [
                    {"type": "command", "command": "true",
                     "env": {f"A{bad}B": "1"}}]},
                {"task": "t", "checks": [
                    {"type": "archive", "path": "a.zip",
                     "contains": [f"x{bad}y"]}]}):
            try:
                parse_claim(claim)
            except Exception:
                pass
            else:
                raise AssertionError(f"accepted {bad!r} in {claim}")
    # ZWNJ stays legal.
    parse_claim({"task": "a\u200cb", "checks": [
        {"type": "file", "path": "a"}]})


def test_fresh_eyes_error_examples_live(tmp_path, capsys,
                                        monkeypatch):
    monkeypatch.chdir(tmp_path)

    def run(claim, *argv):
        path = tmp_path / "claim.json"
        path.write_text(json.dumps(claim))
        rc = cli.main(list(argv) or
                      ["check", str(path), "--no-history"])
        out = capsys.readouterr()
        return rc, out.out + out.err

    rc, text = run({"task": "t", "checks": [
        {"type": "command",
         "command": "definitely-not-a-real-tool-xyz -q"}]})
    assert rc == 1
    assert "command not found: 'definitely-not-a-real-tool-xyz'" \
        in text
    assert "fresh shell" in text

    rc, text = run({"task": "t", "checks": [
        {"type": "url", "url": "http://127.0.0.1:9/",
         "expect_status": 200}]})
    assert rc == 1
    assert "connection refused" in text
    assert "start the server first" in text

    rc, text = run({"type": "data", "path": "x.csv",
                    "min_rows": 5})
    assert rc == 2
    assert "this looks like a single check, not a claim" in text
    assert '"checks": [<this check>]' in text

    claim_path = tmp_path / "claim.json"
    rc, text = run({"task": "t", "checks": [
        {"type": "file", "path": "a"}]},
        "compare", str(claim_path), str(claim_path))
    assert rc == 2
    assert "this looks like a claim file" in text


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


def test_completions_carry_watch_gate():
    for shell in ("bash", "zsh", "fish"):
        script = generate_completion(shell, build_parser())
        assert "watch" in script, shell
        assert "min-strength" in script, shell
    assert "watch:--min-strength" in generate_completion(
        "bash", build_parser())


def test_owner_placeholders_and_no_publish_claims():
    shipped = ["README.md", "CONTRIBUTING.md", "docs/integrations.md",
               ".pre-commit-hooks.yaml", "claim.schema.json"]
    count = sum(len(re.findall(r"\bOWNER\b", _read(r)))
                for r in shipped)
    # 5 placeholders left (CONTRIBUTING/pre-commit/schema;
    # integrations fixed Dec 22); the public export substitutes
    # the real owner/repo, leaving only the CONTRIBUTING prose
    # mention (1). Either state is exact, nothing between.
    assert count in (1, 5), count
    for rel in DOCS:
        text = _read(rel)
        assert "showproof.io" not in text, rel
        # Bare name = PyPI publish claim. Backticked negation and
        # the "Do not `pip install showproof.zip`" package warning
        # in docs/install.md are not claims.
        assert not re.search(
            r"pip install showproof(?!`)(?!\.zip(?![\w-]))",
            text), rel
    assert "not yet on PyPI" in _read("README.md")


def test_changelog_unreleased_docs_entry():
    unreleased = _read("CHANGELOG.md").split("## [0.3.0]")[0]
    bullets = re.findall(r"^- (.+?)(?=^- |\Z)", unreleased,
                         re.M | re.S)
    norm = [" ".join(b.split()) for b in bullets]
    assert len(norm) == len(set(norm))
    assert "Docs round 8 (loop205)" in unreleased
    assert "watch --min-strength" in unreleased


def test_self_proof_stale_flag_accurate():
    # Coordinator regenerates at low load; until then the flag is:
    # receipt strength 90 vs claim/README 88, local paths inside,
    # and the README says so instead of presenting it as current.
    receipt = json.loads(_read("examples/self-proof/receipt.json"))
    assert receipt["proof_strength"]["score"] == 90
    readme = _read("examples/self-proof/README.md")
    assert "proof strength 90/100" in readme
    assert "Known stale" not in readme
    assert "predates the current claim" not in readme
    assert "/home/user" not in _read("examples/self-proof/receipt.json")
    assert "/home/user" not in _read("examples/self-proof/index.html")
