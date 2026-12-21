"""Loop cycle 4 (feature research): `showproof log --trend`.

Research basis: agent-verification users ask for diff-vs-baseline
(what regressed / was fixed), flags for weakened or deleted checks,
notice when the judging claim itself changed, and flaky detection
from run history -- not just a list of past verdicts. History already
recorded per-check status; this feature reads it back as a diff.

Covers analyze_trend/format_trend/select_trend_entries (pure) and the
CLI surface: --trend, --claim, --fail-on-regression gate exit codes,
--json, window limit, empty/single-run histories, malformed entries.
"""
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import showproof  # noqa: E402
from showproof.history import (  # noqa: E402
    analyze_trend, format_trend, select_trend_entries)

SRC = os.path.join(os.path.dirname(__file__), "..", "src")


def _entry(ts, checks, claim="claim.json", claim_hash="a" * 64,
           task="ship it"):
    """checks: [(type, name, status), ...] -> history entry dict."""
    passed = sum(1 for _, _, status in checks if status == "pass")
    total = len(checks)
    return {
        "checked_at": ts, "task": task, "claim": claim,
        "claim_hash": claim_hash,
        "verdict": "PASS" if total and passed == total else "FAIL",
        "passed": passed, "total": total,
        "score_percent": round(100 * passed / total) if total else 0,
        "source": "check",
        "checks": [{"type": t, "name": n, "status": s}
                   for t, n, s in checks],
    }


def _hist(tmp_path, entries):
    path = tmp_path / "history.jsonl"
    path.write_text("".join(json.dumps(e) + "\n" for e in entries),
                    encoding="utf-8")
    return str(path)


def _cli(argv, cwd):
    env = dict(os.environ, PYTHONPATH=os.path.abspath(SRC))
    return subprocess.run([sys.executable, "-m", "showproof", *argv],
                          capture_output=True, text=True, cwd=str(cwd),
                          env=env)


GREEN = [("command", "tests", "pass"), ("file", "out", "pass"),
         ("image", "shot", "pass")]


# ------------------------------------------------------------- pure diff

def test_regression_fix_added_removed_still_failing():
    before = _entry("t1", [("command", "tests", "pass"),
                           ("file", "out", "fail"),
                           ("image", "shot", "pass"),
                           ("url", "page", "error")])
    after = _entry("t2", [("command", "tests", "fail"),
                          ("file", "out", "pass"),
                          ("url", "page", "fail"),
                          ("data", "rows", "pass")])
    report = analyze_trend([before, after])
    assert [c["name"] for c in report["regressions"]] == ["tests"]
    assert report["regressions"][0]["from"] == "pass"
    assert report["regressions"][0]["to"] == "fail"
    assert [c["name"] for c in report["fixes"]] == ["out"]
    assert [c["name"] for c in report["removed_checks"]] == ["shot"]
    assert report["removed_checks"][0]["was"] == "pass"
    assert [c["name"] for c in report["added_checks"]] == ["rows"]
    # error -> fail is neither a fix nor a regression: still failing.
    assert [c["name"] for c in report["still_failing"]] == ["page"]
    assert report["regressed"] is True and report["weakened"] is True
    assert report["score_delta"] == 0  # 2/4 -> 2/4, churn not progress
    text = format_trend(report)
    for marker in ("REGRESSED: tests", "REMOVED: shot",
                   "proof got smaller", "FIXED: out", "ADDED: rows",
                   "STILL FAILING: page"):
        assert marker in text, text


def test_removed_check_alone_is_weakened_not_regressed():
    # The classic fake-green: delete the failing check, verdict flips
    # to PASS, nothing was fixed. weakened must catch it.
    before = _entry("t1", [("command", "tests", "fail"),
                           ("file", "out", "pass")])
    after = _entry("t2", [("file", "out", "pass")])
    report = analyze_trend([before, after])
    assert report["latest"]["verdict"] == "PASS"
    assert report["regressed"] is False
    assert report["weakened"] is True
    assert [c["name"] for c in report["removed_checks"]] == ["tests"]


def test_claim_changed_flagged_only_when_both_hashes_present():
    same = analyze_trend([_entry("t1", GREEN), _entry("t2", GREEN)])
    assert same["claim_changed"] is False
    changed = analyze_trend([_entry("t1", GREEN),
                             _entry("t2", GREEN, claim_hash="b" * 64)])
    assert changed["claim_changed"] is True
    assert "claim changed since previous run" in format_trend(changed)
    no_hash = _entry("t1", GREEN)
    del no_hash["claim_hash"]
    assert analyze_trend([no_hash, _entry("t2", GREEN)])[
        "claim_changed"] is False


def test_flaky_needs_two_flips_one_flip_is_fix_or_regression():
    def run(ts, status):
        return _entry(ts, [("command", "tests", status),
                           ("file", "out", "pass")])
    fixed_once = analyze_trend([run("t1", "fail"), run("t2", "pass"),
                                run("t3", "pass")])
    assert fixed_once["flaky_checks"] == []
    flip_flop = analyze_trend([run("t1", "pass"), run("t2", "fail"),
                               run("t3", "pass"), run("t4", "fail")])
    assert len(flip_flop["flaky_checks"]) == 1
    flaky = flip_flop["flaky_checks"][0]
    assert flaky["name"] == "tests" and flaky["flips"] == 3
    assert flaky["runs"] == 4 and flaky["pass_rate_percent"] == 50
    assert "FLAKY: tests" in format_trend(flip_flop)


def test_flaky_absence_neither_flips_nor_resets():
    entries = [
        _entry("t1", [("command", "tests", "pass")]),
        _entry("t2", [("file", "out", "pass")]),  # tests absent
        _entry("t3", [("command", "tests", "fail")]),
        _entry("t4", [("command", "tests", "pass")]),
    ]
    report = analyze_trend(entries)
    assert [c["name"] for c in report["flaky_checks"]] == ["tests"]
    assert report["flaky_checks"][0]["runs"] == 3


def test_duplicate_check_names_diff_by_occurrence():
    before = _entry("t1", [("command", "tests", "pass"),
                           ("command", "tests", "pass")])
    after = _entry("t2", [("command", "tests", "pass"),
                          ("command", "tests", "fail")])
    report = analyze_trend([before, after])
    assert len(report["regressions"]) == 1
    assert report["regressions"][0]["occurrence"] == 2
    assert "tests (command) #2" in format_trend(report)


def test_scores_streak_pass_rate_and_sparkline():
    entries = [_entry("t1", [("file", "a", "fail")]),
               _entry("t2", GREEN),
               _entry("t3", GREEN),
               _entry("t4", GREEN)]
    report = analyze_trend(entries)
    assert report["scores"] == [0, 100, 100, 100]
    assert report["verdicts"] == ["FAIL", "PASS", "PASS", "PASS"]
    assert report["pass_rate_percent"] == 75
    assert report["current_streak"] == {"verdict": "PASS", "runs": 3}
    assert report["score_delta"] == 0
    text = format_trend(report)
    assert "checks passed %: ▁███" in text and "streak: PASS x3" in text
    assert "no check changes vs previous run" in text


def test_empty_and_single_run_reports():
    empty = analyze_trend([])
    assert empty["runs"] == 0 and empty["latest"] is None
    assert empty["regressed"] is False and empty["weakened"] is False
    assert "No showproof history yet" in format_trend(empty)
    single = analyze_trend([_entry("t1", GREEN)])
    assert single["runs"] == 1 and single["previous"] is None
    assert single["score_delta"] is None
    assert "no previous run" in format_trend(single)


def test_malformed_entries_never_crash():
    entries = [
        {"claim": "c.json", "verdict": "PASS"},  # no checks/score
        {"claim": "c.json", "verdict": "FAIL", "checks": "nope",
         "score_percent": "high", "passed": True, "total": 2},
        {"claim": "c.json", "verdict": "FAIL", "passed": 1, "total": 4,
         "checks": [42, {"status": "pass"}, {"name": "x"}]},
        "not a dict",
    ]
    report = analyze_trend(entries)
    assert report["runs"] == 3
    # bool passed is not a score; 1/4 recomputes to 25.
    assert report["scores"] == [None, None, 25]
    assert "?" in format_trend(report)


def test_select_entries_defaults_to_latest_claim_and_limits():
    entries = [_entry("t1", GREEN, claim="a.json"),
               _entry("t2", GREEN, claim="b.json"),
               _entry("t3", GREEN, claim="a.json"),
               _entry("t4", GREEN, claim="a.json")]
    selected = select_trend_entries(entries)
    assert [e["checked_at"] for e in selected] == ["t1", "t3", "t4"]
    assert [e["checked_at"] for e in
            select_trend_entries(entries, claim="b.json")] == ["t2"]
    assert [e["checked_at"] for e in
            select_trend_entries(entries, limit=2)] == ["t3", "t4"]
    assert select_trend_entries([], claim="a.json") == []
    assert select_trend_entries(entries, claim="missing.json") == []


def test_public_api_exports():
    assert showproof.analyze_trend is analyze_trend
    assert showproof.format_trend is format_trend


# ------------------------------------------------------------------- CLI

def test_cli_trend_text_and_json(tmp_path):
    hist = _hist(tmp_path, [
        _entry("2026-12-14T01:00:00Z", GREEN),
        _entry("2026-12-14T02:00:00Z",
               [("command", "tests", "fail"), ("file", "out", "pass"),
                ("image", "shot", "pass")]),
    ])
    proc = _cli(["log", "--trend", "--history-file", hist], tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "REGRESSED: tests" in proc.stdout
    assert "(-33 pts)" in proc.stdout
    proc = _cli(["log", "--trend", "--json", "--history-file", hist],
                tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    report = json.loads(proc.stdout)
    assert report["runs"] == 2 and report["regressed"] is True
    assert report["claim"] == "claim.json"


def test_cli_fail_on_regression_gate(tmp_path):
    regressed = _hist(tmp_path, [
        _entry("t1", GREEN),
        _entry("t2", [("command", "tests", "fail"),
                      ("file", "out", "pass"),
                      ("image", "shot", "pass")]),
    ])
    proc = _cli(["log", "--fail-on-regression",
                 "--history-file", regressed], tmp_path)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "REGRESSED" in proc.stdout  # gate still shows the diff

    weakened = _hist(tmp_path, [_entry("t1", GREEN),
                                _entry("t2", GREEN[:2])])
    proc = _cli(["log", "--fail-on-regression",
                 "--history-file", weakened], tmp_path)
    assert proc.returncode == 1, proc.stdout + proc.stderr

    stable = _hist(tmp_path, [_entry("t1", GREEN), _entry("t2", GREEN)])
    proc = _cli(["log", "--fail-on-regression",
                 "--history-file", stable], tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr

    improved = _hist(tmp_path, [
        _entry("t1", [("command", "tests", "fail"),
                      ("file", "out", "pass"),
                      ("image", "shot", "pass")]),
        _entry("t2", GREEN),
    ])
    proc = _cli(["log", "--fail-on-regression",
                 "--history-file", improved], tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_cli_gate_without_baseline_errors_not_vacuous_pass(tmp_path):
    single = _hist(tmp_path, [_entry("t1", GREEN)])
    proc = _cli(["log", "--fail-on-regression",
                 "--history-file", single], tmp_path)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert "no baseline" in proc.stderr
    # Plain --trend on one run is fine, just says there is no previous.
    proc = _cli(["log", "--trend", "--history-file", single], tmp_path)
    assert proc.returncode == 0 and "no previous run" in proc.stdout
    # No history at all: trend reports empty, gate errors.
    proc = _cli(["log", "--trend"], tmp_path)
    assert proc.returncode == 0 and "No showproof history" in proc.stdout
    proc = _cli(["log", "--fail-on-regression"], tmp_path)
    assert proc.returncode == 2


def test_cli_claim_filter_and_window(tmp_path):
    hist = _hist(tmp_path, [
        _entry("t1", GREEN, claim="a.json", task="task a"),
        _entry("t2", GREEN, claim="b.json", task="task b"),
        _entry("t3", [("command", "tests", "fail"),
                      ("file", "out", "pass"),
                      ("image", "shot", "pass")],
               claim="a.json", task="task a"),
    ])
    # Default trend follows the most recent entry's claim (a.json).
    proc = _cli(["log", "--trend", "--history-file", hist], tmp_path)
    assert "task a" in proc.stdout and "REGRESSED" in proc.stdout
    # --claim b.json: one run, no regression invented from a.json.
    proc = _cli(["log", "--trend", "--claim", "b.json",
                 "--history-file", hist], tmp_path)
    assert proc.returncode == 0 and "task b" in proc.stdout
    assert "no previous run" in proc.stdout
    # --claim also filters the plain log.
    proc = _cli(["log", "--claim", "b.json", "--history-file", hist],
                tmp_path)
    assert "task b" in proc.stdout and "task a" not in proc.stdout
    # -n 1 window: only the latest run, gate has no baseline.
    proc = _cli(["log", "--fail-on-regression", "-n", "1",
                 "--history-file", hist], tmp_path)
    assert proc.returncode == 2
    proc = _cli(["log", "--trend", "-n", "0",
                 "--history-file", hist], tmp_path)
    assert proc.returncode == 2


def test_cli_trend_end_to_end_real_checks(tmp_path):
    # Real history written by real `check` runs, then diffed: break
    # the evidence, re-check, trend must name the regressed check.
    evidence = tmp_path / "out.txt"
    evidence.write_text("hello proof, this is long enough\n")
    claim = tmp_path / "claim.json"
    claim.write_text(json.dumps({
        "task": "trend e2e",
        "checks": [{"type": "file", "name": "output exists",
                    "path": "out.txt", "contains": "hello proof"}],
    }))
    proc = _cli(["check", "claim.json"], tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    evidence.write_text("gone\n")
    proc = _cli(["check", "claim.json"], tmp_path)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    proc = _cli(["log", "--fail-on-regression"], tmp_path)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "REGRESSED: output exists (file)" in proc.stdout
    assert "trend e2e" in proc.stdout
