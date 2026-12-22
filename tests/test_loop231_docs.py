"""Loop-231 docs round 9.

Audit after doctor --claim (loop221), watch --min-strength,
compare gates, secrets/PII masking (loop222), evidence echo
bounds (loop212). Lies fixed: README doctor required list
omitted ffmpeg-for-image/screenshot/diff, ffprobe-for-AVIF/HEIF
and the vendored slopgone row; README said ffmpeg used "if
present" and its install block used bare pip; README
lint/explain redaction sentence predated PII/split masking and
never mentioned the 4096 echo bound; FAQ had no doctor --claim;
SKILL implied MCP min_strength everywhere and compare gate
summary omitted gate-lowered; CLI help doctor exit line missed
broken-degraded blocking, compare gate help omitted stripped
strength / missing-or-future checked_at, lint gate help claimed
checks pass and a receipt records it.

Counts: 15 types, 6 templates, 6 MCP tools, 17 subcommands,
gate check/verify-dir/lint/fix/badge/watch, MCP min_strength
check/fix/lint. Anchors exact. OWNER 13. Self-proof stale note
verified only, bundle NOT regenerated (quiesced-load item).

Run: pytest tests/test_loop231_docs.py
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
from showproof.doctor import claim_preflight, claim_tool_needs, ToolStatus  # noqa
from showproof.explain import explain_claim  # noqa
from showproof.mcp import TOOLS  # noqa
from showproof.report import MAX_ECHO_CHARS, redact_text, summarize  # noqa
from showproof.templates import TEMPLATE_NAMES, _TEMPLATES  # noqa

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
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
    return [a for a in build_parser()._actions
            if isinstance(a, argparse._SubParsersAction)][0]


def _help(name):
    return " ".join(_subs().choices[name].format_help().split())


def test_counts_gate_and_mcp_gate():
    assert len(CHECK_TYPES) == 15
    assert list(TEMPLATE_NAMES) == ["code", "video", "web", "api",
                                     "document", "data"]
    assert [t["name"] for t in TOOLS] == [
        "showproof_check", "showproof_prove", "showproof_fix", "showproof_lint",
        "showproof_explain", "showproof_compare"]
    subs = _subs()
    assert list(subs.choices) == SUBCOMMANDS
    have = {n for n, s in subs.choices.items()
            if any("--min-strength" in a.option_strings
                   for a in s._actions)}
    assert have == GATE
    mcp = {t["name"]: set(t["inputSchema"]["properties"])
           for t in TOOLS}
    assert {n for n, a in mcp.items() if "min_strength" in a} == {
        "showproof_check", "showproof_prove", "showproof_fix", "showproof_lint"}
    spec = _flat("SPEC.md")
    assert "Check types (15):" in spec
    assert "CLI (17 subcommands):" in spec
    assert "Init templates (6): code, video, web, api, " \
           "document, data" in spec
    assert ("`--min-strength` gate on check, prove "
            "(default 80), verify-dir, lint, fix, badge, watch "
            "(watch reports FAIL, Ctrl-C still exits 0).") in spec


def test_doctor_claim_needs_matrix_matches_code():
    def needs(check):
        return claim_tool_needs([check])
    assert needs({"type": "file", "path": "a"})["required"] == \
        ["python"]
    for check in ({"type": "image", "path": "a.png"},
                  {"type": "screenshot", "path": "a.png"},
                  {"type": "diff", "before": "a.png",
                   "after": "b.png"}):
        assert needs(check)["required"] == ["python", "ffmpeg"]
    assert needs({"type": "image", "path": "a.avif"})["required"] \
        == ["python", "ffmpeg", "ffprobe"]
    assert needs({"type": "screenshot",
                  "url": "http://x"})["required"] == \
        ["python", "ffmpeg", "chromium"]
    own = needs({"type": "screenshot", "url": "http://x",
                 "chromium_path": "/opt/chrome"})
    assert "chromium" not in own["required"]
    assert any("not probed" in n for n in own["notes"])
    assert needs({"type": "video-score",
                  "path": "a.mp4"})["required"] == \
        ["python", "ffmpeg", "ffprobe", "slopgone"]
    pdf = needs({"type": "document", "path": "a.pdf"})
    assert pdf["required"] == ["python"]
    assert pdf["degraded"] == ["pdftotext"]
    assert pdf["blocking_if_broken"] == ["pdftotext"]
    bounded = needs({"type": "document", "path": "a.pdf",
                     "min_pages": 2})
    assert bounded["required"] == ["python"]  # pdfinfo degraded (loop304)
    assert bounded["degraded"] == ["pdftotext", "pdfinfo"]
    cmd = needs({"type": "command", "command": "true"})
    assert cmd["required"] == ["python"]
    assert any("not probed" in n for n in cmd["notes"])


def test_doctor_claim_degraded_semantics():
    needs = claim_tool_needs([{"type": "document",
                               "path": "a.pdf"}])

    def results(pdftotext):
        return [ToolStatus("python", ok=True, core=True,
                           detail="ok"),
                pdftotext]
    missing = ToolStatus("pdftotext", ok=False, core=False,
                         detail="missing")
    broken = ToolStatus("pdftotext", ok=False, core=False,
                        detail="broken: exits 1")
    # Degraded-missing: ready, named; strict fails on it.
    verdict = claim_preflight(results(missing), needs)
    assert verdict["ready"] is True
    assert verdict["degraded_missing"] == ["pdftotext"]
    assert claim_preflight(results(missing), needs,
                           strict=True)["ready"] is False
    # Present-but-broken degraded blocks even without --strict.
    verdict = claim_preflight(results(broken), needs)
    assert verdict["ready"] is False
    assert verdict["blocking"] == ["pdftotext"]


def test_doctor_claim_docs_complete():
    # Dec 22 trim: preflight detail lives in docs/reference.md;
    # README keeps the command and the anchor link to it.
    readme = _flat("README.md")
    assert "showproof doctor --claim claim.json" in readme
    assert "docs/reference.md#doctor-and-claim-preflight" in readme
    ref = _flat("docs/reference.md")
    assert "ffmpeg for the image/screenshot/diff blank/decode " \
           "gate" in ref
    assert "ffprobe for dimensions of image formats without" in ref
    assert "ffmpeg/ffprobe for video/audio/video-score" in ref
    assert "vendored engine, no separate install needed" in ref
    faq = _flat("docs/faq.md")
    assert "showproof doctor --claim claim.json" in faq
    assert "ffmpeg for image/screenshot/ diff blank " \
           "detection" in faq
    assert "present-but-broken pdftotext still blocks" in faq
    assert "degraded-missing exits 0 named" in faq
    skill = _flat("skills/showproof/SKILL.md")
    assert "ffmpeg for image/screenshot/diff blank detection" \
        in skill
    assert "present-but-broken pdftotext blocks" in skill
    help_text = _help("doctor")
    assert "present-but-broken degraded tool blocks" in help_text
    assert "degraded-missing is named, still 0" in help_text
    assert "named not probed, never verified" in help_text


def test_readme_install_python3_only_and_ffmpeg_required():
    readme = _read("README.md")
    assert "python3 -m pip install ." in readme
    assert 'python3 -m pip install ".[yaml]"' in readme
    # Bare pip only inside prose about PyPI/venv, never a
    # copy-paste line starting a code-block command.
    for line in readme.splitlines():
        assert not re.match(r"^pip install", line), line
    flat = _flat("README.md")
    assert "require `ffmpeg`/`ffprobe` and FAIL without them" \
        in flat
    assert "use `ffmpeg`/`ffprobe` if present" not in flat


def test_watch_and_lint_gate_help_honest():
    watch = _help("watch")
    assert "watching continues and a weak PASS reports FAIL" \
        in watch
    assert "Ctrl-C still exits 0" in watch
    assert "a FAIL verdict, gate included, does not exit" in watch
    lint = _help("lint")
    assert "the report records the gate" in lint
    assert "even when every check passes" not in lint
    assert "the receipt records the gate" not in lint
    assert "lint still runs nothing" in lint
    # Verdict commands keep the receipt wording.
    assert "the receipt records the gate" in _help("check")


def test_compare_gate_help_and_skill_complete():
    compare = _help("compare")
    for phrase in ("strength gate was lowered/removed below "
                   "the old bar",
                   "proof strength stripped from the new receipt",
                   "stamped in the future",
                   "no parseable checked_at",
                   "missing claim hash",
                   "unknown receipt_version"):
        assert phrase in compare, phrase
    skill = _flat("skills/showproof/SKILL.md")
    assert "strength-gate-lowered-or-removed" in skill
    assert "stripped strength, or swapped/missing/future " \
           "timestamps" in skill
    assert "MCP `min_strength` on `showproof_check`/" \
           "`showproof_prove`/`showproof_fix`/" \
           "`showproof_lint` only" in skill
    readme = _flat("README.md")
    assert "strength gate lowered or removed below the old bar" \
        in readme


def test_secrets_pii_masking_docs_and_behaviour():
    ref = _flat("docs/reference.md")  # moved by Dec 22 trim
    assert "known-token-shaped secrets and PII shapes " \
           "(SSN/card/email/IBAN)" in ref
    assert "split or respelled spellings included" in ref
    for rel in ("SECURITY.md", "skills/showproof/SKILL.md"):
        flat = _flat(rel)
        assert "SSN" in flat and "IBAN" in flat, rel
    masked = redact_text("api_key=" + "super" + "secret123")
    assert masked.startswith("api_key=")
    assert "supersecret123" not in masked
    assert "ada@example.com" not in redact_text(
        "mail ada@example.com end")
    assert "123-45-6789" not in redact_text("ssn 123-45-6789")
    # Invisible-split token masks as the token it renders as.
    assert "live-" not in redact_text(
        "sk-​live-abcdefghijklmnop")
    claim = {"task": "t", "checks": [
        {"type": "text", "path": "a.txt",
         "contains": "ada@example.com"}]}
    dumped = json.dumps(explain_claim(parse_claim(claim)))
    assert "ada@example.com" not in dumped


def test_evidence_echo_bound_docs_and_behaviour():
    assert MAX_ECHO_CHARS == 4096
    for rel in ("docs/reference.md", "docs/integrations.md",
                "skills/showproof/SKILL.md"):
        flat = _flat(rel)
        assert "4096" in flat, rel
        assert "[truncated, N chars total, sha256:…]" in flat, rel
    long = "x" * 5000
    summary = summarize(
        {"task": "t", "checks": [{"type": "file", "path": long}]},
        [{"type": "file", "name": long, "status": "fail",
          "detail": long, "evidence": {"path": long}}])
    dumped = json.dumps(summary)
    assert "truncated, 5000 chars total" in dumped
    assert long not in dumped


def test_action_precommit_mcp_gate_surfaces():
    action = _read("action.yml")
    assert "min-strength:" in action
    assert "--min-strength=$MIN_STRENGTH" in action
    hooks = _read(".pre-commit-hooks.yaml")
    assert "id: showproof-check" in hooks
    assert "id: showproof-lint" in hooks
    integrations = _flat("docs/integrations.md")
    assert "`--min-strength N` — proof-strength gate (0–100) " \
           "on `check`, `prove` (default 80), `verify-dir`, " \
           "`lint`, `fix`, `badge`, and `watch`" in integrations
    # No doctor surface in Action/pre-commit/MCP: none run it.
    assert "doctor --claim" not in action
    assert "doctor --claim" not in hooks
    assert all("doctor" not in t["name"] for t in TOOLS)


def test_completions_carry_claim_and_gate_flags():
    from showproof.completions import generate_completion
    for shell in ("bash", "zsh", "fish"):
        script = generate_completion(shell, build_parser())
        assert "--claim" in script, shell
        assert "--min-strength" in script, shell


def test_anchors_owner_and_self_proof_stale_note():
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
    for name, template in _TEMPLATES.items():
        assert proof_strength(parse_claim(template))["score"] == 49
        filled = json.loads(re.sub(
            r"REPLACE_ME[A-Z_]*", "a realistic filled value here",
            json.dumps(template)))
        assert proof_strength(filled)["score"] == anchors[name], name
    shipped = ["README.md", "CONTRIBUTING.md",
               "docs/integrations.md", ".pre-commit-hooks.yaml",
               "claim.schema.json"]
    # 5 left Dec 22 (integrations fixed), 1 after export.
    assert sum(len(re.findall(r"\bOWNER\b", _read(r)))
               for r in shipped) in (1, 5)
    # Stale note accurate; bundle deliberately not regenerated.
    receipt = json.loads(_read("examples/self-proof/receipt.json"))
    assert receipt["proof_strength"]["score"] == 90
    assert proof_strength(load_claim(os.path.join(
        ROOT, "examples/self-proof/claim.json")))["score"] == 90
    readme = _read("examples/self-proof/README.md")
    assert "Known stale" not in readme
    assert "predates the current claim" not in readme


def test_changelog_entry():
    unreleased = _read("CHANGELOG.md").split("## [0.3.0]")[0]
    assert "Docs round 9 (loop231)" in unreleased
    bullets = re.findall(r"^- (.+?)(?=^- |\Z)", unreleased,
                         re.M | re.S)
    norm = [" ".join(b.split()) for b in bullets]
    assert len(norm) == len(set(norm))
