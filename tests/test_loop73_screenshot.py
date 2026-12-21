"""Loop 73 (SCREENSHOT adversarial round 4): capture honesty,
Chromium safety, baseline gates.

Bugs proven before fixing:
- Capture errors leaked URL secrets: _shown_url redacted only
  userinfo, so ?api_key=/fragment tokens landed in the failure
  text, and Chromium's stderr tail (which echoes the full URL,
  password included) was copied into the receipt unscrubbed and
  unbounded (a 1MB single stderr line made a 1MB failure).
- A crashed Chromium (exit 137) that wrote a partial PNG counted
  as a successful capture on file size alone.
- Capture timeout killed only the direct child: grandchildren
  survived as orphans holding the profile dir (cookies) after it
  was deleted, free to write the screenshot after the FAIL.
- A dangling symlink at the capture dest was followed, writing
  the PNG outside the bundle; a directory dest raised out of
  capture_url and lost the http_status/wait evidence.
- viewport 16384x16384 passed every cap: 268 megapixels Chromium
  allocates ~1GB for, which the image verdict then refuses to
  decode. Now capped at 100 megapixels in claim + capture.
- The HTTP probe dropped cookies across redirects, so a
  set-cookie -> /app site probed as final_url /login while the
  capture (Chromium keeps cookies) landed on /app.
- Baseline gate ignored colour-profile differences the diff
  check FAILs (gamma-differing baseline, mean diff 0, PASS),
  never recorded the sampled comparison size, and a runtime
  max_mean_diff: nan passed any page (mean > nan is False).
- A planted symlink at the predictable baseline-diff name was
  followed onto its target.
"""
import hashlib
import os
import shutil
import struct
import subprocess
import sys
import threading
import time
import zlib
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import screenshot as screenshot_mod  # noqa: E402
from showproof.checks import _probe_http_status, run_check  # noqa: E402
from showproof.claim import ClaimError, parse_claim  # noqa: E402
from showproof.screenshot import capture_url  # noqa: E402


def _fake_chromium(tmp_path, name, body):
    path = tmp_path / name
    path.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
    path.chmod(0o755)
    return str(path)


def _write_png(path, width=64, height=64, rgb=(200, 30, 30)):
    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))
    row = b"\x00" + bytes(rgb) * width
    # Checkerboard-ish: alternate row colours so it is not blank.
    row2 = b"\x00" + bytes((30, 30, 200)) * width
    raw = b"".join(row if y % 2 else row2 for y in range(height))
    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height,
                                        8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(raw))
           + chunk(b"IEND", b""))
    with open(path, "wb") as fh:
        fh.write(png)
    return png


# ------------------------------------------------------------ secrets --

def test_capture_error_redacts_query_and_fragment_secrets(tmp_path):
    fake = _fake_chromium(tmp_path, "fakefail",
                          "import sys; print(' '.join(sys.argv),"
                          " file=sys.stderr); sys.exit(3)\n")
    result = capture_url(
        "http://user:pw123@example.com/x?api_key=SECRET123&ok=1"
        "#access_token=TOK456",
        str(tmp_path / "a.png"), chromium_path=fake)
    assert not result["ok"]
    for secret in ("pw123", "SECRET123", "TOK456"):
        assert secret not in result["error"], result["error"]
    assert "ok=1" in result["error"]  # non-sensitive params survive


def test_capture_error_tail_is_bounded(tmp_path):
    fake = _fake_chromium(
        tmp_path, "fakespew",
        "import sys; sys.stderr.write('x' * 1000000); sys.exit(3)\n")
    result = capture_url("http://example.com/", str(tmp_path / "a.png"),
                         chromium_path=fake)
    assert not result["ok"]
    assert len(result["error"]) < 2000


# ------------------------------------------------- crash / partial PNG --

def test_crashed_chromium_partial_png_is_not_a_capture(tmp_path):
    fake = _fake_chromium(tmp_path, "fakecrash", """
import sys
for arg in sys.argv:
    if arg.startswith("--screenshot="):
        open(arg.split("=", 1)[1], "wb").write(b"partial-png-bytes")
print("renderer crashed", file=sys.stderr)
sys.exit(137)
""")
    result = capture_url("http://example.com/", str(tmp_path / "a.png"),
                         chromium_path=fake)
    assert not result["ok"]
    assert "137" in result["error"]
    assert "partial" in result["error"]


def test_crashed_capture_check_fails_with_honest_exists(tmp_path):
    page = tmp_path / "page.html"
    page.write_text("<h1>hi</h1>", encoding="utf-8")
    fake = _fake_chromium(tmp_path, "fakecrash2", """
import sys
for arg in sys.argv:
    if arg.startswith("--screenshot="):
        open(arg.split("=", 1)[1], "wb").write(b"partial")
sys.exit(1)
""")
    result = run_check(
        {"type": "screenshot", "url": page.as_uri(),
         "chromium_path": fake},
        base_dir=str(tmp_path), bundle_dir=str(tmp_path / "bundle"))
    assert not result.passed
    # A crashed capture publishes nothing: no partial file is
    # left at the destination for a later check to judge.
    assert result.evidence["exists"] is False
    assert result.evidence["wait_ms"] == 2000


# ------------------------------------------------------- process tree --

@pytest.mark.skipif(os.name != "posix", reason="POSIX process groups required")
def test_capture_timeout_kills_grandchildren(tmp_path):
    marker = tmp_path / "grandchild-alive"
    fake = _fake_chromium(tmp_path, "fakehang", f"""
import subprocess, time
subprocess.Popen(["/bin/sh", "-c", "sleep 2; touch {marker}"])
time.sleep(30)
""")
    started = time.time()
    result = capture_url("http://example.com/", str(tmp_path / "a.png"),
                         chromium_path=fake, timeout=0.5)
    assert not result["ok"]
    assert "timed out" in result["error"]
    assert time.time() - started < 10
    time.sleep(2.5)
    assert not marker.exists(), "grandchild survived the timeout"


# ------------------------------------------------------------ dest path --

def test_dangling_symlink_dest_is_replaced_not_followed(tmp_path):
    target = tmp_path / "outside.png"
    dest = tmp_path / "link.png"
    dest.symlink_to(target)
    fake = _fake_chromium(tmp_path, "fakeok", """
import sys
for arg in sys.argv:
    if arg.startswith("--screenshot="):
        open(arg.split("=", 1)[1], "wb").write(b"png-bytes")
""")
    result = capture_url("http://example.com/", str(dest),
                         chromium_path=fake)
    assert result["ok"], result
    assert not target.exists(), "capture wrote through the symlink"
    assert not dest.is_symlink()
    assert dest.read_bytes() == b"png-bytes"


def test_directory_dest_fails_as_capture_not_crash(tmp_path):
    dest = tmp_path / "dir.png"
    dest.mkdir()
    fake = _fake_chromium(tmp_path, "fakeok2", "import sys; sys.exit(0)\n")
    result = capture_url("http://example.com/", str(dest),
                         chromium_path=fake)
    assert not result["ok"]
    assert "capture path" in result["error"]


def test_chromium_path_directory_rejected(tmp_path):
    result = capture_url("http://example.com/", str(tmp_path / "a.png"),
                         chromium_path=str(tmp_path))
    assert not result["ok"]
    assert "chromium_path" in result["error"]


# ------------------------------------------------------------- viewport --

def test_huge_viewport_area_rejected_before_browser(tmp_path):
    fake = _fake_chromium(tmp_path, "fakenever",
                          "open('ran-marker', 'w').write('x')\n")
    result = capture_url("http://example.com/", str(tmp_path / "a.png"),
                         width=16384, height=16384, chromium_path=fake)
    assert not result["ok"]
    assert "100 megapixel" in result["error"]
    with pytest.raises(ClaimError, match="100 megapixel"):
        parse_claim({"task": "t", "checks": [
            {"type": "screenshot", "url": "http://localhost/",
             "viewport_width": 16384, "viewport_height": 16384}]})
    # Boundary: exactly 100 megapixels is claimable (not captured).
    parse_claim({"task": "t", "checks": [
        {"type": "screenshot", "url": "http://localhost/",
         "viewport_width": 10000, "viewport_height": 10000}]})


# ---------------------------------------------------------------- probe --

def test_probe_keeps_cookies_across_redirects():
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.path == "/":
                self.send_response(302)
                self.send_header("Location", "/app")
                self.send_header("Set-Cookie", "sess=abc; Path=/")
                self.end_headers()
            elif self.path == "/app" and \
                    "sess=abc" in (self.headers.get("Cookie") or ""):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"app")
            else:
                self.send_response(302)
                self.send_header("Location", "/login")
                self.end_headers()

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        status, final = _probe_http_status(
            f"http://127.0.0.1:{server.server_port}/", 5)
    finally:
        server.shutdown()
    assert status == 200
    assert final.endswith("/app"), final


# ------------------------------------------------------------- baseline --

@pytest.mark.skipif(not shutil.which("ffmpeg"),
                    reason="ffmpeg required for baseline diff")
def test_baseline_colour_profile_difference_fails(tmp_path):
    _write_png(tmp_path / "shot.png", 800, 600)
    data = _write_png(tmp_path / "base.png", 800, 600)

    def chunk(tag, payload):
        return (struct.pack(">I", len(payload)) + tag + payload
                + struct.pack(">I",
                              zlib.crc32(tag + payload) & 0xFFFFFFFF))
    ihdr_end = 8 + 4 + 4 + 13 + 4
    (tmp_path / "base.png").write_bytes(
        data[:ihdr_end]
        + chunk(b"gAMA", struct.pack(">I", 45455)) + data[ihdr_end:])
    result = run_check(
        {"type": "screenshot", "path": "shot.png",
         "baseline": "base.png", "max_mean_diff": 2.0,
         "max_changed_fraction": 0.0},
        base_dir=str(tmp_path), bundle_dir=str(tmp_path / "bundle"))
    assert not result.passed
    assert result.evidence["baseline_mean_diff"] == 0.0
    assert result.evidence["baseline_color_profile_differs"] is True
    assert any("colour profile" in f for f in result.failures)
    # Sampled comparison size is recorded, not implied full-frame.
    assert result.evidence["baseline_sampled_dimensions"] == [320, 240]


@pytest.mark.skipif(not shutil.which("ffmpeg"),
                    reason="ffmpeg required for baseline diff")
def test_baseline_nan_max_mean_diff_fails_at_runtime(tmp_path):
    _write_png(tmp_path / "shot.png")
    _write_png(tmp_path / "base.png", rgb=(30, 200, 30))
    result = run_check(
        {"type": "screenshot", "path": "shot.png",
         "baseline": "base.png", "max_mean_diff": float("nan")},
        base_dir=str(tmp_path))
    assert not result.passed
    assert any("max_mean_diff" in f for f in result.failures)


@pytest.mark.skipif(not shutil.which("ffmpeg"),
                    reason="ffmpeg required for baseline diff")
def test_baseline_diff_symlink_not_followed(tmp_path):
    _write_png(tmp_path / "shot.png")
    _write_png(tmp_path / "base.png")
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    pair = hashlib.sha256(
        (str(tmp_path / "base.png") + "\0"
         + str(tmp_path / "shot.png")).encode()).hexdigest()[:8]
    victim = tmp_path / "victim.txt"
    victim.write_text("keep me", encoding="utf-8")
    (bundle / f"screenshot-baseline-diff-{pair}.png").symlink_to(victim)
    result = run_check(
        {"type": "screenshot", "path": "shot.png",
         "baseline": "base.png"},
        base_dir=str(tmp_path), bundle_dir=str(bundle))
    assert result.passed, result.failures
    assert victim.read_text(encoding="utf-8") == "keep me"
    diff = bundle / f"screenshot-baseline-diff-{pair}.png"
    assert not diff.is_symlink()


# -------------------------------------------------------- attacked-sound --

def test_data_url_rejected(tmp_path):
    result = run_check(
        {"type": "screenshot", "url": "data:text/html,<h1>hi</h1>"},
        base_dir=str(tmp_path))
    assert not result.passed


@pytest.mark.skipif(not screenshot_mod.find_chromium()
                    or not shutil.which("ffmpeg"),
                    reason="headless Chromium + ffmpeg required")
def test_real_capture_waits_for_late_paint(tmp_path):
    # Loading shell paints red only after a 5s timer: wait_ms is a
    # virtual-time budget, so 8000 must capture the painted page
    # (and an infinite rAF page must still finish inside timeout).
    page = tmp_path / "late.html"
    page.write_text(
        "<body style='margin:0;background:#fff'><script>"
        "setTimeout(()=>document.body.style.background='#f00',5000)"
        "</script>", encoding="utf-8")
    result = capture_url(page.as_uri(), str(tmp_path / "late.png"),
                         width=400, height=300, wait_ms=8000, timeout=30)
    assert result["ok"], result
    raw = subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error",
         "-i", result["captured_path"], "-vf", "scale=1:1",
         "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        capture_output=True).stdout
    assert raw[0] > 200 and raw[1] < 50, list(raw[:3])

    raf = tmp_path / "raf.html"
    raf.write_text(
        "<body style='margin:0'><div id=d style='width:200px;"
        "height:200px;background:#00f'></div><script>let i=0;"
        "function f(){d.style.background=i++%2?'#f00':'#00f';"
        "requestAnimationFrame(f)}requestAnimationFrame(f)</script>",
        encoding="utf-8")
    result = capture_url(raf.as_uri(), str(tmp_path / "raf.png"),
                         width=400, height=300, wait_ms=2000, timeout=30)
    assert result["ok"], result
