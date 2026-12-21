"""Claim composition tests: top-level "include" merges proof suites.

Run: pytest tests/test_include.py  OR  python3 tests/test_include.py
"""
import json
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.claim import ClaimError, load_claim, parse_claim
from showproof.checks import run_checks
from showproof.watch import watched_paths


def _write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if isinstance(data, str):
        text = data
    else:
        text = json.dumps(data)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    return path


def _suite(tmp):
    """shared/base.claim.json proving shared/artifact.txt, plus a root
    claim in tmp/ that includes it and adds its own check."""
    _write(os.path.join(tmp, "shared", "artifact.txt"), "shared proof\n")
    _write(os.path.join(tmp, "shared", "base.claim.json"), {
        "task": "shared suite",
        "checks": [
            {"type": "file", "path": "artifact.txt",
             "contains": "shared proof", "name": "artifact exists"},
            {"type": "command",
             "command": [sys.executable, "-c",
                         "import os; print(os.path.basename(os.getcwd()))"],
             "stdout_contains": "shared"},
        ],
    })
    _write(os.path.join(tmp, "own.txt"), "own proof\n")
    return _write(os.path.join(tmp, "claim.json"), {
        "task": "composed",
        "include": ["shared/base.claim.json"],
        "checks": [{"type": "file", "path": "own.txt",
                    "contains": "own proof"}],
    })


def test_include_merges_checks_included_first():
    with tempfile.TemporaryDirectory() as tmp:
        claim = load_claim(_suite(tmp))
        assert len(claim.checks) == 3, claim.checks
        # Included checks first, own checks last.
        assert claim.checks[0]["name"] == "[base.claim] artifact exists"
        assert claim.checks[-1]["path"] == "own.txt"
        assert claim.includes == [os.path.realpath(
            os.path.join(tmp, "shared", "base.claim.json"))]
        assert claim.check_sources[-1] == os.path.realpath(
            os.path.join(tmp, "claim.json"))
        assert claim.to_dict()["includes"] == claim.includes


def test_included_relative_paths_resolve_against_suite_dir():
    with tempfile.TemporaryDirectory() as tmp:
        claim = load_claim(_suite(tmp))
        # artifact.txt lives in shared/, not next to the root claim;
        # the suite's command must run in shared/ too.
        results = run_checks(claim)
        assert all(r.passed for r in results), [
            (r.name, r.failures) for r in results]
        assert results[0].name.startswith("[base.claim] ")


def test_include_only_claim_needs_no_own_checks():
    with tempfile.TemporaryDirectory() as tmp:
        _suite(tmp)
        root = _write(os.path.join(tmp, "only.json"), {
            "task": "just the suite",
            "include": "shared/base.claim.json",  # string shorthand
        })
        claim = load_claim(root)
        assert len(claim.checks) == 2
        assert all(r.passed for r in run_checks(claim))


def test_nested_include_and_diamond_merges_once():
    with tempfile.TemporaryDirectory() as tmp:
        _write(os.path.join(tmp, "leaf.txt"), "leaf\n")
        _write(os.path.join(tmp, "leaf.claim.json"), {
            "checks": [{"type": "file", "path": "leaf.txt",
                        "contains": "leaf"}]})
        for name in ("a", "b"):
            _write(os.path.join(tmp, f"{name}.claim.json"), {
                "include": ["leaf.claim.json"],
                "checks": [{"type": "file", "path": "leaf.txt",
                            "name": f"{name} own"}]})
        root = _write(os.path.join(tmp, "root.json"), {
            "include": ["a.claim.json", "b.claim.json"],
            "checks": [{"type": "file", "path": "leaf.txt",
                        "name": "root own"}]})
        claim = load_claim(root)
        names = [c.get("name", "") for c in claim.checks]
        # leaf merged once (diamond), a-own, b-own, root-own.
        assert len(claim.checks) == 4, names
        assert sum("leaf" in n for n in names) == 1, names
        assert names[-1] == "root own"
        assert len(claim.includes) == 3, claim.includes


def test_include_cycle_is_an_error_with_chain():
    with tempfile.TemporaryDirectory() as tmp:
        _write(os.path.join(tmp, "a.json"), {
            "include": ["b.json"],
            "checks": [{"type": "file", "path": "a.json"}]})
        _write(os.path.join(tmp, "b.json"), {
            "include": ["a.json"],
            "checks": [{"type": "file", "path": "b.json"}]})
        try:
            load_claim(os.path.join(tmp, "a.json"))
        except ClaimError as exc:
            assert "cycle" in str(exc), exc
            assert "a.json" in str(exc) and "b.json" in str(exc), exc
        else:
            raise AssertionError("cycle was not detected")


def test_self_include_is_a_cycle():
    with tempfile.TemporaryDirectory() as tmp:
        root = _write(os.path.join(tmp, "self.json"), {
            "include": ["./self.json"],
            "checks": [{"type": "file", "path": "self.json"}]})
        try:
            load_claim(root)
        except ClaimError as exc:
            assert "cycle" in str(exc), exc
        else:
            raise AssertionError("self-include was not detected")


def test_missing_include_names_including_file():
    with tempfile.TemporaryDirectory() as tmp:
        root = _write(os.path.join(tmp, "root.json"), {
            "include": ["nope/missing.claim.json"],
            "checks": [{"type": "file", "path": "root.json"}]})
        try:
            load_claim(root)
        except ClaimError as exc:
            assert "included claim not found" in str(exc), exc
            assert "missing.claim.json" in str(exc), exc
        else:
            raise AssertionError("missing include did not error")


def test_bad_include_values_error_loudly():
    with tempfile.TemporaryDirectory() as tmp:
        for bad in ([], [""], [42], 42, {"path": "x.json"}):
            root = _write(os.path.join(tmp, "root.json"), {
                "include": bad,
                "checks": [{"type": "file", "path": "root.json"}]})
            try:
                load_claim(root)
            except ClaimError:
                pass
            else:
                raise AssertionError(f"include={bad!r} did not error")


def test_inline_parse_claim_rejects_include():
    try:
        parse_claim({"include": ["x.json"],
                     "checks": [{"type": "file", "path": "x"}]})
    except ClaimError as exc:
        assert "load_claim" in str(exc), exc
    else:
        raise AssertionError("inline include did not error")


def test_yaml_suite_included_from_json():
    with tempfile.TemporaryDirectory() as tmp:
        _write(os.path.join(tmp, "shared", "note.txt"), "yaml proof\n")
        _write(os.path.join(tmp, "shared", "suite.yaml"),
               "task: yaml suite\n"
               "checks:\n"
               "  - type: file\n"
               "    path: note.txt\n"
               "    contains: yaml proof\n")
        root = _write(os.path.join(tmp, "root.json"), {
            "include": ["shared/suite.yaml"],
            "checks": [{"type": "file", "path": "root.json"}]})
        claim = load_claim(root)
        assert claim.checks[0]["name"].startswith("[suite] ")
        assert all(r.passed for r in run_checks(claim))


def test_suite_freshness_limit_inherited():
    with tempfile.TemporaryDirectory() as tmp:
        _write(os.path.join(tmp, "shared", "old.txt"), "old\n")
        _write(os.path.join(tmp, "shared", "base.json"), {
            "max_age_seconds": 60,
            "checks": [{"type": "file", "path": "old.txt"},
                       {"type": "file", "path": "old.txt",
                        "max_age_seconds": 999999}]})
        root = _write(os.path.join(tmp, "root.json"), {
            "include": ["shared/base.json"],
            "checks": [{"type": "file", "path": "root.json"}]})
        claim = load_claim(root)
        assert claim.checks[0]["max_age_seconds"] == 60.0
        # Per-check limit in the suite wins over the suite default.
        assert claim.checks[1]["max_age_seconds"] == 999999


def test_watch_polls_included_claim_files():
    with tempfile.TemporaryDirectory() as tmp:
        root = _suite(tmp)
        claim = load_claim(root)
        paths = watched_paths(root, claim)
        assert os.path.realpath(os.path.join(
            tmp, "shared", "base.claim.json")) in paths, paths


def test_cli_check_composed_claim():
    with tempfile.TemporaryDirectory() as tmp:
        root = _suite(tmp)
        proc = subprocess.run(
            [sys.executable, "-m", "showproof", "check", root],
            capture_output=True, text=True,
            env={**os.environ, "PYTHONPATH": os.path.join(
                os.path.dirname(__file__), "..", "src")})
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert "[base.claim] artifact exists" in proc.stdout, proc.stdout
        assert "Verdict: PASS (3/3" in proc.stdout, proc.stdout


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items())
             if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"PASS {name}")
        except AssertionError as exc:
            failed += 1
            print(f"FAIL {name}: {exc}")
        except Exception as exc:
            failed += 1
            print(f"ERROR {name}: {type(exc).__name__}: {exc}")
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    sys.exit(1 if failed else 0)
