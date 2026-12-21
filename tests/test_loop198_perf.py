"""Loop-198 perf round 8 guards: identical-output speedups.

Profile notes (swarm-loaded VM, wall-clock noisy, so these pin
call/scan counts and exact equivalence, not timings). Baselines
measured before:

- Document needle selection judged every line for placeholder
  and secret shape (~100us/line: _SECRET_VALUE_RE search plus
  the 72-core labelled trigger) to pin three needles: the
  30k-line report scaffolded in ~3-8s and dominated the
  profile. Those verdicts now run only on candidates actually
  examined, in the exact old candidate order (headings, then
  length descending, then first passing occurrence -- a secret
  past a long line's 100-char window still excludes it, and a
  later clean line with the same window still pins). Whole-text
  gates also settle the hidden-markup / control / markup
  per-line regexes in one C scan each.
- _core_anchored_finditer re-found every core at every anchor:
  prose dense in one trigger word ("token count" per sentence)
  made each absent core rescan to end-of-text per occurrence --
  labelled_secret_values on 180KB of it took ~1.6s, 4x the text
  costing ~9x the time. Each core's next occurrence is cached
  in a heap now. report's mirror trigger had the same loop.
- Short strings (receipt fields, needles, member names) paid
  one substring search per trigger core (72 finds to learn a
  30-char needle is clean); a lookahead regex enumerates core
  occurrences in one pass. redact_secrets also re-ran the
  trigger scan inside labelled_secret_values.
- Scaffold archive judged the secret-member regex twice per
  member, _looks_secret/_placeholderish ran their shape regex
  on every member/value with no core gate, and _column_stats
  re-judged number/string per cell though int=>number and
  str=>string.
"""
import os
import sys
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import checks, report, scaffold, strength  # noqa: E402


class _CountingPattern:
    """Delegate to the real pattern, counting whole-text scans.

    ``search`` and ``finditer`` both count as one scan: which
    of the two the code under test picks is its business
    (_looks_secret switched to finditer so a prose-furniture
    value like "password: required" can be skipped and a
    later real secret still judged -- settle round 227).
    The pin is how many scans the gate lets through, not the
    method name, so other attributes delegate untouched.
    """

    def __init__(self, real):
        self.real = real
        self.searches = 0
        self.scans = 0

    def search(self, text, *args, **kwargs):
        self.searches += 1
        self.scans += 1
        return self.real.search(text, *args, **kwargs)

    def finditer(self, text, *args, **kwargs):
        self.scans += 1
        return self.real.finditer(text, *args, **kwargs)

    def __getattr__(self, name):
        return getattr(self.real, name)


# ------------------------------------------------------- needles --

def test_document_needles_judge_only_examined_candidates(monkeypatch):
    counts = {"secret": 0, "placeholder": 0}
    real_secret, real_placeholder = \
        scaffold._looks_secret, scaffold._placeholderish

    def counting_secret(text):
        counts["secret"] += 1
        return real_secret(text)

    def counting_placeholder(text):
        counts["placeholder"] += 1
        return real_placeholder(text)

    monkeypatch.setattr(scaffold, "_looks_secret", counting_secret)
    monkeypatch.setattr(
        scaffold, "_placeholderish", counting_placeholder)
    text = "# Quarterly Rendering Report\n" + "\n".join(
        f"distinctive line number {i} xyz" for i in range(5000))
    assert scaffold._document_needles(text) == [
        "Quarterly Rendering Report",
        "distinctive line number 1000 xyz",
        "distinctive line number 1001 xyz"]
    # Heading + two line candidates, not 5001 lines.
    assert counts["secret"] <= 6, counts
    assert counts["placeholder"] <= 6, counts


def test_document_needles_deferred_verdicts_still_exact():
    prefix = "distinctive prefix words here " * 4  # >120 chars
    stored = prefix[:100].rstrip()
    # Secret past the pinned window excludes that occurrence;
    # the later clean line with the same window still pins.
    # The window is a tiled unit (strength scores it <= 1.0,
    # like a stock heading), so it now fills the spare slot
    # behind the distinctive lines instead of leading them.
    text = "\n".join([
        prefix + "password=hunter2secret",
        stored,
        "another distinctive line of similar length ok",
        "third distinctive line also quite long here ok"])
    needles = scaffold._document_needles(text)
    assert needles == [
        "third distinctive line also quite long here ok",
        "another distinctive line of similar length ok",
        stored]
    # Placeholder/secret/trivial lines never pin, headings first.
    text = "\n".join([
        "# Real Heading Distinctive",
        "TODO distinctive placeholder line here",
        "password=hunter2secret distinctive line",
        "the the the the the the the the",
        "a genuinely distinctive body line here",
        "another genuinely distinctive body line"])
    assert scaffold._document_needles(text) == [
        "Real Heading Distinctive",
        "another genuinely distinctive body line",
        "a genuinely distinctive body line here"]


def test_visible_text_hidden_gate_and_normalization(monkeypatch):
    counting = _CountingPattern(scaffold._HIDDEN_MARKUP_RE)
    monkeypatch.setattr(scaffold, "_HIDDEN_MARKUP_RE", counting)
    plain = "\r\n".join(f"ordinary line {i}" for i in range(100))
    assert scaffold._visible_text(plain) == plain.replace("\r\n", "\n")
    assert counting.searches == 0
    hidden = "keep this line\n<div style='display:none'>gone</div>\n" \
        "keep this too"
    assert scaffold._visible_text(hidden) == \
        "keep this line\nkeep this too"
    assert counting.searches > 0


# ------------------------------------------------- anchored scan --

class _ScanCountingStr(str):
    """lowered text counting characters substring searches scan."""

    scanned = 0

    def find(self, sub, start=0, end=None):
        at = super().find(sub, start) if end is None \
            else super().find(sub, start, end)
        # Characters the C search actually walks: to the hit,
        # or to end-of-text when the core is absent.
        _ScanCountingStr.scanned += \
            (at - start + len(sub)) if at >= 0 else len(self) - start
        return at


def test_core_anchored_dense_trigger_is_linear():
    text = "the token count is five and the author shipped it. " * 1800
    _ScanCountingStr.scanned = 0
    matches = list(strength._core_anchored_finditer(
        strength._SCHEME_TOKEN_RE, text,
        _ScanCountingStr(text.lower()), strength._SCHEME_TOKEN_CORES))
    assert matches == []  # "token count": value under 6 chars
    # Absent cores (apikey/api-key) are searched once, not once
    # per token occurrence to end-of-text (~1800 x 2 x 45KB).
    assert _ScanCountingStr.scanned < 20 * len(text), \
        _ScanCountingStr.scanned


def test_core_anchored_matches_plain_finditer_on_dense_text():
    text = ("token abcdefgh and basically basic dXNlcjpwYXNz "
            "password is hunter2secret ?key=abc123 ") * 30
    for pattern, cores, delta in (
            (strength._SCHEME_TOKEN_RE, strength._SCHEME_TOKEN_CORES, 0),
            (strength._BEARER_RE, strength._BEARER_CORES, 0),
            (strength._SECRET_IS_RE, strength._SECRET_IS_CORES, 0),
            (strength._QUERY_SECRET_RE, strength._QUERY_SECRET_CORES, 1)):
        anchored = [(m.start(), m.end()) for m in
                    strength._core_anchored_finditer(
                        pattern, text, text.lower(), cores, delta)]
        plain = [(m.start(), m.end()) for m in pattern.finditer(text)]
        assert anchored == plain, pattern.pattern


def test_short_trigger_enumerates_cores_in_one_pass(monkeypatch):
    calls = []
    real = strength._core_anchored_finditer

    def counting(*args, **kwargs):
        calls.append(1)
        yield from real(*args, **kwargs)

    monkeypatch.setattr(strength, "_core_anchored_finditer", counting)
    corpus = ["distinctive needle number 5 xyz", "f123.txt",
              "the token count", "password=hunter2", "?key=abc",
              "key=abc at start", "shipping notes", "ſecret=x",
              "basically fine", "basic dXNlcjpwYXNz", "totp", "otp"]
    for text in corpus:
        assert strength._secret_triggered(text) == bool(
            strength._SECRET_TRIGGER_RE.search(text)), text
        assert report._secret_triggered(text) == bool(
            report._SECRET_TRIGGER_RE.search(text)), text
    assert calls == []  # short strings never pay the 72 finds
    long_text = "ordinary prose without triggers. " * 20
    assert strength._secret_triggered(long_text) is False
    # Loop240: the reduced-core gate settles long honest
    # prose too; only a reduced-core hit pays the anchored
    # confirmation scan, exactly once.
    assert calls == []
    assert strength._secret_triggered(
        "the token count is 5. " * 20) is True
    assert calls == [1]


def test_redact_runs_trigger_once(monkeypatch):
    calls = []
    real = strength._secret_triggered

    def counting(text, lowered=None):
        calls.append(text)
        return real(text, lowered)

    monkeypatch.setattr(strength, "_secret_triggered", counting)
    assert strength.redact_secrets(
        "the password is hunter2secret today") == \
        "the password is *** today"
    assert len(calls) == 1


# ------------------------------------------------------ scaffold --

def test_looks_secret_and_placeholder_core_gates(monkeypatch):
    secret_re = _CountingPattern(scaffold._SECRET_VALUE_RE)
    monkeypatch.setattr(scaffold, "_SECRET_VALUE_RE", secret_re)
    # No core, no shape scan at all: the gate settles it.
    assert scaffold._looks_secret("dir/file123.txt") is False
    assert secret_re.scans == 0
    # A core hit pays exactly one shape scan.
    assert scaffold._looks_secret("access_key=hunter2secret") is True
    assert secret_re.scans == 1
    # IGNORECASE-special spelling bypasses the gate, still caught.
    assert scaffold._looks_secret("ſecret=hunter2secret") is True
    assert secret_re.scans == 2
    # Labelled-only forms have no shape core but still judge,
    # without paying a shape scan.
    assert scaffold._looks_secret("?key=abcdefgh") is True
    assert secret_re.scans == 2

    placeholder_re = _CountingPattern(scaffold._PLACEHOLDER_CONTENT_RE)
    monkeypatch.setattr(
        scaffold, "_PLACEHOLDER_CONTENT_RE", placeholder_re)
    assert scaffold._placeholderish("ordinary member name.txt") is False
    assert placeholder_re.searches == 0
    assert scaffold._placeholderish("TODO: fill this in") is True
    assert placeholder_re.searches == 1


def test_archive_scaffold_judges_secret_member_once(
        tmp_path, monkeypatch):
    path = tmp_path / "pkg.zip"
    with zipfile.ZipFile(path, "w") as archive:
        for i in range(200):
            archive.writestr(f"dir{i % 10}/file{i}.txt", f"content {i}\n")
    counting = _CountingPattern(scaffold._SECRET_MEMBER_RE)
    monkeypatch.setattr(scaffold, "_SECRET_MEMBER_RE", counting)
    claim = scaffold.scaffold_from_artifact(
        str(path), str(tmp_path / "claim.json"), task="package")
    assert claim["checks"][0]["min_members"] == 200
    assert counting.searches == 200


def test_column_stats_skips_implied_types(monkeypatch):
    calls = []
    real = checks._value_matches_type

    def counting(value, typename, fmt):
        calls.append(typename)
        return real(value, typename, fmt)

    monkeypatch.setattr(checks, "_value_matches_type", counting)
    rows = [{"id": str(i), "name": f"name{i}"} for i in range(100)]
    no_nulls, types = scaffold._column_stats(rows, ["id", "name"], "csv")
    assert types == {"id": "int", "name": "string"}
    assert no_nulls == ["id", "name"]
    # id: bool/int/date once, then int per cell (number implied,
    # string implied by str). name: four eliminations once,
    # then nothing (string implied by str).
    assert len(calls) == (3 + 99) + 4, len(calls)
    # A float cell still demotes int to number.
    rows.append({"id": "4.2", "name": "last"})
    _, types = scaffold._column_stats(rows, ["id", "name"], "csv")
    assert types["id"] == "number"
