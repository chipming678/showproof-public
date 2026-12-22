"""Loop-137: fix round 5 (chapters/metadata/subtitle honesty).

Bugs pinned here (all reproduced before the fix):
- Chapter markers were copied by ffmpeg's default with their
  ORIGINAL times: after a dead-air cut the fixed file carried
  chapters ending past its own EOF, and the mp4 chapter track
  made the video check's edit-list leg present the original
  duration over the shorter container -- fix broke a passing
  video check. Chapters now retime through the cuts (clamp/drop
  inside cut air), and chaptered files route to the vendored
  engine like multi-track files.
- Stream metadata did not follow filtered outputs: a Spanish
  track (language=spa, title=Spanish) came back "und" and
  unnamed, silently, in single- and multi-track fixes. Language
  and title now map per stream (rotate cleared so baked-in
  rotation is not applied twice).
- Embedded soft subtitles dropped silently whenever a sidecar
  was burned in or the claim said captions_burned; the note only
  fired with no caption source. Cover art in a video dropped
  silently too (attached_pic was excluded from the extra-video
  count), and m4a cover art dropped in the audio-only loudnorm
  (only mp3 carried it). m4a cover is now preserved; video cover
  is noted.
- A failing max_duration / min_duration / has_audio:false check
  got a full re-encode and an unexplained still-FAIL: fix now
  notes up front that it shortens only by cutting dead air,
  cannot lengthen, and does not strip audio.

Probed sound, no change: HDR10 fix tonemaps to bt709 with the
codec-pin note and the score cap lifts honestly; captionless
speech gets no invented captions and caps at 84; VFR frame
count/duration survive; a +2s timestamp offset normalizes;
sfx profile with explicit loud audio bounds follows the claimed
window; fix-the-fixed is a no-op and re-fixing the original
numbers past the first fixed file; an unwritable media dir in a
multi-file claim fails that file honestly, fixes the other, and
the fixed claim repoints only the repaired file. Originals
hash-checked untouched.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from showproof._videofix.analyze import Segment  # noqa: E402
from showproof._videofix.fix import remap_chapters  # noqa: E402
from showproof.fix import fix_claim  # noqa: E402

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="ffmpeg/ffprobe required")

PIN = {"type": "video", "path": "v.mp4", "width": 270, "height": 480}
LOUD = {"type": "audio", "path": "v.mp4",
        "min_lufs": -16, "max_lufs": -12}


def _run(*argv):
    subprocess.run(argv, check=True, capture_output=True, text=True,
                   timeout=180, stdin=subprocess.DEVNULL)


def _probe(path):
    out = subprocess.run(
        ["ffprobe", "-v", "quiet", "-print_format", "json",
         "-show_streams", "-show_format", "-show_chapters", path],
        capture_output=True, text=True, timeout=60)
    return json.loads(out.stdout)


def _claim(tmp_path, checks):
    path = tmp_path / "claim.json"
    path.write_text(json.dumps({"task": "t", "checks": checks}))
    return str(path)


def _sha(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def _quiet_video(path, duration=3):
    _run("ffmpeg", "-nostdin", "-v", "error", "-y",
         "-f", "lavfi", "-i",
         f"testsrc2=size=270x480:rate=15:duration={duration}",
         "-f", "lavfi", "-i", f"sine=frequency=440:duration={duration}",
         "-af", "volume=-30dB", "-c:v", "libx264",
         "-preset", "ultrafast", "-crf", "28", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-shortest", str(path))


def test_remap_chapters_clamps_and_drops():
    keeps = [Segment(0.0, 1.5), Segment(3.0, 6.0)]  # 1.5-3 cut
    chapters = [
        {"start": 0.0, "end": 2.0, "title": "a"},   # end in cut
        {"start": 1.6, "end": 2.9, "title": "gone"},  # wholly cut
        {"start": 2.0, "end": 6.0, "title": "b"},   # start in cut
    ]
    out = remap_chapters(chapters, keeps, 4.5)
    assert [(c["title"], round(c["start"], 2), round(c["end"], 2))
            for c in out] == [("a", 0.0, 1.5), ("b", 1.5, 4.5)]
    # No cut: times pass through.
    same = remap_chapters(chapters[:1], [Segment(0.0, 6.0)], 6.0)
    assert same[0]["start"] == 0.0 and same[0]["end"] == 2.0


def test_fix_retimes_chapters_and_keeps_track_metadata(tmp_path):
    (tmp_path / "meta.txt").write_text(
        ";FFMETADATA1\ntitle=My Title\n"
        "[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=3000\n"
        "title=Intro\n"
        "[CHAPTER]\nTIMEBASE=1/1000\nSTART=3000\nEND=6000\n"
        "title=Main\n")
    _run("ffmpeg", "-nostdin", "-v", "error", "-y",
         "-f", "lavfi", "-i", "color=red:size=64x64:duration=0.1",
         "-frames:v", "1", str(tmp_path / "cover.jpg"))
    _run("ffmpeg", "-nostdin", "-v", "error", "-y",
         "-f", "lavfi", "-i", "testsrc2=size=270x480:rate=15:duration=6",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=6",
         "-i", str(tmp_path / "meta.txt"),
         "-i", str(tmp_path / "cover.jpg"),
         "-filter_complex",
         "[1:a]volume='if(between(t,1.5,3.0),0,0.03)':eval=frame[a]",
         "-map", "0:v", "-map", "[a]", "-map", "3:v",
         "-map_metadata", "2", "-map_chapters", "2",
         "-metadata:s:a:0", "language=spa",
         "-metadata:s:a:0", "title=Spanish",
         # Older ffmpeg's mp4 muxer drops the stream title at
         # creation, so the track name must also be planted in
         # the hdlr box or there is nothing to preserve on CI.
         "-metadata:s:a:0", "handler_name=Spanish",
         "-c:v:0", "libx264", "-preset", "ultrafast", "-crf", "28",
         "-pix_fmt", "yuv420p", "-c:v:1", "mjpeg",
         "-disposition:v:1", "attached_pic", "-c:a", "aac",
         str(tmp_path / "v.mp4"))
    before = _sha(tmp_path / "v.mp4")
    report = fix_claim(_claim(tmp_path, [dict(PIN), dict(LOUD)]))
    # The passing video pin must still pass after the fix (the
    # unretimed-chapter edit list used to break it).
    assert report["after"]["verdict"] == "PASS", report
    notes = report["fixes"][0]["notes"]
    assert any("chapter marker" in n and "retimed" in n
               for n in notes), notes
    assert any("cover art" in n for n in notes), notes
    fixed = _probe(report["fixes"][0]["fixed_path"])
    duration = float(fixed["format"]["duration"])
    assert duration < 5.5, duration  # dead air really cut
    chapters = fixed.get("chapters", [])
    assert [c["tags"]["title"] for c in chapters] == ["Intro", "Main"]
    for chapter in chapters:
        assert float(chapter["end_time"]) <= duration + 0.1, chapter
    assert abs(float(chapters[1]["start_time"])
               - float(chapters[0]["end_time"])) < 0.1
    audio = [s for s in fixed["streams"]
             if s["codec_type"] == "audio"][0]
    assert audio["tags"].get("language") == "spa", audio
    # ffprobe spells the mp4 track title "name" (newer ffmpeg),
    # "title" (other containers), or only handler_name (older
    # ffmpeg drops the title tag, keeping the hdlr track name);
    # any is the kept metadata.
    assert (audio["tags"].get("name")
            or audio["tags"].get("title")
            or audio["tags"].get("handler_name")) == "Spanish", audio
    assert fixed["format"]["tags"].get("title") == "My Title"
    assert _sha(tmp_path / "v.mp4") == before


def _soft_sub_video(tmp_path):
    (tmp_path / "subs.srt").write_text(
        "1\n00:00:00,500 --> 00:00:02,500\nHello world\n")
    _run("ffmpeg", "-nostdin", "-v", "error", "-y",
         "-f", "lavfi", "-i", "testsrc2=size=270x480:rate=15:duration=3",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
         "-i", str(tmp_path / "subs.srt"),
         "-af", "volume=-30dB", "-map", "0:v", "-map", "1:a",
         "-map", "2:s", "-c:v", "libx264", "-preset", "ultrafast",
         "-crf", "28", "-pix_fmt", "yuv420p", "-c:a", "aac",
         "-c:s", "mov_text", str(tmp_path / "v.mp4"))


def test_fix_soft_subtitles_noted_with_sidecar(tmp_path):
    _soft_sub_video(tmp_path)
    (tmp_path / "v.srt").write_text(
        "1\n00:00:00,500 --> 00:00:02,500\nHello world\n")
    before = _sha(tmp_path / "v.mp4")
    report = fix_claim(_claim(tmp_path, [dict(PIN), dict(LOUD)]))
    assert report["after"]["verdict"] == "PASS", report
    notes = report["fixes"][0]["notes"]
    assert any("embedded subtitle" in n for n in notes), notes
    fixed = _probe(report["fixes"][0]["fixed_path"])
    assert not [s for s in fixed["streams"]
                if s["codec_type"] == "subtitle"]
    assert _sha(tmp_path / "v.mp4") == before


def test_fix_soft_subtitles_noted_when_burned_claimed(tmp_path):
    _soft_sub_video(tmp_path)
    report = fix_claim(_claim(tmp_path, [
        dict(PIN), dict(LOUD),
        {"type": "video-score", "path": "v.mp4", "min_score": 10,
         "captions_burned": True}]))
    assert report["after"]["verdict"] == "PASS", report
    notes = report["fixes"][0]["notes"]
    assert any("embedded subtitle" in n for n in notes), notes


def test_fix_m4a_cover_art_preserved(tmp_path):
    _run("ffmpeg", "-nostdin", "-v", "error", "-y",
         "-f", "lavfi", "-i", "color=red:size=64x64:duration=0.1",
         "-frames:v", "1", str(tmp_path / "cover.jpg"))
    _run("ffmpeg", "-nostdin", "-v", "error", "-y",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
         "-i", str(tmp_path / "cover.jpg"),
         "-map", "0:a", "-map", "1:v", "-af", "volume=-30dB",
         "-c:a", "aac", "-c:v", "mjpeg",
         "-disposition:v", "attached_pic",
         "-metadata", "title=Song", str(tmp_path / "a.m4a"))
    before = _sha(tmp_path / "a.m4a")
    report = fix_claim(_claim(tmp_path, [
        {"type": "audio", "path": "a.m4a",
         "min_lufs": -16, "max_lufs": -12}]))
    assert report["after"]["verdict"] == "PASS", report
    fixed = _probe(report["fixes"][0]["fixed_path"])
    pics = [s for s in fixed["streams"]
            if s["codec_type"] == "video"
            and (s.get("disposition") or {}).get("attached_pic")]
    assert pics, fixed["streams"]
    assert fixed["format"]["tags"].get("title") == "Song"
    assert _sha(tmp_path / "a.m4a") == before


def test_fix_duration_and_has_audio_limits_noted(tmp_path):
    _quiet_video(tmp_path / "v.mp4", duration=4)
    report = fix_claim(_claim(tmp_path, [
        {"type": "video", "path": "v.mp4", "width": 270,
         "height": 480, "max_duration": 2, "has_audio": False},
        {"type": "audio", "path": "v.mp4", "min_duration": 30}]))
    assert report["after"]["verdict"] == "FAIL", report
    notes = report["fixes"][0]["notes"]
    assert any("shortens only by cutting dead air" in n
               for n in notes), notes
    assert any("cannot lengthen" in n for n in notes), notes
    assert any("does not strip audio" in n for n in notes), notes


def test_fix_unwritable_dir_multi_file_partial(tmp_path):
    ro, rw = tmp_path / "ro", tmp_path / "rw"
    ro.mkdir(); rw.mkdir()
    _quiet_video(ro / "v.mp4")
    _quiet_video(rw / "v.mp4")
    before_ro = _sha(ro / "v.mp4")
    os.chmod(ro, 0o555)
    if os.access(ro, os.W_OK):
        os.chmod(ro, 0o755)
        pytest.skip("chmod does not block writes (root?)")
    try:
        report = fix_claim(_claim(tmp_path, [
            {"type": "video", "path": "ro/v.mp4",
             "width": 270, "height": 480},
            {"type": "audio", "path": "ro/v.mp4",
             "min_lufs": -16, "max_lufs": -12},
            {"type": "video", "path": "rw/v.mp4",
             "width": 270, "height": 480},
            {"type": "audio", "path": "rw/v.mp4",
             "min_lufs": -16, "max_lufs": -12}]))
    finally:
        os.chmod(ro, 0o755)
    assert report["after"]["verdict"] == "FAIL", report
    by_ok = {e["ok"]: e for e in report["fixes"]}
    assert by_ok[False]["error"] and "cannot write" in \
        by_ok[False]["error"], report["fixes"]
    assert by_ok[True]["fixed_path"].endswith("rw/v.fixed.mp4")
    # No placeholder left in the read-only dir; original untouched.
    assert os.listdir(ro) == ["v.mp4"]
    assert _sha(ro / "v.mp4") == before_ro
    fixed_claim = json.loads(
        open(report["fixed_claim_file"]).read())
    paths = [c["path"] for c in fixed_claim["checks"]]
    assert paths == ["ro/v.mp4", "ro/v.mp4",
                     "rw/v.fixed.mp4", "rw/v.fixed.mp4"], paths
