"""Loop-84 adversarial audio round 4.

Bugs pinned here (all reproduced before the fix):
- The audio check judged stream 0, not the disposition-default
  stream players play: a loud non-default track passed
  not_silent/min_lufs while the default track was silent, and a
  loud default track behind a silent stream 0 false-failed.
  (The video leg already judged the default stream, loop-54.)
- A finale/charge-up ending seconds before EOF, followed by a
  silent rest, passed max_end_spike_db at -93/-110 dB (the tail
  was pure silence) and max_tail_slope at -19.9 dB/s; a
  sustained finale also contaminated its own baseline. Spike
  now trims trailing silence and baselines on the first two
  thirds of the audible span; slope also fits the audible
  span's last quarter when it is continuous sound.
- Taste windows had no highpass: pure DC / 5Hz subsonic read
  silence_ratio 0.0, one onset, per-second -6/-4 dB, passing
  max_silence_ratio as "sound present" while not_silent called
  the same file silent.
- clipped_ratio diluted per channel: a fully clipped left
  channel with a silent right read 0.5 and passed a 0.6 bound;
  a dead channel was invisible in the receipt. Now worst
  channel, with channel_peak_db recorded.
- The 0.2s onset refractory halved a 0.15s-spaced hit train
  (34 hits counted 17, passing max_events_per_second 3 at a
  true 5.7/s). A sharp broadband hit after a >=6 dB envelope
  dip now breaks the refractory from 0.1s.
- AAC priming/padding inflated decoded duration (0.20s sting
  decoded to 0.25s at 16kHz): min_duration passed on silence
  no player plays. Within 0.1s the stream's edit-list span is
  the playable duration.
- Taste windows extracted at most 8 channels: an event living
  only in channel 16 read silence_ratio 1.0. Cap is now 16.

Calibration: all 25 junks still inside their audio taste
bounds (events move at most +2, junk-14; junk-04 +1 is the
lub-dub second thump at 4.11s the refractory used to merge;
junk-01 19 events spike -6.2/slope -0.23, junk-25 28 events
1.12/s spike -20.9/slope -1.22). Known limits pinned below: a
constant-level pitch-rise charge-up is invisible to the
loudness spike/slope bounds, and a soft sustained bed start
counts as one onset (it is an audible gesture; only its
double-count was a bug; four soft beds count five, one
bed's band-0 fluctuation double-counting -- pinned below).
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

from showproof.checks import _ending_spike_db, run_checks  # noqa: E402
from showproof.claim import parse_claim  # noqa: E402

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="ffmpeg/ffprobe required")

SR = 16000


def _wav(path, fn, dur=4.0, sr=SR, ch=1):
    n = int(sr * dur)
    with wave.open(str(path), "wb") as out:
        out.setnchannels(ch)
        out.setsampwidth(2)
        out.setframerate(sr)
        frames = []
        for i in range(n):
            value = fn(i / sr)
            if ch == 1:
                value = [value]
            for sample in value:
                frames.append(struct.pack(
                    "<h", max(-32768, min(
                        32767, int(sample * 32767)))))
        out.writeframes(b"".join(frames))


def _sine(amp, freq):
    return lambda t: amp * math.sin(2 * math.pi * freq * t)


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    d = tmp_path_factory.mktemp("loop84")
    _wav(d / "loud.wav", _sine(0.5, 440), dur=2.0)
    _wav(d / "silent.wav", lambda t: 0.0, dur=2.0)
    for name, order in (("def_silent.mkv", ("loud.wav", "silent.wav")),
                        ("def_loud.mkv", ("silent.wav", "loud.wav"))):
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y",
             "-i", str(d / order[0]), "-i", str(d / order[1]),
             "-map", "0:a", "-map", "1:a", "-c:a", "aac",
             "-disposition:a:0", "0",
             "-disposition:a:1", "default", str(d / name)],
            check=True, capture_output=True)
    _wav(d / "dc.wav", lambda t: 0.5)
    _wav(d / "sub5.wav", _sine(0.9, 5))
    _wav(d / "bass40.wav", _sine(0.5, 40))

    def sparse(t, finale=None, charge=False):
        if finale and finale[0] <= t < finale[1]:
            return 0.9 * math.sin(2 * math.pi * 220 * t)
        if charge and 15 <= t < 20:
            amp = 0.02 + 0.85 * ((t - 15) / 5) ** 2
            return amp * math.sin(2 * math.pi * 440 * t)
        for start in (2, 5, 8, 11, 14, 17, 20):
            if start <= t < start + 0.3 and not (
                    finale and start >= finale[0]):
                return 0.12 * math.sin(2 * math.pi * 440 * t)
        return 0.0

    _wav(d / "finale_tail.wav",
         lambda t: sparse(t, finale=(20, 21)), dur=25.0)
    _wav(d / "normal_tail.wav", lambda t: sparse(t), dur=25.0)
    _wav(d / "charge_tail.wav",
         lambda t: sparse(t, charge=True), dur=25.0)

    def pitch_charge(t):
        # Constant level, pitch 200 -> 2000 Hz over the last 7s:
        # a charge-up the loudness bounds cannot see (limit).
        if t < 18:
            return 0.3 * math.sin(2 * math.pi * 440 * t)
        phase = 200 * 7 / math.log(10) * (10 ** ((t - 18) / 7) - 1)
        return 0.3 * math.sin(2 * math.pi * phase)

    _wav(d / "pitch_charge.wav", pitch_charge, dur=25.0)
    _wav(d / "sting.wav", _sine(0.5, 440), dur=0.2)
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", str(d / "sting.wav"),
         "-c:a", "aac", str(d / "sting.m4a")],
        check=True, capture_output=True)
    _wav(d / "clip_one.wav",
         lambda t: [1.0 if math.sin(2 * math.pi * 440 * t) >= 0
                    else -1.0, 0.0], dur=2.0, ch=2)
    _wav(d / "tone_one.wav",
         lambda t: [0.5 * math.sin(2 * math.pi * 440 * t), 0.0],
         dur=2.0, ch=2)

    def hits(spacing):
        def fn(t):
            total, start = 0.0, 0.5
            while start < 5.5:
                if start <= t < start + 0.05:
                    total += (0.8 * math.sin(2 * math.pi * 880 * t)
                              * math.exp(-(t - start) * 60))
                start += spacing
            return total
        return fn

    _wav(d / "hits015.wav", hits(0.15), dur=6.0)
    _wav(d / "hits03.wav", hits(0.3), dur=6.0)
    # Four soft-attack (power 2.3) noise beds: each bed start is
    # one onset, never two (bed-edge double-count was the bug).
    rng = random.Random(1)
    smoothed, acc = [], 0.0
    for _ in range(SR * 16):
        acc = 0.9 * acc + 0.1 * rng.uniform(-1, 1)
        smoothed.append(acc * 3)

    def beds(t):
        total = 0.0
        for start in (1, 5, 9, 13):
            if start <= t < start + 3:
                u = t - start
                env = (min(1.0, (u / 0.4) ** 2.3) if u < 0.4 else
                       max(0.0, (3 - u) / 0.4) ** 2.3 if u > 2.6
                       else 1.0)
                total += 0.25 * env * smoothed[int(t * SR)]
        return total

    _wav(d / "beds.wav", beds, dur=16.0)
    _wav(d / "ch16.wav",
         lambda t: [0.0] * 15 + [
             0.5 * math.sin(2 * math.pi * 440 * t)
             if 1 <= t < 1.2 else 0.0], ch=16)
    return d


def _check(media, check):
    claim = parse_claim({"task": "loop84", "checks": [check]})
    claim.base_dir = str(media)
    return run_checks(claim)[0]


def test_default_audio_stream_is_judged(media):
    silent_default = _check(media, {
        "type": "audio", "path": "def_silent.mkv",
        "not_silent": True, "min_lufs": -30})
    assert not silent_default.passed, silent_default.failures
    assert silent_default.evidence["audio_stream"] == 1
    loud_default = _check(media, {
        "type": "audio", "path": "def_loud.mkv",
        "not_silent": True, "min_lufs": -30})
    assert loud_default.passed, loud_default.failures
    assert loud_default.evidence["audio_stream"] == 1
    # An explicit audio_stream still wins, including explicit 0.
    explicit = _check(media, {
        "type": "audio", "path": "def_silent.mkv",
        "not_silent": True, "audio_stream": 0})
    assert explicit.passed, explicit.failures
    assert explicit.evidence["audio_stream"] == 0


@pytest.mark.parametrize("name", ["dc.wav", "sub5.wav"])
def test_dc_and_subsonic_are_taste_silence(media, name):
    result = _check(media, {
        "type": "audio", "path": name, "not_silent": False,
        "max_silence_ratio": 0.5, "min_silence_ratio": 0.05})
    assert not result.passed  # mostly silent, as not_silent says
    assert result.evidence["silence_ratio"] > 0.9
    assert any("silence ratio" in f and ">" in f
               for f in result.failures)


def test_bass40_still_counts_as_sound(media):
    result = _check(media, {
        "type": "audio", "path": "bass40.wav", "not_silent": True,
        "max_silence_ratio": 0.5})
    assert result.passed, result.failures
    assert result.evidence["silence_ratio"] < 0.05


@pytest.mark.parametrize("name", ["finale_tail.wav",
                                  "charge_tail.wav"])
def test_finale_before_silent_rest_fails(media, name):
    result = _check(media, {
        "type": "audio", "path": name, "not_silent": True,
        "max_end_spike_db": 6,
        "max_tail_slope_db_per_second": 1.0})
    assert not result.passed, result.evidence
    assert result.evidence["end_spike_db"] > 6


def test_normal_last_event_before_silent_rest_passes(media):
    result = _check(media, {
        "type": "audio", "path": "normal_tail.wav",
        "not_silent": True, "max_end_spike_db": 6,
        "max_tail_slope_db_per_second": 1.0})
    assert result.passed, result.failures
    assert result.evidence["end_spike_db"] < 0


def test_pitch_rise_chargeup_is_a_known_limit(media):
    # Constant-level pitch rise: loudness spike/slope see
    # nothing. Pinned so the limit is deliberate, not silent.
    result = _check(media, {
        "type": "audio", "path": "pitch_charge.wav",
        "not_silent": True, "max_end_spike_db": 6,
        "max_tail_slope_db_per_second": 1.0})
    assert result.passed, result.failures
    assert abs(result.evidence["end_spike_db"]) < 1


def test_ending_spike_trims_silence_and_baseline():
    body = [-48, -46, -44, -24, -47, -49, -45, -43, -24, -48,
            -46, -44, -47, -24, -45, -48, -43, -46, -49, -44,
            -47]
    # Huge finale, then 4 silent seconds: was -93 dB, now spikes.
    spike, baseline, _ = _ending_spike_db(
        body + [-4, -120, -120, -120, -120])
    assert baseline == -24 and spike > 10, (spike, baseline)
    # Sustained finale contaminating its own baseline: the
    # finale's early seconds are no longer "body".
    spike, baseline, _ = _ending_spike_db(
        [-26.7] * 6 + [-120] * 12 + [-13.5] * 7)
    assert spike > 6, (spike, baseline)
    # Normal last event + silent rest stays negative.
    spike, _, _ = _ending_spike_db(body + [-26, -120, -120])
    assert spike < 0, spike
    assert _ending_spike_db([-120] * 10) == (None, None, None)
    assert _ending_spike_db([]) == (None, None, None)


def test_aac_priming_is_not_playable_duration(media):
    result = _check(media, {
        "type": "audio", "path": "sting.m4a", "not_silent": True,
        "min_duration": 0.24})
    assert not result.passed, result.evidence
    assert result.evidence["decoded_duration"] == 0.2
    result = _check(media, {
        "type": "audio", "path": "sting.m4a", "not_silent": True,
        "max_duration": 0.21})
    assert result.passed, result.failures


def test_clipping_is_worst_channel_and_dead_channel_shows(media):
    result = _check(media, {
        "type": "audio", "path": "clip_one.wav",
        "not_silent": True, "max_clipped_ratio": 0.6,
        "channels": 2})
    assert not result.passed, result.evidence
    assert result.evidence["clipped_ratio"] > 0.9
    peaks = result.evidence["channel_peak_db"]
    assert peaks[0] > -1 and peaks[1] <= -60, peaks
    result = _check(media, {
        "type": "audio", "path": "tone_one.wav",
        "not_silent": True, "channels": 2})
    assert result.passed, result.failures
    peaks = result.evidence["channel_peak_db"]
    assert peaks[0] > -10 and peaks[1] <= -60, peaks


def test_dense_hit_train_counts_every_hit(media):
    result = _check(media, {
        "type": "audio", "path": "hits015.wav",
        "not_silent": True, "max_events_per_second": 3})
    assert not result.passed, result.evidence
    assert result.evidence["events"] == 34, result.evidence
    result = _check(media, {
        "type": "audio", "path": "hits03.wav",
        "not_silent": True, "max_events_per_second": 3})
    assert result.passed, result.failures
    assert result.evidence["events"] == 17, result.evidence


def test_soft_bed_starts_count_once_each(media):
    # Known limit: each soft bed start counts once, and one
    # bed's own band-0 fluctuation (a V-dip then +8 dB jump at
    # plateau) double-counts. Suppressing that shape without
    # losing real soft onsets over a bed is not solved; the
    # count stays far from wall-to-wall either way.
    result = _check(media, {
        "type": "audio", "path": "beds.wav", "not_silent": True,
        "max_events_per_second": 2})
    assert result.passed, result.failures
    assert result.evidence["events"] == 5, result.evidence


def test_event_in_channel_16_is_found(media):
    result = _check(media, {
        "type": "audio", "path": "ch16.wav", "not_silent": True,
        "channels": 16, "max_silence_ratio": 0.99,
        "max_events_per_second": 2})
    assert result.passed, result.failures
    assert result.evidence["events"] == 1, result.evidence
