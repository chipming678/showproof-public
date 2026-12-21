"""Loop 169 (SCREENSHOT round 7): identity + ancillary-payload audit.

Bugs proven before fixing:
- The 64MiB cap bound only captures: an existing-file screenshot
  carrying a 65MiB tEXt chunk PASSed and was copied into the
  bundle whole, and a 65MiB-tEXt baseline PASSed the diff. Same
  bundle denial of service the capture cap exists for.
- Capture identity: Chromium wrote straight to the claim-chosen
  destination, which every sibling check knows. Under --jobs a
  command check overwriting the destination composed a PASS from
  pixels Chromium never produced (image hash from one version,
  baseline diff from another, identity re-verify only catching it
  when the final bytes happened to differ from the judged hash).
  Capture now writes a private unpredictable sibling, publishes
  by atomic replace, and pins captured_sha256; the judged file
  must match it, and the baseline diff runs on private copies
  verified byte-identical to the judged shot/baseline (swap for
  the diff + restore afterwards composed the same PASS).
- A relative chromium_path resolved against the verifier's cwd,
  not the claim dir like every other path field: the claim's own
  browser was "not an executable file" from another cwd, and a
  same-named binary in the cwd (untrusted checkout) ran instead.
- The receipt named the baseline path but never its bytes (no
  baseline_sha256/bytes, diff image hashed only at identity
  snapshot time, after a predictable-name overwrite could pin
  the wrong bytes).

Probed sound (pinned): region/mask/aspect_ratio/crop gaming
fields are unknown-field errors (no such capture modes);
a deliberately loose baseline bound (max_mean_diff 254,
max_changed_fraction 0.999) PASSes only with the bound and the
measured diff recorded in evidence; a 200 redirect to /login is
recorded as final_url and a baseline FAILs the login shot;
expect_status 404 with a matching error-page baseline PASSes,
while a soft-404 (200 + wrong pixels) FAILs the baseline; an
old baseline is not freshness-checked (known-good reference)
while the shot's max_age_seconds still binds.
"""
import hashlib
import os
import shutil
import struct
import sys
import threading
import time
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import screenshot as screenshot_mod  # noqa: E402
from showproof import visual as visual_mod  # noqa: E402
from showproof.checks import run_check  # noqa: E402
from showproof.claim import ClaimError, parse_claim  # noqa: E402
from showproof.screenshot import MAX_CAPTURE_BYTES  # noqa: E402

needs_ffmpeg = pytest.mark.skipif(
    not shutil.which("ffmpeg"), reason="ffmpeg required for decode")


def _chunk(tag, data):
    return (struct.pack(">I", len(data)) + tag + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))


def _png_bytes(width=400, height=300, mode="content"):
    rows = []
    for y in range(height):
        row = bytearray(b"\x00")
        for x in range(width):
            if mode == "alt":
                colour = (30, 200, 30) if (x // 50 + y // 50) % 2 \
                    else (200, 200, 30)
            else:
                colour = (200, 30, 30) if (x // 50 + y // 50) % 2 \
                    else (30, 30, 200)
            row += bytes(colour)
        rows.append(bytes(row))
    return (b"\x89PNG\r\n\x1a\n"
            + _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height,
                                          8, 2, 0, 0, 0))
            + _chunk(b"IDAT", zlib.compress(b"".join(rows)))
            + _chunk(b"IEND", b""))


def _big_text_png(path):
    """Valid content PNG carrying a >64MiB tEXt chunk (sparse)."""
    png = _png_bytes()
    payload_len = MAX_CAPTURE_BYTES + 1024 * 1024
    keyword = b"Comment\x00"
    crc = zlib.crc32(b"tEXt" + keyword)
    remaining = payload_len - len(keyword)
    zeros = b"\x00" * (1024 * 1024)
    while remaining > 0:
        step = min(remaining, len(zeros))
        crc = zlib.crc32(zeros[:step], crc)
        remaining -= step
    with open(path, "wb") as fh:
        fh.write(png[:-12])
        fh.write(struct.pack(">I", payload_len) + b"tEXt" + keyword)
        fh.seek(len(png) - 12 + 8 + payload_len)
        fh.write(struct.pack(">I", crc & 0xFFFFFFFF))
        fh.write(png[-12:])
    return path


def _fake_chromium(tmp_path, name, source):
    path = tmp_path / name
    path.write_text(
        f"#!{sys.executable}\nimport shutil, sys\n"
        "for arg in sys.argv:\n"
        "    if arg.startswith('--screenshot='):\n"
        f"        shutil.copy({str(source)!r}, "
        "arg.split('=', 1)[1])\n", encoding="utf-8")
    path.chmod(0o755)
    return str(path)


@pytest.fixture
def page(tmp_path):
    path = tmp_path / "page.html"
    path.write_text("<h1>hi</h1>", encoding="utf-8")
    return path


@pytest.fixture
def good_png(tmp_path):
    path = tmp_path / "good.png"
    path.write_bytes(_png_bytes())
    return path


@pytest.fixture
def alt_png(tmp_path):
    path = tmp_path / "alt.png"
    path.write_bytes(_png_bytes(mode="alt"))
    return path


def _capture(tmp_path, url, fake, **kw):
    return run_check(
        {"type": "screenshot", "url": url, "path": "shot.png",
         "chromium_path": fake, "viewport_width": 400,
         "viewport_height": 300, **kw},
        base_dir=str(tmp_path), bundle_dir=str(tmp_path / "bundle"))


# --------------------------------------------------- ancillary cap --

@needs_ffmpeg
def test_oversize_text_chunk_file_screenshot_fails_not_bundled(
        tmp_path):
    big = _big_text_png(tmp_path / "big.png")
    assert os.path.getsize(big) > MAX_CAPTURE_BYTES
    result = run_check({"type": "screenshot", "path": "big.png"},
                       base_dir=str(tmp_path),
                       bundle_dir=str(tmp_path / "bundle"))
    assert not result.passed
    assert any("64MiB" in f for f in result.failures), result.failures
    assert not result.evidence.get("bundle_copy")


@needs_ffmpeg
def test_oversize_text_chunk_baseline_fails(tmp_path, good_png):
    _big_text_png(tmp_path / "big.png")
    result = run_check(
        {"type": "screenshot", "path": "good.png",
         "baseline": "big.png"},
        base_dir=str(tmp_path), bundle_dir=str(tmp_path / "bundle"))
    assert not result.passed
    assert any("baseline" in f and "64MiB" in f
               for f in result.failures), result.failures


@needs_ffmpeg
def test_baseline_bytes_and_diff_image_are_hash_pinned(
        tmp_path, good_png):
    result = run_check(
        {"type": "screenshot", "path": "good.png",
         "baseline": "good.png"},
        base_dir=str(tmp_path), bundle_dir=str(tmp_path / "bundle"))
    # baseline == shot file itself FAILs; use a copy for the PASS.
    assert not result.passed
    shutil.copy(good_png, tmp_path / "baseline.png")
    result = run_check(
        {"type": "screenshot", "path": "good.png",
         "baseline": "baseline.png"},
        base_dir=str(tmp_path), bundle_dir=str(tmp_path / "bundle"))
    assert result.passed, result.failures
    want = hashlib.sha256(good_png.read_bytes()).hexdigest()
    assert result.evidence["baseline_sha256"] == want
    assert result.evidence["baseline_bytes"] == \
        os.path.getsize(good_png)
    diff = result.evidence["baseline_diff_image"]
    assert result.evidence["baseline_diff_image_sha256"] == \
        hashlib.sha256(open(diff, "rb").read()).hexdigest()
    # Pinned diff inputs are cleaned up, not left in the bundle.
    assert not [n for n in os.listdir(tmp_path / "bundle")
                if n.startswith(".showproof-baseline-")]


# ------------------------------------------------- capture identity --

@needs_ffmpeg
def test_swap_between_capture_and_judging_fails(
        tmp_path, page, good_png, alt_png, monkeypatch):
    # Chromium captures the login wall (alt); a sibling overwrites
    # the known destination with baseline-matching pixels before
    # the image verdict reads it.
    fake = _fake_chromium(tmp_path, "fakelogin", alt_png)
    real_capture = screenshot_mod.capture_url

    def swapping_capture(url, out_path, **kw):
        result = real_capture(url, out_path, **kw)
        shutil.copy(good_png, out_path)
        return result

    monkeypatch.setattr(screenshot_mod, "capture_url",
                        swapping_capture)
    result = _capture(tmp_path, page.as_uri(), fake,
                      baseline="good.png")
    assert not result.passed
    assert any("changed between capture and judging" in f
               for f in result.failures), result.failures
    assert result.evidence["captured_sha256"] == hashlib.sha256(
        alt_png.read_bytes()).hexdigest()


@needs_ffmpeg
def test_swap_during_baseline_diff_then_restore_fails(
        tmp_path, page, good_png, alt_png, monkeypatch):
    # Capture is the login wall (alt) and is judged as such; the
    # destination is swapped to baseline pixels only for the
    # baseline diff, then restored, so hash/identity checks that
    # compare before/after see a stable file.
    fake = _fake_chromium(tmp_path, "fakelogin2", alt_png)
    real_diff = visual_mod.diff_images
    shot = tmp_path / "shot.png"

    def swapping_diff(path_a, path_b, **kw):
        shutil.copy(good_png, shot)
        try:
            return real_diff(path_a, path_b, **kw)
        finally:
            shutil.copy(alt_png, shot)

    monkeypatch.setattr(visual_mod, "diff_images", swapping_diff)
    result = _capture(tmp_path, page.as_uri(), fake,
                      baseline="good.png")
    assert not result.passed
    assert result.evidence["baseline_mean_diff"] > 2.0, \
        result.evidence


@needs_ffmpeg
def test_honest_capture_records_captured_sha256(
        tmp_path, page, good_png):
    fake = _fake_chromium(tmp_path, "fakeok", good_png)
    result = _capture(tmp_path, page.as_uri(), fake,
                      baseline="good.png")
    assert result.passed, result.failures
    want = hashlib.sha256(good_png.read_bytes()).hexdigest()
    assert result.evidence["captured_sha256"] == want
    assert result.evidence["sha256"] == want


# ------------------------------------------- relative chromium_path --

@needs_ffmpeg
def test_relative_chromium_path_is_claim_relative(
        tmp_path, page, good_png, alt_png, monkeypatch):
    claim_dir = tmp_path / "claim"
    claim_dir.mkdir()
    shutil.copy(good_png, claim_dir / "good.png")
    _fake_chromium(claim_dir, "mychrome", claim_dir / "good.png")
    # A same-named binary in the verifier's cwd would capture the
    # wrong page; it must not be the one that runs.
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    _fake_chromium(cwd, "mychrome", alt_png)
    monkeypatch.chdir(cwd)
    result = run_check(
        {"type": "screenshot", "url": page.as_uri(),
         "path": "shot.png", "chromium_path": "./mychrome",
         "viewport_width": 400, "viewport_height": 300,
         "baseline": "good.png"},
        base_dir=str(claim_dir),
        bundle_dir=str(claim_dir / "bundle"))
    assert result.passed, result.failures
    assert result.evidence["baseline_mean_diff"] == 0.0


# ---------------------------------------------------- probed sound --

@pytest.mark.parametrize("field", [
    "region", "mask", "crop", "aspect_ratio", "ignore_regions",
])
def test_diff_gaming_fields_are_unknown(field):
    # No region crop / mask / aspect capture mode exists: claiming
    # one must not silently PASS as a full-frame baseline diff.
    with pytest.raises(ClaimError):
        parse_claim({"task": "t", "checks": [
            {"type": "screenshot", "path": "good.png",
             "baseline": "base.png", field: [[0, 0, 400, 300]]}]})


@needs_ffmpeg
def test_loose_baseline_bound_is_recorded_not_hidden(
        tmp_path, good_png, alt_png):
    # Threshold gaming is the claim author's explicit choice; the
    # receipt must show the bound next to the measured diff.
    result = run_check(
        {"type": "screenshot", "path": "alt.png",
         "baseline": "good.png", "max_mean_diff": 254},
        base_dir=str(tmp_path), bundle_dir=str(tmp_path / "bundle"))
    assert result.passed, result.failures
    assert result.evidence["baseline_max_mean_diff"] == 254
    assert result.evidence["baseline_mean_diff"] > 100
    assert result.evidence["baseline_changed_fraction"] > 0.9
    # Even a 0.999 changed-fraction bound still catches a total
    # page change (fraction 1.0), and the bound is recorded.
    result = run_check(
        {"type": "screenshot", "path": "alt.png",
         "baseline": "good.png", "max_mean_diff": 254,
         "max_changed_fraction": 0.999},
        base_dir=str(tmp_path), bundle_dir=str(tmp_path / "bundle"))
    assert not result.passed
    assert result.evidence["baseline_max_changed_fraction"] == 0.999


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path == "/app":
            self.send_response(302)
            self.send_header("Location", "/login")
            self.end_headers()
        elif self.path == "/missing":
            self.send_response(404)
            self.end_headers()
            self.wfile.write(b"not found")
        else:
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"<h1>page</h1>")


@pytest.fixture
def server():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=httpd.serve_forever,
                              daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


@needs_ffmpeg
def test_login_redirect_recorded_and_baseline_catches_it(
        tmp_path, server, good_png, alt_png):
    fake = _fake_chromium(tmp_path, "fakelogin3", alt_png)
    result = _capture(tmp_path, server + "/app", fake)
    # 200 after redirect: not auto-failed, but final_url names
    # where it landed — the receipt cannot claim /app.
    assert result.passed, result.failures
    assert result.evidence["http_status"] == 200
    assert result.evidence["final_url"].endswith("/login")
    result = _capture(tmp_path, server + "/app", fake,
                      baseline="good.png")
    assert not result.passed
    assert any("differs from baseline" in f
               for f in result.failures), result.failures


@needs_ffmpeg
def test_expect_status_vs_content_mismatch(
        tmp_path, server, good_png, alt_png):
    # Claiming the 404 page itself, with its own baseline: PASS.
    fake = _fake_chromium(tmp_path, "fake404", alt_png)
    shutil.copy(alt_png, tmp_path / "error-baseline.png")
    result = _capture(tmp_path, server + "/missing", fake,
                      expect_status=404,
                      baseline="error-baseline.png")
    assert result.passed, result.failures
    # Soft 404: status 200 satisfies expect_status, but the pixels
    # are the error page, not the baseline page.
    result = _capture(tmp_path, server + "/soft404", fake,
                      expect_status=200, baseline="good.png")
    assert not result.passed
    assert result.evidence["http_status"] == 200
    assert any("differs from baseline" in f
               for f in result.failures), result.failures


@needs_ffmpeg
def test_old_baseline_not_freshness_checked(tmp_path, good_png):
    shutil.copy(good_png, tmp_path / "baseline.png")
    old = time.time() - 30 * 86400
    os.utime(tmp_path / "baseline.png", (old, old))
    result = run_check(
        {"type": "screenshot", "path": "good.png",
         "baseline": "baseline.png", "max_age_seconds": 3600},
        base_dir=str(tmp_path), bundle_dir=str(tmp_path / "bundle"))
    assert result.passed, result.failures
