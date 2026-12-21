"""Loop-296 adversarial video round 10 (visual/structural legs).

Fake-PASSes exposed with synthetic media (2026-12-15):
- Frame-rate lies: 2/5 unique fps duplicated into a 30fps
  container scored 100 with frame-rate PASS (the honest 5fps
  file fails that leg at 97, so the disguise gained points) and
  satisfied a video check's min_fps 24; a VFR file at 90fps for
  1s + 18fps for 5s averaged 30 and scored 100. Consecutive-
  frame diffs + pts intervals now measure effective (unique)
  fps, duplicate ratio and time-weighted fps on the combined
  decode: the score frame-rate leg judges the picture-change
  rate, and min_fps fails the extreme disguise (effective under
  a quarter of the claim, most frames duplicated). Animation
  on twos warns like an honest 15; junk anchors (12%/21%
  duplicates, effective 26/24) keep their pass and scores.
- Interlaced claiming progressive: tinterlaced content tagged
  progressive scored 100 while the honestly tagged twin warned
  at 96. idet field detection rides the detect branch; format
  warns either way and names the lie.
- Anamorphic SAR gaming resolution: coded 180x1280 at SAR 4:1
  displays 720x1280 and passed format as 720p vertical at a
  quarter of the horizontal resolution. SAR past 2.5x warns in
  format and names coded dims; SAR 2:1 (cinema) passes. SAR and
  rotation are now in both receipts.
- Colour-range tag lies: full-range pixels tagged limited and
  limited pixels tagged full both scored a clean SDR pass.
  Y-plane boundary pileups (>=2% past the limited boundary, or
  parked on 16/235 with nothing outside) warn in color-format;
  content that never reaches black/white proves nothing and
  stays a named pass. A bt2020 matrix with unspecified
  primaries also warned nothing (the mismatch check needs both
  tags); it warns as wide gamut now. 10-bit planes are excluded
  from the 8-bit boundary reading.
- Frozen padding head/tail/middle: 1.5-1.9s frozen on a 6s
  short (25-31%) scored 92 post-ready under the old
  >2s-and->25% cap bar, while the same seconds black capped.
  The frozen cap is now the black cap's bar (>1s and >15%),
  in the vendored leg and the external-engine parity cap.
- Empty caption track: an ASS track with zero cues read as
  "not text-measurable" (bitmap wording); a text track that
  decodes to no cues is measured 0% coverage now.

Pinned sound: junk-01 score 100 / junk-30 score 94 exact,
multi-stream default-black judged (not the good non-default),
tkhd display-size and mvhd duration patches ignored by the
checker (coded dims/container span judged), edit-list trim
fails coverage, timestamp gap freezes and caps, attached-pic
exclusion and SAR/rotation display dims (earlier rounds),
gibberish/repeated caption text still satisfies density
(caption correctness is not judged, loop-156 known limit),
grain over duplicated frames defeats the exact-duplicate test
(film-grain stop-motion look; structural-change judges grain
over a still), upscaled/blurred picture still scores (softness
is indistinguishable from intentional soft/pixel styles --
coded dims and SAR are named, taste stays the owner's eye),
looped-segment repetition is not detected (a loop is a legit
format). Known limit: effective fps is a picture-change rate,
so a locked-off shot with tiny movement reads lower than the
container rate; the duplicate-ratio gate keeps flat animation
passing, and only the extreme min_fps disguise fails outright.
"""
import os
import shutil
import struct
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from showproof._videofix.analyze import (  # noqa: E402
    Analysis, _parse_frame_timing, _parse_idet, _parse_y_range,
    analyze)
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


def _legs(result):
    return {c["name"]: c for c in result["checks"]}


def _check(media, check):
    claim = parse_claim({"task": "loop296", "checks": [check]})
    claim.base_dir = str(media)
    return run_checks(claim, bundle_dir=str(media / "ev"))[0]


def _score(path, **kw):
    return score(analyze(probe(str(path))), **kw)


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    d = tmp_path_factory.mktemp("loop296")
    f = ["ffmpeg", "-v", "error", "-y"]
    enc = ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "30",
           "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k"]
    # Swarm3 caps: testsrc+sine caps at 64. Speech-like bursts
    # everywhere; clean/twos also get an honest moving-box
    # picture (honest_rate) so their post-ready pins test the
    # frame-rate leg, not the caps.
    tone = ["-f", "lavfi", "-i", "aevalsrc=(0.45+0.3*sin(2*PI*3*t))*sin(2*PI*(140+60*sin(2*PI*0.7*t))*t)*lt(mod(t\\,1.0)\\,0.93):s=48000:d=4"]

    def make(name, src, vf, extra=(), enc_override=None,
             honest_rate=None):
        if honest_rate is not None:
            _run(f + ["-f", "lavfi", "-i",
                      "color=c=0x223344:size=720x1280:"
                      f"rate={honest_rate}:duration=4",
                      "-f", "lavfi", "-i",
                      "color=c=0xE8B04B:size=300x300:"
                      f"rate={honest_rate}:duration=4"] + tone
                 + ["-filter_complex",
                    "[0][1]overlay=x='50+90*t':y=400,"
                    + vf + "[v]",
                    "-af", "loudnorm=I=-14:TP=-2",
                    "-map", "[v]", "-map", "2:a"]
                 + (enc_override or enc)
                 + list(extra) + ["-shortest", str(d / name)])
            return
        _run(f + ["-f", "lavfi", "-i", src] + tone
             + ["-vf", vf, "-af", "loudnorm=I=-14:TP=-2",
                "-map", "0:v",
                "-map", "1:a"] + (enc_override or enc)
             + list(extra) + ["-shortest", str(d / name)])

    src = "testsrc2=size=720x1280:rate=30:duration=4"
    make("clean.mp4", src, "setsar=1", honest_rate=30)
    make("dup5.mp4", "testsrc2=size=720x1280:rate=5:duration=4",
         "fps=30,setsar=1")
    make("dup15.mp4", "testsrc2=size=720x1280:rate=15:duration=4",
         "fps=30,setsar=1", honest_rate=15)
    make("honest5.mp4", "testsrc2=size=720x1280:rate=5:duration=4",
         "setsar=1")
    # VFR: 60 frames in 0.67s (90fps), 60 over 3.33s (18fps);
    # avg_frame_rate reads an honest-looking 30.
    _run(f + ["-f", "lavfi", "-i", src] + tone
         + ["-vf", "setpts='if(lt(N,60),N/90,0.667+(N-60)/18)/TB',"
                   "setsar=1",
            "-af", "loudnorm=I=-14:TP=-2", "-map", "0:v", "-map", "1:a",
            *vfr_args()] + enc + [str(d / "vfr.mkv")])
    make("comb_prog.mp4",
         "testsrc2=size=720x1280:rate=60:duration=4",
         "tinterlace=mode=interleave_top,setfield=prog,setsar=1")
    make("sar4.mp4", "testsrc2=size=180x1280:rate=30:duration=4",
         "setsar=4")
    make("sar2.mp4", "testsrc2=size=360x1280:rate=30:duration=4",
         "setsar=2")
    make("frozen_tail.mp4",
         "testsrc2=size=720x1280:rate=30:duration=2.8",
         "tpad=stop_duration=1.2:stop_mode=clone,setsar=1")
    # Range lies over black/white/grey boxes (pileup content).
    bw = ("drawbox=x=100:y=200:w=300:h=300:color=white:t=fill,"
          "drawbox=x=100:y=700:w=300:h=300:color=gray:t=fill")
    for name, conv, tag in (
            ("bw_full_tagtv", "scale=in_range=tv:out_range=pc", "tv"),
            ("bw_full_tagpc", "scale=in_range=tv:out_range=pc", "pc"),
            ("bw_lim_tagpc", "scale=in_range=tv:out_range=tv", "pc"),
            ("bw_lim_tagtv", "scale=in_range=tv:out_range=tv", "tv")):
        make(name + ".mp4",
             "color=c=black:size=720x1280:rate=30:duration=4",
             f"{bw},{conv},format=yuv420p,"
             f"setparams=range={tag}:color_primaries=bt709:"
             f"color_trc=bt709:colorspace=bt709,setsar=1")
    # bt2020 matrix, unspecified primaries, 10-bit.
    make("bt2020matrix.mp4", src,
         "format=yuv420p10le,setparams=range=tv:"
         "color_primaries=unknown:color_trc=unknown:"
         "colorspace=bt2020nc,setsar=1",
         enc_override=["-c:v", "libx264", "-preset", "ultrafast",
                       "-crf", "30", "-profile:v", "high10",
                       "-pix_fmt", "yuv420p10le", "-c:a", "aac",
                       "-b:a", "160k"])
    # Empty ASS caption track over the clean picture.
    (d / "empty.ass").write_text(
        "[Script Info]\nScriptType: v4.00+\n[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, "
        "SecondaryColour, OutlineColour, BackColour, Bold, "
        "Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, "
        "Angle, BorderStyle, Outline, Shadow, Alignment, "
        "MarginL, MarginR, MarginV, Encoding\n"
        "Style: Default,Arial,48,&H00FFFFFF,&H0000FFFF,"
        "&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,2,"
        "10,10,40,1\n[Events]\nFormat: Layer, Start, End, "
        "Style, Name, MarginL, MarginR, MarginV, Effect, Text\n")
    _run(f + ["-i", str(d / "clean.mp4"), "-i", str(d / "empty.ass"),
              "-map", "0:v", "-map", "0:a", "-map", "1:s",
              "-c:v", "copy", "-c:a", "copy", "-c:s", "ass",
              str(d / "cap_empty.mkv")])
    # Multi-stream: black default, good non-default.
    _run(f + ["-i", str(d / "clean.mp4"), "-f", "lavfi", "-i",
              "color=c=black:size=720x1280:rate=30:duration=4",
              "-map", "0:v", "-map", "1:v", "-map", "0:a",
              "-c:v:0", "copy", "-c:v:1", "libx264",
              "-preset", "ultrafast", "-pix_fmt", "yuv420p",
              "-c:a", "copy", "-disposition:v:0", "0",
              "-disposition:v:1", "default",
              str(d / "multi_black_default.mkv")])
    # tkhd display-size lie on a landscape file + mvhd duration
    # lie on the clean file: both ignored by the checker.
    make("landscape.mp4",
         "testsrc2=size=1280x720:rate=30:duration=4", "setsar=1")
    data = bytearray((d / "landscape.mp4").read_bytes())
    idx = data.find(b"tkhd")
    size = struct.unpack(">I", data[idx - 4:idx])[0]
    struct.pack_into(">II", data, idx - 4 + size - 8,
                     720 << 16, 1280 << 16)
    (d / "tkhd_lie.mp4").write_bytes(data)
    data = bytearray((d / "clean.mp4").read_bytes())
    idx = data.find(b"mvhd")
    timescale = struct.unpack(">I", data[idx + 16:idx + 20])[0]
    struct.pack_into(">I", data, idx + 20, timescale * 60)
    (d / "mvhd60.mp4").write_bytes(data)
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
        assert _legs(result)["frame-rate"]["status"] == "pass"
        assert _legs(result)["format"]["status"] == "pass"
        assert result["effective_fps"] > 20
        assert result["duplicate_frame_ratio"] < 0.35
        assert result["interlaced_ratio"] == 0.0


# --------------------------------------------------------- frame rate --

def test_duplicated_frames_frame_rate_parity(media):
    clean = _score(media / "clean.mp4", captions_burned=True)
    assert clean["score"] == 100, clean["checks"]
    assert clean["effective_fps"] == pytest.approx(30, abs=1)
    dup = _score(media / "dup5.mp4", captions_burned=True)
    honest = _score(media / "honest5.mp4", captions_burned=True)
    # The disguise gains nothing over the honest file.
    assert _legs(dup)["frame-rate"]["status"] == "fail"
    assert "unique fps" in _legs(dup)["frame-rate"]["detail"]
    assert dup["score"] == honest["score"], (dup, honest)
    assert dup["effective_fps"] == pytest.approx(5, abs=1)
    assert dup["duplicate_frame_ratio"] > 0.7
    # Animation on twos warns like an honest 15, no cap.
    twos = _score(media / "dup15.mp4", captions_burned=True)
    assert _legs(twos)["frame-rate"]["status"] == "warn"
    assert twos["score"] >= 85


def test_vfr_burst_time_weighted_warns(media):
    result = _score(media / "vfr.mkv", captions_burned=True)
    leg = _legs(result)["frame-rate"]
    assert leg["status"] == "warn", leg
    assert "time-weighted" in leg["detail"]
    assert result["time_weighted_fps"] < 20
    assert result["max_frame_gap"] < 0.2


def test_min_fps_extreme_duplication_fails(media):
    bad = _check(media, {"type": "video", "path": "dup5.mp4",
                         "min_fps": 24})
    assert not bad.passed, bad.evidence
    assert any("effective fps" in x for x in bad.failures)
    assert bad.evidence["effective_fps"] == pytest.approx(5, abs=1)
    assert bad.evidence["duplicate_frame_ratio"] > 0.7
    # On-twos and clean satisfy min_fps; the rate is named.
    for name in ("dup15.mp4", "clean.mp4"):
        good = _check(media, {"type": "video", "path": name,
                              "min_fps": 24})
        assert good.passed, (name, good.failures)
        assert good.evidence["effective_fps"] > 12
        assert "sample_aspect_ratio" in good.evidence
        assert "rotation" in good.evidence


def test_frame_timing_parsers():
    err = "\n".join(
        f"[metadata@unique @ 0x1] frame:{i} pts_time:{i / 30:.4f}\n"
        f"[metadata@unique @ 0x1] lavfi.signalstats.YAVG="
        f"{2.0 if i % 6 == 0 else 0.01}"
        for i in range(180))
    metrics = _parse_frame_timing(err, duration=6.0)
    assert metrics["effective_fps"] == pytest.approx(5.2, abs=0.3)
    assert metrics["duplicate_frame_ratio"] > 0.8
    assert metrics["time_weighted_fps"] == pytest.approx(30, abs=1)
    assert _parse_frame_timing("", 6.0) == {}
    idet = ("Multi frame detection: TFF: 0 BFF: 0 Progressive: 0 "
            "Undetermined: 0\n"
            "Multi frame detection: TFF: 90 BFF: 0 "
            "Progressive: 10 Undetermined: 80\n")
    assert _parse_idet(idet)["interlaced_ratio"] == \
        pytest.approx(0.9)
    assert _parse_idet("nothing") == {}
    yrange = ("[metadata@ylow @ 0x1] lavfi.signalstats.YAVG=127.5\n"
              "[metadata@y16 @ 0x1] lavfi.signalstats.YAVG=0\n")
    parsed = _parse_y_range(yrange)
    assert parsed["y_low_fraction"] == pytest.approx(0.5)
    assert parsed["y_16_fraction"] == 0.0


# ------------------------------------------------- fields / SAR / range --

def test_interlaced_tagged_progressive_warns(media):
    result = _score(media / "comb_prog.mp4", captions_burned=True)
    leg = _legs(result)["format"]
    assert leg["status"] == "warn", leg
    assert "interlaced fields detected" in leg["detail"]
    assert result["interlaced_ratio"] >= 0.5
    clean = _score(media / "clean.mp4", captions_burned=True)
    assert _legs(clean)["format"]["status"] == "pass"
    assert clean["interlaced_ratio"] == 0.0


def test_extreme_sar_warns_cinema_sar_passes(media):
    result = _score(media / "sar4.mp4", captions_burned=True)
    leg = _legs(result)["format"]
    assert leg["status"] == "warn", leg
    assert "coded 180x1280" in leg["detail"]
    assert result["coded_width"] == 180
    assert result["sample_aspect_ratio"] == "4:1"
    cinema = _score(media / "sar2.mp4", captions_burned=True)
    assert _legs(cinema)["format"]["status"] == "pass", \
        _legs(cinema)["format"]
    # Video check: displayed dims judged, stretch named.
    checked = _check(media, {"type": "video", "path": "sar4.mp4",
                             "width": 720, "height": 1280})
    assert checked.passed, checked.failures
    assert checked.evidence["width"] == 180
    assert checked.evidence["sample_aspect_ratio"] == "4:1"


def test_range_tag_lies_warn(media):
    for name in ("bw_full_tagtv", "bw_lim_tagpc"):
        result = _score(media / f"{name}.mp4",
                        captions_burned=True)
        leg = _legs(result)["color-format"]
        assert leg["status"] == "warn", (name, leg)
        assert "range" in leg["detail"]
    for name in ("bw_full_tagpc", "bw_lim_tagtv"):
        result = _score(media / f"{name}.mp4",
                        captions_burned=True)
        leg = _legs(result)["color-format"]
        assert leg["status"] == "pass", (name, leg)
    # bt2020 matrix alone warns; 10-bit luma is not misread as
    # a range pileup.
    result = _score(media / "bt2020matrix.mp4",
                    captions_burned=True)
    leg = _legs(result)["color-format"]
    assert leg["status"] == "warn", leg
    assert "bt2020 colour matrix" in leg["detail"]
    assert "full-range pixels" not in leg["detail"]


# ------------------------------------------------------ frozen / caps --

def test_frozen_padding_caps(media):
    result = _score(media / "frozen_tail.mp4",
                    captions_burned=True)
    assert _legs(result)["frozen-frames"]["status"] == "fail"
    assert "capped" in _legs(result)["frozen-frames"]["detail"]
    assert result["score"] <= 84, result["checks"]


def test_external_frozen_cap_parity():
    def result(pct):
        return {"score": 100, "grade": "post-ready", "checks": [
            {"name": "frozen-frames", "status": "fail",
             "detail": f"{pct}% frozen (want <=5%)"}]}
    # 25% of 6s = 1.5s frozen padding caps (was: needed >2s).
    assert _cap_static_score(result(25), duration=6.0)["score"] \
        == 84
    # 10% of 6s and 25% of 3s stay uncapped leg failures.
    assert _cap_static_score(result(10), duration=6.0)["score"] \
        == 100
    assert _cap_static_score(result(25), duration=3.0)["score"] \
        == 100


# --------------------------------------------------- captions / streams --

def test_empty_caption_track_measured_zero(media):
    result = _score(media / "cap_empty.mkv")
    leg = _legs(result)["captions"]
    assert leg["status"] == "fail", leg
    assert "0 visible cues" in leg["detail"]
    assert "not text-measurable" not in leg["detail"]
    assert result["subtitle_coverage"] == 0.0
    assert result["score"] <= 84


def test_default_stream_and_container_lies_pinned(media):
    # The black default stream is judged, not the good one.
    result = _score(media / "multi_black_default.mkv",
                    captions_burned=True)
    assert _legs(result)["black-frames"]["status"] == "fail"
    assert result["score"] <= 84
    # tkhd display-size patch does not turn landscape vertical.
    checked = _check(media, {"type": "video", "path": "tkhd_lie.mp4",
                             "width": 720, "height": 1280})
    assert not checked.passed
    assert checked.evidence["width"] == 1280
    # mvhd duration patch does not inflate the span.
    checked = _check(media, {"type": "video", "path": "mvhd60.mp4",
                             "max_duration": 10})
    assert checked.passed, checked.failures
    assert checked.evidence["duration"] == pytest.approx(4, abs=0.5)


def _analysis(**kw):
    info = MediaInfo(
        path="x.mp4", duration=6.0, width=720, height=1280,
        fps=30.0, has_audio=True, has_video=True,
        color_transfer="bt709", color_primaries="bt709",
        video_duration=6.0, audio_duration=6.0)
    for field in ("width", "sample_aspect_ratio", "field_order",
                  "color_range", "color_space", "color_primaries"):
        if field in kw:
            setattr(info, field, kw.pop(field))
    defaults = {"loudness": {"input_i": "-14", "input_tp": "-2"},
                "peak_db": -2.0, "motion_active_ratio": 0.9}
    defaults.update(kw)
    return Analysis(info=info, **defaults)


def test_score_legs_synthetic():
    # Effective-fps gate needs the duplicate ratio: a slow
    # picture-change rate without duplicates (locked-off shot)
    # does not fail frame-rate.
    result = score(_analysis(effective_fps=5.0,
                             duplicate_frame_ratio=0.1),
                   captions_burned=True)
    assert _legs(result)["frame-rate"]["status"] == "pass"
    result = score(_analysis(effective_fps=5.0,
                             duplicate_frame_ratio=0.84),
                   captions_burned=True)
    assert _legs(result)["frame-rate"]["status"] == "fail"
    # Range pileup warns only against the opposite tag.
    result = score(_analysis(color_range="tv",
                             y_low_fraction=0.5),
                   captions_burned=True)
    assert _legs(result)["color-format"]["status"] == "warn"
    result = score(_analysis(color_range="pc",
                             y_low_fraction=0.5),
                   captions_burned=True)
    assert _legs(result)["color-format"]["status"] == "pass"
    # Unmeasured metrics leave every leg as it was.
    result = score(_analysis(), captions_burned=True)
    assert _legs(result)["frame-rate"]["status"] == "pass"
    assert _legs(result)["format"]["status"] == "pass"
    assert result["effective_fps"] is None
