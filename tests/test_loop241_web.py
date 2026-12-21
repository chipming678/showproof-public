"""Loop cycle 241 (WEB round 10, adversarial): X-JWT / X-MFA /
X-2FA / X-Sig / X-HMAC / X-DSN / X-Mnemonic claim headers were
not "sensitive" (the parameter side already treated mfa/dsn/
mnemonic as credentials), so they rode cross-origin redirects
verbatim and an asserted X-JWT was recorded unredacted; ?hmac=
rode through URL redaction on both mirrors. SameSite=None and
Partitioned cookies without Secure were carried to the
dashboard where every browser drops them whole, passing login
flows no visitor completes. A standalone 0x80 byte under
charset=gbk read as U+FFFD instead of the € visitors see
(gb18030: U+0080). A 5000-digit Content-Length crashed the
check on Python's int-conversion cap (a latin-1 superscript
digit crashed int() too), and 60k server header values
(Content-Encoding, Content-Type, Transfer-Encoding, an
asserted response header) echoed whole into failures and
evidence. Screenshot capture unlinked the destination before
launch and published whatever landed: a failed capture
destroyed the previous screenshot, a crashed browser's
partial PNG stayed at the destination for a later path-only
check to judge, and a symlink left at the capture name was
published as the shot. Capture now publishes only a
successful regular capture, atomically; control/backslash
URLs Chromium would re-parse to another origin are refused
before launch, and Chromium stderr echoing its argv no longer
leaks the profile/capture-temp paths. Pins: same-origin
redirects keep the new sensitive headers, Secure
SameSite=None/Partitioned cookies still carry on loopback,
cookie Path scoping and Expires/Max-Age precedence, safe-mode
pinning refuses a name resolving [public, private] and never
fetches it, nested-gzip/br bodies fail closed with short
guidance. Local loopback raw servers and a fake browser only;
no external network."""
import base64
import gzip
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
    route = line.split(" ")[1].split("?")[0]
    nested = b"needle"
    for _ in range(5):
        nested = gzip.compress(nested)
    routes = {
        "/echo": _resp(body=b"echo needle"),
        "/admin/panel": _resp(body=b"echo needle"),
        "/administrator": _resp(body=b"echo needle"),
        "/redir-cross": _redir(
            f"http://localhost:{_PORT[0]}/echo".encode()),
        "/redir-same": _redir(b"/echo"),
        "/jwt": _resp(headers=[(b"X-JWT", b"JWTSECRET9"),
                               (b"X-HMAC", b"HMACSECRET9")],
                      body=b"echo needle"),
        "/c-partitioned": _redir(
            b"/echo", b"sess=COOKIE9; Path=/; Partitioned"),
        "/c-partitioned-ok": _redir(
            b"/echo",
            b"sess=COOKIE9; Path=/; Partitioned; Secure; "
            b"SameSite=None"),
        "/c-samesite-none": _redir(
            b"/echo", b"sess=COOKIE9; Path=/; SameSite=None"),
        "/c-samesite-none-ok": _redir(
            b"/echo",
            b"sess=COOKIE9; Path=/; SameSite=None; Secure"),
        "/c-samesite-lax": _redir(
            b"/echo", b"sess=COOKIE9; Path=/; SameSite=Lax"),
        "/c-path": _redir(b"/administrator",
                          b"sess=COOKIE9; Path=/admin"),
        "/c-path-ok": _redir(b"/admin/panel",
                             b"sess=COOKIE9; Path=/admin"),
        "/c-expires-maxage": _redir(
            b"/echo",
            b"sess=COOKIE9; Path=/; "
            b"Expires=Thu, 01 Jan 1970 00:00:00 GMT; "
            b"Max-Age=3600"),
        "/gbk-euro": _resp(
            headers=[(b"Content-Type",
                      b"text/plain; charset=gbk")],
            body=b"price \x80 needle"),
        "/gb18030-80": _resp(
            headers=[(b"Content-Type",
                      b"text/plain; charset=gb18030")],
            body=b"price \x80 needle"),
        "/gbk-pair": _resp(
            headers=[(b"Content-Type",
                      b"text/plain; charset=gbk")],
            body="亐 needle".encode("gbk")),
        "/cl-huge": _resp(raw=(
            b"HTTP/1.1 200 OK\r\nContent-Length: " + b"9" * 5000
            + b"\r\n\r\nhello needle")),
        "/cl-superscript": _resp(raw=(
            b"HTTP/1.1 200 OK\r\nContent-Length: \xb2\r\n"
            b"\r\nhello needle")),
        "/enc-huge": _resp(
            headers=[(b"Content-Encoding", b"x" * 30000)]),
        "/hdr-huge": _resp(headers=[(b"X-Big", b"y" * 30000)]),
        "/nested-gzip": _resp(
            headers=[(b"Content-Encoding",
                      b"gzip, gzip, gzip, gzip, gzip")],
            body=nested),
        "/br": _resp(headers=[(b"Content-Encoding", b"br")],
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


def test_jwt_mfa_hmac_headers_are_sensitive(base):
    headers = {"X-JWT": "JWTSECRET9", "X-MFA": "MFASECRET9",
               "X-2FA": "TWOFASECRET9", "X-Sig": "SIGSECRET9",
               "X-HMAC": "HMACSECRET9", "X-DSN": "DSNSECRET9",
               "X-Mnemonic": "MNEMSECRET9", "X-Cred": "CREDSECRET9"}
    _SEEN.clear()
    result = _url(base, "/redir-cross", contains="needle",
                  headers=headers)
    assert result.passed, result.failures
    for secret in headers.values():
        assert secret not in _SEEN[-1], secret
    # Same-origin redirects keep them (auth-wall flows).
    _SEEN.clear()
    result = _url(base, "/redir-same", contains="needle",
                  headers=headers)
    assert result.passed, result.failures
    assert "JWTSECRET9" in _SEEN[-1]
    # Asserted sensitive response headers record redacted, and
    # a wrong-value failure does not quote the real value.
    result = _url(base, "/jwt",
                  expect_headers={"X-JWT": "JWTSECRET9"})
    assert result.passed, result.failures
    assert result.evidence["response_headers"] == {
        "X-JWT": ["***"]}
    result = _url(base, "/jwt",
                  expect_headers={"X-JWT": "wrong"})
    assert not result.passed
    assert "JWTSECRET9" not in " ".join(result.failures)
    # ?hmac= is a credential parameter on both redaction mirrors.
    for shown in (checks._redact_url(
                      "http://127.0.0.1/x?hmac=HMACSECRET9"),
                  screenshot._shown_url(
                      "http://127.0.0.1/x?hmac=HMACSECRET9")):
        assert "HMACSECRET9" not in shown, shown


def test_samesite_partitioned_require_secure(base):
    for path, carried in (
            ("/c-partitioned", False),
            ("/c-partitioned-ok", True),
            ("/c-samesite-none", False),
            ("/c-samesite-none-ok", True),
            ("/c-samesite-lax", True),
            # Pinned sound: Path=/admin does not leak to
            # /administrator, and Max-Age beats a past Expires.
            ("/c-path", False),
            ("/c-path-ok", True),
            ("/c-expires-maxage", True)):
        _SEEN.clear()
        result = _url(base, path, contains="needle")
        assert result.passed, (path, result.failures)
        assert ("COOKIE9" in _SEEN[-1]) is carried, path


def test_gbk_standalone_80_is_euro(base):
    result = _url(base, "/gbk-euro", contains="€")
    assert result.passed, result.failures
    result = _url(base, "/gbk-euro", not_contains="€")
    assert not result.passed
    # gb18030 spells the same byte U+0080, not €.
    assert _url(base, "/gb18030-80", contains="\u0080").passed
    assert not _url(base, "/gb18030-80", contains="€").passed
    # A 0x80 trail byte in a valid pair is not a standalone €.
    result = _url(base, "/gbk-pair", contains="亐")
    assert result.passed, result.failures
    assert _url(base, "/gbk-pair", not_contains="€").passed


def test_huge_framing_and_header_values_fail_short(base):
    for path in ("/cl-huge", "/cl-superscript"):
        result = _url(base, path, contains="needle")
        assert not result.passed, path
        assert "check errored" not in " ".join(result.failures)
        assert sum(len(f) for f in result.failures) < 400
    result = _url(base, "/enc-huge", contains="needle")
    assert not result.passed
    assert "unsupported Content-Encoding" in result.failures[0]
    assert sum(len(f) for f in result.failures) < 400
    assert len(result.evidence["content_encoding"]) < 600
    # An asserted huge header still compares at full length;
    # only the recorded copy is truncated, with the cut shown.
    result = _url(base, "/hdr-huge",
                  expect_headers={"X-Big": "y" * 30000})
    assert result.passed, result.failures
    shown = result.evidence["response_headers"]["X-Big"][0]
    assert len(shown) < 600 and "more" not in shown
    assert "+29500 chars" in shown
    # Encoding bombs / unsupported encodings fail closed.
    for path in ("/nested-gzip", "/br"):
        result = _url(base, path, not_contains="SECRET")
        assert not result.passed, path


def test_safe_mode_pinning_refuses_mixed_answers(base,
                                                 monkeypatch):
    def fake_getaddrinfo(host, port, **_kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "",
                 ("8.8.8.8", port)),
                (socket.AF_INET, socket.SOCK_STREAM, 6, "",
                 ("127.0.0.1", port))]

    monkeypatch.setattr(checks.socket, "getaddrinfo",
                        fake_getaddrinfo)
    # One private answer blocks the whole name: the pinned
    # connection must not become a coin flip.
    with pytest.raises(checks._SafeNetworkBlocked):
        checks._resolve_public_addresses("public.example", 80)
    # Translation/tunnel literals embedding a private target.
    for host in ("64:ff9b::7f00:1", "2001::7f00:1",
                 "::ffff:127.0.0.1"):
        with pytest.raises(checks._SafeNetworkBlocked):
            checks._resolve_public_addresses(host, 80)
    # Integration: a name resolving to loopback is refused at
    # connect time and never fetched.
    monkeypatch.setattr(
        checks.socket, "getaddrinfo",
        lambda host, port, **_kw: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "",
             ("127.0.0.1", port))])
    before = len(_SEEN)
    result = run_check(
        {"type": "url",
         "url": f"http://public.example:{_PORT[0]}/echo",
         "contains": "needle"}, ".", None, no_commands=True)
    assert not result.passed
    assert result.evidence.get("network_blocked")
    assert len(_SEEN) == before


def _fake_browser(tmp_path, name, body):
    fake = tmp_path / name
    fake.write_text(f"#!{sys.executable}\n" + body)
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    return str(fake)


_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42"
    "mP8Xw8AAwMCAO+ip1sAAAAASUVORK5CYII=")


def test_failed_capture_preserves_destination(tmp_path,
                                              monkeypatch):
    out = tmp_path / "shot.png"
    out.write_bytes(b"PREVIOUS-GOOD")
    shot = ("shot = [a for a in sys.argv "
            "if a.startswith('--screenshot=')][0]"
            ".split('=', 1)[1]\n")
    cases = [
        # Crash, no file written.
        ("import sys; sys.exit(3)\n", {}),
        # Crash after a partial write.
        ("import sys\n" + shot
         + "open(shot, 'wb').write(b'PARTIAL')\nsys.exit(3)\n",
         {}),
        # Clean exit, no screenshot at all.
        ("import sys; sys.exit(0)\n", {}),
        # Clean exit, empty screenshot.
        ("import sys\n" + shot + "open(shot, 'wb').close()\n",
         {}),
        # Timeout with a partial write.
        ("import sys, time\n" + shot
         + "open(shot, 'wb').write(b'PARTIAL')\ntime.sleep(5)\n",
         {"timeout": 0.3}),
    ]
    for index, (body, kwargs) in enumerate(cases):
        fake = _fake_browser(tmp_path, f"fake{index}", body)
        result = screenshot.capture_url(
            "http://127.0.0.1/", str(out), chromium_path=fake,
            **kwargs)
        assert not result["ok"], (index, result)
        assert out.read_bytes() == b"PREVIOUS-GOOD", index
        assert "left untouched" in result["error"], index
    # Oversize publishes nothing either.
    monkeypatch.setattr(screenshot, "MAX_CAPTURE_BYTES", 10)
    fake = _fake_browser(
        tmp_path, "fakebig",
        "import sys\n" + shot
        + "open(shot, 'wb').write(b'x' * 100)\n")
    result = screenshot.capture_url(
        "http://127.0.0.1/", str(out), chromium_path=fake)
    assert not result["ok"] and "limit" in result["error"]
    assert out.read_bytes() == b"PREVIOUS-GOOD"
    monkeypatch.undo()
    # No capture temp litter survives any failure.
    assert not list(tmp_path.glob(".showproof-capture-*"))


def test_capture_link_and_success_atomicity(tmp_path):
    out = tmp_path / "shot.png"
    out.write_bytes(b"PREVIOUS-GOOD")
    target = tmp_path / "target.png"
    target.write_bytes(_PNG)
    shot = ("shot = [a for a in sys.argv "
            "if a.startswith('--screenshot=')][0]"
            ".split('=', 1)[1]\n")
    # A symlink at the capture name is not a capture.
    fake = _fake_browser(
        tmp_path, "fakelink",
        "import os, sys\n" + shot
        + f"os.symlink({str(target)!r}, shot)\n")
    result = screenshot.capture_url(
        "http://127.0.0.1/", str(out), chromium_path=fake)
    assert not result["ok"], result
    assert out.read_bytes() == b"PREVIOUS-GOOD"
    assert target.read_bytes() == _PNG
    # A real capture replaces the previous file atomically and
    # pins its hash.
    fake = _fake_browser(
        tmp_path, "fakeok",
        "import base64, sys\n" + shot
        + "open(shot, 'wb').write(base64.b64decode("
        + repr(base64.b64encode(_PNG)) + "))\n")
    result = screenshot.capture_url(
        "http://127.0.0.1/", str(out), chromium_path=fake)
    assert result["ok"], result
    assert out.read_bytes() == _PNG
    assert result["captured_sha256"]


def test_capture_url_reparse_and_argv_path_scrub(tmp_path):
    out = tmp_path / "shot.png"
    # Tab/newline/backslash URLs Chromium re-parses to another
    # origin fail before any browser launch.
    for url in ("http://127.0.0.1\t@127.0.0.1/",
                "http://127.0.0.1/\n",
                "http://127.0.0.1\\@127.0.0.1/"):
        result = screenshot.capture_url(url, str(out))
        assert not result["ok"], url
        assert "must not contain" in result["error"]
    # Chromium stderr echoing its argv must not leak the
    # profile dir or capture temp path into the receipt.
    fake = _fake_browser(
        tmp_path, "fakeargv",
        "import sys; print(' '.join(sys.argv), "
        "file=sys.stderr); sys.exit(3)\n")
    result = screenshot.capture_url(
        "http://127.0.0.1/x?api_key=KEYSECRET9", str(out),
        chromium_path=fake)
    assert not result["ok"]
    for leak in ("showproof-chromium-", ".showproof-capture-",
                 "KEYSECRET9"):
        assert leak not in result["error"], result["error"]
