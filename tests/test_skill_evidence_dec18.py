"""Dec 18 skill round, worker 2: weak-evidence guidance.

Pins the recipes' rules against arbitrary min_bytes / single
contains as sole evidence, and verifies every fenced JSON example
in those recipes against the real claim schema (field names from
src/showproof/claim.py) and the real linter: full example claims
lint clean once the commit-sha placeholder is filled, single-check
fragments warn only for being fragments.
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.claim import _COMMON, _FIELDS, parse_claim  # noqa: E402
from showproof.explain import lint_claim  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")
RECIPES = ("code", "checks", "document")


def _text(name):
    path = os.path.join(
        ROOT, "skills", "showproof", "recipes", name + ".md")
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def _norm(name):
    return re.sub(r"\s+", " ", _text(name)).lower()


def _examples():
    """(recipe, index, parsed JSON, is_full_claim) per fenced block."""
    out = []
    for name in RECIPES:
        blocks = re.findall(r"```json\n(.*?)```", _text(name), re.S)
        for i, block in enumerate(blocks):
            out.append((name, i, json.loads(block), block))
    return out


def _checks_of(data):
    return data["checks"] if "checks" in data else [data]


# ------------------------------------------------------------ guidance

def test_checks_recipe_weak_evidence_rules():
    text = _norm("checks")
    for phrase in (
        "weak evidence: size and one needle are not proof",
        "what cheapest fake passes each check",
        "padded stub",
        # arbitrary min_bytes
        "`min_bytes` is a truncation guard only",
        "never invent a round number (100/500/1000)",
        "measure the finished artifact",
        "about 80%",
        "padding with comments, whitespace, repeated lines, or junk "
        "bytes passes size alone",
        "omit `min_bytes`",
        # single contains
        "a single `contains` is the same trap",
        "list of distinctive needles from different parts or "
        "behaviours",
        "prefer the typed check over grepping",
        "`sha256` pins exact bytes only when exact bytes are the claim",
        # stronger command checks
        "runs the entry point a user runs, on known input",
        "derived count, total, filename, or row",
        "never `echo`/`printf`/`grep` the needle into existence",
        # independent recount
        "independent recount",
        "derived by a second route from the source, never copied "
        "from the artifact, readme, or program output",
        "exits non-zero on mismatch",
        "hardcoded echo, not a recount",
        "derive first, then pin",
        # quality never drops to fit a check
        "strengthen the check, never flatten the work",
    ):
        assert phrase in text, phrase


def test_code_recipe_evidence_strength():
    text = _norm("code")
    for phrase in (
        "`min_bytes: 500` is not a default",
        "measure, floor ~80%",
        "a lone `\"contains\": \"def export_csv\"` passes a stub",
        "distinctive needles per behaviour",
        "static text never proves code runs",
        "derives from input, not the program's own output",
        "`min_tests_passed` = measured suite size",
        "what cheapest fake passes",
    ):
        assert phrase in text, phrase


def test_document_recipe_readme_numbers_and_recount():
    text = _norm("document")
    for phrase in (
        "every readme number, not just the headline",
        "inventory the digits in readme",
        "each repeated number its own `consistent_values` entry",
        "same label wording in readme and the other file",
        "pin each `value` from the source or an independent recount, "
        "never copied out of readme itself",
        "exits non-zero on mismatch",
        "hardcoded echo of the report",
        "a number that appears only in readme cannot cross-check",
        "derive it with a recount/`json`/`data` check, or delete "
        "the number",
        # padding / stub resistance
        "floors are measured, not invented",
        "never a round guess",
        "padded stub, copied paragraph, repeated rows, or "
        "heading-only shell must fail something",
        "distinct-id recount catches repeated rows",
    ):
        assert phrase in text, phrase


# ------------------------------------------------- examples vs schema

def test_example_json_fields_exist_in_schema():
    examples = _examples()
    assert examples, "no fenced JSON examples found"
    for name, i, data, _block in examples:
        for check in _checks_of(data):
            ctype = check.get("type")
            assert ctype in _FIELDS, (name, i, ctype)
            unknown = set(check) - _FIELDS[ctype] - _COMMON
            assert not unknown, (name, i, ctype, unknown)
            for entry in check.get("consistent_values") or []:
                assert set(entry) <= {"label", "files", "pattern",
                                      "value"}, (name, i, entry)
        # Real schema validation, fragments wrapped as one-check claims.
        claim = data if "checks" in data else {
            "task": "example task", "claim": "example done",
            "checks": [data]}
        parse_claim(claim)


def test_full_example_claims_lint_clean():
    full = [(n, i, d, b) for n, i, d, b in _examples()
            if "checks" in d]
    assert {n for n, _i, _d, _b in full} == {"code", "document"}
    for name, i, _data, block in full:
        # The one placeholder a reader must fill with their own sha.
        filled = block.replace(
            "REPLACE_ME_COMMIT_SHA",
            "9f2c41ab7e03d5f81a6c2b4907de13f5a8c6b201")
        warnings = lint_claim(parse_claim(json.loads(filled)))
        # Inline requirements slot (r3-12 sequence): the
        # self-declared cap-89 warning is the guidance, not drift;
        # a person-pinned manifest removes it.
        warnings = [w for w in warnings
                    if "requirements are declared in the claim itself"
                    not in w["message"]]
        # Light-shaped examples (exactly file + command, the
        # `check --light` route) are judged at gate 50: the
        # under-80 warning is expected, nothing else may warn.
        if sorted(str(c.get("type")) for c in _checks_of(_data)
                  if isinstance(c, dict)) == ["command", "file"]:
            warnings = [w for w in warnings
                        if "under the --min-strength 80"
                        not in w["message"]]
        assert warnings == [], (name, i, warnings)


def test_fragment_examples_warn_only_as_fragments():
    allowed = ("only one check", "generated output",
               "proof strength")
    fragments = [(n, i, d) for n, i, d, _b in _examples()
                 if "checks" not in d]
    assert fragments
    for name, i, data in fragments:
        claim = {"task": "example task", "claim": "example done",
                 "checks": [data]}
        for warning in lint_claim(parse_claim(claim)):
            assert any(a in warning["message"] for a in allowed), (
                name, i, warning)


def test_no_weak_evidence_shape_in_examples():
    for name, i, data, _block in _examples():
        for check in _checks_of(data):
            # min_bytes never stands alone in an example.
            if check.get("min_bytes") is not None:
                contains = check.get("contains")
                assert isinstance(contains, list) \
                    and len(contains) >= 2, (name, i, check)
            # No single-needle contains / stdout_contains examples.
            for field in ("contains", "stdout_contains"):
                if field in check:
                    assert isinstance(check[field], list) \
                        and len(check[field]) >= 2, (
                            name, i, field, check)
            if check.get("min_tests_passed") is not None:
                assert check["min_tests_passed"] > 1, (name, i, check)


def test_document_example_covers_readme_numbers_with_recount():
    doc = next(d for n, _i, d, _b in _examples()
               if n == "document" and "checks" in d)
    document = next(c for c in doc["checks"]
                    if c["type"] == "document")
    entries = document["consistent_values"]
    assert len(entries) >= 2
    for entry in entries:
        assert "README.md" in entry["files"], entry
        assert "value" in entry, entry
    recount = [c for c in doc["checks"] if c["type"] == "command"
               and "recount" in c["command"]]
    assert recount and recount[0]["expect_exit"] == 0


def test_linter_agrees_weak_shape_is_weak():
    """Negative control: the shape the guidance bans really warns."""
    weak = {"claim": "export done", "max_age_seconds": 86400,
            "checks": [
                {"type": "file", "path": "src/export.py",
                 "min_bytes": 500},
                {"type": "text", "path": "README.md",
                 "contains": "Summary"}]}
    messages = [w["message"] for w in lint_claim(parse_claim(weak))]
    assert any("size only" in m and "padding a stub" in m
               for m in messages), messages
    assert any("proof strength" in m and "weak" in m
               for m in messages), messages
