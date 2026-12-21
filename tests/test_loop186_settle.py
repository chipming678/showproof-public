"""Loop-186 settle: stale perf/call-count pins vs current
signatures (perf r7 follow-up).

Decisions, each pin-wrong / code-right:

- mcp._secret_scrubbers() grew from a 2-tuple to a 4-tuple
  (redact, is_sensitive, make_secret_scrubber,
  labelled_secret_values) when exact scrubbing moved to
  strength's variant scrubber. loop141's monkeypatch returned
  2 values and its substring-search count pinned the old
  exact-replace length prefilter. Both re-pinned in place;
  the arity/shape contract is pinned here so the next growth
  fails loudly in one place.
- report.summarize()/write_bundle() gained min_strength (the
  operator strength gate). loop101's counting wrapper rejected
  the kwarg. Wrapper updated in place; forwarding + gate
  landing in the bundle summary pinned here.
- Identity-cache count pins (loop101 text/document/image,
  loop6 decode/probe/score/taste/loudness) asserted the first
  repeat of a just-written tmp file hits. Cache keys carry
  ctime (deliberate: same-size swap + restored mtime must not
  serve a stale verdict), and ctime bumps once shortly after
  a fresh write on overlay/btrfs, so the first repeat can
  miss exactly once. Pins now settle before counting; intent
  (repeats hit, changed file rescans) unchanged. The ctime
  behaviour itself is pinned here so a future key change
  revisits those settles.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import checks, mcp, report  # noqa: E402


def test_secret_scrubbers_four_tuple_shape():
    scrubbers = mcp._secret_scrubbers()
    assert len(scrubbers) == 4
    redact, is_sensitive, make_scrubber, labelled = scrubbers
    assert callable(redact) and callable(is_sensitive)
    # Package mode loads strength, so both variant slots fill;
    # the standalone fallback leaves them None (exact-replace
    # path). Either both or neither, never one.
    assert (make_scrubber is None) == (labelled is None)
    if make_scrubber is not None:
        assert callable(make_scrubber) and callable(labelled)
    # Loaded once per process: same tuple object every call.
    assert mcp._secret_scrubbers() is scrubbers


def test_write_bundle_forwards_min_strength_once(tmp_path, monkeypatch):
    calls = []
    real = report.summarize

    def counting(claim, results, min_strength=None):
        calls.append(min_strength)
        return real(claim, results, min_strength=min_strength)

    monkeypatch.setattr(report, "summarize", counting)
    claim = {"task": "loop186 bundle",
             "checks": [{"type": "file", "path": "x.txt"}]}
    results = [{"status": "pass", "name": "x exists", "type": "file",
                "detail": "ok", "evidence": {}}]
    summary = report.write_bundle(
        claim, results, str(tmp_path / "b"), min_strength=42)
    assert calls == [42]
    assert summary["strength_gate"]["min_strength"] == 42
    assert summary["verdict"] == (
        "PASS" if summary["strength_gate"]["passed"] else "FAIL")


def test_file_key_carries_ctime(tmp_path):
    path = tmp_path / "note.txt"
    path.write_text("hello\n")
    # Evidence identity (_file_key, sha256/probe caches) carries
    # ctime so a same-size swap with restored mtime cannot reuse
    # a cached verdict. On overlay/btrfs mounts ctime can settle
    # lazily after a fresh write, so bracket the key with stats
    # and accept either settled value -- the pin is that ctime is
    # carried, not which tick it settled on.
    # Under shard load the lazy settle can land between the
    # bracketing stats twice; retry the bracket until the
    # metadata is stable, then pin. A key that never carries
    # the settled ctime still fails every bracket.
    for _ in range(50):
        before = os.stat(path)
        key = checks._file_key(str(path))
        st = os.stat(path)
        if key[:4] == (os.path.realpath(str(path)), st.st_ino,
                        st.st_size, st.st_mtime_ns) and \
                key[4] in (before.st_ctime_ns, st.st_ctime_ns):
            break
    else:
        raise AssertionError(
            f"file key never settled: key={key!r} "
            f"before_ctime={before.st_ctime_ns} "
            f"after_ctime={st.st_ctime_ns}")
    assert key[:4] == (os.path.realpath(str(path)), st.st_ino,
                       st.st_size, st.st_mtime_ns)
    assert key[4] in (before.st_ctime_ns, st.st_ctime_ns)
    # The changed-during-check guard deliberately drops ctime;
    # if that ever flips, the settle helpers in loop101/loop6
    # need revisiting.
    assert checks._stable_file_key(str(path)) == key[:4]
