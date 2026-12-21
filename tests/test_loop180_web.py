"""Loop cycle 180 (WEB round 8, adversarial): an unrecognized
charset label (bogus, utf-7) in the header or a first meta ended
encoding sniffing, so a page whose real declaration was a later
meta iso-8859-1 decoded as utf-8 mojibake and not_contains
passed over the rendered Café; a description meta mentioning
charset= in prose was taken as the declaration; a response with
no (or an invalid) Content-Type was judged text/plain where a
browser MIME-sniffs HTML/XML, so &#83;ECRET hid from
not_contains and the meta charset was never prescanned; a JSON
charset parameter was honoured where fetch/RFC 8259 decode
UTF-8 regardless; Transfer-Encoding: identity was refused as
unsupported; cookie attributes browsers ignore (Path without a
leading slash, Max-Age=abc, Domain=, Domain with a trailing
dot) were stored in never-returned forms, failing honest login
flows, and a name-only cookie was sent without "="; a redirect
Location without a fragment dropped the request fragment a
browser inherits. Pins: HTTP/2 pseudo-header line malformed,
gzip CRC corruption fails closed, tab/newline in the claim URL
stripped like a browser, leading-zero port normalized,
relative/query-only/empty/fragment redirect Locations, cookie
path-prefix boundary, garbage Expires ignored, empty-name
cookie dropped, nosniff blocks sniffing. Local raw servers
only (127.0.0.1 / localhost)."""
import gzip
import os
import socket
import sys
import threading

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_check  # noqa: E402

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


def _redir(location, cookie=None):
    headers = [(b"Location", location)]
    if cookie:
        headers.append((b"Set-Cookie", cookie))
    return _resp(status=b"302 R", headers=headers, body=b"")


def _handle(request):
    _SEEN.append(request.decode("latin-1"))
    line = request.split(b"\r\n")[0].decode("latin-1")
    path = line.split(" ")[1]
    route = path.split("?")[0]
    gz = gzip.compress(b"hello needle")
    routes = {
        "/echo": _resp(body=b"echo needle"),
        "/administrator": _resp(body=b"echo needle"),
        "/admin/x": _resp(body=b"echo needle"),
        "/deep/other": _resp(body=b"echo needle"),
        "/a/b": _redir(b"../echo"),
        "/loc-empty": _redir(b""),
        "/loc-frag": _redir(b"#sec"),
        "/loc-nofrag": _redir(b"/echo"),
        "/loc-ownfrag": _redir(b"/echo#own"),
        "/charset-bogus-meta": _resp(
            headers=[(b"Content-Type",
                      b"text/html; charset=bogus-xyz")],
            body=b'<meta charset="iso-8859-1">Caf\xe9 needle'),
        "/charset-utf7-meta": _resp(
            headers=[(b"Content-Type",
                      b"text/html; charset=utf-7")],
            body=b'<meta charset="iso-8859-1">Caf\xe9 needle'),
        "/meta-bogus-then-iso": _resp(
            headers=[(b"Content-Type", b"text/html")],
            body=b'<meta charset="bogus-xyz">'
                 b'<meta charset="iso-8859-1">Caf\xe9 needle'),
        "/meta-desc": _resp(
            headers=[(b"Content-Type", b"text/html")],
            body=b'<meta name="description" '
                 b'content="charset=iso-8859-1">Caf\xe9 needle'),
        "/meta-http-equiv": _resp(
            headers=[(b"Content-Type", b"text/html")],
            body=b'<meta content="text/html; '
                 b'charset=iso-8859-1" '
                 b'http-equiv="Content-Type">Caf\xe9 needle'),
        "/no-ct-html": _resp(
            body=b'<html><head><meta charset="iso-8859-1">'
                 b'</head><p>&#83;ECRET Caf\xe9 needle</p>'),
        "/ct-bogus": _resp(
            headers=[(b"Content-Type", b"bogus")],
            body=b'<!DOCTYPE html><html>&#83;ECRET needle'),
        "/ct-empty": _resp(
            headers=[(b"Content-Type", b"")],
            body=b'<html>&#83;ECRET needle'),
        "/no-ct-nosniff": _resp(
            headers=[(b"X-Content-Type-Options", b"nosniff")],
            body=b'<html>&#83;ECRET needle'),
        "/no-ct-xml": _resp(
            body=b'<?xml version="1.0" '
                 b'encoding="iso-8859-1"?>'
                 b'<x>&#83;ECRET Caf\xe9 needle</x>'),
        "/json-charset": _resp(
            headers=[(b"Content-Type",
                      b"application/json; charset=iso-8859-1")],
            body=b'{"x":"Caf\xe9 needle"}'),
        "/json-utf8": _resp(
            headers=[(b"Content-Type",
                      b"application/json; charset=iso-8859-1")],
            body='{"x":"Café needle"}'.encode()),
        "/te-identity": _resp(
            headers=[(b"Transfer-Encoding", b"identity")]),
        "/te-identity-short-cl": _resp(
            headers=[(b"Transfer-Encoding", b"identity"),
                     (b"Content-Length", b"999")]),
        "/pseudo": _resp(raw=(
            b"HTTP/1.1 200 OK\r\n:status: 200\r\n"
            b"Content-Length: 12\r\n\r\nhello needle")),
        "/gzip-badcrc": _resp(
            headers=[(b"Content-Encoding", b"gzip")],
            body=gz[:-8] + b"\x00\x00\x00\x00" + gz[-4:]),
        "/c-path-noslash": _redir(
            b"/echo", b"s=COOKIESECRET9; Path=admin"),
        "/c-path-relative-deep": _redir(
            b"/deep/other", b"s=COOKIESECRET9; Path=relative"),
        "/c-path-prefix": _redir(
            b"/administrator",
            b"s=COOKIESECRET9; Path=/admin"),
        "/c-path-ok": _redir(
            b"/admin/x", b"s=COOKIESECRET9; Path=/admin"),
        "/c-maxage-bad": _redir(
            b"/echo", b"s=COOKIESECRET9; Max-Age=abc; Path=/"),
        "/c-expires-bad": _redir(
            b"/echo",
            b"s=COOKIESECRET9; Expires=garbage; Path=/"),
        "/c-domain-empty": _redir(
            b"/echo", b"s=COOKIESECRET9; Domain=; Path=/"),
        "/c-domain-dot": _redir(
            b"/echo",
            b"s=COOKIESECRET9; Domain=localhost.; Path=/"),
        "/c-nameonly": _redir(
            b"/echo", b"COOKIESECRET9; Path=/"),
        "/c-noname": _redir(
            b"/echo", b"=COOKIESECRET9; Path=/"),
    }
    if route == "/loc-query":
        if "x=1" in path:
            return _resp(body=b"query needle")
        return _redir(b"?x=1")
    if route == "/deep/page":
        return _redir(b"/deep/other",
                      b"s=COOKIESECRET9; Path=relative")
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


def test_unrecognized_charset_label_does_not_end_sniffing(base):
    for path in ("/charset-bogus-meta", "/charset-utf7-meta",
                 "/meta-bogus-then-iso", "/meta-http-equiv"):
        result = _url(base, path, contains="Café")
        assert result.passed, (path, result.failures)
        result = _url(base, path, not_contains="Café")
        assert not result.passed, path
    # A description meta mentioning charset= is not a
    # declaration: the latin-1 bytes are not Café to a browser.
    result = _url(base, "/meta-desc", contains="Café")
    assert not result.passed


def test_missing_or_invalid_content_type_is_sniffed(base):
    result = _url(base, "/no-ct-html", contains="Café",
                  not_contains="SECRET")
    assert not result.passed  # SECRET renders via the entity
    assert "SECRET" in " ".join(result.failures)
    assert result.evidence["sniffed_content_type"] == "text/html"
    assert "content_type" not in result.evidence
    result = _url(base, "/no-ct-html", contains="Café")
    assert result.passed, result.failures
    for path in ("/ct-bogus", "/ct-empty"):
        result = _url(base, path, not_contains="SECRET")
        assert not result.passed, path
        assert result.evidence["sniffed_content_type"] \
            == "text/html"
    # nosniff forbids the sniff: judged as served text.
    result = _url(base, "/no-ct-nosniff", not_contains="SECRET",
                  contains="needle")
    assert result.passed, result.failures
    assert "sniffed_content_type" not in result.evidence
    # Sniffed XML honours its encoding declaration and entities.
    result = _url(base, "/no-ct-xml", contains="Café")
    assert result.passed, result.failures
    assert result.evidence["sniffed_content_type"] \
        == "application/xml"
    result = _url(base, "/no-ct-xml", not_contains="SECRET")
    assert not result.passed


def test_json_charset_parameter_ignored(base):
    # Latin-1 bytes in JSON are replacement text to every JSON
    # consumer, whatever the charset parameter claims.
    result = _url(base, "/json-charset", contains="Café")
    assert not result.passed
    result = _url(base, "/json-charset", contains="needle")
    assert result.passed, result.failures
    # Real UTF-8 JSON still reads Café under the same header.
    result = _url(base, "/json-utf8", contains="Café")
    assert result.passed, result.failures


def test_transfer_encoding_identity_is_no_transform(base):
    result = _url(base, "/te-identity", contains="needle")
    assert result.passed, result.failures
    # Content-Length framing still guards an identity body.
    result = _url(base, "/te-identity-short-cl",
                  contains="needle")
    assert not result.passed
    assert "incomplete" in " ".join(result.failures)


def test_cookie_attributes_browsers_ignore(base):
    localhost = f"http://localhost:{_PORT[0]}"
    sent = {
        "/c-path-noslash": True,       # default path /
        "/c-path-prefix": False,       # /admin != /administrator
        "/c-path-ok": True,
        "/c-maxage-bad": True,         # session cookie
        "/c-expires-bad": True,
        "/c-domain-empty": True,       # host-only
        "/c-noname": False,
    }
    for path, expected in sent.items():
        _SEEN.clear()
        result = _url(base, path, contains="needle")
        assert result.passed, (path, result.failures)
        assert ("COOKIESECRET9" in _SEEN[-1]) is expected, path
    # Path=relative from /deep/page: attribute ignored, the
    # default path /deep carries the cookie to /deep/other.
    _SEEN.clear()
    result = _url(base, "/deep/page", contains="needle")
    assert result.passed, result.failures
    assert "Cookie: s=COOKIESECRET9" in _SEEN[-1]
    # A trailing-dot Domain canonicalizes to the host.
    _SEEN.clear()
    result = _url(localhost, "/c-domain-dot", contains="needle")
    assert result.passed, result.failures
    assert "Cookie: s=COOKIESECRET9" in _SEEN[-1]
    # A name-only cookie is sent as name=, as browsers send it.
    _SEEN.clear()
    result = _url(base, "/c-nameonly", contains="needle")
    assert result.passed, result.failures
    assert "Cookie: COOKIESECRET9=" in _SEEN[-1]


def test_redirect_fragment_inheritance(base):
    result = _url(base, "/loc-nofrag#origfrag",
                  contains="needle")
    assert result.passed, result.failures
    assert result.evidence["final_url"].endswith(
        "/echo#origfrag")
    assert result.evidence["redirect_chain"][0]["to"].endswith(
        "/echo#origfrag")
    # A Location with its own fragment wins.
    result = _url(base, "/loc-ownfrag#origfrag",
                  contains="needle")
    assert result.passed, result.failures
    assert result.evidence["final_url"].endswith("/echo#own")


def test_probed_sound_pins(base):
    # An HTTP/2 pseudo-header line in HTTP/1.1 is malformed.
    result = _url(base, "/pseudo", contains="needle")
    assert not result.passed
    assert "malformed" in " ".join(result.failures)
    # Gzip CRC corruption fails closed, not a judged prefix.
    result = _url(base, "/gzip-badcrc", contains="needle")
    assert not result.passed
    assert "could not decode gzip" in " ".join(result.failures)
    # Tab/newline inside the claim URL are stripped the way a
    # browser strips them; the same page is fetched.
    for path in ("/ec\tho", "/ec\nho", "/echo\n"):
        _SEEN.clear()
        result = _url(base, path, contains="needle")
        assert result.passed, (path, result.failures)
        assert _SEEN[-1].split(" ")[1] == "/echo"
    # A leading-zero port normalizes in request and evidence.
    _SEEN.clear()
    result = run_check(
        {"type": "url",
         "url": f"http://127.0.0.1:0{_PORT[0]}/echo",
         "contains": "needle"}, ".", None)
    assert result.passed, result.failures
    assert f"Host: 127.0.0.1:{_PORT[0]}" in _SEEN[-1]
    assert result.evidence["final_url"] == \
        f"http://127.0.0.1:{_PORT[0]}/echo"
    # Relative and query-only Locations resolve like a browser.
    _SEEN.clear()
    result = _url(base, "/a/b", contains="needle")
    assert result.passed, result.failures
    assert _SEEN[-1].split(" ")[1] == "/echo"
    result = _url(base, "/loc-query", contains="needle")
    assert result.passed, result.failures
    assert result.evidence["final_url"].endswith(
        "/loc-query?x=1")
    # Empty and fragment-only Locations loop back to the same
    # page: no final page, never a pass.
    for path in ("/loc-empty", "/loc-frag"):
        result = _url(base, path, contains="needle", timeout=5)
        assert not result.passed, path
        assert "redirect loop" in " ".join(result.failures), path
