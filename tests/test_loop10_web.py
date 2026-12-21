"""Loop cycle 10 (WEB round 2): redirect credential leak, URL
userinfo, screenshot probe 3xx / file:// edges, gzip stream
integrity, header/URL validation, capture argument guards.
"""
import base64
import gzip
import os
import random
import shutil
import struct
import sys
import threading
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import screenshot as screenshot_mod  # noqa: E402
from showproof.checks import run_check  # noqa: E402
from showproof.claim import ClaimError, parse_claim  # noqa: E402

random.seed(10)
_PAYLOAD = (b"Hello Proof needle "
            + bytes(random.randrange(256) for _ in range(5000))
            + b"TAIL_FORBIDDEN")
_GZIP_FULL = gzip.compress(_PAYLOAD)
_BASIC = "Basic " + base64.b64encode(b"user:PASSWD").decode()
_SEEN = []


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _send(self, code, body=b"", extra=None):
        if isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        _SEEN.append((self.path, dict(self.headers)))
        path = self.path
        if path == "/":
            self._send(200, "Hello Proof")
        elif path == "/auth":
            if self.headers.get("Authorization") == _BASIC:
                self._send(200, "Hello Proof authed")
            else:
                self._send(401, "login")
        elif path == "/redir-same":
            self._send(302, b"", {"Location": "/target"})
        elif path == "/redir-other":
            self._send(302, b"", {"Location": OTHER + "/target"})
        elif path == "/redir-userinfo":
            self._send(302, b"", {"Location":
                                  OTHER.replace("http://",
                                                "http://user:PASSWD@")
                                  + "/auth"})
        elif path == "/target":
            self._send(200, "target page")
        elif path == "/redir-nolocation":
            self._send(302, "<h1>styled redirect</h1>")
        elif path == "/redir-loop":
            self._send(302, b"", {"Location": "/redir-loop"})
        elif path == "/gzip-trunc":
            self._send(200, _GZIP_FULL[:int(len(_GZIP_FULL) * 0.9)],
                       {"Content-Encoding": "gzip"})
        elif path == "/gzip-multi":
            self._send(200, gzip.compress(b"first ")
                       + gzip.compress(b"second NEEDLE2"),
                       {"Content-Encoding": "gzip"})
        elif path == "/gzip-trailing":
            self._send(200, gzip.compress(b"Hello Proof") + b"GARBAGE",
                       {"Content-Encoding": "gzip"})
        elif path == "/deflate-trailing":
            self._send(200, zlib.compress(b"Hello Proof") + b"GARBAGE",
                       {"Content-Encoding": "deflate"})
        elif path == "/gzip-empty":
            self._send(200, b"", {"Content-Encoding": "gzip"})
        elif path == "/nocontent-gzip":
            self._send(204, b"", {"Content-Encoding": "gzip"})
        else:
            self._send(404, "gone")


def _serve():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


@pytest.fixture(scope="module")
def base():
    global OTHER
    other_server, OTHER = _serve()
    server, url = _serve()
    yield url
    server.shutdown()
    other_server.shutdown()


def _url(base, path, **kw):
    return run_check({"type": "url", "url": base + path, **kw},
                     base_dir="/tmp")


def _seen(path):
    return [h for p, h in _SEEN if p == path][-1]


# ------------------------------------------------------- redirect leak

def test_cross_origin_redirect_strips_sensitive_headers(base):
    _SEEN.clear()
    result = _url(base, "/redir-other", contains="target",
                  headers={"Authorization": "Bearer SECRET",
                            "Cookie": "s=SECRET",
                            "X-Api-Key": "SECRET",
                            "X-Session-Id": "SECRET",
                            "X-Custom": "kept"})
    assert result.passed, result.failures
    sent = _seen("/target")
    for name in ("Authorization", "Cookie", "X-Api-Key",
                 "X-Session-Id"):
        assert name not in sent, (name, sent)
    assert sent.get("X-Custom") == "kept"


def test_same_origin_redirect_keeps_auth(base):
    _SEEN.clear()
    result = _url(base, "/redir-same", contains="target",
                  headers={"Authorization": "Bearer SECRET"})
    assert result.passed, result.failures
    assert _seen("/target").get("Authorization") == "Bearer SECRET"


# ------------------------------------------------------------ userinfo

def test_url_userinfo_becomes_basic_auth_and_is_redacted(base):
    url = base.replace("http://", "http://user:PASSWD@") + "/auth"
    result = run_check({"type": "url", "url": url,
                        "contains": "authed"}, base_dir="/tmp")
    assert result.passed, result.failures
    assert result.evidence["redirected"] is False
    assert "PASSWD" not in str(result.evidence)
    assert "PASSWD" not in result.name
    assert "***@" in result.evidence["url"]


def test_redirect_to_userinfo_authenticates_and_redacts(base):
    result = _url(base, "/redir-userinfo", contains="authed")
    assert result.passed, result.failures
    assert "PASSWD" not in str(result.evidence)
    raw = _url(base, "/redir-userinfo", follow_redirects=False,
               expect_status=302)
    assert raw.passed, raw.failures
    assert "PASSWD" not in raw.evidence["location"]


# --------------------------------------------------- gzip integrity

def test_truncated_gzip_is_decode_error_not_partial_body(base):
    # The needle is in the decodable prefix; the stream still ends
    # early, so neither contains nor not_contains may judge it.
    for kw in ({"contains": "needle"},
               {"not_contains": "TAIL_FORBIDDEN"}):
        result = _url(base, "/gzip-trunc", **kw)
        assert not result.passed, kw
        assert "stream ends early" in " ".join(result.failures)


def test_multi_member_gzip_fully_decoded(base):
    result = _url(base, "/gzip-multi", contains="NEEDLE2")
    assert result.passed, result.failures


def test_trailing_garbage_and_empty_gzip_fail(base):
    for path in ("/gzip-trailing", "/deflate-trailing",
                 "/gzip-empty"):
        result = _url(base, path, contains="Hello Proof")
        assert not result.passed, path
        assert "could not decode" in " ".join(result.failures), path


def test_empty_gzip_ok_for_head_and_204(base):
    head = _url(base, "/gzip-empty", method="HEAD", expect_status=200)
    assert head.passed, head.failures
    nocontent = _url(base, "/nocontent-gzip", expect_status=204)
    assert nocontent.passed, nocontent.failures


# --------------------------------------------------------- screenshot

def _write_checkerboard_png(path, width=1280, height=800):
    # Sized to the claimed viewport (default 1280x800): a capture
    # whose pixels are not the claimed viewport FAILS (loop16),
    # and real Chromium honours --window-size, so the stand-in
    # must too. Blocky 64px squares keep it cheap to build.
    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data)
                              & 0xFFFFFFFF))
    # UI-like layout (header/sidebar/cards), not a checkerboard:
    # a test pattern FAILs not_blank.
    def row(y):
        pixels = []
        for x in range(width):
            if y < 64:
                colour = (30, 34, 60)
            elif x < 220:
                colour = (45, 50, 80)
            elif (x // 300 + y // 220) % 2:
                colour = (200, 30, 30)
            else:
                colour = (240, 240, 245)
            pixels.append(bytes(colour))
        return b"\x00" + b"".join(pixels)
    raw = b"".join(row(y) for y in range(height))
    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height,
                                        8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(raw))
           + chunk(b"IEND", b""))
    with open(path, "wb") as fh:
        fh.write(png)


@pytest.fixture
def fake_capture(monkeypatch):
    captured = {}

    def _capture(url, path, **kw):
        captured["url"] = url
        width, height = kw.get("width", 1280), kw.get("height", 800)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        _write_checkerboard_png(path, width, height)
        return {"ok": True, "browser": "fake",
                "viewport": {"width": width, "height": height}}

    monkeypatch.setattr(screenshot_mod, "capture_url", _capture)
    return captured


_needs_ffmpeg = pytest.mark.skipif(
    not shutil.which("ffmpeg"),
    reason="ffmpeg required for not-blank verdict")


@_needs_ffmpeg
@pytest.mark.parametrize("path", ["/redir-nolocation", "/redir-loop"])
def test_screenshot_final_3xx_fails(base, tmp_path, fake_capture,
                                   path):
    result = run_check({"type": "screenshot", "url": base + path},
                       base_dir=str(tmp_path),
                       bundle_dir=str(tmp_path / "bundle"))
    assert not result.passed
    assert result.evidence["http_status"] == 302
    assert "never followed" in " ".join(result.failures)
    claimed = run_check({"type": "screenshot", "url": base + path,
                         "expect_status": 302},
                        base_dir=str(tmp_path),
                        bundle_dir=str(tmp_path / "bundle"))
    assert claimed.passed, claimed.failures


@_needs_ffmpeg
def test_screenshot_userinfo_probe_auths_and_evidence_redacted(
        base, tmp_path, fake_capture):
    url = base.replace("http://", "http://user:PASSWD@") + "/auth"
    result = run_check({"type": "screenshot", "url": url},
                       base_dir=str(tmp_path),
                       bundle_dir=str(tmp_path / "bundle"))
    assert result.passed, result.failures
    assert result.evidence["http_status"] == 200
    assert "PASSWD" not in str(result.evidence)
    assert "PASSWD" not in result.name
    # The capture itself still gets the credentialed URL.
    assert "PASSWD" in fake_capture["url"]


@_needs_ffmpeg
def test_screenshot_missing_file_url_fails(tmp_path, fake_capture):
    missing = tmp_path / "nope.html"
    result = run_check(
        {"type": "screenshot", "url": f"file://{missing}"},
        base_dir=str(tmp_path), bundle_dir=str(tmp_path / "bundle"))
    assert not result.passed
    assert result.evidence["file_exists"] is False
    assert "does not exist" in " ".join(result.failures)

    page = tmp_path / "page.html"
    page.write_text("<h1>hi</h1>")
    ok = run_check({"type": "screenshot", "url": f"file://{page}"},
                   base_dir=str(tmp_path),
                   bundle_dir=str(tmp_path / "bundle"))
    assert ok.passed, ok.failures
    assert ok.evidence["file_exists"] is True


@_needs_ffmpeg
def test_screenshot_expect_status_on_file_url_fails(
        tmp_path, fake_capture):
    page = tmp_path / "page.html"
    page.write_text("<h1>hi</h1>")
    result = run_check(
        {"type": "screenshot", "url": f"file://{page}",
         "expect_status": 200},
        base_dir=str(tmp_path), bundle_dir=str(tmp_path / "bundle"))
    assert not result.passed
    assert "cannot be verified" in " ".join(result.failures)


def test_screenshot_scheme_only_url_rejected(tmp_path):
    for url in ("http:evil.example/x", "https:evil.example/x",
                "data:text/html,hi"):
        result = run_check({"type": "screenshot", "url": url},
                           base_dir=str(tmp_path))
        assert not result.passed, url
        assert "must start with" in " ".join(result.failures)
        with pytest.raises(ClaimError):
            parse_claim({"task": "x", "checks": [
                {"type": "screenshot", "url": url}]})


@_needs_ffmpeg
def test_screenshot_relative_file_url_resolves_against_claim(
        tmp_path, fake_capture):
    # file:page.html is the include-rebasing form; at top level it
    # means the claim dir's page, never the process cwd's.
    (tmp_path / "page.html").write_text("<h1>hi</h1>")
    result = run_check({"type": "screenshot", "url": "file:page.html"},
                       base_dir=str(tmp_path),
                       bundle_dir=str(tmp_path / "bundle"))
    assert result.passed, result.failures
    assert fake_capture["url"] == f"file://{tmp_path}/page.html"
    missing = run_check(
        {"type": "screenshot", "url": "file:etc/passwd"},
        base_dir=str(tmp_path), bundle_dir=str(tmp_path / "bundle"))
    assert not missing.passed
    assert "does not exist" in " ".join(missing.failures)


def test_capture_url_argument_guards(tmp_path):
    out = str(tmp_path / "out.png")
    for url, kw in (("http:evil", {}),
                    ("file:///tmp/x.html", {"width": 0}),
                    ("file:///tmp/x.html", {"width": "x"}),
                    ("file:///tmp/x.html", {"width": True}),
                    ("file:///tmp/x.html", {"width": 10 ** 9}),
                    ("file:///tmp/x.html", {"wait_ms": -1}),
                    ("file:///tmp/x.html", {"wait_ms": 10 ** 9}),
                    ("file:///tmp/x.html", {"timeout": 0}),
                    ("file:///tmp/x.html",
                     {"timeout": float("nan")}),
                    ("file:///tmp/x.html",
                     {"timeout": float("inf")})):
        result = screenshot_mod.capture_url(url, out, **kw)
        assert result["ok"] is False, (url, kw, result)
        assert result["error"]


# --------------------------------------------------------- validation

def test_url_and_header_validation():
    bad = [
        {"type": "url", "url": "http://"},
        {"type": "url", "url": "http://exa mple.com/"},
        {"type": "url", "url": "http://x/\nInjected: 1"},
        {"type": "url", "url": "http://x:99999/"},
        {"type": "url", "url": "http://x/",
         "headers": {"Bad Header": "v"}},
        {"type": "url", "url": "http://x/", "headers": {"": "v"}},
        {"type": "url", "url": "http://x/",
         "headers": {"X": "a\x00b"}},
        {"type": "url", "url": "http://x/",
         "headers": {"X-Key": "1", "x-key": "2"}},
        {"type": "url", "url": "http://x/",
         "headers": {"Content-Length": "5"}},
        {"type": "url", "url": "http://x/",
         "headers": {"Transfer-Encoding": "chunked"}},
        {"type": "screenshot", "url": "file://evilhost/share/x.html"},
        {"type": "screenshot", "url": "http://x/",
         "viewport_width": 100000},
        {"type": "screenshot", "url": "http://x/",
         "wait_ms": 10 ** 9},
        {"type": "screenshot", "url": "file:///tmp/x.html",
         "expect_status": 200},
    ]
    for check in bad:
        with pytest.raises(ClaimError):
            parse_claim({"task": "x", "checks": [check]})
    # Controls: userinfo and ordinary headers stay valid.
    parse_claim({"task": "x", "checks": [
        {"type": "url", "url": "http://user:pass@x:8080/",
         "headers": {"Authorization": "Bearer t", "X-Key": "v"}}]})
    parse_claim({"task": "x", "checks": [
        {"type": "screenshot", "url": "file:///tmp/x.html",
         "viewport_width": 16384, "wait_ms": 600000}]})
    # explain output must not leak URL passwords either.
    from showproof.explain import explain_claim
    claim = parse_claim({"task": "x", "checks": [
        {"type": "url", "url": "http://user:PASSWD@x/",
         "contains": "hi"}]})
    assert "PASSWD" not in str(explain_claim(claim))
