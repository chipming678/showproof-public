"""Loop 40 parallel adversarial round 2: --jobs races beyond loop 8.

Bugs pinned here:
- a sibling command swapping evidence mid-check composed a PASS
  from two versions (hash of A, bounds/copy of B): file-backed
  checks now FAIL if the source identity moves during the check;
- loudness/video-leg/motion-arc caches keyed at STORE time, so a
  file swapped during decode cached the old measurement under the
  new file's identity and fake-passed the next check;
- concurrent FIRST history appends forked the hash chain (all
  stat'ed "missing", all sealed onto genesis);
- a command registering after Ctrl-C terminated the run's trees
  hung the pool join until its own timeout;
- two concurrent runs of one claim (parallel MCP calls) generated
  identical screenshot/frame/bundle paths and overwrote each
  other's evidence mid-write;
- bundle copies truncated in place and followed planted symlinks;
- a runner raising SystemExit (or returning malformed results)
  killed the whole parallel run and every other verdict;
- CLI --jobs accepted int() spellings ("1_0", " 2", "+2",
  non-ASCII digits) that do not name the parallelism that ran;
- audio taste evidence was written into the shared evidence dict
  from a second thread, so receipt key order was scheduling noise.

Plain-assert test_* functions, runnable under pytest or directly:
    python3 tests/test_loop40_parallel.py
"""
import contextlib
import io
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import wave
import zlib

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import showproof  # noqa: E402
from showproof import checks as checks_mod  # noqa: E402
from showproof.claim import parse_claim  # noqa: E402


def _png(rgb, size=8):
    def chunk(kind, data):
        body = kind + data
        return (struct.pack(">I", len(data)) + body
                + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF))
    raw = b"".join(
        b"\x00" + b"".join(bytes(rgb) if (x + y) % 2 else b"\x00\x00\x00"
                           for x in range(size))
        for y in range(size))
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size,
                                         8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw))
            + chunk(b"IEND", b""))


def _claim(d, checks, task="t"):
    claim = parse_claim({"task": task, "checks": checks})
    claim.base_dir = d
    return claim


def test_jobs_validation_all_surfaces():
    with tempfile.TemporaryDirectory() as d:
        with open(os.path.join(d, "a.txt"), "w") as fh:
            fh.write("x")
        claim = _claim(d, [{"type": "file", "path": "a.txt"}])
        for bad in (0, -1, True, 2.0, "2", float("nan"), None):
            try:
                showproof.run_checks(claim, jobs=bad)
            except ValueError:
                continue
            raise AssertionError(f"jobs={bad!r} should raise")
        # Huge but valid API jobs is capped, not a thread bomb.
        assert showproof.run_checks(claim, jobs=10 ** 30)[0].passed
    from showproof.cli import build_parser
    parser = build_parser()
    for bad in ("0", "-1", "65", "1_0", " 2", "+2", "٢", "9" * 5000,
                "2.0", ""):
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                parser.parse_args(
                    ["check", "c.json", "--jobs", bad])
        except SystemExit as exc:
            assert exc.code == 2, (bad, exc.code)
            continue
        raise AssertionError(f"--jobs {bad!r} should be usage error")
    args = parser.parse_args(["check", "c.json", "--jobs", "64"])
    assert args.jobs == 64
    from showproof.mcp import _call
    for bad in (0, 65, True, 2.0, "2"):
        try:
            _call("showproof_check", {"claim_path": "x", "jobs": bad})
        except ValueError:
            continue
        raise AssertionError(f"MCP jobs={bad!r} should raise")


def test_fix_jobs_validation_runs_nothing():
    with tempfile.TemporaryDirectory() as d:
        marker = os.path.join(d, "ran")
        claim_path = os.path.join(d, "c.claim.json")
        with open(claim_path, "w") as fh:
            json.dump({"task": "fix", "checks": [{
                "type": "command",
                "command": [sys.executable, "-c",
                            f"open({marker!r}, 'w').write('x')"]}]}, fh)
        from showproof.fix import fix_claim
        for bad in (0, -3, True, "2"):
            try:
                fix_claim(claim_path, jobs=bad)
            except ValueError:
                continue
            raise AssertionError(f"fix jobs={bad!r} should raise")
        assert not os.path.exists(marker)


def test_crashing_runner_fails_only_its_own_check():
    orig_file = checks_mod._RUNNERS["file"]
    orig_text = checks_mod._RUNNERS["text"]

    def boom(check, base_dir, bundle_dir):
        raise SystemExit(3)

    def malformed(check, base_dir, bundle_dir):
        return ["not-a-dict"], "not-a-list"

    checks_mod._RUNNERS["file"] = boom
    checks_mod._RUNNERS["text"] = malformed
    try:
        with tempfile.TemporaryDirectory() as d:
            claim = _claim(d, [
                {"type": "file", "name": "exits", "path": "a.txt"},
                {"type": "text", "name": "malformed", "path": "a.txt"},
                {"type": "command", "name": "slow-ok",
                 "command": [sys.executable, "-c",
                             "import time; time.sleep(0.2)"]},
            ])
            started = time.perf_counter()
            results = showproof.run_checks(claim, jobs=3)
            assert time.perf_counter() - started < 10
    finally:
        checks_mod._RUNNERS["file"] = orig_file
        checks_mod._RUNNERS["text"] = orig_text
    assert [r.name for r in results] == ["exits", "malformed",
                                         "slow-ok"]
    assert [r.passed for r in results] == [False, False, True]
    assert "SystemExit" in results[0].failures[0]
    assert "malformed" in results[1].failures[0]


def test_evidence_changed_during_check_fails():
    # Simulate the parallel sibling swap deterministically: the
    # runner reads version A, then the file becomes version B
    # before the verdict is composed.
    orig = checks_mod._RUNNERS["image"]
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "shot.png")
        with open(path, "wb") as fh:
            fh.write(_png((255, 0, 0)))

        def swapping(check, base_dir, bundle_dir):
            evidence, failures = orig(check, base_dir, bundle_dir)
            with open(path, "wb") as fh:
                fh.write(_png((0, 0, 255)))
            return evidence, failures

        checks_mod._RUNNERS["image"] = swapping
        try:
            claim = _claim(d, [{"type": "image", "path": "shot.png"}])
            (result,) = showproof.run_checks(claim, jobs=2)
        finally:
            checks_mod._RUNNERS["image"] = orig
        assert not result.passed, result.failures
        assert any("changed during the check" in f
                   for f in result.failures), result.failures
        # Stable evidence still passes.
        (result,) = showproof.run_checks(claim, jobs=2)
        assert result.passed, result.failures


def test_cache_stores_reject_swapped_file_identity():
    from showproof._videofix import analyze as az
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "clip.mp4")
        with open(path, "wb") as fh:
            fh.write(b"loud-version")
        key_before = az._loudness_key(path)
        with open(path, "wb") as fh:
            fh.write(b"quiet-version!")
        az.store_loudness(path, {"input_i": "-14.0"},
                          expected_key=key_before)
        assert az.cached_loudness(path) is None
        az.store_motion_arc(path, [1.0, 2.0],
                            expected_key=key_before)
        assert az.cached_motion_arc(path) is None
        leg = {"freezes": [], "blacks": [], "scene_cuts": [],
               "motion_active_ratio": 1.0, "motion_mean": 9.0}
        az._store_video_leg(path, leg, expected_key=key_before)
        assert az.cached_video_leg(path) is None
        # Matching identity still caches.
        key_now = az._loudness_key(path)
        az.store_loudness(path, {"input_i": "-30.0"},
                          expected_key=key_now)
        assert az.cached_loudness(path)["input_i"] == "-30.0"


def test_history_concurrent_first_appends_keep_chain():
    from showproof.chain import verify_entries
    from showproof.history import append_history, read_history
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "sub", "history.jsonl")
        barrier = threading.Barrier(8)

        def write(i):
            barrier.wait()
            append_history({"task": f"t{i}", "verdict": "PASS"},
                           path=path)

        threads = [threading.Thread(target=write, args=(i,))
                   for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        entries = read_history(path=path)
        assert len(entries) == 8, entries
        verdict = verify_entries(entries)
        assert verdict["ok"], verdict


def test_verify_dir_jobs_history_chain_and_order():
    with tempfile.TemporaryDirectory() as d:
        for i in range(3):
            with open(os.path.join(d, f"f{i}.txt"), "w") as fh:
                fh.write("evidence")
            with open(os.path.join(d, f"c{i}.claim.json"), "w") as fh:
                json.dump({"task": f"claim {i}", "checks": [
                    {"type": "command", "name": f"cmd{i}",
                     "command": [sys.executable, "-c",
                                 "import time; time.sleep(0.1)"]},
                    {"type": "file", "name": f"file{i}",
                     "path": f"f{i}.txt"}]}, fh)
        history = os.path.join(d, "hist", "history.jsonl")
        env = dict(os.environ, PYTHONPATH=os.path.join(
            os.path.dirname(__file__), "..", "src"))
        proc = subprocess.run(
            [sys.executable, "-m", "showproof.cli", "verify-dir", d,
             "--jobs", "4", "--json", "--history-file", history],
            capture_output=True, text=True, env=env)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        report = json.loads(proc.stdout)
        assert report["verdict"] == "PASS", report
        names = [c["name"] for c in report["checks"]]
        assert names == [f"c{i}.claim.json: {kind}{i}"
                         for i in range(3)
                         for kind in ("cmd", "file")], names
        from showproof.chain import verify_entries
        from showproof.history import read_history
        entries = read_history(path=history)
        assert len(entries) == 3, entries
        assert verify_entries(entries)["ok"]


def test_register_after_terminate_kills_command():
    if os.name != "posix":
        return
    token = object()
    checks_mod._terminate_active_commands(token)
    try:
        started = time.perf_counter()
        result = checks_mod.run_check(
            {"type": "command",
             "command": [sys.executable, "-c",
                         "import time; time.sleep(30)"],
             "timeout": 60},
            _run_token=token)
        elapsed = time.perf_counter() - started
    finally:
        with checks_mod._ACTIVE_LOCK:
            checks_mod._DEAD_RUN_TOKENS.discard(token)
    assert elapsed < 15, elapsed  # not the 30s sleep / 60s timeout
    assert not result.passed, result.failures


def _viewport_png(rgb, width=1280, height=800):
    def chunk(kind, data):
        body = kind + data
        return (struct.pack(">I", len(data)) + body
                + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF))
    rows = {0: b"\x00" + bytes(rgb) * width,
            1: b"\x00" + b"\x00\x00\x00" * width}
    raw = b"".join(rows[(y // 64) % 2] for y in range(height))
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height,
                                         8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw))
            + chunk(b"IEND", b""))


def test_concurrent_runs_same_claim_evidence_paths():
    # Two live runs of screenshot claims sharing a base dir (the
    # parallel-MCP shape): identical generated capture paths must
    # not let one run's pixels become the other's evidence.
    with tempfile.TemporaryDirectory() as d:
        files = {}
        for name, rgb in (("red", (255, 0, 0)), ("blue", (0, 0, 255))):
            files[name] = os.path.join(d, f"{name}.png")
            with open(files[name], "wb") as fh:
                fh.write(_viewport_png(rgb))
            with open(os.path.join(d, f"{name}.html"), "w") as fh:
                fh.write("<h1>hi</h1>")
        script = os.path.join(d, "fake-chromium")
        with open(script, "w") as fh:
            fh.write(f"""#!{sys.executable}
import shutil, sys, time
args = sys.argv[1:]
out = next(a.split("=", 1)[1] for a in args
           if a.startswith("--screenshot="))
time.sleep(0.4)  # force the captures to overlap
shutil.copyfile({files['blue']!r} if "blue" in args[-1]
                else {files['red']!r}, out)
""")
        os.chmod(script, 0o755)
        claims = {
            name: _claim(d, [{"type": "screenshot",
                              "url": f"file://{d}/{name}.html",
                              "chromium_path": script}])
            for name in files}
        barrier = threading.Barrier(2)
        results = {}

        def run(name):
            barrier.wait()
            results[name] = showproof.run_checks(claims[name],
                                                 jobs=2)[0]

        threads = [threading.Thread(target=run, args=(n,))
                   for n in files]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        paths = {n: r.evidence["path"] for n, r in results.items()}
        assert paths["red"] != paths["blue"], paths
        for name, result in results.items():
            assert result.passed, (name, result.failures)
            with open(paths[name], "rb") as fh:
                got = fh.read()
            with open(files[name], "rb") as fh:
                assert got == fh.read(), name


def test_bundle_copy_atomic_and_symlink_not_followed():
    with tempfile.TemporaryDirectory() as d:
        for i, rgb in enumerate([(255, 0, 0), (0, 0, 255)]):
            with open(os.path.join(d, f"shot{i}.png"), "wb") as fh:
                fh.write(_png(rgb))
        bundle = os.path.join(d, "bundle")
        victim = os.path.join(d, "victim.txt")
        with open(victim, "w") as fh:
            fh.write("do not overwrite")
        planted = os.path.join(bundle, "check-0", "image-shot0.png")
        os.makedirs(os.path.dirname(planted))
        os.symlink(victim, planted)
        claim = _claim(d, [{"type": "image", "path": "shot0.png"},
                           {"type": "image", "path": "shot1.png"}])
        results = showproof.run_checks(claim, bundle_dir=bundle,
                                       jobs=2)
        assert all(r.passed for r in results), \
            [r.failures for r in results]
        with open(victim) as fh:
            assert fh.read() == "do not overwrite"
        copy0 = results[0].evidence["bundle_copy"]
        assert not os.path.islink(copy0)
        with open(copy0, "rb") as fh:
            assert fh.read() == _png((255, 0, 0))
        leftovers = [n for _, _, names in os.walk(bundle)
                     for n in names if n.startswith(".copy-")]
        assert not leftovers, leftovers


def test_safe_mode_jobs_blocks_without_executing():
    with tempfile.TemporaryDirectory() as d:
        with open(os.path.join(d, "a.txt"), "w") as fh:
            fh.write("evidence")
        marker = os.path.join(d, "ran")
        claim = _claim(d, [
            {"type": "command", "name": "cmd",
             "command": [sys.executable, "-c",
                         f"open({marker!r}, 'w').write('x')"]},
            {"type": "screenshot", "name": "shot",
             "url": "file:///tmp/x.html",
             "chromium_path": marker},
            {"type": "file", "name": "file", "path": "a.txt"},
        ])
        results = showproof.run_checks(claim, jobs=4,
                                       no_commands=True)
        assert [r.name for r in results] == ["cmd", "shot", "file"]
        assert [r.passed for r in results] == [False, False, True]
        assert all("blocked by --no-commands" in f
                   for r in results[:2] for f in r.failures)
        assert not os.path.exists(marker)


def test_parallel_order_and_no_stdout_interleaving():
    with tempfile.TemporaryDirectory() as d:
        checks = []
        for i in range(4):
            checks.append({
                "type": "command", "name": f"c{i}",
                "command": [sys.executable, "-c",
                            f"import time; time.sleep({0.4 - i * 0.1});"
                            f"print('marker-{i}')"],
                "stdout_contains": f"marker-{i}"})
        claim = _claim(d, checks)
        captured = io.StringIO()
        with contextlib.redirect_stdout(captured):
            results = showproof.run_checks(claim, jobs=4)
        # Command output is captured into evidence, never printed:
        # parallel progress cannot interleave into the receipt.
        assert captured.getvalue() == ""
        assert [r.name for r in results] == ["c0", "c1", "c2", "c3"]
        assert all(r.passed for r in results), \
            [r.failures for r in results]
        for i, r in enumerate(results):
            assert f"marker-{i}" in r.evidence["stdout"]
            assert all(f"marker-{j}" not in r.evidence["stdout"]
                       for j in range(4) if j != i)


def test_hanging_check_times_out_others_complete():
    with tempfile.TemporaryDirectory() as d:
        with open(os.path.join(d, "a.txt"), "w") as fh:
            fh.write("evidence")
        claim = _claim(d, [
            {"type": "command", "name": "hang",
             "command": [sys.executable, "-c",
                         "import time; time.sleep(30)"],
             "timeout": 1},
            {"type": "file", "name": "file", "path": "a.txt"},
        ])
        started = time.perf_counter()
        results = showproof.run_checks(claim, jobs=2)
        assert time.perf_counter() - started < 15
        assert [r.passed for r in results] == [False, True]
        assert "timed out" in results[0].failures[0]


def test_audio_taste_evidence_key_order_deterministic():
    if not shutil.which("ffmpeg"):
        return
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "tone.wav")
        with wave.open(path, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(8000)
            frames = b"".join(
                struct.pack("<h", int(12000 * ((i % 16) / 8 - 1)))
                for i in range(8000))
            wf.writeframes(frames)
        claim = _claim(d, [
            {"type": "audio", "path": "tone.wav",
             "min_silence_ratio": 0.0},
            {"type": "audio", "path": "tone.wav",
             "min_silence_ratio": 0.0},
        ])
        orders = []
        for _ in range(3):
            results = showproof.run_checks(claim, jobs=2)
            assert all(r.passed for r in results), \
                [r.failures for r in results]
            orders.append([list(r.evidence) for r in results])
        assert orders[0] == orders[1] == orders[2], orders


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
