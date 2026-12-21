"""Bed-swell false-onset regression tests (cycle 13).

Finding on examples/junks/junk-11-one-kite: 18 onsets detected
for 11 discrete events. Every discrete event landed, but smooth
wind/flutter bed swells registered as extra onset PAIRS ~0.2s
apart (gust 2.95+3.15s, dip 13.4+13.6s, descent flutter
19.3+19.55s, plus a 21.0s flutter ramp into the 21.2s flap).
A speed-following bed inflated the count an events/s ceiling
judges, so a well-behaved bed could fail audio-taste.

Envelope data: the second of each pair rises <=4.2 dB over the
previous 50ms window with a monotonic (non-dipping) envelope --
contrast stays high only because the 0.5s median baseline lags
the climb, and higher bands cross later against still-quiet
baselines. Real close pairs on the other junks either dip
>=3.9 dB between hits (decay) or rise >=7.4 dB (the hit).

Fix (checks.py _audio_taste_failures): a candidate <=0.5s after
the previous candidate, rising <6 dB over the previous window
with no >2 dB envelope dip since, is a swell continuation --
suppressed (evidence: swell_continuations), extending the
refractory so a long swell counts once. A sharp >=10 dB hit
breaks through that extended refractory, and one landing
<=0.3s after a soft swell start with no dip merges into it,
retimed to the hit; a previous sharp hit is never merged away.

Calibration before -> after: junk-11 18 -> 14 (11 discrete +
gust/dip/flutter bed gestures, flap retimed to 21.2s), junk-03
15 -> 14, junk-04 25 -> 24, junk-05 14 -> 13 (water fade-in
counts once, was a documented phantom pair), junk-06 14 -> 12;
junk-01 19, junk-02 12, junk-07 5, junk-08 13, junk-09 19
unchanged. No discrete event lost on any junk.

Run: pytest tests/test_loop13_onset.py OR
     python3 tests/test_loop13_onset.py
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

from showproof.checks import _audio_taste_failures

FFMPEG = shutil.which("ffmpeg")
REPO = os.path.join(os.path.dirname(__file__), "..")
SR = 16000


def _write_wav(path, samples):
    frames = array("h", [max(-32767, min(32767, int(s * 32767)))
                         for s in samples])
    if sys.byteorder == "big":
        frames.byteswap()
    with wave.open(path, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(SR)
        out.writeframes(frames.tobytes())


def _wind(seconds, seed=7):
    """Lowpassed noise, unit RMS: a wind/flutter bed voice.
    Two cascaded one-poles (~500 Hz, like junk-11's butter(2,
    520) wind) plus a little bandpassed flutter; a much lower
    cutoff would crest several dB per 50ms window on its own."""
    rng = random.Random(seed)
    raw, acc1, acc2, slow = [], 0.0, 0.0, 0.0
    for _ in range(int(seconds * SR)):
        x = rng.gauss(0.0, 1.0)
        acc1 += 0.2 * (x - acc1)
        acc2 += 0.2 * (acc1 - acc2)
        slow += 0.04 * (x - slow)
        raw.append(acc2 + 0.25 * (acc1 - slow))
    level = math.sqrt(sum(v * v for v in raw) / len(raw))
    return [v / level for v in raw]


def _smoothstep(x):
    x = max(0.0, min(1.0, x))
    return x * x * (3 - 2 * x)


def _swell(seconds=10, start=2.0, rise=1.4, hold_until=6.0,
           fall=1.5, rms=0.16, seed=7):
    """Silence, one smooth bed swell up, hold, smooth fade."""
    bed = _wind(seconds, seed)
    out = []
    for i, v in enumerate(bed):
        t = i / SR
        gain = (_smoothstep((t - start) / rise)
                * (1 - _smoothstep((t - hold_until) / fall)))
        out.append(v * rms * gain)
    return out


def _click(amp=0.55):
    """Discrete snap: short bright burst, fast decay."""
    rng = random.Random(4)
    out, acc = [], 0.0
    for i in range(int(0.08 * SR)):
        x = rng.gauss(0.0, 1.0)
        acc += 0.45 * (x - acc)
        t = i / SR
        out.append(amp * acc * math.exp(-30 * t)
                   + 0.25 * amp * math.sin(2 * math.pi * 2400 * t)
                   * math.exp(-40 * t))
    return out


def _thump(amp=0.6):
    return [amp * math.sin(2 * math.pi * 120 * i / SR)
            * math.exp(-16 * i / SR)
            for i in range(int(0.35 * SR))]


def _add(samples, at, signal):
    start = int(at * SR)
    for i, value in enumerate(signal):
        if start + i < len(samples):
            samples[start + i] += value


def _taste(samples, bound=99):
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "bed.wav")
        _write_wav(path, samples)
        evidence = {}
        failures = _audio_taste_failures(
            {"max_events_per_second": bound}, path, evidence, 120)
        return evidence, failures


def _near(times, target, tol=0.2):
    return any(abs(t - target) <= tol for t in times)


def test_smooth_swell_counts_once():
    if not FFMPEG:
        return
    # One gust: silence -> smooth 1.4s climb -> hold -> fade.
    # The climb must not re-fire at refractory expiry or in
    # later bands; the swell is one gesture, counted once.
    evidence, failures = _taste(_swell())
    assert not failures, failures
    assert evidence["events"] == 1, evidence
    assert evidence["swell_continuations"] >= 1, evidence


def test_two_swells_count_twice():
    if not FFMPEG:
        return
    samples = _swell(seconds=16, start=2.0, hold_until=5.0)
    second = _swell(seconds=16, start=9.0, hold_until=12.0,
                    seed=23)
    samples = [a + b for a, b in zip(samples, second)]
    evidence, failures = _taste(samples)
    assert not failures, failures
    assert evidence["events"] == 2, evidence


def test_discrete_hits_still_land():
    if not FFMPEG:
        return
    samples = [0.0] * (10 * SR)
    for at in (2.0, 4.0, 6.0):
        _add(samples, at, _click())
    _add(samples, 8.0, _thump())
    evidence, failures = _taste(samples)
    assert not failures, failures
    assert evidence["events"] == 4, evidence
    for target in (2.0, 4.0, 6.0, 8.0):
        assert _near(evidence["event_times"], target), evidence


def test_close_sharp_hits_both_count():
    if not FFMPEG:
        return
    # Two sharp hits 0.25s apart with a decay dip between: a
    # previous sharp hit is never merged away.
    samples = [0.0] * (8 * SR)
    _add(samples, 3.0, _thump())
    _add(samples, 3.25, _thump())
    _add(samples, 5.0, _click())
    _add(samples, 5.25, _click())
    evidence, failures = _taste(samples)
    assert not failures, failures
    assert evidence["events"] == 4, evidence


def test_hit_over_swell_hold_counts():
    if not FFMPEG:
        return
    samples = _swell()
    _add(samples, 5.0, _click())
    evidence, failures = _taste(samples)
    assert not failures, failures
    assert evidence["events"] == 2, evidence
    assert _near(evidence["event_times"], 5.0), evidence


def test_hit_during_swell_climb_counts():
    if not FFMPEG:
        return
    # Click mid-climb, while swell continuations are being
    # suppressed around it: the sharp hit breaks through the
    # extended refractory instead of being grouped away.
    samples = _swell(start=2.0, rise=3.0, hold_until=7.0)
    _add(samples, 3.8, _click())
    evidence, failures = _taste(samples)
    assert not failures, failures
    assert _near(evidence["event_times"], 3.8), evidence
    assert evidence["events"] == 2, evidence


def test_dense_sharp_hits_still_fail_density():
    if not FFMPEG:
        return
    # Wall-to-wall forced SFX at 4/s must still trip the
    # ceiling: grouping only swallows soft swell continuations,
    # never sharp hits.
    samples = [0.0] * (8 * SR)
    for k in range(16):
        _add(samples, 1.5 + k * 0.25, _click())
    evidence, failures = _taste(samples, bound=1)
    assert failures and "onsets" in failures[0], failures
    assert evidence["events"] >= 14, evidence


def test_silence_stays_silent():
    if not FFMPEG:
        return
    # Silence is allowed: no bed, no hits, no onsets invented.
    evidence, failures = _taste([0.0] * (6 * SR))
    assert not failures, failures
    assert evidence["events"] == 0, evidence


# Exact calibration counts, before -> after in the docstring.
# Junk renders are gitignored scraps: absent in a fresh clone,
# where these simply do not run. junk-10/12 excluded (other
# workers' scraps, not calibrated here).
# Cycle 36 (0.4s per-band refractory, sharp-hit CFAR floor):
# junk-03 14 -> 17 (second chirp of each birdsong call, 0.4s
# after the first, now counted), junk-06 12 -> 13 (panel
# whirr between click and latch); all other counts unchanged,
# junk-11 swell grouping still 14. See test_loop36_onset.py.
_JUNK_COUNTS = {
    "junk-01-bouncing-ball": 19,
    "junk-02-paper-plane": 12,
    "junk-03-tiny-city": 18,  # loop-113: 32kHz taste finds 3.8s chirp
    "junk-04-one-minute": 25,  # loop-84: lub-dub 2nd thump now counts
    "junk-05-last-light": 13,
    "junk-06-small-orbit": 14,  # loop-84: panel click + whirr start
    "junk-07-night-train": 5,
    "junk-08-one-egg": 13,
    "junk-09-one-seed": 20,  # loop-113: 32kHz finds bee landing tap 22.0s
    "junk-11-one-kite": 14,
}


def _junk_evidence(name):
    path = os.path.join(REPO, "examples", "junks", name, "final.mp4")
    if not FFMPEG or not os.path.exists(path):
        return None
    evidence = {}
    failures = _audio_taste_failures(
        {"max_events_per_second": 99}, path, evidence, 120)
    assert not failures, failures
    return evidence


def test_junk_calibration_counts():
    for name, expected in _JUNK_COUNTS.items():
        evidence = _junk_evidence(name)
        if evidence is None:
            continue
        assert evidence["events"] == expected, (name, evidence)


def test_junk11_discrete_events_land_no_pairs():
    evidence = _junk_evidence("junk-11-one-kite")
    if evidence is None:
        return
    # 11 discrete events + gust/dip/flutter bed gestures = 14.
    # Every discrete event lands; no 0.2s swell pairs remain.
    for target in (2.2, 4.0, 4.6, 5.2, 10.5, 12.0, 14.8, 15.25,
                   20.0, 21.2, 22.5):
        assert _near(evidence["event_times"], target), evidence
    times = evidence["event_times"]
    assert all(b - a > 0.3 for a, b in zip(times, times[1:])), \
        evidence
    assert evidence["swell_continuations"] >= 3, evidence


def test_junk05_snap_and_blip_both_count():
    evidence = _junk_evidence("junk-05-last-light")
    if evidence is None:
        return
    # Real close pair (snap 15.15 + bubble blip 15.45, sharp
    # rise) survives grouping; only the water fade-in phantom
    # at 0.35 is gone.
    assert _near(evidence["event_times"], 15.15), evidence
    assert _near(evidence["event_times"], 15.45), evidence
    assert not _near(evidence["event_times"], 0.35, tol=0.1), \
        evidence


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
