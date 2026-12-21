"""Loop 183: CLI round 6 -- flag surface, streams, env, identity.

New surface since round 5: compare, badge/fix --min-strength,
aggregate (verify-dir) taint. Defects proven before fixing:

- claim_hash was tainted by operator/run metadata: the same claim
  invoked as ``claim.json`` vs ``./claim.json`` vs its absolute
  path, or with ``--max-age-seconds``, hashed differently, so
  compare reported "claim changed" (and log trend/gate could call
  the diff untrustworthy) for an unedited claim. ``source_path`` /
  ``includes`` / ``_``-private keys (verify-dir's aggregate
  ``_proof_strength``) are now excluded and the claim's own
  freshness limit is stashed before the operator ceiling rewrites
  it (CLI and MCP). Hash values change once versus older receipts.
- Closed stdout/stderr at startup (``>&-``, a daemon that closed
  its fds) left sys.stdout/sys.stderr as None: every print/flush
  raised AttributeError, a traceback with exit 1 that reads as
  claim FAIL (init even wrote the file first). Closed stdout now
  refuses up front with exit 2 before anything runs or is
  written; closed stderr alone goes to devnull and the honest
  exit code survives.
- Three exit-2 stderr messages lacked the ``error:`` prefix every
  sibling carries (init already-exists x2, verify-dir no claims).
- No environment-variable inventory existed anywhere; docs/faq.md
  now lists the whole surface (no config file, no colour, no
  --quiet/--verbose, nothing prompts).

Probed sound and pinned: unambiguous abbreviations work and
ambiguous ones (--no, --h) exit 2 naming both matches; ``--``
ends flags, a leading ``--`` before the subcommand and trailing
positionals exit 2; repeated flags are last-wins (value and
boolean, ``--flag=v`` == ``--flag v``, ``--json=true`` exits 2);
unknown-flag suggestions on compare/badge/log; help at
COLUMNS=10/20/0/abc does not crash; exit-code matrix and
stdout/stderr discipline (pure JSON on stdout, errors on stderr)
across doctor/check/fix/badge/explain/lint/log/compare/
verify-dir/init/completions/watch, including badge/fix
--min-strength; broken pipe stays traceback-free; SIGINT during
check/fix exits 130 with no orphan, watch exits 0; NO_COLOR /
FORCE_COLOR are no-ops (output never carries ANSI);
SHOWPROOF_NO_HISTORY accepts only 1/true/yes; ``check -`` is a
literal filename, stdin is never read as a claim; report outputs
overwrite without prompting (stdin closed), init refuses without
--force.
"""
import json
import os
import signal
import subprocess
import sys
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.cli import main  # noqa: E402
from showproof.report import claim_hash  # noqa: E402

SRC = os.path.join(os.path.dirname(__file__), "..", "src")
POSIX = os.name == "posix"


@pytest.fixture()
def work(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SHOWPROOF_NO_HISTORY", "1")
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    (tmp_path / "ev.txt").write_text("evidence-body\n")
    good = {"task": "t", "checks": [
        {"type": "file", "path": "ev.txt",
         "contains": "evidence-body"}]}
    bad = {"task": "t", "checks": [
        {"type": "file", "path": "nope.txt", "exists": True}]}
    (tmp_path / "good.claim.json").write_text(json.dumps(good))
    (tmp_path / "bad.claim.json").write_text(json.dumps(bad))
    # A real receipt for compare pins: since loop197 compare
    # refuses a claim file diffed as a receipt (exit 2), so the
    # abbreviation / exit-matrix pins must diff receipts, not
    # good.claim.json against itself (loop215 settle).
    receipt = {"task": "t", "verdict": "PASS", "passed": 1,
               "total": 1, "checked_at": "2026-12-15T01:00:00Z",
               "claim_hash": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
               "proof_strength": {"score": 80},
               "checks": [{"type": "file", "name": "ev",
                           "status": "pass"}]}
    (tmp_path / "receipt.json").write_text(json.dumps(receipt))
    return tmp_path


def run(capsys, argv):
    try:
        code = main(argv)
    except SystemExit as exc:  # argparse --help/usage errors
        code = exc.code
    out, err = capsys.readouterr()
    return code, out, err


def cli_subprocess(argv, cwd, env_extra=None, **kwargs):
    env = {**os.environ, "PYTHONPATH": os.path.abspath(SRC),
           "SHOWPROOF_NO_HISTORY": "1"}
    env.pop("GITHUB_STEP_SUMMARY", None)
    env.update(env_extra or {})
    return subprocess.run(
        [sys.executable, "-m", "showproof", *argv], cwd=cwd, env=env,
        capture_output=True, text=True, timeout=60, **kwargs)


# --- claim identity -------------------------------------------------

def test_claim_hash_ignores_path_spelling(work, capsys):
    hashes = set()
    for spelling in ("good.claim.json", "./good.claim.json",
                     str(work / "good.claim.json")):
        code, out, err = run(capsys, ["check", spelling, "--json"])
        assert code == 0 and err == ""
        hashes.add(json.loads(out)["claim_hash"])
    assert len(hashes) == 1


def test_claim_hash_ignores_operator_max_age(work, capsys):
    code, plain, _ = run(capsys, ["check", "good.claim.json", "--json"])
    code2, capped, _ = run(capsys, [
        "check", "good.claim.json", "--json",
        "--max-age-seconds", "999999"])
    assert code == code2 == 0
    assert (json.loads(plain)["claim_hash"]
            == json.loads(capped)["claim_hash"])


def test_claim_hash_still_changes_on_edit():
    base = {"task": "t", "checks": [], "max_age_seconds": None,
            "source_path": "claim.json", "includes": ["/x/y.json"]}
    same = {**base, "source_path": "./claim.json", "includes": [],
            "_proof_strength": {"score": 0}}
    edited = {**base, "task": "other"}
    assert claim_hash(base) == claim_hash(same)
    assert claim_hash(base) != claim_hash(edited)
    # Operator ceiling stashed: hash uses the claim's own limit.
    capped = {**base, "max_age_seconds": 5,
              "_claim_max_age_seconds": None}
    assert claim_hash(base) == claim_hash(capped)


def test_compare_no_false_claim_changed(work, capsys):
    _, old, _ = run(capsys, ["check", "good.claim.json", "--json"])
    _, new, _ = run(capsys, ["check", "./good.claim.json", "--json",
                             "--max-age-seconds", "999999"])
    (work / "old.json").write_text(old)
    (work / "new.json").write_text(new)
    code, out, err = run(capsys, ["compare", "old.json", "new.json"])
    assert code == 0 and "claim changed" not in out and err == ""


def test_log_trend_across_spellings(work, capsys, monkeypatch):
    monkeypatch.delenv("SHOWPROOF_NO_HISTORY")
    assert run(capsys, ["check", "good.claim.json"])[0] == 0
    assert run(capsys, ["check", "./good.claim.json",
                        "--max-age-seconds", "999999"])[0] == 0
    code, out, _ = run(capsys, ["log", "--fail-on-regression"])
    assert code == 0 and "claim changed" not in out


def test_no_private_key_leak_in_bundle(work, capsys):
    code, _, _ = run(capsys, ["check", "good.claim.json",
                              "--bundle", "bundle",
                              "--max-age-seconds", "999999"])
    assert code == 0
    for path in (work / "bundle").rglob("*"):
        if path.is_file():
            assert "_claim_max_age" not in path.read_text(
                errors="ignore")


# --- closed streams ---------------------------------------------------

@pytest.mark.skipif(not POSIX, reason="fd closing is POSIX")
@pytest.mark.parametrize("argv", [
    ["check", "good.claim.json"], ["--version"], ["--help"],
    ["init", "fresh.json"], ["badge", "good.claim.json"]])
def test_closed_stdout_exits_2_no_traceback(work, argv):
    proc = cli_subprocess(argv, work,
                          preexec_fn=lambda: os.close(1))
    assert proc.returncode == 2, proc.stderr
    assert "Traceback" not in proc.stderr
    assert proc.stderr.startswith("error: stdout is closed")
    assert not (work / "fresh.json").exists()


@pytest.mark.skipif(not POSIX, reason="fd closing is POSIX")
@pytest.mark.parametrize("argv,expected", [
    (["check", "good.claim.json"], 0),
    (["check", "bad.claim.json"], 1),
    (["check", "nope.json"], 2),
    (["check", "good.claim.json", "--bogus"], 2)])
def test_closed_stderr_keeps_honest_exit(work, argv, expected):
    proc = cli_subprocess(argv, work,
                          preexec_fn=lambda: os.close(2))
    assert proc.returncode == expected
    assert "Traceback" not in proc.stdout


def test_error_prefix_on_init_exists_and_verify_dir_empty(work, capsys):
    code, out, err = run(capsys, ["init", "good.claim.json"])
    assert code == 2 and out == ""
    assert err.startswith("error: good.claim.json already exists")
    (work / "empty").mkdir()
    code, out, err = run(capsys, ["verify-dir", "empty"])
    assert code == 2 and out == ""
    assert err.startswith("error: no *claim*.json/yaml files in empty")


# --- flag surface -----------------------------------------------------

@pytest.mark.parametrize("argv", [
    ["check", "good.claim.json", "--jso"],
    ["check", "good.claim.json", "--bund", "b1"],
    ["compare", "receipt.json", "receipt.json", "--jso"],
    ["lint", "good.claim.json", "--min", "0"],
    ["badge", "good.claim.json", "--exit"],
    ["log", "--tren"]])
def test_unambiguous_abbreviations_work(work, capsys, argv):
    code, _, err = run(capsys, argv)
    assert code in (0, 1) and "ambiguous" not in err


@pytest.mark.parametrize("argv,both", [
    (["check", "good.claim.json", "--no"],
     ("--no-commands", "--no-history")),
    (["check", "good.claim.json", "--h"],
     ("--help", "--history-file")),
    (["badge", "good.claim.json", "--no"],
     ("--no-commands", "--no-history"))])
def test_ambiguous_abbreviation_names_both(work, capsys, argv, both):
    code, out, err = run(capsys, argv)
    assert code == 2 and out == ""
    assert "ambiguous option" in err
    for name in both:
        assert name in err


@pytest.mark.parametrize("argv,expected", [
    (["check", "--", "good.claim.json"], 0),
    (["check", "good.claim.json", "--", "--json"], 2),
    (["--", "check", "good.claim.json"], 2),
    (["check", "good.claim.json", "extra"], 2),
    (["doctor", "extra"], 2),
    (["completions", "bash", "extra"], 2),
    (["check", "good.claim.json", "--json=true"], 2),
    (["check", "good.claim.json", "--json="], 2),
    (["check", "good.claim.json", "--bundle"], 2),
    (["check", "good.claim.json", "--bundle", "--json"], 2),
    (["badge", "good.claim.json", "-o", "--json"], 2),
    (["log", "-n", "-1"], 2),
    (["check", "good.claim.json", "--jobs=-1"], 2),
    (["watch", "good.claim.json", "--interval", "-1"], 2),
    (["check", "good.claim.json", "--quiet"], 2),
    (["check", "good.claim.json", "--verbose"], 2)])
def test_flag_shape_matrix(work, capsys, argv, expected):
    code, out, err = run(capsys, argv)
    assert code == expected
    if expected == 2:
        assert out == "" and err != ""


def test_repeated_flags_last_wins_and_equals_parity(work, capsys):
    # Weak claim (strength < 99, >= 0): last --min-strength decides.
    code, out, _ = run(capsys, [
        "check", "good.claim.json", "--json",
        "--min-strength", "99", "--min-strength=0"])
    assert code == 0 and json.loads(out)["verdict"] == "PASS"
    code, out, _ = run(capsys, [
        "check", "good.claim.json", "--json",
        "--min-strength=0", "--min-strength", "99"])
    assert code == 1 and json.loads(out)["verdict"] == "FAIL"
    code, _, _ = run(capsys, ["check", "good.claim.json",
                              "--json", "--json"])
    assert code == 0
    code, out, _ = run(capsys, ["badge", "good.claim.json",
                                "-o", "a.svg", "-o", "b.svg"])
    assert code == 0 and "b.svg" in out
    assert (work / "b.svg").exists() and not (work / "a.svg").exists()


@pytest.mark.parametrize("argv,suggestion", [
    (["check", "good.claim.json", "--jsonn"], "--json"),
    (["check", "good.claim.json", "--min-strenght", "5"],
     "--min-strength"),
    (["compare", "a", "b", "--fail-on-regresion"],
     "--fail-on-regression"),
    (["badge", "good.claim.json", "--labell", "x"], "--label"),
    (["log", "--trendd"], "--trend"),
    (["chek", "good.claim.json"], "check"),
    (["completions", "BASH"], "bash")])
def test_unknown_flag_suggestions(work, capsys, argv, suggestion):
    code, out, err = run(capsys, argv)
    assert code == 2 and out == ""
    assert f"did you mean '{suggestion}'" in err


@pytest.mark.parametrize("columns", ["10", "20", "0", "-5", "abc",
                                     "10000"])
def test_help_at_any_columns(work, capsys, monkeypatch, columns):
    monkeypatch.setenv("COLUMNS", columns)
    for argv in (["--help"], ["check", "--help"],
                 ["compare", "--help"]):
        code, out, err = run(capsys, argv)
        assert code == 0 and "usage:" in out and err == ""


# --- exit codes / stream discipline -----------------------------------

@pytest.mark.parametrize("argv,expected,json_out", [
    (["doctor", "--json"], 0, True),
    (["check", "good.claim.json", "--json"], 0, True),
    (["check", "bad.claim.json", "--json"], 1, True),
    (["check", "nope.json", "--json"], 2, False),
    (["fix", "good.claim.json", "--json"], 0, True),
    (["fix", "bad.claim.json", "--json"], 1, True),
    (["fix", "good.claim.json", "--min-strength", "99", "--json"],
     1, True),
    (["fix", "nope.json", "--json"], 2, False),
    (["badge", "good.claim.json"], 0, False),
    (["badge", "bad.claim.json"], 1, False),
    (["badge", "good.claim.json", "--min-strength", "99"], 1, False),
    (["badge", "good.claim.json", "--min-strength", "99",
      "--exit-zero"], 0, False),
    (["badge", "nope.json"], 2, False),
    (["explain", "good.claim.json", "--json"], 0, True),
    (["explain", "nope.json", "--json"], 2, False),
    (["lint", "good.claim.json", "--json"], 1, True),
    (["lint", "good.claim.json", "--min-strength", "99", "--json"],
     1, True),
    (["lint", "nope.json", "--json"], 2, False),
    (["log", "--json"], 0, True),
    (["log", "--trend", "--json"], 0, True),
    (["log", "--fail-on-regression", "--json"], 2, True),
    (["log", "--verify-chain", "--json"], 2, True),
    (["compare", "receipt.json", "receipt.json", "--json"],
     0, True),
    # Claim-as-receipt refusal (loop197): exit 2, no JSON.
    (["compare", "good.claim.json", "good.claim.json", "--json"],
     2, False),
    (["compare", "nope.json", "good.claim.json", "--json"], 2, False),
    (["verify-dir", "nope", "--json"], 2, False),
    (["completions", "fish"], 0, False),
    (["completions", "tcsh"], 2, False),
    (["watch", "nope.json"], 2, False)])
def test_exit_matrix_and_json_purity(work, capsys, argv, expected,
                                     json_out):
    code, out, err = run(capsys, argv)
    assert code == expected, (argv, out, err)
    if json_out:
        json.loads(out)  # stdout is pure JSON, nothing else
    if expected == 2 and not json_out:
        assert out == "" and err != ""


def test_badge_min_strength_svg_says_gate_failed(work, capsys):
    code, out, err = run(capsys, ["badge", "good.claim.json",
                                  "--min-strength", "99"])
    assert code == 1 and err == ""
    assert out.startswith("<svg") and "strength gate FAILED" in out


@pytest.mark.skipif(not POSIX, reason="pipes are POSIX here")
def test_broken_pipe_no_traceback(work):
    env = {**os.environ, "PYTHONPATH": os.path.abspath(SRC),
           "SHOWPROOF_NO_HISTORY": "1"}
    proc = subprocess.Popen(
        [sys.executable, "-m", "showproof", "completions", "bash"],
        cwd=work, env=env, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, text=True)
    proc.stdout.close()
    err = proc.stderr.read()
    assert proc.wait(timeout=60) in (0, 141)
    assert "Traceback" not in err


@pytest.mark.skipif(not POSIX, reason="SIGINT delivery is POSIX")
@pytest.mark.parametrize("argv,expected", [
    (["check", "slow.claim.json"], 130),
    (["fix", "slow.claim.json"], 130),
    (["watch", "good.claim.json", "--interval", "1"], 0)])
def test_sigint(work, argv, expected):
    slow = {"task": "slow", "checks": [
        {"type": "command",
         "command": [sys.executable, "-c",
                     "import time; time.sleep(30)"],
         "expect_exit": 0, "timeout": 60}]}
    (work / "slow.claim.json").write_text(json.dumps(slow))
    env = {**os.environ, "PYTHONPATH": os.path.abspath(SRC),
           "SHOWPROOF_NO_HISTORY": "1"}
    proc = subprocess.Popen(
        [sys.executable, "-m", "showproof", *argv], cwd=work, env=env,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    time.sleep(2.0)
    proc.send_signal(signal.SIGINT)
    out, err = proc.communicate(timeout=30)
    assert proc.returncode == expected, (out, err)
    assert "Traceback" not in err


# --- environment ------------------------------------------------------

@pytest.mark.parametrize("value,recorded", [
    ("1", False), ("true", False), ("YES", False),
    ("0", True), ("false", True), ("", True), ("banana", True),
    (" 1", True)])
def test_no_history_env_values(work, capsys, monkeypatch, value,
                               recorded):
    monkeypatch.setenv("SHOWPROOF_NO_HISTORY", value)
    assert run(capsys, ["check", "good.claim.json"])[0] == 0
    history = work / ".showproof" / "history.jsonl"
    assert history.exists() is recorded


def test_no_history_flag_or_env_beats_history_file(work, capsys,
                                                   monkeypatch):
    monkeypatch.setenv("SHOWPROOF_NO_HISTORY", "1")
    assert run(capsys, ["check", "good.claim.json",
                        "--history-file", "h.jsonl"])[0] == 0
    assert not (work / "h.jsonl").exists()


@pytest.mark.parametrize("env", [{"NO_COLOR": "1"},
                                 {"FORCE_COLOR": "3"},
                                 {"TERM": "dumb"}])
def test_colour_env_is_noop_no_ansi(work, env):
    proc = cli_subprocess(["check", "good.claim.json"], work,
                          env_extra=env)
    assert proc.returncode == 0
    assert "\x1b" not in proc.stdout + proc.stderr


def test_env_inventory_documented():
    faq = (os.path.join(os.path.dirname(__file__), "..", "docs",
                        "faq.md"))
    with open(faq, encoding="utf-8") as fh:
        text = fh.read()
    for name in ("SHOWPROOF_NO_HISTORY", "SHOWPROOF_CHAIN_KEY",
                 "SHOWPROOF_CHROMIUM", "CHROME_PATH",
                 "GITHUB_STEP_SUMMARY", "SHOWPROOF_CMD_TOKEN",
                 "NO_COLOR", "FORCE_COLOR"):
        assert name in text, name
    assert "No config file" in text


# --- stdin / overwrite honesty ----------------------------------------

@pytest.mark.parametrize("argv", [
    ["check", "-"], ["explain", "-"], ["lint", "-"],
    ["badge", "-"], ["fix", "-"], ["watch", "-"],
    ["verify-dir", "-"], ["compare", "-", "-"]])
def test_dash_is_literal_filename_not_stdin(work, capsys, argv):
    code, out, err = run(capsys, argv)
    assert code == 2 and out == "" and "-" in err


def test_stdin_never_read_as_claim(work):
    proc = cli_subprocess(
        ["check", "-"], work,
        input='{"task": "x", "checks": []}\n')
    assert proc.returncode == 2
    assert "claim file not found" in proc.stderr


def test_outputs_overwrite_without_prompting(work):
    (work / "rep.xml").write_text("sentinel")
    (work / "b.svg").write_text("sentinel")
    for argv in (["check", "good.claim.json", "--junit", "rep.xml"],
                 ["badge", "good.claim.json", "-o", "b.svg"]):
        proc = cli_subprocess(argv, work,
                              stdin=subprocess.DEVNULL)
        assert proc.returncode == 0, proc.stderr
    assert "sentinel" not in (work / "rep.xml").read_text()
    assert (work / "b.svg").read_text().startswith("<svg")
    # init is the one refusal, and it does not prompt either.
    proc = cli_subprocess(["init", "good.claim.json"], work,
                          stdin=subprocess.DEVNULL)
    assert proc.returncode == 2
    assert proc.stderr.startswith("error:")
