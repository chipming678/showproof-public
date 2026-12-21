"""Vendored slopgone video fix/score engine (MIT, same authors).

Copied from slopgone 0.1.0 (probe, analyze, captions, score, fix) so
`showproof fix` and `video-score` checks work from a plain
`pip install showproof` — slopgone itself is not on PyPI. Stdlib +
ffmpeg/ffprobe only; the optional faster-whisper ASR path is not
vendored. If a real slopgone install is present it is preferred.
Keep in sync manually when the upstream engine changes.
"""

from .captions import Cue


def words_to_cues(words):
    """Word timings -> caption cues (from slopgone.cli)."""
    return [Cue(w.start, w.end, w.text) for w in words] or None
