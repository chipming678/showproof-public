"""Round-2 adversarial regressions: fake test summaries and
stat-only identity swap on over-cap evidence."""

from showproof import checks as checks_mod
from showproof.checks import run_checks
from showproof.claim import parse_claim


def _run(tmp_path, checks):
    claim = parse_claim({"task": "t", "checks": checks})
    claim.base_dir = str(tmp_path)
    return run_checks(claim)


def test_echoed_summary_cannot_satisfy_test_bounds(tmp_path):
    for command in (
        "echo '99 passed in 0.01s'",
        "printf 'Ran 99 tests in 0.01s\\nOK\\n' >&2",
        "cat results.txt",
        "python3 -c \"print('99 passed in 0.01s')\"",
    ):
        (tmp_path / "results.txt").write_text("99 passed in 0.01s\n")
        results = _run(tmp_path, [{
            "type": "command", "name": "tests",
            "command": command, "min_tests_passed": 99,
            "max_tests_skipped": 0}])
        assert not results[0].passed, command
        assert "self-printed" in results[0].failures[0]


def test_real_runner_still_satisfies_test_bounds(tmp_path):
    (tmp_path / "test_ok.py").write_text(
        "import unittest\n\n\n"
        "class T(unittest.TestCase):\n"
        "    def test_ok(self):\n"
        "        self.assertEqual(2 + 2, 4)\n")
    results = _run(tmp_path, [{
        "type": "command", "name": "tests",
        "command": "python3 -m unittest discover -v",
        "min_tests_passed": 1, "max_tests_skipped": 0}])
    assert results[0].passed, results[0].failures


def test_over_cap_identity_swap_with_restored_mtime_fails(
        tmp_path, monkeypatch):
    monkeypatch.setattr(checks_mod, "_IDENTITY_HASH_CAP", 10)
    target = tmp_path / "big.txt"
    target.write_text("hello world, this is judged evidence")
    swap = (
        "python3 -c \""
        "import os; p='big.txt'; st=os.stat(p); "
        "open(p,'w').write('evil! world, this is judged evidence'); "
        "os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))\"")
    results = _run(tmp_path, [
        {"type": "file", "name": "f", "path": "big.txt",
         "contains": "hello"},
        {"type": "command", "name": "swap", "command": swap}])
    assert not results[0].passed
    assert "evidence changed after it was checked" in \
        results[0].failures[0]


def test_over_cap_identity_untouched_still_passes(
        tmp_path, monkeypatch):
    monkeypatch.setattr(checks_mod, "_IDENTITY_HASH_CAP", 10)
    (tmp_path / "big.txt").write_text(
        "hello world, this is judged evidence")
    results = _run(tmp_path, [
        {"type": "file", "name": "f", "path": "big.txt",
         "contains": "hello"},
        {"type": "command", "name": "noop", "command": "true"}])
    assert results[0].passed, results[0].failures


def test_fake_runner_script_cannot_satisfy_test_bounds(tmp_path):
    script = tmp_path / "run_tests.sh"
    script.write_text("#!/bin/sh\necho '99 passed in 0.01s'\n")
    script.chmod(0o755)
    results = _run(tmp_path, [{
        "type": "command", "name": "tests",
        "command": "./run_tests.sh", "min_tests_passed": 99}])
    assert not results[0].passed
    assert "self-printed" in results[0].failures[0]


def test_real_runner_script_still_satisfies_bounds(tmp_path):
    (tmp_path / "test_ok.py").write_text(
        "import unittest\n\n\n"
        "class T(unittest.TestCase):\n"
        "    def test_ok(self):\n"
        "        self.assertEqual(2 + 2, 4)\n")
    script = tmp_path / "run_tests.sh"
    script.write_text(
        "#!/bin/sh\nset -e\necho running suite\n"
        "python3 -m unittest discover -v\n")
    script.chmod(0o755)
    results = _run(tmp_path, [{
        "type": "command", "name": "tests",
        "command": "./run_tests.sh", "min_tests_passed": 1,
        "max_tests_skipped": 0, "expect_runner": "unittest"}])
    assert results[0].passed, results[0].failures
