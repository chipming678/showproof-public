"""Loop-101 perf round 5 guards: identical-output speedups.

Profile notes (swarm-loaded VM, wall-clock noisy, so these pin
call/access counts, not timings). Baselines measured before:

- _content_length (checks + MCP twin) ran 30 str.count scans of
  the whole text, one per ASCII control character, on ordinary
  prose carrying none of them. One set() pass finds the controls
  present; count runs only for those (0 count calls on prose).
- _is_null strip()ed and isascii()-scanned the whole cell before
  its five-character fast path, so a megabyte field was scanned
  twice to learn what its head already proved.
- _mask_credential_values kept iterating a huge container past
  its node budget, appending one "[truncated]" per remaining
  item: a 100k-item value masked to a 100k-item placeholder list.
  The remainder collapses into one marker now. Credential-name
  verdicts (a regex word-part walk per key occurrence) cache.
- _regex_search spawned a child and piped the whole text for
  every identical (pattern, text) repeat across checks/claims.
  Successes cache by text digest; timeouts/errors re-run.
- _text_file_format_failure re-streamed the whole file for every
  text check on one artifact. Verdicts cache per file identity.
- extract_document re-ran pdftotext/zip-XML extraction for every
  document check on one file. Successes cache per file identity
  (bounded by extracted characters, deep-copied out).
- image_metrics: frame_metrics and _frame_content_metrics each
  built a Counter over the same pixels (2 per frame), and the
  decode cache still left every repeat check recounting them.
  One shared Counter; successful metrics cache per identity.
- MCP _scrub_secrets_obj re-ran its scrubber loader per receipt
  node (222 loads for one nested payload; standalone that was a
  strength.py re-exec per node). Loaded once per process.
- report.redact_text re-sorted the copied-evidence map and
  substring-searched every source path for every receipt string
  (200 sorts for 100 checks x 50 evidence files): quadratic in
  bundle size. Items compute once per tree/bundle, and a
  slashless string only searches slashless sources.
- Bundle copy hashed evidence up to three times on the
  identical/collision paths (name digest, compare both, receipt
  digest); the shared digest is returned and reused.
- write_bundle summarized twice (index/receipt.json, then
  markdown_receipt re-summarized for receipt.md: proof strength,
  claim hash, secret scrub). One summary renders all three.
"""
import os
import subprocess
import sys
import types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import checks, checks_document, document, mcp, report, visual  # noqa: E402


class CountingStr(str):
    calls = 0

    def count(self, *args, **kwargs):
        CountingStr.calls += 1
        return super().count(*args, **kwargs)


def _settle(call, calls):
    """Call until the counting wrapper stops firing; return the
    settled count. Identity cache keys carry ctime, which bumps
    once shortly after a fresh write on overlay/btrfs (delayed
    metadata / relatime), so the first repeat of a just-written
    tmp file can miss and recount -- reproduced: exactly 2 calls
    where the pin said 1. The intent under test is repeats hit
    once identity is stable and a changed file rescans, not
    that the very first repeat hits."""
    for _ in range(20):
        before = len(calls)
        call()
        if len(calls) == before:
            return before
    raise AssertionError("cache never settled: every call recounts")


# --------------------------------------------------- content length --

def test_content_length_ordinary_prose_counts_nothing():
    CountingStr.calls = 0
    text = CountingStr("hello world\n" * 1000)
    assert checks._content_length(text) == 12000
    assert CountingStr.calls == 0


def test_content_length_controls_still_excluded():
    assert checks._content_length("a\tb\nc\x00\x01\x7fd") == 6
    assert checks._content_length("\x00" * 100 + "ab") == 2
    assert checks._content_length("") == 0


def test_mcp_content_length_matches_checks():
    samples = [
        "hello world\n" * 100,
        "a\tb\r\nc\x00\x0b\x0c\x7fd",
        "cafe\u0301 \u200b family \U0001f468\u200d\U0001f469",
        "\x1b[31mred\x1b[0m plain",
        "\U0001f1fa\U0001f1f8 flag",
        "",
    ]
    for sample in samples:
        assert mcp._content_length(sample) == \
            checks._content_length(sample), repr(sample)


# ------------------------------------------------------------ _is_null --

def test_is_null_head_fast_path_skips_strip():
    class StripCountingStr(str):
        calls = 0

        def strip(self, *args, **kwargs):
            StripCountingStr.calls += 1
            return super().strip(*args, **kwargs)

    assert checks._is_null(StripCountingStr("x" * 100000)) is False
    assert StripCountingStr.calls == 0


def test_is_null_semantics_unchanged():
    for value in (None, "", "  ", "null", "NULL", "n/a", "NaN",
                  "N\u200bULL", "\u200b\u200b", "\x1b[31m\x1b[0m"):
        assert checks._is_null(value) is True, repr(value)
    for value in (0, False, "0", "nullx", "hello", "n u l l",
                  "12345", "ab cd", "  hello world  "):
        assert checks._is_null(value) is False, repr(value)


# ------------------------------------------------- masking / credentials --

def test_mask_collapses_past_budget():
    masked = checks._mask_credential_values(list(range(100000)))
    assert len(list(masked)) <= 601  # collapsed, not rebuilt
    assert len(masked) == 100000  # previews report the true length
    assert masked[-1] == "[truncated]"
    masked_dict = checks._mask_credential_values(
        {f"k{i}": i for i in range(100000)})
    assert len(list(masked_dict)) <= 602
    assert len(masked_dict) == 100000


def test_mask_small_values_exact_and_secrets_masked():
    value = {"name": "ada", "api_token": "sekrit",
             "nested": [{"password": "hunter2"}, 3]}
    assert checks._mask_credential_values(value) == {
        "name": "ada", "api_token": "***",
        "nested": [{"password": "***"}, 3]}
    deep = current = []
    for _ in range(80):
        nxt = []
        current.append(nxt)
        current = nxt
    assert "[truncated]" in repr(checks._mask_credential_values(deep))


def test_credential_name_verdicts_cached(monkeypatch):
    from showproof import strength
    calls = []
    real = strength._is_sensitive_key

    def counting(name):
        calls.append(name)
        return real(name)

    monkeypatch.setattr(strength, "_is_sensitive_key", counting)
    name = "zzperf101_api_token"
    for _ in range(50):
        assert checks._is_credential_name(name) is True
    assert calls == [name]
    assert checks._is_credential_name("author") is False
    assert checks._is_credential_name("key") is False
    assert checks._is_credential_name(123) is False


# ------------------------------------------------------------- regex --

def _fake_proc(stdout=b"2"):
    return types.SimpleNamespace(returncode=0, stdout=stdout,
                                 stderr=b"")


def test_regex_search_identical_repeat_spawns_once(monkeypatch):
    calls = []

    def fake_run(*args, **kwargs):
        calls.append(1)
        return _fake_proc()

    monkeypatch.setattr(checks.subprocess, "run", fake_run)
    for _ in range(5):
        assert checks._regex_search("perf101needle", "a needle b") \
            == (True, True)
    assert len(calls) == 1
    # A different text is a different search.
    assert checks._regex_search("perf101needle", "other text") \
        == (True, True)
    assert len(calls) == 2


def test_regex_search_timeout_not_cached(monkeypatch):
    calls = []

    def flaky_run(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise subprocess.TimeoutExpired(cmd="x", timeout=5)
        return _fake_proc(b"0")

    monkeypatch.setattr(checks.subprocess, "run", flaky_run)
    try:
        checks._regex_search("perf101timeout", "text")
        raise AssertionError("expected TimeoutError")
    except TimeoutError:
        pass
    assert checks._regex_search("perf101timeout", "text") \
        == (False, False)
    assert len(calls) == 2


# ------------------------------------------------------ text format --

def test_text_format_verdict_cached_per_identity(tmp_path, monkeypatch):
    path = tmp_path / "note.txt"
    path.write_text("hello needle\n" * 100)
    calls = []
    real = checks._text_file_format_failure_uncached

    def counting(p):
        calls.append(p)
        return real(p)

    # _text_file_format_failure moved to checks_document; patch
    # where it looks up the uncached scan.
    monkeypatch.setattr(
        checks_document, "_text_file_format_failure_uncached",
        counting)
    settled = _settle(
        lambda: checks._text_file_format_failure(str(path)), calls)
    for _ in range(5):
        assert checks._text_file_format_failure(str(path)) is None
    assert len(calls) == settled
    # Changed identity re-scans and sees the new verdict.
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"x" * 500)
    failure = checks._text_file_format_failure(str(path))
    assert failure is not None and "PNG" in failure
    assert len(calls) > settled
    settled = _settle(
        lambda: checks._text_file_format_failure(str(path)), calls)
    assert checks._text_file_format_failure(str(path)) == failure
    assert len(calls) == settled


# --------------------------------------------------------- document --

def test_extract_document_cached_and_copied(tmp_path, monkeypatch):
    path = tmp_path / "doc.md"
    path.write_text("# hi\n" + "word " * 1000)
    calls = []
    real = document._extract_plain

    def counting(p, ext):
        calls.append(p)
        return real(p, ext)

    monkeypatch.setattr(document, "_extract_plain", counting)
    first = document.extract_document(str(path))
    first.pop("text")  # the document check pops; cache must survive
    settled = _settle(
        lambda: document.extract_document(str(path)), calls)
    for _ in range(4):
        doc = document.extract_document(str(path))
        assert "word" in doc["text"]
    assert len(calls) == settled
    path.write_text("# changed\n" + "other " * 1000)
    assert "other" in document.extract_document(str(path))["text"]
    assert len(calls) > settled


def test_extract_document_failure_not_cached(tmp_path, monkeypatch):
    path = tmp_path / "bad.md"
    path.write_text("x" * 100)
    calls = []

    def failing(p, ext):
        calls.append(p)
        raise document.DocumentError("nope")

    monkeypatch.setattr(document, "_extract_plain", failing)
    for _ in range(2):
        try:
            document.extract_document(str(path))
            raise AssertionError("expected DocumentError")
        except document.DocumentError:
            pass
    assert len(calls) == 2


# ------------------------------------------------------------ image --

def _rgba_frame():
    pixels = []
    for i in range(64):
        pixels += [i * 4 % 256, 255 - i * 3 % 256, i * 7 % 256, 255]
    return 8, 8, bytes(pixels)


def test_combined_frame_metrics_one_counter(monkeypatch):
    w, h, rgba = _rgba_frame()
    expected = visual.frame_metrics(w, h, rgba)
    (expected["channel_range"],
     expected["content_fraction"]) = \
        visual._frame_content_metrics(w, h, rgba)
    # Combined metrics also carry the test-pattern verdict,
    # computed from the same Counter (no second count): an
    # 8x8 frame is below the pattern floor, so None.
    expected["pattern_kind"] = None

    calls = []
    real_counter = visual.Counter

    class CountingCounter(real_counter):
        def __init__(self, *args, **kwargs):
            calls.append(1)
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(visual, "Counter", CountingCounter)
    assert visual._combined_frame_metrics(w, h, rgba) == expected
    assert len(calls) == 1


def test_image_metrics_cached_per_identity(tmp_path, monkeypatch):
    path = tmp_path / "frame.png"
    path.write_bytes(b"fake-png-bytes-for-identity")
    w, h, rgba = _rgba_frame()
    decode_calls = []

    def fake_decode(p, **kwargs):
        decode_calls.append(p)
        return {"frames": [(w, h, rgba)], "ok": True,
                "animated": False, "width": w, "height": h}

    monkeypatch.setattr(visual, "decode_image_frames", fake_decode)
    counter_calls = []
    real_counter = visual.Counter

    class CountingCounter(real_counter):
        def __init__(self, *args, **kwargs):
            counter_calls.append(1)
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(visual, "Counter", CountingCounter)
    first = visual.image_metrics(str(path))
    first["metrics"]["stdev"] = -1  # caller mutation must not stick
    settled = _settle(
        lambda: visual.image_metrics(str(path)), decode_calls)
    counters_settled = len(counter_calls)
    for _ in range(2):
        again = visual.image_metrics(str(path))
        assert again["metrics"]["stdev"] != -1
        assert again["frames_sampled"] == 1
    assert len(decode_calls) == settled
    # One shared Counter per actual decode, none on cache hits.
    assert len(counter_calls) == counters_settled == settled


def test_image_metrics_failure_not_cached(tmp_path, monkeypatch):
    path = tmp_path / "broken.png"
    path.write_bytes(b"broken-bytes-for-identity")
    calls = []

    def fake_decode(p, **kwargs):
        calls.append(p)
        return {"frames": [], "ok": False, "error": "corrupt"}

    monkeypatch.setattr(visual, "decode_image_frames", fake_decode)
    for _ in range(2):
        assert visual.image_metrics(str(path))["ok"] is False
    assert len(calls) == 2


# -------------------------------------------------------------- MCP --

def test_mcp_scrubbers_loaded_once(monkeypatch):
    calls = []
    real = mcp._load_secret_scrubbers

    def counting():
        calls.append(1)
        return real()

    monkeypatch.setattr(mcp, "_SECRET_SCRUBBERS", None)
    monkeypatch.setattr(mcp, "_load_secret_scrubbers", counting)
    payload = {"a": [{"b": [{"c": "Bearer abcdefgh12345678"}] * 10}] * 10}
    scrubbed = mcp._scrub_secrets_obj(payload)
    assert len(calls) == 1
    assert "abcdefgh12345678" not in repr(scrubbed)


# ----------------------------------------------------------- report --

def test_redact_paths_copied_items_once(monkeypatch):
    calls = []
    real = report._copied_items

    def counting(copied):
        calls.append(1)
        return real(copied)

    monkeypatch.setattr(report, "_copied_items", counting)
    copied = {f"/tmp/ev{i}.png": f"evidence/ev{i}.png"
              for i in range(50)}
    payload = {"checks": [{"name": f"check{i}", "detail": "ok"}
                          for i in range(100)]}
    out = report.redact_paths(payload, copied)
    assert out["checks"][0]["name"] == "check0"
    assert len(calls) == 1


def test_redact_text_copied_semantics_unchanged():
    copied = {"/tmp/a/b.png": "evidence/b.png",
              "/tmp/a": "evidence-dir",
              "plain.png": "evidence/plain.png"}
    # Longest source first: the file, not its parent dir.
    assert report.redact_text("see /tmp/a/b.png here", copied) == \
        "see evidence/b.png here"
    # Slashless source still replaces in a slashless string.
    assert report.redact_text("see plain.png here", copied) == \
        "see evidence/plain.png here"
    assert report.redact_text("nothing to do", copied) == \
        "nothing to do"


def test_bundle_copy_reuses_digest(tmp_path, monkeypatch):
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    src = src_dir / "shot.png"
    src.write_bytes(b"image-bytes" * 1000)
    bundle = tmp_path / "bundle"
    (bundle / "evidence").mkdir(parents=True)
    (bundle / "evidence" / "shot.png").write_bytes(
        b"image-bytes" * 1000)  # identical: reuse path

    calls = []
    real = report._file_digest

    def counting(p):
        calls.append(p)
        return real(p)

    monkeypatch.setattr(report, "_file_digest", counting)
    copied, hashes = report._copy_evidence(
        [{"evidence": {"path": str(src)}}], str(bundle))
    assert copied == {str(src): "evidence/shot.png"}
    assert hashes["evidence/shot.png"] == real(str(src))
    # src + dest comparison only; no third hash for the receipt.
    assert len(calls) == 2


def test_bundle_collision_hashes_src_once(tmp_path, monkeypatch):
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    src = src_dir / "shot.png"
    src.write_bytes(b"new-bytes" * 1000)
    bundle = tmp_path / "bundle"
    (bundle / "evidence").mkdir(parents=True)
    (bundle / "evidence" / "shot.png").write_bytes(b"old-bytes" * 1000)

    calls = []
    real = report._file_digest

    def counting(p):
        calls.append(p)
        return real(p)

    monkeypatch.setattr(report, "_file_digest", counting)
    copied, hashes = report._copy_evidence(
        [{"evidence": {"path": str(src)}}], str(bundle))
    rel = copied[str(src)]
    assert rel.startswith("evidence/shot-") and rel.endswith(".png")
    assert hashes[rel] == real(str(src))
    assert (bundle / rel).read_bytes() == b"new-bytes" * 1000
    # Attempt 0 compares (src+dest); the src digest from that
    # comparison names attempt 1 and the stream copy hashes what
    # it writes: src is hashed exactly once total.
    assert calls.count(str(src)) == 1


def test_write_bundle_summarizes_once(tmp_path, monkeypatch):
    calls = []
    real = report.summarize

    def counting(claim, results, min_strength=None):
        calls.append(min_strength)
        return real(claim, results, min_strength=min_strength)

    monkeypatch.setattr(report, "summarize", counting)
    claim = {"task": "perf101 bundle",
             "checks": [{"type": "file", "path": "x.txt"}]}
    results = [{"status": "pass", "name": "x exists", "type": "file",
                "detail": "ok", "evidence": {}}]
    summary = report.write_bundle(claim, results, str(tmp_path / "b"))
    assert summary["verdict"] == "PASS"
    assert calls == [None]
    assert "PASS" in (tmp_path / "b" / "receipt.md").read_text()
    assert "PASS" in (tmp_path / "b" / "receipt.json").read_text()
    assert "PASS" in (tmp_path / "b" / "index.html").read_text()
