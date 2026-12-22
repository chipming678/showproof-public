"""Loop 79: safe-mode network scope + summary cap.

Decision (option a, hardened): --no-commands is for untrusted
claims, so a url check may fetch only PUBLIC addresses -- resolved,
every answer validated, connection pinned to the validated address
(no DNS-rebinding TOCTOU), each redirect hop re-validated. An
env proxy may carry the fetch but is only ever asked for the
pinned validated address, never handed the name to resolve. Loopback/private/link-local/cloud-metadata
targets FAIL blocked, never fetched. Screenshot url capture is
blocked outright in safe mode: Chromium fetches subresources,
follows its own redirects and reads file:// urls, none of which
can be pinned from here. Without safe mode nothing changes
(localhost dev servers stay a legitimate target).

Also: the GitHub job summary (and markdown receipt) cap under
GitHub's 1MB limit, FAIL/ERROR rows first, counts complete,
honest truncation note -- 10k checks used to emit ~20MB and the
whole summary was rejected.
"""
import http.server
import json
import os
import socket
import struct
import subprocess
import sys
import threading
import zlib

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import checks, checks_network, mcp  # noqa: E402
from showproof.checks import run_check, safe_mode_url_block_reason  # noqa: E402
from showproof.report import (  # noqa: E402
    GITHUB_SUMMARY_MAX_BYTES, github_summary_md, markdown_receipt,
    write_github_summary)

ROOT = os.path.join(os.path.dirname(__file__), "..")
ENV = dict(os.environ,
           PYTHONPATH=os.path.abspath(os.path.join(ROOT, "src")))


class _Server:
    """Counting local HTTP server; /redir -> self.redirect_to."""

    def __init__(self, host="127.0.0.1"):
        self.hits = []
        self.redirect_to = None
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                outer.hits.append(self.path)
                if self.path == "/redir" and outer.redirect_to:
                    self.send_response(302)
                    self.send_header("Location", outer.redirect_to)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                body = b"internal-secret-ok"
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.httpd = http.server.HTTPServer((host, 0), Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(
            target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def url(self, path="/", host="127.0.0.1"):
        return f"http://{host}:{self.port}{path}"

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture()
def server():
    srv = _Server()
    yield srv
    srv.close()


def _url_check(url, **kw):
    return {"type": "url", "url": url, "timeout": 5, **kw}


# ------------------------------------------------------ url scope --

def test_url_loopback_blocked_in_safe_mode_allowed_without(server):
    check = _url_check(server.url(), contains="internal-secret-ok")
    safe = run_check(check, no_commands=True)
    assert safe.passed is False
    assert "blocked by --no-commands" in safe.failures[0]
    assert safe.evidence["blocked"] is True
    assert safe.evidence["network_blocked"] is True
    assert server.hits == [], "safe mode fetched the loopback target"
    # Trusted claims keep the localhost dev-server use case.
    trusted = run_check(check, no_commands=False)
    assert trusted.passed is True, trusted.failures
    assert server.hits == ["/"]


def test_url_localhost_name_blocked_in_safe_mode(server):
    for host in ("localhost", "sub.localhost", "LOCALHOST."):
        result = run_check(
            _url_check(server.url(host=host),
                       contains="internal-secret-ok"),
            no_commands=True)
        assert result.passed is False, host
        assert "blocked by --no-commands" in result.failures[0]
    assert server.hits == []


@pytest.mark.parametrize("url", [
    "http://169.254.169.254/latest/meta-data/",   # cloud metadata
    "http://10.0.0.1/", "http://172.16.0.1/", "http://172.31.255.1/",
    "http://192.168.1.1/", "http://100.64.0.1/",  # CGNAT
    "http://[::1]/", "http://[fe80::1]/", "http://[fd00::1]/",
    "http://0.0.0.0/", "http://[::]/",
    "http://2130706433/", "http://0x7f000001/",    # inet_aton forms
    "http://0177.0.0.1/", "http://127.1/",
    "http://[::ffff:127.0.0.1]/",                 # v4-mapped
    "http://[64:ff9b::a9fe:a9fe]/",               # NAT64 -> metadata
    "http://224.0.0.1/",                          # multicast
])
def test_url_nonpublic_literals_blocked_pre_connect(url):
    result = run_check(_url_check(url, timeout=2), no_commands=True)
    assert result.passed is False
    assert "blocked by --no-commands" in result.failures[0]
    assert result.evidence["network_blocked"] is True


def test_public_targets_not_statically_blocked():
    for url in ("https://example.com/", "http://8.8.8.8/",
                "http://[2606:4700:4700::1111]/",
                "https://sub.example.co.uk/path"):
        assert safe_mode_url_block_reason(url) is None, url
    # Literal public address resolves without any network traffic.
    addrs = checks._resolve_public_addresses("8.8.8.8", 443)
    assert addrs == [(socket.AF_INET, ("8.8.8.8", 443))]


def test_dns_name_resolving_private_blocked(monkeypatch):
    def fake_getaddrinfo(host, port, **kw):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "",
                 ("10.0.0.5", port))]
    monkeypatch.setattr(checks.socket, "getaddrinfo", fake_getaddrinfo)
    result = run_check(
        _url_check("http://evil.example/"), no_commands=True)
    assert result.passed is False
    assert "blocked by --no-commands" in result.failures[0]
    assert "10.0.0.5" in result.failures[0]
    assert result.evidence["network_blocked"] is True


def test_dns_mixed_public_and_private_answers_blocked(monkeypatch):
    # One private answer poisons the name: no coin flip.
    def fake_getaddrinfo(host, port, **kw):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "",
                 ("8.8.8.8", port)),
                (socket.AF_INET, socket.SOCK_STREAM, 6, "",
                 ("192.168.0.9", port))]
    monkeypatch.setattr(checks.socket, "getaddrinfo", fake_getaddrinfo)
    result = run_check(
        _url_check("http://mixed.example/"), no_commands=True)
    assert result.passed is False
    assert "blocked by --no-commands" in result.failures[0]
    assert "192.168.0.9" in result.failures[0]


def test_redirect_to_private_blocked_at_hop(server, monkeypatch):
    target = _Server("127.0.0.2")
    try:
        server.redirect_to = target.url("/secret", host="127.0.0.2")
        # Simulate a public first hop: 127.0.0.1 counts as public,
        # 127.0.0.2 stays non-public. The redirect hop must be
        # re-validated and refused before connecting.
        real = checks._ip_is_public
        monkeypatch.setattr(
            checks_network, "_ip_is_public",
            lambda ip: str(ip) == "127.0.0.1" or real(ip))
        result = run_check(
            _url_check(server.url("/redir"),
                       contains="internal-secret-ok"),
            no_commands=True)
        assert result.passed is False
        assert "blocked by --no-commands" in result.failures[0]
        assert result.evidence["network_blocked"] is True
        assert server.hits == ["/redir"]
        assert target.hits == [], "redirect reached the private hop"
    finally:
        target.close()


def test_connection_pinned_no_reresolve_proxy_gets_pinned_ip(
        server, monkeypatch):
    # DNS answers the (simulated-public) origin first and would
    # answer a private address on a second lookup (rebinding).
    # Pinning means exactly one resolution, and an env proxy may
    # carry the fetch only to that validated address: it is
    # asked for the pinned IP, never the name.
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
    monkeypatch.setattr(checks.socket, "getaddrinfo", fake_getaddrinfo)
    real = checks._ip_is_public
    monkeypatch.setattr(
        checks_network, "_ip_is_public",
        lambda ip: str(ip) == "127.0.0.1" or real(ip))
    proxy = _Server()
    try:
        monkeypatch.setenv("http_proxy", proxy.url())
        monkeypatch.setenv("HTTP_PROXY", proxy.url())
        monkeypatch.setenv("no_proxy", "")
        monkeypatch.setenv("NO_PROXY", "")
        result = run_check(
            _url_check(f"http://pinned.example:{server.port}/",
                       contains="internal-secret-ok"),
            no_commands=True)
        assert result.passed is True, result.failures
        assert calls == ["pinned.example"], calls
        # The mock proxy answers itself; what matters is the
        # absolute-form authority it was asked for: the pinned
        # validated address, not pinned.example.
        assert proxy.hits == [
            f"http://127.0.0.1:{server.port}/"], proxy.hits
        assert server.hits == []
    finally:
        proxy.close()


# ------------------------------------------------- screenshot scope --

def test_screenshot_url_capture_blocked_in_safe_mode(
        tmp_path, monkeypatch):
    marker = tmp_path / "CHROME-RAN"
    fake = tmp_path / "fake-chrome"
    fake.write_text(f"#!/bin/sh\ntouch {marker}\n")
    fake.chmod(0o755)
    monkeypatch.setenv("SHOWPROOF_CHROMIUM", str(fake))
    page = tmp_path / "page.html"
    page.write_text("<html><body>hi</body></html>")
    for url in (f"file://{page}", "http://127.0.0.1:9/",
                "https://example.com/"):
        result = run_check(
            {"type": "screenshot", "url": url},
            base_dir=str(tmp_path), no_commands=True)
        assert result.passed is False, url
        assert "blocked by --no-commands" in result.failures[0]
        assert result.evidence["blocked"] is True
    assert not marker.exists(), "Chromium ran in safe mode"


def _png_bytes(width=64, height=64):
    raw = b""
    for y in range(height):
        raw += b"\x00" + b"".join(
            bytes((x * 4 % 256, y * 4 % 256, 128))
            for x in range(width))

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data)
                              & 0xFFFFFFFF))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def test_screenshot_existing_file_still_runs_in_safe_mode(tmp_path):
    shot = tmp_path / "shot.png"
    shot.write_bytes(_png_bytes())
    result = run_check(
        {"type": "screenshot", "path": "shot.png"},
        base_dir=str(tmp_path), no_commands=True)
    assert result.passed is True, result.failures


# ------------------------------------------------------- MCP parity --

def test_mcp_engine_and_builtin_block_loopback_url(server):
    claim = {"task": "t", "checks": [
        _url_check(server.url(), contains="internal-secret-ok")]}
    payload = mcp._call("showproof_check",
                        {"claim": claim, "no_commands": True})
    assert payload["verdict"] == "FAIL"
    assert "blocked by --no-commands" in payload["checks"][0]["detail"]
    builtin = mcp._builtin_verify(claim, no_commands=True)
    assert builtin["verdict"] == "FAIL"
    assert "blocked by --no-commands" in builtin["checks"][0]["detail"]
    assert server.hits == []
    # Builtin without safe mode still fetches localhost (trusted).
    builtin_open = mcp._builtin_verify(claim, no_commands=False)
    assert builtin_open["verdict"] == "PASS", builtin_open
    assert server.hits == ["/"]


def test_mcp_builtin_blocks_screenshot_url_capture(tmp_path):
    page = tmp_path / "page.html"
    page.write_text("<html><body>hi</body></html>")
    claim = {"task": "t", "checks": [
        {"type": "screenshot", "url": f"file://{page}"}]}
    builtin = mcp._builtin_verify(claim, no_commands=True)
    assert builtin["verdict"] == "FAIL"
    assert "blocked by --no-commands" in builtin["checks"][0]["detail"]


def test_dry_run_flags_static_blocks_and_dns_caveat(tmp_path):
    claim_path = tmp_path / "claim.json"
    claim_path.write_text(json.dumps({"task": "t", "checks": [
        {"type": "url", "url": "http://127.0.0.1:9/"},
        {"type": "screenshot", "url": "https://example.com/"},
        {"type": "url", "url": "https://example.com/"},
    ]}))
    proc = subprocess.run(
        [sys.executable, "-m", "showproof", "check", str(claim_path),
         "--dry-run", "--no-commands", "--json"],
        capture_output=True, text=True, env=ENV, timeout=60,
        cwd=str(tmp_path))
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    assert [c["blocked_by_no_commands"] for c in payload["checks"]] \
        == [True, True, False]
    proc = subprocess.run(
        [sys.executable, "-m", "showproof", "check", str(claim_path),
         "--dry-run", "--no-commands"],
        capture_output=True, text=True, env=ENV, timeout=60,
        cwd=str(tmp_path))
    assert proc.returncode == 0, proc.stderr
    assert "non-public address" in proc.stdout
    assert "dry-run does no DNS" in proc.stdout


def test_explain_names_safe_mode_network_scope():
    from showproof.claim import parse_claim
    from showproof.explain import explain_text
    claim = parse_claim({"task": "t", "checks": [
        {"type": "url", "url": "https://example.com/",
         "contains": "welcome"},
        {"type": "screenshot", "url": "https://example.com/"},
    ]})
    text = explain_text(claim)
    assert "only public addresses" in text
    assert "blocks url capture entirely" in text


# ------------------------------------------------------ summary cap --

def _results(n_pass, n_fail, detail_len=1000):
    results = [{"type": "file", "name": f"PASSNAME-{i}",
                "status": "pass", "detail": "x" * detail_len,
                "evidence": {}} for i in range(n_pass)]
    results += [{"type": "file", "name": f"FAILNAME-{i}",
                 "status": "fail", "detail": "y" * detail_len,
                 "evidence": {}} for i in range(n_fail)]
    return results


def test_github_summary_capped_fail_rows_first():
    # 1800 checks x ~1k cells: uncapped this is ~1.9MB.
    md = github_summary_md({"task": "t"}, _results(1500, 300))
    assert len(md.encode()) <= GITHUB_SUMMARY_MAX_BYTES < 1_000_000
    assert "1500/1800 checks passed" in md  # counts complete
    assert "Truncated" in md and "omitted" in md
    # Every failing row survives; the omitted rows are passing.
    for i in range(300):
        assert f"FAILNAME-{i}" in md
    assert "0 failing/error" in md.split("omitted")[1][:60]


def test_markdown_receipt_capped():
    md = markdown_receipt({"task": "t"}, _results(1500, 300))
    assert len(md.encode()) <= GITHUB_SUMMARY_MAX_BYTES
    assert "1500/1800 checks passed" in md
    assert "Truncated" in md
    for i in range(300):
        assert f"FAILNAME-{i}" in md


def test_small_summary_not_truncated():
    md = github_summary_md({"task": "t"}, _results(2, 1, 10))
    assert "Truncated" not in md
    assert "FAILNAME-0" in md and "PASSNAME-1" in md


def test_write_github_summary_respects_existing_file_size(
        tmp_path, monkeypatch):
    target = tmp_path / "summary.md"
    target.write_bytes(b"z" * 940_000)
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(target))
    md = write_github_summary({"task": "t"}, _results(1500, 300))
    assert target.stat().st_size <= GITHUB_SUMMARY_MAX_BYTES
    assert md and "Truncated" in md
    # Already over the cap: append nothing rather than grow it.
    target.write_bytes(b"z" * (GITHUB_SUMMARY_MAX_BYTES + 1))
    assert write_github_summary({"task": "t"}, _results(1, 0)) == ""
    assert target.stat().st_size == GITHUB_SUMMARY_MAX_BYTES + 1
