"""Round-3 input-lock bypass regressions (Dec 22).

Each test pins one bypass closed after the first lock-inputs
landing: MCP builtin ignoring an environment lock, arbitrary
manifest_env names, receipt-out symlink following, history
missing the real claim lock, writers/later claims mutating
locked inputs after verification, FIFO manifests, hash-time
mutate-restore / symlink-component swaps, partial manifest
writes, and --force chmod through a symlink.

Run: pytest tests/test_r3_input_lock_bypass_dec22.py
"""
import hashlib
import json
import os
import stat
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.claim import ClaimError, parse_claim  # noqa
from showproof.cli import main as cli_main  # noqa
from showproof.inputlock import (  # noqa
    ENV_DIGEST, ENV_MANIFEST, InputLockError, lock_inputs,
    locked_paths, verify_lock)
from showproof.mcp import _builtin_verify  # noqa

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


def _write_claim(proj, locked, checks=None, lock=None,
                 name="claim.json"):
    if lock is None:
        lock = {"manifest": "../outside/lock.json",
                "manifest_sha256": locked["manifest_sha256"],
                "inputs": ["data/orders.csv"]}
    claim = {"task": "reconcile provided seed data",
             "claim": "report total matches the seed",
             "input_lock": lock,
             "checks": checks or [{
                 "type": "file", "name": "report",
                 "path": "report.txt",
                 "contains": "total=30"}]}
    path = proj / name
    path.write_text(json.dumps(claim))
    return path


# --- MCP builtin fails closed under an environment lock --------


@pytest.mark.parametrize("var", [ENV_MANIFEST, ENV_DIGEST])
def test_mcp_builtin_fails_closed_env_lock(project, monkeypatch,
                                           var):
    proj, outside = project
    locked = _lock(proj, outside)
    monkeypatch.setenv(var, locked["manifest_path"]
                       if var == ENV_MANIFEST
                       else locked["manifest_sha256"])
    monkeypatch.chdir(proj)
    result = _builtin_verify({
        "task": "t", "claim": "c",
        "checks": [{"type": "file", "name": "report",
                    "path": "report.txt",
                    "contains": "total=30"}]})
    assert result["verdict"] == "FAIL"
    assert "environment input lock" in result["checks"][0]["detail"]


# --- manifest_env restricted, never echoed ----------------------


def test_manifest_env_arbitrary_name_rejected_not_echoed():
    with pytest.raises(ClaimError) as excinfo:
        parse_claim({
            "task": "t", "claim": "c",
            "input_lock": {
                "manifest_env": "MY_SECRET_FILE_PATH",
                "manifest_sha256": "a" * 64},
            "checks": [{"type": "file", "path": "x"}]})
    assert "MY_SECRET_FILE_PATH" not in str(excinfo.value)
    assert "may not name arbitrary" in str(excinfo.value)


def test_manifest_env_prefix_allowed_digest_reserved(
        project, monkeypatch):
    proj, outside = project
    locked = _lock(proj, outside)
    name = ENV_MANIFEST + "_TEAM_A"
    monkeypatch.setenv(name, locked["manifest_path"])
    result = verify_lock(str(proj), {
        "manifest_env": name,
        "manifest_sha256": locked["manifest_sha256"],
        "inputs": ["data/orders.csv"]})
    assert result["passed"], result["failures"]
    assert name not in json.dumps(result)
    # The digest variable may not double as the manifest path.
    with pytest.raises(ClaimError):
        parse_claim({
            "task": "t", "claim": "c",
            "input_lock": {"manifest_env": ENV_DIGEST,
                           "manifest_sha256": "a" * 64},
            "checks": [{"type": "file", "path": "x"}]})


def test_verify_lock_unvalidated_arbitrary_env_fails_closed(
        project, monkeypatch):
    proj, outside = project
    locked = _lock(proj, outside)
    monkeypatch.setenv("SOME_PRIVATE_PATH",
                       locked["manifest_path"])
    result = verify_lock(str(proj), {
        "manifest_env": "SOME_PRIVATE_PATH",
        "manifest_sha256": locked["manifest_sha256"],
        "inputs": ["data/orders.csv"]})
    assert not result["passed"]
    assert "SOME_PRIVATE_PATH" not in json.dumps(result)
    # Best-effort path collection also refuses to read it.
    assert locked["manifest_path"] not in locked_paths(
        str(proj), {"manifest_env": "SOME_PRIVATE_PATH",
                    "inputs": ["data/orders.csv"]})


# --- receipt-out no-follow ---------------------------------------


def test_receipt_out_symlink_does_not_overwrite_locked_input(
        project, monkeypatch):
    proj, outside = project
    locked = _lock(proj, outside)
    claim = _write_claim(proj, locked)
    receipt = proj / "receipt.json"
    receipt.symlink_to(proj / "data" / "orders.csv")
    monkeypatch.chdir(proj)
    assert cli_main(["check", str(claim), "--no-history",
                     "--receipt-out", str(receipt)]) == 0
    assert (proj / "data" / "orders.csv").read_text() == SEED
    assert not receipt.is_symlink()
    assert json.loads(receipt.read_text())["verdict"] == "PASS"


# --- history: real claim lock protected + recorded ---------------


def test_history_swap_onto_locked_input_skipped(
        project, monkeypatch, capsys):
    proj, outside = project
    locked = _lock(proj, outside)
    history = proj / "history.jsonl"
    history.write_text("")
    # Command check swaps the history target for a symlink onto
    # the locked seed mid-run (manifest-path lock, no env lock).
    claim = _write_claim(proj, locked, checks=[{
        "type": "command", "name": "swap",
        "command": "rm history.jsonl && "
                   "ln -s data/orders.csv history.jsonl"}])
    monkeypatch.chdir(proj)
    assert cli_main(["check", str(claim),
                     "--history-file", str(history)]) == 0
    assert (proj / "data" / "orders.csv").read_text() == SEED
    assert "history record skipped" in capsys.readouterr().err


def test_history_entry_records_real_claim_lock(
        project, monkeypatch):
    proj, outside = project
    locked = _lock(proj, outside)
    claim = _write_claim(proj, locked)
    monkeypatch.chdir(proj)
    assert cli_main(["check", str(claim)]) == 0
    entry = json.loads(
        (proj / ".showproof" / "history.jsonl")
        .read_text().strip().splitlines()[-1])
    assert entry["input_lock"]["manifest_sha256"] == \
        locked["manifest_sha256"]
    assert entry["input_lock"]["inputs"] == ["data/orders.csv"]
    assert entry["input_lock"]["status"] == "pass"
    assert ENV_MANIFEST not in json.dumps(entry["input_lock"])


# --- re-verify after writers -------------------------------------


def test_check_writer_mutating_locked_input_flips_fail(
        project, monkeypatch):
    proj, outside = project
    locked = _lock(proj, outside)
    claim = _write_claim(proj, locked)
    receipt = proj / "receipt.json"
    junit = proj / "junit.xml"
    import showproof.report as report
    real_write_junit = report.write_junit
    mutated = []

    def mutating_write_junit(claim_, results, path,
                             min_strength=None):
        if not mutated:
            mutated.append(True)
            (proj / "data" / "orders.csv").write_text(
                "id,total\n1,99\n")
        return real_write_junit(claim_, results, path,
                                min_strength=min_strength)

    monkeypatch.setattr(report, "write_junit",
                        mutating_write_junit)
    monkeypatch.chdir(proj)
    assert cli_main(["check", str(claim), "--junit", str(junit),
                     "--receipt-out", str(receipt)]) == 1
    assert json.loads(receipt.read_text())["verdict"] == "FAIL"
    assert "input-lock" in junit.read_text()
    entry = json.loads(
        (proj / ".showproof" / "history.jsonl")
        .read_text().strip().splitlines()[-1])
    assert entry["verdict"] == "FAIL"
    assert entry["input_lock"]["status"] == "fail"


def test_mcp_writer_mutating_locked_input_flips_fail(
        project, monkeypatch):
    proj, outside = project
    locked = _lock(proj, outside)
    claim = _write_claim(proj, locked)
    import showproof.report as report
    from showproof.mcp import _engine_verify
    real_write_junit = report.write_junit
    mutated = []

    def mutating_write_junit(claim_, results, path,
                             min_strength=None):
        if not mutated:
            mutated.append(True)
            (proj / "data" / "orders.csv").write_text(
                "id,total\n1,99\n")
        return real_write_junit(claim_, results, path,
                                min_strength=min_strength)

    monkeypatch.setattr(report, "write_junit",
                        mutating_write_junit)
    monkeypatch.chdir(proj)
    payload = _engine_verify({
        "claim_path": str(claim),
        "junit": str(proj / "junit.xml")})
    assert payload["verdict"] == "FAIL"


# --- verify-dir end re-verifies each lock ------------------------


def test_verify_dir_later_claim_mutating_earlier_lock_fails(
        project, monkeypatch):
    proj, outside = project
    locked = _lock(proj, outside)
    _write_claim(proj, locked, name="a-claim.json")
    (proj / "b-claim.json").write_text(json.dumps({
        "task": "later", "claim": "mutates the seed",
        "checks": [{"type": "command", "name": "mutate",
                    "command": "printf 'id,total\\n1,99\\n' "
                               "> data/orders.csv"}]}))
    monkeypatch.chdir(proj)
    assert cli_main(["verify-dir", str(proj), "--json"]) == 1
    entry = json.loads(
        (proj / ".showproof" / "history.jsonl")
        .read_text().strip().splitlines()[-2])
    # Latest record for a-claim is the corrective FAIL.
    lines = (proj / ".showproof" / "history.jsonl") \
        .read_text().strip().splitlines()
    a_entries = [json.loads(line) for line in lines
                 if "a-claim" in json.loads(line)["claim"]]
    assert a_entries[-1]["verdict"] == "FAIL"
    assert entry  # history was written at all


def test_verify_dir_writer_mutating_lock_flips_fail(
        project, monkeypatch, capsys):
    proj, outside = project
    locked = _lock(proj, outside)
    _write_claim(proj, locked, name="a-claim.json")
    import showproof.report as report
    real_write_junit = report.write_junit
    mutated = []

    def mutating_write_junit(claim_, results, path,
                             min_strength=None):
        if not mutated:
            mutated.append(True)
            (proj / "data" / "orders.csv").write_text(
                "id,total\n1,99\n")
        return real_write_junit(claim_, results, path,
                                min_strength=min_strength)

    monkeypatch.setattr(report, "write_junit",
                        mutating_write_junit)
    monkeypatch.chdir(proj)
    assert cli_main(["verify-dir", str(proj), "--json",
                     "--junit", str(proj / "junit.xml")]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["verdict"] == "FAIL"


# --- CLI prints both exports + warning; docs guidance ------------


def test_lock_inputs_cli_prints_both_exports_and_warns(
        project, monkeypatch, capsys):
    proj, outside = project
    monkeypatch.chdir(proj)
    assert cli_main(["lock-inputs", "--manifest",
                     str(outside / "lock.json"),
                     "data/orders.csv"]) == 0
    out = capsys.readouterr().out
    assert f"export {ENV_MANIFEST}=" in out
    assert f"export {ENV_DIGEST}=" in out
    assert "warning: keep BOTH exports" in out
    assert "Removing them removes an environment-only" in out


def test_docs_cover_mutate_restore_env_removal_digest():
    root = os.path.join(os.path.dirname(__file__), "..")
    reference = open(os.path.join(root, "docs", "reference.md"),
                     encoding="utf-8").read()
    assert "mutate-and-restore" in reference
    assert "removing them before `check` removes an " \
           "environment-only lock" in reference
    assert "Hold the digest where the worker cannot rewrite" \
        in reference
    assert "export SHOWPROOF_INPUT_LOCK_SHA256=" in reference


# --- hash ctime + symlink-component recheck ----------------------


def test_hash_mutate_restore_during_read_fails(project):
    proj, outside = project
    target = proj / "data" / "orders.csv"
    before = target.stat()
    real_read = os.read
    done = []

    def mutating_read(fd, n):
        chunk = real_read(fd, n)
        if chunk and not done:
            done.append(True)
            # Same bytes back, mtime restored: only ctime moves.
            target.write_text(SEED)
            os.utime(target, ns=(before.st_atime_ns,
                                 before.st_mtime_ns))
        return chunk

    os.read = mutating_read
    try:
        with pytest.raises(InputLockError, match="ctime"):
            lock_inputs(["data/orders.csv"], base_dir=str(proj),
                        manifest_path=str(outside / "lock.json"))
    finally:
        os.read = real_read


def test_hash_symlink_component_swap_during_read_fails(project):
    proj, outside = project
    real_read = os.read
    done = []

    def swapping_read(fd, n):
        chunk = real_read(fd, n)
        if chunk and not done:
            done.append(True)
            # Same real directory, reached through a symlink:
            # dev/ino/size/times all identical afterwards.
            os.rename(proj / "data", proj / "data-real")
            os.symlink(proj / "data-real", proj / "data",
                       target_is_directory=True)
        return chunk

    os.read = swapping_read
    try:
        with pytest.raises(InputLockError, match="symlink"):
            lock_inputs(["data/orders.csv"], base_dir=str(proj),
                        manifest_path=str(outside / "lock.json"))
    finally:
        os.read = real_read


# --- manifest FIFO fails, never blocks ---------------------------


@pytest.mark.skipif(not hasattr(os, "mkfifo"),
                    reason="os.mkfifo unavailable on this platform")
def test_manifest_fifo_fails_without_blocking(project):
    proj, outside = project
    fifo = outside / "lock.json"
    os.mkfifo(fifo)
    result = verify_lock(str(proj), None, environ={
        ENV_MANIFEST: str(fifo)})
    assert not result["passed"]
    assert "not a regular file" in result["failures"][0]
    # Best-effort collection must not block either.
    assert str(fifo) in locked_paths(
        str(proj), None, environ={ENV_MANIFEST: str(fifo)})


# --- partial write loop; force symlink chmod guard ---------------


def test_manifest_partial_writes_loop(project):
    proj, outside = project
    real_write = os.write

    def partial_write(fd, data):
        return real_write(fd, bytes(data[:3]))

    os.write = partial_write
    try:
        locked = _lock(proj, outside)
    finally:
        os.write = real_write
    payload = open(locked["manifest_path"], "rb").read()
    assert hashlib.sha256(payload).hexdigest() == \
        locked["manifest_sha256"]
    assert verify_lock(str(proj), None, environ={
        ENV_MANIFEST: locked["manifest_path"]})["passed"]


def test_force_relock_never_chmods_symlink_target(project):
    proj, outside = project
    victim = outside / "victim.txt"
    victim.write_text("keep me\n")
    os.chmod(victim, 0o644)
    manifest = outside / "lock.json"
    manifest.symlink_to(victim)
    locked = lock_inputs(["data/orders.csv"],
                         base_dir=str(proj),
                         manifest_path=str(manifest), force=True)
    assert victim.read_text() == "keep me\n"
    assert stat.S_IMODE(os.stat(victim).st_mode) == 0o644
    assert not manifest.is_symlink()
    assert locked["manifest_path"] == str(manifest)
