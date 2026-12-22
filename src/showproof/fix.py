"""showproof fix: repair measurable video failures, then re-prove.

`check` verifies; `fix` closes the loop for the failures that are
numbers, not taste. It runs the claim first:

- Already PASS -> say so, change nothing (no fixed file, no new
  claim) — unless a claimed video carries real dead air no check
  caught. A claim without a dead-air-sensitive check (video-score,
  loudness, duration bounds) can PASS over seconds of silence, so
  fix scans claimed videos for cuttable silence even on PASS and
  cuts it, then re-checks. Intentional silence is respected: an
  audio check with ``min_silence_ratio`` (SFX/taste claims), a
  video-score check with ``profile: "sfx"`` (declared SFX-only:
  silence is intentional, loudnorm aims at the sparse-SFX window,
  before/after scores use the sfx profile), or a ``min_duration``
  the cut would break leaves the file alone and the report says why.
- FAIL on video / video-score / audio checks -> run the slopgone fix
  engine (dead-air cut, loudnorm to -14 LUFS, safe-zone captions from
  a sidecar, reframe) into ``<name>.fixed.mp4`` beside the original.
  The original is never overwritten. A rewritten claim
  (``<claim>.fixed.json``) points the video/audio checks at the
  fixed file (same bounds, never weakened) and is re-checked;
  non-video checks naming the same artifact keep judging the
  original bytes. The report carries before/after verdicts and
  slopgone scores. Reframe sizes itself to the claim (exact pin,
  aspect inside dimension caps), and claimed sample-rate/channels
  pins are converted to, not preserved past.
- FAIL on anything else (code, documents, missing files, taste) ->
  reported unfixable, honestly. No fake fixes, no weakened checks.

Captions: burned-in captions are respected — when the claim says
``captions_burned: true`` no second layer is added (the double-caption
defect). A sidecar .srt/.vtt next to the video is burned in the safe
zone. With no caption source, none are invented: the report says so
instead of pretending captions exist.

What fix cannot judge: whether an SFX is forced, a cut feels wrong,
or a hook is weak. It fixes silence, loudness, caption placement,
framing, and score checks. Ears and eyes stay human.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import subprocess

from .report import (_bound_echo, _collect_labelled_values,
                     _known_secret_values, _scrub_known_secrets,
                     redact_text)
from .toolpath import safe_env, safe_which

FIXABLE_TYPES = ("video", "video-score", "audio")
_AUDIO_ONLY_EXTS = (".mp3", ".wav", ".m4a", ".ogg", ".oga", ".flac",
                    ".aac", ".opus")

# Score legs a re-encode cannot repair (loop-269): the r9 cap
# legs (picture-area/decode-errors/structural-change, plus
# stream-coverage) and the static-picture legs. Fix still runs
# (loudness/dead-air/framing may be real repairs beside them),
# but the report must name these as not auto-fixable instead of
# printing [FIXED] over a capped score, and guidance must say
# what a human has to redo.
_NON_AUTOFIXABLE_LEGS = {
    "picture-area": "letterbox/pillarbox bars are baked into "
        "the canvas and a blur-pad reframe keeps them; crop or "
        "re-export so the picture itself fills the frame",
    "decode-errors": "the source is corrupt; re-encoding bakes "
        "in error-concealed frames and cannot restore them; "
        "re-export from the source",
    "structural-change": "a still plus flicker/flashing box/"
        "noise patch is not motion and fix cannot invent "
        "motion; animate the subject itself",
    "stream-coverage": "picture/audio do not cover the "
        "container span and fix cannot invent the missing "
        "head/tail; re-export the complete file",
    "frozen-frames": "fix cannot unfreeze a held picture; "
        "re-render with real motion",
    "black-frames": "fix cannot invent the picture behind "
        "black frames; re-render that section",
    "visual-change": "fix cannot invent cuts or subject "
        "motion; re-edit the picture",
    "sfx-restraint": "a continuous bed under the sfx profile "
        "is a mix decision; re-mix with breathing room or "
        "declare the speech profile",
}

# Audio taste bounds loudnorm cannot repair: uniform gain and a
# limiter move loudness/true-peak (those ARE fixable), but a
# relative finale spike, a charge-up swell, flat-topped
# clipping, event density and motion correlation survive a
# re-encode unchanged in shape.
_NON_AUTOFIXABLE_AUDIO_FIELDS = {
    "max_end_spike_db": "a forced finale/charge-up is "
        "relative to the body, so loudnorm cannot remove it; "
        "re-mix the ending down",
    "max_tail_slope_db_per_second": "a charge-up swell is "
        "relative shape, so loudnorm cannot flatten it; "
        "re-mix the ending",
    "max_clipped_ratio": "flat-topped clipping stays flat at "
        "any gain (loudnorm fixes true-peak level, not the "
        "waveform shape); re-record or de-clip the source",
    "max_events_per_second": "fix cannot remove sound "
        "events; re-mix with fewer onsets",
    "min_motion_correlation": "fix cannot tie sound energy "
        "to the picture; re-mix against the motion",
    "max_dc_offset": "loudnorm does not remove a DC offset; "
        "high-pass or re-export the source",
}


def _failing_legs(score_dict) -> list:
    if not isinstance(score_dict, dict):
        return []
    return [c.get("name") for c in score_dict.get("checks", [])
            if isinstance(c, dict) and c.get("status") == "fail"
            and c.get("name")]


class _SlopgoneMissing(RuntimeError):
    """No fix engine available (finder returned None)."""


def _find_slopgone():
    """Return ("import", None) / ("cli", exe) / ("vendored", None).

    Real slopgone install preferred; the vendored engine
    (showproof._videofix) makes fix work from a plain pip install.
    Test seam.
    """
    try:
        # `python -m showproof` puts the cwd on sys.path: a
        # slopgone/ package in the (untrusted) claim directory
        # would otherwise be imported and executed here. Only an
        # installed slopgone counts (same guard as checks/doctor).
        import importlib.util
        spec = importlib.util.find_spec("slopgone")
        origin = os.path.realpath(spec.origin) \
            if spec and spec.origin else ""
        cwd = os.path.realpath(os.getcwd())
        if not origin or origin == cwd \
                or origin.startswith(cwd + os.sep):
            raise ImportError("slopgone in cwd is not trusted")
        import slopgone.fix  # noqa: F401
        import slopgone.probe  # noqa: F401
    except (ImportError, ValueError):
        # ValueError: a broken/partial slopgone already in
        # sys.modules with __spec__ None makes find_spec raise
        # it; that is "no usable external engine", not a crash
        # (loop-233).
        exe = safe_which("slopgone")
        return ("cli", exe) if exe else ("vendored", None)
    return ("import", None)


def _resolve(path, base_dir):
    from .checks import _resolve as resolve
    return resolve(path, base_dir)


def _result_dict(result) -> dict:
    out = {
        "type": result.type,
        "name": result.name,
        "passed": bool(result.passed),
        "failures": list(result.failures),
        "evidence": result.evidence,
    }
    if getattr(result, "warnings", None):
        out["warnings"] = list(result.warnings)
    return out


def _verdict(results) -> str:
    return "PASS" if results and all(r.passed for r in results) else "FAIL"


def _stream_summary(path: str) -> dict | None:
    """ffprobe stream census, or None when unreadable.

    Dispatch must follow content, not the file name: a video named
    .mp3 used to be loudnormed into an audio-only file (video stream
    silently dropped), and audio named .mp4 was declared unfixable.
    Cover art (attached_pic) does not count as video.
    """
    ffprobe = safe_which("ffprobe")
    if not ffprobe:
        return None
    try:
        proc = subprocess.run(
            [ffprobe, "-v", "quiet", "-print_format", "json",
             "-show_streams", "-show_chapters", "-show_format", path],
            capture_output=True, text=True, timeout=120,
            env=safe_env())
        data = json.loads(proc.stdout)
        streams = data.get("streams", [])
    except Exception:
        return None
    summary = {"video": 0, "audio": 0, "subtitle": 0,
               "pix_fmts": [], "rotation": 0, "display_size": None,
               "audio_indices": [], "audio_codecs": [],
               "audio_default_ordinal": None, "video_codec": None,
               "chapters": len(data.get("chapters", []) or []),
               "attached_pics": 0, "data_codecs": [],
               "format_name": (data.get("format") or {}).get(
                   "format_name", "") or ""}
    for stream in streams:
        kind = stream.get("codec_type")
        if kind == "video" and (stream.get("disposition") or {}).get(
                "attached_pic"):
            summary["attached_pics"] += 1
            continue
        if kind == "data":
            summary["data_codecs"].append(
                stream.get("codec_name", "") or "")
        if kind in ("video", "audio", "subtitle"):
            summary[kind] += 1
        if kind == "audio":
            ordinal = len(summary["audio_indices"])
            summary["audio_indices"].append(stream.get("index"))
            summary["audio_codecs"].append(
                stream.get("codec_name", "") or "")
            if (stream.get("disposition") or {}).get("default") \
                    and summary["audio_default_ordinal"] is None:
                summary["audio_default_ordinal"] = ordinal
        if kind == "video":
            if summary["video_codec"] is None or (
                    stream.get("disposition") or {}).get("default"):
                summary["video_codec"] = \
                    stream.get("codec_name", "") or ""
            if stream.get("pix_fmt"):
                summary["pix_fmts"].append(stream["pix_fmt"])
            for side in stream.get("side_data_list", []) or []:
                if isinstance(side, dict) and side.get("rotation"):
                    summary["rotation"] = side["rotation"]
            if not summary["rotation"]:
                try:
                    summary["rotation"] = int(
                        (stream.get("tags") or {}).get("rotate", 0))
                except (TypeError, ValueError):
                    pass
            if summary["display_size"] is None:
                # Display dims (SAR-stretched, rotation-swapped):
                # what width/height/aspect checks judge, and what
                # the reframe plan sizes against.
                try:
                    w = float(stream.get("width") or 0)
                    h = float(stream.get("height") or 0)
                    sar = stream.get("sample_aspect_ratio") or "1:1"
                    num, _, den = sar.partition(":")
                    if float(den):
                        w *= float(num) / float(den)
                except (TypeError, ValueError, ZeroDivisionError):
                    w = h = 0
                if w and h:
                    if abs(summary["rotation"]) % 180 == 90:
                        w, h = h, w
                    summary["display_size"] = (round(w), round(h))
    if summary["audio"] and summary["audio_default_ordinal"] is None:
        summary["audio_default_ordinal"] = 0
    return summary


def _validate_fixed_output(output: str, audio_only: bool,
                           selected: int = 0) -> None:
    """Raise when the engine's output lies about what it is.

    An external engine that wrote Matroska bytes into
    ``<name>.fixed.mp4`` (or a text file, or a video stream into
    an audio-only ``.m4a``) was reported [FIXED] with a fixed
    claim pointing at it; only the recheck's extension leg kept
    the verdict honest (loop-233). A lying container is not a
    repair: fail the fix, delete the output, write no claim.
    Skipped only when ffprobe itself is unavailable (the
    recheck then fails honestly on its own).
    """
    if not safe_which("ffprobe"):
        return
    summary = _stream_summary(output)
    if summary is None:
        raise RuntimeError(
            "fix engine reported success but wrote an unreadable "
            "output file")
    if audio_only:
        if not summary["audio"]:
            raise RuntimeError(
                "fix engine reported success but the fixed file "
                "has no audio stream")
        if summary["video"]:
            raise RuntimeError(
                "fix engine wrote a video stream into the "
                "audio-only fixed file; refusing the mislabeled "
                "output")
        from .checks import _audio_extension_mismatch
        codecs = summary.get("audio_codecs") or []
        codec = codecs[0] if codecs else ""
        mismatch = _audio_extension_mismatch(
            output, summary.get("format_name", ""), codec)
    else:
        if not summary["video"]:
            raise RuntimeError(
                "fix engine reported success but the fixed file "
                "has no video stream")
        from ._videofix.probe import video_extension_mismatch
        codecs = summary.get("audio_codecs") or []
        codec = codecs[selected] if selected < len(codecs) else (
            codecs[0] if codecs else "")
        mismatch = video_extension_mismatch(
            output, summary.get("format_name", ""),
            summary.get("video_codec") or "", codec)
    if mismatch:
        raise RuntimeError(
            "fix engine wrote a container that lies about its "
            f"name: {mismatch}")


def _fixed_candidate(path: str, audio_only: bool | None,
                     n: int) -> str:
    root, ext = os.path.splitext(path)
    if audio_only is None:
        audio_only = ext.lower() in _AUDIO_ONLY_EXTS
    if audio_only:
        # Keep an audio extension; audio hiding in a .mp4 name gets
        # an honest .m4a instead of another mislabeled file.
        if ext.lower() not in _AUDIO_ONLY_EXTS:
            ext = ".m4a"
    else:
        ext = ".mp4"
    return f"{root}.fixed{ext}" if n == 1 else f"{root}.fixed-{n}{ext}"


def _fixed_path(path: str, audio_only: bool | None = None) -> str:
    # Never overwrite or delete a pre-existing file: a user's own
    # <name>.fixed.mp4 is theirs. Pick the first free numbered name.
    # lexists, not exists: a dangling symlink at the candidate path
    # reads as "free" to exists(), and ffmpeg -y would write the
    # fixed file through it to wherever it points.
    n = 1
    while os.path.lexists(_fixed_candidate(path, audio_only, n)):
        n += 1
    return _fixed_candidate(path, audio_only, n)


def _reserve_fixed_path(path: str,
                        audio_only: bool | None = None) -> str:
    """Atomically claim the fixed-output name with an empty file.

    Picking a free name and letting ffmpeg create it minutes later
    left a window: anything landing at <name>.fixed.mp4 in between
    (a second fix run, a planted symlink to a victim file) was
    written through by ffmpeg -y. O_EXCL reservation closes it --
    a taken name, symlink or not, moves to the next number, and
    the name is ours before the engine starts. The placeholder
    inherits the original's permissions so a private video does
    not come back world-readable. A leftover placeholder from a
    killed fix is an empty file: it FAILs checks, never PASSes,
    and the next fix numbers past it.
    """
    try:
        mode = os.stat(path).st_mode & 0o777
    except OSError:
        mode = 0o644
    n = 1
    while True:
        candidate = _fixed_candidate(path, audio_only, n)
        try:
            fd = os.open(candidate,
                         os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
        except FileExistsError:
            n += 1
            continue
        except OSError as exc:
            raise RuntimeError(
                "cannot write a fixed file next to the original "
                f"({exc.strerror or exc}); nothing changed") from exc
        try:
            os.fchmod(fd, mode)
        except OSError:
            pass
        os.close(fd)
        return candidate


def _file_key(path: str):
    """Identity of the file itself, for grouping claimed media.

    realpath merges a symlink with its target but not hardlinks:
    the same bytes claimed under two hardlinked names were fixed
    twice into two outputs judged by split check sets. (dev, ino)
    is one file however it is named; missing files fall back to
    their realpath so they never merge with a real file.
    """
    try:
        st = os.stat(path)
    except OSError:
        return ("path", os.path.realpath(path))
    return ("ino", st.st_dev, st.st_ino)


def _caption_plan(path: str, checks: list) -> tuple:
    """(mode, sidecar_or_None, note). mode: burned | sidecar | none."""
    if any(c.get("type") == "video-score" and c.get("captions_burned")
           for c in checks):
        return ("burned", None,
                "claim says captions are burned in; no second layer added")
    for ext in (".srt", ".vtt", ".SRT", ".VTT"):
        sidecar = os.path.splitext(path)[0] + ext
        if os.path.isfile(sidecar):
            return ("sidecar", sidecar,
                    f"captions from sidecar {os.path.basename(sidecar)} "
                    f"burned into the safe zone")
    return ("none", None,
            "no caption source found; none invented (if captions are "
            "already burned in, set captions_burned: true on the "
            "video-score check)")


def _aspect_value(raw) -> float | None:
    try:
        if isinstance(raw, str):
            num, _, den = raw.partition(":")
            return float(num) / float(den)
        return float(raw)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def _reframe_plan(checks: list, source=None) -> tuple:
    """(reframe, note, (width, height) | None).

    Blur-pad lands on an exact size, so size it from the claim
    instead of always 1080x1920: an exact width+height pin, an
    aspect_ratio inside max/min dimension caps (9:16 within
    720x1280), or a single pin with the source aspect all name a
    reachable size — preserving framing there left the very check
    fix was repairing still failing. Constraints from every video
    check on the file intersect; the candidate must satisfy all
    of them or framing is preserved. A source that already
    satisfies every constraint keeps its framing (no blur bars
    added to a correctly framed file). Without source dims only
    sizes the claim fully determines are used.
    """
    cons = {"width": None, "height": None, "min_width": 0,
            "min_height": 0, "max_width": None, "max_height": None,
            "aspect": None}
    pins = []
    for check in checks:
        if check.get("type") != "video":
            continue
        for key in ("width", "height", "min_width", "min_height",
                    "max_width", "max_height", "aspect_ratio"):
            if check.get(key):
                pins.append(f"{key}={check[key]}")
        for key in ("width", "height"):
            if check.get(key):
                if cons[key] and cons[key] != check[key]:
                    return ("none", "claim pins conflicting "
                            f"{key} values; framing preserved, "
                            "audio/dead-air fixes only", None)
                cons[key] = int(check[key])
        for key in ("min_width", "min_height"):
            cons[key] = max(cons[key], int(check.get(key) or 0))
        for key in ("max_width", "max_height"):
            if check.get(key):
                cons[key] = int(check[key]) if cons[key] is None \
                    else min(cons[key], int(check[key]))
        if check.get("aspect_ratio") is not None:
            want = _aspect_value(check["aspect_ratio"])
            if want is None or want <= 0:
                return ("none", "claim aspect_ratio is unreadable; "
                        "framing preserved, audio/dead-air fixes "
                        "only", None)
            if cons["aspect"] and abs(want - cons["aspect"]) \
                    > 0.01 * want:
                return ("none", "claim pins conflicting "
                        "aspect_ratio values; framing preserved, "
                        "audio/dead-air fixes only", None)
            cons["aspect"] = want

    def satisfies(w, h):
        return (w > 0 and h > 0
                and (not cons["width"] or w == cons["width"])
                and (not cons["height"] or h == cons["height"])
                and w >= cons["min_width"]
                and h >= cons["min_height"]
                and (not cons["max_width"] or w <= cons["max_width"])
                and (not cons["max_height"] or h <= cons["max_height"])
                and (not cons["aspect"] or abs(w / h - cons["aspect"])
                     <= 0.01 * cons["aspect"]))

    if not pins:
        return ("blur", "reframed to 1080x1920 (blur-pad)",
                (1080, 1920))
    if source and satisfies(*source):
        return ("none",
                f"claim pins {', '.join(pins)}; source already "
                f"{source[0]}x{source[1]}, framing preserved, "
                "audio/dead-air fixes only", None)
    aspect = cons["aspect"] or (
        source[0] / source[1] if source else None)
    width, height = cons["width"], cons["height"]
    if width and not height and aspect:
        height = round(width / aspect)
    elif height and not width and aspect:
        width = round(height * aspect)
    elif not width and not height:
        if aspect is None:
            width = height = None
        elif cons["max_width"] or cons["max_height"]:
            # Largest size at the claimed aspect inside the caps.
            width = cons["max_width"] or round(
                cons["max_height"] * aspect)
            height = round(width / aspect)
            if cons["max_height"] and height > cons["max_height"]:
                height = cons["max_height"]
                width = round(height * aspect)
        elif cons["min_width"] or cons["min_height"]:
            width = cons["min_width"] or round(
                cons["min_height"] * aspect)
            height = round(width / aspect)
            if height < cons["min_height"]:
                height = cons["min_height"]
                width = round(height * aspect)
        elif source:
            # Aspect only, source known wrong: long side 1920.
            if aspect >= 1:
                width, height = 1920, round(1920 / aspect)
            else:
                width, height = round(1920 * aspect), 1920
    if width and height:
        # yuv420p needs even dims; an odd exact pin cannot be
        # blur-padded to (the engine keeps odd dims only when
        # framing is preserved).
        if not cons["width"]:
            width = max(2, width - width % 2)
        if not cons["height"]:
            height = max(2, height - height % 2)
        if width % 2 == 0 and height % 2 == 0 \
                and satisfies(width, height):
            return ("blur",
                    f"reframed to {width}x{height} (blur-pad, "
                    f"sized to the claim's {', '.join(pins)})",
                    (width, height))
    return ("none",
            f"claim pins {', '.join(pins)}; framing preserved, "
            f"audio/dead-air fixes only", None)


def _score_profile(checks: list) -> str:
    """Declared video-score profile for this file ('speech' default)."""
    for check in checks:
        if check.get("type") == "video-score" and \
                check.get("profile") == "sfx":
            return "sfx"
    return "speech"


def _default_audio_ordinal(summary) -> int:
    if summary and summary.get("audio_default_ordinal") is not None:
        return int(summary["audio_default_ordinal"])
    return 0


def _explicit_audio_streams(checks: list) -> list:
    """Distinct explicit audio_stream ordinals claimed, audio
    checks first, then video-score checks (loop-96)."""
    seen = []
    for wanted_type in ("audio", "video-score"):
        for check in checks:
            if check.get("type") == wanted_type and \
                    check.get("audio_stream") is not None:
                value = int(check["audio_stream"])
                if value not in seen:
                    seen.append(value)
    return seen


def _selected_audio_ordinal(checks: list, summary=None) -> tuple:
    """(ordinal, explicit, conflicts): the track fix loudnorms
    and cuts silence by. Explicit claim selection wins; with no
    explicit selection the disposition-default track a player
    plays -- never blindly track 0 (loop-96: a loud non-default
    track was loudnormed while the silent default track stayed
    silent, and the output's reset default flag then let the
    recheck pass on the swapped track)."""
    explicit = _explicit_audio_streams(checks)
    if explicit:
        return explicit[0], True, explicit[1:]
    return _default_audio_ordinal(summary), False, []


def _audio_checks_for(checks: list, selected, default_ordinal=0):
    """Audio checks judging ``selected`` (explicit, or no explicit
    selection = the default track). Bounds/pins from a check on
    another track must not steer this track's loudnorm target
    (loop-96: split bounds across two tracks intersected into a
    target neither track claimed). ``selected=None`` keeps the
    legacy all-checks behaviour for direct callers."""
    if selected is None:
        return [c for c in checks if c.get("type") == "audio"]
    return [c for c in checks if c.get("type") == "audio" and (
        int(c["audio_stream"]) if c.get("audio_stream") is not None
        else default_ordinal) == selected]


def _target_lufs(checks: list, selected=None,
                 default_ordinal: int = 0) -> float:
    """Loudnorm target from the claim's audio bounds (default -14;
    -20 for a declared sfx profile with no audio window, so fixing
    framing does not blast sparse events up to the feed norm).

    A broadcast claim (min -24, max -22) used to be "fixed" to the
    feed norm -14 and fail its own recheck; aim at the middle of
    the claimed window instead. Bounds split across several audio
    checks on the same file intersect: min_lufs in one check and
    max_lufs in another is one window, and reading only the first
    informative check aimed outside the other bound.
    """
    mine = _audio_checks_for(checks, selected, default_ordinal)
    lows = [float(c["min_lufs"]) for c in mine
            if c.get("min_lufs") is not None]
    highs = [float(c["max_lufs"]) for c in mine
             if c.get("max_lufs") is not None]
    lo = max(lows) if lows else None
    hi = min(highs) if highs else None
    if lo is not None and hi is not None:
        target = (lo + hi) / 2
    elif hi is not None and hi < -14:
        target = hi - 1.0
    elif lo is not None and lo > -14:
        target = lo + 1.0
    else:
        return -20.0 if _score_profile(checks) == "sfx" else -14.0
    return max(-30.0, min(-5.0, target))


def _target_tp(checks: list, selected=None,
               default_ordinal: int = 0) -> float:
    """Loudnorm true-peak ceiling from the claim (default -1 dBTP).

    A claim bounding max_true_peak_db below -1 used to be "fixed"
    to TP=-1 and fail its own recheck; aim 0.5 dB under the bound
    for lossy-encode overshoot. loudnorm's TP range is -9..0.
    Several bounds: the strictest (lowest) one governs."""
    bounds = [float(c["max_true_peak_db"])
              for c in _audio_checks_for(
                  checks, selected, default_ordinal)
              if c.get("max_true_peak_db") is not None]
    if bounds:
        return max(-9.0, min(-1.0, min(bounds) - 0.5))
    return -1.0


def _audio_stream_index(checks: list, summary=None) -> int:
    return _selected_audio_ordinal(checks, summary)[0]


def _claimed_sample_rate(checks: list, selected=None,
                         default_ordinal: int = 0) -> int:
    """Claimed sample_rate pin for the selected track, or
    0 = preserve the source rate."""
    for check in _audio_checks_for(checks, selected, default_ordinal):
        if check.get("sample_rate") is not None:
            return int(check["sample_rate"])
    return 0


def _claimed_channels(checks: list, selected=None,
                      default_ordinal: int = 0) -> int:
    """Claimed channels pin for the selected track, or
    0 = preserve the source layout."""
    for check in _audio_checks_for(checks, selected, default_ordinal):
        if check.get("channels") is not None:
            return int(check["channels"])
    return 0


def _cut_plan(path: str, checks: list, selected=None) -> tuple:
    """(cut_silence, note_or_None): respect claimed silence/duration.

    The FAIL path used to cut dead air unconditionally, breaking a
    min_silence_ratio (intentional gaps) or min_duration claim that
    was passing before the fix.
    """
    if _score_profile(checks) == "sfx":
        return (False,
                "claim declares video-score profile 'sfx' (SFX-only, "
                "silence is intentional); dead air kept, "
                "loudness/framing fixes only")
    for check in checks:
        if check.get("type") == "audio" and \
                check.get("min_silence_ratio") is not None:
            return (False,
                    "claim requires silence (audio min_silence_ratio="
                    f"{check['min_silence_ratio']}); dead air kept, "
                    "loudness/caption/framing fixes only")
    floors = [float(c["min_duration"]) for c in checks
              if c.get("type") in ("video", "audio")
              and c.get("min_duration")]
    if not floors:
        return (True, None)
    # Exact kept duration from the engine's own segment math, not
    # the dead-air scan: the scan only reports gaps totalling >=1s,
    # so one 0.6s gap in a 5s clip with min_duration 4.9 scanned
    # "clean" and the cut then broke the passing duration check.
    estimated = _cut_estimated_duration(path, selected=selected)
    if estimated is not None and estimated < max(floors):
        return (False,
                f"cutting dead air would leave ~{estimated:.1f}s, "
                f"below the claim's min_duration {max(floors):g}s; "
                "dead air kept, loudness/caption/framing fixes only")
    return (True, None)


def _cut_estimated_duration(path: str, selected=None) -> float | None:
    """Duration after the engine's silence cut, or None if unknown.
    Silence is measured on the selected track (loop-96)."""
    try:
        from ._videofix.analyze import Analysis, silences_and_loudness
        from ._videofix.fix import FixOptions, keep_segments
        from ._videofix.probe import probe
        info = probe(path, audio_stream=selected)
        if not info.has_audio or not info.duration:
            return info.duration or None
        silences, _loudness = silences_and_loudness(
            path, duration=info.duration,
            audio_stream_index=info.audio_stream_index)
        keeps = keep_segments(Analysis(info=info, silences=silences),
                              FixOptions())
        return sum(s.duration for s in keeps)
    except Exception:
        return None


def _score(path: str, burned: bool, profile: str = "speech",
           audio_stream=None):
    """slopgone score dict or None when unavailable/failing."""
    from .checks import _slopgone_score
    try:
        return _slopgone_score(path, captions_burned=burned,
                               profile=profile,
                               audio_stream=audio_stream)
    except Exception:
        return None


def _score_audio_stream(checks: list):
    """Explicit audio_stream on a video-score check, or None."""
    for check in checks:
        if check.get("type") == "video-score" and \
                check.get("audio_stream") is not None:
            return int(check["audio_stream"])
    return None


def _fix_video_import(path, output, reframe, caption_mode, sidecar,
                      vendored=False, target_lufs=-14.0,
                      cut_silence=True, target_tp=-1.0,
                      sample_rate=0, audio_stream=0, size=None,
                      channels=0):
    if vendored:
        from ._videofix import words_to_cues as _words_to_cues
        from ._videofix.analyze import analyze
        from ._videofix.captions import cues_to_words, load_captions
        from ._videofix.fix import FixOptions, fix
        from ._videofix.probe import probe
    else:
        from slopgone.analyze import analyze
        from slopgone.captions import cues_to_words, load_captions
        from slopgone.cli import _words_to_cues
        from slopgone.fix import FixOptions, fix
        from slopgone.probe import probe

    try:
        info = probe(path, audio_stream=audio_stream)
    except TypeError:
        # External slopgone probe has no selection parameter; its
        # analysis measures its own default track. Multi-track
        # files are routed to the vendored engine in _fix_one, so
        # this path only serves single-track files.
        info = probe(path)
    analysis = analyze(info)
    cues = None
    if caption_mode == "sidecar" and sidecar:
        cues = _words_to_cues(cues_to_words(load_captions(sidecar)))
    kwargs = {"reframe": reframe, "cut_silence": cut_silence,
              "target_lufs": target_lufs, "target_tp": target_tp,
              "sample_rate": sample_rate,
              "loudnorm_track": audio_stream, "channels": channels}
    if size:
        kwargs["width"], kwargs["height"] = size
    # External slopgone may lack the newer fields. Drop exactly
    # the option its FixOptions names as unexpected, one at a
    # time (the recheck then judges honestly and _fix_one notes
    # the drop). The old fixed tiers never dropped width/height,
    # so an engine without a size pin died with UnboundLocalError
    # instead of reframing to its default (loop-233); a TypeError
    # that names no option we passed is a real engine bug and
    # propagates.
    import re
    dropped = []
    remaining = dict(kwargs)
    while True:
        try:
            opts = FixOptions(**remaining)
            break
        except TypeError as exc:
            match = re.search(
                r"unexpected keyword argument '(\w+)'", str(exc))
            if not match or match.group(1) not in remaining:
                raise
            dropped.append(match.group(1))
            del remaining[match.group(1)]
    try:
        detail = fix(analysis, output, opts, cues=cues)
    except TypeError as exc:
        # An engine whose fix() has no cues parameter: retry
        # without captions and report the drop, rather than
        # failing the whole repair (loop-233).
        if cues is None or "cues" not in str(exc):
            raise
        dropped.append("captions")
        detail = fix(analysis, output, opts)
    if dropped:
        # An older external slopgone silently never applied the
        # claimed pins; the recheck then failed unexplained.
        # Surface what was dropped so _fix_one can note it.
        if not isinstance(detail, dict):
            detail = {}
        detail["_dropped_options"] = list(dropped)
    return detail


def _fix_video_cli(exe, path, output, reframe, caption_mode, sidecar,
                   cut_silence=True):
    cmd = [exe, "fix", path, "-o", output, "--json",
           "--reframe", reframe]
    if not cut_silence:
        cmd.append("--keep-silence")
    if caption_mode == "burned":
        cmd.append("--captions-burned")
    elif caption_mode == "sidecar" and sidecar:
        cmd += ["--captions", sidecar]
    proc = subprocess.run(cmd, capture_output=True, text=True,
                          timeout=1800, env=safe_env())
    if proc.returncode != 0 or not os.path.isfile(output):
        tail = (proc.stderr or proc.stdout).strip()[-300:]
        raise RuntimeError(f"slopgone fix failed (exit "
                           f"{proc.returncode}): {tail}")
    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return {}
    return payload if isinstance(payload, dict) else {}


def _fix_audio_only(path, output, target_lufs=-14.0, target_tp=-1.0,
                    stream_index=0, claimed_rate=0, channels=0):
    """Loudnorm an audio-only file to the target LUFS via ffmpeg.

    Dead air is not cut here: trimming speech pauses out of a bare
    audio file without a transcript risks eating words, so this is
    loudness only and the report says so. loudnorm upsamples to
    192kHz internally; aresample back to the SOURCE sample rate
    (clamped to what the output codec supports) so an 8kHz voice
    note does not come back as 48kHz and a 192kHz master is not
    silently downsampled to 48kHz -- either would break a
    sample_rate pin the claim was passing before the fix. A
    claimed sample_rate/channels pin that differs from the source
    is converted to instead (the video path already did; the
    audio-only path preserved the source and left the pin
    failing). Only the claimed stream is carried; extra tracks
    are reported, not silently dropped.
    """
    ffmpeg = safe_which("ffmpeg")
    if not ffmpeg:
        raise _SlopgoneMissing(
            "ffmpeg is not installed; cannot loudnorm audio")
    cmd = [ffmpeg, "-v", "error", "-y", "-i", path,
           "-map", f"0:a:{stream_index}"]
    if output.lower().endswith((".mp3", ".m4a", ".mp4")):
        # Carry cover art through the loudnorm (mp3/m4a covers
        # used to drop silently from m4a, loop-137).
        cmd += ["-map", "0:v?", "-c:v", "copy",
                "-disposition:v", "attached_pic"]
    # Source duration (trim loudnorm/AAC padding back to it),
    # sample rate, and track census from one probe.
    duration = sample_rate = None
    audio_tracks = 1
    source_codec = ""
    ffprobe = safe_which("ffprobe")
    if ffprobe:
        try:
            probe = subprocess.run(
                [ffprobe, "-v", "error", "-print_format", "json",
                 "-show_format", "-show_streams", path],
                capture_output=True, text=True, timeout=60,
                env=safe_env())
            data = json.loads(probe.stdout)
            audio = [s for s in data.get("streams", [])
                     if s.get("codec_type") == "audio"]
            audio_tracks = max(1, len(audio))
            if audio and not 0 <= stream_index < len(audio):
                raise RuntimeError(
                    f"audio_stream {stream_index} requested but "
                    f"{path} has {len(audio)} audio stream(s)")
            stream = audio[stream_index] if audio else {}
            duration = float(stream.get("duration")
                             or data.get("format", {}).get("duration"))
            sample_rate = int(stream.get("sample_rate") or 0) or None
            source_codec = stream.get("codec_name", "") or ""
        except Exception:
            duration = sample_rate = None
    ext = os.path.splitext(output)[1].lower()
    want_rate = claimed_rate or sample_rate or 48000
    if ext == ".opus":
        out_rate = 48000  # Opus always decodes/probes at 48kHz
    elif ext == ".mp3":
        valid = (8000, 11025, 12000, 16000, 22050, 24000, 32000,
                 44100, 48000)
        out_rate = min(valid, key=lambda r: abs(r - want_rate))
    elif ext in (".m4a", ".aac", ".mp4"):
        valid = (8000, 11025, 12000, 16000, 22050, 24000, 32000,
                 44100, 48000, 64000, 88200, 96000)
        out_rate = min(valid, key=lambda r: abs(r - want_rate))
    else:  # wav/flac/ogg/...: claimed rate, else the source rate
        out_rate = want_rate
    tp = max(-9.0, min(0.0, target_tp))
    af = f"loudnorm=I={target_lufs}:TP={tp}:LRA=11,"
    if target_tp < -1.0:
        # Strict claimed true-peak bound: loudnorm overshoots its
        # ceiling on sparse transients (see _videofix.fix).
        af += f"alimiter=limit={10 ** ((tp - 0.5) / 20.0):.4f}" \
              ":level=false,"
    layout = ""
    if channels in (1, 2):
        layout = ",aformat=channel_layouts=" + (
            "mono" if channels == 1 else "stereo")
    af += f"aresample={out_rate}{layout}"
    if duration:
        af += f",atrim=duration={duration:.3f}"
    cmd += ["-af", af]
    # Preserve the source codec where the container allows it:
    # ffmpeg's defaults silently turned a 24-bit WAV master into
    # 16-bit and an Opus .ogg into Vorbis, breaking codec pins
    # (and, for WAV, truncating the master) during a loudness fix.
    codec = None
    if ext == ".wav" and source_codec.startswith("pcm_"):
        codec = source_codec
    elif ext in (".ogg", ".oga", ".opus"):
        codec = {"opus": "libopus", "vorbis": "libvorbis"}.get(
            source_codec)
    elif ext == ".flac":
        codec = "flac"
    if codec:
        cmd += ["-c:a", codec]
    cmd += ["-disposition:a:0", "default"]
    cmd.append(output)
    proc = subprocess.run(cmd, capture_output=True, text=True,
                          timeout=600, env=safe_env())
    if proc.returncode != 0 or not os.path.isfile(output):
        raise RuntimeError("ffmpeg loudnorm failed: "
                           + (proc.stderr or "").strip()[-300:])
    return {"loudnorm_only": True,
            "extra_audio_tracks_dropped": audio_tracks - 1,
            "loudnorm_track": stream_index,
            "audio_tracks": audio_tracks,
            "sample_rate": out_rate}


def _fix_one(path, checks, found, failing=None) -> dict:
    """Fix one media file. Returns a report entry; never raises."""
    entry = {"path": path, "fixed_path": None, "ok": False,
             "notes": [], "error": None,
             "score_before": None, "score_after": None}
    # Content decides audio-vs-video, not the extension (see
    # _stream_summary); fall back to the extension when ffprobe
    # cannot read the file at all.
    summary = _stream_summary(path)
    if summary is not None and (summary["video"] or summary["audio"]):
        audio_only = not summary["video"]
    else:
        audio_only = os.path.splitext(path)[1].lower() in _AUDIO_ONLY_EXTS
    # Reserved (O_EXCL) just before the engine runs, below: naming
    # the output here and creating it minutes later let a planted
    # symlink or a concurrent fix claim the name in between.
    output = None
    caption_mode, sidecar, caption_note = _caption_plan(path, checks)
    reframe, reframe_note, reframe_size = _reframe_plan(
        checks, source=(summary or {}).get("display_size"))
    # One judged track everywhere (loop-96): explicit claim
    # selection, else disposition-default. Target bounds, pins,
    # silence scan/cut and loudnorm all follow it.
    default_ordinal = _default_audio_ordinal(summary)
    selected, selected_explicit, conflicts = \
        _selected_audio_ordinal(checks, summary)
    # A failing explicit selection outranks a passing one: with
    # track 0 claimed-and-passing and track 1 claimed-and-quiet,
    # loudnorming track 0 (first listed) left the failure in
    # place. Conflicts still record every other claimed track.
    failing_audio = [c for c in (failing or [])
                     if c.get("type") in ("audio", "video-score")]
    if failing_audio:
        # Effective track of the first failing audio/score check
        # (explicit, else default) is the one to repair.
        first = failing_audio[0]
        selected = int(first["audio_stream"]) \
            if first.get("audio_stream") is not None \
            else default_ordinal
        selected_explicit = first.get("audio_stream") is not None
        conflicts = [v for v in _explicit_audio_streams(checks)
                     if v != selected]
    entry["audio_stream"] = selected
    entry["audio_only"] = audio_only
    if summary and summary.get("audio"):
        entry["audio_streams"] = summary["audio"]
        indices = summary.get("audio_indices") or []
        entry["audio_stream_index"] = indices[selected] \
            if selected < len(indices) else None
        if summary["audio"] > 1:
            entry["notes"].append(
                f"{summary['audio']} audio tracks; loudnorm and "
                f"dead-air cuts follow track {selected} "
                f"({'explicit audio_stream' if selected_explicit else 'disposition-default'}"
                f", default track {default_ordinal}); "
                + ("other tracks are not carried into the "
                   "fixed file" if audio_only else
                   "other tracks are carried through the same "
                   "cuts and the default-track flag is preserved"))
        if conflicts:
            entry["notes"].append(
                "claim explicitly selects several audio tracks "
                f"({selected} and {', '.join(map(str, conflicts))}); "
                f"fix loudnorms track {selected} only, the other "
                "claimed track(s) recheck as they are"
                + (" (dropped from the audio-only fixed file)"
                   if audio_only else ""))
    target_lufs = _target_lufs(checks, selected, default_ordinal)
    target_tp = _target_tp(checks, selected, default_ordinal)
    cut_silence, cut_note = (True, None) if audio_only else \
        _cut_plan(path, checks, selected=selected)
    if not audio_only:
        entry["notes"].append(caption_note)
        entry["notes"].append(reframe_note)
        if summary and summary["subtitle"]:
            # Every caption mode: with a sidecar burned in (or
            # captions_burned claimed) the soft track still drops,
            # and that used to happen silently (loop-137).
            entry["notes"].append(
                f"embedded subtitle stream(s) ({summary['subtitle']}) "
                "are not carried into the fixed file; the original "
                "keeps them")
        if summary and summary.get("attached_pics"):
            entry["notes"].append(
                "cover art (attached picture) is not carried into "
                "the fixed file; the original keeps it")
        if summary and summary.get("chapters"):
            entry["notes"].append(
                f"{summary['chapters']} chapter marker(s) are "
                "retimed onto the fixed file's timeline (markers "
                "inside cut dead air clamp or drop)")
        data_codecs = [c for c in (summary or {}).get(
            "data_codecs", []) if c and c != "bin_data"]
        if data_codecs:
            entry["notes"].append(
                f"data stream(s) ({', '.join(data_codecs)}) are "
                "not carried into the fixed file; the original "
                "keeps them")
        if summary and summary["video"] > 1:
            entry["notes"].append(
                f"{summary['video'] - 1} extra video stream(s) "
                "(alternate angle/thumbnail) are not carried into "
                "the fixed file; the original keeps them")
        if summary and any(p.startswith("yuva")
                           for p in summary.get("pix_fmts", [])):
            entry["notes"].append(
                "source has an alpha channel; the fixed mp4 is "
                "opaque (alpha dropped)")
        if summary and summary.get("rotation"):
            entry["notes"].append(
                f"source rotation {summary['rotation']} is baked "
                "into the fixed file's pixels (display dimensions); "
                "a width/height pin on the coded dimensions will "
                "not match it")
        if summary and not summary["audio"]:
            entry["notes"].append(
                "source has no audio stream; fix cannot invent "
                "sound, so audio/has_audio checks will still fail")
        failing_checks = failing or []
        if any(c.get("type") in ("video", "audio")
               and c.get("max_duration") is not None
               for c in failing_checks):
            entry["notes"].append(
                "claim caps max_duration; fix shortens only by "
                "cutting dead air, so a file that is simply too "
                "long will still fail after the fix")
        if any(c.get("type") in ("video", "audio")
               and c.get("min_duration") is not None
               for c in failing_checks):
            entry["notes"].append(
                "claim requires min_duration; fix cannot lengthen "
                "a file, so a too-short file will still fail "
                "after the fix")
        if any(c.get("type") == "video"
               and c.get("has_audio") is False
               for c in failing_checks):
            entry["notes"].append(
                "claim requires has_audio: false; fix does not "
                "strip audio, so that check will still fail "
                "after the fix")
        for check in checks:
            if check.get("type") == "video" and (
                    check.get("min_fps") is not None
                    or check.get("max_fps") is not None):
                entry["notes"].append(
                    "claim pins fps "
                    f"(min={check.get('min_fps')}, "
                    f"max={check.get('max_fps')}); fix does not "
                    "duplicate or drop frames to meet it, so an "
                    "out-of-range frame rate will still fail")
                break
        claimed_channels = _claimed_channels(
            checks, selected, default_ordinal)
        if claimed_channels not in (0, 1, 2):
            entry["notes"].append(
                f"claim pins channels={claimed_channels}; "
                "fix only converts mono/stereo, so that check "
                "will still fail")
        # Codec conversion honesty even without a pin: the fixed
        # file is always h264/aac mp4.
        if summary and not any(
                c.get("video_codec") or c.get("audio_codec")
                for c in checks):
            src_v = summary.get("video_codec")
            codecs = summary.get("audio_codecs") or []
            src_a = codecs[selected] if selected < len(codecs) else None
            if (src_v and src_v != "h264") or (src_a and src_a != "aac"):
                entry["notes"].append(
                    f"source codecs {src_v or '?'}/{src_a or '?'} "
                    "are re-encoded to h264/aac in the fixed mp4")
        # The fixed file is always h264/aac; a codec pin naming
        # anything else cannot pass the recheck. Say so up front
        # instead of letting it read as a fix that almost worked.
        for check in checks:
            for field, ours in (("video_codec", "h264"),
                                ("audio_codec", "aac")):
                wanted = check.get(field)
                if wanted is None:
                    continue
                names = [wanted] if isinstance(wanted, str) \
                    else list(wanted)
                if ours not in {str(n).lower() for n in names}:
                    entry["notes"].append(
                        f"claim pins {field}={wanted!r}; the fixed "
                        f"file is {ours}, so that check will still "
                        "fail after the fix")
    if audio_only and summary:
        # The video branch notes every stream it drops; the
        # audio-only loudnorm dropped embedded subtitles/data
        # silently (loop-233: a subtitled .mkv voice note came
        # back .m4a with no subtitle and a PASS).
        if summary.get("subtitle"):
            entry["notes"].append(
                f"embedded subtitle stream(s) ({summary['subtitle']}) "
                "are not carried into the fixed file; the original "
                "keeps them")
        data_codecs = [c for c in summary.get("data_codecs", [])
                       if c and c != "bin_data"]
        if data_codecs:
            entry["notes"].append(
                f"data stream(s) ({', '.join(data_codecs)}) are "
                "not carried into the fixed file; the original "
                "keeps them")
        # Codec-pin honesty, mirroring the video branch: the
        # loudnorm preserves some source codecs and converts
        # others (FLAC-in-.ogg comes back Vorbis).
        out_ext = os.path.splitext(
            _fixed_candidate(path, True, 1))[1].lower()
        codecs = summary.get("audio_codecs") or []
        src_codec = codecs[selected] if selected < len(codecs) \
            else ""
        fixed_codec = {
            ".mp3": "mp3", ".m4a": "aac", ".aac": "aac",
            ".flac": "flac", ".opus": "opus",
            ".wav": src_codec if src_codec.startswith("pcm_")
            else "pcm_s16le",
            ".ogg": src_codec if src_codec in ("opus", "vorbis")
            else "vorbis",
            ".oga": src_codec if src_codec in ("opus", "vorbis")
            else "vorbis",
        }.get(out_ext, "aac")
        for check in checks:
            wanted = check.get("audio_codec")
            if wanted is None:
                continue
            names = [wanted] if isinstance(wanted, str) \
                else list(wanted)
            if fixed_codec not in {str(n).lower() for n in names}:
                entry["notes"].append(
                    f"claim pins audio_codec={wanted!r}; the fixed "
                    f"file is {fixed_codec}, so that check will "
                    "still fail after the fix")
    if cut_note:
        entry["notes"].append(cut_note)
    # Taste bounds on a failing audio check are not repaired by
    # the loudnorm this fix is about to run (loop-269: a finale
    # spike and flat-topped clipping both came back [FIXED]
    # with the same failure and no note naming why).
    seen_fields = set()
    for check in (failing or []):
        if check.get("type") != "audio":
            continue
        for field, guidance in _NON_AUTOFIXABLE_AUDIO_FIELDS.items():
            if check.get(field) is not None \
                    and field not in seen_fields:
                seen_fields.add(field)
                entry["notes"].append(
                    f"claim bounds {field}; that failure is not "
                    f"auto-fixable -- {guidance}; loudness/"
                    "true-peak repairs still run")
    burned = caption_mode == "burned"
    profile = _score_profile(checks)
    score_stream = _score_audio_stream(checks)
    if not audio_only:
        before = _score(path, burned, profile,
                        audio_stream=score_stream)
        if before:
            entry["score_before"] = before.get("score")
            entry["failing_legs_before"] = _failing_legs(before)
            for leg in entry["failing_legs_before"]:
                guidance = _NON_AUTOFIXABLE_LEGS.get(leg)
                if guidance:
                    entry["notes"].append(
                        f"score leg {leg} fails and caps the "
                        f"score; it is not auto-fixable -- "
                        f"{guidance}; measurable repairs still "
                        "run and the recheck judges the cap")
    try:
        if not audio_only and found is None:
            raise _SlopgoneMissing(
                "no video fix engine available; video fix unavailable "
                "— reinstall showproof (the engine is vendored in), or "
                "install slopgone from its source checkout "
                "(pip install -e <slopgone-checkout>; it is not on "
                "PyPI) (see `showproof doctor`)")
        # Multi-track coherence (loop-96) is a vendored-engine
        # contract: an external slopgone may loudnorm its own
        # default track and reset the output default flag. Route
        # multi-track files to the vendored engine and say so.
        if not audio_only and summary and summary.get("chapters") \
                and found and found[0] != "vendored":
            entry["notes"].append(
                "chaptered file: vendored fix engine used so "
                "chapter markers are retimed through the cuts "
                "instead of copied with the original timeline")
            found = ("vendored", None)
        if not audio_only and summary and summary.get("audio", 0) > 1 \
                and found and found[0] != "vendored":
            entry["notes"].append(
                "multi-track file: vendored fix engine used so "
                "the claimed/default audio track is the one "
                "loudnormed and the default flag is preserved")
            found = ("vendored", None)
        output = _reserve_fixed_path(path, audio_only=audio_only)
        if audio_only:
            detail = _fix_audio_only(
                path, output, target_lufs=target_lufs,
                target_tp=target_tp,
                stream_index=selected,
                claimed_rate=_claimed_sample_rate(
                    checks, selected, default_ordinal),
                channels=_claimed_channels(
                    checks, selected, default_ordinal))
            entry["notes"].append(
                f"audio-only file: loudnorm to {target_lufs:g} LUFS "
                "only, dead air not cut")
            if summary and summary.get("attached_pics") and not \
                    output.lower().endswith((".mp3", ".m4a", ".mp4")):
                entry["notes"].append(
                    "cover art (attached picture) is not carried "
                    "into the fixed file; the original keeps it")
        elif found[0] in ("import", "vendored"):
            detail = _fix_video_import(
                path, output, reframe, caption_mode, sidecar,
                vendored=found[0] == "vendored",
                target_lufs=target_lufs, cut_silence=cut_silence,
                target_tp=target_tp,
                sample_rate=_claimed_sample_rate(
                    checks, selected, default_ordinal),
                # No audio stream at all: there is no track to
                # select. Passing the default ordinal 0 made the
                # engine's probe/loudnorm-track validation raise
                # ("audio_stream 0 requested but ... has 0 audio
                # stream(s)"), so the whole fix failed and its
                # honest "cannot invent sound" note was cleared
                # with the other plan notes. None = no judged
                # track; the video still re-encodes and the
                # audio/has_audio recheck fails honestly.
                audio_stream=None if summary is not None
                and not summary.get("audio") else selected,
                size=reframe_size,
                channels=_claimed_channels(
                    checks, selected, default_ordinal))
        else:
            detail = _fix_video_cli(found[1], path, output, reframe,
                                    caption_mode, sidecar,
                                    cut_silence=cut_silence)
            if reframe_size and reframe_size != (1080, 1920):
                entry["notes"].append(
                    "slopgone CLI has no size flag; reframe landed "
                    f"on 1080x1920, not the claimed "
                    f"{reframe_size[0]}x{reframe_size[1]}")
            if target_lufs != -14.0:
                entry["notes"].append(
                    "slopgone CLI has no loudness-target flag; "
                    f"loudnorm aimed at -14 LUFS, not the claimed "
                    f"{target_lufs:g}")
            if target_tp != -1.0:
                entry["notes"].append(
                    "slopgone CLI has no true-peak flag; the "
                    f"claimed ceiling ({target_tp:g} dBTP target) "
                    "was not applied by the fix")
            _rate = _claimed_sample_rate(checks, selected,
                                         default_ordinal)
            if _rate:
                entry["notes"].append(
                    "slopgone CLI has no sample-rate flag; the "
                    f"claimed sample_rate={_rate} pin was not "
                    "applied by the fix")
            _chans = _claimed_channels(checks, selected,
                                       default_ordinal)
            if _chans:
                entry["notes"].append(
                    "slopgone CLI has no channels flag; the "
                    f"claimed channels={_chans} pin was not "
                    "applied by the fix")
        # An engine that reports success but leaves the reserved
        # placeholder empty (or swaps in a symlink) has not fixed
        # anything: [FIXED] with no file behind it is a fake, even
        # though the recheck would FAIL honestly afterwards.
        if os.path.islink(output) or not os.path.isfile(output) \
                or os.path.getsize(output) == 0:
            raise RuntimeError(
                "fix engine reported success but wrote no usable "
                "output file")
        _validate_fixed_output(output, audio_only, selected)
        # Score inside the try: Ctrl-C during the after-score
        # used to leave a complete-looking .fixed file orphaned
        # with no report or fixed claim (loop-233).
        captions_actually_burned = bool(
            isinstance(detail, dict)
            and detail.get("captions_burned"))
        score_after_value = None
        if not audio_only:
            after_score = _score(
                output, burned or captions_actually_burned,
                profile, audio_stream=score_stream)
            if after_score:
                score_after_value = after_score.get("score")
                entry["failing_legs_after"] = \
                    _failing_legs(after_score)
    except BaseException as exc:  # a failed fix is reported, never faked
        if not isinstance(exc, Exception):
            # Ctrl-C / SystemExit mid-encode: remove the reserved
            # placeholder or partial encode before propagating, so
            # no truncated file sits at the .fixed name looking
            # like a finished repair.
            if output and os.path.lexists(output):
                try:
                    os.unlink(output)
                except OSError:
                    pass
            raise
        # Expected, user-facing failures (missing engine) read as plain
        # sentences; unexpected ones keep their class name for debugging.
        entry["error"] = (str(exc) if isinstance(exc, _SlopgoneMissing)
                          else f"{type(exc).__name__}: {exc}")
        # Plan notes ("reframed to ...") describe work that did not
        # happen; a failed fix must not read like a partial success.
        entry["notes"] = []
        if output and os.path.lexists(output):
            try:
                os.unlink(output)  # no half-written "fixed" file
            except OSError:
                pass
        return entry
    entry["ok"] = True
    entry["fixed_path"] = output
    if isinstance(detail, dict):
        for key in ("duration_before", "duration_after",
                    "captions_burned", "loudnorm_track",
                    "audio_tracks"):
            if key in detail:
                entry[key] = detail[key]
        if detail.get("extra_audio_tracks"):
            entry["notes"].append(
                f"{detail['extra_audio_tracks']} extra audio "
                "track(s) carried through the same cuts")
        if detail.get("extra_audio_tracks_dropped"):
            entry["notes"].append(
                f"{detail['extra_audio_tracks_dropped']} extra audio "
                "track(s) not carried into the fixed file; the "
                "original keeps them")
        if detail.get("_dropped_options"):
            entry["notes"].append(
                "external slopgone does not accept "
                + "/".join(detail["_dropped_options"])
                + "; those options were not applied by the "
                "fix and the recheck judges them as-is (the "
                "vendored engine applies them)")
        if detail.get("hdr_tonemapped"):
            entry["notes"].append(
                "HDR source tonemapped to SDR bt709")
        elif detail.get("hdr_source"):
            entry["notes"].append(
                "HDR source could not be tonemapped (no zscale); "
                "pixels were retagged SDR bt709 and may look "
                "washed out")
    # A sidecar that produced no captions in range (empty file, cues
    # past the end) must not be reported as burned, and must not
    # inflate score_after with declared-captions credit.
    if caption_mode == "sidecar" and not captions_actually_burned \
            and not audio_only:
        entry["notes"] = [
            (f"sidecar {os.path.basename(sidecar)} produced no "
             "captions inside the video; none burned"
             if note == caption_note else note)
            for note in entry["notes"]]
    entry["score_after"] = score_after_value
    return entry


def _dead_air_scan(path: str, checks: list) -> dict | None:
    """Cuttable dead air in a claimed video, or None.

    The gate this closes: fix used to target only FAILing checks, so
    a claim with no dead-air-sensitive check PASSed over seconds of
    silence and fix changed nothing while promising dead-air repair.
    Returns {"seconds", "longest", "estimated_after"} when silence
    gaps >= 0.45s (the engine's min_gap_cut) total >= 1s and either
    exceed 8% of the runtime (the score's dead-air bound) or include
    one gap >= 2s. ``{"protected": reason}`` when the claim itself
    asks for the silence or pins a duration the cut would break.
    """
    summary = _stream_summary(path)
    if summary is not None and not summary["video"]:
        return None  # bare audio: loudnorm only, never cut (see above)
    if summary is None and \
            os.path.splitext(path)[1].lower() in _AUDIO_ONLY_EXTS:
        return None
    if _score_profile(checks) == "sfx":
        return {"protected":
                "claim declares video-score profile 'sfx' (SFX-only); "
                "silence left alone as intentional"}
    for check in checks:
        if check.get("type") == "audio" and \
                check.get("min_silence_ratio") is not None:
            return {"protected":
                    "claim requires silence (audio min_silence_ratio="
                    f"{check['min_silence_ratio']}); dead air left "
                    "alone as intentional"}
    try:
        from ._videofix.analyze import silences_and_loudness
        from ._videofix.probe import probe
        selected, _explicit, _conflicts = \
            _selected_audio_ordinal(checks, summary)
        info = probe(path, audio_stream=selected)
        if not info.has_audio or not info.duration:
            return None
        # Adaptive: a quiet-but-audible recording is not dead air.
        # Measured on the selected track (loop-96): dead air on a
        # non-default track must not cut the claimed track's speech.
        silences, loudness = silences_and_loudness(
            path, duration=info.duration,
            audio_stream_index=info.audio_stream_index)
        gaps = [s for s in silences if s.duration >= 0.45]
    except Exception:
        return None  # scan unavailable; FAIL-driven fixing still runs
    seconds = sum(s.duration for s in gaps)
    longest = max((s.duration for s in gaps), default=0.0)
    if seconds < 1.0 or (seconds / info.duration <= 0.08
                          and longest < 2.0):
        return None
    if seconds >= 0.95 * info.duration:
        # Nothing to keep: cutting "dead air" that is the whole
        # soundtrack would leave a stub. Say so instead of
        # targeting a fix that cannot cut (the engine keeps the
        # full file) while the note claims it is cutting.
        try:
            integrated = float(loudness.get("input_i"))
        except (TypeError, ValueError):
            integrated = float("-inf")
        if integrated <= -60.0:
            return {"protected":
                    "audio is silent throughout; there is no speech "
                    "to keep, so dead air cannot be cut"}
    # Engine keeps 0.12s of air on each side of a cut gap.
    estimated_after = info.duration - sum(
        max(0.0, s.duration - 0.24) for s in gaps)
    for check in checks:
        floor = check.get("min_duration") if check.get("type") in (
            "video", "audio") else None
        if floor and estimated_after < floor:
            return {"protected":
                    f"dead air found ({seconds:.1f}s) but cutting it "
                    f"would leave ~{estimated_after:.1f}s, below the "
                    f"claim's min_duration {floor}s; widen the "
                    "duration range to let fix cut"}
    return {"seconds": round(seconds, 2), "longest": round(longest, 2),
            "estimated_after": round(estimated_after, 2)}


def _assert_bundle_safe(outdir: str, claim_path: str, claim) -> None:
    """Refuse an after-fix bundle that would overwrite the proof.

    MCP guarded its outdir and `check --bundle` guarded its own,
    but CLI/API fix did not: `--bundle <claim dir>` overwrote an
    evidence file named index.html (or the claim itself when it
    was named receipt.json, or the original video when its name
    was index.html) after the recheck, then reported PASS over
    the destroyed evidence. Runs before the before-checks, so a
    bad bundle path is a usage error with no command side
    effects and no repair. Symlink bundle files are neutralised
    by the no-follow writer and only collide with their own
    directory entry (same rule as cli._assert_outputs_safe).
    """
    if os.path.lexists(outdir) and not os.path.isdir(outdir):
        raise ValueError(
            "evidence bundle output is not a directory: "
            f"{redact_text(outdir)}")
    from .watch import watched_paths
    protected = watched_paths(claim_path, claim)

    def path_key(path):
        absolute = os.path.abspath(path)
        return os.path.join(os.path.realpath(os.path.dirname(absolute)),
                            os.path.basename(absolute))

    for name in ("index.html", "receipt.json", "receipt.md"):
        output = os.path.join(outdir, name)
        for other in protected:
            if path_key(output) in (path_key(other),
                                    os.path.realpath(other)):
                raise ValueError(
                    "the evidence bundle must not overwrite the "
                    f"claim or its evidence: {redact_text(output)}")
            if os.path.islink(output):
                continue
            if os.path.realpath(output) == os.path.realpath(other):
                raise ValueError(
                    "the evidence bundle must not overwrite the "
                    f"claim or its evidence: {redact_text(output)}")
            try:
                if os.path.exists(output) and os.path.exists(other) \
                        and not os.path.islink(other) \
                        and os.path.samefile(output, other):
                    raise ValueError(
                        "the evidence bundle must not overwrite "
                        "the claim or its evidence: "
                        f"{redact_text(output)}")
            except OSError:
                pass


def _claim_fingerprint(claim_path: str, claim) -> dict:
    """Content hash of the claim file and its includes.

    Fix runs for minutes; a claim edited mid-fix (weakened by an
    agent, tightened by the owner, rewritten by its own command
    check) means the fixed claim and after verdict describe the
    claim as loaded, not the file now on disk. Detect and say so
    instead of silently PASSing a stale claim.
    """
    fingerprint = {}
    for path in [claim_path] + list(claim.includes or []):
        try:
            digest = hashlib.sha256()
            with open(path, "rb") as fh:
                for chunk in iter(lambda: fh.read(1 << 20), b""):
                    digest.update(chunk)
            fingerprint[os.path.abspath(path)] = digest.hexdigest()
        except OSError:
            fingerprint[os.path.abspath(path)] = None
    return fingerprint


def fix_claim(claim_path: str, outdir: str | None = None,
              jobs: int = 1, no_commands: bool = False,
              min_strength=None) -> dict:
    """Check -> fix measurable video failures -> recheck.

    Returns a JSON-serializable report. Writes only ``*.fixed.*``
    files next to the originals and ``<claim>.fixed.json``; originals
    and the original claim are never modified. ``outdir`` receives
    the after-fix evidence bundle when given.

    ``no_commands`` is safe mode for untrusted claims (CLI
    ``fix --no-commands``, MCP ``no_commands: true``): the before
    and after checks run with the same blocking as ``check
    --no-commands`` -- command checks and screenshot ``url``
    capture FAIL as blocked without executing and ``url`` checks
    fetch public addresses only, so the after verdict cannot
    PASS -- while media
    repair still writes new ``*.fixed.*`` files. Without it, fix
    executes the claim's command checks twice (before and after).

    ``min_strength`` is the operator proof-strength gate (CLI
    ``fix --min-strength``, MCP ``min_strength``), same semantics
    as ``check``: below the gate the before/after verdict is FAIL
    even when every check passes, recorded as ``strength_gate``.
    Fix repairs media, not claim strength, so a gate the claim
    cannot clear stays FAIL after an otherwise successful fix --
    strengthen the claim, then re-run.
    """
    from .checks import run_checks
    from .claim import load_claim

    if min_strength is not None:
        # Validate before any check executes: a mistyped gate is
        # an error, never discovered after command side effects.
        from .strength import validate_min_strength
        min_strength = validate_min_strength(min_strength)
    claim = load_claim(claim_path)
    if outdir:
        _assert_bundle_safe(outdir, claim_path, claim)
    fingerprint = _claim_fingerprint(claim_path, claim)
    before_results = run_checks(claim, jobs=jobs,
                                no_commands=no_commands)
    report = {
        "claim_file": claim_path,
        "task": claim.task,
        "no_commands": bool(no_commands),
        "before": {"verdict": _verdict(before_results),
                   "passed": sum(1 for r in before_results if r.passed),
                   "total": len(before_results),
                   "checks": [_result_dict(r) for r in before_results]},
        "after": None,
        "fixed_claim_file": None,
        "fixes": [],
        "unfixable": [],
        "changed": False,
    }

    def apply_gate(claim_obj, section):
        if min_strength is None:
            return None
        from .strength import proof_strength, strength_gate
        gate = strength_gate(proof_strength(claim_obj),
                             min_strength)
        section["strength_gate"] = gate
        if not gate["passed"]:
            section["verdict"] = "FAIL"
        return gate

    def finish(gate_claim):
        # After gate judges the claim actually rechecked (the
        # fixed claim when one was written, else the original);
        # before gate was applied to the original at load.
        gate = apply_gate(gate_claim, report["after"])
        if gate is not None:
            report["strength_gate"] = gate
        known = _known_secret_values(
            {"task": claim.task, "claim": claim.claim,
             "agent": claim.agent, "checks": claim.checks})
        for value in _collect_labelled_values(report):
            if value not in known:
                known.append(value)
        # Same echo bound as summarize(): before/after check
        # names, failures, and evidence quote the claim's
        # path/command/url/needle strings verbatim.
        return _bound_echo(_scrub_known_secrets(report, known))

    apply_gate(claim, report["before"])

    def note_claim_changed():
        if report.get("claim_changed_during_fix"):
            return
        if _claim_fingerprint(claim_path, claim) != fingerprint:
            report["claim_changed_during_fix"] = True
            report.setdefault("notes", []).append(
                "the claim file changed while fix was running; "
                "the fixed claim and after verdict describe the "
                "claim as loaded at the start, not the file now "
                "on disk — re-run fix to judge the current claim")

    # Group failing fixable checks by media file. Keyed by file
    # identity (dev, ino), so symlink and hardlink aliases of one
    # file are one target, not two fixes judged by split bounds:
    # the same file claimed through a symlink and its real name is
    # one file, and used to be fixed twice into two different
    # outputs (one reframed, one not).
    targets: dict = {}  # _file_key -> [display_path, [checks]]
    stale_files: set = set()
    for check, result in zip(claim.checks, before_results):
        if result.passed:
            continue
        if check.get("type") not in FIXABLE_TYPES or not check.get("path"):
            blocked = no_commands and any(
                "blocked by --no-commands" in failure
                for failure in result.failures)
            report["unfixable"].append({
                "type": check.get("type"),
                "name": result.name,
                "failures": list(result.failures),
                "reason": ("blocked by --no-commands safe mode; "
                           "read this check, and only re-run fix "
                           "without --no-commands if you trust it"
                           if blocked else
                           "not a measurable video/audio failure; "
                           "fix the work itself, then re-check"),
            })
            continue
        if result.failures and all(
                f.startswith(("stale evidence:",
                              "future-dated evidence:"))
                for f in result.failures):
            # Staleness is not a measurable media defect:
            # re-encoding would only refresh the mtime and launder
            # old evidence into a fresh PASS. Refuse that repair;
            # dead-air cutting below may still target the file for
            # a real defect, and then the note there names this.
            report["unfixable"].append({
                "type": check.get("type"),
                "name": result.name,
                "failures": list(result.failures),
                "reason": "evidence is stale/future-dated; fix "
                          "will not re-encode just to refresh "
                          "the timestamp -- produce fresh "
                          "evidence, then re-check",
            })
            stale_files.add(_file_key(
                _resolve(check["path"], claim.base_dir)))
            continue
        path = _resolve(check["path"], claim.base_dir)
        if not os.path.isfile(path):
            report["unfixable"].append({
                "type": check.get("type"),
                "name": result.name,
                "failures": list(result.failures),
                "reason": f"media file does not exist: {path}; "
                          f"nothing to fix",
            })
            continue
        if any(f.startswith(("stale evidence:",
                              "future-dated evidence:"))
               for f in result.failures):
            stale_files.add(_file_key(path))
        targets.setdefault(_file_key(path), [path, []])[1].append(check)

    # Dead air no check caught: scan every claimed video not already
    # targeted, PASS or FAIL. Without this, a claim lacking a
    # dead-air-sensitive check PASSed over silence and fix was a
    # no-op despite promising dead-air repair.
    claimed: dict = {}
    for check in claim.checks:
        if check.get("type") in FIXABLE_TYPES and check.get("path"):
            path = _resolve(check["path"], claim.base_dir)
            if os.path.isfile(path):
                claimed.setdefault(
                    _file_key(path), [path, []])[1].append(check)
    for key, (path, checks) in claimed.items():
        if key in targets:
            continue  # engine already cuts silence for FAIL targets
        scan = _dead_air_scan(path, checks)
        if not scan:
            continue
        if scan.get("protected"):
            report.setdefault("notes", []).append(
                f"{os.path.basename(path)}: {scan['protected']}")
            continue
        targets[key] = [path, checks]
        report.setdefault("notes", []).append(
            f"{os.path.basename(path)}: claim did not catch "
            f"{scan['seconds']}s of dead air (longest gap "
            f"{scan['longest']}s); cutting it — add a video-score "
            "check to gate dead air in `check` itself")

    for key, (path, _checks) in targets.items():
        if key in stale_files:
            report.setdefault("notes", []).append(
                f"{os.path.basename(path)}: a check failed on "
                "stale/future-dated evidence; the fixed file is "
                "fresh only because fix just wrote it -- that "
                "proves the re-encode time, not that the work "
                "itself is new")

    if not targets:
        report["after"] = report["before"]
        checks_passed = all(r.passed for r in before_results)
        gate = report["before"].get("strength_gate")
        if checks_passed and gate and not gate["passed"]:
            report["note"] = (
                "every check passes, but proof strength "
                f"{gate['score']}/100 is below --min-strength "
                f"{gate['min_strength']}; fix repairs media, not "
                "claim strength -- strengthen the claim (see "
                "`showproof lint`), then re-run; nothing changed")
        elif checks_passed:
            report["note"] = ("already PASS; nothing changed, no "
                              "fixed file written")
        else:
            report["note"] = ("no fixable video/audio failures; "
                              "nothing changed")
        note_claim_changed()
        return finish(claim)

    found = _find_slopgone()
    fixed_map = {}
    fixed_entries = {}
    fixed_originals = []
    for key, (path, checks) in targets.items():
        # Every check naming this file informs captions/framing,
        # not only the failing ones.
        all_checks = [c for c in claim.checks
                      if c.get("path")
                      and _file_key(
                          _resolve(c["path"], claim.base_dir)) == key]
        try:
            entry = _fix_one(path, all_checks, found,
                             failing=checks)
        except BaseException:
            # Ctrl-C on a later file: earlier files' fixed
            # outputs have no fixed claim or report yet, so
            # they are orphans that look like finished repairs.
            # Remove this run's outputs before propagating
            # (loop-233); originals are never touched.
            for done in fixed_map.values():
                try:
                    os.unlink(done)
                except OSError:
                    pass
            raise
        report["fixes"].append(entry)
        if entry["ok"]:
            fixed_map[key] = entry["fixed_path"]
            fixed_entries[key] = entry
            fixed_originals.append(path)
        else:
            report["unfixable"].append({
                "type": "video", "name": os.path.basename(path),
                "path": path,
                "failures": [entry["error"]],
                "reason": "fix engine could not repair this file",
            })

    if not fixed_map:
        report["after"] = report["before"]
        report["note"] = "no fix succeeded; nothing changed"
        note_claim_changed()
        return finish(claim)

    # Rewrite the claim onto the fixed files. Checks are copied, not
    # weakened: same bounds, new artifact. Only the fixable
    # video/video-score/audio checks move: a file/text/json check
    # naming the same artifact (sha256 pin, contains needle,
    # min_bytes) was a statement about the ORIGINAL bytes, and
    # repointing it either broke a passing pin on the re-encode
    # or let a bigger fixed file satisfy a size the original
    # failed. Those keep judging the original, flagged in a note.
    # Command checks still name the original in their command
    # string — flagged, not rewritten.
    claim_dir = os.path.dirname(os.path.abspath(claim_path))
    new_checks = []
    kept_original = []
    for check in claim.checks:
        new_check = copy.deepcopy(check)
        raw_path = new_check.get("path")
        if raw_path:
            resolved = os.path.realpath(
                _resolve(raw_path, claim.base_dir))
            key = _file_key(_resolve(raw_path, claim.base_dir))
            if key in fixed_map:
                if new_check.get("type") in FIXABLE_TYPES:
                    new_check["path"] = os.path.relpath(
                        fixed_map[key], claim_dir)
                    # Audio-only fix keeps ONE track (the selected
                    # one), so it is track 0 in the fixed file: an
                    # explicit audio_stream naming that kept track
                    # is remapped, not left pointing past the end
                    # of the fixed file (loop-96). A check naming
                    # a dropped track keeps its ordinal and fails
                    # honestly -- remapping it would judge a
                    # different track than claimed.
                    entry = fixed_entries.get(key) or {}
                    if entry.get("audio_only") and \
                            new_check.get("type") == "audio" and \
                            new_check.get("audio_stream") is not None \
                            and int(new_check["audio_stream"]) == \
                            entry.get("audio_stream"):
                        if int(new_check["audio_stream"]) != 0:
                            report.setdefault("notes", []).append(
                                "audio-only fixed file keeps only "
                                f"track {entry['audio_stream']}, now "
                                "track 0; the fixed claim's "
                                "audio_stream was remapped to 0 "
                                "(same track, same bounds)")
                        new_check["audio_stream"] = 0
                else:
                    kept_original.append(new_check.get("type"))
                    # Included checks carry an absolute rebased
                    # path; write it claim-relative like the rest
                    # so the fixed claim stays portable.
                    new_check["path"] = os.path.relpath(
                        resolved, claim_dir)
            elif os.path.isabs(raw_path):
                # Included checks arrive with absolute rebased
                # paths; the fixed claim is a file users share,
                # so write them claim-relative, not home-leaking.
                new_check["path"] = os.path.relpath(
                    resolved, claim_dir)
        # Included checks also carry rebased absolute paths in
        # their other path fields (screenshot baseline, diff
        # before/after, command cwd): the fixed claim is a file
        # users share, so write those claim-relative too instead
        # of leaking the home directory. chromium_path is a tool
        # path, not evidence, and stays as claimed.
        for field in ("cwd", "before", "after", "baseline"):
            value = new_check.get(field)
            if isinstance(value, str) and os.path.isabs(value):
                new_check[field] = os.path.relpath(value, claim_dir)
        if new_check.get("type") == "command":
            command = new_check.get("command")
            text = command if isinstance(command, str) else " ".join(
                str(part) for part in command or [])
            if any(os.path.basename(p) in text
                   for p in fixed_originals):
                report.setdefault("notes", []).append(
                    "a command check still references the original "
                    "file name; update it yourself if it should "
                    "exercise the fixed file")
        new_checks.append(new_check)
    if kept_original:
        report.setdefault("notes", []).append(
            f"{len(kept_original)} non-video check(s) "
            f"({', '.join(sorted(set(kept_original)))}) name the "
            "fixed artifact; they still judge the original file "
            "in the fixed claim (a sha256/contains/size statement "
            "about the original bytes is not moved onto the "
            "re-encode)")

    note_claim_changed()
    root, _ext = os.path.splitext(os.path.abspath(claim_path))
    payload = {
        "task": claim.task,
        "claim": claim.claim,
        "agent": claim.agent,
        "fixed_from": os.path.basename(claim_path),
        "checks": new_checks,
    }
    if isinstance((claim.raw or {}).get("$schema"), str):
        payload["$schema"] = claim.raw["$schema"]
    if claim.max_age_seconds is not None:
        payload["max_age_seconds"] = claim.max_age_seconds
    if getattr(claim, "input_lock", None) is not None:
        # The fixed claim must not silently drop the pre-work
        # input lock the original claim carried.
        payload["input_lock"] = claim.input_lock
    if claim.id:
        payload["id"] = claim.id
    # Requirements ride along verbatim: a fixed claim that
    # dropped them could PASS work the original claim only
    # proved partially. Same directory, so a manifest path
    # still resolves and its pin still judges.
    _raw = claim.raw or {}
    if "requirements" in _raw:
        payload["requirements"] = _raw["requirements"]
    if "requirement_map" in _raw:
        payload["requirement_map"] = _raw["requirement_map"]
    if any(c.get("env") for c in new_checks):
        report.setdefault("notes", []).append(
            "the fixed claim copies command env values from the "
            "original claim; treat it as sensitive as the original")
    # Same never-overwrite rule as the fixed media, enforced
    # atomically: a user's own <claim>.fixed.json is theirs, a
    # symlink there pointing back at the original claim must not
    # make fix rewrite the claim it promises never to modify, and
    # two fix runs finishing together must not share one fixed
    # claim. O_EXCL picks the first free numbered name; the file
    # inherits the original claim's permissions (it can carry
    # command env secrets).
    try:
        claim_mode = os.stat(claim_path).st_mode & 0o777
    except OSError:
        claim_mode = 0o644
    fixed_claim_path = None
    write_error = None
    n = 1
    while fixed_claim_path is None and write_error is None:
        candidate = f"{root}.fixed.json" if n == 1 \
            else f"{root}.fixed-{n}.json"
        try:
            fd = os.open(candidate,
                         os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                         claim_mode)
        except FileExistsError:
            n += 1
            continue
        except OSError as exc:
            write_error = exc
            break
        try:
            try:
                os.fchmod(fd, claim_mode)
            except OSError:
                pass
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, indent=2)
                fh.write("\n")
            fixed_claim_path = candidate
        except BaseException as exc:
            try:
                os.unlink(candidate)  # no half-written fixed claim
            except OSError:
                pass
            if not isinstance(exc, OSError):
                # Ctrl-C mid-write: no fixed claim will point at
                # this run's fixed media; remove the orphans too
                # (loop-233).
                for done in fixed_map.values():
                    try:
                        os.unlink(done)
                    except OSError:
                        pass
                raise
            write_error = exc
    report["changed"] = True
    if write_error is not None:
        # The fixed media exists but there is no fixed claim to
        # re-prove against: report that plainly instead of
        # crashing with the report (and verdict) lost. After is
        # FAIL, never the before verdict: no re-proof happened.
        report["after"] = {**report["before"], "verdict": "FAIL"}
        report["note"] = (
            "fixed media written, but the fixed claim could not "
            f"be written ({write_error.strerror or write_error}); "
            "nothing was re-proved — make the claim directory "
            "writable and re-run fix")
        report["unfixable"].append({
            "type": "claim", "name": os.path.basename(claim_path),
            "failures": [str(write_error)],
            "reason": "fixed claim file could not be written",
        })
        for done_entry in fixed_entries.values():
            done_entry["still_failing"] = True
        # after is a copy of before here; gate it on the original.
        return finish(claim)
    report["fixed_claim_file"] = fixed_claim_path

    fixed_claim = load_claim(fixed_claim_path)
    after_results = run_checks(fixed_claim, bundle_dir=outdir, jobs=jobs,
                               no_commands=no_commands)
    if outdir:
        from .report import write_bundle
        try:
            write_bundle(
                fixed_claim.to_dict(),
                [{"type": r.type, "name": r.name,
                  "status": "pass" if r.passed else "fail",
                  "detail": "; ".join(r.failures)
                  or "evidence verified",
                  "evidence": r.evidence,
                  "duration_seconds": r.duration_seconds}
                 for r in after_results],
                outdir, min_strength=min_strength)
            report["evidence_bundle"] = os.path.join(
                outdir, "index.html")
        except OSError as exc:
            # The re-proof already happened; a bundle that cannot
            # be written (full disk, permissions) must not crash
            # away the verdict. Say the bundle is missing.
            report["bundle_error"] = str(exc)
            report.setdefault("notes", []).append(
                "evidence bundle could not be written "
                f"({exc.strerror or exc}); the after verdict "
                "above is from the re-check itself")
    report["after"] = {
        "verdict": _verdict(after_results),
        "passed": sum(1 for r in after_results if r.passed),
        "total": len(after_results),
        "checks": [_result_dict(r) for r in after_results],
    }
    # Per-file honesty (loop-269): an encode that succeeded is
    # not a repair when the checks judging that fixed file
    # still fail (r9 cap legs, finale/clipping taste bounds).
    # Record it on the entry so JSON consumers and the text
    # report never claim FIXED for a capped file; a file whose
    # own checks all pass keeps still_failing False even when
    # an unrelated check fails the overall verdict.
    for key, done_entry in fixed_entries.items():
        judged = [result for check, result in
                  zip(fixed_claim.checks, after_results)
                  if check.get("type") in FIXABLE_TYPES
                  and check.get("path")
                  and _file_key(_resolve(
                      check["path"], fixed_claim.base_dir))
                  == _file_key(fixed_map[key])]
        done_entry["still_failing"] = bool(judged) and not all(
            r.passed for r in judged)
    note_claim_changed()
    return finish(fixed_claim)


def format_fix_report(report: dict) -> str:
    """Human-readable before/after summary for the terminal."""
    # fix_claim() already bounds; a hand-built report must not
    # flood the terminal either.
    report = _bound_echo(report)
    before, after = report["before"], report["after"] or report["before"]
    lines = [f"Fix loop for: {report['task'] or report['claim_file']}",
             f"Before: {before['verdict']} "
             f"({before['passed']}/{before['total']} checks passed)"]
    if report.get("note"):
        lines.append(report["note"])
    for entry in report["fixes"]:
        name = os.path.basename(entry["path"])
        if entry["ok"]:
            score = ""
            if entry["score_before"] is not None or \
                    entry["score_after"] is not None:
                score = (f", slopgone score {entry['score_before']} "
                         f"-> {entry['score_after']}")
            duration = ""
            if entry.get("duration_before") is not None:
                duration = (f", {entry['duration_before']}s -> "
                            f"{entry.get('duration_after')}s")
            # [FIXED] is a verdict, not an encode receipt
            # (loop-269): a letterboxed/fake-motion/coverage-
            # capped file whose recheck still FAILs was printed
            # [FIXED] over score 84 -> 84. Only a passing
            # recheck (per-file when recorded, else overall)
            # earns the label; anything else is a re-encode
            # whose remaining failures are listed below.
            gate = report.get("strength_gate") or \
                after.get("strength_gate")
            still = entry.get("still_failing",
                              after["verdict"] != "PASS") or \
                bool(gate and not gate.get("passed"))
            label = "RE-ENCODED" if still else "FIXED"
            lines.append(f"  [{label}] {name} -> "
                         f"{os.path.basename(entry['fixed_path'])}"
                         f"{duration}{score}")
        else:
            lines.append(f"  [UNFIXABLE] {name}: {entry['error']}")
        for note in entry["notes"]:
            lines.append(f"       {note}")
    # Dedup by identity, not basename/text (loop-233): a fixed
    # a/v.mp4 used to suppress the unfixable b/v.mp4 entry, and
    # one check's failure text suppressed a different check's
    # identical still-failing text.
    shown_failures = set()
    fix_paths = {f["path"] for f in report["fixes"] if f.get("path")}
    failed_basenames = {os.path.basename(f["path"])
                        for f in report["fixes"]
                        if f.get("path") and not f.get("ok")}
    for item in report["unfixable"]:
        if item.get("path"):
            if item["path"] in fix_paths:
                continue  # already shown as [UNFIXABLE] above
        elif item["name"] in failed_basenames:
            continue
        lines.append(f"  [UNFIXABLE] {item['name']}: {item['reason']}")
        for failure in item["failures"]:
            lines.append(f"       {failure}")
            shown_failures.add((item["name"], failure))
    # The after-check failures themselves: a successful encode
    # whose recheck still FAILs (loudness window unreachable,
    # duration still out of bounds) used to print "remaining
    # failures are listed above" with nothing above naming them.
    if after["verdict"] != "PASS":
        for check in after.get("checks", []):
            if check.get("passed"):
                continue
            fresh = [f for f in check.get("failures", [])
                     if (check["name"], f) not in shown_failures]
            if fresh:
                lines.append(
                    f"  [STILL FAILING] {check['name']}: "
                    + "; ".join(fresh))
    for note in report.get("notes", []):
        lines.append(f"  note: {note}")
    if report["fixed_claim_file"]:
        lines.append(f"Fixed claim: {report['fixed_claim_file']}")
        # A newcomer re-checks the original claim, still FAILs
        # (it points at the untouched original), and concludes
        # fix did nothing. Name the file to verify from now on.
        lines.append(
            "Verify the fixed work with: showproof check "
            f"{report['fixed_claim_file']} (the original claim "
            "still points at the original file, so it still "
            "FAILs -- that is the before receipt staying honest)")
    lines.append(f"After: {after['verdict']} "
                 f"({after['passed']}/{after['total']} checks passed)")
    gate = report.get("strength_gate") or after.get("strength_gate")
    if gate:
        from .strength import strength_gate_line
        lines.append(strength_gate_line(gate))
    if after["verdict"] != "PASS":
        if gate and not gate["passed"] \
                and after["passed"] == after["total"]:
            lines.append(
                "Not done. Every check passed, but the proof is "
                "too weak for the gate and fix cannot raise claim "
                "strength: strengthen the claim (see `showproof "
                "lint`), then re-run showproof.")
        else:
            lines.append("Not done. Remaining failures are listed "
                         "above; fix the work, then re-run "
                         "showproof.")
    # Fix output gets captured into examples/issues (it was, with a
    # home path in "Fixed claim:"): redact every line at once.
    return redact_text("\n".join(lines))
