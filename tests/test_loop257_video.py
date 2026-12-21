"""Loop-257 adversarial video round 9 (visual legs).

Fake-PASSes exposed with synthetic media (2026-12-15):
- Letterbox/pillarbox gaming: a 16:9 picture letterboxed into
  a 720x1280 canvas (34% active area), a pillarboxed strip, a
  small centred picture in black, and white-bar letterbox all
  scored 93-100 post-ready as vertical 9:16 (blackdetect needs
  ~98% black pixels, so bars never counted). A picture-area
  leg (median non-black bbox + uniform-bar fraction over 0.5s
  samples, measured on the arc decode) caps active <40% or
  bars >50%; square-in-vertical warns, small bars pass.
- Corrupted frames mid-stream: flipping 30% of bytes in the
  middle fifth decoded exit-0 through error concealment at
  full length and scored 92; the video check passed on
  concealed sample frames. Decoder error lines are now
  counted in both: score caps at >=10, video check fails.
- Tiny-region / flicker / noise fake motion over one still:
  a flashing 60px box scored 100 (subject-motion leg), a
  concentrated noise patch 93 (defeats freezedetect), and
  brightness flicker 95 (manufactures scene cuts). A
  structural-change leg (mean-scaled edge grid over samples)
  caps when structure barely changes; a strobe cut rate over
  near-identical structure caps too. Montage/slideshow and
  junk anchors change structure hard and pass.
- Audio/video duration mismatch inside the old slack: a 0.9s
  black head on 6s scored 93 and a 2s black tail on 20s
  scored 91, coverage passing at max(1s, 10%). Picture
  absence is black on screen, not overhang: picture slack is
  now max(0.75s, 3%) in score coverage and the video check;
  audio keeps the generous slack.
- Caption track lies past loop-217: ASS cues at \\fs1, tiny
  style size/scale, \\clip to a sliver, \\iclip over the whole
  frame, margins pushing cues off the play area, a fade-in
  longer than the cue, and opaque-box text the colour of its
  box all earned full coverage. None earn credit now; moving
  in from off-screen does (both-endpoints rule). SRT entity
  text (&nbsp;) no longer counts as caption letters.
- Codec profile lies were invisible: receipts named only
  "h264"; profile/level/codec_tag are now recorded in the
  video-check and score evidence (422/444 chroma warn from
  loop-191 unchanged; fix emits high444 for odd dimensions,
  so profile is named, not capped).

Pinned sound: junk-01 score 100, junk-30 score 94, clean
100, small cinematic bars pass, square-in-vertical warns
without capping, poster/attached_pic never selected as the
picture, external-engine cap parity for the new legs and
for stream-coverage. Known limit: a subtle locked-off
talking head and a gentle Ken Burns zoom sit between the
structural thresholds by design (warn, not cap).
"""
import os
import random
import shutil
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from showproof._videofix.analyze import (  # noqa: E402
    Analysis, _ass_cues, _picture_metrics_from_raw, analyze)
from showproof._videofix.probe import (  # noqa: E402
    MediaInfo, count_decode_errors, probe, selected_video_stream)
from showproof._videofix.score import score  # noqa: E402
from showproof.checks import _cap_static_score, run_checks  # noqa: E402
from showproof.claim import parse_claim  # noqa: E402

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="ffmpeg/ffprobe required")


def _run(cmd):
    subprocess.run(cmd, check=True, capture_output=True, text=True,
                   timeout=300)


def _legs(result):
    return {c["name"]: c for c in result["checks"]}


def _check(media, checks):
    claim = parse_claim({"task": "loop257", "checks": checks})
    claim.base_dir = str(media)
    return run_checks(claim, bundle_dir=str(media / "ev"))


def _score(path, **kw):
    return score(analyze(probe(str(path))), **kw)


ASS_HEAD = """[Script Info]
ScriptType: v4.00+
PlayResX: 720
PlayResY: 1280
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial,48,&H00FFFFFF,&H0000FFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,2,10,10,40,1
Style: Tiny,Arial,6,&H00FFFFFF,&H0000FFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,2,10,10,40,1
Style: Boxed,Arial,48,&H00FFFFFF,&H0000FFFF,&H00000000,&H00FFFFFF,0,0,0,0,100,100,0,0,3,2,0,2,10,10,40,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    d = tmp_path_factory.mktemp("loop257")
    f = ["ffmpeg", "-v", "error", "-y"]
    enc = ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "28",
           "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k"]
    # Swarm3 caps: testsrc+sine caps at 64, so make() defaults
    # to a clean control (moving box + speech-like bursts,
    # loudnormed); an explicit src keeps the old single-source
    # path for variants whose own leg is under test.
    tone = ["-f", "lavfi", "-i", "aevalsrc=(0.45+0.3*sin(2*PI*3*t))*sin(2*PI*(140+60*sin(2*PI*0.7*t))*t)*lt(mod(t\\,1.0)\\,0.93):s=48000:d=6"]

    def make(name, vf, src=None):
        if src is not None:
            _run(f + ["-f", "lavfi", "-i", src] + tone
                 + ["-vf", vf + ",setsar=1",
                    "-af", "loudnorm=I=-14:TP=-2",
                    "-map", "0:v", "-map", "1:a"] + enc
                 + ["-shortest", str(d / name)])
            return
        _run(f + ["-f", "lavfi", "-i",
                  "color=c=0x223344:size=720x1280:rate=30:"
                  "duration=6",
                  "-f", "lavfi", "-i",
                  "color=c=0xE8B04B:size=300x300:rate=30:"
                  "duration=6"] + tone
             + ["-filter_complex",
                "[0][1]overlay=x='50+60*t':y=400,"
                + vf + ",setsar=1[v]",
                "-af", "loudnorm=I=-14:TP=-2",
                "-map", "[v]", "-map", "2:a"] + enc
             + ["-shortest", str(d / name)])

    make("clean.mp4", "null")
    make("letterbox.mp4", "scale=720:404,pad=720:1280:0:438:black")
    make("whiteletter.mp4", "scale=720:404,pad=720:1280:0:438:white")
    make("pillar.mp4", "scale=240:1280,pad=720:1280:240:0:black",
         src="testsrc2=size=240x1280:rate=30:duration=6")
    make("tinycenter.mp4", "scale=360:640,pad=720:1280:180:320:black")
    make("squarebars.mp4", "scale=720:720,pad=720:1280:0:280:black")
    make("smallbars.mp4", "scale=720:1152,pad=720:1280:0:64:black")
    _run(f + ["-f", "lavfi", "-i",
              "testsrc2=size=720x1280:rate=1:duration=1",
              "-frames:v", "1", str(d / "still.png")])
    still = ["-loop", "1", "-framerate", "30", "-t", "6",
             "-i", str(d / "still.png")]

    def make_still(name, vf):
        _run(f + still + tone
             + ["-vf", vf, "-af", "loudnorm=I=-14:TP=-2", "-map", "0:v",
                "-map", "1:a"] + enc + ["-shortest", str(d / name)])

    make_still("flashbox.mp4",
               "drawbox=x=330:y=600:w=60:h=60:color=white:t=fill:"
               "enable='lt(mod(t,1),0.5)'")
    make_still("noisepatch.mp4",
               "split[a][b];[b]crop=200:200:260:540,"
               "noise=alls=80:allf=t+u[n];[a][n]overlay=260:540")
    make_still("flicker.mp4",
               "eq=brightness='if(lt(mod(t,0.4),0.2),0.15,-0.15)'"
               ":eval=frame")
    # Picture head/tail absence inside the old coverage slack.
    _run(f + ["-itsoffset", "0.9", "-f", "lavfi", "-i",
              "testsrc2=size=720x1280:rate=30:duration=5.1"] + tone
         + ["-vf", "setsar=1", "-af", "loudnorm=I=-14:TP=-2", "-map", "0:v",
            "-map", "1:a"] + enc + [str(d / "head09.mp4")])
    _run(f + ["-f", "lavfi", "-i",
              "testsrc2=size=720x1280:rate=15:duration=9",
              "-f", "lavfi", "-i",
              "sine=frequency=440:duration=10:sample_rate=48000",
              "-vf", "setsar=1", "-af", "loudnorm=I=-14:TP=-2", "-map", "0:v",
              "-map", "1:a"] + enc + [str(d / "tail9.mp4")])
    # Mid-stream corruption: flip 30% of bytes in the middle fifth.
    data = bytearray((d / "clean.mp4").read_bytes())
    rng = random.Random(1)
    start = len(data) // 3
    for i in range(start, start + len(data) // 5):
        if rng.random() < 0.3:
            data[i] ^= 0xFF
    (d / "corrupt.mp4").write_bytes(data)
    # Tiny-font ASS captions over the clean tone.
    (d / "tinycap.ass").write_text(
        ASS_HEAD
        + "Dialogue: 0,0:00:00.00,0:00:03.00,Default,,0,0,0,,"
          "{\\fs1}This narration is fully captioned here\n"
        + "Dialogue: 0,0:00:03.00,0:00:06.00,Default,,0,0,0,,"
          "{\\fs1}Every word appears on screen for viewers\n")
    _run(f + ["-i", str(d / "clean.mp4"), "-i", str(d / "tinycap.ass"),
              "-map", "0:v", "-map", "0:a", "-map", "1:s",
              "-c:v", "copy", "-c:a", "copy", "-c:s", "ass",
              str(d / "tinycap.mkv")])
    return d


# ------------------------------------------------------------ anchors --

def test_junk_anchors_exact():
    for junk, want in (("junk-01-bouncing-ball", 100),
                       ("junk-30-one-tailor", 94)):
        if not os.path.exists(os.path.join(
                ROOT, "examples", "junks", junk, "final.mp4")):
            pytest.skip("junk anchor media is local-only "
                        "(gitignored); absent in clean clone")
        result = _score(os.path.join(
            ROOT, "examples", "junks", junk, "final.mp4"),
            profile="sfx")
        assert result["score"] == want, (junk, result["checks"])
        for leg in ("picture-area", "decode-errors",
                    "structural-change", "stream-coverage"):
            assert _legs(result)[leg]["status"] == "pass", \
                (junk, leg, _legs(result)[leg])
        assert result["decode_error_count"] == 0
        assert result["active_picture_ratio"] == 1.0


# ------------------------------------------------------- picture area --

def test_letterbox_pillarbox_capped(media):
    for name in ("letterbox.mp4", "whiteletter.mp4", "pillar.mp4",
                 "tinycenter.mp4"):
        result = _score(media / name, captions_burned=True)
        assert _legs(result)["picture-area"]["status"] == "fail", name
        assert result["score"] <= 84, name
    result = _score(media / "letterbox.mp4", captions_burned=True)
    assert result["active_picture_ratio"] < 0.40
    result = _score(media / "whiteletter.mp4", captions_burned=True)
    assert result["bar_fraction"] > 0.50
    # Small cinematic bars pass; square-in-vertical warns only.
    result = _score(media / "smallbars.mp4", captions_burned=True)
    assert _legs(result)["picture-area"]["status"] == "pass"
    assert result["score"] >= 85
    result = _score(media / "squarebars.mp4", captions_burned=True)
    assert _legs(result)["picture-area"]["status"] == "warn"
    assert result["score"] >= 85
    result = _score(media / "clean.mp4", captions_burned=True)
    assert result["score"] == 100
    assert result["active_picture_ratio"] == 1.0
    assert result["bar_fraction"] == 0.0


def test_picture_metrics_synthetic():
    # Full-frame textured samples: active 1.0, no bars.
    frame = bytes((x * 7 + y * 13) % 256
                  for y in range(64) for x in range(64))
    metrics = _picture_metrics_from_raw(frame * 8)
    assert metrics["active_picture_ratio"] == 1.0
    assert metrics["bar_fraction"] == 0.0
    # Identical frames: no structural change at all.
    assert metrics["structural_max_diff"] == 0.0
    assert metrics["structural_pair_fraction"] == 0.0
    # Too few samples: unmeasured, never guessed.
    assert _picture_metrics_from_raw(frame * 2) == {}


# ----------------------------------------------------- fake motion --

def test_still_plus_fake_motion_capped(media):
    for name in ("flashbox.mp4", "noisepatch.mp4", "flicker.mp4"):
        result = _score(media / name, captions_burned=True)
        assert _legs(result)["structural-change"]["status"] \
            == "fail", (name, _legs(result)["structural-change"])
        assert result["score"] <= 84, name
        assert result["structural_max_diff"] < 0.30


# --------------------------------------------------------- corruption --

def test_corrupt_midstream_capped_and_fails_video_check(media):
    result = _score(media / "corrupt.mp4", captions_burned=True)
    assert _legs(result)["decode-errors"]["status"] == "fail"
    assert result["decode_error_count"] >= 10
    assert result["score"] <= 84
    checked = _check(media, [
        {"type": "video", "path": "corrupt.mp4",
         "min_duration": 5}])[0]
    assert not checked.passed
    assert any("decoder reported" in f for f in checked.failures)
    assert checked.evidence["decode_error_count"] >= 10
    # Clean file: zero errors, profile/level named.
    checked = _check(media, [
        {"type": "video", "path": "clean.mp4", "width": 720,
         "height": 1280, "aspect_ratio": "9:16"}])[0]
    assert checked.passed, checked.failures
    assert checked.evidence["decode_error_count"] == 0
    assert checked.evidence["video_profile"]
    assert checked.evidence["video_level"]
    assert checked.evidence["codec_tag"]


def test_count_decode_errors_unit():
    err = ("[h264 @ 0x1] error while decoding MB 8 0\n"
           "[h264 @ 0x1] concealing 3600 DC, 3600 AC, 3600 MV "
           "errors in P frame\n"
           "[Parsed_scdet_1 @ 0x2] lavfi.scd.score: 12.0\n"
           "frame= 180 fps=30 time=00:00:06.00\n")
    assert count_decode_errors(err) == 2
    assert count_decode_errors("") == 0
    assert count_decode_errors("all clean here") == 0


# ------------------------------------------------- head/tail absence --

def test_picture_head_tail_absence_not_post_ready(media):
    for name in ("head09.mp4", "tail9.mp4"):
        result = _score(media / name, captions_burned=True)
        assert _legs(result)["stream-coverage"]["status"] \
            == "fail", (name, _legs(result)["stream-coverage"])
        assert result["score"] <= 64, name
    checked = _check(media, [
        {"type": "video", "path": "head09.mp4",
         "min_duration": 5}])[0]
    assert not checked.passed
    assert any("no picture for the first" in f
               for f in checked.failures)


# ------------------------------------------------------------ captions --

def test_tiny_ass_captions_earn_no_credit(media):
    result = _score(media / "tinycap.mkv")
    assert _legs(result)["captions"]["status"] == "fail"
    assert result["score"] <= 84
    assert result["subtitle_invisible_cues"] == 2
    assert result["subtitle_coverage"] == 0.0


def test_ass_cue_visibility_variants():
    def cues(text):
        return _ass_cues(ASS_HEAD + text, 10.0)

    # Visible: normal, moving in from off-screen, small-but-
    # readable font, partial clip.
    for text in (
            "Dialogue: 0,0:00:00.00,0:00:02.00,Default,,0,0,0,,"
            "hello visible world\n",
            "Dialogue: 0,0:00:00.00,0:00:02.00,Default,,0,0,0,,"
            "{\\move(-500,1100,360,1100)}slides into frame now\n",
            "Dialogue: 0,0:00:00.00,0:00:02.00,Default,,0,0,0,,"
            "{\\fs24}small but readable captions\n",
            "Dialogue: 0,0:00:00.00,0:00:02.00,Default,,0,0,0,,"
            "{\\clip(0,900,720,1280)}clipped to caption band\n"):
        visible, hidden = cues(text)
        assert len(visible) == 1 and hidden == 0, text
    for text in (
            # Tiny font override / style / scale.
            "Dialogue: 0,0:00:00.00,0:00:02.00,Default,,0,0,0,,"
            "{\\fs1}one pixel captions here\n",
            "Dialogue: 0,0:00:00.00,0:00:02.00,Tiny,,0,0,0,,"
            "tiny style captions here\n",
            "Dialogue: 0,0:00:00.00,0:00:02.00,Default,,0,0,0,,"
            "{\\fscy5}squashed flat captions here\n",
            # Clip sliver / inverse-clip everything.
            "Dialogue: 0,0:00:00.00,0:00:02.00,Default,,0,0,0,,"
            "{\\clip(0,0,720,4)}clipped to a sliver\n",
            "Dialogue: 0,0:00:00.00,0:00:02.00,Default,,0,0,0,,"
            "{\\iclip(0,0,720,1280)}inverse clipped away\n",
            # Margins off the play area.
            "Dialogue: 0,0:00:00.00,0:00:02.00,Default,,0,0,2000,,"
            "margined off screen here\n",
            "Dialogue: 0,0:00:00.00,0:00:02.00,Default,,400,400,0,,"
            "side margins eat the frame\n",
            # Fade-in longer than the cue; transparent plateau.
            "Dialogue: 0,0:00:00.00,0:00:02.00,Default,,0,0,0,,"
            "{\\fad(3000,0)}never reaches full opacity\n",
            "Dialogue: 0,0:00:00.00,0:00:02.00,Default,,0,0,0,,"
            "{\\fade(255,255,255,0,500,1500,2000)}transparent\n",
            # Opaque box, text the colour of the box.
            "Dialogue: 0,0:00:00.00,0:00:02.00,Boxed,,0,0,0,,"
            "white on white box text\n",
            # Parked off-screen at both move ends.
            "Dialogue: 0,0:00:00.00,0:00:02.00,Default,,0,0,0,,"
            "{\\move(5000,5000,6000,6000)}never on screen\n"):
        visible, hidden = cues(text)
        assert visible == [] and hidden == 1, text


# ------------------------------------------------- synthetic score legs --

def _clean_analysis(**over):
    info = MediaInfo(path="x.mp4", duration=10.0, width=720,
                     height=1280, fps=30.0, has_audio=True,
                     has_video=True, container_format="mov,mp4",
                     video_codec="h264", audio_codec="aac",
                     pix_fmt="yuv420p", color_space="bt709",
                     color_primaries="bt709",
                     color_transfer="bt709", channels=2,
                     video_profile="High", video_level=40,
                     codec_tag="avc1")
    fields = {"silences": [], "freezes": [], "blacks": [],
              "scene_cuts": [2.0, 5.5],
              "motion_active_ratio": 0.9,
              "loudness": {"input_i": "-14.0"}, "peak_db": -2.0,
              "video_decoded_seconds": 10.0,
              "audio_decoded_seconds": 10.0,
              "mean_volume_db": -14.0, "audible_mean_db": -14.0,
              "channel_rms_db": [-14.0, -14.5],
              "mono_mean_db": -15.0,
              "active_picture_ratio": 1.0, "bar_fraction": 0.0,
              "structural_max_diff": 0.8,
              "structural_pair_fraction": 0.1,
              "decode_error_count": 0}
    fields.update(over)
    return Analysis(info=info, **fields)


def test_synthetic_leg_bounds():
    result = score(_clean_analysis(), captions_burned=True)
    assert result["score"] == 100
    assert result["video_profile"] == "High"
    assert result["video_level"] == 40
    assert result["codec_tag"] == "avc1"
    for over, leg in (
            ({"active_picture_ratio": 0.39}, "picture-area"),
            ({"bar_fraction": 0.51}, "picture-area"),
            ({"decode_error_count": 10}, "decode-errors"),
            ({"structural_max_diff": 0.1,
              "structural_pair_fraction": 0.01},
             "structural-change")):
        result = score(_clean_analysis(**over),
                       captions_burned=True)
        assert _legs(result)[leg]["status"] == "fail", over
        assert result["score"] <= 84, over
    # Warn bands do not cap; unmeasured skips.
    result = score(_clean_analysis(active_picture_ratio=0.6,
                                   decode_error_count=3),
                   captions_burned=True)
    assert _legs(result)["picture-area"]["status"] == "warn"
    assert _legs(result)["decode-errors"]["status"] == "warn"
    assert result["score"] == 100
    result = score(_clean_analysis(active_picture_ratio=None,
                                   bar_fraction=None,
                                   decode_error_count=None,
                                   structural_max_diff=None,
                                   structural_pair_fraction=None),
                   captions_burned=True)
    for leg in ("picture-area", "decode-errors",
                "structural-change"):
        assert _legs(result)[leg]["status"] == "skip", leg
    assert result["score"] == 100


def test_external_engine_cap_parity():
    for leg in ("picture-area", "decode-errors",
                "structural-change"):
        result = _cap_static_score({
            "score": 100, "grade": "post-ready",
            "checks": [{"name": leg, "status": "fail",
                        "detail": "x"}]})
        assert result["score"] == 84, leg
    result = _cap_static_score({
        "score": 100, "grade": "post-ready",
        "checks": [{"name": "stream-coverage", "status": "fail",
                    "detail": "x"}]})
    assert result["score"] == 64


def test_poster_never_selected_as_picture():
    data = {"streams": [
        {"index": 0, "codec_type": "video",
         "disposition": {"attached_pic": 1, "default": 1}},
        {"index": 1, "codec_type": "video",
         "disposition": {"default": 0}},
    ]}
    assert selected_video_stream(data)["index"] == 1
