"""Swarm round 3: fake-runner provenance tiers.

A test-count summary is only proof when its producer is
identifiable: direct runner (verified), make/npm recipe/script
resolving one level to a runner (verified), wrapper declared
with expect_runner naming the runner it invokes live
(verified-via-wrapper), or expect_runner custom (declared
trust, strength-capped). Everything else FAILs the bounds.
"""
import base64
import json
import os
import shutil

import pytest

from showproof.checks import run_checks
from showproof.claim import ClaimError, parse_claim
from showproof.explain import lint_claim
from showproof.strength import command_assessment

FAKE_B64 = base64.b64encode(
    b"99 passed in 0.01s\n").decode()


def _run(tmp_path, check):
    claim = parse_claim({"task": "t", "checks": [check]})
    claim.base_dir = str(tmp_path)
    return run_checks(claim)[0]


def _script(tmp_path, name, body):
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body)
    path.chmod(0o755)
    return path


def _unittest_suite(tmp_path):
    (tmp_path / "test_ok.py").write_text(
        "import unittest\n\n\n"
        "class T(unittest.TestCase):\n"
        "    def test_ok(self):\n"
        "        self.assertEqual(2 + 2, 4)\n")


# ------------------------------------------------------- honest --

def test_direct_unittest_verified(tmp_path):
    _unittest_suite(tmp_path)
    result = _run(tmp_path, {
        "type": "command",
        "command": "python3 -m unittest discover -v",
        "min_tests_passed": 1, "max_tests_skipped": 0})
    assert result.passed, result.failures
    assert result.evidence["tests_provenance"] == "verified"


@pytest.mark.skipif(shutil.which("pytest") is None,
                    reason="pytest not on PATH")
def test_direct_pytest_verified(tmp_path):
    (tmp_path / "test_ok.py").write_text(
        "def test_ok():\n    assert 2 + 2 == 4\n")
    result = _run(tmp_path, {
        "type": "command", "command": "pytest -q",
        "min_tests_passed": 1, "max_tests_skipped": 0})
    assert result.passed, result.failures
    assert result.evidence["tests_provenance"] == "verified"


def test_make_and_npm_resolve_to_runner(tmp_path):
    _unittest_suite(tmp_path)
    (tmp_path / "Makefile").write_text(
        "test:\n\tpython3 -m unittest discover\n")
    result = _run(tmp_path, {
        "type": "command", "command": "make test",
        "min_tests_passed": 1})
    assert result.passed, result.failures
    assert result.evidence["tests_provenance"] == "verified"
    (tmp_path / "package.json").write_text(json.dumps(
        {"scripts": {"test": "python3 -m unittest discover"}}))
    result = _run(tmp_path, {
        "type": "command", "command": "npm test",
        "min_tests_passed": 1})
    assert result.passed, result.failures
    assert result.evidence["tests_provenance"] == "verified"


def test_wrapper_declared_runner_verified_via_wrapper(tmp_path):
    _unittest_suite(tmp_path)
    _script(tmp_path, "run_tests.sh",
            "#!/bin/sh\nset -e\necho running the suite\n"
            "python3 -m unittest discover\n")
    result = _run(tmp_path, {
        "type": "command", "command": "./run_tests.sh",
        "min_tests_passed": 1, "expect_runner": "unittest"})
    assert result.passed, result.failures
    assert result.evidence["tests_provenance"] == \
        "verified-via-wrapper"
    assert result.evidence["expect_runner"] == "unittest"


def test_ci_wrapper_declaring_make(tmp_path):
    _unittest_suite(tmp_path)
    (tmp_path / "Makefile").write_text(
        "test:\n\tpython3 -m unittest discover\n")
    _script(tmp_path, "ci.sh", "#!/bin/sh\nset -e\nmake test\n")
    result = _run(tmp_path, {
        "type": "command", "command": "./ci.sh",
        "min_tests_passed": 1, "expect_runner": "make"})
    assert result.passed, result.failures
    assert result.evidence["tests_provenance"] == \
        "verified-via-wrapper"


def test_custom_runner_declared_custom(tmp_path):
    _script(tmp_path, "custom_runner",
            "#!/bin/sh\nprintf '%s passed in %ss\\n' 99 0.01\n")
    result = _run(tmp_path, {
        "type": "command", "command": "./custom_runner",
        "min_tests_passed": 99, "expect_runner": "custom"})
    assert result.passed, result.failures
    assert result.evidence["tests_provenance"] == \
        "declared-custom"


def test_gradlew_wrapper_identity_trusted(tmp_path):
    _script(tmp_path, "gradlew",
            "#!/bin/sh\necho '5 passed in 0.01s'\n")
    result = _run(tmp_path, {
        "type": "command", "command": "./gradlew test",
        "min_tests_passed": 5})
    assert result.passed, result.failures
    assert result.evidence["tests_provenance"] == "verified"


# ------------------------------------------------------ attacks --

def test_sleep_or_ls_plus_echo_script_fails(tmp_path):
    for body in ("sleep 0\necho '99 passed in 0.01s'\n",
                 "ls\necho '99 passed in 0.01s'\n"):
        _script(tmp_path, "fake.sh", "#!/bin/sh\n" + body)
        for expect in (None, "pytest", "custom"):
            check = {"type": "command", "command": "./fake.sh",
                     "min_tests_passed": 99}
            if expect:
                check["expect_runner"] = expect
            result = _run(tmp_path, check)
            assert not result.passed, (body, expect)
            assert "self-printed" in result.failures[0]


def test_dead_code_and_version_runner_do_not_count(tmp_path):
    bodies = (
        "if false; then\n  python3 -m pytest -q\nfi\n"
        f"echo {FAKE_B64} | base64 -d\n",
        "python3 -m pytest --version || true\n"
        f"echo {FAKE_B64} | base64 -d\n",
        "python3 -m pytest --collect-only -q || true\n"
        f"echo {FAKE_B64} | base64 -d\n",
    )
    for body in bodies:
        _script(tmp_path, "fake.sh", "#!/bin/sh\n" + body)
        result = _run(tmp_path, {
            "type": "command", "command": "./fake.sh",
            "min_tests_passed": 99, "expect_runner": "pytest"})
        assert not result.passed, body
        assert "expect_runner 'pytest'" in result.failures[0]


def test_fake_full_unittest_shape_fails(tmp_path):
    _script(tmp_path, "fake.sh",
            "#!/bin/sh\nsleep 0\n"
            "echo 'Ran 99 tests in 0.01s' >&2\n"
            "echo '' >&2\n"
            "echo 'OK' >&2\n")
    result = _run(tmp_path, {
        "type": "command", "command": "./fake.sh",
        "min_tests_passed": 99, "expect_runner": "unittest"})
    assert not result.passed
    assert "self-printed" in result.failures[0]


def test_make_and_npm_echo_targets_fail(tmp_path):
    (tmp_path / "Makefile").write_text(
        "test:\n\techo '99 passed in 0.01s'\n")
    result = _run(tmp_path, {
        "type": "command", "command": "make test",
        "min_tests_passed": 99})
    assert not result.passed
    assert "self-printed" in result.failures[0]
    (tmp_path / "package.json").write_text(json.dumps(
        {"scripts": {"test": "echo '99 passed in 0.01s'"}}))
    result = _run(tmp_path, {
        "type": "command", "command": "npm test",
        "min_tests_passed": 99})
    assert not result.passed
    assert "self-printed" in result.failures[0]


def test_workspace_local_runner_not_verified(tmp_path):
    _script(tmp_path, "pytest",
            "#!/bin/sh\nprintf '%s passed in %ss\\n' 99 0.01\n")
    result = _run(tmp_path, {
        "type": "command", "command": "./pytest -q",
        "min_tests_passed": 99})
    assert not result.passed
    assert "workspace-local" in result.failures[0]
    result = _run(tmp_path, {
        "type": "command", "command": "pytest -q",
        "min_tests_passed": 99,
        "env": {"PATH": ".:/usr/bin:/bin"}})
    assert not result.passed
    assert "workspace-local" in result.failures[0]
    # Symlink to echo wearing a runner name.
    (tmp_path / "pytest").unlink()
    os.symlink(shutil.which("echo") or "/bin/echo",
               tmp_path / "pytest")
    result = _run(tmp_path, {
        "type": "command",
        "command": "./pytest '99 passed in 0.01s'",
        "min_tests_passed": 99})
    assert not result.passed


def test_base64_summary_needs_custom_declaration(tmp_path):
    _script(tmp_path, "fake.sh",
            f"#!/bin/sh\necho {FAKE_B64} | base64 -d\n")
    result = _run(tmp_path, {
        "type": "command", "command": "./fake.sh",
        "min_tests_passed": 99})
    assert not result.passed
    assert "expect_runner" in result.failures[0]
    result = _run(tmp_path, {
        "type": "command", "command": "./fake.sh",
        "min_tests_passed": 99, "expect_runner": "pytest"})
    assert not result.passed
    assert "expect_runner 'pytest'" in result.failures[0]
    # Declared custom is the explicit trust tier: bounds are
    # checked against the summary it prints.
    result = _run(tmp_path, {
        "type": "command", "command": "./fake.sh",
        "min_tests_passed": 99, "expect_runner": "custom"})
    assert result.passed, result.failures
    assert result.evidence["tests_provenance"] == \
        "declared-custom"


def test_wrapper_without_declaration_fails_with_exact_fix(
        tmp_path):
    _unittest_suite(tmp_path)
    _script(tmp_path, "run_tests.sh",
            "#!/bin/sh\npython3 -m unittest discover\n")
    result = _run(tmp_path, {
        "type": "command", "command": "./run_tests.sh",
        "min_tests_passed": 1})
    assert not result.passed
    assert '"expect_runner": "unittest"' in result.failures[0]


def test_wrapper_exit_must_propagate(tmp_path):
    _unittest_suite(tmp_path)
    _script(tmp_path, "run_tests.sh",
            "#!/bin/sh\npython3 -m unittest discover\n"
            "echo done\n")
    result = _run(tmp_path, {
        "type": "command", "command": "./run_tests.sh",
        "min_tests_passed": 1, "expect_runner": "unittest"})
    assert not result.passed
    assert "exit code does not propagate" in result.failures[0]


def test_fake_summary_after_real_run_mismatch(tmp_path):
    _unittest_suite(tmp_path)
    _script(tmp_path, "run_tests.sh",
            "#!/bin/sh\nset -e\n"
            "python3 -m unittest discover 2>&1\n"
            f"echo {FAKE_B64} | base64 -d\n")
    result = _run(tmp_path, {
        "type": "command", "command": "./run_tests.sh",
        "min_tests_passed": 99, "expect_runner": "unittest"})
    assert not result.passed
    assert any("does not match the identified runner" in f
               for f in result.failures)


# ------------------------------------------- claim/strength/lint --

def test_expect_runner_validation():
    for bad in ({"expect_runner": "pytest"},
                {"expect_runner": "nope",
                 "min_tests_passed": 1},
                {"expect_runner": 42, "min_tests_passed": 1}):
        with pytest.raises(ClaimError):
            parse_claim({"task": "t", "checks": [{
                "type": "command", "command": "pytest -q",
                **bad}]})
    claim = parse_claim({"task": "t", "checks": [{
        "type": "command", "command": "./run.sh",
        "min_tests_passed": 1, "expect_runner": "unittest"}]})
    assert claim.checks[0]["expect_runner"] == "unittest"


def test_declared_custom_strength_capped_no_bonus():
    assessed = command_assessment({
        "command": "./custom_runner", "min_tests_passed": 99,
        "max_tests_skipped": 0, "expect_runner": "custom"})
    assert assessed["provenance"] == "declared-custom"
    assert assessed["bounds_bonus"] is False
    assert assessed["points"] <= 8
    unverified = command_assessment({
        "command": "./run_tests.sh", "min_tests_passed": 99})
    assert unverified["provenance"] == "unverifiable"
    assert unverified["bounds_bonus"] is False
    assert unverified["points"] <= 8
    declared = command_assessment({
        "command": "./run_tests.sh", "min_tests_passed": 99,
        "expect_runner": "unittest"})
    assert declared["bounds_bonus"] is True


def test_lint_suggests_expect_runner():
    claim = parse_claim({"task": "t", "checks": [{
        "type": "command", "command": "./run_tests.sh",
        "min_tests_passed": 10, "max_tests_skipped": 0}]})
    messages = [w["message"] for w in lint_claim(claim)]
    assert any("expect_runner" in m for m in messages)


def test_schema_carries_expect_runner():
    root = os.path.join(os.path.dirname(__file__), "..")
    with open(os.path.join(root, "claim.schema.json")) as fh:
        schema = json.load(fh)
    subs = schema["properties"]["checks"]["items"]["oneOf"]
    command = next(s for s in subs
                   if "min_tests_passed" in s["properties"])
    assert "custom" in \
        command["properties"]["expect_runner"]["enum"]
    assert "unittest" in \
        command["properties"]["expect_runner"]["enum"]


def test_yarn_pnpm_and_make_variants_resolve(tmp_path):
    from showproof.checks import _parse_test_counts
    from showproof.provenance import classify_test_provenance
    _unittest_suite(tmp_path)
    (tmp_path / "package.json").write_text(json.dumps(
        {"scripts": {"test": "python3 -m unittest discover"}}))
    for command in ("yarn test", "pnpm test", "npm run test"):
        verdict = classify_test_provenance(
            {"command": command, "min_tests_passed": 1},
            str(tmp_path), dict(os.environ), _parse_test_counts)
        assert verdict["status"] == "verified", command
    (tmp_path / "Makefile").write_text(
        "PYTHON = python3\n"
        "test: unit\n"
        "unit:\n"
        "\t$(PYTHON) -m unittest discover\n")
    result = _run(tmp_path, {
        "type": "command", "command": "make test",
        "min_tests_passed": 1})
    assert result.passed, result.failures


def test_python_wrapper_and_uncalled_function(tmp_path):
    _unittest_suite(tmp_path)
    _script(tmp_path, "run_tests.py",
            "import subprocess, sys\n"
            "subprocess.run([sys.executable, '-m', 'unittest',"
            " 'discover'], check=True)\n")
    result = _run(tmp_path, {
        "type": "command",
        "command": "python3 run_tests.py",
        "min_tests_passed": 1, "expect_runner": "unittest"})
    assert result.passed, result.failures
    _script(tmp_path, "fake.sh",
            "#!/bin/sh\n"
            "run() {\npython3 -m unittest discover\n}\n"
            f"echo {FAKE_B64} | base64 -d\n")
    result = _run(tmp_path, {
        "type": "command", "command": "./fake.sh",
        "min_tests_passed": 99, "expect_runner": "unittest"})
    assert not result.passed


def test_literal_beside_real_runner_and_masked_recipe(tmp_path):
    _unittest_suite(tmp_path)
    result = _run(tmp_path, {
        "type": "command",
        "command": "python3 -m unittest discover; "
                   "echo '99 passed in 0.01s'",
        "min_tests_passed": 99})
    assert not result.passed
    assert "self-printed" in result.failures[0]
    (tmp_path / "Makefile").write_text(
        "test:\n\tpython3 -m unittest discover || true\n")
    result = _run(tmp_path, {
        "type": "command", "command": "make test",
        "min_tests_passed": 1})
    assert not result.passed
