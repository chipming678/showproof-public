"""Loop-298 settle: Arabic-digit canon equivalence verdict.

Reported failure: test_loop224_perf::test_canon_equivalence_table
expected canon("١٢٣") == ("str", "١٢٣") but got ("num", "123"),
still failing on rerun in settle291, blamed on data r11
(loop282, distinct canon precision).

Verdict: the TEST was stale, the code is right -- and r11 did
not do it. Loop224's table pinned the canon of its day
(equivalence vs the pre-fold canon). Loop250 (data round 10,
after 224) deliberately made lookalike respellings count once
for distinct-row counting: its docstring lists "fullwidth/
Arabic-Indic digits" among the respellings that let one record
copied many ways PASS a gutted dataset, and
test_canon_lookalike_respellings_count_once pins id "١" ==
id 1. _canon_fold maps every Unicode Nd (decimal digit) char
to its digit value, so "١٢٣" is the number 123 canonically.
Loop250 changed the semantics on purpose but never updated
loop224's table; loop282 only fixed Decimal precision and
grouped numerals on top.

Why folding is the right side, per data-check semantics:
- Distinct counting is anti-gaming, not identity: case,
  leading zeros, "1.0" vs 1, grouped "1,000", Cyrillic
  homoglyphs and date respellings already fold. An
  Arabic-Indic respelling is the same class -- without the
  fold, 50 copies of one record in 50 digit scripts count
  as 50 distinct rows.
- The distinct floor is computed from the same canon, so a
  legit dataset whose rows differ only by digit script
  still passes its own scaffolded claim (with a lower
  floor); the fold cannot false-fail honest data.
- Schema pin: _canon_key folds the same way ("col١" ==
  "col1"), exactly like case; a rename still fails overall
  via the data check's exact column claim.
- Type inference is the deliberate asymmetry: column_types
  stays ASCII-only ("١٢٣" is a string, not an int), same as
  grouped "1,000" folding in canon but not proving number.
  Canon answers "same record respelled?", types answer
  "literal ASCII shape?".

Fix: loop224's table entry updated to ("num", "123") with a
pointer here. No code change. These tests pin the decision
and its bounds (genuinely different values stay distinct;
non-Nd numerals are not folded into numbers).
"""
import json
import os
import re
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import _value_matches_type, run_check  # noqa: E402
from showproof.claim import load_claim  # noqa: E402
from showproof.scaffold import _canon_key, _canon_value, \
    scaffold_from_artifact  # noqa: E402
from showproof.strength import proof_strength  # noqa: E402
from showproof.templates import TEMPLATE_NAMES, get_template  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")


def _tmp():
    return tempfile.mkdtemp(prefix="showproof-loop298-settle-")


def _write(directory, name, content):
    path = os.path.join(directory, name)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(content)
    return path


def _scaffold(directory, name, content):
    path = _write(directory, name, content)
    claim = scaffold_from_artifact(
        path, os.path.join(directory, "claim.json"), task="t")
    own = [run_check(check, base_dir=directory).passed
           for check in claim["checks"]]
    assert all(own), (name, own)
    return claim


def _after(directory, name, claim, content):
    _write(directory, name, content)
    return [(check["type"],
             run_check(check, base_dir=directory).passed)
            for check in claim["checks"]]


# ------------------------------------------------------- the fold --

def test_other_script_decimal_digits_are_the_number():
    # Arabic-Indic, Extended Arabic-Indic (Persian), Devanagari,
    # Bengali, Thai, fullwidth, mathematical: all Nd, all 123.
    for spelling in ("١٢٣", "۱۲۳", "१२३", "১২৩", "๑๒๓",
                     "１２３", "𝟙𝟚𝟛", "123", "0123", "+123",
                     "123.0"):
        assert _canon_value(spelling) == ("num", "123"), spelling
        assert _canon_value(spelling) == _canon_value(123), spelling
    # Mixed scripts and the other numeric shapes fold too.
    assert _canon_value("1٢٣") == ("num", "123")
    assert _canon_value("-١٢٣") == ("num", "-123")
    assert _canon_value("١٢٣.٥") == ("num", "123.5")
    assert _canon_value("١,٠٠٠") == _canon_value("1,000")
    assert _canon_value("٢٠٢٦-٠١-٠١") == ("date", "2026-01-01")
    # Embedded in a string / column name it folds in place.
    assert _canon_value("person١") == _canon_value("person1")
    assert _canon_key("col١") == _canon_key("col1") == "col1"


def test_genuinely_different_values_stay_distinct():
    assert _canon_value("١٢٤") != _canon_value("123")
    assert _canon_value("١٢٣٤") != _canon_value("123")
    assert _canon_value("person٢") != _canon_value("person1")
    assert _canon_value("١٢٣a") != _canon_value("123")
    # Bounds: only Nd digit values fold. A vulgar fraction, a
    # Roman numeral and a CJK numeral are not numbers here.
    assert _canon_value("½") != _canon_value("0.5")
    assert _canon_value("Ⅻ") != _canon_value("12")
    assert _canon_value("四") != _canon_value("4")


def test_type_inference_stays_ascii_only():
    # The asymmetry is deliberate (loop250 pins it for int):
    # canon folds respellings, column_types judges literal
    # shape -- same as grouped "1,000".
    for spelling in ("١٢٣", "１２３", "1,000"):
        assert not _value_matches_type(spelling, "int", "csv")
        assert not _value_matches_type(spelling, "number", "csv")
        assert _value_matches_type(spelling, "string", "csv")
    assert not _value_matches_type("٢٠٢٦-٠١-٠١", "date", "csv")


# ------------------------------------------------- distinct floor --

def test_arabic_respelled_copies_fail_distinct_floor():
    d = _tmp()
    rows = [{"id": i, "name": f"person{i}"} for i in range(10)]
    claim = _scaffold(
        d, "a.jsonl",
        "\n".join(json.dumps(r) for r in rows) + "\n")
    # One record, respelled across digit scripts / shapes.
    copies = [
        {"id": 0, "name": "person0"},
        {"id": "٠", "name": "person٠"},
        {"id": "۰", "name": "person۰"},
        {"id": "०", "name": "person०"},
        {"id": "０", "name": "PERSON0"},
    ] * 2
    after = _after(d, "a.jsonl", claim,
                   "\n".join(json.dumps(r) for r in copies) + "\n")
    assert ("command", False) in after, after


def test_legit_arabic_digit_dataset_passes_own_scaffold():
    # Floor comes from the same canon: honest Arabic-Indic
    # data scaffolds and passes its own claim, and rows that
    # differ only by digit script lower the floor instead of
    # false-failing.
    d = _tmp()
    rows = [{"id": "١٢٣", "name": "person١"},
            {"id": "123", "name": "person1"},
            {"id": "١٢٤", "name": "person٢"},
            {"id": "١٢٥", "name": "person٣"}]
    _scaffold(d, "a.jsonl",
              "\n".join(json.dumps(r) for r in rows) + "\n")


# ------------------------------------------------------------ anchors --

def test_anchors_unchanged():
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
    # junk-30's 94 is the videofix sfx score (loop217 pins it),
    # not proof strength; no code changed here, so it cannot
    # drift from this settle.
    exact = {"code": 91, "video": 100, "web": 98, "api": 91,
             "document": 80, "data": 87}
    for name in TEMPLATE_NAMES:
        assert proof_strength(get_template(name))["score"] == 49
        blob = re.sub(r"REPLACE_ME[A-Z_]*",
                      "a realistic filled value here",
                      json.dumps(get_template(name)))
        assert proof_strength(json.loads(blob))["score"] \
            == exact[name], name
