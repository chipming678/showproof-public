"""Loop 25: proof-strength calibration battery.

Hostile padding (trivial checks, duplicated runners, trivial pins,
1x1 images, unfilled scaffolds) must stay weak; honest thorough
claims must stay strong. Assertions are orderings and caps, not
exact scores, so recalibration does not churn this file.
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.strength import proof_strength
from showproof.templates import TEMPLATE_NAMES, get_template

ROOT = os.path.join(os.path.dirname(__file__), "..")


def claim(checks, task="build the parser module", age=None):
    data = {"task": task, "claim": "done", "checks": checks}
    if age:
        data["max_age_seconds"] = age
    return data


def score(data):
    return proof_strength(data)["score"]


# --- trivial padding stays weak -------------------------------------------

def test_echo_and_existence_only_are_weak():
    assert score(claim([{"type": "command", "command": "echo done",
                         "stdout_contains": "done"}])) < 50
    assert score(claim([{"type": "file", "path": "out.py"}])) < 50


def test_padding_with_trivial_checks_does_not_buy_coverage():
    one = score(claim([{"type": "file", "path": "f0.py"}]))
    ten = score(claim([{"type": "file", "path": f"f{i}.py"}
                       for i in range(10)]))
    assert ten < 50
    # Ten existence checks are worth only a little more than one.
    assert ten - one < 20
    echoes = score(claim([{"type": "command",
                           "command": f"echo done{i}"}
                          for i in range(6)]))
    assert echoes < 50


def test_many_weak_mixed_types_with_freshness_stay_weak():
    data = claim([
        {"type": "file", "path": "a.py"},
        {"type": "text", "path": "b.py", "contains": "ok"},
        {"type": "json", "path": "c.json"},
        {"type": "git", "path": "."},
        {"type": "url", "url": "https://example.com"},
        {"type": "command", "command": "echo hi"},
    ], age=3600)
    assert score(data) < 50


def test_not_contains_and_exists_false_padding_stays_weak():
    absence = claim([{"type": "text", "path": f"f{i}.py",
                      "not_contains": f"ERROR_BANNER_{i}_XYZ"}
                     for i in range(5)], age=3600)
    assert score(absence) < 50
    absent = claim([{"type": "file", "path": f"tmp{i}.log",
                     "exists": False} for i in range(4)], age=3600)
    assert score(absent) < 50


def test_trivial_pin_piles_are_capped_weak():
    # Freshness + many small exact pins is fakeable by writing the
    # files; without a substantial assertion it cannot go moderate.
    pins = claim([{"type": "json", "path": f"c{i}.json",
                   "key": "status", "equals": "ok"}
                  for i in range(5)], age=3600)
    result = proof_strength(pins)
    assert result["score"] < 50 and result["weak"]
    assert any("trivial pin" in s for s in result["suggestions"])
    sizes = claim([{"type": "file", "path": f"f{i}.py",
                    "min_bytes": 101} for i in range(10)], age=3600)
    assert score(sizes) < 50


# --- duplication does not multiply ----------------------------------------

def test_identical_duplicates_score_like_one():
    check = {"type": "text", "path": "x.py",
             "contains": "def parse_header_value(raw):"}
    one = score(claim([check]))
    many = score(claim([dict(check, name=f"c{i}") for i in range(8)]))
    assert many == one


def test_same_runner_variants_are_one_check():
    variants = claim([
        {"type": "command", "command": c, "min_tests_passed": 42}
        for c in ("python3 -m pytest -q", "python3 -m pytest tests/ -q",
                  "pytest -q", "pytest tests -x -q")])
    single = claim([{"type": "command",
                     "command": "python3 -m pytest -q",
                     "min_tests_passed": 42}])
    assert score(variants) - score(single) <= 5
    assert score(variants) < 50


def test_grep_needles_split_on_one_file_are_one_check():
    split = claim([{"type": "command",
                    "command": f"grep -q 'needle{i}xyz' src/x.py"}
                   for i in range(4)])
    single = claim([{"type": "command",
                     "command": "grep -q 'needle0xyz' src/x.py"}])
    assert score(split) == score(single)


def test_different_runners_stay_independent():
    both = claim([
        {"type": "command", "command": "python3 -m pytest -q",
         "min_tests_passed": 42},
        {"type": "command", "command": "npx jest --ci",
         "min_tests_passed": 17}])
    one = claim([{"type": "command",
                  "command": "python3 -m pytest -q",
                  "min_tests_passed": 42}])
    assert score(both) > score(one)


def test_same_needle_on_many_files_decays():
    needle = "def parse_header_value(raw): return raw"
    copied = claim([{"type": "text", "path": f"f{i}.py",
                     "contains": needle} for i in range(6)], age=3600)
    distinct = claim([{"type": "text", "path": f"f{i}.py",
                       "contains": f"unique implementation detail {i} xyz"}
                      for i in range(6)], age=3600)
    assert score(copied) < score(distinct)
    assert score(distinct) < 75  # content alone, no command: not strong


# --- visual credit scales with asserted dimensions -------------------------

def test_tiny_and_dimension_free_images_earn_little_visual():
    tiny = proof_strength(claim(
        [{"type": "image", "path": f"i{i}.png", "width": 1, "height": 1}
         for i in range(4)], task="design logo image"))
    real = proof_strength(claim(
        [{"type": "image", "path": "i.png", "width": 1080,
          "height": 1080}], task="design logo image"))
    bare = proof_strength(claim(
        [{"type": "screenshot", "path": "shot.png"}],
        task="build landing page ui"))
    assert tiny["components"]["visual"]["points"] < \
        real["components"]["visual"]["points"]
    assert tiny["score"] < 50 and bare["score"] < 50
    assert bare["components"]["visual"]["points"] < \
        real["components"]["visual"]["points"]


def test_screenshot_with_baseline_beats_bare_screenshot():
    bare = claim([{"type": "screenshot", "path": "shot.png",
                   "width": 1280, "height": 800}],
                 task="build landing page ui", age=3600)
    based = claim([{"type": "screenshot", "path": "shot.png",
                    "width": 1280, "height": 800,
                    "baseline": "base.png", "max_mean_diff": 5}],
                  task="build landing page ui", age=3600)
    assert score(based) > score(bare)


# --- honest claims are not punished ----------------------------------------

def test_honest_code_claim_stays_strong():
    data = claim([
        {"type": "file", "path": "app.py",
         "contains": "def add(a, b): return a + b"},
        {"type": "command", "command": "python3 -m pytest -q",
         "stdout_contains": "24 passed in"},
        {"type": "json", "path": "out.json", "key": "status",
         "equals": "ok"},
    ], task="add helper", age=3600)
    assert score(data) >= 75


def test_freshness_helps_but_absence_does_not_sink_real_proof():
    checks = [
        {"type": "command", "command": "python3 -m pytest -q",
         "min_tests_passed": 42},
        {"type": "text", "path": "src/x.py",
         "contains": "def parse_header_value(raw):"},
    ]
    assert score(claim(checks, age=3600)) > score(claim(checks))


def test_sha_pin_and_video_score_are_substantial_single_assertions():
    sha = score(claim([{"type": "file", "path": "out.bin",
                        "sha256": "a" * 64}], age=3600))
    exists = score(claim([{"type": "file", "path": "out.bin"}],
                         age=3600))
    assert sha > exists
    render = claim([
        {"type": "video-score", "path": "v.mp4", "min_score": 90},
        {"type": "video", "path": "v.mp4", "width": 1080,
         "height": 1920, "min_duration": 30, "has_audio": True},
    ], task="render video", age=3600)
    assert score(render) >= 50


def test_example_claims_stay_excellent():
    from showproof.claim import load_claim
    for name in ("01-code-task", "02-video-task", "03-web-task",
                 "04-composed-task"):
        result = proof_strength(load_claim(
            os.path.join(ROOT, "examples", f"{name}.claim.json")))
        assert result["score"] >= 90, (name, result)


# --- scaffolds --------------------------------------------------------------

def test_unfilled_templates_are_capped_weak_filled_are_strong():
    for name in TEMPLATE_NAMES:
        template = get_template(name)
        unfilled = proof_strength(template)
        assert unfilled["score"] < 50, (name, unfilled)
        assert any("REPLACE_ME" in s for s in unfilled["suggestions"])
        blob = re.sub(r"REPLACE_ME[A-Z_]*",
                      "a realistic filled value here",
                      json.dumps(template))
        filled = proof_strength(json.loads(blob))
        assert filled["score"] >= 75, (name, filled)
