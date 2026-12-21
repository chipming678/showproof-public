"""Token saver: repetition cut, proof identical."""
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.report import compact_summary, compact_verdict
from showproof.saver import cache_key

SRC = os.path.join(os.path.dirname(__file__), "..", "src")


def _run(cwd, *args, env=None):
    full_env = dict(os.environ, PYTHONPATH=os.path.abspath(SRC))
    if env:
        full_env.update(env)
    return subprocess.run(
        [sys.executable, "-m", "showproof", *args],
        cwd=cwd, capture_output=True, text=True, env=full_env)


def _claim(tmp_path, contains="hello"):
    (tmp_path / "out.txt").write_text("hello world hello\n")
    claim = {"task": "saver sample", "checks": [
        {"type": "file", "name": "out exists", "path": "out.txt",
         "min_bytes": 5, "contains": contains},
        {"type": "text", "name": "words", "path": "out.txt",
         "contains": "world"},
        {"type": "command", "name": "counter",
         "command": "python3 -c \"open('count.txt','a').write('x')\"",
         "expect_exit": 0}]}
    path = tmp_path / "claim.json"
    path.write_text(json.dumps(claim))
    return str(path)


def test_saver_identical_verdict_strength_smaller(tmp_path):
    claim = _claim(tmp_path)
    plain = _run(tmp_path, "check", claim, "--no-history")
    saver = _run(tmp_path, "check", claim, "--no-history",
                 "--token-saver")
    assert plain.returncode == saver.returncode == 0
    assert "PASS 3/3" in saver.stdout
    # strength identical in both outputs
    import re
    assert re.search(r"strength:? (\d+)/100", plain.stdout).group(1) \
        == re.search(r"strength (\d+)/100", saver.stdout).group(1)
    assert len(saver.stdout.encode()) < len(plain.stdout.encode())
    receipt = tmp_path / ".showproof" / "receipt.json"
    full = json.loads(receipt.read_text())
    assert full["verdict"] == "PASS" and full["total"] == 3
    assert len(receipt.read_bytes()) > len(saver.stdout.encode())


def test_cache_hit_and_changed_file_rechecked(tmp_path):
    claim = _claim(tmp_path)
    _run(tmp_path, "check", claim, "--no-history", "--token-saver")
    second = _run(tmp_path, "check", claim, "--no-history",
                  "--token-saver")
    assert second.returncode == 0
    full = json.loads(
        (tmp_path / ".showproof" / "receipt.json").read_text())
    cached = [c for c in full["checks"]
              if (c.get("evidence") or {}).get("cached")]
    assert len(cached) == 2  # file+text; command never cached
    assert (tmp_path / "count.txt").read_text() == "xx"
    # Changed input = different key: must recheck and FAIL.
    (tmp_path / "out.txt").write_text("goodbye now\n")
    third = _run(tmp_path, "check", claim, "--no-history",
                 "--token-saver")
    assert third.returncode == 1
    assert "FAIL" in third.stdout


def test_env_makes_saver_default(tmp_path):
    claim = _claim(tmp_path)
    proc = _run(tmp_path, "check", claim, "--no-history",
                env={"SHOWPROOF_TOKEN_SAVER": "1"})
    assert proc.returncode == 0
    assert proc.stdout.startswith("PASS 3/3")
    assert (tmp_path / ".showproof" / "receipt.json").exists()


def test_cache_key_disqualifiers(tmp_path):
    (tmp_path / "a.txt").write_text("x")
    base = {"type": "file", "path": "a.txt"}
    assert cache_key(base, str(tmp_path))
    assert cache_key({**base, "max_age_seconds": 60},
                     str(tmp_path)) is None
    assert cache_key({"type": "command", "command": "true"},
                     str(tmp_path)) is None
    assert cache_key(base, str(tmp_path),
                     bundle_dir="evidence") is None
    assert cache_key({**base, "consistent_values": []},
                     str(tmp_path)) is None
    before = cache_key(base, str(tmp_path))
    (tmp_path / "a.txt").write_text("y")
    assert cache_key(base, str(tmp_path)) != before


def test_saver_stdout_not_larger_than_compact(tmp_path):
    # Regression: saver stdout was compact + a "Full receipt:"
    # line, i.e. larger than plain --compact. The full receipt
    # file holds the non-claims verbatim, so saver stdout does
    # not repeat them; verdict/strength/failure/evidence path
    # and the receipt path are always shown.
    (tmp_path / "out.txt").write_text("hello world\n")
    claim = {"task": "saver sample", "checks": [
        {"type": "file", "name": "out exists", "path": "out.txt",
         "min_bytes": 5, "contains": "hello"},
        {"type": "text", "name": "words", "path": "out.txt",
         "contains": "absent-needle"}]}
    path = tmp_path / "claim.json"
    path.write_text(json.dumps(claim))
    compact = _run(tmp_path, "check", str(path), "--no-history",
                   "--compact")
    saver = _run(tmp_path, "check", str(path), "--no-history",
                 "--token-saver")
    assert compact.returncode == saver.returncode == 1
    assert len(saver.stdout.encode()) \
        <= len(compact.stdout.encode()), \
        (saver.stdout, compact.stdout)
    assert saver.stdout.startswith("FAIL 1/2 strength ")
    assert "[FAIL] words:" in saver.stdout
    assert "[out.txt]" in saver.stdout  # evidence path
    assert "Full receipt: .showproof/receipt.json" in saver.stdout
    full = json.loads(
        (tmp_path / ".showproof" / "receipt.json").read_text())
    assert full["non_claims"]  # limits kept in the full receipt
    assert "does not prove" in compact.stdout


def test_compact_head_does_not_repeat_strength_and_dedupes():
    claim = {"task": "t", "checks": [
        {"type": "file", "path": "a.txt", "exists": True}]}
    fail = {"type": "file", "name": "a", "status": "fail",
            "detail": "missing", "evidence": {"path": "a.txt"}}
    text = compact_verdict(claim, [dict(fail) for _ in range(3)])
    assert text.count("[FAIL] a: missing [a.txt]") == 1
    assert "(x3)" in text
    passed = compact_verdict(claim, [
        {"type": "file", "name": "a", "status": "pass",
         "detail": "ok", "evidence": {"path": "a.txt",
                                      "cached": True}}])
    # Saver mode (cached marker): no non-claim tail repeated.
    assert "does not prove" not in passed
    assert passed.startswith("PASS 1/1 strength ")


def test_compact_warnings_never_hidden_and_evidence_refs():
    claim = {"task": "t", "checks": [
        {"type": "image", "name": "shot", "path": "s.png"}]}
    results = [{"type": "image", "name": "shot", "status": "pass",
                "detail": "ok",
                "evidence": {"path": "s.png", "sha256": "a" * 64,
                             "visual_qa": {"warnings": [
                                 "palette plain"]}}}]
    payload = compact_summary(claim, results)
    assert payload["warnings"] == ["palette plain"]
    assert "[warn] palette plain" in compact_verdict(claim, results)
    failed = [dict(results[0], status="fail", detail="bad")]
    row = compact_summary(claim, failed)["failed"][0]
    assert row["evidence_refs"] == [
        {"path": "s.png", "sha256": "a" * 16}]
