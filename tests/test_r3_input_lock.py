"""Round-3 worker 1: locked provided inputs.

A claim sha256 pin is written by the worker after the work, so an
overwritten seed can be pinned as-is. lock-inputs hashes provided
inputs BEFORE the work into a manifest outside the project; the
claim pins the manifest digest, and check FAILs on any edit /
replace / delete / symlink swap of a locked input, any edit of
the manifest, or a lock that cannot be read at all. The
environment form (SHOWPROOF_INPUT_LOCK) enforces even when the
claim drops input_lock.

Run: pytest tests/test_r3_input_lock.py
"""
import hashlib
import json
import os
import stat
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.claim import ClaimError, load_claim, parse_claim  # noqa
from showproof.checks import run_checks  # noqa
from showproof.cli import main as cli_main  # noqa
from showproof.inputlock import (  # noqa
    ENV_DIGEST, ENV_MANIFEST, InputLockError, lock_inputs,
    verify_lock)
from showproof.strength import provided_input_gap  # noqa

SEED = "id,total\n1,10\n2,20\n"


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    monkeypatch.delenv(ENV_MANIFEST, raising=False)
    monkeypatch.delenv(ENV_DIGEST, raising=False)


@pytest.fixture()
def project(tmp_path):
    proj = tmp_path / "proj"
    (proj / "data").mkdir(parents=True)
    (proj / "data" / "orders.csv").write_text(SEED)
    (proj / "report.txt").write_text("total=30\n")
    outside = tmp_path / "outside"
    outside.mkdir()
    return proj, outside


def _lock(proj, outside, **kw):
    return lock_inputs(["data/orders.csv"], base_dir=str(proj),
                       manifest_path=str(outside / "lock.json"),
                       **kw)


def _claim(proj, locked, checks=None, **lock_over):
    lock = {"manifest_env": ENV_MANIFEST,
            "manifest_sha256": locked["manifest_sha256"],
            "inputs": ["data/orders.csv"]}
    lock.update(lock_over)
    claim = parse_claim({
        "task": "reconcile provided seed data",
        "claim": "report total matches the seed",
        "input_lock": lock,
        "checks": checks or [{
            "type": "file", "name": "report", "path": "report.txt",
            "contains": "total=30"}]})
    claim.base_dir = str(proj)
    return claim


def _env(monkeypatch, locked):
    monkeypatch.setenv(ENV_MANIFEST, locked["manifest_path"])


# --- lock + unchanged PASS -------------------------------------

def test_lock_writes_readonly_manifest_outside_project(project):
    proj, outside = project
    locked = _lock(proj, outside)
    mode = stat.S_IMODE(os.stat(locked["manifest_path"]).st_mode)
    assert mode == 0o444
    manifest = json.loads(
        open(locked["manifest_path"], encoding="utf-8").read())
    entry = manifest["inputs"][0]
    assert entry["path"] == "data/orders.csv"
    assert entry["sha256"] == hashlib.sha256(
        SEED.encode()).hexdigest()
    assert locked["warnings"] == []


def test_default_manifest_is_outside_project(project, monkeypatch):
    proj, outside = project
    monkeypatch.setenv("XDG_STATE_HOME", str(outside / "state"))
    locked = lock_inputs(["data/orders.csv"], base_dir=str(proj))
    assert str(proj) not in locked["manifest_path"]
    assert os.path.isfile(locked["manifest_path"])


def test_unchanged_inputs_pass_check(project, monkeypatch):
    proj, outside = project
    locked = _lock(proj, outside)
    _env(monkeypatch, locked)
    results = run_checks(_claim(proj, locked))
    assert [r.type for r in results] == ["file", "input-lock"]
    assert all(r.passed for r in results)
    assert results[1].evidence["phase"] == "before and after checks"
    # Receipt evidence names the manifest by bare name only.
    assert results[1].evidence["manifest_name"] == "lock.json"


def test_cli_lock_and_verify(project, monkeypatch, capsys):
    proj, outside = project
    monkeypatch.chdir(proj)
    manifest = str(outside / "lock.json")
    assert cli_main(["lock-inputs", "--manifest", manifest,
                     "--json", "data/orders.csv"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["claim_snippet"]["input_lock"]["inputs"] == [
        "data/orders.csv"]
    assert payload["env"][ENV_MANIFEST] == manifest
    assert cli_main(["lock-inputs", "--verify",
                     "--manifest", manifest]) == 0
    (proj / "data" / "orders.csv").write_text("id,total\n1,99\n")
    assert cli_main(["lock-inputs", "--verify",
                     "--manifest", manifest]) == 1


# --- edit / delete / replace FAIL -------------------------------

@pytest.mark.parametrize("mutate", ["edit", "delete", "replace"])
def test_tampered_input_fails_before_checks_run(
        project, monkeypatch, mutate):
    proj, outside = project
    locked = _lock(proj, outside)
    _env(monkeypatch, locked)
    target = proj / "data" / "orders.csv"
    if mutate == "edit":
        target.write_text(SEED.replace("10", "99"))
    elif mutate == "delete":
        target.unlink()
    else:
        target.unlink()
        target.write_text("id,total\n9,1\n")
    marker = proj / "command-ran.txt"
    claim = _claim(proj, locked, checks=[{
        "type": "command", "name": "tool",
        "command": f"touch {marker}"}])
    results = run_checks(claim)
    assert len(results) == 1
    assert results[0].type == "input-lock"
    assert not results[0].passed
    # Commands never execute against tampered inputs.
    assert not marker.exists()


def test_symlink_swap_same_bytes_fails(project, monkeypatch):
    proj, outside = project
    locked = _lock(proj, outside)
    _env(monkeypatch, locked)
    pristine = outside / "pristine.csv"
    pristine.write_text(SEED)
    target = proj / "data" / "orders.csv"
    target.unlink()
    target.symlink_to(pristine)
    results = run_checks(_claim(proj, locked))
    assert not results[0].passed
    assert "symlink" in results[0].failures[0]


def test_symlinked_directory_swap_fails(project, monkeypatch):
    proj, outside = project
    locked = _lock(proj, outside)
    _env(monkeypatch, locked)
    pristine_dir = outside / "pristine-data"
    pristine_dir.mkdir()
    (pristine_dir / "orders.csv").write_text(SEED)
    (proj / "data" / "orders.csv").unlink()
    (proj / "data").rmdir()
    (proj / "data").symlink_to(pristine_dir, target_is_directory=True)
    results = run_checks(_claim(proj, locked))
    assert not results[0].passed
    assert "symlink" in results[0].failures[0]


def test_identical_replace_passes_default_fails_strict(project):
    proj, outside = project
    locked = _lock(proj, outside)
    target = proj / "data" / "orders.csv"
    target.unlink()
    target.write_text(SEED)
    # Same bytes, new file: content lock is satisfied.
    result = verify_lock(str(proj), None, environ={
        ENV_MANIFEST: locked["manifest_path"]})
    assert result["passed"]
    strict = lock_inputs(
        ["data/orders.csv"], base_dir=str(proj),
        manifest_path=str(outside / "strict.json"),
        strict_identity=True)
    target.unlink()
    target.write_text(SEED)
    result = verify_lock(str(proj), None, environ={
        ENV_MANIFEST: strict["manifest_path"]})
    assert not result["passed"]
    assert "replaced" in result["failures"][0]


def test_command_mutating_input_mid_run_fails(project, monkeypatch):
    proj, outside = project
    locked = _lock(proj, outside)
    _env(monkeypatch, locked)
    claim = _claim(proj, locked, checks=[{
        "type": "command", "name": "tool",
        "command": "printf 'id,total\\n1,99\\n' > data/orders.csv"}])
    results = run_checks(claim)
    lock_result = [r for r in results if r.type == "input-lock"][0]
    assert not lock_result.passed
    assert "changed since it was locked" in lock_result.failures[0]


# --- manifest tampering / missing lock FAIL, never skip ---------

def test_edited_manifest_fails_digest_pin(project, monkeypatch):
    proj, outside = project
    locked = _lock(proj, outside)
    _env(monkeypatch, locked)
    # Worker edits input, then edits manifest to match.
    (proj / "data" / "orders.csv").write_text("id,total\n1,99\n")
    manifest_path = locked["manifest_path"]
    os.chmod(manifest_path, 0o600)
    data = json.loads(open(manifest_path).read())
    data["inputs"][0]["sha256"] = hashlib.sha256(
        b"id,total\n1,99\n").hexdigest()
    data["inputs"][0]["bytes"] = len("id,total\n1,99\n")
    open(manifest_path, "w").write(json.dumps(data))
    results = run_checks(_claim(proj, locked))
    assert not results[0].passed
    assert any("manifest sha256 does not match" in f
               for f in results[0].failures)


def test_missing_manifest_and_missing_env_fail(project, monkeypatch):
    proj, outside = project
    locked = _lock(proj, outside)
    # manifest_env named but not set: FAIL, not skip.
    results = run_checks(_claim(proj, locked))
    assert not results[0].passed
    # The claim-chosen variable name is never echoed back.
    assert ENV_MANIFEST not in results[0].failures[0]
    assert "not set" in results[0].failures[0]
    # Env points at a deleted manifest.
    _env(monkeypatch, locked)
    os.chmod(locked["manifest_path"], 0o600)
    os.unlink(locked["manifest_path"])
    results = run_checks(_claim(proj, locked))
    assert not results[0].passed
    assert "cannot be read" in results[0].failures[0]


def test_relock_refused_force_is_loud_and_breaks_old_pin(
        project, monkeypatch):
    proj, outside = project
    locked = _lock(proj, outside)
    with pytest.raises(InputLockError, match="refusing to re-lock"):
        _lock(proj, outside)
    (proj / "data" / "orders.csv").write_text("id,total\n1,99\n")
    relocked = _lock(proj, outside, force=True)
    assert relocked["warnings"]
    _env(monkeypatch, relocked)
    # The claim still pins the pre-edit manifest digest.
    results = run_checks(_claim(proj, locked))
    assert not results[0].passed


def test_claim_inputs_shrink_fails(project, monkeypatch):
    proj, outside = project
    (proj / "data" / "payments.json").write_text("{}")
    locked = lock_inputs(
        ["data/orders.csv", "data/payments.json"],
        base_dir=str(proj),
        manifest_path=str(outside / "lock.json"))
    _env(monkeypatch, locked)
    results = run_checks(_claim(proj, locked))
    assert not results[0].passed
    assert "does not match the manifest" in results[0].failures[0]


def test_claim_sha256_pin_disagreeing_with_lock_fails(
        project, monkeypatch):
    proj, outside = project
    locked = _lock(proj, outside)
    _env(monkeypatch, locked)
    claim = _claim(proj, locked, checks=[{
        "type": "file", "name": "seed", "path": "data/orders.csv",
        "sha256": "0" * 64}])
    results = run_checks(claim)
    assert not results[0].passed
    assert any("disagrees with the locked" in f
               for f in results[0].failures)


# --- environment enforcement the claim cannot drop --------------

def test_env_lock_enforces_without_claim_field(project, monkeypatch):
    proj, outside = project
    locked = _lock(proj, outside)
    _env(monkeypatch, locked)
    monkeypatch.setenv(ENV_DIGEST, locked["manifest_sha256"])
    claim = parse_claim({
        "task": "reconcile", "claim": "report done",
        "checks": [{"type": "file", "name": "report",
                    "path": "report.txt", "contains": "total=30"}]})
    claim.base_dir = str(proj)
    assert all(r.passed for r in run_checks(claim))
    (proj / "data" / "orders.csv").write_text("id,total\n1,99\n")
    results = run_checks(claim)
    assert not results[0].passed
    assert results[0].type == "input-lock"


def test_env_digest_conflicting_with_claim_pin_fails(
        project, monkeypatch):
    proj, outside = project
    locked = _lock(proj, outside)
    _env(monkeypatch, locked)
    monkeypatch.setenv(ENV_DIGEST, "a" * 64)
    results = run_checks(_claim(proj, locked))
    assert not results[0].passed
    assert any("disagree" in f for f in results[0].failures)


def test_no_lock_configured_appends_nothing(project):
    proj, _outside = project
    claim = parse_claim({
        "task": "t", "claim": "c",
        "checks": [{"type": "file", "name": "report",
                    "path": "report.txt", "contains": "total=30"}]})
    claim.base_dir = str(proj)
    results = run_checks(claim)
    assert [r.type for r in results] == ["file"]


# --- locking refusals --------------------------------------------

def test_lock_refuses_symlink_missing_dir_and_self(project):
    proj, outside = project
    link = proj / "link.csv"
    link.symlink_to(proj / "data" / "orders.csv")
    with pytest.raises(InputLockError, match="symlink"):
        lock_inputs(["link.csv"], base_dir=str(proj),
                    manifest_path=str(outside / "a.json"))
    with pytest.raises(InputLockError, match="missing"):
        lock_inputs(["data/nope.csv"], base_dir=str(proj),
                    manifest_path=str(outside / "b.json"))
    with pytest.raises(InputLockError, match="regular file"):
        lock_inputs(["data"], base_dir=str(proj),
                    manifest_path=str(outside / "c.json"))
    with pytest.raises(InputLockError, match="locked input"):
        lock_inputs(["data/orders.csv"], base_dir=str(proj),
                    manifest_path=str(proj / "data" / "orders.csv"))
    with pytest.raises(InputLockError, match="twice"):
        lock_inputs(["data/orders.csv", "./data/orders.csv"],
                    base_dir=str(proj),
                    manifest_path=str(outside / "d.json"))


def test_lock_inside_project_warns(project):
    proj, _outside = project
    locked = lock_inputs(
        ["data/orders.csv"], base_dir=str(proj),
        manifest_path=str(proj / "lock.json"))
    assert any("inside the project" in w
               for w in locked["warnings"])


# --- claim validation --------------------------------------------

@pytest.mark.parametrize("lock,match", [
    (None, "present but null"),
    ({"manifest": "x.json", "manifest_env": "Y",
      "manifest_sha256": "a" * 64}, "exactly one"),
    ({"manifest_env": ENV_MANIFEST}, "manifest_sha256"),
    ({"manifest_env": ENV_MANIFEST,
      "manifest_sha256": "xyz"}, "manifest_sha256"),
    ({"manifest_env": "not a name",
      "manifest_sha256": "a" * 64}, "may not name arbitrary"),
    ({"manifest_env": ENV_MANIFEST, "manifest_sha256": "a" * 64,
      "bogus": 1}, "unknown field"),
    ({"manifest_env": ENV_MANIFEST, "manifest_sha256": "a" * 64,
      "inputs": ["/abs/orders.csv"]}, "must be relative"),
    ({"manifest_env": ENV_MANIFEST, "manifest_sha256": "a" * 64,
      "inputs": ["data/orders.csv", "./data/orders.csv"]}, "twice"),
])
def test_claim_input_lock_validation(lock, match):
    with pytest.raises(ClaimError, match=match):
        parse_claim({
            "task": "t", "claim": "c", "input_lock": lock,
            "checks": [{"type": "file", "path": "report.txt"}]})


def test_included_claim_input_lock_rejected(project):
    proj, outside = project
    locked = _lock(proj, outside)
    suite = proj / "suite.claim.json"
    suite.write_text(json.dumps({
        "task": "suite", "claim": "c",
        "input_lock": {"manifest_env": ENV_MANIFEST,
                       "manifest_sha256":
                           locked["manifest_sha256"],
                       "inputs": ["data/orders.csv"]},
        "checks": [{"type": "file", "path": "report.txt"}]}))
    root = proj / "claim.json"
    root.write_text(json.dumps({
        "task": "root", "claim": "c",
        "include": ["suite.claim.json"], "checks": []}))
    with pytest.raises(ClaimError, match="not merged"):
        load_claim(str(root))


def test_mcp_fallback_refuses_input_lock():
    from showproof.mcp import _builtin_verify
    out = _builtin_verify({
        "task": "t", "claim": "c",
        "input_lock": {"manifest_env": ENV_MANIFEST,
                       "manifest_sha256": "a" * 64},
        "checks": [{"type": "file", "path": "report.txt"}]})
    assert out["verdict"] == "FAIL"
    assert "input_lock" in out["checks"][0]["detail"]


# --- strength credit: extends the provided-input pin -------------

def _structural_claim(with_lock):
    claim = {
        "task": "reconcile the data",
        "claim": "totals reconciled",
        "checks": [
            {"type": "command", "name": "tool",
             "command": "python3 tool.py data/orders.csv "
                        "data/payments.json",
             "stdout_contains": "total=30.00"},
            {"type": "document", "name": "summary",
             "path": "summary.md", "contains": "total 30.00",
             "consistent_values": [{
                 "label": "total", "files": ["report.json"]}]},
        ]}
    if with_lock:
        claim["input_lock"] = {
            "manifest_env": ENV_MANIFEST,
            "manifest_sha256": "a" * 64,
            "inputs": ["data/orders.csv", "data/payments.json"]}
    return claim


def test_strength_credits_locked_inputs_as_pin():
    gaps = provided_input_gap(_structural_claim(with_lock=False))
    assert any("no sha256 pin" in g for g in gaps)
    gaps = provided_input_gap(_structural_claim(with_lock=True))
    assert not any("no sha256 pin" in g for g in gaps)


def test_watch_and_output_safety_cover_locked_paths(
        project, monkeypatch, capsys):
    from showproof.watch import watched_paths
    proj, outside = project
    locked = _lock(proj, outside)
    _env(monkeypatch, locked)
    claim = _claim(proj, locked)
    watched = watched_paths(str(proj / "claim.json"), claim)
    assert str(proj / "data" / "orders.csv") in watched
    assert locked["manifest_path"] in watched
    # A report output aimed at a locked input is refused before
    # any check runs, like evidence/claim overwrites.
    claim_path = proj / "claim.json"
    claim_path.write_text(json.dumps({
        "task": "reconcile provided seed data",
        "claim": "report total matches the seed",
        "input_lock": {"manifest_env": ENV_MANIFEST,
                       "manifest_sha256":
                           locked["manifest_sha256"],
                       "inputs": ["data/orders.csv"]},
        "checks": [{"type": "file", "name": "report",
                    "path": "report.txt",
                    "contains": "total=30"}]}))
    monkeypatch.chdir(proj)
    assert cli_main(["check", "claim.json", "--no-history",
                     "--junit", "data/orders.csv"]) == 2
    assert (proj / "data" / "orders.csv").read_text() == SEED
