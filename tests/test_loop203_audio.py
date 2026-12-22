"""Loop-203 adversarial audio round 8.

Bugs pinned here (all reproduced before the fix):
- Video-score judged energy, not audibility: a 19kHz tone, a
  5Hz tone and pure DC in an otherwise clean video each scored
  90 post-ready (silencedetect sees no silence, loudnorm LUFS
  in range) while a viewer hears nothing. The audio check has
  judged out-of-band energy since loop-17; analyze now runs
  the same audible-band branch, the score fails the legs a
  silent track fails, and caps at 64 like missing coverage.
- LUFS padding: quiet audible content (audible mean -38 dB)
  under a 19kHz tone measured -14.6 LUFS and PASSED
  min_lufs -16 / max_lufs -12 in the audio check, and the
  speech loudness leg in video-score. K-weighting counts
  ultrasonic energy nobody hears. When the full-band mean
  collapses >15 dB into the audible band (legit bright/bass
  diffs <14 dB, a 17kHz tone ~11), min_lufs must be provable
  from the audible band alone and the score loudness leg is
  downgraded to what the audible band proves.
- DC in AAC passed not_silent: the priming step fools the
  AC-peak extremes (span 0..0.5) and step ringing lifts the
  audible-band mean to -32..-45 dB, defeating the collapse
  rule, while the file's middle is constant. A sustained-AC
  branch (highpass, then trim both edges) reads -79 dB for
  pure DC vs -37 dB for DC plus a quiet tone; with DC
  dominance >0.9 that is an offset, not sound, in both the
  audio check and video-score.
- True-peak oversampling capped at 768kHz: 2x at a 384kHz
  source and 1x (none) at 768kHz, where an inter-sample peak
  of +0.83 dBTP read -0.55 and PASSED max_true_peak_db 0.
  The cap is now 4x a 1.536MHz source. Video-score never
  oversampled at all (loudnorm's 192kHz resample only), so
  the same signal in a 384kHz track warned instead of
  failing the true-peak leg; analyze now folds the
  oversampled peak into peak_db.
- Extension lies: a WAV renamed .aifc/.mp1/.mpa/.3ga/.m4p/
  .tta/.dsf/.mpc/.tak/.shn/.oma/.mlp/.thd/.dtshd/.ec3/.rf64/
  .mp4/.mov/.mkv/.avi/.mid/.m3u/.cue/.lrc (and more) passed
  every gate. Container/codec definitions now cover them;
  playlist/MIDI/lyrics names are not audio data at all.
- Dual mono was indistinguishable from stereo in the
  receipt (same channel peaks, same mono peak) while
  satisfying channels=2. channel_difference_peak_db now
  records L-R peak (-91 dB dual mono, ~0 dB true stereo).
- Resource bounds: the taste motion arc capture_output held
  the whole raw arc (8KB/s of runtime) plus a sliced copy of
  every frame, and taste windows were unbounded lists of
  Python floats -- a 100h silence WAV decodes far faster
  than realtime, inside the claim timeout, and OOMs. The arc
  streams frame by frame; windows live in array('d') and
  past 10h of windows the taste bounds fail as unmeasurable.

Known limits pinned below: a -50 dB RMS continuous bed reads
silence_ratio 1.0 (the documented -45 dB window threshold;
pair min_silence_ratio with min_lufs), and a constant-level
pitch-rise charge-up is invisible to the loudness spike/slope
bounds (loop-84 limit, still open).
"""
import math
import os
import random
import shutil
import struct
import subprocess
import sys
import wave

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from showproof import checks as checks_mod  # noqa: E402
from showproof import checks_audio  # noqa: E402
from showproof.checks import run_checks  # noqa: E402
from showproof.claim import parse_claim  # noqa: E402

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="ffmpeg/ffprobe required")


def _wav(path, fn, dur=6.0, sr=48000, ch=1):
    with wave.open(str(path), "wb") as out:
        out.setnchannels(ch)
        out.setsampwidth(2)
        out.setframerate(sr)
        frames = []
        for i in range(int(sr * dur)):
            value = fn(i / sr)
            if ch == 1:
                value = [value]
            for sample in value:
                frames.append(struct.pack(
                    "<h", max(-32768, min(
                        32767, int(sample * 32767)))))
        out.writeframes(b"".join(frames))


def _ffmpeg(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args],
                   check=True, capture_output=True)


def _video(d, name, audio, dur=6):
    _ffmpeg("-f", "lavfi",
            "-i", f"testsrc2=size=360x640:rate=30:duration={dur}",
            "-i", str(d / audio), "-map", "0:v", "-map", "1:a",
            "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
            "-shortest", str(d / name))


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    d = tmp_path_factory.mktemp("loop203")
    _wav(d / "ultra.wav",
         lambda t: 0.5 * math.sin(2 * math.pi * 19000 * t))
    _wav(d / "sub.wav",
         lambda t: 0.5 * math.sin(2 * math.pi * 5 * t))
    _wav(d / "dc.wav", lambda t: 0.5)
    _wav(d / "dcquiet.wav",
         lambda t: 0.5 + 0.02 * math.sin(2 * math.pi * 440 * t))
    _wav(d / "halfwave.wav",
         lambda t: max(0.0, 0.8 * math.sin(2 * math.pi * 220 * t)))
    _wav(d / "pad.wav",
         lambda t: 0.02 * math.sin(2 * math.pi * 440 * t)
         + 0.18 * math.sin(2 * math.pi * 19000 * t))
    _wav(d / "quietonly.wav",
         lambda t: 0.02 * math.sin(2 * math.pi * 440 * t))
    _wav(d / "tone17k.wav",
         lambda t: 0.5 * math.sin(2 * math.pi * 17000 * t))
    _wav(d / "bass30.wav",
         lambda t: 0.5 * math.sin(2 * math.pi * 30 * t))
    random.seed(1)
    noise = [random.gauss(0, 0.15) for _ in range(48000 * 6)]
    _wav(d / "noise.wav",
         lambda t: noise[min(len(noise) - 1, int(t * 48000))])
    _wav(d / "tone.wav",
         lambda t: 0.5 * math.sin(2 * math.pi * 440 * t), dur=2.0)
    _video(d, "ultra.mp4", "ultra.wav")
    _video(d, "sub.mp4", "sub.wav")
    _video(d, "dc.mp4", "dc.wav")
    _video(d, "pad.mp4", "pad.wav")
    _ffmpeg("-i", str(d / "dc.wav"), "-c:a", "aac", "-b:a", "192k",
            str(d / "dc.m4a"))
    _ffmpeg("-i", str(d / "dcquiet.wav"), "-c:a", "aac",
            "-b:a", "192k", str(d / "dcquiet.m4a"))
    # Inter-sample peak: sample peak -0.55 dB, true +0.83 dBTP.
    for sr in (384000, 768000):
        _wav(d / f"isp{sr}.wav",
             lambda t, sr=sr: 0.55 * math.sin(2 * math.pi * 1000 * t)
             + 0.55 * math.sin(2 * math.pi * (sr // 4) * t
                               + math.pi / 4),
             dur=2.0, sr=sr)
    _ffmpeg("-f", "lavfi",
            "-i", "testsrc2=size=360x640:rate=30:duration=2",
            "-i", str(d / "isp384000.wav"), "-map", "0:v",
            "-map", "1:a", "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-c:a", "flac", "-shortest", str(d / "isp.mkv"))
    # Extension lies + real-format controls.
    for ext in ("aifc", "mp1", "mpa", "3ga", "m4p", "tta", "dsf",
                "dff", "mpc", "tak", "shn", "oma", "aa3", "mlp",
                "thd", "dtshd", "ec3", "mp4", "mov", "mkv", "avi",
                "mid", "midi", "kar", "m3u", "m3u8", "pls", "cue",
                "lrc", "xspf", "ogx", "aa", "aax", "iff"):
        shutil.copy(d / "tone.wav", d / f"renamed.{ext}")
    for name, args in (
            ("real.aifc", ["-c:a", "pcm_s16be", "-f", "aiff"]),
            ("real.tta", ["-c:a", "tta", "-f", "tta"]),
            ("real.ec3", ["-c:a", "eac3", "-f", "eac3"]),
            ("real.3ga", ["-c:a", "aac", "-f", "3gp"]),
            ("real.m4p", ["-c:a", "aac", "-f", "mp4"]),
            ("real.rf64", ["-c:a", "pcm_s16le", "-rf64", "always",
                           "-f", "wav"])):
        _ffmpeg("-i", str(d / "tone.wav"), *args, str(d / name))
    _wav(d / "dual.wav",
         lambda t: [0.5 * math.sin(2 * math.pi * 440 * t)] * 2,
         dur=2.0, ch=2)
    _wav(d / "stereo.wav",
         lambda t: [0.5 * math.sin(2 * math.pi * 440 * t),
                    0.5 * math.sin(2 * math.pi * 554 * t)],
         dur=2.0, ch=2)
    random.seed(3)
    _wav(d / "qbed.wav", lambda t: random.gauss(0, 10 ** (-50 / 20)),
         dur=10.0)
    def sweep(t):
        if t < 8:
            return 0.4 * math.sin(2 * math.pi * 220 * t)
        u = t - 8
        return 0.4 * math.sin(
            2 * math.pi * (220 * u + 3300 * u * u / 8))
    _wav(d / "pitchrise.wav", sweep, dur=12.0)
    return d


def _check(media, check):
    claim = parse_claim({"task": "loop203", "checks": [check]})
    claim.base_dir = str(media)
    return run_checks(claim)[0]


def _leg(result, name):
    return next(c for c in result.evidence["checks"]
                if c["name"] == name)


def test_inaudible_video_scores_needs_work(media):
    for name in ("ultra.mp4", "sub.mp4", "dc.mp4"):
        result = _check(media, {
            "type": "video-score", "path": name, "min_score": 85,
            "captions_burned": True})
        assert not result.passed, (name, result.evidence)
        assert result.evidence["audio_out_of_band"] is True, name
        assert result.evidence["score"] <= 64, name
        for leg in ("hook-delay", "dead-air", "longest-gap",
                    "loudness", "end-tail"):
            assert _leg(result, leg)["status"] == "fail", (name, leg)
    # SFX profile: speech legs skip, so the cap is what stops a
    # dog whistle scoring post-ready on loudness alone.
    result = _check(media, {
        "type": "video-score", "path": "ultra.mp4",
        "min_score": 85, "profile": "sfx"})
    assert not result.passed
    assert result.evidence["score"] <= 64
    assert _leg(result, "loudness")["status"] == "fail"


def test_lufs_padding_fails_min_lufs(media):
    result = _check(media, {
        "type": "audio", "path": "pad.wav",
        "min_lufs": -16, "max_lufs": -12})
    assert not result.passed, result.evidence
    assert any("padded by out-of-band" in f
               for f in result.failures), result.failures
    # The audible content alone is far below the bound.
    result = _check(media, {
        "type": "audio", "path": "quietonly.wav", "min_lufs": -16})
    assert not result.passed
    # Bright/bass legit content is not padding: diffs <15 dB.
    for name, bound in (("tone17k.wav", -16), ("bass30.wav", -20),
                        ("noise.wav", -20), ("tone.wav", -16)):
        result = _check(media, {
            "type": "audio", "path": name, "min_lufs": bound})
        assert result.passed, (name, result.failures)
    # Score loudness leg downgrades the same padding.
    result = _check(media, {
        "type": "video-score", "path": "pad.mp4", "min_score": 85,
        "captions_burned": True})
    assert _leg(result, "loudness")["status"] == "fail"
    assert "out-of-band" in _leg(result, "loudness")["detail"]


def test_dc_in_aac_is_silent(media):
    for name in ("dc.m4a", "dc.mp4", "dc.wav"):
        result = _check(media, {"type": "audio", "path": name})
        assert not result.passed, (name, result.evidence)
        assert result.evidence["silent"] is True, name
        assert result.evidence["sustained_ac_mean_db"] <= -50, name
    # DC plus a quiet tone is audible sound (and a DC defect
    # the receipt shows); asymmetric waveforms are not DC.
    for name in ("dcquiet.m4a", "dcquiet.wav", "halfwave.wav"):
        result = _check(media, {"type": "audio", "path": name})
        assert result.passed, (name, result.failures)
        assert result.evidence["sustained_ac_mean_db"] > -50, name


def test_true_peak_hires_oversampling(media):
    for sr in (384000, 768000):
        result = _check(media, {
            "type": "audio", "path": f"isp{sr}.wav",
            "max_true_peak_db": 0})
        assert not result.passed, (sr, result.evidence)
        assert result.evidence["true_peak_db"] > 0.5, sr
        assert result.evidence["sample_peak_db"] < 0, sr
    # Video-score true-peak leg sees the same overshoot.
    result = _check(media, {
        "type": "video-score", "path": "isp.mkv", "min_score": 1,
        "captions_burned": True})
    assert _leg(result, "true-peak")["status"] == "fail", \
        result.evidence["checks"]


def test_extension_lies(media):
    for path in sorted(media.glob("renamed.*")):
        result = _check(media, {"type": "audio", "path": path.name})
        assert not result.passed, (path.name, result.evidence)
        assert any("extension-trusting" in f
                   for f in result.failures), path.name
    for name in ("real.aifc", "real.tta", "real.ec3", "real.3ga",
                 "real.m4p", "real.rf64", "ultra.mp4"):
        result = _check(media, {
            "type": "audio", "path": name, "not_silent": False})
        assert not any("extension-trusting" in f
                       for f in result.failures), \
            (name, result.failures)


def test_dual_mono_evidence(media):
    result = _check(media, {
        "type": "audio", "path": "dual.wav", "channels": 2})
    assert result.passed, result.failures
    assert result.evidence["channel_difference_peak_db"] <= -60
    result = _check(media, {
        "type": "audio", "path": "stereo.wav", "channels": 2})
    assert result.passed, result.failures
    assert result.evidence["channel_difference_peak_db"] > -10
    result = _check(media, {"type": "audio", "path": "tone.wav"})
    assert result.evidence["channel_difference_peak_db"] is None


def test_taste_window_cap(media, monkeypatch):
    # Taste windows moved to checks_audio; patch there.
    monkeypatch.setattr(checks_audio, "_TASTE_MAX_WINDOWS", 10)
    with pytest.raises(checks_mod._TasteTooLong):
        checks_mod._audio_windows_db(
            shutil.which("ffmpeg"), str(media / "tone.wav"), 60)
    failures = checks_mod._audio_taste_failures(
        {"max_events_per_second": 1.0}, str(media / "tone.wav"),
        {}, 60)
    assert failures and "unmeasurable" in failures[0]


def test_motion_arc_streams(media):
    arc = checks_mod._motion_arc_uncached(
        shutil.which("ffmpeg"), str(media / "ultra.mp4"), 60)
    assert len(arc) >= 10
    assert all(isinstance(v, float) and v >= 0 for v in arc)


def test_known_limits(media):
    # -50 dB RMS bed: silence by the documented -45 dB window
    # threshold, audible to not_silent. Pair the bounds.
    result = _check(media, {
        "type": "audio", "path": "qbed.wav",
        "min_silence_ratio": 0.3, "max_events_per_second": 0.5})
    assert result.passed, result.failures
    assert result.evidence["silence_ratio"] == 1.0
    assert result.evidence["silent"] is False
    # Constant-level pitch-rise charge-up: no loudness spike
    # or slope to bound (loop-84 limit).
    result = _check(media, {
        "type": "audio", "path": "pitchrise.wav",
        "max_end_spike_db": 2,
        "max_tail_slope_db_per_second": 0.5})
    assert result.passed, result.failures
    assert abs(result.evidence["end_spike_db"]) < 0.5
