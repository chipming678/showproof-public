"""Stress/edge regression tests (2026-12-14 QA swarm).

100-check timing, unicode paths, Windows-style paths, very long
command output, timeout actually timing out (and killing the process
group), URL redirects.
"""
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import pytest

from showproof.claim import ClaimError, load_claim, parse_claim
from showproof.checks import run_checks


def _claim(checks, base):
    claim = parse_claim({"task": "stress", "checks": checks})
    claim.base_dir = str(base)
    return claim


def test_100_checks_fast_and_ordered(tmp_path):
    for i in range(50):
        (tmp_path / f"f{i}.txt").write_text(f"content number {i} " * 20)
    checks = []
    for i in range(50):
        checks.append({"type": "file", "path": f"f{i}.txt",
                       "contains": f"number {i}"})
        checks.append({"type": "text", "path": f"f{i}.txt",
                       "contains": "content"})
    started = time.perf_counter()
    results = run_checks(_claim(checks, tmp_path))
    assert time.perf_counter() - started < 10
    assert len(results) == 100 and all(r.passed for r in results)
    parallel = run_checks(_claim(checks, tmp_path), jobs=8)
    assert [r.name for r in parallel] == [r.name for r in results]


def test_unicode_paths_json_and_yaml(tmp_path):
    folder = tmp_path / "dossier café ☕ 日本語"
    folder.mkdir()
    (folder / "résultat 🎬.txt").write_text("preuve ünïcode ✓",
                                            encoding="utf-8")
    claim_file = tmp_path / "cläim-✓.json"
    claim_file.write_text(
        '{"task": "unicode ✓", "checks": [{"type": "file", '
        '"path": "dossier café ☕ 日本語/résultat 🎬.txt", '
        '"contains": "ünïcode"}]}', encoding="utf-8")
    assert run_checks(load_claim(str(claim_file)))[0].passed
    yaml_file = tmp_path / "claim.yaml"
    yaml_file.write_text(
        "task: unicode yaml\nchecks:\n  - type: file\n"
        "    path: dossier café ☕ 日本語/résultat 🎬.txt\n"
        "    contains: ünïcode\n", encoding="utf-8")
    assert run_checks(load_claim(str(yaml_file)))[0].passed


@pytest.mark.skipif(os.sep != "/", reason="POSIX path normalization")
def test_windows_style_paths_on_posix(tmp_path):
    folder = tmp_path / "sub dir"
    folder.mkdir()
    (folder / "résultat.txt").write_text("preuve", encoding="utf-8")
    (tmp_path / "f0.txt").write_text("zero", encoding="utf-8")
    for path in (r"sub dir\résultat.txt", r".\f0.txt", r"sub\..\f0.txt"):
        result = run_checks(_claim([{"type": "file", "path": path}],
                                   tmp_path))[0]
        assert result.passed, (path, result.failures)
    # Drive-letter path is not joined onto base_dir; failure names it.
    result = run_checks(_claim(
        [{"type": "file", "path": r"C:\Users\test\file.txt"}], tmp_path))[0]
    assert not result.passed
    assert "C:/Users/test/file.txt" in result.failures[0]
    assert str(tmp_path) not in result.failures[0]


def test_very_long_command_output(tmp_path):
    code = ("import sys; sys.stdout.write('A'*5000000+'NEEDLE_END'); "
            "sys.stderr.write('B'*5000000+'ERR_END')")
    result = run_checks(_claim([{
        "type": "command", "command": [sys.executable, "-c", code],
        "stdout_contains": "NEEDLE_END",
        "stderr_contains": "ERR_END"}], tmp_path))[0]
    assert result.passed
    assert len(result.evidence["stdout"]) <= 2000
    assert result.evidence["stdout"].endswith("NEEDLE_END")
    assert result.evidence["stdout_bytes"] == 5000000 + len("NEEDLE_END")


def test_command_output_beyond_capture_cap(tmp_path):
    # The needle sits beyond the 16MB head cap AND buried under
    # more than a tail of trailing output, so it is in neither
    # searched region: FAIL, saying what was searched. (A needle
    # in the stream's actual tail does pass -- head+tail search,
    # loop6/loop33; the old form of this test put the needle at
    # the very end, which is exactly that searched tail.)
    code = ("import sys; sys.stdout.write("
            "'A'*20000000+'LATE_NEEDLE'+'B'*100000)")
    result = run_checks(_claim([{
        "type": "command", "command": [sys.executable, "-c", code],
        "stdout_contains": "LATE_NEEDLE"}], tmp_path))[0]
    assert not result.passed
    assert result.evidence["stdout_truncated"] is True
    assert "searched first 16MB" in result.failures[0]
    assert "tail" in result.failures[0]


def test_timeout_actually_times_out_and_kills_group(tmp_path):
    code = ("import subprocess, sys, time; "
            "subprocess.Popen([sys.executable, '-c', "
            "'import time; time.sleep(25)']); "
            "print('started', flush=True); time.sleep(25)")
    started = time.perf_counter()
    result = run_checks(_claim([{
        "type": "command", "command": [sys.executable, "-c", code],
        "timeout": 1}], tmp_path))[0]
    assert time.perf_counter() - started < 10
    assert not result.passed
    assert "timed out after 1s" in result.failures[0]
    assert "started" in result.evidence["stdout"]  # partial output kept


@pytest.mark.parametrize("bad", [0, -1, "5", None, True])
def test_invalid_timeout_rejected(tmp_path, bad):
    with pytest.raises(ClaimError):
        _claim([{"type": "command", "command": "true", "timeout": bad}],
               tmp_path)


class _RedirectHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        routes = {"/old": (302, "/new", b""),
                  "/new": (200, None, b"hello final"),
                  "/loop": (302, "/loop", b""),
                  "/to404": (302, "/missing", b""),
                  "/missing": (404, None, b"nope")}
        code, location, body = routes.get(self.path, (404, None, b"?"))
        self.send_response(code)
        if location:
            self.send_header("Location", location)
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture()
def redirect_server():
    server = HTTPServer(("127.0.0.1", 0), _RedirectHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def test_url_redirect_followed(redirect_server, tmp_path):
    result = run_checks(_claim([{
        "type": "url", "url": redirect_server + "/old",
        "contains": "hello final"}], tmp_path))[0]
    assert result.passed
    assert result.evidence["final_url"].endswith("/new")
    assert result.evidence["redirected"] is True


def test_url_redirect_asserted_without_following(redirect_server, tmp_path):
    result = run_checks(_claim([{
        "type": "url", "url": redirect_server + "/old",
        "expect_status": 302, "follow_redirects": False}], tmp_path))[0]
    assert result.passed
    assert result.evidence["status"] == 302
    assert result.evidence["location"] == "/new"


def test_url_redirect_to_404_and_loop(redirect_server, tmp_path):
    result = run_checks(_claim([{
        "type": "url", "url": redirect_server + "/to404"}], tmp_path))[0]
    assert not result.passed
    assert result.evidence["final_url"].endswith("/missing")
    result = run_checks(_claim([{
        "type": "url", "url": redirect_server + "/loop",
        "timeout": 3}], tmp_path))[0]
    assert not result.passed
    assert "loop or too many redirects" in result.failures[0]
