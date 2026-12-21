"""Silent non-claim auto-suggest: implied-but-unchecked areas.

An artifact asserted only as a file (code, page, clip) implies
an area no check covered. The receipt names it in one compact
line with the check that would cover it -- deterministically,
basename only, fewer/harder areas on strong claims, nothing
when the area is already covered.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.report import non_claims, summarize  # noqa: E402


def _items(checks, score=None, verdict="PASS"):
    strength = {"score": score} if score is not None else None
    results = [{"type": c["type"], "name": c["type"],
                "status": "pass", "detail": "ok", "evidence": {}}
               for c in checks]
    return non_claims({"task": "t", "checks": checks}, results,
                      strength, verdict)


def _line(checks, score=None):
    found = [i for i in _items(checks, score)
             if i.startswith("Not checked:")]
    assert len(found) <= 1
    return found[0] if found else ""


def test_code_and_page_never_run_or_rendered():
    checks = [{"type": "file", "path": "src/app.py",
               "contains": "def main"},
              {"type": "file", "path": "web/page.html"}]
    line = _line(checks)
    assert "execution of app.py (add a command check)" in line
    assert "rendering of page.html (add a screenshot check)" \
        in line
    # The specific line replaces the generic no-run line.
    assert not any("No command or live check ran" in i
                   for i in _items(checks))


def test_covered_areas_suggest_nothing():
    checks = [{"type": "file", "path": "src/app.py"},
              {"type": "file", "path": "web/page.html"},
              {"type": "command", "command": "python3 -m pytest"},
              {"type": "screenshot", "url": "http://localhost/"}]
    assert _line(checks) == ""


def test_video_sound_sibling():
    video = [{"type": "video", "path": "clip.mp4"}]
    assert "sound of clip.mp4 (add an audio check)" in _line(video)
    assert _line(video + [{"type": "audio", "path": "clip.mp4"}]) \
        == ""
    # A clip asserted only as a file: playback and sound both open.
    assert "playback and sound of clip.mp4 " \
        "(add a video-score check)" in _line(
            [{"type": "file", "path": "clip.mp4"}])


def test_url_html_rendering_but_api_url_quiet():
    page = [{"type": "url", "url": "https://example.com/",
             "contains": "<div class=hero>Hi</div>"}]
    assert "rendering (add a screenshot check)" in _line(page)
    api = [{"type": "url", "url": "https://example.com/api",
            "contains": '"ok": true'}]
    assert _line(api) == ""


def test_path_aware_covering():
    other = [{"type": "file", "path": "logo.png"},
             {"type": "image", "path": "banner.png"}]
    assert "visual content of logo.png" in _line(other)
    same = [{"type": "file", "path": "logo.png"},
            {"type": "image", "path": "assets/logo.png"}]
    assert _line(same) == ""


def test_soft_areas_drop_when_bytes_asserted():
    pinned = [{"type": "file", "path": "config.json",
               "contains": '"port": 8080'}]
    assert _line(pinned) == ""
    bare = [{"type": "file", "path": "config.json"}]
    assert "values of config.json (add a json check)" in _line(bare)
    # A hash pins bytes, not execution: hard areas stay.
    hashed = [{"type": "file", "path": "app.py",
               "sha256": "0" * 64}]
    assert "execution of app.py" in _line(hashed)


def test_strong_claims_minimal_noise():
    checks = [{"type": "file", "path": "app.py"},
              {"type": "file", "path": "page.html"},
              {"type": "file", "path": "logo.png"},
              {"type": "file", "path": "config.json"}]
    excellent = _line(checks, score=95)
    # Hard areas only, at most two, one line.
    assert "execution of app.py" in excellent
    assert "rendering of page.html" in excellent
    assert "logo.png" not in excellent
    assert "config.json" not in excellent
    weak = _line(checks, score=30)
    assert weak.count("(add ") == 3  # capped, still one line


def test_basename_only_and_deterministic():
    checks = [{"type": "file",
               "path": "/home/someone/private-dir/app.py"},
              {"type": "file", "path": "b/util.py"}]
    line = _line(checks)
    assert "execution of app.py (+1 more)" in line
    assert "private-dir" not in line
    claim = {"task": "t", "checks": checks}
    results = [{"type": "file", "name": "f", "status": "pass",
                "detail": "ok", "evidence": {}}] * 2
    assert summarize(claim, results)["non_claims"] == \
        summarize(claim, results)["non_claims"]


def test_fail_gets_no_suggestion():
    items = _items([{"type": "file", "path": "app.py"}],
                   verdict="FAIL")
    assert len(items) == 1
    assert not items[0].startswith("Not checked:")
