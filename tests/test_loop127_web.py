"""Loop cycle 127 (WEB round 6, adversarial): duplicate JSON keys
hid escaped forbidden text in the overwritten first value;
charset labels were decoded as their nominal codec instead of
the browser's (iso-8859-1/us-ascii are windows-1252, shift_jis
is cp932, x-user-defined is PUA-mapped) and XML encoding
declarations were ignored; a malformed header line (space
before the colon, no colon) silently dropped itself and every
header after it in http.client's parser, so a gzip body was
judged raw and not_expect_headers passed over sent headers;
ambiguous redirect Locations (http:host/path, ///host/path)
were joined as same-origin paths where a browser reads a
different origin; sensitive-name gaps (pwd/otp/passphrase/
bearer/pin params and headers, username-only userinfo, Digest
response hash) leaked credentials into receipts, as did
server-minted sensitive response headers recorded by
expect_headers. Pins: gzip CRC/ISIZE and deflate Adler are
verified, formatting-only duplicate Content-Type is not a
conflict, obs-fold header values compare unfolded, lowercase
cookie prefixes are not prefixes, Refresh is not followed
(like meta-refresh, documented), HTTP/0.9-style replies fail,
identical comma Content-Length passes, a 302 without Location
is a final response. Local raw servers only (127.0.0.1)."""
import gzip
import os
import socket
import sys
import threading
import zlib

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import _probe_http_status, run_check  # noqa: E402

_SEEN = []
_PORT = [0]


def _resp(status=b"200 OK", headers=(), body=b"hello needle",
          raw_head=None):
    if raw_head is not None:
        return raw_head + b"\r\n\r\n" + body
    head = b"HTTP/1.1 " + status + b"\r\n"
    for key, value in headers:
        head += key + b": " + value + b"\r\n"
    if not any(k.lower() == b"content-length" for k, _ in headers):
        head += b"Content-Length: " + str(len(body)).encode() + b"\r\n"
    return head + b"\r\n" + body


def _handle(request):
    line = request.split(b"\r\n")[0].decode("latin-1")
    path = line.split(" ")[1]
    _SEEN.append(request.decode("latin-1"))
    route = path.split("?")[0]
    gz = gzip.compress(b"hello needle SECRET")
    bad_crc = bytearray(gz)
    bad_crc[-5] ^= 0xFF
    bad_adler = bytearray(zlib.compress(b"hello needle SECRET"))
    bad_adler[-1] ^= 0xFF
    routes = {
        "/json-dup": _resp(
            headers=[(b"Content-Type", b"application/json")],
            body=b'{"a":"SECR\\u0045T","a":"ok needle"}'),
        "/json-dup-nested": _resp(
            headers=[(b"Content-Type", b"application/json")],
            body=b'{"a":{"x":["SECR\\u0045T"],"x":[]},"b":"needle"}'),
        "/latin1": _resp(
            headers=[(b"Content-Type",
                      b"text/html; charset=iso-8859-1")],
            body=b"<p>\x80 needle \x93quoted\x94 \x81</p>"),
        "/ascii": _resp(
            headers=[(b"Content-Type",
                      b"text/plain; charset=us-ascii")],
            body=b"\x80 needle"),
        "/xuser": _resp(
            headers=[(b"Content-Type",
                      b"text/html; charset=x-user-defined")],
            body=b"<p>\x80 needle</p>"),
        "/sjis": _resp(
            headers=[(b"Content-Type",
                      b"text/html; charset=shift_jis")],
            body="<p>① needle ㈱</p>".encode("cp932")),
        "/xml-decl": _resp(
            headers=[(b"Content-Type", b"text/xml")],
            body=b'<?xml version="1.0" encoding="windows-1252"?>'
                 b"<r>Caf\xe9 needle \x80</r>"),
        "/xhtml-decl": _resp(
            headers=[(b"Content-Type",
                      b"application/xhtml+xml")],
            body=b'<?xml version="1.0" encoding="iso-8859-1"?>'
                 b"<html><body>Caf\xe9 needle</body></html>"),
        "/gzip-badcrc": _resp(
            headers=[(b"Content-Encoding", b"gzip")],
            body=bytes(bad_crc)),
        "/deflate-badadler": _resp(
            headers=[(b"Content-Encoding", b"deflate")],
            body=bytes(bad_adler)),
        "/ct-dup-format": _resp(
            headers=[(b"Content-Type",
                      b"text/html; charset=utf-8"),
                     (b"Content-Type",
                      b'TEXT/HTML;charset="UTF-8"')],
            body=b"hello needle"),
        "/ct-dup-real": _resp(
            headers=[(b"Content-Type",
                      b"text/html; charset=utf-8"),
                     (b"Content-Type",
                      b"text/html; charset=iso-8859-1")],
            body=b"hello needle"),
        "/space-colon-ce": _resp(
            raw_head=b"HTTP/1.1 200 OK\r\n"
                     b"Content-Encoding : gzip\r\n"
                     b"Content-Length: " + str(len(gz)).encode(),
            body=gz),
        "/garbage-then-header": _resp(
            raw_head=b"HTTP/1.1 200 OK\r\n"
                     b"GarbageLineWithoutColon\r\n"
                     b"X-Powered-By: PHP\r\n"
                     b"Content-Length: 12",
            body=b"hello needle"),
        "/malformed-redirect": _resp(
            status=b"302 R",
            raw_head=b"HTTP/1.1 302 R\r\nLocation: /echo\r\n"
                     b"Set-Cookie : sess=COOKIESECRET9; Path=/\r\n"
                     b"Content-Length: 0",
            body=b""),
        "/obsfold": _resp(
            raw_head=b"HTTP/1.1 200 OK\r\nX-Version: 2\r\n 3\r\n"
                     b"Content-Length: 12",
            body=b"hello needle"),
        "/sens-hdr": _resp(
            headers=[(b"X-Session-Token", b"TOPSECRET123"),
                     (b"X-Pwd", b"PWDSECRET123")],
            body=b"hello needle"),
        "/echo-secrets": _resp(
            body=b"hello needle PWDSECRET123 OTPSECRET123 "
                 b"DIGESTHASH99 TOKENUSER99"),
        "/refresh": _resp(
            headers=[(b"Refresh", b"0; url=/echo")],
            body=b"hello needle"),
        "/redir-scheme-host": _resp(
            status=b"302 R",
            headers=[(b"Location",
                      f"http:localhost:{_PORT[0]}/echo".encode())],
            body=b""),
        "/redir-triple": _resp(
            status=b"302 R",
            headers=[(b"Location",
                      f"///localhost:{_PORT[0]}/echo".encode())],
            body=b""),
        "/redir-scheme-triple": _resp(
            status=b"302 R",
            headers=[(b"Location", b"http:///echo")], body=b""),
        "/cookie-lowerhost": _resp(
            status=b"302 R",
            headers=[(b"Location", b"/echo"),
                     (b"Set-Cookie",
                      b"__host-sess=COOKIESECRET9; Path=/")],
            body=b""),
        "/echo": _resp(body=b"echo needle"),
        "/cl-comma": _resp(
            raw_head=b"HTTP/1.1 200 OK\r\n"
                     b"Content-Length: 12, 12\r\n"
                     b"Content-Type: text/plain",
            body=b"hello needle"),
        "/http09": b"hello needle SECRET",
        "/redir-noloc": _resp(status=b"302 R",
                              body=b"hello needle"),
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


def test_json_duplicate_key_values_searched(base):
    for path in ("/json-dup", "/json-dup-nested"):
        result = _url(base, path, not_contains="SECRET")
        assert not result.passed, path
        assert "forbidden" in " ".join(result.failures)
    result = _url(base, "/json-dup", contains="SECRET")
    assert result.passed, result.failures


def test_charset_labels_decoded_like_a_browser(base):
    result = _url(base, "/latin1", contains="€")
    assert result.passed, result.failures
    result = _url(base, "/latin1", contains="“quoted”")
    assert result.passed, result.failures
    result = _url(base, "/latin1", not_contains="€")
    assert not result.passed
    # 0x81 is undefined in cp1252; WHATWG maps it to U+0081.
    result = _url(base, "/latin1", contains="\x81")
    assert result.passed, result.failures
    result = _url(base, "/ascii", contains="€")
    assert result.passed, result.failures
    # Header x-user-defined maps high bytes to the PUA, not €.
    result = _url(base, "/xuser", contains="\uf780")
    assert result.passed, result.failures
    result = _url(base, "/xuser", contains="€")
    assert not result.passed
    result = _url(base, "/sjis", contains="①")
    assert result.passed, result.failures
    result = _url(base, "/sjis", contains="㈱")
    assert result.passed, result.failures


def test_xml_encoding_declaration_honoured(base):
    for path in ("/xml-decl", "/xhtml-decl"):
        result = _url(base, path, contains="Café")
        assert result.passed, (path, result.failures)
    result = _url(base, "/xml-decl", contains="€")
    assert result.passed, result.failures


def test_malformed_header_line_fails_closed(base):
    # Space before the colon dropped Content-Encoding (and the
    # rest of the block): the raw gzip body must not pass
    # not_contains.
    result = _url(base, "/space-colon-ce", not_contains="SECRET")
    assert not result.passed
    assert "malformed" in " ".join(result.failures)
    # A garbage line dropped the X-Powered-By after it:
    # not_expect_headers must not pass over the sent header.
    result = _url(base, "/garbage-then-header",
                  not_expect_headers=["X-Powered-By"])
    assert not result.passed
    assert "malformed" in " ".join(result.failures)
    # Status-only claims fail too: the judged response is not
    # the served response.
    result = _url(base, "/garbage-then-header")
    assert not result.passed
    # A malformed redirect response is not followed.
    result = _url(base, "/malformed-redirect", contains="needle")
    assert not result.passed
    assert "malformed" in " ".join(result.failures)
    # The screenshot status probe fails closed the same way.
    status, detail = _probe_http_status(
        base + "/garbage-then-header", 5)
    assert status is None
    assert "malformed" in detail


def test_ambiguous_redirect_location_refused(base):
    for path in ("/redir-scheme-host", "/redir-triple",
                 "/redir-scheme-triple"):
        _SEEN.clear()
        result = _url(
            base, path, contains="needle",
            headers={"Authorization": "Bearer AUTHSECRET9"})
        assert not result.passed, path
        assert "ambiguous" in " ".join(result.failures), path
        # Only the first request was made; the credential was
        # never carried to a same-origin-path misreading.
        assert len(_SEEN) == 1, path


def test_sensitive_names_and_echoes_scrubbed(base):
    result = _url(
        base,
        "/echo?pwd=PWDSECRET123&otp=OTPSECRET123"
        "&passphrase=PHRASESECRET1&bearer=BEARERSECRET1"
        "&pin=PINSECRET123&compass=north",
        contains="needle")
    assert result.passed, result.failures
    shown = str(result.evidence) + str(result.failures)
    for secret in ("PWDSECRET123", "OTPSECRET123",
                   "PHRASESECRET1", "BEARERSECRET1",
                   "PINSECRET123"):
        assert secret not in shown, secret
    assert "compass=north" in result.evidence["url"]
    result = _url(base, "/echo-secrets", contains="needle",
                  headers={"X-Pwd": "PWDSECRET123",
                           "X-Otp": "OTPSECRET123",
                           "Authorization":
                           'Digest username="u", '
                           'response="DIGESTHASH99"'})
    assert result.passed, result.failures
    shown = str(result.evidence) + str(result.failures)
    for secret in ("PWDSECRET123", "OTPSECRET123",
                   "DIGESTHASH99"):
        assert secret not in shown, secret
    # Username-only userinfo is a credential too.
    result = run_check(
        {"type": "url",
         "url": f"http://TOKENUSER99@127.0.0.1:{_PORT[0]}"
                "/echo-secrets",
         "contains": "needle"}, ".", None)
    assert result.passed, result.failures
    assert "TOKENUSER99" not in str(result.evidence) \
        + str(result.failures)


def test_sensitive_response_headers_redacted_by_name(base):
    result = _url(base, "/sens-hdr",
                  expect_headers={"X-Session-Token": "wrong",
                                  "X-Pwd": "wrong"})
    assert not result.passed
    shown = str(result.evidence) + str(result.failures)
    assert "TOPSECRET123" not in shown
    assert "PWDSECRET123" not in shown
    assert result.evidence["response_headers"][
        "X-Session-Token"] == ["***"]
    result = _url(base, "/sens-hdr",
                  not_expect_headers=["X-Session-Token"])
    assert not result.passed
    assert "TOPSECRET123" not in str(result.evidence) \
        + str(result.failures)
    # Matching still works internally.
    result = _url(base, "/sens-hdr",
                  expect_headers={
                      "X-Session-Token": "TOPSECRET123"})
    assert result.passed, result.failures
    assert "TOPSECRET123" not in str(result.evidence)


def test_probed_sound_pins(base):
    # Corrupt gzip CRC / deflate Adler are decode errors, never
    # a judged partial body.
    for path in ("/gzip-badcrc", "/deflate-badadler"):
        result = _url(base, path, not_contains="SECRET")
        assert not result.passed, path
    # Formatting-only duplicate Content-Type is one type; a real
    # charset disagreement still fails closed.
    result = _url(base, "/ct-dup-format", contains="needle")
    assert result.passed, result.failures
    result = _url(base, "/ct-dup-real", contains="needle")
    assert not result.passed
    # Obs-fold values compare unfolded.
    result = _url(base, "/obsfold",
                  expect_headers={"X-Version": "2 3"})
    assert result.passed, result.failures
    # Lowercase __host- is not the __Host- prefix (prefixes are
    # case-sensitive): the cookie is carried like a browser's.
    _SEEN.clear()
    result = _url(base, "/cookie-lowerhost", contains="needle")
    assert result.passed, result.failures
    assert "Cookie: __host-sess=COOKIESECRET9" in _SEEN[-1]
    # Refresh is not followed, like meta-refresh (documented):
    # the raw response is judged.
    result = _url(base, "/refresh", contains="needle")
    assert result.passed, result.failures
    # HTTP/0.9-style reply (no status line) is a protocol error.
    result = _url(base, "/http09", contains="needle")
    assert not result.passed
    assert "status" not in result.evidence
    # Identical comma-joined Content-Length dedupes.
    result = _url(base, "/cl-comma", contains="needle")
    assert result.passed, result.failures
    # A 302 without Location is the final response.
    result = _url(base, "/redir-noloc", expect_status=302,
                  contains="needle")
    assert result.passed, result.failures
