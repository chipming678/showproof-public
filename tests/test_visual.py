import importlib.util
import os
import subprocess

import pytest

_spec = importlib.util.spec_from_file_location(
    "visual",
    os.path.join(os.path.dirname(__file__), "..", "src", "showproof", "visual.py"))
visual = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(visual)

pytestmark = pytest.mark.skipif(
    not visual._ffmpeg(), reason="ffmpeg required")


def _make_image(path, color="blue", size="320x240", draw=False):
    vf = "drawbox=x=10:y=10:w=100:h=80:color=white:t=fill" if draw else "null"
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                    "-f", "lavfi", "-i", f"color=c={color}:s={size}",
                    "-vf", vf, "-frames:v", "1", str(path)], check=True)
    return str(path)


def test_blank_image_fails(tmp_path):
    ev = visual.check_image(_make_image(tmp_path / "blank.png", "white"))
    assert ev["blank"] is True and ev["ok"] is False


def test_drawn_image_passes(tmp_path):
    ev = visual.check_image(_make_image(tmp_path / "ok.png", draw=True),
                            min_width=100, min_height=100)
    assert ev["ok"] is True and ev["width"] == 320 and ev["blank"] is False


def test_missing_image_is_evidence_not_exception(tmp_path):
    ev = visual.check_image(str(tmp_path / "nope.png"))
    assert ev["ok"] is False and "error" in ev


def test_diff_self_identical_and_other_differs(tmp_path):
    a = _make_image(tmp_path / "a.png", draw=True)
    b = _make_image(tmp_path / "b.png", "red", draw=True)
    assert visual.diff_images(a, a)["identical"] is True
    diff = visual.diff_images(a, b, str(tmp_path / "diff.png"))
    assert diff["mean_diff"] > 2.0 and diff["ok"] is False
    assert os.path.isfile(diff["diff_image"])


def test_stamp_pass_and_fail(tmp_path):
    src = _make_image(tmp_path / "src.png", draw=True)
    for verdict in ("PASS", "FAIL"):
        ev = visual.stamp_image(src, str(tmp_path / f"{verdict}.png"),
                                verdict, "unit test")
        assert ev["ok"] is True and os.path.isfile(ev["stamped"])


def test_contact_sheet_and_check_video(tmp_path):
    video = str(tmp_path / "clip.mp4")
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                    "-f", "lavfi", "-i", "testsrc2=s=270x480:r=10:d=3",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", video], check=True)
    sheet = visual.contact_sheet(video, str(tmp_path / "sheet.png"),
                                 cols=3, rows=2)
    assert sheet["ok"] is True and sheet["frames"] == 6
    ev = visual.check_video(video, str(tmp_path / "evidence"))
    assert ev["ok"] is True and ev["duration"] >= 2.9


def test_standalone_load_uses_safe_tool_lookup(tmp_path, monkeypatch):
    # Regression (cycle 9 integration): this module is loaded above
    # by file path with no package context, so visual.py's relative
    # `from .toolpath import ...` must fall back to the sibling
    # toolpath.py -- collection used to die on that import. And the
    # fallback must be the real safe lookup, not a shutil.which
    # stand-in: an empty PATH entry means cwd, so a planted
    # ./ffmpeg must not be found.
    trap = tmp_path / "ffmpeg"
    trap.write_text("#!/bin/sh\necho trap\n")
    trap.chmod(0o755)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", ":/nonexistent")
    assert visual._ffmpeg() is None
    assert visual.safe_which("ffmpeg") is None
    assert ":/nonexistent" not in visual.safe_env()["PATH"]
