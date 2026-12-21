"""Loop cycle 276 (WEB round 11, adversarial): a flood of 40
103 Early Hints responses judged the 32nd as final, so
expect_status: 103 PASSed a page that never arrived; a chunked
trailer Content-Encoding left the gzip body undecoded for
not_contains while expect_headers counted the trailer present
(trailer Content-Type/Content-Length were the same split); a
redirect to host:99999 dropped the invalid port and fetched
the default port's page (the screenshot probe did the same,
vouching for port 80 while Chromium shot its error page, and
capture launched on the bad authority); safe mode called
fec0::/10 site-local, 3fff::/20 documentation and ORCHIDv2
2001:20::/28 public because ipaddress does; an asserted
header / Content-Type / Content-Encoding carrying an email,
SSN or card wrote it into evidence and failures verbatim
while body_excerpt masked the same shapes; duplicate
expect_status list entries and a float screenshot
expect_status passed the runner shapes the claim layer
rejects. Pins (probed sound): chunk extensions and uppercase
hex chunk sizes decode, identity+gzip in either order decodes,
gzip CRC corruption fails, status 600/099/2000 and HTTP/0.9
fail honestly, a 300 with Location asserts as itself, exact
header values keep internal whitespace significant, bidi
needle spellings catch the plain forbidden word, safe-mode
special ranges already refused stay refused and public
addresses stay public, screenshot argv keeps a flag-shaped
URL one argument and viewport bounds refuse before launch.
Local loopback raw servers and a fake browser only; no
external network."""
import gzip
import ipaddress
import os
import socket
import stat
import sys
import threading

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import checks, screenshot  # noqa: E402
from showproof.checks import run_check  # noqa: E402

_SEEN = []
_PORT = [0]
_GZ = gzip.compress(b"hello SECRET needle")


def _resp(status=b"200 OK", headers=(), body=b"hello needle",
          raw=None):
    if raw is not None:
        return raw
    head = b"HTTP/1.1 " + status + b"\r\n"
    for key, value in headers:
        head += key + b": " + value + b"\r\n"
    if not any(k.lower() == b"content-length" for k, _ in headers) \
            and not any(k.lower() == b"transfer-encoding"
                        for k, _ in headers):
        head += b"Content-Length: " + str(len(body)).encode() \
            + b"\r\n"
    return head + b"\r\n" + body


def _chunked(chunks, trailers=b""):
    body = b"".join(b"%x\r\n%s\r\n" % (len(c), c) for c in chunks)
    return _resp(headers=[(b"Transfer-Encoding", b"chunked")],
                 body=body + b"0\r\n" + trailers + b"\r\n")


def _handle(request):
    _SEEN.append(request.decode("latin-1"))
    route = request.split(b"\r\n")[0].decode(
        "latin-1").split(" ")[1].split("?")[0]
    routes = {
        "/ok": _resp(),
        "/info-flood": _resp(raw=(
            b"HTTP/1.1 103 X\r\nContent-Length: 0\r\n\r\n" * 40
            + _resp())),
        "/info-few": _resp(raw=(
            b"HTTP/1.1 103 X\r\nContent-Length: 0\r\n\r\n" * 3
            + _resp())),
        "/trailer-ce": _chunked(
            [_GZ], b"Content-Encoding: gzip\r\n"),
        "/trailer-ct": _chunked(
            [b"Caf\xe9X"],
            b"Content-Type: text/html; charset=iso-8859-1\r\n"),
        "/trailer-cl": _chunked(
            [b"hello"], b"Content-Length: 9999\r\n"),
        "/trailer-ordinary": _chunked(
            [b"hello needle"], b"X-Powered-By: PHP\r\n"),
        "/redir-badport": _resp(
            status=b"302 R", body=b"",
            headers=[(b"Location",
                      b"http://127.0.0.1:99999/ok")]),
        "/redir-port0": _resp(
            status=b"302 R", body=b"",
            headers=[(b"Location", b"http://127.0.0.1:0/ok")]),
        "/redir-spacehost": _resp(
            status=b"302 R", body=b"",
            headers=[(b"Location",
                      b"http://exa mple.invalid/ok")]),
        "/redir-userinfo-badport": _resp(
            status=b"302 R", body=b"",
            headers=[(b"Location",
                      b"http://user:pass123@127.0.0.1:99999/ok")]),
        "/header-pii": _resp(headers=[(
            b"X-Note",
            b"mail jane.doe@example.com SSN 123-45-6789 "
            b"card 4111-1111-1111-1111")]),
        "/ce-pii": _resp(
            headers=[(b"Content-Encoding", b"123-45-6789")]),
        "/ct-pii": _resp(headers=[(
            b"Content-Type",
            b"text/html; x=jane.doe@example.com")]),
        "/chunk-ext": _resp(
            headers=[(b"Transfer-Encoding", b"chunked")],
            body=b"5;ext=val\r\nhello\r\n7\r\n SECRET\r\n"
                 b"0\r\n\r\n"),
        "/chunk-upper": _resp(
            headers=[(b"Transfer-Encoding", b"chunked")],
            body=b"A\r\nhello SECR\r\n2\r\nET\r\n0\r\n\r\n"),
        "/ce-identity-first": _resp(
            headers=[(b"Content-Encoding", b"identity, gzip")],
            body=_GZ),
        "/ce-identity-last": _resp(
            headers=[(b"Content-Encoding", b"gzip, identity")],
            body=_GZ),
        "/gzip-crc": _resp(
            headers=[(b"Content-Encoding", b"gzip")],
            body=_GZ[:-8] + b"\x00\x00\x00\x00" + _GZ[-4:]),
        "/status-600": _resp(status=b"600 Weird"),
        "/status-099": _resp(raw=(
            b"HTTP/1.1 099 Weird\r\nContent-Length: 5\r\n\r\n"
            b"hello")),
        "/http09": _resp(raw=b"hello SECRET"),
        "/redir-300": _resp(
            status=b"300 Multiple", body=b"choose",
            headers=[(b"Location", b"/ok")]),
        "/header-ws": _resp(
            headers=[(b"X-Frame-Options", b"DENY  SAMEORIGIN")]),
        "/bidi": _resp(
            body="hello \u202eTERCES\u202c".encode()),
    }
    return routes.get(route, _resp())


@pytest.fixture(scope="module")
def base():
    sock = socket.socket()
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", 0))
    sock.listen(50)
    _PORT[0] = sock.getsockname()[1]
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
    yield f"http://127.0.0.1:{_PORT[0]}"
    stop.set()
    sock.close()


def _url(base, path, **extra):
    return run_check({"type": "url", "url": base + path, **extra},
                     ".", None)


def test_informational_flood_never_judges_1xx_final(base):
    for extra in ({"expect_status": 103},
                  {"expect_status": "1xx"},
                  {"contains": "needle"}):
        result = _url(base, "/info-flood", **extra)
        assert not result.passed, extra
        assert "informational" in " ".join(result.failures)
    # A few Early Hints before the final response still skip.
    assert _url(base, "/info-few", contains="needle").passed


def test_trailer_framing_fields_fail_closed(base):
    for path, extra in (
            ("/trailer-ce", {"not_contains": "SECRET"}),
            ("/trailer-ce", {"contains": "SECRET"}),
            ("/trailer-ct", {"contains": "Café"}),
            ("/trailer-cl", {"contains": "hello"})):
        result = _url(base, path, **extra)
        assert not result.passed, (path, extra)
        assert "trailer carries" in " ".join(result.failures)
    # Ordinary trailers stay response headers, both ways.
    assert _url(base, "/trailer-ordinary",
                contains="needle").passed
    result = _url(base, "/trailer-ordinary",
                  not_expect_headers=["X-Powered-By"])
    assert not result.passed


def test_redirect_and_probe_bad_authority_refused(base):
    for path in ("/redir-badport", "/redir-port0",
                 "/redir-spacehost",
                 "/redir-userinfo-badport"):
        before = len(_SEEN)
        result = _url(base, path, contains="needle")
        assert not result.passed, path
        assert "redirect target refused" in \
            " ".join(result.failures), (path, result.failures)
        # The refused hop was never fetched (no default-port
        # or percent-encoded-host request followed it).
        assert len(_SEEN) == before + 1, path
        assert "pass123" not in " ".join(result.failures)
    # Screenshot probe: same refusal, no default-port vouch.
    for url in ("http://127.0.0.1:99999/ok",
                "http://user:pass123@127.0.0.1:99999/ok",
                "http://127.0.0.1:0/ok",
                "http://exa mple.invalid/ok"):
        status, detail = checks._probe_http_status(url, 3)
        assert status is None, url
        assert "refused" in detail, (url, detail)
        assert "pass123" not in detail
    # Capture refuses the bad authority before any launch.
    for url in ("http://127.0.0.1:99999/ok",
                "http://127.0.0.1:0/ok",
                "http:///ok"):
        result = screenshot.capture_url(url, "shot.png")
        assert not result["ok"], url
        assert "port" in result["error"], result
    # Direct url check: whitespace host parity with the claim
    # layer (no percent-encoded DNS name fetched).
    result = run_check(
        {"type": "url", "url": "http://exa mple.invalid/ok"},
        ".", None)
    assert not result.passed
    assert "whitespace" in " ".join(result.failures)


def test_safe_mode_non_public_v6_ranges():
    for host in ("fec0::1", "fecf:ffff::1", "3fff::1",
                 "3fff:0fff::1", "2001:20::1", "2001:2f::1"):
        assert not checks._ip_is_public(
            ipaddress.ip_address(host)), host
        with pytest.raises(checks._SafeNetworkBlocked):
            checks._resolve_public_addresses(host, 80)
        assert checks.safe_mode_url_block_reason(
            f"http://[{host}]/") is not None, host
    # Probed sound: already-refused specials stay refused,
    # genuinely public addresses stay public.
    for host in ("100.64.0.1", "192.0.2.1", "198.18.0.1",
                 "240.0.0.1", "::127.0.0.1", "2001:db8::1",
                 "64:ff9b::a9fe:a9fe", "2002:7f00:1::1"):
        assert not checks._ip_is_public(
            ipaddress.ip_address(host)), host
    for host in ("8.8.8.8", "1.1.1.1", "2001:4860:4860::8888",
                 "64:ff9b::808:808"):
        assert checks._ip_is_public(
            ipaddress.ip_address(host)), host


def test_header_evidence_masks_shaped_pii(base):
    result = _url(base, "/header-pii",
                  expect_headers={"X-Note": "nope"})
    assert not result.passed
    shown = str(result.evidence) + " ".join(result.failures)
    for leak in ("jane.doe@example.com", "123-45-6789",
                 "4111-1111-1111-1111"):
        assert leak not in shown, leak
    # The exact asserted value still compares unmasked.
    assert _url(
        base, "/header-pii",
        expect_headers={
            "X-Note": "mail jane.doe@example.com SSN "
                      "123-45-6789 card "
                      "4111-1111-1111-1111"}).passed
    result = _url(base, "/ce-pii")
    assert not result.passed
    assert "123-45-6789" not in str(result.evidence) \
        + " ".join(result.failures)
    result = _url(base, "/ct-pii", contains="needle")
    assert result.passed, result.failures
    assert "jane.doe@example.com" not in str(result.evidence)


def test_status_shape_runner_parity(base):
    # Duplicate list entries: claim layer rejects, runner too,
    # and it fails before fetching.
    before = len(_SEEN)
    result = _url(base, "/ok", expect_status=[200, 200])
    assert not result.passed
    assert "invalid expect_status" in " ".join(result.failures)
    assert len(_SEEN) == before
    assert _url(base, "/ok", expect_status=[200, 204]).passed
    assert _url(base, "/ok", expect_status="2XX").passed
    # Screenshot float expect_status must not compare equal.
    result = run_check(
        {"type": "screenshot", "url": base + "/ok",
         "path": "shot.png", "expect_status": 200.0,
         "chromium_path": "/nonexistent-chromium"},
        ".", None)
    assert not result.passed
    assert "expect_status must be an integer" in \
        " ".join(result.failures)


def test_probed_sound_pins(base, tmp_path):
    # Chunk extensions / uppercase hex decode as served.
    assert _url(base, "/chunk-ext",
                contains="SECRET").passed
    assert _url(base, "/chunk-upper",
                contains="SECRET").passed
    # identity beside gzip, either order, is no transform.
    for path in ("/ce-identity-first", "/ce-identity-last"):
        assert _url(base, path, contains="SECRET").passed, path
    # Corrupt gzip CRC fails, never a partial-body pass.
    assert not _url(base, "/gzip-crc",
                    contains="SECRET").passed
    # Out-of-range / malformed status lines fail honestly.
    result = _url(base, "/status-600")
    assert not result.passed
    assert result.evidence["status"] == 600
    for path in ("/status-099", "/http09"):
        assert not _url(base, path,
                        contains="SECRET").passed, path
    # 300 asserts as itself; it is not auto-followed.
    assert _url(base, "/redir-300",
                expect_status=300).passed
    # Exact header values: internal whitespace is significant.
    assert not _url(
        base, "/header-ws",
        expect_headers={
            "X-Frame-Options": "DENY SAMEORIGIN"}).passed
    assert _url(
        base, "/header-ws",
        expect_headers={
            "X-Frame-Options": "DENY  SAMEORIGIN"}).passed
    # Bidi-spelled needle catches the plain forbidden word,
    # and the displayed reading catches the reversed body.
    assert not _url(base, "/chunk-ext",
                    not_contains="SE\u202eCRET").passed
    assert not _url(base, "/bidi",
                    not_contains="SECRET").passed
    # Screenshot flag injection / viewport lies: a flag-shaped
    # URL stays one argv entry; bad viewports refuse pre-launch.
    fake = tmp_path / "fakebrowser"
    argv_file = tmp_path / "argv.txt"
    fake.write_text(
        f"#!{sys.executable}\n"
        "import sys\n"
        f"open({str(argv_file)!r}, 'w').write(repr(sys.argv))\n"
        "sys.exit(3)\n")
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    out = tmp_path / "shot.png"
    result = screenshot.capture_url(
        "http://127.0.0.1/--screenshot=/tmp/evil.png",
        str(out), chromium_path=str(fake))
    assert not result["ok"]
    argv = argv_file.read_text()
    # One trailing argument, and the only --screenshot= flag
    # is the capture temp file, never the URL's payload.
    assert argv.count("--screenshot=") == 2  # flag + URL text
    assert argv.rstrip("]").endswith(
        "'http://127.0.0.1/--screenshot=/tmp/evil.png'")
    for kwargs in ({"width": 0}, {"width": 16385},
                   {"width": 1280.0}, {"height": True},
                   {"wait_ms": 0}, {"width": 16384,
                                     "height": 16384}):
        result = screenshot.capture_url(
            "http://127.0.0.1/", str(out),
            chromium_path=str(fake), **kwargs)
        assert not result["ok"], kwargs
