"""Loop cycle 110 (WEB round 5): decoded-body search (JSON \\u
escapes and HTML entities hid forbidden text from not_contains
and made contains fail honestly served pages), response-header
assertions (expect_headers / not_expect_headers — previously an
unknown field the runner silently ignored, passing anything),
status classes/lists (expect_status "2xx" / [200, 204]), cookie
prefix rules (__Host-/__Secure- and IP Domain widening were
carried by the jar where every browser drops them), runner
timeout cap parity, plus pins: HTTP/2-style status lines and
unsupported content encodings fail closed, 429/503 are not
retried, Alt-Svc is recorded not followed, IPv6 loopback works
trusted and is blocked in safe mode, TLS verifies against a
local CA and refuses a wrong-host cert, and Authorization is
stripped on a cross-host (127.0.0.1 -> localhost) redirect.
Local raw servers only."""
import gzip
import os
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_check, safe_mode_url_block_reason  # noqa: E402
from showproof.claim import ClaimError, parse_claim  # noqa: E402
from showproof.mcp import _check_url as _fallback_url  # noqa: E402

_SEEN = []
_PORT = [0]


def _resp(status=b"200 OK", headers=(), body=b"hello needle"):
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
    if route == "/json-esc":
        return _resp(headers=[(b"Content-Type", b"application/json")],
                     body=b'{"msg":"SECR\\u0045T needle","ok":true}')
    if route == "/json-suffix":
        return _resp(
            headers=[(b"Content-Type",
                      b"Application/Vnd.Api+JSON; Charset=UTF-8")],
            body=b'{"msg":"SECR\\u0045T"}')
    if route == "/json-invalid-esc":
        return _resp(headers=[(b"Content-Type", b"application/json")],
                     body=b'{"msg":"SECR\\u0045T",,,')
    if route == "/json-key-esc":
        return _resp(headers=[(b"Content-Type", b"application/json")],
                     body=b'{"SECR\\u0045T":1}')
    if route == "/html-entity":
        return _resp(headers=[(b"Content-Type", b"text/html")],
                     body=b"<p>&#83;ECRET needle &amp; more</p>")
    if route == "/hdr":
        return _resp(headers=[(b"X-Version", b"2"),
                              (b"Cache-Control", b"no-store"),
                              (b"X-Version", b"3")],
                     body=b"hello needle")
    if route == "/hdr-cookie":
        return _resp(headers=[(b"Set-Cookie",
                               b"sess=COOKIESECRET9; Path=/; HttpOnly")],
                     body=b"hello needle")
    if route == "/status201":
        return _resp(status=b"201 Created", body=b"made needle")
    if route == "/retry429":
        return _resp(status=b"429 Too Many",
                     headers=[(b"Retry-After", b"0")],
                     body=b"slow down needle")
    if route == "/down503":
        return _resp(status=b"503 Unavailable",
                     headers=[(b"Retry-After", b"0")],
                     body=b"down needle")
    if route == "/early425":
        return _resp(status=b"425 Too Early", body=b"early needle")
    if route == "/altsvc":
        return _resp(headers=[(b"Alt-Svc", b'h3=":443"; ma=86400')],
                     body=b"hello needle")
    if route == "/http2-line":
        return b"HTTP/2 200\r\nContent-Length: 12\r\n\r\nhello needle"
    if route == "/zstd":
        return _resp(headers=[(b"Content-Encoding", b"zstd")],
                     body=b"\x28\xb5\x2f\xfdhello SECRET")
    if route == "/ce-param":
        return _resp(headers=[(b"Content-Encoding", b"gzip;q=1")],
                     body=gzip.compress(b"hello needle SECRET"))
    if route == "/gzip-latin":
        return _resp(
            headers=[(b"Content-Type",
                      b"text/html; charset=iso-8859-1"),
                     (b"Content-Encoding", b"gzip")],
            body=gzip.compress(b"Caf\xe9 needle"))
    if route == "/echo":
        return _resp(body=b"echo needle")
    if route == "/redir-localhost":
        return _resp(status=b"302 R",
                     headers=[(b"Location",
                               f"http://localhost:{_PORT[0]}/echo"
                               .encode())],
                     body=b"")
    if route == "/redir-same":
        return _resp(status=b"302 R",
                     headers=[(b"Location", b"/echo")], body=b"")
    cookies = {
        "/c-host-bad": b"__Host-sess=COOKIESECRET9; Path=/",
        "/c-secure-bad": b"__Secure-sess=COOKIESECRET9; Path=/",
        "/c-domain-ip": b"sess=COOKIESECRET9; Domain=0.0.1; Path=/",
        "/c-path": b"sess=COOKIESECRET9; Path=/admin",
        "/c-expired": b"sess=COOKIESECRET9; Path=/; Max-Age=0",
        "/c-secure-http": b"sess=COOKIESECRET9; Path=/; Secure",
        "/c-good": b"sess=COOKIESECRET9; Path=/",
    }
    if route in cookies:
        target = b"/other/echo" if route == "/c-path" else b"/echo"
        return _resp(status=b"302 R",
                     headers=[(b"Location", target),
                              (b"Set-Cookie", cookies[route])],
                     body=b"")
    if route == "/slow":
        time.sleep(2)
        return _resp()
    return _resp()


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


def test_json_escapes_searched_decoded(base):
    for path in ("/json-esc", "/json-suffix", "/json-invalid-esc",
                 "/json-key-esc"):
        result = _url(base, path, not_contains="SECRET")
        assert not result.passed, path
        assert "forbidden" in " ".join(result.failures)
    # contains is satisfied by the decoded value too.
    result = _url(base, "/json-esc", contains="SECRET")
    assert result.passed, result.failures


def test_html_entities_searched_decoded(base):
    result = _url(base, "/html-entity", not_contains="SECRET")
    assert not result.passed
    result = _url(base, "/html-entity", contains="needle & more")
    assert result.passed, result.failures


def test_expect_headers(base):
    result = _url(base, "/hdr", contains="needle",
                  expect_headers={"x-version": "3",
                                  "Cache-Control": "no-store"},
                  not_expect_headers=["X-Powered-By"])
    assert result.passed, result.failures
    assert result.evidence["response_headers"]["x-version"] == \
        ["2", "3"]
    result = _url(base, "/hdr", expect_headers={"X-Version": "9"})
    assert not result.passed
    assert "X-Version" in " ".join(result.failures)
    result = _url(base, "/hdr", expect_headers={"X-Missing": "1"})
    assert not result.passed
    assert "absent" in " ".join(result.failures)
    result = _url(base, "/hdr", not_expect_headers=["cache-control"])
    assert not result.passed
    assert "must be absent" in " ".join(result.failures)
    # Observed Set-Cookie values are scrubbed from the receipt.
    result = _url(base, "/hdr-cookie",
                  not_expect_headers=["Set-Cookie"])
    assert not result.passed
    assert "COOKIESECRET9" not in str(result.evidence) \
        + str(result.failures)


def test_header_assertion_shapes_fail_without_fetching(base):
    before = len(_SEEN)
    for extra in ({"expect_headers": {}},
                  {"expect_headers": {"Bad Header": "v"}},
                  {"expect_headers": {"X-A": "1", "x-a": "2"}},
                  {"expect_headers": {"X-A": 1}},
                  {"not_expect_headers": []},
                  {"not_expect_headers": "X-A"},
                  {"expect_headers": {"X-A": "1"},
                   "not_expect_headers": ["x-a"]},
                  {"expect_status": "6xx"},
                  {"expect_status": []},
                  {"expect_status": [200, "201"]},
                  {"timeout": 10 ** 9}):
        result = _url(base, "/hdr", **extra)
        assert not result.passed, extra
        with pytest.raises(ClaimError):
            parse_claim({"checks": [
                {"type": "url", "url": base + "/hdr", **extra}]})
    assert len(_SEEN) == before  # validation precedes the fetch


def test_status_classes_and_lists(base):
    for expect in ("2xx", "2XX", [200, 201], [201]):
        result = _url(base, "/status201", expect_status=expect,
                      contains="needle")
        assert result.passed, (expect, result.failures)
    for expect in ("3xx", [200, 204]):
        result = _url(base, "/status201", expect_status=expect)
        assert not result.passed, expect
    parse_claim({"checks": [{"type": "url", "url": base + "/hdr",
                             "expect_status": "2xx",
                             "expect_headers": {"X-A": "1"},
                             "not_expect_headers": ["X-B"]}]})


def test_cookie_prefix_and_domain_rules(base):
    for path in ("/c-host-bad", "/c-secure-bad", "/c-domain-ip",
                 "/c-path", "/c-expired"):
        _SEEN.clear()
        result = _url(base, path, contains="needle")
        assert result.passed, (path, result.failures)
        sent = [line for line in _SEEN[-1].split("\r\n")
                if line.lower().startswith("cookie")]
        assert sent == [], (path, sent)
    # Loopback is a trustworthy origin (loop211): a Secure
    # cookie set over http://127.0.0.1 is sent back, as in a
    # browser — the old pin here asserted stdlib's https-only
    # drop.
    _SEEN.clear()
    result = _url(base, "/c-secure-http", contains="needle")
    assert result.passed, result.failures
    assert "sess=COOKIESECRET9" in _SEEN[-1]
    _SEEN.clear()
    result = _url(base, "/c-good", contains="needle")
    assert result.passed, result.failures
    assert "sess=COOKIESECRET9" in _SEEN[-1]


def test_auth_stripped_cross_host_kept_same_origin(base):
    headers = {"Authorization": "Bearer AUTHSECRET9",
               "X-Api-Key": "KEYSECRET9"}
    _SEEN.clear()
    result = _url(base, "/redir-localhost", contains="needle",
                  headers=headers)
    assert result.passed, result.failures
    assert "AUTHSECRET9" not in _SEEN[-1]
    assert "KEYSECRET9" not in _SEEN[-1]
    _SEEN.clear()
    result = _url(base, "/redir-same", contains="needle",
                  headers=headers)
    assert result.passed, result.failures
    assert "AUTHSECRET9" in _SEEN[-1]


def test_compressed_and_http2ish_fail_closed(base):
    for path in ("/zstd", "/ce-param"):
        result = _url(base, path, not_contains="SECRET")
        assert not result.passed, path
        assert "cannot be verified" in " ".join(result.failures)
    result = _url(base, "/gzip-latin", contains="Café")
    assert result.passed, result.failures
    # An HTTP/2-style status line on an HTTP/1.1 connection is a
    # protocol error, never a judged 200.
    result = _url(base, "/http2-line", contains="needle")
    assert not result.passed
    assert "status" not in result.evidence
    # Alt-Svc is recorded via header assertion, not followed.
    result = _url(base, "/altsvc", contains="needle",
                  expect_headers={"Alt-Svc": 'h3=":443"; ma=86400'})
    assert result.passed, result.failures


def test_no_retry_on_429_503_and_425_exact(base):
    for path, status in (("/retry429", 429), ("/down503", 503)):
        before = len(_SEEN)
        result = _url(base, path, expect_status=status,
                      contains="needle",
                      expect_headers={"Retry-After": "0"})
        assert result.passed, (path, result.failures)
        assert len(_SEEN) - before == 1  # Retry-After not obeyed
    result = _url(base, "/early425", expect_status=425,
                  contains="needle")
    assert result.passed, result.failures


def test_timeout_is_total_deadline(base):
    started = time.monotonic()
    result = _url(base, "/slow", contains="needle", timeout=0.5)
    assert not result.passed
    assert "timed out" in " ".join(result.failures)
    assert time.monotonic() - started < 1.5


def test_ipv6_loopback_trusted_and_safe_blocked(base):
    try:
        sock = socket.socket(socket.AF_INET6)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("::1", 0))
        sock.listen(10)
    except OSError:
        pytest.skip("IPv6 loopback unavailable")
    stop = _serve(sock)
    try:
        url = f"http://[::1]:{sock.getsockname()[1]}/hello"
        result = run_check({"type": "url", "url": url,
                            "contains": "needle"}, ".", None)
        assert result.passed, result.failures
        result = run_check({"type": "url", "url": url,
                            "contains": "needle"}, ".", None,
                           no_commands=True)
        assert not result.passed
        assert "blocked" in " ".join(result.failures)
    finally:
        stop.set()
        sock.close()
    for url in ("http://[0:0:0:0:0:0:0:1]/",
                "http://[::ffff:127.0.0.1]/",
                "http://[64:ff9b::7f00:1]/",
                "http://localhost./", "http://foo.localhost./",
                "https://[::1]/"):
        assert safe_mode_url_block_reason(url) is not None, url
    assert safe_mode_url_block_reason(
        "http://[2606:4700:4700::1111]/") is None


def test_dns_names_fetch_trusted(base):
    # A localhost name (any case) fetches normally for a trusted
    # claim. The inet_aton spellings are judged loopback by safe
    # mode statically, whatever the resolver would do with them.
    result = run_check(
        {"type": "url",
         "url": f"http://LOCALHOST:{_PORT[0]}/hello",
         "contains": "needle"}, ".", None)
    assert result.passed, result.failures
    for url in ("http://127.1/", "http://0x7f.1/",
                "http://0177.1/", "http://2130706433/"):
        assert safe_mode_url_block_reason(url) is not None, url


def test_tls_local_ca_and_wrong_host(base, tmp_path, monkeypatch):
    if not shutil.which("openssl"):
        pytest.skip("openssl required for TLS fixture")
    def run(*args):
        subprocess.run(["openssl", *args], check=True,
                       capture_output=True, cwd=tmp_path)
    # Explicit CA extensions: Python 3.13's default context enables
    # strict X.509 verification, which rejects a CA cert without a
    # keyUsage extension ("CA cert does not include key usage
    # extension"); don't rely on the local openssl config defaults.
    run("req", "-x509", "-newkey", "rsa:2048", "-keyout", "ca.key",
        "-out", "ca.crt", "-days", "1", "-nodes", "-subj",
        "/CN=Test CA",
        "-addext", "basicConstraints=critical,CA:true",
        "-addext", "keyUsage=critical,keyCertSign,cRLSign")
    run("req", "-newkey", "rsa:2048", "-keyout", "srv.key",
        "-out", "srv.csr", "-nodes", "-subj", "/CN=localhost")
    (tmp_path / "ext.cnf").write_text(
        "subjectAltName=DNS:localhost,IP:127.0.0.1\n")
    (tmp_path / "ext2.cnf").write_text(
        "subjectAltName=DNS:other.example\n")
    for cert, ext in (("srv.crt", "ext.cnf"),
                      ("wrong.crt", "ext2.cnf")):
        run("x509", "-req", "-in", "srv.csr", "-CA", "ca.crt",
            "-CAkey", "ca.key", "-CAcreateserial", "-out", cert,
            "-days", "1", "-extfile", ext)

    def serve_tls(cert):
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(str(tmp_path / cert),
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
                        conn = context.wrap_socket(
                            conn, server_side=True)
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
        return sock.getsockname()[1], stop, sock

    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "ca.crt"))
    port, stop, sock = serve_tls("srv.crt")
    try:
        result = run_check(
            {"type": "url", "url": f"https://localhost:{port}/",
             "contains": "needle"}, ".", None)
        assert result.passed, result.failures
    finally:
        stop.set()
        sock.close()
    port, stop, sock = serve_tls("wrong.crt")
    try:
        result = run_check(
            {"type": "url", "url": f"https://localhost:{port}/",
             "contains": "needle"}, ".", None)
        assert not result.passed
        assert "CERTIFICATE_VERIFY_FAILED" in \
            " ".join(result.failures)
    finally:
        stop.set()
        sock.close()


def test_mcp_fallback_parity(base):
    ok, detail = _fallback_url(
        {"type": "url", "url": base + "/json-esc",
         "not_contains": "SECRET"})
    assert not ok, detail
    ok, detail = _fallback_url(
        {"type": "url", "url": base + "/status201",
         "expect_status": "2xx", "contains": "needle",
         "expect_headers": {"Content-Length": "11"},
         "method": "GET", "follow_redirects": True,
         "headers": {"X-Preview": "1"}})
    assert ok, detail
    ok, detail = _fallback_url(
        {"type": "url", "url": base + "/hdr",
         "expect_headers": {"X-Version": "9"}})
    assert not ok, detail
