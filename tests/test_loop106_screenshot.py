"""Loop 106 (SCREENSHOT round 5): fake-Chromium adversarial fixtures.

Bugs proven before fixing:
- Capture errors leaked path-parameter secrets
  (/x;jsessionid=<secret>): checks._redact_url redacted them from
  evidence, but screenshot.py's mirror (_shown_url /
  _scrub_capture_output) never collected path/params secrets, and
  the Basic-auth base64 of user:password in Chromium stderr was
  not scrubbed either (only the raw password was).
- communicate() buffered unbounded stdout/stderr: 200MB of stderr
  flood cost ~600MB RSS before the bounded error tail applied.
- communicate() waited for pipe EOF: a grandchild inheriting the
  pipes held a finished capture (browser exited 0, PNG written)
  until the timeout FAILed it.
- Capture file size was unbounded: a valid 1280x800 PNG carrying
  an 80MB ancillary chunk PASSed, was hashed, and was copied into
  the bundle. Now capped at 64MiB, polled while growing.
- Runtime timeout bypass: capture_url accepted timeout > 86400
  (claim validation caps it; a direct/MCP dict hung forever),
  wait_ms: 0 captured with no virtual-time budget (claim requires
  positive), and timeout: "abc"/nan/10**30 errored the whole
  check generically in the HTTP probe before capture could reject
  it by name.

Attacked and sound (pinned): truncated PNG / JPEG-bytes-in-.png /
fully transparent alpha / taller-than-viewport (full-page lie)
captures FAIL; signal death FAILs; argv pins device-scale-factor
1, window size, virtual-time budget, and no full-page flag; a
styled 404 PASSes only with expect_status: 404, and a redirect
chain's final_url/status is what expect_status judges; baseline
alpha mismatch FAILs; data: URLs are rejected.
"""
import base64
import json
import os
import shutil
import struct
import sys
import threading
import time
import tracemalloc
import zlib
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_check  # noqa: E402
from showproof.screenshot import MAX_CAPTURE_BYTES, capture_url  # noqa: E402


def _fake_chromium(tmp_path, name, body):
    path = tmp_path / name
    path.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
    path.chmod(0o755)
    return str(path)


def _chunk(tag, data):
    return (struct.pack(">I", len(data)) + tag + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))


def _png_bytes(width=1280, height=800, ctype=2, alpha=255):
    rows = []
    for y in range(height):
        row = bytearray(b"\x00")
        for x in range(width):
            # UI-like layout, not a checkerboard (a test
            # pattern FAILs not_blank): header, sidebar, cards.
            if y < 64:
                colour = (30, 34, 60)
            elif x < 220:
                colour = (45, 50, 80)
            elif (x // 300 + y // 220) % 2:
                colour = (200, 30, 30)
            else:
                colour = (240, 240, 245)
            row += bytes(colour)
            if ctype == 6:
                row.append(alpha)
        rows.append(bytes(row))
    return (b"\x89PNG\r\n\x1a\n"
            + _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height,
                                          8, ctype, 0, 0, 0))
            + _chunk(b"IDAT", zlib.compress(b"".join(rows)))
            + _chunk(b"IEND", b""))


def _writer(tmp_path, name, source):
    """Fake Chromium copying `source` file to --screenshot= dest."""
    return _fake_chromium(tmp_path, name, f"""
import shutil, sys
for arg in sys.argv:
    if arg.startswith("--screenshot="):
        shutil.copy({str(source)!r}, arg.split("=", 1)[1])
""")


@pytest.fixture
def page(tmp_path):
    path = tmp_path / "page.html"
    path.write_text("<h1>hi</h1>", encoding="utf-8")
    return path


@pytest.fixture
def good_png(tmp_path):
    path = tmp_path / "good.png"
    path.write_bytes(_png_bytes())
    return path


# ------------------------------------------------------------ secrets --

def test_capture_error_redacts_path_param_secrets(tmp_path):
    fake = _fake_chromium(
        tmp_path, "fakeecho",
        "import sys; print(' '.join(sys.argv), file=sys.stderr);"
        " sys.exit(3)\n")
    for url, secret in (
            ("http://example.com/x;jsessionid=SESS999?ok=1", "SESS999"),
            ("http://example.com/x;token=TOK999", "TOK999"),
            ("http://example.com/a;jsessionid=SESS999/b", "SESS999")):
        result = capture_url(url, str(tmp_path / "a.png"),
                             chromium_path=fake)
        assert not result["ok"]
        assert secret not in result["error"], result["error"]
        assert "ok=1" in result["error"] or "ok=1" not in url


def test_capture_error_scrubs_basic_auth_base64(tmp_path):
    encoded = base64.b64encode(b"user:pw123").decode()
    fake = _fake_chromium(
        tmp_path, "fakeauth",
        f"import sys; print('Authorization: Basic {encoded}',"
        " file=sys.stderr); sys.exit(3)\n")
    result = capture_url("http://user:pw123@example.com/",
                         str(tmp_path / "a.png"), chromium_path=fake)
    assert not result["ok"]
    assert encoded not in result["error"]
    assert encoded.rstrip("=") not in result["error"]
    assert "pw123" not in result["error"]


# ------------------------------------------- output flood / pipe hold --

def test_stderr_flood_is_drained_not_buffered(tmp_path):
    fake = _fake_chromium(tmp_path, "fakeflood", """
import sys
for _ in range(50):
    sys.stderr.write("x" * 1000000)
sys.stderr.write("\\nfinal line\\n")
sys.exit(3)
""")
    tracemalloc.start()
    try:
        result = capture_url("http://example.com/",
                             str(tmp_path / "a.png"),
                             chromium_path=fake, timeout=30)
        _current, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert not result["ok"]
    assert "final line" in result["error"]  # tail still quoted
    assert len(result["error"]) < 2000
    # 50MB flooded; buffering it (the old communicate) peaks >50MB.
    assert peak < 25 * 1024 * 1024, peak


@pytest.mark.skipif(os.name != "posix", reason="POSIX process groups required")
def test_pipe_holding_grandchild_does_not_hold_capture(tmp_path,
                                                        good_png):
    marker = tmp_path / "grandchild-alive"
    fake = _fake_chromium(tmp_path, "fakepipe", f"""
import shutil, subprocess, sys
subprocess.Popen(["/bin/sh", "-c", "sleep 2; touch {marker}"])
for arg in sys.argv:
    if arg.startswith("--screenshot="):
        shutil.copy({str(good_png)!r}, arg.split("=", 1)[1])
""")
    started = time.time()
    result = capture_url("http://example.com/",
                         str(tmp_path / "a.png"),
                         chromium_path=fake, timeout=10)
    elapsed = time.time() - started
    assert result["ok"], result
    # Parent exited at once; pipe EOF would have taken the
    # grandchild's full sleep (or the timeout).
    assert elapsed < 1.5, elapsed
    time.sleep(2.5)
    assert not marker.exists(), "leftover grandchild survived"


# --------------------------------------------------------- huge capture --

def test_oversize_capture_fails_not_bundled(tmp_path, page):
    fake = _fake_chromium(tmp_path, "fakehuge", f"""
import sys
for arg in sys.argv:
    if arg.startswith("--screenshot="):
        with open(arg.split("=", 1)[1], "wb") as fh:
            fh.truncate({MAX_CAPTURE_BYTES + 1})
""")
    result = run_check(
        {"type": "screenshot", "url": page.as_uri(),
         "chromium_path": fake},
        base_dir=str(tmp_path), bundle_dir=str(tmp_path / "bundle"))
    assert not result.passed
    assert any("64MiB" in f for f in result.failures), result.failures
    # An oversize capture publishes nothing at the destination.
    assert result.evidence["exists"] is False


def test_growing_oversize_capture_is_killed_early(tmp_path):
    fake = _fake_chromium(tmp_path, "fakegrow", f"""
import sys, time
for arg in sys.argv:
    if arg.startswith("--screenshot="):
        with open(arg.split("=", 1)[1], "wb") as fh:
            fh.truncate({MAX_CAPTURE_BYTES + 1024 * 1024})
        time.sleep(30)
""")
    started = time.time()
    result = capture_url("http://example.com/",
                         str(tmp_path / "a.png"),
                         chromium_path=fake, timeout=20)
    assert not result["ok"]
    assert "64MiB" in result["error"]
    assert time.time() - started < 10


def test_capture_at_size_cap_is_accepted(tmp_path, good_png):
    fake = _fake_chromium(tmp_path, "fakecap", f"""
import shutil, sys
for arg in sys.argv:
    if arg.startswith("--screenshot="):
        dest = arg.split("=", 1)[1]
        shutil.copy({str(good_png)!r}, dest)
        with open(dest, "ab") as fh:
            fh.truncate({MAX_CAPTURE_BYTES})
""")
    result = capture_url("http://example.com/",
                         str(tmp_path / "a.png"), chromium_path=fake)
    assert result["ok"], result


# ------------------------------------------------- timeout / wait guards --

def test_capture_timeout_and_wait_bounds(tmp_path, good_png):
    fake = _writer(tmp_path, "fakeok", good_png)
    for kw in ({"timeout": 86_401}, {"timeout": 10 ** 30},
               {"wait_ms": 0}, {"wait_ms": -1}):
        result = capture_url("http://example.com/",
                             str(tmp_path / "a.png"),
                             chromium_path=fake, **kw)
        assert not result["ok"], kw
    # Boundary values are accepted.
    result = capture_url("http://example.com/",
                         str(tmp_path / "a.png"), chromium_path=fake,
                         timeout=86_400, wait_ms=1)
    assert result["ok"], result


def test_invalid_timeout_fails_by_name_not_errored(tmp_path, good_png):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    fake = _writer(tmp_path, "fakeok2", good_png)
    try:
        for bad in ("abc", float("nan"), 10 ** 30, None, True):
            result = run_check(
                {"type": "screenshot",
                 "url": f"http://127.0.0.1:{server.server_port}/",
                 "timeout": bad, "chromium_path": fake},
                base_dir=str(tmp_path),
                bundle_dir=str(tmp_path / "bundle"))
            assert not result.passed, bad
            joined = " ".join(result.failures)
            assert "screenshot timeout" in joined, (bad, joined)
            assert "errored" not in joined, (bad, joined)
            assert result.evidence["http_status"] == 200
    finally:
        server.shutdown()


# ------------------------------------------------------ argv honesty --

def test_capture_argv_pins_scale_window_and_wait(tmp_path, page,
                                                 good_png):
    argv_file = tmp_path / "argv.json"
    fake = _fake_chromium(tmp_path, "fakeargv", f"""
import json, shutil, sys
open({str(argv_file)!r}, "w").write(json.dumps(sys.argv))
for arg in sys.argv:
    if arg.startswith("--screenshot="):
        shutil.copy({str(good_png)!r}, arg.split("=", 1)[1])
""")
    result = run_check(
        {"type": "screenshot", "url": page.as_uri(),
         "chromium_path": fake, "viewport_width": 1280,
         "viewport_height": 800, "wait_ms": 1234},
        base_dir=str(tmp_path), bundle_dir=str(tmp_path / "bundle"))
    assert result.passed, result.failures
    argv = json.loads(argv_file.read_text(encoding="utf-8"))
    assert "--force-device-scale-factor=1" in argv
    assert "--window-size=1280,800" in argv
    assert "--virtual-time-budget=1234" in argv
    # Viewport capture only: no full-page flag may sneak in (a
    # taller-than-viewport shot FAILs the viewport gate below).
    assert not any("full" in arg for arg in argv)


# ---------------------------------------------- format / pixel lies --

@pytest.mark.skipif(not shutil.which("ffmpeg"),
                    reason="ffmpeg required for decode verdict")
@pytest.mark.parametrize("label,make", [
    ("truncated", lambda good: good.read_bytes()[:100]),
    ("jpeg-in-png", lambda good: b"\xff\xd8\xff\xe0" + b"x" * 500),
    ("transparent", lambda good: _png_bytes(ctype=6, alpha=0)),
    ("full-page-taller", lambda good: _png_bytes(1280, 1600)),
    ("scaled-2x", lambda good: _png_bytes(2560, 1600)),
])
def test_capture_pixel_lies_fail(tmp_path, page, good_png, label, make):
    source = tmp_path / f"{label}.png"
    source.write_bytes(make(good_png))
    fake = _writer(tmp_path, f"fake-{label}", source)
    result = run_check(
        {"type": "screenshot", "url": page.as_uri(),
         "chromium_path": fake},
        base_dir=str(tmp_path), bundle_dir=str(tmp_path / "bundle"))
    assert not result.passed, (label, result.evidence)


@pytest.mark.skipif(os.name != "posix", reason="POSIX signals required")
def test_signal_death_fails(tmp_path, page):
    fake = _fake_chromium(
        tmp_path, "fakesig",
        "import os, signal; os.kill(os.getpid(), signal.SIGSEGV)\n")
    result = run_check(
        {"type": "screenshot", "url": page.as_uri(),
         "chromium_path": fake},
        base_dir=str(tmp_path), bundle_dir=str(tmp_path / "bundle"))
    assert not result.passed
    assert any("exit -11" in f for f in result.failures)


def test_data_url_rejected_by_capture(tmp_path, good_png):
    fake = _writer(tmp_path, "fakeok3", good_png)
    result = capture_url("data:text/html,<h1>hi</h1>",
                         str(tmp_path / "a.png"), chromium_path=fake)
    assert not result["ok"]


# ------------------------------------------- HTTP error-page honesty --

@pytest.mark.skipif(not shutil.which("ffmpeg"),
                    reason="ffmpeg required for not-blank verdict")
def test_error_page_passes_only_when_claimed(tmp_path, good_png):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.path == "/redir":
                self.send_response(302)
                self.send_header("Location", "/missing")
                self.end_headers()
            else:
                self.send_response(404)
                self.end_headers()
                self.wfile.write(b"styled not found")

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    fake = _writer(tmp_path, "fakeok4", good_png)
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        def shot(path, **kw):
            return run_check(
                {"type": "screenshot", "url": base + path,
                 "chromium_path": fake, **kw},
                base_dir=str(tmp_path),
                bundle_dir=str(tmp_path / "bundle"))

        assert not shot("/missing").passed
        claimed = shot("/missing", expect_status=404)
        assert claimed.passed, claimed.failures
        assert claimed.evidence["http_status"] == 404
        # expect_status judges the final status after redirects,
        # not the 302 hop, and final_url names where it landed.
        redir = shot("/redir", expect_status=302)
        assert not redir.passed
        assert redir.evidence["http_status"] == 404
        assert redir.evidence["final_url"].endswith("/missing")
        assert shot("/redir", expect_status=404).passed
    finally:
        server.shutdown()


# ------------------------------------------------------------ baseline --

@pytest.mark.skipif(not shutil.which("ffmpeg"),
                    reason="ffmpeg required for baseline diff")
def test_baseline_alpha_mismatch_fails(tmp_path):
    (tmp_path / "shot.png").write_bytes(
        _png_bytes(256, 256, ctype=6, alpha=0))
    (tmp_path / "base.png").write_bytes(_png_bytes(256, 256))
    result = run_check(
        {"type": "screenshot", "path": "shot.png",
         "baseline": "base.png", "not_blank": False},
        base_dir=str(tmp_path), bundle_dir=str(tmp_path / "bundle"))
    assert not result.passed
    assert result.evidence["baseline_mean_diff"] > 2.0
