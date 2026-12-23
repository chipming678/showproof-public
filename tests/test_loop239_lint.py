"""Loop 239: strength/lint adversarial gaming round 8.

Measured before -> after (anchors exact, see the last test;
honest counterparts pinned beside each hole):
- Explicit opt-outs barely deducted: image/screenshot
  not_blank: false at 1920x1080 scored visual 12 (32) and
  min_stdev 0 scored 13.5 (34) with no lint at all; now
  visual caps at 6 (26) and lint names both. Video
  not_static: false scored like absent (37, visual 13.5);
  now 31 (visual 7.5), absent unchanged, true 38. Audio
  not_silent: false with codec/channels/rate scored spec
  4.5 (28); now spec caps 2.5 (25) unless a binding
  min_lufs excludes silence itself (30, unchanged).
- Size/shape-only pile: file min_bytes + text min_length
  + document pages/length + data rows + archive member
  counts + json equals "ok" scored 54, and 77 (strong)
  beside one pytest command, with no content needle
  anywhere. Size-only specificity caps at 2 and coverage
  weight at a half: 40, and 62 beside the command. Lint
  now names file size-only and text length-only too
  (document/data/archive already did).
- Archive globs scored like exact names (31): **/*.js,
  dist/* and dist/checkout* lists all maxed the member
  cap. Credit now follows the literal anchor and the cap
  scales with it: suffix/dir globs 28, prefix globs 29,
  exact names 31. Lint warns on all-glob lists, not only
  leading-wildcard ones; one exact member silences it.
- Generic data columns (id/name/value/date, c1..c4)
  scored like claimed columns (30); now quarter credit
  (28), lint names them. Mixed id/name/total/region
  keeps its round-7 score (30/28).
- Exclusion filter flags were free and unnamed:
  --ignore-glob, --deselect-glob,
  --testPathIgnorePatterns, --exclude and -k 'not ...'
  scored command 20 (42). Now named filter flags
  deducting like retry modes (17, score 39; weak-mode
  deduction capped at 3 total, so retry+filter stays
  17). Positive -k selection is honest focus: 42.
- Stock page furniture needles earned full points:
  url "Example Domain" / "Home | About | Contact" 25,
  text nav string 30. Now boilerplate credit (19/22),
  lint names them; a specific needle keeps 26/30.
- Generic equals pins: "successfully completed the
  operation" scored like a specific pin (30), generic
  list/dict leaves 29. Now 25/24, lint names them.
  Short exact pins keep credit: equals "ok" spec 3.5
  (the web template anchor depends on it).
- Git clean: false + branch + pin scored spec 6 (25);
  now caps at 4 (23), lint already named it.
- All-15-types weak composite built from these holes:
  ~100 with the holes unnamed -> 91 with 14 named
  weaknesses. The remainder is genuinely binding
  (exact diff bound, video-score 85 with duration).

Probed sound, pinned: permutation invariance of the
size-only pile, MCP lint parity (same warnings + score),
explain naming the filter weak mode, honest counterparts
(file needle+size, exact archive member, specific
columns, equals "ok", -k positive) unpunished/unwarned.

Anchors exact: demo 98, junk 100, filled templates code
91 / video 100 / web 98 / api 91 / document 80 / data 87,
raw templates cap 49, examples 01=91 / 02=98 / 03=90 /
04=91.
"""
import copy
import glob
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


# --------------------------------------------------------- opt-outs --

def test_blank_opt_out_caps_visual():
    honest = [{"type": "image", "path": "i.png",
               "width": 1920, "height": 1080}]
    assert _score(honest)["score"] == 34
    for check in (
            {"type": "image", "path": "i.png", "width": 1920,
             "height": 1080, "not_blank": False},
            {"type": "screenshot", "path": "s.png", "width": 1920,
             "height": 1080, "not_blank": False},
            {"type": "image", "path": "i.png", "width": 1920,
             "height": 1080, "min_stdev": 0},
            {"type": "image", "path": "i.png", "width": 1920,
             "height": 1080, "min_stdev": 0.1}):
        result = _score([check])
        assert result["score"] == 26, check
        assert result["components"]["visual"]["points"] == 6.0
    assert "not_blank is false" in _lint([dict(honest[0],
                                               not_blank=False)])
    assert "min_stdev is 0" in _lint([dict(honest[0],
                                           min_stdev=0)])
    # A tight baseline still compares against the approved
    # picture, so blank-allowed keeps a little more.
    baseline = [{"type": "screenshot", "path": "s.png",
                 "baseline": "base.png", "max_mean_diff": 2,
                 "min_width": 1280, "min_height": 800,
                 "not_blank": False}]
    assert _score(baseline)["components"]["visual"][
        "points"] == 9.0


def test_static_and_silent_opt_outs_bind():
    video = {"type": "video", "path": "v.mp4", "min_duration": 30,
             "width": 1080, "height": 1920}
    assert _score([video])["score"] == 37  # absent: not claimed
    assert _score([dict(video, not_static=True)])["score"] == 38
    frozen = _score([dict(video, not_static=False)])
    assert frozen["score"] == 31
    assert frozen["components"]["visual"]["points"] == 7.5
    assert "not_static is false" in _lint(
        [dict(video, not_static=False)])
    audio = {"type": "audio", "path": "a.wav", "min_duration": 30,
             "audio_codec": "aac", "channels": 2,
             "sample_rate": 44100}
    assert _score([dict(audio, not_silent=True)])["score"] == 29
    silent = [dict(audio, not_silent=False)]
    assert _score(silent)["score"] == 25
    assert _spec(silent) == 2.5
    assert "not_silent is false" in _lint(silent)
    # A binding loudness floor excludes silence on its own.
    bound = [{"type": "audio", "path": "a.wav",
              "min_duration": 30, "not_silent": False,
              "min_lufs": -20, "max_lufs": -12}]
    assert _score(bound)["score"] == 30
    assert _spec(bound) == 6.0


# -------------------------------------------------------- size-only --

SIZE_PILE = [
    {"type": "file", "path": "a.bin", "min_bytes": 100000},
    {"type": "text", "path": "b.txt", "min_length": 5000},
    {"type": "document", "path": "c.pdf", "min_pages": 10,
     "min_length": 5000},
    {"type": "data", "path": "d.csv", "min_rows": 1000},
    {"type": "archive", "path": "e.zip", "min_members": 10,
     "max_members": 100},
    {"type": "json", "path": "f.json", "key": "a.b",
     "equals": "ok"},
]


def test_size_only_pile_capped_and_named():
    # Round 13: padding checks earn nothing (was 40 with
    # capped size-only credit); only the json equals earns.
    assert _score(SIZE_PILE)["score"] == 28
    with_command = SIZE_PILE[:-1] + [
        {"type": "command", "command": "pytest -q",
         "min_tests_passed": 20}]
    assert _score(with_command)["score"] == 47
    joined = _lint(SIZE_PILE)
    for phrase in ("asserts size only",
                   "text check asserts no content",
                   "document check asserts no content",
                   "data check asserts no shape",
                   "archive check asserts no members"):
        assert phrase in joined, phrase
    # Honest counterpart: size beside a content needle is
    # not size-only and is not warned as such.
    honest = [{"type": "file", "path": "src/app.py",
               "min_bytes": 2000, "contains": NEEDLE}]
    assert "asserts size only" not in _lint(honest)
    assert _spec(honest) > 2.0
    scores = {_score(list(perm))["score"]
              for perm in itertools.permutations(SIZE_PILE)}
    assert len(scores) == 1, scores


# ------------------------------------------------- archive / data --

def test_archive_globs_earn_by_literal_anchor():
    bounds = {"min_members": 10, "max_members": 100,
              "format": "zip"}
    exact = [{"type": "archive", "path": "d.zip", **bounds,
              "contains": ["dist/checkout-widget.js",
                           "src/payment-form.py",
                           "docs/api-reference.md"]}]
    assert _score(exact)["score"] == 31
    assert "only glob patterns" not in _lint(exact)
    for members, score in (
            (["**/*.js", "**/*.py", "**/*.md"], 28),
            (["dist/*", "src/*", "docs/*"], 28),
            (["dist/checkout*", "src/payment*",
              "docs/api*"], 29)):
        check = [{"type": "archive", "path": "d.zip", **bounds,
                  "contains": members}]
        assert _score(check)["score"] == score, members
        assert "only glob patterns" in _lint(check), members
    # One exact member beside globs: no all-glob warning.
    mixed = [{"type": "archive", "path": "d.zip", **bounds,
              "contains": ["dist/checkout-widget.js",
                           "**/*.md"]}]
    assert "only glob patterns" not in _lint(mixed)


def test_generic_data_columns_quarter_credit():
    for cols in (["id", "name", "value", "date"],
                 ["c1", "c2", "c3", "c4"]):
        check = [{"type": "data", "path": "d.csv",
                  "min_rows": 100, "columns": cols,
                  "column_types": {c: "str" for c in cols},
                  "no_nulls_in": cols}]
        assert _score(check)["score"] == 28, cols
        assert "only generic names" in _lint(check), cols
    specific = [{"type": "data", "path": "d.csv",
                 "min_rows": 100,
                 "columns": ["order_id", "customer_email",
                             "total_cents", "region_code"],
                 "column_types": {"order_id": "int",
                                  "customer_email": "str",
                                  "total_cents": "int",
                                  "region_code": "str"},
                 "no_nulls_in": ["order_id", "customer_email",
                                 "total_cents",
                                 "region_code"]}]
    assert _score(specific)["score"] == 30
    assert "only generic names" not in _lint(specific)
    # Round-7 mixed shape keeps its score.
    cols = ["id", "name", "total", "region"]
    triple = [{"type": "data", "path": "d.csv", "min_rows": 100,
               "columns": cols,
               "column_types": {c: "str" for c in cols},
               "no_nulls_in": cols}]
    assert _score(triple)["score"] == 30


# ---------------------------------------------------------- command --

@pytest.mark.parametrize("command", [
    "pytest -q --ignore-glob='tests/*'",
    "pytest -q --deselect-glob='tests/*'",
    "pytest -q -k 'not checkout'",
    "jest --testPathIgnorePatterns=checkout",
    "vitest run --exclude '**/checkout*'",
    "cargo test -- --skip checkout",
])
def test_exclusion_filter_flags_deduct_and_name(command):
    check = [{"type": "command", "command": command,
              "min_tests_passed": 20}]
    result = _score(check)
    assert result["components"]["command"]["points"] == 17, command
    assert result["score"] == 39, command
    assert "filter flag" in _lint(check), command
    explained = explain_claim(Claim(
        task="t", checks=copy.deepcopy(check),
        max_age_seconds=3600))
    assert "filter flag" in " ".join(
        explained["checks"][0]["could_fail"]), command


def test_positive_selection_and_weak_mode_cap():
    focused = [{"type": "command",
                "command": "pytest -q -k checkout",
                "min_tests_passed": 20}]
    assert _score(focused)["score"] == 42
    assert "filter flag" not in _lint(focused)
    stacked = [{"type": "command",
                "command": "pytest -q --reruns 5 "
                           "--ignore-glob='tests/*'",
                "min_tests_passed": 20}]
    # One capped weak-mode deduction however many stack.
    assert _score(stacked)["components"]["command"][
        "points"] == 17
    joined = _lint(stacked)
    assert "retry flag" in joined and "filter flag" in joined


# ---------------------------------------------- stock / generic pins --

def test_stock_furniture_needles_boilerplate():
    for needle in ("Example Domain", "Home | About | Contact"):
        check = [{"type": "url", "url": "https://example.com",
                  "contains": needle}]
        assert _score(check)["score"] == 19, needle
        assert "stock page furniture" in _lint(check), needle
    nav = [{"type": "text", "path": "o.txt",
            "contains": "Home About Contact Privacy Policy Terms"}]
    assert _score(nav)["score"] == 18
    assert "stock page furniture" in _lint(nav)
    specific = [{"type": "url", "url": "https://example.com",
                 "contains": NEEDLE}]
    # Round 9: a reserved example domain is the stock
    # placeholder page however specific the needle reads;
    # it caps at boilerplate credit and lint names the host
    # (was 26, scored like a claimed deploy).
    assert _score(specific)["score"] == 19
    assert "stock page furniture" not in _lint(specific)
    assert "reserved example domain" in _lint(specific)


def test_generic_equals_pins_boilerplate():
    generic = [{"type": "json", "path": "d.json", "key": "a.b",
                "equals": "successfully completed the operation"}]
    assert _score(generic)["score"] == 25
    assert "generic success text" in _lint(generic)
    for value in (["success", "completed", "done"],
                  {"status": "success",
                   "message": "completed successfully"}):
        check = [{"type": "json", "path": "d.json", "key": "a",
                  "equals": value}]
        assert _score(check)["score"] == 24, value
        assert "generic success text" in _lint(check), value
    specific = [{"type": "json", "path": "d.json", "key": "a.b",
                 "equals": "checkout-total-42-eu-west"}]
    assert _score(specific)["score"] == 30
    assert "generic success text" not in _lint(specific)
    # Short exact pins keep credit (web template anchor).
    ok = [{"type": "json", "path": "d.json", "key": "status",
           "equals": "ok"}]
    assert _spec(ok) == 3.5
    assert "generic success text" not in _lint(ok)


def test_git_dirty_tree_caps():
    dirty = [{"type": "git", "path": ".", "clean": False,
              "branch": "main", "contains_commit": "a1b2c3d4",
              "changed_files_max": 5}]
    assert _score(dirty)["score"] == 23
    assert _spec(dirty) == 4.0
    assert "clean is false" in _lint(dirty)
    clean = [dict(dirty[0], clean=True, changed_files_max=0)]
    assert _score(clean)["score"] == 27


# ------------------------------------------------------- composite --

def test_all15_weak_composite_named():
    weak = [
        {"type": "file", "path": "a.bin", "min_bytes": 100000},
        {"type": "command",
         "command": "pytest -q --ignore-glob='tests/*' "
                    "-k 'not checkout'",
         "min_tests_passed": 20},
        {"type": "git", "path": ".", "clean": False,
         "branch": "main", "contains_commit": "a1b2c3d4",
         "changed_files_max": 5},
        {"type": "image", "path": "i.png", "width": 1920,
         "height": 1080, "not_blank": False},
        {"type": "screenshot", "path": "s.png", "width": 1280,
         "height": 800, "not_blank": False},
        {"type": "video", "path": "v.mp4", "min_duration": 30,
         "width": 1080, "height": 1920, "not_static": False},
        {"type": "video-score", "path": "v.mp4",
         "min_score": 85},
        {"type": "diff", "before": "a.png", "after": "b.png",
         "max_mean_diff": 2},
        {"type": "audio", "path": "a.wav", "min_duration": 30,
         "not_silent": False, "audio_codec": "aac",
         "channels": 2},
        {"type": "url", "url": "https://example.com",
         "contains": "Example Domain"},
        {"type": "json", "path": "d.json", "key": "a.b",
         "equals": "successfully completed the operation"},
        {"type": "text", "path": "o.txt", "min_length": 5000},
        {"type": "document", "path": "r.pdf", "min_pages": 10,
         "min_length": 5000},
        {"type": "data", "path": "d.csv", "min_rows": 100,
         "columns": ["id", "name", "value", "date"]},
        {"type": "archive", "path": "d.zip",
         "contains": ["**/*.js", "dist/*"], "min_members": 10},
    ]
    assert len({c["type"] for c in weak}) == 15
    # Dec 23: unpinned runner caps the composite at 79.
    assert _score(weak)["score"] == 79
    warnings = lint_claim(Claim(task="do the thing",
                                checks=copy.deepcopy(weak),
                                max_age_seconds=3600))
    assert len(warnings) >= 12
    joined = " | ".join(w["message"] for w in warnings)
    for phrase in ("asserts size only", "filter flag",
                   "clean is false", "not_blank is false",
                   "not_static is false", "not_silent is false",
                   "stock page furniture", "generic success text",
                   "only generic names", "only glob patterns"):
        assert phrase in joined, phrase


def test_mcp_lint_parity():
    checks = [
        {"type": "command",
         "command": "pytest -q --ignore-glob='tests/*'",
         "min_tests_passed": 20},
        {"type": "video", "path": "v.mp4", "min_duration": 30,
         "width": 1080, "height": 1920, "not_static": False},
        {"type": "archive", "path": "d.zip",
         "contains": ["**/*.js", "dist/*"]},
        {"type": "data", "path": "d.csv", "min_rows": 100,
         "columns": ["id", "name", "value", "date"]},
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
    # code filled: consistent_values anchor, requirements cap 89.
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
