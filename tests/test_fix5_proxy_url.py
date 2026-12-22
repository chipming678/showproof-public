"""Environment-proxy support for url/citation fetches (fix5).

Real bug: on a network with no direct egress (proxy required),
https url checks died with TLS EOF while curl/urllib via
HTTPS_PROXY returned 200 -- the tracking connection wrapped TLS
with server_hostname=<proxy host> instead of the claimed target.
These tests run a mock forward/CONNECT proxy on loopback; no real
network. Safe mode must still refuse private targets before the
proxy is contacted, and may only ask the proxy for a locally
validated, pinned public address.
"""
import base64
import json
import os
import select
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import checks, checks_network  # noqa: E402
from showproof.checks import run_check  # noqa: E402

_PROXY_VARS = (
    "http_proxy", "HTTP_PROXY", "https_proxy", "HTTPS_PROXY",
    "all_proxy", "ALL_PROXY", "no_proxy", "NO_PROXY",
    "REQUEST_METHOD")


@pytest.fixture(autouse=True)
def clean_proxy_env(monkeypatch):
    for name in _PROXY_VARS:
        monkeypatch.delenv(name, raising=False)


class _Origin:
    def __init__(self):
        self.hits = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def do_GET(self):
                outer.hits.append(
                    (self.path, dict(self.headers.items())))
                body = b"origin needle"
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever,
                         daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture()
def origin():
    srv = _Origin()
    yield srv
    srv.close()


class _Proxy:
    """Mock forward proxy: absolute-form http + CONNECT.

    `connect_map` maps a CONNECT authority host to the real
    (host, port) to relay to; http absolute-form hosts in
    `host_map` are likewise rewritten to loopback origins.
    """

    def __init__(self, host_map=None, connect_map=None):
        self.requests = []
        self.host_map = host_map or {}
        self.connect_map = connect_map or {}
        self.echo_body = None
        self.sock = socket.socket()
        self.sock.setsockopt(socket.SOL_SOCKET,
                             socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(20)
        self.port = self.sock.getsockname()[1]
        self._stop = threading.Event()
        threading.Thread(target=self._loop, daemon=True).start()

    def url(self, userinfo=""):
        return f"http://{userinfo}127.0.0.1:{self.port}"

    def close(self):
        self._stop.set()
        self.sock.close()

    def _loop(self):
        self.sock.settimeout(0.2)
        while not self._stop.is_set():
            try:
                conn, _ = self.sock.accept()
            except OSError:
                continue
            threading.Thread(target=self._handle, args=(conn,),
                             daemon=True).start()

    @staticmethod
    def _read_head(conn):
        data = b""
        while b"\r\n\r\n" not in data and len(data) < 65536:
            chunk = conn.recv(4096)
            if not chunk:
                break
            data += chunk
        head, _, rest = data.partition(b"\r\n\r\n")
        lines = head.decode("latin-1").split("\r\n")
        headers = {}
        for line in lines[1:]:
            name, sep, value = line.partition(":")
            if sep:
                headers[name.strip().lower()] = value.strip()
        return lines[0], headers, rest

    @staticmethod
    def _relay(a, b):
        sockets = [a, b]
        while True:
            readable, _, _ = select.select(sockets, [], [], 5)
            if not readable:
                return
            for src in readable:
                data = src.recv(65536)
                if not data:
                    return
                (b if src is a else a).sendall(data)

    def _handle(self, conn):
        try:
            conn.settimeout(10)
            request_line, headers, rest = self._read_head(conn)
            method, target, _version = request_line.split(" ", 2)
            self.requests.append({
                "method": method, "target": target,
                "headers": headers})
            if self.echo_body is not None:
                body = self.echo_body.encode()
                conn.sendall(
                    b"HTTP/1.1 200 OK\r\nContent-Type: text/plain"
                    b"\r\nContent-Length: "
                    + str(len(body)).encode() + b"\r\n\r\n" + body)
                return
            if method == "CONNECT":
                host = target.rpartition(":")[0].strip("[]")
                dest = self.connect_map[host]
                upstream = socket.create_connection(dest, timeout=10)
                conn.sendall(b"HTTP/1.1 200 Connection "
                             b"Established\r\n\r\n")
                if rest:
                    upstream.sendall(rest)
                self._relay(conn, upstream)
                upstream.close()
                return
            parts = urllib.parse.urlparse(target)
            dest_host, dest_port = self.host_map.get(
                parts.hostname, (parts.hostname, parts.port or 80))
            upstream = socket.create_connection(
                (dest_host, dest_port), timeout=10)
            path = parts.path or "/"
            if parts.query:
                path += "?" + parts.query
            forwarded = [f"{method} {path} HTTP/1.1"]
            for name, value in headers.items():
                if name in ("proxy-authorization",
                            "proxy-connection", "connection"):
                    continue
                forwarded.append(f"{name}: {value}")
            forwarded.append("connection: close")
            upstream.sendall(
                ("\r\n".join(forwarded) + "\r\n\r\n").encode()
                + rest)
            self._relay(conn, upstream)
            upstream.close()
        except (OSError, ValueError, KeyError):
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass


@pytest.fixture()
def proxy(origin):
    srv = _Proxy(host_map={"origin.example": ("127.0.0.1",
                                              origin.port)})
    yield srv
    srv.close()


def _url(url, **kw):
    return {"type": "url", "url": url, "timeout": 5, **kw}


def test_http_fetch_through_env_proxy(origin, proxy, monkeypatch):
    monkeypatch.setenv(
        "http_proxy", proxy.url("proxyuser:proxypass@"))
    result = run_check(
        _url(f"http://origin.example:{origin.port}/page?x=1#frag",
             contains="origin needle"), ".", None)
    assert result.passed, result.failures
    assert result.evidence["env_proxy"] is True
    assert len(proxy.requests) == 1
    seen = proxy.requests[0]
    # Absolute-form to the proxy, fragment never sent.
    assert seen["target"] == \
        f"http://origin.example:{origin.port}/page?x=1"
    assert seen["headers"]["host"] == \
        f"origin.example:{origin.port}"
    expected = "Basic " + base64.b64encode(
        b"proxyuser:proxypass").decode()
    assert seen["headers"]["proxy-authorization"] == expected
    # Origin never sees proxy credentials.
    _path, origin_headers = origin.hits[0]
    assert not any(k.lower() == "proxy-authorization"
                   for k in origin_headers)
    blob = json.dumps(result.evidence) + " ".join(result.failures)
    for secret in ("proxyuser", "proxypass", expected,
                   expected.split()[1]):
        assert secret not in blob


def test_proxy_credentials_echoed_back_are_scrubbed(
        proxy, monkeypatch):
    token = base64.b64encode(b"proxyuser:proxypass").decode()
    proxy.echo_body = f"leak proxyuser proxypass {token} needle"
    monkeypatch.setenv(
        "http_proxy", proxy.url("proxyuser:proxypass@"))
    result = run_check(
        _url("http://origin.example/echo", contains="needle"),
        ".", None)
    assert result.passed, result.failures
    blob = json.dumps(result.evidence)
    for secret in ("proxyuser", "proxypass", token):
        assert secret not in blob


def test_no_proxy_bypass_and_loopback_always_direct(
        origin, proxy, monkeypatch):
    monkeypatch.setenv("http_proxy", proxy.url())
    monkeypatch.setenv("no_proxy", "origin.example")
    # origin.example does not resolve: a bypassed fetch fails
    # direct instead of succeeding through the proxy.
    result = run_check(
        _url(f"http://origin.example:{origin.port}/",
             contains="origin needle"), ".", None)
    assert not result.passed
    assert proxy.requests == []
    # Loopback bypasses even with no NO_PROXY entry at all.
    monkeypatch.delenv("no_proxy")
    result = run_check(
        _url(f"http://127.0.0.1:{origin.port}/",
             contains="origin needle"), ".", None)
    assert result.passed, result.failures
    assert "env_proxy" not in result.evidence
    assert proxy.requests == []


@pytest.mark.parametrize("entry,host,port,want", [
    ("*", "anything.example", 80, True),
    ("example.com", "example.com", 80, True),
    ("example.com", "sub.example.com", 443, True),
    (".example.com", "sub.example.com", 80, True),
    ("*.example.com", "sub.example.com", 80, True),
    ("example.com", "notexample.com", 80, False),
    ("example.com:8080", "example.com", 8080, True),
    ("example.com:8080", "example.com", 80, False),
    ("10.0.0.0/8", "10.1.2.3", 80, True),
    ("10.0.0.0/8", "192.168.1.1", 80, False),
    ("[::1]:8080", "::1", 8080, True),
    ("EXAMPLE.com", "Sub.Example.COM.", 80, True),
])
def test_no_proxy_matching(entry, host, port, want):
    assert checks._no_proxy_bypass(
        host, port, {"no_proxy": entry}) is want


def test_env_proxy_precedence_and_fallback(proxy, monkeypatch):
    env = {"HTTP_PROXY": "http://upper.example:1",
           "http_proxy": "http://lower.example:2",
           "ALL_PROXY": "http://all.example:3"}
    assert checks._env_proxy_raw("http", env) == \
        "http://lower.example:2"
    assert checks._env_proxy_raw(
        "https", {"ALL_PROXY": "http://all.example:3"}) == \
        "http://all.example:3"
    # Empty disables instead of falling through to ALL_PROXY.
    assert checks._env_proxy_raw(
        "http", {"http_proxy": "", "ALL_PROXY": "http://a:1"}
    ) is None
    # CGI: uppercase HTTP_PROXY can be minted by a client header.
    assert checks._env_proxy_raw(
        "http", {"HTTP_PROXY": "http://upper.example:1",
                 "REQUEST_METHOD": "GET"}) is None
    # ALL_PROXY alone carries a real fetch.
    monkeypatch.setenv("all_proxy", proxy.url())
    result = run_check(
        _url("http://origin.example/", contains="origin needle"),
        ".", None)
    assert result.passed, result.failures
    assert len(proxy.requests) == 1


def test_unsupported_proxy_scheme_fails_without_leaking_value(
        monkeypatch):
    monkeypatch.setenv(
        "https_proxy", "socks5://proxyuser:proxypass@127.0.0.1:9")
    result = run_check(_url("https://origin.example/"), ".", None)
    assert not result.passed
    blob = json.dumps(result.evidence) + " ".join(result.failures)
    assert "socks5" in blob
    assert "proxyuser" not in blob
    assert "proxypass" not in blob


def test_safe_mode_private_target_blocked_before_proxy(
        proxy, monkeypatch):
    monkeypatch.setenv("http_proxy", proxy.url())
    for url in ("http://127.0.0.1:9/secret",
                "http://169.254.169.254/latest/meta-data/",
                "http://10.0.0.5/"):
        result = run_check(_url(url), ".", None, no_commands=True)
        assert not result.passed, url
        assert "blocked by --no-commands" in result.failures[0]
    assert proxy.requests == []

    def fake_getaddrinfo(host, port, **kw):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "",
                 ("192.168.0.9", port))]
    monkeypatch.setattr(checks.socket, "getaddrinfo",
                        fake_getaddrinfo)
    result = run_check(_url("http://evil.example/"), ".", None,
                       no_commands=True)
    assert not result.passed
    assert "blocked by --no-commands" in result.failures[0]
    assert proxy.requests == [], \
        "safe mode let the proxy resolve a private name"


def test_safe_mode_proxy_asked_for_pinned_address(
        origin, proxy, monkeypatch):
    # 127.0.0.1 stands in for a validated public address; the
    # proxy must be asked for that address, not the name, and
    # exactly one local resolution may happen (no rebinding).
    calls = []

    def fake_getaddrinfo(host, port, *args, **kw):
        if host == "127.0.0.1":
            # Connecting to the proxy itself resolves its literal.
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "",
                     (host, port))]
        calls.append(host)
        ip = "127.0.0.1" if len(calls) == 1 else "10.9.9.9"
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "",
                 (ip, port))]
    monkeypatch.setattr(checks.socket, "getaddrinfo",
                        fake_getaddrinfo)
    real = checks._ip_is_public
    monkeypatch.setattr(
        checks_network, "_ip_is_public",
        lambda ip: str(ip) == "127.0.0.1" or real(ip))
    monkeypatch.setenv("http_proxy", proxy.url())
    result = run_check(
        _url(f"http://pinned.example:{origin.port}/page",
             contains="origin needle"), ".", None,
        no_commands=True)
    assert result.passed, result.failures
    assert calls == ["pinned.example"]
    assert proxy.requests[0]["target"] == \
        f"http://127.0.0.1:{origin.port}/page"
    assert proxy.requests[0]["headers"]["host"] == \
        f"pinned.example:{origin.port}"
    assert origin.hits[0][0] == "/page"


@pytest.mark.skipif(shutil.which("openssl") is None,
                    reason="openssl required for TLS fixture")
def test_https_connect_proxy_tls_named_for_target(
        tmp_path, monkeypatch):
    # Regression for the TLS-EOF bug: SNI/certificate hostname
    # must be the claimed target, never the proxy. The origin
    # certificate is valid only for target.example while the
    # proxy is 127.0.0.1, so wrapping TLS for the proxy name
    # fails verification here exactly as it did live.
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
        "-out", "srv.csr", "-nodes", "-subj",
        "/CN=target.example")
    (tmp_path / "ext.cnf").write_text(
        "subjectAltName=DNS:target.example\n")
    run("x509", "-req", "-in", "srv.csr", "-CA", "ca.crt",
        "-CAkey", "ca.key", "-CAcreateserial", "-out", "srv.crt",
        "-days", "1", "-extfile", "ext.cnf")

    sni_seen = []
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(str(tmp_path / "srv.crt"),
                            str(tmp_path / "srv.key"))
    context.sni_callback = \
        lambda _sock, name, _ctx: sni_seen.append(name)
    listener = socket.socket()
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen(5)
    origin_port = listener.getsockname()[1]
    stop = threading.Event()

    def serve():
        listener.settimeout(0.2)
        while not stop.is_set():
            try:
                conn, _ = listener.accept()
            except OSError:
                continue
            try:
                tls = context.wrap_socket(conn, server_side=True)
                tls.settimeout(5)
                tls.recv(4096)
                body = b"tls origin needle"
                tls.sendall(
                    b"HTTP/1.1 200 OK\r\nContent-Length: "
                    + str(len(body)).encode()
                    + b"\r\n\r\n" + body)
                tls.close()
            except OSError:
                pass

    threading.Thread(target=serve, daemon=True).start()
    proxy = _Proxy(connect_map={
        "target.example": ("127.0.0.1", origin_port)})
    try:
        monkeypatch.setenv("SSL_CERT_FILE",
                           str(tmp_path / "ca.crt"))
        monkeypatch.setenv(
            "https_proxy", proxy.url("proxyuser:proxypass@"))
        result = run_check(
            _url(f"https://target.example:{origin_port}/",
                 contains="tls origin needle"), ".", None)
        assert result.passed, result.failures
        assert result.evidence["env_proxy"] is True
        assert sni_seen == ["target.example"]
        assert len(proxy.requests) == 1
        seen = proxy.requests[0]
        assert seen["method"] == "CONNECT"
        assert seen["target"] == f"target.example:{origin_port}"
        expected = "Basic " + base64.b64encode(
            b"proxyuser:proxypass").decode()
        assert seen["headers"]["proxy-authorization"] == expected
        blob = json.dumps(result.evidence)
        assert "proxypass" not in blob
    finally:
        proxy.close()
        stop.set()
        listener.close()
