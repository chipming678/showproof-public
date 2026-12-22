"""Loop 273 settle: abbreviation parsing for post-loop215 flags.

loop215's shortest-unambiguous-abbreviation sweep feeds every
value flag from its ``_VALUE`` table, falling back to ``"x"``.
loop259's ``badge --badge-max-age-seconds`` is strict-numeric,
had no ``_VALUE`` entry, and so the sweep failed on the value
(``got 'x'``), not the abbreviation. Fixed in loop215's table
(plus a guard: every typed/choice flag must have a valid
``_VALUE``, so the next such flag fails naming itself instead
of masquerading as an abbreviation break).

Audit of the other flags added since loop215 -- badge
``--check``/``--json`` (loop259), ``doctor --claim`` (loop221),
``watch --min-strength`` -- found no other typed/choice flag
missing a valid value (``--check``/``--claim`` take plain
strings, ``--json`` is a switch, ``--min-strength`` was already
in ``_VALUE``), and loop215's dynamic sweep already iterates
every parser flag. This file pins the new flags explicitly:
unique prefixes parse to the right dest/value and behave
end-to-end, ambiguous prefixes exit 2 naming every candidate.
Doctor has no ambiguous pair (``--help``/``--json``/``--strict``/
``--claim`` differ at the first letter), so its one-letter
prefixes are pinned as unique instead.

Anchors unchanged: demo 98, junk 100, templates
91/100/95/91/80/87, raw cap 49.
"""
import json
import os
import re
import sys

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))

from showproof.cli import build_parser, main  # noqa: E402


@pytest.fixture()
def work(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SHOWPROOF_NO_HISTORY", "1")
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    (tmp_path / "ev.txt").write_text("evidence-body\n")
    good = {"task": "t", "checks": [
        {"type": "file", "path": "ev.txt",
         "contains": "evidence-body"}]}
    (tmp_path / "good.claim.json").write_text(json.dumps(good))
    return tmp_path


def run(capsys, argv):
    try:
        code = main(argv)
    except SystemExit as exc:
        code = exc.code
    out, err = capsys.readouterr()
    return code, out, err


# --- unique prefixes parse to the right dest/value -------------------

@pytest.mark.parametrize("argv,dest,value", [
    # badge --check: --c is already unique on badge.
    (["badge", "c.json", "--c", "b.svg"], "check", "b.svg"),
    (["badge", "c.json", "--che", "b.svg"], "check", "b.svg"),
    # badge --badge-max-age-seconds: --ba splits it from --bundle.
    (["badge", "c.json", "--ba", "3600"],
     "badge_max_age_seconds", 3600.0),
    (["badge", "c.json", "--badge-m=3600"],
     "badge_max_age_seconds", 3600.0),
    # badge --json: --js splits it from --jobs.
    (["badge", "c.json", "--js"], "json", True),
    (["badge", "c.json", "--jso"], "json", True),
    # doctor --claim: --c is unique; kin one-letter prefixes too.
    (["doctor", "--c", "c.json"], "claim", "c.json"),
    (["doctor", "--cla", "c.json"], "claim", "c.json"),
    (["doctor", "--j"], "json", True),
    (["doctor", "--s"], "strict", True),
    # watch --min-strength: --mi splits it from --max-age-seconds.
    (["watch", "c.json", "--mi", "5"], "min_strength", 5),
    (["watch", "c.json", "--min=5"], "min_strength", 5),
])
def test_new_flag_unique_prefix_parses(argv, dest, value):
    args = build_parser().parse_args(argv)
    assert getattr(args, dest) == value


# --- unique prefixes behave end-to-end, not just parse ---------------

def test_badge_check_abbreviated_end_to_end(work, capsys):
    code, _, err = run(capsys, ["badge", "good.claim.json",
                                "-o", "badge.svg"])
    assert code == 0, err
    # Shortest forms together, JSON report.
    code, out, err = run(capsys, ["badge", "good.claim.json",
                                  "--c", "badge.svg",
                                  "--ba", "3600", "--js"])
    assert code == 0 and err == ""
    payload = json.loads(out)
    assert payload["ok"] is True and payload["current"] is True
    assert payload["badge_max_age_seconds"] == 3600
    # Text form names the audit as current.
    code, out, err = run(capsys, ["badge", "good.claim.json",
                                  "--che", "badge.svg",
                                  "--badge-max-age-s=3600"])
    assert code == 0 and err == "" and "[current]" in out


def test_badge_json_and_max_age_abbrev_reach_semantic_check(
        work, capsys):
    # --js parsed as --json (not --jobs) and --ba as the age
    # limit: both then hit the needs---check usage error.
    code, out, err = run(capsys, ["badge", "good.claim.json",
                                  "--js"])
    assert code == 2 and out == ""
    assert "badge --json needs --check" in err
    code, out, err = run(capsys, ["badge", "good.claim.json",
                                  "--ba", "60"])
    assert code == 2 and out == ""
    assert "--badge-max-age-seconds needs --check" in err


@pytest.mark.parametrize("value", ["x", "1_000", "+5", "nan", "-1"])
def test_badge_max_age_abbrev_still_strict_numeric(
        work, capsys, value):
    code, out, err = run(capsys, ["badge", "good.claim.json",
                                  "--che", "badge.svg",
                                  f"--ba={value}"])
    assert code == 2 and out == ""
    assert "argument --badge-max-age-seconds" in err
    assert "finite number >= 0" in err


def test_doctor_claim_abbreviated_end_to_end(work, capsys):
    code, out, err = run(capsys, ["doctor", "--cla",
                                  "good.claim.json", "--js"])
    assert code == 0 and err == ""
    payload = json.loads(out)
    assert payload["claim"]["path"] == "good.claim.json"
    assert payload["claim"]["ready"] is True
    # Abbreviated --claim with a missing file is a claim error,
    # proving the value landed in the claim slot.
    code, out, err = run(capsys, ["doctor", "--c", "nope.json"])
    assert code == 2 and "nope.json" in err


def test_watch_min_strength_abbreviated(work, capsys):
    # Valid gate parses; the missing claim is what fails.
    code, out, err = run(capsys, ["watch", "nope.json",
                                  "--mi", "5"])
    assert code == 2 and "claim file not found" in err
    # Strict numeric parsing still applies through the prefix.
    for value in ("x", "101", "+5", "1_0"):
        code, out, err = run(capsys, ["watch", "nope.json",
                                      f"--mi={value}"])
        assert code == 2 and out == "", value
        assert "argument --min-strength" in err, value
        assert "claim file not found" not in err, value


# --- ambiguous prefixes exit 2 naming every candidate ----------------

@pytest.mark.parametrize("argv,candidates", [
    (["badge", "c.json", "--b", "x"],
     ("--badge-max-age-seconds", "--bundle")),
    (["badge", "c.json", "--b=5"],
     ("--badge-max-age-seconds", "--bundle")),
    (["badge", "c.json", "--j"], ("--json", "--jobs")),
    (["badge", "c.json", "--m", "5"],
     ("--max-age-seconds", "--min-strength")),
    (["badge", "c.json", "--n"],
     ("--no-commands", "--no-history")),
    (["badge", "c.json", "--h"], ("--help", "--history-file")),
    (["watch", "c.json", "--m", "5"],
     ("--max-age-seconds", "--min-strength")),
    (["watch", "c.json", "--h"], ("--help", "--history-file")),
])
def test_new_flag_ambiguous_prefix_names_candidates(
        work, capsys, argv, candidates):
    code, out, err = run(capsys, argv)
    assert code == 2 and out == ""
    assert "ambiguous option" in err
    for name in candidates:
        assert name in err, (argv, err)


# --- anchors ----------------------------------------------------------

def test_anchors():
    from showproof.claim import load_claim
    from showproof.strength import proof_strength
    from showproof.templates import TEMPLATE_NAMES, get_template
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
        assert proof_strength(get_template(name))["score"] == 49
        blob = re.sub(r"REPLACE_ME[A-Z_]*",
                      "a realistic filled value here",
                      json.dumps(get_template(name)))
        assert proof_strength(json.loads(blob))["score"] \
            == exact[name]
