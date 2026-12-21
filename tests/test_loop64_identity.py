"""Loop 64: end-of-run evidence identity re-verify.

Proven problem (before the fix): a claim [file out.txt contains
"good", command rewriting out.txt to "BAD"] PASSED both checks;
the receipt sha256 described bytes that no longer existed and
only the bundle copy-hash flag hinted at it, outside the
verdict. The changed-during-check guards cover one check's own
passes, not the gap after it passes.

Fix: run_checks snapshots judged-evidence identity as each
passing file-backed check finishes (sha256 where recorded or
cheap to record, stat-only above a hash cap, absence for
exists:false) and re-verifies after all checks complete. A
mismatch flips that one check to FAIL; the rewriting command
keeps its own verdict. Touch/identical-bytes replaces pass
(content identity, not timestamps); freshness is not re-judged.
"""
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import wave
import zlib

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import checks as checks_mod  # noqa: E402
from showproof import screenshot as screenshot_mod  # noqa: E402
from showproof.checks import run_checks  # noqa: E402
from showproof.claim import parse_claim  # noqa: E402


def _claim(tmp_path, checks):
    claim = parse_claim({"task": "t", "checks": checks})
    claim.base_dir = str(tmp_path)
    return claim


def _cmd(code):
    return {"type": "command",
            "command": [sys.executable, "-c", code]}


def _rewrite(name, content):
    return _cmd(f"open({name!r}, 'w').write({content!r})")


def _png(path, invert=False, size=64):
    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))
    # Picture-like fixture (sky gradient, sun disc, ground band,
    # house block): a checkerboard here is now correctly judged
    # a test pattern by not_blank, which would mask the identity
    # failure these tests exist to pin.
    rows = []
    for y in range(size):
        pixels = []
        for x in range(size):
            if (x - size * 3 // 4) ** 2 + (y - size // 4) ** 2 \
                    < (size // 6) ** 2:
                rgb = (250, 200, 40)          # sun
            elif y >= size * 3 // 4:
                rgb = (40, 140, 60)           # ground
            elif size // 8 <= x < size // 2 \
                    and size // 2 <= y < size * 3 // 4:
                rgb = (180, 60, 50)           # house
            else:
                rgb = (60 + y * 2, 120, 220 - y)  # sky gradient
            if invert:
                rgb = tuple(255 - v for v in rgb)
            pixels.append(bytes(rgb))
        rows.append(b"\x00" + b"".join(pixels))
    data = (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size,
                                         8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"".join(rows)))
            + chunk(b"IEND", b""))
    path.write_bytes(data)
    return path


def _wav(path, seconds=1.0, rate=8000):
    frames = b"".join(
        struct.pack("<h", int(8000 * math.sin(
            2 * math.pi * 440 * i / rate)))
        for i in range(int(seconds * rate)))
    with wave.open(str(path), "wb") as fh:
        fh.setnchannels(1)
        fh.setsampwidth(2)
        fh.setframerate(rate)
        fh.writeframes(frames)
    return path


def test_later_command_rewrite_fails_judged_file_check(tmp_path):
    (tmp_path / "out.txt").write_text("good evidence here\n")
    results = run_checks(_claim(tmp_path, [
        {"type": "file", "path": "out.txt", "contains": "good"},
        _rewrite("out.txt", "BAD replaced\n"),
    ]))
    assert results[1].passed  # the command keeps its own verdict
    assert not results[0].passed
    assert "evidence changed after it was checked" in \
        results[0].failures[0]
    assert results[0].evidence["identity_reverified"] == {
        "method": "sha256", "ok": False}
    # The judged hash is still the receipt hash; final bytes differ.
    assert (tmp_path / "out.txt").read_text() == "BAD replaced\n"


def test_command_before_file_check_is_the_legitimate_flow(tmp_path):
    (tmp_path / "out.txt").write_text("stale\n")
    results = run_checks(_claim(tmp_path, [
        _rewrite("out.txt", "good evidence here\n"),
        {"type": "file", "path": "out.txt", "contains": "good"},
    ]))
    assert all(r.passed for r in results)
    assert results[1].evidence["identity_reverified"] == {
        "method": "sha256", "ok": True}


def test_second_check_judging_new_bytes_still_passes(tmp_path):
    (tmp_path / "out.txt").write_text("good\n")
    results = run_checks(_claim(tmp_path, [
        {"type": "file", "path": "out.txt", "contains": "good"},
        _rewrite("out.txt", "better\n"),
        {"type": "file", "path": "out.txt", "contains": "better"},
    ]))
    assert [r.passed for r in results] == [False, True, True]


def test_touch_and_identical_rewrite_pass(tmp_path):
    (tmp_path / "out.txt").write_text("good evidence\n")
    touch = _cmd("import os, time; "
                 "t = time.time() + 30; os.utime('out.txt', (t, t))")
    results = run_checks(_claim(tmp_path, [
        {"type": "file", "path": "out.txt", "contains": "good"},
        touch,
        _rewrite("out.txt", "good evidence\n"),  # same bytes
    ]))
    assert all(r.passed for r in results), results[0].failures


def test_same_size_rewrite_with_restored_mtime_fails(tmp_path):
    (tmp_path / "out.txt").write_text("good evidence\n")
    sneak = _cmd(
        "import os; st = os.stat('out.txt'); "
        "open('out.txt', 'w').write('bad! evidence\\n'); "
        "os.utime('out.txt', ns=(st.st_atime_ns, st.st_mtime_ns))")
    results = run_checks(_claim(tmp_path, [
        {"type": "file", "path": "out.txt", "contains": "good"},
        sneak,
    ]))
    assert not results[0].passed
    assert "sha256" in results[0].failures[0]


def test_deleted_after_check_fails(tmp_path):
    (tmp_path / "out.txt").write_text("good\n")
    results = run_checks(_claim(tmp_path, [
        {"type": "file", "path": "out.txt", "contains": "good"},
        _cmd("import os; os.unlink('out.txt')"),
    ]))
    assert not results[0].passed
    assert "no longer exists" in results[0].failures[0]


def test_exists_false_then_created_fails(tmp_path):
    results = run_checks(_claim(tmp_path, [
        {"type": "file", "path": "gone.txt", "exists": False},
        _rewrite("gone.txt", "surprise\n"),
    ]))
    assert not results[0].passed
    assert "appeared after it was checked" in results[0].failures[0]
    assert results[0].evidence["identity_reverified"] == {
        "method": "absence", "ok": False}
    # And absence that stays absent passes.
    (tmp_path / "gone.txt").unlink()
    results = run_checks(_claim(tmp_path, [
        {"type": "file", "path": "gone.txt", "exists": False}]))
    assert results[0].passed
    assert results[0].evidence["identity_reverified"]["ok"]


def test_parallel_rewrite_is_caught_at_end(tmp_path):
    (tmp_path / "out.txt").write_text("good evidence\n")
    slow_rewrite = _cmd(
        "import time; time.sleep(0.3); "
        "open('out.txt', 'w').write('BAD\\n')")
    results = run_checks(_claim(tmp_path, [
        {"type": "file", "path": "out.txt", "contains": "good"},
        slow_rewrite,
    ]), jobs=2)
    assert results[1].passed
    assert not results[0].passed
    assert "changed after it was checked" in results[0].failures[0]


def test_freshness_is_not_rejudged_at_end(tmp_path):
    # Age was judged at check time; aging during a long run is
    # not mutation and must not flip the PASS.
    (tmp_path / "out.txt").write_text("good\n")
    results = run_checks(_claim(tmp_path, [
        {"type": "file", "path": "out.txt", "contains": "good",
         "max_age_seconds": 1},
        _cmd("import time; time.sleep(1.2)"),
    ]))
    assert all(r.passed for r in results), results[0].failures


def test_already_failed_check_is_not_double_failed(tmp_path):
    (tmp_path / "out.txt").write_text("good\n")
    results = run_checks(_claim(tmp_path, [
        {"type": "file", "path": "out.txt", "contains": "missing"},
        _rewrite("out.txt", "other\n"),
    ]))
    assert not results[0].passed
    assert len(results[0].failures) == 1
    assert "identity_reverified" not in results[0].evidence


@pytest.mark.parametrize("setup,check,mutate", [
    ("text", {"type": "text", "path": "a.txt",
              "contains": "hello"}, ("a.txt", "bye, changed text\n")),
    ("json", {"type": "json", "path": "a.json", "key": "n",
              "equals": 1}, ("a.json", '{"n": 2}\n')),
    ("data", {"type": "data", "path": "a.csv", "min_rows": 2},
     ("a.csv", "x,y\n9,9\n8,8\n")),
    ("document", {"type": "document", "path": "a.txt",
                  "contains": "hello"}, ("a.txt", "bye changed\n")),
])
def test_text_json_data_document_paths(tmp_path, setup, check, mutate):
    contents = {
        "a.txt": "hello world, this is the judged text\n",
        "a.json": '{"n": 1}\n',
        "a.csv": "x,y\n1,2\n3,4\n",
    }
    name = check["path"]
    (tmp_path / name).write_text(contents[name])
    results = run_checks(_claim(tmp_path, [
        check, _rewrite(*mutate)]))
    assert results[1].passed
    assert not results[0].passed, results[0].failures
    assert "changed after it was checked" in results[0].failures[-1]
    assert results[0].evidence["identity_reverified"]["method"] \
        == "sha256"


def test_image_and_diff_paths(tmp_path):
    _png(tmp_path / "shot.png")
    _png(tmp_path / "other.png", invert=True)
    copy_other = _cmd("import shutil; "
                      "shutil.copy('other.png', 'shot.png')")
    results = run_checks(_claim(tmp_path, [
        {"type": "image", "path": "shot.png", "min_width": 32,
         "not_blank": True},
        copy_other,
    ]))
    assert not results[0].passed
    assert "changed after it was checked" in results[0].failures[-1]

    _png(tmp_path / "before.png")
    _png(tmp_path / "after.png")
    results = run_checks(_claim(tmp_path, [
        {"type": "diff", "before": "before.png",
         "after": "after.png", "max_mean_diff": 2.0},
        _cmd("import shutil; "
             "shutil.copy('other.png', 'before.png')"),
    ]))
    assert not results[0].passed
    assert "before.png" in results[0].failures[-1]
    assert "changed after it was checked" in results[0].failures[-1]


def test_screenshot_file_and_baseline_paths(tmp_path):
    _png(tmp_path / "shot.png")
    _png(tmp_path / "base.png")
    _png(tmp_path / "other.png", invert=True)
    # Baseline rewritten after judging flips the screenshot check.
    results = run_checks(_claim(tmp_path, [
        {"type": "screenshot", "path": "shot.png",
         "baseline": "base.png", "max_mean_diff": 2.0},
        _cmd("import shutil; shutil.copy('other.png', 'base.png')"),
    ]))
    assert not results[0].passed
    assert "base.png" in results[0].failures[-1]
    # The shot itself rewritten likewise.
    _png(tmp_path / "base.png")
    results = run_checks(_claim(tmp_path, [
        {"type": "screenshot", "path": "shot.png",
         "baseline": "base.png", "max_mean_diff": 2.0},
        _cmd("import shutil; shutil.copy('other.png', 'shot.png')"),
    ]))
    assert not results[0].passed
    assert "shot.png" in results[0].failures[-1]


def test_screenshot_capture_identity_from_capture(tmp_path, monkeypatch):
    def fake_capture(url, path, **kw):
        _png(__import__("pathlib").Path(path))
        return {"ok": True, "chromium": "fake",
                "viewport": {"width": kw.get("width", 64),
                             "height": kw.get("height", 64)}}
    monkeypatch.setattr(screenshot_mod, "capture_url", fake_capture)
    (tmp_path / "page.html").write_text("<h1>hi</h1>")
    (tmp_path / "shot.png").write_text("pre-existing junk")
    check = {"type": "screenshot",
             "url": (tmp_path / "page.html").as_uri(),
             "path": "shot.png",
             "viewport_width": 64, "viewport_height": 64}
    # Capture overwrites the junk; identity is the capture's.
    results = run_checks(_claim(tmp_path, [check]))
    assert results[0].passed, results[0].failures
    assert results[0].evidence["identity_reverified"]["ok"]
    # A later command rewriting the capture flips it.
    results = run_checks(_claim(tmp_path, [
        check, _rewrite("shot.png", "not a png anymore")]))
    assert not results[0].passed
    assert "changed after it was checked" in results[0].failures[-1]


@pytest.mark.skipif(not shutil.which("ffprobe"),
                    reason="ffprobe required for audio/video checks")
def test_audio_and_video_paths(tmp_path):
    _wav(tmp_path / "a.wav")
    results = run_checks(_claim(tmp_path, [
        {"type": "audio", "path": "a.wav", "min_duration": 0.5},
        _rewrite("a.wav", "not audio anymore, replaced bytes"),
    ]))
    assert not results[0].passed
    assert "changed after it was checked" in results[0].failures[-1]

    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg required to build a video")
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi",
         "-i", "testsrc=duration=1:size=128x128:rate=10",
         "-pix_fmt", "yuv420p", str(tmp_path / "v.mp4")],
        check=True)
    results = run_checks(_claim(tmp_path, [
        {"type": "video", "path": "v.mp4", "min_duration": 0.5,
         "width": 128},
        _rewrite("v.mp4", "not video anymore, replaced bytes"),
    ]))
    assert not results[0].passed
    assert "changed after it was checked" in results[0].failures[-1]
    # Video records no sha in evidence; identity recorded one.
    assert results[0].evidence["identity_reverified"] == {
        "method": "sha256", "ok": False}


def test_stat_only_above_hash_cap(tmp_path, monkeypatch):
    monkeypatch.setattr(checks_mod, "_IDENTITY_HASH_CAP", 4)
    (tmp_path / "a.txt").write_text("hello judged text\n")
    # Unchanged: passes, receipt honestly says stat-only.
    results = run_checks(_claim(tmp_path, [
        {"type": "text", "path": "a.txt", "contains": "hello"}]))
    assert results[0].passed
    assert results[0].evidence["identity_reverified"] == {
        "method": "stat-size-mtime", "ok": True}
    # A touch trips stat-only (documented limit of the cap).
    results = run_checks(_claim(tmp_path, [
        {"type": "text", "path": "a.txt", "contains": "hello"},
        _cmd("import os, time; t = time.time() + 30; "
             "os.utime('a.txt', (t, t))"),
    ]))
    assert not results[0].passed
    assert "stat only" in results[0].failures[-1]
    # Same-size rewrite with restored mtime: ctime cannot be
    # restored by utime, so stat-only identity now catches it
    # (ctime joined size+mtime in the identity tuple).
    (tmp_path / "a.txt").write_text("hello judged text\n")
    results = run_checks(_claim(tmp_path, [
        {"type": "text", "path": "a.txt", "contains": "hello"},
        _cmd("import os; st = os.stat('a.txt'); "
             "open('a.txt', 'w').write('bye!! judged text\\n'); "
             "os.utime('a.txt', ns=(st.st_atime_ns, "
             "st.st_mtime_ns))"),
    ]))
    assert not results[0].passed
    assert "stat only" in results[0].failures[-1]


def test_judged_evidence_mapping():
    base = "/tmp"
    # video-score shares the video path; command/git/url and
    # inline text/json judge no file bytes.
    entries = checks_mod._judged_evidence(
        {"type": "video-score", "path": "v.mp4"},
        {"path": "/tmp/v.mp4"}, base)
    assert entries == [("/tmp/v.mp4", None, False)]
    for check, evidence in (
            ({"type": "command", "command": "true"}, {}),
            ({"type": "git", "path": "."}, {"path": "/tmp"}),
            ({"type": "url", "url": "https://example.com"}, {}),
            ({"type": "text", "text": "hi"}, {}),
            ({"type": "json", "data": {"n": 1}}, {})):
        assert checks_mod._judged_evidence(
            check, evidence, base) == []


def test_bundle_verdict_reflects_identity_failure(tmp_path):
    from showproof.cli import _normalize
    from showproof.report import write_bundle
    (tmp_path / "out.txt").write_text("good evidence\n")
    claim = _claim(tmp_path, [
        {"type": "file", "path": "out.txt", "contains": "good"},
        _rewrite("out.txt", "BAD\n"),
    ])
    results = [_normalize(r) for r in run_checks(claim)]
    bundle = tmp_path / "bundle"
    summary = write_bundle(claim.to_dict(), results, str(bundle))
    assert summary["verdict"] == "FAIL"
    receipt = json.loads((bundle / "receipt.json").read_text())
    assert receipt["verdict"] == "FAIL"
    assert "changed after it was checked" in \
        receipt["checks"][0]["detail"]
