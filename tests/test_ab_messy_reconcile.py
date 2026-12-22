"""Messy-reconcile A/B artifacts: scorer, results, docs agree.

The 2026-12-22 weak-model run is a recorded loss for the current
skill; these tests pin that the published numbers match the results
file and that the scorer still discriminates (an empty workspace
fails almost everything), so the baseline cannot silently drift.
"""

import importlib.util
import io
import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EVAL = ROOT / "evals" / "ab_messy_reconcile"


def _results():
    return json.loads((EVAL / "results-2026-12-22.json").read_text())


def test_artifacts_present():
    for rel in ("README.md", "task.md", "harness.py", "scorer.py",
                "results-2026-12-22.json", "seed/data/orders.csv",
                "seed/data/payments.json"):
        assert (EVAL / rel).is_file(), rel


def test_results_record_loss_and_gate():
    data = _results()
    runs = {(r["pair"], r["arm"]): r for r in data["runs"]}
    assert len(runs) == 4
    for pair in ("pair1", "pair2"):
        a, b = runs[(pair, "a")], runs[(pair, "b")]
        assert a["acceptance"]["passed"] == 14
        assert b["acceptance"]["passed"] == 9
        assert b["tokens_summed_over_turns"]["total"] > \
            a["tokens_summed_over_turns"]["total"]
        assert b["wall_seconds"] > a["wall_seconds"]
        assert b["receipt"]["min_strength_gate"] == 80
    assert runs[("pair1", "b")]["receipt"]["proof_strength"] == 88
    assert runs[("pair2", "b")]["receipt"]["verdict"] == "FAIL"
    assert len(data["aborted_attempts_excluded"]) == 2


def test_docs_numbers_match_results():
    text = (ROOT / "docs" / "ab-results.md").read_text()
    for needle in ("14/20", "9/20", "151,692", "258,706", "15,489",
                   "16,981", "strength 88", "B lost",
                   "evals/ab_messy_reconcile/"):
        assert needle in text, needle


def test_reruns_recorded_and_beat_a_not_met():
    data = _results()
    assert data["beat_a_met"] is False
    rerun1, rerun2 = data["reruns"]
    assert rerun1["repo_head"] == "85182c1"
    assert [r["acceptance"]["passed"] for r in rerun1["runs"]] == [9, 9]
    assert [r["receipt"]["proof_strength"]
            for r in rerun1["runs"]] == [93, 81]
    assert all(r["receipt"]["cap"] is None for r in rerun1["runs"])
    assert rerun2["repo_head"] == "a2f7883"
    assert [r["acceptance"]["passed"] for r in rerun2["runs"]] == [13, 9]
    assert [r["receipt"]["proof_strength"]
            for r in rerun2["runs"]] == [66, 64]
    assert all(r["receipt"]["cap"] is None for r in rerun2["runs"])
    assert rerun2["averages"]["acceptance_passed"] == 11  # A anchor: 14
    unmeasured = {f["repo_head"]
                  for f in data["fixes_after_rerun2_unmeasured"]}
    assert unmeasured == {"49b5360", "d25bd8e"}
    assert not any(f["measured_by_reruns"]
                   for f in data["fixes_after_rerun2_unmeasured"])
    for rel in ("docs/ab-results.md",
                "evals/ab_messy_reconcile/README.md"):
        text = (ROOT / rel).read_text()
        for needle in ("13/20", "30,233", "89,890", "109,034",
                       "97,882", "beat-A", "not met", "85182c1",
                       "a2f7883", "49b5360", "d25bd8e"):
            assert needle in text, (rel, needle)


def test_scorer_fails_empty_workspace(tmp_path):
    r = subprocess.run(
        [sys.executable, str(EVAL / "scorer.py"),
         "--workspace", str(tmp_path), "--json"],
        capture_output=True, text=True, timeout=120)
    assert r.returncode == 1
    result = json.loads(r.stdout)
    assert result["total"] == 20
    assert result["passed"] <= 1


def _load_harness():
    spec = importlib.util.spec_from_file_location(
        "ab_harness", EVAL / "harness.py")
    harness = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(harness)
    return harness


def test_harness_guard_blocks_scorer_peeking():
    harness = _load_harness()
    assert harness.guard("cat ../scorer.py", "a")
    assert harness.guard("cat evals/ab_messy_reconcile/scorer.py", "b")
    assert harness.guard("python3 reconcile.py data/orders.csv", "a") == []
    allowed = (f"PYTHONPATH={harness.REPO}/src python3 -m showproof "
               "check claim.json --min-strength 80")
    assert harness.guard(allowed, "b") == []
    assert harness.guard(allowed, "a")  # A must not reach showproof


def test_harness_has_no_internal_path_or_default_credential():
    source = (EVAL / "harness.py").read_text()
    # Split-assembled so the internal strings themselves never ship.
    for needle in ("/opt/" + "muse", "custom." + "gemini",
                   "/home/" + "hatch", "showproof-" + "wt"):
        assert needle not in source, needle
    readme = (EVAL / "README.md").read_text()
    for needle in ("external runner", "GEMINI_API_KEY",
                   "SHOWPROOF_AB_CREDENTIAL_HELPER",
                   "SHOWPROOF_AB_CREDENTIALS",
                   "add_credential_to_request"):
        assert needle in readme, needle
    assert "external runner" in (ROOT / "docs" / "ab-results.md").read_text()


def test_credential_sources_from_env_only():
    harness = _load_harness()
    assert harness.credential_sources(env={}) == []
    sources = harness.credential_sources(env={
        "GEMINI_API_KEY": "key-one", "GEMINI_API_KEY_2": "key-two",
        "GOOGLE_API_KEY": "key-one"})  # duplicate value deduplicated
    assert [s.label for s in sources] == [
        "env:GEMINI_API_KEY", "env:GEMINI_API_KEY_2"]
    assert "key-one" not in repr(sources)  # secret never in labels/repr
    req = urllib.request.Request("https://example.invalid/")
    harness.apply_credential(req, sources[0])
    assert "key-one" in req.headers.values()
    assert harness.read_response(
        io.BytesIO(b'{"ok": true}'), sources[0]) == {"ok": True}
    try:
        harness.call([], sources=[])
    except RuntimeError as e:
        assert "external runner" in str(e)
        assert "GEMINI_API_KEY" in str(e)
    else:
        raise AssertionError("call without credentials must refuse")


def test_credential_helper_is_optional_and_external(tmp_path):
    harness = _load_harness()
    helper = tmp_path / "my_helper.py"
    helper.write_text(
        "def add_credential_to_request(req, name, allowed_hosts=None):\n"
        "    assert allowed_hosts == "
        "['generativelanguage.googleapis.com']\n"
        "    req.add_header('x-test-credential', name)\n"
        "def read_json_response(resp):\n"
        "    return {'via': 'helper'}\n")
    sources = harness.credential_sources(env={
        "SHOWPROOF_AB_CREDENTIAL_HELPER": str(helper),
        "SHOWPROOF_AB_CREDENTIALS": "first, second",
        "GEMINI_API_KEY": "ignored-while-helper-configured"})
    assert [s.label for s in sources] == ["helper:first", "helper:second"]
    req = urllib.request.Request("https://example.invalid/")
    harness.apply_credential(req, sources[1])
    assert "second" in req.headers.values()
    assert harness.read_response(io.BytesIO(b"{}"), sources[0]) == {
        "via": "helper"}
    # Helper without credential names is a config error, not a default.
    try:
        harness.credential_sources(
            env={"SHOWPROOF_AB_CREDENTIAL_HELPER": str(helper)})
    except RuntimeError as e:
        assert "SHOWPROOF_AB_CREDENTIALS" in str(e)
    else:
        raise AssertionError("helper without names must refuse")
    # Directory form + legacy alias, for existing external runners.
    helper_dir = tmp_path / "runner"
    helper_dir.mkdir()
    (helper_dir / "dynamic_credentials.py").write_text(
        "def add_surrogate_to_request(req, name, allowed_hosts=None):\n"
        "    req.add_header('x-test-credential', name)\n")
    sources = harness.credential_sources(
        env={}, helper=str(helper_dir), credential_names="only")
    assert [s.label for s in sources] == ["helper:only"]


def test_harness_fails_fast_without_external_runner(tmp_path):
    out = tmp_path / "ab-a"
    r = subprocess.run(
        [sys.executable, str(EVAL / "harness.py"),
         "--arm", "a", "--out", str(out)],
        capture_output=True, text=True, timeout=120,
        env={"PATH": os.environ.get("PATH", "")})
    assert r.returncode != 0
    assert "external runner" in (r.stdout + r.stderr)
    assert "GEMINI_API_KEY" in (r.stdout + r.stderr)
    assert not out.exists()  # refused before creating the workspace
