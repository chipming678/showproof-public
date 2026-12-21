"""Parallel check execution (--jobs) + per-check timing.

Plain-assert test_* functions, runnable under pytest or directly:
    python3 tests/test_parallel.py
"""
import json
import os
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import showproof  # noqa: E402
from showproof.claim import parse_claim  # noqa: E402


def _sleep_claim(sleeps, base_dir="."):
    checks = [{
        "type": "command",
        "name": f"sleep-{i}",
        "command": [sys.executable, "-c",
                    f"import time; time.sleep({seconds}); print({i})"],
        "stdout_contains": str(i),
    } for i, seconds in enumerate(sleeps)]
    claim = parse_claim({"task": "parallel", "checks": checks})
    claim.base_dir = base_dir
    return claim


def test_parallel_preserves_claim_order():
    # Later checks finish first; results must still be in claim order.
    claim = _sleep_claim([0.45, 0.3, 0.15, 0.0])
    results = showproof.run_checks(claim, jobs=4)
    assert [r.name for r in results] == [f"sleep-{i}" for i in range(4)]
    assert all(r.passed for r in results), [r.failures for r in results]


def test_parallel_matches_sequential_verdicts():
    with tempfile.TemporaryDirectory() as d:
        with open(os.path.join(d, "out.txt"), "w") as fh:
            fh.write("real evidence")
        claim = parse_claim({"task": "mixed", "checks": [
            {"type": "file", "path": "out.txt", "contains": "evidence"},
            {"type": "file", "path": "missing.txt"},
            {"type": "command",
             "command": [sys.executable, "-c", "print('ok')"],
             "stdout_contains": "ok"},
            {"type": "text", "path": "out.txt", "contains": "nope"},
        ]})
        claim.base_dir = d
        seq = showproof.run_checks(claim)
        par = showproof.run_checks(claim, jobs=4)
        assert [r.passed for r in seq] == [True, False, True, False]
        assert [r.passed for r in par] == [r.passed for r in seq]
        assert [r.name for r in par] == [r.name for r in seq]
        assert [bool(r.failures) for r in par] == \
               [bool(r.failures) for r in seq]


def test_parallel_is_actually_faster():
    # Load-tolerant speedup check. A single wall-clock sample flakes
    # under load: four concurrent interpreter startups contend for CPU
    # and can eat the parallel win even though the sleeps overlap.
    # Countermeasures, without weakening what is proven:
    # - longer sleeps, so fixed startup overhead is a smaller share of
    #   both timings and the ideal ratio (~0.25) sits far from the bar;
    # - best of up to 3 parallel attempts (early break on success), so
    #   a transient load spike cannot fail the test. A genuinely
    #   sequential implementation fails every attempt at ~1.0x.
    # Verdict and claim order are asserted on every attempt.
    claim = _sleep_claim([0.6, 0.6, 0.6, 0.6])
    started = time.perf_counter()
    sequential_results = showproof.run_checks(claim)  # sequential default
    sequential = time.perf_counter() - started
    assert all(r.passed for r in sequential_results)
    attempts = []
    for _ in range(3):
        started = time.perf_counter()
        results = showproof.run_checks(claim, jobs=4)
        attempts.append(time.perf_counter() - started)
        assert [r.name for r in results] == [f"sleep-{i}" for i in range(4)]
        assert all(r.passed for r in results), [r.failures for r in results]
        if attempts[-1] < sequential * 0.7:
            break
    assert min(attempts) < sequential * 0.7, (sequential, attempts)


def test_timing_recorded_per_check():
    claim = _sleep_claim([0.25, 0.0])
    results = showproof.run_checks(claim, jobs=2)
    slow, fast = results
    assert slow.duration_seconds >= 0.2, slow.duration_seconds
    assert fast.duration_seconds >= 0
    for r in results:
        assert r.evidence["duration_seconds"] == r.duration_seconds
        assert r.to_dict()["duration_seconds"] == r.duration_seconds


def test_jobs_validation():
    claim = _sleep_claim([0.0])
    for bad in (0, -1, 1.5, "4", True, None):
        try:
            showproof.run_checks(claim, jobs=bad)
        except ValueError:
            continue
        raise AssertionError(f"jobs={bad!r} should raise ValueError")
    # jobs larger than the check count is fine.
    assert showproof.run_checks(claim, jobs=99)[0].passed


def test_parallel_bundle_evidence_does_not_race():
    # Two image checks on same-basename files in different dirs: in
    # parallel mode each check gets its own bundle subdir.
    import struct
    import zlib

    def png(rgb):
        def chunk(kind, data):
            body = kind + data
            return (struct.pack(">I", len(data)) + body
                    + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF))
        raw = b"".join(b"\x00" + bytes(rgb) * 8 for _ in range(8))
        # checkerboard-ish rows so blank detection passes
        raw = b"".join(
            b"\x00" + b"".join(bytes(rgb) if (x + y) % 2 else b"\x00\x00\x00"
                               for x in range(8))
            for y in range(8))
        return (b"\x89PNG\r\n\x1a\n"
                + chunk(b"IHDR", struct.pack(">IIBBBBB", 8, 8, 8, 2, 0, 0, 0))
                + chunk(b"IDAT", zlib.compress(raw))
                + chunk(b"IEND", b""))

    with tempfile.TemporaryDirectory() as d:
        checks = []
        for i, rgb in enumerate([(255, 0, 0), (0, 0, 255)]):
            sub = os.path.join(d, f"dir{i}")
            os.makedirs(sub)
            with open(os.path.join(sub, "shot.png"), "wb") as fh:
                fh.write(png(rgb))
            checks.append({"type": "image", "path": f"dir{i}/shot.png"})
        claim = parse_claim({"task": "shots", "checks": checks})
        claim.base_dir = d
        bundle = os.path.join(d, "bundle")
        results = showproof.run_checks(claim, bundle_dir=bundle, jobs=2)
        assert all(r.passed for r in results), [r.failures for r in results]
        copies = [r.evidence.get("bundle_copy") for r in results]
        assert all(copies) and copies[0] != copies[1], copies
        assert all(os.path.isfile(c) for c in copies)


def _cli(args, cwd):
    env = dict(os.environ, PYTHONPATH=os.path.join(
        os.path.dirname(__file__), "..", "src"))
    return subprocess.run([sys.executable, "-m", "showproof.cli"] + args,
                          cwd=cwd, capture_output=True, text=True, env=env)


def test_cli_jobs_flag_and_timing_in_reports():
    with tempfile.TemporaryDirectory() as d:
        claim = {"task": "cli parallel", "checks": [
            {"type": "command", "name": f"c{i}",
             "command": [sys.executable, "-c",
                         "import time; time.sleep(0.2); print('ok')"],
             "stdout_contains": "ok"} for i in range(3)]}
        path = os.path.join(d, "claim.json")
        with open(path, "w") as fh:
            json.dump(claim, fh)
        proc = _cli(["check", path, "--jobs", "3", "--json",
                     "--no-history"], d)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        report = json.loads(proc.stdout)
        assert report["verdict"] == "PASS"
        assert [c["name"] for c in report["checks"]] == ["c0", "c1", "c2"]
        assert all(c["duration_seconds"] >= 0.15
                   for c in report["checks"]), report["checks"]
        assert all(c["evidence"]["duration_seconds"] >= 0.15
                   for c in report["checks"])
        assert report["duration_seconds"] >= 0.45  # sum of check times

        proc = _cli(["check", path, "--jobs", "3", "--no-history"], d)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert "check time" in proc.stdout and "ms)" in proc.stdout \
            or "s)" in proc.stdout

        for bad in ("0", "-2", "many"):
            proc = _cli(["check", path, "--jobs", bad, "--no-history"], d)
            assert proc.returncode == 2, (bad, proc.stdout, proc.stderr)


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items())
             if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"PASS {name}")
        except Exception as exc:
            failed += 1
            print(f"FAIL {name}: {type(exc).__name__}: {exc}")
    print(f"{len(tests) - failed}/{len(tests)} passed")
    raise SystemExit(1 if failed else 0)
