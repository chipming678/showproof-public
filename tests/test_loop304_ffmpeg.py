"""Loop 304 (missing-dependency honesty): external tools off PATH.

Matrix probed first (fresh CLI process per cell, symlink-farm PATH
missing one tool): video/audio/image/diff/screenshot-file/git/
video-score all FAIL naming the missing tool; irrelevant missing
tools still PASS; screenshot-url without Chromium FAILs named;
command checks FAIL 127/ENOENT named. Three dishonest cells:

- Image formats without a parsed header (TGA/PPM/QOI/EXR/PCX/SGI/
  XBM/JXL, and AVIF/HEIF spellings .avifs/.hif): doctor --claim
  preflighted "Ready" without ffprobe (its needs map knew only
  .avif/.heic/.heif), then the run FAILed blaming "corrupt"
  dimensions instead of naming ffprobe. Needs map now covers every
  ffprobe-only known image extension; image/diff failures name
  ffprobe when it is missing.
- PDF page bound: with pdftotext present but pdfinfo missing the
  bound FAILed "page count unknown" (unnamed), while with BOTH
  poppler tools missing it PASSed on the minimal parser's count --
  having a tool made the verdict worse, and doctor called pdfinfo
  required ("cannot PASS") about a claim that PASSed without it.
  The pdftotext path now falls back to the built-in page count
  (receipt names pages_source), pdfinfo is degraded in preflight,
  and an uncountable bound FAILs naming pdfinfo.
- Pinned sound: the matrix cells above, at run_check level.
"""
import os
import shutil
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_check  # noqa: E402
from showproof.doctor import (ToolStatus, claim_preflight,  # noqa: E402
                              claim_tool_needs)

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="ffmpeg/ffprobe required to build fixtures")

TOOLS = ("ffmpeg", "ffprobe", "pdftotext", "pdfinfo", "git")


def _farm(tmp_path, monkeypatch, missing=()):
    """PATH with symlinks to the real tools minus `missing`."""
    farm = tmp_path / ("farm-" + "-".join(missing or ("all",)))
    farm.mkdir(exist_ok=True)
    for tool in TOOLS:
        real = shutil.which(tool)
        link = farm / tool
        if tool in missing or not real:
            if link.is_symlink():
                link.unlink()
        elif not link.exists():
            link.symlink_to(real)
    monkeypatch.setenv("PATH", str(farm))
    return farm


def _ffmpeg(*args):
    subprocess.run([shutil.which("ffmpeg"), "-v", "error", "-y",
                    *args], check=True, capture_output=True,
                   timeout=120)


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    d = tmp_path_factory.mktemp("loop304")
    _ffmpeg("-f", "lavfi", "-i",
            "testsrc2=size=160x120:rate=10:duration=1",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
            "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-c:a", "aac", str(d / "v.mp4"))
    _ffmpeg("-f", "lavfi", "-i", "sine=frequency=440:duration=1",
            "-c:a", "pcm_s16le", str(d / "a.wav"))
    _ffmpeg("-f", "lavfi", "-i", "testsrc2=size=120x90:duration=0.1",
            "-frames:v", "1", str(d / "img.png"))
    _ffmpeg("-f", "lavfi", "-i", "testsrc2=size=120x90:duration=0.1",
            "-frames:v", "1", str(d / "img.tga"))
    _ffmpeg("-f", "lavfi", "-i", "testsrc2=size=120x90:duration=0.1",
            "-frames:v", "1", "-c:v", "libaom-av1",
            "-still-picture", "1", str(d / "img.avif"))
    return d


def _pdf(path):
    content = b"BT /F1 24 Tf 72 720 Td (Hello proof world) Tj ET"
    objs = [
        (1, b"<< /Type /Catalog /Pages 2 0 R >>"),
        (2, b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>"),
        (3, b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> "
            b">> >>"),
        (4, b"<< /Length %d >>\nstream\n%s\nendstream"
            % (len(content), content)),
        (5, b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"),
    ]
    out = b"%PDF-1.4\n"
    offsets = {}
    for num, body in objs:
        offsets[num] = len(out)
        out += b"%d 0 obj\n%s\nendobj\n" % (num, body)
    xref = len(out)
    out += b"xref\n0 6\n0000000000 65535 f \n"
    for num in range(1, 6):
        out += b"%010d 00000 n \n" % offsets[num]
    out += (b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n"
            b"%%%%EOF\n" % xref)
    path.write_bytes(out)
    return path


# ------------------------------------------------------- doctor needs --

@pytest.mark.parametrize("path", [
    "a.tga", "a.ppm", "a.qoi", "a.exr", "a.jxl", "a.avifs", "a.hif",
    "a.jp2", "a.sgi", "a.dds", "a.pcx", "a.xbm", "a.hdr",
])
def test_doctor_image_ffprobe_only_formats_require_ffprobe(path):
    needs = claim_tool_needs([{"type": "image", "path": path}])
    assert needs["required"] == ["python", "ffmpeg", "ffprobe"]


@pytest.mark.parametrize("check", [
    {"type": "image", "path": "a.png"},
    {"type": "image", "path": "a.jpg"},
    {"type": "diff", "before": "a.png", "after": "b.webp"},
    {"type": "screenshot", "path": "a.png", "baseline": "b.png"},
])
def test_doctor_header_formats_do_not_require_ffprobe(check):
    assert "ffprobe" not in claim_tool_needs([check])["required"]


def test_doctor_diff_and_baseline_ffprobe_only_sides():
    diff = claim_tool_needs([{"type": "diff", "before": "a.png",
                              "after": "b.tga"}])
    assert "ffprobe" in diff["required"]
    shot = claim_tool_needs([{"type": "screenshot", "path": "a.png",
                              "baseline": "b.ppm"}])
    assert "ffprobe" in shot["required"]


def test_doctor_pdf_page_bound_pdfinfo_degraded_not_required():
    needs = claim_tool_needs([{"type": "document", "path": "r.pdf",
                               "min_pages": 2}])
    assert needs["required"] == ["python"]
    assert needs["degraded"] == ["pdftotext", "pdfinfo"]
    results = [ToolStatus(name, ok=name == "python",
                          core=name == "python",
                          detail="ok" if name == "python" else "missing")
               for name in ("python", "pdftotext", "pdfinfo")]
    verdict = claim_preflight(results, needs)
    assert verdict["ready"] is True
    assert verdict["degraded_missing"] == ["pdftotext", "pdfinfo"]
    assert claim_preflight(results, needs, strict=True)["ready"] \
        is False


# ---------------------------------------------------- named failures --

def test_image_tga_without_ffprobe_names_tool_not_corrupt(
        media, tmp_path, monkeypatch):
    _farm(tmp_path, monkeypatch, missing=("ffprobe",))
    result = run_check({"type": "image", "path": "img.tga",
                        "width": 120, "height": 90}, str(media))
    assert not result.passed
    assert any("ffprobe is missing" in f for f in result.failures)
    assert not any("corrupt" in f for f in result.failures)


def test_image_avif_without_ffprobe_names_tool(
        media, tmp_path, monkeypatch):
    _farm(tmp_path, monkeypatch, missing=("ffprobe",))
    result = run_check({"type": "image", "path": "img.avif",
                        "width": 120, "height": 90}, str(media))
    assert not result.passed
    assert any("ffprobe is missing" in f for f in result.failures)


def test_diff_tga_without_ffprobe_names_tool(
        media, tmp_path, monkeypatch):
    _farm(tmp_path, monkeypatch, missing=("ffprobe",))
    result = run_check({"type": "diff", "before": "img.tga",
                        "after": "img.png", "max_mean_diff": 30},
                       str(media))
    assert not result.passed
    assert any("ffprobe is missing" in f for f in result.failures)


# ------------------------------------------------------------ document --

@pytest.mark.skipif(not shutil.which("pdftotext"),
                    reason="pdftotext required for this cell")
def test_pdf_pages_pass_without_pdfinfo_via_minimal_count(
        tmp_path, monkeypatch):
    _pdf(tmp_path / "doc.pdf")
    _farm(tmp_path, monkeypatch, missing=("pdfinfo",))
    result = run_check({"type": "document", "path": "doc.pdf",
                        "contains": "Hello proof", "pages": 1},
                       str(tmp_path))
    assert result.passed, result.failures
    assert result.evidence["pages"] == 1
    assert result.evidence["method"] == "pdftotext"
    assert "minimal-pdf-parser" in result.evidence["pages_source"]


def test_pdf_pages_pass_without_any_poppler(tmp_path, monkeypatch):
    _pdf(tmp_path / "doc.pdf")
    _farm(tmp_path, monkeypatch, missing=("pdftotext", "pdfinfo"))
    result = run_check({"type": "document", "path": "doc.pdf",
                        "contains": "Hello proof", "pages": 1},
                       str(tmp_path))
    assert result.passed, result.failures
    assert result.evidence["method"] == "minimal-pdf-parser"


def test_pdf_page_unknown_failure_names_pdfinfo(tmp_path, monkeypatch):
    import showproof.checks as checks_mod
    import showproof.document as document_mod
    _pdf(tmp_path / "doc.pdf")
    farm = _farm(tmp_path, monkeypatch, missing=("pdfinfo",))
    if not (farm / "pdftotext").exists():
        # Poppler-less host (CI): the farm cannot symlink a real
        # pdftotext, so extraction would take the minimal
        # parser, which counts pages itself and never consults
        # the _minimal_pages_fallback stub below -- the cell
        # under test (pdftotext present, pdfinfo missing,
        # fallback cannot count) would never happen and the
        # check would PASS. Stand in a pdftotext that prints the
        # fixture text so the pdftotext branch runs
        # deterministically; the real-tool cell is covered by
        # test_pdf_pages_pass_without_pdfinfo_via_minimal_count.
        if os.name == "nt":
            pytest.skip("pdftotext required for this cell")
        stub = farm / "pdftotext"
        stub.write_text("#!/bin/sh\necho 'Hello proof world'\n")
        stub.chmod(0o755)
    monkeypatch.setattr(document_mod, "_minimal_pages_fallback",
                        lambda path: None)
    assert checks_mod.safe_which("pdftotext") is not None
    assert checks_mod.safe_which("pdfinfo") is None
    result = run_check({"type": "document", "path": "doc.pdf",
                        "contains": "Hello proof", "pages": 1},
                       str(tmp_path))
    assert not result.passed
    assert any("page count unknown" in f and "pdfinfo is missing" in f
               for f in result.failures)


# --------------------------------------------------------- pinned sound --

def test_video_without_ffmpeg_fails_named(media, tmp_path,
                                          monkeypatch):
    _farm(tmp_path, monkeypatch, missing=("ffmpeg",))
    result = run_check({"type": "video", "path": "v.mp4",
                        "min_duration": 0.5}, str(media))
    assert not result.passed
    assert any("ffmpeg missing" in f for f in result.failures)


def test_video_and_audio_without_ffprobe_fail_named(
        media, tmp_path, monkeypatch):
    _farm(tmp_path, monkeypatch, missing=("ffprobe",))
    for check in ({"type": "video", "path": "v.mp4"},
                  {"type": "audio", "path": "a.wav"}):
        result = run_check(check, str(media))
        assert not result.passed
        assert any("ffprobe" in f for f in result.failures)


def test_image_png_without_ffmpeg_fails_named(media, tmp_path,
                                              monkeypatch):
    _farm(tmp_path, monkeypatch, missing=("ffmpeg",))
    result = run_check({"type": "image", "path": "img.png"},
                       str(media))
    assert not result.passed
    assert any("ffmpeg missing" in f for f in result.failures)


def test_git_without_git_fails_named(tmp_path, monkeypatch):
    _farm(tmp_path, monkeypatch, missing=("git",))
    result = run_check({"type": "git", "path": "."}, str(tmp_path))
    assert not result.passed
    assert any("git is not installed" in f for f in result.failures)


def test_irrelevant_missing_tools_still_pass(media, tmp_path,
                                             monkeypatch):
    _farm(tmp_path, monkeypatch,
          missing=("pdftotext", "pdfinfo", "git"))
    result = run_check({"type": "image", "path": "img.png",
                        "width": 120, "height": 90}, str(media))
    assert result.passed, result.failures


def test_screenshot_url_bad_chromium_path_fails_named(
        tmp_path, monkeypatch):
    _farm(tmp_path, monkeypatch)
    result = run_check(
        {"type": "screenshot", "url": "http://127.0.0.1:9/",
         "path": "shot.png",
         "chromium_path": str(tmp_path / "no-chromium")},
        str(tmp_path))
    assert not result.passed
    assert any("chromium" in f.lower() for f in result.failures)
