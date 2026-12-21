"""Loop 8 parallel adversarial: --jobs races, shared evidence,
ordering, determinism.

Bugs pinned here:
- sequential multi-check bundles overwrote same-basename evidence
  (parallel mode had per-check subdirs, sequential did not), and
  evidence paths changed with --jobs;
- verify-dir claims sharing one bundle overwrote each other;
- screenshot captures / video frames without a bundle shared one
  fixed filename across checks;
- parallel Chromium captures shared the default profile lock;
- visual probe/header caches raced clear-on-overflow (KeyError);
- decode-cache byte accounting double-counted parallel stores;
- Ctrl-C in parallel mode waited out command timeouts and left
  command trees running;
- unbounded jobs in the Python API (thread bomb), claim mutation
  mid-run, git index.lock contention / bundle-root clean exclusion.

Plain-assert test_* functions, runnable under pytest or directly:
    python3 tests/test_loop8_parallel.py
"""
import json
import os
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import threading
import time
import zlib
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import showproof  # noqa: E402
from showproof import checks as checks_mod  # noqa: E402
from showproof import visual  # noqa: E402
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


def _two_shots(d):
    checks = []
    for i, rgb in enumerate([(255, 0, 0), (0, 0, 255)]):
        sub = os.path.join(d, f"dir{i}")
        os.makedirs(sub)
        with open(os.path.join(sub, "shot.png"), "wb") as fh:
            fh.write(_png(rgb))
        checks.append({"type": "image", "path": f"dir{i}/shot.png"})
    claim = parse_claim({"task": "shots", "checks": checks})
    claim.base_dir = d
    return claim


def test_bundle_evidence_same_sequential_and_parallel():
    with tempfile.TemporaryDirectory() as d:
        claim = _two_shots(d)
        layouts = []
        for jobs in (1, 2):
            bundle = os.path.join(d, f"bundle{jobs}")
            results = showproof.run_checks(
                claim, bundle_dir=bundle, jobs=jobs)
            assert all(r.passed for r in results), \
                [r.failures for r in results]
            copies = [r.evidence["bundle_copy"] for r in results]
            assert copies[0] != copies[1], copies
            for i, copy in enumerate(copies):
                with open(copy, "rb") as fh:
                    got = fh.read()
                with open(os.path.join(d, f"dir{i}", "shot.png"),
                          "rb") as fh:
                    assert got == fh.read(), (jobs, i)
            layouts.append([os.path.relpath(c, bundle) for c in copies])
        # Determinism: --jobs must not change evidence paths.
        assert layouts[0] == layouts[1], layouts


def test_single_check_bundle_stays_at_root():
    with tempfile.TemporaryDirectory() as d:
        with open(os.path.join(d, "shot.png"), "wb") as fh:
            fh.write(_png((0, 255, 0)))
        claim = parse_claim({"task": "one", "checks": [
            {"type": "image", "path": "shot.png"}]})
        claim.base_dir = d
        bundle = os.path.join(d, "bundle")
        (result,) = showproof.run_checks(claim, bundle_dir=bundle,
                                         jobs=4)
        assert result.passed, result.failures
        assert os.path.dirname(result.evidence["bundle_copy"]) == bundle


def test_verify_dir_bundle_claims_do_not_overwrite_each_other():
    with tempfile.TemporaryDirectory() as d:
        for i, rgb in enumerate([(255, 0, 0), (0, 0, 255)]):
            with open(os.path.join(d, f"shot{i}.png"), "wb") as fh:
                fh.write(_png(rgb))
            claim = {"task": f"claim {i}", "checks": [
                {"type": "image", "path": f"shot{i}.png"},
                {"type": "image", "path": f"shot{i}.png"}]}
            with open(os.path.join(d, f"c{i}.claim.json"), "w") as fh:
                json.dump(claim, fh)
        bundle = os.path.join(d, "bundle")
        env = dict(os.environ, PYTHONPATH=os.path.join(
            os.path.dirname(__file__), "..", "src"))
        proc = subprocess.run(
            [sys.executable, "-m", "showproof.cli", "verify-dir", d,
             "--bundle", bundle, "--jobs", "2", "--json",
             "--no-history"],
            capture_output=True, text=True, env=env)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        report = json.loads(proc.stdout)
        assert report["verdict"] == "PASS", report
        copies = [c["evidence"]["bundle_copy"]
                  for c in report["checks"]]
        assert len(set(copies)) == 4, copies
        for i in range(2):
            with open(os.path.join(d, f"shot{i}.png"), "rb") as fh:
                want = fh.read()
            for copy in copies[2 * i:2 * i + 2]:
                # --json redacts local paths: bundle_copy is
                # bundle-relative, resolved against the bundle.
                with open(os.path.join(bundle, copy), "rb") as fh:
                    assert fh.read() == want, (i, copy)
        assert os.path.isfile(os.path.join(bundle, "index.html"))


def _viewport_png(rgb, width=1280, height=800):
    """Non-blank PNG at the default claimed viewport (1280x800).

    A capture whose pixels are not the claimed viewport FAILS
    (loop16), and real Chromium honours --window-size, so the
    stand-in must too. Blocky 64px bands of `rgb`/black keep a
    full-viewport PNG cheap to build and compress, and red vs
    blue stay byte-distinct so collision detection is meaningful.
    """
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


def _fake_chromium(d):
    """Executable stand-in: copies red/blue PNG by URL, logs profile."""
    red = os.path.join(d, "red.png")
    blue = os.path.join(d, "blue.png")
    with open(red, "wb") as fh:
        fh.write(_viewport_png((255, 0, 0)))
    with open(blue, "wb") as fh:
        fh.write(_viewport_png((0, 0, 255)))
    script = os.path.join(d, "fake-chromium")
    with open(script, "w") as fh:
        fh.write(f"""#!{sys.executable}
import os, shutil, sys, time
args = sys.argv[1:]
out = next(a.split("=", 1)[1] for a in args
           if a.startswith("--screenshot="))
profile = next((a.split("=", 1)[1] for a in args
                if a.startswith("--user-data-dir=")), "")
log = os.environ.get("SHOWPROOF_TEST_PROFILE_LOG")
if log:
    with open(log, "a") as fh:
        fh.write(profile + "\\n")
time.sleep(0.2)  # overlap the parallel captures
shutil.copyfile({blue!r} if "blue" in args[-1] else {red!r}, out)
""")
    os.chmod(script, 0o755)
    return script, red, blue


def test_screenshot_captures_without_bundle_do_not_collide():
    with tempfile.TemporaryDirectory() as d:
        script, red, blue = _fake_chromium(d)
        for name in ("red.html", "blue.html"):  # file:// must exist
            with open(os.path.join(d, name), "w") as fh:
                fh.write("<h1>hi</h1>")
        claim = parse_claim({"task": "shots", "checks": [
            {"type": "screenshot", "url": f"file://{d}/red.html",
             "chromium_path": script},
            {"type": "screenshot", "url": f"file://{d}/blue.html",
             "chromium_path": script},
        ]})
        claim.base_dir = d
        for jobs in (1, 2):
            results = showproof.run_checks(claim, jobs=jobs)
            assert all(r.passed for r in results), \
                [r.failures for r in results]
            paths = [r.evidence["path"] for r in results]
            assert paths[0] != paths[1], paths
            for path, want_file in zip(paths, (red, blue)):
                with open(path, "rb") as fh:
                    got = fh.read()
                with open(want_file, "rb") as fh:
                    assert got == fh.read(), (jobs, path)


def test_chromium_captures_get_private_profiles():
    from showproof.screenshot import capture_url
    with tempfile.TemporaryDirectory() as d:
        script, _, _ = _fake_chromium(d)
        log = os.path.join(d, "profiles.log")
        os.environ["SHOWPROOF_TEST_PROFILE_LOG"] = log
        try:
            with ThreadPoolExecutor(max_workers=4) as pool:
                results = list(pool.map(
                    lambda i: capture_url(
                        "file:///red.html",
                        os.path.join(d, f"out{i}.png"),
                        chromium_path=script),
                    range(4)))
        finally:
            del os.environ["SHOWPROOF_TEST_PROFILE_LOG"]
        assert all(r["ok"] for r in results), results
        with open(log) as fh:
            profiles = [line.strip() for line in fh if line.strip()]
        assert len(profiles) == 4 and len(set(profiles)) == 4, profiles
        assert all(p and not os.path.exists(p) for p in profiles)


def test_video_frames_without_bundle_do_not_collide():
    if not shutil.which("ffmpeg"):
        return
    with tempfile.TemporaryDirectory() as d:
        # Same stem, same directory: frame-<stem>.jpg used to be one
        # shared file for both checks (and their quarter samples).
        for name in ("clip.mp4", "clip.mov"):
            proc = subprocess.run(
                ["ffmpeg", "-v", "error", "-y", "-f", "lavfi",
                 "-i", "testsrc=size=64x64:rate=5:duration=2",
                 os.path.join(d, name)],
                capture_output=True, text=True)
            assert proc.returncode == 0, proc.stderr
        claim = parse_claim({"task": "clips", "checks": [
            {"type": "video", "path": "clip.mp4"},
            {"type": "video", "path": "clip.mov"},
        ]})
        claim.base_dir = d
        seen = []
        for jobs in (1, 2):
            results = showproof.run_checks(claim, jobs=jobs)
            assert all(r.passed for r in results), \
                [r.failures for r in results]
            frames = [r.evidence["frame"] for r in results]
            assert frames[0] != frames[1], frames
            assert all(os.path.isfile(f) for f in frames)
            seen.append(frames)
        assert seen[0] == seen[1], seen


def test_visual_caches_survive_parallel_overflow():
    # >128 distinct files force clear-on-overflow while other
    # threads read the cache: unlocked, that raised KeyError.
    with tempfile.TemporaryDirectory() as d:
        paths = []
        for i in range(200):
            path = os.path.join(d, f"img{i}.png")
            with open(path, "wb") as fh:
                fh.write(_png((i % 256, 128, 64)))
            paths.append(path)
        with visual._CACHE_LOCK:
            visual._PROBE_CACHE.clear()
            visual._HEADER_CACHE.clear()
        with ThreadPoolExecutor(max_workers=16) as pool:
            dims = list(pool.map(visual.image_dimensions, paths * 2))
            assert all(x and x["width"] == 8 for x in dims)
            if shutil.which("ffprobe"):
                probes = list(pool.map(visual.probe_media, paths * 2))
                assert all(p["ok"] and p["width"] == 8 for p in probes)


def test_decode_cache_accounting_under_parallel_stores():
    if not shutil.which("ffmpeg"):
        return
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "shot.png")
        with open(path, "wb") as fh:
            fh.write(_png((255, 0, 0), 32))
        with visual._DECODE_LOCK:
            visual._DECODE_CACHE.clear()
            visual._DECODE_CACHE_BYTES = 0
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(
                lambda _: visual.decode_image_frames(path), range(16)))
        assert all(r["ok"] for r in results)
        with visual._DECODE_LOCK:
            actual = sum(len(rgba)
                         for entry in visual._DECODE_CACHE.values()
                         for _, _, rgba in entry.get("frames") or [])
            assert visual._DECODE_CACHE_BYTES == actual, (
                visual._DECODE_CACHE_BYTES, actual)


def test_ctrl_c_terminates_parallel_command_trees():
    if os.name != "posix":
        return
    with tempfile.TemporaryDirectory() as d:
        checks = []
        for i in range(2):
            pid_file = os.path.join(d, f"pid{i}")
            checks.append({
                "type": "command", "name": f"sleeper-{i}",
                "command": [sys.executable, "-c",
                            "import os,time;"
                            f"open({pid_file!r},'w').write(str(os.getpid()));"
                            "time.sleep(60)"],
                "timeout": 120})
        claim = parse_claim({"task": "interrupt", "checks": checks})
        claim.base_dir = d
        timer = threading.Timer(
            1.0, lambda: os.kill(os.getpid(), signal.SIGINT))
        started = time.perf_counter()
        timer.start()
        try:
            showproof.run_checks(claim, jobs=2)
            raise AssertionError("KeyboardInterrupt not raised")
        except KeyboardInterrupt:
            pass
        finally:
            timer.cancel()
        elapsed = time.perf_counter() - started
        assert elapsed < 20, elapsed  # not the 60s sleep / 120s timeout
        for i in range(2):
            with open(os.path.join(d, f"pid{i}")) as fh:
                pid = int(fh.read())
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                continue
            raise AssertionError(f"command process {pid} still alive")


def test_jobs_capped_at_64_workers():
    claim = parse_claim({"task": "many", "checks": [
        {"type": "file", "path": f"missing{i}.txt"}
        for i in range(100)]})
    recorded = {}
    real_pool = checks_mod.ThreadPoolExecutor

    def recording_pool(*args, **kwargs):
        recorded.update(kwargs)
        return real_pool(*args, **kwargs)

    checks_mod.ThreadPoolExecutor = recording_pool
    try:
        results = showproof.run_checks(claim, jobs=100000)
    finally:
        checks_mod.ThreadPoolExecutor = real_pool
    assert len(results) == 100
    assert recorded.get("max_workers") == 64, recorded


def test_claim_mutation_mid_run_does_not_change_verdict():
    with tempfile.TemporaryDirectory() as d:
        with open(os.path.join(d, "real.txt"), "w") as fh:
            fh.write("evidence")
        claim = parse_claim({"task": "snapshot", "checks": [
            {"type": "command",
             "command": [sys.executable, "-c",
                         "import time; time.sleep(0.5)"]},
            {"type": "file", "path": "real.txt"},
        ]})
        claim.base_dir = d

        def mutate():
            time.sleep(0.1)
            claim.checks[1]["path"] = "missing.txt"

        thread = threading.Thread(target=mutate)
        thread.start()
        results = showproof.run_checks(claim)  # sequential
        thread.join()
        assert [r.passed for r in results] == [True, True], \
            [r.failures for r in results]


def test_parallel_results_match_sequential_exactly():
    with tempfile.TemporaryDirectory() as d:
        with open(os.path.join(d, "out.txt"), "w") as fh:
            fh.write("real evidence")
        claim = parse_claim({"task": "mixed", "checks": [
            {"type": "command", "name": "slow",
             "command": [sys.executable, "-c",
                         "import time; time.sleep(0.3); print('ok')"],
             "stdout_contains": "ok"},
            {"type": "file", "name": "missing", "path": "missing.txt"},
            {"type": "text", "name": "text", "path": "out.txt",
             "contains": "evidence"},
            {"type": "command", "name": "fast-fail",
             "command": [sys.executable, "-c",
                         "import sys; sys.exit(3)"]},
        ]})
        claim.base_dir = d

        def shape(results):
            return [(r.name, r.passed, list(r.failures))
                    for r in results]

        sequential = shape(showproof.run_checks(claim))
        for _ in range(3):
            assert shape(showproof.run_checks(claim, jobs=4)) == \
                sequential


def test_parallel_git_checks_and_bundle_root_exclusion():
    if not shutil.which("git"):
        return
    with tempfile.TemporaryDirectory() as d:
        def git(*args):
            proc = subprocess.run(["git", "-C", d, *args],
                                  capture_output=True, text=True)
            assert proc.returncode == 0, proc.stderr
        git("init", "-q")
        git("config", "user.email", "test@example.com")
        git("config", "user.name", "Test")
        with open(os.path.join(d, "tracked.txt"), "w") as fh:
            fh.write("committed\n")
        with open(os.path.join(d, "shot.png"), "wb") as fh:
            fh.write(_png((0, 255, 0)))
        git("add", "tracked.txt", "shot.png")
        git("commit", "-qm", "init")
        # A previous run's bundle inside the repo: untracked, but
        # showproof's own output -- clean:true must still pass, in
        # sequential mode too (per-check subdirs) and with the
        # aggregate files at the bundle root.
        bundle = os.path.join(d, "bundle")
        os.makedirs(os.path.join(bundle, "evidence"))
        with open(os.path.join(bundle, "index.html"), "w") as fh:
            fh.write("old receipt")
        checks = [{"type": "git", "path": ".", "clean": True},
                  {"type": "image", "path": "shot.png"}]
        checks += [{"type": "git", "path": ".", "clean": True}
                   for _ in range(6)]
        claim = parse_claim({"task": "repo", "checks": checks})
        claim.base_dir = d
        claim_path = os.path.join(d, "repo.claim.json")
        with open(claim_path, "w") as fh:
            json.dump({"task": "repo", "checks": checks}, fh)
        claim.source_path = claim_path
        for jobs in (1, 8):
            results = showproof.run_checks(
                claim, bundle_dir=bundle, jobs=jobs)
            assert all(r.passed for r in results), \
                (jobs, [r.failures for r in results])


def test_check_index_validation():
    for bad in (-1, True, "0", 1.5):
        try:
            checks_mod.run_check({"type": "file", "path": "x"},
                                 check_index=bad)
        except ValueError:
            continue
        raise AssertionError(f"check_index={bad!r} should raise")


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
