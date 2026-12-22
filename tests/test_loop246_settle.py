"""Settle-246 tests: adjacent-token partial-eat leak.

Found by perf r10: test_loop188_secrets::
test_url_echo_and_git_metadata failed -- a URL body excerpt
"echo sk-... <JWT> ..." kept the JWT payload+signature.

Root cause: the whitespace-dropped folded view glues adjacent
tokens ("sk-...eyJ<header>.payload.sig"), so the greedy
sk- shape ate the JWT header segment and stopped at the
dot. The remainder ".payload.sig" is shapeless, so the
literal pass after the folded pass could not mask it. The
same partial eat happened for any greedy shape crossing
whitespace or a charset separator into the next token
(ghp_... sk-..., sk-... SG..., slack/JWT, telegram, mfa.,
AGE-SECRET-KEY, SSN after ghp_), for a literal glued pair
with no whitespace at all ("sk-..._eyJ<header>..."), for
split JWT segments after another token ("eyJ<h>. payload.
sig", "eyJ<h> . payload . sig"), and at the 256-char cap
of the dropped label/scheme values (a long "password is
<value> <JWT>" was rejected whole by the bounded-shape
end-boundary guard and rode verbatim).

Fixed generally in strength: a mask end that stops
mid-token at a token separator extends over the token-like
remainder fragment and over separator-joined split
continuation fragments (_extend_partial_end), applied to
folded plain/label/scheme spans and to the literal shaped
and token scans; the scheme value no longer takes the
bounded-shape end-boundary rejection. Honest prose pinned:
task-live-streaming, token count, short sk- spellings,
".txt"/readme after a token, the word after a prose
sentence, password-is-required, author/tokenizer labels.
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import _mask_secret_shaped_text  # noqa: E402
from showproof.claim import load_claim  # noqa: E402
from showproof.report import redact_text  # noqa: E402
from showproof.strength import (  # noqa: E402
    mask_secret_shaped, proof_strength, redact_secrets)
from showproof.templates import TEMPLATE_NAMES, get_template  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")
SK = "sk-" + "live246CANARYabcdefghij"
GHP = "ghp_" + "246CANARYabcdefghijklmnopqrstuv"
JWT = ("eyJhbGciOiJIUzI1NiJ9.eyJjYW5hcnkyNDYiOiJ4eXoxMjM0NTY3ODkwIn0"
       ".signature246canaryXYZ")
HDR = "eyJhbGciOiJIUzI1NiJ9"
PAY = "eyJjYW5hcnkyNDYiOiJ4eXoxMjM0NTY3ODkwIn0"
SIG = "signature246canaryXYZ"
AKIA = "AKIA" + "246CANARYXYZ1234"
SLACK = "xoxb-" + "2460-CANARYslackXYZ"
SG = "SG." + "246CANARYabcdefghij.246CANARYabcdefghijklmnopqrstuv"
CANARIES = ("246CANARY", "246canary", SIG, PAY, "live246",
            "LAB246", "CANARY246")
MASKS = (mask_secret_shaped, redact_secrets,
         _mask_secret_shaped_text, redact_text)


def assert_clean(text):
    for fn in MASKS:
        out = fn(text)
        leaked = [c for c in CANARIES if c in out]
        assert not leaked, (fn.__name__, leaked, text, out)


def test_adjacent_tokens_whitespace():
    for text in (
            f"echo {SK} {JWT} end", f"echo {GHP} {JWT} end",
            f"echo {JWT} {SK} end", f"echo {SK} {GHP} end",
            f"echo {GHP} {SK} end", f"echo {SLACK} {JWT} end",
            f"echo {AKIA} {JWT} end", f"echo {SK} {SG} end",
            f"echo {SG} {JWT} end", f"echo {JWT} {JWT} end",
            f"echo {GHP} {SK} {JWT} end",
            f"echo {SK} {JWT} {GHP} {JWT} end",
            f"echo {SK}\t{JWT} end", f"echo {SK}  {JWT}  end",
            f"echo {SK} 123456:" + "246CANARYabcdefghijklmnopqrstuvwx end",
            f"echo {SK} mfa." + "246CANARYabcdefghijklmnopqrstuv end",
            f"echo {GHP} AGE-SECRET-KEY-" + "1246CANARYABCDEFGHIJKLMNOPQRSTUV end",
            f"echo {GHP} xoxb-" + "2460-CANARYslackXYZ end",
            f"echo {GHP} ya29." + "246CANARYabcdefghijklmnopqrst end",
            f"echo {GHP} 123-45-6789 end",
            f"api_key=LAB246canaryValueXYZ9 {JWT} end",
            f"Bearer LAB246canaryValueXYZ9 {JWT} end",
            f"password is LAB246canary {JWT} end"):
        assert_clean(text)


def test_adjacent_tokens_punctuation_and_glued():
    for sep in (",", ";", "-", "_", "/", ".", ":", "=", "#",
                "@", "~", "+", "%20", " - ", " _ ", " , ",
                " . ", " : "):
        assert_clean(f"echo {SK}{sep}{JWT} end")
    # No whitespace at all: the folded view never runs, the
    # literal greedy shape alone partially ate the JWT.
    assert_clean(f"{SK}_{JWT}")
    assert_clean(f"{SK}-{JWT}")
    assert_clean(f'{{"a": "{SK} {JWT}"}}')
    assert_clean(f"echo '{SK}' '{JWT}' end")
    assert_clean(f"echo {SK} ({JWT}) end")


def test_split_and_respelled_after_token():
    for text in (
            f"echo {SK} {HDR}. {PAY}.{SIG} end",
            f"echo {SK} {HDR} .{PAY}.{SIG} end",
            f"echo {SK} {HDR}.{PAY}. {SIG} end",
            f"echo {SK} {HDR} . {PAY} . {SIG} end",
            f"echo {HDR}. {PAY}. {SIG} end",
            f"echo {HDR}.{PAY}. {SIG} end",
            f"echo {GHP} sk- live246CANARYabcdefghij end",
            f"echo {SK} SG. 246CANARYabcdefghij"
            ".246CANARYabcdefghijklmnopqrstuv end",
            "echo sk-" + f"live246CANARY abcdefghij {JWT} end",
            f"echo {SK} {HDR}.\u200b{PAY}.{SIG} end"):
        assert_clean(text)
    fullwidth = (
        "ｅｙＪｈｂＧｃｉＯｉＪＩＵｚＩ１ＮｉＪ９．"
        "ｅｙＪｊＹＷ５ｈｃｎｋｙＮＤＹｉＯｉＪ４ｅＸｏｘＭｊＭ０ＮＴＹ３ＯＤｋｗＩｎ０．"
        "ｓｉｇｎａｔｕｒｅ２４６ｃａｎａｒｙＸＹＺ")
    assert_clean(f"echo {SK} {fullwidth} end")


def test_long_label_and_scheme_values():
    # The 256-char dropped-view cap stops mid-JWT; the span
    # must extend over the remainder, and a long scheme
    # value must not be rejected whole.
    assert_clean(f"password is {'A' * 240} {JWT} end")
    assert_clean(f"api_key={'A' * 300} {JWT} end")
    out = mask_secret_shaped(f"password is {'A' * 240} {JWT} end")
    assert "A" * 40 not in out, out


def test_honest_prose_preserved():
    for text in ("task-live-streaming notes and token count is 246",
                 "sk-123 short notes", "password is required",
                 "author=someone246 monkey=banana246 "
                 "tokenizer=fast246 secretary=ann246"):
        assert mask_secret_shaped(text) == text, text
    # The value masks; the sentence after it stays readable.
    assert mask_secret_shaped(
        "password is hunter2. The deploy shipped today") == \
        "password is *** The deploy shipped today"
    # A filename remainder after a token is not a token
    # segment: ".txt" and the following prose stay readable.
    out = mask_secret_shaped(f"echo {SK} notes.txt and readme.md end")
    assert ".txt and readme.md end" in out, out
    # The word after a prose sentence the dropped view glued
    # onto a token stays readable.
    out = mask_secret_shaped(f"echo {SK} shipped. Tomorrow we deploy")
    assert "Tomorrow we deploy" in out, out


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
