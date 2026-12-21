"""Loop-58: MCP builtin-fallback parity for newer command fields.

Command round 3 added stdout_not_contains/stderr_not_contains to
the engine, schema, claim validation, and docs, but the builtin
fallback did not list them, so a fallback verdict FAILed closed on
a valid claim (and its stdout_contains search was raw, so a
colour-split needle the engine accepts FAILed there too). The
fallback now mirrors the engine: normalized (NFC/LF/invisible/SGR)
search over the first 16MB + last 8KB tail of each stream,
truncation makes a not_contains gate FAIL unverifiable, and needle
type/shape is validated before the command runs.

Also pinned deliberate fail-closed parity for fields/types the
fallback does not implement (data column_types/not_contains, diff
max_changed_fraction, command env/min_tests_passed, image
not_blank, ...): explicit "cannot verify" FAILs,
never a PASS and never a misleading "unknown check type" for a
real type. Screenshot max_changed_fraction delegates to the
engine check, so it gets exact semantics; unknown screenshot
fields now fail closed instead of being ignored by the delegate.
Url checks delegate too (settle 118): headers / follow_redirects /
expect_headers are honoured by the engine delegate, an
unsatisfied or invalid one FAILs (invalid shapes without
fetching), and an unknown url field still fails closed here
instead of being ignored by the delegate.
"""
import os
import shutil
import struct
import sys
import threading
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import mcp  # noqa: E402

PY = [sys.executable, "-c"]


def _builtin(check):
    payload = mcp._builtin_verify({"task": "t", "checks": [check]})
    return payload["checks"][0]


def _cmd(code, **fields):
    return {"type": "command", "command": PY + [code], **fields}


# -------------------------------------- stdout/stderr_not_contains

def test_fallback_not_contains_pass_and_fail():
    ok = _builtin(_cmd("print('all good')",
                       stdout_not_contains=["FAILED", "Traceback"]))
    assert ok["pass"], ok
    bad = _builtin(_cmd("print('FAILED test_x')",
                        stdout_not_contains="FAILED"))
    assert not bad["pass"]
    assert "stdout contains forbidden 'FAILED'" in bad["detail"]
    err = _builtin(_cmd(
        "import sys; print('boom', file=sys.stderr)",
        stderr_not_contains="boom"))
    assert not err["pass"]
    assert "stderr contains forbidden 'boom'" in err["detail"]
    # The other stream being clean does not rescue it, and a
    # forbidden needle in stderr does not trip the stdout gate.
    cross = _builtin(_cmd(
        "import sys; print('boom', file=sys.stderr); print('fine')",
        stdout_not_contains="boom"))
    assert cross["pass"], cross


def test_fallback_not_contains_colour_split_and_invisible():
    # Colour-split forbidden text is still forbidden text.
    coloured = _builtin(_cmd(
        "import sys; sys.stdout.write('\\x1b[31mFAI\\x1b[0mLED')",
        stdout_not_contains="FAILED"))
    assert not coloured["pass"], coloured
    assert "contains forbidden" in coloured["detail"]
    # Zero-width split and CRLF/decomposed spellings too.
    zw = _builtin(_cmd(
        "import sys; sys.stdout.write('FAI\\u200bLED')",
        stdout_not_contains="FAILED"))
    assert not zw["pass"], zw
    crlf = _builtin(_cmd(
        "import sys; sys.stdout.buffer.write(b'line one\\r\\nFAILED\\r\\n')",
        stdout_not_contains="one\nFAILED"))
    assert not crlf["pass"], crlf
    # And contains gets the same normalization (engine parity):
    # a colour-split required needle now verifies in the fallback.
    wanted = _builtin(_cmd(
        "import sys; sys.stdout.write('\\x1b[32m5\\x1b[0m passed')",
        stdout_contains="5 passed"))
    assert wanted["pass"], wanted


def test_fallback_not_contains_truncated_fails_unverifiable(
        monkeypatch):
    monkeypatch.setattr(mcp, "_BUILTIN_CAPTURE_CAP", 1024)
    # Forbidden needle in the drained middle.
    middle = _builtin(_cmd(
        "import sys; sys.stdout.write("
        "'A' * 5000 + 'FORBIDDEN' + 'B' * 20000)",
        stdout_not_contains="FORBIDDEN"))
    assert not middle["pass"]
    assert "cannot be verified" in middle["detail"]
    assert "truncated" in middle["detail"]
    # Needle nowhere: truncation alone is unverifiable.
    clean = _builtin(_cmd(
        "import sys; sys.stdout.write('A' * 20000)",
        stdout_not_contains="FORBIDDEN"))
    assert not clean["pass"]
    assert "cannot be verified" in clean["detail"]
    # stderr truncates independently of stdout.
    err = _builtin(_cmd(
        "import sys; sys.stderr.write('A' * 20000); print('ok')",
        stderr_not_contains="FORBIDDEN",
        stdout_contains="ok"))
    assert not err["pass"]
    assert "stderr_not_contains" in err["detail"]
    # A contains needle in the actual tail still verifies past
    # the cap (head+tail search, like the engine)...
    tail = _builtin(_cmd(
        "import sys; sys.stdout.write('A' * 20000 + 'TAILNEEDLE')",
        stdout_contains="TAILNEEDLE"))
    assert tail["pass"], tail
    # ...but one in the drained middle does not (fallback must
    # not PASS what the engine FAILs by searching everything).
    drained = _builtin(_cmd(
        "import sys; sys.stdout.write("
        "'A' * 5000 + 'MIDNEEDLE' + 'B' * 20000)",
        stdout_contains="MIDNEEDLE"))
    assert not drained["pass"]
    assert "does not contain" in drained["detail"]


@pytest.mark.parametrize("field,value", [
    ("stdout_not_contains", "  "),
    ("stdout_not_contains", [123]),
    ("stdout_not_contains", [None]),
    ("stdout_not_contains", []),
    ("stderr_not_contains", True),
    ("stdout_not_contains", "\u200b\u200b"),   # invisible only
    ("stdout_not_contains", "\x1b[31m"),       # colour codes only
    ("stdout_contains", [123]),
    ("stderr_contains", ""),
])
def test_fallback_needle_validation_before_execution(
        tmp_path, field, value):
    marker = tmp_path / "RAN"
    check = _cmd(f"open({str(marker)!r}, 'w').write('x')",
                 **{field: value})
    result = _builtin(check)
    assert not result["pass"], result
    assert field in result["detail"]
    assert not marker.exists(), "command ran despite invalid needle"


def test_fallback_command_exit_and_timeout_still_fail():
    bad_exit = _builtin(_cmd("raise SystemExit(3)", expect_exit=0,
                             stdout_not_contains="FAILED"))
    assert not bad_exit["pass"]
    assert "exit 3" in bad_exit["detail"]
    slow = _builtin(_cmd("import time; time.sleep(30)", timeout=0.5,
                         stdout_not_contains="FAILED"))
    assert not slow["pass"]
    assert "timed out" in slow["detail"]


# --------------------------- deliberate fail-closed parity (other fields)

@pytest.mark.parametrize("check,field", [
    ({"type": "data", "path": "d.csv",
      "column_types": {"id": "int"}}, "column_types"),
    ({"type": "data", "path": "d.csv",
      "not_contains": "REPLACE_ME"}, "not_contains"),
    ({"type": "diff", "before": "a.png", "after": "b.png",
      "max_changed_fraction": 0.01}, "max_changed_fraction"),
    ({"type": "document", "path": "d.pdf",
      "not_contains": "TODO"}, "not_contains"),
    ({"type": "audio", "path": "a.wav",
      "max_clipped_ratio": 0.01}, "max_clipped_ratio"),
    ({"type": "git", "path": ".", "clean": True}, "clean"),
    ({"type": "video-score", "path": "v.mp4",
      "min_score": 80}, "min_score"),
])
def test_fallback_unimplemented_types_fail_closed(check, field):
    result = _builtin(check)
    assert not result["pass"], result
    assert "builtin verifier cannot verify" in result["detail"]
    assert field in result["detail"]
    assert "unknown check type" not in result["detail"]


@pytest.mark.parametrize("check,field", [
    ({"type": "command", "command": "true",
      "env": {"X": "1"}}, "env"),
    ({"type": "command", "command": "true",
      "min_tests_passed": 1}, "min_tests_passed"),
    ({"type": "command", "command": "true",
      "max_tests_skipped": 0}, "max_tests_skipped"),
    ({"type": "image", "path": "i.png", "not_blank": True},
     "not_blank"),
    ({"type": "image", "path": "i.png", "min_stdev": 5}, "min_stdev"),
    ({"type": "video", "path": "v.mp4", "not_static": True},
     "not_static"),
    ({"type": "video", "path": "v.mp4", "frame_at": 1.0}, "frame_at"),
    # url headers/follow_redirects/expect_headers delegate to the
    # engine (see the delegated-url tests below); an unknown url
    # field must still fail closed, never reach the delegate.
    ({"type": "url", "url": "http://127.0.0.1:9/",
      "bogus_future_field": 1}, "bogus_future_field"),
    ({"type": "file", "path": "f.txt",
      "max_age_seconds": 60}, "max_age_seconds"),
    ({"type": "screenshot", "path": "s.png",
      "bogus_future_field": 1}, "bogus_future_field"),
])
def test_fallback_unimplemented_fields_fail_closed(check, field):
    result = _builtin(check)
    assert not result["pass"], result
    assert "builtin verifier cannot verify" in result["detail"]
    assert field in result["detail"]


def test_fallback_unsupported_command_field_never_executes(tmp_path):
    marker = tmp_path / "RAN"
    result = _builtin({
        "type": "command",
        "command": PY + [f"open({str(marker)!r}, 'w').write('x')"],
        "min_tests_passed": 1})
    assert not result["pass"]
    assert not marker.exists()


# ---------------- url headers/redirects/header-assertions via delegate

class _UrlHandler(BaseHTTPRequestHandler):
    seen = []

    def do_GET(self):
        type(self).seen.append((self.path, dict(self.headers)))
        if self.path == "/redir":
            self.send_response(302)
            self.send_header("Location", "/target")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if self.path == "/echo" \
                and self.headers.get("X-Preview") != "yes":
            body = b"no preview"
            self.send_response(403)
        elif self.path == "/echo":
            body = b"preview needle"
            self.send_response(200)
        else:
            body = b"target needle"
            self.send_response(200)
        self.send_header("X-Version", "3")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture()
def url_server():
    _UrlHandler.seen = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _UrlHandler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever,
                              daemon=True)
    thread.start()
    yield (f"http://127.0.0.1:{server.server_address[1]}",
           _UrlHandler.seen)
    server.shutdown()
    server.server_close()


def test_fallback_url_headers_delegated(url_server):
    base, seen = url_server
    # The request header is actually sent: only it unlocks 200.
    ok = _builtin({"type": "url", "url": base + "/echo",
                   "headers": {"X-Preview": "yes"},
                   "contains": "preview"})
    assert ok["pass"], ok
    assert any(any(k.lower() == "x-preview" and v == "yes"
                   for k, v in headers.items())
               for _, headers in seen)
    # Without it (or with the wrong value) the gate FAILs; the
    # field is honoured, not silently dropped into a PASS.
    for extra in ({}, {"headers": {"X-Preview": "no"}}):
        denied = _builtin({"type": "url", "url": base + "/echo",
                           **extra})
        assert not denied["pass"], denied


def test_fallback_url_follow_redirects_delegated(url_server):
    base, _seen = url_server
    raw = _builtin({"type": "url", "url": base + "/redir",
                    "follow_redirects": False,
                    "expect_status": 302})
    assert raw["pass"], raw
    # Not following means the 302 itself is judged: expecting the
    # final 200 FAILs, and following then expecting 302 FAILs.
    not_final = _builtin({"type": "url", "url": base + "/redir",
                          "follow_redirects": False,
                          "expect_status": 200})
    assert not not_final["pass"], not_final
    followed = _builtin({"type": "url", "url": base + "/redir",
                         "follow_redirects": True,
                         "contains": "target"})
    assert followed["pass"], followed
    followed_302 = _builtin({"type": "url", "url": base + "/redir",
                             "follow_redirects": True,
                             "expect_status": 302})
    assert not followed_302["pass"], followed_302


def test_fallback_url_expect_headers_delegated(url_server):
    base, _seen = url_server
    ok = _builtin({"type": "url", "url": base + "/target",
                   "expect_headers": {"x-version": "3"},
                   "not_expect_headers": ["X-Powered-By"]})
    assert ok["pass"], ok
    wrong = _builtin({"type": "url", "url": base + "/target",
                      "expect_headers": {"X-Version": "9"}})
    assert not wrong["pass"], wrong
    assert "X-Version" in wrong["detail"]
    absent = _builtin({"type": "url", "url": base + "/target",
                       "expect_headers": {"X-Missing": "1"}})
    assert not absent["pass"], absent
    forbidden = _builtin({"type": "url", "url": base + "/target",
                          "not_expect_headers": ["x-version"]})
    assert not forbidden["pass"], forbidden


def test_fallback_url_invalid_header_shapes_fail_without_fetching(
        url_server):
    base, seen = url_server
    for extra in ({"headers": {"Bad Header": "y"}},
                  {"headers": {"X-A": "1", "x-a": "2"}},
                  {"headers": {"Content-Length": "5"}},
                  {"expect_headers": {}},
                  {"expect_headers": {"Bad Header": "v"}},
                  {"not_expect_headers": []}):
        result = _builtin({"type": "url", "url": base + "/target",
                           **extra})
        assert not result["pass"], (extra, result)
    assert seen == [], "invalid header shape still fetched"


# ---------------- screenshot max_changed_fraction via engine delegate

def _png(path, width=200, height=150, extra=None):
    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I",
                              zlib.crc32(tag + data) & 0xFFFFFFFF))

    def pixel(x, y):
        if 10 <= x < 90 and 10 <= y < 70:
            return (0, 0, 0, 255)
        if extra and extra[0] <= x < extra[2] \
                and extra[1] <= y < extra[3]:
            return (0, 0, 0, 255)
        return (255, 255, 255, 255)

    raw = b"".join(
        b"\x00" + b"".join(bytes(pixel(x, y)) for x in range(width))
        for y in range(height))
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height,
                                     8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b""))


@pytest.mark.skipif(not shutil.which("ffmpeg")
                    or not shutil.which("ffprobe"),
                    reason="ffmpeg/ffprobe required")
def test_fallback_screenshot_max_changed_fraction(tmp_path):
    _png(tmp_path / "base.png")
    _png(tmp_path / "modal.png", extra=(150, 100, 180, 130))
    # max_mean_diff loosened so only the changed-share bound decides.
    base = {"type": "screenshot", "path": str(tmp_path / "modal.png"),
            "baseline": str(tmp_path / "base.png"),
            "max_mean_diff": 50}
    # Modal is 30x30 of 200x150 = 0.03 changed share.
    caught = _builtin({**base, "max_changed_fraction": 0.001})
    assert not caught["pass"], caught
    assert "changed fraction" in caught["detail"]
    within = _builtin({**base, "max_changed_fraction": 0.1})
    assert within["pass"], within
    # Without a baseline the bound is never checked: FAIL.
    no_base = _builtin({"type": "screenshot",
                        "path": str(tmp_path / "modal.png"),
                        "max_changed_fraction": 0.001})
    assert not no_base["pass"]
    assert "needs a baseline" in no_base["detail"]
    # 1 bounds nothing: FAIL, not a vacuous PASS.
    trivial = _builtin({**base, "max_changed_fraction": 1})
    assert not trivial["pass"]
