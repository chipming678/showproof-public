"""Watch-mode tests: change detection, verdict-change-only printing.

Run: pytest tests/test_watch.py  OR  python3 tests/test_watch.py
"""
import json
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.claim import parse_claim
from showproof.watch import (changed_paths, snapshot, verdict_signature,
                             watch, watched_paths)


def _claim(tmp, checks):
    claim = parse_claim({"task": "t", "checks": checks})
    claim.base_dir = tmp
    return claim


def test_watched_paths_includes_claim_and_evidence():
    with tempfile.TemporaryDirectory() as tmp:
        claim = _claim(tmp, [
            {"type": "file", "path": "out.txt", "min_bytes": 1},
            {"type": "diff", "before": "a.png", "after": "b.png"},
            {"type": "command", "command": "true", "cwd": "sub"},
            {"type": "url", "url": "http://localhost:9/"},
            {"type": "file", "path": "out.txt"},  # duplicate
        ])
        paths = watched_paths(os.path.join(tmp, "claim.json"), claim)
        assert paths[0] == os.path.join(tmp, "claim.json")
        assert os.path.join(tmp, "out.txt") in paths
        assert os.path.join(tmp, "a.png") in paths
        assert os.path.join(tmp, "b.png") in paths
        assert os.path.join(tmp, "sub") in paths
        assert len(paths) == len(set(paths)) == 5


def test_snapshot_and_changed_paths():
    with tempfile.TemporaryDirectory() as tmp:
        a = os.path.join(tmp, "a.txt")
        b = os.path.join(tmp, "b.txt")
        with open(a, "w") as fh:
            fh.write("one")
        snap1 = snapshot([a, b])
        assert snap1[a] is not None and snap1[b] is None
        assert changed_paths(snap1, snapshot([a, b])) == []
        # Edit (size change), create, delete all register.
        with open(a, "w") as fh:
            fh.write("one two three")
        with open(b, "w") as fh:
            fh.write("new")
        assert changed_paths(snap1, snapshot([a, b])) == sorted([a, b])
        snap2 = snapshot([a, b])
        os.unlink(b)
        assert changed_paths(snap2, snapshot([a, b])) == [b]


def test_verdict_signature_ignores_detail_churn():
    r1 = [{"status": "pass", "detail": "age 1s"},
          {"status": "fail", "detail": "missing"}]
    r2 = [{"status": "pass", "detail": "age 99s"},
          {"status": "fail", "detail": "still missing, other words"}]
    assert verdict_signature(r1) == verdict_signature(r2)
    r3 = [{"status": "pass"}, {"status": "pass"}]
    assert verdict_signature(r3) != verdict_signature(r1)
    assert verdict_signature(r3)[0] == "PASS"
    assert verdict_signature([])[0] == "FAIL"


def _scripted_watch(tmp, verdicts):
    """Drive watch() with a fake run_once + a sleep that edits evidence.

    verdicts: list of status-lists, one per run. Between runs the fake
    sleep rewrites the evidence file so the poll sees a change.
    """
    evidence = os.path.join(tmp, "out.txt")
    with open(evidence, "w") as fh:
        fh.write("v0")
    printed = []
    state = {"run": 0, "tick": 0}

    def run_once(claim_path):
        statuses = verdicts[state["run"]]
        state["run"] += 1
        results = [{"status": s} for s in statuses]
        return {"task": "t"}, results, [claim_path, evidence], \
            f"verdict {statuses}"

    def sleep(_interval):
        state["tick"] += 1
        with open(evidence, "w") as fh:
            fh.write("v" * (state["tick"] + 1) + str(state["tick"]))

    printed_count = watch(os.path.join(tmp, "claim.json"), interval=0.01,
                          run_once=run_once, sleep=sleep,
                          emit=lambda text, c, r: printed.append(text),
                          max_runs=len(verdicts))
    return printed, printed_count


def test_watch_prints_only_verdict_changes():
    with tempfile.TemporaryDirectory() as tmp:
        # FAIL -> FAIL (same) -> PASS -> PASS (same): print twice.
        printed, count = _scripted_watch(
            tmp, [["fail"], ["fail"], ["pass"], ["pass"]])
        assert printed == ["verdict ['fail']", "verdict ['pass']"], printed
        assert count == 2
        # Partial progress FAIL 1/2 -> FAIL 2/2 is a change worth printing.
        printed, _ = _scripted_watch(
            tmp, [["pass", "fail"], ["pass", "pass"], ["pass", "pass"]])
        assert len(printed) == 2, printed


def test_watch_survives_broken_claim_and_recovers():
    with tempfile.TemporaryDirectory() as tmp:
        evidence = os.path.join(tmp, "out.txt")
        with open(evidence, "w") as fh:
            fh.write("x")
        printed = []
        state = {"run": 0, "tick": 0}

        def run_once(claim_path):
            state["run"] += 1
            if state["run"] == 2:
                raise ValueError("claim.json: invalid JSON (mid-edit)")
            return {"task": "t"}, [{"status": "pass"}], \
                [claim_path, evidence], "verdict PASS"

        def sleep(_interval):
            state["tick"] += 1
            with open(evidence, "w") as fh:
                fh.write("y" * (state["tick"] + 2))

        watch(os.path.join(tmp, "claim.json"), interval=0.01,
              run_once=run_once, sleep=sleep,
              emit=lambda text, c, r: printed.append(text), max_runs=3)
        # PASS, ERROR, PASS again: each transition printed once.
        assert len(printed) == 3, printed
        assert printed[1].startswith("ERROR:"), printed


def test_watch_rejects_bad_interval():
    try:
        watch("claim.json", interval=0, run_once=lambda p: None)
    except ValueError:
        return
    raise AssertionError("interval=0 must raise ValueError")


def test_cli_watch_missing_claim_and_bad_interval():
    src = os.path.join(os.path.dirname(__file__), "..", "src")
    env = {**os.environ, "PYTHONPATH": os.path.abspath(src)}
    for argv in (["watch", "/nonexistent/claim.json"],
                 ["watch", __file__, "--interval", "0"]):
        proc = subprocess.run([sys.executable, "-m", "showproof", *argv],
                              capture_output=True, text=True, env=env,
                              timeout=30)
        assert proc.returncode == 2, (argv, proc.stdout, proc.stderr)
        assert "error:" in proc.stderr, proc.stderr


def test_cli_watch_reruns_on_evidence_change():
    """Real CLI under timeout: FAIL first, fix evidence, PASS prints."""
    src = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
    env = {**os.environ, "PYTHONPATH": src, "SHOWPROOF_NO_HISTORY": "1"}
    with tempfile.TemporaryDirectory() as tmp:
        evidence = os.path.join(tmp, "out.txt")
        with open(evidence, "w") as fh:
            fh.write("nope")
        claim_path = os.path.join(tmp, "claim.json")
        with open(claim_path, "w") as fh:
            json.dump({"task": "watch me", "checks": [
                {"type": "file", "path": "out.txt",
                 "contains": "the real thing"}]}, fh)
        proc = subprocess.Popen(
            [sys.executable, "-m", "showproof", "watch", claim_path,
             "--interval", "0.2"],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            env=env)
        try:
            import time
            time.sleep(1.5)
            with open(evidence, "w") as fh:
                fh.write("the real thing, finally")
            out, _ = proc.communicate(timeout=6)
            raise AssertionError(f"watch exited on its own: {out}")
        except subprocess.TimeoutExpired:
            proc.send_signal(2)  # SIGINT, like Ctrl-C
            out, _ = proc.communicate(timeout=10)
        assert proc.returncode == 0, (proc.returncode, out)
        assert "Watching" in out, out
        assert "Verdict: FAIL" in out, out
        assert "Verdict: PASS" in out, out
        assert out.index("Verdict: FAIL") < out.index("Verdict: PASS"), out
        assert "Stopped watching." in out, out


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
