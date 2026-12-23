"""Loop 67: proof-strength anti-gaming round 3.

Proven gaming paths (before -> after, this round):
  notes + pytest --collect-only     89 strong    -> 65 moderate
  notes + inline print/sys.exit(0)  85 strong    -> 65 moderate
  one file, five content-type hats
    + collect-only                  91 excellent -> 56 moderate
  inline/dry-run/list commands alone 45/36 weak  -> 15 weak
  diff of a file against itself     20 weak      -> 5 weak
  data: URL needle                  26 weak      -> 14 weak
The remaining moderate for self-written notes is inherent: the
claim shape (specific needles, freshness) is what strength can
see; it cannot tell who wrote the file. What it must not do is
add a fake command/visual/regex on top and call that strong.

Honest anchors pinned: demo 98, junk-01 100, filled templates
80-100, api-shaped claim 91.
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.claim import load_claim
from showproof.strength import (_regex_points, command_assessment,
                                proof_strength, strength_line)
from showproof.templates import TEMPLATE_NAMES, get_template

ROOT = os.path.join(os.path.dirname(__file__), "..")


def claim(checks, task="build the parser module", age=None):
    data = {"task": task, "claim": "done", "checks": checks}
    if age is not None:
        data["max_age_seconds"] = age
    return data


def score(data):
    return proof_strength(data)["score"]


def command_points(command, **extra):
    check = {"type": "command", "command": command,
             "stdout_contains": "42 passed in 0.12s everything ok"}
    check.update(extra)
    return command_assessment(check)


# --- inline print snippets cannot exit their way to meaningful -----------

def test_inline_print_variants_are_trivial():
    for command in (
            "python3 -c \"import sys; print('42 passed'); sys.exit(0)\"",
            "python3 -c \"print('42 passed'); exit(0)\"",
            "python3 -c \"assert True; print('42 passed')\"",
            "python3 -c \"import sys; sys.stdout.write('42 passed')\"",
            "python3 -c \"[print('42 passed')]\"",
            "node -e \"console.log('42 passed'); process.exit(0)\"",
            "node -e \"assert(true); console.log('42 passed')\"",
            "ruby -e \"puts '42 passed'; exit 0\"",
            "perl -e \"print '42 passed'; exit 0\"",
            "php -r \"echo '42 passed'; exit(0);\"",
            "bash -c 'echo 42 passed; exit 0'",
            "exit 0",
    ):
        assessed = command_points(command)
        assert assessed["trivial"] and assessed["points"] == 1, command


def test_conditional_inline_gates_stay_meaningful():
    # The document template's word-count gate and friends: exit
    # code depends on the artifact, so they are real checks.
    for command in (
            "python3 -c \"import sys; n=len(open('report.md')"
            ".read().split()); print(n, 'words'); "
            "sys.exit(0 if n >= 500 else 1)\"",
            "python3 -c \"import csv; n=sum(1 for _ in "
            "csv.reader(open('data.csv'))) - 1; print(n, 'rows')\"",
            "node -e \"const fs=require('fs'); "
            "if (!fs.existsSync('out.js')) process.exit(1); "
            "console.log('ok')\"",
    ):
        assessed = command_points(command)
        assert not assessed["trivial"], command
        assert assessed["points"] >= 15, command


def test_masked_by_exit_is_masked():
    assessed = command_points("python3 -m pytest -q; exit 0")
    assert assessed["masked"] and assessed["points"] <= 6


# --- listing / dry-run modes run nothing ----------------------------------

def test_listing_and_dry_run_commands_are_trivial():
    for command in (
            "pytest --collect-only -q",
            "python3 -m pytest --co -q",
            "pytest --fixtures",
            "pytest --markers",
            "make -n build",
            "make --dry-run",
            "jest --listTests",
            "vitest list",
            "npm run",
            "yarn run",
            "diff a.txt a.txt",
            "cmp out.bin out.bin",
    ):
        assessed = command_points(command)
        assert assessed["trivial"] and assessed["points"] == 1, command


def test_real_run_modes_stay_meaningful():
    for command in (
            "python3 -m pytest -q",
            "make build",
            "make -j4 build",
            "npm run build",
            "cargo check",
            "go vet ./...",
            "python3 -m py_compile app.py",
            "diff before.txt after.txt",
    ):
        assessed = command_points(command)
        assert not assessed["trivial"], command
        assert assessed["points"] >= 15, command


# --- self-comparisons earn nothing -----------------------------------------

def test_self_diff_and_self_baseline_earn_nothing():
    self_diff = proof_strength(claim(
        [{"type": "diff", "before": "a.png", "after": "./a.png",
          "max_mean_diff": 0, "same_dimensions": True}],
        task="design image"))
    real_diff = proof_strength(claim(
        [{"type": "diff", "before": "before.png", "after": "after.png",
          "max_mean_diff": 2, "same_dimensions": True}],
        task="design image"))
    assert self_diff["components"]["visual"]["points"] <= 3
    assert self_diff["components"]["specificity"]["points"] == 0
    assert self_diff["score"] < real_diff["score"]
    assert any("always matches" in s
               for s in self_diff["suggestions"])

    own = proof_strength(claim(
        [{"type": "screenshot", "path": "s.png", "width": 1920,
          "height": 1080, "baseline": "s.png", "max_mean_diff": 0,
          "max_changed_fraction": 0}],
        task="build landing page ui", age=3600))
    based = proof_strength(claim(
        [{"type": "screenshot", "path": "s.png", "width": 1920,
          "height": 1080, "baseline": "base.png", "max_mean_diff": 0,
          "max_changed_fraction": 0}],
        task="build landing page ui", age=3600))
    assert own["score"] < based["score"]
    assert own["components"]["specificity"]["points"] < \
        based["components"]["specificity"]["points"]


# --- regex farming -----------------------------------------------------------

def test_alternation_and_optional_regexes_score_weakest():
    assert _regex_points(r"a|b|c|d|e|f") <= 1.0
    assert _regex_points(r"passed|ok") <= 1.0
    assert _regex_points(r"(passed|ok)") <= 1.0
    assert _regex_points(r"\b(ok|done|success|passed)\b") <= 1.0
    assert _regex_points(r"(foo|bar|baz|qux|widget)") <= 1.0
    assert _regex_points(r"error|failed") <= 2.5
    # Empty-matching patterns assert nothing is present.
    assert _regex_points(r"(foo)?(bar)?(baz)?") <= 1.0
    assert _regex_points(r"f?o?o?") <= 1.0
    # A short literal in regex clothing cannot outscore the needle.
    assert _regex_points(r".*passed.*") <= 3.0
    assert _regex_points(r".*ok.*") <= 1.0


def test_honest_regexes_keep_their_points():
    assert _regex_points(r"^#{1,2} .+") == 3.0
    assert _regex_points(r"(?m)^#{1,2} .+") == 3.0
    assert _regex_points(r"assertEqual\(add\(2, 3\), 5\)") == 4.0
    assert _regex_points(r"status:\s*(ok|done)") == 4.0
    assert _regex_points(r"Revenue: \$[0-9,]+") == 4.0


# --- cannot-fail bounds -------------------------------------------------------

def test_duration_window_must_actually_bound():
    def spec(lo, hi):
        return proof_strength(claim(
            [{"type": "video", "path": "v.mp4", "min_duration": lo,
              "max_duration": hi}], task="render video")
        )["components"]["specificity"]["points"]
    assert spec(55, 70) > spec(55, 99999)
    assert spec(0, 60) == 0
    assert spec(1, 99999) < spec(59, 61)
    pile = claim([
        {"type": "video", "path": "v.mp4", "min_duration": 0,
         "max_duration": 99999},
        {"type": "audio", "path": "a.mp3", "min_duration": 0,
         "max_duration": 99999},
    ], task="render video", age=3600)
    assert score(pile) < 50


def test_data_url_needle_is_self_fulfilling():
    needle = "welcome to the finished product dashboard page"
    data = proof_strength(claim(
        [{"type": "url", "url": "data:text/plain,hello",
          "contains": needle}]))
    served = proof_strength(claim(
        [{"type": "url", "url": "http://localhost:8080/",
          "contains": needle}]))
    assert data["components"]["specificity"]["points"] == 0
    assert data["score"] < served["score"]
    assert any("data:" in s for s in data["suggestions"])


# --- padding one artifact / one check -----------------------------------------

def test_one_file_five_content_hats_is_capped():
    stack = claim([
        {"type": "file", "path": "out.txt", "min_bytes": 100000,
         "contains": "alpha bravo charlie delta echo foxtrot golf"},
        {"type": "text", "path": "out.txt",
         "contains": "juliet kilo lima mike november oscar papa"},
        {"type": "json", "path": "out.txt", "key": "status.deep",
         "equals": "sierra tango uniform victor whiskey xray"},
        {"type": "document", "path": "out.txt", "min_pages": 10,
         "contains": "one two three four five six seven eight"},
        {"type": "data", "path": "out.txt", "min_rows": 1000,
         "columns": ["a", "b", "c", "d"],
         "contains": "red orange yellow green blue indigo violet"},
        {"type": "command", "command": "pytest --collect-only -q",
         "stdout_contains": "42 tests collected"},
    ], age=3600)
    result = proof_strength(stack)
    assert result["score"] < 75, result  # was 91 excellent
    assert result["components"]["specificity"]["points"] <= 20


def test_needles_in_one_check_decay_after_two():
    many_weak = proof_strength(claim(
        [{"type": "text", "path": "o.txt",
          "contains": [f"word{i}xyz" for i in range(4)]}]))
    # 2.5 + 2.5 + 1.25 + 1.25, not 4 x 2.5.
    assert many_weak["components"]["specificity"]["points"] == 7.5


def test_gamed_notes_plus_fake_command_stay_moderate():
    notes = [{"type": "text", "path": f"note{i}.txt",
              "contains": f"the widget frobnicate pipeline stage {i} "
                          "completed successfully with all outputs "
                          "verified"} for i in range(4)]
    for fake in ("python3 -m pytest --collect-only -q",
                 "python3 -c \"import sys; print('42 passed'); "
                 "sys.exit(0)\""):
        result = proof_strength(claim(
            notes + [{"type": "command", "command": fake,
                      "stdout_contains": "42 passed"}],
            age=3600))
        assert result["score"] < 75, (fake, result)  # was 85-89


# --- explanation math ---------------------------------------------------------

def test_cap_explains_component_sum():
    pins = proof_strength(claim(
        [{"type": "json", "path": f"c{i}.json", "key": "status",
          "equals": "ok"} for i in range(5)], age=3600))
    total = sum(c["points"] for c in pins["components"].values())
    assert total > pins["score"] == 49
    assert pins["cap"] == {"points": 49,
                           "reason": "trivial-pin ceiling"}
    assert "capped: trivial-pin ceiling" in strength_line(pins)

    scaffold = proof_strength(claim([
        {"type": "text", "path": "x.txt",
         "contains": "REPLACE_ME_SOMETHING realistic filled text"},
        {"type": "command", "command": "pytest -q",
         "min_tests_passed": 42},
        {"type": "file", "path": "y.py", "min_bytes": 100000,
         "contains": "def parse_header_value(raw): return raw"},
    ], age=3600))
    assert scaffold["score"] <= 49
    if scaffold["cap"] is not None:
        assert scaffold["cap"]["reason"] == "REPLACE_ME placeholders"


def test_uncapped_components_sum_to_score():
    result = proof_strength(claim([
        {"type": "file", "path": "app.py",
         "contains": "def add(a, b): return a + b"},
        {"type": "command", "command": "python3 -m pytest -q",
         "stdout_contains": "24 passed in"},
    ], age=3600))
    total = sum(c["points"] for c in result["components"].values())
    assert result["cap"] is None
    assert abs(total - result["score"]) <= 1


# --- freshness honesty ----------------------------------------------------------

def test_freshness_farming_earns_nothing():
    huge = proof_strength(claim(
        [{"type": "file", "path": "a.txt", "min_bytes": 5000}],
        age=10 ** 9))
    assert huge["components"]["freshness"]["points"] == 0
    # Command-only: nothing recyclable, neutral half credit even
    # with a top-level window (the window has nothing to bind).
    command_only = proof_strength(claim(
        [{"type": "command", "command": "python3 -m pytest -q",
          "min_tests_passed": 42}], age=3600))
    assert command_only["components"]["freshness"]["points"] == 5
    # A sha pin without freshness is visibly un-fresh.
    sha = proof_strength(claim(
        [{"type": "file", "path": "o.bin", "sha256": "a" * 64}]))
    assert sha["components"]["freshness"]["points"] == 0
    assert any("max_age_seconds" in s for s in sha["suggestions"])


# --- honest anchors -------------------------------------------------------------

def test_honest_anchors_unchanged():
    demo = proof_strength(load_claim(
        os.path.join(ROOT, "examples", "demo", "real.claim.json")))
    assert demo["score"] == 98, demo
    # examples/junks is a local-only fixture (git-ignored, absent
    # from the public export): pin its score where it exists,
    # never fail a clean checkout for lacking it.
    junk_path = os.path.join(
        ROOT, "examples", "junks", "junk-01-bouncing-ball",
        "claim.json")
    if os.path.exists(junk_path):
        junk = proof_strength(load_claim(junk_path))
        assert junk["score"] == 74, junk
    # Sequence slots: code/document/data filled templates carry
    # self-declared requirements, so cap 89 (not None); exact
    # scores pinned in test_loop239/262_lint.
    floors = {"code": 79, "video": 100, "web": 98, "api": 79,
              "document": 85, "data": 89}
    for name in TEMPLATE_NAMES:
        blob = re.sub(r"REPLACE_ME[A-Z_]*",
                      "a realistic filled value here",
                      json.dumps(get_template(name)))
        filled = proof_strength(json.loads(blob))
        assert filled["score"] >= floors[name], (name, filled)
        assert filled["cap"] is None or \
            filled["cap"]["points"] in (79, 89), (name, filled)


def test_api_shaped_claim_stays_excellent():
    api = claim([
        {"type": "url", "url": "http://localhost:8080/users/1",
         "expect_status": 200,
         "contains": ['"email"', "ada@example.com"],
         "not_contains": ["Traceback"]},
        {"type": "url", "url": "http://localhost:8080/users/999999",
         "expect_status": 404, "contains": '"error"'},
        {"type": "json", "path": "response.json", "key": "email",
         "equals": "ada@example.com"},
        {"type": "file", "path": "src/api.py", "min_bytes": 500,
         "contains": "def get_user", "not_contains": "TODO"},
        {"type": "command", "command": "python3 -m pytest tests -q",
         "stdout_contains": "passed", "min_tests_passed": 25,
         "max_tests_skipped": 0},
    ], task="users API endpoint built", age=3600)
    api["input_lock"] = {"manifest_env": "SHOWPROOF_INPUT_LOCK",
                         "manifest_sha256": "b" * 64,
                         "inputs": ["tests/test_api.py"]}
    assert score(api) >= 91
