"""Visual evidence for showproof: contact sheets, screenshot checks,
image diffs, and PASS/FAIL stamps.

Stdlib + ffmpeg/ffprobe only. Every public function returns a plain
JSON-serializable evidence dict with at least {"type", "ok", "path"}.
Failures are reported as ok=False with an "error" string, never raised,
so a claim check can record them as evidence instead of crashing.

Image semantics (the adversarial bits):
- Dimensions are *display* dimensions: EXIF orientation 5-8 (JPEG APP1,
  PNG eXIf, WebP EXIF, TIFF tag 274) and container rotation (AVIF/HEIF
  irot via ffprobe side data) swap width/height, matching what a viewer
  shows and what ffmpeg's autorotation decodes.
- Alpha counts: pixels are composited over black AND over white before
  blank/diff metrics. A fully transparent image with colourful RGB under
  alpha=0 is blank; a black square drawn only in the alpha channel is
  not. Two images that differ only under transparency are identical.
- Animated images (GIF/APNG/WebP/AVIF sequence) are sampled across
  their duration, not judged on frame 1 alone. An animation with no
  more frames than the sample budget is decoded frame for frame, so
  a 10ms content frame between two 5s blanks is judged, not sampled
  past; fps sampling is only for animations over budget. Animated
  WebP, which ffmpeg's native decoder cannot read, is split into
  its ANMF frame bitstreams and composited (blend/dispose honoured)
  onto the canvas a viewer shows.
- A header is not proof: truncated/corrupt files that still decode a
  partial frame (ffmpeg exits 0 on a 30%-truncated JPEG/GIF) fail via
  decode-error detection, and images over 100 megapixels are refused
  before ffmpeg allocates gigabytes decoding them.
- A video file is not an image: an MP4 renamed .png fails the image
  check even though ffprobe happily reports its dimensions.
- Pixel aspect (PNG pHYs, JFIF density, GIF aspect, TIFF
  resolution, BMP ppm, AVIF pasp) is display shape: identical
  pixels at SAR 2:1 are not identical to SAR 1:1, and a diff or
  baseline across differing display aspects fails like a colour
  profile difference. Container structure viewers judge but the
  decoder ignores (APNG acTL/fcTL agreement, WebP VP8X flag/
  chunk agreement, PNG IDAT zlib completeness, JPEG EOI / GIF
  trailer / PNG IEND terminators) fails image/diff/baseline.
- Header dimensions must match the decoded stream (a VP8X canvas
  claiming 1920x1080 around a 64x64 frame fails), first EXIF/SOF/IFD
  wins where a file repeats them, and near-blank frames (subtle
  gradient/noise/tint, a lone pixel or spinner ring) are blank even
  when their stdev clears the floor. Blank metrics downscale by
  area averaging, never neighbour sampling: aliasing let a 1px
  dither (uniform grey to a viewer) measure stdev 127.5 at some
  sizes and dots parked on sampled positions pass as content.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import struct
import subprocess
import sys
import tempfile
import threading
import zlib
from array import array
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

try:
    from .toolpath import safe_env, safe_which
except ImportError:  # standalone file load, no package context
    import importlib.util as _ilu
    _spec = _ilu.spec_from_file_location(
        "showproof_toolpath",
        os.path.join(os.path.dirname(os.path.abspath(__file__)),
                     "toolpath.py"))
    _toolpath = _ilu.module_from_spec(_spec)
    _spec.loader.exec_module(_toolpath)
    safe_env, safe_which = _toolpath.safe_env, _toolpath.safe_which
    del _ilu, _spec, _toolpath

MAX_IMAGE_PIXELS = 100_000_000

# File-size cap for image evidence (image/diff inputs, screenshot
# and its baseline): a valid small image carrying a 65MiB ancillary
# chunk (PNG tEXt/iTXt, JPEG EXIF/XMP, trailing payload) is bundle
# denial of service, not proof -- it was hashed, decoded around,
# and copied into the bundle whole. 64MiB mirrors the screenshot
# capture cap (screenshot.MAX_CAPTURE_BYTES) and the document
# proof caps; the two constants must stay equal.
MAX_IMAGE_BYTES = 64 * 1024 * 1024

# Near-blank gates beyond stdev: a 245->255 gradient, +-4 noise, or
# white-on-248 all clear stdev >= 2 while showing nothing, and a
# single black pixel in a 100x100 (or a lone loading-spinner ring in
# a screenshot) clears it on contrast alone. A frame is blank when
# every channel stays within BLANK_CHANNEL_RANGE levels on both
# backdrops, or when its contrast-weighted content coverage is
# under BLANK_CONTENT_FRACTION (see _frame_content_metrics).
BLANK_CHANNEL_RANGE = 16
BLANK_CONTENT_FRACTION = 0.0005

# Codecs that are still/animated images, as ffprobe names them. av1/hevc
# only count inside an AVIF/HEIF brand (checked separately): an MP4 with
# an h264/av1 stream is a video, not image evidence.
IMAGE_CODECS = {
    "png", "apng", "mjpeg", "jpeg", "jpegls", "jpeg2000", "gif", "webp",
    "bmp", "svg", "tiff", "tga", "targa", "ppm", "pgm", "pbm", "pam",
    "dds", "exr", "hdr", "qoi", "jpegxl", "jpegxl_anim", "pcx", "sgi",
    "sunrast", "xbm", "xpm",
}
# ffprobe codec name -> the format name evidence/extension checks use.
# Animated JPEG XL probes as codec jpegxl_anim / format jpegxl_anim
# (not jpegxl/jpegxl_pipe) and TGA as targa: both real images used
# to fail as "not an image" because only the still names were known.
CODEC_FORMATS = {"mjpeg": "jpeg", "jpegxl_anim": "jpegxl",
                 "targa": "tga"}
_IMAGE_FORMATS = {  # ffprobe format_name values that are image containers
    "image2", "png_pipe", "apng", "gif", "webp_pipe", "bmp_pipe",
    "svg_pipe", "tiff_pipe", "jpeg_pipe", "mjpeg", "avif", "heif",
    "jpegxl_pipe", "jpegxl_anim", "qoi_pipe", "tga_pipe", "ico", "cur",
}

_DECODE_ERROR_PATTERNS = (
    "invalid data", "decoding error", "decode failed", "error decoding",
    "overread", "chunk too big", "premature end", "truncated",
    "corrupt", "lzw decode", "crc error", "invalid chunk",
    "bitstream error", "failed to decode", "missing picture",
    "invalid frame", "error while decoding", "concealing errors",
    "invalid data found", "image data not found", "no frame decoded",
    "conversion failed", "invalid buffer", "damaged", "not enough data",
    "invalid len", "invalid length", "premature end", "corrupt jpeg",
    "missing sos", "invalid sos", "bad magic", "invalid header",
    # Not corruption, but the detail line must name it: an ffmpeg
    # that dropped an option we pass (e.g. -vsync in ffmpeg 9)
    # otherwise surfaces only as the "no frame decoded" fallback.
    "unrecognized option",
)


# ---------------------------------------------------------------- helpers

def _run(cmd, timeout=300, text=True):
    """subprocess.run that never raises: timeouts/OS errors come back as
    a CompletedProcess with a nonzero returncode and the reason in
    stderr, so evidence functions keep their never-raise contract."""
    try:
        return subprocess.run(cmd, capture_output=True, text=text,
                              timeout=timeout, env=safe_env())
    except subprocess.TimeoutExpired as exc:
        err = exc.stderr or b""
        if isinstance(err, bytes) and text:
            err = err.decode("utf-8", "replace")
        elif isinstance(err, str) and not text:
            err = err.encode()
        msg = f"command timed out after {timeout}s: {cmd[0]}"
        err = (err + ("\n" if err else "") + msg) if text \
            else (err + b"\n" + msg.encode())
        return subprocess.CompletedProcess(cmd, 124, exc.stdout or
                                           ("" if text else b""), err)
    except OSError as exc:
        msg = f"could not run {cmd[0]}: {exc}"
        return subprocess.CompletedProcess(
            cmd, 127, "" if text else b"",
            msg if text else msg.encode())


def _ffmpeg():
    return safe_which("ffmpeg")


def _ffprobe():
    return safe_which("ffprobe")


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _base(kind, path):
    ev = {"type": kind, "ok": False, "path": os.path.abspath(path)}
    if os.path.isfile(path):
        ev["bytes"] = os.path.getsize(path)
        ev["sha256"] = _sha256(path)
    return ev


def _safe_float(value, default=0.0):
    try:
        out = float(value)
    except (TypeError, ValueError):
        return default
    return out if math.isfinite(out) else default


def _safe_int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


# Guarded by one lock: under --jobs, an unlocked
# `key in cache` / `cache[key]` pair races another thread's
# clear-on-overflow and raises KeyError, failing a good check.
_PROBE_CACHE = {}
_HEADER_CACHE = {}
_CACHE_LOCK = threading.Lock()


def _file_cache_key(path):
    try:
        st = os.stat(path)
    except OSError:
        return None
    # inode+ctime too: size+mtime alone let a swapped-in same-size
    # file with a restored mtime be served the old verdict (ctime
    # cannot be set from userspace). Same key as checks.py.
    return (os.path.realpath(path), st.st_ino, st.st_size,
            st.st_mtime_ns, st.st_ctime_ns)


def probe_media(path):
    """ffprobe one file -> dict (duration, width, height, codec, kind).

    Width/height are display dimensions (rotation applied). For
    AVIF/HEIF with both a primary still and an animation sequence,
    the sequence stream wins: it is what a viewer plays.
    """
    ffprobe = _ffprobe()
    if not ffprobe:
        return {"ok": False, "error": "ffprobe not found on PATH"}
    if not os.path.isfile(path):
        return {"ok": False, "error": f"file not found: {path}"}
    key = _file_cache_key(path)
    if key is not None:
        with _CACHE_LOCK:
            hit = _PROBE_CACHE.get(key)
        if hit is not None:
            return dict(hit)
    # Shared raw-ffprobe cache (checks/_videofix probe the same
    # file in the same claim): identical command and JSON, one
    # ffprobe per file identity instead of one per subsystem.
    # visual.py is also loadable standalone (no package), where
    # the relative import fails and ffprobe runs directly.
    try:
        from ._videofix.probe import raw_ffprobe
    except ImportError:
        raw_ffprobe = None
    try:
        if raw_ffprobe is not None:
            data, detail = raw_ffprobe(path)
        else:
            proc = _run([ffprobe, "-v", "quiet", "-print_format",
                         "json", "-show_format", "-show_streams",
                         path], timeout=120)
            if proc.returncode != 0:
                data, detail = None, proc.stderr.strip()
            else:
                data, detail = json.loads(proc.stdout), ""
    except subprocess.TimeoutExpired:
        return {"ok": False,
                "error": f"ffprobe failed: command timed out after "
                         f"120s: {ffprobe}"}
    except json.JSONDecodeError:
        return {"ok": False, "error": "ffprobe returned invalid JSON"}
    if data is None:
        return {"ok": False,
                "error": f"ffprobe failed: {detail[:200] or 'unreadable media'}"}
    fmt = data.get("format", {}) or {}
    out = {"ok": True,
           "duration": _safe_float(fmt.get("duration")),
           "format_name": fmt.get("format_name", "")}
    videos = [s for s in data.get("streams", [])
              if s.get("codec_type") == "video"]
    chosen = None
    if videos:
        # Animated AVIF/HEIF: stream 0 is the primary still, a later
        # stream carries the sequence. Prefer a multi-frame stream
        # when the codec is a sequence-capable image codec.
        for stream in videos:
            if stream.get("codec_name") in ("av1", "hevc") \
                    and _safe_int(stream.get("nb_frames")) > 1:
                chosen = stream
                break
        if chosen is None and out["format_name"] in ("ico", "cur"):
            # An icon is a size ladder of streams; the largest
            # entry is the display image, not stream 0 (16px).
            chosen = max(videos, key=lambda stream: (
                _safe_int(stream.get("width"))
                * _safe_int(stream.get("height"))))
        if chosen is None:
            for stream in videos:
                if not (stream.get("disposition") or {}).get("attached_pic"):
                    chosen = stream
                    break
        if chosen is None:
            chosen = videos[0]
    if chosen is not None:
        width = _safe_int(chosen.get("width"))
        height = _safe_int(chosen.get("height"))
        rotation = 0
        for side in chosen.get("side_data_list") or []:
            if "rotation" in side:
                rotation = _safe_int(side.get("rotation"))
        if not rotation:
            rotation = _safe_int((chosen.get("tags") or {}).get("rotate"))
        if abs(rotation) % 180 == 90:
            width, height = height, width
        # Pixel aspect: PNG pHYs / JFIF density / GIF aspect /
        # TIFF resolution / AVIF pasp make pixels non-square, so
        # the displayed shape is not width/height. ffprobe names
        # it sample_aspect_ratio; the raw decode ignores it, so
        # two files with identical pixels and SAR 1:1 vs 2:1
        # diffed identical though one displays twice as wide.
        sar = None
        raw_sar = str(chosen.get("sample_aspect_ratio") or "")
        if ":" in raw_sar:
            num, _, den = raw_sar.partition(":")
            try:
                num, den = int(num), int(den)
            except ValueError:
                num = den = 0
            if num > 0 and den > 0:
                import math as _math
                gcd = _math.gcd(num, den)
                sar = [num // gcd, den // gcd]
        out.update(width=width, height=height,
                   sample_aspect_ratio=sar,
                   stored_width=_safe_int(chosen.get("width")),
                   stored_height=_safe_int(chosen.get("height")),
                   codec=chosen.get("codec_name", ""),
                   fps=_fps(chosen.get("avg_frame_rate", "0/1")),
                   nb_frames=_safe_int(chosen.get("nb_frames")) or None,
                   rotation=rotation,
                   stream_index=videos.index(chosen))
        if not out["duration"]:
            out["duration"] = _safe_float(chosen.get("duration"))
    for stream in data.get("streams", []):
        if stream.get("codec_type") == "audio" and "audio_codec" not in out:
            out["audio_codec"] = stream.get("codec_name", "")
    codec = out.get("codec", "")
    # Animated JPEG XL reports no nb_frames/duration at all; the
    # codec name itself is the animation signal, or only frame 1
    # was ever judged.
    out["animated"] = codec == "jpegxl_anim" or bool(
        (out.get("nb_frames") or 0) > 1
        and codec in IMAGE_CODECS | {"av1", "hevc"})
    if codec in IMAGE_CODECS or out["format_name"] in _IMAGE_FORMATS:
        out["kind"] = "image"
    else:
        out["kind"] = "video" if out.get("duration", 0) > 0.1 \
            and out.get("width") else "image"
    if key is not None:
        with _CACHE_LOCK:
            if len(_PROBE_CACHE) > 128:
                _PROBE_CACHE.clear()
            _PROBE_CACHE[key] = dict(out)
    return out


def _fps(rate):
    try:
        num, den = rate.split("/")
        return round(float(num) / float(den), 3) if float(den) else 0.0
    except (ValueError, ZeroDivisionError, AttributeError):
        return 0.0


def _signalstats(path, extra_vf=""):
    """Run signalstats on first frame(s); return {YAVG: float, ...} or None.
    Kept for compatibility; image_stats no longer relies on it (it
    ignored alpha and sampled animated images unreliably)."""
    ffmpeg = _ffmpeg()
    if not ffmpeg:
        return None
    vf = (extra_vf + "," if extra_vf else "") + "signalstats,metadata=print"
    proc = _run([ffmpeg, "-hide_banner", "-nostats", "-i", path,
                 "-vf", vf, "-frames:v", "1", "-f", "null", "-"], timeout=120)
    stats = {}
    for key, val in re.findall(r"lavfi\.signalstats\.(\w+)=([\d.]+)", proc.stderr):
        stats[key] = float(val)
    return stats or None


# ------------------------------------------------- header dimension parse

def _tiff_tags(data):
    """{tag: first numeric value} from a TIFF/EXIF blob, or {}.

    Bounds-checked throughout: EXIF is attacker-controlled input."""
    tags = {}
    try:
        if data[:6] == b"Exif\x00\x00":
            data = data[6:]
        if len(data) < 8:
            return tags
        if data[:2] == b"II":
            en = "<"
        elif data[:2] == b"MM":
            en = ">"
        else:
            return tags
        if struct.unpack(en + "H", data[2:4])[0] != 42:
            return tags
        ifd = struct.unpack(en + "I", data[4:8])[0]
        sizes = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4,
                 10: 8, 11: 4, 12: 8}
        fmts = {1: "B", 3: "H", 4: "I", 6: "b", 8: "h", 9: "i"}
        for _ in range(4):  # IFD0 (+ a few chained), never loop forever
            if ifd + 2 > len(data):
                break
            count = struct.unpack(en + "H", data[ifd:ifd + 2])[0]
            if count > 512:
                break
            for n in range(count):
                off = ifd + 2 + n * 12
                if off + 12 > len(data):
                    break
                tag, typ, num = struct.unpack(en + "HHI", data[off:off + 8])
                if typ not in sizes or num == 0 or num > 1_000_000:
                    continue
                total = sizes[typ] * num
                raw = data[off + 8:off + 12] if total <= 4 else None
                if raw is None:
                    ptr = struct.unpack(en + "I", data[off + 8:off + 12])[0]
                    raw = data[ptr:ptr + total] if ptr + total <= len(data) \
                        else b""
                if typ in fmts and len(raw) >= sizes[typ] \
                        and tag not in tags:
                    # First IFD wins: a chained thumbnail IFD must
                    # not overwrite the main image's dimensions or
                    # orientation (it used to, so a 400x300 TIFF
                    # with a 40x30 thumbnail reported 30x40).
                    tags[tag] = struct.unpack(
                        en + fmts[typ], raw[:sizes[typ]])[0]
            nxt = ifd + 2 + count * 12
            if nxt + 4 > len(data):
                break
            ifd = struct.unpack(en + "I", data[nxt:nxt + 4])[0]
            if not ifd:
                break
    except (struct.error, IndexError, OverflowError):
        return tags
    return tags


def _orientation(tags):
    value = tags.get(274, 1)
    return value if value in range(1, 9) else 1


def _display_dims(width, height, orientation):
    if orientation in (5, 6, 7, 8):
        return height, width
    return width, height


def _dims_result(width, height, fmt, orientation=1, animated=False,
                 frames=None, duration=None, loop=None, pages=None):
    dw, dh = _display_dims(width, height, orientation)
    return {"width": dw, "height": dh, "stored_width": width,
            "stored_height": height, "format": fmt,
            "orientation": orientation, "animated": bool(animated),
            "frames": frames, "duration": duration, "loop": loop,
            "pages": pages}


def _jpeg_dimensions(fh):
    fh.seek(0)
    # Cap the scan: a multi-GB "JPEG" must not OOM the verifier; SOF and
    # EXIF live near the front in real files, ffprobe is the fallback.
    data = fh.read(16 * 1024 * 1024)
    sof_markers = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9,
                   0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
    width = height = 0
    orientation = 1
    seen_exif = False
    i = 2
    while i + 1 < len(data):
        if data[i] != 0xFF:
            break  # entropy data / garbage: no more header segments
        marker = data[i + 1]
        if marker == 0xFF:  # fill byte padding before a marker
            i += 1
            continue
        if marker == 0x00:  # stuffed FF inside entropy data
            break
        if marker in (0xD9, 0xDA):  # EOI / SOS: header is over. A fake
            break                    # SOF in scan data must not count.
        if marker == 0x01 or 0xD0 <= marker <= 0xD8:
            i += 2
            continue
        if i + 4 > len(data):
            break
        length = struct.unpack(">H", data[i + 2:i + 4])[0]
        if length < 2:
            break
        seg = data[i + 4:i + 2 + length]
        if marker == 0xE1 and seg[:6] == b"Exif\x00\x00" \
                and not seen_exif:
            # First EXIF wins, matching ffmpeg's autorotation: a
            # second APP1 used to flip the reported display dims
            # away from what the decoder actually produces.
            seen_exif = True
            orientation = _orientation(_tiff_tags(seg))
        elif marker in sof_markers and len(seg) >= 5 and not width:
            # First SOF wins (the decoder's frame size); a later
            # SOF segment is not a dimension upgrade.
            height, width = struct.unpack(">HH", seg[1:5])
        i += 2 + length
    if width and height:
        return _dims_result(width, height, "jpeg", orientation)
    return None


def _png_dimensions(fh, head):
    if len(head) < 24 or head[12:16] != b"IHDR":
        return None
    if struct.unpack(">I", head[8:12])[0] != 13:
        return None
    width, height = struct.unpack(">II", head[16:24])
    if not width or not height:
        return _dims_result(0, 0, "png")
    orientation, frames, duration, loop = 1, None, None, None
    fctl_frames = 0
    seen_exif = False
    size = os.fstat(fh.fileno()).st_size
    pos = 8
    for _ in range(200_000):  # chunk-header walk, payloads skipped
        if pos + 8 > size:
            break
        fh.seek(pos)
        header = fh.read(8)
        if len(header) < 8:
            break
        length = struct.unpack(">I", header[:4])[0]
        ctype = header[4:8]
        if length > size:  # lying chunk length: truncated/corrupt
            break
        if ctype == b"eXIf" and length <= 4 * 1024 * 1024 \
                and not seen_exif:
            seen_exif = True  # first eXIf wins, as in JPEG APP1
            orientation = _orientation(_tiff_tags(fh.read(length)))
        elif ctype == b"acTL" and length >= 8:
            frames, loop = struct.unpack(">II", fh.read(8))
        elif ctype == b"fcTL" and length >= 26:
            fctl_frames += 1
            payload = fh.read(26)
            num, den = struct.unpack(">HH", payload[20:24])
            duration = (duration or 0.0) + num / (den or 100)
        elif ctype == b"IEND":
            break
        pos += 12 + length
    # acTL can lie in both directions; the fcTL chunks that
    # actually follow are the frames a viewer plays. Trusting an
    # overstated acTL (100 declared, 2 fcTL) recorded
    # frames_total=100 in the receipt and fps-sampled a 2-frame
    # animation as if it were long.
    if frames is not None or fctl_frames:
        frames = fctl_frames or None
    return _dims_result(width, height, "png", orientation,
                        animated=(frames or 0) > 1, frames=frames,
                        duration=duration, loop=loop)


def _webp_chunks(fh):
    """Yield (fourcc, payload_offset, payload_length) for RIFF chunks."""
    size = os.fstat(fh.fileno()).st_size
    pos = 12
    for _ in range(200_000):
        if pos + 8 > size:
            return
        fh.seek(pos)
        header = fh.read(8)
        if len(header) < 8:
            return
        length = struct.unpack("<I", header[4:8])[0]
        yield header[:4], pos + 8, min(length, max(0, size - pos - 8))
        if pos + 8 + length > size + 1:
            return
        pos += 8 + length + (length & 1)


def _webp_dimensions(fh):
    width = height = 0
    orientation, frames, duration, loop = 1, 0, 0.0, None
    seen_exif = False
    for fourcc, off, length in _webp_chunks(fh):
        fh.seek(off)
        if fourcc == b"VP8X" and length >= 10 and not width:
            payload = fh.read(10)
            width = 1 + int.from_bytes(payload[4:7], "little")
            height = 1 + int.from_bytes(payload[7:10], "little")
        elif fourcc == b"VP8 " and length >= 10 and not width:
            payload = fh.read(10)
            width = struct.unpack("<H", payload[6:8])[0] & 0x3FFF
            height = struct.unpack("<H", payload[8:10])[0] & 0x3FFF
        elif fourcc == b"VP8L" and length >= 5 and not width:
            bits = int.from_bytes(fh.read(5)[1:5], "little")
            width = (bits & 0x3FFF) + 1
            height = ((bits >> 14) & 0x3FFF) + 1
        elif fourcc == b"ANIM" and length >= 6:
            fh.seek(off + 4)
            loop = struct.unpack("<H", fh.read(2))[0]
        elif fourcc == b"ANMF" and length >= 16:
            frames += 1
            fh.seek(off + 12)
            duration += int.from_bytes(fh.read(3), "little") / 1000.0
        elif fourcc == b"EXIF" and length <= 4 * 1024 * 1024 \
                and not seen_exif:
            seen_exif = True  # first EXIF wins, as in JPEG APP1
            orientation = _orientation(_tiff_tags(fh.read(length)))
    if not width or not height:
        return _dims_result(0, 0, "webp")
    return _dims_result(width, height, "webp", orientation,
                        animated=frames > 1,
                        frames=frames or None,
                        duration=duration or None, loop=loop)


def _gif_subblocks_end(fh, size):
    """Offset just past a GIF data sub-block chain, or None."""
    while True:
        pos = fh.tell()
        if pos >= size:
            return None
        head = fh.read(1)
        if len(head) < 1:
            return None
        if head[0] == 0:
            return fh.tell()
        fh.seek(head[0], 1)
        if fh.tell() > size:
            return None


def _gif_dimensions(fh, head):
    """GIF canvas + frame count/duration/loop from the block walk.

    ffprobe reports frames/duration but not the NETSCAPE loop
    count, and a header-only verdict (no ffprobe) knew neither.
    The walk seeks over image data, never reads it."""
    width, height = struct.unpack("<HH", head[6:10])
    size = os.fstat(fh.fileno()).st_size
    packed = head[10]
    pos = 13
    if packed & 0x80:
        pos += 3 * (2 ** ((packed & 0x07) + 1))
    frames, duration, loop, delay = 0, 0.0, None, 0
    fh.seek(pos)
    for _ in range(1_000_000):
        marker = fh.read(1)
        if len(marker) < 1:
            break
        if marker == b";":  # trailer
            break
        if marker == b"!":  # extension
            label = fh.read(1)
            if label == b"\xf9":  # graphic control: delay
                block = fh.read(1)
                data = fh.read(block[0]) if block else b""
                if len(data) >= 3:
                    delay = struct.unpack("<H", data[1:3])[0]
                fh.read(1)  # terminator
            elif label == b"\xff":  # application extension
                block = fh.read(1)
                app = fh.read(block[0]) if block else b""
                start = fh.tell()
                end = _gif_subblocks_end(fh, size)
                if end is None:
                    break
                if app.startswith(b"NETSCAPE2.0"):
                    fh.seek(start)
                    sub = fh.read(min(4, end - start))
                    if len(sub) == 4 and sub[0] == 3 and sub[1] == 1:
                        loop = struct.unpack("<H", sub[2:4])[0]
                    fh.seek(end)
            else:
                if _gif_subblocks_end(fh, size) is None:
                    break
        elif marker == b",":  # image descriptor
            desc = fh.read(9)
            if len(desc) < 9:
                break
            frames += 1
            duration += delay / 100.0
            delay = 0
            if desc[8] & 0x80:
                fh.seek(3 * (2 ** ((desc[8] & 0x07) + 1)), 1)
            fh.read(1)  # LZW minimum code size
            if _gif_subblocks_end(fh, size) is None:
                break
        else:
            break  # corrupt block stream: dims only
    return _dims_result(width, height, "gif",
                        animated=frames > 1,
                        frames=frames or None,
                        duration=duration or None, loop=loop)


def _ico_dimensions(head, fmt, size=None):
    """Largest ICO/CUR entry: an icon file is a size ladder, and
    the first (smallest) entry is not the image a viewer picks
    at display size. Entry 0 means 256.

    Returns None when the directory is not a plausible ICO/CUR:
    an uncompressed truecolour TGA starts 00 00 02 00 (id length,
    no colour map, image type 2, colour-map start 0), which is
    byte-identical to a CUR header with count 0 -- every
    PIL-written .tga was judged a 0x0 cursor and failed. A real
    icon has at least one entry, reserved bytes zero, and entry
    payloads inside the file after the directory."""
    if len(head) < 6:
        return _dims_result(0, 0, fmt)
    count = struct.unpack("<H", head[4:6])[0]
    if not count or 6 + 16 * count > len(head):
        return None
    if size is not None and 6 + 16 * count > size:
        return None
    best = (0, 0)
    for n in range(count):
        off = 6 + n * 16
        entry = head[off:off + 16]
        if entry[3] != 0:  # reserved byte
            return None
        bytes_in_res, offset = struct.unpack("<II", entry[8:16])
        if not bytes_in_res or offset < 6 + 16 * count:
            return None
        if size is not None and offset + bytes_in_res > size:
            return None
        width = entry[0] or 256
        height = entry[1] or 256
        if width * height > best[0] * best[1]:
            best = (width, height)
    return _dims_result(best[0], best[1], fmt)


_SVG_UNITS = {"": 1.0, "px": 1.0, "pt": 96 / 72, "pc": 16.0,
              "mm": 96 / 25.4, "cm": 96 / 2.54, "in": 96.0,
              "em": 16.0, "rem": 16.0}


def _svg_length(value):
    if not value:
        return None
    match = re.fullmatch(r"\s*([0-9]*\.?[0-9]+(?:[eE][+-]?[0-9]+)?)"
                         r"\s*([a-z%]*)\s*", value)
    if not match or match.group(2) == "%":
        return None  # percentage of what? viewBox decides, below
    factor = _SVG_UNITS.get(match.group(2))
    if factor is None:
        return None
    return float(match.group(1)) * factor


def _strip_svg_comments(text):
    """Remove <!-- ... --> comments in linear time.

    The regex form (<!--.*?-->) is quadratic on a head full of
    unclosed "<!--" openers: 64KB of them took ~19s in the header
    parser, a hang an untrusted SVG could inflict on every check.
    An unclosed comment swallows the rest, as in XML."""
    out, pos = [], 0
    while True:
        start = text.find("<!--", pos)
        if start == -1:
            out.append(text[pos:])
            return "".join(out)
        out.append(text[pos:start])
        end = text.find("-->", start + 4)
        if end == -1:
            return "".join(out)
        pos = end + 3


def _svg_dimensions(head_text):
    # Regex over the root tag only: no XML parser, so no entity
    # expansion / XXE surface from a hostile SVG.
    text = _strip_svg_comments(head_text)
    match = re.search(r"<svg\b([^>]*)>", text, flags=re.I)
    if not match:
        return None
    attrs = {m.group(1).lower(): m.group(2) or m.group(3)
             for m in re.finditer(
                 r"([\w:-]+)\s*=\s*(?:\"([^\"]*)\"|'([^']*)')",
                 match.group(1))}
    width = _svg_length(attrs.get("width"))
    height = _svg_length(attrs.get("height"))
    view = None
    if attrs.get("viewbox"):
        parts = re.split(r"[\s,]+", attrs["viewbox"].strip())
        if len(parts) == 4:
            try:
                vw, vh = float(parts[2]), float(parts[3])
                if vw > 0 and vh > 0:
                    view = (vw, vh)
            except ValueError:
                view = None
    if width and not height and view:
        height = width * view[1] / view[0]
    if height and not width and view:
        width = height * view[0] / view[1]
    if not width and not height and view:
        width, height = view
    if not width or not height:
        return _dims_result(0, 0, "svg")
    animated = bool(re.search(r"<(animate|set)\b", text, flags=re.I))
    return _dims_result(max(1, round(width)), max(1, round(height)),
                        "svg", animated=animated)


_AVIF_BRANDS = {b"avif", b"avis", b"MA1A", b"MA1B"}
_HEIF_BRANDS = {b"heic", b"heix", b"heim", b"heis", b"hevc",
                b"hevx", b"hevm", b"hevs"}
# Generic HEIF-family brands: an AVIF or a HEIF can carry them as
# the major brand (mif1-major AVIF is common), so they name the
# family, not the codec -- compatible brands / the codec decide.
_HEIF_FAMILY_BRANDS = {b"mif1", b"mif2", b"msf1", b"miaf"}
_SEQUENCE_BRANDS = {b"avis", b"msf1", b"hevs", b"hevm"}


def _isobmff_boxes(fh, size):
    """[(type, offset, length)] leading top-level boxes.

    Stops at the first unparseable box (trailing junk after the
    logical end is the trailing-data check's verdict, not a
    reason to lose the format/meta detection entirely)."""
    boxes, pos = [], 0
    while pos + 8 <= size and len(boxes) < 100_000:
        fh.seek(pos)
        header = fh.read(8)
        if len(header) < 8:
            break
        length = struct.unpack(">I", header[:4])[0]
        header_len = 8
        if length == 1:
            raw = fh.read(8)
            if len(raw) < 8:
                break
            length = struct.unpack(">Q", raw)[0]
            header_len = 16
        elif length == 0:
            length = size - pos
        if length < header_len or pos + length > size:
            break
        boxes.append((header[4:8], pos, length))
        pos += length
    return boxes


def _isobmff_image_format(fh, head):
    """(format, animated) for an AVIF/HEIF ftyp, or None.

    Major brand alone is not the format: mif1/mif2/msf1-major
    files are AVIF when avif/MA1A is a compatible brand (and the
    codec refinement downstream settles generic-only files), and
    heim/heis/hevm/hevs/MA1A majors were unrecognized entirely.
    A meta box is required: an MP4 with its ftyp major brand
    patched to avif/heic has no meta box and passed as an
    animated image on its video stream."""
    if len(head) < 16 or head[4:8] != b"ftyp":
        return None
    ftyp_len = struct.unpack(">I", head[:4])[0]
    if ftyp_len < 16 or ftyp_len > 4096:
        return None
    fh.seek(0)
    ftyp = fh.read(ftyp_len)
    if len(ftyp) < ftyp_len:
        return None
    brands = [ftyp[8:12]] + [ftyp[i:i + 4]
                              for i in range(16, ftyp_len - 3, 4)]
    avif = bool(_AVIF_BRANDS.intersection(brands))
    heif = bool(_HEIF_BRANDS.intersection(brands))
    if not (avif or heif
            or _HEIF_FAMILY_BRANDS.intersection(brands)):
        return None
    size = os.fstat(fh.fileno()).st_size
    boxes = _isobmff_boxes(fh, size)
    if not boxes or b"meta" not in [box[0] for box in boxes]:
        return None
    animated = bool(_SEQUENCE_BRANDS.intersection(brands))
    if avif and not heif:
        return "avif", animated
    if heif and not avif:
        return "heif", animated
    # Generic-only or both families claimed: best guess from the
    # major brand; decode/probe codec (av1 vs hevc) refines it.
    return ("avif" if brands[0] in _AVIF_BRANDS else "heif",
            animated)


_TIFF_TYPE_SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2,
                    9: 4, 10: 8, 11: 4, 12: 8, 13: 4, 16: 8, 17: 8,
                    18: 8}
_TIFF_TYPE_FMTS = {1: "B", 3: "H", 4: "I", 6: "b", 8: "h", 9: "i",
                   13: "I", 16: "Q", 17: "q"}


def _tiff_info(path):
    """{pages, end, width, height, orientation} or None.

    ffmpeg's tiff_pipe decodes the first IFD only: page 2 of a
    multi-page TIFF was invisible to every check (a blank page 1
    with content on page 2 failed not-blank, content page 1 with
    a different page 2 diffed identical to a single-page file,
    and a script appended after the last strip passed as no
    trailing data). Walk the IFD chain (classic + BigTIFF):
    pages are main-chain IFDs with dimensions whose
    NewSubfileType is not reduced-resolution (bit 0, thumbnails)
    or a transparency mask (bit 2); end is the furthest extent
    any tag value, IFD, sub-IFD, strip/tile, or JPEG thumbnail
    references, so bytes past it are trailing data. None when
    the structure does not parse (decode verdict stands)."""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as fh:
            head = fh.read(16)
            if len(head) < 8 or head[:2] not in (b"II", b"MM"):
                return None
            en = "<" if head[:2] == b"II" else ">"
            magic = struct.unpack(en + "H", head[2:4])[0]
            if magic == 42:
                big = False
                first = struct.unpack(en + "I", head[4:8])[0]
                end = 8
            elif magic == 43:  # BigTIFF: 8-byte offsets
                if len(head) < 16:
                    return None
                big = True
                first = struct.unpack(en + "Q", head[8:16])[0]
                end = 16
            else:
                return None
            off_fmt, off_size = ("Q", 8) if big else ("I", 4)
            count_size = 8 if big else 2
            entry_size = 20 if big else 12
            inline_max = 8 if big else 4
            pages = 0
            width = height = 0
            orientation = 1
            seen_main = True
            queue = [(first, True)]
            queue_head = 0
            visited = set()
            while queue_head < len(queue):
                ifd, is_main = queue[queue_head]
                queue_head += 1
                if not ifd or ifd in visited:
                    continue
                if len(visited) > 100_000:
                    return None
                visited.add(ifd)
                if ifd + count_size > size:
                    return None
                fh.seek(ifd)
                raw = fh.read(count_size)
                count = int.from_bytes(
                    raw, "little" if en == "<" else "big")
                if count > 4096:
                    return None
                ifd_end = ifd + count_size + count * entry_size \
                    + off_size
                if ifd_end > size:
                    return None
                end = max(end, ifd_end)
                tags = {}
                for n in range(count):
                    fh.seek(ifd + count_size + n * entry_size)
                    entry = fh.read(entry_size)
                    tag, typ = struct.unpack(en + "HH", entry[:4])
                    num = struct.unpack(
                        en + off_fmt, entry[4:4 + off_size])[0]
                    if typ not in _TIFF_TYPE_SIZES \
                            or num > 10_000_000:
                        continue
                    total = _TIFF_TYPE_SIZES[typ] * num
                    value_field = entry[4 + off_size:
                                        4 + off_size + inline_max]
                    if total <= inline_max:
                        raw_value = value_field[:total]
                    else:
                        ptr = struct.unpack(
                            en + off_fmt, value_field[:off_size])[0]
                        if ptr + total > size:
                            return None
                        end = max(end, ptr + total)
                        if tag in (254, 256, 257, 273, 274, 279,
                                   324, 325, 330, 34665, 34853,
                                   40965, 513, 514) \
                                and total <= 8 * 1024 * 1024:
                            fh.seek(ptr)
                            raw_value = fh.read(total)
                        else:
                            raw_value = b""
                    if typ in _TIFF_TYPE_FMTS and raw_value \
                            and tag not in tags:
                        step = _TIFF_TYPE_SIZES[typ]
                        tags[tag] = [
                            struct.unpack(
                                en + _TIFF_TYPE_FMTS[typ],
                                raw_value[i:i + step])[0]
                            for i in range(0, len(raw_value) - step + 1,
                                           step)]
                if is_main and seen_main:
                    # First main IFD is the judged image (a chained
                    # thumbnail must not overwrite it).
                    if 256 in tags and 257 in tags:
                        width, height = tags[256][0], tags[257][0]
                        orientation = _orientation(
                            {274: tags.get(274, [1])[0]})
                    seen_main = False
                if is_main and 256 in tags and 257 in tags:
                    subfile = tags.get(254, [0])[0]
                    if not subfile & 0x05:  # not reduced/mask
                        pages += 1
                for offsets_tag, counts_tag in ((273, 279),
                                                (324, 325)):
                    offsets = tags.get(offsets_tag) or []
                    counts = tags.get(counts_tag) or []
                    if offsets and len(offsets) != len(counts):
                        return None  # cannot bound the data
                    for off, cnt in zip(offsets, counts):
                        if off + cnt > size:
                            return None
                        end = max(end, off + cnt)
                if 513 in tags and 514 in tags:
                    thumb_end = tags[513][0] + tags[514][0]
                    if thumb_end > size:
                        return None
                    end = max(end, thumb_end)
                for pointer_tag in (330, 34665, 34853, 40965):
                    for sub in tags.get(pointer_tag) or []:
                        queue.append((sub, False))
                fh.seek(ifd + count_size + count * entry_size)
                nxt = struct.unpack(
                    en + off_fmt, fh.read(off_size))[0]
                if nxt:
                    queue.append((nxt, is_main))
            if not width or not height:
                return None
            return {"pages": pages or 1, "end": end, "width": width,
                    "height": height, "orientation": orientation}
    except (OSError, struct.error, OverflowError):
        return None



def _bmp_pixel_aspect(path):
    """[num, den] pixel aspect from BMP ppm fields, or None."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(54)
        if len(head) < 46 or head[:2] != b"BM":
            return None
        if struct.unpack("<I", head[14:18])[0] < 40:
            return None
        x_ppm, y_ppm = struct.unpack("<ii", head[38:46])
        if x_ppm <= 0 or y_ppm <= 0:
            return None
        # Pixel width/height = (1/x_ppm) / (1/y_ppm).
        gcd = math.gcd(y_ppm, x_ppm)
        return [y_ppm // gcd, x_ppm // gcd]
    except (OSError, struct.error):
        return None


def _display_aspect(width, height, sar, swapped=False):
    """Displayed width/height ratio incl. pixel aspect, or None.

    width/height are stored dims; a 90-degree orientation swaps
    the axes and inverts the pixel aspect with them, so the
    displayed ratio is the reciprocal of the stored one."""
    if not width or not height:
        return None
    ratio = width / height
    if sar and sar[0] > 0 and sar[1] > 0:
        ratio *= sar[0] / sar[1]
    return 1.0 / ratio if swapped else ratio


# Structure verdicts per file identity + format (the PNG arm
# inflates the IDAT stream; do not pay it per check).
_STRUCTURE_CACHE: dict = {}


def image_structure_error(path, fmt=None):
    """Failure text for container structure viewers judge but the
    decoder does not, or None.

    ffmpeg is lenient where viewers are not: it decodes an APNG
    whose acTL declares 1 frame but whose fcTL chunks carry a
    content frame 2 (a viewer plays the declared 1 blank frame),
    an APNG with acTL after IDAT or gapped sequence numbers
    (viewers show the static default or nothing), a WebP whose
    VP8X animation/ICC/EXIF flags disagree with its chunks
    (libwebp rejects/ignores what ffmpeg happily decodes), a PNG
    whose IDAT zlib stream ends early (partial rows, exit 0, no
    error log), JPEG/GIF/PNG files missing their EOI / trailer /
    IEND terminator, and a sequential JPEG whose scan ends
    before its MCU count completes behind an appended EOI
    (concealed silently by some ffmpeg builds). Judged pixels
    must be the whole, viewer-visible image. Cached per file
    identity."""
    if fmt is None:
        header = image_dimensions(path)
        fmt = header["format"] if header else None
    if fmt not in ("png", "webp", "jpeg", "gif"):
        return None
    key = _file_cache_key(path)
    cache_key = (key, fmt) if key is not None else None
    if cache_key is not None:
        with _CACHE_LOCK:
            if cache_key in _STRUCTURE_CACHE:
                return _STRUCTURE_CACHE[cache_key]
    try:
        if fmt == "png":
            result = _png_structure_error(path)
        elif fmt == "webp":
            result = _webp_structure_error(path)
        elif fmt == "jpeg":
            with open(path, "rb") as fh:
                size = os.fstat(fh.fileno()).st_size
                # Whitespace/NUL prefix padding is tolerated
                # (leading-data gate parity): the SOI may sit
                # after it. A non-padding prefix is that gate's
                # failure, not a missing EOI.
                head = fh.read(min(size, 1 << 20))
                at = head.find(b"\xff\xd8")
                if at < 0 or head[:at].strip(b" \t\r\n\x00"):
                    result = None
                else:
                    result = None if _jpeg_end(
                        fh, size, at) is not None else (
                        "jpeg has no EOI marker (truncated); "
                        "the decoder conceals the missing scan "
                        "data — re-export the image")
                    if result is None:
                        result = _jpeg_icc_error(fh, size, at)
                    if result is None:
                        result = _jpeg_scan_error(fh, size, at)
        else:
            result = _gif_structure_error(path)
    except OSError:
        result = None
    if cache_key is not None:
        with _CACHE_LOCK:
            if len(_STRUCTURE_CACHE) > 128:
                _STRUCTURE_CACHE.clear()
            _STRUCTURE_CACHE[cache_key] = result
    return result


def _png_raw_size(width, height, bit_depth, color_type, interlace):
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(color_type)
    if channels is None or width <= 0 or height <= 0:
        return None
    bits = channels * bit_depth

    def rows(w, h):
        return h * (1 + (w * bits + 7) // 8) if w > 0 and h > 0 else 0

    if not interlace:
        return rows(width, height)
    total = 0  # Adam7 passes: (x0, y0, dx, dy)
    for x0, y0, dx, dy in ((0, 0, 8, 8), (4, 0, 8, 8),
                           (0, 4, 4, 8), (2, 0, 4, 4),
                           (0, 2, 2, 4), (1, 0, 2, 2),
                           (0, 1, 1, 2)):
        pw = max(0, (width - x0 + dx - 1) // dx)
        ph = max(0, (height - y0 + dy - 1) // dy)
        total += rows(pw, ph)
    return total


class _ZlibStreamCheck:
    """Bounded inflate accounting: output counted, never stored,
    and refused past the expected raw size (a decompression bomb
    is stopped at the size the header itself claims)."""

    def __init__(self, expected):
        self.expected = expected
        self.total = 0
        self.obj = zlib.decompressobj()
        self.error = None

    def feed(self, data):
        if self.error or not data:
            return
        try:
            while data:
                room = self.expected + 1 - self.total
                if room <= 0:
                    self.error = "inflates past its claimed size"
                    return
                out = self.obj.decompress(data, room)
                self.total += len(out)
                data = self.obj.unconsumed_tail
                if not out and not data:
                    break
        except zlib.error:
            self.error = "zlib stream is corrupt"

    def finish(self, label):
        if self.error:
            return f"{label} {self.error}"
        if not self.obj.eof:
            return (f"{label} zlib stream ends early "
                    f"({self.total} of {self.expected} raw bytes); "
                    f"the decoder conceals the missing rows")
        if self.total != self.expected:
            return (f"{label} inflates to {self.total} raw bytes, "
                    f"not the {self.expected} its dimensions "
                    f"claim")
        if self.obj.unused_data:
            return f"{label} carries data past its zlib stream end"
        return None


def _icc_profile_error(total, head):
    """Failure text when assembled ICC bytes are not a profile.

    A bogus iCCP/ICC_PROFILE payload (random text claiming a
    colour space) passed every gate: ffmpeg ignores it, the
    colour signature hashed it, and a colour-managed viewer
    discards it as invalid -- the claimed rendering was fiction.
    A real profile is at least a 128-byte header whose size
    field is the profile length and whose signature at offset
    36 is 'acsp'."""
    if total < 128 or len(head) < 40:
        return "icc profile is shorter than its 128-byte header"
    declared = struct.unpack(">I", head[:4])[0]
    if declared < 128 or declared > total + 3:
        return (f"icc profile size field claims {declared} "
                f"bytes, not the {total} present")
    if head[36:40] != b"acsp":
        return "icc profile has no 'acsp' signature"
    return None


def _jpeg_icc_error(fh, size, start):
    """Validate JPEG APP2 ICC_PROFILE segments, or None.

    The profile may be split across numbered segments; a
    missing/duplicated part or a payload that is not an ICC
    profile at all claimed a colour space no colour-managed
    viewer applies, while the signature hashed it as one."""
    parts = {}
    total_parts = None
    fh.seek(start + 2)
    for _ in range(100_000):
        pos = fh.tell()
        marker = fh.read(2)
        if len(marker) < 2 or marker[0] != 0xFF:
            break
        code = marker[1]
        if code in (0xDA, 0xD9):  # SOS / EOI: header over
            break
        if code == 0x01 or 0xD0 <= code <= 0xD8:
            continue
        raw = fh.read(2)
        if len(raw) < 2:
            break
        length = struct.unpack(">H", raw)[0] - 2
        if length < 0 or pos + 4 + length > size:
            break
        if code == 0xE2 and length >= 14:
            data = fh.read(length)
            if data.startswith(b"ICC_PROFILE\x00"):
                seq, total = data[12], data[13]
                if not seq or not total or seq > total:
                    return ("jpeg ICC_PROFILE segment numbering "
                            f"{seq}/{total} is invalid")
                if total_parts is None:
                    total_parts = total
                elif total != total_parts:
                    return ("jpeg ICC_PROFILE segments disagree "
                            "on the part count")
                if seq in parts:
                    return ("jpeg ICC_PROFILE segment "
                            f"{seq} is duplicated")
                parts[seq] = data[14:]
                continue
        else:
            fh.seek(length, 1)
    if not parts:
        return None
    if sorted(parts) != list(range(1, total_parts + 1)):
        return ("jpeg ICC_PROFILE profile is missing segment(s) "
                f"{sorted(set(range(1, total_parts + 1)) - set(parts))}")
    profile = b"".join(parts[n] for n in sorted(parts))
    err = _icc_profile_error(len(profile), profile[:128])
    return f"jpeg {err}" if err else None


# Bounds for the structural JPEG scan walk below: Huffman-decoding
# every block in Python costs ~2.5s per entropy-dense megabyte
# (pure-noise 1080p), far less on real screenshots/photos. Past
# the caps the decoder's error log is the verdict again (the
# pre-existing behaviour), so a huge photo is never slowed down
# to prove a negative.
_JPEG_SCAN_MAX_BYTES = 4 * 1024 * 1024
_JPEG_SCAN_MAX_BLOCKS = 4_000_000


class _JpegScanTruncated(Exception):
    """Entropy data ends (marker/EOF/invalid code) before the
    scan's MCU count is complete."""


def _jpeg_huffman_table(counts, symbols):
    """(dict, lut) for a DHT table, or None when the table is
    not a valid canonical Huffman code. dict maps (code length,
    code) to symbol; lut is a 9-bit peek table of (symbol, code
    length) for the short codes that dominate real scans --
    Huffman-decoding a noisy megapixel JPEG symbol by symbol
    is the one place this check can cost real time."""
    if len(counts) != 16 or sum(counts) != len(symbols) \
            or len(symbols) > 256:
        return None
    table = {}
    lut = [None] * 512
    code = 0
    index = 0
    for length in range(1, 17):
        for _ in range(counts[length - 1]):
            if code >= (1 << length):
                return None  # oversubscribed: not a prefix code
            symbol = symbols[index]
            table[(length, code)] = symbol
            if length <= 9:
                base = code << (9 - length)
                for at in range(base, base + (1 << (9 - length))):
                    lut[at] = (symbol, length)
            index += 1
            code += 1
        code <<= 1
    return table, lut


class _JpegBitReader:
    """Entropy-coded bit reader over one scan's bytes.

    FF00 unstuffs to FF; any other FFxx is a marker and ends the
    entropy data -- fills past it pad with 1-bits (the JPEG pad
    value) without consuming the marker, and consuming more bits
    than the entropy data really held is truncation. That is
    what makes a half file with an appended EOI detectable:
    the EOI is a marker, so the scan runs out of real bits
    long before its MCU count completes, however silently the
    local ffmpeg conceals the missing rows."""

    def __init__(self, data, pos):
        self.data = data
        self.pos = pos      # raw offset of the next unread byte
        self.buffer = 0     # buffered bits, right-aligned
        self.bits = 0       # bits in buffer (real + padding)
        self.real = 0       # of those, bits from entropy data

    def _fill(self, need):
        data = self.data
        while self.bits < need:
            pos = self.pos
            if pos < len(data) and data[pos] != 0xFF:
                self.buffer = (self.buffer << 8) | data[pos]
                self.pos = pos + 1
                self.real += 8
            elif pos + 1 < len(data) and data[pos + 1] == 0x00:
                self.buffer = (self.buffer << 8) | 0xFF
                self.pos = pos + 2
                self.real += 8
            elif pos + 1 < len(data) and data[pos + 1] == 0xFF:
                self.pos = pos + 1  # fill byte before a marker
                continue
            else:  # marker or EOF: pad, never consume
                self.buffer = (self.buffer << 8) | 0xFF
                self.bits += 8
                continue
            self.bits += 8

    def _consume(self, count):
        if count > self.real:
            raise _JpegScanTruncated
        self.bits -= count
        self.real -= count
        self.buffer &= (1 << self.bits) - 1 if self.bits else 0

    def decode(self, table):
        if self.bits < 16:
            self._fill(16)
        entry = table[1][self.buffer >> (self.bits - 9)]
        if entry is not None:
            self._consume(entry[1])
            return entry[0]
        peek = self.buffer >> (self.bits - 16)
        for length in range(10, 17):
            symbol = table[0].get((length, peek >> (16 - length)))
            if symbol is not None:
                self._consume(length)
                return symbol
        raise _JpegScanTruncated  # no such Huffman code

    def skip(self, count):
        if count:
            if self.bits < count:
                self._fill(count)
            self._consume(count)

    def restart(self):
        """Consume the RSTn marker a restart interval ends with."""
        # Buffered real bits are the last byte's padding (<8);
        # anything else means the scan is not where it claims.
        if self.real >= 8:
            raise _JpegScanTruncated
        self.buffer = self.bits = self.real = 0
        data = self.data
        while self.pos + 1 < len(data) \
                and data[self.pos] == 0xFF \
                and data[self.pos + 1] == 0xFF:
            self.pos += 1
        if self.pos + 1 >= len(data) \
                or data[self.pos] != 0xFF \
                or not 0xD0 <= data[self.pos + 1] <= 0xD7:
            raise _JpegScanTruncated
        self.pos += 2


def _jpeg_scan_error(fh, size, start):
    """Failure text when a sequential JPEG scan is truncated, or
    None when it is complete -- or not ours to judge.

    A JPEG cut in half with an EOI appended passed on CI: the
    EOI satisfied the terminator check and that ffmpeg build
    concealed the missing scan rows without an error-log line
    the decode gate recognises (locally it logs "overread").
    Verdict by ffmpeg build is not a verdict, so baseline /
    extended-sequential Huffman scans are Huffman-decoded here
    far enough to count MCUs: the scan must actually contain
    every MCU its SOF dimensions and sampling factors claim,
    restart markers included. Progressive, arithmetic, lossless
    and hierarchical files, 12-bit precision, and files past
    the size/block caps return None -- the decoder's verdict
    stands there, exactly as before this check existed."""
    if size - start > _JPEG_SCAN_MAX_BYTES:
        return None
    fh.seek(start)
    data = fh.read(size - start)
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        return None
    sof = None          # (width, height, {id: (h, v)})
    tables = {}         # (class, id) -> Huffman table
    restart_interval = 0
    blocks_left = _JPEG_SCAN_MAX_BLOCKS
    pos = 2
    try:
        while pos + 2 <= len(data):
            if data[pos] != 0xFF:
                return None
            code = data[pos + 1]
            if code == 0xFF:  # fill byte
                pos += 1
                continue
            if code == 0xD9:  # EOI
                return None
            if code == 0x01 or 0xD0 <= code <= 0xD8:
                pos += 2
                continue
            if pos + 4 > len(data):
                return None
            length = struct.unpack(">H", data[pos + 2:pos + 4])[0]
            if length < 2 or pos + 2 + length > len(data):
                return None
            seg = data[pos + 4:pos + 2 + length]
            pos += 2 + length
            if code in (0xC0, 0xC1):  # baseline / ext. sequential
                if sof is not None or len(seg) < 6:
                    return None
                precision = seg[0]
                height, width = struct.unpack(">HH", seg[1:5])
                count = seg[5]
                if precision != 8 or not width or not height \
                        or not 1 <= count <= 4 \
                        or len(seg) < 6 + 3 * count:
                    return None
                comps = {}
                for i in range(count):
                    cid, hv = seg[6 + 3 * i], seg[7 + 3 * i]
                    if cid in comps or not 1 <= hv >> 4 <= 4 \
                            or not 1 <= hv & 15 <= 4:
                        return None
                    comps[cid] = (hv >> 4, hv & 15)
                sof = (width, height, comps)
            elif code in (0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9,
                          0xCA, 0xCB, 0xCC, 0xCD, 0xCE, 0xCF,
                          0xDE, 0xDF):
                # Progressive / lossless / arithmetic /
                # hierarchical: not judged here.
                return None
            elif code == 0xC4:  # DHT
                at = 0
                while at < len(seg):
                    if at + 17 > len(seg):
                        return None
                    counts = seg[at + 1:at + 17]
                    total = sum(counts)
                    if at + 17 + total > len(seg):
                        return None
                    table = _jpeg_huffman_table(
                        counts, seg[at + 17:at + 17 + total])
                    if table is None:
                        return None
                    tables[(seg[at] >> 4, seg[at] & 15)] = table
                    at += 17 + total
            elif code == 0xDD:  # DRI
                if len(seg) < 2:
                    return None
                restart_interval = struct.unpack(">H", seg[:2])[0]
            elif code == 0xDA:  # SOS: judge this scan's MCUs
                if sof is None or not seg:
                    return None
                width, height, comps = sof
                scan_count = seg[0]
                if not 1 <= scan_count <= 4 \
                        or len(seg) < 4 + 2 * scan_count \
                        or seg[1 + 2 * scan_count:
                               4 + 2 * scan_count] != b"\x00\x3f\x00":
                    return None  # not a sequential full scan
                scan = []
                for i in range(scan_count):
                    cid, tt = seg[1 + 2 * i], seg[2 + 2 * i]
                    dc = tables.get((0, tt >> 4))
                    ac = tables.get((1, tt & 15))
                    if cid not in comps or dc is None or ac is None \
                            or cid in (c for c, _, _ in scan):
                        return None
                    scan.append((cid, dc, ac))
                h_max = max(h for h, _ in comps.values())
                v_max = max(v for _, v in comps.values())
                if scan_count == 1:
                    h, v = comps[scan[0][0]]
                    comp_w = (width * h + h_max - 1) // h_max
                    comp_h = (height * v + v_max - 1) // v_max
                    mcus = ((comp_w + 7) // 8) * ((comp_h + 7) // 8)
                    per_mcu = [1]
                else:
                    if sum(h * v for h, v in comps.values()) > 10:
                        return None
                    mcus = (((width + 8 * h_max - 1) // (8 * h_max))
                            * ((height + 8 * v_max - 1)
                               // (8 * v_max)))
                    per_mcu = [comps[cid][0] * comps[cid][1]
                               for cid, _, _ in scan]
                blocks_left -= mcus * sum(per_mcu)
                if blocks_left < 0:
                    return None  # past the cap: decoder judges
                reader = _JpegBitReader(data, pos)
                for mcu in range(mcus):
                    if restart_interval and mcu \
                            and mcu % restart_interval == 0:
                        reader.restart()
                    for (_, dc, ac), blocks in zip(scan, per_mcu):
                        for _ in range(blocks):
                            reader.skip(reader.decode(dc))
                            k = 1
                            while k < 64:
                                run_size = reader.decode(ac)
                                run, size_bits = (run_size >> 4,
                                                  run_size & 15)
                                if size_bits == 0:
                                    if run < 15:
                                        break  # EOB
                                    k += 16  # ZRL
                                else:
                                    k += run + 1
                                    reader.skip(size_bits)
                            if k > 64:
                                raise _JpegScanTruncated
                pos = reader.pos
    except _JpegScanTruncated:
        return ("jpeg scan data ends before the image is "
                "complete (truncated; an appended EOI does not "
                "restore the missing rows) — re-export the image")
    return None


def _png_iccp_error(fh, payload_at, length):
    """Validate a PNG iCCP chunk: name, compression, profile."""
    fh.seek(payload_at)
    data = fh.read(min(length, 1 << 20))
    nul = data.find(b"\x00")
    if nul < 0 or nul + 1 >= len(data):
        return "png iCCP chunk has no profile name/compression byte"
    if data[nul + 1] != 0:
        return "png iCCP compression method is not 0 (deflate)"
    # Inflate bounded: count output, keep only the header, and
    # refuse past a generous profile cap instead of allocating
    # whatever the chunk claims (a decompression bomb in a
    # colour chunk is still a bomb).
    obj = zlib.decompressobj()
    total = 0
    head = b""
    try:
        fh.seek(payload_at + nul + 2)
        remaining = length - nul - 2
        while remaining > 0:
            chunk = fh.read(min(1 << 20, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            while chunk:
                out = obj.decompress(chunk, 1 << 20)
                if len(head) < 128:
                    head += out[:128 - len(head)]
                total += len(out)
                if total > 64 * 1024 * 1024:
                    return "png iCCP profile inflates past 64MiB"
                chunk = obj.unconsumed_tail
                if not out and not chunk:
                    break
    except zlib.error:
        return "png iCCP profile zlib stream is corrupt"
    if not obj.eof:
        return "png iCCP profile zlib stream ends early"
    err = _icc_profile_error(total, head)
    return f"png iCCP {err}" if err else None


_PNG_SINGLETONS = {b"PLTE", b"gAMA", b"cHRM", b"sRGB", b"iCCP",
                   b"cICP", b"sBIT", b"bKGD", b"hIST", b"tRNS",
                   b"pHYs", b"tIME", b"eXIf"}
# Colour/significant-bits chunks must precede PLTE and IDAT;
# palette-relative chunks must follow PLTE and precede IDAT.
# libpng-based viewers reject or ignore misplaced/duplicated
# forms while ffmpeg decodes the pixels either way, so the
# judged rendering (gamma, palette, transparency, background)
# was not the viewer's.
_PNG_BEFORE_PLTE = {b"cICP", b"gAMA", b"cHRM", b"sRGB", b"iCCP",
                    b"sBIT"}
_PNG_AFTER_PLTE = {b"bKGD", b"hIST", b"tRNS"}


def _png_chunk_error(tag, length, ihdr, seen_idat, seen_singletons,
                     plte_entries, seen_pre_plte, read_payload,
                     fh, payload_at):
    """Structure failure for one non-IHDR PNG chunk, or None."""
    name = tag.decode("latin-1")
    if not all(65 <= c <= 90 or 97 <= c <= 122 for c in tag):
        return f"png chunk type {name!r} is not four letters"
    if 65 <= tag[0] <= 90 and tag not in (
            b"IHDR", b"PLTE", b"IDAT", b"IEND"):
        # Unknown critical chunk: the spec requires viewers to
        # reject the image; ffmpeg skips it and judges pixels
        # no conforming viewer shows.
        return (f"png carries unknown critical chunk {name}; "
                "viewers must reject it, so the judged pixels "
                "are not viewer-visible evidence")
    if tag in _PNG_SINGLETONS:
        if tag in seen_singletons:
            return (f"png has duplicate {name} chunks; which "
                    "one a viewer honours is undefined")
        seen_singletons.add(tag)
    if tag in _PNG_BEFORE_PLTE and (plte_entries is not None
                                    or seen_idat):
        return (f"png {name} chunk appears after "
                f"{'IDAT' if seen_idat else 'PLTE'}; viewers "
                "ignore/reject it, so its colour claim is "
                "not the rendering judged")
    if tag in _PNG_AFTER_PLTE or tag in (b"PLTE", b"pHYs"):
        if seen_idat:
            return (f"png {name} chunk appears after IDAT; "
                    "viewers ignore/reject it")
        if tag in _PNG_AFTER_PLTE and plte_entries is None:
            seen_pre_plte.add(tag)
        if tag == b"PLTE" and seen_pre_plte:
            return ("png PLTE appears after "
                    + "/".join(sorted(
                        t.decode() for t in seen_pre_plte))
                    + ", which must follow the palette")
    ctype, depth = ihdr[3], ihdr[2]
    if tag == b"PLTE":
        if ctype in (0, 4):
            return ("png PLTE chunk in a greyscale image; "
                    "viewers reject it")
        if length % 3 or not 3 <= length <= 768:
            return (f"png PLTE length {length} is not 1-256 "
                    "RGB entries")
        if ctype == 3 and length // 3 > 2 ** depth:
            return ("png PLTE has more entries than the bit "
                    "depth can index")
    elif tag == b"gAMA":
        if length != 4 or not struct.unpack(
                ">I", read_payload(4))[0]:
            return "png gAMA chunk is not a positive gamma"
    elif tag == b"cHRM":
        if length != 32:
            return "png cHRM chunk is not 32 bytes"
    elif tag == b"sRGB":
        if length != 1 or read_payload(1)[0] > 3:
            return "png sRGB chunk is not a rendering intent 0-3"
    elif tag == b"cICP":
        if length != 4 or read_payload(4)[3] not in (0, 1):
            return "png cICP chunk is not a valid coding profile"
    elif tag == b"iCCP":
        return _png_iccp_error(fh, payload_at, length)
    elif tag == b"sBIT":
        want = {0: 1, 2: 3, 3: 3, 4: 2, 6: 4}[ctype]
        values = read_payload(want)
        if length != want or any(
                not 1 <= v <= (8 if ctype == 3 else depth)
                for v in values):
            return "png sBIT chunk does not match the image format"
    elif tag == b"bKGD":
        want = {0: 2, 2: 6, 3: 1, 4: 2, 6: 6}[ctype]
        if length != want:
            return "png bKGD chunk does not match the colour type"
        if ctype == 3 and plte_entries is not None \
                and read_payload(1)[0] >= plte_entries:
            return "png bKGD palette index is out of range"
    elif tag == b"hIST":
        if plte_entries is None:
            return "png hIST chunk without a PLTE palette"
        if length != 2 * plte_entries:
            return "png hIST length does not match the palette"
    elif tag == b"tRNS":
        if ctype in (4, 6):
            return ("png tRNS chunk in an alpha image; "
                    "viewers reject it")
        want = {0: 2, 2: 6}.get(ctype)
        if want is not None and length != want:
            return "png tRNS chunk does not match the colour type"
        if ctype == 3 and (not length or length > (
                plte_entries or 0)):
            return "png tRNS length does not match the palette"
    elif tag == b"pHYs":
        if length != 9 or read_payload(9)[8] not in (0, 1):
            return "png pHYs chunk is not a valid pixel density"
    elif tag == b"tIME":
        if length != 7:
            return "png tIME chunk is not 7 bytes"
    return None


def _png_structure_error(path):
    size = os.path.getsize(path)
    with open(path, "rb") as fh:
        if fh.read(8) != b"\x89PNG\r\n\x1a\n":
            return None
        pos = 8
        ihdr = None
        seen_iend = seen_idat = seen_actl = False
        idat_open = False  # inside the consecutive IDAT run
        idat_check = None
        declared_frames = None
        fctl_count = 0
        next_seq = 0
        frame_check = None   # fdAT stream of the current frame
        frame_label = None
        pending_frame = None  # (w, h) of fcTL awaiting fdAT/IDAT
        first_frame_default = None
        seen_singletons = set()
        plte_entries = None
        seen_pre_plte = set()  # bKGD/hIST/tRNS before PLTE
        for _ in range(1_000_000):
            if pos + 8 > size:
                break
            fh.seek(pos)
            header = fh.read(8)
            length = struct.unpack(">I", header[:4])[0]
            tag = header[4:8]
            if pos + 12 + length > size:
                return ("png chunk " + tag.decode("latin-1")
                        + " is truncated (declared length past "
                        "end of file)")
            payload_at = pos + 8

            def read_payload(limit=64):
                fh.seek(payload_at)
                return fh.read(min(length, limit))

            if ihdr is None and tag != b"IHDR":
                return "png first chunk is not IHDR"
            if ihdr is not None:
                err = _png_chunk_error(
                    tag, length, ihdr, seen_idat, seen_singletons,
                    plte_entries, seen_pre_plte, read_payload,
                    fh, payload_at)
                if err:
                    return err
                if tag == b"PLTE":
                    plte_entries = length // 3
            if tag == b"IHDR":
                if ihdr is not None or length != 13:
                    return "png has a duplicate/short IHDR"
                ihdr = struct.unpack(">IIBBBBB", read_payload(13))
                depths = {0: (1, 2, 4, 8, 16), 2: (8, 16),
                          3: (1, 2, 4, 8), 4: (8, 16),
                          6: (8, 16)}.get(ihdr[3])
                if depths is None or ihdr[2] not in depths:
                    return (f"png IHDR bit depth {ihdr[2]} is "
                            f"not valid for colour type "
                            f"{ihdr[3]}; viewers reject it")
                if ihdr[4] != 0 or ihdr[5] != 0 \
                        or ihdr[6] not in (0, 1):
                    return ("png IHDR compression/filter/"
                            "interlace method is not a defined "
                            "value; viewers reject it")
            elif tag == b"acTL":
                if seen_actl:
                    return "png has duplicate acTL chunks"
                if seen_idat:
                    return ("apng acTL appears after IDAT; viewers "
                            "show the static default image, not "
                            "the animation the decoder judged")
                if length != 8:
                    return "apng acTL chunk is not 8 bytes"
                seen_actl = True
                declared_frames = struct.unpack(
                    ">I", read_payload(4))[0]
            elif tag == b"fcTL":
                if not seen_actl:
                    return ("png fcTL without acTL; viewers show "
                            "the static image, not animation "
                            "frames")
                if length != 26:
                    return "apng fcTL chunk is not 26 bytes"
                if frame_check is not None:
                    err = frame_check.finish(frame_label)
                    if err:
                        return err
                    frame_check = None
                seq, fw, fhgt, fx, fy = struct.unpack(
                    ">IIIII", read_payload(20))
                if seq != next_seq:
                    return (f"apng sequence number {seq}, want "
                            f"{next_seq}; gapped sequences are "
                            f"not a playable animation")
                next_seq += 1
                fctl_count += 1
                if not fw or not fhgt or fx + fw > ihdr[0] \
                        or fy + fhgt > ihdr[1]:
                    return ("apng frame rectangle "
                            f"{fw}x{fhgt} at {fx},{fy} escapes "
                            f"the {ihdr[0]}x{ihdr[1]} canvas; "
                            "viewers clip/reject it")
                dispose, blend = read_payload(26)[24:26]
                if dispose > 2 or blend > 1:
                    return (f"apng fcTL dispose/blend operation "
                            f"{dispose}/{blend} is not defined; "
                            "viewers reject/clip the frame the "
                            "decoder judged")
                if first_frame_default is None:
                    first_frame_default = not seen_idat
                pending_frame = (fw, fhgt)
                idat_open = False
            elif tag == b"fdAT":
                if pending_frame is None or length < 4:
                    return "apng fdAT without a preceding fcTL"
                seq = struct.unpack(">I", read_payload(4))[0]
                if seq != next_seq:
                    return (f"apng sequence number {seq}, want "
                            f"{next_seq}; gapped sequences are "
                            f"not a playable animation")
                next_seq += 1
                if frame_check is None:
                    expected = _png_raw_size(
                        pending_frame[0], pending_frame[1],
                        ihdr[2], ihdr[3], ihdr[6])
                    if expected is None:
                        return "png IHDR colour type is unknown"
                    frame_check = _ZlibStreamCheck(expected)
                    frame_label = "apng frame"
                fh.seek(payload_at + 4)
                remaining = length - 4
                while remaining > 0:
                    chunk = fh.read(min(1 << 20, remaining))
                    if not chunk:
                        break
                    frame_check.feed(chunk)
                    remaining -= len(chunk)
                idat_open = False
            elif tag == b"IDAT":
                if seen_idat and not idat_open:
                    return ("png IDAT chunks are not consecutive; "
                            "the image data stream is split by "
                            "other chunks")
                if not seen_idat:
                    seen_idat = True
                    expected = _png_raw_size(
                        ihdr[0], ihdr[1], ihdr[2], ihdr[3],
                        ihdr[6])
                    if expected is None:
                        return "png IHDR colour type is unknown"
                    idat_check = _ZlibStreamCheck(expected)
                    if pending_frame is not None:
                        # Default image is frame 1: its rect is
                        # the canvas (checked against IHDR by
                        # the fcTL bounds above only if it fits;
                        # a smaller first rect is not the
                        # default image a viewer shows).
                        if pending_frame != (ihdr[0], ihdr[1]):
                            return ("apng first frame rectangle "
                                    "is not the full canvas; the "
                                    "default image is not that "
                                    "frame")
                        pending_frame = None
                fh.seek(payload_at)
                remaining = length
                while remaining > 0:
                    chunk = fh.read(min(1 << 20, remaining))
                    if not chunk:
                        break
                    idat_check.feed(chunk)
                    remaining -= len(chunk)
                idat_open = True
            elif tag == b"IEND":
                seen_iend = True
                pos += 12 + length
                break
            else:
                idat_open = False
            pos += 12 + length
        if ihdr is None:
            return "png has no IHDR"
        if ihdr[3] == 3 and plte_entries is None:
            return ("png palette image has no PLTE chunk; "
                    "viewers reject it (the decoder renders "
                    "black and calls it blank)")
        if not seen_idat:
            return "png has no IDAT image data"
        if not seen_iend:
            return ("png has no IEND terminator (truncated); "
                    "the decoder renders the partial file")
        err = idat_check.finish("png IDAT")
        if err:
            return err
        if frame_check is not None:
            err = frame_check.finish(frame_label)
            if err:
                return err
        if seen_actl:
            if not declared_frames:
                return "apng acTL declares zero frames"
            if declared_frames < fctl_count:
                # Understatement only: frames past the declared
                # count are judged but never played. (An
                # overstated acTL plays every fcTL frame there
                # is; frames_total already records the fcTL
                # count, loop-225.)
                return (f"apng acTL declares {declared_frames} "
                        f"frame(s) but {fctl_count} fcTL "
                        f"chunk(s) are present; viewers play "
                        f"the declared count, not the frames "
                        f"the decoder judged")
        return None


def _webp_structure_error(path):
    size = os.path.getsize(path)
    with open(path, "rb") as fh:
        head = fh.read(16)
        if head[:4] != b"RIFF" or head[8:12] != b"WEBP":
            return None
        declared_end = 8 + struct.unpack("<I", head[4:8])[0]
        if declared_end > size:
            return ("webp RIFF size claims bytes past end of "
                    "file (truncated)")
        chunks = list(_webp_chunks(fh))
    if not chunks:
        return "webp has no image chunk"
    kinds = [cc for cc, _off, _ln in chunks]
    flags = None
    canvas = None
    if kinds[0] == b"VP8X":
        off, length = chunks[0][1], chunks[0][2]
        if length < 10:
            return "webp VP8X chunk is short"
        with open(path, "rb") as fh:
            fh.seek(off)
            payload = fh.read(10)
        flags = payload[0]
        canvas = (1 + int.from_bytes(payload[4:7], "little"),
                  1 + int.from_bytes(payload[7:10], "little"))
        if flags & 0xC1:
            return "webp VP8X reserved flag bits are set"
    # Extended chunks are only meaningful under VP8X flags:
    # libwebp rejects an animation whose flag is clear and
    # ignores ICC/EXIF/XMP chunks whose flag is clear, while
    # ffmpeg/the header parser judge them anyway.
    for fourcc, bit, label in ((b"ICCP", 0x20, "ICC profile"),
                               (b"EXIF", 0x08, "EXIF"),
                               (b"XMP ", 0x04, "XMP"),
                               (b"ALPH", 0x10, "alpha")):
        present = fourcc in kinds
        if present and (flags is None or not flags & bit):
            return (f"webp carries a {label} chunk but the "
                    f"VP8X {label} flag is clear; viewers "
                    f"ignore/reject what the decoder judged")
        if flags is not None and flags & bit and not present \
                and fourcc != b"ALPH":
            # Alpha can live inside VP8L/ANMF bitstreams; the
            # metadata chunks have no other home.
            return (f"webp VP8X {label} flag is set but no "
                    f"{label} chunk is present")
    animated_chunks = b"ANIM" in kinds or b"ANMF" in kinds
    if animated_chunks and (flags is None or not flags & 0x02):
        return ("webp carries ANIM/ANMF animation chunks but "
                "the VP8X animation flag is clear; viewers "
                "reject/show a still, not the animation the "
                "decoder judged")
    if flags is not None and flags & 0x02 and not animated_chunks:
        return ("webp VP8X animation flag is set but no "
                "ANIM/ANMF chunks are present")
    if b"ANMF" in kinds:
        if b"ANIM" not in kinds or kinds.index(b"ANIM") \
                > kinds.index(b"ANMF"):
            return "webp ANMF frame before its ANIM chunk"
        with open(path, "rb") as fh:
            for fourcc, off, length in chunks:
                if fourcc != b"ANMF" or length < 16:
                    continue
                fh.seek(off)
                rect = fh.read(16)
                fx = int.from_bytes(rect[0:3], "little") * 2
                fy = int.from_bytes(rect[3:6], "little") * 2
                fw = int.from_bytes(rect[6:9], "little") + 1
                fhgt = int.from_bytes(rect[9:12], "little") + 1
                if canvas and (fx + fw > canvas[0]
                               or fy + fhgt > canvas[1]):
                    return ("webp animation frame rectangle "
                            f"{fw}x{fhgt} at {fx},{fy} escapes "
                            f"the {canvas[0]}x{canvas[1]} "
                            "canvas; viewers clip/reject it")
    return None


def _gif_structure_error(path):
    size = os.path.getsize(path)
    with open(path, "rb") as fh:
        head = fh.read(13)
        if len(head) < 13 or head[:6] not in (b"GIF87a", b"GIF89a"):
            return None
        packed = head[10]
        pos = 13
        if packed & 0x80:
            pos += 3 * (2 ** ((packed & 0x07) + 1))
        fh.seek(pos)
        for _ in range(1_000_000):
            marker = fh.read(1)
            if len(marker) < 1:
                break
            if marker == b";":
                return None
            if marker == b"!":
                label = fh.read(1)
                if label == b"\xf9":
                    block = fh.read(1)
                    if block:
                        fh.seek(block[0] + 1, 1)
                elif label == b"\xff":
                    block = fh.read(1)
                    if block:
                        fh.seek(block[0], 1)
                    if _gif_subblocks_end(fh, size) is None:
                        break
                elif _gif_subblocks_end(fh, size) is None:
                    break
            elif marker == b",":
                desc = fh.read(9)
                if len(desc) < 9:
                    break
                # Frame rect outside the logical screen: the
                # APNG/WebP rect-escape gate's GIF form. A
                # zero-size or escaping frame passed while
                # viewers clip/reject the pixels judged.
                fx, fy, fw, fhgt = struct.unpack("<HHHH", desc[:8])
                canvas_w, canvas_h = struct.unpack(
                    "<HH", head[6:10])
                if not fw or not fhgt or fx + fw > canvas_w \
                        or fy + fhgt > canvas_h:
                    return (f"gif frame rectangle {fw}x{fhgt} "
                            f"at {fx},{fy} escapes the "
                            f"{canvas_w}x{canvas_h} canvas; "
                            "viewers clip/reject it")
                if desc[8] & 0x80:
                    fh.seek(3 * (2 ** ((desc[8] & 0x07) + 1)), 1)
                fh.read(1)
                if _gif_subblocks_end(fh, size) is None:
                    break
            else:
                break
    return ("gif has no trailer (truncated); the decoder "
            "renders the partial file")


def png_crc_error(path):
    """First PNG chunk type whose CRC does not match, or None.

    ffmpeg's PNG decoder ignores chunk CRCs entirely: a PNG with
    a corrupt IHDR/IDAT/tEXt CRC decoded and passed every gate,
    though the bytes are provably not what the writer wrote.
    Streamed (payloads hashed in chunks, never held whole);
    a truncated chunk returns None -- the decode verdict on
    truncation already fails it."""
    key = _file_cache_key(path)
    if key is not None:
        with _CACHE_LOCK:
            if key in _PNG_CRC_CACHE:
                return _PNG_CRC_CACHE[key]
    result = None
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as fh:
            if fh.read(8) != b"\x89PNG\r\n\x1a\n":
                return None
            pos = 8
            for _ in range(1_000_000):
                if pos + 8 > size:
                    break
                fh.seek(pos)
                header = fh.read(8)
                length = struct.unpack(">I", header[:4])[0]
                tag = header[4:8]
                if pos + 12 + length > size:
                    break  # truncated: decode fails it already
                crc = zlib.crc32(tag)
                remaining = length
                while remaining:
                    chunk = fh.read(min(1 << 20, remaining))
                    if not chunk:
                        break
                    crc = zlib.crc32(chunk, crc)
                    remaining -= len(chunk)
                stored = struct.unpack(">I", fh.read(4))[0]
                if crc & 0xFFFFFFFF != stored:
                    result = tag.decode("latin-1")
                    break
                if tag == b"IEND":
                    break
                pos += 12 + length
    except OSError:
        return None
    if key is not None:
        with _CACHE_LOCK:
            if len(_PNG_CRC_CACHE) > 128:
                _PNG_CRC_CACHE.clear()
            _PNG_CRC_CACHE[key] = result
    return result


_PNG_CRC_CACHE: dict = {}


def image_dimensions(path):
    key = _file_cache_key(path)
    if key is not None:
        with _CACHE_LOCK:
            if key in _HEADER_CACHE:
                cached = _HEADER_CACHE[key]
                return dict(cached) if cached else None
    result = _image_dimensions_uncached(path)
    if key is not None:
        with _CACHE_LOCK:
            if len(_HEADER_CACHE) > 128:
                _HEADER_CACHE.clear()
            _HEADER_CACHE[key] = dict(result) if result else None
    return result


def _image_dimensions_uncached(path):
    """Display dimensions parsed from the file header, or None.

    Returns {width, height, stored_width, stored_height, format,
    orientation, animated, frames, duration}. Width/height may be 0
    for a recognized-but-broken header (callers must fail, not pass).
    AVIF/HEIF return format with 0 dims: their dimensions live in
    boxes ffprobe already parses, brand is what we need here.
    """
    try:
        with open(path, "rb") as fh:
            head = fh.read(64 * 1024)
            if head.startswith(b"\x89PNG\r\n\x1a\n"):
                return _png_dimensions(fh, head)
            if head.startswith((b"GIF87a", b"GIF89a")) and len(head) >= 13:
                return _gif_dimensions(fh, head)
            if head[:4] in (b"\x00\x00\x01\x00", b"\x00\x00\x02\x00"):
                ico = _ico_dimensions(
                    head, "ico" if head[2] == 1 else "cur",
                    size=os.fstat(fh.fileno()).st_size)
                if ico is not None:
                    return ico
                # Implausible icon directory: an uncompressed
                # truecolour TGA shares the CUR magic (see
                # _ico_dimensions); let ffprobe name it.
            if head.startswith(b"BM") and len(head) >= 26:
                dib = struct.unpack("<I", head[14:18])[0]
                if dib == 12:  # BITMAPCOREHEADER: uint16 dims
                    width, height = struct.unpack("<HH", head[18:22])
                elif dib >= 40:
                    width, height = struct.unpack("<ii", head[18:26])
                    height = abs(height)  # negative = top-down rows
                    if width < 0:
                        width = 0
                else:
                    return _dims_result(0, 0, "bmp")
                return _dims_result(width, height, "bmp")
            if head.startswith(b"RIFF") and head[8:12] == b"WEBP":
                return _webp_dimensions(fh)
            if head.startswith(b"\xff\xd8"):
                return _jpeg_dimensions(fh)
            if head[4:8] == b"ftyp" and len(head) >= 12:
                found = _isobmff_image_format(fh, head)
                if found:
                    return _dims_result(0, 0, found[0],
                                        animated=found[1])
                return None  # mp4/mov/... brand: a video container
            if head[:2] in (b"II", b"MM") and len(head) >= 8 \
                    and struct.unpack(
                        "<H" if head[:2] == b"II" else ">H",
                        head[2:4])[0] in (42, 43):
                info = _tiff_info(path)
                if info:
                    return _dims_result(
                        info["width"], info["height"], "tiff",
                        info["orientation"], pages=info["pages"])
                fh.seek(0)
                tags = _tiff_tags(fh.read(16 * 1024 * 1024))
                if 256 in tags and 257 in tags:
                    return _dims_result(tags[256], tags[257], "tiff",
                                        _orientation(tags))
                return _dims_result(0, 0, "tiff")
            text = head.decode("utf-8", "ignore")
            stripped = text.lstrip("\ufeff \t\r\n")
            if stripped.startswith("<") and "<svg" in text[:8192].lower():
                return _svg_dimensions(text)
    except OSError:
        return None
    return None


# ------------------------------------------------------------ image decode

def _decode_error_kind(stderr, returncode):
    """Classify ffmpeg stderr: 'corrupt', 'unsupported', or None.

    ffmpeg exits 0 after decoding half a truncated JPEG/GIF, so the
    exit code alone cannot tell a whole image from a partial one; its
    error log can. A missing decoder is different from corruption:
    the file may be fine, this ffmpeg just cannot read it."""
    # Only ffmpeg component log lines count: metadata values and file
    # names are attacker-controlled text ("title: corrupt truncated
    # damaged" in a PNG tEXt chunk must not fail a valid image).
    lines = [line.lower() for line in stderr.splitlines()
             if re.match(r"\[[^\]]+@ 0x[0-9a-f]+\]", line)
             or "conversion failed" in line.lower()]
    low = "\n".join(lines)
    if re.search(r"decoder \(codec [^)]*\) not found|unknown decoder",
                 low):
        return "unsupported"
    if any(pat in low for pat in _DECODE_ERROR_PATTERNS):
        return "corrupt"
    if returncode == 124:
        return "timeout"
    if returncode != 0:
        return "corrupt"
    return None


def _scale_filter(max_dim, target_size=None, flags="neighbor"):
    if target_size:
        return f"scale={target_size[0]}:{target_size[1]}:flags={flags}"
    return (f"scale=w='min({max_dim},iw)':h='min({max_dim},ih)'"
            f":force_original_aspect_ratio=decrease:flags={flags}")


# ffmpeg paths that rejected -fps_mode (pre-5.1, where only the
# legacy -vsync spelling exists): remembered so animated decodes
# there do not pay a doomed spawn every time. Benign under races.
_LEGACY_VSYNC_FFMPEG = set()


def _ffmpeg_decode_frames(path, max_frames, max_dim, target_size,
                          animated, duration, stream_index, timeout,
                          scale_flags="neighbor", svg_size=None):
    ffmpeg = _ffmpeg()
    filters = []
    if animated and duration and duration > 0.05:
        # Sample evenly across the whole animation instead of taking
        # the first N frames (or looping duplicates of a short GIF).
        filters.append(f"fps={max_frames / duration:.6f}")
    filters += [_scale_filter(max_dim, target_size,
                              scale_flags), "format=rgba",
                "showinfo"]
    cmd = [ffmpeg, "-hide_banner", "-nostats", "-v", "info"]
    if svg_size:
        # librsvg renders at the SVG's declared size before the
        # scale filter sees a pixel: a 10000x10000 (or 100000x1000,
        # which librsvg refuses outright) SVG allocated the full
        # raster to judge a 640px thumbnail. Render at judged size.
        cmd += ["-width", str(svg_size[0]), "-height", str(svg_size[1])]
    cmd += ["-i", path]
    if stream_index:
        cmd += ["-map", f"0:v:{stream_index}"]
    cmd += ["-vf", ",".join(filters)]
    if animated:
        # CFR sync duplicates long frames and drops brief ones
        # to hit a constant rate: the frames judged must be the
        # frames in the file (or the fps filter's samples), so
        # passthrough. Spelling split: -fps_mode arrived in
        # ffmpeg 5.1 and -vsync was removed in ffmpeg 9, where
        # passing it exits 8 ("Unrecognized option 'vsync'") and
        # every animated image read as corrupt/no-frame. Prefer
        # the modern spelling, fall back once for old ffmpeg.
        if ffmpeg in _LEGACY_VSYNC_FFMPEG:
            cmd += ["-vsync", "0"]
        else:
            cmd += ["-fps_mode", "passthrough"]
    cmd += ["-frames:v", str(max_frames if animated else 1),
            "-f", "rawvideo", "-"]
    proc = _run(cmd, timeout=timeout, text=False)
    stderr = proc.stderr.decode("utf-8", "replace") \
        if isinstance(proc.stderr, bytes) else proc.stderr
    if animated and proc.returncode != 0 \
            and "-fps_mode" in cmd \
            and "unrecognized option" in stderr.lower() \
            and "fps_mode" in stderr:
        _LEGACY_VSYNC_FFMPEG.add(ffmpeg)
        at = cmd.index("-fps_mode")
        cmd[at:at + 2] = ["-vsync", "0"]
        proc = _run(cmd, timeout=timeout, text=False)
        stderr = proc.stderr.decode("utf-8", "replace") \
            if isinstance(proc.stderr, bytes) else proc.stderr
    sizes = [(int(w), int(h)) for w, h in
             re.findall(r"showinfo.*?\bs:(\d+)x(\d+)", stderr)]
    frames, offset = [], 0
    for width, height in sizes:
        need = width * height * 4
        chunk = proc.stdout[offset:offset + need]
        if len(chunk) < need:
            break
        frames.append((width, height, chunk))
        offset += need
    kind = _decode_error_kind(stderr, proc.returncode)
    return frames, kind, stderr


def _webp_anim_stills(path, max_frames):
    """Animated WebP -> temp still-WebP files for ANMF frames.

    ffmpeg's native WebP decoder rejects animated files outright
    ("image data not found"), so the frame bitstreams are lifted out
    and re-wrapped as stills. The caller composites them onto one
    canvas honouring each frame's blend/dispose flags, so every
    frame up to a compositing cap is returned (only sampled ones
    are kept as evidence); past the cap, sampled frames alone are
    returned and compositing is approximate.
    Returns ([(temp_path, x, y, w, h, flags, keep)], total_frames,
    error_kind, background_rgba)."""
    temps = []
    try:
        with open(path, "rb") as fh:
            chunks = list(_webp_chunks(fh))
            anmf = [(off, ln) for cc, off, ln in chunks if cc == b"ANMF"]
            if not anmf:
                return [], 0, "corrupt", (0, 0, 0, 0)
            background = (0, 0, 0, 0)
            for cc, off, ln in chunks:
                if cc == b"ANIM" and ln >= 4:
                    fh.seek(off)
                    bgra = fh.read(4)  # ANIM background is BGRA
                    background = (bgra[2], bgra[1], bgra[0], bgra[3])
                    break
            total = len(anmf)
            if total > max_frames:
                step = total / max_frames
                keep = {int(i * step) for i in range(max_frames)}
            else:
                keep = set(range(total))
            picked = list(enumerate(anmf)) if total <= 240 else \
                [(i, anmf[i]) for i in sorted(keep)]
            for index, (off, length) in picked:
                fh.seek(off)
                anmf_head = fh.read(16)
                # ANMF header: x/2, y/2, w-1, h-1 (24-bit LE each),
                # duration, flags (bit0 dispose, bit1 no-blend).
                rect = (int.from_bytes(anmf_head[0:3], "little") * 2,
                        int.from_bytes(anmf_head[3:6], "little") * 2,
                        int.from_bytes(anmf_head[6:9], "little") + 1,
                        int.from_bytes(anmf_head[9:12], "little") + 1)
                flags = anmf_head[15] if len(anmf_head) > 15 else 0
                payload = fh.read(length - 16)
                sub = []
                pos = 0
                while pos + 8 <= len(payload):
                    fourcc = payload[pos:pos + 4]
                    size = struct.unpack("<I", payload[pos + 4:pos + 8])[0]
                    if pos + 8 + size > len(payload):
                        break
                    if fourcc in (b"ALPH", b"VP8 ", b"VP8L"):
                        sub.append(payload[pos:pos + 8 + size
                                           + (size & 1)])
                    pos += 8 + size + (size & 1)
                if not any(s_[:4] in (b"VP8 ", b"VP8L") for s_ in sub):
                    continue
                body = b"WEBP" + b"".join(sub)
                fd, tmp = tempfile.mkstemp(suffix=".webp",
                                           prefix="showproof-webp-")
                with os.fdopen(fd, "wb") as out:
                    out.write(b"RIFF" + struct.pack("<I", len(body)) + body)
                temps.append((tmp,) + rect + (flags, index in keep))
            return temps, total, None if temps else "corrupt", background
    except OSError:
        for entry in temps:
            _unlink_quiet(entry[0])
        return [], 0, "corrupt", (0, 0, 0, 0)


def _unlink_quiet(path):
    try:
        os.unlink(path)
    except OSError:
        pass


# Decoded frames are re-requested constantly within one claim (image
# check, then diff on the same frame.png; screenshot baseline, then
# image check). Cache successful decodes per file identity + decode
# parameters, and per content digest + parameters: identity alone
# misses the video check's sampled frames, which every verify/fix
# re-extracts byte-identically under a fresh mtime/ctime, so the
# not_static structure leg paid an ffprobe + ffmpeg decode per
# sample on every repeat even after image_metrics learned the
# content key (loop305). Failures are not cached (a transient
# ffmpeg problem must not stick). Callers get a copy of the
# dict/frame list -- the RGBA bytes themselves are immutable and
# shared.
_DECODE_CACHE: dict = {}
_DECODE_CACHE_BYTES = 0
_DECODE_CACHE_BUDGET = 64 * 1024 * 1024  # RGBA bytes held at most
_DECODE_LOCK = threading.Lock()


def _copy_decoded(out):
    copied = dict(out)
    copied["frames"] = list(out.get("frames") or [])
    return copied


def _decoded_size(out):
    return sum(len(rgba) for _, _, rgba in out.get("frames") or [])


def decode_image_frames(path, max_frames=24, max_dim=320,
                        target_size=None, timeout=30,
                        scale_flags="neighbor", animated_max_dim=None):
    global _DECODE_CACHE_BYTES
    key = _file_cache_key(path)
    cache_key = None
    content_key = None
    if key is not None:
        params = (max_frames, max_dim,
                  tuple(target_size) if target_size else None,
                  scale_flags, animated_max_dim)
        cache_key = (key,) + params
        with _DECODE_LOCK:
            hit = _DECODE_CACHE.get(cache_key)
        if hit is not None:
            return _copy_decoded(hit)
        content_key = _content_cache_key(path, key, "decode",
                                         *params)
        if content_key is not None:
            with _DECODE_LOCK:
                hit = _DECODE_CACHE.get(content_key)
            if hit is not None:
                # No identity alias stored: hashing the (small)
                # frame again next time is the cheap part, and
                # one entry per digest keeps the byte budget
                # counting each decode once.
                return _copy_decoded(hit)
    out = _decode_image_frames_uncached(
        path, max_frames=max_frames, max_dim=max_dim,
        target_size=target_size, timeout=timeout,
        scale_flags=scale_flags, animated_max_dim=animated_max_dim)
    if cache_key is not None and out.get("ok"):
        size = _decoded_size(out)
        if size <= _DECODE_CACHE_BUDGET:
            # The content entry is only honest if the file still
            # is the bytes that were hashed; a swap during the
            # decode would otherwise poison the digest for every
            # later copy (same guard as image_metrics).
            if content_key is not None \
                    and not _content_key_matches(path, content_key):
                content_key = None
            # One canonical key per decode (content digest when
            # available, else file identity): storing the same
            # entry under both alias keys made cache.values()
            # double-count its RGBA bytes against
            # _DECODE_CACHE_BYTES, which counts each decode once.
            # Identity lookups that miss still hit via the
            # content key after hashing.
            keys = [content_key if content_key is not None
                    else cache_key]
            with _DECODE_LOCK:
                # Parallel checks on one image all miss, all decode,
                # all store the same keys: replacing an entry must
                # not double-count its bytes, or the budget drains
                # on phantom bytes and the cache clears constantly.
                # An old entry still referenced by a key we are not
                # replacing (its other alias) keeps its bytes.
                replaced = {id(_DECODE_CACHE[k]): _DECODE_CACHE[k]
                            for k in keys if k in _DECODE_CACHE}
                still_held = {id(v) for k, v in _DECODE_CACHE.items()
                              if k not in keys}
                for old_id, old in replaced.items():
                    if old_id not in still_held:
                        _DECODE_CACHE_BYTES -= _decoded_size(old)
                if _DECODE_CACHE_BYTES + size > _DECODE_CACHE_BUDGET:
                    _DECODE_CACHE.clear()
                    _DECODE_CACHE_BYTES = 0
                stored = _copy_decoded(out)
                for k in keys:
                    _DECODE_CACHE[k] = stored
                _DECODE_CACHE_BYTES += size
    return out


def _decode_image_frames_uncached(path, max_frames=24, max_dim=320,
                                  target_size=None, timeout=30,
                                  scale_flags="neighbor",
                                  animated_max_dim=None):
    """Decode sampled frames of a still/animated image as RGBA.

    Animated frames are capped at 192px by default (blank/content
    sampling judges many frames cheaply); a caller that needs its
    full max_dim honoured for animations too -- the diff check,
    whose identical verdict requires a full-size comparison --
    passes animated_max_dim.

    Returns a dict: frames [(w, h, rgba_bytes)], width/height (display
    dims), format, codec, animated, duration, orientation, and on
    failure error + error_kind in {missing, not_image, too_large,
    corrupt, unsupported, timeout, no_ffmpeg}. Never raises."""
    out = {"frames": [], "ok": False, "animated": False, "duration": 0.0,
           "width": 0, "height": 0, "format": None, "codec": "",
           "orientation": 1, "frames_total": None, "loop": None,
           "pages": None, "sample_aspect_ratio": None,
           "stored_width": 0, "stored_height": 0, "rotation": 0}
    if not os.path.isfile(path):
        out.update(error=f"image does not exist: {path}",
                   error_kind="missing")
        return out
    header = image_dimensions(path)
    probe = probe_media(path) if _ffprobe() else {"ok": False}
    if header:
        out.update(width=header["width"], height=header["height"],
                   format=header["format"],
                   orientation=header["orientation"],
                   animated=header["animated"],
                   frames_total=header["frames"],
                   duration=header["duration"] or 0.0,
                   loop=header.get("loop"),
                   pages=header.get("pages"))
    if probe.get("ok"):
        out["codec"] = probe.get("codec", "")
        out["sample_aspect_ratio"] = probe.get(
            "sample_aspect_ratio")
        out["rotation"] = probe.get("rotation", 0)
        if not out["stored_width"]:
            out["stored_width"] = probe.get("stored_width", 0)
            out["stored_height"] = probe.get("stored_height", 0)
        if not out["width"] and probe.get("width"):
            out.update(width=probe["width"], height=probe["height"])
        if not out["duration"]:
            out["duration"] = probe.get("duration", 0.0)
        out["animated"] = out["animated"] or bool(probe.get("animated"))
        if out["frames_total"] is None:
            out["frames_total"] = probe.get("nb_frames")
        if out["format"] in ("avif", "heif") \
                and probe.get("codec") in ("av1", "hevc"):
            # The codec is the content: an AV1 stream under a
            # generic mif1 (or a lying heic) brand is AVIF, an
            # HEVC stream under mif1/avif is HEIF. Brand alone
            # called a valid mif1-major AVIF "heif" and passed
            # the same bytes named .heic.
            out["format"] = "avif" if probe["codec"] == "av1" \
                else "heif"
        if out["format"] is None and probe.get("codec") in IMAGE_CODECS:
            out["format"] = CODEC_FORMATS.get(probe["codec"],
                                              probe["codec"])
    if out["sample_aspect_ratio"] is None \
            and out["format"] == "bmp":
        # ffprobe reports no SAR for BMP, but the DIB header's
        # pixels-per-metre pair is the same non-square-pixel
        # claim pHYs makes for PNG.
        out["sample_aspect_ratio"] = _bmp_pixel_aspect(path)
    # A video container/codec with no image header is not an image,
    # however nice its first frame looks.
    if header is None and probe.get("ok") \
            and probe.get("codec") not in IMAGE_CODECS \
            and probe.get("format_name") not in _IMAGE_FORMATS:
        out.update(
            error=(f"not an image: codec {probe.get('codec') or '?'} "
                   f"in container {probe.get('format_name') or '?'} "
                   f"(a video/audio file is not image evidence)"),
            error_kind="not_image")
        return out
    if header is None and not probe.get("ok"):
        if not _ffprobe():
            # Headerless formats (TGA/PPM/QOI/JXL/...) need
            # ffprobe for dimensions; name the missing tool
            # instead of blaming the file (loop304).
            out.update(error="could not read image dimensions: "
                             "ffprobe is missing (install FFmpeg) "
                             "and this format's dimensions are not "
                             "in a header showproof parses directly",
                       error_kind="no_ffprobe")
        else:
            out.update(error="could not read image dimensions (corrupt or "
                             "unsupported format)", error_kind="corrupt")
        return out
    if not out["width"] or not out["height"]:
        if out["format"] in ("avif", "heif") and not _ffprobe():
            out.update(error=f"could not read {out['format']} image "
                             "dimensions: ffprobe is missing "
                             "(install FFmpeg)",
                       error_kind="no_ffprobe")
        else:
            out.update(error="image has zero/unreadable dimensions "
                             "(corrupt or unsupported format)",
                       error_kind="corrupt")
        return out
    if out["width"] * out["height"] > MAX_IMAGE_PIXELS:
        out.update(
            error=(f"image is {out['width']}x{out['height']} (over "
                   f"{MAX_IMAGE_PIXELS // 1_000_000} megapixels); too "
                   f"large to decode safely, downscale it first"),
            error_kind="too_large")
        return out
    if header and probe.get("ok") \
            and header["format"] not in ("svg", "avif", "heif") \
            and header["stored_width"] and header["stored_height"] \
            and probe.get("stored_width") \
            and probe.get("stored_height") \
            and (probe["stored_width"], probe["stored_height"]) != (
                header["stored_width"], header["stored_height"]):
        # Header/canvas dimensions the bitstream does not back: a
        # VP8X chunk claiming a 1920x1080 canvas around a 64x64
        # VP8 frame used to pass min_width=1920 on the header
        # alone, while ffmpeg decoded 64x64. SVG is exempt (the
        # renderer picks its own raster size; width/height attrs
        # are the display size) and AVIF/HEIF headers carry no
        # dimensions here (probe is the source).
        out.update(
            error=(f"image header claims "
                   f"{header['stored_width']}x"
                   f"{header['stored_height']} but the decoded "
                   f"stream is {probe['stored_width']}x"
                   f"{probe['stored_height']}; header dimensions "
                   f"are not proof of the pixels"),
            error_kind="corrupt")
        return out
    if not _ffmpeg():
        out.update(error="ffmpeg not found on PATH",
                   error_kind="no_ffmpeg")
        return out
    stream_index = probe.get("stream_index", 0) if probe.get("ok") else 0
    if out["format"] == "webp" and out["animated"]:
        temps, total, kind, background = _webp_anim_stills(
            path, max_frames)
        out["frames_total"] = total or out["frames_total"]
        if target_size:
            canvas_w, canvas_h = target_size
        else:
            cap = min(max_dim, animated_max_dim or 192)
            scale = min(1.0, cap / max(out["width"], out["height"]))
            canvas_w = max(1, round(out["width"] * scale))
            canvas_h = max(1, round(out["height"] * scale))
        # Composite like a viewer: one persistent canvas, each
        # frame alpha-blended (or replacing, per its no-blend
        # flag) at its rect, the previous rect disposed to the
        # background when its dispose flag says so. Pasting each
        # delta rect onto a fresh transparent canvas judged
        # pixels no viewer ever shows (a red rect on transparency
        # instead of on the white first frame).
        bg = bytes(background)
        canvas = bytearray(bg * (canvas_w * canvas_h))
        prev_rect = None
        prev_dispose = False
        try:
            for tmp, rx, ry, rw, rh, flags, keep in temps:
                sx = canvas_w / out["width"]
                sy = canvas_h / out["height"]
                ox, oy = round(rx * sx), round(ry * sy)
                # A rect claiming to be far larger than the canvas
                # is clipped by viewers; do not let it size the
                # decode allocation either.
                rect_size = (max(1, min(canvas_w, round(rw * sx))),
                             max(1, min(canvas_h, round(rh * sy))))
                if prev_dispose and prev_rect:
                    px, py, pw, ph = prev_rect
                    for row in range(max(0, py),
                                     min(canvas_h, py + ph)):
                        start = (row * canvas_w + max(0, px)) * 4
                        count = min(canvas_w, px + pw) - max(0, px)
                        if count > 0:
                            canvas[start:start + count * 4] = \
                                bg * count
                frames, fkind, _ = _ffmpeg_decode_frames(
                    tmp, 1, max_dim, rect_size, False, 0, 0, timeout,
                    scale_flags)
                if fkind and kind is None:
                    kind = fkind
                for fw, fhgt, rgba in frames:
                    alphas = rgba[3::4]
                    blend = not flags & 2 and alphas not in (
                        b"\xff" * len(alphas),)
                    for row in range(fhgt):
                        cy = oy + row
                        if not 0 <= cy < canvas_h:
                            continue
                        src = rgba[row * fw * 4:(row + 1) * fw * 4]
                        dst = (cy * canvas_w + ox) * 4
                        take = min(len(src), (canvas_w - ox) * 4) \
                            if ox < canvas_w else 0
                        if take <= 0:
                            continue
                        if not blend:
                            canvas[dst:dst + take] = src[:take]
                        else:
                            for i in range(dst, dst + take, 4):
                                j = i - dst
                                a = src[j + 3]
                                if a == 255:
                                    canvas[i:i + 4] = src[j:j + 4]
                                elif a:
                                    inv = 255 - a
                                    da = canvas[i + 3]
                                    out_a = a + da * inv // 255
                                    for ch in range(3):
                                        canvas[i + ch] = (
                                            src[j + ch] * a
                                            + canvas[i + ch] * da
                                            * inv // 255) // max(
                                                1, out_a)
                                    canvas[i + 3] = out_a
                    if keep:
                        out["frames"].append(
                            (canvas_w, canvas_h, bytes(canvas)))
                prev_rect = (ox, oy, rect_size[0], rect_size[1])
                prev_dispose = bool(flags & 1)
        finally:
            for entry in temps:
                _unlink_quiet(entry[0])
        if not out["frames"] or kind:
            out.update(error="could not decode animated WebP frames"
                             + (f" ({kind})" if kind else ""),
                       error_kind=kind or "corrupt")
            return out
        out["ok"] = True
        return out
    # An animation within the frame budget is decoded frame for
    # frame: fps sampling over duration duplicates long frames
    # and can step clean over a brief content frame (10ms of
    # content between 5s blanks measured blank). Sampling is
    # only for animations with more frames than the budget.
    sample_duration = out["duration"] if out["animated"] and (
        out["frames_total"] is None
        or out["frames_total"] > max_frames) else 0.0
    svg_size = None
    if out["format"] == "svg":
        if target_size:
            svg_size = target_size
        else:
            cap = min(max_dim, animated_max_dim or 192) \
                if out["animated"] else max_dim
            scale = min(1.0, cap / max(out["width"], out["height"]))
            svg_size = (max(1, round(out["width"] * scale)),
                        max(1, round(out["height"] * scale)))
    frames, kind, stderr = _ffmpeg_decode_frames(
        path, max_frames,
        min(max_dim, animated_max_dim or 192)
        if out["animated"] and not target_size
        else max_dim,
        target_size, out["animated"],
        sample_duration, stream_index, timeout, scale_flags,
        svg_size=svg_size)
    out["frames"] = frames
    if kind or not frames:
        detail = next(
            (line.strip()[:200] for line in stderr.splitlines()
             if any(pat in line.lower()
                    for pat in _DECODE_ERROR_PATTERNS)),
            "no frame decoded")
        if out["format"] == "tiff" and kind == "corrupt":
            # ffmpeg's native TIFF decoder rejects BigTIFF
            # (magic 43) as an "invalid TIFF header": that is a
            # decoder limitation, not corruption -- dimensions
            # and page structure parsed fine above.
            try:
                with open(path, "rb") as fh:
                    magic_head = fh.read(4)
                if len(magic_head) == 4 and magic_head[:2] in (
                        b"II", b"MM") and struct.unpack(
                        "<H" if magic_head[:2] == b"II" else ">H",
                        magic_head[2:4])[0] == 43:
                    kind = "unsupported"
                    detail = ("BigTIFF: this ffmpeg cannot decode "
                              "it (" + detail + ")")
            except OSError:
                pass
        out.update(error=f"could not decode image ({kind or 'corrupt'}): "
                         f"{detail}",
                   error_kind=kind or "corrupt")
        return out
    out["ok"] = True
    return out


def _pixel_counts(width, height, rgba):
    """Counter over 32-bit pixels, or None for an empty/short frame.
    frame_metrics and _frame_content_metrics each built this Counter
    over the same pixels (the single most expensive step on a
    photographic frame), so callers needing both share one count."""
    n = width * height
    if n == 0 or len(rgba) < n * 4:
        return None
    return Counter(memoryview(rgba[:n * 4]).cast("I"))


def frame_metrics(width, height, rgba, _counts=None):
    """Alpha-aware flatness metrics for one RGBA frame.

    Composites over black and over white; stdev/range are the max over
    both backdrops and all colour channels, so content visible on
    either backdrop counts and invisible RGB under alpha=0 does not.
    A solid colour (any hue) has stdev 0: flat is flat."""
    n = width * height
    if n == 0 or len(rgba) < n * 4:
        return {"stdev": 0.0, "range": 0, "luma_mean": 0.0,
                "luma_min": 0, "luma_max": 0, "saturation_mean": 0.0}
    # Accumulators per backdrop (black, white): channel sums/squares,
    # luma sum/min/max. White composite = black composite + (255-a).
    # One weighted pass over unique colours (Counter over 32-bit
    # pixels, counted in C) instead of a Python loop per pixel:
    # flat animation frames have few unique colours, and every
    # accumulator is exact integer arithmetic, so results are
    # identical to the per-pixel form (opaque pixels composite to
    # themselves on both backdrops: r*255//255 == r).
    sums = [[0, 0, 0], [0, 0, 0]]
    squares = [[0, 0, 0], [0, 0, 0]]
    luma_sum = [0, 0]
    luma_min = [255, 255]
    luma_max = [0, 0]
    sat_sum = 0
    max_alpha = 0
    little = sys.byteorder == "little"
    counts = _counts if _counts is not None else _pixel_counts(
        width, height, rgba)
    for px, count in counts.items():
        if little:
            r, g, b, a = (px & 255, (px >> 8) & 255,
                          (px >> 16) & 255, px >> 24)
        else:
            r, g, b, a = (px >> 24, (px >> 16) & 255,
                          (px >> 8) & 255, px & 255)
        if a > max_alpha:
            max_alpha = a
        inv = 255 - a
        br, bg, bb = r * a // 255, g * a // 255, b * a // 255
        wr, wg, wb = br + inv, bg + inv, bb + inv
        for backdrop, vals in enumerate(((br, bg, bb), (wr, wg, wb))):
            srow, qrow = sums[backdrop], squares[backdrop]
            for ch, v in enumerate(vals):
                srow[ch] += v * count
                qrow[ch] += v * v * count
            luma = (vals[0] * 299 + vals[1] * 587
                    + vals[2] * 114) // 1000
            luma_sum[backdrop] += luma * count
            if luma < luma_min[backdrop]:
                luma_min[backdrop] = luma
            if luma > luma_max[backdrop]:
                luma_max[backdrop] = luma
        sat_sum += (max(wr, wg, wb) - min(wr, wg, wb)) * count
    if max_alpha == 0:  # fully transparent: blank on any backdrop
        return {"stdev": 0.0, "range": 0, "luma_mean": 255.0,
                "luma_min": 255, "luma_max": 255, "saturation_mean": 0.0}
    best_stdev, best_range, best = 0.0, 0, 1  # default backdrop: white
    for backdrop in (0, 1):
        for ch in range(3):
            mean = sums[backdrop][ch] / n
            var = squares[backdrop][ch] / n - mean * mean
            stdev = math.sqrt(var) if var > 0 else 0.0
            if stdev > best_stdev:
                best_stdev, best = stdev, backdrop
        rng = luma_max[backdrop] - luma_min[backdrop]
        if rng > best_range:
            best_range = rng
    return {"stdev": round(best_stdev, 3), "range": best_range,
            "luma_mean": round(luma_sum[best] / n, 2),
            "luma_min": luma_min[best], "luma_max": luma_max[best],
            "saturation_mean": round(sat_sum / n, 2)}


def _frame_content_metrics(width, height, rgba, _counts=None):
    """(channel_range, content_fraction) for one RGBA frame.

    channel_range: widest per-channel spread after compositing over
    black and over white (max of the two). content_fraction:
    contrast-weighted coverage — pixels differing by >16 levels
    in some channel from the dominant colour count diff/255
    each, max over backdrops, so alpha-only drawings count and
    invisible RGB under alpha=0 does not. Weighting is what
    makes the fraction honest under area-averaged downscaling:
    a thin spinner ring partially covering sampled pixels
    counted each as full content (0.058% measured vs 0.044%
    true, over the 0.05% gate); weighted by contrast it
    measures coverage x contrast/255, so small low-contrast
    marks need proportionally more area to count as content."""
    n = width * height
    if n == 0 or len(rgba) < n * 4:
        return 0, 0.0
    counts = _counts if _counts is not None else _pixel_counts(
        width, height, rgba)
    little = sys.byteorder == "little"

    def unpack(px):
        if little:
            return (px & 255, (px >> 8) & 255, (px >> 16) & 255,
                    px >> 24)
        return (px >> 24, (px >> 16) & 255, (px >> 8) & 255, px & 255)

    def composite(r, g, b, a, backdrop):
        inv = (255 - a) if backdrop else 0
        return (r * a // 255 + inv, g * a // 255 + inv,
                b * a // 255 + inv)

    dominant = unpack(max(counts.items(), key=lambda kv: kv[1])[0])
    if dominant[3] == 0 and len(counts) == 1:
        return 0, 0.0  # fully transparent: blank on any backdrop
    best_range, best_fraction = 0, 0.0
    # Opaque frames composite identically on both backdrops.
    opaque = all((px >> 24 if little else px & 255) == 255
                 for px in counts)
    for backdrop in (0,) if opaque else (0, 1):
        dom = composite(*dominant, backdrop)
        lo = [255, 255, 255]
        hi = [0, 0, 0]
        content = 0.0
        for px, count in counts.items():
            vals = unpack(px)[:3] if opaque else \
                composite(*unpack(px), backdrop)
            for ch in range(3):
                if vals[ch] < lo[ch]:
                    lo[ch] = vals[ch]
                if vals[ch] > hi[ch]:
                    hi[ch] = vals[ch]
            diff = max(abs(vals[ch] - dom[ch]) for ch in range(3))
            if diff > 16:
                content += count * diff / 255.0
        best_range = max(best_range,
                         max(hi[ch] - lo[ch] for ch in range(3)))
        best_fraction = max(best_fraction, content / n)
    return best_range, round(best_fraction, 6)


def _relative_luminance(rgb):
    def linear(value):
        value = value / 255.0
        return value / 12.92 if value <= 0.04045 else \
            ((value + 0.055) / 1.055) ** 2.4
    return (0.2126 * linear(rgb[0]) + 0.7152 * linear(rgb[1])
            + 0.0722 * linear(rgb[2]))


def visual_qa_metrics(width, height, rgba):
    """Deterministic layout-quality metrics for one RGBA frame.

    This is not taste or OCR. It measures the defects pixel rules
    can prove: small foreground components cut by an edge, content
    margin, local edge contrast, colour diversity, dominant
    background and blank area. Large/full-bleed components are not
    called clipped: a header bar or photograph legitimately touches
    the border, while a label-sized component ending exactly there
    is the clipped-label shape. Alpha is judged on whichever of a
    black/white backdrop reveals more foreground, matching the
    blank metrics' either-backdrop rule.
    """
    n = width * height
    empty = {
        "dominant_background_rgb": [255, 255, 255],
        "dominant_background_fraction": 1.0,
        "blank_region_ratio": 1.0,
        "blank_grid_ratio": 1.0,
        "foreground_fraction": 0.0,
        "unique_quantized_colors": 0,
        "color_diversity": 0.0,
        "contrast_ratio": 1.0,
        "foreground_background_contrast": 1.0,
        "edge_clipping_components": 0,
        "label_components": 0,
        "label_collision_pairs": 0,
        "label_subject_overlaps": 0,
        "label_crowding_pairs": 0,
        "label_merged_components": 0,
        "subtitle_zone_crossings": 0,
        "edge_foreground_fraction": {
            "left": 0.0, "right": 0.0, "top": 0.0, "bottom": 0.0},
        "content_margins_px": None,
        "content_margin_px": None,
        "composition_bbox_px": None,
        "composition_bbox_ratio": {"width": 0.0, "height": 0.0},
        "composition_margins_px": None,
        "empty_band_ratios": {
            "left": 1.0, "top": 1.0, "right": 1.0, "bottom": 1.0},
        "interior_empty_region_ratio": 0.0,
        "interior_empty_region_bbox_px": None,
        "content_span_fraction": [0.0, 0.0],
        "content_bbox_fraction": 0.0,
        "near_touching_component_pairs": 0,
        "overlapping_bbox_component_pairs": 0,
        "palette_hue_families": 0.0,
        "palette_harmony": 0.0,
        "subject_coverage_ratio": 0.0,
        "composition_balance": 0.0,
        "hierarchy_layers": 0,
        "gradient_texture_ratio": 0.0,
        "aesthetic_richness_score": 0.0,
        "warnings": ["image is blank or undecodable"],
    }
    if n == 0 or len(rgba) < n * 4:
        return empty
    little = sys.byteorder == "little"

    def unpack(px):
        if little:
            return px & 255, (px >> 8) & 255, (px >> 16) & 255
        return (px >> 24) & 255, (px >> 16) & 255, (px >> 8) & 255

    def pack(r, g, b):
        if little:
            return r | (g << 8) | (b << 16) | (255 << 24)
        return (r << 24) | (g << 16) | (b << 8) | 255

    raw = memoryview(rgba[:n * 4]).cast("I")
    opaque = rgba[3:n * 4:4].count(255) == n
    candidates = []
    for backdrop in (255,) if opaque else (0, 255):
        if opaque:
            pixels = list(raw)
        else:
            pixels = []
            for offset in range(0, n * 4, 4):
                r, g, b, a = rgba[offset:offset + 4]
                inv = backdrop * (255 - a) // 255
                pixels.append(pack(r * a // 255 + inv,
                                   g * a // 255 + inv,
                                   b * a // 255 + inv))
        counts = Counter(pixels)
        quantized = Counter()
        sums = {}
        for px, count in counts.items():
            r, g, b = unpack(px)
            key = ((r >> 4) << 8) | ((g >> 4) << 4) | (b >> 4)
            quantized[key] += count
            total = sums.setdefault(key, [0, 0, 0])
            total[0] += r * count
            total[1] += g * count
            total[2] += b * count
        dominant_key, dominant_count = max(
            quantized.items(), key=lambda item: item[1])
        total = sums[dominant_key]
        background = tuple(round(total[ch] / dominant_count)
                           for ch in range(3))
        foreground = 0
        for px, count in counts.items():
            r, g, b = unpack(px)
            if max(abs(r - background[0]), abs(g - background[1]),
                   abs(b - background[2])) > 32:
                foreground += count
        candidates.append((foreground, pixels, counts, quantized,
                           background, dominant_count, sums))
    # sums must travel with its candidate: with alpha, the
    # black/white backdrop composites quantize to different
    # keys, and the hierarchy pass below indexes sums by the
    # chosen candidate's keys (the last candidate's sums
    # KeyErrored on semi-transparent content).
    (_fg, pixels, counts, quantized, background,
     dominant_count, sums) = max(candidates,
                                 key=lambda item: item[0])

    # Per-colour facts once; spatial passes then do dict lookups.
    info = {}
    blank_like = 0
    foreground_count = 0
    foreground_luminance_bins = Counter()
    for px, count in counts.items():
        rgb = unpack(px)
        diff = max(abs(rgb[0] - background[0]),
                   abs(rgb[1] - background[1]),
                   abs(rgb[2] - background[2]))
        luminance = _relative_luminance(rgb)
        info[px] = (diff, luminance,
                    ((rgb[0] >> 4) << 8) | ((rgb[1] >> 4) << 4)
                    | (rgb[2] >> 4))
        if diff <= 16:
            blank_like += count
        if diff > 32:
            foreground_count += count
            foreground_luminance_bins[round(luminance * 1000)] += count
    mask = bytes(1 if info[px][0] > 32 else 0 for px in pixels)

    blank_cells = 0
    for cell_y in range(8):
        y0, y1 = cell_y * height // 8, (cell_y + 1) * height // 8
        for cell_x in range(8):
            x0, x1 = cell_x * width // 8, (cell_x + 1) * width // 8
            cell_n = max(1, (x1 - x0) * (y1 - y0))
            cell_fg = sum(sum(mask[y * width + x0:y * width + x1])
                          for y in range(y0, y1))
            if cell_fg / cell_n <= 0.02:
                blank_cells += 1

    entropy = -sum((count / n) * math.log(count / n)
                   for count in quantized.values())
    effective_colors = math.exp(entropy) if entropy else 1.0

    # Local contrast at visible edges estimates text/label contrast
    # without pretending to know which pixels are text. The 90th
    # percentile resists one tiny black logo rescuing a page of
    # pale-grey labels, while ordinary anti-aliased edges do not
    # dominate because only >16-level neighbour steps count.
    edge_pairs = Counter()
    for y in range(height):
        row = pixels[y * width:(y + 1) * width]
        edge_pairs.update(zip(row, row[1:]))
    for x in range(width):
        column = pixels[x::width]
        edge_pairs.update(zip(column, column[1:]))
    edge_ratios = Counter()
    edge_total = 0
    for (first, second), count in edge_pairs.items():
        if first == second:
            continue
        rgb1, rgb2 = unpack(first), unpack(second)
        if max(abs(rgb1[0] - rgb2[0]), abs(rgb1[1] - rgb2[1]),
               abs(rgb1[2] - rgb2[2])) < 16:
            continue
        lum1, lum2 = info[first][1], info[second][1]
        ratio = ((max(lum1, lum2) + 0.05)
                 / (min(lum1, lum2) + 0.05))
        edge_ratios[round(ratio * 2) / 2] += count
        edge_total += count
    contrast = 1.0
    if edge_total:
        wanted = max(1, math.ceil(edge_total * 0.90))
        seen = 0
        for ratio in sorted(edge_ratios):
            seen += edge_ratios[ratio]
            if seen >= wanted:
                contrast = ratio
                break
    foreground_background_contrast = 1.0
    if foreground_count:
        wanted = (foreground_count + 1) // 2
        seen = 0
        median_luminance = 0.0
        for bin_value in sorted(foreground_luminance_bins):
            seen += foreground_luminance_bins[bin_value]
            if seen >= wanted:
                median_luminance = bin_value / 1000.0
                break
        bg_luminance = _relative_luminance(background)
        foreground_background_contrast = (
            (max(median_luminance, bg_luminance) + 0.05)
            / (min(median_luminance, bg_luminance) + 0.05))

    # Connected foreground components via row runs + union-find.
    # Only label-sized edge components are clipping candidates;
    # full-width bars, panels and photographic regions are
    # deliberate bleed.
    runs = []          # (y, x0, x1)
    parents = []

    def find(index):
        while parents[index] != index:
            parents[index] = parents[parents[index]]
            index = parents[index]
        return index

    previous = []      # run indexes on the previous row
    for y in range(height):
        row = mask[y * width:(y + 1) * width]
        current = []
        x = 0
        while True:
            start = row.find(1, x)
            if start < 0:
                break
            end = row.find(0, start)
            if end < 0:
                end = width
            index = len(runs)
            runs.append((y, start, end - 1))
            parents.append(index)
            for other in previous:
                _oy, ox0, ox1 = runs[other]
                if ox0 <= end - 1 and start <= ox1:
                    root_a, root_b = find(index), find(other)
                    if root_a != root_b:
                        parents[root_b] = root_a
            current.append(index)
            x = end
        previous = current
    components = {}
    for index, (y, x0, x1) in enumerate(runs):
        root = find(index)
        stats = components.setdefault(
            root, [0, x0, y, x1, y])  # area, minx, miny, maxx, maxy
        stats[0] += x1 - x0 + 1
        stats[1] = min(stats[1], x0)
        stats[2] = min(stats[2], y)
        stats[3] = max(stats[3], x1)
        stats[4] = max(stats[4], y)
    clipped = 0
    clip_candidates = []
    content_bounds = None
    composition_bounds = None
    all_content_bounds = None
    component_label_boxes = []
    min_component = max(4, round(n * 0.00002))
    for root, (area, min_x, min_y, max_x, max_y) in \
            components.items():
        box_w, box_h = max_x - min_x + 1, max_y - min_y + 1
        touches_edge = (min_x == 0 or min_y == 0
                        or max_x == width - 1
                        or max_y == height - 1)
        full_bleed = (box_w >= width * 0.90
                      or box_h >= height * 0.90
                      or area > n * 0.15)
        if touches_edge and not full_bleed \
                and area >= min_component \
                and box_w <= width * 0.35 \
                and box_h <= height * 0.35:
            clip_candidates.append((root, area))
        if area >= min_component:
            # Composition bounds include deliberate full-bleed
            # headers/panels: they occupy the canvas, so the
            # empty band below/above them is still empty. Tiny
            # specks stay excluded so one stray mark cannot
            # "fill" an otherwise empty bottom.
            if composition_bounds is None:
                composition_bounds = [min_x, min_y, max_x, max_y]
            else:
                composition_bounds[0] = min(
                    composition_bounds[0], min_x)
                composition_bounds[1] = min(
                    composition_bounds[1], min_y)
                composition_bounds[2] = max(
                    composition_bounds[2], max_x)
                composition_bounds[3] = max(
                    composition_bounds[3], max_y)
            if all_content_bounds is None:
                all_content_bounds = [min_x, min_y, max_x, max_y]
            else:
                all_content_bounds[0] = min(
                    all_content_bounds[0], min_x)
                all_content_bounds[1] = min(
                    all_content_bounds[1], min_y)
                all_content_bounds[2] = max(
                    all_content_bounds[2], max_x)
                all_content_bounds[3] = max(
                    all_content_bounds[3], max_y)
            if not full_bleed \
                    and box_w <= width * 0.35 \
                    and box_h <= height * 0.35:
                component_label_boxes.append(
                    (min_x, min_y, max_x, max_y, area,
                     area / (box_w * box_h)))
        if not full_bleed and area >= min_component:
            if content_bounds is None:
                content_bounds = [min_x, min_y, max_x, max_y]
            else:
                content_bounds[0] = min(content_bounds[0], min_x)
                content_bounds[1] = min(content_bounds[1], min_y)
                content_bounds[2] = max(content_bounds[2], max_x)
                content_bounds[3] = max(content_bounds[3], max_y)
    # An ambient corner glow / full-bleed gradient also leaves
    # a label-sized component touching the edge: the arbitrary
    # threshold contour where the ramp crosses the foreground
    # diff, not an object cut by the frame (rematch-4 B
    # screenshot: two smooth caps, max diff 38/36 from the
    # background, 20/13 distinct colours, dominant colour
    # 16-21%, zero hard neighbour steps). A clipped label is
    # the opposite shape: high contrast against the background
    # and/or one dominant flat colour (black label bars: diff
    # 255, one colour; a pale solid bar: one colour). Exempt
    # only the smooth low-contrast many-colour ramp; anything
    # else touching the edge still counts as clipped.
    candidate_runs = {}
    if clip_candidates:
        wanted = {root for root, _area in clip_candidates}
        for index, run in enumerate(runs):
            root = find(index)
            if root in wanted:
                candidate_runs.setdefault(root, []).append(run)
    scanned = 0
    for root, area in clip_candidates:
        if scanned + area > 2 * n:
            clipped += 1  # scan budget spent: flag, never exempt
            continue
        scanned += area
        colours = Counter()
        max_diff = 0
        hard_steps = 0
        neighbour_pairs = 0
        for y, x0, x1 in candidate_runs.get(root, []):
            base = y * width
            previous_px = None
            for x in range(x0, x1 + 1):
                px = pixels[base + x]
                colours[px] += 1
                if info[px][0] > max_diff:
                    max_diff = info[px][0]
                if previous_px is not None:
                    neighbour_pairs += 1
                    if px != previous_px:
                        rgb1, rgb2 = unpack(previous_px), \
                            unpack(px)
                        if max(abs(rgb1[0] - rgb2[0]),
                               abs(rgb1[1] - rgb2[1]),
                               abs(rgb1[2] - rgb2[2])) > 8:
                            hard_steps += 1
                previous_px = px
        dominant_share = (max(colours.values()) / area
                          if colours else 1.0)
        ambient_glow = (
            max_diff <= 64
            and len(colours) >= 8
            and dominant_share <= 0.40
            and hard_steps <= 0.02 * max(1, neighbour_pairs))
        if not ambient_glow:
            clipped += 1
    margins = None
    if content_bounds is not None:
        margins = {
            "left": content_bounds[0],
            "top": content_bounds[1],
            "right": width - 1 - content_bounds[2],
            "bottom": height - 1 - content_bounds[3],
        }
    composition_margins = None
    composition_bbox = None
    composition_ratio = {"width": 0.0, "height": 0.0}
    empty_bands = {"left": 1.0, "top": 1.0,
                   "right": 1.0, "bottom": 1.0}
    if composition_bounds is not None:
        bx0, by0, bx1, by1 = composition_bounds
        composition_margins = {
            "left": bx0, "top": by0,
            "right": width - 1 - bx1,
            "bottom": height - 1 - by1,
        }
        composition_bbox = {
            "x": bx0, "y": by0,
            "width": bx1 - bx0 + 1, "height": by1 - by0 + 1}
        composition_ratio = {
            "width": round(composition_bbox["width"] / width, 6),
            "height": round(composition_bbox["height"] / height, 6)}
        empty_bands = {
            "left": round(bx0 / width, 6),
            "top": round(by0 / height, 6),
            "right": round((width - 1 - bx1) / width, 6),
            "bottom": round((height - 1 - by1) / height, 6),
        }
    # Interior panel void: the largest same-colour quiet
    # rectangle inside the composition bbox that is framed by
    # detail on at least three sides (or above+below). This is
    # the fact-panel shape -- heading/text at the top, border
    # around, then a large empty bottom -- which edge empty-band
    # metrics cannot see because other content fills the frame.
    # A solid hero/sky block is not framed this way and does not
    # count; a quiet grid cell's dominant quantized colour covers
    # >=98% of the cell.
    interior_empty_ratio = 0.0
    interior_empty_bbox = None
    if composition_bounds is not None:
        bx0, by0, bx1, by1 = composition_bounds
        bbox_w, bbox_h = bx1 - bx0 + 1, by1 - by0 + 1
        cols = min(48, max(8, bbox_w // 16))
        rows = min(48, max(8, bbox_h // 16))
        x_edges = [bx0 + round(i * bbox_w / cols)
                   for i in range(cols + 1)]
        y_edges = [by0 + round(i * bbox_h / rows)
                   for i in range(rows + 1)]
        grid = []
        for gy in range(rows):
            row_cells = []
            for gx in range(cols):
                cell_counts = Counter()
                for y in range(y_edges[gy], y_edges[gy + 1]):
                    base = y * width
                    for x in range(x_edges[gx], x_edges[gx + 1]):
                        cell_counts[info[pixels[base + x]][2]] += 1
                cell_n = sum(cell_counts.values()) or 1
                key, key_n = max(cell_counts.items(),
                                 key=lambda item: item[1])
                # Ink = content pixels unlike both the cell's
                # dominant colour and the page background: text,
                # borders and neighbouring content frame a panel
                # void, while a hero block's own anti-aliased
                # edge against the background does not.
                ink = 0
                for y in range(y_edges[gy], y_edges[gy + 1]):
                    base = y * width
                    for x in range(x_edges[gx], x_edges[gx + 1]):
                        px = pixels[base + x]
                        if info[px][2] != key and info[px][0] > 32:
                            ink += 1
                row_cells.append((
                    key if key_n / cell_n >= 0.98 else None,
                    ink / cell_n))
            grid.append(row_cells)

        def _detail_fraction(cells):
            cells = list(cells)
            if not cells:
                return 0.0
            return sum(cell[1] >= 0.03 for cell in cells) / len(cells)

        best = None  # (ratio, gx0, gy0, gx1, gy1)
        for top in range(rows):
            active = [True] * cols
            keys = [None] * cols
            for bottom in range(top, rows):
                for gx in range(cols):
                    cell = grid[bottom][gx][0]
                    if cell is None or (keys[gx] is not None
                                        and cell != keys[gx]):
                        active[gx] = False
                    elif keys[gx] is None:
                        keys[gx] = cell
                gx = 0
                while gx < cols:
                    if not active[gx]:
                        gx += 1
                        continue
                    start = gx
                    while gx < cols and active[gx] \
                            and keys[gx] == keys[start]:
                        gx += 1
                    # Maximal same-colour run for this row span;
                    # a sub-span can be framed where the full run
                    # is not, so also try trimming one column
                    # from either side.
                    spans = [(start, gx - 1)]
                    if gx - start > 2:
                        spans += [(start + 1, gx - 1),
                                  (start, gx - 2)]
                    for left, right in spans:
                        rect_w = x_edges[right + 1] - x_edges[left]
                        rect_h = y_edges[bottom + 1] - y_edges[top]
                        if rect_w < bbox_w * 0.12 \
                                or rect_h < bbox_h * 0.12:
                            continue
                        ratio = rect_w * rect_h / (bbox_w * bbox_h)
                        if ratio < 0.02 or (best is not None
                                            and ratio <= best[0]):
                            continue
                        # Maximality: an inset sub-rectangle of a
                        # solid hero/sky block is framed by its
                        # own edge cells; the real panel void
                        # cannot grow in any direction.
                        key = keys[left]
                        # A saturated solid block is a hero/brand
                        # panel by design; an empty panel void is
                        # background-like (neutral panel fill).
                        channels = ((key >> 8) & 15, (key >> 4) & 15,
                                    key & 15)
                        if (max(channels) - min(channels)) * 16 > 48:
                            continue
                        if (top and all(
                                grid[top - 1][gx][0] == key
                                for gx in range(left, right + 1))) \
                                or (bottom + 1 < rows and all(
                                    grid[bottom + 1][gx][0] == key
                                    for gx in range(
                                        left, right + 1))):
                            continue
                        above = _detail_fraction(
                            grid[top - 1][left:right + 1]) \
                            if top else 0.0
                        below = _detail_fraction(
                            grid[bottom + 1][left:right + 1]) \
                            if bottom + 1 < rows else 0.0
                        left_side = _detail_fraction(
                            grid[y][left - 1]
                            for y in range(top, bottom + 1)) \
                            if left else 0.0
                        right_side = _detail_fraction(
                            grid[y][right + 1]
                            for y in range(top, bottom + 1)) \
                            if right + 1 < cols else 0.0
                        framed = sum(
                            side >= 0.2 for side in
                            (above, below, left_side, right_side))
                        if framed >= 3 or (above >= 0.2
                                           and below >= 0.2):
                            best = (ratio, left, top, right, bottom)
        if best is not None:
            ratio, gx0, gy0, gx1, gy1 = best
            interior_empty_ratio = round(ratio, 6)
            interior_empty_bbox = {
                "x": x_edges[gx0], "y": y_edges[gy0],
                "width": x_edges[gx1 + 1] - x_edges[gx0],
                "height": y_edges[gy1 + 1] - y_edges[gy0]}
    # Label-collision proxy (vis2/dec17-3): colour-segmented
    # components, so a white label over a yellow sun/planet is
    # two components whose boxes overlap, not one merged blob.
    # Text-like = label-height components; subject = large
    # non-rectangular component (disc/figure; fill ~1 panels,
    # pills and cards are deliberate label backdrops, excluded).
    # Collisions: label boxes intersecting, or stacked label
    # rows closer than one line height (inner-planet labels
    # crowding each other / the subject). Crowding: label rows
    # touching. Subtitle crossings: label components spanning
    # into the bottom 12% safe zone from above (a caption pill
    # fully inside the zone is the subtitle, not intrusion).
    # Proxy, not OCR: same-colour labels whose strokes merge
    # into one component can hide; warnings say "possible".
    color_runs = []
    color_parents = []

    def color_find(index):
        while color_parents[index] != index:
            color_parents[index] = color_parents[
                color_parents[index]]
            index = color_parents[index]
        return index

    previous = []      # (run index, colour key) previous row
    for y in range(height):
        row = pixels[y * width:(y + 1) * width]
        current = []
        x = 0
        while x < width:
            px = row[x]
            if info[px][0] <= 32:
                x += 1
                continue
            key = info[px][2]
            start = x
            x += 1
            while x < width and info[row[x]][0] > 32 \
                    and info[row[x]][2] == key:
                x += 1
            index = len(color_runs)
            color_runs.append((y, start, x - 1, key))
            color_parents.append(index)
            for other, other_key in previous:
                if other_key != key:
                    continue
                _oy, ox0, ox1, _ok = color_runs[other]
                if ox0 <= x - 1 and start <= ox1:
                    root_a, root_b = color_find(index), \
                        color_find(other)
                    if root_a != root_b:
                        color_parents[root_b] = root_a
            current.append((index, key))
        previous = current
    color_components = {}
    for index, (y, x0, x1, key) in enumerate(color_runs):
        root = color_find(index)
        stats = color_components.setdefault(
            root, [0, x0, y, x1, y, key])
        stats[0] += x1 - x0 + 1
        stats[1] = min(stats[1], x0)
        stats[2] = min(stats[2], y)
        stats[3] = max(stats[3], x1)
        stats[4] = max(stats[4], y)
    # Classify colour components before calling anything a
    # label. Rich UI/chart frames contain many label-sized
    # non-labels: solid bars/discs/pills/panels, axis/grid/
    # orbit/border strokes, and several type sizes. Treating
    # every glyph/disc/bar/arc as a label made clean rich
    # frames fail (rematch B). Glyph-like components are
    # grouped into text lines below; solid discs stay subjects
    # a label can cover, solid bars/pills/panels are deliberate
    # backdrops, and structural strokes are neither.
    label_candidates = []
    subtitle_boxes = []
    subject_boxes = []
    min_label_area = max(6, round(n * 0.00001))
    for root, (area, min_x, min_y, max_x, max_y, _key) in \
            color_components.items():
        box_w, box_h = max_x - min_x + 1, max_y - min_y + 1
        fill = area / (box_w * box_h)
        aspect = box_w / box_h
        structural = (
            (fill < 0.16 and box_w >= width * 0.05
             and box_h >= height * 0.02)
            or (fill < 0.16 and box_w >= width * 0.01
                and box_h >= height * 0.04)
            or (max(aspect, 1 / aspect) >= 10
                and min(box_w, box_h) <= max(6, height * 0.01)))
        if fill > 0.78 and (
                (aspect < 0.55
                 and box_w <= max(12, width * 0.01))
                or (box_h <= 8 and aspect <= 4)):
            # A narrow solid stem/dash is a glyph stroke
            # (I, l, 1, hyphen), not a bar/disc/pill.
            if not structural and area >= min_label_area \
                    and 3 <= box_h <= max(14, height * 0.09):
                label_candidates.append(
                    (min_x, min_y, max_x, max_y, fill, root))
        elif fill > 0.78:
            # Solid shape, not glyph strokes. A disc/figure is
            # a subject; a bar/pill/panel is a backdrop. A wide
            # solid block can still intrude on the subtitle
            # zone, so keep it for that bound only.
            if 0.55 <= aspect <= 1.8 and box_w >= 10 \
                    and box_h >= 10 and not structural:
                subject_boxes.append(
                    (min_x, min_y, max_x, max_y))
            if box_w >= width * 0.12 \
                    and box_h <= max(14, height * 0.09):
                subtitle_boxes.append(
                    (min_x, min_y, max_x, max_y))
        elif not structural and area >= min_label_area \
                and 3 <= box_h <= max(14, height * 0.09) \
                and 3 <= box_w <= width * 0.5 \
                and aspect <= 7 and fill >= 0.08:
            label_candidates.append(
                (min_x, min_y, max_x, max_y, fill, root))
        if area >= n * 0.004 \
                and box_w >= width * 0.05 \
                and box_h >= height * 0.05 \
                and box_w < width * 0.9 \
                and box_h < height * 0.9 \
                and 0.30 <= fill <= 0.92:
            subject_boxes.append((min_x, min_y, max_x, max_y))
    # A label drawn across a subject splits it into same-colour
    # pieces whose own boxes no longer overlap the label; cluster
    # large same-colour pieces separated by a label-height gap
    # back into the subject they came from.
    large_by_key = {}
    for area, min_x, min_y, max_x, max_y, key in \
            color_components.values():
        if area >= n * 0.002 and max_x - min_x + 1 >= width * 0.05 \
                and max_y - min_y + 1 >= height * 0.05:
            large_by_key.setdefault(key, []).append(
                [area, min_x, min_y, max_x, max_y])
    for pieces in large_by_key.values():
        if len(pieces) < 2:
            continue
        pieces.sort(key=lambda s: (s[2], s[1]))
        cluster = pieces[0][:]
        for piece in pieces[1:] + [None]:
            gap = None if piece is None else piece[2] - cluster[4] - 1
            x_overlap = None if piece is None else (
                min(cluster[3], piece[3])
                - max(cluster[1], piece[1]) + 1)
            if piece is not None and gap is not None \
                    and 0 <= gap <= height * 0.12 \
                    and x_overlap >= 0.5 * min(
                        cluster[3] - cluster[1] + 1,
                        piece[3] - piece[1] + 1):
                cluster[0] += piece[0]
                cluster[1] = min(cluster[1], piece[1])
                cluster[2] = min(cluster[2], piece[2])
                cluster[3] = max(cluster[3], piece[3])
                cluster[4] = max(cluster[4], piece[4])
                continue
            box_w = cluster[3] - cluster[1] + 1
            box_h = cluster[4] - cluster[2] + 1
            fill = cluster[0] / (box_w * box_h)
            if box_w < width * 0.9 and box_h < height * 0.9 \
                    and 0.30 <= fill <= 0.92:
                subject_boxes.append(
                    (cluster[1], cluster[2], cluster[3], cluster[4]))
            if piece is not None:
                cluster = piece[:]
    # Merge glyph fragments before comparing boxes. Colour
    # quantization splits anti-aliased glyphs into nested core/
    # edge pieces, and punctuation/descenders into stacked
    # pieces; those fragments are one glyph, not colliding
    # labels. Nested pieces merge, as do small stacked pieces
    # (dot over stem) well under the typical glyph height.
    # Full-height stacked rows do not merge: they are the
    # crowded/overlapping labels this bound exists to catch.
    fragment_boxes = sorted(
        (a[0], a[1], a[2], a[3]) for a in label_candidates)
    if fragment_boxes:
        heights = sorted(a[3] - a[1] + 1 for a in fragment_boxes)
        median_glyph_h = heights[len(heights) // 2]
        for _pass in range(4):
            merged_any = False
            used = [False] * len(fragment_boxes)
            next_boxes = []
            for i, a in enumerate(fragment_boxes):
                if used[i]:
                    continue
                box = list(a)
                for j in range(i + 1, len(fragment_boxes)):
                    if used[j]:
                        continue
                    b = fragment_boxes[j]
                    if b[0] > box[2] + 3:
                        break
                    x_overlap = min(box[2], b[2]) \
                        - max(box[0], b[0]) + 1
                    y_overlap = min(box[3], b[3]) \
                        - max(box[1], b[1]) + 1
                    a_area = (box[2] - box[0] + 1) \
                        * (box[3] - box[1] + 1)
                    b_area = (b[2] - b[0] + 1) * (b[3] - b[1] + 1)
                    nested = x_overlap > 0 and y_overlap > 0 \
                        and x_overlap * y_overlap \
                        >= 0.5 * min(a_area, b_area)
                    y_gap = max(b[1] - box[3] - 1,
                                box[1] - b[3] - 1)
                    punctuation = (
                        0 <= y_gap <= max(3, 0.25 * max(
                            box[3] - box[1] + 1,
                            b[3] - b[1] + 1))
                        and x_overlap >= 0.7 * min(
                            box[2] - box[0] + 1, b[2] - b[0] + 1)
                        and min(box[3] - box[1] + 1,
                                b[3] - b[1] + 1)
                        < 0.4 * max(box[3] - box[1] + 1,
                                    b[3] - b[1] + 1))
                    stacked_fragments = punctuation or (
                        0 <= y_gap <= 3
                        and x_overlap >= 0.7 * min(
                            box[2] - box[0] + 1, b[2] - b[0] + 1)
                        and box[3] - box[1] + 1
                        < 0.65 * median_glyph_h
                        and b[3] - b[1] + 1
                        < 0.65 * median_glyph_h
                        and max(box[3], b[3])
                        - min(box[1], b[1]) + 1
                        <= 1.7 * median_glyph_h)
                    if nested or stacked_fragments:
                        used[j] = True
                        merged_any = True
                        box[0] = min(box[0], b[0])
                        box[1] = min(box[1], b[1])
                        box[2] = max(box[2], b[2])
                        box[3] = max(box[3], b[3])
                next_boxes.append(tuple(box))
            fragment_boxes = sorted(next_boxes)
            if not merged_any:
                break
    label_boxes = fragment_boxes
    # Merged rows: a wide glyph-stroke component much taller
    # than the typical glyph AND with two dense horizontal
    # bands (two text rows fused). Height alone is hierarchy
    # (headings over body text), not merging; solid bars and
    # discs were classified out above.
    merged_labels = 0
    if len(label_candidates) >= 4:
        heights = sorted(
            a[3] - a[1] + 1 for a in label_candidates)
        median_h = heights[len(heights) // 2]
        wide_tall = [
            a for a in label_candidates
            if a[3] - a[1] + 1 >= 1.7 * median_h
            and a[2] - a[0] + 1 >= 3 * (a[3] - a[1] + 1)]
        if wide_tall:
            wanted = {a[5] for a in wide_tall}
            profiles = {root: {} for root in wanted}
            for index, (y, x0, x1, _key) in enumerate(color_runs):
                root = color_find(index)
                if root in profiles:
                    profiles[root][y] = profiles[root].get(y, 0) \
                        + x1 - x0 + 1
            for cand in wide_tall:
                profile = profiles.get(cand[5], {})
                rows = [profile.get(y, 0) / (cand[2] - cand[0] + 1)
                        for y in range(cand[1], cand[3] + 1)]
                smooth = [
                    sum(rows[max(0, i - 1):i + 2])
                    / len(rows[max(0, i - 1):i + 2])
                    for i in range(len(rows))]
                peak = max(smooth, default=0)
                if peak < 0.25:
                    continue
                bands = []
                in_band = False
                for i, value in enumerate(smooth):
                    if value >= 0.55 * peak and not in_band:
                        bands.append(i)
                        in_band = True
                    elif value < 0.40 * peak:
                        in_band = False
                if len(bands) >= 2 and \
                        bands[1] - bands[0] >= 0.8 * median_h:
                    merged_labels += 1
    collision_pairs = 0
    crowding_pairs = 0
    # Cap the pair scan: a dense photo can yield thousands of
    # label-sized specks; the sorted-x break keeps ordinary
    # screenshots near-linear, the cap keeps the worst case
    # bounded (counts then understate, never invent).
    scan_boxes = label_boxes[:1500]
    for i, a in enumerate(scan_boxes):
        a_w, a_h = a[2] - a[0] + 1, a[3] - a[1] + 1
        a_cy = (a[1] + a[3]) / 2
        for b in scan_boxes[i + 1:]:
            if b[0] > a[2] + 3:
                break
            b_w, b_h = b[2] - b[0] + 1, b[3] - b[1] + 1
            x_overlap = min(a[2], b[2]) - max(a[0], b[0]) + 1
            y_overlap = min(a[3], b[3]) - max(a[1], b[1]) + 1
            avg_h = (a_h + b_h) / 2
            cy_diff = abs(a_cy - (b[1] + b[3]) / 2)
            if x_overlap > 0 and y_overlap > 0 and (
                    x_overlap * y_overlap
                    >= 0.35 * min(a_w * a_h, b_w * b_h)
                    or (x_overlap >= max(4, 0.25 * min(a_w, b_w))
                        and y_overlap >= 0.22 * min(a_h, b_h)
                        and cy_diff >= 0.35 * avg_h)):
                collision_pairs += 1
            elif x_overlap >= 0.5 * min(a_w, b_w) and \
                    0 < max(a[1], b[1]) - min(a[3], b[3]) - 1 \
                    <= max(3, 0.28 * avg_h):
                crowding_pairs += 1
            elif y_overlap >= 0.5 * min(a_h, b_h) and \
                    0 < b[0] - a[2] - 1 <= 3 \
                    and cy_diff > 0.55 * avg_h:
                crowding_pairs += 1
    subject_overlaps = 0
    for a in scan_boxes:
        a_area = (a[2] - a[0] + 1) * (a[3] - a[1] + 1)
        for s in subject_boxes:
            # Text fully inside a small disc is an avatar/
            # badge initial, deliberate containment, not a
            # label covering a figure.
            if s[2] - s[0] + 1 <= width * 0.12 \
                    and s[3] - s[1] + 1 <= height * 0.12 \
                    and s[0] <= a[0] and a[2] <= s[2] \
                    and s[1] <= a[1] and a[3] <= s[3]:
                continue
            x_overlap = min(a[2], s[2]) - max(a[0], s[0]) + 1
            y_overlap = min(a[3], s[3]) - max(a[1], s[1]) + 1
            if x_overlap > 0 and y_overlap > 0 and \
                    x_overlap * y_overlap >= 0.30 * a_area:
                subject_overlaps += 1
                break
    zone_top = int(height * 0.88)
    # A crossing must materially enter the band, not dip a
    # bottom edge a few pixels past its top: caption text sits
    # inside the band, so a component ending in its top sliver
    # cannot collide with it. Rematch-4 B screenshot: the quiz
    # answer-button row ends 3px into the zone at judged size
    # (20px above, 3px in, box height 23) and false-flagged as
    # five crossings; the webpage footer below it sits fully
    # inside the zone and was never counted. A label actually
    # colliding with the subtitle band reaches well into it
    # (calibration block: 15px in at judged size, ~40% of its
    # height), so require both an absolute depth and a real
    # share of the component's height inside the zone.
    min_zone_depth = max(4, round(height * 0.01))
    subtitle_crossings = sum(
        1 for a in scan_boxes + subtitle_boxes
        if a[1] < zone_top <= a[3]
        and a[3] - zone_top + 1 >= min_zone_depth
        and a[3] - zone_top + 1 >= 0.25 * (a[3] - a[1] + 1))
    if all_content_bounds is None:
        content_span = [0.0, 0.0]
        content_bbox_fraction = 0.0
    else:
        span_w = all_content_bounds[2] - all_content_bounds[0] + 1
        span_h = all_content_bounds[3] - all_content_bounds[1] + 1
        content_span = [round(span_w / width, 6),
                        round(span_h / height, 6)]
        content_bbox_fraction = round(
            span_w * span_h / n, 6)
    # Labels can collide visually while their pixels stay one
    # pixel apart: connected components then look innocent, but
    # their bounding boxes overlap. Count label LINE boxes
    # (glyphs already grouped, so ordinary letter spacing does
    # not warn) plus large non-solid components, whose boxes
    # overlap or nearly touch (<=2px gap on both axes).
    bbox_boxes = list(scan_boxes)
    for min_x, min_y, max_x, max_y, _area, fill in \
            component_label_boxes:
        box_w, box_h = max_x - min_x + 1, max_y - min_y + 1
        structural = fill < 0.16 and box_w >= width * 0.05 \
            and box_h >= height * 0.02
        if fill <= 0.78 and not structural \
                and box_h > height * 0.09:
            bbox_boxes.append((min_x, min_y, max_x, max_y))
    bbox_boxes.sort(
        key=lambda b: (b[2] - b[0] + 1) * (b[3] - b[1] + 1),
        reverse=True)
    near_touching = 0
    overlapping_boxes = 0
    for i, a in enumerate(bbox_boxes[:240]):
        for b in bbox_boxes[i + 1:240]:
            gap_x = max(b[0] - a[2] - 1, a[0] - b[2] - 1)
            gap_y = max(b[1] - a[3] - 1, a[1] - b[3] - 1)
            same_line = gap_x <= 2 and gap_y < 0 and min(
                a[3] - a[1] + 1, b[3] - b[1] + 1) <= max(
                    14, height * 0.09) and abs(
                (a[1] + a[3]) - (b[1] + b[3])) <= 0.7 * min(
                    a[3] - a[1] + 1, b[3] - b[1] + 1)
            # A label sitting just under/beside its figure is
            # deliberate adjacency, not crowding.
            figure_label = gap_x >= -2 and gap_y >= -2 and any(
                0.65 <= (s[2] - s[0] + 1) / (s[3] - s[1] + 1)
                <= 1.5 and s[2] - s[0] + 1 >= 16
                and s[3] - s[1] + 1 >= 16
                and (o[1] + o[3]) > (s[1] + s[3])
                for s, o in ((a, b), (b, a)))
            if gap_x <= 2 and gap_y <= 2 and not same_line \
                    and not figure_label:
                near_touching += 1
                if gap_x < 0 and gap_y < 0 and \
                        -gap_x * -gap_y >= 0.15 * min(
                            (a[2] - a[0] + 1) * (a[3] - a[1] + 1),
                            (b[2] - b[0] + 1)
                            * (b[3] - b[1] + 1)):
                    overlapping_boxes += 1
    # Aesthetic richness proxies (beauty/dec18-2). Deterministic
    # palette/subject/composition/hierarchy/texture signals, not a
    # taste verdict: hue-family entropy + template harmony
    # (analogous/complementary/split/triadic/tetradic, normalized
    # so uniform-random hues score near zero), largest-component
    # subject coverage, foreground mass balance around centre /
    # rule-of-thirds points, significant separated colour layers,
    # and smooth-gradient neighbour transitions. Noise can have
    # many colours but poor harmony and few smooth transitions;
    # a flat one-colour subject has harmony but no richness.
    hue_weights = [0.0] * 12
    saturated_weight = 0.0
    saturated_count = 0
    for px, count in counts.items():
        r, g, b = unpack(px)
        hi, lo = max(r, g, b), min(r, g, b)
        if hi < 32 or hi == lo:
            continue
        saturation = (hi - lo) / hi
        if saturation < 0.18:
            continue
        if hi == r:
            hue = ((g - b) / (hi - lo)) % 6
        elif hi == g:
            hue = (b - r) / (hi - lo) + 2
        else:
            hue = (r - g) / (hi - lo) + 4
        hue *= 60.0
        weight = count * saturation * (hi / 255.0)
        # Split between adjacent 30-degree families so a hue on
        # a boundary is not arbitrarily one family or the other.
        position = hue / 30.0
        base = int(position) % 12
        frac = position - int(position)
        hue_weights[base] += weight * (1.0 - frac)
        hue_weights[(base + 1) % 12] += weight * frac
        saturated_weight += weight
        saturated_count += count
    if saturated_weight:
        hue_shares = [w / saturated_weight for w in hue_weights]
        hue_entropy = -sum(s * math.log(s) for s in hue_shares if s)
        # Discount by saturated area: codec chroma bleed around
        # a grey subject must not farm a multi-hue palette.
        presence = min(1.0, saturated_count / max(1, n) / 0.02)
        palette_hue_families = min(
            12.0, 1.0 + (math.exp(hue_entropy) - 1.0) * presence)
        templates = ((0,), (0, 180), (0, 150, 210),
                     (0, 120, 240), (0, 90, 180, 270))
        best_harmony = 0.0
        for template in templates:
            uniform = 0.0
            for centre in template:
                # Mean triangular +-60-degree kernel over a uniform
                # hue circle: area 120/360 * average height 0.5.
                uniform += 120.0 / 360.0 * 0.5
            for rotation in range(0, 360, 5):
                fit = 0.0
                for family, share in enumerate(hue_shares):
                    if not share:
                        continue
                    hue = family * 30.0 + 15.0
                    kernel = max(
                        0.0,
                        1.0 - min(
                            abs((hue - rotation - centre + 180)
                                % 360 - 180)
                            for centre in template) / 60.0)
                    fit += share * kernel
                if uniform < 1.0:
                    best_harmony = max(
                        best_harmony,
                        (fit - uniform) / (1.0 - uniform))
        palette_harmony = max(0.0, min(1.0, best_harmony))
    else:
        palette_hue_families = 0.0
        palette_harmony = 0.0
    subject_coverage = 0.0
    if components:
        subject_coverage = max(
            stats[0] for stats in components.values()) / n
    # Foreground mass balance: centroid near centre or a thirds
    # intersection, plus quadrant mass spread. A centred subject
    # and a thirds-placed subject both score well; mass dumped
    # in one corner does not.
    quadrant_mass = [0, 0, 0, 0]
    mass_x = mass_y = mass_total = 0
    half_w, half_h = width / 2.0, height / 2.0
    for y in range(height):
        row = mask[y * width:(y + 1) * width]
        left = sum(row[:int(half_w)])
        right = sum(row[int(half_w):])
        quadrant = 0 if y < half_h else 2
        quadrant_mass[quadrant] += left
        quadrant_mass[quadrant + 1] += right
        row_mass = left + right
        mass_total += row_mass
        mass_y += y * row_mass
        # Weighted x from run starts is overkill; use quadrant
        # centres plus exact row mass for the centroid proxy.
        mass_x += left * (half_w / 2.0) + right * (
            half_w + (width - half_w) / 2.0)
    if mass_total:
        centroid = (mass_x / mass_total / max(1, width - 1),
                    mass_y / mass_total / max(1, height - 1))
        anchors = ((0.5, 0.5), (1 / 3, 1 / 3), (2 / 3, 1 / 3),
                   (1 / 3, 2 / 3), (2 / 3, 2 / 3))
        distance = min(math.hypot(centroid[0] - ax,
                                  centroid[1] - ay)
                       for ax, ay in anchors)
        centroid_score = max(0.0, 1.0 - distance / 0.45)
        shares = [q / mass_total for q in quadrant_mass]
        quadrant_entropy = -sum(s * math.log(s)
                                for s in shares if s)
        quadrant_score = quadrant_entropy / math.log(4) \
            if quadrant_entropy else 0.0
        composition_balance = (0.55 * centroid_score
                               + 0.45 * quadrant_score)
    else:
        composition_balance = 0.0
    # Hierarchy layers: significant colours separated enough to
    # read as distinct visual layers (background, panel, subject,
    # accent, text...), greedy by area, capped at eight so noise
    # cannot farm the count.
    layer_representatives = []
    for key, count in sorted(quantized.items(),
                             key=lambda item: -item[1]):
        if count < n * 0.003:
            continue
        total = sums[key]
        rgb = tuple(total[ch] / count for ch in range(3))
        if all(max(abs(rgb[ch] - other[ch]) for ch in range(3))
               > 40 for other in layer_representatives):
            layer_representatives.append(rgb)
            if len(layer_representatives) >= 8:
                break
    hierarchy_layers = len(layer_representatives)
    # Smooth gradient/texture transitions as a share of all
    # neighbour pairs. Flat shapes score near zero, a real
    # gradient sky/shading scores high, random noise mostly
    # jumps too far to count as smooth.
    smooth_pairs = hard_pairs = total_pairs = 0
    for y in range(height):
        row = pixels[y * width:(y + 1) * width]
        for first, second in zip(row, row[1:]):
            total_pairs += 1
            if first == second:
                continue
            rgb1, rgb2 = unpack(first), unpack(second)
            diff = max(abs(rgb1[ch] - rgb2[ch]) for ch in range(3))
            if 1 <= diff <= 28:
                smooth_pairs += 1
            elif diff > 64:
                hard_pairs += 1
    for x in range(width):
        column = pixels[x::width]
        for first, second in zip(column, column[1:]):
            total_pairs += 1
            if first == second:
                continue
            rgb1, rgb2 = unpack(first), unpack(second)
            diff = max(abs(rgb1[ch] - rgb2[ch]) for ch in range(3))
            if 1 <= diff <= 28:
                smooth_pairs += 1
            elif diff > 64:
                hard_pairs += 1
    gradient_texture = smooth_pairs / total_pairs if total_pairs else 0.0
    aesthetic_score = 100.0 * (
        0.20 * min(1.0, palette_hue_families / 4.0)
        # Harmony of a single hue and balance of a tiny subject
        # are vacuous; scale both by presence.
        + 0.20 * palette_harmony
        * min(1.0, palette_hue_families / 3.0)
        + 0.15 * min(1.0, subject_coverage / 0.18)
        + 0.15 * composition_balance
        * min(1.0, subject_coverage / 0.05)
        + 0.15 * min(1.0, hierarchy_layers / 5.0)
        + 0.15 * min(1.0, gradient_texture / 0.25))
    if palette_hue_families >= 4:
        # Many hues only help when they form a scheme; random
        # saturated hues are garish, not rich.
        aesthetic_score *= 0.45 + 0.55 * palette_harmony
    if hard_pairs and smooth_pairs:
        # Noise/garish texture: hard jumps dominate smooth ones.
        aesthetic_score *= 0.55 + 0.45 * min(
            1.0, smooth_pairs / max(1, hard_pairs))
    elif hard_pairs and not smooth_pairs:
        aesthetic_score *= 0.85
    edge_fraction = {
        "left": round(sum(mask[y * width] for y in range(height))
                      / max(1, height), 6),
        "right": round(sum(mask[y * width + width - 1]
                           for y in range(height))
                       / max(1, height), 6),
        "top": round(sum(mask[:width]) / max(1, width), 6),
        "bottom": round(sum(mask[(height - 1) * width:])
                        / max(1, width), 6),
    }
    blank_ratio = blank_like / n
    warnings = []
    if not foreground_count:
        warnings.append("image is blank or flat")
    if clipped:
        warnings.append(
            f"{clipped} label-sized foreground component(s) touch "
            "the image edge (possible clipped label/content)")
    if foreground_count / n > 0.001 and contrast < 3.0:
        warnings.append(
            f"local edge contrast is low ({contrast:.2f}:1)")
    if blank_ratio > 0.92 and foreground_count:
        warnings.append(
            f"blank/background region is {blank_ratio:.1%} of "
            "the image")
    if merged_labels:
        warnings.append(
            f"{merged_labels} merged label component(s) much "
            "taller than the typical label (overlapping label "
            "rows may have merged)")
    if collision_pairs or subject_overlaps:
        warnings.append(
            f"{collision_pairs} possible label-collision "
            f"pair(s) and {subject_overlaps} label component(s) "
            "overlapping a subject/figure (labels may cover "
            "each other or the subject)")
    if crowding_pairs:
        warnings.append(
            f"{crowding_pairs} crowded label pair(s) touching "
            "or nearly touching (label rows too close)")
    if subtitle_crossings:
        warnings.append(
            f"{subtitle_crossings} label component(s) cross "
            "into the bottom subtitle safe zone")
    if margins is not None and min(margins.values()) == 0 \
            and not clipped:
        warnings.append("foreground content reaches the image edge")
    for side, ratio in empty_bands.items():
        if foreground_count and ratio > 0.30:
            warnings.append(
                f"empty {side} band is {ratio:.1%} of the "
                f"{'height' if side in ('top', 'bottom') else 'width'} "
                "(content does not fill the frame; fit the "
                "viewport/crop to the content or claim "
                f"max_empty_{side}_ratio)")
    if foreground_count and (
            content_span[0] < 0.50 or content_span[1] < 0.50):
        # Empty padding inflates canvas dimensions without
        # adding picture: a 800x1000 shot whose content occupies
        # the top fifth is not 1000px of evidence.
        warnings.append(
            "foreground content spans only "
            f"{content_span[0]:.0%}x{content_span[1]:.0%} of "
            "the canvas (empty padding may be inflating the "
            "image size)")
    if interior_empty_ratio > 0.10:
        warnings.append(
            "largest interior empty panel region is "
            f"{interior_empty_ratio:.1%} of the content "
            "bounding box (a framed panel/section is mostly "
            "empty inside the composition; fill it, shrink "
            "the panel, or claim "
            "max_interior_empty_region_ratio)")
    if overlapping_boxes:
        warnings.append(
            f"{overlapping_boxes} label-sized component "
            "bounding-box pair(s) overlap (labels/content may "
            "collide even though their pixels do not touch)")
    elif near_touching:
        warnings.append(
            f"{near_touching} label-sized component pair(s) "
            "nearly touch (<=2px apart; crowded labels/content)")
    if foreground_count:
        if palette_hue_families < 1.6 and effective_colors < 6 \
                and hierarchy_layers < 3:
            warnings.append(
                "palette looks plain/flat "
                f"({palette_hue_families:.1f} hue families, "
                f"{hierarchy_layers} visual layers); add a "
                "deliberate accent palette or claim "
                "min_palette_hues/min_hierarchy_layers")
        if palette_hue_families >= 4 and palette_harmony < 0.30:
            warnings.append(
                "palette hues look garish/clashing "
                f"({palette_hue_families:.1f} hue families, "
                f"harmony {palette_harmony:.2f}); choose an "
                "analogous/complementary/triadic scheme or claim "
                "min_palette_harmony")
        if subject_coverage < 0.005 and foreground_count / n < 0.03:
            warnings.append(
                f"subject coverage is tiny "
                f"({subject_coverage:.1%} largest component); "
                "make the subject read at final size or claim "
                "min_subject_coverage")
        if composition_balance < 0.40:
            warnings.append(
                "composition mass looks unbalanced "
                f"(balance {composition_balance:.2f}); place "
                "mass near centre/rule-of-thirds or claim "
                "min_composition_balance")
        if hierarchy_layers < 2:
            warnings.append(
                "visual hierarchy looks flat "
                f"({hierarchy_layers} significant layer(s)); "
                "separate background/panel/subject/accent or "
                "claim min_hierarchy_layers")
        if gradient_texture < 0.005 and hierarchy_layers < 3 \
                and effective_colors < 8:
            warnings.append(
                "little gradient/texture presence "
                f"({gradient_texture:.1%} smooth transitions) "
                "with a plain palette; add shading/texture or "
                "claim min_gradient_texture")
    return {
        "dominant_background_rgb": list(background),
        "dominant_background_fraction": round(dominant_count / n, 6),
        "blank_region_ratio": round(blank_ratio, 6),
        "blank_grid_ratio": round(blank_cells / 64, 6),
        "foreground_fraction": round(foreground_count / n, 6),
        "unique_quantized_colors": len(quantized),
        "color_diversity": round(effective_colors, 3),
        "contrast_ratio": round(contrast, 3),
        "foreground_background_contrast": round(
            foreground_background_contrast, 3),
        "edge_clipping_components": clipped,
        "label_components": len(label_candidates),
        "label_collision_pairs": collision_pairs,
        "label_subject_overlaps": subject_overlaps,
        "label_crowding_pairs": crowding_pairs,
        "label_merged_components": merged_labels,
        "subtitle_zone_crossings": subtitle_crossings,
        "edge_foreground_fraction": edge_fraction,
        "content_margins_px": margins,
        "content_margin_px": (min(margins.values())
                              if margins is not None else None),
        "composition_bbox_px": composition_bbox,
        "composition_bbox_ratio": composition_ratio,
        "composition_margins_px": composition_margins,
        "empty_band_ratios": empty_bands,
        "interior_empty_region_ratio": interior_empty_ratio,
        "interior_empty_region_bbox_px": interior_empty_bbox,
        "content_span_fraction": content_span,
        "content_bbox_fraction": content_bbox_fraction,
        "near_touching_component_pairs": near_touching,
        "overlapping_bbox_component_pairs": overlapping_boxes,
        "palette_hue_families": round(palette_hue_families, 3),
        "palette_harmony": round(palette_harmony, 3),
        "subject_coverage_ratio": round(subject_coverage, 6),
        "composition_balance": round(composition_balance, 3),
        "hierarchy_layers": hierarchy_layers,
        "gradient_texture_ratio": round(gradient_texture, 6),
        "aesthetic_richness_score": round(aesthetic_score, 1),
        "warnings": warnings,
    }


_SMPTE_BARS = ((192, 192, 192), (192, 192, 0), (0, 192, 192),
               (0, 192, 0), (192, 0, 192), (192, 0, 0),
               (0, 0, 192))


def _row_segments(width, height, rgba, horizontal=True):
    """Quantized colour runs along three scan lines.

    Returns a list of segment lists [(colour, width_fraction)],
    short runs (<1.5% -- JPEG edge bleed) merged away. Used to
    recognise full-frame test patterns (SMPTE bars, checkerboard)
    that clear every blank gate while picturing nothing."""
    lines = []
    length = width if horizontal else height
    if length < 32:
        return lines
    for frac in (0.2, 0.5, 0.8):
        fixed = min((height if horizontal else width) - 1,
                    int((height if horizontal else width) * frac))
        runs = []
        for pos in range(length):
            x, y = (pos, fixed) if horizontal else (fixed, pos)
            i = (y * width + x) * 4
            a = rgba[i + 3]
            colour = tuple(
                (rgba[i + ch] * a // 255 + (255 - a)) >> 5
                for ch in range(3))
            if runs and runs[-1][0] == colour:
                runs[-1][1] += 1
            else:
                runs.append([colour, 1])
        merged = []
        for pos, (colour, run) in enumerate(runs):
            # Short-run merging is for JPEG edge bleed between
            # two segments of one colour; merging every short
            # run cascades a fine checkerboard (every run short)
            # into a single segment.
            bleed = merged and run < length * 0.015 \
                and pos + 1 < len(runs) \
                and runs[pos + 1][0] == merged[-1][0]
            if bleed or (merged and merged[-1][0] == colour):
                merged[-1][1] += run
            else:
                merged.append([colour, run])
        lines.append([(colour, run / length)
                      for colour, run in merged])
    return lines


def _binary_segments(width, height, rgba, horizontal=True):
    """Dark/light runs along three scan lines, thresholded at
    the line's own luma midpoint (alpha composited on white)."""
    lines = []
    length = width if horizontal else height
    if length < 32:
        return lines
    for frac in (0.2, 0.5, 0.8):
        fixed = min((height if horizontal else width) - 1,
                    int((height if horizontal else width) * frac))
        lumas = []
        for pos in range(length):
            x, y = (pos, fixed) if horizontal else (fixed, pos)
            i = (y * width + x) * 4
            a = rgba[i + 3]
            lumas.append(((rgba[i] * 299 + rgba[i + 1] * 587
                           + rgba[i + 2] * 114) // 1000)
                         * a // 255 + (255 - a))
        ordered = sorted(lumas)
        threshold = (ordered[len(ordered) // 10]
                     + ordered[9 * len(ordered) // 10]) / 2
        runs = []
        for value in lumas:
            bit = value > threshold
            if runs and runs[-1][0] == bit:
                runs[-1][1] += 1
            else:
                runs.append([bit, 1])
        lines.append([(bit, run / length) for bit, run in runs])
    return lines


def _frame_pattern_kind(width, height, rgba, counts, stdev):
    """'noise' / 'smpte-bars' / 'checkerboard' or None.

    A pretty stock picture is not deterministically separable
    from the claimed picture, but a test pattern is: random
    noise, SMPTE colour bars and a full-frame checkerboard all
    passed not_blank with high stdev while picturing nothing.
    Noise: neighbouring pixels uncorrelated in both axes and no
    dominant colour (grass/text/photos correlate along their
    strokes; a starfield has a dominant background). Bars: the
    canonical saturated sequence as full-height segments.
    Checkerboard: uniform alternating two-colour runs on both
    axes (a striped chart/shirt alternates on one axis only)."""
    n = width * height
    if n < 4096 or stdev < 10 or counts is None:
        return None
    # SMPTE / EBU bars, either orientation.
    for horizontal in (True, False):
        for segments in _row_segments(width, height, rgba,
                                      horizontal):
            wide = [(c, f) for c, f in segments if f >= 0.03]
            if len(wide) < 6 or sum(f for _, f in wide) < 0.9:
                continue
            matched = []
            for colour, _f in wide:
                rgb = tuple(v * 32 + 16 for v in colour)
                best = min(
                    range(len(_SMPTE_BARS)),
                    key=lambda k: sum(
                        (rgb[ch] - _SMPTE_BARS[k][ch]) ** 2
                        for ch in range(3)))
                dist = sum((rgb[ch] - _SMPTE_BARS[best][ch]) ** 2
                           for ch in range(3))
                matched.append(best if dist < 90 ** 2 else None)
            run = best_run = 0
            prev = None
            for idx in matched:
                run = run + 1 if idx is not None \
                    and prev is not None and idx == prev + 1 \
                    else (1 if idx is not None else 0)
                prev = idx
                best_run = max(best_run, run)
            if best_run >= 6:
                return "smpte-bars"
    # Checkerboard: uniform alternating runs on both axes.
    # Binarized scanlines: area-averaged downscaling greys the
    # edges of a fine checkerboard into intermediate segments
    # that defeat exact-colour run detection.
    checker_axes = 0
    for horizontal in (True, False):
        for segments in _binary_segments(width, height, rgba,
                                         horizontal):
            wide = [(c, f) for c, f in segments if f >= 0.004]
            if len(wide) < 8 or sum(f for _, f in wide) < 0.9:
                continue
            colours = {c for c, _ in wide}
            # First/last runs are clipped by the frame edge and
            # say nothing about cell uniformity.
            widths = [f for _, f in wide[1:-1]] or \
                [f for _, f in wide]
            mean_w = sum(widths) / len(widths)
            alternating = all(
                wide[i][0] != wide[i + 1][0]
                for i in range(len(wide) - 1))
            if len(colours) == 2 and alternating and mean_w \
                    and max(widths) <= mean_w * 1.6 \
                    and min(widths) >= mean_w * 0.5:
                checker_axes += 1
                break
    if checker_axes == 2:
        return "checkerboard"
    # Noise: lag-1 autocorrelation near zero (or negative, a
    # 1px checkerboard/dither) in both axes, no dominant colour.
    top2 = sum(v for _, v in counts.most_common(2)) / n
    luma = [0] * n
    for i in range(n):
        j = i * 4
        a = rgba[j + 3]
        luma[i] = ((rgba[j] * 299 + rgba[j + 1] * 587
                    + rgba[j + 2] * 114) // 1000) * a // 255 \
            + (255 - a)
    mean = sum(luma) / n
    var = sum((v - mean) ** 2 for v in luma) / n
    if var <= 0:
        return None

    def autocorr(dx, dy):
        total = count = 0
        for y in range(0, height - dy, 2):
            row = y * width
            for x in range(width - dx):
                total += (luma[row + x] - mean) * (
                    luma[row + dy * width + x + dx] - mean)
                count += 1
        return total / count / var if count else 1.0

    acx, acy = autocorr(1, 0), autocorr(0, 1)
    if acx < -0.3 and acy < -0.3:
        return "checkerboard"
    if acx < 0.3 and acy < 0.3 and top2 < 0.1:
        return "noise"
    return None


def _combined_frame_metrics(width, height, rgba, visual_qa=False):
    """frame_metrics + content metrics from ONE pixel Counter."""
    counts = _pixel_counts(width, height, rgba)
    metrics = frame_metrics(width, height, rgba, _counts=counts)
    (metrics["channel_range"],
     metrics["content_fraction"]) = _frame_content_metrics(
        width, height, rgba, _counts=counts)
    if visual_qa:
        metrics["visual_qa"] = visual_qa_metrics(width, height, rgba)
    metrics["pattern_kind"] = _frame_pattern_kind(
        width, height, rgba, counts, metrics["stdev"])
    return metrics


def _metrics_look_blank(metrics, min_stdev=2.0):
    return (metrics["stdev"] < min_stdev
            or metrics.get("channel_range", 255) <= BLANK_CHANNEL_RANGE
            or metrics.get("content_fraction", 1.0)
            < BLANK_CONTENT_FRACTION)


def image_metrics(path, max_frames=24, max_dim=640, visual_qa=False):
    """decode_image_frames + best (least blank) frame metrics.

    Downscaling is area-averaged, not nearest-neighbour (the diff
    check already was): neighbour sampling aliases, so 100 3x3
    dots parked on the sampled positions of a 4000x3000 white
    image (true content fraction 0.0075%) measured content
    fraction 0.13% and passed not-blank, and a 1px dither
    measured stdev 127.5 at 1600x1200 but stdev 0 at 1280x960 —
    verdict by stride parity. Area averaging dilutes parked
    dots below the gates. The judged size is 640, not 320:
    at 320 area averaging inflated a spinner ring's coverage
    into passing content fraction and turned a 512px 1px
    checkerboard (real texture) grey; at 640 the ring stays
    under the content gate and the checkerboard survives,
    while dither in a much larger image averages to the flat
    grey a viewer sees at judged size.

    Successful results are cached per file identity + parameters,
    like the decode itself: the decode cache alone still left
    every repeat check (image + screenshot baseline + diff on one
    file) recounting every pixel for the metrics. Failures are
    not cached, matching decode_image_frames.

    Identity alone misses the video check's sampled frames: every
    verify/fix re-extracts byte-identical JPEGs, and the rewrite
    bumps mtime/ctime, so each repeat paid ffprobe + ffmpeg decode
    + pixel recount for all 8 frames. A content-digest key (sha256
    of the bytes, extension included for headerless formats whose
    probing is name-sensitive) hits across rewrites/copies; the
    identity is re-verified after hashing and after decoding, so a
    file swapped mid-measure is never stored under the wrong
    digest. Hashing is skipped past 64MiB, where it stops being
    clearly cheaper than the decode it would save."""
    file_key = _file_cache_key(path)
    cache_key = (file_key, max_frames, max_dim, bool(visual_qa)) \
        if file_key is not None else None
    if cache_key is not None:
        with _DECODE_LOCK:
            hit = _METRICS_CACHE.get(cache_key)
        if hit is not None:
            return _copy_metrics_result(hit)
    content_key = _metrics_content_key(
        path, file_key, max_frames, max_dim, bool(visual_qa))
    if content_key is not None:
        with _DECODE_LOCK:
            hit = _METRICS_CACHE.get(content_key)
            if hit is not None and cache_key is not None:
                _METRICS_CACHE[cache_key] = hit
        if hit is not None:
            return _copy_metrics_result(hit)
    decoded = decode_image_frames(path, max_frames=max_frames,
                                  max_dim=max_dim, scale_flags="area")
    decoded["metrics"] = None
    if decoded["frames"]:
        seen, unique = set(), []
        for frame in decoded["frames"]:
            key = hashlib.sha256(frame[2]).digest()
            if key not in seen:
                seen.add(key)
                unique.append(frame)
        scored = [_combined_frame_metrics(w, h, rgba, visual_qa)
                  for w, h, rgba in unique]
        # A frame that clears every blank gate beats a higher-stdev
        # frame that does not (noise frame + real content frame);
        # a real content frame likewise beats a test-pattern frame.
        decoded["metrics"] = max(
            scored,
            key=lambda m: (not _metrics_look_blank(m),
                           not m.get("pattern_kind"),
                           m["stdev"], m["range"]))
    decoded["frames_sampled"] = len(decoded["frames"])
    if decoded.get("ok") and (cache_key is not None
                              or content_key is not None):
        # The content entry is only honest if the file still is
        # the bytes that were hashed; a swap during the decode
        # would otherwise poison the digest for every later copy.
        if content_key is not None \
                and not _content_key_matches(path, content_key):
            content_key = None
        with _DECODE_LOCK:
            if len(_METRICS_CACHE) > 128:
                _METRICS_CACHE.clear()
            stored = _copy_metrics_result(decoded)
            if cache_key is not None:
                _METRICS_CACHE[cache_key] = stored
            if content_key is not None:
                _METRICS_CACHE[content_key] = stored
    return decoded


# image_metrics results per (file identity, max_frames, max_dim)
# and per ("content", sha256, ext, size, max_frames, max_dim);
# small dicts (the RGBA bytes are the decode cache's, shared).
_METRICS_CACHE: dict = {}
_METRICS_HASH_CAP = 64 * 1024 * 1024


def _metrics_content_key(path, file_key, *params):
    return _content_cache_key(path, file_key, *params)


def _content_cache_key(path, file_key, *params):
    """Content-digest cache key, or None when hashing is not safe
    or not worth it (unknown identity, empty/oversize file, or
    the file changed while being hashed)."""
    if file_key is None:
        return None
    size = file_key[2]
    if size == 0 or size > _METRICS_HASH_CAP:
        return None
    digest = hashlib.sha256()
    read = 0
    head = b""
    try:
        # O_NOATIME: reading a file whose atime is old (a copy with
        # preserved times) updates atime, which bumps ctime, which
        # is part of the identity key -- the re-stat below then
        # reports "changed while hashing" for an untouched file
        # and the content key is lost. Not every filesystem/owner
        # allows it; fall back to a plain open then.
        try:
            fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOATIME", 0))
        except OSError:
            fd = os.open(path, os.O_RDONLY)
        with os.fdopen(fd, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                if not head:
                    head = chunk[:8192]
                digest.update(chunk)
                read += len(chunk)
    except OSError:
        return None
    # Identity re-check excludes ctime: on some filesystems the
    # first read after a copy/utime settles ctime lazily, so an
    # untouched file reports a new ctime and the content key was
    # lost (identical-bytes copies then re-decoded). Path, inode,
    # size and mtime still catch a swap, and the digest itself is
    # the real guard: mixed/swapped bytes hash to a key that
    # matches nothing stored, and store-time re-hash drops it.
    now_key = _file_cache_key(path)
    if read != size or now_key is None \
            or now_key[:4] != file_key[:4]:
        return None
    ext = os.path.splitext(str(path))[1].lower()
    # SVG can reference external files relative to its own
    # directory, so identical bytes elsewhere may render
    # differently; never content-key it.
    if ext in (".svg", ".svgz") or b"<svg" in head.lower():
        return None
    return ("content", digest.hexdigest(), ext, size) + params


def _content_key_matches(path, content_key):
    """True when the file still hashes to content_key's digest.

    Store-time guard for content entries: identity (inode/ctime)
    comparison is too strict here, because the decode itself reads
    the file and an old atime then bumps ctime on an untouched
    file. Re-hashing proves the bytes are still the hashed bytes,
    which is what the content entry claims."""
    file_key = _file_cache_key(path)
    if file_key is None:
        return False
    return _content_cache_key(path, file_key,
                               *content_key[4:]) == content_key


def _copy_metrics_result(out):
    copied = _copy_decoded(out)
    if isinstance(copied.get("metrics"), dict):
        copied["metrics"] = dict(copied["metrics"])
        qa = copied["metrics"].get("visual_qa")
        if isinstance(qa, dict):
            qa = dict(qa)
            for key in ("dominant_background_rgb", "warnings"):
                if isinstance(qa.get(key), list):
                    qa[key] = list(qa[key])
            for key in ("edge_foreground_fraction",
                        "content_margins_px"):
                if isinstance(qa.get(key), dict):
                    qa[key] = dict(qa[key])
            copied["metrics"]["visual_qa"] = qa
    return copied


# ---------------------------------------------------------------- images

def image_stats(path):
    """Dimensions + alpha-aware flatness stats, sampled over animation.

    Blank detection: the least-flat sampled frame, composited over
    black and white, must clear stdev, channel-range, and
    content-fraction floors (see BLANK_* constants): a subtle
    gradient/noise/tint or a lone pixel/spinner is not content.
    `variance_proxy` is stdev/128 capped at 1.
    """
    ev = _base("image", path)
    decoded = image_metrics(path)
    ev.update(width=decoded["width"], height=decoded["height"],
              codec=decoded["codec"], format=decoded["format"],
              orientation=decoded["orientation"],
              animated=decoded["animated"],
              frames_sampled=decoded["frames_sampled"],
              decodable=decoded["ok"])
    if not decoded["ok"]:
        ev["error"] = decoded.get("error", "decode failed")
        ev["error_kind"] = decoded.get("error_kind")
        ev["blank"] = True
        return ev
    # A decoder verdict is build-dependent: CI's ffmpeg decoded a
    # 30%-truncated JPEG, exited 0 and logged nothing the decode
    # gate recognises, so check_image(allow_blank=True) passed it
    # while _check_image failed it on structure. Judge the same
    # container structure here (missing EOI/trailer/IEND, scan
    # ending before its MCU count, ...) so the verdict does not
    # depend on which ffmpeg happens to be installed.
    fmt = decoded.get("format")
    structure = image_structure_error(
        path, fmt if fmt in ("png", "webp", "jpeg", "gif") else None)
    if structure:
        ev["decodable"] = False
        ev["error"] = structure
        ev["error_kind"] = "corrupt"
        ev["blank"] = True
        return ev
    metrics = decoded["metrics"]
    ev.update(
        luma_mean=metrics["luma_mean"],
        luma_min=metrics["luma_min"], luma_max=metrics["luma_max"],
        luma_range=metrics["range"],
        saturation_mean=metrics["saturation_mean"],
        stdev=metrics["stdev"],
        channel_range=metrics["channel_range"],
        content_fraction=metrics["content_fraction"],
        variance_proxy=round(min(1.0, metrics["stdev"] / 128.0), 4),
        blank=_metrics_look_blank(metrics),
    )
    ev["ok"] = bool(ev["width"] and ev["height"] and not ev["blank"])
    if ev["blank"]:
        ev["error"] = (f"image looks blank (stdev {metrics['stdev']}, "
                       f"channel range {metrics['channel_range']}/255, "
                       f"content fraction "
                       f"{metrics['content_fraction']})")
    return ev


def check_image(path, min_width=1, min_height=1, min_bytes=1,
                allow_blank=False):
    """Screenshot evidence check: exists, sized, decodable, not blank.

    allow_blank waives flatness only: a truncated/corrupt file that
    cannot be decoded still fails (it used to pass on header dims)."""
    ev = image_stats(path)
    ev["type"] = "image-check"
    checks = {
        "exists": os.path.isfile(path),
        "min_bytes": ev.get("bytes", 0) >= min_bytes,
        "min_width": ev.get("width", 0) >= min_width,
        "min_height": ev.get("height", 0) >= min_height,
        "decodable": bool(ev.get("decodable")),
        "not_blank": allow_blank or not ev.get("blank", True),
    }
    ev["checks"] = checks
    ev["ok"] = all(checks.values())
    if not ev["ok"]:
        failed = [k for k, v in checks.items() if not v]
        # Keep the specific decode error; only replace the blank note.
        if not checks["decodable"] and "error" in ev:
            pass
        else:
            ev["error"] = f"failed: {', '.join(failed)}"
    elif allow_blank and ev.get("blank"):
        ev.pop("error", None)
    return ev


def _write_png_rgba(path, width, height, rgba):
    def chunk(kind, payload):
        return (struct.pack(">I", len(payload)) + kind + payload
                + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF))
    rows = b"".join(b"\x00" + rgba[y * width * 4:(y + 1) * width * 4]
                    for y in range(height))
    data = (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height,
                                         8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows))
            + chunk(b"IEND", b""))
    # Atomic publish, like _copy_evidence and screenshot
    # capture: writing in place followed a planted symlink at
    # the predictable diff name onto its target (overwriting
    # the baseline/claim/victim file) and left torn bytes on a
    # crash. A unique sibling + os.replace replaces the link
    # itself; readers see the old diff or the new one.
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    import uuid
    tmp = os.path.join(
        parent, f".diff-{os.getpid()}-{uuid.uuid4().hex}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)
    except BaseException:
        _unlink_quiet(tmp)
        raise
    return hashlib.sha256(data).hexdigest()


def _frame_diff_stats(frame_a, frame_b):
    """(mean, max, diff RGBA, changed_fraction) for one frame pair.

    Per-pixel difference is max(luma diff, mean RGB channel diff),
    max over black/white compositing. Luma alone called an
    isoluminant red->green swap "identical" (mean 0): hue is
    content. Taking the max with the luma term means the
    metric never shrinks versus the luma-only form for opaque
    pixels; translucent pixels composite to 8-bit RGB first
    (what a viewer sees), so there it can sit at most one
    level under the old unrounded-luma form. changed_fraction is
    the share of pixels differing visibly (>16 levels, the same
    threshold the near-blank gates use): a small region changing
    completely barely moves the mean, and this is the number
    that catches it. Frames must share dimensions."""
    width, height, rgba_a = frame_a
    _, _, rgba_b = frame_b
    n = width * height
    if rgba_a[:n * 4] == rgba_b[:n * 4]:
        # Identical sampled frames (same file twice, static
        # animation): every diff below is exactly zero.
        return 0.0, 0.0, bytes((0, 0, 0, 255)) * n, 0.0
    # Weighted over unique pixel pairs (Counter counted in C):
    # flat animation frames have few unique pairs, and every
    # accumulator is exact integer arithmetic (differences are
    # accumulated in thirds: max(3*luma, channel-sum)), so
    # mean/worst/diff are identical to the per-pixel form.
    # Photographic noise (every pair unique) pays ~25% more than
    # per-pixel; flat frames -- the product format -- run
    # several times faster.
    total = [0, 0]
    worst_num = 0
    changed = 0
    little = sys.byteorder == "little"
    pixels_a = memoryview(rgba_a[:n * 4]).cast("I")
    pixels_b = memoryview(rgba_b[:n * 4]).cast("I")
    amp_of = {}
    for (pa, pb), count in Counter(zip(pixels_a, pixels_b)).items():
        if little:
            ra, ga, ba, aa = (pa & 255, (pa >> 8) & 255,
                              (pa >> 16) & 255, pa >> 24)
            rb, gb, bb, ab = (pb & 255, (pb >> 8) & 255,
                              (pb >> 16) & 255, pb >> 24)
        else:
            ra, ga, ba, aa = (pa >> 24, (pa >> 16) & 255,
                              (pa >> 8) & 255, pa & 255)
            rb, gb, bb, ab = (pb >> 24, (pb >> 16) & 255,
                              (pb >> 8) & 255, pb & 255)
        # Composite each over black, then white (= black + 255-alpha).
        ca = (ra * aa // 255, ga * aa // 255, ba * aa // 255)
        cb = (rb * ab // 255, gb * ab // 255, bb * ab // 255)
        la = (ca[0] * 299 + ca[1] * 587 + ca[2] * 114) // 1000
        lb = (cb[0] * 299 + cb[1] * 587 + cb[2] * 114) // 1000
        chan_black = sum(abs(x - y) for x, y in zip(ca, cb))
        inv_a, inv_b = 255 - aa, 255 - ab
        chan_white = sum(abs((x + inv_a) - (y + inv_b))
                         for x, y in zip(ca, cb))
        d_black = max(3 * abs(la - lb), chan_black)
        d_white = max(3 * abs((la + inv_a) - (lb + inv_b)), chan_white)
        total[0] += d_black * count
        total[1] += d_white * count
        d = max(d_black, d_white)
        if d > worst_num:
            worst_num = d
        if d > 48:  # >16 levels in thirds
            changed += count
        amp = min(255, d * 4 // 3)
        amp_of[(pa, pb)] = (amp | (amp << 8) | (amp << 16)
                            | (255 << 24)) if little else \
                            (amp << 24) | (amp << 16) | (amp << 8) | 255
    diff = array("I", map(amp_of.get,
                          zip(pixels_a, pixels_b))).tobytes()
    return max(total) / (3 * n), worst_num / 3, diff, changed / n


def _frame_diff(frame_a, frame_b):
    """(mean, max, diff RGBA); see _frame_diff_stats."""
    mean, worst, diff, _changed = _frame_diff_stats(frame_a, frame_b)
    return mean, worst, diff


def _frames_look_blank(frames) -> bool:
    """Every sampled frame near-blank (the image-check gates)."""
    seen = set()
    for width, height, rgba in frames:
        key = hashlib.sha256(rgba).digest()
        if key in seen:
            continue
        seen.add(key)
        metrics = _combined_frame_metrics(width, height, rgba)
        if not _metrics_look_blank(metrics):
            return False
    return bool(frames)


def _hash_range(fh, length, digest=None):
    """sha256 of the next `length` bytes, read in chunks: an ICC
    profile may be 64MiB and must not land in RAM whole."""
    digest = digest or hashlib.sha256()
    remaining = length
    while remaining > 0:
        chunk = fh.read(min(1 << 20, remaining))
        if not chunk:
            break
        digest.update(chunk)
        remaining -= len(chunk)
    return digest


_GENERATOR_MARKERS = (
    "pillow", "pil ", "python imaging library", "matplotlib",
    "imagemagick", "graphicsmagick", "inkscape", "gimp",
    "adobe photoshop", "figma", "canva", "blender")


def image_generator_metadata(path):
    """Generator software named in image metadata, or None.

    A hand-drawn PIL representation saved as screenshot.png is
    not a browser capture, however faithful it looks. PNG
    tEXt/iTXt/zTXt Software/Creator/Generator entries and JPEG
    XMP/EXIF creator strings naming an image editor/library are
    recorded so the receipt can say the pixels were written by
    that tool. Absence proves nothing (metadata strips easily);
    presence is deterministic evidence about provenance.
    """
    try:
        with open(path, "rb") as fh:
            head = fh.read(16)
            fh.seek(0)
            texts = []
            if head[:8] == b"\x89PNG\r\n\x1a\n":
                fh.seek(8)
                for _ in range(512):
                    header = fh.read(8)
                    if len(header) < 8:
                        break
                    length = int.from_bytes(header[:4], "big")
                    tag = header[4:]
                    if tag == b"IDAT" or length > 4 * 1024 * 1024:
                        break
                    payload = fh.read(length)
                    fh.read(4)  # CRC
                    if tag == b"tEXt" and b"\x00" in payload:
                        key, value = payload.split(b"\x00", 1)
                        if key.strip().lower() in (
                                b"software", b"creator",
                                b"generator", b"creation software"):
                            texts.append(value.decode(
                                "latin-1", "replace"))
                    elif tag == b"zTXt" and b"\x00" in payload:
                        key, rest = payload.split(b"\x00", 1)
                        if key.strip().lower() in (
                                b"software", b"creator",
                                b"generator") and rest[:1] == b"\x00":
                            try:
                                texts.append(zlib.decompress(
                                    rest[1:]).decode(
                                        "latin-1", "replace"))
                            except zlib.error:
                                pass
                    elif tag == b"iTXt" and b"\x00" in payload:
                        key, rest = payload.split(b"\x00", 1)
                        if key.strip().lower() in (
                                b"software", b"creator",
                                b"generator"):
                            parts = rest.split(b"\x00", 3)
                            if len(parts) == 4:
                                raw = parts[3]
                                if rest[:1] == b"\x01":
                                    try:
                                        raw = zlib.decompress(raw)
                                    except zlib.error:
                                        raw = b""
                                texts.append(raw.decode(
                                    "utf-8", "replace"))
            elif head[:2] == b"\xff\xd8":
                fh.seek(2)
                for _ in range(128):
                    marker = fh.read(2)
                    if len(marker) < 2 or marker[0] != 0xFF \
                            or marker[1] in (0xDA, 0xD9):
                        break
                    raw_len = fh.read(2)
                    if len(raw_len) < 2:
                        break
                    length = int.from_bytes(raw_len, "big") - 2
                    if length < 0 or length > 4 * 1024 * 1024:
                        break
                    payload = fh.read(length)
                    if marker[1] in (0xE1, 0xFE):
                        texts.append(payload.decode(
                            "utf-8", "replace"))
            for text in texts:
                folded = " ".join(text.lower().split())
                for marker in _GENERATOR_MARKERS:
                    if marker in folded:
                        return {
                            "software": " ".join(
                                text.split())[:200],
                            "marker": marker.strip()}
    except OSError:
        return None
    return None


def _color_profile_signature(path):
    """(family, hash) of colour-rendering metadata, or None.

    ffmpeg decodes raw pixel values and ignores PNG gAMA/cHRM/
    iCCP/sRGB/cICP chunks, JPEG/WebP/TIFF/BMP ICC profiles, and
    AVIF/HEIF colr boxes; colour-managed viewers apply them. Two
    files with identical pixels and different gamma/profile render
    differently, so a diff of 0 must not call them identical. The
    hash is "" when the format carries no such metadata: a profile
    on one side and none on the other differs even across formats
    (a gamma-tagged PNG and a plain BMP of the same pixels do not
    render alike), while two untagged files do not differ."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(16)
            fh.seek(0)
            if head[:8] == b"\x89PNG\r\n\x1a\n":
                fh.seek(8)
                digest = hashlib.sha256()
                seen = False
                while True:
                    header = fh.read(8)
                    if len(header) < 8:
                        break
                    length = int.from_bytes(header[:4], "big")
                    tag = header[4:]
                    if tag == b"IDAT":
                        break
                    if length > 64 * 1024 * 1024:
                        break
                    if tag in (b"gAMA", b"cHRM", b"iCCP", b"sRGB",
                               b"cICP"):
                        seen = True
                        digest.update(tag)
                        _hash_range(fh, length, digest)
                    else:
                        # Ancillary payload (a 64MiB tEXt) is not
                        # read into RAM just to be discarded.
                        fh.seek(length, 1)
                    fh.read(4)  # CRC
                return ("png", digest.hexdigest() if seen else "")
            if head[:2] == b"\xff\xd8":
                fh.seek(2)
                digest = hashlib.sha256()
                seen = False
                while True:
                    marker = fh.read(2)
                    if len(marker) < 2 or marker[0] != 0xFF:
                        break
                    if marker[1] in (0xDA, 0xD9):  # SOS / EOI
                        break
                    raw_len = fh.read(2)
                    if len(raw_len) < 2:
                        break
                    length = int.from_bytes(raw_len, "big") - 2
                    if length < 0 or length > 64 * 1024 * 1024:
                        break
                    if marker[1] != 0xE2:
                        fh.seek(length, 1)
                        continue
                    data = fh.read(length)
                    if data.startswith(b"ICC_PROFILE\x00"):
                        seen = True
                        digest.update(data)
                return ("jpeg", digest.hexdigest() if seen else "")
            if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
                digest = hashlib.sha256()
                seen = False
                for fourcc, off, length in _webp_chunks(fh):
                    if fourcc == b"ICCP" and length <= 64 * 1024 * 1024:
                        fh.seek(off)
                        seen = True
                        _hash_range(fh, length, digest)
                return ("webp", digest.hexdigest() if seen else "")
            if head[:2] in (b"II", b"MM") and len(head) >= 8 \
                    and struct.unpack(
                        "<H" if head[:2] == b"II" else ">H",
                        head[2:4])[0] == 42:
                return ("tiff", _tiff_icc_hash(fh, head[:2]))
            if head[:2] == b"BM":
                return ("bmp", _bmp_icc_hash(fh))
            if head[4:8] == b"ftyp" and len(head) >= 12:
                found = _isobmff_image_format(fh, head)
                if found:
                    return (found[0], _isobmff_colr_hash(fh))
                return None
            header = image_dimensions(path)
            if header:
                # Known format with no profile form we parse
                # (gif/svg/ico/...): untagged, so a tagged file
                # on the other side still differs from it.
                return (header["format"], "")
    except OSError:
        return None
    return None


def _exif_thumbnail_hash(data):
    """Hash of the EXIF IFD thumbnail bytes in a TIFF blob.

    Tags 513/514 (JPEGInterchangeFormat/Length) in a chained
    IFD name the embedded preview file managers show. Returns
    the sha256 hex, "invalid" when declared but out of bounds,
    or None when no thumbnail is declared. Bounds-checked:
    EXIF is attacker-controlled input."""
    try:
        if data[:6] == b"Exif\x00\x00":
            data = data[6:]
        if len(data) < 8 or data[:2] not in (b"II", b"MM"):
            return None
        en = "<" if data[:2] == b"II" else ">"
        if struct.unpack(en + "H", data[2:4])[0] != 42:
            return None
        ifd = struct.unpack(en + "I", data[4:8])[0]
        for _ in range(8):
            if ifd + 2 > len(data):
                return None
            count = struct.unpack(en + "H", data[ifd:ifd + 2])[0]
            if count > 512 or ifd + 2 + count * 12 + 4 > len(data):
                return None
            offset = length = None
            for n in range(count):
                off = ifd + 2 + n * 12
                tag, typ, num = struct.unpack(
                    en + "HHI", data[off:off + 8])
                if tag in (513, 514) and num == 1 \
                        and typ in (3, 4):
                    value = struct.unpack(
                        en + ("H" if typ == 3 else "I"),
                        data[off + 8:off + 8
                             + (2 if typ == 3 else 4)])[0]
                    if tag == 513:
                        offset = value
                    else:
                        length = value
            if offset is not None and length:
                if offset + length > len(data):
                    return "invalid"
                return hashlib.sha256(
                    data[offset:offset + length]).hexdigest()
            ifd = struct.unpack(
                en + "I",
                data[ifd + 2 + count * 12:
                     ifd + 2 + count * 12 + 4])[0]
            if not ifd:
                return None
    except (struct.error, IndexError, OverflowError):
        return None
    return None


def _embedded_thumbnail_signature(path):
    """Hash of embedded preview thumbnail(s), "" if none.

    File managers and preview panes show the EXIF/JFIF
    thumbnail, not the main image: two JPEGs with identical
    main pixels and different embedded thumbnails (one blank,
    one the real shot) measured mean 0 / identical=True while
    their previews disagreed completely. Covers JPEG EXIF
    (APP1) and JFIF (APP0) thumbnails, PNG eXIf, and WebP
    EXIF. None when the file cannot be read."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(16)
            fh.seek(0)
            hashes = []
            if head[:2] == b"\xff\xd8":
                fh.seek(2)
                for _ in range(100_000):
                    marker = fh.read(2)
                    if len(marker) < 2 or marker[0] != 0xFF:
                        break
                    code = marker[1]
                    if code in (0xDA, 0xD9):
                        break
                    if code == 0x01 or 0xD0 <= code <= 0xD8:
                        continue
                    raw = fh.read(2)
                    if len(raw) < 2:
                        break
                    length = struct.unpack(">H", raw)[0] - 2
                    if length < 0:
                        break
                    if code in (0xE0, 0xE1) \
                            and length <= 16 * 1024 * 1024:
                        seg = fh.read(length)
                        if code == 0xE0 and seg[:5] == b"JFIF\x00" \
                                and len(seg) >= 14:
                            tw, th = seg[12], seg[13]
                            if tw and th:
                                thumb = seg[14:14 + tw * th * 3]
                                hashes.append(hashlib.sha256(
                                    thumb).hexdigest()
                                    if len(thumb) == tw * th * 3
                                    else "invalid")
                        elif code == 0xE1 \
                                and seg[:6] == b"Exif\x00\x00":
                            found = _exif_thumbnail_hash(seg)
                            if found:
                                hashes.append(found)
                    else:
                        fh.seek(length, 1)
            elif head[:8] == b"\x89PNG\r\n\x1a\n":
                fh.seek(8)
                while True:
                    header = fh.read(8)
                    if len(header) < 8:
                        break
                    length = int.from_bytes(header[:4], "big")
                    tag = header[4:]
                    if tag == b"eXIf" \
                            and length <= 16 * 1024 * 1024:
                        found = _exif_thumbnail_hash(
                            fh.read(length))
                        if found:
                            hashes.append(found)
                    else:
                        fh.seek(length, 1)
                    fh.read(4)  # CRC
                    if tag == b"IEND":
                        break
            elif head[:4] == b"RIFF" and head[8:12] == b"WEBP":
                for fourcc, off, length in _webp_chunks(fh):
                    if fourcc == b"EXIF" \
                            and length <= 16 * 1024 * 1024:
                        fh.seek(off)
                        found = _exif_thumbnail_hash(
                            fh.read(length))
                        if found:
                            hashes.append(found)
            if not hashes:
                return ""
            return hashlib.sha256(
                "\0".join(hashes).encode()).hexdigest()
    except OSError:
        return None


def _tiff_icc_hash(fh, byte_order):
    """Hash of TIFF tag 34675 (ICC profile) bytes, or ""."""
    en = "<" if byte_order == b"II" else ">"
    size = os.fstat(fh.fileno()).st_size
    fh.seek(4)
    raw = fh.read(4)
    if len(raw) < 4:
        return ""
    ifd = struct.unpack(en + "I", raw)[0]
    for _ in range(4):
        if ifd + 2 > size:
            return ""
        fh.seek(ifd)
        count = struct.unpack(en + "H", fh.read(2))[0]
        if count > 512:
            return ""
        for n in range(count):
            fh.seek(ifd + 2 + n * 12)
            entry = fh.read(12)
            if len(entry) < 12:
                return ""
            tag, typ, num = struct.unpack(en + "HHI", entry[:8])
            if tag != 34675 or num == 0 or num > 64 * 1024 * 1024:
                continue
            if num <= 4:
                return hashlib.sha256(entry[8:8 + num]).hexdigest()
            ptr = struct.unpack(en + "I", entry[8:12])[0]
            if ptr + num > size:
                return ""
            fh.seek(ptr)
            return _hash_range(fh, num).hexdigest()
        fh.seek(ifd + 2 + count * 12)
        raw = fh.read(4)
        if len(raw) < 4:
            return ""
        ifd = struct.unpack(en + "I", raw)[0]
        if not ifd:
            return ""
    return ""


def _bmp_icc_hash(fh):
    """Hash of a BITMAPV5 embedded ICC profile, or ""."""
    fh.seek(14)
    raw = fh.read(4)
    if len(raw) < 4 or struct.unpack("<I", raw)[0] < 124:
        return ""
    fh.seek(14 + 112)
    raw = fh.read(8)
    if len(raw) < 8:
        return ""
    offset, length = struct.unpack("<II", raw)
    size = os.fstat(fh.fileno()).st_size
    # Profile data offset is from the start of the DIB header.
    start = 14 + offset
    if not length or length > 64 * 1024 * 1024 \
            or start + length > size:
        return ""
    fh.seek(start)
    return _hash_range(fh, length).hexdigest()


def _isobmff_colr_hash(fh):
    """Hash of AVIF/HEIF colr box payload(s) under meta/iprp/ipco."""
    size = os.fstat(fh.fileno()).st_size
    digest = hashlib.sha256()
    seen = False

    def walk(start, end, depth):
        nonlocal seen
        pos = start
        while pos + 8 <= end and depth <= 6:
            fh.seek(pos)
            header = fh.read(8)
            if len(header) < 8:
                return
            length = struct.unpack(">I", header[:4])[0]
            kind = header[4:8]
            header_len = 8
            if length == 1:
                raw = fh.read(8)
                if len(raw) < 8:
                    return
                length = struct.unpack(">Q", raw)[0]
                header_len = 16
            elif length == 0:
                length = end - pos
            if length < header_len or pos + length > end:
                return
            if kind == b"colr":
                fh.seek(pos + header_len)
                payload_len = min(length - header_len,
                                  64 * 1024 * 1024)
                head = fh.read(min(payload_len, 10))
                # nclx with every field unspecified (2,2,2) is
                # the absence of colour information, not a
                # profile: encoders emit it by default.
                if head[:4] == b"nclx" and len(head) >= 10 \
                        and head[4:10] == b"\x00\x02\x00\x02\x00\x02":
                    pass
                else:
                    seen = True
                    digest.update(head)
                    _hash_range(fh, payload_len - len(head), digest)
            elif kind in (b"meta", b"iprp", b"ipco"):
                inner = pos + header_len + (4 if kind == b"meta" else 0)
                walk(inner, pos + length, depth + 1)
            pos += length

    walk(0, size, 0)
    return digest.hexdigest() if seen else ""


def _jpeg_end(fh, size, start=0):
    """Offset just past a JPEG's EOI marker, or None.

    Segment walk to SOS, then entropy scan honouring FF00 stuffing
    and restart markers; a progressive file's later scans are
    segment-walked again. An EXIF thumbnail's EOI inside APP1 is
    skipped as segment payload, not mistaken for the end."""
    pos = start + 2  # SOI
    while pos + 2 <= size:
        fh.seek(pos)
        marker = fh.read(2)
        if len(marker) < 2 or marker[0] != 0xFF:
            return None
        code = marker[1]
        if code == 0xFF:  # fill byte
            pos += 1
            continue
        if code == 0xD9:  # EOI
            return pos + 2
        if code == 0x01 or 0xD0 <= code <= 0xD8:
            pos += 2
            continue
        raw = fh.read(2)
        if len(raw) < 2:
            return None
        length = struct.unpack(">H", raw)[0]
        if length < 2 or pos + 2 + length > size:
            return None
        pos += 2 + length
        if code != 0xDA:  # not SOS: next segment
            continue
        # Entropy-coded data until the next real marker.
        while pos < size:
            fh.seek(pos)
            chunk = fh.read(min(1 << 20, size - pos))
            if not chunk:
                return None
            idx = chunk.find(b"\xff")
            if idx == -1:
                pos += len(chunk)
                continue
            if pos + idx + 1 >= size:
                return None
            nxt = chunk[idx + 1] if idx + 1 < len(chunk) else None
            if nxt is None:
                fh.seek(pos + idx + 1)
                nxt = fh.read(1)[0]
            if nxt == 0x00 or 0xD0 <= nxt <= 0xD7:
                pos += idx + 2
                continue
            if nxt == 0xFF:  # fill: re-examine from the second FF
                pos += idx + 1
                continue
            pos += idx
            break
    return None


def _read_capped(fh, size):
    """Whole file bytes for the small-format end parsers, or None
    past the image cap (the cap FAILs those files anyway; reading
    gigabytes to find a logical end would be its own DoS)."""
    if size > MAX_IMAGE_BYTES:
        return None
    fh.seek(0)
    return fh.read(size)


def _pnm_end(fh, size):
    """Logical end of a PNM (P1-P7) image, or None.

    The raster size is fixed by the header (binary forms) or the
    sample count (ASCII forms), so anything past it is appended
    payload the decoder never judges."""
    data = _read_capped(fh, size)
    if data is None or len(data) < 2 or data[:1] != b"P" \
            or data[1:2] not in b"1234567":
        return None
    kind = data[1] - 0x30
    if kind == 7:  # PAM: KEY value lines, ENDHDR, fixed raster
        marker = data.find(b"\nENDHDR")
        if marker < 0:
            return None
        fields = {}
        for line in data[:marker].split(b"\n")[1:]:
            parts = line.split()
            if len(parts) == 2 and parts[1].isdigit():
                fields[parts[0]] = int(parts[1])
        try:
            width, height = fields[b"WIDTH"], fields[b"HEIGHT"]
            depth, maxval = fields[b"DEPTH"], fields[b"MAXVAL"]
        except KeyError:
            return None
        start = data.find(b"\n", marker + 1)
        if start < 0 or not width or not height or not depth \
                or not maxval:
            return None
        end = start + 1 + width * height * depth \
            * (1 if maxval < 256 else 2)
        return end if end <= size else None
    # Header tokens, honouring #-comments.
    tokens, pos = [], 2
    want = 2 if kind in (1, 4) else 3
    while len(tokens) < want:
        match = re.compile(rb"\s*(?:#[^\n]*(?:\n|$)\s*)*(\S+)") \
            .match(data, pos)
        if not match:
            return None
        tokens.append(match.group(1))
        pos = match.end()
    try:
        width, height = int(tokens[0]), int(tokens[1])
        maxval = int(tokens[2]) if want == 3 else 1
    except ValueError:
        return None
    if width <= 0 or height <= 0 or maxval <= 0:
        return None
    if kind in (4, 5, 6):  # binary: one whitespace, fixed raster
        if pos >= size or data[pos:pos + 1] not in b" \t\r\n":
            return None
        if kind == 4:
            raster = ((width + 7) // 8) * height
        else:
            raster = width * height * (3 if kind == 6 else 1) \
                * (1 if maxval < 256 else 2)
        end = pos + 1 + raster
        return end if end <= size else None
    if kind == 1:  # ASCII bitmap: bits, whitespace optional
        need, seen, idx = width * height, 0, pos
        while idx < size and seen < need:
            byte = data[idx]
            if byte in b"01":
                seen += 1
            elif byte == 0x23:  # comment to end of line
                nl = data.find(b"\n", idx)
                idx = size if nl < 0 else nl
            elif byte not in b" \t\r\n":
                return None
            idx += 1
        return idx if seen == need else None
    # ASCII gray/colour: whitespace-separated samples.
    need = width * height * (3 if kind == 3 else 1)
    seen = 0
    for match in re.finditer(rb"\S+", data[pos:]):
        seen += 1
        if seen == need:
            return pos + match.end()
    return None


def _tga_end(fh, size):
    """Logical end of a TGA (raw or RLE), or None. A bare
    TRUEVISION footer (and a well-formed 495-byte extension area
    exactly filling the gap before it) is part of the image;
    anything else past the pixel data is trailing payload."""
    data = _read_capped(fh, size)
    if data is None or len(data) < 18:
        return None
    id_len, cmap_type, image_type = data[0], data[1], data[2]
    cmap_len = struct.unpack_from("<H", data, 5)[0]
    cmap_bits = data[7]
    width, height = struct.unpack_from("<HH", data, 12)
    depth = data[16]
    if image_type not in (1, 2, 3, 9, 10, 11) or not width \
            or not height or not depth:
        return None
    start = 18 + id_len + (cmap_len * ((cmap_bits + 7) // 8)
                           if cmap_type else 0)
    pixel_bytes = (depth + 7) // 8
    pixels = width * height
    if image_type in (1, 2, 3):
        end = start + pixels * pixel_bytes
    else:  # RLE packets: header count, then 1 or count pixels
        pos, seen = start, 0
        while seen < pixels:
            if pos >= size:
                return None
            count = (data[pos] & 0x7F) + 1
            pos += 1 + (pixel_bytes if data[pos] & 0x80
                        else count * pixel_bytes)
            seen += count
        end = pos
    if end > size:
        return None
    if end < size and size - end >= 26 \
            and data[size - 18:size] == b"TRUEVISION-XFILE.\x00":
        ext_off, dev_off = struct.unpack_from("<II", data, size - 26)
        if size - end == 26 and not ext_off and not dev_off:
            return size
        if dev_off == 0 and ext_off == end \
                and size - 26 - end == 495 \
                and struct.unpack_from("<H", data, end)[0] == 495:
            return size
    return end


def _pcx_end(fh, size):
    """Logical end of a PCX (raw or RLE), or None. The decoded
    scanline total is fixed by the header; an optional 0x0C +
    768-byte palette after the data is part of the image."""
    data = _read_capped(fh, size)
    if data is None or len(data) < 128 or data[0] != 0x0A:
        return None
    encoding = data[2]
    xmin, ymin, xmax, ymax = struct.unpack_from("<HHHH", data, 4)
    planes = data[65]
    bytes_per_line = struct.unpack_from("<H", data, 66)[0]
    if encoding not in (0, 1) or not planes or not bytes_per_line \
            or xmax < xmin or ymax < ymin:
        return None
    total = (ymax - ymin + 1) * planes * bytes_per_line
    if encoding == 0:
        end = 128 + total
    else:
        pos, seen = 128, 0
        while seen < total:
            if pos >= size:
                return None
            byte = data[pos]
            if byte >= 0xC0:
                seen += byte & 0x3F
                pos += 2
            else:
                seen += 1
                pos += 1
        end = pos
    if end > size:
        return None
    if size - end == 769 and data[end] == 0x0C:
        return size
    return end


def _exr_end(fh, size):
    """Logical end of a scanline / single-level tiled OpenEXR, or
    None (deep and multi-level tiled files keep the decode
    verdict). The chunk offset table bounds every chunk, so the
    furthest chunk end is the logical end."""
    if size < 8:
        return None
    fh.seek(0)
    head = fh.read(min(size, 1 << 20))
    if head[:4] != b"\x76\x2f\x31\x01":
        return None
    version = struct.unpack_from("<I", head, 4)[0]
    if version & 0x800:  # deep / non-image data
        return None
    pos, attrs = 8, {}
    while pos < len(head):
        nul = head.find(b"\x00", pos)
        if nul < 0 or nul - pos > 255:
            return None
        name = head[pos:nul]
        if not name:
            pos = nul + 1
            break
        nul2 = head.find(b"\x00", nul + 1)
        if nul2 < 0 or nul2 + 5 > len(head):
            return None
        vlen = struct.unpack_from("<i", head, nul2 + 1)[0]
        start = nul2 + 5
        if vlen < 0 or start + vlen > len(head):
            return None
        attrs[name] = head[start:start + vlen]
        pos = start + vlen
    else:
        return None
    window = attrs.get(b"dataWindow")
    if not window or len(window) != 16:
        return None
    xmin, ymin, xmax, ymax = struct.unpack("<iiii", window)
    width, height = xmax - xmin + 1, ymax - ymin + 1
    if width <= 0 or height <= 0:
        return None
    chunks = None
    if b"chunkCount" in attrs and len(attrs[b"chunkCount"]) == 4:
        chunks = struct.unpack("<i", attrs[b"chunkCount"])[0]
    tiled = bool(version & 0x200)
    if chunks is None:
        if tiled:
            tiles = attrs.get(b"tiles")
            if not tiles or len(tiles) != 9 or tiles[8] != 0:
                return None  # mipmap/ripmap without chunkCount
            tile_w, tile_h = struct.unpack_from("<II", tiles)
            if not tile_w or not tile_h:
                return None
            chunks = ((width + tile_w - 1) // tile_w) \
                * ((height + tile_h - 1) // tile_h)
        else:
            compression = attrs.get(b"compression", b"\x00")[:1]
            lines = {0: 1, 1: 32, 2: 1, 3: 16, 4: 32, 5: 16,
                     6: 32, 7: 32, 8: 32, 9: 32}.get(
                         compression[0] if compression else 0)
            if not lines:
                return None
            chunks = (height + lines - 1) // lines
    if not chunks or chunks < 0 or pos + chunks * 8 > size:
        return None
    fh.seek(pos)
    table = fh.read(chunks * 8)
    if len(table) != chunks * 8:
        return None
    chunk_header = 16 if tiled else 4
    end = pos + chunks * 8
    for (offset,) in struct.iter_unpack("<Q", table):
        if offset + chunk_header + 4 > size:
            return None
        fh.seek(offset + chunk_header)
        raw = fh.read(4)
        if len(raw) != 4:
            return None
        chunk_end = offset + chunk_header + 4 \
            + struct.unpack("<I", raw)[0]
        if chunk_end > size:
            return None
        end = max(end, chunk_end)
    return end


def _hdr_end(fh, size):
    """Logical end of a Radiance HDR (flat or new-style RLE), or
    None."""
    data = _read_capped(fh, size)
    if data is None or not data.startswith(b"#?"):
        return None
    blank = data.find(b"\n\n", 0, 65536)
    if blank < 0:
        return None
    nl = data.find(b"\n", blank + 2)
    if nl < 0:
        return None
    dims = {}
    parts = data[blank + 2:nl].split()
    if len(parts) != 4:
        return None
    for axis, value in ((parts[0], parts[1]), (parts[2], parts[3])):
        if len(axis) != 2 or axis[1:2] not in b"XY" \
                or not value.isdigit():
            return None
        dims[axis[1:2]] = int(value)
    width, height = dims.get(b"X", 0), dims.get(b"Y", 0)
    if not width or not height:
        return None
    pos = nl + 1
    if width < 8 or width > 32767 \
            or data[pos:pos + 2] != b"\x02\x02":
        end = pos + width * height * 4  # flat RGBE
        return end if end <= size else None
    for _ in range(height):
        if pos + 4 > size or data[pos:pos + 2] != b"\x02\x02" \
                or (data[pos + 2] << 8 | data[pos + 3]) != width:
            return None
        pos += 4
        for _channel in range(4):
            seen = 0
            while seen < width:
                if pos >= size:
                    return None
                count = data[pos]
                pos += 1
                if count > 128:
                    seen += count - 128
                    pos += 1
                else:
                    seen += count
                    pos += count
            if seen != width:
                return None
    return pos if pos <= size else None


def _sgi_end(fh, size):
    """Logical end of an SGI image (raw or RLE tables), or None."""
    if size < 512:
        return None
    fh.seek(0)
    head = fh.read(512)
    if head[:2] != b"\x01\xda":
        return None
    storage, bpc = head[2], head[3]
    dimension, xsize, ysize, zsize = struct.unpack_from(
        ">HHHH", head, 4)
    if dimension == 1:
        ysize, zsize = 1, 1
    elif dimension == 2:
        zsize = 1
    if storage not in (0, 1) or bpc not in (1, 2) \
            or not xsize or not ysize or not zsize:
        return None
    if storage == 0:
        end = 512 + xsize * ysize * zsize * bpc
        return end if end <= size else None
    count = ysize * zsize
    if 512 + count * 8 > size:
        return None
    fh.seek(512)
    tables = fh.read(count * 8)
    starts = struct.unpack(f">{count}I", tables[:count * 4])
    lengths = struct.unpack(f">{count}I", tables[count * 4:])
    end = 512 + count * 8
    for start, length in zip(starts, lengths):
        if start + length > size:
            return None
        end = max(end, start + length)
    return end


def _sunrast_end(fh, size):
    """Logical end of a Sun Rasterfile, or None."""
    if size < 32:
        return None
    fh.seek(0)
    head = fh.read(32)
    magic, width, height, depth, length, _type, _map_type, \
        map_length = struct.unpack(">IIIIIIII", head)
    if magic != 0x59A66A95 or not width or not height or not depth:
        return None
    if not length:
        length = ((width * depth + 15) // 16) * 2 * height
    end = 32 + map_length + length
    return end if end <= size else None


def _dds_end(fh, size):
    """Logical end of a DDS texture (mip chain included), or None
    for layouts whose size is not fixed by the header."""
    if size < 128:
        return None
    fh.seek(0)
    head = fh.read(148)
    if head[:4] != b"DDS " \
            or struct.unpack_from("<I", head, 4)[0] != 124:
        return None
    height, width, pitch, _depth, mips = struct.unpack_from(
        "<IIIII", head, 12)
    pf_flags = struct.unpack_from("<I", head, 80)[0]
    fourcc = head[84:88]
    bit_count = struct.unpack_from("<I", head, 88)[0]
    if not width or not height:
        return None
    start = 128
    block = None
    if pf_flags & 0x4:  # DDPF_FOURCC
        block = {b"DXT1": 8, b"DXT2": 16, b"DXT3": 16,
                 b"DXT4": 16, b"DXT5": 16, b"ATI1": 8,
                 b"ATI2": 16, b"BC4U": 8, b"BC4S": 8,
                 b"BC5U": 16, b"BC5S": 16}.get(fourcc)
        if fourcc == b"DX10":
            if len(head) < 148:
                return None
            dxgi = struct.unpack_from("<I", head, 128)[0]
            block = {71: 8, 72: 8, 74: 16, 75: 16, 77: 16,
                     78: 16, 80: 8, 81: 8, 83: 16, 84: 16,
                     95: 16, 96: 16, 98: 16, 99: 16}.get(dxgi)
            start = 148
        if block is None:
            return None
    elif not bit_count or bit_count % 8:
        return None
    levels = mips if 0 < mips <= 32 else 1
    end, level_w, level_h = start, width, height
    for level in range(levels):
        if block:
            end += ((level_w + 3) // 4) * ((level_h + 3) // 4) \
                * block
        elif level == 0 and pitch:
            end += pitch * level_h
        else:
            end += level_w * (bit_count // 8) * level_h
        level_w = max(1, level_w // 2)
        level_h = max(1, level_h // 2)
    return end if end <= size else None


def _xbm_xpm_end(fh, size):
    """Logical end of an XBM/XPM C array, or None: the first
    ``};`` outside a quoted string closes the image data."""
    data = _read_capped(fh, size)
    if data is None:
        return None
    brace = data.find(b"{")
    if brace < 0:
        return None
    for match in re.finditer(rb'"(?:[^"\\]|\\.)*"|};', data[brace:]):
        if match.group() == b"};":
            return brace + match.end()
    return None


# Formats whose decoders scan forward for the signature instead of
# requiring it at offset 0: an HTML/ZIP prefix in front of a JPEG,
# GIF, or JPEG 2000 codestream decodes exactly like the clean file
# (ffprobe finds the stream), so the judged pixels passed while
# the bundle copy was a polyglot a browser sniffs as HTML. The
# trailing-data gate's mirror image. Other formats already fail
# dimension/decode checks with a prefix (probed: PNG/BMP/WebP/
# TIFF/PNM/TGA/ICO/PCX/SGI/SunRaster/QOI/EXR/HDR).
_LEADING_MAGICS = {
    "jpeg": (b"\xff\xd8",),
    "jpegls": (b"\xff\xd8",),
    "gif": (b"GIF87a", b"GIF89a"),
    "jpeg2000": (b"\x00\x00\x00\x0cjP  \r\n\x87\n",
                 b"\xff\x4f\xff\x51"),
    "jpegxl": (b"\x00\x00\x00\x0cJXL \r\n\x87\n", b"\xff\x0a"),
}


def leading_data_bytes(path, fmt=None):
    """Non-padding bytes before the image signature, or 0/None.

    Whitespace/NUL padding is not counted (as with trailing
    data). None when the format is not signature-scanned by its
    decoder or the signature is not found (the decode verdict
    stands). AVIF/HEIF carry `ftyp` at offset 4, so a prefix
    shifts it; the count is the bytes before the box start."""
    try:
        if fmt is None:
            header = image_dimensions(path)
            fmt = header["format"] if header else None
        magics = _LEADING_MAGICS.get(fmt)
        if magics is None and fmt not in ("avif", "heif"):
            return None
        with open(path, "rb") as fh:
            head = fh.read(16)
            if fmt in ("avif", "heif"):
                if head[4:8] == b"ftyp":
                    return 0
                magics = (b"ftyp",)
                shift = 4
            else:
                if any(head.startswith(magic) for magic in magics):
                    return 0
                shift = 0
            # Scan for the first signature occurrence, streamed
            # with overlap; everything before it (minus padding)
            # is leading data.
            fh.seek(0)
            tail = b""
            offset = 0
            prefix_len = 0
            prefix_content = False
            longest = max(len(magic) for magic in magics)
            while True:
                chunk = fh.read(1 << 20)
                if not chunk:
                    return None
                data = tail + chunk
                found = None
                for magic in magics:
                    at = data.find(magic)
                    if at >= 0 and (found is None or at < found):
                        found = at
                if found is not None:
                    prefix_len += found
                    prefix_content = prefix_content or bool(
                        data[:found].strip(b" \t\r\n\x00"))
                    if not prefix_content:
                        return 0
                    return max(0, prefix_len - shift)
                keep = longest - 1
                body = data[:-keep] if keep else data
                prefix_len += len(body)
                prefix_content = prefix_content or bool(
                    body.strip(b" \t\r\n\x00"))
                tail = data[-keep:] if keep else b""
                offset += len(chunk)
                if offset > MAX_IMAGE_BYTES:
                    return None
    except OSError:
        return None


def trailing_data_bytes(path, fmt=None):
    """Bytes after the image's logical end, or 0/None.

    A JPEG/GIF/WebP/BMP with a script, zip, or second image
    appended decodes exactly like the clean file (ffmpeg stops at
    the logical end), so the judged pixels pass while the bundle
    copy is a polyglot. PNG already fails this via the decoder;
    the other containers need the end parsed. Whitespace/NUL
    padding is not counted, and a declared gain-map/MPF second
    JPEG (Ultra HDR / MPO-in-JPEG) is part of the image, not
    trailing data. None when the end cannot be parsed (the decode
    verdict stands)."""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as fh:
            head = fh.read(16)
            if fmt is None:
                header = image_dimensions(path)
                fmt = header["format"] if header else None
            end = None
            if fmt == "png" and head[:8] == b"\x89PNG\r\n\x1a\n":
                pos = 8
                while pos + 8 <= size:
                    fh.seek(pos)
                    header = fh.read(8)
                    length = struct.unpack(">I", header[:4])[0]
                    if pos + 12 + length > size:
                        return None
                    pos += 12 + length
                    if header[4:8] == b"IEND":
                        end = pos
                        break
            elif fmt == "jpeg" and head[:2] == b"\xff\xd8":
                end = _jpeg_end(fh, size)
                if end is not None and end < size:
                    fh.seek(end)
                    rest = fh.read(min(size - end, 1 << 20))
                    stripped = rest.strip(b" \t\r\n\x00")
                    if stripped[:2] == b"\xff\xd8":
                        # Declared second image? The primary's
                        # MPF APP2 / gain-map XMP says so.
                        fh.seek(0)
                        primary = fh.read(min(end, 1 << 20))
                        if b"MP Extension" in primary \
                                or b"hdrgm:" in primary \
                                or b"21496" in primary:
                            second = _jpeg_end(fh, size, end)
                            if second is not None:
                                end = second
            elif fmt == "gif" and head[:6] in (b"GIF87a", b"GIF89a"):
                # Reuse the block walk shape: find the trailer by
                # parsing, not by searching for ';' in image data.
                packed = head[10] if len(head) > 10 else 0
                pos = 13
                if packed & 0x80:
                    pos += 3 * (2 ** ((packed & 0x07) + 1))
                fh.seek(pos)
                for _ in range(1_000_000):
                    marker = fh.read(1)
                    if len(marker) < 1:
                        break
                    if marker == b";":
                        end = fh.tell()
                        break
                    if marker == b"!":
                        label = fh.read(1)
                        if label == b"\xf9":
                            block = fh.read(1)
                            fh.seek(block[0] + 1, 1) if block else None
                        elif label == b"\xff":
                            block = fh.read(1)
                            fh.seek(block[0], 1) if block else None
                            if _gif_subblocks_end(fh, size) is None:
                                break
                        elif _gif_subblocks_end(fh, size) is None:
                            break
                    elif marker == b",":
                        desc = fh.read(9)
                        if len(desc) < 9:
                            break
                        if desc[8] & 0x80:
                            fh.seek(3 * (2 ** ((desc[8] & 0x07) + 1)), 1)
                        fh.read(1)
                        if _gif_subblocks_end(fh, size) is None:
                            break
                    else:
                        break
            elif fmt == "webp" and head[:4] == b"RIFF":
                if len(head) >= 8:
                    end = 8 + struct.unpack("<I", head[4:8])[0]
                    end += end & 1  # RIFF word alignment pad
                    if end > size:
                        return None
            elif fmt == "bmp" and head[:2] == b"BM":
                fh.seek(2)
                raw = fh.read(4)
                declared = struct.unpack("<I", raw)[0] \
                    if len(raw) == 4 else 0
                if 0 < declared <= size:
                    end = declared
            elif fmt in ("avif", "heif") or (
                    fmt == "jpegxl" and head[4:8] in (b"JXL ",
                                                      b"ftyp")) or (
                    fmt == "jpeg2000" and head[4:8] == b"jP  "):
                # Boxed JPEG XL (signature/ftyp/jxlc) and JP2
                # ignore junk after the last box where the naked
                # codestream decoder rejects it: same box walk as
                # AVIF/HEIF.
                boxes = []
                pos = 0
                while pos + 8 <= size:
                    fh.seek(pos)
                    header = fh.read(8)
                    length = struct.unpack(">I", header[:4])[0]
                    header_len = 8
                    if length == 1:
                        raw = fh.read(8)
                        if len(raw) < 8:
                            break
                        length = struct.unpack(">Q", raw)[0]
                        header_len = 16
                    elif length == 0:
                        length = size - pos
                    if length < header_len or pos + length > size:
                        break
                    boxes.append(pos + length)
                    pos += length
                end = boxes[-1] if boxes else None
            elif fmt == "tiff" and head[:2] in (b"II", b"MM"):
                info = _tiff_info(path)
                end = info["end"] if info else None
            elif fmt in ("ico", "cur") and len(head) >= 6:
                count = struct.unpack("<H", head[4:6])[0]
                fh.seek(6)
                entries = fh.read(min(count, 256) * 16)
                end = 6 + len(entries)
                for n in range(len(entries) // 16):
                    entry = entries[n * 16:(n + 1) * 16]
                    bytes_in_res, offset = struct.unpack(
                        "<II", entry[8:16])
                    end = max(end, offset + bytes_in_res)
                if end > size:
                    return None
            elif fmt in ("ppm", "pgm", "pbm", "pam"):
                end = _pnm_end(fh, size)
            elif fmt == "tga":
                end = _tga_end(fh, size)
            elif fmt == "pcx":
                end = _pcx_end(fh, size)
            elif fmt == "exr":
                end = _exr_end(fh, size)
            elif fmt == "hdr":
                end = _hdr_end(fh, size)
            elif fmt == "sgi":
                end = _sgi_end(fh, size)
            elif fmt == "sunrast":
                end = _sunrast_end(fh, size)
            elif fmt == "dds":
                end = _dds_end(fh, size)
            elif fmt in ("xbm", "xpm"):
                end = _xbm_xpm_end(fh, size)
            elif fmt == "jpegls" and head[:2] == b"\xff\xd8":
                end = _jpeg_end(fh, size)
            elif fmt == "svg" and head[:2] == b"\x1f\x8b":
                import gzip as _gzip
                with open(path, "rb") as raw:
                    data = raw.read()
                try:
                    _gzip.decompress(data)
                except Exception:
                    return None
                # A second gzip member or junk after the first
                # stream is trailing data decompress() would
                # silently accept as another member.
                import zlib as _zlib
                decomp = _zlib.decompressobj(31)
                decomp.decompress(data)
                return len(decomp.unused_data.strip(
                    b" \t\r\n\x00")) or 0
            if end is None or end >= size:
                return 0 if end is not None else None
            fh.seek(end)
            # Stripped length of the rest, streamed: appended
            # trailing data can be gigabytes and was read whole
            # (plus a stripped copy) just to count it.
            first = last = None
            offset = 0
            while True:
                chunk = fh.read(1 << 20)
                if not chunk:
                    break
                stripped = chunk.strip(b" \t\r\n\x00")
                if stripped:
                    if first is None:
                        first = offset + (
                            len(chunk)
                            - len(chunk.lstrip(b" \t\r\n\x00")))
                    last = offset + len(
                        chunk.rstrip(b" \t\r\n\x00"))
                offset += len(chunk)
            return (last - first) if first is not None else 0
    except OSError:
        return None


def diff_images(path_a, path_b, out_diff=None, max_mean_diff=2.0):
    """Diff two images, alpha- and animation-aware.

    Both sides are decoded (EXIF autorotation applied) and compared
    at the larger side's sampled size: scaling B down to a thumbnail
    A let a 64px white reference "match" a 1024px checkerboard
    (mean 0), while the swapped pair differed by 122. Downscaling
    is area-averaged, not nearest-neighbour: neighbour sampling at
    a 4x stride never looked at 3/4 of the pixels, so inverting
    every 4th column of a 1280px image (25% of pixels) measured
    mean 0 / identical. Animated sides are sampled across their
    duration and compared frame by frame; a still compared
    against an animation must match every sampled frame.
    mean_diff is the worst sampled frame's mean per-pixel
    difference (0-255; max of luma and mean channel diff, over
    black/white compositing), changed_fraction the worst frame's
    share of visibly changed pixels, sampled_dimensions the size
    the comparison actually ran at; ok when
    mean_diff <= max_mean_diff. identical is claimed only when
    the comparison ran at full size on both sides.
    """
    ev = {"type": "image-diff", "ok": False,
          "path": os.path.abspath(path_a), "path_b": os.path.abspath(path_b),
          "max_mean_diff": max_mean_diff}
    for label, p in (("before", path_a), ("after", path_b)):
        if not os.path.isfile(p):
            ev["error"] = f"file not found: {p}"
            return ev
        size = os.path.getsize(p)
        if size > MAX_IMAGE_BYTES:
            # Ancillary payload is not proof: a 65MiB tEXt side
            # PASSed the diff while carrying bytes no verdict
            # judged (same 64MiB cap as image/screenshot).
            ev["error"] = (
                f"{label} image is {size} bytes, over the "
                f"{MAX_IMAGE_BYTES // (1024 * 1024)}MiB image "
                f"limit; strip ancillary chunks (tEXt/iTXt/EXIF/"
                f"XMP) or shrink the image")
            return ev
    if not _ffmpeg():
        ev["error"] = "ffmpeg not found on PATH"
        return ev
    # Decode both sides concurrently: B speculatively at max_dim
    # (its sampled size only depends on the target when the aspects
    # differ). The speculative B is used only when every frame
    # already has A's sampled size -- same input/output dims and
    # area flags, so the pixels are identical to a target_size
    # decode; otherwise B is re-decoded at the target, exactly as
    # the sequential form did. Evidence/error shape is unchanged:
    # when A fails, B's speculative result is discarded unseen.
    with ThreadPoolExecutor(max_workers=2,
                            thread_name_prefix="showproof-diff") as pool:
        # animated_max_dim: diff's identical verdict requires a
        # full-size comparison, so an animation inside the 320px
        # budget must actually decode at full size -- the default
        # 192px animation cap made even a 200px GIF diffed against
        # itself a sampled match, never identical.
        future_a = pool.submit(decode_image_frames, path_a,
                               max_frames=12, max_dim=320,
                               scale_flags="area",
                               animated_max_dim=320)
        future_b = pool.submit(decode_image_frames, path_b,
                               max_frames=12, max_dim=320,
                               scale_flags="area",
                               animated_max_dim=320)
        head_a = future_a.result()
        speculative_b = future_b.result()
    ev["dimensions_a"] = [head_a["width"], head_a["height"]]
    ev["animated_a"] = head_a["animated"]
    if not head_a["ok"]:
        ev["error"] = f"before image: {head_a.get('error', 'decode failed')}"
        ev["dimensions_b"] = [0, 0]
        ev["same_dimensions"] = False
        return ev
    target = (head_a["frames"][0][0], head_a["frames"][0][1])
    if speculative_b["ok"] and speculative_b["frames"]:
        size_b = (speculative_b["frames"][0][0],
                  speculative_b["frames"][0][1])
        if size_b[0] * size_b[1] > target[0] * target[1]:
            # Compare at the larger sampled size (see docstring):
            # upscale A instead of shrinking B's detail away.
            target = size_b
            head_b = speculative_b
            head_a = decode_image_frames(path_a, max_frames=12,
                                         max_dim=320,
                                         target_size=target,
                                         scale_flags="area")
            if not head_a["ok"]:
                ev["error"] = (f"before image: "
                               f"{head_a.get('error', 'decode failed')}")
                ev["dimensions_b"] = [head_b["width"],
                                      head_b["height"]]
                ev["animated_b"] = head_b["animated"]
                ev["same_dimensions"] = (
                    ev["dimensions_a"] == ev["dimensions_b"])
                return ev
        elif all((w, h) == target
                 for w, h, _ in speculative_b["frames"]):
            head_b = speculative_b
        else:
            head_b = decode_image_frames(path_b, max_frames=12,
                                         max_dim=320,
                                         target_size=target,
                                         scale_flags="area")
    else:
        head_b = decode_image_frames(path_b, max_frames=12, max_dim=320,
                                     target_size=target,
                                     scale_flags="area")
    ev["dimensions_b"] = [head_b["width"], head_b["height"]]
    ev["animated_b"] = head_b["animated"]
    ev["same_dimensions"] = ev["dimensions_a"] == ev["dimensions_b"]
    if not head_b["ok"]:
        ev["error"] = f"after image: {head_b.get('error', 'decode failed')}"
        return ev
    frames_a, frames_b = head_a["frames"], head_b["frames"]
    ev["frames_compared"] = max(len(frames_a), len(frames_b))
    ev["blank_a"] = _frames_look_blank(frames_a)
    ev["blank_b"] = _frames_look_blank(frames_b)
    means, worst, worst_diff, changed = [], 0.0, None, 0.0
    for idx in range(ev["frames_compared"]):
        # Pair by normalized timeline position, not raw index:
        # a 2-frame and a 4-frame rendering of the same timeline
        # (content,content,blank,blank) paired index-wise compared
        # content against blank and measured a huge diff.
        frame_a = frames_a[min(
            len(frames_a) - 1, idx * len(frames_a)
            // ev["frames_compared"])]
        frame_b = frames_b[min(
            len(frames_b) - 1, idx * len(frames_b)
            // ev["frames_compared"])]
        mean, frame_worst, diff, frame_changed = _frame_diff_stats(
            frame_a, frame_b)
        means.append(mean)
        changed = max(changed, frame_changed)
        if frame_worst > worst:
            worst = frame_worst
        if worst_diff is None or mean == max(means):
            worst_diff = (frame_a[0], frame_a[1], diff)
    ev["mean_diff"] = round(max(means), 3)
    ev["max_diff"] = round(float(worst), 3)
    ev["changed_fraction"] = round(changed, 6)
    ev["sampled_dimensions"] = [frames_a[0][0], frames_a[0][1]]
    sig_a = _color_profile_signature(path_a)
    sig_b = _color_profile_signature(path_b)
    # A profile/gamma tag on one side and none (or a different
    # form) on the other renders differently in a colour-managed
    # viewer even across formats; two untagged files do not.
    ev["color_profile_differs"] = bool(
        (sig_a and sig_a[1]) or (sig_b and sig_b[1])) \
        and sig_a != sig_b
    # Embedded preview thumbnails are what file managers show:
    # identical main pixels with different EXIF/JFIF previews
    # are not the same image to a reviewer browsing the bundle.
    thumb_a = _embedded_thumbnail_signature(path_a)
    thumb_b = _embedded_thumbnail_signature(path_b)
    ev["embedded_thumbnail_differs"] = bool(
        thumb_a or thumb_b) and thumb_a != thumb_b
    # Pixel aspect is display shape: identical pixels at SAR
    # 2:1 display twice as wide as at 1:1 (PNG pHYs, JFIF
    # density, GIF aspect, TIFF resolution, BMP ppm, AVIF
    # pasp). The decoder ignores it; honouring viewers do not.
    ev["sample_aspect_ratio_a"] = head_a.get(
        "sample_aspect_ratio")
    ev["sample_aspect_ratio_b"] = head_b.get(
        "sample_aspect_ratio")
    aspect_a = _display_aspect(
        head_a.get("stored_width") or ev["dimensions_a"][0],
        head_a.get("stored_height") or ev["dimensions_a"][1],
        ev["sample_aspect_ratio_a"],
        swapped=head_a.get("orientation") in (5, 6, 7, 8)
        or abs(head_a.get("rotation") or 0) % 180 == 90)
    aspect_b = _display_aspect(
        head_b.get("stored_width") or ev["dimensions_b"][0],
        head_b.get("stored_height") or ev["dimensions_b"][1],
        ev["sample_aspect_ratio_b"],
        swapped=head_b.get("orientation") in (5, 6, 7, 8)
        or abs(head_b.get("rotation") or 0) % 180 == 90)
    ev["display_aspect_ratio_a"] = round(aspect_a, 6) \
        if aspect_a else None
    ev["display_aspect_ratio_b"] = round(aspect_b, 6) \
        if aspect_b else None
    # Pixel aspect is the SAR alone, not the display aspect:
    # comparing display aspects flagged every pair whose stored
    # dimensions merely differ (120x120 vs 160x120, both square
    # pixels) as non-square-pixel lies, so a same_dimensions:
    # false claim that should pass failed on "pixel aspect".
    # A missing SAR is square pixels; a 90-degree orientation
    # inverts the effective SAR with the axes.
    def _effective_sar(head, sar):
        ratio = sar[0] / sar[1] if sar and sar[0] > 0 \
            and sar[1] > 0 else 1.0
        if head.get("orientation") in (5, 6, 7, 8) \
                or abs(head.get("rotation") or 0) % 180 == 90:
            ratio = 1.0 / ratio
        return ratio
    sar_a = _effective_sar(head_a, ev["sample_aspect_ratio_a"])
    sar_b = _effective_sar(head_b, ev["sample_aspect_ratio_b"])
    ev["pixel_aspect_differs"] = abs(sar_a / sar_b - 1.0) > 0.005
    ev["frames_total_a"] = head_a.get("frames_total")
    ev["frames_total_b"] = head_b.get("frames_total")
    ev["duration_a"] = round(head_a.get("duration") or 0.0, 3)
    ev["duration_b"] = round(head_b.get("duration") or 0.0, 3)
    ev["loop_a"] = head_a.get("loop")
    ev["loop_b"] = head_b.get("loop")
    # Identical means same pixels at the same size, compared at
    # full size: a thumbnail and its upscale are not identical
    # however small the mean, neither are animations with
    # different frame counts, and a pair that only matches after
    # downscaling to the sampled size is a sampled match, not
    # identity (the receipt records sampled_dimensions).
    # An animation is its timing too: the same frames at 100x the
    # duration, looped forever vs once, or padded with duplicate
    # frames to a different frame count sampled to the same
    # pictures and measured identical. Identical animated images
    # must agree on frame total, duration, and loop count (an
    # unknown on either side is not agreement).
    if head_a["animated"] or head_b["animated"]:
        animation_same = bool(
            head_a["animated"] and head_b["animated"]
            and ev["frames_total_a"] is not None
            and ev["frames_total_a"] == ev["frames_total_b"]
            and ev["duration_a"] > 0 and ev["duration_b"] > 0
            and abs(ev["duration_a"] - ev["duration_b"])
            <= max(0.05, 0.02 * max(ev["duration_a"],
                                    ev["duration_b"]))
            and ev["loop_a"] is not None
            and ev["loop_a"] == ev["loop_b"])
    else:
        animation_same = True
    ev["pages_a"] = head_a.get("pages")
    ev["pages_b"] = head_b.get("pages")
    # A multi-page TIFF decodes page 1 only: pages past the first
    # were not compared, so identical is not claimable however
    # clean page 1 matches (it measured identical to a
    # single-page file with a different page 2).
    # Sampling is not identity either: a 100-frame GIF differing
    # only in frame 50 compared 12 sampled frames, measured mean
    # 0, and claimed identical. Every frame must have been
    # compared (frames_total is known-equal here via
    # animation_same; stills compare their one frame).
    frames_all_compared = not (
        head_a["animated"] or head_b["animated"]) or (
        ev["frames_total_a"] is not None
        and ev["frames_compared"] >= ev["frames_total_a"]
        and ev["frames_total_b"] is not None
        and ev["frames_compared"] >= ev["frames_total_b"])
    ev["identical"] = ev["mean_diff"] == 0.0 and worst == 0 \
        and ev["same_dimensions"] \
        and ev["sampled_dimensions"] == ev["dimensions_a"] \
        and not ev["color_profile_differs"] \
        and not ev["embedded_thumbnail_differs"] \
        and not ev["pixel_aspect_differs"] \
        and animation_same \
        and frames_all_compared \
        and not (ev["pages_a"] or 1) > 1 \
        and not (ev["pages_b"] or 1) > 1 \
        and len(frames_a) == len(frames_b)
    ev["ok"] = ev["mean_diff"] <= max_mean_diff
    if out_diff and worst_diff:
        try:
            # Hash the bytes written, not the path afterwards:
            # the diff name is predictable, so re-hashing the
            # path pins whatever a sibling swapped in between.
            ev["diff_image_sha256"] = _write_png_rgba(
                out_diff, worst_diff[0], worst_diff[1],
                worst_diff[2])
            ev["diff_image"] = os.path.abspath(out_diff)
        except OSError as exc:
            ev["diff_image_error"] = str(exc)
    return ev


# ---------------------------------------------------------------- video

def extract_frame(video, out_png, at_seconds=None):
    """Extract one frame (default: midpoint) as PNG evidence."""
    ev = _base("video-frame", video)
    ffmpeg = _ffmpeg()
    if not ffmpeg:
        ev["error"] = "ffmpeg not found on PATH"
        return ev
    probe = probe_media(video)
    if not probe.get("ok"):
        ev["error"] = probe.get("error", "probe failed")
        return ev
    duration = probe.get("duration", 0)
    # Seeking exactly to the container duration lands past the
    # last frame and ffmpeg writes nothing; clamp inside it.
    last = max(0.0, duration - 0.1) if duration else 0.0
    at = duration / 2 if at_seconds is None \
        else max(0.0, min(at_seconds, last))
    os.makedirs(os.path.dirname(os.path.abspath(out_png)), exist_ok=True)
    proc = _run([ffmpeg, "-hide_banner", "-nostats", "-y", "-ss", f"{at:.3f}",
                 "-i", video, "-frames:v", "1", out_png], timeout=120)
    if proc.returncode != 0 or not os.path.isfile(out_png):
        ev["error"] = "frame extract failed: " + proc.stderr.strip()[-200:]
        return ev
    frame = image_stats(out_png)
    ev.update(ok=frame["ok"], frame=os.path.abspath(out_png), at_seconds=round(at, 3),
              duration=round(duration, 3), width=probe.get("width", 0),
              height=probe.get("height", 0), frame_blank=frame.get("blank"))
    return ev


def contact_sheet(video, out_png, cols=4, rows=3, thumb_width=270):
    """Tile evenly-spaced frames into one contact-sheet PNG (ffmpeg tile)."""
    ev = _base("contact-sheet", video)
    ffmpeg = _ffmpeg()
    if not ffmpeg:
        ev["error"] = "ffmpeg not found on PATH"
        return ev
    probe = probe_media(video)
    if not probe.get("ok"):
        ev["error"] = probe.get("error", "probe failed")
        return ev
    duration = probe.get("duration", 0)
    if duration <= 0:
        ev["error"] = "no duration; not a video?"
        return ev
    if cols < 1 or rows < 1 or thumb_width < 16:
        ev["error"] = (f"invalid contact sheet geometry "
                       f"{cols}x{rows} thumb {thumb_width}px")
        return ev
    frames = cols * rows
    fps = frames / duration
    os.makedirs(os.path.dirname(os.path.abspath(out_png)), exist_ok=True)
    vf = (f"fps={fps:.6f},scale={thumb_width}:-2,"
          f"tile={cols}x{rows}:margin=4:padding=4")
    proc = _run([ffmpeg, "-hide_banner", "-nostats", "-y", "-i", video,
                 "-vf", vf, "-frames:v", "1", out_png], timeout=300)
    if proc.returncode != 0 or not os.path.isfile(out_png):
        ev["error"] = "contact sheet failed: " + proc.stderr.strip()[-300:]
        return ev
    sheet = image_stats(out_png)
    ev.update(ok=sheet["ok"], sheet=os.path.abspath(out_png),
              cols=cols, rows=rows, frames=frames,
              duration=round(duration, 3),
              sheet_width=sheet.get("width", 0), sheet_height=sheet.get("height", 0),
              sheet_blank=sheet.get("blank"))
    return ev


def check_video(video, evidence_dir, min_duration=0.5, cols=4, rows=3):
    """Video evidence bundle: probe + contact sheet + sampled frames.

    A correct midpoint still is not proof of a correct video: a
    clip black for 75% of its runtime with content only around
    the middle passed on the midpoint frame plus a contact sheet
    whose few content tiles made the sheet itself non-blank.
    Five frames across the runtime are sampled and a majority
    blank fails, however good the midpoint looks.
    """
    ev = _base("video-check", video)
    probe = probe_media(video)
    if not probe.get("ok"):
        ev["error"] = probe.get("error", "probe failed")
        return ev
    os.makedirs(evidence_dir, exist_ok=True)
    stem = os.path.splitext(os.path.basename(video))[0]
    sheet = contact_sheet(video, os.path.join(evidence_dir, f"{stem}-contact.png"),
                          cols=cols, rows=rows)
    frame = extract_frame(video, os.path.join(evidence_dir, f"{stem}-frame.png"))
    duration = probe.get("duration", 0) or 0
    sampled = []
    if duration > 0:
        for i, frac in enumerate((0.1, 0.3, 0.5, 0.7, 0.9)):
            sample = extract_frame(
                video,
                os.path.join(evidence_dir, f"{stem}-sample{i}.png"),
                at_seconds=duration * frac)
            sampled.append({
                "at_seconds": sample.get("at_seconds"),
                "blank": bool(sample.get("frame_blank", True))
                or not sample.get("ok"),
                # Hash of the sampled PNG itself (the evidence
                # dict's sha256 is the source video's).
                "sha256": (_sha256(sample["frame"])
                           if sample.get("frame")
                           and os.path.isfile(sample["frame"])
                           else None),
            })
    blank_fraction = (sum(s["blank"] for s in sampled) / len(sampled)
                      if sampled else 1.0)
    ev.update(duration=round(duration, 3),
              width=probe.get("width", 0), height=probe.get("height", 0),
              codec=probe.get("codec", ""), fps=probe.get("fps", 0),
              contact_sheet=sheet, frame=frame,
              sampled_frames=sampled,
              sampled_blank_fraction=round(blank_fraction, 3),
              sampled_distinct_frames=len(
                  {s["sha256"] for s in sampled if s["sha256"]}))
    ev["checks"] = {
        "exists": os.path.isfile(video),
        "min_duration": ev["duration"] >= min_duration,
        "has_dimensions": bool(ev["width"] and ev["height"]),
        "contact_sheet_ok": sheet["ok"],
        "frame_not_blank": frame["ok"],
        "sampled_not_mostly_blank": bool(sampled)
        and blank_fraction <= 0.5,
    }
    ev["ok"] = all(ev["checks"].values())
    return ev


# ---------------------------------------------------------------- stamp

_FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
    "C:/Windows/Fonts/arialbd.ttf",
]


def _find_font():
    for candidate in _FONT_CANDIDATES:
        if os.path.isfile(candidate):
            return candidate
    # Last resort: any .ttf under the usual Linux font root.
    for root in ("/usr/share/fonts", "/usr/local/share/fonts"):
        for dirpath, _dirs, files in os.walk(root):
            for name in files:
                if name.lower().endswith(".ttf"):
                    return os.path.join(dirpath, name)
    return None


def stamp_image(path, out_png, verdict, label=""):
    """Burn a PASS (green) / FAIL (red) stamp into the top-left corner.

    Uses ffmpeg drawtext+drawbox. Returns evidence dict; ok=False with
    error if drawtext/font unavailable (caller keeps the unstamped copy).
    Refuses zero-dimension and over-100-megapixel inputs up front."""
    ev = _base("stamped-image", path)
    passed = str(verdict).strip().lower() in ("pass", "passed", "ok", "true")
    text = ("PASS" if passed else "FAIL") + (f"  {label}" if label else "")
    ev.update(verdict="PASS" if passed else "FAIL", label=label)
    ffmpeg = _ffmpeg()
    if not ffmpeg:
        ev["error"] = "ffmpeg not found on PATH"
        return ev
    if not os.path.isfile(path):
        ev["error"] = f"file not found: {path}"
        return ev
    header = image_dimensions(path)
    probe = probe_media(path)
    width = (header or {}).get("width") or probe.get("width", 0)
    height = (header or {}).get("height") or probe.get("height", 0)
    if not width or not height:
        ev["error"] = "image has zero/unreadable dimensions; not stamping"
        return ev
    if width * height > MAX_IMAGE_PIXELS:
        ev["error"] = (f"image is {width}x{height} (over "
                       f"{MAX_IMAGE_PIXELS // 1_000_000} megapixels); "
                       f"too large to stamp safely")
        return ev
    fontsize = max(20, min(64, width // 18))
    color = "0x1a7f37" if passed else "0xb00020"
    font = _find_font()
    ev["font"] = font
    # textfile avoids drawtext escaping pitfalls with arbitrary labels.
    fd, textfile = tempfile.mkstemp(suffix=".txt", prefix="showproof-stamp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        box_w = int(min(width - 24, len(text) * fontsize * 0.66 + 36))
        draw = (f"drawbox=x=12:y=12:w={box_w}:h={fontsize + 24}:"
                f"color={color}@0.88:t=fill,"
                f"drawtext=textfile='{textfile}':x=24:y=24:"
                f"fontsize={fontsize}:fontcolor=white")
        if font:
            draw += f":fontfile='{font}'"
        os.makedirs(os.path.dirname(os.path.abspath(out_png)), exist_ok=True)
        proc = _run([ffmpeg, "-hide_banner", "-nostats", "-y", "-i", path,
                     "-vf", draw, "-frames:v", "1", out_png], timeout=120)
    finally:
        if os.path.exists(textfile):
            os.unlink(textfile)
    if proc.returncode != 0 or not os.path.isfile(out_png):
        ev["error"] = "stamp failed: " + proc.stderr.strip()[-300:]
        return ev
    ev.update(ok=True, stamped=os.path.abspath(out_png),
              stamped_bytes=os.path.getsize(out_png))
    return ev
