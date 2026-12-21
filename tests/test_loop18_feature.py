"""Loop cycle-18 feature tests: SARIF 2.1.0 output (`--sarif FILE`).

Failed/errored checks become SARIF error results (ruleId = check
type) for GitHub code scanning / editor problem panes; a PASS is a
valid log with empty results (that is what clears old alerts), and
an empty claim still emits one synthetic result so "no evidence"
never reads as "no problems". Structure is validated by hand
against the SARIF 2.1.0 required-field shape — no network, no
schema download.

Plain-assert test_* functions; run with pytest or directly:
    python3 tests/test_loop18_feature.py
"""
import json
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.report import sarif_json, sarif_report, write_sarif  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")
LEVELS = {"none", "note", "warning", "error"}


def assert_sarif_shape(doc):
    """Required-field shape of a SARIF 2.1.0 log (manual, offline)."""
    assert doc["version"] == "2.1.0"
    assert isinstance(doc["$schema"], str) and "sarif" in doc["$schema"]
    assert isinstance(doc["runs"], list) and len(doc["runs"]) == 1
    run = doc["runs"][0]
    driver = run["tool"]["driver"]
    assert driver["name"] == "showproof"
    assert isinstance(driver["version"], str) and driver["version"]
    rules = driver["rules"]
    assert isinstance(rules, list)
    rule_ids = []
    for rule in rules:
        assert isinstance(rule["id"], str) and rule["id"]
        assert rule["id"] not in rule_ids
        rule_ids.append(rule["id"])
        assert isinstance(rule["name"], str) and rule["name"]
        assert rule["shortDescription"]["text"]
        assert rule["defaultConfiguration"]["level"] in LEVELS
    assert isinstance(run["results"], list)
    for result in run["results"]:
        assert result["ruleId"] in rule_ids
        assert rule_ids[result["ruleIndex"]] == result["ruleId"]
        assert result["level"] in LEVELS
        assert isinstance(result["message"]["text"], str)
        assert result["message"]["text"].strip()
        for location in result.get("locations", []):
            physical = location["physicalLocation"]
            uri = physical["artifactLocation"]["uri"]
            assert isinstance(uri, str) and uri
            assert not os.path.isabs(uri), uri
            assert physical["region"]["startLine"] >= 1
    return run


def _results():
    return [
        {"type": "file", "name": "output exists", "status": "fail",
         "detail": "file does not exist: dist/out.txt",
         "evidence": {"path": "dist/out.txt", "exists": False}},
        {"type": "command", "name": "tests pass", "status": "error",
         "detail": "command timed out", "evidence": {"exit": None}},
        {"type": "text", "name": "readme ok", "status": "pass",
         "detail": "evidence verified",
         "evidence": {"path": "README.md"}},
    ]


def test_fail_and_error_map_pass_excluded():
    claim = {"task": "ship it", "checks": [
        {"type": "file", "path": "dist/out.txt"},
        {"type": "command", "command": "pytest"},
        {"type": "text", "path": "README.md"}]}
    run = assert_sarif_shape(
        sarif_report(claim, _results(), claim_path="claim.json"))
    results = run["results"]
    assert [r["ruleId"] for r in results] == ["file", "command"]
    assert all(r["level"] == "error" for r in results)
    assert "output exists" in results[0]["message"]["text"]
    assert "does not exist" in results[0]["message"]["text"]
    # Missing file still located: the alert points at what is absent.
    uri = results[0]["locations"][0]["physicalLocation"][
        "artifactLocation"]["uri"]
    assert uri == "dist/out.txt"
    assert len(results[0]["locations"]) == 1  # no claim-file tag-along
    # No artifact path known -> falls back to the claim file.
    uri = results[1]["locations"][0]["physicalLocation"][
        "artifactLocation"]["uri"]
    assert uri == "claim.json"
    assert run["properties"]["verdict"] == "FAIL"
    assert run["properties"]["passed"] == 1
    assert run["properties"]["total"] == 3
    # Rules cover every check type that ran, pass included.
    assert [r["id"] for r in run["tool"]["driver"]["rules"]] == [
        "file", "command", "text"]


def test_pass_is_valid_empty_results():
    results = [{"type": "file", "name": "ok", "status": "pass",
                "detail": "evidence verified",
                "evidence": {"path": "a.txt"}}]
    run = assert_sarif_shape(sarif_report({"task": "t"}, results))
    assert run["results"] == []
    assert run["properties"]["verdict"] == "PASS"
    assert [r["id"] for r in run["tool"]["driver"]["rules"]] == ["file"]


def test_empty_claim_never_reads_as_no_problems():
    run = assert_sarif_shape(
        sarif_report({"task": "t"}, [], claim_path="claim.json"))
    assert len(run["results"]) == 1
    assert run["results"][0]["ruleId"] == "claim"
    assert run["results"][0]["level"] == "error"
    assert run["properties"]["verdict"] == "FAIL"


def test_uri_relativized_and_local_paths_redacted():
    inside = os.path.join(os.getcwd(), "sub dir", "out file.txt")
    results = [
        {"type": "file", "name": "a", "status": "fail", "detail": "x",
         "evidence": {"path": inside}},
        {"type": "file", "name": "b", "status": "fail", "detail": "y",
         "evidence": {"path": "/home/someone/secret/out.txt"}},
        {"type": "url", "name": "c", "status": "fail", "detail": "z",
         "evidence": {"url": "https://example.com/", "path":
                      "https://example.com/page"}},
    ]
    run = assert_sarif_shape(
        sarif_report({"task": "t"}, results, claim_path="claim.json"))
    uris = [r["locations"][0]["physicalLocation"]["artifactLocation"]
            ["uri"] for r in run["results"]]
    assert uris[0] == "sub%20dir/out%20file.txt", uris
    # Outside the cwd: bare name only, no local path leak in an
    # uploaded file.
    assert uris[1] == "out.txt", uris
    # A URL is not an artifact; fall back to the claim file.
    assert uris[2] == "claim.json", uris


def test_claim_path_fallback_only_when_aligned():
    # Evidence carries no path; the aligned claim check supplies it.
    claim = {"task": "t", "checks": [{"type": "image",
                                      "path": "shot.png"}]}
    results = [{"type": "image", "name": "shot", "status": "fail",
                "detail": "blank", "evidence": {"width": 0}}]
    run = assert_sarif_shape(sarif_report(claim, results))
    uri = run["results"][0]["locations"][0]["physicalLocation"][
        "artifactLocation"]["uri"]
    assert uri == "shot.png"
    # Misaligned counts (verify-dir claim that failed to load): never
    # borrow a location from the wrong check.
    run = assert_sarif_shape(sarif_report(claim, results * 2))
    assert "locations" not in run["results"][0]


def test_fingerprints_stable_and_distinct():
    results = [
        {"type": "file", "name": "same", "status": "fail",
         "detail": "one", "evidence": {"path": "a.txt"}},
        {"type": "file", "name": "same", "status": "fail",
         "detail": "two", "evidence": {"path": "a.txt"}},
    ]
    first = sarif_report({"task": "t"}, results)["runs"][0]["results"]
    second = sarif_report({"task": "t"}, results)["runs"][0]["results"]
    prints = [r["partialFingerprints"]["showproof/v1"] for r in first]
    assert prints == [r["partialFingerprints"]["showproof/v1"]
                      for r in second]
    assert prints[0] != prints[1]
    json.loads(sarif_json({"task": "t"}, results))  # serializable


def test_write_sarif_creates_parent_dirs():
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "reports", "showproof.sarif")
        assert write_sarif({"task": "t"}, _results(), path) == path
        with open(path, encoding="utf-8") as fh:
            assert_sarif_shape(json.load(fh))


def _cli(args, cwd):
    env = dict(os.environ,
               PYTHONPATH=os.path.join(ROOT, "src"))
    return subprocess.run(
        [sys.executable, "-m", "showproof"] + args, cwd=cwd, env=env,
        capture_output=True, text=True, timeout=60)


def _write_claim(directory, name, checks):
    path = os.path.join(directory, name)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump({"task": "loop18", "checks": checks}, fh)
    return path


def test_cli_check_fail_exit_1_and_sarif_written():
    with tempfile.TemporaryDirectory() as d:
        with open(os.path.join(d, "real.txt"), "w") as fh:
            fh.write("hello world, real content\n")
        claim = _write_claim(d, "claim.json", [
            {"type": "file", "name": "real", "path": "real.txt",
             "min_bytes": 5},
            {"type": "file", "name": "ghost", "path": "ghost.txt",
             "min_bytes": 5}])
        sarif = os.path.join(d, "reports", "showproof.sarif")
        proc = _cli(["check", claim, "--sarif", sarif,
                     "--no-history"], d)
        assert proc.returncode == 1, proc.stdout + proc.stderr
        with open(sarif, encoding="utf-8") as fh:
            run = assert_sarif_shape(json.load(fh))
        assert [r["ruleId"] for r in run["results"]] == ["file"]
        assert "ghost" in run["results"][0]["message"]["text"]
        uri = run["results"][0]["locations"][0]["physicalLocation"][
            "artifactLocation"]["uri"]
        assert uri == "ghost.txt", uri


def test_cli_check_pass_exit_0_empty_results():
    with tempfile.TemporaryDirectory() as d:
        with open(os.path.join(d, "real.txt"), "w") as fh:
            fh.write("hello world, real content\n")
        claim = _write_claim(d, "claim.json", [
            {"type": "file", "name": "real", "path": "real.txt",
             "min_bytes": 5}])
        sarif = os.path.join(d, "showproof.sarif")
        proc = _cli(["check", claim, "--sarif", sarif,
                     "--no-history"], d)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        with open(sarif, encoding="utf-8") as fh:
            run = assert_sarif_shape(json.load(fh))
        assert run["results"] == []
        assert run["properties"]["verdict"] == "PASS"


def test_cli_verify_dir_combined_sarif():
    with tempfile.TemporaryDirectory() as d:
        with open(os.path.join(d, "real.txt"), "w") as fh:
            fh.write("hello world, real content\n")
        _write_claim(d, "a.claim.json", [
            {"type": "file", "name": "real", "path": "real.txt",
             "min_bytes": 5}])
        _write_claim(d, "b.claim.json", [
            {"type": "file", "name": "ghost", "path": "ghost.txt",
             "min_bytes": 5}])
        sarif = os.path.join(d, "combined.sarif")
        proc = _cli(["verify-dir", d, "--sarif", sarif,
                     "--no-history"], d)
        assert proc.returncode == 1, proc.stdout + proc.stderr
        with open(sarif, encoding="utf-8") as fh:
            run = assert_sarif_shape(json.load(fh))
        assert len(run["results"]) == 1
        assert "b.claim.json" in run["results"][0]["message"]["text"]


def test_cli_dry_run_rejects_sarif_and_empty_value():
    with tempfile.TemporaryDirectory() as d:
        claim = _write_claim(d, "claim.json", [
            {"type": "file", "name": "x", "path": "x.txt"}])
        sarif = os.path.join(d, "out.sarif")
        proc = _cli(["check", claim, "--dry-run", "--sarif", sarif], d)
        assert proc.returncode == 2, proc.stdout + proc.stderr
        assert not os.path.exists(sarif)
        proc = _cli(["check", claim, "--sarif=", "--no-history"], d)
        assert proc.returncode == 2, proc.stdout + proc.stderr


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print(f"ok {name}")
