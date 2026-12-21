"""Token saver dec20-5: cache coverage widening, stale-cache
adversarial cases, lint dedupe. Save repetition, never proof."""
import json
import os
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.doctor import ToolStatus, format_doctor
from showproof.explain import lint_lines
from showproof.saver import cache_key, load_cached, store_cached

SRC = os.path.join(os.path.dirname(__file__), "..", "src")


def _run(cwd, *args, env=None):
    full_env = dict(os.environ, PYTHONPATH=os.path.abspath(SRC))
    if env:
        full_env.update(env)
    return subprocess.run(
        [sys.executable, "-m", "showproof", *args],
        cwd=cwd, capture_output=True, text=True, env=full_env,
        timeout=60)


def _doc_claim(tmp_path):
    (tmp_path / "doc.md").write_text(
        "# Report\nTotal: 42\n| item | value |\n|---|---|\n"
        "| alpha | 42 |\n")
    (tmp_path / "other.txt").write_text("Total: 42\n")
    (tmp_path / "table.csv").write_text("item,value\nalpha,42\n")
    claim = {"task": "t", "claim": "c", "checks": [
        {"type": "document", "name": "d", "path": "doc.md",
         "contains": "Total",
         "consistent_values": [{"label": "Total",
                                "files": ["other.txt"]}],
         "table_data": [{"data": "table.csv",
                         "key_column": "item"}]}]}
    path = tmp_path / "claim.json"
    path.write_text(json.dumps(claim))
    return str(path), claim["checks"][0]


def test_document_nested_files_now_cacheable_and_keyed(tmp_path):
    _, check = _doc_claim(tmp_path)
    key = cache_key(check, str(tmp_path))
    assert key  # was disqualified before dec20-5
    (tmp_path / "other.txt").write_text("Total: 43\n")
    assert cache_key(check, str(tmp_path)) != key
    (tmp_path / "other.txt").write_text("Total: 42\n")
    assert cache_key(check, str(tmp_path)) == key
    (tmp_path / "table.csv").write_text("item,value\nalpha,43\n")
    assert cache_key(check, str(tmp_path)) != key


def test_malformed_nested_shapes_never_cache(tmp_path):
    (tmp_path / "doc.md").write_text("Total: 42\n")
    base = {"type": "document", "path": "doc.md"}
    for bad in ({"consistent_values": [{"label": "x"}]},
                {"consistent_values": [{"files": "other.txt"}]},
                {"consistent_values": [{"files": [123]}]},
                {"consistent_values": "nope"},
                {"table_data": [{"data": 123}]},
                {"table_data": [{}]},
                {"table_data": "nope"}):
        assert cache_key({**base, **bad}, str(tmp_path)) is None, bad


def test_stale_document_nested_change_rechecked_end_to_end(tmp_path):
    claim, _ = _doc_claim(tmp_path)
    first = _run(tmp_path, "check", claim, "--no-history",
                 "--token-saver")
    assert first.returncode == 0, first.stdout + first.stderr
    second = _run(tmp_path, "check", claim, "--no-history",
                  "--token-saver")
    assert second.returncode == 0
    receipt = json.loads(
        (tmp_path / ".showproof" / "receipt.json").read_text())
    assert receipt["checks"][0]["evidence"]["cached"] is True
    # Adversarial: only the nested file moves. A stale hit would
    # PASS; the widened key must miss and FAIL for real.
    (tmp_path / "other.txt").write_text("Total: 99\n")
    third = _run(tmp_path, "check", claim, "--no-history",
                 "--token-saver")
    assert third.returncode == 1
    assert "FAIL" in third.stdout
    (tmp_path / "other.txt").write_text("Total: 42\n")
    (tmp_path / "table.csv").write_text("item,value\nalpha,99\n")
    fourth = _run(tmp_path, "check", claim, "--no-history",
                  "--token-saver")
    assert fourth.returncode == 1


def test_kind_changes_are_different_keys_and_fifo_never_opened(
        tmp_path):
    check = {"type": "file", "path": "thing", "exists": False}
    missing = cache_key(check, str(tmp_path))
    (tmp_path / "thing").mkdir()
    as_dir = cache_key(check, str(tmp_path))
    assert as_dir != missing
    (tmp_path / "thing").rmdir()
    os.mkfifo(tmp_path / "thing")
    # Old code opened the FIFO to hash it and blocked forever;
    # returning at all is the assertion (test timeout guards).
    as_fifo = cache_key(check, str(tmp_path))
    assert as_fifo not in (missing, as_dir)
    os.unlink(tmp_path / "thing")
    os.symlink("nowhere-at-all", tmp_path / "thing")
    as_broken = cache_key(check, str(tmp_path))
    assert as_broken not in (missing, as_dir, as_fifo)


def test_symlink_identity_in_key(tmp_path):
    (tmp_path / "real.txt").write_text("same bytes\n")
    (tmp_path / "twin.txt").write_text("same bytes\n")
    check = {"type": "file", "path": "link.txt", "min_bytes": 1}
    os.symlink("real.txt", tmp_path / "link.txt")
    via_link = cache_key(check, str(tmp_path))
    # Repoint at identical content: evidence resolved_path moves.
    os.unlink(tmp_path / "link.txt")
    os.symlink("twin.txt", tmp_path / "link.txt")
    assert cache_key(check, str(tmp_path)) != via_link
    # Replace link with the regular file itself: is_symlink moves.
    os.unlink(tmp_path / "link.txt")
    shutil.copy(tmp_path / "twin.txt", tmp_path / "link.txt")
    assert cache_key(check, str(tmp_path)) != via_link


def test_never_cached_types_and_fields(tmp_path):
    (tmp_path / "a.txt").write_text("x\n")
    for check in (
            {"type": "command", "command": "true"},
            {"type": "git", "path": "."},
            {"type": "url", "url": "https://example.com"},
            {"type": "screenshot", "path": "a.txt"},
            {"type": "video", "path": "a.txt"},
            {"type": "audio", "path": "a.txt"},
            {"type": "video-score", "path": "a.txt"},
            {"type": "file", "path": "a.txt",
             "max_age_seconds": 60},
            {"type": "text", "path": "a.txt", "citations": True},
            {"type": "document", "path": "a.txt",
             "citations": {"min": 1}},
            {"type": "file", "path": "a.txt", "env": {"X": "1"}},
            {"type": "data", "path": "a.txt", "format": "sqlite",
             "query": "select random()"},
            {"type": "data", "path": "a.txt", "format": "sqlite",
             "query": "select count(*) from t "
                      "where d < date('now')"},
            {"type": "data", "path": "a.txt", "format": "sqlite",
             "query": "select CURRENT_TIMESTAMP"},
    ):
        assert cache_key(check, str(tmp_path)) is None, check
    # Deterministic sqlite query over hashed bytes may cache.
    assert cache_key(
        {"type": "data", "path": "a.txt", "format": "sqlite",
         "query": "select count(*) from t"}, str(tmp_path))


def test_sqlite_wal_sidecar_in_key(tmp_path):
    (tmp_path / "db.sqlite").write_bytes(b"main")
    check = {"type": "data", "path": "db.sqlite",
             "query": "select count(*) from t"}
    bare = cache_key(check, str(tmp_path))
    (tmp_path / "db.sqlite-wal").write_bytes(b"wal-v1")
    with_wal = cache_key(check, str(tmp_path))
    assert with_wal != bare
    (tmp_path / "db.sqlite-wal").write_bytes(b"wal-v2")
    assert cache_key(check, str(tmp_path)) != with_wal


def test_inline_specs_keyed_by_spec(tmp_path):
    text = {"type": "text", "text": "hello", "contains": "hell"}
    assert cache_key(text, str(tmp_path))
    assert cache_key({**text, "text": "goodbye"},
                     str(tmp_path)) != cache_key(text,
                                                  str(tmp_path))
    js = {"type": "json", "data": {"a": 1}, "key": "a",
          "equals": 1}
    assert cache_key(js, str(tmp_path))
    # Pathless non-inline shapes stay uncached.
    assert cache_key({"type": "file", "min_bytes": 1},
                     str(tmp_path)) is None
    assert cache_key({"type": "data", "min_rows": 1},
                     str(tmp_path)) is None


def test_cache_entry_swap_and_tamper_are_misses(tmp_path):
    class Result:
        passed = True
        failures = []
        evidence = {"path": "a.txt"}

    cache_dir = str(tmp_path / "cache")
    store_cached(cache_dir, "a" * 64, Result())
    assert load_cached(cache_dir, "a" * 64)["passed"] is True
    # Adversarial swap: copy the PASS entry over another key.
    shutil.copy(os.path.join(cache_dir, "a" * 64 + ".json"),
                os.path.join(cache_dir, "b" * 64 + ".json"))
    assert load_cached(cache_dir, "b" * 64) is None
    # Tampered failure shape is a miss, not a crash or a PASS.
    entry = json.loads(
        (tmp_path / "cache" / ("a" * 64 + ".json")).read_text())
    entry["failures"] = [123]
    (tmp_path / "cache" / ("a" * 64 + ".json")).write_text(
        json.dumps(entry))
    assert load_cached(cache_dir, "a" * 64) is None


def test_lint_lines_dedupe_and_compact():
    warnings = [
        {"level": "error", "check": "a",
         "message": "still REPLACE_ME from `showproof init`"},
        {"level": "error", "check": "b",
         "message": "still REPLACE_ME from `showproof init`"},
        {"level": "error", "check": "a",
         "message": "still REPLACE_ME from `showproof init`"},
        {"level": "warn", "check": "claim",
         "message": "no freshness limit"},
    ]
    lines = lint_lines(warnings)
    assert len(lines) == 2
    assert "a, b" in lines[0]
    assert lines[0].count("REPLACE_ME") == 1
    compact = lint_lines(warnings, compact=True)
    assert compact[0].startswith("[error] a, b: ")
    assert compact[1] == "no freshness limit"
    assert sum(len(x) for x in compact) < \
        sum(len(x) for x in lines)


def test_doctor_identical_hints_said_once():
    hint = "install ffmpeg: apt install ffmpeg (long advice)"
    results = [
        ToolStatus("python", True, True, "Python 3.12"),
        ToolStatus("ffmpeg", False, False, "not found", hint),
        ToolStatus("ffprobe", False, False, "not found", hint),
    ]
    text = format_doctor(results)
    assert text.count(hint) == 1
    assert "hint: same as above" in text


def test_init_saver_env_compact_advice(tmp_path):
    plain = _run(tmp_path, "init", "plain-claim.json")
    saver = _run(tmp_path, "init", "saver-claim.json",
                 env={"SHOWPROOF_TOKEN_SAVER": "1"})
    assert plain.returncode == saver.returncode == 0
    assert "lint -> interrogate -> check" in saver.stdout
    assert saver.stdout.count("showproof lint") == 0
    assert len(saver.stdout.encode()) < \
        len(plain.stdout.encode())
