"""Loop-281 adversarial audio round 10.

Bugs pinned here (all reproduced before the fix):
- Staircase-decay outro disguise: a finale (-9 dB seconds over
  a -28 dB body) decaying in steps (-14/-19/-24, then
  body-level seconds) measured end_spike -19.0 and PASSed
  max_end_spike_db 2 -- loop-244's relative leg needed every
  later second >=10 dB below the finale at once, and the
  finale's own seconds contaminated the main baseline. A
  monotonic-ish decay ending >=10 dB below is now judged
  (+19.0; all 73 junks keep exact spike values).
- Charge-up staircase/dip disguises: a swell to -12 dB
  decaying in steps read tail slope -2.2, and a rise with one
  dip second (-32/-36/-20/-9) read -3.8; both PASSed
  max_tail_slope 0.5. The disguise leg now allows a <=6 dB
  dip in the rise and a staircase outro whose peak stands
  >=6 dB over the first half's baseline (without that guard,
  junk-19/55/56 event rises fit +3.4..+4.2; with it, all 73
  junks keep exact slope values).
- Dithered flat-top + decoy peak: square / clipped-sine /
  tanh-saturated bodies at -12 dB plus +-0.004 noise and the
  loop-244 decoy click read clipped_ratio 0.001 and PASSed
  max_clipped_ratio 0.01 -- exact pinned-at-peak counting
  needs samples exactly at the block peak. Per-block crest
  factor survives dither (0.14/0.76/0.77 dB vs sine 3.14,
  organ 4.7, MP3 square 3.3); blocks under 1.5 dB crest now
  read block_low_crest_ratio ~0.96.
- Same-band tick train over a bed: ticks every 0.25 s counted
  exactly half (2.0/s at a true 4/s, PASSing a 2.5 bound)
  under the 0.4 s per-band refractory, while alternating-pitch
  ticks counted in full. Dense candidates recurring for >=4 s
  are a sustained train and count from then on (48 of 56);
  birdsong/cricket sub-pulse grouping is unchanged (junk-03
  stays 18, its cricket burst spans 2.4 s).
- Extension lies: a WAV renamed .snd/.ram/.qcp/.mmf/.vqf/
  .mxf/.m2t/.m2v/.h264/.swf/.f4b/.f4p/.ismv/.wtv/.dv/.gxf/
  .nut/.ivf/.roq passed every gate.

Pinned sound / known limits: motion correlation passes
aligned bursts (0.94) and fails reversed (mirror) bursts,
2x-sped bursts and a constant bed; gated LUFS passes
min_lufs alone but fails paired max_silence_ratio;
channel duplication raises LUFS by the BS.1770 definition
(mono -23.8, dual-mono -20.8, 5.1 -16.1 at the same
per-channel level -- channels are in the receipt); a
wall-to-wall burst diluted by a 40 s silent tail passes the
average density/silence bounds by design (span denominators
false-fail 24 of 73 junk claims; pair max_duration) but the
receipt now shows trailing_silence_s and max_events_in_5s;
a -44 dB bed fills silence windows (the -45 dB floor);
truncated Ogg/Opus/WAV fail duration.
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

from showproof.checks import run_checks  # noqa: E402
from showproof.claim import parse_claim  # noqa: E402

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="ffmpeg/ffprobe required")


def _wav(path, fn, dur=14.0, sr=48000, ch=1):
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


def _seg(db):
    return 10 ** (db / 20) * 1.414


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    d = tmp_path_factory.mktemp("loop281")
    # Staircase finale + established-level control.
    levels = [-28] * 10 + [-9, -9, -14, -19, -24, -28, -28, -28]
    _wav(d / "stair.wav",
         lambda t: _seg(levels[min(int(t), 17)])
         * math.sin(2 * math.pi * 440 * t), dur=18.0)
    _wav(d / "control.wav",
         lambda t: _seg(-28) * math.sin(2 * math.pi * 440 * t),
         dur=18.0)
    # Charge-up staircase + dip variants.
    def charge_stair(t):
        if t < 10:
            db = -40
        elif t < 14:
            db = -40 + (t - 10) / 4 * 31
        elif t < 15:
            db = -14
        elif t < 16:
            db = -19
        elif t < 17:
            db = -24
        else:
            db = -28
        return _seg(db) * math.sin(2 * math.pi * 440 * t)
    _wav(d / "chargestair.wav", charge_stair, dur=20.0)
    dip_levels = [-40] * 10 + [-32, -36, -20, -9] + [-28] * 4
    _wav(d / "chargedip.wav",
         lambda t: _seg(dip_levels[min(int(t), 17)])
         * math.sin(2 * math.pi * 440 * t), dur=18.0)
    # Dithered flat-tops + decoy click; sine/organ controls.
    random.seed(1)
    noise = [random.uniform(-0.004, 0.004)
             for _ in range(48000 * 6)]
    click = lambda t: 0.9 * math.sin(2 * math.pi * 1000 * t)
    _wav(d / "sqnoise.wav",
         lambda t: click(t) if t < 0.05 else
         0.25 * (1 if math.sin(2 * math.pi * 220 * t) >= 0
                 else -1) + noise[int(t * 48000)], dur=6.0)
    _wav(d / "clipnoise.wav",
         lambda t: click(t) if t < 0.05 else
         max(-0.25, min(0.25,
                        0.8 * math.sin(2 * math.pi * 220 * t)))
         + noise[int(t * 48000)], dur=6.0)
    _wav(d / "tanh.wav",
         lambda t: click(t) if t < 0.05 else
         0.25 * math.tanh(4 * math.sin(2 * math.pi * 220 * t))
         / math.tanh(4), dur=6.0)
    _wav(d / "sinenoise.wav",
         lambda t: click(t) if t < 0.05 else
         0.25 * math.sin(2 * math.pi * 220 * t)
         + noise[int(t * 48000)], dur=6.0)
    _wav(d / "organ.wav",
         lambda t: 0.3 * math.sin(2 * math.pi * 220 * t)
         + 0.15 * math.sin(2 * math.pi * 440 * t)
         + 0.08 * math.sin(2 * math.pi * 660 * t), dur=6.0)
    # Same-band tick train over a bed + alternating control.
    random.seed(3)
    bed = [random.gauss(0, 0.05) for _ in range(48000 * 14)]

    def ticks(t):
        value = bed[int(t * 48000)]
        phase = t % 0.25
        if phase < 0.05:
            value += (0.15 * math.sin(2 * math.pi * 2400 * t)
                      * math.exp(-phase * 50))
        return value
    _wav(d / "ticks.wav", ticks, dur=14.0)

    def alt_ticks(t):
        value = bed[int(t * 48000)]
        phase = t % 0.25
        freq = [300, 800, 2400, 5000][int(t / 0.25) % 4]
        if phase < 0.05:
            value += (0.15 * math.sin(2 * math.pi * freq * t)
                      * math.exp(-phase * 50))
        return value
    _wav(d / "altticks.wav", alt_ticks, dur=14.0)
    # Extension lies + real-format controls.
    _wav(d / "tone.wav",
         lambda t: 0.5 * math.sin(2 * math.pi * 440 * t), dur=2.0)
    for ext in ("snd", "ram", "qcp", "mmf", "vqf", "mxf", "m2t",
                "m2v", "h264", "swf", "f4b", "f4p", "ismv", "wtv",
                "dv", "gxf", "nut", "ivf", "roq"):
        shutil.copy(d / "tone.wav", d / f"renamed.{ext}")
    for name, args in (
            ("real.snd", ["-c:a", "pcm_mulaw", "-f", "au"]),
            ("real.m2t", ["-c:a", "aac", "-f", "mpegts"]),
            ("real.f4b", ["-c:a", "aac", "-f", "mp4"]),
            ("real.nut", ["-c:a", "pcm_s16le", "-f", "nut"]),
            ("real.swf", ["-ar", "44100", "-c:a", "libmp3lame",
                          "-f", "swf"])):
        _ffmpeg("-i", str(d / "tone.wav"), *args, str(d / name))
    # Motion-correlation videos: box moves 2-3s and 6-7s.
    for label, fn in (
            ("aligned",
             lambda t: 0.4 * math.sin(2 * math.pi * 880 * t)
             if (2 <= t < 3 or 6 <= t < 7) else 0.0),
            ("reversed",
             lambda t: 0.4 * math.sin(2 * math.pi * 880 * t)
             if (9 <= t < 10 or 5 <= t < 6) else 0.0),
            ("sped",
             lambda t: 0.4 * math.sin(2 * math.pi * 880 * t)
             if (1 <= t < 1.5 or 3 <= t < 3.5) else 0.0),
            ("constant",
             lambda t: 0.2 * math.sin(2 * math.pi * 440 * t))):
        _wav(d / f"c-{label}.wav", fn, dur=12.0)
        width, height, fps = 160, 120, 10
        proc = subprocess.Popen(
            ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo",
             "-pix_fmt", "gray", "-s", f"{width}x{height}",
             "-r", str(fps), "-i", "-",
             "-i", str(d / f"c-{label}.wav"),
             "-c:v", "libx264", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-shortest", str(d / f"c-{label}.mp4")],
            stdin=subprocess.PIPE)
        for frame_no in range(fps * 12):
            t = frame_no / fps
            frame = bytearray(width * height)
            if 2 <= t < 3:
                x = int(10 + (t - 2) * 120)
            elif 6 <= t < 7:
                x = int(10 + (t - 6) * 120)
            elif t >= 3:
                x = 130
            else:
                x = 10
            for yy in range(50, 80):
                for xx in range(x, x + 30):
                    frame[yy * width + xx] = 255
            proc.stdin.write(bytes(frame))
        proc.stdin.close()
        proc.wait()
    # Padding / bed / LUFS pins.
    def wall(t):
        if t >= 10:
            return 0.0
        phase = t % 0.2
        return (0.4 * math.sin(2 * math.pi * 880 * t)
                * math.exp(-phase * 30) if phase < 0.1 else 0.0)
    _wav(d / "wallpad.wav", wall, dur=50.0)
    _wav(d / "bed44.wav",
         lambda t: _seg(-44) * math.sin(2 * math.pi * 220 * t),
         dur=12.0)
    _wav(d / "gated.wav",
         lambda t: 0.5 * math.sin(2 * math.pi * 440 * t)
         if t % 4 < 0.5 else 0.0, dur=16.0)
    _wav(d / "mono.wav",
         lambda t: 0.1 * math.sin(2 * math.pi * 440 * t), dur=6.0)
    _wav(d / "dual.wav",
         lambda t: [0.1 * math.sin(2 * math.pi * 440 * t)] * 2,
         dur=6.0, ch=2)
    _wav(d / "five.wav",
         lambda t: [0.1 * math.sin(2 * math.pi * 440 * t)] * 6,
         dur=6.0, ch=6)
    # Truncated streams.
    _wav(d / "long.wav",
         lambda t: 0.4 * math.sin(2 * math.pi * 440 * t), dur=10.0)
    for name, codec in (("long.ogg", "libvorbis"),
                        ("long.opus", "libopus")):
        _ffmpeg("-i", str(d / "long.wav"), "-c:a", codec,
                str(d / name))
        data = (d / name).read_bytes()
        (d / ("trunc" + name[4:])).write_bytes(data[:len(data) // 3])
    data = (d / "long.wav").read_bytes()
    (d / "trunc.wav").write_bytes(data[:len(data) // 3])
    return d


def _check(media, check):
    claim = parse_claim({"task": "loop281", "checks": [check]})
    claim.base_dir = str(media)
    return run_checks(claim)[0]


def test_staircase_finale_fails_spike(media):
    result = _check(media, {
        "type": "audio", "path": "stair.wav",
        "max_end_spike_db": 2})
    assert not result.passed, result.evidence
    assert result.evidence["end_spike_db"] > 15
    result = _check(media, {
        "type": "audio", "path": "control.wav",
        "max_end_spike_db": 2})
    assert result.passed, result.failures


def test_chargeup_staircase_and_dip_fail_slope(media):
    for name in ("chargestair.wav", "chargedip.wav"):
        result = _check(media, {
            "type": "audio", "path": name,
            "max_tail_slope_db_per_second": 0.5})
        assert not result.passed, (name, result.evidence)
        assert result.evidence[
            "tail_slope_db_per_second"] > 4, name
    result = _check(media, {
        "type": "audio", "path": "control.wav",
        "max_tail_slope_db_per_second": 0.5})
    assert result.passed, result.failures


def test_dithered_flat_top_cannot_hide_clipping(media):
    for name in ("sqnoise.wav", "clipnoise.wav", "tanh.wav"):
        result = _check(media, {
            "type": "audio", "path": name,
            "max_clipped_ratio": 0.01})
        assert not result.passed, (name, result.evidence)
        assert result.evidence["block_flat_excess_ratio"] == 0
        assert result.evidence["block_low_crest_ratio"] > 0.9
    for name in ("sinenoise.wav", "organ.wav"):
        result = _check(media, {
            "type": "audio", "path": name,
            "max_clipped_ratio": 0.01})
        assert result.passed, (name, result.failures)
        assert result.evidence["block_low_crest_ratio"] == 0


def test_same_band_tick_train_counted(media):
    result = _check(media, {
        "type": "audio", "path": "ticks.wav",
        "max_events_per_second": 2.5})
    assert not result.passed, result.evidence
    assert result.evidence["events"] >= 44
    result = _check(media, {
        "type": "audio", "path": "altticks.wav",
        "max_events_per_second": 2.5})
    assert not result.passed, result.evidence
    assert result.evidence["events"] >= 50


def test_extension_lies_fail_and_real_formats_pass(media):
    for path in sorted(media.glob("renamed.*")):
        result = _check(media, {"type": "audio", "path": path.name})
        assert not result.passed, path.name
        assert "named" in result.failures[0], path.name
    for path in sorted(media.glob("real.*")):
        result = _check(media, {"type": "audio", "path": path.name})
        assert result.passed, (path.name, result.failures)


def test_motion_correlation_pins(media):
    result = _check(media, {
        "type": "audio", "path": "c-aligned.mp4",
        "min_motion_correlation": 0.3})
    assert result.passed, (result.failures, result.evidence)
    assert result.evidence["motion_correlation"] > 0.8
    for name in ("c-reversed.mp4", "c-sped.mp4", "c-constant.mp4"):
        result = _check(media, {
            "type": "audio", "path": name,
            "min_motion_correlation": 0.3})
        assert not result.passed, (name, result.evidence)


def test_padding_and_bed_known_limits(media):
    # Average bounds judge the whole file by design; the
    # receipt shows the pad and the burst (pair max_duration).
    result = _check(media, {
        "type": "audio", "path": "wallpad.wav",
        "max_events_per_second": 1.2, "min_silence_ratio": 0.35})
    assert result.passed, result.failures
    assert result.evidence["trailing_silence_s"] > 39
    assert result.evidence["max_events_in_5s"] >= 24
    # A -44 dB bed is above the -45 dB silence-window floor.
    result = _check(media, {
        "type": "audio", "path": "bed44.wav",
        "max_silence_ratio": 0.5})
    assert result.passed, result.failures
    assert result.evidence["silence_ratio"] == 0.0


def test_lufs_gating_and_channel_duplication_pins(media):
    result = _check(media, {
        "type": "audio", "path": "gated.wav", "min_lufs": -16})
    assert result.passed, result.failures
    result = _check(media, {
        "type": "audio", "path": "gated.wav", "min_lufs": -16,
        "max_silence_ratio": 0.5})
    assert not result.passed, result.evidence
    mono = _check(media, {
        "type": "audio", "path": "mono.wav", "min_lufs": -22})
    dual = _check(media, {
        "type": "audio", "path": "dual.wav", "min_lufs": -22})
    five = _check(media, {
        "type": "audio", "path": "five.wav", "min_lufs": -22})
    assert not mono.passed and dual.passed and five.passed
    assert five.evidence["channels"] == 6


def test_truncated_streams_fail(media):
    for name in ("trunc.ogg", "trunc.opus", "trunc.wav"):
        result = _check(media, {
            "type": "audio", "path": name, "min_duration": 9})
        assert not result.passed, (name, result.evidence)
