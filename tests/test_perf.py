"""Performance guards: probe/hash caches, combined analyze passes.

These pin the no-behavior-change contract of the speedups: cached
values equal fresh ones, a changed file is never served stale, and
the combined one-decode analyze reports exactly what the sequential
detectors report.
"""
import os
import shutil
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import checks  # noqa: E402

pytestmark = pytest.mark.skipif(
    not all(shutil.which(t) for t in ("ffmpeg", "ffprobe")),
    reason="ffmpeg required")


@pytest.fixture(scope="module")
def _clip_master(tmp_path_factory):
    """6s vertical clip: 3s silence then tone, moving test pattern.

    Encoded once per module (~seconds of ffmpeg); each test gets a
    byte-identical copy, so the test that appends to its clip cannot
    poison the other -- same isolation as re-encoding per test."""
    path = str(tmp_path_factory.mktemp("perf-clip") / "clip.mp4")
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi",
         "-i", "testsrc2=size=360x640:rate=24:duration=6",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=6",
         "-af", "volume=0.2,adelay=3000|3000",
         "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p",
         "-c:a", "aac", path],
        check=True, capture_output=True)
    return path


@pytest.fixture()
def clip(_clip_master, tmp_path):
    path = str(tmp_path / "clip.mp4")
    shutil.copyfile(_clip_master, path)
    return path


def test_ffprobe_and_sha256_cached_but_not_stale(clip, monkeypatch):
    calls = []
    real_run = subprocess.run

    def counting_run(cmd, *a, **k):
        if cmd and "ffprobe" in str(cmd[0]):
            calls.append(cmd)
        return real_run(cmd, *a, **k)

    monkeypatch.setattr(checks.subprocess, "run", counting_run)
    first = checks._ffprobe(clip)
    second = checks._ffprobe(clip)
    assert first == second and first is not second  # copy, not alias
    assert len(calls) == 1  # second probe served from cache
    digest = checks._sha256(clip)
    assert checks._sha256(clip) == digest
    # Changed file (size+mtime) must not be served stale.
    with open(clip, "ab") as fh:
        fh.write(b"\0" * 64)
    assert checks._sha256(clip) != digest
    checks._ffprobe(clip)
    assert len(calls) == 2


def test_combined_analyze_matches_sequential(clip):
    from showproof._videofix import analyze as az
    from showproof._videofix.probe import probe

    combined = az.analyze(probe(clip))
    silences = az.detect_silences(clip)
    loudness = az.measure_loudness(clip)
    assert [(s.start, s.end) for s in combined.silences] == \
        [(s.start, s.end) for s in silences]
    assert combined.loudness == loudness
    assert [(s.start, s.end) for s in combined.freezes] == \
        [(s.start, s.end) for s in az.detect_freezes(clip)]
    assert [(s.start, s.end) for s in combined.blacks] == \
        [(s.start, s.end) for s in az.detect_blacks(clip)]
    assert combined.scene_cuts == az.detect_scene_cuts(clip)
    assert (combined.motion_active_ratio, combined.motion_mean) == \
        az.detect_motion(clip)
