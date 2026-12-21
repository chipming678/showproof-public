"""Loop-244 adversarial audio round 9.

Bugs pinned here (all reproduced before the fix):
- Finale behind a louder outro: loop-149's disguise leg only
  fired behind >=2 outro seconds at/below -35 dB. The same
  finale (-9 dB seconds over a -28 dB body) behind a -34..-30
  dB outro bed, or an outro at the body's own level, measured
  end_spike -5.9..0.0 and PASSed max_end_spike_db 2. A relative
  leg now judges a second-half window >=6 dB over the first
  half's baseline when every later audible second is >=10 dB
  below it (all 65 junks keep exact spike values).
- Charge-up behind an audible outro: a 4s swell rising
  -43 -> -9 dB followed by -50..-28 dB outro seconds read
  tail slope -7.9..-3.1 and PASSed max_tail_slope 0.5 (the
  audible-span trim only exposes a swell before silence). A
  disguise-specific leg judges a continuous 4s rise whose
  remaining audible seconds all sit >=10 dB below its peak
  (all 65 junks keep exact slope values; trimming at a quiet
  outro instead false-failed junk-10 at +6.2).
- Decoy peak hides clipping: volumedetect prints only
  histogram buckets at/above the peak bucket, so a square
  wave at -12 dB (clipped_ratio 0.70) with one 50ms -0.9 dB
  click at the head read 0.001 and PASSed max_clipped_ratio
  0.01; a clipped sine likewise (0.52 -> 0.001). With the
  bound set, per-0.25s-block astats peak counts now measure
  pinned-at-peak excess (square block 12000/12000 samples at
  peak, clipped sine ~0.80, pure sine ~0.01).
- DC beside a quiet tone false-failed not_silent: DC in the
  left channel with a -46 dB-peak tone in the right read
  dc_dominance 1.0 (worst channel) and sustained AC -52 dB,
  so it judged DC-only. DC-only now requires every loud
  channel to be DC-dominated (Vorbis pure DC, sustained
  -51.2 dB, still fails; the -50 dB line is unchanged).
- Extension lies: a WAV renamed .sd2/.vox/.paf/.pvf/.xi/.sds/
  .ircam/.nist/.wve/.dvf/.msv/.sln/.ulaw/.alaw/.g722/.awb/
  .rm/.m2a/.ts/.mts/.m2ts/.vob/.flv/.wmv/.asf/.mpg/.mpeg/
  .ogv/.f4v/.3gpp/.m4s passed every gate.

Pinned sound / known limits: mono AAC-encoded DC becomes a
47 Hz frame-rate hum (AC RMS -22 dB) and is genuinely audible;
Opus DC collapses to a priming click (one click is sound,
pair with LUFS/silence bounds); truncated MP3/FLAC fail
duration + truncation; soft alternating-pitch tick trains and
loud short clicks are counted; quiet -30 dB-peak 2ms clicks
read 0 events / silence_ratio 1.0 (the -45 dB window floor --
pair event bounds with LUFS/silence); a -46 dB bed reads as
silence windows; antiphase LUFS equals dual-mono (mono peak
in the receipt); 25 Hz LUFS padding fails min_lufs while
30 Hz bass is in-band and passes.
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
from showproof._videofix.analyze import _band_verdict  # noqa: E402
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


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    d = tmp_path_factory.mktemp("loop244")
    body = lambda t: 0.056 * math.sin(2 * math.pi * 440 * t)
    for outro_db in (-34, -30):
        amp = 10 ** (outro_db / 20) * 1.414
        _wav(d / f"rfin{outro_db}.wav",
             lambda t, amp=amp: body(t) if t < 10 else
             0.5 * math.sin(2 * math.pi * 440 * t) if t < 12 else
             amp * math.sin(2 * math.pi * 440 * t))
    _wav(d / "rfin-normal.wav",
         lambda t: body(t) if t < 14 else
         0.5 * math.sin(2 * math.pi * 440 * t) if t < 16
         else body(t), dur=20.0)
    # Established-level ending control: no finale, outro at body.
    _wav(d / "rfin-control.wav", body, dur=14.0)
    for outro_db in (-50, -34, -28):
        amp = 10 ** (outro_db / 20) * 1.414

        def charge(t, amp=amp):
            if t < 12:
                return 0.01 * math.sin(2 * math.pi * 440 * t)
            if t < 16:
                db = -43 + (t - 12) / 4 * 34
                return (10 ** (db / 20) * 1.414
                        * math.sin(2 * math.pi * 440 * t))
            return amp * math.sin(2 * math.pi * 440 * t)
        _wav(d / f"slope{outro_db}.wav", charge, dur=20.0)
    # Crescendo control: rise, then ordinary seconds only
    # ~5 dB below the peak (event-tied approach, no outro drop).
    def approach(t):
        if t < 12:
            return 0.01 * math.sin(2 * math.pi * 440 * t)
        if t < 16:
            db = -35 + (t - 12) / 4 * 15
            return (10 ** (db / 20) * 1.414
                    * math.sin(2 * math.pi * 440 * t))
        return 10 ** (-25 / 20) * 1.414 * math.sin(
            2 * math.pi * 440 * t)
    _wav(d / "approach.wav", approach, dur=20.0)
    # Clipped decoys + sine control.
    _wav(d / "squareclick.wav",
         lambda t: 0.9 * math.sin(2 * math.pi * 1000 * t)
         if t < 0.05 else
         0.25 * (1 if math.sin(2 * math.pi * 220 * t) >= 0
                 else -1), dur=6.0)
    _wav(d / "clipsineclick.wav",
         lambda t: 0.9 * math.sin(2 * math.pi * 1000 * t)
         if t < 0.05 else max(
             -0.25, min(0.25,
                        0.8 * math.sin(2 * math.pi * 220 * t))),
         dur=6.0)
    _wav(d / "sineclick.wav",
         lambda t: 0.9 * math.sin(2 * math.pi * 1000 * t)
         if t < 0.05 else 0.25 * math.sin(2 * math.pi * 220 * t),
         dur=6.0)
    # DC beside a quiet tone; pure DC controls per codec.
    _wav(d / "dcstereo.wav",
         lambda t: [0.5, 0.005 * math.sin(2 * math.pi * 440 * t)],
         dur=6.0, ch=2)
    _wav(d / "dcmono.wav", lambda t: 0.5, dur=6.0)
    _wav(d / "dcst.wav", lambda t: [0.5, 0.5], dur=6.0, ch=2)
    _ffmpeg("-i", str(d / "dcmono.wav"), "-c:a", "libvorbis",
            str(d / "dcmono.ogg"))
    _ffmpeg("-i", str(d / "dcst.wav"), "-c:a", "aac",
            str(d / "dcst.m4a"))
    _ffmpeg("-i", str(d / "dcmono.wav"), "-c:a", "aac",
            str(d / "dcmono.m4a"))
    _ffmpeg("-i", str(d / "dcmono.wav"), "-c:a", "libopus",
            str(d / "dcmono.opus"))
    # Extension lies + real-format controls.
    _wav(d / "tone.wav",
         lambda t: 0.5 * math.sin(2 * math.pi * 440 * t), dur=2.0)
    for ext in ("sd2", "vox", "paf", "pvf", "xi", "sds", "ircam",
                "nist", "sph", "wve", "dvf", "msv", "sln", "ulaw",
                "alaw", "g722", "awb", "rm", "m2a", "ts", "mts",
                "m2ts", "vob", "flv", "wmv", "asf", "mpg", "mpeg",
                "ogv", "f4v", "3gpp", "m4s"):
        shutil.copy(d / "tone.wav", d / f"renamed.{ext}")
    for name, args in (
            ("real.ircam", ["-c:a", "pcm_s16le", "-f", "ircam"]),
            ("real.rm", ["-c:a", "ac3", "-f", "rm"]),
            ("real.ts", ["-c:a", "aac", "-f", "mpegts"]),
            ("real.flv", ["-c:a", "aac", "-f", "flv"]),
            ("real.wmv", ["-c:a", "wmav2", "-f", "asf"]),
            ("real.mpg", ["-c:a", "mp2", "-f", "mpeg"]),
            ("real.vob", ["-c:a", "ac3", "-f", "vob"]),
            ("real.ogv", ["-c:a", "libvorbis", "-f", "ogv"]),
            ("real.mts", ["-c:a", "aac", "-f", "mpegts"]),
            ("real.f4v", ["-c:a", "aac", "-f", "mp4"]),
            ("real.3gpp", ["-c:a", "aac", "-f", "3gp"]),
            ("real.m4s", ["-c:a", "aac", "-f", "mp4"])):
        _ffmpeg("-i", str(d / "tone.wav"), *args, str(d / name))
    # Truncated streams.
    _wav(d / "long.wav",
         lambda t: 0.5 * math.sin(2 * math.pi * 440 * t), dur=10.0)
    for name, codec in (("long.mp3", "libmp3lame"),
                        ("long.flac", "flac")):
        _ffmpeg("-i", str(d / "long.wav"), "-c:a", codec,
                str(d / name))
        data = (d / name).read_bytes()
        (d / ("trunc" + name[4:])).write_bytes(data[:len(data) // 3])
    # Onset flooding / quiet clicks / beds.
    random.seed(3)
    bed = [random.gauss(0, 0.02) for _ in range(48000 * 12)]

    def ticks(t):
        value = bed[min(len(bed) - 1, int(t * 48000))]
        phase = t % 0.15
        if phase < 0.04:
            freq = 800 if int(t / 0.15) % 2 == 0 else 2400
            value += (0.06 * math.sin(2 * math.pi * freq * t)
                      * math.exp(-phase * 60))
        return value
    _wav(d / "ticks.wav", ticks, dur=12.0)
    _wav(d / "quietclicks.wav",
         lambda t: 0.03 * math.sin(2 * math.pi * 2000 * t)
         if t % 0.15 < 0.002 else 0.0, dur=12.0)
    _wav(d / "loudclicks.wav",
         lambda t: 0.3 * math.sin(2 * math.pi * 2000 * t)
         if t % 0.15 < 0.002 else 0.0, dur=12.0)
    amp = 10 ** (-46 / 20) * 1.414
    _wav(d / "bed46.wav",
         lambda t: amp * math.sin(2 * math.pi * 220 * t)
         + (0.3 * math.sin(2 * math.pi * 880 * t)
            if t % 2 < 0.2 else 0.0), dur=12.0)
    # Stereo width / dead channel / sub-bass pad.
    _wav(d / "antiphase.wav",
         lambda t: [0.5 * math.sin(2 * math.pi * 440 * t),
                    -0.5 * math.sin(2 * math.pi * 440 * t)],
         dur=6.0, ch=2)
    _wav(d / "dualmono.wav",
         lambda t: [0.5 * math.sin(2 * math.pi * 440 * t)] * 2,
         dur=6.0, ch=2)
    _wav(d / "deadch.wav",
         lambda t: [0.5 * math.sin(2 * math.pi * 440 * t), 0.0],
         dur=6.0, ch=2)
    for freq in (25, 30):
        _wav(d / f"pad{freq}.wav",
             lambda t, freq=freq:
             0.02 * math.sin(2 * math.pi * 440 * t)
             + 0.7 * math.sin(2 * math.pi * freq * t), dur=6.0)
    return d


def _check(media, check):
    claim = parse_claim({"task": "loop244", "checks": [check]})
    claim.base_dir = str(media)
    return run_checks(claim)[0]


def test_finale_behind_louder_outro_fails(media):
    for name in ("rfin-34.wav", "rfin-30.wav", "rfin-normal.wav"):
        result = _check(media, {
            "type": "audio", "path": name, "max_end_spike_db": 2})
        assert not result.passed, (name, result.evidence)
        assert result.evidence["end_spike_db"] > 15, name
    result = _check(media, {
        "type": "audio", "path": "rfin-control.wav",
        "max_end_spike_db": 2})
    assert result.passed, result.failures


def test_ending_spike_relative_leg_unit():
    spike, _, _ = checks_mod._ending_spike_db(
        [-28.1] * 10 + [-9, -9, -34, -34])
    assert spike > 15
    # Ordinary event second (+2.85 shape) stays unjudged.
    spike, _, _ = checks_mod._ending_spike_db(
        [-28.1] * 10 + [-25.3, -25.3, -40, -40])
    assert spike < 6


def test_chargeup_behind_audible_outro_fails_slope(media):
    for name in ("slope-50.wav", "slope-34.wav", "slope-28.wav"):
        result = _check(media, {
            "type": "audio", "path": name,
            "max_tail_slope_db_per_second": 0.5})
        assert not result.passed, (name, result.evidence)
        assert result.evidence[
            "tail_slope_db_per_second"] > 5, name
    result = _check(media, {
        "type": "audio", "path": "approach.wav",
        "max_tail_slope_db_per_second": 0.5})
    assert result.passed, (result.failures, result.evidence)


def test_decoy_peak_cannot_hide_clipping(media):
    for name in ("squareclick.wav", "clipsineclick.wav"):
        result = _check(media, {
            "type": "audio", "path": name,
            "max_clipped_ratio": 0.01})
        assert not result.passed, (name, result.evidence)
        assert result.evidence["clipped_ratio"] > 0.4, name
        assert result.evidence["block_flat_excess_ratio"] > 0.4
    result = _check(media, {
        "type": "audio", "path": "sineclick.wav",
        "max_clipped_ratio": 0.01})
    assert result.passed, (result.failures, result.evidence)
    assert result.evidence["block_flat_excess_ratio"] == 0


def test_dc_beside_quiet_tone_is_not_silent(media):
    result = _check(media, {"type": "audio", "path": "dcstereo.wav"})
    assert result.passed, (result.failures, result.evidence)
    assert result.evidence["silent"] is False
    assert result.evidence["dc_dominance"] == 1.0
    assert result.evidence["dc_dominance_min"] < 0.1
    # Pure DC still fails in every codec probed.
    for name in ("dcmono.ogg", "dcst.m4a"):
        result = _check(media, {"type": "audio", "path": name})
        assert not result.passed, (name, result.evidence)
        assert result.evidence["silent"] is True, name
    # Video-score verdict mirrors the all-channel rule.
    assert _band_verdict(-9.0, -42.4, 6.0, sustained_db=-52.2,
                         dc_dominance=0.0) is False
    assert _band_verdict(-9.0, -39.5, 6.0, sustained_db=-51.2,
                         dc_dominance=1.0) is True


def test_dc_codec_artifacts_pinned(media):
    # Mono AAC DC -> 47Hz hum, genuinely audible sustained AC.
    # (Sustained = middle after 1s edge trim; ffmpeg 9 reads
    # -31.6 dB there, still far over the -50 DC-only line.
    # The old 0.3s trim read -29.4 by including priming
    # ringing, which also false-lifted stereo AAC pure DC
    # to -48.9 -- see checks.py sustained branch.)
    result = _check(media, {"type": "audio", "path": "dcmono.m4a"})
    assert result.passed, (result.failures, result.evidence)
    assert result.evidence["sustained_ac_mean_db"] > -35
    # Opus DC -> priming click only; loudness bounds judge it.
    result = _check(media, {
        "type": "audio", "path": "dcmono.opus", "min_lufs": -16})
    assert not result.passed, result.evidence


def test_extension_lies_fail_and_real_formats_pass(media):
    for path in sorted(media.glob("renamed.*")):
        result = _check(media, {"type": "audio", "path": path.name})
        assert not result.passed, path.name
        assert "named" in result.failures[0], path.name
    for path in sorted(media.glob("real.*")):
        result = _check(media, {"type": "audio", "path": path.name})
        assert result.passed, (path.name, result.failures)


def test_truncated_streams_fail(media):
    for name in ("trunc.mp3", "trunc.flac"):
        result = _check(media, {
            "type": "audio", "path": name, "min_duration": 9})
        assert not result.passed, (name, result.evidence)
        assert any("truncated" in failure
                   for failure in result.failures), name


def test_onset_flooding_counted_quiet_clicks_known_limit(media):
    for name in ("ticks.wav", "loudclicks.wav"):
        result = _check(media, {
            "type": "audio", "path": name,
            "max_events_per_second": 1.2})
        assert not result.passed, (name, result.evidence)
        assert result.evidence["events"] > 30, name
    # Known limit: -30 dB-peak 2ms clicks sit under the -45 dB
    # window floor; silence/LUFS bounds are the pairing.
    result = _check(media, {
        "type": "audio", "path": "quietclicks.wav",
        "max_silence_ratio": 0.5})
    assert not result.passed, result.evidence
    assert result.evidence["events"] == 0
    assert result.evidence["silence_ratio"] == 1.0


def test_silence_and_stereo_pins(media):
    result = _check(media, {
        "type": "audio", "path": "bed46.wav",
        "min_silence_ratio": 0.35})
    assert result.passed, (result.failures, result.evidence)
    assert result.evidence["silence_ratio"] > 0.8
    anti = _check(media, {"type": "audio", "path": "antiphase.wav"})
    dual = _check(media, {"type": "audio", "path": "dualmono.wav"})
    assert anti.evidence["integrated_lufs"] == \
        dual.evidence["integrated_lufs"]
    assert anti.evidence["mono_peak_db"] < -60
    assert dual.evidence["channel_difference_peak_db"] < -60
    dead = _check(media, {"type": "audio", "path": "deadch.wav"})
    assert dead.evidence["channel_peak_db"][1] <= -90


def test_subbass_lufs_padding_boundary(media):
    result = _check(media, {
        "type": "audio", "path": "pad25.wav", "min_lufs": -16})
    assert not result.passed, result.evidence
    result = _check(media, {
        "type": "audio", "path": "pad30.wav", "min_lufs": -16})
    assert result.passed, (result.failures, result.evidence)
