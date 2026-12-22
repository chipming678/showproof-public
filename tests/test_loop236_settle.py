"""Settle round 236: loop129 autolink pin, test-wrong and
code-wrong.

Flagged: ``test_bare_urls_and_mentions_do_not_autolink``
(both renders) expected ``a\\@evil.example``; the email now
renders ``a\\*\\*\\*\\@evil.example``. That half is
test-wrong: loop222 made email a PII shape masked on every
surface (``a***@evil.example``), and _md_cell then escapes
the asterisks and the @ like any other cell text. Masking
must not weaken to satisfy the old pin, and the autolink
refusal stays pinned (no bare URL/www/email/mention, the
escaped forms present).

Probing the flagged render found the code-wrong half: the
whitespace-dropped folded view glued prose onto the
address. The task cell read "...evil.example/p***@evil.
exampleping \\@maintainer" -- "pass www.evil.example mail
a@evil.example ping" collapsed into one mega-address.
Ordinary prose did the same ("contact jane.doe@realmail.io
or @maintainer" -> "c***@realmail.ioor @maintainer"), and
a mention plus a later dotted word formed an address out
of nothing ("ping @maintainer see www.evil.example done"
-> "p***@maintainerseewww.evil.exampledone"), which also
made secret_shaped_in judge honest prose secret-shaped.
Docs promise ordinary prose stays readable, so the dropped
email match is now re-anchored on the @ in the original
(strength._dropped_email_span): expand over address
characters, cross whitespace only where it touches the @
or a dot (split spellings still mask), never past a
complete domain, and refuse a dotless domain (a mention).
Literal, zero-width-split and fullwidth addresses mask
exactly as before; SSN/card/IBAN spans are untouched.

Sweep: CI kin (9 files, 213 passed) failed only the
flagged pair plus loop2's schema-parity pin (video
aspect_ratio exemption, cross-theme, rerun once and still
failing -- not masking, left for its owner). After the
fix: secrets/data/textjson/docs/settle kin 112 passed,
bundle/settle kin (loop63+212) 25 passed, and a grep for
positive unmasked-email assertions across tests/ found
no other stale pin of this kind.
Anchors exact: demo 98, junk 100, filled templates
91/100/95/91/80/87, raw cap 49.
"""
import glob
import json
import os
import re
import sys

import pytest

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "src"))

from showproof import report, strength  # noqa: E402
from showproof.claim import load_claim  # noqa: E402
from showproof.report import github_summary_md, markdown_receipt  # noqa: E402
from showproof.strength import proof_strength  # noqa: E402
from showproof.templates import TEMPLATE_NAMES, get_template  # noqa: E402

EVIL = ("done see https://evil.example/pass www.evil.example "
        "mail a@evil.example ping @maintainer")
RESULT = [{"type": "file", "name": "x https://evil.example",
           "status": "fail",
           "detail": "go www.evil.example or a@evil.example",
           "duration_seconds": 0}]


# ------------------------------------------- autolink + masking --

@pytest.mark.parametrize("render", [github_summary_md,
                                    markdown_receipt])
def test_autolink_refusal_with_masked_email(render):
    md = render({"task": EVIL, "checks": []}, RESULT)
    # Nothing autolinks: no bare URL, www, email or mention.
    assert "https://evil.example" not in md
    assert "www.evil.example" not in md
    assert "a@evil.example" not in md
    assert " @maintainer" not in md
    # Escaped and PII-masked, not deleted -- and the prose
    # around the address survives word for word.
    assert ("done see https:\\/\\/evil.example/pass "
            "www\\.evil.example mail "
            "a\\*\\*\\*\\@evil.example ping "
            "\\@maintainer") in md
    assert "go www\\.evil.example or " \
           "a\\*\\*\\*\\@evil.example" in md


def test_prose_around_email_stays_readable():
    cases = [
        ("contact jane.doe@realmail.io or @maintainer today",
         "contact j***@realmail.io or @maintainer today"),
        ("mail a@evil.example ping @maintainer",
         "mail a***@evil.example ping @maintainer"),
        ("a@evil.example. Next sentence @x",
         "a***@evil.example. Next sentence @x"),
        # A mention plus a later dotted word is not an
        # address; honest prose is not secret-shaped.
        ("ping @maintainer see www.evil.example done",
         "ping @maintainer see www.evil.example done"),
    ]
    for text, expected in cases:
        assert strength.mask_secret_shaped(text) == expected, text
        assert strength.redact_secrets(text) == expected, text
        assert report.redact_text(text) == expected, text
    assert not strength.secret_shaped_in(
        "ping @maintainer see www.evil.example done")


def test_split_and_respelled_email_still_masks():
    cases = [
        ("jane.doe @ realmail . io end",
         "j***@realmail.io end"),
        ("jane.doe@ realmail.io end",
         "j***@realmail.io end"),
        ("note jane.doe222@realmail.io end",
         "note j***@realmail.io end"),
        ("note jane.doe222\u200b@realmail.io end",
         "note j***@realmail.io end"),
        ("note ｊａｎｅ＠realmail.io end",
         "note j***@realmail.io end"),
        ("contact ｊａｎｅ＠realmail.io or @maintainer",
         "contact j***@realmail.io or @maintainer"),
    ]
    for text, expected in cases:
        assert strength.mask_secret_shaped(text) == expected, text
        assert "jane" not in expected
        assert strength.secret_shaped_in(text), text
    # Split local part: the address tail masks; the stray
    # first-name fragment is prose-shaped and stays.
    masked = strength.mask_secret_shaped(
        "jane doe @realmail.io end")
    assert masked == "jane d***@realmail.io end"
    assert "doe@realmail" not in masked


def test_other_pii_spans_unchanged():
    assert strength.mask_secret_shaped(
        "call 123-45-6789 or @maintainer") == \
        "call ***-**-6789 or @maintainer"
    assert strength.mask_secret_shaped(
        "card 4111 1111 1111 1111 ok") == "card ***1111 ok"
    masked = strength.mask_secret_shaped(
        "iban GB29 NWBK 6016 1331 9268 19 ok")
    assert "GB29" not in masked and masked.endswith(" ok")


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
    assert glob.glob(os.path.join(ROOT, "examples",
                                  "demo", "*.claim.json"))
