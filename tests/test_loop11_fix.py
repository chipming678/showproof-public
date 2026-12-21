"""Loop11 fix round 2: more media edges in `showproof fix`.

Each test pins a defect found by probing: reframing past a
max-dimension/aspect pin, loudness bounds split across checks,
a sub-threshold silence cut breaking min_duration, sample-rate
pins reset to 48kHz, odd coded dimensions crashing libx264,
anamorphic SAR squashed by setsar=1, loudnorm applied to the
wrong audio track, audio-only codec truncation (24-bit WAV,
Opus .ogg), and fixed outputs overwriting user files through
pre-existing names or dangling symlinks.
"""
import json
import os
import shutil
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from showproof import fix as fix_mod  # noqa: E402
from showproof.fix import fix_claim  # noqa: E402

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="ffmpeg/ffprobe required")


def _run(*argv):
    subprocess.run(argv, check=True, capture_output=True, text=True,
                   timeout=180)


def _quiet_video(path, size="270x480", duration=3, extra_vf=None,
                 sample_rate=44100, pix_fmt="yuv420p"):
    vf = extra_vf or "null"
    _run("ffmpeg", "-v", "error", "-y",
         "-f", "lavfi", "-i",
         f"testsrc2=size={size}:rate=24:duration={duration}",
         "-f", "lavfi", "-i", f"sine=frequency=440:duration={duration}",
         "-af", "volume=0.05", "-vf", vf,
         "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28",
         "-pix_fmt", pix_fmt, "-c:a", "aac", "-ar", str(sample_rate),
         "-shortest", str(path))
    return str(path)


def _claim(tmp_path, checks, name="claim.json"):
    path = tmp_path / name
    path.write_text(json.dumps({"task": "loop11 fix", "checks": checks}))
    return str(path)


def _probe(path, entries):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", entries,
         "-of", "json", str(path)],
        check=True, capture_output=True, text=True, timeout=60)
    return json.loads(out.stdout)


# --- unit: plans -----------------------------------------------------

def test_reframe_plan_respects_max_dims_and_aspect():
    assert fix_mod._reframe_plan(
        [{"type": "video", "max_width": 720}])[0] == "none"
    assert fix_mod._reframe_plan(
        [{"type": "video", "max_height": 1280}])[0] == "none"
    assert fix_mod._reframe_plan(
        [{"type": "video", "aspect_ratio": "16:9"}])[0] == "none"
    assert fix_mod._reframe_plan(
        [{"type": "video", "aspect_ratio": "9:16",
          "max_width": 1080, "max_height": 1920}])[0] == "blur"


def test_target_lufs_and_tp_combine_split_bounds():
    # min in one check, max in another: one window, aim inside it.
    checks = [{"type": "audio", "min_lufs": -24},
              {"type": "audio", "max_lufs": -22}]
    assert fix_mod._target_lufs(checks) == -23.0
    checks = [{"type": "audio", "max_true_peak_db": -1},
              {"type": "audio", "max_true_peak_db": -6}]
    assert fix_mod._target_tp(checks) == -6.5


def test_fixed_path_skips_dangling_symlink(tmp_path):
    os.symlink(str(tmp_path / "elsewhere" / "victim.mp4"),
               tmp_path / "clip.fixed.mp4")
    candidate = fix_mod._fixed_path(str(tmp_path / "clip.mp4"),
                                    audio_only=False)
    assert candidate.endswith("clip.fixed-2.mp4")


# --- integration -----------------------------------------------------

def test_fix_keeps_max_dims_and_sample_rate_pin(tmp_path):
    _quiet_video(tmp_path / "clip.mp4")  # 270x480, 44.1kHz, quiet
    claim = _claim(tmp_path, [
        {"type": "video", "path": "clip.mp4", "max_width": 720,
         "max_height": 1280, "has_audio": True},
        {"type": "audio", "path": "clip.mp4", "min_lufs": -16,
         "max_lufs": -12, "sample_rate": 44100}])
    report = fix_claim(claim)
    assert report["before"]["verdict"] == "FAIL", report
    assert report["after"]["verdict"] == "PASS", report


def test_fix_cut_respects_min_duration_below_scan_threshold(tmp_path):
    # 5s clip, one 0.6s gap (under the dead-air scan's 1s total),
    # min_duration 4.9: cutting would leave ~4.66s and break a
    # passing check while repairing loudness.
    _run("ffmpeg", "-v", "error", "-y",
         "-f", "lavfi", "-i", "testsrc2=size=270x480:rate=24:duration=5",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=5",
         "-af", "volume='if(between(t,2,2.6),0,0.05)':eval=frame",
         "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28",
         "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
         str(tmp_path / "clip.mp4"))
    claim = _claim(tmp_path, [
        {"type": "video", "path": "clip.mp4", "width": 270,
         "height": 480, "min_duration": 4.9},
        {"type": "audio", "path": "clip.mp4", "min_lufs": -16,
         "max_lufs": -12}])
    report = fix_claim(claim)
    assert report["after"]["verdict"] == "PASS", report
    assert any("min_duration" in n
               for n in report["fixes"][0]["notes"]), report


def test_fix_odd_dimensions_pinned(tmp_path):
    # 271x481 yuv444: yuv420p encode used to die in libx264.
    _quiet_video(tmp_path / "clip.mp4", size="272x482",
                 extra_vf="format=yuv444p,crop=271:481",
                 pix_fmt="yuv444p")
    claim = _claim(tmp_path, [
        {"type": "video", "path": "clip.mp4", "width": 271,
         "height": 481, "has_audio": True},
        {"type": "audio", "path": "clip.mp4", "min_lufs": -16,
         "max_lufs": -12}])
    report = fix_claim(claim)
    assert report["fixes"][0]["ok"], report
    assert report["after"]["verdict"] == "PASS", report


def test_fix_anamorphic_sar_not_squashed(tmp_path):
    # Coded 270x480 SAR 2:1 displays 540x480. Blur-reframed, the
    # foreground must span the full 1080 width; setsar=1 on coded
    # pixels used to squash it to a 540-wide strip. Left 10% of
    # the source is white, the rest black: pixel x=50 is white
    # foreground only when the display aspect is honoured (else
    # it is dark blurred background).
    _run("ffmpeg", "-v", "error", "-y",
         "-f", "lavfi", "-i",
         "color=c=black:size=270x480:rate=24:duration=3",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
         "-af", "volume=0.05",
         "-vf", "drawbox=x=0:y=0:w=27:h=480:color=white:t=fill,setsar=2/1",
         "-c:v", "libx264", "-preset", "ultrafast", "-crf", "18",
         "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
         str(tmp_path / "clip.mp4"))
    claim = _claim(tmp_path, [
        {"type": "video", "path": "clip.mp4", "width": 1080,
         "height": 1920, "has_audio": True},
        {"type": "audio", "path": "clip.mp4", "min_lufs": -16,
         "max_lufs": -12}])
    report = fix_claim(claim)
    assert report["after"]["verdict"] == "PASS", report
    fixed = report["fixes"][0]["fixed_path"]
    streams = _probe(fixed, "stream=width,height,sample_aspect_ratio")
    video = streams["streams"][0]
    assert (video["width"], video["height"]) == (1080, 1920)
    assert video["sample_aspect_ratio"] == "1:1"
    pixel = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", fixed, "-vf",
         "crop=2:2:50:960,format=gray", "-frames:v", "1",
         "-f", "rawvideo", "-"],
        check=True, capture_output=True, timeout=60).stdout
    assert pixel and pixel[0] > 200, pixel


def test_fix_loudnorms_claimed_audio_track(tmp_path):
    # Track 0 is fine, claimed track 1 is quiet: loudnorm used to
    # blast track 0 and leave the claimed track failing.
    _run("ffmpeg", "-v", "error", "-y",
         "-f", "lavfi", "-i", "testsrc2=size=270x480:rate=24:duration=3",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
         "-f", "lavfi", "-i", "sine=frequency=660:duration=3",
         "-filter_complex",
         "[1:a]volume=0.5[a0];[2:a]volume=0.02[a1]",
         "-map", "0:v", "-map", "[a0]", "-map", "[a1]",
         "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28",
         "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
         str(tmp_path / "clip.mp4"))
    claim = _claim(tmp_path, [
        {"type": "video", "path": "clip.mp4", "width": 270,
         "height": 480},
        {"type": "audio", "path": "clip.mp4", "audio_stream": 1,
         "min_lufs": -16, "max_lufs": -12}])
    report = fix_claim(claim)
    assert report["after"]["verdict"] == "PASS", report


def test_fix_audio_only_preserves_codec(tmp_path):
    _run("ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
         "sine=frequency=440:duration=3", "-af", "volume=0.05",
         "-c:a", "pcm_s24le", str(tmp_path / "tone.wav"))
    claim = _claim(tmp_path, [
        {"type": "audio", "path": "tone.wav", "min_lufs": -16,
         "max_lufs": -12, "audio_codec": "pcm_s24le"}])
    report = fix_claim(claim)
    assert report["after"]["verdict"] == "PASS", report

    _run("ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
         "sine=frequency=440:duration=3", "-af", "volume=0.05",
         "-c:a", "libopus", str(tmp_path / "tone.ogg"))
    claim = _claim(tmp_path, [
        {"type": "audio", "path": "tone.ogg", "min_lufs": -16,
         "max_lufs": -12, "audio_codec": "opus"}], name="ogg.json")
    report = fix_claim(claim)
    assert report["after"]["verdict"] == "PASS", report


def test_fix_never_overwrites_user_fixed_claim_or_symlink(tmp_path):
    _quiet_video(tmp_path / "clip.mp4")
    # Dangling symlink at the fixed-media name, user file at the
    # fixed-claim name: both must survive untouched.
    victim = tmp_path / "elsewhere" / "victim.mp4"
    os.symlink(str(victim), tmp_path / "clip.fixed.mp4")
    sentinel = tmp_path / "claim.fixed.json"
    sentinel.write_text("USER SENTINEL")
    claim = _claim(tmp_path, [
        {"type": "video", "path": "clip.mp4", "width": 270,
         "height": 480},
        {"type": "audio", "path": "clip.mp4", "min_lufs": -16,
         "max_lufs": -12}])
    report = fix_claim(claim)
    assert report["after"]["verdict"] == "PASS", report
    assert sentinel.read_text() == "USER SENTINEL"
    assert report["fixed_claim_file"].endswith("claim.fixed-2.json")
    assert report["fixes"][0]["fixed_path"].endswith("clip.fixed-2.mp4")
    assert not victim.exists()


def test_fix_codec_pin_reported_honestly(tmp_path):
    _quiet_video(tmp_path / "clip.mp4")
    claim = _claim(tmp_path, [
        {"type": "video", "path": "clip.mp4", "width": 270,
         "height": 480, "video_codec": "hevc"},
        {"type": "audio", "path": "clip.mp4", "min_lufs": -16,
         "max_lufs": -12}])
    report = fix_claim(claim)
    # Fixed file is h264: the hevc pin still fails, and the report
    # says why instead of implying a near-miss.
    assert report["after"]["verdict"] == "FAIL", report
    assert any("video_codec" in n and "hevc" in n
               for n in report["fixes"][0]["notes"]), report
