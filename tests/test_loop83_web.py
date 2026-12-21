"""Loop cycle 83 (WEB round 4): redirect method rewriting for
non-GET/HEAD verbs (307/308 PUT/POST were never followed and
failed as phantom loops), evidence chain claiming the refused
overflow hop, Location trailing spaces quoted into the path,
inexact Transfer-Encoding judged as raw chunk framing (split
needle hid from not_contains), chunked+Content-Length ambiguity,
non-102/103 informational responses judged final, duplicate
charset parameters, meta charset inside a comment, credential
echoes in Content-Encoding evidence and in a different case,
;jsessionid path-parameter leaks, 206 partial-content
not_contains fake pass, percent-encoded safe-mode hosts,
request-header names in evidence, hyphenated methods, and MCP
builtin-fallback parity (it judged raw gzip/latin-1 bytes as
utf-8 and echoed URL secrets). Local raw server only.
"""
import gzip
import os
import socket
import sys
import threading

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_check, safe_mode_url_block_reason  # noqa: E402
from showproof.claim import parse_claim  # noqa: E402
from showproof.mcp import _check_url as _fallback_url  # noqa: E402

_SECRET = "TopSecretValue9"
_SEEN = []


def _resp(status=b"200 OK", headers=(), body=b"hello needle world"):
    head = b"HTTP/1.1 " + status + b"\r\n"
    for key, value in headers:
        head += key + b": " + value + b"\r\n"
    if not any(k.lower() == b"content-length" for k, _ in headers):
        head += b"Content-Length: " + str(len(body)).encode() + b"\r\n"
    return head + b"\r\n" + body


def _handle(request):
    line = request.split(b"\r\n")[0].decode("latin-1")
    method, path = line.split(" ")[0], line.split(" ")[1]
    _SEEN.append((method, path))
    route = path.split("?")[0]
    if route == "/target":
        return _resp(body=b"method=" + method.encode() + b" needle")
    if route.startswith("/redir/"):
        code = route.rsplit("/", 1)[1]
        return _resp(status=f"{code} R".encode(),
                     headers=[(b"Location", b"/target")], body=b"")
    if route == "/loop":
        return _resp(status=b"302 R",
                     headers=[(b"Location", b"/loop")], body=b"")
    if route.startswith("/chain/"):
        n = int(route.rsplit("/", 1)[1])
        if n >= 15:
            return _resp(body=b"end needle")
        return _resp(status=b"302 R",
                     headers=[(b"Location",
                               f"/chain/{n + 1}".encode())], body=b"")
    if route == "/loc-space":
        return (b"HTTP/1.1 302 R\r\nLocation: /target  \r\n"
                b"Content-Length: 0\r\n\r\n")
    if route == "/uri-only":
        return _resp(status=b"302 R",
                     headers=[(b"URI", b"/target")], body=b"")
    if route == "/te-space":
        return (b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked \r\n"
                b"\r\n3\r\nnee\r\n3\r\ndle\r\n0\r\n\r\n")
    if route == "/te-cl":
        return (b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n"
                b"Content-Length: 5\r\n\r\n"
                b"5\r\nhello\r\n7\r\n SECRET\r\n0\r\n\r\n")
    if route == "/te-exact":
        return (b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n"
                b"\r\n3;ext=1\r\nnee\r\n3\r\ndle\r\n0\r\nX-T: v\r\n\r\n")
    if route == "/info199":
        return (b"HTTP/1.1 199 X\r\nContent-Length: 0\r\n\r\n"
                + _resp(body=b"hello needle"))
    if route == "/info103x8":
        return (b"HTTP/1.1 103 X\r\nContent-Length: 0\r\n\r\n" * 8
                + _resp(body=b"hello needle"))
    if route == "/dup-charset":
        return _resp(headers=[(b"Content-Type",
                               b"text/html; charset=utf-8; "
                               b"charset=iso-8859-1")],
                     body=b"Caf\xe9 needle")
    if route == "/meta-comment":
        body = (b"<!-- <meta charset=utf-8> -->"
                b"<meta charset=iso-8859-1>Caf\xe9 needle")
        return _resp(headers=[(b"Content-Type", b"text/html")],
                     body=body)
    if route == "/meta-late":
        body = (b"<!--" + b"x" * 1100
                + b"--><meta charset=iso-8859-1>Caf\xe9 needle")
        return _resp(headers=[(b"Content-Type", b"text/html")],
                     body=body)
    if route == "/ce-secret":
        return _resp(headers=[(b"Content-Encoding",
                               _SECRET.encode())],
                     body=b"hello needle")
    if route == "/case-secret":
        return _resp(
            headers=[(b"Content-Type",
                      b"text/html; x=" + _SECRET.lower().encode())],
            body=b"hello needle " + _SECRET.upper().encode())
    if "jsessionid" in route:
        return _resp(body=b"session SESSIONSECRET9 needle")
    if route == "/partial":
        return _resp(status=b"206 Partial",
                     headers=[(b"Content-Range",
                               b"bytes 0-4/20")],
                     body=b"hello")
    if route == "/refresh":
        return _resp(body=b'<meta http-equiv="refresh" '
                          b'content="0;url=/login">Welcome needle')
    if route == "/status300":
        return _resp(status=b"300 Multiple",
                     headers=[(b"Location", b"/target")],
                     body=b"choices needle")
    if route == "/gzip-secret":
        return _resp(headers=[(b"Content-Encoding", b"gzip")],
                     body=gzip.compress(b"hello SECRET needle"))
    if route == "/latin":
        return _resp(headers=[(b"Content-Type",
                               b"text/html; charset=iso-8859-1")],
                     body=b"Caf\xe9 needle")
    return _resp()


@pytest.fixture(scope="module")
def base():
    sock = socket.socket()
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", 0))
    sock.listen(50)
    port = sock.getsockname()[1]
    stop = threading.Event()

    def serve(conn):
        try:
            conn.settimeout(3)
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
    yield f"http://127.0.0.1:{port}"
    stop.set()
    sock.close()


def _url(base, path, **extra):
    return run_check({"type": "url", "url": base + path, **extra},
                     ".", None)


def test_redirect_method_rewriting(base):
    # (code, claimed method, method the target must see)
    cases = [(301, "POST", "GET"), (301, "PUT", "PUT"),
             (302, "DELETE", "DELETE"), (303, "PUT", "GET"),
             (303, "HEAD", "HEAD"), (307, "POST", "POST"),
             (307, "PUT", "PUT"), (308, "DELETE", "DELETE")]
    for code, method, seen in cases:
        extra = {} if method == "HEAD" else {"contains": "needle"}
        result = _url(base, f"/redir/{code}", method=method, **extra)
        assert result.passed, (code, method, result.failures)
        assert _SEEN[-1] == (seen, "/target"), (code, method)
        assert result.evidence["redirect_chain"][0]["status"] == code


def test_chain_evidence_counts_only_taken_hops(base):
    before = len(_SEEN)
    result = _url(base, "/chain/0", expect_status=302, timeout=5)
    assert not result.passed
    requests = len(_SEEN) - before
    # The refused overflow hop was appended to the chain before
    # urllib's loop check raised: chain claimed 11 hops for 10
    # followed redirects.
    assert len(result.evidence["redirect_chain"]) == requests - 1
    before = len(_SEEN)
    result = _url(base, "/loop", expect_status=302, timeout=5)
    assert not result.passed
    assert len(result.evidence["redirect_chain"]) \
        == len(_SEEN) - before - 1


def test_location_trailing_spaces_and_uri_evidence(base):
    result = _url(base, "/loc-space", contains="needle")
    assert result.passed, result.failures
    assert result.evidence["final_url"].endswith("/target")
    result = _url(base, "/uri-only", expect_status=302,
                  follow_redirects=False)
    assert result.passed, result.failures
    assert result.evidence["location"] == "/target"


def test_transfer_encoding_framing_honesty(base):
    # "chunked " (trailing space): http.client hands back raw
    # chunk framing, so the split needle hid from not_contains.
    result = _url(base, "/te-space", not_contains="needle")
    assert not result.passed
    assert "cannot be verified" in " ".join(result.failures)
    # Chunked + Content-Length: smuggling ambiguity, fail closed
    # even though the chunked body itself was readable.
    result = _url(base, "/te-cl", not_contains="SECRET")
    assert not result.passed
    assert "ambiguous" in " ".join(result.failures)
    # Exact chunked: split needle, extensions and trailers decode.
    result = _url(base, "/te-exact", contains="needle")
    assert result.passed, result.failures


def test_informational_responses_skipped(base):
    for path in ("/info199", "/info103x8"):
        result = _url(base, path, contains="needle")
        assert result.passed, (path, result.failures)
        assert result.evidence["status"] == 200


def test_charset_ambiguity_and_meta_comment(base):
    result = _url(base, "/dup-charset", contains="Café")
    assert not result.passed
    assert "conflicting charset" in " ".join(result.failures)
    # Meta inside a comment is not a declaration; the real meta
    # later in the head wins (browser prescan skips comments).
    result = _url(base, "/meta-comment", contains="Café")
    assert result.passed, result.failures
    # Deliberate limit, pinned: prescan window is 1024 bytes like
    # a browser's, so a later meta is not honoured.
    result = _url(base, "/meta-late", contains="Café")
    assert not result.passed


def test_credential_echoes_scrubbed_everywhere(base):
    headers = {"Authorization": f"Bearer {_SECRET}"}
    for path in ("/ce-secret", "/case-secret"):
        result = _url(base, path, contains="needle",
                      headers=headers)
        blob = (str(result.evidence) + str(result.failures)).lower()
        assert _SECRET.lower() not in blob, path
    # ;jsessionid= in the path is a session credential: redacted
    # in evidence URLs and scrubbed when echoed in the body.
    for path in ("/;jsessionid=SESSIONSECRET9",
                 "/app;jsessionid=SESSIONSECRET9/x"):
        result = _url(base, path, contains="needle")
        assert result.passed, result.failures
        blob = str(result.evidence) + str(result.failures)
        assert "SESSIONSECRET9" not in blob, path
        assert "jsessionid=***" in result.evidence["url"]


def test_206_not_contains_unverifiable(base):
    result = _url(base, "/partial", expect_status=206,
                  not_contains="SECRET")
    assert not result.passed
    assert "206" in " ".join(result.failures)
    # contains over the served slice stays honest.
    result = _url(base, "/partial", expect_status=206,
                  contains="hello",
                  headers={"Range": "bytes=0-4"})
    assert result.passed, result.failures
    assert result.evidence["request_headers"] == ["Range"]


def test_safe_mode_percent_encoded_host():
    # The fetcher percent-decodes the host before connecting, so
    # the static safe-mode judgement must decode it too.
    assert safe_mode_url_block_reason(
        "http://%31%32%37.0.0.1/") is not None
    assert safe_mode_url_block_reason(
        "http://%6c%6f%63%61%6c%68%6f%73%74/") is not None


def test_header_guard_and_evidence_names(base):
    for headers in (["X-A: v"], "X-A: v", {"Bad Header": "v"},
                    {"Content-Length": "999"},
                    {"X-A": "1", "x-a": "2"}, {"X-A": 123}):
        result = _url(base, "/hello", contains="needle",
                      headers=headers)
        assert not result.passed, headers
        assert "check errored" not in " ".join(result.failures)
    result = _url(base, "/hello", contains="needle",
                  headers={"Host": "example.com",
                           "X-Preview": "true"})
    assert result.passed, result.failures
    # Names only: the receipt shows the fetch was not a plain
    # visitor's, without recording values.
    assert result.evidence["request_headers"] == [
        "Host", "X-Preview"]


def test_hyphenated_method(base):
    result = _url(base, "/hello", method="M-SEARCH",
                  contains="needle")
    assert result.passed, result.failures
    assert _SEEN[-1][0] == "M-SEARCH"
    parse_claim({"checks": [{"type": "url", "url": base + "/hello",
                             "method": "M-SEARCH",
                             "contains": "needle"}]})


def test_deliberate_limits_pinned(base):
    # Meta-refresh / JS navigation is not followed: the raw body
    # is judged (documented in claim-format.md).
    result = _url(base, "/refresh", contains="Welcome")
    assert result.passed, result.failures
    # 300 is a final status a claim may assert exactly.
    result = _url(base, "/status300", expect_status=300,
                  contains="choices")
    assert result.passed, result.failures


def test_mcp_fallback_url_parity(base):
    # Gzip/latin-1 bodies were judged as raw utf-8: not_contains
    # passed over text never decoded, contains failed honestly
    # served pages, and URL secrets echoed into the message.
    ok, detail = _fallback_url(
        {"type": "url", "url": base + "/gzip-secret",
         "not_contains": "SECRET"})
    assert not ok, detail
    ok, detail = _fallback_url(
        {"type": "url", "url": base + "/latin",
         "contains": "Café"})
    assert ok, detail
    ok, detail = _fallback_url(
        {"type": "url", "url": base + "/loop",
         "expect_status": 302, "timeout": 5})
    assert not ok, detail
    ok, detail = _fallback_url(
        {"type": "url", "url": base + "/partial",
         "expect_status": 206, "not_contains": "SECRET"})
    assert not ok, detail
    ok, detail = _fallback_url(
        {"type": "url",
         "url": base + "/hello?api_key=FALLBACKSECRET9",
         "contains": "needle"})
    assert ok, detail
    assert "FALLBACKSECRET9" not in detail
    # Safe mode still blocks loopback through the delegate.
    ok, detail = _fallback_url(
        {"type": "url", "url": base + "/hello",
         "contains": "needle"}, no_commands=True)
    assert not ok and "blocked" in detail, detail
