"""Loop-60 perf round 4 guards: identical-output speedups.

Profile notes (swarm-loaded VM, wall-clock noisy, so these pin
call/access counts, not timings):

- proof_strength/lint were quadratic on the common huge-claim
  shape: the same short needle asserted on hundreds of artifacts.
  The needle registry's gram index still walked every earlier
  needle per query (the rarest gram was in all of them, each
  rejected only by the length test). A gram -> longest-needle
  index now skips the scan when no registered needle can contain
  the query. 500-check proof_strength measured ~132ms before,
  ~57ms after under load; explain ~346ms -> ~132ms.
- display_path paid getcwd + two realpaths (lstat per component)
  for every relative evidence path in every receipt, and
  _cwd_relative realpath()ed both sides even when lexical
  containment answered. Relative paths now pass through
  normalised; realpath is lazy.
- redact_text ran four regex scans over every receipt string,
  including names/statuses/hashes with no slash at all.
- safe_which re-scanned PATH (stat/access per entry) for every
  ffmpeg/ffprobe/git resolution, dozens of times per claim.
  Positive hits are cached and revalidated with one access().
- doctor imported screenshot for browser discovery, whose
  top-level urllib.request pulled http.client + ssl into every
  doctor run. Capture-only imports are deferred.
- data checks ran a regex finditer walk per cell in _is_null
  (600k cells on a 200k-row CSV); ordinary ASCII cells now settle
  with C-speed printable checks.
- _contains_failures normalized the haystack twice when both
  contains and not_contains were present (and once for a
  contains loop that never ran on not_contains-only calls).
- The streaming file search regex-stripped invisible characters
  from the whole megabyte window per chunk, ASCII included.
- `lint` scored the claim twice (lint_claim + lint_text, or
  lint_claim + the JSON payload); one pass is shared now.
- check/verify-dir with --bundle (or --junit/--sarif) parsed
  every claim twice: once for output-safety evidence collection,
  once to run it. The parsed claim is handed through now (badge
  and watch likewise); the checked claim is also then provably
  the one whose evidence paths were protected.
"""
import os
import random
import subprocess
import sys
import types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import (checks, checks_data, checks_text,  # noqa: E402
                       explain, report,
                       strength, toolpath)
from showproof.claim import parse_claim  # noqa: E402


# ------------------------------------------------ needle registry --

def _brute_points(seen, check, needle):
    """Reference registry semantics, scanned the slow way."""
    text = strength._visible_text(needle)
    base = strength._needle_points(needle)
    if not base:
        return 0.0, seen
    key = strength._artifact_key(check)
    factor = 1.0
    for seen_key, seen_text in seen:
        if seen_text == text:
            if seen_key == key:
                return 0.0, seen + [(key, text)]
            factor = 0.25
    if len(text) >= 4:  # short needles: exact-repeat suppression only
        for seen_key, seen_text in seen:
            if len(seen_text) <= len(text):
                continue
            if factor == 0.25 and seen_key != key:
                continue
            if text in seen_text:
                if seen_key == key:
                    return 0.0, seen + [(key, text)]
                factor = 0.25
    return base * factor, seen + [(key, text)]


def test_needle_registry_matches_brute_force():
    rng = random.Random(7)
    words = ["hello", "hello world", "hell", "TODO", "TODO: fix",
             "abcde", "abcdef", "xyz", "hello there world", "aaaa",
             "aaaaa", "specific phrase here", "ok", "data.csv",
             "result ok done", "hello-world", "world"]
    for _trial in range(200):
        registry = strength._NeedleRegistry()
        seen = []
        for _ in range(40):
            check = {"type": "file",
                     "path": f"f{rng.randrange(4)}.txt"}
            needle = rng.choice(words)
            got = registry.points(check, needle)
            want, seen = _brute_points(seen, check, needle)
            assert got == want, (check, needle, got, want)


def test_needle_registry_same_needle_never_scans_seen():
    class CountingList(list):
        def __init__(self):
            super().__init__()
            self.gets = 0

        def __getitem__(self, index):
            self.gets += 1
            return super().__getitem__(index)

    registry = strength._NeedleRegistry()
    registry.seen = CountingList()
    for i in range(500):
        registry.points({"type": "file", "path": f"f{i}.txt"},
                        "hello")
    # Every query after the first is an exact repeat on a new
    # artifact; no earlier needle is longer, so none can contain
    # it and the candidate scan must not touch `seen` at all.
    assert registry.seen.gets == 0


def test_needle_registry_equal_length_needles_never_scan():
    class CountingList(list):
        def __init__(self):
            super().__init__()
            self.gets = 0

        def __getitem__(self, index):
            self.gets += 1
            return super().__getitem__(index)

    registry = strength._NeedleRegistry()
    registry.seen = CountingList()
    for i in range(500):
        # Distinct equal-length needles sharing the "hell" gram.
        registry.points({"type": "file", "path": f"f{i}.txt"},
                        f"hello-{i:04d}")
    assert registry.seen.gets == 0


# --------------------------------------------------- path display --

def test_display_path_relative_skips_cwd_and_realpath(monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("relative path must not touch the fs")

    monkeypatch.setattr(os, "getcwd", boom)
    monkeypatch.setattr(os.path, "realpath", boom)
    assert report.display_path("a/b/c.txt") == "a/b/c.txt"
    assert report.display_path("./a.txt") == "a.txt"
    assert report.display_path("a/../b.txt") == "b.txt"
    assert report.display_path("..foo/bar") == "..foo/bar"
    assert report.display_path("a/") == "a"


def test_display_path_absolute_inside_cwd_skips_realpath(monkeypatch):
    cwd = os.getcwd()
    calls = []
    real_realpath = os.path.realpath

    def counting(path):
        calls.append(path)
        return real_realpath(path)

    monkeypatch.setattr(os.path, "realpath", counting)
    inside = os.path.join(cwd, "src", "x.py")
    assert report.display_path(inside) == "src/x.py"
    assert calls == []  # lexical containment answered


def test_display_path_escaping_and_outside_unchanged():
    assert report.display_path("../x.txt") == "x.txt"
    assert report.display_path("a/../../x.txt") == "x.txt"
    assert report.display_path("/etc/passwd") == "passwd"
    assert report.display_path("~/secret.txt") == "secret.txt"
    assert report.display_path("https://example.com/a") == \
        "https://example.com/a"
    assert report.display_path(".") == "."
    assert report.display_path("..") == ".."


def test_redact_text_without_slash_skips_path_work(monkeypatch):
    calls = []
    monkeypatch.setattr(
        report, "display_path",
        lambda *a, **k: calls.append(a) or "X")
    assert report.redact_text("hello world, all checks passed") == \
        "hello world, all checks passed"
    assert calls == []
    # A string that can carry a path still goes through redaction.
    assert report.redact_text("see /etc/passwd") == "see X"
    assert calls


# ------------------------------------------------------ safe_which --

def test_safe_which_caches_positive_hits(tmp_path, monkeypatch):
    tool = tmp_path / "faketool"
    tool.write_text("#!/bin/sh\n")
    tool.chmod(0o755)
    path = str(tmp_path)
    calls = []
    real_which = toolpath.shutil.which

    def counting(name, path=None):
        calls.append(name)
        return real_which(name, path=path)

    monkeypatch.setattr(toolpath.shutil, "which", counting)
    assert toolpath.safe_which("faketool", path=path) == str(tool)
    first = len(calls)
    assert first >= 1
    assert toolpath.safe_which("faketool", path=path) == str(tool)
    assert len(calls) == first  # second lookup served from cache
    # A hit that stops validating falls back to a fresh scan.
    tool.chmod(0o644)
    assert toolpath.safe_which("faketool", path=path) is None
    assert len(calls) > first


def test_safe_which_misses_are_not_cached(tmp_path):
    path = str(tmp_path)
    assert toolpath.safe_which("latertool", path=path) is None
    tool = tmp_path / "latertool"
    tool.write_text("#!/bin/sh\n")
    tool.chmod(0o755)
    # Installed mid-process (watch mode): still picked up.
    assert toolpath.safe_which("latertool", path=path) == str(tool)


# ------------------------------------------------- light-path imports --

def _modules_after(code):
    proc = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True,
        env={**os.environ,
             "PYTHONPATH": os.path.join(
                 os.path.dirname(__file__), "..", "src")})
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.strip().splitlines()[-1]


def test_screenshot_import_pulls_no_http_stack():
    out = _modules_after(
        "import sys, showproof.screenshot as s\n"
        "assert callable(s.find_chromium)\n"
        "print([m for m in ('urllib.request', 'http.client', 'ssl',"
        " 'tempfile') if m in sys.modules])")
    assert out == "[]"


def test_cli_help_imports_no_check_machinery():
    out = _modules_after(
        "import sys\n"
        "sys.argv = ['showproof', '--help']\n"
        "from showproof.cli import main\n"
        "try:\n"
        "    main()\n"
        "except SystemExit:\n"
        "    pass\n"
        "print([m for m in ('showproof.checks', 'showproof.document',"
        " 'showproof.visual', 'showproof.mcp', 'showproof.fix')"
        " if m in sys.modules])")
    assert out == "[]"


# ------------------------------------------------------------ data --

def test_is_null_ordinary_cells_skip_regex_walk(monkeypatch):
    calls = []

    class CountingPattern:
        def finditer(self, text):
            calls.append(text)
            return iter(())

    real = checks._ASCII_VISIBLE_RE
    # _is_null moved to checks_data; patch there.
    monkeypatch.setattr(checks_data, "_ASCII_VISIBLE_RE",
                        CountingPattern())
    try:
        assert checks._is_null("hello") is False
        assert checks._is_null("12345") is False
        assert checks._is_null("97") is False
        assert checks._is_null("null") is True
        assert checks._is_null("n/a") is True
        assert calls == []
    finally:
        monkeypatch.setattr(checks_data, "_ASCII_VISIBLE_RE", real)


def test_is_null_semantics_unchanged():
    for value, want in [
            ("hello", False), ("null", True), ("NULL", True),
            ("n/a", True), ("na", True), ("none", True),
            ("nil", True), ("nan", True), ("n u l l", False),
            ("12345", False), ("97", False), ("name", False),
            ("a b c d e", False), ("  null  ", True),
            ("\x01null", True), ("N\x01ULL", True), ("", True),
            (None, True), (0, False), (False, False),
            ("x" * 100, False), ("ab cd", False),
            ("null\x0301", False), ("N\u200bULL", True)]:
        assert checks._is_null(value) is want, repr(value)


# -------------------------------------------------- needle searches --

def test_contains_failures_normalizes_haystack_once(monkeypatch):
    text = "caf\u00e9 d\u00e9j\u00e0 vu, SECRET-free zone"
    calls = []
    real = checks_text._search_norm

    def counting(value):
        calls.append(value)
        return real(value)

    # _contains_failures moved to checks_text; patch where it
    # looks _search_norm up.
    monkeypatch.setattr(checks_text, "_search_norm", counting)
    failures = checks._contains_failures(
        text, {"contains": "caf\u00e9",
               "not_contains": "SECRET"}, "file")
    assert failures == ["file contains forbidden 'SECRET'"]
    assert calls.count(text) == 1
    # not_contains alone: still exactly one haystack pass.
    calls.clear()
    failures = checks._contains_failures(
        text, {"not_contains": "absent"}, "file")
    assert failures == []
    assert calls.count(text) == 1


def test_streaming_search_across_chunk_boundary(tmp_path):
    # ASCII wanted needle split across the 1MiB chunk boundary.
    path = tmp_path / "big.txt"
    path.write_bytes(b"a" * ((1 << 20) - 2) + b"NEEDLE" + b"b" * 100)
    result = checks.run_check(
        {"type": "file", "path": str(path), "contains": "NEEDLE",
         "not_contains": "absent"}, base_dir=str(tmp_path))
    assert result.passed, result.failures
    # Forbidden needle split by a zero-width char across the
    # boundary is still caught (non-ASCII window path).
    path.write_bytes(
        b"a" * ((1 << 20) - 3)
        + "SE\u200bCRET".encode("utf-8") + b"b" * 100)
    result = checks.run_check(
        {"type": "file", "path": str(path),
         "not_contains": "SECRET"}, base_dir=str(tmp_path))
    assert not result.passed


# ------------------------------------------------------------ lint --

def test_lint_scores_claim_once(monkeypatch, tmp_path, capsys):
    claim_file = tmp_path / "claim.json"
    claim_file.write_text(
        '{"task": "t", "claim": "c", "checks": ['
        '{"type": "file", "path": "a.txt", "contains": "hello"}]}')
    calls = []
    real = strength.proof_strength

    def counting(claim):
        calls.append(claim)
        return real(claim)

    monkeypatch.setattr(strength, "proof_strength", counting)
    from showproof.cli import cmd_lint
    for as_json in (False, True):
        calls.clear()
        cmd_lint(types.SimpleNamespace(
            claim=str(claim_file), json=as_json))
        assert len(calls) == 1
    capsys.readouterr()


def test_bundle_check_and_verify_dir_parse_claim_once(
        monkeypatch, tmp_path, capsys):
    import json as json_mod

    from showproof import claim as claim_mod
    from showproof.cli import main

    for i in range(3):
        (tmp_path / f"out{i}.txt").write_text("hello\n")
        (tmp_path / f"claim{i}.json").write_text(json_mod.dumps(
            {"task": "t", "claim": "c", "checks": [
                {"type": "file", "path": f"out{i}.txt",
                 "contains": "hello"}]}))
    calls = []
    real = claim_mod.load_claim

    def counting(path, *args, **kwargs):
        calls.append(path)
        return real(path, *args, **kwargs)

    monkeypatch.setattr(claim_mod, "load_claim", counting)
    rc = main(["check", str(tmp_path / "claim0.json"),
               "--no-history", "--bundle", str(tmp_path / "b1")])
    assert rc == 0
    assert len(calls) == 1
    calls.clear()
    rc = main(["verify-dir", str(tmp_path), "--no-history",
               "--bundle", str(tmp_path / "b2")])
    assert rc == 0
    assert len(calls) == 3  # one parse per claim, not two
    capsys.readouterr()


def test_lint_shared_strength_matches_unshared():
    claim = parse_claim(
        {"task": "t", "claim": "c", "checks": [
            {"type": "file", "path": "a.txt", "contains": "hello"}]})
    scored = strength.proof_strength(claim)
    assert explain.lint_claim(claim, strength=scored) == \
        explain.lint_claim(claim)
    warnings = explain.lint_claim(claim)
    assert explain.lint_text(claim, warnings, strength=scored) == \
        explain.lint_text(claim, warnings)
