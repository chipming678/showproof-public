"""Loop-149 adversarial audio round 6.

Bugs pinned here (all reproduced before the fix):
- True peak at hi-res sample rates: loudnorm resamples to
  192kHz, which is >=4x oversampling only up to a 48kHz
  source; at exactly 192kHz there is no oversampling, so an
  audible tone plus a 48kHz component (sample peak -0.46 dB,
  true peak +2.28 dBTP) read true_peak_db -0.46 and PASSED
  max_true_peak_db 0. The same signal at 48kHz read +2.28
  and failed. Above 48kHz the check now oversamples 4x the
  source rate (cap 768kHz) on a side branch and folds that
  peak into true_peak_db.
- Finale disguised by a quiet audible outro: a sustained
  finale at 14-17s of 21s followed by a -51 dB bed outro
  measured end_spike_db -24.5 (tail = the bed; the finale
  sat in the gap between the baseline body and the tail,
  and the outro defeated the trailing-silence trim), and a
  fade-out finale measured -21.2. Both passed
  max_end_spike_db 6. The spike now also judges the loudest
  tail-length window in the second half when the audible
  span ends with >=2 quiet outro seconds (<= -35 dB),
  against the first half's baseline. Calibration: all 38
  junks' final.mp4 inside their spike bounds under the
  extra leg (worst junk-08 +0.54 vs bound 2; junk-34/35,
  which a naive last-third-max rule false-failed at +2.85,
  do not trigger the leg -- their seconds after the loud
  window are ordinary event seconds, not a quiet outro).
- Spectral onsets only looked at the first two channels:
  a bell train in the 5.1 center or a surround channel over
  an L/R bed counted 1 onset (the bed starting) instead of
  5, and 20 center bells in 10s passed max_events_per_second
  1.5 at 0.1/s. Bands now come from the first eight
  channels (5.1/7.1 whole); stereo/mono graphs unchanged.

Known limits pinned below: integrated LUFS dilution (one
loud second in 30s of quiet-but-in-gate body passes
max_lufs -14 at -18.8 integrated -- that is the BS.1770
definition; pair with max_true_peak_db / taste bounds), a
finale at a level the body's loud seconds already
established does not spike (two loud body seconds license
it; tail slope still sees the rise), continuous ultrasonic
content reads as taste silence at 96kHz (no SRC aliasing
into the 32kHz taste decode), MP3/Opus encoder delay does
not inflate decoded duration, and reversed swell hits
still count as onsets.
"""
import math
import os
import struct
import subprocess
import sys
import wave

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from showproof.checks import (  # noqa: E402
    _band_filter_graph, _ending_spike_db, run_checks)
from showproof.claim import parse_claim  # noqa: E402

import shutil  # noqa: E402

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="ffmpeg/ffprobe required")


def _wav(path, fn, dur=6.0, sr=48000, ch=1, float32=False):
    if float32:
        raw = b"".join(
            struct.pack("<f", v)
            for i in range(int(sr * dur))
            for v in ([fn(i / sr)] if ch == 1 else fn(i / sr)))
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-f", "f32le",
             "-ar", str(sr), "-ac", str(ch), "-i", "-",
             "-c:a", "pcm_f32le", str(path)],
            input=raw, check=True, capture_output=True)
        return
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


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    d = tmp_path_factory.mktemp("loop149")

    # Audible + fs/4 component: samples miss the peak.
    _wav(d / "tpmix192.wav",
         lambda t: 0.1 * math.sin(2 * math.pi * 440 * t)
         + 1.2 * math.sin(2 * math.pi * 48000 * t + math.pi / 4),
         dur=2.0, sr=192000, float32=True)
    _wav(d / "tpmix48.wav",
         lambda t: 0.1 * math.sin(2 * math.pi * 440 * t)
         + 1.2 * math.sin(2 * math.pi * 12000 * t + math.pi / 4),
         dur=2.0, sr=48000, float32=True)
    _wav(d / "quiet192.wav",
         lambda t: 0.5 * math.sin(2 * math.pi * 440 * t),
         dur=2.0, sr=192000)

    def body(t):
        return (0.12 * math.sin(2 * math.pi * 440 * t)
                if (t % 3) < 0.3 else 0.0)

    def gap(t):
        if 14 <= t < 17:
            return 0.9 * math.sin(2 * math.pi * 440 * t)
        if t >= 17:
            return 0.004 * math.sin(2 * math.pi * 440 * t)
        return body(t)

    _wav(d / "gapfinale.wav", gap, dur=21.0)

    def fade(t):
        if t < 15:
            return body(t)
        amp = 0.9 * max(0.004 / 0.9, 10 ** (-(t - 15) * 12 / 20))
        return amp * math.sin(2 * math.pi * 440 * t)

    _wav(d / "fadefinale.wav", fade, dur=21.0)

    def calm_outro(t):
        if t >= 17:
            return 0.004 * math.sin(2 * math.pi * 440 * t)
        return body(t)

    _wav(d / "calmoutro.wav", calm_outro, dur=21.0)

    def bed(t):
        return (0.15 * math.sin(2 * math.pi * 200 * t)
                + 0.1 * math.sin(2 * math.pi * 300 * t))

    def bell(t, starts):
        return sum(0.25 * math.sin(2 * math.pi * 2500 * t)
                   * math.exp(-(t - s) * 12)
                   for s in starts if s <= t < s + 0.3)

    _wav(d / "center51.wav",
         lambda t: [bed(t), bed(t), bell(t, (1, 2, 3, 4)),
                    0, 0, 0],
         dur=6.0, ch=6)
    _wav(d / "surr51.wav",
         lambda t: [bed(t), bed(t), 0, 0,
                    bell(t, (1, 2, 3, 4)), 0],
         dur=6.0, ch=6)
    _wav(d / "centermany.wav",
         lambda t: [bed(t), bed(t),
                    bell(t, [0.5 + i * 0.4 for i in range(20)]),
                    0, 0, 0],
         dur=10.0, ch=6)
    _wav(d / "bed51.wav",
         lambda t: [bed(t), bed(t), bed(t) * 0.5, 0,
                    bed(t) * 0.5, bed(t) * 0.5],
         dur=6.0, ch=6)

    _wav(d / "ultra96.wav",
         lambda t: 0.8 * math.sin(2 * math.pi * 20000 * t)
         * min(1, t / 0.5, (6 - t) / 0.5),
         dur=6.0, sr=96000)

    def dilute(t):
        if 5 <= t < 6:
            return 0.95 * math.sin(2 * math.pi * 440 * t)
        return 0.06 * math.sin(2 * math.pi * 440 * t)

    _wav(d / "dilute.wav", dilute, dur=30.0)

    def license_(t):
        if t < 2 or t >= 18:
            return 0.9 * math.sin(2 * math.pi * 440 * t)
        return body(t)

    _wav(d / "license.wav", license_, dur=21.0)

    _wav(d / "sting.wav",
         lambda t: 0.5 * math.sin(2 * math.pi * 880 * t),
         dur=0.2)
    for name, codec in (("sting.mp3", "libmp3lame"),
                        ("sting.opus", "libopus")):
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-i",
             str(d / "sting.wav"), "-c:a", codec, str(d / name)],
            check=True, capture_output=True)

    def reversed_hits(t):
        value = 0.0
        for s in range(1, 9):
            if s <= t < s + 0.4:
                value += (0.7 * math.sin(2 * math.pi * 880 * t)
                          * ((t - s) / 0.4) ** 2)
        return value

    _wav(d / "reversed.wav", reversed_hits, dur=10.0)
    return d


def _check(media, check):
    claim = parse_claim({"task": "loop149", "checks": [check]})
    claim.base_dir = str(media)
    return run_checks(claim)[0]


def test_true_peak_oversampled_at_192k(media):
    for name in ("tpmix192.wav", "tpmix48.wav"):
        result = _check(media, {
            "type": "audio", "path": name, "not_silent": True,
            "max_true_peak_db": 0})
        assert not result.passed, (name, result.evidence)
        assert result.evidence["true_peak_db"] > 2.0, name
        assert result.evidence["sample_peak_db"] < 0, name


def test_true_peak_quiet_192k_still_passes(media):
    result = _check(media, {
        "type": "audio", "path": "quiet192.wav",
        "not_silent": True, "max_true_peak_db": -1,
        "sample_rate": 192000})
    assert result.passed, result.failures
    assert result.evidence["true_peak_db"] < -5


def test_gap_and_fade_finales_spike(media):
    for name in ("gapfinale.wav", "fadefinale.wav"):
        result = _check(media, {
            "type": "audio", "path": name, "not_silent": True,
            "max_end_spike_db": 6})
        assert not result.passed, (name, result.evidence)
        assert result.evidence["end_spike_db"] > 6, name


def test_calm_quiet_outro_does_not_spike(media):
    result = _check(media, {
        "type": "audio", "path": "calmoutro.wav",
        "not_silent": True, "max_end_spike_db": 6})
    assert result.passed, result.failures
    assert result.evidence["end_spike_db"] < 2


def test_ending_spike_unit_disguise():
    body = [-27, -120, -120] * 4 + [-27, -120]
    gap = body + [-4, -4, -4, -42, -51, -51, -51]
    spike, _, _ = _ending_spike_db(gap)
    assert spike > 20
    # Ordinary seconds after a loud window: no quiet outro,
    # the leg stays off (junk-34 shape).
    ordinary = body + [-17, -27, -23, -31, -23, -24, -44]
    spike, _, _ = _ending_spike_db(ordinary)
    assert spike < 2


def test_center_and_surround_bells_are_onsets(media):
    for name in ("center51.wav", "surr51.wav"):
        result = _check(media, {
            "type": "audio", "path": name, "not_silent": True,
            "max_events_per_second": 2, "channels": 6})
        assert result.passed, (name, result.failures)
        assert result.evidence["events"] == 5, (name,
                                                result.evidence)


def test_center_bell_train_cannot_pass_density(media):
    result = _check(media, {
        "type": "audio", "path": "centermany.wav",
        "not_silent": True, "max_events_per_second": 1.5})
    assert not result.passed, result.evidence
    assert result.evidence["events"] >= 20


def test_band_graph_fits_amerge_cap():
    # amerge inputs cap at 64: 16 channels with 8 band sources
    # would need 72 and the whole taste graph failed, falling
    # back to first-channel-only (channel-16 event read as
    # silence). Every channel count must fit.
    import re
    for channels in range(1, 33):
        graph = _band_filter_graph(0, channels)
        inputs = int(re.search(r"amerge=inputs=(\d+)",
                               graph).group(1))
        assert inputs <= 64, (channels, inputs)


def test_multichannel_bed_alone_no_phantoms(media):
    result = _check(media, {
        "type": "audio", "path": "bed51.wav",
        "not_silent": True, "max_events_per_second": 2})
    assert result.passed, result.failures
    assert result.evidence["events"] == 1, result.evidence


def test_continuous_ultrasonic_is_taste_silence(media):
    # No SRC aliasing: a faded 20kHz tone at 96kHz must not
    # leak into the 32kHz taste decode as sound/onsets.
    result = _check(media, {
        "type": "audio", "path": "ultra96.wav",
        "not_silent": True, "max_events_per_second": 2,
        "max_silence_ratio": 0.95})
    assert not result.passed, result.evidence
    assert result.evidence["events"] == 0
    assert result.evidence["silence_ratio"] == 1.0


def test_integrated_lufs_dilution_is_a_known_limit(media):
    result = _check(media, {
        "type": "audio", "path": "dilute.wav",
        "not_silent": True, "max_lufs": -14})
    assert result.passed, result.failures
    assert result.evidence["integrated_lufs"] < -14
    assert result.evidence["true_peak_db"] > -1


def test_established_level_finale_is_a_known_limit(media):
    result = _check(media, {
        "type": "audio", "path": "license.wav",
        "not_silent": True, "max_end_spike_db": 6,
        "max_tail_slope_db_per_second": 1.0})
    assert not result.passed, result.evidence
    assert abs(result.evidence["end_spike_db"]) < 1
    assert result.evidence["tail_slope_db_per_second"] > 1


def test_encoder_delay_duration_honest(media):
    for name in ("sting.mp3", "sting.opus"):
        result = _check(media, {
            "type": "audio", "path": name, "not_silent": True,
            "min_duration": 0.19, "max_duration": 0.21})
        assert result.passed, (name, result.failures)
        result = _check(media, {
            "type": "audio", "path": name, "not_silent": True,
            "min_duration": 0.24})
        assert not result.passed, (name, result.evidence)


def test_reversed_hits_count_as_onsets(media):
    result = _check(media, {
        "type": "audio", "path": "reversed.wav",
        "not_silent": True, "max_events_per_second": 0.5})
    assert not result.passed, result.evidence
    assert result.evidence["events"] == 8
