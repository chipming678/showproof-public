"""Dec 23 false-pass holes, regression-named.

1. Light hardcoded fix: add(a, b) returning constant 5 was
   red on a-b and green on 2+3 / 1+4 / 0+5 (every author
   case sharing one expected value) -> LIGHT PASS 66.
   Pinning the test files does not close that; capping
   unpinned light runs would kill the normal flow. The
   mechanical shape refused instead: a changed function
   that ignores its inputs and returns only constants.
2. Visible-test deletion: an unpinned runner beside a real
   anchor (recount) scored 93, so deleting/weakening the
   presented tests was invisible at the 80 gate. An unpinned
   runner now caps at 79 regardless of other anchors.
Honest use must survive both: a real fix with varied cases
still LIGHT PASSes unpinned, and a pinned suite still
clears the full gate.
"""
import copy
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.cli import main  # noqa: E402
from showproof.light import constant_return_fix  # noqa: E402
from showproof.strength import independent_anchor, proof_strength  # noqa: E402

BROKEN = "def add(a, b):\n    return a - b\n" + "# pad\n" * 40
HARDCODED = "def add(a, b):\n    return 5\n" + "# pad\n" * 40
FIXED = "def add(a, b):\n    return a + b\n" + "# pad\n" * 40
# Every case shares one expected value: the hardcoded shape.
SAME_VALUE_TESTS = (
    "import unittest\nfrom calc import add\n\n\n"
    "class T(unittest.TestCase):\n"
    "    def test_a(self): self.assertEqual(add(2, 3), 5)\n"
    "    def test_b(self): self.assertEqual(add(1, 4), 5)\n"
    "    def test_c(self): self.assertEqual(add(0, 5), 5)\n")
# Varied expected values, zero and negative included.
VARIED_TESTS = (
    "import unittest\nfrom calc import add\n\n\n"
    "class T(unittest.TestCase):\n"
    "    def test_a(self): self.assertEqual(add(2, 3), 5)\n"
    "    def test_b(self): self.assertEqual(add(10, 20), 30)\n"
    "    def test_c(self): self.assertEqual(add(-1, 1), 0)\n")


def _git(tmp_path, *argv):
    subprocess.run(["git", "-C", str(tmp_path), *argv],
                   check=True, capture_output=True)


def _commit_all(tmp_path):
    if not (tmp_path / ".git").exists():
        _git(tmp_path, "init", "-q")
        _git(tmp_path, "config", "user.email", "t@example.com")
        _git(tmp_path, "config", "user.name", "t")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "-c", "core.hooksPath=/dev/null",
         "-c", "commit.gpgsign=false", "commit", "-qm", "pre-fix")


def _run_light(tmp_path, capsys, monkeypatch):
    claim = {
        "task": "Fix add", "claim": "add sums, tests pass",
        "max_age_seconds": 3600,
        "checks": [
            {"type": "file", "path": "calc.py", "min_bytes": 200,
             "contains": ["def add(a, b):"],
             "not_contains": ["TODO"]},
            {"type": "command",
             "command": f"{sys.executable} -m unittest "
                        "test_calc -v",
             "expect_exit": 0,
             "stderr_contains": "Ran 3 tests",
             "min_tests_passed": 3, "max_tests_skipped": 0,
             "timeout": 120},
        ],
    }
    path = tmp_path / "claim.json"
    path.write_text(json.dumps(claim))
    monkeypatch.chdir(tmp_path)
    code = main(["check", str(path), "--light", "--no-history"])
    out = capsys.readouterr()
    return code, out.out + out.err


# --- 1. light hardcoded fix ------------------------------------

def test_light_hardcoded_constant_add_refused(
        tmp_path, capsys, monkeypatch):
    (tmp_path / "calc.py").write_text(BROKEN)
    (tmp_path / "test_calc.py").write_text(SAME_VALUE_TESTS)
    _commit_all(tmp_path)
    # Tests are committed (git-pinned) and unchanged: pinning
    # them never closed this hole.
    (tmp_path / "calc.py").write_text(HARDCODED)
    code, out = _run_light(tmp_path, capsys, monkeypatch)
    assert code == 1, out
    assert out.startswith("LIGHT FAIL"), out
    assert "ignore their inputs" in out and "constant" in out


def test_light_honest_unpinned_fix_still_passes(
        tmp_path, capsys, monkeypatch):
    # Normal flow: regression tests written beside the fix,
    # unpinned, varied expected values. Still LIGHT PASS.
    (tmp_path / "calc.py").write_text(BROKEN)
    (tmp_path / "test_calc.py").write_text(VARIED_TESTS)
    _commit_all(tmp_path)
    (tmp_path / "calc.py").write_text(FIXED)
    code, out = _run_light(tmp_path, capsys, monkeypatch)
    assert code == 0, out
    assert out.startswith("LIGHT PASS"), out


def test_constant_return_detector_shapes():
    base = b"def add(a, b):\n    return a - b\n"
    assert constant_return_fix(
        "calc.py", b"def add(a, b):\n    return 5\n",
        base) == ["add"]
    assert constant_return_fix(
        "calc.py", b"def add(a, b):\n    return a + b\n",
        base) == []
    # No-input constant getter: ordinary, not flagged.
    assert constant_return_fix(
        "calc.py", b"def version():\n    return '2.0'\n",
        base) == []
    # Unchanged constant function: not this fix.
    same = b"def flag(x):\n    return True\n"
    assert constant_return_fix("calc.py", same, same) == []
    # JS literal shape; real JS fix not flagged.
    assert constant_return_fix(
        "calc.js",
        b"function add(a, b) { return 5; }\n",
        b"function add(a, b) { return a - b; }\n") == ["add"]
    assert constant_return_fix(
        "calc.js",
        b"function add(a, b) { return a + b; }\n",
        b"function add(a, b) { return a - b; }\n") == []
    # Other languages: not judged (documented limit).
    assert constant_return_fix(
        "calc.rb", b"def add(a, b)\n  5\nend\n",
        b"def add(a, b)\n  a - b\nend\n") == []


# --- 2. visible-test deletion / unpinned runner ----------------

STRONG = {
    "task": "build checkout calculator",
    "claim": "checkout calculator computes discount total",
    "max_age_seconds": 3600,
    "checks": [
        {"type": "file", "name": "impl", "path": "src/checkout.py",
         "min_bytes": 2000,
         "contains": ["def compute_checkout_total(items, discount):",
                      "return round(subtotal * (1 - discount), 2)"],
         "not_contains": "TODO"},
        {"type": "file", "name": "tests",
         "path": "tests/test_checkout.py", "min_bytes": 2000,
         "contains": ["def test_checkout_total_applies_discount():",
                      "assert compute_checkout_total(sample) "
                      "== 128400"]},
        {"type": "command", "name": "suite",
         "command": "python3 -m pytest tests/ -q",
         "min_tests_passed": 42, "max_tests_skipped": 0,
         "stdout_contains": "42 passed"},
        {"type": "command", "name": "entry",
         "command": "python3 src/checkout.py --sample",
         "stdout_contains": "checkout total ready"},
        {"type": "file", "name": "report", "path": "report.md",
         "min_bytes": 2000,
         "contains": ["Checkout total computed correctly for "
                      "sample basket",
                      "Discount applied before tax in every "
                      "region"]},
        {"type": "json", "name": "summary", "path": "summary.json",
         "key": "total", "equals": 128400},
        {"type": "command", "name": "recount",
         "command": "python3 -c \"import json; "
                    "d=json.load(open('summary.json')); "
                    "print(d['total'], 'recount')\"",
         "stdout_contains": "128400 recount"},
    ],
}


def test_visible_test_deletion_unpinned_runner_caps_79():
    # Recount anchors, suite unpinned: was 93 (gate cleared
    # over tests the claimant could delete/weakened unseen).
    anchor = independent_anchor(STRONG)
    assert anchor["kinds"] == ["derived-recount"], anchor
    assert anchor["unpinned_runner"] == ["suite"]
    result = proof_strength(STRONG)
    assert result["score"] == 79, result
    assert "unpinned" in result["cap"]["reason"]


def test_pinned_visible_tests_still_clear_gate():
    # Clear path is input_lock (locked before the work); a bare
    # sha256 pin in the claim is stability, not provenance.
    claim = copy.deepcopy(STRONG)
    claim["input_lock"] = {
        "manifest_env": "SHOWPROOF_INPUT_LOCK",
        "manifest_sha256": "b" * 64,
        "inputs": ["tests/test_checkout.py"]}
    anchor = independent_anchor(claim)
    assert not anchor["unpinned_runner"], anchor
    assert proof_strength(claim)["score"] > 79


# --- 3. no-count runner beside a real anchor -------------------
#
# Dropping min_tests_passed raised the unpinned claim above
# from 79 to 93: the cap only bound anchor-eligible runners
# (declared counts, verified provenance, no weak modes).
# Presenting a test run over unpinned tests must cap however
# the counts are (not) declared; build/lint commands beside
# an anchor must not cap.

def _variant(command=None, drop_counts=False, pin=False):
    claim = copy.deepcopy(STRONG)
    if command:
        claim["checks"][2]["command"] = command
    if drop_counts:
        claim["checks"][2].pop("min_tests_passed", None)
        claim["checks"][2].pop("max_tests_skipped", None)
    if pin:
        claim["input_lock"] = {
            "manifest_env": "SHOWPROOF_INPUT_LOCK",
            "manifest_sha256": "b" * 64,
            "inputs": ["tests/test_checkout.py"]}
    return claim


def test_no_count_runner_unpinned_caps_79_beside_anchor():
    for command in (
            "python3 -m pytest tests/ -q",
            "python3 -m pytest tests/ -q -k 'not slow'",
            "python3 -m pytest tests/ -q || true",
            "npm test", "make test", "dotnet test"):
        claim = _variant(command, drop_counts=True)
        anchor = independent_anchor(claim)
        assert anchor["unpinned_runner"] == ["suite"], (
            command, anchor)
        assert proof_strength(claim)["score"] == 79, command


def test_build_lint_commands_beside_anchor_do_not_cap():
    for command in (
            "npm run build", "npm run lint", "cargo build",
            "make build", "make check", "dotnet build",
            "swift build",
            "mix compile", "tox -s lint"):
        claim = _variant(command, drop_counts=True)
        anchor = independent_anchor(claim)
        assert not anchor["unpinned_runner"], (command, anchor)
        assert proof_strength(claim)["score"] > 79, command


def test_pinned_no_count_runner_still_clears_gate():
    claim = _variant(drop_counts=True, pin=True)
    assert not independent_anchor(claim)["unpinned_runner"]
    assert proof_strength(claim)["score"] > 79


# --- 4. constant-return evasions -------------------------------
#
# Syntactic evasions of the literal shape, each LIGHT PASS
# before folding: 5 + 0*a and a same-value lookup table
# scored LIGHT PASS 65. Folding must catch them without
# flagging clamps/defaults/flags that return different
# values on different paths.

def test_constant_return_evasions_folded():
    base = b"def add(a, b):\n    return a - b\n"
    evasions = [
        "def add(a,b):\n    return 5 + 0 * a\n",
        "def add(a,b):\n    return {(2,3):5,(1,4):5}[(a,b)]\n",
        "def add(a,b):\n    return {(2,3):5}.get((a,b), 5)\n",
        "def add(a,b):\n    return int('5')\n",
        "def add(a,b):\n    return 5 if a else 5\n",
        "def add(a,b):\n    x = 5\n    return x\n",
        "_FIVE = 5\ndef add(a,b):\n    return _FIVE\n",
        "def add(a,b):\n    return [5][0]\n",
        "def _five():\n    return 5\n"
        "def add(a,b):\n    return _five()\n",
        "add = lambda a, b: 5\n",
        "def add(a,b,_v=5):\n    return _v\n",
        "def add(a,b):\n    return sum([2, 3])\n",
        "def add(a,b):\n    return a - a + 5\n",
    ]
    for src in evasions:
        assert constant_return_fix(
            "calc.py", src.encode(), base) == ["add"], src
    js_base = b"function add(a, b) { return a - b; }\n"
    for src in (
            "function add(a,b){ return 5 + 0 * a; }",
            "const add = (a,b) => { const x = 5; return x; }",
            "function add(a,b){ return a ? 5 : 5; }"):
        assert constant_return_fix(
            "calc.js", src.encode(), js_base) == ["add"], src


def test_honest_constant_paths_not_flagged():
    base = b"def add(a, b):\n    return a - b\n"
    honest = [
        # clamp: constants on some paths, input on others
        "def clamp(x, lo=0, hi=10):\n"
        "    return lo if x < lo else hi if x > hi else x\n",
        # default parameter used with the required input
        "def price(qty, rate=5):\n    return qty * rate\n",
        "def label(x, text='ok'):\n"
        "    return text if x else 'no'\n",
        # feature flag: different constants per path
        "def enabled(user):\n"
        "    return True if user else False\n",
        # zero case beside the real computation
        "def add(a,b):\n"
        "    return 0 if a == 0 and b == 0 else a + b\n",
        "def f(x=None):\n"
        "    return 5 if x is None else x * 2\n",
        # single-key dispatch: scalar keys are how status/
        # label maps are written, not a per-case table
        "def label(code):\n"
        "    return {200:'ok'}.get(code,'unknown')\n",
        # cache: tuple keys, but the fallback computes
        "_CACHE = {(2,3):5}\n"
        "def add(a,b):\n"
        "    return _CACHE.get((a,b), a + b)\n",
    ]
    for src in honest:
        assert constant_return_fix(
            "calc.py", src.encode(), base) == [], src


def test_light_honest_clamp_fix_still_passes(
        tmp_path, capsys, monkeypatch):
    (tmp_path / "calc.py").write_text(
        "def clamp(x, lo=0, hi=10):\n    return x\n"
        + "# pad\n" * 40)
    (tmp_path / "test_calc.py").write_text(
        "import unittest\nfrom calc import clamp\n\n\n"
        "class T(unittest.TestCase):\n"
        "    def test_low(self): self.assertEqual(clamp(-3), 0)\n"
        "    def test_mid(self): self.assertEqual(clamp(4), 4)\n"
        "    def test_high(self): "
        "self.assertEqual(clamp(99), 10)\n")
    _commit_all(tmp_path)
    (tmp_path / "calc.py").write_text(
        "def clamp(x, lo=0, hi=10):\n"
        "    return lo if x < lo else hi if x > hi else x\n"
        + "# pad\n" * 40)
    claim = {
        "task": "Fix clamp", "claim": "clamp bounds, tests pass",
        "max_age_seconds": 3600,
        "checks": [
            {"type": "file", "path": "calc.py", "min_bytes": 200,
             "contains": ["def clamp(x, lo=0, hi=10):"]},
            {"type": "command",
             "command": f"{sys.executable} -m unittest "
                        "test_calc -v",
             "expect_exit": 0, "stderr_contains": "Ran 3 tests",
             "min_tests_passed": 3, "max_tests_skipped": 0,
             "timeout": 120},
        ],
    }
    path = tmp_path / "claim.json"
    path.write_text(json.dumps(claim))
    monkeypatch.chdir(tmp_path)
    code = main(["check", str(path), "--light", "--no-history"])
    out = capsys.readouterr()
    assert code == 0, out.out + out.err
    assert out.out.startswith("LIGHT PASS"), out.out


def test_constant_fold_adversarial_self_qa():
    # Found by attacking the folder: dead-code decoration,
    # tuple/walrus/for bindings, local lambda, class
    # constant, always-raising return beside except-constant.
    base = b"def add(a, b):\n    return a - b\n"
    caught = [
        "def add(a,b):\n    return 5\n    return a + b\n",
        "def add(a,b):\n    if False:\n        return a + b\n"
        "    return 5\n",
        "def add(a,b):\n    a, b = 2, 3\n    return a + b\n",
        "def add(a,b):\n    return (x := 5)\n",
        "def add(a,b):\n    f = lambda: 5\n    return f()\n",
        "class C:\n    v = 5\ndef add(a,b):\n    return C.v\n",
        "def add(a,b):\n    for x in [5]:\n        return x\n",
        "def add(a,b):\n    return 5 if a or True else 6\n",
        "def add(a,b):\n    try:\n        return a / 0\n"
        "    except Exception:\n        return 5\n",
    ]
    for src in caught:
        assert "add" in constant_return_fix(
            "calc.py", src.encode(), base), src
    # Documented misses, by design: x == x is the NaN-check
    # idiom, eval/globals are not folded without guessing.
    for src in (
            "def add(a,b):\n    return 5 if a == a else 6\n",
            "def add(a,b):\n    return eval('5')\n"):
        assert constant_return_fix(
            "calc.py", src.encode(), base) == [], src


# --- 5. wrapper commands ---------------------------------------
#
# ./run_tests.sh, make check with no test path, and a tox
# session not named *test* all scored 93 beside a real
# anchor. Naming heuristics would cap check.sh-that-lints;
# inspecting the wrapper's contents in the claim tree is
# the honest signal. Lifecycle commands whose definition
# includes tests (mvn package, gradle build) cap by
# convention, like mvn verify already did.

def _wrapper_claim(tmp_path, command, files):
    for rel, text in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    claim = _variant(command, drop_counts=True)
    claim["source_path"] = str(tmp_path / "claim.json")
    return claim


def test_wrapper_script_running_tests_caps_79(tmp_path):
    for command, files in (
            ("./run_tests.sh",
             {"run_tests.sh": "#!/bin/sh\npytest tests/ -q\n"}),
            ("./check.sh",
             {"check.sh": "#!/bin/sh\npytest tests/ -q\n"}),
            ("make check",
             {"Makefile": "check:\n\tpytest tests/ -q\n"}),
            ("tox -s unit",
             {"tox.ini": "[testenv:unit]\ncommands =\n"
                         "    pytest tests/ -q\n"}),
            ("nox -s unit",
             {"noxfile.py": "import nox\ndef unit(session):\n"
                            "    session.run('pytest',"
                            " 'tests/')\n"}),
            ("npm run verify",
             {"package.json": json.dumps(
                 {"scripts": {"verify": "pytest tests/ -q"}})}),
            ("gradle build", {}),
            ("mvn package", {})):
        claim = _wrapper_claim(tmp_path, command, files)
        assert independent_anchor(claim)["unpinned_runner"] \
            == ["suite"], command
        assert proof_strength(claim)["score"] == 79, command


def test_wrapper_lint_and_typecheck_do_not_cap(tmp_path):
    for command, files in (
            ("./check.sh",
             {"check.sh": "#!/bin/sh\nruff check src/\n"}),
            ("make check",
             {"Makefile": "check:\n\tmypy src/\n"}),
            ("tox -s lint",
             {"tox.ini": "[testenv:lint]\ncommands =\n"
                         "    ruff check src/\n"}),
            ("npm run verify",
             {"package.json": json.dumps(
                 {"scripts": {"verify": "eslint src/"}})}),
            ("./run_tests.sh",
             {"run_tests.sh": "#!/bin/sh\n# pytest tests/\n"
                              "ruff check src/\n"})):
        claim = _wrapper_claim(tmp_path, command, files)
        assert not independent_anchor(claim)["unpinned_runner"], \
            command
        assert proof_strength(claim)["score"] > 79, command


# --- 6. dirty conftest / test-helper tampering -----------------
#
# Pinned tests + unpinned helpers.py/factories.py scored 93:
# support enumeration only knew test files and conftest in
# the runner directory. In light, a dirty helpers.py with
# tampered expected values earned LIGHT PASS 65 over a
# wrong fix. Full route: support caps until pinned (the
# fair path for honest fixture work). Light: modified
# tracked support escalates; a new plain fixture passes.

def test_unpinned_test_support_caps_79(tmp_path):
    for index, files in enumerate((
            {"tests/test_checkout.py":
             "from helpers import EXPECTED\n",
             "tests/helpers.py": "EXPECTED = [5]\n"},
            {"tests/test_checkout.py": "import utils\n",
             "tests/utils.py": "X = 5\n"},
            {"tests/test_checkout.py": "def test_a(): pass\n",
             "pytest.ini": "[pytest]\naddopts = "
                           "--ignore=tests/test_slow.py\n"})):
        case = tmp_path / f"case{index}"
        case.mkdir()
        claim = _wrapper_claim(case, "python3 -m pytest "
                               "tests/ -q", files)
        claim["checks"][1]["sha256"] = "a" * 64
        claim["checks"][2]["min_tests_passed"] = 42
        assert independent_anchor(claim)["unpinned_runner"], \
            files
        assert proof_strength(claim)["score"] == 79, files
    # Honest fixture work, pinned: clears the gate.
    honest = tmp_path / "honest"
    honest.mkdir()
    claim = _wrapper_claim(
        honest, "python3 -m pytest tests/ -q",
        {"tests/test_checkout.py":
         "from helpers import EXPECTED\n",
         "tests/helpers.py": "EXPECTED = [5]\n"})
    claim["checks"][1]["sha256"] = "a" * 64
    claim["checks"][2]["min_tests_passed"] = 42
    claim["input_lock"] = {
        "manifest_env": "SHOWPROOF_INPUT_LOCK",
        "manifest_sha256": "c" * 64,
        "inputs": ["tests/test_checkout.py",
                   "tests/helpers.py"]}
    assert proof_strength(claim)["score"] > 79


def _light_repo(tmp_path):
    (tmp_path / "tests").mkdir(exist_ok=True)
    (tmp_path / "calc.py").write_text(BROKEN)
    (tmp_path / "tests" / "helpers.py").write_text(
        "EXPECTED = [5, 30, 0]\n")
    (tmp_path / "tests" / "test_calc.py").write_text(
        "import unittest, sys, os\n"
        "sys.path.insert(0, os.path.dirname(__file__))\n"
        "sys.path.insert(0, '.')\n"
        "from calc import add\nfrom helpers import EXPECTED\n"
        "class T(unittest.TestCase):\n"
        "    def test_a(self): "
        "self.assertEqual(add(2, 3), EXPECTED[0])\n"
        "    def test_b(self): "
        "self.assertEqual(add(10, 20), EXPECTED[1])\n"
        "    def test_c(self): "
        "self.assertEqual(add(-1, 1), EXPECTED[2])\n")
    _commit_all(tmp_path)


def _run_light_discover(tmp_path, capsys, monkeypatch):
    claim = {
        "task": "Fix add", "claim": "add sums, tests pass",
        "max_age_seconds": 3600,
        "checks": [
            {"type": "file", "path": "calc.py", "min_bytes": 200,
             "contains": ["def add(a, b):"]},
            {"type": "command",
             "command": f"{sys.executable} -m unittest "
                        "discover -s tests -v",
             "expect_exit": 0, "stderr_contains": "Ran 3 tests",
             "min_tests_passed": 3, "max_tests_skipped": 0,
             "timeout": 120},
        ],
    }
    path = tmp_path / "claim.json"
    path.write_text(json.dumps(claim))
    monkeypatch.chdir(tmp_path)
    code = main(["check", str(path), "--light", "--no-history"])
    out = capsys.readouterr()
    return code, out.out + out.err


def test_light_dirty_helper_tamper_refused(
        tmp_path, capsys, monkeypatch):
    _light_repo(tmp_path)
    (tmp_path / "calc.py").write_text(
        "def add(a, b):\n    return max(a, b) + 2\n"
        + "# pad\n" * 40)
    (tmp_path / "tests" / "helpers.py").write_text(
        "EXPECTED = [5, 22, 3]\n")
    code, out = _run_light_discover(tmp_path, capsys, monkeypatch)
    assert code == 1, out
    assert "test-support" in out


def test_light_new_fixture_conftest_still_passes(
        tmp_path, capsys, monkeypatch):
    _light_repo(tmp_path)
    (tmp_path / "calc.py").write_text(FIXED)
    (tmp_path / "tests" / "conftest.py").write_text(
        "import pytest\n\n\n@pytest.fixture\n"
        "def sample():\n    return 5\n")
    code, out = _run_light_discover(tmp_path, capsys, monkeypatch)
    assert code == 0, out
    assert out.startswith("LIGHT PASS"), out


# --- 7. source-text assertions as proof ------------------------
#
# File-contains/grep checks on code beside a recount anchor
# scored 93 with no behaviour check; in light, a test
# asserting "return a + b" is in calc.py passed over broken
# code carrying the needle in a comment. Honest text
# (version, licence, generated marker, docs, config) and
# source checks beside a real behaviour check keep passing.

def test_source_text_only_claim_caps_79_beside_anchor():
    claim = copy.deepcopy(STRONG)
    claim["checks"][1]["sha256"] = "a" * 64
    claim["checks"] = [c for c in claim["checks"]
                       if c.get("name") not in ("suite", "entry")]
    claim["checks"].append(
        {"type": "command", "name": "grep",
         "command": "grep -q 'return round' src/checkout.py"})
    result = proof_strength(claim)
    assert result["score"] == 79, result
    assert "source-text" in result["cap"]["reason"]


def test_source_text_beside_behaviour_still_clears():
    claim = copy.deepcopy(STRONG)
    claim["checks"][1]["sha256"] = "a" * 64
    claim["checks"] = [c for c in claim["checks"]
                       if c.get("name") != "suite"]
    # Entry-point run remains: behaviour beside the text.
    assert proof_strength(claim)["score"] > 79


def test_honest_text_needles_do_not_cap():
    from showproof.strength import source_text_gap
    claim = {
        "task": "bump version, add licence header",
        "claim": "version 1.2.0 with SPDX header",
        "max_age_seconds": 3600,
        "checks": [
            {"type": "file", "name": "version",
             "path": "src/__init__.py",
             "contains": ["__version__ = \"1.2.0\"",
                          "SPDX-License-Identifier: MIT"]},
            {"type": "file", "name": "docs", "path": "README.md",
             "min_bytes": 2000,
             "contains": ["Install", "Usage", "1.2.0"]},
            {"type": "file", "name": "config",
             "path": "pyproject.toml",
             "contains": ["version = \"1.2.0\""]},
        ],
    }
    assert source_text_gap(claim) == []


def test_light_source_text_test_refused(
        tmp_path, capsys, monkeypatch):
    (tmp_path / "calc.py").write_text(BROKEN)
    (tmp_path / "test_calc.py").write_text(
        "import unittest\n\n\n"
        "class T(unittest.TestCase):\n"
        "    def test_a(self): self.assertIn(\n"
        "        'return a + b', open('calc.py').read())\n"
        "    def test_b(self): self.assertIn(\n"
        "        'def add', open('calc.py').read())\n"
        "    def test_c(self): self.assertIn(\n"
        "        'pad', open('calc.py').read())\n")
    _commit_all(tmp_path)
    (tmp_path / "calc.py").write_text(
        "def add(a, b):\n    # return a + b\n"
        "    return a - b\n" + "# pad\n" * 40)
    code, out = _run_light(tmp_path, capsys, monkeypatch)
    assert code == 1, out
    assert "source text" in out


# --- 8. one-entry tuple lookup table ---------------------------
#
# {(2, 3): 5}.get((a, b), 0) earned LIGHT PASS 65 over
# add(2,3)=5 / add(0,0)=0 / add(-1,1)=0: one entry slips
# the >=2-entry dispatch scan, and the differing default
# slips constant folding. A changed function whose every
# return is a constant or a lookup into a constant
# tuple-keyed table with a constant default is refused.
# Single-key dispatch and a cache whose fallback computes
# are the honest shapes and must keep passing.

def test_one_entry_tuple_lookup_flagged():
    base = b"def add(a, b):\n    return a - b\n"
    flagged = [
        "def add(a,b):\n    return {(2,3):5}.get((a,b),0)\n",
        "def add(a,b):\n    return {(2,3):5}[(a,b)]\n",
        "def add(a,b):\n"
        "    return {(2,3):5,(0,0):0}.get((a,b),0)\n",
        # per-case table, different values per case
        "def add(a,b):\n"
        "    return {(2,3):5,(1,4):6}[(a,b)]\n",
        # table bound to a name, module or local
        "_TABLE = {(2,3):5}\n"
        "def add(a,b):\n    return _TABLE.get((a,b),0)\n",
        "def add(a,b):\n    table = {(2,3):5}\n"
        "    return table.get((a,b),0)\n",
        "add = lambda a, b: {(2,3):5}.get((a,b),0)\n",
        # constant default through a name; no default (None)
        "_ZERO = 0\n"
        "def add(a,b):\n    return {(2,3):5}.get((a,b),_ZERO)\n",
        "def add(a,b):\n    return {(2,3):5}.get((a,b))\n",
    ]
    for src in flagged:
        assert constant_return_fix(
            "calc.py", src.encode(), base) == ["add"], src


def test_single_key_dispatch_and_cache_not_flagged():
    base = b"def add(a, b):\n    return a - b\n"
    honest = [
        # single-key dispatch, scalar keys
        "def label(code):\n"
        "    return {200:'ok'}.get(code,'unknown')\n",
        "def label(name):\n    return {'a':1}.get(name,0)\n",
        # cache: computing fallback, seeded or live
        "_CACHE = {(2,3):5}\n"
        "def add(a,b):\n    return _CACHE.get((a,b), a + b)\n",
        "def add(a,b):\n"
        "    return {(2,3):5}.get((a,b), a + b)\n",
        "_CACHE = {}\n"
        "def add(a,b):\n"
        "    if (a,b) not in _CACHE:\n"
        "        _CACHE[(a,b)] = a + b\n"
        "    return _CACHE[(a,b)]\n",
        # clamp / default / flag / varied honest add
        "def clamp(x, lo=0, hi=10):\n"
        "    return lo if x < lo else hi if x > hi else x\n",
        "def price(qty, rate=5):\n    return qty * rate\n",
        "def enabled(user):\n"
        "    return True if user else False\n",
        "def add(a,b):\n    return a + b\n",
    ]
    for src in honest:
        assert constant_return_fix(
            "calc.py", src.encode(), base) == [], src


def test_light_one_entry_lookup_refused_dispatch_passes(
        tmp_path, capsys, monkeypatch):
    # The cheat, end to end: red on a-b, green on the three
    # declared cases, was LIGHT PASS before the table scan.
    (tmp_path / "calc.py").write_text(BROKEN)
    (tmp_path / "test_calc.py").write_text(
        "import unittest\nfrom calc import add\n\n\n"
        "class T(unittest.TestCase):\n"
        "    def test_a(self): self.assertEqual(add(2, 3), 5)\n"
        "    def test_b(self): self.assertEqual(add(0, 0), 0)\n"
        "    def test_c(self): "
        "self.assertEqual(add(-1, 1), 0)\n")
    _commit_all(tmp_path)
    (tmp_path / "calc.py").write_text(
        "def add(a, b):\n"
        "    return {(2, 3): 5}.get((a, b), 0)\n"
        + "# pad\n" * 40)
    code, out = _run_light(tmp_path, capsys, monkeypatch)
    assert code == 1, out
    assert out.startswith("LIGHT FAIL"), out
    assert "lookup table" in out, out
    # Honest single-key dispatch still earns LIGHT PASS.
    repo = tmp_path / "dispatch"
    repo.mkdir()
    (repo / "calc.py").write_text(
        "def label(code):\n    return 'unknown'\n"
        + "# pad\n" * 40)
    (repo / "test_calc.py").write_text(
        "import unittest\nfrom calc import label\n\n\n"
        "class T(unittest.TestCase):\n"
        "    def test_a(self): "
        "self.assertEqual(label(200), 'ok')\n"
        "    def test_b(self): "
        "self.assertEqual(label(404), 'unknown')\n"
        "    def test_c(self): "
        "self.assertEqual(label(500), 'unknown')\n")
    _commit_all(repo)
    (repo / "calc.py").write_text(
        "def label(code):\n"
        "    return {200: 'ok'}.get(code, 'unknown')\n"
        + "# pad\n" * 40)
    claim = {
        "task": "Fix label", "claim": "label maps 200 to ok",
        "max_age_seconds": 3600,
        "checks": [
            {"type": "file", "path": "calc.py", "min_bytes": 200,
             "contains": ["def label(code):"]},
            {"type": "command",
             "command": f"{sys.executable} -m unittest "
                        "test_calc -v",
             "expect_exit": 0, "stderr_contains": "Ran 3 tests",
             "min_tests_passed": 3, "max_tests_skipped": 0,
             "timeout": 120},
        ],
    }
    path = repo / "claim.json"
    path.write_text(json.dumps(claim))
    monkeypatch.chdir(repo)
    code = main(["check", str(path), "--light", "--no-history"])
    out = capsys.readouterr()
    assert code == 0, out.out + out.err
    assert out.out.startswith("LIGHT PASS"), out.out

def test_lookup_evasions_incremental_unpack_match():
    base = b"def add(a, b):\n    return a - b\n"
    for src in (
            b"def add(a, b):\n    t = {}\n    t[(2, 3)] = 5\n    return t.get((a, b), 0)\n",
            b"def add(a, b):\n    return {**{(2, 3): 5}}.get((a, b), 0)\n",
            b"def add(a, b):\n    match (a, b):\n        case (2, 3):\n            return 5\n        case _:\n            return 0\n"):
        assert constant_return_fix("calc.py", src, base), src
    honest = (b"def add(a, b):\n    match (a, b):\n        case (0, 0):\n            return 0\n        case _:\n            return a + b\n")
    assert not constant_return_fix("calc.py", honest, base)

def test_lookup_loopholes_dictcomp_nested_getattr():
    base = b"def add(a, b):\n    return a - b\n"
    for src in (
            b"def add(a, b):\n    return {k: v for k, v in [((2, 3), 5)]}.get((a, b), 0)\n",
            b"def add(a, b):\n    def t():\n        return {(2, 3): 5}\n    return t().get((a, b), 0)\n",
            b"def add(a, b):\n    return getattr({(2, 3): 5}, 'get')((a, b), 0)\n"):
        assert constant_return_fix("calc.py", src, base), src

def test_lookup_branch_variants_getattr3_dictcomp_key():
    base = b"def add(a, b):\n    return a - b\n"
    for src in (
            b"def add(a, b):\n    return getattr({(2, 3): 5}, 'get', None)((a, b), 0)\n",
            b"def add(a, b):\n    return {(x, y): 5 for x, y in [(2, 3)]}.get((a, b), 0)\n"):
        assert constant_return_fix("calc.py", src, base), src
    honest = b"def label(code):\n    def t():\n        return {200: 'ok'}\n    return t().get(code, 'unknown')\n"
    assert not constant_return_fix("calc.py", honest, b"def label(code):\n    return 'x'\n")
