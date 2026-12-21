"""Loop-167: fresh-eyes round 5 (README literally, from zero).

Walked the first-run journey in a scratch dir with spaces and
unicode in its name: doctor, the example claim, init + check FAIL,
a tiny script project PASS -> break -> FAIL -> fix -> PASS, lint /
explain / badge / log / trend / fix, --min-strength, a typo in
every subcommand and flag touched, help for every subcommand,
piping, NO_COLOR/TTY, a different cwd, a claim in a subdirectory.

Confirmed defects fixed here:

- A space inside a directory name ("my proj é/…") truncated the
  embedded-path redaction match at the space: the receipt kept the
  remainder verbatim, showing a path relative to the wrong base
  locally and leaking the home prefix in a shared receipt. The
  match now extends across spaces when an ancestor that includes
  the space exists (prose after a path is never eaten).
- Copy-paste next-step hints were unquoted: `init "spaced
  name.claim.json"` said `showproof check spaced name.claim.json`
  (two arguments), and the directory-as-claim / verify-dir-on-a-
  file hints likewise. Explain already quoted; now all do. An
  init outside the working directory also named only the bare
  file, so its hint pointed at a same-named cwd file; it now says
  so and hints `<that claim file>`.
- `log --claim nosuch.json` with history present said "No
  showproof history yet", and nothing said history is per working
  directory, not per claim. Both messages (and the README) now
  say which directory's history was read.
- Duplicate-key (and other strict-JSON) claim errors named no
  file, unlike every other claim error; verify-dir over many
  claims left the author guessing which one was broken.

Probed sound, pinned below: exit codes 0/1/2 across the journey,
no colour ever (TTY or pipe, NO_COLOR moot), unambiguous flag
abbreviations run while ambiguous ones error, --min-strength is
check/verify-dir/lint only at the time (badge gained the gate
in loop 172; the pin below now asserts that gate), README's
landing-page sample strength 59, demo 98.
"""
import json
import os
import subprocess
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SRC = os.path.join(ROOT, "src")
sys.path.insert(0, SRC)

from showproof.report import redact_text, shell_quote_path  # noqa: E402


def _run(args, cwd):
    env = dict(os.environ, PYTHONPATH=SRC)
    return subprocess.run(
        [sys.executable, "-m", "showproof", *args], cwd=cwd, env=env,
        capture_output=True, text=True, timeout=120)


def _project(tmp_path):
    work = tmp_path / "my proj é"
    work.mkdir()
    (work / "greet.py").write_text('print("hello from greet")\n')
    (work / "out.txt").write_text("hello from greet\n")
    (work / "my.claim.json").write_text(json.dumps({
        "task": "greet script works",
        "checks": [
            {"type": "file", "path": "out.txt",
             "contains": "hello from greet"},
            {"type": "command", "command": "python3 greet.py",
             "stdout_contains": "hello from greet"}]}))
    return work


# ------------------------------------------- spaced-path redaction --

def test_spaced_dir_missing_evidence_shows_claim_relative(
        tmp_path, monkeypatch):
    work = _project(tmp_path)
    monkeypatch.chdir(work)
    missing = work / "REPLACE_ME" / "output.txt"
    text = redact_text(f"file does not exist: {missing} (0ms)")
    assert text == "file does not exist: REPLACE_ME/output.txt (0ms)"


def test_spaced_dir_outside_cwd_does_not_leak_home(
        tmp_path, monkeypatch):
    work = _project(tmp_path)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    missing = work / "REPLACE_ME" / "output.txt"
    text = redact_text(f"file does not exist: {missing} (0ms)")
    assert str(tmp_path) not in text
    assert "my proj" not in text
    assert text.endswith("output.txt (0ms)")


def test_redaction_never_eats_prose_after_a_path(tmp_path,
                                                 monkeypatch):
    monkeypatch.chdir(tmp_path)
    text = redact_text(
        "see /tmp/x and /tmp/y, ratio 1/2, and/or either, "
        "docs at https://example.com/a b/c")
    assert "and" in text and "1/2" in text and "and/or" in text
    assert "https://example.com/a b/c" in text


def test_windows_spaced_path_redacts_wholly(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    text = redact_text(r"at C:\Program Files\app\out.txt done")
    assert text == "at out.txt done"


def test_escaping_relative_path_in_label_redacts(tmp_path,
                                                 monkeypatch):
    monkeypatch.chdir(tmp_path)
    text = redact_text("file: ../sibling-secret/out.txt")
    assert text == "file: out.txt"


def test_spaced_final_segment_missing_file(tmp_path, monkeypatch):
    work = _project(tmp_path)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    missing = work / "out file.txt"
    text = redact_text(f"file does not exist: {missing} (0ms)")
    assert str(tmp_path) not in text
    assert "my proj" not in text


# ------------------------------------------------- copy-paste hints --

def test_shell_quote_path():
    assert shell_quote_path("claim.json") == "claim.json"
    assert shell_quote_path("my proj/claim.json") == \
        "'my proj/claim.json'"
    assert shell_quote_path("-rf.json") == "./-rf.json"
    assert shell_quote_path("it's.json") == "'it'\\''s.json'"


def test_init_hint_quotes_spaced_path(tmp_path):
    work = _project(tmp_path)
    proc = _run(["init", "spaced name.claim.json"], work)
    assert proc.returncode == 0
    assert "showproof check 'spaced name.claim.json'" in proc.stdout


def test_init_outside_cwd_hint_names_no_cwd_file(tmp_path):
    work = _project(tmp_path)
    outside = tmp_path / "outside proj"
    outside.mkdir()
    proc = _run(["init", str(outside / "c.json")], work)
    assert proc.returncode == 0
    assert "outside the working directory" in proc.stdout
    assert "showproof check <that claim file>" in proc.stdout
    assert "showproof check c.json" not in proc.stdout


def test_directory_claim_hint_quotes_spaced_dir(tmp_path):
    _project(tmp_path)
    proc = _run(["check", "my proj é"], tmp_path)
    assert proc.returncode == 2
    assert "showproof verify-dir 'my proj é'" in proc.stderr


def test_verify_dir_on_file_hint_quotes(tmp_path):
    _project(tmp_path)
    proc = _run(["verify-dir", "my proj é/my.claim.json"], tmp_path)
    assert proc.returncode == 2
    assert "showproof check 'my proj é/my.claim.json'" in proc.stderr


# ------------------------------------------------------------- log --

def test_log_claim_no_match_says_so(tmp_path):
    work = _project(tmp_path)
    assert _run(["check", "my.claim.json"], work).returncode == 0
    for args in (["log", "--claim", "nosuch.json"],
                 ["log", "--claim", "nosuch.json", "--trend"]):
        proc = _run(args, work)
        assert proc.returncode == 0
        assert "No history entries for nosuch.json" in proc.stdout
        assert "per working directory" in proc.stdout
        assert "No showproof history yet" not in proc.stdout


def test_log_empty_names_the_directory_scope(tmp_path):
    proc = _run(["log"], tmp_path)
    assert proc.returncode == 0
    assert "No showproof history yet in this directory" \
        in proc.stdout


def test_history_is_per_working_directory(tmp_path):
    work = _project(tmp_path)
    assert _run(["check", "my.claim.json"], work).returncode == 0
    assert (work / ".showproof" / "history.jsonl").is_file()
    proc = _run(["log"], tmp_path)
    assert "No showproof history yet" in proc.stdout


# --------------------------------------------------- claim errors --

def test_duplicate_key_error_names_the_file(tmp_path):
    (tmp_path / "dup.json").write_text(
        '{"task":"t","task":"u","checks":'
        '[{"type":"file","path":"x"}]}')
    proc = _run(["check", "dup.json"], tmp_path)
    assert proc.returncode == 2
    assert "dup.json: duplicate key 'task'" in proc.stderr


# ---------------------------------------------- probed-smooth pins --

def test_journey_exit_codes_and_no_colour(tmp_path):
    work = _project(tmp_path)
    proc = _run(["check", "my.claim.json"], work)
    assert proc.returncode == 0 and "Verdict: PASS" in proc.stdout
    assert "\x1b[" not in proc.stdout
    (work / "out.txt").write_text("broken\n")
    proc = _run(["check", "my.claim.json"], work)
    assert proc.returncode == 1 and "Verdict: FAIL" in proc.stdout
    (work / "out.txt").write_text("hello from greet\n")
    proc = _run(["check", "my.claim.json", "--min-strength", "99"],
                work)
    assert proc.returncode == 1
    assert "Strength gate: FAIL" in proc.stdout
    proc = _run(["chek", "my.claim.json"], work)
    assert proc.returncode == 2
    assert "did you mean 'check'" in proc.stderr


def test_flag_abbreviation_unambiguous_runs_ambiguous_errors(
        tmp_path):
    work = _project(tmp_path)
    proc = _run(["check", "my.claim.json", "--bund", "ev"], work)
    assert proc.returncode == 0
    assert (work / "ev" / "index.html").is_file()
    proc = _run(["check", "my.claim.json", "--no"], work)
    assert proc.returncode == 2
    assert "ambiguous option" in proc.stderr


def test_badge_min_strength_gate_fails_weak_pass(tmp_path):
    # Supersedes this round's "badge refuses --min-strength"
    # pin: loop 172 gave badge the gate, so a weak PASS under
    # the bar is a red FAIL badge (exit 1), never green, while
    # the same claim without the gate passes.
    work = _project(tmp_path)
    proc = _run(["badge", "my.claim.json", "--min-strength", "75"],
                work)
    assert proc.returncode == 1
    assert "FAIL" in proc.stdout
    assert "strength gate FAILED" in proc.stdout
    assert "vs min 75" in proc.stdout
    proc = _run(["badge", "my.claim.json"], work)
    assert proc.returncode == 0
    assert "PASS" in proc.stdout


def test_readme_landing_sample_strength_is_59(tmp_path):
    claim = {
        "task": "Build the landing page",
        "checks": [
            {"type": "file", "path": "index.html", "min_bytes": 100,
             "contains": "Get started"},
            {"type": "command", "command": "python3 -m pytest -q",
             "expect_exit": 0},
            {"type": "image", "path": "shot.png", "min_width": 800}]}
    (tmp_path / "landing.json").write_text(json.dumps(claim))
    proc = _run(["lint", "landing.json"], tmp_path)
    assert "Proof strength: 59/100 (moderate)" in proc.stdout
