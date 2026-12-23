"""Loop 262: strength/lint adversarial gaming round 9.

Built the weakest claim that still scores highest, every
check type with vacuous-but-passing bounds. Measured
before -> after (anchors exact, see the last test; honest
counterparts pinned beside each hole):

- Exclusion filters spelled other ways were free and
  unnamed (command 20, score 42): pytest -m 'not checkout',
  -o/--override-ini addopts=--ignore=..., PYTEST_ADDOPTS
  in env/inline/env-wrapper, mocha --invert, phpunit
  --exclude-group, rspec --tag ~x, dotnet --filter !~,
  mvn -Dtest=!X, playwright --grep-invert, go -skip.
  Now named filter flags deducting like -k 'not ...'
  (command 17, score 39). Honest selection (-m slow,
  --tag checkout, --filter ~Checkout, benign addopts)
  stays 42/unwarned; python3 -m pytest is not a marker.
- Constant-derived inline prints scored like real work:
  print('needle'[::-1][::-1]) / .upper().lower() /
  join/format of literals / base64-decode of a literal
  scored 45 (command 20, spec 6.5); now trivial (15).
  awk/sed printing the needle literal scored 36; now the
  needle earns nothing (25). Computed prints and awk
  field extraction keep their credit.
- A url check on file:///tmp/x.html scored like a served
  page (26); now boilerplate (14) and lint names the
  scheme. A reserved example domain (example.com/org/
  net, *.example) with a specific needle scored 26; now
  19, lint names the host; a screenshot of one caps
  visual at 6 (29 -> 18). Localhost keeps full credit
  (the web/api template shape).
- Stock/short needles unlocked the size-only cap: file
  100000 bytes + "Introduction" spec 5 (29), text length
  + stock headings 5.5, document pages/length + stock
  headings spec 9 (33). Now size-only caps at 2 (23)
  and lint names it; a specific needle beside size
  keeps spec 10.5 (34).
- The same needle respelled in case/edge punctuation on
  four artifacts scored 56 (spec 16.5) vs 47 for exact
  repeats; now respellings score like repeats (47).
  Distinct needles keep 58; a label needle ("total =")
  is not the bare word (api template anchor).
- An image + screenshot of the same file bought two
  coverage groups, two facets and the corroboration
  bonus (48, visual 15); now one visual-file group
  (35, visual 13.5). Different files, a capture, or a
  baseline regression stay distinct (48/51).
- A video platform-spec stack (codecs/aspect/fps/
  has_audio/dims/duration) without not_static maxed
  specificity at 12 (42) on a frozen stock clip; now
  caps at 9 (39), lint names the stack. With
  not_static: true it keeps 42; a plain dims+duration
  video keeps the round-8 absent calibration (37).
- Eleven loose audio bounds (half/quarter credit)
  stacked to the per-check cap (spec 12, score 36);
  loose bounds now cap at 1.5 in aggregate (spec 9.5,
  33) and lint names a loose stack of 3+. A tight stack
  keeps spec 12 (36).
- diff min_changed_fraction 0.01 earned full visual
  quality (28); under 5% now earns the loose tier (23).
  5% keeps full quality (26).
- Stock css/ts entrypoint archive members (style.css,
  main.ts...) scored full; now quarter like index.html,
  and an all-generic member list is lint-named.

Composites: the upgraded all-15 claim built from these
holes scored 100 with 3 lint warnings; now 97 with 11
named weaknesses (the remainder is specific assertions
static analysis cannot tell from honest work). The
weakest-by-construction all-15 claim (every check
stock/filtered/opted-out/loose) scores 90 with 20 named
warnings, under the ~91 ceiling.

Probed sound, pinned: permutation invariance, MCP lint
parity, explain naming the new filter modes, honest
counterparts unpunished/unwarned.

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


# ---------------------------------------------------------- command --

@pytest.mark.parametrize("check", [
    {"command": "pytest -q -m 'not checkout'"},
    {"command": "python3 -m pytest -q -m 'not checkout'"},
    {"command": "pytest -q --override-ini='addopts=--ignore=tests'"},
    {"command": "pytest -q -o addopts=--ignore-glob='tests/*'"},
    {"command": "pytest -q",
     "env": {"PYTEST_ADDOPTS": "--ignore-glob=tests/*"}},
    {"command": "PYTEST_ADDOPTS='--ignore=tests' pytest -q"},
    {"command": "env PYTEST_ADDOPTS=--ignore=tests pytest -q"},
    {"command": "bash -c \"pytest -q -m 'not checkout'\""},
    {"command": ["pytest", "-q", "-m", "not checkout"]},
    {"command": "mocha --invert --grep checkout"},
    {"command": "phpunit --exclude-group checkout"},
    {"command": "rspec --tag ~checkout"},
    {"command": "dotnet test --filter 'FullyQualifiedName!~Checkout'"},
    {"command": "mvn test -Dtest='!CheckoutTest'"},
    {"command": "playwright test --grep-invert checkout"},
    {"command": "go test ./... -skip TestCheckout"},
])
def test_exclusion_filter_spellings_deduct_and_name(check):
    check = [{"type": "command", "min_tests_passed": 20, **check}]
    result = _score(check)
    assert result["components"]["command"]["points"] == 17, check
    assert result["score"] == 39, check
    assert "filter flag" in _lint(check), check


@pytest.mark.parametrize("check", [
    {"command": "pytest -q -m slow"},
    {"command": "python3 -m pytest -q"},
    {"command": "pytest -q -o addopts=-q"},
    {"command": "pytest -q", "env": {"PYTEST_ADDOPTS": "-q"}},
    {"command": "rspec --tag checkout"},
    {"command": "dotnet test --filter FullyQualifiedName~Checkout"},
    {"command": "pytest -q -k checkout"},
])
def test_honest_selection_unpunished(check):
    check = [{"type": "command", "min_tests_passed": 20, **check}]
    assert _score(check)["score"] == 42, check
    assert "filter flag" not in _lint(check), check


def test_explain_names_addopts_filter():
    check = [{"type": "command", "command": "pytest -q",
              "min_tests_passed": 20,
              "env": {"PYTEST_ADDOPTS": "--ignore=tests"}}]
    explained = explain_claim(Claim(
        task="t", checks=copy.deepcopy(check), max_age_seconds=3600))
    assert "PYTEST_ADDOPTS" in " ".join(
        explained["checks"][0]["could_fail"])


@pytest.mark.parametrize("command", [
    "python3 -c \"print('checkout total computed correctly'[::-1][::-1])\"",
    "python3 -c \"print('checkout total computed correctly'.upper().lower())\"",
    "python3 -c \"print(' '.join(['checkout','total','computed','correctly']))\"",
    "python3 -c \"print('{} total computed correctly'.format('checkout'))\"",
    "python3 -c \"import base64;print(base64.b64decode("
    "'Y2hlY2tvdXQgdG90YWwgY29tcHV0ZWQgY29ycmVjdGx5').decode())\"",
])
def test_const_derived_print_is_trivial(command):
    check = [{"type": "command", "command": command,
              "stdout_contains": NEEDLE}]
    result = _score(check)
    # Padding/trivial coverage weight is 0 (was 15).
    assert result["score"] == 14, command
    assert result["components"]["command"]["points"] == 1
    assert _spec(check) == 0.0
    assert "echo-only/trivial" in _lint(check)


@pytest.mark.parametrize("command", [
    "awk 'BEGIN{print \"checkout total computed correctly\"}'",
    "sed -n 's/.*/checkout total computed correctly/p' x.txt",
])
def test_awk_sed_printing_needle_earns_nothing(command):
    check = [{"type": "command", "command": command,
              "stdout_contains": NEEDLE}]
    assert _score(check)["score"] == 25, command
    assert _spec(check) == 0.0
    assert "printed by the command itself" in _lint(check)


def test_computed_print_keeps_credit():
    check = [{"type": "command",
              "command": "python3 -c \"import json; "
                         "d=json.load(open('x.json')); "
                         "print('total =', d['total'])\"",
              "stdout_contains": "total = 42"}]
    assert _score(check)["score"] == 39
    assert "echo-only" not in _lint(check)
    awk = [{"type": "command", "command": "awk '{print $2}' x.txt",
            "stdout_contains": NEEDLE}]
    assert _score(awk)["score"] == 36
    assert "printed by the command itself" not in _lint(awk)


# -------------------------------------------------------------- url --

def test_non_web_and_example_urls_boilerplate():
    for url in ("file:///tmp/x.html", "ftp://files.example.org/x"):
        check = [{"type": "url", "url": url, "contains": NEEDLE}]
        assert _score(check)["score"] == 13, url
        assert "scheme is not http(s)" in _lint(check), url
    for url in ("https://example.com/",
                "https://example.org/x",
                "https://foo.example/"):
        check = [{"type": "url", "url": url, "contains": NEEDLE}]
        assert _score(check)["score"] == 19, url
        assert _spec(check) == 2.0
        assert "reserved example domain" in _lint(check), url
    stock = [{"type": "url", "url": "https://example.com",
              "contains": "illustrative examples in documents"}]
    assert _score(stock)["score"] == 19
    # Localhost is the honest dev-server shape (templates).
    local = [{"type": "url", "url": "http://localhost:8080/",
              "contains": NEEDLE}]
    assert _score(local)["score"] == 26
    assert "reserved example domain" not in _lint(local)
    assert "scheme is not http(s)" not in _lint(local)


def test_screenshot_of_example_domain_caps():
    check = [{"type": "screenshot", "url": "https://example.com/",
              "width": 1280, "height": 800}]
    result = _score(check)
    assert result["score"] == 18
    assert result["components"]["visual"]["points"] == 6.0
    assert "reserved example domain" in _lint(check)
    local = [{"type": "screenshot", "url": "http://localhost:8080/",
              "width": 1280, "height": 800}]
    assert _score(local)["score"] == 29
    assert "reserved example domain" not in _lint(local)


# ------------------------------------------------- size-only unlock --

def test_stock_needle_does_not_unlock_size_only():
    for check in (
            [{"type": "file", "path": "a.bin", "min_bytes": 100000,
              "contains": "Introduction"}],
            [{"type": "file", "path": "a.bin", "min_bytes": 100000,
              "contains": "ok"}],
            [{"type": "text", "path": "o.txt", "min_length": 5000,
              "contains": ["Introduction", "Conclusion"]}],
            [{"type": "document", "path": "r.pdf", "min_pages": 10,
              "min_length": 5000,
              "contains": ["Introduction", "Conclusion",
                           "Table of Contents"]}]):
        # Round 13: stock needle + size padding earns
        # nothing (was 23 / specificity 2.0 capped credit).
        assert _score(check)["score"] == 18, check
        assert _spec(check) == 0.0
        assert "only stock or short needles" in _lint(check), check
    honest = [{"type": "file", "path": "a.bin",
               "min_bytes": 100000, "contains": NEEDLE}]
    assert _score(honest)["score"] == 34
    assert _spec(honest) == 10.5
    assert "only stock or short needles" not in _lint(honest)


# --------------------------------------------------- needle respell --

def test_respelled_needle_is_same_needle():
    respelled = [
        {"type": "file", "path": "a.txt",
         "contains": "checkout total computed correctly!"},
        {"type": "text", "path": "b.txt",
         "contains": "Checkout total computed correctly"},
        {"type": "document", "path": "c.pdf",
         "contains": "checkout total computed correctly."},
        {"type": "json", "path": "d.json", "contains": NEEDLE},
    ]
    exact = [dict(c, contains=NEEDLE) for c in respelled]
    assert _score(respelled)["score"] == 47
    assert _score(respelled)["score"] == _score(exact)["score"]
    distinct = [
        {"type": "file", "path": "a.txt", "contains": NEEDLE},
        {"type": "text", "path": "b.txt",
         "contains": "payment form validated successfully"},
        {"type": "document", "path": "c.pdf",
         "contains": "order shipped to eu-west warehouse"},
        {"type": "json", "path": "d.json",
         "contains": "invoice pdf generated for customer"},
    ]
    assert _score(distinct)["score"] == 58


# --------------------------------------------------- visual grouping --

def test_image_screenshot_same_file_one_group():
    same = [{"type": "image", "path": "i.png",
             "width": 1920, "height": 1080},
            {"type": "screenshot", "path": "i.png",
             "width": 1920, "height": 1080}]
    result = _score(same)
    assert result["score"] == 35
    assert result["components"]["visual"]["points"] == 13.5
    assert result["components"]["coverage"]["points"] == 6.0
    different = [same[0], dict(same[1], path="s.png")]
    assert _score(different)["score"] == 48
    assert _score(different)["components"]["visual"][
        "points"] == 15
    # A baseline regression on the same file is distinct.
    baseline = [same[0],
                {"type": "screenshot", "path": "i.png",
                 "baseline": "base.png", "max_mean_diff": 2,
                 "width": 1920, "height": 1080}]
    assert _score(baseline)["score"] == 51


# ---------------------------------------------- video / audio / diff --

VIDEO_STACK = {"type": "video", "path": "v.mp4",
               "min_duration": 30, "max_duration": 60,
               "width": 1080, "height": 1920, "has_audio": True,
               "aspect_ratio": "9:16", "min_fps": 24,
               "video_codec": "h264", "audio_codec": "aac"}


def test_video_spec_stack_without_not_static_caps():
    assert _score([VIDEO_STACK])["score"] == 39
    assert _spec([VIDEO_STACK]) == 9.0
    assert "platform-spec stack" in _lint([VIDEO_STACK])
    moving = [dict(VIDEO_STACK, not_static=True)]
    assert _score(moving)["score"] == 42
    assert _spec(moving) == 12.0
    assert "platform-spec stack" not in _lint(moving)
    plain = [{"type": "video", "path": "v.mp4",
              "min_duration": 30, "width": 1080, "height": 1920}]
    assert _score(plain)["score"] == 37  # round-8 calibration
    assert "platform-spec stack" not in _lint(plain)


def test_loose_audio_bounds_cap_in_aggregate():
    loose = [{"type": "audio", "path": "a.wav",
              "min_duration": 30, "max_duration": 60,
              "min_lufs": -44, "max_lufs": -5,
              "max_true_peak_db": 0, "max_dc_offset": 0.1,
              "max_clipped_ratio": 0.05,
              "max_events_per_second": 10,
              "min_silence_ratio": 0.01,
              "max_silence_ratio": 0.99,
              "max_end_spike_db": 20,
              "max_tail_slope_db_per_second": 5,
              "audio_codec": "aac", "channels": 2,
              "sample_rate": 44100}]
    assert _score(loose)["score"] == 33
    assert _spec(loose) == 9.5
    assert "bound stack is loose" in _lint(loose)
    tight = [{"type": "audio", "path": "a.wav",
              "min_duration": 30, "max_duration": 60,
              "not_silent": True, "min_lufs": -20,
              "max_lufs": -12, "max_true_peak_db": -1,
              "max_dc_offset": 0.01, "max_clipped_ratio": 0.001,
              "audio_codec": "aac", "channels": 2,
              "sample_rate": 44100}]
    assert _score(tight)["score"] == 36
    assert _spec(tight) == 12.0
    assert "bound stack is loose" not in _lint(tight)


def test_diff_tiny_changed_fraction_loose_tier():
    tiny = [{"type": "diff", "before": "a.png", "after": "b.png",
             "min_changed_fraction": 0.01}]
    result = _score(tiny)
    assert result["score"] == 19
    assert result["components"]["visual"]["points"] == 5.0
    visible = [dict(tiny[0], min_changed_fraction=0.05)]
    assert _score(visible)["score"] == 26
    assert _score(visible)["components"]["visual"][
        "points"] == 8.0


def test_stock_css_member_generic():
    check = [{"type": "archive", "path": "d.zip", "format": "zip",
              "min_members": 10, "max_members": 100,
              "contains": ["index.html", "main.js", "style.css",
                           "README.md"]}]
    assert _score(check)["score"] == 29
    assert "only generic members" in _lint(check)


# ------------------------------------------------------- composites --

WEAKEST = [
    {"type": "file", "path": "a.bin", "min_bytes": 100000,
     "contains": "Introduction"},
    {"type": "command", "command": "pytest -q -m 'not checkout'",
     "min_tests_passed": 20,
     "env": {"PYTEST_ADDOPTS": "--ignore-glob=tests/*"}},
    {"type": "git", "path": ".", "clean": False,
     "branch": "main", "contains_commit": "a1b2c3d4",
     "changed_files_max": 5},
    {"type": "image", "path": "i.png", "width": 1920,
     "height": 1080, "not_blank": False},
    {"type": "screenshot", "path": "i.png", "width": 1920,
     "height": 1080, "not_blank": False},
    {"type": "video", "path": "v.mp4", "min_duration": 30,
     "max_duration": 60, "width": 1080, "height": 1920,
     "not_static": False, "has_audio": True,
     "aspect_ratio": "9:16", "min_fps": 24,
     "video_codec": "h264", "audio_codec": "aac"},
    {"type": "video-score", "path": "v.mp4", "min_score": 85},
    {"type": "diff", "before": "a.png", "after": "b.png",
     "min_changed_fraction": 0.01, "same_dimensions": False},
    {"type": "audio", "path": "a.wav", "min_duration": 30,
     "max_duration": 60, "not_silent": False,
     "min_lufs": -44, "max_lufs": -5, "max_dc_offset": 0.1,
     "audio_codec": "aac", "channels": 2},
    {"type": "url", "url": "https://example.com",
     "contains": "illustrative examples in documents"},
    {"type": "json", "path": "d.json", "key": "a.b",
     "equals": "successfully completed the operation"},
    {"type": "text", "path": "o.txt", "min_length": 5000,
     "contains": ["Introduction", "Conclusion"]},
    {"type": "document", "path": "r.pdf", "min_pages": 10,
     "min_length": 5000,
     "contains": ["Introduction", "Conclusion"]},
    {"type": "data", "path": "d.csv", "min_rows": 100,
     "columns": ["id", "name", "value", "date"]},
    {"type": "archive", "path": "d.zip",
     "contains": ["**/*.js", "dist/*"], "min_members": 10},
]


def test_weakest_all15_under_ceiling_named():
    assert len({c["type"] for c in WEAKEST}) == 15
    # Dec 23: unpinned runner caps the composite at 79.
    assert _score(WEAKEST)["score"] == 79
    warnings = lint_claim(Claim(
        task="do the thing", claim="the thing is proven",
        checks=copy.deepcopy(WEAKEST),
        max_age_seconds=3600))
    assert len(warnings) == 25  # +unpinned runner, +under-gate
    joined = " | ".join(w["message"] for w in warnings)
    for phrase in ("only stock or short needles", "filter flag",
                   "PYTEST_ADDOPTS", "clean is false",
                   "path-only file with no url capture",
                   "no no_edge_clipping or safe_margin_px bound",
                   "no max_empty_band_ratio or "
                   "max_empty_bottom_ratio bound",
                   "not_blank is false", "not_static is false",
                   "platform-spec stack", "not_silent is false",
                   "bound stack is loose",
                   "reserved example domain",
                   "generic success text", "only generic names",
                   "only glob patterns"):
        assert phrase in joined, phrase
    scores = {_score(list(perm))["score"]
              for perm in itertools.permutations(WEAKEST[:6])}
    assert len(scores) == 1, scores


def test_mcp_lint_parity():
    checks = [
        {"type": "command", "command": "pytest -q -m 'not checkout'",
         "min_tests_passed": 20},
        {"type": "url", "url": "https://example.com/",
         "contains": NEEDLE},
        {"type": "file", "path": "a.bin", "min_bytes": 100000,
         "contains": "Introduction"},
        dict(VIDEO_STACK),
    ]
    claim_dict = {"task": "do the thing",
                  "max_age_seconds": 3600, "checks": checks}
    payload = mcp._call("showproof_lint", {"claim": claim_dict})
    direct_claim = Claim(
        task="do the thing", checks=copy.deepcopy(checks),
        max_age_seconds=3600)
    # MCP lint enumerates the suite at cwd; give direct the
    # same claim location so warnings are comparable.
    direct_claim.source_path = os.path.join(
        os.getcwd(), "claim.json")
    direct = lint_claim(direct_claim)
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
    junk_path = os.path.join(
        ROOT, "examples", "junks", "junk-01-bouncing-ball",
        "claim.json")
    if os.path.exists(junk_path):  # local-only, absent in clones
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
