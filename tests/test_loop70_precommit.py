"""Loop cycle-70 tests: pre-commit hook adversarial round 3.

Proven before fixing (probe against a FAIL claim):

- Consumer `args: [--dry-run]` or `[--help]`/`[-h]` (and argparse
  abbreviations `--dry`, `--hel`) were forwarded to `check`, exited
  0 without a verdict, and a FAIL claim passed the hook.
- `--history-file X` was silently ignored (the hook always passes
  --no-history) — no history written, no word said.
- `--bundle`/`--junit`/`--sarif` with several claims overwrote each
  previous claim's report: a later PASS bundle/JUnit replaced the
  FAIL one. `--json` concatenated invalid JSON documents.
- The same claim listed twice executed its checks twice.
- Abbreviated value flags (`--max-age 3600`) split the value off as
  a bogus claim file.
- The manifest comment claimed require_serial stops pre-commit
  stashing unstaged changes; it does not. Stage names
  pre-commit/pre-push need pre-commit >= 3.2.0, undeclared.

Attacked and sound (pinned below): spaces/unicode/equals claim
names, `--` handling, non-claim and directory arguments (exit 2),
broken-symlink claims (exit 2), newline filename/task log forging
(escaped / rejected at load), lint rejecting check flags, history
never recorded by the hook, FAIL=1 / broken=2 precedence.
"""
import argparse
import json
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import precommit  # noqa: E402
from showproof.precommit import _split  # noqa: E402
from showproof.precommit import main as precommit_main  # noqa: E402
from showproof.precommit import main_lint as precommit_lint  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")


def _claim(directory, name="claim.json", checks=None, task="t"):
    path = directory / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "task": task,
        "checks": checks if checks is not None else [
            {"type": "file", "path": "note.txt",
             "contains": "hello"}]}), encoding="utf-8")
    return str(path)


@pytest.fixture()
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "note.txt").write_text("hello\n", encoding="utf-8")
    return tmp_path


def _fail_claim(repo):
    return _claim(repo, "fail.claim.json",
                  [{"type": "file", "path": "nope.txt"}])


# ------------------------------------------- verdict-neutralising args --

@pytest.mark.parametrize("flag", ["--dry-run", "--dry", "--help",
                                  "--hel", "-h"])
def test_dry_run_and_help_cannot_pass_a_fail_claim(repo, capsys, flag):
    fail = _fail_claim(repo)
    assert precommit_main([flag, fail]) == 2
    err = capsys.readouterr().err
    assert "not allowed in the hook" in err
    assert "without a verdict" in err


def test_history_file_is_named_error_not_silent_ignore(repo, capsys):
    good = _claim(repo)
    assert precommit_main(
        ["--history-file", "hist.jsonl", good]) == 2
    assert "never records" in capsys.readouterr().err
    assert not (repo / "hist.jsonl").exists()


def test_hook_never_records_history(repo):
    good = _claim(repo)
    assert precommit_main([good]) == 0
    assert not (repo / ".showproof" / "history.jsonl").exists()


def test_unknown_and_ambiguous_flags_rejected_before_running(
        repo, capsys):
    # A command check must not execute when the config is wrong.
    marker = repo / "ran.txt"
    claim = _claim(repo, checks=[{
        "type": "command",
        "command": f"{sys.executable} -c "
                   f"\"open('ran.txt','w').write('x')\""}])
    for argv in (["--nope", claim], ["--j", claim],
                 ["--json=true", claim], ["--bundle", claim],
                 ["--lint=true", claim]):
        assert precommit_main(argv) == 2, argv
    assert not marker.exists()
    assert "unsupported" in capsys.readouterr().err


def test_flag_table_matches_real_check_parser():
    """Every `check` flag is classified exactly once: forwarded,
    forbidden, or this test fails and forces a decision."""
    from showproof.cli import build_parser
    parser = build_parser()
    sub = next(a for a in parser._actions
               if isinstance(a, argparse._SubParsersAction))
    check_flags = {opt for action in sub.choices["check"]._actions
                   for opt in action.option_strings}
    classified = (precommit._CHECK_BOOL_FLAGS
                  | precommit._CHECK_VALUE_FLAGS
                  | set(precommit._FORBIDDEN_FLAGS))
    assert check_flags == classified, (
        check_flags ^ classified)


# ------------------------------------------------------- token splitting --

def test_abbreviated_flags_canonicalise(repo):
    good = _claim(repo)
    assert _split(["--max-age", "3600", good]) == (
        ["--max-age-seconds", "3600"], [good])
    assert _split(["--bun", "ev", good]) == (
        ["--bundle", "ev"], [good])
    assert precommit_main(["--max-age", "3600", good]) == 0
    assert precommit_main(["--no-comm", good]) == 0


def test_value_flag_forms_and_orders(repo):
    good = _claim(repo)
    assert precommit_main(["--bundle=ev", good]) == 0
    assert (repo / "ev" / "index.html").is_file()
    # flags after the claim still apply to it (consumer args precede
    # filenames, but a manual run must not silently drop them)
    assert precommit_main([good, "--no-commands"]) == 0
    assert precommit_main(
        ["--jobs", "2", "--max-age-seconds=3600", good]) == 0


def test_claim_names_with_spaces_unicode_equals(repo):
    for name in ("my claim.claim.json", "prüf.claim.json",
                 "a=b.claim.json", "-x=y.claim.json",
                 "dir with space/claim.yaml"):
        if name.endswith(".yaml"):
            path = repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                "task: t\nchecks:\n  - type: file\n"
                "    path: ../note.txt\n    contains: hello\n",
                encoding="utf-8")
            claim = str(path)
        else:
            claim = _claim(repo, name)
        assert precommit_main([claim]) == 0, name


def test_dashdash_and_nonclaim_and_directory(repo):
    good = _claim(repo)
    assert precommit_main(["--", good]) == 0
    assert precommit_main(["--", "--json"]) == 2
    assert precommit_main(["note.txt"]) == 2
    assert precommit_main(["."]) == 2
    assert precommit_main(["-"]) == 2
    assert precommit_main([""]) == 2


def test_duplicate_claim_runs_once(repo, capsys):
    claim = _claim(repo, checks=[{
        "type": "command",
        "command": f"{sys.executable} -c "
                   "\"open('count.txt','a').write('x')\""}])
    assert precommit_main([claim, claim]) == 0
    assert (repo / "count.txt").read_text() == "x"
    assert capsys.readouterr().out.count("Verdict: PASS") == 1


# --------------------------------------------------- single-output flags --

@pytest.mark.parametrize("flag", [["--bundle", "ev"],
                                  ["--junit", "j.xml"],
                                  ["--sarif", "s.sarif"],
                                  ["--json"]])
def test_single_output_flag_with_many_claims_rejected(
        repo, capsys, flag):
    fail = _fail_claim(repo)
    good = _claim(repo, "good.claim.json")
    assert precommit_main([*flag, fail, good]) == 2
    err = capsys.readouterr().err
    assert "overwrite the previous claim's report" in err
    # rejected before running: no partial report left behind
    assert not (repo / "ev").exists()
    assert not (repo / "j.xml").exists()
    assert not (repo / "s.sarif").exists()


def test_single_output_flag_with_one_claim_still_works(repo):
    fail = _fail_claim(repo)
    assert precommit_main(["--junit", "j.xml", fail]) == 1
    assert 'failures="1"' in (repo / "j.xml").read_text()


# ------------------------------------------------------------ exit codes --

def test_fail_is_1_broken_is_2_and_all_claims_run(repo, capsys):
    fail = _fail_claim(repo)
    good = _claim(repo, "good.claim.json")
    assert precommit_main([fail, good]) == 1
    out = capsys.readouterr().out
    assert out.count("Verdict:") == 2  # FAIL does not skip the rest
    broken = repo / "broken.claim.json"
    broken.write_text("{bad", encoding="utf-8")
    assert precommit_main([fail, str(broken)]) == 2


def test_broken_symlink_claim_errors_not_skips(repo):
    os.symlink("missing-target.json", repo / "broken.claim.json")
    assert precommit_main(["broken.claim.json"]) == 2


def test_newline_filename_cannot_forge_log_lines(repo, capsys):
    name = "evil\n::error::forged.claim.json"
    _claim(repo, name, [{"type": "file", "path": "nope.txt"}])
    assert precommit_main([name]) == 1
    captured = capsys.readouterr()
    for line in (captured.out + captured.err).splitlines():
        assert not line.startswith("::error::"), line


def test_lint_mode_rejects_check_and_neutralising_flags(repo):
    claim = _claim(repo)
    for argv in (["--help", claim],
                 ["--dry-run", claim],
                 ["--bundle", "ev", claim],
                 ["--no-commands", claim]):
        assert precommit_lint(argv) == 2, argv
    assert precommit_lint(["--json", claim]) in (0, 1)
    # --lint as a consumer arg downgraded the check hook to lint
    # (exit 0 on a strong-but-failing claim); both entry points
    # reject it now -- the mode comes from the entry point.
    assert precommit_main(["--lint", claim]) == 2
    assert precommit_lint(["--lint", claim]) == 2


# ---------------------------------------------------------------- manifest --

def _manifest():
    with open(os.path.join(ROOT, ".pre-commit-hooks.yaml"),
              encoding="utf-8") as fh:
        return fh.read()


def test_manifest_declares_minimum_pre_commit_version():
    manifest = _manifest()
    # stages: [pre-commit, pre-push, ...] uses the >=3.2.0 names
    assert manifest.count(
        "minimum_pre_commit_version: '3.2.0'") == 2
    assert manifest.count("stages: [pre-commit, pre-push, manual]") == 2


def test_manifest_comment_does_not_claim_serial_stops_stashing():
    manifest = _manifest()
    assert "does NOT stop pre-commit" in manifest
    assert "stashing unstaged" in manifest
    assert "require_serial: true" in manifest


def test_manifest_pattern_claim_naming_conventions():
    patterns = re.findall(r"files: '([^']+)'", _manifest())
    assert len(patterns) == 2
    for pattern in patterns:
        rx = re.compile(pattern)
        for name in ("claim.json", "claim.yaml", "claim.yml",
                     "x.claim.json", "dir/CLAIM.JSON",
                     ".claim.json", "-dash.claim.json"):
            assert rx.search(name), (pattern, name)
        # documented non-matches: rename or override files:
        for name in ("proof.json", "my-claim.json", "claims.json",
                     "claim.json.bak", "x.claim.txt"):
            assert not rx.search(name), (pattern, name)


def test_docs_cover_hook_semantics():
    with open(os.path.join(ROOT, "docs", "integrations.md"),
              encoding="utf-8") as fh:
        docs = fh.read()
    for needle in ("--no-commands", "always_run: true",
                   "--dry-run", "never records",
                   "stashes unstaged", "proof.json"):
        assert needle in docs, needle
