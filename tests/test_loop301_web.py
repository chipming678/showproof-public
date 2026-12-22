"""Loop cycle 301 (WEB round 12, adversarial): urllib drained
the redirect body with an unbounded fp.read() before following,
so a 302 with a huge/endless/trickling body held the check to
its total deadline (or filled memory inside it) for a body
nobody judges, and the chain claimed a hop never taken; the
redirect is now followed on its headers, body closed unread,
like a browser. A chunked 204 (and any 205) body was read as
content, so contains PASSed over SECRET a fetch client never
sees (the Content-Length form of the same 204 read empty);
content on a null-body status now fails closed, and chunked
304/101 bytes no longer land in body_excerpt. A redirect-minted
userinfo hop recorded the bare clean URL, hiding that the
landing page was authenticated; the chain now shows ***@.
URL normalization keeps the browser serialization: default
port dropped, empty path spelled "/". Pins (probed sound):
redirect cap boundary (10 hops pass, 11 fail, self-loop and
query-varying loops bounded, chain counts only taken hops),
redirects to file/gopher/ftp/data/javascript/ws/blob refused
in normal and safe mode, safe-mode hop re-validation and
resolve-validate-pin parity under a rebinding resolver,
IPv6 zone-id / inet_aton spellings blocked in safe mode,
br/zstd/parameterized Content-Encoding mislabels fail closed,
double-gzip and chunk-split needle/gzip/UTF-8/entity decode,
gzip bomb truncated with not_contains unverifiable, exact-cap
gzip complete, slow-loris body/header trickle hits the total
deadline, HEAD judged as HEAD (contains refused, method
recorded) with fetch-spec method rewriting, cache headers
never serve a stale copy (every run refetches; a claimed
conditional 304 has no body to verify), self-signed TLS named
live and expired/wrong-host named at unit level, header flood
refused, Refresh/Content-Location do not move final_url,
redirect-minted PII masked, status reason phrase not recorded.
Local loopback raw servers only; no external network."""
import email.message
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

from showproof import checks, checks_url  # noqa: E402
from showproof.checks import run_check  # noqa: E402


@pytest.fixture(autouse=True)
def _no_env_proxy(monkeypatch):
    # Safe-mode tests simulate a public name resolving to the
    # loopback fixture; an operator env proxy would (correctly)
    # be asked for that pinned address instead of connecting
    # directly. Proxy routing itself is covered in
    # test_fix5_proxy_url.py.
    for name in ("http_proxy", "HTTP_PROXY", "https_proxy",
                 "HTTPS_PROXY", "all_proxy", "ALL_PROXY",
                 "no_proxy", "NO_PROXY"):
        monkeypatch.delenv(name, raising=False)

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
    if not any(k.lower() in (b"content-length",
                             b"transfer-encoding")
               for k, _ in headers):
        head += b"Content-Length: " + str(len(body)).encode() \
            + b"\r\n"
    return head + b"\r\n" + body


def _chunked(chunks, status=b"200 OK", headers=(), trailers=b""):
    body = b"".join(b"%x\r\n%s\r\n" % (len(c), c)
                    for c in chunks)
    return _resp(status,
                 list(headers)
                 + [(b"Transfer-Encoding", b"chunked")],
                 body + b"0\r\n" + trailers + b"\r\n")


def _handle(request, conn):
    _SEEN.append(request.decode("latin-1"))
    method, route = request.split(b"\r\n")[0].decode(
        "latin-1").split(" ")[:2]
    path = route.split("?")[0]
    if path.startswith("/chain"):
        n = int(path[6:] or 0)
        if n < 20:
            return _resp(b"302 R", [(b"Location",
                                     f"/chain{n + 1}".encode())],
                         b"")
        return _resp()
    if path == "/loop":
        return _resp(b"302 R", [(b"Location", b"/loop")], b"")
    if path == "/loopq":
        n = int(route.split("=")[1]) if "=" in route else 0
        return _resp(b"302 R",
                     [(b"Location", f"/loopq?n={n + 1}".encode())],
                     b"")
    if path == "/redir-trickle-body":
        conn.sendall(b"HTTP/1.1 302 R\r\nLocation: /ok\r\n"
                     b"Content-Length: 100\r\n\r\nxxxxx")
        time.sleep(10)
        return None
    if path == "/redir-big-body":
        return _resp(b"302 R", [(b"Location", b"/ok")],
                     b"X" * (4 * 1024 * 1024))
    if path.startswith("/scheme-"):
        loc = {
            "file": b"file:///etc/passwd",
            "gopher": b"gopher://127.0.0.1/x",
            "ftp": b"ftp://127.0.0.1/x",
            "data": b"data:text/plain,SECRET",
            "javascript": b"javascript:alert(1)",
            "ws": b"ws://127.0.0.1/x",
            "blob": b"blob:http://x/1",
        }[path[8:]]
        return _resp(b"302 R", [(b"Location", loc)],
                     b"redir SECRET body")
    if path == "/redir-private":
        return _resp(b"302 R", [(b"Location",
                                 f"http://127.0.0.1:{_PORT[0]}/ok"
                                 .encode())], b"")
    if path == "/redir-userinfo":
        return _resp(b"302 R", [(b"Location",
                                 f"http://tokuser99:p%40ss99@"
                                 f"127.0.0.1:{_PORT[0]}/echo"
                                 .encode())], b"")
    if path == "/echo":
        return _resp(body=request)
    if path == "/trickle-body":
        conn.sendall(b"HTTP/1.1 200 OK\r\n"
                     b"Content-Length: 100\r\n\r\nhello ")
        time.sleep(10)
        return None
    if path == "/trickle-headers":
        conn.sendall(b"HTTP/1.1 200 OK\r\nX-One: 1\r\n")
        time.sleep(10)
        return None
    if path == "/head-vs-get":
        if method == "HEAD":
            return _resp(headers=[(b"X-Mode", b"head-ok")],
                         body=b"")
        return _resp(b"500 Err", [(b"X-Mode", b"get-broken")],
                     b"broken SECRET")
    if path == "/cond":
        if b"If-None-Match" in request:
            return _resp(b"304 Not Modified",
                         [(b"ETag", b'"v1"')], b"")
        return _resp(headers=[
            (b"ETag", b'"v1"'),
            (b"Cache-Control",
             b"max-age=31536000, immutable")])
    if path.startswith("/method-"):
        return _resp(path.split("-")[1].encode() + b" R",
                     [(b"Location", b"/echo-method")], b"")
    if path == "/echo-method":
        return _resp(body=method.encode() + b" needle")
    routes = {
        "/ok": _resp(),
        "/204-cl": _resp(b"204 No Content",
                         [(b"Content-Length", b"6")], b"SECRET"),
        "/204-chunk": _chunked([b"SECRET"], b"204 No Content"),
        "/204-gzip": _resp(b"204 No Content",
                           [(b"Content-Encoding", b"gzip")], _GZ),
        "/204-empty": _resp(b"204 No Content",
                            [(b"Content-Length", b"0")], b""),
        "/204-chunk-empty": _chunked(
            [], b"204 No Content",
            trailers=b"X-Trailer: present\r\n"),
        "/205-cl": _resp(b"205 Reset",
                         [(b"Content-Length", b"6")], b"SECRET"),
        "/205-chunk": _chunked([b"SECRET"], b"205 Reset"),
        "/205-gzip": _resp(b"205 Reset",
                           [(b"Content-Encoding", b"gzip")], _GZ),
        "/205-empty": _resp(b"205 Reset",
                            [(b"Content-Length", b"0")], b""),
        "/304-chunk": _chunked([b"SECRET"],
                               b"304 Not Modified"),
        "/br-plain": _resp(headers=[(b"Content-Encoding",
                                     b"br")],
                           body=b"hello SECRET"),
        "/zstd-plain": _resp(headers=[(b"Content-Encoding",
                                       b"zstd")],
                             body=b"hello SECRET"),
        "/ce-param": _resp(headers=[(b"Content-Encoding",
                                     b"gzip;q=0")], body=_GZ),
        "/double-gzip": _resp(
            headers=[(b"Content-Encoding", b"gzip, gzip")],
            body=gzip.compress(_GZ)),
        "/gzip-bomb": _resp(
            headers=[(b"Content-Encoding", b"gzip")],
            body=gzip.compress(b"A" * (600 * 1024) + b"SECRET")),
        "/chunk-split-needle": _chunked([b"hello SEC",
                                         b"RET needle"]),
        "/chunk-split-gzip": _chunked(
            [_GZ[:5], _GZ[5:12], _GZ[12:]],
            headers=[(b"Content-Encoding", b"gzip")]),
        "/chunk-split-entity": _chunked(
            [b"<p>&#83;EC", b"RET</p>"],
            headers=[(b"Content-Type", b"text/html")]),
        "/many-headers": _resp(headers=[
            (f"X-H{i}".encode(), b"v") for i in range(150)]),
        "/refresh": _resp(headers=[(b"Refresh", b"0; url=/ok")],
                          body=b"refresh needle"),
        "/content-location": _resp(
            headers=[(b"Content-Location", b"/other")]),
        "/redir-pii": _resp(b"302 R", [(b"Location",
                                        b"/ok?email=jane.doe@"
                                        b"example.com&ssn="
                                        b"123-45-6789")], b""),
        "/reason-pii": _resp(
            b"404 jane.doe@example.com 123-45-6789", [],
            b"missing"),
        "/redir-dotseg": _resp(b"302 R",
                               [(b"Location", b"/a/b/../../ok")],
                               b""),
        "/redir-pctdot": _resp(b"302 R",
                               [(b"Location", b"/a/%2e%2e/ok")],
                               b""),
    }
    if path == "/chunk-split-utf8":
        raw = "é SECRET".encode()
        return _chunked([b"hello Caf", raw[:1], raw[1:]])
    return routes.get(path, _resp())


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
            conn.settimeout(12)
            data = b""
            while b"\r\n\r\n" not in data and len(data) < 65536:
                chunk = conn.recv(4096)
                if not chunk:
                    break
                data += chunk
            if data:
                out = _handle(data, conn)
                if out:
                    conn.sendall(out)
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


def _count(path):
    return sum(1 for seen in _SEEN
               if seen.split(" ")[1].split("?")[0] == path)


# ------------------------------------------------------- redirects --

def test_redirect_cap_boundary(base):
    before = _count("/chain20")
    result = _url(base, "/chain10", contains="needle")
    assert result.passed, result.failures
    assert len(result.evidence["redirect_chain"]) == 10
    assert _count("/chain20") == before + 1
    # The 11th hop is refused before it is taken: the chain
    # still counts only the 10 hops actually fetched.
    result = _url(base, "/chain9", contains="needle")
    assert not result.passed
    assert "too many redirects" in " ".join(result.failures)
    assert len(result.evidence["redirect_chain"]) == 10
    assert result.evidence["location"] == "/chain20"


def test_redirect_loops_bounded(base):
    before = _count("/loop")
    result = _url(base, "/loop", expect_status=302)
    assert not result.passed
    assert "redirect loop" in " ".join(result.failures)
    assert len(result.evidence["redirect_chain"]) == 4
    assert _count("/loop") == before + 5
    # A query-varying loop never repeats a URL; the hop cap
    # still bounds it.
    result = _url(base, "/loopq?n=0", expect_status=302)
    assert not result.passed
    assert "redirect loop" in " ".join(result.failures)
    assert len(result.evidence["redirect_chain"]) == 10


def test_redirect_body_never_drained(base):
    # The 302 body trickles for 10s; the target must be
    # fetched on the headers, inside a 5s deadline.
    result = _url(base, "/redir-trickle-body",
                  contains="needle", timeout=5)
    assert result.passed, result.failures
    assert result.evidence["final_url"] == base + "/ok"
    result = _url(base, "/redir-big-body", contains="needle")
    assert result.passed, result.failures


@pytest.mark.parametrize("scheme", ["file", "gopher", "ftp",
                                    "data", "javascript", "ws",
                                    "blob"])
def test_redirect_to_non_http_scheme_refused(base, scheme):
    result = _url(base, f"/scheme-{scheme}", expect_status=302,
                  not_contains="SECRET")
    assert not result.passed, scheme
    assert "non-http" in " ".join(result.failures), \
        (scheme, result.failures)


def test_redirect_scheme_refused_in_safe_mode(base, monkeypatch):
    calls = []

    def fake_resolve(host, port):
        calls.append(host)
        return [(socket.AF_INET, ("127.0.0.1", port))]

    monkeypatch.setattr(checks_url, "_resolve_public_addresses",
                        fake_resolve)
    result = run_check(
        {"type": "url",
         "url": f"http://public.example:{_PORT[0]}/scheme-file",
         "expect_status": 302}, ".", None, no_commands=True)
    assert not result.passed
    assert "non-http" in " ".join(result.failures)
    # Only the first hop was ever connected to.
    assert calls == ["public.example"]


def test_redirect_userinfo_chain_discloses_auth(base):
    result = _url(base, "/redir-userinfo")
    assert result.passed, result.failures
    hop = result.evidence["redirect_chain"][0]
    assert hop["to"] == base.replace("http://", "http://***@") \
        + "/echo"
    assert "p@ss99" not in str(result.evidence)
    assert "tokuser99" not in str(result.evidence)


# --------------------------------------------------------- safe mode --

def test_safe_mode_revalidates_each_redirect_hop(base,
                                                 monkeypatch):
    calls = []

    def fake_resolve(host, port):
        calls.append(host)
        if len(calls) == 1:
            return [(socket.AF_INET, ("127.0.0.1", port))]
        raise checks._blocked_network_error(host, "127.0.0.1")

    monkeypatch.setattr(checks_url, "_resolve_public_addresses",
                        fake_resolve)
    before = _count("/ok")
    result = run_check(
        {"type": "url",
         "url": f"http://public.example:{_PORT[0]}"
                "/redir-private"},
        ".", None, no_commands=True)
    assert not result.passed
    assert "blocked by --no-commands" in " ".join(result.failures)
    assert calls == ["public.example", "127.0.0.1"]
    assert _count("/ok") == before


def test_safe_mode_address_fallback(base, monkeypatch):
    closed = socket.socket()
    closed.bind(("127.0.0.1", 0))
    closed_port = closed.getsockname()[1]
    closed.close()

    def fake_resolve(host, port):
        return [(socket.AF_INET, ("127.0.0.1", closed_port)),
                (socket.AF_INET, ("127.0.0.1", port))]

    monkeypatch.setattr(checks_url, "_resolve_public_addresses",
                        fake_resolve)
    result = run_check(
        {"type": "url",
         "url": f"http://public.example:{_PORT[0]}/ok",
         "contains": "needle"}, ".", None, no_commands=True)
    assert result.passed, result.failures


def test_dns_rebinding_resolve_validate_pin(monkeypatch):
    answers = []

    def fake_gai(host, port, **kwargs):
        answers.append(host)
        if len(answers) == 1:
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "",
                     ("93.184.216.34", port))]
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "",
                 ("127.0.0.1", port))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_gai)
    # One resolution, validated, and the validated sockaddr is
    # what the caller pins to (no second lookup to rebind).
    assert checks._resolve_public_addresses(
        "rebind.example", 80) == [
            (socket.AF_INET, ("93.184.216.34", 80))]
    assert len(answers) == 1
    with pytest.raises(checks._SafeNetworkBlocked):
        checks._resolve_public_addresses("rebind.example", 80)


def test_safe_mode_zone_and_aton_spellings_blocked():
    for url in ("http://[fe80::1%25eth0]/",
                "http://[fe80::1%eth0]/",
                "http://[::ffff:127.0.0.1]/",
                "http://0177.0.0.1/", "http://0x7f.1/",
                "http://2130706433/", "http://127.1/",
                "http://localhost./", "http://sub.localhost./"):
        assert checks.safe_mode_url_block_reason(url), url
    # A public IPv6 literal with a zone id resolves to the
    # address itself; the zone never widens the target.
    assert checks._resolve_public_addresses(
        "2606:4700:4700::1111%25eth0", 443) == [
            (socket.AF_INET6,
             ("2606:4700:4700::1111", 443, 0, 0))]


# ------------------------------------------------------ null bodies --

@pytest.mark.parametrize("path,status", [
    ("/204-cl", 204), ("/204-chunk", 204), ("/204-gzip", 204),
    ("/205-cl", 205), ("/205-chunk", 205), ("/205-gzip", 205)])
def test_null_body_status_carrying_content_fails(base, path,
                                                 status):
    for extra in ({"contains": "SECRET"},
                  {"not_contains": "SECRET"}, {}):
        result = _url(base, path, expect_status=status, **extra)
        assert not result.passed, (path, extra)
        assert f"HTTP {status} response carries a body" in \
            " ".join(result.failures), (path, result.failures)


def test_genuinely_empty_null_body_honest(base):
    for path, status in (("/204-empty", 204),
                         ("/205-empty", 205)):
        assert _url(base, path, expect_status=status,
                    not_contains="SECRET").passed
        assert not _url(base, path, expect_status=status,
                        contains="SECRET").passed
    # Empty chunked 204: trailers are still response headers.
    result = _url(base, "/204-chunk-empty", expect_status=204,
                  not_contains="SECRET",
                  expect_headers={"X-Trailer": "present"})
    assert result.passed, result.failures


def test_304_chunked_body_not_quoted(base):
    result = _url(base, "/304-chunk", expect_status=304,
                  contains="SECRET")
    assert not result.passed
    assert "no body to verify" in " ".join(result.failures)
    assert result.evidence["body_excerpt"] == ""
    assert "SECRET" not in str(result.evidence)


# --------------------------------------------------------- encoding --

@pytest.mark.parametrize("path", ["/br-plain", "/zstd-plain",
                                  "/ce-param"])
def test_content_encoding_mislabel_fails_closed(base, path):
    for extra in ({"contains": "SECRET"},
                  {"not_contains": "SECRET"}):
        result = _url(base, path, **extra)
        assert not result.passed, (path, extra)
        assert "unsupported Content-Encoding" in \
            " ".join(result.failures)


def test_double_gzip_and_chunk_split_boundaries(base):
    assert _url(base, "/double-gzip",
                contains="SECRET").passed
    for path in ("/chunk-split-needle", "/chunk-split-gzip",
                 "/chunk-split-utf8", "/chunk-split-entity"):
        result = _url(base, path, not_contains="SECRET")
        assert not result.passed, path
        assert "forbidden" in " ".join(result.failures), path


def test_gzip_bomb_truncated_not_contains_unverifiable(base):
    result = _url(base, "/gzip-bomb", not_contains="SECRET")
    assert not result.passed
    assert result.evidence["body_truncated"] is True
    assert "cannot be verified over the unread tail" in \
        " ".join(result.failures)


def test_gzip_exact_cap_boundary():
    headers = email.message.Message()
    headers["Content-Encoding"] = "gzip"
    for size, truncated in ((99, False), (100, False),
                            (101, True)):
        _text, got_truncated, error = checks._decode_http_body(
            gzip.compress(b"A" * size), headers, 100)
        assert error is None
        assert got_truncated is truncated, size


# --------------------------------------------------- slow / headers --

@pytest.mark.parametrize("path", ["/trickle-body",
                                  "/trickle-headers"])
def test_slow_loris_hits_total_deadline(base, path):
    result = _url(base, path, contains="needle", timeout=1)
    assert not result.passed
    assert "timed out after 1s" in " ".join(result.failures)
    assert "status" not in result.evidence


def test_header_flood_refused(base):
    result = _url(base, "/many-headers", contains="needle")
    assert not result.passed
    assert "more than 100 headers" in " ".join(result.failures)


# ----------------------------------------------------- HEAD / cache --

def test_head_judged_as_head(base):
    result = _url(base, "/head-vs-get", method="head",
                  expect_headers={"X-Mode": "head-ok"})
    assert result.passed, result.failures
    assert result.evidence["method"] == "HEAD"
    result = _url(base, "/head-vs-get", method="HEAD",
                  not_contains="SECRET")
    assert not result.passed
    assert "HEAD response has no body" in \
        " ".join(result.failures)
    # The GET really is broken; HEAD proof never claimed it.
    assert not _url(base, "/head-vs-get",
                    contains="needle").passed


@pytest.mark.parametrize("method,code,want", [
    ("POST", "301", "GET"), ("POST", "303", "GET"),
    ("POST", "307", "POST"), ("PUT", "303", "GET"),
    ("PUT", "307", "PUT"), ("DELETE", "308", "DELETE")])
def test_redirect_method_rewriting(base, method, code, want):
    result = _url(base, f"/method-{code}", method=method,
                  contains=f"{want} needle")
    assert result.passed, (method, code, result.failures)


def test_cache_headers_never_serve_stale(base):
    before = _count("/cond")
    for _ in range(2):
        assert _url(base, "/cond", contains="needle").passed
    # Immutable/max-age notwithstanding, both runs fetched.
    assert _count("/cond") == before + 2
    result = _url(base, "/cond",
                  headers={"If-None-Match": '"v1"'},
                  expect_status=304, contains="needle")
    assert not result.passed
    assert "no body to verify" in " ".join(result.failures)
    assert _url(base, "/cond",
                headers={"If-None-Match": '"v1"'},
                expect_status=304).passed


# -------------------------------------------------------------- TLS --

def test_tls_error_names():
    for message, named in (
            ("[SSL: CERTIFICATE_VERIFY_FAILED] certificate "
             "verify failed: self-signed certificate",
             "self-signed"),
            ("[SSL: CERTIFICATE_VERIFY_FAILED] certificate "
             "verify failed: certificate has expired",
             "expired"),
            ("Hostname mismatch, certificate is not valid "
             "for '127.0.0.1'", "Hostname mismatch"),
            ("[SSL: WRONG_VERSION_NUMBER] wrong version "
             "number", "WRONG_VERSION")):
        friendly = checks._friendly_request_error(message)
        assert friendly.startswith("TLS/certificate error")
        assert named in friendly


@pytest.mark.skipif(shutil.which("openssl") is None,
                    reason="openssl not installed")
def test_self_signed_tls_refused_live(tmp_path):
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048",
         "-keyout", str(tmp_path / "k.pem"),
         "-out", str(tmp_path / "c.pem"), "-days", "1", "-nodes",
         "-subj", "/CN=localhost",
         "-addext",
         "subjectAltName=DNS:localhost,IP:127.0.0.1"],
        check=True, capture_output=True)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(str(tmp_path / "c.pem"),
                            str(tmp_path / "k.pem"))
    sock = socket.socket()
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", 0))
    sock.listen(5)
    port = sock.getsockname()[1]
    stop = threading.Event()

    def serve():
        sock.settimeout(0.2)
        while not stop.is_set():
            try:
                conn, _ = sock.accept()
            except OSError:
                continue

            def one(conn=conn):
                try:
                    with context.wrap_socket(
                            conn, server_side=True) as tls:
                        tls.recv(65536)
                        tls.sendall(_resp())
                except OSError:
                    pass

            threading.Thread(target=one, daemon=True).start()

    threading.Thread(target=serve, daemon=True).start()
    try:
        result = run_check(
            {"type": "url",
             "url": f"https://127.0.0.1:{port}/ok",
             "contains": "needle", "timeout": 5}, ".", None)
    finally:
        stop.set()
        sock.close()
    assert not result.passed
    assert "TLS/certificate error" in " ".join(result.failures)
    assert "self-signed" in " ".join(result.failures)


# ---------------------------------------------------- normalization --

def test_url_normalization_browser_serialization(base):
    normalize = checks._normalize_web_url
    assert normalize("http://EXAMPLE.com:80/a/./b/../c?x=1") \
        == "http://example.com/a/c?x=1"
    assert normalize("https://EXAMPLE.com:443/") \
        == "https://example.com/"
    assert normalize("http://example.com") \
        == "http://example.com/"
    assert normalize("http://example.com?x=1") \
        == "http://example.com/?x=1"
    assert normalize("http://example.com:8080/") \
        == "http://example.com:8080/"
    assert normalize("https://example.com:80/") \
        == "https://example.com:80/"
    # Existing escapes are preserved, never decoded.
    assert normalize("http://example.com/%7euser/%41") \
        == "http://example.com/%7euser/%41"
    result = run_check({"type": "url", "url": base,
                        "contains": "needle"}, ".", None)
    assert result.passed, result.failures
    assert result.evidence["final_url"] == base + "/"
    assert result.evidence["redirected"] is False
    for path in ("/redir-dotseg", "/redir-pctdot"):
        result = _url(base, path, contains="needle")
        assert result.passed, (path, result.failures)
        assert result.evidence["final_url"] == base + "/ok"


def test_refresh_and_content_location_do_not_move_final(base):
    result = _url(base, "/refresh", contains="needle")
    assert result.passed, result.failures
    assert result.evidence["final_url"] == base + "/refresh"
    result = _url(base, "/content-location", contains="needle")
    assert result.passed, result.failures
    assert result.evidence["final_url"] \
        == base + "/content-location"


def test_redirect_minted_pii_masked_and_reason_unrecorded(base):
    result = _url(base, "/redir-pii", contains="needle")
    assert result.passed, result.failures
    assert "jane.doe@example.com" not in str(result.evidence)
    assert "123-45-6789" not in str(result.evidence)
    result = _url(base, "/reason-pii", expect_status=404)
    assert result.passed, result.failures
    assert "jane.doe" not in str(result.evidence)
    assert "123-45-6789" not in str(result.evidence)
