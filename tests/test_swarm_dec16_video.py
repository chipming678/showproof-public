"""Swarm Dec16 (video/visual): caption fit, ASS timestamp carry,
check_video sampled-frame gate, extract/contact validation."""
import os
import re
import subprocess

import pytest

from showproof import visual
from showproof._videofix.captions import Word, _ass_ts, build_ass

pytestmark = pytest.mark.skipif(
    not visual._ffmpeg(), reason="ffmpeg required")


def _video(path, lavfi, duration=3, extra=None):
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
           "-f", "lavfi", "-i", lavfi]
    if extra:
        cmd += extra
    cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)]
    subprocess.run(cmd, check=True)
    return str(path)


def test_ass_timestamp_rounding_carries():
    assert _ass_ts(59.999) == "0:01:00.00"
    assert _ass_ts(3599.999) == "1:00:00.00"
    assert _ass_ts(0) == "0:00:00.00"
    assert _ass_ts(61.5) == "0:01:01.50"


def test_long_word_caption_shrinks_to_fit():
    long_word = "supercalifragilisticexpialidocious" * 2
    ass = build_ass([Word(0, 1, long_word)], 1080, 1920)
    dialogue = [ln for ln in ass.splitlines()
                if ln.startswith("Dialogue:")][0]
    match = re.search(r"\\fs(\d+)", dialogue)
    assert match, dialogue
    assert int(match.group(1)) < 64


def test_normal_caption_not_shrunk():
    ass = build_ass([Word(0, 1, "hello"), Word(1, 2, "world")],
                    1080, 1920)
    assert not re.search(r"\\fs\d", ass)


def test_long_hook_shrinks_to_fit():
    hook = "THIS IS A VERY LONG HOOK LINE THAT WOULD CLIP OFF FRAME"
    ass = build_ass([], 1080, 1920, hook=hook)
    dialogue = [ln for ln in ass.splitlines()
                if ",Hook," in ln][0]
    assert re.search(r"\\fs\d+", dialogue), dialogue


def test_check_video_mostly_black_fails(tmp_path):
    # Content only around the midpoint: 75% black. The old
    # midpoint+contact-sheet bundle passed this.
    video = str(tmp_path / "mostly-black.mp4")
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
         "-f", "lavfi", "-i", "color=c=black:s=270x480:r=10:d=4",
         "-f", "lavfi", "-i", "testsrc2=s=270x480:r=10:d=1",
         "-filter_complex",
         "[0][1]overlay=enable='between(t,1.5,2.5)'",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", video],
        check=True)
    ev = visual.check_video(video, str(tmp_path / "evidence"))
    assert ev["checks"]["frame_not_blank"] is True
    assert ev["sampled_blank_fraction"] > 0.5
    assert ev["checks"]["sampled_not_mostly_blank"] is False
    assert ev["ok"] is False


def test_check_video_moving_passes_with_samples(tmp_path):
    video = _video(tmp_path / "moving.mp4",
                   "testsrc2=s=270x480:r=10:d=3")
    ev = visual.check_video(video, str(tmp_path / "evidence"))
    assert ev["ok"] is True
    assert ev["sampled_blank_fraction"] == 0.0
    assert ev["sampled_distinct_frames"] >= 3
    assert len(ev["sampled_frames"]) == 5


def test_extract_frame_past_end_clamps(tmp_path):
    video = _video(tmp_path / "clip.mp4",
                   "testsrc2=s=270x480:r=10:d=2")
    ev = visual.extract_frame(video, str(tmp_path / "f.png"),
                              at_seconds=99)
    assert ev["ok"] is True
    assert ev["at_seconds"] < 2.0
    assert os.path.isfile(ev["frame"])


def test_contact_sheet_invalid_geometry_is_error(tmp_path):
    video = _video(tmp_path / "clip.mp4",
                   "testsrc2=s=270x480:r=10:d=2")
    ev = visual.contact_sheet(video, str(tmp_path / "sheet.png"),
                              cols=0, rows=3)
    assert ev["ok"] is False
    assert "invalid contact sheet geometry" in ev["error"]
