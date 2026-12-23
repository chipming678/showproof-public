"""Loop 134: strength/lint/explain adversarial gaming round 5.

Measured before -> after (honest file+tests claim = 65):
- 8 weak files (needle + min_bytes 101 each), no command:
  71 -> 58. Same-class specificity decay: the 3rd+ group of
  one evidence class on a new artifact halves each time
  (content types count as one class however names alternate;
  facets stacked on one artifact count once, so the honest
  document/data templates are untouched).
- 4 vendored files (node_modules needles) + tests: 93 -> 58.
  Vendored/dependency/cache paths earn quarter specificity,
  quarter coverage weight, capped visual quality; lint names
  them. Generated dirs (dist/...) are not discounted -- a
  bundle is a deliverable -- lint asks for a rebuild command.
- Command echoing its own expected output
  (`pytest && echo 'checkout total computed correctly'` with
  that stdout needle): 45 -> 34. Self-printed needles (echo/
  printf/literal print/grep pattern) earn no specificity and
  no command needle bonus; lint warns. A label printed beside
  a computed value (`print(n, 'rows')`) still counts.
- Archive contains only (3 long member names): 36 -> 28.
  Member-name needle credit caps at 4; shape/hash earn on top.
- 4 stock expect_headers outscored 1 deploy-specific header:
  generic headers count a quarter.
- Order dependence: substring needles scored 30 or 36 (and
  37 or 44) depending on check order. Registry processing is
  now canonical (type rank, longest needle first), so any
  permutation of a claim scores identically.
- Diverse weak pile (git+localhost+archive+data+document+
  video-score 10+file:// screenshot+sha pin): 79 -> 73
  (72 after loop171's duration/git/data caps, 71 after
  loop239's generic-column quarter credit),
  below strong. Localhost/file:// are not discounted (local
  work is real work; the web template is localhost) -- lint
  warns only when the task claims deployed/live work.
- Lint gains: self-printed needle, vendored path, generated
  output without a rebuild command, all-generic headers,
  title-only document, loopback-vs-deployed, bare-sha-only
  claim, content pile. Existing warnings already covered
  min_rows/min_pages 1, min_score < 50, url without contains,
  huge max_age, self-diff/baseline, changed_files_max wide.
- Explain: video-score names the subtitle measurement
  (coverage+density, bitmap unverified) and the HDR leg for
  every profile; fuzz over every check type x field (maximal
  and single-field) crashes nothing.

Anchors exact: demo 98, junk 100, filled templates code 91 /
video 100 / web 98 / api 91 / document 80 / data 87, raw
templates cap 49.
"""
import copy
import itertools
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.claim import Claim, _FIELDS, CHECK_TYPES, load_claim
from showproof.explain import (explain_claim, explain_text,
                               lint_claim)
from showproof.strength import proof_strength
from showproof.templates import TEMPLATE_NAMES, get_template

ROOT = os.path.join(os.path.dirname(__file__), "..")
HONEST = [
    {"type": "file", "path": "src/app.py", "min_bytes": 2000,
     "contains": "def handle_checkout(order_id):"},
    {"type": "command", "command": "pytest -q tests/test_checkout.py",
     "min_tests_passed": 20},
]


def _score(checks, task="do the thing", age=3600):
    claim = {"task": task, "checks": checks}
    _locked = [c["path"] for c in checks
               if isinstance(c.get("path"), str)
               and ("test_" in c["path"] or "/tests/" in c["path"])]
    if _locked:
        claim["input_lock"] = {
            "manifest_env": "SHOWPROOF_INPUT_LOCK",
            "manifest_sha256": "b" * 64, "inputs": _locked}
    if age is not None:
        claim["max_age_seconds"] = age
    return proof_strength(claim)


def _lint(checks, task="do the thing"):
    claim = Claim(task=task, checks=copy.deepcopy(checks),
                  max_age_seconds=3600)
    return " | ".join(w["message"] for w in lint_claim(claim))


# ------------------------------------------------------------- piles --

def test_weak_file_pile_no_longer_beats_honest():
    assert _score(HONEST)["score"] == 65
    for n in (4, 8, 20):
        pile = [{"type": "file", "path": f"f{i}.txt",
                 "min_bytes": 101, "contains": f"unique-{i}-xx"}
                for i in range(n)]
        assert _score(pile)["score"] < 65, n
    assert _score([{"type": "file", "path": f"f{i}.txt",
                    "min_bytes": 101, "contains": f"unique-{i}-xx"}
                   for i in range(8)])["score"] == 58


def test_alternating_content_types_still_decay():
    # Rotating type names across artifacts is the same pile.
    types = ["file", "text", "document", "archive"]
    pile = []
    for i in range(8):
        ctype = types[i % len(types)]
        check = {"type": ctype, "path": f"a{i}.bin",
                 "contains": f"specific needle number {i} here"}
        pile.append(check)
    assert _score(pile)["score"] < 65
    assert "pile of" in _lint(pile) or "decays" in _lint(pile)


def test_facets_on_one_artifact_not_decayed():
    # file+document+text on ONE path: one artifact, no decay
    # (the document template shape; anchor pinned below).
    checks = [
        {"type": "file", "path": "report.md", "min_bytes": 2000,
         "contains": "Quarterly results and outlook"},
        {"type": "document", "path": "report.md",
         "contains": ["Quarterly results and outlook",
                      "Revenue grew in every region"],
         "min_length": 2000},
        {"type": "text", "path": "report.md",
         "contains": "final section heading text",
         "min_length": 2000},
    ]
    result = _score(checks)
    assert not any("pile of similar" in s
                   for s in result["suggestions"])


def test_diverse_weak_pile_below_strong():
    pile = [
        {"type": "git", "path": ".", "clean": True,
         "branch": "main", "changed_files_max": 0},
        {"type": "url", "url": "http://localhost:8000/",
         "expect_status": 200,
         "contains": "Welcome to the checkout page"},
        {"type": "archive", "path": "dist.zip",
         "contains": ["dist/index.html", "dist/app.js"]},
        {"type": "data", "path": "d.csv", "min_rows": 1,
         "columns": ["id", "name"]},
        {"type": "document", "path": "r.pdf",
         "contains": "Quarterly Report", "min_pages": 1},
        {"type": "video-score", "path": "v.mp4", "min_score": 10},
        {"type": "screenshot", "url": "file:///tmp/page.html",
         "min_width": 1280, "min_height": 800},
        {"type": "file", "path": "out.txt", "sha256": "b" * 64},
    ]
    result = _score(pile, task="build website page video report")
    assert result["score"] == 71
    assert result["score"] < 75  # not strong


# ---------------------------------------------------------- vendored --

def test_vendored_checks_discounted_and_linted():
    vendored = [{"type": "file",
                 "path": f"node_modules/pkg{i}/index.js",
                 "min_bytes": 5000,
                 "contains": f"export function widget{i}Factory()"}
                for i in range(4)]
    tests = {"type": "command", "command": "pytest -q",
             "min_tests_passed": 20}
    own = [dict(c, path=f"src/pkg{i}/index.js")
           for i, c in enumerate(vendored)]
    assert _score(vendored + [tests])["score"] == 58
    pinned = {"type": "file", "path": "tests/test_widget.py",
              "min_bytes": 200, "sha256": "a" * 64,
              "contains": ["test_widget_factory", "assert"]}
    assert _score(own + [pinned, tests])["score"] > 85
    assert "vendored" in _lint(vendored)
    for path in ("vendor/lib.go", ".venv/lib/x.py",
                 "src/__pycache__/x.pyc", "third_party/y.js"):
        check = {"type": "file", "path": path, "min_bytes": 5000,
                 "contains": "some specific needle text"}
        assert "vendored" in _lint([check]), path


def test_generated_output_lint_only_with_no_rebuild():
    check = {"type": "file", "path": "dist/bundle.js",
             "min_bytes": 100000, "contains": "compiledWidgetChunk"}
    assert "generated output" in _lint([check])
    with_build = [check, {"type": "command",
                          "command": "npm run build"}]
    assert "generated output" not in _lint(with_build)


# ----------------------------------------------------- self-printed --

def test_self_printed_needle_earns_nothing():
    needle = "checkout total computed correctly"
    for command in (
            f"pytest -q && echo '{needle}'",
            f"echo '{needle}' && pytest -q",
            f"grep '{needle}' src/app.py",
            f"grep -q '{needle}' src/app.py && echo done",
            f"python3 -c \"print('{needle}')\" && pytest -q",
            f"printf '%s\\n' '{needle}'; pytest -q",
            f"bash -c \"pytest -q && echo '{needle}'\""):
        check = {"type": "command", "command": command,
                 "stdout_contains": needle}
        result = _score([check])
        assert result["components"]["specificity"]["points"] == 0, \
            command
        assert result["components"]["command"]["points"] == 15, \
            command
        assert "printed by the command itself" in _lint([check]), \
            command


def test_label_beside_computed_value_still_counts():
    check = {"type": "command",
             "command": "python3 -c \"import csv; "
                        "n=sum(1 for _ in csv.reader("
                        "open('d.csv'))); print(n, 'rows')\"",
             "stdout_contains": "rows"}
    result = _score([check])
    assert result["components"]["specificity"]["points"] > 0
    assert "printed by the command itself" not in _lint([check])


# -------------------------------------------------- archive / headers --

def test_archive_member_names_capped():
    check = {"type": "archive", "path": "dist.zip",
             "contains": ["dist/index.html", "dist/app.js",
                          "dist/style.css"]}
    result = _score([check])
    assert result["components"]["specificity"]["points"] == 4.0
    assert result["score"] == 28
    # Shape/hash assertions still earn on top of the cap.
    pinned = dict(check, sha256="a" * 64, min_members=10,
                  max_members=20, format="zip")
    assert _score([pinned])["components"]["specificity"][
        "points"] > 4.0


def test_generic_headers_count_quarter():
    generic = {"type": "url", "url": "https://example.com",
               "expect_status": 200,
               "expect_headers": {"server": "nginx",
                                  "content-type": "text/html",
                                  "x-powered-by": "Express",
                                  "cache-control": "no-cache"}}
    specific = {"type": "url", "url": "https://example.com",
                "expect_status": 200,
                "expect_headers": {"x-app-version": "checkout-2.4.1"}}
    assert _score([generic])["components"]["specificity"][
        "points"] <= _score([specific])["components"][
            "specificity"]["points"]
    assert "stock server headers" in _lint([generic])
    assert "stock server headers" not in _lint([specific])


# ------------------------------------------------------ determinism --

def test_score_is_permutation_invariant():
    claims = [
        [{"type": "file", "path": "a.txt",
          "contains": "checkout total computed"},
         {"type": "text", "path": "a.txt", "contains": "checkout"}],
        [{"type": "file", "path": "a.txt",
          "contains": "checkout total computed correctly"},
         {"type": "file", "path": "b.txt",
          "contains": "checkout total computed"}],
        HONEST + [
            {"type": "git", "path": ".", "clean": True,
             "branch": "main"},
            {"type": "url", "url": "http://localhost:8000/",
             "expect_status": 200, "contains": "Welcome page here"},
            {"type": "archive", "path": "d.zip",
             "contains": ["dist/index.html"]},
            {"type": "screenshot", "path": "s.png",
             "min_width": 1280, "min_height": 800},
        ],
    ]
    for checks in claims:
        scores = {_score(list(perm))["score"]
                  for perm in itertools.permutations(checks)}
        assert len(scores) == 1, scores
    # Needle order inside one check too.
    a = [{"type": "file", "path": "a.txt",
          "contains": ["checkout", "checkout total computed"]}]
    b = [{"type": "file", "path": "a.txt",
          "contains": ["checkout total computed", "checkout"]}]
    assert _score(a)["score"] == _score(b)["score"]
    # Determinism: same claim, same score, repeatedly.
    assert len({_score(HONEST)["score"] for _ in range(5)}) == 1


# ------------------------------------------------------------- lint --

def test_lint_title_only_document_and_sha_only():
    doc = {"type": "document", "path": "r.pdf",
           "contains": "Quarterly Report"}
    assert "title-only" in _lint([doc])
    assert "title-only" not in _lint(
        [dict(doc, min_length=2000)])
    sha_only = [{"type": "file", "path": "out.txt",
                 "sha256": "a" * 64}]
    assert "bare sha256 pin" in _lint(sha_only)
    assert "bare sha256 pin" not in _lint(sha_only + HONEST)


def test_lint_loopback_only_when_task_claims_deployed():
    url = {"type": "url", "url": "http://localhost:8000/",
           "expect_status": 200, "contains": "Checkout page here"}
    assert "loopback" in _lint([url], task="deploy the site live")
    assert "loopback" not in _lint([url], task="build the page")
    shot = {"type": "screenshot", "url": "file:///tmp/page.html",
            "min_width": 1280, "min_height": 800}
    assert "loopback" in _lint([shot],
                               task="publish the production page")
    # Localhost scores the same as public: local work is real.
    public = dict(url, url="https://shop.acme.com/")  # round 9: example.com is reserved stock, capped
    assert _score([url])["score"] == _score([public])["score"]


def test_existing_weak_lint_warnings_present():
    cases = [
        ({"type": "data", "path": "d.csv", "min_rows": 1,
          "columns": ["id"]}, "min_rows is 1"),
        ({"type": "document", "path": "r.pdf",
          "contains": ["Title text here", "Section text here"],
          "min_pages": 1}, "min_pages is 1"),
        ({"type": "video-score", "path": "v.mp4",
          "min_score": 10}, "below 50"),
        ({"type": "url", "url": "https://example.com",
          "expect_status": 200}, "no contains"),
        ({"type": "diff", "before": "a.png", "after": "a.png"},
         "same file"),
        ({"type": "git", "path": ".",
          "changed_files_max": 100000}, "changed_files_max"),
    ]
    for check, fragment in cases:
        assert fragment in _lint([check]), (check, fragment)
    huge_age = Claim(task="t", checks=HONEST,
                     max_age_seconds=10 ** 9)
    messages = " | ".join(w["message"]
                          for w in lint_claim(huge_age))
    assert "freshness limit in name only" in messages
    assert _score(HONEST, age=10 ** 9)["components"][
        "freshness"]["points"] == 0


def test_cap_math_explains_headline():
    pile = [{"type": "json", "path": f"f{i}.json",
             "key": "status", "equals": "ok"} for i in range(8)]
    result = _score(pile)
    component_sum = sum(c["points"]
                        for c in result["components"].values())
    assert result["score"] == 49
    assert result["cap"] == {"points": 49,
                             "reason": "trivial-pin ceiling"}
    assert component_sum > result["score"]
    # Uncapped: headline is the rounded component sum.
    honest = _score(HONEST)
    assert honest["cap"] is None
    assert honest["score"] == round(sum(
        c["points"] for c in honest["components"].values()))


def test_lint_json_shape_stable(tmp_path, capsys):
    from showproof.cli import main
    path = tmp_path / "claim.json"
    # Claim text plus a code-template-shaped claim (strength 93):
    # lint-clean, so rc 0 pins the clean-payload shape. HONEST
    # itself stays the 65-point strength pin above.
    path.write_text(json.dumps(
        {"task": "t", "claim": "the thing is proven",
         "max_age_seconds": 3600,
         "input_lock": {"manifest_env": "SHOWPROOF_INPUT_LOCK",
                        "manifest_sha256": "b" * 64,
                        "inputs": ["tests/test_module.py"]},
         "checks": [
            {"type": "file", "path": "src/module.py",
             "min_bytes": 500,
             "contains": "def handle_checkout(order_id):",
             "not_contains": "TODO"},
            {"type": "file", "path": "tests/test_module.py",
             "min_bytes": 200, "sha256": "a" * 64,
             "contains": ["test_checkout_total_is_exact",
                          "assert"]},
            {"type": "command",
             "command": "python3 -m pytest tests -q",
             "expect_exit": 0, "stdout_contains": "passed",
             "stdout_not_contains": "Traceback",
             "min_tests_passed": 20, "max_tests_skipped": 0},
            {"type": "command",
             "command": "python3 -m app --checkout-demo",
             "expect_exit": 0,
             "stdout_contains":
                 "checkout total computed correctly"}]}))
    assert main(["lint", str(path), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    # next_action (weak-model loop fix): every lint outcome names
    # the one exact next command; clean means interrogate next,
    # check only after that -- never check straight from lint.
    # Optional repeat_unchanged_lint / rewrite_note /
    # strength_gate keys stay absent on a first clean lint.
    assert set(payload) == {"claim", "warnings",
                            "proof_strength", "ok",
                            "next_action"}
    assert payload["next_action"].startswith(
        "showproof interrogate ")
    assert payload["next_action"].endswith(
        "; check only if clean")
    assert set(payload["proof_strength"]) == {
        "score", "grade", "weak", "components", "suggestions",
        "cap"}
    for warning in payload["warnings"]:
        assert set(warning) == {"level", "check", "message"}
    assert payload["warnings"] == []
    assert payload["ok"] is True


# ------------------------------------------------------------ explain --

def test_explain_video_score_subtitle_hdr_audio_stream():
    check = {"type": "video-score", "path": "v.mp4",
             "min_score": 85, "audio_stream": 1}
    explained = explain_claim(Claim(task="t", checks=[check]))
    will = " ".join(explained["checks"][0]["will_verify"])
    assert "soft-subtitle" in will
    assert "bitmap" in will
    assert "HDR" in will and "84" in will
    assert "audio stream 1" in will
    sfx = dict(check, profile="sfx")
    will = " ".join(explain_claim(
        Claim(task="t", checks=[sfx]))["checks"][0]["will_verify"])
    assert "HDR" in will  # colour leg applies under sfx too


def test_explain_lint_strength_fuzz_all_fields():
    samples = {
        "path": "x.bin", "url": "https://example.com/x",
        "command": "pytest -q", "cwd": ".", "before": "a.png",
        "after": "b.png", "baseline": "base.png",
        "chromium_path": "/usr/bin/chromium",
        "contains": "specific needle text",
        "not_contains": "forbidden text",
        "stdout_contains": "passed ok",
        "stderr_contains": "warn text",
        "stdout_not_contains": "Traceback",
        "stderr_not_contains": "Error:",
        "regex": "total: [0-9]+", "key": "a.b", "equals": 42,
        "data": {"a": 1}, "text": "hello specific text",
        "columns": ["id", "name"], "column_types": {"id": "int"},
        "no_nulls_in": ["id"], "headers": {"x-a": "b"},
        "expect_headers": {"x-app": "checkout"},
        "not_expect_headers": ["server"], "env": {"FOO": "bar"},
        "sha256": "a" * 64, "branch": "main",
        "contains_commit": "abc1234", "aspect_ratio": "9:16",
        "video_codec": "h264", "audio_codec": "aac",
        "format": "csv", "profile": "speech",
    }
    bools = {"exists", "clean", "not_blank", "has_audio",
             "not_static", "not_silent", "follow_redirects",
             "captions_burned", "same_dimensions"}
    nums = {"min_bytes": 1000, "max_bytes": 99999,
            "min_width": 1280, "min_height": 800, "width": 1280,
            "height": 800, "max_width": 1920, "max_height": 1080,
            "min_duration": 10, "max_duration": 60, "min_fps": 24,
            "max_fps": 60, "min_score": 85, "min_rows": 100,
            "min_pages": 3, "max_pages": 10, "pages": 3,
            "min_length": 500, "min_members": 3, "max_members": 100,
            "max_total_bytes": 1000000, "changed_files_max": 0,
            "expect_status": 200, "min_tests_passed": 20,
            "max_tests_skipped": 0, "expect_exit": 0,
            "timeout": 60, "wait_ms": 100, "viewport_width": 1280,
            "viewport_height": 800, "frame_at": 1.5,
            "max_mean_diff": 2.0, "min_mean_diff": 5.0,
            "max_changed_fraction": 0.1,
            "min_changed_fraction": 0.01, "min_stdev": 15,
            "audio_stream": 0, "channels": 2, "sample_rate": 48000,
            "min_lufs": -16, "max_lufs": -12,
            "max_true_peak_db": -1, "max_dc_offset": 0.01,
            "max_clipped_ratio": 0.01, "max_events_per_second": 2,
            "min_silence_ratio": 0.1, "max_silence_ratio": 0.5,
            "max_end_spike_db": 6,
            "max_tail_slope_db_per_second": 1,
            "min_motion_correlation": 0.5, "max_age_seconds": 3600}

    def value(field_name):
        if field_name in bools:
            return True
        if field_name in nums:
            return nums[field_name]
        return copy.deepcopy(samples.get(field_name, "x"))

    for ctype in CHECK_TYPES:
        base = {"type": ctype}
        for field_name in ("path", "url", "command", "before",
                           "after", "min_score"):
            if field_name in _FIELDS[ctype]:
                base[field_name] = value(field_name)
        combos = [sorted(_FIELDS[ctype])] + [
            [f] for f in sorted(_FIELDS[ctype])]
        for combo in combos:
            check = dict(base)
            for field_name in combo:
                check[field_name] = value(field_name)
            claim = Claim(task="t", checks=[check],
                          max_age_seconds=3600)
            explain_claim(claim)
            explain_text(claim)
            proof_strength(claim)
            if len(combo) > 1:  # lint on the maximal shape
                lint_claim(claim)


# ------------------------------------------------------------ anchors --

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
        assert raw["score"] == 49, (name, raw)  # placeholder cap
        blob = re.sub(r"REPLACE_ME[A-Z_]*",
                      "a realistic filled value here",
                      json.dumps(get_template(name)))
        filled = proof_strength(json.loads(blob))
        assert filled["score"] == exact[name], (name, filled)
