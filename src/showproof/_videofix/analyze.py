"""Measure the AI tells: dead air, frozen frames, black frames, loudness."""
from __future__ import annotations

import array
import contextlib
import json
import math
import os
import re
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from operator import mul, sub

from ..toolpath import safe_env
from .probe import (MediaInfo, cached_raw_ffprobe, container_span,
                    count_decode_errors, key_lock,
                    pix_fmt_has_alpha, require, run,
                    selected_audio_stream, selected_video_stream)


@dataclass
class Segment:
    start: float
    end: float

    @property
    def duration(self) -> float:
        return max(0.0, self.end - self.start)


@dataclass
class Analysis:
    info: MediaInfo
    silences: list = field(default_factory=list)      # list[Segment]
    freezes: list = field(default_factory=list)
    blacks: list = field(default_factory=list)
    scene_cuts: list = field(default_factory=list)    # list[float] timestamps
    motion_active_ratio: float | None = None  # share of 0.5s samples that move
    motion_mean: float | None = None          # mean frame-diff luma (0-255)
    loudness: dict = field(default_factory=dict)      # measured loudnorm values
    peak_db: float | None = None
    # End timestamp each leg actually decoded to (None = the
    # leg did not report one). A truncated file decodes cleanly
    # to 3.3s of a claimed 6s with ffmpeg exit 0; a picture or
    # audio stream that ends seconds before the container
    # likewise. The score's coverage leg judges these against
    # the container span (loop-92).
    video_decoded_seconds: float | None = None
    audio_decoded_seconds: float | None = None
    # Which audio stream the silence/loudness legs measured:
    # absolute stream index + ordinal among audio streams
    # (loop-96). Fix's measured loudnorm values describe THIS
    # track only; score evidence records it.
    audio_stream_index: int | None = None
    audio_stream_ordinal: int | None = None
    # Soft-subtitle caption evidence (loop-124): coverage of the
    # judged (default else first) subtitle track, None when the
    # file has no subtitle track or it is not text-measurable
    # (bitmap PGS/VobSub). The score's captions leg used to skip
    # whenever captions_burned was false, so no captions at all
    # and a full soft track scored identically: 100.
    subtitle_coverage: float | None = None
    # Audible-band honesty (loop-203): full-band vs 15Hz-17kHz
    # mean volume of the judged track, and whether its energy
    # is provably outside the audible band (ultrasonic /
    # infrasonic / DC-only). silencedetect and loudnorm alone
    # scored a 19kHz tone, a 5Hz tone and pure DC 90
    # post-ready: no silence, LUFS in range, nothing a viewer
    # can hear. The audio check already judged this
    # (loop-17); the score leg now measures the same branch.
    # None = unmeasured (fallback decode, >64 channels).
    mean_volume_db: float | None = None
    audible_mean_db: float | None = None
    audio_out_of_band: bool = False
    # Stereo honesty (loop-217): per-channel RMS and the mono
    # fold-down mean of the judged track. Antiphase stereo
    # (R = -L) measured in-range LUFS and scored 95 post-ready
    # while cancelling to silence on mono playback; a dead
    # right channel scored the same with one earbud silent.
    # None/[] = unmeasured (fallback decode, non-stereo).
    channel_rms_db: list = field(default_factory=list)
    mono_mean_db: float | None = None
    # Picture-area / structural honesty (loop-257): median
    # non-black bounding-box area and uniform-bar fraction over
    # 0.5s samples (a 16:9 picture letterboxed into a 9:16 canvas
    # scored 93-100 post-ready as "720x1280 vertical"; blackdetect
    # needs ~98% black pixels, so bars never counted), the
    # largest mean-scaled edge-grid change between samples and
    # the median changed-cell fraction (a frozen still plus a
    # flashing 60px box / concentrated noise patch / brightness
    # flicker scored 93-100: freeze, motion and scene-cut legs
    # each credit a different fake), and the video decoder error
    # count (mid-stream corruption decodes exit-0 through error
    # concealment). None = unmeasured (fallback/long file).
    active_picture_ratio: float | None = None
    bar_fraction: float | None = None
    structural_max_diff: float | None = None
    structural_pair_fraction: float | None = None
    decode_error_count: int | None = None
    # Frame-timing / field / range honesty (loop-296): a 5-unique-
    # fps picture duplicated into a 30fps container, a VFR file
    # averaging 30fps while most of its runtime runs at 18, an
    # interlaced picture tagged progressive, and full/limited
    # range pixels wearing the opposite tag all scored 100
    # post-ready -- avg_frame_rate, field_order and color_range
    # were trusted as written. Measured on the combined decode:
    # consecutive-frame diffs at 64x64 (effective/unique fps and
    # duplicate ratio), frame pts intervals (time-weighted fps,
    # largest gap), idet field detection, and Y-plane histogram
    # fractions at the range boundaries. None = unmeasured
    # (fallback/long file/non-YUV pixel format).
    effective_fps: float | None = None
    duplicate_frame_ratio: float | None = None
    time_weighted_fps: float | None = None
    max_frame_gap: float | None = None
    interlaced_ratio: float | None = None
    y_low_fraction: float | None = None
    y_high_fraction: float | None = None
    y_16_fraction: float | None = None
    y_235_fraction: float | None = None
    # Cap-probe honesty (swarm3): a constant sine/pad/noise bed
    # under a test pattern scored 80-100 post-ready -- every
    # weighted leg (no silence, loudness, motion, declared
    # captions) passed because none of them asks whether the
    # "speech" varies like speech or the picture is a colour
    # chart. Measured on the first 120s: coefficient of
    # variation of the 25ms RMS envelope and of the spectral
    # centroid over active windows (speech syllables modulate
    # both; a tone/pad/steady noise modulates neither), plus
    # mean HSV saturation and median unique quantized colours
    # at 2fps 180x320 (testsrc2: 0.98 / ~570; honest flat
    # animation: ~0.5 / ~50). None = unmeasured (short clip,
    # missing stream, decode failure); the score's zero-weight
    # cap legs skip then, never invent a verdict.
    audio_env_cv: float | None = None
    audio_centroid_cv: float | None = None
    picture_saturation: float | None = None
    picture_unique_colors: float | None = None
    # Sound-to-visible sync (warn-only): correlation between the
    # audio onset envelope and the frame-change envelope in 0.5s
    # bins, at zero lag and at the best lag within +-2s. Honest
    # event-tied work correlates weakly (quiet scenes, narration
    # over continuous motion), so this never caps or fails; it
    # only warns when a strong correlation exists at a clearly
    # nonzero lag -- sound events matching picture events, but
    # shifted. None = unmeasured / too few distinct events.
    sync_correlation: float | None = None
    sync_best_correlation: float | None = None
    sync_best_lag_seconds: float | None = None
    sync_audio_events: int | None = None
    sync_visual_events: int | None = None
    # Visual-quality warn legs (vis/dec17-3): edge-clipping /
    # safe margins, contrast range, subject travel/coverage/
    # size, scene palette variety from the cap-probe picture
    # decode, plus motion-diff CV/autocorrelation from the
    # frame-timing series (judder). All warn-only, zero weight:
    # taste-adjacent signals (talking head centred, foggy low
    # contrast, full-bleed texture) must not cap honest work.
    # None = unmeasured (short clip / decode failure).
    edge_detail_ratio: float | None = None
    edge_persistent_ratio: float | None = None
    contrast_range: float | None = None
    subject_travel: float | None = None
    subject_zones: int | None = None
    subject_area_ratio: float | None = None
    subject_motion_samples: int | None = None
    scene_palette_variety: int | None = None
    # Label collision / subtitle intrusion (vis2/dec17-3):
    # fraction of sampled frames with text-like detail
    # components colliding (boxes intersecting or stacked
    # closer than a line height) and with a detail component
    # crossing into the bottom subtitle safe zone. Warn-only.
    label_collision_frame_ratio: float | None = None
    subtitle_intrusion_ratio: float | None = None
    # Aesthetic richness (beauty/dec18-2): median sampled-frame
    # palette/subject/composition/hierarchy/texture proxies.
    aesthetic_palette_hues: float | None = None
    aesthetic_palette_harmony: float | None = None
    aesthetic_subject_coverage: float | None = None
    aesthetic_composition_balance: float | None = None
    aesthetic_hierarchy_layers: float | None = None
    aesthetic_gradient_texture: float | None = None
    aesthetic_richness_score: float | None = None
    # Beauty warn legs (beauty/dec18-5): palette richness,
    # subject scale, composition thirds, easing, depth/
    # parallax proxy, title reveal. All warn-only, zero
    # weight: beauty is taste, these only name the plain/
    # garish/flat extremes a PASS used to hide (monochrome
    # palette or saturated rainbow, subject a speck or
    # filling the frame, centre-locked composition, teleport
    # acceleration, flat backdrop with no depth, no title
    # reveal in the opening seconds). None = unmeasured.
    palette_hue_bins: int | None = None
    palette_saturation: float | None = None
    subject_scale_height_ratio: float | None = None
    subject_scale_area_ratio: float | None = None
    composition_center_lock_ratio: float | None = None
    composition_thirds_distance: float | None = None
    easing_jerk_ratio: float | None = None
    depth_detail_bands: int | None = None
    depth_background_detail_ratio: float | None = None
    depth_parallax_ratio: float | None = None
    title_detail_peak_ratio: float | None = None
    title_reveal_ratio: float | None = None
    motion_diff_cv: float | None = None
    motion_diff_autocorr: float | None = None
    subtitle_cues: int = 0
    subtitle_invisible_cues: int = 0
    subtitle_chars: int = 0
    subtitle_stream_index: int | None = None

    @property
    def silence_seconds(self) -> float:
        return sum(s.duration for s in self.silences)

    @property
    def silence_ratio(self) -> float:
        return self.silence_seconds / self.info.duration if self.info.duration else 0.0

    @property
    def freeze_seconds(self) -> float:
        return sum(s.duration for s in self.freezes)

    @property
    def first_sound_at(self) -> float:
        """When the first non-silent audio starts (hook delay).

        This is a silence measurement, not speech detection: on an
        SFX-only track it is the first traffic/birdsong/music, and
        calling it "first speech" was a false claim (junk-03 tiny
        city has no speech; the old name reported speech at 1.98s).
        Under the speech score profile the author declares the
        track is narration, so first sound is first speech by
        declaration -- never by detection.

        The first *sustained* sound (>=0.2s of non-silence): a
        loud click at 0.00s followed by dead air until speech
        at 1.4s read "first sound at 0.00s" and passed the hook
        leg, because the first silence segment starts after the
        click, not at 0 (loop-191). A click/beep is not a hook;
        the hook is when sound actually starts and stays. No
        sustained sound at all returns the duration (hook
        fails), never 0.
        """
        duration = self.info.duration or 0.0
        if not self.silences:
            return 0.0
        cursor = 0.0
        for seg in sorted(self.silences, key=lambda s: s.start):
            if seg.start - cursor >= 0.2:
                return cursor
            cursor = max(cursor, seg.end)
        if duration and duration - cursor >= 0.2:
            return cursor
        return duration if duration else cursor

    @property
    def first_speech_at(self) -> float:
        """Deprecated alias for first_sound_at (it never detected
        speech; kept so existing callers do not break)."""
        return self.first_sound_at

    @property
    def scene_lengths(self) -> list:
        """Duration of each shot between cuts (first shot starts at 0)."""
        bounds = [0.0] + sorted(self.scene_cuts) + [self.info.duration]
        return [b - a for a, b in zip(bounds, bounds[1:]) if b > a]

    @property
    def visual_changes_per_10s(self) -> float:
        if not self.info.duration:
            return 0.0
        return len(self.scene_cuts) * 10.0 / self.info.duration

    @property
    def scene_length_stdev(self) -> float | None:
        """Stdev of shot lengths; near 0 = metronome AI scenes."""
        lengths = self.scene_lengths
        if len(lengths) < 3:
            return None
        mean = sum(lengths) / len(lengths)
        return (sum((x - mean) ** 2 for x in lengths) / len(lengths)) ** 0.5

    @property
    def integrated_lufs(self) -> float | None:
        try:
            return float(self.loudness["input_i"])
        except (KeyError, TypeError, ValueError):
            return None


def _stream_selection(path: str):
    """(stream_index, pix_fmt) of the judged video stream.

    The disposition-default stream a player shows (probe.py);
    standalone detectors used to let ffmpeg pick its own "best"
    stream while the combined graph took ``0:v`` (first), so the
    freeze/black legs and the motion leg judged different pictures
    in one multi-stream file (loop-54). (None, "") when unknown:
    ffmpeg's default selection, as before."""
    from .probe import raw_ffprobe
    try:
        data, _detail = raw_ffprobe(path)
    except Exception:
        return None, ""
    stream = selected_video_stream(data) if data else None
    if stream is None:
        return None, ""
    return stream.get("index"), stream.get("pix_fmt", "") or ""


def _audio_stream_selection(path: str):
    """Index of the judged (disposition-default) audio stream.

    ffmpeg's own default selection happened to honour the
    disposition in probes, but its channel-count preference is
    not a contract: map the selected stream explicitly so the
    silence/loudness legs judge the track a player plays,
    never a loud non-default cover track (loop-92)."""
    from .probe import raw_ffprobe
    try:
        data, _detail = raw_ffprobe(path)
    except Exception:
        return None
    stream = selected_audio_stream(data) if data else None
    return stream.get("index") if stream else None


def _parse_decoded_seconds(err: str):
    """Last ``time=HH:MM:SS.ss`` in ffmpeg's summary, or None."""
    found = re.findall(r"time=(\d+):(\d\d):(\d\d(?:\.\d+)?)", err)
    if not found:
        return None
    hours, minutes, seconds = found[-1]
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def _alpha_prefix(pix_fmt: str) -> str:
    """Filter prefix compositing alpha onto black, or "".

    Alpha=0 hides textured moving RGB from every player; judged
    raw it passed frozen/black/motion (loop-54). Premultiplying
    makes invisible pixels black, which is what a viewer sees."""
    return "format=rgba,premultiply=inplace=1," \
        if pix_fmt_has_alpha(pix_fmt) else ""


def _ffmpeg_null(path: str, audio_filter: str = "", video_filter: str = "",
                 timeout: int = 1800, stream_index=None,
                 audio_stream_index=None) -> str:
    ffmpeg = require("ffmpeg")
    cmd = [ffmpeg, "-hide_banner", "-nostats", "-i", path]
    if video_filter and stream_index is not None:
        cmd += ["-map", f"0:{stream_index}"]
    if audio_filter and audio_stream_index is not None:
        cmd += ["-map", f"0:{audio_stream_index}"]
    if video_filter:
        cmd += ["-vf", video_filter]
    if audio_filter:
        cmd += ["-af", audio_filter]
    # Don't decode the stream nobody is measuring.
    if video_filter and not audio_filter:
        cmd += ["-an"]
    if audio_filter and not video_filter:
        cmd += ["-vn"]
    cmd += ["-f", "null", "-"]
    proc = run(cmd, timeout=timeout)
    return proc.stderr


def _parse_silences(err: str) -> list:
    segments, start = [], None
    for line in err.splitlines():
        m = re.search(r"silence_start:\s*([\d.]+)", line)
        if m:
            start = float(m.group(1))
            continue
        m = re.search(r"silence_end:\s*([\d.]+)", line)
        if m and start is not None:
            segments.append(Segment(start, float(m.group(1))))
            start = None
    return segments


# Audio-leg caches: the video leg and the loudnorm dict were
# cached per file identity, but the rest of the audio leg
# (silences + band levels + decoded seconds) was not, so every
# repeat analyze()/video-score on an unchanged file paid a full
# audio decode again -- only the loudnorm branch was skipped.
# Same discipline as the loudness/video caches below: keyed by
# file identity (see _loudness_key) plus every parameter the
# measurement depends on, successes only, identity re-checked
# at store time so a file swapped mid-decode is never cached
# under the new identity, copies out so caller mutation cannot
# poison the cache.
_AUDIO_LEG_CACHE: dict = {}
_SILENCE_CACHE: dict = {}
_AUDIO_CACHE_LOCK = threading.Lock()
_AUDIO_CACHE_MAX_SEGMENTS = 100_000


def _copy_silences(silences: list) -> list:
    return [Segment(s.start, s.end) for s in silences]


def _audio_cache_get(cache: dict, cache_key):
    if cache_key is None:
        return None
    with _AUDIO_CACHE_LOCK:
        return cache.get(cache_key)


def _audio_cache_put(cache: dict, cache_key, value, path: str,
                     expected_key) -> None:
    # expected_key: identity captured before decoding; a file
    # swapped mid-decode must not inherit the old measurement.
    if cache_key is None or _loudness_key(path) != expected_key:
        return
    with _AUDIO_CACHE_LOCK:
        if len(cache) > 128:
            cache.clear()
        cache[cache_key] = value


def detect_silences(path: str, noise_db: float = -35.0,
                    min_duration: float = 0.35,
                    audio_stream_index=None) -> list:
    if audio_stream_index is None:
        audio_stream_index = _audio_stream_selection(path)
    key = _loudness_key(path)
    cache_key = (key, noise_db, min_duration,
                 audio_stream_index) if key is not None else None
    hit = _audio_cache_get(_SILENCE_CACHE, cache_key)
    if hit is not None:
        return _copy_silences(hit)
    err = _ffmpeg_null(
        path, audio_stream_index=audio_stream_index,
        audio_filter=f"silencedetect=noise={noise_db}dB:d={min_duration}")
    silences = _parse_silences(err)
    # Successes only: a failed decode also parses to [] and must
    # not stick. ffmpeg's time= summary proves it decoded.
    if _parse_decoded_seconds(err) is not None and \
            len(silences) <= _AUDIO_CACHE_MAX_SEGMENTS:
        _audio_cache_put(_SILENCE_CACHE, cache_key,
                         _copy_silences(silences), path, key)
    return silences


def _parse_freezes(err: str, duration: float = 0.0) -> list:
    """Freeze segments; an open freeze_start closes at `duration`.

    freezedetect never emits freeze_end for a freeze that runs to
    EOF (unlike blackdetect/silencedetect, which flush): a fully
    static video logged only ``freeze_start: 0`` and scored 0%
    frozen / frozen-frames PASS (loop-17). Callers that know the
    container duration pass it; without one the open segment is
    dropped as before, so duration-less callers must probe.
    """
    segments, start = [], None
    for line in err.splitlines():
        m = re.search(r"freeze_start:\s*([\d.]+)", line)
        if m:
            start = float(m.group(1))
            continue
        m = re.search(r"freeze_end:\s*([\d.]+)", line)
        if m and start is not None:
            segments.append(Segment(start, float(m.group(1))))
            start = None
    if start is not None and duration > start:
        segments.append(Segment(start, duration))
    return segments


def _probe_duration(path: str) -> float:
    """Container duration from the shared ffprobe cache (0 unknown)."""
    from .probe import raw_ffprobe
    try:
        data, _detail = raw_ffprobe(path)
    except Exception:
        return 0.0
    if not data:
        return 0.0
    return container_span(data)


# Freeze/black judge a <=960px-wide copy: both detectors are
# ratio/mean measures, and at full 8K every split branch held
# several 33Mpx frames (loop-217 resource bound). 720-wide
# phone video -- the calibrated shape -- passes through at
# native size; the decoder's own reference frames are the
# codec's, not ours to bound.
_DETECT_SCALE = "scale='trunc(min(960\\,iw)/2)*2':-2,"


def detect_freezes(path: str, min_duration: float = 1.0,
                   duration: float = 0.0, stream_index=None,
                   pix_fmt=None) -> list:
    if stream_index is None and pix_fmt is None:
        stream_index, pix_fmt = _stream_selection(path)
    err = _ffmpeg_null(
        path, stream_index=stream_index,
        video_filter=_alpha_prefix(pix_fmt or "") + _DETECT_SCALE
        + f"freezedetect=n=-60dB:d={min_duration}")
    if not duration and "freeze_start" in err:
        # Only pay the probe when an EOF freeze may need closing.
        duration = _probe_duration(path)
    return _parse_freezes(err, duration)


def _parse_blacks(err: str) -> list:
    segments = []
    for line in err.splitlines():
        m = re.search(r"black_start:([\d.]+)\s+black_end:([\d.]+)", line)
        if m:
            segments.append(Segment(float(m.group(1)), float(m.group(2))))
    return segments


def detect_blacks(path: str, min_duration: float = 0.1,
                  stream_index=None, pix_fmt=None) -> list:
    # d=0.1, not 0.4: a 2Hz black/white strobe (0.25s black
    # halves, 50% black) reported 0.00s black and scored
    # post-ready on scene cuts (loop-217). A legit dip-to-black
    # transition still totals only its real black seconds,
    # which the leg grades in absolute seconds.
    if stream_index is None and pix_fmt is None:
        stream_index, pix_fmt = _stream_selection(path)
    err = _ffmpeg_null(
        path, stream_index=stream_index,
        video_filter=_alpha_prefix(pix_fmt or "") + _DETECT_SCALE
        + f"blackdetect=d={min_duration}:pix_th=0.10")
    return _parse_blacks(err)


def _parse_scene_cuts(err: str) -> list:
    cuts = []
    for line in err.splitlines():
        m = re.search(r"lavfi\.scd\.time:\s*([\d.]+)", line)
        if not m:
            continue
        t = float(m.group(1))
        if t < 0.1 or (cuts and t - cuts[-1] < 0.2):
            continue
        cuts.append(t)
    return cuts


def detect_scene_cuts(path: str, threshold: float = 10.0,
                      stream_index=None, pix_fmt=None) -> list:
    """Scene-cut timestamps via scdet on downscaled video.

    t=10 catches hard cuts (research/05: useful range 8-14; animation with
    fast motion may want 14). Cuts closer than 0.2s are merged.
    """
    if stream_index is None and pix_fmt is None:
        stream_index, pix_fmt = _stream_selection(path)
    err = _ffmpeg_null(
        path, stream_index=stream_index,
        video_filter=_alpha_prefix(pix_fmt or "")
        + f"scale=270:-2,scdet=t={threshold}:s=1")
    return _parse_scene_cuts(err)


# Motion graph: three branches off one 63x112 gray squash (fixed size
# keeps area fractions aspect-invariant and boxblur's radius legal
# on panoramas; vertical video, the product format, is unchanged
# from the old 90-wide downscale). Branch 1 emits mean diff, then
# (after threshold+blur) breadth and density. Branch 2 blurs the
# frames BEFORE differencing and emits the blurred mean diff: the
# global leg's grain defence (see detect_motion). Named metadata
# instances keep the four series separable in stderr regardless of
# branch interleaving.
def _motion_graph(src: str, out: str) -> str:
    # Centre 70%x70% only: animating letterbox bars, corner
    # watermarks/timestamps/dots over a frozen still credited
    # full motion (active 71-100%, loop-54); the picture area is
    # what must move. Captions in the bottom band no longer count
    # as subject motion either -- that is the point. The squash
    # shrinks with the crop (63x112) so the downscale factor --
    # and with it grain blob size vs the blur/density legs -- is
    # the one the thresholds were calibrated at.
    return (
        f"[{src}]fps=2,crop='trunc(iw*0.7/2)*2':'trunc(ih*0.7/2)*2',"
        "scale=63:112,format=gray,split=3[mo][mb][me];"
        "[mo]tblend=all_mode=difference,signalstats,"
        "metadata@mean=print:key=lavfi.signalstats.YAVG,"
        "lut=y='if(gt(val,16),255,0)',boxblur=5:1,signalstats,"
        "metadata@breadth=print:key=lavfi.signalstats.YAVG,"
        f"metadata@density=print:key=lavfi.signalstats.YMAX[{out}];"
        "[mb]gblur=sigma=2,tblend=all_mode=difference,signalstats,"
        "metadata@blurred=print:key=lavfi.signalstats.YAVG,nullsink;"
        "[me]gblur=sigma=2,edgedetect=low=0.08:high=0.3,"
        "tblend=all_mode=difference,signalstats,"
        "metadata@edge=print:key=lavfi.signalstats.YAVG,nullsink")


# Subject-weighted leg thresholds (see detect_motion): at least 0.5%
# of the picture changing by >16 luma, concentrated so some 11x11
# window is at least 40% changed pixels. Density was 20% before
# the centre crop; cropping magnifies grain blobs and temporal
# noise over a still reached density 80-88/255 at small
# sizes, crediting every sample as subject motion (loop-54).
# A solid moving subject saturates the window (255), a thin
# paper-plane subject measures 124-143.
_MOTION_BREADTH_MIN = 255 * 0.005
_MOTION_DENSITY_MIN = 255 * 0.40
# Global leg: blurred mean must clear the same 1.0 bar AND keep at
# least this share of the raw mean. Grain is spatially uncorrelated,
# so blurring before differencing collapses it (measured ratio
# ~0.22 for a static frame under heavy temporal noise, loop-17);
# real diffuse motion (pan, fade, drift, test pattern) keeps
# 0.8-1.0. 0.4 sits between, with margin both ways.
_MOTION_BLUR_RATIO_MIN = 0.4


def _named_series(err: str, name: str, key: str) -> list:
    return [float(v) for v in re.findall(
        rf"metadata@{name} [^\]]*\] lavfi\.signalstats\.{key}=([\d.]+)",
        err)]


def _parse_motion(err: str) -> tuple:
    means = _named_series(err, "mean", "YAVG")
    breadths = _named_series(err, "breadth", "YAVG")
    densities = _named_series(err, "density", "YMAX")
    blurred = _named_series(err, "blurred", "YAVG")
    edges = _named_series(err, "edge", "YAVG")
    if means and len(means) == len(breadths) == len(densities) \
            == len(blurred):
        if len(edges) != len(means):
            edges = [None] * len(means)
        # Strobe veto: a brightness pulse over a still swings the
        # mean by >100/255 between half-second samples while the
        # edge structure barely changes (edge/mean ~0.035 measured;
        # pan/fade/shake/subject motion keep >=0.15, loop-54).
        # Light is not motion. Gentler pulsing below the strobe
        # bar can still credit this leg; the video check's
        # not_static structural gate is the fake-motion proof.
        active = sum(
            1 for mean, breadth, density, blur, edge in zip(
                means, breadths, densities, blurred, edges)
            if ((blur > 1.0 and blur >= _MOTION_BLUR_RATIO_MIN * mean)
                or (breadth >= _MOTION_BREADTH_MIN
                    and density >= _MOTION_DENSITY_MIN))
            and not (edge is not None and mean > 40
                     and edge < 0.1 * mean)
        ) / len(means)
        return active, sum(means) / len(means)
    # Unnamed stderr (older chain, partial output, unit fixtures):
    # the original mean/breadth/density rule, no blurred leg.
    yavg = [float(v) for v in
            re.findall(r"lavfi\.signalstats\.YAVG=([\d.]+)", err)]
    ymax = [float(v) for v in
            re.findall(r"lavfi\.signalstats\.YMAX=([\d.]+)", err)]
    if ymax and len(yavg) == 2 * len(ymax):
        means, breadths = yavg[0::2], yavg[1::2]
        active = sum(
            1 for mean, breadth, density in zip(means, breadths, ymax)
            if mean > 1.0 or (breadth >= _MOTION_BREADTH_MIN
                              and density >= _MOTION_DENSITY_MIN)
        ) / len(ymax)
        return active, sum(means) / len(means)
    if not yavg:
        return None, None
    active = sum(1 for d in yavg if d > 1.0) / len(yavg)
    return active, sum(yavg) / len(yavg)


def detect_motion(path: str, stream_index=None, pix_fmt=None) -> tuple:
    """Continuous-motion measure: (active_ratio, mean_diff) or (None, None).

    Hard cuts are not the only visual change. Animation that moves inside
    one long shot (a character walking, a camera drifting) has zero cuts
    and is not static. Sample the frame difference twice a second on
    downscaled gray frames. A sample counts as moving on either leg:

    - global: the BLURRED mean absolute luma difference (frames
      gaussian-blurred before differencing) clears 1.0/255 and keeps
      >=40% of the raw mean. Catches camera drift, fades, full-frame
      motion; a static frame under temporal grain/noise -- the
      cheapest fake-motion overlay -- collapses under the blur
      (ratio ~0.22 measured, loop-17) and no longer counts;
    - subject-weighted: >=0.5% of pixels change by >16 luma AND some
      11x11 window is >=40% changed pixels. The mean alone is
      dominated by a static background, so a small subject moving
      every frame (paper plane on sky) read as frozen: junk-02 scored
      20% active / visual-change FAIL, junk-01 43% / warn. Breadth
      rejects a tiny dot (0.15% of frame) and density rejects uniform
      shimmer/grain (density ~0.07), which breadth alone would credit.

    Calibration (2026-12-14, active ratio): static 0%, static detailed
    low-bitrate 0%, tiny moving dot 0%, subject moving 3s of 12s 4%,
    blinking box / caption blocks every 2s 48%, small subject moving
    continuously 100%, junk-01 43% -> 91%, junk-02 20% -> 86%,
    zipper continuous animation 73% -> 87%, test pattern 100%.
    Known tradeoff: a >=0.5%-of-picture element pulsing in place
    (logo) is indistinguishable from a small moving subject by area
    alone and counts as motion; whole-frame palette swaps and
    gentle brightness pulsing can still pass the global leg (a
    strobe-strength pulse is vetoed by the edge series). The
    video check's not_static structural gate, not this ratio, is
    the fake-motion proof. Fine-texture diffuse motion (rain,
    sparkle) can lose the global leg to the blur ratio and must
    win on the subject leg instead. Only the centre 70%x70% is
    measured (loop-54): bars/corner overlays/captions do not
    count, and a subject that only ever moves in the outer band
    reads as still.
    """
    if stream_index is None and pix_fmt is None:
        stream_index, pix_fmt = _stream_selection(path)
    src = f"0:{stream_index}" if stream_index is not None else "0:v"
    graph = _motion_graph("min", "vout")
    prefix = _alpha_prefix(pix_fmt or "")
    if prefix:
        graph = f"[{src}]{prefix.rstrip(',')}[min];" + graph
    else:
        graph = _motion_graph(src, "vout")
    ffmpeg = require("ffmpeg")
    proc = run([ffmpeg, "-hide_banner", "-nostats", "-i", path,
                "-filter_complex", graph,
                "-map", "[vout]", "-an", "-f", "null", "-"])
    return _parse_motion(proc.stderr)


def _parse_loudness(err: str) -> dict:
    match = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", err, re.S)
    if not match:
        return {}
    try:
        return json.loads(match.group(0))
    except json.JSONDecodeError:
        return {}


# loudnorm measurement is the expensive audio pass (it resamples to
# 192kHz for true-peak; ~5x a plain decode on the junk scraps) and a
# typical claim pays it twice: the audio check measures LUFS, then
# video-score's analyze measures the identical loudnorm again on the
# same file. Cache the measured dict per file identity -- (realpath,
# inode, size, mtime_ns, ctime_ns), same key discipline as checks.py
# -- so a changed file is never served stale. Only successful
# measurements (with input_i) are cached.
_LOUDNESS_CACHE: dict = {}
_LOUDNESS_LOCK = threading.Lock()
_UNSET = object()  # expected_key sentinel: caller captured no key


def _loudness_key(path: str):
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (os.path.realpath(path), st.st_ino, st.st_size,
            st.st_mtime_ns, st.st_ctime_ns)


def cached_loudness(path: str, audio_stream_index=None):
    """Previously measured loudnorm dict for this exact file AND
    audio stream, or None. ``audio_stream_index`` is the absolute
    stream index; None means the disposition-default stream.
    Keying by file alone served the default track's loudness for
    an explicitly claimed other track (loop-96)."""
    key = _loudness_key(path)
    if key is None:
        return None
    if audio_stream_index is None:
        audio_stream_index = _audio_stream_selection(path)
    with _LOUDNESS_LOCK:
        hit = _LOUDNESS_CACHE.get((key, audio_stream_index))
    return dict(hit) if hit is not None else None


def store_loudness(path: str, measured: dict,
                   expected_key=_UNSET,
                   audio_stream_index=None) -> None:
    """Record a loudnorm measurement made elsewhere (audio check).

    expected_key is the file identity captured BEFORE measuring:
    keying at store time instead cached the old file's loudness
    under a swapped-in file's identity (a parallel command check
    replacing the media mid-decode), fake-passing the next check
    on the new file. A mismatch stores nothing."""
    if not measured or "input_i" not in measured:
        return
    key = _loudness_key(path)
    if key is None or (expected_key is not _UNSET
                       and key != expected_key):
        return
    if audio_stream_index is None:
        audio_stream_index = _audio_stream_selection(path)
    with _LOUDNESS_LOCK:
        if len(_LOUDNESS_CACHE) > 128:
            _LOUDNESS_CACHE.clear()
        _LOUDNESS_CACHE[(key, audio_stream_index)] = dict(measured)


def measure_loudness(path: str, audio_stream_index=None) -> dict:
    """First loudnorm pass on the judged stream (explicit absolute
    ``audio_stream_index``, else disposition-default): returns
    measured values for the linear second pass."""
    if audio_stream_index is None:
        audio_stream_index = _audio_stream_selection(path)
    hit = cached_loudness(path, audio_stream_index=audio_stream_index)
    if hit is not None:
        return hit
    key = _loudness_key(path)
    err = _ffmpeg_null(
        path, audio_stream_index=audio_stream_index,
        audio_filter="loudnorm=I=-14:TP=-1:LRA=11:print_format=json")
    measured = _parse_loudness(err)
    store_loudness(path, measured, expected_key=key,
                   audio_stream_index=audio_stream_index)
    return measured


def _audio_stream_facts(path: str, audio_stream_index):
    """(sample_rate, channels) of the judged stream, (0, 0) unknown."""
    from .probe import raw_ffprobe
    try:
        data, _detail = raw_ffprobe(path)
    except Exception:
        return 0, 0
    stream = None
    for candidate in (data or {}).get("streams", []):
        if candidate.get("index") == audio_stream_index:
            stream = candidate
            break
    if stream is None:
        stream = selected_audio_stream(data) if data else None
    if not stream:
        return 0, 0
    try:
        return (int(float(stream.get("sample_rate") or 0)),
                int(float(stream.get("channels") or 0)))
    except (TypeError, ValueError):
        return 0, 0


def _band_verdict(mean_db, audible_db, duration,
                  sustained_db=None, dc_dominance=None):
    """True when the energy is provably outside 15Hz-17kHz.

    Same rule as the audio check (checks._check_audio): a loud
    full-band mean whose audible-band mean collapses >30 dB,
    with the in-band mean at/below -45 dB on long audio (quiet
    audible content under an ultrasonic tone is not inaudible,
    it is padded -- the score's loudness leg judges that) and
    the plain collapse on short audio, whose in-band mean is
    not diluted by duration.
    """
    if mean_db is None or not math.isfinite(mean_db) \
            or mean_db <= -60:
        return False
    # DC-only (loop-203): AAC-encoded DC defeats the collapse
    # rule (priming-step ringing lifts the audible mean to
    # -32..-45 dB) but its middle is constant: dominance near
    # 1 with sustained AC at/below -50 dB is an offset.
    # Loop-244: dc_dominance here is the least-dominated loud
    # channel (see _parse_band_levels), so DC in one channel
    # beside a quiet audible tone in another is not DC-only.
    if dc_dominance is not None and dc_dominance > 0.9 \
            and sustained_db is not None and sustained_db <= -50:
        return True
    if audible_db is None:
        return False
    if not math.isfinite(audible_db):
        return True
    return audible_db < mean_db - 30 and (
        (duration or 0) < 0.5 or audible_db <= -45)


def _parse_band_levels(err: str) -> dict:
    """{mean_volume_db, audible_mean_db, oversampled_peak_db}."""
    def _vd(name, field):
        m = re.search(rf"volumedetect@{name} [^\]]*\] {field}:"
                      rf"\s*(-?[\d.]+|-inf) dB", err)
        if not m:
            return None
        return float("-inf") if m.group(1) == "-inf" \
            else float(m.group(1))

    mean_db = _vd("main", "mean_volume")
    audible_db = _vd("audible", "mean_volume")
    sustained_db = _vd("mid", "mean_volume")
    # DC dominance from astats channel blocks: |DC| / RMS,
    # ~1.0 for a pure offset, ~0 for real audio (same measure
    # as checks._parse_astats).
    dc_dominance = None
    dc_dominance_min = None
    block = {}
    blocks = []
    for line in err.splitlines():
        if "Parsed_astats" not in line or "] " not in line:
            continue
        text = line.split("] ", 1)[1].strip()
        if re.fullmatch(r"Channel: \d+", text) or text == "Overall":
            block = {"overall": text == "Overall"}
            blocks.append(block)
        elif ": " in text:
            key, _, raw = text.partition(": ")
            block[key] = raw.strip()
    channel_rms_db = []
    for block in blocks:
        if block.get("overall"):
            continue
        try:
            rms = float(block.get("RMS level dB"))
        except (TypeError, ValueError):
            rms = None
        # Per-channel RMS (loop-217): a dead stereo channel is
        # -inf here while overall loudness stays in range.
        channel_rms_db.append(rms)
        try:
            dc = float(block.get("DC offset"))
        except (TypeError, ValueError):
            continue
        if rms is not None and math.isfinite(dc) \
                and math.isfinite(rms):
            ratio = abs(dc) / 10 ** (rms / 20)
            dc_dominance = ratio if dc_dominance is None \
                else max(dc_dominance, ratio)
            if rms > -60:
                dc_dominance_min = ratio \
                    if dc_dominance_min is None else min(
                        dc_dominance_min, ratio)
    if audible_db is not None and math.isfinite(audible_db):
        # Undo the audible branch's end-pad dilution, exactly as
        # the audio check does (pad is silence; mean energy
        # scales by samples-main / samples-audible).
        def _n_samples(name):
            found = re.findall(
                rf"volumedetect@{name} [^\]]*\] n_samples:\s*(\d+)",
                err)
            return int(found[-1]) if found else 0
        n_main, n_aud = _n_samples("main"), _n_samples("audible")
        if n_main and n_aud > n_main:
            audible_db += 10 * math.log10(n_aud / n_main)
    tp_peaks = re.findall(r"astats@tp [^\]]*\] Peak level dB:"
                          r"\s*(-?[\d.]+|-inf|nan)", err)
    oversampled = None
    if tp_peaks and tp_peaks[-1] != "nan":
        oversampled = float("-inf") if tp_peaks[-1] == "-inf" \
            else float(tp_peaks[-1])
    return {"mean_volume_db": mean_db,
            "audible_mean_db": audible_db,
            "sustained_ac_mean_db": sustained_db,
            "dc_dominance": dc_dominance_min,
            "channel_rms_db": channel_rms_db,
            "mono_mean_db": _vd("mono", "mean_volume"),
            "oversampled_peak_db": oversampled}


def _analyze_audio_combined(path: str, noise_db: float,
                            audio_stream_index=None,
                            duration: float = 0.0):
    """Silences + loudness in ONE decode (was two full passes).

    silencedetect logs as samples pass through, loudnorm measures the
    same stream after it; both reports land in stderr. Returns
    (silences, loudness, decoded_seconds, band) or None if the
    combined pass failed, so the caller can fall back to the
    sequential detectors. ``band`` carries the audible-band
    levels and the oversampled true peak (loop-203): the same
    side branches the audio check runs, because silencedetect
    + loudnorm alone call ultrasonic/DC/subsonic energy sound
    and loudnorm's 192kHz resample misses inter-sample peaks
    on hi-res sources (the audio check oversamples 4x there
    since loop-149; the score's true-peak leg did not).
    """
    ffmpeg = require("ffmpeg")
    if audio_stream_index is None:
        audio_stream_index = _audio_stream_selection(path)
    # Whole-leg hit: silences/band/decoded/loudness for this exact
    # file + parameters were already measured; no decode at all.
    # duration is in the key because the band branches (FFT window,
    # sustained-AC trim) are built from it.
    leg_key = _loudness_key(path)
    leg_cache_key = (leg_key, noise_db, audio_stream_index,
                     duration) if leg_key is not None else None
    leg_hit = _audio_cache_get(_AUDIO_LEG_CACHE, leg_cache_key)
    if leg_hit is not None:
        silences, loudness, decoded, band = leg_hit
        return (_copy_silences(silences), dict(loudness),
                decoded, dict(band))
    # Loudness already measured for this exact file (e.g. by the
    # audio check earlier in the same claim): only silences remain,
    # a plain decode without the 192kHz loudnorm resample. The
    # band branches still run: the cached loudnorm dict carries
    # no audible-band levels.
    hit = cached_loudness(path, audio_stream_index=audio_stream_index)
    sr, channels = _audio_stream_facts(path, audio_stream_index)
    # Past 64 channels ffmpeg cannot negotiate a layout for
    # loudnorm/afftfilt/aresample (loop-178); the combined graph
    # then fails and the sequential fallback stands, band
    # unmeasured, exactly as before.
    layout_measurable = channels <= 64
    branches = ["main"]
    main_chain = (f"astats,silencedetect=noise={noise_db}dB:d=0.35,"
                  "volumedetect@main")
    if hit is None:
        main_chain += ",loudnorm=I=-14:TP=-1:LRA=11:print_format=json"
    graph_parts = [f"[main]{main_chain}[out]"]
    if layout_measurable and sr and (
            not duration or duration * sr >= 128):
        win = 256
        while win * 2 <= min(4096, max(256, duration * sr)):
            win *= 2
        hi = min(17000.0, sr / 2) / (sr / 2)
        lo = 15.0 / (sr / 2)
        expr = f"if(gt(b/nb,{hi:.6f})+lt(b/nb,{lo:.6f}),0,{{}})"
        branches.append("aud")
        graph_parts.append(
            f"[aud]apad=pad_dur={2 * win / sr:.4f},"
            "highpass=f=20:poles=2,highpass=f=20:poles=2,"
            "highpass=f=20:poles=2,"
            "afftfilt=real='" + expr.format("re")
            + "':imag='" + expr.format("im")
            + f"':win_size={win}:win_func=blackman,"
              "volumedetect@audible,anullsink")
    if layout_measurable and duration >= 1.0:
        # Sustained AC (loop-203, mirrors checks): highpass,
        # then trim both edges; pure DC reads -79 dB here,
        # DC+quiet tone -37 dB. Edge trim 1s (quarter of short
        # files): ffmpeg 9 stereo AAC DC edge ringing lifted
        # the 0.3s-trim mean to -48.9 dB over the -50 line
        # while its true middle is -78..-85 dB (checks.py).
        edge = min(1.0, duration / 4)
        branches.append("mid")
        graph_parts.append(
            "[mid]highpass=f=20:poles=2,highpass=f=20:poles=2,"
            "highpass=f=20:poles=2,"
            f"atrim=start={edge:.3f}:end={duration - edge:.3f},"
            "asetpts=PTS-STARTPTS,volumedetect@mid,anullsink")
    if sr > 48000 and layout_measurable:
        branches.append("tp")
        graph_parts.append(
            f"[tp]aresample={min(sr * 4, 6144000)},"
            "aformat=sample_fmts=flt,astats@tp,anullsink")
    if channels == 2 and layout_measurable:
        # Mono fold-down (loop-217): antiphase stereo cancels
        # here while loudnorm/silencedetect read in-range
        # energy per channel. Stereo only -- a 5.1 downmix has
        # its own coefficients and quiet surrounds are legit.
        branches.append("mono")
        graph_parts.append(
            "[mono]pan=mono|c0=0.5*c0+0.5*c1,"
            "volumedetect@mono,anullsink")
    src = f"0:{audio_stream_index}" \
        if audio_stream_index is not None else "0:a"
    labels = "".join(f"[{b}]" for b in branches)
    graph = (f"[{src}]asplit={len(branches)}{labels};"
             + ";".join(graph_parts))
    cmd = [ffmpeg, "-hide_banner", "-nostats", "-i", path, "-vn",
           "-filter_complex", graph, "-map", "[out]",
           "-f", "null", "-"]
    key = _loudness_key(path)
    proc = run(cmd, timeout=1800)
    if proc.returncode != 0:
        return None
    decoded = _parse_decoded_seconds(proc.stderr)
    band = _parse_band_levels(proc.stderr)
    silences = _parse_silences(proc.stderr)
    if hit is not None:
        loudness = hit
    else:
        loudness = _parse_loudness(proc.stderr)
        store_loudness(path, loudness, expected_key=key,
                       audio_stream_index=audio_stream_index)
    if len(silences) <= _AUDIO_CACHE_MAX_SEGMENTS:
        _audio_cache_put(
            _AUDIO_LEG_CACHE, leg_cache_key,
            (_copy_silences(silences), dict(loudness), decoded,
             dict(band)), path, leg_key)
    return silences, loudness, decoded, band


# The video leg (freeze/black/scene/motion) and the audio-taste
# motion arc (mean abs frame diff per 0.5s at 64x64, checks.py) are
# two full decodes of the same file in one typical junk claim: the
# audio check pays the arc decode, then video-score's analyze pays
# the leg decode. Both are branches of one filter graph, so compute
# them together and cache both per file identity. Whoever runs
# first fills the cache; the other reuses it. The arc branch is
# only forced on the taste side when run_checks has registered
# that this claim needs both (expect_video_both) -- a taste-only
# claim keeps its plain, cheaper arc decode, and a score-only
# claim pays only the small fps/scale arc branch.
_VIDEO_LEG_CACHE: dict = {}
_MOTION_ARC_CACHE: dict = {}
_BOTH_EXPECTED: dict = {}
_VIDEO_CACHE_LOCK = threading.Lock()
_ARC_MAX_SAMPLES = 20000  # 10000s of 0.5s samples, as checks.py


def _copy_leg(leg: dict) -> dict:
    return {
        "freezes": [Segment(s.start, s.end) for s in leg["freezes"]],
        "blacks": [Segment(s.start, s.end) for s in leg["blacks"]],
        "scene_cuts": list(leg["scene_cuts"]),
        "motion_active_ratio": leg["motion_active_ratio"],
        "motion_mean": leg["motion_mean"],
        "decoded_seconds": leg.get("decoded_seconds"),
        "active_picture_ratio": leg.get("active_picture_ratio"),
        "bar_fraction": leg.get("bar_fraction"),
        "structural_max_diff": leg.get("structural_max_diff"),
        "structural_pair_fraction": leg.get(
            "structural_pair_fraction"),
        "decode_error_count": leg.get("decode_error_count"),
        "effective_fps": leg.get("effective_fps"),
        "duplicate_frame_ratio": leg.get("duplicate_frame_ratio"),
        "time_weighted_fps": leg.get("time_weighted_fps"),
        "max_frame_gap": leg.get("max_frame_gap"),
        "interlaced_ratio": leg.get("interlaced_ratio"),
        "y_low_fraction": leg.get("y_low_fraction"),
        "y_high_fraction": leg.get("y_high_fraction"),
        "y_16_fraction": leg.get("y_16_fraction"),
        "y_235_fraction": leg.get("y_235_fraction"),
    }


def cached_video_leg(path: str):
    key = _loudness_key(path)
    if key is None:
        return None
    with _VIDEO_CACHE_LOCK:
        hit = _VIDEO_LEG_CACHE.get(key)
    return _copy_leg(hit) if hit is not None else None


def _store_video_leg(path: str, leg: dict, expected_key=_UNSET) -> None:
    # expected_key: identity captured before decoding (see
    # store_loudness -- store-time keying poisons the cache under
    # a swapped-in file's identity).
    key = _loudness_key(path)
    if key is None or (expected_key is not _UNSET
                       and key != expected_key):
        return
    with _VIDEO_CACHE_LOCK:
        if len(_VIDEO_LEG_CACHE) > 128:
            _VIDEO_LEG_CACHE.clear()
        _VIDEO_LEG_CACHE[key] = _copy_leg(leg)


def cached_motion_arc(path: str):
    """Taste motion arc for this exact file, or None if unknown."""
    key = _loudness_key(path)
    if key is None:
        return None
    with _VIDEO_CACHE_LOCK:
        hit = _MOTION_ARC_CACHE.get(key)
    return list(hit) if hit is not None else None


def store_motion_arc(path: str, arc: list, expected_key=_UNSET) -> None:
    if len(arc) > _ARC_MAX_SAMPLES:
        return
    key = _loudness_key(path)
    if key is None or (expected_key is not _UNSET
                       and key != expected_key):
        return
    with _VIDEO_CACHE_LOCK:
        if len(_MOTION_ARC_CACHE) > 128:
            _MOTION_ARC_CACHE.clear()
        _MOTION_ARC_CACHE[key] = list(arc)


@contextlib.contextmanager
def expect_video_both(paths):
    """Register that the running claim needs BOTH the taste motion
    arc and the analyze video leg for these paths, so whichever
    check runs first computes both in one decode."""
    keys = [key for key in (_loudness_key(p) for p in paths)
            if key is not None]
    with _VIDEO_CACHE_LOCK:
        for key in keys:
            _BOTH_EXPECTED[key] = _BOTH_EXPECTED.get(key, 0) + 1
    try:
        yield
    finally:
        with _VIDEO_CACHE_LOCK:
            for key in keys:
                left = _BOTH_EXPECTED.get(key, 0) - 1
                if left > 0:
                    _BOTH_EXPECTED[key] = left
                else:
                    _BOTH_EXPECTED.pop(key, None)


def video_both_expected(path: str) -> bool:
    key = _loudness_key(path)
    if key is None:
        return False
    with _VIDEO_CACHE_LOCK:
        return _BOTH_EXPECTED.get(key, 0) > 0


def _arc_from_raw(raw: bytes) -> list:
    size = 64 * 64
    frames = [raw[i:i + size]
              for i in range(0, len(raw) - size + 1, size)]
    return [sum(map(abs, map(sub, frames[i], frames[i - 1]))) / size
            for i in range(1, len(frames))]


def _median(values):
    if not values:
        return None
    ordered = sorted(values)
    mid = len(ordered) // 2
    return ordered[mid] if len(ordered) % 2 else \
        (ordered[mid - 1] + ordered[mid]) / 2


def _uniform_bars(frame: bytes) -> float:
    """Uniform-bar fraction of one 64x64 gray frame (loop-257).

    Bars are solid rows/columns at the edges whose boundary the
    content crosses at the far edges too (letterbox content
    spans the full width; pillarbox the full height) -- that
    edge-touch test is what separates bars from a flat backdrop
    with a centred subject, whose boundary row still shows
    backdrop colour at the corners. Any bar colour counts:
    white letterbox bars are the same lie as black ones, and
    cropdetect's black mode cannot see them. Returns the
    larger of the horizontal (top+bottom) and vertical
    (left+right) bar fractions."""
    size = 64

    def line_stats(values):
        mean = sum(values) / size
        var = sum((v - mean) ** 2 for v in values) / size
        return mean, var ** 0.5

    def bars(lines, boundary_values):
        # lines: per-index pixel bytes; boundary_values(i) gives
        # the far-edge pixels of line i for the touch test.
        total = 0
        for start, step in ((0, 1), (size - 1, -1)):
            colour, spread = line_stats(lines[start])
            if spread >= 3:
                continue
            count = 0
            index = start
            while 0 <= index < size:
                mean, spread = line_stats(lines[index])
                if spread >= 3 or abs(mean - colour) >= 4:
                    break
                count += 1
                index += step
            if not count or not 0 <= index < size:
                continue
            edges = boundary_values(index)
            touched = sum(1 for v in edges
                          if abs(v - colour) > 24)
            if touched >= max(1, len(edges) // 2):
                total += count
        return total / size

    rows = [frame[y * size:(y + 1) * size] for y in range(size)]
    cols = [frame[x::size] for x in range(size)]
    horizontal = bars(rows, lambda y: rows[y][:4] + rows[y][-4:])
    vertical = bars(cols, lambda x: cols[x][:4] + cols[x][-4:])
    return max(horizontal, vertical)


def _picture_metrics_from_raw(raw: bytes) -> dict:
    """Picture-area + structural metrics from 64x64 gray samples.

    Same raw frames the taste arc already decodes (fps=2 squash;
    row/column/area fractions survive the squash). Active area
    is the median non-black (>24) bounding box; structural
    change is the mean-scaled 32x32 edge grid (brightness
    scaling cancels, as in the video check's not_static gate):
    the largest pairwise diff over an even subsample and the
    median fraction of cells changing hard between consecutive
    samples. Calibrated loop-257: junk-01/30 max diff
    0.57/0.51, clean test pattern 0.49, montage 1.64; frozen
    still + flashing box 0.088, + noise patch 0.009, +
    brightness flicker 0.03-0.21 with ~0 changed cells."""
    size = 64 * 64
    frames = [raw[i:i + size]
              for i in range(0, len(raw) - size + 1, size)]
    if len(frames) < 4:
        return {}
    active, bar_fracs, grids = [], [], []
    for frame in frames:
        rows = [y for y in range(64)
                if max(frame[y * 64:(y + 1) * 64]) > 24]
        cols = [x for x in range(64) if max(frame[x::64]) > 24]
        if rows and cols:
            active.append((rows[-1] - rows[0] + 1)
                          * (cols[-1] - cols[0] + 1) / size)
        bar_fracs.append(_uniform_bars(frame))
        cells = [0.0] * 1024
        counts = [0] * 1024
        for y in range(63):
            base = y * 64
            cell_row = (y // 2) * 32
            for x in range(63):
                i = base + x
                cell = cell_row + x // 2
                cells[cell] += (abs(frame[i + 1] - frame[i])
                                + abs(frame[i + 64] - frame[i]))
                counts[cell] += 1
        grid = [c / n for c, n in zip(cells, counts)]
        mean = sum(grid) / len(grid)
        grids.append([v / mean if mean else 0.0 for v in grid])
    pair_fracs = []
    for i in range(1, len(grids)):
        changed = sum(1 for a, b in zip(grids[i], grids[i - 1])
                      if abs(a - b) > 0.5)
        pair_fracs.append(changed / 1024)
    if len(grids) > 40:
        step = (len(grids) - 1) / 39
        sample = [grids[round(i * step)] for i in range(40)]
    else:
        sample = grids
    max_diff = 0.0
    for i in range(len(sample)):
        for j in range(i + 1, len(sample)):
            diff = sum(abs(a - b)
                       for a, b in zip(sample[i], sample[j])) / 1024
            if diff > max_diff:
                max_diff = diff
    return {
        "active_picture_ratio": _median(active),
        "bar_fraction": _median(bar_fracs),
        "structural_max_diff": max_diff,
        "structural_pair_fraction": _median(pair_fracs),
    }


# ------------------------------------------------ frame timing --
# Container fps is an average over timestamps, not a picture-change
# rate: 5 unique fps duplicated to 30, and 90fps for 1s + 18fps for
# 5s averaging 30, both scored 100 with frame-rate PASS (loop-296;
# the honest 5fps file fails that leg, so the disguise gained the
# points). Consecutive-frame diffs at 64x64 separate the two:
# duplicated frames differ by codec noise only (mean abs diff
# <=0.04 measured; a real step is >1), while flat animation with a
# small slow subject still changes most frames (junk-01/30:
# 88%/79% of diffs >0.05, effective 26/24fps at 30 container).
# Temporal grain over duplicated frames defeats the exact-
# duplicate test (diff ~0.35) -- that is a film-grain look over
# stop-motion, and structural-change already judges grain over a
# still; named as a known limit, not chased with a blur threshold
# that reads the junk anchors as duplicates.
_DUPLICATE_DIFF_MAX = 0.05


def _parse_frame_timing(err: str, duration: float = 0.0) -> dict:
    """Unique-fps / VFR metrics from the metadata@unique series.

    Each entry pairs a frame pts_time with the mean abs diff from
    the previous frame (tblend difference + signalstats YAVG).
    Effective fps counts distinct pictures per container second;
    time-weighted fps is 1/(time-weighted median frame interval),
    so a burst cannot average away a slow majority runtime.
    """
    pairs = []
    pending = None
    for line in err.splitlines():
        if "metadata@unique" not in line:
            continue
        match = re.search(r"pts_time:([\d.]+)", line)
        if match:
            pending = float(match.group(1))
            continue
        match = re.search(
            r"lavfi\.signalstats\.YAVG=([\d.eE+-]+)", line)
        if match and pending is not None:
            pairs.append((pending, float(match.group(1))))
            pending = None
    if len(pairs) < 8:
        return {}
    diffs = [diff for _pts, diff in pairs]
    unique = sum(1 for diff in diffs if diff > _DUPLICATE_DIFF_MAX)
    span = duration or (pairs[-1][0] if pairs[-1][0] > 0 else 0.0)
    metrics = {
        "duplicate_frame_ratio": 1.0 - unique / len(diffs),
    }
    # Judder shape (vis/dec17-3): smooth motion changes every
    # frame by a similar amount (active-diff CV ~0.04 measured
    # on a constant-velocity subject); jump-and-hold motion
    # concentrates change into sparse large diffs between
    # duplicates (CV ~0.19, duplicate ratio 0.75). CV over
    # active diffs only, so intentional animation on twos
    # (equal jumps, CV low) is not branded judder by this
    # alone -- the score leg requires both signals.
    active = [diff for diff in diffs
              if diff > _DUPLICATE_DIFF_MAX]
    if len(active) >= 10:
        mean_active = sum(active) / len(active)
        if mean_active > 0:
            var = sum((diff - mean_active) ** 2
                      for diff in active) / len(active)
            metrics["motion_diff_cv"] = \
                math.sqrt(var) / mean_active
    if len(diffs) >= 10:
        mean_diff = sum(diffs) / len(diffs)
        denom = sum((diff - mean_diff) ** 2 for diff in diffs)
        if denom > 0:
            metrics["motion_diff_autocorr"] = sum(
                (diffs[i] - mean_diff)
                * (diffs[i - 1] - mean_diff)
                for i in range(1, len(diffs))) / denom
    if span > 0:
        # +1: the first picture has no predecessor diff.
        metrics["effective_fps"] = (unique + 1) / span
    intervals = [b[0] - a[0] for a, b in zip(pairs, pairs[1:])
                 if b[0] > a[0]]
    if intervals:
        metrics["max_frame_gap"] = max(intervals)
        ordered = sorted(intervals)
        total = sum(ordered)
        cumulative = 0.0
        median_interval = ordered[-1]
        for interval in ordered:
            cumulative += interval
            if cumulative >= total / 2:
                median_interval = interval
                break
        if median_interval > 0:
            metrics["time_weighted_fps"] = 1.0 / median_interval
    return metrics


def _parse_idet(err: str) -> dict:
    """Interlaced share from idet's multi-frame summary.

    idet prints an all-zero summary at init and the real one at
    EOF; the last line wins. Undetermined frames (flat animation
    gives idet nothing to judge) leave the denominator: the ratio
    is over frames idet could classify, and fewer than 10 such
    frames is unmeasured, not progressive.
    """
    found = re.findall(
        r"Multi frame detection:\s+TFF:\s*(\d+)\s+BFF:\s*(\d+)"
        r"\s+Progressive:\s*(\d+)\s+Undetermined:\s*(\d+)", err)
    if not found:
        return {}
    tff, bff, progressive, _undetermined = (
        int(value) for value in found[-1])
    determined = tff + bff + progressive
    if determined < 10:
        return {}
    return {"interlaced_ratio": (tff + bff) / determined}


def _parse_y_range(err: str) -> dict:
    """Y-plane boundary fractions from the lut/signalstats series.

    Each series' YAVG/255 is the sampled fraction of pixels at
    that boundary (Y<=8, Y>=248, Y==16, Y==235) over 0.5s
    samples of a 64x64 squash -- large-area blacks/whites (the
    pileups a range mis-tag creates) survive the squash, codec
    ringing at edges does not reach the 2% bar the score uses.
    """
    metrics = {}
    for name, field in (("ylow", "y_low_fraction"),
                        ("yhigh", "y_high_fraction"),
                        ("y16", "y_16_fraction"),
                        ("y235", "y_235_fraction")):
        values = _named_series(err, name, "YAVG")
        if values:
            metrics[field] = sum(values) / len(values) / 255.0
    return metrics


def _yuv_pix_fmt(pix_fmt: str) -> bool:
    """True when extractplanes=y is safe on this pixel format.

    Alpha formats are premultiplied to rgba before the split, and
    RGB/unknown formats have no Y plane to extract -- either would
    fail the whole combined graph into the sequential fallback.
    """
    fmt = (pix_fmt or "").lower()
    # 8-bit only: the lut boundary values (8/16/235/248) are
    # 8-bit luma codes; on a 10-bit plane they read as a
    # full-range pileup that is not there (loop-296 probe).
    if any(depth in fmt for depth in ("10", "12", "14", "16")):
        return False
    return bool(fmt) and not pix_fmt_has_alpha(fmt) and fmt.startswith(
        ("yuv", "nv", "p0", "p1", "gray", "y8", "ya"))


def _timing_branches(label: str, pix_fmt) -> str:
    """Graph fragment: unique-frame timing (+ Y range) branches.

    ``label`` is the split output to consume; the fragment ends
    with nullsinks and no trailing separator. The range branch
    only rides YUV formats (see _yuv_pix_fmt).
    """
    unique = (f"[{label}]scale=64:64,format=gray,"
              "tblend=all_mode=difference,signalstats,"
              "metadata@unique=print:key=lavfi.signalstats.YAVG,"
              "nullsink")
    if not _yuv_pix_fmt(pix_fmt or ""):
        return unique
    return (
        f"[{label}]split=2[tu][tr];"
        "[tu]scale=64:64,format=gray,"
        "tblend=all_mode=difference,signalstats,"
        "metadata@unique=print:key=lavfi.signalstats.YAVG,nullsink;"
        "[tr]fps=2,extractplanes=y,scale=64:64,split=4[ra][rb][rc][rd];"
        "[ra]lut=y='if(lte(val,8),255,0)',signalstats,"
        "metadata@ylow=print:key=lavfi.signalstats.YAVG,nullsink;"
        "[rb]lut=y='if(gte(val,248),255,0)',signalstats,"
        "metadata@yhigh=print:key=lavfi.signalstats.YAVG,nullsink;"
        "[rc]lut=y='if(eq(val,16),255,0)',signalstats,"
        "metadata@y16=print:key=lavfi.signalstats.YAVG,nullsink;"
        "[rd]lut=y='if(eq(val,235),255,0)',signalstats,"
        "metadata@y235=print:key=lavfi.signalstats.YAVG,nullsink")


# Standalone timing measurements (the video check's min_fps gate)
# share the combined decode's results through this cache, keyed by
# file identity like the video leg; a standalone decode fills it
# without poisoning the leg cache with a partial leg.
_TIMING_CACHE: dict = {}


def _store_timing(path: str, metrics: dict, expected_key=_UNSET):
    if not metrics:
        return
    key = _loudness_key(path)
    if key is None or (expected_key is not _UNSET
                       and key != expected_key):
        return
    with _VIDEO_CACHE_LOCK:
        if len(_TIMING_CACHE) > 128:
            _TIMING_CACHE.clear()
        _TIMING_CACHE[key] = dict(metrics)


def frame_timing_metrics(path: str, stream_index=None, pix_fmt=None,
                         duration: float = 0.0,
                         timeout: int = 600) -> dict:
    """Effective/unique fps + VFR metrics for one file (cached).

    The video check's min_fps judged avg_frame_rate alone, so a
    2-5 unique-fps slideshow duplicated into a 30fps container
    satisfied min_fps 24 (loop-296). One 64x64 decode measures
    the picture-change rate; the score's combined decode fills
    the same cache, so a claim carrying both checks pays once
    whichever runs first. {} when unmeasurable.
    """
    key = _loudness_key(path)
    if key is not None:
        with _VIDEO_CACHE_LOCK:
            hit = _TIMING_CACHE.get(key)
        if hit is not None:
            return dict(hit)
    leg = cached_video_leg(path)
    if leg is not None and leg.get("effective_fps") is not None:
        metrics = {field: leg.get(field) for field in (
            "effective_fps", "duplicate_frame_ratio",
            "time_weighted_fps", "max_frame_gap",
            "motion_diff_cv", "motion_diff_autocorr")
            if leg.get(field) is not None}
        _store_timing(path, metrics, expected_key=key)
        return metrics
    if stream_index is None and pix_fmt is None:
        stream_index, pix_fmt = _stream_selection(path)
    src = f"0:{stream_index}" if stream_index is not None else "0:v"
    graph = (f"[{src}]{_alpha_prefix(pix_fmt or '')}"
             "scale=64:64,format=gray,"
             "tblend=all_mode=difference,signalstats,"
             "metadata@unique=print:key=lavfi.signalstats.YAVG,"
             "nullsink")
    ffmpeg = require("ffmpeg")
    proc = subprocess.run(
        [ffmpeg, "-hide_banner", "-nostats", "-i", path,
         "-filter_complex", graph, "-an", "-f", "null", "-"],
        capture_output=True, timeout=timeout, env=safe_env())
    if proc.returncode != 0:
        return {}
    metrics = _parse_frame_timing(
        proc.stderr.decode("utf-8", "replace"), duration)
    _store_timing(path, metrics, expected_key=key)
    return metrics


def _combined_video(path: str, timeout: int = 1800,
                    duration: float = 0.0, stream_index=None,
                    pix_fmt=None):
    """(video leg, motion arc | None) from ONE decode, or None.

    Freeze/black/scene share one branch: freezedetect and
    blackdetect pass frames through unmodified, so chaining them
    (then scale+scdet) feeds every filter the exact frames its
    separate split branch saw -- identical reports, two fewer
    full-res frame copies than split=4. The motion-signalstats
    branch and the 64x64 taste-arc branch split off the same
    decode. Arc is None only for very long files, where holding
    the raw arc in memory is not worth it. Singleflight per file:
    parallel audio/video-score checks share one decode.
    """
    key = _loudness_key(path)
    lock = key_lock(("video-leg", key)) if key is not None \
        else contextlib.nullcontext()
    with lock:
        leg = cached_video_leg(path)
        arc = cached_motion_arc(path)
        if leg is not None and arc is not None:
            return leg, arc
        ffmpeg = require("ffmpeg")
        if not duration:
            # Hint only, from an ffprobe some earlier check paid
            # for; never probe just to size the arc branch.
            hint = cached_raw_ffprobe(path)
            if hint:
                duration = container_span(hint)
        if stream_index is None and pix_fmt is None:
            stream_index, pix_fmt = _stream_selection(path)
        src = f"0:{stream_index}" if stream_index is not None \
            else "0:v"
        want_arc = not duration or duration * 2 <= _ARC_MAX_SAMPLES
        # Frame-timing branch (loop-296): one metadata line per
        # frame, so bound it like the arc -- past 15 minutes the
        # timing legs read unmeasured rather than flooding stderr.
        want_timing = not duration or duration <= 900
        labels = ["a", "d"] + (["e"] if want_arc else []) \
            + (["t"] if want_timing else [])
        graph = (f"[{src}]{_alpha_prefix(pix_fmt or '')}"
                 f"split={len(labels)}"
                 + "".join(f"[{label}]" for label in labels)
                 + ";"
                 # idet judges native fields before the detect
                 # scale can halve them away; it passes frames
                 # through unmodified (loop-296).
                 + "[a]idet," + _DETECT_SCALE
                   + "freezedetect=n=-60dB:d=1.0,"
                   "blackdetect=d=0.1:pix_th=0.10,"
                   "scale=270:-2,scdet=t=10.0:s=1,nullsink;"
                 + _motion_graph("d", "vout")
                 + (";[e]fps=2,scale=64:64,format=gray[arc]"
                    if want_arc else "")
                 + (";" + _timing_branches("t", pix_fmt)
                    if want_timing else ""))
        cmd = [ffmpeg, "-hide_banner", "-nostats", "-i", path,
               "-filter_complex", graph, "-map", "[vout]", "-an",
               "-f", "null", "-"]
        if want_arc:
            cmd += ["-map", "[arc]", "-f", "rawvideo", "-"]
        proc = subprocess.run(cmd, capture_output=True,
                              timeout=timeout, env=safe_env())
        if proc.returncode != 0:
            return None
        err = proc.stderr.decode("utf-8", "replace")
        motion_active, motion_mean = _parse_motion(err)
        if not duration and "freeze_start" in err:
            # An EOF freeze needs the container duration to close
            # (freezedetect emits no freeze_end there); probe only
            # in that case, the arc sizing above stays hint-only.
            duration = _probe_duration(path)
        leg = {
            "freezes": _parse_freezes(err, duration),
            "blacks": _parse_blacks(err),
            "scene_cuts": _parse_scene_cuts(err),
            "motion_active_ratio": motion_active,
            "motion_mean": motion_mean,
            "decoded_seconds": _parse_decoded_seconds(err),
            # Decoder errors + picture metrics ride this decode
            # (loop-257): no extra pass.
            "decode_error_count": count_decode_errors(err),
        }
        if want_arc:
            leg.update(_picture_metrics_from_raw(proc.stdout))
        # Timing/field/range metrics ride this decode (loop-296).
        timing = _parse_frame_timing(err, duration) \
            if want_timing else {}
        leg.update(timing)
        leg.update(_parse_idet(err))
        if want_timing:
            leg.update(_parse_y_range(err))
        _store_timing(path, timing, expected_key=key)
        _store_video_leg(path, leg, expected_key=key)
        arc = _arc_from_raw(proc.stdout) if want_arc else None
        if arc is not None:
            store_motion_arc(path, arc, expected_key=key)
        return leg, arc


def _analyze_video_combined(path: str, timeout: int = 1800,
                            duration: float = 0.0, stream_index=None,
                            pix_fmt=None):
    """Freeze/black/scene/motion in ONE decode (was four full passes).

    Returns a dict or None on failure, so the caller can fall back
    to sequential detectors. Also fills the motion-arc cache.
    """
    combined = _combined_video(path, timeout=timeout,
                                duration=duration,
                                stream_index=stream_index,
                                pix_fmt=pix_fmt)
    return combined[0] if combined is not None else None


def combined_motion_arc(path: str, timeout: int):
    """Motion arc via the combined decode (caching the video leg
    for a later video-score), or None if that graph failed and
    the caller should fall back to the plain arc decode."""
    arc = cached_motion_arc(path)
    if arc is not None:
        return arc
    combined = _combined_video(path, timeout=timeout)
    return combined[1] if combined is not None else None


def _silences_loudness_decoded(path: str, duration: float = 0.0,
                               noise_db: float = -35.0,
                               audio_stream_index=None) -> tuple:
    """(silences, loudness, decoded_seconds, band), rescue below.

    silencedetect at a fixed -35dB calls a whole quiet-but-audible
    recording (peak -44dBFS, say) dead air: the score fails it as
    100% silence and fix promises to cut speech it would only
    loudnorm. When >=90% of the runtime reads silent yet the
    loudness pass proves audible sound (integrated > -60 LUFS),
    re-detect at a threshold below the actual peak. The same rescue
    applies whenever the peak itself sits at/below the threshold:
    then every sample is "silence" by construction and the reading
    cannot distinguish speech from gaps — and the >=90% test alone
    misses it when the container outlasts the audio (a VFR concat
    whose video stream runs 5s over 4s of quiet audio read 80%
    silent, so fix cut the file to a 1.1s stub). True silence
    (integrated -inf) keeps the original reading.
    """
    if audio_stream_index is None:
        audio_stream_index = _audio_stream_selection(path)
    combined = _analyze_audio_combined(
        path, noise_db, audio_stream_index=audio_stream_index,
        duration=duration)
    decoded = None
    band = {}
    if combined is None:  # combined graph failed: sequential path
        silences = detect_silences(
            path, noise_db=noise_db,
            audio_stream_index=audio_stream_index)
        loudness = measure_loudness(
            path, audio_stream_index=audio_stream_index)
    else:
        silences, loudness, decoded, band = combined
    total = sum(s.duration for s in silences)
    try:
        integrated = float(loudness.get("input_i"))
        peak = float(loudness.get("input_tp"))
    except (TypeError, ValueError):
        return silences, loudness, decoded, band
    if (integrated > -60.0 and peak > -60.0
            and not _band_verdict(
                band.get("mean_volume_db"),
                band.get("audible_mean_db"), duration,
                sustained_db=band.get("sustained_ac_mean_db"),
                dc_dominance=band.get("dc_dominance"))
            and ((duration and total >= 0.9 * duration)
                 or peak <= noise_db)):
        quieter = max(-60.0, min(noise_db, peak - 20.0))
        if quieter < noise_db:
            silences = detect_silences(
                path, noise_db=quieter,
                audio_stream_index=audio_stream_index)
    return silences, loudness, decoded, band


def silences_and_loudness(path: str, duration: float = 0.0,
                          noise_db: float = -35.0,
                          audio_stream_index=None) -> tuple:
    """(silences, loudness); see _silences_loudness_decoded."""
    silences, loudness, _decoded, _band = \
        _silences_loudness_decoded(
            path, duration=duration, noise_db=noise_db,
            audio_stream_index=audio_stream_index)
    return silences, loudness


def detect_picture_metrics(path: str, stream_index=None,
                           pix_fmt=None) -> dict:
    """Picture metrics + decode errors, standalone (fallback).

    The combined graph measures these from its arc branch; when
    that graph fails, one small fps=2/64x64 decode still judges
    them instead of leaving the legs unmeasured (loop-257)."""
    if stream_index is None and pix_fmt is None:
        stream_index, pix_fmt = _stream_selection(path)
    src = f"0:{stream_index}" if stream_index is not None else "0:v"
    graph = (f"[{src}]{_alpha_prefix(pix_fmt or '')}"
             "fps=2,scale=64:64,format=gray[vout]")
    ffmpeg = require("ffmpeg")
    proc = subprocess.run(
        [ffmpeg, "-hide_banner", "-nostats", "-i", path,
         "-filter_complex", graph, "-map", "[vout]", "-an",
         "-f", "rawvideo", "-"],
        capture_output=True, timeout=1800, env=safe_env())
    metrics = _picture_metrics_from_raw(proc.stdout)
    metrics["decode_error_count"] = count_decode_errors(
        proc.stderr.decode("utf-8", "replace"))
    return metrics


def _analyze_video_leg(path: str, duration: float = 0.0,
                       stream_index=None, pix_fmt=None) -> dict:
    cached = cached_video_leg(path)
    if cached is not None:
        return cached
    key = _loudness_key(path)
    combined = _analyze_video_combined(
        path, duration=duration, stream_index=stream_index,
        pix_fmt=pix_fmt)
    if combined is not None:
        return combined
    # combined graph failed: sequential path, original detector order
    freezes = detect_freezes(path, duration=duration,
                             stream_index=stream_index,
                             pix_fmt=pix_fmt)
    blacks = detect_blacks(path, stream_index=stream_index,
                           pix_fmt=pix_fmt)
    scene_cuts = detect_scene_cuts(path, stream_index=stream_index,
                                   pix_fmt=pix_fmt)
    motion_active, motion_mean = detect_motion(
        path, stream_index=stream_index, pix_fmt=pix_fmt)
    leg = {
        "freezes": freezes,
        "blacks": blacks,
        "scene_cuts": scene_cuts,
        "motion_active_ratio": motion_active,
        "motion_mean": motion_mean,
    }
    leg.update(detect_picture_metrics(
        path, stream_index=stream_index, pix_fmt=pix_fmt))
    # Timing/field/range (loop-296) in one more small decode:
    # the fallback is already sequential, and leaving the legs
    # unmeasured only here would make the graph failure a way
    # around them.
    try:
        src = f"0:{stream_index}" if stream_index is not None \
            else "0:v"
        graph = (f"[{src}]{_alpha_prefix(pix_fmt or '')}"
                 "split=2[ia][t];[ia]idet,nullsink;"
                 + _timing_branches("t", pix_fmt))
        proc = subprocess.run(
            [require("ffmpeg"), "-hide_banner", "-nostats",
             "-i", path, "-filter_complex", graph, "-an",
             "-f", "null", "-"],
            capture_output=True, timeout=1800, env=safe_env())
        if proc.returncode == 0:
            err = proc.stderr.decode("utf-8", "replace")
            timing = _parse_frame_timing(err, duration)
            leg.update(timing)
            leg.update(_parse_idet(err))
            leg.update(_parse_y_range(err))
            _store_timing(path, timing, expected_key=key)
    except Exception:
        pass
    _store_video_leg(path, leg, expected_key=key)
    return leg


_SRT_TIME = re.compile(
    r"(\d+):(\d\d):(\d\d)[,.](\d+)\s*-->\s*"
    r"(\d+):(\d\d):(\d\d)[,.](\d+)")


def _ass_cues(text: str, duration: float):
    """(visible cues, invisible count) from ASS/SSA text.

    SRT conversion strips ASS styling, so a track whose every
    cue carried ``{\\alpha&HFF&}`` (fully transparent) measured
    100% caption coverage and scored 100 while viewers saw no
    captions at all (loop-217). A cue earns no credit when its
    style or overrides make it invisible: primary alpha >=
    0xC0 (style colour or \\alpha/\\1a override), font size or
    scale 0, \\pos/\\move parked outside the play resolution,
    or drawing mode (\\p1: the "text" is vector coordinates).
    Loop-257 variants of the same lie: a 1px font (\\fs1 at
    720x1280, or a tiny style size/scale), \\clip to a sliver or
    \\iclip over the whole frame, margins pushing the cue off
    the play area, a fade-in longer than the cue itself, and
    opaque-box style whose text colour equals the box colour.
    Partial transparency, karaoke and positioning inside the
    frame stay credited -- this judges invisibility, not taste.
    """
    play_w, play_h = 0.0, 0.0
    styles = {}          # name -> invisible bool
    style_format = None
    event_format = None
    cues, invisible = [], 0

    def _alpha_of(colour: str):
        m = re.search(r"&H([0-9A-Fa-f]{8})", colour or "")
        return int(m.group(1)[:2], 16) if m else 0

    for line in text.splitlines():
        line = line.strip()
        if line.lower().startswith("playresx:"):
            try:
                play_w = float(line.split(":", 1)[1])
            except ValueError:
                pass
        elif line.lower().startswith("playresy:"):
            try:
                play_h = float(line.split(":", 1)[1])
            except ValueError:
                pass
        elif line.startswith("Format:"):
            fields = [f.strip().lower()
                      for f in line[7:].split(",")]
            if "primarycolour" in fields or "primarycolor" in fields:
                style_format = fields
            elif "start" in fields and "text" in fields:
                event_format = fields
        elif line.startswith("Style:") and style_format:
            values = [v.strip() for v in
                      line[6:].split(",", len(style_format) - 1)]
            row = dict(zip(style_format, values))
            colour = row.get("primarycolour") \
                or row.get("primarycolor") or ""
            back = row.get("backcolour") \
                or row.get("backcolor") or ""
            def _num(key, default):
                try:
                    return float(row.get(key) or default)
                except ValueError:
                    return float(default)
            size = _num("fontsize", 1)
            scale_x = _num("scalex", 100)
            scale_y = _num("scaley", 100)
            # Opaque-box style (BorderStyle 3) with text the
            # same colour as its box: glyphs on identical fill.
            def _rgb(colour_value):
                m = re.search(r"&H([0-9A-Fa-f]{8})",
                              colour_value or "")
                return m.group(1)[2:].upper() if m else None
            boxed = (_num("borderstyle", 1) == 3
                     and _rgb(colour) is not None
                     and _rgb(colour) == _rgb(back)
                     and _alpha_of(back) < 0xC0)
            styles[row.get("name", "")] = {
                "hidden": (_alpha_of(colour) >= 0xC0 or size <= 0
                           or scale_x <= 0 or scale_y <= 0
                           or boxed),
                "size": size, "scale_x": scale_x,
                "scale_y": scale_y,
                "margin_l": _num("marginl", 0),
                "margin_r": _num("marginr", 0),
                "margin_v": _num("marginv", 0),
            }
        elif line.startswith("Dialogue:") and event_format:
            values = line[9:].split(",", len(event_format) - 1)
            if len(values) < len(event_format):
                continue
            row = dict(zip(event_format,
                           [v.strip() for v in values]))
            raw_text = row.get("text", "")

            def _time(value):
                m = re.match(r"(\d+):(\d\d):(\d\d)[.,](\d+)",
                             value or "")
                if not m:
                    return None
                h, mi, s, frac = m.groups()
                return (int(h) * 3600 + int(mi) * 60 + int(s)
                        + int(frac) / 10 ** len(frac))

            start, end = _time(row.get("start")), _time(row.get("end"))
            if start is None or end is None:
                continue
            overrides = " ".join(re.findall(r"\{[^}]*\}", raw_text))
            style = styles.get(row.get("style", "")) or {}
            hidden = bool(style.get("hidden"))
            # Effective font height under ~1% of the play height
            # is a few pixels on a phone: present in the track,
            # unreadable on screen (loop-257). PlayRes defaults
            # to 384x288 in ASS when the script omits it.
            ref_h = play_h or 288.0
            ref_w = play_w or 384.0
            eff_size = style.get("size", 48) \
                * style.get("scale_y", 100) / 100.0
            if eff_size < ref_h * 0.01:
                hidden = True
            for tag in re.findall(
                    r"\\(?:alpha|1a)&H([0-9A-Fa-f]{2})&", overrides):
                if int(tag, 16) >= 0xC0:
                    hidden = True
            if re.search(r"\\p[1-9]", overrides):
                hidden = True
            m = re.search(r"\\fs(-?[\d.]+)", overrides)
            if m and float(m.group(1)) < ref_h * 0.01:
                hidden = True
            m = re.search(r"\\fscx(-?[\d.]+)", overrides)
            if m and float(m.group(1)) < 10:
                hidden = True
            m = re.search(r"\\fscy(-?[\d.]+)", overrides)
            if m:
                base = re.search(r"\\fs(-?[\d.]+)", overrides)
                font = float(base.group(1)) if base \
                    else style.get("size", 48)
                if font * float(m.group(1)) / 100.0 \
                        < ref_h * 0.01:
                    hidden = True
            # Clip to a sliver / inverse-clip over everything.
            clip = re.search(
                r"\\(i?clip)\(\s*(-?[\d.]+)\s*,\s*(-?[\d.]+)"
                r"\s*,\s*(-?[\d.]+)\s*,\s*(-?[\d.]+)\s*\)",
                overrides)
            if clip:
                x1, y1, x2, y2 = (float(clip.group(i))
                                  for i in range(2, 6))
                clip_w, clip_h = abs(x2 - x1), abs(y2 - y1)
                if clip.group(1) == "clip" and (
                        clip_w < ref_w * 0.02
                        or clip_h < ref_h * 0.01):
                    hidden = True
                if clip.group(1) == "iclip" and \
                        clip_w >= ref_w * 0.95 \
                        and clip_h >= ref_h * 0.95:
                    hidden = True
            # Margins that push the cue off the play area
            # (event margins override the style's when nonzero).
            def _margin(key, style_key):
                try:
                    value = float(row.get(key) or 0)
                except ValueError:
                    value = 0.0
                return value or style.get(style_key, 0)
            if _margin("marginv", "margin_v") >= ref_h \
                    or _margin("marginl", "margin_l") \
                    + _margin("marginr", "margin_r") >= ref_w:
                hidden = True
            # A fade-in at least as long as the cue never
            # reaches full opacity; \fade with a transparent
            # middle plateau likewise.
            cue_ms = max(0.0, (end - start) * 1000)
            fad = re.search(r"\\fad\(\s*([\d.]+)\s*,", overrides)
            if fad and float(fad.group(1)) >= cue_ms > 0:
                hidden = True
            fade = re.search(
                r"\\fade\(\s*\d+\s*,\s*(\d+)\s*,", overrides)
            if fade and int(fade.group(1)) >= 0xC0:
                hidden = True
            def _offscreen(x, y):
                return not (-0.1 * ref_w <= x <= 1.1 * ref_w
                            and -0.1 * ref_h <= y <= 1.1 * ref_h)
            pos = re.search(
                r"\\pos\(\s*(-?[\d.]+)\s*,\s*(-?[\d.]+)",
                overrides)
            if pos and play_w and play_h and _offscreen(
                    float(pos.group(1)), float(pos.group(2))):
                hidden = True
            move = re.search(
                r"\\move\(\s*(-?[\d.]+)\s*,\s*(-?[\d.]+)"
                r"\s*,\s*(-?[\d.]+)\s*,\s*(-?[\d.]+)",
                overrides)
            # Moving in from off-screen is visible; parked
            # off-screen at both ends is not.
            if move and play_w and play_h and _offscreen(
                    float(move.group(1)), float(move.group(2))) \
                    and _offscreen(float(move.group(3)),
                                   float(move.group(4))):
                hidden = True
            plain = re.sub(r"\{[^}]*\}", " ", raw_text)
            plain = plain.replace("\\N", " ").replace("\\n", " ") \
                .replace("\\h", " ")
            letters = sum(1 for ch in plain if ch.isalnum())
            start, end = max(0.0, start), min(duration, end)
            if letters < 2 or end <= start:
                continue
            if hidden:
                invisible += 1
            else:
                cues.append((start, end, letters))
    return cues, invisible


def _subtitle_coverage(info: MediaInfo, silences: list):
    """(coverage|None, cues, chars, invisible) for the judged track.

    Decodes the track to SRT text and measures cue spans that
    carry real text against the non-silent (speech) seconds.
    Coverage is cue time INTERSECTED with speech: cue seconds
    over silence are not captioned speech -- a track whose only
    cue covered the silent second half measured 100% of speech
    captioned while the spoken half had no captions at all
    (loop-191). Text density likewise credits only chars for
    the cue portion that newly covers speech (serialized, so
    overlapping duplicate cues and post-runtime cues add
    nothing), capped at a readable 30 chars/s of that portion:
    a full-span "hi" plus a 0.1s cue carrying 600 chars is not
    captions. The density bar itself is unchanged (6 chars per
    speech-second is a very slow speaker; narration captions
    run ~12). Bitmap subtitle codecs cannot convert to text and
    return None -- unmeasured, never credited. ASS/SSA tracks
    decode as ASS, not SRT: SRT conversion strips styling, so
    fully transparent / off-screen / zero-size cues measured
    100% coverage while showing nothing (loop-217); invisible
    cues earn no credit and are counted in the receipt.
    ``chars`` returned is the credited count."""
    index = getattr(info, "subtitle_stream_index", None)
    if index is None or not info.duration:
        return None, 0, 0, 0
    ffmpeg = require("ffmpeg")
    is_ass = (getattr(info, "subtitle_codec", "") or "").lower() \
        in ("ass", "ssa")
    try:
        proc = run([ffmpeg, "-hide_banner", "-nostats", "-v", "error",
                    "-i", info.path, "-map", f"0:{index}",
                    "-f", "ass" if is_ass else "srt", "pipe:1"],
                   timeout=300)
    except Exception:
        return None, 0, 0, 0
    if proc.returncode != 0:
        return None, 0, 0, 0
    # A text track that decodes cleanly to no cues is measured
    # 0% coverage, not unmeasured (loop-296): an empty ASS track
    # read as "not text-measurable" in the receipt, the same
    # wording as a bitmap track nobody could read. Bitmap codecs
    # stay None -- conversion failure there proves nothing.
    text_codec = (getattr(info, "subtitle_codec", "")
                  or "").lower() in (
        "ass", "ssa", "subrip", "srt", "mov_text", "webvtt",
        "text", "stl", "microdvd", "mpl2", "pjs", "vplayer",
        "jacosub", "sami", "realtext", "subviewer", "subviewer1")
    if is_ass:
        cues, invisible = _ass_cues(proc.stdout, info.duration)
        if not cues:
            # A track of only invisible cues is measured 0%
            # coverage, not unmeasured: the text exists, the
            # viewer just cannot see it. An empty track likewise.
            return 0.0, 0, 0, invisible
    else:
        invisible = 0
        if "-->" not in proc.stdout:
            return (0.0, 0, 0, 0) if text_codec \
                else (None, 0, 0, 0)
        cues = []  # (start, end, letters), clipped to the runtime
    for block in ([] if is_ass
                  else re.split(r"\n\s*\n", proc.stdout)):
        match = _SRT_TIME.search(block)
        if not match:
            continue
        g = [int(x) for x in match.groups()]
        start = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000
        end = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000
        text = block[match.end():]
        text = re.sub(r"<[^>]+>|\{[^}]*\}", " ", text)
        # HTML entities are not caption letters: a cue of
        # &nbsp;&nbsp; counted its entity names as text.
        text = re.sub(r"&(?:#\d+|#x[0-9A-Fa-f]+|\w+);", " ", text)
        letters = sum(1 for ch in text if ch.isalnum())
        start, end = max(0.0, start), min(info.duration, end)
        if letters < 2 or end <= start:
            continue
        cues.append((start, end, letters))
    if not cues:
        return 0.0, 0, 0, invisible
    # Speech intervals: complement of the (merged, clipped)
    # silences inside the runtime.
    quiet = []
    for seg in sorted(silences, key=lambda s: s.start):
        start, end = max(0.0, seg.start), min(info.duration, seg.end)
        if end <= start:
            continue
        if quiet and start <= quiet[-1][1]:
            quiet[-1] = (quiet[-1][0], max(quiet[-1][1], end))
        else:
            quiet.append((start, end))
    speech_spans, cursor = [], 0.0
    for start, end in quiet:
        if start > cursor:
            speech_spans.append((cursor, start))
        cursor = max(cursor, end)
    if cursor < info.duration:
        speech_spans.append((cursor, info.duration))

    def _overlap(a_start, a_end, spans):
        return sum(max(0.0, min(a_end, end) - max(a_start, start))
                   for start, end in spans)

    # Serialized credit: each cue earns coverage/chars only for
    # speech seconds no earlier cue already covered, so stacked
    # duplicates cannot multiply density and cues over silence
    # earn nothing.
    claimed = []  # merged cue∩speech intervals already credited
    covered, chars = 0.0, 0.0
    for start, end, letters in sorted(cues):
        pieces = []
        for s_start, s_end in speech_spans:
            piece = (max(start, s_start), min(end, s_end))
            if piece[1] > piece[0]:
                pieces.append(piece)
        fresh = sum(piece[1] - piece[0] for piece in pieces) \
            - sum(_overlap(p[0], p[1], claimed) for p in pieces)
        fresh = max(0.0, fresh)
        if fresh > 0:
            covered += fresh
            credited = letters * fresh / (end - start)
            chars += min(credited, 30.0 * fresh + 5.0)
            claimed = sorted(claimed + pieces)
            merged = []
            for piece in claimed:
                if merged and piece[0] <= merged[-1][1]:
                    merged[-1] = (merged[-1][0],
                                  max(merged[-1][1], piece[1]))
                else:
                    merged.append(piece)
            claimed = merged
    speech = info.duration - sum(end - start
                                  for start, end in quiet)
    speech = min(info.duration, max(speech, info.duration * 0.25))
    coverage = min(covered / speech, chars / (6.0 * speech), 1.0)
    return coverage, len(cues), int(round(chars)), invisible


def _with_presentation_gaps(segments: list, start: float,
                            end: float, duration: float) -> list:
    """Detector segments plus the head/tail where the stream is
    simply absent from the presentation.

    silencedetect/blackdetect/freezedetect only report inside
    their stream: audio starting 0.9s late (inside the coverage
    leg's slack) reported no silence at all, so hook-delay read
    "first sound at 0.00s", dead-air 0% and the score passed
    post-ready over a silent head; a picture starting late
    likewise reported 0.00s black (loop-156). The absent head
    is silence/black to every viewer, and an absent tail is
    trailing silence/black, so synthesize those segments and
    merge with any detector segment they touch. ``end`` is the
    stream's presentation end (0 = unknown: no tail segment).
    Sub-50ms muxing/priming offsets are not gaps."""
    gaps = []
    if start and start > 0.05:
        gaps.append(Segment(0.0, min(start, duration or start)))
    if end and duration and end < duration - 0.15:
        gaps.append(Segment(max(0.0, end), duration))
    if not gaps:
        return segments
    merged = []
    for seg in sorted(list(segments) + gaps,
                      key=lambda s: (s.start, s.end)):
        if merged and seg.start <= merged[-1].end + 0.1:
            merged[-1] = Segment(merged[-1].start,
                                 max(merged[-1].end, seg.end))
        else:
            merged.append(Segment(seg.start, seg.end))
    return merged


# ------------------------------------------------------ cap probe --
# Zero-weight cap legs (swarm3): speech-presence, test-pattern,
# sfx-restraint strength. One capped decode per stream, first
# 120s: a 10-minute film must not pay a full extra pass to learn
# its first two minutes are a sine tone, and a tone that starts
# at minute three is the weighted legs' problem, not this cap's.
_CAP_PROBE_SECONDS = 120.0
_CAP_PROBE_CACHE: dict = {}


def _cv(values) -> float | None:
    """Coefficient of variation (population stdev / mean)."""
    vals = [v for v in values if v is not None and math.isfinite(v)]
    if len(vals) < 2:
        return None
    mean = sum(vals) / len(vals)
    if mean <= 0:
        return None
    var = sum((v - mean) ** 2 for v in vals) / len(vals)
    return math.sqrt(var) / mean


def _cap_audio_metrics(path: str, audio_stream_index) -> dict:
    """Envelope + spectral-centroid CV over active windows.

    One decode: mono 16kHz s16le on stdout for the 25ms RMS
    envelope, aspectralstats centroid metadata on stderr
    (key lavfi.aspectralstats.1.centroid, verified against
    ffmpeg 8.1; aresample inside the graph so pts_time is in
    real seconds). Active = RMS above max(-50dBFS, 4% of the
    peak window): pauses between syllables are excluded, so
    honest speech is judged on its voiced windows, while a
    constant tone/pad/steady noise is active everywhere and
    flat in both series. Fewer than 1s of active audio is
    unmeasured (None), never a verdict."""
    ffmpeg = require("ffmpeg")
    cmd = [ffmpeg, "-hide_banner", "-nostats", "-i", path]
    if audio_stream_index is not None:
        cmd += ["-map", f"0:{audio_stream_index}"]
    else:
        cmd += ["-map", "0:a:0"]
    cmd += ["-t", str(_CAP_PROBE_SECONDS), "-vn",
            "-af", "aresample=16000,aformat=channel_layouts=mono,"
                   "aspectralstats=win_size=1024:overlap=0.5:"
                   "measure=centroid,ametadata=print:"
                   "key=lavfi.aspectralstats.1.centroid",
            "-f", "s16le", "-"]
    proc = subprocess.run(cmd, capture_output=True, timeout=300,
                          env=safe_env())
    raw = proc.stdout or b""
    samples = array.array("h")
    samples.frombytes(raw[:len(raw) - len(raw) % 2])
    win = 400  # 25ms at 16kHz
    rms = []
    for start in range(0, len(samples) - win + 1, win):
        seg = samples[start:start + win]
        rms.append(math.sqrt(sum(map(mul, seg, seg)) / win)
                   / 32768.0)
    if not rms:
        return {}
    peak = max(rms)
    floor = max(0.00316, peak * 0.04)
    active = [bool(r > floor) for r in rms]
    env = [r for r, on in zip(rms, active) if on]
    if len(env) < 40:  # <1s of active audio: unmeasured
        return {"_sync_rms": rms}
    err = (proc.stderr or b"").decode("utf-8", "replace")
    centroids = []
    pending_time = None
    for line in err.splitlines():
        match = re.search(r"pts_time:([\d.]+)", line)
        if match:
            pending_time = float(match.group(1))
            continue
        match = re.search(
            r"lavfi\.aspectralstats\.1\.centroid=([\d.]+)", line)
        if match and pending_time is not None:
            index = int(pending_time / 0.025)
            if 0 <= index < len(active) and active[index]:
                value = float(match.group(1))
                if value > 0:
                    centroids.append(value)
            pending_time = None
    return {
        "audio_env_cv": _cv(env),
        "audio_centroid_cv": _cv(centroids)
        if len(centroids) >= 20 else None,
        "_sync_rms": rms,
    }


def _visual_quality_metrics(raw: bytes, frames: int,
                            step: int) -> dict:
    """Edge-clipping / contrast / subject / variety metrics.

    From the cap probe's 2fps 180x320 RGB frames (normalised
    coordinates, so the portrait squash does not matter).
    Calibrated on synthetic clips (vis/dec17-3, 360x640 30fps
    8s): a label clipped at both edges measured edge-detail
    0.016 / persistent-border 0.062, an honest caption pill
    inside the margins 0.0 / 0.0, full-bleed sky/ground bands
    0.002 / 0.0; a centre-bouncing subject travelled 0.09 of
    the frame in 1 of 9 zones, a travelling subject 0.68 in
    3-4 zones, a 14px subject changed 0.19% of the frame per
    sample vs 0.8-2.6% for a 60px subject; low-contrast
    subject/background 16 luma levels apart vs 100+ for
    honest subject/backdrop pairs. Warn-only legs consume
    these: full-bleed texture, talking heads and fog are
    legit looks a deterministic metric cannot convict."""
    if frames < 4:
        return {}
    width, height = 180, 320
    frame_size = width * height * 3
    # Luma grids at stride 2 (90x160): every metric below is a
    # ratio/centroid, so half resolution loses nothing judged.
    grids = []
    for index in range(frames):
        frame = raw[index * frame_size:(index + 1) * frame_size]
        grid = []
        for y in range(0, height, 2):
            base = y * width * 3
            row = [0] * 90
            for gx in range(90):
                i = base + gx * 6
                row[gx] = (frame[i] + frame[i + 1]
                           + frame[i + 2]) // 3
            grid.append(row)
        grids.append(grid)
    sampled = list(range(0, frames, step))
    edge_ratios, contrasts = [], []
    collision_frames = 0
    intrusion_frames = 0
    border_hits: dict = {}
    palettes = set()
    # Beauty accumulators (beauty/dec18-5).
    hue_counts = [0] * 12
    hue_total = 0
    sat_sum = 0.0
    sat_count = 0
    fg_heights, fg_areas = [], []
    fg_centroids = []
    detail_bands_seen = set()
    bg_detail_ratios = []
    bg_detail_centroids = []
    title_detail_by_time = []
    for sample_pos, index in enumerate(sampled):
        grid = grids[index]
        # Contrast: mean of the brightest/darkest 0.5% of
        # sampled luma. Percentile spread (p95-p5) misses a
        # subject under 5% of the frame; the trimmed extremes
        # see subject-vs-backdrop separation.
        values = sorted(grid[y][x]
                        for y in range(0, 160, 2)
                        for x in range(0, 90, 2))
        tail = max(1, len(values) // 200)
        contrasts.append(
            sum(values[-tail:]) / tail
            - sum(values[:tail]) / tail)
        frame = raw[index * frame_size:(index + 1) * frame_size]
        mean_rgb = tuple(
            sum(frame[channel::12])
            / max(1, len(frame[channel::12])) // 32
            for channel in range(3))
        palettes.add(mean_rgb)
        # Beauty sampling: hue census + foreground (pixels far
        # from the corner backdrop colour) bbox/centroid, on a
        # 4px stride. Corner colour is the backdrop proxy; a
        # gradient backdrop still leaves the subject far from
        # at least the nearest corner in most frames, and the
        # median across samples absorbs the rest.
        corners = [(0, 0), (width - 1, 0), (0, height - 1),
                   (width - 1, height - 1)]
        bg_rgb = tuple(
            sum(frame[(cy * width + cx) * 3 + ch]
                for cx, cy in corners) // 4
            for ch in range(3))
        fg_min_x, fg_min_y = width, height
        fg_max_x = fg_max_y = -1
        fg_sx = fg_sy = fg_n = 0
        for py in range(0, height, 4):
            row_base = py * width * 3
            for px in range(0, width, 4):
                i = row_base + px * 3
                r, g, b = frame[i], frame[i + 1], frame[i + 2]
                mx = max(r, g, b)
                mn = min(r, g, b)
                if mx:
                    sat_sum += (mx - mn) / mx
                    sat_count += 1
                if mx > 40 and mx - mn > 0.25 * mx:
                    # Hue bin (12 x 30 degrees), saturated
                    # pixels only: grey/black/white carry no hue.
                    if mx == r:
                        hue = ((g - b) / (mx - mn)) % 6
                    elif mx == g:
                        hue = (b - r) / (mx - mn) + 2
                    else:
                        hue = (r - g) / (mx - mn) + 4
                    hue_counts[int(hue * 2) % 12] += 1
                    hue_total += 1
                if (abs(r - bg_rgb[0]) + abs(g - bg_rgb[1])
                        + abs(b - bg_rgb[2]) > 90):
                    fg_n += 1
                    fg_sx += px
                    fg_sy += py
                    fg_min_x = min(fg_min_x, px)
                    fg_max_x = max(fg_max_x, px)
                    fg_min_y = min(fg_min_y, py)
                    fg_max_y = max(fg_max_y, py)
        if fg_n >= 8 and fg_max_x >= fg_min_x:
            fg_heights.append(
                (fg_max_y - fg_min_y + 1) / height)
            fg_areas.append(
                ((fg_max_x - fg_min_x + 1)
                 * (fg_max_y - fg_min_y + 1))
                / (width * height))
            fg_centroids.append(
                (fg_sx / fg_n / width, fg_sy / fg_n / height))
        # Edge detail: strong gradients in the outer ~4px
        # (2 grid cells). Clipped text strokes touch the
        # border with detail; a clean margin does not.
        detailed = total = 0
        for gy in range(160):
            for gx in range(90):
                if not (gx < 2 or gy < 2 or gx >= 88
                        or gy >= 158):
                    continue
                total += 1
                grad = 0
                if gx:
                    grad = max(grad, abs(grid[gy][gx]
                                         - grid[gy][gx - 1]))
                if gy:
                    grad = max(grad, abs(grid[gy][gx]
                                         - grid[gy - 1][gx]))
                if grad > 40:
                    detailed += 1
        edge_ratios.append(detailed / total if total else 0.0)
        # Persistent border cells (18x32 cells of 10px): a
        # clipped label sits in the same border cells every
        # sample; a subject crossing the edge does not.
        for cy in range(32):
            for cx in range(18):
                if not (cx == 0 or cy == 0 or cx == 17
                        or cy == 31):
                    continue
                cell = [grid[y][x]
                        for y in range(cy * 5, cy * 5 + 5)
                        for x in range(cx * 5, cx * 5 + 5)]
                if max(cell) - min(cell) > 60:
                    border_hits[(cx, cy)] = \
                        border_hits.get((cx, cy), 0) + 1
        # Label-collision / subtitle intrusion on detail
        # components (strong-gradient cells). Text strokes are
        # small detail components; two labels overlapping or
        # stacked closer than a line height collide, and a
        # component spanning into the bottom subtitle zone
        # (below 82% height, central width) is a label
        # touching the subtitle band. A caption pill fully
        # inside the zone does not cross its top boundary.
        detail = []
        for gy in range(160):
            row = grid[gy]
            detail.append(bytes(
                1 if (gx and abs(row[gx] - row[gx - 1]) > 40)
                or (gy and abs(row[gx] - grid[gy - 1][gx]) > 40)
                else 0 for gx in range(90)))
        d_runs, d_parents, d_prev = [], [], []

        def d_find(index):
            while d_parents[index] != index:
                d_parents[index] = d_parents[d_parents[index]]
                index = d_parents[index]
            return index

        for gy in range(160):
            row = detail[gy]
            current = []
            x = 0
            while True:
                start = row.find(1, x)
                if start < 0:
                    break
                end = row.find(0, start)
                if end < 0:
                    end = 90
                index = len(d_runs)
                d_runs.append((gy, start, end - 1))
                d_parents.append(index)
                for other in d_prev:
                    _oy, ox0, ox1 = d_runs[other]
                    if ox0 <= end - 1 and start <= ox1:
                        ra, rb = d_find(index), d_find(other)
                        if ra != rb:
                            d_parents[rb] = ra
                current.append(index)
                x = end
            d_prev = current
        d_components = {}
        for index, (gy, x0, x1) in enumerate(d_runs):
            root = d_find(index)
            stats = d_components.setdefault(
                root, [0, x0, gy, x1, gy])
            stats[0] += x1 - x0 + 1
            stats[1] = min(stats[1], x0)
            stats[2] = min(stats[2], gy)
            stats[3] = max(stats[3], x1)
            stats[4] = max(stats[4], gy)
        label_boxes = []
        zone_top = int(160 * 0.82)
        intrusion = False
        for area, min_x, min_y, max_x, max_y in \
                d_components.values():
            box_w, box_h = max_x - min_x + 1, max_y - min_y + 1
            if area >= 4 and 2 <= box_h <= 20 \
                    and 2 <= box_w <= 50:
                label_boxes.append((min_x, min_y, max_x, max_y))
            if min_y < zone_top <= max_y and box_h <= 30 \
                    and 9 <= (min_x + max_x) / 2 <= 81:
                intrusion = True
        if intrusion:
            intrusion_frames += 1
        label_boxes.sort()
        collided = False
        # Overlapping same-brightness labels merge into one
        # detail component taller than the frame's typical
        # label component (calibration: merged MERCURY/VENUS
        # h=11 vs caption/earth h=6-8 at 90x160 grid).
        line_boxes = [a for a in label_boxes
                      if a[2] - a[0] + 1
                      >= 2 * (a[3] - a[1] + 1)]
        if len(line_boxes) >= 3:
            heights = sorted(a[3] - a[1] + 1
                             for a in line_boxes)
            median_h = heights[(len(heights) - 1) // 2]
            if any(a[3] - a[1] + 1 >= max(10, 1.4 * median_h)
                   and a[2] - a[0] + 1
                   >= 3 * (a[3] - a[1] + 1)
                   for a in line_boxes):
                collided = True
        for i, a in enumerate(label_boxes[:400]):
            a_w, a_h = a[2] - a[0] + 1, a[3] - a[1] + 1
            a_cy = (a[1] + a[3]) / 2
            for b in label_boxes[i + 1:401]:
                if b[0] > a[2] + 1:
                    break
                b_w, b_h = b[2] - b[0] + 1, b[3] - b[1] + 1
                x_overlap = min(a[2], b[2]) - max(a[0], b[0]) + 1
                y_overlap = min(a[3], b[3]) - max(a[1], b[1]) + 1
                avg_h = (a_h + b_h) / 2
                cy_diff = abs(a_cy - (b[1] + b[3]) / 2)
                if x_overlap > 0 and y_overlap > 0 and (
                        x_overlap * y_overlap
                        >= 0.10 * min(a_w * a_h, b_w * b_h)
                        or (x_overlap >= 0.25 * min(a_w, b_w)
                            and 0.35 * avg_h <= cy_diff
                            < 1.05 * avg_h)):
                    collided = True
                    break
            if collided:
                break
        if collided:
            collision_frames += 1
        # Depth proxy: detail cells outside the foreground
        # bbox (backdrop texture/stars/hills), by horizontal
        # band, plus their centroid for parallax shift.
        # Title detail: label-box area in the top 65% during
        # the opening seconds (2fps: frame index / 2 = time,
        # only honest when step == 1).
        if fg_max_x >= fg_min_x:
            gx0, gx1 = fg_min_x // 2, fg_max_x // 2
            gy0, gy1 = fg_min_y // 2, fg_max_y // 2
        else:
            gx0 = gy0 = 999
            gx1 = gy1 = -1
        bg_cells = bg_total = 0
        bg_sx = bg_sy = 0
        bands = set()
        for gy in range(160):
            row = detail[gy]
            for gx in range(90):
                if gx0 <= gx <= gx1 and gy0 <= gy <= gy1:
                    continue
                bg_total += 1
                if row[gx]:
                    bg_cells += 1
                    bg_sx += gx
                    bg_sy += gy
                    bands.add(min(2, gy * 3 // 160))
        if bg_total:
            bg_detail_ratios.append(bg_cells / bg_total)
        if bg_cells >= 30:
            detail_bands_seen |= bands
            bg_detail_centroids.append(
                (bg_sx / bg_cells / 90,
                 bg_sy / bg_cells / 160))
        if step == 1 and sample_pos < 8:
            title_area = sum(
                (a[2] - a[0] + 1) * (a[3] - a[1] + 1)
                for a in label_boxes
                if a[1] < 104
                and a[2] - a[0] + 1 >= 15
                and a[2] - a[0] + 1
                >= 3 * (a[3] - a[1] + 1))
            title_detail_by_time.append(
                (sample_pos * step / 2.0,
                 title_area / (90 * 160)))
    border_cells = 18 * 2 + 30 * 2
    persistent = sum(
        1 for hits in border_hits.values()
        if hits >= 0.7 * len(sampled)) / border_cells
    # Subject motion: changed-cell centroid/area per sample.
    centroids, areas = [], []
    centroid_series = []
    motion_heights, motion_areas = [], []
    for index in range(1, frames):
        grid, prev = grids[index], grids[index - 1]
        sx = sy = weight = changed = 0
        min_gx, min_gy, max_gx, max_gy = 90, 160, -1, -1
        for gy in range(160):
            row, prev_row = grid[gy], prev[gy]
            for gx in range(90):
                diff = abs(row[gx] - prev_row[gx])
                if diff > 25:
                    changed += 1
                    sx += gx * diff
                    sy += gy * diff
                    weight += diff
                    min_gx = min(min_gx, gx)
                    max_gx = max(max_gx, gx)
                    min_gy = min(min_gy, gy)
                    max_gy = max(max_gy, gy)
        if changed >= 5 and weight:
            centroid = (sx / weight / 90, sy / weight / 160)
            centroids.append(centroid)
            centroid_series.append(centroid)
            areas.append(changed / (90 * 160))
            motion_heights.append((max_gy - min_gy + 1) / 160)
            motion_areas.append(
                ((max_gx - min_gx + 1) * (max_gy - min_gy + 1))
                / (90 * 160))
        else:
            centroid_series.append(None)
    travel = zones = area = None
    if centroids:
        def _range(values):
            ordered = sorted(values)
            if len(ordered) >= 8:
                ordered = ordered[1:-1]
            return ordered[-1] - ordered[0]
        travel = max(_range([c[0] for c in centroids]),
                     _range([c[1] for c in centroids]))
        zones = len({(min(2, int(c[0] * 3)),
                      min(2, int(c[1] * 3)))
                     for c in centroids})
        area = _median(areas)
    # Aesthetic richness on at most eight sampled frames:
    # median, so one rich title card cannot brand a plain film
    # rich and one plain transition cannot brand a rich film
    # plain. RGB -> RGBA for the shared image metric.
    aesthetic = {}
    try:
        from ..visual import visual_qa_metrics
        picks = sampled[::max(1, len(sampled) // 8)][:8]
        rows = []
        for index in picks:
            frame = raw[index * frame_size:(index + 1) * frame_size]
            rgba = bytearray(width * height * 4)
            rgba[0::4] = frame[0::3]
            rgba[1::4] = frame[1::3]
            rgba[2::4] = frame[2::3]
            rgba[3::4] = b"\xff" * (width * height)
            rows.append(visual_qa_metrics(width, height, bytes(rgba)))
        for source, target in (
                ("palette_hue_families", "aesthetic_palette_hues"),
                ("palette_harmony", "aesthetic_palette_harmony"),
                ("subject_coverage_ratio",
                 "aesthetic_subject_coverage"),
                ("composition_balance",
                 "aesthetic_composition_balance"),
                ("hierarchy_layers", "aesthetic_hierarchy_layers"),
                ("gradient_texture_ratio",
                 "aesthetic_gradient_texture"),
                ("aesthetic_richness_score",
                 "aesthetic_richness_score")):
            aesthetic[target] = _median(
                [row[source] for row in rows])
    except Exception:
        aesthetic = {}
    # Beauty aggregates. Palette: hue bins carrying >=2% of
    # saturated pixels. Composition: foreground centroid
    # centre-lock share + median distance to the nearest
    # rule-of-thirds intersection. Easing: centroid speed
    # series (2fps) acceleration spikes vs median speed --
    # smooth ease/constant velocity keep accel bounded,
    # teleports spike. Parallax: backdrop-detail centroid
    # travel as a fraction of subject travel (detail moving
    # at a different rate than the subject = depth layers;
    # no backdrop detail at all = flat). Title: peak
    # title-detail ratio in the first 4s and its growth from
    # the first half-second (reveal vs already-there).
    hue_bins = None
    if hue_total >= 200:
        hue_bins = sum(
            1 for count in hue_counts
            if count >= 0.02 * hue_total)
    center_lock = thirds_dist = None
    comp_centroids = centroids if len(centroids) >= 4 \
        else fg_centroids
    if len(comp_centroids) >= 4:
        center_lock = sum(
            1 for cx, cy in comp_centroids
            if abs(cx - 0.5) < 0.08
            and abs(cy - 0.5) < 0.08) / len(comp_centroids)
        thirds = [(1 / 3, 1 / 3), (2 / 3, 1 / 3),
                  (1 / 3, 2 / 3), (2 / 3, 2 / 3)]
        thirds_dist = _median([
            min(math.hypot(cx - tx, cy - ty)
                for tx, ty in thirds)
            for cx, cy in comp_centroids])
    easing_jerk = None
    held = []
    last = None
    for centroid in centroid_series:
        if centroid is not None:
            last = centroid
        if last is not None:
            held.append(last)
    # Foreground centroid series preferred: motion-centroid
    # midpoints hide teleports (jump midpoint sits centre)
    # and border noise makes huge subjects look jerky.
    ease_series = fg_centroids if len(fg_centroids) >= 6 \
        else held
    if len(ease_series) >= 6:
        speeds = [
            math.hypot(ease_series[i][0]
                       - ease_series[i - 1][0],
                       ease_series[i][1]
                       - ease_series[i - 1][1])
            for i in range(1, len(ease_series))]
        mean_speed = sum(speeds) / len(speeds)
        if mean_speed > 0.004:
            accels = [abs(speeds[i] - speeds[i - 1])
                      for i in range(1, len(speeds))]
            easing_jerk = max(accels) / mean_speed \
                if accels and max(accels) > 0.05 else \
                (0.0 if accels else None)
    parallax = None
    if len(bg_detail_centroids) >= 4 and travel:
        bg_travel = max(
            _range([c[0] for c in bg_detail_centroids]),
            _range([c[1] for c in bg_detail_centroids]))
        parallax = bg_travel / travel if travel > 0.05 else None
    title_peak = title_reveal = None
    if title_detail_by_time:
        title_peak = max(v for _t, v in title_detail_by_time)
        opening = [v for t, v in title_detail_by_time
                   if t < 0.5]
        later = [v for t, v in title_detail_by_time
                 if 0.5 <= t < 4.0]
        if opening and later:
            title_reveal = max(later) - max(opening)
    return {
        **aesthetic,
        "edge_detail_ratio": _median(edge_ratios),
        "edge_persistent_ratio": persistent,
        "contrast_range": _median(contrasts),
        "subject_travel": travel,
        "subject_zones": zones,
        "subject_area_ratio": area,
        "subject_motion_samples": len(centroids),
        "scene_palette_variety": len(palettes),
        "label_collision_frame_ratio": (
            collision_frames / len(sampled) if sampled else None),
        "subtitle_intrusion_ratio": (
            intrusion_frames / len(sampled) if sampled else None),
        "palette_hue_bins": hue_bins,
        "palette_saturation": (
            sat_sum / sat_count if sat_count else None),
        "subject_scale_height_ratio": (
            _median(motion_heights) if motion_heights
            else _median(fg_heights) if fg_heights else None),
        "subject_scale_area_ratio": (
            _median(motion_areas) if motion_areas
            else _median(fg_areas) if fg_areas else None),
        "composition_center_lock_ratio": center_lock,
        "composition_thirds_distance": thirds_dist,
        "easing_jerk_ratio": easing_jerk,
        "depth_detail_bands": (
            len(detail_bands_seen)
            if bg_detail_centroids else None),
        "depth_background_detail_ratio": (
            _median(bg_detail_ratios)
            if bg_detail_ratios else None),
        "depth_parallax_ratio": parallax,
        "title_detail_peak_ratio": title_peak,
        "title_reveal_ratio": title_reveal,
    }


def _cap_picture_metrics(path: str, stream_index, pix_fmt,
                         duration: float) -> dict:
    """Mean saturation + median unique quantized colours.

    2fps at 180x320 RGB, first 120s, at most ~48 frames
    processed (evenly stepped; every other row read -- a test
    pattern's ~570 unique colours survive the row stride with
    orders of magnitude to spare, and per-pixel Python over
    240 full frames measured ~13s on this VM). Quantized =
    4 bits per channel. Median unique count, so one colourful
    frame cannot brand an honest film a test pattern."""
    ffmpeg = require("ffmpeg")
    span = min(duration or _CAP_PROBE_SECONDS, _CAP_PROBE_SECONDS)
    step = max(1, math.ceil(span * 2 / 48))
    cmd = [ffmpeg, "-hide_banner", "-nostats", "-i", path]
    if stream_index is not None:
        cmd += ["-map", f"0:{stream_index}"]
    else:
        cmd += ["-map", "0:v:0"]
    cmd += ["-t", str(_CAP_PROBE_SECONDS), "-an",
            "-vf", _alpha_prefix(pix_fmt or "")
            + "fps=2,scale=180:320",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    proc = subprocess.run(cmd, capture_output=True, timeout=300,
                          env=safe_env())
    raw = proc.stdout or b""
    frame_size = 180 * 320 * 3
    row_size = 180 * 3
    saturations, uniques = [], []
    frame_diffs = []
    prev_mean = None
    frames = len(raw) // frame_size
    for index in range(frames):
        frame = raw[index * frame_size:(index + 1) * frame_size]
        rows = b"".join(frame[y * row_size:(y + 1) * row_size]
                        for y in range(0, 320, 4))
        mean = sum(rows) / (len(rows) * 255.0) if rows else 0.0
        # Positive brightness jumps only: a flash ending is a
        # frame change too, but the sound event ties to the
        # visible event starting, not ending.
        frame_diffs.append(
            0.0 if prev_mean is None
            else max(0.0, mean - prev_mean))
        prev_mean = mean
    for index in range(0, frames, step):
        frame = raw[index * frame_size:(index + 1) * frame_size]
        rows = b"".join(frame[y * row_size:(y + 1) * row_size]
                        for y in range(0, 320, 2))
        colors = set()
        sat_sum = 0.0
        for i in range(0, len(rows), 3):
            r, g, b = rows[i], rows[i + 1], rows[i + 2]
            mx = r if r >= g and r >= b else (g if g >= b else b)
            mn = r if r <= g and r <= b else (g if g <= b else b)
            if mx:
                sat_sum += (mx - mn) / mx
            colors.add((r >> 4, g >> 4, b >> 4))
        saturations.append(sat_sum / (len(rows) // 3))
        uniques.append(len(colors))
    visual = _visual_quality_metrics(raw, frames, step)
    if len(saturations) < 4:
        return {**visual, "_sync_frame_diffs": frame_diffs}
    return {
        "picture_saturation": sum(saturations) / len(saturations),
        "picture_unique_colors": _median(uniques),
        **visual,
        "_sync_frame_diffs": frame_diffs,
    }


def _sync_metrics(rms, frame_diffs) -> dict:
    """Warn-only sound-to-visible sync from cap-probe series.

    Audio onsets (positive RMS jumps) and frame changes, both in
    0.5s bins; Pearson correlation at zero lag and best lag in
    +-2s. Quiet/continuous work has too few distinct events and
    returns counts only (leg skips, never warns)."""
    if not rms or not frame_diffs:
        return {}
    bins = min(len(frame_diffs), len(rms) // 20)
    if bins < 8:
        return {}
    onset = []
    prev = 0.0
    for b in range(bins):
        level = max(rms[b * 20:(b + 1) * 20])
        onset.append(max(0.0, level - prev))
        prev = level
    visual = list(frame_diffs[:bins])
    def events(series):
        peak = max(series) if series else 0.0
        if peak <= 0:
            return 0
        count, armed = 0, True
        for value in series:
            if armed and value >= 0.35 * peak:
                count += 1
                armed = False
            elif value < 0.15 * peak:
                armed = True
        return count
    audio_events, visual_events = events(onset), events(visual)
    out = {"sync_audio_events": audio_events,
           "sync_visual_events": visual_events}
    if audio_events < 3 or visual_events < 3:
        return out
    def corr(lag):
        pairs = [(onset[i], visual[i - lag])
                 for i in range(bins) if 0 <= i - lag < bins]
        if len(pairs) < 8:
            return None
        mx = sum(a for a, _ in pairs) / len(pairs)
        my = sum(v for _, v in pairs) / len(pairs)
        num = sum((a - mx) * (v - my) for a, v in pairs)
        den = math.sqrt(sum((a - mx) ** 2 for a, _ in pairs)
                        * sum((v - my) ** 2 for _, v in pairs))
        return num / den if den > 0 else None
    zero = corr(0)
    best_lag, best = 0, zero
    for lag in range(-4, 5):
        value = corr(lag)
        if value is not None and (best is None or value > best):
            best_lag, best = lag, value
    if zero is None or best is None:
        return out
    out.update({
        "sync_correlation": zero,
        "sync_best_correlation": best,
        "sync_best_lag_seconds": best_lag * 0.5,
    })
    return out


def cap_probe_metrics(info: MediaInfo) -> dict:
    """Cap-leg measurements for the judged streams, cached per
    file identity + stream indices. Failures return {} (legs
    skip as unmeasured); a probe error must never fail a score
    the weighted legs could still judge."""
    key = _loudness_key(info.path)
    cache_key = (key, info.audio_stream_index,
                 info.video_stream_index) if key else None
    hit = _audio_cache_get(_CAP_PROBE_CACHE, cache_key)
    if hit is not None:
        return dict(hit)
    metrics: dict = {}
    try:
        if info.has_audio:
            metrics.update(_cap_audio_metrics(
                info.path, info.audio_stream_index))
    except Exception:
        pass
    try:
        if info.has_video:
            metrics.update(_cap_picture_metrics(
                info.path, info.video_stream_index, info.pix_fmt,
                info.duration))
    except Exception:
        pass
    metrics.update(_sync_metrics(metrics.pop("_sync_rms", None),
                                 metrics.pop("_sync_frame_diffs",
                                             None)))
    if metrics:
        _audio_cache_put(_CAP_PROBE_CACHE, cache_key,
                         dict(metrics), info.path, key)
    return metrics


def analyze(info: MediaInfo, noise_db: float = -35.0) -> Analysis:
    result = Analysis(info=info)
    result.audio_stream_index = getattr(info, "audio_stream_index", None)
    ordinal = getattr(info, "audio_stream_ordinal", None)
    if ordinal is None and result.audio_stream_index is not None:
        indices = list(getattr(info, "audio_stream_indices", []) or [])
        ordinal = indices.index(result.audio_stream_index) \
            if result.audio_stream_index in indices else None
    result.audio_stream_ordinal = ordinal
    # Audio and video legs decode different streams in separate
    # ffmpeg processes; run them concurrently instead of back to
    # back. Results (and, on failure, which leg's error surfaces --
    # audio first, as in the sequential form) are identical.
    audio_future = video_future = cap_future = None
    pool = None
    if info.has_audio and info.has_video:
        pool = ThreadPoolExecutor(max_workers=3,
                                  thread_name_prefix="showproof-analyze")
        audio_future = pool.submit(
            _silences_loudness_decoded, info.path,
            duration=info.duration, noise_db=noise_db,
            audio_stream_index=info.audio_stream_index)
        video_future = pool.submit(
            _analyze_video_leg, info.path, duration=info.duration,
            stream_index=info.video_stream_index,
            pix_fmt=info.pix_fmt)
        cap_future = pool.submit(cap_probe_metrics, info)
    try:
        if info.has_audio:
            if audio_future is not None:
                (result.silences, result.loudness,
                 result.audio_decoded_seconds,
                 band) = audio_future.result()
            else:
                (result.silences, result.loudness,
                 result.audio_decoded_seconds, band) = \
                    _silences_loudness_decoded(
                        info.path, duration=info.duration,
                        noise_db=noise_db,
                        audio_stream_index=info.audio_stream_index)
            result.mean_volume_db = band.get("mean_volume_db")
            result.audible_mean_db = band.get("audible_mean_db")
            result.channel_rms_db = band.get(
                "channel_rms_db") or []
            result.mono_mean_db = band.get("mono_mean_db")
            result.audio_out_of_band = _band_verdict(
                result.mean_volume_db, result.audible_mean_db,
                info.duration,
                sustained_db=band.get("sustained_ac_mean_db"),
                dc_dominance=band.get("dc_dominance"))
            tp = result.loudness.get("input_tp")
            try:
                result.peak_db = float(tp) if tp is not None else None
            except (TypeError, ValueError):
                result.peak_db = None
            if result.peak_db is not None and \
                    result.peak_db != result.peak_db:
                result.peak_db = None
            # True peak is at least the oversampled peak
            # (loop-203): loudnorm's 192kHz resample misses
            # inter-sample peaks on hi-res sources, so the
            # score's true-peak leg passed +0.8 dBTP at 768kHz
            # where the audio check failed it. The loudness
            # dict/cache stay loudnorm's own values (fix's
            # linear mode consumes them); only peak_db folds.
            oversampled = band.get("oversampled_peak_db")
            if oversampled is not None and \
                    math.isfinite(oversampled):
                result.peak_db = oversampled \
                    if result.peak_db is None else max(
                        result.peak_db, oversampled)
        if info.has_video:
            combined = (video_future.result() if video_future is not None
                        else _analyze_video_leg(
                            info.path, duration=info.duration,
                            stream_index=info.video_stream_index,
                            pix_fmt=info.pix_fmt))
            result.freezes = combined["freezes"]
            result.blacks = combined["blacks"]
            result.scene_cuts = combined["scene_cuts"]
            result.motion_active_ratio = combined["motion_active_ratio"]
            result.motion_mean = combined["motion_mean"]
            result.video_decoded_seconds = combined.get(
                "decoded_seconds")
            for _field in ("active_picture_ratio", "bar_fraction",
                           "structural_max_diff",
                           "structural_pair_fraction",
                           "decode_error_count",
                           "effective_fps", "duplicate_frame_ratio",
                           "time_weighted_fps", "max_frame_gap",
                           "motion_diff_cv",
                           "motion_diff_autocorr",
                           "interlaced_ratio", "y_low_fraction",
                           "y_high_fraction", "y_16_fraction",
                           "y_235_fraction"):
                setattr(result, _field, combined.get(_field))
        # Cap-probe metrics (swarm3), measured concurrently
        # above or sequentially for single-stream files.
        cap_metrics = cap_future.result() if cap_future is not None \
            else cap_probe_metrics(info) \
            if (info.has_audio or info.has_video) else {}
        for _field in ("audio_env_cv", "audio_centroid_cv",
                       "picture_saturation",
                       "picture_unique_colors",
                       "sync_correlation", "sync_best_correlation",
                       "sync_best_lag_seconds", "sync_audio_events",
                       "sync_visual_events",
                       "edge_detail_ratio",
                       "edge_persistent_ratio",
                       "contrast_range", "subject_travel",
                       "subject_zones", "subject_area_ratio",
                       "subject_motion_samples",
                       "scene_palette_variety",
                       "label_collision_frame_ratio",
                       "subtitle_intrusion_ratio",
                       "aesthetic_palette_hues",
                       "aesthetic_palette_harmony",
                       "aesthetic_subject_coverage",
                       "aesthetic_composition_balance",
                       "aesthetic_hierarchy_layers",
                       "aesthetic_gradient_texture",
                       "aesthetic_richness_score",
                       "palette_hue_bins", "palette_saturation",
                       "subject_scale_height_ratio",
                       "subject_scale_area_ratio",
                       "composition_center_lock_ratio",
                       "composition_thirds_distance",
                       "easing_jerk_ratio", "depth_detail_bands",
                       "depth_background_detail_ratio",
                       "depth_parallax_ratio",
                       "title_detail_peak_ratio",
                       "title_reveal_ratio"):
            setattr(result, _field, cap_metrics.get(_field))
    finally:
        if pool is not None:
            pool.shutdown()
    # Presentation gaps (loop-156): a stream absent from the
    # head/tail of the container is silence/black there, even
    # inside the coverage slack; detectors never report it.
    # Stream end from the probe span, else the decoded end
    # timestamp (Matroska stream durations are usually absent).
    if info.has_audio:
        audio_end = (info.audio_start + info.audio_duration
                     if info.audio_duration else
                     result.audio_decoded_seconds or 0.0)
        result.silences = _with_presentation_gaps(
            result.silences, info.audio_start, audio_end,
            info.duration)
    if info.has_video:
        video_end = (info.video_start + info.video_duration
                     if info.video_duration else
                     result.video_decoded_seconds or 0.0)
        result.blacks = _with_presentation_gaps(
            result.blacks, info.video_start, video_end,
            info.duration)
        result.freezes = _with_presentation_gaps(
            result.freezes, info.video_start, video_end,
            info.duration)
    if getattr(info, "subtitle_stream_index", None) is not None:
        (result.subtitle_coverage, result.subtitle_cues,
         result.subtitle_chars,
         result.subtitle_invisible_cues) = _subtitle_coverage(
             info, result.silences)
        result.subtitle_stream_index = info.subtitle_stream_index
    return result
