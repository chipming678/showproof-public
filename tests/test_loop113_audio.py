"""Loop-113 adversarial audio round 5.

Bugs pinned here (all reproduced before the fix):
- Taste windows decoded at 16kHz, so the resampler deleted
  everything above ~8kHz before measuring: 12-15kHz bell hits
  read silence_ratio 1.0 with zero onsets, a 10kHz bell over a
  low bed was missed (1 onset vs 5 for the same bell at 2kHz),
  and a 10kHz finale produced no ending spike at all, while
  not_silent/LUFS at full rate called the files loud. Taste
  now decodes at 32kHz (content to ~16kHz, the audible band
  not_silent judges; ultrasonic still reads as silence).
- Per-channel clipping/peak branches stopped at 8 channels:
  a fully clipped channel in a 16-channel file read
  clipped_ratio 0.0625 and passed a 0.1 bound. Branches now
  cover 32 channels; past that the bound fails unmeasurable.
- Loudnorm weights only the first 5.1 channel positions
  (solo channels 0,1,2,4,5 count; 3 and 6+ read -inf), and
  the unmeasurable-LUFS guard used the overall mean silent
  channels dilute: a full-scale tone living only in channel
  9 or 16 PASSED max_lufs -5. The guard now uses the worst
  channel's mean, and past 8 channels (no standard layout
  for the weighting to be the definition) loud content in
  the unweighted positions makes a passing LUFS bound
  unmeasurable. Quiet/silent unweighted channels leave the
  measurement standing.
- Extension lies: MP3/Opus/FLAC/Vorbis forced into MP4 and
  named .m4a passed (m4a is AAC/ALAC by definition), and a
  WAV renamed .webm/.weba/.ac3/.eac3/.dts/.mp2/.wv/.ape/
  .spx/.w64/.voc/.gsm/.ra/.m4r passed every gate.

Calibration (taste decode rate is a threshold-adjacent
change): junks spot-checked before/after -- junk-01 19,
junk-02 12, junk-08 13, junk-11 14, junk-14 9, junk-30 20
events unchanged, all PASS; junk-03 17 -> 18 (3.8s chirp,
bound 0.7/s, still PASS), junk-09 final.mp4 19 -> 20 (bee
landing tap at 22.0s, previously missed), junk-15 26 -> 25
(unnamed 11.5s flap/phantom gone, all six ticks still
land); junk-24/26/27/28/29/31 also PASS. Junk-25 28 -> 31 events: the three new onsets
(7.85 sheet rustle, 15.35 lift rustle, 19.25 smoothing
rustle) are real HF sounds its README lists as missed, and
31/25s = 1.24/s now exceeds its claim's 1.2/s ceiling on
both sfx.wav and final.mp4 -- flagged, claim not loosened
here. Silence ratios move <=0.024, spikes stay in bounds.

Known limits pinned below: gated integrated LUFS ignores
silence (one loud burst in 12s passes min_lufs; pair with
max_silence_ratio), a sustained loud ending occupying the
last ~45% contaminates the spike baseline and reads ~0
(it is indistinguishable from a loud second half), and
discrete echoes count as onsets (they are audible events).
"""
import math
import os
import shutil
import struct
import subprocess
import sys
import wave

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from showproof.checks import run_checks  # noqa: E402
from showproof.claim import parse_claim  # noqa: E402

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="ffmpeg/ffprobe required")


def _wav(path, fn, dur=4.0, sr=16000, ch=1):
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


def _ff(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args],
                   check=True, capture_output=True)


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    d = tmp_path_factory.mktemp("loop113")

    def hits(freq, bed=0.0):
        def fn(t):
            value = bed * math.sin(2 * math.pi * 200 * t)
            for start in (1, 2, 3, 4):
                if start <= t < start + 0.3:
                    value += (0.6 * math.sin(2 * math.pi * freq * t)
                              * math.exp(-(t - start) * 12))
            return value
        return fn

    _wav(d / "hf12k.wav", hits(12000), dur=6.0, sr=48000)
    _wav(d / "hf_bed.wav", hits(10000, bed=0.08), dur=6.0, sr=48000)

    def finale(t):
        amp = 0.9 if t >= 17 else (0.12 if (t % 3) < 0.3 else 0.0)
        return amp * math.sin(2 * math.pi * 10000 * t)

    _wav(d / "fin_hf.wav", finale, dur=20.0, sr=48000)
    _wav(d / "clip16.wav",
         lambda t: [1.0 if math.sin(2 * math.pi * 440 * t) >= 0
                    else -1.0] + [0.0] * 15, dur=2.0, ch=16)
    _wav(d / "loud16.wav",
         lambda t: [0.0] * 15
         + [0.99 * math.sin(2 * math.pi * 440 * t)],
         dur=2.0, sr=48000, ch=16)
    _wav(d / "front16.wav",
         lambda t: [0.5 * math.sin(2 * math.pi * 440 * t)]
         + [0.0] * 15, dur=2.0, sr=48000, ch=16)
    _wav(d / "tone.wav",
         lambda t: 0.5 * math.sin(2 * math.pi * 440 * t), dur=2.0)
    _ff("-i", str(d / "tone.wav"), "-c:a", "libmp3lame",
        "-f", "mp4", str(d / "mp3in.m4a"))
    _ff("-i", str(d / "tone.wav"), "-c:a", "libopus",
        "-f", "webm", str(d / "honest.webm"))
    _ff("-i", str(d / "tone.wav"), "-c:a", "aac",
        "-f", "mp4", str(d / "honest.m4r"))
    for ext in ("webm", "ac3", "mp2", "wv"):
        shutil.copy(d / "tone.wav", d / f"lie.{ext}")
    _wav(d / "oneburst.wav",
         lambda t: 0.9 * math.sin(2 * math.pi * 440 * t)
         if t < 0.5 else 0.0, dur=12.0)

    def finlong(t):
        if t >= 11:
            return 0.9 * math.sin(2 * math.pi * 440 * t)
        return (0.12 * math.sin(2 * math.pi * 440 * t)
                if (t % 3) < 0.3 else 0.0)

    _wav(d / "finlong.wav", finlong, dur=20.0)

    def echo(t):
        value = 0.0
        for k in range(5):
            start = 1 + k * 0.3
            if start <= t < start + 0.25:
                value += (0.7 * 0.5 ** k
                          * math.sin(2 * math.pi * 880 * t)
                          * math.exp(-(t - start) * 20))
        return value

    _wav(d / "echo.wav", echo, dur=6.0)
    return d


def _check(media, check):
    claim = parse_claim({"task": "loop113", "checks": [check]})
    claim.base_dir = str(media)
    return run_checks(claim)[0]


def test_hf_hits_are_sound_and_onsets(media):
    result = _check(media, {
        "type": "audio", "path": "hf12k.wav", "not_silent": True,
        "max_events_per_second": 2, "max_silence_ratio": 0.95,
        "max_end_spike_db": 6})
    assert result.passed, result.failures
    assert result.evidence["events"] == 4, result.evidence
    assert result.evidence["silence_ratio"] < 0.9


def test_hf_bell_over_bed_is_found(media):
    result = _check(media, {
        "type": "audio", "path": "hf_bed.wav", "not_silent": True,
        "max_events_per_second": 2})
    assert result.passed, result.failures
    assert result.evidence["events"] == 5, result.evidence


def test_hf_finale_spikes(media):
    result = _check(media, {
        "type": "audio", "path": "fin_hf.wav", "not_silent": True,
        "max_end_spike_db": 6, "max_silence_ratio": 0.95})
    assert not result.passed, result.evidence
    assert result.evidence["end_spike_db"] > 6


def test_clipping_worst_channel_past_8(media):
    result = _check(media, {
        "type": "audio", "path": "clip16.wav", "not_silent": True,
        "max_clipped_ratio": 0.1, "channels": 16})
    assert not result.passed, result.evidence
    assert result.evidence["clipped_ratio"] > 0.9
    assert len(result.evidence["channel_peak_db"]) == 16
    assert len(result.evidence["channel_mean_db"]) == 16


def test_lufs_unweighted_channel_cannot_pass_max(media):
    result = _check(media, {
        "type": "audio", "path": "loud16.wav", "not_silent": True,
        "max_lufs": -5, "channels": 16})
    assert not result.passed, result.evidence
    assert any("unmeasurable" in f for f in result.failures)
    assert result.evidence[
        "loudnorm_ignored_channel_mean_db"] > -9


def test_lufs_quiet_unweighted_channels_stand(media):
    result = _check(media, {
        "type": "audio", "path": "front16.wav", "not_silent": True,
        "min_lufs": -30, "max_lufs": -5, "channels": 16})
    assert result.passed, result.failures


def test_codec_and_extension_lies(media):
    for name in ("mp3in.m4a", "lie.webm", "lie.ac3",
                 "lie.mp2", "lie.wv"):
        result = _check(media, {
            "type": "audio", "path": name, "not_silent": True})
        assert not result.passed, (name, result.evidence)
        assert any("named" in f for f in result.failures), name
    for name in ("honest.webm", "honest.m4r"):
        result = _check(media, {
            "type": "audio", "path": name, "not_silent": True})
        assert result.passed, (name, result.failures)


def test_sparse_burst_gated_lufs_is_a_known_limit(media):
    # Gated integrated loudness ignores the silence: one loud
    # burst passes min_lufs in a mostly silent file. The
    # silence bound is the gate that catches it; both pinned.
    result = _check(media, {
        "type": "audio", "path": "oneburst.wav",
        "not_silent": True, "min_lufs": -16})
    assert result.passed, result.failures
    result = _check(media, {
        "type": "audio", "path": "oneburst.wav",
        "not_silent": True, "min_lufs": -16,
        "max_silence_ratio": 0.9})
    assert not result.passed, result.evidence
    assert result.evidence["silence_ratio"] > 0.9


def test_long_sustained_finale_is_a_known_limit(media):
    # A loud ending occupying the last ~45% is the body's own
    # loud level by the time the tail is judged: spike ~0.
    result = _check(media, {
        "type": "audio", "path": "finlong.wav",
        "not_silent": True, "max_end_spike_db": 6,
        "max_tail_slope_db_per_second": 1.0})
    assert result.passed, result.failures
    assert abs(result.evidence["end_spike_db"]) < 1


def test_echoes_count_as_onsets(media):
    result = _check(media, {
        "type": "audio", "path": "echo.wav", "not_silent": True,
        "max_events_per_second": 2})
    assert result.passed, result.failures
    assert result.evidence["events"] == 5, result.evidence
