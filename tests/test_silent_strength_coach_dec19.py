"""Silent strength coach: one compact next-best-check token on the
receipt, only when strength <80 or a component is weak (<40%),
with a calibrated (never overpromising) estimated gain.

Run: pytest tests/test_silent_strength_coach_dec19.py
"""
import copy
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.prcomment import render_pr_comment
from showproof.report import compact_summary, compact_verdict, summarize
from showproof.strength import next_best_check, proof_strength, strength_line

STRONG = {"task": "Rendered explainer short", "max_age_seconds": 3600,
          "input_lock": {"manifest_env": "SHOWPROOF_INPUT_LOCK",
                         "manifest_sha256": "b" * 64,
                         "inputs": ["tests/test_render.py"]},
          "checks": [
              {"type": "video", "path": "out.mp4", "min_duration": 45,
               "min_width": 1080, "min_height": 1920, "has_audio": True},
              {"type": "screenshot", "path": "frame.png",
               "min_width": 1080, "min_height": 1920},
              {"type": "file", "path": "captions.srt", "min_bytes": 2000,
               "contains": "This jellyfish never dies"},
              {"type": "file", "path": "tests/test_render.py",
               "min_bytes": 200, "sha256": "a6c88971b9de857a2013a947e8512af12fa576a893fc1250929733578117e499",
               "contains": "assert"},
              {"type": "command", "command": "python3 -m pytest -q",
               "stdout_contains": "24 passed in"}]}
WEAK = {"task": "Rendered the video",
        "checks": [{"type": "file", "path": "out.mp4"}]}
RESULTS = [{"type": "file", "name": "out.mp4", "status": "pass",
            "detail": "exists", "evidence": {}}]


def test_silent_when_strong_and_no_weak_area():
    result = proof_strength(STRONG)
    assert result["score"] >= 80
    assert "next_best" not in result
    assert "next:" not in strength_line(result)
    payload = compact_summary(STRONG, RESULTS)
    assert "next_best" not in payload
    assert "next:" not in compact_verdict(STRONG, RESULTS)


def test_speaks_over_80_only_for_a_weak_area():
    claim = copy.deepcopy(STRONG)
    del claim["max_age_seconds"]  # freshness 0/10, score still >80
    result = proof_strength(claim)
    assert result["score"] >= 80
    assert result["next_best"]["check"] == "max-age-1d"
    assert "next:max-age-1d~+" in strength_line(result)


def test_weak_claim_gets_one_compact_token_everywhere():
    result = proof_strength(WEAK)
    coach = result["next_best"]
    assert coach == {"check": "add-command-test", "area": "command",
                     "est_gain": 15}
    assert "next:add-command-test~+15" in strength_line(result)
    assert compact_summary(WEAK, RESULTS)["next_best"] == \
        "add-command-test~+15"
    text = compact_verdict(WEAK, RESULTS)
    assert len(text.splitlines()) == 1  # still one line
    assert "next:add-command-test~+15" in text
    summary = summarize(WEAK, RESULTS)
    assert summary["proof_strength"]["next_best"] == coach
    assert "next:add-command-test~+15" in render_pr_comment(summary)


def test_deterministic_under_check_permutation():
    claim = {"task": "add helper", "checks": [
        {"type": "file", "path": "app.py",
         "contains": "def add(a, b): return a + b"},
        {"type": "json", "path": "out.json", "key": "status",
         "equals": "ok"}]}
    forward = proof_strength(claim)["next_best"]
    claim["checks"].reverse()
    assert proof_strength(claim)["next_best"] == forward
    assert next_best_check(proof_strength(claim)) == forward


def test_neutral_half_credit_is_never_the_suggestion():
    # Non-visual task, nothing recyclable: visual/freshness sit at
    # neutral half credit; suggesting either would gain 0.
    echo = {"task": "tests pass", "checks": [
        {"type": "command", "command": "echo ok",
         "stdout_contains": "ok"}]}
    assert proof_strength(echo)["next_best"]["check"] == "fix-command"


def test_malformed_or_forged_breakdown_stays_silent():
    for junk in (None, {}, {"score": "high"}, {"score": 10},
                 {"score": 10, "components": {}},
                 {"score": 999, "components": {}}):
        assert next_best_check(junk) is None
    # An embedded next_best is never trusted by renderers: the
    # token is recomputed from the breakdown.
    forged = proof_strength(STRONG)
    forged["next_best"] = {"check": "sk-" + "live-secret", "area": "x",
                           "est_gain": 99}
    assert "next:" not in strength_line(forged)
    forged_weak = proof_strength(WEAK)
    forged_weak["next_best"] = {"check": "sk-" + "live-secret"}
    line = strength_line(forged_weak)
    assert "sk-" + "live-secret" not in line
    assert "next:add-command-test~+15" in line


# Calibration: applying the suggested check must gain at least the
# estimated points (the estimate discounts cross-component bonus,
# so it must never overpromise), across every coach token kind.
CALIBRATION = [
    # (claim, apply the suggested check)
    ({"task": "add helper", "checks": [
        {"type": "file", "path": "app.py",
         "contains": "def add(a, b): return a + b"}]},
     lambda c: c["checks"].append(
         {"type": "command", "command": "python3 -m pytest -q",
          "stdout_contains": "24 passed in"})),
    ({"task": "tests", "max_age_seconds": 3600, "checks": [
        {"type": "file", "path": "app.py",
         "contains": "def add(a, b): return a + b"},
        {"type": "command", "command": "python3 -m pytest -q || true",
         "stdout_contains": "24 passed in"}]},
     lambda c: c["checks"][1].update(
         command="python3 -m pytest -q")),
    ({"task": "poster design", "max_age_seconds": 3600, "checks": [
        {"type": "command", "command": "python3 -m pytest -q",
         "stdout_contains": "24 passed in"},
        {"type": "text", "path": "copy.md",
         "contains": "the poster headline reads Jupiter is the "
                     "largest planet"},
        {"type": "json", "path": "meta.json", "key": "width",
         "equals": 1080}]},
     lambda c: c["checks"].append(
         {"type": "screenshot", "path": "poster.png",
          "min_width": 1080, "min_height": 1920})),
    ({"task": "add helper", "checks": [
        {"type": "file", "path": "app.py",
         "contains": "def add(a, b): return a + b"},
        {"type": "command", "command": "python3 -m pytest -q",
         "stdout_contains": "24 passed in"},
        {"type": "json", "path": "out.json", "key": "status",
         "equals": "ok"}]},
     lambda c: c.update(max_age_seconds=3600)),
    ({"task": "add helper", "max_age_seconds": 3600, "checks": [
        {"type": "command", "command": "python3 -m pytest -q",
         "stdout_contains": "24 passed in"},
        {"type": "file", "path": "app.py", "min_bytes": 500}]},
     lambda c: c["checks"].append(
         {"type": "text", "path": "README.md",
          "contains": "the add helper returns the exact sum of "
                      "both inputs"})),
    ({"task": "add helper", "max_age_seconds": 3600, "checks": [
        {"type": "file", "path": "app.py",
         "contains": "REPLACE_ME exact output sentence here"},
        {"type": "command", "command": "python3 -m pytest -q",
         "stdout_contains": "24 passed in"},
        {"type": "json", "path": "out.json", "key": "status",
         "equals": "ok"}]},
     lambda c: c["checks"][0].update(
         contains="def add(a, b): return a + b exactly")),
]


def test_estimate_never_overpromises():
    seen = set()
    for claim, apply_suggestion in CALIBRATION:
        before = proof_strength(claim)
        coach = before["next_best"]
        seen.add(coach["check"])
        improved = copy.deepcopy(claim)
        apply_suggestion(improved)
        gain = proof_strength(improved)["score"] - before["score"]
        if coach["area"] == "cap":
            # Under a binding cap the coach promises no gain
            # (a second cap may still bind); it names the cap
            # action at ~+0 instead of points a check cannot
            # earn until the cap cause is fixed.
            assert coach["est_gain"] == 0, (coach, before)
            assert gain >= 1, (coach, gain, before)
        else:
            assert gain >= coach["est_gain"] >= 1, \
                (coach, gain, before)
    assert seen == {"add-command-test", "fix-command",
                    "add-visual-dims", "max-age-1d",
                    "specific-content", "replace-placeholders"}
