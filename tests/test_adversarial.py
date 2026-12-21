"""Adversarial QA: false claims must not PASS (2026-12-14).

Each test is an attack that previously passed or could pass:
empty file, blank image opt-outs, trivial needles/regex, inline
self-supplied evidence, bool/int JSON equality, stale evidence.
"""
import json
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import showproof


def _verdict(checks, base, **claim_kw):
    try:
        claim = showproof.parse_claim(
            {"task": "attack", "checks": checks, **claim_kw})
    except Exception:
        return "REJECTED"
    claim.base_dir = base
    results = showproof.run_checks(claim)
    return "PASS" if all(r.passed for r in results) else "FAIL"


def _tmp():
    return tempfile.mkdtemp(prefix="showproof-adv-")


def test_empty_file_fails():
    d = _tmp()
    open(os.path.join(d, "empty.txt"), "wb").close()
    assert _verdict([{"type": "file", "path": "empty.txt"}], d) == "FAIL"
    # Explicitly claiming emptiness is allowed.
    assert _verdict([{"type": "file", "path": "empty.txt",
                      "min_bytes": 0}], d) == "PASS"


def test_trivial_needles_rejected():
    d = _tmp()
    with open(os.path.join(d, "a.txt"), "w") as fh:
        fh.write("hello")
    for check in ({"type": "file", "path": "a.txt", "contains": ""},
                  {"type": "file", "path": "a.txt", "contains": "  "},
                  {"type": "file", "path": "a.txt", "contains": []},
                  {"type": "command", "command": "echo hi",
                   "stdout_contains": ""}):
        assert _verdict([check], d) == "REJECTED", check


def test_matchall_regex_rejected():
    d = _tmp()
    with open(os.path.join(d, "a.txt"), "w") as fh:
        fh.write("hello")
    for pattern in (".*", ".+", "^.*$", "a*"):
        assert _verdict([{"type": "text", "path": "a.txt",
                          "regex": pattern}], d) == "REJECTED", pattern
    assert _verdict([{"type": "text", "path": "a.txt",
                      "regex": "hell."}], d) == "PASS"


def test_inline_evidence_rejected():
    d = _tmp()
    assert _verdict([{"type": "text", "text": "done",
                      "contains": "done"}], d) == "REJECTED"
    assert _verdict([{"type": "json", "data": {"s": "ok"}, "key": "s",
                      "equals": "ok"}], d) == "REJECTED"


def test_blank_gate_cannot_be_weakened():
    d = _tmp()
    for check in ({"type": "image", "path": "x.png", "not_blank": False},
                  {"type": "image", "path": "x.png", "min_stdev": 0},
                  {"type": "image", "path": "x.png", "min_stdev": 0.5}):
        assert _verdict([check], d) == "REJECTED", check


def test_json_bool_is_not_int():
    d = _tmp()
    with open(os.path.join(d, "d.json"), "w") as fh:
        json.dump({"n": 1, "b": True}, fh)
    assert _verdict([{"type": "json", "path": "d.json", "key": "n",
                      "equals": True}], d) == "FAIL"
    assert _verdict([{"type": "json", "path": "d.json", "key": "b",
                      "equals": True}], d) == "PASS"
    assert _verdict([{"type": "json", "path": "d.json", "key": "n",
                      "equals": 1}], d) == "PASS"


def test_stale_evidence_fails_with_max_age():
    d = _tmp()
    path = os.path.join(d, "old.txt")
    with open(path, "w") as fh:
        fh.write("stale result, long enough")
    old = time.time() - 7200
    os.utime(path, (old, old))
    assert _verdict([{"type": "file", "path": "old.txt"}],
                    d, max_age_seconds=3600) == "FAIL"


def test_symlink_evidence_is_transparent():
    d = _tmp()
    target = os.path.join(d, "real.txt")
    with open(target, "w") as fh:
        fh.write("real content here")
    os.symlink(target, os.path.join(d, "link.txt"))
    claim = showproof.parse_claim({"task": "x", "checks": [
        {"type": "file", "path": "link.txt"}]})
    claim.base_dir = d
    (result,) = showproof.run_checks(claim)
    assert result.passed
    assert result.evidence["is_symlink"] is True
    assert result.evidence["resolved_path"] == os.path.realpath(target)


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items())
             if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"PASS {name}")
        except Exception as exc:
            failed += 1
            print(f"FAIL {name}: {type(exc).__name__}: {exc}")
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    sys.exit(1 if failed else 0)
