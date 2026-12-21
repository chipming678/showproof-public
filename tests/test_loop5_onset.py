"""Onset-over-bed + false-speech regression tests (cycle 5).

Findings on examples/junks/junk-03-tiny-city: the broadband onset
detector found 6 events of 13 event-tied sounds -- the bell, lamp
click, birdsong and crickets hide under the rolling-traffic bed,
which holds total RMS up so no window rises 10 dB over baseline.
And the video-score hook-delay check reported "first speech at
1.98s" on a track with zero speech (traffic + birdsong).

Fixes: a spectral onset leg (per-band contrast, checks.py
_audio_taste_failures) and honest naming (first_sound_at; the
score detail says sound onset, not detected speech). Calibration:
junk-01 19 -> 19 exact, junk-02 5 -> 12, junk-03 6 -> 15
(11 of 13 named sounds; both gradual whoosh swells still missed).

Run: pytest tests/test_loop5_onset.py OR
     python3 tests/test_loop5_onset.py
"""
import math
import os
import random
import shutil
import sys
import tempfile
import wave
from array import array

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof._videofix.analyze import Analysis, Segment
from showproof._videofix.probe import MediaInfo
from showproof._videofix.score import score
from showproof.checks import _audio_taste_failures

FFMPEG = shutil.which("ffmpeg")
REPO = os.path.join(os.path.dirname(__file__), "..")
SR = 16000


def _write_wav(path, samples, channels=1):
    frames = array("h", [max(-32767, min(32767, int(s * 32767)))
                         for s in samples])
    if sys.byteorder == "big":
        frames.byteswap()
    with wave.open(path, "wb") as out:
        out.setnchannels(channels)
        out.setsampwidth(2)
        out.setframerate(SR)
        out.writeframes(frames.tobytes())


def _low_bed(seconds, seed=7, gain=1.2):
    """Traffic-like bed: one-pole lowpassed noise, ~-17 dBFS RMS."""
    rng = random.Random(seed)
    out, acc = [], 0.0
    for _ in range(int(seconds * SR)):
        acc += 0.02 * (rng.gauss(0.0, 1.0) - acc)
        out.append(acc * gain)
    return out


def _add(samples, at, signal):
    start = int(at * SR)
    for i, value in enumerate(signal):
        if start + i < len(samples):
            samples[start + i] += value


def _tone(freq, seconds, gain, decay=9.0):
    return [gain * math.sin(2 * math.pi * freq * i / SR)
            * math.exp(-decay * i / SR)
            for i in range(int(seconds * SR))]


def _taste(path):
    evidence = {}
    failures = _audio_taste_failures(
        {"max_events_per_second": 99}, path, evidence, 120)
    assert not failures, failures
    return evidence


def _near(times, target, tol=0.2):
    return any(abs(t - target) <= tol for t in times)


def test_events_over_bed_are_found():
    if not FFMPEG:
        return
    with tempfile.TemporaryDirectory() as d:
        samples = _low_bed(14)
        _add(samples, 2.0, _tone(700, 0.35, 0.18))    # bell-like
        _add(samples, 4.5, _tone(3400, 0.3, 0.10))    # birdsong-like
        for pulse in range(4):                        # cricket group
            _add(samples, 7.0 + pulse * 0.085,
                 _tone(4300, 0.045, 0.06, decay=2.0))
        rng = random.Random(3)                        # lamp click
        _add(samples, 9.5, [rng.gauss(0.0, 0.15)
                            for _ in range(int(0.05 * SR))])
        _add(samples, 11.5, _tone(1200, 0.35, 0.12))
        path = os.path.join(d, "bed.wav")
        _write_wav(path, samples)
        evidence = _taste(path)
        times = evidence["event_times"]
        for target in (2.0, 4.5, 7.0, 9.5, 11.5):
            assert _near(times, target), (target, times)
        # Bed start + 5 events; the cricket pulses group into one.
        assert evidence["events"] <= 7, evidence
        assert evidence["spectral_events"] >= 4, evidence


def test_bed_alone_is_not_wall_to_wall():
    if not FFMPEG:
        return
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "bed.wav")
        _write_wav(path, _low_bed(10))
        evidence = _taste(path)
        # Only the bed starting; no phantom onsets from noise swell.
        assert evidence["events"] <= 2, evidence


def test_chirp_subpulses_group_into_one_onset():
    if not FFMPEG:
        return
    with tempfile.TemporaryDirectory() as d:
        samples = _low_bed(8)
        for chirp in range(3):  # one birdsong call, 0.19s apart
            _add(samples, 3.0 + chirp * 0.19,
                 _tone(3400 + chirp * 180, 0.13, 0.10, decay=2.0))
        path = os.path.join(d, "chirps.wav")
        _write_wav(path, samples)
        evidence = _taste(path)
        in_call = [t for t in evidence["event_times"]
                   if 2.8 <= t <= 3.8]
        assert len(in_call) == 1, evidence


def test_dense_events_over_bed_still_fail_density():
    if not FFMPEG:
        return
    with tempfile.TemporaryDirectory() as d:
        samples = _low_bed(10)
        for k in range(16):  # pops every 0.5s over the bed
            _add(samples, 1.0 + k * 0.5, _tone(900, 0.2, 0.25))
        path = os.path.join(d, "dense.wav")
        _write_wav(path, samples)
        evidence = {}
        failures = _audio_taste_failures(
            {"max_events_per_second": 1}, path, evidence, 120)
        assert failures and "onsets" in failures[0], failures
        assert evidence["events"] >= 14, evidence


def test_stereo_bed_and_event():
    if not FFMPEG:
        return
    with tempfile.TemporaryDirectory() as d:
        mono = _low_bed(6)
        _add(mono, 3.0, _tone(700, 0.35, 0.18))
        stereo = [s for sample in mono for s in (sample, sample)]
        path = os.path.join(d, "stereo.wav")
        _write_wav(path, stereo, channels=2)
        evidence = _taste(path)
        assert _near(evidence["event_times"], 3.0), evidence


def test_sustained_tone_offset_is_not_an_onset():
    # Band filters ring after an abrupt cutoff: the tone's end
    # showed a band level above -45 dBFS in a silent window and
    # counted as a second onset. The broadband floor guard stops it.
    if not FFMPEG:
        return
    with tempfile.TemporaryDirectory() as d:
        samples = [0.0] * (6 * SR)
        _add(samples, 1.0, _tone(440, 3.0, 0.5, decay=0.0))
        path = os.path.join(d, "tone.wav")
        _write_wav(path, samples)
        evidence = _taste(path)
        assert evidence["events"] == 1, evidence
        assert _near(evidence["event_times"], 1.0), evidence


def _junk_evidence(name):
    path = os.path.join(REPO, "examples", "junks", name, "final.mp4")
    if not FFMPEG or not os.path.exists(path):
        return None
    return _taste(path)


def test_junk01_unchanged_exact_19():
    evidence = _junk_evidence("junk-01-bouncing-ball")
    if evidence is None:
        return
    assert evidence["events"] == 19, evidence
    assert evidence["spectral_events"] == 0, evidence


def test_junk02_fold_and_puff_onsets_now_counted():
    evidence = _junk_evidence("junk-02-paper-plane")
    if evidence is None:
        return
    # Was 5 (broadband only). 12 = rustles/creases, launch, both
    # cloud puffs, landing scrape + tap.
    assert evidence["events"] == 12, evidence
    for target in (1.3, 2.5, 3.7, 4.6, 13.45, 17.05, 24.0):
        assert _near(evidence["event_times"], target), evidence


def test_junk03_events_over_traffic_bed_now_counted():
    evidence = _junk_evidence("junk-03-tiny-city")
    if evidence is None:
        return
    # Was 6. 14 = 11 of 13 named sounds (both gradual whoosh
    # swells still missed) + traffic-bed onsets; cycle 13
    # bed-swell grouping removed one traffic-bed pair (15->14);
    # cycle 36 counts the second chirp of each birdsong call
    # (14->17, see tests/test_loop36_onset.py); loop-113's
    # 32kHz taste decode finds the 3.8s chirp the 16kHz
    # resample deleted (17->18, still under the claim bound).
    assert evidence["events"] == 18, evidence
    assert evidence["spectral_events"] >= 8, evidence
    for target in (2.7, 3.6, 4.5, 9.8, 17.2, 17.6,
                   20.3, 21.1, 21.9, 23.85):
        assert _near(evidence["event_times"], target), evidence


def _analysis():
    info = MediaInfo(path="x.mp4", duration=26.0, width=720,
                     height=1280, fps=30.0, has_audio=True,
                     has_video=True)
    # junk-03 shape: first sound (traffic) at 1.98s, zero speech.
    return Analysis(info=info, silences=[Segment(0.0, 1.98)],
                    motion_active_ratio=0.8,
                    loudness={"input_i": "-21.6"}, peak_db=-1.2)


def test_first_sound_is_not_called_speech():
    analysis = _analysis()
    assert analysis.first_sound_at == 1.98
    # Deprecated alias still works for existing callers.
    assert analysis.first_speech_at == 1.98
    result = score(analysis)  # speech profile, author-declared
    hook = next(c for c in result["checks"]
                if c["name"] == "hook-delay")
    assert "first sound at 1.98s" in hook["detail"], hook
    assert "not detected speech" in hook["detail"], hook
    assert "first speech" not in hook["detail"], hook
    # Grading unchanged: 1.98s delay still fails the hook check.
    assert hook["status"] == "fail", hook


def test_sfx_profile_still_skips_hook_delay():
    result = score(_analysis(), profile="sfx")
    hook = next(c for c in result["checks"]
                if c["name"] == "hook-delay")
    assert hook["status"] == "skip", hook


if __name__ == "__main__":
    failures = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"PASS {name}")
            except Exception as exc:  # noqa: BLE001
                failures += 1
                print(f"FAIL {name}: {exc!r}")
    total = sum(1 for n in globals() if n.startswith("test_"))
    print(f"\n{total - failures}/{total} passed")
    raise SystemExit(1 if failures else 0)
