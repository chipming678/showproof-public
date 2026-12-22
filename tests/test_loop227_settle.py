"""Settle round 227: two stale perf/secrets pins, both test-wrong.

Flagged after perf round 9 / concurrent secrets work:

- loop198 ``test_looks_secret_and_placeholder_core_gates``
  AttributeError'd: scaffold ``_looks_secret`` now scans
  ``_SECRET_VALUE_RE`` with ``finditer`` and the test's
  counting pattern only implemented ``search``. Code is
  right: ``finditer`` is what lets a prose-furniture value
  ("password: required") be skipped while a later real
  secret in the same text is still judged -- a single
  ``search`` verdict either flags the furniture or stops
  at it. The perf pin is the core gate (no core, no shape
  scan; a core hit pays one scan), not the method name, so
  the counting pattern now counts ``search`` and
  ``finditer`` alike as scans and delegates the rest.
- loop173 ``test_labelled_and_redact_shape_gates`` pinned
  ``Authorization: Bearer <value>`` masking to
  ``Authorization: *** ***``; it now masks to
  ``Authorization: Bearer ***`` (same for ``Token``).
  Code is right and masking is not weakened: the scheme
  word is not secret -- bare ``Bearer <value>`` already
  masked to ``Bearer ***`` in the same test -- the value
  is masked, and a bare repeat of the value elsewhere in
  the text is scrubbed too. Keeping the scheme readable
  is diagnostic value for free. An unrecognised scheme
  may still over-mask (``*** ***``); that is the safe
  direction and is pinned only as value-absent below.

Sweep: perf/secrets kin suites (15 files, 179 passed)
failed only these two plus two loop7 perf pins of the
same brittle kind, both test-wrong and fixed: band
windows now ride in ``array('d')`` (loop-203 memory
form, values bit-identical, container type was pinned)
and the plain arc decode streams via ``Popen`` (counting
only ``subprocess.run`` saw no decode and made the
plain-arc-absent pin vacuous). One code-wrong find while
re-running loop198: a bare ``?key=...`` fragment stopped
judging secret -- the ``_SECRET_SHAPED_CORES`` perf gate
lacked the query cores while extraction/redaction still
treated the value as a credential. Gate widened with
``_QUERY_SECRET_CORES``; detection not weakened. A grep
for ``Authorization: ***`` pins and counting-pattern
stand-ins across tests/ found no other stale pin of
either kind. Anchors exact: demo 98, junk 100, filled
templates 91/100/95/91/80/87, raw cap 49.
"""
import glob
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import report, scaffold, strength  # noqa: E402
from showproof.claim import load_claim  # noqa: E402
from showproof.strength import proof_strength  # noqa: E402
from showproof.templates import TEMPLATE_NAMES, get_template  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")
VALUE = "abcdefghij"


# ------------------------------------------------- core gate scans --

class _ScanCountingPattern:
    """Real pattern, counting whole-text scans either way."""

    def __init__(self, real):
        self.real = real
        self.scans = 0

    def search(self, text, *args, **kwargs):
        self.scans += 1
        return self.real.search(text, *args, **kwargs)

    def finditer(self, text, *args, **kwargs):
        self.scans += 1
        return self.real.finditer(text, *args, **kwargs)

    def __getattr__(self, name):
        return getattr(self.real, name)


def test_looks_secret_gate_counts_scans_not_method(monkeypatch):
    counting = _ScanCountingPattern(scaffold._SECRET_VALUE_RE)
    monkeypatch.setattr(scaffold, "_SECRET_VALUE_RE", counting)
    # No core: the gate settles it, zero shape scans.
    assert scaffold._looks_secret("dir/file123.txt") is False
    assert counting.scans == 0
    # Core hit: exactly one shape scan, however it is spelled.
    assert scaffold._looks_secret(
        "access_key=hunter2secret") is True
    assert counting.scans == 1
    # IGNORECASE-special spelling bypasses the gate, still one.
    assert scaffold._looks_secret(
        "ſecret=hunter2secret") is True
    assert counting.scans == 2


def test_finditer_skips_furniture_but_catches_later_secret():
    # The reason for finditer: furniture alone is not a
    # credential, furniture before a real one must not
    # shield it, and the real one alone still flags.
    assert scaffold._looks_secret("password: required") is False
    assert scaffold._looks_secret(
        "password: required token=hunter2secret") is True
    assert scaffold._looks_secret(
        "token: required, password=hunter2secret") is True
    assert scaffold._looks_secret(
        "password: hunter2secret") is True


def test_query_fragment_still_judges_secret():
    # No "://" and no label core: the query cores alone must
    # carry these past the shaped gate, matching what
    # extraction and redaction already do with the value.
    for text in ("?key=abcdefgh", "?code=abcdefgh",
                 "#sig=abcdefgh", ";jwt=abcdefgh",
                 "x?key=abcdefgh"):
        assert scaffold._looks_secret(text) is True, text
        assert strength.secret_shaped_in(text) is True, text
    assert strength.redact_secrets(
        "https://h/?key=abcdefgh") == "https://h/?key=***"


# ------------------------------------------- Authorization masking --

def test_authorization_scheme_readable_value_masked():
    for scheme in ("Bearer", "Basic", "Token", "ApiKey",
                   "Digest"):
        text = f"Authorization: {scheme} {VALUE}"
        masked = strength.redact_secrets(text)
        assert masked == f"Authorization: {scheme} ***", text
        assert VALUE not in masked
        # The report surface masks identically.
        assert report._scrub_secrets(text) == masked
    # No scheme: the lone value is the credential, masked.
    assert strength.redact_secrets(
        f"Authorization: {VALUE}") == "Authorization: ***"
    # Equals spelling keeps the scheme too.
    assert strength.redact_secrets(
        f"Authorization=Bearer {VALUE}") == \
        "Authorization=Bearer ***"
    # Quoted value: quotes go with the value, scheme stays.
    assert strength.redact_secrets(
        f'Authorization: Bearer "{VALUE}"') == \
        "Authorization: Bearer ***"


def test_authorization_value_never_survives_any_scheme():
    # Known or not, the credential itself never rides out;
    # an unrecognised scheme may over-mask, never under-mask.
    for scheme in ("Bearer", "Token", "CustomScheme",
                   "Negotiate", "bearer", "TOKEN"):
        masked = strength.redact_secrets(
            f"Authorization: {scheme} {VALUE} end")
        assert VALUE not in masked, scheme
        assert "***" in masked, scheme
    # A bare repeat of the labelled value is scrubbed too
    # (the scrub may over-mask surrounding prose; the pin
    # is value-absent with the scheme readable).
    masked = strength.redact_secrets(
        f"Authorization: Bearer {VALUE} and {VALUE} again")
    assert masked.startswith("Authorization: Bearer ***")
    assert VALUE not in masked
    assert masked.count("***") >= 2
    # Extraction still learns the value (that is what makes
    # the bare-repeat scrub above possible).
    assert VALUE in strength.labelled_secret_values(
        f"Authorization: Bearer {VALUE}")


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
