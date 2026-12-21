"""Screenshot check type: file evidence + optional headless-Chromium
url capture. Blank screenshots FAIL. No OCR (contains_text rejected)."""
import os
import shutil
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import screenshot as screenshot_mod  # noqa: E402
from showproof.checks import run_check  # noqa: E402
from showproof.claim import ClaimError, parse_claim  # noqa: E402

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg"), reason="ffmpeg required for blank detection")


def _make_image(path, color="blue", size="800x600", draw=False):
    vf = ("drawbox=x=40:y=40:w=300:h=200:color=white:t=fill,"
          "drawbox=x=400:y=300:w=300:h=200:color=red:t=fill") if draw else "null"
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                    "-f", "lavfi", "-i", f"color=c={color}:s={size}",
                    "-vf", vf, "-frames:v", "1", str(path)], check=True)
    return str(path)


def _claim(check):
    return parse_claim({"task": "shot", "checks": [check]})


# ---------------------------------------------------------------- schema

def test_schema_accepts_file_url_and_both():
    _claim({"type": "screenshot", "path": "shot.png",
            "min_width": 800, "min_height": 600, "not_blank": True})
    _claim({"type": "screenshot", "url": "http://localhost:3000/"})
    _claim({"type": "screenshot", "url": "file:///tmp/page.html",
            "path": "evidence/shot.png", "viewport_width": 1440,
            "viewport_height": 900, "wait_ms": 500, "timeout": 30})


@pytest.mark.parametrize("check", [
    {"type": "screenshot"},                                   # no source
    {"type": "screenshot", "path": "s.png", "contains_text": "Hi"},  # no OCR
    {"type": "screenshot", "url": "ftp://example.com"},       # bad scheme
    {"type": "screenshot", "path": "s.png", "min_width": 0},
    {"type": "screenshot", "path": "s.png", "min_height": "600"},
    {"type": "screenshot", "path": "s.png", "not_blank": "yes"},
    {"type": "screenshot", "path": "s.png", "bogus_field": 1},
])
def test_schema_rejects(check):
    with pytest.raises(ClaimError):
        _claim(check)


def test_schema_contains_text_error_says_no_ocr():
    with pytest.raises(ClaimError, match="no OCR"):
        _claim({"type": "screenshot", "path": "s.png",
                "contains_text": "Welcome"})


# ------------------------------------------------------------------ file

def test_file_screenshot_passes_and_copies_to_bundle(tmp_path):
    shot = _make_image(tmp_path / "landing.png", draw=True)
    bundle = tmp_path / "bundle"
    result = run_check(
        {"type": "screenshot", "path": "landing.png",
         "min_width": 800, "min_height": 600, "not_blank": True},
        base_dir=str(tmp_path), bundle_dir=str(bundle))
    assert result.passed, result.failures
    assert result.evidence["source"] == "file"
    assert result.evidence["width"] == 800
    assert result.evidence["height"] == 600
    assert result.evidence["luma_stdev"] > 2.0
    copied = result.evidence["bundle_copy"]
    assert os.path.isfile(copied)
    assert os.path.basename(copied).startswith("screenshot-")
    assert result.evidence["screenshot"] == copied
    assert os.path.getsize(copied) == os.path.getsize(shot)


@pytest.mark.parametrize("color", ["white", "black"])
def test_blank_screenshot_fails(tmp_path, color):
    _make_image(tmp_path / "blank.png", color=color)
    result = run_check({"type": "screenshot", "path": "blank.png",
                        "not_blank": True}, base_dir=str(tmp_path))
    assert not result.passed
    assert any("blank" in f for f in result.failures), result.failures
    assert result.evidence["luma_stdev"] < 2.0


def test_blank_allowed_only_when_explicit(tmp_path):
    _make_image(tmp_path / "blank.png", color="white")
    result = run_check({"type": "screenshot", "path": "blank.png",
                        "not_blank": False}, base_dir=str(tmp_path))
    assert result.passed, result.failures


def test_missing_and_too_small_fail(tmp_path):
    _make_image(tmp_path / "small.png", size="320x240", draw=True)
    for check in ({"type": "screenshot", "path": "nope.png"},
                  {"type": "screenshot", "path": "small.png",
                   "min_width": 800},
                  {"type": "screenshot", "path": "small.png",
                   "min_height": 600}):
        result = run_check(check, base_dir=str(tmp_path))
        assert not result.passed, check


# ------------------------------------------------------------------- url

_PAGE = """<!doctype html><html><body style="margin:0;background:#123">
<div style="width:600px;height:300px;background:#e33;color:#fff;
font-size:64px;font-family:sans-serif">HELLO PROOF</div>
<div style="width:400px;height:200px;background:#fd0"></div>
</body></html>"""

_BLANK_PAGE = "<!doctype html><html><body style='margin:0;background:#fff'></body></html>"


def _page_url(tmp_path, html=_PAGE, name="page.html"):
    page = tmp_path / name
    page.write_text(html, encoding="utf-8")
    return page.as_uri()


@pytest.mark.skipif(not screenshot_mod.find_chromium(),
                    reason="no headless Chromium available")
def test_url_screenshot_captured_and_bundled(tmp_path):
    bundle = tmp_path / "bundle"
    result = run_check(
        {"type": "screenshot", "url": _page_url(tmp_path),
         "viewport_width": 1000, "viewport_height": 700,
         "min_width": 1000, "min_height": 700, "not_blank": True},
        base_dir=str(tmp_path), bundle_dir=str(bundle))
    assert result.passed, result.failures
    assert result.evidence["source"] == "url"
    assert result.evidence["captured"] is True
    assert result.evidence["browser"]
    assert (result.evidence["width"], result.evidence["height"]) == (1000, 700)
    assert os.path.isfile(result.evidence["bundle_copy"])


@pytest.mark.skipif(not screenshot_mod.find_chromium(),
                    reason="no headless Chromium available")
def test_url_blank_page_fails(tmp_path):
    result = run_check(
        {"type": "screenshot", "url": _page_url(tmp_path, _BLANK_PAGE),
         "not_blank": True},
        base_dir=str(tmp_path), bundle_dir=str(tmp_path / "bundle"))
    assert not result.passed
    assert any("blank" in f for f in result.failures), result.failures


def test_url_without_browser_fails_clearly(tmp_path, monkeypatch):
    monkeypatch.setattr(screenshot_mod, "find_chromium", lambda explicit=None: None)
    result = run_check(
        {"type": "screenshot", "url": "http://localhost:3000/"},
        base_dir=str(tmp_path))
    assert not result.passed
    failure = " ".join(result.failures)
    assert "no headless Chromium" in failure
    assert "path" in failure  # tells the agent the file alternative


def test_bad_chromium_path_fails_clearly(tmp_path):
    result = run_check(
        {"type": "screenshot", "url": "http://localhost:3000/",
         "chromium_path": "/no/such/chrome"},
        base_dir=str(tmp_path))
    assert not result.passed
    assert "chromium_path" in " ".join(result.failures)
