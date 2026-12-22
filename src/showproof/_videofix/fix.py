"""The fix pipeline: cut dead air, reframe, caption, loudness, export.

One ffmpeg graph does the whole job so we encode once:
  trim/concat keep-segments -> scale/pad to 1080x1920 -> ASS captions
  -> two-pass loudnorm (measured values from analyze) -> H.264/AAC faststart
"""
from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass

from .analyze import Analysis, Segment
from .captions import build_ass, cues_to_words
from .probe import require, run


@dataclass
class FixOptions:
    width: int = 1080
    height: int = 1920
    reframe: str = "blur"        # blur | crop | none
    cut_silence: bool = True
    keep_padding: float = 0.12   # seconds of air kept around speech
    min_gap_cut: float = 0.45    # only cut gaps at least this long
    loudness: bool = True
    target_lufs: float = -14.0
    target_tp: float = -1.0  # true-peak ceiling, dBTP (loudnorm TP)
    sample_rate: int = 0     # 0 = preserve source rate (AAC-clamped)
    channels: int = 0        # 0 = preserve; 1/2 = claimed mono/stereo
    # Audio track ordinal loudnorm applies to; None = the judged
    # track (explicit claim selection baked into the probe, else
    # disposition-default). Defaulting to 0 loudnormed a loud
    # non-default track while the silent default track players
    # play stayed silent (loop-96).
    loudnorm_track: int | None = None
    caption_style: str = "pop"
    karaoke: bool = True
    hook: str = ""
    crf: int = 19
    preset: str = "medium"


def keep_segments(analysis: Analysis, opts: FixOptions) -> list:
    """Speech segments to keep, with a little air around each."""
    duration = analysis.info.duration
    # The synthesized presentation tail (audio stream simply ends
    # before the container, loop-156) is scoring evidence, not
    # measured dead air: cutting it truncates picture that runs
    # past the soundtrack (loop-31: 5s video over 4s of quiet
    # audio came back 4.1s). Clamp cuts at the audio stream's
    # presentation end, so silence measured inside the stream
    # still cuts and only the absent tail is preserved. This
    # also matches the dead-air scan / duration estimate, which
    # measure silences inside the stream and never saw the tail.
    info = analysis.info
    audio_end = (info.audio_start + info.audio_duration
                 if getattr(info, "audio_duration", 0) else
                 getattr(analysis, "audio_decoded_seconds", None)
                 or 0.0)
    if not getattr(info, "has_audio", False) \
            or not 0 < audio_end < duration - 0.15:
        audio_end = duration
    # Clamp to the timeline and merge overlaps: detectors can report
    # a silence ending past the container duration (encoder padding).
    cuts = []
    for seg in sorted(analysis.silences, key=lambda s: s.start):
        start = max(0.0, min(seg.start, duration))
        end = max(start, min(seg.end, duration, audio_end)) \
            if start < audio_end else start
        if end - start < opts.min_gap_cut:
            continue
        if cuts and start <= cuts[-1].end:
            cuts[-1] = Segment(cuts[-1].start, max(cuts[-1].end, end))
        else:
            cuts.append(Segment(start, end))
    if not opts.cut_silence or not cuts:
        return [Segment(0.0, duration)]
    keeps, cursor = [], 0.0
    for cut in cuts:
        start = cursor
        end = min(duration, cut.start + opts.keep_padding)
        if end - start > 0.15:
            keeps.append(Segment(start, end))
        cursor = max(cursor, cut.end - opts.keep_padding)
    if duration - cursor > 0.15:
        keeps.append(Segment(cursor, duration))
    return keeps or [Segment(0.0, duration)]


def remap_time(t: float, keeps: list) -> float | None:
    """Map a timestamp from the original timeline to the cut timeline."""
    offset = 0.0
    for seg in keeps:
        if seg.start <= t <= seg.end:
            return offset + (t - seg.start)
        offset += seg.duration
    return None


def remap_words(words: list, keeps: list) -> list:
    """Map caption words onto the cut timeline, clamping at cut edges.

    A word straddling a cut (or the file end) used to vanish whole;
    now it is shown for the part that survives the cut.
    """
    from .captions import Word
    out = []
    offsets, offset = [], 0.0
    for seg in keeps:
        offsets.append(offset)
        offset += seg.duration
    for word in words:
        for seg, base in zip(keeps, offsets):
            if word.end <= seg.start or word.start >= seg.end:
                continue
            start = base + (max(word.start, seg.start) - seg.start)
            end = base + (min(word.end, seg.end) - seg.start)
            if end > start:
                out.append(Word(start, end, word.text))
            break  # one segment only: caption ends at the cut
    return out


def remap_chapters(chapters: list, keeps: list,
                   new_duration: float) -> list:
    """Chapter markers retimed onto the cut timeline.

    ffmpeg copies chapters by default with their ORIGINAL times:
    after a dead-air cut the fixed file carried chapters ending
    past its own EOF, and the mp4 chapter track made players
    (and the video check's edit-list leg) present the original
    duration over the shorter container -- fix broke a passing
    check (loop-137). A boundary inside a cut clamps to the
    nearest kept edge; a chapter wholly inside cut material
    drops. No cut: times pass through unchanged.
    """
    offsets, offset = [], 0.0
    for seg in keeps:
        offsets.append(offset)
        offset += seg.duration

    def map_start(t):
        for seg, base in zip(keeps, offsets):
            if t < seg.start:
                return base  # starts in cut air: begin at keep
            if t <= seg.end:
                return base + (t - seg.start)
        return None  # starts after the last kept material

    def map_end(t):
        mapped = 0.0
        for seg, base in zip(keeps, offsets):
            if t <= seg.start:
                return mapped  # ends in cut air: end at last keep
            if t <= seg.end:
                return base + (t - seg.start)
            mapped = base + seg.duration
        return mapped

    out = []
    for chapter in chapters or []:
        try:
            start = map_start(float(chapter.get("start", 0)))
            end = map_end(float(chapter.get("end", 0)))
        except (TypeError, ValueError, AttributeError):
            continue
        if start is None:
            continue
        end = min(end, new_duration)
        if end - start < 0.05:
            continue
        out.append({"start": start, "end": end,
                    "title": str(chapter.get("title") or "")})
    # Overlapping/duplicate boundaries after clamping confuse
    # muxers; keep starts strictly increasing.
    deduped = []
    for chapter in out:
        if deduped and chapter["start"] <= deduped[-1]["start"]:
            deduped[-1]["end"] = max(deduped[-1]["end"],
                                     chapter["end"])
            continue
        deduped.append(chapter)
    return deduped


def _chapters_ffmetadata(chapters: list) -> str:
    lines = [";FFMETADATA1"]
    for chapter in chapters:
        title = chapter["title"]
        for char in ("\\", "=", ";", "#", "\n"):
            title = title.replace(char, "\\" + char
                                  if char != "\n" else " ")
        lines += ["[CHAPTER]", "TIMEBASE=1/1000",
                  f"START={round(chapter['start'] * 1000)}",
                  f"END={round(chapter['end'] * 1000)}",
                  f"title={title}"]
    return "\n".join(lines) + "\n"


def _loudnorm_filter(analysis: Analysis, opts: FixOptions,
                     measured: bool = True) -> str:
    m = analysis.loudness
    tp = max(-9.0, min(0.0, opts.target_tp))
    base = f"loudnorm=I={opts.target_lufs}:TP={tp}:LRA=11"
    if not measured:
        # Analysis measured a different audio stream; those
        # numbers do not describe this track. Dynamic loudnorm
        # on the claimed track beats linear loudnorm with the
        # wrong track's measurements (loop-96: measured used to
        # be assumed "track 0" while analyze measures the
        # disposition-default / explicitly claimed track).
        return base
    # Measured linear mode needs finite values in loudnorm's ranges.
    # All-silent audio measures input_i=-inf, which ffmpeg rejects
    # outright ("Value -inf for parameter 'measured_I' out of
    # range") and the whole fix died; plain dynamic loudnorm passes
    # silence through as silence instead.
    try:
        measured = [float(m[k]) for k in
                    ("input_i", "input_tp", "input_lra", "input_thresh")]
        offset = float(m.get("target_offset", 0))
    except (KeyError, TypeError, ValueError):
        return base
    import math
    if not all(math.isfinite(v) for v in measured + [offset]):
        return base
    if not (-99.0 <= measured[0] <= 0.0 and measured[1] <= 99.0):
        return base
    # Linear mode with measured values: no pumping, exact target.
    return (base + f":measured_I={m['input_i']}:measured_TP={m['input_tp']}"
            f":measured_LRA={m['input_lra']}:measured_thresh={m['input_thresh']}"
            f":offset={m.get('target_offset', 0)}:linear=true")


def fix(analysis: Analysis, output: str, opts: FixOptions | None = None,
        cues: list | None = None) -> dict:
    opts = opts or FixOptions()
    ffmpeg = require("ffmpeg")
    info = analysis.info
    keeps = keep_segments(analysis, opts)
    new_duration = sum(s.duration for s in keeps)
    # A single keep segment still needs the trim graph when it starts late
    # or ends early (trailing-silence-only cut). Missing the end case left
    # the tail in the output while duration_after claimed it was gone.
    cut = len(keeps) > 1 or (keeps and (keeps[0].start > 0.01
                                        or keeps[0].end < info.duration - 0.01))

    # Captions + hook, burned in the safe zone. The ASS canvas must
    # match the frame it is burned onto: with reframe="none" that is
    # the source frame (display dims, rotation applied by ffmpeg),
    # not 1080x1920 — a mismatched PlayRes squashes glyphs on
    # landscape frames. Reframed output really is opts.width/height.
    if opts.reframe in ("crop", "blur"):
        ass_w, ass_h = opts.width, opts.height
    elif abs(info.rotation) % 180 == 90:
        ass_w, ass_h = info.height, info.width
    else:
        ass_w, ass_h = info.width, info.height
    ass_path = None
    chapters_before = list(getattr(info, "chapters", []) or [])
    chapters_after = remap_chapters(chapters_before, keeps,
                                    new_duration)
    chapters_path = None
    if chapters_after:
        fd, chapters_path = tempfile.mkstemp(
            suffix=".ffmeta", prefix="slopgone-")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(_chapters_ffmetadata(chapters_after))
    words = remap_words(cues_to_words(cues), keeps) if cues else []
    if words or opts.hook:
        ass_text = build_ass(words, ass_w or opts.width,
                             ass_h or opts.height,
                             style=opts.caption_style,
                             karaoke=opts.karaoke, hook=opts.hook)
        fd, ass_path = tempfile.mkstemp(suffix=".ass", prefix="slopgone-")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(ass_text)

    # Odd coded dimensions (271x481 yuv444 exports) cannot encode
    # as yuv420p: libx264 rejects them outright and the whole fix
    # died. When framing is preserved, keep the exact dimensions
    # in yuv444p/high444 instead of cropping a pixel the claim may
    # pin. Reframed output is 1080x1920 (even) either way.
    disp_w, disp_h = (info.height, info.width) \
        if abs(info.rotation) % 180 == 90 else (info.width, info.height)
    odd = opts.reframe not in ("crop", "blur") and (
        disp_w % 2 == 1 or disp_h % 2 == 1)
    pix_fmt = "yuv444p" if odd else "yuv420p"
    profile = "high444" if odd else "high"
    # Anamorphic source (SAR != 1): scale filters keep coded pixels
    # and the old setsar=1 then squashed the display aspect. Blur/
    # crop normalize to display pixels first; preserved framing
    # keeps the coded size and its SAR.
    sar_text = getattr(info, "sample_aspect_ratio", "") or ""
    try:
        sar_num, sar_den = (float(p) for p in sar_text.split(":"))
        sar = sar_num / sar_den if sar_den else 1.0
    except (ValueError, ZeroDivisionError):
        sar = 1.0
    if not sar or sar != sar or sar in (float("inf"),):
        sar = 1.0
    # Preserve the source sample rate (a 44.1kHz claim pin used to
    # come back 48kHz); AAC only carries its standard rates.
    aac_rates = (8000, 11025, 12000, 16000, 22050, 24000, 32000,
                 44100, 48000, 64000, 88200, 96000)
    want_rate = opts.sample_rate or getattr(info, "sample_rate", 0) \
        or 48000
    track_rates = list(getattr(info, "audio_sample_rates", []) or [])

    def _track_out_rate(track):
        # Claimed rate pin converts the loudnorm track; extra
        # tracks keep their own source rate instead of being
        # resampled to the judged track's rate (loop-96).
        if track == loudnorm_track and opts.sample_rate:
            want = opts.sample_rate
        elif track < len(track_rates) and track_rates[track]:
            want = track_rates[track]
        else:
            want = want_rate
        return min(aac_rates, key=lambda r: abs(r - want))

    v_idx = getattr(info, "video_stream_index", None)
    v_src = f"[0:{v_idx}]" if v_idx is not None else "[0:v]"
    a_indices = list(getattr(info, "audio_stream_indices", []) or [])
    a_srcs = [f"[0:{i}]" for i in a_indices] or (["[0:a]"]
                                                  if info.has_audio else [])
    default_ordinal = getattr(info, "audio_stream_ordinal", None)
    if default_ordinal is None and a_indices \
            and info.audio_stream_index in a_indices:
        default_ordinal = a_indices.index(info.audio_stream_index)
    loudnorm_track = opts.loudnorm_track
    if loudnorm_track is None:
        loudnorm_track = default_ordinal if default_ordinal is not None \
            else 0
    if a_srcs and not 0 <= loudnorm_track < len(a_srcs):
        raise ValueError(
            f"loudnorm_track {loudnorm_track} requested but "
            f"{info.path} has {len(a_srcs)} audio stream(s)")
    if not a_srcs and opts.loudnorm_track is not None:
        raise ValueError(
            f"loudnorm_track {opts.loudnorm_track} requested but "
            f"{info.path} has no audio stream")
    measured_ordinal = getattr(analysis, "audio_stream_ordinal", None)
    if measured_ordinal is None:
        measured_ordinal = default_ordinal

    def build_cmd(tonemap: bool) -> list:
        graph_parts: list[str] = []
        if cut:
            for i, seg in enumerate(keeps):
                graph_parts.append(
                    f"{v_src}trim=start={seg.start:.3f}:end={seg.end:.3f},"
                    f"setpts=PTS-STARTPTS[v{i}]")
            joined = "".join(f"[v{i}]" for i in range(len(keeps)))
            graph_parts.append(
                f"{joined}concat=n={len(keeps)}:v=1:a=0[vc]")
            vlabel = "[vc]"
        else:
            vlabel = v_src

        # HDR (PQ/HLG, bt2020) must be tonemapped to SDR bt709.
        # Without this the 8-bit yuv420p output kept bt2020/PQ tags
        # and players rendered it washed out or near-black. zscale
        # is not in every ffmpeg build, so fix() retries with a
        # plain retag when the tonemap graph fails.
        if getattr(info, "is_hdr", False):
            if tonemap:
                graph_parts.append(
                    f"{vlabel}zscale=t=linear:npl=100,format=gbrpf32le,"
                    f"zscale=p=bt709,tonemap=tonemap=hable:desat=0,"
                    f"zscale=t=bt709:m=bt709:r=tv,format={pix_fmt}[vhdr]")
            else:
                graph_parts.append(
                    f"{vlabel}format={pix_fmt},"
                    f"setparams=color_primaries=bt709:color_trc=bt709:"
                    f"colorspace=bt709[vhdr]")
            vlabel = "[vhdr]"

        if sar != 1.0 and opts.reframe in ("crop", "blur"):
            graph_parts.append(
                f"{vlabel}scale='trunc(iw*sar/2)*2':ih,setsar=1[vsar]")
            vlabel = "[vsar]"

        # Reframe to 9:16.
        w, h = opts.width, opts.height
        if opts.reframe == "crop":
            graph_parts.append(
                f"{vlabel}scale={w}:{h}:force_original_aspect_ratio=increase,"
                f"crop={w}:{h},setsar=1[vf]")
        elif opts.reframe == "blur":
            graph_parts.append(
                f"{vlabel}split[bg][fg];"
                f"[bg]scale={w}:{h}:force_original_aspect_ratio=increase,"
                f"crop={w}:{h},gblur=sigma=40,eq=brightness=-0.08[bgb];"
                f"[fg]scale={w}:{h}:force_original_aspect_ratio=decrease[fgs];"
                f"[bgb][fgs]overlay=(W-w)/2:(H-h)/2,setsar=1[vf]")
        else:
            keep_sar = sar_text.replace(":", "/") if sar != 1.0 else "1"
            graph_parts.append(f"{vlabel}setsar={keep_sar}[vf]")
        vlabel = "[vf]"

        caption_filter = "null"
        if ass_path:
            escaped = ass_path.replace("\\", "/").replace(":", "\\:")
            caption_filter = f"ass='{escaped}'"
        graph_parts.append(
            f"{vlabel}{caption_filter},"
            f"setparams=color_primaries=bt709:color_trc=bt709:"
            f"colorspace=bt709[vout]")

        # Audio: the judged track gets loudnorm; extra tracks (commentary,
        # second language) are carried through the same cuts instead
        # of being silently dropped. Every track is trimmed to the
        # kept duration — loudnorm/AAC padding otherwise stretched
        # the output ~0.1s past duration_after (and past any tight
        # max_duration the claim set).
        audio_labels = []
        for track, a_src in enumerate(a_srcs):
            if cut:
                for i, seg in enumerate(keeps):
                    graph_parts.append(
                        f"{a_src}atrim=start={seg.start:.3f}:"
                        f"end={seg.end:.3f},asetpts=PTS-STARTPTS"
                        f"[a{track}_{i}]")
                joined = "".join(f"[a{track}_{i}]"
                                 for i in range(len(keeps)))
                graph_parts.append(
                    f"{joined}concat=n={len(keeps)}:v=0:a=1[ac{track}]")
                alabel = f"[ac{track}]"
            else:
                alabel = a_src
            chain = ""
            if track == loudnorm_track and opts.loudness:
                chain += _loudnorm_filter(
                    analysis, opts,
                    measured=(track == measured_ordinal)) + ","
                if opts.target_tp < -1.0:
                    # A strict claimed true-peak bound: loudnorm's
                    # dynamic mode overshoots its TP ceiling on
                    # sparse transients (measured -2.69 dBTP against
                    # a -3.5 ceiling), so the "fixed" file failed
                    # its own recheck. A limiter 0.5dB under the
                    # ceiling shaves only those peaks.
                    limit = 10 ** ((opts.target_tp - 0.5) / 20.0)
                    chain += f"alimiter=limit={limit:.4f}:level=false,"
            layout = ""
            if track == loudnorm_track and opts.channels in (1, 2):
                layout = (",aformat=channel_layouts="
                          + ("mono" if opts.channels == 1 else "stereo"))
            chain += (f"aresample={_track_out_rate(track)}{layout},"
                      f"atrim=duration={new_duration:.3f}")
            graph_parts.append(f"{alabel}{chain}[aout{track}]")
            audio_labels.append(f"[aout{track}]")

        cmd = [ffmpeg, "-hide_banner", "-nostats", "-y", "-i", info.path]
        if chapters_path:
            cmd += ["-f", "ffmetadata", "-i", chapters_path]
        cmd += ["-filter_complex", ";".join(graph_parts),
                "-map", "[vout]"]
        # Chapters: the retimed set, or none. Never ffmpeg's
        # default copy of the original timeline (loop-137).
        cmd += ["-map_chapters", "1" if chapters_path else "-1"]
        # Stream metadata (language/title) does not follow
        # filtered outputs by default: a Spanish track came back
        # "und" and unnamed, silently (loop-137). Map it per
        # stream; clear rotate so baked-in rotation is not
        # applied twice by players.
        if v_idx is not None:
            cmd += ["-map_metadata:s:v:0", f"0:s:{v_idx}",
                    "-metadata:s:v:0", "rotate="]
        titles = list(getattr(info, "audio_titles", []) or [])
        for track in range(len(audio_labels)):
            if track < len(a_indices):
                cmd += [f"-map_metadata:s:a:{track}",
                        f"0:s:{a_indices[track]}"]
            if track < len(titles) and titles[track]:
                # title= alone is dropped by older ffmpeg's mp4
                # muxer (8.0 on CI: neither title nor name came
                # back); handler_name= writes the hdlr track name
                # every version keeps, title= covers newer ffmpeg
                # (probed back as "name") and other containers.
                cmd += [f"-metadata:s:a:{track}",
                        f"title={titles[track]}",
                        f"-metadata:s:a:{track}",
                        f"handler_name={titles[track]}"]
        for label in audio_labels:
            cmd += ["-map", label]
        if audio_labels:
            cmd += ["-c:a", "aac", "-b:a", "192k"]
            # Preserve which track is disposition-default: ffmpeg
            # otherwise marks the FIRST output track default, so
            # players (and the recheck) judged the formerly
            # non-default track while the claimed default track
            # stayed broken -- a fake PASS by content swap
            # (loop-96).
            defaults = list(
                getattr(info, "audio_default_tracks", []) or [])
            for track in range(len(audio_labels)):
                is_default = defaults[track] \
                    if track < len(defaults) \
                    else track == default_ordinal
                cmd += [f"-disposition:a:{track}",
                        "default" if is_default else "0"]
        cmd += ["-c:v", "libx264", "-preset", opts.preset,
                "-crf", str(opts.crf),
                "-pix_fmt", pix_fmt, "-profile:v", profile,
                "-color_primaries", "bt709", "-color_trc", "bt709",
                "-colorspace", "bt709",
                "-movflags", "+faststart", output]
        return cmd

    try:
        proc = run(build_cmd(tonemap=True))
        tonemapped = bool(getattr(info, "is_hdr", False))
        if proc.returncode != 0 and tonemapped:
            proc = run(build_cmd(tonemap=False))
            tonemapped = False
    finally:
        if ass_path:
            os.unlink(ass_path)
        if chapters_path:
            os.unlink(chapters_path)
    if proc.returncode != 0:
        tail = "\n".join(proc.stderr.splitlines()[-8:])
        raise RuntimeError(f"ffmpeg fix failed:\n{tail}")
    return {
        "output": output,
        "kept_segments": len(keeps),
        "duration_before": round(info.duration, 2),
        "duration_after": round(new_duration, 2),
        "captions_burned": bool(words),
        "hook": opts.hook or None,
        "extra_audio_tracks": max(0, len(a_srcs) - 1),
        "loudnorm_track": loudnorm_track if a_srcs else None,
        "audio_stream_index": a_indices[loudnorm_track]
        if a_indices and loudnorm_track < len(a_indices) else None,
        "audio_tracks": len(a_srcs),
        "sample_rate": _track_out_rate(loudnorm_track)
        if a_srcs else None,
        "subtitle_streams_dropped": len(info.subtitle_streams),
        "chapters_before": len(chapters_before),
        "chapters_after": len(chapters_after),
        "hdr_tonemapped": tonemapped,
        "hdr_source": bool(getattr(info, "is_hdr", False)),
    }
