"""Loop cycle 2 (WEB claims): url/screenshot checks against a local
HTTP server — redirects, 404, slow/drip, JS-rendered, blank, huge,
gzip/charset, auth wall, styled-error screenshots, baseline bounds.
"""
import gzip
import os
import shutil
import subprocess
import sys
import threading
import time
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import screenshot as screenshot_mod  # noqa: E402
from showproof.checks import run_check  # noqa: E402
from showproof.claim import ClaimError, parse_claim  # noqa: E402

BIG = b"<html><body>" + b"x" * (600 * 1024) + \
    b"NEEDLE_AT_END FORBIDDEN_AT_END</body></html>"
_HERO = ("<h1 style='background:#e33;width:600px;height:300px'>"
         "Hello Proof</h1>")


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _send(self, code, body=b"", ctype="text/html; charset=utf-8",
              extra=None):
        if isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        path = self.path
        if path == "/":
            self._send(200, _HERO)
        elif path == "/redirect":
            self._send(302, b"", extra={"Location": "/"})
        elif path == "/loop":
            self._send(302, b"", extra={"Location": "/loop"})
        elif path == "/redirect-404":
            self._send(302, b"", extra={"Location": "/missing"})
        elif path == "/redirect-file":
            self._send(302, b"", extra={"Location": "file:///etc/passwd"})
        elif path == "/missing":
            self._send(404, "<h1 style='background:#e33;width:600px;"
                            "height:300px'>404 fancy</h1>")
        elif path == "/auth":
            self._send(401, "<h1 style='background:#33e;width:600px;"
                            "height:300px'>Login required</h1>",
                       extra={"WWW-Authenticate": 'Basic realm="x"'})
        elif path == "/slow":
            time.sleep(3)
            self._send(200, "slow done")
        elif path == "/drip":
            body = b"start " + b"y" * 200 + b" end"
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                for i in range(0, len(body), 10):
                    self.wfile.write(body[i:i + 10])
                    self.wfile.flush()
                    time.sleep(0.3)
            except (BrokenPipeError, ConnectionResetError):
                pass
        elif path == "/huge":
            self._send(200, BIG)
        elif path == "/gzip":
            self._send(200, gzip.compress(b"<h1>Hello Proof gz</h1>"),
                       extra={"Content-Encoding": "gzip"})
        elif path == "/gzip-huge":
            raw = gzip.compress(b"x" * (2 * 1024 * 1024) + b"END_NEEDLE")
            self._send(200, raw, extra={"Content-Encoding": "gzip"})
        elif path == "/deflate":
            self._send(200, zlib.compress(b"<h1>Hello Proof deflate</h1>"),
                       extra={"Content-Encoding": "deflate"})
        elif path == "/latin1":
            self._send(200, "<h1>Café fermé</h1>".encode("iso-8859-1"),
                       ctype="text/html; charset=iso-8859-1")
        elif path == "/js":
            self._send(200, """<body style='margin:0'><div id=app></div>
                <script>setTimeout(() => {
                document.getElementById('app').innerHTML =
                "<div style='width:600px;height:300px;background:#0a0;"
                + "font-size:60px'>JS RENDERED</div>"}, 300);
                </script></body>""")
        elif path == "/blank":
            self._send(200, "<body style='margin:0;background:#fff'></body>")
        elif path == "/empty":
            self._send(200, b"")
        else:
            self._send(404, "gone")


@pytest.fixture(scope="module")
def base():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def _url(base, path, **kw):
    return run_check({"type": "url", "url": base + path, **kw},
                     base_dir="/tmp")


# ------------------------------------------------------------------ url

def test_redirect_followed_and_asserted(base):
    ok = _url(base, "/redirect", contains="Hello Proof")
    assert ok.passed, ok.failures
    assert ok.evidence["redirected"] is True
    assert ok.evidence["final_url"] == base + "/"
    raw = _url(base, "/redirect", follow_redirects=False,
               expect_status=302)
    assert raw.passed, raw.failures
    assert raw.evidence["location"] == "/"


def test_redirect_loop_and_redirect_to_404_fail(base):
    loop = _url(base, "/loop")
    assert not loop.passed
    assert "loop or too many redirects" in " ".join(loop.failures)
    gone = _url(base, "/redirect-404")
    assert not gone.passed
    assert gone.evidence["status"] == 404
    assert "redirected to" in " ".join(gone.failures)


def test_redirect_to_file_scheme_refused(base):
    result = _url(base, "/redirect-file", contains="root:")
    assert not result.passed
    assert "root:" not in str(result.evidence.get("body_excerpt"))


def test_404_and_auth_wall_fail_with_status_evidence(base):
    missing = _url(base, "/missing", contains="Hello Proof")
    assert not missing.passed
    assert missing.evidence["status"] == 404
    claimed = _url(base, "/missing", expect_status=404,
                   contains="404 fancy")
    assert claimed.passed, claimed.failures
    auth = _url(base, "/auth", contains="Dashboard")
    assert not auth.passed
    assert auth.evidence["status"] == 401


def test_slow_headers_time_out(base):
    started = time.monotonic()
    result = _url(base, "/slow", timeout=1)
    assert not result.passed
    assert time.monotonic() - started < 2.5
    assert "timed out" in " ".join(result.failures)


def test_drip_feed_hits_total_deadline(base):
    # Per-read socket timeouts never trip on a drip feed; the check
    # timeout must bound the whole download.
    started = time.monotonic()
    result = _url(base, "/drip", timeout=1, contains="end")
    elapsed = time.monotonic() - started
    assert not result.passed, result.evidence
    assert elapsed < 2.5, elapsed
    assert "total deadline" in " ".join(result.failures)


def test_huge_body_truncation_is_honest(base):
    contains = _url(base, "/huge", contains="NEEDLE_AT_END")
    assert not contains.passed
    assert contains.evidence["body_truncated"] is True
    assert "only the first" in " ".join(contains.failures)
    forbidden = _url(base, "/huge", not_contains="FORBIDDEN_AT_END")
    assert not forbidden.passed  # unread tail: unverifiable, not pass
    assert "cannot be verified" in " ".join(forbidden.failures)


def test_gzip_and_deflate_bodies_decoded(base):
    for path in ("/gzip", "/deflate"):
        result = _url(base, path, contains="Hello Proof")
        assert result.passed, (path, result.failures)
        assert result.evidence["content_encoding"] in ("gzip", "deflate")


def test_gzip_bomb_capped_at_read_limit(base):
    result = _url(base, "/gzip-huge", not_contains="END_NEEDLE")
    assert not result.passed
    assert result.evidence["body_truncated"] is True


def test_charset_honoured(base):
    result = _url(base, "/latin1", contains="Café")
    assert result.passed, result.failures
    assert "Café" in result.evidence["body_excerpt"]


def test_head_body_assertions_cannot_pass_vacuously(base):
    for kw in ({"contains": "Hello Proof"},
               {"not_contains": "Hello Proof"}):
        result = _url(base, "/", method="HEAD", **kw)
        assert not result.passed, kw
        assert "HEAD response has no body" in " ".join(result.failures)
    status_only = _url(base, "/", method="HEAD", expect_status=200)
    assert status_only.passed, status_only.failures


def test_empty_body(base):
    assert _url(base, "/empty", not_contains="Hello").passed
    assert not _url(base, "/empty", contains="Hello").passed


# ------------------------------------------------------------ screenshot

_needs_browser = pytest.mark.skipif(
    not screenshot_mod.find_chromium() or not shutil.which("ffmpeg"),
    reason="headless Chromium + ffmpeg required")


def _shot(base, path, tmp_path, **kw):
    return run_check({"type": "screenshot", "url": base + path, **kw},
                     base_dir=str(tmp_path),
                     bundle_dir=str(tmp_path / "bundle"))


@_needs_browser
def test_screenshot_ok_records_http_status(base, tmp_path):
    result = _shot(base, "/", tmp_path)
    assert result.passed, result.failures
    assert result.evidence["http_status"] == 200
    assert result.evidence["final_url"] == base + "/"


@_needs_browser
def test_screenshot_styled_404_fails(base, tmp_path):
    # Non-blank and sized, but it is an error page, not the claim.
    result = _shot(base, "/missing", tmp_path)
    assert not result.passed
    assert result.evidence["http_status"] == 404
    assert "error page" in " ".join(result.failures)
    claimed = _shot(base, "/missing", tmp_path, expect_status=404)
    assert claimed.passed, claimed.failures


@_needs_browser
def test_screenshot_auth_wall_fails_with_status(base, tmp_path):
    result = _shot(base, "/auth", tmp_path)
    assert not result.passed
    assert result.evidence["http_status"] == 401
    assert "401" in " ".join(result.failures)


@_needs_browser
def test_screenshot_js_rendered_page_passes(base, tmp_path):
    result = _shot(base, "/js", tmp_path)
    assert result.passed, result.failures
    assert result.evidence["http_status"] == 200


@_needs_browser
def test_screenshot_blank_page_fails(base, tmp_path):
    result = _shot(base, "/blank", tmp_path)
    assert not result.passed
    assert "blank" in " ".join(result.failures)


# -------------------------------------------------------------- baseline

def _make_image(path, color, size="800x600"):
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
         "-f", "lavfi", "-i", f"color=c={color}:s={size}",
         "-vf", "drawbox=x=40:y=40:w=300:h=200:color=white:t=fill",
         "-frames:v", "1", str(path)], check=True)
    return str(path)


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg required")
def test_screenshot_baseline_bounds(tmp_path):
    _make_image(tmp_path / "base.png", "blue")
    _make_image(tmp_path / "same.png", "blue")
    _make_image(tmp_path / "other.png", "red")
    _make_image(tmp_path / "small.png", "blue", size="400x300")

    same = run_check({"type": "screenshot", "path": "same.png",
                      "baseline": "base.png"},
                     base_dir=str(tmp_path),
                     bundle_dir=str(tmp_path / "bundle"))
    assert same.passed, same.failures
    assert same.evidence["baseline_mean_diff"] == 0.0
    assert os.path.isfile(same.evidence["baseline_diff_image"])

    other = run_check({"type": "screenshot", "path": "other.png",
                       "baseline": "base.png", "max_mean_diff": 2.0},
                      base_dir=str(tmp_path))
    assert not other.passed
    assert "differs from baseline" in " ".join(other.failures)
    assert other.evidence["baseline_mean_diff"] > 2.0

    resized = run_check({"type": "screenshot", "path": "small.png",
                         "baseline": "base.png"},
                        base_dir=str(tmp_path))
    assert not resized.passed
    assert "dimensions" in " ".join(resized.failures)

    missing = run_check({"type": "screenshot", "path": "same.png",
                         "baseline": "nope.png"},
                        base_dir=str(tmp_path))
    assert not missing.passed
    assert "baseline image does not exist" in " ".join(missing.failures)


def test_screenshot_new_fields_validated():
    parse_claim({"task": "x", "checks": [
        {"type": "screenshot", "url": "http://localhost:3000/",
         "expect_status": 404, "baseline": "base.png",
         "max_mean_diff": 5}]})
    for check in (
            {"type": "screenshot", "url": "http://x/",
             "expect_status": 99},
            {"type": "screenshot", "path": "s.png",
             "expect_status": 200},
            {"type": "screenshot", "path": "s.png",
             "max_mean_diff": 5},
            {"type": "screenshot", "path": "s.png",
             "baseline": "b.png", "max_mean_diff": 999},
            {"type": "screenshot", "path": "s.png", "baseline": 3}):
        with pytest.raises(ClaimError):
            parse_claim({"task": "x", "checks": [check]})
