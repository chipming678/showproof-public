"""Loop 215: settle round 215 + CLI adversarial sweep.

Settle decision (test-wrong, not code-wrong): the two loop183
pins expecting ``compare good.claim.json good.claim.json --json``
exit 0 predated loop197 (fresh-eyes round 6), which deliberately
made compare refuse a claim file diffed as a receipt -- its
checks carry no recorded status, so the diff reported nonsense
REMOVED/ADDED pairs at exit 0. CHANGELOG loop197, the compare
help ("diff two receipts (bundle dirs or receipt.json files)"),
README/SKILL ("compare OLD NEW ... bundle directory or
receipt.json") and compare.py's refusal naming the fix
(``check --bundle DIR`` / saved ``check --json``) all agree the
refusal is the contract. The loop183 pins now diff a real
receipt (abbreviation + exit-matrix intent preserved) and pin
the claim refusal at exit 2; the refusal itself is not weakened.

Defects found by the sweep and fixed:
- ``watch --interval`` was the one numeric flag the strict
  parsing sweep missed: ``+2``, `` 2``, ``1_0`` and non-ASCII
  digits parsed via float() while --max-age-seconds/--jobs/
  --min-strength/--limit all refuse them (the interval that ran
  was not the one the log appeared to name). Now plain ASCII
  decimal only, exit 2; "2"/"0.5"/".5"/"1e1" unchanged.
- Case-only short-flag typos (``badge -O``, ``log -N``) got no
  did-you-mean, unlike every long-flag typo. Now suggested.

Probed sound and pinned: every subcommand help renders with
examples + exit codes and names exactly its parser flags;
shortest unambiguous abbreviation of every long flag parses,
ambiguous ones exit 2 naming matches; a one-char typo of every
long flag suggests the real flag; exit-code honesty across
doctor/explain/lint/compare/badge/verify-dir/log/init/
completions; --json purity with --bundle/--github-summary;
broken pipe (141), /dev/full (2) and closed stdout (2, nothing
written) across output types; env-var inventory in code ==
docs/faq.md; completions for bash/zsh/fish name every
subcommand/flag/choice and no stale flag; exit-2 stderr always
carries ``error:`` (or argparse usage + ``: error:``); labelled
secrets and outside-cwd paths are redacted in CLI errors.
Anchors unchanged: demo 98, junk 100, templates
91/100/95/91/80/87, raw cap 49.
"""
import json
import os
import re
import subprocess
import sys

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SRC = os.path.join(ROOT, "src")
sys.path.insert(0, SRC)

from showproof.cli import build_parser, main  # noqa: E402

POSIX = os.name == "posix"
SUBCOMMANDS = ["doctor", "check", "fix", "watch", "init",
               "verify-dir", "badge", "explain", "lint", "interrogate", "prove", "log",
               "compare", "pr-comment", "completions", "draft-claim", "lock-inputs"]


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
    receipt = {"task": "t", "verdict": "PASS", "passed": 1,
               "total": 1, "checked_at": "2026-12-15T01:00:00Z",
               "claim_hash": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
               "proof_strength": {"score": 80},
               "checks": [{"type": "file", "name": "ev",
                           "status": "pass"}]}
    (tmp_path / "receipt.json").write_text(json.dumps(receipt))
    regressed = {**receipt, "verdict": "FAIL", "passed": 0,
                 "checked_at": "2026-12-15T02:00:00Z",
                 "proof_strength": {"score": 10},
                 "checks": [{"type": "file", "name": "ev",
                             "status": "fail"}]}
    (tmp_path / "receipt2.json").write_text(json.dumps(regressed))
    return tmp_path


def run(capsys, argv):
    try:
        code = main(argv)
    except SystemExit as exc:
        code = exc.code
    out, err = capsys.readouterr()
    return code, out, err


def subparsers():
    for action in build_parser()._actions:
        if hasattr(action, "choices") \
                and isinstance(action.choices, dict):
            return action.choices
    raise AssertionError("no subparsers")


# --- settle: compare claim refusal is the contract ------------------

@pytest.mark.parametrize("argv", [
    ["compare", "good.claim.json", "good.claim.json", "--json"],
    ["compare", "good.claim.json", "receipt.json"],
    ["compare", "receipt.json", "good.claim.json", "--json"],
    ["compare", "good.claim.json", "receipt.json",
     "--fail-on-regression"]])
def test_compare_refuses_claim_as_receipt(work, capsys, argv):
    code, out, err = run(capsys, argv)
    assert code == 2 and out == ""
    assert err.startswith("error: not a receipt")
    assert "looks like a claim file" in err
    assert "--bundle" in err and "check --json" in err


def test_compare_receipts_still_exit0_json(work, capsys):
    code, out, err = run(capsys, ["compare", "receipt.json",
                                  "receipt.json", "--json"])
    assert code == 0 and err == ""
    assert json.loads(out)["new"]["verdict"] == "PASS"
    # Abbreviation intent from the old loop183 pin, on receipts.
    code, out, err = run(capsys, ["compare", "receipt.json",
                                  "receipt.json", "--jso"])
    assert code == 0 and json.loads(out)


# --- strict numeric parsing, interval kin ---------------------------

@pytest.mark.parametrize("value", [
    "+2", " 2", "2 ", "1_0", "١٢", "nan", "inf", "-inf", "0",
    "-1", "", "0x10", "1,000", "1e999"])
def test_watch_interval_strict(work, capsys, value):
    # "=" spelling so dash values reach the numeric parser
    # instead of reading as a new flag.
    code, out, err = run(capsys, ["watch", "nope.json",
                                  f"--interval={value}"])
    assert code == 2 and out == ""
    assert "interval must be a finite number > 0" in err


@pytest.mark.parametrize("value", ["2", "0.5", ".5", "5.", "1e1",
                                   "0.001"])
def test_watch_interval_valid_spellings_parse(work, capsys, value):
    # Missing claim fails fast after parsing: the error is the
    # claim, not the interval.
    code, out, err = run(capsys, ["watch", "nope.json",
                                  "--interval", value])
    assert code == 2 and "claim file not found" in err


@pytest.mark.parametrize("argv", [
    ["check", "good.claim.json", "--jobs", "1_0"],
    ["check", "good.claim.json", "--min-strength", "+5"],
    ["check", "good.claim.json", "--max-age-seconds", " 5"],
    ["log", "-n", "١٢"],
    ["fix", "good.claim.json", "--jobs", "65"],
    ["lint", "good.claim.json", "--min-strength", "101"],
    ["badge", "good.claim.json", "--max-age-seconds", "nan"],
    ["verify-dir", ".", "--min-strength", "1e2"]])
def test_numeric_kin_all_strict(work, capsys, argv):
    code, out, err = run(capsys, argv)
    assert code == 2 and out == "" and ": error:" in err


# --- help / abbreviations / suggestions -----------------------------

@pytest.mark.parametrize("name", SUBCOMMANDS)
def test_every_subcommand_help_renders(work, capsys, name):
    code, out, err = run(capsys, [name, "--help"])
    assert code == 0 and err == ""
    assert f"usage: showproof {name}" in out
    assert "exit codes:" in out
    assert "examples:" in out or "install" in out
    for action in subparsers()[name]._actions:
        for string in action.option_strings:
            assert string in out, (name, string)


_POSITIONAL = {"doctor": [], "check": ["c.json"], "fix": ["c.json"],
               "watch": ["c.json"], "init": ["c.json"],
               "verify-dir": ["claims"], "badge": ["c.json"],
               "explain": ["c.json"], "lint": ["c.json"],
               "interrogate": ["c.json"], "prove": ["c.json"],
               "log": [],
               "compare": ["a", "b"], "pr-comment": ["r.json"],
               "completions": ["bash"], "draft-claim": [],
               "lock-inputs": ["data.csv"]}
_VALUE = {"--min-strength": "5", "--jobs": "2", "--max-attacks": "5",
          "--max-age-seconds": "5", "--interval": "5",
          "--limit": "5", "--template": "code", "--from": "x.mp4",
          # loop259: strict numeric like --max-age-seconds, so
          # the generic "x" fallback is rejected (loop273).
          "--badge-max-age-seconds": "5", "--pr": "5"}


def _long_flags(parser):
    flags = {}
    for action in parser._actions:
        for string in action.option_strings:
            if string.startswith("--"):
                flags[string] = action
    return flags


def test_shortest_unambiguous_abbreviation_parses():
    for name, parser in subparsers().items():
        flags = _long_flags(parser)
        for flag, action in flags.items():
            # A typed/choice flag fed the generic "x" fallback
            # fails on its value, not its abbreviation -- that
            # masked --badge-max-age-seconds (loop259) until
            # loop273. Every such flag needs a valid _VALUE.
            if action.type is not None or action.choices:
                assert flag in _VALUE, (name, flag)
            prefix = next(
                flag[:n] for n in range(3, len(flag) + 1)
                if [f for f in flags if f.startswith(flag[:n])]
                == [flag])
            argv = [name] + _POSITIONAL[name] + [prefix]
            if action.nargs != 0:
                argv.append(_VALUE.get(flag, "x"))
            if flag == "--help":
                argv = [name, prefix]
            try:
                build_parser().parse_args(argv)
            except SystemExit as exc:  # --help exits 0
                assert flag == "--help" and exc.code == 0, argv


def test_every_long_flag_typo_suggests(capsys):
    for name, parser in subparsers().items():
        for flag, action in _long_flags(parser).items():
            if len(flag) <= 5:
                continue
            typo = flag[:-1] + ("z" if flag.endswith("x") else "x")
            argv = [name] + _POSITIONAL[name] + [typo]
            if action.nargs != 0:
                argv.append("1")
            try:
                build_parser().parse_args(argv)
                raise AssertionError(argv)
            except SystemExit as exc:
                assert exc.code == 2
            _, err = capsys.readouterr()
            assert f"did you mean '{flag}'" in err, (argv, err)


@pytest.mark.parametrize("argv,suggestion", [
    (["badge", "good.claim.json", "-O", "x.svg"], "-o"),
    (["log", "-N", "5"], "-n"),
    (["check", "good.claim.json", "-H"], "-h")])
def test_short_flag_case_typo_suggests(work, capsys, argv,
                                       suggestion):
    code, out, err = run(capsys, argv)
    assert code == 2 and out == ""
    assert f"did you mean '{suggestion}'" in err


@pytest.mark.parametrize("argv,both", [
    (["init", "a.json", "--f"], ("--from", "--force")),
    (["init", "a.json", "--t", "x"], ("--template", "--task")),
    (["log", "--h"], ("--help", "--history-file"))])
def test_ambiguous_abbreviation_kin(work, capsys, argv, both):
    code, out, err = run(capsys, argv)
    assert code == 2 and out == "" and "ambiguous option" in err
    for name in both:
        assert name in err


# --- exit-code honesty / json purity --------------------------------

@pytest.mark.parametrize("argv,expected", [
    (["explain", "bad.claim.json", "--json"], 0),
    (["lint", "bad.claim.json", "--json"], 1),
    (["compare", "receipt.json", "receipt2.json"], 0),
    (["compare", "receipt.json", "receipt2.json",
      "--fail-on-regression"], 1),
    (["badge", "bad.claim.json", "--exit-zero"], 0),
    (["verify-dir", "nope"], 2),
    (["log", "--json"], 0),
    (["init", "good.claim.json"], 2),
    (["completions", "tcsh"], 2),
    (["doctor", "--bogus"], 2)])
def test_exit_honesty_kin(work, capsys, argv, expected):
    code, out, err = run(capsys, argv)
    assert code == expected, (argv, out, err)
    if "--json" in argv and expected != 2:
        json.loads(out)
    if expected == 2:
        assert out == "" and "error:" in err
        assert "Traceback" not in err


def test_doctor_strict_exit_honesty(work, capsys, monkeypatch):
    monkeypatch.setenv("PATH", "")
    code, out, _ = run(capsys, ["doctor", "--json"])
    assert code == 0 and json.loads(out)["core_ok"] is True
    code, out, _ = run(capsys, ["doctor", "--strict", "--json"])
    assert code == 1 and json.loads(out)["all_ok"] is False


@pytest.mark.parametrize("argv", [
    ["check", "good.claim.json", "--json", "--bundle", "b1"],
    ["fix", "good.claim.json", "--json", "--bundle", "b2"],
    ["check", "good.claim.json", "--dry-run", "--json"]])
def test_json_purity_with_side_outputs(work, capsys, argv):
    code, out, err = run(capsys, argv)
    assert code == 0 and err == ""
    json.loads(out)


def test_json_purity_github_summary(work, capsys, monkeypatch):
    monkeypatch.setenv("GITHUB_STEP_SUMMARY",
                       str(work / "sum.md"))
    code, out, err = run(capsys, ["check", "good.claim.json",
                                  "--json", "--github-summary"])
    assert code == 0 and err == "" and json.loads(out)
    assert (work / "sum.md").exists()
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", "")
    code, out, err = run(capsys, ["check", "good.claim.json",
                                  "--json", "--github-summary"])
    assert code == 2 and out == "" and err.startswith("error:")


# --- broken pipe / dev-full / closed stdout -------------------------

_PIPE_CASES = [["--help"], ["completions", "bash"],
               ["check", "good.claim.json", "--json"],
               ["badge", "good.claim.json"],
               ["explain", "good.claim.json", "--json"],
               ["log", "--json"],
               ["compare", "receipt.json", "receipt.json",
                "--json"],
               ["--version"]]


def _subprocess(work, argv, **kwargs):
    env = {**os.environ, "PYTHONPATH": SRC,
           "SHOWPROOF_NO_HISTORY": "1"}
    env.pop("GITHUB_STEP_SUMMARY", None)
    return subprocess.run(
        [sys.executable, "-m", "showproof", *argv], cwd=work,
        env=env, timeout=60, **kwargs)


@pytest.mark.skipif(not POSIX, reason="pipes are POSIX here")
@pytest.mark.parametrize("argv", _PIPE_CASES)
def test_broken_pipe_141_no_traceback(work, argv):
    read_fd, write_fd = os.pipe()
    os.close(read_fd)
    proc = _subprocess(work, argv, stdout=write_fd,
                       stderr=subprocess.PIPE, text=True)
    os.close(write_fd)
    assert proc.returncode == 141, (argv, proc.stderr)
    assert "Traceback" not in proc.stderr


@pytest.mark.skipif(not POSIX, reason="dev-full is POSIX here")
@pytest.mark.parametrize("argv", _PIPE_CASES)
def test_dev_full_exit2_no_traceback(work, argv):
    with open("/dev/full", "w") as full:
        proc = _subprocess(work, argv, stdout=full,
                           stderr=subprocess.PIPE, text=True)
    assert proc.returncode == 2, (argv, proc.stderr)
    assert proc.stderr.startswith("error:")
    assert "Traceback" not in proc.stderr


@pytest.mark.skipif(not POSIX, reason="fd closing is POSIX")
@pytest.mark.parametrize("argv", _PIPE_CASES + [["init",
                                                "fresh.json"]])
def test_closed_stdout_exit2_writes_nothing(work, argv):
    proc = _subprocess(work, argv, capture_output=True, text=True,
                       preexec_fn=lambda: os.close(1))
    assert proc.returncode == 2, (argv, proc.stderr)
    assert proc.stderr.startswith("error: stdout is closed")
    assert not (work / "fresh.json").exists()


# --- env inventory / completions truth ------------------------------

def test_env_inventory_code_matches_faq():
    names = set()
    for path in (os.path.join(SRC, "showproof", f)
                 for f in os.listdir(os.path.join(SRC,
                                                  "showproof"))
                 if f.endswith(".py")):
        with open(path, encoding="utf-8") as fh:
            names |= set(re.findall(
                r"\b(SHOWPROOF_[A-Z_]+|CHROME_PATH|"
                r"GITHUB_STEP_SUMMARY)\b", fh.read()))
    with open(os.path.join(ROOT, "docs", "faq.md"),
              encoding="utf-8") as fh:
        faq = fh.read()
    assert names, "scan found nothing"
    for name in sorted(names):
        assert name in faq, f"{name} read by code, undocumented"


@pytest.mark.parametrize("shell", ["bash", "zsh", "fish"])
def test_completions_truth(work, capsys, shell):
    code, out, err = run(capsys, ["completions", shell])
    assert code == 0 and err == ""
    parser_flags = set()
    for name, parser in subparsers().items():
        assert name in out, (shell, name)
        for action in parser._actions:
            for string in action.option_strings:
                if string.startswith("--"):
                    parser_flags.add(string)
                    # fish spells long flags `-l name`.
                    shown = ("-l " + string[2:]) \
                        if shell == "fish" else string
                    assert shown in out, (shell, name, string)
            for choice in (action.choices or []):
                assert str(choice) in out, (shell, name, choice)
    parser_flags |= {"--help", "--version"}
    # No stale flag: every --token in the script is a real flag,
    # an abbreviation of one (bash/fish complete prefixes), or a
    # shell builtin word.
    for token in set(re.findall(r"--[a-z][a-z-]*", out)):
        assert token in parser_flags or any(
            flag.startswith(token) for flag in parser_flags) \
            or token in ("--argument-names", "--flag", "--opt"), \
            (shell, token)


# --- error prefix / redaction ---------------------------------------

_SECRET = "SECRETVALUE123XYZ"


@pytest.mark.parametrize("argv", [
    ["check", "good.claim.json", f"--bogus=token={_SECRET}"],
    ["init", "x.json", "--template", f"token={_SECRET}"],
    ["check", "good.claim.json", "--min-strength",
     f"token={_SECRET}"],
    ["check", f"token={_SECRET}.json"],
    ["compare", f"token={_SECRET}.json", "receipt.json"],
    ["completions", f"token={_SECRET}"],
    ["explain", f"token={_SECRET}.json"],
    ["verify-dir", f"token={_SECRET}"]])
def test_labelled_secret_never_echoed(work, capsys, argv):
    code, out, err = run(capsys, argv)
    assert code == 2 and out == ""
    assert _SECRET not in out and _SECRET not in err
    assert "error:" in err and "Traceback" not in err


def test_outside_path_shown_by_name_only(work, capsys, tmp_path):
    outside = tmp_path.parent / "elsewhere" / "missing.claim.json"
    code, out, err = run(capsys, ["check", str(outside)])
    assert code == 2 and out == ""
    assert "missing.claim.json" in err
    assert str(tmp_path.parent) not in err


# --- anchors ----------------------------------------------------------

def test_anchors():
    from showproof.claim import load_claim
    from showproof.strength import proof_strength
    from showproof.templates import TEMPLATE_NAMES, get_template
    demo = proof_strength(load_claim(os.path.join(
        ROOT, "examples", "demo", "real.claim.json")))
    assert demo["score"] == 98, demo
    junk_path = os.path.join(
        ROOT, "examples", "junks", "junk-01-bouncing-ball",
        "claim.json")
    if os.path.exists(junk_path):
        # The junks are local, untracked scraps; a clean clone
        # has only their README, so this anchor is local-only.
        junk = proof_strength(load_claim(junk_path))
        assert junk["score"] == 74, junk
    exact = {"code": 79, "video": 100, "web": 98, "api": 79,
             "document": 85, "data": 89}
    for name in TEMPLATE_NAMES:
        assert proof_strength(get_template(name))["score"] == 49
        blob = re.sub(r"REPLACE_ME[A-Z_]*",
                      "a realistic filled value here",
                      json.dumps(get_template(name)))
        assert proof_strength(json.loads(blob))["score"] \
            == exact[name]
