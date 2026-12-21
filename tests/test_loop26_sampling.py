"""Loop-26: short-video blank-guard sampling regressions.

The loop-17 seven irregular sample fractions broke real 1s
videos: input seeking drops frames starting before the seek
time, so the 0.93 sample on a 1s/10fps clip (last frame starts
at 0.9s) extracted nothing and the check failed with "could
not sample frames" (6 of 7). Sample times now snap down to
the frame grid, clamp to the claimed picture end, and dedupe
at low fps. A 1s textured video must PASS; a 1s blank video
must still FAIL the majority-blank guard (not sampling).
"""
import os
import shutil
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import _video_sample_times, run_check  # noqa: E402

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="ffmpeg/ffprobe required")


def _make(tmp_path, name, source):
    path = tmp_path / name
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
         "-f", "lavfi", "-i", source,
         "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)],
        check=True, capture_output=True)
    return name


def test_sample_times_snap_to_frame_grid():
    # 1s/10fps: last frame starts at 0.9s; no sample past it.
    times = _video_sample_times(1.0, 10.0, 0.0, 1.0)
    assert times == [0.0, 0.2, 0.3, 0.5, 0.6, 0.8, 0.9]
    # Low fps: fractions sharing a frame dedupe to that frame.
    assert _video_sample_times(1.0, 2.0, 0.0, 1.0) == [0.0, 0.5]
    # 29.97fps frame starts must floor, not round up past the
    # last frame start.
    times = _video_sample_times(1.0, 30000 / 1001, 0.0, 1.0)
    assert times[-1] <= 29 * 1001 / 30000
    # Unknown fps keeps the plain fractions.
    assert _video_sample_times(8.0, 0.0) == [
        round(8.0 * f, 3)
        for f in (0.09, 0.23, 0.37, 0.53, 0.67, 0.81, 0.93)]


def test_one_second_video_passes_dims(tmp_path):
    _make(tmp_path, "v.mp4", "testsrc=size=128x96:rate=10:duration=1")
    r = run_check({"type": "video", "path": "v.mp4",
                   "max_width": 128, "max_height": 96},
                  base_dir=str(tmp_path))
    assert r.passed, r.failures
    assert len(r.evidence["sampled_frame_stdevs"]) == 7


def test_one_second_low_fps_video_passes(tmp_path):
    _make(tmp_path, "v.mp4", "testsrc=size=128x96:rate=2:duration=1")
    r = run_check({"type": "video", "path": "v.mp4"},
                  base_dir=str(tmp_path))
    assert r.passed, r.failures
    # Deduped to the two distinct frames, not 7 seeks / an error.
    assert len(r.evidence["sampled_frame_stdevs"]) == 2


def test_one_second_blank_video_fails_blank_guard(tmp_path):
    _make(tmp_path, "v.mp4",
          "color=black:size=128x96:rate=10:duration=1")
    r = run_check({"type": "video", "path": "v.mp4"},
                  base_dir=str(tmp_path))
    assert not r.passed
    assert any("mostly blank/black" in f for f in r.failures), r.failures
    assert not any("could not sample" in f for f in r.failures), r.failures
