"""Loop 131 (SCREENSHOT round 6): overwrite + MCP-parity adversarial.

Bugs proven before fixing:
- Capture destination guard only refused known *image* extensions:
  url+path capturing to claim.json / receipt.json / index.html / a
  script (or no extension) overwrote that file with PNG bytes and
  PASSed. Docs already said the destination must be .png-named.
- A claim file itself named claim.png was overwritten by its own
  capture (path: claim.png) and PASSed over the destroyed claim;
  naming the chromium_path executable as the destination deleted
  the browser before launch (capture_url unlinks the dest first).
- A later check capturing over an earlier check's bundle copy left
  both PASSing while the first receipt showed the second page's
  pixels (identity re-verify judged the source, not the copy the
  receipt displays; same for the baseline diff image).
- MCP builtin fallback PASSed what claim validation rejects:
  not_blank: false/0 on a blank shot (detail even said "not blank
  (stdev 0.0)"), min_width: nan (bounds nothing), width: 400.0.

Probed sound (pinned): wait_for/full_page/color_scheme/
device_scale_factor are rejected as unknown fields by claim
validation and fail closed in the MCP builtin (no such capture
modes exist); javascript:/blob:/about:/chrome:/view-source: URLs
refused; alpha=1 checkerboard is blank, alpha=128 is content;
baseline dimension mismatch and self-compare via symlink/hardlink
FAIL; HTTP-auth and redirect-to-secret URLs keep credentials out
of evidence/final_url; safe mode blocks file:// capture (external
subresources cannot be confined). Real Chromium: content painted
only under prefers-color-scheme:dark, min-resolution:2dppx, or
@media print captures blank at the pinned light/DPR-1/screen
settings and FAILs; a long-poll page whose network never settles
stalls virtual time and FAILs at the capture timeout (honest, no
shot claimed); a JS redirect to a login page is caught by a
baseline diff (the probe cannot see client-side redirects).
"""
import base64
import json
import os
import shutil
import struct
import sys
import threading
import time
import zlib
from http.server import BaseHTTPRequestHandler, HTTPServer, \
    ThreadingHTTPServer

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import mcp, screenshot as screenshot_mod  # noqa: E402
from showproof.checks import run_check, run_checks  # noqa: E402
from showproof.claim import ClaimError, load_claim, parse_claim  # noqa: E402

needs_ffmpeg = pytest.mark.skipif(
    not shutil.which("ffmpeg"), reason="ffmpeg required for decode")
needs_chromium = pytest.mark.skipif(
    not screenshot_mod.find_chromium() or not shutil.which("ffmpeg"),
    reason="headless Chromium + ffmpeg required")


def _chunk(tag, data):
    return (struct.pack(">I", len(data)) + tag + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))


def _png_bytes(width=400, height=300, mode="content", alpha=None):
    rows = []
    for y in range(height):
        row = bytearray(b"\x00")
        for x in range(width):
            if mode == "blank":
                colour = (255, 255, 255)
            elif mode == "alt":
                colour = (30, 200, 30) if (x // 50 + y // 50) % 2 \
                    else (200, 200, 30)
            elif mode == "checker":
                colour = (0, 0, 0) if (x + y) % 2 else (255, 255, 255)
            else:
                colour = (200, 30, 30) if (x // 50 + y // 50) % 2 \
                    else (30, 30, 200)
            row += bytes(colour)
            if alpha is not None:
                row.append(alpha)
        rows.append(bytes(row))
    ctype = 6 if alpha is not None else 2
    return (b"\x89PNG\r\n\x1a\n"
            + _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height,
                                          8, ctype, 0, 0, 0))
            + _chunk(b"IDAT", zlib.compress(b"".join(rows)))
            + _chunk(b"IEND", b""))


def _fake_chromium(tmp_path, name, source):
    path = tmp_path / name
    path.write_text(
        f"#!{sys.executable}\nimport shutil, sys\n"
        "for arg in sys.argv:\n"
        "    if arg.startswith('--screenshot='):\n"
        f"        shutil.copy({str(source)!r}, "
        "arg.split('=', 1)[1])\n", encoding="utf-8")
    path.chmod(0o755)
    return str(path)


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


def _capture(tmp_path, page, fake, dest, **kw):
    return run_check(
        {"type": "screenshot", "url": page.as_uri(), "path": dest,
         "chromium_path": fake, "viewport_width": 400,
         "viewport_height": 300, **kw},
        base_dir=str(tmp_path), bundle_dir=str(tmp_path / "bundle"))


# ------------------------------------------- capture destination --

@needs_ffmpeg
@pytest.mark.parametrize("dest", [
    "claim.json", "receipt.json", "index.html", "receipt.md",
    "script.py", "noext", "shot.jpg", "shot.png.bak",
])
def test_capture_dest_must_be_png_named(tmp_path, page, good_png, dest):
    victim = tmp_path / dest
    victim.write_text("precious", encoding="utf-8")
    fake = _fake_chromium(tmp_path, "fakeok", good_png)
    result = _capture(tmp_path, page, fake, dest)
    assert not result.passed, dest
    assert ".png" in " ".join(result.failures)
    assert victim.read_text(encoding="utf-8") == "precious"


def test_claim_rejects_non_png_capture_dest():
    for dest in ("claim.json", "shot.jpg", "noext"):
        with pytest.raises(ClaimError, match=r"\.png"):
            parse_claim({"task": "t", "checks": [
                {"type": "screenshot", "url": "http://127.0.0.1/",
                 "path": dest}]})
    # A file screenshot (no url) may still be a JPEG.
    parse_claim({"task": "t", "checks": [
        {"type": "screenshot", "path": "shot.jpg"}]})


@needs_ffmpeg
def test_capture_dest_is_claim_file_refused(tmp_path, page, good_png):
    fake = _fake_chromium(tmp_path, "fakeok2", good_png)
    claim = {"task": "t", "checks": [
        {"type": "screenshot", "url": page.as_uri(),
         "path": "claim.png", "chromium_path": fake,
         "viewport_width": 400, "viewport_height": 300}]}
    claim_path = tmp_path / "claim.png"
    claim_path.write_text(json.dumps(claim), encoding="utf-8")
    results = run_checks(load_claim(str(claim_path)),
                         bundle_dir=str(tmp_path / "bundle"))
    assert not results[0].passed
    assert "claim file" in " ".join(results[0].failures)
    assert json.loads(claim_path.read_text(encoding="utf-8")) == claim


@needs_ffmpeg
def test_capture_dest_is_chromium_refused(tmp_path, page, good_png):
    fake = _fake_chromium(tmp_path, "fake.png", good_png)
    result = _capture(tmp_path, page, fake, "fake.png")
    assert not result.passed
    assert "chromium_path" in " ".join(result.failures)
    assert os.access(fake, os.X_OK)
    assert "shutil.copy" in open(fake, encoding="utf-8").read()


@needs_ffmpeg
def test_bundle_copy_overwrite_flips_first_check(tmp_path, page,
                                                  good_png):
    alt = tmp_path / "alt.png"
    alt.write_bytes(_png_bytes(mode="alt"))
    fake = _fake_chromium(tmp_path, "fakealt", alt)
    claim = {"task": "t", "checks": [
        {"type": "screenshot", "path": "good.png"},
        {"type": "screenshot", "url": page.as_uri(),
         "path": "bundle/check-0/screenshot-good.png",
         "chromium_path": fake, "viewport_width": 400,
         "viewport_height": 300}]}
    claim_path = tmp_path / "claim.json"
    claim_path.write_text(json.dumps(claim), encoding="utf-8")
    results = run_checks(load_claim(str(claim_path)),
                         bundle_dir=str(tmp_path / "bundle"))
    # The capture itself is honest; the first receipt's bundle copy
    # no longer shows the pixels it judged, so it must flip FAIL.
    assert results[1].passed, results[1].failures
    assert not results[0].passed
    assert any("evidence changed" in f for f in results[0].failures), \
        results[0].failures


# ------------------------------------------------------ MCP parity --

@needs_ffmpeg
@pytest.mark.parametrize("check", [
    {"type": "screenshot", "path": "blank.png", "not_blank": False},
    {"type": "screenshot", "path": "blank.png", "not_blank": 0},
    {"type": "screenshot", "path": "blank.png", "not_blank": "yes"},
    {"type": "screenshot", "path": "good.png", "min_stdev": 0},
    {"type": "screenshot", "path": "good.png",
     "min_stdev": float("nan")},
    {"type": "screenshot", "path": "good.png",
     "min_width": float("nan")},
    {"type": "screenshot", "path": "good.png", "width": 400.0},
    {"type": "screenshot", "path": "good.png", "min_height": True},
    {"type": "screenshot", "path": "good.png", "max_width": -1},
])
def test_mcp_builtin_rejects_claim_invalid_fields(tmp_path, good_png,
                                                  check, monkeypatch):
    (tmp_path / "blank.png").write_bytes(_png_bytes(mode="blank"))
    monkeypatch.chdir(tmp_path)
    verdict = mcp._builtin_verify({"checks": [check]})
    assert verdict["verdict"] == "FAIL", (check, verdict)


@pytest.mark.parametrize("field", [
    "wait_for", "full_page", "color_scheme", "device_scale_factor",
    "dark_mode", "wait_for_selector", "wait_for_text",
])
def test_unsupported_capture_modes_rejected_everywhere(tmp_path,
                                                      good_png, field,
                                                      monkeypatch):
    # No wait-for-selector, full-page, dark-mode, or DPR capture
    # mode exists: claiming one must not silently PASS as a plain
    # viewport shot, in a claim file or the MCP builtin.
    with pytest.raises(ClaimError):
        parse_claim({"task": "t", "checks": [
            {"type": "screenshot", "path": "good.png", field: True}]})
    monkeypatch.chdir(tmp_path)
    verdict = mcp._builtin_verify({"checks": [
        {"type": "screenshot", "path": "good.png", field: True}]})
    assert verdict["verdict"] == "FAIL", (field, verdict)


# ------------------------------------------------- probed sound --

@pytest.mark.parametrize("url", [
    "javascript:alert(1)", "data:text/html,hi", "blob:http://x/1",
    "about:blank", "chrome://version", "view-source:http://127.0.0.1/",
])
def test_non_http_file_schemes_refused(tmp_path, url):
    result = run_check({"type": "screenshot", "url": url},
                       base_dir=str(tmp_path))
    assert not result.passed
    assert "must start with" in " ".join(result.failures)


@needs_ffmpeg
def test_alpha_checkerboard_blankness(tmp_path):
    # Block content, not a 1px checkerboard: that is a test
    # pattern now and FAILs not_blank at any alpha.
    (tmp_path / "a1.png").write_bytes(
        _png_bytes(mode="content", alpha=1))
    (tmp_path / "a128.png").write_bytes(
        _png_bytes(mode="content", alpha=128))
    faint = run_check({"type": "screenshot", "path": "a1.png"},
                      base_dir=str(tmp_path))
    assert not faint.passed  # invisible over any backdrop
    visible = run_check({"type": "screenshot", "path": "a128.png"},
                        base_dir=str(tmp_path))
    assert visible.passed, visible.failures


@needs_ffmpeg
def test_baseline_dimension_mismatch_and_self_compare(tmp_path,
                                                      good_png):
    (tmp_path / "small.png").write_bytes(_png_bytes(200, 150))
    result = run_check(
        {"type": "screenshot", "path": "good.png",
         "baseline": "small.png"}, base_dir=str(tmp_path))
    assert not result.passed
    assert any("dimensions" in f for f in result.failures)
    os.symlink(good_png, tmp_path / "link.png")
    os.link(good_png, tmp_path / "hard.png")
    for baseline in ("good.png", "link.png", "hard.png"):
        result = run_check(
            {"type": "screenshot", "path": "good.png",
             "baseline": baseline}, base_dir=str(tmp_path))
        assert not result.passed, baseline
        assert any("itself" in f for f in result.failures)


@needs_ffmpeg
def test_auth_and_redirect_secrets_not_in_evidence(tmp_path, good_png):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.path == "/auth":
                want = "Basic " + base64.b64encode(
                    b"user:pw12345").decode()
                if self.headers.get("Authorization") == want:
                    self.send_response(200)
                else:
                    self.send_response(401)
                self.end_headers()
                self.wfile.write(b"page")
            elif self.path == "/redir":
                self.send_response(302)
                self.send_header(
                    "Location", "/auth?token=SECRET999&ok=1")
                self.end_headers()
            else:
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"page")

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    fake = _fake_chromium(tmp_path, "fakeauth", good_png)
    port = server.server_port
    try:
        for url in (f"http://user:pw12345@127.0.0.1:{port}/auth",
                    f"http://127.0.0.1:{port}/redir"):
            result = run_check(
                {"type": "screenshot", "url": url,
                 "chromium_path": fake, "viewport_width": 400,
                 "viewport_height": 300},
                base_dir=str(tmp_path),
                bundle_dir=str(tmp_path / "bundle"))
            assert result.passed, (url, result.failures)
            blob = json.dumps(result.evidence) + str(result.failures) \
                + result.name
            assert "pw12345" not in blob
            assert "SECRET999" not in blob
        assert "token=***" in result.evidence["final_url"] \
            or "token=%2A%2A%2A" in result.evidence["final_url"] \
            or "***" in result.evidence["final_url"]
    finally:
        server.shutdown()


def test_safe_mode_blocks_file_url_capture(tmp_path, page, good_png):
    # A file:// page can fetch external subresources; safe mode
    # cannot confine Chromium, so capture is blocked outright and
    # the (claim-supplied) browser never runs.
    page.write_text(
        "<img src='http://127.0.0.1:9/x.png'><h1>hi</h1>",
        encoding="utf-8")
    marker = tmp_path / "ran"
    fake = tmp_path / "fake"
    fake.write_text(f"#!{sys.executable}\n"
                    f"open({str(marker)!r}, 'w').write('ran')\n",
                    encoding="utf-8")
    fake.chmod(0o755)
    result = run_check(
        {"type": "screenshot", "url": page.as_uri(),
         "chromium_path": str(fake)},
        base_dir=str(tmp_path), no_commands=True)
    assert not result.passed
    assert any("blocked by --no-commands" in f
               for f in result.failures)
    assert not marker.exists()


# ------------------------------------------- capture hang / pins --

@needs_ffmpeg
def test_complete_png_then_hung_exit_still_captures(tmp_path, page,
                                                    good_png):
    # CI flake (run 51026585329): Chrome wrote the shot, then
    # hung on exit and the 30s capture timeout discarded a
    # complete PNG, FAILing a page that rendered fine. A whole
    # PNG (IEND on disk, unchanged across the grace window) is
    # the finished capture; the hung browser is killed and the
    # receipt says so. No retry: the timeout still bounds the
    # whole capture.
    fake = tmp_path / "fakehangafter"
    fake.write_text(
        f"#!{sys.executable}\nimport shutil, sys, time\n"
        "for arg in sys.argv:\n"
        "    if arg.startswith('--screenshot='):\n"
        f"        shutil.copy({str(good_png)!r}, "
        "arg.split('=', 1)[1])\n"
        "time.sleep(30)\n", encoding="utf-8")
    fake.chmod(0o755)
    started = time.monotonic()
    result = _capture(tmp_path, page, str(fake), "shot.png",
                      timeout=30)
    elapsed = time.monotonic() - started
    assert result.passed, result.failures
    assert result.evidence["browser_hung_after_capture"] is True
    assert elapsed < 10, elapsed


@needs_ffmpeg
def test_partial_png_then_hang_still_times_out(tmp_path, page,
                                               good_png):
    # The recovery above must not weaken the timeout: a torn /
    # partial PNG (no IEND) over a hung browser is not a capture,
    # FAILs at the timeout, and publishes nothing over the
    # previous file at the destination.
    dest = tmp_path / "shot.png"
    dest.write_bytes(b"previous")
    partial = good_png.read_bytes()[:100]
    fake = tmp_path / "fakehangpartial"
    fake.write_text(
        f"#!{sys.executable}\nimport sys, time\n"
        "for arg in sys.argv:\n"
        "    if arg.startswith('--screenshot='):\n"
        f"        open(arg.split('=', 1)[1], 'wb')"
        f".write({partial!r})\n"
        "time.sleep(30)\n", encoding="utf-8")
    fake.chmod(0o755)
    started = time.monotonic()
    result = _capture(tmp_path, page, str(fake), "shot.png",
                      timeout=3)
    elapsed = time.monotonic() - started
    assert not result.passed
    assert any("timed out" in f for f in result.failures), \
        result.failures
    assert dest.read_bytes() == b"previous"
    assert elapsed < 10, elapsed


@needs_ffmpeg
def test_capture_argv_pins_light_and_quiet_startup(tmp_path, page,
                                                   good_png):
    # Light scheme was documented as pinned but never actually
    # pinned (headless Chrome follows the OS theme), and fresh-
    # profile background networking/component updates could
    # stall virtual time until the capture timeout. Pin both in
    # argv so a flag cleanup cannot silently unpin them.
    argv_file = tmp_path / "argv.json"
    fake = tmp_path / "fakeargv131"
    fake.write_text(
        f"#!{sys.executable}\nimport json, shutil, sys\n"
        f"open({str(argv_file)!r}, 'w').write(json.dumps(sys.argv))\n"
        "for arg in sys.argv:\n"
        "    if arg.startswith('--screenshot='):\n"
        f"        shutil.copy({str(good_png)!r}, "
        "arg.split('=', 1)[1])\n", encoding="utf-8")
    fake.chmod(0o755)
    result = _capture(tmp_path, page, str(fake), "shot.png")
    assert result.passed, result.failures
    argv = json.loads(argv_file.read_text(encoding="utf-8"))
    for flag in ("--blink-settings=preferredColorScheme=1",
                 "--force-device-scale-factor=1",
                 "--force-color-profile=srgb",
                 "--disable-background-networking",
                 "--disable-component-update",
                 "--password-store=basic",
                 "--use-mock-keychain"):
        assert flag in argv, flag


# --------------------------------------------------- real Chromium --

@needs_chromium
def test_real_capture_light_dpr1_screen_only(tmp_path):
    # Content exists only for dark scheme / DPR>=2 / print media:
    # capture is pinned light, scale factor 1, screen CSS, so the
    # shot is blank and FAILs instead of claiming those modes.
    page = tmp_path / "modes.html"
    page.write_text(
        "<style>body{background:#fff;margin:0}"
        "@media (prefers-color-scheme:dark){div{background:#e33}}"
        "@media (min-resolution:2dppx){div{background:#e33}}"
        "@media print{div{background:#e33}}"
        "div{width:600px;height:300px}</style><div></div>",
        encoding="utf-8")
    result = run_check(
        {"type": "screenshot", "url": page.as_uri(),
         "viewport_width": 800, "viewport_height": 600,
         "wait_ms": 1000, "timeout": 30},
        base_dir=str(tmp_path), bundle_dir=str(tmp_path / "bundle"))
    assert not result.passed
    assert any("blank" in f for f in result.failures), result.failures
    assert (result.evidence["width"],
            result.evidence["height"]) == (800, 600)


@needs_chromium
def test_real_longpoll_capture_times_out_honestly(tmp_path):
    # Network never settles (long-poll fetch): virtual time stalls
    # and the capture FAILs at its timeout with no shot claimed,
    # rather than passing a partial/loading frame.
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.path == "/hang":
                time.sleep(30)
                return
            self.send_response(200)
            self.end_headers()
            self.wfile.write(
                b"<body style='margin:0;background:#123'>"
                b"<div style='width:600px;height:300px;"
                b"background:#e33'></div>"
                b"<script>fetch('/hang')</script>")

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        started = time.monotonic()
        result = run_check(
            {"type": "screenshot",
             "url": f"http://127.0.0.1:{server.server_port}/",
             "viewport_width": 800, "viewport_height": 600,
             "wait_ms": 1000, "timeout": 4},
            base_dir=str(tmp_path),
            bundle_dir=str(tmp_path / "bundle"))
        elapsed = time.monotonic() - started
    finally:
        server.shutdown()
    assert not result.passed
    assert any("timed out" in f for f in result.failures), \
        result.failures
    assert elapsed < 20


@needs_chromium
def test_real_js_redirect_caught_by_baseline(tmp_path):
    # The HTTP probe cannot see a client-side redirect to a login
    # page; a baseline diff is the mitigation and must FAIL it.
    (tmp_path / "login.html").write_text(
        "<body style='margin:0;background:#eee'>"
        "<div style='width:600px;height:300px;background:#333'>"
        "</div>LOGIN", encoding="utf-8")
    page = tmp_path / "app.html"
    page.write_text(
        "<body style='margin:0;background:#123'>"
        "<div style='width:600px;height:300px;background:#e33'>"
        "</div><script>location.href='login.html'</script>",
        encoding="utf-8")
    (tmp_path / "base.png").write_bytes(_png_bytes(800, 600))
    result = run_check(
        {"type": "screenshot", "url": page.as_uri(),
         "viewport_width": 800, "viewport_height": 600,
         "wait_ms": 1000, "timeout": 30, "baseline": "base.png"},
        base_dir=str(tmp_path), bundle_dir=str(tmp_path / "bundle"))
    assert not result.passed
    assert any("baseline" in f for f in result.failures), \
        result.failures
