"""Loop 74: lint/explain adversarial round 3.

New semantics since round 2 (stdout_not_contains, max_changed_
fraction, identity re-verify, exists:false combos, lookalike
folding, structural not_static, operator freshness ceiling) must
be described by explain and judged by lint: checks that cannot
pass (self-compare, contradictory needles), bounds too loose to
catch a wrong page, and secret-shaped text that would leak with
a shared claim/bundle. Honest anchors stay lint-clean.
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.claim import Claim, ClaimError, load_claim, parse_claim
from showproof.explain import explain_claim, explain_text, lint_claim

ROOT = os.path.join(os.path.dirname(__file__), "..")
STRONG = {"type": "file", "path": "a.txt", "min_bytes": 500,
          "contains": "specific content here"}
TESTS = {"type": "command", "command": "pytest -q",
         "min_tests_passed": 20}


def _claim(checks, **kw):
    data = {"task": "do the thing", "claim": "the thing is proven",
            "max_age_seconds": 3600, "checks": checks}
    data.update(kw)
    if "input_lock" not in data:
        _locked = [c["path"] for c in checks
                   if isinstance(c, dict)
                   and isinstance(c.get("path"), str)
                   and ("test_" in c["path"]
                        or "/tests/" in c["path"])]
        if _locked:
            data["input_lock"] = {
                "manifest_env": "SHOWPROOF_INPUT_LOCK",
                "manifest_sha256": "b" * 64, "inputs": _locked}
    return parse_claim(data)


def _messages(warnings):
    return " | ".join(w["message"] for w in warnings)


def test_explain_describes_stdout_not_contains_and_truncation():
    claim = _claim([
        {"type": "command", "command": "pytest -q",
         "stdout_not_contains": ["Traceback", "FAILED"],
         "stderr_not_contains": "warning: deprecated",
         "min_tests_passed": 20},
        STRONG])
    entry = explain_claim(claim)["checks"][0]
    will = " | ".join(entry["will_verify"])
    could = " | ".join(entry["could_fail"])
    assert "stdout does not contain 'Traceback'" in will
    assert "stderr does not contain 'warning: deprecated'" \
        in will
    assert "lookalike" in will
    # Truncated capture FAILs as unverifiable, never passes on a
    # prefix — explain must say so for both the forbidden
    # needles and the test-count bounds.
    assert "truncated past the searched capture" in could
    assert "cannot be verified from a prefix" in could


def test_replace_me_in_not_contains_gates_is_not_a_placeholder():
    # Code-template-shaped anchor (strength 93): REPLACE_ME inside
    # not_contains gates is a forbidden needle, not a placeholder,
    # and the claim otherwise clears the --min-strength 80 gate.
    claim = _claim([
        {"type": "file", "path": "src/module.py",
         "min_bytes": 500,
         "contains": "def handle_checkout(order_id):",
         "not_contains": ["TODO", "REPLACE_ME"]},
        {"type": "file", "path": "tests/test_module.py",
         "min_bytes": 200, "sha256": "a" * 64,
         "contains": ["test_checkout_total_is_exact", "assert"]},
        {"type": "command",
         "command": "python3 -m pytest tests -q",
         "expect_exit": 0, "stdout_contains": "passed",
         "stdout_not_contains": ["Traceback", "REPLACE_ME"],
         "stderr_not_contains": ["REPLACE_ME"],
         "min_tests_passed": 20, "max_tests_skipped": 0},
        {"type": "command",
         "command": "python3 -m app --checkout-demo",
         "expect_exit": 0,
         "stdout_contains": "checkout total computed correctly"}])
    assert lint_claim(claim) == [], lint_claim(claim)


def test_lint_warns_self_compare_diff_and_baseline():
    diff = _claim([{"type": "diff", "before": "./a.png",
                    "after": "a.png"}, STRONG])
    assert "same file" in _messages(lint_claim(diff))
    shot = _claim([{"type": "screenshot", "path": "shot.png",
                    "baseline": "./shot.png", "min_width": 800},
                   STRONG])
    assert "baseline is the screenshot itself" in \
        _messages(lint_claim(shot))


def test_lint_warns_loose_match_bounds_but_not_tight_combos():
    loose_diff = _claim([{"type": "diff", "before": "a.png",
                          "after": "b.png", "max_mean_diff": 100},
                         STRONG])
    assert "too loose" in _messages(lint_claim(loose_diff))
    # same_dimensions must not rescue a trivial changed bound.
    trivial = _claim([{"type": "diff", "before": "a.png",
                       "after": "b.png",
                       "max_changed_fraction": 1,
                       "same_dimensions": True}, STRONG])
    assert "trivial" in _messages(lint_claim(trivial))
    loose_shot = _claim([{"type": "screenshot", "path": "s.png",
                          "baseline": "b.png", "min_width": 800,
                          "max_mean_diff": 200}, STRONG])
    assert "too loose" in _messages(lint_claim(loose_shot))
    # A tight changed-fraction bound makes a loose mean bound a
    # real combo; an absent mean bound defaults to 2.0, so a
    # loose changed-fraction alone is still bound.
    for check in (
            {"type": "diff", "before": "a.png", "after": "b.png",
             "max_mean_diff": 200, "max_changed_fraction": 0.01},
            {"type": "diff", "before": "a.png", "after": "b.png",
             "max_changed_fraction": 0.99},
            {"type": "screenshot", "path": "s.png",
             "baseline": "b.png", "min_width": 800,
             "max_changed_fraction": 0.99},
            # Prove-a-change: wide max with a positive min is
            # the documented form, not a loose match claim.
            {"type": "diff", "before": "a.png", "after": "b.png",
             "max_mean_diff": 255, "min_mean_diff": 5}):
        msgs = _messages(lint_claim(_claim([check, STRONG])))
        assert "too loose" not in msgs, (check, msgs)
        assert "trivial" not in msgs, (check, msgs)


def test_lint_warns_contradictory_and_tiny_forbidden_needles():
    for check in (
            {"type": "file", "path": "a.txt", "min_bytes": 500,
             "contains": "deployment complete",
             "not_contains": "deployment"},
            {"type": "command", "command": "pytest -q",
             "stdout_contains": "all tests passed",
             "stdout_not_contains": "tests passed"},
            {"type": "url", "url": "https://example.com/",
             "contains": "welcome home page",
             "not_contains": "welcome"}):
        # Settled (loop297/303): contradictory needles are now
        # REJECTED at load, a stronger guard than this round's
        # lint warning -- no evidence can pass both, so the
        # claim never reaches lint. Pin the rejection, and keep
        # the lint pin for a raw Claim bypassing validation
        # (defense in depth, the bidi/huge-name pattern).
        with pytest.raises(ClaimError, match="contradicts"):
            _claim([check, STRONG])
        raw = Claim(task="do the thing", max_age_seconds=3600,
                    checks=[check, STRONG])
        msgs = _messages(lint_claim(raw))
        assert "contradictory needles" in msgs, (check, msgs)
    tiny = _claim([{"type": "command", "command": "pytest -q",
                    "min_tests_passed": 20,
                    "stdout_not_contains": "e"}, STRONG])
    assert "can scarcely pass" in _messages(lint_claim(tiny))


def test_lint_warns_secret_shaped_text_without_echoing_it():
    secret = "sk-" + "live-1234567890abcdef1234567890"
    claim = _claim([
        {"type": "file", "path": "a.txt", "min_bytes": 500,
         "contains": secret}, TESTS],
        task="deploy the service")
    warnings = lint_claim(claim)
    assert "looks like it contains a secret" in _messages(warnings)
    assert secret not in json.dumps(warnings)
    # Known-token shapes are secrets even unlabelled: explain
    # must not echo them back into shared output.
    assert secret not in explain_text(claim)
    assert secret not in json.dumps(explain_claim(claim))
    task_claim = _claim([STRONG, TESTS],
                        task=f"deploy with {secret}")
    assert "task/claim text looks like it contains a secret" in \
        _messages(lint_claim(task_claim))
    # Prose about passwords is not a secret.
    prose = _claim([dict(STRONG,
                         contains="password reset email sent"),
                    TESTS],
                   task="fix the password reset flow")
    assert "secret" not in _messages(lint_claim(prose))


def test_lint_freshness_window_uses_effective_per_check_limit():
    # Huge claim-level window every fresh check tightens: dead
    # text, not a freshness hole.
    tightened = _claim([dict(STRONG, max_age_seconds=3600), TESTS],
                       max_age_seconds=99999999)
    assert "freshness limit in name only" not in \
        _messages(lint_claim(tightened))
    # Huge per-check window under a tight claim-level limit is
    # the real hole (per-check overrides in the engine).
    loosened = _claim([dict(STRONG, max_age_seconds=99999999),
                       TESTS], max_age_seconds=3600)
    assert "freshness limit in name only" in \
        _messages(lint_claim(loosened))


def test_explain_new_semantics_notes():
    claim = _claim([
        {"type": "video", "path": "v.mp4", "min_duration": 60,
         "min_width": 1080, "not_static": True},
        {"type": "video-score", "path": "v.mp4", "min_score": 80,
         "captions_burned": True, "timeout": 600},
        {"type": "data", "path": "d.csv", "min_rows": 100,
         "columns": ["id"], "column_types": {"id": "int"}},
        STRONG])
    info = explain_claim(claim)
    text = json.dumps(info)
    assert "structural change" in text
    assert "brightness pulsing" in text
    assert "captions are declared burned-in" in text
    assert "scoring runs longer than the timeout (600s)" in text
    assert "non-null values are int typed" in text
    assert "no non-null values to prove the type" in text
    # Operator ceiling + identity re-verify are verdict rules
    # explain must not omit.
    assert "--max-age-seconds ceiling" in text
    assert "identity re-verify" in info["note"]


def test_explain_rerun_command_quotes_dash_path():
    claim = _claim([STRONG, TESTS])
    claim.source_path = "-rf.json"
    assert "showproof check ./-rf.json" in explain_text(claim)
    claim.source_path = "my claim's file.json"
    assert "showproof check 'my claim'\\''s file.json'" in \
        explain_text(claim)


def test_honest_anchors_stay_lint_clean():
    api = _claim([
        {"type": "url", "url": "http://localhost:8080/users/1",
         "expect_status": 200,
         "headers": {"Accept": "application/json"},
         "contains": ["\"email\"", "ada@example.com"],
         "not_contains": ["Traceback"]},
        {"type": "url", "url": "http://localhost:8080/users/999999",
         "expect_status": 404, "contains": "\"error\""},
        {"type": "json", "path": "response.json", "key": "email",
         "equals": "ada@example.com"},
        {"type": "file", "path": "src/api.py", "min_bytes": 500,
         "contains": "def get_user", "not_contains": "TODO"},
        {"type": "command", "command": "python3 -m pytest tests -q",
         "stdout_contains": "passed",
         "stdout_not_contains": "Traceback",
         "min_tests_passed": 25, "max_tests_skipped": 0}],
        task="users API endpoint built", max_age_seconds=3600,
        input_lock={"manifest_env": "SHOWPROOF_INPUT_LOCK",
                    "manifest_sha256": "b" * 64,
                    "inputs": ["tests/test_api.py"]})
    assert lint_claim(api) == [], lint_claim(api)
    # Tracked video example stays lint-clean. (The old fixture
    # here was the gitignored junk-01 claim: generic video/audio
    # bounds plus a self sha pin, no check mentioning the
    # bouncing ball/bells/nest it claimed -- exactly the
    # false-pass shape the coverage cap now warns on, and CI
    # never saw the file to catch the stale assumption.)
    video_path = os.path.join(
        ROOT, "examples", "02-video-task.claim.json")
    assert lint_claim(load_claim(video_path)) == []
    # Honest rm of one file is not a dangerous command (same
    # code-template-shaped anchor, strength 93, rm prefix added).
    rm = _claim([
        {"type": "file", "path": "src/module.py",
         "min_bytes": 500,
         "contains": "def handle_checkout(order_id):",
         "not_contains": "TODO"},
        {"type": "file", "path": "tests/test_module.py",
         "min_bytes": 200, "sha256": "a" * 64,
         "contains": ["test_checkout_total_is_exact", "assert"]},
        {"type": "command",
         "command": "rm tmp.txt && python3 -m pytest tests -q",
         "expect_exit": 0, "stdout_contains": "passed",
         "stdout_not_contains": "Traceback",
         "min_tests_passed": 20, "max_tests_skipped": 0},
        {"type": "command",
         "command": "python3 -m app --checkout-demo",
         "expect_exit": 0,
         "stdout_contains": "checkout total computed correctly"}])
    assert lint_claim(rm) == [], lint_claim(rm)
