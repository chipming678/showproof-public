"""Loop-213 docs settle + fresh-eyes round 7.

Settle: test_loop200_docs::test_counts_and_spec pinned the SPEC
--min-strength sentence with an exact line break; SPEC re-wrapped
when init --from / chain lines landed (loop208), content
unchanged. Test was wrong (brittle wrap), SPEC was right; the pin
is now whitespace-normalized with the gate set exact.

Fresh-eyes journey: init code/web/video/data templates, lint +
explain them, FAIL a claim, fix the work, bundle, compare,
badge, log --trend, watch --min-strength, lint/explain gates.
Lies fixed: SKILL said the gate "exits 1" with watch in the list
(watch reports FAIL, Ctrl-C exits 0); bare `pip install .`
copy-paste in integrations/examples/SKILL (python3-only box:
`python3 -m pip`); explain called stdout_contains "output"
(stderr does not count, now named); claim/receipt not-found
errors named no fix (now: check path / init, bundle/receipt).

Counts: 15 types, 6 templates, 6 MCP tools, 17 subcommands,
gate check/verify-dir/lint/fix/badge/watch, MCP min_strength
check/fix/lint. Anchors exact. OWNER 13. Self-proof stale note
verified only, bundle NOT regenerated (quiesced-load item).

Run: pytest tests/test_loop213_docs.py
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import cli, load_claim, parse_claim, proof_strength  # noqa
from showproof.checks import CHECK_TYPES  # noqa
from showproof.cli import build_parser  # noqa
from showproof.explain import explain_claim  # noqa
from showproof.mcp import TOOLS  # noqa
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


def test_settle_spec_gate_sentence_any_wrap():
    spec = _flat("SPEC.md")
    assert ("`--min-strength` gate on check, prove "
            "(default 80), verify-dir, lint, fix, badge, watch "
            "(watch reports FAIL, Ctrl-C still exits 0).") in spec
    assert "Check types (15):" in spec
    assert "CLI (17 subcommands):" in spec
    assert "Init templates (6): code, video, web, api, " \
           "document, data" in spec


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


def test_skill_watch_gate_exception_and_python3_pip():
    skill = _flat("skills/showproof/SKILL.md")
    assert "(`watch` reports FAIL, keeps watching, Ctrl-C " \
           "exits 0)" in skill
    assert "python3 -m pip install ." in skill
    assert "python3 -m pip install ." in _read(
        "docs/integrations.md")
    assert "python3 -m pip install ." in _read("examples/README.md")
    for rel in ("skills/showproof/SKILL.md", "docs/integrations.md",
                "examples/README.md"):
        assert not re.search(r"(?<!-m )(?<![\w.-])pip install",
                             _read(rel)), rel


def test_explain_names_the_stream():
    claim = {"task": "t", "checks": [
        {"type": "command", "command": "python3 app.py",
         "stdout_contains": "READY", "stderr_contains": "warned",
         "stdout_not_contains": "Traceback",
         "stderr_not_contains": "deprecated"}]}
    entry = explain_claim(parse_claim(claim))["checks"][0]
    will = " | ".join(entry["will_verify"])
    could = " | ".join(entry["could_fail"])
    assert "its stdout contains 'READY'" in will
    assert "its stderr contains 'warned'" in will
    assert "stdout does not contain 'Traceback'" in will
    assert "stderr does not contain 'deprecated'" in will
    assert "stderr does not count" in could
    assert "stdout does not count" in could


def test_not_found_errors_name_the_fix(tmp_path, monkeypatch,
                                       capsys):
    monkeypatch.chdir(tmp_path)
    assert cli.main(["check", "nope.json"]) == 2
    err = capsys.readouterr().err
    assert "claim file not found (check the path, or write one " \
           "with `showproof init <path>`)" in err
    assert cli.main(["compare", "a", "b"]) == 2
    err = capsys.readouterr().err
    assert "receipt not found: a (pass a bundle directory or " \
           "receipt.json from `showproof check --bundle DIR`)" in err


def test_fresh_eyes_journey(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    for tmpl in ("code", "web", "video", "data"):
        path = f"{tmpl}.json"
        assert cli.main(["init", path, "--template", tmpl]) == 0
        out = capsys.readouterr().out
        assert "Replace every REPLACE_ME" in out
        assert cli.main(["lint", path]) == 1
        out = capsys.readouterr().out
        assert "REPLACE_ME placeholder" in out
        assert "replace it with real evidence" in out
        assert "49/100 (weak, capped" in out
        assert cli.main(["explain", path]) == 0
        out = capsys.readouterr().out
        assert "Nothing has been run yet" in out
        assert "Could fail if:" in out

    claim = {"task": "Built greeting module", "checks": [
        {"type": "file", "path": "greet.py", "min_bytes": 50,
         "contains": "def greet"},
        {"type": "command",
         "command": "python3 -c \"from greet import greet; "
                    "print(greet('Ada'))\"",
         "expect_exit": 0, "stdout_contains": "Hello, Ada!"}]}
    (tmp_path / "claim.json").write_text(json.dumps(claim))
    assert cli.main(["check", "claim.json",
                     "--bundle", "before/"]) == 1
    out = capsys.readouterr().out
    assert "Verdict: FAIL (0/2" in out
    assert "Fix the failing checks' work" in out
    (tmp_path / "greet.py").write_text(
        'def greet(name):\n    return f"Hello, {name}!"\n'
        "# padding padding padding padding padding\n")
    assert cli.main(["check", "claim.json",
                     "--bundle", "after/"]) == 0
    out = capsys.readouterr().out
    assert "Verdict: PASS (2/2" in out
    assert (tmp_path / "after" / "index.html").exists()
    assert (tmp_path / "after" / "receipt.json").exists()
    assert cli.main(["compare", "before/", "after/"]) == 0
    out = capsys.readouterr().out
    assert out.count("FIXED:") == 2
    assert cli.main(["badge", "claim.json", "-o",
                     "badge.svg"]) == 0
    capsys.readouterr()
    assert "PASS 2/2" in (tmp_path / "badge.svg").read_text()
    assert cli.main(["log", "--trend"]) == 0
    out = capsys.readouterr().out
    assert "checks passed %:" in out
    assert cli.main(["lint", "claim.json",
                     "--min-strength", "75"]) == 1
    out = capsys.readouterr().out
    assert "Strength gate: FAIL" in out
    assert "strengthen the claim past the gate" in out
    assert cli.main(["explain", "claim.json"]) == 0
    out = capsys.readouterr().out
    assert "its stdout contains 'Hello, Ada!'" in out


def test_watch_min_strength_reports_fail_exits_zero(tmp_path):
    claim = {"task": "t", "checks": [
        {"type": "file", "path": "a.txt", "min_bytes": 5,
         "contains": "hello world this is real content"}]}
    (tmp_path / "claim.json").write_text(json.dumps(claim))
    (tmp_path / "a.txt").write_text("hello world this is real content")
    env = dict(os.environ, PYTHONPATH=os.path.join(ROOT, "src"))
    proc = subprocess.Popen(
        [sys.executable, "-m", "showproof", "watch", "claim.json",
         "--min-strength", "99", "--interval", "0.2",
         "--no-history"],
        cwd=tmp_path, env=env, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True)
    try:
        time.sleep(2.5)
        proc.terminate()
        out, _ = proc.communicate(timeout=10)
    finally:
        if proc.poll() is None:
            proc.kill()
    assert proc.returncode == 0
    assert "--min-strength 99 gate" in out
    assert "Verdict: FAIL (1/1 checks passed" in out
    assert "proof is too weak for the gate" in out
    assert "Stopped watching." in out


def test_anchors_owner_and_self_proof_stale_note():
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
    assert "/home/user" not in _read("examples/self-proof/receipt.json")
    assert "/home/user" not in _read("examples/self-proof/index.html")


def test_changelog_entry():
    unreleased = _read("CHANGELOG.md").split("## [0.3.0]")[0]
    assert "Docs settle + fresh-eyes round 7 (loop213)" in unreleased
    bullets = re.findall(r"^- (.+?)(?=^- |\Z)", unreleased,
                         re.M | re.S)
    norm = [" ".join(b.split()) for b in bullets]
    assert len(norm) == len(set(norm))
