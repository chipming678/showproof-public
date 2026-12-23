"""Loop 171: strength/lint adversarial gaming round 6.

Measured before -> after (honest file+tests claim = 65, unchanged):
- Trivial piles bought coverage: 8 not_contains-only files
  scored 42 with 23/25 coverage, 8 exists-only 30 (12/25),
  8 diverse trivial kinds 34 (17.5/25). Substance-weight
  <= 0.5 groups now contribute at most one effective check
  in aggregate: 28 / 24 / 26, coverage 9 / 6 / 9. Honest +
  two trivial files is unchanged (68).
- Fixture/snapshot paths scored like source: 4 fixture files
  + tests 89, same as 4 src files + tests. Quarter credit
  like vendored paths: 58. Lint names the fixture path.
- Self-echo escapes: needle handed verbatim as an argument
  (`node app.js 'needle'` 45, `--label 'needle'` 45) or env
  value, `process.stdout.write('needle')` (25), ruby
  `STDOUT.write 'needle'` (36), `grep -q .` / `grep -q ''`
  (45), `curl -f data:...` / `file://...` (45), listing
  modes (`find`, `ps`, `docker ps`, `kubectl get pods`,
  `cargo test -- --list`) and bare `sha256sum file` (45)
  all earned command/needle credit. Now trivial or
  needle-free (15-36, specificity 0 where self-echoed).
  Conversely `print(open('app.py').read())` was called
  trivial (any print qualified); computed prints are
  meaningful again, constant/concatenated/variable-bound
  literal prints stay trivial.
- sha256 pin of trivial content (empty, "hello\\n", "{}",
  "null", ...) scored 29 with 5 specificity, same as a real
  pin: now 19, specificity 0, lint warns.
- Archive of generic members only (README/LICENSE/
  index.html/main.py) scored 29, same as specific members:
  generic members count a quarter, 25; README-only 25 -> 21.
- Data shape without rows: 1-row CSV, 20 typed non-null
  columns, scored 30 (specificity 6.5): column-shape credit
  caps at 2 under min_rows 10, now 25. min_rows 100 is
  unchanged (32).
- Git clean+branch+changed_files_max 0 (an empty repo)
  stacked to specificity 5 / score 24: caps at 3.5 without
  a pinned commit, now 22; with contains_commit unchanged.
- equals {} / [] scored like a real pin (28, specificity
  4 with a deep key): now 25 / 2.5, lint warns.
- Duration-free video proof: video-score 85 alone 29
  (a 1s clip scores like the film), 1s full-res video 36,
  video+video-score+image+audio with no duration anywhere
  67. Now 22 / 30 / 62; the same claim with min_duration
  scores 73. Lint warns on both shapes.

Probed sound, pinned: exact duplicates score once, splitting
one file's needles across checks scores no more than one
check, permutation invariance, claim cannot set its own
--min-strength gate (unknown top-level field), compare
flags a forged strength gate as inconsistent, self-diff /
self-baseline / data: URL / trivial bounds earn ~nothing,
localhost scores like public (local work is real; lint
warns only when the task claims deployed work).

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

from showproof.claim import Claim, ClaimError, load_claim, parse_claim
from showproof.compare import compare_gate, compare_receipts
from showproof.explain import lint_claim
from showproof.strength import proof_strength, strength_gate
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


def _spec(checks, **kw):
    return _score(checks, **kw)["components"]["specificity"]["points"]


# ------------------------------------------------------- trivial piles --

def test_trivial_piles_cannot_buy_coverage():
    assert _score(HONEST)["score"] == 65
    absence = [{"type": "file", "path": f"f{i}.txt",
                "not_contains": "forbidden string xyz"}
               for i in range(8)]
    result = _score(absence)
    assert result["score"] == 18  # padding: zero coverage weight
    assert result["components"]["coverage"]["points"] == 0.0
    exists = [{"type": "file", "path": f"f{i}.txt"}
              for i in range(8)]
    assert _score(exists)["score"] == 18
    assert _score(exists)["components"]["coverage"]["points"] == 0.0
    diverse = [
        {"type": "file", "path": "a.txt"},
        {"type": "image", "path": "i.png"},
        {"type": "git", "path": "."},
        {"type": "url", "url": "https://example.com"},
        {"type": "archive", "path": "d.zip"},
        {"type": "data", "path": "d.csv"},
        {"type": "document", "path": "r.pdf"},
        {"type": "video", "path": "v.mp4"},
    ]
    assert _score(diverse)["score"] == 26
    # One or two trivial checks beside real proof still count.
    assert _score(HONEST + [{"type": "file", "path": "x.txt"},
                            {"type": "file", "path": "y.txt"}]
                  )["score"] == 65  # trivial beside proof: +0
    # A pile cannot clear an operator strength gate either.
    gate = strength_gate(_score(absence), 50)
    assert gate["passed"] is False


def test_splitting_and_duplication_do_not_inflate():
    split = [{"type": "file", "path": "a.txt",
              "contains": f"unique specific needle {i} xyz"}
             for i in range(10)]
    one = [{"type": "file", "path": "a.txt",
            "contains": [f"unique specific needle {i} xyz"
                         for i in range(10)]}]
    assert _score(split)["score"] <= _score(one)["score"]
    duplicated = HONEST + copy.deepcopy(HONEST)
    assert _score(duplicated)["score"] == _score(HONEST)["score"]
    renamed = [dict(c, name=f"copy {i}")
               for i, c in enumerate(copy.deepcopy(HONEST))]
    assert _score(HONEST + renamed)["score"] == 65


def test_permutation_invariance_with_new_shapes():
    checks = HONEST + [
        {"type": "file", "path": "tests/fixtures/expected.txt",
         "contains": "fixture needle text here"},
        {"type": "archive", "path": "d.zip",
         "contains": ["README.md", "dist/checkout-widget.js"]},
        {"type": "data", "path": "d.csv", "min_rows": 1,
         "columns": ["id", "name", "total", "region"]},
        {"type": "git", "path": ".", "clean": True,
         "branch": "main", "changed_files_max": 0},
        {"type": "video-score", "path": "v.mp4", "min_score": 85},
    ]
    scores = {_score(list(perm))["score"]
              for perm in itertools.permutations(checks)}
    assert len(scores) == 1, scores


# ------------------------------------------------------------- fixtures --

def test_fixture_paths_discounted_and_linted():
    tests = {"type": "command", "command": "pytest -q",
             "min_tests_passed": 20}
    for base in ("tests/fixtures", "testdata", "__snapshots__",
                 "golden"):
        pile = [{"type": "file", "path": f"{base}/f{i}.txt",
                 "min_bytes": 5000,
                 "contains": f"export function widget{i}Factory()"}
                for i in range(4)]
        assert _score(pile + [tests])["score"] == 58, base
        assert "fixture/snapshot path" in _lint(pile), base
    src = [{"type": "file", "path": f"src/f{i}.txt",
            "min_bytes": 5000,
            "contains": f"export function widget{i}Factory()"}
           for i in range(4)]
    pinned = {"type": "file", "path": "tests/test_widget.py",
              "min_bytes": 200, "sha256": "a" * 64,
              "contains": ["test_widget_factory", "assert"]}
    assert _score(src + [pinned, tests])["score"] == 92
    assert "fixture/snapshot path" not in _lint(src)
    snap = {"type": "file", "path": "src/__tests__/app.snap",
            "contains": "specific snapshot needle text"}
    assert "fixture/snapshot path" in _lint([snap])


# ------------------------------------------------------------ self-echo --

@pytest.mark.parametrize("command", [
    f"node app.js '{NEEDLE}'",
    f"python3 script.py --label '{NEEDLE}'",
    f"python3 script.py --label='{NEEDLE}'",
    f"LABEL='{NEEDLE}' python3 script.py",
    "pytest -q && python3 -c \"print('checkout total ' + "
    "'computed correctly')\"",
    f"pytest -q && python3 -c \"x='{NEEDLE}'; print(x)\"",
])
def test_verbatim_needle_earns_no_specificity(command):
    check = {"type": "command", "command": command,
             "stdout_contains": NEEDLE}
    assert _spec([check]) == 0, command
    assert "printed by the command itself" in _lint([check]), command


def test_env_needle_and_runner_selection_exemption():
    check = {"type": "command", "command": "python3 script.py",
             "env": {"LABEL": NEEDLE}, "stdout_contains": NEEDLE}
    assert _spec([check]) == 0
    # pytest -k selects work; the runner printing the selected
    # test's name is not an echo by construction.
    runner = {"type": "command",
              "command": "pytest -q -k checkout_total_computed",
              "stdout_contains": "checkout_total_computed"}
    assert _spec([runner]) > 0


@pytest.mark.parametrize("command", [
    f"node -e \"process.stdout.write('{NEEDLE}')\"",
    f"ruby -e \"STDOUT.write '{NEEDLE}'\"",
    "grep -q . src/app.py",
    "grep -q '' src/app.py",
    "grep -q '.*' src/app.py",
    "curl -f data:text/html,hi",
    "curl -f file:///tmp/page.html",
    "find . -name '*.py'",
    "ps aux",
    "docker ps",
    "kubectl get pods",
    "cargo test -- --list",
])
def test_trivial_command_shapes(command):
    check = {"type": "command", "command": command,
             "stdout_contains": NEEDLE}
    result = _score([check])
    assert result["components"]["command"]["points"] == 1, command
    assert _spec([check]) == 0, command


def test_hash_command_and_computed_print():
    # Bare hashing proves existence; -c verification is real.
    bare = {"type": "command", "command": "sha256sum src/app.py",
            "stdout_contains": NEEDLE}
    assert _score([bare])["components"]["command"]["points"] == 11
    verify = {"type": "command",
              "command": "sha256sum -c sums.txt",
              "stdout_contains": "src/app.py: OK"}
    assert _score([verify])["components"]["command"]["points"] == 20
    # A computed print is not trivial; a literal one still is.
    computed = {"type": "command",
                "command": "python3 -c \"print(open('src/app.py')"
                           ".read())\"",
                "stdout_contains": NEEDLE}
    assert _score([computed])["components"]["command"]["points"] \
        == 20
    assert "echo-only/trivial" not in _lint([computed])
    literal = {"type": "command",
               "command": f"python3 -c \"print('{NEEDLE}')\"",
               "stdout_contains": NEEDLE}
    assert _score([literal])["components"]["command"]["points"] == 1


# ------------------------------------------- trivial pins / shape caps --

@pytest.mark.parametrize("content", [
    "", "\n", "hello\n", "hello world\n", "{}", "[]", "null",
    "ok", "test", "0",
])
def test_trivial_sha256_earns_nothing(content):
    digest = hashlib.sha256(content.encode()).hexdigest()
    check = {"type": "file", "path": "a.txt", "sha256": digest}
    assert _spec([check]) == 0
    assert _score([check])["score"] == 18
    assert "hash of trivial content" in _lint([check])
    real = {"type": "file", "path": "a.txt", "sha256": "b" * 64}
    assert _spec([real]) == 5
    assert "hash of trivial content" not in _lint([real])


def test_generic_archive_members_count_quarter():
    generic = {"type": "archive", "path": "d.zip",
               "contains": ["README.md", "LICENSE", "index.html",
                            "main.py"],
               "min_members": 4}
    specific = {"type": "archive", "path": "d.zip",
                "contains": ["dist/checkout-widget.js",
                             "dist/payment-form.css",
                             "assets/hero-banner.png",
                             "docs/api-reference.html"],
                "min_members": 4}
    assert _score([generic])["score"] == 25
    assert _score([specific])["score"] == 29
    assert "only generic members" in _lint([generic])
    assert "only generic members" not in _lint([specific])
    readme_only = {"type": "archive", "path": "d.zip",
                   "contains": ["README.md"], "min_members": 1}
    assert _score([readme_only])["score"] == 21
    # Path-specific pins are not generic, whatever the basename
    # (the scaffold's own archive check names dist/app.py).
    scaffold_shape = {"type": "archive", "path": "d.zip",
                      "contains": ["README.md", "dist/app.py"],
                      "min_members": 2}
    assert "only generic members" not in _lint([scaffold_shape])


def test_data_shape_needs_rows():
    shape = {"type": "data", "path": "d.csv",
             "columns": [f"c{i}" for i in range(20)],
             "column_types": {f"c{i}": "int" for i in range(20)},
             "no_nulls_in": [f"c{i}" for i in range(20)]}
    one_row = dict(shape, min_rows=1)
    assert _score([one_row])["score"] == 25
    assert "min_rows under 10" in _lint([one_row])
    real = dict(shape, min_rows=100)
    # 30 since loop209: column shape caps at 4 however the
    # same columns are restated across the three fields.
    assert _score([real])["score"] == 30
    assert "min_rows under 10" not in _lint([real])


def test_git_without_commit_caps():
    empty_repo = {"type": "git", "path": ".", "clean": True,
                  "branch": "main", "changed_files_max": 0}
    assert _spec([empty_repo]) == 3.5
    assert _score([empty_repo])["score"] == 22
    assert "pins no commit" in _lint([empty_repo])
    pinned = dict(empty_repo, contains_commit="abc1234def")
    assert _spec([pinned]) == 8
    assert "pins no commit" not in _lint([pinned])


def test_empty_equals_is_a_stub_pin():
    for value in ({}, []):
        check = {"type": "json", "path": "d.json",
                 "key": "a.b.c", "equals": value}
        assert _score([check])["score"] == 25
        assert "default/stub" in _lint([check])
    real = {"type": "json", "path": "d.json", "key": "a.b.c",
            "equals": {"total": 42}}
    assert _score([real])["score"] > 25


# ------------------------------------------------------------- duration --

def test_duration_free_video_proof_caps():
    score_only = {"type": "video-score", "path": "v.mp4",
                  "min_score": 85}
    assert _score([score_only])["score"] == 22
    assert "no duration assertion" in _lint([score_only])
    clip = {"type": "video", "path": "v.mp4", "min_duration": 1,
            "min_width": 1080, "min_height": 1920,
            "not_static": True}
    assert _score([clip])["score"] == 30
    no_dur = {k: v for k, v in clip.items() if k != "min_duration"}
    assert "no min_duration" in _lint([no_dur])
    pile = [
        score_only,
        {"type": "video", "path": "v.mp4", "min_width": 1080,
         "min_height": 1920, "not_static": True},
        {"type": "image", "path": "f.png", "min_width": 1080,
         "min_height": 1920},
        {"type": "audio", "path": "v.mp4", "not_silent": True,
         "min_lufs": -20, "max_lufs": -10},
    ]
    assert _score(pile)["score"] == 62
    backed = copy.deepcopy(pile)
    backed[1]["min_duration"] = 30
    backed[3]["min_duration"] = 30
    assert _score(backed)["score"] == 73
    assert "no duration assertion" not in _lint(backed)


# --------------------------------------------------------- probed sound --

def test_claim_cannot_set_its_own_gate():
    for extra in ({"min_strength": 0}, {"strength": 100},
                  {"proof_strength": {"score": 100}}):
        claim = {"task": "t", "checks": HONEST, **extra}
        with pytest.raises(ClaimError):
            parse_claim(claim)


def test_compare_forged_gate_is_inconsistent():
    checks = [{"type": "file", "name": "index", "status": "pass"}]
    # claim_hash must be a real sha256 hex digest: a malformed
    # one ("h1") is itself inconsistent under the forged-receipt
    # hardening, which masked the gate behaviour under test.
    old = {"task": "t", "verdict": "PASS", "passed": 1, "total": 1,
           "claim_hash": "a" * 64,
           "checked_at": "2026-12-15T01:00:00Z",
           "proof_strength": {"score": 80}, "checks": checks}
    forged = dict(old, checked_at="2026-12-15T02:00:00Z",
                  proof_strength={"score": 30},
                  strength_gate={"min_strength": 75, "score": 30,
                                 "passed": True})
    report = compare_receipts(old, forged)
    assert report["inconsistent"]
    assert compare_gate(report)[0] == 2
    # A recorded strength drop gates as a regression.
    dropped = dict(old, checked_at="2026-12-15T02:00:00Z",
                   proof_strength={"score": 30})
    assert compare_gate(compare_receipts(old, dropped))[0] == 1


def test_self_compare_and_trivial_bounds_still_earn_nothing():
    diff = {"type": "diff", "before": "./a.png", "after": "a.png",
            "max_mean_diff": 0}
    assert _spec([diff]) == 0
    assert "same file" in _lint([diff])
    data_url = {"type": "url",
                "url": "data:text/html,checkout total computed",
                "expect_status": 200, "contains": NEEDLE}
    assert _spec([data_url]) == 0
    trivial = [
        {"type": "file", "path": "a.txt", "min_bytes": 0},
        {"type": "video", "path": "v.mp4", "min_duration": 0,
         "max_duration": 99999, "min_width": 2, "min_height": 2},
        {"type": "data", "path": "d.csv", "min_rows": 0},
        {"type": "archive", "path": "d.zip", "min_members": 0,
         "max_members": 1000000},
        {"type": "git", "path": ".", "changed_files_max": 99999},
    ]
    assert _score(trivial)["score"] < 30
    # Localhost is real local work; only a deployed claim warns.
    local = {"type": "url", "url": "http://localhost:8000/",
             "expect_status": 200, "contains": "Checkout page here"}
    public = dict(local, url="https://shop.acme.com/")  # round 9: example.com is reserved stock, capped
    assert _score([local])["score"] == _score([public])["score"]
    assert "loopback" not in _lint([local], task="build the page")
    assert "loopback" in _lint([local], task="deploy it live")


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
