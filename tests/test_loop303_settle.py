"""Settle round 303: schema/runtime parity for claimparse r9.

Loop297 added three runtime rejections without touching
claim.schema.json. Per-item verdicts:

(a) Direct numeric bounds past float range (min_bytes: 10**400):
    MIRRORED. Every numeric field spec lacking a maximum gained
    maximum = 2**1024 - 2**970 - 1, the largest integer whose
    float() is finite (the five signed audio fields also gained
    the mirrored minimum). Float max itself would be wrong: ints
    in (floatmax, cap] round to float max, so the runtime accepts
    them and a float-max maximum made the schema reject valid
    claims -- that bug already existed on aspect_ratio (settle248)
    and is fixed by the same cap. In ECMA the cap literal parses
    to float max and a 10**400 literal to Infinity, so editor
    verdicts match. json equals/data/contains keep exact big
    integers on both sides (no cap).
(b) Impossible git branch names: MIRRORED as a pattern. The
    runtime rules are literal (leading '-'/'.'/'/', '..', '//',
    '@{', '~^:?*[\\', lone '@', components starting '.' or
    ending '.lock', trailing '/'/'.'), so negative lookaheads
    over literal characters express them with no \\d/\\s class
    to drift between ECMA and Python (settle248); the only
    \\s is inside [\\s\\S], the all-characters union in both.
    The '.' in lookaheads cannot drift either: line terminators
    ECMA '.' excludes are already excluded by the trailing
    character class, so no accepted name contains one.
(c) Required-and-forbidden needle contradictions: RUNTIME-ONLY.
    Whether contains text necessarily trips not_contains is a
    substring relation between two instance values under the
    search normalization (NFC/NFD, homoglyph, tab/space folds);
    standard JSON Schema cannot compare two instance strings,
    like the min <= max pairs and archive pattern folds. Now
    documented in the schema top description and on the six
    affected check branches (file/command/url/json/text/
    document), pinned below as a known schema gap.

Quick-check of the other direction (schema-invalid but
runtime-accepted is a bug): the loop2 boundary-parity walker
had exactly one mismatch before this round (git branch '-x',
item b) and the aspect cap sliver above; both now agree.

Anchors exact: demo 98, junk 100, filled templates
91/100/98/91/80/87, raw cap 49.
"""
import importlib.util
import itertools
import json
import math
import os
import re
import sys

import pytest

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "src"))

from showproof.claim import ClaimError, load_claim, parse_claim  # noqa: E402
from showproof.strength import proof_strength  # noqa: E402
from showproof.templates import TEMPLATE_NAMES, get_template  # noqa: E402

# Reuse loop76's mini schema evaluator (jsonschema is not a dep).
_spec = importlib.util.spec_from_file_location(
    "loop76_schema", os.path.join(os.path.dirname(__file__),
                                  "test_loop76_schema.py"))
_loop76 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_loop76)
schema_ok, _schema = _loop76.schema_ok, _loop76._schema

CAP = 2**1024 - 2**970 - 1
BIG = 10**400


def _runtime_ok(claim):
    try:
        parse_claim(claim)
    except ClaimError:
        return False
    return True


def _claim(check, **top):
    return {"task": "t", "checks": [check], **top}


def _both(claim, want):
    assert _runtime_ok(claim) is want, claim
    assert schema_ok(_schema(), claim) is want, claim


# ------------------------------------------- (a) numeric bounds --

def test_cap_is_exact_float_boundary():
    assert float(CAP) == 1.7976931348623157e308  # rounds to float max
    assert CAP > 1.7976931348623157e308
    with pytest.raises(OverflowError):
        float(CAP + 1)
    assert math.isfinite(float(-CAP))


# Representative direct-bound fields across check types; the
# structural test below covers every numeric spec in the schema.
_BOUND_FIELDS = [
    {"type": "file", "path": "a", "min_bytes": None},
    {"type": "command", "command": "true", "min_tests_passed": None},
    {"type": "git", "path": ".", "changed_files_max": None},
    {"type": "image", "path": "a.png", "width": None},
    {"type": "video", "path": "v.mp4", "min_fps": None},
    {"type": "video", "path": "v.mp4", "aspect_ratio": None},
    {"type": "data", "path": "d.csv", "min_rows": None},
    {"type": "archive", "path": "a.zip", "max_total_bytes": None},
    {"type": "file", "path": "a", "max_age_seconds": None},
]


@pytest.mark.parametrize("template", _BOUND_FIELDS)
def test_numeric_bound_cap_both_sides(template):
    field = [k for k, v in template.items() if v is None][0]
    for value, want in ((BIG, False), (CAP + 1, False),
                        (CAP, True), (10**308, True)):
        _both(_claim({**template, field: value}), want)


@pytest.mark.parametrize("field", ["min_lufs", "max_lufs",
                                   "max_true_peak_db",
                                   "max_end_spike_db",
                                   "max_tail_slope_db_per_second"])
def test_signed_audio_bound_cap_both_sides(field):
    base = {"type": "audio", "path": "a.wav"}
    for value, want in ((BIG, False), (-BIG, False),
                        (CAP + 1, False), (-CAP - 1, False),
                        (CAP, True), (-CAP, True)):
        _both(_claim({**base, field: value}), want)


def test_claim_level_max_age_cap_both_sides():
    base = [{"type": "file", "path": "a"}]
    for value, want in ((BIG, False), (CAP + 1, False),
                        (CAP, True)):
        _both({"task": "t", "max_age_seconds": value,
               "checks": base}, want)


def test_exact_value_fields_keep_big_integers():
    # equals/data/json-contains are exact values, not bounds:
    # neither side caps them.
    _both(_claim({"type": "json", "path": "a.json", "key": "k",
                  "equals": BIG}), True)
    _both(_claim({"type": "json", "path": "a.json", "key": "k",
                  "contains": BIG}), True)
    _both(_claim({"type": "json", "path": "a.json", "key": "k",
                  "data": {"k": [BIG, -BIG]}}), True)
    # consistent_values value pins an exact figure, same class:
    # neither side caps it.
    _both(_claim({"type": "document", "path": "a.md",
                  "consistent_values": [
                      {"label": "Total", "files": ["b.md"],
                       "value": BIG}]}), True)


def test_every_numeric_spec_is_capped():
    schema = _schema()
    capped = 0

    exact = 0

    def walk(node, path=()):
        nonlocal capped, exact
        if isinstance(node, dict):
            kind = node.get("type")
            if kind in ("integer", "number") or \
                    kind == ["number", "null"]:
                if "consistent_values" in path \
                        and len(path) >= 3 and path[-3] == "value":
                    # Exact pinned figure, not a bound (see
                    # test_exact_value_fields_keep_big_integers).
                    exact += 1
                else:
                    top = node.get("maximum",
                                   node.get("exclusiveMaximum"))
                    assert top is not None and top <= CAP, node
                    capped += 1
            for key, sub in node.items():
                walk(sub, path + (key,))
        elif isinstance(node, list):
            for index, sub in enumerate(node):
                walk(sub, path + (str(index),))

    walk(schema)
    assert exact == 1  # consistent_values value only
    # 93 prior + 12 document/text specs (citations min, timeout,
    # expect_status int + array items, min_words, min_tables;
    # each on both branches) + 3 chart specs (series value,
    # baseline, tolerance) + 10 visual-QA specs (min_stdev,
    # safe_margin_px, min_contrast_ratio, min_color_diversity,
    # max_blank_region_ratio; each on image + screenshot)
    # + 3 table_data specs (tolerance, relative_tolerance,
    # decimals) + 10 composition specs (max_empty_band_ratio and
    # the four side-specific empty-band caps; each on image +
    # screenshot) + 2 chart readability specs (min_bar_px,
    # min_label_px) + 2 interior-panel specs
    # (max_interior_empty_region_ratio on image + screenshot)
    # + 24 aesthetic-richness specs (six floors on image +
    # screenshot + video + video-score)
    assert capped == 159
    # the five signed audio fields carry the mirrored minimum
    branches = {b["properties"]["type"]["const"]: b for b in
                schema["properties"]["checks"]["items"]["oneOf"]}
    for field in ("min_lufs", "max_lufs", "max_true_peak_db",
                  "max_end_spike_db",
                  "max_tail_slope_db_per_second"):
        spec = branches["audio"]["properties"][field]
        assert spec["minimum"] == -CAP, field
        assert spec["maximum"] == CAP, field


# ------------------------------------------------ (b) git branch --

_BRANCH_OK = ["main", "refs/heads/main", "feat/x-1.2", "a.lockx",
              "a./b", "@@", "a@", "@a", "x.LOCK", "release-1.2.3",
              "a/b/c", "dependabot/npm_and_yarn/lodash-4.17.21",
              "\ufeff"]
_BRANCH_BAD = ["-x", "a..b", "feat~1", "x.lock", "@", "a.lock/b",
               "a/b.lock", "a/.b", "a//b", "a/b/", "a/b.", ".a",
               "/a", "a@{b}", "a:b", "a?b", "a*b", "a[b", "a\\b",
               "a^b", "a b", "a\x85b", "a\nb", "a\rb",
               "a\u2028b", "a/.lock", "", " "]


@pytest.mark.parametrize("branch", _BRANCH_OK)
def test_branch_accepted_both_sides(branch):
    _both(_claim({"type": "git", "path": ".", "branch": branch}),
          True)


@pytest.mark.parametrize("branch", _BRANCH_BAD)
def test_branch_rejected_both_sides(branch):
    _both(_claim({"type": "git", "path": ".", "branch": branch}),
          False)


def test_branch_pattern_exhaustive_short_names():
    # Every name up to length 3 over the tricky alphabet: schema
    # pattern verdict == runtime verdict, no exceptions.
    schema = _schema()
    git = [b for b in schema["properties"]["checks"]["items"]
           ["oneOf"]
           if b["properties"]["type"]["const"] == "git"][0]
    pattern = git["properties"]["branch"]["pattern"]
    alphabet = "a-/ .@{~^:?*[\\lock".replace(" ", "")
    mismatches = []
    for length in (1, 2, 3):
        for parts in itertools.product(alphabet, repeat=length):
            name = "".join(parts)
            runtime = _runtime_ok(_claim(
                {"type": "git", "path": ".", "branch": name}))
            editor = bool(re.search(pattern, name))
            if runtime != editor:
                mismatches.append((name, runtime, editor))
    assert not mismatches, mismatches[:10]


def test_branch_pattern_parity_safe_constructs():
    # settle248: no \d anywhere, and \s only inside [\s\S] (the
    # all-characters union ECMA and Python agree on).
    schema = _schema()
    git = [b for b in schema["properties"]["checks"]["items"]
           ["oneOf"]
           if b["properties"]["type"]["const"] == "git"][0]
    pattern = git["properties"]["branch"]["pattern"]
    assert "\\d" not in pattern
    assert pattern.count("\\s") == pattern.count("[\\s\\S]")


# --------------------------------------- (c) needle contradictions --

def test_needle_contradiction_runtime_only_and_documented():
    schema = _schema()
    assert "needle contradictions" in schema["description"]
    branches = {b["properties"]["type"]["const"]: b for b in
                schema["properties"]["checks"]["items"]["oneOf"]}
    for ctype in ("file", "command", "url", "json", "text",
                  "document"):
        assert "needle contradictions" in \
            branches[ctype]["description"], ctype
    # known schema gap: schema-valid, runtime-rejected, documented
    for check in (
            {"type": "file", "path": "a",
             "contains": "longer needle",
             "not_contains": "needle"},
            {"type": "command", "command": "true",
             "stdout_contains": "longer needle",
             "stdout_not_contains": "needle"},
            {"type": "json", "path": "a.json", "key": "k",
             "equals": "longer needle",
             "not_contains": "needle"}):
        claim = _claim(check)
        assert not _runtime_ok(claim), check
        assert schema_ok(schema, claim), check
    # satisfiable pairs still pass both sides: case differs,
    # cross-stream command pair, unrelated needles
    _both(_claim({"type": "file", "path": "a",
                  "contains": "SECRET",
                  "not_contains": "secret"}), True)
    _both(_claim({"type": "command", "command": "true",
                  "stdout_contains": "longer needle",
                  "stderr_not_contains": "needle"}), True)
    _both(_claim({"type": "file", "path": "a",
                  "contains": "needle",
                  "not_contains": "hay"}), True)


# ------------------------------------------------------------ anchors --

def test_honest_anchors_exact():
    demo = proof_strength(load_claim(os.path.join(
        ROOT, "examples", "demo", "real.claim.json")))
    assert demo["score"] == 98, demo
    junk_path = os.path.join(
        ROOT, "examples", "junks", "junk-01-bouncing-ball",
        "claim.json")
    if os.path.exists(junk_path):  # local-only media, clean clone skips
        junk = proof_strength(load_claim(junk_path))
        assert junk["score"] == 100, junk
    exact = {"code": 91, "video": 100, "web": 98, "api": 91,
             "document": 80, "data": 87}
    for name in TEMPLATE_NAMES:
        raw = proof_strength(get_template(name))
        assert raw["score"] == 49, (name, raw)
        blob = re.sub(r"REPLACE_ME[A-Z_]*",
                      "a realistic filled value here",
                      json.dumps(get_template(name)))
        filled = proof_strength(json.loads(blob))
        assert filled["score"] == exact[name], (name, filled)
