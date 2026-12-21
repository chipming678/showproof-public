"""Onset-over-hiss-bed regression tests (cycle 9, round 2).

Findings on examples/junks/junk-08-one-egg: the sizzle bed is
broadband hiss filling every onset band, so the cycle-5 spectral
leg's fixed 8 dB contrast bar found only 7 of 17 event-tied
sounds. The five bubble pops stand 5.3-7.0 dB over their band
baseline; the plate set-down peaks below the -45 dBFS band
floor in every band; the knob-off click, both scrapes and the
flip whoosh vanish into the bed.

Fix (checks.py _audio_taste_failures): the spectral contrast
bar is CFAR-style, scaled by the band's own recent variability
-- clamp(6 * MAD of the previous 2s of band levels, 5, 8) dB,
only with >=1s of history over an audible-in-band bed
(baseline >= -65 dBFS) -- and the band floor drops to -55 dBFS
over such a bed. A stationary hiss band fluctuates by only
0.3-0.7 dB MAD above 400 Hz, so 5 dB is already far outside
its own noise; fluctuating traffic/rumble/rolling beds and
the crackly 0-150 Hz band keep a bar at or near the old 8 dB.

Calibration before -> after, no phantom onsets added anywhere:
junk-01 19 -> 19, junk-02 12 -> 12, junk-03 15 -> 15 (18.6s
car whoosh now counted, cricket pulses group into one),
junk-04 25 -> 25, junk-05 12 -> 14 (school swish + the bubble
blip after the snap, both real), junk-06 14 -> 14, junk-07
5 -> 5, junk-08 7 -> 13 (all five pops + plate set-down;
knob-off click, scrapes and whoosh still missed -- the
scrapes/whoosh are same-spectrum swells ~1 dB over the sizzle).

Run: pytest tests/test_loop9_onset.py OR
     python3 tests/test_loop9_onset.py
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


def _hiss_bed(seconds, seed=8, rms=0.045, crackle=True):
    """Frying-like bed: highpassed noise + sparse crackle ticks,
    ~-27 dBFS RMS, filling every onset band like junk-08."""
    rng = random.Random(seed)
    raw, acc, tick_acc = [], 0.0, 0.0
    for _ in range(int(seconds * SR)):
        x = rng.gauss(0.0, 1.0)
        acc += 0.03 * (x - acc)
        value = x - acc
        if crackle:
            tick = rng.gauss(0.0, 1.0) if rng.random() < 0.0016 else 0.0
            tick_acc += 0.1 * (tick - tick_acc)
            value += (tick - tick_acc) * 1.4
        raw.append(value)
    level = math.sqrt(sum(v * v for v in raw) / len(raw))
    return [v * rms / level for v in raw]


def _add(samples, at, signal):
    start = int(at * SR)
    for i, value in enumerate(signal):
        if start + i < len(samples):
            samples[start + i] += value


def _pop(amp=0.07):
    """Bubble pop: 620 -> 240 Hz chirp, fast decay (junk-08 shape).
    At this level it stands ~6 dB over its band baseline -- under
    the old fixed 8 dB bar, over the CFAR bar for a stable band."""
    out, phase = [], 0.0
    for i in range(int(0.10 * SR)):
        t = i / SR
        phase += 2 * math.pi * (620 - 380 * t / 0.10) / SR
        out.append(amp * math.sin(phase) * math.exp(-26 * t)
                   * min(1.0, t / 0.005))
    return out


def _taste(samples):
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "bed.wav")
        _write_wav(path, samples)
        evidence = {}
        failures = _audio_taste_failures(
            {"max_events_per_second": 99}, path, evidence, 120)
        assert not failures, failures
        return evidence


def _near(times, target, tol=0.2):
    return any(abs(t - target) <= tol for t in times)


def test_hiss_bed_alone_is_not_wall_to_wall():
    if not FFMPEG:
        return
    # Crackle ticks included: the volatile low band keeps its
    # 8 dB bar, so bed crackle is not counted as events.
    evidence = _taste(_hiss_bed(12))
    assert evidence["events"] <= 2, evidence


def test_pops_over_hiss_are_found():
    if not FFMPEG:
        return
    samples = _hiss_bed(12)
    for at in (3.0, 5.5, 8.0):
        _add(samples, at, _pop())
    evidence = _taste(samples)
    for target in (3.0, 5.5, 8.0):
        assert _near(evidence["event_times"], target), evidence
    # Bed start + 3 pops, no crackle phantoms between them.
    assert evidence["events"] <= 5, evidence
    assert evidence["spectral_events"] >= 3, evidence


def test_click_over_hiss_is_found():
    if not FFMPEG:
        return
    rng = random.Random(4)
    click, acc = [], 0.0
    for i in range(int(0.05 * SR)):
        x = rng.gauss(0.0, 1.0)
        acc += 0.4 * (x - acc)
        t = i / SR
        click.append(0.08 * acc * math.exp(-16 * t)
                     + 0.03 * math.sin(2 * math.pi * 1400 * t)
                     * math.exp(-34 * t))
    samples = _hiss_bed(10)
    _add(samples, 4.0, click)
    evidence = _taste(samples)
    assert _near(evidence["event_times"], 4.0), evidence
    assert evidence["events"] <= 3, evidence


def test_fluctuating_hiss_bed_alone_has_no_phantoms():
    if not FFMPEG:
        return
    # Slow amplitude swell: the band MAD grows with the swell,
    # so the CFAR bar rises instead of firing on the bed itself.
    samples = _hiss_bed(14)
    samples = [v * (0.65 + 0.55 * math.sin(2 * math.pi * 0.13 * i / SR))
               for i, v in enumerate(samples)]
    evidence = _taste(samples)
    assert evidence["events"] <= 2, evidence
    # Random-walk gain, smoothed: a wandering bed level is not
    # a stream of onsets.
    rng = random.Random(2)
    gain, gains = 1.0, []
    for i in range(14 * SR):
        if i % (SR // 4) == 0:
            gain = max(0.45, min(1.7, gain + rng.gauss(0.0, 0.12)))
        gains.append(gain)
    smoothed, acc = [], gains[0]
    for gain in gains:
        acc += 0.00025 * (gain - acc)
        smoothed.append(acc)
    samples = _hiss_bed(14)
    samples = [v * smoothed[i] for i, v in enumerate(samples)]
    evidence = _taste(samples)
    assert evidence["events"] <= 2, evidence


def test_dense_pops_over_hiss_still_fail_density():
    if not FFMPEG:
        return
    samples = _hiss_bed(10)
    for k in range(16):  # pops every 0.5s over the hiss
        _add(samples, 1.5 + k * 0.5, _pop())
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "dense.wav")
        _write_wav(path, samples)
        evidence = {}
        failures = _audio_taste_failures(
            {"max_events_per_second": 1}, path, evidence, 120)
        assert failures and "onsets" in failures[0], failures
        assert evidence["events"] >= 14, evidence


def test_quiet_thud_over_fading_hiss_is_found():
    if not FFMPEG:
        return
    # Plate set-down shape: every band peaks below the old
    # -45 dBFS floor, but with >8 dB contrast over the dying
    # bed, so the lowered -55 floor over an audible bed counts it.
    samples = _hiss_bed(11)
    samples = [v * (1.0 if i / SR < 6
                    else max(0.08, 1 - (i / SR - 6) / 2.5))
               for i, v in enumerate(samples)]
    thud = [0.014 * math.sin(2 * math.pi * 140 * i / SR)
            * math.exp(-9 * i / SR) for i in range(int(0.3 * SR))]
    _add(samples, 8.0, thud)
    evidence = _taste(samples)
    assert _near(evidence["event_times"], 8.0), evidence
    assert evidence["events"] <= 3, evidence


def test_quiet_blip_over_silent_band_is_not_an_onset():
    if not FFMPEG:
        return
    # The -55 floor applies only over an audible-in-band bed:
    # a -54 dBFS blip in a silent band during a loud low tone
    # must not become a spectral onset.
    samples = [0.0] * (6 * SR)
    _add(samples, 1.0, [0.3 * math.sin(2 * math.pi * 200 * i / SR)
                        for i in range(4 * SR)])
    _add(samples, 3.0, [0.006 * math.sin(2 * math.pi * 3400 * i / SR)
                        for i in range(int(0.2 * SR))])
    evidence = _taste(samples)
    assert evidence["events"] == 1, evidence
    assert _near(evidence["event_times"], 1.0), evidence


def test_scrape_swell_over_hiss_still_missed_known_limit():
    if not FFMPEG:
        return
    # Documented limit, not a goal: a same-spectrum noise swell
    # ~1 dB over the sizzle is indistinguishable from the bed
    # (junk-08 scrapes/whoosh). If this starts passing, the
    # detector got better -- update the calibration notes.
    rng = random.Random(9)
    scrape, acc = [], 0.0
    for i in range(int(0.75 * SR)):
        x = rng.gauss(0.0, 1.0)
        acc += 0.18 * (x - acc)
        scrape.append((x - acc) * 0.05
                      * math.sin(math.pi * i / (0.75 * SR)) ** 1.5)
    samples = _hiss_bed(10)
    _add(samples, 5.0, scrape)
    evidence = _taste(samples)
    assert evidence["events"] <= 2, evidence


# Exact calibration counts, before -> after in the docstring.
# Cycle 13 bed-swell grouping then removed phantom swell pairs:
# junk-03 15->14, junk-04 25->24, junk-05 14->13, junk-06 14->12
# (see tests/test_loop13_onset.py); cycle 36 then counted
# periodic hits 0.4s apart: junk-03 14->17 (second chirps),
# junk-06 12->13 (panel whirr), see tests/test_loop36_onset.py.
# Counts below are current. Junk renders are gitignored
# scraps: absent in a fresh clone, where these do not run.
_JUNK_COUNTS = {
    "junk-01-bouncing-ball": 19,
    "junk-02-paper-plane": 12,
    "junk-03-tiny-city": 18,  # loop-113: 32kHz taste finds 3.8s chirp
    "junk-04-one-minute": 25,  # loop-84: lub-dub 2nd thump now counts
    "junk-05-last-light": 13,
    "junk-06-small-orbit": 14,  # loop-84: panel click + whirr start
    "junk-07-night-train": 5,
    "junk-08-one-egg": 13,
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


def test_junk_calibration_counts_no_phantoms():
    for name, expected in _JUNK_COUNTS.items():
        evidence = _junk_evidence(name)
        if evidence is None:
            continue
        assert evidence["events"] == expected, (name, evidence)


def test_junk08_pops_and_plate_now_counted():
    evidence = _junk_evidence("junk-08-one-egg")
    if evidence is None:
        return
    # Was 7. 13 = tap, crack, knob-on, splat, sizzle swell,
    # five bubble pops, flip land, plate set-down, clink.
    for target in (5.2, 6.9, 8.5, 10.2, 11.7, 21.7):
        assert _near(evidence["event_times"], target), evidence


def test_junk05_swish_and_blip_now_counted():
    evidence = _junk_evidence("junk-05-last-light")
    if evidence is None:
        return
    # Was 12. The 4.6s school swish over the water bed and the
    # 15.45s bubble blip after the 15.2s snap are both real.
    assert _near(evidence["event_times"], 4.7), evidence
    assert _near(evidence["event_times"], 15.45), evidence


def test_junk03_whoosh_now_counted():
    evidence = _junk_evidence("junk-03-tiny-city")
    if evidence is None:
        return
    # The 18.6s car whoosh is counted and the cricket pulses
    # group into one onset instead of two (count 14 since the
    # cycle-13 bed-swell grouping removed a traffic-bed pair).
    assert _near(evidence["event_times"], 18.4), evidence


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
