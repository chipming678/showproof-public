"""Loop-3: subject-weighted motion metric for visual-change.

Mean frame-diff is dominated by a static background, so a small
subject moving every frame (paper plane on sky, junk-02) read as
frozen: 20% active samples, visual-change FAIL. A sample now also
counts when >=0.5% of pixels change by >16 luma concentrated in one
11x11 window (>=40% changed there; loop-54 centre crop). Static/tiny-dot/shimmer must
still fail; continuous full-frame animation must still pass.

Run: pytest tests/test_loop3_motion.py OR
     python3 tests/test_loop3_motion.py
"""
import os
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof._videofix import analyze as az
from showproof._videofix.probe import probe
from showproof._videofix.score import score

FFMPEG = shutil.which("ffmpeg")
W, H, FPS, DUR = 180, 320, 30, 6
_DIR = None


def _box(frame, x, y, w, h, val):
    for yy in range(max(0, y), min(H, y + h)):
        start = yy * W + max(0, x)
        frame[start:start + w] = bytes([val]) * w


def _clips():
    """Generate fixtures once via raw gray frames (drawbox x/y
    expressions do not reliably move per frame)."""
    global _DIR
    if _DIR:
        return _DIR
    _DIR = tempfile.mkdtemp(prefix="showproof-motion-")

    def make(name, draw):
        proc = subprocess.Popen(
            [FFMPEG, "-v", "error", "-y", "-f", "rawvideo",
             "-pix_fmt", "gray", "-s", f"{W}x{H}", "-r", str(FPS),
             "-i", "-", "-c:v", "libx264", "-preset", "ultrafast",
             "-pix_fmt", "yuv420p", os.path.join(_DIR, name)],
            stdin=subprocess.PIPE)
        for n in range(FPS * DUR):
            frame = bytearray([170]) * (W * H)
            draw(frame, n / FPS)
            proc.stdin.write(bytes(frame))
        proc.stdin.close()
        assert proc.wait() == 0

    make("static.mp4", lambda f, t: None)
    # 10%-of-width subject crossing the frame continuously.
    make("small_move.mp4",
         lambda f, t: _box(f, int((t * 30) % 165), 150, 18, 18, 255))
    # Wide, thin, slow subject (paper-plane-like): mean diff ~0.
    make("plane_like.mp4",
         lambda f, t: _box(f, int((t * 22) % 150),
                           int(100 + 40 * ((t % 4) / 4)), 27, 9, 255))
    # Tiny dot: real movement, too little of the frame to count.
    make("tiny_dot.mp4",
         lambda f, t: _box(f, int((t * 30) % 174), 150, 6, 6, 255))
    # Box blinking every 2s: changes on ~half the samples.
    make("blink2.mp4",
         lambda f, t: _box(f, 72, 142, 36, 36, 255)
         if (t % 2) < 1 else None)
    # Subject moves only the first 1.5s of 6s, then frozen.
    make("brief_move.mp4",
         lambda f, t: _box(f, int((t * 30) % 165), 150, 18, 18, 255)
         if t < 1.5 else _box(f, 45, 150, 18, 18, 255))
    return _DIR


def _motion(name):
    return az.detect_motion(os.path.join(_clips(), name))


def _visual_status(name):
    analysis = az.analyze(probe(os.path.join(_clips(), name)))
    check = next(c for c in score(analysis)["checks"]
                 if c["name"] == "visual-change")
    return analysis, check["status"]


def _stderr(samples):
    """Fake motion-chain stderr: (mean, breadth, density) per sample."""
    lines = []
    for mean, breadth, density in samples:
        lines.append(f"lavfi.signalstats.YAVG={mean}")
        lines.append(f"lavfi.signalstats.YAVG={breadth}")
        lines.append(f"lavfi.signalstats.YMAX={density}")
    return "\n".join(lines)


def test_parse_motion_legs():
    # Global leg: mean clears 1.0 even with no concentrated change.
    assert az._parse_motion(_stderr([(2.0, 0, 0)] * 4))[0] == 1.0
    # Subject leg: low mean, enough breadth and density.
    active, mean = az._parse_motion(_stderr([(0.4, 3.0, 120)] * 4))
    assert active == 1.0 and mean == 0.4
    # Uniform shimmer: breadth without density does not count.
    assert az._parse_motion(_stderr([(0.4, 30.0, 10)] * 4))[0] == 0.0
    # Tiny change: density without breadth does not count.
    assert az._parse_motion(_stderr([(0.1, 0.4, 200)] * 4))[0] == 0.0
    # Mixed samples average out.
    assert az._parse_motion(
        _stderr([(0.4, 3.0, 120), (0.0, 0, 0)]))[0] == 0.5


def test_parse_motion_fallback_and_empty():
    # Old-chain stderr (mean lines only) keeps the mean-only rule.
    err = "\n".join(f"lavfi.signalstats.YAVG={v}"
                    for v in (0.0, 2.0, 0.5, 3.0))
    assert az._parse_motion(err) == (0.5, 1.375)
    assert az._parse_motion("no stats here") == (None, None)
    assert az._parse_motion("") == (None, None)


def test_small_subject_moving_every_frame_passes():
    if not FFMPEG:
        return
    for name in ("small_move.mp4", "plane_like.mp4"):
        active, mean = _motion(name)
        # Mean over the centre picture area (loop-54 crop) is
        # higher than the old full-frame mean; the subject leg,
        # not the global mean, is what passes these.
        assert mean < 1.5, (name, mean)
        assert active >= 0.9, (name, active)
        _, status = _visual_status(name)
        assert status == "pass", (name, status)


def test_static_tiny_and_brief_still_fail():
    if not FFMPEG:
        return
    assert _motion("static.mp4")[0] == 0.0
    assert _motion("tiny_dot.mp4")[0] == 0.0
    assert _motion("brief_move.mp4")[0] < 0.30
    for name in ("static.mp4", "tiny_dot.mp4", "brief_move.mp4"):
        _, status = _visual_status(name)
        assert status == "fail", (name, status)


def test_blink_every_2s_warns_not_passes():
    if not FFMPEG:
        return
    active, _ = _motion("blink2.mp4")
    assert 0.30 <= active < 0.55, active
    _, status = _visual_status("blink2.mp4")
    assert status == "warn", status


def test_combined_analyze_matches_detect_motion():
    if not FFMPEG:
        return
    path = os.path.join(_clips(), "plane_like.mp4")
    combined = az.analyze(probe(path))
    assert (combined.motion_active_ratio, combined.motion_mean) == \
        az.detect_motion(path)


if __name__ == "__main__":
    for name, fn in sorted(dict(globals()).items()):
        if name.startswith("test_"):
            fn()
            print(f"ok {name}")
