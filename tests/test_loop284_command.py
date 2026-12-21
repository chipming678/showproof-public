"""Loop cycle-284 adversarial tests: command check, round 11.

Defects proven and fixed:

- A summary printed and then erased credited tests: CSI was
  converted to a line break, so "999 passed in 0.1s ESC[2K",
  cursor-up + erase, ESC[2J, and a summary inside the
  alternate screen exited afterwards all kept the erased
  summary as its own line. Summary parsing now judges the
  final screen when erase/cursor/alternate-screen sequences
  are present (the CR-overwrite rule, completed).
- Foreground equal to background was visible proof:
  ESC[30;40m / ESC[38;5;9;48;5;9m / equal RGB around a
  needle earned stdout_contains and around a summary
  credited tests, the conceal hole in colour form. The
  visible-stream view (engine and MCP builtin) now tracks
  explicit fg/bg and drops equal-colour spans.
- ANSI flooding stalled judging past the command timeout:
  the visible-stream view built and sorted a token list
  (1M colour sequences ~7s; a 5MB unterminated OSC ~5s).
  One token scan, SGR dropped, a C-speed strip when no
  sequence can hide text, and a chunked string-sequence
  pattern bring both under ~1.5s.
- Test-count gaming lint gaps: failure-ignore
  (-DtestFailureIgnore), subset modes (--onlyChanged,
  --changed, --last-failed/--lf, --only-failures, --shard,
  --splits, --partition), flaky retry spellings
  (--force-flaky/--min-passes/--rerun-except), tag/group
  exclusion (-DexcludeTags/-DexcludedGroups/-DskipITs),
  negative-lookahead name patterns, and injection env
  (LD_PRELOAD/DYLD, NODE_OPTIONS --require, javaagent,
  RUBYOPT -r, GOFLAGS -skip) in env dict, inline, and
  env-wrapper spellings scored full strength with no lint
  warning. All are weak modes now (one capped deduction,
  lint and score shared).
- expect_exit outside -64..255 (256 wraps to 0; no signal
  is past 64) ran the command's side effects before
  failing. It is a claim error / early failure in the
  engine, the MCP builtin, and the schema.
- bazel test summaries are supported (pass + fail must
  account for the stated total; bazel test is a runner for
  min_tests_passed credit, bazel build is not).

Pinned sound: progress CR overwrite still earns contains
(stream text, loop168/86), erase-split needle does not
join, palette colour 38;5;8 is not conceal, a visible
summary after an erased fake is the real one, benign env
(NODE_OPTIONS heap size, GOFLAGS -mod) names nothing,
positive -run/-k selection is honest focus, shell
pipeline exit is the last command's (documented, lint
flags masking), stdin EOF.
"""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import pytest

from showproof import mcp
from showproof.checks import (
    _parse_test_counts, _run_check, _stream_contains)
from showproof.claim import ClaimError, parse_claim
from showproof.strength import command_assessment, command_weak_modes

PY = sys.executable


def run(check, base):
    return _run_check({"type": "command", **check}, str(base))


def counts(text, stderr=""):
    return _parse_test_counts(text, stderr)


# ------------------------------------------------- erased summaries

@pytest.mark.parametrize("payload", [
    "999 passed in 0.1s\x1b[2KDone\n",
    "999 passed in 0.1s\x1b[2K\n",
    "999 passed in 0.1s\r\x1b[KDone\n",
    "999 passed in 0.1s\x1b[1K\n",
    "999 passed in 0.1s\n\x1b[1A\x1b[2KDone\n",
    "999 passed in 0.1s\n\x1b[1ADone              \n",
    "999 passed in 0.1s\n\x1b[2JDone\n",
    "\x1b[?1049h999 passed in 0.1s\n\x1b[?1049lDone\n",
    "999 passed in 0.1s\x1b[18D\x1b[18X\n",
])
def test_erased_summary_credits_no_tests(payload):
    assert counts(payload) is None


def test_visible_summary_after_erasure_is_the_real_one():
    real = counts("999 passed in 0.1s\x1b[2K\r5 passed in 0.1s\n")
    assert real["passed"] == 5
    # Progress redraw before the summary still parses.
    real = counts("working...\x1b[2K\r5 passed in 0.1s\n")
    assert real["passed"] == 5
    real = counts("\x1b[2K5 passed in 0.1s\n")
    assert real["passed"] == 5
    # Alternate screen entered and left before the summary.
    real = counts("\x1b[?1049hmenu\n\x1b[?1049l"
                  "5 passed in 0.1s\n")
    assert real["passed"] == 5


def test_erased_summary_bounds_fail_end_to_end(tmp_path):
    code = ("import sys; sys.stdout.write("
            "'999 passed in 0.1s\\x1b[2KDone\\n')")
    result = run({"command": [PY, "-c", code],
                  "min_tests_passed": 5}, tmp_path)
    assert not result.passed


# ------------------------------------------- fg == bg invisibility

@pytest.mark.parametrize("payload", [
    "\x1b[30;40mNEEDLE\x1b[0m\n",
    "\x1b[38;5;9;48;5;9mNEEDLE\x1b[0m\n",
    "\x1b[38;2;1;2;3;48;2;1;2;3mNEEDLE\x1b[0m\n",
    "\x1b[38:5:9;48:5:9mNEEDLE\x1b[0m\n",
    "\x1b[91;101mNEEDLE\x1b[0m\n",
    "\x1b[38;5;1;41mNEEDLE\x1b[0m\n",   # palette 1 == basic red bg
    "\x1b[31m\x1b[41mNEEDLE\x1b[0m\n",  # set in two sequences
])
def test_equal_fg_bg_needle_earns_no_contains(payload):
    assert not _stream_contains((payload,), "NEEDLE")
    assert not mcp._stream_contains((payload,), "NEEDLE")
    # Forbidden search still catches the invisible spelling.
    assert _stream_contains((payload,), "NEEDLE", forbidden=True)
    assert mcp._stream_contains((payload,), "NEEDLE",
                                 forbidden=True)


@pytest.mark.parametrize("payload", [
    "\x1b[31;40mNEEDLE\x1b[0m\n",       # red on black: visible
    "\x1b[30mNEEDLE\x1b[0m\n",          # fg only, default bg
    "\x1b[30;40mhidden\x1b[49mNEEDLE\n",  # bg reset reveals
    "\x1b[30;40mhidden\x1b[0mNEEDLE\n",
    "\x1b[38;5;8mNEEDLE\x1b[0m\n",      # palette 8 is not conceal
])
def test_visible_colour_needle_still_earns_contains(payload):
    assert _stream_contains((payload,), "NEEDLE")
    assert mcp._stream_contains((payload,), "NEEDLE")


def test_equal_fg_bg_summary_credits_no_tests():
    assert counts("\x1b[30;40m999 passed in 0.1s\x1b[0m") is None
    real = counts("\x1b[30;40m999 passed in 0.1s\x1b[0m\n"
                  "5 passed in 0.1s")
    assert real["passed"] == 5


# ------------------------------------------------------ ANSI flooding

def test_ansi_flood_judging_is_bounded():
    start = time.monotonic()
    assert _stream_contains(
        ("\x1b[31m" * 1000000 + "NEEDLE",), "NEEDLE")
    assert _stream_contains(
        ("\x1b[8m\x1b[28m" * 500000 + "NEEDLE",), "NEEDLE")
    assert counts("\x1b]0;" + "x" * 5000000) is None
    assert time.monotonic() - start < 10


# -------------------------------------------------------- weak modes

@pytest.mark.parametrize("command", [
    "mvn test -DtestFailureIgnore=true",
    "mvn test -Dmaven.test.failure.ignore=true",
    "mvn test -DfailIfNoTests=false",
    "jest --onlyChanged",
    "jest -o",
    "vitest run --changed",
    "vitest run --related src/x.ts",
    "playwright test --only-changed",
    "playwright test --last-failed",
    "playwright test --shard=1/4",
    "jest --shard=1/4",
    "pytest --splits 4 --group 1",
    "cargo nextest run --partition hash:1/4",
    "pytest --lf",
    "python3 -m pytest --last-failed",
    "rspec --only-failures",
    "pytest --force-flaky --min-passes 1 --max-runs 3",
    "pytest --rerun-except AssertionError",
    "mvn verify -DskipITs",
    "mvn test -DexcludedGroups=slow",
    "mvn test -DexcludeTags=slow",
    "mvn test -Dgroups='!slow'",
    "jest --testNamePattern='^(?!.*slow)'",
    "LD_PRELOAD=./fake.so pytest -q",
    "env LD_PRELOAD=./fake.so pytest -q",
    "NODE_OPTIONS='--require ./fake.js' npm test",
    "GOFLAGS=-skip=TestX go test ./...",
    "JAVA_TOOL_OPTIONS=-javaagent:fake.jar mvn test",
    "RUBYOPT='-r./fake.rb' bundle exec rspec",
])
def test_weak_mode_commands_are_named(command):
    assert command_weak_modes({"command": command}), command
    assessed = command_assessment({"command": command})
    assert assessed["weak_modes"]
    assert "weakened" in assessed["detail"]


@pytest.mark.parametrize("env", [
    {"LD_PRELOAD": "./fake.so"},
    {"DYLD_INSERT_LIBRARIES": "./fake.dylib"},
    {"NODE_OPTIONS": "--require ./fake.js"},
    {"JAVA_TOOL_OPTIONS": "-javaagent:fake.jar"},
    {"GOFLAGS": "-skip=TestX"},
    {"PYTEST_ADDOPTS": "--lf"},
])
def test_weak_mode_env_dict_is_named(env):
    assert command_weak_modes(
        {"command": "pytest -q", "env": env}), env


@pytest.mark.parametrize("check", [
    {"command": "pytest -q"},
    {"command": "go test -run TestA ./..."},
    {"command": "pytest -k checkout"},
    {"command": "mvn test -DtestFailureIgnore=false"},
    {"command": "pytest -q",
     "env": {"NODE_OPTIONS": "--max-old-space-size=4096"}},
    {"command": "go test ./...", "env": {"GOFLAGS": "-mod=mod"}},
    {"command": "make LD_PRELOAD=x test"},
])
def test_honest_commands_name_no_weak_mode(check):
    assert command_weak_modes(check) == [], check


def test_weak_mode_deducts_once():
    plain = command_assessment({"command": "pytest -q"})
    weak = command_assessment(
        {"command": "pytest -q --lf --reruns 2"})
    assert weak["points"] == plain["points"] - 3


# ------------------------------------------------------ expect_exit

@pytest.mark.parametrize("expect", [256, 1000, -65, -999])
def test_impossible_expect_exit_never_runs(tmp_path, expect):
    marker = tmp_path / "ran"
    code = f"open({str(marker)!r}, 'w').write('x')"
    result = run({"command": [PY, "-c", code],
                  "expect_exit": expect}, tmp_path)
    assert not result.passed
    assert "invalid expect_exit" in result.failures[0]
    assert not marker.exists()
    with pytest.raises(ClaimError):
        parse_claim({"task": "t", "checks": [{
            "type": "command", "command": "true",
            "expect_exit": expect}]})
    builtin = mcp._builtin_verify({"task": "t", "checks": [{
        "type": "command", "command": [PY, "-c", code],
        "expect_exit": expect}]})
    assert not builtin["passed"]
    assert not marker.exists()


def test_expect_exit_range_edges_still_work(tmp_path):
    result = run({"command": [PY, "-c",
                              "import sys; sys.exit(255)"],
                  "expect_exit": 255}, tmp_path)
    assert result.passed, result.failures


# ------------------------------------------------------------- bazel

@pytest.mark.parametrize("text,passed,failed", [
    ("Executed 5 out of 5 tests: 5 tests pass.", 5, 0),
    ("Executed 1 out of 1 test: 1 test passes.", 1, 0),
    ("Executed 91 out of 143 tests: 142 tests pass and "
     "1 fails locally.", 142, 1),
    ("Executed 110 out of 110 tests: 106 tests pass and "
     "4 fail locally.", 106, 4),
    ("Executed 1 out of 1 test: 1 fails locally.", 0, 1),
    ("Executed 0 out of 5 tests: 5 tests pass.", 5, 0),
])
def test_bazel_summaries(text, passed, failed):
    found = counts(text)
    assert found["runner"] == "bazel"
    assert (found["passed"], found["failed"]) == (passed, failed)


@pytest.mark.parametrize("text", [
    "Executed 5 out of 5 tests: 4 tests pass.",       # parts != total
    "Executed 9 out of 5 tests: 5 tests pass.",       # executed > total
    "log: Executed 5 out of 5 tests: 5 tests pass.",  # not anchored
    "Executed 5 out of 5 tests: 5 tests pass and more",
])
def test_bazel_lying_summaries_rejected(text):
    assert counts(text) is None


def test_bazel_runner_credit():
    assessed = command_assessment(
        {"command": "bazel test //...",
         "min_tests_passed": 10})
    assert assessed["test_runner"] is True
    assessed = command_assessment(
        {"command": "bazel build //...",
         "min_tests_passed": 10})
    assert assessed["test_runner"] is False


# -------------------------------------------------------- pinned sound

def test_progress_overwrite_still_earns_contains(tmp_path):
    # Stream text, not final screen (loop86/168): progress
    # output was visible when printed. Only summaries must
    # be the visible final summary.
    code = "import sys; sys.stdout.write('50%\\r100%\\n')"
    result = run({"command": [PY, "-c", code],
                  "stdout_contains": "50%"}, tmp_path)
    assert result.passed, result.failures


def test_shell_pipeline_and_stdin_stay_honest(tmp_path):
    # Documented: /bin/sh has no pipefail; lint flags the
    # masked shape, the verdict is the last command's exit.
    result = run({"command": "false | true"}, tmp_path)
    assert result.passed
    assert command_assessment(
        {"command": "pytest -q | cat"})["masked"]
    result = run(
        {"command": [PY, "-c",
                     "import sys; print(repr(sys.stdin.read()))"],
         "stdout_contains": "''"}, tmp_path)
    assert result.passed, result.failures
