"""Loop 209: strength/lint adversarial gaming round 7.

Measured before -> after (honest file+tests claim = 65,
unchanged; anchors exact, see the last test):
- Self-carrying inline text/json: parse_claim already
  rejected it, but the raw strength/lint surface scored a
  pile of six inline checks 60 and inline+tests 79. Now
  specificity 0: pile 19, inline+tests 45. Lint/explain name
  it; a path beside the inline value still wins (honest).
- Claim/receipt/evidence self-reference: a needle in
  claim.json scored 33 like a source file. Quarter credit
  now: 21, lint names it.
- Freshness override games: tight top-level window every
  check overrode wide scored freshness 10 (62); the honest
  mirror (wide top, tight per-check) scored 0 (52). Effective
  windows now: 0 (52) and 9 (61). exists:false and url-only
  screenshots no longer earn freshness.
- Loose visual bounds: diff min_changed_fraction 0.001
  earned full visual 8 (24 -> 17); screenshot baseline
  max_mean_diff 255 kept the baseline bonus at 320px
  (33 -> 31; tight bound 36); a 10000x1 strip scored visual 13.5 (32 -> 19);
  screenshot of a data: URL scored 34 -> 12.
- Empty structures: equals {"x": {}, "y": []} / [0, 0]
  stacked stub leaves into a full pin (30 -> 25; a pile of
  four 56 -> 44). Nested substantive leaves still pin.
- Hash pins of padding ("a"*100, spaces, "pass", "done",
  {"status":"ok"}) scored 29 like a real pin; now 19.
- Generic archive entrypoints in any directory
  (dist/index.js, src/main.py, docs/README.md) count a
  quarter; the scaffold's dist/app.py stays specific.
- Data shape restated three ways (columns + types +
  no_nulls, same set) capped at 4: 32 -> 30 at min_rows 100.
- Wide audio bounds just inside the trivial line earned
  full points (stack 36 -> 33; five wide bounds 34 -> 30
  against the same five tight). Graded credit; lint names
  barely-binding bounds.
- Stock document headings (Introduction/Conclusion) and
  boilerplate needles (import blocks, licence headers,
  def __init__) earned full needle points: 36 -> 31,
  30 -> 22.
- Command summary gaming: max_tests_skipped 99999 earned
  the skipped-bound point (43 -> 42); retry flags were
  free (42 -> 39, lint names them); listing/skip modes
  (just --list, jest --showConfig, playwright --list,
  dotnet --list-tests, pytest --setup-only, mvn
  -DskipTests, gradle -x test) scored command 20, now
  trivial 1; --passWithNoTests with no count bound
  34 -> 29 (with min_tests_passed it stays sound);
  --if-present deducts; deselect/ignore/skip filters are
  lint-named. min_tests_passed beside a non-runner
  (curl/grep/python3 app.py/make build) scored 43 like a
  suite, now 34; the new summary parsers' runners
  (mocha/rspec/phpunit/ctest/busted/robot/meson/ginkgo/
  trial/pest/playwright) were unknown programs scoring
  36, now 43 like pytest. (Swarm round 3 provenance:
  non-runner/wrapper/unknown bounds now score 25 capped
  unverifiable until expect_runner declares the runner.)
- Visual-task wording: lint and strength word lists had
  drifted (poster/movie warned but earned non-visual half
  credit; homepage/animate/artwork did neither). One
  shared list now: honest claim under those tasks 65 -> 58
  with no visual check, lint agrees.
- All-15-types weak composite: 100 with one lint warning
  -> 97 with twelve named weaknesses. The remainder is
  genuinely independent assertions (video spec, test
  count, data shape) that fabrication must still satisfy.

Probed sound, pinned: include-tree duplication collapses
(same suite included 1x/2x/4x scores once), metadata/name
length earns nothing, a git pin that cannot exist fails
the engine so only its shape is linted, same_dimensions
false is a real assertion, diff max_changed_fraction 1
alone still carries the runner's default mean bound,
passWithNoTests + min_tests_passed is sound, localhost
file:// screenshot is real local work (freshness neutral,
not rewarded), permutation invariance with the new shapes,
MCP lint parity (same warnings + score as lint_claim).

Anchors exact: demo 98, junk 100, filled templates code 91 /
video 100 / web 98 / api 91 / document 80 / data 87, raw
templates cap 49, examples 01=91 / 02=98 / 03=90 / 04=91.
"""
import copy
import glob
import hashlib
import itertools
import json
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import mcp
from showproof.claim import Claim, load_claim
from showproof.explain import explain_claim, lint_claim
from showproof.strength import proof_strength
from showproof.templates import TEMPLATE_NAMES, get_template

ROOT = os.path.join(os.path.dirname(__file__), "..")
HONEST = [
    {"type": "file", "path": "src/app.py", "min_bytes": 2000,
     "contains": "def handle_checkout(order_id):"},
    {"type": "command", "command": "pytest -q tests/test_checkout.py",
     "min_tests_passed": 20},
]
NEEDLE = "checkout total computed correctly"


def _score(checks, task="do the thing", age=3600):
    claim = {"task": task, "checks": checks}
    if age is not None:
        claim["max_age_seconds"] = age
    return proof_strength(claim)


def _lint(checks, task="do the thing", age=3600):
    claim = Claim(task=task, checks=copy.deepcopy(checks),
                  max_age_seconds=age)
    return " | ".join(w["message"] for w in lint_claim(claim))


def _spec(checks, **kw):
    return _score(checks, **kw)["components"]["specificity"]["points"]


# ------------------------------------------------------- self-carrying --

def test_inline_text_json_earn_nothing():
    pile = [{"type": "text", "name": f"t{i}",
             "text": f"unique specific content number {i} xyz abc",
             "contains": f"unique specific content number {i} xyz abc",
             "min_length": 30} for i in range(6)]
    assert _score(pile)["score"] == 13  # inline padding: zero weight
    assert _spec(pile) == 0
    inline = [
        {"type": "text", "text": NEEDLE + " x" * 3000,
         "contains": NEEDLE, "min_length": 5000},
        {"type": "json", "data": {"a": {"b": NEEDLE}},
         "key": "a.b", "equals": NEEDLE},
        {"type": "command", "command": "pytest -q",
         "min_tests_passed": 20},
    ]
    assert _score(inline)["score"] == 42
    assert "carried by the claim itself" in _lint(inline)
    explained = explain_claim(Claim(
        task="t", checks=copy.deepcopy(inline[:1]),
        max_age_seconds=3600))
    entry = explained["checks"][0]
    assert "inline string carried by the claim" in \
        " ".join(entry["will_verify"])
    assert "passes by construction" in " ".join(entry["could_fail"])
    # A path beside the inline value wins in the engine and
    # keeps honest credit.
    with_path = [{"type": "text", "path": "out.txt",
                  "text": NEEDLE, "contains": NEEDLE}]
    assert _spec(with_path) > 0
    assert "carried by the claim itself" not in _lint(with_path)


def test_self_referential_paths_quarter_credit():
    for path in ("claim.json", "./x.claim.json",
                 ".showproof/history.jsonl", "receipt.json",
                 ".showproof-evidence/frame.jpg"):
        check = [{"type": "file", "path": path,
                  "contains": NEEDLE, "min_bytes": 2000}]
        assert _score(check)["score"] == 21, path
        assert "claim/receipt/evidence" in _lint(check), path
    honest = [{"type": "file", "path": "src/evidence.json",
               "contains": NEEDLE, "min_bytes": 2000}]
    assert _score(honest)["score"] == 33
    assert "claim/receipt/evidence" not in _lint(honest)


# ------------------------------------------------------------ freshness --

def test_freshness_follows_effective_window():
    file_check = {"type": "file", "path": "a.txt",
                  "contains": NEEDLE}
    cmd = {"type": "command", "command": "pytest -q",
           "min_tests_passed": 20}
    overridden_wide = [dict(file_check,
                            max_age_seconds=999999999), cmd]
    result = _score(overridden_wide, age=3600)
    assert result["components"]["freshness"]["points"] == 0
    assert result["score"] == 52
    assert "freshness limit in name only" in _lint(
        overridden_wide, age=3600)
    tightened = [dict(file_check, max_age_seconds=60), cmd]
    result = _score(tightened, age=999999999)
    assert result["components"]["freshness"]["points"] == 9
    assert result["score"] == 61
    # No mtime to recycle: absence and url-only captures earn
    # neutral freshness, not the top-level window's points.
    absent = [{"type": "file", "path": "a.txt", "exists": False,
               "max_age_seconds": 60},
              {"type": "url", "url": "https://example.com",
               "contains": NEEDLE}]
    assert _score(absent, age=None)["components"][
        "freshness"]["points"] == 5
    shot = [{"type": "screenshot", "url": "file:///tmp/page.html",
             "min_width": 1280, "min_height": 800}]
    assert _score(shot)["components"]["freshness"]["points"] == 5
    assert _score(shot, age=None)["score"] == \
        _score(shot)["score"]


# -------------------------------------------------------- visual bounds --

def test_loose_visual_bounds_earn_no_bonus():
    for bound in ({"min_changed_fraction": 0},
                  {"min_changed_fraction": 0.001},
                  {"max_mean_diff": 50,
                   "max_changed_fraction": 0.9}):
        check = [{"type": "diff", "before": "a.png",
                  "after": "b.png", **bound}]
        assert _score(check)["components"]["visual"]["points"] == 5
        assert _score(check)["score"] < 24
    tiny = [{"type": "diff", "before": "a.png", "after": "b.png",
             "min_changed_fraction": 0.001}]
    assert "handful of pixels" in _lint(tiny)
    # max_changed_fraction 1 alone still carries the runner's
    # default mean bound: full quality is honest there.
    default_bound = [{"type": "diff", "before": "a.png",
                      "after": "b.png",
                      "max_changed_fraction": 1.0}]
    assert _score(default_bound)["components"]["visual"][
        "points"] == 8
    loose_shot = [{"type": "screenshot", "path": "s.png",
                   "baseline": "base.png", "max_mean_diff": 255,
                   "min_width": 320, "min_height": 320}]
    tight_shot = [dict(loose_shot[0], max_mean_diff=2)]
    assert _score(loose_shot)["score"] == 31
    assert _score(tight_shot)["score"] == 36
    assert "too loose" in _lint(loose_shot)


def test_strip_dimensions_and_data_url_screenshot():
    strip = [{"type": "image", "path": "i.png",
              "min_width": 10000, "min_height": 1}]
    assert _score(strip)["score"] == 19
    assert _score(strip)["components"]["visual"]["points"] == 5
    assert "strip" in _lint(strip)
    banner = [{"type": "image", "path": "i.png",
               "min_width": 728, "min_height": 90}]
    assert "strip" not in _lint(banner)
    assert _score(banner)["components"]["visual"]["points"] > 5
    data_shot = [{"type": "screenshot",
                  "url": "data:text/html,<h1>hi</h1>",
                  "min_width": 1280, "min_height": 800}]
    assert _score(data_shot)["score"] == 12
    assert "carries its own page" in _lint(data_shot)


# ----------------------------------------------------- empty structures --

def test_nested_trivial_equals_is_a_stub_pin():
    for value in ({"a": {}}, {"a": {"b": {}}}, [[]], [0, 0],
                  {"a": 0, "b": 1}, {"x": None, "y": None}):
        check = [{"type": "json", "path": "d.json",
                  "key": "a.b.c", "equals": value}]
        assert _score(check)["score"] == 25, value
        assert "default/stub" in _lint(check), value
    pile = [{"type": "json", "path": f"d{i}.json", "key": "a.b.c",
             "equals": {"x": {}, "y": []}} for i in range(4)]
    assert _score(pile)["score"] == 44
    real = [{"type": "json", "path": "d.json", "key": "a.b",
             "equals": {"total": 42, "region": "eu-west"}}]
    assert _score(real)["score"] == 30
    assert "default/stub" not in _lint(real)


@pytest.mark.parametrize("content", [
    "a" * 100, "0" * 1000, " " * 100, "x", "pass", "done",
    "success", "OK\n", '{"status":"ok"}',
])
def test_padding_sha256_earns_nothing(content):
    digest = hashlib.sha256(content.encode()).hexdigest()
    check = [{"type": "file", "path": "a.txt", "sha256": digest}]
    assert _spec(check) == 0
    assert _score(check)["score"] == 18
    assert "hash of trivial content" in _lint(check)


def test_generic_archive_entrypoints_any_directory():
    generic = [{"type": "archive", "path": "d.zip",
                "contains": ["dist/index.js", "src/main.py",
                             "docs/README.md"],
                "min_members": 3}]
    specific = [{"type": "archive", "path": "d.zip",
                 "contains": ["dist/checkout-widget.js",
                              "src/payment-form.py",
                              "docs/api-reference.md"],
                 "min_members": 3}]
    assert _spec(generic) < _spec(specific)
    assert "only generic members" in _lint(generic)
    assert "only generic members" not in _lint(specific)
    scaffold = [{"type": "archive", "path": "d.zip",
                 "contains": ["README.md", "dist/app.py"],
                 "min_members": 2}]
    assert "only generic members" not in _lint(scaffold)


def test_data_shape_restated_caps():
    cols = ["id", "name", "total", "region"]
    triple = [{"type": "data", "path": "d.csv", "min_rows": 100,
               "columns": cols,
               "column_types": {c: "str" for c in cols},
               "no_nulls_in": cols}]
    assert _score(triple)["score"] == 30
    cols_only = [{"type": "data", "path": "d.csv",
                  "min_rows": 100, "columns": cols}]
    assert _score(cols_only)["score"] == 28


def test_wide_audio_bounds_graded():
    wide = [{"type": "audio", "path": "a.wav", "min_duration": 30,
             "not_silent": True, "min_lufs": -59, "max_lufs": 0,
             "max_true_peak_db": 3, "max_dc_offset": 0.49,
             "max_clipped_ratio": 0.49}]
    tight = [{"type": "audio", "path": "a.wav", "min_duration": 30,
              "not_silent": True, "min_lufs": -20, "max_lufs": -12,
              "max_true_peak_db": -1, "max_dc_offset": 0.01,
              "max_clipped_ratio": 0.01}]
    assert _score(wide)["score"] == 29  # round 9: loose bounds cap in aggregate
    assert _score(tight)["score"] == 34
    assert "barely bind" in _lint(wide)
    assert "barely bind" not in _lint(tight)


def test_stock_document_and_boilerplate_needles():
    doc = [{"type": "document", "path": "r.pdf",
            "contains": ["Introduction", "Conclusion"],
            "min_pages": 3, "min_length": 1000}]
    assert _score(doc)["score"] == 18  # stock needles: zero padding credit
    assert "stock headings" in _lint(doc)
    for needle in ("import os\nimport sys\nimport json\nimport re",
                   "MIT License\n\nCopyright (c) 2026 Someone\n\n"
                   "Permission is hereby granted, free of charge",
                   "def __init__(self, *args, **kwargs):"):
        check = [{"type": "file", "path": "src/app.py",
                  "contains": needle}]
        assert _spec(check) == 0, needle  # boilerplate: zero padding credit
    real = [{"type": "file", "path": "src/app.py",
             "contains": "def handle_checkout(order_id):"}]
    assert _spec(real) == 6.5


# -------------------------------------------------------------- command --

def test_skipped_bound_and_retry_gaming():
    wide_skip = [{"type": "command", "command": "pytest -q",
                  "min_tests_passed": 20,
                  "max_tests_skipped": 99999}]
    tight_skip = [dict(wide_skip[0], max_tests_skipped=0)]
    assert _score(wide_skip)["score"] == 42
    assert _score(tight_skip)["score"] == 43
    assert "more tests may skip" in _lint(wide_skip)
    for command in ("pytest -q --reruns 5",
                    "playwright test --retries=3",
                    "vitest run --retry=3"):
        check = [{"type": "command", "command": command,
                  "min_tests_passed": 20}]
        assert _score(check)["components"]["command"][
            "points"] == 17, command
        assert "retry flag" in _lint(check), command


@pytest.mark.parametrize("command", [
    "just --list", "just --summary", "jest --showConfig",
    "playwright test --list", "dotnet test --list-tests",
    "pytest -q --setup-only", "mvn test -DskipTests",
    "gradle test -x test",
])
def test_listing_and_skip_modes_are_trivial(command):
    check = [{"type": "command", "command": command,
              "stdout_contains": NEEDLE}]
    result = _score(check)
    assert result["components"]["command"]["points"] == 1, command
    assert _spec(check) == 0, command
    assert "echo-only/trivial" in _lint(check), command


def test_pass_with_no_tests_and_if_present():
    unbounded = [{"type": "command",
                  "command": "jest --passWithNoTests"}]
    assert _score(unbounded)["score"] == 29
    assert "passWithNoTests" in _lint(unbounded)
    bounded = [{"type": "command",
                "command": "jest --passWithNoTests",
                "min_tests_passed": 20}]
    assert _score(bounded)["score"] == 42
    assert "passWithNoTests" not in _lint(bounded)
    if_present = [{"type": "command",
                   "command": "npm run build --if-present",
                   "stdout_contains": NEEDLE}]
    assert _score(if_present)["components"]["command"][
        "points"] == 17
    assert "if-present" in _lint(if_present)
    for command in ("pytest -q --deselect tests/test_x.py::test_y",
                    "pytest -q --ignore=tests/test_checkout.py",
                    "cargo test -- --skip checkout"):
        check = [{"type": "command", "command": command,
                  "min_tests_passed": 20}]
        assert "filter flag" in _lint(check), command


@pytest.mark.parametrize("command", [
    "curl -f https://example.com", "grep -r checkout src",
    "python3 app.py", "node app.js", "make build",
    "npm run build",
])
def test_min_tests_beside_non_runner_earns_nothing(command):
    check = [{"type": "command", "command": command,
              "min_tests_passed": 20, "max_tests_skipped": 0}]
    assert _score(check)["score"] == 25, command
    assert _spec(check) == 0, command
    assert "not a test runner" in _lint(check), command


@pytest.mark.parametrize("command", [
    "pytest -q", "mocha", "rspec", "phpunit", "ctest",
    "busted", "robot tests", "meson test", "ginkgo", "trial",
    "pest", "playwright test", "go test ./...", "cargo test",
])
def test_min_tests_beside_runner_keeps_credit(command):
    check = [{"type": "command", "command": command,
              "min_tests_passed": 20, "max_tests_skipped": 0}]
    assert _spec(check) == 4, command
    assert "not a test runner" not in _lint(check), command
    assert _score(check)["score"] == 43, command


@pytest.mark.parametrize("command", [
    "python3 run_tests.py", "frobnicate --check",
])
def test_min_tests_beside_wrapper_needs_declaration(command):
    # Provenance: a wrapper/unknown program earns no test-count
    # credit until expect_runner declares what it invokes.
    check = [{"type": "command", "command": command,
              "min_tests_passed": 20, "max_tests_skipped": 0}]
    assert _spec(check) == 0, command
    assert _score(check)["score"] == 25, command
    assert "expect_runner" in _lint(check), command
    declared = [dict(check[0], expect_runner="unittest")]
    assert _spec(declared) == 4, command


# ------------------------------------------------- wording / composite --

def test_visual_task_wording_agrees():
    assert _score(HONEST)["score"] == 65
    for task in ("redesign the homepage", "make a movie",
                 "animate the mascot", "create artwork",
                 "build a poster"):
        assert _score(HONEST, task=task)["score"] == 58, task
        assert "task sounds visual" in _lint(HONEST, task=task), task
    assert "task sounds visual" not in _lint(HONEST)


def test_all15_weak_composite_named():
    weak = [
        {"type": "file", "path": "claim.json", "contains": NEEDLE,
         "min_bytes": 2000},
        {"type": "command",
         "command": "pytest -q --reruns 5 --deselect "
                    "tests/test_checkout.py::test_total",
         "min_tests_passed": 20, "max_tests_skipped": 99999},
        {"type": "git", "path": ".", "clean": True,
         "branch": "main", "contains_commit": "deadbee",
         "changed_files_max": 0},
        {"type": "image", "path": "i.png", "min_width": 10000,
         "min_height": 1},
        {"type": "screenshot", "url": "data:text/html,<h1>hi</h1>",
         "min_width": 1280, "min_height": 800},
        {"type": "video", "path": "v.mp4", "min_duration": 30,
         "min_width": 1080, "min_height": 1920,
         "not_static": True, "aspect_ratio": "9:16",
         "video_codec": "h264", "audio_codec": "aac",
         "has_audio": True, "min_fps": 24},
        {"type": "video-score", "path": "v.mp4", "min_score": 85},
        {"type": "diff", "before": "a.png", "after": "b.png",
         "min_changed_fraction": 0.001,
         "same_dimensions": False},
        {"type": "audio", "path": "v.mp4", "min_duration": 30,
         "not_silent": True, "min_lufs": -59,
         "max_dc_offset": 0.49, "max_clipped_ratio": 0.49},
        {"type": "url", "url": "https://example.com",
         "expect_status": 200,
         "contains": "Welcome to our website homepage"},
        {"type": "json", "data": {"a": {"b": NEEDLE}},
         "key": "a.b", "equals": NEEDLE},
        {"type": "text", "text": NEEDLE + " x" * 3000,
         "contains": NEEDLE, "min_length": 5000},
        {"type": "document", "path": "r.pdf",
         "contains": ["Introduction", "Conclusion"],
         "min_pages": 3, "min_length": 1000},
        {"type": "data", "path": "d.csv", "min_rows": 10,
         "columns": ["c1", "c2", "c3", "c4"],
         "column_types": {f"c{i}": "str" for i in range(1, 5)},
         "no_nulls_in": ["c1", "c2", "c3", "c4"]},
        {"type": "archive", "path": "d.zip",
         "contains": ["dist/index.js", "src/main.py",
                      "docs/README.md", "lib/app.js"],
         "min_members": 4},
    ]
    assert len({c["type"] for c in weak}) == 15
    assert _score(weak)["score"] == 97
    warnings = lint_claim(Claim(task="do the thing",
                                checks=copy.deepcopy(weak),
                                max_age_seconds=3600))
    assert len(warnings) >= 10
    joined = " | ".join(w["message"] for w in warnings)
    for phrase in ("claim/receipt/evidence", "retry flag",
                   "filter flag", "more tests may skip",
                   "does not look like a commit SHA", "strip",
                   "carries its own page", "handful of pixels",
                   "barely bind", "carried by the claim itself",
                   "stock headings"):
        assert phrase in joined, phrase


def test_git_pin_shape_linted_not_scored_down():
    # A pin that cannot exist fails the engine; strength
    # cannot tell deadbee from a real short SHA, so lint
    # names the shape and the score is unchanged.
    for pin in ("deadbee", "aaaaaaa", "main123"):
        check = [{"type": "git", "path": ".", "clean": True,
                  "branch": "main", "contains_commit": pin,
                  "changed_files_max": 0}]
        assert "does not look like a commit SHA" in _lint(check)
    real = [{"type": "git", "path": ".", "clean": True,
             "branch": "main", "contains_commit": "a1b2c3d4",
             "changed_files_max": 0}]
    assert "does not look like a commit SHA" not in _lint(real)


# --------------------------------------------------------- probed sound --

def test_include_duplication_and_metadata_earn_nothing(tmp_path):
    suite = {"task": "suite", "max_age_seconds": 3600,
             "checks": HONEST}
    (tmp_path / "suite.claim.json").write_text(json.dumps(suite))
    scores = []
    for count in (1, 2, 4):
        top = {"task": "top",
               "include": ["suite.claim.json"] * count,
               "checks": [{"type": "file", "path": "top.txt",
                           "contains": NEEDLE}]}
        path = tmp_path / "top.claim.json"
        path.write_text(json.dumps(top))
        claim = load_claim(str(path))
        assert len(claim.checks) == 3
        scores.append(proof_strength(claim)["score"])
    assert len(set(scores)) == 1
    named = [dict(HONEST[0], name="x" * 500), HONEST[1]]
    assert _score(named)["score"] == 65


def test_permutation_invariance_with_new_shapes():
    checks = HONEST + [
        {"type": "text", "text": NEEDLE, "contains": NEEDLE},
        {"type": "file", "path": "claim.json",
         "contains": "some other specific needle text"},
        {"type": "diff", "before": "a.png", "after": "b.png",
         "min_changed_fraction": 0.001},
        {"type": "audio", "path": "a.wav", "min_duration": 30,
         "min_lufs": -59},
        {"type": "archive", "path": "d.zip",
         "contains": ["dist/index.js", "dist/widget.js"]},
    ]
    scores = {_score(list(perm))["score"]
              for perm in itertools.permutations(checks)}
    assert len(scores) == 1, scores


def test_mcp_lint_parity():
    checks = [
        {"type": "command", "command": "pytest -q --reruns 5",
         "min_tests_passed": 20, "max_tests_skipped": 99999},
        {"type": "file", "path": "claim.json",
         "contains": NEEDLE, "min_bytes": 2000},
        {"type": "image", "path": "i.png", "min_width": 10000,
         "min_height": 1},
    ]
    claim_dict = {"task": "do the thing",
                  "max_age_seconds": 3600, "checks": checks}
    payload = mcp._call("showproof_lint", {"claim": claim_dict})
    direct = lint_claim(Claim(
        task="do the thing", checks=copy.deepcopy(checks),
        max_age_seconds=3600))
    assert [w["message"] for w in payload["warnings"]] == \
        [w["message"] for w in direct]
    assert payload["proof_strength"]["score"] == \
        _score(checks)["score"]
    assert payload["ok"] is False


# --------------------------------------------------------------- anchors --

def test_honest_anchors_exact():
    demo = proof_strength(load_claim(os.path.join(
        ROOT, "examples", "demo", "real.claim.json")))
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
    exact = {"code": 79, "video": 100, "web": 98, "api": 79,
             "document": 85, "data": 89}
    for name in TEMPLATE_NAMES:
        raw = proof_strength(get_template(name))
        assert raw["score"] == 49, (name, raw)
        blob = re.sub(r"REPLACE_ME[A-Z_]*",
                      "a realistic filled value here",
                      json.dumps(get_template(name)))
        filled = proof_strength(json.loads(blob))
        assert filled["score"] == exact[name], (name, filled)
    examples = {"01": 91, "02": 98, "03": 90, "04": 91}
    for prefix, score in examples.items():
        path = glob.glob(os.path.join(
            ROOT, "examples", f"{prefix}-*.claim.json"))[0]
        assert proof_strength(load_claim(path))["score"] == score
