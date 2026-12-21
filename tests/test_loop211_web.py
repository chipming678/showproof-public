"""Loop cycle 211 (WEB round 9, adversarial): charset labels
were resolved through Python's codec registry, so
charset=utf-32 / cp037 (EBCDIC) bodies decoded as text no
browser reads that way (contains passed on a fake decode) and
charset=rot13/base64/hex crashed the check with a LookupError;
the label list is now the WHATWG allowlist, with the
replacement encoding (iso-2022-kr) reading as U+FFFD and
ecma-118 back on Greek (it was mapped to GBK). Key / X-Key /
Signature / X-Private claim headers were not "sensitive": they
rode cross-origin redirects verbatim, echoed into body
excerpts unscrubbed, and an asserted X-Signature was recorded
unredacted. screenshot.py's redaction mirror had drifted from
checks (pwd/otp/pin/pass/bearer/cookie params and
token-in-username userinfo rode through capture errors), and
its shown URL dropped port 0. A Secure cookie set over
http://localhost / 127.0.0.1 was dropped on the redirect
(stdlib https-only rule) where browsers treat loopback as
trustworthy and carry it, failing honest local login flows.
Bidi/control characters in the claimed URL rode raw into the
receipt and reordered how the recorded URL reads. Pins:
protocol-relative redirect strips credentials, same-origin
keeps X-Key, honest WHATWG labels still decode, safe-mode
static blocks (hex/inet_aton/v4-mapped/percent-encoded
loopback) fetch nothing, redirect loop with expect_status 302
still fails, claim header CRLF refused without fetching,
status class/list, gzip bomb past the cap fails not_contains,
Chromium argv cannot be flag-injected via the URL and
viewport/wait bounds fail before launch. Local loopback raw
servers and a fake browser script only; no external network."""
import base64
import gzip
import json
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
    path = line.split(" ")[1]
    route = path.split("?")[0]
    bomb = gzip.compress(b"needle " + b"A" * (600 * 1024))
    routes = {
        "/echo": _resp(body=b"echo needle"),
        "/loop": _redir(b"/loop"),
        "/redir-cross": _redir(
            f"http://localhost:{_PORT[0]}/echo".encode()),
        "/redir-protorel": _redir(
            f"//localhost:{_PORT[0]}/echo".encode()),
        "/redir-same": _redir(b"/echo"),
        "/sig": _resp(headers=[(b"X-Signature", b"SIGSECRET9"),
                               (b"X-Key", b"KEYSECRET9")],
                      body=b"echo needle"),
        "/c-secure": _redir(
            b"/echo", b"sess=COOKIESECRET9; Path=/; Secure"),
        "/c-host-secure": _redir(
            b"/echo",
            b"__Host-sess=COOKIESECRET9; Path=/; Secure"),
        "/bomb": _resp(headers=[(b"Content-Encoding", b"gzip")],
                       body=bomb),
    }
    # Charset routes: (label, body) — the needle is "hello"
    # unless the body says otherwise.
    charsets = {
        "/cs-rot13": (b"rot13", b"uryyb arrqyr"),
        "/cs-base64": (b"base64", base64.b64encode(b"hello needle")),
        "/cs-hex": (b"hex", b"hello needle".hex().encode()),
        "/cs-cp037": (b"cp037", "hello needle".encode("cp037")),
        "/cs-replacement": (b"iso-2022-kr", b"hello needle"),
        "/cs-iso2": (b"iso-8859-2",
                     "Café needle".encode("iso8859-2")),
        "/cs-koi8": (b"koi8-r", "Привет needle".encode("koi8-r")),
        "/cs-win1251": (b"windows-1251",
                        "Привет needle".encode("cp1251")),
        "/cs-eucjp": (b"euc-jp", "こんにちは needle".encode("euc_jp")),
        "/cs-greek": (b"ecma-118",
                      "αβγ needle".encode("iso8859-7")),
    }
    if route in charsets:
        label, body = charsets[route]
        return _resp(
            headers=[(b"Content-Type",
                      b"text/plain; charset=" + label)],
            body=body)
    if route == "/cs-latin1-meta":
        # latin-1 is not a WHATWG label (latin1 is): the header
        # label is unrecognized, so the meta declaration wins
        # and byte 0x93 reads as a curly quote, not a C1 control.
        return _resp(
            headers=[(b"Content-Type",
                      b"text/html; charset=latin-1")],
            body=b'<meta charset="iso-8859-1">\x93needle\x94')
    if route == "/cs-utf32-meta":
        return _resp(
            headers=[(b"Content-Type",
                      b"text/html; charset=utf-32")],
            body=b'<meta charset="iso-8859-1">Caf\xe9 needle')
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


def test_charset_labels_are_whatwg_allowlist(base):
    # Python-only codec names: no browser decodes these labels,
    # so the needle they spell is not text a visitor reads —
    # and rot13/base64/hex must fail as a check, not crash it.
    for path in ("/cs-rot13", "/cs-base64", "/cs-hex",
                 "/cs-cp037"):
        result = _url(base, path, contains="hello")
        assert not result.passed, (path, result.failures)
        assert "check errored" not in " ".join(result.failures)
    # utf-32 is off the allowlist too (its integration proof is
    # the meta case below: a recognized header label would have
    # ended the sniff before the meta declaration).
    assert not checks._charset_label_recognized("utf-32")
    assert not checks._charset_label_recognized("latin-1")
    assert checks._charset_label_recognized("latin1")
    # The replacement encoding errors on the first byte: an
    # ASCII needle under iso-2022-kr reads as U+FFFD.
    result = _url(base, "/cs-replacement", contains="hello")
    assert not result.passed
    result = _url(base, "/cs-replacement", not_contains="hello")
    assert result.passed, result.failures
    # An unrecognized header label does not end sniffing: the
    # meta declaration still wins (latin-1, utf-32).
    result = _url(base, "/cs-latin1-meta", contains="“needle”")
    assert result.passed, result.failures
    result = _url(base, "/cs-utf32-meta", contains="Café")
    assert result.passed, result.failures
    # Honest WHATWG labels still decode as a browser reads them.
    for path, needle in (("/cs-iso2", "Café"),
                         ("/cs-koi8", "Привет"),
                         ("/cs-win1251", "Привет"),
                         ("/cs-eucjp", "こんにちは"),
                         ("/cs-greek", "αβγ")):
        result = _url(base, path, contains=needle)
        assert result.passed, (path, result.failures)


def test_key_signature_headers_are_sensitive(base):
    headers = {"X-Key": "KEYSECRET9", "Signature": "SIGSECRET9",
               "X-Private": "PRIVSECRET9",
               "Signing-Key": "SIGNSECRET9"}
    # Cross-origin (and protocol-relative) redirects strip them.
    for path in ("/redir-cross", "/redir-protorel"):
        _SEEN.clear()
        result = _url(base, path, contains="needle",
                      headers=headers)
        assert result.passed, (path, result.failures)
        for secret in headers.values():
            assert secret not in _SEEN[-1], (path, secret)
    # Same-origin redirects keep them (auth-wall flows).
    _SEEN.clear()
    result = _url(base, "/redir-same", contains="needle",
                  headers=headers)
    assert result.passed, result.failures
    assert "KEYSECRET9" in _SEEN[-1]
    # Asserted sensitive response headers are recorded redacted,
    # and a wrong-value failure does not quote the real value.
    result = _url(base, "/sig",
                  expect_headers={"X-Signature": "SIGSECRET9",
                                  "X-Key": "KEYSECRET9"})
    assert result.passed, result.failures
    assert result.evidence["response_headers"] == {
        "X-Signature": ["***"], "X-Key": ["***"]}
    result = _url(base, "/sig",
                  expect_headers={"X-Signature": "wrong"})
    assert not result.passed
    assert "SIGSECRET9" not in " ".join(result.failures)
    # Plain words ending in "key" are not credentials.
    assert not checks._is_sensitive_header("X-Monkey")
    assert checks._is_sensitive_header("Passkey")


def test_screenshot_redaction_mirror_in_sync():
    shown = screenshot._shown_url(
        "http://user:pass@127.0.0.1:0/x?pwd=PWDSECRET9"
        "&otp=OTPSECRET9&pin=PINSECRET9&bearer=BEARSECRET9"
        "&cookie=COOKSECRET9&pass=PASSSECRET9"
        "#passcode=CODESECRET9")
    for secret in ("PWDSECRET9", "OTPSECRET9", "PINSECRET9",
                   "BEARSECRET9", "COOKSECRET9", "PASSSECRET9",
                   "CODESECRET9"):
        assert secret not in shown, shown
    assert ":0/" in shown  # port 0 is real text, not dropped
    # Token-in-username userinfo is scrubbed from capture output.
    scrubbed = screenshot._scrub_capture_output(
        "failed http://TOKENUSER9@127.0.0.1/x?pwd=PWDSECRET9",
        "http://TOKENUSER9@127.0.0.1/x?pwd=PWDSECRET9")
    assert "TOKENUSER9" not in scrubbed
    assert "PWDSECRET9" not in scrubbed


def test_secure_cookie_carried_on_loopback(base):
    for host in ("127.0.0.1", "localhost"):
        for path in ("/c-secure", "/c-host-secure"):
            _SEEN.clear()
            result = run_check(
                {"type": "url",
                 "url": f"http://{host}:{_PORT[0]}{path}",
                 "contains": "needle"}, ".", None)
            assert result.passed, (host, path, result.failures)
            assert "COOKIESECRET9" in _SEEN[-1], (host, path)
    # A non-loopback http host keeps the https-only rule.
    policy = checks._BrowserCookiePolicy()

    class _Cookie:
        secure = True

    class _Request:
        type = "http"
        full_url = "http://example.com/echo"

    assert not policy.return_ok_secure(_Cookie(), _Request())
    _Request.full_url = "http://127.0.0.1/echo"
    assert policy.return_ok_secure(_Cookie(), _Request())


def test_bidi_controls_percent_encoded_in_receipt(base):
    result = _url(base, "/echo\u202egnp.exe", contains="needle")
    assert result.passed, result.failures
    assert "\u202e" not in result.evidence["url"]
    assert "%E2%80%AE" in result.evidence["url"]
    assert "\u202e" not in screenshot._shown_url(
        "http://127.0.0.1/echo\u202egnp.exe")


def test_probed_sound_pins(base):
    # Safe mode: static blocks fetch nothing, in every spelling
    # a resolver/browser accepts for loopback.
    for url in ("http://127.0.0.1/", "http://0x7f000001/",
                "http://2130706433/", "http://0177.0.0.1/",
                "http://[::ffff:127.0.0.1]/",
                "http://%31%32%37.0.0.1/", "http://localhost./",
                "http://169.254.169.254/"):
        assert checks.safe_mode_url_block_reason(url), url
    assert checks.safe_mode_url_block_reason(
        "http://8.8.8.8/") is None
    before = len(_SEEN)
    result = run_check({"type": "url", "url": base + "/echo",
                        "contains": "needle"}, ".", None,
                       no_commands=True)
    assert not result.passed
    assert result.evidence.get("network_blocked")
    assert len(_SEEN) == before  # never fetched
    # A redirect loop is not a final page even when the claim
    # asserts the 302 itself without follow_redirects: false.
    result = _url(base, "/loop", expect_status=302, timeout=5)
    assert not result.passed
    assert "redirect loop" in " ".join(result.failures)
    # Claim header injection is refused before any fetch.
    before = len(_SEEN)
    result = _url(base, "/echo", contains="needle",
                  headers={"X-A": "v\r\nInjected: 1"})
    assert not result.passed
    assert len(_SEEN) == before
    # Status class and list semantics.
    assert _url(base, "/echo", expect_status="2xx").passed
    assert _url(base, "/echo", expect_status=[201, 200]).passed
    assert not _url(base, "/echo", expect_status="3xx").passed
    assert not _url(base, "/echo", expect_status=[201]).passed
    # A gzip bomb past the read cap: not_contains over the
    # unread tail is unverifiable, never a pass.
    result = _url(base, "/bomb", not_contains="SECRET")
    assert not result.passed
    assert result.evidence.get("body_truncated")


def test_chromium_argv_and_bounds(tmp_path):
    # Flag injection via claim fields fails before launch.
    for kwargs in ({"width": 16385}, {"height": 0},
                   {"width": 16384, "height": 16384},
                   {"wait_ms": 0}, {"wait_ms": 600001},
                   {"timeout": float("nan")}):
        result = screenshot.capture_url(
            "http://127.0.0.1/", str(tmp_path / "x.png"), **kwargs)
        assert not result["ok"], kwargs
    result = screenshot.capture_url(
        "--screenshot=/tmp/evil.png", str(tmp_path / "x.png"))
    assert not result["ok"]
    # A fake browser records its argv: the URL is one final
    # argument however flag-like its path/query look, and the
    # capture lands atomically at the destination.
    fake = tmp_path / "fake-chromium"
    png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42"
        "mP8Xw8AAwMCAO+ip1sAAAAASUVORK5CYII=")
    fake.write_text(
        f"#!{sys.executable}\n"
        "import base64, json, os, sys\n"
        "shot = [a for a in sys.argv "
        "if a.startswith('--screenshot=')][0].split('=', 1)[1]\n"
        "with open(os.path.join(os.path.dirname(shot), "
        "'argv.json'), 'w') as fh:\n"
        "    json.dump(sys.argv, fh)\n"
        "with open(shot, 'wb') as fh:\n"
        f"    fh.write(base64.b64decode({base64.b64encode(png)!r}))\n")
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    out = tmp_path / "shot.png"
    url = "http://127.0.0.1/--gpu-process?x=--screenshot=/tmp/evil"
    result = screenshot.capture_url(
        url, str(out), width=800, height=600,
        chromium_path=str(fake))
    assert result["ok"], result
    argv = json.loads((tmp_path / "argv.json").read_text())
    assert argv[-1] == url
    assert "--force-device-scale-factor=1" in argv
    assert "--window-size=800,600" in argv
    assert out.read_bytes() == png
    assert result["captured_sha256"]
