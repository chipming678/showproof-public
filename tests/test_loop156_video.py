"""Loop-156 adversarial video round 6 regressions.

Fake-PASS/FAILs exposed with synthetic media (2026-12-15):
- Dimension bounds judged CODED pixels: coded 360x640 rotated
  90 (displays 640x360 landscape) satisfied width 360/height
  640, while a landscape-coded phone clip displaying 360x640
  portrait failed it, and SAR-stretched display width failed
  min_width. Bounds now judge displayed dims (SAR + rotation),
  like aspect_ratio and the image check's EXIF dims; scaffold
  writes displayed dims and the MCP fallback judges them too.
- Presentation gaps were invisible to the timing legs:
  detectors only report inside their stream, so audio starting
  0.5s late read hook-delay "first sound at 0.00s", dead-air
  0%, and scored 96 post-ready; a late picture reported 0.00s
  black. Absent head/tail is now synthesized as silence/black/
  frozen segments (inside the coverage slack too), so hook,
  dead-air, longest-gap, end-tail, black and frozen judge the
  presentation a viewer gets. Fix cuts the gap like any other
  dead air, preserving sync.
- A 47%-black strobe (2.8s of 6s; cuts pass visual-change)
  lost only the black leg's 6 points and scored 87
  post-ready. Materially black (>1s and >15% of runtime) now
  caps at 84, in the vendored score and for external engines.
- Container/extension lies scored post-ready: H.264 named
  .webm and Matroska named .mp4 both scored 96, and the score
  recorded no container/codec at all. A zero-weight container
  leg fails the lie and caps at 84 (vendored engine forced);
  codec choice inside a matching container (VP9-in-MP4) stays
  the claim's video_codec field, now recorded in evidence.
- Evidence honesty: colour range, field order (interlaced
  warns in the format leg), MP4 faststart (moov position),
  judged subtitle language/default/forced, and audio/video
  start offsets are recorded; correctly tagged full-range is
  named, not judged.

Pinned known limits: a -34dB room-tone bed hides dead air from
the fixed -35dB silence threshold (raising it moves junk
silence measurements, so it stays); repeated-word subtitle
text satisfies caption density (timing/volume are judged, not
caption correctness); a VFR burst averaging 30fps satisfies
min_fps (the average is honest) while not_static and the
frozen leg catch the held frame; truncated moov fails probe.
"""
import os
import shutil
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from showproof._videofix.analyze import (  # noqa: E402
    Analysis, Segment, _with_presentation_gaps, analyze)
from showproof._videofix.probe import MediaInfo, probe  # noqa: E402
from showproof._videofix.score import score  # noqa: E402
from showproof.checks import _cap_static_score, run_checks  # noqa: E402
from showproof.claim import parse_claim  # noqa: E402
from conftest import vfr_args  # noqa: E402

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="ffmpeg/ffprobe required")


def _run(cmd):
    subprocess.run(cmd, check=True, capture_output=True, text=True,
                   timeout=300)


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    d = tmp_path_factory.mktemp("loop156")
    f = ["ffmpeg", "-v", "error", "-y"]
    enc = ["-c:v", "libx264", "-preset", "ultrafast",
           "-pix_fmt", "yuv420p"]
    loud = ["-c:a", "aac", "-af", "loudnorm=I=-14:TP=-2"]
    # Clean control (swarm3 caps: testsrc+sine caps at 64):
    # moving box + speech-like bursts.
    src = ["-f", "lavfi", "-i",
           "color=c=0x223344:size=360x640:rate=30:duration=3",
           "-f", "lavfi", "-i",
           "color=c=0xE8B04B:size=150x150:rate=30:duration=3",
           "-f", "lavfi", "-i", "aevalsrc=(0.45+0.3*sin(2*PI*3*t))*sin(2*PI*(140+60*sin(2*PI*0.7*t))*t)*lt(mod(t\\,1.0)\\,0.93):s=48000:d=3",
           "-filter_complex",
           "[0][1]overlay=x='25+60*t':y=200[v]",
           "-map", "[v]", "-map", "2:a"]
    _run(f + src + enc + loud + [str(d / "good.mp4")])
    _run(f + src + enc + loud + ["-movflags", "+faststart",
                                 str(d / "fast.mp4")])
    # Coded portrait rotated to landscape display, and the
    # landscape-coded phone clip displaying portrait.
    _run(f + ["-display_rotation:v", "90", "-i", str(d / "good.mp4"),
              "-map", "0:v", "-map", "0:a", "-c", "copy",
              str(d / "rot.mp4")])
    _run(f + ["-f", "lavfi", "-i",
              "testsrc2=size=640x360:rate=30:duration=3",
              "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
              "-map", "0:v", "-map", "1:a"] + enc + loud
         + [str(d / "land.mp4")])
    _run(f + ["-display_rotation:v", "90", "-i", str(d / "land.mp4"),
              "-map", "0:v", "-map", "0:a", "-c", "copy",
              str(d / "landrot.mp4")])
    # SAR 2:1: coded 360x640 displays 720x640.
    _run(f + ["-f", "lavfi", "-i",
              "testsrc2=size=360x640:rate=30:duration=3",
              "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
              "-map", "0:v", "-map", "1:a", "-vf", "setsar=2/1"]
         + enc + loud + [str(d / "sar.mp4")])
    # Audio 0.5s late (inside coverage slack), picture 0.9s
    # late, audio ending 0.9s early: presentation gaps.
    _run(f + ["-f", "lavfi", "-i",
              "testsrc2=size=360x640:rate=30:duration=6",
              "-itsoffset", "0.5", "-f", "lavfi", "-i",
              "sine=frequency=440:duration=6",
              "-map", "0:v", "-map", "1:a"] + enc + loud
         + [str(d / "aoffset.mp4")])
    _run(f + ["-itsoffset", "0.9", "-f", "lavfi", "-i",
              "testsrc2=size=360x640:rate=30:duration=5.1",
              "-f", "lavfi", "-i", "sine=frequency=440:duration=6",
              "-map", "0:v", "-map", "1:a"] + enc + loud
         + [str(d / "voffset.mp4")])
    _run(f + ["-f", "lavfi", "-i",
              "testsrc2=size=360x640:rate=30:duration=6",
              "-f", "lavfi", "-i", "sine=frequency=440:duration=5.1",
              "-map", "0:v", "-map", "1:a"] + enc + loud
         + [str(d / "atail.mp4")])
    # 47%-black strobe: black 0.39s of every 0.78s.
    _run(f + ["-f", "lavfi", "-i",
              "testsrc2=size=360x640:rate=30:duration=6",
              "-f", "lavfi", "-i", "sine=frequency=440:duration=6",
              "-vf", "drawbox=x=0:y=0:w=iw:h=ih:color=black:"
                     "t=fill:enable='lt(mod(t,0.78),0.39)'",
              "-map", "0:v", "-map", "1:a"] + enc + loud
         + [str(d / "blackflash.mp4")])
    # Container lies: H.264/Opus Matroska named .webm and .mp4.
    _run(f + ["-i", str(d / "good.mp4"), "-map", "0:v",
              "-map", "0:a", "-c:v", "copy", "-c:a", "libopus",
              str(d / "lie.mkv")])
    shutil.copy(d / "lie.mkv", d / "lie.webm")
    shutil.copy(d / "lie.mkv", d / "lie.mp4")
    # Interlaced fields and full-range colour.
    _run(f + ["-f", "lavfi", "-i",
              "testsrc2=size=360x640:rate=30:duration=3"]
         + ["-f", "lavfi", "-i",
                        "sine=frequency=440:duration=3",
                        "-map", "0:v", "-map", "1:a",
                        "-vf", "tinterlace=interleave_top",
                        "-flags", "+ilme+ildct",
                        "-x264opts", "tff=1"] + enc + loud
         + [str(d / "interlaced.mp4")])
    _run(f + ["-f", "lavfi", "-i",
              "testsrc2=size=360x640:rate=30:duration=3",
              "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
              "-map", "0:v", "-map", "1:a", "-vf", "format=yuv420p",
              "-color_range", "pc", "-colorspace", "bt709",
              "-color_primaries", "bt709", "-color_trc", "bt709",
              "-x264opts", "fullrange=on"] + enc + loud
         + [str(d / "fullrange.mp4")])
    # Spanish default subtitle track; repeated-word track.
    (d / "es.srt").write_text(
        "1\n00:00:00,000 --> 00:00:03,000\n"
        "hola mundo esto es la narracion completa\n")
    _run(f + ["-i", str(d / "good.mp4"), "-i", str(d / "es.srt"),
              "-map", "0:v", "-map", "0:a", "-map", "1:s",
              "-c:v", "copy", "-c:a", "copy", "-c:s", "mov_text",
              "-metadata:s:s:0", "language=spa",
              str(d / "subes.mp4")])
    (d / "repeat.srt").write_text(
        "1\n00:00:00,000 --> 00:00:01,500\n"
        "hello hello hello hello hello hello hello hello\n\n"
        "2\n00:00:01,500 --> 00:00:03,000\n"
        "hello hello hello hello hello hello hello hello\n")
    _run(f + ["-i", str(d / "good.mp4"), "-i", str(d / "repeat.srt"),
              "-map", "0:v", "-map", "0:a", "-map", "1:s",
              "-c:v", "copy", "-c:a", "copy", "-c:s", "mov_text",
              str(d / "subrepeat.mp4")])
    # Room-tone bed hiding 1s gaps (known limit).
    _run(f + ["-f", "lavfi", "-i",
              "testsrc2=size=360x640:rate=30:duration=6",
              "-f", "lavfi", "-i",
              "aevalsrc=if(lt(mod(t\\,2)\\,1)\\,"
              "0.5*sin(2*PI*440*t)\\,0):duration=6",
              "-f", "lavfi", "-i",
              "anoisesrc=color=white:duration=6:amplitude=0.02",
              "-filter_complex",
              "[1:a][2:a]amix=inputs=2:normalize=0[a]",
              "-map", "0:v", "-map", "[a]"] + enc
         + ["-c:a", "aac", str(d / "roomtone.mp4")])
    # VFR burst: one frame held 5s, 180 frames in the last
    # second; the average rate is an honest ~30fps.
    _run(f + ["-f", "lavfi", "-i",
              "testsrc2=size=360x640:rate=180:duration=6",
              "-vf", "select='eq(n,0)+gte(t,5)'", *vfr_args()]
         + enc + ["-video_track_timescale", "90000",
                  str(d / "vfrburst.mp4")])
    # Truncated moov (moov at end, file cut in half).
    data = (d / "good.mp4").read_bytes()
    (d / "truncated.mp4").write_bytes(data[:len(data) // 2])
    return d


def _check(media, check):
    claim = parse_claim({"task": "loop156", "checks": [check]})
    claim.base_dir = str(media)
    return run_checks(claim, bundle_dir=str(media / "ev"))[0]


def _legs(result):
    return {c["name"]: c for c in result["checks"]}


def test_dimension_bounds_judge_displayed_dims(media):
    # Displays landscape: portrait claim fails, landscape passes.
    r = _check(media, {"type": "video", "path": "rot.mp4",
                       "width": 360, "height": 640})
    assert not r.passed and "displayed (coded 360)" in \
        " ".join(r.failures), r.failures
    r = _check(media, {"type": "video", "path": "rot.mp4",
                       "width": 640, "height": 360})
    assert r.passed, r.failures
    # Phone clip displaying portrait satisfies the portrait claim.
    r = _check(media, {"type": "video", "path": "landrot.mp4",
                       "width": 360, "height": 640,
                       "aspect_ratio": "9:16"})
    assert r.passed, r.failures
    # SAR display width counts toward exact and min bounds.
    r = _check(media, {"type": "video", "path": "sar.mp4",
                       "width": 720, "height": 640,
                       "min_width": 700, "max_width": 720})
    assert r.passed, r.failures
    # Unrotated control unchanged; coded dims still in evidence.
    r = _check(media, {"type": "video", "path": "good.mp4",
                       "width": 360, "height": 640})
    assert r.passed, r.failures
    assert r.evidence["width"] == 360
    assert r.evidence["display_width"] == 360


def test_presentation_gaps_are_silence_and_black(media):
    info = probe(str(media / "aoffset.mp4"))
    analysis = analyze(info)
    assert analysis.silences and analysis.silences[0].start == 0.0
    assert analysis.silences[0].end > 0.4
    assert analysis.first_sound_at > 0.4
    result = score(analysis, captions_burned=True)
    assert "first sound at 0.00s" not in \
        _legs(result)["hook-delay"]["detail"]
    assert result["audio_start"] > 0.4
    # Late picture: black/frozen head, not 0.00s black.
    info = probe(str(media / "voffset.mp4"))
    analysis = analyze(info)
    assert analysis.blacks and analysis.blacks[0].start == 0.0
    assert analysis.blacks[0].end > 0.8
    result = score(analysis, captions_burned=True)
    assert _legs(result)["black-frames"]["status"] in (
        "warn", "fail")
    # Audio ending early: trailing silence, not a clean tail.
    info = probe(str(media / "atail.mp4"))
    analysis = analyze(info)
    assert analysis.silences and \
        abs(analysis.silences[-1].end - info.duration) < 0.3
    result = score(analysis, captions_burned=True)
    assert _legs(result)["end-tail"]["status"] in ("warn", "fail")
    # No-gap control: no synthesized segments.
    info = probe(str(media / "good.mp4"))
    analysis = analyze(info)
    assert analysis.silences == [] and analysis.blacks == []


def test_presentation_gap_helper_units():
    # Head gap merges with a touching detector segment.
    segs = _with_presentation_gaps(
        [Segment(0.9, 1.4)], start=0.9, end=6.0, duration=6.0)
    assert [(s.start, s.end) for s in segs] == [(0.0, 1.4)]
    # Tail gap; unknown end (0) synthesizes nothing.
    segs = _with_presentation_gaps([], start=0.0, end=5.0,
                                   duration=6.0)
    assert [(s.start, s.end) for s in segs] == [(5.0, 6.0)]
    assert _with_presentation_gaps([], 0.0, 0.0, 6.0) == []
    # Priming-scale offsets are not gaps.
    assert _with_presentation_gaps([], 0.023, 5.98, 6.0) == []


def test_black_strobe_cannot_score_post_ready(media):
    r = _check(media, {"type": "video-score",
                       "path": "blackflash.mp4", "min_score": 85,
                       "captions_burned": True})
    assert not r.passed, r.evidence
    assert r.evidence["score"] <= 84
    leg = next(c for c in r.evidence["checks"]
               if c["name"] == "black-frames")
    assert leg["status"] == "fail" and "% of runtime" in \
        leg["detail"]


def test_container_lie_cannot_score_post_ready(media):
    for name in ("lie.webm", "lie.mp4"):
        r = _check(media, {"type": "video-score", "path": name,
                           "min_score": 85,
                           "captions_burned": True})
        assert not r.passed, (name, r.evidence)
        assert r.evidence["score"] <= 84
        leg = next(c for c in r.evidence["checks"]
                   if c["name"] == "container")
        assert leg["status"] == "fail", (name, leg)
        assert r.evidence["container_format"] == "matroska,webm"
        assert r.evidence["video_codec"] == "h264"
    # Matching container: leg passes, codecs recorded.
    r = _check(media, {"type": "video-score", "path": "good.mp4",
                       "min_score": 85, "captions_burned": True})
    assert r.passed, r.evidence
    leg = next(c for c in r.evidence["checks"]
               if c["name"] == "container")
    assert leg["status"] == "pass"
    assert r.evidence["video_codec"] == "h264"
    assert r.evidence["audio_codec"] == "aac"


def test_evidence_names_range_fields_faststart_subtitle(media):
    r = _check(media, {"type": "video", "path": "fullrange.mp4",
                       "width": 360, "height": 640})
    assert r.passed, r.failures
    assert r.evidence["color_range"] == "pc"
    info = probe(str(media / "fullrange.mp4"))
    result = score(analyze(info), captions_burned=True)
    assert "pc range" in _legs(result)["color-format"]["detail"]
    assert result["color_range"] == "pc"
    # Interlaced: format leg warns and names the fields.
    info = probe(str(media / "interlaced.mp4"))
    assert info.field_order in ("tt", "bb", "tb", "bt")
    result = score(analyze(info), captions_burned=True)
    assert _legs(result)["format"]["status"] == "warn"
    assert "interlaced" in _legs(result)["format"]["detail"]
    assert result["field_order"] == info.field_order
    # Faststart evidence both ways; subtitle language recorded.
    r = _check(media, {"type": "video", "path": "fast.mp4"})
    assert r.evidence["faststart"] is True
    r = _check(media, {"type": "video", "path": "good.mp4"})
    assert r.evidence["faststart"] is False
    r = _check(media, {"type": "video", "path": "subes.mp4"})
    assert r.evidence["subtitle_language"] == "spa"
    assert r.evidence["subtitle_codec"] == "mov_text"
    assert "audio_start" in r.evidence


def _analysis(**kw):
    duration = kw.pop("duration", 6.0)
    info = MediaInfo(
        path=kw.pop("path", "x.mp4"),
        duration=duration,
        width=720, height=1280, fps=30.0, has_audio=True,
        has_video=True, color_transfer="bt709",
        color_primaries="bt709",
        container_format=kw.pop("container_format",
                                "mov,mp4,m4a,3gp,3g2,mj2"),
        video_codec=kw.pop("video_codec", "h264"),
        audio_codec="aac", video_duration=duration,
        audio_duration=duration)
    defaults = {"loudness": {"input_i": "-14", "input_tp": "-2"},
                "peak_db": -2.0, "motion_active_ratio": 0.9}
    defaults.update(kw)
    return Analysis(info=info, **defaults)


def test_score_synthetic_caps():
    # Control post-ready; container leg passes and records.
    r = score(_analysis(), captions_burned=True)
    assert r["score"] >= 85 and \
        _legs(r)["container"]["status"] == "pass"
    # Container lie caps even with everything else perfect.
    r = score(_analysis(path="x.webm",
                        container_format="matroska,webm"),
              captions_burned=True)
    assert _legs(r)["container"]["status"] == "fail"
    assert r["score"] <= 84
    # VP9 inside a matching MP4 container: recorded, not capped
    # (codec choice is the claim's video_codec field).
    r = score(_analysis(video_codec="vp9"), captions_burned=True)
    assert _legs(r)["container"]["status"] == "pass"
    assert r["video_codec"] == "vp9" and r["score"] >= 85
    # Materially black caps; a brief fade in a long video does
    # not (seconds AND ratio).
    r = score(_analysis(blacks=[Segment(0.0, 2.8)]),
              captions_burned=True)
    assert _legs(r)["black-frames"]["status"] == "fail"
    assert r["score"] <= 84
    r = score(_analysis(duration=60.0,
                        blacks=[Segment(0.0, 2.8)]),
              captions_burned=True)
    assert r["score"] >= 85, r


def test_external_engine_caps_loop156():
    def result(checks):
        return {"score": 100, "grade": "post-ready",
                "checks": checks}
    # Container fail from any engine caps.
    assert _cap_static_score(result([
        {"name": "container", "status": "fail"},
        {"name": "captions", "status": "pass"}]))["score"] == 84
    # Black ratio cap needs the span: 2.8s of 6s caps, of 60s
    # does not, unknown duration does not invent one.
    black = [{"name": "black-frames", "status": "fail",
              "detail": "2.80s black"},
             {"name": "captions", "status": "pass"}]
    assert _cap_static_score(result(black),
                             duration=6.0)["score"] == 84
    assert _cap_static_score(result(black),
                             duration=60.0)["score"] == 100
    assert _cap_static_score(result(black))["score"] == 100


def test_known_limits_pinned(media):
    # Room tone at -34dB hides 1s gaps from the -35dB detector.
    info = probe(str(media / "roomtone.mp4"))
    analysis = analyze(info)
    assert analysis.silences == []
    # Repeated-word text satisfies caption timing/density.
    info = probe(str(media / "subrepeat.mp4"))
    analysis = analyze(info)
    assert analysis.subtitle_coverage is not None
    assert analysis.subtitle_coverage > 0.9
    # VFR burst: honest average satisfies min_fps, but the held
    # frame fails not_static.
    r = _check(media, {"type": "video", "path": "vfrburst.mp4",
                       "min_fps": 30})
    assert r.passed, r.failures
    r = _check(media, {"type": "video", "path": "vfrburst.mp4",
                       "min_fps": 30, "not_static": True})
    assert not r.passed
    # Truncated moov: unverifiable, never a pass.
    r = _check(media, {"type": "video", "path": "truncated.mp4"})
    assert not r.passed
