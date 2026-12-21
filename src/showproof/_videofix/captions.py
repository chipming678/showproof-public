"""Captions: parse SRT/VTT, chunk into phone-readable lines, render ASS.

Safe zone (1080x1920): platform UI covers roughly the top 12%, the bottom
22%, and the right rail. Captions sit centered around 72% height, clear of
all three. See research/03-platform-specs.md.
"""
from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass
class Cue:
    start: float
    end: float
    text: str


@dataclass
class Word:
    start: float
    end: float
    text: str


def _ts_to_seconds(ts: str) -> float:
    ts = ts.strip().replace(",", ".")
    parts = ts.split(":")
    try:
        if len(parts) == 3:
            h, m, s = parts
            return int(h) * 3600 + int(m) * 60 + float(s)
        m, s = parts
        return int(m) * 60 + float(s)
    except ValueError:
        return 0.0


# A timing line may carry cue settings after the end timestamp
# (VTT "align:start position:0%", SRT "X1:10 X2:600"); only the two
# timestamps themselves are timing. Parsing the whole tail as a
# timestamp used to yield end=0.0 and flash every such cue for 0.1s.
_TIMING_RE = re.compile(
    r"(\d+:\d{2}(?::\d{2})?[.,]\d+)\s*-->\s*(\d+:\d{2}(?::\d{2})?[.,]\d+)")


def parse_srt(text: str) -> list:
    cues = []
    text = text.lstrip("\ufeff")
    for block in re.split(r"\n\s*\n", text.strip()):
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if not lines:
            continue
        timing_idx = next((i for i, ln in enumerate(lines)
                           if _TIMING_RE.search(ln)), None)
        if timing_idx is None:
            continue  # NOTE / STYLE / REGION / header blocks
        match = _TIMING_RE.search(lines[timing_idx])
        start = _ts_to_seconds(match.group(1))
        end = _ts_to_seconds(match.group(2))
        # Body is only what follows the timing line: a cue identifier
        # (SRT number, VTT name) sits before it and is not caption text.
        body = " ".join(lines[timing_idx + 1:])
        body = re.sub(r"<[^>]+>", "", body).strip()
        if body and end > start:
            cues.append(Cue(start, end, body))
    return cues


def parse_vtt(text: str) -> list:
    text = text.lstrip("\ufeff")
    # Drop the WEBVTT header block (signature + metadata lines up to
    # the first blank line), not just the signature line.
    text = re.sub(r"^WEBVTT[^\n]*(\n[^\n]*)*?\n\s*\n", "", text, count=1)
    return parse_srt(text)


def load_captions(path: str) -> list:
    with open(path, encoding="utf-8-sig", errors="replace") as fh:
        text = fh.read()
    if path.lower().endswith(".vtt") or text.lstrip().startswith("WEBVTT"):
        return parse_vtt(text)
    return parse_srt(text)


def cues_to_words(cues: list) -> list:
    """Spread each cue's words evenly across its span (no ASR needed).

    Overlapping cues (two speakers, sloppy exports) are serialized:
    sorted by start, each cue is truncated where the next begins, so
    the burned layer never shows two caption lines at once. A cue
    fully shadowed by a same-start cue is dropped.
    """
    words = []
    ordered = sorted((c for c in cues if c.end > c.start),
                     key=lambda c: (c.start, c.end))
    for idx, cue in enumerate(ordered):
        end = cue.end
        if idx + 1 < len(ordered):
            end = min(end, ordered[idx + 1].start)
        tokens = cue.text.split()
        if not tokens or end <= cue.start:
            continue
        step = (end - cue.start) / len(tokens)
        for i, token in enumerate(tokens):
            words.append(Word(cue.start + i * step,
                              cue.start + (i + 1) * step, token))
    return words


def chunk_words(words: list, max_words: int = 4, max_chars: int = 22) -> list:
    """Group words into short caption lines a phone viewer can read fast."""
    lines, current = [], []
    for word in sorted(words, key=lambda w: (w.start, w.end)):
        trial = current + [word]
        text = " ".join(w.text for w in trial)
        gap = word.start - current[-1].end if current else 0.0
        sentence_end = current and current[-1].text.endswith((".", "!", "?"))
        if current and (len(trial) > max_words or len(text) > max_chars
                        or gap > 0.6 or sentence_end):
            lines.append(current)
            current = [word]
        else:
            current = trial
    if current:
        lines.append(current)
    return lines


def _ass_ts(seconds: float) -> str:
    # Round to centiseconds FIRST so 59.999 carries into the next
    # minute instead of formatting as the invalid "0:00:60.00",
    # which libass drops or mis-times.
    centis = int(round(max(0.0, seconds) * 100))
    h, centis = divmod(centis, 360000)
    m, centis = divmod(centis, 6000)
    s, cs = divmod(centis, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _est_text_width(text: str, size: int) -> float:
    """Rough rendered width of bold DejaVu Sans at ``size`` px.

    Per-character advance fractions of the font size; deliberately
    a little generous so the fit check errs toward shrinking.
    """
    total = 0.0
    for ch in text:
        if ch in "ilj.,'!|:; ":
            total += 0.34
        elif ch in "mwMW":
            total += 0.92
        elif ch.isupper() or ch.isdigit():
            total += 0.70
        else:
            total += 0.58
    return total * size


def _fit_prefix(text: str, size: int, width: int,
                margin_lr: int) -> str:
    """ASS override shrinking ``text`` to fit inside the margins.

    WrapStyle 2 disables wrapping, so a long word, URL or hook
    line used to run off both edges of the frame -- a label not
    fully in frame. Shrink the font for that line only; if even
    the floor size cannot fit, also enable wrapping (\\q0) so the
    text wraps instead of clipping.
    """
    safe = max(1, width - 2 * margin_lr)
    est = _est_text_width(text, size)
    if est <= safe:
        return ""
    fitted = max(10, int(size * safe / est))
    prefix = f"{{\\fs{fitted}}}"
    if _est_text_width(text, fitted) > safe:
        prefix = f"{{\\q0\\fs{fitted}}}"
    return prefix


# ASS colors are &HAABBGGRR
STYLES = {
    # name: (font, size, primary, highlight, outline, back)
    "pop":   ("DejaVu Sans", 64, "&H00FFFFFF", "&H0000D7FF", "&H00000000", "&H80000000"),
    "clean": ("DejaVu Sans", 56, "&H00FFFFFF", "&H00FFFFFF", "&H00000000", "&H99000000"),
    "bold":  ("DejaVu Sans", 72, "&H00FFFFFF", "&H0000FF7F", "&H00000000", "&H80000000"),
}


def build_ass(words: list, width: int = 1080, height: int = 1920,
              style: str = "pop", karaoke: bool = True,
              hook: str = "", hook_seconds: float = 2.5) -> str:
    font, size, primary, highlight, outline, back = STYLES.get(style, STYLES["pop"])
    # Style sizes are tuned for 1080x1920; scale with the actual frame
    # height so a preserved 640x360 (or 270x480) frame gets the same
    # proportional caption, not a 64px line on a 360px-tall video.
    scale = height / 1920 if height else 1.0
    size = max(10, round(size * scale))
    outline_w = max(1, round(4 * scale))
    shadow_w = max(1, round(2 * scale))
    # Caption baseline ~72% down: clear of bottom UI (~22%) and right rail.
    margin_v = int(height * 0.20)
    margin_lr = int(width * 0.08)
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Caption,{font},{size},{primary},{highlight},{outline},{back},-1,0,0,0,100,100,0,0,1,{outline_w},{shadow_w},2,{margin_lr},{margin_lr},{margin_v},1
Style: Hook,{font},{int(size * 1.15)},{highlight},{highlight},{outline},{back},-1,0,0,0,100,100,0,0,1,{outline_w + 1},{shadow_w},8,{margin_lr},{margin_lr},{int(height * 0.14)},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events = []
    if hook:
        events.append(
            f"Dialogue: 1,{_ass_ts(0)},{_ass_ts(hook_seconds)},Hook,,0,0,0,,"
            f"{_fit_prefix(hook, int(size * 1.15), width, margin_lr)}"
            f"{_escape(hook)}"
        )
    for line in chunk_words(words):
        plain = " ".join(w.text for w in line)
        # Karaoke pops the active word to 112%, so fit against a
        # slightly wider estimate than the resting line.
        fit = _fit_prefix(plain, int(size * 1.06) if karaoke else size,
                          width, margin_lr)
        if not karaoke:
            text = " ".join(_escape(w.text) for w in line)
            events.append(
                f"Dialogue: 0,{_ass_ts(line[0].start)},{_ass_ts(line[-1].end)},"
                f"Caption,,0,0,0,,{fit}{text}"
            )
            continue
        # Per-word Dialogue states (CapCut feel): one event per word span,
        # active word highlighted and popped slightly larger, the rest of
        # the line stays primary. \kf sweep leaves spoken words lit and
        # cannot scale; states can do both. See research/04.
        for i, word in enumerate(line):
            start = word.start
            if i + 1 < len(line):
                nxt = line[i + 1].start
                end = nxt if nxt - word.end < 0.6 else word.end
            else:
                end = word.end
            end = max(end, start + 0.04)
            # \r resets to the style size, so re-apply the fit
            # override after it or the rest of the line pops back
            # to full size and overflows again.
            reset = "{\\r" + (fit[1:-1] if fit else "") + "}"
            parts = []
            for j, other in enumerate(line):
                if j == i:
                    parts.append(
                        f"{{\\1c{_override_color(highlight)}\\fscx100\\fscy100"
                        f"\\t(0,80,\\fscx112\\fscy112)}}{_escape(other.text)}{reset}"
                    )
                else:
                    parts.append(_escape(other.text))
            events.append(
                f"Dialogue: 0,{_ass_ts(start)},{_ass_ts(end)},Caption,,0,0,0,,"
                + fit + " ".join(parts)
            )
    return header + "\n".join(events) + "\n"


def _override_color(color: str) -> str:
    """Style colors are &HAABBGGRR; \\1c overrides want &HBBGGRR&."""
    hexpart = color.removeprefix("&H").removesuffix("&")
    return f"&H{hexpart[-6:]}&"


def _escape(text: str) -> str:
    """Transcript text must never inject ASS override tags."""
    return (text.replace("\\", "\\\\").replace("{", "\\{")
            .replace("}", "\\}").replace("\n", "\\N"))
