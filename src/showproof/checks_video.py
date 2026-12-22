"""The video and video-score check runners.

Extracted mechanically from checks.py: _check_video (ffprobe
stream judging, sampled-frame structure/motion, aesthetic
bounds), the frame-extract cache, and _check_video_score (the
slopgone score with its cap probes and score cache).

checks.py re-exports every name defined here, so existing imports
(`from .checks import _check_video`, `checks._slopgone_score`,
...) keep working and keep naming the same objects -- the frame
and score caches are the one shared instance. This module
imports only the standard library plus .claim, .checks_audio,
.checks_core, .checks_image, .checks_text and .toolpath at top
level, so there is no import cycle; _videofix / visual.py stay
function-local imports exactly as they were inside checks.py.
New code should import from here directly. Monkeypatch where a
name is looked up: _check_video resolves _image_stdev /
_frame_structure / _FRAME_CACHE_BYTES and _check_video_score
resolves _slopgone_score / _slopgone_score_uncached in this
module, so patches aimed at those callers belong here, not on
checks.
"""

from __future__ import annotations

import json
import math
import os
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor

from .checks_audio import (
    _median,
    _probe_number,
)
from .checks_core import (
    _claim_evidence_path,
    _codec_allowed,
    _evidence_suffix,
    _ffprobe,
    _file_key,
    _resolve,
)
from .checks_image import (
    _aesthetic_failures,
    _display_dimensions,
    _image_stdev,
)
from .checks_text import _CACHE_LOCK
from .claim import (
    AESTHETIC_BOUNDS,
    AESTHETIC_FIELDS,
)
from .toolpath import (
    safe_env,
    safe_which,
)


# --------------------------------------------------------------- video ---

def _frame_rate(stream) -> float:
    """fps from avg_frame_rate, falling back to r_frame_rate.

    avg is the honest rate for VFR/slideshow exports (r_frame_rate is
    the container timebase guess and reads 25/30 on a 2fps slideshow
    in some muxers); 0.0 means ffprobe could not tell. The r fallback
    is capped at a plausible frame rate: cover art / single-image
    streams report avg 0/0 and r_frame_rate = the 90000Hz timebase,
    which read as fps 90000 and satisfied any min_fps (loop-17)."""
    for key in ("avg_frame_rate", "r_frame_rate"):
        raw = str(stream.get(key) or "")
        try:
            num, _, den = raw.partition("/")
            rate = float(num) / float(den or 1)
        except (ValueError, ZeroDivisionError):
            continue
        # avg is capped too, at a rate no camera reaches: a
        # patched/timebase avg (90000) satisfied every min_fps.
        if rate > 0 and (rate <= 10000 if key == "avg_frame_rate"
                         else rate <= 480):
            return rate
    return 0.0


def _video_sample_times(duration, fps, v_start=0.0, v_dur=0.0):
    """Seek times for the blank-guard samples (loop-17 fractions).

    Input seeking (`-ss` before `-i`) drops frames that START
    before the seek time, so a sample must land on a frame start,
    not merely inside a frame's display interval: on a 1s/10fps
    clip the 0.93 sample found no frame at/after 0.93s (the last
    frame starts at 0.9s) and a real video failed sampling.
    Snap each fraction DOWN to the frame grid -- the frame
    actually displayed at that instant -- clamp to the claimed
    picture end minus one frame interval (a picture ending
    inside the coverage slack is not a corrupt tail; a stream
    whose metadata claims frames that are not there still fails
    the seek), floor to milliseconds (rounding 29.97fps frame
    starts up would seek past the last frame again), and dedupe:
    at low fps several fractions share one frame, and sampling
    it repeatedly adds no evidence.
    """
    times = []
    picture_end = v_start + v_dur if v_dur else duration
    for frac in (0.09, 0.23, 0.37, 0.53, 0.67, 0.81, 0.93):
        at = duration * frac
        if fps > 0:
            at = min(at, picture_end - 1.0 / fps)
            if at > v_start:
                at = v_start + math.floor((at - v_start) * fps) / fps
            at = max(at, 0.0)
            at = math.floor(at * 1000) / 1000
        else:
            at = round(at, 3)
        if at not in times:
            times.append(at)
    return times


def _frame_structure(path, blur_radius=0):
    """Mean-scaled luma edge grid (45x80, centre 70%x70%) or None.

    The not_static structure fingerprint: gradient magnitude
    block-averaged over the picture area (outer 15% excluded, so
    corner watermarks/timestamps and animating letterbox bars do
    not count), alpha premultiplied (invisible RGB is not
    structure), scaled by its own mean (a contrast/brightness
    pulse scales every edge together and cancels)."""
    from .visual import decode_image_frames
    try:
        decoded = decode_image_frames(path, max_frames=1, max_dim=320)
    except Exception:
        return None
    if not decoded.get("ok") or not decoded.get("frames"):
        return None
    width, height, rgba = decoded["frames"][0]
    if width < 8 or height < 8:
        return None
    red, green, blue, alpha = (rgba[0::4], rgba[1::4], rgba[2::4],
                               rgba[3::4])
    luma = [(0.299 * r + 0.587 * g + 0.114 * b) * a / 255.0
            for r, g, b, a in zip(red, green, blue, alpha)]
    if blur_radius:
        # Box blur via integral image: pixel-level temporal
        # noise averages away, picture structure (edges wider
        # than the kernel) survives. Used by the noise-motion
        # veto in _structural_motion.
        r = blur_radius
        integral = [0.0] * ((width + 1) * (height + 1))
        for y in range(height):
            row_sum = 0.0
            for x in range(width):
                row_sum += luma[y * width + x]
                integral[(y + 1) * (width + 1) + x + 1] = \
                    integral[y * (width + 1) + x + 1] + row_sum
        blurred = [0.0] * (width * height)
        for y in range(height):
            y0, y1 = max(0, y - r), min(height, y + r + 1)
            for x in range(width):
                x0, x1 = max(0, x - r), min(width, x + r + 1)
                blurred[y * width + x] = (
                    integral[y1 * (width + 1) + x1]
                    - integral[y0 * (width + 1) + x1]
                    - integral[y1 * (width + 1) + x0]
                    + integral[y0 * (width + 1) + x0]) \
                    / ((x1 - x0) * (y1 - y0))
        luma = blurred
    gw, gh = 45, 80
    x0, x1 = int(width * 0.15), int(width * 0.85)
    y0, y1 = int(height * 0.15), int(height * 0.85)
    cells = [0.0] * (gw * gh)
    counts = [0] * (gw * gh)
    col_cell = [min(gw - 1, (x - x0) * gw // max(1, x1 - x0))
                for x in range(x0, x1 - 1)]
    for y in range(y0, y1 - 1):
        row = y * width
        base = min(gh - 1, (y - y0) * gh // max(1, y1 - y0)) * gw
        for offset, gx in enumerate(col_cell):
            i = row + x0 + offset
            dx = luma[i + 1] - luma[i]
            dy = luma[i + width] - luma[i]
            cells[base + gx] += math.hypot(dx, dy)
            counts[base + gx] += 1
    grid = [c / n if n else 0.0 for c, n in zip(cells, counts)]
    mean = sum(grid) / len(grid)
    if mean <= 0:
        return [0.0] * len(grid)
    return [v / mean for v in grid]


def _structural_motion(sample_paths):
    """Structural-change evidence across sampled frames, or None.

    Mean pixel diff credited every fake-motion overlay: temporal
    grain (mean diff 20), a brightness pulse (59), hue cycling
    (154), a ticking timestamp and animating letterbox bars all
    passed not_static over one frozen still (loop-54). Light is
    not motion. Compare edge-structure grids instead; a sample
    pair proves motion on either leg (calibrated loop-54):
    global -- mean edge-grid diff >= 0.45 (moving pattern 0.51,
    Ken Burns/shake/slideshow >1.5; grain 0.29, pulse 0.31,
    hue 0.39, contrast pulse 0.15); concentrated -- 0.5-4% of
    cells change hard with >=60% density in some 5x5 window and
    mean diff >= 0.08 (small subject on a detailed background:
    2.6% / 0.84 / 0.14; the diffuse fakes change 9-20% of cells,
    a timestamp 0.08%, bars 1.1% at 0.28 density).

    Noise veto: a duplicated still under a strong additive
    noise overlay cleared the global leg (edge diff 0.52) --
    grain at alls=100 stays under it, but blend-addition noise
    does not. Its edge grid has a uniform high floor (median
    cell 0.85 of mean; real picture structure is concentrated,
    median ~0), and blurring the frames -- which averages
    pixel noise away while keeping picture edges -- collapses
    the diff (0.52 -> 0.12; a moving test pattern stays 0.41,
    random-rectangle animation 1.36). Global-leg motion with a
    high edge floor must survive the blur to count; the
    concentrated leg (small subject) is exempt, blur would
    erase the subject it exists to credit."""
    with ThreadPoolExecutor(max_workers=len(sample_paths)) as pool:
        grids = list(pool.map(_frame_structure, sample_paths))
    if any(g is None for g in grids):
        return None
    gw, gh = 45, 80
    best = {"edge_diff": 0.0, "changed_fraction": 0.0,
            "window_density": 0.0, "moving": False}
    global_moving = concentrated_moving = False
    for i in range(len(grids)):
        for j in range(i + 1, len(grids)):
            diffs = [abs(a - b) for a, b in zip(grids[i], grids[j])]
            mean = sum(diffs) / len(diffs)
            mask = [1 if d > 0.5 else 0 for d in diffs]
            fraction = sum(mask) / len(mask)
            density = 0.0
            for wy in range(gh - 4):
                for wx in range(gw - 4):
                    window = sum(
                        mask[(wy + dy) * gw + wx + dx]
                        for dy in range(5) for dx in range(5)) / 25
                    if window > density:
                        density = window
            global_moving = global_moving or mean >= 0.45
            concentrated_moving = concentrated_moving or (
                0.005 <= fraction <= 0.04 and density >= 0.6
                and mean >= 0.08)
            if mean > best["edge_diff"]:
                best = {"edge_diff": round(mean, 4),
                        "changed_fraction": round(fraction, 4),
                        "window_density": round(density, 3),
                        "moving": best["moving"]}
    best["moving"] = bool(global_moving or concentrated_moving)
    if global_moving and not concentrated_moving:
        floors = sorted(
            sorted(grid)[len(grid) // 2] for grid in grids)
        floor = floors[len(floors) // 2]
        if floor >= 0.6:
            with ThreadPoolExecutor(
                    max_workers=len(sample_paths)) as pool:
                blurred = list(pool.map(
                    lambda p: _frame_structure(p, blur_radius=4),
                    sample_paths))
            if all(g is not None for g in blurred):
                blurred_diff = max(
                    sum(abs(a - b) for a, b in zip(
                        blurred[i], blurred[j])) / len(blurred[i])
                    for i in range(len(blurred))
                    for j in range(i + 1, len(blurred)))
                best["edge_floor_median"] = round(floor, 4)
                best["blurred_edge_diff"] = round(blurred_diff, 4)
                if blurred_diff < 0.2:
                    best["moving"] = False
                    best["noise_veto"] = True
    return best


# Extracted video frames (main + blank-guard samples) per
# (video identity, timestamp, stream, quality, extension). The
# same file checked twice in one process -- duplicate video
# checks, fix's before/after, watch iterations, verify-dir over
# claims sharing a render -- re-ran 8 ffmpeg seeks/decodes for
# byte-identical JPEGs every time; the metrics/decode content
# caches (loop305) only saved re-measuring them. Only successful
# extracts are cached, with their stderr, so a corrupt-GOP file
# whose extract exits 0 under error concealment still reproduces
# its decode-error count from cache instead of passing clean.
_FRAME_CACHE: dict = {}
_FRAME_CACHE_BYTES = 0
_FRAME_CACHE_BUDGET = 64 * 1024 * 1024
_FRAME_CACHE_ENTRY_CAP = 16 * 1024 * 1024


def _frame_cache_get(key):
    if key is None:
        return None
    with _CACHE_LOCK:
        return _FRAME_CACHE.get(key)


def _frame_cache_put(key, stderr, data):
    global _FRAME_CACHE_BYTES
    if key is None or not data \
            or len(data) > _FRAME_CACHE_ENTRY_CAP:
        return
    with _CACHE_LOCK:
        old = _FRAME_CACHE.get(key)
        if old is not None:
            _FRAME_CACHE_BYTES -= len(old[1])
        if _FRAME_CACHE_BYTES + len(data) > _FRAME_CACHE_BUDGET:
            _FRAME_CACHE.clear()
            _FRAME_CACHE_BYTES = 0
        _FRAME_CACHE[key] = (stderr, data)
        _FRAME_CACHE_BYTES += len(data)


def _write_cached_frame(out, data):
    """Publish cached frame bytes atomically; False on failure
    (the caller then extracts for real, so the failure wording
    stays ffmpeg's). Temp sibling + replace, never a truncating
    write through a planted symlink at the evidence path."""
    import uuid
    tmp = os.path.join(
        os.path.dirname(os.path.abspath(out)),
        f".frame-{os.getpid()}-{uuid.uuid4().hex}.tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp, out)
        return True
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        return False


def _video_extension_mismatch(path, format_name, video_codec,
                              audio_codec=""):
    """Failure text when a known video extension lies about format.

    Delegates to _videofix.probe.video_extension_mismatch, shared
    with the score's container leg so the two cannot drift
    (loop-156); see there for the loop-92 rationale."""
    from ._videofix.probe import video_extension_mismatch
    return video_extension_mismatch(path, format_name, video_codec,
                                    audio_codec)


def _check_video(check, base_dir, bundle_dir):
    path = _resolve(check["path"], base_dir)
    evidence = {"path": path, "exists": os.path.isfile(path)}
    if not evidence["exists"]:
        return evidence, [f"video does not exist: {path}"]
    evidence["bytes"] = os.path.getsize(path)
    probe = _ffprobe(path)
    if probe is None:
        return evidence, ["ffprobe failed or missing: cannot verify video"]
    fmt = probe.get("format", {})
    # Finite-or-0: a NaN duration satisfied every bound (all
    # comparisons False) and read as a verified length. Span,
    # not raw format duration: Matroska/ASF report the end
    # timestamp, so a 6s clip at a 3600s offset read as 3606s
    # and satisfied min_duration 3000 (loop-92).
    from ._videofix.probe import container_span
    duration = container_span(probe)
    # Cover art is a "video" stream with attached_pic disposition;
    # it is not the video. An mp3/m4a with a 360x640 cover satisfied
    # width/height/aspect/has_audio/min_duration here (only an
    # incidental frame-extract failure saved it) while video-score
    # already rejected it (loop-17). Same rule as _videofix.probe.
    # Judge the stream a player shows: the disposition-default
    # one. First-stream judging let a legit moving stream 0 cover
    # for the black/static default stream every player displayed
    # (loop-54); probe/analyze select the same stream.
    from ._videofix.probe import (audio_streams, mp4_faststart,
                                  pix_fmt_has_alpha,
                                  selected_audio_stream,
                                  selected_subtitle_stream,
                                  selected_video_stream,
                                  video_streams)
    video = selected_video_stream(probe)
    stream_count = len(video_streams(probe))
    # The audio a player plays, same rule as video: first-stream
    # judging let a non-default AAC track satisfy audio_codec
    # while the default silent Opus track played (loop-92).
    audio = selected_audio_stream(probe)
    audio_count = len(audio_streams(probe))
    has_audio = audio is not None
    if video is None:
        return evidence, ["no video stream found (cover art / "
                          "attached_pic does not count as video)"]
    width, height = int(video.get("width", 0)), int(video.get("height", 0))
    disp_w, disp_h = _display_dimensions(video, width, height)
    fps = _frame_rate(video)
    evidence.update({
        "duration": round(duration, 3),
        "width": width,
        "height": height,
        "display_width": disp_w,
        "display_height": disp_h,
        # SAR/rotation behind the displayed dims (loop-296):
        # coded 180x1280 at SAR 4:1 proved "720x1280" with the
        # stretch nowhere in the receipt.
        "sample_aspect_ratio": video.get(
            "sample_aspect_ratio", "") or "",
        "rotation": next(
            (side.get("rotation") for side in
             video.get("side_data_list") or []
             if isinstance(side, dict)
             and side.get("rotation") is not None),
            (video.get("tags") or {}).get("rotate", 0)),
        "aspect_ratio": round(disp_w / disp_h, 4) if disp_h else None,
        "fps": round(fps, 3),
        "video_codec": video.get("codec_name", ""),
        # Profile/level/tag (loop-257): "h264" hid High 4:4:4
        # Predictive encodes feed decoders reject.
        "video_profile": video.get("profile", "") or "",
        "video_level": video.get("level") or 0,
        "codec_tag": video.get("codec_tag_string", "") or "",
        "audio_codec": (audio or {}).get("codec_name", ""),
        "has_audio": has_audio,
        "video_stream_index": video.get("index"),
        "video_stream_count": stream_count,
        "audio_stream_index": (audio or {}).get("index"),
        "audio_stream_count": audio_count,
        "container_format": fmt.get("format_name", "") or "",
        "pix_fmt": video.get("pix_fmt", "") or "",
        "has_alpha": pix_fmt_has_alpha(video.get("pix_fmt", "")),
        "color_space": video.get("color_space", "") or "",
        "color_transfer": video.get("color_transfer", "") or "",
        "color_primaries": video.get("color_primaries", "") or "",
        "is_hdr": (video.get("color_transfer") in
                   ("smpte2084", "arib-std-b67")
                   or video.get("color_primaries") == "bt2020"),
        "subtitle_stream_count": sum(
            1 for stream in probe.get("streams", [])
            if stream.get("codec_type") == "subtitle"),
        # Colour range / field order / faststart / judged
        # subtitle track identity (loop-156): full-range,
        # interlaced, moov-at-end and wrong-language-default
        # files proved identically to clean ones, with no
        # evidence naming what was actually proved.
        "color_range": video.get("color_range", "") or "",
        "field_order": video.get("field_order", "") or "",
        "faststart": mp4_faststart(
            path, fmt.get("format_name", "") or ""),
    })
    # Judged audio identity + encode facts (loop-191): an
    # audio-description/commentary/dub default track, stream
    # bitrates and chapter count were invisible in the receipt.
    if audio is not None:
        _atags = audio.get("tags") or {}
        evidence.update({
            "audio_language": str(_atags.get("language") or ""),
            "audio_title": str(_atags.get("title")
                               or _atags.get("name") or ""),
            "audio_dispositions": sorted(
                name for name, flag in
                (audio.get("disposition") or {}).items()
                if flag and name != "default"),
        })
    for _field, _stream in (("video_bit_rate", video),
                            ("audio_bit_rate", audio)):
        try:
            evidence[_field] = int(
                (_stream or {}).get("bit_rate") or 0)
        except (TypeError, ValueError):
            evidence[_field] = 0
    evidence["chapters"] = len(probe.get("chapters") or [])
    _subtitle = selected_subtitle_stream(probe)
    if _subtitle is not None:
        _disp = _subtitle.get("disposition") or {}
        evidence.update({
            "subtitle_stream_index": _subtitle.get("index"),
            "subtitle_codec": _subtitle.get("codec_name", ""),
            "subtitle_language": str(
                (_subtitle.get("tags") or {}).get("language")
                or ""),
            "subtitle_default": bool(_disp.get("default")),
            "subtitle_forced": bool(_disp.get("forced")),
        })
    failures = []
    # Edit-list presentation longer than the container span
    # (repeat/hold/dwell elst): players present it, ffprobe
    # duration and the sample seeks below judge only the span,
    # so max_duration/not_static would prove half the timeline
    # (loop-124). A trim elst (<= span) is honoured by ffmpeg
    # and stays legal.
    from ._videofix.probe import edit_list_presentation
    presentation = edit_list_presentation(
        path, evidence["container_format"])
    if presentation:
        evidence["edit_list_presentation"] = round(presentation, 3)
        if duration >= 1.0 and presentation > \
                duration + max(1.0, duration * 0.1):
            failures.append(
                f"edit list presents {presentation:.2f}s over a "
                f"{duration:.2f}s container span (repeat/hold/"
                f"dwell segments players show but duration and "
                f"frame samples do not cover); re-mux without "
                f"the edit list")
    mismatch = _video_extension_mismatch(
        path, evidence["container_format"], evidence["video_codec"],
        evidence["audio_codec"])
    if mismatch:
        failures.append(mismatch)
    if check.get("min_duration") is not None and duration < check["min_duration"]:
        failures.append(f"duration {duration:.2f}s < min "
                        f"{check['min_duration']}s")
    if check.get("max_duration") is not None and duration > check["max_duration"]:
        failures.append(f"duration {duration:.2f}s > max "
                        f"{check['max_duration']}s")
    # Picture coverage: container duration is the LONGEST stream's.
    # A 3s picture starting at t=5 under 8s of audio satisfied
    # min_duration 7 (players show black for 5s; the quarter-sample
    # seeks landed on the first real frame and looked textured).
    # Fail when the video stream leaves a material head/tail of the
    # container without picture; small muxing offsets/audio overhang
    # stay legal under the slack below. Stream spans come from
    # stream_span: Matroska/WebM report no stream duration, so
    # the DURATION end tag is the span there -- reading only the
    # duration field skipped every tail leg on .mkv/.webm
    # (loop-308). A span neither source states skips the tail
    # leg; the sample seeks still guard the picture.
    # Relative to the container start: TS captures carry a PCR
    # start offset on every stream, which is not a black head.
    from ._videofix.probe import stream_span
    fmt_start = _probe_number(fmt.get("start_time"))
    v_start, v_dur = stream_span(video, fmt_start)
    evidence["video_start"] = round(v_start, 3)
    evidence["video_duration"] = round(v_dur, 3) if v_dur else None
    # Judged audio span too (loop-156): a late/early-ending
    # audio track is a lip-sync/hook fact the receipt hid.
    _a_start = _a_dur = 0.0
    if audio is not None:
        _a_start, _a_dur = stream_span(audio, fmt_start)
        evidence["audio_start"] = round(_a_start, 3)
        evidence["audio_duration"] = round(_a_dur, 3) \
            if _a_dur else None
    if duration >= 1.0:
        # Picture absence is black on screen: max(1s, 10%)
        # slack passed a 0.9s black head / 2s black tail
        # (loop-257, same tightening as the score coverage
        # leg). Muxing offsets stay legal under 0.75s/3%.
        slack = max(0.75, duration * 0.03)
        if v_start > slack:
            failures.append(
                f"video stream starts at {v_start:.2f}s of a "
                f"{duration:.2f}s container (no picture for the "
                f"first {v_start:.2f}s)")
        if v_dur and v_start + v_dur < duration - slack:
            failures.append(
                f"video stream ends at {v_start + v_dur:.2f}s of a "
                f"{duration:.2f}s container (picture covers "
                f"{v_dur:.2f}s; the rest is audio-only/black)")
        # Audio coverage, when the claim asserts audio
        # (loop-308): has_audio/audio_codec judged existence
        # and codec only, so a 0.2s sting under 6s of picture
        # satisfied has_audio: true + audio_codec: aac -- the
        # picture leg's mirror image, and scaffold/template
        # claims assert has_audio whenever a track exists.
        # Unasserted audio is not judged: a short sting on a
        # claim that never mentions audio breaks no promise.
        # Same slack as picture; unknown span skips the tail.
        if audio is not None and (
                check.get("has_audio") is True
                or check.get("audio_codec") is not None):
            if _a_start > slack:
                failures.append(
                    f"audio stream starts at {_a_start:.2f}s of "
                    f"a {duration:.2f}s container (no audio for "
                    f"the first {_a_start:.2f}s; has_audio/"
                    f"audio_codec claim a track that covers the "
                    f"video)")
            if _a_dur and _a_start + _a_dur < duration - slack:
                failures.append(
                    f"audio stream ends at "
                    f"{_a_start + _a_dur:.2f}s of a "
                    f"{duration:.2f}s container (audio covers "
                    f"{_a_dur:.2f}s; the rest is silent)")
    # Dimension bounds judge DISPLAYED dims (SAR + rotation),
    # like aspect_ratio and the image check's EXIF dims: coded
    # 360x640 rotated 90 displays 640x360 landscape but satisfied
    # width 360/height 640, while a landscape-coded phone clip
    # displaying 360x640 portrait failed that claim (loop-156).
    # Coded dims stay in the evidence as width/height.
    for field_name, actual, coded in (
            ("width", disp_w, width), ("height", disp_h, height)):
        shown = (f"{actual} displayed (coded {coded})"
                 if actual != coded else f"{actual}")
        if check.get(field_name) is not None and actual != check[field_name]:
            failures.append(f"video {field_name} {shown}, "
                            f"want {check[field_name]}")
        lo = check.get(f"min_{field_name}")
        if lo is not None and actual < lo:
            failures.append(f"video {field_name} {shown} < min {lo}")
        hi = check.get(f"max_{field_name}")
        if hi is not None and actual > hi:
            failures.append(f"video {field_name} {shown} > max {hi}")
    if check.get("has_audio") is not None and has_audio != check["has_audio"]:
        failures.append(f"has_audio={has_audio}, want {check['has_audio']}")
    # Stream spec: what platforms actually gate on. A 2fps slideshow,
    # a square export claimed as 9:16, or an HEVC file that will not
    # embed/play everywhere all passed duration+resolution alone.
    if check.get("aspect_ratio") is not None:
        raw = check["aspect_ratio"]
        if isinstance(raw, str):
            num, _, den = raw.partition(":")
            want = float(num) / float(den)
        else:
            want = float(raw)
        if not disp_h or not disp_w:
            failures.append("cannot verify aspect_ratio: ffprobe "
                            "reported no dimensions")
        elif abs(disp_w / disp_h - want) > 0.01 * want:
            failures.append(
                f"aspect ratio {disp_w}x{disp_h} "
                f"({disp_w / disp_h:.4f}) != {raw} ({want:.4f}) "
                f"beyond 1% tolerance")
    if check.get("min_fps") is not None or check.get("max_fps") is not None:
        if fps <= 0:
            failures.append("cannot verify fps bounds: ffprobe "
                            "reported no frame rate")
        else:
            # 29.97 must satisfy min_fps 30-style claims written
            # loosely, and 23.976 min_fps 24: allow 1% slack.
            if check.get("min_fps") is not None \
                    and fps < check["min_fps"] * 0.99:
                failures.append(f"fps {fps:.3f} < min_fps "
                                f"{check['min_fps']}")
            if check.get("max_fps") is not None \
                    and fps > check["max_fps"] * 1.01:
                failures.append(f"fps {fps:.3f} > max_fps "
                                f"{check['max_fps']}")
    # Effective (unique-picture) fps behind min_fps (loop-296):
    # avg_frame_rate alone let a 2-5 unique-fps slideshow
    # duplicated into a 30fps container satisfy min_fps 24.
    # Animation on twos and flat held-pose work legitimately
    # change picture at half the container rate, so only the
    # extreme disguise fails -- effective under a quarter of
    # the claimed rate with most frames duplicated -- and the
    # measured rate is named in the evidence either way. The
    # score's combined decode fills the same cache, so a claim
    # with both checks pays the 64x64 decode once.
    if check.get("min_fps") is not None \
            and check["min_fps"] >= 12 and fps > 0 \
            and duration >= 1.0:
        try:
            from ._videofix.analyze import frame_timing_metrics
            timing = frame_timing_metrics(
                path, stream_index=video.get("index"),
                pix_fmt=video.get("pix_fmt", "") or "",
                duration=duration)
        except Exception:
            timing = {}
        if timing.get("effective_fps") is not None:
            evidence["effective_fps"] = round(
                timing["effective_fps"], 3)
            evidence["duplicate_frame_ratio"] = round(
                timing.get("duplicate_frame_ratio") or 0.0, 4)
            if timing.get("time_weighted_fps") is not None:
                evidence["time_weighted_fps"] = round(
                    timing["time_weighted_fps"], 3)
            if timing["effective_fps"] < check["min_fps"] / 4 \
                    and (timing.get("duplicate_frame_ratio")
                         or 0.0) > 0.5:
                failures.append(
                    f"effective fps {timing['effective_fps']:.1f} "
                    f"unique pictures/s ({evidence['duplicate_frame_ratio']:.0%} "
                    f"duplicated frames in a {fps:.0f}fps "
                    f"container) < min_fps {check['min_fps']}: "
                    f"duplicated frames are not frame rate")
    for field_name, actual in (("video_codec", evidence["video_codec"]),
                               ("audio_codec", evidence["audio_codec"])):
        wanted = check.get(field_name)
        if wanted is None:
            continue
        if not actual:
            failures.append(f"cannot verify {field_name}: no "
                            f"{field_name.split('_')[0]} stream/codec "
                            f"reported by ffprobe")
        elif not _codec_allowed(actual, wanted):
            failures.append(f"{field_name} {actual!r} not in "
                            f"allowed {wanted!r}")
    # Extract a frame as visual evidence.
    ffmpeg = safe_which("ffmpeg")
    frame_at = check.get("frame_at", min(1.0, duration / 2 if duration else 0))
    if ffmpeg:
        out_dir = bundle_dir or os.path.join(
            os.path.dirname(os.path.abspath(path)), ".showproof-evidence")
        os.makedirs(out_dir, exist_ok=True)
        # Without a bundle the frame dir is shared by every check on
        # this file (and same-stem siblings a.mp4/a.mov): name it per
        # check, or parallel extracts overwrite/unlink each other's
        # frame and blank-guard samples mid-decode. In a bundle the
        # per-check subdir already separates them.
        suffix = "" if bundle_dir else _evidence_suffix()
        # Alpha video extracts as PNG: a JPEG drops alpha, so a
        # fully transparent (invisible) video's hidden RGB passed
        # blank/not_static as textured moving picture (loop-54).
        # PNG keeps alpha; the stdev/structure legs composite it.
        frame_ext = ".png" if evidence["has_alpha"] else ".jpg"
        frame = _claim_evidence_path(os.path.join(
            out_dir,
            f"frame-{os.path.splitext(os.path.basename(path))[0]}"
            f"{suffix}{frame_ext}"))
        # Main frame + blank-guard samples are independent seeks into the
        # same file; extract them concurrently (subprocess-bound).
        # Results/failures below are identical to the sequential form.
        not_static = check.get("not_static") is True
        sample_jobs = []
        if duration >= 0.2:
            # Seven samples at irregular fractions, not three
            # quarters: a 92%-black video with textured flashes
            # exactly at 25/50/75% (and the default frame_at) passed
            # the blank guard, and round eighths align with the
            # same flashes (loop-17). Fixed points are still
            # gameable in principle -- the score check's blackdetect
            # is the full-decode proof -- but majority-blank across
            # irregular samples is a real sanity bar.
            sample_jobs = [(at, frame + f".{int(at * 1000)}{frame_ext}")
                           for at in _video_sample_times(
                               duration, fps, v_start, v_dur)]

        # Jobs sharing a timestamp (frame_at on a quarter mark is
        # the common case) share one seek/decode: one ffmpeg with
        # an output per job writes byte-identical JPEGs to the
        # separate runs, at their own qualities.
        jobs = [(frame_at, frame, "3")] + [
            (at, tmp, "5") for at, tmp in sample_jobs]
        # Serve repeat extracts of this exact file from the frame
        # cache; only misses pay an ffmpeg seek/decode.
        video_key = _file_key(path)
        stream_index = video.get("index", 0)
        job_keys = [
            (video_key, at, stream_index, quality, frame_ext)
            if video_key is not None else None
            for at, _out, quality in jobs]
        procs = [None] * len(jobs)
        groups: dict = {}
        for index, (at, out, quality) in enumerate(jobs):
            hit = _frame_cache_get(job_keys[index])
            if hit is not None and _write_cached_frame(out, hit[1]):
                procs[index] = subprocess.CompletedProcess(
                    [], 0, stdout="", stderr=hit[0])
            else:
                groups.setdefault(at, []).append(
                    (index, out, quality))

        def _extract_group(at, outputs):
            cmd = [ffmpeg, "-v", "error", "-y", "-ss", str(at),
                   "-i", path]
            for _index, out, quality in outputs:
                # Map the stream the spec fields measured: default
                # selection picks the "best" video stream, so with
                # several video streams the evidence frame could
                # come from a different stream than width/codec did.
                cmd += ["-map", f"0:{video.get('index', 0)}",
                        "-frames:v", "1", "-q:v", quality, out]
            return subprocess.run(cmd, capture_output=True,
                                  text=True, timeout=120,
                                  env=safe_env())

        if groups:
            with ThreadPoolExecutor(max_workers=len(groups)) as pool:
                futures = {pool.submit(_extract_group, at, outputs):
                           outputs
                           for at, outputs in groups.items()}
                for future, outputs in futures.items():
                    result = future.result()
                    for index, _out, _quality in outputs:
                        procs[index] = result
            # Cache the fresh extracts, but only if the video is
            # still the file that was keyed: a swap mid-extract
            # must not store the new file's frames (or its clean
            # stderr) under the old identity.
            if video_key is not None \
                    and _file_key(path) == video_key:
                for outputs in groups.values():
                    for index, out, _quality in outputs:
                        result = procs[index]
                        if result.returncode != 0:
                            continue
                        try:
                            if os.path.getsize(out) \
                                    > _FRAME_CACHE_ENTRY_CAP:
                                continue
                            with open(out, "rb") as fh:
                                data = fh.read(
                                    _FRAME_CACHE_ENTRY_CAP + 1)
                        except OSError:
                            continue
                        _frame_cache_put(job_keys[index],
                                         result.stderr or "", data)
        proc, sample_procs = procs[0], procs[1:]
        # Decoder errors during the sampled extracts
        # (loop-257): error concealment produces a frame and
        # exit 0 over corrupt GOPs, so a mid-stream-corrupt
        # file passed blank/not_static on concealed pixels.
        # Count per extract group (shared-timestamp jobs share
        # one decode); >=10 in one group is a corrupt picture,
        # not a capture glitch. The score leg counts the full
        # decode; this judges what the samples touched.
        from ._videofix.probe import count_decode_errors
        _decode_errors = max(
            (count_decode_errors(p.stderr or "")
             for p in {id(p): p for p in procs}.values()),
            default=0)
        evidence["decode_error_count"] = _decode_errors
        if _decode_errors >= 10:
            failures.append(
                f"video decoder reported {_decode_errors} errors "
                f"extracting sampled frames (corrupt frames "
                f"hidden by error concealment are not verified "
                f"picture)")
        if proc.returncode == 0 and os.path.isfile(frame):
            evidence["frame"] = frame
            evidence["frame_at"] = frame_at
            # Stdev decodes are independent ffmpeg runs like the
            # extracts above; do main + blank-guard samples concurrently
            # instead of four sequential decodes. Order/results and
            # failure wording are identical to the sequential form.
            sample_tmps = [tmp for (at, tmp), p2
                           in zip(sample_jobs, sample_procs)
                           if p2.returncode == 0 and os.path.isfile(tmp)]
            with ThreadPoolExecutor(
                    max_workers=1 + len(sample_tmps)) as pool:
                stdev_future = pool.submit(_image_stdev, frame)
                sample_futures = [pool.submit(_image_stdev, tmp)
                                  for tmp in sample_tmps]
                stdev = stdev_future.result()
                sampled = [f.result() for f in sample_futures]
            # Motion gate (opt-in not_static, scaffold sets it):
            # a frozen textured frame passes every blank/spec test
            # while proving no render happened. Compare the first
            # sampled frame against each later sample; a real
            # video changes somewhere across seven irregular
            # points, a static loop differs only by codec noise.
            structure = None
            if not_static and len(sample_tmps) >= 2:
                structure = _structural_motion(sample_tmps)
                if structure is not None:
                    evidence["structural_motion"] = structure
            if any(check.get(f) is not None
                   for f in AESTHETIC_FIELDS):
                # Median sampled-frame aesthetic metrics: one
                # rich title card cannot carry a plain film.
                rows = []
                from .visual import image_metrics
                for tmp in sample_tmps or [frame]:
                    decoded = image_metrics(tmp, visual_qa=True)
                    qa = (decoded.get("metrics") or {}).get(
                        "visual_qa")
                    if isinstance(qa, dict):
                        rows.append(qa)
                if rows:
                    def _median(values):
                        ordered = sorted(values)
                        mid = len(ordered) // 2
                        return (ordered[mid] if len(ordered) % 2
                                else (ordered[mid - 1]
                                      + ordered[mid]) / 2)
                    metrics = {
                        metric: round(_median(
                            [row[metric] for row in rows]), 6)
                        for _f, metric, *_rest in AESTHETIC_BOUNDS}
                    metrics["aesthetic_richness_score"] = round(
                        _median([row["aesthetic_richness_score"]
                                 for row in rows]), 1)
                    metrics["frames_sampled"] = len(rows)
                    metrics["warnings"] = sorted({
                        warning for row in rows
                        for warning in row.get("warnings", [])
                        if any(word in warning for word in (
                            "palette", "subject coverage",
                            "composition mass", "hierarchy",
                            "gradient/texture"))})
                    evidence["aesthetic_richness"] = metrics
                    failures += _aesthetic_failures(
                        check, metrics, "video")
                else:
                    failures += _aesthetic_failures(
                        check, None, "video")
            for tmp in sample_tmps:
                os.unlink(tmp)
            evidence["frame_luma_stdev"] = stdev
            if stdev is None:
                failures.append(f"could not decode extracted frame "
                                f"at {frame_at}s to verify it is not "
                                f"blank")
            elif stdev < 2.0:
                failures.append(f"extracted frame at {frame_at}s looks "
                                f"blank (luma stdev {stdev})")
            # One good frame can hide a black video: the samples
            # above guard it, short clips included -- a 0.9s video
            # textured for 0.1s then black passed with frame_at in
            # the good part when this leg required >=1s (loop-54).
            if sample_jobs:
                evidence["sampled_frame_stdevs"] = sampled
                blank = sum(1 for s in sampled if s is not None and s < 2.0)
                if len(sampled) < len(sample_jobs) \
                        or any(s is None for s in sampled):
                    # Frames that cannot be extracted/decoded across
                    # the runtime are not evidence the video is fine:
                    # a short/corrupt tail must not hide behind one
                    # good frame at the start.
                    failures.append(
                        f"could not sample frames across the video "
                        f"(got {len(sampled)} of {len(sample_jobs)} "
                        f"samples, stdevs {sampled}); duration/content "
                        f"past the opening is unverified")
                elif blank * 2 > len(sampled):
                    failures.append(
                        f"video looks mostly blank/black: {blank}/"
                        f"{len(sampled)} sampled frames are flat "
                        f"(stdevs {sampled})")
            if not_static:
                if len(sample_tmps) < 2 or structure is None:
                    failures.append(
                        "could not verify the video moves "
                        "(not_static): too few sampled frames "
                        f"({len(sample_tmps)}) or undecodable "
                        "samples; a frozen frame is unverified, "
                        "not proven moving")
                elif not structure["moving"]:
                    failures.append(
                        f"video looks static/frozen: sampled frames "
                        f"show no structural change (edge diff "
                        f"{structure['edge_diff']}, changed "
                        f"{structure['changed_fraction']:.1%} of the "
                        f"picture area across {len(sample_tmps)} "
                        f"samples); grain, noise overlays, "
                        f"brightness/hue pulsing, corner overlays "
                        f"and letterbox bars over "
                        f"one still are not motion (remove "
                        f"not_static if a static card is the "
                        f"claimed deliverable)")
        else:
            for at, tmp in sample_jobs:
                if os.path.isfile(tmp):
                    os.unlink(tmp)
            failures.append(f"could not extract frame at {frame_at}s: "
                            f"{proc.stderr.strip()[:200]}")
    else:
        failures.append("ffmpeg missing: cannot extract frame evidence, "
                        "video not visually verified")
    return evidence, failures


# ---------------------------------------------------------- video-score ---

class _SlopgoneMissing(RuntimeError):
    """No scoring engine: no real slopgone, vendored engine broken,
    and no slopgone CLI on PATH."""


# Scoring is the slowest check (full audio+video decode); the same
# file+profile+captions flag scored twice in one process (duplicate
# video-score checks, fix's re-score of an unchanged file, watch
# iterations) must not pay it twice. Keyed by _file_key identity so
# a changed file re-scores. Only successes cached; deep-copied in
# and out so caller mutation cannot poison the cache.
_SCORE_CACHE: dict = {}


def _apply_cap_probe(result: dict, path: str, profile: str,
                     audio_stream: int | None = None) -> dict:
    """Swarm3 cap legs for engines that do not know them.

    The vendored engine measures and caps internally; an
    external slopgone (preferred for single-track speech)
    reports neither speech-presence nor test-pattern, so its
    100 for a sine under a colour chart must not reach the
    receipt. Measure the capped probe here and append the
    same zero-weight legs; _cap_static_score then applies
    the caps from their statuses. Any probe failure leaves
    the result untouched (legs unmeasured, never invented)."""
    if not isinstance(result, dict) \
            or result.get("via") == "vendored":
        return result
    names = {c.get("name") for c in result.get("checks", [])
             if isinstance(c, dict)}
    if {"speech-presence", "test-pattern", "sound-sync",
            "edge-clipping", "contrast", "subject-travel",
            "motion-smoothness", "scene-variety",
            "label-collision", "subtitle-safe-zone",
            "aesthetic-richness",
            "palette-richness", "subject-scale",
            "composition-thirds", "easing", "depth-layers",
            "title-reveal"} <= names:
        return result
    try:
        from ._videofix.analyze import (
            cached_video_leg, cap_probe_metrics,
            frame_timing_metrics)
        from ._videofix.probe import probe
        from ._videofix.score import evaluate_cap_legs
        info = probe(path, audio_stream=audio_stream)
        metrics = cap_probe_metrics(info)
        # Visual-quality legs also read the frame-timing
        # series (judder) and structural change (variety);
        # timing rides its cache (one 64x64 decode at most),
        # structural reads the cached video leg.
        metrics.update(frame_timing_metrics(
            path, stream_index=info.video_stream_index,
            pix_fmt=info.pix_fmt, duration=info.duration))
        leg = cached_video_leg(path) or {}
        if leg.get("structural_max_diff") is not None:
            metrics["structural_max_diff"] = \
                leg["structural_max_diff"]
        legs, _cap = evaluate_cap_legs(
            metrics, profile=profile, duration=info.duration,
            has_audio=bool(info.has_audio),
            has_video=bool(info.has_video))
    except Exception:
        return result
    if not legs:
        return result
    result = {**result, "checks": [
        *(result.get("checks") or []),
        *({"name": name, "status": status, "detail": detail,
           "fixable": False}
          for name, status, detail in legs
          if name not in names)]}
    for field_name in ("audio_env_cv", "audio_centroid_cv",
                       "picture_saturation",
                       "picture_unique_colors",
                       "sync_correlation",
                       "sync_best_correlation",
                       "sync_best_lag_seconds",
                       "sync_audio_events",
                       "sync_visual_events",
                       "edge_detail_ratio",
                       "edge_persistent_ratio",
                       "contrast_range", "subject_travel",
                       "subject_area_ratio",
                       "motion_diff_cv",
                       "motion_diff_autocorr",
                       "label_collision_frame_ratio",
                       "subtitle_intrusion_ratio",
                       "aesthetic_palette_hues",
                       "aesthetic_palette_harmony",
                       "aesthetic_subject_coverage",
                       "aesthetic_composition_balance",
                       "aesthetic_hierarchy_layers",
                       "aesthetic_gradient_texture",
                       "aesthetic_richness_score",
                       "palette_saturation",
                       "subject_scale_height_ratio",
                       "subject_scale_area_ratio",
                       "composition_center_lock_ratio",
                       "composition_thirds_distance",
                       "easing_jerk_ratio",
                       "depth_background_detail_ratio",
                       "depth_parallax_ratio",
                       "title_detail_peak_ratio",
                       "title_reveal_ratio"):
        if metrics.get(field_name) is not None:
            result[field_name] = round(metrics[field_name], 4)
    for field_name in ("subject_zones",
                       "subject_motion_samples",
                       "scene_palette_variety",
                       "palette_hue_bins",
                       "depth_detail_bands"):
        if metrics.get(field_name) is not None:
            result[field_name] = metrics[field_name]
    return result


def _slopgone_score(path: str, captions_burned: bool = False,
                    timeout: int = 600, profile: str = "speech",
                    audio_stream: int | None = None) -> dict:
    import copy
    key = _file_key(path)
    cache_key = (key, bool(captions_burned), profile, audio_stream) \
        if key is not None else None
    if cache_key is not None:
        with _CACHE_LOCK:
            hit = _SCORE_CACHE.get(cache_key)
        if hit is not None:
            return copy.deepcopy(hit)
    _raw_result = _slopgone_score_uncached(
        path, captions_burned=captions_burned, timeout=timeout,
        profile=profile, audio_stream=audio_stream)
    # Container span for the black-ratio cap: the raw probe is
    # cached by the scoring path above, so this is a dict hit.
    _duration = 0.0
    try:
        from ._videofix.probe import cached_raw_ffprobe, \
            container_span
        _cached = cached_raw_ffprobe(path)
        if _cached:
            _duration = container_span(_cached)
    except Exception:
        _duration = 0.0
    result = _cap_static_score(
        _apply_cap_probe(_raw_result, path, profile,
                         audio_stream=audio_stream),
        profile=profile,
        captions_burned=captions_burned, duration=_duration)
    if cache_key is not None:
        with _CACHE_LOCK:
            if len(_SCORE_CACHE) > 64:
                _SCORE_CACHE.clear()
            _SCORE_CACHE[cache_key] = copy.deepcopy(result)
    return result


def _cap_static_score(result: dict, profile: str = "speech",
                      captions_burned: bool = False,
                      duration: float = 0.0) -> dict:
    """Cap unproven post-ready claims below 85 for any engine.

    The vendored engine caps internally; an external slopgone
    (preferred for single-track speech) does not know the caps,
    and its 85 for a 100%-frozen still (loop-96), or its 100 for
    a silent/captionless clip whose speech legs skipped out of
    the denominator (loop-124), must not reach the receipt as
    post-ready. Same for a container/extension lie and a
    materially black picture (loop-156): the black cap needs
    the container span, which the caller passes from the cached
    probe; unknown duration leaves the vendored cap as the only
    black guard. A materially frozen picture (>1s and >15% of
    runtime, e.g. frozen head/tail padding or a long end-card
    under a moving head) caps the same way (loop-191/296),
    parsed from the frozen leg's percent detail."""
    if not isinstance(result, dict):
        return result
    statuses = {c.get("name"): c.get("status")
                for c in result.get("checks", [])
                if isinstance(c, dict)}
    capped = statuses.get("frozen-frames") == "fail" and \
        statuses.get("visual-change") == "fail"
    if profile == "speech" and statuses.get("captions") in (
            "skip", "fail"):
        capped = True
    if profile == "speech" and statuses.get("loudness") == "skip":
        capped = True
    if statuses.get("container") == "fail":
        capped = True
    # Loop-257 zero-weight cap legs, same parity rule.
    if any(statuses.get(name) == "fail" for name in
           ("picture-area", "decode-errors",
            "structural-change")):
        capped = True
    # Swarm3 cap legs, same parity rule: test-pattern fail and
    # speech-presence warn cap below post-ready; speech-
    # presence fail and a bed-flat sfx-restraint fail cap
    # below "close" (handled with stream-coverage below).
    if statuses.get("test-pattern") == "fail" \
            or statuses.get("speech-presence") == "warn" \
            or statuses.get("sfx-restraint") == "fail":
        capped = True
    if duration and statuses.get("black-frames") == "fail":
        for _check in result.get("checks", []):
            if not isinstance(_check, dict) or \
                    _check.get("name") != "black-frames":
                continue
            _match = re.search(r"([\d.]+)s black",
                               str(_check.get("detail") or ""))
            if _match:
                _black = float(_match.group(1))
                if _black > 1.0 and _black / duration > 0.15:
                    capped = True
    if duration and statuses.get("frozen-frames") == "fail":
        for _check in result.get("checks", []):
            if not isinstance(_check, dict) or \
                    _check.get("name") != "frozen-frames":
                continue
            _match = re.search(r"([\d.]+)% frozen",
                               str(_check.get("detail") or ""))
            if _match:
                _ratio = float(_match.group(1)) / 100.0
                # Same bar as the vendored leg (loop-296):
                # >1s and >15% frozen caps, parity with black.
                if _ratio > 0.15 and _ratio * duration > 1.0:
                    capped = True
    if capped and isinstance(result.get("score"), (int, float)) \
            and result["score"] > 84:
        result = {**result, "score": 84,
                  "grade": "close" if result.get("grade")
                  == "post-ready" else result.get("grade", "")}
    # Coverage failure caps below "close" in the vendored
    # engine; an external engine reporting the leg without
    # the cap must not reach the receipt above it (loop-257).
    # Same for speech-presence fail and the bed-flat
    # sfx-restraint fail (swarm3; the flat-bed verdict rides
    # in the leg detail, the only channel an external result
    # carries).
    # An external engine too old to report stream-coverage at
    # all leaves the uncovered tail unverified (loop-92): its
    # score must not reach the receipt above the coverage cap
    # just because the leg is absent rather than failing. The
    # import path falls back to the vendored engine below, so
    # this guards the CLI path (vendored unavailable).
    if result.get("via") in ("import", "cli") \
            and "stream-coverage" not in statuses \
            and isinstance(result.get("score"), (int, float)) \
            and result["score"] > 64:
        result = {**result, "score": 64,
                  "grade": "needs work" if result.get("grade")
                  in ("post-ready", "close")
                  else result.get("grade", "")}
    bed_flat = any(
        isinstance(_check, dict)
        and _check.get("name") == "sfx-restraint"
        and _check.get("status") == "fail"
        and "capped at 64" in str(_check.get("detail") or "")
        for _check in result.get("checks", []))
    if (statuses.get("stream-coverage") == "fail"
            or statuses.get("speech-presence") == "fail"
            or bed_flat) \
            and isinstance(result.get("score"), (int, float)) \
            and result["score"] > 64:
        result = {**result, "score": 64,
                  "grade": "needs work" if result.get("grade")
                  in ("post-ready", "close")
                  else result.get("grade", "")}
    return result


def _slopgone_score_uncached(path: str, captions_burned: bool = False,
                             timeout: int = 600,
                             profile: str = "speech",
                             audio_stream: int | None = None) -> dict:
    """Score a video; returns {score, grade, profile, checks, via}.

    Real slopgone import first, vendored engine second, CLI subprocess
    last. Raises _SlopgoneMissing when none works — the caller turns
    that into a FAIL, never a pass. A non-default profile is only
    understood by the vendored engine, so it forces that path: an
    sfx claim must never be silently scored as speech by an external
    engine that does not know the field. Same for an explicit
    ``audio_stream`` and for multi-track files (loop-96): which
    track the silence/loudness legs judge must be the claimed /
    disposition-default track, recorded in the evidence -- an
    external engine's stream choice is not that contract.
    """
    multi_track = False
    if audio_stream is None and profile == "speech":
        try:
            from ._videofix.probe import (audio_streams, container_span,
                                          edit_list_presentation,
                                          raw_ffprobe,
                                          selected_audio_stream,
                                          selected_video_stream,
                                          subtitle_streams,
                                          video_extension_mismatch)
            data, _detail = raw_ffprobe(path)
            if data:
                video = selected_video_stream(data) or {}
                audio = selected_audio_stream(data) or {}
                # Vendored-only legs (loop-124): soft-subtitle
                # caption measurement, missing-audio speech
                # failure, HDR colour cap, edit-list
                # presentation. An external engine skipping
                # those legs scored silent/captionless/HDR/
                # repeat-edit files 100 post-ready. Container/
                # extension lie likewise (loop-156).
                multi_track = (
                    len(audio_streams(data)) > 1
                    or not audio_streams(data)
                    or bool(subtitle_streams(data))
                    or bool(video_extension_mismatch(
                        path,
                        (data.get("format") or {}).get(
                            "format_name", ""),
                        video.get("codec_name", ""),
                        audio.get("codec_name", "")))
                    or video.get("color_transfer") in
                    ("smpte2084", "arib-std-b67")
                    or video.get("color_primaries") == "bt2020"
                    or (edit_list_presentation(
                        path, (data.get("format") or {}).get(
                            "format_name", "")) or 0)
                    > container_span(data)
                    + max(1.0, container_span(data) * 0.1))
        except Exception:
            multi_track = False
    if profile != "speech" or audio_stream is not None or multi_track:
        from ._videofix.analyze import analyze
        from ._videofix.probe import probe
        from ._videofix.score import score
        result = score(analyze(probe(path, audio_stream=audio_stream)),
                       captions_burned=captions_burned, profile=profile)
        return {**result, "via": "vendored"}
    try:
        # `python -m showproof` puts the cwd on sys.path: a slopgone/
        # package sitting in the (untrusted) claim directory would
        # otherwise be imported and executed here, and could report
        # any score it likes. Only import an installed slopgone.
        import importlib.util
        spec = importlib.util.find_spec("slopgone")
        origin = os.path.realpath(spec.origin) if spec and spec.origin \
            else ""
        cwd = os.path.realpath(os.getcwd())
        if not origin or origin == cwd or origin.startswith(cwd + os.sep):
            raise ImportError("slopgone in cwd is not trusted")
        from slopgone.analyze import analyze
        from slopgone.probe import probe
        from slopgone.score import score
    except ImportError:
        pass
    else:
        result = score(analyze(probe(path)),
                       captions_burned=captions_burned)
        names = {c.get("name") for c in result.get("checks", [])
                 if isinstance(c, dict)}
        if "stream-coverage" not in names:
            # External engine predates the coverage leg: an
            # uncovered tail would score post-ready unverified
            # (loop-92). The vendored engine measures it.
            pass
        else:
            return {**result, "via": "import"}
    try:
        from ._videofix.analyze import analyze
        from ._videofix.probe import probe
        from ._videofix.score import score
    except ImportError:
        pass
    else:
        result = score(analyze(probe(path)),
                       captions_burned=captions_burned)
        return {**result, "via": "vendored"}
    exe = safe_which("slopgone")
    if not exe:
        raise _SlopgoneMissing(
            "no video-score engine available (real slopgone not "
            "importable, vendored engine failed to load, no slopgone "
            "CLI on PATH); video-score cannot verify quality — "
            "reinstall showproof, or install slopgone from its source "
            "checkout (it is not on PyPI)")
    cmd = [exe, "score", path, "--json"]
    if captions_burned:
        cmd.append("--captions-burned")
    proc = subprocess.run(cmd, capture_output=True, text=True,
                          timeout=timeout, env=safe_env())
    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError:
        raise RuntimeError(
            f"slopgone CLI gave no JSON (exit {proc.returncode}): "
            f"{(proc.stderr or proc.stdout).strip()[:300]}")
    result = payload.get("before", payload)
    if "score" not in result:
        raise RuntimeError(f"slopgone CLI JSON has no score: "
                           f"{str(payload)[:300]}")
    return {**result, "via": "cli"}


def _check_video_score(check, base_dir, bundle_dir):
    path = _resolve(check["path"], base_dir)
    min_score = check["min_score"]
    profile = check.get("profile", "speech")
    evidence = {"path": path, "exists": os.path.isfile(path),
                "min_score": min_score, "profile": profile}
    if not evidence["exists"]:
        return evidence, [f"video does not exist: {path}"]
    evidence["bytes"] = os.path.getsize(path)
    try:
        result = _slopgone_score(
            path,
            captions_burned=bool(check.get("captions_burned", False)),
            timeout=check.get("timeout", 600), profile=profile,
            audio_stream=check.get("audio_stream"))
    except _SlopgoneMissing as exc:
        evidence["slopgone"] = "missing"
        return evidence, [str(exc)]
    except subprocess.TimeoutExpired:
        return evidence, [f"slopgone timed out after "
                          f"{check.get('timeout', 600)}s scoring {path}"]
    except Exception as exc:  # scoring error is a FAIL with proof
        return evidence, [f"slopgone could not score video: "
                          f"{type(exc).__name__}: {exc}"]
    evidence.update({
        "score": result["score"],
        "grade": result.get("grade", ""),
        "checks": result.get("checks", []),
        "via": result.get("via", ""),
    })
    # Record the judged audio track (loop-96) when the engine
    # reports it; absent only from an external engine on a
    # single-track file, where the track is unambiguous anyway.
    evidence["captions_burned"] = bool(
        check.get("captions_burned", False))
    for field_name in ("audio_stream", "audio_stream_index",
                       "audio_streams", "captions_source",
                       "subtitle_stream_index", "subtitle_coverage",
                       "is_hdr", "edit_presentation",
                       # Container/codec/colour/timing identity
                       # (loop-156).
                       "container_format", "video_codec",
                       "audio_codec", "color_range", "field_order",
                       "subtitle_language", "subtitle_forced",
                       "video_start", "audio_start",
                       # Judged-track identity + encode facts
                       # (loop-191).
                       "audio_language", "audio_title",
                       "audio_dispositions", "pix_fmt",
                       "color_space", "video_bit_rate",
                       "audio_bit_rate", "chapters",
                       # Audible-band levels (loop-203).
                       "audio_mean_volume_db", "audible_mean_db",
                       "audio_out_of_band",
                       # Stereo honesty + invisible cues
                       # (loop-217).
                       "channel_rms_db", "mono_mean_db",
                       "audio_channel_fault",
                       "subtitle_invisible_cues",
                       # Timing/field/range honesty (loop-296).
                       "effective_fps", "duplicate_frame_ratio",
                       "time_weighted_fps", "max_frame_gap",
                       "interlaced_ratio", "coded_width",
                       "coded_height", "sample_aspect_ratio",
                       "rotation", "video_profile", "video_level",
                       "codec_tag", "active_picture_ratio",
                       "bar_fraction", "decode_error_count",
                       "structural_max_diff",
                       # Cap-probe metrics (swarm3).
                       "audio_env_cv", "audio_centroid_cv",
                       "picture_saturation",
                       "picture_unique_colors",
                       "sync_correlation",
                       "sync_best_correlation",
                       "sync_best_lag_seconds",
                       "sync_audio_events",
                       "sync_visual_events",
                       # Visual-quality metrics (vis/dec17-3).
                       "edge_detail_ratio",
                       "edge_persistent_ratio",
                       "contrast_range", "subject_travel",
                       "subject_zones", "subject_area_ratio",
                       "subject_motion_samples",
                       "scene_palette_variety",
                       "motion_diff_cv",
                       "motion_diff_autocorr",
                       "label_collision_frame_ratio",
                       "subtitle_intrusion_ratio",
                       "aesthetic_palette_hues",
                       "aesthetic_palette_harmony",
                       "aesthetic_subject_coverage",
                       "aesthetic_composition_balance",
                       "aesthetic_hierarchy_layers",
                       "aesthetic_gradient_texture",
                       "aesthetic_richness_score",
                       # Beauty metrics (beauty/dec18-5).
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
        if result.get(field_name) is not None:
            evidence[field_name] = result[field_name]
    failures = []
    if any(check.get(f) is not None for f in AESTHETIC_FIELDS):
        metrics = {
            "palette_hue_families": result.get(
                "aesthetic_palette_hues"),
            "palette_harmony": result.get(
                "aesthetic_palette_harmony"),
            "subject_coverage_ratio": result.get(
                "aesthetic_subject_coverage"),
            "composition_balance": result.get(
                "aesthetic_composition_balance"),
            "hierarchy_layers": result.get(
                "aesthetic_hierarchy_layers"),
            "gradient_texture_ratio": result.get(
                "aesthetic_gradient_texture"),
            "aesthetic_richness_score": result.get(
                "aesthetic_richness_score"),
        }
        evidence["aesthetic_richness"] = metrics
        failures += _aesthetic_failures(check, metrics, "video")
    if result["score"] < min_score:
        failing = [c["name"] for c in result.get("checks", [])
                   if c.get("status") == "fail"]
        detail = (f"slopgone score {result['score']}/100 "
                  f"({result.get('grade', '?')}, {profile} profile) "
                  f"< min_score {min_score}")
        if failing:
            detail += f"; failing checks: {', '.join(failing)}"
        failures.append(detail)
    return evidence, failures
