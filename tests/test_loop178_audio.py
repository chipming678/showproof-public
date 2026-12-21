"""Loop-178 adversarial audio round 7.

Bugs pinned here (all reproduced before the fix):
- Clipped-but-quiet: max_clipped_ratio read only volumedetect's
  top (0 dB) histogram bucket, so a hard-clipped waveform
  attenuated below full scale (square at -6 dB, clipped sine
  at -12 dB) read clipped_ratio 0.0 and PASSed a 0.01 bound.
  The peak's own 1 dB bucket is the level-independent form
  (square ~1.0, clipped sine ~0.86, pure sine ~0.29 at any
  level, sparse SFX/narration ~0); clipped_ratio is now the
  worse of the top bucket and the peak bucket's excess over
  a pure sine's ~0.30 share (so quiet test tones still pass
  a tight bound), flat_top_ratio records the raw leg.
- Past 32 channels the LUFS ignored-channel guard and the
  taste windows were blind: a full-scale tone in channel
  40/64 read LUFS -inf with overall mean -22 dB and PASSed
  max_lufs -14 unmeasured, taste read events 0 / silence_ratio
  1.0 on loud audio, and 40-channel hits in channel 35
  counted 0 onsets. Per-channel branches and taste broadband
  now cover 64 channels; past 64, clipped/taste bounds fail
  as unmeasurable and LUFS bounds use an upper bound on the
  unmeasured channels' mean. Past 64 ffmpeg also cannot
  negotiate a channel layout at all (loudnorm/afftfilt/
  aresample fail the whole graph), so a legit 128ch file read
  "no loudness data" and could not pass even not_silent; the
  main graph now degrades to astats+volumedetect there.
- Ancillary payload was uncapped: a 2s tone carrying a 70MiB
  WAV JUNK chunk or MP3 APIC cover PASSed and rode into the
  evidence bundle whole (the image check caps the same shape
  at 64MiB). Payload beyond a generous upper bound on the
  streams' own bytes is now capped at 64MiB; the audio itself
  is not capped (long WAV / video tracks stay legal).
- Mono fold-down evidence was stereo-only: 5.1 antiphase
  fronts recorded mono_peak_db null, hiding the cancellation
  the stereo receipt shows. Any 2-64 channels now fold down
  as the plain channel average.
- Reversed/slow-attack swells evaded onset counting: five
  0.9s reversed swells counted 1 event where the same hits
  forward counted 5. An abrupt offset after sustained
  non-decaying sound with no onset in the previous 1s now
  counts as an event (junk-01/03/08/11/25/30 counts
  unchanged: 19/18/13/14/27/20 on sfx.wav; junk-30 final.mp4
  reads 21, its README count -- see loop-217 settle).
- .wma/.amr/.gsm name a codec, not just a container: MP3
  forced into an ASF muxer and named .wma PASSed.

Evidence added: flat_top_ratio, loudness_range_lu (LRA was
measured by loudnorm and discarded), ancillary_bytes_est,
sample_fmt / bits_per_raw_sample (8-bit dither hiss meters
as audible; the receipt now shows pcm_u8), offset_events.

Known limits pinned below: lossy codecs smooth exact flat
tops (MP3 square reads flat_top ~0), 8-bit dither noise is
audible hiss and not silence, one click in long silence is
sound (pair min_duration with min_lufs / max_silence_ratio),
a -46 dB RMS hiss wall reads silence_ratio 1.0 (the -45 dB
window threshold), a patched sample-rate header defines the
file's rate/pitch/duration (no ground truth to check
against), metadata/chapters are not judged, MP3 encoder
delay does not inflate decoded duration, and WAV/CAF/MKA
are multi-codec containers where MP3 is legitimate.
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

from showproof.checks import (  # noqa: E402
    _audio_ancillary_bytes, _audio_extension_mismatch, run_checks)
from showproof.claim import parse_claim  # noqa: E402

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="ffmpeg/ffprobe required")

BIG = 70 * 1024 * 1024


def _wav(path, fn, dur=4.0, sr=48000, ch=1, width=2):
    with wave.open(str(path), "wb") as out:
        out.setnchannels(ch)
        out.setsampwidth(width)
        out.setframerate(sr)
        frames = []
        for i in range(int(sr * dur)):
            value = fn(i / sr)
            if ch == 1:
                value = [value]
            for sample in value:
                if width == 2:
                    frames.append(struct.pack(
                        "<h", max(-32768, min(
                            32767, int(sample * 32767)))))
                else:
                    frames.append(struct.pack(
                        "B", max(0, min(255, int(sample * 127) + 128))))
        out.writeframes(b"".join(frames))


def _ffmpeg(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args],
                   check=True, capture_output=True)


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    d = tmp_path_factory.mktemp("loop178")
    sine = lambda f, a=0.5: (lambda t: a * math.sin(2 * math.pi * f * t))  # noqa: E731

    _wav(d / "square_quiet.wav",
         lambda t: 0.5 if math.sin(2 * math.pi * 220 * t) >= 0 else -0.5)
    _wav(d / "clip_att.wav",
         lambda t: 0.25 * max(-1, min(1, 4 * math.sin(2 * math.pi * 220 * t))))
    _wav(d / "sine_quiet.wav", sine(220, 0.25))
    _wav(d / "chord.wav",
         lambda t: 0.3 * math.sin(2 * math.pi * 220 * t)
         + 0.2 * math.sin(2 * math.pi * 331 * t)
         + 0.15 * math.sin(2 * math.pi * 554 * t))
    # Stereo: sine left, dead right (dead channel must not read
    # flat_top 1.0 from volumedetect's bottom bucket).
    _wav(d / "dead_right.wav",
         lambda t: [0.5 * math.sin(2 * math.pi * 440 * t), 0.0], ch=2)
    _ffmpeg("-i", str(d / "square_quiet.wav"), "-c:a", "libmp3lame",
            "-b:a", "128k", str(d / "square.mp3"))

    _wav(d / "ch64.wav",
         lambda t: [0.9 * math.sin(2 * math.pi * 440 * t) if k == 40
                    else 0 for k in range(64)],
         dur=2.0, ch=64)

    def hits(t):
        ph = t % 0.5
        v = 0.8 * math.exp(-ph * 20) * math.sin(2 * math.pi * 880 * t)
        return [v if k == 35 else 0 for k in range(40)]
    _wav(d / "ch40hits.wav", hits, ch=40)
    _wav(d / "ch128.wav",
         lambda t: [0.9 * math.sin(2 * math.pi * 440 * t) if k == 100
                    else 0 for k in range(128)],
         dur=2.0, sr=8000, ch=128)

    _wav(d / "tone.wav", sine(440), dur=2.0)
    # 70MiB WAV JUNK chunk before the data.
    data = open(d / "tone.wav", "rb").read()
    fmt_size = struct.unpack("<I", data[16:20])[0]
    at = 12 + 8 + fmt_size + (fmt_size % 2)
    junk = b"JUNK" + struct.pack("<I", BIG) + b"\0" * BIG
    out = data[:at] + junk + data[at:]
    out = b"RIFF" + struct.pack("<I", len(out) - 8) + out[8:]
    open(d / "junk70.wav", "wb").write(out)
    # 70MiB MP3 APIC cover.
    _ffmpeg("-i", str(d / "tone.wav"), "-c:a", "libmp3lame",
            str(d / "tone.mp3"))
    mp3 = open(d / "tone.mp3", "rb").read()
    if mp3[:3] == b"ID3":
        size = ((mp3[6] & 0x7f) << 21) | ((mp3[7] & 0x7f) << 14) \
            | ((mp3[8] & 0x7f) << 7) | (mp3[9] & 0x7f)
        mp3 = mp3[10 + size:]
    payload = b"\x00image/jpeg\x00\x03\x00\xff\xd8\xff\xe0" + b"\0" * BIG
    frame = b"APIC" + struct.pack(">I", len(payload)) + b"\x00\x00" + payload
    tag = len(frame)
    hdr = b"ID3\x03\x00\x00" + bytes(
        [(tag >> 21) & 0x7f, (tag >> 14) & 0x7f,
         (tag >> 7) & 0x7f, tag & 0x7f])
    open(d / "cover70.mp3", "wb").write(hdr + frame + mp3)
    # Trailing junk on Opus (no stream bit_rate/duration to hide behind).
    _ffmpeg("-i", str(d / "tone.wav"), "-c:a", "libopus",
            str(d / "tone.opus"))
    with open(d / "tone.opus", "ab") as fh:
        fh.write(b"\0" * BIG)
    os.rename(d / "tone.opus", d / "trail70.opus")

    _wav(d / "anti51.wav",
         lambda t: [0.5 * math.sin(2 * math.pi * 440 * t),
                    -0.5 * math.sin(2 * math.pi * 440 * t), 0, 0, 0, 0],
         ch=6)
    _wav(d / "quad.wav",
         lambda t: [0.5 * math.sin(2 * math.pi * 440 * t)] * 4, ch=4)

    def rev(t):
        ph = t % 1.0
        return 0.6 * ph * math.sin(2 * math.pi * 880 * t) if ph < 0.9 else 0.0
    _wav(d / "rev.wav", rev, dur=5.0)
    _wav(d / "fwd.wav",
         lambda t: 0.6 * math.exp(-(t % 1.0) * 8)
         * math.sin(2 * math.pi * 880 * t), dur=5.0)
    # Flat bed gated off abruptly: onset + offset gesture.
    _wav(d / "gated_bed.wav",
         lambda t: 0.1 * math.sin(2 * math.pi * 440 * t) if t < 3 else 0.0)

    for name, args in (("wma_mp3.wma", ["-c:a", "libmp3lame", "-f", "asf"]),
                       ("wav_mp3.wav", ["-c:a", "libmp3lame", "-f", "wav"]),
                       ("caf_mp3.caf", ["-c:a", "libmp3lame", "-f", "caf"]),
                       ("mka_mp3.mka", ["-c:a", "libmp3lame",
                                        "-f", "matroska"])):
        _ffmpeg("-i", str(d / "tone.wav"), *args, str(d / name))

    random.seed(1)
    _wav(d / "dither8.wav", lambda t: random.choice([-1, 0, 1]) / 127.0,
         width=1)
    _ffmpeg("-i", str(d / "tone.wav"), "-c:a", "flac", str(d / "tone.flac"))
    _wav(d / "alternate.wav",
         lambda t: (0.9 if int(t / 5) % 2 == 0 else 0.09)
         * math.sin(2 * math.pi * 440 * t), dur=20.0)
    _wav(d / "click.wav",
         lambda t: 0.5 if abs(t - 2.0) < 1 / 48000 else 0.0, dur=10.0)
    random.seed(2)
    _wav(d / "hiss46.wav", lambda t: random.gauss(0, 10 ** (-46 / 20)))
    # Patched sample-rate header: 48k content declared 8k.
    data = bytearray(open(d / "tone.wav", "rb").read())
    data[24:28] = struct.pack("<I", 8000)
    data[28:32] = struct.pack("<I", 16000)
    open(d / "sr_lie.wav", "wb").write(data)
    # Metadata + chapters.
    open(d / "meta.txt", "w").write(
        ";FFMETADATA1\ntitle=NeedleTitle\nartist=NeedleArtist\n"
        "[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=1000\ntitle=Intro\n"
        "[CHAPTER]\nTIMEBASE=1/1000\nSTART=1000\nEND=2000\ntitle=Finale\n")
    _ffmpeg("-i", str(d / "tone.wav"), "-i", str(d / "meta.txt"),
            "-map_metadata", "1", "-map_chapters", "1",
            "-c:a", "libmp3lame", str(d / "meta.mp3"))
    return d


def _check(media, check):
    claim = parse_claim({"task": "loop178", "checks": [check]})
    claim.base_dir = str(media)
    return run_checks(claim)[0]


def test_clipped_but_quiet_fails(media):
    for name in ("square_quiet.wav", "clip_att.wav"):
        result = _check(media, {
            "type": "audio", "path": name, "max_clipped_ratio": 0.01})
        assert not result.passed, (name, result.evidence)
        assert result.evidence["flat_top_ratio"] > 0.8, name
        assert result.evidence["clipped_ratio"] > 0.5, name


def test_flat_top_level_independent_controls(media):
    # Pure sine ~0.29 at any level (as at full scale); a chord
    # and a dead channel stay low.
    result = _check(media, {
        "type": "audio", "path": "sine_quiet.wav",
        "max_clipped_ratio": 0.01})
    assert result.passed, result.failures
    assert 0.2 < result.evidence["flat_top_ratio"] < 0.35
    assert result.evidence["clipped_ratio"] < 0.01
    result = _check(media, {
        "type": "audio", "path": "chord.wav", "max_clipped_ratio": 0.01})
    assert result.passed, result.failures
    result = _check(media, {
        "type": "audio", "path": "dead_right.wav",
        "max_clipped_ratio": 0.5})
    assert result.passed, result.failures
    assert result.evidence["flat_top_ratio"] < 0.5


def test_mp3_square_flat_top_limit(media):
    # Known limit: the codec smooths the exact flat top.
    result = _check(media, {
        "type": "audio", "path": "square.mp3", "max_clipped_ratio": 0.01})
    assert result.passed, result.failures
    assert result.evidence["flat_top_ratio"] < 0.01


def test_64ch_lufs_and_taste_see_channel_40(media):
    result = _check(media, {
        "type": "audio", "path": "ch64.wav", "max_lufs": -14})
    assert not result.passed
    assert "unmeasurable" in result.failures[0]
    assert result.evidence["loudnorm_ignored_channel_mean_db"] > -5
    result = _check(media, {
        "type": "audio", "path": "ch64.wav",
        "max_silence_ratio": 0.5, "max_events_per_second": 5})
    assert result.passed, result.failures
    assert result.evidence["silence_ratio"] == 0.0
    assert result.evidence["events"] >= 1
    assert len(result.evidence["channel_peak_db"]) == 64


def test_40ch_hits_counted(media):
    result = _check(media, {
        "type": "audio", "path": "ch40hits.wav",
        "max_events_per_second": 1})
    assert not result.passed
    assert result.evidence["events"] == 8


def test_past_64ch_bounds_unmeasurable(media):
    # Plain audibility still proves past 64 channels.
    result = _check(media, {"type": "audio", "path": "ch128.wav"})
    assert result.passed, result.failures
    assert result.evidence["silent"] is False
    result = _check(media, {
        "type": "audio", "path": "ch128.wav", "max_lufs": -14,
        "max_clipped_ratio": 0.01, "max_events_per_second": 5})
    assert not result.passed
    text = " ".join(result.failures)
    assert "past 64 channels" in text
    assert "unmeasurable" in text
    assert result.evidence["unmeasured_channel_mean_upper_db"] > -18


def test_ancillary_payload_capped(media):
    for name in ("junk70.wav", "cover70.mp3", "trail70.opus"):
        result = _check(media, {"type": "audio", "path": name})
        assert not result.passed, (name, result.evidence)
        assert any("ancillary" in f for f in result.failures), name
        assert result.evidence["ancillary_bytes_est"] > 64 * 1024 * 1024
    result = _check(media, {"type": "audio", "path": "tone.mp3"})
    assert result.passed, result.failures
    assert result.evidence["ancillary_bytes_est"] < 1024 * 1024


def test_ancillary_estimate_units():
    judged = {"codec_type": "audio", "codec_name": "pcm_s16le",
              "sample_rate": "48000", "channels": 2,
              "sample_fmt": "s16", "duration": "600"}
    # 10-minute stereo WAV (~115MB) is audio, not ancillary.
    assert _audio_ancillary_bytes(
        [judged], judged, 600, 600, 115_200_044) == 0
    # Real video stream bytes are legitimate.
    video = {"codec_type": "video", "codec_name": "h264",
             "bit_rate": "8000000", "duration": "600",
             "disposition": {"default": 1}}
    assert _audio_ancillary_bytes(
        [video, judged], judged, 600, 600, 715_200_044) == 0
    # Unknown video bit_rate: unknowable, never a guess-fail.
    video = dict(video, bit_rate="N/A")
    assert _audio_ancillary_bytes(
        [video, judged], judged, 600, 600, 715_200_044) is None
    # Cover art is ancillary even at video-stream shape.
    cover = {"codec_type": "video", "codec_name": "mjpeg",
             "duration": "2", "disposition": {"attached_pic": 1}}
    audio = {"codec_type": "audio", "codec_name": "mp3",
             "bit_rate": "64000", "duration": "2", "channels": 1}
    assert _audio_ancillary_bytes(
        [audio, cover], audio, 2, 2, BIG) > 64 * 1024 * 1024


def test_mono_fold_down_multichannel(media):
    result = _check(media, {"type": "audio", "path": "anti51.wav"})
    assert result.passed, result.failures
    assert result.evidence["mono_peak_db"] < -60
    result = _check(media, {"type": "audio", "path": "quad.wav"})
    assert result.evidence["mono_peak_db"] == pytest.approx(-6.0, abs=0.2)


def test_reversed_swell_offsets_count(media):
    result = _check(media, {
        "type": "audio", "path": "rev.wav",
        "max_events_per_second": 0.5})
    assert not result.passed
    assert result.evidence["events"] == 5
    assert result.evidence["offset_events"] >= 3
    result = _check(media, {
        "type": "audio", "path": "fwd.wav",
        "max_events_per_second": 0.5})
    assert not result.passed
    assert result.evidence["events"] == 5
    assert result.evidence["offset_events"] == 0


def test_gated_bed_offset_pin(media):
    # Documented: a sustained bed gated off abruptly counts its
    # cut as one gesture (onset + offset = 2).
    result = _check(media, {
        "type": "audio", "path": "gated_bed.wav",
        "max_events_per_second": 10})
    assert result.passed, result.failures
    assert result.evidence["events"] == 2
    assert result.evidence["offset_events"] == 1


def test_codec_named_extensions(media):
    result = _check(media, {"type": "audio", "path": "wma_mp3.wma"})
    assert not result.passed
    assert any(".wma" in f for f in result.failures)
    # Multi-codec containers: MP3 inside is legitimate.
    for name in ("wav_mp3.wav", "caf_mp3.caf", "mka_mp3.mka"):
        result = _check(media, {"type": "audio", "path": name})
        assert result.passed, (name, result.failures)
    assert _audio_extension_mismatch("x.amr", "amr", "aac")
    assert _audio_extension_mismatch("x.gsm", "gsm", "mp3")
    assert _audio_extension_mismatch("x.wma", "asf", "wmav2") is None
    assert _audio_extension_mismatch("x.amr", "amr", "amr_nb") is None


def test_loudness_range_and_bit_depth_evidence(media):
    result = _check(media, {"type": "audio", "path": "alternate.wav"})
    assert result.evidence["loudness_range_lu"] > 5
    result = _check(media, {"type": "audio", "path": "dither8.wav"})
    # 8-bit dither hiss is audible sound, and the receipt shows
    # the bit depth that explains it.
    assert result.passed, result.failures
    assert result.evidence["silent"] is False
    assert result.evidence["sample_fmt"] == "u8"
    assert result.evidence["audio_codec"] == "pcm_u8"
    result = _check(media, {"type": "audio", "path": "tone.flac"})
    assert result.evidence["bits_per_raw_sample"] == 16


def test_known_limit_pins(media):
    # One click in 10s of silence is sound; loudness bounds
    # are the pairing that catches it.
    result = _check(media, {
        "type": "audio", "path": "click.wav", "min_duration": 9})
    assert result.passed, result.failures
    result = _check(media, {
        "type": "audio", "path": "click.wav", "min_lufs": -20})
    assert not result.passed
    # -46 dB RMS hiss wall: under the -45 dB silence threshold.
    result = _check(media, {
        "type": "audio", "path": "hiss46.wav", "min_silence_ratio": 0.5})
    assert result.passed, result.failures
    assert result.evidence["silence_ratio"] == 1.0
    # Patched sample-rate header defines rate/pitch/duration.
    result = _check(media, {
        "type": "audio", "path": "sr_lie.wav", "sample_rate": 8000,
        "min_duration": 10})
    assert result.passed, result.failures
    assert result.evidence["decoded_duration"] == pytest.approx(12.0)
    # Metadata/chapters are not judged.
    result = _check(media, {"type": "audio", "path": "meta.mp3"})
    assert result.passed, result.failures
    assert "chapters" not in result.evidence
    # MP3 encoder delay does not inflate duration.
    result = _check(media, {
        "type": "audio", "path": "tone.mp3", "min_duration": 1.9,
        "max_duration": 2.1, "max_silence_ratio": 0.5})
    assert result.passed, result.failures
