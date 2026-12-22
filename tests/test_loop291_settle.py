"""Loop-291 settle tests: data round 11 follow-ups.

1. ``tokenizer=banana123`` in a data-check failure context
   (``(first: 'tokenizer=banana123') of 1 non-null rows``)
   masked to ``token******``. The masking scan itself kept
   it readable; the whitespace-dropped labelled-value
   extraction took ``izer=banana123'`` as a known secret
   (scheme word glued inside a longer word), and the
   bare-repeat scrub then masked honest prose. Same class:
   ``apikeys=``/``xtoken=`` lost their closing quote to an
   invented ``=...`` value, and short labels glued inside
   longer words (``hairpin=``, ``oauth=``) extracted values
   the masking scan refuses. Extraction now mirrors the
   masking guards: the label must be the credential label
   itself, not a longer word containing it, while camel-
   glued labels (``token<value>``, ``password<value>``) and
   compound labels (``dbpassword=``) still mask.

2. ``mask_secret_shaped`` was quadratic on huge hex/digit
   tokens (~11s at 1k chars contended; scaffold secret
   detection on huge column names paid it). Profile: all of
   it in ``_PII_RE.sub`` for hex (the obfuscated-email
   alternative backtracking its nested charset runs at
   every letter position, the email alternative rescanning
   for "@"), and in ``_WS_SPLIT_RE`` for digits (the
   digit-group alternative rescanning to token end at
   every digit position, whitespace or not). The PII scan
   is now ``_PiiScanner``: digit shapes by regex as-is,
   email anchored at "@", obfuscated email anchored at the
   at-marker, leftmost-first with alternative-order ties --
   identical output (fuzzed old vs new on 3,621 texts:
   ``_mask_pii_text`` and ``_ws_split_suspicious`` 0 diffs,
   scanner vs ``_PII_RE`` 0 diffs over 14,480 advancing
   searches; mask/redact/labelled diffs are the item-1
   overmask class only). The digit-group split alternative
   is judged by run lengths, and a whitespace-free text
   settles the split gate on that scan alone.

Run: pytest tests/test_loop291_settle.py OR
     python3 tests/test_loop291_settle.py
"""
import glob
import json
import os
import re
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import strength  # noqa: E402
from showproof.checks import _mask_secret_shaped_text  # noqa: E402
from showproof.claim import load_claim  # noqa: E402
from showproof.scaffold import scaffold_from_artifact  # noqa: E402
from showproof.strength import proof_strength  # noqa: E402
from showproof.templates import TEMPLATE_NAMES, get_template  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")
VALUE = "banana123456"


# ------------------------------------------------- overmask fix --

def test_longer_word_containing_label_stays_readable():
    # The loop214 failure context: quotes, parentheses and
    # following prose are what armed the extraction.
    for word in ("author", "tokenizer", "secretary",
                 "passwordless", "basically", "bearerless",
                 "tokenized", "hairpin", "oauth", "keyboard",
                 "monkey"):
        text = (f"column 'note' has 1 value(s) that are not "
                f"int (first: '{word}=banana123') of 1 "
                f"non-null rows")
        assert strength.mask_secret_shaped(text) == text, word
        assert strength.redact_secrets(text) == text, word
        assert _mask_secret_shaped_text(text) == text, word
        assert strength.labelled_secret_values(text) == [], word
        assert not strength.secret_shaped_in(text), word
    # A whitespace-split trigger elsewhere in the text must
    # not arm it either.
    for word in ("tokenizer", "hairpin", "oauth", "author"):
        text = f"token xxxx {word}={VALUE} y"
        assert strength.mask_secret_shaped(text) == text, word
        assert strength.labelled_secret_values(text) == [], word


def test_glued_and_compound_labels_still_mask():
    cases = [
        ("tokenBanana1234567 shipped", "token*** shipped"),
        ("passwordBanana123456 shipped", "password*** shipped"),
        ("ApiKeyBanana1234567 shipped", "ApiKey*** shipped"),
        (f"token={VALUE} shipped", "token=*** shipped"),
        (f"dbpassword={VALUE} shipped", "dbpassword=*** shipped"),
        (f"mytoken={VALUE} shipped", "mytoken=*** shipped"),
        (f"client_secret={VALUE} shipped",
         "client_secret=*** shipped"),
        (f"session_id={VALUE} shipped", "session_id=*** shipped"),
        (f"apikeys={VALUE} shipped", "apikeys=*** shipped"),
        (f"Bearer {VALUE} shipped", "Bearer *** shipped"),
        (f"token {VALUE} shipped", "token *** shipped"),
        (f"password is {VALUE} shipped",
         "password is *** shipped"),
    ]
    for text, expected in cases:
        assert strength.mask_secret_shaped(text) == expected, text
        assert strength.redact_secrets(text) == expected, text
        assert VALUE not in strength.mask_secret_shaped(text)
    # The closing quote after a compound label survives:
    # extraction no longer invents an "=..." known secret.
    text = f"x (first: 'apikeys={VALUE}') of 1"
    assert strength.mask_secret_shaped(text) == \
        "x (first: 'apikeys=***') of 1"
    assert strength.labelled_secret_values(text) == [VALUE]


def test_bare_repeat_scrub_still_masks():
    for text in (f"Bearer {VALUE} and {VALUE} again",
                 f"token {VALUE} and {VALUE} again",
                 "tokenBanana1234567 and Banana1234567 again",
                 f"api_key={VALUE} and {VALUE} again"):
        masked = strength.mask_secret_shaped(text)
        assert VALUE not in masked and "Banana1234567" not in masked, \
            (text, masked)


# ------------------------------------------------- PII scanner --

PII_TEXTS = [
    "jane.doe@realmail.io", "a@b.co", "a@b.c", "x@y.zz123",
    "a@b@c.de", "mail jane.doe@example.com end",
    "4111111111111111", "4111-1111-1111-1111",
    "4111-1111-1111-1112", "123-45-6789", "900-12-3456",
    "666-45-6789", "DE89370400440532013000",
    "DE89 3704 0044 0532 0130 00", "de89370400440532013000y",
    "GB29NWBK60161331926819",
    "jane1 at example dot com", "jane.doe at example dot com",
    "jane1 [at] example [dot] com", "jane1 (at) example (dot) com",
    "jane1.at example dot com", "a1.atb2.at c dot d",
    "a1 at b-dot e", "a1 at b dot c", "a1-atb-atb x y",
    "look at example dot com", "jane at example dot com",
    "a1 at b2 at c dot d", "b1 at c-dot d", "b1 at c dot d-dot e",
    "4111111111111111@realmail.io", "jane@4111111111111111.io",
    "123-45-6789 and jane@realmail.io and 123-45-6789",
    "no pii here at all", "order 1234567890123 shipped",
]


def test_pii_scanner_matches_spec_pattern():
    # _PII_RE is the specification; the scanner must return
    # the same match (span and groups) at every advancing
    # position, including resumes inside a match.
    for text in PII_TEXTS:
        for step in ("end", "plus1"):
            scanner = strength._PiiScanner(text)
            pos = 0
            while pos <= len(text):
                expected = strength._PII_RE.search(text, pos)
                found = scanner.search(pos)
                assert (expected.span(), expected.groupdict()) \
                    == (found.span(), found.groupdict()) \
                    if expected and found else \
                    expected is None and found is None, \
                    (text, step, pos, expected, found)
                if expected is None:
                    break
                pos = expected.end() if step == "end" \
                    else expected.start() + 1


def test_pii_masking_unchanged():
    cases = [
        ("jane.doe@realmail.io", "j***@realmail.io"),
        ("123-45-6789", "***-**-6789"),
        ("900-12-3456", "900-12-3456"),
        ("4111-1111-1111-1111", "***1111"),
        ("4111-1111-1111-1112", "4111-1111-1111-1112"),
        ("DE89370400440532013000", "DE**3000"),
        ("jane1 at example dot com", "j***@***"),
        ("look at example dot com", "look at example dot com"),
    ]
    for text, expected in cases:
        assert strength._mask_pii_text(text) == expected, text


def test_ws_split_gate_matches_spec_pattern():
    for text in ("12 34 56", "12 34 5", "1 234 56", "12 3 456",
                 "12 34", "1234 56 7", "12\t34\n56", "12 34 x56",
                 "12-34 56", "token 12 34 56", "1234567890",
                 "sk- live12345678", "jane @ realmail.io",
                 "the quick brown fox", ""):
        assert strength._ws_split_suspicious(text) == bool(
            strength._WS_SPLIT_RE.search(text)), text


# ------------------------------------------------- perf budget --

class _Counting:
    def __init__(self, pattern):
        self.pattern = pattern
        self.searches = 0
        self.subs = 0

    def search(self, *args, **kwargs):
        self.searches += 1
        return self.pattern.search(*args, **kwargs)

    def sub(self, *args, **kwargs):
        self.subs += 1
        return self.pattern.sub(*args, **kwargs)

    def finditer(self, *args, **kwargs):
        return self.pattern.finditer(*args, **kwargs)

    def match(self, *args, **kwargs):
        return self.pattern.match(*args, **kwargs)


def test_huge_hex_digit_tokens_within_budget():
    # Count pin: the quadratic alternation never runs on a
    # huge token. Budget pin: 16k chars mask and detect in
    # well under the old ~11s-at-1k cost (measured ~10-60ms
    # here; the bound is generous for a shared box).
    wrapper = _Counting(strength._PII_RE)
    original = strength._PII_RE
    strength._PII_RE = wrapper
    try:
        for token in (("0123456789abcdef" * 1000),
                      ("1234567890" * 1600),
                      ("0123456789abcdef" * 1000) + " x",
                      ("1234567890" * 1600) + " 5"):
            start = time.perf_counter()
            assert strength.mask_secret_shaped(token) == token
            assert not strength.secret_shaped_in(token)
            assert time.perf_counter() - start < 2.0, len(token)
    finally:
        strength._PII_RE = original
    assert wrapper.searches == 0 and wrapper.subs == 0


def test_scaffold_huge_column_names():
    directory = tempfile.mkdtemp(prefix="showproof-loop291-")
    for name, column in (
            ("hex", "0123456789abcdef" * 300),
            ("digit", "1234567890" * 480)):
        path = os.path.join(directory, name + ".csv")
        with open(path, "w") as handle:
            handle.write(column + "\n" + "\n".join(
                str(i) for i in range(60)) + "\n")
        start = time.perf_counter()
        claim = scaffold_from_artifact(path)
        assert time.perf_counter() - start < 5.0, name
        assert claim["checks"], name


# ------------------------------------------------- anchors --

def test_anchors():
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


if __name__ == "__main__":
    for name, fn in sorted(list(globals().items())):
        if name.startswith("test_"):
            fn()
            print("ok", name)
