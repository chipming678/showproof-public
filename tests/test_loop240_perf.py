"""Perf round 10 (loop240): huge-claim lint.

Flagged: test_loop42_lint::test_huge_claim_lint_performance
(500 file checks x 20 honest needles) took 18-19s against a
10s limit. Profile (shared box, load ~4-5): secret_shaped_in
501 calls / ~15s cumulative, labelled_secret_values 12,503
calls, _fold_view 1,502 calls, 293,523 regex searches.

Root cause: lint joined each field's needles with " \\x00 ".
NUL is fold-suspicious, so every honest joined field paid
the full folded-mask + labelled-extraction scans (fold
views, assign-pattern finditers, shaped-pattern subs), and
the folded view dropped the NUL and collapsed the spaces,
joining "api_key=" to the next needle into a cross-needle
false hit the separator was meant to prevent. The join now
uses " and ; ": ";" breaks token/label values and the
leading "and" is a prose-continuation word the
whitespace-dropped view stops at.

Gate prefilters (identical verdicts, fuzzed old vs new on
3,568 generated/adversarial texts x 10 functions, 0 diffs):
_ws_split_suspicious settles the ~0.5us/char _WS_SPLIT_RE
alternation with necessary-core substring scans plus the
verbatim spaced-letter alternatives and a digit-group
shape; _digit_gate settles _DIGIT_GATE_RE with a
necessary-shape prefilter (a bare 3-digit needle number no
longer pays the full pattern); _secret_triggered settles
the no-trigger case with reduced cores (every anchor
contains one) instead of the 105-anchor heap scan;
_cores_present uses substring finds at every length (the
short-string lookahead alternation measured slower);
lowered copies are shared between gates instead of
recomputed per gate; _folded_mask settles the ws-split
verdict once. _any_query_in_texts settles equal-length
needle sets and longer-than-every-text queries without the
gram count. The command supervisor anchor now spawns with
-S (stdlib-only imports; site init was pure startup cost on
every command check, daemon protection unchanged).

After: regex searches in the huge lint 293,523 -> ~68k,
_fold_view calls 1,502 -> ~0 on honest needles, lint
18.7s -> ~3-4s on the same shared box. Anchors exact:
demo 98, junk 100, templates 91/100/95/91/80/87, raw
cap 49.
"""
import glob
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import pytest  # noqa: E402

from showproof import checks, strength  # noqa: E402
from showproof.claim import load_claim, parse_claim  # noqa: E402
from showproof.explain import lint_claim  # noqa: E402
from showproof.strength import proof_strength  # noqa: E402
from showproof.templates import TEMPLATE_NAMES, get_template  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")
HONEST = [f"unique specific needle number 0 variant {j} xyz"
          for j in range(20)]


class _Counting:
    """Regex wrapper counting searches/subs (count pins, not
    wall time, so shared-box load cannot flake them)."""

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


# ------------------------------------------------------- gates --

def test_gate_prefilters_match_exact_patterns():
    texts = [
        "", "hello world", "unique specific needle number 123 "
        "variant 4 xyz", "token count is 5", "monkey keyboard",
        "sk- live12345678abcdefgh", "s k - live12345678",
        "g h p _ abcdefgh12345678", "a k i a abcdefgh",
        "e y j abcdefgh", "Bearer abcdefgh1234 more",
        "password is hunter2secret more", "api key = abc123456",
        "jane @ realmail.io", "jane@ realmail.io",
        "12 34 56 78", "123 456 789", "https://h.example/x @y",
        "api_key=abc123456 more", "*** abcdef1234",
        "paſsword=hunter2secret", "ſk- live12345678abcdefgh",
        "123-45-6789", "4111 1111 1111 1111", "4111-1111",
        "1234567890123", "123456:" + "A" * 25,
        "DE89370400440532013000", "DE89 3704 0044 0532 0130 00",
        "x" * 24 + "." + "y" * 6 + "." + "z" * 27,
        "number 123 variant 4", "1234 567", "123 45 678",
        "the quick brown fox jumps over the lazy dog",
    ]
    for text in texts:
        assert strength._ws_split_suspicious(text) == bool(
            strength._WS_SPLIT_RE.search(text)), text
        assert strength._digit_gate(text) == bool(
            strength._DIGIT_GATE_RE.search(text)), text


def test_reduced_trigger_cores_cover_every_anchor():
    anchors = [core[0] if isinstance(core, tuple) else core
               for core in strength._SECRET_TRIGGER_ANCHORS]
    for anchor in anchors:
        assert any(reduced in anchor for reduced in
                   strength._SECRET_TRIGGER_REDUCED_CORES), anchor
    # And the trigger verdict itself is unchanged on prose
    # and on labelled shapes.
    for text, expected in [
            ("unique specific needle number 123 variant 4", False),
            ("the token count is 5", True),
            ("api_key=abc123456", True),
            ("monkey see monkey do", False),
            ("paſsword=hunter2secret", True)]:
        assert strength._secret_triggered(text) is expected, text


def test_honest_joined_needles_skip_expensive_scans(monkeypatch):
    joined = " and ; ".join(HONEST)
    wrappers = {}
    for name in ("_WS_SPLIT_RE", "_DIGIT_GATE_RE",
                 "_SECRET_SHAPED_RE"):
        wrapper = _Counting(getattr(strength, name))
        wrappers[name] = wrapper
        monkeypatch.setattr(strength, name, wrapper)
    fold_calls = []
    real_fold = strength._fold_view
    monkeypatch.setattr(
        strength, "_fold_view",
        lambda *a, **k: fold_calls.append(1) or real_fold(*a, **k))
    assert strength.secret_shaped_in(joined) is False
    assert strength.mask_secret_shaped(joined) == joined
    assert strength.labelled_secret_values(joined) == []
    for needle in HONEST:
        assert strength.labelled_secret_values(needle) == []
        assert strength.secret_shaped_in(needle) is False
    # The expensive patterns never ran: prefilters settled
    # every honest string, and no fold view was built.
    assert wrappers["_WS_SPLIT_RE"].searches == 0
    assert wrappers["_DIGIT_GATE_RE"].searches == 0
    assert wrappers["_SECRET_SHAPED_RE"].subs == 0
    assert fold_calls == []


def test_masking_not_weakened_and_prose_preserved():
    cases = [
        ("api_key=hunter2secret123 done", "api_key=*** done"),
        ("Bearer abcdefgh12345678 done", "Bearer *** done"),
        # Split/glued token shapes mask through the
        # continuation fragment (pre-existing behaviour,
        # fuzz-identical old vs new).
        ("sk-" + "live12345678abcdefgh done", "***"),
        ("sk- live12345678abcdefgh done", "***"),
        ("contact jane.doe@realmail.io or @maintainer today",
         "contact j***@realmail.io or @maintainer today"),
        ("the token count is 5 and the monkey has a keyboard",
         "the token count is 5 and the monkey has a keyboard"),
        ("unique specific needle number 123 variant 4 xyz",
         "unique specific needle number 123 variant 4 xyz"),
    ]
    for text, expected in cases:
        assert strength.mask_secret_shaped(text) == expected, text
        if "sk-" not in text:
            assert strength.redact_secrets(text) == expected, text
    assert "live12345678" not in strength.redact_secrets(
        "sk-" + "live12345678abcdefgh done")
    assert strength.secret_shaped_in("api_key=hunter2secret123")
    assert not strength.secret_shaped_in(
        "unique specific needle number 123 variant 4 xyz")


# --------------------------------------------------------- lint --

def _lint_messages(checks_list):
    claim = parse_claim({"task": "test task",
                         "max_age_seconds": 3600,
                         "checks": checks_list})
    return [w["message"] for w in lint_claim(claim)]


def test_lint_join_no_cross_needle_secret():
    # A needle ending in a label beside a token-like needle
    # is two honest assertions, not one labelled secret.
    messages = _lint_messages([
        {"type": "file", "path": "a.txt", "min_bytes": 500,
         "contains": ["the password is", "hunter2secret123",
                      "api key =", "live12345678abcdefgh",
                      "sk-", "another specific phrase here"]},
        {"type": "file", "path": "b.txt", "min_bytes": 500,
         "contains": ["a second specific phrase for b"]},
    ])
    assert not any("looks like it contains a secret" in m
                   for m in messages), messages
    # The same shape inside one needle still warns.
    messages = _lint_messages([
        {"type": "file", "path": "a.txt", "min_bytes": 500,
         "contains": ["api_key=hunter2secret123"]},
        {"type": "file", "path": "b.txt", "min_bytes": 500,
         "contains": ["a second specific phrase for b"]},
    ])
    assert any("looks like it contains a secret" in m
               for m in messages), messages


def test_huge_claim_lint_fast_and_exact():
    checks_list = [
        {"type": "file", "path": f"f{i}.txt", "min_bytes": 500,
         "contains": [f"unique specific needle number {i} "
                      f"variant {j} xyz" for j in range(20)]}
        for i in range(500)]
    claim = parse_claim({"task": "test task",
                         "claim": "all files are proven",
                         "max_age_seconds": 3600,
                         "checks": checks_list})
    started = time.time()
    warnings = lint_claim(claim)
    elapsed = time.time() - started
    # Exactly two: the content-pile warning, plus the intended
    # under-80 strength warning (a 500-file pile scores 71).
    assert len(warnings) == 2, warnings
    messages = " | ".join(w["message"] for w in warnings)
    assert "content checks on separate artifacts" in messages
    assert "under the --min-strength 80 final gate" in messages
    assert elapsed < 10, f"lint took {elapsed:.1f}s on 500x20 needles"


# --------------------------------------------------- supervisor --

@pytest.mark.skipif(
    not (sys.platform.startswith("linux")
         and os.path.isdir("/proc")),
    reason="subreaper supervisor is Linux")
def test_supervisor_spawns_without_site(tmp_path, monkeypatch):
    seen = {}
    real_popen = checks.subprocess.Popen

    def capturing_popen(argv, **kwargs):
        seen["argv"] = argv
        return real_popen(argv, **kwargs)

    monkeypatch.setattr(checks.subprocess, "Popen",
                        capturing_popen)
    result = checks._run_check(
        {"type": "command",
         "command": [sys.executable, "-c",
                     "print('supervisor ok')"],
         "stdout_contains": "supervisor ok"},
        str(tmp_path))
    assert result.passed, result.failures
    # Anchor argv: isolated, no site, stdlib-only supervisor.
    assert seen["argv"][1:4] == ["-I", "-S", "-c"], seen["argv"]


# ------------------------------------------------------ anchors --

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
