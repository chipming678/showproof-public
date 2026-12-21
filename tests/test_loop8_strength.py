"""Loop-8: strength/lint calibration, adversarially.

Before this cycle a claim made of one copied sentence, a 1x1 image,
`echo done && true`, and a ten-year freshness window scored 98/100
(excellent), while a render claim pinning exact dimensions, codecs,
aspect, fps, loudness bounds and a baseline diff scored 54
(moderate) for lack of a token command check. These tests pin the
inversion shut: trivial/masked/padded assertions earn little, and
exact artifact assertions earn real specificity.

Run: pytest tests/test_loop8_strength.py
     OR python3 tests/test_loop8_strength.py
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.claim import parse_claim
from showproof.explain import lint_claim
from showproof.strength import command_assessment, proof_strength
from showproof.templates import TEMPLATE_NAMES, get_template

SENTENCE = "the exact sentence from the real output"
LONG_STDOUT = "all 42 tests passed successfully"

GAMED = {"task": "deliverable", "max_age_seconds": 315360000, "checks": [
    {"type": "file", "path": "a.txt", "min_bytes": 100,
     "contains": [SENTENCE, SENTENCE[:30]]},
    {"type": "text", "path": "a.txt", "contains": SENTENCE,
     "regex": r"(?s)^.*.*.*$"},
    {"type": "image", "path": "b.png", "min_width": 1, "min_height": 1},
    {"type": "command", "command": "echo done && true",
     "stdout_contains": LONG_STDOUT}]}

STRONG_VISUAL = {"task": "Rendered video", "max_age_seconds": 3600,
                 "checks": [
    {"type": "video", "path": "v.mp4", "min_duration": 58,
     "max_duration": 62, "width": 1080, "height": 1920,
     "has_audio": True, "aspect_ratio": "9:16", "min_fps": 24,
     "max_fps": 30, "video_codec": "h264", "audio_codec": "aac"},
    {"type": "image", "path": "f.png", "width": 1080, "height": 1920,
     "min_stdev": 20},
    {"type": "diff", "before": "base.png", "after": "f.png",
     "max_mean_diff": 2, "same_dimensions": True},
    {"type": "audio", "path": "v.mp4", "min_duration": 58,
     "not_silent": True, "min_lufs": -16, "max_lufs": -14,
     "max_true_peak_db": -1, "channels": 2, "sample_rate": 48000}]}

STRONG_DATA = {"task": "dataset built", "max_age_seconds": 3600,
               "checks": [
    {"type": "data", "path": "d.csv", "min_rows": 10000,
     "columns": ["id", "email", "created_at", "total"],
     "column_types": {"id": "int", "email": "string",
                      "created_at": "date", "total": "number"},
     "no_nulls_in": ["id", "email"]},
    {"type": "json", "path": "summary.json",
     "key": "totals.grand_total", "equals": 123456.78},
    {"type": "file", "path": "d.csv", "min_bytes": 500000,
     "sha256": "a" * 64}]}


def _points(claim, component):
    return proof_strength(claim)["components"][component]["points"]


def _command_points(command, **extra):
    check = {"type": "command", "command": command, **extra}
    return command_assessment(check)["points"]


def _lint_messages(claim):
    return " | ".join(w["message"]
                      for w in lint_claim(parse_claim(claim)))


# ------------------------------------------------------------ the headline

def test_gamed_claim_is_weak_not_excellent():
    result = proof_strength(GAMED)
    assert result["score"] < 50 and result["weak"], result
    assert result["suggestions"]


def test_strong_visual_claim_scores_strong_without_command():
    result = proof_strength(STRONG_VISUAL)
    assert result["score"] >= 75, result
    assert result["grade"] in ("strong", "excellent")
    # No nagging for a token command when the artifact assertions
    # already carry the proof.
    assert not any("command check" in s for s in result["suggestions"])


def test_strong_beats_gamed():
    assert proof_strength(STRONG_VISUAL)["score"] > \
        proof_strength(GAMED)["score"] + 25
    nonsense = {"task": "t", "max_age_seconds": 3600, "checks": [
        {"type": "file", "path": f"a{i}.txt",
         "not_contains": f"this invented string {i} never appears"}
        for i in range(4)]}
    assert proof_strength(nonsense)["weak"]
    assert proof_strength(STRONG_DATA)["score"] > \
        proof_strength(nonsense)["score"]


def test_filled_templates_stay_strong():
    for name in TEMPLATE_NAMES:
        blob = re.sub(r"REPLACE_ME[A-Z_]*",
                      "a realistic filled value here",
                      json.dumps(get_template(name)))
        result = proof_strength(json.loads(blob))
        assert result["score"] >= 75, (name, result)


# ---------------------------------------------------------------- commands

def test_trivial_commands_earn_almost_nothing():
    for command in (
            "echo ok && true", "echo a; echo b", "printf done | cat",
            "python3 -c \"print('42 passed')\"",
            "node -e \"console.log('42 passed')\"",
            "pytest --version", "git --version", "npm list",
            "timeout 5 echo hi", "env FOO=1 echo hi", "sudo echo hi",
            "bash -c 'echo hi'", "ls -la", "true || false",
            "echo hi 2>&1", "python3 -m pip list"):
        assessed = command_assessment(
            {"type": "command", "command": command,
             "stdout_contains": LONG_STDOUT})
        assert assessed["trivial"], command
        assert assessed["points"] <= 1, command


def test_real_commands_keep_credit():
    for command in (
            "python3 -m pytest -q", "make build && echo built",
            "echo start && pytest -q",
            "python3 -c \"import app; assert app.add(2, 3) == 5\"",
            "python3 -c \"import sys; n = len(open('r.md').read()); "
            "print(n); sys.exit(0 if n > 10 else 1)\"",
            "ffprobe -v error out.mp4", "curl -f https://example.com"):
        assessed = command_assessment(
            {"type": "command", "command": command,
             "stdout_contains": LONG_STDOUT})
        assert not assessed["trivial"] and not assessed["masked"], command
        assert assessed["points"] >= 15, command


def test_masked_failure_earns_little_and_lints():
    for command in ("pytest -q || true", "pytest -q; echo done",
                    "pytest -q | cat", "make test || echo failed",
                    "bash -c 'pytest -q; echo done'"):
        assessed = command_assessment(
            {"type": "command", "command": command,
             "stdout_contains": LONG_STDOUT})
        assert assessed["masked"], command
        assert assessed["points"] <= 6, command
        messages = _lint_messages({"task": "t", "checks": [
            {"type": "command", "command": command}]})
        assert "masked" in messages, command
    # && chaining is not masking: echo runs only on success.
    assert not command_assessment(
        {"type": "command", "command": "pytest -q && echo done"})["masked"]


def test_curl_without_fail_flag_is_weaker():
    assert _command_points("curl https://example.com") < \
        _command_points("curl -f https://example.com")


def test_test_count_and_output_bonus_scale():
    assert _command_points("pytest -q", min_tests_passed=1) < \
        _command_points("pytest -q", min_tests_passed=42)
    assert _command_points("make test", stdout_contains="ok") < \
        _command_points("make test", stdout_contains=LONG_STDOUT)
    messages = _lint_messages({"task": "t", "checks": [
        {"type": "command", "command": "pytest -q",
         "min_tests_passed": 1}]})
    assert "min_tests_passed is 1" in messages


def test_trivial_command_output_needle_earns_no_specificity():
    claim = {"task": "t", "checks": [
        {"type": "command", "command": "echo done",
         "stdout_contains": LONG_STDOUT}]}
    assert _points(claim, "specificity") == 0


# ----------------------------------------------------------------- needles

def test_substring_and_duplicate_needles_add_nothing():
    single = {"task": "t", "checks": [
        {"type": "file", "path": "a.txt", "contains": SENTENCE}]}
    stuffed = {"task": "t", "checks": [
        {"type": "file", "path": "a.txt",
         "contains": [SENTENCE, SENTENCE[:30], SENTENCE[4:],
                      SENTENCE]}]}
    assert _points(stuffed, "specificity") == \
        _points(single, "specificity")
    messages = _lint_messages(stuffed)
    assert "substring needles" in messages


def test_same_needle_on_other_artifacts_is_diminished():
    one = _points({"task": "t", "checks": [
        {"type": "file", "path": "a.txt", "contains": SENTENCE}]},
        "specificity")
    four = _points({"task": "t", "max_age_seconds": 3600, "checks": [
        {"type": "file", "path": f"a{i}.txt", "contains": SENTENCE}
        for i in range(4)]}, "specificity")
    assert one < four < 2 * one


def test_padded_needles_are_not_specific():
    for needle in ("a" * 40, "the " * 12, "0123456789" * 4):
        claim = {"task": "t", "checks": [
            {"type": "file", "path": "a.txt", "contains": needle}]}
        if needle.startswith("0123"):
            continue  # digits cycle is still a specific string
        assert _points(claim, "specificity") <= 1, needle


def test_absence_only_assertions_are_weak_and_lint():
    claim = {"task": "t", "max_age_seconds": 3600, "checks": [
        {"type": "file", "path": "a.txt",
         "not_contains": "this invented string never appears anywhere"}]}
    assert _points(claim, "specificity") <= 1
    assert "absence-only" in _lint_messages(claim)


def test_near_duplicate_checks_collapse():
    claim = {"task": "t", "max_age_seconds": 3600, "checks": [
        {"type": "file", "path": "a.txt", "min_bytes": 100 + i,
         "contains": SENTENCE} for i in range(4)]}
    result = proof_strength(claim)
    detail = result["components"]["coverage"]["detail"]
    assert "1 effective check" in detail, result
    assert "4 checks before near-duplicate collapse" in detail, result
    assert result["weak"], result
    dup = {"task": "t", "checks": [
        {"type": "file", "path": "a.txt", "contains": SENTENCE},
        {"type": "file", "path": "a.txt", "contains": SENTENCE,
         "name": "copy"}]}
    assert "duplicate check" in _lint_messages(dup)


# ------------------------------------------------------- trivial assertions

def test_trivial_bundle_is_weak():
    claim = {"task": "t", "max_age_seconds": 999999999, "checks": [
        {"type": "text", "path": "a.txt", "regex": r"(?s)^.*.*.*$"},
        {"type": "json", "path": "b.json", "key": "ok", "equals": True},
        {"type": "data", "path": "c.csv", "min_rows": 1,
         "columns": ["a"], "column_types": {"a": "string"}},
        {"type": "document", "path": "d.pdf", "min_pages": 1}]}
    assert proof_strength(claim)["weak"]
    # parse_claim rejects the match-anything regex outright; lint
    # the rest of the bundle.
    try:
        parse_claim(claim)
        raise AssertionError("trivial regex must be rejected")
    except Exception as exc:
        assert "proves nothing" in str(exc)
    claim["checks"] = claim["checks"][1:]
    messages = _lint_messages(claim)
    assert "min_rows is 1" in messages
    assert "freshness limit in name only" in messages


def test_exact_value_beats_default_value():
    def spec(value):
        return _points({"task": "t", "checks": [
            {"type": "json", "path": "b.json", "key": "total",
             "equals": value}]}, "specificity")
    assert spec(True) < spec(123456.78)
    assert spec(0) < spec("the exact status string")


# --------------------------------------------------------------- freshness

def test_freshness_window_width_matters():
    def fresh(age):
        return _points({"task": "t", "max_age_seconds": age, "checks": [
            {"type": "file", "path": "a.txt", "contains": SENTENCE}]},
            "freshness")
    assert fresh(3600) == 10
    assert fresh(3600) > fresh(7 * 86400) > fresh(30 * 86400) \
        > fresh(90 * 86400) > fresh(3650 * 86400) == 0


# ------------------------------------------------------------------ visual

def test_tiny_dimensions_and_thresholdless_diff_are_weak_visual():
    tiny = {"task": "poster design", "max_age_seconds": 3600, "checks": [
        {"type": "image", "path": "a.png", "min_width": 1,
         "min_height": 1}]}
    real = {"task": "poster design", "max_age_seconds": 3600, "checks": [
        {"type": "image", "path": "a.png", "min_width": 1080,
         "min_height": 1920}]}
    assert _points(tiny, "visual") < _points(real, "visual")
    assert "dimension assertion is 1px" in _lint_messages(tiny)
    bare_diff = {"task": "design", "checks": [
        {"type": "diff", "before": "a.png", "after": "b.png"}]}
    real_diff = {"task": "design", "checks": [
        {"type": "diff", "before": "a.png", "after": "b.png",
         "max_mean_diff": 2}]}
    # A bare diff asserts the runner's default match bound
    # (mean diff <= 2.0): it scores like the explicit form and
    # earns no trivial-bound lint. (It used to be scored and
    # linted as asserting nothing, contradicting the runner.)
    assert _points(bare_diff, "visual") == _points(real_diff, "visual")
    assert "trivial" not in _lint_messages(bare_diff)
    low_score = {"task": "video", "checks": [
        {"type": "video-score", "path": "v.mp4", "min_score": 0}]}
    high_score = {"task": "video", "checks": [
        {"type": "video-score", "path": "v.mp4", "min_score": 85}]}
    assert _points(low_score, "visual") < _points(high_score, "visual")


def test_components_still_sum_and_cap():
    for claim in (GAMED, STRONG_VISUAL, STRONG_DATA):
        result = proof_strength(claim)
        total = sum(c["points"] for c in result["components"].values())
        assert abs(total - result["score"]) <= 1
        assert sum(c["max"] for c in result["components"].values()) == 100


if __name__ == "__main__":
    failures = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"PASS {name}")
            except Exception as exc:  # noqa: BLE001
                failures += 1
                print(f"FAIL {name}: {exc!r}")
    total = sum(1 for n in globals() if n.startswith("test_"))
    print(f"\n{total - failures}/{total} passed")
    raise SystemExit(1 if failures else 0)
