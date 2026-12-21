"""Swarm3 agent 5: self-proof regen prep + clean-clone anchors.

The committed self-proof bundle is stale (receipt strength 90 vs
claim 88, /home/user paths inside) and regenerating runs the
full suite, so it needs a quiet machine. examples/self-proof/
regen.sh is the prep: staging outside the repo, contention /
dirty-tree / inside-git refusals, copy-in only after PASS +
post-checks, pin-flip list printed. These tests drive the script
through its SHOWPROOF_REGEN_* test hooks -- no full suite runs.

Anchor half: test_loop218_settle.test_anchors_preserved used to
open the gitignored junk-01 claim unguarded, failing every clean
clone; it now skips that anchor with a reason when absent (the
loop170/200/205/213/231/243/252/268/278 anchors already guarded
inline). Verified by git-archive scratch run in the swarm report.
"""
import json
import os
import subprocess

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SCRIPT = os.path.join(ROOT, "examples/self-proof/regen.sh")


def _run(tmp_path, args, env_extra=None):
    env = dict(os.environ)
    env.update({
        # Quiet machine + clean-enough tree by default; each test
        # overrides the one input it is exercising.
        "SHOWPROOF_REGEN_LOAD1": "0.10",
        "SHOWPROOF_REGEN_NPROC": "4",
        "SHOWPROOF_REGEN_MEM_KB": "8388608",
        "SHOWPROOF_REGEN_DIRTY": "",
        "SHOWPROOF_REGEN_DEST": str(tmp_path / "dest"),
    })
    env.update(env_extra or {})
    return subprocess.run(
        ["sh", SCRIPT, "--skip-collect",
         "--staging", str(tmp_path / "staging"),
         "--tmpdir", str(tmp_path / "tmp")] + args,
        capture_output=True, text=True, env=env, timeout=60)


def test_dry_run_prints_exact_command_and_touches_nothing(tmp_path):
    proc = _run(tmp_path, ["--dry-run", "--force"])
    assert proc.returncode == 0, proc.stderr
    assert "python3 -m showproof check" in proc.stdout
    assert "--bundle" in proc.stdout
    assert "dry run only" in proc.stdout
    assert not (tmp_path / "dest").exists()


def test_contended_machine_refused_without_force(tmp_path):
    proc = _run(tmp_path, ["--dry-run"], {
        "SHOWPROOF_REGEN_LOAD1": "9.99"})
    assert proc.returncode == 1
    assert "contended" in proc.stderr
    proc = _run(tmp_path, ["--dry-run"], {
        "SHOWPROOF_REGEN_MEM_KB": "262144"})
    assert proc.returncode == 1
    assert "contended" in proc.stderr
    # --force is the explicit override.
    proc = _run(tmp_path, ["--dry-run", "--force"], {
        "SHOWPROOF_REGEN_LOAD1": "9.99"})
    assert proc.returncode == 0, proc.stderr


def test_dirty_tree_refused_without_force(tmp_path):
    proc = _run(tmp_path, ["--dry-run"], {
        "SHOWPROOF_REGEN_DIRTY": " M src/showproof/checks.py"})
    assert proc.returncode == 1
    assert "dirty tree" in proc.stderr


def test_staging_or_tmpdir_inside_repo_refused(tmp_path):
    env = {"SHOWPROOF_REGEN_DEST": str(tmp_path / "dest")}
    for flag in ("--staging", "--tmpdir"):
        proc = subprocess.run(
            ["sh", SCRIPT, "--skip-collect", "--dry-run", "--force",
             flag, os.path.join(ROOT, "examples/self-proof/x")],
            capture_output=True, text=True,
            env={**os.environ, **env,
                 "SHOWPROOF_REGEN_LOAD1": "0.10",
                 "SHOWPROOF_REGEN_NPROC": "4",
                 "SHOWPROOF_REGEN_MEM_KB": "8388608"},
            timeout=60)
        assert proc.returncode == 1, flag
        assert "inside a git repo" in proc.stderr, flag


def _fake_bundle_cmd(receipt, extra=""):
    body = (
        "mkdir -p \"$1/evidence\"; "
        "printf '<html>ok</html>' > \"$1/index.html\"; "
        "printf '# receipt' > \"$1/receipt.md\"; "
        "printf 'frame' > \"$1/frame-final.jpg\"; "
        "cat > \"$1/receipt.json\" <<'JSON'\n"
        + json.dumps(receipt) + "\nJSON\n" + extra)
    return body


def _receipt(score=90, verdict="PASS"):
    return {
        "verdict": verdict, "passed": 7, "total": 7,
        "proof_strength": {"score": score},
        "checks": [{
            "name": "full test suite passes (pytest, as CI runs it)",
            "evidence": {"stdout": "123 passed in 10s"},
        }],
    }


def test_fail_never_touches_committed_bundle(tmp_path):
    dest = tmp_path / "dest"
    dest.mkdir()
    (dest / "receipt.json").write_text("committed-original")
    proc = _run(tmp_path, ["--force"], {
        "SHOWPROOF_REGEN_CHECK_CMD": "exit 1"})
    assert proc.returncode == 1
    assert "NOT touched" in proc.stderr
    assert (dest / "receipt.json").read_text() == "committed-original"


def test_home_path_leak_refuses_copy_in(tmp_path):
    dest = tmp_path / "dest"
    dest.mkdir()
    (dest / "receipt.json").write_text("committed-original")
    proc = _run(tmp_path, ["--force"], {
        "SHOWPROOF_REGEN_CHECK_CMD": _fake_bundle_cmd(
            _receipt(),
            "printf '/home/alice/x' >> \"$1/index.html\"; ")})
    assert proc.returncode == 1
    assert "leaks /home/" in proc.stderr
    assert (dest / "receipt.json").read_text() == "committed-original"


def test_stale_strength_refuses_copy_in(tmp_path):
    proc = _run(tmp_path, ["--force"], {
        "SHOWPROOF_REGEN_CHECK_CMD": _fake_bundle_cmd(
            _receipt(score=89))})
    assert proc.returncode == 1
    assert "receipt strength 89 != claim strength 90" in proc.stderr
    assert not (tmp_path / "dest" / "receipt.json").exists()


def test_pass_copies_in_and_prints_pin_flip_list(tmp_path):
    proc = _run(tmp_path, ["--force"], {
        "SHOWPROOF_REGEN_CHECK_CMD": _fake_bundle_cmd(_receipt())})
    assert proc.returncode == 0, proc.stderr
    dest = tmp_path / "dest"
    assert json.loads(
        (dest / "receipt.json").read_text())["verdict"] == "PASS"
    assert (dest / "index.html").exists()
    assert (dest / "frame-final.jpg").exists()
    assert "post-checks ok" in proc.stdout
    assert "123 passed" in proc.stdout
    assert "PIN-FLIP LIST" in proc.stdout
    assert "test_loop200_docs.py" in proc.stdout
    assert "test_loop278_docs.py" in proc.stdout
