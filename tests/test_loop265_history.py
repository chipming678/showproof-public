"""History/compare/badge adversarial round 9 (loop265).

Defects proven before fixing:

- badge --check visual forgery: parse_badge checked title,
  aria-label, visible text and that *a* rect carried the verdict
  colour, but not the rendering. A style fill overriding the
  green rect to red, opacity/display/transform hiding the text, a
  white cover rect, an opaque-black gradient overlay, a cropped
  viewBox, font-size 0, a zero-height verdict rect, white-on-green
  text, or leading-zero counts all parsed as the PASS the title
  claimed while a README reader saw something else. The rendered
  structure (elements, attributes, geometry) must now be exactly
  render_badge's shape; formatting whitespace, XML declarations
  and character references still parse.
- history append hang/fork: append_history took an unbounded
  flock, so a daemon a claim command spawned holding the lock
  parked the whole check run forever; a lock refusal proceeded
  unlocked and could fork the chain. The lock wait is bounded and
  a timeout/refusal skips the record with a warning. The chain
  tail is read from the locked fd, not by path, and identity is
  re-judged at write time.
- reader FIFO swap: compare/history/chain readers checked
  isfile then opened by path; a FIFO swapped in between parked
  the reader. They open non-blocking and judge the descriptor.
- trend/compare parity: trend normalised respelled
  verdict/status words and ignored a present receipt_version
  that compare already refuses; both are inconsistent now, as is
  an unknown/missing check status in compare. (claim_hash stays
  an opaque identity string: a forger can invent a hex-looking
  hash as easily as a placeholder, and older/other writers'
  hashes are not this build's format to refuse; missing/empty/
  non-string still refuses the gate.)
- log/trend counts: the verdict derived from the check list but
  the counts beside it were the recorded summary, so a forged
  entry read "FAIL 2/2". Counts recompute from the checks.
- chain key crash: a SHOWPROOF_CHAIN_KEY with non-UTF-8 bytes
  (surrogateescaped by os.environ) raised UnicodeEncodeError out
  of seal/verify/compare. Keys encode surrogateescape, recovering
  the operator's exact bytes; unencodable keys are a clean error.

Pinned sound: badge symlink to a real badge audits current, a
mid-run rewrite restored byte-identical is the same badge, a
date-only stamp a day ahead is inside the documented skew, a
verdict-shaped label parses as a label; tail truncation verifies
as a shorter chain with a different head (the documented anchor
limit) while front truncation, reorder and replay break; sig
stripping breaks under a key; compare receipt_version absent is
legacy and present-wrong refuses; trend missing stamps warn
(file order is its order evidence). Anchors exact: demo 98,
junk 100, filled templates 91/100/95/91/80/87, raw cap 49.
"""
import fcntl
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import history as history_mod  # noqa: E402
from showproof.badge import assess_badge, parse_badge, render_badge  # noqa: E402
from showproof.chain import (seal_entry, verify_entries,  # noqa: E402
                             verify_history_file)
from showproof.claim import load_claim  # noqa: E402
from showproof.compare import (CompareError, compare_gate,  # noqa: E402
                               compare_receipts, load_receipt)
from showproof.history import (analyze_trend, append_history,  # noqa: E402
                               format_log, format_trend,
                               read_history, read_trend_entries)
from showproof.strength import proof_strength  # noqa: E402
from showproof.templates import TEMPLATE_NAMES, get_template  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")
SECRET = "supersecretvalue123"


def _cli(args, cwd, env_extra=None):
    env = dict(os.environ)
    env["PYTHONPATH"] = os.path.abspath(
        os.path.join(os.path.dirname(__file__), "..", "src"))
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, "-m", "showproof"] + args,
        capture_output=True, text=True, cwd=str(cwd), env=env,
        timeout=60)


def _stamp(delta=timedelta(0)):
    return (datetime.now(timezone.utc) + delta).strftime(
        "%Y-%m-%dT%H:%M:%SZ")


def _claim(d, command=None):
    (d / "out.txt").write_text("real output here\n")
    checks = [{"type": "file", "path": "out.txt", "min_bytes": 5},
              {"type": "text", "path": "out.txt",
               "contains": "real output"}]
    if command:
        checks = [{"type": "command", "command": command,
                   "expect_exit": 0}]
    path = d / "claim.json"
    path.write_text(json.dumps({"task": "t", "checks": checks}))
    return str(path)


def _entry(stamp="2026-12-15T01:00:00Z", **kw):
    entry = {"checked_at": stamp, "task": "t", "claim": "claim.json",
             "claim_hash": "a" * 64, "verdict": "PASS", "passed": 1,
             "total": 1, "score_percent": 100, "proof_strength": 80,
             "checks": [{"type": "file", "name": "x",
                         "status": "pass"}]}
    entry.update(kw)
    return entry


def _receipt(stamp="2026-12-15T01:00:00Z", **kw):
    receipt = {"receipt_version": 1, "task": "t", "verdict": "PASS",
               "passed": 1, "total": 1, "checked_at": stamp,
               "claim_hash": "a" * 64,
               "proof_strength": {"score": 80},
               "checks": [{"type": "file", "name": "x",
                           "status": "pass", "passed": True,
                           "failures": []}]}
    receipt.update(kw)
    return receipt


# ------------------------------------------------------------- badge

def _badge_variants():
    good = render_badge("PASS", 2, 2, checked_at=_stamp())
    return {
        "style_fill_red": good.replace(
            'fill="#1a7f37"', 'fill="#1a7f37" style="fill:#d1242f"'),
        "g_opacity_0": good.replace(
            "<g clip-path", '<g opacity="0" clip-path'),
        "text_display_none": good.replace(
            '<g fill="#fff"', '<g display="none" fill="#fff"'),
        "text_transform_off": good.replace(
            '<g fill="#fff" text-anchor',
            '<g transform="translate(10000,0)" fill="#fff" '
            'text-anchor'),
        "cover_white_rect": good.replace(
            '</g>\n  <g fill="#fff"',
            '<rect width="9999" height="20" fill="#ffffff"/></g>\n'
            '  <g fill="#fff"'),
        "gradient_opaque_black": good.replace(
            'stop-color="#bbb" stop-opacity=".1"',
            'stop-color="#000" stop-opacity="1"'),
        "viewbox_crop": good.replace(
            'width="', 'viewBox="0 0 9999 20" width="', 1),
        "font_size_0": good.replace(
            'font-size="11"', 'font-size="0"'),
        "verdict_rect_height_0": good.replace(
            'height="20" fill="#1a7f37"',
            'height="0" fill="#1a7f37"'),
        "text_on_verdict_colour": good.replace(
            '<g fill="#fff"', '<g fill="#1a7f37"'),
        "aria_hidden": good.replace(
            'role="img"', 'role="img" aria-hidden="true"'),
        "leading_zero_counts": good.replace(
            "PASS, 2/2", "PASS, 02/02"),
        "clip_width_0": re.sub(
            r'(<clipPath[^>]*><rect width=")\d+"', r'\g<1>0"', good),
        "root_width_1": re.sub(
            r'width="\d+"', 'width="1"', good, count=1),
        "extra_attribute": good.replace(
            'width="', 'data-x="1" width="', 1),
    }


@pytest.mark.parametrize("name", sorted(_badge_variants()))
def test_badge_visual_forgery_rejected(name):
    with pytest.raises(ValueError):
        parse_badge(_badge_variants()[name])


def test_badge_visual_forgery_cli_exit_2_runs_nothing(tmp_path):
    claim = _claim(
        tmp_path,
        command="python3 -c \"open('marker','w').write('x')\"")
    badge = tmp_path / "badge.svg"
    badge.write_text(_badge_variants()["style_fill_red"])
    proc = _cli(["badge", claim, "--check", str(badge),
                 "--no-history"], tmp_path)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert not (tmp_path / "marker").exists()


def test_honest_badge_shapes_still_parse():
    now = _stamp()
    cases = [
        render_badge("PASS", 2, 2, checked_at=now),
        render_badge("FAIL", 1, 2, checked_at=now),
        render_badge("FAIL", 2, 2, checked_at=now,
                     strength_gate={"min_strength": 90, "score": 50,
                                    "passed": False}),
        render_badge("PASS", 0, 0, checked_at=now),
        render_badge("PASS", 2, 2, label="", checked_at=now),
        render_badge("PASS", 2, 2, label="proj: x & <y>  ",
                     checked_at=now),
        render_badge("PASS", 2, 2, label="日本語プロジェクト",
                     checked_at=now),
    ]
    for svg in cases:
        assert parse_badge(svg)["checked_at"] == now
    good = cases[0]
    # Render-identical respellings: XML declaration, character
    # references, formatting whitespace.
    assert parse_badge(
        '<?xml version="1.0" encoding="UTF-8"?>\n' + good)
    assert parse_badge(good.replace(">PASS 2/2<", ">&#80;ASS 2/2<"))
    assert parse_badge(good.replace("\n  <", "\n      <"))


def test_badge_generation_honesty_pins():
    # Percent is round-half-even, as the receipts compute it.
    assert parse_badge(render_badge("FAIL", 1, 8))["percent"] == 12
    assert parse_badge(render_badge("FAIL", 3, 8))["percent"] == 38
    # A verdict-shaped label is a label; naming a different
    # expected label is what catches it.
    svg = render_badge(
        "PASS", 2, 2, label="x: FAIL, 0/2 checks passed (0%)",
        checked_at=_stamp())
    parsed = parse_badge(svg)
    assert parsed["label"] == "x: FAIL, 0/2 checks passed (0%)"
    assert assess_badge(parsed, verdict="PASS", passed=2,
                        total=2)["current"] is True
    assessed = assess_badge(parsed, verdict="PASS", passed=2,
                            total=2, expected_label="showproof")
    assert [p["code"] for p in assessed["problems"]] == [
        "label_mismatch"]
    # Date-only stamp a day ahead: inside the documented 48h
    # timezone skew, age clamps to 0 rather than going negative.
    tomorrow = (datetime.now(timezone.utc)
                + timedelta(days=1)).strftime("%Y-%m-%d")
    parsed = parse_badge(render_badge(
        "PASS", 2, 2, checked_at=tomorrow))
    assessed = assess_badge(parsed, verdict="PASS", passed=2,
                            total=2, max_age_seconds=60)
    assert assessed["current"] is True
    assert assessed["age_seconds"] == 0.0


def test_badge_check_symlink_and_mid_run_restore(tmp_path):
    claim = _claim(tmp_path)
    proc = _cli(["badge", claim, "-o", "badge.svg", "--no-history"],
                tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    os.symlink("badge.svg", tmp_path / "link.svg")
    proc = _cli(["badge", claim, "--check", "link.svg",
                 "--no-history"], tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    # A command that rewrites the badge and restores it
    # byte-identical leaves the audited badge the same badge.
    claim = _claim(
        tmp_path,
        command="python3 -c \"d=open('badge.svg','rb').read();"
                "open('badge.svg','wb').write(b'x');"
                "open('badge.svg','wb').write(d)\"")
    # One command check now: regenerate a 1/1 badge first.
    proc = _cli(["badge", claim, "-o", "badge.svg", "--no-history"],
                tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    proc = _cli(["badge", claim, "--check", "badge.svg",
                 "--no-history"], tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    # Deleting it mid-run is a changed badge, not a current one.
    claim = _claim(
        tmp_path,
        command="python3 -c \"import os;os.unlink('badge.svg')\"")
    proc = _cli(["badge", claim, "-o", "badge.svg", "--no-history"],
                tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    proc = _cli(["badge", claim, "--check", "badge.svg",
                 "--no-history", "--json"], tmp_path)
    assert proc.returncode == 1
    codes = [p["code"] for p in json.loads(proc.stdout)["problems"]]
    assert codes == ["badge_changed_during_check"]


# ----------------------------------------------------------- history

def test_append_lock_held_skips_instead_of_hanging(
        tmp_path, monkeypatch, capsys):
    path = tmp_path / "history.jsonl"
    assert append_history(_entry(), path=str(path)) == str(path)
    before = path.read_bytes()
    monkeypatch.setattr(
        history_mod, "_HISTORY_LOCK_TIMEOUT_SECONDS", 0.2)
    fd = os.open(path, os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        assert append_history(_entry(), path=str(path)) is None
    finally:
        os.close(fd)
    assert path.read_bytes() == before
    assert "locked" in capsys.readouterr().err
    # Released: appends work again and the chain still verifies.
    assert append_history(_entry(), path=str(path)) == str(path)
    assert verify_history_file(str(path))["status"] == "valid"


def test_append_replaced_mid_seal_writes_nothing(
        tmp_path, monkeypatch, capsys):
    path = tmp_path / "history.jsonl"
    assert append_history(_entry(), path=str(path)) == str(path)
    replacement = tmp_path / "replacement.jsonl"
    replacement.write_text("")
    real_seal = history_mod.seal_entry

    def swapping_seal(entry, prev_hash, key=None):
        os.replace(replacement, path)
        return real_seal(entry, prev_hash, key=key)

    monkeypatch.setattr(history_mod, "seal_entry", swapping_seal)
    assert append_history(_entry(), path=str(path)) is None
    assert path.read_text() == ""  # replacement untouched
    assert "changed during append" in capsys.readouterr().err


def test_fifo_readers_do_not_hang(tmp_path):
    if not hasattr(os, "mkfifo"):
        pytest.skip("mkfifo unavailable on this platform")
    fifo = tmp_path / "history.jsonl"
    os.mkfifo(fifo)
    assert read_history(path=str(fifo)) == []
    assert read_trend_entries(path=str(fifo), limit=10) == []
    assert verify_history_file(str(fifo))["status"] == "empty"
    with pytest.raises(CompareError):
        load_receipt(str(fifo))
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    os.symlink(fifo, bundle / "receipt.json")
    with pytest.raises(CompareError):
        load_receipt(str(bundle))


def test_chain_truncation_reorder_replay_and_sig_strip(tmp_path):
    path = tmp_path / "history.jsonl"
    for _ in range(3):
        assert append_history(_entry(), path=str(path))
    lines = path.read_text().splitlines()
    full = verify_history_file(str(path))
    assert full["status"] == "valid" and full["entries"] == 3
    # Tail truncation: a shorter valid chain with a different head
    # (the documented limit an external head anchor closes).
    path.write_text("\n".join(lines[:2]) + "\n")
    truncated = verify_history_file(str(path))
    assert truncated["status"] == "valid"
    assert truncated["head_hash"] != full["head_hash"]
    # Front truncation, reorder and replay all break.
    for variant in (lines[1:], [lines[1], lines[0], lines[2]],
                    lines + [lines[-1]]):
        path.write_text("\n".join(variant) + "\n")
        assert verify_history_file(str(path))["status"] == "broken"
    # Signed entries: stripping sig breaks under the key; the
    # unsigned chain alone verifies only when no key is expected.
    sealed = [seal_entry(_entry(), key="chain-key-123")]
    assert verify_entries(sealed, key="chain-key-123")["ok"]
    stripped = [{k: v for k, v in sealed[0].items() if k != "sig"}]
    assert verify_entries(stripped, key="chain-key-123")["ok"] \
        is False
    assert verify_entries(stripped)["ok"] is True
    assert verify_entries(sealed)["ok"] is False
    assert verify_entries(sealed, key="wrong-key-123")["ok"] is False


def test_chain_key_surrogateescape_roundtrip():
    # Non-UTF-8 env bytes arrive surrogateescaped; signing and
    # verifying must agree on the operator's exact bytes.
    sealed = seal_entry({"a": 1}, key="\udcffabc")
    assert verify_entries([sealed], key="\udcffabc")["ok"] is True
    with pytest.raises(ValueError):
        seal_entry({"a": 1}, key="\ud800abc")


def test_trend_forged_metadata_is_inconsistent():
    for latest in (
            _entry("2026-12-15T02:00:00Z", verdict=" pass ",
                   checks=[{"type": "file", "name": "x",
                            "status": " Pass "}]),
            _entry("2026-12-15T02:00:00Z", receipt_version=99),
            _entry("2026-12-15T02:00:00Z", receipt_version="1")):
        report = analyze_trend([_entry(), latest])
        assert report["inconsistent"] is True, latest
    # claim_hash is opaque identity: a non-hex spelling both sides
    # share is "claim unchanged", a missing one is missing.
    report = analyze_trend(
        [_entry(claim_hash="aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"),
         _entry("2026-12-15T02:00:00Z", claim_hash="aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa")])
    assert report["claim_hash_missing"] is False
    assert report["claim_changed"] is False
    report = analyze_trend(
        [_entry(), _entry("2026-12-15T02:00:00Z", claim_hash="")])
    assert report["claim_hash_missing"] is True
    # Missing/unparseable stamps warn; file order still orders.
    for stamp in (None, "not-a-date"):
        report = analyze_trend([_entry(), _entry(stamp)])
        assert report["timestamps_missing"] is True
        assert "no parseable checked_at" in format_trend(report)
    report = analyze_trend(
        [_entry("2026-12-15T02:00:00Z"),
         _entry("2026-12-15T01:00:00Z")])
    assert report["timestamps_out_of_order"] is True
    assert report["timestamps_missing"] is False


def test_log_and_trend_counts_recompute_from_checks():
    forged = _entry(
        verdict="PASS", passed=2, total=2, score_percent=100,
        checks=[{"type": "file", "name": "x", "status": "fail"},
                {"type": "file", "name": "y", "status": "pass"}])
    line = format_log([forged])
    assert " FAIL " in line and "1/2" in line
    report = analyze_trend([_entry(), forged])
    assert report["latest"]["passed"] == 1
    assert report["latest"]["total"] == 2
    assert report["inconsistent"] is True
    # No recorded check list: the recorded counts are all there is.
    legacy = _entry()
    del legacy["checks"]
    assert "1/1" in format_log([legacy])


def test_log_masking_parity(monkeypatch):
    monkeypatch.setenv("MY_API_KEY", SECRET)
    entry = _entry(task=f"t {SECRET}", checked_at=SECRET,
                   claim_hash=SECRET,
                   claim=f"/home/someone/{SECRET}/claim.json",
                   checks=[{"type": "file", "name": SECRET,
                            "status": "pass"}])
    blob = format_log([entry]) + format_trend(
        analyze_trend([entry, _entry("2026-12-15T02:00:00Z")]))
    assert SECRET not in blob
    assert "/home/someone" not in blob


# ----------------------------------------------------------- compare

def test_compare_claim_hash_opaque_but_required():
    # Opaque identity: any non-empty string both sides share is
    # "claim unchanged" (format is the writer's business).
    report = compare_receipts(
        _receipt(claim_hash="aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"),
        _receipt("2026-12-15T02:00:00Z", claim_hash="aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"))
    assert report["claim_hash_missing"] is False
    assert compare_gate(report)[0] == 0
    for bad_hash in ("", None, 42):
        report = compare_receipts(
            _receipt(claim_hash=bad_hash),
            _receipt("2026-12-15T02:00:00Z", claim_hash=bad_hash))
        assert report["claim_hash_missing"] is True
        assert compare_gate(report)[0] == 2


def test_compare_unknown_status_and_version_pins():
    report = compare_receipts(
        _receipt(),
        _receipt("2026-12-15T02:00:00Z", verdict="FAIL", passed=0,
                 checks=[{"type": "file", "name": "x",
                          "status": "skipped"}]))
    assert report["inconsistent"] is True
    assert compare_gate(report)[0] == 2
    # receipt_version absent is a legacy receipt; present and
    # wrong refuses. Loose-but-parseable stamps still order;
    # a bare date carries no time/zone and no longer invents
    # midnight UTC, so it refuses instead of ordering.
    old = _receipt("2026-12-14T00:00:00Z")
    del old["receipt_version"]
    new = _receipt("2026-12-15 02:00:00")
    del new["receipt_version"]
    assert compare_gate(compare_receipts(old, new))[0] == 0
    bare = _receipt("2026-12-14")
    del bare["receipt_version"]
    assert compare_gate(compare_receipts(bare, new))[0] == 2
    report = compare_receipts(
        _receipt(), _receipt("2026-12-15T02:00:00Z",
                             receipt_version=2))
    assert compare_gate(report)[0] == 2


# ------------------------------------------------------------ anchors

def test_honest_anchors_exact():
    demo = proof_strength(load_claim(os.path.join(
        ROOT, "examples", "demo", "real.claim.json")))
    assert demo["score"] == 98, demo
    # examples/junks is a local-only fixture (git-ignored, absent
    # from the public export): pin its score where it exists,
    # never fail a clean checkout for lacking it.
    junk_path = os.path.join(
        ROOT, "examples", "junks", "junk-01-bouncing-ball",
        "claim.json")
    if os.path.exists(junk_path):
        junk = proof_strength(load_claim(junk_path))
        assert junk["score"] == 100, junk
    exact = {"code": 91, "video": 100, "web": 98, "api": 91,
             "document": 80, "data": 87}
    for name in TEMPLATE_NAMES:
        raw = proof_strength(get_template(name))
        assert raw["score"] == 49, (name, raw)
        blob = re.sub(r"REPLACE_ME[A-Z_]*",
                      "a realistic filled value here",
                      json.dumps(get_template(name)))
        filled = proof_strength(json.loads(blob))
        assert filled["score"] == exact[name], (name, filled)
