"""Screenshot UI probe: viewports, console errors, visible text,
overflow, clipping, overlap. Fake-CDP browser proves integration
without Chromium; real Chromium tests skip honestly when absent."""
import json
import os
import shutil
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import screenshot as screenshot_mod  # noqa: E402
from showproof.checks import run_check  # noqa: E402
from showproof.claim import ClaimError, parse_claim  # noqa: E402
from showproof.explain import explain_claim, lint_claim  # noqa: E402
from showproof.screenshot import analyze_ui_probe  # noqa: E402
from showproof.strength import proof_strength  # noqa: E402

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg"), reason="ffmpeg required for blank detection")


def _claim(check):
    return parse_claim({"task": "ui", "checks": [check]})


_UI = {"type": "screenshot", "url": "file:///tmp/page.html",
       "viewports": [{"name": "desktop", "width": 1280, "height": 800},
                     {"name": "mobile", "width": 390, "height": 844}],
       "require_text": ["Solar System Explorer"],
       "no_console_errors": True, "no_horizontal_overflow": True,
       "no_clipped_elements": True, "no_overlap": True}


def test_schema_accepts_ui_fields():
    _claim(dict(_UI))
    _claim({"type": "screenshot", "url": "http://localhost:8000/",
            "require_text": ["Hi"], "no_console_errors": True})


@pytest.mark.parametrize("check", [
    {"type": "screenshot", "path": "s.png",
     "require_text": ["Hi"]},                      # UI needs url
    {"type": "screenshot", "path": "s.png",
     "viewports": [{"name": "m", "width": 390, "height": 844}]},
    {"type": "screenshot", "url": "file:///tmp/p.html",
     "viewports": []},
    {"type": "screenshot", "url": "file:///tmp/p.html",
     "viewports": [{"name": "a/b", "width": 390, "height": 844}]},
    {"type": "screenshot", "url": "file:///tmp/p.html",
     "viewports": [{"name": "m", "width": 390, "height": 844},
                   {"name": "m", "width": 800, "height": 600}]},
    {"type": "screenshot", "url": "file:///tmp/p.html",
     "viewports": [{"name": "m", "width": 0, "height": 844}]},
    {"type": "screenshot", "url": "file:///tmp/p.html",
     "viewports": [{"name": "d", "width": 1280, "height": 800}],
     "viewport_width": 800},                       # contradicts first
    {"type": "screenshot", "url": "file:///tmp/p.html",
     "require_text": []},
    {"type": "screenshot", "url": "file:///tmp/p.html",
     "require_text": ["  "]},
    {"type": "screenshot", "url": "file:///tmp/p.html",
     "no_console_errors": False},                  # asserts nothing
    {"type": "screenshot", "url": "file:///tmp/p.html",
     "no_overlap": "yes"},
])
def test_schema_rejects_ui_shapes(check):
    with pytest.raises(ClaimError):
        _claim(check)


def _probe(**over):
    probe = {
        "title": "Explorer", "text": "Solar System Explorer Play",
        "inner_width": 390, "inner_height": 844, "scroll_width": 390,
        "console_errors": [],
        "elements": [
            {"tag": "h1", "label": "", "text": "Solar System Explorer",
             "path": "0", "interactive": False, "x": 10, "y": 10,
             "width": 300, "height": 40, "scroll_width": 300,
             "client_width": 300, "scroll_height": 40,
             "client_height": 40, "overflow_x": "visible",
             "overflow_y": "visible"},
            {"tag": "button", "label": "#play", "text": "Play",
             "path": "1", "interactive": True, "x": 10, "y": 80,
             "width": 100, "height": 40, "scroll_width": 100,
             "client_width": 100, "scroll_height": 40,
             "client_height": 40, "overflow_x": "visible",
             "overflow_y": "visible"},
        ],
    }
    probe.update(over)
    return probe


_OPTS = {"require_text": ["Solar System Explorer"],
         "no_console_errors": True, "no_horizontal_overflow": True,
         "no_clipped_elements": True, "no_overlap": True}


def test_probe_clean_passes():
    summary, failures = analyze_ui_probe(_probe(), "mobile", _OPTS)
    assert failures == []
    assert summary["horizontal_overflow_px"] == 0
    assert summary["missing_text"] == []


def test_probe_catches_each_defect():
    probe = _probe(scroll_width=520,
                   console_errors=["console.error: boom"],
                   text="Something else")
    probe["elements"][0].update(
        {"x": 300, "width": 200, "scroll_width": 260,
         "client_width": 200, "overflow_x": "hidden"})
    probe["elements"].append(
        {"tag": "button", "label": "#pause", "text": "Pause",
         "path": "2", "interactive": True, "x": 20, "y": 85,
         "width": 100, "height": 40, "scroll_width": 100,
         "client_width": 100, "scroll_height": 40,
         "client_height": 40, "overflow_x": "visible",
         "overflow_y": "visible"})
    summary, failures = analyze_ui_probe(probe, "mobile", _OPTS)
    joined = "\n".join(failures)
    assert "console error" in joined
    assert "does not visibly render" in joined
    assert "overflows horizontally" in joined and "130px" in joined
    assert "clipped element" in joined
    assert "overlapping interactive" in joined
    assert summary["clipped_elements"]
    assert summary["overlapping_interactive"]


def test_probe_ancestor_overlap_is_layout():
    probe = _probe()
    probe["elements"][1]["path"] = "1/0"
    probe["elements"].append(
        {"tag": "a", "label": "", "text": "Play", "path": "1",
         "interactive": True, "x": 10, "y": 80, "width": 100,
         "height": 40, "scroll_width": 100, "client_width": 100,
         "scroll_height": 40, "client_height": 40,
         "overflow_x": "visible", "overflow_y": "visible"})
    _summary, failures = analyze_ui_probe(probe, "mobile", _OPTS)
    assert failures == []


def test_strength_and_explain_and_lint():
    plain = {"task": "ui", "checks": [
        {"type": "screenshot", "url": "http://localhost:8000/",
         "min_width": 1280}]}
    rich = {"task": "ui", "checks": [dict(
        _UI, url="http://localhost:8000/", min_width=1280)]}
    assert proof_strength(rich)["score"] > \
        proof_strength(plain)["score"]
    explained = json.dumps(explain_claim(_claim(dict(_UI))))
    assert "mobile 390x844" in explained
    assert "no console errors" in explained
    warnings = lint_claim(_claim(
        {"type": "screenshot", "url": "http://localhost:8000/"}))
    assert any("pixels only" in w["message"] for w in warnings)
    warnings = lint_claim(_claim(dict(_UI)))
    assert not any("pixels only" in w["message"] for w in warnings)


# ------------------------------------------------------- fake CDP --
_FAKE_BROWSER = r'''
import base64, hashlib, json, os, socket, struct, sys, threading, zlib

def png(width, height):
    raw = b""
    for y in range(height):
        raw += b"\x00" + b"".join(
            bytes((x % 256, y % 256, (x + y) % 256))
            for x in range(width))
    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff))
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height,
                                         8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw))
            + chunk(b"IEND", b""))

profile = next(a.split("=", 1)[1] for a in sys.argv
               if a.startswith("--user-data-dir="))
server = socket.socket()
server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
server.bind(("127.0.0.1", 0))
server.listen(5)
port = server.getsockname()[1]
with open(os.path.join(profile, "DevToolsActivePort"), "w") as fh:
    fh.write(f"{port}\n/devtools/browser/fake\n")

state = {"width": 1280, "height": 800, "url": ""}

def probe():
    bad = "bad=1" in state["url"]
    mobile = state["width"] <= 600
    elements = [
        {"tag": "h1", "label": "", "text": "Solar System Explorer",
         "path": "0", "interactive": False, "x": 10, "y": 10,
         "width": 300, "height": 40, "scroll_width": 300,
         "client_width": 300, "scroll_height": 40,
         "client_height": 40, "overflow_x": "visible",
         "overflow_y": "visible"},
        {"tag": "button", "label": "#play", "text": "Play",
         "path": "1", "interactive": True, "x": 10, "y": 80,
         "width": 100, "height": 40, "scroll_width": 100,
         "client_width": 100, "scroll_height": 40,
         "client_height": 40, "overflow_x": "visible",
         "overflow_y": "visible"},
    ]
    if bad and mobile:
        elements[0].update({"x": 300, "width": 200,
                            "scroll_width": 260,
                            "client_width": 200,
                            "overflow_x": "hidden"})
    return {"title": "Explorer",
            "text": "Solar System Explorer Play",
            "inner_width": state["width"],
            "inner_height": state["height"],
            "scroll_width": state["width"] + (130 if bad and mobile else 0),
            "elements": elements}

def send(conn, payload):
    data = json.dumps(payload).encode()
    header = bytearray([0x81])
    if len(data) < 126:
        header.append(len(data))
    elif len(data) < 65536:
        header.append(126); header += struct.pack(">H", len(data))
    else:
        header.append(127); header += struct.pack(">Q", len(data))
    conn.sendall(bytes(header) + data)

def recv_exact(conn, buf, count):
    while len(buf) < count:
        chunk = conn.recv(262144)
        if not chunk:
            raise ConnectionError("closed")
        buf += chunk
    return buf[:count], buf[count:]

def handle_ws(conn, buf):
    while True:
        head, buf = recv_exact(conn, buf, 2)
        length = head[1] & 0x7f
        if length == 126:
            raw, buf = recv_exact(conn, buf, 2)
            length = struct.unpack(">H", raw)[0]
        elif length == 127:
            raw, buf = recv_exact(conn, buf, 8)
            length = struct.unpack(">Q", raw)[0]
        mask, buf = recv_exact(conn, buf, 4)
        payload, buf = recv_exact(conn, buf, length)
        payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        msg = json.loads(payload)
        method, params = msg.get("method"), msg.get("params") or {}
        result = {}
        if method == "Emulation.setDeviceMetricsOverride":
            state["width"], state["height"] = params["width"], params["height"]
        elif method == "Page.navigate":
            state["url"] = params["url"]
            if "bad=1" in state["url"]:
                send(conn, {"method": "Runtime.consoleAPICalled",
                            "params": {"type": "error", "args": [
                                {"value": "boom from page"}]}})
            send(conn, {"method": "Page.loadEventFired", "params": {}})
        elif method == "Runtime.evaluate":
            result = {"result": {"value": probe()}}
        elif method == "Page.captureScreenshot":
            result = {"data": base64.b64encode(
                png(state["width"], state["height"])).decode()}
        send(conn, {"id": msg["id"], "result": result})

while True:
    conn, _ = server.accept()
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = conn.recv(65536)
        if not chunk:
            break
        data += chunk
    head, _, rest = data.partition(b"\r\n\r\n")
    if b"Upgrade: websocket" in head:
        key = next(line.split(b": ", 1)[1] for line in head.split(b"\r\n")
                   if line.lower().startswith(b"sec-websocket-key"))
        accept = base64.b64encode(hashlib.sha1(
            key + b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest())
        conn.sendall(b"HTTP/1.1 101 Switching Protocols\r\n"
                     b"Upgrade: websocket\r\nConnection: Upgrade\r\n"
                     b"Sec-WebSocket-Accept: " + accept + b"\r\n\r\n")
        try:
            handle_ws(conn, rest)
        except Exception:
            pass
        conn.close()
        break
    body = json.dumps([{"type": "page",
                        "webSocketDebuggerUrl":
                        f"ws://127.0.0.1:{port}/devtools/page/1"}]).encode()
    conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                 b"Content-Length: " + str(len(body)).encode()
                 + b"\r\n\r\n" + body)
    conn.close()
'''


def _fake_browser(tmp_path):
    script = tmp_path / "fake-chromium"
    script.write_text("#!" + sys.executable + "\n" + _FAKE_BROWSER)
    script.chmod(0o755)
    return str(script)


def _page(tmp_path, query=""):
    page = tmp_path / "page.html"
    page.write_text(
        "<!doctype html><title>Explorer</title>"
        "<h1>Solar System Explorer</h1><button>Play</button>")
    return page.as_uri() + query


def test_ui_capture_two_viewports_pass(tmp_path):
    check = dict(_UI, url=_page(tmp_path), path="shot.png",
                 chromium_path=_fake_browser(tmp_path), wait_ms=10)
    result = run_check(check, base_dir=str(tmp_path),
                       bundle_dir=str(tmp_path / "bundle"))
    assert result.passed, result.failures
    viewports = result.evidence["viewports"]
    assert [v["name"] for v in viewports] == ["desktop", "mobile"]
    assert os.path.isfile(tmp_path / "shot.png")
    assert os.path.isfile(tmp_path / "shot.mobile.png")
    assert viewports[1]["judged_width"] == 390
    assert viewports[1]["missing_text"] == []
    assert viewports[0]["console_errors"] == []


def test_ui_capture_defects_fail_per_viewport(tmp_path):
    check = dict(_UI, url=_page(tmp_path, "?bad=1"), path="shot.png",
                 chromium_path=_fake_browser(tmp_path), wait_ms=10)
    result = run_check(check, base_dir=str(tmp_path),
                       bundle_dir=str(tmp_path / "bundle"))
    assert not result.passed
    joined = "\n".join(result.failures)
    assert "console error" in joined
    assert "overflows horizontally" in joined
    assert "clipped element" in joined
    assert "'mobile'" in joined


def test_ui_capture_without_browser_fails_closed(tmp_path, monkeypatch):
    monkeypatch.setattr(screenshot_mod, "find_chromium",
                        lambda explicit=None: None)
    result = run_check(dict(_UI, url=_page(tmp_path)),
                       base_dir=str(tmp_path))
    assert not result.passed
    assert "no headless Chromium" in " ".join(result.failures)


@pytest.mark.skipif(not screenshot_mod.find_chromium(),
                    reason="no headless Chromium available")
def test_ui_capture_real_chromium(tmp_path):
    page = tmp_path / "page.html"
    page.write_text(
        "<!doctype html><title>Explorer</title><style>"
        "body{font-family:sans-serif;background:#123;color:#fff}"
        "h1{font-size:40px}</style>"
        "<h1>Solar System Explorer</h1><button>Play</button>"
        "<div style='width:300px;height:200px;background:#e33'></div>")
    check = dict(_UI, url=page.as_uri(), path="shot.png", wait_ms=100)
    result = run_check(check, base_dir=str(tmp_path),
                       bundle_dir=str(tmp_path / "bundle"))
    assert result.passed, result.failures
    assert len(result.evidence["viewports"]) == 2
