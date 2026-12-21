"""Loop 35: safe mode (--no-commands) for verify-dir / badge / watch.

check and fix already block command checks, screenshot chromium_path
executables, and screenshot url+path captures (blocked checks FAIL,
never PASS). verify-dir on an untrusted claims directory, badge, and
watch executed the same claims with no safe option. These tests pin
the flag on all three: nothing executes (no PWNED marker), blocked
checks FAIL honestly (exit 1; badge SVG says FAIL; watch keeps
watching and reports the block), other checks still run, and the
flag reaches shell completions (auto-derived from the parser) and
pre-commit (which wraps `check` and forwards consumer flags).
"""
import json
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

ROOT = os.path.join(os.path.dirname(__file__), "..")


def _env():
    env = dict(os.environ)
    env["PYTHONPATH"] = os.path.abspath(os.path.join(ROOT, "src"))
    env["SHOWPROOF_NO_HISTORY"] = "1"
    return env


def _cli(args, cwd):
    return subprocess.run([sys.executable, "-m", "showproof"] + args,
                          capture_output=True, text=True, cwd=cwd,
                          env=_env(), timeout=60)


def _write_claim(path, checks, task="loop35 safe mode"):
    with open(path, "w") as fh:
        json.dump({"task": task, "checks": checks}, fh)
    return str(path)


def _marker_checks(tmp_path):
    """File check that passes + command check that would touch PWNED."""
    (tmp_path / "out.txt").write_text("real output here\n")
    marker = tmp_path / "PWNED"
    return marker, [
        {"type": "file", "path": "out.txt", "contains": "real output"},
        {"type": "command", "command": f"touch {marker}"},
    ]


# ------------------------------------------------------------- verify-dir --

def test_verify_dir_no_commands_blocks_and_fails(tmp_path):
    claims = tmp_path / "claims"
    claims.mkdir()
    marker, checks = _marker_checks(claims)
    _write_claim(claims / "a.claim.json", checks)
    # A second claim whose only check is a screenshot naming a
    # claim-supplied chromium_path executable.
    evil = claims / "evil.sh"
    marker2 = claims / "PWNED2"
    evil.write_text(f"#!/bin/sh\ntouch {marker2}\n")
    evil.chmod(0o755)
    _write_claim(claims / "b.claim.json", [
        {"type": "screenshot", "url": "https://example.com",
         "path": "shot.png", "chromium_path": str(evil)}])
    proc = _cli(["verify-dir", str(claims), "--no-commands",
                 "--no-history"], tmp_path)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "blocked by --no-commands" in proc.stdout
    assert "Verdict: FAIL" in proc.stdout
    assert not marker.exists(), "command executed in safe mode!"
    assert not marker2.exists(), "chromium_path executed in safe mode!"
    assert not (claims / "shot.png").exists()


def test_verify_dir_no_commands_json_and_clean_dir_passes(tmp_path):
    claims = tmp_path / "claims"
    claims.mkdir()
    marker, checks = _marker_checks(claims)
    _write_claim(claims / "a.claim.json", checks)
    proc = _cli(["verify-dir", str(claims), "--no-commands", "--json",
                 "--no-history"], tmp_path)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    payload = json.loads(proc.stdout)
    command = [c for c in payload["checks"] if c["type"] == "command"][0]
    assert command["status"] == "fail"
    assert "blocked by --no-commands" in command["detail"]
    assert command["evidence"]["executed"] is False
    assert not marker.exists()
    # Safe mode changes nothing when nothing is blockable.
    _write_claim(claims / "a.claim.json", checks[:1])
    proc = _cli(["verify-dir", str(claims), "--no-commands",
                 "--no-history"], tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "Verdict: PASS" in proc.stdout


def test_verify_dir_without_flag_still_executes(tmp_path):
    # Control: the same directory really runs (and passes) without
    # the flag, so the tests above prove the block.
    claims = tmp_path / "claims"
    claims.mkdir()
    marker, checks = _marker_checks(claims)
    _write_claim(claims / "a.claim.json", checks)
    proc = _cli(["verify-dir", str(claims), "--no-history"], tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert marker.exists()


# ------------------------------------------------------------------ badge --

def test_badge_no_commands_fails_not_passes(tmp_path):
    marker, checks = _marker_checks(tmp_path)
    claim = _write_claim(tmp_path / "claim.json", checks)
    badge = tmp_path / "badge.svg"
    proc = _cli(["badge", claim, "-o", str(badge), "--no-commands",
                 "--no-history"], tmp_path)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "Badge: FAIL 1/2" in proc.stdout
    svg = badge.read_text()
    assert "FAIL 1/2" in svg
    assert "PASS" not in svg
    assert not marker.exists(), "command executed in safe mode!"


def test_badge_no_commands_stdout_and_exit_zero(tmp_path):
    marker, checks = _marker_checks(tmp_path)
    claim = _write_claim(tmp_path / "claim.json", checks)
    # --exit-zero keeps its meaning (badge-update CI): exit 0, but
    # the badge itself still honestly says FAIL.
    proc = _cli(["badge", claim, "--no-commands", "--exit-zero",
                 "--no-history"], tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "FAIL 1/2" in proc.stdout
    assert "PASS" not in proc.stdout
    assert not marker.exists()


def test_badge_no_commands_clean_claim_still_passes(tmp_path):
    _marker, checks = _marker_checks(tmp_path)
    claim = _write_claim(tmp_path / "claim.json", checks[:1])
    proc = _cli(["badge", claim, "--no-commands", "--no-history"],
                tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "PASS 1/1" in proc.stdout


# ------------------------------------------------------------------ watch --

def test_watch_no_commands_blocks_reports_and_keeps_watching(tmp_path):
    marker, checks = _marker_checks(tmp_path)
    claim = _write_claim(tmp_path / "claim.json", checks)
    proc = subprocess.Popen(
        [sys.executable, "-m", "showproof", "watch", claim,
         "--interval", "0.2", "--no-commands", "--no-history"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        cwd=tmp_path, env=_env())
    try:
        time.sleep(1.5)
        # Still watching (a blocked verdict is a FAIL to report,
        # not a reason to exit), and nothing executed.
        assert proc.poll() is None, "watch exited on a blocked check"
        assert not marker.exists(), "command executed in safe mode!"
        # Touch the evidence: the re-run must report the block again
        # (verdict change FAIL 1/2 -> FAIL 0/2 once the file check
        # also fails), still without executing.
        (tmp_path / "out.txt").write_text("changed, needle gone\n")
        time.sleep(1.5)
        assert proc.poll() is None
        assert not marker.exists()
    finally:
        proc.send_signal(2)  # SIGINT, like Ctrl-C
        out, _ = proc.communicate(timeout=10)
    assert proc.returncode == 0, (proc.returncode, out)  # Ctrl-C exit
    assert "Watching" in out and "--no-commands safe mode" in out, out
    assert "blocked by --no-commands" in out, out
    assert "Verdict: FAIL" in out, out
    assert "Verdict: PASS" not in out, out
    assert out.count("Verdict: FAIL") >= 2, out  # initial + re-run
    assert "Stopped watching." in out, out
    assert not marker.exists()


# ------------------------------------------- help / completions / hooks --

def test_help_and_completions_carry_the_flag(tmp_path):
    for command in ("verify-dir", "badge", "watch"):
        proc = _cli([command, "--help"], tmp_path)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert "--no-commands" in proc.stdout, command
        assert "blocked" in proc.stdout, command
    # Completions are generated from the parser, so the new flags
    # must appear under their own subcommands in every shell.
    for shell in ("bash", "zsh", "fish"):
        proc = _cli(["completions", shell], tmp_path)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert proc.stdout.count("--no-commands") >= 5, shell


def test_precommit_forwards_no_commands(tmp_path, capsys):
    # pre-commit wraps `check` (not verify-dir/badge/watch); consumer
    # args are forwarded, so args: [--no-commands] must block there.
    from showproof.precommit import main as precommit_main
    marker, checks = _marker_checks(tmp_path)
    claim = _write_claim(tmp_path / "claim.json", checks)
    code = precommit_main(["--no-commands", claim])
    out = capsys.readouterr().out
    assert code == 1, out
    assert "blocked by --no-commands" in out
    assert not marker.exists(), "command executed via pre-commit!"
