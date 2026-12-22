"""Dec 19 bug hunt 4/6: claim examples vs lint.

Every fenced JSON claim example in the skill, recipes, docs and
README is extracted and linted. Exposed shapes this pins shut:
full claims missing one of task/claim (the Dec 19 both-fields
rule), example claims scoring under the --min-strength 80 final
gate or lint-warning once their REPLACE_ME blanks are filled,
min-strength examples recommending 75, vacuous/weak bounds
(max_mean_diff 255, min_tests_passed 1, min_bytes 10/100),
single-file consistent_values (README-only, no source), and
reserved-example subdomains (journal.example.org) earning full
credit past the example.com check.
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.claim import parse_claim  # noqa: E402
from showproof.explain import lint_claim  # noqa: E402
from showproof.strength import proof_strength, reserved_example_url  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")
FILES = (
    [os.path.join(ROOT, "README.md")]
    + [os.path.join(ROOT, "docs", f)
       for f in sorted(os.listdir(os.path.join(ROOT, "docs")))
       if f.endswith(".md")]
    + [os.path.join(ROOT, "skills", "showproof", "SKILL.md")]
    + [os.path.join(ROOT, "skills", "showproof", "recipes", f)
       for f in sorted(os.listdir(
           os.path.join(ROOT, "skills", "showproof", "recipes")))
       if f.endswith(".md")]
)


def _examples():
    """(relpath, line, parsed JSON) per claim/check fenced block."""
    out = []
    for path in FILES:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        for m in re.finditer(r"```json\n(.*?)```", text, re.S):
            data = json.loads(m.group(1))
            if isinstance(data, dict) and (
                    "checks" in data or "type" in data):
                line = text[:m.start()].count("\n") + 1
                out.append((os.path.relpath(path, ROOT), line, data))
    return out


def _fill(data):
    """Replace REPLACE_ME blanks token-consistently, as a reader
    filling the skeleton honestly would (same blank, same value;
    URLs/commands/SHAs get plausible real shapes)."""
    memo = {}
    counter = [0]

    def rep(m):
        tok = m.group(0)
        if tok not in memo:
            counter[0] += 1
            n = counter[0]
            if "URL" in tok:
                memo[tok] = f"journal{n}.acme-press.com/paper{n}"
            elif "COMMAND" in tok:
                memo[tok] = f"python3 tools/job{n}.py --verify"
            elif "SHA" in tok:
                memo[tok] = "9f2c41ab7e03d5f81a6c2b4907de13f5a8c6b201"
            else:
                memo[tok] = f"filled distinct value {n} for the claim"
        return memo[tok]

    def walk(obj):
        if isinstance(obj, dict):
            return {k: walk(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [walk(v) for v in obj]
        if isinstance(obj, str) and "REPLACE_ME" in obj:
            return re.sub(r"REPLACE_ME[A-Z_]*", rep, obj)
        return obj

    return walk(data)


def _checks(data):
    return data["checks"] if "checks" in data else [data]


def test_every_full_claim_example_has_task_and_claim():
    full = [(r, ln, d) for r, ln, d in _examples() if "checks" in d]
    assert len(full) >= 17, len(full)
    for rel, line, data in full:
        assert data.get("task"), (rel, line, "missing task")
        assert data.get("claim"), (rel, line, "missing claim")
        assert data.get("max_age_seconds"), (
            rel, line, "no freshness limit")


def test_filled_full_claims_lint_clean_and_clear_80():
    for rel, line, data in _examples():
        if "checks" not in data or "include" in data:
            continue  # include suites cannot load standalone
        claim = parse_claim(_fill(data))
        warnings = [w["message"] for w in lint_claim(claim)]
        # The integrations example keeps example.com as an honest
        # placeholder for the real deployed endpoint; that one
        # reserved-domain warning is the documented fill-me signal.
        warnings = [w for w in warnings
                    if "reserved example domain" not in w]
        # Inline requirements slot: the self-declared cap-89
        # warning is the guidance, not drift; a pinned manifest
        # removes it (docs show the inline form on purpose).
        warnings = [w for w in warnings
                    if "requirements are declared in the claim itself"
                    not in w]
        # Light-shaped examples (exactly file + command, the
        # `check --light` route in recipes/code.md) are judged
        # at light's exact gate 50, not the full-route 80: the
        # under-80 lint warning is expected there, every other
        # warning still fails.
        light = sorted(str(c.get("type")) for c in _checks(data)
                       if isinstance(c, dict)) == \
            ["command", "file"]
        if light:
            warnings = [w for w in warnings
                        if "under the --min-strength 80" not in w]
        assert warnings == [], (rel, line, warnings)
        gate = 50 if light else 80
        assert proof_strength(claim)["score"] >= gate, (
            rel, line, proof_strength(claim)["score"])


# Fragment snippets are one checks entry, not a whole claim: being
# alone, scoring weak alone, asserting on generated output with
# no build command in the snippet, and video-score/sfx pairing
# bounds are claim-context warnings the surrounding prose covers.
_FRAGMENT_ALLOWED = (
    "only one check",
    "proof strength",
    "generated output",
    "video-score with no duration assertion",
    "sfx profile skips the speech-timing checks",
    "REPLACE_ME placeholder",
)


def test_fragment_examples_warn_only_as_fragments():
    fragments = [(r, ln, d) for r, ln, d in _examples()
                 if "checks" not in d]
    assert fragments
    for rel, line, data in fragments:
        claim = parse_claim(_fill({
            "task": "example task", "claim": "example done",
            "max_age_seconds": 3600, "checks": [data]}))
        for warning in lint_claim(claim):
            assert any(a in warning["message"]
                       for a in _FRAGMENT_ALLOWED), (
                rel, line, warning)


def test_no_weak_bounds_in_examples():
    for rel, line, data in _examples():
        for check in _checks(data):
            assert check.get("max_mean_diff", 0) < 255, (rel, line)
            assert check.get("max_changed_fraction", 0) < 1, (
                rel, line)
            if check.get("min_tests_passed") is not None:
                assert check["min_tests_passed"] > 1, (rel, line)
            assert check.get("min_bytes") not in (10, 100), (
                rel, line, check.get("min_bytes"))
            for entry in check.get("consistent_values") or []:
                # Source plus README/report, value pinned: never a
                # single-file (README-only) entry.
                assert len(entry.get("files") or []) >= 2, (
                    rel, line, entry)
                assert "value" in entry, (rel, line, entry)


def test_min_strength_examples_recommend_at_least_80():
    seen = 0
    for path in FILES:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        for m in re.finditer(
                r"--min-strength[= ](\d+)|min-strength, \"(\d+)\"",
                text):
            seen += 1
            value = int(m.group(1) or m.group(2))
            assert value >= 80, (os.path.relpath(path, ROOT), value)
    assert seen >= 5, seen


def test_lint_warns_on_single_file_consistent_values():
    def messages(files):
        claim = parse_claim({
            "task": "report", "claim": "report numbers agree",
            "max_age_seconds": 3600,
            "checks": [{
                "type": "document", "path": "reports/q4.md",
                "contains": ["Revenue rose on renewals"],
                "min_length": 3000,
                "consistent_values": [{
                    "label": "Revenue", "files": files,
                    "value": 128400}]}]})
        return [w["message"] for w in lint_claim(claim)]

    single = messages(["README.md"])
    assert any("single-file entry" in m for m in single), single
    pair = messages(["data/revenue.csv", "README.md"])
    assert not any("single-file entry" in m for m in pair), pair


def test_reserved_example_subdomains_earn_no_credit():
    for url in ("https://example.com/x",
                "https://journal.example.org/paper",
                "https://api.example.net/health",
                "https://foo.example/x"):
        assert reserved_example_url({"url": url}), url
        claim = parse_claim({
            "task": "page", "claim": "page live",
            "max_age_seconds": 3600,
            "checks": [{"type": "url", "url": url,
                        "expect_status": 200,
                        "contains": "a specific headline"}]})
        assert any("reserved example domain" in w["message"]
                   for w in lint_claim(claim)), url
    for url in ("https://notexample.com/x",
                "https://example.com.evil.com/x",
                "http://localhost:8000/"):
        assert not reserved_example_url({"url": url}), url
