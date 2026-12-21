"""Loop 107: CLI/completions round 4.

Regressions proved this round:

- Case-only typos got no did-you-mean (difflib is case-sensitive):
  CHECK, --JSON, --template CODE, completions BASH.
- `--version`/`--ver`/`-V` after a subcommand missing its
  positional lacked the top-level-flag hint other positions had;
  an exact flag after `--` suggested itself.
- Report outputs spelled `-` (--junit/--sarif/--bundle/
  --history-file, badge -o) silently created/overwrote a file
  literally named `-` instead of meaning stdout.
- Write failures were tracebacks: --help/--version/verdict to
  /dev/full and usage errors with stderr to /dev/full exited 120.
- showproof-precommit/-lint had no completions in any shell and
  answered a manual --help/--version with "no claim files given".

Plus pins: abbreviation ambiguity, --flag=value vs space, repeated
flags (last wins), dash positionals / stdin claim `-`, global-flag
position, NO_COLOR/COLUMNS/SHOWPROOF_NO_HISTORY/GITHUB_STEP_SUMMARY,
help examples parse and defaults match help text, exit codes and
stdout/stderr separation, junit/sarif confirmation lines, broken
pipe 141.

Run: pytest tests/test_loop107_cli.py
"""
import argparse
import json
import os
import shlex
import shutil
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.cli import build_parser, main  # noqa: E402
from showproof.completions import generate_completion  # noqa: E402
from showproof.precommit import (  # noqa: E402
    _CHECK_BOOL_FLAGS, _CHECK_VALUE_FLAGS, _LINT_FLAGS,
    main as precommit_main, main_lint)

ROOT = os.path.join(os.path.dirname(__file__), "..")
SRC = os.path.join(ROOT, "src")

CLAIM = {"task": "t", "checks": [
    {"type": "file", "name": "f", "path": "ev.txt",
     "min_bytes": 10, "contains": "hello"}]}


@pytest.fixture()
def work(tmp_path):
    (tmp_path / "ev.txt").write_text("hello world evidence " * 10)
    (tmp_path / "claim.json").write_text(json.dumps(CLAIM))
    return tmp_path


def cli(args, cwd, env_extra=None, inp=None):
    env = {**os.environ, "PYTHONPATH": SRC,
           "SHOWPROOF_NO_HISTORY": "1"}
    env.update(env_extra or {})
    return subprocess.run(
        [sys.executable, "-m", "showproof"] + args, cwd=cwd,
        env=env, input=inp, capture_output=True, text=True,
        timeout=60)


def main_exit(args, capsys):
    """main() argv -> (code, stdout, stderr); argparse exits too."""
    try:
        code = main(args)
    except SystemExit as exc:
        code = exc.code
    out, err = capsys.readouterr()
    return code, out, err


# --- did-you-mean ---------------------------------------------------

@pytest.mark.parametrize("args,suggestion", [
    (["CHECK", "claim.json"], "'check'"),
    (["check", "claim.json", "--JSON"], "'--json'"),
    (["completions", "BASH"], "'bash'"),
    (["init", "--template", "CODE", "z.json"], "'code'"),
    (["chek"], "'check'"),
    (["check", "--jsoon", "claim.json"], "'--json'"),
])
def test_suggestions_including_case_only_typos(args, suggestion,
                                               capsys):
    code, out, err = main_exit(args, capsys)
    assert code == 2 and out == ""
    assert f"did you mean {suggestion}" in err


@pytest.mark.parametrize("sub", [
    "check", "explain", "lint", "badge", "fix", "watch",
    "verify-dir", "completions", "doctor", "log", "init",
    "compare"])
@pytest.mark.parametrize("flag", ["--version", "--ver", "-V"])
def test_version_after_subcommand_hints_top_level(sub, flag, capsys):
    if (sub, flag) == ("log", "--ver"):
        pytest.skip("log --ver abbreviates --verify-chain; "
                    "pinned below")
    code, out, err = main_exit([sub, flag], capsys)
    assert code == 2 and out == ""
    assert "--version is a top-level flag" in err, (sub, flag, err)


def test_version_spellings_top_level(capsys):
    for args in (["--version"], ["--ver"], ["--version", "check"]):
        code, out, err = main_exit(args, capsys)
        assert code == 0 and out.startswith("showproof ")
        assert err == ""
    code, out, err = main_exit(["-V"], capsys)
    assert code == 2 and "did you mean '--version'" in err


def test_exact_flag_after_double_dash_does_not_suggest_itself(capsys):
    code, out, err = main_exit(
        ["check", "claim.json", "--", "--json"], capsys)
    assert code == 2
    assert "flags must come before --" in err
    assert "did you mean" not in err


def test_global_flag_before_subcommand_names_owner(capsys):
    code, out, err = main_exit(["--json", "check", "claim.json"],
                               capsys)
    assert code == 2
    assert "belongs to the subcommand: showproof check --json" in err
    code, out, err = main_exit(["--bogus"], capsys)
    assert code == 2 and "unrecognized arguments: --bogus" in err


# --- abbreviations, = forms, repeats --------------------------------

@pytest.mark.parametrize("flag,matches", [
    ("--j", "--json, --junit, --jobs"),
    ("--no", "--no-commands, --no-history"),
    ("--ma", "--max-age-seconds, --markdown"),
    ("--h", "--help, --history-file"),
])
def test_ambiguous_abbreviations_list_matches(flag, matches, capsys):
    code, out, err = main_exit(["check", flag, "claim.json"], capsys)
    assert code == 2 and f"ambiguous option: {flag}" in err
    assert matches in err


def test_unambiguous_abbreviation_and_equals_forms(work):
    proc = cli(["check", "--js", "claim.json"], work)
    assert proc.returncode == 0
    assert json.loads(proc.stdout)["verdict"] == "PASS"
    proc = cli(["check", "claim.json", "--bund=bundle1"], work)
    assert proc.returncode == 0
    assert (work / "bundle1" / "index.html").exists()
    proc = cli(["check", "claim.json", "--jobs=2"], work)
    assert proc.returncode == 0


@pytest.mark.parametrize("args", [
    ["check", "claim.json", "--json=true"],
    ["check", "claim.json", "--json="],
    ["check", "claim.json", "--jobs="],
    ["check", "claim.json", "--jobs", "-1"],
    ["doctor", "--strict=true"],
])
def test_bool_flag_values_and_bad_numbers_are_usage(args, capsys):
    code, out, err = main_exit(args, capsys)
    assert code == 2 and out == "" and err


def test_repeated_flags_last_value_wins(work):
    proc = cli(["check", "claim.json", "--json", "--json",
                "--jobs", "2", "--jobs", "3",
                "--bundle", "b1", "--bundle", "b2"], work)
    assert proc.returncode == 0
    assert json.loads(proc.stdout)["verdict"] == "PASS"
    assert not (work / "b1").exists()
    assert (work / "b2" / "index.html").exists()


# --- dash positionals, stdin, `-` outputs ---------------------------

def test_dash_prefixed_claim_needs_double_dash(work):
    (work / "-dash.json").write_text(json.dumps(CLAIM))
    assert cli(["check", "--", "-dash.json"], work).returncode == 0
    proc = cli(["check", "-dash.json"], work)
    assert proc.returncode == 2 and proc.stdout == ""


def test_stdin_claim_dash_is_literal_filename(work):
    # No file named `-`: stdin JSON is not read as a claim.
    proc = cli(["check", "-"], work, inp=json.dumps(CLAIM))
    assert proc.returncode == 2
    assert "-: claim file not found" in proc.stderr
    # A claim file literally named `-` verifies.
    (work / "-").write_text(json.dumps(CLAIM))
    assert cli(["check", "-"], work).returncode == 0


@pytest.mark.parametrize("args,flag", [
    (["check", "claim.json", "--junit", "-"], "--junit"),
    (["check", "claim.json", "--sarif=-"], "--sarif"),
    (["check", "claim.json", "--bundle", "-"], "--bundle"),
    (["check", "claim.json", "--history-file", "-"],
     "--history-file"),
    (["badge", "claim.json", "-o", "-"], "--output"),
    (["verify-dir", ".", "--junit", "-"], "--junit"),
    (["fix", "claim.json", "--bundle", "-"], "--bundle"),
    (["watch", "claim.json", "--history-file", "-"],
     "--history-file"),
])
def test_dash_report_output_refused_before_checks(work, args, flag):
    # A command check that would leave a marker if it ran.
    claim = {"task": "t", "checks": [
        {"type": "command", "name": "c",
         "command": "touch marker.txt", "expect_exit": 0}]}
    (work / "claim.json").write_text(json.dumps(claim))
    proc = cli(args, work)
    assert proc.returncode == 2 and proc.stdout == ""
    assert f"{flag} - is not stdout" in proc.stderr
    assert not (work / "-").exists()
    assert not (work / "marker.txt").exists()


def test_dash_output_literal_spelling_and_badge_hint(work):
    proc = cli(["check", "claim.json", "--junit", "./-"], work)
    assert proc.returncode == 0 and (work / "-").exists()
    proc = cli(["badge", "claim.json", "-o", "-"], work)
    assert proc.returncode == 2
    assert "omit -o to print the badge to stdout" in proc.stderr
    # Reading stays literal: log --history-file - reads the file.
    (work / "-").write_text("")
    proc = cli(["log", "--history-file", "-"], work)
    assert "is not stdout" not in proc.stderr


def test_init_dash_creates_literal_file(work):
    proc = cli(["init", "-"], work)
    assert proc.returncode == 0
    assert json.loads((work / "-").read_text())["checks"]


# --- env vars ---------------------------------------------------------

def test_no_color_and_force_color_never_emit_ansi(work):
    for env in ({"NO_COLOR": "1"}, {"FORCE_COLOR": "1"},
                {"TERM": "dumb"}):
        proc = cli(["check", "claim.json"], work, env)
        assert proc.returncode == 0 and "\x1b" not in proc.stdout
        proc = cli(["--help"], work, env)
        assert proc.returncode == 0 and "\x1b" not in proc.stdout


@pytest.mark.parametrize("columns", ["20", "abc", "-5", "1"])
def test_columns_garbage_help_still_works(work, columns):
    proc = cli(["--help"], work, {"COLUMNS": columns})
    assert proc.returncode == 0 and "exit codes" in proc.stdout


@pytest.mark.parametrize("value,recorded", [
    ("1", False), ("yes", False), ("true", False),
    ("0", True), ("", True), ("false", True), ("2", True),
])
def test_showproof_no_history_values(work, value, recorded):
    proc = cli(["check", "claim.json"], work,
               {"SHOWPROOF_NO_HISTORY": value})
    assert proc.returncode == 0
    history = work / ".showproof" / "history.jsonl"
    assert history.exists() is recorded


def test_github_summary_empty_env_is_unset(work):
    # Empty $GITHUB_STEP_SUMMARY: summary would print to stdout and
    # corrupt --json, so the combination is a usage error.
    proc = cli(["check", "claim.json", "--json",
                "--github-summary"], work,
               {"GITHUB_STEP_SUMMARY": ""})
    assert proc.returncode == 2 and proc.stdout == ""
    # Set: summary goes to the file, --json stdout stays parseable.
    summary = work / "summary.md"
    proc = cli(["check", "claim.json", "--json",
                "--github-summary"], work,
               {"GITHUB_STEP_SUMMARY": str(summary)})
    assert proc.returncode == 0
    assert json.loads(proc.stdout)["verdict"] == "PASS"
    assert summary.exists()


# --- help drift: examples parse, defaults named ---------------------

def _subparsers(parser):
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return dict(action.choices)
    return {}


def test_help_examples_all_parse():
    parser = build_parser()
    parsers = [parser] + list(_subparsers(parser).values())
    seen = 0
    for sub in parsers:
        for line in (sub.epilog or "").splitlines():
            line = line.strip()
            if not line.startswith("showproof "):
                continue
            # Drop the aligned comment / redirect tail.
            example = line.split("  ")[0].split(" > ")[0]
            argv = shlex.split(example)[1:]
            _ns, extra = parser.parse_known_args(argv)
            assert extra == [], (example, extra)
            seen += 1
    assert seen >= 25


def test_help_names_every_nonempty_default():
    parser = build_parser()
    for name, sub in _subparsers(parser).items():
        for action in sub._actions:
            if not action.option_strings:
                continue
            if action.default in (None, False, argparse.SUPPRESS):
                continue
            shown = str(action.default)
            if isinstance(action.default, float):
                shown = f"{action.default:g}"
            assert shown in (action.help or ""), (
                name, action.option_strings, action.default,
                action.help)


def test_every_subcommand_help_has_examples_and_exit_codes():
    for name, sub in _subparsers(build_parser()).items():
        text = sub.format_help()
        assert "examples:" in text or "install" in text, name
        assert "exit codes:" in text, name


# --- exit codes / stdout-stderr / report lines ----------------------

def test_exit_codes_and_stream_separation(work):
    proc = cli(["check", "claim.json"], work)
    assert proc.returncode == 0 and "PASS" in proc.stdout
    assert proc.stderr == ""
    (work / "ev.txt").write_text("nope")
    proc = cli(["check", "claim.json"], work)
    assert proc.returncode == 1 and "FAIL" in proc.stdout
    proc = cli(["check", "missing.json"], work)
    assert proc.returncode == 2 and proc.stdout == ""
    assert proc.stderr
    (work / "adir").mkdir()
    for sub in ("check", "explain", "lint", "badge", "fix",
                "watch"):
        proc = cli([sub, "adir"], work)
        assert proc.returncode == 2 and proc.stdout == "", sub
        assert "directory" in proc.stderr, sub


def test_junit_sarif_confirmation_lines_terminal_only(work):
    proc = cli(["check", "claim.json", "--junit", "r.xml",
                "--sarif", "r.sarif"], work)
    assert proc.returncode == 0
    assert "JUnit report: r.xml" in proc.stdout
    assert "SARIF report: r.sarif" in proc.stdout
    for fmt in ("--json", "--markdown"):
        proc = cli(["check", "claim.json", fmt,
                    "--junit", "r2.xml"], work)
        assert proc.returncode == 0
        assert "JUnit report:" not in proc.stdout
        if fmt == "--json":
            json.loads(proc.stdout)
    claims = work / "claims"
    claims.mkdir()
    claim = json.loads(json.dumps(CLAIM))
    claim["checks"][0]["path"] = "../ev.txt"
    (claims / "a-claim.json").write_text(json.dumps(claim))
    proc = cli(["verify-dir", "claims", "--junit", "v.xml",
                "--sarif", "v.sarif"], work)
    assert proc.returncode == 0
    assert "JUnit report: v.xml" in proc.stdout
    assert "SARIF report: v.sarif" in proc.stdout


# --- broken pipe / write failures -----------------------------------

@pytest.mark.parametrize("args", [
    ["--help"], ["completions", "bash"], ["check", "claim.json"],
    ["badge", "claim.json"]])
def test_broken_pipe_is_141_quiet(work, args):
    env = {**os.environ, "PYTHONPATH": SRC,
           "SHOWPROOF_NO_HISTORY": "1"}
    proc = subprocess.Popen(
        [sys.executable, "-m", "showproof"] + args, cwd=work,
        env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True)
    proc.stdout.close()
    err = proc.stderr.read()
    assert proc.wait(timeout=60) == 141
    assert "Traceback" not in err


@pytest.mark.skipif(not os.path.exists("/dev/full"),
                    reason="/dev/full unavailable on this platform")
@pytest.mark.parametrize("args", [
    ["--help"], ["--version"], ["check", "--help"],
    ["completions", "bash"], ["check", "claim.json"], ["log"]])
def test_stdout_write_failure_is_clean_exit_2(work, args):
    env = {**os.environ, "PYTHONPATH": SRC,
           "SHOWPROOF_NO_HISTORY": "1"}
    with open("/dev/full", "wb") as full:
        proc = subprocess.run(
            [sys.executable, "-m", "showproof"] + args, cwd=work,
            env=env, stdout=full, stderr=subprocess.PIPE,
            text=True, timeout=60)
    assert proc.returncode == 2, (args, proc.stderr)
    assert "Traceback" not in proc.stderr
    assert "Exception ignored" not in proc.stderr


@pytest.mark.skipif(not os.path.exists("/dev/full"),
                    reason="/dev/full unavailable on this platform")
def test_stderr_write_failure_is_clean_exit_2(work):
    env = {**os.environ, "PYTHONPATH": SRC}
    with open("/dev/full", "wb") as full:
        proc = subprocess.run(
            [sys.executable, "-m", "showproof", "check", "--bogus"],
            cwd=work, env=env, stdout=subprocess.PIPE, stderr=full,
            text=True, timeout=60)
    assert proc.returncode == 2
    assert proc.stdout == ""


# --- precommit entry points -----------------------------------------

@pytest.mark.parametrize("entry", [precommit_main, main_lint])
@pytest.mark.parametrize("args", [["--help"], ["-h"], ["--hel"],
                                  ["--version"], ["--ver"]])
def test_precommit_help_version_without_claims(entry, args, capsys):
    assert entry(args) == 0
    out, err = capsys.readouterr()
    assert out and err == ""


@pytest.mark.parametrize("entry", [precommit_main, main_lint])
def test_precommit_help_with_claims_still_refused(entry, capsys):
    assert entry(["--help", "a.claim.json"]) == 2
    out, err = capsys.readouterr()
    assert out == "" and err
    assert entry(["--json"]) == 2  # flags alone: no claim files


def test_log_ver_abbreviates_verify_chain(work):
    proc = cli(["log", "--ver"], work)
    # No sealed history in the temp dir: verify-chain exit 2,
    # proving --ver bound to --verify-chain, not --version.
    assert proc.returncode == 2
    assert "verify" in (proc.stdout + proc.stderr).lower()


def _precommit_section(script, shell):
    markers = {"bash": "# showproof-precommit /",
               "zsh": "if [[ $service == showproof-precommit ]]",
               "fish": "# showproof-precommit\n"}
    section = script[script.index(markers[shell]):]
    if shell == "zsh":
        # The dispatch block sits at the top of _showproof; the
        # rest of the script is the main CLI's completions.
        section = section[:section.index("    fi\n    local -a _prev")]
    return section


@pytest.mark.parametrize("shell", ["bash", "zsh", "fish"])
def test_completions_register_precommit_entry_points(shell):
    script = generate_completion(shell, build_parser())
    assert "showproof-precommit" in script
    assert "showproof-precommit-lint" in script
    section = _precommit_section(script, shell)
    # Every forwarded flag completes; forbidden ones never do.
    for flag in _CHECK_BOOL_FLAGS | _CHECK_VALUE_FLAGS:
        assert flag.lstrip("-") in section, (shell, flag)
    for flag in _LINT_FLAGS:
        assert flag.lstrip("-") in section
    assert "dry-run" not in section, shell
    assert "history-file" not in section, shell


def test_bash_precommit_completion_simulation(work, tmp_path):
    script = tmp_path / "comp.bash"
    script.write_text(generate_completion("bash", build_parser()))
    subprocess.run(["bash", "-n", str(script)], check=True)
    (work / "a.claim.json").write_text("{}")
    (work / "bundle1").mkdir()

    def sim(words):
        fn = ("_showproof_showproof_precommit_lint"
              if words[0].endswith("-lint")
              else "_showproof_showproof_precommit")
        quoted = " ".join(shlex.quote(w) for w in words)
        code = (f"source {shlex.quote(str(script))}; "
                f"COMP_WORDS=({quoted}); "
                f"COMP_CWORD={len(words) - 1}; {fn}; "
                "printf '%s\\n' \"${COMPREPLY[@]}\"")
        proc = subprocess.run(["bash", "-c", code], cwd=work,
                              capture_output=True, text=True,
                              timeout=30)
        assert proc.returncode == 0, proc.stderr
        return [line for line in proc.stdout.splitlines() if line]

    assert "a.claim.json" in sim(["showproof-precommit", ""])
    assert sim(["showproof-precommit", "--j"]) == [
        "--json", "--junit", "--jobs"]
    assert sim(["showproof-precommit", "--bundle", ""]) == [
        "bundle1/"]
    assert sim(["showproof-precommit", "--bund", ""]) == [
        "bundle1/"]
    assert sim(["showproof-precommit", "--bundle=bun"]) == [
        "--bundle=bundle1/"]
    assert "a.claim.json" in sim(
        ["showproof-precommit", "--json", ""])
    assert sim(["showproof-precommit", "--bogus", ""]) == []
    assert sim(["showproof-precommit-lint", "--"]) == [
        "--json", "--min-strength", "--help", "--version"]


@pytest.mark.skipif(not shutil.which("zsh"), reason="zsh not installed")
def test_zsh_script_syntax_and_compdef(tmp_path):
    script = tmp_path / "_showproof"
    script.write_text(generate_completion("zsh", build_parser()))
    assert script.read_text().splitlines()[0] == (
        "#compdef showproof showproof-precommit "
        "showproof-precommit-lint showproof-mcp")
    subprocess.run(["zsh", "-n", str(script)], check=True)
