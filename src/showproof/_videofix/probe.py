"""ffprobe wrapper: one structured read of a media file."""
from __future__ import annotations

import copy
import json
import math
import os
import re
import struct
import subprocess
import threading
from dataclasses import dataclass, field

from ..toolpath import safe_env, safe_which


class ToolMissing(RuntimeError):
    pass


# Dispositions that mark a "video" stream as not the picture a
# player shows: cover art, timed-thumbnail sprite tracks, a still
# image, and a dependent (stereo second-eye) view. Judging one as
# the video let a moving thumbnail/dependent track cover for a
# black main picture when it carried the default flag (loop-124),
# the same fake-PASS shape as attached_pic cover art (loop-54).
NON_PICTURE_DISPOSITIONS = ("attached_pic", "timed_thumbnails",
                            "still_image", "dependent")


def is_picture_stream(stream: dict) -> bool:
    disposition = stream.get("disposition") or {}
    return stream.get("codec_type") == "video" and not any(
        disposition.get(name) for name in NON_PICTURE_DISPOSITIONS)


def video_streams(data: dict) -> list:
    """Real video streams (cover art / thumbnails excluded)."""
    return [s for s in (data or {}).get("streams", [])
            if is_picture_stream(s)]


def selected_video_stream(data: dict):
    """The video stream a player shows, or None.

    Players honour the disposition ``default`` flag; judging the
    first stream instead let a file carry a legit moving stream 0
    for the checker while every player showed the black/static
    default stream 1 (loop-54). First default wins when several
    are marked; no default falls back to the first stream, which
    is also what ffmpeg's ``0:v`` selects. Every leg (spec,
    frame, freeze/black/motion) must judge this one stream."""
    streams = video_streams(data)
    if not streams:
        return None
    for stream in streams:
        if (stream.get("disposition") or {}).get("default"):
            return stream
    return streams[0]


def audio_streams(data: dict) -> list:
    return [s for s in (data or {}).get("streams", [])
            if s.get("codec_type") == "audio"]


def selected_audio_ordinal(data: dict):
    """Ordinal (among audio streams) of the judged stream, or None.

    The disposition-default stream a player plays, else the first
    -- the same selection selected_audio_stream makes, expressed
    in the claim's ``audio_stream`` numbering (loop-96)."""
    streams = audio_streams(data)
    if not streams:
        return None
    for ordinal, stream in enumerate(streams):
        if (stream.get("disposition") or {}).get("default"):
            return ordinal
    return 0


def selected_audio_stream(data: dict):
    """The audio stream a player plays, or None.

    Same rule as the video stream (loop-92): judging the first
    audio stream let a loud non-default AAC track satisfy
    ``audio_codec: aac`` while every player played the silent
    default Opus track. First default wins; no default falls
    back to the first stream."""
    streams = audio_streams(data)
    if not streams:
        return None
    for stream in streams:
        if (stream.get("disposition") or {}).get("default"):
            return stream
    return streams[0]


def subtitle_streams(data: dict) -> list:
    return [s for s in (data or {}).get("streams", [])
            if s.get("codec_type") == "subtitle"]


def selected_subtitle_stream(data: dict):
    """The subtitle stream a player shows, or None.

    Default-flagged first, else the first track -- the same rule
    as picture/audio. Judging the best track instead would let a
    full non-default track cover for the empty default track a
    player actually displays (loop-124)."""
    streams = subtitle_streams(data)
    if not streams:
        return None
    for stream in streams:
        if (stream.get("disposition") or {}).get("default"):
            return stream
    return streams[0]


def container_span(data: dict) -> float:
    """Container duration as a span, in seconds (0 = unknown).

    Most muxers report a span, but Matroska/ASF report the END
    timestamp: a 6s clip muxed with a 3600s timestamp offset
    probed as duration 3606 / start 3599.989, satisfying
    min_duration 3000 and sending every sample seek an hour
    past the picture (loop-92). MPEG-TS with the same offset
    reports the honest 6.01 span, so the correction is
    format-scoped, never a blanket start subtraction."""
    fmt = (data or {}).get("format", {})
    duration = _finite_number(fmt.get("duration"))
    if not duration:
        return 0.0
    tokens = {t.strip() for t in
              str(fmt.get("format_name") or "").split(",")}
    if tokens & {"matroska", "webm", "asf"}:
        start = _finite_number(fmt.get("start_time"))
        if 0 < start < duration:
            return duration - start
    return duration


def _duration_tag_end(stream: dict) -> float:
    """End timestamp from a Matroska DURATION tag, or 0.

    ffprobe reports no stream duration for Matroska/WebM, but
    the muxer writes a per-stream DURATION tag holding the
    stream's END timestamp (a 3s picture starting at 0.023s
    tags 00:00:03.023000000). Without it every stream-span leg
    read "unknown" on MKV/WebM and skipped: a 0.2s audio track
    under 6s of picture in an .mkv satisfied has_audio (the
    .mp4 twin's stream duration exposed it), and a short
    picture's tail leg never ran (loop-308)."""
    tags = stream.get("tags") or {}
    raw = ""
    for key, value in tags.items():
        if str(key).lower() == "duration":
            raw = str(value or "").strip()
            break
    if not raw:
        return 0.0
    parts = raw.split(":")
    if len(parts) > 3:
        return 0.0
    try:
        values = [float(part) for part in parts]
    except ValueError:
        return 0.0
    if any(value != value or abs(value) == float("inf")
           or value < 0 for value in values):
        return 0.0
    if len(values) > 1 and any(value >= 60
                               for value in values[1:]):
        return 0.0
    end = 0.0
    for value in values:
        end = end * 60 + value
    return end


def stream_span(stream: dict, fmt_start: float = 0.0):
    """(start, duration) of one stream, container-relative.

    Start is relative to the container start (TS PCR offsets
    are not a head gap), clamped at 0. Duration is the stream
    duration when ffprobe reports one, else derived from the
    Matroska DURATION end tag; 0 = unknown, and coverage legs
    skip the tail rather than fail a container that does not
    say (loop-308)."""
    try:
        start_abs = float((stream or {}).get("start_time") or 0)
    except (TypeError, ValueError):
        start_abs = 0.0
    if start_abs != start_abs or abs(start_abs) == float("inf"):
        start_abs = 0.0
    start = max(0.0, start_abs - (fmt_start or 0.0))
    duration = _finite_number((stream or {}).get("duration"))
    if not duration:
        end = _duration_tag_end(stream or {}) - (fmt_start or 0.0)
        if end > start:
            duration = end - start
    return start, duration


_VIDEO_EXT_FORMATS = {
    ".mp4": {"mov", "mp4", "m4a", "3gp", "3g2", "mj2"},
    ".m4v": {"mov", "mp4", "m4a", "3gp", "3g2", "mj2"},
    ".mov": {"mov", "mp4", "m4a", "3gp", "3g2", "mj2"},
    ".3gp": {"mov", "mp4", "m4a", "3gp", "3g2", "mj2"},
    ".3g2": {"mov", "mp4", "m4a", "3gp", "3g2", "mj2"},
    ".f4v": {"mov", "mp4", "m4a", "3gp", "3g2", "mj2"},
    ".mkv": {"matroska", "webm"},
    ".webm": {"matroska", "webm"},
    ".avi": {"avi"}, ".divx": {"avi"},
    ".ts": {"mpegts"}, ".mts": {"mpegts"}, ".m2ts": {"mpegts"},
    ".mpg": {"mpeg"}, ".mpeg": {"mpeg"}, ".m2v": {"mpeg"},
    ".vob": {"mpeg"},
    ".wmv": {"asf"}, ".asf": {"asf"},
    ".flv": {"flv"},
    ".ogv": {"ogg"}, ".ogg": {"ogg"}, ".ogx": {"ogg"},
    ".3gpp": {"mov", "mp4", "m4a", "3gp", "3g2", "mj2"},
    ".qt": {"mov", "mp4", "m4a", "3gp", "3g2", "mj2"},
    ".rm": {"rm"}, ".rmvb": {"rm"},
    ".mxf": {"mxf"}, ".dv": {"dv"}, ".swf": {"swf"},
    # Animated/still image names are honest only for that image
    # format: an MP4 renamed .gif/.png scored post-ready and
    # passed the video check (loop-217), while a real GIF/WebP
    # animation or PNG still keeps its name.
    ".gif": {"gif"},
    ".webp": {"webp", "webp_pipe", "image2"},
    ".apng": {"apng", "image2"},
    ".png": {"png_pipe", "image2"},
    ".jpg": {"jpeg_pipe", "image2", "mjpeg"},
    ".jpeg": {"jpeg_pipe", "image2", "mjpeg"},
    ".bmp": {"bmp_pipe", "image2"},
    ".tif": {"tiff_pipe", "image2"},
    ".tiff": {"tiff_pipe", "image2"},
}

# Names that are not video at all: a picture-carrying file under
# an audio/playlist/lyrics name is a lie whatever container it
# really is (an MP4 renamed .mp3/.m4a/.wav scored 100
# post-ready, loop-217; the audio check judges the mirror lie).
# .ogg stays in the table above -- Ogg legitimately carries
# Theora video. A cover-art-only audio file never reaches here:
# it has no picture stream to judge.
_NON_VIDEO_EXTS = {
    ".mp3", ".m4a", ".m4b", ".m4p", ".m4r", ".aac", ".wav",
    ".wave", ".flac", ".opus", ".oga", ".spx", ".wma", ".aif",
    ".aiff", ".aifc", ".ape", ".wv", ".amr", ".awb", ".gsm",
    ".ra", ".ac3", ".eac3", ".ec3", ".dts", ".dtshd", ".mp2",
    ".mp1", ".mpa", ".tta", ".dsf", ".mpc", ".tak", ".shn",
    ".oma", ".mlp", ".thd", ".mid", ".midi", ".m3u", ".m3u8",
    ".cue", ".lrc", ".3ga", ".w64", ".voc", ".rf64",
}


def video_extension_mismatch(path, format_name, video_codec,
                             audio_codec=""):
    """Failure text when a known video extension lies about format.

    A Matroska file renamed .mp4 satisfied duration/codec/spec
    while extension-trusting players and uploaders reject or
    misread it (loop-92); it also scored post-ready, because the
    score had no container leg and recorded no container/codec
    evidence at all (loop-156). ffprobe reports Matroska and
    WebM under one format_name, so .webm is judged by codecs
    too: WebM carries VP8/VP9/AV1 video and Vorbis/Opus audio,
    never H.264 or AAC (a Matroska-muxed VP9+AAC file named
    .webm scored 100, loop-217). Audio/playlist names on a
    picture-carrying file and image names on a video container
    are lies of the same shape. Shared by the video check and
    the score so the two cannot drift."""
    ext = os.path.splitext(path)[1].lower()
    if ext in _NON_VIDEO_EXTS:
        return (f"video format is {format_name or 'unknown'} "
                f"({video_codec}) but the file is named {ext} "
                f"({path}), an audio name that carries no "
                f"picture; rename it to match its actual format "
                f"or convert it -- extension-trusting players "
                f"would read the wrong format")
    want = _VIDEO_EXT_FORMATS.get(ext)
    if want is None or not format_name:
        return None
    tokens = {t.strip() for t in str(format_name).split(",")}
    webm_codec_lie = ext == ".webm" and (
        str(video_codec or "").lower()
        not in ("vp8", "vp9", "av1")
        or (audio_codec and str(audio_codec).lower()
            not in ("vorbis", "opus")))
    if tokens & want and not webm_codec_lie:
        return None
    return (f"video format is {format_name} ({video_codec}) but "
            f"the file is named {ext} ({path}); rename it to "
            f"match its actual format or convert it -- "
            f"extension-trusting players would read the wrong "
            f"format")


def mp4_faststart(path: str, format_name: str = ""):
    """True when moov precedes mdat, False when it follows, else
    None (not MP4/MOV, or no moov/mdat found). Evidence only:
    a moov-at-end file plays, it just cannot start streaming
    until the index downloads -- the receipt should say which
    it proved (loop-156). Bounded top-level box walk."""
    tokens = {t.strip() for t in str(format_name or "").split(",")}
    if format_name and not tokens & {"mov", "mp4", "m4a", "3gp",
                                      "3g2", "mj2"}:
        return None
    try:
        fh = open(path, "rb")
    except OSError:
        return None
    with fh:
        try:
            file_size = os.fstat(fh.fileno()).st_size
            pos, count = 0, 0
            while pos + 8 <= file_size and count < 512:
                count += 1
                fh.seek(pos)
                header = fh.read(16)
                if len(header) < 8:
                    return None
                size = struct.unpack(">I", header[:4])[0]
                kind = header[4:8]
                if kind == b"moov":
                    return True
                if kind == b"mdat":
                    return False
                if size == 1:
                    if len(header) < 16:
                        return None
                    size = struct.unpack(">Q", header[8:16])[0]
                elif size == 0:
                    return None
                if size < 8:
                    return None
                pos += size
        except (OSError, struct.error):
            return None
    return None


_ALPHA_PIX_FMTS = ("yuva", "rgba", "bgra", "argb", "abgr", "gbrap",
                   "ya8", "ya16", "ayuv", "pal8")


def pix_fmt_has_alpha(pix_fmt: str) -> bool:
    """True when the pixel format carries an alpha channel.

    An alpha=0 video is invisible in every player, but its hidden
    RGB is textured and moving: decoded without alpha it passed
    blank, not_static, frozen, black and visual-change legs
    (loop-54). Callers must composite/premultiply before judging.
    """
    fmt = (pix_fmt or "").lower()
    return fmt.startswith(_ALPHA_PIX_FMTS)


# Decoder-error lines in ffmpeg stderr. A mid-stream-corrupt file
# decodes with exit 0 and a full-length timestamp (error
# concealment fills the gaps), so every leg judged the concealed
# picture and a file with a fifth of its bytes flipped scored
# 92 post-ready (loop-257). The errors were in stderr all along;
# count them. Patterns are decoder phrases, not generic "error"
# (metadata/scdet lines and container warnings must not count).
_DECODE_ERROR_RE = re.compile(
    r"error while decoding|concealing \d+ .*errors"
    r"|error submitting packet to decoder|invalid nal"
    r"|error splitting the input|failed to parse header of nalu"
    r"|\bno frame!|corrupt input|decode_slice_header error"
    r"|reference picture missing|mmco: unref short failure"
    r"|failed to decode frame|error decoding|invalid data found"
    r" when processing input|decoding error|corrupt frame",
    re.IGNORECASE)


def count_decode_errors(stderr_text: str) -> int:
    """Video decoder error lines in ffmpeg stderr (loop-257)."""
    if not stderr_text:
        return 0
    return len(_DECODE_ERROR_RE.findall(stderr_text))


def _finite_number(value) -> float:
    try:
        parsed = float(value or 0)
    except (TypeError, ValueError):
        return 0.0
    return parsed if parsed == parsed and abs(parsed) != float("inf") \
        and parsed > 0 else 0.0


def edit_list_presentation(path: str, format_name: str = ""):
    """Longest MP4/MOV edit-list presentation in seconds, or None.

    ffprobe reports the media span, not the edit-list timeline:
    a 3s clip with a repeat/hold/dwell elst presents 6s in
    players (and decodes 6s of frames) while format duration
    stays 3.01s, so min/max_duration, sample seeks and every
    score denominator judged half the presentation (loop-124).
    A trim elst (presentation <= span) is already honoured by
    ffprobe/ffmpeg and stays legal; callers fail only a
    presentation materially longer than the span. Bounded box
    walk: seeks over mdat, caps box/entry counts, never reads
    media payload."""
    tokens = {t.strip() for t in str(format_name or "").split(",")}
    if format_name and not tokens & {"mov", "mp4", "m4a", "3gp",
                                      "3g2", "mj2"}:
        return None
    try:
        fh = open(path, "rb")
    except OSError:
        return None
    with fh:
        try:
            file_size = os.fstat(fh.fileno()).st_size

            def boxes(start, end, depth=0):
                pos, count = start, 0
                while pos + 8 <= end and count < 512:
                    count += 1
                    fh.seek(pos)
                    header = fh.read(16)
                    if len(header) < 8:
                        return
                    size = struct.unpack(">I", header[:4])[0]
                    kind = header[4:8]
                    head = 8
                    if size == 1:
                        if len(header) < 16:
                            return
                        size = struct.unpack(">Q", header[8:16])[0]
                        head = 16
                    elif size == 0:
                        size = end - pos
                    if size < head or pos + size > end:
                        return
                    yield kind, pos + head, pos + size
                    pos += size

            def read_at(pos, count):
                fh.seek(pos)
                return fh.read(count)

            moov = None
            for kind, body, box_end in boxes(0, file_size):
                if kind == b"moov":
                    moov = (body, box_end)
                    break
            if moov is None:
                return None
            timescale = 0
            presentations = []
            for kind, body, box_end in boxes(*moov):
                if kind == b"mvhd":
                    raw = read_at(body, min(32, box_end - body))
                    if len(raw) >= 20:
                        version = raw[0]
                        offset = 20 if version == 1 else 12
                        if len(raw) >= offset + 4:
                            timescale = struct.unpack(
                                ">I", raw[offset:offset + 4])[0]
                elif kind == b"trak":
                    for sub, sub_body, sub_end in boxes(body, box_end):
                        if sub != b"edts":
                            continue
                        for leaf, leaf_body, leaf_end in boxes(
                                sub_body, sub_end):
                            if leaf != b"elst":
                                continue
                            raw = read_at(
                                leaf_body,
                                min(leaf_end - leaf_body, 1 << 20))
                            if len(raw) < 8:
                                continue
                            version = raw[0]
                            entries = struct.unpack(
                                ">I", raw[4:8])[0]
                            if entries > 10000:
                                return None
                            step = 20 if version == 1 else 12
                            total = 0
                            for i in range(entries):
                                at = 8 + i * step
                                if at + step > len(raw):
                                    total = None
                                    break
                                if version == 1:
                                    total += struct.unpack(
                                        ">Q", raw[at:at + 8])[0]
                                else:
                                    total += struct.unpack(
                                        ">I", raw[at:at + 4])[0]
                            if total is not None:
                                presentations.append(total)
            if not timescale or not presentations:
                return None
            return max(presentations) / timescale
        except (OSError, struct.error):
            return None


def require(name: str) -> str:
    path = safe_which(name)
    if not path:
        raise ToolMissing(
            f"{name} not found. Install FFmpeg: https://ffmpeg.org/download.html"
        )
    return path


def run(cmd: list[str], timeout: int = 1800) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True,
                          timeout=timeout, env=safe_env())


@dataclass
class MediaInfo:
    path: str
    duration: float = 0.0
    width: int = 0
    height: int = 0
    fps: float = 0.0
    video_codec: str = ""
    audio_codec: str = ""
    has_audio: bool = False
    has_video: bool = False
    rotation: int = 0
    subtitle_streams: list = field(default_factory=list)
    audio_streams: int = 0
    video_stream_index: int | None = None
    audio_stream_index: int | None = None
    audio_stream_indices: list = field(default_factory=list)
    # Ordinal of the judged audio stream among audio streams (the
    # claim's audio_stream numbering), plus per-track census so
    # fix can preserve disposition/rate per track (loop-96).
    audio_stream_ordinal: int | None = None
    audio_default_tracks: list = field(default_factory=list)
    audio_sample_rates: list = field(default_factory=list)
    # Per-track title/name tag ('' when none): the mp4 muxer
    # drops the source 'name' tag on a metadata copy, so fix
    # re-sets it explicitly (loop-137).
    audio_titles: list = field(default_factory=list)
    channels: int = 0
    sample_rate: int = 0          # first audio stream, Hz
    sample_aspect_ratio: str = ""  # coded SAR, e.g. "2:1"; ""/"1:1" = square
    pix_fmt: str = ""
    color_space: str = ""
    color_transfer: str = ""
    color_primaries: str = ""
    container_format: str = ""
    # HDR flavour beyond the transfer tag: "Dolby Vision" /
    # "HDR metadata" from side data or codec tag, "" when none.
    # A DV stream can carry bt709-looking transfer tags while
    # players tone-map it as HDR (loop-124).
    hdr_kind: str = ""
    codec_tag: str = ""
    # Codec profile/level (loop-257): "h264" alone hid High
    # 4:4:4 Predictive / level 6.2 encodes feed decoders reject;
    # recorded in the receipt beside pix_fmt, not judged (the
    # 422/444 chroma warn already names the playable-profile
    # problem, and fix itself emits high444 for odd dimensions).
    video_profile: str = ""
    video_level: int = 0
    # Longest MP4/MOV edit-list presentation (seconds, 0 =
    # none/unknown): sum of elst segment durations. A repeat /
    # hold / dwell edit presents longer than the container span
    # ffprobe reports, and every duration/sample leg judged the
    # shorter span (loop-124).
    edit_presentation: float = 0.0
    # Chapter markers [{start, end, title}] relative to the
    # container start: fix retimes them through dead-air cuts
    # instead of copying the original timeline onto a shorter
    # file (loop-137: unretimed chapters made the fixed file
    # present a 6s edit list over a 4.73s container and broke a
    # passing video check).
    chapters: list = field(default_factory=list)
    subtitle_stream_index: int | None = None
    subtitle_codec: str = ""
    subtitle_default: bool = False
    # Judged subtitle track's language/forced flag: the receipt
    # named only the stream index, so a default track in the
    # wrong language (or a forced-only track) credited captions
    # invisibly (loop-156).
    subtitle_language: str = ""
    subtitle_forced: bool = False
    # Judged audio track's language/title/dispositions: a
    # default audio-description (visual_impaired), commentary
    # or dub track was judged as "the narration" with no
    # evidence naming it, the same invisible-credit shape the
    # subtitle language/forced fields fixed (loop-191).
    # Dispositions are the true flag names, default excluded
    # (the ordinal/index already say which track was judged).
    audio_language: str = ""
    audio_title: str = ""
    audio_dispositions: list = field(default_factory=list)
    # Stream bitrates (0 = container does not say): recorded,
    # not judged -- flat animation legitimately compresses to
    # almost nothing, so no bitrate leg; but a post-ready
    # receipt that never named bitrate hid a starved encode
    # behind a 720x1280 format pass (loop-191).
    video_bit_rate: int = 0
    audio_bit_rate: int = 0
    # Colour range ("tv"/"pc"/"unknown") and field order
    # ("progressive"/"tt"/...): full-range and interlaced files
    # scored identically to limited-range progressive with no
    # evidence naming either (loop-156).
    color_range: str = ""
    field_order: str = ""
    # Stream spans relative to the container start (seconds),
    # from stream duration or the Matroska DURATION end tag
    # (stream_span); duration 0.0 = the container does not say
    # -- coverage then rests on the decoded span analyze
    # measures, never on a guess.
    video_start: float = 0.0
    video_duration: float = 0.0
    audio_start: float = 0.0
    audio_duration: float = 0.0
    raw: dict = field(default_factory=dict)

    @property
    def is_hdr(self) -> bool:
        return (self.color_transfer in ("smpte2084", "arib-std-b67")
                or self.color_primaries == "bt2020"
                or bool(self.hdr_kind))

    @property
    def hdr_transfer(self) -> bool:
        """HDR a player tone-maps (PQ/HLG/DV/metadata), as opposed
        to wide-gamut bt2020 primaries with an SDR transfer."""
        return (self.color_transfer in ("smpte2084", "arib-std-b67")
                or bool(self.hdr_kind))

    def _display_box(self) -> tuple:
        """(width, height) as displayed: SAR stretches coded
        pixels, rotation turns the frame. Coded 720x1280 SAR 2:1
        displays 1440x1280 landscape but scored format PASS as
        9:16 vertical before this (loop-17); coded-vertical
        rotated 90 likewise. A non-right-angle displaymatrix
        (45 degrees) displays its rotated bounding box, near
        square for 16:9 -- unswapped coded dims claimed the
        unrotated aspect (loop-92)."""
        sar = 1.0
        try:
            num, den = (float(p) for p in
                        (self.sample_aspect_ratio or "").split(":"))
            if den and num > 0:
                sar = num / den
        except ValueError:
            sar = 1.0
        w, h = self.width * sar, float(self.height)
        angle = math.radians(abs(self.rotation) % 180)
        cos, sin = abs(math.cos(angle)), abs(math.sin(angle))
        return w * cos + h * sin, w * sin + h * cos

    @property
    def display_width(self) -> float:
        return self._display_box()[0]

    @property
    def display_height(self) -> float:
        return self._display_box()[1]

    @property
    def aspect(self) -> float:
        """Displayed aspect (SAR- and rotation-aware)."""
        h = self.display_height
        return self.display_width / h if h else 0.0

    @property
    def is_vertical(self) -> bool:
        return self.display_height > self.display_width


# One claim probes the same file repeatedly (video-score, then fix's
# re-score, watch iterations). Keyed by file identity (realpath,
# inode, size, mtime_ns, ctime_ns) so a changed file re-probes.
# Callers get a deep copy: MediaInfo/raw are mutable and a caller
# scribbling on its copy must not poison the next probe.
_PROBE_CACHE: dict = {}
_PROBE_LOCK = threading.Lock()

# The raw ffprobe JSON is also wanted by checks.py (video/audio
# checks) and visual.py (image probe), which used to keep their own
# caches and each pay an ffprobe of the same file per claim. One
# shared raw cache here: identical command, identical parsed JSON,
# deep copy out. Only successes are cached; a per-key lock makes
# concurrent first probes of one file singleflight instead of a
# stampede of identical ffprobe processes.
_RAW_PROBE_CACHE: dict = {}
_KEY_LOCKS: dict = {}


def _probe_key(path: str):
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (os.path.realpath(path), st.st_ino, st.st_size,
            st.st_mtime_ns, st.st_ctime_ns)


def key_lock(key):
    """Per-key lock (singleflight for one file, parallel across
    files). Locks are kept for the process; the dict is cleared
    when it grows past 512 entries and none are held."""
    with _PROBE_LOCK:
        lock = _KEY_LOCKS.get(key)
        if lock is None:
            if len(_KEY_LOCKS) > 512 and not any(
                    held.locked() for held in _KEY_LOCKS.values()):
                _KEY_LOCKS.clear()
            lock = threading.Lock()
            _KEY_LOCKS[key] = lock
        return lock


def raw_ffprobe(path: str, timeout: int = 120):
    """(parsed ffprobe JSON | None, stderr detail) for one file.

    Raises subprocess.TimeoutExpired and json.JSONDecodeError like
    the direct subprocess+json.loads form did, so callers keep
    their existing error mapping. Missing ffprobe / unreadable
    file / nonzero exit return (None, detail) instead.
    """
    ffprobe = safe_which("ffprobe")
    if not ffprobe:
        return None, "ffprobe not found on PATH"
    key = _probe_key(path)

    def _run_once():
        try:
            proc = run([
                ffprobe, "-v", "quiet", "-print_format", "json",
                "-show_format", "-show_streams", "-show_chapters",
                path,
            ], timeout=timeout)
        except OSError as exc:
            return None, f"could not run {ffprobe}: {exc}"
        if proc.returncode != 0:
            return None, proc.stderr.strip()
        return json.loads(proc.stdout), ""

    if key is None:  # unstattable (missing): probe uncached, as before
        return _run_once()
    with key_lock(("raw-ffprobe", key)):
        with _PROBE_LOCK:
            hit = _RAW_PROBE_CACHE.get(key)
        if hit is not None:
            return copy.deepcopy(hit), ""
        data, detail = _run_once()
        if data is not None:
            with _PROBE_LOCK:
                if len(_RAW_PROBE_CACHE) > 512:
                    _RAW_PROBE_CACHE.clear()
                _RAW_PROBE_CACHE[key] = copy.deepcopy(data)
        return data, detail


def cached_raw_ffprobe(path: str):
    """Already-cached raw ffprobe JSON for this file, or None.
    Never probes: for callers that only want a hint (duration)
    when some earlier check already paid for it."""
    key = _probe_key(path)
    if key is None:
        return None
    with _PROBE_LOCK:
        hit = _RAW_PROBE_CACHE.get(key)
    return copy.deepcopy(hit) if hit is not None else None


def probe(path: str, audio_stream: int | None = None) -> MediaInfo:
    """Probe one file; ``audio_stream`` (ordinal among audio
    streams) selects the judged audio track explicitly, else the
    disposition-default track a player plays (loop-96)."""
    key = _probe_key(path)
    cache_key = (key, audio_stream) if key is not None else None
    if cache_key is not None:
        with _PROBE_LOCK:
            hit = _PROBE_CACHE.get(cache_key)
        if hit is not None:
            return copy.deepcopy(hit)
    info = _probe_uncached(path, audio_stream=audio_stream)
    if cache_key is not None:
        with _PROBE_LOCK:
            if len(_PROBE_CACHE) > 128:
                _PROBE_CACHE.clear()
            _PROBE_CACHE[cache_key] = copy.deepcopy(info)
    return info


def _probe_uncached(path: str, audio_stream: int | None = None) -> MediaInfo:
    require("ffprobe")
    data, detail = raw_ffprobe(path)
    if data is None:
        raise RuntimeError(
            f"ffprobe failed on {path}: "
            f"{detail[:300] or 'not a readable media file'}")
    info = MediaInfo(path=path, raw=data)
    fmt = data.get("format", {})
    info.duration = container_span(data)
    info.container_format = fmt.get("format_name", "") or ""
    fmt_start = _finite_number(fmt.get("start_time"))
    for chapter in data.get("chapters", []) or []:
        if not isinstance(chapter, dict):
            continue
        start = max(0.0, _finite_number(chapter.get("start_time"))
                    - fmt_start)
        end = max(start, _finite_number(chapter.get("end_time"))
                  - fmt_start)
        if end > start:
            info.chapters.append({
                "start": start, "end": end,
                "title": str((chapter.get("tags") or {})
                             .get("title") or "")})
    selected = selected_video_stream(data)
    selected_index = selected.get("index") if selected else None
    if audio_stream is not None:
        tracks = audio_streams(data)
        if not 0 <= audio_stream < len(tracks):
            raise RuntimeError(
                f"audio_stream {audio_stream} requested but {path} "
                f"has {len(tracks)} audio stream(s)")
        selected_audio = tracks[audio_stream]
    else:
        selected_audio = selected_audio_stream(data)
    selected_audio_index = selected_audio.get("index") \
        if selected_audio else None
    for stream in data.get("streams", []):
        kind = stream.get("codec_type")
        # Cover art is a "video" stream with attached_pic disposition;
        # it is not the video. An mp3 with a cover must not probe as
        # a 200x200 silent film.
        if kind == "video" and not is_picture_stream(stream):
            continue
        if kind == "video" and not info.has_video \
                and stream.get("index") == selected_index:
            info.has_video = True
            info.video_stream_index = stream.get("index")
            info.width = int(stream.get("width", 0) or 0)
            info.height = int(stream.get("height", 0) or 0)
            info.video_codec = stream.get("codec_name", "")
            info.sample_aspect_ratio = \
                stream.get("sample_aspect_ratio", "") or ""
            info.pix_fmt = stream.get("pix_fmt", "") or ""
            info.color_space = stream.get("color_space", "") or ""
            info.color_transfer = stream.get("color_transfer", "") or ""
            info.color_primaries = stream.get("color_primaries", "") or ""
            info.color_range = stream.get("color_range", "") or ""
            info.field_order = stream.get("field_order", "") or ""
            try:
                info.video_bit_rate = int(
                    stream.get("bit_rate") or 0)
            except (TypeError, ValueError):
                info.video_bit_rate = 0
            info.codec_tag = stream.get("codec_tag_string", "") or ""
            info.video_profile = stream.get("profile", "") or ""
            try:
                info.video_level = int(stream.get("level") or 0)
            except (TypeError, ValueError):
                info.video_level = 0
            side_types = " ".join(
                str(side.get("side_data_type", ""))
                for side in stream.get("side_data_list", []) or []
                if isinstance(side, dict)).lower()
            if "dovi" in side_types or info.codec_tag.lower() in (
                    "dvh1", "dvhe", "dva1", "dvav"):
                info.hdr_kind = "Dolby Vision"
            elif "mastering display" in side_types or \
                    "content light level" in side_types:
                info.hdr_kind = "HDR metadata"
            (info.video_start,
             info.video_duration) = stream_span(stream, fmt_start)
            for rate_key in ("avg_frame_rate", "r_frame_rate"):
                rate = stream.get(rate_key, "0/1") or "0/1"
                try:
                    num, den = rate.split("/")
                    info.fps = float(num) / float(den) if float(den) else 0.0
                except (ValueError, ZeroDivisionError):
                    info.fps = 0.0
                # NaN is truthy and every bound comparison against
                # it is False: a "nan/1" rate must read as unknown,
                # never as a rate that satisfies min/max fps.
                if info.fps != info.fps or info.fps in (
                        float("inf"), float("-inf")) or info.fps < 0:
                    info.fps = 0.0
                # A rate past any real camera is a timebase in
                # disguise (90000Hz cover-art r_frame_rate; a
                # patched avg likewise): unknown, not a rate
                # that satisfies every min_fps (loop-92).
                if info.fps > 10000:
                    info.fps = 0.0
                if info.fps:
                    break
            for side in stream.get("side_data_list", []) or []:
                if "rotation" in side:
                    try:
                        info.rotation = int(side["rotation"])
                    except (TypeError, ValueError):
                        pass
            if not info.rotation:
                # Legacy rotate tag (pre-displaymatrix phone clips):
                # checks.py already honoured it, probe did not, so
                # the same file was portrait to one and landscape
                # to the other.
                try:
                    info.rotation = int(
                        (stream.get("tags") or {}).get("rotate", 0))
                except (TypeError, ValueError):
                    info.rotation = 0
            if not info.duration:
                _s, _d = stream_span(stream, fmt_start)
                info.duration = _s + _d
        elif kind == "audio":
            ordinal = info.audio_streams
            info.audio_streams += 1
            info.audio_stream_indices.append(stream.get("index"))
            info.audio_default_tracks.append(bool(
                (stream.get("disposition") or {}).get("default")))
            try:
                info.audio_sample_rates.append(
                    int(stream.get("sample_rate") or 0))
            except (TypeError, ValueError):
                info.audio_sample_rates.append(0)
            tags = stream.get("tags") or {}
            # Older ffmpeg's mp4 muxer drops a stream title
            # outright; the track name then lives only in the
            # hdlr box, probed as handler_name (CI ffmpeg 8.0:
            # title=Spanish vanished, handler_name survived).
            # The muxer's defaults are not a track name.
            handler = str(tags.get("handler_name") or "")
            if handler in ("SoundHandler", "VideoHandler",
                           "SubtitleHandler"):
                handler = ""
            info.audio_titles.append(
                str(tags.get("title") or tags.get("name")
                    or handler or ""))
            # Codec/channels/span describe the judged stream
            # (explicit audio_stream, else disposition-default),
            # not the first one.
            if stream.get("index") == selected_audio_index:
                info.has_audio = True
                info.audio_stream_index = stream.get("index")
                info.audio_stream_ordinal = ordinal
                info.audio_codec = stream.get("codec_name", "")
                info.channels = int(stream.get("channels", 0) or 0)
                try:
                    info.sample_rate = int(stream.get("sample_rate") or 0)
                except (TypeError, ValueError):
                    info.sample_rate = 0
                (info.audio_start,
                 info.audio_duration) = stream_span(
                     stream, fmt_start)
                info.audio_language = str(
                    tags.get("language") or "")
                info.audio_title = str(
                    tags.get("title") or tags.get("name") or "")
                info.audio_dispositions = sorted(
                    name for name, flag in
                    (stream.get("disposition") or {}).items()
                    if flag and name != "default")
                try:
                    info.audio_bit_rate = int(
                        stream.get("bit_rate") or 0)
                except (TypeError, ValueError):
                    info.audio_bit_rate = 0
            if not info.duration:
                _s, _d = stream_span(stream, fmt_start)
                info.duration = _s + _d
        elif kind == "subtitle":
            disposition = stream.get("disposition") or {}
            info.subtitle_streams.append({
                "index": stream.get("index"),
                "codec": stream.get("codec_name", ""),
                "language": (stream.get("tags") or {}).get("language", ""),
                "default": bool(disposition.get("default")),
                "forced": bool(disposition.get("forced")),
            })
    selected_subtitle = selected_subtitle_stream(data)
    if selected_subtitle is not None:
        info.subtitle_stream_index = selected_subtitle.get("index")
        info.subtitle_codec = selected_subtitle.get("codec_name", "") or ""
        info.subtitle_default = bool(
            (selected_subtitle.get("disposition") or {}).get("default"))
        info.subtitle_forced = bool(
            (selected_subtitle.get("disposition") or {}).get("forced"))
        info.subtitle_language = str(
            (selected_subtitle.get("tags") or {}).get("language")
            or "")
    presentation = edit_list_presentation(path, info.container_format)
    if presentation:
        info.edit_presentation = presentation
    if not info.has_video:
        raise RuntimeError(f"{path} has no video stream; slopgone works on video files")
    return info
