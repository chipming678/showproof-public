"""Tests for safe mode: `check --no-commands` and `check --dry-run`.

--no-commands must never execute a command check, and the blocked
check must FAIL (not skip) so an untrusted claim cannot PASS.
--dry-run must print the checks and execute/write nothing at all:
no commands, no URL fetches, no bundle, no history, no verdict.

Run: pytest tests/test_safe_mode.py  OR  python3 tests/test_safe_mode.py
"""
import json
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_check, run_checks
from showproof.claim import load_claim

ROOT = os.path.join(os.path.dirname(__file__), "..")


def _cli(args, cwd):
    env = dict(os.environ)
    env["PYTHONPATH"] = os.path.abspath(os.path.join(ROOT, "src"))
    return subprocess.run([sys.executable, "-m", "showproof"] + args,
                          capture_output=True, text=True, cwd=cwd, env=env,
                          timeout=60)


def _write_claim(tmp, checks, task="safe mode test"):
    path = os.path.join(tmp, "claim.json")
    with open(path, "w") as fh:
        json.dump({"task": task, "checks": checks}, fh)
    return path


def _marker_claim(tmp):
    """Claim whose command check would create PWNED if executed."""
    marker = os.path.join(tmp, "PWNED")
    with open(os.path.join(tmp, "out.txt"), "w") as fh:
        fh.write("real output here\n")
    claim = _write_claim(tmp, [
        {"type": "file", "path": "out.txt", "contains": "real output"},
        {"type": "command", "command": f"touch {marker}"},
    ])
    return claim, marker


# ------------------------------------------------------------ engine ---

def test_no_commands_blocks_and_fails_not_skips():
    with tempfile.TemporaryDirectory() as tmp:
        marker = os.path.join(tmp, "PWNED")
        result = run_check(
            {"type": "command", "command": f"touch {marker}"},
            base_dir=tmp, no_commands=True)
        assert result.passed is False
        assert any("blocked by --no-commands" in f
                   for f in result.failures), result.failures
        assert result.evidence["executed"] is False
        assert result.evidence["blocked"] is True
        assert not os.path.exists(marker), "command executed in safe mode!"


def test_no_commands_other_checks_still_run():
    with tempfile.TemporaryDirectory() as tmp:
        with open(os.path.join(tmp, "out.txt"), "w") as fh:
            fh.write("real output here\n")
        claim = load_claim(_write_claim(tmp, [
            {"type": "file", "path": "out.txt", "contains": "real output"},
            {"type": "command", "command": "touch PWNED"},
        ]))
        results = run_checks(claim, no_commands=True)
        assert results[0].passed is True          # file check still ran
        assert results[1].passed is False         # command blocked
        assert not all(r.passed for r in results)  # claim cannot PASS
        assert not os.path.exists(os.path.join(tmp, "PWNED"))


def test_no_commands_without_command_checks_passes():
    with tempfile.TemporaryDirectory() as tmp:
        claim_path, _marker = _marker_claim(tmp)
        # Same claim minus the command check: safe mode changes nothing.
        claim_path = _write_claim(tmp, [
            {"type": "file", "path": "out.txt", "contains": "real output"},
        ])
        proc = _cli(["check", claim_path, "--no-commands", "--no-history"],
                    tmp)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert "Verdict: PASS" in proc.stdout


# ---------------------------------------------------------------- CLI ---

def test_cli_no_commands_exit_1_and_no_execution():
    with tempfile.TemporaryDirectory() as tmp:
        claim_path, marker = _marker_claim(tmp)
        proc = _cli(["check", claim_path, "--no-commands", "--no-history"],
                    tmp)
        assert proc.returncode == 1, proc.stdout + proc.stderr
        assert "[FAIL]" in proc.stdout
        assert "blocked by --no-commands" in proc.stdout
        assert "Verdict: FAIL" in proc.stdout
        assert not os.path.exists(marker), "command executed in safe mode!"


def test_cli_no_commands_json_evidence():
    with tempfile.TemporaryDirectory() as tmp:
        claim_path, marker = _marker_claim(tmp)
        proc = _cli(["check", claim_path, "--no-commands", "--json",
                     "--no-history"], tmp)
        assert proc.returncode == 1, proc.stdout + proc.stderr
        payload = json.loads(proc.stdout)
        command = [c for c in payload["checks"]
                   if c["type"] == "command"][0]
        assert command["status"] == "fail"
        assert "blocked by --no-commands" in command["detail"]
        assert command["evidence"]["executed"] is False
        assert not os.path.exists(marker)


def test_cli_without_flag_command_still_executes():
    # Control: the same claim really does run (and pass) without the
    # flag, so the safe-mode tests above are proving the block.
    with tempfile.TemporaryDirectory() as tmp:
        claim_path, marker = _marker_claim(tmp)
        proc = _cli(["check", claim_path, "--no-history"], tmp)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert os.path.exists(marker)


# ------------------------------------------------------------- dry-run ---

def test_dry_run_prints_checks_and_executes_nothing():
    with tempfile.TemporaryDirectory() as tmp:
        marker = os.path.join(tmp, "PWNED")
        claim_path = _write_claim(tmp, [
            {"type": "file", "path": "missing.txt"},
            {"type": "command", "command": f"touch {marker}"},
            # Would FAIL if fetched; dry-run must not fetch it.
            {"type": "url", "url": "http://127.0.0.1:9/nope",
             "contains": "hello"},
        ])
        proc = _cli(["check", claim_path, "--dry-run"], tmp)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert "Dry run" in proc.stdout
        assert "nothing executed" in proc.stdout
        assert "[file]" in proc.stdout
        assert "[command]" in proc.stdout
        assert "[url]" in proc.stdout
        assert "touch" in proc.stdout
        assert "Verdict: PASS" not in proc.stdout
        assert not os.path.exists(marker), "dry-run executed a command!"
        # No history written either.
        assert not os.path.exists(os.path.join(tmp, ".showproof"))


def test_dry_run_json_is_machine_readable_and_verdictless():
    with tempfile.TemporaryDirectory() as tmp:
        claim_path, marker = _marker_claim(tmp)
        proc = _cli(["check", claim_path, "--dry-run", "--json"], tmp)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        payload = json.loads(proc.stdout)
        assert payload["dry_run"] is True
        assert payload["executed"] is False
        assert payload["verdict"] is None
        assert [c["type"] for c in payload["checks"]] == ["file", "command"]
        assert not os.path.exists(marker)


def test_dry_run_with_no_commands_marks_blocked():
    with tempfile.TemporaryDirectory() as tmp:
        claim_path, marker = _marker_claim(tmp)
        proc = _cli(["check", claim_path, "--dry-run", "--no-commands"],
                    tmp)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert "blocked by --no-commands" in proc.stdout
        proc = _cli(["check", claim_path, "--dry-run", "--no-commands",
                     "--json"], tmp)
        payload = json.loads(proc.stdout)
        blocked = [c for c in payload["checks"]
                   if c["blocked_by_no_commands"]]
        assert [c["type"] for c in blocked] == ["command"]
        assert not os.path.exists(marker)


def test_dry_run_rejects_writers_and_writes_nothing():
    with tempfile.TemporaryDirectory() as tmp:
        claim_path, marker = _marker_claim(tmp)
        bundle = os.path.join(tmp, "evidence")
        proc = _cli(["check", claim_path, "--dry-run", "--bundle", bundle],
                    tmp)
        assert proc.returncode == 2, proc.stdout + proc.stderr
        assert "--dry-run" in proc.stderr
        assert not os.path.exists(bundle)
        assert not os.path.exists(marker)


def test_dry_run_missing_claim_is_error():
    with tempfile.TemporaryDirectory() as tmp:
        proc = _cli(["check", os.path.join(tmp, "missing.json"),
                     "--dry-run"], tmp)
        assert proc.returncode == 2, proc.stdout + proc.stderr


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
