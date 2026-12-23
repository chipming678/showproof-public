"""Proof strength: weak claims score <50 and get warned everywhere.

Run: pytest tests/test_strength.py OR python3 tests/test_strength.py
"""
import json
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.claim import parse_claim
from showproof.explain import lint_claim, lint_text
from showproof.report import summarize, terminal_verdict
from showproof.strength import proof_strength, strength_line

ROOT = os.path.join(os.path.dirname(__file__), "..")

WEAK = {"task": "Rendered the video",
        "checks": [{"type": "file", "path": "out.mp4"}]}
ECHO = {"task": "tests pass",
        "checks": [{"type": "command", "command": "echo ok",
                    "stdout_contains": "ok"}]}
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
CODE = {"task": "add helper", "max_age_seconds": 3600,
        "input_lock": {"manifest_env": "SHOWPROOF_INPUT_LOCK",
                       "manifest_sha256": "b" * 64,
                       "inputs": ["tests/test_app.py"]},
        "checks": [
            {"type": "file", "path": "app.py",
             "contains": "def add(a, b): return a + b"},
            {"type": "file", "path": "tests/test_app.py",
             "min_bytes": 200, "sha256": "a6c88971b9de857a2013a947e8512af12fa576a893fc1250929733578117e499",
             "contains": "assert"},
            {"type": "command", "command": "python3 -m pytest -q",
             "min_tests_passed": 24, "max_tests_skipped": 0,
             "stdout_contains": "24 passed in"},
            {"type": "json", "path": "out.json", "key": "status",
             "equals": "ok"}]}


def test_weak_claim_scores_under_50():
    for data in (WEAK, ECHO):
        result = proof_strength(parse_claim(data))
        assert result["score"] < 50 and result["weak"]
        assert result["grade"] == "weak"
        assert result["suggestions"]


def test_strong_claim_scores_high():
    result = proof_strength(parse_claim(STRONG))
    assert result["score"] >= 85 and not result["weak"]
    assert result["components"]["visual"]["points"] == 15
    assert result["components"]["freshness"]["points"] == 10
    assert result["components"]["command"]["points"] == 20


def test_code_claim_can_be_strong_without_screenshot():
    result = proof_strength(parse_claim(CODE))
    assert result["score"] >= 75, result
    assert not any("visual evidence" in s for s in result["suggestions"])


def test_components_sum_to_score_and_cap_100():
    for data in (WEAK, ECHO, STRONG, CODE):
        result = proof_strength(data)  # plain dict works too
        total = sum(c["points"] for c in result["components"].values())
        assert abs(total - result["score"]) <= 1
        assert 0 <= result["score"] <= 100
        assert sum(c["max"] for c in result["components"].values()) == 100


def test_echo_command_earns_almost_nothing():
    result = proof_strength(parse_claim(ECHO))
    assert result["components"]["command"]["points"] <= 1
    real = proof_strength(parse_claim(
        {"task": "t", "checks": [
            {"type": "command", "command": "make test",
             "stdout_contains": "all 42 tests passed"}]}))
    assert real["components"]["command"]["points"] == 20


def test_short_needle_worth_less_than_specific():
    def spec(needle):
        return proof_strength({"task": "t", "checks": [
            {"type": "file", "path": "a.txt",
             "contains": needle}]})["components"]["specificity"]["points"]
    # Padding needles earn zero specificity (anchor rule);
    # a specific sentence still earns credit.
    assert spec("ok") == spec("hello world") == 0
    assert spec("hello world") < \
        spec("the exact sentence from the real output file")


def test_freshness_rewards_max_age():
    base = {"task": "t", "checks": [
        {"type": "file", "path": "a.txt", "min_bytes": 500}]}
    stale = proof_strength(parse_claim(base))
    fresh = proof_strength(parse_claim(
        {**base, "max_age_seconds": 3600}))
    assert stale["components"]["freshness"]["points"] == 0
    assert fresh["components"]["freshness"]["points"] == 10
    assert fresh["score"] > stale["score"]


def test_lint_warns_weak_and_shows_score():
    claim = parse_claim(WEAK)
    warnings = lint_claim(claim)
    assert any("proof strength" in w["message"] and "weak" in w["message"]
               for w in warnings)
    text = lint_text(claim, warnings)
    assert "Proof strength:" in text and "WEAK" in text
    strong_text = lint_text(parse_claim(STRONG),
                            lint_claim(parse_claim(STRONG)))
    assert "Proof strength:" in strong_text and "WEAK" not in strong_text


def test_verdict_shows_strength_and_weak_warning():
    claim = parse_claim(WEAK).to_dict()
    results = [{"type": "file", "name": "out.mp4", "status": "pass",
                "detail": "exists", "evidence": {}}]
    text = terminal_verdict(claim, results)
    assert "Verdict: PASS" in text
    assert "Proof strength:" in text and "WEAK proof" in text
    summary = summarize(claim, results)
    assert summary["proof_strength"]["weak"] is True


def test_cli_lint_json_includes_strength():
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "weak.claim.json")
        with open(path, "w") as fh:
            json.dump(WEAK, fh)
        env = dict(os.environ,
                   PYTHONPATH=os.path.abspath(os.path.join(ROOT, "src")))
        proc = subprocess.run(
            [sys.executable, "-m", "showproof", "lint", path, "--json"],
            capture_output=True, text=True, cwd=ROOT, env=env, timeout=60)
        assert proc.returncode == 1  # warnings present
        payload = json.loads(proc.stdout)
        assert payload["proof_strength"]["score"] < 50
        assert payload["proof_strength"]["weak"] is True


def test_strength_line_grades():
    assert "WEAK" in strength_line(proof_strength(WEAK))
    assert "WEAK" not in strength_line(proof_strength(STRONG))


if __name__ == "__main__":
    failures = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"PASS {name}")
            except Exception as exc:  # noqa: BLE001
                failures += 1
                print(f"FAIL {name}: {exc}")
    print(f"{'all passed' if not failures else f'{failures} failed'}")
    raise SystemExit(1 if failures else 0)
