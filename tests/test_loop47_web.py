"""Loop cycle 47 (WEB round 3): credential-echo scrubbing beyond the
whole header value (Bearer token part, cookie pair values, Basic
password, userinfo/query secrets, Set-Cookie values, excerpt-boundary
straddle), BOM/meta-charset encoding sniffing (UTF-16 and meta
latin-1 pages faked not_contains passes), conflicting duplicate
Location/Content-Type headers, 304/101 vacuous body assertions,
method case normalization + CONNECT refusal, body_bytes_read
evidence. Local server only; no external network.
"""
import base64
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_check  # noqa: E402

_SEEN = []


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _send(self, code, body=b"", headers=None):
        if isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        for key, value in (headers
                           or [("Content-Type",
                                "text/html; charset=utf-8")]):
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_GET(self):
        self._handle()

    def do_HEAD(self):
        self._handle()

    def _handle(self):
        _SEEN.append((self.command, self.path))
        path = self.path.split("?")[0]
        if path == "/echo-token-only":
            self._send(200, "token is TOPSECRETVALUE ok")
        elif path == "/echo-cookie-val":
            self._send(200, "cookie val COOKIESECRET9 ok")
        elif path == "/echo-pass":
            self._send(200, "pw is hunter2secret ok")
        elif path == "/echo-query":
            self._send(200, "key is QUERYSECRET9 ok")
        elif path == "/echo-encoded":
            self._send(200, "key is QUERY%20SECRET9 ok")
        elif path == "/setcookie-echo":
            self._send(200, "your session SETCOOKIESECRET9",
                       [("Content-Type", "text/html"),
                        ("Set-Cookie",
                         "session=SETCOOKIESECRET9; Path=/; HttpOnly")])
        elif path == "/redir-setcookie":
            self._send(302, b"",
                       [("Location", "/echo-setcookie-val"),
                        ("Set-Cookie",
                         "session=REDIRCOOKIESECRET; Path=/")])
        elif path == "/echo-setcookie-val":
            self._send(200, "session REDIRCOOKIESECRET ok")
        elif path == "/redir-userinfo":
            host = self.headers["Host"]
            self._send(302, b"", [("Location",
                                   f"http://user:REDIRPASSSECRET"
                                   f"@{host}/echo-redir-pass")])
        elif path == "/echo-redir-pass":
            self._send(200, "pw REDIRPASSSECRET ok")
        elif path == "/redir-echo-token-path":
            self._send(302, b"",
                       [("Location", "/landed/TOPSECRETVALUE")])
        elif path.startswith("/landed/"):
            self._send(200, "landed Hello")
        elif path == "/straddle":
            self._send(200, "x" * 1990 + "Bearer TOPSECRETVALUE end")
        elif path == "/utf16bom":
            self._send(200, "Hello FORBIDDEN world".encode("utf-16"),
                       [("Content-Type", "text/html")])
        elif path == "/utf16bom-header-lie":
            self._send(200, "Hello FORBIDDEN world".encode("utf-16"),
                       [("Content-Type",
                         "text/html; charset=utf-8")])
        elif path == "/utf8bom":
            self._send(200, b"\xef\xbb\xbfHello Proof",
                       [("Content-Type", "text/html")])
        elif path == "/meta-latin1":
            self._send(200, b'<html><head><meta charset="iso-8859-1">'
                            b'</head><body>Caf\xe9</body></html>',
                       [("Content-Type", "text/html")])
        elif path == "/meta-http-equiv":
            self._send(200, b'<html><head><meta http-equiv='
                            b'"Content-Type" content="text/html; '
                            b'charset=iso-8859-1"></head>'
                            b'<body>Caf\xe9</body></html>',
                       [("Content-Type", "text/html")])
        elif path == "/header-charset-wins":
            # Header says utf-8, meta says latin-1, body is utf-8:
            # browsers trust the header, so Café must match.
            self._send(200, '<meta charset="iso-8859-1">Café'.encode(),
                       [("Content-Type",
                         "text/html; charset=utf-8")])
        elif path == "/304":
            self._send(304, b"", [("Content-Type", "text/html")])
        elif path == "/204":
            self._send(204, b"", [("Content-Type", "text/html")])
        elif path == "/101":
            self._send(101, b"upgraded",
                       [("Upgrade", "websocket"),
                        ("Connection", "Upgrade")])
        elif path == "/dup-location":
            self._send(302, b"", [("Location", "/target"),
                                  ("Location", "/evil")])
        elif path == "/dup-location-same":
            self._send(302, b"", [("Location", "/target"),
                                  ("Location", "/target")])
        elif path == "/dup-ctype":
            self._send(200, "Café Hello".encode("latin-1"),
                       [("Content-Type",
                         "text/html; charset=utf-8"),
                        ("Content-Type",
                         "text/html; charset=iso-8859-1")])
        elif path == "/dup-ctype-same":
            self._send(200, "Hello",
                       [("Content-Type",
                         "text/html; charset=utf-8"),
                        ("Content-Type",
                         "text/html; charset=utf-8")])
        elif path == "/target":
            self._send(200, "target Hello")
        elif path == "/evil":
            self._send(200, "evil")
        else:
            self._send(200, "Hello")


@pytest.fixture(scope="module")
def base():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def _url(base, path, **kw):
    return run_check({"type": "url", "url": base + path, **kw},
                     base_dir="/tmp")


# ------------------------------------------------ credential echoes --

def test_token_part_echo_scrubbed(base):
    result = _url(base, "/echo-token-only", contains="ok",
                  headers={"Authorization": "Bearer TOPSECRETVALUE"})
    assert result.passed, result.failures
    assert "TOPSECRETVALUE" not in str(result.evidence)
    assert "TOPSECRETVALUE" not in str(result.failures)


def test_cookie_pair_value_echo_scrubbed(base):
    result = _url(base, "/echo-cookie-val", contains="ok",
                  headers={"Cookie": "session=COOKIESECRET9; "
                                     "theme=dark"})
    assert result.passed, result.failures
    assert "COOKIESECRET9" not in str(result.evidence)


def test_basic_password_echo_scrubbed(base):
    basic = base64.b64encode(b"user:hunter2secret").decode()
    result = _url(base, "/echo-pass", contains="ok",
                  headers={"Authorization": f"Basic {basic}"})
    assert result.passed, result.failures
    assert "hunter2secret" not in str(result.evidence)


def test_userinfo_and_query_secret_echoes_scrubbed(base):
    host = base.split("//", 1)[1]
    result = run_check(
        {"type": "url",
         "url": f"http://user:hunter2secret@{host}/echo-pass",
         "contains": "ok"}, base_dir="/tmp")
    assert result.passed, result.failures
    assert "hunter2secret" not in str(result.evidence)
    result = _url(base, "/echo-query?api_key=QUERYSECRET9",
                  contains="ok")
    assert result.passed, result.failures
    assert "QUERYSECRET9" not in str(result.evidence)
    # Percent-encoded form of the secret counts too.
    result = _url(base, "/echo-encoded?api_key=QUERY%20SECRET9",
                  contains="ok")
    assert result.passed, result.failures
    assert "QUERY%20SECRET9" not in str(result.evidence)
    assert "QUERY SECRET9" not in str(result.evidence)


def test_set_cookie_value_echo_scrubbed(base):
    result = _url(base, "/setcookie-echo", contains="your session")
    assert result.passed, result.failures
    assert "SETCOOKIESECRET9" not in str(result.evidence)
    # Cookie set on the redirect, echoed by the landing page.
    result = _url(base, "/redir-setcookie", contains="ok")
    assert result.passed, result.failures
    assert "REDIRCOOKIESECRET" not in str(result.evidence)


def test_redirect_minted_secrets_scrubbed(base):
    result = _url(base, "/redir-userinfo", contains="ok")
    assert result.passed, result.failures
    assert "REDIRPASSSECRET" not in str(result.evidence)
    # Token echoed into the redirect target's path (final_url).
    result = _url(base, "/redir-echo-token-path", contains="landed",
                  headers={"Authorization": "Bearer TOPSECRETVALUE"})
    assert result.passed, result.failures
    assert "TOPSECRETVALUE" not in str(result.evidence)


def test_secret_straddling_excerpt_boundary_scrubbed(base):
    result = _url(base, "/straddle", contains="end",
                  headers={"Authorization": "Bearer TOPSECRETVALUE"})
    assert result.passed, result.failures
    assert "TOPSECRET" not in result.evidence["body_excerpt"]


# ------------------------------------------------ encoding sniffing --

def test_utf16_bom_decoded_like_a_browser(base):
    result = _url(base, "/utf16bom", not_contains="FORBIDDEN")
    assert not result.passed
    assert _url(base, "/utf16bom", contains="FORBIDDEN").passed
    # BOM outranks a lying header charset.
    result = _url(base, "/utf16bom-header-lie",
                  not_contains="FORBIDDEN")
    assert not result.passed


def test_utf8_bom_stripped(base):
    result = _url(base, "/utf8bom", contains="Hello Proof")
    assert result.passed, result.failures
    assert result.evidence["body_excerpt"].startswith("Hello")


def test_meta_charset_prescanned(base):
    for path in ("/meta-latin1", "/meta-http-equiv"):
        result = _url(base, path, not_contains="Café")
        assert not result.passed, path
        assert _url(base, path, contains="Café").passed, path
    # Header charset still wins over meta.
    result = _url(base, "/header-charset-wins", contains="Café")
    assert result.passed, result.failures


# ------------------------------------------- duplicate header games --

def test_conflicting_location_headers_fail_closed(base):
    followed = _url(base, "/dup-location", contains="Hello")
    assert not followed.passed
    assert "conflicting Location" in " ".join(followed.failures)
    asserted = _url(base, "/dup-location", expect_status=302,
                    follow_redirects=False)
    assert not asserted.passed
    assert "conflicting Location" in " ".join(asserted.failures)
    # Identical duplicates are unambiguous and still work.
    same = _url(base, "/dup-location-same", contains="Hello")
    assert same.passed, same.failures


def test_conflicting_content_type_headers_fail_closed(base):
    result = _url(base, "/dup-ctype", not_contains="Café")
    assert not result.passed
    assert "conflicting Content-Type" in " ".join(result.failures)
    same = _url(base, "/dup-ctype-same", contains="Hello")
    assert same.passed, same.failures


# ------------------------------------------------- status / method --

def test_304_and_101_body_assertions_cannot_pass_vacuously(base):
    for path, status in (("/304", 304), ("/101", 101)):
        for kw in ({"contains": "FORBIDDEN"},
                   {"not_contains": "FORBIDDEN"}):
            result = _url(base, path, expect_status=status, **kw)
            assert not result.passed, (path, kw)
            assert "no body to verify" in " ".join(result.failures)
        # Status-only claims on them stay honest.
        assert _url(base, path, expect_status=status).passed


def test_204_not_contains_is_honest(base):
    # 204 is genuinely empty (unlike 304's unknown cached copy).
    assert _url(base, "/204", expect_status=204,
                not_contains="FORBIDDEN").passed
    assert not _url(base, "/204", expect_status=204,
                    contains="Hello").passed


def test_method_case_normalized_and_connect_refused(base):
    _SEEN.clear()
    result = _url(base, "/target", method="head", expect_status=200)
    assert result.passed, result.failures
    assert _SEEN[-1][0] == "HEAD"
    assert result.evidence["method"] == "HEAD"
    assert _url(base, "/target", method="get",
                contains="Hello").passed
    assert _SEEN[-1][0] == "GET"
    _SEEN.clear()
    result = _url(base, "/target", method="CONNECT")
    assert not result.passed
    assert "CONNECT" in " ".join(result.failures)
    assert _SEEN == []  # refused before any request was sent


def test_fragment_never_sent_and_bytes_evidence(base):
    _SEEN.clear()
    result = _url(base, "/target#fragsecret", contains="Hello")
    assert result.passed, result.failures
    assert _SEEN[-1][1] == "/target"
    assert result.evidence["body_bytes_read"] == len("target Hello")
    assert result.evidence["duration_seconds"] >= 0
