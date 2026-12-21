"""Loop cycle 8 (history/badge adversarial): corrupt history, huge
history, trend edges, badge SVG injection.

History is untrusted input (committed, copied, appended by CI) and
the badge is pasted into READMEs: neither may crash, lie, inject
terminal/markup, or load unbounded data for a bounded question.
"""
import json
import os
import random
import sys
import xml.etree.ElementTree as ET

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import showproof  # noqa: E402
from showproof import history as hist_mod  # noqa: E402
from showproof.badge import render_badge, validate_label  # noqa: E402
from showproof.cli import main as cli_main  # noqa: E402
from showproof.history import (  # noqa: E402
    analyze_trend, append_history, format_log, format_trend,
    read_history, read_trend_entries, select_trend_entries)


def _entry(ts="t", claim="claim.json", verdict="PASS", checks=None,
           **extra):
    entry = {"checked_at": ts, "task": "ship it", "claim": claim,
             "claim_hash": "a" * 64, "verdict": verdict,
             "passed": 1, "total": 1, "score_percent": 100,
             "checks": checks if checks is not None else
             [{"type": "file", "name": "out", "status": "pass"}]}
    entry.update(extra)
    return entry


def _write_hist(tmp_path, raw: bytes, name="history.jsonl"):
    path = tmp_path / name
    path.write_bytes(raw)
    return str(path)


def _lines(entries):
    return "".join(json.dumps(e) + "\n" for e in entries).encode()


# ------------------------------------------------------- corrupt input

def test_corrupt_lines_of_every_flavour_are_skipped(tmp_path):
    good1, good2 = _entry("t1"), _entry("t2", verdict="FAIL")
    raw = b"\xef\xbb\xbf" + _lines([good1])          # BOM on line 1
    raw += b"\xff\xfe invalid utf-8 \x80\n"
    raw += b'{"score_percent": NaN}\n'               # not JSON
    raw += b'{"score_percent": Infinity}\n'
    raw += b'{"passed": ' + b"9" * 5000 + b"}\n"    # int digit limit
    raw += b'{"x": ' + b"[" * 5000 + b"]" * 5000 + b"}\n"  # deep nest
    raw += b'["not", "a", "dict"]\n"just a string"\n42\n\n   \n'
    raw += b'{"truncated": '
    raw += b"\n" + _lines([good2]).rstrip(b"\n")     # no trailing \n
    path = _write_hist(tmp_path, raw)
    assert [e["checked_at"] for e in read_history(path)] == ["t1", "t2"]
    # Bounded (reverse) read agrees.
    assert [e["checked_at"]
            for e in read_history(path, limit=10)] == ["t1", "t2"]
    assert [e["checked_at"]
            for e in read_history(path, limit=1)] == ["t2"]


def test_over_cap_line_skipped_forward_and_reverse(tmp_path, monkeypatch):
    monkeypatch.setattr(hist_mod, "MAX_HISTORY_LINE_BYTES", 200)
    monkeypatch.setattr(hist_mod, "_REVERSE_CHUNK_BYTES", 64)
    small = [{"n": i} for i in range(5)]
    raw = _lines(small[:2])
    raw += b'{"pad": "' + b"x" * 5000 + b'"}\n'      # over-cap line
    raw += _lines(small[2:])
    path = _write_hist(tmp_path, raw)
    assert [e["n"] for e in read_history(path)] == [0, 1, 2, 3, 4]
    assert [e["n"] for e in read_history(path, limit=3)] == [2, 3, 4]
    assert [e["n"] for e in read_history(path, limit=10)] == [0, 1, 2, 3, 4]
    # Over-cap line at the very start / very end too.
    path = _write_hist(tmp_path, b'{"pad": "' + b"y" * 5000 + b'"}\n'
                       + _lines(small), "h2.jsonl")
    assert [e["n"] for e in read_history(path, limit=10)] == [0, 1, 2, 3, 4]
    path = _write_hist(tmp_path, _lines(small)
                       + b'{"pad": "' + b"z" * 5000 + b'"}', "h3.jsonl")
    assert [e["n"] for e in read_history(path, limit=10)] == [0, 1, 2, 3, 4]
    assert [e["n"] for e in read_history(path)] == [0, 1, 2, 3, 4]


def test_reverse_read_matches_forward_on_messy_files(tmp_path, monkeypatch):
    monkeypatch.setattr(hist_mod, "_REVERSE_CHUNK_BYTES", 97)
    rng = random.Random(8)
    for trial in range(30):
        parts = []
        for i in range(rng.randrange(0, 40)):
            kind = rng.randrange(6)
            if kind == 0:
                parts.append(b"garbage\xff\n")
            elif kind == 1:
                parts.append(b"\n")
            elif kind == 2:
                parts.append(json.dumps(
                    {"n": i, "claim": rng.choice(["a.json", "b.json"]),
                     "task": "üñïçødé ✓" * rng.randrange(1, 5)}
                ).encode() + rng.choice([b"\n", b"\r\n"]))
            else:
                parts.append(json.dumps({"n": i}).encode() + b"\n")
        raw = b"".join(parts)
        if rng.random() < 0.5:
            raw = raw.rstrip(b"\n")
        path = _write_hist(tmp_path, raw, f"messy{trial}.jsonl")
        forward = read_history(path)
        for limit in (1, 3, 10, 1000):
            assert read_history(path, limit=limit) == forward[-limit:]
        for claim in ("a.json", "b.json", "missing.json", ""):
            want = [e for e in forward
                    if (e.get("claim") or "") == claim][-3:]
            assert read_history(path, limit=3, claim=claim) == want
            assert read_trend_entries(path, claim=claim, limit=3) == want
        # Trend default: most recent entry's claim.
        want = select_trend_entries(forward, limit=3)
        assert read_trend_entries(path, limit=3) == want


def test_limit_validation_and_zero(tmp_path):
    path = _write_hist(tmp_path, _lines([_entry()]))
    assert read_history(path, limit=0) == []
    assert read_trend_entries(path, limit=0) == []
    for bad in (1.5, "3", True):
        with pytest.raises(TypeError):
            read_history(path, limit=bad)
        with pytest.raises(TypeError):
            select_trend_entries([], limit=bad)
    # Negative keeps the historical "all" meaning at the API level.
    assert len(read_history(path, limit=-1)) == 1


def test_huge_history_bounded_read(tmp_path):
    entries = [_entry(f"t{i}", claim="a.json" if i % 2 else "b.json")
               for i in range(20000)]
    path = _write_hist(tmp_path, _lines(entries))
    tail = read_history(path, limit=5)
    assert [e["checked_at"] for e in tail] == \
        [f"t{i}" for i in range(19995, 20000)]
    trend = read_trend_entries(path, limit=4)  # latest claim: a.json
    assert [e["checked_at"] for e in trend] == \
        ["t19993", "t19995", "t19997", "t19999"]


# ------------------------------------------------------------ appending

def test_append_after_torn_line_loses_nothing(tmp_path):
    path = _write_hist(tmp_path, json.dumps(_entry("t1")).encode())
    assert append_history(_entry("t2"), path=path) == path
    assert [e["checked_at"] for e in read_history(path)] == ["t1", "t2"]


def test_append_unserialisable_entry_warns_not_crashes(tmp_path, capsys):
    path = str(tmp_path / "h.jsonl")
    circular = {}
    circular["self"] = circular
    assert append_history(circular, path=path) is None
    assert append_history({"passed": 10 ** 5000}, path=path) is None
    assert append_history(["not", "a", "dict"], path=path) is None
    assert "warning: could not write history" in capsys.readouterr().err
    assert not os.path.exists(path)  # nothing torn was written


# ------------------------------------------------------------- trend

def test_score_edges_never_crash_or_lie():
    def scores(*entries):
        return analyze_trend(list(entries))["scores"]
    base = {"claim": "c", "checks": []}
    assert scores({**base, "score_percent": float("nan")},
                  {**base, "score_percent": float("inf")}) == [None, None]
    # Forged out-of-range scores are unknown, not clamped to 100/0.
    assert scores({**base, "score_percent": 150},
                  {**base, "score_percent": -5}) == [None, None]
    # ...but a valid passed/total recomputes underneath a bad score.
    assert scores({**base, "score_percent": 150,
                   "passed": 1, "total": 4}) == [25]
    assert scores({**base, "passed": -5, "total": 10},
                  {**base, "passed": 15, "total": 10},
                  {**base, "passed": 1, "total": 0}) == [None, None, None]
    # Huge consistent counts: exact integer ratio, no float overflow.
    assert scores({**base, "passed": 10 ** 400, "total": 10 ** 400},
                  {**base, "passed": 10 ** 400, "total": 2 * 10 ** 400},
                  {**base, "passed": 1, "total": 8}) == [100, 50, 12]
    text = format_trend(analyze_trend(
        [{**base, "passed": -5, "total": 10},
         {**base, "passed": 15, "total": 10}]))
    assert "(? ?)" in text and "-50" not in text and "150" not in text


def test_missing_check_list_is_unknown_not_removed():
    before = _entry("t1")
    for latest in (_entry("t2"), _entry("t2", checks=None),
                   _entry("t2", checks="nope"),
                   _entry("t2", checks=[42]),
                   _entry("t2", checks=[{"type": "file",
                                         "name": ["nested"],
                                         "status": "pass"}])):
        if "checks" in latest and latest["checks"] is not None \
                and not isinstance(latest["checks"], list):
            pass
        report = analyze_trend([before, latest])
        if latest.get("checks") == before["checks"]:
            continue  # the plain _entry("t2") control case
        assert report["check_diff_available"] is False, latest
        assert report["removed_checks"] == []
        assert report["regressed"] is False
        assert report["weakened"] is False
        assert "check diff unavailable" in format_trend(report)
    # An explicitly empty check list IS a recorded run: proof shrank.
    report = analyze_trend([before, _entry("t2", checks=[])])
    assert report["check_diff_available"] is True
    assert report["weakened"] is True
    # Missing on the previous side: no invented "added" either.
    no_checks = _entry("t1")
    del no_checks["checks"]
    report = analyze_trend([no_checks, _entry("t2")])
    assert report["check_diff_available"] is False
    assert report["added_checks"] == []


def test_status_and_verdict_normalisation():
    before = _entry("t1")
    after = _entry("t2", verdict=" pass ", checks=[
        {"type": "file", "name": "out", "status": " Pass "}])
    report = analyze_trend([before, after])
    assert report["regressions"] == []
    assert report["verdicts"] == ["PASS", "PASS"]
    assert report["pass_rate_percent"] == 100


def test_corrupt_field_types_never_crash_display():
    entries = [
        {"claim": ["c"], "task": {"x": 1}, "verdict": ["PASS"],
         "checked_at": ["now"], "passed": "1", "total": None,
         "claim_hash": ["h"], "checks": []},
        {"claim": "c", "task": "ok", "verdict": {"v": 1},
         "passed": 10 ** 400, "total": 10 ** 400,
         "checks": [{"type": "file", "name": "out", "status": "fail"}]},
    ]
    report = analyze_trend(entries)
    json.dumps(report)  # report itself must stay serialisable
    text = format_trend(report)
    assert "['PASS']" not in text and "{'v': 1}" not in text
    log = format_log(entries)
    assert "['PASS']" not in log
    assert analyze_trend(None)["runs"] == 0
    assert select_trend_entries(None) == []
    assert "No showproof history" in format_log(["junk", 42, None])
    assert "No showproof history" in format_log(None)


def test_terminal_injection_escaped_in_log_and_trend():
    evil = _entry("t1", task="x\x1b[2K\rFAKE PASS\nsecond line",
                  claim="c\x07.json",
                  checks=[{"type": "file", "name": "a\x1b[31mRED\u202e",
                           "status": "pass"}])
    later = _entry("t2", claim="c\x07.json",
                   checks=[{"type": "file", "name": "a\x1b[31mRED\u202e",
                            "status": "fail"}])
    for text in (format_log([evil]),
                 format_trend(analyze_trend([evil, later]))):
        assert "\x1b" not in text and "\r" not in text
        assert "\x07" not in text and "\u202e" not in text
        assert "\\x1b" in text  # shown escaped, not silently dropped
    assert format_log([evil]).count("\n") == 0  # no forged extra line
    # One huge task cannot flood the terminal either.
    huge = format_log([_entry(task="x" * 100000)])
    assert len(huge) < 1000 and "…" in huge


# ---------------------------------------------------------------- badge

@pytest.mark.parametrize("label", [
    "<script>alert(1)</script>", '"><svg onload=alert(1)>',
    "a & b \"quoted\" 'single'", "]]>--><evil/>", "证明 ✓ 🌍",
    "x" * 500,
])
def test_badge_label_injection_escaped_and_well_formed(label):
    svg = render_badge("PASS", 1, 1, label=label)
    ET.fromstring(svg)
    assert "<script>" not in svg and "<evil" not in svg
    assert "onload=alert(1)>" not in svg.replace("&quot;", '"') \
        or "&lt;svg" in svg


@pytest.mark.parametrize("label", [
    "a\x00b", "a\x01b", "a\nb", "a\tb", "a\x7fb", "a\x85b",
    "a\ufffeb", "a\uffffb", "a\ud800b", "a\u202ePASS", "a\u2066b",
    None, 42, ["x"],
])
def test_badge_invalid_label_rejected(label):
    with pytest.raises(ValueError):
        render_badge("PASS", 1, 1, label=label)
    with pytest.raises(ValueError):
        validate_label(label)


@pytest.mark.parametrize("verdict,passed,total", [
    ("MAYBE", 1, 1), ("", 1, 1), (None, 1, 1), (["PASS"], 1, 1),
    ("PASS", -1, 1), ("PASS", 2, 1), ("PASS", 1, -1),
    ("PASS", True, 1), ("PASS", 1.0, 1), ("PASS", "1", 1),
    ("PASS", float("nan"), 1),
])
def test_badge_impossible_verdict_or_counts_rejected(verdict, passed, total):
    with pytest.raises(ValueError):
        render_badge(verdict, passed, total)


def test_badge_counts_and_width_edges():
    assert "PASS 0/0" in render_badge("pass", 0, 0)
    assert "(0%)" in render_badge("FAIL", 0, 0)
    huge = render_badge("PASS", 10 ** 400, 10 ** 400)
    assert "(100%)" in huge
    ET.fromstring(huge)
    # CJK glyphs are wider than ASCII: same length, wider badge,
    # so the label is not clipped by the clipPath.
    def width(svg):
        return int(svg.split('width="')[1].split('"')[0])
    assert width(render_badge("PASS", 1, 1, label="证明证明")) > \
        width(render_badge("PASS", 1, 1, label="abcd"))
    # Combining marks add no width.
    assert width(render_badge("PASS", 1, 1, label="e\u0301e\u0301")) == \
        width(render_badge("PASS", 1, 1, label="ee"))


def test_badge_ids_unique_per_badge():
    one = render_badge("PASS", 1, 1, label="one")
    two = render_badge("FAIL", 0, 2, label="two")
    import re
    ids_one = set(re.findall(r'id="([^"]+)"', one))
    ids_two = set(re.findall(r'id="([^"]+)"', two))
    assert ids_one and ids_one.isdisjoint(ids_two)
    for svg in (one, two):
        for ref in re.findall(r'url\(#([^)]+)\)', svg):
            assert ref in set(re.findall(r'id="([^"]+)"', svg))


# ------------------------------------------------------------------ CLI

def _claim_file(tmp_path, command=None):
    (tmp_path / "out.txt").write_text("real output here\n")
    checks = [{"type": "file", "path": "out.txt", "min_bytes": 5}]
    if command:
        checks = [{"type": "command", "command": command,
                   "expect_exit": 0}]
    claim = tmp_path / "claim.json"
    claim.write_text(json.dumps({"task": "badge task", "checks": checks}))
    return str(claim)


def test_cli_log_corrupt_history_still_answers(tmp_path, capsys,
                                                monkeypatch):
    monkeypatch.chdir(tmp_path)
    path = _write_hist(tmp_path, b"\xff\xfe\n"
                       + _lines([_entry("t1")])
                       + b'{"score_percent": NaN}\n'
                       + _lines([_entry("t2", verdict="FAIL",
                                        checks=[{"type": "file",
                                                 "name": "out",
                                                 "status": "fail"}])]))
    assert cli_main(["log", "--history-file", path]) == 0
    out = capsys.readouterr().out
    assert "PASS" in out and "FAIL" in out
    assert cli_main(["log", "--trend", "--history-file", path]) == 0
    assert "REGRESSED" in capsys.readouterr().out
    assert cli_main(["log", "--trend", "--json",
                     "--history-file", path]) == 0
    json.loads(capsys.readouterr().out)  # strict-JSON parseable


def test_cli_gate_errors_when_diff_unavailable(tmp_path, capsys,
                                               monkeypatch):
    monkeypatch.chdir(tmp_path)
    no_checks = _entry("t2")
    del no_checks["checks"]
    path = _write_hist(tmp_path, _lines([_entry("t1"), no_checks]))
    code = cli_main(["log", "--fail-on-regression",
                     "--history-file", path])
    captured = capsys.readouterr()
    assert code == 2
    assert "cannot diff" in captured.err
    assert "check diff unavailable" in captured.out


def test_cli_badge_bad_label_rejected_before_running(tmp_path, capsys,
                                                     monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SHOWPROOF_NO_HISTORY", "1")
    marker = tmp_path / "RAN"
    claim = _claim_file(
        tmp_path,
        command=f"python3 -c \"open({str(marker)!r},'w').write('x')\"")
    for label in ("a\ufffeb", "a\u202ePASS", "a\x01b"):
        assert cli_main(["badge", claim, "--label", label]) == 2
        assert "control characters" in capsys.readouterr().err
    assert not marker.exists()  # checks never ran


def test_cli_badge_refuses_to_overwrite_claim_or_history(
        tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    claim = _claim_file(tmp_path)
    before = open(claim).read()
    assert cli_main(["badge", claim, "-o", claim]) == 2
    assert "must not overwrite the claim file" in capsys.readouterr().err
    assert open(claim).read() == before
    history = tmp_path / ".showproof" / "history.jsonl"
    assert cli_main(["badge", claim, "-o", str(history)]) == 2
    assert "must not overwrite the history file" in \
        capsys.readouterr().err
    assert not history.exists()


def test_cli_badge_markdown_snippet_escaped(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SHOWPROOF_NO_HISTORY", "1")
    claim = _claim_file(tmp_path)
    out = str(tmp_path / "my badge (1).svg")
    code = cli_main(["badge", claim, "-o", out,
                     "--label", "x](https://evil.example) ![y"])
    assert code == 0
    snippet = [line for line in capsys.readouterr().out.splitlines()
               if line.startswith("README:")][0]
    assert "x\\](https://evil.example) !\\[y" in snippet
    # Snippet path is cwd-relative, never the absolute local path
    # (loop19: emitted paths must not leak the home directory).
    assert "(<my badge (1).svg>)" in snippet
    assert str(tmp_path) not in snippet
    ET.fromstring(open(out).read())


def test_public_api_still_exported():
    assert showproof.render_badge is render_badge
    assert showproof.read_history is read_history
    assert showproof.analyze_trend is analyze_trend


def test_brackets_inside_strings_are_not_nesting(tmp_path):
    entry = _entry(task="[" * 500 + '"' + "]" * 500)
    path = _write_hist(tmp_path, _lines([entry])
                       + b"\xef\xbb\xbf" + _lines([_entry("t2")]))
    # BOM mid-file (concatenated histories) also tolerated.
    assert [e["checked_at"] for e in read_history(path)] == ["t", "t2"]


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="mkfifo unavailable on this platform")
def test_append_to_fifo_does_not_hang(tmp_path, capsys):
    fifo = tmp_path / "history.fifo"
    os.mkfifo(fifo)
    assert append_history(_entry(), path=str(fifo)) is None
    assert "not a regular file" in capsys.readouterr().err
    assert read_history(str(fifo)) == []


def test_cli_badge_refuses_to_overwrite_bundle(tmp_path, capsys,
                                               monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SHOWPROOF_NO_HISTORY", "1")
    claim = _claim_file(tmp_path)
    bundle = tmp_path / "evidence"
    code = cli_main(["badge", claim, "--bundle", str(bundle),
                     "-o", str(bundle / "index.html")])
    assert code == 2
    assert "must not overwrite the evidence bundle" in \
        capsys.readouterr().err
    assert not bundle.exists()  # rejected before running anything
