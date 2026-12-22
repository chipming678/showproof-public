"""Unit tests for showproof (visual proof-of-done), per ../SPEC.md.

Engine interface (src/showproof/__init__.py):
  showproof.load_claim(path)   -> Claim(task, claim, checks, base_dir, ...)
  showproof.parse_claim(data)  -> Claim (validates; empty checks = ClaimError)
  showproof.run_checks(claim, bundle_dir=...) -> list[CheckResult(passed, type,
                                                name, evidence, failures)]
  CLI: python -m showproof check claim.json   (exit 0 PASS, exit 1 FAIL)

Check dicts: {"type": "file"|"command"|"image"|"video"|"url"|"json"|"text", ...}
  file:    path, min_bytes?, contains?
  command: command (str or list), expect_exit?, stdout_contains?
  image:   path, min_width?, min_height?   (must exist, have dimensions, not blank)
  video:   path, min_duration?, min_width?, min_height?
  url:     url, expect_status?, contains?
  json:    path, key (dotted path), equals? / contains?
  text:    path, contains? / regex?

Run: pytest tests/  OR  python3 tests/test_showproof.py  (plain runner)
If the engine is missing, every test fails with a clear MISSING ENGINE
message instead of a stack of import errors.
"""
import hashlib
import json
import os
import struct
import subprocess
import sys
import tempfile
import threading
import zlib
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

try:
    import showproof
    ENGINE_MISSING = None
except Exception as exc:  # engine not built yet (parallel swarm)
    showproof = None
    ENGINE_MISSING = f"MISSING ENGINE: cannot import showproof from src/: {exc}"


def _require_engine():
    assert showproof is not None, ENGINE_MISSING
    for name in ("load_claim", "run_checks"):
        assert hasattr(showproof, name), (
            f"MISSING ENGINE API: showproof.{name} not found; "
            f"available: {[n for n in dir(showproof) if not n.startswith('_')]}")


def _run(claim_data, base_dir):
    """Normalize engine output to {"verdict", "checks":[{"status",...}]}."""
    _require_engine()
    claim_data = dict(claim_data)
    claim_data.setdefault("task", claim_data.get("claim", "test"))
    claim = showproof.parse_claim(claim_data)
    claim.base_dir = base_dir
    results = showproof.run_checks(claim)
    checks = []
    for r in results:
        if isinstance(r, dict):
            passed = r.get("passed", str(r.get("status", "")).upper() == "PASS")
            checks.append({"status": "PASS" if passed else "FAIL", "raw": r})
        else:
            checks.append({"status": "PASS" if r.passed else "FAIL",
                           "raw": {"evidence": getattr(r, "evidence", {}),
                                   "failures": getattr(r, "failures", [])}})
    verdict = "PASS" if checks and all(c["status"] == "PASS" for c in checks) else "FAIL"
    return {"verdict": verdict, "checks": checks}


def _status(result, idx=0):
    return result["checks"][idx]["status"]


def _tmp():
    return tempfile.mkdtemp(prefix="showproof-test-")


def _write(directory, name, content, mode="w"):
    path = os.path.join(directory, name)
    with open(path, mode) as fh:
        fh.write(content)
    return path


def _png_bytes(width, height, pixel_fn):
    """Minimal valid RGB PNG via stdlib only."""
    def chunk(tag, data):
        raw = tag + data
        return struct.pack(">I", len(data)) + raw + struct.pack(">I", zlib.crc32(raw))
    rows = b""
    for y in range(height):
        rows += b"\x00" + b"".join(bytes(pixel_fn(x, y)) for x in range(width))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


# ---------------------------------------------------------------- claim loading

def test_load_claim_json():
    _require_engine()
    d = _tmp()
    path = _write(d, "claim.json", json.dumps({
        "claim": "built the thing",
        "checks": [{"type": "file", "path": "out.txt"}]}))
    claim = showproof.load_claim(path)
    assert claim.claim == "built the thing"
    assert claim.checks[0]["type"] == "file"
    assert claim.base_dir == os.path.abspath(d)


def test_load_claim_yaml():
    _require_engine()
    d = _tmp()
    path = _write(d, "claim.yaml",
                  "claim: built the thing\nchecks:\n  - type: file\n    path: out.txt\n")
    try:
        claim = showproof.load_claim(path)
    except Exception as exc:
        raise AssertionError(f"YAML claim loading failed (SPEC: claim.json|yaml): {exc}")
    assert claim.checks[0]["type"] == "file"


def test_load_claim_missing_file_errors():
    _require_engine()
    try:
        showproof.load_claim("/nonexistent/claim.json")
    except Exception:
        return
    raise AssertionError("load_claim on missing file must raise, not return")


# ---------------------------------------------------------------- file checks

def test_file_check_pass_records_sha256():
    d = _tmp()
    _write(d, "out.txt", "hello showproof, this is real output\n")
    result = _run({"claim": "x", "checks": [
        {"type": "file", "path": "out.txt", "min_bytes": 10,
         "contains": "real output"}]}, d)
    assert result["verdict"] == "PASS" and _status(result) == "PASS"
    blob = json.dumps(result, default=str)
    digest = hashlib.sha256(b"hello showproof, this is real output\n").hexdigest()
    assert digest in blob, "SPEC: file check records sha256 in evidence"


def test_file_check_missing_fails():
    d = _tmp()
    result = _run({"claim": "x", "checks": [{"type": "file", "path": "nope.txt"}]}, d)
    assert result["verdict"] == "FAIL" and _status(result) == "FAIL"


def test_file_check_too_small_and_wrong_content_fail():
    d = _tmp()
    _write(d, "out.txt", "tiny")
    for check in ({"type": "file", "path": "out.txt", "min_bytes": 1000},
                  {"type": "file", "path": "out.txt", "contains": "not in there"}):
        result = _run({"claim": "x", "checks": [check]}, d)
        assert result["verdict"] == "FAIL", check


# ---------------------------------------------------------------- command checks

def test_command_check_pass():
    d = _tmp()
    result = _run({"claim": "x", "checks": [
        {"type": "command",
         "command": [sys.executable, "-c", "print('all green')"],
         "stdout_contains": "all green"}]}, d)
    assert result["verdict"] == "PASS"


def test_command_check_nonzero_exit_fails():
    d = _tmp()
    result = _run({"claim": "x", "checks": [
        {"type": "command",
         "command": [sys.executable, "-c", "import sys; sys.exit(3)"]}]}, d)
    assert result["verdict"] == "FAIL"


def test_command_check_wrong_stdout_fails():
    d = _tmp()
    result = _run({"claim": "x", "checks": [
        {"type": "command",
         "command": [sys.executable, "-c", "print('red')"],
         "stdout_contains": "green"}]}, d)
    assert result["verdict"] == "FAIL"


# ---------------------------------------------------------------- image checks

def test_image_check_pass_nonblank():
    d = _tmp()
    _write(d, "shot.png",
           _png_bytes(64, 48, lambda x, y: (x * 4 % 256, y * 5 % 256, 128)), "wb")
    result = _run({"claim": "x", "checks": [
        {"type": "image", "path": "shot.png",
         "min_width": 32, "min_height": 32}]}, d)
    assert result["verdict"] == "PASS", result


def test_image_check_blank_fails():
    d = _tmp()
    _write(d, "blank.png", _png_bytes(64, 48, lambda x, y: (255, 255, 255)), "wb")
    result = _run({"claim": "x", "checks": [{"type": "image", "path": "blank.png"}]}, d)
    assert result["verdict"] == "FAIL", "SPEC: image must not be blank (variance)"


def test_image_check_missing_and_too_small_fail():
    d = _tmp()
    _write(d, "small.png",
           _png_bytes(8, 8, lambda x, y: (x * 30 % 256, 0, y * 30 % 256)), "wb")
    for check in ({"type": "image", "path": "nope.png"},
                  {"type": "image", "path": "small.png", "min_width": 100}):
        result = _run({"claim": "x", "checks": [check]}, d)
        assert result["verdict"] == "FAIL", check


# ---------------------------------------------------------------- video checks

def _make_video(directory):
    path = os.path.join(directory, "clip.mp4")
    proc = subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
         "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=10:duration=2",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", path],
        capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stderr
    return path


def test_video_check_pass():
    d = _tmp()
    _make_video(d)
    result = _run({"claim": "x", "checks": [
        {"type": "video", "path": "clip.mp4",
         "min_duration": 1.0, "min_width": 320, "min_height": 240}]}, d)
    assert result["verdict"] == "PASS", result


def test_video_check_missing_and_not_video_fail():
    d = _tmp()
    _write(d, "fake.mp4", "this is not a video at all, just text padding......")
    for check in ({"type": "video", "path": "nope.mp4"},
                  {"type": "video", "path": "fake.mp4"}):
        result = _run({"claim": "x", "checks": [check]}, d)
        assert result["verdict"] == "FAIL", check


# ---------------------------------------------------------------- url checks

class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = b"<html>showproof proof page</html>" if self.path == "/" else b"gone"
        self.send_response(200 if self.path == "/" else 404)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def test_url_check_pass_and_404_fail():
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        ok = _run({"claim": "x", "checks": [
            {"type": "url", "url": base + "/", "expect_status": 200,
             "contains": "proof page"}]}, _tmp())
        assert ok["verdict"] == "PASS", ok
        bad = _run({"claim": "x", "checks": [
            {"type": "url", "url": base + "/missing", "expect_status": 200}]}, _tmp())
        assert bad["verdict"] == "FAIL", bad
    finally:
        server.shutdown()


# ---------------------------------------------------------------- json checks

def test_json_check_key_equals_and_contains():
    d = _tmp()
    _write(d, "data.json", json.dumps(
        {"build": {"status": "ok", "tags": ["alpha", "beta"]}, "count": 3}))
    for check in ({"type": "json", "path": "data.json",
                   "key": "build.status", "equals": "ok"},
                  {"type": "json", "path": "data.json",
                   "key": "build.tags", "contains": "beta"},
                  {"type": "json", "path": "data.json",
                   "key": "count", "equals": 3}):
        result = _run({"claim": "x", "checks": [check]}, d)
        assert result["verdict"] == "PASS", check


def test_json_check_wrong_value_and_bad_json_fail():
    d = _tmp()
    _write(d, "data.json", json.dumps({"build": {"status": "broken"}}))
    _write(d, "bad.json", "{not json")
    for check in ({"type": "json", "path": "data.json",
                   "key": "build.status", "equals": "ok"},
                  {"type": "json", "path": "data.json",
                   "key": "build.missing", "equals": "ok"},
                  {"type": "json", "path": "bad.json", "key": "x", "equals": 1}):
        result = _run({"claim": "x", "checks": [check]}, d)
        assert result["verdict"] == "FAIL", check


# ---------------------------------------------------------------- text checks

def test_text_check_contains_and_regex():
    d = _tmp()
    _write(d, "log.txt", "tests: 42 passed, 0 failed\nbuild done\n")
    for check in ({"type": "text", "path": "log.txt", "contains": "0 failed"},
                  {"type": "text", "path": "log.txt",
                   "regex": r"tests: \d+ passed"}):
        result = _run({"claim": "x", "checks": [check]}, d)
        assert result["verdict"] == "PASS", check


def test_text_check_absent_fails():
    d = _tmp()
    _write(d, "log.txt", "nothing to see here\n")
    result = _run({"claim": "x", "checks": [
        {"type": "text", "path": "log.txt", "contains": "all green"}]}, d)
    assert result["verdict"] == "FAIL"


# ---------------------------------------------------------------- verdict logic

def test_mixed_checks_verdict_fail_if_any_fail():
    d = _tmp()
    _write(d, "out.txt", "real output here")
    result = _run({"claim": "x", "checks": [
        {"type": "file", "path": "out.txt"},
        {"type": "file", "path": "missing.txt"}]}, d)
    assert result["verdict"] == "FAIL"
    assert _status(result, 0) == "PASS" and _status(result, 1) == "FAIL"


def test_unknown_check_type_fails_not_crashes():
    d = _tmp()
    try:
        result = _run({"claim": "x", "checks": [{"type": "telepathy", "path": "x"}]}, d)
    except Exception:
        return  # rejected at claim validation: also a valid no-pass
    assert result["verdict"] == "FAIL"


def test_empty_checks_never_pass():
    """No evidence = no receipt. An empty claim must not PASS."""
    try:
        result = _run({"claim": "trust me bro", "checks": []}, _tmp())
    except Exception:
        return  # ClaimError on empty checks: correct, no evidence no receipt
    assert result["verdict"] == "FAIL", result


# ---------------------------------------------------------------- CLI

def _cli(args, cwd, env_extra=None):
    env = dict(os.environ)
    src = os.path.join(os.path.dirname(__file__), "..", "src")
    env["PYTHONPATH"] = os.path.abspath(src)
    if env_extra:
        env.update(env_extra)
    # Prefer `python -m showproof`; fall back to showproof.cli until
    # __main__.py lands (gap flagged in test report 2026-12-14).
    module = "showproof" if os.path.exists(
        os.path.join(src, "showproof", "__main__.py")) else "showproof.cli"
    return subprocess.run([sys.executable, "-m", module] + args,
                          capture_output=True, text=True, cwd=cwd, env=env,
                          timeout=120)


def test_cli_check_exit_codes():
    _require_engine()
    d = _tmp()
    _write(d, "out.txt", "real output here, long enough")
    good = _write(d, "good.json", json.dumps({"claim": "x", "checks": [
        {"type": "file", "path": "out.txt", "min_bytes": 5}]}))
    bad = _write(d, "bad.json", json.dumps({"claim": "x", "checks": [
        {"type": "file", "path": "missing.txt"}]}))
    proc = _cli(["check", good], d)
    assert proc.returncode == 0, f"PASS claim must exit 0: {proc.stdout} {proc.stderr}"
    proc = _cli(["check", bad], d)
    assert proc.returncode == 1, f"FAIL claim must exit 1: {proc.stdout} {proc.stderr}"


def test_cli_writes_evidence_bundle():
    _require_engine()
    d = _tmp()
    _write(d, "shot.png",
           _png_bytes(64, 48, lambda x, y: (x * 4 % 256, y * 5 % 256, 128)), "wb")
    claim = _write(d, "claim.json", json.dumps({"claim": "x", "checks": [
        {"type": "image", "path": "shot.png"}]}))
    bundle = os.path.join(d, "evidence")
    proc = _cli(["check", claim, "--bundle", bundle], d)
    assert proc.returncode == 0, proc.stderr
    files = os.listdir(bundle) if os.path.isdir(bundle) else []
    assert any(f.endswith(".html") for f in files), f"bundle needs HTML: {files}"
    assert any(f.endswith(".json") for f in files), f"bundle needs JSON: {files}"


# ------------------------------------------------------------- video-score

def _video_score_claim(min_score=85):
    return {"claim": "short is post-ready", "checks": [
        {"type": "video-score", "path": "short.mp4",
         "min_score": min_score, "captions_burned": True}]}


def test_video_score_pass_and_fail_with_mock():
    from unittest import mock
    from showproof import checks as checks_mod
    from showproof import checks_video
    d = _tmp()
    _write(d, "short.mp4", b"\x00" * 2048, "wb")
    good = {"score": 93, "grade": "post-ready", "via": "import",
            "checks": [{"name": "loudness", "status": "pass",
                        "detail": "-14 LUFS"}]}
    with mock.patch.object(checks_video, "_slopgone_score",
                           return_value=good) as mocked:
        result = _run(_video_score_claim(85), d)
    assert result["verdict"] == "PASS", result
    evidence = result["checks"][0]["raw"]["evidence"]
    assert evidence["score"] == 93 and evidence["checks"], evidence
    assert mocked.call_args.kwargs["captions_burned"] is True
    bad = {"score": 40, "grade": "slop", "via": "cli",
           "checks": [{"name": "dead-air", "status": "fail",
                       "detail": "50% silence"}]}
    with mock.patch.object(checks_video, "_slopgone_score", return_value=bad):
        result = _run(_video_score_claim(85), d)
    assert result["verdict"] == "FAIL", result
    failures = result["checks"][0]["raw"]["failures"]
    assert "40/100" in failures[0] and "dead-air" in failures[0], failures


def test_video_score_missing_slopgone_fails_never_passes():
    from unittest import mock
    from showproof import checks as checks_mod
    from showproof import checks_video
    d = _tmp()
    _write(d, "short.mp4", b"\x00" * 2048, "wb")
    with mock.patch.object(
            checks_video, "_slopgone_score",
            side_effect=checks_mod._SlopgoneMissing(
                "slopgone is not installed; pip install slopgone")):
        result = _run(_video_score_claim(0), d)  # even min_score 0
    assert result["verdict"] == "FAIL", result
    failures = result["checks"][0]["raw"]["failures"]
    assert "not installed" in failures[0], failures


def test_video_score_schema_requires_min_score_in_range():
    _require_engine()
    for bad_check in ({"type": "video-score", "path": "x.mp4"},
                      {"type": "video-score", "path": "x.mp4",
                       "min_score": 101},
                      {"type": "video-score", "path": "x.mp4",
                       "min_score": "high"}):
        try:
            showproof.parse_claim({"task": "x", "checks": [bad_check]})
        except Exception:
            continue
        raise AssertionError(f"bad video-score claim accepted: {bad_check}")


def test_video_score_real_slopgone_if_available():
    """Real integration: only when slopgone is importable or on PATH."""
    import importlib.util
    import shutil as _shutil
    if importlib.util.find_spec("slopgone") is None \
            and not _shutil.which("slopgone"):
        return  # covered by mock tests; missing case tested above
    if not _shutil.which("ffmpeg"):
        return
    d = _tmp()
    video = os.path.join(d, "short.mp4")
    proc = subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi",
         "-i", "testsrc2=size=720x1280:rate=30:duration=3",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
         "-shortest", video],
        capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stderr
    result = _run({"claim": "x", "checks": [
        {"type": "video-score", "path": "short.mp4", "min_score": 0}]}, d)
    evidence = result["checks"][0]["raw"]["evidence"]
    assert isinstance(evidence.get("score"), (int, float)), evidence
    assert evidence.get("checks"), evidence
    assert result["verdict"] == "PASS", result


# ---------------------------------------------------------------- freshness

def test_stale_file_evidence_fails_and_fresh_passes():
    import time as _time
    d = _tmp()
    stale = _write(d, "stale.txt", "old output, long enough")
    old = _time.time() - 7200
    os.utime(stale, (old, old))
    _write(d, "fresh.txt", "new output, long enough")
    result = _run({"claim": "x", "checks": [
        {"type": "file", "path": "stale.txt", "max_age_seconds": 3600}]}, d)
    assert result["verdict"] == "FAIL", result
    blob = json.dumps(result, default=str)
    assert "stale" in blob and "age_seconds" in blob
    result = _run({"claim": "x", "checks": [
        {"type": "file", "path": "fresh.txt", "max_age_seconds": 3600}]}, d)
    assert result["verdict"] == "PASS", result


def test_top_level_max_age_and_per_check_override():
    import time as _time
    d = _tmp()
    stale = _write(d, "stale.txt", "old output, long enough")
    old = _time.time() - 7200
    os.utime(stale, (old, old))
    # Top-level limit applies to file checks.
    result = _run({"claim": "x", "max_age_seconds": 3600, "checks": [
        {"type": "file", "path": "stale.txt"}]}, d)
    assert result["verdict"] == "FAIL", result
    # Per-check limit overrides the top-level one.
    result = _run({"claim": "x", "max_age_seconds": 3600, "checks": [
        {"type": "file", "path": "stale.txt",
         "max_age_seconds": 86400}]}, d)
    assert result["verdict"] == "PASS", result
    # No limit anywhere: old evidence still passes (opt-in feature).
    result = _run({"claim": "x", "checks": [
        {"type": "file", "path": "stale.txt"}]}, d)
    assert result["verdict"] == "PASS", result


def test_stale_image_evidence_fails():
    import time as _time
    d = _tmp()
    shot = _write(d, "shot.png",
                  _png_bytes(64, 48, lambda x, y: (x * 4 % 256, y * 5 % 256, 128)),
                  "wb")
    old = _time.time() - 7200
    os.utime(shot, (old, old))
    result = _run({"claim": "x", "checks": [
        {"type": "image", "path": "shot.png", "max_age_seconds": 60}]}, d)
    assert result["verdict"] == "FAIL", result
    assert "stale" in json.dumps(result, default=str)


def test_bad_max_age_rejected():
    _require_engine()
    for bad in (-1, "soon", True):
        try:
            showproof.parse_claim({"claim": "x", "max_age_seconds": bad,
                                   "checks": [{"type": "file",
                                               "path": "a.txt"}]})
        except Exception:
            pass
        else:
            raise AssertionError(f"max_age_seconds={bad!r} must be rejected")


def test_bundle_receipt_has_checked_at_and_claim_hash():
    _require_engine()
    d = _tmp()
    _write(d, "out.txt", "real output here, long enough")
    claim = _write(d, "claim.json", json.dumps({"claim": "x", "checks": [
        {"type": "file", "path": "out.txt", "min_bytes": 5,
         "max_age_seconds": 3600}]}))
    bundle = os.path.join(d, "evidence")
    proc = _cli(["check", claim, "--bundle", bundle, "--json"], d)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    receipt = json.load(open(os.path.join(bundle, "receipt.json")))
    assert receipt["checked_at"].endswith("Z"), receipt
    assert len(receipt["claim_hash"]) == 64, receipt
    int(receipt["claim_hash"], 16)  # hex
    assert json.loads(proc.stdout)["claim_hash"] == receipt["claim_hash"]


def test_cli_max_age_flag_fails_stale():
    import time as _time
    d = _tmp()
    stale = _write(d, "stale.txt", "old output, long enough")
    old = _time.time() - 7200
    os.utime(stale, (old, old))
    claim = _write(d, "claim.json", json.dumps({"claim": "x", "checks": [
        {"type": "file", "path": "stale.txt"}]}))
    proc = _cli(["check", claim, "--max-age-seconds", "3600"], d)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "stale" in proc.stdout.lower(), proc.stdout


def test_junit_xml_pass_and_fail():
    import xml.etree.ElementTree as ET
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
    from showproof.report import junit_xml
    claim = {"task": "t <&> | pipe"}
    results = [
        {"type": "file", "name": "a.txt", "status": "pass", "detail": "ok", "evidence": {"bytes": 3}},
        {"type": "command", "name": "pytest", "status": "fail", "detail": "exit 1", "evidence": None},
        {"type": "url", "name": "home", "status": "error", "detail": "boom", "evidence": None},
    ]
    root = ET.fromstring(junit_xml(claim, results))
    assert root.tag == "testsuite" and root.get("tests") == "3"
    assert root.get("failures") == "1" and root.get("errors") == "1"
    cases = root.findall("testcase")
    assert cases[1].find("failure") is not None
    assert cases[2].find("error") is not None
    empty = ET.fromstring(junit_xml(claim, []))
    assert empty.get("failures") == "1"  # no checks never passes


def test_github_summary_md_table():
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
    from showproof.report import github_summary_md
    md = github_summary_md({"task": "ship | it"}, [
        {"type": "file", "name": "a|b", "status": "fail", "detail": "missing\nfile"}])
    assert "showproof: FAIL" in md and "| Check | Type | Result | Detail |" in md
    assert "a\\|b" in md and "missing file" in md


def test_cli_junit_and_github_summary():
    d = _tmp()
    _write(d, "out.txt", "hello proof")
    claim = _write(d, "claim.json", json.dumps({"task": "x", "checks": [
        {"type": "file", "path": "out.txt", "contains": "proof"},
        {"type": "file", "path": "missing.txt"}]}))
    junit = os.path.join(d, "reports", "junit.xml")
    summary = os.path.join(d, "summary.md")
    # Must go through _cli: it sets PYTHONPATH=src. A bare subprocess
    # here dies with "No module named showproof" (exit 1, same as a
    # FAIL verdict) in any env where showproof isn't pip-installed,
    # so junit.xml was never written on clean checkouts.
    proc = _cli(["check", claim, "--junit", junit, "--github-summary"], d,
                env_extra={"GITHUB_STEP_SUMMARY": summary})
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "Verdict: FAIL" in proc.stdout, proc.stdout + proc.stderr
    assert os.path.isfile(junit), proc.stdout + proc.stderr
    import xml.etree.ElementTree as ET
    root = ET.parse(junit).getroot()
    assert root.get("tests") == "2" and root.get("failures") == "1"
    md = open(summary).read()
    assert "showproof: FAIL" in md and "missing.txt" in md


def _git_repo(directory):
    """Temp git repo on branch main with one commit; returns HEAD sha."""
    def git(*args):
        proc = subprocess.run(["git", "-C", directory, *args],
                              capture_output=True, text=True)
        assert proc.returncode == 0, proc.stderr
        return proc.stdout.strip()
    git("init", "-q", "-b", "main")
    git("config", "user.email", "test@showproof.local")
    git("config", "user.name", "showproof test")
    _write(directory, "app.py", "print('hello')\n")
    git("add", "app.py")
    git("commit", "-q", "-m", "initial")
    return git("rev-parse", "HEAD")


def test_git_check_clean_branch_contains_commit_pass():
    d = _tmp()
    head = _git_repo(d)
    result = _run({"checks": [
        {"type": "git", "path": ".", "clean": True, "branch": "main",
         "contains_commit": head, "changed_files_max": 0}]}, d)
    assert _status(result) == "PASS", result
    ev = result["checks"][0]["raw"]["evidence"]
    assert ev["head_sha"] == head and ev["branch"] == "main", ev
    assert ev["status_porcelain"] == [] and ev["clean"] is True, ev
    assert ev["contains_commit_in_head"] is True, ev


def test_git_check_dirty_and_wrong_branch_fail():
    d = _tmp()
    _git_repo(d)
    _write(d, "app.py", "print('changed')\n")
    _write(d, "untracked.txt", "new\n")
    result = _run({"checks": [
        {"type": "git", "path": ".", "clean": True, "branch": "release",
         "changed_files_max": 1}]}, d)
    assert _status(result) == "FAIL", result
    ev = result["checks"][0]["raw"]["evidence"]
    assert ev["changed_files"] == 2 and ev["clean"] is False, ev
    assert len(ev["status_porcelain"]) == 2, ev
    failures = " ".join(result["checks"][0]["raw"]["failures"])
    assert "not clean" in failures and "branch is main" in failures, failures
    assert "changed_files_max" in failures, failures


def test_git_check_contains_commit_missing_or_not_ancestor_fails():
    d = _tmp()
    _git_repo(d)
    result = _run({"checks": [
        {"type": "git", "path": ".",
         "contains_commit": "deadbeefdeadbeefdeadbeefdeadbeefdeadbeef"}]}, d)
    assert _status(result) == "FAIL", result
    failures = " ".join(result["checks"][0]["raw"]["failures"])
    assert "not a commit" in failures, failures


def test_git_check_outside_repo_fails_loud():
    # Not _tmp() (loop242): with TMPDIR inside a repo, mkdtemp
    # lands inside one and this judged that repo's dirty tree.
    # make_non_repo_dir guarantees a dir with no .git ancestor
    # (GIT_CEILING cannot: the product scrubs ambient GIT_*).
    # Imported here so the plain runner needs no pytest.
    import shutil
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from conftest import make_non_repo_dir
    d = str(make_non_repo_dir())
    try:
        result = _run({"checks": [{"type": "git", "path": ".",
                                   "clean": True}]}, d)
        assert _status(result) == "FAIL", result
        failures = " ".join(result["checks"][0]["raw"]["failures"])
        assert "not a git repository" in failures, failures
        result = _run({"checks": [{"type": "git", "path": "nope/"}]},
                      d)
        assert _status(result) == "FAIL", result
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_git_check_claim_file_itself_does_not_dirty_tree():
    # Claim written inside the repo (untracked) must not break clean:true;
    # showproof's own artifacts are excluded, real changes still fail.
    d = _tmp()
    _git_repo(d)
    claim = _write(d, "claim.json", json.dumps({"claim": "x", "checks": [
        {"type": "git", "path": ".", "clean": True, "branch": "main"}]}))
    proc = _cli(["check", claim], d)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    _write(d, "app.py", "print('changed')\n")
    proc = _cli(["check", claim], d)
    assert proc.returncode == 1, proc.stdout + proc.stderr


def test_git_check_schema_rejects_bad_fields():
    _require_engine()
    for bad in ({"type": "git", "path": ".", "clean": "yes"},
                {"type": "git", "path": ".", "changed_files_max": -1},
                {"type": "git", "path": ".", "branch": ""},
                {"type": "git", "path": ".", "clena": True},
                {"type": "git"}):
        try:
            showproof.parse_claim({"checks": [bad]})
        except Exception:
            continue
        raise AssertionError(f"bad git check accepted: {bad}")



# ---------------------------------------------------------------- diff/audio

def _ffmpeg_or_skip():
    import shutil
    return shutil.which("ffmpeg") and shutil.which("ffprobe")


def test_diff_identical_passes_changed_fails_max():
    _require_engine()
    if not _ffmpeg_or_skip():
        return
    d = _tmp()
    _write(d, "before.png", _png_bytes(64, 64, lambda x, y: (x * 4, y * 4, 128)), "wb")
    _write(d, "same.png", _png_bytes(64, 64, lambda x, y: (x * 4, y * 4, 128)), "wb")
    _write(d, "changed.png", _png_bytes(64, 64, lambda x, y: (255 - x * 4, 0, 0)), "wb")
    ok = _run({"claim": "x", "checks": [
        {"type": "diff", "before": "before.png", "after": "same.png",
         "max_mean_diff": 2.0}]}, d)
    assert ok["verdict"] == "PASS", ok
    assert ok["checks"][0]["raw"]["evidence"]["mean_diff"] == 0.0, ok
    bad = _run({"claim": "x", "checks": [
        {"type": "diff", "before": "before.png", "after": "changed.png",
         "max_mean_diff": 2.0}]}, d)
    assert bad["verdict"] == "FAIL", bad
    assert "differ too much" in json.dumps(bad), bad


def test_diff_min_mean_diff_proves_change():
    _require_engine()
    if not _ffmpeg_or_skip():
        return
    d = _tmp()
    _write(d, "before.png", _png_bytes(64, 64, lambda x, y: (x * 4, y * 4, 128)), "wb")
    _write(d, "same.png", _png_bytes(64, 64, lambda x, y: (x * 4, y * 4, 128)), "wb")
    _write(d, "changed.png", _png_bytes(64, 64, lambda x, y: (255 - x * 4, 0, 0)), "wb")
    changed = _run({"claim": "x", "checks": [
        {"type": "diff", "before": "before.png", "after": "changed.png",
         "min_mean_diff": 5, "max_mean_diff": 255}]}, d)
    assert changed["verdict"] == "PASS", changed
    unchanged = _run({"claim": "x", "checks": [
        {"type": "diff", "before": "before.png", "after": "same.png",
         "min_mean_diff": 5, "max_mean_diff": 255}]}, d)
    assert unchanged["verdict"] == "FAIL", unchanged
    missing = _run({"claim": "x", "checks": [
        {"type": "diff", "before": "before.png", "after": "nope.png"}]}, d)
    assert missing["verdict"] == "FAIL", missing


def _make_audio(directory, name, source, seconds=2):
    path = os.path.join(directory, name)
    proc = subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", source,
         "-t", str(seconds), path], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    return path


def test_audio_tone_passes_silent_fails():
    _require_engine()
    if not _ffmpeg_or_skip():
        return
    d = _tmp()
    _make_audio(d, "tone.wav", "sine=frequency=440:sample_rate=48000")
    _make_audio(d, "silent.wav", "anullsrc=r=48000:cl=stereo")
    ok = _run({"claim": "x", "checks": [
        {"type": "audio", "path": "tone.wav", "min_duration": 1.5,
         "not_silent": True}]}, d)
    assert ok["verdict"] == "PASS", ok
    ev = ok["checks"][0]["raw"]["evidence"]
    assert ev["silent"] is False and ev["integrated_lufs"] is not None, ev
    bad = _run({"claim": "x", "checks": [
        {"type": "audio", "path": "silent.wav", "min_duration": 1.5,
         "not_silent": True}]}, d)
    assert bad["verdict"] == "FAIL", bad
    assert "silent" in json.dumps(bad), bad
    assert bad["checks"][0]["raw"]["evidence"]["silent"] is True, bad
    json.dumps(bad)  # evidence must stay JSON-serializable (-inf handled)


def test_audio_lufs_bounds_and_missing():
    _require_engine()
    if not _ffmpeg_or_skip():
        return
    d = _tmp()
    _make_audio(d, "tone.wav", "sine=frequency=440:sample_rate=48000")
    too_quiet = _run({"claim": "x", "checks": [
        {"type": "audio", "path": "tone.wav", "min_lufs": -14}]}, d)
    assert too_quiet["verdict"] == "FAIL", too_quiet
    in_range = _run({"claim": "x", "checks": [
        {"type": "audio", "path": "tone.wav",
         "min_lufs": -60, "max_lufs": -10}]}, d)
    assert in_range["verdict"] == "PASS", in_range
    missing = _run({"claim": "x", "checks": [
        {"type": "audio", "path": "nope.wav"}]}, d)
    assert missing["verdict"] == "FAIL", missing
    short = _run({"claim": "x", "checks": [
        {"type": "audio", "path": "tone.wav", "min_duration": 10}]}, d)
    assert short["verdict"] == "FAIL", short


def test_diff_audio_schema_rejects_bad_fields():
    _require_engine()
    for check in (
        {"type": "diff", "before": "a.png"},                      # no after
        {"type": "diff", "before": "a.png", "after": "b.png",
         "max_mean_diff": 999},
        {"type": "diff", "before": "a.png", "after": "b.png",
         "min_mean_diff": 10, "max_mean_diff": 2},
        {"type": "audio", "path": "a.wav", "min_lufs": -10,
         "max_lufs": -20},
        {"type": "audio", "path": "a.wav", "not_silent": "yes"},
        {"type": "audio", "path": "a.wav", "bogus_field": 1},
    ):
        try:
            showproof.parse_claim({"claim": "x", "checks": [check]})
        except Exception:
            pass
        else:
            raise AssertionError(f"bad check must be rejected: {check}")


def test_templates_validate_and_fail_untouched():
    from showproof.claim import parse_claim
    from showproof.templates import TEMPLATE_NAMES, get_template
    assert TEMPLATE_NAMES == ("code", "video", "web", "api",
                              "document", "data")
    for name in TEMPLATE_NAMES:
        claim = parse_claim(get_template(name), source=name)  # schema-valid
        assert len(claim.checks) >= 4, name
        assert claim.max_age_seconds == 3600, name  # freshness gate
        blob = json.dumps(get_template(name))
        assert "REPLACE_ME" in blob, name  # cannot pass untouched


def test_template_unknown_name_errors():
    from showproof.templates import get_template
    try:
        get_template("nope")
    except ValueError as exc:
        assert "code" in str(exc)
    else:
        raise AssertionError("unknown template must raise")


def test_cli_init_template_writes_valid_claim():
    from showproof.claim import load_claim
    d = _tmp()
    for name in ("code", "video", "web", "api", "document", "data"):
        path = os.path.join(d, f"{name}.claim.json")
        proc = _cli(["init", path, "--template", name], d)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        claim = load_claim(path)
        assert len(claim.checks) >= 4
        # Untouched template must FAIL the gate, never pass.
        proc = _cli(["check", path], d)
        assert proc.returncode == 1, (name, proc.stdout)


# ---------------------------------------------------------------- badge + history

def _badge_claim(d, good=True):
    _write(d, "out.txt", "real output here, long enough\n")
    return _write(d, "claim.json", json.dumps({
        "task": "badge task",
        "checks": [
            {"type": "file", "path": "out.txt", "min_bytes": 5},
            {"type": "text", "path": "out.txt",
             "contains": "real output" if good else "not there at all"},
        ]}))


def test_badge_svg_pass_and_fail():
    _require_engine()
    svg = showproof.render_badge("PASS", 3, 3)
    assert svg.startswith("<svg") and "PASS 3/3" in svg, svg
    assert "#1a7f37" in svg and "showproof" in svg
    svg = showproof.render_badge("FAIL", 1, 3)
    assert "FAIL 1/3" in svg and "#d1242f" in svg
    assert "33%" in svg  # score in title/aria
    # label is escaped, never raw markup
    svg = showproof.render_badge("PASS", 1, 1, label="<script>")
    assert "<script>" not in svg and "&lt;script&gt;" in svg


def test_cli_badge_writes_svg_and_exit_codes():
    d = _tmp()
    claim = _badge_claim(d, good=True)
    out = os.path.join(d, ".showproof", "badge.svg")
    proc = _cli(["badge", claim, "-o", out], d)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    svg = open(out).read()
    assert "PASS 2/2" in svg, svg
    assert "![showproof]" in proc.stdout, proc.stdout

    claim = _badge_claim(d, good=False)
    proc = _cli(["badge", claim, "-o", out], d)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "FAIL 1/2" in open(out).read()
    proc = _cli(["badge", claim, "-o", out, "--exit-zero"], d)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    # stdout mode emits the SVG itself
    proc = _cli(["badge", claim], d)
    assert proc.returncode == 1 and proc.stdout.startswith("<svg"), proc.stdout


def test_history_appended_on_check_and_log():
    d = _tmp()
    claim = _badge_claim(d, good=True)
    proc = _cli(["check", claim], d)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    hist = os.path.join(d, ".showproof", "history.jsonl")
    entries = [json.loads(line) for line in open(hist) if line.strip()]
    assert len(entries) == 1, entries
    entry = entries[0]
    assert entry["verdict"] == "PASS" and entry["passed"] == 2
    assert entry["total"] == 2 and entry["score_percent"] == 100
    assert entry["task"] == "badge task" and len(entry["claim_hash"]) == 64
    assert entry["checked_at"].endswith("Z")
    assert [c["status"] for c in entry["checks"]] == ["pass", "pass"]

    _badge_claim(d, good=False)
    assert _cli(["check", claim], d).returncode == 1
    proc = _cli(["log"], d)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    lines = [l for l in proc.stdout.splitlines() if "badge task" in l]
    assert len(lines) == 2, proc.stdout
    assert "FAIL" in lines[0] and "PASS" in lines[1], proc.stdout  # newest first
    proc = _cli(["log", "-n", "1", "--json"], d)
    logged = json.loads(proc.stdout)
    assert len(logged) == 1 and logged[0]["verdict"] == "FAIL", logged


def test_history_opt_out():
    d = _tmp()
    claim = _badge_claim(d, good=True)
    proc = _cli(["check", claim, "--no-history"], d)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert not os.path.exists(os.path.join(d, ".showproof", "history.jsonl"))
    proc = _cli(["log"], d)
    assert proc.returncode == 0 and "No showproof history" in proc.stdout


def test_history_badge_and_verify_dir_record():
    d = _tmp()
    claim = _badge_claim(d, good=True)
    proc = _cli(["badge", claim, "-o", os.path.join(d, "badge.svg")], d)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    proc = _cli(["verify-dir", d], d)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    entries = [json.loads(line) for line in
               open(os.path.join(d, ".showproof", "history.jsonl"))]
    assert [e["source"] for e in entries] == ["badge", "verify-dir"], entries


def test_history_corrupt_lines_skipped():
    _require_engine()
    d = _tmp()
    hist = _write(d, "history.jsonl",
                  'not json\n{"verdict": "PASS", "task": "ok"}\n\n')
    entries = showproof.read_history(path=hist)
    assert len(entries) == 1 and entries[0]["task"] == "ok", entries
    assert showproof.read_history(path=os.path.join(d, "missing.jsonl")) == []




# ------------------------------------------------- bundle polish + markdown

def test_bundle_html_banner_cards_and_embedded_images():
    from showproof.report import write_bundle
    d = _tmp()
    shot = _write(d, "shot.png",
                  _png_bytes(64, 48, lambda x, y: (x * 4 % 256, y * 5 % 256, 128)),
                  "wb")
    sheet = _write(d, "final-contact.png",
                   _png_bytes(64, 48, lambda x, y: (y * 5 % 256, 128, x * 4 % 256)),
                   "wb")
    bundle = os.path.join(d, "evidence")
    summary = write_bundle(
        {"task": "ship <b>it</b> & prove it"},
        [{"type": "image", "name": "screenshot", "status": "pass",
          "detail": "not blank", "evidence": {"path": shot, "width": 64}},
         {"type": "video", "name": "final.mp4", "status": "fail",
          "detail": "frame looks blank",
          "evidence": {"contact_sheet": {"path": sheet}}}],
        bundle)
    page = open(os.path.join(bundle, "index.html")).read()
    assert 'class="banner banner-fail"' in page and "❌ FAIL" in page
    assert 'class="card card-pass"' in page and 'class="card card-fail"' in page
    assert "pill-pass" in page and "pill-fail" in page
    assert page.count("<img ") == 2, page  # screenshot + contact sheet
    assert "Contact sheet" in page and "evidence/final-contact.png" in page
    assert "ship &lt;b&gt;it&lt;/b&gt; &amp; prove it" in page  # escaped
    assert "<b>it</b>" not in page
    assert summary["evidence_map"][sheet] == "evidence/final-contact.png"
    md = open(os.path.join(bundle, "receipt.md")).read()
    assert "showproof receipt: FAIL" in md
    assert "![Contact sheet](evidence/final-contact.png)" in md


def test_markdown_receipt_table_evidence_and_escaping():
    from showproof.report import markdown_receipt
    d = _tmp()
    shot = _write(d, "shot.png",
                  _png_bytes(64, 48, lambda x, y: (x * 4 % 256, y * 5 % 256, 128)),
                  "wb")
    md = markdown_receipt(
        {"task": "ship | it"},
        [{"type": "image", "name": "shot|png", "status": "pass",
          "detail": "ok\nreally", "evidence": {"path": shot}},
         {"type": "file", "name": "missing.txt", "status": "fail",
          "detail": "does not exist", "evidence": {}}],
        bundle_dir="evidence",
        evidence_map={shot: "evidence/shot.png"})
    assert md.startswith("## ❌ showproof receipt: FAIL (1/2 checks passed)")
    assert "**Task:** ship \\| it" in md
    assert "| shot\\|png | image | ✅ PASS | ok really |" in md
    assert "![Screenshot](evidence/evidence/shot.png)" in md
    assert "**Not done.**" in md and "claim sha256" in md


def test_cli_markdown_flag_pass_fail_and_bundle():
    d = _tmp()
    _write(d, "shot.png",
           _png_bytes(64, 48, lambda x, y: (x * 4 % 256, y * 5 % 256, 128)), "wb")
    good = _write(d, "good.claim.json", json.dumps({"task": "ship it", "checks": [
        {"type": "image", "path": "shot.png"}]}))
    bundle = os.path.join(d, "evidence")
    proc = _cli(["check", good, "--markdown", "--bundle", bundle,
                 "--no-history"], d)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert proc.stdout.startswith("## ✅ showproof receipt: PASS"), proc.stdout
    assert "Receipt for:" not in proc.stdout  # copy-paste clean
    assert "![Screenshot](" in proc.stdout and "shot.png)" in proc.stdout
    assert os.path.isfile(os.path.join(bundle, "receipt.md"))
    bad = _write(d, "bad.claim.json", json.dumps({"task": "ship it", "checks": [
        {"type": "file", "path": "missing.txt"}]}))
    proc = _cli(["check", bad, "--markdown", "--no-history"], d)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert proc.stdout.startswith("## ❌ showproof receipt: FAIL"), proc.stdout


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items())
             if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"PASS {name}")
        except AssertionError as exc:
            failed += 1
            print(f"FAIL {name}: {exc}")
        except Exception as exc:
            failed += 1
            print(f"ERROR {name}: {type(exc).__name__}: {exc}")
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    sys.exit(1 if failed else 0)
