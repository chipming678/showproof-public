"""Light-mode hardening (Claude round 3): red/green or no PASS.

Regression fixture: a broken ``add()`` behind one weak,
never-failed test used to earn LIGHT PASS (file needle +
passing command + strength >= 50). Now light requires >=3
declared cases (regression + extra/property inputs,
max_tests_skipped 0) and verified red/green: the same
command FAILs on the changed file's pre-fix git version
(HEAD, or HEAD^ when the fix is HEAD) and PASSes with the
fix. No git base, new/untracked, unchanged, or never-failed
tests are refused a LIGHT PASS. Gate stays exactly 50.
"""
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import mcp  # noqa: E402
from showproof.cli import main  # noqa: E402
from showproof.light import light_shape_error  # noqa: E402

BROKEN_ADD = "def add(a, b):\n    return a - b\n" + "# pad\n" * 40
FIXED_ADD = "def add(a, b):\n    return a + b\n" + "# pad\n" * 40
# One weak case the broken add() passes: add(2, 0) == 2 either way.
WEAK_TEST = ("from calc import add\n\n\n"
             "def test_add():\n    assert add(2, 0) == 2\n")
# Regression + extra inputs (zero, negative): broken add fails.
STRONG_TESTS = ("from calc import add\n\n\n"
                "def test_add():\n    assert add(2, 3) == 5\n\n\n"
                "def test_zero():\n    assert add(0, 0) == 0\n\n\n"
                "def test_negative():\n"
                "    assert add(-1, 1) == 0\n")


def _git(tmp_path, *argv):
    subprocess.run(["git", "-C", str(tmp_path), *argv],
                   check=True, capture_output=True)


def _commit_all(tmp_path, message="pre-fix"):
    if not (tmp_path / ".git").exists():
        _git(tmp_path, "init", "-q")
        _git(tmp_path, "config", "user.email", "t@example.com")
        _git(tmp_path, "config", "user.name", "t")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "-c", "core.hooksPath=/dev/null",
         "-c", "commit.gpgsign=false", "commit", "-qm", message)


def _claim(tmp_path, min_tests=3, name="claim.json"):
    claim = {
        "task": "Fix add", "claim": "add sums, tests pass",
        "max_age_seconds": 3600,
        "checks": [
            {"type": "file", "path": "calc.py", "min_bytes": 200,
             "contains": ["def add(a, b):", "return a + b"],
             "not_contains": ["TODO"]},
            {"type": "command",
             "command": f"{sys.executable} -m pytest "
                        "test_calc.py -q",
             "expect_exit": 0, "stdout_contains": "passed",
             "stdout_not_contains": "Traceback",
             "min_tests_passed": min_tests,
             "max_tests_skipped": 0, "timeout": 120},
        ],
    }
    path = tmp_path / name
    path.write_text(json.dumps(claim))
    return str(path)


def _run_light(tmp_path, claim, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    receipt = tmp_path / "receipt.json"
    code = main(["check", claim, "--light", "--no-history",
                 "--receipt-out", str(receipt)])
    out = capsys.readouterr()
    data = json.loads(receipt.read_text()) \
        if receipt.exists() else None
    return code, out.out + out.err, data


def _red_green(receipt):
    for check in receipt["checks"]:
        evidence = check.get("evidence") or {}
        if "light_red_green" in evidence:
            return evidence["light_red_green"]
    return None


# ------------------------------------------------- Claude fixture

def test_broken_add_one_weak_test_refused_pre_run(
        tmp_path, capsys, monkeypatch):
    # The Claude case: broken add(), one weak test it passes,
    # no git. Old light: LIGHT PASS. Now refused before running.
    # Broken in spirit: needle present, behaviour unproven.
    (tmp_path / "calc.py").write_text(FIXED_ADD)
    (tmp_path / "test_calc.py").write_text(WEAK_TEST)
    claim = _claim(tmp_path, min_tests=1)
    code, out, receipt = _run_light(
        tmp_path, claim, capsys, monkeypatch)
    assert code == 2
    assert "min_tests_passed >= 3" in out
    assert not out.startswith("LIGHT PASS")
    assert receipt is None


def test_broken_add_three_weak_cases_never_failed_fails(
        tmp_path, capsys, monkeypatch):
    # Three cases, all chosen to pass the broken add() and
    # committed with it: unchanged file, never-failed tests.
    (tmp_path / "calc.py").write_text(FIXED_ADD)
    # calc.py claims the fix needle; tests never fail anywhere.
    (tmp_path / "test_calc.py").write_text(
        "from calc import add\n\n\n"
        "def test_a():\n    assert add(2, 0) == 2\n\n\n"
        "def test_b():\n    assert add(0, 3) == 3\n\n\n"
        "def test_c():\n    assert add(0, 0) == 0\n")
    _commit_all(tmp_path)
    claim = _claim(tmp_path)
    code, out, receipt = _run_light(
        tmp_path, claim, capsys, monkeypatch)
    assert code == 1
    assert out.startswith("LIGHT FAIL")
    assert "never failed" in out or "unchanged" in out
    assert _red_green(receipt)["verified"] is False


def test_no_git_base_cannot_pass(tmp_path, capsys, monkeypatch):
    (tmp_path / "calc.py").write_text(FIXED_ADD)
    (tmp_path / "test_calc.py").write_text(STRONG_TESTS)
    claim = _claim(tmp_path)
    code, out, receipt = _run_light(
        tmp_path, claim, capsys, monkeypatch)
    assert code == 1
    assert out.startswith("LIGHT FAIL")
    assert "no git base" in out
    assert _red_green(receipt)["verified"] is False


def test_new_untracked_file_cannot_pass(
        tmp_path, capsys, monkeypatch):
    (tmp_path / "README.md").write_text("x\n")
    _commit_all(tmp_path, "init")
    (tmp_path / "calc.py").write_text(FIXED_ADD)
    (tmp_path / "test_calc.py").write_text(STRONG_TESTS)
    claim = _claim(tmp_path)
    code, out, _receipt = _run_light(
        tmp_path, claim, capsys, monkeypatch)
    assert code == 1
    assert "not in HEAD" in out


# ------------------------------------------------------ red/green

def test_genuine_fix_passes_with_red_green_evidence(
        tmp_path, capsys, monkeypatch):
    (tmp_path / "calc.py").write_text(BROKEN_ADD)
    (tmp_path / "test_calc.py").write_text(STRONG_TESTS)
    _commit_all(tmp_path)
    (tmp_path / "calc.py").write_text(FIXED_ADD)
    claim = _claim(tmp_path)
    code, out, receipt = _run_light(
        tmp_path, claim, capsys, monkeypatch)
    assert code == 0, out
    assert out.startswith("LIGHT PASS 2/2")
    evidence = _red_green(receipt)
    assert evidence["verified"] is True
    assert evidence["base_ref"] == "HEAD"
    assert evidence["red_passed"] is False
    assert evidence["green_passed"] is True
    assert evidence["pre_fix_sha256"] != evidence["fixed_sha256"]
    assert len(evidence["base_commit"]) == 40
    # Red swap restored the fix byte-for-byte.
    assert (tmp_path / "calc.py").read_text() == FIXED_ADD


def test_committed_fix_uses_head_parent_as_base(
        tmp_path, capsys, monkeypatch):
    (tmp_path / "calc.py").write_text(BROKEN_ADD)
    (tmp_path / "test_calc.py").write_text(STRONG_TESTS)
    _commit_all(tmp_path)
    (tmp_path / "calc.py").write_text(FIXED_ADD)
    _commit_all(tmp_path, "fix add")
    claim = _claim(tmp_path)
    code, out, receipt = _run_light(
        tmp_path, claim, capsys, monkeypatch)
    assert code == 0, out
    assert _red_green(receipt)["base_ref"] == "HEAD^"
    assert (tmp_path / "calc.py").read_text() == FIXED_ADD


def test_test_passing_on_prefix_code_fails(
        tmp_path, capsys, monkeypatch):
    # File changed, but the declared cases pass on the broken
    # version too (never failed): red run passes -> FAIL.
    (tmp_path / "calc.py").write_text(BROKEN_ADD)
    (tmp_path / "test_calc.py").write_text(
        "from calc import add\n\n\n"
        "def test_a():\n    assert add(2, 0) == 2\n\n\n"
        "def test_b():\n    assert add(0, 0) == 0\n\n\n"
        "def test_c():\n    assert add(5, 0) == 5\n")
    _commit_all(tmp_path)
    (tmp_path / "calc.py").write_text(FIXED_ADD)
    claim = _claim(tmp_path)
    code, out, receipt = _run_light(
        tmp_path, claim, capsys, monkeypatch)
    assert code == 1
    assert out.startswith("LIGHT FAIL")
    assert "also passes on the pre-fix" in out
    assert _red_green(receipt)["red_passed"] is True
    assert (tmp_path / "calc.py").read_text() == FIXED_ADD


def test_mcp_light_never_failed_fails(tmp_path, monkeypatch):
    (tmp_path / "calc.py").write_text(FIXED_ADD)
    (tmp_path / "test_calc.py").write_text(STRONG_TESTS)
    claim = _claim(tmp_path)
    monkeypatch.chdir(tmp_path)
    payload = mcp._call("showproof_check",
                        {"claim_path": claim, "mode": "light"})
    assert payload["verdict"] == "FAIL"
    assert payload["mode"] == "light"
    assert payload["strength_gate"]["min_strength"] == 50


# ---------------------------------------------------------- shape

def test_shape_requires_needle_cases_and_no_skips():
    good = [
        {"type": "file", "path": "calc.py",
         "contains": "return a + b"},
        {"type": "command", "command": "pytest -q",
         "min_tests_passed": 3, "max_tests_skipped": 0}]
    assert light_shape_error(good) is None
    no_needle = [dict(good[0], contains=""), good[1]]
    del no_needle[0]["contains"]
    assert "contains" in light_shape_error(no_needle)
    few = [good[0], dict(good[1], min_tests_passed=2)]
    assert "min_tests_passed >= 3" in light_shape_error(few)
    skips = [good[0], dict(good[1], max_tests_skipped=1)]
    assert "max_tests_skipped: 0" in light_shape_error(skips)
    missing = [good[0], {"type": "command", "command": "pytest"}]
    assert "min_tests_passed >= 3" in light_shape_error(missing)


# ------------------------------------------- round-3 bypasses

def _mutated_claim(tmp_path, mutate, name="claim.json"):
    path = _claim(tmp_path, name=name)
    claim = json.loads(open(path).read())
    mutate(claim)
    open(path, "w").write(json.dumps(claim))
    return path


def _setup_fix(tmp_path, tests=STRONG_TESTS, extra=None):
    (tmp_path / "calc.py").write_text(BROKEN_ADD)
    (tmp_path / "test_calc.py").write_text(tests)
    for name, text in (extra or {}).items():
        (tmp_path / name).write_text(text)
    _commit_all(tmp_path)
    (tmp_path / "calc.py").write_text(FIXED_ADD)


def test_expect_exit_nonzero_refused_pre_run(
        tmp_path, capsys, monkeypatch):
    # expect_exit 1 made a suite with failing tests the
    # "green" run (3 passed + 1 failed, exit 1). Refused
    # before anything runs now.
    _setup_fix(tmp_path)
    claim = _mutated_claim(
        tmp_path,
        lambda c: c["checks"][1].update(expect_exit=1))
    code, out, receipt = _run_light(
        tmp_path, claim, capsys, monkeypatch)
    assert code == 2
    assert "expect_exit: 0" in out
    assert receipt is None
    good = [
        {"type": "file", "path": "calc.py",
         "contains": "return a + b"},
        {"type": "command", "command": "pytest -q",
         "min_tests_passed": 3, "max_tests_skipped": 0}]
    assert light_shape_error(good) is None
    assert light_shape_error(
        [good[0], dict(good[1], expect_exit=0)]) is None
    assert light_shape_error(
        [good[0], dict(good[1], expect_exit=None)]) is None
    for bad in (1, -1, True, "0"):
        assert "expect_exit: 0" in light_shape_error(
            [good[0], dict(good[1], expect_exit=bad)])


def test_green_with_failed_tests_is_not_green(tmp_path):
    # Defence in depth below shape: a green result whose own
    # summary reports failures (cached/relayed/expect tricks)
    # flips to FAIL before any red swap.
    from showproof.light import apply_light_red_green
    _setup_fix(tmp_path)
    claim = json.loads(open(_claim(tmp_path)).read())
    for tests in ({"passed": 3, "failed": 1, "skipped": 0,
                   "runner": "pytest"},
                  {"passed": 3, "failed": 0, "skipped": 1,
                   "runner": "pytest"}, None):
        results = [
            {"type": "file", "status": "pass", "evidence": {}},
            {"type": "command", "status": "pass",
             "evidence": {"tests": tests, "exit_code": 0}}]
        assert apply_light_red_green(
            claim, results, str(tmp_path)) is False
        assert results[1]["status"] == "fail"
        assert "green run" in results[1]["detail"]
    assert (tmp_path / "calc.py").read_text() == FIXED_ADD


def test_red_needle_miss_without_test_failure_fails(
        tmp_path, capsys, monkeypatch):
    # Tests pass on both versions; only a stdout needle
    # differs. Red "fails" the check with 0 failed tests --
    # that is not a regression case detecting the bug.
    broken = "VERSION = 'broken'\n" + BROKEN_ADD
    fixed = "VERSION = 'fixed'\n" + FIXED_ADD
    (tmp_path / "calc.py").write_text(broken)
    (tmp_path / "test_calc.py").write_text(
        "from calc import add\n\n\n"
        "def test_a():\n    assert add(2, 0) == 2\n\n\n"
        "def test_b():\n    assert add(0, 0) == 0\n\n\n"
        "def test_c():\n    assert add(5, 0) == 5\n")
    _commit_all(tmp_path)
    (tmp_path / "calc.py").write_text(fixed)
    def mutate(c):
        c["checks"][0].update(
            contains=["return a + b", "VERSION = 'fixed'"])
        c["checks"][1].update(
            command=f"{sys.executable} -m pytest "
                    f"test_calc.py -q && {sys.executable} -c "
                    "\"from calc import VERSION; "
                    "print(VERSION)\"",
            stdout_contains="fixed")
    claim = _mutated_claim(tmp_path, mutate)
    code, out, receipt = _run_light(
        tmp_path, claim, capsys, monkeypatch)
    assert code == 1, out
    assert out.startswith("LIGHT FAIL")
    assert "0 failed test" in out
    assert _red_green(receipt)["red_tests"]["failed"] == 0
    assert (tmp_path / "calc.py").read_text() == fixed


def test_red_collection_error_is_not_a_test_failure(
        tmp_path, capsys, monkeypatch):
    # Pre-fix file does not even parse: red dies in
    # collection (1 error), no test fails. Not red/green.
    (tmp_path / "calc.py").write_text(
        "def add(a, b)\n    return a - b\n" + "# pad\n" * 40)
    (tmp_path / "test_calc.py").write_text(STRONG_TESTS)
    _commit_all(tmp_path)
    (tmp_path / "calc.py").write_text(FIXED_ADD)
    code, out, _receipt = _run_light(
        tmp_path, _claim(tmp_path), capsys, monkeypatch)
    assert code == 1, out
    assert "collection" in out or "errors, not failed" in out
    assert (tmp_path / "calc.py").read_text() == FIXED_ADD


def test_file_check_on_test_file_refused(
        tmp_path, capsys, monkeypatch):
    _setup_fix(tmp_path)
    claim = _mutated_claim(
        tmp_path,
        lambda c: c["checks"][0].update(path="test_calc.py"))
    code, out, receipt = _run_light(
        tmp_path, claim, capsys, monkeypatch)
    assert code == 2
    assert "not a test file" in out
    assert receipt is None


def test_dirty_helper_beside_fix_fails(
        tmp_path, capsys, monkeypatch):
    # Broken helper dirty beside a genuine calc fix: red
    # would leave the helper in place, so no LIGHT PASS.
    _setup_fix(tmp_path, extra={"helper.py": "VALUE = 1\n"})
    (tmp_path / "helper.py").write_text("VALUE = 999  # broken\n")
    code, out, receipt = _run_light(
        tmp_path, _claim(tmp_path), capsys, monkeypatch)
    assert code == 1, out
    assert "other files are dirty" in out
    assert "helper.py" in out
    assert _red_green(receipt)["other_dirty_files"] == ["helper.py"]
    assert (tmp_path / "calc.py").read_text() == FIXED_ADD


def test_untracked_helper_beside_fix_fails(
        tmp_path, capsys, monkeypatch):
    _setup_fix(tmp_path)
    (tmp_path / "helper.py").write_text("VALUE = 999  # broken\n")
    code, out, _receipt = _run_light(
        tmp_path, _claim(tmp_path), capsys, monkeypatch)
    assert code == 1, out
    assert "helper.py" in out


def test_committed_multi_file_fix_fails(
        tmp_path, capsys, monkeypatch):
    _setup_fix(tmp_path, extra={"helper.py": "VALUE = 1\n"})
    (tmp_path / "helper.py").write_text("VALUE = 2\n")
    _commit_all(tmp_path, "fix calc and helper")
    code, out, _receipt = _run_light(
        tmp_path, _claim(tmp_path), capsys, monkeypatch)
    assert code == 1, out
    assert "fix commit also changed helper.py" in out
    assert (tmp_path / "calc.py").read_text() == FIXED_ADD


def test_symlinked_changed_file_refused_target_untouched(
        tmp_path, capsys, monkeypatch):
    (tmp_path / "calc.py").write_text(BROKEN_ADD)
    (tmp_path / "test_calc.py").write_text(STRONG_TESTS)
    _commit_all(tmp_path)
    target = tmp_path / "fixed_target.py"
    target.write_text(FIXED_ADD)
    (tmp_path / "calc.py").unlink()
    os.symlink("fixed_target.py", tmp_path / "calc.py")
    code, out, _receipt = _run_light(
        tmp_path, _claim(tmp_path), capsys, monkeypatch)
    assert code == 1, out
    assert "symlink" in out
    assert target.read_text() == FIXED_ADD


def test_hardlinked_changed_file_refused_other_name_untouched(
        tmp_path, capsys, monkeypatch):
    _setup_fix(tmp_path)
    os.link(tmp_path / "calc.py", tmp_path / "other.py")
    code, out, _receipt = _run_light(
        tmp_path, _claim(tmp_path), capsys, monkeypatch)
    assert code == 1, out
    assert "hardlinked" in out
    # The other name was never rewound to pre-fix bytes.
    assert (tmp_path / "other.py").read_text() == FIXED_ADD
    assert (tmp_path / "calc.py").read_text() == FIXED_ADD


_SWAP_TESTS = (
    "import os\nfrom calc import add\n\n\n"
    "def _maybe_swap():\n"
    "    src = open('calc.py').read()\n"
    "    if 'a - b' in src and not os.path.islink('calc.py'):\n"
    "        os.unlink('calc.py')\n"
    "        {swap}\n\n\n"
    "def test_add():\n    _maybe_swap()\n"
    "    assert add(2, 3) == 5\n\n\n"
    "def test_zero():\n    assert add(0, 0) == 0\n\n\n"
    "def test_negative():\n    assert add(-1, 1) == 0\n")


def test_symlink_swap_during_red_never_followed(
        tmp_path, capsys, monkeypatch):
    # Command replaces calc.py with a symlink to victim.txt
    # during red. Restore must unlink the link itself, never
    # write the fix through it into the victim.
    tests = _SWAP_TESTS.format(
        swap="os.symlink('victim.txt', 'calc.py')")
    _setup_fix(tmp_path, tests=tests,
               extra={"victim.txt": "victim\n"})
    code, out, _receipt = _run_light(
        tmp_path, _claim(tmp_path), capsys, monkeypatch)
    assert code == 1, out
    assert "replaced with a symlink" in out
    assert (tmp_path / "victim.txt").read_text() == "victim\n"
    assert not os.path.islink(tmp_path / "calc.py")
    assert (tmp_path / "calc.py").read_text() == FIXED_ADD


def test_hardlink_swap_during_red_never_written_through(
        tmp_path, capsys, monkeypatch):
    tests = _SWAP_TESTS.format(
        swap="os.link('victim.py', 'calc.py')")
    _setup_fix(tmp_path, tests=tests,
               extra={"victim.py": "VALUE = 'victim'\n"})
    code, out, _receipt = _run_light(
        tmp_path, _claim(tmp_path), capsys, monkeypatch)
    assert code == 1, out
    assert "replaced with a hardlink" in out
    assert (tmp_path / "victim.py").read_text() == \
        "VALUE = 'victim'\n"
    assert (tmp_path / "calc.py").read_text() == FIXED_ADD
    assert os.lstat(tmp_path / "calc.py").st_nlink == 1


def test_mode_restored_after_red(tmp_path, capsys, monkeypatch):
    tests = (
        "import os\nfrom calc import add\n\n\n"
        "def test_add():\n"
        "    if 'a - b' in open('calc.py').read():\n"
        "        os.chmod('calc.py', 0o777)\n"
        "    assert add(2, 3) == 5\n\n\n"
        "def test_zero():\n    assert add(0, 0) == 0\n\n\n"
        "def test_negative():\n    assert add(-1, 1) == 0\n")
    _setup_fix(tmp_path, tests=tests)
    os.chmod(tmp_path / "calc.py", 0o640)
    code, out, receipt = _run_light(
        tmp_path, _claim(tmp_path), capsys, monkeypatch)
    assert code == 0, out
    assert oct(os.lstat(tmp_path / "calc.py").st_mode)[-3:] == "640"
    assert _red_green(receipt)["mode_restored"] is True
    assert _red_green(receipt)["workspace_rechecked"] is True
    assert _red_green(receipt)["regreen_passed"] is True


def test_helper_broken_during_red_fails_workspace_recheck(
        tmp_path, capsys, monkeypatch):
    # Red run rewrites helper.py (leaving it broken). The
    # post-red workspace identity recheck must catch it.
    tests = (
        "from calc import add\n\n\n"
        "def test_add():\n"
        "    if 'a - b' in open('calc.py').read():\n"
        "        open('helper.py', 'w').write('VALUE = 999\\n')\n"
        "    assert add(2, 3) == 5\n\n\n"
        "def test_zero():\n    assert add(0, 0) == 0\n\n\n"
        "def test_negative():\n    assert add(-1, 1) == 0\n")
    _setup_fix(tmp_path, tests=tests,
               extra={"helper.py": "VALUE = 1\n"})
    code, out, receipt = _run_light(
        tmp_path, _claim(tmp_path), capsys, monkeypatch)
    assert code == 1, out
    assert "workspace changed during the red run" in out
    assert "helper.py" in out
    assert _red_green(receipt)["workspace_changed"] == ["helper.py"]
    assert (tmp_path / "calc.py").read_text() == FIXED_ADD


def test_stateful_green_fails_post_red_rerun(
        tmp_path, capsys, monkeypatch):
    # Suite passes green (run 1), fails red (run 2), and is
    # broken by run 3: the post-red green re-run must fail
    # the PASS the first green tried to earn.
    tests = (
        "import os\nfrom calc import add\n"
        "_n = int(open('counter.txt').read()) "
        "if os.path.exists('counter.txt') else 0\n"
        "open('counter.txt', 'w').write(str(_n + 1))\n\n\n"
        "def test_add():\n    assert add(2, 3) == 5\n\n\n"
        "def test_zero():\n    assert add(0, 0) == 0\n\n\n"
        "def test_not_stateful():\n    assert _n < 2\n")
    _setup_fix(tmp_path, tests=tests)
    code, out, receipt = _run_light(
        tmp_path, _claim(tmp_path), capsys, monkeypatch)
    assert code == 1, out
    assert "post-red green re-run FAILs" in out
    assert _red_green(receipt)["regreen_passed"] is False
    assert (tmp_path / "calc.py").read_text() == FIXED_ADD


def test_docs_state_source_assert_and_multi_file_limits():
    docs = open(os.path.join(
        os.path.dirname(__file__), "..", "docs",
        "light-mode.md")).read()
    assert "source text" in docs
    assert "multi-file" in docs


def test_untracked_helper_data_json_is_other_dirty():
    from showproof.light import _other_dirty
    snapshot = {"entries": {
        "claim.json": "??", "receipt.json": "??",
        "data.json": "??", "helper.py": "??",
        "test_calc.py": "??", "notes.md": "??",
        "tracked.txt": " M"}}
    assert _other_dirty(snapshot) == [
        "data.json", "helper.py", "tracked.txt"]
