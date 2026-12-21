"""Loop cycle 28 (WEB round 3): redirect chains/loops/downgrade,
cookie flows, duplicate/conflicting framing headers, incomplete
bodies, encoding stacks, dangerous charsets, credential redaction
in query/fragment/echoed bodies, unicode URLs, header-drip
deadline, 103 Early Hints, TLS errors, probe total deadline.
"""
import gzip
import os
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import checks as checks_mod  # noqa: E402
from showproof.checks import run_check  # noqa: E402
from showproof.claim import ClaimError, parse_claim  # noqa: E402

_SEEN = []
_CAP = 512 * 1024


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _send(self, code, body=b"", extra=None, raw_headers=None):
        if isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        if raw_headers:
            for key, value in raw_headers:
                self.send_header(key, value)
        else:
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
        _SEEN.append((self.command, self.path, dict(self.headers)))
        path = self.path.split("?")[0]
        if path == "/target":
            self._send(200, "target Hello")
        elif path == "/rel-redir":
            self._send(302, b"", {"Location": "target"})
        elif path == "/proto-rel":
            self._send(302, b"",
                       {"Location": OTHER.replace("http:", "")
                        + "/target"})
        elif path == "/loop":
            self._send(302, b"", {"Location": "/loop"})
        elif path.startswith("/hop"):
            n = int(path[4:])
            if n < 15:
                self._send(302, b"", {"Location": f"/hop{n + 1}"})
            else:
                self._send(200, "landed")
        elif path == "/redir-file":
            self._send(302, b"", {"Location": "file:///etc/passwd"})
        elif path == "/redir-ftp":
            self._send(302, b"", {"Location": "ftp://127.0.0.1/x"})
        elif path == "/redir-backslash":
            self._send(302, b"",
                       {"Location": "/\\" + OTHER.split("//")[1]
                        + "/target"})
        elif path == "/head-redir":
            self._send(302, b"", {"Location": "/target"})
        elif path == "/redir307":
            self._send(307, b"", {"Location": "/target"})
        elif path == "/host-redir":
            self._send(302, b"", {"Location": "/echo-headers"})
        elif path == "/echo-headers":
            self._send(200, "headers: " + str(dict(self.headers)))
        elif path == "/echo-auth":
            self._send(200, "you sent "
                       + str(self.headers.get("Authorization")))
        elif path == "/cookie-set":
            self._send(302, b"", {"Location": "/cookie-check",
                                  "Set-Cookie": "session=abc123; "
                                                "Path=/"})
        elif path == "/cookie-cross":
            self._send(302, b"",
                       {"Location": OTHER.replace("127.0.0.1",
                                                  "localhost")
                        + "/cookie-check",
                        "Set-Cookie": "session=abc123; Path=/"})
        elif path == "/cookie-check":
            ok = "session=abc123" in \
                (self.headers.get("Cookie") or "")
            self._send(200, "cookie ok" if ok else "no cookie")
        elif path == "/redir-secret":
            self._send(302, b"",
                       {"Location": "/target?api_key=SECRET&x=1"})
        elif path == "/redir-fragment":
            self._send(302, b"",
                       {"Location": "/target#Hello%20Proof"})
        elif path == "/redir-localhost-echo":
            self._send(302, b"",
                       {"Location": OTHER.replace("127.0.0.1",
                                                  "localhost")
                        + "/echo-headers"})
        elif path == "/cookie-rotate":
            self._send(302, b"", {"Location": "/echo-headers",
                                  "Set-Cookie": "session=new; Path=/"})
        elif path == "/double-gzip-headers":
            body = gzip.compress(gzip.compress(b"Hello FORBIDDEN"))
            self._send(200, body, raw_headers=[
                ("Content-Type", "text/html"),
                ("Content-Length", str(len(body))),
                ("Content-Encoding", "gzip"),
                ("Content-Encoding", "gzip")])
        elif path == "/nested-gzip":
            body = b"Hello nested"
            for _ in range(30):
                body = gzip.compress(body)
            self._send(200, body, raw_headers=[
                ("Content-Type", "text/html"),
                ("Content-Length", str(len(body))),
                ("Content-Encoding", ",".join(["gzip"] * 30))])
        elif path == "/br":
            self._send(200, b"\x1b\x00garbage",
                       {"Content-Encoding": "br"})
        elif path == "/utf7":
            body = "Caf+AOk- ferm+AOk-".encode()
            self._send(200, body, raw_headers=[
                ("Content-Type", "text/html; charset=utf-7"),
                ("Content-Length", str(len(body)))])
        elif path == "/uescape":
            body = rb"Hello\x20Proof"
            self._send(200, body, raw_headers=[
                ("Content-Type", "text/html; charset=unicode_escape"),
                ("Content-Length", str(len(body)))])
        elif path == "/comment-needle":
            self._send(200, "<html><!-- Hello Proof -->"
                            "<body>error page</body></html>")
        elif path == "/json":
            body = b'{"ok": true, "n": 1}'
            self._send(200, body, raw_headers=[
                ("Content-Type", "application/json"),
                ("Content-Length", str(len(body)))])
        elif path == "/exact-cap":
            body = b"x" * (_CAP - 5) + b"Hello"
            self._send(200, body)
        elif path.startswith("/probe-hop"):
            n = int(path[len("/probe-hop"):])
            time.sleep(0.4)
            if n < 5:
                self._send(302, b"",
                           {"Location": f"/probe-hop{n + 1}"})
            else:
                self._send(200, "landed")
        elif path.startswith("/caf"):
            self._send(200, "unicode path Hello")
        else:
            self._send(404, "gone")


def _serve(handler=_Handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever,
                     daemon=True).start()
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
    return [(c, h) for c, p, h in _SEEN if p.split("?")[0] == path]


# ------------------------------------------------------------- redirects

def test_relative_and_protocol_relative_redirects(base):
    rel = _url(base, "/rel-redir", contains="target")
    assert rel.passed, rel.failures
    assert rel.evidence["redirect_chain"][0]["status"] == 302
    assert rel.evidence["final_url"] == base + "/target"
    _SEEN.clear()
    proto = _url(base, "/proto-rel", contains="target",
                 headers={"AuthToken": "SECRET",
                          "AccessToken": "SECRET",
                          "SessionId": "SECRET",
                          "Private-Key": "SECRET",
                          "X-Custom": "kept"})
    assert proto.passed, proto.failures
    sent = _seen("/target")[-1][1]
    for name in ("Authtoken", "Accesstoken", "Sessionid",
                 "Private-Key"):
        assert name not in sent, (name, sent)
    assert sent.get("X-Custom") == "kept"


def test_loop_and_hop_overflow_cannot_pass_as_302(base):
    for path in ("/loop", "/hop0"):
        result = _url(base, path, expect_status=302)
        assert not result.passed, path
        assert "redirect loop or too many redirects" in \
            " ".join(result.failures)
        assert result.evidence["redirect_chain"]
    # Asserting the redirect itself still works unfollowed.
    raw = _url(base, "/loop", follow_redirects=False,
               expect_status=302)
    assert raw.passed, raw.failures


def test_redirect_to_non_http_cannot_pass_as_302(base):
    for path in ("/redir-file", "/redir-ftp"):
        result = _url(base, path, expect_status=302)
        assert not result.passed, path
    result = _url(base, "/redir-file", expect_status=302)
    assert "non-http(s)" in " ".join(result.failures)


def test_backslash_redirect_refused(base):
    result = _url(base, "/redir-backslash", contains="target")
    assert not result.passed
    assert "backslash" in " ".join(result.failures)


def test_head_and_307_redirects_preserve_method(base):
    _SEEN.clear()
    result = _url(base, "/head-redir", method="HEAD",
                  expect_status=200)
    assert result.passed, result.failures
    assert [c for c, _ in _seen("/target")] == ["HEAD"]
    _SEEN.clear()
    result = _url(base, "/redir307", method="HEAD",
                  expect_status=200)
    assert result.passed, result.failures
    assert [c for c, _ in _seen("/target")] == ["HEAD"]


def test_host_header_not_copied_across_redirect(base):
    result = _url(base, "/host-redir", contains="headers:",
                  headers={"Host": "custom.example"})
    assert result.passed, result.failures
    sent = _seen("/echo-headers")[-1][1]
    assert sent.get("Host") != "custom.example"
    assert sent.get("Host", "").startswith("127.0.0.1")


# ---------------------------------------------------------------- cookies

def test_cookie_set_on_redirect_is_sent_to_target(base):
    result = _url(base, "/cookie-set", contains="cookie ok")
    assert result.passed, result.failures
    assert "abc123" not in str(result.evidence)


def test_cookie_not_sent_to_other_host(base):
    result = _url(base, "/cookie-cross", contains="no cookie")
    assert result.passed, result.failures


def test_manual_cookie_not_sent_cross_origin(base):
    result = _url(base, "/redir-localhost-echo",
                  contains="headers:",
                  headers={"Cookie": "session=SECRET"})
    assert result.passed, result.failures
    sent = _seen("/echo-headers")[-1][1]
    assert "Cookie" not in sent


def test_redirect_query_secret_and_fragment_needle(base):
    result = _url(base, "/redir-secret", contains="target")
    assert result.passed, result.failures
    assert "SECRET" not in str(result.evidence)
    frag = _url(base, "/redir-fragment", contains="Hello Proof")
    assert not frag.passed  # fragment is not body content


def test_manual_cookie_merges_and_jar_value_wins(base):
    result = _url(base, "/cookie-rotate", contains="session=new",
                  headers={"Cookie": "session=old; theme=dark"})
    assert result.passed, result.failures
    sent = _seen("/echo-headers")[-1][1].get("Cookie", "")
    assert "theme=dark" in sent
    assert "session=old" not in sent


# ------------------------------------------------------- body / framing

def test_double_content_encoding_headers_fully_decoded(base):
    forbidden = _url(base, "/double-gzip-headers",
                     not_contains="FORBIDDEN")
    assert not forbidden.passed
    assert "contains forbidden" in " ".join(forbidden.failures)
    ok = _url(base, "/double-gzip-headers", contains="Hello")
    assert ok.passed, ok.failures
    assert ok.evidence["content_encoding"] == "gzip, gzip"


def test_encoding_stack_and_brotli_fail_closed(base):
    nested = _url(base, "/nested-gzip", contains="Hello nested")
    assert not nested.passed
    assert "stacks 30 encodings" in " ".join(nested.failures)
    br = _url(base, "/br", not_contains="Hello")
    assert not br.passed
    assert "unsupported Content-Encoding 'br'" in \
        " ".join(br.failures)


def test_dangerous_charsets_do_not_transform_body(base):
    utf7 = _url(base, "/utf7", contains="Café")
    assert not utf7.passed
    uescape = _url(base, "/uescape", contains="Hello Proof")
    assert not uescape.passed
    assert "Hello\\x20Proof" in uescape.evidence["body_excerpt"]


def test_exact_cap_body_not_truncated(base):
    result = _url(base, "/exact-cap", contains="Hello",
                  not_contains="FORBIDDEN")
    assert result.passed, result.failures
    assert "body_truncated" not in result.evidence


def test_contains_is_raw_body_and_json_substring(base):
    # Documented semantics, pinned: contains searches the raw body,
    # so a needle in an HTML comment counts; it is not visible-text
    # proof. JSON has no field assertions on url checks either.
    assert _url(base, "/comment-needle",
                contains="Hello Proof").passed
    result = _url(base, "/json", contains='"ok": true')
    assert result.passed, result.failures
    assert result.evidence["content_type"] == "application/json"


# ------------------------------------------------------------- raw socket

def _raw_server(response_fn):
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(5)
    port = srv.getsockname()[1]

    def handle(conn):
        try:
            data = b""
            while b"\r\n\r\n" not in data:
                chunk = conn.recv(4096)
                if not chunk:
                    break
                data += chunk
            path = data.split(b" ")[1].decode() if b" " in data \
                else "/"
            response_fn(conn, path)
        except OSError:
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def loop():
        while True:
            try:
                conn, _ = srv.accept()
            except OSError:
                return
            threading.Thread(target=handle, args=(conn,),
                             daemon=True).start()

    threading.Thread(target=loop, daemon=True).start()
    return srv, f"http://127.0.0.1:{port}"


def _raw_response(conn, path):
    if path == "/short-cl":
        conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\n"
                     b"Content-Length: 100\r\n\r\nHello FORBIDDEN")
    elif path == "/dup-cl-conflict":
        body = b"Hello FORBIDDEN world"
        conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\n"
                     b"Content-Length: " + str(len(body)).encode()
                     + b"\r\n\r\n" + body)
    elif path == "/dup-cl-same":
        conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 11\r\n"
                     b"Content-Length: 11\r\n\r\nHello world")
    elif path == "/invalid-cl":
        conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: soon\r\n"
                     b"\r\nHello world")
    elif path == "/te-gzip":
        conn.sendall(b"HTTP/1.1 200 OK\r\n"
                     b"Transfer-Encoding: gzip\r\n"
                     b"Content-Length: 5\r\n\r\nHello")
    elif path == "/103":
        conn.sendall(b"HTTP/1.1 103 Early Hints\r\n"
                     b"Link: </x>; rel=preload\r\n\r\n"
                     b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\n"
                     b"Content-Length: 11\r\n\r\nHello world")
    elif path == "/header-drip":
        conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\n")
        for i in range(40):
            time.sleep(0.2)
            conn.sendall(b"X-Drip-%d: y\r\n" % i)
        conn.sendall(b"Content-Length: 5\r\n\r\nHello")
    elif path == "/status999":
        conn.sendall(b"HTTP/1.1 999 Weird\r\nContent-Length: 5\r\n"
                     b"\r\nHello")
    else:
        conn.sendall(b"HTTP/1.1 404 NF\r\nContent-Length: 4\r\n"
                     b"\r\nnope")


@pytest.fixture(scope="module")
def raw_base():
    srv, url = _raw_server(_raw_response)
    yield url
    srv.close()


def test_incomplete_and_conflicting_framing_fail(raw_base):
    for path, kw in (("/short-cl", {"contains": "Hello"}),
                     ("/short-cl", {"not_contains": "TAIL"}),
                     ("/dup-cl-conflict",
                      {"not_contains": "FORBIDDEN"}),
                     ("/invalid-cl", {"contains": "Hello"}),
                     ("/te-gzip", {"not_contains": "FORBIDDEN"})):
        result = _url(raw_base, path, **kw)
        assert not result.passed, (path, kw, result.evidence)
        assert "cannot be verified" in " ".join(result.failures), \
            (path, result.failures)
    same = _url(raw_base, "/dup-cl-same", contains="Hello")
    assert same.passed, same.failures


def test_103_early_hints_skipped(raw_base):
    result = _url(raw_base, "/103", contains="Hello")
    assert result.passed, result.failures
    assert result.evidence["status"] == 200


def test_status_999_and_expect_type(raw_base):
    result = _url(raw_base, "/status999", contains="Hello")
    assert not result.passed
    assert result.evidence["status"] == 999
    typed = _url(raw_base, "/103", expect_status="200")
    assert not typed.passed


def test_header_drip_deadline_kills_fetch_thread(raw_base):
    started = time.monotonic()
    result = _url(raw_base, "/header-drip", timeout=1,
                  contains="Hello")
    assert not result.passed
    assert time.monotonic() - started < 2.5
    assert "total deadline" in " ".join(result.failures)
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline and any(
            t.name == "showproof-url" and t.is_alive()
            for t in threading.enumerate()):
        time.sleep(0.05)
    assert not any(t.name == "showproof-url" and t.is_alive()
                   for t in threading.enumerate())


# ------------------------------------------------- redaction / unicode

def test_query_and_fragment_secrets_redacted(base):
    result = run_check(
        {"type": "url",
         "url": base + "/target?api_key=SECRET&x=1"
                       "#access_token=SECRET2",
         "contains": "target"}, base_dir="/tmp")
    assert result.passed, result.failures
    for text in (str(result.evidence), result.name):
        assert "SECRET" not in text
    assert "x=1" in result.evidence["url"]


def test_echoed_credentials_scrubbed_from_excerpt(base):
    result = _url(base, "/echo-auth", contains="you sent",
                  headers={"Authorization": "Bearer TOPSECRET"})
    assert result.passed, result.failures
    assert "TOPSECRET" not in str(result.evidence)


def test_unicode_path_fetched_and_host_normalized(base):
    result = run_check({"type": "url", "url": base + "/café",
                        "contains": "Hello"}, base_dir="/tmp")
    assert result.passed, result.failures
    assert checks_mod._normalize_web_url(
        "http://münchen.de/café?x=ü") == \
        "http://xn--mnchen-3ya.de/caf%C3%A9?x=%C3%BC"
    assert checks_mod._origin("http://münchen.de/") == \
        checks_mod._origin("http://xn--mnchen-3ya.de:80/")
    assert checks_mod._origin("http://h.example/") == \
        checks_mod._origin("http://h.example:80/")
    assert checks_mod._origin("https://h.example/") != \
        checks_mod._origin("http://h.example/")


def test_url_validation_port_zero_backslash_secret(base):
    for url in ("http://127.0.0.1:0/", "http://h/\\evil",
                "http://h\\@evil/"):
        with pytest.raises(ClaimError):
            parse_claim({"task": "x", "checks": [
                {"type": "url", "url": url}]})
    with pytest.raises(ClaimError) as excinfo:
        parse_claim({"task": "x", "checks": [
            {"type": "url",
             "url": "http://h:0/?api_key=SECRET"}]})
    assert "SECRET" not in str(excinfo.value)
    direct = run_check({"type": "url",
                        "url": "http://127.0.0.1:0/"},
                       base_dir="/tmp")
    assert not direct.passed


# ------------------------------------------------------- errors / probe

def test_connection_refused_is_failure_not_status():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    result = run_check({"type": "url",
                        "url": f"http://127.0.0.1:{port}/"},
                       base_dir="/tmp")
    assert not result.passed
    assert "request failed" in " ".join(result.failures)
    assert "status" not in result.evidence


def test_probe_total_deadline_over_redirect_chain(base):
    started = time.monotonic()
    status, final = checks_mod._probe_http_status(
        base + "/probe-hop0", timeout=1)
    assert status is None
    assert "timed out" in final
    assert time.monotonic() - started < 2.5


# ------------------------------------------------------------------- TLS

@pytest.fixture(scope="module")
def https_base(base, tmp_path_factory):
    if not shutil.which("openssl"):
        pytest.skip("openssl required for TLS fixture")
    tmp = tmp_path_factory.mktemp("tls")
    cert, key = str(tmp / "cert.pem"), str(tmp / "key.pem")
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048",
         "-keyout", key, "-out", cert, "-days", "1", "-nodes",
         "-subj", "/CN=127.0.0.1",
         "-addext", "subjectAltName=IP:127.0.0.1"],
        check=True, capture_output=True)

    class _TLSHandler(_Handler):
        def do_GET(self):
            _SEEN.append((self.command, self.path,
                          dict(self.headers)))
            if self.path == "/downgrade":
                self._send(302, b"",
                           {"Location": base + "/target"})
            else:
                self._send(200, "secure Hello")

    server, url = _serve(_TLSHandler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    server.socket = context.wrap_socket(server.socket,
                                        server_side=True)
    yield url.replace("http://", "https://")
    server.shutdown()


def test_self_signed_tls_error_is_failure(https_base):
    result = run_check({"type": "url", "url": https_base + "/",
                        "contains": "secure"}, base_dir="/tmp")
    assert not result.passed
    assert "request failed" in " ".join(result.failures)
    assert "status" not in result.evidence


def test_https_downgrade_redirect_fails(https_base, monkeypatch):
    # Trust the fixture cert by swapping the default context
    # factory http.client uses for the handler's context.
    monkeypatch.setattr(ssl, "_create_default_https_context",
                        ssl._create_unverified_context)
    ok = run_check({"type": "url", "url": https_base + "/",
                    "contains": "secure"}, base_dir="/tmp")
    assert ok.passed, ok.failures
    _SEEN.clear()
    result = run_check(
        {"type": "url", "url": https_base + "/downgrade",
         "contains": "target",
         "headers": {"Authorization": "Bearer SECRET"}},
        base_dir="/tmp")
    assert not result.passed
    assert result.evidence["https_downgrade"] is True
    assert "redirected down to http" in " ".join(result.failures)
    assert result.evidence["redirect_chain"][0]["from"] \
        .startswith("https://")
    sent = _seen("/target")[-1][1]
    assert "Authorization" not in sent
