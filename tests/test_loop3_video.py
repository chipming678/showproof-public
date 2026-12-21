"""Loop-3 feature: video stream-spec assertions.

Duration+resolution alone passed a 2fps slideshow, a square export
claimed as 9:16, and an HEVC file that will not embed everywhere.
New video fields: aspect_ratio (rotation-aware), min_fps/max_fps,
video_codec/audio_codec allowlists. Unknown rate/codec FAILs.

Run: pytest tests/test_loop3_video.py OR
     python3 tests/test_loop3_video.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import _display_dimensions, _frame_rate, run_checks
from showproof.claim import ClaimError, parse_claim
from showproof.explain import explain_claim

FFMPEG = shutil.which("ffmpeg")
ROOT = os.path.join(os.path.dirname(__file__), "..")
_DIR = None


def _videos():
    """Generate fixtures once: vertical h264/aac 30fps, square,
    5fps slideshow, mpeg4-codec, silent (no audio stream)."""
    global _DIR
    if _DIR:
        return _DIR
    _DIR = tempfile.mkdtemp(prefix="showproof-loop3-")

    def make(name, size, rate, vcodec="libx264", audio=True):
        cmd = [FFMPEG, "-v", "error", "-y",
               "-f", "lavfi", "-i",
               f"testsrc2=size={size}:rate={rate}:duration=2"]
        if audio:
            cmd += ["-f", "lavfi", "-i",
                    "sine=frequency=440:duration=2",
                    "-c:a", "aac", "-shortest"]
        cmd += ["-c:v", vcodec, "-pix_fmt", "yuv420p",
                os.path.join(_DIR, name)]
        subprocess.run(cmd, check=True, capture_output=True)

    make("vertical.mp4", "180x320", 30)
    make("square.mp4", "320x320", 30)
    make("slideshow.mp4", "180x320", 5)
    make("mpeg4.mp4", "180x320", 30, vcodec="mpeg4")
    make("silent.mp4", "180x320", 30, audio=False)
    return _DIR


def _run(check):
    claim = parse_claim({"task": "t", "checks": [check]})
    claim.base_dir = _videos()
    return run_checks(claim, bundle_dir=_videos())[0]


def test_full_platform_spec_passes_with_evidence():
    if not FFMPEG:
        return
    result = _run({"type": "video", "path": "vertical.mp4",
                   "aspect_ratio": "9:16", "min_fps": 24,
                   "max_fps": 60, "video_codec": "H264",
                   "audio_codec": ["aac", "mp3"], "has_audio": True})
    assert result.passed, result.failures
    ev = result.evidence
    assert ev["fps"] == 30 and ev["aspect_ratio"] == 0.5625
    assert ev["video_codec"] == "h264" and ev["audio_codec"] == "aac"
    assert (ev["display_width"], ev["display_height"]) == (180, 320)


def test_square_export_fails_9_16_but_passes_numeric():
    if not FFMPEG:
        return
    bad = _run({"type": "video", "path": "square.mp4",
                "aspect_ratio": "9:16"})
    assert not bad.passed
    assert any("aspect ratio" in f for f in bad.failures)
    good = _run({"type": "video", "path": "square.mp4",
                 "aspect_ratio": 1.0})
    assert good.passed, good.failures


def test_slideshow_fps_fails_min_and_30_passes_max():
    if not FFMPEG:
        return
    bad = _run({"type": "video", "path": "slideshow.mp4",
                "min_fps": 24})
    assert not bad.passed
    assert any("fps" in f for f in bad.failures)
    assert bad.evidence["fps"] == 5
    over = _run({"type": "video", "path": "vertical.mp4",
                 "max_fps": 24})
    assert not over.passed
    # 1% slack: min_fps 30 is met by a true 30fps file and would be
    # met by 29.97; a hard 31 bound still fails.
    assert _run({"type": "video", "path": "vertical.mp4",
                 "min_fps": 30}).passed
    assert not _run({"type": "video", "path": "vertical.mp4",
                     "min_fps": 31}).passed


def test_codec_allowlists():
    if not FFMPEG:
        return
    bad = _run({"type": "video", "path": "mpeg4.mp4",
                "video_codec": "h264"})
    assert not bad.passed
    assert any("video_codec" in f for f in bad.failures)
    assert _run({"type": "video", "path": "mpeg4.mp4",
                 "video_codec": ["h264", "mpeg4"]}).passed
    # No audio stream: audio_codec cannot pass vacuously.
    silent = _run({"type": "video", "path": "silent.mp4",
                   "audio_codec": "aac"})
    assert not silent.passed
    assert any("audio_codec" in f for f in silent.failures)


def test_frame_rate_and_rotation_helpers():
    assert _frame_rate({"avg_frame_rate": "30000/1001"}) == 30000 / 1001
    assert _frame_rate({"avg_frame_rate": "0/0",
                        "r_frame_rate": "25/1"}) == 25
    assert _frame_rate({}) == 0.0
    assert _frame_rate({"avg_frame_rate": "junk"}) == 0.0
    # Phone clip: coded landscape, rotation flag says portrait.
    stream = {"side_data_list": [{"rotation": -90}]}
    assert _display_dimensions(stream, 1920, 1080) == (1080, 1920)
    assert _display_dimensions({"tags": {"rotate": "90"}},
                               1920, 1080) == (1080, 1920)
    assert _display_dimensions({"side_data_list": [{"rotation": 180}]},
                               1920, 1080) == (1920, 1080)
    assert _display_dimensions({}, 180, 320) == (180, 320)


def test_schema_rejects_bad_stream_spec():
    bad = [
        {"aspect_ratio": "9-16"}, {"aspect_ratio": "0:16"},
        {"aspect_ratio": "9:0"}, {"aspect_ratio": -0.5625},
        {"aspect_ratio": True}, {"aspect_ratio": "9:16:1"},
        {"min_fps": 0}, {"min_fps": -24}, {"max_fps": True},
        {"min_fps": "30"}, {"min_fps": 60, "max_fps": 24},
        {"video_codec": ""}, {"video_codec": []},
        {"video_codec": ["h 264"]}, {"video_codec": 264},
        {"audio_codec": ["aac", ""]}, {"audio_codec": {"aac": 1}},
    ]
    for extra in bad:
        check = {"type": "video", "path": "x.mp4", **extra}
        try:
            parse_claim({"task": "t", "checks": [check]})
        except ClaimError:
            continue
        raise AssertionError(f"accepted bad stream spec: {extra}")


def test_explain_and_json_schema_advertise_fields():
    claim = parse_claim({"task": "t", "checks": [
        {"type": "video", "path": "x.mp4", "aspect_ratio": "9:16",
         "min_fps": 24, "max_fps": 60, "video_codec": "h264",
         "audio_codec": "aac"}]})
    will = explain_claim(claim)["checks"][0]["will_verify"]
    joined = " ".join(will)
    assert "9:16" in joined and "24 fps" in joined
    assert "60 fps" in joined and "h264" in joined and "aac" in joined
    with open(os.path.join(ROOT, "claim.schema.json")) as fh:
        schema = json.load(fh)
    variants = schema["properties"]["checks"]["items"]["oneOf"]
    video = next(v for v in variants
                 if v["properties"]["type"].get("const") == "video")
    for field_name in ("aspect_ratio", "min_fps", "max_fps",
                       "video_codec", "audio_codec"):
        assert field_name in video["properties"], field_name


def test_mcp_builtin_fallback_verifies_stream_spec():
    if not FFMPEG:
        return
    from showproof.mcp import _builtin_verify
    base = _videos()
    good = _builtin_verify({"checks": [
        {"type": "video", "path": os.path.join(base, "vertical.mp4"),
         "aspect_ratio": "9:16", "min_fps": 24,
         "video_codec": "h264", "audio_codec": "aac"}]})
    assert good["passed"], good
    bad = _builtin_verify({"checks": [
        {"type": "video", "path": os.path.join(base, "slideshow.mp4"),
         "min_fps": 24}]})
    assert not bad["passed"], bad


if __name__ == "__main__":
    for name, fn in sorted(dict(globals()).items()):
        if name.startswith("test_"):
            fn()
            print(f"ok {name}")
