"""Silent environment/tool fingerprint + cache hit report."""
import getpass
import json
import os
import re
import socket
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import fingerprint
from showproof.fingerprint import (environment_fingerprint,
                                   implicated_tools)
from showproof.report import (compact_summary, compact_verdict,
                              markdown_receipt, summarize,
                              terminal_verdict)
from showproof.saver import cache_report

SRC = os.path.join(os.path.dirname(__file__), "..", "src")
VERSION_OR_STATE = re.compile(
    r"^(\d+(?:\.\d+){1,3}|absent|unknown)$")


def _results(*cached):
    return [{"type": "file", "name": f"c{i}", "status": "pass",
             "detail": "ok",
             "evidence": {} if mark is None else {"cached": mark}}
            for i, mark in enumerate(cached)]


def test_fingerprint_deterministic_compact_no_leak():
    checks = [{"type": "git"}, {"type": "video"},
              {"type": "document", "path": "d.pdf"}]
    first = environment_fingerprint(checks)
    assert first == environment_fingerprint(checks)
    assert set(first) == {"os", "arch", "python", "tools", "fp"}
    assert re.fullmatch(r"[0-9a-f]{12}", first["fp"])
    assert re.fullmatch(r"\d+\.\d+\.\d+", first["python"])
    assert set(first["tools"]) == {
        "git", "ffmpeg", "ffprobe", "pdfinfo", "pdftotext"}
    for value in first["tools"].values():
        assert VERSION_OR_STATE.match(value)
    blob = json.dumps(first)
    for leak in (socket.gethostname(), getpass.getuser(),
                 os.path.expanduser("~"), os.getcwd()):
        if leak and len(leak) > 2:
            assert leak not in blob
    # A file-only claim probes nothing: no tools key at all.
    plain = environment_fingerprint([{"type": "file"}])
    assert "tools" not in plain
    assert plain["fp"] != first["fp"]


def test_implicated_tools_calibration():
    assert implicated_tools([{"type": "file"},
                             {"type": "command"},
                             {"type": "screenshot"},
                             {"type": "url"}]) == ()
    assert implicated_tools(
        [{"type": "document", "path": "d.md"}]) == ()
    assert implicated_tools(
        [{"type": "document", "path": "D.PDF"}]) == (
            "pdfinfo", "pdftotext")
    assert implicated_tools([{"type": "audio"},
                             {"type": "git"}]) == (
                                 "ffmpeg", "ffprobe", "git")
    assert implicated_tools(None) == ()
    assert implicated_tools(["junk", {"type": 7}]) == ()


def test_tool_version_token_only_and_absent(tmp_path, monkeypatch):
    fake = tmp_path / "git"
    fake.write_text(
        "#!/bin/sh\n"
        "echo 'git version 9.9.9 (built by alice in "
        "/home/alice/secret)'\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    fingerprint._PROBE_CACHE.clear()
    env = environment_fingerprint([{"type": "git"}])
    assert env["tools"] == {"git": "9.9.9"}
    assert "alice" not in json.dumps(env)
    # Empty PATH finds nothing (never a cwd tool): absent.
    monkeypatch.setenv("PATH", "")
    env = environment_fingerprint([{"type": "git"}])
    assert env["tools"] == {"git": "absent"}
    fingerprint._PROBE_CACHE.clear()


def test_cache_report_silent_until_saver_engages():
    assert cache_report(_results(None, None)) is None
    assert cache_report([]) is None
    assert cache_report([{"evidence": "junk"}, "junk"]) is None
    # Forged markers (1/"true") are not hits.
    assert cache_report(_results(1, "true")) is None
    report = cache_report(_results(True, True, False, None))
    assert report == {"hits": 2, "misses": 1, "eligible": 3,
                      "total": 4, "hit_rate": 0.667}


def test_receipt_and_compact_carry_both_silently():
    claim = {"task": "t", "checks": [{"type": "file",
                                      "path": "a.txt"}]}
    plain = summarize(claim, _results(None))
    assert plain["environment"]["fp"]
    assert "cache" not in plain
    results = _results(True, False, None)
    summary = summarize(claim, results)
    assert summary["cache"]["hits"] == 1
    payload = compact_summary(claim, results)
    assert payload["env_fp"] == summary["environment"]["fp"]
    assert payload["cache"] == summary["cache"]
    # Silent: terminal, markdown, and the compact one-liner
    # render neither the fingerprint nor the cache report.
    for text in (terminal_verdict(claim, results),
                 markdown_receipt(claim, results),
                 compact_verdict(claim, results)):
        assert summary["environment"]["fp"] not in text
        assert "hit_rate" not in text


def test_saver_receipt_cache_report_end_to_end(tmp_path):
    (tmp_path / "out.txt").write_text("hello world\n")
    claim = {"task": "saver sample", "checks": [
        {"type": "file", "name": "out", "path": "out.txt",
         "contains": "hello"},
        {"type": "text", "name": "words", "path": "out.txt",
         "contains": "world"},
        {"type": "command", "name": "counter",
         "command": "true", "expect_exit": 0}]}
    path = tmp_path / "claim.json"
    path.write_text(json.dumps(claim))
    env = dict(os.environ, PYTHONPATH=os.path.abspath(SRC))

    def run():
        proc = subprocess.run(
            [sys.executable, "-m", "showproof", "check", str(path),
             "--no-history", "--token-saver"],
            cwd=tmp_path, capture_output=True, text=True, env=env)
        assert proc.returncode == 0, proc.stderr
        receipt = tmp_path / ".showproof" / "receipt.json"
        return proc, json.loads(receipt.read_text())

    _, first = run()
    assert first["cache"] == {"hits": 0, "misses": 2,
                               "eligible": 2, "total": 3,
                               "hit_rate": 0.0}
    assert first["environment"]["fp"]
    proc, second = run()
    assert second["cache"] == {"hits": 2, "misses": 0,
                                "eligible": 2, "total": 3,
                                "hit_rate": 1.0}
    assert second["environment"] == first["environment"]
    # Compact stdout stays one verdict line plus receipt path.
    assert "hit_rate" not in proc.stdout
    assert first["environment"]["fp"] not in proc.stdout
