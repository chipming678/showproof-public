"""Settle round 248: schema/runtime parity + split-email masking.

Item 1: loop2's boundary-parity test failed on video
aspect_ratio -- its exemption pinned the old string-only
pattern while the schema had gained the number branch and
zero-component rejection. Test-wrong in shape, but updating
the exemption would have hidden real drift: the schema
pattern's ECMA \\d/\\s and the runtime's Python \\d/\\s
disagreed (Arabic-Indic digits loaded, \\x85 around the colon
loaded but schema-rejected, \\ufeff the reverse), and the
number branch had no float-max bound. aspect_ratio now has
real probes in loop2; runtime digits/whitespace are explicit
and the schema pattern spells nonzero components, the
Python-whitespace class and a (?![\\s\\S]) end anchor, with
maximum = float max on the number branch. Sibling exemptions
audited the same way: sha256/git refs/codecs gained probes
(trailing-newline and whitespace-set boundaries), the
nonblank \\S pattern became the explicit non-Python-
whitespace class everywhere (ECMA \\S accepted \\x85 paths
the runtime calls blank and rejected \\ufeff paths it
accepts), and what remains exempt is runtime-only stricter
(NUL paths, invisible-only needles, archive glob rules, url
host/port parser rules noted in the schema descriptions,
regex compile/trivial guards, non-JSON inline values).

Item 2: the settle236 residual -- a fullwidth split email
("jane \\uff20 realmail.io" with fullwidth local part) stayed
readable because the whitespace-split gate needed ASCII @.
Split/respelled email masking is the documented promise
(README/SKILL: split or respelled spellings included), so
the gate, the fold suspicion and _dropped_email_span now
know every @/dot lookalike (NFKD folds: small/fullwidth
commercial at, one dot leader, small/fullwidth full stop;
plus ideographic full stops, which resolvers read as "."),
including domain/local dot splits with a glued @
("jane@realmail . io" leaked too, ASCII included). Honest
prose rules from settle236 hold: cross whitespace only
touching @/dot, never past a complete domain, dotless
domain (mention) refused -- and a sentence terminator glued
to the preceding word ("Done. Jane @ realmail.io") is no
longer crossed into the local part. Probing found one more
glue leak: the greedy dropped match ate a second split
address into its domain, so only the first masked (a
refused mention hid a later real address entirely); the
PII scan now resumes after the trimmed span / refused @.

Anchors exact: demo 98, junk 100, filled templates
91/100/95/91/80/87, raw cap 49.
"""
import json
import os
import re
import sys

import pytest

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "src"))

from showproof import report, strength  # noqa: E402
from showproof.claim import ClaimError, load_claim, parse_claim  # noqa: E402
from showproof.strength import proof_strength  # noqa: E402
from showproof.templates import TEMPLATE_NAMES, get_template  # noqa: E402


def _aspect(value):
    return parse_claim({"task": "t", "checks": [
        {"type": "video", "path": "v.mp4",
         "aspect_ratio": value}]})


# ------------------------------------------------- aspect parity --

@pytest.mark.parametrize("value", [
    "9:16", "0.5:16", "9:0.5", "00.10:16", "9 : 16",
    "9\x85:\x8516", "9\u00a0:16", 1, 0.5625, 10 ** 308,
    1.7976931348623157e308,
])
def test_aspect_accepted_both_sides(value):
    assert _aspect(value).checks


@pytest.mark.parametrize("value", [
    "0:16", "9:0", "0.0:16", "9:0.00", ".5:16", "5.:16",
    " 9:16", "9:16 ", "9:16\n", "9\ufeff:16",
    "\u0669:\u0661\u0666",  # Arabic-Indic digits: was runtime-ok
    "9/16", "", 0, -1, 0.0, 10 ** 309, True, [9, 16],
    # float-range residual: runtime-rejected, schema-noted
    "1" + "0" * 400 + ":16", "0." + "0" * 400 + "1:16",
])
def test_aspect_rejected(value):
    with pytest.raises(ClaimError):
        _aspect(value)


def test_schema_aspect_and_nonblank_shapes():
    schema = json.load(open(os.path.join(ROOT, "claim.schema.json")))
    branches = {v["properties"]["type"]["const"]: v
                for v in schema["properties"]["checks"]["items"]
                ["oneOf"]}
    aspect = branches["video"]["properties"]["aspect_ratio"]
    # settle303: exact float-representable cap, not float max --
    # ints in (floatmax, cap] round to float max, so the runtime
    # accepts them and a float-max maximum rejected valid claims.
    assert aspect["anyOf"][1]["maximum"] == 2**1024 - 2**970 - 1
    assert "\\d" not in aspect["anyOf"][0]["pattern"]
    assert "float range" in aspect["description"]
    # No bare \S nonblank pattern remains (ECMA/Python drift).
    text = open(os.path.join(ROOT, "claim.schema.json")).read()
    assert r'"pattern": "\\S"' not in text
    for field in ("url",):
        assert "Runtime also requires a host" in \
            branches["url"]["properties"][field]["description"]
        assert "Runtime also requires a host" in \
            branches["screenshot"]["properties"][field][
                "description"]


# ------------------------------------------------ split email --

MASKED = [
    # the settle236 residual, and every separator respelling
    ("ｊａｎｅ ＠ realmail.io", "j***@realmail.io"),
    ("jane ＠ realmail.io", "j***@realmail.io"),
    ("jane＠ realmail.io", "j***@realmail.io"),
    ("jane ＠realmail.io", "j***@realmail.io"),
    ("jane ﹫ realmail.io", "j***@realmail.io"),
    ("jane﹫realmail.io", "j***@realmail.io"),
    ("jane @ realmail ． io", "j***@realmail.io"),
    ("jane @ realmail ﹒ io", "j***@realmail.io"),
    ("jane @ realmail ․ io", "j***@realmail.io"),
    ("jane @ realmail 。 io", "j***@realmail.io"),
    ("jane @ realmail ｡ io", "j***@realmail.io"),
    ("jane@realmail﹒io", "j***@realmail.io"),
    ("jane@realmail․io", "j***@realmail.io"),
    ("jane@realmail。io", "j***@realmail.io"),
    ("jane@realmail｡io", "j***@realmail.io"),
    # dot splits with a glued @ (ASCII leaked too)
    ("jane . doe@realmail.io", "j***@realmail.io"),
    ("jane ． doe@realmail.io", "j***@realmail.io"),
    ("jane． doe@realmail.io", "j***@realmail.io"),
    ("jane@realmail . io", "j***@realmail.io"),
    ("jane@realmail． io", "j***@realmail.io"),
    ("jane@realmail .io", "j***@realmail.io"),
    ("jane@realmail. io", "j***@realmail.io"),
    ("jane．doe ＠ realmail．io", "j***@realmail.io"),
    ("jane\u00a0＠\u00a0realmail.io", "j***@realmail.io"),
    ("jane\t＠\trealmail.io", "j***@realmail.io"),
    # prose around the address stays readable
    ("contact ｊａｎｅ ＠ realmail.io or @maintainer",
     "contact j***@realmail.io or @maintainer"),
    ("email jane ＠ realmail.io. Next sentence here",
     "email j***@realmail.io. Next sentence here"),
    ("Done. Jane @ realmail.io ok",
     "Done. J***@realmail.io ok"),
    ("see file.txt. Jane @ realmail.io",
     "see file.txt. J***@realmail.io"),
    ("終わり。 jane ＠ realmail.io です",
     "終わり。 j***@realmail.io です"),
    # second split address is not eaten by the first
    ("jane @ realmail.io and bob @ example.org done",
     "j***@realmail.io and b***@example.org done"),
    ("a ＠ b.co and c ＠ d.co done",
     "a***@b.co and c***@d.co done"),
    ("ping @maintainer see www.evil.example done and "
     "jane @ realmail.io end",
     "ping @maintainer see www.evil.example done and "
     "j***@realmail.io end"),
]

READABLE = [
    "ping ＠maintainer see www.evil.example done",
    "ping @maintainer see www.evil.example done",
    "ping ＠ maintainer see www.evil.example done",
    "jane ＠ realmail",  # dotless: a mention, refused
    "the file a ． b and c ＠ d is fine",
    "see www . evil . example done",
    "終わり。次はテストです",
    "contact the maintainer or see www.evil.example done",
]


@pytest.mark.parametrize("text,expected", MASKED)
def test_split_respelled_email_masks(text, expected):
    assert strength.mask_secret_shaped(text) == expected, text
    assert strength.redact_secrets(text) == expected, text
    assert report.redact_text(text) == expected, text
    assert strength.secret_shaped_in(text), text


@pytest.mark.parametrize("text", READABLE)
def test_honest_prose_stays_readable(text):
    assert strength.mask_secret_shaped(text) == text, text
    assert strength.redact_secrets(text) == text, text
    assert report.redact_text(text) == text, text
    assert not strength.secret_shaped_in(text), text


def test_sentence_dot_not_crossed_into_local():
    # ". " glued to the previous word is a sentence, not a
    # split local part: the fragment after it masks, the
    # sentence stays (like "jane doe @x" in settle236).
    assert strength.mask_secret_shaped(
        "jane. doe @ realmail.io") == "jane. d***@realmail.io"
    assert strength.mask_secret_shaped(
        "mail jane. doe@realmail.io end") == \
        "mail jane. d***@realmail.io end"


# ------------------------------------------------------------ anchors --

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
