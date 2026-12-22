"""The audio check runner and audio-taste judging.

Extracted mechanically from checks.py: _check_audio, ffmpeg
astats parsing, format/extension agreement, ancillary-byte
accounting, and the taste gates (_audio_taste_failures: loudness
windows, band energy, motion arc, ending spike) shared with the
video-score runner.

checks.py re-exports every name defined here, so existing imports
(`from .checks import _check_audio`,
`checks._audio_taste_failures`, ...) keep working and keep naming
the same objects. This module imports only the standard library
plus .checks_core (_resolve, _file_key, _sha256, _ffprobe,
_codec_allowed), .checks_text (_CACHE_LOCK) and .toolpath
(safe_env, safe_which) at top level, so there is no import cycle.
New code should import from here directly. Monkeypatch where a
name is looked up: _audio_taste_failures resolves
_audio_windows_db / _motion_arc / _TASTE_MAX_WINDOWS in this
module, so patches aimed at that caller belong here, not on
checks.
"""

from __future__ import annotations

import bisect
import json
import math
import os
import re
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from array import array
from operator import mul, sub

from .checks_core import (
    _codec_allowed,
    _ffprobe,
    _file_key,
    _resolve,
    _sha256,
)
from .checks_text import _CACHE_LOCK
from .toolpath import (
    safe_env,
    safe_which,
)


# --------------------------------------------------------------- audio ---

def _parse_db(value):
    """ffmpeg dB/LUFS string -> float, -inf stays -inf, junk -> None.

    NaN is junk here: every comparison against it is False, so a
    NaN loudness used to sail through min/max bounds as a PASS."""
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(parsed) else parsed


def _probe_number(value) -> float:
    """ffprobe numeric field -> finite float >= 0, else 0.0.

    ffprobe prints "N/A" for unknown durations/rates on some
    containers; float("N/A") used to crash the check outright."""
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return 0.0
    return parsed if math.isfinite(parsed) and parsed > 0 else 0.0


def _parse_astats(err):
    """ffmpeg astats stderr -> defect measurements, or None.

    astats sees the decoded samples before volumedetect/loudnorm
    saturate them: volumedetect caps its histogram at 0 dB (a +6 dB
    float master reads max_volume 0.0, an all-NaN file reads a loud
    0.0 dB), and loudnorm's true peak clips the same way. astats
    reports the real sample peak, per-channel DC offset, and exact
    NaN/Inf sample counts. AC peak removes each channel's DC offset
    from its min/max level, so a pure DC signal (inaudible, but
    peak -6 dB and LUFS -32 from the onset step) measures as the
    silence it is, while LFE-only or sub-second sound -- LUFS -inf
    because loudnorm excludes LFE / gates short audio -- still
    counts as audible."""
    blocks, current = [], None
    for line in err.splitlines():
        if "Parsed_astats" not in line or "] " not in line:
            continue
        text = line.split("] ", 1)[1].strip()
        if re.fullmatch(r"Channel: \d+", text) or text == "Overall":
            current = {"overall": text == "Overall"}
            blocks.append(current)
        elif current is not None and ": " in text:
            key, _, raw = text.partition(": ")
            current[key] = raw.strip()
    channels = [b for b in blocks if not b["overall"]]
    overall = next((b for b in blocks if b["overall"]), None)
    if not channels and overall is None:
        return None

    def num(block, key):
        return _parse_db(block.get(key)) if block else None

    dc_values = [abs(v) for v in (num(b, "DC offset") for b in channels)
                 if v is not None and math.isfinite(v)]
    ac_peak = None
    dc_dominance = None
    dc_dominance_min = None
    for block in channels:
        peak = num(block, "Peak level dB")
        low, high = num(block, "Min level"), num(block, "Max level")
        dc = num(block, "DC offset")
        rms = num(block, "RMS level dB")
        if dc is not None and rms is not None and \
                math.isfinite(dc) and math.isfinite(rms):
            # |DC| / RMS: ~1.0 when the "signal" is just an offset
            # (including a faded-in offset, whose min/max span
            # fools the AC-peak extremes below), ~0 for real audio.
            ratio = abs(dc) / 10 ** (rms / 20)
            dc_dominance = ratio if dc_dominance is None else max(
                dc_dominance, ratio)
            # Least-dominated LOUD channel (loop-244): DC in the
            # left channel with a quiet audible tone in the right
            # read dc_dominance 1.0 (the max) and failed not_silent
            # as DC-only, though a viewer hears the tone. DC-only
            # requires every loud channel to be an offset; a
            # silent channel (RMS <= -60) does not veto.
            if rms > -60:
                dc_dominance_min = ratio \
                    if dc_dominance_min is None else min(
                        dc_dominance_min, ratio)
        if low is not None and high is not None and not (low or high):
            candidate = float("-inf")  # digitally silent channel
        elif None in (peak, low, high, dc) or not all(
                math.isfinite(v) for v in (peak, low, high, dc)):
            continue
        else:
            denom = max(abs(low), abs(high))
            scale = 10 ** (peak / 20) / denom
            ac = max(abs(scale * high - dc), abs(scale * low - dc))
            candidate = 20 * math.log10(ac) if ac > 0 else float("-inf")
        ac_peak = candidate if ac_peak is None else max(ac_peak,
                                                         candidate)

    def count(key):
        total = num(overall, key)
        if total is None:
            values = [num(b, key) for b in channels]
            values = [v for v in values if v is not None]
            total = sum(values) if values else None
        # astats only prints NaN/Inf counts for float formats;
        # integer audio cannot contain either, so absence is 0.
        return int(total) if total is not None else 0

    frames = num(overall, "Number of samples")
    # Sample peak keeps NaN (unlike _parse_db): "nan" in evidence
    # beats volumedetect's fabricated 0.0 dB for corrupt float.
    try:
        sample_peak = float((overall or {}).get("Peak level dB"))
    except (TypeError, ValueError):
        sample_peak = None
    return {
        "dc_offset": max(dc_values) if dc_values else None,
        "dc_dominance": dc_dominance,
        "dc_dominance_min": dc_dominance_min,
        "ac_peak_db": ac_peak,
        "sample_peak_db": sample_peak,
        "nan_samples": count("Number of NaNs"),
        "inf_samples": count("Number of Infs"),
        "frames": int(frames) if frames else None,
    }


# Known audio extensions -> (container format tokens, codecs) the
# bytes must actually be. A WAV named voice.mp3 (or Opus named
# .wav) passed every audio gate while breaking extension-trusting
# players/uploaders -- the image check already rejects the same
# lie (loop-49). Unknown extensions are not judged. Video
# containers are judged on container only (loop-203: a WAV
# renamed .mp4/.mov/.mkv/.avi passed every gate; an audio check
# on a real video's track still satisfies the container, and
# the codec stays open because those containers are
# multi-codec by design). Playlist/lyrics/MIDI names are not
# audio data at all: a WAV renamed .m3u/.cue/.mid passed, while
# players read those names as text/score and refuse the bytes.
_AUDIO_EXT_FORMATS = {
    ".mp3": ({"mp3"}, {"mp3"}),
    ".wav": ({"wav", "w64"}, None), ".wave": ({"wav", "w64"}, None),
    ".flac": ({"flac", "ogg"}, {"flac"}),
    ".ogg": ({"ogg"}, None), ".oga": ({"ogg"}, None),
    ".opus": ({"ogg"}, {"opus"}),
    # .m4a/.m4b/.m4r are AAC/ALAC in MP4 by definition (loop-113:
    # MP3/Opus/FLAC/Vorbis forced into an MP4 muxer and named
    # .m4a passed, and extension-trusting players refuse them).
    ".m4a": ({"mov", "mp4", "m4a"}, {"aac", "alac"}),
    ".m4b": ({"mov", "mp4", "m4a"}, {"aac", "alac"}),
    ".m4r": ({"mov", "mp4", "m4a"}, {"aac", "alac"}),
    ".aac": ({"aac", "mov", "mp4", "m4a"}, {"aac"}),
    ".aif": ({"aiff"}, None), ".aiff": ({"aiff"}, None),
    # .wma/.amr/.gsm name a codec, not just a container
    # (loop-178: MP3 forced into an ASF muxer and named .wma
    # passed; extension-trusting players expect WMA/AMR/GSM
    # frames and refuse or mis-decode anything else). WAV/CAF/
    # MKA stay codec-open: WAV has a defined MP3 format tag,
    # CAF and Matroska are multi-codec containers by design.
    ".wma": ({"asf"}, {"wmav1", "wmav2", "wmapro", "wmalossless"}),
    ".amr": ({"amr"}, {"amr_nb", "amr_wb"}),
    ".mka": ({"matroska", "webm"}, None),
    ".caf": ({"caf"}, None), ".au": ({"au"}, None),
    # Loop-113: a WAV renamed to any of these passed every gate.
    # .webm/.weba audio is Opus/Vorbis in Matroska by spec (a
    # real WebM video's track satisfies this too).
    ".webm": ({"matroska", "webm"}, {"opus", "vorbis"}),
    ".weba": ({"matroska", "webm"}, {"opus", "vorbis"}),
    ".ac3": ({"ac3"}, {"ac3"}), ".eac3": ({"eac3"}, {"eac3"}),
    ".dts": ({"dts"}, {"dts"}), ".mp2": ({"mp3"}, {"mp2"}),
    ".wv": ({"wv"}, {"wavpack"}), ".ape": ({"ape"}, {"ape"}),
    ".spx": ({"ogg"}, {"speex"}), ".w64": ({"w64"}, None),
    ".voc": ({"voc"}, None), ".gsm": ({"gsm"}, {"gsm", "gsm_ms"}),
    ".ra": ({"rm"}, None),
    # Loop-203: a WAV renamed to any of these passed every
    # gate. Each names a defined container/codec (or, for the
    # playlist/MIDI/lyrics names, no audio data at all -- the
    # empty format set can never match, so the lie always
    # fails; a real .m3u/.m3u8 probes as HLS and its segments
    # are the audio, a real .lrc probes as lrc with no audio
    # stream and fails that leg instead).
    ".aifc": ({"aiff"}, None),
    ".mp1": ({"mp3"}, {"mp1"}), ".mpa": ({"mp3"}, {"mp1", "mp2"}),
    ".3ga": ({"mov", "mp4", "m4a", "3gp"},
             {"aac", "amr_nb", "amr_wb"}),
    ".m4p": ({"mov", "mp4", "m4a"}, {"aac", "alac"}),
    ".f4a": ({"mov", "mp4", "m4a"}, {"aac", "mp3"}),
    ".tta": ({"tta"}, {"tta"}), ".tak": ({"tak"}, {"tak"}),
    ".shn": ({"shn"}, {"shorten"}),
    ".mpc": ({"mpc", "mpc8"}, {"mpc7", "mpc8"}),
    ".dsf": ({"dsf", "dff"},
             {"dsd_lsbf", "dsd_msbf", "dsd_lsbf_planar",
              "dsd_msbf_planar"}),
    ".dff": ({"dsf", "dff"},
             {"dsd_lsbf", "dsd_msbf", "dsd_lsbf_planar",
              "dsd_msbf_planar"}),
    ".oma": ({"oma"}, {"atrac3", "atrac3p", "atrac3al", "aac"}),
    ".aa3": ({"oma"}, {"atrac3", "atrac3p", "atrac3al"}),
    ".at3": ({"oma"}, {"atrac3", "atrac3p", "atrac3al"}),
    ".mlp": ({"mlp", "truehd"}, {"mlp", "truehd"}),
    ".thd": ({"truehd", "mlp"}, {"truehd", "mlp"}),
    ".dtshd": ({"dts", "dtshd"}, {"dts"}),
    ".dtsma": ({"dts", "dtshd"}, {"dts"}),
    ".ec3": ({"eac3"}, {"eac3"}),
    ".rf64": ({"wav", "w64"}, None), ".bwf": ({"wav", "w64"}, None),
    ".ogx": ({"ogg"}, None),
    ".aa": ({"aa"}, None),
    # Audible .aax is MP4-based; CRI .aax probes as aax. Either
    # is a defined container a WAV is not.
    ".aax": ({"aax", "mov", "mp4", "m4a"}, None),
    ".iff": ({"iff"}, None), ".8svx": ({"iff"}, None),
    ".mp4": ({"mov", "mp4", "m4a", "3gp", "3g2", "mj2"}, None),
    ".m4v": ({"mov", "mp4", "m4a", "3gp", "3g2", "mj2"}, None),
    ".mov": ({"mov", "mp4", "m4a", "3gp", "3g2", "mj2"}, None),
    ".3gp": ({"mov", "mp4", "m4a", "3gp", "3g2", "mj2"}, None),
    ".3g2": ({"mov", "mp4", "m4a", "3gp", "3g2", "mj2"}, None),
    ".mkv": ({"matroska", "webm"}, None),
    ".avi": ({"avi"}, None),
    ".m3u": ({"hls"}, None), ".m3u8": ({"hls"}, None),
    ".lrc": ({"lrc"}, None),
    ".pls": (set(), None), ".xspf": (set(), None),
    ".cue": (set(), None), ".wax": (set(), None),
    ".mid": (set(), None), ".midi": (set(), None),
    ".kar": (set(), None),
    # Loop-244: a WAV renamed to any of these still passed.
    # Defined audio containers/codecs (libsndfile/ffmpeg
    # format names; real .ircam/.rm/.ts/.flv/.asf/.mpg/.vob/
    # .ogv/.wmv/.mts/.f4v/.3gpp/.m4s files verified against
    # ffprobe), raw-headerless names a WAV header would be
    # played as noise under, and the remaining common video
    # containers judged on container only, as .mp4/.mkv are.
    ".awb": ({"amr"}, {"amr_wb"}),
    ".rm": ({"rm"}, None),
    ".ircam": ({"ircam"}, None),
    ".pvf": ({"pvf"}, None), ".sds": ({"sds"}, None),
    ".nist": ({"nistsphere"}, None), ".sph": ({"nistsphere"}, None),
    ".paf": ({"epaf"}, None),
    ".sd2": ({"sd2"}, None), ".vox": ({"vox"}, None),
    ".dvf": ({"dvf"}, None), ".msv": ({"msv"}, None),
    ".xi": ({"xi"}, None), ".wve": ({"wve"}, None),
    ".sln": ({"sln"}, None),
    ".ulaw": ({"mulaw"}, {"pcm_mulaw"}),
    ".alaw": ({"alaw"}, {"pcm_alaw"}),
    ".g722": ({"g722"}, {"g722"}),
    ".m2a": ({"mp3"}, {"mp1", "mp2"}),
    ".ts": ({"mpegts"}, None), ".mts": ({"mpegts"}, None),
    ".m2ts": ({"mpegts"}, None),
    ".vob": ({"mpeg"}, None),
    ".flv": ({"flv"}, None),
    ".wmv": ({"asf"}, None), ".asf": ({"asf"}, None),
    ".mpg": ({"mpeg"}, None), ".mpeg": ({"mpeg"}, None),
    ".ogv": ({"ogg"}, None),
    ".f4v": ({"mov", "mp4", "m4a", "3gp", "3g2", "mj2"}, None),
    ".3gpp": ({"mov", "mp4", "m4a", "3gp", "3g2", "mj2"}, None),
    ".m4s": ({"mov", "mp4", "m4a", "3gp", "3g2", "mj2"}, None),
    # Loop-281: a WAV renamed to any of these still passed.
    # Same rule: defined containers/codecs (ffmpeg format
    # names verified against its format list) and the
    # remaining common video containers.
    ".snd": ({"au"}, None), ".ram": ({"rm"}, None),
    ".qcp": ({"qcp"}, None), ".mmf": ({"mmf"}, None),
    ".vqf": ({"vqf"}, None),
    ".mxf": ({"mxf"}, None), ".m2t": ({"mpegts"}, None),
    ".m2v": ({"mpegvideo", "mpeg"}, None),
    ".h264": ({"h264"}, None), ".swf": ({"swf", "avm2"}, None),
    ".f4b": ({"mov", "mp4", "m4a"}, None),
    ".f4p": ({"mov", "mp4", "m4a"}, None),
    ".ismv": ({"mov", "mp4", "m4a"}, None),
    ".wtv": ({"wtv"}, None), ".dv": ({"dv"}, None),
    ".gxf": ({"gxf"}, None), ".nut": ({"nut"}, None),
    ".ivf": ({"ivf"}, None), ".roq": ({"roq"}, None),
}


def _audio_extension_mismatch(path, format_name, codec):
    """Failure text when a known audio extension lies about format."""
    ext = os.path.splitext(path)[1].lower()
    want = _AUDIO_EXT_FORMATS.get(ext)
    if want is None or not format_name:
        return None
    formats, codecs = want
    tokens = {t.strip() for t in str(format_name).split(",")}
    if tokens & formats and (codecs is None or codec in codecs):
        return None
    return (f"audio format is {format_name} ({codec}) but the file "
            f"is named {ext} ({path}); rename it to match its "
            f"actual format or convert it — extension-trusting "
            f"players would read the wrong format")


# Same 64MiB ancillary cap as the image check (loop-178): a 2s
# tone carrying a 70MiB WAV JUNK chunk or MP3 APIC cover passed
# every audio gate and rode into the evidence bundle whole.
# Audio itself is not capped (a long WAV narration or a video's
# track legitimately exceeds 64MiB); only payload beyond a
# generous upper bound on the streams' own bytes counts.
_AUDIO_ANCILLARY_CAP = 64 * 1024 * 1024
_LOSSLESS_AUDIO_CODECS = {
    "flac", "alac", "wavpack", "ape", "tta", "shorten", "mlp",
    "truehd", "als", "tak", "dst",
}
_SAMPLE_FMT_BYTES = {"u8": 1, "s8": 1, "s16": 2, "s32": 4,
                     "flt": 4, "s64": 8, "dbl": 8}


def _audio_ancillary_bytes(streams, judged, decoded_duration,
                           container_duration, file_bytes):
    """Estimated non-stream payload bytes, or None if unknowable.

    Legitimate stream bytes are upper-bounded, never estimated
    tightly: PCM/lossless by raw sample bytes (FLAC reports no
    bit_rate), lossy by its stream bit_rate (640kbps/channel
    when the container reports none, e.g. Opus), real video by
    its bit_rate (unknown video bit_rate makes the whole
    estimate unknowable rather than risk failing a real film),
    subtitles/data by bit_rate or a generous 128KiB/s. Cover
    art / still-image / thumbnail streams and attachments are
    ancillary by definition: 0 legitimate bytes, so a normal
    cover sits far under the cap and a 70MiB one fails. The
    judged stream's duration is the decoded one, so a header
    duration lie cannot inflate its allowance."""
    legit = 0.0
    for stream in streams:
        disposition = stream.get("disposition") or {}
        if stream.get("codec_type") == "attachment" or any(
                disposition.get(name) for name in
                ("attached_pic", "still_image", "timed_thumbnails")):
            continue
        duration = _probe_number(stream.get("duration"))
        if stream is judged and decoded_duration:
            duration = decoded_duration
        elif container_duration and duration:
            duration = min(duration, container_duration)
        elif not duration:
            duration = container_duration
        if not duration:
            return None
        codec = str(stream.get("codec_name") or "")
        bit_rate = _probe_number(stream.get("bit_rate"))
        kind = stream.get("codec_type")
        if kind == "audio":
            if codec.startswith("pcm_") or \
                    codec in _LOSSLESS_AUDIO_CODECS:
                rate = _probe_number(stream.get("sample_rate"))
                channels = _probe_number(stream.get("channels"))
                if not rate or not channels:
                    return None
                fmt = str(stream.get("sample_fmt") or "").rstrip("p")
                width = _SAMPLE_FMT_BYTES.get(fmt, 4)
                raw_bits = _probe_number(
                    stream.get("bits_per_raw_sample"))
                if raw_bits:
                    width = max(width, math.ceil(raw_bits / 8))
                legit += rate * channels * width * duration
            elif bit_rate:
                legit += bit_rate * duration / 8
            else:
                channels = _probe_number(stream.get("channels")) or 2
                legit += channels * 640_000 * duration / 8
        elif kind == "video":
            if not bit_rate:
                return None
            legit += bit_rate * duration / 8
        elif kind in ("subtitle", "data"):
            legit += (bit_rate * duration / 8 if bit_rate
                      else duration * 128 * 1024)
        else:
            return None
    # 5% + 1MiB slack for container overhead / verbatim-subframe
    # expansion, so only egregious payload counts.
    ancillary = file_bytes - legit * 1.05 - 1024 * 1024
    return max(0, int(ancillary))


def _check_audio(check, base_dir, bundle_dir):
    """Prove audio exists, lasts, and is actually audible.

    {type: audio, path, min_duration, not_silent: true,
     min_lufs, max_lufs, max_true_peak_db, max_dc_offset,
     max_clipped_ratio, audio_codec, channels, sample_rate,
     audio_stream}
    Loudness via ffmpeg astats + volumedetect + loudnorm measure
    pass, in one decode. Duration bounds apply to the DECODED
    duration: container headers lie (a truncated MP3 keeps its
    Xing-header duration; a video's format duration is the video's,
    not its audio track's). Silent = no audio stream, or AC peak
    (sample peak with DC offset removed) <= -60 dB -- pure DC is
    not sound, and LUFS alone misses LFE-only / sub-second audio.
    Out-of-band-only energy (ultrasonic/infrasonic) is silent too
    (loop-17); mono fold-down peak is recorded as evidence.
    NaN/Inf samples always fail: decoders turn them into loud
    full-scale noise. Works on audio files and on a video's audio
    track (audio_stream selects among several; by default the
    disposition-default stream a player plays, else the first --
    loop-84: a loud non-default track covered for the silent
    default track every player played, and vice versa).
    Duration is the audio's own span: a track starting at t=5 in a
    7s container is 2s of audio, not 7 (loop-49). A known audio
    extension must match the actual container/codec. LUFS bounds
    fail as unmeasurable (not "too quiet"/passing) when loudnorm
    gates the audio to -inf -- shorter than its 400ms block or
    LFE-only -- while the signal itself is loud. Ancillary
    payload (cover art, metadata, junk chunks, trailing bytes)
    beyond a generous upper bound on the streams' own bytes is
    capped at 64MiB like image ancillary chunks (loop-178);
    the audio itself is not capped. Clipping is level-
    independent: a flat-topped waveform attenuated below full
    scale still counts (peak-bucket ratio, loop-178).
    Per-channel/taste measurement covers 64 channels; past that
    the bounds fail as unmeasurable instead of reading diluted
    or first-32-only numbers (loop-178).
    """
    path = _resolve(check["path"], base_dir)
    evidence = {"path": path, "exists": os.path.isfile(path)}
    if not evidence["exists"]:
        return evidence, [f"audio file does not exist: {path}"]
    evidence["bytes"] = os.path.getsize(path)
    evidence["sha256"] = _sha256(path)
    probe = _ffprobe(path)
    if probe is None:
        return evidence, ["ffprobe failed or missing: cannot verify audio"]
    fmt = probe.get("format", {})
    container_duration = _probe_number(fmt.get("duration"))
    streams = probe.get("streams", [])
    audio_streams = [s for s in streams
                     if s.get("codec_type") == "audio"]
    # Judge the stream a player plays: the disposition-default
    # one (same rule as the video leg, loop-54). An explicit
    # audio_stream still wins, including an explicit 0.
    stream_index = check.get("audio_stream")
    if stream_index is None:
        stream_index = next(
            (k for k, s in enumerate(audio_streams)
             if (s.get("disposition") or {}).get("default")), 0)
    evidence["duration"] = round(container_duration, 3)
    evidence["container_duration"] = round(container_duration, 3)
    evidence["has_audio"] = bool(audio_streams)
    evidence["audio_streams"] = len(audio_streams)
    evidence["audio_stream"] = stream_index
    if stream_index < len(audio_streams):
        judged = audio_streams[stream_index]
        evidence["audio_stream_index"] = judged.get("index")
        evidence["audio_stream_is_default"] = bool(
            (judged.get("disposition") or {}).get("default"))
    if not audio_streams:
        return evidence, [f"no audio stream in {path}"]
    if stream_index >= len(audio_streams):
        return evidence, [
            f"audio_stream {stream_index} requested but {path} has "
            f"{len(audio_streams)} audio stream(s)"]
    stream = audio_streams[stream_index]
    stream_duration = _probe_number(stream.get("duration"))
    if not container_duration:
        container_duration = stream_duration
        evidence["duration"] = round(container_duration, 3)
        evidence["container_duration"] = round(container_duration, 3)
    evidence.update({
        "audio_codec": stream.get("codec_name", ""),
        "sample_rate": int(_probe_number(stream.get("sample_rate"))),
        "channels": int(_probe_number(stream.get("channels"))),
        "channel_layout": stream.get("channel_layout", ""),
        "container_format": fmt.get("format_name", ""),
        # Bit depth is evidence (loop-178): 8-bit dither noise
        # alone meters as audible hiss, and the receipt should
        # show the deliverable was pcm_u8, not hide it.
        "sample_fmt": stream.get("sample_fmt", ""),
        "bits_per_raw_sample": (
            int(_probe_number(stream.get("bits_per_raw_sample")))
            or None),
    })

    def _signed(value):
        try:
            parsed = float(value)
        except (TypeError, ValueError):
            return None
        return parsed if math.isfinite(parsed) else None

    # Leading offset: audio starting seconds into the container
    # (edit list / itsoffset) is silence the samples do not carry.
    # Relative to the container start, so a broadcast TS whose
    # every stream starts at 1.4s has offset ~0. Decoded timeline
    # time includes the offset; duration bounds must not.
    stream_start = _signed(stream.get("start_time"))
    base_start = _signed(fmt.get("start_time"))
    if base_start is None:
        starts = [v for v in (_signed(s.get("start_time"))
                              for s in streams) if v is not None]
        base_start = min(starts) if starts else 0.0
    start_offset = (max(0.0, stream_start - base_start)
                    if stream_start is not None else 0.0)
    evidence["audio_start_offset_s"] = round(start_offset, 3)
    fallback_duration = stream_duration or max(
        0.0, container_duration - start_offset)
    failures = []
    mismatch = _audio_extension_mismatch(
        path, evidence["container_format"], evidence["audio_codec"])
    if mismatch:
        failures.append(mismatch)
    if check.get("audio_codec") is not None and not _codec_allowed(
            evidence["audio_codec"], check["audio_codec"]):
        failures.append(
            f"audio_codec {evidence['audio_codec']!r} not in "
            f"{check['audio_codec']!r}")
    for field_name in ("channels", "sample_rate"):
        if check.get(field_name) is not None and \
                evidence[field_name] != check[field_name]:
            failures.append(
                f"{field_name}={evidence[field_name]}, "
                f"want {check[field_name]}")

    def _duration_failures(duration):
        found = []
        if check.get("min_duration") is not None and \
                duration < check["min_duration"]:
            found.append(f"duration {duration:.2f}s < min "
                         f"{check['min_duration']}s")
        if check.get("max_duration") is not None and \
                duration > check["max_duration"]:
            found.append(f"duration {duration:.2f}s > max "
                         f"{check['max_duration']}s")
        return found

    ffmpeg = safe_which("ffmpeg")
    if not ffmpeg:
        return evidence, failures + _duration_failures(
            fallback_duration) + [
            "ffmpeg missing: cannot verify audio is not silent"]
    timeout = check.get("timeout", 300)
    # SFX-taste bounds decode the file again; run that concurrently
    # with the loudness decode instead of after it. Same evidence keys
    # (taste writes its own), same failure order (appended last).
    taste_pool = taste_future = None
    # The taste leg writes its own dict, merged at the join below:
    # writing the shared evidence dict from two threads made key
    # order (receipt bytes) depend on thread scheduling, and an
    # early return could serialize evidence the taste thread was
    # still mutating.
    taste_evidence: dict = {}
    if any(check.get(f) is not None for f in _AUDIO_TASTE_FIELDS):
        taste_pool = ThreadPoolExecutor(max_workers=1)
        taste_future = taste_pool.submit(
            _audio_taste_failures, check, path, taste_evidence,
            timeout, stream_index, evidence["channels"],
            start_offset)

    def _discard_taste():
        if taste_future is not None:
            try:
                taste_future.result()  # join; verdict already decided
            except Exception:
                pass
            taste_pool.shutdown()

    # loudnorm (192kHz resample) is the expensive leg and video-score
    # measures the identical loudnorm on the same file; share the
    # measurement through the vendored engine's cache, keyed by
    # file identity AND absolute stream index (loop-96: keying by
    # file alone, or sharing only single-track files, left the
    # audio check and video-score measuring different tracks of a
    # multi-track file, and an explicit-track measurement could be
    # served for the default track). On a cache hit only
    # volumedetect (a plain decode) still runs; evidence values
    # are identical.
    absolute_index = stream.get("index")
    cached_loudness = store_loudness = None
    try:
        from ._videofix.analyze import (cached_loudness as _cached,
                                        store_loudness as _store)
        cached_loudness, store_loudness = _cached, _store
    except Exception:
        cached_loudness = store_loudness = None
    measured_cached = cached_loudness(
        path, audio_stream_index=absolute_index) \
        if cached_loudness is not None else None
    loudness_key = _file_key(path)
    # astats first: it must see samples before loudnorm's resample,
    # and it is the only leg that reports DC/NaN/Inf and a sample
    # peak above 0 dB (see _parse_astats). On a loudness-cache hit
    # astats+volumedetect still run, so defect evidence is fresh.
    # One decode, three branches. Main: astats+volumedetect+loudnorm
    # as before. Audible-band: FFT brickwall keeping 15Hz-17kHz --
    # a loud 19kHz (or 5Hz) tone measured AC peak -1dB / LUFS in
    # range and passed not_silent+min_lufs while being inaudible
    # (loop-17); mean-volume comparison against main separates it
    # from bright-but-audible content (diff <11dB for a 17kHz tone,
    # <4dB pink noise). Loop-49 hardening, all measured: the branch
    # is end-padded before the FFT (an unpadded afftfilt never
    # flushes its last window, so a lone audible hit in the final
    # ~50ms read audible-mean -87dB and failed as "inaudible";
    # padded it reads within ~1.5dB of the same hit mid-file, and
    # the pad dilution is corrected from the branches' n_samples);
    # three 20Hz highpass biquads precede it (the FFT brickwall
    # alone leaks a full-scale 5Hz tone at audible-mean -46dB,
    # indistinguishable from quiet audible content under an
    # ultrasonic tone at -44dB; cascaded, 5Hz leaks -49dB and
    # 20-40Hz legit bass still diffs <14dB); the window shrinks to
    # 256 for sub-512-sample clips instead of skipping the branch
    # (a 10ms ultrasonic burst passed not_silent unmeasured).
    # Mono fold-down (evidence only): exact antiphase channels
    # cancel on mono playback (measured mono peak -91dB vs main
    # -1dB) but are audible in stereo, so not "silent". Loop-178:
    # any channel count 2-64 folds down as the plain channel
    # average (stereo's 0.5/0.5 unchanged); 5.1 antiphase fronts
    # previously recorded mono_peak_db null, hiding the same
    # cancellation the stereo receipt shows.
    sr = evidence["sample_rate"]
    est_duration = stream_duration or fallback_duration
    branches = ["main"]
    graph_parts = []
    # Past 64 channels ffmpeg has no channel layout to negotiate
    # (loop-178, measured at 65/72/128ch): loudnorm, afftfilt,
    # highpass and aresample all fail the whole graph, so a
    # legit 128ch file read "no loudness data" and could not
    # pass even not_silent. astats+volumedetect need no layout;
    # LUFS/audible-band/true-peak-oversample legs are absent
    # there and their bounds fail as unmeasurable below (the
    # audible-band absence means ultrasonic-only >64ch audio
    # is not caught as silent -- a known limit).
    layout_measurable = evidence["channels"] <= 64
    main_chain = "astats,volumedetect@main"
    if measured_cached is None and layout_measurable:
        main_chain += ",loudnorm=I=-14:TP=-1:LRA=11:print_format=json"
    graph_parts.append(f"[main]{main_chain}[out]")
    if layout_measurable and sr and (
            not est_duration or est_duration * sr >= 128):
        win = 256
        while win * 2 <= min(4096, max(256, est_duration * sr)):
            win *= 2
        hi = min(17000.0, sr / 2) / (sr / 2)
        lo = 15.0 / (sr / 2)
        expr = (f"if(gt(b/nb,{hi:.6f})+lt(b/nb,{lo:.6f}),0,{{}})")
        branches.append("aud")
        graph_parts.append(
            f"[aud]apad=pad_dur={2 * win / sr:.4f},"
            "highpass=f=20:poles=2,highpass=f=20:poles=2,"
            "highpass=f=20:poles=2,"
            "afftfilt=real='" + expr.format("re")
            + "':imag='" + expr.format("im")
            + f"':win_size={win}:win_func=blackman,"
              "volumedetect@audible,anullsink")
    if 2 <= evidence["channels"] <= 64:
        branches.append("mono")
        coeff = 1.0 / evidence["channels"]
        graph_parts.append(
            "[mono]pan=mono|c0="
            + "+".join(f"{coeff}*c{k}"
                       for k in range(evidence["channels"]))
            + ",volumedetect@mono,anullsink")
    if layout_measurable and est_duration >= 1.0:
        # Sustained AC (loop-203): DC encoded as AAC passed
        # not_silent -- the priming step fools AC-peak extremes
        # (span 0..0.5) and the step's filter ringing lifts the
        # audible-band mean to -32..-45 dB, defeating the
        # out-of-band collapse rule, while the middle of the
        # file is constant. Highpass first (so the step
        # transient decays), then trim both edges: sustained
        # content remains (DC+quiet tone reads -37 dB), pure
        # DC reads -79 dB. Judged only with DC dominance >0.9
        # below, so a lone edge hit over silence is untouched.
        # Edge trim is 1s (quarter of short files), not 0.3s:
        # ffmpeg 9's stereo AAC DC priming/end ringing still
        # reads -47.5 dB in the 0.5-1.0s bin and lifted the
        # 0.3s-trim mean to -48.9 dB, over the -50 line, while
        # its true middle (3-5s) is -78..-85 dB; 1s trim reads
        # -61.1 dB. Constant content is trim-invariant (Vorbis
        # DC -51.2, DC+quiet tone -52.2); mono AAC hum reads
        # -31.6 in the middle, still far over the line.
        edge = min(1.0, est_duration / 4)
        branches.append("mid")
        graph_parts.append(
            "[mid]highpass=f=20:poles=2,highpass=f=20:poles=2,"
            "highpass=f=20:poles=2,"
            f"atrim=start={edge:.3f}:end={est_duration - edge:.3f},"
            "asetpts=PTS-STARTPTS,volumedetect@mid,anullsink")
    if evidence["channels"] == 2:
        # Stereo difference (evidence only, loop-203): dual
        # mono (identical channels) satisfied channels=2 with
        # a receipt indistinguishable from true stereo --
        # same channel peaks, same mono peak. L-R is digital
        # silence for dual mono and near the channel peak for
        # real stereo, so the receipt now shows it.
        branches.append("diff")
        graph_parts.append(
            "[diff]pan=mono|c0=c0-c1,"
            "volumedetect@diff,anullsink")
    # True-peak oversampling (loop-149): loudnorm resamples to
    # 192kHz, which is >=4x oversampling only up to a 48kHz
    # source. At exactly 192kHz there is no oversampling at
    # all, so inter-sample peaks vanish: an audible tone plus
    # a 48kHz component with sample peak -0.46 dB and true
    # peak +2.28 dBTP read true_peak_db -0.46 and PASSED
    # max_true_peak_db 0 (the same signal at 48kHz read +2.28
    # and failed). Above 48kHz, oversample 4x the source rate
    # and read astats' peak on that branch;
    # aformat pins float so format negotiation cannot clip the
    # overshoot to s16 0 dB. Loop-203: the old 768kHz cap was
    # 2x at a 384kHz source and 1x (no oversampling at all) at
    # 768kHz, where the loop-149 signal read true_peak -0.55
    # and PASSED max_true_peak_db 0 at a true +0.83 dBTP; the
    # cap is now 4x a 1.536MHz source. The named instance's
    # log lines
    # ("[astats@tp ...]") carry no "Parsed_astats", so the
    # main astats parse below never sees this branch.
    if sr > 48000 and layout_measurable:
        branches.append("tp")
        graph_parts.append(
            f"[tp]aresample={min(sr * 4, 6144000)},"
            "aformat=sample_fmts=flt,astats@tp,anullsink")
    # Per-channel volumedetect (2-64 channels): clipping and peak
    # are worst-channel defects, like DC offset already is. The
    # overall histogram diluted a fully clipped left channel
    # with a silent right to clipped_ratio 0.5 (loop-84), and a
    # dead channel was invisible in the receipt. Loop-113: the
    # old 8 cap re-diluted past it -- a fully clipped channel in
    # a 16-channel file read clipped_ratio 0.0625 and passed a
    # 0.1 bound. Loop-178: the 32 cap left the LUFS ignored-
    # channel guard blind past it (a full-scale tone in channel
    # 40/64 read LUFS -inf, overall mean -22 dB, and PASSED
    # max_lufs -14 unmeasured), so branches now cover 64; past
    # 64 the clipped/LUFS/taste bounds fail as unmeasurable
    # below rather than reading diluted numbers.
    channel_branches = (evidence["channels"]
                        if 2 <= evidence["channels"] <= 64 else 0)
    for k in range(channel_branches):
        branches.append(f"ch{k}")
        graph_parts.append(
            f"[ch{k}]pan=mono|c0=c{k},"
            f"volumedetect@ch{k},anullsink")
    # Per-block flat-top (loop-244): volumedetect only prints
    # histogram buckets at/above the peak bucket, so one brief
    # decoy peak hid a flat-topped body entirely -- a square
    # wave at -12 dB with a 50ms -0.9 dB click at the head read
    # clipped_ratio 0.001 and PASSed max_clipped_ratio 0.01
    # (0.70 without the click); a clipped sine likewise. When
    # the bound is set, astats over fixed 0.25s blocks reports
    # each block's exact peak count: a square block pins every
    # sample at its peak (12000/12000), a clipped sine ~0.80,
    # a pure sine ~0.01, and the decoy contaminates only its
    # own block. The excess over a sine's share is aggregated
    # below. Block count is capped (~4000) so a long file's
    # stderr stays bounded; the block grows past 0.25s there.
    clip_block = 0
    if check.get("max_clipped_ratio") is not None \
            and 1 <= evidence["channels"] <= 64 and sr:
        clip_block = max(1024, sr // 4)
        est_frames = est_duration * sr if est_duration else 0
        if est_frames > clip_block * 4000:
            clip_block = int(math.ceil(est_frames / 4000))
        keys = ",".join(
            f"ametadata=print:key=lavfi.astats.{k + 1}.{field}"
            for k in range(evidence["channels"])
            for field in ("Peak_count", "Peak_level",
                          "RMS_level", "DC_offset"))
        branches.append("clip")
        graph_parts.append(
            f"[clip]asetnsamples=n={clip_block},"
            f"astats@clip=metadata=1:reset=1,{keys},anullsink")
    labels = "".join(f"[{b}]" for b in branches)
    graph = (f"[0:a:{stream_index}]asplit={len(branches)}{labels};"
             + ";".join(graph_parts))
    try:
        proc = subprocess.run(
            [ffmpeg, "-hide_banner", "-nostats", "-i", path,
             "-filter_complex", graph, "-map", "[out]",
             "-f", "null", "-"],
            capture_output=True, text=True, timeout=timeout,
            env=safe_env())
    except subprocess.TimeoutExpired:
        _discard_taste()
        return evidence, failures + [f"audio analysis timed out after "
                                     f"{timeout}s"]
    err = proc.stderr

    def _vd(name, field):
        m = re.search(rf"volumedetect@{name} [^\]]*\] {field}:"
                      rf"\s*(-?[\d.]+|-inf) dB", err)
        if m is None and name == "main":
            m = re.search(rf"{field}:\s*(-?[\d.]+|-inf) dB", err)
        return _parse_db(m.group(1)) if m else None

    mean_m = _vd("main", "mean_volume")
    max_m = _vd("main", "max_volume")
    audible_mean_db = _vd("audible", "mean_volume")
    if audible_mean_db is not None and math.isfinite(audible_mean_db):
        # Undo the end-pad dilution (see branch comment): the pad
        # is silence, so mean energy scales by samples-main /
        # samples-audible. n_samples counts every channel on both
        # branches, so the ratio is channel-count independent.
        def _n_samples(name):
            found = re.findall(
                rf"volumedetect@{name} [^\]]*\] n_samples:\s*(\d+)",
                err)
            return int(found[-1]) if found else 0
        n_main, n_aud = _n_samples("main"), _n_samples("audible")
        if n_main and n_aud > n_main:
            audible_mean_db += 10 * math.log10(n_aud / n_main)
    mono_peak_db = _vd("mono", "max_volume")
    diff_peak_db = _vd("diff", "max_volume")
    sustained_ac_db = _vd("mid", "mean_volume")
    mean_db = mean_m
    peak_db = max_m
    lufs = true_peak = loudness_range = None
    if measured_cached is not None:
        lufs = _parse_db(measured_cached.get("input_i"))
        true_peak = _parse_db(measured_cached.get("input_tp"))
        loudness_range = _parse_db(measured_cached.get("input_lra"))
    loud = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", err, re.S)
    if loud:
        try:
            measured = json.loads(loud.group(0))
            lufs = _parse_db(measured.get("input_i"))
            true_peak = _parse_db(measured.get("input_tp"))
            loudness_range = _parse_db(measured.get("input_lra"))
            if store_loudness is not None:
                # Keyed by identity at store time, a file swapped
                # during the decode would cache this measurement
                # under the NEW file's identity and fake-pass the
                # next check on it. Store only if unchanged.
                store_loudness(path, measured, expected_key=loudness_key,
                               audio_stream_index=absolute_index)
        except json.JSONDecodeError:
            pass
    stats = _parse_astats(err)
    if mean_db is None and peak_db is None and lufs is None \
            and stats is None:
        _discard_taste()
        return evidence, failures + _duration_failures(
            fallback_duration) + [
            "ffmpeg produced no loudness data (corrupt audio?): "
            + err.strip()[-200:]]

    def _jsonable(v):
        if isinstance(v, float) and not math.isfinite(v):
            return "-inf" if v < 0 else "inf" if v > 0 else "nan"
        return v

    # Decoded duration: ffmpeg's output timeline (time=), which
    # keeps timestamp gaps from dropped/corrupt frames, falling
    # back to decoded sample count. Either way it is what actually
    # came out of the decoder, not what the header promised. The
    # leading start offset is subtracted: 2s of audio starting at
    # t=5 in a 7s container decoded to a 7.0s timeline and passed
    # min_duration 6 (loop-49). The sample-count floor guards
    # containers where ffmpeg already trimmed the offset, so the
    # subtraction cannot undercount real samples.
    decoded = None
    times = re.findall(r"time=(\d+):(\d\d):([\d.]+)", err)
    if times:
        h, m, s = times[-1]
        decoded = int(h) * 3600 + int(m) * 60 + float(s)
    frames_duration = (stats["frames"] / evidence["sample_rate"]
                       if stats and stats["frames"]
                       and evidence["sample_rate"] else None)
    if not decoded and frames_duration:
        decoded = frames_duration
    elif decoded and start_offset:
        decoded = max(decoded - start_offset,
                      min(decoded, frames_duration or 0.0))
    if decoded is None and proc.returncode != 0:
        decoded = 0.0  # decoder produced nothing at all
    if decoded and stream_duration and \
            abs(decoded - stream_duration) <= 0.1:
        # Codec priming/padding (loop-84): a 0.20s AAC sting
        # decodes to a 0.25s timeline at 16kHz (1024-sample
        # priming frame + end padding the edit list trims on
        # playback), so min_duration 0.24 passed on silence no
        # player plays and max_duration 0.21 false-failed. Within
        # 0.1s the stream's own (edit-list) span is the playable
        # duration; a header lie beyond that still loses to the
        # decoded timeline, and the truncation check below keeps
        # its wider tolerance.
        decoded = stream_duration
    if decoded is not None:
        evidence["decoded_duration"] = round(decoded, 3)
        evidence["duration"] = round(decoded, 3)
    failures += _duration_failures(
        decoded if decoded is not None else fallback_duration)
    # Truncation: the stream header promises materially more audio
    # than decodes (cut-off MP3/FLAC/Opus). Reference is the stream
    # duration; the format duration only when no video stream makes
    # it the video's duration instead of the audio's.
    has_video = any(s.get("codec_type") == "video"
                    and not (s.get("disposition") or {}).get(
                        "attached_pic") for s in streams)
    reference = stream_duration or (0.0 if has_video
                                    else fallback_duration)
    if decoded is not None and reference and \
            decoded < reference - max(0.5, reference * 0.1):
        failures.append(
            f"audio decodes to {decoded:.2f}s but the container "
            f"claims {reference:.2f}s (truncated or corrupt file)")
    if proc.returncode != 0:
        failures.append(
            f"ffmpeg decode failed (exit {proc.returncode}): "
            + err.strip()[-200:])
    # Ancillary payload cap (loop-178, see _audio_ancillary_bytes):
    # judged after the decode so the judged stream's allowance
    # uses its decoded duration, not a header lie.
    ancillary = _audio_ancillary_bytes(
        streams, stream, decoded, container_duration,
        evidence["bytes"])
    evidence["ancillary_bytes_est"] = ancillary
    if ancillary is not None and ancillary > _AUDIO_ANCILLARY_CAP:
        failures.append(
            f"audio file carries ~{ancillary} bytes of ancillary "
            f"payload beyond its streams (cover art / metadata / "
            f"junk chunks / trailing bytes), over the "
            f"{_AUDIO_ANCILLARY_CAP // (1024 * 1024)}MiB ancillary "
            f"limit (the same cap as image ancillary chunks); "
            f"strip cover art/metadata or shrink it — ancillary "
            f"payload is not proof and rides into the evidence "
            f"bundle whole")

    sample_peak = stats["sample_peak_db"] if stats else None
    if sample_peak is not None:
        # volumedetect saturates at 0 dB; astats peak is the truth.
        peak_db = sample_peak
    # True peak is at least the sample peak: loudnorm clips its
    # measurement at ~0 dB for over-full-scale float material.
    # The oversampled branch (sr > 48kHz, loop-149) is another
    # candidate: loudnorm's 192kHz resample under-oversamples
    # hi-res sources and misses inter-sample peaks there.
    oversampled_peak = None
    tp_peaks = re.findall(r"astats@tp [^\]]*\] Peak level dB:"
                          r"\s*(-?[\d.]+|-inf|nan)", err)
    if tp_peaks:
        oversampled_peak = _parse_db(tp_peaks[-1])
    tp_candidates = [v for v in (true_peak, sample_peak,
                                 oversampled_peak)
                     if v is not None and not math.isnan(v)]
    if tp_candidates:
        true_peak = max(tp_candidates)
    if stats and stats["nan_samples"]:
        true_peak = float("nan")  # unmeasurable, bounds must fail
    # Clipping proxy: fraction of samples in volumedetect's top
    # (0 dB) histogram bucket, worst channel (see per-channel
    # branches above; mono uses the overall histogram, which is
    # the same channel). A full-scale sine sits ~0.29 there, a
    # hard-clipped square ~1.0, a normal master ~0. Loop-178:
    # the top bucket alone is level-dependent -- a hard-clipped
    # waveform attenuated to -6/-12 dB (square, clipped sine)
    # read clipped_ratio 0.0 and PASSED max_clipped_ratio 0.01,
    # though the flat top is the same distortion. The peak's
    # own 1 dB bucket (plus the bucket above it, since
    # volumedetect prints peak to 0.1 dB and a flat top at
    # -5.96 dB rounds into the -6 bucket while its samples sit
    # in the -5 bucket) is the level-independent form: square
    # ~1.0 and clipped sine ~0.86 at any level, a pure sine
    # ~0.23-0.30 at any level, sparse SFX and narration ~0
    # (the peak event is brief). clipped_ratio is the worse of
    # the top bucket and the peak bucket's EXCESS over a pure
    # sine's ~0.30 share -- folding the raw peak bucket in
    # would fail every quiet test tone / sine beep at a 0.01
    # bound (loop-7's sine transcodes), while the excess keeps
    # square ~0.70 / clipped sine ~0.56 / sine ~0. flat_top_ratio
    # records the raw peak-bucket leg. Lossy codecs smooth
    # exact flat tops
    # (MP3 square peak-bucket ~0), so an encoded clipped master
    # can still read low -- a known limit, pinned in tests.
    def _hist_ratio(name, buckets=(0,)):
        totals = re.findall(rf"volumedetect@{name} [^\]]*\] "
                            rf"n_samples:\s*(\d+)", err)
        if not totals or not int(totals[-1]):
            return None
        count = 0
        for bucket in buckets:
            hist = re.search(rf"volumedetect@{name} [^\]]*\] "
                             rf"histogram_{bucket}db:\s*(\d+)", err)
            count += int(hist.group(1)) if hist else 0
        return count / int(totals[-1])

    def _flat_top_ratio(name, peak):
        # Peak at/below the -60 dB silence line: a dead channel's
        # samples all sit in volumedetect's bottom (-91 dB)
        # bucket, which would read flat_top 1.0 for silence.
        if peak is None or not math.isfinite(peak) or peak <= -60:
            return None
        bucket = max(0, math.floor(-peak)) if peak < 0 else 0
        buckets = (bucket, bucket - 1) if bucket >= 1 else (0,)
        return _hist_ratio(name, buckets)

    clipped_ratio = _hist_ratio("main")
    flat_top_ratio = _flat_top_ratio("main", max_m)
    if clipped_ratio is None:
        hist = re.search(r"histogram_0db:\s*(\d+)", err)
        totals = re.findall(r"n_samples:\s*(\d+)", err)
        if totals and int(totals[-1]):
            clipped_ratio = (int(hist.group(1)) if hist else 0) \
                / int(totals[-1])
    channel_peak_db = []
    channel_mean_db = []
    for k in range(channel_branches):
        ratio = _hist_ratio(f"ch{k}")
        if ratio is not None:
            clipped_ratio = ratio if clipped_ratio is None else max(
                clipped_ratio, ratio)
        peak_k = _vd(f"ch{k}", "max_volume")
        flat_k = _flat_top_ratio(f"ch{k}", peak_k)
        if flat_k is not None:
            flat_top_ratio = flat_k if flat_top_ratio is None \
                else max(flat_top_ratio, flat_k)
        channel_peak_db.append(peak_k)
        channel_mean_db.append(_vd(f"ch{k}", "mean_volume"))
    if flat_top_ratio is not None:
        excess = max(0.0, flat_top_ratio - 0.30)
        clipped_ratio = excess if clipped_ratio is None \
            else max(clipped_ratio, excess)
    # Per-block flat-top excess (loop-244, see clip branch):
    # worst channel's share of samples pinned at a block peak
    # beyond a pure sine's ~0.30 allowance, blocks at/below
    # the -60 dB silence line excluded (a silent block pins
    # every sample at 0). Denominator is the decoded frame
    # count; the final partial block's allowance uses the
    # full block size, which only understates the ratio.
    block_flat_excess = None
    block_low_crest = None
    if clip_block:
        per_channel = {}
        for chan, field, raw in re.findall(
                r"lavfi\.astats\.(\d+)\."
                r"(Peak_count|Peak_level|RMS_level|DC_offset)="
                r"(-?[\d.]+|-inf|nan)", err):
            per_channel.setdefault(int(chan), {}).setdefault(
                field, []).append(_parse_db(raw))
        frames_total = stats["frames"] if stats else None
        for fields in per_channel.values():
            counts = fields.get("Peak_count") or []
            levels = fields.get("Peak_level") or []
            if not counts:
                continue
            denom = frames_total or len(counts) * clip_block
            pinned = sum(
                max(0.0, count - 0.30 * clip_block)
                for count, level in zip(counts, levels)
                if count is not None and level is not None
                and math.isfinite(level) and level > -60)
            ratio = pinned / denom if denom else None
            if ratio is not None:
                block_flat_excess = ratio \
                    if block_flat_excess is None else max(
                        block_flat_excess, ratio)
            # Per-block crest (loop-281): exact pinned-at-peak
            # counting is defeated by a whisper of noise --
            # square/clipped-sine/tanh-saturated bodies at
            # -12 dB plus +-0.004 noise and the loop-244 decoy
            # click read block_flat_excess 0.0 and PASSed 0.01,
            # because no sample sits exactly at the block peak
            # twice. Crest factor survives dither: square+noise
            # 0.14 dB, clipped sine+noise 0.76, tanh 0.77,
            # pure sine 3.14, organ stack 4.7, MP3 square 3.3
            # (the codec-smoothed known limit stands). Share of
            # blocks with crest <1.5 dB, DC-dominated blocks
            # excluded (an offset's crest is 0 but it is not
            # clipping; not_silent judges it).
            rms_levels = fields.get("RMS_level") or []
            dc_offsets = fields.get("DC_offset") or []
            low_crest_blocks = 0
            for level, rms, dc in zip(levels, rms_levels,
                                      dc_offsets):
                if level is None or rms is None \
                        or not math.isfinite(level) \
                        or not math.isfinite(rms) \
                        or level <= -60 or level - rms >= 1.5:
                    continue
                if dc is not None and math.isfinite(dc) \
                        and abs(dc) > 0.9 * 10 ** (rms / 20):
                    continue
                low_crest_blocks += 1
            if denom:
                ratio = min(1.0, low_crest_blocks * clip_block
                            / denom)
                block_low_crest = ratio \
                    if block_low_crest is None else max(
                        block_low_crest, ratio)
        for block_ratio in (block_flat_excess, block_low_crest):
            if block_ratio is not None:
                clipped_ratio = block_ratio \
                    if clipped_ratio is None else max(
                        clipped_ratio, block_ratio)
    def _rounded(v):
        return round(v, 3) if isinstance(v, float) \
            and math.isfinite(v) else _jsonable(v)

    evidence["mean_volume_db"] = _jsonable(mean_db)
    evidence["max_volume_db"] = _rounded(peak_db)
    evidence["sample_peak_db"] = _rounded(sample_peak)
    evidence["integrated_lufs"] = _jsonable(lufs)
    # Loudness range (loop-178): integrated LUFS alone hides a
    # loud blast diluted by quiet body (known limit); LRA in
    # the receipt at least shows the spread loudnorm measured.
    evidence["loudness_range_lu"] = _rounded(loudness_range)
    evidence["true_peak_db"] = _rounded(true_peak)
    evidence["clipped_ratio"] = (round(clipped_ratio, 6)
                                 if clipped_ratio is not None else None)
    evidence["flat_top_ratio"] = (round(flat_top_ratio, 6)
                                  if flat_top_ratio is not None
                                  else None)
    if block_flat_excess is not None:
        evidence["block_flat_excess_ratio"] = round(
            block_flat_excess, 6)
    if block_low_crest is not None:
        evidence["block_low_crest_ratio"] = round(
            block_low_crest, 6)
    # Per-channel peak/mean (2-64 channels; [] otherwise): a
    # dead channel in a "stereo" file shows up here as -inf.
    evidence["channel_peak_db"] = [
        _jsonable(round(v, 2)) if v is not None
        and math.isfinite(v) else _jsonable(v)
        for v in channel_peak_db]
    evidence["channel_mean_db"] = [
        _jsonable(round(v, 2)) if v is not None
        and math.isfinite(v) else _jsonable(v)
        for v in channel_mean_db]
    ac_peak = stats["ac_peak_db"] if stats else None
    dc_offset = stats["dc_offset"] if stats else None
    evidence["ac_peak_db"] = _jsonable(
        round(ac_peak, 2) if ac_peak is not None
        and math.isfinite(ac_peak) else ac_peak)
    evidence["dc_offset"] = (round(dc_offset, 6)
                             if dc_offset is not None else None)
    nan_samples = stats["nan_samples"] if stats else None
    inf_samples = stats["inf_samples"] if stats else None
    evidence["nan_samples"] = nan_samples
    evidence["inf_samples"] = inf_samples
    if nan_samples or inf_samples:
        failures.append(
            f"audio contains {nan_samples or 0} NaN and "
            f"{inf_samples or 0} Inf sample(s) (corrupt float audio; "
            f"decoders render them as full-scale noise)")
    dc_dominance = stats["dc_dominance"] if stats else None
    evidence["dc_dominance"] = (round(dc_dominance, 4)
                                if dc_dominance is not None else None)
    # Out-of-band energy (ultrasonic/infrasonic/DC-only): audible-
    # band mean collapses vs full-band mean. Only fires when the
    # full-band signal is itself loud, so quiet-but-real audio
    # keeps the plain AC-peak verdict. The collapse alone is not
    # enough on long audio: quiet-but-audible content (mean
    # -44dB, peak -40dB) under a loud ultrasonic tone diffs 38dB
    # and failed as "inaudible" (loop-49), while pure out-of-band
    # tones leak at audible-mean <= -49dB -- so long audio also
    # needs the in-band mean at/below -45dB. Short audio (<0.5s)
    # keeps the plain diff: its in-band mean is not diluted by
    # duration, and a 10-20ms ultrasonic burst leaks at -34..-37dB
    # through any FFT window that fits it. Mono fold-down peak is
    # evidence only: antiphase stereo is audible on stereo
    # playback and deliberately not "silence" (loop-7), but the
    # receipt now shows mono_peak_db -91 for it.
    short_audio = (decoded if decoded is not None
                   else est_duration) < 0.5
    out_of_band = (
        audible_mean_db is not None and mean_db is not None
        and math.isfinite(mean_db) and mean_db > -60
        and (not math.isfinite(audible_mean_db)
             or (audible_mean_db < mean_db - 30
                 and (short_audio or audible_mean_db <= -45))))
    evidence["audible_mean_db"] = _jsonable(
        round(audible_mean_db, 2) if audible_mean_db is not None
        and math.isfinite(audible_mean_db) else audible_mean_db)
    evidence["mono_peak_db"] = _jsonable(
        round(mono_peak_db, 2) if mono_peak_db is not None
        and math.isfinite(mono_peak_db) else mono_peak_db)
    # -inf/-91 here is dual mono (see diff branch); null when
    # not stereo.
    evidence["channel_difference_peak_db"] = _jsonable(
        round(diff_peak_db, 2) if diff_peak_db is not None
        and math.isfinite(diff_peak_db) else diff_peak_db)
    evidence["sustained_ac_mean_db"] = _jsonable(
        round(sustained_ac_db, 2) if sustained_ac_db is not None
        and math.isfinite(sustained_ac_db) else sustained_ac_db)
    # DC-only (loop-203, see mid branch): dominance near 1
    # with no sustained AC in the middle is an offset, not
    # sound, however the codec's priming step measured.
    # Loop-244: dominance is the least-dominated loud channel,
    # not the max -- DC in one channel beside a quiet audible
    # tone in another (sustained AC -52 dB, tone peak -46 dB)
    # failed not_silent as DC-only. The -50 dB sustained line
    # itself stays: Vorbis-encoded pure DC sustains at -51.2 dB
    # and must keep failing, so the channel rule, not a looser
    # threshold, separates the two.
    dc_dominance_min = stats["dc_dominance_min"] if stats else None
    evidence["dc_dominance_min"] = (
        round(dc_dominance_min, 4)
        if dc_dominance_min is not None else None)
    dc_only = (
        dc_dominance_min is not None and dc_dominance_min > 0.9
        and sustained_ac_db is not None
        and sustained_ac_db <= -50
        and mean_db is not None and math.isfinite(mean_db)
        and mean_db > -60)
    out_of_band = out_of_band or dc_only
    if ac_peak is not None:
        # AC peak catches abrupt DC; dominance+LUFS catches a
        # faded-in offset (extremes span, but no audible energy).
        # LFE-only / short audio have dominance ~0, so their
        # LUFS -inf does not make them "silent".
        silent = ac_peak <= -60 or (
            dc_dominance_min is not None
            and dc_dominance_min > 0.9
            and lufs is not None and lufs <= -60)
    else:  # no astats (very old ffmpeg): peak/LUFS as before
        silent = ((peak_db is not None and peak_db <= -60)
                  or (lufs is not None and lufs <= -60))
    silent = silent or out_of_band
    evidence["silent"] = silent
    if check.get("not_silent", True) and silent:
        if out_of_band:
            failures.append(
                f"audio is inaudible: energy is outside the "
                f"15Hz-17kHz audible band (full-band mean "
                f"{mean_db} dB, audible-band mean "
                f"{evidence['audible_mean_db']} dB; ultrasonic/"
                f"infrasonic content is not sound)")
        else:
            failures.append(
                f"audio is silent: AC peak "
                f"{evidence['ac_peak_db'] if ac_peak is not None else 'unknown'}"
                f" dB, peak {peak_db} dB, "
                f"integrated {lufs} LUFS, DC offset "
                f"{evidence['dc_offset']} (want audible sound, AC peak "
                f"> -60 dB; DC offset alone is not sound)")
    # LUFS -inf is not always quiet: loudnorm gates audio shorter
    # than its 400ms block and excludes the LFE channel, so a loud
    # 0.2s sting (mean -9dB) reads -inf. That failed min_lufs as
    # "too quiet" and, worse, PASSED max_lufs -10 unmeasured
    # (loop-49). When the signal itself is loud, both bounds fail
    # as unmeasurable; genuinely quiet -inf (silence) still passes
    # a max bound. Mean volume within 4dB of the bound is the
    # "could plausibly exceed it" line (K-weighting moves a sine's
    # LUFS ~1dB from its mean, HF content up to ~4dB).
    # Loop-113: the mean must be the WORST channel's, not the
    # overall mean silent channels dilute -- a full-scale tone
    # living only in channel 9/16 read overall mean -12.6/-15.1
    # dB and PASSED max_lufs -5 at -inf LUFS, because loudnorm
    # weights only the first 5.1 channel positions (measured:
    # solo channels 0,1,2,4,5 count, 3 and 6+ read -inf). Past
    # 8 channels there is no standard layout for that weighting
    # to be the definition, so loud content in the ignored
    # positions (index >= 6) makes a passing LUFS bound
    # unmeasurable instead of proven; silent/quiet ignored
    # channels leave the measurement standing. (7.1 rear/LFE
    # exclusion at <=8 channels is the BS.1770 definition and
    # stands; true peak still sees every channel.)
    worst_mean_db = max(
        [v for v in [mean_db] + channel_mean_db
         if v is not None and math.isfinite(v)], default=None)
    ignored_mean_db = None
    if evidence["channels"] > 8:
        ignored = [v for v in channel_mean_db[6:]
                   if v is not None and math.isfinite(v)]
        ignored_mean_db = max(ignored) if ignored else None
        evidence["loudnorm_ignored_channel_mean_db"] = (
            round(ignored_mean_db, 2)
            if ignored_mean_db is not None else None)
    # Past 64 channels there are no per-channel branches, so an
    # ignored channel's mean is unmeasured (loop-178). Its
    # upper bound is the overall mean plus 10*log10(channels)
    # (all energy in one channel); if even that cannot reach
    # the bound, the LUFS verdict stands, else it is
    # unmeasurable rather than proven.
    unmeasured_upper_db = None
    if evidence["channels"] > 64 and mean_db is not None \
            and math.isfinite(mean_db):
        unmeasured_upper_db = mean_db + 10 * math.log10(
            evidence["channels"])
        evidence["unmeasured_channel_mean_upper_db"] = round(
            unmeasured_upper_db, 2)
    if unmeasured_upper_db is not None:
        ignored_mean_db = unmeasured_upper_db \
            if ignored_mean_db is None else max(
                ignored_mean_db, unmeasured_upper_db)
    lufs_unmeasured_loud = (
        lufs is not None and not math.isfinite(lufs)
        and worst_mean_db is not None and worst_mean_db > -60)
    # Out-of-band padding (loop-203): quiet audible content
    # (audible mean -38 dB) under a 19kHz tone measured LUFS
    # -14.6 and PASSED min_lufs -16/max_lufs -12 -- K-weighting
    # counts the ultrasonic energy a viewer cannot hear, so
    # the bound proved loudness nobody hears. When the
    # full-band mean collapses >15 dB into the audible band
    # (legit bright/bass content diffs <14 dB, a 17kHz tone
    # ~11), min_lufs must be provable from the audible band
    # alone: audible mean + 4 dB is a generous upper bound on
    # audible LUFS. max_lufs needs no guard: padding only
    # inflates LUFS, so a passing max already bounds the
    # audible part.
    lufs_padded = (
        mean_db is not None and audible_mean_db is not None
        and math.isfinite(mean_db) and mean_db > -60
        and (not math.isfinite(audible_mean_db)
             or mean_db - audible_mean_db > 15))
    if check.get("min_lufs") is not None:
        if lufs_padded and (
                not math.isfinite(audible_mean_db)
                or audible_mean_db + 4 < check["min_lufs"]):
            failures.append(
                f"integrated loudness {lufs} LUFS is padded by "
                f"out-of-band energy (full-band mean {mean_db} "
                f"dB, audible-band mean "
                f"{evidence['audible_mean_db']} dB), so "
                f"min_lufs {check['min_lufs']} cannot be proven "
                f"for the sound a viewer hears")
        elif lufs is None or lufs < check["min_lufs"]:
            if lufs_unmeasured_loud or (
                    ignored_mean_db is not None
                    and ignored_mean_db > check["min_lufs"] - 4):
                failures.append(
                    f"integrated loudness unmeasurable (loudnorm "
                    f"gates short audio, excludes LFE, and does "
                    f"not weight channels past the first 5.1 "
                    f"positions; worst-channel mean volume "
                    f"{worst_mean_db} dB), so "
                    f"min_lufs {check['min_lufs']} cannot be proven")
            else:
                failures.append(
                    f"integrated loudness {lufs} LUFS < min_lufs "
                    f"{check['min_lufs']} (too quiet)")
    if check.get("max_lufs") is not None:
        if lufs is not None and lufs > check["max_lufs"]:
            failures.append(f"integrated loudness {lufs} LUFS > max_lufs "
                            f"{check['max_lufs']} (too loud)")
        elif lufs is None and not (
                unmeasured_upper_db is not None
                and unmeasured_upper_db <= check["max_lufs"] - 4):
            # No loudnorm measurement at all (past 64 channels
            # ffmpeg cannot negotiate a layout, loop-178): the
            # bound is unmeasurable unless the unmeasured-
            # channel upper bound already proves it quiet.
            failures.append(
                f"integrated loudness unmeasurable (no loudnorm "
                f"measurement; worst-channel mean volume "
                f"{worst_mean_db} dB), so max_lufs "
                f"{check['max_lufs']} cannot be proven")
        elif (lufs_unmeasured_loud
                and worst_mean_db > check["max_lufs"] - 4) or (
                ignored_mean_db is not None
                and ignored_mean_db > check["max_lufs"] - 4):
            failures.append(
                f"integrated loudness unmeasurable (loudnorm "
                f"gates short audio, excludes LFE, and does "
                f"not weight channels past the first 5.1 "
                f"positions; worst-channel mean volume "
                f"{worst_mean_db} dB), so max_lufs "
                f"{check['max_lufs']} cannot be proven")
    if check.get("max_true_peak_db") is not None:
        if true_peak is None or math.isnan(true_peak) or \
                true_peak > check["max_true_peak_db"]:
            failures.append(
                f"true peak {_jsonable(true_peak)} dBTP > "
                f"max_true_peak_db {check['max_true_peak_db']} "
                f"(inter-sample overs will clip on playback/encode)")
    if check.get("max_dc_offset") is not None:
        if dc_offset is None or dc_offset > check["max_dc_offset"]:
            failures.append(
                f"DC offset {evidence['dc_offset']} > max_dc_offset "
                f"{check['max_dc_offset']} (wasted headroom, clicks "
                f"on edit/playback)")
    if check.get("max_clipped_ratio") is not None:
        if evidence["channels"] > 64:
            failures.append(
                f"clipped ratio unmeasurable past 64 channels "
                f"({evidence['channels']} channels; the overall "
                f"histogram dilutes a clipped channel), so "
                f"max_clipped_ratio {check['max_clipped_ratio']} "
                f"cannot be proven")
        elif clipped_ratio is None or \
                clipped_ratio > check["max_clipped_ratio"]:
            failures.append(
                f"clipped/flat-top ratio "
                f"{evidence['clipped_ratio']} > "
                f"max_clipped_ratio {check['max_clipped_ratio']} "
                f"(worst-channel fraction of samples in the top "
                f"1 dB bucket, the peak-bucket excess over a "
                f"pure sine's ~0.30 share, or the per-block "
                f"pinned-at-peak excess; hard clipping pins it "
                f"near 0.7-1.0 at any level, a pure sine ~0)")
    if taste_future is not None:
        try:
            failures += taste_future.result()
        finally:
            taste_pool.shutdown()
        evidence.update(taste_evidence)
    return evidence, failures


# Measurable proxies for "forced SFX" (charge-up/finale sounds with
# nothing happening on screen, wall-to-wall effects). These are NOT
# taste: each is an opt-in numeric bound the claim author chooses.
# See research/swarm-fix-2-sfx.md for calibration and limits.
_AUDIO_TASTE_FIELDS = ("max_events_per_second", "min_silence_ratio",
                       "max_silence_ratio", "max_end_spike_db",
                       "max_tail_slope_db_per_second",
                       "min_motion_correlation")


# Frequency bands for the spectral onset leg (Hz, lo inclusive).
# Roughly log-spaced: traffic/wind beds live in the bottom two,
# bells/voices in the middle, birdsong/crickets/clicks at the top.
_ONSET_BANDS_HZ = ((0, 150), (150, 400), (400, 1000), (1000, 2000),
                   (2000, 3500), (3500, 6000), (6000, None))


def _band_filter_graph(stream_index=0, channels=1):
    """ffmpeg graph: per-channel full-range + onset-band channels.

    Each band is lowpass/highpass biquads cascaded twice
    (~24 dB/octave) so a chirp stays in its own band instead of
    leaking into neighbours and defeating the per-band refractory.
    amerge interleaves the branches in order: the first `channels`
    outputs are the source channels extracted one by one, then one
    channel per _ONSET_BANDS_HZ band for each of the first eight
    source channels (band-major per source: source 0's bands, then
    source 1's, ...). Windows take the max RMS across channels.

    Extracting channels instead of downmixing to mono matters:
    a mono downmix cancels antiphase stereo to digital silence
    (silence_ratio 1.0 on loud audio) and drops the LFE channel
    of 5.1 entirely. Max-across-channels keeps the level honest
    for mono, stereo, and 5.1 alike. Up to 64 source channels
    are extracted (loop-84: the old 8 cap made an event living
    only in channel 16 read silence_ratio 1.0; loop-178: the
    32 cap did the same to channel 40/64 -- events 0,
    silence_ratio 1.0 on loud audio -- so broadband now covers
    64, with band sources shrinking as amerge's 64-input limit
    binds, and taste bounds past 64 channels fail as
    unmeasurable). Bands come from
    the first eight channels (loop-149): with bands only from
    L/R, a bell train living in the 5.1 center or a surround
    channel over an L/R bed counted 1 onset (the bed starting)
    instead of 5 -- the broadband max-across-channels leg
    cannot see an event quieter than the bed in another
    channel, and the spectral leg never looked at its channel.
    Eight covers 5.1/7.1 whole; past that an event over a bed
    in channels 9+ can still hide from the spectral leg (the
    broadband leg and silence ratio still see every channel
    up to 64; at 58-64 channels no band sources fit amerge and
    the spectral leg is absent). Stereo/mono graphs are
    unchanged.

    The decode runs at 32kHz (loop-113): at the old 16kHz the
    resampler removed everything above ~8kHz before measuring,
    so 12-15kHz bells/crickets/glass read silence_ratio 1.0,
    zero onsets, and no ending spike, while not_silent/LUFS at
    full rate called the same file loud. 32kHz keeps content
    to ~16kHz, matching the audible band not_silent judges;
    ultrasonic content still reads as the silence it is.

    The full-range branches carry a 20Hz highpass cascade
    (3 biquads, as in the audible-band leg; loop-84): taste
    windows measure audible sound, so pure DC and 5Hz subsonic
    -- silence to not_silent -- no longer read silence_ratio
    0.0 with per-second -6/-4 dB. 40Hz bass loses <1dB, 30Hz
    ~2.4dB; a DC step's filter transient still clicks once.
    The band branches stay unfiltered: highpassing them
    changed band-0 statistics enough to fire a phantom on a
    gusting-wind bed control (steadier MAD, lower CFAR bar),
    and DC/subsonic in a band is constant/oscillating level
    with no onset contrast."""
    channels = max(1, min(int(channels or 1), 64))
    # amerge takes at most 64 inputs: full-range channels plus
    # 7 bands per source must fit (16 channels -> 6 sources,
    # 32 -> 4, 58-64 -> 0 broadband-only), or the graph fails
    # and taste falls back to first-channel-only broadband.
    band_sources = min(channels, 8, (64 - channels) // 7)
    count = len(_ONSET_BANDS_HZ)
    splits = channels + band_sources * count
    labels = ([f"[x{k}]" for k in range(channels)]
              + [f"[s{src}_{k}]" for src in range(band_sources)
                 for k in range(count)])
    parts = [f"[0:a:{stream_index}]aresample=32000,"
             f"asplit={splits}" + "".join(labels)]
    for k in range(channels):
        parts.append(f"[x{k}]pan=mono|c0=c{k},"
                     "highpass=f=20:poles=2,highpass=f=20:poles=2,"
                     "highpass=f=20:poles=2,"
                     f"aformat=channel_layouts=mono[f{k}]")
    for src in range(band_sources):
        for k, (lo, hi) in enumerate(_ONSET_BANDS_HZ):
            filters = ([f"lowpass=f={hi}"] * 2 if hi else []) + \
                ([f"highpass=f={lo}"] * 2 if lo else [])
            parts.append(f"[s{src}_{k}]pan=mono|c0=c{src},"
                         + ",".join(filters)
                         + f",aformat=channel_layouts=mono[b{src}_{k}]")
    merged = ([f"[f{k}]" for k in range(channels)]
              + [f"[b{src}_{k}]" for src in range(band_sources)
                 for k in range(count)])
    parts.append("".join(merged)
                 + f"amerge=inputs={len(merged)}[aout]")
    return ";".join(parts)


def _rms_db(seg, width):
    rms = math.sqrt(sum(map(mul, seg, seg)) / width) / 32768.0
    return 20 * math.log10(rms) if rms > 0 else -120.0


# Taste decodes (band windows, motion arc) cached per file identity:
# a second audio check on the same file, or a watch iteration on an
# unchanged file, reuses them instead of re-decoding. Copies out, so
# caller mutation cannot poison the cache; failures/timeouts are
# never cached (the wrapper only stores a returned result).
_TASTE_CACHE: dict = {}


def _taste_cached(kind, path, compute):
    key = _file_key(path)
    cache_key = (kind, key) if key is not None else None
    if cache_key is not None:
        with _CACHE_LOCK:
            hit = _TASTE_CACHE.get(cache_key)
        if hit is not None:
            return hit
    result = compute()
    # Bound memory: an hour-long file has 72k windows x 8 channels.
    # Only cache short-form-sized results (<=1000s of windows /
    # motion samples); long files simply re-decode as before.
    # kind is "windows:<stream>:<channels>", never bare "windows":
    # the old equality made size len((windows, bands)) == 2, so the
    # bound below never applied and hour-long window lists (72k x
    # bands) were cached whole.
    size = len(result[0]) if kind.startswith("windows") \
        else len(result)
    if cache_key is not None and size <= 20000:
        with _CACHE_LOCK:
            if len(_TASTE_CACHE) > 64:
                _TASTE_CACHE.clear()
            _TASTE_CACHE[cache_key] = result
    return result


# Taste windows are kept whole (onset math needs random access
# to history), so their count is a memory bound: 50ms windows
# at 10h is 720k windows, ~5M band values in per-window lists
# -- a few hundred MB at the cap. Unbounded, a 100h silence
# WAV (decodes far faster than realtime, inside the claim
# timeout) built gigabytes of per-window lists and OOM-killed
# the VM (loop-203). Past the cap the taste bounds fail as
# unmeasurable instead of taking the process down. (Loop-203
# briefly rode bands in array('d') rows; that broke the
# documented list-per-window form callers compare against,
# and the cap is what bounds memory either way.)
_TASTE_MAX_WINDOWS = 720_000


class _TasteTooLong(ValueError):
    """Taste decode exceeded _TASTE_MAX_WINDOWS windows."""


def _audio_windows_db(ffmpeg, path, timeout, stream_index=0,
                      channels=1):
    windows, bands = _taste_cached(
        f"windows:{stream_index}:{channels}", path,
        lambda: _audio_windows_db_uncached(
            ffmpeg, path, timeout, stream_index, channels))
    return list(windows), ([list(b) for b in bands]
                            if bands is not None else None)


def _audio_windows_db_uncached(ffmpeg, path, timeout, stream_index=0,
                               channels=1):
    """(broadband windows, band windows) RMS dBFS per 50ms window.

    Decodes once at 32kHz, split by ffmpeg into per-channel
    full-range signals plus _ONSET_BANDS_HZ band channels (see
    _band_filter_graph); each window is the max RMS across
    channels, never a mono downmix (antiphase stereo cancels in a
    downmix, 5.1 LFE vanishes from one). Band windows is a list
    per window of one dBFS value per band, or None if the filter
    graph failed (very old ffmpeg, odd stream) and only the
    broadband leg is available -- the pre-spectral decode, so
    onset counting still works, just blind over a continuous bed
    again.
    """
    source_channels = max(1, min(int(channels or 1), 64))
    band_sources = min(source_channels, 8,
                       (64 - source_channels) // 7)
    band_count = len(_ONSET_BANDS_HZ)
    channels = source_channels + band_sources * band_count
    width = 1600  # 50ms at 32kHz
    per_channel, returncode = _stream_window_db(
        [ffmpeg, "-hide_banner", "-nostats", "-v", "error", "-i", path,
         "-filter_complex",
         _band_filter_graph(stream_index, source_channels),
         "-map", "[aout]", "-f", "s16le", "-"],
        channels, width, timeout)
    if returncode == 0 and per_channel and per_channel[0]:
        count = len(per_channel[0])
        windows = [max(per_channel[k][i]
                       for k in range(source_channels))
                   for i in range(count)]
        # 58-64 channels: no band sources fit amerge (loop-178),
        # broadband only -- bands None, like the fallback below.
        bands = ([[max(per_channel[source_channels
                                   + src * band_count + k][i]
                       for src in range(band_sources))
                   for k in range(band_count)]
                  for i in range(count)]
                 if band_sources else None)
        return windows, bands
    # Fallback: broadband-only decode at 32kHz, first channel only
    # (a mono downmix would cancel antiphase stereo to silence).
    per_channel, _ = _stream_window_db(
        [ffmpeg, "-hide_banner", "-nostats", "-v", "error", "-i", path,
         "-map", f"0:a:{stream_index}", "-af",
         "pan=mono|c0=c0,highpass=f=20:poles=2,"
         "highpass=f=20:poles=2,highpass=f=20:poles=2",
         "-ar", "32000", "-f", "s16le", "-"],
        1, 1600, timeout)  # 50ms at 32kHz
    return (list(per_channel[0]) if per_channel else []), None


def _stream_window_db(cmd, channels, width, timeout):
    """(per-channel window RMS dB lists, returncode), streamed.

    Reads one 50ms window at a time instead of capture_output on
    the whole decode: the band graph emits many channels at
    32kHz, so an hour of stereo was gigabytes of raw s16 in RAM
    (plus deinterleaved copies) for a taste bound (loop-49).
    Only the per-window dB values are kept, in array('d') per
    channel (float64, so onset math is bit-identical to the
    list form; a list of Python floats per band channel was the
    memory blowup on long files, loop-203). A timer kills
    ffmpeg at the timeout -- a blocking read has no deadline
    of its own -- and the caller sees the same TimeoutExpired
    as before. Past _TASTE_MAX_WINDOWS windows the decode is
    killed and _TasteTooLong raised: taste bounds on >10h of
    audio are unmeasurable here, not an OOM.
    """
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, env=safe_env())
    timed_out = []
    timer = threading.Timer(
        timeout, lambda: (timed_out.append(True), proc.kill()))
    timer.start()
    per_channel = [array("d") for _ in range(channels)]
    block = width * channels * 2
    too_long = False
    try:
        while True:
            raw = proc.stdout.read(block)
            if len(raw) < block:
                break  # EOF; a partial final window is dropped,
                # exactly as the whole-buffer form dropped it
            if len(per_channel[0]) >= _TASTE_MAX_WINDOWS:
                too_long = True
                proc.kill()
                break
            samples = array("h")
            samples.frombytes(raw)
            if sys.byteorder == "big":  # s16le on a big-endian host
                samples.byteswap()
            for k in range(channels):
                per_channel[k].append(
                    _rms_db(samples[k::channels], width))
    finally:
        timer.cancel()
        proc.stdout.close()
        returncode = proc.wait()
    if timed_out:
        raise subprocess.TimeoutExpired(cmd, timeout)
    if too_long:
        raise _TasteTooLong(
            f"audio exceeds {_TASTE_MAX_WINDOWS // 20}s taste "
            f"window cap")
    return per_channel, returncode


def _median(values):
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2


def _motion_arc(ffmpeg, path, timeout):
    return list(_taste_cached(
        "motion", path,
        lambda: _motion_arc_uncached(ffmpeg, path, timeout)))


def _motion_arc_uncached(ffmpeg, path, timeout):
    """Mean abs frame diff per 0.5s at 64px wide; [] if no video."""
    # The analyze video leg's combined decode computes this exact
    # arc as a graph branch and caches it; reuse that instead of
    # decoding the file again. When run_checks registered that
    # this claim also has a video-score on the file, run the
    # combined decode here (caching the leg for the score check)
    # rather than the plain arc decode. Values are identical
    # either way: same fps/scale/gray chain on the same frames.
    try:
        from ._videofix import analyze as _az
    except Exception:
        _az = None
    if _az is not None:
        arc = _az.cached_motion_arc(path)
        if arc is not None:
            return arc
        if _az.video_both_expected(path):
            arc = _az.combined_motion_arc(path, timeout)
            if arc is not None:
                return arc
    # Fixed 64x64 squash: aspect is lost, motion magnitude survives.
    # Streamed frame by frame (loop-203): capture_output held
    # the whole raw arc -- 8KB/s of runtime, gigabytes on a
    # multi-day file -- plus a sliced copy of every frame.
    # Only the previous frame and the per-sample diffs (8
    # bytes/s in a list of floats) are kept. A timer kills
    # ffmpeg at the timeout, as in _stream_window_db.
    arc_key = _file_key(path)
    cmd = [ffmpeg, "-hide_banner", "-nostats", "-v", "error",
           "-i", path, "-map", "0:v:0",
           "-vf", "fps=2,scale=64:64,format=gray",
           "-f", "rawvideo", "-"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL,
                            env=safe_env())
    timed_out = []
    timer = threading.Timer(
        timeout, lambda: (timed_out.append(True), proc.kill()))
    timer.start()
    size = 64 * 64
    arc = []
    prev = None
    try:
        while True:
            frame = proc.stdout.read(size)
            if len(frame) < size:
                break
            if prev is not None:
                arc.append(sum(map(abs, map(sub, frame, prev)))
                           / size)
            prev = frame
    finally:
        timer.cancel()
        proc.stdout.close()
        proc.wait()
    if timed_out:
        raise subprocess.TimeoutExpired(cmd, timeout)
    if _az is not None and arc:
        # Non-empty only: an empty arc can be a transient decode
        # failure, which must not stick in the shared cache.
        _az.store_motion_arc(path, arc, expected_key=arc_key)
    return arc


def _pearson(xs, ys):
    n = min(len(xs), len(ys))
    if n < 4:
        return None
    xs, ys = xs[:n], ys[:n]
    mx, my = sum(xs) / n, sum(ys) / n
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    den = math.sqrt(sum((x - mx) ** 2 for x in xs)
                    * sum((y - my) ** 2 for y in ys))
    return num / den if den else None


def _ending_spike_db(per_second):
    """(spike, baseline, tail) dB, or (None, None, None).

    Spike = mean energy of the last ~1/7 of seconds minus a body
    baseline. The baseline is the median of the loudest
    max(3, tail_len) AUDIBLE (> -60 dB) body seconds -- roughly
    the 90th-percentile body second at any length, smoothed over
    several seconds so one freak loud second cannot raise it
    (it takes >half the loud set). The old baseline, the median
    audible body second, false-positived on sparse SFX: most
    body seconds are quiet bed/decay between events, so the
    median sits near the bed, and one ordinary event in the
    tail -- same level as every body event -- read as a forced
    finale (junk-09 one-seed: the bee's departure buzz measured
    +6.0 dB over the sparse body median; a synthetic sparse
    track with a -51 dB bed and normal -28 dB event seconds
    measured ~+19 dB). A finale must now beat the level the
    body itself already reached in its loud seconds: a
    sustained ending louder than the body's events, or one
    huge tail hit, still spikes; an ending at the established
    event level does not, however quiet the seconds between
    body events were. Continuous audio is barely affected
    (loud seconds sit ~1 dB over its median).

    Loop-84: trailing silent seconds (<= -60 dB) are trimmed
    first, and the baseline body excludes the last third of
    the audible span. A finale/charge-up ending a few seconds
    before EOF, followed by the silent rest every junk ends
    with, measured spike -93/-110 dB (tail = pure silence)
    and passed any bound; a sustained finale longer than the
    tail also contaminated its own baseline (its early seconds
    were the body's loudest). The ending gesture is judged
    where the sound actually ends, against the level the
    first two thirds reached. Calibration: all 25 junks still
    inside their spike bounds (worst junk-14 -1.5 vs bound 2,
    junk-01 -6.2 vs 6); a normal last event before a silent
    rest stays negative, as before.

    Loop-149: the trim only exposes a finale before SILENCE.
    A sustained finale (or a fade-out finale) followed by a
    quiet-but-audible outro bed (-35..-51 dB seconds) kept the
    tail on the bed and measured spike -24/-21 dB, passing any
    bound -- the outro defeats the trim while the finale sits
    in the unjudged gap between the baseline body (first two
    thirds) and the tail (last seventh). Judging the loudest
    tail-length window anywhere in the last third instead
    false-failed junk-34/35 (+2.85 vs bound 2: a normal loud
    event second at ~70% with ordinary seconds after it), so
    the extra leg is specific to the disguise: when the
    audible span ends with >=2 quiet outro seconds (<= -35
    dB), the loudest tail-length window in the second half
    ending before that outro is also judged, against the
    first half's loud-second baseline (a finale starting
    before the last third must not license itself through
    the baseline). Calibration: all 38 junks' final.mp4
    inside their bounds under the extra leg (worst junk-08
    +0.54 vs bound 2; the leg fires on only 8 of 38, the
    rest end on an event second or a silent rest the trim
    already handles); synthetic gap/fade finales measure
    +22.7/+13.6 dB instead of -24/-21.

    Loop-244: the -35 dB outro line was itself gameable --
    the same finale behind a -34..-30 dB outro bed (or an
    outro at the body's own established level) measured
    spike -5.9..0.0 and PASSed, because the tail sat on the
    outro and the disguise leg never fired. A second leg is
    relative instead of absolute: a tail-length window in
    the second half standing >=6 dB over the first half's
    loud-second baseline, with every audible second after
    it >=10 dB below the window (the finale is the last
    loud gesture; what follows is outro, however loud that
    outro is in absolute terms), is judged at its full
    excess. The >=6 dB floor keeps ordinary event seconds
    (junk-34/35's +2.85) out of this leg -- a finale within
    6 dB of the established level behind a body-level outro
    remains the known established-level limit. Calibration:
    all 65 junks' final.mp4 keep their exact spike values
    (worst junk-08 +0.54 vs bound 2); the synthetic finales
    above measure +19.1 instead of -5.9..0.0."""
    audible = list(per_second or [])
    while audible and audible[-1] <= -60:
        audible.pop()
    if not audible:
        return None, None, None
    tail_len = max(1, len(audible) // 7)
    body_end = len(audible) - max(tail_len, len(audible) // 3)
    body = [d for d in audible[:body_end] if d > -60]
    tail = audible[-tail_len:]
    if not body or not tail:
        return None, None, None
    tail_energy = sum(10 ** (d / 10) for d in tail) / len(tail)
    if tail_energy <= 0:
        return None, None, None
    loud = sorted(body)[-max(3, tail_len):]
    baseline = _median(loud)
    tail_db = 10 * math.log10(tail_energy)
    spike = tail_db - baseline
    # Disguised finale (loop-149, see docstring): quiet audible
    # outro after a loud second-half gesture.
    outro = len(audible)
    while outro > 0 and audible[outro - 1] <= -35:
        outro -= 1
    if len(audible) >= 6:
        first = [d for d in audible[:len(audible) // 2]
                 if d > -60]
        if first:
            first_baseline = _median(
                sorted(first)[-max(3, tail_len):])
            if len(audible) - outro >= 2:
                for start in range(len(audible) // 2,
                                   outro - tail_len + 1):
                    seg = audible[start:start + tail_len]
                    seg_db = 10 * math.log10(
                        sum(10 ** (d / 10) for d in seg)
                        / len(seg))
                    if seg_db - first_baseline > spike:
                        spike = seg_db - first_baseline
                        baseline, tail_db = first_baseline, seg_db
            # Relative-outro finale (loop-244, see docstring).
            # Loop-281: the outro need not drop >=10 dB at once.
            # A finale decaying in a staircase (-9, -14, -19,
            # -24, then body-level -28 seconds) evaded the
            # all-after-10-below rule and measured spike -19
            # (its own seconds also contaminated the main
            # baseline when it started before the last third).
            # A monotonic-ish decay (no rise >0.5 dB) ending
            # >=10 dB below the window, with no second after
            # the first back within 2 dB of it, is the same
            # outro gesture in steps. Calibration: all 73
            # junks keep their exact spike values.
            for start in range(len(audible) // 2,
                               len(audible) - tail_len - 1):
                seg = audible[start:start + tail_len]
                seg_db = 10 * math.log10(
                    sum(10 ** (d / 10) for d in seg) / len(seg))
                after = audible[start + tail_len:]
                staircase = (
                    len(after) >= 2
                    and after[-1] <= seg_db - 10
                    and all(d <= seg_db - 2 for d in after[1:])
                    and all(after[k + 1] <= after[k] + 0.5
                            for k in range(len(after) - 1)))
                if seg_db - first_baseline >= 6 \
                        and len(after) >= 2 \
                        and (all(d <= seg_db - 10 for d in after)
                             or staircase) \
                        and seg_db - first_baseline > spike:
                    spike = seg_db - first_baseline
                    baseline, tail_db = first_baseline, seg_db
    return spike, baseline, tail_db


def _audio_taste_failures(check, path, evidence, timeout,
                          stream_index=0, channels=1,
                          start_offset=0.0):
    """Event density / silence / ending-energy / motion-correlation.

    Onset, broadband leg = 50ms window above -45 dBFS rising
    >=10 dB over the median of the previous 0.5s AND >=2 dB over
    the previous window, 0.2s refractory. The previous-window rise
    stops a decaying thump/bell re-triggering at refractory expiry
    while the median still reflects the silence before it (that
    phantom inflated sparse-SFX counts ~50%).

    Onset, spectral leg = any _ONSET_BANDS_HZ band rising over
    that band's own previous-0.5s median AND >=2 dB over the
    previous window, with a 0.4s refractory per band. Broadband
    alone is blind over a continuous bed: a bell, chirp or
    cricket in a quiet band barely moves total RMS while the
    traffic/wind bed holds the baseline up (junk-03 tiny city:
    6 onsets found of 13 event-tied sounds). In its own band the
    same event stands 15-30 dB over the bed. The per-band
    refractory groups sub-pulses of one call (birdsong chirps,
    cricket pulses) into one onset while letting a different-band
    event through sooner (lamp click 0.4s after birdsong). A
    broadband onset resets every band's refractory, so a decaying
    thump cannot re-fire spectrally. Calibration 2026-12-14:
    junk-01 19 -> 19 (exact, no phantoms), junk-02 5 -> 12 (fold
    rustles/creases, both cloud puffs, landing tap now counted),
    junk-03 6 -> 15 (11 of 13 named sounds; both gradual car
    whooshes still missed -- a 0.8s swell raises its own baseline
    -- plus traffic-bed onsets), lemo-test 37 -> 37, synthetic
    noise/chord beds alone 1 onset (the bed starting), synthetic
    bell/chirp/cricket/click over a low noise bed all found.

    A fixed 8 dB contrast is still blind when the bed itself is
    broadband hiss (junk-08 one egg: frying sizzle fills every
    band, so a bubble pop stands only 5.3-7.0 dB over its band's
    baseline; 7 onsets found of 17 event-tied sounds). But a
    stationary hiss band barely fluctuates -- 50ms RMS MAD
    0.3-0.7 dB above 400 Hz -- so 8 dB is far more contrast than
    the bed's own noise can fake, while a traffic/rumble/rolling
    bed fluctuates by several dB and needs the full margin. The
    contrast bar is therefore CFAR-style, scaled by the band's
    own recent variability: clamp(6 * MAD of the previous 2s of
    band levels, 5, 8) dB, applied only with >=1s of history
    over an audible-in-band bed (baseline >= -65 dBFS); the
    volatile 0-150 Hz band (MAD ~1.8 dB on hiss, crackle ticks
    included) keeps a bar at the 8 dB cap, so bed crackle is
    not counted. The band-level floor likewise drops from -45
    to -55 dBFS over such a bed: a plate set-down over dying
    sizzle peaks at -45..-54 dBFS per band with 12-26 dB of
    contrast, and the broadband >=-45 floor still guarantees
    the window is audible overall. Calibration 2026-12-14
    (cycle 9): junk-01 19 -> 19, junk-02 12 -> 12, junk-03
    15 -> 15 (the 18.6s car whoosh now counted, cricket pulses
    group into one instead of two), junk-04 25 -> 25, junk-05
    12 -> 14 (school swish at 4.6s and the 15.45s bubble blip
    after the snap, both real), junk-06 14 -> 14, junk-07
    5 -> 5, junk-08 7 -> 13 (all five bubble pops + plate
    set-down; knob-off click, both scrapes and the flip whoosh
    still missed -- the scrapes/whoosh are same-spectrum swells
    ~1 dB over the sizzle, indistinguishable from the bed).
    No phantom onsets added on any junk.

    A smooth bed swell still re-fires at refractory expiry: its
    contrast over the lagging 0.5s median stays high while it
    climbs, and higher bands cross later against still-quiet
    baselines, so one gust registers as an onset pair ~0.2s
    apart (junk-11 one kite: 18 onsets for 11 discrete events
    plus 3 bed gestures). A candidate <=0.5s after the previous
    candidate (the baseline window), rising <6 dB over the
    previous window with no
    >2 dB envelope dip since, is a swell continuation, not a
    new event: suppressed (counted in evidence as
    swell_continuations), extending the refractory so a long
    swell counts once; a sharp >=10 dB hit breaks through that
    extended refractory, and one landing <=0.3s after a soft
    swell start with no dip merges into it, retimed to the hit.
    Real close pairs survive: they dip >=3.9 dB between hits or
    rise >=7.4 dB. Calibration 2026-12-14 (cycle 13): junk-11
    18 -> 14 (11 discrete + gust/dip/flutter gestures), junk-03
    15 -> 14, junk-04 25 -> 24, junk-05 14 -> 13 (water fade-in
    counts once), junk-06 14 -> 12; junk-01 19, junk-02 12,
    junk-07 5, junk-08 13, junk-09 19 unchanged.

    Discrete hits over a steady bed were still missed three
    ways (cycle 36): a tonal tick stands only 4.4-4.9 dB over
    its hum band (under the 5 dB CFAR floor) while jumping
    >5 dB in one window; a loud event 1-2s earlier inflates
    the 2s MAD history and pins the bar at 8 dB after the bed
    is steady again; and periodic hits ~0.4s apart (gull
    flaps, chirps) fell inside the 0.45s per-band refractory.
    The floor is now 4 dB for sharp hits only (sub-5 contrast
    needs a >=3.5 dB one-window rise, so a bed creeping up
    still does not count), a demonstrably steady last 1s
    (MAD <=0.65 dB) overrides the contaminated 2s MAD, and
    the per-band refractory is 0.4s. Synthetic bed-only
    controls (21 rolling/sizzle/wind/wash/hum beds) gained
    zero phantoms; trusting a volatile bed's quietest second
    did add gust/crackle phantoms, hence the steadiness gate.
    Calibration on sfx.wav: junk-15 23 -> 26 (floor-marker
    ticks 3/6 -> 6/6), junk-12 14 -> 15 (second gull flap),
    junk-16 14 -> 16 (pole thock + stroke), junk-03 15 -> 18
    (second chirp of each birdsong call, 0.4s after the
    first), junk-06 12 -> 13 (panel whirr); junk-08 13 and
    junk-11 14 unchanged, no other junk moved.
    Counts onsets, not semantic effects (an arpeggio counts per
    note). Loop-178: a slow-attack swell cut off abruptly
    (reversed hit / charge-up gesture) has no onset to count --
    five 0.9s reversed swells counted 1 event where the same
    hits forward counted 5, passing a density bound. An abrupt
    offset (>=25 dB one-window collapse from >=-30 dB, after
    >=0.5s of sustained non-decaying audible sound, with no
    counted onset in the previous 1s) now counts as an event:
    the gesture the onset leg cannot see. A normal hit's decay
    is gradual and its onset suppresses the offset anyway;
    calibration: junk-01 19, junk-03 18, junk-08 13, junk-11
    14, junk-25 27, junk-30 20 unchanged, reversed swells
    1 -> 5. (Those counts are sfx.wav; junk-30's final.mp4
    reads 21 -- the AAC encode lifts the real 13.2s footstep
    out of swell suppression, matching its README's 21 onsets.
    Settled loop-217: neither count drifted, the files differ;
    both are pinned exact in test_loop217_video.) The cut
    counts only when the gesture had no counted attack: a
    sustained tone whose interior attack was counted is one
    onset however abruptly it stops (its release is not a
    second event), while a slow-attack swell or a bed already
    sounding at the file boundary -- no observed attack --
    counts its cut. End spike = mean
    energy of the last ~1/7 of seconds
    vs the body's loud-second baseline (see _ending_spike_db:
    median of the loudest max(3, tail_len) audible body seconds,
    so a normal event ending a sparse track is not a forced
    finale just because the seconds between body events were
    quiet). Tail slope = dB/sec linear fit over the last
    quarter's seconds.
    """
    if channels and int(channels) > 64:
        # Windows measure the first 64 channels (loop-178); an
        # event living past them is invisible, so taste bounds
        # are unmeasurable rather than proven by first-64 data.
        return [f"audio taste bounds unmeasurable past 64 "
                f"channels ({channels} channels; taste windows "
                f"measure the first 64), so event/silence/ending "
                f"bounds cannot be proven"]
    ffmpeg = safe_which("ffmpeg")
    # Motion arc is a full video decode, independent of the audio
    # windows decode; start it now instead of after all the onset
    # math. Same values/failures, joined where the sequential form
    # computed it (and discarded on the early returns below).
    motion_pool = motion_future = None
    if check.get("min_motion_correlation") is not None:
        motion_pool = ThreadPoolExecutor(max_workers=1)
        motion_future = motion_pool.submit(_motion_arc, ffmpeg, path,
                                           timeout)

    def _discard_motion():
        if motion_future is not None:
            try:
                motion_future.result()
            except Exception:
                pass
            motion_pool.shutdown()

    try:
        windows, bands = _audio_windows_db(
            ffmpeg, path, timeout, stream_index, channels)
    except subprocess.TimeoutExpired:
        _discard_motion()
        return [f"audio taste analysis timed out after {timeout}s"]
    except _TasteTooLong:
        _discard_motion()
        return [f"audio taste bounds unmeasurable past "
                f"{_TASTE_MAX_WINDOWS // 20}s of audio (taste "
                f"windows are kept whole; split the file or "
                f"drop the taste bounds)"]
    if start_offset and windows:
        # The raw decode drops a leading container offset (audio
        # starting at t=5 decoded as if at t=0: silence_ratio 0,
        # events at 0, motion correlation shifted by the offset).
        # Prepend the missing silence so windows sit on the
        # container timeline (loop-49).
        lead = int(round(start_offset / 0.05))
        if lead:
            windows = [-120.0] * lead + windows
            if bands is not None:
                bands = ([[-120.0] * len(_ONSET_BANDS_HZ)] * lead
                         + bands)
    if len(windows) < 20:
        _discard_motion()
        return ["audio too short (<1s) for event/ending analysis"]
    duration = len(windows) * 0.05
    silence_ratio = sum(1 for d in windows if d < -45) / len(windows)
    events, last = [], -10
    spectral_events = 0
    swell_continuations = 0
    # last = refractory anchor (counted onset or suppressed swell
    # continuation); counted/chain track the last counted onset
    # and the last onset candidate of either kind, for the
    # bed-swell grouping below.
    counted, chain = -10, -99
    counted_sharp, counted_spectral = 0.0, False
    band_last = [-99] * len(_ONSET_BANDS_HZ)
    band_last_level = [-120.0] * len(_ONSET_BANDS_HZ)
    # Sustained same-band tick trains (loop-281, see the
    # per-band refractory below): first/last dense candidate
    # of the current run, per band.
    band_train_first = [None] * len(_ONSET_BANDS_HZ)
    band_train_last = [-99] * len(_ONSET_BANDS_HZ)
    for i, level in enumerate(windows):
        if i - last < 4 and i - counted < 2:
            continue  # 0.2s refractory (dense-hit exception below)
        prev = windows[max(0, i - 10):i] or [-120.0]
        broadband = (level >= -45
                     and level - _median(prev) >= 10
                     and (i == 0 or level >= windows[i - 1] + 2))
        fired_bands = []
        # Broadband floor too: band filters ring after an abrupt
        # offset, so a sustained tone's END can show a band level
        # above -45 in a window whose total RMS is silence. An
        # onset window must be audible overall, not just in a
        # ringing filter. Loop-84: the broadband highpass cascade
        # rings louder at an offset (tone end window -35 dB
        # after -9 dB, band 0 up 9 dB), so the floor alone no
        # longer blocks it; a >15 dB one-window broadband
        # collapse is an offset transient, not a spectral onset
        # (a real event over a bed holds or raises the level).
        if (not broadband and bands is not None and i >= 2
                and level >= -45
                and level >= windows[i - 1] - 15):
            for k, band_level in enumerate(bands[i]):
                if band_level < -55:
                    continue  # too quiet in band
                baseline = _median([bands[j][k] for j in
                                    range(max(0, i - 10), i)])
                # Over an audible-in-band bed the floor is -55
                # (plate set-down over dying sizzle); over silence
                # it stays -45, so a quiet band wiggle during a
                # loud elsewhere sound is not an onset.
                if band_level < -45 and baseline < -65:
                    continue
                contrast = band_level - baseline
                rise = band_level - bands[i - 1][k]
                if contrast < 4 or rise < 2:
                    continue
                if contrast < 5 and rise < 3.5:
                    # Sub-5 dB contrast only counts as a sharp
                    # discrete hit (tonal tick over a steady hum
                    # jumps >5 dB in one window); a bed excursion
                    # creeping to 4 dB is the bed, not an event.
                    continue
                if contrast < 8:
                    # CFAR bar: scale by the band's own recent
                    # variability (see docstring). Only computed
                    # for 4-8 dB candidates, which are rare, so
                    # the MAD sort costs nothing on plain audio.
                    # A loud event 1-2s ago (door clunk, bed
                    # restart swell) inflates the 2s MAD and pins
                    # the bar at 8 dB long after the bed is steady
                    # again, hiding ticks the steady bed itself
                    # could never fake (junk-15: 2s MAD 1.7-2.6,
                    # 1s MAD 0.3-0.6 at the missed ticks). So when
                    # the last 1s is demonstrably steady (MAD
                    # <=0.65 dB, like a hiss/hum band), trust it
                    # over the contaminated 2s; a volatile recent
                    # bed (rolling/wind low bands, MAD >0.65)
                    # keeps the 2s bar -- trusting its quietest
                    # second let normal gust/crackle excursions
                    # fire as phantoms in synthetic bed controls.
                    history = [bands[j][k] for j in
                               range(max(0, i - 40), i)]
                    if len(history) < 20 or baseline < -65:
                        continue  # no bed history: keep the 8 dB bar
                    recent = history[-20:]
                    mad_recent = _median(
                        [abs(v - _median(recent)) for v in recent])
                    mad = _median([abs(v - _median(history))
                                   for v in history])
                    if mad_recent <= 0.65:
                        mad = min(mad, mad_recent)
                    if contrast < max(4.0, min(8.0, 6.0 * mad)):
                        continue
                if i - band_last[k] < 8:
                    # 0.4s per-band refractory (loop-281):
                    # same-band ticks every 0.25s over a bed
                    # counted exactly half (2.0/s at a true
                    # 4/s, PASSing a 2.5 bound) while
                    # alternating-pitch ticks and the same
                    # ticks without the bed counted in full.
                    # But birdsong/cricket sub-pulses dip and
                    # jump just as sharply (junk-03 gained 7
                    # phantom onsets and broke its own claim
                    # when every dense candidate counted), so
                    # grouping stands until the train proves
                    # sustained: dense candidates (rise >=6 dB
                    # after a >=6 dB band-envelope dip below
                    # the fired level) recurring with <=0.5s
                    # gaps for >=4s are a wall-to-wall tick
                    # train, not a call's sub-pulses, and
                    # count from then on. Junk-03's cricket
                    # burst spans 2.4s and stays grouped.
                    dense = (
                        i - band_last[k] >= 2
                        and rise >= 6
                        and min(bands[j][k] for j in range(
                            band_last[k] + 1, i))
                        <= band_last_level[k] - 6)
                    if not dense:
                        continue
                    if band_train_first[k] is None \
                            or i - band_train_last[k] > 10:
                        band_train_first[k] = i
                    band_train_last[k] = i
                    if i - band_train_first[k] < 80:
                        continue
                fired_bands.append(k)
        if not (broadband or fired_bands):
            continue
        # Sharpness = rise over the previous window in the leg
        # that fired. A discrete hit jumps; a bed swell still
        # climbing at refractory expiry creeps.
        sharp = (level - windows[i - 1] if broadband and i
                 else max((bands[i][k] - bands[i - 1][k]
                           for k in fired_bands), default=99.0))
        if i - last < 4 and sharp < 10:
            # Inside a refractory extended by a suppressed swell
            # continuation (below): only a sharp hit breaks
            # through, so a click over a swelling bed is not
            # hidden by the grouping that swallows the swell.
            # Dense-hit exception (loop-84): the plain 0.2s
            # refractory halved a 0.15s-spaced hit train (34 hits
            # counted 17, passing max_events_per_second 3 at a
            # true 5.7/s). A broadband hit >=0.1s after the last
            # counted onset, rising >=6 dB in one window after
            # the envelope dipped >=6 dB below that onset, is a
            # discrete second hit, not a decay re-trigger (a
            # decaying thump/bell neither dips then rises nor
            # jumps 6 dB). Spectral candidates have their own
            # dense-hit exception in the per-band refractory
            # above (loop-281); band ringing neither dips nor
            # jumps enough to use it.
            dense_hit = (
                broadband and events and i - counted >= 2
                and sharp >= 6
                and min(windows[counted + 1:i]
                        or [windows[counted]])
                <= windows[counted] - 6)
            if not dense_hit:
                continue

        def _no_dip(since):
            # Envelope never fell >2 dB below the level at
            # `since`: one continuous gesture, not two events
            # with a decay between them.
            return min(windows[since:i]) >= windows[since] - 2.0

        if (events and i - chain <= 10 and sharp < 6
                and _no_dip(chain)):
            # Bed-swell continuation: a smooth wind/flutter/water
            # swell keeps contrast over the lagging 0.5s median
            # baseline, so it re-fires at refractory expiry --
            # and again in the next band up, whose baseline is
            # still pre-swell quiet -- registering one gust as
            # an onset pair ~0.2s apart (junk-11: gust
            # 2.95+3.15, dip 13.4+13.6, descent flutter
            # 19.3+19.55; junk-05's water fade-in 0.15+0.35 was
            # the same phantom). The second of the pair rises
            # <=4.2 dB over the previous window with a monotonic
            # envelope; real close pairs either dip >=3.9 dB
            # between hits (decay) or rise >=7.4 dB (the hit
            # itself). Suppress the continuation and extend the
            # refractory/chain so a long swell counts once, not
            # once per refractory expiry; sharp hits still break
            # through above. A soft second hit <6 dB over the
            # previous window within 0.5s, with no envelope dip,
            # is acoustically the same gesture -- the per-band
            # refractory already groups same-band sub-pulses
            # for longer (0.4s).
            swell_continuations += 1
            chain = last = i
            if not broadband:
                for k in fired_bands:
                    band_last[k] = i
                    band_last_level[k] = bands[i][k]
            continue
        if (events and i - counted <= 6 and sharp >= 10
                and counted_sharp < 10 and _no_dip(counted)):
            # Sharp hit landing <=0.3s after a soft swell start
            # with no dip between (junk-11 flutter ramp 21.0s
            # into the descent flap 21.2s): one gesture, counted
            # once and retimed to the hit. A previous SHARP hit
            # is never merged away, and a dipping envelope
            # (two decaying hits) keeps both.
            events[-1] = round(i * 0.05, 2)
            if counted_spectral and broadband:
                spectral_events -= 1
            elif not counted_spectral and not broadband:
                spectral_events += 1
        else:
            events.append(round(i * 0.05, 2))
            if not broadband:
                spectral_events += 1
        last = chain = counted = i
        counted_sharp, counted_spectral = sharp, not broadband
        if broadband:
            band_last = [i] * len(band_last)
            if bands is not None:
                band_last_level = [bands[i][k] for k in
                                   range(len(band_last))]
        else:
            for k in fired_bands:
                band_last[k] = i
                band_last_level[k] = bands[i][k]
    # Abrupt-offset events (loop-178, see docstring): a
    # slow-attack swell cut off sharply has no onset; count
    # the cut when no onset in the previous 1s already
    # accounts for the gesture.
    offset_events = 0
    last_offset = -99
    # Audible-segment starts (first window >-45 after a
    # quieter one), for the segment-attack suppression below.
    segment_starts = [j for j, d in enumerate(windows)
                      if d > -45
                      and (j == 0 or windows[j - 1] <= -45)]
    onset_at = [round(t / 0.05) for t in events]
    for i in range(11, len(windows)):
        if windows[i - 1] < -30 or windows[i - 1] - windows[i] < 25 \
                or windows[i - 11] <= -45 \
                or windows[i - 1] < windows[i - 11] - 2 \
                or i - last_offset < 8:
            continue
        when = round(i * 0.05, 2)
        # Strictly inside the previous 1s: a periodic swell's
        # cut exactly 1.0s after the previous cut is a new
        # gesture, not the same one (loop-178 calibration).
        if any(when - 1.0 + 0.001 < t <= when for t in events):
            continue
        # A cut ending a segment whose start was a counted
        # interior attack is that note/bed ending, not a new
        # gesture: a sustained tone 1-4s is one onset however
        # abruptly it stops (loop-2/5 pins; loop-178's offset
        # leg broke them by counting the release too). The
        # offset leg is for gestures with no counted attack --
        # a slow-attack swell, or a bed already sounding at
        # the file boundary (segment start 0: no preceding
        # window shows an attack, so the cut still counts,
        # loop-178 gated-bed pin). An onset within 0.5s of
        # the segment start is its attack (a soft swell
        # crosses -45 a few windows before its onset fires);
        # a later onset over the bed does not account for the
        # bed's own cut.
        seg = bisect.bisect_right(segment_starts, i - 1) - 1
        if seg >= 0 and segment_starts[seg] > 0:
            start = segment_starts[seg]
            pos = bisect.bisect_left(onset_at, start)
            if pos < len(onset_at) and onset_at[pos] <= start + 10:
                continue
        events.append(when)
        offset_events += 1
        last_offset = i
    if offset_events:
        events.sort()
    per_second = []
    for i in range(0, len(windows) - 19, 20):
        energy = sum(10 ** (d / 10) for d in windows[i:i + 20]) / 20
        per_second.append(10 * math.log10(energy) if energy > 0
                          else -120.0)
    end_spike, spike_baseline, spike_tail = _ending_spike_db(
        per_second)
    def _slope_fit(values):
        if len(values) < 2:
            return None
        xs = list(range(len(values)))
        mx = sum(xs) / len(xs)
        my = sum(values) / len(values)
        denom = sum((x - mx) ** 2 for x in xs)
        return (sum((x - mx) * (y - my)
                    for x, y in zip(xs, values)) / denom
                if denom else None)

    slope = _slope_fit(
        per_second[int(len(per_second) * 0.75):] or per_second)
    # Loop-84: a charge-up swell that ends before a silent rest
    # read slope -19.9 dB/s over the file's last quarter (the
    # quarter was mostly the silence after it). Also fit the
    # last quarter of the AUDIBLE span, but only when that
    # quarter is continuous sound (>=75% of seconds above
    # -45 dB): a swell is continuous, while a sparse quarter's
    # dB fit measures blip placement against -120 placeholders
    # (junk-06 sparse ending fits +1.8, junk-10 +0.56, both
    # over their 0.5 bound; their audible quarters are sparse,
    # so the file-quarter slope stands). Seconds are floored
    # at -60 so one quiet second cannot dominate the fit.
    # Calibration: all 25 junks inside their slope bounds
    # (worst junk-11 +0.41 vs 0.5).
    audible_span = list(per_second)
    while audible_span and audible_span[-1] <= -60:
        audible_span.pop()
    audible_quarter = audible_span[
        int(len(audible_span) * 0.75):] or audible_span
    if len(audible_quarter) >= 3 and sum(
            1 for d in audible_quarter if d > -45) \
            >= 0.75 * len(audible_quarter):
        audible_slope = _slope_fit(
            [max(d, -60.0) for d in audible_quarter])
        if audible_slope is not None:
            slope = audible_slope if slope is None else max(
                slope, audible_slope)
    # Loop-244: the audible-span trim only exposes a charge-up
    # before SILENCE. The same swell followed by a quiet-but-
    # audible outro (-50..-28 dB seconds) kept the outro inside
    # the fitted quarter and read slope -7.9..-3.1, PASSing any
    # slope bound while the end-spike leg (when the claim sets
    # one) caught the finale -- each bound must catch its own
    # gesture. Trimming the quarter at a quiet outro instead
    # false-fails junks (their last event rises out of sparse
    # seconds: junk-10 fits +6.2), so the extra leg is specific
    # to the disguise, like the spike leg: a continuous 4-second
    # rise in the second half (every second > -55 dB, no dip
    # > 2 dB, total rise >= 4 dB) after which every remaining
    # audible second sits >= 10 dB below the rise's peak, with
    # >= 2 outro seconds, is a charge-up ending in an outro;
    # its own fit is judged. Event-tied crescendos in the junks
    # either dip, end at the established level with ordinary
    # seconds after them, or sit mid-file with loud seconds
    # following -- none fires. Calibration: all 65 junks keep
    # their exact slope values (worst junk-11 +0.46 vs 0.5);
    # synthetic charge-up-plus-outro measures +8.5 instead of
    # -7.9..-3.1 at every outro level probed.
    # Loop-281: two disguises of the same leg. A charge-up
    # decaying in a staircase outro (-12 peak, then -14/-19/
    # -24/body-level seconds) evaded the all-after-10-below
    # rule (slope -2.2, PASS); and a rise with one <=6 dB dip
    # second (-32/-36/-20/-9) evaded the no-dip rule (slope
    # -3.8, PASS, though the spike leg caught it -- each bound
    # must catch its own gesture). The staircase form needs
    # the peak >=6 dB over the first half's loud-second
    # baseline (like the spike leg): without it, ordinary
    # event rises at the established level followed by a
    # decaying bed (junk-19/55/56) fit +3.4..+4.2. With it,
    # and with the dip allowance, all 73 junks keep their
    # exact slope values; the synthetic charge-ups measure
    # +4.9 (staircase) and +8.5 (dip).
    first_half = [d for d in audible_span[:len(audible_span) // 2]
                  if d > -60]
    slope_baseline = (
        _median(sorted(first_half)[
            -max(3, max(1, len(audible_span) // 7)):])
        if first_half else None)
    for end in range(len(audible_span) // 2,
                     len(audible_span) - 2):
        seg = audible_span[end - 3:end + 1]
        after = audible_span[end + 1:]
        if len(seg) < 4 or len(after) < 2 \
                or any(d <= -55 for d in seg) \
                or seg[-1] - seg[0] < 4 \
                or any(seg[k + 1] < seg[k] - 6
                       for k in range(3)):
            continue
        staircase = (
            slope_baseline is not None
            and seg[-1] >= slope_baseline + 6
            and after[-1] <= seg[-1] - 10
            and after[0] <= seg[-1] - 2
            and all(d > -45 for d in after)
            and all(after[k + 1] <= after[k] + 0.5
                    for k in range(len(after) - 1)))
        if not (all(d <= seg[-1] - 10 for d in after)
                or staircase):
            continue
        seg_slope = _slope_fit(seg)
        if seg_slope is not None:
            slope = seg_slope if slope is None else max(
                slope, seg_slope)
    # Edge silence + burst density in the receipt (loop-281):
    # density/silence bounds judge the whole file by design
    # (the junks' trailing rest is intentional, and a span
    # denominator false-fails 24 of 73 junk claims), so a
    # wall-to-wall burst diluted by a long silent tail passes
    # the average bounds -- pair max_duration. The receipt
    # must at least show the pad and the burst.
    leading_silence = 0
    while leading_silence < len(windows) \
            and windows[leading_silence] < -45:
        leading_silence += 1
    trailing_silence = 0
    while trailing_silence < len(windows) - leading_silence \
            and windows[-1 - trailing_silence] < -45:
        trailing_silence += 1
    peak_5s = 0
    for start_at in events:
        peak_5s = max(peak_5s, sum(
            1 for t in events if start_at <= t < start_at + 5.0))
    evidence.update({
        "events": len(events),
        "events_per_second": round(len(events) / duration, 3),
        "event_times": events[:100],
        "spectral_events": spectral_events,
        "offset_events": offset_events,
        "swell_continuations": swell_continuations,
        "silence_ratio": round(silence_ratio, 3),
        "leading_silence_s": round(leading_silence * 0.05, 2),
        "trailing_silence_s": round(trailing_silence * 0.05, 2),
        "max_events_in_5s": peak_5s,
        "per_second_db": [round(d, 1) for d in per_second[:300]],
        "end_spike_db": (round(end_spike, 2)
                         if end_spike is not None else None),
        "end_spike_baseline_db": (round(spike_baseline, 2)
                                  if spike_baseline is not None
                                  else None),
        "end_tail_db": (round(spike_tail, 2)
                        if spike_tail is not None else None),
        "tail_slope_db_per_second": (round(slope, 3)
                                     if slope is not None else None),
    })
    failures = []
    bound = check.get("max_events_per_second")
    if bound is not None and len(events) / duration > bound:
        failures.append(
            f"audio has {len(events)} onsets in {duration:.1f}s "
            f"({len(events) / duration:.2f}/s) > max_events_per_second "
            f"{bound} (possible wall-to-wall SFX; onsets count notes/"
            f"pops, not semantic effects)")
    bound = check.get("min_silence_ratio")
    if bound is not None and silence_ratio < bound:
        failures.append(
            f"silence ratio {silence_ratio:.2f} < min_silence_ratio "
            f"{bound} (sound fills nearly every moment; no breathing "
            f"room between effects)")
    bound = check.get("max_silence_ratio")
    if bound is not None and silence_ratio > bound:
        failures.append(
            f"silence ratio {silence_ratio:.2f} > max_silence_ratio "
            f"{bound} (mostly silent; claimed SFX/voice may be missing)")
    bound = check.get("max_end_spike_db")
    if bound is not None:
        if end_spike is None:
            failures.append("cannot measure ending energy "
                            "(audio too short)")
        elif end_spike > bound:
            failures.append(
                f"ending energy is {end_spike:.1f} dB above the "
                f"body's loud-second baseline > max_end_spike_db "
                f"{bound} (possible forced "
                f"finale/charge-up: sound climaxes at the end)")
    bound = check.get("max_tail_slope_db_per_second")
    if bound is not None:
        if slope is None:
            failures.append("cannot measure tail loudness slope "
                            "(audio too short)")
        elif slope > bound:
            failures.append(
                f"loudness rises {slope:.2f} dB/s over the last "
                f"quarter > max_tail_slope_db_per_second {bound} "
                f"(possible charge-up swell)")
    bound = check.get("min_motion_correlation")
    if bound is not None:
        try:
            motion = motion_future.result()
        except subprocess.TimeoutExpired:
            return failures + ["motion analysis timed out after "
                               f"{timeout}s"]
        finally:
            motion_pool.shutdown()
        # Audio energy per 0.5s, aligned to motion samples.
        half = []
        for i in range(0, len(windows) - 9, 10):
            energy = sum(10 ** (d / 10)
                         for d in windows[i:i + 10]) / 10
            half.append(10 * math.log10(energy) if energy > 0
                        else -120.0)
        corr = _pearson(half[1:], motion)
        evidence["motion_correlation"] = (round(corr, 3)
                                          if corr is not None
                                          else None)
        evidence["motion_samples"] = len(motion)
        if corr is None:
            failures.append(
                "cannot measure motion correlation (no video stream "
                "or too short); min_motion_correlation needs a video")
        elif corr < bound:
            failures.append(
                f"loudness/motion correlation {corr:.2f} < "
                f"min_motion_correlation {bound} (sound energy does "
                f"not track visual motion; possible decorative SFX)")
    return failures
