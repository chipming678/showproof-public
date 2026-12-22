"""Loop cycle 3 (SCREENSHOT expect_status): an unreachable http(s) url
must FAIL the screenshot check, with or without expect_status.

Bug: _probe_http_status returns (None, error) on a network error and
_check_screenshot only recorded it as evidence, so expect_status was
never enforced and Chromium's own (non-blank) error page passed the
pixel checks untouched — a screenshot of "site can't be reached"
counted as proof of the claimed page.

The unit tests mock capture_url to write a genuinely page-like PNG
(the stand-in for Chromium's error page), so pixel checks pass and
only the probe verdict can fail the check. One guarded end-to-end
test uses real Chromium against a closed port.
"""
import os
import shutil
import socket
import struct
import sys
import zlib

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import checks as checks_mod  # noqa: E402
from showproof import checks_screenshot  # noqa: E402
from showproof import screenshot as screenshot_mod  # noqa: E402
from showproof.checks import run_check  # noqa: E402


def _write_page_png(path, width=1280, height=800):
    """Realistic page-like PNG, pure stdlib.

    Sized to the claimed viewport (default 1280x800): a capture
    whose pixels are not the claimed viewport FAILS (loop16), and
    real Chromium honours --window-size, so the stand-in must
    too. The old black/white checkerboard stand-in is now
    rightly rejected by the test-pattern gate, so this draws a
    page instead: inset header band, sidebar, cards and
    text-like bars of varying widths on a light ground.
    """
    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    ground = bytes((244, 246, 248))
    # (x0, y0, x1, y1, rgb) in a 1280x800 design space, scaled.
    rects = [
        (24, 24, 1256, 104, (32, 64, 128)),       # header
        (48, 48, 420, 64, (255, 255, 255)),       # title bar
        (48, 76, 300, 88, (170, 195, 230)),       # subtitle bar
        (24, 128, 264, 776, (228, 233, 240)),     # sidebar
        (288, 128, 1256, 360, (255, 255, 255)),   # hero card
        (320, 160, 700, 184, (40, 44, 52)),
        (320, 208, 1150, 224, (120, 128, 140)),
        (320, 240, 1020, 256, (120, 128, 140)),
        (320, 288, 520, 336, (232, 140, 40)),     # button
        (288, 384, 760, 776, (255, 255, 255)),    # card A
        (784, 384, 1256, 776, (255, 255, 255)),   # card B
        (816, 416, 1100, 560, (90, 160, 110)),    # chart block
    ]
    for i in range(6):  # sidebar rows + card text bars
        rects.append((48, 160 + i * 56, 48 + 120 + (i * 37) % 80,
                      176 + i * 56, (90, 100, 115)))
        rects.append((320, 416 + i * 48, 320 + 240 + (i * 61) % 150,
                      432 + i * 48, (130, 138, 150)))
        rects.append((816, 592 + i * 28, 816 + 200 + (i * 43) % 170,
                      604 + i * 28, (130, 138, 150)))
    sx, sy = width / 1280.0, height / 800.0
    scaled = [(int(x0 * sx), int(y0 * sy), max(int(x1 * sx), int(x0 * sx) + 1),
               max(int(y1 * sy), int(y0 * sy) + 1), bytes(rgb))
              for x0, y0, x1, y1, rgb in rects]
    rows = []
    for y in range(height):
        row = bytearray(ground * width)
        for x0, y0, x1, y1, rgb in scaled:
            if y0 <= y < y1:
                row[x0 * 3:x1 * 3] = rgb * (x1 - x0)
        rows.append(b"\x00" + bytes(row))
    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2,
                                        0, 0, 0))
           + chunk(b"IDAT", zlib.compress(b"".join(rows)))
           + chunk(b"IEND", b""))
    with open(path, "wb") as fh:
        fh.write(png)

@pytest.fixture
def fake_capture(monkeypatch):
    """capture_url that 'succeeds' with a non-blank shot, like
    Chromium rendering its own network-error page."""
    def _capture(url, path, **kw):
        width, height = kw.get("width", 1280), kw.get("height", 800)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        _write_page_png(path, width, height)
        return {"ok": True, "chromium": "fake",
                "viewport": {"width": width, "height": height}}
    monkeypatch.setattr(screenshot_mod, "capture_url", _capture)


def _probe_fails(monkeypatch, error="<urlopen error [Errno 111] "
                                  "Connection refused>"):
    # _check_screenshot moved to checks_screenshot; patch where
    # it looks up _probe_http_status.
    monkeypatch.setattr(
        checks_screenshot, "_probe_http_status",
        lambda url, timeout, safe_network=False: (None, error))


def _shot(tmp_path, **kw):
    return run_check({"type": "screenshot",
                      "url": "http://127.0.0.1:9/", **kw},
                     base_dir=str(tmp_path),
                     bundle_dir=str(tmp_path / "bundle"))


@pytest.mark.skipif(not shutil.which("ffmpeg"),
                    reason="ffmpeg required for not-blank verdict")
def test_unreachable_with_expect_status_fails(tmp_path, monkeypatch,
                                              fake_capture):
    _probe_fails(monkeypatch)
    result = _shot(tmp_path, expect_status=200)
    assert not result.passed
    joined = " ".join(result.failures)
    assert "unreachable" in joined
    assert "expect_status 200" in joined
    assert "Connection refused" in joined
    assert result.evidence["http_probe_error"]
    assert "http_status" not in result.evidence
    # The error-page shot is still captured/bundled as evidence.
    assert os.path.isfile(result.evidence["screenshot"])


@pytest.mark.skipif(not shutil.which("ffmpeg"),
                    reason="ffmpeg required for not-blank verdict")
def test_unreachable_without_expect_status_fails(tmp_path, monkeypatch,
                                                 fake_capture):
    # No expect_status claimed: unreachable still is not proof.
    _probe_fails(monkeypatch)
    result = _shot(tmp_path)
    assert not result.passed
    assert "unreachable" in " ".join(result.failures)


@pytest.mark.skipif(not shutil.which("ffmpeg"),
                    reason="ffmpeg required for not-blank verdict")
def test_reachable_expect_status_still_passes(tmp_path, monkeypatch,
                                              fake_capture):
    # Positive control: same non-blank shot, probe OK -> PASS.
    monkeypatch.setattr(
        checks_screenshot, "_probe_http_status",
        lambda url, timeout, safe_network=False:
        (200, "http://127.0.0.1:9/"))
    result = _shot(tmp_path, expect_status=200)
    assert result.passed, result.failures
    assert result.evidence["http_status"] == 200


@pytest.mark.skipif(not shutil.which("ffmpeg"),
                    reason="ffmpeg required for not-blank verdict")
def test_file_url_is_not_probed(tmp_path, monkeypatch, fake_capture):
    # file:// has no HTTP status to probe; a probe failure must not
    # be invented for it.
    _probe_fails(monkeypatch)
    page = tmp_path / "page.html"
    page.write_text("<h1>hi</h1>")  # missing file:// now FAILs (loop10)
    result = run_check(
        {"type": "screenshot", "url": f"file://{page}"},
        base_dir=str(tmp_path), bundle_dir=str(tmp_path / "bundle"))
    assert result.passed, result.failures
    assert "http_probe_error" not in result.evidence


def _closed_port_url():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return f"http://127.0.0.1:{port}/"


def test_probe_closed_port_returns_error():
    status, error = checks_mod._probe_http_status(_closed_port_url(), 5)
    assert status is None
    assert error  # non-empty, names the failure


@pytest.mark.skipif(
    not screenshot_mod.find_chromium() or not shutil.which("ffmpeg"),
    reason="headless Chromium + ffmpeg required")
@pytest.mark.parametrize("kw", [{}, {"expect_status": 200}])
def test_unreachable_real_chromium_fails(tmp_path, kw):
    # End to end: Chromium happily screenshots its error page; the
    # check must fail anyway.
    result = run_check(
        {"type": "screenshot", "url": _closed_port_url(),
         "timeout": 30, **kw},
        base_dir=str(tmp_path), bundle_dir=str(tmp_path / "bundle"))
    assert not result.passed
    assert "unreachable" in " ".join(result.failures)
    assert result.evidence["http_probe_error"]
