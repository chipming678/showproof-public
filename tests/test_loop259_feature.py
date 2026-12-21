"""Feature round 10 (loop259): `badge --check FILE` staleness audit.

The other candidates already existed (compare/log/doctor --claim/
verify-dir/lint all have --json); a committed badge had no audit at
all -- it stayed green after the evidence broke, with only the date
inside the SVG as a tell. --check re-runs the claim and diffs the
existing badge against that run, with an operator age limit.
"""
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.badge import assess_badge, parse_badge, render_badge  # noqa: E402


def _cli(args, cwd):
    env = dict(os.environ)
    env["PYTHONPATH"] = os.path.abspath(
        os.path.join(os.path.dirname(__file__), "..", "src"))
    return subprocess.run(
        [sys.executable, "-m", "showproof"] + args,
        capture_output=True, text=True, cwd=str(cwd), env=env,
        timeout=60)


def _claim(d, good=True, extra=None):
    (d / "out.txt").write_text("real output here, long enough\n")
    data = {"task": "badge check task", "checks": [
        {"type": "file", "path": "out.txt", "min_bytes": 5},
        {"type": "text", "path": "out.txt",
         "contains": "real output" if good else "not there"}]}
    if extra:
        data.update(extra)
    path = d / "claim.json"
    path.write_text(json.dumps(data))
    return str(path)


def _stamp(delta):
    return (datetime.now(timezone.utc) + delta).strftime(
        "%Y-%m-%dT%H:%M:%SZ")


def _badge(d, verdict="PASS", passed=2, total=2, checked_at=None,
           label="showproof", gate=None, name="badge.svg"):
    svg = render_badge(
        verdict, passed, total, label=label,
        checked_at=checked_at if checked_at is not None
        else _stamp(timedelta(0)),
        strength_gate=gate)
    path = d / name
    path.write_text(svg)
    return str(path)


# ---------------------------------------------------------------- happy

def test_check_current_pass_text_and_json(tmp_path):
    claim = _claim(tmp_path)
    proc = _cli(["badge", claim, "-o", "badge.svg"], tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    proc = _cli(["badge", claim, "--check", "badge.svg"], tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "[current]" in proc.stdout
    proc = _cli(["badge", claim, "--check", "badge.svg", "--json",
                 "--badge-max-age-seconds", "3600"], tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["ok"] is True and payload["current"] is True
    assert payload["verdict"] == "PASS"
    assert payload["badge"]["verdict"] == "PASS"
    assert payload["badge"]["checked_at"]
    assert payload["problems"] == []
    assert payload["badge_max_age_seconds"] == 3600


def test_check_custom_label_only_when_named(tmp_path):
    claim = _claim(tmp_path)
    badge = _badge(tmp_path, label="my project")
    # No --label: any label is accepted.
    proc = _cli(["badge", claim, "--check", badge], tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    proc = _cli(["badge", claim, "--check", badge,
                 "--label", "my project"], tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    proc = _cli(["badge", claim, "--check", badge, "--json",
                 "--label", "other"], tmp_path)
    assert proc.returncode == 1
    codes = [p["code"] for p in json.loads(proc.stdout)["problems"]]
    assert codes == ["label_mismatch"]


def test_check_current_fail_badge_is_honest_but_exit_1(tmp_path):
    claim = _claim(tmp_path, good=False)
    proc = _cli(["badge", claim, "-o", "badge.svg"], tmp_path)
    assert proc.returncode == 1
    proc = _cli(["badge", claim, "--check", "badge.svg", "--json"],
                tmp_path)
    assert proc.returncode == 1
    payload = json.loads(proc.stdout)
    assert payload["current"] is True and payload["ok"] is False
    assert payload["verdict"] == "FAIL" and payload["problems"] == []


# ---------------------------------------------------------------- stale

def test_check_stale_green_after_evidence_breaks(tmp_path):
    claim = _claim(tmp_path)
    badge = _badge(tmp_path)
    (tmp_path / "out.txt").write_text("broken\n")
    proc = _cli(["badge", claim, "--check", badge, "--json"], tmp_path)
    assert proc.returncode == 1
    payload = json.loads(proc.stdout)
    assert payload["current"] is False and payload["ok"] is False
    codes = [p["code"] for p in payload["problems"]]
    assert "verdict_mismatch" in codes
    assert "counts_mismatch" in codes


def test_check_age_limit_missing_and_future_dates(tmp_path):
    claim = _claim(tmp_path)
    old = _badge(tmp_path, checked_at=_stamp(timedelta(days=-2)),
                 name="old.svg")
    proc = _cli(["badge", claim, "--check", old], tmp_path)
    assert proc.returncode == 0, proc.stdout  # no limit, still true
    proc = _cli(["badge", claim, "--check", old, "--json",
                 "--badge-max-age-seconds", "3600"], tmp_path)
    assert proc.returncode == 1
    payload = json.loads(proc.stdout)
    assert [p["code"] for p in payload["problems"]] == ["badge_too_old"]
    assert payload["age_seconds"] > 3600

    undated = tmp_path / "undated.svg"
    undated.write_text(render_badge("PASS", 2, 2))
    proc = _cli(["badge", claim, "--check", str(undated), "--json"],
                tmp_path)
    assert proc.returncode == 1
    assert [p["code"] for p in json.loads(proc.stdout)["problems"]] \
        == ["missing_checked_at"]

    future = _badge(tmp_path, checked_at=_stamp(timedelta(days=1)),
                    name="future.svg")
    proc = _cli(["badge", claim, "--check", future, "--json",
                 "--badge-max-age-seconds", "999999"], tmp_path)
    assert proc.returncode == 1
    assert [p["code"] for p in json.loads(proc.stdout)["problems"]] \
        == ["checked_at_in_future"]


def test_check_strength_gate_must_match(tmp_path):
    claim = _claim(tmp_path)
    proc = _cli(["badge", claim, "-o", "badge.svg",
                 "--min-strength", "100"], tmp_path)
    assert proc.returncode in (0, 1)
    # Same gate: current (exit mirrors the gated verdict).
    proc = _cli(["badge", claim, "--check", "badge.svg", "--json",
                 "--min-strength", "100"], tmp_path)
    payload = json.loads(proc.stdout)
    assert payload["current"] is True, payload
    assert proc.returncode == (0 if payload["verdict"] == "PASS" else 1)
    # Gate dropped or moved: the badge was earned under another bar.
    for extra in ([], ["--min-strength", "99"]):
        proc = _cli(["badge", claim, "--check", "badge.svg", "--json"]
                    + extra, tmp_path)
        assert proc.returncode == 1
        codes = [p["code"]
                 for p in json.loads(proc.stdout)["problems"]]
        assert "strength_gate_mismatch" in codes


def test_check_badge_rewritten_mid_run_is_caught(tmp_path):
    (tmp_path / "out.txt").write_text("real output here\n")
    claim = tmp_path / "claim.json"
    claim.write_text(json.dumps({"task": "t", "checks": [
        {"type": "command",
         "command": "python3 -c \"open('badge.svg','a').write(' ')\"",
         "expect_exit": 0}]}))
    badge = _badge(tmp_path, passed=1, total=1)
    proc = _cli(["badge", str(claim), "--check", badge, "--json"],
                tmp_path)
    assert proc.returncode == 1
    codes = [p["code"] for p in json.loads(proc.stdout)["problems"]]
    assert codes == ["badge_changed_during_check"]


def test_check_no_commands_safe_mode_blocks(tmp_path):
    (tmp_path / "out.txt").write_text("real output here\n")
    claim = tmp_path / "claim.json"
    claim.write_text(json.dumps({"task": "t", "checks": [
        {"type": "command",
         "command": "python3 -c \"open('marker','w').write('x')\"",
         "expect_exit": 0}]}))
    proc = _cli(["badge", str(claim), "-o", "badge.svg"], tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    (tmp_path / "marker").unlink()
    proc = _cli(["badge", str(claim), "--check", "badge.svg",
                 "--no-commands", "--json"], tmp_path)
    assert proc.returncode == 1
    assert not (tmp_path / "marker").exists()  # never executed
    payload = json.loads(proc.stdout)
    assert payload["verdict"] == "FAIL"
    assert "verdict_mismatch" in [
        p["code"] for p in payload["problems"]]


# ---------------------------------------------------------------- usage

def test_check_usage_errors_run_nothing(tmp_path):
    (tmp_path / "out.txt").write_text("real output here\n")
    claim = tmp_path / "claim.json"
    claim.write_text(json.dumps({"task": "t", "checks": [
        {"type": "command",
         "command": "python3 -c \"open('marker','w').write('x')\"",
         "expect_exit": 0}]}))
    badge = _badge(tmp_path, passed=1, total=1)
    bad = [
        ["badge", str(claim), "--check", badge, "-o", "new.svg"],
        ["badge", str(claim), "--check", badge, "--bundle", "b"],
        ["badge", str(claim), "--check", badge, "--exit-zero"],
        ["badge", str(claim), "--json"],
        ["badge", str(claim), "--badge-max-age-seconds", "60"],
        ["badge", str(claim), "--check", ""],
        ["badge", str(claim), "--check", badge,
         "--badge-max-age-seconds", "nan"],
        ["badge", str(claim), "--check", badge,
         "--badge-max-age-seconds", "-1"],
        ["badge", str(claim), "--check", badge,
         "--badge-max-age-seconds", "1_000"],
        ["badge", str(claim), "--check", badge,
         "--badge-max-age-seconds", "+5"],
        ["badge", str(claim), "--check", "missing.svg"],
        ["badge", str(claim), "--check", str(tmp_path)],
    ]
    for args in bad:
        proc = _cli(args, tmp_path)
        assert proc.returncode == 2, (args, proc.stdout, proc.stderr)
    assert not (tmp_path / "marker").exists()
    assert not (tmp_path / "new.svg").exists()


def test_check_malformed_badges_are_exit_2(tmp_path):
    claim = _claim(tmp_path)
    good = render_badge("PASS", 2, 2, checked_at=_stamp(timedelta(0)))
    variants = {
        "not-svg.svg": "hello",
        "doctype.svg": '<!DOCTYPE svg [<!ENTITY x "y">]>' + good,
        "script.svg": good.replace(
            "</svg>", "<script>alert(1)</script></svg>"),
        # Green title, red fill: colour and verdict disagree.
        "colour.svg": good.replace("#1a7f37", "#d1242f"),
        # Visible value disagrees with the title.
        "text.svg": good.replace(">PASS 2/2<", ">FAIL 0/2<"),
        # Percent lies about the counts.
        "percent.svg": good.replace("(100%)", "(50%)"),
        # Aria-label disagrees with the title.
        "aria.svg": good.replace(
            'aria-label="showproof: PASS',
            'aria-label="showproof: FAIL'),
        "huge.svg": good + " " * 300000,
    }
    for name, svg in variants.items():
        path = tmp_path / name
        path.write_text(svg)
        proc = _cli(["badge", claim, "--check", str(path)], tmp_path)
        assert proc.returncode == 2, (name, proc.stdout, proc.stderr)


def test_check_fifo_badge_does_not_hang(tmp_path):
    if not hasattr(os, "mkfifo"):
        pytest.skip("mkfifo unavailable on this platform")
    claim = _claim(tmp_path)
    fifo = tmp_path / "badge.svg"
    os.mkfifo(fifo)
    proc = _cli(["badge", claim, "--check", str(fifo)], tmp_path)
    assert proc.returncode == 2


def test_check_history_must_not_overwrite_badge(tmp_path):
    claim = _claim(tmp_path)
    badge = _badge(tmp_path)
    before = (tmp_path / "badge.svg").read_bytes()
    proc = _cli(["badge", claim, "--check", badge,
                 "--history-file", badge], tmp_path)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert (tmp_path / "badge.svg").read_bytes() == before


# ---------------------------------------------------------------- masking

def test_check_masks_secrets_in_label_and_path(tmp_path):
    secret = "supersecretvalue123"
    claim = _claim(tmp_path, extra={"task": f"api_key={secret}"})
    # Hand-committed badge whose label is the bare claim secret
    # (rendered with that label so its geometry is a real badge's;
    # a text-swapped label keeps the old widths and is malformed
    # under the exact-structure parse, loop265).
    svg = render_badge("PASS", 2, 2, label=secret,
                       checked_at=_stamp(timedelta(0)))
    path = tmp_path / f"api_key={secret}.svg"
    path.write_text(svg)
    for extra in (["--json"], []):
        proc = _cli(["badge", claim, "--check", str(path)] + extra,
                    tmp_path)
        # Silent secret scan FAILs the credential-bearing claim;
        # the secret stays masked in badge-check output.
        assert proc.returncode == 1, proc.stdout + proc.stderr
        assert secret not in proc.stdout
        assert secret not in proc.stderr


# ---------------------------------------------------------------- units

def test_parse_and_assess_units():
    svg = render_badge(
        "FAIL", 2, 2, label="proj: x", checked_at="2026-12-14",
        strength_gate={"min_strength": 90, "score": 50,
                       "passed": False})
    parsed = parse_badge(svg)
    assert parsed["label"] == "proj: x"
    assert parsed["strength_gate"] == {
        "min_strength": 90, "score": 50, "passed": False}
    now = datetime(2026, 12, 15, tzinfo=timezone.utc)
    # Age exactly at the limit passes; one second over fails.
    assessed = assess_badge(
        parsed, verdict="FAIL", passed=2, total=2,
        strength_gate=parsed["strength_gate"],
        max_age_seconds=86400, now=now)
    assert assessed["current"] is True
    assert assessed["age_seconds"] == 86400
    assessed = assess_badge(
        parsed, verdict="FAIL", passed=2, total=2,
        strength_gate=parsed["strength_gate"],
        max_age_seconds=86399, now=now)
    assert [p["code"] for p in assessed["problems"]] == ["badge_too_old"]
    with pytest.raises(ValueError):
        parse_badge(svg.replace("FAIL, 2/2", "PASS, 2/2"))
    with pytest.raises(ValueError):
        parse_badge(b"\xff\xfe not utf-8")


def test_completions_offer_check_flags():
    from showproof.cli import build_parser
    from showproof.completions import generate_completion
    for shell in ("bash", "zsh", "fish"):
        script = generate_completion(shell, build_parser())
        assert "--check" in script, shell
        assert "--badge-max-age-seconds" in script, shell
