"""Loop-54 adversarial video round 3 regressions.

Fake-PASSes exposed with synthetic media (2026-12-15):
- not_static credited grain / brightness pulse / hue cycling /
  ticking timestamp / animating letterbox bars / corner dot over
  one frozen still (mean pixel diff cannot tell light from
  motion); it now compares edge structure in the picture area.
- alpha=0 video (invisible, textured moving hidden RGB) passed
  blank, not_static, frozen, black and visual-change.
- multi-stream file: spec/frame/motion judged stream 0 while
  players (and freeze/black) showed the black default stream 1.
- 0.9s video textured for 0.1s then black passed with frame_at
  in the good part (blank-sample leg required >=1s).
- score: 0.1s clip scored 93 post-ready on legs that cannot run
  under 1s; NaN fps/motion/loudness slipped comparisons and
  printed as nan%/500%.
- motion ratio credited bars/corner overlays (full-frame measure)
  and temporal grain after the centre crop (density threshold).
"""
import os
import shutil
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from showproof._videofix.analyze import (  # noqa: E402
    Analysis, _parse_motion, detect_motion)
from showproof._videofix.probe import (  # noqa: E402
    MediaInfo, pix_fmt_has_alpha, probe, selected_video_stream)
from showproof._videofix.score import score  # noqa: E402
from showproof.checks import run_checks  # noqa: E402
from showproof.claim import parse_claim  # noqa: E402

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="ffmpeg/ffprobe required")


def _run(cmd):
    subprocess.run(cmd, check=True, capture_output=True, text=True,
                   timeout=300)


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    d = tmp_path_factory.mktemp("loop54")
    f = ["ffmpeg", "-v", "error", "-y"]
    _run(f + ["-f", "lavfi", "-i",
              "testsrc2=size=360x640:rate=1:duration=1",
              "-frames:v", "1", "-q:v", "3", str(d / "still.jpg")])
    base = ["-loop", "1", "-i", str(d / "still.jpg"),
            "-f", "lavfi", "-i", "sine=frequency=440:duration=3"]
    enc = ["-c:v", "libx264", "-preset", "ultrafast",
           "-pix_fmt", "yuv420p", "-c:a", "aac", "-t", "3"]
    still = "scale=180:320,fps=30"
    _run(f + base + ["-vf", still + ",noise=alls=40:allf=t"]
         + enc + [str(d / "grain.mp4")])
    _run(f + base + ["-vf", still
                     + ",eq=brightness='0.25*sin(2*PI*t)':eval=frame"]
         + enc + [str(d / "pulse.mp4")])
    _run(f + base + ["-vf", still + ",hue=h='360*t'"]
         + enc + [str(d / "hue.mp4")])
    _run(f + base + ["-vf", still
                     + ",drawtext=text='%{eif\\:t\\:d}':x=5:y=5"
                       ":fontsize=60:fontcolor=white:box=1"
                       ":boxcolor=black"]
         + enc + [str(d / "timestamp.mp4")])
    # Animating letterbox bars over the still.
    _run(f + ["-loop", "1", "-i", str(d / "still.jpg"),
              "-f", "lavfi", "-i",
              "color=black:size=180x40:rate=30:duration=3",
              "-f", "lavfi", "-i",
              "color=black:size=180x40:rate=30:duration=3",
              "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
              "-filter_complex",
              "[0:v]scale=180:320,fps=30[bg];"
              "[bg][1:v]overlay=x=0:y='-25+15*sin(2*PI*t)'[a];"
              "[a][2:v]overlay=x=0:y='305-15*sin(2*PI*t)'[v]",
              "-map", "[v]", "-map", "3:a"] + enc
         + [str(d / "bars.mp4")])
    # Small subject moving over a detailed still (concentrated leg).
    _run(f + ["-loop", "1", "-i", str(d / "still.jpg"),
              "-f", "lavfi", "-i",
              "color=red:size=40x40:rate=30:duration=3",
              "-filter_complex",
              "[0:v]scale=360:640,fps=30[bg];"
              "[bg][1:v]overlay=x='40+t*60'"
              ":y='300+40*sin(2*PI*t)'[v]",
              "-map", "[v]", "-c:v", "libx264", "-preset",
              "ultrafast", "-pix_fmt", "yuv420p", "-t", "3",
              str(d / "subject.mp4")])
    # Genuinely moving control.
    _run(f + ["-f", "lavfi", "-i",
              "testsrc2=size=180x320:rate=30:duration=3",
              "-c:v", "libx264", "-preset", "ultrafast",
              "-pix_fmt", "yuv420p", str(d / "moving.mp4")])
    # Fully transparent: textured moving RGB under alpha=0.
    _run(f + ["-f", "lavfi", "-i",
              "testsrc2=size=180x320:rate=30:duration=3",
              "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
              "-vf", "format=rgba,colorchannelmixer=aa=0,"
                     "format=yuva420p",
              "-c:v", "ffv1", "-c:a", "aac", "-shortest",
              str(d / "alpha.mkv")])
    # Stream 0 legit moving, stream 1 black and disposition-default
    # (what players show).
    _run(f + ["-f", "lavfi", "-i",
              "testsrc2=size=180x320:rate=30:duration=3",
              "-f", "lavfi", "-i",
              "color=black:size=180x320:rate=30:duration=3",
              "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
              "-map", "0:v", "-map", "1:v", "-map", "2:a",
              "-c:v", "libx264", "-preset", "ultrafast",
              "-pix_fmt", "yuv420p", "-c:a", "aac",
              "-disposition:v:0", "0", "-disposition:v:1",
              "default", "-shortest", str(d / "multi.mkv")])
    # 0.9s: textured 0.1s, black after.
    _run(f + ["-f", "lavfi", "-i",
              "testsrc2=size=180x320:rate=30:duration=0.9",
              "-vf", "drawbox=x=0:y=0:w=180:h=320:color=black"
                     ":thickness=fill:enable='gte(t,0.1)'",
              "-c:v", "libx264", "-preset", "ultrafast",
              "-pix_fmt", "yuv420p", str(d / "shortblack.mp4")])
    return d


def _check(media, check):
    claim = parse_claim({"task": "loop54", "checks": [check]})
    claim.base_dir = str(media)
    return run_checks(claim, bundle_dir=str(media / "ev"))[0]


@pytest.mark.parametrize("name", ["grain.mp4", "pulse.mp4",
                                  "hue.mp4", "timestamp.mp4",
                                  "bars.mp4"])
def test_fake_motion_fails_not_static(media, name):
    r = _check(media, {"type": "video", "path": name,
                       "not_static": True, "min_duration": 2})
    assert not r.passed, (name, r.evidence.get("structural_motion"))
    assert any("no structural change" in x for x in r.failures), \
        r.failures


@pytest.mark.parametrize("name", ["moving.mp4", "subject.mp4"])
def test_real_motion_passes_not_static(media, name):
    r = _check(media, {"type": "video", "path": name,
                       "not_static": True, "min_duration": 2})
    assert r.passed, r.failures
    assert r.evidence["structural_motion"]["moving"] is True


def test_alpha_zero_video_is_blank(media):
    assert pix_fmt_has_alpha("yuva420p")
    assert not pix_fmt_has_alpha("yuv420p")
    r = _check(media, {"type": "video", "path": "alpha.mkv",
                       "not_static": True, "min_duration": 2})
    assert not r.passed
    assert r.evidence["has_alpha"] is True
    assert any("blank" in x for x in r.failures), r.failures
    active, _mean = detect_motion(str(media / "alpha.mkv"))
    assert active == 0.0, active
    r = _check(media, {"type": "video-score", "path": "alpha.mkv",
                       "min_score": 85, "profile": "sfx"})
    assert not r.passed, r.evidence.get("score")


def test_default_stream_is_the_judged_stream(media):
    info = probe(str(media / "multi.mkv"))
    assert info.video_stream_index == 1
    r = _check(media, {"type": "video", "path": "multi.mkv",
                       "not_static": True, "min_duration": 2})
    assert not r.passed, r.evidence
    assert r.evidence["video_stream_count"] == 2
    assert r.evidence["video_stream_index"] == 1
    active, _mean = detect_motion(str(media / "multi.mkv"))
    assert active == 0.0, active


def test_selected_video_stream_rule():
    def stream(index, default=0, attached=0):
        return {"index": index, "codec_type": "video",
                "disposition": {"default": default,
                                "attached_pic": attached}}
    assert selected_video_stream(
        {"streams": [stream(0), stream(1)]})["index"] == 0
    assert selected_video_stream(
        {"streams": [stream(0), stream(1, default=1)]})["index"] == 1
    assert selected_video_stream(
        {"streams": [stream(0, attached=1)]}) is None


def test_short_mostly_black_fails(media):
    r = _check(media, {"type": "video", "path": "shortblack.mp4",
                       "not_static": True, "frame_at": 0.05,
                       "min_duration": 0.5})
    assert not r.passed
    assert any("mostly blank/black" in x for x in r.failures), \
        r.failures


def test_frame_at_beyond_eof_fails(media):
    r = _check(media, {"type": "video", "path": "moving.mp4",
                       "frame_at": 99})
    assert not r.passed
    assert any("could not extract frame" in x for x in r.failures), \
        r.failures


def test_motion_ratio_ignores_bars_and_grain(media):
    for name in ("bars.mp4", "grain.mp4", "pulse.mp4"):
        active, _mean = detect_motion(str(media / name))
        assert active is not None and active < 0.3, (name, active)
    active, _mean = detect_motion(str(media / "moving.mp4"))
    assert active is not None and active > 0.55, active


def test_parse_motion_strobe_veto():
    def series(mean, breadth, density, blur, edge):
        lines = []
        for _ in range(4):
            lines.append(
                f"metadata@mean x] lavfi.signalstats.YAVG={mean}")
            lines.append(
                f"metadata@breadth x] lavfi.signalstats.YAVG={breadth}")
            lines.append(
                f"metadata@density x] lavfi.signalstats.YMAX={density}")
            lines.append(
                f"metadata@blurred x] lavfi.signalstats.YAVG={blur}")
            lines.append(
                f"metadata@edge x] lavfi.signalstats.YAVG={edge}")
        return "\n".join(lines)
    # Brightness strobe: huge mean, edge structure unmoved.
    assert _parse_motion(series(109, 200, 200, 109, 4))[0] == 0.0
    # Same mean with real edge change (cut/pan) still counts.
    assert _parse_motion(series(109, 200, 200, 109, 30))[0] == 1.0
    # No edge series (older stderr): previous rule unchanged.
    err = series(2, 0, 0, 2, 0).replace(
        "metadata@edge x] lavfi.signalstats.YAVG=0\n", "")
    assert _parse_motion(err)[0] == 1.0


def _analysis(**kw):
    info = MediaInfo(path="x", duration=kw.pop("duration", 6),
                     width=720, height=1280, fps=kw.pop("fps", 30),
                     has_audio=True, has_video=True)
    return Analysis(info=info, **kw)


def test_tiny_video_cannot_score_post_ready():
    result = score(_analysis(
        duration=0.1, loudness={"input_i": "-14", "input_tp": "-2"},
        peak_db=-2.0), captions_burned=True)
    frozen = next(c for c in result["checks"]
                  if c["name"] == "frozen-frames")
    assert frozen["status"] == "fail", frozen
    assert result["score"] < 85, result


def test_score_nan_and_out_of_range_guards():
    result = score(_analysis(
        duration=float("nan"), fps=float("nan"),
        loudness={"input_i": "nan", "input_tp": "nan"},
        peak_db=float("nan"), motion_active_ratio=float("nan")),
        captions_burned=True)
    assert 0 <= result["score"] <= 100
    assert all("nan" not in c["detail"] for c in result["checks"]), \
        result["checks"]
    result = score(_analysis(
        loudness={"input_i": "-14", "input_tp": "-2"}, peak_db=-2.0,
        motion_active_ratio=5.0), profile="sfx")
    visual = next(c for c in result["checks"]
                  if c["name"] == "visual-change")
    assert "500%" not in visual["detail"], visual
