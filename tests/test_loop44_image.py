"""Loop cycle 44 (IMAGE + SCREENSHOT adversarial round 3).

Bugs pinned here (all reproduced before the fix):
- Capture-only fields on an existing-file screenshot were silently
  ignored: viewport 390x844 + wait_ms 1 + a bogus chromium_path
  PASSED on an 800x600 desktop file. They now fail at claim
  validation and at runtime; max_mean_diff/max_changed_fraction
  without a baseline were likewise never checked.
- Screenshot baseline had no changed_fraction bound (the diff
  check's field was unknown here): a 60x60 modal added to an
  800x600 shot is mean diff 1.913, under the 2.0 default, so a
  login/cookie modal PASSED. max_changed_fraction is now wired
  (requires baseline, 1 is trivial).
- Format lies passed: PNG bytes named photo.jpg passed image and
  screenshot, and a url capture to shot.jpg would write PNG bytes
  over it. Known image extensions must match the actual format
  (image/screenshot/baseline/diff); capture destinations must be
  .png-named and are refused before anything is overwritten.
- An animated GIF passed as a screenshot on its one content frame
  (the rest blank); a screenshot (and its baseline) must be a
  still. The same file still passes as an animated image.
- An SVG carrying <script>/onload/external <image> passed: ffmpeg
  renders none of that, so judged pixels != what a browser shows
  from the bundle copy, which would run/fetch it. Script,
  handlers, and external refs now fail; data:/fragment refs pass.
- wait_ms was not recorded: a wait_ms:1 loading-shell capture was
  invisible in the receipt. wait_ms/timeout are now evidence.
"""
import os
import shutil
import struct
import subprocess
import sys
import zlib

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import screenshot as screenshot_mod  # noqa: E402
from showproof.checks import run_check  # noqa: E402
from showproof.claim import ClaimError, parse_claim  # noqa: E402

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="ffmpeg/ffprobe required")


def _png(path, width=800, height=600, extra=None):
    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    def pixel(x, y):
        if 40 <= x < 340 and 40 <= y < 240:
            return (0, 0, 0, 255)
        if extra and extra[0] <= x < extra[2] \
                and extra[1] <= y < extra[3]:
            return (0, 0, 0, 255)
        return (255, 255, 255, 255)
    rows = b"".join(
        b"\x00" + b"".join(bytes(pixel(x, y)) for x in range(width))
        for y in range(height))
    data = (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height,
                                         8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows))
            + chunk(b"IEND", b""))
    with open(path, "wb") as fh:
        fh.write(data)
    return str(path)


def _animated_gif(path):
    """Frame 1 has content, the rest are blank white."""
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
         "-f", "lavfi", "-i", "color=c=white:s=800x600:r=2:d=2",
         "-vf", "drawbox=x=40:y=40:w=300:h=200:color=black:t=fill"
                ":enable='eq(n,0)'",
         str(path)], check=True, capture_output=True, timeout=120)
    return str(path)


def _fake_capture(monkeypatch):
    calls = []

    def _capture(url, path, **kw):
        calls.append(path)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        _png(path, kw.get("width", 1280), kw.get("height", 800))
        return {"ok": True, "browser": "fake",
                "captured_path": path,
                "viewport": {"width": kw.get("width", 1280),
                             "height": kw.get("height", 800)}}
    monkeypatch.setattr(screenshot_mod, "capture_url", _capture)
    return calls


def _parse(check):
    return parse_claim({"task": "t", "checks": [check]}, "x.json")


# ------------------------------------------- capture-only field lies

@pytest.mark.parametrize("field,value", [
    ("viewport_width", 390), ("viewport_height", 844),
    ("wait_ms", 1), ("timeout", 1), ("chromium_path", "/nope"),
])
def test_capture_only_fields_on_file_screenshot_fail(
        tmp_path, field, value):
    _png(tmp_path / "shot.png")
    check = {"type": "screenshot", "path": "shot.png", field: value}
    result = run_check(check, base_dir=str(tmp_path))
    assert not result.passed
    assert field in " ".join(result.failures)
    with pytest.raises(ClaimError, match=field):
        _parse(check)


def test_baseline_bounds_without_baseline_fail(tmp_path):
    _png(tmp_path / "shot.png")
    for field, value in (("max_mean_diff", 2.0),
                         ("max_changed_fraction", 0.01)):
        check = {"type": "screenshot", "path": "shot.png",
                 field: value}
        result = run_check(check, base_dir=str(tmp_path))
        assert not result.passed, field
        with pytest.raises(ClaimError, match="baseline"):
            _parse(check)


def test_no_contains_or_scheme_or_fullpage_fields(tmp_path):
    # No OCR / colour-scheme / full-page claims exist; they must
    # stay unknown fields, not silently ignored assertions.
    _png(tmp_path / "shot.png")
    for extra in ({"contains": "Welcome"},
                  {"color_scheme": "dark"}, {"full_page": True},
                  {"device_scale_factor": 2}):
        with pytest.raises(ClaimError, match="unknown field"):
            _parse({"type": "screenshot", "path": "shot.png",
                    **extra})


# --------------------------------------------- baseline changed share

def test_baseline_max_changed_fraction_catches_modal(tmp_path):
    _png(tmp_path / "base.png")
    _png(tmp_path / "modal.png", extra=(600, 400, 660, 460))
    # Mean alone still passes (documented default behaviour)...
    result = run_check({"type": "screenshot", "path": "modal.png",
                        "baseline": "base.png"},
                       base_dir=str(tmp_path))
    assert result.passed, result.failures
    assert result.evidence["baseline_mean_diff"] < 2.0
    assert result.evidence["baseline_changed_fraction"] == \
        pytest.approx(0.0075, abs=0.001)
    # ...the changed-share bound catches the modal.
    check = {"type": "screenshot", "path": "modal.png",
             "baseline": "base.png", "max_changed_fraction": 0.001}
    _parse(check)  # claim-valid now
    result = run_check(check, base_dir=str(tmp_path))
    assert not result.passed
    assert "changed fraction" in " ".join(result.failures)
    assert result.evidence["baseline_max_changed_fraction"] == 0.001
    # A bound above the modal share passes.
    result = run_check({**check, "max_changed_fraction": 0.01},
                       base_dir=str(tmp_path))
    assert result.passed, result.failures
    # 1 bounds nothing.
    with pytest.raises(ClaimError, match="max_changed_fraction"):
        _parse({**check, "max_changed_fraction": 1})


# ------------------------------------------------------ format lies

def test_png_named_jpg_fails_image_screenshot_diff(tmp_path):
    _png(tmp_path / "photo.jpg")
    _png(tmp_path / "real.png")
    for check in ({"type": "image", "path": "photo.jpg",
                   "min_width": 800},
                  {"type": "screenshot", "path": "photo.jpg"},
                  {"type": "diff", "before": "real.png",
                   "after": "photo.jpg"},
                  {"type": "screenshot", "path": "real.png",
                   "baseline": "photo.jpg"}):
        result = run_check(check, base_dir=str(tmp_path))
        assert not result.passed, check
        assert "format is png" in " ".join(result.failures), \
            result.failures
    # Unknown/absent extension and uppercase honest names pass;
    # format is recorded either way.
    shutil.copy(tmp_path / "real.png", tmp_path / "shot")
    shutil.copy(tmp_path / "real.png", tmp_path / "SHOT.PNG")
    for name in ("shot", "SHOT.PNG"):
        result = run_check({"type": "image", "path": name},
                           base_dir=str(tmp_path))
        assert result.passed, (name, result.failures)
        assert result.evidence["format"] == "png"


def test_capture_to_jpg_refused_before_overwrite(
        tmp_path, monkeypatch):
    (tmp_path / "page.html").write_text("<h1>hi</h1>")
    (tmp_path / "shot.jpg").write_bytes(b"original jpeg bytes")
    calls = _fake_capture(monkeypatch)
    result = run_check(
        {"type": "screenshot", "url": "file:page.html",
         "path": "shot.jpg", "viewport_width": 800,
         "viewport_height": 600},
        base_dir=str(tmp_path))
    assert not result.passed
    assert "not a .png" in " ".join(result.failures)
    assert calls == []
    assert (tmp_path / "shot.jpg").read_bytes() == \
        b"original jpeg bytes"


def test_capture_records_wait_and_timeout(tmp_path, monkeypatch):
    (tmp_path / "page.html").write_text("<h1>hi</h1>")
    _fake_capture(monkeypatch)
    result = run_check(
        {"type": "screenshot", "url": "file:page.html",
         "viewport_width": 800, "viewport_height": 600,
         "wait_ms": 1, "timeout": 5},
        base_dir=str(tmp_path), bundle_dir=str(tmp_path / "bundle"))
    assert result.passed, result.failures
    assert result.evidence["wait_ms"] == 1
    assert result.evidence["timeout"] == 5
    assert result.evidence["viewport"] == {"width": 800,
                                           "height": 600}


# ------------------------------------------------- animated stills

def test_animated_gif_is_not_a_screenshot(tmp_path):
    _animated_gif(tmp_path / "anim.gif")
    result = run_check({"type": "screenshot", "path": "anim.gif"},
                       base_dir=str(tmp_path))
    assert not result.passed
    assert "animated" in " ".join(result.failures)
    # The same file is honest animated-image evidence.
    result = run_check({"type": "image", "path": "anim.gif"},
                       base_dir=str(tmp_path))
    assert result.passed, result.failures
    assert result.evidence["animated"] is True
    # Nor is it a known-good baseline still.
    _png(tmp_path / "shot.png")
    result = run_check({"type": "screenshot", "path": "shot.png",
                        "baseline": "anim.gif"},
                       base_dir=str(tmp_path))
    assert not result.passed
    assert "baseline is animated" in " ".join(result.failures)


# ------------------------------------------------------------ SVG

@pytest.mark.parametrize("name,svg", [
    ("script", '<script>alert(1)</script>'),
    ("onload", '<rect width="10" height="10" onload="alert(1)"/>'),
    ("ext-image", '<image href="https://example.com/x.png" '
                  'width="800" height="600"/>'),
    ("file-image", '<image href="file:///etc/passwd" '
                   'width="800" height="600"/>'),
    ("ext-use", '<use href="other.svg#shape"/>'),
    ("import", '<style>@import "https://example.com/x.css";'
               '</style>'),
    ("css-url", '<style>.a{fill:url(https://example.com/x.png)}'
                '</style>'),
])
def test_svg_active_or_external_content_fails(tmp_path, name, svg):
    path = tmp_path / f"{name}.svg"
    path.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="800" '
        'height="600">' + svg
        + '<rect x="40" y="40" width="300" height="200" '
          'fill="black"/></svg>')
    result = run_check({"type": "image", "path": path.name,
                        "min_width": 800}, base_dir=str(tmp_path))
    assert not result.passed, name
    assert "svg carries" in " ".join(result.failures)


def test_svg_self_contained_passes(tmp_path):
    path = tmp_path / "clean.svg"
    path.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="800" '
        'height="600"><defs><linearGradient id="g">'
        '<stop offset="0" stop-color="black"/></linearGradient>'
        '</defs><a href="https://example.com/">'
        '<rect x="40" y="40" width="300" height="200" '
        'fill="url(#g)"/></a></svg>')
    result = run_check({"type": "image", "path": "clean.svg",
                        "min_width": 800}, base_dir=str(tmp_path))
    assert result.passed, result.failures
