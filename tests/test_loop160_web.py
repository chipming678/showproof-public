"""Loop cycle 160 (WEB round 7, adversarial): chunked trailers
were discarded by http.client, so a trailer X-Powered-By passed
not_expect_headers and read "absent" to expect_headers (and a
malformed trailer line, or trailers past the read cap, were
invisible too); Content-Type parameters were split naively, so
boundary="charset=iso-8859-1" read as a second charset (false
conflict) while charset*=... (RFC 2231) and charset='...'
(single quotes) were honoured as latin-1 where a browser
ignores both; claim header values past latin-1 passed
validation and died as an opaque codec error, a claim
Connection header was silently overwritten with "close" while
the receipt listed it as sent, and a malformed Host rode out
verbatim; control bytes in response header/status lines (NUL,
VT, a bare CR splitting one header into two) were tolerated or
re-split by the parser where browsers reject the response; the
initial URL's dot segments (/a/../echo, /%2e%2e/echo) were sent
verbatim where a browser fetches /echo; a cookie deleted or
path-scoped out on a later redirect hop rode along in the
copied Cookie header as if claim-supplied, and Domain=localhost
cookies were stored and never returned. Pins: CRLF/NUL claim
headers refused before any request, obs-text claim/response
headers, chunk extensions, gzip bomb capped, brotli fails
closed, JSON top-level scalar/array escapes searched, HTML
entity needles both spellings, meta-refresh not followed (one
request), cookie jar multi-cookie, 401 challenge asserted
exactly, self-signed TLS refused, IPv6 safe-mode spellings,
percent-encoding/query order preserved, fragment never sent.
Local raw servers only (127.0.0.1 / localhost)."""
import gzip
import os
import shutil
import socket
import ssl
import subprocess
import sys
import threading

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_check, safe_mode_url_block_reason  # noqa: E402
from showproof.claim import ClaimError, parse_claim  # noqa: E402

_SEEN = []
_PORT = [0]


def _resp(status=b"200 OK", headers=(), body=b"hello needle",
          raw=None):
    if raw is not None:
        return raw
    head = b"HTTP/1.1 " + status + b"\r\n"
    for key, value in headers:
        head += key + b": " + value + b"\r\n"
    if not any(k.lower() == b"content-length" for k, _ in headers):
        head += b"Content-Length: " + str(len(body)).encode() \
            + b"\r\n"
    return head + b"\r\n" + body


def _handle(request):
    _SEEN.append(request.decode("latin-1"))
    line = request.split(b"\r\n")[0].decode("latin-1")
    path = line.split(" ")[1]
    route = path.split("?")[0]
    big = b"A" * (600 * 1024)
    routes = {
        "/echo": _resp(body=b"echo needle"),
        "/obs": _resp(headers=[(b"X-Name", b"caf\xe9"),
                               (b"X-Raw", b"a\x80b")]),
        "/trailer": _resp(raw=(
            b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n"
            b"Trailer: X-Powered-By\r\n\r\n"
            b"c\r\nhello needle\r\n0\r\n"
            b"X-Powered-By: PHP\r\n\r\n")),
        "/trailer-bad": _resp(raw=(
            b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n"
            b"\r\nc\r\nhello needle\r\n0\r\n"
            b"GarbageLine\r\nX-Powered-By: PHP\r\n\r\n")),
        "/chunk-ext": _resp(raw=(
            b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n"
            b"\r\nc; foo=bar; x=\"a;b\"\r\nhello needle\r\n"
            b"0; done=yes\r\n\r\n")),
        "/chunk-big-trailer": _resp(raw=(
            b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n"
            b"\r\n" + format(len(big), "x").encode() + b"\r\n"
            + big + b"\r\n0\r\nX-Powered-By: PHP\r\n\r\n")),
        "/gzip-bomb": _resp(
            headers=[(b"Content-Encoding", b"gzip")],
            body=gzip.compress(big + b"SECRET")),
        "/br": _resp(headers=[(b"Content-Encoding", b"br")],
                     body=b"\x1bhello SECRET"),
        "/ct-boundary-charset": _resp(
            headers=[(b"Content-Type",
                      b'text/html; '
                      b'boundary="charset=iso-8859-1"; '
                      b"charset=utf-8")],
            body="Café needle".encode()),
        "/ct-boundary-semi": _resp(
            headers=[(b"Content-Type",
                      b'multipart/mixed; boundary="a;b"'),
                     (b"Content-Type",
                      b'multipart/mixed; boundary="a;b"')],
            body=b"hello needle"),
        "/ct-charset-squote": _resp(
            headers=[(b"Content-Type",
                      b"text/html; charset='iso-8859-1'")],
            body=b"Caf\xe9 needle"),
        "/ct-charset-star": _resp(
            headers=[(b"Content-Type",
                      b"text/html; "
                      b"charset*=iso-8859-1''iso-8859-1")],
            body=b"Caf\xe9 needle"),
        "/ct-charset-dquote": _resp(
            headers=[(b"Content-Type",
                      b'text/html; charset="iso-8859-1"')],
            body=b"Caf\xe9 needle"),
        "/json-scalar": _resp(
            headers=[(b"Content-Type", b"application/json")],
            body=b'"SECR\\u0045T needle"'),
        "/json-array": _resp(
            headers=[(b"Content-Type", b"application/json")],
            body=b'["SECR\\u0045T", 1, ["needle"]]'),
        "/html-entity": _resp(
            headers=[(b"Content-Type", b"text/html")],
            body=b"<p>Fish &amp; Chips &#83;ECRET needle</p>"),
        "/meta-refresh": _resp(
            headers=[(b"Content-Type", b"text/html")],
            body=b'<meta http-equiv="refresh" '
                 b'content="0; url=/echo">hello needle'),
        "/auth401": _resp(
            status=b"401 Unauthorized",
            headers=[(b"WWW-Authenticate",
                      b'Basic realm="x"')],
            body=b"login needle"),
        "/hdr-ctrl": _resp(raw=(
            b"HTTP/1.1 200 OK\r\nX-Version: 2\x01SECRET\r\n"
            b"Content-Length: 12\r\n\r\nhello needle")),
        "/hdr-cr-split": _resp(raw=(
            b"HTTP/1.1 200 OK\r\n"
            b"X-Version: 2\rX-Powered-By: PHP\r\n"
            b"Content-Length: 12\r\n\r\nhello needle")),
        "/status-ctrl": _resp(raw=(
            b"HTTP/1.1 200 OK\x01\r\nContent-Length: 12\r\n"
            b"\r\nhello needle")),
        "/c-domain-localhost": _resp(
            status=b"302 R",
            headers=[(b"Location", b"/echo"),
                     (b"Set-Cookie",
                      b"sess=COOKIESECRET9; "
                      b"Domain=.localhost; Path=/")],
            body=b""),
        "/c-delete": _resp(
            status=b"302 R",
            headers=[(b"Location", b"/c-delete2"),
                     (b"Set-Cookie",
                      b"sess=COOKIESECRET9; Path=/")],
            body=b""),
        "/c-delete2": _resp(
            status=b"302 R",
            headers=[(b"Location", b"/echo"),
                     (b"Set-Cookie",
                      b"sess=; Path=/; Max-Age=0")],
            body=b""),
        "/c-path-scope": _resp(
            status=b"302 R",
            headers=[(b"Location", b"/admin/step"),
                     (b"Set-Cookie",
                      b"sess=COOKIESECRET9; Path=/admin")],
            body=b""),
        "/admin/step": _resp(
            status=b"302 R",
            headers=[(b"Location", b"/echo")], body=b""),
        "/c-multi": _resp(
            status=b"302 R",
            headers=[(b"Location", b"/echo"),
                     (b"Set-Cookie", b"a=1; Path=/"),
                     (b"Set-Cookie", b"b=2; Path=/")],
            body=b""),
    }
    return routes.get(route, _resp())


def _serve(sock):
    stop = threading.Event()

    def serve(conn):
        try:
            conn.settimeout(4)
            data = b""
            while b"\r\n\r\n" not in data and len(data) < 65536:
                chunk = conn.recv(4096)
                if not chunk:
                    break
                data += chunk
            if data:
                conn.sendall(_handle(data))
        except OSError:
            pass
        finally:
            conn.close()

    def loop():
        sock.settimeout(0.2)
        while not stop.is_set():
            try:
                conn, _ = sock.accept()
            except OSError:
                continue
            threading.Thread(target=serve, args=(conn,),
                             daemon=True).start()

    threading.Thread(target=loop, daemon=True).start()
    return stop


@pytest.fixture(scope="module")
def base():
    sock = socket.socket()
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", 0))
    sock.listen(50)
    _PORT[0] = sock.getsockname()[1]
    stop = _serve(sock)
    yield f"http://127.0.0.1:{_PORT[0]}"
    stop.set()
    sock.close()


def _url(base, path, **extra):
    return run_check({"type": "url", "url": base + path, **extra},
                     ".", None)


def test_chunked_trailers_are_response_headers(base):
    result = _url(base, "/trailer", contains="needle",
                  not_expect_headers=["X-Powered-By"])
    assert not result.passed
    assert result.evidence["response_headers"] == {
        "X-Powered-By": ["PHP"]}
    result = _url(base, "/trailer", contains="needle",
                  expect_headers={"X-Powered-By": "PHP"})
    assert result.passed, result.failures
    # A malformed trailer line fails closed like a malformed
    # head line, even though the body itself read fine.
    result = _url(base, "/trailer-bad", contains="needle")
    assert not result.passed
    assert "malformed" in " ".join(result.failures)
    # Trailers past the read cap were never read: header
    # assertions over them are unverifiable, not a pass.
    result = _url(base, "/chunk-big-trailer", contains="AAAA",
                  not_expect_headers=["X-Powered-By"])
    assert not result.passed
    assert "trailer" in " ".join(result.failures)
    # Chunk extensions still decode.
    result = _url(base, "/chunk-ext", contains="needle")
    assert result.passed, result.failures


def test_content_type_parameters_parsed_quote_aware(base):
    # boundary="charset=..." is one parameter, not a second
    # charset: no false conflict, utf-8 body judged as utf-8.
    result = _url(base, "/ct-boundary-charset",
                  contains="Café")
    assert result.passed, result.failures
    # Identical duplicate types with a quoted-semicolon
    # boundary are one type, not a conflict.
    result = _url(base, "/ct-boundary-semi", contains="needle")
    assert result.passed, result.failures
    # Double-quoted charset is honoured; single-quoted and
    # RFC 2231 charset* are not charsets to a browser, so the
    # latin-1 bytes decode as the default and Café is absent.
    result = _url(base, "/ct-charset-dquote", contains="Café")
    assert result.passed, result.failures
    for path in ("/ct-charset-squote", "/ct-charset-star"):
        result = _url(base, path, contains="Café")
        assert not result.passed, path


def test_claim_header_smuggling_shapes_refused(base):
    for headers in ({"X-A": "ok\r\nInjected: 1"},
                    {"X-A": "ok\nInjected: 1"},
                    {"X-A": "ok\x00x"},
                    {"X-A": "coffee ☕"},
                    {"Connection": "keep-alive"},
                    {"Host": "exa mple"},
                    {"Host": "evil/path"},
                    {"Host": "example.com:99999"}):
        _SEEN.clear()
        with pytest.raises(ClaimError):
            parse_claim({"checks": [{
                "type": "url", "url": base + "/echo",
                "contains": "needle", "headers": headers}]})
        result = _url(base, "/echo", contains="needle",
                      headers=headers)
        assert not result.passed, headers
        assert _SEEN == [], headers  # refused before fetching
    # Obs-text claim values are legal header bytes and sent.
    _SEEN.clear()
    result = _url(base, "/echo", contains="needle",
                  headers={"X-A": "café", "Host": "example.com"})
    assert result.passed, result.failures
    assert "X-A: café" in _SEEN[-1]
    assert "Host: example.com" in _SEEN[-1]
    # Response obs-text matches expect_headers; a value past
    # latin-1 can never be served and is refused up front.
    result = _url(base, "/obs",
                  expect_headers={"X-Name": "café",
                                  "X-Raw": "a\x80b"})
    assert result.passed, result.failures
    _SEEN.clear()
    result = _url(base, "/obs",
                  expect_headers={"X-Name": "café ☕"})
    assert not result.passed
    assert "latin-1" in " ".join(result.failures)
    assert _SEEN == []


def test_response_control_bytes_fail_closed(base):
    for path in ("/hdr-ctrl", "/hdr-cr-split", "/status-ctrl"):
        result = _url(base, path, contains="needle")
        assert not result.passed, path
        assert "malformed" in " ".join(result.failures), path


def test_dot_segments_normalized_like_a_browser(base):
    for path in ("/a/../echo", "/%2e%2e/echo",
                 "/a/%2E%2e/echo", "/a/./../echo"):
        _SEEN.clear()
        result = _url(base, path, contains="needle")
        assert result.passed, (path, result.failures)
        assert _SEEN[-1].split(" ")[1] == "/echo", path
        assert result.evidence["final_url"].endswith("/echo")
        assert not result.evidence["redirected"]
    # Percent-encoding, query order and fragment handling are
    # otherwise preserved; the fragment is never sent.
    _SEEN.clear()
    result = _url(base, "/%65cho?b=2&a=1#fragsecret",
                  contains="needle")
    assert result.passed, result.failures
    assert _SEEN[-1].split(" ")[1] == "/%65cho?b=2&a=1"
    assert result.evidence["final_url"].endswith(
        "/%65cho?b=2&a=1#fragsecret")


def test_cookie_jar_across_redirects(base):
    localhost = f"http://localhost:{_PORT[0]}"
    # Domain=.localhost comes back to localhost.
    _SEEN.clear()
    result = _url(localhost, "/c-domain-localhost",
                  contains="needle")
    assert result.passed, result.failures
    assert "Cookie: sess=COOKIESECRET9" in _SEEN[-1]
    # A cookie deleted on the second hop is not sent onward.
    _SEEN.clear()
    result = _url(base, "/c-delete", contains="needle")
    assert result.passed, result.failures
    assert "Cookie: sess=COOKIESECRET9" in _SEEN[1]
    assert "sess=COOKIESECRET9" not in _SEEN[2]
    # A path-scoped cookie leaves with its path scope.
    _SEEN.clear()
    result = _url(base, "/c-path-scope", contains="needle")
    assert result.passed, result.failures
    assert "Cookie: sess=COOKIESECRET9" in _SEEN[1]
    assert "sess=COOKIESECRET9" not in _SEEN[2]
    # Multiple cookies on one redirect all carry.
    _SEEN.clear()
    result = _url(base, "/c-multi", contains="needle")
    assert result.passed, result.failures
    assert "Cookie: a=1; b=2" in _SEEN[-1]


def test_probed_sound_pins(base):
    # Gzip bomb: decompressed output is capped, not_contains
    # over the unread tail is unverifiable, contains inside
    # the cap stays honest.
    result = _url(base, "/gzip-bomb", not_contains="SECRET")
    assert not result.passed
    assert result.evidence["body_truncated"]
    result = _url(base, "/gzip-bomb", contains="AAAA")
    assert result.passed, result.failures
    # Brotli is not decoded and not judged raw.
    result = _url(base, "/br", not_contains="SECRET")
    assert not result.passed
    assert "cannot be verified" in " ".join(result.failures)
    # JSON top-level scalar/array string escapes are searched.
    for path in ("/json-scalar", "/json-array"):
        result = _url(base, path, not_contains="SECRET")
        assert not result.passed, path
        result = _url(base, path, contains="SECRET")
        assert result.passed, (path, result.failures)
    # HTML entity needle: decoded and raw spellings both count,
    # a forbidden needle behind an entity fails.
    for needle in ("Fish & Chips", "Fish &amp; Chips"):
        result = _url(base, "/html-entity", contains=needle)
        assert result.passed, (needle, result.failures)
    result = _url(base, "/html-entity", not_contains="SECRET")
    assert not result.passed
    # Meta-refresh is not followed (documented): one request,
    # the raw body judged.
    _SEEN.clear()
    result = _url(base, "/meta-refresh", contains="needle")
    assert result.passed, result.failures
    assert len(_SEEN) == 1
    # A 401 challenge is a final response a claim can assert
    # exactly, challenge header included; no auth retry.
    _SEEN.clear()
    result = _url(base, "/auth401", expect_status=401,
                  contains="needle",
                  expect_headers={
                      "WWW-Authenticate": 'Basic realm="x"'})
    assert result.passed, result.failures
    assert len(_SEEN) == 1
    # IPv6 safe-mode spellings stay blocked statically.
    for url in ("http://[::1]/", "http://[0:0:0:0:0:0:0:1]/",
                "http://[::ffff:7f00:1]/",
                "http://[fe80::1%25eth0]/",
                "http://[64:ff9b::7f00:1]/"):
        assert safe_mode_url_block_reason(url) is not None, url


def test_self_signed_tls_refused(tmp_path):
    if not shutil.which("openssl"):
        pytest.skip("openssl required for TLS fixture")
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048",
         "-keyout", "srv.key", "-out", "srv.crt", "-days", "1",
         "-nodes", "-subj", "/CN=localhost",
         "-addext", "subjectAltName=DNS:localhost"],
        check=True, capture_output=True, cwd=tmp_path)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(str(tmp_path / "srv.crt"),
                            str(tmp_path / "srv.key"))
    sock = socket.socket()
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", 0))
    sock.listen(10)
    stop = threading.Event()

    def loop():
        sock.settimeout(0.2)
        while not stop.is_set():
            try:
                conn, _ = sock.accept()
            except OSError:
                continue

            def handle(conn=conn):
                try:
                    conn = context.wrap_socket(conn,
                                               server_side=True)
                    conn.settimeout(3)
                    conn.recv(4096)
                    conn.sendall(
                        b"HTTP/1.1 200 OK\r\n"
                        b"Content-Length: 12\r\n\r\n"
                        b"hello needle")
                except OSError:
                    pass
                finally:
                    try:
                        conn.close()
                    except OSError:
                        pass
            threading.Thread(target=handle, daemon=True).start()

    threading.Thread(target=loop, daemon=True).start()
    try:
        result = run_check(
            {"type": "url",
             "url": f"https://localhost:{sock.getsockname()[1]}/",
             "contains": "needle"}, ".", None)
        assert not result.passed
        assert "CERTIFICATE_VERIFY_FAILED" in \
            " ".join(result.failures)
        assert "status" not in result.evidence
    finally:
        stop.set()
        sock.close()
