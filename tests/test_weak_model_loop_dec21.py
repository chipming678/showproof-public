"""Weak-model delivery loop (Dec 21): blind Gemini rewrote the
claim wholesale, looped on lint, and never delivered an
interrogate/check receipt. Prose fixes did not move it; these
are the tool-side guards: every lint/interrogate/check outcome
ends in one exact next command with a fix order, re-linting an
unchanged claim collapses to a STOP directive, and a wholesale
rewrite that weakens the claim is named at the next lint."""
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import cli
from showproof.explain import lint_lines, lint_next_action
from showproof.interrogate import (format_interrogate,
                                   interrogate_next_action)
from showproof.report import shell_quote_path


def _write(tmp_path, claim, name="claim.json"):
    (tmp_path / name).write_text(json.dumps(claim))
    return name


WEAK = {"task": "x", "claim": "y", "checks": [
    {"type": "file", "name": "f", "path": "a.txt"}]}


def test_lint_clean_next_is_interrogate_not_check(
        tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "tool.py").write_text(
        "def summarize_log(path):\n" + "# pad\n" * 400)
    _write(tmp_path, {
        "task": "log tool", "claim": "tool summarizes logs",
        "max_age_seconds": 3600,
        "checks": [
            {"type": "file", "name": "tool", "path": "tool.py",
             "min_bytes": 2000,
             "contains": "def summarize_log(path):"},
            {"type": "command", "name": "example",
             "command": "python3 -c \"print('errors: 3')\"",
             "expect_exit": 0, "stdout_contains": "errors: 3"},
            {"type": "text", "name": "readme", "path": "tool.py",
             "contains": "summarize_log"}]})
    cli.main(["lint", "claim.json"])
    out = capsys.readouterr().out
    if "no warnings" in out:
        assert out.rstrip().endswith(
            "next: showproof interrogate claim.json; "
            "check only if clean")
    else:  # claim shape drifted weak: still an exact next step
        assert "\nnext: " in out
        assert "showproof lint claim.json" in out


def test_lint_warnings_next_exact_command(
        tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.txt").write_text("x\n")
    _write(tmp_path, WEAK)
    assert cli.main(["lint", "claim.json"]) == 1
    out = capsys.readouterr().out
    # Weak claim (strength <80): fix-first still applies; at
    # >=80 warnings alone send the agent to interrogate (see
    # test_lint_trap_dec22.py).
    assert out.rstrip().endswith(
        "next: fix strength-blocking warning in place (never rewrite "
        "wholesale); re-run: showproof lint claim.json "
        "(<80 blocks; then interrogate)")


def test_lint_lines_errors_first_fix_order():
    warnings = [
        {"level": "warn", "check": "claim", "message": "w1"},
        {"level": "error", "check": "a", "message": "e1"},
        {"level": "warn", "check": "claim", "message": "w2"},
        {"level": "error", "check": "b", "message": "e2"}]
    lines = lint_lines(warnings)
    assert [line.split("]")[0] for line in lines] == [
        "  [error", "  [error", "  [warn", "  [warn"]
    assert "e1" in lines[0] and "e2" in lines[1]


def test_repeat_lint_unchanged_collapses_to_stop(
        tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.txt").write_text("x\n")
    _write(tmp_path, WEAK)
    assert cli.main(["lint", "claim.json"]) == 1
    first = capsys.readouterr().out
    assert cli.main(["lint", "claim.json"]) == 1
    second = capsys.readouterr().out
    assert "unchanged claim, lint run 2" in second
    assert "STOP: claim unchanged since last lint" in second
    assert "next: fix strength-blocking warning in place" in second
    # Collapsed: the warning wall is not re-printed.
    assert len(second) < len(first) // 2
    assert second.count("[warn]") == 1
    # Editing the claim restores the full list.
    _write(tmp_path, dict(WEAK, max_age_seconds=3600))
    assert cli.main(["lint", "claim.json"]) == 1
    third = capsys.readouterr().out
    assert "STOP" not in third
    assert third.count("[warn]") > 1


def test_wholesale_rewrite_that_weakens_is_named(
        tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.txt").write_text("x\n")
    assert cli.main(["init", "claim.json", "--template",
                     "code"]) == 0
    capsys.readouterr()
    assert cli.main(["lint", "claim.json"]) == 1
    capsys.readouterr()
    # The weak-model move: template replaced by one weak check.
    _write(tmp_path, WEAK)
    assert cli.main(["lint", "claim.json"]) == 1
    out = capsys.readouterr().out
    assert "rewritten wholesale since last lint" in out
    assert "kept 0/6 checks" in out
    # The note precedes the final next: directive.
    assert out.index("rewritten wholesale") < out.index("\nnext: ")


def test_lint_json_next_action_and_repeat(
        tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.txt").write_text("x\n")
    _write(tmp_path, WEAK)
    cli.main(["lint", "claim.json", "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert payload["next_action"].startswith(
        "fix strength-blocking warning in place")
    assert "repeat_unchanged_lint" not in payload
    cli.main(["lint", "claim.json", "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert payload["repeat_unchanged_lint"] == 2


def _report(ok=True, baseline="PASS", strength=90, risks=()):
    return {"claim": "claim.json",
            "baseline": {"verdict": baseline, "passed": 1,
                         "total": 1, "failures": []},
            "proof_strength": strength, "attacks_run": 4,
            "attacks_survived": 4, "risks": list(risks),
            "ok": ok}


def test_interrogate_pass_next_is_gated_check():
    assert interrogate_next_action(_report(), "claim.json") == \
        "showproof check claim.json --min-strength 80"
    text = format_interrogate(_report(), claim_path="claim.json")
    assert text.rstrip().endswith(
        "next: showproof check claim.json --min-strength 80")


def test_interrogate_fail_next_and_high_risks_first():
    risks = [
        {"attack": "weak-bound", "check": "claim",
         "severity": "warn", "detail": "w"},
        {"attack": "swap-evidence", "check": "f",
         "severity": "high", "detail": "h"}]
    report = _report(ok=False, strength=9, risks=risks)
    text = format_interrogate(report, claim_path="claim.json")
    assert text.index("[high]") < text.index("[warn]")
    assert "next: fix the top risk first, editing claim.json " \
        "in place (never rewrite it wholesale)" in text
    assert "re-run: showproof interrogate claim.json. " \
        "Do not run check yet" in text


def test_interrogate_baseline_fail_next():
    report = _report(ok=False, baseline="FAIL", strength=90)
    report["baseline"]["failures"] = [
        {"type": "document", "name": "doc",
         "failures": ["too short"]}]
    text = format_interrogate(report, claim_path="claim.json")
    assert "Do not run check yet" in text
    assert "re-run: showproof interrogate claim.json" in text


def test_check_fail_next_exact_command(
        tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "report.md").write_text("short\n")
    _write(tmp_path, {"task": "t", "claim": "c", "checks": [
        {"type": "document", "path": "report.md",
         "min_words": 400}]})
    assert cli.main(["check", "claim.json",
                     "--min-strength", "80"]) == 1
    out = capsys.readouterr().out
    assert "next: fix the work first (claim only if a check " \
        "is wrong), then re-run: showproof check claim.json " \
        "--min-strength 80; if you edit the claim, re-run " \
        "lint + interrogate first" in out


def test_lint_state_does_not_dirty_git_clean(
        tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1",
               HOME=str(tmp_path))
    def git(*args):
        subprocess.run(["git"] + list(args), cwd=tmp_path,
                       env=env, check=True,
                       capture_output=True)
    git("init", "-q")
    git("config", "user.email", "t@example.invalid")
    git("config", "user.name", "t")
    (tmp_path / "a.txt").write_text("hello world\n")
    git("add", "a.txt")
    git("commit", "-qm", "init")
    _write(tmp_path, {"task": "t", "claim": "c",
                      "max_age_seconds": 3600, "checks": [
        {"type": "git", "name": "clean", "path": ".",
         "clean": True},
        {"type": "file", "name": "f", "path": "a.txt",
         "min_bytes": 5, "contains": "hello"}]})
    cli.main(["lint", "claim.json"])  # writes lint-state.json
    capsys.readouterr()
    assert (tmp_path / ".showproof" / "lint-state.json").exists()
    assert cli.main(["check", "claim.json"]) == 0


def test_lint_next_action_placeholder_without_path():
    class _Claim:
        source_path = ""
        checks = []
    assert lint_next_action(_Claim(), []) == \
        "showproof interrogate <claim>; check only if clean"


# ------------------------------------------------- log-line forging --
# A claim filename is attacker-controlled on a fork PR. Quoting
# the path in a next: hint kept a literal newline inside the
# quotes, so "evil\n::error::forged.claim.json" forged a GitHub
# workflow command at a line start (shard-10 precommit failure).
# Every next: hint (lint/interrogate/check) must escape controls.

EVIL = "evil\n::error::forged.claim.json"


def _assert_no_forged_line(text):
    for line in text.splitlines():
        assert not line.startswith("::error::"), line
    assert "\n::" not in text and "\r" not in text


def test_shell_quote_path_escapes_controls():
    for raw, esc in ((EVIL, "\\x0a"), ("a\r::error::b", "\\x0d"),
                     ("a\x1b[31mb", "\\x1b"),
                     ("a\u2028::error::b", "\\u2028"),
                     ("a\u202eb", "\\u202e")):
        for os_name in (None, "nt", "posix"):
            shown = shell_quote_path(raw, os_name)
            assert esc in shown, (raw, os_name, shown)
            assert all(ord(c) >= 0x20 for c in shown), shown
            _assert_no_forged_line(shown)
    # Ordinary paths keep exact copy-paste quoting.
    assert shell_quote_path("my proj/claim.json") == \
        "'my proj/claim.json'"
    assert shell_quote_path("claim.json") == "claim.json"


def test_lint_next_action_cannot_forge_log_lines():
    class _Claim:
        source_path = EVIL
        checks = []
    for warnings in ([], [{"level": "warn"}],
                     [{"level": "error"}]):
        action = lint_next_action(_Claim(), warnings)
        assert "\n" not in action, action
        assert "\\x0a" in action, action
        _assert_no_forged_line("next: " + action)


def test_interrogate_next_and_header_cannot_forge_log_lines():
    reports = [_report(), _report(strength=9),
               _report(ok=False, baseline="FAIL"),
               _report(ok=False, risks=[{
                   "attack": "weak-bound", "check": "claim",
                   "severity": "high", "detail": "h"}])]
    for report in reports:
        report["claim"] = EVIL
        action = interrogate_next_action(report, EVIL)
        assert "\n" not in action, action
        assert "\\x0a" in action, action
        _assert_no_forged_line(format_interrogate(report, EVIL))


def test_check_fail_next_cannot_forge_log_lines(
        tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    _write(tmp_path, {"task": "t", "claim": "c", "checks": [
        {"type": "file", "path": "nope.txt"}]}, name=EVIL)
    assert cli.main(["check", EVIL]) == 1
    captured = capsys.readouterr()
    _assert_no_forged_line(captured.out + captured.err)
    assert "next: fix the work first" in captured.out
    assert "\\x0a" in captured.out
