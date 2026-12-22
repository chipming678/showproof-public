"""Loop-141 perf round 6 guards: identical-output speedups.

Profile notes (swarm-loaded VM, wall-clock noisy, so these pin
call/access counts and memory peaks, not timings). Baselines
measured before (2000-member zip / 20k-entry history / 300-file
claim shapes, scaled down here):

- Archive forbidden matching folded every member name twice per
  pattern (2000 members x 3 patterns = 16003 _archive_fold
  calls, NFC+NFKC+casefold each) and note()/note_inner() folded
  twice per member. Folded names compute once: 4003 calls.
  Member-name judging walked every character in Python, then
  split + per-segment loops; ordinary names now pass C scans.
- _bidi_visual joined+reversed the inner segment at every
  override close: 8000 nested RLOs over an 8000-char segment
  copied ~64M chars (1.0s), and one override in 2.4M chars of
  prose walked every char in Python (2.5s). Rope + slices:
  linear, each character copied once.
- History trend rescanned each entry's check list ~5x
  (_check_outcomes 100016 calls for 20k entries) and kept a
  bool per check appearance; select/read trend re-keyed the
  wanted claim and display_path()ed every entry (40000 calls
  for 20k entries). One pass, O(distinct checks) flaky state,
  per-scan claim-key cache.
- CLI output guard re-realpathed both sides of every
  output x protected pair (~5 realpaths/pair over a claim's
  whole evidence list) and re-stated for samefile. Each
  distinct path resolves once per guard invocation.
- MCP exact-secret scrub substring-searched every secret in
  every receipt string, repeats included; _scrub_secrets_obj
  re-redacted repeated strings and re-judged repeated keys.
  Per-scrub caches (exact scrubbing later moved to strength's
  variant scrubber, built once per payload; loop186 re-pinned
  the count). strength's credential
  label folding likewise caches verdicts (checks already did).
- Image colour-profile parsing read ancillary chunk payloads
  whole (a 64MiB tEXt into RAM to discard it) and hashed ICC
  profiles from one whole read; trailing-data counting read
  the whole appended rest plus a stripped copy. Streamed /
  seek-skipped now.
- PDF dictionary noise stripping walked every byte in Python
  on every object dictionary, several times per extraction.
  Ordinary runs copy as slices.
- x-user-defined charset decoding joined per byte in Python
  (~2.5s/MB); latin-1 decode + translate is the same mapping.
"""
import hashlib
import json
import os
import struct
import sys
import tracemalloc
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import (  # noqa: E402
    checks, checks_archive, cli, document, history, mcp,
    strength, visual)


def test_archive_fold_once_per_member_and_pattern(tmp_path, monkeypatch):
    archive = tmp_path / "a.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        for i in range(60):
            zf.writestr(f"dir/file{i}.txt", "x")
    calls = []
    real_fold = checks._archive_fold

    def counting(name):
        calls.append(name)
        return real_fold(name)

    # _check_archive moved to checks_archive; patch there.
    monkeypatch.setattr(checks_archive, "_archive_fold", counting)
    _evidence, failures = checks._check_archive(
        {"path": str(archive),
         "not_contains": ["*.env", "*.key", "*.pem"],
         "contains": ["dir/file7.txt"]}, str(tmp_path), None)
    assert failures == []
    # 60 duplicate-check folds + 60 folded names + 3 patterns;
    # the old shape was 2*60 + 2*60*3 + 3 = 483.
    assert len(calls) == 123


def test_archive_forbidden_and_contains_semantics(tmp_path):
    archive = tmp_path / "a.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("pkg/.ENV", "x")
        zf.writestr("pkg/readme.txt", "x")
    _ev, failures = checks._check_archive(
        {"path": str(archive), "not_contains": ["*.env"],
         "contains": ["pkg/"]}, str(tmp_path), None)
    assert len(failures) == 1 and ".ENV" in failures[0]


def test_member_name_fast_path_skips_split():
    class CountingStr(str):
        splits = 0

        def split(self, *args, **kwargs):
            CountingStr.splits += 1
            return super().split(*args, **kwargs)

    assert checks._archive_member_name(
        CountingStr("dir/sub/file.txt")) == ("dir/sub/file.txt", None)
    assert checks._archive_member_name(
        CountingStr("dir/")) == ("dir", None)
    assert CountingStr.splits == 0
    # Judged shapes keep their exact verdicts.
    cases = {
        "./x.txt": ("x.txt", None),
        "a/./b": ("a/b", None),
        "a//b": ("a/b", None),
        "../x": ("../x", "'..' traversal in member path"),
        "a/../b": ("a/../b", "'..' traversal in member path"),
        "con.txt": ("con.txt", "reserved Windows device member name"),
        "dir/COM1": ("dir/COM1", "reserved Windows device member name"),
        "com10.txt": ("com10.txt", None),
        ".env.": (".env.", "member name segment Windows extraction "
                           "rewrites (trailing dot/space or ':' stream)"),
        "ab:c": ("ab:c", "member name segment Windows extraction "
                        "rewrites (trailing dot/space or ':' stream)"),
        "/abs": ("/abs", "absolute member path"),
        "C:/abs": ("C:/abs", "absolute member path"),
        "..env": ("..env", None),
        ".": ("", None),
    }
    for raw, expected in cases.items():
        assert checks._archive_member_name(raw) == expected, raw


def test_bidi_visual_semantics_and_linear_nesting():
    cases = {
        "plain": "plain",
        "\u202eTERCES\u202c": "SECRET",
        "a\u202ebc\u202cd": "acbd",
        "\u202eab\u202ecd\u202c": "cdba",
        "\u202dab\u202c": "ab",
        "\u202eab\ncd": "ba\ncd",
        "x\u202e\u202cy": "xy",
        "\u202eab": "ba",
    }
    for raw, expected in cases.items():
        assert checks._bidi_visual(raw) == expected, repr(raw)

    class CountingStr(str):
        gets = 0

        def __getitem__(self, item):
            CountingStr.gets += 1
            return super().__getitem__(item)

    nested = CountingStr("\u202e" * 4000 + "x" * 4000 + "\u202c" * 4000)
    assert checks._bidi_visual(nested) == "x" * 4000
    # Slices of ordinary runs only; the per-char walk indexed
    # every character (12000 gets) and re-joined per close.
    assert CountingStr.gets < 100


def _entry(statuses, **over):
    entry = {"claim": "claim.json", "verdict": "PASS",
             "score_percent": 100, "passed": len(statuses),
             "total": len(statuses),
             "checked_at": "2026-12-15T00:00:00+00:00",
             "checks": [{"type": "file", "name": f"c{j}",
                         "status": status}
                        for j, status in enumerate(statuses)]}
    entry.update(over)
    return entry


def test_trend_scans_each_check_list_once(monkeypatch):
    entries = [_entry(["pass"] * 20) for _ in range(200)]
    entries.append(_entry(["fail"] + ["pass"] * 19, verdict="FAIL",
                          score_percent=95, passed=19))
    entries.append(_entry(["pass"] * 20))
    calls = []
    real = history._check_outcomes

    def counting(entry):
        calls.append(entry)
        return real(entry)

    monkeypatch.setattr(history, "_check_outcomes", counting)
    report = history.analyze_trend(entries)
    # _check_map statuses carry the outcomes; no rescan at all
    # for well-formed entries (was ~5 per entry).
    assert calls == []
    assert report["runs"] == 202
    assert report["verdicts"][-2:] == ["FAIL", "PASS"]
    assert report["scores"][-2:] == [95, 100]
    assert report["inconsistent_entries"] == 0
    assert report["fixes"] == [
        {"type": "file", "name": "c0", "from": "fail", "to": "pass"}]
    # c0 flipped pass->fail->pass: flaky, from O(1) state.
    assert report["flaky_checks"] == [
        {"type": "file", "name": "c0", "flips": 2, "runs": 202,
         "pass_rate_percent": 100}]


def test_select_and_read_trend_key_claim_once(tmp_path, monkeypatch):
    entries = [_entry(["pass"]) for _ in range(200)]
    calls = []
    real = history.display_path

    def counting(path, *args, **kwargs):
        calls.append(path)
        return real(path, *args, **kwargs)

    monkeypatch.setattr(history, "display_path", counting)
    assert len(history.select_trend_entries(entries)) == 200
    assert len(calls) == 1  # was 400: wanted + entry, per entry

    path = tmp_path / "history.jsonl"
    path.write_text("".join(json.dumps(e) + "\n" for e in entries))
    calls.clear()
    assert len(history.read_trend_entries(
        path=str(path), limit=5)) == 5
    assert len(calls) <= 2
    calls.clear()
    assert len(history.read_history(
        path=str(path), claim="claim.json")) == 200
    # One wanted key + one cached entry key (display_path is
    # also the wanted claim's own keying).
    assert len(calls) <= 2


def test_cli_guard_resolves_each_path_once(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "ev").mkdir()
    for i in range(120):
        (tmp_path / "ev" / f"f{i}.txt").write_text("x")
    claim = {"claim": "t", "checks": [
        {"type": "file", "path": f"ev/f{i}.txt"} for i in range(120)]}
    (tmp_path / "claim.json").write_text(json.dumps(claim))

    class Args:
        junit = "out.xml"
        sarif = None
        output = None
        bundle = None
        history_file = None
        no_history = True
        github_summary = False

    calls = []
    real_realpath = os.path.realpath

    def counting(path):
        calls.append(path)
        return real_realpath(path)

    monkeypatch.setattr(os.path, "realpath", counting)
    cli._assert_outputs_safe(Args(), ["claim.json"])
    # ~2 per distinct path (entry key + target), not ~5 per
    # output x protected pair (was >600 for this shape).
    assert len(calls) < 400
    # Collision verdicts unchanged.
    Args.junit = "ev/f7.txt"
    try:
        cli._assert_outputs_safe(Args(), ["claim.json"])
    except ValueError as exc:
        assert "must not overwrite" in str(exc)
    else:
        raise AssertionError("evidence collision not refused")


def test_mcp_scrub_exact_caches_repeats(monkeypatch):
    # Exact scrubbing now goes through strength's variant
    # scrubber (encoded/escaped/partial forms), built once per
    # payload; the per-string cache still means repeats of a
    # distinct string cost no re-scrub. (The old pin counted
    # substring searches from the exact-replace length
    # prefilter, which the variant scrubber replaced.)
    monkeypatch.setattr(
        mcp, "_collect_secret_values",
        lambda args: ["secret-value-123", "x" * 500])
    redact, sensitive, make, labelled = mcp._secret_scrubbers()
    built, scrubbed = [], []

    def counting_make(values):
        built.append(sorted(values))
        real_scrub = make(values)

        def counting_scrub(text):
            scrubbed.append(text)
            return real_scrub(text)

        return counting_scrub

    monkeypatch.setattr(
        mcp, "_secret_scrubbers",
        lambda: (redact, sensitive, counting_make, labelled))
    payload = {"a": ["the secret-value-123 here"] * 100,
               "b": ["short"] * 100}
    out = mcp._scrub_exact_secrets(payload, {})
    assert out == {"a": ["the *** here"] * 100, "b": ["short"] * 100}
    assert built == [["secret-value-123", "x" * 500]]
    assert sorted(scrubbed) == ["short", "the secret-value-123 here"]


def test_mcp_scrub_secrets_obj_caches_repeats(monkeypatch):
    redact_calls, sensitive_calls = [], []

    def redact(text):
        redact_calls.append(text)
        return text.replace("Bearer abc", "Bearer ***")

    def sensitive(name):
        sensitive_calls.append(name)
        return name == "api_key"

    # _secret_scrubbers returns a 4-tuple now: (redact,
    # is_sensitive, make_secret_scrubber, labelled_values);
    # _scrub_secrets_obj uses only the first two.
    monkeypatch.setattr(mcp, "_secret_scrubbers",
                        lambda: (redact, sensitive, None, None))
    payload = {"checks": [
        {"name": "Bearer abc", "api_key": "shh", "status": "pass"}
        for _ in range(100)]}
    out = mcp._scrub_secrets_obj(payload)
    assert out["checks"][0] == {
        "name": "Bearer ***", "api_key": "***", "status": "pass"}
    assert sorted(redact_calls) == ["Bearer abc", "pass"]
    assert sorted(sensitive_calls) == ["api_key", "name", "status"]


def test_sensitive_key_verdicts_cached(monkeypatch):
    calls = []
    real = strength._is_sensitive_key_uncached

    def counting(name):
        calls.append(name)
        return real(name)

    monkeypatch.setattr(strength, "_is_sensitive_key_uncached", counting)
    strength._SENSITIVE_KEY_CACHE.clear()
    for _ in range(100):
        assert strength._is_sensitive_key("api_key") is True
        assert strength._is_sensitive_key("author") is False
    assert sorted(calls) == ["api_key", "author"]
    assert strength._is_sensitive_key("p\u0430ssword") is True
    assert strength._is_sensitive_key("PWD") is False


def _png_chunk(tag, data):
    return struct.pack(">I", len(data)) + tag + data + b"\x00" * 4


def test_image_profile_and_trailing_stream(tmp_path):
    big = tmp_path / "big.png"
    big.write_bytes(
        b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", b"\x00" * 13)
        + _png_chunk(b"tEXt", b"y" * (8 << 20))
        + _png_chunk(b"gAMA", b"\x00\x01\x86\xa0")
        + _png_chunk(b"IDAT", b"z") + _png_chunk(b"IEND", b""))
    tracemalloc.start()
    try:
        signature = visual._color_profile_signature(str(big))
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert signature == (
        "png", hashlib.sha256(b"gAMA\x00\x01\x86\xa0").hexdigest())
    assert peak < 2 * 1024 * 1024  # was the 8MiB tEXt payload

    trail = tmp_path / "trail.png"
    trail.write_bytes(
        b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", b"\x00" * 13)
        + _png_chunk(b"IEND", b"") + b" " * (4 << 20) + b"hello"
        + b"\x00" * (4 << 20))
    tracemalloc.start()
    try:
        trailing = visual.trailing_data_bytes(str(trail), "png")
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert trailing == 5
    assert peak < 4 * 1024 * 1024  # was rest + stripped copy (~13MiB)


def test_strip_pdf_noise_slices_ordinary_runs():
    class CountingBytes(bytes):
        gets = 0

        def __getitem__(self, item):
            CountingBytes.gets += 1
            return super().__getitem__(item)

    data = CountingBytes(
        b"<< /Type /Page /Contents 12 0 R " + b"x" * 100000 + b" >>")
    assert document._strip_pdf_noise(data) == bytes(data)
    assert CountingBytes.gets < 20
    cases = {
        b"<< /Title (a (nested) \\) title) /Type /Page >>":
            b"<< /Title () /Type /Page >>",
        b"<< % /Type /Fake\n/Type /Page >>":
            b"<<  \n/Type /Page >>",
        b"<< /ID <0123abcd> /Type /Page >>":
            b"<< /ID <> /Type /Page >>",
        b"<< /A <unterminated": b"<< /A <>",
        b"a>b>>c<<d": b"a>b>>c<<d",
    }
    for raw, expected in cases.items():
        assert document._strip_pdf_noise(raw) == expected, raw


def test_x_user_defined_charset_mapping():
    data = bytes(range(256))
    expected = "".join(
        chr(b) if b < 0x80 else chr(0xF700 + b) for b in data)
    assert checks._decode_with_charset(data, "x-user-defined") \
        == expected
