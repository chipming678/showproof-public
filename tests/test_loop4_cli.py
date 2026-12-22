"""Loop-4: CLI UX adversarial sweep.

Every subcommand probed with flag combos, missing/extra args,
conflicting output formats, non-finite numbers, empty-string flag
values, unicode/surrogate text, ascii terminals, unwritable output
paths, and a closed stdout pipe. Bugs found and fixed in cli.py:

- OSError on --bundle/--junit/badge -o/init/verify-dir/
  $GITHUB_STEP_SUMMARY escaped as a traceback with exit 1, which
  reads as "claim FAILed" instead of the documented exit 2.
- --json + --markdown (or + --github-summary with the env var
  unset) glued two documents onto stdout: invalid JSON, produced
  only AFTER the checks and their side effects had run.
- --max-age-seconds nan/inf/negative FAILed the claim instead of
  being a usage error; watch --interval nan crashed the loop and
  inf overflowed it; log -n -5 silently showed ALL history;
  --jobs 100000 would spawn that many threads (MCP caps at 64).
- Empty-string flag values (--bundle=, -o "", --history-file=)
  were falsy and silently ignored / redirected to defaults.
- verify-dir had no --json, and its [ERROR] lines polluted the
  markdown receipt on stdout.
- A task string the terminal cannot encode (ascii locale)
  crashed a PASS into exit 2. (A lone surrogate from JSON
  "\\ud800" is now rejected at claim load by strict JSON --
  loop59 -- with a loud exit 2; see the surrogate test below.)
- init refused nested paths every other writer creates; fix
  silently ignored an explicit --bundle on an unchanged claim;
  log --history-file <typo> printed [] with exit 0; badge --label
  with control characters produced not-well-formed SVG; a closed
  stdout pipe produced a BrokenPipeError traceback.

Run: pytest tests/test_loop4_cli.py
"""
import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import cli

SRC = os.path.join(os.path.dirname(__file__), "..", "src")


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SHOWPROOF_NO_HISTORY", "1")
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    (tmp_path / "ev.txt").write_text("hello " + "x" * 200,
                                     encoding="utf-8")
    _claim(tmp_path, "good.claim.json",
           {"task": "Täst 🌍 done", "checks": [
               {"type": "file", "path": "ev.txt", "min_bytes": 10,
                "contains": "hello"}]})
    _claim(tmp_path, "bad.claim.json",
           {"task": "bad", "checks": [
               {"type": "file", "path": "nope.txt"}]})


def _claim(tmp_path, name, data):
    path = tmp_path / name
    path.write_text(json.dumps(data, ensure_ascii=False),
                    encoding="utf-8")
    return str(path)


def run(capsys, argv):
    """cli.main in-process; argparse errors surface as SystemExit."""
    try:
        code = cli.main(argv)
    except SystemExit as exc:
        code = exc.code
    out, err = capsys.readouterr()
    assert "Traceback" not in err, err
    return code, out, err


def _side_effect_claim(tmp_path):
    return _claim(tmp_path, "side.claim.json",
                  {"task": "side", "checks": [
                      {"type": "command",
                       "command": "touch SIDE_EFFECT_RAN"}]})


# ------------------------------------------------- output conflicts --

@pytest.mark.parametrize("flags", [
    ["--json", "--markdown"],
    ["--json", "--github-summary"],      # env unset: summary -> stdout
    ["--markdown", "--github-summary"],
])
def test_check_conflicting_stdout_formats_rejected_before_running(
        tmp_path, capsys, flags):
    claim = _side_effect_claim(tmp_path)
    code, out, err = run(capsys, ["check", claim, *flags])
    assert code == 2
    assert out == ""
    assert "error:" in err
    # Usage errors must not execute the claim's commands first.
    assert not (tmp_path / "SIDE_EFFECT_RAN").exists()


def test_check_json_plus_github_summary_ok_when_env_set(
        tmp_path, capsys, monkeypatch):
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    code, out, _ = run(capsys, ["check", "good.claim.json", "--json",
                                "--github-summary"])
    assert code == 0
    assert json.loads(out)["verdict"] == "PASS"   # stdout stays pure
    assert "PASS" in summary.read_text(encoding="utf-8")


def test_verify_dir_json_is_pure_and_includes_errored_claims(
        tmp_path, capsys):
    claims = tmp_path / "claims"
    claims.mkdir()
    (claims / "a.claim.json").write_text(json.dumps(
        {"task": "a", "checks": [{"type": "file", "path": "../ev.txt"}]}),
        encoding="utf-8")
    (claims / "b.claim.json").write_text("not json", encoding="utf-8")
    code, out, err = run(capsys, ["verify-dir", str(claims), "--json",
                                  "--bundle", str(tmp_path / "bundle"),
                                  "--junit", str(tmp_path / "j.xml")])
    assert code == 2                       # a claim failed to load
    report = json.loads(out)               # nothing glued onto stdout
    assert report["verdict"] == "FAIL"
    names = [c["name"] for c in report["checks"]]
    assert any("b.claim.json" in n and "failed to load" in n
               for n in names), names
    assert "[ERROR] " in err and "b.claim.json: " in err  # human line


def test_verify_dir_markdown_not_polluted_by_error_lines(
        tmp_path, capsys):
    claims = tmp_path / "claims"
    claims.mkdir()
    (claims / "b.claim.json").write_text("not json", encoding="utf-8")
    code, out, err = run(capsys, ["verify-dir", str(claims),
                                  "--markdown"])
    assert code == 2
    assert out.startswith("## ")
    assert "[ERROR]" not in out
    assert "[ERROR] " in err and "b.claim.json: " in err


@pytest.mark.parametrize("flags", [["--json", "--markdown"],
                                   ["--json", "--github-summary"]])
def test_verify_dir_conflicting_formats_rejected(tmp_path, capsys, flags):
    code, out, _ = run(capsys, ["verify-dir", ".", *flags])
    assert code == 2
    assert out == ""


# ------------------------------------------------------- OSError = 2 --

@pytest.mark.parametrize("argv", [
    ["check", "good.claim.json", "--bundle", "ev.txt"],       # file
    ["check", "good.claim.json", "--junit", "."],             # dir
    ["check", "good.claim.json", "--junit", "ev.txt/x.xml"],  # parent=file
    ["badge", "good.claim.json", "-o", "."],
    ["badge", "good.claim.json", "-o", "ev.txt/x.svg"],
    ["init", ".", "--force"],
    ["verify-dir", "ev.txt"],                                 # not a dir
    ["verify-dir", "missing-dir"],
])
def test_unwritable_paths_are_exit_2_not_traceback(capsys, argv):
    code, _, err = run(capsys, argv)
    assert code == 2
    assert "error:" in err


def test_github_summary_env_pointing_at_dir_is_exit_2(
        capsys, monkeypatch):
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", ".")
    code, _, err = run(capsys, ["check", "good.claim.json",
                                "--github-summary"])
    assert code == 2
    assert "error:" in err


# -------------------------------------------------------- validators --

@pytest.mark.parametrize("argv", [
    ["check", "good.claim.json", "--max-age-seconds", "nan"],
    ["check", "good.claim.json", "--max-age-seconds", "inf"],
    ["check", "good.claim.json", "--max-age-seconds", "-1"],
    ["badge", "good.claim.json", "--max-age-seconds", "nan"],
    ["verify-dir", ".", "--max-age-seconds", "-5"],
    ["watch", "good.claim.json", "--max-age-seconds", "inf"],
    ["watch", "good.claim.json", "--interval", "nan"],
    ["watch", "good.claim.json", "--interval", "inf"],
    ["watch", "good.claim.json", "--interval", "0"],
    ["watch", "good.claim.json", "--interval", "-1"],
    ["check", "good.claim.json", "--jobs", "0"],
    ["check", "good.claim.json", "--jobs", "65"],
    ["check", "good.claim.json", "--jobs", "100000"],
    ["check", "good.claim.json", "--jobs", "1.5"],
    ["log", "-n", "-5"],
    ["log", "--limit", "-1"],
])
def test_non_finite_and_out_of_range_numbers_are_usage_errors(
        capsys, argv):
    code, out, _ = run(capsys, argv)
    assert code == 2
    assert out == ""


def test_boundary_numbers_still_work(capsys):
    code, out, _ = run(capsys, ["check", "good.claim.json", "--jobs",
                                "64", "--max-age-seconds", "3600",
                                "--json"])
    assert code == 0
    assert json.loads(out)["verdict"] == "PASS"


@pytest.mark.parametrize("argv", [
    ["check", "good.claim.json", "--bundle="],
    ["check", "good.claim.json", "--junit="],
    ["check", "good.claim.json", "--history-file="],
    ["badge", "good.claim.json", "-o", ""],
    ["check", ""],
    ["init", ""],
    ["log", "--history-file="],
    ["verify-dir", ""],
])
def test_empty_string_flag_values_rejected_not_ignored(capsys, argv):
    code, _, err = run(capsys, argv)
    assert code == 2
    assert "must not be empty" in err


# ------------------------------------------------------------ unicode --

def test_surrogate_task_rejected_loudly_at_load(tmp_path, capsys):
    # Contract changed with strict claim JSON (loop59): a lone
    # surrogate in a JSON claim file is not valid Unicode text,
    # so loading rejects it with a ClaimError (exit 2) instead
    # of sanitizing it into a PASS. Inline parse_claim rejects
    # surrogates too; only legacy/direct report+history data is
    # sanitized downstream. The rejection must be loud and
    # identical across subcommands, never a traceback or a
    # verdict computed from text other consumers cannot read.
    (tmp_path / "surr.claim.json").write_text(
        '{"task": "\\ud800 lone", "checks": '
        '[{"type": "file", "path": "ev.txt"}]}', encoding="utf-8")
    for argv in (["check", "surr.claim.json"],
                 ["explain", "surr.claim.json"],
                 ["check", "surr.claim.json", "--json"],
                 ["badge", "surr.claim.json"]):
        code, out, err = run(capsys, argv)
        assert code == 2, argv
        assert out == "", argv
        assert "error: surr.claim.json: lone surrogate in " \
               "claim JSON string; not valid Unicode text" \
            in err, argv


def test_unicode_claim_filename_and_task(tmp_path, capsys):
    name = "prüf 🌍 claim.claim.json"
    _claim(tmp_path, name,
           {"task": "🌍", "checks": [{"type": "file", "path": "ev.txt"}]})
    code, out, _ = run(capsys, ["check", name, "--json"])
    assert code == 0
    assert json.loads(out)["verdict"] == "PASS"


def test_ascii_terminal_does_not_crash_pass(tmp_path):
    env = {**os.environ, "PYTHONPATH": SRC, "PYTHONIOENCODING": "ascii",
           "SHOWPROOF_NO_HISTORY": "1"}
    proc = subprocess.run(
        [sys.executable, "-m", "showproof", "check", "good.claim.json"],
        cwd=tmp_path, env=env, capture_output=True, text=True,
        timeout=30)
    assert proc.returncode == 0, proc.stderr
    assert "Verdict: PASS" in proc.stdout


# ------------------------------------------------------ init / fix / log --

def test_init_creates_parent_dirs(tmp_path, capsys):
    code, out, _ = run(capsys, ["init", "sub/dir/claim.json"])
    assert code == 0
    assert (tmp_path / "sub/dir/claim.json").is_file()
    code, _, err = run(capsys, ["init", "sub/dir/claim.json"])
    assert code == 2 and "already exists" in err


def test_fix_bundle_on_unchanged_claim_says_not_written(
        tmp_path, capsys):
    code, out, _ = run(capsys, ["fix", "good.claim.json", "--bundle",
                                str(tmp_path / "bundle")])
    assert code == 0
    assert "not written" in out
    assert not (tmp_path / "bundle").exists()


def test_log_explicit_missing_history_file_is_error(capsys):
    code, out, err = run(capsys, ["log", "--history-file", "typo.jsonl",
                                  "--json"])
    assert code == 2
    assert out == ""
    assert "history file not found" in err
    # Default path missing still means "no history yet".
    code, out, _ = run(capsys, ["log", "--json"])
    assert code == 0
    assert json.loads(out) == []


def test_log_limit_zero_is_honest(tmp_path, capsys):
    hist = tmp_path / "hist.jsonl"
    hist.write_text(json.dumps(
        {"task": "a", "verdict": "PASS", "passed": 1, "total": 1,
         "checked_at": "t"}) + "\n", encoding="utf-8")
    code, out, _ = run(capsys, ["log", "--history-file", str(hist),
                                "-n", "0"])
    assert code == 0
    assert "0 entries" in out
    code, out, _ = run(capsys, ["log", "--history-file", str(hist),
                                "-n", "1", "--json"])
    assert code == 0
    assert len(json.loads(out)) == 1


# --------------------------------------------------------------- badge --

def test_badge_label_control_chars_rejected_before_running(
        tmp_path, capsys):
    claim = _side_effect_claim(tmp_path)
    code, _, err = run(capsys, ["badge", claim, "--label", "a\x01b"])
    assert code == 2
    assert "control characters" in err
    assert not (tmp_path / "SIDE_EFFECT_RAN").exists()


def test_badge_label_unicode_and_markup_is_valid_svg(capsys):
    code, out, _ = run(capsys, ["badge", "good.claim.json", "--label",
                                "<proof> & 🌍"])
    assert code == 0
    ET.fromstring(out)                    # well-formed XML
    assert "<proof>" not in out           # escaped, not injected


@pytest.mark.parametrize("argv", [
    # Label at the 1000-char cap (loop56): the SVG is small
    # enough to sit in stdout's buffer, so this also pins that
    # main() flushes inside its BrokenPipe guard instead of
    # dying at interpreter shutdown with exit 120.
    ["badge", "good.claim.json", "--label", "x" * 1000],
    ["check", "good.claim.json"],
    ["--help"],
])
def test_broken_pipe_is_quiet_141(tmp_path, argv):
    env = {**os.environ, "PYTHONPATH": SRC,
           "SHOWPROOF_NO_HISTORY": "1"}
    proc = subprocess.Popen(
        [sys.executable, "-m", "showproof", *argv],
        cwd=tmp_path, env=env, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, text=True)
    proc.stdout.close()
    err = proc.stderr.read()
    assert proc.wait(timeout=30) == 141
    assert "Traceback" not in err
    assert "Exception ignored" not in err
    assert "BrokenPipeError" not in err


# ------------------------------------------------- help / json matrix --

@pytest.mark.parametrize("argv,expected", [
    ([], 2), (["--help"], 0), (["--version"], 0), (["bogus"], 2),
    (["check"], 2), (["check", "a", "b"], 2),
    (["check", "--bogus", "x"], 2), (["doctor", "extra"], 2),
    (["fix"], 2), (["watch"], 2), (["explain"], 2), (["lint"], 2),
    (["badge"], 2), (["verify-dir"], 2), (["completions"], 2),
    (["completions", "BASH"], 2), (["init", "a.json", "b.json"], 2),
    (["init", "t.json", "--template", "CODE"], 2),
])
def test_missing_and_unknown_args_exit_codes(capsys, argv, expected):
    code, _, _ = run(capsys, argv)
    assert code == expected


@pytest.mark.parametrize("sub", ["doctor", "check", "fix", "watch",
                                 "init", "verify-dir", "badge",
                                 "explain", "lint", "interrogate", "prove", "log",
                                 "compare", "pr-comment", "completions", "draft-claim", "lock-inputs"])
def test_every_subcommand_help_exits_0(capsys, sub):
    code, out, _ = run(capsys, [sub, "--help"])
    assert code == 0
    assert f"showproof {sub}" in out


@pytest.mark.parametrize("argv", [
    ["doctor", "--json"],
    ["doctor", "--json", "--strict"],
    ["check", "good.claim.json", "--json"],
    ["check", "bad.claim.json", "--json"],
    ["check", "good.claim.json", "--dry-run", "--json"],
    ["explain", "good.claim.json", "--json"],
    ["lint", "good.claim.json", "--json"],
    ["fix", "good.claim.json", "--json"],
    ["log", "--json"],
    ["verify-dir", ".", "--json"],
])
def test_every_json_mode_emits_valid_json(capsys, argv):
    code, out, _ = run(capsys, argv)
    assert code in (0, 1, 2)
    json.loads(out)                       # stdout is exactly one document


def test_keyboard_interrupt_is_130_not_traceback(capsys, monkeypatch):
    def boom(args):
        raise KeyboardInterrupt
    monkeypatch.setattr(cli, "cmd_doctor", boom)
    code, _, err = run(capsys, ["doctor"])
    assert code == 130
    assert "interrupted" in err
